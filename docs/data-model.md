# 数据模型：十七张表怎么串起来

> 本文档讲清楚**资料库、人物库、人物卡、深度扫描与人物关系图谱的持久化结构**：
> 十七张表各自负责什么、在哪一层被读写、几条典型业务流怎么把它们串起来，
> 以及那些「看起来是 bug 其实是设计」的地方。

配套文档：
- 《[代码骨架说明](./code-skeleton.md)》—— 目录结构与模块映射
- 《[Web 客户端](./web-ui.md)》—— 页面怎么用这些数据
- 《[深度扫描设计](./character-scan-design.md)》—— FS-16 / BU-16 / IS-13 的算法
- 《[长篇抽取方法](./long-novel-extraction.md)》—— 为什么旧方法不行
- 《[人物关系图谱](./character-relationship-graph.md)》—— 关系的时间线（设计，表尚未落地）
- 《[重新生成里程碑](./rebuild-milestones.md)》—— 这些表是哪个里程碑落地的

---

## 1. 一句话概括

`materials` 是**内容的唯一存放处**，`characters` 是**人物的草稿区**，
中间挂两张附属表（关联、分块、事实），五张表由**一个业务模块**登记；
`character_cards` 单独由**人物卡模块**登记，存的是**已发布的人物卡**——
它是运行时的唯一真相源。

**章节优先抽取**另立四张表（`character_chapter_profiles` / `chapter_observations` /
`book_chapter_summaries` / `book_story_flows`），由 **FS-17 章级档案存储**登记；
**人物关系图谱**又立三张
（`chapter_relations` / `character_relations` / `book_relations`），由 **FS-18 关系存储**登记。
七张表与扫描表同族：各自的生命周期、查询维度不同，但**共用同一个数据库连接**。

**深度扫描**另立四张表（`material_scenes` / `character_scenes` / `character_events` / `chapter_digests`），
由 **FS-16 扫描存储**登记。它与 FS-14 的生命周期、查询维度都不同，
但**共用同一个数据库连接、同一个事务边界**。

两张表族共用**一个数据库模块**（唯一连接、同一个事务边界）。

```
        characters (草稿区，人物条目)
             │  ↑
             │  └── material_facts  (character_id：事实属于谁)
             │
             └── material_characters (多对多：资料 ↔ 人物)
                        │
                        ▼
                   materials (书籍 / 文章 / 剧本 / 粘贴的正文)
                        │ 1:N
                        ▼
                   material_chunks (分块 + 向量，RAG 的检索单元)

        ── 深度扫描（FS-16，独立生命周期）──

                   materials
                        │ 1:N
                        ▼
                  material_scenes   (场景树：章节 / 场景 / 全局 seq)
                        │ 1:N
                        ▼
                  character_scenes  (人物 × 场景：出场与置信度)
                        │
                        ▼
                  character_events  (事件账本：客观发生了什么)
                  chapter_digests   (章级摘要：这一章他的故事/对话/行动)
                        │
                        ▼
                  material_facts (source_kind='scan'，归纳结果)

        ── 章节优先抽取（FS-17 / FS-18）──

                  materials
                        │ 1:N
                        ▼
             character_chapter_profiles  (人物 × 章节：故事线 / 转折)
                        │ 1:N
                        ▼
             chapter_observations        (观察项：语言 / 思考 / 行为 / 三观 / 长短处)
                        │
                        ▼
             chapter_relations           (章级关系观察：和谁、怎么变)
                        │  规则聚合
                        ├──────────────────────────────┐
                        ▼                              ▼
             character_relations         book_relations (每本书一份，跨主体归并后落库)
             (人物级状态区间)              (整书图谱的读取来源)

        ── 书级故事（每本书一份，FS-17）──

                  materials
                        │ 1:N
                        ▼
             book_chapter_summaries      (每本书 × 每章：故事摘要 / 落点)
             book_story_flows            (每本书：全书梗概 / 总体故事流程关键节点)
```

> 表名是 `material_characters` / `material_facts`——
> `material` 一个 l，不是 `materical`。

---

## 2. 十七张表的职责

