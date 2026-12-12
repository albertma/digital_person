"""BU-17 章节优先的人物特性提取 —— 契约层。

只声明「有什么」，不声明「怎么做」。
实现层见 :mod:`digital_person.core.bu.chapter_profile.chapter_profile`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Callable

from digital_person.contracts.chapter_profile import (
    ChapterObservation,
    ChapterProfile,
)
from digital_person.contracts.scan import Scene, SpeakerLine


class ChapterProfilerBase(ABC):
    """章级抽取器。

    **每章一次模型调用**，一次产出全部维度——
    这是新链路与旧链路最本质的差别。
    """

    #: 失败记录（章号 + 原因），供覆盖度报告使用。
    errors: list[dict[str, Any]]

    @abstractmethod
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
        """抽一章。

        失败返回 ``None``，并把原因写进 :attr:`errors`——
        **不能静默**：静默的表现是「这一章没有内容」。
        """


class ProfileAggregatorBase(ABC):
    """跨章聚合。"""

    @abstractmethod
    def aggregate(
        self,
        character_id: str,
        material_id: str,
        profiles: list[ChapterProfile] | None = None,
        aliases: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """各维度（事实分类）的聚合结论。

        另含两个特殊键：``weak``（复现未达门槛）与 ``_meta``。

        ``aliases``：标题同义映射，按 kind 分层——
        ``{kind: {原始标题: 规范标题}}``。规范标题必须也在该 kind 的
        原始标题集合里（由 :class:`TitleCanonicalizerBase` 保证）；
        同一标题可能同时出现在两个 kind 下，所以**必须**按 kind 分层，
        否则跨 kind 同名标题会互相覆盖。
        聚合时同义组合并后再算复现章数——复现门槛仍由代码判定。
        """

    @abstractmethod
    def observation_counts(
        self, character_id: str, material_id: str | None = None
    ) -> dict[str, int]:
        """各 kind 的观察项条数（覆盖度报告用）。"""


class TitleCanonicalizerBase(ABC):
    """标题规范化——把「同一习惯的不同说法」归到同一规范标题下。

    ## 为什么需要它

    跨章复现的判据是「同名标题出现在几个不同章节」。
    但模型逐章独立措辞：「先观察再判断」「不轻下断语」「下结论留有余地」
    是同一习惯的三种说法——字面不同，复现统计就永远数不到 2。
    实测（全本《东方快车谋杀案》，glm-5.3，32 章 529 条观察）：
    **零个标题组复现 ≥2 章**，三类习惯全部落入弱区。

    ## 设计边界（重要）

    模型只提议「哪些标题是同义」，不判定复现、不删条目；
    复现门槛、证据归并、弱区分类仍在聚合器里由代码判定。
    输出必须满足：规范标题是输入标题之一；每个输入标题至多归入一组。
    校验失败 → 回退为恒等映射，不中断流程。
    """

    @abstractmethod
    async def canonicalize(self, kind: str, titles: list[str]) -> dict[str, str]:
        """把同义标题归组。

        返回 ``{原始标题: 规范标题}``；未归组的标题可省略（视为恒等）。
        恒等映射（空 dict）是完全合法的输出。
        """


__all__ = [
    "ChapterObservation",
    "ChapterProfile",
    "ChapterProfilerBase",
    "ProfileAggregatorBase",
    "TitleCanonicalizerBase",
]
