"""跨章聚合 —— Stage ④。

把各章的观察项合并成「这个人物是什么样的人」。

## 为什么聚合是**规则**而不是模型

「这个习惯是不是稳定的」= 「它在几个不同章节出现过」。
这是**可判定的事实**，用 SQL ``COUNT(DISTINCT chapter_no)`` 算——
不靠模型自觉，也不靠事后去重收拾。

旧链路靠提示词告诉模型「至少两个不同场景」，
模型是否真读了 N 个场景，代码验证不了；
结果就是「世界观 0 条」这类说不清来源的产出。

## 复现门槛

| kind | 门槛 | 理由 |
|---|---|---|
| 性格 / 语言习惯 / 思考方式 / 行为习惯 | **≥2 章** | 只在一章出现的可能是那一章的特例 |
| 价值观 / 世界观 / 人生观 | ≥1 | 一条「证据先于结论」本身就是一条主张 |
| 长处 / 短处 | ≥2 章 | 只在一章出现更像那章的特例，不是稳定长处或短处 |

未达门槛的条目进 ``weak`` 区，**单独列出，不混进正式结论**——
让人来判断，而不是系统替他决定「这个人物没有这一面」。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.chapter_profile import (
    KIND_TO_CATEGORY,
    ChapterProfile,
    ObservationKind,
)

#: 各类观察项的**复现门槛**（不同章节数下限）。
RECUR_THRESHOLD: dict[str, int] = {
    ObservationKind.TRAIT.value: 2,
    ObservationKind.SPEECH_HABIT.value: 2,
    ObservationKind.THINKING_PATTERN.value: 2,
    ObservationKind.BEHAVIOR_HABIT.value: 2,
    ObservationKind.VALUE.value: 1,
    ObservationKind.WORLDVIEW.value: 1,
    ObservationKind.LIFE_PHILOSOPHY.value: 1,
    ObservationKind.STRENGTH.value: 2,
    ObservationKind.WEAKNESS.value: 2,
}

#: 一条结论最多带几条原文依据。
MAX_EVIDENCE = 3


def _pick_best_detail(details: list[str]) -> str:
    """合并同名条目时，说明取**最长**的那条。

    不做拼接——拼接出来的是流水账，
    这正是旧链路「经验」维度的老毛病。
    """
    real = [d for d in details if d and d.strip()]
    if not real:
        return ""
    return max(real, key=len).strip()


def _merge_group(group: dict[str, Any]) -> dict[str, Any]:
    """把一个聚合组整理成最终条目。"""
    details = group.get("details") or []
    quotes = group.get("quotes") or []
    sources = group.get("sources") or []
    chapters = group.get("chapter_list") or []

    evidence: list[dict[str, str]] = []
    seen: set[str] = set()
    for quote, source in zip(quotes, sources):
        q = (quote or "").strip()
        if not q or q in seen:
            continue
        seen.add(q)
        evidence.append({"quote": q, "source": source or ""})
        if len(evidence) >= MAX_EVIDENCE:
            break

    return {
        "title": (group.get("title") or "").strip(),
        "detail": _pick_best_detail(details),
        "evidence": evidence,
        "chapters": chapters,
        "recur": group.get("chapters", 0),
        "certain_count": group.get("certain_count", 0),
    }


def _merge_two_groups(
    a: dict[str, Any], b: dict[str, Any], canonical: str
) -> dict[str, Any]:
    """两个同义组并成一个（并集语义）。"""
    chapters = sorted(
        set(a.get("chapter_list") or []) | set(b.get("chapter_list") or [])
    )
    return {
        "kind": a["kind"],
        "title": canonical,
        "chapters": len(chapters),
        "chapter_list": chapters,
        "certain_count": (a.get("certain_count") or 0)
        + (b.get("certain_count") or 0),
        "quotes": (a.get("quotes") or []) + (b.get("quotes") or []),
        "sources": (a.get("sources") or []) + (b.get("sources") or []),
        "details": (a.get("details") or []) + (b.get("details") or []),
    }


class ProfileAggregator:
    """Stage ④ 主实现。"""

    def __init__(self, store: Any) -> None:
        self.store = store

    def aggregate(
        self,
        character_id: str,
        material_id: str,
        profiles: list[ChapterProfile] | None = None,
        aliases: dict[str, dict[str, str]] | None = None,
    ) -> dict[str, list[dict[str, Any]]]:
        """跨章聚合。

        返回 ``{事实分类: [条目]}``，另加两个特殊键：

        - ``weak``：复现未达门槛的条目（单独列出）
        - ``_meta``：各类的章数统计

        ``aliases``：标题同义映射（Stage ③.5 的产物），
        按 kind 分层 ``{kind: {原始标题: 规范标题}}``。
        同义组在算复现章数**之前**合并——
        门槛判定仍在本方法里由代码执行，模型只提供同义关系。

        聚合走仓储的**一条 SQL**（``aggregate_by_kind``），
        不在 Python 里分组——几十万条观察项拉进内存再分组既慢又没法用索引。
        """
        groups = self.store.aggregate_by_kind(character_id, material_id)
        merged_away = 0
        if aliases:
            groups, merged_away = self._apply_aliases(groups, aliases)
        out: dict[str, list[dict[str, Any]]] = {}
        weak: list[dict[str, Any]] = []
        meta: dict[str, Any] = {
            "chapters": len(profiles or []),
            "merged_groups": merged_away,
        }

        for group in groups:
            kind = group["kind"]
            need = RECUR_THRESHOLD.get(kind, 1)
            chapters = group.get("chapters", 0)
            if chapters < need:
                weak.append(
                    {
                        "kind": kind,
                        "title": group.get("title", ""),
                        "detail": _pick_best_detail(group.get("details") or []),
                        "chapters": group.get("chapter_list", []),
                        "recur": chapters,
                        "reason": f"只在 {chapters} 章出现，门槛是 {need} 章",
                    }
                )
                continue
            category = KIND_TO_CATEGORY.get(kind, kind)
            out.setdefault(category, []).append(_merge_group(group))

        out["weak"] = weak
        out["_meta"] = meta
        return out

    # ── 同义合并 ──────────────────────────────
    @staticmethod
    def _apply_aliases(
        groups: list[dict[str, Any]], aliases: dict[str, dict[str, str]]
    ) -> tuple[list[dict[str, Any]], int]:
        """把同义组合并后再交给门槛判定。

        合并只做**并集**：章号并、引文并、说明并、确证数相加。
        标题换成规范标题——下游事实的 title 由此稳定，
        重跑时同一条结论落同一行（fact_id 幂等的前提）。

        返回 ``(合并后的组, 被合并掉的组数)``。
        """
        by_key: dict[tuple[str, str], dict[str, Any]] = {}
        merged_away = 0
        for group in groups:
            kind = group["kind"]
            kind_map = aliases.get(kind) or {}
            canonical = kind_map.get(group.get("title", ""), group.get("title", ""))
            key = (kind, canonical)
            existing = by_key.get(key)
            if existing is None:
                merged = dict(group)
                merged["title"] = canonical
                by_key[key] = merged
                continue
            merged_away += 1
            by_key[key] = _merge_two_groups(existing, group, canonical)
        ordered = sorted(
            by_key.values(),
            key=lambda g: (g["kind"], -(g.get("chapters") or 0), g.get("title") or ""),
        )
        return ordered, merged_away

    def observation_counts(
        self, character_id: str, material_id: str | None = None
    ) -> dict[str, int]:
        """各 kind 的观察项条数（覆盖度报告用）。"""
        counts: dict[str, int] = {}
        for obs in self.store.list_observations(
            character_id, material_id=material_id
        ):
            key = obs.kind.value
            counts[key] = counts.get(key, 0) + 1
        return counts


__all__ = [
    "MAX_EVIDENCE",
    "RECUR_THRESHOLD",
    "ProfileAggregator",
]