| 表 | 常量 | 职责 | 关键列 |
|---|---|---|---|
| 人物条目 | `characters` | 手工添加的人物（**草稿区**） | `character_id` / `name` / `role` / `nation` / `aliases` / `status` / `card_id` |
| 资料 | `materials` | 内容的唯一存放处 | `material_id` / `title` / `author` / `content` / `summary` / `summary_evidence` / `status` / `origin` / `chunk_count` |
| 资料↔人物 | `material_characters` | 多对多关联 | (`material_id`, `character_id`) 联合主键 |
| 分块 | `material_chunks` | RAG 检索单元 | `chunk_id` / `material_id` / `ordinal` / `text` / `vector` |
| 抽取事实 | `material_facts` | 从语料里抽出的人物信息（**草稿**） | `fact_id` / `character_id` / `material_id` / `category` / `title` / `detail` / `evidence` / `source_kind` |
| 人物卡 | `character_cards` | **已发布**的人物卡（运行时真相源） | `character_id` / `name` / `version` / `payload` |
| 场景 | `material_scenes` | 深度扫描的**场景树** | `scene_id` / `material_id` / `chapter_no` / `chapter_title` / `seq` / `char_start` / `char_end` / `text` |
| 人物×场景 | `character_scenes` | 某人在某场景的出场与置信度 | (`character_id`, `scene_id`) / `role` / `confidence` / `mentions` |
| 章级摘要 | `chapter_digests` | 这一章他的故事 / 对话 / 行动 / 落点 | `digest_id` / `character_id` / `material_id` / `chapter_no` / `story` / `dialogue` / `actions` / `outcome` |
| 事件 | `character_events` | 事件账本：客观发生了什么 | `event_id` / `character_id` / `material_id` / `scene_id` / `chapter_no` / `seq` / `actor` / `kind` / `summary` / `quote` / `outcome` / `value_marker` / `speech_features` / `attribution` |
| 章级档案 | `character_chapter_profiles` | 一个人物在某一章的画像 | `profile_id` / `character_id` / `material_id` / `chapter_no` / `story_line` / `turning_point` / `scenes` / `coverage` / `cache_key` |
| 观察项 | `chapter_observations` | 章级的一条观察（聚合输入） | `observation_id` / `profile_id` / `character_id` / `material_id` / `chapter_no` / `kind` / `title` / `detail` / `quote` / `strength` |
| 书级分章摘要 | `book_chapter_summaries` | 每本书每章的故事摘要与落点（不挂人物） | `material_id` / `chapter_no` / `chapter_title` / `summary` / `turning_point` / `updated_at` |
| 书级故事流程 | `book_story_flows` | 每本书的总体故事流程：全书梗概 + 关键节点 | `material_id` / `title` / `synopsis` / `key_points` / `updated_at` |
| 章级关系 | `chapter_relations` | 这一章谁和谁的关系发生了什么 | `relation_id` / `character_id` / `material_id` / `chapter_no` / `source_name` / `target_name` / `relation_type` / `change_kind` / `basis` / `quote` |
| 关系状态 | `character_relations` | 人物级关系的时间区间 | `state_id` / `character_id` / `material_id` / `source_name` / `target_name` / `relation_type` / `from_chapter` / `until_chapter` / `evidence` |
| 书级关系图谱 | `book_relations` | 每本书一份、归并后的完整关系网络（图快照与合并预览的读取来源） | `state_id` / `material_id` / `source_name` / `target_name` / `relation_type` / `from_chapter` / `until_chapter` / `evidence` |

### 2.1 `characters` —— 草稿区，不是真相源

这张表存的是**手工录入的人物条目**。它有一个关键属性：

> **入库是草稿区，「发布为人物卡」才是运行时真相源。**

人物卡本身**不在上面这五张表里**——它住在**自己的第六张表** `character_cards`
（由 BU-03 人物卡模块登记，见 §2.6）。所以 `characters.card_id` 只是个引用字段，
不是外键。

这条区分带来一个实际后果：**只有已发布的人物卡，才能参与「合并」**。
一个只有草稿条目的角色没有可合并的对象（那是「发布」，不是「合并」）。

> **落库这件事本身是后补的。** 人物卡最早只存在 `InMemoryStore` 里——
> 进程一退，用户在页面上确认保存的修改就没了。
> 现在它跟着人物库用同一个 SQLite，所以「确认保存到人物卡」是真的存住了。

### 2.2 `materials` —— 内容唯一存放处

早期版本里「作品」是独立的 `works` 表，与「资料」重复。
现在统一成一张 `materials`：人物库的「添加作品」和资料库的「上传资料」
是**同一个动作的两个入口**，按 `标题 + 作者` 去重，落到同一份资料上。

