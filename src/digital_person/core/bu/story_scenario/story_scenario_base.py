"""BU-12 故事背景 —— 抽象契约层。

「故事背景」= 引导流程第 2 步所选的那个案子：标题、目标、开场场景、
叙事规则、章节骨架、建议阵容、线索政策。

它与 BU-08 剧情骨架的关系：

- **故事背景（scenario）** 是"演哪一出戏"：可读的名字 + 简介 + 阵容 + 规则；
- **剧情骨架（beat template）** 是"这一出戏分几章、每章必须发生什么"。

因此 scenario 只**引用** beat_template id，不复制章节内容 —— 避免两处真相源。

默认实现见 `story_scenario.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

#: 线索政策取值 —— 与 contracts.world 的 Literal 保持一致。
EVIDENCE_POLICIES = ("shared", "private")


@dataclass
class Scenario:
    """一个可被选中的故事背景。"""

    scenario_id: str
    title: str
    tagline: str = ""
    synopsis: str = ""
    goal: str = ""
    place: str = ""
    time: str = ""
    weather: str | None = None
    description: str | None = None
    narrative_rules: list[str] = field(default_factory=list)
    beat_template: str = "default"
    suggested_cast: list[str] = field(default_factory=list)
    evidence_policy: str = "shared"

    def to_dict(self) -> dict:
        """转成可直接 JSON 序列化的字典（Web 层用）。"""
        return {
            "scenario_id": self.scenario_id,
            "title": self.title,
            "tagline": self.tagline,
            "synopsis": self.synopsis,
            "goal": self.goal,
            "place": self.place,
            "time": self.time,
            "weather": self.weather,
            "description": self.description,
            "narrative_rules": list(self.narrative_rules),
            "beat_template": self.beat_template,
            "suggested_cast": list(self.suggested_cast),
            "evidence_policy": self.evidence_policy,
        }


class StoryScenarioServiceBase(ABC):
    """故事背景契约。"""

    @abstractmethod
    def list_all(self) -> list[Scenario]:
        """列出全部可选的故事背景。"""

    @abstractmethod
    def get(self, scenario_id: str) -> Scenario | None:
        """按 id 取故事背景，不存在返回 None。"""
