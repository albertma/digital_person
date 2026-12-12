"""BU-17 章节优先的人物特性提取 —— 实现层。

把两个部件组合成一个可用的业务模块：

- :class:`ChapterProfiler` —— 章级抽取（Stage ③）
- :class:`ProfileAggregator` —— 跨章聚合（Stage ④）

编排（起任务、并发控制、SSE、落事实）在 IS-14，
本模块只管「抽」和「合」。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.chapter_profile import (
    ChapterObservation,
    ChapterProfile,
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
    ProfileAggregator,
)
from digital_person.core.bu.chapter_profile.title_canonicalizer import (
    TitleCanonicalizer,
)

__all__ = [
    "ChapterObservation",
    "ChapterProfile",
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


class ChapterProfileService(ChapterProfilerBase, ProfileAggregatorBase):
    """BU-17 的组合入口。

    把「抽一章」和「跨章聚合」绑在一起给上层用——
    上层（IS-14）只管编排，不用知道内部有两个部件。

    同时继承两个契约：对上层它既是「抽取器」也是「聚合器」，
    两个接口都可以直接打到它身上。
    """

    def __init__(self, structured: Any, store: Any) -> None:
        self.profiler = ChapterProfiler(structured)
        self.aggregator = ProfileAggregator(store)
        self.canonicalizer = TitleCanonicalizer(structured)

    async def profile_chapter(self, *args: Any, **kwargs: Any) -> ChapterProfile | None:
        return await self.profiler.profile_chapter(*args, **kwargs)

    async def canonicalize_titles(
        self, kind: str, titles: list[str]
    ) -> dict[str, str]:
        """标题归并（Stage ③.5）的透传。"""
        return await self.canonicalizer.canonicalize(kind, titles)

    def aggregate(
        self,
        character_id: str,
        material_id: str,
        profiles: list[ChapterProfile] | None = None,
        aliases: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        return self.aggregator.aggregate(
            character_id, material_id, profiles, aliases=aliases
        )

    @property
    def errors(self) -> list[dict[str, Any]]:
        return self.profiler.errors