`summary` / `summary_evidence` 是**资料级缓存**，存的是这份资料的「故事梗概」。
它挂在资料上而不是人物上，原因见 §5.1。

`origin` 记录这份资料**是谁带进来的**：

| 值 | 含义 | 删人物时 |
|---|---|---|
| `library` | 用户自己在资料库上传的 | **保留** |
| `work` | 从「人物 → 添加作品」进来的 | 不再被任何人引用就删 |

这个区分是修一条**真实丢数据路径**时加的：
用户把《东方快车谋杀案》上传到资料库 → 关联到某个人物（扫描用）→
删掉那个人物 → 书也跟着没了。
资料是内容唯一存放处，不属于任何人物；
删人物只是删掉了它的一条关联。详见 §5.3。

### 2.3 `material_characters` —— 多对多

一本书可以讲几十个人物，一个人物也可以出现在多部资料里，所以是标准的中间表。

**注意 `character_id` 上故意没有外键。** 内置示例人物（福尔摩斯等）
住在人物卡库里，不在 `characters` 表里；加了外键就没法把书关联到他们身上。
删除时的清理由仓储层显式做（见 §5.3）。

### 2.4 `material_chunks` —— 检索的唯一读取对象

正文按段落聚合并保留重叠地切块，每块存一个 256 维的确定性哈希向量
（`vector` 列，JSON 浮点数组）。

> 打包版不能依赖外部 embedding 服务或 GPU，
> 所以默认用**确定性哈希嵌入** + **关键词重合度**混合打分。
> 以后要换成真实 embedding，只要替换 `RagStoreBase` 背后的实现，契约不动。

`materials.chunk_count` 是冗余计数，替换分块时在同一事务里更新。

### 2.5 `material_facts` —— 抽取结果，带原文依据

每条事实都带 `evidence`（JSON 数组），存的是**逐字原文** + 出处。

`source_kind` 是这条表里最容易被忽视、但最重要的列：

| 值 | 含义 | 检索范围 |
|---|---|---|
| `work` | 「从作品抽取」通道 | 只在该人物**已关联**的资料里 |
| `library` | 「从资料库提取」通道 | 整个资料库（或用户选定的文档） |
| `scan` | 「深度扫描」通道 | 该人物**已关联**的资料（场景切分 → 事件账本 → 归纳） |

三条通道**分开存放、分开清空**，但编译人物卡时**合并**。
清空时如果只按 `character_id` 删，就会把另一条通道的结果也误删。

**深度扫描通道还有两个专属类别**（阶段 ④.5 的人物总纲）：

| `category` | 形状 | 标题 |
|---|---|---|
| `profile_overview` | 段落型 | 「人物总纲」 |
| `profile_throughline` | 条目型 | 主线名 |

它们**不是维度**：不进 `SAVED_DIMENSION_GROUPS`，不归任何维度大类。
总纲是横跨所有维度的整体判断，人工确认后写入 `card.profile`。

章节优先链路另外落三个**人物维度**类别（都是条目型，标题即条目名）：

| `category` | 人物卡字段 |
|---|---|
| `behavior_habit` | `behavior_style.micro_actions`（行为习惯） |
| `strength` | `intellect.cognitive_strengths`（长处） |
| `weakness` | `intellect.cognitive_biases`（短处） |

行为习惯由每章的 `behavior_habit` 观察聚合而来——它和 `trait`（性格）
是**两个维度**：性格是「冷静克制」这样的特质，行为习惯是
「先看现场再问话」这样的可观察动作。
三者都在合并预览里有独立对比栏。

**这张表是草稿区。** 它存的是「抽取出来的东西」，
还没进人物卡——所以页面上它显示为**可编辑的草稿**，
而 `character_cards` 里的是**已保存**的内容。两块在 UI 上严格分开。

---

### 2.6 `character_cards` —— 已发布的人物卡

人物卡是**运行时唯一真相源**。这张表由 **BU-03 人物卡模块**登记
（`core/fs/database/card_model.py`），和资料那五张表共用同一个
`Database`（唯一连接、同一个事务边界）。

| 列 | 说明 |
|---|---|
| `character_id` | 主键 |
| `name` | 人物名（列表页直接查这一列，不用解 JSON） |
| `version` | 卡版本；每次 `update()` 自增（`1.0` → `1.0+1`） |
| `payload` | 整张卡的 JSON——卡的结构会演进，用 JSON 存比拆成几十列更耐改 |
| `updated_at` | 最后写入时间 |

