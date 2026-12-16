# 人物关系图谱：可回溯的关系时间线

> 目标：在人物特性抽取之外，再建一张**人物之间的关系图谱**，
> 并且这张图能**按时间回溯**：任意推到第 N 章，都看得到当时谁和谁是什么关系；
> 每条关系都能回答三个问题——**什么时候建立的、怎么建立的、在哪本书里建立的**。
>
> 分层与编号沿用现有约定：`FS-18` / `BU-18` / `IS-15`。
>
> **实现状态（M1–M7 已落地）**：契约 `contracts/relation.py`、
> 三张表（`chapter_relations` / `character_relations` / `book_relations`，其中
> `book_relations` 是**每本书一份**、已归并的书级图谱，跨扫描主体持久化）、章级抽取与校验、
> 跨章聚合与门槛、快照 / 历史 / 重建接口、detail 页关系 Tab（当前关系 + 图谱）、
> 合并进人物卡（预览十一栏）全部实现并有回归测试。
> 尚未实现：人工认领接口（见 §9.4），对方名字目前靠人物库别名自动解析。
> 章节优先链路的背景见《[人物特性提取：章节优先架构](./chapter-first-extraction-design.md)》。

---

## 目录

1. [现状与问题](#1-现状与问题)
2. [三个必须回答的问题](#2-三个必须回答的问题)
3. [时间模型](#3-时间模型)
4. [核心概念](#4-核心概念)
5. [契约设计](#5-契约设计)
6. [数据库设计（FS-18）](#6-数据库设计fs-18)
7. [抽取链路（BU-17 扩展）](#7-抽取链路bu-17-扩展)
8. [跨章聚合（BU-18）](#8-跨章聚合bu-18)
9. [图谱快照与回溯（IS-15）](#9-图谱快照与回溯is-15)
10. [合并到人物卡](#10-合并到人物卡)
11. [接口设计](#11-接口设计)
12. [页面设计](#12-页面设计)
13. [一致性与边界](#13-一致性与边界)
14. [成本](#14-成本)
15. [测试与验收](#15-测试与验收)
16. [实施路线](#16-实施路线)
17. [风险与对策](#17-风险与对策)

---

## 1. 现状与问题

### 1.1 关系目前只是人物卡上的三个字符串

`contracts/character.py`：

```python
class Relationship(BaseModel):
    """与其他角色的关系。"""

    target: str
    relation: str
    attitude: str | None = None
```

只有「对方是谁 / 是什么关系 / 什么态度」，**没有时间、没有出处、没有证据、没有变化**。

而且三条抽取链路都**不生产关系**：

| 位置 | 现状 |
|---|---|
| `character_library.py::build_card` | 写死 `relationships=[]`，抽取出来的关系没人填 |
| 章节链路 `ChapterProfile` | 只有故事线 + 观察项，没有「和谁」的维度 |
| `contracts/scan.py` | `EventKind` 有 `relation`（关系变化），但只是**事件**，从没聚合成边 |
| `app/fixtures.py` | 示例卡里手写了 2 条关系，仅用于演示 |

也就是说：**关系图谱现在等于不存在**，卡上那几条是人工填的静态文案。

### 1.2 为什么不能靠「再加一个观察维度」解决

章节链路的 `ChapterObservation` 是**单主体**结构：

```python
class ChapterObservation(BaseModel):
    kind: ObservationKind
    title: str
    detail: str
    quote: str
    ...
```

「他谨慎」属于一个人；「他和华生是挚友」是**两个人之间的**，
还要区分方向（A 对 B 的态度 ≠ B 对 A 的态度）。
把它塞进单主体观察项，跨章聚合时会丢失对方是谁、关系何时变了。

所以关系必须有自己的契约、自己的表、自己的聚合规则。

### 1.3 旧链路里那条 `relation` 事件怎么办

`character_events` 里的 `kind='relation'` 事件保留，但**只作为证据**，
不生成边：

- 旧链路（IS-13）的事件账本是「客观动作」清单，`relation` 事件是「他信任了谁」这类原子描述；
- 它没有对方的结构化字段（`target` 是自由文本），也没有关系类型，聚合不出稳定的边；
- 新链路（IS-14 的章节档案）已经有章节上下文，是更可靠的抽取单位。

**边界写清楚**：一条边只能来自 `chapter_relations`；
`character_events.kind='relation'` 可以在边详情里作为「补充证据」被引用，但不参与建边。

---

## 2. 三个必须回答的问题

用户的三问，正好对应三个字段组：

| 问题 | 答案落在哪 | 例子 |
|---|---|---|
| **什么时候建立的** | `material_id` + `from_chapter`（+ 可选 `until_chapter`） | 《血字的研究》第 2 章 |
| **怎么建立的** | `basis`（受控枚举）+ `change_kind` + `summary` + `quote` | `first_meeting`：「初次见面即认定对方的观察力」 |
| **在哪本书里建立的** | `material_id` → 书名；跨书**不合并** | 《血字的研究》与《四签名》是两条边 |

再加一层「后来怎么变的」，就是可回溯的全部信息：

```
《血字的研究》
  第 2 章  formed      first_meeting   初见，互相试探
  第 5 章  strengthened favor          共同破案后互相认可
  第 9 章  strained     conflict        因方法分歧起争执
《四签名》
  第 1 章  formed      employment       委托关系（另一条边）
```

拖动时间轴到「第 5 章」，图上是「互相认可」；
拖到「第 9 章」，同一条边变成「有裂痕」。**边是状态序列，不是一行静态记录。**

---

## 3. 时间模型

### 3.1 两条时钟，不要混

| 时钟 | 字段 | 用途 |
|---|---|---|
| **故事时间**（叙事顺序） | `material_id` + `chapter_no` + `scene_id` | 「什么时候建立的」——用户拖时间轴用的就是它 |
| **记录时间**（系统时间） | `created_at` | 排障、重扫审计，不参与界面回溯 |

只在界面上用故事时间。系统时间用于回答「这条结论是哪次扫描产出的」，
不用于「故事里什么时候」。

### 3.2 书与书之间不共享时间轴

不同作品是**各自独立的宇宙**：福尔摩斯 1881 年的伦敦和波洛 1930 年代的东方快车
没有可比的时间先后。所以：

- **时间轴的单位是「一本书」**，章节号只在同一 `material_id` 内可比；
- 跨书视图不是一条长轴，而是**多条泳道（lane）并排**，每条泳道一本书；
- 人物卡上的「关系」因此必须带 `material_id`——否则两条来自不同书的边会被误当成同一条。

> 这是设计里最容易被忽略的一条。一旦把跨书章节号拼成一条全局轴，
> 「第 1 章」会出现好几次，回溯结果就是错的。

### 3.3 同一本书内的章序就是可信的时间线

章节链路已经把「时间」做成了可判定的结构：
`character_chapter_profiles(character_id, material_id, chapter_no)`。
故事内日历（`time_marker`）只在少数文本里有，**不作为主轴**：

- 有确切年份 → 显示在边详情里（「1878 年，第 3 章」）；
- 没有 → 只显示章节。不猜。

---

## 4. 核心概念

```
                  ┌──────────────────────────────┐
   一本书           │  chapter_relations            │  章级原始观察（可重跑替换）
   ────────►       │  一章 × 一对人 × 一次变化      │
                  └──────────────┬───────────────┘
                                 │  规则聚合（BU-18）
                                 ▼
                  ┌──────────────────────────────┐
                  │  character_relations          │  人物级关系状态（版本化）
                  │  from_chapter … until_chapter │
                  └──────────────┬───────────────┘
                                 │  按书合并归一 / 落库
                                 ▼
                  ┌──────────────────────────────┐
                  │  book_relations               │  每本书一份的完整关系图谱
                  │  material_id + 归并后状态      │  （不挂扫描主体，持久化）
                  └──────────────┬───────────────┘
                                 │  按 at_chapter 取快照
                                 ▼
                  ┌──────────────────────────────┐
                  │  RelationGraph（节点 + 边）     │  ↔  前端图 / 合并预览
                  └──────────────────────────────┘
```

### 4.1 节点（Node）

| 类型 | 标识 | 说明 |
|---|---|---|
| 已入库人物 | `character_id` | 能在 `characters` / `character_cards` 里对上 |
| 未解析人物 | `name:<material_id>:<规范名>` | 书里出现、但还没建人物条目 |

未解析人物**照样进图**，用灰色节点表示，允许之后人工「认领」绑到某个 `character_id`。
不认领也不影响回溯——它只是没有人物卡而已。

### 4.2 边（Edge = 一对人 + 一本书）

边的身份：

```
edge_key = (character_id, target_key, material_id)
```

- **有方向**：A→B 是「A 对 B 的关系」，B→A 单独存。态度天然不对称
  （「他信任华生」不等于「华生信任他」）。
  图上的箭头就是这个方向；两边都抽到时是两条相反的边。
  连线上写的是 `label`（夫妻 / 母女 / 教母 / 主仆 / 旧识…），不是粗粒度的类型枚举。
- **两端都是变量**：抽取时同时记录 `source`（这一端）与 `target`（另一端），
  因此图上不只有主人公的关系，也有其他人之间的关系（华生 → 雷斯垂德）。
  `source` 缺省为本次扫描的视角人物。
- **只画有名字、对情节有作用的人**：无名角色（被害者、公爵、男佣人、秘书）、
  机构代号（AOC）、车厢号 / 地名都在抽取与读取时被挡掉。
- **同一人的不同写法归并**：异体字（索妮亚 / 索妮娅）、前两字相同的三字名
  （麦克此 / 麦克昆 → 赫克托麦克昆）、「太太 / 夫人」指向唯一同姓全名
  （阿姆斯特朗太太 → 索妮娅阿姆斯特朗）。
- **同名一家人要拆开**：家族姓氏（阿姆斯特朗）不能单独成节点——
  按上下文拆成「阿姆斯特朗上校 / 阿姆斯特朗太太 / 阿姆斯特朗家」，
  音译错字（阿姆思特朗家）归并到正确写法；有全名时优先用全名。
- **数据按书、视图按人**：状态虽然是在「扫描某个人物」时产出的，但它属于**这本书**。
  查询时不再按扫描主体过滤——任何人物打开这本书，看到的都是同一张网络，
  只是把**自己**画成中心节点。没亲自扫过这本书的人物（比如华生）也能看。
- **不跨书**：`material_id` 是身份的一部分。
- **版本化**：一条边由若干**状态区间**组成，不是一个静态值。

### 4.3 状态（State）

```python
RelationState(
    from_chapter=2, until_chapter=4,
    relation_type="friend", polarity="positive",
    change_kind="formed", basis="first_meeting",
    summary="初见即互相认可对方的观察力",
)
RelationState(
    from_chapter=5, until_chapter=None,     # 仍未结束
    relation_type="friend", polarity="positive",
    change_kind="strengthened", basis="favor",
    summary="共同破案后成为长期合作者",
)
```

`change_kind` 受控枚举：

| 值 | 含义 | 是否产生新状态 |
|---|---|---|
| `formed` | 关系建立 | ✅ |
| `strengthened` | 加深 / 更信任 | ✅ |
| `strained` | 出现裂痕 | ✅ |
| `broken` | 破裂 / 决裂 | ✅ |
| `restored` | 修复 | ✅ |
| `sustained` | 只是再次出现，没有变化 | ❌ 只延展 `until_chapter`、追加证据 |

「什么时候建立的」= 该边**第一条** `formed` 状态的 `from_chapter`。
「怎么建立的」= 那条状态的 `basis` + `summary` + `quote`。

### 4.4 关系类型（受控枚举）

模型最容易在这里漂移（「朋友 / 好友 / 挚友 / 知己」各写一个）。
所以**类型进枚举，措辞进 `label`**：

| `relation_type` | 中文 | 典型 basis |
|---|---|---|
| `kinship` | 亲属 | `kinship` |
| `friend` | 朋友 | `first_meeting` / `favor` |
| `colleague` | 同僚 / 同事 | `employment` / `shared_secret` |
| `superior` | 上级 | `employment` |
| `subordinate` | 下属 | `employment` |
| `patron` | 委托 / 恩主 | `employment` / `favor` |
| `mentor` | 师承 | `first_meeting` |
| `rival` | 竞争 | `conflict` |
| `adversary` | 对手 | `conflict` |
| `enemy` | 敌人 | `conflict` / `betrayal` |
| `romantic` | 情感 | `first_meeting` / `favor` |
| `acquaintance` | 相识 | `first_meeting` |
| `other` | 其他 | `other` |

`basis`（怎么建立的）：

```
first_meeting / kinship / employment / favor / conflict /
betrayal / shared_secret / reconciliation / other
```

`polarity`：`positive` / `neutral` / `negative`——决定图上颜色，不参与语义判断。

---

## 5. 契约设计

新增 `contracts/relation.py`（与 `chapter_profile.py` 平级）：

```python
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class RelationType(str, Enum):
    KINSHIP = "kinship"
    FRIEND = "friend"
    COLLEAGUE = "colleague"
    SUPERIOR = "superior"
    SUBORDINATE = "subordinate"
    PATRON = "patron"
    MENTOR = "mentor"
    RIVAL = "rival"
    ADVERSARY = "adversary"
    ENEMY = "enemy"
    ROMANTIC = "romantic"
    ACQUAINTANCE = "acquaintance"
    OTHER = "other"


RELATION_TYPE_LABELS: dict[str, str] = {
    "kinship": "亲属", "friend": "朋友", "colleague": "同僚",
    "superior": "上级", "subordinate": "下属", "patron": "委托",
    "mentor": "师承", "rival": "竞争", "adversary": "对手",
    "enemy": "敌人", "romantic": "情感", "acquaintance": "相识",
    "other": "其他",
}

ChangeKind = Literal[
    "formed", "strengthened", "strained", "broken", "restored", "sustained"
]
BasisKind = Literal[
    "first_meeting", "kinship", "employment", "favor", "conflict",
    "betrayal", "shared_secret", "reconciliation", "other",
]
Polarity = Literal["positive", "neutral", "negative"]


class RelationObservation(BaseModel):
    """**章级**原始观察：这一章里，他和某个人的关系发生了什么。"""

    relation_id: str
    character_id: str
    material_id: str
    chapter_no: int = 0
    chapter_title: str = ""
    target_name: str                # 原文里的称呼（规范化后）
    target_character_id: str | None = None
    relation_type: RelationType = RelationType.OTHER
    label: str = ""                 # 「挚友」「老搭档」这类具体说法
    attitude: str = ""
    polarity: Polarity = "neutral"
    change_kind: ChangeKind = "sustained"
    basis: BasisKind = "other"
    summary: str = ""
    quote: str = ""
    scene_id: str = ""
    strength: Literal["certain", "uncertain"] = "certain"
    created_at: str = ""


class RelationState(BaseModel):
    """**聚合后**的一个状态区间：从某一章起，这条边处于某种状态。"""

    state_id: str
    character_id: str
    material_id: str
    target_name: str
    target_character_id: str | None = None
    relation_type: RelationType = RelationType.OTHER
    label: str = ""
    attitude: str = ""
    polarity: Polarity = "neutral"
    change_kind: ChangeKind = "formed"
    basis: BasisKind = "other"
    summary: str = ""
    from_chapter: int = 0
    until_chapter: int | None = None      # None = 到书末仍未结束
    evidence: list[dict[str, str]] = Field(default_factory=list)  # {quote, source}
    created_at: str = ""


class RelationEdge(BaseModel):
    """图上的边：一条边 + 它当前的状态。"""

    source: str                     # character_id 或 name:<...>
    target: str
    target_name: str
    material_id: str
    material_title: str = ""
    state: RelationState
    history: list[RelationState] = Field(default_factory=list)


class RelationGraph(BaseModel):
    """某一本书、某一章时点的关系快照。"""

    character_id: str
    material_id: str = ""
    material_title: str = ""
    at_chapter: int = 0
    chapters_total: int = 0
    nodes: list[dict[str, str]] = Field(default_factory=list)   # {id, name, kind}
    edges: list[RelationEdge] = Field(default_factory=list)
```

### 5.1 人物卡上的 `Relationship` 如何扩展（向后兼容）

不新建人物卡字段，只给现有的三元组**追加可选字段**，旧卡照常反序列化：

```python
class RelationChange(BaseModel):
    chapter_no: int = 0
    change_kind: ChangeKind = "formed"
    summary: str = ""
    quote: str = ""


class Relationship(BaseModel):
    target: str
    relation: str
    attitude: str | None = None
    # ── 以下为关系图谱引入，全部可选，旧卡不受影响 ──
    material_id: str | None = None
    since_chapter: int | None = None
    status: Literal["active", "ended", "tentative"] = "active"
    polarity: Polarity = "neutral"
    evidence: list[Evidence] = Field(default_factory=list)
    history: list[RelationChange] = Field(default_factory=list)
```

---

## 6. 数据库设计（FS-18）

与 `chapter_observations` → `material_facts` 同构：**原始观察一张表，人物级聚合状态一张表**；
另有一张 `book_relations` 保存每本书一份、跨扫描主体归并后的书级图谱。
理由和章级档案一样——原始观察要被重跑整章替换，聚合结果要被 SQL 直接查。

### 6.1 `chapter_relations`（章级原始观察）

```sql
CREATE TABLE IF NOT EXISTS chapter_relations (
    relation_id        TEXT PRIMARY KEY,
    character_id       TEXT NOT NULL,
    material_id        TEXT NOT NULL,
    chapter_no         INTEGER NOT NULL DEFAULT 0,
    chapter_title      TEXT NOT NULL DEFAULT '',
    target_name        TEXT NOT NULL,
    target_character_id TEXT,
    relation_type      TEXT NOT NULL DEFAULT 'other',
    label              TEXT NOT NULL DEFAULT '',
    attitude           TEXT NOT NULL DEFAULT '',
    polarity           TEXT NOT NULL DEFAULT 'neutral',
    change_kind        TEXT NOT NULL DEFAULT 'sustained',
    basis              TEXT NOT NULL DEFAULT 'other',
    summary            TEXT NOT NULL DEFAULT '',
    quote              TEXT NOT NULL DEFAULT '',
    scene_id           TEXT NOT NULL DEFAULT '',
    strength           TEXT NOT NULL DEFAULT 'certain',
    created_at         TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_chrel_char_order
    ON chapter_relations(character_id, material_id, chapter_no);
CREATE INDEX IF NOT EXISTS idx_chrel_pair
    ON chapter_relations(character_id, material_id, target_name);
```

**幂等**：`relation_id = sha1(character_id:material_id:chapter_no:target_name:change_kind)[:16]`。
同一章重跑 → 先删本章再写，不会叠加。
（这是 `_write_facts` 踩过的坑：`fact_id` 留空会让 N 条互相覆盖。）

### 6.2 `character_relations`（关系状态）

```sql
CREATE TABLE IF NOT EXISTS character_relations (
    state_id            TEXT PRIMARY KEY,
    character_id        TEXT NOT NULL,
    material_id         TEXT NOT NULL,
    target_name         TEXT NOT NULL,
    target_character_id TEXT,
    relation_type       TEXT NOT NULL DEFAULT 'other',
    label               TEXT NOT NULL DEFAULT '',
    attitude            TEXT NOT NULL DEFAULT '',
    polarity            TEXT NOT NULL DEFAULT 'neutral',
    change_kind         TEXT NOT NULL DEFAULT 'formed',
    basis               TEXT NOT NULL DEFAULT 'other',
    summary             TEXT NOT NULL DEFAULT '',
    from_chapter        INTEGER NOT NULL DEFAULT 0,
    until_chapter       INTEGER,
    evidence            TEXT NOT NULL DEFAULT '[]',
    created_at          TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_crel_char_work
    ON character_relations(character_id, material_id);
CREATE INDEX IF NOT EXISTS idx_crel_span
    ON character_relations(character_id, material_id, from_chapter, until_chapter);
```

`until_chapter IS NULL` 表示「到书末仍未结束」。
**不要用 `-1` 之类哨兵值**——SQL 里 `NULL` 语义才是「未结束」，前端也少一次翻译。

### 6.3 迁移

与 FS-16 / FS-17 同构：`relation_migrations()` 走 `CREATE TABLE IF NOT EXISTS`，
挂进 `Database` 的迁移链；不需要重建库。

### 6.4 为什么不用图数据库

- 节点规模是**一本书几十人**，边是几百条——SQLite 足够；
- 回溯查询本质是「按章过滤 + 每对取最后一条状态」，一条带窗口函数的 SQL 就够；
- 引入图数据库会让「唯一连接、同一事务边界」这条约定破功
  （见 `docs/data-model.md` §1），备份/迁移/Electron 打包都要多一份负担。

---

### 6.3 `book_relations`（每本书一份的书级图谱）

书级图谱**不挂在某个扫描主体下**：把这本书所有主体的章级观察合在一起，
按别名 / 家族称谓 / 音译归并后写进 `book_relations`（`material_id` 为归属键，
`state_id` 由 `book_state_id_for(material_id, source, target, from_chapter)` 生成）。
它是「每本书各自一张图」的持久化来源：`GET /relations` 与合并预览都会读这张表；
旧库首次访问时按章级观察懒重建一次，`POST /relations/rebuild` 会同步刷新。
清空某本书的扫描会清掉它的书级图谱，再按剩余观察重建。

---

## 7. 抽取链路（BU-17 扩展）

### 7.1 复用章级那次模型调用，不新增调用

章节链路的关键优势是「一章一次调用、一次产出全部维度」。
关系也应该搭这趟车：

```
章级抽取（已有 1 次调用）
  ├─ story_line / turning_point
  ├─ speech_habits / thinking_patterns / behavior_habits
  ├─ values / worldview / life_philosophy
  ├─ strengths / weaknesses
  └─ relations[]            ★ 新增
```

代价只是提示词多约 300~400 token，**调用数不变**（32 章书仍是 33 次）。
如果做成独立阶段，就是 N 章多 N 次调用——同一段原文读两遍，没必要。

### 7.2 提示词新增第九节

`chapter_prompts.py` 的 `CHAPTER_PROMPT` 增加：

```
九、**人物关系**（relations，最多 {max_items} 条）
  这一章里，他和**谁**的关系**发生了什么**。
  只写这一章真实发生的变化；只是同框出现不算。

  每条给：
  · target：对方在原文里的称呼（照原文写，不要换成昵称）
  · relation_type：从固定清单里选一个
      kinship / friend / colleague / superior / subordinate / patron /
      mentor / rival / adversary / enemy / romantic / acquaintance / other
  · change_kind：formed（初次建立）/ strengthened（加深）/ strained（裂痕）/
      broken（破裂）/ restored（修复）/ sustained（只是再次出现）
  · basis：怎么变成这样的
      first_meeting / kinship / employment / favor / conflict /
      betrayal / shared_secret / reconciliation / other
  · polarity：positive / neutral / negative
  · summary：一句话说清发生了什么
  · quote：逐字原文（必须能在本章原文里原样找到）

  ※ 「他信任华生」不是关系变化；「他把唯一的备用枪交给华生」才是——
    后者有动作、有代价。
```

输出 JSON 增加：

```json
"relations": [
  {
    "target": "华生",
    "relation_type": "friend",
    "label": "搭档",
    "change_kind": "formed",
    "basis": "first_meeting",
    "polarity": "positive",
    "summary": "初见即认可对方的观察力，决定合租并合作",
    "quote": "……"
  }
]
```

版本号：`PROMPT_VERSION` → `chapter-v4`、`ALGORITHM_VERSION` → `chapter-algo-v4`
（两者都进缓存键，不升会读到不含关系的旧章节档案）。

### 7.3 校验（在 `_KIND_FIELDS` 之外单独走一套）

关系的校验比观察项多三条硬规则：

| 规则 | 做法 | 为什么 |
|---|---|---|
| **两端像人名** | `is_plausible_person_name()`：拦数字 / 「号」「的」/ 国家 / 泛称 / 无名角色 / 机构缩写；单独的称谓拦，但保留「阿姆斯特朗上校」这类称呼 | 防「十五号的英国」「被害者」「ＡＯＣ」变成节点 |
| **家族去歧义** | 摘要里出现 ≥2 种称谓时，按摘要把裸姓补成「姓 + 称谓」 | 「阿姆斯特朗」拆成上校 / 太太 / 家 |
| **引文逐字** | `quote in chapter_text`，否则丢引文保留条目 | 复用现有铁律 |
| **对方真在本章出现** | `find_mentions(chapter_text, aliases + [target])` 命中 | 防「把别章的人安到这一章」 |
| **不能是自己** | `target` 归一到本人别名集则丢弃 | 防「他和自己关系紧张」 |
| **枚举合法** | 非法枚举值降级为 `other` / `sustained` | 模型偶尔会自造类型 |
| **同章去重** | `(target, change_kind)` 重复只留第一条 | 模型会复读 |

对方名字归一化：

1. 原文称呼 → `canonical_token()`（复用 `presence_index`，处理「福尔摩斯先生」「Holmes」）；
2. 再用 `build_alias_map` 去撞人物库条目；
3. 撞上 → `target_character_id`；撞不上 → `target_character_id=None`，图上做未解析节点。

**这一步不能省**：不做归一化，同一本书里「华生」「华生医生」「Watson」
会变成三条边。

### 7.4 与章节断点续作的关系

关系观察和章级档案**同一个事务、同一次落库**：

```
replace_profile(profile, observations)   →  同章替换
replace_relations(character, material, chapter_no, relations)
```

已经扫完的章节不会因为新增关系维度而自动重算——
版本号升级会让缓存整体失效（`digest_key` 参与 `PROMPT_VERSION`），
用户点一次「断点继续扫描」即可补齐，不会重跑别的章。

---

## 8. 跨章聚合（BU-18）

聚合是**规则**，不是模型调用——和人物特性聚合同一个理由：
「这条关系稳不稳」= 「它在几章里出现过」，是可判定的事实。

### 8.1 状态切分算法

```python
def aggregate(character_id, material_id) -> list[RelationState]:
    rows = store.list_chapter_relations(character_id, material_id)   # 按 chapter_no 升序
    states: list[RelationState] = []
    for (target_key, rows_of_pair) in group_by_target(rows):
        current: RelationState | None = None
        for row in rows_of_pair:                       # 章号升序
            if row.change_kind in ("formed", "strengthened", "strained",
                                   "broken", "restored"):
                if current is not None:
                    current.until_chapter = row.chapter_no - 1
                current = open_state(row)              # 以本章为起点
                states.append(current)
            else:                                       # sustained
                if current is None:                     # 没有起始就出现的提及
                    current = open_state(row, change_kind="formed")
                    states.append(current)
                else:
                    current.until_chapter = None        # 继续有效
                    current.evidence = merge_evidence(current.evidence, row.quote)
    return states
```

要点：

- **一条边可以有多个区间**，但任意两段不重叠（一个状态结束才开下一个）；
- `until_chapter = row.chapter_no - 1`：第 5 章变成裂痕，那「友好」就持续到第 4 章；
- `sustained` 只延长有效期、追加证据，**不产生新状态**——否则一次寒暄就是一次「关系变化」。

### 8.2 门槛：什么样的关系算数

和观察项门槛同构，但按**关系性质**分两类：

| 类型 | 门槛 | 理由 |
|---|---|---|
| **结构性关系**（`kinship` / `employment` / `superior` / `subordinate` / `patron` / `mentor`） | **1 章**即可 | 亲属、雇佣、师承是事实，出现一次就成立 |
| **情感性关系**（`friend` / `enemy` / `romantic` / `rival` / `adversary` / `colleague`） | **≥2 章** | 只在一章出现可能只是同框或一次摩擦 |
| 起因是**亲属 / 雇佣 / 共同秘密 / 和解**（`basis`） | **≥1 章** | 结构性事实：揭底章交代一次就成立，比如「众人都与阿姆斯特朗一家有关」 |
| **既有关系**（`change_kind=sustained`） | **≥1 章** | 它不是一次互动，而是本章明确交代的事实；群像揭底章一次说清十几对关系是常态 |
| `acquaintance` / `other` | **≥2 章** | 弱关系，宁缺毋滥 |

未达门槛的进 `weak_relations`，**单独展示、不画进主图**——
和观察项的 `weak` 区语义一致：让人判断，而不是系统替他决定「他们没关系」。

### 8.3 关系类型的跨章归并

同一对人在不同章可能写「朋友」和「同僚」。
这里**不做模型级同义归并**（不像标题归并），规则只有一条：

> 同类（`polarity` 相同、类型都属于情感性）→ 沿用**首个状态**的类型，
> 后续只更新 `label` / `summary`；跨类（正→负）必须产生新状态。

理由：类型漂移多半是模型措辞不稳定，真变化由 `change_kind` 明确标记。
强行让模型再归并一次，既多一次调用，又可能把「关系破裂」抹平。

---

## 9. 图谱快照与回溯（IS-15）

### 9.1 快照查询（一条 SQL）

「第 N 章时，这个人跟谁是什么关系」：

```sql
SELECT *
FROM character_relations
WHERE character_id = :cid
  AND material_id  = :mid
  AND from_chapter <= :at_chapter
  AND (until_chapter IS NULL OR until_chapter >= :at_chapter)
ORDER BY from_chapter;
```

每个 `(target_name, relation_type)` 在结果里最多一行（区间不重叠保证），
直接就是快照的边集。**不需要在 Python 里重放历史。**

### 9.2 图构建

```
nodes = [本人] + [每条边的 target]
edges = 快照状态
历史  = 同一 target 的全部状态（升序），供右侧详情的时间线用
```

`at_chapter=0` 或省略 → 取**书末**（最新状态），这是默认视图。

### 9.3 回溯的两种视角

| 视角 | 含义 | 用途 |
|---|---|---|
| **时点视图**（默认） | 拖到第 N 章，只看当时有效的状态 | 「他这时认识谁」 |
| **建立视图** | 只显示每条边**第一次** `formed` 的那一章 | 「关系网是怎么长出来的」 |

建立视图是「怎么建立的」最直观的回答：把滑杆从第 1 章拖到最后一章，
边一条条出现，出现的那一刻就是那张卡片上写的「初次见面 / 受雇 / 结怨」。

### 9.4 未解析人物（v1 的行为）

对方名字会先经 `build_aliases` / `canonical_token` 与**人物库条目**做归一：

- 能对上（名字或别名）→ `target_character_id` 有值，节点画成普通人物；
- 对不上 → 保留 `name:<资料>:<名字>` 节点，画成灰色，但不影响回溯。

**人工认领接口尚未实现**（列入后续里程碑）。在它落地之前，
把对方加进人物库的别名即可让图自动认出——
不需要重建章节，调一次「重算关系」就会重新解析。

---

## 10. 合并到人物卡

关系最终要能写进人物卡，走现有的**两步合并**（合并条目 → 重新归纳），不新增路径。

### 10.1 新增一个合并维度

`character_library.py`：

```python
# MERGE_DIMENSIONS 追加
("relation", "关系", "关系",
 "稳定的人物关系：和谁、什么关系、从哪一章起、怎么变成现在这样",
 "relations"),
```

`_card_by_dimension` 追加：

```python
"relation": [
    f"{r.target}：{r.relation}" + (f"（第 {r.since_chapter} 章起）" if r.since_chapter else "")
    for r in card.relationships
],
```

`_MergedCard` 追加 `relations: list[_MergedEntry]`，`_apply_merge` 按 `target` upsert：

- 已有同名 → 保留原 `evidence` / `history`，只更新 `relation` / `attitude`；
- 新增 → 从 `_FACT_TO_DIM` 对应的关系事实里回填 `material_id` / `since_chapter` / `evidence`。

### 10.2 合并预览多一栏

`MERGE_GROUPS` 追加 `("关系", ("relation",))`，合并预览多一栏，
合并进度清单（前端 `renderMergeSteps`）同步加「关系」。

### 10.3 合并是「并入」，不是「替换」

关系与人物特性走同一条两步流程（合并条目 → 重新归纳），但写入语义必须是**并集**：

- 模型返回的关系按对方名字 upsert（更新措辞，保留 `material_id` / `since_chapter` / `history`）；
- **模型没返回的旧关系原样保留**——只扫了新书时，旧书的关系不能被覆盖掉。

这一条有专门的回归测试（`test_apply_merge_unions_relations_instead_of_replacing`）。

### 10.4 只合并稳定关系

提示词里明确：**只写 `status='active'` 的稳定关系**，
一次性互动、已结束的短期关系不写进人物卡——
人物卡是「这个人是什么样的人」，不是「他和每个人打过几次交道」。
完整历史留在图谱里，随时可查。

---

## 11. 接口设计

### 11.1 关系图快照

```http
GET /api/library/characters/{cid}/relations
    ?material_id=m1
    &at_chapter=5
```

```json
{
  "character_id": "holmes",
  "material_id": "m1",
  "material_title": "血字的研究",
  "at_chapter": 5,
  "chapters_total": 14,
  "works": [
    {"material_id": "m1", "title": "血字的研究", "chapters_total": 14},
    {"material_id": "m2", "title": "四签名", "chapters_total": 12}
  ],
  "nodes": [
    {"id": "holmes", "name": "福尔摩斯", "kind": "self"},
    {"id": "name:m1:华生", "name": "华生", "kind": "unresolved"}
  ],
  "edges": [
    {
      "source": "holmes",
      "source_name": "福尔摩斯",
      "target": "name:m1:华生",
      "target_name": "华生",
      "material_id": "m1",
      "state": {
        "state_id": "…",
        "relation_type": "friend",
        "label": "搭档",
        "polarity": "positive",
        "change_kind": "formed",
        "basis": "first_meeting",
        "summary": "初见即认可对方的观察力，决定合租",
        "from_chapter": 2,
        "until_chapter": 4,
        "evidence": [{"quote": "……", "source": "第2章"}]
      },
      "history": [
        {"from_chapter": 2, "change_kind": "formed", "summary": "初见"},
        {"from_chapter": 5, "change_kind": "strengthened", "summary": "共同破案后互相信任"}
      ]
    }
  ]
}
```

`works` 让前端直接渲染书本切换器，**前端不写死书目**。

错误码约定（与其它接口一致）：

| 情况 | 状态码 |
|---|---|
| 缺 / 错 `X-API-Key` | `401` |
| 人物不存在 | `404` |
| `at_chapter` 不是整数、`history` 缺必填参数 | `422` |
| 人物存在但没扫过书 | `200` + 空图（`nodes` 只有本人一个焦点节点） |

### 11.2 边详情（含完整历史）

```http
GET /api/library/characters/{cid}/relations/history
    ?material_id=m1&target_name=华生
```

### 11.3 只重算聚合（不调模型）

```http
POST /api/library/characters/{cid}/relations/rebuild
{"material_id": "m1"}
```

重建会同时刷新 `character_relations` 和该书的 `book_relations`。

用于：改了聚合门槛 / 人工认领了人物 / 只想刷新图，不想重扫。
因为聚合是纯规则，这个接口**秒级**返回。

### 11.4 关系随扫描自动产出

不新增「扫描关系」按钮。关系是章节扫描的产物：

```
POST /api/library/characters/{cid}/scan      ← 已有，产出关系
GET  /api/library/characters/{cid}/scan      ← 已有
```

`scan.chapter_ok` 事件里多带一个 `relations` 计数（本章抽到几条关系）；
每章落库后立刻按规则重建状态，所以前端随时取都能看到最新图。
清空扫描（`DELETE .../scan`）会一并清掉关系观察与状态。

---

## 12. 页面设计

人物卡 detail 页按「当前状态 → 提取 → 回溯 → 合并」组织，
关系相关有两个 Tab：**② 当前人物关系**（人物卡上已保存的关系）
与 **④ 提取的人物关系图谱**（按章节回溯），与人物特性完全对称：

```
① 当前人物特性   ② 当前人物关系   ③ 从书籍中提取   ④ 提取的人物关系图谱   ⑤ 合并到人物卡和关系图谱
```

最后一个 Tab 同时展示**人物卡的修改内容**（十一栏对比）与
**修改后的关系图谱**：图谱画的是所选书的**整本书关系网络**（来自持久化的
`book_relations`），高亮显示确认写入后人物卡上会有的关系；确认前不落库。

### 12.1 布局

```
┌──────────────────────────────────────────────────────────────┐
│ 《血字的研究》 ▾      第 [5] 章 / 14     ☐ 只看建立           │
│ ─────────●─────────────────────────────────────────────      │
│                                                              │
│      ┌──────────── 关系图 ────────────┐   ┌── 边详情 ─────┐  │
│      │                               │   │ 华生 · 搭档     │  │
│      │         ○ 雷斯垂德            │   │ 正 · 朋友       │  │
│      │            ╲                  │   │                │  │
│      │    ● 福尔摩斯 ── ○ 华生        │   │ 第 2 章 建立    │  │
│      │            ╱                  │   │ 初次见面        │  │
│      │         ○ 莫里亚蒂(虚线)      │   │ 「……」          │  │
│      │                               │   │                │  │
│      │  实线 进行中 · 虚线 已结束     │   │ 变化：          │  │
│      │  绿 正 · 灰 中性 · 红 负       │   │  2 章 建立      │  │
│      └───────────────────────────────┘   │  5 章 加深      │  │
│                                          └────────────────┘  │
└──────────────────────────────────────────────────────────────┘
```

### 12.2 交互

| 操作 | 行为 |
|---|---|
| 拖时间轴 | 请求 `at_chapter=N` 快照；边随状态出现 / 变色 / 转虚线 |
| 切书 | 换 `material_id`，时间轴长度跟着变（**不同书不共享轴**） |
| 勾「只看建立」 | 每条边换回第一次 `formed` 的状态——看关系网怎么长出来的 |
| 点边 | 右侧显示：哪本书、第几章、怎么建立（basis + summary）、原文引用、完整变化时间线 |
| 点「变化时间线」中的某一章 | 边详情里列出每次变化（章号 + 变化 + 一句话） |
| 灰色节点 | 提示「未入库」，给出「认领为已有角色」入口 |
| 底部按钮 | 「下一步：合并到人物卡」→ 切到 Tab ③，预览里多「关系」一栏 |

### 12.3 图怎么画

不引入图形库（Electron 打包体积敏感，现有前端是零依赖原生 JS）。

**布局**：力导向（Fruchterman-Reingold）——节点两两排斥 + 关系吸引 +
碰撞半径，最后限制在画布内。

- **完全散开**：碰撞半径包含头像和名字的高度，20~30 个节点也不会互相压住；
- **归类**：用贪心模块度做社区发现，把「一伙人」圈成半透明背景圈，
  标注「某某 等 N 人」（如阿姆斯特朗圈、列车乘务圈）；
- 主人公额外受一点向心力，保持在画面中间附近；
- 初值是放射布局，结果是确定性的，不会每次刷新都抖到不同位置。

**视觉**：

- 边用二次贝塞尔曲线（相邻边交替向两侧弯，避免标签重叠），带同色箭头；
- `stroke-dasharray` 表示已结束；颜色取 `polarity`；
- 节点半径按度数放大，本人实心、未解析节点虚线描边；
- 文字带描边光晕，压在任何边上都可读。

**交互**（原生 SVG + pointer 事件，零依赖）：

| 操作 | 行为 |
|---|---|
| 滚轮 | 以光标为中心缩放（0.5×–3×） |
| 拖空白处 | 平移画布 |
| 拖节点 | 移动节点，相邻边与标签实时跟随 |
| 悬停节点 / 边 | 聚焦该节点及其相邻边，其余淡出 |
| 点击边 | 右侧打开边详情（书 / 章 / 怎么建立 / 变化历史） |
| ＋ / － / ⟲ | 放大 / 缩小 / 复位布局 |

节点位置按「节点集合」缓存：拖过之后拖动时间轴，位置不会跳回去；
拖节点时社区背景圈会跟着重算。
合并预览里的「修改后的关系图谱」复用同一套渲染，但数据来自整本书图谱
（`book_relations`，不只人物卡那几条），并高亮人物卡关系；可切换书、切换关系标签。

---

## 13. 一致性与边界

| 场景 | 处理 |
|---|---|
| **重扫同一章** | 先删该章 `chapter_relations` 再写，`relation_id` 稳定 → 幂等 |
| **版本升级** | `PROMPT_VERSION` 进缓存键，旧章重算；不必清库 |
| **人物改名 / 加别名** | 归一化用当前别名表；已落库的 `target_name` 是规范名，不随别名表回改（需要时跑 `rebuild`） |
| **同名不同人（跨书）** | `material_id` 是边身份的一部分，永不跨书合并 |
| **同名不同人（同书）** | 章级校验要求「对方在本章出现」，且归一化到别名集；仍冲突时进 `weak`，让人判断 |
| **未解析人物** | 保留 `name:` 节点，可人工认领；认领不跨书 |
| **关系方向** | 有向存储；UI 在双向都存在时合并成一条边，两端各标一次 |
| **一次性互动** | 情感类 ≥2 章门槛；未达门槛进 `weak_relations`，不上主图 |
| **删除资料** | `relation_store.delete_material(material_id)` 清理 `chapter_relations` / `character_relations` / `book_relations`（无外键级联，由存储层显式删除） |
| **删除人物** | 按 `character_id` 清理 `chapter_relations` / `character_relations`，并清掉其扫描过书籍的 `book_relations`（下次读取按剩余观察重建） |
| **旧 `relation` 事件** | 只作补充证据，不建边（见 §1.3） |
| **跨作品约束** | 图谱按书分泳道，与 `cross_work_constraints` 的语义一致：不同作品的人不进同一张图 |

---

## 14. 成本

| 项 | 变化 |
|---|---|
| 模型调用数 | **不变**（关系并入章级那次调用） |
| 章级提示词 | +约 350 token / 章（32 章书 ≈ +1.1 万 token，可忽略） |
| 章级输出 | +最多 4 条 relations / 章 |
| 聚合 | 纯 SQL + Python，百毫秒级 |
| 存储 | 每章最多 4 行，32 章书 < 130 行 |

对比「独立关系抽取阶段」：后者 32 章多 32 次调用、成本翻倍且同一段原文读两遍。
**结论：并入章级调用。**

---

## 15. 测试与验收

### 15.1 单元 / 链路测试

| 测试 | 断言 |
|---|---|
| 章级抽取 | 两章书产出 `chapter_relations`；`quote` 不在原文则被清空但条目不丢 |
| 对方校验 | 模型编一个本章没出现的人 → 整条丢弃 |
| 聚合·建立 | 首次出现 → 一条 `formed` 状态，`from_chapter` 正确 |
| 聚合·变化 | 第 5 章 `strained` → 上一状态 `until_chapter=4`，新状态 `from_chapter=5` |
| 聚合·提及 | 第 6 章 `sustained` → 不新增状态，只延展有效期 |
| 门槛 | 朋友关系只在 1 章出现 → 进 `weak_relations`，不进主图 |
| 回溯 | `at_chapter=1` 无边；`at_chapter=5` 有 2 条状态 |
| 跨书 | 两本书同名人物 → 两条独立边，不合并 |
| 幂等 | 同章重跑两次 → 行数不变，`state_id` 不变 |
| 合并 | 合并预览出现「关系」栏；写回后 `card.relationships` 带 `since_chapter` / `material_id` |
| 前端冒烟 | 时间轴滑杆按 `chapters_total` 渲染；边详情显示「书 / 章 / basis」 |
| **API 自动化**（`tests/test_relation_api.py`） | 鉴权 401 / 未知人物 404 / 参数 422、响应字段契约、回溯边界（0 / 超总章数 / 负数）、跨书隔离、重建幂等、清空语义、合并预览含「关系」栏 |

### 15.2 全本验收

拿一本真实长篇（30+ 章）跑一遍，人工抽查：

1. 主线关系是否齐全（主角与 5 个关键人物都有边）；
2. 建立章节是否与原文一致（抽查 10 条，逐条回原文核）；
3. 关系变化是否被识别（至少 2 次正→负或负→正）；
4. 误报率：同框即建边的比例应接近 0。

---

## 16. 实施路线

| 里程碑 | 内容 | 依赖 |
|---|---|---|
| **M1** | 契约 `contracts/relation.py`；`relation_store`（FS-18，后补 `book_relations` 书级图谱） | — |
| **M2** | 章级提示词 + `relations[]` 输出 + 校验（BU-17 扩展），版本号 +1 | M1 |
| **M3** | 聚合算法 + 状态区间 + 门槛 + weak 区（BU-18） | M1 |
| **M4** | `IS-15` 服务：快照查询、图构建、重建聚合、认领 | M2、M3 |
| **M5** | 接口：`/relations`（图快照）、`/relations/history`、`/relations/rebuild` | M4 |
| **M6** | detail 页关系 Tab：当前关系 + 时间轴图 + 边详情 | M5 |
| **M7** | 合并进人物卡：`MERGE_DIMENSIONS` / 预览十一栏 / `Relationship` 扩展 | M4 |
| **M8** | 全本实测、门槛调优、文档同步 | M6、M7 |

M1~M3 可以在不动前端的情况下先用测试跑通；M6 才需要重建 Electron 包。

**当前进度**：M1–M7 已完成（含回归测试与页面）；
M8 中的「全本实测 + 门槛调优」仍需用真实长篇跑一轮。

---

## 17. 风险与对策

| 风险 | 表现 | 对策 |
|---|---|---|
| **关系类型漂移** | 「朋友/挚友/知己」各写一个类型 | 类型进受控枚举，措辞进 `label`；非法值降级 `other` |
| **一次性互动被当关系** | 擦肩而过也建一条边 | 情感类 ≥2 章门槛 + `weak` 区；提示词要求「有动作、有代价」 |
| **张冠李戴** | 把别章的人安到这一章 | 章级校验：对方必须在本章原文出现 |
| **同名混淆** | 「上校」「医生」指代不明 | 归一化 + 未解析节点；冲突进 weak，人工认领 |
| **跨书误合并** | 两本书的同名角色成一条边 | `material_id` 进边身份，永不跨书合并 |
| **关系方向丢失** | A 对 B 和 B 对 A 混成一条 | 有向存储；UI 双端各标一次 |
| **回滚不了** | 重扫把历史状态冲掉 | 章级原始观察是唯一输入，聚合可随时 `rebuild` |
| **图太大看不清** | 一本书几十人全画上 | 默认只画当前章有效 + 与本人同章出现过的；其余折叠 |
| **成本失控** | 单独加一轮关系抽取 | 并入章级调用，调用数不变 |

---

## 附：与现有文档的分工

| 文档 | 关系 |
|---|---|
| 《[数据模型](./data-model.md)》 | `FS-18` 三张表已写入（「十七张表」，含 FS-17 四张、FS-16 四张等） |
| 《[章节优先提取](./chapter-first-extraction-design.md)》 | 本文是它的**下游扩展**：章节档案多一类 `relations[]`（已落地） |
| 《[Web 客户端](./web-ui.md)》 | detail 页现为五 Tab（「当前人物关系」+「人物关系图谱」） |
| 《[深度扫描设计](./character-scan-design.md)》 | 旧链路的 `relation` 事件只作证据，不建边（见 §1.3） |
