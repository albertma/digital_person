"""Stage ⑤ 报告：覆盖度。

「抽到了 12 条性格」听起来很美，但它可能是全书 2% 的产物。
所以报告必须回答四个问题：

1. **扫了多少？** —— 场景数、章节数。
2. **漏了多少？** —— 没被覆盖的章节、跳过的场景、失败的批次。
3. **产出多少？** —— 每个维度各几条。
4. **哪些站不住？** —— 证据薄弱的条目。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.scan import (
    CharacterEvent,
    CharacterScene,
    Scene,
    ScanCoverage,
)


class CoverageReporter:
    """Stage ⑤ 主实现。"""

    def build(
        self,
        material_id: str,
        title: str,
        scenes: list[Scene],
        character_scenes: list[CharacterScene],
        events: list[CharacterEvent],
        dimensions: dict[str, list[dict[str, Any]]] | None = None,
        structure: str = "flat",
        skipped_scenes: int = 0,
        failed_batches: int = 0,
        weak_items: list[dict[str, Any]] | None = None,
        failed_dimensions: list[dict[str, Any]] | None = None,
        chapters_digested: int = 0,
        digest_failures: list[dict[str, Any]] | None = None,
    ) -> ScanCoverage:
        """汇总覆盖度。"""
        scene_ids = {s.scene_id for s in scenes}
        char_scene_ids = {c.scene_id for c in character_scenes}
        scanned = {ev.scene_id for ev in events}

        all_chapters = {s.chapter_no for s in scenes}
        covered_chapters = {
            s.chapter_no for s in scenes if s.scene_id in char_scene_ids
        }
        covered_chapters &= all_chapters
        missed = sorted(all_chapters - covered_chapters)

        counts: dict[str, int] = {}
        for dimension, items in (dimensions or {}).items():
            counts[dimension] = len(items)

        # 「调用挂了」和「这本书里没有这类事件」必须分开。
        #
        # 两者在列表上都表现为「这个维度 0 条」，
        # 但含义完全不同：前者要重试，后者是事实。
        raw_failed = list(failed_dimensions or [])
        # 「模型没给出结论」也算失败——
        # 它既不是调用挂了，也不是书里没有，
        # 但结果同样是「这个维度 0 条」，用户需要看见原因。
        real_failed = [
            d
            for d in raw_failed
            if d.get("kind") not in ("no_events", "merged")
        ]
        # 同一个维度可能有多个原因（既没事件、又被合并过），
        # 展示时按维度合并，别让用户看到重复的维度名。
        #
        # 「没事件」和「被合并」是两回事：
        # 前者是书里真没有，后者是内容与另一维度重复、归到那边去了。
        # 混在一起显示成「本书里没有相应事件」是**错的**——
        # 会让用户以为这个人物真的没有这一面。
        empty_by_dim: dict[str, list[str]] = {}
        merged_by_dim: dict[str, list[str]] = {}
        for d in raw_failed:
            kind = d.get("kind")
            if kind not in ("no_events", "merged"):
                continue
            dim = d.get("dimension", "")
            reason = d.get("error", "")
            bucket = merged_by_dim if kind == "merged" else empty_by_dim
            if reason not in bucket.setdefault(dim, []):
                bucket[dim].append(reason)
        empty = [
            {
                "dimension": dim,
                "error": "；".join(reasons),
                "kind": "no_events",
            }
            for dim, reasons in empty_by_dim.items()
        ]
        merged = [
            {
                "dimension": dim,
                "error": "；".join(reasons),
                "kind": "merged",
            }
            for dim, reasons in merged_by_dim.items()
        ]

        return ScanCoverage(
            material_id=material_id,
            title=title,
            structure="chapters" if structure == "chapters" else "flat",
            total_scenes=len(scenes),
            character_scenes=len(character_scenes),
            scanned_scenes=len(scanned & scene_ids),
            skipped_scenes=skipped_scenes,
            failed_batches=failed_batches,
            chapters_total=len(all_chapters),
            chapters_covered=len(covered_chapters),
            chapters_missed=missed,
            dimension_counts=counts,
            weak_items=list(weak_items or []),
            failed_dimensions=real_failed,
            empty_dimensions=empty,
            merged_dimensions=merged,
            chapters_digested=chapters_digested,
            digest_failures=list(digest_failures or []),
        )