**为什么整张卡存成一列 JSON，而不是拆成几十列？**

人物卡有二十多个字段，而且还在长（刚加过 `story_synopses`）。
拆成列意味着每加一个字段就要一次迁移。整卡 JSON 的代价是
「不能按某个字段查询」——但卡库的使用方式本来就是
「按 id 取整张卡」，没有按字段查的需求。

**写入规则（人工确认保存时）**：

- **条目型**（性格 / 行为习惯 / 思考习惯 / 表达习惯 / 经验 / 经历 / 长处 / 短处）：
  按条目名 upsert——同名条目用新内容替换（含新的原文依据），
  不同名的追加到末尾；原有其他条目一条不动。
  行为习惯写到 `behavior_style.micro_actions`；长短处按名字去重
  （「善于观察」与「善于观察：说明」算同一条）。
- **段落型**（三观里的世界观 / 价值观 / 人生观）：
  整段替换——这三项在卡上本来就是一段话。没确认的那一项保留原值。
- **人物总纲**（`card.profile`）：
  总纲段落整段替换；主线条目按名 upsert（同名换内容，不同名追加）。
  > 这是「添加人物」页资料库抽取面板的确认保存
  > （`apply_extracted_to_card`，不调模型）的规则。
  > 人物卡 detail 页的扫描结果不走这条路径，统一走
  > 「合并进已发布人物卡」（`merge_card`，调模型）：先合并条目，
  > 再把整张卡重新归纳一遍（摘要 / 三观 / 总纲全部重写），
  > 合并预览里能看到「修改前 / 修改后」对比。

**`card.profile` 的结构**：

| 字段 | 说明 |
|---|---|
| `overview` | 一段总纲（150~300 字）——这个人整体是什么样的人 |
| `throughlines[]` | 3~5 条行事主线 |
| `throughlines[].title` | 主线名，如「只认事实，不认印象」 |
| `throughlines[].chain` | 因果链：`A → 所以 B → 因此 C` |
| `throughlines[].dimensions` | 这条主线来自哪些维度 |
| `throughlines[].chapters` | 这条主线依据的章节号（按书中顺序） |
| `throughlines[].evidence` | 原文依据（来自被引用的维度条目） |

> `card.profile` 与 `core_traits.summary` **不重复**：
> 后者是性格那一维的压缩，前者是所有维度合起来对这个人的判断。

---

## 3. 分层：每层做什么

```
FS-15  core/fs/database/       连接 / 表登记簿 / repo 登记簿 / 跨模块事务
          ↑ 只有它碰 SQLite 连接
FS-14  core/fs/material_store/  登记 5 张表 + MaterialRepo（唯一写 SQL 的地方）
          ↑ 只声明「我有哪些表」，不自己建表、不汇总 DDL
FS-16  core/fs/scan_store/     登记 4 张扫描表 + ScanRepo
          ↑ 场景树 / 出场索引 / 事件账本的生命周期与查询维度都不同于 FS-14
            但共用同一个 Database 与同一条连接
BU-03  core/bu/character_card/  登记 character_cards 表 + CharacterCardRepo
          ↑ 人物卡落库（以前只在内存里，进程一退就没了）
BU-14  core/bu/material_library/  上传 / 解析 / 切块 / 关联
BU-13  core/bu/character_library/ RAG 抽取 / 故事梗概 / 编译人物卡 / 合并
BU-16  core/bu/character_scan/  五阶段流水线：切分 → 出场索引 → 事件账本 → 归纳 → 总纲 → 覆盖度
          ↑
IS-11  core/integration/material.py  资料管理用例编排
IS-10  core/integration/library.py   人物入库用例编排
IS-13  core/integration/scan.py      深度扫描用例编排（后台任务 + SSE）
IS-15  core/integration/review_console.py  审核台用例编排（待审队列 / 通过 / 驳回）
          ↑
Web API / CLI
```

> **BU 层不得直接导入 FS 实现层。**
> BU-16 依赖的是 `structured_output_base.py` 等**契约层**，
> 不是 `structured_output.py`——这是架构测试在守的。

### 3.1 FS-15 是唯一的连接持有者

```python
# app/container.py
database = Database(config.db_path or ":memory:")
database.register_models(MATERIAL_TABLES)          # FS-14 登记表
database.register_repo("material", lambda: MaterialRepo(database.connection))
for migration in material_migrations():
    database.register_migration(migration)
database.initialize()                                # 统一建表 + 跑迁移
```

