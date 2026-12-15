"""章节优先的人物特性提取 —— 契约。

与 `contracts/scan.py` 同构，但面向**新的**抽取形状：

```
旧：场景 → 事件账本（扁平）→ 拼接故事线 → 全局分维度归纳（8 次）
新：场景 → 章级人物档案（每章 1 次，产出全部维度）→ 跨章聚合（规则）
```

核心概念：

- :class:`ChapterProfile` —— 一个**人物 × 章节**的抽取结果。
  「故事脉络」是它的主字段，也是语言习惯 / 行为习惯 / 三观的共同来源。
- :class:`ChapterObservation` —— 章级的一条观察。
  八个 kind 共享同一套结构，所以校验、聚合、展示逻辑全部复用。

详见 `docs/chapter-first-extraction-design.md`。
"""

from __future__ import annotations

from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field

from digital_person.contracts.relation import RelationObservation

# ── 观察项种类（受控枚举） ─────────────────────────
#
# 为什么必须是枚举而不是自由文本：
# 「价值观」和「人生观」吃相近素材，最容易混成一组。
# 自由文本会让它们在跨章聚合时被合并——
# 而这两个正是最需要区分的维度。


class ObservationKind(str, Enum):
    """章级观察的种类。"""

    TRAIT = "trait"
    SPEECH_HABIT = "speech_habit"
    THINKING_PATTERN = "thinking_pattern"
    BEHAVIOR_HABIT = "behavior_habit"
    VALUE = "value"
    WORLDVIEW = "worldview"
    LIFE_PHILOSOPHY = "life_philosophy"
    STRENGTH = "strength"
    WEAKNESS = "weakness"


#: kind → 人物卡上的事实分类。
#:
#: 聚合结果要落进 ``material_facts``（``source_kind='scan'``），
#: 复用现有通道，下游（人物卡编译 / 合并预览 / 人工确认）零改动。
KIND_TO_CATEGORY: dict[str, str] = {
    ObservationKind.TRAIT.value: "trait",
    ObservationKind.SPEECH_HABIT.value: "speech_habit",
    ObservationKind.THINKING_PATTERN.value: "thinking_habit",
    ObservationKind.BEHAVIOR_HABIT.value: "behavior_habit",
    ObservationKind.VALUE.value: "values",
    ObservationKind.WORLDVIEW.value: "worldview",
    ObservationKind.LIFE_PHILOSOPHY.value: "life_philosophy",
    ObservationKind.STRENGTH.value: "strength",
    ObservationKind.WEAKNESS.value: "weakness",
}

#: 八个 kind 的中文显示名（前端也从后端取，这里是 CLI / 文档用）。
KIND_LABELS: dict[str, str] = {
    ObservationKind.TRAIT.value: "性格",
    ObservationKind.SPEECH_HABIT.value: "语言习惯",
    ObservationKind.THINKING_PATTERN.value: "思考方式",
    ObservationKind.BEHAVIOR_HABIT.value: "行为习惯",
    ObservationKind.VALUE.value: "价值观",
    ObservationKind.WORLDVIEW.value: "世界观",
    ObservationKind.LIFE_PHILOSOPHY.value: "人生观",
    ObservationKind.STRENGTH.value: "长处",
    ObservationKind.WEAKNESS.value: "短处",
}


class ChapterObservation(BaseModel):
    """章级的一条观察。

    八个 kind 共享同一套结构 → 校验、聚合、展示逻辑全部复用。
    """

    kind: ObservationKind
    title: str
    detail: str = Field(default="", description="这条观察的说明")
    quote: str = Field(default="", description="逐字原文（可能被校验丢掉）")
    scene_id: str = Field(default="", description="来源场景 id")
    source: str = Field(default="", description="展示用来源，如「第5章」")
    strength: Literal["certain", "uncertain"] = Field(
        default="certain",
        description=(
            "certain=引文逐字且归属确证；"
            "uncertain=归属查不出（无标签交替对白等）"
        ),
    )


