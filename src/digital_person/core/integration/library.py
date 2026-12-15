"""IS-10 人物入库服务 —— 编排「添加人物 → 作品 → RAG 抽取 → 发布」的全程。

web 层只做 HTTP 适配，全部业务编排在这里：

- **列表**：把「已发布的人物卡」与「库里的草稿条目」合成一张统一的精简列表
  （名称 / 角色 / 国家 / 来自作品 / 状态）。
- **添加人物**：建条目 → 录作品 → RAG 抽取 → 发布为人物卡。
- **删除**：级联删除条目、作品、分块与抽取事实；已发布的卡片一并下架。

## 为什么要有「入库」这个中间态

BU-03 的人物卡是**发布即冻结**的运行时真相源，直接手写一张卡进去
等于绕过证据链。所以手工录入的人物先停在库里（draft），
经 RAG 抽取拿到带原文依据的事实后，才编译成人物卡发布——
**入库是草稿区，发布才是真相源**。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.contracts.relation import is_plausible_person_name
from digital_person.contracts.library import (
    FACT_CATEGORY_LABELS,
    LIBRARY_CATEGORIES,
    LIBRARY_CATEGORY_LABELS,
    SAVED_DIMENSION_GROUPS,
    STORY_SYNOPSIS_CATEGORY,
)
from digital_person.core.bu.character_card.character_card_base import CharacterCardServiceBase
from digital_person.core.bu.character_library.character_library_base import (
    CharacterLibraryServiceBase,
)


class CharacterIngestionService:
    """IS-10 人物入库服务。"""

    def __init__(
        self,
        library: CharacterLibraryServiceBase,
        cards: CharacterCardServiceBase,
        scan_store: Any | None = None,
        relation_store: Any | None = None,
        relation_service: Any | None = None,
    ) -> None:
        self.library = library
        self.cards = cards
        #: FS-16 扫描存储（可选）——删人物时一并清掉扫描痕迹。
        self.scan_store = scan_store
        #: FS-18 关系存储（可选）——合并时把稳定关系带进人物卡。
        self.relation_store = relation_store
        #: IS-15 关系服务（可选）——按「书」取关系，任何人都能看/合并。
        self.relation_service = relation_service
        # 最近一次合并预览的缓存：确认写入时直接复用，
        # 不用再调一次大模型
        self._merge_previews: dict[str, dict[str, Any]] = {}

    # ── 列表 ───────────────────────────────────
    def list_characters(self) -> list[dict[str, Any]]:
        """统一的人物列表（精简视图）。

        库里有的条目优先；只有人物卡、还没进库的，
        按卡上的元信息合成一条（这样手工添加前也能看到既有角色）。
        """
        entries = {e.character_id: e for e in self.library.list_characters()}
        rows: list[dict[str, Any]] = []

        for entry in entries.values():
            rows.append(self._row(entry))

        for card in self.cards.list_all():
            if card.meta.character_id in entries:
                continue
            rows.append(
                {
                    "character_id": card.meta.character_id,
                    "name": card.meta.name,
                    "role": card.meta.role,
                    "nation": card.meta.nation,
                    "aliases": list(card.meta.aliases),
                    "source_works": list(card.meta.source_works),
                    "author": card.meta.author,
                    "status": "published",
                    "in_library": False,
                    "work_count": 0,
                    "fact_count": 0,
                }
            )

        rows.sort(key=lambda r: (r["status"] != "published", r["name"]))
        return rows

    def _row(self, entry: Any) -> dict[str, Any]:
        works = self.library.list_works(entry.character_id)
        facts = self.library.list_facts(entry.character_id)
        return {
            "character_id": entry.character_id,
            "name": entry.name,
            "role": entry.role,
            "nation": entry.nation,
            "aliases": list(entry.aliases),
            "source_works": list(entry.source_works),
            "author": entry.author,
            "status": entry.status,
            "in_library": True,
            "work_count": len(works),
            "fact_count": len(facts),
        }

    def resolve_character(self, identifier: str) -> str:
        """把「人物 id / 姓名 / 别名」解析成 character_id。

        CLI 与前端都习惯用人名指代人物，而库里存的是 id。
        这里做一次宽松解析，避免用户必须去翻 id。
        """
        if not identifier:
            raise KeyError("人物不存在: ")
        entry = self.library.get_character(identifier)
        if entry is not None:
            return entry.character_id
        for e in self.library.list_characters():
            if identifier == e.name or identifier in (e.aliases or []):
                return e.character_id
        for card in self.cards.list_all():
            if identifier == card.meta.name or identifier in (card.meta.aliases or []):
                return card.meta.character_id
        raise KeyError(f"人物不存在: {identifier}")

    # ── 添加人物 ───────────────────────────────
    def create_character(
        self,
        name: str,
        role: str | None = None,
        nation: str | None = None,
        aliases: list[str] | None = None,
        author: str | None = None,
        notes: str | None = None,
        character_id: str | None = None,
    ) -> dict[str, Any]:
        entry = self.library.create_character(
            name=name,
            role=role,
            nation=nation,
            aliases=aliases,
            author=author,
            notes=notes,
            character_id=character_id,
        )
        return self.detail(entry.character_id)

    # ── 作品 ───────────────────────────────────
    def add_work(
        self,
        character_id: str,
        title: str,
        content: str,
        author: str | None = None,
        nation: str | None = None,
        year: str | None = None,
    ) -> dict[str, Any]:
        self._ensure_entry(character_id)
        work = self.library.add_work(
            character_id=character_id,
            title=title,
            content=content,
            author=author,
            nation=nation,
            year=year,
        )
        return work.model_dump(mode="json")

    def delete_work(self, work_id: str) -> bool:
        return self.library.delete_work(work_id)

    # ── RAG 抽取 ───────────────────────────────
    async def extract(
        self,
        character_id: str,
        categories: list[str] | None = None,
        top_k: int = 6,
    ) -> dict[str, Any]:
        """RAG 抽取：性格 / 案例 / 知识 / 经验（搜该人物已关联的资料）。"""
        facts = await self.library.extract(
            character_id, categories=categories, top_k=top_k
        )
        return {
            "character_id": character_id,
            "extracted": len(facts),
            "facts": [self._fact_row(f) for f in facts],
        }

    async def extract_from_library(
        self,
        character_id: str,
        categories: list[str] | None = None,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        replace: bool = False,
    ) -> dict[str, Any]:
        """从整个资料库抽取：人物八维度 + 故事梗概。

        ``material_ids`` 指定了就在这些资料里检索；
        不指定就是**整个资料库**。

        ``replace=True`` 表示「重新提取」——先把资料库通道的旧抽取结果清掉，
        再抽一遍。不带这个参数的话是**追加**，反复点会越积越多。
        """
        self._ensure_entry(character_id)
        facts = await self.library.extract_from_library(
            character_id,
            categories=categories,
            top_k=top_k,
            material_ids=material_ids,
            replace=replace,
        )
        # 分维度报告：抽到几条、为什么是 0 条。
        #
        # 「0 条」有三种完全不同的含义，混着说用户没法判断下一步：
        #   没召回到片段 → 换资料或换人物描述
        #   证据不达标   → 这本书里可能真没有，或归属对不上
        #   模型给空列表 → 同上
        report = {
            key: {
                "label": LIBRARY_CATEGORY_LABELS.get(key, key),
                "kept": info.get("kept", 0),
                "reason": info.get("reason", ""),
            }
            for key, info in (getattr(self.library, "last_report", {}) or {}).items()
        }
        return {
            "character_id": character_id,
            "extracted": len(facts),
            "source_kind": "library",
            "dimension_report": report,
            "facts": [self._fact_row(f) for f in facts],
            "synopses": [
                self._fact_row(f) for f in facts if f.category == STORY_SYNOPSIS_CATEGORY
            ],
        }

    # ── 合并进已发布的人物卡 ─────────────────────
    async def merge_preview(
        self, character_id: str, material_id: str | None = None
    ) -> dict[str, Any]:
        """合并预览：现有内容 vs 合并 + 重新归纳后的内容。**不落库。**

        合并本身是两步模型调用（合并条目 → 重新总结提取），
        预览结果缓存下来，确认写入时直接复用，不再调模型。
        ``relation_graph`` 附带所选书的**整本书关系图谱**（已持久化在
        ``book_relations``），让最后一步也能看到书里的其他人物。
        """
        card = self.cards.get(character_id)
        if card is None:
            raise ValueError("这位人物还没有发布人物卡，无法合并")
        self._ensure_entry(character_id)
        facts = self.library.list_facts(character_id)
        relations = self._relation_items(character_id)
        merged, diffs = await self.library.merge_card(
            card, facts, relations=relations
        )
        works: list[dict[str, Any]] = []
        relation_graph: dict[str, Any] | None = None
        if self.relation_service is not None:
            works = self.relation_service.works(character_id)
            mid = material_id or (
                works[0]["material_id"] if works else ""
            )
            if mid:
                relation_graph = self.relation_service.graph(
                    character_id, mid, 0
                )
        preview = {
            "character_id": character_id,
            "name": card.meta.name,
            "version_before": card.meta.version,
            "version_after": f"{card.meta.version}+1",
            "pending_facts": len(facts),
            "dimensions": [d.model_dump(mode="json") for d in diffs],
            "card": merged.model_dump(mode="json"),
            "relation_works": works,
            "relation_graph": relation_graph,
        }
        # 记下这次预览——用户点「确认写入」时直接复用，
        # 不用再调一次大模型（一次要几十秒，还可能算出不一样的结果）
        self._merge_previews[character_id] = preview
        return preview

    async def merge_apply(
        self, character_id: str, preview: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """确认合并：把合并结果写回人物卡库。

        ``preview`` 可以传入先前算好的预览；
        没传的话会先看看有没有可复用的预览缓存。
        """
        if preview is None:
            cached = self._merge_previews.get(character_id)
            card = self.cards.get(character_id)
            # 人物卡在预览之后被改过——缓存作废，重新算
            if (
                cached is not None
                and card is not None
                and cached.get("version_before") == card.meta.version
            ):
                preview = cached
            else:
                preview = await self.merge_preview(character_id)
        merged = CharacterCard.model_validate(preview["card"])
        self.cards.update(merged)
        entry = self.library.get_character(character_id)
        if entry is not None:
            entry.status = "published"
            self.library.update_character(entry)
        preview["applied"] = True
        preview["card"] = merged.model_dump(mode="json")
        return preview

    def _relation_items(self, character_id: str) -> list[dict[str, Any]]:
        """稳定关系 → 合并用的结构化条目。

        只带 ``active``（未结束）的关系：人物卡是「这个人是什么样」，
        不是「他和每个人打过几次交道」；完整历史留在图谱里。
        一次性的弱关系（复现不足）也不带——它们连主图都不上。
        """
        if self.relation_store is None:
            return []
        titles = {
            m.material_id: m.title for m in self.library.list_materials()
        }
        entry = self.library.get_character(character_id)
        self_names = set()
        if entry is not None:
            self_names = {entry.name, *(entry.aliases or [])}
        if self.relation_service is not None:
            states = self.relation_service.focal_states(character_id)
        else:
            states = [
                s
                for s in self.relation_store.list_states(character_id)
                if is_plausible_person_name(s.source_name or "")
                and is_plausible_person_name(s.target_name)
            ]

        by_target: dict[str, list] = {}
        for state in states:
            # 图谱里有别人之间的关系；人物卡只合并**本人这一端**的。
            if (
                state.source_name
                and state.source_character_id != character_id
                and state.source_name not in self_names
            ):
                continue
            by_target.setdefault(state.target_name, []).append(state)

        out: list[dict[str, Any]] = []
        for target, states in by_target.items():
            states.sort(key=lambda s: s.from_chapter)
            open_states = [s for s in states if s.is_open]
            if not open_states:
                continue
            current = open_states[-1]
            first = states[0]
            out.append(
                {
                    "target": target,
                    # 人物卡描述的是**现在**这段关系；
                    # 「从哪一章起」问的是**建立**那一章，两者不是同一个。
                    "relation": (
                        current.summary
                        or current.label
                        or current.relation_type.value
                    ),
                    "chapter": first.from_chapter,
                    "material_id": first.material_id,
                    "material_title": titles.get(first.material_id, ""),
                    "polarity": current.polarity,
                    "evidence": first.evidence or current.evidence,
                    "history": [
                        {
                            "chapter_no": s.from_chapter,
                            "change_kind": s.change_kind,
                            "summary": s.summary,
                            "quote": (s.evidence[0]["quote"] if s.evidence else ""),
                        }
                        for s in states
                    ],
                }
            )
        return out

    def _relation_view(self, character_id: str) -> list[dict[str, Any]]:
        """关系状态 → 页面用的扁平清单（按书 + 对方分组）。

        与合并用的 :meth:`_relation_items` 的区别：
        这里**保留已结束的关系**，因为页面上要能看到「后来怎么变的」；
        合并只带未结束的关系，因为人物卡描述的是「现在」。
        """
        if self.relation_store is None:
            return []
        titles = {
            m.material_id: m.title for m in self.library.list_materials()
        }
        if self.relation_service is not None:
            states = self.relation_service.material_states(character_id)
        else:
            states = [
                s
                for s in self.relation_store.list_states(character_id)
                if is_plausible_person_name(s.source_name or "")
                and is_plausible_person_name(s.target_name)
            ]

        grouped: dict[tuple[str, str, str], list] = {}
        for state in states:
            grouped.setdefault(
                (state.material_id, state.source_name, state.target_name), []
            ).append(state)

        out: list[dict[str, Any]] = []
        for (material_id, source_name, target), states in grouped.items():
            states.sort(key=lambda s: s.from_chapter)
            current = states[-1]
            out.append(
                {
                    "source": source_name,
                    "target": target,
                    "material_id": material_id,
                    "material_title": titles.get(material_id, ""),
                    "relation_type": current.relation_type.value
                    if hasattr(current.relation_type, "value")
                    else str(current.relation_type),
                    "label": current.label,
                    "polarity": current.polarity,
                    "change_kind": current.change_kind,
                    "summary": current.summary,
                    "from_chapter": states[0].from_chapter,
                    "until_chapter": current.until_chapter,
                    "status": "active" if current.is_open else "ended",
                    "evidence": current.evidence,
                    "history": [
                        {
                            "chapter_no": s.from_chapter,
                            "change_kind": s.change_kind,
                            "summary": s.summary,
                        }
                        for s in states
                    ],
                }
            )
        out.sort(
            key=lambda r: (
                r["material_title"],
                r["from_chapter"],
                r["source"],
                r["target"],
            )
        )
        return out

    # ── 确认保存抽取结果到人物卡 ───────────────
    def save_extracted(
        self, character_id: str, items: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """把用户逐条确认过的抽取结果写进人物卡。**落库。**

        与 ``merge_apply`` 的区别：

        - ``merge_apply``：内容由大模型合并得出，要几十秒；
        - 这里：内容就是用户在页面上改过、点过「确认」的那些，
          **直接写回，不调模型**——所见即所得。

        写入规则见 :meth:`CharacterLibraryService.apply_extracted_to_card`。
        """
        entry = self.library.get_character(character_id)
        card = self.cards.get(character_id)
        name = ""
        if entry is not None:
            name = entry.name
        elif card is not None:
            name = card.meta.name
        else:
            raise KeyError(f"人物不存在: {character_id}")

        version_before = card.meta.version if card is not None else ""
        updated = self.library.apply_extracted_to_card(card, items, name)

        if card is None:
            # 没有卡 → 这就是第一张卡，直接存
            if not updated.meta.character_id:
                updated.meta.character_id = character_id
            self.cards.save(updated)
        else:
            self.cards.update(updated)

        # 保存成功 → 这个人物已经是「已发布」
        if entry is not None:
            entry.status = "published"
            entry.card_id = updated.meta.character_id
            self.library.update_character(entry)

        return {
            "character_id": character_id,
            "name": updated.meta.name,
            "saved": len(items),
            "version_before": version_before,
            "version_after": updated.meta.version,
            "card": updated.model_dump(mode="json"),
            "saved_dimensions": self._saved_dimensions(updated),
        }

    # ── 发布 ───────────────────────────────────
    def publish(self, character_id: str) -> dict[str, Any]:
        """把抽取结果编译成人物卡并发布。"""
        card = self.library.build_card(character_id)
        if card is None:
            raise ValueError("还没有抽取结果，无法发布")
        self.cards.save(card)
        entry = self.library.get_character(character_id)
        if entry is not None:
            entry.status = "published"
            entry.card_id = card.meta.character_id
            self.library.update_character(entry)
        return card.model_dump(mode="json")

    # ── 删除 ───────────────────────────────────
    def delete_character(self, character_id: str, keep_card: bool = False) -> bool:
        """删除人物：条目 + 作品 + 分块 + 事实 + 已发布的人物卡。

        `keep_card=True` 时**保留已发布的人物卡**——只清草稿区的条目、
        作品、事实和资料关联。

        扫描痕迹（场景索引 + 事件账本）也跟着走——
        不删就留下一堆没人认领的孤儿行。

        注意：删人物会**级联删掉不再被别人引用的资料**，
        那些资料的扫描痕迹也要一起清——
        所以这里先记下这个人的资料列表，删完再逐个清。
        """
        material_ids = [
            m.material_id
            for m in self.library.list_materials(character_id=character_id)
        ]
        deleted = self.library.delete_character(character_id)
        if self.scan_store is not None:
            self.scan_store.delete_character(character_id)
            for material_id in material_ids:
                self.scan_store.delete_material(material_id)
        if not keep_card:
            self.cards.delete(character_id)
        return deleted

    # ── 详情页数据 ─────────────────────────────
    def detail(self, character_id: str) -> dict[str, Any]:
        """「添加人物」详情页所需的全部数据。"""
        entry = self.library.get_character(character_id)
        if entry is None:
            # 只有人物卡、还没进库的角色，也能打开详情页（此时只读）
            card = self.cards.get(character_id)
            if card is None:
                raise KeyError(f"人物不存在: {character_id}")
            entry = self._entry_from_card(card)

        works = self.library.list_works(character_id)
        facts = self.library.list_facts(character_id)
        # 两条通道分开分组：同一个类别在两边叫法不同（「案例」vs「经验」），
        # 混在一组里标签会对不上。
        by_category: dict[str, list[dict[str, Any]]] = {}
        by_library_category: dict[str, list[dict[str, Any]]] = {}
        by_scan_category: dict[str, list[dict[str, Any]]] = {}
        by_source: dict[str, int] = {}
        synopses: list[dict[str, Any]] = []
        for f in facts:
            row = self._fact_row(f)
            if f.source_kind == "library":
                by_library_category.setdefault(f.category, []).append(row)
            elif f.source_kind == "scan":
                # 深度扫描是第三条通道——它有自己的归因逻辑，
                # 不能混进「作品通道」里。
                by_scan_category.setdefault(f.category, []).append(row)
            else:
                by_category.setdefault(f.category, []).append(row)
            by_source[f.source_kind] = by_source.get(f.source_kind, 0) + 1
            if f.category == STORY_SYNOPSIS_CATEGORY:
                synopses.append(row)

        card = self.cards.get(character_id)
        total_chunks = sum(w.chunk_count for w in works)

        return {
            "entry": {
                "character_id": entry.character_id,
                "name": entry.name,
                "role": entry.role,
                "nation": entry.nation,
                "aliases": list(entry.aliases),
                "source_works": list(entry.source_works),
                "author": entry.author,
                "notes": entry.notes,
                "status": entry.status,
                "created_at": entry.created_at,
                "updated_at": entry.updated_at,
            },
            "works": [
                {
                    "work_id": w.work_id,
                    "title": w.title,
                    "author": w.author,
                    "nation": w.nation,
                    "year": w.year,
                    "chunk_count": w.chunk_count,
                    "content_length": len(w.content),
                    "content_preview": w.content[:200],
                    "created_at": w.created_at,
                }
                for w in works
            ],
            "facts": [self._fact_row(f) for f in facts],
            "facts_by_category": by_category,
            "facts_by_scan_category": by_scan_category,
            # 深度扫描扫的是「关联资料」，前端要靠它判断能不能开扫。
            "material_ids": [
                m.material_id
                for m in self.library.list_materials(character_id=character_id)
            ],
            "facts_by_library_category": by_library_category,
            "facts_by_source": by_source,
            "story_synopses": synopses,
            "category_labels": FACT_CATEGORY_LABELS,
            "library_category_labels": LIBRARY_CATEGORY_LABELS,
            "library_categories": list(LIBRARY_CATEGORIES),
            "chunk_total": total_chunks,
            "card": card.model_dump(mode="json") if card else None,
            "saved_dimensions": self._saved_dimensions(card),
            # 逐章解析出来的关系（按书分组），供「从书籍中提取」面板展示。
            "relation_items": self._relation_view(character_id),
        }

    # ── 内部 ───────────────────────────────────
    def _ensure_entry(self, character_id: str) -> None:
        """给「只有人物卡」的角色补一条库条目，便于挂作品。"""
        if self.library.get_character(character_id) is not None:
            return
        card = self.cards.get(character_id)
        if card is None:
            raise KeyError(f"人物不存在: {character_id}")
        self.library.create_character(
            name=card.meta.name,
            role=card.meta.role,
            nation=card.meta.nation,
            aliases=list(card.meta.aliases),
            author=card.meta.author,
            character_id=card.meta.character_id,
        )

    # ── 已保存的人物要素（六个大类） ───────────
    @staticmethod
    def _saved_dimensions(card: CharacterCard | None) -> list[dict[str, Any]]:
        """人物卡上**已经保存**的要素，按六个大类摊平。

        与页面上那个「提取结果（草稿）」是两回事：
        这里只反映**已落库**的内容，抽取出来的草稿不在其中。
        """
        if card is None:
            return []
        out: list[dict[str, Any]] = []

        def add(key: str, items: list[dict[str, Any]]) -> None:
            label = dict(SAVED_DIMENSION_GROUPS).get(key, key)
            out.append({"key": key, "label": label, "items": items})

        def paragraphs(*pairs: tuple[str, str]) -> list[dict[str, Any]]:
            """三观那三项是段落——只列有内容的，空段落不占位。"""
            return [
                {"name": name, "detail": text, "evidence": []}
                for name, text in pairs
                if (text or "").strip()
            ]

        add(
            "trait",
            [
                {
                    "name": t.name,
                    "detail": t.note or "",
                    "intensity": t.intensity,
                    "evidence": [e.model_dump(mode="json") for e in t.evidence],
                }
                for t in card.core_traits.traits
            ],
        )
        # 三观：三个段落，只列有内容的
        add(
            "behavior_habit",
            [
                {"name": h, "detail": "", "evidence": []}
                for h in card.behavior_style.micro_actions
            ],
        )
        add(
            "thinking_habit",
            [
                {"name": h, "detail": "", "evidence": []}
                for h in card.intellect.thinking_habits
            ],
        )
        add(
            "speech_habit",
            [
                {"name": h, "detail": "", "evidence": []}
                for h in card.expression_style.habits
            ],
        )
        add(
            "strength",
            [
                {"name": g, "detail": "", "evidence": []}
                for g in card.intellect.cognitive_strengths
            ],
        )
        add(
            "weakness",
            [
                {"name": g, "detail": "", "evidence": []}
                for g in card.intellect.cognitive_biases
            ],
        )
        add(
            "worldview",
            paragraphs(
                ("世界观", card.worldview.worldview),
                ("价值观", card.worldview.values),
                ("人生观", card.worldview.life_philosophy),
            ),
        )
        add(
            "case",
            [
                {
                    "name": c.title,
                    "detail": c.detail or "",
                    "evidence": [e.model_dump(mode="json") for e in c.evidence],
                }
                for c in card.experience.known_cases
            ],
        )
        add(
            "experience",
            [
                {
                    "name": e.event,
                    "detail": e.detail or "",
                    "time": e.time,
                    "evidence": [ev.model_dump(mode="json") for ev in e.evidence],
                }
                for e in card.experience.timeline
            ],
        )
        return out

    def _entry_from_card(self, card: Any) -> Any:
        from digital_person.contracts.library import CharacterEntry

        return CharacterEntry(
            character_id=card.meta.character_id,
            name=card.meta.name,
            role=card.meta.role,
            nation=card.meta.nation,
            aliases=list(card.meta.aliases),
            source_works=list(card.meta.source_works),
            author=card.meta.author,
            status="published",
            card_id=card.meta.character_id,
        )

    @staticmethod
    def _fact_row(fact: Any) -> dict[str, Any]:
        # 两条通道对同一个类别的叫法不同：
        # 「案例」在作品通道叫案例，在资料库通道叫经验。
        labels = (
            LIBRARY_CATEGORY_LABELS
            if fact.source_kind == "library"
            else FACT_CATEGORY_LABELS
        )
        return {
            "fact_id": fact.fact_id,
            "category": fact.category,
            "category_label": labels.get(fact.category, fact.category),
            "title": fact.title,
            "detail": fact.detail,
            "evidence": list(fact.evidence),
            "work_id": fact.work_id,
            "material_id": fact.material_id,
            "source_kind": fact.source_kind,
        }
