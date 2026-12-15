"""IS-15 人物关系图谱 —— 编排层。

把「章级关系观察 → 状态聚合 → 图快照」串起来，并负责
**把对方名字对上人物库**（同名 / 别名的归一）。

与 IS-14（章节优先的人物特性提取）的分工：

- IS-14 负责「这个人是什么样」，把结论落成事实；
- IS-15 负责「他和谁怎么样」，把结论落成关系状态。

两者共用同一批章级档案：关系在章级抽取时一起产出，
本服务只做聚合与查询，**不调模型**。
"""

from __future__ import annotations

from typing import Any, Callable

from digital_person.contracts.relation import (
    RelationGraph,
    RelationState,
    is_plausible_person_name,
)
from digital_person.core.bu.character_scan.presence_index import (
    build_aliases,
    canonical_token,
)
from digital_person.core.bu.relation_graph.relation_graph import (
    RelationGraphAggregator,
    normalize_target,
)


class RelationGraphService:
    """IS-15 主实现。"""

    def __init__(
        self,
        store: Any,
        material_store: Any,
        chapter_profile_store: Any | None = None,
        aggregator: RelationGraphAggregator | None = None,
        character_exists: Callable[[str], bool] | None = None,
    ) -> None:
        self.store = store
        self.material_store = material_store
        self.chapter_profile_store = chapter_profile_store
        self.aggregator = aggregator or RelationGraphAggregator()
        #: 人物是否存在。接口层用它把「查错人」变成 404，而不是静默返回空图。
        self.character_exists = character_exists

    @staticmethod
    def _state_ok(state: RelationState) -> bool:
        """历史数据里可能有「十五号的英国」这类脏节点，读的时候就滤掉。"""
        return is_plausible_person_name(
            state.source_name
        ) and is_plausible_person_name(state.target_name)

    def _ensure_character(self, character_id: str) -> None:
        if self.character_exists is None:
            return
        if not self.character_exists(character_id):
            raise KeyError(f"人物不存在: {character_id}")

    # ── 聚合 ──────────────────────────────────
    def rebuild(
        self, character_id: str, material_id: str | None = None
    ) -> dict[str, Any]:
        """重算关系状态（纯规则，不调模型）。

        用于：改了聚合门槛 / 认领了人物 / 只想刷新图。
        """
        self._ensure_character(character_id)
        material_ids = (
            [material_id]
            if material_id
            else [w["material_id"] for w in self.store.list_works(character_id)]
        )
        report: dict[str, Any] = {"character_id": character_id, "materials": []}
        for mid in material_ids:
            rows = self.store.list_chapter_relations(character_id, mid)
            result = self.aggregator.aggregate(
                rows,
                canonicalize=self._canonicalizer(character_id),
                default_source=self._display_name(character_id),
            )
            self.store.replace_states(character_id, mid, result.states)
            report["materials"].append(
                {
                    "material_id": mid,
                    "edges": len({s.target_name for s in result.states}),
                    "states": len(result.states),
                    "weak": len(result.weak),
                }
            )
        return report

    # ── 查询 ──────────────────────────────────
    def graph(
        self,
        character_id: str,
        material_id: str | None = None,
        at_chapter: int = 0,
    ) -> dict[str, Any]:
        """某一章时点的关系图快照。"""
        self._ensure_character(character_id)
        works = self._works(character_id)
        mid = material_id or (works[0]["material_id"] if works else "")
        title = ""
        chapters_total = 0
        states: list[RelationState] = []
        weak: list[dict[str, Any]] = []
        if mid:
            material = self.material_store.get_material(mid)
            title = material.title if material is not None else ""
            chapters_total = self._chapters_total(character_id, mid)
            # 关系是**按书**存的：谁扫的都一样。取一个扫描主体作为数据来源，
            # 这样没有亲自扫过这本书的人物也能看同一张网络。
            scope = self._scope_for(mid, character_id)
            states = [
                s
                for s in (
                    self.store.snapshot(scope, mid, at_chapter) if scope else []
                )
                if self._state_ok(s)
            ]
            rows = (
                self.store.list_chapter_relations(scope, mid) if scope else []
            )
            weak = self.aggregator.aggregate(
                rows,
                canonicalize=self._canonicalizer(character_id),
                default_source=self._display_name(scope or character_id),
            ).weak

        graph = RelationGraph(
            character_id=character_id,
            material_id=mid,
            material_title=title,
            at_chapter=at_chapter,
            chapters_total=chapters_total,
            works=works,
            nodes=self._nodes(character_id, mid, states),
            edges=self._edges(character_id, mid, title, states),
            weak=weak,
        )
        return graph.model_dump(mode="json")

    def history(
        self, character_id: str, material_id: str, target_name: str
    ) -> dict[str, Any]:
        """一条关系的完整历史（边详情用）。"""
        self._ensure_character(character_id)
        canonical = self._canonicalizer(character_id)
        target = canonical(target_name)
        scope = self._scope_for(material_id, character_id)
        states = [
            s
            for s in (
                self.store.list_states(scope, material_id) if scope else []
            )
            if self._state_ok(s)
            and (s.target_name == target or s.source_name == target)
        ]
        material = self.material_store.get_material(material_id)
        return {
            "character_id": character_id,
            "material_id": material_id,
            "material_title": material.title if material is not None else "",
            "target_name": target,
            "states": [s.model_dump(mode="json") for s in states],
        }

    def works(self, character_id: str) -> list[dict[str, Any]]:
        """有关系的书。"""
        self._ensure_character(character_id)
        return self._works(character_id)

    # ── 内部 ──────────────────────────────────
    def _self_names(self, character_id: str) -> set[str]:
        entry = self.material_store.get_character(character_id)
        if entry is None:
            return {character_id}
        return {entry.name, *(entry.aliases or [])}

    def _scope_for(self, material_id: str, preferred: str) -> str:
        """这本书用谁的扫描结果当数据源（优先本人）。"""
        scopes = self.store.list_scopes(material_id)
        if not scopes:
            return ""
        for row in scopes:
            if row["character_id"] == preferred:
                return preferred
        return scopes[0]["character_id"]

    def _name_in_material(self, material_id: str, names: set[str]) -> bool:
        if not names:
            return False
        return any(
            s.source_name in names or s.target_name in names
            for s in self.store.list_material_states(material_id)
        )

    def _works(self, character_id: str) -> list[dict[str, Any]]:
        """这个人能看哪些书的关系图。

        只要书里有他（作为任意一端），就列出来——不需要他亲自扫过。
        """
        names = self._self_names(character_id)
        out: list[dict[str, Any]] = []
        for mid in self.store.list_material_ids():
            scopes = {r["character_id"] for r in self.store.list_scopes(mid)}
            if character_id not in scopes and not self._name_in_material(
                mid, names
            ):
                continue
            scope = self._scope_for(mid, character_id)
            states = [
                s
                for s in (self.store.list_states(scope, mid) if scope else [])
                if self._state_ok(s)
            ]
            material = self.material_store.get_material(mid)
            out.append(
                {
                    "material_id": mid,
                    "title": material.title if material is not None else mid,
                    "edges": len(
                        {(s.source_name, s.target_name) for s in states}
                    ),
                    "chapters_total": self._chapters_total(character_id, mid),
                }
            )
        out.sort(key=lambda w: w["title"])
        return out

    def _chapters_total(self, character_id: str, material_id: str) -> int:
        """这本书有多少章（时间轴长度）。"""
        if self.chapter_profile_store is not None:
            profiles = self.chapter_profile_store.list_profiles(
                character_id, material_id
            )
            if profiles:
                return max(p.chapter_no for p in profiles)
        states = self.store.list_material_states(material_id)
        return (
            max((s.until_chapter or s.from_chapter) for s in states)
            if states
            else 0
        )

    # ── 供合并 / 提取面板使用 ──────────────────
    def material_states(self, character_id: str) -> list[RelationState]:
        """这个人物能看到的全部关系（每本书选一个扫描主体）。"""
        out: list[RelationState] = []
        for mid in self.store.list_material_ids():
            scope = self._scope_for(mid, character_id)
            if scope:
                out.extend(
                    s
                    for s in self.store.list_states(scope, mid)
                    if self._state_ok(s)
                )
        return out

    def focal_states(self, character_id: str) -> list[RelationState]:
        """只保留「这个人物是关系这一端」的状态（合并人物卡用）。"""
        names = self._self_names(character_id)
        out: list[RelationState] = []
        for state in self.material_states(character_id):
            if not state.source_name:
                # 旧数据：source 为空 = 视角人物
                if state.character_id == character_id:
                    out.append(state)
                continue
            if (
                state.source_character_id == character_id
                or state.source_name in names
            ):
                out.append(state)
        return out

    def _alias_map(self) -> dict[str, str]:
        """别名 → character_id（把「华生医生」认成「华生」）。"""
        out: dict[str, str] = {}
        for entry in self.material_store.list_characters():
            for alias in build_aliases(entry.name, entry.aliases or []):
                out.setdefault(alias, entry.character_id)
        return out

    def _canonicalizer(self, character_id: str):
        """返回一个「对方名字 → 规范分组名」的函数。

        能对上人物库的，用人物库里的名字当分组名——
        这样「华生医生」「华生」不会被画成两条边；
        对不上的保留原文称呼（未解析节点）。
        """
        alias_map = self._alias_map()
        entries = {e.character_id: e.name for e in self.material_store.list_characters()}

        def canonical(name: str) -> str:
            cid = canonical_token(name, alias_map)
            if cid:
                return entries.get(cid) or normalize_target(name)
            return normalize_target(name)

        return canonical

    def _display_name(self, character_id: str) -> str:
        entry = self.material_store.get_character(character_id)
        return entry.name if entry is not None else character_id

    def _node_id(
        self, name: str, material_id: str, character_id: str, display: str
    ) -> tuple[str, str]:
        """名字 → (节点 id, 节点类型)。"""
        if not name or name == display:
            return character_id, "self"
        cid = canonical_token(name, self._alias_map())
        if cid:
            return cid, "self" if cid == character_id else "character"
        return f"name:{material_id}:{name}", "unresolved"

    def _nodes(
        self,
        character_id: str,
        material_id: str,
        states: list[RelationState],
    ) -> list[dict[str, str]]:
        display = self._display_name(character_id)
        nodes: list[dict[str, str]] = [
            {"id": character_id, "name": display, "kind": "self"}
        ]
        seen = {character_id}
        for state in states:
            for name in (state.source_name, state.target_name):
                node_id, kind = self._node_id(
                    name, material_id, character_id, display
                )
                if node_id in seen:
                    continue
                seen.add(node_id)
                nodes.append({"id": node_id, "name": name, "kind": kind})
        return nodes

    def _edges(
        self,
        character_id: str,
        material_id: str,
        material_title: str,
        states: list[RelationState],
    ) -> list[dict[str, Any]]:
        """快照状态 → 图上的边（每一对关系一条，附完整历史）。"""
        display = self._display_name(character_id)
        history_by_pair: dict[tuple[str, str], list[RelationState]] = {}
        for state in self.store.list_states(character_id, material_id):
            history_by_pair.setdefault(
                (state.source_name, state.target_name), []
            ).append(state)

        out: list[dict[str, Any]] = []
        for state in states:
            source_id, _ = self._node_id(
                state.source_name, material_id, character_id, display
            )
            target_id, _ = self._node_id(
                state.target_name, material_id, character_id, display
            )
            history = history_by_pair.get(
                (state.source_name, state.target_name)
            ) or [state]
            out.append(
                {
                    "source": source_id,
                    "source_name": state.source_name,
                    "target": target_id,
                    "target_name": state.target_name,
                    "material_id": material_id,
                    "material_title": material_title,
                    "state": state.model_dump(mode="json"),
                    "history": [s.model_dump(mode="json") for s in history],
                }
            )
        out.sort(key=lambda e: (e["source_name"], e["target_name"]))
        return out