`Database` 做的事很克制：

| 能力 | 说明 |
|---|---|
| 唯一连接 | 所有 repo 共享 `db.connection`，跨模块的写天然在同一事务里 |
| 模型登记簿 | `db.models` 汇总各业务模块注册的 `TableDefinition`，登记顺序 = 建表顺序 |
| repo 登记簿 | 工厂**首次取用时**才调用，保证 repo 一定拿到本 `Database` 的连接 |
| 迁移钩子 | 在**全部 DDL 之后**执行，迁移里可以放心判断新旧结构 |
| 初始化幂等 | `initialize()` 可重复调用 |

### 3.2 FS-14 是纯业务模块

它只做两件事：

```python
# core/fs/material_store/material_store.py
db.register_models(MATERIAL_TABLES)
db.register_repo("material", lambda: MaterialRepo(db.connection))
```

连接、DDL 汇总、事务边界全部由数据库模块掌管。
> 这正是当初把通用设施从 FS-14 拆出来的原因：
> 「资料存储」是业务模块，不该拥有全项目通用的连接设施。

`MaterialStore` 门面只是**命名空间**——让上层写 `store.add_material(...)`
而不是 `repo.add_material(...)`，方法体全是委托。

### 3.3 事务边界

`MaterialRepo` 的每个写操作都开一个 `self.db.transaction()`；
嵌套时用 `SAVEPOINT`，事务深度为 0 时才自行 `commit`。

> 这里修过一个隐蔽的 bug：原来 `execute()` 无条件提交，
> 导致「事务中途提交 → 后面的 rollback 失效」。
> 现在只有最外层提交，回滚能真正回滚干净。

---

## 4. 三条典型业务流

### 4.1 上传资料（BU-14 `upload()`）

```
文件 / 粘贴正文
   │ ① 落盘副本（<db 所在目录>/materials/）
   │ ② 解析正文（.txt / .md 直接读；.epub 用标准库 zipfile + html.parser 读 spine）
   ▼
materials  ←── 按 (标题, 作者) 去重；已有则正文更长就更新并重新切块
   │
   │ ③ 按段落聚合并保留重叠地切块
   ▼
material_chunks（每块一个 256 维哈希向量）
   │
   └─→ materials.chunk_count / status='chunked'
```

EPUB 用标准库解析，**不引入第三方依赖**——打包产物因此不会变大。

去重是这个流程的关键：人物库的「添加作品」和资料库的「上传资料」
落到同一份资料上，不产生重复副本。

### 4.2 关联人物（IS-11 `link_character()`）

```
POST /api/materials/{material_id}/characters
   └─→ material_characters  INSERT ... ON CONFLICT DO NOTHING
```

资料详情页用的是**输入人物名或 ID + datalist**，不是多选框——
因为一个 `character_id` 可能是别名、可能是内部 id，也可能是模糊匹配。

### 4.3 抽取事实（BU-13 `extract_from_library()`）

```
① 召回
   material_chunks JOIN materials
   score = 0.6 × 向量余弦 + 0.4 × 关键词重合
   已关联该人物的资料 +0.15 加分
        │
② 分块喂给大模型 → 九个维度
        │
③ 证据铁律：quote 必须**逐字**出现在召回片段里，否则整条丢弃
        │
④ 落 material_facts，source_kind='library'
```

第 ③ 步是这套系统里最硬的一条规则：**引用不逐字就丢弃，不降级成推断**。
跨资料检索尤其容易张冠李戴，所以 prompt 里还额外交代：
「书里可能有多个人物，只提取确实写到这个人物本人的信息」。

---

## 5. 三个「看起来像 bug 其实是设计」的地方

### 5.1 故事梗概挂在资料上，不挂在人物上

梗概回答的是「这个人出现在一个**什么样的故事**里」，
它的粒度是**每份资料一条**，不是每人一条。

所以它存进 `materials.summary` + `materials.summary_evidence`，
而不是 `material_facts`（虽然也会生成一条 `category='story_synopsis'` 的事实
跟着人物显示在 detail 页上）。

由此得到两条规则：

- **同一本书只抽一次**：换个人物再选同一本书，直接复用缓存，不重复调模型。
- **正文一变，缓存立即作废**：重新上传正文会清空 `summary` 和
  `summary_evidence`，否则会拿旧梗概去回答新内容。

### 5.2 `material_characters.character_id` 没有外键

