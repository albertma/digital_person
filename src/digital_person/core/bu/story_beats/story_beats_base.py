"""BU-08 剧情骨架 —— 抽象契约层。

"半开放演绎"的关键：每个节拍只规定"必须发生什么"，不规定"人物该说什么"。
人物看不见骨架，因此剧情可以真正涌现。

默认实现见 `story_beats.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

COLLECTION = "beat_templates"


@dataclass
class Beat:
    """一个剧情节拍。"""

    index: int
    name: str
    must_happen: str
    guidance: str = ""
    is_turning_point: bool = False


DEFAULT_TEMPLATE: list[Beat] = [
    Beat(0, "开端", "确立场景、在场人物与初始矛盾", "让最主动的人物先开口"),
    Beat(1, "冲突升级", "不同人物对同一问题给出彼此冲突的判断", "引导两位人物各亮出方法论"),
    Beat(2, "转折", "出现一条改变局面的关键线索", "让某位人物发现一个他人未见的细节"),
    Beat(3, "高潮", "真相逼近，各方给出最终解释", "制造正面对峙或合作"),
    Beat(4, "收尾", "收束，给出结案或留下开放问题", "让最先沉默的人开口"),
]

#: 《东方快车谋杀案》章节骨架 —— 按原作叙事顺序。
#:
#: 用于「重演原作」的混合故事：波洛与福尔摩斯同车，
#: 剧情沿原作案件顺序推进（雪困→命案→勘查→物证→问询→旧案→真相→裁量），
#: 但两位侦探的推导路径与结论**不由模板规定**，可以与原作不同。
#: 章节名即渲染时的章节标题。
ORIENT_EXPRESS_TEMPLATE: list[Beat] = [
    Beat(
        0,
        "楔子 · 雪困孤车",
        "列车因暴雪停滞在温科夫齐附近；雷切特（卡塞蒂）向波洛求庇护，被断然拒绝",
        "确立封闭空间与雷切特的恐惧；点出波洛拒保的价值观；福尔摩斯是车厢里的意外在场者",
    ),
    Beat(
        1,
        "第一章 · 午夜命案",
        "深夜列车员敲门无人应答；雷切特被发现身中十余刀身亡",
        "由列车员敲门发现案发；两位侦探先后赶到包厢",
    ),
    Beat(
        2,
        "第二章 · 现场勘查",
        "尸检刀伤深浅不一似多人所为；房内物证被逐一勘验",
        "福尔摩斯以物证演绎主导现场勘验；波洛关注『反常之处』",
    ),
    Beat(
        3,
        "第三章 · 反常物证",
        "烧毁的信纸残片、停摆的怀表、绣 H 的手帕、烟斗通条、纽扣与车员制服逐一出现",
        "让两位侦探各自抓住一条物证并给出互相矛盾的解读",
    ),
    Beat(
        4,
        "第四章 · 证词迷宫",
        "问询乘客开始：证词看似滴水不漏，却彼此矛盾",
        "导演以事实形式引入乘客证词；两位侦探交叉质疑其矛盾",
    ),
    Beat(
        5,
        "第五章 · 阿姆斯特朗之影",
        "信纸残片拼出 Armstrong；阿姆斯特朗旧案惨剧浮出水面",
        "转折点：让一位侦探拼出关联，另一位对『复仇叙事』保持怀疑",
        is_turning_point=True,
    ),
    Beat(
        6,
        "第六章 · 谎言的拼图",
        "乘客们与阿姆斯特朗家的隐秘关联被逐一揭出",
        "每条关联必须有物证或证词支撑，不许凭空指认；两位侦探分工排查",
    ),
    Beat(
        7,
        "第七章 · 真相成形",
        "复仇陪审团的完整推断成形；两种解释并存对峙",
        "让两位侦探各自给出完整解释并正面碰撞；这是高潮",
        is_turning_point=True,
    ),
    Beat(
        8,
        "尾声 · 裁量",
        "结案陈述与抉择：法理与人情，向谁交代",
        "两位侦探各自表态；结局可以与原作相同，也可以不同",
    ),
]

#: 已注册的节拍模板。story_beats.py 启动时全部写入存储。
BEAT_TEMPLATES: dict[str, list[Beat]] = {
    "default": DEFAULT_TEMPLATE,
    "orient_express": ORIENT_EXPRESS_TEMPLATE,
}

#: 节拍模板的显示名。前端不写死这些名字——
#: 新增模板时前端自动多出一项，不用改前端代码。
BEAT_TEMPLATE_LABELS: dict[str, str] = {
    "default": "通用五拍",
    "orient_express": "东方快车 · 原作九章",
}


class StoryBeatsServiceBase(ABC):
    """剧情骨架契约。"""

    @abstractmethod
    def load(self, template_id: str = "default") -> list[Beat]:
        """加载一套节拍模板。"""

    @abstractmethod
    def current(self, template_id: str, beat_index: int) -> Beat | None:
        """取当前节拍。"""

    @abstractmethod
    def advance(self, template_id: str, beat_index: int) -> int:
        """推进到下一节拍的索引；已是最后一个则原地不动。"""

    @abstractmethod
    def total(self, template_id: str = "default") -> int:
        """节拍总数 —— 让导演知道故事还剩多少拍。"""
