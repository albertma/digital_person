"""BU-13 人物库 —— 默认实现（SQLite + RAG 抽取）。

## RAG 链路

```
作品正文
   │  ① 切块（按段落聚合，保留重叠）
   ▼
分块表 chunks（SQLite，含向量）
   │  ② 按类别查询召回（混合相似度）
   ▼
相关片段 top-k
   │  ③ 拼进 prompt，要求逐条给出原文引用
   ▼
模型输出（性格 / 案例 / 知识 / 经验）
   │  ④ 证据校验：引用必须能在召回片段里逐字找到
   ▼
抽取事实 facts（SQLite）
```

第 ④ 步是本项目的铁律——**没有原文依据的结论不予采纳**。
校验不通过的条目直接丢弃，而不是降级成"推断"混进结果里。

## 两条抽取通道

| 通道 | 检索范围 | 维度 | 来源标记 |
|---|---|---|---|
| `extract` | 该人物**已关联**的资料 | 性格 / 案例 / 知识 / 经历 | `work` |
| `extract_from_library` | **整个资料库** | 性格 / 价值观 / 世界观 / 人生观 / 思考习惯 / 表达习惯 / 经验 / 经历 | `library` |

## 编译成人设卡

抽取结果按类别映射到 `CharacterCard` 的区块：

| 类别 | 落到卡片的哪里 |
|---|---|
| 性格 trait | `core_traits.traits` |
| 案例 case | `experience.known_cases` |
| 知识 knowledge | `knowledge.domains` |
| 经历 experience | `experience.timeline` |
| 表达习惯 speech_habit | `expression_style.habits` / `expression_style.tone` |
| 思考习惯 thinking_habit | `intellect.thinking_habits` / `intellect.reasoning_style` |
| 价值观 values | `worldview.values` |
| 世界观 worldview | `worldview.worldview` |
| 人生观 life_philosophy | `worldview.life_philosophy` |
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from digital_person.contracts.character import (
    CaseStudy,
    CharacterCard,
    CharacterMeta,
    Contradiction,
    CoreTraits,
    Domain,
    Evidence,
    Experience,
    ExpressionStyle,
    Intellect,
    Knowledge,
    RelationChange,
    Relationship,
    StorySynopsis,
    Throughline,
    TimelineEvent,
    Trait,
    BehaviorStyle,
    Worldview,
)
# 说话人归属是**纯文本判定**，与扫描链路共用同一套实现。
# 资料库通道以前完全没有这一关，于是别人的台词被算到了主角头上。
from digital_person.core.bu.character_scan.presence_index import (
    attribute_quote,
    build_aliases,
)

from digital_person.contracts.library import (
    DIMENSION_SPECS,
    CATEGORY_TO_GROUP,
    LIBRARY_CATEGORIES,
    LIBRARY_CATEGORY_LABELS,
    STORY_SYNOPSIS_CATEGORY,
    CharacterEntry,
    ChunkHit,
    DimensionDiff,
    ExtractedFact,
    Material,
    Work,
)
from digital_person.core.bu.character_library.character_library_base import (
    DEFAULT_CATEGORIES,
    CharacterLibraryServiceBase,
)
from digital_person.core.fs.rag_store.rag_store_base import RagStoreBase
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)

# 抽取时按类别构造检索查询——不同类别关注不同的叙述面。
CATEGORY_QUERIES: dict[str, str] = {
    "trait": "性格 特点 气质 脾气 习惯 弱点 优点",
    "case": "案例 案件 经历 破案 事件 事故 著名事件 经验 处置",
    "knowledge": "知识 擅长 学识 专业 技艺 见识 能力",
    "experience": "经验 生涯 履历 早年 中年 晚年 转折 处境",
    "speech_habit": "说话 台词 口头禅 语气 措辞 腔调 沉默 插话 称呼",
    "thinking_habit": "思考 判断 推理 推测 怀疑 分析 结论 思路 心证",
    "values": "价值 重视 崇尚 信念 取舍 原则 底线 重义 轻利 恪守",
    "worldview": "世界观 见解 认识 道理 天道 人道 看透 世间 阴阳",
    "life_philosophy": "人生观 人生 命运 生死 活法 处世 无为 长安 求道",
    "story_synopsis": "梗概 剧情 故事 情节 章节 主要人物 事件 起因 结果",
}

CATEGORY_TITLES: dict[str, str] = {
    "trait": "性格",
    "case": "案例",
    "knowledge": "知识",
    "experience": "经历",
    "speech_habit": "表达习惯",
    "thinking_habit": "思考习惯",
    "values": "价值观",
    "worldview": "世界观",
    "life_philosophy": "人生观",
    "story_synopsis": "故事梗概",
}

# 「从资料库提取」通道的**补充**提示。
#
# 第一行（维度是什么、抽出来干什么用）来自权威规格
# :data:`DIMENSION_SPECS`——那里是唯一定义源，
# 界面上显示的、扫描用的、这里用的，全部一致。
# 下面这些是各维度的**展开说明**，补充定义里放不下的细节。
#
# 书里写的人不一定就是主角，片段也不一定在直接描写他。
CATEGORY_DETAIL_NOTES: dict[str, str] = {
    "trait": "性情、气质、脾气、癖好、待人态度。",
    "values": (
        "他看重什么、相信什么、秉持什么原则、"
        "底线在哪里、在什么取舍上犹豫。"
    ),
    "worldview": (
        "他怎么看这个世界、怎么看天地人伦道理、"
        "对万事万物的认识。"
    ),
    "life_philosophy": (
        "他怎么看待生死、命运、活着这件事，"
        "打算怎么过一生，信奉什么活法。"
    ),
    "thinking_habit": (
        "他怎么思考问题、怎么下判断、"
        "推理或怀疑的方式、关注什么、忽略什么。"
    ),
    "speech_habit": (
        "说话的语气、措辞、句式、口头禅、"
        "称呼别人的方式、说话多少。"
    ),
    "case": (
        "他处理过的具体事务、办成或办砸的事、"
        "能拿出来说的本事与教训。"
    ),
    "experience": (
        "他经历过的事：事件、遭遇、处境变化、重要转折、"
        "他处在什么境况里。"
    ),
}


#: 这些维度描述的是**他本人怎么说话、怎么想、信什么**，
#: 证据天然必须是**他本人的话**。
#:
#: 拿别人的台词当证据，结论必然错——
#: 实测：《东方快车谋杀案》里「怎么样？」鲍克先生问道，
#: 「你相信这个美国人的话吗？」被当成了波洛的人生观。
#:
#: 现在台词证据对**所有**维度都要求能确认归属（见
#: :func:`_evidence_attribution_ok`），所以这个集合不再参与硬判定；
#: 它保留下来是因为它还是一份有用的**说明性**清单：
#: 别人问「为什么这么严」时，答案就是这几个维度。
OWN_WORDS_DIMENSIONS: frozenset[str] = frozenset(
    {
        "speech_habit",
        "thinking_habit",
        "values",
        "worldview",
        "life_philosophy",
    }
)

#: 说话人核对规则——**每一类抽取都要带上**。
#:
#: 这不是「建议」，是硬要求：代码会按同样的规则把不合规的证据删掉。
#: 提示词与校验用同一套标准，模型才可能一次写对。
_ATTRIBUTION_RULES = """\
【说话人核对 —— 这一条最容易出错，务必照做】
1. 如果 evidence 引的是一句**台词**（对话）：
   它必须是「{name}」**本人**说的。
   书里其他人的台词，哪怕就在同一段里，也**绝对不能**拿来当他的证据。
2. 如果 evidence 引的是**叙述文字**：它必须写的就是「{name}」本人。
3. 判断不了这句话是谁说的，就不要用它——
   宁可少一条，也不要把别人的话安到「{name}」头上。
4. 引文只抄原句，**不要**把「某某说」的旁白一起抄进来。

