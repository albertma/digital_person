"""BU-18 人物关系图谱 —— 跨章聚合。

## 为什么聚合是**规则**而不是模型

「这条关系稳不稳」= 「它在几个不同章节出现过」。
这是**可判定的事实**，用章号数一下就行——
和人物特性聚合同一个理由：门槛由代码判定，不靠模型自觉。

## 状态怎么切

```
第 2 章 formed      → 开一个状态 [2, …)
第 5 章 sustained   → 只延展有效期，不产生新状态
第 9 章 strained    → 关掉旧状态（到第 8 章），开新状态 [9, …)
```

一条边 = 一对人 + 一本书；它的历史就是这串不重叠的区间。
拖动时间轴时，取「``from_chapter <= N <= until_chapter``」的那一条。

## 门槛

| 类型 | 门槛 | 理由 |
|---|---|---|
| 亲属 / 雇佣 / 上下级 / 师承 | 1 章 | 结构性事实，出现一次就成立 |
| 朋友 / 敌人 / 情感 / 竞争 | 2 章 | 只在一章出现更像一次摩擦 |

未达门槛的进 ``weak`` 区，**不画进主图**——
让人判断，而不是系统替他决定「他们没关系」。
"""

from __future__ import annotations

import re
from typing import Callable

from digital_person.contracts.relation import (
    MAX_EVIDENCE,
    REPEAT_THRESHOLD,
    STATE_CHANGE_KINDS,
    STRUCTURAL_RELATION_TYPES,
    RelationAggregateResult,
    RelationObservation,
    RelationState,
    RelationType,
    is_plausible_person_name,
)
from digital_person.core.bu.character_scan.presence_index import strip_honorifics
from digital_person.core.bu.relation_graph.relation_graph_base import (
    RelationGraphBase,
)

#: 名字归一化时去掉的标点与空白。
_PUNCT_RE = re.compile(r"[\s，。、；：！？「」『』（）()《》“”‘’…—\-·．・]+")


def normalize_target(name: str) -> str:
    """对方名字的归一化：去称号、去标点空白。

    「华生医生」与「华生」必须是同一条边——
    否则同一段关系在图上会裂成两条。
    """
    out = (name or "").strip()
    if not out:
        return ""
    out = strip_honorifics(out)
    return _PUNCT_RE.sub("", out) or out


def _relation_type(value: object) -> RelationType:
    """字符串 / 枚举 → RelationType（非法值降级 other）。"""
    if isinstance(value, RelationType):
        return value
    try:
        return RelationType(str(value))
    except ValueError:
        return RelationType.OTHER


