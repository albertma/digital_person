"""人物卡相关契约 —— 对应 design.md 第 2.1 节。

原则：
1. 人物卡是运行时行为的**唯一真相源**。
2. 每个特质尽量携带 `evidence`（原文引用 + 出处），无证据者标记 inferred。
3. 显式建模"知识边界"（notable_ignorance），这是防 OOC 的关键。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field, field_validator

EvidenceStrength = Literal["canon", "inferred", "commentary"]
SignalType = Literal["self_statement", "others_view", "narrator", "behavior_result"]

# 契约层的宽容归一：蒸馏链路的输出由 LLM 生成，字段形状是概率性的。
# 真实踩过的坑：worldview.values 被写成 [{"value": "..."}]，严格校验会打死整个蒸馏流程。
_TEXT_KEYS = ("value", "text", "content", "description", "summary", "name", "quote")


def _as_text(value: object) -> str:
    """把任意形状的文本字段压成字符串。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (list, tuple)):
        parts = [_as_text(v) for v in value]
        return "；".join(p for p in parts if p)
    if isinstance(value, dict):
        for key in _TEXT_KEYS:
            got = value.get(key)
            if isinstance(got, str) and got.strip():
                return got.strip()
        return ""
    return str(value).strip()


def _as_texts(value: object) -> list[str]:
    """把任意形状的字符串列表压成 list[str]。"""
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple)):
        out: list[str] = []
        for item in value:
            if isinstance(item, str):
                if item.strip():
                    out.append(item.strip())
            elif isinstance(item, dict):
                for key in _TEXT_KEYS:
                    got = item.get(key)
                    if isinstance(got, str) and got.strip():
                        out.append(got.strip())
                        break
        return out
    text = _as_text(value)
    return [text] if text else []


class Evidence(BaseModel):
    """一条原文证据。"""

    quote: str = Field(..., description="原文引用片段")
    source: str = Field(..., description="出处，如《血字的研究》第 3 章")
    signal: SignalType = Field(
        default="self_statement",
        description="信号类型：人物自述 / 他人评价 / 作者旁白 / 行为结果",
    )
    strength: EvidenceStrength = Field(default="canon")


class Domain(BaseModel):
    """知识领域。"""

    name: str
    depth: Literal["novice", "familiar", "proficient", "expert"]
    evidence: list[Evidence] = Field(default_factory=list)


class Trait(BaseModel):
    """一条性格特征。"""

    name: str
    intensity: float = Field(default=0.5, ge=0.0, le=1.0)
    evidence: list[Evidence] = Field(default_factory=list)
    note: str | None = None


class Contradiction(BaseModel):
    """矛盾点：人物身上同时存在的冲突特质（脆弱/温情面）。"""

    trait: str
    detail: str
    evidence: list[Evidence] = Field(default_factory=list)


class CoreTraits(BaseModel):
    """性格。"""

    summary: str
    traits: list[Trait] = Field(default_factory=list)
    contradictions: list[Contradiction] = Field(default_factory=list)

    @field_validator("summary", mode="before")
    @classmethod
    def _norm_text(cls, value: Any) -> str:
        return _as_text(value)


class Intellect(BaseModel):
    """认知能力。"""

    reasoning_style: str = Field(..., description="推理方式与风格")
    cognitive_strengths: list[str] = Field(default_factory=list)
    cognitive_biases: list[str] = Field(default_factory=list)
    intelligence_level: str | None = None
    thinking_habits: list[str] = Field(
        default_factory=list,
        description="思维习惯：从语料中观察到的思考方式，如「先验事实再下结论」",
    )

    @field_validator("reasoning_style", mode="before")
    @classmethod
    def _norm_text(cls, value: Any) -> str:
        return _as_text(value)

    @field_validator("cognitive_strengths", "cognitive_biases", "thinking_habits", mode="before")
    @classmethod
    def _norm_texts(cls, value: Any) -> list[str]:
        return _as_texts(value)


class Knowledge(BaseModel):
    """知识与知识边界。"""

    domains: list[Domain] = Field(default_factory=list)
    notable_ignorance: list[str] = Field(
        default_factory=list, description="明确不知道的事物，用于限制越界发言"
    )


class TimelineEvent(BaseModel):
    """经历时间线上的一个事件。"""

    time: str = Field(..., description="故事内时间，如 '1878 年'")
    event: str
    detail: str = Field(
        default="",
        description=(
            "这个阶段的展开：他经历了什么、局面如何变化。"
            "不能为空——只有标题的阶段等于没归纳。"
        ),
    )
    evidence: list[Evidence] = Field(default_factory=list)