原因在 §2.3。这带来一个连锁影响：**迁移时要重建表**。

旧版 DDL 给 `character_id` 加了指向 `characters` 的外键，
导致无法把书关联到示例人物身上。修法是 `migrate_material_characters_fk()`：
改名旧表 → 按新结构建表 → 搬数据 → 删旧表。

### 5.3 删除人物的级联是手工写的

`material_characters` / `material_chunks` / `material_facts` 上有指向
`materials` 的 `ON DELETE CASCADE`，但**删人物时不能直接删书**——
一份资料可能同时讲多个人物。

所以 `MaterialRepo.delete_character()` 显式做四步：

```
① DELETE material_facts     WHERE character_id = ?   （只属于这个人）
② DELETE material_characters WHERE character_id = ?   （这个人的关联）
③ DELETE characters          WHERE character_id = ?   （条目本身）
④ 对这个人关联过的每一份资料：
     如果已经没有任何人物引用它
       并且 origin='work'（人物带进来的作品）
       → DELETE FROM materials
         （FK 级联带走它的 material_chunks）
```

第 ④ 步的两道门缺一不可：

- **「不再被任何人引用」**——删掉多人物共用的书里的一个人，
  不该把书一起烧了；
- **「origin='work'」**——用户自己在资料库上传的书**永远不连带删**。
  删人物只是删掉了它的一条关联，不是删掉了这本书。

> 第二道门是实测踩出来的：
> 之前的实现只判断了「有没有人引用」，
> 结果验收时把探针人物关联到用户真实的《东方快车谋杀案》上，
> 删掉探针人物就把用户的书删了。
> 教训：**级联删除的边界必须按「谁的所有权」划，不能只看「还有没有人要」。**


---

## 5.5 深度扫描的四张表（FS-16）

这四张表是 **M11 深度扫描链路**的落库位置，由 FS-16 单独登记。

### `material_scenes` —— 场景树

把正文切成**章节 → 场景**两层。场景带一个**全局单调的 `seq`**——
那就是叙事顺序，「经历」维度靠它把事件排成时间线。

| 列 | 含义 |
|---|---|
| `scene_id` | 主键，`sc_<hash>` |
| `material_id` | 属于哪份资料 |
| `chapter_no` / `chapter_title` | 所属章节 |
| `seq` | **全局单调序号**（跨章节连续） |
| `char_start` / `char_end` | 在原文中的字符区间——引文逐字校验的定位依据 |
| `text` | 场景正文（**已剔除章节标题行**） |

> 章节标题本身不是正文。不剔除的话它会变成一条「人物做了某事」的事件——
> 看上去无害，但它污染了事件账本和引文逐字校验。

### `character_scenes` —— 人物 × 场景

| 列 | 含义 |
|---|---|
| (`character_id`, `scene_id`) | 联合主键 |
| `role` | `protagonist` / `major` / `minor` |
| `confidence` | `high` / `medium` / `low`——**出场置信度** |
| `mentions` | 被提及次数 |

出场索引区分**显式指称 / 代词延续 / 对话归属**三种证据，
置信度不同——把「可能在场」当成「确定在场」会让覆盖度虚高。

### `character_events` —— 事件账本

事件是**客观发生了什么**，不是「这个人是什么样的人」。
后者是归纳的结果（写在 `material_facts`，`source_kind='scan'`）。

| 列 | 含义 |
|---|---|
| `event_id` | 主键，`sha1(character_id + scene_id + quote)`——**幂等** |
| `actor` / `kind` | 谁 / 什么类型（`dialogue`/`action`/`inference`/`belief`/`decision`/`emotion`） |
| `summary` / `quote` / `outcome` | 摘要 / **逐字原文** / 结果 |
| `value_marker` | `norm` / `belief` / `choice` / `oath`——三观维度的筛选信号 |
| `speech_features` | 台词特征（长度 / 疑问句 / 感叹句）——表达习惯的量化底座 |
| `attribution` | `certain` / `uncertain`——**说话人归属是否确定** |

> `attribution='uncertain'` 的事件**保留但标弱**，
> 而不是直接丢掉——丢掉就看不出「到底哪部分是猜的」。
> 覆盖度报告会把两者分开显示。

### `chapter_digests` —— 章级摘要

事件账本与人物要素之间的**中间表示**。

