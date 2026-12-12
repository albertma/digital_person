"""BU-17 章节优先的人物特性提取。

把「提取人物特性」从「事件优先 + 全局归纳」改成
「**章节优先** + 跨章聚合」：

    旧：场景 → 事件账本（扁平）→ 拼接故事线 → 全局分维度归纳（8 次）
    新：场景 → 章级人物档案（每章 1 次，产出全部维度）→ 跨章聚合（规则）

核心差别：

- 维度之间**互相看不见** → 一次调用里全都看得见；
- 三观盯着孤立台词 → 三观从「故事线 + 语言 + 行为」综合；
- 「稳定特质」靠模型判断 → **SQL 判定**（几个章节复现）。

详见 `docs/chapter-first-extraction-design.md`。
"""

from digital_person.core.bu.chapter_profile.chapter_profile import (
    ChapterProfileService,
)
from digital_person.core.bu.chapter_profile.chapter_profile_base import (
    ChapterProfilerBase,
    ProfileAggregatorBase,
    TitleCanonicalizerBase,
)
from digital_person.core.bu.chapter_profile.chapter_profiler import (
    ChapterProfiler,
    digest_key,
    profile_id_for,
)
from digital_person.core.bu.chapter_profile.observation_validator import (
    validate_observation,
)
from digital_person.core.bu.chapter_profile.profile_aggregator import (
    RECUR_THRESHOLD,
    ProfileAggregator,
)
from digital_person.core.bu.chapter_profile.title_canonicalizer import (
    TitleCanonicalizer,
)

__all__ = [
    "RECUR_THRESHOLD",
    "ChapterProfileService",
    "ChapterProfiler",
    "ChapterProfilerBase",
    "ProfileAggregator",
    "ProfileAggregatorBase",
    "TitleCanonicalizer",
    "TitleCanonicalizerBase",
    "digest_key",
    "profile_id_for",
    "validate_observation",
]
