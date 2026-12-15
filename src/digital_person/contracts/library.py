"""人物库契约 —— 手工添加的人物、其作品，以及从作品中 RAG 抽取出的事实。

与 `contracts/character.py` 的分工：

- `CharacterCard` 是**运行时真相源**（发布即冻结，运行时只读）。
- 本模块的 `CharacterEntry` 是**入库草稿**（可编辑、有作品、有抽取过程），
  抽取完成并「发布」后才编译成 `CharacterCard`。

一个 `CharacterEntry` 可以有多部 `Work`；
一部 `Work` 切块入库后可被检索，检索结果喂给模型得到 `ExtractedFact`。
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from digital_person.contracts.character import CharacterCard

# 抽取事实的类别。
#
# 「从作品抽取」（source_kind='work'）用前四个：
#   性格 / 案例 / 知识 / 经验
# 「从资料库提取」（source_kind='library'）用九个：
#   性格 / 价值观 / 世界观 / 人生观 / 思考习惯 / 表达习惯 / 经验 / 经历
#   + 故事梗概（这一项是**关于文档**的，不是关于人物的）
FactCategory = Literal[
    "trait",
    "case",
    "knowledge",
    "experience",
    "speech_habit",
    "thinking_habit",
    "behavior_habit",
    "behavior_habit",
    "values",
    "worldview",
    "life_philosophy",
    "story_synopsis",
    # 人物总纲（阶段 ④.5）——横跨所有维度的整体判断。
    #
    # **不属于任何维度大类**：它不是「性格的摘要」，
    # 而是回答「这个人整体是什么样的人」。
    # 所以它不进 LIBRARY_CATEGORIES / DEFAULT_CATEGORIES，
    # 也不进 SAVED_DIMENSION_GROUPS——
    # 前端把它作为独立区块渲染。
    "profile_overview",
    "profile_throughline",
    # 章节优先链路新增的两个维度，落进人物卡的认知能力字段。
    "strength",
    "weakness",
]

FACT_CATEGORIES: tuple[str, ...] = (
    "trait",
    "case",
    "knowledge",
    "experience",
    "speech_habit",
    "thinking_habit",
    "values",
    "worldview",
    "life_philosophy",
    "story_synopsis",
    # 人物总纲（阶段 ④.5）——横跨所有维度的整体判断。
    #
    # 是合法的事实类别（要能落库），但**不是维度**：
    # 不在 LIBRARY_CATEGORIES，也不在 SAVED_DIMENSION_GROUPS。
    "profile_overview",
    "profile_throughline",
    "strength",
    "weakness",
)

FACT_CATEGORY_LABELS: dict[str, str] = {
    "trait": "性格",
    "case": "案例",
    "knowledge": "知识",
    "experience": "经历",
    "speech_habit": "表达习惯",
    "thinking_habit": "思考习惯",
    "behavior_habit": "行为习惯",
    "values": "价值观",
    "worldview": "世界观",
    "life_philosophy": "人生观",
    "story_synopsis": "故事梗概",
    "profile_overview": "人物总纲",
    "profile_throughline": "行事主线",
    "strength": "长处",
    "weakness": "短处",
}

# 「故事梗概」是资料库通道里的**特殊类别**：
# 人物八维度是「关于这个人」的，而梗概是「关于这份资料」的。
# 所以它单独抽——每个选中的文档抽一次，结果回写到资料本身。
STORY_SYNOPSIS_CATEGORY = "story_synopsis"

# 「从资料库提取」通道的八个维度。
#
# 与「从作品抽取」的区别：
#   作品抽取 → 只在该人物**已关联**的资料里检索
#   资料库抽取 → 在**整个资料库**里检索（书可能是多人共用的合集，
#                人物甚至还没被关联到那份资料上）
LIBRARY_CATEGORIES: tuple[str, ...] = (
    "trait",
    "values",
    "worldview",
    "life_philosophy",
    "thinking_habit",
    "speech_habit",
    "case",
    "experience",
)

# 资料库通道用自己的一套叫法——「案例」在这个通道里叫「经验」。
LIBRARY_CATEGORY_LABELS: dict[str, str] = {
    "trait": "性格",
    "values": "价值观",
    "worldview": "世界观",
    "life_philosophy": "人生观",
    "thinking_habit": "思考习惯",
    "speech_habit": "表达习惯",
    "case": "经验",
    "experience": "经历",
    "story_synopsis": "故事梗概",
}

# 资料库通道里**人物**相关的八个维度。
# 「故事梗概」不在其中——它是关于文档的，单独抽（见 STORY_SYNOPSIS_CATEGORY）。
LIBRARY_PERSON_CATEGORIES: tuple[str, ...] = LIBRARY_CATEGORIES

# 资料类型 —— 书籍 / 文章 / 剧本 / 其他。
MATERIAL_CATEGORIES: tuple[str, ...] = ("book", "article", "script", "other")

MATERIAL_CATEGORY_LABELS: dict[str, str] = {
    "book": "书籍",
    "article": "文章",
    "script": "剧本",
    "other": "其他",
}

# ── 人物要素的六个大类 ─────────────────────────────
#
# 抽取维度（上面的 LIBRARY_CATEGORIES）是「从资料里抽出什么」；
# 下面这六个是「人物卡上最终存什么」——两者不是一一对应：
#
#   三观   ← 价值观 / 世界观 / 人生观  三个抽取维度合成一段
#   经历   ← 经历
#   经验   ← 经验
#
# 前端按这六组展示**已保存**的人物要素，
# 显示名也由后端下发（前端不写死）。
SAVED_DIMENSION_GROUPS: tuple[tuple[str, str], ...] = (
    ("trait", "性格"),
    ("behavior_habit", "行为习惯"),
    ("thinking_habit", "思考习惯"),
    ("speech_habit", "表达习惯"),
    ("strength", "长处"),
    ("weakness", "短处"),
    ("worldview", "三观"),
    ("case", "经验"),
    ("experience", "经历"),
)

SAVED_DIMENSION_LABELS: dict[str, str] = dict(SAVED_DIMENSION_GROUPS)


# ── 维度定义（权威规格） ─────────────────────────
#
# 每个维度**是什么、怎么抽、抽出来干什么用**——一份定义，三处共用：
#
#   1. 前端维度选择器直接显示（用户勾选前就知道会得到什么）；
#   2. 扫描 / 资料库抽取的提示词按它生成（提示词不会和界面说法打架）；
#   3. 运行时人物提示词按它标注用途（演绎新故事时怎么用）。
#
# 之前这三处各写各的：界面只有个名字，提示词另写一套说法，
# 运行时又不知道抽出来的经验、表达习惯是干什么用的——
# 结果就是「抽了一堆东西，但演绎时用不上」。
#
# ``definition`` 是**这个维度抽什么**；
# ``purpose`` 是**抽出来干什么**——后者决定了内容该怎么写：
# 「为了驱动角色行动」和「为了存档」要写的不是一回事。
DIMENSION_SPECS: dict[str, dict[str, str]] = {
    "trait": {
        "label": "性格",
        "definition": "从他反复出现的行为里归纳出稳定的性格特质。",
        "purpose": "决定他在新故事里遇到事情时的第一反应和待人方式。",
    },
    "values": {
        "label": "价值观",
        "definition": "通过人物的言行，总结他的价值观——他看重什么、什么不可交换。",
        "purpose": "决定他在新故事里什么会做、什么坚决不做，立场冲突时的取舍。",
    },
    "worldview": {
        "label": "世界观",
        "definition": "通过小说中的人物的言行，总结他的世界观——他对人和事的基本假设。",
        "purpose": "决定他在新故事里如何理解遇到的陌生情况、陌生的人和意外。",
    },
    "life_philosophy": {
        "label": "人生观",
        "definition": "通过小说中的人物的言行，总结他的人生观——他怎么对待生活与自身。",
        "purpose": "决定他在新故事里对时间、耐心、挫折和命运的态度。",
    },
    "speech_habit": {
        "label": "表达习惯",
        "definition": "根据他的语言，提取他表达事物和思想的习惯。",
        "purpose": "为了以后能够演绎新的故事——决定他开口时的语气、句式和用词习惯。",
    },
    "thinking_habit": {
        "label": "思考习惯",
        "definition": "根据人物的言行去推测他的思考习惯。",
        "purpose": (
            "为了以后在新的故事去演绎这个人物的思考，"
            "并且可以在新故事里驱动人物去行动。"
        ),
    },
    "case": {
        "label": "经验",
        "definition": "直接总结整个小说中的各个桥段和经历。",
        "purpose": (
            "作为可复用的素材：他在新故事里遇到类似局面时，"
            "可以调用以前处理过的桥段。"
        ),
    },
    "experience": {
        "label": "经历",
        "definition": "按书中的先后顺序，归纳他经历过的事。",
        "purpose": "构成他的人生履历，决定新故事里他经历过什么、能拿出什么。",
    },
    "story_synopsis": {
        "label": "故事梗概",
        "definition": "这份资料整体讲了一个什么故事。",
        "purpose": "供人检视资料本身，不直接进入角色演绎。",
    },
}


def dimension_label(key: str) -> str:
    """维度显示名。缺了规格就退回 key 本身。"""
    spec = DIMENSION_SPECS.get(key)
    if spec:
        return spec.get("label") or key
    return key


def dimension_definition(key: str) -> str:
    """维度定义（用户看的一句话说明）。"""
    spec = DIMENSION_SPECS.get(key) or {}
    return spec.get("definition") or ""


#: 抽取维度 → 人物要素分组。
#: ``values`` / ``worldview`` / ``life_philosophy`` 都归到「三观」。
CATEGORY_TO_GROUP: dict[str, str] = {
    "trait": "trait",
    "values": "worldview",
    "worldview": "worldview",
    "life_philosophy": "worldview",
    "thinking_habit": "thinking_habit",
    "speech_habit": "speech_habit",
    "case": "case",
    "experience": "experience",
    "behavior_habit": "behavior_habit",
    "strength": "strength",
    "weakness": "weakness",
}

# 抽取来源通道。
FactSourceKind = Literal["work", "library", "scan"]


class CharacterEntry(BaseModel):
    """人物库条目——列表页一行所展示的最小实体。

    列表页只显示：**名称 / 角色 / 国家 / 来自作品**（以及状态）。
    """

    character_id: str
    name: str
    role: str | None = Field(default=None, description="角色定位，如「侦探」「船长」")
    nation: str | None = Field(default=None, description="所属国家 / 地域")
    aliases: list[str] = Field(default_factory=list)
    source_works: list[str] = Field(default_factory=list, description="来自哪些作品")
    author: str | None = Field(default=None, description="原作者")
    notes: str | None = Field(default=None, description="备注")
    status: Literal["draft", "extracted", "published"] = Field(
        default="draft",
        description="draft=仅有条目 / extracted=已抽取事实 / published=已发布为人物卡",
    )
    card_id: str | None = Field(default=None, description="发布后对应的人物卡 id")
    created_at: str = ""
    updated_at: str = ""


class Work(BaseModel):
    """一部作品——RAG 的知识来源。

    「作品」是「资料」在人物视角下的投影：一份资料可以关联多个人物，
    所以资料与人物是多对多关系，这里带上 ``character_id`` 便于按人物查。
    """

    work_id: str
    character_id: str
    title: str
    author: str | None = None
    nation: str | None = None
    year: str | None = None
    content: str = Field(default="", description="正文全文（用于切块与检索）")
    chunk_count: int = 0
    created_at: str = ""


# ── 资料（书籍等）────────────────────────────────────
# 资料是**内容的唯一存放处**：上传一本书 = 新建一份资料。
# 人物与资料是多对多（一份《东方快车谋杀案》里有很多人物），
# 因此需要 material_characters 关联表。


class Material(BaseModel):
    """一份资料——书籍、文章、剧本，或直接粘贴的正文。

    这是资料管理模块的核心实体，也是 RAG 的内容来源。
    """

    material_id: str
    title: str
    author: str | None = None
    category: Literal["book", "article", "script", "other"] = Field(
        default="book", description="资料类型"
    )
    nation: str | None = None
    year: str | None = None
    language: str | None = None
    word_count: int = Field(default=0, description="正文字数")
    file_name: str | None = Field(default=None, description="上传时的原始文件名")
    file_path: str | None = Field(default=None, description="落盘后的本地路径")
    content: str = Field(default="", description="正文全文")
    summary: str | None = Field(
        default=None, description="故事梗概——从正文抽取的剧情概要"
    )
    summary_evidence: list[dict] = Field(
        default_factory=list,
        description="梗概的原文依据（quote + source）",
    )
    status: Literal["uploaded", "chunked", "extracted"] = Field(
        default="uploaded",
        description="uploaded=已上传 / chunked=已切块 / extracted=已抽取",
    )
    origin: Literal["library", "work"] = Field(
        default="library",
        description=(
            "资料来源：library=用户自己在资料库上传的 / "
            "work=从「人物→添加作品」进来的"
        ),
    )
    character_ids: list[str] = Field(
        default_factory=list, description="关联的人物 id（多对多）"
    )
    chunk_count: int = 0
    created_at: str = ""
    updated_at: str = ""


class MaterialChunk(BaseModel):
    """资料的一个检索单元（RAG 分块）。"""

    chunk_id: str
    material_id: str
    ordinal: int
    text: str
    created_at: str = ""


class ExtractedFact(BaseModel):
    """一条从作品中抽取出的事实。

    分类：性格 / 案例 / 知识 / 经验 / 语言习惯 / 思维习惯。
    每条都必须带证据（原文片段 + 出处），否则不予采纳。

    ``source_kind`` 标明这条事实是从哪条通道抽出来的：

    - ``work``：从该人物自己的作品里抽（默认）
    - ``library``：从整个资料库里检索后抽（书可能是多人共用的合集）
    - ``scan``：深度扫描（通读全书 → 事件账本 → 归纳）产出
    """

    fact_id: str
    character_id: str
    work_id: str | None = None
    material_id: str | None = None
    category: FactCategory
    title: str
    detail: str = ""
    evidence: list[dict[str, str]] = Field(
        default_factory=list, description="[{quote, source}]"
    )
    source_kind: FactSourceKind = Field(
        default="work",
        description="work=从作品抽取 / library=从资料库抽取 / scan=深度扫描归纳",
    )
    created_at: str = ""


class ChunkHit(BaseModel):
    """一次检索命中的分块。"""

    chunk_id: str
    work_id: str
    material_id: str | None = None
    character_id: str
    ordinal: int
    text: str
    score: float
    work_title: str = ""


# ── 人物卡合并（把抽取结果并进已发布的人物卡）────────────
class DimensionDiff(BaseModel):
    """一个维度在合并前后的对比。"""

    dimension: str = Field(..., description="细粒度 key，如 trait / worldview")
    group: str = Field(..., description="大类：性格 / 思考习惯 / 表达习惯 / 经历 / 经验 / 三观")
    label: str = Field(..., description="显示名，如「性格」「世界观」")
    before: list[str] = Field(default_factory=list, description="修改前的条目")
    after: list[str] = Field(default_factory=list, description="合并后的条目")
    added: list[str] = Field(
        default_factory=list, description="本次新增的条目（按条目标题比对）"
    )
    removed: list[str] = Field(
        default_factory=list, description="被去掉的条目（按条目标题比对）"
    )
    modified: list[str] = Field(
        default_factory=list, description="内容被改写的已有条目"
    )


class CardMergePreview(BaseModel):
    """合并预览：改了什么，一目了然。

    ``card`` 是**合并后但尚未保存**的人物卡——
    预览不落库，确认后才写入。
    """

    character_id: str
    name: str
    version_before: str = ""
    version_after: str = ""
    pending_facts: int = Field(default=0, description="参与合并的抽取事实条数")
    dimensions: list[DimensionDiff] = Field(default_factory=list)
    card: CharacterCard | None = Field(
        default=None, description="合并后的人物卡"
    )
