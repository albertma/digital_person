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

from pydantic import BaseModel, Field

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


class _BookSynopsis(BaseModel):
    """全书梗概——按章节顺序写成一段连贯的文字。"""

    synopsis: str = Field(default="", description="300~500 字的全书梗概")
    key_points: list[str] = Field(
        default_factory=list, description="几个关键节点（按故事顺序）"
    )


class BookSynopsisBuilder:
    """把逐章故事脉络汇总成全书梗概（Stage Ⅳ 的姊妹步骤）。

    章节档案里已有每章的 `story_line` / `turning_point`；
    这里只做一件事：按**书籍章节顺序**把它们写成几百字的梗概，
    不跳过章节、不倒叙、不添加材料里没有的情节。
    """

    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured

    async def build(
        self, title: str, profiles: list[ChapterProfile]
    ) -> _BookSynopsis:
        blocks: list[str] = []
        for profile in sorted(profiles, key=lambda p: p.chapter_no):
            parts = [f"第 {profile.chapter_no} 章 {profile.chapter_title}"]
            if profile.story_line:
                parts.append(f"故事脉络：{profile.story_line}")
            if profile.turning_point:
                parts.append(f"落点：{profile.turning_point}")
            blocks.append("\n".join(parts))

        if not blocks:
            return _BookSynopsis()

        prompt = (
            f"下面是《{title}》按**书籍章节顺序**排列的逐章故事脉络与落点。\n"
            f"请写一段 300~500 字的**全书梗概**，概括起因、经过、高潮与结局。\n"
            f"铁律：\n"
            f"1. **严格按章节顺序**叙述，不倒叙、不跳章、不合并章节。\n"
            f"2. 只用下面材料里出现过的信息，不要补充原著里没有的情节。\n"
            f"3. 写成连贯的一段话，不要列条目、不要写「第 X 章」这类标签。\n"
            f"4. `key_points` 给 3~5 个按顺序排列的关键节点。\n\n"
            + "\n\n".join(blocks)
        )
        return await self.structured.generate(
            _BookSynopsis,
            prompt=prompt,
            system="【角色：全书梗概】",
            temperature=0.2,
            strict=False,
        )


class _StorylineItem(BaseModel):
    """一条按章节顺序排列的人物故事线。"""

    title: str = Field(default="", description="故事线标题")
    chain: str = Field(
        default="", description="按章节顺序叙述的人物行动 / 遭遇 / 决定"
    )
    chapters: list[int] = Field(
        default_factory=list, description="这条线涉及哪些章（按书中顺序）"
    )


class _CharacterStoryline(BaseModel):
    storylines: list[_StorylineItem] = Field(default_factory=list)


class CharacterStorylineBuilder:
    """把逐章档案写成「人物故事线」——与全书梗概、性格结论并列的第三层。

    与 ``ProfileSynthesizer`` 的行事主线不同，这里强调**章节顺序**：
    人物在第 1 章做了什么、在第 5 章因此遇到什么、在第 12 章如何收束。
    """

    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured

    async def build(
        self, name: str, profiles: list[ChapterProfile]
    ) -> list[_StorylineItem]:
        blocks: list[str] = []
        for profile in sorted(profiles, key=lambda p: p.chapter_no):
            parts = [f"第 {profile.chapter_no} 章 {profile.chapter_title}"]
            if profile.story_line:
                parts.append(f"这一章发生的事：{profile.story_line}")
            if profile.turning_point:
                parts.append(f"对人物的转折：{profile.turning_point}")
            blocks.append("\n".join(parts))
        if not blocks:
            return []

        prompt = (
            f"下面是《{name}》按书籍章节顺序排列的逐章档案。\n"
            f"请写出**{name}这条人物的故事线**：3~5 条，每条只讲这个人"
            "在这一段里做了什么、遇到什么、作出什么决定。\n"
            "铁律：\n"
            "1. **严格按章节顺序**叙述，不倒叙、不跳章；"
            "每条的 `chapters` 按升序填写实际依据的章号。\n"
            "2. 只写这个人**相关的**内容，不要写成整本书的梗概。\n"
            "3. `chain` 用「先……随后……于是……」的顺序叙述，"
            "不要写成性格标签或抽象评价。\n"
            "4. 只用材料里出现的信息，不要编造。\n\n"
            + "\n\n".join(blocks)
        )
        result = await self.structured.generate(
            _CharacterStoryline,
            prompt=prompt,
            system="【角色：人物故事线】",
            temperature=0.2,
            strict=False,
        )
        return [item for item in result.storylines if item.title and item.chain]
