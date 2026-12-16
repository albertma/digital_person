# 书本故事重演（Book Story Remix）设计

> **状态：设计稿，尚未实现（M1–M7 待排期）。**
> 当前代码与数据库仍是 17 张表；本文新增的 FS-19 4 张表、BU-19 / IS-16 模块均为待实现规划。
>
> 目标：上传一本书（例如《血字的研究》）后，自动提取**故事梗概**、**全书角色特性**与**导演方案**；
> 让这份导演方案驱动现有故事引擎，并支持**换角重演**——
> 用波洛替换福尔摩斯，与书中其余角色交流、查案，演绎出一个新的故事。

分层与编号沿用现有约定：

| 层 | 编号 | 模块 | 职责 |
|---|---|---|---|
| FS | FS-19 | `core/fs/book_story_store/` | 故事包、角色表、导演方案、章节节拍的持久化 |
| BU | BU-19 | `core/bu/book_story_adaptation/` | 故事摘要 / 角色特性 / 导演方案抽取；角色卡适配与换角编译 |
| IS | IS-16 | `core/integration/book_story_remix.py` | 提取任务编排、换角创建故事、接入现有 IS-03 故事主循环 |

> 本模块**不依赖先对某个人物做深度扫描**：直接读 `materials.content` 即可产出完整故事包。
> 如果这本书已经通过章节扫描生成了 `book_chapter_summaries` / `book_story_flows`，
> 则优先复用已有结果；角色关系可复用 `book_relations`，没有则由角色抽取阶段一并产出。

---

## 1. 现状与缺口

现有系统已经具备：

- **书级故事**：`book_chapter_summaries`（每本书每章摘要）与 `book_story_flows`
  （每本书的 `synopsis` + `key_points`）；
- **人物卡**：已发布人物卡（如 `holmes_canon_v1`、`poirot_canon_v1`）；
- **故事引擎**：`Scenario` + `Beat` 模板 + `NarrativeDirector` + `WorldState` +
  `CharacterRuntime` + `StoryRenderer`；
- **书架到人物**：章节扫描、人物关系图谱、合并进人物卡。

缺口：

1. **没有“从一本书直接抽出整个故事包”的入口**：  
   现有扫描是“选一个人物 → 扫全书”，不会自动把书中所有有名有姓的角色都总结成可演出的角色表；
2. **没有动态导演**：`Scenario` / `Beat` 模板目前是内置常量
   （`orient_express` / `default`），不能从某本书的章节结构生成；
3. **没有换角机制**：故事引擎只认已发布人物卡，不能把“原著角色 A 的位置”交给另一张人物卡 B，
   同时保留 B 自己的人格和方法论；
4. **书中路人角色无法上场**：`StoryImprovisationService` 会跳过没有人物卡的 id。

新模块补齐这四件事，但不重造故事引擎。

---

## 2. 核心概念

### 2.1 书本故事包（BookStoryPack）

一本书对应一个故事包：

```
BookStoryPack
├── story_flow        ← 复用 book_story_flows：synopsis + key_points
├── chapter_summaries ← 复用 book_chapter_summaries：每章摘要 + 落点
├── cast              ← 新表 book_story_cast：全书角色及特性
└── director          ← 新表 book_story_director(s) + book_story_beats：
                         导演风格、目标、开场、规则、章节节拍、初始线索/事实
```

### 2.2 书中角色（BookCastMember）

不是已发布人物卡，而是**书内角色摘要**；只有需要上场时才编译成运行时人物卡。

```python
class BookCastMember(BaseModel):
    cast_id: str                  # cast_<material_id>_<name_hash>
    material_id: str
    name: str
    aliases: list[str] = []
    narrative_role: str = ""      # protagonist / detective / narrator / suspect / victim / patron / witness / other
    importance: Literal["protagonist", "major", "minor"] = "minor"
    first_chapter: int = 0

    summary: str = ""             # 一句话人物定位
    traits: list[CastTrait] = []  # {name, detail, intensity, evidence}
    reasoning_style: str = ""     # 思考 / 推理方式
    speech_style: str = ""        # 说话习惯、口癖
    behavior_style: str = ""      # 行为习惯、压力反应
    motivations: list[str] = []
    worldview: str = ""
    knowledge: list[str] = []     # 擅长 / 知道什么
    relationships: list[CastRelation] = []  # {target, relation, attitude}
    evidence: list[Evidence] = [] # 原文引用 + 章节出处
```

### 2.3 导演方案（BookDirectorPlan）

“提取出一个导演”不是再写一个 Director 类，而是抽出一份**导演卡 + 章节骨架 + 初始世界状态**，
交给现有 BU-06 `NarrativeDirector` 执行。

```python
class BookDirectorBeat(BaseModel):
    index: int
    name: str                     # 章名（来自目录）
    must_happen: str              # 这一章必须发生什么（只写事件，不写台词）
    guidance: str = ""            # 导演调度提示
    is_turning_point: bool = False
    key_cast_ids: list[str] = []  # 本章关键角色（存 cast_id，不写死名字）
    likely_clues: list[str] = []  # 本章预计出现的关键线索 / 物证
    likely_facts: list[str] = []  # 本章预计确立的事实

class BookDirectorPlan(BaseModel):
    material_id: str
    title: str
    director_style: str = ""      # 导演风格：如「本格推理，线索公平，先勘查再问询」
    director_prompt: str = ""     # 追加给 NarrativeDirector 的特别要求
    premise: str = ""
    goal: str = ""                # 故事目标，如「查明血字公寓命案的真凶」
    opening_scene: Scene          # 开场地点 / 时间 / 天气 / 在场 cast_id
    narrative_rules: list[str] = []
    evidence_policy: Literal["shared", "private"] = "shared"
    initial_facts: list[str] = []
    initial_clues: list[Clue] = []
    beats: list[BookDirectorBeat] = []
    version: str = "1"
```

