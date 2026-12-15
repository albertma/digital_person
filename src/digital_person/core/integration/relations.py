"""IS-15 人物关系图谱 —— 编排层。

把「章级关系观察 → 状态聚合 → 图快照」串起来，并负责
**把名字对上人物库 / 对上同一个人**（别名、音译变体、家族称谓）。

与 IS-14（章节优先的人物特性提取）的分工：

- IS-14 负责「这个人是什么样」，把结论落成事实；
- IS-15 负责「他和谁怎么样」，把结论落成关系状态。

两者共用同一批章级档案：关系在章级抽取时一起产出，
本服务只做聚合与查询，**不调模型**。
"""

from __future__ import annotations

import re
from collections import Counter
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

#: 姓氏后面可以跟的称谓——「阿姆斯特朗上校」这种要保留，用来区分一家人。
_TITLE_SUFFIXES: tuple[str, ...] = (
    "上校", "中尉", "上尉", "少校", "将军", "公爵", "伯爵", "公主",
    "王子", "先生", "小姐", "太太", "夫人", "女士", "医生", "博士",
    "教授",
)
_FAMILY_SUFFIXES: tuple[str, ...] = ("一家", "家族", "家")

#: 同一称谓的不同写法归成一个（夫人 = 太太）。
_SUFFIX_ALIASES: dict[str, str] = {"夫人": "太太"}


def _short_display(name: str) -> str:
    """人物库里的双语全名只显示中文部分：'赫尔克里·波洛 Hercule Poirot' → '赫尔克里·波洛'。"""
    text = (name or "").strip()
    if " " in text:
        first = text.split(" ", 1)[0].strip()
        if re.search(r"[\u4e00-\u9fff]", first):
            return first
    return text


def _has_title_or_family(name: str) -> bool:
    return any(
        name.endswith(suffix)
        for suffix in (*_TITLE_SUFFIXES, *_FAMILY_SUFFIXES)
    )


def _titles_in(name: str, text: str) -> Counter[str]:
    hits: Counter[str] = Counter()
    for suffix in (*_TITLE_SUFFIXES, *_FAMILY_SUFFIXES):
        count = text.count(name + suffix)
        if count:
            canonical = _SUFFIX_ALIASES.get(suffix, suffix)
            hits[canonical] += count
    return hits


def _disambiguate_by_context(name: str, primary: str, fallback: str = "") -> str:
    """把光秃秃的姓氏按上下文拆成「姓 + 称谓」。

    「阿姆斯特朗」在一家人里不是一个人。只看 relation 的 summary / label；
    summary 里出现多个称谓（分不清在说谁）就不猜；summary 没提称谓时，
    才退到原文引文里找。
    """
    if not name or _has_title_or_family(name):
        return name
    for text in (primary, fallback):
        if not text:
            continue
        hits = _titles_in(name, text)
        if not hits:
            continue
        if len(hits) == 1:
            return name + next(iter(hits))
        # 同一段里出现多个不同称谓 → 分不清，不再用更弱的文本猜
        break
    return name


#: 常见音译异体字：只用于「判断是不是同一个名字」，不改变显示。
_VARIANT_CHARS = str.maketrans({"娅": "亚", "妮": "尼", "思": "斯"})


def _name_key(name: str) -> str:
    return (name or "").translate(_VARIANT_CHARS)


def _edit_distance_le1(a: str, b: str) -> bool:
    """两个名字是否只差一个字（音译错字：阿姆思特朗家 / 阿姆斯特朗家）。"""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) <= 1
    if len(a) > len(b):
        a, b = b, a
    i = j = 0
    diff = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            diff += 1
            if diff > 1:
                return False
            j += 1
    return True


def _family_typo_map(names: list[str]) -> dict[str, str]:
    """把「阿姆思特朗家」这种家族音译错字归到正确写法「阿姆斯特朗家」。

    以带称谓的家族成员名反推姓氏（阿姆斯特朗上校 → 阿姆斯特朗），
    再找只差一个字的「X家」。
    """
    bases: set[str] = set()
    for name in names:
        for suffix in _TITLE_SUFFIXES:
            if name.endswith(suffix) and len(name) > len(suffix) + 1:
                bases.add(name[: -len(suffix)])
    mapping: dict[str, str] = {}
    for name in names:
        for suffix in _FAMILY_SUFFIXES:
            if not name.endswith(suffix) or len(name) <= len(suffix) + 1:
                continue
            base = name[: -len(suffix)]
            if base in bases:
                continue
            candidates = [
                b
                for b in bases
                if len(b) >= 3 and _edit_distance_le1(base, b)
            ]
            if len(candidates) == 1:
                mapping[name] = candidates[0] + suffix
            break
    return mapping


