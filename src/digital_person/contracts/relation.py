"""人物关系图谱 —— 契约。

与 `contracts/chapter_profile.py` 的分工：

- 章级档案回答「**这个人**这一章是什么样」；
- 本模块回答「**他和谁**、在**哪一章**、**关系怎么变**」。

核心概念：

- :class:`RelationObservation` —— 章级原始观察（一章 × 一对人 × 一次变化）。
  可重跑整章替换，是聚合的**唯一输入**。
- :class:`RelationState` —— 聚合后的**状态区间**（``from_chapter … until_chapter``）。
  拖动时间轴取的就是它：`from_chapter <= N <= until_chapter`。
- :class:`RelationGraph` —— 某一本书、某一章时点的快照。

为什么关系不能塞进 `ChapterObservation`：
观察项是**单主体**结构（「他谨慎」），而关系是**两个人之间**的，
还带方向（A 对 B 的态度 ≠ B 对 A 的态度）。塞进去就丢了对方是谁。

详见 `docs/character-relationship-graph.md`。
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


# ── 关系类型（受控枚举） ───────────────────────────
#
# 模型最容易在这里漂移：同一段关系被写成「朋友 / 好友 / 挚友 / 知己」。
# 所以**类型进枚举，措辞进 label**——
# 不做同义归并，既省一次模型调用，也不会把「关系破裂」抹平。


class RelationType(str, Enum):
    """关系的类型。"""

    KINSHIP = "kinship"
    FRIEND = "friend"
    COLLEAGUE = "colleague"
    SUPERIOR = "superior"
    SUBORDINATE = "subordinate"
    PATRON = "patron"
    MENTOR = "mentor"
    RIVAL = "rival"
    ADVERSARY = "adversary"
    ENEMY = "enemy"
    ROMANTIC = "romantic"
    ACQUAINTANCE = "acquaintance"
    OTHER = "other"


RELATION_TYPE_LABELS: dict[str, str] = {
    "kinship": "亲属",
    "friend": "朋友",
    "colleague": "同僚",
    "superior": "上级",
    "subordinate": "下属",
    "patron": "委托",
    "mentor": "师承",
    "rival": "竞争",
    "adversary": "对手",
    "enemy": "敌人",
    "romantic": "情感",
    "acquaintance": "相识",
    "other": "其他",
}

#: 关系的变化种类。
#:
#: 只有前五种会产生**新状态**；``sustained`` 只延展有效期、追加证据——
#: 否则一次寒暄就算一次「关系变化」。
ChangeKind = Literal[
    "formed", "strengthened", "strained", "broken", "restored", "sustained"
]

CHANGE_KIND_LABELS: dict[str, str] = {
    "formed": "建立",
    "strengthened": "加深",
    "strained": "裂痕",
    "broken": "破裂",
    "restored": "修复",
    "sustained": "维持",
}

#: 「怎么建立的」——受控枚举，自由描述进 ``summary``。
BasisKind = Literal[
    "first_meeting",
    "kinship",
    "employment",
    "favor",
    "conflict",
    "betrayal",
    "shared_secret",
    "reconciliation",
    "other",
]

BASIS_LABELS: dict[str, str] = {
    "first_meeting": "初次相见",
    "kinship": "血缘亲属",
    "employment": "雇佣 / 职务",
    "favor": "恩义相助",
    "conflict": "冲突结怨",
    "betrayal": "背信",
    "shared_secret": "共同秘密",
    "reconciliation": "和解",
    "other": "其他",
}

Polarity = Literal["positive", "neutral", "negative"]

POLARITY_LABELS: dict[str, str] = {
    "positive": "亲近",
    "neutral": "中性",
    "negative": "对立",
}

#: 产生新状态的变化种类。
STATE_CHANGE_KINDS: frozenset[str] = frozenset(
    {"formed", "strengthened", "strained", "broken", "restored"}
)

#: 结构性关系：亲属、雇佣、师承这类是**事实**，出现一章就成立。
#: 情感类（朋友 / 敌人 / 情感）只在一章出现更像一次摩擦，需要复现。
STRUCTURAL_RELATION_TYPES: frozenset[str] = frozenset(
    {"kinship", "employment", "superior", "subordinate", "patron", "mentor"}
)

#: 情感类关系的最低复现章数（与观察项门槛同构。
REPEAT_THRESHOLD = 2

#: 一条边的状态最多带几条原文依据。
MAX_EVIDENCE = 3


# ── 人名合理性 ─────────────────────────────────────
#
# 关系两端的名字必须像**一个人**。模型偶尔会把车厢号、地名、国家、
# 泛称（「十五号的英国」「列车员」「乘客」）填进来，它们会在图上
# 变成莫名其妙的节点。这里做一层保守过滤：只拦明显不是人名的，
# 不试图判断「这个名字好不好」。

#: 出现这些字符基本不是人名（「的」极少出现在姓名里）。
_BAD_NAME_CHARS = re.compile(r"[0-9０-９]|的|号")

#: 明确不是人名的词（泛称 / 角色 / 场景 / 机构）。
_NON_PERSON_WORDS: frozenset[str] = frozenset(
    {
        # 代词 / 泛称
        "他", "她", "我", "你", "他们", "她们", "我们", "你们",
        "众人", "大家", "所有人", "某人", "有人", "别人", "对方",
        "这个人", "那个人", "那个男人", "那个女人",
        "男人", "女人", "老人", "年轻人", "孩子", "小孩", "男孩", "女孩",
        "两个孩子", "女儿", "儿子", "妹妹", "姐姐", "哥哥", "弟弟",
        "父亲", "母亲", "父母", "双亲", "妻子", "丈夫", "全家",
        "一家人", "家族", "家人",
        # 职业 / 身份 / 头衔（单独的称谓不是人名）
        "乘客", "旅客", "列车员", "乘务员", "列车长", "侍者", "服务员",
        "警察", "警探", "侦探", "医生", "护士", "军官", "士兵", "船长",
        "司机", "律师", "法官", "检察官", "地方检察官", "秘书", "私人秘书",
        "佣人", "男佣人", "女佣人", "仆人", "管家", "园丁", "保姆",
        "教师", "家庭教师", "作家", "记者", "商人", "董事", "经理",
        "先生", "小姐", "夫人", "太太", "女士", "伯爵", "公爵", "公主",
        "王子", "国王", "女王", "王后", "将军", "上校", "中尉", "上尉",
        "少校", "教授", "博士",
        # 无名指代 / 场景
        "被害者", "被害人", "受害者", "死者", "凶手", "罪犯", "嫌疑人",
        "死胎儿", "胎儿", "婴儿", "尸体",
        "那个意大利人", "那个美国人", "那个英国人", "那个法国人",
        "那个德国人", "那个俄国人", "那个中国人", "外国人",
        "美国老", "地方", "私人", "餐车", "车厢", "包厢", "房间",
        "车站", "月台", "旅馆", "饭店",
        # 机构 / 缩写
        "ＡＯＣ", "AOC", "Ａ·Ｏ·Ｃ",
    }
)

#: 姓氏后面可以跟的称谓——「阿姆斯特朗上校」这种是可以保留的人物称呼。
_TITLE_SUFFIXES: tuple[str, ...] = (
    "上校", "中尉", "上尉", "少校", "将军", "公爵", "伯爵", "公主",
    "王子", "先生", "小姐", "太太", "夫人", "女士", "医生", "博士",
    "教授", "检察官", "秘书", "佣人", "侍者", "列车员", "乘务员",
    "列车长", "船长", "管家", "护士", "司机", "园丁", "保姆",
    "律师", "法官", "侦探", "警探", "警察",
)

#: 「英国人」「法国人」这类按国籍的泛称。
_NATIONALITY_RE = re.compile(
    r"^(英国|法国|美国|德国|意大利|俄国|中国|日本|比利时|瑞典|挪威|"
    r"荷兰|西班牙|奥地利|匈牙利|波兰|土耳其)(人|老|男|女|佬)?$"
)

#: 全大写拉丁缩写（AOC / ＡＯＣ）：是机构 / 代号，不是人名。
_ACRONYM_RE = re.compile(r"^[A-ZＡ-Ｚ][A-ZＡ-Ｚ·.\s]{1,7}$")

#: 以「那个 / 两个 / 一位…」开头的指代词。
_DETERMINER_RE = re.compile(
    r"^(那个|这个|两个|几个|一个|一位|一位位|某些|所有|全体|任何|某位|各位)"
)


def is_plausible_person_name(name: str) -> bool:
    """这个名字像不像**一个有名字的人**？

    只拦明显不是的：
    - 车厢号 / 地点 / 国家（含数字、号、的，或国家/地区后缀）；
    - 无名指代与角色（被害者、女儿、公爵、男佣人、那个意大利人）；
    - 机构缩写（AOC）；
    - 单独的称谓（先生 / 上校），但**保留**「阿姆斯特朗上校」这类称呼。
    """
    text = (name or "").strip()
    # 人物库里的名字可能是「赫尔克里·波洛 Hercule Poirot」这种双语全名，
    # 长度放宽到 40；真正要拦的是车厢号 / 地名 / 泛称，不是长名字。
    if not text or len(text) > 40:
        return False
    if _BAD_NAME_CHARS.search(text):
        return False
    if text in _NON_PERSON_WORDS:
        return False
    if _NATIONALITY_RE.match(text):
        return False
    if _ACRONYM_RE.match(text):
        return False
    if _DETERMINER_RE.match(text):
        return False
    if text.endswith(("国", "省", "市", "县", "街", "路")):
        return False

    # 单独的称谓 / 角色词：剥掉称谓后什么都不剩（或只剩一个角色词）→ 拒绝。
    for suffix in _TITLE_SUFFIXES:
        if text.endswith(suffix) and len(text) > len(suffix):
            base = text[: -len(suffix)].strip()
            if len(base) < 2 or base in _NON_PERSON_WORDS:
                return False
            if base.endswith(("的", "和", "与", "在", "是")):
                return False
            break
    return True


def is_plausible_person_name(name: str) -> bool:
    """这个名字像不像一个人？

    只拦**明显不是**的（车厢号、地名、国家、泛称），
    不判断名字本身是否好听 / 是否符合史实。
    """
    text = (name or "").strip()
    # 人物库里的名字可能是「赫尔克里·波洛 Hercule Poirot」这种双语全名，
    # 长度放宽到 40；真正要拦的是车厢号 / 地名 / 泛称，不是长名字。
    if not text or len(text) > 40:
        return False
    if _BAD_NAME_CHARS.search(text):
        return False
    if text in _NON_PERSON_WORDS:
        return False
    if _NATIONALITY_RE.match(text):
        return False
    if text.endswith(("国", "省", "市", "县", "街", "路")):
        return False
    return True


class RelationObservation(BaseModel):
    """**章级**原始观察：这一章里，他和某个人的关系发生了什么。

    这是关系链路的原子单位——一章一对人可以有 0~N 条
    （建立、加深、破裂各一条）。聚合只读这张表。
    """

    relation_id: str = Field(default="", description="主键（仓储生成）")
    character_id: str = Field(
        ..., description="本次扫描的视角人物（作用域，不一定是关系主体）"
    )
    material_id: str
    chapter_no: int = 0
    chapter_title: str = ""
    source_name: str = Field(
        default="", description="关系的这一端（谁）；空 = 视角人物本人"
    )
    source_character_id: str | None = Field(
        default=None, description="能对上人物库就填，否则空"
    )
    target_name: str = Field(..., description="对方在原文里的称呼（已归一化）")
    target_character_id: str | None = Field(
        default=None, description="能对上人物库就填，否则空"
    )
    relation_type: RelationType = RelationType.OTHER
    label: str = Field(default="", description="具体说法，如「挚友」「老搭档」")
    attitude: str = Field(default="", description="他对此人的态度")
    polarity: Polarity = "neutral"
    change_kind: ChangeKind = "sustained"
    basis: BasisKind = "other"
    summary: str = Field(default="", description="这一章关系发生了什么")
    quote: str = Field(default="", description="逐字原文")
    scene_id: str = ""
    strength: Literal["certain", "uncertain"] = "certain"
    created_at: str = ""


class RelationState(BaseModel):
    """**聚合后**的一个状态区间：从某一章起，这条边处于某种状态。"""

    state_id: str = Field(default="", description="主键（仓储生成）")
    character_id: str
    material_id: str
    source_name: str = Field(
        default="", description="关系的这一端（谁）；空 = 视角人物本人"
    )
    source_character_id: str | None = None
    target_name: str
    target_character_id: str | None = None
    relation_type: RelationType = RelationType.OTHER
    label: str = ""
    attitude: str = ""
    polarity: Polarity = "neutral"
    change_kind: ChangeKind = "formed"
    basis: BasisKind = "other"
    summary: str = ""
    from_chapter: int = Field(default=0, description="这一状态从第几章开始")
    until_chapter: int | None = Field(
        default=None, description="到第几章结束；None = 到书末仍未结束"
    )
    evidence: list[dict[str, str]] = Field(default_factory=list)
    created_at: str = ""

    @property
    def is_open(self) -> bool:
        """这一状态是否仍然有效。"""
        return self.until_chapter is None


class RelationEdge(BaseModel):
    """图上的边：一条关系 + 它在当前时点的状态 + 完整历史。"""

    source: str = Field(..., description="主体：character_id 或 name:<资料>:<名字>")
    source_name: str = ""
    target: str
    target_name: str
    material_id: str
    material_title: str = ""
    state: RelationState
    history: list[RelationState] = Field(default_factory=list)


class RelationGraph(BaseModel):
    """某一本书、某一章时点的关系快照。"""

    character_id: str
    material_id: str = ""
    material_title: str = ""
    at_chapter: int = 0
    chapters_total: int = 0
    works: list[dict[str, object]] = Field(
        default_factory=list, description="这个人有哪些书可以切换"
    )
    nodes: list[dict[str, str]] = Field(
        default_factory=list, description="{id, name, kind}"
    )
    edges: list[RelationEdge] = Field(default_factory=list)
    weak: list[dict[str, object]] = Field(
        default_factory=list, description="复现不足、不画进主图的弱关系"
    )


class RelationAggregateResult(BaseModel):
    """聚合产物：正式状态 + 弱关系。"""

    states: list[RelationState] = Field(default_factory=list)
    weak: list[dict[str, object]] = Field(default_factory=list)