### 2.4 换角（Cast Replacement）

```python
class CastReplacement(BaseModel):
    from_cast_id: str             # 原著角色，如 holmes 的 cast_id
    to_character_id: str          # 替换者，如 poirot_canon_v1（已发布人物卡）

class RemixRequest(BaseModel):
    material_id: str
    replacements: list[CastReplacement] = []
    title: str | None = None
    goal: str | None = None
    allow_canon_deviation: bool = True
```

语义必须写清楚：

- **替换的是叙事位置，不是人格**：
  波洛占据“福尔摩斯”在原著结构里的位置（与华生同住、被雷斯垂德求助、负责查案），
  但思考方式、口癖、知识边界、OOC 判定全部用**波洛自己的卡**；
- 原角色（福尔摩斯）从本书重演中移除，不再作为 NPC 出现；
- 其余书中角色保留自己的人格与关系；他们对“这个位置”的初始态度可从原著关系继承，
  后续由导演和世界状态按实际互动推进；
- 未替换的书中角色用 `CastCardCompiler` 编译成临时运行时卡；
  替换者用已发布人物卡；不把临时角色写进用户的 `character_cards`。

---

## 3. 数据模型（FS-19）

现有 FS-17 的两张书级表继续承担“书的故事文本”：

- `book_chapter_summaries`：每章摘要 / 落点
- `book_story_flows`：`synopsis` + `key_points`

新增 4 张表：

### 3.1 `book_story_packs` —— 故事包清单 / 缓存 / 任务状态

| 列 | 含义 |
|---|---|
| `material_id` | PK，一本书一个故事包 |
| `title` | 书名 |
| `content_hash` | 正文哈希；正文改了/提示词版本变了就标记 stale |
| `status` | `pending` / `running` / `done` / `failed` / `stale` |
| `prompt_version` | 抽取提示词与算法版本，进缓存键 |
| `error` | 最近一次失败原因 |
| `created_at` / `updated_at` | 时间 |

### 3.2 `book_story_cast` —— 书中角色特性

| 列 | 含义 |
|---|---|
| `cast_id` | PK |
| `material_id` | 所属书 |
| `name` / `aliases` | 规范名 / 别名 JSON |
| `narrative_role` / `importance` / `first_chapter` | 叙事位置、重要度、首次出场 |
| `summary` | 一句话定位 |
| `traits` | JSON：`[{name, detail, intensity, evidence}]` |
| `reasoning_style` / `speech_style` / `behavior_style` | 思维 / 表达 / 行为 |
| `motivations` / `worldview` / `knowledge` | JSON / 文本 |
| `relationships` | JSON：`[{target, relation, attitude}]` |
| `evidence` | JSON：原文引用 + 章节 |
| `created_at` / `updated_at` | 时间 |

索引：`(material_id, importance)`、`(material_id, name)`。

### 3.3 `book_story_directors` —— 导演方案

| 列 | 含义 |
|---|---|
| `material_id` | PK |
| `title` / `premise` / `goal` | 标题、前提、目标 |
| `director_style` / `director_prompt` | 导演风格 / 追加提示词 |
| `opening_scene` | JSON：地点 / 时间 / 天气 / 描述 / 在场 cast_id |
| `narrative_rules` | JSON |
| `evidence_policy` | `shared`（推理书默认）/ `private` |
| `initial_facts` / `initial_clues` | 开场已确立事实 / 初始线索 JSON |
| `version` / `created_at` / `updated_at` | 版本与时间 |

### 3.4 `book_story_beats` —— 导演章节骨架

| 列 | 含义 |
|---|---|
| (`material_id`, `beat_index`) | 联合主键 |
| `name` | 章名 |
| `must_happen` / `guidance` | 必达事件 / 调度提示 |
| `is_turning_point` | 是否转折点 |
| `key_cast_ids` / `likely_clues` / `likely_facts` | JSON |
| `created_at` / `updated_at` | 时间 |

**清除语义**：
- 删除资料、清空该资料的扫描/故事包、正文哈希变化重抽：清掉这本书的 4 张 FS-19 表；
- 不改动 `book_chapter_summaries` / `book_story_flows` 的现有清除/回填逻辑（故事包复用它们）。

---

## 4. 提取链路（BU-19）

提取是后台任务（一章一次或多章合并调用），与章节扫描一样通过 SSE 报进度，
状态写进 `book_story_packs.status`。

### 4.1 Stage ①：书级分章摘要

1. 用现有纯规则 `segment_scenes(material.content)` 切章；
2. 每章调用一次结构化输出（`book-story-chapter-v1`），产出：

```python
class _ChapterStory(BaseModel):
    summary: str            # 这一章发生了什么（120~250 字）
    turning_point: str      # 本章落点 / 转折
    characters: list[str]   # 本章出场的有名字角色
    key_clues: list[str]    # 本章关键线索 / 物证
```

3. 写入（upsert）`book_chapter_summaries`；
4. 若已有内容哈希一致的缓存则跳过模型调用；重抽覆盖旧摘要；
5. **铁律**：按章节顺序、不跳章、不编造原文没有的情节。

### 4.2 Stage ②：总体故事流程

把逐章摘要按顺序交给结构化输出（`book-story-flow-v1`），产出 `book_story_flows`：

- `synopsis`：全书梗概（起因 / 经过 / 高潮 / 结局）；
- `key_points`：6~10 个按叙事顺序排列的关键节点；
- 不写“第 X 章”标签，不补充原作没有的情节。

