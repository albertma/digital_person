"""BU-08 剧情骨架 —— 默认实现（存储化模板）。"""

from __future__ import annotations

from dataclasses import asdict

from digital_person.core.bu.story_beats.story_beats_base import (
    BEAT_TEMPLATES,
    COLLECTION,
    DEFAULT_TEMPLATE,
    Beat,
    StoryBeatsServiceBase,
)
from digital_person.core.fs.storage.storage_base import StorageBase


def _row_to_beat(row: dict) -> Beat:
    """存储行 → Beat（剥离存储层附加字段，如 template）。"""
    return Beat(**{k: v for k, v in row.items() if k in Beat.__dataclass_fields__})


class StoryBeatsService(StoryBeatsServiceBase):
    """BU-08 主实现。

    启动时把所有注册模板（`BEAT_TEMPLATES`）写入存储；
    `load()` 严格按 template 字段过滤，**不允许多模板互相污染**
    （否则 orient_express 的第 3 拍会混进 default 的第 3 拍）。
    """

    def __init__(self, store: StorageBase) -> None:
        self.store = store
        for template_id, template in BEAT_TEMPLATES.items():
            if not self.load(template_id):
                for beat in template:
                    self.store.save(
                        COLLECTION,
                        f"{template_id}:{beat.index}",
                        {**asdict(beat), "template": template_id},
                    )

    def load(self, template_id: str = "default") -> list[Beat]:
        # 严格按 template 字段过滤
        rows = [
            r for r in self.store.query(COLLECTION) if r.get("template") == template_id
        ]
        if not rows:
            # 兼容无 template 字段的旧数据（全部视为 default）
            if template_id == "default":
                rows = [
                    r
                    for r in self.store.query(COLLECTION)
                    if "template" not in r and str(r.get("index", "")).isdigit()
                ]
        if not rows:
            # 存储里没有：直接返回注册表中的模板（保证任何环境都能跑）
            return list(BEAT_TEMPLATES.get(template_id) or DEFAULT_TEMPLATE)
        rows.sort(key=lambda r: r["index"])
        return [_row_to_beat(r) for r in rows]

    def current(self, template_id: str, beat_index: int) -> Beat | None:
        beats = self.load(template_id)
        for beat in beats:
            if beat.index == beat_index:
                return beat
        return None

    def advance(self, template_id: str, beat_index: int) -> int:
        beats = self.load(template_id)
        nxt = beat_index + 1
        if beats and nxt > beats[-1].index:
            return beat_index
        return nxt

    def total(self, template_id: str = "default") -> int:
        """节拍总数。"""
        return len(self.load(template_id))
