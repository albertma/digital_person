"""观察项校验 —— 证据铁律在这一层的落地。

四道关：

1. **引文逐字**：必须出现在本章原文里。
2. **归属**：确证是别人说的 → 丢掉引文。
3. **归属查不出** → 保留但标 ``uncertain``。
4. **标题非空**：没标题的条目没有意义。

## 为什么「丢掉引文但保留条目」

一条观察项的价值主要在**标题 + 说明**（「连环短问推进」），
引文是**佐证**。引文不真时把引文丢掉，比整条丢掉损失小；
而条目仍会被后续的**跨章复现门槛**筛——
只在单章出现、又没有引文佐证的条目，本来也不该成为稳定结论。
"""

from __future__ import annotations

from digital_person.contracts.chapter_profile import (
    ChapterObservation,
    ObservationKind,
)
from digital_person.core.bu.character_scan.presence_index import attribute_quote

#: 台词证据的最小长度。
#:
#: 太短（「好。」「是。」）无法供人核验，也不能说明什么习惯。
MIN_QUOTE_LEN = 4


def is_dialogue_quote(chapter_text: str, quote: str) -> bool:
    """这条引文是不是**台词**形态（被引号包着）。

    台词证据必须能确认是本人说的；
    叙述证据只要求「附近提到本人」——那是另一套判据。
    """
    if not quote:
        return False
    for left, right in (("“", "”"), ("「", "」"), ("『", "』")):
        if left in quote and right in quote:
            return True
    return False


def validate_observation(
    kind: ObservationKind,
    title: str,
    detail: str,
    quote: str,
    scene_id: str,
    source: str,
    chapter_text: str,
    aliases: list[str],
) -> ChapterObservation | None:
    """一条观察项过四道关。

    返回 ``None`` 表示这条根本不该留下（标题为空）。
    """
    title = (title or "").strip()
    if not title:
        return None

    quote = (quote or "").strip()
    strength = "certain"

    if quote:
        if len(quote) < MIN_QUOTE_LEN:
            quote = ""
        elif quote not in chapter_text:
            # 关 1：引文不逐字 → 丢掉引文（条目保留）
            quote = ""
        else:
            # 关 2 / 3：归属
            status, _who = attribute_quote(chapter_text, quote, aliases)
            if status == "other":
                # 确证是别人说的 → 丢掉引文。
                # 这一层是防张冠李戴的关键：
                # 章级摘要是后面所有结论的输入，
                # 混进一句别人的话，后面全跟着错。
                quote = ""
            elif status == "unknown":
                # 查不出 → 保留但降级。
                # 丢掉就看不出「到底哪部分是猜的」；
                # 而且聚合时 uncertain 不计入「确证数」。
                strength = "uncertain"

    return ChapterObservation(
        kind=kind,
        title=title,
        detail=(detail or "").strip(),
        quote=quote,
        scene_id=scene_id,
        source=source,
        strength=strength,
    )


def validate_items(
    kind: ObservationKind,
    items: list,
    chapter_text: str,
    aliases: list[str],
    scene_hint: str = "",
    source: str = "",
) -> list[ChapterObservation]:
    """一批观察项过四道关。"""
    out: list[ChapterObservation] = []
    seen: set[str] = set()
    for item in items or []:
        title = getattr(item, "title", "") or ""
        quote = getattr(item, "quote", "") or ""
        # 同一章里重复的条目只留一条（模型偶尔会复读）
        key = f"{title}|{quote}"
        if key in seen:
            continue
        seen.add(key)
        obs = validate_observation(
            kind=kind,
            title=title,
            detail=getattr(item, "detail", "") or "",
            quote=quote,
            scene_id=scene_hint,
            source=source,
            chapter_text=chapter_text,
            aliases=aliases,
        )
        if obs is not None:
            out.append(obs)
    return out