> 这与已有 `BookSynopsisBuilder` 同构，但输入从“某人物章级档案”改为
> “书级分章摘要”，因此不再依赖某个人物先扫描。

### 4.3 Stage ③：全书角色特性

两遍抽取，避免上下文过长，也避免次要角色被主角挤掉：

1. **逐章点名 + 局部归纳**（`book-story-cast-mentions-v1`）：
   每章从原文 / 章节摘要找出有名有姓、对情节有作用的角色，
   产出 `{name, aliases, role_hint, traits, actions, relationships, quotes}`；
   只保留 `is_plausible_person_name` 通过的名字，排除“被害者 / 公爵 / 警探”这类无名泛称；
2. **跨章合并 + 角色小传**（`book-story-cast-v1`）：
   按规范化名字合并别名（复用关系图谱的 `_unify_names` / 家族称谓 / 音译归一规则），
   产出 `BookCastMember`：
   - 同名片段合并 traits、关系、证据；
   - 按出场章数、关系数、叙事角色判断 `importance`；
   - 每个 trait 的 `evidence.quote` 必须是原文逐字子串，否则标 `inferred` 或丢弃；
   - 关系优先复用 `book_relations`（若该书已抽出关系图），没有则由本次抽取提供。

产出写入 `book_story_cast`。

### 4.4 Stage ④：导演方案

输入：`book_story_flows`（梗概 + key_points）+ `book_chapter_summaries` + 角色表（名字 / 角色 / 重要性）。

一次结构化输出（`book-story-director-v1`）产出 `BookDirectorPlan`：

- **导演风格**：从本书类型推断（推理 / 冒险 / 爱情 / 历史…）；
- **目标 + 开场**：`goal`、`opening_scene`（地点 / 时间 / 天气 / 在场角色）；
- **规则**：是否公平线索、是否允许偏离原作、角色说话边界；
- **章节骨架**：每章一条 `BookDirectorBeat`，把章节摘要转成
  “必须发生什么 + 导演指引 + 关键角色 + 预计线索/事实”；
- **初始状态**：只放**开场前已知**的事实 / 线索，不能把后面章节的真相提前写进去；
- 所有角色引用使用 `cast_id`，不写死名字（换角后才能正确映射）。

写入 `book_story_directors` / `book_story_beats`。

### 4.5 缓存与版本

```
cache_key = sha256(content_hash + prompt_versions + algorithm_version)
```

- 正文变了 / 提示词版本升了 → 旧故事包标记 `stale`，下一次提取重新生成；
- 已完成的提取结果按 `material_id` 持久化，不依赖进程内存；
- 每阶段完成立即落库，失败可重试（记录 `error` / 失败章节，断点续抽）。

---

## 5. 导演如何接入现有故事引擎

不新增第二个叙事导演实现。`BookDirectorPlan` 在创建重演故事时被编译成
现有 BU-06 / BU-08 / BU-12 能消费的形态：

```
BookDirectorPlan
  ├── beats[]               → 动态 Beat 模板（template_id = book_<material_id>_v<n>）
  ├── opening_scene         → StorySpec.opening_scene（present_characters 用解析后的 cast_id）
  ├── goal / rules / policy → StorySpec / WorldState
  └── director_style/prompt → WorldState 的导演附加指令（NarrativeDirector 提示词追加）
```

需要的小幅扩展：

1. **BU-08 `StoryBeatsService` 支持动态模板注册**：
   - 新增 `register(template_id, beats)`（内存表 + 可选从 FS-19 读取）；
   - 模板 id 带 `book_` 前缀，避免污染内置 `default` / `orient_express`；
   - 现有 `load` / `current` / `advance` / `total` 不改签名。
2. **BU-06 `NarrativeDirector` 接受导演附加信息**：
   - `WorldState` 增加可选字段 `director_profile`（导演风格 / 换角规则）；
   - 拼进 system / prompt；其余调度、兜底、方法论对照逻辑全部复用。
3. **IS-03 `StoryImprovisationService` 支持外部角色解析器**：
   - 目前 `cards.get(cid)` 只查已发布人物卡；改为注入 `CardResolver`
     （先查 `CharacterCardService`，再查 `CastCardCompiler` 编译的临时卡）；
   - `StorySpec` 增加可选 `opening_present_ids`（默认仍为全部 `character_ids`，保持兼容）；
     书里后出场的角色可由导演 `scene_update.present_characters` 引入；
   - 创建故事时把 `initial_facts` / `initial_clues` / 角色初始关系写入 `WorldState`。

这样“提取出的 director”就是真实驱动故事的导演：它决定章节顺序、每章必达事件、
调度意图与线索/事实引导，而角色仍按各自人物卡自由发挥。

---

## 6. 角色卡适配（CastCardCompiler）

`BookCastMember` → 运行时 `CharacterCard` 的映射（只存在内存/缓存，不写入 `character_cards`）：

| CharacterCard 字段 | 来自 BookCastMember |
|---|---|
| `meta.character_id` | `cast_id` |
| `meta.name` / `aliases` / `source_works` | name / aliases / 书名 |
| `core_traits.summary` / `traits` | summary + traits |
| `intellect.reasoning_style` / `cognitive_strengths` | reasoning_style / knowledge |
| `knowledge.domains` | knowledge |
| `worldview` 三段 | worldview（缺失时用 summary 兜底） |
| `expression_style.tone` / `habits` | speech_style / habits |
| `behavior_style.micro_actions` | behavior_style |
| `motivations` | motivations |
| `relationships` | relationships |
| `hard_constraints` | 「只使用本书世界观内的知识」等 |

