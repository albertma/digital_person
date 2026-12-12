"""Stage ③ 结构化：场景 → 事件账本。

**核心思想：先抽事件，再归纳要素。**

事件是客观的——「他打开了箱子」，核验起来很简单；
要素是归纳结论——「他很谨慎」，直接从原文里抽必然套话。

所以把难题拆成两步：
这一步只做低幻觉的事实抽取，下一步才做归纳。

## 校验：这里才是「张冠李戴」的防线

模型的输出要过四道关，任何一道不过就丢弃：

1. **引文逐字**：不在本批次原文里的引文 → 丢弃（铁律，不放宽）。
2. **actor 白名单**：actor 必须在别名集里 → 否则丢弃。
3. **说话人核对**：台词类事件如果能在 Stage ② 的归属表里
   找到同一条引语、而归属表里的说话人不是目标人物 → 丢弃。
   **这是最关键的一条。**
4. **转述降级**：台词类事件的引文如果根本不在引号里 → 降级成行为。

另外：归属表里查不到归属的台词不丢弃，但标 ``uncertain``，
让下游知道这条的把握程度。
"""

from __future__ import annotations

import hashlib
import re
from typing import Any

from pydantic import BaseModel, Field

from digital_person.contracts.scan import (
    CharacterEvent,
    Scene,
    SpeakerLine,
)
from digital_person.core.bu.character_scan.presence_index import (
    canonical_token,
    detect_value_marker,
    find_quote_owner,
)
from digital_person.core.bu.character_scan.prompts import (
    ALGORITHM_VERSION,
    EVENT_PROMPT,
    EVENT_SYSTEM,
    PROMPT_VERSION,
)
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)

#: 批次默认包含几个场景
DEFAULT_BATCH_SIZE = 5
#: 一批正文的字符上限（超了就提前截断）
DEFAULT_BATCH_MAX_CHARS = 8000


class _EventItem(BaseModel):
    """模型输出的单条事件。"""

    scene_id: str = Field(default="", description="所属场景 id")
    actor: str = Field(default="", description="行为主体；不确定写 other")
    kind: str = Field(default="action", description="事件类型")
    summary: str = Field(default="", description="一句话概括")
    quote: str = Field(..., description="逐字原文（必填）")
    target: str = Field(default="", description="动作对象")
    outcome: str = Field(default="", description="结果")
    time_marker: str = Field(default="", description="原文里的时间线索")


class _EventResult(BaseModel):
    """一次事件抽取的输出。"""

    events: list[_EventItem] = Field(default_factory=list)


def batch_scenes(
    scenes: list[Scene],
    batch_size: int = DEFAULT_BATCH_SIZE,
    max_chars: int = DEFAULT_BATCH_MAX_CHARS,
) -> list[list[Scene]]:
    """按叙事顺序分批。

    批次之间**不重叠**——重叠会导致同一事件被抽两次，
    然后在合并时互相污染。
    """
    batches: list[list[Scene]] = []
    current: list[Scene] = []
    size = 0
    for scene in scenes:
        length = len(scene.text)
        if current and (
            len(current) >= batch_size or size + length > max_chars
        ):
            batches.append(current)
            current = []
            size = 0
        current.append(scene)
        size += length
    if current:
        batches.append(current)
    return batches


