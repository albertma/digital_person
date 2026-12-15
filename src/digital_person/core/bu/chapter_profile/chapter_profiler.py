"""章级抽取器 —— Stage ③。

**每章一次模型调用**，一次产出全部维度：

    故事线 + 语言习惯 + 思考方式 + 行为习惯 + 三观

这是新链路与旧链路最本质的差别：
旧链路是「事件 → 8 次全局归纳」，每次只看一个维度，
所以维度之间互相看不见，三观只能盯着几段孤立的台词。

## 输入里为什么要单独给「已确认台词」

模型读原文时会看到**所有人的台词**。
不给它一份「这些确定是他说的」，它会把最好听的那句算给主角。

直接把已确认的归属摆在眼前，比让它猜准得多。
"""

from __future__ import annotations

import hashlib
from typing import Any, Callable

from pydantic import BaseModel, Field

from digital_person.contracts.chapter_profile import (
    ChapterObservation,
    ChapterProfile,
    ObservationKind,
)
from digital_person.contracts.scan import Scene, SpeakerLine
from digital_person.core.bu.chapter_profile.chapter_prompts import (
    ALGORITHM_VERSION,
    CHAPTER_PROMPT,
    CHAPTER_SYSTEM,
    KIND_HINTS,
    KIND_RETRY_PROMPT,
    PROMPT_VERSION,
    QUOTE_RETRY_PROMPT,
    QUOTE_RETRY_SYSTEM,
)
from digital_person.core.bu.chapter_profile.observation_validator import (
    validate_items,
)
from digital_person.core.bu.chapter_profile.relation_validator import (
    validate_relations,
)
from digital_person.core.bu.chapter_profile.quote_backfiller import (
    QuoteBackfiller,
)
from digital_person.core.bu.character_scan.presence_index import (
    attribute_quote,
    find_speaker_lines,
)
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)

#: 一章正文给模型看的字符上限。
#:
#: 超长章节全塞进去既超上下文，也被稀释重点。
#: 截断时保留开头和结尾——一章的「起」和「落」比中间重要。
MAX_CHAPTER_CHARS = 12000

#: 每类最多保留几条。
MAX_ITEMS_PER_KIND = 4

#: 每类最多给模型几条。
MAX_PROMPT_ITEMS = 5

#: 人物关系每章最多给模型几条。
#:
#: 群像小说（东方快车、水浒）一章能交代十几对关系，
#: 用观察项的 5 条上限会漏掉一大半。
MAX_RELATIONS_PROMPT = 12


class _ObservationItem(BaseModel):
    """模型输出的一条观察。"""

    title: str = Field(default="", description="名称")
    detail: str = Field(default="", description="说明")
    quote: str = Field(default="", description="逐字原文")


class _RelationItem(BaseModel):
    """模型输出的一条关系观察。"""

    source: str = Field(default="", description="关系的这一端（谁）")
    target: str = Field(default="", description="对方在原文里的称呼")
    relation_type: str = Field(default="other", description="关系类型（受控枚举）")
    label: str = Field(default="", description="具体说法，如「挚友」")
    attitude: str = Field(default="", description="他对此人的态度")
    change_kind: str = Field(default="sustained", description="变化种类")
    basis: str = Field(default="other", description="怎么变成这样的")
    polarity: str = Field(default="neutral", description="positive/neutral/negative")
    summary: str = Field(default="", description="这一章关系发生了什么")
    quote: str = Field(default="", description="逐字原文")


class _ChapterResult(BaseModel):
    """模型输出的一章档案。"""

    story_line: str = Field(default="", description="故事脉络")
    turning_point: str = Field(default="", description="转折 / 落点")
    traits: list[_ObservationItem] = Field(default_factory=list)
    speech_habits: list[_ObservationItem] = Field(default_factory=list)
    thinking_patterns: list[_ObservationItem] = Field(default_factory=list)
    behavior_habits: list[_ObservationItem] = Field(default_factory=list)
    values: list[_ObservationItem] = Field(default_factory=list)
    worldview: list[_ObservationItem] = Field(default_factory=list)
    life_philosophy: list[_ObservationItem] = Field(default_factory=list)
    strengths: list[_ObservationItem] = Field(default_factory=list)
    weaknesses: list[_ObservationItem] = Field(default_factory=list)
    relations: list[_RelationItem] = Field(default_factory=list)


class _KindOnlyResult(BaseModel):
    """补写某一类时的输出。"""

    traits: list[_ObservationItem] = Field(default_factory=list)
    speech_habits: list[_ObservationItem] = Field(default_factory=list)
    thinking_patterns: list[_ObservationItem] = Field(default_factory=list)
    behavior_habits: list[_ObservationItem] = Field(default_factory=list)
    values: list[_ObservationItem] = Field(default_factory=list)
    worldview: list[_ObservationItem] = Field(default_factory=list)
    life_philosophy: list[_ObservationItem] = Field(default_factory=list)
    strengths: list[_ObservationItem] = Field(default_factory=list)
    weaknesses: list[_ObservationItem] = Field(default_factory=list)


