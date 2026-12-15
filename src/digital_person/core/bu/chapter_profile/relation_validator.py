"""关系观察校验 —— 关系链路的证据铁律。

比观察项多三道关，因为关系是**两个人之间**的：

1. **对方真在本章出现**：名字必须能在本章原文里找到。
   防「把别章的人安到这一章」——这是关系抽取最常见的幻觉。
2. **不能是自己**：``target`` 归一到本人别名集就丢掉。
3. **枚举合法**：模型偶尔自造 ``relation_type`` / ``basis``，
   非法值降级为 ``other`` / ``sustained``，而不是整条丢弃。

引文规则与观察项一致：不逐字就丢引文、保留条目，并降级为 ``uncertain``。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.relation import (
    BASIS_LABELS,
    CHANGE_KIND_LABELS,
    POLARITY_LABELS,
    RELATION_TYPE_LABELS,
    RelationObservation,
    RelationType,
    is_plausible_person_name,
)
from digital_person.core.bu.character_scan.presence_index import strip_honorifics

#: 台词/叙述引文的最小长度（与观察项一致）。
MIN_QUOTE_LEN = 4

#: 一章最多保留多少条关系（群像章节可能很多）。
MAX_RELATIONS_PER_CHAPTER = 16


def _coerce_enum(value: Any, labels: dict[str, str], default: str) -> str:
    """枚举值归一：非法值降级，不抛异常。"""
    text = str(value or "").strip()
    return text if text in labels else default


def _coerce_relation_type(value: Any) -> RelationType:
    try:
        return RelationType(str(value or "").strip())
    except ValueError:
        return RelationType.OTHER


def _appears_in_chapter(chapter_text: str, name: str) -> bool:
    """对方名字是否真的出现在本章原文里。

    允许「华生医生」与「华生」互相命中——
    模型经常把称呼写全，而原文里是简称。
    """
    name = (name or "").strip()
    if not name or not chapter_text:
        return False
    if name in chapter_text:
        return True
    stripped = strip_honorifics(name)
    return bool(stripped and stripped != name and stripped in chapter_text)


def validate_relations(
    items: list[Any],
    chapter_text: str,
    aliases: list[str],
    chapter_no: int = 0,
    chapter_title: str = "",
    character_id: str = "",
    material_id: str = "",
    default_source: str = "",
) -> list[RelationObservation]:
    """一批关系观察过三道关。

    返回**合法的**关系观察列表；非法条目直接丢弃。
    """
    out: list[RelationObservation] = []
    seen: set[tuple[str, str, str]] = set()
    alias_set = {a.strip() for a in (aliases or []) if a and a.strip()}
    default_source = (default_source or "").strip()

    for item in items or []:
        target = (getattr(item, "target", "") or "").strip()
        source = (getattr(item, "source", "") or "").strip() or default_source
        if not target or not source:
            continue

        source = strip_honorifics(source) or source
        target = strip_honorifics(target) or target

        # 关 0：两端都必须像「一个人」。
        # 模型偶尔会把车厢号 / 地名 / 国家填进来（「十五号的英国」），
        # 它们会在图上变成莫名其妙的节点。
        if not is_plausible_person_name(source) or not is_plausible_person_name(
            target
        ):
            continue

        # 关 2：两端不能是同一个人。
        if source == target:
            continue
        if target in alias_set and source in alias_set:
            continue

        # 关 1：两端都必须在本章出现（视角人物用默认 source，不再校验）。
        if not _appears_in_chapter(chapter_text, target):
            continue
        if source != default_source and not _appears_in_chapter(
            chapter_text, source
        ):
            continue

        change_kind = _coerce_enum(
            getattr(item, "change_kind", ""), CHANGE_KIND_LABELS, "sustained"
        )
        key = (source, target, change_kind)
        if key in seen:
            continue
        seen.add(key)

        # 关 3：枚举合法；非法值降级。
        quote = (getattr(item, "quote", "") or "").strip()
        strength = "certain"
        if quote:
            if len(quote) < MIN_QUOTE_LEN or quote not in chapter_text:
                quote = ""
                strength = "uncertain"
        else:
            strength = "uncertain"

        is_self = source == default_source or source in alias_set
        out.append(
            RelationObservation(
                character_id=character_id,
                material_id=material_id,
                chapter_no=chapter_no,
                chapter_title=chapter_title,
                source_name=source,
                source_character_id=character_id if is_self else None,
                target_name=target,
                relation_type=_coerce_relation_type(
                    getattr(item, "relation_type", "")
                ),
                label=(getattr(item, "label", "") or "").strip(),
                attitude=(getattr(item, "attitude", "") or "").strip(),
                polarity=_coerce_enum(
                    getattr(item, "polarity", ""), POLARITY_LABELS, "neutral"
                ),  # type: ignore[arg-type]
                change_kind=change_kind,  # type: ignore[arg-type]
                basis=_coerce_enum(
                    getattr(item, "basis", ""), BASIS_LABELS, "other"
                ),  # type: ignore[arg-type]
                summary=(getattr(item, "summary", "") or "").strip(),
                quote=quote,
                strength=strength,  # type: ignore[arg-type]
            )
        )
        if len(out) >= MAX_RELATIONS_PER_CHAPTER:
            break

    return out


__all__ = [
    "MAX_RELATIONS_PER_CHAPTER",
    "MIN_QUOTE_LEN",
    "RELATION_TYPE_LABELS",
    "validate_relations",
]
