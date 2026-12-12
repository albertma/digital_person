"""Stage ③.5 —— 章级摘要。

这是事件账本与人物要素之间的**中间表示**：

    扁平事件清单 ──✗──> 维度结论
    扁平事件清单 ──> 章级摘要 ──> 拼接成故事线 ──> 维度结论

## 为什么必须多出这一层

旧链路是「每 5 个场景抽一次事件 → 把全书几百条事件一次性喂给归纳模型」。
从真实书实测暴露三个问题：

1. **事件是碎的**。「他检查了窗框」「他问了玛丽」——单看事件，
   模型推不出「这一章他在收网」。事件丢掉了**因果和顺序**。
2. **批次跨章**。每 5 个场景一批，第 3 章结尾和第 4 章开头可能在
   同一批里，模型看到的是一个没有章节边界的片段。
3. **没有中间层**。碎事件直接跳到「观察入微」这种抽象结论，
   中间那条叙事线丢了——结论于是变成对事件的复述。

用户的原始要求就是这三步：

    总结每章相关人物的故事 / 对话 / 行动 → 拼接起来 → 再总结

这个模块负责第一步，:func:`build_storyline` 负责第二步，
:class:`TraitInducer` 用拼接结果做第三步。

## 规则与模型的分工

- **规则**（可判定的）：哪一章有哪些场景、哪些事件、哪些台词是本人说的。
- **模型**（高层归纳）：这一章的**故事**怎么讲、哪些行动是关键。

台词归属仍然走 Stage ② 的结论，不交给模型猜。
"""

from __future__ import annotations

import hashlib
from typing import Any, Callable

from digital_person.contracts.scan import (
    ChapterDigest,
    ChapterDialogue,
    CharacterEvent,
    Scene,
)
from digital_person.core.bu.character_scan.presence_index import attribute_quote
from digital_person.core.bu.character_scan.prompts import (
    ALGORITHM_VERSION,
    DIGEST_PROMPT,
    DIGEST_SYSTEM,
    PROMPT_VERSION,
)
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)
from pydantic import BaseModel, Field


class _DialogueItem(BaseModel):
    """模型输出的一句台词。"""

    quote: str = Field(default="", description="逐字原文")
    gist: str = Field(default="", description="这句话在讲什么 / 起了什么作用")


class _DigestResult(BaseModel):
    """模型输出的一章摘要。"""

    story: str = Field(default="", description="这一章围绕他发生了什么")
    dialogue: list[_DialogueItem] = Field(default_factory=list)
    actions: list[str] = Field(default_factory=list)
    outcome: str = Field(default="", description="这一章的落点或转折")

#: 一章正文给模型看的字符上限。
#:
#: 超长章节（有些书一章两三万字）全塞进去既超上下文，
#: 也被稀释重点。截断时保留开头和结尾——
#: 一章的「起」和「落」比中间的过渡段落重要。
MAX_CHAPTER_CHARS = 12000

#: 一章最多保留几条台词。
MAX_DIALOGUE_PER_CHAPTER = 4

#: 一章最多保留几个行动。
MAX_ACTIONS_PER_CHAPTER = 6