class CaseStudy(BaseModel):
    """他处理过的一个**桥段**——可复用的素材。

    「经验」维度的载体。

    ⚠️ 之前这里只是一串字符串（``known_cases: list[str]``），
    标题和正文被拼在一起，**证据彻底丢了**。
    后果是：运行时提示词写着「当时怎么想、怎么做的、结果如何」，
    实际喂给模型的只有几个光秃秃的标题。
    """

    title: str = Field(..., description="桥段名，如 '接手案件与现场勘查'")
    detail: str = Field(
        default="",
        description=(
            "桥段内容：起因 / 处置 / 结果 / 收获。"
            "这是「经验」维度的正身——运行时靠它复用。"
        ),
    )
    evidence: list[Evidence] = Field(default_factory=list)


class Experience(BaseModel):
    """经历与经验。"""

    timeline: list[TimelineEvent] = Field(default_factory=list)
    skills_and_habits: list[str] = Field(default_factory=list)
    known_cases: list[CaseStudy] = Field(default_factory=list)


class Worldview(BaseModel):
    """世界观 / 价值观 / 人生观。"""

    worldview: str
    values: str
    life_philosophy: str
    moral_boundaries: list[str] = Field(default_factory=list)
    evidence: list[Evidence] = Field(
        default_factory=list,
        description="世界观 / 价值观 / 人生观的原文依据",
    )

    @field_validator("worldview", "values", "life_philosophy", mode="before")
    @classmethod
    def _norm_text(cls, value: Any) -> str:
        return _as_text(value)

    @field_validator("moral_boundaries", mode="before")
    @classmethod
    def _norm_texts(cls, value: Any) -> list[str]:
        return _as_texts(value)


class ExpressionStyle(BaseModel):
    """表达习惯。"""

    tone: str
    sentence_style: str | None = None
    catchphrases: list[str] = Field(default_factory=list)
    vocabulary: str | None = None
    taboo_topics: list[str] = Field(default_factory=list)
    address_habits: dict[str, str] = Field(default_factory=dict)
    habits: list[str] = Field(
        default_factory=list,
        description="语言习惯：从语料中观察到的说话方式，如「爱用反问句」",
    )

    @field_validator("tone", "sentence_style", "vocabulary", mode="before")
    @classmethod
    def _norm_text(cls, value: Any) -> str | None:
        if value is None:
            return None
        return _as_text(value)

    @field_validator("catchphrases", "taboo_topics", "habits", mode="before")
    @classmethod
    def _norm_texts(cls, value: Any) -> list[str]:
        return _as_texts(value)


class BehaviorStyle(BaseModel):
    """行为习惯：反复出现的可观察动作，不是性格形容词。"""

    micro_actions: list[str] = Field(
        default_factory=list,
        description="行为习惯：反复出现的具体动作、待人方式、压力下的反应",
    )
    decision_pattern: str | None = None
    social_pattern: str | None = None
    under_stress: str | None = None


class RelationChange(BaseModel):
    """一次关系变化（人物卡上保存的精简历史）。"""

    chapter_no: int = 0
    change_kind: str = "formed"
    summary: str = ""
    quote: str = ""


class Relationship(BaseModel):
    """与其他角色的关系。

    ``target`` / ``relation`` / ``attitude`` 是三重奏的老字段；
    其余字段由「人物关系图谱」引入，**全部可选**——旧卡照常反序列化。
    """

    target: str
    relation: str
    attitude: str | None = None
    #: 这段关系是在哪份资料里建立的。
    material_id: str | None = None
    #: 从第几章开始（故事内时间）。
    since_chapter: int | None = None
    status: Literal["active", "ended", "tentative"] = "active"
    polarity: str = "neutral"
    evidence: list[Evidence] = Field(default_factory=list)
    history: list[RelationChange] = Field(default_factory=list)


class SpeechExample(BaseModel):
    """原文语言样本（few-shot 用）。"""

    context: str
    line: str
    source: str | None = None


class StorySynopsis(BaseModel):
    """一部作品的故事梗概。

    回答的是「这个人出现在一个什么样的故事里」——
    和人物八维度（性格、价值观……）不同，梗概是**关于作品**的。
    """

    title: str = Field(default="", description="作品名")
    synopsis: str = Field(default="", description="剧情概要")
    source: str | None = Field(default=None, description="资料 id")
    evidence: list[Evidence] = Field(default_factory=list, description="原文依据")