编译后的卡要能通过现有 `CharacterCard` 校验（缺省字段填合理默认值）。

**CardResolver**：

```
StoryCardResolver.get(cid)
  ├─ cid 是已发布人物卡（含替换后的波洛） → CharacterCardService.get(cid)
  ├─ cid 是书内 cast_id                  → CastCardCompiler.compile(cast)
  └─ 都没有                               → None（导演调度时跳过）
```

OOC 守卫、`CharacterRuntime`、导演对角色卡的读取都走同一个解析结果。

---

## 7. 换角创建故事（IS-16）

### 7.1 流程

```http
POST /api/materials/{material_id}/story-pack/remix
{
  "replacements": [
    {"from_cast_id": "cast_..._holmes", "to_character_id": "poirot_canon_v1"}
  ],
  "title": "《血字的研究》· 波洛重演"
}
```

步骤：

1. 读取 `book_story_packs` / `book_story_cast` / `book_story_directors` / `book_story_beats`；
   若故事包未完成 → 400/409（提示先提取）；
2. 校验替换：
   - `from_cast_id` 属于本书；
   - `to_character_id` 是已发布人物卡（或允许另一本书的 cast，但 P0 只支持已发布卡）；
   - 同一原角色不能被替换两次；替换者不能同时是本书的未替换角色；
3. 构造解析后的角色表 `ResolvedCast`：
   - 被替换的原角色从角色表移除；
   - 替换者（波洛）作为该叙事位置的执行者加入，**使用自己的卡**；
   - 其余 `book_story_cast` 编译为临时卡；
4. 把 beats 注册为动态模板 `book_<material_id>_v<version>`；
5. 构造 `StorySpec`：
   - `title` / `goal` / `opening_scene` / `narrative_rules` / `evidence_policy` 来自导演方案；
   - `character_ids` = 解析后的角色 id 列表；
   - `opening_present_ids` = 开场 scene 的 cast 经过替换后的 id；
   - `director_profile` = 导演风格 + **角色替换规则**；
   - 初始事实/线索写入 `WorldState`；
6. 调现有 `StoryImprovisationService.create(spec)` 创建故事；
7. 之后 `advance_to_next_chapter()` / `step()` 完全走现有主循环。

### 7.2 替换规则（必须写进导演提示词）

```text
【换角设定】
- 原著角色「福尔摩斯」已由「赫尔克里·波洛」替换（占据其在原著中的叙事位置）。
- 波洛保留自己的人物卡：方法论、口癖、知识边界、价值观不因替换改变。
- 其余角色保持各自在书中的性格与关系；他们对波洛的初始印象可继承原著对福尔摩斯的关系，
  之后按实际互动更新。
- 章节 must_happen 涉及原角色的姓名时，以替换后的角色执行。
- 允许因替换者不同而产生不同推理路径与结局（allow_canon_deviation=true）。
```

### 7.3 初始状态

- `opening_scene.present_characters`：按 casts 映射后的 id（例如波洛、华生）；
- `WorldState.character_states[cid].relations`：来自 `book_story_cast.relationships`，替换后的 id 做映射；
- `facts` / `clues`：只加载导演方案的 `initial_facts` / `initial_clues`（不剧透后续章节）；
- `evidence_policy`：推理书默认 `shared`，保证同一线索细节对所有在场者一致。

---

## 8. 示例：《血字的研究》· 波洛重演

### 8.1 提取结果（结构示意）

```json
{
  "material_id": "mat_blood_study",
  "story_flow": {
    "synopsis": "华生从阿富汗战场回到伦敦，与一位擅长观察推理的室友合租贝克街……一具尸体出现在空屋，墙上用血写着德文……",
    "key_points": [
      "华生结识室友，发现其惊人的推理能力",
      "劳瑞斯顿花园空屋发现男尸，墙上留下血字",
      "两名侦探意见相左，华生随室友前往现场",
      "通过观察现场推断凶手身份与动机",
      "凶手讲述复仇往事，案件落幕"
    ]
  },
  "cast": [
    {
      "cast_id": "cast_blood_study_holmes",
      "name": "夏洛克·福尔摩斯",
      "narrative_role": "detective",
      "importance": "protagonist",
      "traits": ["观察入微", "演绎推理", "自负", "化学与犯罪学知识"]
    },
    {
      "cast_id": "cast_blood_study_watson",
      "name": "约翰·华生",
      "narrative_role": "narrator",
      "importance": "protagonist",
      "traits": ["忠诚", "务实", "战场经验"]
    },
    {
      "cast_id": "cast_blood_study_lestrade",
      "name": "雷斯垂德",
      "narrative_role": "police",
      "importance": "major",
      "traits": ["急躁", "重经验", "不服气"]
    }
  ],
  "director": {
    "director_style": "本格推理，物证优先，线索对等，允许外来侦探改变结论",
    "goal": "查明劳瑞斯顿花园命案真凶并解释墙上的血字",
    "opening_scene": {
      "place": "伦敦 · 贝克街 221B",
      "time": "午后",
      "present_cast_ids": ["cast_blood_study_holmes", "cast_blood_study_watson"]
    },
    "beats": [
      {"index": 0, "name": "第一章 · 初见室友", "must_happen": "华生结识室友并见识其推理能力", "is_turning_point": false},
      {"index": 1, "name": "第二章 · 血字命案", "must_happen": "空屋发现男尸，墙上出现血字", "is_turning_point": false},
      {"index": 2, "name": "第三章 · 现场勘查", "must_happen": "侦探在警方结论之外发现关键物证", "is_turning_point": true}
    ]
  }
}
```