def digest_id(character_id: str, material_id: str, chapter_no: int) -> str:
    """章级摘要的主键。"""
    raw = f"{character_id}:{material_id}:{chapter_no}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def digest_key(
    material_id: str,
    content_hash: str,
    chapter_no: int,
    prompt_version: str = PROMPT_VERSION,
    algorithm_version: str = ALGORITHM_VERSION,
) -> str:
    """章级摘要的缓存键。

    和事件批次一样，正文哈希 / 提示词版本 / 算法版本都参与——
    任何一项变了，这一章的摘要就作废。
    """
    raw = (
        f"digest:{content_hash}:{material_id}:{chapter_no}:"
        f"{prompt_version}:{algorithm_version}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def group_by_chapter(scenes: list[Scene]) -> dict[int, list[Scene]]:
    """场景按章分组（保持叙事顺序）。

    ``chapter_no`` 为 0 表示这本书没有章节结构——
    整篇当成一章，用 1 表示。
    """
    out: dict[int, list[Scene]] = {}
    for scene in scenes:
        key = scene.chapter_no or 1
        out.setdefault(key, []).append(scene)
    for key in out:
        out[key].sort(key=lambda s: s.seq)
    return out


def _truncate(text: str, limit: int = MAX_CHAPTER_CHARS) -> str:
    """超长章节的截断：留头 + 留尾。

    只留开头会丢掉这一章的转折；
    只留结尾会不知道事情从哪儿起的。
    """
    if len(text) <= limit:
        return text
    half = limit // 2
    return text[:half] + "\n…（中间省略）…\n" + text[-half:]


def _format_chapter_text(scenes: list[Scene]) -> str:
    body = "\n".join(s.text for s in scenes)
    return _truncate(body)


def _format_events(events: list[CharacterEvent]) -> str:
    """把这一章的事件按叙事顺序排给模型看。"""
    lines: list[str] = []
    for idx, ev in enumerate(sorted(events, key=lambda e: e.seq), start=1):
        head = f"[E{idx}] {ev.kind}"
        if ev.target:
            head += f" → {ev.target}"
        lines.append(head)
        if ev.summary:
            lines.append(f"      {ev.summary}")
        if ev.quote:
            lines.append(f"      原文：“{ev.quote}”")
        if ev.outcome:
            lines.append(f"      结果：{ev.outcome}")
    return "\n".join(lines) if lines else "（这一章没有抽取到事件）"


def _format_speaker_lines(
    scenes: list[Scene], events: list[CharacterEvent], aliases: list[str]
) -> str:
    """这一章里**能确认是本人说的**台词。

    直接把归属结论摆在模型面前：它不需要猜谁在说话，
    只需要判断这些台词在故事里起了什么作用。
    """
    seen: set[str] = set()
    mine: list[str] = []
    for ev in events:
        quote = (ev.quote or "").strip()
        if not quote or quote in seen:
            continue
        if ev.kind != "dialogue":
            continue
        seen.add(quote)
        mine.append(f"「{quote}」")
        if len(mine) >= MAX_DIALOGUE_PER_CHAPTER:
            break
    if not mine:
        return "（这一章没有确认到本人的台词）"
    return "\n".join(mine)


class ChapterDigester:
    """把一个章节压成一段「故事 / 对话 / 行动 / 落点」。

    单位是**章 × 人物**：同一章对不同人物会给出不同的摘要，
    因为「他这一章经历了什么」因人而异。
    """

    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured
        #: 失败记录（章号 + 原因），供覆盖度报告使用。
        self.errors: list[dict[str, Any]] = []
        #: 上一章模型的原始输出（测试用）。
        self.last_raw: Any = None
        #: 本轮命中缓存的章数。
        self.cached_chapters = 0

    async def digest_material(
        self,
        name: str,
        character_id: str,
        material_id: str,
        scenes: list[Scene],
        events: list[CharacterEvent],
        aliases: list[str] | None = None,
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        content_hash: str = "",
        cached: dict[int, ChapterDigest] | None = None,
    ) -> list[ChapterDigest]:
        """一份资料的所有章级摘要。

        ``cached`` 是「上一轮已经算好的摘要」，按章号索引。
        命中缓存的章直接复用——一章一次模型调用，
        一本书几十章，重扫一次不能全重跑。
        """
        self.errors = []
        self.cached_chapters = 0
        by_chapter = group_by_chapter(scenes)
        by_chapter_events: dict[int, list[CharacterEvent]] = {}
        for ev in events:
            key = ev.chapter_no or 1
            by_chapter_events.setdefault(key, []).append(ev)

        out: list[ChapterDigest] = []
        total = len(by_chapter)
        for done, chapter_no in enumerate(sorted(by_chapter), start=1):
            chapter_scenes = by_chapter[chapter_no]
            chapter_events = by_chapter_events.get(chapter_no, [])
            title = chapter_scenes[0].chapter_title if chapter_scenes else ""
            if on_progress:
                on_progress(
                    {
                        "event": "scan.chapter_digest",
                        "chapter_no": chapter_no,
                        "chapter_title": title,
                        "index": done,
                        "total": total,
                    }
                )
            # 增量缓存命中？
            key = digest_key(material_id, content_hash, chapter_no)
            hit = (cached or {}).get(chapter_no)
            if hit is not None and hit.cache_key == key:
                hit.chapter_title = title
                out.append(hit)
                self.cached_chapters += 1
                if on_progress:
                    on_progress(
                        {
                            "event": "scan.digest_cached",
                            "chapter_no": chapter_no,
                            "chapter_title": title,
                            "index": done,
                            "total": total,
                        }
                    )
                continue

            digest = await self._digest_chapter(
                name,
                character_id,
                material_id,
                chapter_no,
                title,
                chapter_scenes,
                chapter_events,
                aliases or [],
                cache_key=key,
            )
            if digest is not None:
                out.append(digest)
        return out

    async def _digest_chapter(
        self,
        name: str,
        character_id: str,
        material_id: str,
        chapter_no: int,
        chapter_title: str,
        scenes: list[Scene],
        events: list[CharacterEvent],
        aliases: list[str],
        cache_key: str = "",
    ) -> ChapterDigest | None:
        chapter_text = _format_chapter_text(scenes)
        # 人物整章没出场 → 没有可摘的东西，跳过（记一笔，不是失败）。
        if not events:
            self.errors.append(
                {
                    "chapter_no": chapter_no,
                    "kind": "no_events",
                    "error": "这一章没有抽取到该人物的事件",
                }
            )
            return None

        prompt = DIGEST_PROMPT.format(
            name=name,
            chapter_no=chapter_no,
            chapter_title=chapter_title or "（无标题）",
            chapter_text=chapter_text,
            events=_format_events(events),
            dialogue=_format_speaker_lines(scenes, events, aliases),
        )
        raw = None
        last_error: Exception | None = None
        for _ in range(2):
            try:
                raw = await self.structured.generate(
                    _DigestResult,
                    prompt=prompt,
                    system=DIGEST_SYSTEM,
                    temperature=0.3,
                    strict=False,
                )
                last_error = None
                break
            except Exception as exc:  # pragma: no cover - 取决于服务端
                last_error = exc
        self.last_raw = raw
        if raw is None:
            self.errors.append(
                {
                    "chapter_no": chapter_no,
                    "kind": "failed",
                    "error": str(last_error),
                }
            )
            return None

        digest = self._review(
            raw, character_id, material_id, chapter_no, chapter_title,
            chapter_text, scenes, events, aliases, cache_key,
        )
        if digest is None:
            self.errors.append(
                {
                    "chapter_no": chapter_no,
                    "kind": "failed",
                    "error": "摘要不合格（引文校验全不通过或内容为空）",
                }
            )
        return digest

    def _review(
        self,
        raw: Any,
        character_id: str,
        material_id: str,
        chapter_no: int,
        chapter_title: str,
        chapter_text: str,
        scenes: list[Scene],
        events: list[CharacterEvent],
        aliases: list[str],
        cache_key: str = "",
    ) -> ChapterDigest | None:
        """校验模型输出：台词必须逐字、且必须是本人说的。

        这是**证据铁律在这一层的落地**：
        章级摘要是后面所有结论的输入，
        它里面混进一句别人的台词，后面全跟着错。
        """
        story = (raw.story or "").strip()
        outcome = (raw.outcome or "").strip()
        if not story:
            return None

        dialogue: list[ChapterDialogue] = []
        # 事件账本已经判定为「本人说的」的台词。
        #
        # 账本会把**确证是别人说的**台词丢掉（张冠李戴的第一道防线），
        # 所以出现在这里的台词，账本没有发现它是别人的。
        confirmed = {
            (e.quote or "").strip()
            for e in events
            if e.kind == "dialogue" and (e.quote or "").strip()
        }
        for item in raw.dialogue or []:
            quote = (item.quote or "").strip()
            if not quote:
                continue
            if quote not in chapter_text:
                continue
            # 只有**两种情况**才认这条台词：
            #   ① 事件账本判定它是本人说的；
            #   ② 归属检查给出确证（target）。
            #
            # 「查不出来」（unknown）**不算**。
            # 摘要阶段模型读的是**原文**，它可以自己挑一句别人的话；
            # 放行 unknown 就等于把张冠李戴从摘要层一路传到结论层。
            # 实测踩到过：第 1 章把德贝汉小姐的台词
            # 「是的，是的，十分重大。我──我必须赶上那趟车。」
            # 当成波洛的话收了进来。
            if quote not in confirmed:
                status, _who = attribute_quote(chapter_text, quote, aliases)
                if status != "target":
                    continue
            dialogue.append(
                ChapterDialogue(quote=quote, gist=(item.gist or "").strip())
            )
            if len(dialogue) >= MAX_DIALOGUE_PER_CHAPTER:
                break

        actions = [
            a.strip() for a in (raw.actions or []) if (a or "").strip()
        ][:MAX_ACTIONS_PER_CHAPTER]

        return ChapterDigest(
            digest_id=digest_id(character_id, material_id, chapter_no),
            character_id=character_id,
            material_id=material_id,
            chapter_no=chapter_no,
            chapter_title=chapter_title,
            story=story,
            dialogue=dialogue,
            actions=actions,
            outcome=outcome,
            scenes=[s.scene_id for s in scenes],
            events=[e.event_id for e in events],
            created_at="",
            cache_key=cache_key,
        )


def build_storyline(
    digests: list[ChapterDigest], max_chars: int = 24000
) -> str:
    """**第二步：拼接。**

    把章级摘要按叙事顺序拼成一条故事线。

    为什么不是简单 ``"\\n".join(...)``：
    长篇拼完会超上下文。超了要**按章分组压缩**（把相邻几章并成一段），
    而不是从头截断——从头截断等于只讲了前半本书。

    这里是最后一道保险：:func:`build_storyline` 必须保证
    开头、中间、结尾都还在。
    """
    ordered = sorted(digests, key=lambda d: (d.material_id, d.chapter_no))
    if not ordered:
        return ""
    full = "\n\n".join(d.to_storyline_text() for d in ordered)
    if len(full) <= max_chars:
        return full

    # 超长 → 相邻章分组，每组只保留「故事首句 + 落点」。
    group_size = 2
    while group_size <= 16:
        groups: list[str] = []
        for start in range(0, len(ordered), group_size):
            chunk = ordered[start : start + group_size]
            head = f"【第{chunk[0].chapter_no}~{chunk[-1].chapter_no}章】"
            body = []
            for d in chunk:
                first = d.story.split("。")[0]
                line = f"第{d.chapter_no}章：{first}"
                if d.outcome:
                    line += f"（落点：{d.outcome.split('。')[0]}）"
                body.append(line)
            groups.append(head + "\n" + "\n".join(body))
        text = "\n\n".join(groups)
        if len(text) <= max_chars:
            return text
        group_size *= 2
    return text
