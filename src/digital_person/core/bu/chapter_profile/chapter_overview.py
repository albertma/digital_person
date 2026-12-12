"""Stage Ⅳ：章节总纲 —— 把分章内容汇总起来再总结一次。

为什么章节优先链路需要这一步
----------------------------

章节优先链路（IS-14）的产物是**章级档案 + 跨章聚合的维度结论**。
维度结论回答「他在哪些方面是什么样的人」，但没有回答
**「这个人整体是什么样的人、他的行事逻辑是什么」**。

事件优先链路（IS-13）有这一步（人物总纲 ④.5），
章节优先链路缺了——两条链路产出的人物卡不是一回事。

输入（本文件的职责就是把下面三样拼成一次总结的素材）
--------------------------------------------------------

1. **章级档案**：每章的故事线 + 转折点（这是「发生了什么」）；
2. **章内逐字引文**：观察项里已通过逐字+归属校验的引文（这是「原文怎么说」）；
3. **聚合后的维度结论**：跨章复现过的正式事实（这是「他是什么样的人」）。

输出
----

- ``overview``：150~300 字的人物总纲；
- ``throughlines``：3~5 条行事主线（因果链，跨维度，带逐字依据）。

关键约束
--------

**引文必须逐字来自原文**。本模块把每章已校验的引文拼成「章节时刻」
交给总纲合成器，合成器再按「引文必须是事件原文的子串」回填证据——
模型想编一条引文，编不出来。

主线也不是维度条目的改写：合成器的审查逻辑会把
「与维度条目高度重合」「只挂一个维度」「引不到原文」的主线丢掉。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.chapter_profile import (
    KIND_LABELS,
    ChapterProfile,
)
from digital_person.core.bu.character_scan.profile_synthesizer import (
    ProfileSynthesizer,
)
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)


class _ChapterMoment:
    """一章 = 一个「关键时刻」。

    字段与事件账本的条目**同构**——总纲合成器按事件账本的形状读它
    （summary / outcome / quote / chapter_no / kind / attribution）。
    """

    __slots__ = (
        "chapter_no",
        "kind",
        "summary",
        "outcome",
        "quote",
        "value_marker",
        "attribution",
    )

    def __init__(
        self,
        chapter_no: int,
        kind: str,
        summary: str,
        outcome: str,
        quote: str,
        value_marker: str = "",
        attribution: str = "certain",
    ) -> None:
        self.chapter_no = chapter_no
        self.kind = kind
        self.summary = summary
        self.outcome = outcome
        self.quote = quote
        #: 价值信号——合成器挑关键事件时优先保留「有价值信号」的。
        self.value_marker = value_marker
        self.attribution = attribution


class ChapterOverviewBuilder:
    """章节总纲构建器。"""

    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured
        self.synthesizer = ProfileSynthesizer(structured)

    async def build(
        self,
        name: str,
        profiles: list[ChapterProfile],
        observations_by_chapter: dict[int, list[dict[str, Any]]],
        dimensions: dict[str, list[dict[str, Any]]],
    ) -> dict[str, Any]:
        """汇总分章内容 → 一次总结。

        返回 ``{"overview", "throughlines", "errors", "status"}``。

        ``status``：

        - ``done``：产出完整；
        - ``partial``：产出了一部分（有问题但仍有可用内容）；
        - ``skipped``：素材不足（不是失败）；
        - ``failed``：模型调用失败。
        """
        moments = self._build_moments(profiles, observations_by_chapter)
        if not moments:
            return {
                "overview": "",
                "throughlines": [],
                "errors": [
                    {"kind": "skipped", "error": "没有可用的章级档案"}
                ],
                "status": "skipped",
            }

        result = await self.synthesizer.synthesize(
            name=name,
            dimensions=dimensions,
            events=moments,
            # 章节链路的「事件」已经是逐章精选的（每章 1 情节 + 少量语料），
            # 用事件链路的默认上限会把引文素材砍得太狠。
            max_key_events=self.MAX_MOMENTS,
        )
        errors = list(self.synthesizer.errors)
        if result.get("overview") or result.get("throughlines"):
            status = "partial" if errors else "done"
        else:
            status = "failed" if errors else "skipped"
        return {
            "overview": result.get("overview", ""),
            "throughlines": result.get("throughlines", []),
            "errors": errors,
            "status": status,
        }

    # ── 内部 ────────────────────────────────────
    #: 每章最多贡献多少条引文事件。
    #:
    #: 32 章 × 十几条观察项 = 几百条事件——超预算，
    #: 而且真正能支撑「人物总纲」的引文本来就只有少数几条。
    MAX_QUOTES_PER_CHAPTER = 3

    #: 事件总数上限 = 每章配额 × 章数。
    #:
    #: 事件链路（几百个事件挑 40 个）用 ``MAX_KEY_EVENTS=40``；
    #: 章节链路的事件**已经是逐章精选的**——这里按配额算，不再砍。
    MAX_MOMENTS = MAX_QUOTES_PER_CHAPTER * 40

    @classmethod
    def _build_moments(
        cls,
        profiles: list[ChapterProfile],
        observations_by_chapter: dict[int, list[dict[str, Any]]],
    ) -> list[_ChapterMoment]:
        """把章级档案变成「关键时刻」列表。

        每章拆成两类事件：

        1. **情节事件**：``summary`` = 故事线，``outcome`` = 转折点；
        2. **语料事件**：``summary`` = 观察项标题，``quote`` = 该项的逐字引文。

        引文**一条一条**给，不拼成大段——
        合成器要能逐字校验每一条引文，拼在一起就废了。
        """
        moments: list[_ChapterMoment] = []
        for profile in sorted(profiles, key=lambda p: p.chapter_no):
            observations = observations_by_chapter.get(profile.chapter_no) or []
            quotes = [
                o for o in observations if (o.get("quote") or "").strip()
            ]
            if not profile.story_line and not quotes:
                continue

            # 情节事件：引文取本章第一条（代表这条情节的“原话”）。
            first_quote = quotes[0]["quote"].strip() if quotes else ""
            moments.append(
                _ChapterMoment(
                    chapter_no=profile.chapter_no,
                    kind="情节",
                    summary=(profile.story_line or "").strip(),
                    outcome=(profile.turning_point or "").strip(),
                    quote=first_quote,
                )
            )

            # 语料事件：每条引文独立成事件。
            #
            # value_marker 非空 → 合成器挑关键事件时不会把它们
            # 当成「路过级」事件丢掉（引文素材靠它们）。
            for obs in quotes[1 : cls.MAX_QUOTES_PER_CHAPTER]:
                title = (obs.get("title") or "").strip()
                kind = (obs.get("kind") or "").strip()
                label = KIND_LABELS.get(kind, kind or "观察")
                if title:
                    label = f"{label}｜{title}"
                moments.append(
                    _ChapterMoment(
                        chapter_no=profile.chapter_no,
                        kind="语料",
                        summary=label,
                        outcome="",
                        quote=obs["quote"].strip(),
                        value_marker="观察项",
                    )
                )
        return moments
