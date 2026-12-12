"""IS-04 故事背景目录服务 —— 把 BU-12 的案卷库适配成给表现层用的形态。

表现层（Web / Electron）不能直接碰 BU 层（架构铁律），
因此这里把「故事背景」暴露成纯数据：
标题、简介、目标、章节骨架、建议阵容、线索政策。
"""

from __future__ import annotations

from typing import Any

from digital_person.core.bu.story_beats import StoryBeatsService
from digital_person.core.bu.story_scenario import StoryScenarioService


class ScenarioCatalogService:
    """IS-04 主实现。"""

    def __init__(
        self,
        scenarios: StoryScenarioService,
        beats: StoryBeatsService,
    ) -> None:
        self.scenarios = scenarios
        self.beats = beats

    def list_all(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for sc in self.scenarios.list_all():
            item = sc.to_dict()
            chapters = self.beats.load(sc.beat_template)
            item["chapters"] = [
                {
                    "index": b.index,
                    "name": b.name,
                    "must_happen": b.must_happen,
                    "is_turning_point": b.is_turning_point,
                }
                for b in chapters
            ]
            item["chapter_count"] = len(chapters)
            out.append(item)
        return out

    def get(self, scenario_id: str) -> dict[str, Any] | None:
        sc = self.scenarios.get(scenario_id)
        if sc is None:
            return None
        for item in self.list_all():
            if item["scenario_id"] == scenario_id:
                return item
        return None
