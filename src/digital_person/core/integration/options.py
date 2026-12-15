"""IS-12 前端选项服务 —— 把「可选项」统一从后端发给前端。

表现层（Web / Electron）不能直接碰 BU 层与契约层里的常量，
更不应该把类别、标签、模板这些**会变的东西写死在前端**：
后端加一个抽取维度，前端就得跟着改代码，两边必然漂移。

所以这里把所有「枚举型选项」汇成一份 payload：

- 抽取维度（作品通道 / 资料库通道）
- 资料类型
- 线索政策
- 章节骨架模板

前端只管渲染这份数据，**不保留任何写死的列表**。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.chapter_profile import (
    KIND_LABELS,
    ObservationKind,
)
from digital_person.contracts.library import (
    DIMENSION_SPECS,
    FACT_CATEGORY_LABELS,
    LIBRARY_CATEGORY_LABELS,
    LIBRARY_CATEGORIES,
    MATERIAL_CATEGORIES,
    MATERIAL_CATEGORY_LABELS,
    SAVED_DIMENSION_GROUPS,
    STORY_SYNOPSIS_CATEGORY,
)
from digital_person.contracts.relation import (
    BASIS_LABELS,
    CHANGE_KIND_LABELS,
    POLARITY_LABELS,
    RELATION_TYPE_LABELS,
)
from digital_person.contracts.scan import (
    EVENT_KIND_LABELS,
    ROLE_LABELS,
    SCAN_DIMENSION_LABELS,
    VALUE_MARKER_LABELS,
)
from digital_person.contracts.world import (
    EVIDENCE_POLICIES,
    EVIDENCE_POLICY_LABELS,
)
from digital_person.core.bu.character_library import DEFAULT_CATEGORIES
from digital_person.core.bu.character_scan.trait_inducer import (
    DIMENSION_FACT_CATEGORY,
    INDUCTION_DIMENSIONS,
)
from digital_person.core.bu.story_beats.story_beats_base import (
    BEAT_TEMPLATE_LABELS,
    BEAT_TEMPLATES,
)


def _options(
    keys: tuple[str, ...], labels: dict[str, str]
) -> list[dict[str, str]]:
    """类别列表 → 前端要的 ``[{key, label}]``。

    标签缺失时退回到 key 本身——宁可显示英文 key，
    也不要让这一项在界面上凭空消失。
    """
    return [{"key": k, "label": labels.get(k, k)} for k in keys]


def _dimension_options(keys: tuple[str, ...], labels: dict[str, str]) -> list[dict[str, str]]:
    """维度选项：**名称 + 定义 + 用途**。

    只给名称的话，用户勾选时不知道会得到什么；
    只给名称也拦不住提示词与界面各说各话——
    所以定义直接来自 :data:`DIMENSION_SPECS`（权威规格）。
    """
    out: list[dict[str, str]] = []
    for k in keys:
        spec = DIMENSION_SPECS.get(k) or {}
        out.append(
            {
                "key": k,
                "label": spec.get("label") or labels.get(k, k),
                "definition": spec.get("definition", ""),
                "purpose": spec.get("purpose", ""),
            }
        )
    return out


class OptionsService:
    """IS-12 主实现。"""

    def list_all(self) -> dict[str, Any]:
        """返回前端需要的全部选项。"""
        return {
            # 抽取维度：两条通道各一套
            # 作品通道用 BU-13 的 DEFAULT_CATEGORIES——
            # 那才是后端「不指定时默认抽哪几类」的真实口径。
            "fact_categories": _dimension_options(DEFAULT_CATEGORIES, FACT_CATEGORY_LABELS),
            "library_categories": _dimension_options(
                LIBRARY_CATEGORIES + ("story_synopsis",), LIBRARY_CATEGORY_LABELS
            ),
            "library_person_categories": _dimension_options(
                LIBRARY_CATEGORIES, LIBRARY_CATEGORY_LABELS
            ),
            # 资料类型
            "material_categories": _options(
                MATERIAL_CATEGORIES, MATERIAL_CATEGORY_LABELS
            ),
            # 线索政策
            "evidence_policies": _options(
                EVIDENCE_POLICIES, EVIDENCE_POLICY_LABELS
            ),
            # 章节骨架模板（带上节拍数，前端好显示）
            "beat_templates": [
                {
                    "key": key,
                    "label": BEAT_TEMPLATE_LABELS.get(key, key),
                    "beat_count": len(BEAT_TEMPLATES.get(key) or []),
                }
                for key in BEAT_TEMPLATES
            ],
            # 「故事梗概」是**关于文档**的维度，它有专门的展示章节——
            # 前端要把它从普通维度分组里排除掉，这个 key 也由后端告知。
            "story_synopsis_category": STORY_SYNOPSIS_CATEGORY,
            # 人物卡上**已保存**的要素：六个大类。
            # 与上面的抽取维度不是一回事——三观由三个抽取维度合成。
            "saved_dimension_groups": [
                {"key": key, "label": label} for key, label in SAVED_DIMENSION_GROUPS
            ],
            # 深度扫描：归纳维度、事件类型、角色分级、价值信号。
            # 前端不得写死这些 key——后端加一个维度，前端自动跟上。
            "scan_dimensions": [
                {
                    "key": key,
                    "label": SCAN_DIMENSION_LABELS.get(key, key),
                    "fact_category": DIMENSION_FACT_CATEGORY.get(key, key),
                    "definition": (DIMENSION_SPECS.get(key) or {}).get("definition", ""),
                    "purpose": (DIMENSION_SPECS.get(key) or {}).get("purpose", ""),
                }
                for key in INDUCTION_DIMENSIONS
            ],
            # 扫描草稿区里"不是抽取维度"但也要显示标签的类别：
            # 总纲两项 + 章节优先链路新增的长处 / 短处。
            # 前端不得写死这些 key，后端加一项前端自动跟上。
            "profile_fact_categories": [
                {"key": "profile_overview", "label": "人物总纲"},
                {"key": "profile_throughline", "label": "行事主线"},
                {"key": "behavior_habit", "label": "行为习惯"},
                {"key": "strength", "label": "长处"},
                {"key": "weakness", "label": "短处"},
            ],
            "scan_event_kinds": _options(
                tuple(EVENT_KIND_LABELS.keys()), EVENT_KIND_LABELS
            ),
            "scan_roles": _options(tuple(ROLE_LABELS.keys()), ROLE_LABELS),
            "scan_value_markers": _options(
                tuple(VALUE_MARKER_LABELS.keys()), VALUE_MARKER_LABELS
            ),
            # 章节档案的观察种类：顺序与中文名都由后端下发——
            # 前端不得写死这些 key（写死就等于绕过接口，后端加一项前端就漏一项）。
            "chapter_observation_kinds": [
                {"key": kind.value, "label": KIND_LABELS.get(kind.value, kind.value)}
                for kind in ObservationKind
            ],
            # 人物关系图谱的枚举：类型 / 变化 / 起因 / 倾向。
            # 前端不写死任何一条——后端加一种关系，界面自动跟上。
            "relation_types": _options(
                tuple(RELATION_TYPE_LABELS), RELATION_TYPE_LABELS
            ),
            "relation_change_kinds": _options(
                tuple(CHANGE_KIND_LABELS), CHANGE_KIND_LABELS
            ),
            "relation_bases": _options(tuple(BASIS_LABELS), BASIS_LABELS),
            "relation_polarities": _options(
                tuple(POLARITY_LABELS), POLARITY_LABELS
            ),
        }
