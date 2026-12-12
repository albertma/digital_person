"""BU-12 故事背景 —— 默认实现（内置案卷库）。

目录里的每一条背景都是**可演出的开局**：

- `orient_express_murder` —— 《东方快车谋杀案》原作九章。
  两位侦探同框时，线索与细节对二人**完全等同**（本格推理的公平性），
  但推理路径、方法论、结论各走各的。
"""

from __future__ import annotations

from digital_person.core.bu.story_scenario.story_scenario_base import (
    Scenario,
    StoryScenarioServiceBase,
)

#: 内置案卷库。
SCENARIOS: list[Scenario] = [
    Scenario(
        scenario_id="orient_express_murder",
        title="东方快车谋杀案",
        tagline="暴雪困住的列车 · 一间从内部反锁的包厢",
        synopsis=(
            "美国富商雷切特在前往伊斯坦布尔的车上被刺十余刀，"
            "包厢门从内侧反锁，窗外雪地没有一枚脚印。"
            "车上挤满各怀心事的乘客——以及两位被同时请来的侦探。"
        ),
        goal="找出杀害雷切特的真凶，并解释那把不可能存在的凶器",
        place="东方快车 · 餐车",
        time="午夜过后",
        weather="暴雪，列车因积雪停驶于温科夫齐附近",
        description=(
            "列车停在被暴雪封锁的山道中。雷切特的尸体已从包厢被发现，"
            "而包厢门从内侧反锁，窗外雪地却没有任何脚印。"
        ),
        narrative_rules=[
            "按原作《东方快车谋杀案》的案件顺序推进：雪困→命案→勘查→物证→问询→旧案→真相→裁量",
            "乘客（雷切特、列车员、女仆、各色旅人）由导演作为背景人物引入，不由两位主角扮演",
            "线索与现场细节对所有在场侦探完全等同（本格推理的公平性）",
            "两位侦探各用自己方法论：福尔摩斯重物证演绎，波洛重心理与秩序；结论可以互相冲突",
            "尊重原作核心诡计，但允许外来侦探的介入产生新的演绎与结论",
        ],
        beat_template="orient_express",
        suggested_cast=["poirot_canon_v1", "holmes_canon_v1"],
        evidence_policy="shared",
    ),
    Scenario(
        scenario_id="nile_murder",
        title="尼罗河上的惨案",
        tagline="行驶中的邮轮 · 一具被鱼叉刺穿胸膛的尸体",
        synopsis=(
            "Linnet  Ridgeway 小姐在尼罗河邮轮上被鱼叉刺死，"
            "船上人人都有动机，人人都有不在场证明说得滴水不漏。"
        ),
        goal="查明谁刺杀了 Linnet，并解释那颗被取走又塞回去的鱼叉",
        place="尼罗河邮轮 · 头等舱走廊",
        time="午后，第二场麻将局散场时",
        weather="河面无风，热得发闷",
        description=(
            "鱼叉的铜柄上还缠着亚麻绳结，凶手竟有胆量把它原样塞回死者胸口。"
        ),
        narrative_rules=[
            "按原作案件顺序推进：船上闲谈→命案→勘查→不在场证明→动机浮现→真相→结案",
            "船上人物由导演作为背景人物引入，不由主角扮演",
            "线索与细节对所有在场侦探完全等同",
        ],
        beat_template="default",
        suggested_cast=["poirot_canon_v1"],
        evidence_policy="shared",
    ),
    Scenario(
        scenario_id="free_case",
        title="自由案件（通用本格五拍）",
        tagline="空白背景 · 由导演即兴生成",
        synopsis="没有预设案卷：给一个目标，导演现场编排出五拍结构。",
        goal="（请在演绎面板里填写目标）",
        place="某处封闭空间",
        time="夜",
        weather="阴",
        description="",
        narrative_rules=[
            "线索与细节对所有在场侦探完全等同",
            "允许偏离任何既有原作",
        ],
        beat_template="default",
        suggested_cast=[],
        evidence_policy="shared",
    ),
]


class StoryScenarioService(StoryScenarioServiceBase):
    """BU-12 主实现。"""

    def __init__(self, scenarios: list[Scenario] | None = None) -> None:
        self._scenarios = {s.scenario_id: s for s in (scenarios or SCENARIOS)}

    def list_all(self) -> list[Scenario]:
        return list(self._scenarios.values())

    def get(self, scenario_id: str) -> Scenario | None:
        return self._scenarios.get(scenario_id)