### 8.2 换角请求

```http
POST /api/materials/mat_blood_study/story-pack/remix
{
  "replacements": [
    {
      "from_cast_id": "cast_blood_study_holmes",
      "to_character_id": "poirot_canon_v1"
    }
  ],
  "title": "《血字的研究》· 波洛重演"
}
```

结果：故事开场在贝克街 221B，**波洛**与**华生**相遇；
导演按原著章节骨架推进血字命案，但每一步的推理与方法论由波洛的人物卡决定；
华生、雷斯垂德等角色按书中特性回应，最终可能走向与原作不同的结局。

---

## 9. API 设计

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/materials/{mid}/story-pack/extract` | 启动提取（后台任务，返回 job_id） |
| `GET` | `/api/materials/{mid}/story-pack/extract` | 最近一次提取任务状态 |
| `GET` | `/api/materials/{mid}/story-pack/extract/{job_id}/stream` | SSE 进度 |
| `GET` | `/api/materials/{mid}/story-pack` | 读取故事包：`story_flow` / `chapters` / `cast` / `director` |
| `POST` | `/api/materials/{mid}/story-pack/remix` | 换角创建故事，返回 `story_id` + `resolved_cast` |
| `GET` | `/api/scenarios` | 可选：把已提取的书本导演方案也列入故事背景列表 |
| `POST` | `/api/story/{story_id}/next-chapter` | 复用现有故事推进接口 |

错误码沿用现有约定：401 未鉴权、404 资料/故事/任务不存在、
400 故事包未完成或替换配置非法（如 `from_cast_id` 不匹配、替换者不是有效人物卡）。

---

## 10. UI Flow 方案

### 10.0 信息架构与入口

现有 7 个顶层 Tab 保持不变（人物卡 / 资料库 / 对话 / 故事演绎 / 事件流 / 审核台 / 模型配置），
新增一个独立 Tab **「书本重演」**，与「故事演绎」并列而不混用：

- **故事演绎**：现有「选人物卡 → 选案卷 → 按章节演绎」，面向自由组合与内置案卷；
- **书本重演**：新的「选书 → 提取故事包 → 换角 → 演绎」四步流程，面向**由一本书自动生成故事**。

两个入口：

1. **主入口**：顶层 Tab「书本重演」（可直接查看全部书、开始提取、换角演绎）；
2. **快捷入口**：资料库 → 资料详情页 → 「故事重演」卡片 →
   显示故事包状态和「提取故事包 / 换角演绎 →」按钮，点击跳到「书本重演」并预选当前书。

```text
顶层 Tab： 人物卡 · 资料库 · 对话 · 故事演绎 · [书本重演] · 事件流 · 审核台 · 模型配置
                                                                  │
资料库 → 书籍详情 ── 故事重演卡片 ──「提取故事包 / 换角演绎 →」──────┤
                                                                  ▼
                        书本重演 4 步向导
 ┌──────────────┐   ┌────────────────┐   ┌──────────────┐   ┌──────────────┐
 │ ① 选书并提取  │ → │ ② 检查故事包    │ → │ ③ 换角配置    │ → │ ④ 按章节演绎  │
 │ 选书 + 进度   │   │ 梗概/角色/导演  │   │ 原著角色→人物卡│   │ 复用现有舞台   │
 └──────────────┘   └────────────────┘   └──────────────┘   └──────────────┘