def _unify_names(
    names: list[str], exclude: set[str] | None = None
) -> dict[str, str]:
    """同一本书里的称呼统一：短名 → 完整名、异体字 / 错字 → 正确写法。

    保守规则：
    - **异体字**：娅/亚、妮/尼、思/斯 视为同一个名字（索妮亚 → 索妮娅）；
    - **包含**：短名只被一个更长的名字包含时才归并
      （「施密特」→「希尔德加德施密特」；「阿姆斯特朗」被多人包含则不动）；
    - **三字名的前缀**：前两字相同、且另一个名字有完整全名时归并
      （「麦克此」≈「麦克昆」→「赫克托麦克昆」）；
    - **太太 / 夫人**：唯一一个同姓全名时归到那个全名
      （「阿姆斯特朗太太」→「索妮娅阿姆斯特朗」）；
    - **音译错字**：长度 ≥5 且只差一个字，归到出现更多的那个。
    """
    exclude = exclude or set()
    unique = sorted({n for n in names if n})
    counts = Counter(n for n in names if n)
    mapping: dict[str, str] = {}

    # 1) 异体字：同 key 的多个写法选一个代表
    by_key: dict[str, list[str]] = {}
    for name in unique:
        by_key.setdefault(_name_key(name), []).append(name)
    for key, variants in by_key.items():
        if len(variants) < 2:
            continue
        variants.sort(
            key=lambda n: (counts[n], len(n), n), reverse=True
        )
        rep = variants[0]
        for other in variants[1:]:
            if other not in exclude:
                mapping[other] = rep

    # 2) 包含：短名只被一个更长名字包含时才归并（按归一后的 key 比较）
    keys = {name: _name_key(name) for name in unique}
    for short in unique:
        if len(short) < 2 or short in exclude or short in mapping:
            continue
        short_key = keys[short]
        containers = [
            long
            for long in unique
            if long != short
            and keys[long] != short_key
            and short_key in keys[long]
            and long not in exclude
            and long not in mapping
        ]
        if len(containers) == 1:
            mapping[short] = containers[0]

    def resolve(name: str) -> str:
        seen: set[str] = set()
        while name in mapping and name not in seen:
            seen.add(name)
            name = mapping[name]
        return name

    # 3) 三字名的前缀：麦克此 ≈ 麦克昆（→ 赫克托麦克昆）
    for short in unique:
        if len(short) != 3 or short in exclude or short in mapping:
            continue
        prefix = keys[short][:2]
        candidates: set[str] = set()
        for other in unique:
            if other == short or len(keys[other]) < 3:
                continue
            if keys[other][:2] != prefix:
                continue
            resolved = resolve(other)
            if resolved != other or other in mapping:
                candidates.add(resolved)
        if len(candidates) == 1:
            mapping[short] = next(iter(candidates))

    # 4) 太太 / 夫人 → 唯一同姓全名
    for name in unique:
        if name in exclude or name in mapping:
            continue
        for suffix in ("太太", "夫人"):
            if not name.endswith(suffix):
                continue
            base = name[: -len(suffix)]
            if len(base) < 2:
                break
            fulls = [
                other
                for other in unique
                if other != name
                and other.endswith(base)
                and len(other) > len(base) + 1
            ]
            if len(fulls) == 1:
                mapping[name] = resolve(fulls[0])
            break

    # 5) 音译错字（阿姆思特朗家 → 阿姆斯特朗家）
    for i, a in enumerate(unique):
        if a in mapping or a in exclude:
            continue
        for b in unique[i + 1 :]:
            if b in mapping or b in exclude:
                continue
            if (
                len(a) >= 5
                and len(b) >= 5
                and a not in b
                and b not in a
                and _edit_distance_le1(a, b)
            ):
                if (counts[a], len(a), a) >= (counts[b], len(b), b):
                    mapping[b] = a
                else:
                    mapping[a] = b
                break

    # 6) 家族音译错字（阿姆思特朗家 → 阿姆斯特朗家）
    for typo, correct in _family_typo_map(unique).items():
        mapping.setdefault(typo, correct)
    return mapping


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
        #: 本进程内已经用章级观察重算过状态的 (扫描主体, 资料)
        self._rebuilt: set[tuple[str, str]] = set()

    def invalidate(self) -> None:
        """清掉「本进程已重建」标记（扫描结果被清空 / 重扫后调用）。"""
        self._rebuilt.clear()

    @staticmethod
    def _state_ok(state: RelationState) -> bool:
        """历史数据里可能有车厢号 / 泛称这类脏节点，读的时候就滤掉。"""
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
            [material_id] if material_id else self._material_ids()
        )
        report: dict[str, Any] = {"character_id": character_id, "materials": []}
        for mid in material_ids:
            rows = self.store.list_chapter_relations(character_id, mid)
            if not rows:
                continue
            result = self.aggregator.aggregate(
                rows,
                canonicalize=self._canonicalizer(character_id),
                default_source=self._display_name(character_id),
            )
            self.store.replace_states(character_id, mid, result.states)
            book = self.rebuild_book(mid)
            self._rebuilt.add(("book", mid))
            report["materials"].append(
                {
                    "material_id": mid,
                    "edges": len(
                        {(s.source_name, s.target_name) for s in result.states}
                    ),
                    "states": len(result.states),
                    "weak": len(result.weak),
                    "book_states": book["states"],
                }
            )
        return report

    def rebuild_book(self, material_id: str) -> dict[str, Any]:
        """重算**一本书**的关系图谱并落库（不调模型）。

        书级图谱不挂在哪个扫描主体下：把所有主体的章级观察合在一起，
        按别名 / 家族称谓归一后写进 ``book_relations``。
        """
        rows = self.store.list_chapter_relations_for_material(material_id)
        if rows:
            prepared = []
            seen: set[tuple[Any, ...]] = set()
            for row in rows:
                display = self._display_name(row.character_id)
                source = row.source_name or display
                key = (
                    row.chapter_no,
                    source,
                    row.target_name,
                    row.change_kind,
                    row.summary,
                    row.basis,
                )
                if key in seen:
                    continue
                seen.add(key)
                if source != row.source_name:
                    row = row.model_copy(update={"source_name": source})
                prepared.append(row)
            result = self.aggregator.aggregate(
                prepared,
                canonicalize=self._canonicalizer(""),
                default_source="",
            )
            states = result.states
        else:
            # 旧库只有人物级状态表：合并后归一
            states = self.store.list_material_states(material_id)

        states = self._canon_states(states, "")
        dedup: dict[tuple[str, str, int], RelationState] = {}
        for state in states:
            state = state.model_copy(
                update={"character_id": "", "state_id": ""}
            )
            dedup[
                (state.source_name, state.target_name, state.from_chapter)
            ] = state
        ordered = sorted(
            dedup.values(),
            key=lambda s: (s.source_name, s.target_name, s.from_chapter),
        )
        self.store.replace_book_states(material_id, ordered)
        return {
            "material_id": material_id,
            "edges": len({(s.source_name, s.target_name) for s in ordered}),
            "states": len(ordered),
        }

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
        all_states: list[RelationState] = []
        weak: list[dict[str, Any]] = []
        if mid:
            material = self.material_store.get_material(mid)
            title = material.title if material is not None else ""
            chapters_total = self._chapters_total(character_id, mid)
            # 关系是**按书**存的：谁扫的都一样。取一个扫描主体作为数据来源，
            # 这样没有亲自扫过这本书的人物也能看同一张网络。
            scope = self._scope_for(mid, character_id)
            self._maybe_rebuild(scope, mid)
            self._maybe_rebuild_book(mid)
            book_states = self.store.list_book_states(mid)
            if book_states:
                states = self._canon_states(
                    self.store.snapshot_book(mid, at_chapter), character_id
                )
                all_states = self._canon_states(book_states, character_id)
            else:
                states = self._canon_states(
                    self.store.snapshot(scope, mid, at_chapter)
                    if scope
                    else [],
                    character_id,
                )
                all_states = self._canon_states(
                    self.store.list_states(scope, mid) if scope else [],
                    character_id,
                )
            # 同一对关系在归一化后可能有多条状态——快照里每对只留最新的一条
            latest: dict[tuple[str, str], RelationState] = {}
            for state in states:
                key = (state.source_name, state.target_name)
                prev = latest.get(key)
                if prev is None or state.from_chapter >= prev.from_chapter:
                    latest[key] = state
            states = list(latest.values())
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
            edges=self._edges(character_id, mid, title, states, all_states),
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
        self._maybe_rebuild(scope, material_id)
        self._maybe_rebuild_book(material_id)
        source_states = self.store.list_book_states(material_id)
        if not source_states and scope:
            source_states = self.store.list_states(scope, material_id)
        states = [
            s
            for s in self._canon_states(source_states, character_id)
            if s.target_name == target or s.source_name == target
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
        return {
            entry.name,
            _short_display(entry.name),
            *(entry.aliases or []),
        }

    def _material_ids(self) -> list[str]:
        """有关系的书：状态表 + 章级观察表都算。"""
        ids = set(self.store.list_material_ids())
        try:
            ids.update(self.store.list_chapter_material_ids())
        except AttributeError:  # pragma: no cover - 旧存储实现
            pass
        return sorted(ids)

    def _scope_for(self, material_id: str, preferred: str) -> str:
        """这本书用谁的扫描结果当数据源（优先本人）。"""
        scopes = self.store.list_scopes(material_id)
        if not scopes:
            try:
                scopes = self.store.list_chapter_scopes(material_id)
            except AttributeError:  # pragma: no cover
                scopes = []
        if not scopes:
            return ""
        for row in scopes:
            if row["character_id"] == preferred:
                return preferred
        return scopes[0]["character_id"]

    def _maybe_rebuild(self, scope: str, material_id: str) -> None:
        """第一次打开某本书时，用章级观察重算一次状态。

        修复了「旧状态是按旧规则算的」问题（比如长名字被过滤、
        别名没归一）；纯规则、不调模型，每个 (主体, 书) 每进程只跑一次。
        """
        if not scope or not material_id:
            return
        key = (scope, material_id)
        if key in self._rebuilt:
            return
        self._rebuilt.add(key)
        try:
            rows = self.store.list_chapter_relations(scope, material_id)
        except Exception:  # pragma: no cover
            rows = []
        if rows:
            self.rebuild(scope, material_id)

    def _name_in_material(self, material_id: str, character_id: str) -> bool:
        names = self._self_names(character_id)
        canon = self._canonicalizer(character_id)
        states = self.store.list_book_states(material_id)
        if not states:
            states = self.store.list_material_states(material_id)
        for state in states:
            if (
                canon(state.source_name or "") in names
                or canon(state.target_name) in names
            ):
                return True
        return False

    def _maybe_rebuild_book(self, material_id: str) -> None:
        """书级图谱为空但已有章级观察 / 旧状态时，补建一次（每本书每进程一次）。"""
        if not material_id:
            return
        key = ("book", material_id)
        if key in self._rebuilt:
            return
        self._rebuilt.add(key)
        if self.store.list_book_states(material_id):
            return
        try:
            has_chapter = bool(
                self.store.list_chapter_relations_for_material(material_id)
            )
        except Exception:  # pragma: no cover
            has_chapter = False
        if has_chapter or self.store.list_material_states(material_id):
            self.rebuild_book(material_id)

    def _works(self, character_id: str) -> list[dict[str, Any]]:
        """这个人能看哪些书的关系图。

        只要书里有他（作为任意一端），就列出来——不需要他亲自扫过。
        """
        out: list[dict[str, Any]] = []
        material_ids = set(self._material_ids())
        try:
            material_ids |= set(self.store.list_book_material_ids())
        except Exception:  # pragma: no cover
            pass
        for mid in sorted(material_ids):
            scopes = {r["character_id"] for r in self.store.list_scopes(mid)}
            try:
                scopes |= {
                    r["character_id"]
                    for r in self.store.list_chapter_scopes(mid)
                }
            except Exception:  # pragma: no cover
                pass
            scope = self._scope_for(mid, character_id)
            self._maybe_rebuild(scope, mid)
            self._maybe_rebuild_book(mid)
            if character_id not in scopes and not self._name_in_material(
                mid, character_id
            ):
                continue
            book = self.store.list_book_states(mid)
            states = self._canon_states(
                book if book else (
                    self.store.list_states(scope, mid) if scope else []
                ),
                character_id,
            )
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
        scope = self._scope_for(material_id, character_id)
        if scope:
            rows = self.store.list_chapter_relations(scope, material_id)
            if rows:
                return max(r.chapter_no for r in rows)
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
        seen: set[tuple[str, str, str, int]] = set()
        for work in self._works(character_id):
            mid = work["material_id"]
            scope = self._scope_for(mid, character_id)
            self._maybe_rebuild_book(mid)
            book = self.store.list_book_states(mid)
            raw = book if book else (
                self.store.list_states(scope, mid) if scope else []
            )
            states = self._canon_states(raw, character_id)
            for state in states:
                key = (
                    mid,
                    state.source_name,
                    state.target_name,
                    state.from_chapter,
                )
                if key in seen:
                    continue
                seen.add(key)
                out.append(state)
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

    def _library_names(self) -> set[str]:
        names: set[str] = set()
        for entry in self.material_store.list_characters():
            names.add(entry.name)
            names.add(_short_display(entry.name))
            names.update(entry.aliases or [])
        return names

    def _canonicalizer(self, character_id: str):
        """返回一个「对方名字 → 规范分组名」的函数。

        - 精确 / 去称号 / 前缀匹配（原有）；
        - **包含匹配**：「赫卡尔波洛」里包含别名「波洛」→ 归到波洛；
          「希尔德加德施密特」包含「施密特」→ 归到施密特；
        - 对不上的保留原文称呼（未解析节点）。
        """
        alias_map = self._alias_map()
        entries = {
            e.character_id: _short_display(e.name)
            for e in self.material_store.list_characters()
        }
        alias_items = sorted(
            alias_map.items(), key=lambda kv: len(kv[0]), reverse=True
        )

        def canonical(name: str) -> str:
            raw = name or ""
            cid = canonical_token(raw, alias_map)
            if cid:
                return entries.get(cid) or normalize_target(raw)
            norm = normalize_target(raw)
            if not norm:
                return ""
            # 别名包含匹配：「赫卡尔波洛」「希尔德加德施密特」
            for alias, acid in alias_items:
                if len(alias) >= 2 and alias in norm:
                    return entries.get(acid) or norm
            return norm

        return canonical

    def _display_name(self, character_id: str) -> str:
        entry = self.material_store.get_character(character_id)
        if entry is None:
            return character_id
        return _short_display(entry.name)

    def _canon_states(
        self, states: list[RelationState], character_id: str
    ) -> list[RelationState]:
        """读出来时统一名字：库别名 → 上下文拆家族 → 局部统一。"""
        if not states:
            return []
        canon = self._canonicalizer(character_id)
        display = self._display_name(character_id)
        library_names = self._library_names()

        raw_states: list[tuple[RelationState, str, str]] = []
        for state in states:
            source = canon(state.source_name or display) or (
                state.source_name or display
            )
            target = canon(state.target_name) or state.target_name
            raw_states.append((state, source, target))

        # 哪些名字是「一家人共用的姓」：
        # 同一个名字在摘要里出现过 **≥2 种称谓/家庭后缀**
        # （阿姆斯特朗上校 / 阿姆斯特朗太太 / 阿姆斯特朗家）。
        # 只有这种才需要按上下文补称谓；「华生」「拉斯特」不会被误改回「华生医生」。
        titles_seen: dict[str, set[str]] = {}
        for state, source_name, target_name in raw_states:
            text = " ".join(
                part
                for part in [state.summary, state.label, state.attitude]
                if part
            )
            for name in {source_name, target_name}:
                if not name or name in library_names:
                    continue
                hits = _titles_in(name, text)
                if hits:
                    titles_seen.setdefault(name, set()).update(hits)
        ambiguous_bases = {
            base for base, hits in titles_seen.items() if len(hits) >= 2
        }

        prepared: list[RelationState] = []
        for state, source, target in raw_states:
            primary = " ".join(
                part
                for part in [state.summary, state.label, state.attitude]
                if part
            )
            fallback = " ".join(
                ev.get("quote", "")
                for ev in (state.evidence or [])
                if isinstance(ev, dict)
            )
            if source not in library_names and source in ambiguous_bases:
                source = _disambiguate_by_context(source, primary, fallback)
            if target not in library_names and target in ambiguous_bases:
                target = _disambiguate_by_context(target, primary, fallback)
            if not is_plausible_person_name(source) or not is_plausible_person_name(
                target
            ):
                continue
            if source == target:
                continue
            if source != state.source_name or target != state.target_name:
                state = state.model_copy(
                    update={"source_name": source, "target_name": target}
                )
            prepared.append(state)

        # 同一本书内：短名 / 音译错字统一到完整写法
        mapping = _unify_names(
            [s.source_name for s in prepared]
            + [s.target_name for s in prepared],
            exclude=ambiguous_bases,
        )

        def resolve(name: str) -> str:
            seen: set[str] = set()
            while name in mapping and name not in seen:
                seen.add(name)
                name = mapping[name]
            return name

        out: list[RelationState] = []
        for state in prepared:
            source, target = resolve(state.source_name), resolve(state.target_name)
            if (
                source == target
                or not is_plausible_person_name(source)
                or not is_plausible_person_name(target)
            ):
                continue
            if source != state.source_name or target != state.target_name:
                state = state.model_copy(
                    update={"source_name": source, "target_name": target}
                )
            out.append(state)
        return out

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
        all_states: list[RelationState],
    ) -> list[dict[str, Any]]:
        """快照状态 → 图上的边（每一对关系一条，附完整历史）。"""
        display = self._display_name(character_id)
        history_by_pair: dict[tuple[str, str], list[RelationState]] = {}
        for state in all_states:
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
