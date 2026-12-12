"""深度扫描契约 —— 场景树、出场索引、事件账本、覆盖度。

这条链路的定位：**长篇小说的人物要素抽取**。

旧的 `extract` / `extract-library` 是「关键词检索 → 直接抽要素」，
在长文本上数学性地失效（见 `docs/long-novel-extraction.md`）。
本模块提供的是另一条路：

    正文 → 场景树 → 出场索引 → 事件账本 → 分维度归纳 → 覆盖度报告

核心区别有两点：

1. **先抽事件，再归纳要素**——事件是客观可核的（"他打开了箱子"），
   要素是归纳结论（"他很谨慎"）。难题拆成两步，每步都简单。
2. **按叙事顺序扫描全书**，而不是 top-k 抽几个片段。
   所以每个要素都能说清楚「依据在第几章」，以及**覆盖了多少**。

与 `contracts/library.py` 的分工：
那边是「资料 / 人物 / 抽取事实」；这边是「扫描过程的中间产物」。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

# 事件类型。
#
# 这七种是**客观可核**的——模型抽它们时几乎不会幻觉。
# 「性格」「三观」这类是归纳结论，不在这里（见 `contracts/library.py`）。
EventKind = Literal[
    "action",  # 做了什么：移动、查看、询问、操作
    "dialogue",  # 说了什么：必须是本人台词
    "decision",  # 做了什么决定：选择、拒绝、改变计划
    "inference",  # 推理或判断：分析、排除、得出结论
    "emotion",  # 情绪反应：生气、犹豫、得意
    "belief",  # 信念或主张：认为、相信、断言
    "relation",  # 与他人的关系变化：信任、怀疑、亲近
]

EVENT_KIND_LABELS: dict[str, str] = {
    "action": "行为",
    "dialogue": "台词",
    "decision": "决定",
    "inference": "推理",
    "emotion": "情绪",
    "belief": "信念",
    "relation": "关系",
}

# 出场置信度。
PresenceConfidence = Literal["high", "medium", "low"]

# 角色分级。
CharacterRole = Literal["protagonist", "major", "minor"]

ROLE_LABELS: dict[str, str] = {
    "protagonist": "主角",
    "major": "主要人物",
    "minor": "次要人物",
}

# 价值信号的类别——三观归纳的候选池。
#
# 关键设计：**不让模型自己找价值观**（它在十几万字里找价值观只会套话），
# 而是用规则把「有信号」的句子挑出来再交给模型。
ValueMarker = Literal["norm", "belief", "choice", "oath"]

VALUE_MARKER_LABELS: dict[str, str] = {
    "norm": "规范",
    "belief": "信念",
    "choice": "取舍",
    "oath": "誓言",
}


class Scene(BaseModel):
    """正文里的一个**场景**——章节内的完整时空单元。

    为什么不用检索块：检索块（480 字）会在场景中间截断，
    而且打散了时空。人物的行为只有放在完整场景里才说得清。
    """

    scene_id: str
    material_id: str
    chapter_no: int = Field(default=0, description="第几章（0 = 无章节结构）")
    chapter_title: str = Field(default="", description="章节标题")
    seq: int = Field(default=0, description="全书场景序号 = 叙事顺序")
    char_start: int = Field(default=0, description="在原文中的起始偏移")
    char_end: int = Field(default=0, description="在原文中的结束偏移")
    text: str = Field(default="", description="场景正文")


class CharacterScene(BaseModel):
    """某个人物在某个场景里的出场记录。"""

    character_id: str
    scene_id: str
    mention_count: int = Field(default=0, description="显式指称次数")
    confidence: PresenceConfidence = Field(default="high")
    role: CharacterRole = Field(default="minor")


class SpeakerLine(BaseModel):
    """一条**有归属的台词**——谁说的、说了什么。

    这是消灭「张冠李戴」的关键：Stage ③ 里模型声称
    「某句台词是波洛说的」时，我们拿这张表去核对，对不上就丢弃。
    """

    scene_id: str
    speaker: str = Field(default="", description="说话人（别名或本名）")
    quote: str = Field(default="", description="引号里的原话")
    start: int = Field(default=0, description="引文在场景中的起始偏移")


class CharacterEvent(BaseModel):
    """事件账本里的一条事件。

    「事件」是客观的：谁、做了什么、结果是什么、引文在哪。
    人物要素（性格/三观/…）是从这些事件**归纳**出来的。
    """

    event_id: str
    character_id: str
    material_id: str
    scene_id: str
    chapter_no: int = Field(default=0)
    seq: int = Field(default=0, description="叙事顺序（来自 scene.seq）")
    actor: str = Field(default="", description="行为主体")
    kind: EventKind = "action"
    target: str = Field(default="", description="动作的对象")
    summary: str = Field(default="", description="一句话概括")
    quote: str = Field(default="", description="逐字原文")
    outcome: str = Field(default="", description="结果（没有就空着）")
    time_marker: str = Field(default="", description="原文里的时间线索")
    value_marker: str = Field(default="", description="价值信号类别（规则打标）")
    speech_features: dict[str, Any] = Field(
        default_factory=dict, description="台词特征：句长 / 称呼 / 语气"
    )
    attribution: Literal["certain", "uncertain"] = Field(
        default="certain", description="归属是否确凿"
    )
    batch_id: str = Field(default="", description="批次缓存键")
    created_at: str = ""


class ChapterDialogue(BaseModel):
    """章级摘要里的一句关键台词。"""

    quote: str = Field(..., description="逐字原文")
    gist: str = Field(default="", description="这句话在讲什么 / 起了什么作用")


class ChapterDigest(BaseModel):
    """**某一章**里，这个人物身上发生了什么。

    这是事件账本与人物要素之间的**中间表示**，补的是这一段链条：

        扁平事件清单 ──✗──> 维度结论
        扁平事件清单 ──> 章级摘要 ──> 拼接成故事线 ──> 维度结论

    为什么必须有这一层：

    - **事件是碎的**。「他检查了窗框」「他问了玛丽」——单看事件，
      模型推不出「这一章他在收网」；
    - **维度结论太抽象**。直接从碎事件跳到「观察入微」，
      中间那条叙事线丢了，结论就成了对事件的复述；
    - **章是叙事的最小完整单元**。一章里有起承转合，
      跨章才看得出成长和转折。

    三个字段对应三样东西：``story`` 是故事、``dialogue`` 是对话、
    ``actions`` 是行动——用户要的就是这三样。
    """

    digest_id: str
    character_id: str
    material_id: str
    chapter_no: int = Field(default=0)
    chapter_title: str = Field(default="")
    story: str = Field(default="", description="这一章围绕他发生了什么")
    dialogue: list[ChapterDialogue] = Field(
        default_factory=list, description="本章他的关键台词（逐字）"
    )
    actions: list[str] = Field(
        default_factory=list, description="他做的关键动作，按叙事顺序"
    )
    outcome: str = Field(default="", description="这一章的落点或转折")
    scenes: list[str] = Field(default_factory=list, description="证据场景 id")
    events: list[str] = Field(default_factory=list, description="证据事件 id")
    created_at: str = ""
    #: 缓存键：正文哈希 + 章号 + 提示词版本 + 算法版本。
    #:
    #: 章级摘要一章一次模型调用，一本书 30~50 章——
    #: 没有缓存，重扫一次就是几十次白花的钱。
    cache_key: str = Field(default="", description="增量缓存键")

    def to_storyline_text(self) -> str:
        """拼进「故事线」时的一章长什么样。

        拼接是这一步的核心——章与章必须能连起来读，
        所以每章都要带上「章号 + 故事 + 行动 + 台词 + 落点」。
        """
        head = f"【第{self.chapter_no}章"
        if self.chapter_title:
            head += f"　{self.chapter_title}"
        head += "】"
        parts = [head]
        if self.story:
            parts.append(f"故事：{self.story}")
        if self.actions:
            parts.append("行动：" + "；".join(self.actions))
        if self.dialogue:
            lines = "；".join(
                f"「{d.quote}」" + (f"（{d.gist}）" if d.gist else "")
                for d in self.dialogue[:3]
            )
            parts.append(f"台词：{lines}")
        if self.outcome:
            parts.append(f"落点：{self.outcome}")
        return "\n".join(parts)


class ScanCoverage(BaseModel):
    """覆盖度报告——**扫描到底扫了多少**。

    没有这个报告，用户没法判断结果可不可信：
    「抽到了 12 条性格」听起来很美，但它可能是全书 2% 的产物。
    """

    material_id: str
    title: str = ""
    structure: Literal["chapters", "flat"] = Field(
        default="flat", description="chapters=有章节结构 / flat=整篇当一章"
    )
    total_scenes: int = 0
    character_scenes: int = Field(default=0, description="人物出场的场景数")
    scanned_scenes: int = Field(default=0, description="实际读过的场景数")
    skipped_scenes: int = Field(default=0, description="因批次超长被跳过的")
    failed_batches: int = Field(default=0)
    chapters_total: int = 0
    chapters_covered: int = 0
    chapters_missed: list[int] = Field(default_factory=list)
    dimension_counts: dict[str, int] = Field(
        default_factory=dict, description="每个维度产出的条目数"
    )
    weak_items: list[dict[str, Any]] = Field(
        default_factory=list, description="证据薄弱的条目（支持度不达门槛）"
    )
    failed_dimensions: list[dict[str, Any]] = Field(
        default_factory=list,
        description="归纳失败的维度（模型调用挂了）",
    )
    empty_dimensions: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "没有可用事件的维度（该维度需要的事件类型在书里没出现）"
            "——与「调用挂了」是两回事，必须分开"
        ),
    )
    merged_dimensions: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "内容与另一维度重复、已合并过去的维度"
            "（如世界观与价值观讲同一件事）"
            "——它不是「没有」，只是没单独成条"
        ),
    )
    profile_status: Literal["done", "skipped", "failed", "not_run"] = Field(
        default="not_run",
        description=(
            "人物总纲（阶段 ④.5）的状态："
            "done=已生成 / skipped=素材不足拼不出一个人 / failed=生成失败"
        ),
    )
    profile_error: str = Field(
        default="", description="总纲没生成出来的原因"
    )
    chapters_digested: int = Field(
        default=0, description="成功生成章级摘要的章数"
    )
    digest_failures: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "章级摘要失败的章（模型调用挂了 / 引文校验全不通过）"
            "——它是「这本书没读透」的主要指标，不能省"
        ),
    )


class ScanJob(BaseModel):
    """一次扫描任务的状态。"""

    job_id: str
    character_id: str
    material_id: str = ""
    status: Literal["pending", "running", "done", "failed"] = "pending"
    total_batches: int = 0
    done_batches: int = 0
    total_scenes: int = 0
    character_scenes: int = 0
    error: str = ""
    coverage: ScanCoverage | None = None
    started_at: str = ""
    finished_at: str = ""


class ScanDimension(BaseModel):
    """扫描的一个维度——与人物卡的六个大类同名。"""

    key: str = Field(..., description="维度 key，如 trait / experience")
    label: str = Field(..., description="显示名，如「性格」")
    fact_category: str = Field(
        ..., description="落到 material_facts 的哪个 category"
    )


#: 深度扫描的归纳维度 → 显示名。
#:
#: 与人物卡的六个大类同名，但比人物卡多一层：
#: 三观在这里是三个独立维度（价值观 / 世界观 / 人生观），
#: 编译进人物卡时才合成一组。
SCAN_DIMENSION_LABELS: dict[str, str] = {
    "trait": "性格",
    "speech_habit": "表达习惯",
    "thinking_habit": "思考习惯",
    "experience": "经历",
    "case": "经验",
    "values": "价值观",
    "worldview": "世界观",
    "life_philosophy": "人生观",
}