| 列 | 含义 |
|---|---|
| `digest_id` | 主键，`sha1(character_id + material_id + chapter_no)` |
| `chapter_no` / `chapter_title` | 哪一章 |
| `story` | 这一章围绕他发生了什么（起因 + 经过） |
| `dialogue` | 本人关键台词 `[{quote, gist}]`——`quote` 逐字 |
| `actions` | 关键动作，**按叙事顺序** |
| `outcome` | 这一章的落点 / 转折 |
| `scenes` / `events` | 证据：来源场景与事件 id |
| `cache_key` | 增量缓存键：正文哈希 + 章号 + 提示词版本 + 算法版本 |

**为什么需要这张表，而不是直接归纳事件：**

旧链路是「每 5 个场景抽一次事件 → 全书几百条事件一次性喂给归纳模型」。
两个问题：批次跨章（第 3 章结尾和第 4 章开头在一批里），
而且扁平事件**没有因果和顺序**——模型看到「他检查了窗框」「他问了玛丽」，
推不出「这一章他在收网」。

加了这一层之后链路变成：

```
事件账本 → 章级摘要（故事/对话/行动） → 拼接成故事线 → 维度归纳
```

归纳时同时拿到**故事线**（叙事与因果）和**事件清单**（证据编号），
结论才可能长成「他先…所以…于是…」，而不是「他又…又…」。

> 章级摘要是**章 × 人物**的：同一章对不同人物给出不同摘要，
> 因为「他这一章经历了什么」因人而异。
>
> `cache_key` 存在的理由很实际：一章一次模型调用，
> 一本书几十章——没有缓存，重扫一次就是几十次白花的钱。

### 扫描结果的清除语义

| 动作 | 影响 |
|---|---|
| `DELETE /api/library/characters/{id}/scan` | 删掉该人物的场景索引、事件账本与章级摘要 |
| 重新扫描 | **先清后写**——同一份资料的旧 scan 事实先删再写 |
| 编译人物卡 | `work` / `library` / `scan` 三条通道**合并**进人物卡 |
| 人工确认保存 | 只有用户确认的内容才写进 `character_cards` |

> 「先清后写」不是为了省空间，是为了避免两轮的条目叠加：
> 标题不同就都留着，用户看到的是「扫了两次的混合物」。

### 为什么扫描不与资料存储合表

FS-14 的资料表是**面向检索**的（分块 + 向量，RAG 的读取单元）。
FS-16 的扫描表是**面向叙事**的（章节 / 场景 / 序号，归纳的读取单元）。

两者的生命周期也不同：换一次检索策略不该动扫描结果，
重扫一次人物也不该把切块重新算一遍。

但它们**必须共用同一个 `Database` 与同一条连接**——
扫描事实最终要写进 `material_facts`，
而 `material_facts` 又属于 FS-14。
跨模块写入只有共用连接才能落在同一个事务里。

---

## 5.6 章级档案与关系图谱（FS-17 / FS-18）

这两组表是「章节优先抽取」的产物，与 FS-16 的扫描表同族：
**共用同一个连接与事务边界**，但查询维度完全不同。

### `character_chapter_profiles` / `chapter_observations`（FS-17）

一行档案 = 一个人物 × 一章；观察项在第二张表，因为跨章聚合要直接
`GROUP BY kind, 归一化标题`——塞进 JSON 列就得拉进 Python 再分组。

| 表 | 职责 | 清除语义 |
|---|---|---|
| `character_chapter_profiles` | 这一章的故事线 / 转折 / 来源场景 / 缓存键 | `DELETE .../scan` 按人物或资料整批删 |
| `chapter_observations` | 这一章抽到的观察项（语言 / 思考 / 行为 / 三观 / 长处 / 短处） | 随档案一起删 |
| `book_chapter_summaries` | 每本书 × 每章的故事摘要 / 落点 | 删资料或该资料不再有章级档案时清 |
| `book_story_flows` | 每本书的总体故事流程（全书梗概 + 有序关键节点） | 同上 |

**整章替换**：重扫一章时先删该章的观察项再写。一次抽取是「这一章的完整画像」，
增量更新会让上一轮的条目残留，用户看到的是「抽了两次的混合物」。

### `chapter_relations` / `character_relations` / `book_relations`（FS-18）

关系图谱是**三级结构**，理由和「观察项 → 事实」一样：
原始观察是输入（可整章重跑替换），人物级状态与书级图谱是派生物（可随时重建）。
`book_relations` **每本书一份**，不挂某个扫描主体：把所有主体的章级观察按书合并、
归并别名 / 家族称谓后落库，是界面图谱与合并预览的读取来源。

