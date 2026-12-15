"""人物总纲事实 —— 两条扫描链路共用的落库格式。

为什么单独抽出来
----------------

「人物总纲」不是第七个维度大类，它是**独立段落**：

- 总纲段落（``profile_overview``）→ 整段替换人物卡的 ``profile.overview``；
- 行事主线（``profile_throughline``）→ 按名 upsert 进 ``profile.throughlines``。

事件优先链路（IS-13）与章节优先链路（IS-14）都要产出它，
但落库的形状必须**完全一致**——否则保存到人物卡时两条链路行为不同。

所以落库逻辑放这里，两条链路都调它。
"""

from __future__ import annotations

import hashlib
from typing import Any

from digital_person.contracts.library import ExtractedFact

#: 深度扫描通道的事实来源标记。
SCAN_SOURCE_KIND = "scan"

#: 维度 key → 中文名（模型在主线的 ``dimensions`` 里填中文名）。
DIMENSION_NAMES: dict[str, str] = {
    "trait": "性格",
    "values": "价值观",
    "worldview": "世界观",
    "life_philosophy": "人生观",
    "behavior_habit": "行为习惯",
    "thinking_habit": "思考习惯",
    "speech_habit": "表达习惯",
    "case": "经验",
    "experience": "经历",
    "strength": "长处",
    "weakness": "短处",
}


def profile_fact_id(character_id: str, category: str, title: str) -> str:
    """总纲事实的稳定主键。

    同一人物 + 同一类别 + 同一标题 → 同一个 id，
    重跑覆盖而不是叠加。
    """
    raw = f"{character_id}:{category}:{title}:{SCAN_SOURCE_KIND}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def build_profile_facts(
    character_id: str,
    material_id: str,
    profile: dict[str, Any],
    created_at: str = "",
) -> list[ExtractedFact]:
    """把总纲结果变成两种形状的事实。

    - ``profile_overview``：整段文字（人物总纲）；
    - ``profile_throughline``：一条一条的因果链（行事主线）。

    主线的 ``detail`` 里带了「（来自 思考习惯、价值观）」「（第 5、8 章）」
    这类**来源标注**——那是写给人看的；保存时
    ``apply_extracted_to_card`` 会把它们拆回结构化字段。
    """
    overview = (profile.get("overview") or "").strip()
    lines = profile.get("throughlines") or []
    if not overview and not lines:
        return []

    facts: list[ExtractedFact] = []
    if overview:
        facts.append(
            ExtractedFact(
                fact_id=profile_fact_id(
                    character_id, "profile_overview", "人物总纲"
                ),
                character_id=character_id,
                material_id=material_id,
                category="profile_overview",
                title="人物总纲",
                detail=overview,
                evidence=[],
                source_kind=SCAN_SOURCE_KIND,
                created_at=created_at,
            )
        )
    for line in lines:
        title = (line.get("title") or "").strip()
        chain = (line.get("chain") or "").strip()
        if not title or not chain:
            continue
        dims = [
            DIMENSION_NAMES.get(d, d) for d in (line.get("dimensions") or [])
        ]
        extra = ""
        if dims:
            extra += "（来自 " + "、".join(dims) + "）"
        chapters = line.get("chapters") or []
        if chapters:
            extra += "（第 " + "、".join(str(c) for c in chapters) + " 章）"
        facts.append(
            ExtractedFact(
                fact_id=profile_fact_id(
                    character_id, "profile_throughline", title
                ),
                character_id=character_id,
                material_id=material_id,
                category="profile_throughline",
                title=title,
                detail=(chain + extra).strip(),
                evidence=list(line.get("evidence") or []),
                source_kind=SCAN_SOURCE_KIND,
                created_at=created_at,
            )
        )
    return facts