"""


#: 叙述文字里目标人物名字的搜索半径（字符）。
#:
#: 人物描写通常「名字 + 一串动作」，名字未必在被截短的那一句里；
#: 给一个窗口，比要求引文里必须出现名字现实得多。
_MENTION_WINDOW = 120


def _build_library_notes() -> dict[str, str]:
    """维度说明 = 权威定义 + 展开细节 + 用途。

    三段合起来回答三个问题：
    **抽什么**（定义）、**注意什么**（细节）、**抽出来干嘛**（用途）。
    """
    out: dict[str, str] = {}
    for cat in CATEGORY_QUERIES:
        spec = DIMENSION_SPECS.get(cat) or {}
        label = spec.get("label") or CATEGORY_TITLES.get(cat, cat)
        definition = spec.get("definition") or ""
        detail = CATEGORY_DETAIL_NOTES.get(cat, "")
        purpose = spec.get("purpose") or ""
        lines = [f"这个人物的**{label}**：{definition}"]
        if detail:
            lines.append(detail)
        if purpose:
            lines.append(f"※ 用途：{purpose}")
        out[cat] = "\n".join(lines)
    return out


#: 实际给模型看的维度说明。
CATEGORY_LIBRARY_NOTES: dict[str, str] = _build_library_notes()


class _ExtractedItem(BaseModel):
    """模型输出的单条抽取结果。"""

    category: Literal[
        "trait",
        "case",
        "knowledge",
        "experience",
        "speech_habit",
        "thinking_habit",
        "values",
        "worldview",
        "life_philosophy",
        "story_synopsis",
    ] = Field(..., description="抽取类别，固定为提示里指定的那个类别")
    title: str = Field(..., description="条目标题，如「观察入微」")
    detail: str = Field(default="", description="展开说明")
    # evidence 是**必填**字段：模型偶尔会漏掉它，
    # 而没有原文依据的结论一律不采纳——那就等于白跑一趟。
    # 标成必填后，schema 里它进 required 列表，
    # 结构化输出层的「修复重试」会把缺失的字段再要回来。
    evidence: list[Evidence] = Field(..., description="原文依据（必填，quote 须逐字）")


class _ExtractionResult(BaseModel):
    """一次抽取的完整输出。"""

    items: list[_ExtractedItem] = Field(default_factory=list)


class _StorySynopsis(BaseModel):
    """一份资料的「故事梗概」。

    梗概是**关于文档**的，不是关于人物的——
    回答的是「这个人出现在一个什么样的故事里」。
    """

    synopsis: str = Field(..., description="剧情概要：起因、经过、结局")
    key_points: list[str] = Field(
        default_factory=list, description="主要人物与关键事件，每条一句"
    )
    evidence: list[Evidence] = Field(
        ..., description="原文依据（必填，quote 须逐字出现在片段里）"
    )


class _MergedEntry(BaseModel):
    """合并后的一条内容。"""

    name: str = Field(..., description="条目标题；沿用现有条目名或抽取结果标题")
    detail: str = Field(default="", description="展开说明")
    time: str = Field(default="", description="时间（仅「经历」用）")
    intensity: float | None = Field(
        default=None, description="强度 0~1（仅「性格」用）"
    )
    sources: list[str] = Field(
        default_factory=list,
        description="这条结论归纳自哪些原标题（回填原文依据用）",
    )


class _MergedCard(BaseModel):
    """大模型返回的合并结果。"""

    traits: list[_MergedEntry] = Field(default_factory=list, description="性格")
    trait_summary: str = Field(default="", description="性格摘要")
    behavior_habits: list[_MergedEntry] = Field(
        default_factory=list, description="行为习惯"
    )
    thinking_habits: list[_MergedEntry] = Field(default_factory=list, description="思维习惯")
    reasoning_style: str = Field(default="", description="推理方式")
    expression_habits: list[_MergedEntry] = Field(
        default_factory=list, description="表达习惯"
    )
    sentence_style: str = Field(default="", description="句式特点")
    catchphrases: list[str] = Field(default_factory=list, description="口头禅")
    address_habits: dict[str, str] = Field(
        default_factory=dict, description="称呼方式：对象 → 称呼"
    )
    vocabulary: str = Field(default="", description="用词习惯")
    tone: str = Field(default="", description="语气")
    timeline: list[_MergedEntry] = Field(default_factory=list, description="经历")
    known_cases: list[_MergedEntry] = Field(default_factory=list, description="经验")
    worldview: str = Field(default="", description="世界观")
    values: str = Field(default="", description="价值观")
    life_philosophy: str = Field(default="", description="人生观")
    overview: str = Field(default="", description="人物总纲（合并后的一段话）")
    throughlines: list[_MergedEntry] = Field(
        default_factory=list, description="行事主线（因果链）"
    )
    strengths: list[str] = Field(default_factory=list, description="长处")
    weaknesses: list[str] = Field(default_factory=list, description="短处")
    relations: list[_MergedEntry] = Field(
        default_factory=list, description="关系（和谁：什么关系）"
    )


class CharacterLibraryService(CharacterLibraryServiceBase):
    """BU-13 主实现。"""

    def __init__(
        self,
        store: RagStoreBase,
        structured: StructuredOutputServiceBase,
    ) -> None:
        self.store = store
        self.structured = structured

    # ── 人物条目 ───────────────────────────────
    def create_character(
        self,
        name: str,
        role: str | None = None,
        nation: str | None = None,
        aliases: list[str] | None = None,
        author: str | None = None,
        notes: str | None = None,
        character_id: str | None = None,
    ) -> CharacterEntry:
        if not name or not name.strip():
            raise ValueError("人物名称不能为空")
        cid = character_id or _slug(name)
        existing = self.store.get_character(cid)
        if existing is not None:
            raise ValueError(f"人物已存在: {cid}")
        entry = CharacterEntry(
            character_id=cid,
            name=name.strip(),
            role=role,
            nation=nation,
            aliases=list(aliases or []),
            source_works=[],
            author=author,
            notes=notes,
        )
        return self.store.upsert_character(entry)

    def update_character(self, entry: CharacterEntry) -> CharacterEntry:
        return self.store.upsert_character(entry)

    def get_character(self, character_id: str) -> CharacterEntry | None:
        return self.store.get_character(character_id)

    def list_characters(self) -> list[CharacterEntry]:
        return self.store.list_characters()

    def delete_character(self, character_id: str) -> bool:
        return self.store.delete_character(character_id)

    # ── 作品 ───────────────────────────────────
    def add_work(
        self,
        character_id: str,
        title: str,
        content: str,
        author: str | None = None,
        nation: str | None = None,
        year: str | None = None,
    ) -> Work:
        entry = self.store.get_character(character_id)
        if entry is None:
            raise KeyError(f"人物不存在: {character_id}")
        if not title or not title.strip():
            raise ValueError("作品标题不能为空")

        work = Work(
            work_id=_work_id(character_id, title),
            character_id=character_id,
            title=title.strip(),
            author=author,
            nation=nation,
            year=year,
            content=content or "",
        )
        saved = self.store.add_work(work)
        # 切块入库——这是 RAG 的索引阶段
        chunks = self.chunk_text(saved.content)
        count = self.store.replace_chunks(saved.work_id, character_id, chunks)
        saved = saved.model_copy(update={"chunk_count": count})

        # 作品的标题并入人物条目的「来自作品」
        if saved.title not in entry.source_works:
            entry.source_works = [*entry.source_works, saved.title]
            self.store.upsert_character(entry)
        return saved

    def list_works(self, character_id: str) -> list[Work]:
        return self.store.list_works(character_id)

    def list_materials(
        self, character_id: str | None = None
    ) -> list[Material]:
        return self.store.list_materials(character_id=character_id)

    def delete_work(self, work_id: str) -> bool:
        work = self.store.get_work(work_id)
        if work is None:
            return False
        entry = self.store.get_character(work.character_id)
        if entry is not None and work.title in entry.source_works:
            entry.source_works = [w for w in entry.source_works if w != work.title]
            self.store.upsert_character(entry)
        return self.store.delete_work(work_id)

    # ── 切块与检索 ─────────────────────────────
    def chunk_text(self, text: str, size: int = 480, overlap: int = 80) -> list[str]:
        """把正文切成检索单元。

        先按段落（空行/换行）切，再把短段落聚合到目标长度，
        相邻块之间保留一段重叠，避免答案正好落在块的接缝上。
        """
        if not text or not text.strip():
            return []
        paragraphs = [
            p.strip()
            for p in re.split(r"\n\s*\n|\r\n\s*\r\n", text)
            if p.strip()
        ]
        if not paragraphs:
            paragraphs = [text.strip()]

        chunks: list[str] = []
        buf = ""
        for para in paragraphs:
            if len(para) > size:
                # 超长段落硬切
                if buf:
                    chunks.append(buf)
                    buf = ""
                for i in range(0, len(para), size - overlap):
                    chunks.append(para[i : i + size])
                continue
            if not buf:
                buf = para
            elif len(buf) + len(para) + 1 <= size:
                buf = f"{buf}\n{para}"
            else:
                chunks.append(buf)
                tail = buf[-overlap:] if overlap > 0 else ""
                buf = f"{tail}\n{para}" if tail else para
        if buf.strip():
            chunks.append(buf.strip())
        return [c for c in chunks if c.strip()]

    def retrieve(
        self,
        character_id: str,
        query: str,
        top_k: int = 6,
        work_id: str | None = None,
    ) -> list[ChunkHit]:
        return self.store.search_chunks(character_id, query, top_k=top_k, work_id=work_id)

    # ── 抽取 ───────────────────────────────────
    async def extract(
        self,
        character_id: str,
        categories: list[str] | None = None,
        top_k: int = 6,
        replace: bool = True,
    ) -> list[ExtractedFact]:
        """RAG 抽取：检索 → 生成 → 证据校验 → 落库。

        只在该人物**已关联**的资料里检索（source_kind='work'）。
        """
        entry = self.store.get_character(character_id)
        if entry is None:
            raise KeyError(f"人物不存在: {character_id}")

        cats = [c for c in (categories or DEFAULT_CATEGORIES) if c in CATEGORY_QUERIES]
        if not cats:
            raise ValueError("没有可抽取的类别")

        works = self.store.list_works(character_id)
        if not works:
            raise ValueError("请先添加至少一部作品")

        collected: list[ExtractedFact] = []
        for cat in cats:
            query = f"{entry.name} {CATEGORY_QUERIES[cat]}"
            hits = self.retrieve(character_id, query, top_k=top_k)
            if not hits:
                continue
            items = await self._extract_category(entry, cat, hits)
            for item in items:
                collected.append(
                    ExtractedFact(
                        fact_id=_fact_id(character_id, cat, item.title, "work"),
                        character_id=character_id,
                        work_id=hits[0].work_id if hits else None,
                        material_id=hits[0].material_id if hits else None,
                        category=cat,  # type: ignore[arg-type]
                        title=getattr(item, "title", "") or "",
                        detail=getattr(item, "detail", "") or "",
                        evidence=[
                            {"quote": ev.quote, "source": ev.source}
                            for ev in (getattr(item, "evidence", None) or [])
                        ],
                        source_kind="work",
                    )
                )

        if replace:
            # 只清空本通道的事实——别把「从资料库提取」的结果顺手抹了
            self.store.delete_facts(character_id, source_kind="work")
        saved = self.store.add_facts(collected)

        status = "extracted" if saved else entry.status
        if saved:
            entry.status = status
            self.store.upsert_character(entry)
        return saved

    async def extract_from_library(
        self,
        character_id: str,
        categories: list[str] | None = None,
        top_k: int = 6,
        material_ids: list[str] | None = None,
        replace: bool = False,
    ) -> list[ExtractedFact]:
        """从**整个资料库**抽取人物的八个维度（+ 故事梗概）。

        与 :meth:`extract` 的关键区别：

        - ``extract`` 只在该人物**已关联**的资料里检索；
        - 这里在**整个资料库**里检索——一本书往往讲很多人，
          目标人物甚至还没被关联到那份资料上。

        抽取结果标记为 ``source_kind='library'``，与作品抽取分开存放、
        分开清空，但编译人物卡时会**合并**。

        ``categories`` 里可以带 ``'story_synopsis'``——
        那是**关于文档**而不是关于人物的，单独抽（见
        :meth:`extract_story_synopsis`），并回写到资料本身。
        """
        entry = self.store.get_character(character_id)
        if entry is None:
            raise KeyError(f"人物不存在: {character_id}")

        requested = list(categories) if categories else list(LIBRARY_CATEGORIES)
        want_synopsis = STORY_SYNOPSIS_CATEGORY in requested
        cats = [
            c
            for c in requested
            if c in CATEGORY_QUERIES and c != STORY_SYNOPSIS_CATEGORY
        ]
        if not cats and not want_synopsis:
            raise ValueError("没有可抽取的类别")

        # 资料库为空 → 没得可抽
        if not self.store.list_materials() and not material_ids:
            raise ValueError("资料库为空，请先在「资料库」上传资料")

        # 已经关联到该人物的资料会被加权排在前面
        linked_ids = [
            m.material_id
            for m in self.store.list_materials(character_id=character_id)
        ]

        collected: list[ExtractedFact] = []
        hit_material_ids: list[str] = []
        # 每个维度抽到了几条、为什么是 0 条——用户需要知道。
        #
        # 「0 条」有好几种截然不同的含义：
        #   没有任何片段被召回 / 召回有但证据不达标 / 模型给了空列表。
        # 混在一起说「抽取完成（0 条）」，用户没法判断该重试还是该换资料。
        report: dict[str, dict[str, Any]] = {}
        for cat in cats:
            query = f"{entry.name} {CATEGORY_QUERIES[cat]}"
            hits = self.store.search_library_chunks(
                query,
                top_k=top_k,
                material_ids=material_ids,
                boost_material_ids=linked_ids,
            )
            self.last_drops = []
            if not hits:
                report[cat] = {
                    "kept": 0,
                    "reason": "没有召回到相关片段",
                    "drops": [],
                }
                continue
            for h in hits:
                mid = h.material_id
                if mid and mid not in hit_material_ids:
                    hit_material_ids.append(mid)
            items = await self._extract_category(entry, cat, hits, scope="library")
            drops = list(self.last_drops)
            if not items:
                report[cat] = {
                    "kept": 0,
                    "reason": (
                        "证据不符合要求（" + drops[0]["reason"] + "）"
                        if drops
                        else "这些片段里确实没有可用材料"
                    ),
                    "drops": drops[:5],
                }
            else:
                report[cat] = {"kept": len(items), "reason": "", "drops": drops[:5]}
            for item in items:
                collected.append(
                    ExtractedFact(
                        fact_id=_fact_id(character_id, cat, item.title, "library"),
                        character_id=character_id,
                        work_id=_material_of(item, hits),
                        material_id=_material_of(item, hits),
                        category=cat,  # type: ignore[arg-type]
                        title=getattr(item, "title", "") or "",
                        detail=getattr(item, "detail", "") or "",
                        evidence=[
                            {"quote": ev.quote, "source": ev.source}
                            for ev in (getattr(item, "evidence", None) or [])
                        ],
                        source_kind="library",
                    )
                )

        if replace:
            self.store.delete_facts(character_id, source_kind="library")

        if want_synopsis:
            # 梗概是关于文档的：显式指定了就按指定的来，
            # 没指定就只给「这次真的召回到这个人物」的资料抽。
            scope_ids = material_ids or hit_material_ids or linked_ids
            collected.extend(
                await self.extract_story_synopsis(
                    character_id,
                    material_ids=scope_ids,
                    chunk_limit=max(top_k, 8),
                )
            )

        saved = self.store.add_facts(collected)
        # 把每个维度的情况挂到实例上，供 IS 层原样上报给前端。
        self.last_report = report

        if saved:
            entry.status = "extracted"
            self.store.upsert_character(entry)
        return saved

    async def extract_story_synopsis(
        self,
        character_id: str,
        material_ids: list[str] | None = None,
        chunk_limit: int = 12,
    ) -> list[ExtractedFact]:
        """从选中的资料里抽取**故事梗概**。

        和人物八维度不同，梗概回答的是「这个人出现在一个什么样的故事里」，
        所以它的粒度是**每份资料一份**，不是每人一条。

        梗概会回写到 ``Material.summary``（带着原文依据），
        因此**同一本书只抽一次**——换个人物再选同一本书时直接复用，
        不会重复调用模型。

        返回的是以人物为维度的事实（``category='story_synopsis'``），
        这样它能跟着人物一起显示在人物卡 detail 页。
        """
        entry = self.store.get_character(character_id)
        if entry is None:
            raise KeyError(f"人物不存在: {character_id}")

        targets = material_ids or [
            m.material_id for m in self.store.list_materials()
        ]
        if not targets:
            raise ValueError("资料库为空，请先在「资料库」上传资料")

        facts: list[ExtractedFact] = []
        for material_id in targets:
            material = self.store.get_material(material_id)
            if material is None:
                continue
            synopsis, evidence = await self._synopsis_of(material, chunk_limit)
            if not synopsis:
                continue
            facts.append(
                ExtractedFact(
                    fact_id=_fact_id(
                        character_id,
                        STORY_SYNOPSIS_CATEGORY,
                        material.title,
                        "library",
                    ),
                    character_id=character_id,
                    work_id=material_id,
                    material_id=material_id,
                    category=STORY_SYNOPSIS_CATEGORY,  # type: ignore[arg-type]
                    title=material.title,
                    detail=synopsis,
                    evidence=evidence,
                    source_kind="library",
                )
            )
        return facts

    async def _synopsis_of(
        self, material: Any, chunk_limit: int
    ) -> tuple[str, list[dict[str, str]]]:
        """取一份资料的梗概（带原文依据）。已抽过就直接复用。"""
        cached = (material.summary or "").strip()
        if cached and material.summary_evidence:
            return cached, list(material.summary_evidence)

        chunks = self.store.list_chunks(material.material_id)
        if not chunks:
            return "", []

        # 梗概要看的是**全书的走向**，所以均匀取样而不是只取最相关的几段。
        picked = _sample_evenly(chunks, chunk_limit)
        if not picked:
            return "", []
        corpus = "\n".join(c.text for c in picked)
        blocks = "\n\n".join(
            f"[{i + 1}] 《{material.title}》\n{c.text}" for i, c in enumerate(picked)
        )
        prompt = (
            f"请根据下面《{material.title}》的原文片段，写出这部作品的**故事梗概**。\n\n"
            f"【原文片段】\n{blocks}\n\n"
            f"要求：\n"
            f"1. synopsis 用三到五句话说清：这是什么故事、谁遇到了什么事、"
            f"怎么解决、结局如何。\n"
            f"2. key_points 列出主要人物与关键事件，每条一句话。\n"
            f"3. evidence 至少给三条：quote 必须是片段里的**逐字原文**，"
            f"source 填作品名。\n"
            f"4. 只依据片段作答，不要编造片段里没有的情节。"
        )
        raw = await self.structured.generate(
            _StorySynopsis,
            prompt=prompt,
            system=(
                "【角色：文学梗概提炼】\n"
                "你只能依据给出的原文片段概括故事，"
                "每条结论都必须附逐字原文引用。"
            ),
            temperature=0.2,
            strict=False,
        )
        synopsis = (getattr(raw, "synopsis", "") or "").strip()
        valid = [
            {"quote": ev.quote, "source": ev.source}
            for ev in (getattr(raw, "evidence", None) or [])
            if _quote_in(ev.quote, corpus)
        ]
        if not synopsis or not valid:
            return "", []

        # 回写到资料：以后换个人物再选同一本书就不用重抽了。
        material.summary = synopsis
        material.summary_evidence = valid
        self.store.update_material(material)
        return synopsis, valid

    #: 最近一次 :meth:`_extract_category` 丢弃证据的原因（供上报用）。
    last_drops: list[dict[str, str]] = []
    #: 最近一次「从资料库提取」的分维度结果（供上报用）。
    last_report: dict[str, dict[str, Any]] = {}

    async def _extract_category(
        self,
        entry: CharacterEntry,
        category: str,
        hits: list[ChunkHit],
        scope: str = "work",
    ) -> list[_ExtractedItem]:
        """单个类别的抽取：拼 prompt → 模型 → 证据校验。

        ``scope='library'`` 时用的是「从资料库提取」的提示：
        片段来自整库，可能在讲别的人，必须确认眼前这个人物真的出现过。
        """
        aliases = build_aliases(entry.name, entry.aliases or ())
        blocks = "\n\n".join(
            f"[{i + 1}] 《{h.work_title}》\n{h.text}" for i, h in enumerate(hits)
        )
        hints = _speaker_hints(hits, aliases)
        if scope == "library":
            focus = CATEGORY_LIBRARY_NOTES.get(category, CATEGORY_TITLES[category])
            title = LIBRARY_CATEGORY_LABELS.get(category, CATEGORY_TITLES[category])
            head = (
                f"请从下面《资料库原文片段》中提取人物「{entry.name}」的"
                f"「{title}」信息。\n\n"
                f"【要提取什么】\n{focus}\n\n"
                f"【重要前提】\n"
                f"1. 这些片段来自整个资料库，书中可能同时出现多个人物，"
                f"「{entry.name}」未必是片段的主角。\n"
                f"2. 只有当片段中**确实写到**「{entry.name}」本人时，才提取关于他的信息。"
                f"写别人的内容不要安到「{entry.name}」头上。\n"
                f"3. 若片段只提到名字而没有任何可归为「{title}」的信息，"
                f"就不要输出该条。\n\n"
                + _ATTRIBUTION_RULES.format(name=entry.name, title=title)
            )
        else:
            title = CATEGORY_TITLES[category]
            head = (
                f"请从下面《作品原文片段》中提取人物「{entry.name}」的"
                f"「{title}」信息。\n\n"
                + _ATTRIBUTION_RULES.format(name=entry.name, title=title)
            )
        prompt = (
            head
            + hints
            + f"【原文片段】\n{blocks}\n\n"
            f"要求：\n"
            f"1. 只提取片段中确有的信息，不要编造、不要用常识补全。\n"
            f"2. 每一条都必须给出 evidence：quote 必须是片段里的**逐字原文**"
            f"（可截短到一句），source 填作品名。\n"
            f"3. category 固定为 \"{category}\"。\n"
            f"4. title 是条目的简短名字（如「观察入微」），detail 是一到两句展开。\n"
            f"5. 没有依据就不要输出该条；宁可少提取，也不要凑数。\n"
            f"6. **返回空列表是正确答案**——如果这些片段里确实没有"
            f"「{title}」的材料，就给空列表，不要为了凑数而降低标准。"
        )
        raw = await self.structured.generate(
            _ExtractionResult,
            prompt=prompt,
            system=(
                "【角色：人物知识抽取】\n"
                "你是文学人物分析专家。你只能依据给出的原文片段作答，"
                "每条结论都必须附逐字原文引用。"
            ),
            temperature=0.2,
            strict=False,
        )
        # 证据校验：两道门槛，缺一不可。
        #
        #   ① **逐字**出现在召回片段里（不能编造）
        #   ② **归属**站得住（不能是别人的话）
        #
        # 以前只有 ①，于是「怎么样？」鲍克先生问道，「你相信这个美国人的话吗？」
        # 既逐字存在、又「属于」波洛——直接进了人生观。
        corpus = "\n".join(h.text for h in hits)
        kept: list[_ExtractedItem] = []
        for item in raw.items:
            if item.category != category:
                item.category = category  # type: ignore[assignment]
            # 宽松构造下模型可能没给 evidence——用 getattr 兜住
            evidence = getattr(item, "evidence", None) or []
            valid = []
            for ev in evidence:
                if not _quote_in(ev.quote, corpus):
                    self.last_drops.append(
                        {"category": category, "reason": "引文不在原文里"}
                    )
                    continue
                complete, why = _quote_complete(ev.quote)
                if not complete:
                    self.last_drops.append(
                        {"category": category, "reason": why}
                    )
                    continue
                ok, reason = _evidence_attribution_ok(
                    corpus, ev.quote, aliases, category
                )
                if ok:
                    valid.append(ev)
                else:
                    self.last_drops.append(
                        {"category": category, "reason": reason}
                    )
            if not valid:
                continue
            kept.append(item.model_copy(update={"evidence": valid}))
        return kept

    def list_facts(
        self, character_id: str, category: str | None = None
    ) -> list[ExtractedFact]:
        return self.store.list_facts(character_id, category)

    # ── 合并进已发布的人物卡 ─────────────────────
    async def merge_card(
        self,
        card: CharacterCard,
        facts: list[ExtractedFact],
        relations: list[dict[str, Any]] | None = None,
    ) -> tuple[CharacterCard, list[DimensionDiff]]:
        """用大模型把抽取结果**合并进**已发布的人物卡，再**重新归纳一遍**。

        为什么不是直接重编译：``build_card`` 是**从零覆盖**——
        它只知道库里抽到了什么，不知道人物卡上已有的内容是怎么写的。
        直接覆盖会把卡上原有的措辞、强度、时间信息全冲掉。

        所以分两步：

        1. **合并**：把现有内容和抽取结果一起交给模型，
           去重、补全、保留原有表述，产出合并后的条目；
        2. **归纳**：把合并后的整张卡再交给模型，重新提炼条目、
           重写摘要 / 三观 / 总纲——不是把新旧文字拼起来。

        只做第一步得到的是「两类内容放在一起」，不是一张人物卡：
        摘要会停在旧版本，总纲也只是一段拼接。
        第二步是一次独立的总结与提取，产出才是最终卡。

        返回 ``(合并后的卡, 各维度修改前后对比)``。
        合并后的卡**不落库**——预览确认后才写。
        """
        if not facts and not relations:
            raise ValueError("还没有抽取结果，无可合并")

        prompt = self._merge_prompt(card, facts, relations)
        raw = await self.structured.generate(
            _MergedCard,
            prompt=prompt,
            system=(
                "【角色：人物卡合并】\n"
                "你要把新抽取到的信息并进一张已有人物卡。\n"
                "铁律：\n"
                "1. **不要凭空编造**——只能用现有内容和抽取结果里出现过的信息。\n"
                "2. 意思重复的条目要合并成一条，不要出现同义重复。\n"
                "3. 现有条目的**标题必须原样保留**（模型只负责取舍和排序）；"
                "新增条目的标题沿用抽取结果里的标题。\n"
                "4. 除非抽取结果明确与之矛盾，否则不要删掉现有条目。\n"
                "5. 输出完整内容——不是增量，是合并后的全部。"
            ),
            temperature=0.2,
            strict=False,
        )
        merged, _ = self._apply_merge(card, facts, raw, relations)

        # 第二步：对合并后的整张卡重新总结 + 提取一次
        refined = await self.structured.generate(
            _MergedCard,
            prompt=self._synthesize_prompt(merged, card),
            system=(
                "【角色：人物卡归纳】\n"
                "你要把一张**已经合并过**的人物卡重新归纳一遍。\n"
                "铁律：\n"
                "1. **不要凭空编造**——只能用卡上已有的条目与摘要。\n"
                "2. 条目：合并同义与重复项，**标题尽量沿用现有标题**"
                "（改名会让原文依据对不上），按重要性排序。\n"
                "3. 摘要类字段（trait_summary / reasoning_style / "
                "sentence_style / vocabulary / tone）必须**重新写**，"
                "不要拼接原标题；三观融成通顺的一段，不要简单拼接。\n"
                "4. 人物总纲（overview）综合所有维度重写；"
                "行事主线（throughlines）3~5 条，detail 写因果链。\n"
                "5. 输出完整内容——不是增量。"
            ),
            temperature=0.2,
            strict=False,
        )
        final, _ = self._apply_merge(merged, facts, refined, relations)
        return final, _diff_by_dimension(card, final)

    def _synthesize_prompt(
        self, card: CharacterCard, original: CharacterCard
    ) -> str:
        """把合并后的整张卡拼成「重新归纳」的提示。

        标出哪些条目是原有的、哪些是本次并入的：
        原有条目是已有的稳定结论，尽量保留；本次并入的多是逐章观察，
        必须**归纳成概括性结论**，不能原样铺进人物卡。
        """
        current = _card_by_dimension(card)
        old = _card_by_dimension(original)
        old_names = {
            key: {_entry_key(line) for line in lines}
            for key, lines in old.items()
        }

        blocks: list[str] = []
        for key, label, _group, hint, out_field in MERGE_DIMENSIONS:
            lines = []
            for line in current.get(key) or []:
                mark = "[原有]" if _entry_key(line) in old_names.get(key, set()) else "[本次并入]"
                lines.append(f"{mark} {line}")
            blocks.append(
                f"【{label}】（这一栏只放：{hint}）\n"
                f"现有内容：\n{_render_list(lines)}\n"
                f"→ 归纳结果写到输出字段 `{out_field}`"
            )

        return (
            f"下面是一张已经合并过的人物卡「{card.meta.name}」。\n"
            f"请把它**重新归纳一遍**：输出的是人物卡，不是观察清单。\n\n"
            + "\n\n".join(blocks)
            + "\n\n要求：\n"
            "1. 「原有」条目是稳定的既有结论——标题和正文尽量原样保留，"
            "不要因为这次合并而改写它们。\n"
            "2. 「本次并入」条目多是逐章的具体行为观察。"
            "把讲同一件事的几条**归并为一条概括性结论**："
            "一个维度最多新增 3~5 条，标题是稳定的特质/习惯名，"
            "detail 用一句话概括，不复述具体场景、不带章号或复现次数。\n"
            "   例：性格栏不要照抄「俯身向前」「点头回应」「轻敲桌面」等 12 条动作，"
            "而应归并成「人性洞察」「以身体语言施压」「重视书面凭据」等 3~5 条。\n"
            "3. 每条归纳条目的 `sources` 字段列出它合并了哪些原标题"
            "（照抄提示里的标题），用来回填原文依据；不要凭空编造标题。\n"
            "4. 摘要类字段（trait_summary / reasoning_style / "
            "sentence_style / vocabulary / tone）重新写成 2~4 句通顺的话，"
            "不要堆砌条目名。\n"
            "5. 三观（worldview / values / life_philosophy）与人物总纲（overview）"
            "要融会贯通地重写，不是把新旧表述拼在一起；"
            "行事主线（throughlines）3~5 条，detail 写因果链。\n"
            "6. 长处 / 短处（strengths / weaknesses）各输出一串简短条目，"
            "没有依据的不要新增；每个维度都要输出完整内容。"
        )

    def _merge_prompt(
        self,
        card: CharacterCard,
        facts: list[ExtractedFact],
        relations: list[dict[str, Any]] | None = None,
    ) -> str:
        """把「现有内容 + 抽取结果」拼成合并提示。

        ``relations`` 是关系图谱产出的稳定关系（已格式化成
        「对方：关系（第 N 章起，来自《书名》）」）——
        关系不是 ``material_facts`` 里的类别，所以单独传进来。
        """
        existing = _card_by_dimension(card)
        pending = _facts_by_dimension(facts)
        if relations:
            pending["relation"] = [
                f"{r.get('target', '')}：{r.get('relation', '')}"
                f"（第 {r.get('chapter', 0)} 章起）"
                for r in relations
                if r.get("target")
            ]

        blocks: list[str] = []
        for key, label, _group, hint, out_field in MERGE_DIMENSIONS:
            blocks.append(
                f"【{label}】（这一栏只放：{hint}）\n"
                f"现有内容：\n{_render_list(existing.get(key) or [])}\n"
                f"新抽取到的：\n{_render_list(pending.get(key) or [])}\n"
                f"→ 合并结果写到输出字段 `{out_field}`"
            )

        return (
            f"下面是一张已发布的人物卡「{card.meta.name}」和一批新抽取到的信息。\n"
            f"请把新信息**合并**进对应维度，输出合并后的完整内容。\n\n"
            + "\n\n".join(blocks)
            + "\n\n要求：\n"
            "1. 每个维度都要输出完整列表（含原有条目）。\n"
            "2. **只放属于这一栏的内容**——每栏标题后面括号里写了这一栏该放什么；"
            "抽取结果里归错类的内容不要硬塞进来。\n"
            "3. **去重是硬要求**：如果新增条目指的是和现有条目同一件事"
            "（例如「斑点带子案」与「斑点带子案：推断出一条印度来的蛇」），"
            "必须并入现有条目，**不要**另起一条。\n"
            "4. 「经历」维度的条目要填 time（时间），没有就留空。\n"
            "5. 「性格」维度的条目要填 intensity（0~1 的强度），没有就留空。\n"
            "6. 三观（世界观 / 价值观 / 人生观）输出合并后的整段文字，"
            "要把原有表述和新内容融成一段通顺的话，不要简单拼接。\n"
            "7. 摘要类字段（trait_summary / reasoning_style / sentence_style / "
            "vocabulary / tone）也要输出合并后的整段文字。\n"
            "8. 条目型字段（traits / behavior_habits / thinking_habits / "
            "expression_habits / timeline / known_cases）输出「name + detail」的条目；"
            "catchphrases 直接输出一串固定说法；"
            "address_habits 输出对象到称呼的映射（键=对象，值=称呼）。\n"
            "9. 长处 / 短处（strengths / weaknesses）各输出一串简短的优点 / "
            "缺点名，不要写成长段落，也不要凭空添加没有依据的条目。\n"
            "9b. 关系（relations）输出「name + detail」的条目："
            "name 是对方的名字，detail 是「什么关系、从哪一章起」；"
            "只写稳定的关系，一次性的互动不要写。\n"
            "10. 「人物总纲」输出合并后的整段文字（`overview`）："
            "把现有总纲和新总纲**融成一段**，不要简单拼接，也不要丢掉原有判断；"
            "「行事主线」输出「name + detail」的条目（`throughlines`），"
            "detail 是因果链（A → 所以 B → 因此 C）。"
        )

    def _apply_merge(
        self,
        card: CharacterCard,
        facts: list[ExtractedFact],
        raw: _MergedCard,
        relations: list[dict[str, Any]] | None = None,
    ) -> tuple[CharacterCard, list[DimensionDiff]]:
        """把模型返回的合并结果写回卡片，并算出各维度的前后对比。"""
        merged = card.model_copy(deep=True)

        # ── 性格 ──
        existing_traits = {t.name: t for t in card.core_traits.traits}
        fact_titles = {f.title: f for f in facts}
        traits: list[Trait] = []
        for item in raw.traits or []:
            src = existing_traits.get(item.name)
            if src is not None:
                # 沿用原有条目——强度、证据、备注全都保住
                traits.append(
                    Trait(
                        name=item.name,
                        intensity=(
                            item.intensity
                            if item.intensity is not None
                            else src.intensity
                        ),
                        note=_clean_detail(item.detail) or _clean_detail(src.note),
                        evidence=_evidence_from_sources(
                            item, item.name, existing_traits, fact_titles
                        ) or src.evidence,
                    )
                )
                continue
            traits.append(
                Trait(
                    name=_strip_origin_marker(item.name),
                    intensity=item.intensity if item.intensity is not None else 0.6,
                    note=_clean_detail(item.detail) or None,
                    evidence=_evidence_from_sources(
                        item, item.name, existing_traits, fact_titles
                    ),
                )
            )
        # 模型没返回条目时保留原条目（和 _merged_texts 一致）：
        # 一次失败的输出不该把整栏内容清空。
        merged.core_traits = merged.core_traits.model_copy(
            update={
                "traits": traits or list(card.core_traits.traits),
                "summary": _clean_detail(raw.trait_summary) or _clean_detail(merged.core_traits.summary),
            }
        )

        # ── 行为习惯 ──
        merged.behavior_style = merged.behavior_style.model_copy(
            update={
                "micro_actions": _merged_texts(
                    raw.behavior_habits, card.behavior_style.micro_actions
                ),
            }
        )

        # ── 思维习惯 ──
        merged.intellect = merged.intellect.model_copy(
            update={
                "thinking_habits": _merged_texts(
                    raw.thinking_habits, card.intellect.thinking_habits
                ),
                "reasoning_style": (
                    _clean_detail(raw.reasoning_style)
                    or _clean_detail(merged.intellect.reasoning_style)
                ),
                "cognitive_strengths": _dedupe_names(
                    _merged_names(
                        raw.strengths, card.intellect.cognitive_strengths
                    )
                ),
                "cognitive_biases": _dedupe_names(
                    _merged_names(
                        raw.weaknesses, card.intellect.cognitive_biases
                    )
                ),
            }
        )

        # ── 表达习惯 ──
        merged.expression_style = merged.expression_style.model_copy(
            update={
                "habits": _merged_texts(
                    raw.expression_habits, card.expression_style.habits
                ),
                "tone": _clean_detail(raw.tone) or _clean_detail(merged.expression_style.tone),
                "sentence_style": (
                    _clean_detail(raw.sentence_style)
                    or _clean_detail(merged.expression_style.sentence_style)
                ),
                "catchphrases": _merged_names(
                    raw.catchphrases, card.expression_style.catchphrases
                ),
                "address_habits": (
                    raw.address_habits or merged.expression_style.address_habits
                ),
                "vocabulary": (
                    _clean_detail(raw.vocabulary)
                    or _clean_detail(merged.expression_style.vocabulary)
                ),
            }
        )

        # ── 经历 ──
        existing_events = {e.event: e for e in card.experience.timeline}
        timeline: list[TimelineEvent] = []
        for item in raw.timeline or []:
            src = existing_events.get(item.name)
            if src is not None:
                timeline.append(
                    TimelineEvent(
                        time=item.time or src.time,
                        event=_clean_detail(_strip_origin_marker(item.name)),
                        evidence=_evidence_from_sources(
                            item, item.name, existing_events, fact_titles
                        ) or src.evidence,
                    )
                )
                continue
            timeline.append(
                TimelineEvent(
                    time=item.time,
                    event=_clean_detail(_strip_origin_marker(item.name)),
                    evidence=_evidence_from_sources(
                        item, item.name, existing_events, fact_titles
                    ),
                )
            )
        known_cases = _collapse_templated_cases(
            _merged_cases(
                raw.known_cases, card.experience.known_cases, fact_titles
            )
        )
        merged.experience = merged.experience.model_copy(
            update={
                "timeline": timeline or list(card.experience.timeline),
                "known_cases": known_cases,
            }
        )

        # ── 三观 ──
        merged.worldview = merged.worldview.model_copy(
            update={
                "worldview": (
                    _collapse_viewpoint(raw.worldview, "世界观")
                    or _collapse_viewpoint(merged.worldview.worldview, "世界观")
                ),
                "values": (
                    _collapse_viewpoint(raw.values, "价值观")
                    or _collapse_viewpoint(merged.worldview.values, "价值观")
                ),
                "life_philosophy": (
                    _collapse_viewpoint(raw.life_philosophy, "人生观")
                    or _collapse_viewpoint(merged.worldview.life_philosophy, "人生观")
                ),
            }
        )

        # ── 关系 ──
        #
        # 关系是**按对方名字 upsert**：同名关系更新措辞，
        # 但 material_id / since_chapter / history 这些图谱元信息必须保住——
        # 它们不是模型该重写的东西。
        if raw.relations:
            existing_relations = {r.target: r for r in card.relationships}
            merged_relations: list[Relationship] = []
            for item in raw.relations:
                target = _strip_origin_marker(item.name).strip()
                if not target:
                    continue
                detail = _strip_chapter_annotation(
                    _clean_detail(item.detail).strip()
                )
                old = existing_relations.get(target)
                if old is not None:
                    merged_relations.append(
                        old.model_copy(
                            update={"relation": detail or old.relation}
                        )
                    )
                    continue
                merged_relations.append(
                    Relationship(
                        target=target,
                        relation=detail or "相识",
                        status="active",
                    )
                )
            # 关系图谱带来的结构化信息（哪本书 / 第几章 / 原文依据）
            # 由**代码**回填，不让模型重写——它只负责措辞。
            meta_by_target = {
                _strip_origin_marker(str(r.get("target") or "")): r
                for r in (relations or [])
                if r.get("target")
            }
            for rel in merged_relations:
                meta = meta_by_target.get(rel.target)
                if not meta:
                    continue
                rel.material_id = meta.get("material_id") or rel.material_id
                rel.since_chapter = meta.get("chapter") or rel.since_chapter
                rel.polarity = meta.get("polarity") or rel.polarity
                if not rel.evidence:
                    rel.evidence = [
                        Evidence(
                            quote=e.get("quote", ""),
                            source=e.get("source", ""),
                            signal="narrator",
                            strength="canon",
                        )
                        for e in (meta.get("evidence") or [])
                        if e.get("quote")
                    ]
                if meta.get("history"):
                    rel.history = [
                        RelationChange(
                            chapter_no=int(h.get("chapter_no") or 0),
                            change_kind=str(h.get("change_kind") or "formed"),
                            summary=str(h.get("summary") or ""),
                            quote=str(h.get("quote") or ""),
                        )
                        for h in meta["history"]
                    ]
            # **并入**而不是覆盖：模型只返回了这本书的关系时，
            # 卡上其它书 / 早先合并进来的关系必须原样留着。
            # （合并的语义是「把新解析并进当前关系」，不是「用新解析替换」）
            returned = {r.target for r in merged_relations}
            for rel in card.relationships:
                if rel.target not in returned:
                    merged_relations.append(rel)
            merged.relationships = merged_relations or list(card.relationships)

        # ── 人物总纲 ──
        #
        # 总纲**参与模型级合并**：模型把「现有总纲」和「本次扫描出的总纲」
        # 融成一段（见 _merge_prompt 的「人物总纲」「行事主线」两栏）。
        # 这样保存不是拿新总纲整段覆盖旧总纲，而是把两者再总结一次。
        #
        # 兼容：模型没返回总纲 / 主线时，退回「整段替换 + 按名 upsert」
        # 的老路径——旧模型或 mock 一退化，扫描结果也不至于丢。
        profile_facts = [
            {
                "title": f.title,
                "detail": f.detail,
                "category": f.category,
                "evidence": [
                    {"quote": e.get("quote", ""), "source": e.get("source", "")}
                    for e in (f.evidence or [])
                ],
                "material_id": f.material_id,
            }
            for f in facts
            if f.category in ("profile_overview", "profile_throughline")
        ]

        overview_text = _clean_detail(raw.overview)
        if overview_text:
            merged.profile.overview = overview_text

        merged_throughlines = _merge_throughlines(
            merged.profile.throughlines, list(raw.throughlines or []), facts
        )
        if merged_throughlines is not None:
            merged.profile.throughlines = merged_throughlines

        fallback_facts = [
            f
            for f in profile_facts
            if (not overview_text and f["category"] == "profile_overview")
            or (
                merged_throughlines is None
                and f["category"] == "profile_throughline"
            )
        ]
        if fallback_facts:
            merged = self.apply_extracted_to_card(merged, fallback_facts)

        return merged, _diff_by_dimension(card, merged)

    # ── 编译成人设卡 ───────────────────────────
    def apply_extracted_to_card(
        self,
        card: CharacterCard | None,
        items: list[dict[str, Any]],
        character_name: str = "",
    ) -> CharacterCard:
        """把**人工确认过的**抽取结果写到人物卡上。

        与 :meth:`build_card` / :meth:`merge_card` 的区别：

        - ``build_card``：从零重编译，会冲掉原有内容；
        - ``merge_card``：交给大模型去重补全，要几十秒且结果不完全确定；
        - **这里**：用户已经在页面上逐条看过、改过、确认过，
          所以直接按确认的内容写回，**不调模型**。

        写入规则（页面上会原样告诉用户）：

        - **条目型**（性格 / 思考习惯 / 表达习惯 / 经验 / 经历）：
          按条目名 upsert——同名条目用新内容替换（含新的原文依据），
          不同名的追加到末尾；原有其他条目一条不动。
        - **段落型**（三观里的世界观 / 价值观 / 人生观）：
          整段替换——这三项在卡上本来就是一段话，
          拆成条目反而把语义弄碎。没确认的那一项保留原值。

        ``card`` 为 None 时（还没发布人物卡）新建一张空卡再写。
        """
        card = card or _empty_card(character_name)
        items = [i for i in items if (i.get("title") or "").strip()]

        by_cat: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            cat = str(item.get("category") or "")
            if not cat:
                continue
            by_cat.setdefault(cat, []).append(item)

        # ── 性格 → core_traits.traits ─────────────
        for item in by_cat.get("trait", []):
            name = item["title"].strip()
            note = (item.get("detail") or "").strip()
            ev = _evidence_of(item)
            existing = next((t for t in card.core_traits.traits if t.name == name), None)
            if existing is not None:
                existing.note = note or None
                existing.evidence = ev or existing.evidence
            else:
                card.core_traits.traits.append(
                    Trait(name=name, intensity=0.6, note=note or None, evidence=ev)
                )
        if by_cat.get("trait"):
            summary = "；".join(
                f"{t.name}：{t.note}" if t.note else t.name
                for t in card.core_traits.traits[:3]
            )
            if summary:
                card.core_traits.summary = summary

        # ── 三观 → worldview（三个段落各自替换） ────
        for cat, field in (
            ("values", "values"),
            ("worldview", "worldview"),
            ("life_philosophy", "life_philosophy"),
        ):
            group = by_cat.get(cat)
            if not group:
                continue
            text = "；".join(
                f"{i['title'].strip()}：{(i.get('detail') or '').strip()}"
                if (i.get("detail") or "").strip()
                else i["title"].strip()
                for i in group
            )
            setattr(card.worldview, field, text)
            card.worldview.evidence.extend(_evidence_of_many(group))

        # ── 行为习惯 → behavior_style.micro_actions ─
        behavior = by_cat.get("behavior_habit", [])
        for item in behavior:
            text = _text_of(item)
            if not text:
                continue
            if text in card.behavior_style.micro_actions:
                card.behavior_style.micro_actions.remove(text)
            card.behavior_style.micro_actions.append(text)

        # ── 思考习惯 → intellect.thinking_habits ───
        think = by_cat.get("thinking_habit", [])
        for item in think:
            text = _text_of(item)
            if not text:
                continue
            if text in card.intellect.thinking_habits:
                card.intellect.thinking_habits.remove(text)
            card.intellect.thinking_habits.append(text)
        if think:
            card.intellect.reasoning_style = "；".join(
                card.intellect.thinking_habits[:3]
            )

        # ── 表达习惯 → expression_style.habits ─────
        speech = by_cat.get("speech_habit", [])
        for item in speech:
            text = _text_of(item)
            if not text:
                continue
            if text in card.expression_style.habits:
                card.expression_style.habits.remove(text)
            card.expression_style.habits.append(text)
        if speech:
            card.expression_style.tone = "；".join(card.expression_style.habits[:3])

        # ── 经验 → experience.known_cases ─────────
        #
        # 存成 **CaseStudy 对象**（title + detail + evidence），
        # 而不是把标题和正文拼成一个字符串。
        #
        # 拼字符串有两个问题：
        #   1. 证据没地方放——运行时提示词说「当时怎么想、怎么做的、
        #      结果如何」，但模型只拿得到一串标题；
        #   2. 标题里含「：」时无法再拆回来。
        for item in by_cat.get("case", []):
            name = item["title"].strip()
            if not name:
                continue
            detail = (item.get("detail") or "").strip()
            card.experience.known_cases = [
                c for c in card.experience.known_cases if c.title != name
            ]
            card.experience.known_cases.append(
                CaseStudy(
                    title=name,
                    detail=detail,
                    evidence=_evidence_of(item),
                )
            )

        # ── 经历 → experience.timeline ────────────
        for item in by_cat.get("experience", []):
            event = item["title"].strip()
            if not event:
                continue
            detail = (item.get("detail") or "").strip()
            text = f"{event}：{detail}" if detail else event
            ev = _evidence_of(item)
            existing = next(
                (e for e in card.experience.timeline if e.event == text), None
            )
            if existing is not None:
                existing.evidence = ev or existing.evidence
            else:
                card.experience.timeline.append(
                    TimelineEvent(time="", event=text, evidence=ev)
                )

        # ── 长处 / 短处 → intellect.cognitive_* ────
        for cat, field in (
            ("strength", "cognitive_strengths"),
            ("weakness", "cognitive_biases"),
        ):
            bucket = getattr(card.intellect, field)
            for item in by_cat.get(cat, []):
                text = _text_of(item)
                if not text:
                    continue
                bucket.append(text)
            setattr(card.intellect, field, _dedupe_names(bucket))

        # ── 故事梗概 → card.story_synopses ─────────
        for item in by_cat.get(STORY_SYNOPSIS_CATEGORY, []):
            title = item["title"].strip()
            synopsis = (item.get("detail") or "").strip()
            if not title or not synopsis:
                continue
            existing = next((s for s in card.story_synopses if s.title == title), None)
            if existing is not None:
                existing.synopsis = synopsis
                existing.evidence = _evidence_of(item) or existing.evidence
            else:
                card.story_synopses.append(
                    StorySynopsis(
                        title=title,
                        synopsis=synopsis,
                        source=item.get("material_id"),
                        evidence=_evidence_of(item),
                    )
                )

        # ── 人物总纲 → card.profile ───────────────
        #
        # 总纲是**独立段落**，不是第七个维度大类：
        # - 总纲段落：整段替换（它本来就是一段话）
        # - 主线条目：按名 upsert（同名替换，不同名追加）
        overview_items = by_cat.get("profile_overview", [])
        if overview_items:
            text = (overview_items[0].get("detail") or "").strip()
            if text:
                card.profile.overview = text

        for item in by_cat.get("profile_throughline", []):
            title = item["title"].strip()
            chain = (item.get("detail") or "").strip()
            if not title or not chain:
                continue
            # 主线的 detail 里可能带了「（来自 思考习惯、价值观）」「（第 5、8 章）」，
            # 那是写给人看的来源标注：把它们**拆出来**，
            # 再从因果链里去掉——链本身不该带括号注释。
            chain, dims, chapters = _strip_chain_annotations(chain)
            if not chain:
                continue
            existing = next(
                (t for t in card.profile.throughlines if t.title == title), None
            )
            if existing is not None:
                existing.chain = chain
                if dims:
                    existing.dimensions = dims
                if chapters:
                    existing.chapters = chapters
                ev = _evidence_of(item)
                if ev:
                    existing.evidence = ev
            else:
                card.profile.throughlines.append(
                    Throughline(
                        title=title,
                        chain=chain,
                        dimensions=dims,
                        chapters=chapters,
                        evidence=_evidence_of(item),
                    )
                )

        return card

    def build_card(self, character_id: str) -> CharacterCard | None:
        """把抽取结果编译成人物卡草稿。"""
        entry = self.store.get_character(character_id)
        if entry is None:
            return None
        facts = self.store.list_facts(character_id)
        if not facts:
            return None

        works = self.store.list_works(character_id)

        def evs(items: list[ExtractedFact]) -> list[Evidence]:
            out: list[Evidence] = []
            for f in items:
                for e in f.evidence:
                    out.append(
                        Evidence(
                            quote=e.get("quote", ""),
                            source=e.get("source", ""),
                            signal="narrator",
                            strength="canon",
                        )
                    )
            return out

        trait_facts = [f for f in facts if f.category == "trait"]
        case_facts = [f for f in facts if f.category == "case"]
        know_facts = [f for f in facts if f.category == "knowledge"]
        exp_facts = [f for f in facts if f.category == "experience"]
        speech_facts = [f for f in facts if f.category == "speech_habit"]
        behavior_facts = [f for f in facts if f.category == "behavior_habit"]
        think_facts = [f for f in facts if f.category == "thinking_habit"]
        strength_facts = [f for f in facts if f.category == "strength"]
        weakness_facts = [f for f in facts if f.category == "weakness"]
        value_facts = [f for f in facts if f.category == "values"]
        world_facts = [f for f in facts if f.category == "worldview"]
        life_facts = [f for f in facts if f.category == "life_philosophy"]

        traits = [
            Trait(
                name=f.title,
                intensity=0.6,
                note=f.detail or None,
                evidence=evs([f]),
            )
            for f in trait_facts
        ]
        domains = [
            Domain(name=f.title, depth="familiar", evidence=evs([f]))
            for f in know_facts
        ]
        timeline = [
            TimelineEvent(
                time="",
                event=f.title,
                detail=f.detail or "",
                evidence=evs([f]),
            )
            for f in exp_facts
        ]

        # 语言习惯 → expression_style
        speech_habits = [_habit_text(f) for f in speech_facts]
        speech_summary = "；".join(_habit_text(f) for f in speech_facts[:3])

        # 思维习惯 → intellect
        think_habits = [_habit_text(f) for f in think_facts]
        think_summary = "；".join(_habit_text(f) for f in think_facts[:3])

        # 价值观 / 世界观 / 人生观 → worldview
        values_text = _join_facts(value_facts)
        world_text = _join_facts(world_facts)
        life_text = _join_facts(life_facts)
        worldview_evidence = evs(value_facts + world_facts + life_facts)

        # 故事梗概：每份资料一条（梗概是关于作品的，不是关于人物的）
        synopses: list[StorySynopsis] = []
        for f in facts:
            if f.category != STORY_SYNOPSIS_CATEGORY:
                continue
            synopses.append(
                StorySynopsis(
                    title=f.title,
                    synopsis=f.detail,
                    source=f.material_id,
                    evidence=[
                        Evidence(
                            quote=e.get("quote", ""),
                            source=e.get("source", ""),
                            signal="narrator",
                            strength="canon",
                        )
                        for e in f.evidence
                    ],
                )
            )

        summary = "；".join(f"{f.title}：{f.detail}" for f in trait_facts[:3]) or entry.name
        card = CharacterCard(
            meta=CharacterMeta(
                character_id=entry.character_id,
                name=entry.name,
                aliases=list(entry.aliases),
                source_works=[w.title for w in works] or list(entry.source_works),
                author=entry.author,
                snapshot="canon",
                version="1.0",
                distilled_by="hybrid",
                role=entry.role,
                nation=entry.nation,
            ),
            core_traits=CoreTraits(
                summary=summary,
                traits=traits,
                contradictions=[],
            ),
            intellect=Intellect(
                reasoning_style=think_summary or "（待补充）",
                cognitive_strengths=[f.title for f in strength_facts]
                or [f.title for f in know_facts],
                cognitive_biases=[f.title for f in weakness_facts],
                thinking_habits=think_habits,
            ),
            knowledge=Knowledge(domains=domains, notable_ignorance=[]),
            experience=Experience(
                timeline=timeline,
                skills_and_habits=[],
                known_cases=[
                CaseStudy(
                    title=f.title,
                    detail=f.detail or "",
                    evidence=evs([f]),
                )
                for f in case_facts
            ],
            ),
            worldview=Worldview(
                worldview=world_text,
                values=values_text,
                life_philosophy=life_text,
                evidence=worldview_evidence,
            ),
            expression_style=ExpressionStyle(
                tone=speech_summary,
                habits=speech_habits,
            ),
            behavior_style=BehaviorStyle(
                micro_actions=[_habit_text(f) for f in behavior_facts]
            ),
            relationships=[],
            motivations=[],
            speech_examples=[],
            story_synopses=synopses,
            hard_constraints=[],
        )
        return card


# ── 工具 ───────────────────────────────────────────
def _empty_card(name: str) -> CharacterCard:
    """一张空白人物卡。

    契约里几个字段是必填字符串（摘要 / 推理方式 / 三观 / 语气），
    新建时先填上占位值，避免构造失败。
    """
    return CharacterCard(
        meta=CharacterMeta(character_id="", name=name or "未命名人物"),
        core_traits=CoreTraits(summary=""),
        intellect=Intellect(reasoning_style=""),
        knowledge=Knowledge(),
        experience=Experience(),
        worldview=Worldview(worldview="", values="", life_philosophy=""),
        expression_style=ExpressionStyle(tone=""),
        behavior_style=BehaviorStyle(),
    )


def _text_of(item: dict[str, Any]) -> str:
    """一条确认过的抽取内容 → 写入卡片的文本。

    标题 + 详情合成一句；没详情就只留标题。
    """
    title = str(item.get("title") or "").strip()
    detail = str(item.get("detail") or "").strip()
    if not title:
        return ""
    return f"{title}：{detail}" if detail else title


def _evidence_of(item: dict[str, Any]) -> list[Evidence]:
    """一条确认过的抽取内容 → 证据列表。"""
    out: list[Evidence] = []
    for e in item.get("evidence") or []:
        quote = str(e.get("quote") or "").strip()
        if not quote:
            continue
        out.append(
            Evidence(
                quote=quote,
                source=str(e.get("source") or ""),
                signal="narrator",
                strength="canon",
            )
        )
    return out


def _evidence_of_many(items: list[dict[str, Any]]) -> list[Evidence]:
    out: list[Evidence] = []
    for item in items:
        out.extend(_evidence_of(item))
    return out


def _slug(name: str) -> str:
    """中文名保留原字，英文转小写下划线；加随机后缀避免同名冲突。"""
    import uuid

    base = re.sub(r"[^\w一-鿿]+", "_", name.strip().lower()).strip("_") or "character"
    return f"{base}_{uuid.uuid4().hex[:6]}"


def _work_id(character_id: str, title: str) -> str:
    import uuid

    base = re.sub(r"[^\w一-鿿]+", "_", title.strip().lower()).strip("_") or "work"
    return f"{character_id}__{base}_{uuid.uuid4().hex[:6]}"


# ── 合并维度 ─────────────────────────────────────
# (key, 显示名, 大类)
#
# 「三观」是一个大类，但卡上是三个独立字段，
# 所以拆成三条细粒度维度（世界观 / 价值观 / 人生观）。
# 合并维度：(key, 显示名, 大类, 内容范围提示, 对应模型输出字段)
MERGE_DIMENSIONS: tuple[tuple[str, str, str, str, str], ...] = (
    ("trait", "性格", "性格", "性情、气质、脾气、癖好、待人态度", "traits"),
    ("trait_summary", "性格摘要", "性格", "一到两句概括性格", "trait_summary"),
    (
        "behavior_habit",
        "行为习惯",
        "行为习惯",
        "反复出现的动作、待人方式、压力下的反应",
        "behavior_habits",
    ),
    (
        "thinking_habit",
        "思考习惯",
        "思考习惯",
        "怎么思考问题、怎么下判断、关注什么",
        "thinking_habits",
    ),
    ("reasoning_style", "推理方式", "思考习惯", "推理方式与风格", "reasoning_style"),
    (
        "speech_habit",
        "表达习惯",
        "表达习惯",
        "语气、措辞、句式、口头禅、称呼方式",
        "expression_habits",
    ),
    ("sentence_style", "句式", "表达习惯", "句子怎么组织、句式特点", "sentence_style"),
    ("catchphrase", "口头禅", "表达习惯", "反复出现的固定说法", "catchphrases"),
    ("address_habit", "称呼方式", "表达习惯", "对不同对象怎么称呼", "address_habits"),
    ("vocabulary", "用词", "表达习惯", "惯用词汇与措辞倾向", "vocabulary"),
    ("tone", "语气", "表达习惯", "整体说话语气", "tone"),
    (
        "experience",
        "经历",
        "经历",
        "经历过的事、事件、处境变化、重要转折",
        "timeline",
    ),
    (
        "case",
        "经验",
        "经验",
        "处理过的具体事务、办成或办砸的事、能拿出来说的本事",
        "known_cases",
    ),
    (
        "strength",
        "长处",
        "长处",
        "确实具备、在故事里用出来过的本事与优点",
        "strengths",
    ),
    (
        "weakness",
        "短处",
        "短处",
        "确实存在的局限、弱点、盲区、会造成后果的倾向",
        "weaknesses",
    ),
    ("worldview", "世界观", "三观", "怎么看这个世界、怎么看天地人伦道理", "worldview"),
    (
        "values",
        "价值观",
        "三观",
        "看重什么、相信什么、秉持什么原则、底线在哪",
        "values",
    ),
    (
        "life_philosophy",
        "人生观",
        "三观",
        "怎么看待生死与命运、打算怎么过一生",
        "life_philosophy",
    ),
    (
        "relation",
        "关系",
        "关系",
        "稳定的人物关系：和谁、什么关系、从哪一章起、怎么变成现在这样",
        "relations",
    ),
    (
        "profile_overview",
        "人物总纲",
        "总纲",
        "对这个人物整体的判断：他是什么样的人、行事逻辑是什么",
        "overview",
    ),
    (
        "profile_throughline",
        "行事主线",
        "总纲",
        "跨维度的因果链：他因此会怎么做",
        "throughlines",
    ),
)

# 大类 → 该类包含的维度 key（决定页面上「修改前 / 修改后」怎么分组展示）
MERGE_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("性格", ("trait", "trait_summary")),
    ("行为习惯", ("behavior_habit",)),
    ("思考习惯", ("thinking_habit", "reasoning_style")),
    (
        "表达习惯",
        (
            "speech_habit",
            "sentence_style",
            "catchphrase",
            "address_habit",
            "vocabulary",
            "tone",
        ),
    ),
    ("经历", ("experience",)),
    ("经验", ("case",)),
    ("长处", ("strength",)),
    ("短处", ("weakness",)),
    ("关系", ("relation",)),
    ("三观", ("worldview", "values", "life_philosophy")),
    ("总纲", ("profile_overview", "profile_throughline")),
)

# 抽取事实的类别 → 合并维度 key
_FACT_TO_DIM: dict[str, str] = {
    "trait": "trait",
    "behavior_habit": "behavior_habit",
    "thinking_habit": "thinking_habit",
    "speech_habit": "speech_habit",
    "experience": "experience",
    "case": "case",
    "strength": "strength",
    "weakness": "weakness",
    "worldview": "worldview",
    "values": "values",
    "life_philosophy": "life_philosophy",
    "profile_overview": "profile_overview",
    "profile_throughline": "profile_throughline",
}


def _labelled(label: str, text: str | None) -> list[str]:
    """整段文字型内容 → 「标签：内容」。

    加标签是为了让「修改前 / 修改后」能按条目对上号——
    不然一整段文字没法判断是新增还是改写。
    """
    if not text:
        return []
    # 字段里若有多行（历史合并留下的元信息 / 占位行），压成人提示里的
    # 一行，否则「现有内容」的列表解析会在第一行之后断掉。
    text = re.sub(r"\s*\n\s*", "；", text.strip())
    return [f"{label}：{text}"]


#: 扫描聚合会给每个观察项加「（复现于 N 章）」——
#: 那是**统计信息**，不是人物特征，不能进人物卡。
_RECURENCE_RE = re.compile(r"（复现于[^）]*章）")


def _clean_detail(text: str | None) -> str:
    """去掉过程性标注（复现章数），只留内容本身。"""
    return _RECURENCE_RE.sub("", text or "").strip()


_META_VIEW_RE = re.compile(r"由《[^》]+》相关原文片段归纳得出")


def _collapse_viewpoint(text: str | None, label: str) -> str:
    """把三观字段收敛成一段话，去掉元信息和「X：X的说明」占位。

    library 通道会产出「某某的世界观：由《某书》原文片段归纳得出」这类事实，
    那是**出处说明**，不是世界观本身；逐章归纳又常留下
    「表象之下必有真相：表象之下必有真相的说明」这种占位标题。
    两者都不能当成一条独立的三观结论留在卡上。
    """
    if not text:
        return ""
    parts: list[str] = []
    for line in str(text).splitlines():
        line = line.strip()
        if not line or _META_VIEW_RE.search(line):
            continue
        line = re.sub(rf"^{re.escape(label)}：", "", line)
        for part in re.split(r"[；;]", line):
            part = part.strip().strip("。")
            if not part:
                continue
            if "：" in part:
                head, detail = part.split("：", 1)
                head, detail = head.strip(), detail.strip()
                if detail == head or detail == f"{head}的说明":
                    part = head  # 只有标题的占位：留标题，丢掉「的说明」
                elif detail.startswith(head):
                    part = detail
            if part.endswith("的说明"):
                part = part[: -len("的说明")].strip()
            if part and part not in parts:
                parts.append(part)
    if not parts:
        return ""
    tail = "" if parts[-1].endswith(("。", "！", "？")) else "。"
    return "；".join(parts) + tail


def _strip_chain_annotations(chain: str) -> tuple[str, list[str], list[int]]:
    """从因果链里拆出「（来自 …）」与「（第 … 章）」标注。

    返回 ``(干净的因果链, 维度列表, 章号列表)``。
    括号注释是写给人看的来源标注，链本身不该带着它们。
    """
    dims: list[str] = []
    chapters: list[int] = []
    m = re.search(r"（来自([^）]*)）", chain)
    if m:
        dims = [d.strip() for d in m.group(1).split("、") if d.strip()]
        chain = (chain[: m.start()] + chain[m.end() :]).strip()
    m = re.search(r"（第([^）]*?)章）", chain)
    if m:
        chapters = [int(x) for x in re.findall(r"\d+", m.group(1))]
        chain = (chain[: m.start()] + chain[m.end() :]).strip()
    chain = re.sub(r"（来自[^）]*）", "", chain).strip()
    chain = re.sub(r"（第[^）]*章）", "", chain).strip()
    chain = _RECURENCE_RE.sub("", chain).strip()
    return chain, dims, chapters


def _merge_throughlines(
    existing: list[Throughline],
    items: list[_MergedEntry],
    facts: list[ExtractedFact],
) -> list[Throughline] | None:
    """模型合并后的行事主线 → :class:`Throughline` 列表。

    模型只返回 name + detail（因果链），维度和证据得从旧卡与抽取事实里补：

    - 同名主线**沿用旧对象**——dimensions / evidence 直接保住；
    - 新主线从本次抽取的 ``profile_throughline`` 事实里找证据。

    ``items`` 为空时返回 ``None``，表示「模型没给这一栏」，
    调用方据此退回老的按名 upsert 路径。
    """
    if not items:
        return None
    by_title = {t.title: t for t in existing}
    fact_by_title = {
        f.title: f for f in facts if f.category == "profile_throughline"
    }
    out: list[Throughline] = []
    seen: dict[str, Throughline] = {}
    for item in items:
        title = (item.name or "").strip()
        chain, dims, chapters = _strip_chain_annotations(
            (item.detail or "").strip()
        )
        if not title or not chain:
            continue
        line = seen.get(title)
        if line is None:
            # 同名主线沿用旧对象——dimensions / evidence 直接保住；
            # 新主线从本次抽取的事实里补证据。
            line = by_title.get(title) or Throughline(
                title=title,
                dimensions=dims,
                chapters=chapters,
                evidence=_fact_evidence(fact_by_title.get(title)),
            )
            seen[title] = line
            out.append(line)
        line.chain = chain
        if chapters:
            line.chapters = chapters
    return out


def _card_by_dimension(card: CharacterCard) -> dict[str, list[str]]:
    """把人物卡现状按维度摊平成「条目文本」列表。

    这里要摊得**全**——页面上「修改前」那一栏展示的就是这份内容，
    漏掉一项，用户就看不到人物卡原本还有什么。
    """
    out: dict[str, list[str]] = {
        "trait": [
            f"{t.name}：{t.note}" if t.note else t.name
            for t in card.core_traits.traits
        ],
        "trait_summary": _labelled("性格摘要", card.core_traits.summary),
        "behavior_habit": list(card.behavior_style.micro_actions),
        "thinking_habit": list(card.intellect.thinking_habits),
        "reasoning_style": _labelled("推理方式", card.intellect.reasoning_style),
        "speech_habit": list(card.expression_style.habits),
        "sentence_style": _labelled("句式", card.expression_style.sentence_style),
        "catchphrase": list(card.expression_style.catchphrases),
        "address_habit": [
            f"对{k} → {v}" for k, v in card.expression_style.address_habits.items()
        ],
        "vocabulary": _labelled("用词", card.expression_style.vocabulary),
        "tone": _labelled("语气", card.expression_style.tone),
        # 「修改前」那一栏要展示**完整内容**——
        # 只有标题的话用户看不出人物卡原本还有什么。
        "experience": [
            f"{e.event}：{e.detail}" if e.detail else e.event
            for e in card.experience.timeline
        ],
        "case": [
            f"{c.title}：{c.detail}" if c.detail else c.title
            for c in card.experience.known_cases
        ],
        "strength": list(card.intellect.cognitive_strengths),
        "weakness": list(card.intellect.cognitive_biases),
        "relation": [
            (
                f"{r.target}：{r.relation}"
                + (f"（第 {r.since_chapter} 章起）" if r.since_chapter else "")
            )
            for r in card.relationships
        ],
        "worldview": _labelled("世界观", card.worldview.worldview),
        "values": _labelled("价值观", card.worldview.values),
        "life_philosophy": _labelled("人生观", card.worldview.life_philosophy),
        # 总纲不是第七个维度大类，但也要进「修改前 / 修改后」——
        # 否则保存时它被改写，用户在对比面板里却看不到。
        "profile_overview": _labelled("人物总纲", card.profile.overview),
        "profile_throughline": [
            f"{t.title}：{t.chain}" if t.chain else t.title
            for t in card.profile.throughlines
        ],
    }
    # 复现章数之类的统计标注不进归纳素材——模型会把它们抄进人物卡。
    for key, values in out.items():
        out[key] = [_clean_detail(v) for v in values]
    return out


def _facts_by_dimension(facts: list[ExtractedFact]) -> dict[str, list[str]]:
    """把抽取事实按维度摊平成「标题：展开」列表。"""
    out: dict[str, list[str]] = {}
    for f in facts:
        key = _FACT_TO_DIM.get(f.category)
        if not key:
            continue
        out.setdefault(key, []).append(_habit_text(f))
    return out


def _render_list(items: list[str]) -> str:
    if not items:
        return "（无）"
    return "\n".join(f"- {i}" for i in items)


def _fact_evidence(fact: ExtractedFact | None) -> list[Evidence]:
    """抽取事实 → 证据列表。"""
    if fact is None:
        return []
    return [
        Evidence(
            quote=e.get("quote", ""),
            source=e.get("source", ""),
            signal="narrator",
            strength="canon",
        )
        for e in fact.evidence
    ]


_CHAPTER_MARK_RE = re.compile(r"（第\s*\d+\s*章起）")


def _strip_chapter_annotation(text: str) -> str:
    """去掉「（第 N 章起）」——章节是结构字段，不该写进关系描述。"""
    return _CHAPTER_MARK_RE.sub("", text or "").strip()


def _strip_origin_marker(name: str) -> str:
    """归纳提示里的「[原有] / [本次并入]」是来源标记，不是条目标题。"""
    return (name or "").replace("[原有]", "").replace("[本次并入]", "").strip()


def _evidence_from_sources(
    item: _MergedEntry,
    fallback_key: str,
    existing_by_name: dict[str, Any],
    fact_by_name: dict[str, ExtractedFact],
) -> list[Evidence]:
    """归纳后的条目可能改了标题——按 `sources` 把旧条目的依据带过来。

    第二步把多条观察归并成一条概括结论，标题往往是新拟的；
    不按 sources 回填，这条结论就会变成「没有原文依据的空话」。
    """
    out: list[Evidence] = []
    seen: set[str] = set()
    keys = [_strip_origin_marker(k) for k in [*(item.sources or []), fallback_key]]
    for key in keys:
        old = existing_by_name.get(key)
        if old is not None:
            for e in getattr(old, "evidence", []) or []:
                quote = getattr(e, "quote", "")
                if quote and quote not in seen:
                    seen.add(quote)
                    out.append(e)
        for e in _fact_evidence(fact_by_name.get(key)):
            if e.quote and e.quote not in seen:
                seen.add(e.quote)
                out.append(e)
    return out[:3]


def _merged_texts(items: list[_MergedEntry], existing: list[str]) -> list[str]:
    """合并后的文本条目列表。

    现有条目用「标题：展开」的形式；模型返回的 detail 非空时也用同样形式，
    这样前后对比才是一一对应的。
    """
    out: list[str] = []
    for item in items or []:
        if item.detail:
            out.append(f"{item.name}：{item.detail}")
        else:
            out.append(item.name)
    return out or list(existing)


def _merged_cases(
    items: list[_MergedEntry],
    existing: list[CaseStudy],
    fact_by_title: dict[str, ExtractedFact] | None = None,
) -> list[CaseStudy]:
    """合并后的「经验」条目。

    模型只给 name + detail，**证据不在模型输出里**——
    按标题（或归纳条目给出的 sources）从现有条目里把依据捞回来。
    """
    by_title = {c.title: c for c in existing}
    out: list[CaseStudy] = []
    for item in items or []:
        name = _clean_detail(_strip_origin_marker(item.name)).strip()
        if not name:
            continue
        ev = _evidence_from_sources(
            item, item.name, by_title, fact_by_title or {}
        )
        out.append(
            CaseStudy(
                title=name,
                detail=_clean_detail(item.detail),
                evidence=ev or (list(by_title[name].evidence) if name in by_title else []),
            )
        )
    return out or list(existing)


#: library 通道抽「案例」时会产出一条元信息：
#: 「典型案例：由《X》相关原文片段归纳得出。」
#: 它不是新案例，只是对同书那条案例的说明——直接并进卡片就成了重复条目。
_META_CASE_RE = re.compile(r"由《([^》]+)》相关原文片段归纳得出")
_BOOK_RE = re.compile(r"《([^》]+)》")


def _collapse_templated_cases(cases: list[CaseStudy]) -> list[CaseStudy]:
    """把「《书名》是他亲手办下的案子」这类套模板的条目归并成一条。

    人物卡里常有一串只有书名不同的案例（福尔摩斯 / 波洛的示例卡就是如此），
    再并进一条「典型案例：由《某书》原文归纳得出」的元信息。
    输出的是**一条**案例，书名合并进 detail，原文依据全部保留。
    """
    groups: dict[str, list[CaseStudy]] = {}
    meta: list[tuple[str, CaseStudy]] = []
    plain: list[CaseStudy] = []
    for case in cases:
        detail = case.detail or ""
        m = _META_CASE_RE.search(detail)
        if m and "案例" in (case.title or ""):
            meta.append((m.group(1), case))
            continue
        if "《" not in detail:
            plain.append(case)
            continue
        template = _BOOK_RE.sub("《书》", detail)
        groups.setdefault(template, []).append(case)

    out: list[CaseStudy] = list(plain)
    consumed: set[str] = set()
    for template, items in groups.items():
        if len(items) < 2:
            out.extend(items)
            continue
        books: list[str] = []
        evidence: list[Evidence] = []
        for case in items:
            for book in _BOOK_RE.findall(case.detail or ""):
                if book not in books:
                    books.append(book)
                consumed.add(book)
            for e in case.evidence:
                if not any(x.quote == e.quote for x in evidence):
                    evidence.append(e)
        title = template.replace("《书》", "").strip("。 ")
        title = title.removeprefix("是").strip() or "典型案例"
        out.append(
            CaseStudy(title=title, detail="、".join(books), evidence=evidence)
        )
    # 元信息里的书已经被归并条目收下 → 不再单独占一行
    out.extend(case for book, case in meta if book not in consumed)
    return out


def _name_key(text: str) -> str:
    """条目的「名字」部分：长短处可能带「：说明」，比较时只看冒号前。"""
    return (text or "").split("：", 1)[0].strip()


def _dedupe_names(items: list[str] | None) -> list[str]:
    """按名字去重；同名保留信息最全的那条。

    合并时「善于观察」与「善于观察：说明」会同时出现——
    它们是同一条长处，只是来源不同（卡上原有 / 本次抽取）。
    """
    out: list[str] = []
    index: dict[str, int] = {}
    for raw in items or []:
        text = (raw or "").strip()
        if not text:
            continue
        key = _name_key(text)
        if key in index:
            if len(text) > len(out[index[key]]):
                out[index[key]] = text
            continue
        index[key] = len(out)
        out.append(text)
    return out


def _merged_names(items: list[str], existing: list[str]) -> list[str]:
    """合并后的纯名称列表（口头禅这类没有展开说明的）。"""
    out = [i.strip() for i in (items or []) if i and i.strip()]
    return out or list(existing)


# 文本型维度：整段文字，不是一条条
TEXT_DIMENSIONS: frozenset[str] = frozenset(
    {
        "trait_summary",
        "reasoning_style",
        "sentence_style",
        "vocabulary",
        "tone",
        "worldview",
        "values",
        "life_philosophy",
    }
)


def _entry_key(text: str) -> str:
    """条目标题——「标题：展开」取「标题」。

    比对增删要按**标题**而不是整行文本：
    否则「斑点带子案」被扩写成「斑点带子案：推断出一条蛇」时，
    会被误判成「删了一条 + 加了一条」，而不是「改写了一条」。
    """
    if "：" in text:
        return text.split("：", 1)[0].strip()
    return text.strip()


def _same_entry(a: str, b: str) -> bool:
    """两个条目标题是不是同一件事。

    除了完全相同，还包括「一个是另一个的前缀」——
    模型把「在 laboratory 中苦修化学，曾有过当职业化学家的念头」
    缩写成「在 laboratory 中苦修化学」时，
    说的是同一件事被改写了，不是「删一条 + 加一条」。
    """
    if a == b:
        return True
    short, long_ = (a, b) if len(a) <= len(b) else (b, a)
    if not short:
        return False
    # 差得太多就不是同一件事——避免把无关条目配成一对
    return long_.startswith(short) and len(long_) - len(short) <= 20


def _pair_overlap(
    added: list[str], removed: list[str]
) -> tuple[list[str], list[str], list[str]]:
    """把「其实是同一件事被改写」的配对从新增/去掉里拿出来。

    返回 ``(新增, 去掉, 改写)``。
    """
    modified: list[str] = []
    paired: set[str] = set()
    rest_added: list[str] = []
    for a in added:
        match = next(
            (r for r in removed if r not in paired and _same_entry(a, r)), None
        )
        if match is None:
            rest_added.append(a)
            continue
        paired.add(match)
        modified.append(a)
    rest_removed = [r for r in removed if r not in paired]
    return rest_added, rest_removed, modified


def _diff_by_dimension(
    before: CharacterCard, after: CharacterCard
) -> list[DimensionDiff]:
    """算出各大类「修改前 / 修改后 / 新增 / 去掉 / 改写」。

    按**大类**（性格 / 思考习惯 / 表达习惯 / 经历 / 经验 / 三观 / 总纲）出结果——
    用户看的就是这七栏，每一栏的「修改前」要列全该栏原本的全部内容。
    """
    old = _card_by_dimension(before)
    new = _card_by_dimension(after)
    diffs: list[DimensionDiff] = []
    for group, keys in MERGE_GROUPS:
        before_items: list[str] = []
        after_items: list[str] = []
        added: list[str] = []
        removed: list[str] = []
        modified: list[str] = []
        changed = False
        for key in keys:
            b = old.get(key) or []
            a = new.get(key) or []
            before_items.extend(b)
            after_items.extend(a)
            if b == a:
                continue
            changed = True
            b_map = {_entry_key(i): i for i in b}
            a_map = {_entry_key(i): i for i in a}
            group_added = [k for k in a_map if k not in b_map]
            group_removed = [k for k in b_map if k not in a_map]
            group_modified = [
                k for k in a_map if k in b_map and a_map[k] != b_map[k]
            ]
            # 同一件事被改写（模型可能只改了措辞的长短），不该算成删+增
            group_added, group_removed, overlap = _pair_overlap(
                group_added, group_removed
            )
            added.extend(group_added)
            removed.extend(group_removed)
            modified.extend(group_modified)
            modified.extend(overlap)
        if not changed:
            continue
        diffs.append(
            DimensionDiff(
                dimension=group,
                group=group,
                label=group,
                before=before_items,
                after=after_items,
                added=added,
                removed=removed,
                modified=modified,
            )
        )
    return diffs


def _fact_id(character_id: str, category: str, title: str, source_kind: str = "work") -> str:
    import hashlib

    digest = hashlib.sha1(
        f"{source_kind}:{category}:{title}".encode("utf-8")
    ).hexdigest()[:10]
    return f"{character_id}__{source_kind}__{category}__{digest}"


def _material_of(item: "_ExtractedItem", hits: list[ChunkHit]) -> str | None:
    """这条事实出自哪份资料？

    按 evidence 的 source（作品名）去匹配召回片段，
    匹配不上就退回第一条命中——总比留空强。
    """
    for ev in getattr(item, "evidence", None) or []:
        for h in hits:
            if h.work_title and ev.source and h.work_title in ev.source:
                return h.material_id
    return hits[0].material_id if hits else None


def _habit_text(fact: ExtractedFact) -> str:
    """习惯类事实的文本形式（标题 + 展开）。

    「（复现于 N 章）」是聚合的统计标注，交给模型只会让它被抄进人物卡，
    所以在进入提示词之前就去掉。
    """
    detail = _clean_detail(fact.detail)
    if detail:
        return f"{fact.title}：{detail}"
    return fact.title


def _join_facts(facts: list[ExtractedFact], limit: int = 4) -> str:
    """把一组事实拼成一段文字（世界观 / 价值观 / 人生观都是单字符串字段）。

    这三段会**直接进运行时 prompt**，所以只取前 ``limit`` 条——
    剩下的不丢，全在 ``worldview.evidence`` 里。
    """
    return "；".join(_habit_text(f) for f in facts[:limit])


def _sample_evenly(chunks: list[Any], limit: int) -> list[Any]:
    """从分块里均匀取样。

    抽故事梗概要的是**全书的走向**——
    只取最相关的几段会看不到结局，开头几段又看不到中段。
    所以这里按位置均匀取：开头、中间、结尾都要有。
    """
    if limit <= 0 or not chunks:
        return []
    if len(chunks) <= limit:
        return list(chunks)
    step = (len(chunks) - 1) / (limit - 1) if limit > 1 else 0
    picked: list[Any] = []
    seen: set[int] = set()
    for i in range(limit):
        idx = round(i * step)
        if idx not in seen:
            seen.add(idx)
            picked.append(chunks[idx])
    return picked


# ── 说话人归属：三态判定 ──────────────────────────
#
# 为什么要三态：``find_quote_owner`` 把「是他说的」和「查不出来」
# 都返回 None。对「表达习惯」「三观」这类**必须是他本人在说**的维度，
# 把「查不出来」当成「是他」，就是张冠李戴的入口。

_QUOTE_SPAN = re.compile(r"“([^”]{1,400})”")


def _dialogue_quotes(corpus: str) -> list[tuple[int, int, str]]:
    """语料里所有被中文引号包住的台词 ``[(start, end, 引文)]``。"""
    return [(m.start(), m.end(), m.group(1)) for m in _QUOTE_SPAN.finditer(corpus)]


def _quote_is_dialogue(corpus: str, quote: str) -> bool:
    """这条引文在原文里是不是**台词**（被引号包着）。

    模型引用时常把外层的引号去掉，所以不能只看引文有没有引号，
    要看它在原文里的**位置**是不是落在某对引号之间。
    """
    # 「台词」= 引文的**起点**就在一个开引号后面。
    #
    # 这一条很关键：模型常把「旁白 + 台词」整段抄下来，例如
    #   福尔摩斯晚年退居乡间养蜂，对人说：“我这辈子只信两样东西……”
    # 这种引文的主体是**旁白**，旁白里已经点名了是谁在说；
    # 如果当成纯台词去要求「确认说话人」，反而会把好证据判死。
    #
    # 反过来，旁白里点名的是别人时（“鲍克先生问道：”），
    # 走叙述文字那条路照样会被拦下——因为它没写到本人。
    stripped = quote.lstrip()
    if stripped[:1] in ("“", "「"):
        return True
    idx = corpus.find(quote)
    if idx <= 0:
        return False
    return corpus[idx - 1] in ("“", "「")


def _mentions_target(corpus: str, quote: str, aliases: list[str]) -> bool:
    """叙述文字里，引文附近有没有提到目标人物。"""
    if not aliases:
        return True
    idx = corpus.find(quote)
    window = corpus[max(0, idx - _MENTION_WINDOW) : idx + len(quote) + _MENTION_WINDOW]
    return any(a in window for a in aliases)


#: 引文末尾允许出现的收束符号。
_END_MARKS = "。！？…?!"


def _quote_complete(quote: str) -> tuple[bool, str]:
    """这条引文是不是一句**完整**的话？

    模型被要求「引文可截短到一句」，实际经常只截半个短语：

        「不，」          ← 半句
        「这就是，」      ← 半句
        「那是无关紧要的。」  ← 完整

    半句话没有信息量：用户核验不了，模型也没法据此判断。
    """
    text = (quote or "").strip().strip("“”「」‘’\"'")
    if len(text) < 6:
        return (False, "引文太短，说明不了什么")
    if text and text[-1] not in _END_MARKS:
        return (False, "引文是半句话")
    return (True, "")


def _evidence_attribution_ok(
    corpus: str,
    quote: str,
    aliases: list[str],
    category: str,
) -> tuple[bool, str]:
    """这条证据的**归属**站不站得住？返回 ``(是否接受, 拒绝原因)``。

    分两种证据形态：

    - **台词**（被引号包着）：说明他说了什么。
      * 三观 / 表达习惯 / 思考习惯 → 必须是**本人**说的（``target``）。
        查不出来也不行——宁可少一条，不能把别人的话安到他头上。
      * 其余维度 → 只要不是**明确属于别人**就行。
    - **叙述文字**：附近的窗口里得提到本人。

    这把关是**代码级硬门槛**，不靠模型自觉。
    """
    if _quote_is_dialogue(corpus, quote):
        status, name = attribute_quote(corpus, quote, aliases)
        if status == "other":
            return (False, f"这句是{name}说的，不是本人说的")
        if status == "unknown":
            # **所有**维度的台词证据都要求能确认是本人说的。
            #
            # 一开始只对三观/表达习惯/思考习惯这么严，
            # 但实测「性格」维度照样把无法确认的台词当证据——
            # 「也许这个更合乎你的口味。」到底是不是他说的，谁也说不清。
            # 证据要么能追溯，要么不要。
            return (False, "无法确认这句是本人说的")
        return (True, "")
    if not _mentions_target(corpus, quote, aliases):
        return (False, "这段叙述里没有写到本人")
    return (True, "")


def _speaker_hints(hits: list[Any], aliases: list[str], limit: int = 8) -> str:
    """把**能确认说话人**的台词列给模型看。

    模型看不到说话人时，会把它读起来最像主角的那句算给主角。
    直接把已确认的归属摆在眼前，比让它猜准得多。
    """
    mine: list[str] = []
    others: list[str] = []
    for hit in hits:
        for _start, _end, inner in _dialogue_quotes(hit.text):
            status, name = attribute_quote(hit.text, inner, aliases)
            line = "「" + inner.strip()[:48] + "」"
            if status == "target":
                if len(mine) < limit and line not in mine:
                    mine.append(line)
            elif status == "other":
                if len(others) < limit:
                    others.append(f"{line}——{name}")
    if not mine and not others:
        return ""
    parts = ["【本片段里能确认的说话人】"]
    if mine:
        parts.append("· 本人说的：" + "、".join(mine))
    if others:
        parts.append("· **不是**本人说的：" + "；".join(others))
    return "\n".join(parts) + "\n\n"


def _quote_in(quote: str, corpus: str) -> bool:
    """引用是否在原文中逐字出现（忽略空白差异）。"""
    if not quote or not quote.strip():
        return False
    norm_quote = re.sub(r"\s+", "", quote)
    norm_corpus = re.sub(r"\s+", "", corpus)
    return norm_quote in norm_corpus