class ChapterProfile(BaseModel):
    """一个**人物 × 章节**的抽取结果。

    「故事脉络」是这一层存在的理由：
    语言习惯、思考方式、行为习惯、三观，都从它里面长出来。
    没有它，模型只能对着零散句子猜，结论必然退化成形容词。
    """

    profile_id: str
    character_id: str
    material_id: str
    chapter_no: int = Field(default=0)
    chapter_title: str = Field(default="")
    story_line: str = Field(default="", description="故事脉络（这一章他经历了什么）")
    turning_point: str = Field(default="", description="这一章的转折 / 落点")
    scenes: list[str] = Field(default_factory=list, description="来源场景 id")
    observations: list[ChapterObservation] = Field(default_factory=list)
    relations: list[RelationObservation] = Field(
        default_factory=list,
        description="这一章里他与别人的关系变化（人物关系图谱的输入）",
    )
    coverage: dict[str, int] = Field(
        default_factory=dict, description="各 kind 抽到几条（自检用）"
    )
    cache_key: str = Field(default="", description="增量缓存键")
    created_at: str = ""
    updated_at: str = ""

    def by_kind(self, kind: str) -> list[ChapterObservation]:
        """某一类的观察项。"""
        return [o for o in self.observations if o.kind.value == kind]

    def to_storyline_text(self) -> str:
        """跨章拼接成故事线时，这一章长什么样。

        拼接时要能连起来读，所以每章都带上「章号 + 故事 + 落点」。
        """
        head = f"【第{self.chapter_no}章"
        if self.chapter_title:
            head += f"　{self.chapter_title}"
        head += "】"
        parts = [head]
        if self.story_line:
            parts.append(f"故事：{self.story_line}")
        if self.turning_point:
            parts.append(f"落点：{self.turning_point}")
        return "\n".join(parts)


class BookChapterSummary(BaseModel):
    """**一本书的一章**的故事摘要（不挂在某个人物下）。"""

    material_id: str
    chapter_no: int = 0
    chapter_title: str = ""
    summary: str = Field(default="", description="这一章发生了什么")
    turning_point: str = Field(default="", description="这一章的转折 / 落点")
    source_character_id: str = ""
    updated_at: str = ""


class BookStoryFlow(BaseModel):
    """**一本书一份**的总体故事流程：全书梗概 + 按顺序的关键节点。"""

    material_id: str
    title: str = ""
    synopsis: str = Field(default="", description="全书梗概")
    key_points: list[str] = Field(
        default_factory=list, description="按故事顺序排列的关键节点"
    )
    updated_at: str = ""


class ProfileCoverage(BaseModel):
    """章节优先链路的覆盖度报告。

    与 `ScanCoverage` 同构但字段不同——新的链路没有「事件账本」，
    它的核心指标是「多少章抽成功了」和「多少条观察项」。
    """

    material_id: str = ""
    title: str = ""
    total_scenes: int = 0
    character_scenes: int = 0
    chapters_total: int = 0
    chapters_profiled: int = 0
    chapters_missed: list[int] = Field(default_factory=list)
    chapters_cached: int = 0
    observation_counts: dict[str, int] = Field(default_factory=dict)
    #: 复现未达门槛的观察项（单独列出，不混进正式结论）。
    weak_observations: list[dict[str, Any]] = Field(default_factory=list)
    #: 各类失败：章节失败 / 某类 0 条 / 模型没给结论。
    failed_chapters: list[dict[str, Any]] = Field(default_factory=list)
    empty_kinds: list[dict[str, Any]] = Field(default_factory=list)
    no_conclusion_kinds: list[dict[str, Any]] = Field(default_factory=list)
    profile_status: str = Field(default="not_run", description="总纲状态")
    profile_error: str = ""
    structure: str = "chapters"