def batch_key(
    material_id: str,
    content_hash: str,
    scenes: list[Scene],
    prompt_version: str = PROMPT_VERSION,
    algorithm_version: str = ALGORITHM_VERSION,
) -> str:
    """批次的缓存键。

    参与计算的东西：正文哈希 + 批次里的场景 id + 提示词版本 + 算法版本。

    任何一项变了，这个批次就要重跑。
    提示词版本管「模型看到什么」，算法版本管「我们怎么校验」——
    两者都会改变结果，缺一不可。
    """
    ids = ",".join(s.scene_id for s in scenes)
    raw = (
        f"{content_hash}:{material_id}:{ids}:{prompt_version}:{algorithm_version}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _normalize_quote(quote: str) -> str:
    """剥掉引文外层的引号。

    模型有时候会把引号一起返回（``“你也来了。”``），
    有时候只返回内容（``你也来了。``）。
    两种写法都逐字，但**混在一起**会让：
    - 事件引文看起来一会儿带引号一会儿不带；
    - 与对话归属表的比对变难（归属表存的是引号**内**的内容）。

    统一成「引号内的内容」。
    """
    text = (quote or "").strip()
    for _ in range(2):
        if len(text) >= 2 and text[0] in "“" and text[-1] in "”":
            text = text[1:-1].strip()
        elif len(text) >= 2 and text[0] == '"' and text[-1] == '"':
            text = text[1:-1].strip()
        else:
            break
    return text


def _quote_in(quote: str, corpus: str) -> bool:
    """引文是否**逐字**出现在语料里。"""
    if not quote or not quote.strip():
        return False
    return quote.strip() in corpus


def _quoted_spans(text: str) -> list[str]:
    """场景里所有引号内的内容。"""
    return [m.group(1) for m in re.finditer(r"“([^”]{1,400})”", text)]


def _find_speaker(
    quote: str, lines: list[SpeakerLine]
) -> SpeakerLine | None:
    """在归属表里找这条引语是谁说的。

    匹配方式：**互为子串**——事件引文是原句的截短也算命中。
    """
    q = quote.strip()
    if not q:
        return None
    for line in lines:
        lq = line.quote.strip()
        if not lq:
            continue
        if q == lq or q in lq or lq in q:
            return line
    return None


def _event_id(character_id: str, scene_id: str, quote: str) -> str:
    raw = f"{character_id}:{scene_id}:{quote}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


class EventLedger:
    """Stage ③ 主实现。"""

    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured
        #: 最近一次批次抽取的错误。
        #: 「这个批次抽出 0 条事件」有两种完全不同的原因：
        #: 真的没有，和调用挂了。必须能分开。
        self.last_error: str = ""

    async def extract_batch(
        self,
        name: str,
        scenes: list[Scene],
        aliases: list[str],
        speaker_lines: dict[str, list[SpeakerLine]],
    ) -> list[CharacterEvent]:
        """抽一批场景的事件，返回**已校验**的事件。"""
        if not scenes:
            return []
        blocks = "\n\n".join(
            f"[{s.scene_id} · 第{s.chapter_no}章]\n{s.text}" for s in scenes
        )
        prompt = EVENT_PROMPT.format(name=name, scenes=blocks)
        try:
            raw = await self.structured.generate(
                _EventResult,
                prompt=prompt,
                system=EVENT_SYSTEM,
                temperature=0.1,
                strict=False,
            )
        except Exception as exc:
            # 批次失败不该让整条链路崩——但必须记下来。
            # 静默失败会表现为「那几章没抽出事件」，
            # 看的人会以为那几章没内容。
            self.last_error = str(exc)
            return []
        self.last_error = ""

        corpus = "\n".join(s.text for s in scenes)
        by_id = {s.scene_id: s for s in scenes}
        # 别名 → 规范名：用来判断「模型说的名字」和「原文里的说话人」
        # 是不是同一个人（中文小说里前者往往是简称）。
        alias_map = {alias: name for alias in aliases}

        out: list[CharacterEvent] = []
        for item in raw.events:
            event = self._validate(
                item, by_id, corpus, alias_map, name, speaker_lines
            )
            if event is not None:
                out.append(event)
        return out

    def _validate(
        self,
        item: _EventItem,
        by_id: dict[str, Scene],
        corpus: str,
        alias_map: dict[str, str],
        target_name: str,
        speaker_lines: dict[str, list[SpeakerLine]],
    ) -> CharacterEvent | None:
        """四道关。任何一道不过就丢弃。"""
        quote = _normalize_quote(item.quote or "")

        # 关 1：引文逐字（铁律）
        if not _quote_in(quote, corpus):
            return None

        scene = by_id.get(item.scene_id)
        if scene is None:
            # 模型没给或给错了 scene_id：尝试按引文定位唯一场景
            candidates = [s for s in by_id.values() if quote in s.text]
            if len(candidates) != 1:
                return None
            scene = candidates[0]

        actor = (item.actor or "").strip()
        kind = (item.kind or "action").strip()

        # 关 2：actor 白名单（归一后比对，简称/带称号都能认出）
        actor_canonical = canonical_token(actor, alias_map)
        if actor_canonical is None:
            return None
        target_canonical = canonical_token(target_name, alias_map) or target_name
        if actor_canonical != target_canonical:
            # 写的是别人 → 丢弃（张冠李戴的第一道防线）
            return None

        attribution = "certain"

        if kind == "dialogue":
            quoted = _quoted_spans(scene.text)
            inside = any(q in quote or quote in q for q in quoted)
            if not inside:
                # 关 4：转述不是台词 → 降级成行为
                kind = "action"
            else:
                lines = speaker_lines.get(scene.scene_id, [])
                line = _find_speaker(quote, lines)
                if line is not None:
                    # 关 3：说话人核对
                    speaker_canonical = canonical_token(line.speaker, alias_map)
                    if speaker_canonical is None:
                        # 归属表里这个说话人不是目标人物 → 丢弃
                        return None
                    if speaker_canonical != target_canonical:
                        return None
                else:
                    # 归属表里查不到 → 再用「这句话实际是谁说的」查一次。
                    #
                    # 别名驱动的归属表只能回答「这句是不是他说的」，
                    # 回答不了「这句明明是**别人**说的」——
                    # 而后者才是张冠李戴的主要形态。
                    owner = find_quote_owner(scene.text, quote, list(alias_map.values()))
                    if owner is not None:
                        owner_canonical = canonical_token(owner, alias_map)
                        if owner_canonical is None:
                            # 归属表确认是别人 → 丢弃
                            return None
                        if owner_canonical != target_canonical:
                            return None
                        attribution = "uncertain"
                    else:
                        # 归属表里查不到 → 不丢弃，但标弱
                        attribution = "uncertain"

        value_marker = detect_value_marker(f"{item.summary} {quote}")

        speech_features: dict[str, Any] = {}
        if kind == "dialogue":
            speech_features = {
                "length": len(quote),
                "ends_question": quote.rstrip().endswith(("？", "?")),
                "exclaim": "！" in quote,
            }

        return CharacterEvent(
            event_id=_event_id(target_name, scene.scene_id, quote),
            character_id=target_name,
            material_id=scene.material_id,
            scene_id=scene.scene_id,
            chapter_no=scene.chapter_no,
            seq=scene.seq,
            actor=actor,
            kind=kind,  # type: ignore[arg-type]
            target=(item.target or "").strip(),
            summary=(item.summary or "").strip(),
            quote=quote,
            outcome=(item.outcome or "").strip(),
            time_marker=(item.time_marker or "").strip(),
            value_marker=value_marker,
            speech_features=speech_features,
            attribution=attribution,  # type: ignore[arg-type]
        )
