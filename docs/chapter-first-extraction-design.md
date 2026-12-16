# 人物特性提取：章节优先架构设计

> **实现状态：已落地，当前 Web 默认扫描链路（IS-14 / FS-17）。**
> 后文第 12 节保留的是最初的分步计划清单（勾选框未回填），实际已完成并有回归测试。
> 后续新增：书级分章摘要 / 总体故事流程（同一 FS-17 存储）与人物关系图谱（FS-18）。
>
> 目标：把「提取人物特性」的代码**重新写一遍**，
> 改成**以章节为单位**的一次性抽取，再跨章聚合。
>
> 核心转变：
>
> ```
> 旧：场景 → 事件账本（扁平）→ 拼接故事线 → 全局分维度归纳（8 次）→ 总纲
> 新：场景 → 章级人物档案（每章 1 次，产出全部维度）→ 标题归并（模型只提议同义）→ 跨章聚合（门槛由规则判定）→ 总纲
> ```
>
> 本文档给出**数据库设计 / 架构设计 / 代码模块设计**三部分，
> 每一处都标注了对应的文件位置与约束来源。

---

## 目录

1. [为什么要重写](#1-为什么要重写)
2. [总体架构](#2-总体架构)
3. [数据库设计](#3-数据库设计)
4. [代码模块设计](#4-代码模块设计)
5. [关键流程时序](#5-关键流程时序)
6. [提示词设计](#6-提示词设计)
7. [校验规则](#7-校验规则)
8. [跨章聚合规则](#8-跨章聚合规则)
9. [与现有链路的差异](#9-与现有链路的差异)
10. [成本对比](#10-成本对比)
11. [风险与对策](#11-风险与对策)
12. [实施路线](#12-实施路线)

---

## 1. 为什么要重写

### 1.1 旧链路的三个结构性问题

现有实现（FS-16 / BU-16 / IS-13）的形状是**事件优先**：

```
①场景树 → ②出场索引 → ③事件账本(每5场景一批) → ③.5章级摘要(拼接故事线)
       → ④分维度归纳(8次全局) → ④.5人物总纲 → ⑤覆盖度报告
```

| 问题 | 表现 | 根因 |
|---|---|---|
| **维度之间互相看不见** | 「表达习惯」和「思考习惯」分别由 8 次独立调用产出，模型看不到对方 | 全局归纳每次只看一个维度 |
| **三观被切成了碎片** | 三观吃的是**孤立的 `belief` 事件**（「一次只应该前进一步」这一句），没有故事上下文 | 事件账本把叙述压成了原子事件 |
| **「稳定特质」靠模型判断** | 门槛写在提示词里（「至少两个不同场景」），模型是否真读了 N 个场景，代码验证不了 | 归纳是黑盒 |

### 1.2 新形状：章节优先

用户要的形状是**以章节为单位**：

```
在每个章节：
  ├─ 所选人物所在的故事线
  ├─ 所选人物的语言习惯 / 思考方式 / 行为习惯
  └─ 所选人物的三观（从故事线 + 语言 + 行为中总结）
```

这个形状好在哪：

| 好处 | 说明 |
|---|---|
| **维度之间能互相看见** | 一次调用里，语言习惯和思考方式在同一上下文被看到；三观能从「故事线 + 语言 + 行为」综合出来，而不是只盯几��孤立台词 |
| **上下文完整** | 一章有起承转合，是叙事的最小完整单元。事件是碎的，章节不是 |
| **「稳定」变成可判定的规则** | 跨章聚合是 SQL `GROUP BY`，「至少 N 章复现」由代码判定，不靠模型自觉 |
| **缓存粒度天然对齐** | 改第 5 章 → 只重跑第 5 章。现有链路的缓存是「场景批次」，与人的心智模型不对齐 |
| **调用数减半** | 58 → 33（见 §10），且**可并行**（各章互不依赖），现有链路必须串行 |

### 1.3 三观为什么必须在这一层

三观（价值观 / 世界观 / 人生观）是最容易出问题的维度——
它们吃相近素材，很容易产出三条几乎一样的结论，只能靠事后去重收拾，
而去重会**随机清空某一维度**（「世界观 0 条」）。

新设计把三观放到**有故事上下文**的地方：

```
「他拒绝了两万美元的委托」              ← 行为（story_line 里有）
「'也许如此''完全有可能'」              ← 语言（同一章里说的）
「一个用小动作试探别人的人」            ← 行为习惯
        ↓ 三者在同一上下文里被看到
「他凭自己的判断取舍，不为好处破例」    ← 三观
```

这比「从 5 条孤立的 belief 里猜人生观」可靠得多。

---

## 2. 总体架构

### 2.1 分层

遵守 `tests/test_architecture.py` 的分层约束
（BU 只能依赖 FS 契约层 / FS 不得反向依赖 BU / web 只走 IS 层）：

```
┌─────────────────────────────────────────────────────────┐
│ WEB    web/server.py                                     │
│        只依赖 IS 层；SSE 推章级进度                      │
└───────────────────────┬─────────────────────────────────┘
                        │
┌───────────────────────▼─────────────────────────────────┐
│ IS-14  core/integration/chapter_profile.py    ★新增      │
│        编排：起任务 → 逐章调用 → 聚合 → 落事实 → SSE     │
└───────────────────────┬─────────────────────────────────┘
                        │
        ┌───────────────┴───────────────┐
        │                               │
┌───────▼────────────────────┐  ┌───────▼──────────────────────┐
│ BU-17 core/bu/chapter_profile/   │  │ FS-16 core/fs/scan_store/   │
│  ★新增                            │  │  场景树 / 出场索引（复用）  │
│  章级抽取器 + 校验器 + 跨章聚合    │  │  事件账本（降级为可选）      │
└───────┬────────────────────┘  └───────┬──────────────────────┘
        │                               │
        │ 只依赖 FS 契约层              │
┌───────▼────────────────────┐  ┌───────▼──────────────────────┐
│ FS-06 core/fs/structured_output/  │  │ FS-17 core/fs/chapter_profile_store/ │
│  契约层（生成 + schema 校验）      │  │  ★新增：章级档案存储       │
└──────────────────────────────────┘  └───────┬──────────────────────┘
                                                 │
                                    ┌────────────▼─────────────┐
                                    │ FS-15 core/fs/database/  │
                                    │  唯一连接 / 表登记簿      │
                                    │  （跨模块事务）           │
                                    └──────────────────────────┘
```

**新增两个模块 + 一个 IS 层**：

| 模块 | 代号 | 层 | 职责 |
|---|---|---|---|
| `core/fs/chapter_profile_store/` | **FS-17** | FS | 章级档案与观察项的存储 |
| `core/bu/chapter_profile/` | **BU-17** | BU | 章级抽取、校验、跨章聚合 |
| `core/integration/chapter_profile.py` | **IS-14** | IS | 编排、进度、落事实 |
| `core/fs/relation_store/` | **FS-18** | FS | 章级关系观察与关系状态区间 |
| `core/bu/relation_graph/` | **BU-18** | BU | 关系状态聚合（门槛由代码判定） |
| `core/integration/relations.py` | **IS-15** | IS | 图快照 / 历史 / 重建 |

**复用不重写**：

| 复用 | 位置 | 为什么能复用 |
|---|---|---|
| 场景切分 | `core/bu/character_scan/scene_segmenter.py` | 纯规则，与抽取方式无关 |
| 出场索引 + 说话人归属 | `core/bu/character_scan/presence_index.py` | 提供「这句话是谁说的」的核对基准 |
| 数据库设施 | `core/fs/database/` | 唯一连接、跨模块事务、迁移顺序 |
| 事实通道 | `material_facts`（`source_kind='scan'`） | 人物卡编译、合并预览、人工确认全部零改动复用 |
| 覆盖度报告 | `core/bu/character_scan/coverage.py` | 扩字段即可 |

### 2.2 数据流

```
                   ┌─────────────────────────────────────────┐
                   │ material_scenes（场景树，FS-16）          │
                   │   chapter_no / seq / text                │
                   └───────────────────┬─────────────────────┘
                                       │
                   ┌───────────────────▼─────────────────────┐
                   │ character_scenes（出场索引，FS-16）      │
                   │   confidence / role                     │
                   └───────────────────┬─────────────────────┘
                                       │
       说话人归属表（运行时算，不落库）   │
       find_speaker_lines(scene)          │
                                       │
                   ┌───────────────────▼─────────────────────┐
   LLM × 1 per chapter                  │  ③ 章级抽取（BU-17）
   ┌──────────────────────────────┐    │
   │ story_line                   │    │
   │ turning_point                │    │
   │ speech_habits[]              │    │
   │ thinking_patterns[]          │    │
   │ behavior_habits[]            │    │
   │ values[]                     │    │
   │ worldview[]                  │    │
   │ life_philosophy[]            │    │
   │ strengths[]                  │    │
   │ weaknesses[]                 │    │
   │ relations[]                  │    │
   └──────────────┬───────────────┘    │
                  │                     │
                  ▼                     │
   ┌──────────────────────────┐         │
   │ 校验（逐字 + 归属）        │◄────────┘
   └──────────────┬───────────┘
                  │
                  ▼
   ┌───────────────────────────────────────────┐
   │ FS-17                                      │
   │   character_chapter_profiles（章级主结果）   │
   │   chapter_observations（观察项 × N）        │
   └───────────────────┬───────────────────────┘
                       │
                       │ ④ 跨章聚合（规则：SQL GROUP BY）
                       ▼
   ┌───────────────────────────────────────────┐
   │ material_facts（source_kind='scan'）        │
   │   ← 复用现有通道，下游零改动               │
   └───────────────────┬───────────────────────┘
                       │
                       ▼
              人工确认 → character_cards
```

---

## 3. 数据库设计

### 3.1 为什么是两张新表

| 选择 | 理由 |
|---|---|
| **不用一张表塞 JSON** | 跨章聚合是核心操作（`GROUP BY kind, title`），JSON 列得把数据拉进 Python 再聚合——慢，且无法用索引 |
| **不用一张表塞所有观察项** | 「故事脉络」是不可分割的大字段（平均 154 字），观察项是可枚举的小条目。放一起两边都别扭 |
| **主表 + 明细表** | 主表存「章级叙事」，明细表存「可聚合的观察项」。聚合只扫明细表，载荷小 |

### 3.2 `character_chapter_profiles` —— 章级主结果

一个 **人物 × 章节** 一行。

```sql
CREATE TABLE IF NOT EXISTS character_chapter_profiles (
    profile_id      TEXT    PRIMARY KEY,          -- sha1(character_id + material_id + chapter_no)
    character_id    TEXT    NOT NULL,
    material_id     TEXT    NOT NULL,
    chapter_no      INTEGER NOT NULL DEFAULT 0,
    chapter_title   TEXT    NOT NULL DEFAULT '',
    story_line      TEXT    NOT NULL DEFAULT '',  -- 故事脉络（这一章他经历了什么）
    turning_point   TEXT    NOT NULL DEFAULT '',  -- 这一章的转折 / 落点
    scenes          TEXT    NOT NULL DEFAULT '[]',-- 来源场景 id（JSON 数组）
    coverage        TEXT    NOT NULL DEFAULT '{}',-- 抽取自检：各 kind 抽到几条（JSON）
    cache_key       TEXT    NOT NULL DEFAULT '',  -- 增量缓存键
    created_at      TEXT    NOT NULL DEFAULT '',
    updated_at      TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_chprofiles_char_order
    ON character_chapter_profiles(character_id, material_id, chapter_no);
CREATE INDEX IF NOT EXISTS idx_chprofiles_cache
    ON character_chapter_profiles(character_id, material_id, cache_key);
```

| 列 | 设计要点 |
|---|---|
| `profile_id` | `sha1(character_id + material_id + chapter_no)` → **幂等**，重跑不会产生第二行 |
| `story_line` | 故事脉络正文。**这一列是新设计的核心**——它是「语言/行为/三观」的共同来源 |
| `turning_point` | 这一章的落点。跨章拼接时用它做衔接（「他接手了案子 → 他开始收网」） |
| `scenes` | 来源场景 id。溯源用：用户可以点回原文看 |
| `coverage` | 抽取自检：`{"speech_habit": 3, "values": 2, ...}`。**0 条的原因也从这里读** |
| `cache_key` | 见 §3.5 |

### 3.3 `chapter_observations` —— 观察项

一条观察项一行。这是**聚合的输入**。

```sql
CREATE TABLE IF NOT EXISTS chapter_observations (
    observation_id  TEXT    PRIMARY KEY,          -- sha1(profile_id + kind + title + quote)
    profile_id      TEXT    NOT NULL,
    character_id    TEXT    NOT NULL,
    material_id     TEXT    NOT NULL,
    chapter_no      INTEGER NOT NULL DEFAULT 0,
    kind            TEXT    NOT NULL,             -- 受控枚举，见下
    title           TEXT    NOT NULL,
    detail          TEXT    NOT NULL DEFAULT '',
    quote           TEXT    NOT NULL DEFAULT '',  -- 逐字原文
    scene_id        TEXT    NOT NULL DEFAULT '',
    source          TEXT    NOT NULL DEFAULT '',  -- 展示用来源，如「第5章」
    strength        TEXT    NOT NULL DEFAULT 'certain',  -- certain / uncertain
    created_at      TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_obs_char_kind
    ON chapter_observations(character_id, kind);
CREATE INDEX IF NOT EXISTS idx_obs_profile
    ON chapter_observations(profile_id);
CREATE INDEX IF NOT EXISTS idx_obs_chapter
    ON chapter_observations(character_id, material_id, chapter_no);
```

#### `kind` 的取值（受控枚举，不是自由文本）

| kind | 含义 | 聚合后落到 `material_facts.category` |
|---|---|---|
| `trait` | 性格特质 | `trait` |
| `speech_habit` | 语言习惯 | `speech_habit` |
| `thinking_pattern` | 思考方式 | `thinking_habit` |
| `behavior_habit` | 行为习惯 | `behavior_habit` |
| `value` | 价值观 | `values` |
| `worldview` | 世界观 | `worldview` |
| `life_philosophy` | 人生观 | `life_philosophy` |
| `strength` | 长处 | `strength` |
| `weakness` | 短处 | `weakness` |

> **`kind` 必须是枚举**：自由文本会让「价值观」和「人生观」在聚合时被混成一组，
> 而这两个正是最需要区分的维度。

**关系不是观察项**：``ChapterProfile.relations`` 是另一套结构
（``RelationObservation``：对方 + 关系类型 + 变化 + 起因 + 引文），
因为关系是**两个人之间**的、还带方向。
它同样是章级抽取的产物，落 ``chapter_relations``，
由 BU-18 聚合成 ``character_relations`` 的状态区间，
详见《[人物关系图谱](./character-relationship-graph.md)》。

#### `observation_id` 的幂等设计

```
sha1(profile_id + kind + title + quote)
```

- 同一章重跑 → 同样的 id → `INSERT ... ON CONFLICT DO UPDATE` 覆盖，不会重复；
- 换了引文 → id 变了 → 旧的留在库里？
  **不会**：`replace_observations(profile_id, ...)` 整章替换。

#### `strength` 的意义

| 值 | 含义 | 聚合时 |
|---|---|---|
| `certain` | 引文逐字 + 归属确证 | 正常参与 |
| `uncertain` | 引文逐字，但归属无法确证（无标签交替对白） | 参与，但**不计入复现门槛** |

> 归属查不到的台词**不丢弃，但降级**——
> 丢掉就看不出「到底哪部分是猜的」。

### 3.4 与现有表的关系

```
material_scenes ──┐
character_scenes ─┼──> character_chapter_profiles ──> chapter_observations
                  │              (FS-17)                        │
                  │                                            │
                  └────────────────────────────────────────────┤
                                                               ▼
                                                  material_facts (source_kind='scan')
                                                               │
                                                               ▼
                                                  character_cards（人工确认后）
```

**保留的旧表**：

| 表 | 处置 | 理由 |
|---|---|---|
| `material_scenes` | **保留** | 场景树是章级抽取的输入 |
| `character_scenes` | **保留** | 出场索引提供「这一章他在不在场」 |
| `character_events` | **保留但降级为可选** | 见 §9.2 |
| `chapter_digests` | **被取代** | 新表 `character_chapter_profiles` 覆盖其职责 |

> `chapter_digests` 的 `story/dialogue/actions/outcome` 与新表的
> `story_line/turning_point` + 观察项是重叠的。
> 迁移期两个表并存（读旧写新），稳定后删旧表。

### 3.5 缓存键

```python
cache_key = sha256(
    f"chapter:{content_hash}:{material_id}:{chapter_no}"
    f":{character_id}:{prompt_version}:{algorithm_version}"
)[:16]
```

| 参与项 | 为什么 |
|---|---|
| `content_hash` | 正文变了 → 这一章要重抽 |
| `material_id` / `chapter_no` | 定位 |
| `character_id` | **同一个人物**换一本资料的同一章不能复用 |
| `prompt_version` | 提示词改了 → 旧结果失效 |
| `algorithm_version` | 校验规则改了 → 旧结果失效 |

> `prompt_version` 和 `algorithm_version` **都要参与**。
> 只改校验逻辑而不改提示词时，结果同样会变——
> 不失效缓存就会读到旧结果，而这种 bug 最难查（代码是新的，数据是旧的）。

### 3.6 迁移钩子

FS-17 需要一个迁移钩子（与 FS-16 的 `scan_migrations()` 同构）：

```python
def chapter_profile_migrations() -> list:
    return [migrate_chapter_profile_columns]

def migrate_chapter_profile_columns(connection: ConnectionBase) -> None:
    """给已存在的表补列（新增表用 CREATE TABLE IF NOT EXISTS 一次到位）。"""
    if not connection.table_exists(TABLE_CHAPTER_PROFILES):
        return
    cols = connection.table_columns(TABLE_CHAPTER_PROFILES)
    if "coverage" not in cols:
        with connection.transaction():
            connection.execute(
                f"ALTER TABLE {TABLE_CHAPTER_PROFILES} ADD COLUMN coverage TEXT NOT NULL DEFAULT '{}'"
            )
    ...
```

**迁移顺序**：数据库模块按登记顺序汇总 DDL，
**全部 DDL 执行完后**才跑迁移钩子（见 `FS-15` 的实现）。

---

## 4. 代码模块设计

### 4.1 文件清单

```
src/digital_person/contracts/chapter_profile.py            ★新增 契约
    ObservationKind / ChapterObservation / ChapterProfile

src/digital_person/core/fs/database/                        ★新增 FS-17 持久化
    chapter_profile_model.py          表定义 + 行 ↔ 实体映射
    chapter_profile_repo.py           仓储（唯一写 SQL 的地方）
src/digital_person/core/fs/chapter_profile_store/           ★新增 FS-17
    __init__.py
    chapter_profile_store_base.py     契约（ScanStoreBase 同构）
    chapter_profile_store.py          门面 + 迁移钩子

src/digital_person/core/bu/chapter_profile/                ★新增 BU-17
    __init__.py                       导出 base + impl
    chapter_profile_base.py           契约：ChapterProfilerBase / ProfileAggregatorBase
    chapter_profile.py                实现：组合 profiler + aggregator
    chapter_prompts.py                提示词（集中版本化）
    chapter_profiler.py               章级抽取器（LLM + 校验）
    title_canonicalizer.py            标题归并（Stage ③.5，模型只提议同义）
    observation_validator.py          逐字 / 归属校验
    profile_aggregator.py             跨章聚合（复现门槛由规则判定）

src/digital_person/core/integration/chapter_profile.py      ★新增 IS-14
    ChapterProfileService              编排 + SSE + 落事实
```

### 4.2 契约层

#### `contracts/chapter_profile.py`

```python
class ObservationKind(str, Enum):
    """观察项的种类——**受控枚举**，不是自由文本。"""
    SPEECH_HABIT = "speech_habit"
    THINKING_PATTERN = "thinking_pattern"
    BEHAVIOR_HABIT = "behavior_habit"
    TRAIT = "trait"
    VALUE = "value"
    WORLDVIEW = "worldview"
    LIFE_PHILOSOPHY = "life_philosophy"
    STRENGTH = "strength"
    WEAKNESS = "weakness"


class ChapterObservation(BaseModel):
    """章级的一条观察。

    九个 kind 共享同一套结构 → 校验、聚合、展示逻辑全部复用。
    """
    kind: ObservationKind
    title: str
    detail: str = ""
    quote: str = ""                              # 逐字原文
    scene_id: str = ""
    strength: Literal["certain", "uncertain"] = "certain"


class ChapterProfile(BaseModel):
    """一个 人物 × 章节 的抽取结果。"""
    profile_id: str
    character_id: str
    material_id: str
    chapter_no: int = 0
    chapter_title: str = ""
    story_line: str = ""                          # 故事脉络
    turning_point: str = ""                       # 转折 / 落点
    scenes: list[str] = []
    observations: list[ChapterObservation] = []
    cache_key: str = ""
    created_at: str = ""
```

#### `core/bu/chapter_profile/chapter_profile_base.py`

```python
class ChapterProfilerBase(ABC):
    """章级抽取器。"""

    @abstractmethod
    async def profile_chapter(
        self,
        name: str,
        character_id: str,
        material_id: str,
        chapter_no: int,
        chapter_title: str,
        scenes: list[Scene],
        aliases: list[str],
        speaker_lines: dict[str, list[SpeakerLine]],
    ) -> ChapterProfile | None:
        """抽一章。失败返回 None，并把原因写进 self.errors。"""

    @abstractmethod
    def validate(
        self,
        raw: ChapterResult,
        chapter_text: str,
        aliases: list[str],
        speaker_lines: dict[str, list[SpeakerLine]],
    ) -> ChapterProfile: ...


class ProfileAggregatorBase(ABC):
    """跨章聚合。"""

    @abstractmethod
    def aggregate(
        self,
        character_id: str,
        material_id: str,
        profiles: list[ChapterProfile],
    ) -> dict[str, list[dict[str, Any]]]:
        """各维度的聚合结论。"""
```

### 4.3 存储层（FS-17）

与 FS-16 完全同构，遵循「只有 repo 写 SQL」的规矩：

```python
# core/fs/database/chapter_profile_repo.py
class ChapterProfileRepo(RepoBase):
    def replace_profile(self, profile: ChapterProfile) -> int: ...
    def get_profile(self, character_id, material_id, chapter_no) -> ChapterProfile | None: ...
    def list_profiles(self, character_id, material_id=None) -> list[ChapterProfile]: ...
    def delete_profiles(self, character_id, material_id=None) -> int: ...

    def replace_observations(self, profile_id, observations: list[ChapterObservation]) -> int:
        """整章替换。"""
    def list_observations(self, character_id, kind=None, material_id=None) -> list[ChapterObservation]: ...
    def count_observations(self, character_id, kind=None) -> int: ...

    def aggregate_by_kind(self, character_id, material_id) -> list[dict[str, Any]]:
        """跨章聚合——**一条 SQL**，不复现在 Python 里。"""
```

`aggregate_by_kind` 的 SQL 骨架：

```sql
SELECT kind,
       title,
       COUNT(DISTINCT chapter_no)     AS chapters,
       GROUP_CONCAT(DISTINCT chapter_no) AS chapter_list,
       COUNT(CASE WHEN strength='certain' THEN 1 END) AS certain_count
FROM chapter_observations
WHERE character_id = ? AND material_id = ?
GROUP BY kind, norm_title
ORDER BY chapters DESC
```

> `norm_title` 是**归一化后的标题**（去空白、去标点）。
> 直接 `GROUP BY title` 的话，「一次只前进一步」和「一次只前进一步。」
> 会是两条不同的习惯。
> 归一化**不做同义改写**（见 §8.2）。

### 4.4 业务层（BU-17）

#### `chapter_profiler.py` —— 章级抽取器

```python
class ChapterProfiler(ChapterProfilerBase):
    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured
        self.errors: list[dict[str, Any]] = []   # 0 条 / 失败的原因

    async def profile_chapter(self, ...) -> ChapterProfile | None:
        prompt = CHAPTER_PROMPT.format(
            name=name,
            chapter_no=chapter_no,
            chapter_title=chapter_title or "（无标题）",
            chapter_text=chapter_text,
            confirmed_dialogue=_format_speaker_lines(speaker_lines, aliases),
        )
        raw = await self.structured.generate(
            _ChapterResult, prompt=prompt,
            system=CHAPTER_SYSTEM, temperature=0.3, strict=False,
        )
        return self.validate(raw, chapter_text, aliases, speaker_lines)
```

**关键点**：`confirmed_dialogue` 把**已确认是本人说的台词**直接摆在模型面前
（Stage ② 的 `find_speaker_lines` 产物）。
模型不需要猜谁在说话，只需要判断这些话体现了什么习惯。

#### `observation_validator.py` —— 校验

```python
def validate_observation(
    item: _ObservationItem,
    chapter_text: str,
    aliases: list[str],
    speaker_lines: dict[str, list[SpeakerLine]],
) -> ChapterObservation | None:
    """一条观察项过三关。"""
    title = (item.title or "").strip()
    if not title:
        return None

    quote = (item.quote or "").strip()
    strength = "certain"
    if quote:
        # 关 1：逐字
        if quote not in chapter_text:
            quote = ""            # 引文不真 → 丢掉引文，条目还有标题撑着
        else:
            # 关 2：归属
            status, _ = attribute_quote(chapter_text, quote, aliases)
            if status == "other":
                quote = ""        # 确证是别人说的 → 丢掉引文
            elif status == "unknown":
                strength = "uncertain"   # 查不出 → 保留但降级
    return ChapterObservation(
        kind=kind, title=title, detail=item.detail,
        quote=quote, strength=strength,
    )
```

#### `profile_aggregator.py` —— 跨章聚合

```python
class ProfileAggregator(ProfileAggregatorBase):
    #: 各类观察项的**复现门槛**（不同章节数）。
    #:
    #: 习惯类必须跨章复现才算「稳定」——
    #: 只在一章出现的行为可能是那一章的特例。
    #: 三观类门槛为 1：一条「证据先于结论」本身就是一条主张，
    #: 但要标注复现章数，让人能判断它稳不稳。
    RECUR_THRESHOLD = {
        "trait": 2,
        "speech_habit": 2,
        "thinking_pattern": 2,
        "behavior_habit": 2,
        "value": 1,
        "worldview": 1,
        "life_philosophy": 1,
        "strength": 2,
        "weakness": 2,
    }

    def aggregate(self, character_id, material_id, profiles) -> dict[str, list[dict]]:
        groups = self.repo.aggregate_by_kind(character_id, material_id)
        out = {}
        for g in groups:
            kind = g["kind"]
            need = self.RECUR_THRESHOLD.get(kind, 1)
            chapters = g["chapters"]
            if chapters < need:
                out.setdefault("weak", []).append({
                    **g, "reason": f"只在 {chapters} 章出现，门槛是 {need} 章",
                })
                continue
            out.setdefault(KIND_TO_CATEGORY[kind], []).append({
                "title": g["title"],
                "detail": g["detail"],
                "evidence": g["evidence"][:3],   # 逐字引文 + 章号
                "chapters": g["chapter_list"],
                "recur": chapters,
            })
        return out
```

### 4.5 编排层（IS-14）

```python
class ChapterProfileService:
    """IS-14 章节优先的人物特性提取。"""

    def __init__(self, profile_store, scan_store, material_store, structured):
        self.profiler = ChapterProfiler(structured)
        self.aggregator = ProfileAggregator(profile_store)
        self._jobs: dict[str, ProfileJob] = {}
        self._listeners: dict[str, list[Callable]] = {}

    async def run(self, character_id, material_ids=None, job_id=None) -> ProfileJob:
        # ① 场景树 + 出场索引（复用 FS-16 / BU-16）
        # ② 逐章调用 profiler（**可并行**：asyncio.gather + 并发上限）
        # ③ 落 chapter_profiles + chapter_observations
        # ④ 跨章聚合 → material_facts(source_kind='scan')
        # ⑤ 覆盖度报告

    def subscribe(self, job_id, listener): ...
```

**并发控制**：

```python
SEMAPHORE = asyncio.Semaphore(3)   # 章节之间无依赖，但别打爆服务端限流
```

> 现有链路的限流问题实测过：coding 套餐并发额度很低，
> 429 会滚成雪崩。并发上限必须**可配**，且要有 429 退避。

### 4.6 与现有 IS-13 的关系

| | IS-13（现有） | IS-14（新） |
|---|---|---|
| 入口 | `POST /api/library/characters/{id}/scan` | `POST /api/library/characters/{id}/profile` |
| 存储 | `chapter_digests` + `character_events` | `character_chapter_profiles` + `chapter_observations` |
| 事实通道 | `material_facts` (`scan`) | **同一个**（`scan`） |
| 状态 | 保留（feature flag 切换） | 新 |

> **事实通道复用是关键**：人物卡编译、合并预览、人工确认保存、
> 前端展示——全部**零改动**。只有「抽取」这一步换了实现。

---

## 5. 关键流程时序

```
用户                IS-14              BU-17              FS-17            FS-16
 │                   │                  │                  │                │
 ├─ 启动扫描 ───────▶│                  │                  │                │
 │                   ├─ 场景切分 ───────────────────────────────────────▶│
 │                   │◀─────────────── scenes ───────────────────────────┤
 │                   ├─ 出场索引 + 说话人归属（复用）                     │
 │                   │                  │                  │                │
 │                   │  ┌─ 第 1 章 ─────────────────────────────────────┐ │
 │                   ├─▶│ profile_chapter(...)                          │ │
 │                   │  │  ① 拼 prompt（原文 + 已确认台词）              │ │
 │                   │  │  ② LLM 生成                                   │ │
 │                   │  │  ③ 校验：逐字 / 归属 → 降级                   │ │
 │                   │  │  ④ 返回 ChapterProfile                         │ │
 │                   │  └───────────────────────────────────────────────┘ │
 │                   ├──────────────────────────────────────▶ replace_profile
 │                   ├──────────────────────────────────────▶ replace_observations
 │                   │  （第 2..N 章同上，可并行）                       │
 │                   │                  │                  │                │
 │                   ├─ 跨章聚合 ────▶ aggregate()                       │
 │                   │                  ├────────────────────────────────▶ SQL GROUP BY
 │                   │                  │◀───────────────────────────────┤
 │                   │  ┌─ 落事实 ──────────────────────────────────────┐ │
 │                   ├─▶│ 各维度结论 → material_facts(source_kind=scan)  │ │
 │                   │  └───────────────────────────────────────────────┘ │
 │◀─ SSE 进度 ───────┤  scan.chapter_done / scan.profile_aggregated      │
 │                   │                  │                  │                │
```

**SSE 事件**：

| 事件 | 载荷 | 何时发 |
|---|---|---|
| `scan.started` | `{job_id}` | 任务开始 |
| `scan.material_started` | `{material_id, title}` | 开始处理一份资料 |
| `scan.chapter_ok` | `{chapter_no, chapter_title, observations}` | 一章抽完 |
| `scan.chapter_cached` | `{chapter_no}` | 命中缓存，跳过 |
| `scan.chapter_failed` | `{chapter_no, error}` | 一章失败 |
| `scan.aggregated` | `{dimension_counts}` | 跨章聚合完成 |
| `scan.finished` / `scan.failed` | 终态 | 任务结束 |

> `EventSource` 不能设请求头，所以 SSE 端点必须支持 `?api_key=`。

---

## 6. 提示词设计

### 6.1 系统提示词

```python
CHAPTER_SYSTEM = """【角色：章节人物档案整理】
你在整理**一个人物**在**某一章**里的表现。只依据给出的这一章原文作答。

【硬性要求】
1. 只写「{name}」本人。别人做的事、别人的心理，一概不写。
2. 引用必须**逐字**抄，不要改写、不要拼接两句。
3. 没有发生的事不要写。宁可少给，不要凑数。
4. **先读故事线，再从故事线里找习惯**——
   习惯不是从某一句话猜出来的，是从「他反复在做什么、怎么说话、
   怎么想问题」里看出来的。
5. 三观要**落在具体的事上**。
   「他重视证据」不是三观，「他宁可让案子悬着也不肯把未证实的推论
   写进结论」才是——因为后者有行为、有代价、有取舍。"""
```

### 6.2 用户提示词

```python
CHAPTER_PROMPT = """请整理「{name}」在第 {chapter_no} 章（{chapter_title}）里的表现。

【本章原文】
{chapter_text}

【本章能确认是本人说的台词】
{confirmed_dialogue}

【要产出什么】

一、**故事线**（story_line）
  这一章围绕他发生了什么。要有**起因、经过**，两三句话。
  按叙事顺序写，不要倒叙、不要按重要性重排。
  写「他做了什么、局面怎么变」，不要写「他是什么样的人」。

二、**转折点**（turning_point）
  这一章的落点——事情有了什么结果，或他的处境发生了什么变化。
  没有明显转折就写「局面未变」。

三、**语言习惯**（speech_habits）
  从他**怎么说话**里看出来的习惯：措辞、句长、语气、称呼、
  提问方式、反驳方式、下结论的方式。
  每条给出最能体现它的**一句原话**。
  ※ 必须是换一本新书也成立的习惯，不是这一章说了什么。

四、**思考方式**（thinking_patterns）
  他处理问题的**固定套路**：先看什么、怎么排除、依据什么下结论、
  什么时候改变判断、遇到反对意见怎么办。
  写成可执行的步骤（「信息不足时先确认事实再下结论」），
  不是评价（「他很谨慎」）。

五、**行为习惯**（behavior_habits）
  他反复在做的事：小动作、待人的方式、面对压力时的反应、
  处理问题的固定套路。
  ※ 必须有**可观察的具体动作**，不是性格形容词。

六、**三观**（values / worldview / life_philosophy）
  从**故事线 + 语言习惯 + 行为习惯**里综合出来。
  · 价值观：他看重什么、什么不可交换、什么他宁可吃亏也不换
  · 世界观：他对人和事的基本假设（默认什么才算可信）
  · 人生观：他怎么对待时间、耐心、挫折、命运与自身
  每条要有**原话依据**，并说清这条原则在**哪件事上**体现过。

七、**长处**（strengths）：确实在故事里用出来过的本事与优点，要举得出事例。
八、**短处**（weaknesses）：确实造成过后果的弱点、盲区或倾向，不为凑数编造。
九、**人物关系**（relations，最多 12 条）：这一章**出现的人物之间**
   存在或发生变化的关系（不限主人公）。
   · 既有关系也要写：亲属 / 雇佣 / 旧识 / 共同秘密 → change_kind=sustained；
   · 关系变化 → formed / strengthened / strained / broken / restored；
   · 只是同框、没有任何关系信息 → 不写。
   每条带 source / target / relation_type / basis / summary / quote；
   source 缺省为视角人物。群像章节要把每一对明确关系都写出来。
   只写对情节有作用的人（不写路人/无名角色/机构）；同一家族多人用
   「名字+姓」或「姓+称谓」区分（阿姆斯特朗上校 / 阿姆斯特朗太太 / 黛西·阿姆斯特朗）。
十、**性格**（traits）：从故事线 + 语言 + 行为里归纳稳定特质
   （「冷静克制」「重情重义」），写成特质名，不写动作、不写三观。

【输出】
{{"story_line": "...", "turning_point": "...",
"speech_habits": [{{"title": "...", "detail": "...", "quote": "..."}}],
"thinking_patterns": [...], "behavior_habits": [...],
"values": [...], "worldview": [...], "life_philosophy": [...],
"traits": [...], "strengths": [...], "weaknesses": [...]}}"""
```

### 6.3 为什么要「先读故事线，再找习惯」

提示词里的第 4 条硬要求不是修辞——
**输出顺序本身就是一种推理顺序**。

模型先写出「这一章他经历了什么」，再从这个叙事里找习惯，
比直接对着原文找「他有什么性格」要靠谱得多：
后者会退化成形容词，前者会产出「他先查窗框再验伤口，没有先动刀伤」这种**可核验的描述**。

### 6.4 「已确认台词」为什么要单独给

模型读原文时会看到**所有人的台词**。
不给它一份「这些确定是他说的」，它会把最好听的那句算给主角。

直接把已确认的归属摆在眼前，比让它猜准得多。

---

## 7. 校验规则

### 7.1 四道关

| 关 | 位置 | 检查 | 不通过怎么办 |
|---|---|---|---|
| 0 | 校验器（关系） | 两端必须像**人名**（拦车厢号 / 地名 / 国家 / 泛称） | 整条丢弃 |
| 1 | 抽取器 | `story_line` 非空 | 整章判失败（记 `failed`） |
| 2 | 校验器 | 引文**逐字**出现在本章原文 | 丢掉引文，条目保留 |
| 3 | 校验器 | 引文**归属**：确证是别人说的 | 丢掉引文，条目保留 |
| 4 | 校验器 | 引文归属**查不出** | 保留，`strength='uncertain'` |

### 7.2 为什么「丢掉引文但保留条目」

一条观察项的价值主要在**标题 + 说明**（如「连环短问推进」），
引文是**佐证**。引文不真时把引文丢掉，
比整条丢掉损失小；而条目仍会被后续的**跨章复现门槛**筛——
只在单章出现、又没有引文佐证的条目，本来也不该成为稳定结论。

### 7.3 归属校验的复用

直接复用 Stage ② 的 `attribute_quote(text, quote, aliases)`，返回三态：

| 状态 | 处置 |
|---|---|
| `target` | 采纳，`strength='certain'` |
| `other` | 丢掉引文（确证是别人说的） |
| `unknown` | 采纳，`strength='uncertain'`（查不出 ≠ 是本人） |

> **实测踩过**：第 1 章把德贝汉小姐的台词当成波洛的收了进来。
> 修复后：摘要台词 109 → 94 条，混进的他人台词 **0 条**。

---

## 8. 跨章聚合规则

### 8.1 复现门槛

| kind | 门槛 | 理由 |
|---|---|---|
| `speech_habit` | **≥2 章** | 只在一章出现的说话方式可能是那一章的特例 |
| `thinking_pattern` | **≥2 章** | 同上 |
| `behavior_habit` | **≥2 章** | 同上 |
| `value` | ≥1 | 一条「证据先于结论」本身就是一条主张 |
| `worldview` | ≥1 | 同上 |
| `life_philosophy` | ≥1 | 同上 |
| `strength` | **≥2 章** | 只在两章以上复现才算稳定长处 |
| `weakness` | **≥2 章** | 同上 |
| 起因是亲属 / 雇佣 / 共同秘密 / 和解的关系 | ≥1 | 结构性事实，一章明确交代就成立（揭底章常见） |

> 门槛 2 与现有 `trait` 的「≥2 个不同场景」语义一致，
> 但**单位从场景升级为章**——更符合「稳定特质」的直觉，
> 而且由 SQL `COUNT(DISTINCT chapter_no)` 判定，不靠模型自觉。

未达门槛的条目进 `weak` 区，**单独列出，不混进正式结论**。

### 8.2 标题归一化

```python
def normalize_title(title: str) -> str:
    """归一化标题——聚合的分组键。

    「一次只前进一步」和「一次只前进一步。」是同一条习惯，
    直接 GROUP BY title 会算成两条。
    """
    t = re.sub(r"[\s\u3000]+", "", title)
    t = re.sub(r"[，。、；：！？「」『』（）()《》\"'’‘…—·\-]", "", t)
    return t
```

> 归一化只做**保守**处理（去空白、去标点）。
> 不做同义改写——那需要模型，代价高且不稳定。
>
> 所以「一次只前进一步」和「一次只应该前进一步」**仍然是两条**：
> 它们差的是实词，不是标点。
> 这是有意的保守——归一化不该偷偷改模型的意思。
> 实词级的同义（「先观察再判断」vs「不轻下断语」）由 Stage ③.5
> 标题归并处理（§8.3）——模型提议、代码校验、门槛仍由规则判定。

### 8.3 标题归并（Stage ③.5，实测踩坑后新增）

> **为什么加这一步**：全本实测（glm-5.3，32 章 529 条观察）发现，
> 零个标题组复现 ≥2 章——不是习惯不稳定，是**模型逐章独立措辞**：
> 「先观察再判断」「不轻下断语」「下结论留有余地」是同一习惯的三种说法。
> 字面不同，`COUNT(DISTINCT chapter_no)` 永远数不到 2，
> 三类习惯（语言/思考/行为）**全部**落入弱区。
> Mock 从未暴露这个问题，因为 mock 的标题每章都一样——
> 稳定得不像真实模型。

标题归并由 `TitleCanonicalizer`（`title_canonicalizer.py`）完成，
在跨章聚合**之前**执行，每 kind 一次模型调用：

```
输入：某一 kind 的全部去重标题
输出：{原始标题: 规范标题}（模型只提议「哪些是同义」）
```

**设计边界**（这是关键，别越界）：

| 边界 | 实现 |
|---|---|
| 模型不判定复现 | 归并后仍由 SQL `COUNT(DISTINCT chapter_no)` 数章数 |
| 模型不自造新词 | 规范标题必须是输入标题之一（代码校验，违者整组丢弃） |
| 模型不能重复归类 | 每个标题至多归入一组（重叠组丢弃后到的） |
| 失败不中断 | 调用失败 / 全部校验不过 → 恒等映射，聚合退回无归并行为 |
| 偷懒行为兜底 | 把整个清单并成一组（>4 条标题归 1 组）→ 作废退回恒等 |

归并在 `_apply_aliases` 里做**并集**合并：章号并、引文并、
说明并、确证数相加，标题换成规范标题（`fact_id` 幂等的前提）。
按 kind 分层映射——同一标题可能出现在两个 kind 下，跨 kind 不能互并。

**进程内缓存**：`(character, material, content_hash)` 只归并一次；
重扫时章节走 DB 缓存、标题归并走内存缓存，零模型调用。

**实测效果**（全本，glm-5.3）：

| 指标 | 归并前 | 归并后 |
|---|---|---|
| 正式事实（习惯三类） | **0 条** | speech 13 / thinking 21 / trait 11 |
| 弱区条目 | 369 | 267 |
| 归并调用 | — | 8 次（每 kind 1 次） |

### 8.3.6 引文补抄（Stage ③.6，实测踩坑后新增）

模型第一轮没给引文（或给了但不逐字、被校验丢弃）时，
条目本身保留，但**事实层失去证据**。实测（v2 提示词，全本）：

- 观察项引文率 59%（314/529）；
- 聚合成事实后**只有 64% 的事实带引文**——
  四成结论用户没法逐字核对。

补抄的定位：**回头补证据，不是重抽条目**。

| 规矩 | 实现 |
|---|---|
| 只做一件事 | 提示词只让模型从原文里逐字摘抄（台词或叙述均可） |
| 不降标准 | 补抄结果过**同一套校验**（逐字 + 归属三态），不合格直接丢 |
| 宁缺毋假 | 找不到贴切引文就跳过该条，不硬凑 |
| 增量可续 | 独立入口 `backfill_quotes()`：只补缺引文的章，不重抽 |
| 对号容错 | 模型常把「kind｜标题」整行抄进 title——去前缀后再对号 |

**实测效果**（全本，两轮增量补抄）：

| 指标 | 补抄前 | 补抄后 |
|---|---|---|
| 观察项引文率 | 59%（314/529） | **77%（409/529）** |
| 事实带引文 | 64% | **85%（131/155）** |
| 补抄调用 | — | 32 章 × 2 轮，零重抽 |

剩余 24 条无引文事实：标题+说明跨章复现成立，
人工抽验对应原著段落全部属实（女裁缝/蜷缩睡去/平面图等），
但引文校验未通过（模型改写或归属不明）——按「宁缺毋假」保留为无引文状态。

### 8.3.7 章节总纲（Stage Ⅳ，把分章内容汇总起来再总结一次）

章节优先链路原本只产出**维度结论**——「他在哪些方面是什么样的人」。
但没有回答「**这个人整体是什么样的人、他的行事逻辑是什么**」。

事件优先链路（IS-13）有这一步（人物总纲 ④.5），
章节优先链路缺了——两条链路产出的人物卡不是一回事。

**输入**（三样拼起来）：

| 素材 | 来源 | 作用 |
|---|---|---|
| 章级档案 | 每章的 `story_line` + `turning_point` | 「发生了什么」 |
| 章内逐字引文 | 观察项里已过逐字+归属校验的引文 | 「原文怎么说」 |
| 聚合后的维度结论 | 跨章复现过的正式事实 | 「他是什么样的人」 |

**输出**：人物总纲（150~300 字段落）+ 3~5 条行事主线（因果链）。

**落到人物卡**：

```
profile_overview   → card.profile.overview
profile_throughline → card.profile.throughlines
```

与事件链路**完全同构**（共用 `profile_facts.build_profile_facts`），
用户不需要知道跑的是哪条链路。写入路径：

- **人物卡 detail 页（扫描结果的唯一入口）**：
  走「合并进已发布人物卡」（`merge_card`，**调模型**），分两步——
  先合并条目，再把整张卡重新归纳一遍（摘要 / 三观 / 总纲重写）；
  总纲与主线也在这第二步里由**现有总纲 + 本次扫描总纲**重新提炼。
  合并预览里能看到「修改前 / 修改后」，确认后才写入。
  detail 页**没有**「确认保存扫描结果」按钮。
- **「添加人物」页资料库抽取面板**（`apply_extracted_to_card`，**不调模型**）：
  所见即所得写入；总纲整段替换，主线条目按名 upsert。

**人物故事线**：同一批逐章档案还会另外写一组
`profile_throughline` 事实——只讲**这个人**按章节顺序做了什么、
遇到什么、作出什么决定（章号写进 detail 的「（第 X、Y 章）」标注，
保存进人物卡后落在 `Throughline.chapters`）。
它与「全书梗概」的区别：梗概讲整本书，故事线只讲这个人。

**全书梗概**：章节档案里的 `story_line` / `turning_point` 还会在最后
按**章节顺序**汇总成一段几百字的全书梗概，落在 `story_synopsis`
（`source_kind='scan'`），与资料库通道抽出的梗概同构。

**书级故事持久化**：每本书还会单独落两份表（按 `material_id`，不挂人物）：
`book_chapter_summaries`（每章摘要 + 落点）与 `book_story_flows`
（全书梗概 + 有序 `key_points`，即总体故事流程）。每章跑完即写分章摘要，
全书结束时写总体流程；旧库首次读取资料详情时从已有章级档案自动回填。
它按 `(人物, 资料, 内容哈希)` 缓存；重扫不重复调用模型。

**引文不可编造**：每章的「关键时刻」携带该章已校验的逐字引文，
总纲合成器按「引文必须是事件原文的子串」回填证据；
编出来的引文过不了这一关。

**主线不是维度的改写**：合成器的审查会丢掉

- 与维度条目高度重合的（换个说法复述）；
- 只挂一个维度的（那是某条维度结论的复述）；
- 引不到原文的（多半是凭空编的因果链）。

**缓存**：总纲是全书级的一次模型调用，按
`(character, material, content_hash)` 进程内缓存——
重扫时章节全走 DB 缓存，总纲不该又调一次模型。

**失败不阻主线**：总纲是附加层，模型调用失败时维度结论照常落库，
状态写进覆盖度报告（`profile_status` / `profile_error`），UI 明确显示。

### 8.4 合并同名条目

同一 `kind` 下归一化标题相同的条目合并：

| 合并字段 | 规则 |
|---|---|
| `title` | 取**最短**的那个（更简洁的表达通常更好） |
| `detail` | 取**最长**的那个（信息更全） |
| `evidence` | 全部收集，**按章号去重**，取前 3 条 |
| `chapters` | 章号并集 |
| `recur` | 章节数 |

> 不做拼接式合并——拼接出来的 `detail` 是流水账，
> 这正是旧链路「经验」维度的老毛病。

### 8.5 聚合结果 → 事实

```python
KIND_TO_CATEGORY = {
    "trait": "trait",
    "speech_habit": "speech_habit",
    "thinking_pattern": "thinking_habit",
    "behavior_habit": "behavior_habit",
    "value": "values",
    "worldview": "worldview",
    "life_philosophy": "life_philosophy",
    "strength": "strength",
    "weakness": "weakness",
}
```

写进 `material_facts`：

| 字段 | 值 |
|---|---|
| `category` | 上表映射 |
| `title` | 合并后的标题 |
| `detail` | 合并后的说明 |
| `evidence` | `[{quote, source}]`，`source` 形如「第5章」 |
| `source_kind` | `scan` |

> **复用 `material_facts` 意味着下游零改动**：
> 人物卡编译、合并预览、人工确认保存、前端展示，全部沿用现有实现。

### 8.6 聚合的边界：跨书

一个角色可能有多本书。聚合的粒度是 **(character_id, material_id)**，
即**一本书一个画像**；多本书的画像在**人物卡编译**时合并。

> 与总纲层的原则一致：「这个人整体是什么样的人」不该按作品切分，
> 每本书各生成一段会互相矛盾。

---

## 9. 与现有链路的差异

### 9.1 逐项对照

| 环节 | 现有（IS-13） | 新（IS-14） |
|---|---|---|
| 场景树 | `segment_scenes` | **复用** |
| 出场索引 | `index_presence` | **复用** |
| 说话人归属 | `find_speaker_lines` | **复用** |
| 事件账本 | `EventLedger.extract_batch`（每 5 场景） | **不再需要**（降级为可选） |
| 章级摘要 | `ChapterDigester`（只出故事/台词/行动） | **被取代**：`ChapterProfiler`（出全部维度） |
| 标题归并 | —（归一化只去标点） | **新增**：`TitleCanonicalizer`（Stage ③.5） |
| 拼接故事线 | `build_storyline` | **不再需要**（章内已有故事线，跨章用聚合） |
| 全局归纳 | `TraitInducer.induce`（8 次） | **不再需要**（聚合是规则） |
| 三观去重 | `_dedupe_principles`（LLM） | **不再需要**（取材侧重天然分化 + 聚合） |
| 人物总纲 | `ProfileSynthesizer` | **保留**（输入改为聚合后的结论） |
| 覆盖度报告 | `CoverageReporter` | **复用**（扩字段） |
| 事实落库 | `material_facts` (`scan`) | **复用** |
| 人工确认 → 人物卡 | `CharacterLibraryService` | **复用** |

### 9.2 事件账本为什么降级

事件账本在新设计里**不是必需的**：

- 章级抽取读的是**本章原文**（上下文更完整），不需要扁平事件清单；
- 说话人核对靠 Stage ② 的归属表，不需要事件层再过一遍；
- 覆盖度报告需要的「这一章他在不在场」，`character_scenes` 已经给了。

但它**保留**（不删表、不删代码）：

1. 已落库的数据有价值（事件账本本身是可读的事实）；
2. 事件账本对「故事线溯源」有用；
3. 保留它，未来若要做「按事件查询人物行为」就不必重做。

处置：用 `scan_pipeline` 开关选择链路——默认 `chapter`（事件账本完全不跑），
需要时切到 `event` 回退到旧链路。事件账本的表和代码原样保留，
不需要额外的 `scan_event_ledger` 开关。

### 9.3 事实通道复用是这次重写的关键约束

**只有「抽取」这一步换实现。**

```
抽取（新）  →  material_facts(source_kind='scan')  →  编译 / 合并 / 人工确认（旧）
```

这意味着：
- 人物卡的数据结构不变；
- 前端不变（除了可能多显示「章级档案」区块）；
- 「合并预览」「修改前/修改后」对比不变；
- 运行时提示词不变。

---

## 10. 成本对比

以《东方快车谋杀案》（32 章 / 81 场景 / 134,758 字）为例：

| 环节 | 现有 | 新 | 变化 |
|---|---|---|---|
| 场景切分 | 0（规则） | 0（规则） | — |
| 出场索引 | 0（规则） | 0（规则） | — |
| **事件抽取** | **17** | **0** | **−17** |
| **章级抽取** | 32 | **32**（但产出全部维度） | 0 |
| 拼接故事线 | 0（规则） | 0 | — |
| **全局归纳** | **8** | **0**（聚合是规则） | **−8** |
| **标题归并** | 0 | **≤9**（每 kind 1 次，已并发） | **+9** |
| **引文补抄** | 0 | **≤32**（有缺引文的章才调） | **+≤32** |
| 全书梗概 / 人物故事线 | 0 | 2 | +2 |
| 人物总纲 | 1 | 1 | 0 |
| **合计 LLM 调用** | **58** | **≈44（无补抄）/ ≈76（每章都补抄）** | 见下 |

**时间**（glm-5.3，thinking 关闭）：

| | 现有 | 新（预估） |
|---|---|---|
| 串行/并行 | 全串行 | 章级可并行（并发 3） |
| 预估耗时 | 932 s（实测） | **~350 s**（预估） |

> 并行是新增的：现有链路的事件→摘要→归纳有严格依赖，只能串行；
> 新链路的各章**互不依赖**，标题归并也已改成小并发窗口。
> 但并发上限必须可配——coding 套餐并发额度低，429 会滚成雪崩。
>
> 每章“补齐缺失维度”的补写次数有上限（默认 2 类）：
> 旧逻辑是一章空 9 类就补 9 次，实测大量补写落在「这一章确实没有」上，
> 白白把调用数翻几倍。

**Token**：新设计每章的输入是「本章原文 + 已确认台词」，
比现有「事件清单」大，但省掉了事件抽取那一轮的输出。
粗估总量持平或略降。

---

## 11. 风险与对策

| # | 风险 | 影响 | 对策 |
|---|---|---|---|
| 1 | **单次输出体积大**：一章要出 6 组 × 最多 4 条 = 24 个条目 | `max_tokens` 截断 → 部分维度为空，且**看起来像「这个维度没有」** | 每组条数上限写进提示词（≤4）；`max_tokens` 设 16000；解析后检查各组条数，**缺失的组单独重试一次**（只补那一组） |
| 2 | **标题命名不一致**导致同一习惯被拆成多条 | 实测：全本 529 条观察**零组复现 ≥2 章**，习惯三类全落弱区 | **已落地** Stage ③.5 标题归并（§8.3）：模型提议同义、代码校验、门槛仍由规则判定；实测习惯三类 0 → 45 条正式事实 |
| 3 | **单章样本不足以判断「稳定」**：某习惯只在第 3 章出现 | 误判为不稳定 | 不直接丢——进 `weak` 区单独列出，让人判断；报告里标出「仅 X 章出现」 |
| 4 | **三观跨章合并后过泛** | 「他重视证据」「他相信证据」合并成一句空话 | 合并时取**最具体**的 detail，不拼接；保留每章的原始 detail 作为 evidence |
| 5 | **限流**：coding 套餐并发额度低 | 429 雪崩（实测踩过） | 并发上限可配；429 单独退避 5/10/20/30 秒 + 尊重 `Retry-After`；超时 300 秒（思考型模型需要） |
| 6 | **思考型模型的思维链**默认开着 | 单批 441 秒 + 可能被截断成空 | 默认 `thinking=disabled`（24 秒 / 结果完整） |
| 7 | **迁移期两套链路并存** | 数据不一致、用户困惑 | feature flag 明确；页面上标注当前用的是哪条链路；旧事件账本（character_events / chapter_digests）默认不再写入，material_scenes / character_scenes 仍被章节扫描复用 |

---

## 12. 实施路线

分四步，每步可独立验收：

### 第 1 步：存储层（FS-17）

- [ ] `contracts/chapter_profile.py`
- [ ] `core/fs/chapter_profile_store/`（model / repo / store / base / `__init__`）
- [ ] 迁移钩子 + 建表
- [ ] 仓储单测（幂等、整章替换、聚合 SQL）

**验收**：新表建好；写入/读取/聚合在单测里正确。

### 第 2 步：业务层（BU-17）

- [ ] `chapter_prompts.py`（`CHAPTER_SYSTEM` / `CHAPTER_PROMPT`）
- [ ] `observation_validator.py`（四道关）
- [ ] `chapter_profiler.py`（抽取 + 重试）
- [ ] `profile_aggregator.py`（复现门槛 + 归一化 + 合并）
- [ ] 契约层 + 实现层 + `__init__` 导出
- [ ] 架构测试纳入新模块

**验收**：mock provider 下端到端可跑；校验规则单测覆盖四道关。

### 第 3 步：编排层（IS-14）+ 落事实

- [ ] `core/integration/chapter_profile.py`（编排 + 并发上限 + SSE）
- [ ] 聚合结果 → `material_facts(source_kind='scan')`
- [ ] 覆盖度报告扩字段
- [ ] REST API（启动 / 状态 / SSE）
- [ ] CLI 子命令

**验收**：mock 下全链路跑通；`material_facts` 里的条目与旧链路**结构一致**。

### 第 4 步：真实书验证 + 切换

- [ ] 《东方快车谋杀案》真实跑：32 章全部成功
- [ ] 与旧链路**逐维度对照**：条目数、重叠率、引文逐字率
- [ ] 张冠李戴抽查（引文归属）
- [ ] 前端展示「章级档案」区块（可核对每章的故事线与习惯）
- [ ] feature flag 切换默认到新链路
- [ ] 旧链路下线（保留 feature flag 一个版本）

**验收**：真实书上新链路质量不低于旧链路，且调用数下降。

---

## 附：与现有文档的关系

| 文档 | 关系 |
|---|---|
| [character-scan-design.md](character-scan-design.md) | 现有链路的完整设计；本文档是它的**继任者** |
| [character-dimension-extraction.md](character-dimension-extraction.md) | 现有链路**怎么**抽的（原理说明） |
| [long-novel-extraction.md](long-novel-extraction.md) | 为什么旧链路不行（失效数据与根因） |
| [data-model.md](data-model.md) | 全库表清单（当前十七张表；FS-17 四张：章级档案 / 观察项 / 书级摘要 / 书级流程） |
| [real-model.md](real-model.md) | 思考型模型的坑（并发、超时、429） |