```

### 10.1 Step 1：选书并提取故事包

**目标**：选定一本书，一键提取；后台运行、可离开、进度可见。

布局：左侧书籍列表 + 右侧当前书的故事包状态。

```text
┌─ ① 选书并提取 ─────────────────────────────────────────────────────┐
│ 书                                                               │
│ ┌──────────────────────┐  ┌────────────────────────────────────┐ │
│ │ 📖 东方快车谋杀案      │  │ 《血字的研究》                       │ │
│ │    已完成 · 32 章      │  │ 柯南·道尔 · 约 3.2 万字              │ │
│ │ 📖 血字的研究          │  │ 状态：未提取                         │ │
│ │    未提取              │  │                                    │ │
│ │ 📖 尼罗河上的惨案      │  │ [提取故事内容]                       │ │
│ │    未提取              │  │                                    │ │
│ └──────────────────────┘  └────────────────────────────────────┘ │
│                                                                   │
│ 提取进度（点击后出现）                                             │
│ ① 分章摘要      3 / 5 章    ██████████░░░░ 60%                     │
│ ② 总体故事流程   等待中                                            │
│ ③ 全书角色特性   已识别 12 个角色                                   │
│ ④ 导演方案       生成章节节拍…                                      │
│ [下一步：检查故事包 →]（提取完成后启用）                            │
└───────────────────────────────────────────────────────────────────┘
```

交互与状态：

| 状态 | 页面表现 | 可执行操作 |
|---|---|---|
| 未提取 | 状态徽标「未提取」 | 「提取故事内容」 |
| 提取中 | 4 阶段进度条 + 实时日志（SSE），按钮禁用 | 可切走 Tab；回来继续显示进度 |
| 部分失败 | 失败阶段标红，显示错误原因（如某章模型失败） | 「重试失败阶段」 / 「重新提取」 |
| 已完成 | 状态徽标「已提取 · N 角色 · M 章」 | 「下一步：检查故事包 →」/「重新提取」 |
| 内容已更新（stale） | 顶部提示「书籍正文或提取版本已变化，建议重新提取」 | 「重新提取」/ 仍使用旧故事包 |
| 书籍无正文 | 提示「这本书还没有正文，先到资料库上传正文」 | 跳转资料库 |

说明：

- 选中不同书时右侧显示该书的提取状态、已有章节摘要/角色数/导演节拍数；
- 提取任务在后台执行，离开再回来能恢复进度（job 持久化/最近任务查询）；
- 提取完成后可自动跳到 Step 2，也可手动点下一步检查后再改。

### 10.2 Step 2：检查故事包

**目标**：让人确认“这本书被理解成了什么”——概览、角色、导演三块信息一屏可核对。

```text
┌─ ② 故事包：《血字的研究》 ─────────────────────────────────────────┐
│ [故事概览]  [角色（12）]  [导演方案]                 [重新提取]      │
├───────────────────────────────────────────────────────────────────┤
│ 总体故事流程                                                       │
│ 华生从阿富汗回到伦敦，与室友合租于贝克街 221B……                      │
│ 1 初见室友 → 2 发现推理能力 → 3 劳瑞斯顿花园命案 → 4 血字在现场……    │
│                                                                   │
│ 分章节摘要（5 章）                                                  │
│ ▸ 第一章 初见室友   波洛……                                        │
│ ▸ 第二章 血字命案   ……                                            │
│                                                                   │
│ （切到「角色」Tab）                                                │
│ ┌ 夏洛克·福尔摩斯  侦探 · 主角 ──────────────── [替换为…▾] ┐      │
│ │ 性格：观察入微、演绎推理、自负……                             │      │
│ │ 推理：由细节反推全貌；表达：冷静自信；动机：智力挑战          │      │
│ │ 关系：华生（室友/搭档）、雷斯垂德（合作/暗中较劲）            │      │
│ │ 证据：「……」 第 1 章                                      │      │
│ └───────────────────────────────────────────────────────────┘      │
│ ┌ 约翰·华生  叙述者 · 主角 ... ────────────────────────────┐      │
│ └───────────────────────────────────────────────────────────┘      │
│                                                                   │
│ （切到「导演方案」Tab）                                            │
│ 导演风格：本格推理，物证优先，线索对等，允许外来侦探改变结论         │
│ 故事目标：查明劳瑞斯顿花园命案真凶并解释墙上的血字                   │
│ 开场：伦敦 · 贝克街 221B · 午后 · 在场：福尔摩斯、华生               │
│ 叙事规则：按原著章节顺序；线索对所有在场者等同；允许偏离原作         │
│ 章节节拍：                                                        │
│  01 初见室友   ⇒ 华生结识室友并见识其推理能力                       │
│  02 血字命案   ⇒ 空屋发现男尸，墙上出现血字                         │
│  03 现场勘查   ⇒ 侦探在警方结论之外发现关键物证   [转折]           │
│  [下一步：换角配置 →]                                              │
└───────────────────────────────────────────────────────────────────┘
```

交互说明：

- **故事概览**：展示 `story_flow.synopsis` + `key_points` + 可展开的分章摘要；
- **角色**：按主角 → 主要 → 次要排序；每个角色卡片显示定位、特性标签、推理/表达风格、
  关系、原文证据；支持搜索名字；角色很多时可切「仅看主角/主要」；
- **导演方案**：展示导演风格、目标、开场、规则、初始线索/事实、章节节拍时间线；
  只读预览（P0 不提供在线修改，保证导演方案来自提取结果）；
- 若角色为空或导演节拍为空，显示原因和「重新提取」入口，下一步按钮禁用。

### 10.3 Step 3：换角配置

**目标**：用直观的「原著角色 → 替换人物卡」映射完成换角；核心是让用户明白
“替换的是位置，不是人格”。

```text
┌─ ③ 换角配置 ───────────────────────────────────────────────────────┐
│ 想请谁来重演《血字的研究》？                                        │
│                                                                   │
│ 原著角色                     替换为（已发布人物卡）                  │
│ ┌──────────────────────────────────────────────────────────────┐   │
│ │ 夏洛克·福尔摩斯  侦探 · 主角    [ 赫尔克里·波洛 ▾ ]  [清除]   │   │
│ │   位置：开场在场 · 查案主导      波洛 — 以心理与秩序见长 …     │   │
│ ├──────────────────────────────────────────────────────────────┤   │
│ │ 约翰·华生        叙述者 · 主角   [ 保持原角色 ▾ ]           │   │
│ ├──────────────────────────────────────────────────────────────┤   │
│ │ 雷斯垂德          警察 · 主要     [ 保持原角色 ▾ ]           │   │
│ └──────────────────────────────────────────────────────────────┘   │
│                                                                   │
│ 演出阵容预览                                                       │
│ 开场：赫尔克里·波洛（替换 夏洛克·福尔摩斯）、约翰·华生             │
│ 其余：雷斯垂德、德雷伯、斯坦格森、露西·费里尔、霍普……               │
│ 规则：波洛保留自己的人物卡（方法论 / 口癖 / 知识边界），不继承福尔摩斯 │
│                                                                   │
│ 标题 [《血字的研究》· 波洛重演            ]                        │
│ 故事目标 [查明劳瑞斯顿花园命案真凶并解释墙上的血字    ]              │
│ ☑ 允许因换角产生与原作不同的结局                                    │
│                                                     [开始演绎]     │
└───────────────────────────────────────────────────────────────────┘
```

交互说明：

- 每个原著角色一行；下拉框选项是**已发布人物卡**（复用人物的选项接口），
  默认「保持原角色」；选中替换后行内显示替换卡片的定位摘要（帮助确认选的是波洛而不是别人）；
- **同一张人物卡不能被选中替换多个原著角色**；重复选择时其他行禁用并提示；
- 下方实时更新「演出阵容预览」：开场在场者、其余角色、换角规则说明；
- 自动填入默认标题 `《书名》· <替换者名>重演`（无替换时为 `《书名》· 重演`）；
  目标默认取导演方案 `goal`，可编辑；
- `允许偏离原作` 默认勾选；线索政策默认使用导演方案（推理书为 `shared`）；
- 未做任何替换时也允许开始（相当于“按书中角色重演”）；
- 找不到可替换人物卡时，下拉里提供「去人物卡添加/发布」的跳转提示；
- 点击「开始演绎」调用 `POST /api/materials/{mid}/story-pack/remix`，成功后进入 Step 4。

### 10.4 Step 4：按章节演绎（复用现有舞台）

**目标**：完全复用现有故事演绎的第 3 步舞台，只多一条换角信息。

```text
┌─ ④ 演绎：《血字的研究》· 波洛重演 ────────────────────────────────┐
│ 换角：夏洛克·福尔摩斯 → 赫尔克里·波洛         [返回换角配置]        │
├───────────────┬───────────────────────────────────┬───────────────┤
│ 章节（回目）   │ 台词流                             │ 人物方法论对照  │
│ 01 初见室友 ✓ │ ## 第一章 · 初见室友               │ ● 赫尔克里·波洛 │
│ 02 血字命案 ● │ 【本章应发生】华生结识室友…         │   （占据福尔摩斯 │
│ 03 现场勘查   │                                     │     的叙事位置）│
│ 04 真相       │ **赫尔克里·波洛**：华生医生，……     │   推理：心理与   │
│ 05 复仇往事   │ **约翰·华生**：……                  │   秩序…          │
│               │                                     │ ● 约翰·华生     │
│ [推进一章]     │                                     │   观察 + 务实    │
│ [查看剧本]     │                                     │                 │
│ [重新开始]     │                                     │ 线索池 / 事实   │
└───────────────┴───────────────────────────────────┴───────────────┘
```

- 顶部显示换角摘要徽标：`玄学夏洛克·福尔摩斯 → 赫尔克里·波洛`；
- 左侧章节列表来自提取出的动态 `book_*` 节拍模板，当前章高亮；
- 中间台词流复用现有 `storyLog` + SSE 增量渲染（按 `beat_index` 分组）；
- 右侧人物方法论对照使用 `StoryCardResolver` 解析出的角色卡：
  波洛显示自己的方法论并标注“替换了福尔摩斯的位置”，华生/雷斯垂德等显示书中角色特性；
- 线索池、事实栏、查看剧本、重新开始全部复用现有功能；
- 最后一章完成后显示「全剧终」，提供「再来一次换角」回到 Step 3
  （保留故事包）和「查看完整剧本」；
- 页面刷新/离开后，若故事仍在内存，可恢复当前故事；故事包阶段数据始终来自数据库。

### 10.5 资料详情页快捷入口

资料详情页（现有「总体故事流程 / 分章节故事摘要」之后）增加一个紧凑卡片：

```text
┌ 故事重演 ─────────────────────────────────────────────┐
│ 已提取 · 12 个角色 · 5 章节拍                          │
│ [换角演绎 →]   [重新提取]   [查看角色与导演方案]        │
└────────────────────────────────────────────────────────┘
```

- 点击「换角演绎 →」切到顶层「书本重演」Tab 并跳到 Step 2/3，预选当前资料；
- 未提取时按钮为「提取故事内容」，点击即在资料页内显示 4 阶段进度或跳转 Tab；
- 避免资料库和书本重演两套状态：进度、结果都读同一份 FS-19 故事包接口。

### 10.6 关键交互状态清单

| 场景 | 行为 |
|---|---|
| 提取中刷新/切走 | 任务继续；SSE 断线时回退轮询 `/extract` 状态；回来后恢复进度 |
| 提取失败 | 对应 Stage 标红 + 错误信息 + 重试；已完成阶段保留 |
| 故事包已过期 | 顶部黄色提示「内容或版本已变化」；允许重新提取，也允许先用旧包 |
| 换角选了同一张人物卡多次 | 行内提示并阻止开始 |
| 替换者是故事包里的原著角色 | P0 不允许（提示需先发布为人物卡或用其他卡） |
| 开始演绎 409（故事包未完成） | 提示回 Step 1 完成提取 |
| 演绎中 | 复用现有按钮状态/SSE/防御降级，不新增另一套播放器 |
| 删除资料 | 故事包随资料清理；若当前在该书流程则回 Step 1 并提示资料已删除 |
| 无已发布人物卡 | 换角下拉空态提示「先去人物卡页发布一张人物卡」 |

### 10.7 与现有组件的复用

| 新界面 | 复用现有组件 / 接口 |
|---|---|
| Step 1 书籍选择 | 资料库列表数据（`/api/materials`） |
| 提取进度 | 扫描任务的 SSE/轮询 UI 模式 |
| Step 2 分割摘要/流程 | 资料详情页已有故事章节渲染组件 |
| Step 3 替换下拉 | 人物卡列表（`/api/library/characters` / `/api/characters`） |
| Step 4 舞台 | 现有 `wizardStep3` 的三栏布局、台词流、章节列表、人物面板、线索/事实栏、查看剧本 |
| 资料详情卡片 | 现有 `form-block` + `flow-section-title` 风格 |

## 11. 模块与文件规划

### FS-19 `core/fs/book_story_store/`
- `database/book_story_model.py`：4 张表 DDL + `TableDefinition`
- `database/book_story_repo.py`：`BookStoryRepo`（唯一 SQL 入口）
- `book_story_store_base.py` / `book_story_store.py`：契约 + 实现
- 迁移：建表 + 为 `book_chapter_summaries` 补缓存字段（如需要）

### BU-19 `core/bu/book_story_adaptation/`
- `book_story_adaptation_base.py`
- `book_story_adaptation.py`：`BookStoryExtractor`（4 个 Stage 编排 + 进度回调 + 校验）
- `cast_card_compiler.py`：`BookCastMember` → `CharacterCard`
- `director_plan.py`：`BookDirectorPlan` ↔ `Scenario` / `Beat[]` 编译
- `prompts.py`：4 组带版本号的抽取提示词

### IS-16 `core/integration/book_story_remix.py`
- 提取任务：`start_extract` / `job` / `latest_job` / `subscribe` / `unsubscribe` / `extract`
- 读取故事包：`get_pack(material_id)`
- 换角演绎：`create_remix_story(material_id, request)`
- 与 IS-03 衔接：动态模板注册、`StoryCardResolver`、初始 WorldState

### 对现有模块的最小改动
| 模块 | 改动 |
|---|---|
| `contracts/world.py` | `WorldState` 增加 `director_profile` / `book_pack_id`；`StorySpec` 增加 `opening_present_ids` / `director_profile` |
| `contracts/output.py` | 无需改（导演决策结构复用） |
| `BU-08 story_beats` | `register(template_id, beats)` 支持动态模板 |
| `BU-06 director` | 把 `WorldState.director_profile` 拼进提示词 |
| `IS-03 story` | 注入 `CardResolver`；只把开场在场者放进 `present_characters`；写入初始事实/线索 |
| `IS-04 scenario` | 可选把书本导演方案列入背景目录 |
| `web/server.py` + 前端 | 新 API、资料详情故事包区块、故事背景/换角映射 |

---

## 12. 测试计划

| 层 | 测试 |
|---|---|
| 契约 / 校验 | `BookCastMember` / `BookDirectorPlan` 字段归一；无名名字过滤；证据引文逐字校验；别名合并 |
| 抽取链路 | 用 MockProvider 跑完整 4 Stage：章节摘要 / 梗概 key_points / 所有角色 / 导演 beats；重复抽取幂等；正文变化使缓存失效 |
| 持久化 | 4 张表读写、按 material 隔离、删除资料清故事包、旧库迁移 |
| 导演编译 | beats 注册动态模板；不污染 `default` / `orient_express`；`must_happen` 顺序正确 |
| 角色卡适配 | 每个 cast 编译出的 `CharacterCard` 能通过校验；运行时可用；不写入用户人物卡库 |
| 换角 | 波洛替换福尔摩斯后：福尔摩斯不在场、波洛在开场、其余角色仍为书中 cast；OOC 判定使用波洛卡；替换规则进入导演提示词 |
| 故事演绎 | 创建新故事 → 推进章节；导演按书本章节骨架推进；波洛与华生/雷斯垂德交互；可产生与原作不同结局 |
| API / 前端 | 401/404/400/403 语义、SSE 进度、故事包展示、换角表单、故事页复用 |

---

## 13. 里程碑

| 里程碑 | 内容 | 验收 |
|---|---|---|
| M1 | 契约 + FS-19 表/仓储/迁移 | 建表、读写、级联清理测试通过 |
| M2 | Stage ①② 书级章节摘要 + 总体流程 | 不依赖人物扫描即可产出书级故事 |
| M3 | Stage ③ 全书角色抽取 + 别名合并 + CastCardCompiler | 能列出书中全部有名字角色及特性；临时卡可运行 |
| M4 | Stage ④ 导演方案 + 动态节拍模板 | 导演按书本章节推进故事 |
| M5 | 换角（replacements）+ CardResolver + 初始状态 | 波洛替换福尔摩斯后与书中角色演新故事 |
| M6 | 提取任务/SSE/API/UI | 资料详情可提取；故事页可换角演绎 |
| M7 | 文档、真实模型实测、打包验证 | 《血字的研究》真实跑通并保存样例 |

---

## 14. 风险与边界

| 风险 | 对策 |
|---|---|
| 模型编造角色 / 特性 | 只保留原文出现过的有名字角色；`quote` 逐字校验；无证据标 `inferred` 或丢弃；保留 `book_relations` 关系约束 |
| 次要角色被主角挤掉 | 逐章角色点名 + 跨章合并；按角色重要性分层，不设只有主角的限制 |
| 角色过多导致演出噪声 | 导演方案 `key_cast_ids` 限定每章核心；导演按场景引入其他角色 |
| 长书抽取成本高 | 逐章摘要按章缓存；角色/导演汇总只吃摘要 + 角色表，不重复喂全文；支持断点续抽 |
| 导演方案剧透 / 初始状态污染 | `initial_facts` / `initial_clues` 只允许开场前信息；按章节释放后续线索 |
| 换角后名字/关系错乱 | beats 用 `cast_id` 而非写死人名；开场/关系映射做替换；导演提示词强制写换角规则 |
| 临时卡字段不足导致 OOC | CastCardCompiler 对齐 `CharacterCard` 必填字段；沿用同一 OOC 守卫与提示词渲染 |
| 动态模板污染内建模板 | 模板 id 带 `book_<material_id>_v<n>` 前缀；`StoryBeatsService` 严格按 id 隔离 |
| 用户人物库被污染 | 书中临时角色只存在 `book_story_cast` 与编译缓存，不写入 `character_cards` |

**非目标（本轮不做）**：
- 不做跨书角色融合（P0 只支持用已发布人物卡替换原著角色位置）；
- 不做自动视频/语音演绎；
- 不把每次故事演出结果写回人物卡；
- 不要求书中每个次要角色都做完整人物卡蒸馏（只在需要上场时编译轻量运行时卡）。