class Throughline(BaseModel):
    """一条行事主线——**因果链**，不是特征并列。

    与 :class:`Trait` 的区别：
    ``Trait`` 说「他是什么样」（并列的、独立的一条条特征），
    ``Throughline`` 说「他**因此会怎么做**」（有因果顺序的路径）。

    例：
        「只认事实，不认印象：他要求判断落在可核对的证据上
        → 所以宁可停在「还没有确凿证据」也不肯跳
        → 这让他在别人急着下结论时反而最接近真相」
    """

    title: str = Field(default="", description="主线名，如「只认事实，不认印象」")
    chain: str = Field(default="", description="因果链：A → 所以 B → 因此 C")
    dimensions: list[str] = Field(
        default_factory=list,
        description="这条主线来自哪些维度（trait / thinking_habit / …）",
    )
    chapters: list[int] = Field(
        default_factory=list, description="这条主线依据的章节号（按书中顺序）"
    )
    evidence: list[Evidence] = Field(
        default_factory=list, description="原文依据（来自被引用的维度条目）"
    )


class Profile(BaseModel):
    """人物总纲——横跨所有维度的**整体判断**。

    为什么单独一段，不复用 ``core_traits.summary``：

    - ``core_traits.summary`` 是**性格那一维**的压缩；
    - 总纲是所有维度合起来对**这个人**的判断。

    它回答的是演绎时最需要的问题：
    **「这个人整体是什么样的人？他的行事逻辑是什么？」**

    而不是「这个人有哪 20 个属性」。
    """

    overview: str = Field(default="", description="一段总纲（150~300 字）")
    throughlines: list[Throughline] = Field(
        default_factory=list, description="3~5 条行事主线"
    )


class CharacterMeta(BaseModel):
    character_id: str
    name: str
    aliases: list[str] = Field(default_factory=list)
    source_works: list[str] = Field(default_factory=list)
    author: str | None = None
    role: str | None = Field(default=None, description="角色定位，如「侦探」「船长」")
    nation: str | None = Field(default=None, description="所属国家 / 地域")
    snapshot: str = Field(default="canon", description="状态快照，如 'canon_mid'")
    version: str = "1.0"
    distilled_by: Literal["human", "model", "hybrid"] = "model"
    license_note: str | None = None


class CharacterCard(BaseModel):
    """人物卡 —— 系统核心数据结构。"""

    meta: CharacterMeta
    #: 人物总纲——横跨所有维度的整体判断。
    #:
    #: 与其它段落**并列而非从属**：它不是「性格的摘要」，
    #: 而是回答「这个人整体是什么样的人」。
    #: 演绎时它放在提示词最前面。
    profile: Profile = Field(default_factory=Profile)
    core_traits: CoreTraits
    intellect: Intellect
    knowledge: Knowledge
    experience: Experience
    worldview: Worldview
    expression_style: ExpressionStyle
    behavior_style: BehaviorStyle
    relationships: list[Relationship] = Field(default_factory=list)
    motivations: list[str] = Field(default_factory=list)
    speech_examples: list[SpeechExample] = Field(default_factory=list)
    story_synopses: list[StorySynopsis] = Field(
        default_factory=list,
        description="这个人出现过的作品的梗概（从资料库抽取，带原文依据）",
    )
    hard_constraints: list[str] = Field(default_factory=list)
    cross_work_constraints: list[str] = Field(
        default_factory=list,
        description="跨作品隔离类约束：仅当该人物未与其他作品角色同框时生效；"
        "一旦被放进混合故事，运行时不再渲染这些约束。",
    )

    # ── 运行时便利字段 ───────────────────────────
    def evidence_coverage(self) -> float:
        """证据覆盖率：有证据的特质占全部特质的比例（评测用）。"""
        total = 0
        covered = 0
        groups = [
            self.core_traits.traits,
            self.core_traits.contradictions,
            self.knowledge.domains,
            self.experience.timeline,
        ]
        for group in groups:
            for item in group:
                total += 1
                if item.evidence:
                    covered += 1
        return covered / total if total else 0.0

    def brief(self) -> str:
        """供 LLM 上下文的紧凑摘要。"""
        return (
            f"{self.meta.name}"
            f"（{self.core_traits.summary}）"
        )


class Action(BaseModel):
    """人物行动。"""

    type: str = Field(
        ...,
        description="examine / move / speak / confront / conceal / investigate",
        validation_alias=AliasChoices("type", "action", "act", "description", "kind"),
    )
    target: str | None = None
    note: str | None = None

    model_config = {"populate_by_name": True, "extra": "ignore"}