| 表 | 职责 | 关键列 |
|---|---|---|
| `chapter_relations` | 一章 × 一对人 × 一次变化 | `relation_id` / `chapter_no` / `source_name` / `target_name` / `change_kind` / `basis` / `quote` |
| `character_relations` | 人物级关系状态区间 | `state_id` / `source_name` / `target_name` / `from_chapter` / `until_chapter` / `evidence` |
| `book_relations` | 每本书一份的完整关系图谱 | `state_id` / `material_id` / `source_name` / `target_name` / `from_chapter` / `until_chapter` / `evidence` |

**时间语义**只有一条：

```sql
-- 第 N 章时，这条关系处于什么状态
WHERE from_chapter <= N AND (until_chapter IS NULL OR until_chapter >= N)
```

- `until_chapter IS NULL` = 到书末仍未结束（**不用 -1 之类哨兵值**）；
- 状态区间**不重叠**：聚合时第 9 章发生裂痕，上一段就结束在第 8 章；
- **不同书不共享时间轴**：`material_id` 是边身份的一部分，永不跨书合并。

`change_kind` 里只有 `formed / strengthened / strained / broken / restored`
会开新状态；`sustained` 只延展有效期、追加证据——
否则一次寒暄就算一次「关系变化」。

### 清除与重建

| 动作 | 影响 |
|---|---|
| `DELETE .../scan` | 章级档案、观察项、关系观察、人物级状态与受影响书的书级图谱一起清（下次读取按剩余观察重建） |
| `POST .../relations/rebuild` | 按章级关系观察重算人物级状态和书级图谱，**不调模型、不重扫** |
| 重扫一章 | 该章的 `chapter_relations` 整章替换（`relation_id` 稳定，幂等） |

---

## 6. 迁移

FS-14 提供五个迁移钩子，在全部 DDL 之后按序执行：

| 钩子 | 作用 |
|---|---|
| `migrate_legacy_works` | 把旧版 `works` / `chunks` / `facts` 搬进 `materials` 体系，旧表改名归档为 `_legacy_*`（不删，万一迁移有问题还能回退） |
| `migrate_material_characters_fk` | 重建 `material_characters`，去掉 `character_id` 外键 |
| `migrate_material_facts_source_kind` | 补 `source_kind` 列，默认 `'work'`（旧事实全部来自作品通道） |
| `migrate_material_summary_evidence` | 补 `summary_evidence` 列，默认 `'[]'` |
| `migrate_material_origin` | 补 `origin` 列，默认 `'library'`（旧资料一律当作用户上传的，不连带删） |
| `migrate_material_chunk_vectors` | **重算 `material_chunks.vector`**——旧向量是用带随机盐的哈希算的（见下） |

> **为什么会有「重算向量」这个钩子？**
> 嵌入函数曾用 Python 内置 `hash()`，而字符串 `hash()` 默认带
> `PYTHONHASHSEED` 随机盐——同一个词在不同进程里落到不同的桶。
> 后果是：旧库存下来的向量，用新版查询向量去比对，结果是**噪声**；
> 而且重启后召回的块会变，抽取结果**不可复现**。
> 现在嵌入改用 `blake2b`（进程间稳定），所以旧向量必须重算一遍。

---

## 7. 路径与默认值

| 项 | 值 |
|---|---|
| 数据库文件 | `~/.digital_person/library.db` |
| 环境变量覆盖 | `DIGITAL_PERSON_DB` |
| 资料落盘目录 | `<db 所在目录>/materials/` |
| 默认路径被覆盖时 | 测试与纯 `build_application()` 仍用 `:memory:` |

---

## 8. 想加新模块时怎么做

FS-15 的设计就是为扩展留的接口。接入一个新的业务模块（比如记忆库、场景库）：

```python
from digital_person.core.fs.database import Database, RepoBase, TableDefinition

# ① 继承 RepoBase，写自己的 SQL
class MemoryRepo(RepoBase):
    def add_memory(self, ...): ...

# ② 创建 TableDefinition
MEMORY_TABLES = (TableDefinition("memories", MEMORIES_DDL, row_to_memory),)

# ③ 注册到同一个 Database
database.register_models(MEMORY_TABLES)
database.register_repo("memory", lambda: MemoryRepo(database.connection))
database.initialize()
```

连接、事务、迁移顺序都由数据库模块兜住，业务模块只管自己的表和自己的 SQL。