class _QuoteItem(BaseModel):
    """补抄引文时的一条输出。"""

    title: str = Field(default="", description="观察项标题（原样抄回）")
    quote: str = Field(default="", description="逐字摘抄的原文")


class _QuoteBackfill(BaseModel):
    """补抄引文的输出。"""

    items: list[_QuoteItem] = Field(default_factory=list)


#: 结果字段名 → kind。
_KIND_FIELDS: tuple[tuple[str, ObservationKind], ...] = (
    ("traits", ObservationKind.TRAIT),
    ("speech_habits", ObservationKind.SPEECH_HABIT),
    ("thinking_patterns", ObservationKind.THINKING_PATTERN),
    ("behavior_habits", ObservationKind.BEHAVIOR_HABIT),
    ("values", ObservationKind.VALUE),
    ("worldview", ObservationKind.WORLDVIEW),
    ("life_philosophy", ObservationKind.LIFE_PHILOSOPHY),
    ("strengths", ObservationKind.STRENGTH),
    ("weaknesses", ObservationKind.WEAKNESS),
)


def digest_key(
    material_id: str,
    character_id: str,
    content_hash: str,
    chapter_no: int,
    prompt_version: str = PROMPT_VERSION,
    algorithm_version: str = ALGORITHM_VERSION,
) -> str:
    """章级档案的缓存键。

    正文哈希、章号、**人物 id**、提示词版本、算法版本全部参与。
    人物 id 必须参与——同一个人物换一本资料的同一章不能复用。
    """
    raw = (
        f"chapter:{content_hash}:{material_id}:{character_id}:{chapter_no}:"
        f"{prompt_version}:{algorithm_version}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def profile_id_for(character_id: str, material_id: str, chapter_no: int) -> str:
    """章级档案主键（与仓储里的同名函数保持一致）。"""
    raw = f"{character_id}:{material_id}:{chapter_no}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def _truncate(text: str, limit: int = MAX_CHAPTER_CHARS) -> str:
    """超长章节的截断：留头 + 留尾。

    只留开头会丢掉这一章的转折；只留结尾会不知道事情从哪儿起的。
    """
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + "\n…（中间省略）…\n" + text[-half:]


def _format_chapter_text(scenes: list[Scene]) -> str:
    return _truncate("\n".join(s.text for s in scenes))


def _format_confirmed_dialogue(
    chapter_text: str,
    speaker_lines: dict[str, list[SpeakerLine]],
    aliases: list[str],
) -> str:
    """这一章里**能确认是本人说的**台词。

    直接把归属结论摆在模型面前：它不需要猜谁在说话，
    只需要判断这些台词体现了什么习惯。

    ``speaker_lines`` 里的条目已经过了一轮归属（说话人必须在别名集里），
    这里再用原文核一次：确证是别人说的就丢掉。
    """
    lines: list[str] = []
    seen: set[str] = set()
    for entries in speaker_lines.values():
        for entry in entries:
            quote = (entry.quote or "").strip()
            if not quote or quote in seen:
                continue
            status, _ = attribute_quote(chapter_text, quote, aliases)
            if status == "other":
                continue
            seen.add(quote)
            lines.append(f"「{quote}」")
            if len(lines) >= 12:
                return "\n".join(lines)
    if not lines:
        return "（这一章没有确认到本人的台词）"
    return "\n".join(lines)


class ChapterProfiler:
    """Stage ③ 主实现。"""

    def __init__(
        self,
        structured: StructuredOutputServiceBase,
        kind_retry_limit: int = 2,
    ) -> None:
        self.structured = structured
        #: 每章最多补写几类；见 AppConfig.scan_kind_retry_limit。
        self.kind_retry_limit = max(0, int(kind_retry_limit))
        self.backfiller = QuoteBackfiller(structured)
        #: 失败记录（章号 + 原因），供覆盖度报告使用。
        self.errors: list[dict[str, Any]] = []
        #: 本轮命中缓存的章数。
        self.cached_chapters = 0

    # ── 对外 ────────────────────────────────────
    async def profile_chapter(
        self,
        name: str,
        character_id: str,
        material_id: str,
        chapter_no: int,
        chapter_title: str,
        scenes: list[Scene],
        aliases: list[str] | None = None,
        speaker_lines: dict[str, list[SpeakerLine]] | None = None,
        content_hash: str = "",
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> ChapterProfile | None:
        """抽一章。失败返回 ``None``，原因写进 :attr:`errors`。"""
        aliases = aliases or []
        speaker_lines = speaker_lines or {}
        chapter_text = _format_chapter_text(scenes)
        dialogue = _format_confirmed_dialogue(chapter_text, speaker_lines, aliases)

        prompt = CHAPTER_PROMPT.format(
            name=name,
            chapter_no=chapter_no,
            chapter_title=chapter_title or "（无标题）",
            chapter_text=chapter_text,
            confirmed_dialogue=dialogue,
            max_items=MAX_PROMPT_ITEMS,
            max_relations=MAX_RELATIONS_PROMPT,
        )

        raw = None
        last_error: Exception | None = None
        for _ in range(2):
            try:
                raw = await self.structured.generate(
                    _ChapterResult,
                    prompt=prompt,
                    system=CHAPTER_SYSTEM,
                    temperature=0.3,
                    strict=False,
                )
                last_error = None
                break
            except Exception as exc:  # pragma: no cover - 取决于服务端
                last_error = exc
        self.last_error = str(last_error) if last_error else ""
        if raw is None:
            self.errors.append(
                {
                    "chapter_no": chapter_no,
                    "kind": "failed",
                    "error": self.last_error or "模型调用失败",
                }
            )
            return None

        story = (raw.story_line or "").strip()
        if not story:
            # 模型没给故事线 → 这一章等于没抽出来。
            # 记一笔，不能静默——静默的表现是「这一章没有内容」。
            self.errors.append(
                {
                    "chapter_no": chapter_no,
                    "kind": "no_story",
                    "error": "模型没有给出故事线",
                }
            )
            return None

        source = f"第{chapter_no}章"
        observations: list[ChapterObservation] = []
        coverage: dict[str, int] = {}
        for field, kind in _KIND_FIELDS:
            items = getattr(raw, field, None) or []
            validated = validate_items(
                kind=kind,
                items=items,
                chapter_text=chapter_text,
                aliases=aliases,
                source=source,
            )
            observations.extend(validated[:MAX_ITEMS_PER_KIND])
            coverage[kind.value] = len(validated)

        # 某类空了就单独补一次——整章重跑代价太大，
        # 而且会把已经抽对的那些类也重抽一遍、可能换掉措辞。
        await self._fill_missing_kinds(
            name=name,
            chapter_no=chapter_no,
            chapter_text=chapter_text,
            dialogue=dialogue,
            aliases=aliases,
            source=source,
            observations=observations,
            coverage=coverage,
        )

        # 关系观察：单独一套校验（对方必须在本章出现、不能是自己）。
        relations = validate_relations(
            list(getattr(raw, "relations", None) or []),
            chapter_text=chapter_text,
            aliases=aliases,
            chapter_no=chapter_no,
            chapter_title=chapter_title,
            character_id=character_id,
            material_id=material_id,
            default_source=name,
        )

        # 引文补抄：校验丢掉引文的条目，专项补一次。
        # 没引文的结论 = 没法逐字验证的结论——
        # 抽得再对，用户也没法核对（实测：61/161 条事实无引文）。
        await self.backfiller.backfill(
            name=name,
            chapter_text=chapter_text,
            aliases=aliases,
            observations=observations,
        )

        profile = ChapterProfile(
            profile_id=profile_id_for(character_id, material_id, chapter_no),
            character_id=character_id,
            material_id=material_id,
            chapter_no=chapter_no,
            chapter_title=chapter_title,
            story_line=story,
            turning_point=(raw.turning_point or "").strip(),
            scenes=[s.scene_id for s in scenes],
            observations=observations,
            relations=relations,
            coverage=coverage,
            cache_key=digest_key(
                material_id, character_id, content_hash, chapter_no
            ),
        )
        if on_progress:
            on_progress(
                {
                    "event": "scan.chapter_ok",
                    "chapter_no": chapter_no,
                    "chapter_title": chapter_title,
                    "observations": len(observations),
                    "relations": len(relations),
                }
            )
        return profile

    # ── 内部 ────────────────────────────────────
    async def _fill_missing_kinds(
        self,
        name: str,
        chapter_no: int,
        chapter_text: str,
        dialogue: str,
        aliases: list[str],
        source: str,
        observations: list[ChapterObservation],
        coverage: dict[str, int],
    ) -> None:
        """某一类空了就单独补一次（每章最多补 ``kind_retry_limit`` 类）。"""
        tried = 0
        for field, kind in _KIND_FIELDS:
            if coverage.get(kind.value, 0) > 0:
                continue
            if tried >= self.kind_retry_limit:
                break
            tried += 1
            prompt = KIND_RETRY_PROMPT.format(
                kind_label=kind.value,
                kind_key=field,
                kind_hint=KIND_HINTS.get(kind.value, ""),
                chapter_text=chapter_text,
                confirmed_dialogue=dialogue,
                max_items=MAX_PROMPT_ITEMS,
            )
            raw = None
            for _ in range(2):
                try:
                    raw = await self.structured.generate(
                        _KindOnlyResult,
                        prompt=prompt,
                        system=CHAPTER_SYSTEM,
                        temperature=0.3,
                        strict=False,
                    )
                    break
                except Exception:  # pragma: no cover - 取决于服务端
                    continue
            if raw is None:
                continue
            items = getattr(raw, field, None) or []
            validated = validate_items(
                kind=kind,
                items=items,
                chapter_text=chapter_text,
                aliases=aliases,
                source=source,
            )
            if validated:
                observations.extend(validated[:MAX_ITEMS_PER_KIND])
                coverage[kind.value] = len(validated)


__all__ = [
    "MAX_CHAPTER_CHARS",
    "MAX_ITEMS_PER_KIND",
    "MAX_PROMPT_ITEMS",
    "ChapterProfiler",
    "digest_key",
    "profile_id_for",
]