class RelationGraphAggregator(RelationGraphBase):
    """BU-18 主实现。"""

    def aggregate(
        self,
        rows: list[RelationObservation],
        canonicalize: Callable[[str], str] | None = None,
        default_source: str = "",
    ) -> RelationAggregateResult:
        """章级观察 → 状态区间 + 弱关系。

        关系是**一对人**：``(source, target)`` 两边都要归一。
        旧数据 / 没填 source 的，用 ``default_source``（视角人物）兜底。
        """
        canonicalize = canonicalize or normalize_target

        groups: dict[tuple[str, str], list[RelationObservation]] = {}
        for row in rows:
            source = canonicalize(row.source_name or default_source)
            target = canonicalize(row.target_name)
            if not source or not target or source == target:
                continue
            if not is_plausible_person_name(source) or not is_plausible_person_name(
                target
            ):
                continue
            groups.setdefault((source, target), []).append(row)

        states: list[RelationState] = []
        weak: list[dict[str, object]] = []

        for (source_key, target_key), group in groups.items():
            group.sort(key=lambda r: (r.chapter_no, r.relation_id))
            pair_states = self._states_for_pair(
                source_key, target_key, group
            )
            chapters = sorted({r.chapter_no for r in group})
            latest = pair_states[-1] if pair_states else None
            need = self._threshold(latest)
            if latest is None or len(chapters) < need:
                weak.append(
                    {
                        "source_name": source_key,
                        "target_name": target_key,
                        "relation_type": (
                            latest.relation_type.value if latest else "other"
                        ),
                        "chapters": chapters,
                        "reason": (
                            f"只在 {len(chapters)} 章出现，门槛是 {need} 章"
                        ),
                    }
                )
                continue
            states.extend(pair_states)

        states.sort(
            key=lambda s: (s.source_name, s.target_name, s.from_chapter)
        )
        return RelationAggregateResult(states=states, weak=weak)

    # ── 内部 ──────────────────────────────────
    #: 起因本身是「结构性事实」的——亲属、雇佣、共同秘密、和解——
    #: 一章明确交代就成立，不需要复现。
    STRUCTURAL_BASES: frozenset[str] = frozenset(
        {"kinship", "employment", "shared_secret", "reconciliation"}
    )

    @classmethod
    def _threshold(cls, latest: RelationState | None) -> int:
        """门槛：结构性关系 1 章，其余 2 章。"""
        if latest is None:
            return REPEAT_THRESHOLD
        # 既有关系（sustained）是**明确交代的事实**，不是一次互动：
        # 揭底章一次说清十几对关系是常态，不该因为只出现一章被丢掉。
        if latest.change_kind == "sustained":
            return 1
        if latest.relation_type.value in STRUCTURAL_RELATION_TYPES:
            return 1
        if latest.basis in cls.STRUCTURAL_BASES:
            return 1
        return REPEAT_THRESHOLD

    def _states_for_pair(
        self,
        source_key: str,
        target_key: str,
        group: list[RelationObservation],
    ) -> list[RelationState]:
        """一对人的状态切分。"""
        states: list[RelationState] = []
        current: RelationState | None = None
        for row in group:
            if row.change_kind in STATE_CHANGE_KINDS:
                if current is not None:
                    if row.chapter_no <= current.from_chapter:
                        # 同一章里又变了一次：后一条覆盖前一条。
                        # 否则两段区间会在这章重叠，快照会画出两条边。
                        states.pop()
                    else:
                        # 状态在第 row 章之前结束——不是在这一章「紧接着换」。
                        current.until_chapter = row.chapter_no - 1
                current = self._open_state(source_key, target_key, row)
                states.append(current)
                continue

            # sustained：只延展有效期、追加证据。
            if current is None:
                # 没有起始就出现的提及——按它自己的变化种类开一段状态：
                # sustained 表示「本章明确交代的既有关系」，
                # 不能改写成 formed（那会把事实说成「这一章才建立」）。
                current = self._open_state(source_key, target_key, row)
                states.append(current)
                continue
            current.until_chapter = None
            if row.label:
                current.label = row.label
            if row.attitude:
                current.attitude = row.attitude
            if row.summary:
                current.summary = row.summary
            self._add_evidence(current, row)
        return states

    @staticmethod
    def _open_state(
        source_key: str,
        target_key: str,
        row: RelationObservation,
        change_kind: str | None = None,
    ) -> RelationState:
        state = RelationState(
            character_id=row.character_id,
            material_id=row.material_id,
            source_name=source_key,
            source_character_id=row.source_character_id,
            target_name=target_key,
            target_character_id=row.target_character_id,
            relation_type=_relation_type(row.relation_type),
            label=row.label,
            attitude=row.attitude,
            polarity=row.polarity,
            change_kind=(change_kind or row.change_kind),  # type: ignore[arg-type]
            basis=row.basis,
            summary=row.summary,
            from_chapter=row.chapter_no,
            until_chapter=None,
        )
        RelationGraphAggregator._add_evidence(state, row)
        return state

    @staticmethod
    def _add_evidence(state: RelationState, row: RelationObservation) -> None:
        quote = (row.quote or "").strip()
        if not quote:
            return
        if any(e.get("quote") == quote for e in state.evidence):
            return
        if len(state.evidence) >= MAX_EVIDENCE:
            return
        state.evidence.append(
            {"quote": quote, "source": row.chapter_title or f"第{row.chapter_no}章"}
        )
