# 深度扫描：长篇小说人物要素抽取 —— 技术设计

> **状态说明**：本文记录**事件优先链路（IS-13 / FS-16 / BU-16）**的技术设计。
> 当前 Web 默认的深度扫描已切到**章节优先链路（IS-14 / FS-17）**，见
> 《[人物特性提取：章节优先架构](./chapter-first-extraction-design.md)》；
> 旧事件链路保留为回退路径与评测对照。
>
> 《[长篇小说人物要素抽取：方法重设计](./long-novel-extraction.md)》讲的是**为什么**要改。
> 本文讲**怎么改**：模块划分、数据结构、算法、提示词、接口、以及分阶段的落地顺序。

配套文档：
- 《[数据模型](./data-model.md)》—— 全库十七张表；其中 FS-16 登记四张扫描表
- 《[代码骨架说明](./code-skeleton.md)》—— 目录结构与依赖规则
- 《[Web 客户端](./web-ui.md)》—— 页面怎么消费扫描结果
- 《[重新生成里程碑](./rebuild-milestones.md)》—— M11 的节奏

---

## 1. 设计约束

从现有系统继承下来的硬约束，新设计必须遵守：

| 约束 | 来源 | 在本设计里的体现 |
|---|---|---|
| 业务模块只登记自己的表、写自己的 repo，不自己管连接 | `docs/code-skeleton.md` §3 | FS-16 `scan_store` 登记三张新表；BU-16 `character_scan` 只写业务逻辑 |
| 所有 repo 复用同一个 `Database`，跨模块共享事务边界 | FS-15 设计 | `ScanRepo` 与 `MaterialRepo` 同连接 → 扫描结果与资料同事务 |
| 逐字证据铁律不可放宽 | `long-novel-extraction.md` §3.3 | 引文必须在**本批次**内逐字出现，否则丢弃 |
| 前端不写死业务枚举 | M10 约束 | 维度、事件类型、阶段名全部由 `/api/options` 下发 |
| 打包版不能依赖外部服务 | M6 约束 | 嵌入继续用本地哈希；扫描是纯本地 + 已配置的模型 |
| 旧链路不能被破坏 | 灰度要求 | `extract` / `extract-library` 保留为短文本降级路径 |

---

## 2. 模块划分

```
FS-15  core/fs/database/        唯一连接 / 表登记簿 / 跨模块事务
          ↑
FS-16  core/fs/scan_store/      登记 4 张新表 + ScanRepo（唯一写 SQL 的地方）
          ↑
BU-16  core/bu/character_scan/  业务：切分 / 出场索引 / 事件账本 /
                               章级摘要 / 归纳 / 覆盖度
          ↑
IS-13  core/integration/scan.py 编排：起任务、查进度、SSE、结果落库
          ↑
WEB    web/server.py            /api/library/characters/{id}/scan …
```

**为什么 FS-16 独立于 FS-14（material_store）**：
`material_scenes` 是「正文的结构化视图」，`character_events` 是「人物的行为账本」——
它们的生命周期、写入模式和查询维度都跟「资料/人物/事实」不同。
但它们**必须**共用同一个 `Database`（跨模块事务）。

### 2.1 文件清单

```
src/digital_person/contracts/scan.py                    契约（Scene/Event/Coverage…）
src/digital_person/core/fs/database/
    scan_model.py          SCAN_TABLES：material_scenes / character_scenes /
                             character_events / chapter_digests
    scan_repo.py           ScanRepo（继承 RepoBase）
src/digital_person/core/fs/scan_store/
    scan_store.py          门面 + 迁移钩子
    __init__.py            再导出表定义与仓储
src/digital_person/core/bu/character_scan/
    scene_segmenter.py     Stage ① 章节/场景切分（纯规则）
    presence_index.py      Stage ② 出场索引 + 对话归属 + 价值信号（纯规则）
    event_ledger.py        Stage ③ 事件账本（LLM）
    chapter_digest.py      Stage ③.5 章级摘要 + 拼接成故事线（LLM）
    trait_inducer.py       Stage ④ 分维度归纳（LLM）
    profile_synthesizer.py Stage ④.5 人物总纲（LLM）
    coverage.py            Stage ⑤ 覆盖度报告
    prompts.py             所有提示词模板（集中管理，便于版本化）
    __init__.py
src/digital_person/core/integration/scan.py              IS-13 CharacterScanService
```

---

## 3. 数据结构

### 3.1 `material_scenes` —— 正文的场景树

```sql
CREATE TABLE IF NOT EXISTS material_scenes (
    scene_id     TEXT PRIMARY KEY,
    material_id  TEXT NOT NULL,
    chapter_no   INTEGER NOT NULL DEFAULT 0,
    chapter_title TEXT NOT NULL DEFAULT '',
    seq          INTEGER NOT NULL DEFAULT 0,     -- 全书场景序号 = 叙事顺序
    char_start   INTEGER NOT NULL DEFAULT 0,
    char_end     INTEGER NOT NULL DEFAULT 0,
    text         TEXT NOT NULL,
    created_at   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_scenes_material_seq ON material_scenes(material_id, seq);
CREATE INDEX idx_scenes_material_chapter ON material_scenes(material_id, chapter_no);
```

**为什么按章 + 场景两级存**：
「经历」这个维度要求**按叙事顺序**归并成阶段，
所以场景必须有一个全局单调的 `seq`；
而「章节覆盖度」要按章统计，所以要留 `chapter_no`。

### 3.2 `character_scenes` —— 谁在哪个场景

```sql
CREATE TABLE IF NOT EXISTS character_scenes (
    character_id  TEXT NOT NULL,
    scene_id      TEXT NOT NULL,
    mention_count INTEGER NOT NULL DEFAULT 0,   -- 显式指称次数
    confidence    TEXT NOT NULL DEFAULT 'high', -- high / medium / low
    role          TEXT NOT NULL DEFAULT 'minor',-- protagonist / major / minor
    PRIMARY KEY (character_id, scene_id)
);
CREATE INDEX idx_char_scenes_scene ON character_scenes(scene_id);
```

`confidence` 的含义：

| 值 | 判据 |
|---|---|
| `high` | 场景里有 ≥2 次显式指称（名字/别名/简称） |
| `medium` | 只有 1 次显式指称，或靠代词延续判定 |
| `low` | 只有代词延续（无显式指称） |

### 3.3 `character_events` —— 事件账本

```sql
CREATE TABLE IF NOT EXISTS character_events (
    event_id      TEXT PRIMARY KEY,
    character_id  TEXT NOT NULL,
    material_id   TEXT NOT NULL,
    scene_id      TEXT NOT NULL,
    chapter_no    INTEGER NOT NULL DEFAULT 0,
    seq           INTEGER NOT NULL DEFAULT 0,     -- 叙事顺序（来自 scene.seq）
    actor         TEXT NOT NULL DEFAULT '',
    kind          TEXT NOT NULL DEFAULT 'action',
    target        TEXT NOT NULL DEFAULT '',
    summary       TEXT NOT NULL DEFAULT '',
    quote         TEXT NOT NULL DEFAULT '',        -- 逐字原文
    outcome       TEXT NOT NULL DEFAULT '',
    time_marker   TEXT NOT NULL DEFAULT '',
    value_marker  TEXT NOT NULL DEFAULT '',
    speech_features TEXT NOT NULL DEFAULT '{}',
    attribution   TEXT NOT NULL DEFAULT 'certain', -- certain / uncertain
    batch_id      TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_events_character_kind ON character_events(character_id, kind);
CREATE INDEX idx_events_character_order ON character_events(character_id, chapter_no, seq);
CREATE INDEX idx_events_material_scene ON character_events(material_id, scene_id);
```

`batch_id` 兼作**增量缓存键**：`sha256(content_hash + batch_key + prompt_version)[:16]`。

### 3.4 契约（`contracts/scan.py`）

```python
class Scene(BaseModel):
    scene_id: str
    material_id: str
    chapter_no: int = 0
    chapter_title: str = ""
    seq: int = 0
    char_start: int = 0
    char_end: int = 0
    text: str = ""

class CharacterScene(BaseModel):
    character_id: str
    scene_id: str
    mention_count: int = 0
    confidence: Literal["high", "medium", "low"] = "high"
    role: Literal["protagonist", "major", "minor"] = "minor"

class CharacterEvent(BaseModel):
    event_id: str
    character_id: str
    material_id: str
    scene_id: str
    chapter_no: int = 0
    seq: int = 0
    actor: str = ""
    kind: EventKind = "action"
    target: str = ""
    summary: str = ""
    quote: str = ""
    outcome: str = ""
    time_marker: str = ""
    value_marker: str = ""
    speech_features: dict[str, Any] = {}
    attribution: Literal["certain", "uncertain"] = "certain"
    batch_id: str = ""

class ScanCoverage(BaseModel):
    material_id: str
    title: str = ""
    total_scenes: int = 0
    character_scenes: int = 0
    scanned_scenes: int = 0
    skipped_scenes: int = 0
    failed_batches: int = 0
    chapters_total: int = 0
    chapters_covered: int = 0
    chapters_missed: list[int] = []
    dimension_counts: dict[str, int] = {}
    weak_items: list[dict[str, Any]] = []
```

### 3.5 事件类型（`EventKind`）

```python
EventKind = Literal[
    "action",     # 做了什么
    "dialogue",   # 说了什么（必须是本人台词）
    "decision",   # 做了什么决定
    "inference",  # 推理/判断
    "emotion",    # 情绪反应
    "belief",     # 信念/主张
    "relation",   # 与他人的关系变化
]
```

---

## 4. Stage ① 场景切分（纯规则）

### 4.1 章节识别

按优先级尝试，命中即停：

| 级别 | 判据 | 正则 |
|---|---|---|
| 1 | 中文小说章节 | `^\s*(第[一二三四五六七八九十百千零〇两0-9]+[章回节卷部篇折])\s*[^\n]{0,40}$` |
| 2 | 序/楔子/尾声 | `^\s*(序[章言]?|楔子|尾声|后记|番外)[^\n]{0,40}$` |
| 3 | Markdown 标题 | `^\s*#{1,3}\s+\S+` |
| 4 | 数字编号 | `^\s*\d+[、.]\s*\S+` |

一条都没命中 → **整个正文当一章**（`chapter_no = 0`），
并在覆盖度报告里标 `structure: flat`，让用户知道没有章节结构。

**章节号连续编号**：`chapter_no` 从 1 开始递增；
卷（`第X部`）也单独占一个 `chapter_no`（保持与原文字面顺序一致）。

### 4.2 场景切分

在每个章节内部：

```
段落 = 按空行（\n\s*\n）切
强分隔符段落：整行只由 * - · = # 组成且长度 ≤ 5   → 场景在此断开
弱分隔符段落：以时空跳转词开头（次日/翌日/与此同时/另一边/几个小时后/…）→ 断开

累积：buf += 段落
  - len(buf) >= target(1800) → 切出一个场景
  - len(段落) > max(3000)    → 硬切（步长 2400，重叠 400）
  - 切出前若 len(buf) < min(300) → 与下一段合并（不切出太小的场景）
```

场景文本保留原始换行（段落之间用 `\n`），这样引文校验能对上原文。

### 4.3 复杂度

`O(n)`，n = 正文字符数。13 万字约 20 ms。

---

## 5. Stage ② 出场索引（纯规则）

### 5.1 别名集构建

```python
def build_aliases(name, aliases=(), extra=()) -> list[str]:
    """别名集：全名 + 别名 + 短形式。

    短形式的推导要**保守**——把「波洛」推成「波」会误伤所有人。
    规则：
      - 中文名长度 ≥3 → 取后 2 字（「赫尔克里·波洛」→「波洛」）
      - 中文名长度 =2 → 整体
      - 含分隔符（·）→ 按分隔符切，取最后一段
      - 别名原样加入
    """
```

**不做**的事：不从正文里自动挖「侦探」「船长」这类职务称谓——
误伤风险远大于收益。职务称谓可以通过 `extra` 显式传入。

### 5.2 显式指称检测

```python
def find_mentions(scene_text, aliases) -> list[Mention]:
    """在场景里找出所有别名的出现位置。

    关键：**长别名优先 + 掩码**，避免「波洛」和「波」重复计数，
    也避免「夏洛克·福尔摩斯」被拆成两段。
    """
```

实现：别名按长度降序；扫到命中就把该区间用 `\x00` 掩掉，
再继续找下一个别名。返回 `(alias, start, end)` 列表。

### 5.3 代词延续

```python
PRONOUNS = ("他", "她", "他们", "她们", "二人", "两人", "众人")
```

判定：场景内出现任一代词 **且** 有 ≥1 次显式指称 → 该人物 `confidence='medium'`（若无显式指称则不判定）。

**不做**完整的共指消解——那要上模型，收益不抵成本。
代词延续只用来**提高召回**（不漏场景），
精确归属交给 Stage ③ 的说话人归属。

### 5.4 对话归属（Stage ② 的关键副产品）

> **本节按实现结果修订。**
> 最初的写法是两条固定正则，实测在《东方快车谋杀案》上
> 只能归属 10% 的引号段，而且会把下一句的说话人算到上一句头上。
> 下面是实际实现（`presence_index.py`）。

两条模式，**说话人由别名集驱动**（不是「任意 1~8 个汉字」）：

| 模式 | 结构 | 例 |
|---|---|---|
| 引号在前，说话人在后 | `“引语” + 别名(+称号) + 状语 + 说话动词` | `“我不相信。”波洛说。` |
| 说话人在前，引号在后 | `别名(+称号) + 状语 + 说话动词 + [：:，,]? + “引语”` | `波洛说：“这是谋杀。”` |
| 一句两段引语 | `“A” + 别名 + 状语 + 动词 + [，] + “B”` | `“走吧。”波洛说，“别等了。”` |

说话人取到后：

1. 去掉尾称（`波洛先生` → `波洛`）再匹配别名集；
2. 不在别名集里 → 该引语**不建立**目标人物的归属记录。

产出 `SpeakerLine(scene_id, speaker, quote, start)`。

#### 前置优先（实测踩出来的）

一条引语可能**同时**有前置和后置的说话人标记：

```
老王答道：“您真谨慎。”
波洛先生冷冷地说：“谨慎是必要的。”
```

`“您真谨慎。”` 前面是 `老王答道：`，后面是 `波洛先生冷冷地说`。
如果按「谁挨着就算谁的」，这句会被记成波洛说的——**正好是张冠李戴**。

所以规则是：**前置优先**。
有前置归属就用前置的，没有才用后置的。

实现上把两类匹配分别记进 `before` / `after` 两张表（键是「引文 + 引文在原文中的位置」），
合并时 `before` 优先。

#### 归属表查不到时的兜底：找出「这句到底是谁说的」

别名驱动的归属表只能回答「**这句是不是他说的**」，
回答不了「**这句明明是别人说的**」——
而后者才是张冠李戴的主要形态。

所以 Stage ③ 增加了第二道核对（`find_quote_owner()`）：

1. 在引文前后各找一段文本；
2. 用**不依赖别名集**的通用说话人正则找出那个说话人；
3. 说话人经过「去状语 + 取名」处理后，**不是**目标人物的别名 → 直接丢弃这条事件。

去状语这一步很关键：
`老王怒气冲冲地说` 里的名字是「老王」，中间是状语。
不剔除的话正则只会捕到「老王怒气冲冲」，永远匹配不上别名。

#### 为什么要做这些

《东方快车谋杀案》实测：

| 指标 | 只做别名归属 | 加上前置优先 + 归属兜底 |
|---|---|---|
| 归属确定（`certain`）事件 | 260 / 602（43%） | **371 / 775（48%）** |
| 被误算成主角的他人台词 | 多 | **0**（评测集守护） |

事件总数从 602 涨到 775——因为不再把「别人的台词算成主角的」当成证据丢掉了，
所以事件本来就变多了。

### 5.5 价值信号（三观用）

规则扫描，给句子打标：

| 类别 | 触发词 |
|---|---|
| `norm`（规范） | 应该、必须、一定、绝不、宁可、不可、不该、原则、底线 |
| `belief`（信念） | 我相信、我认为、在我看来、依我看、我以为、我深信、无疑 |
| `choice`（取舍） | 宁可…也不、虽然…但是、放弃、拒绝、牺牲 |
| `oath`（誓言） | 决不、永远、终身、一辈子、至死 |

产出 `value_marker`（单值，取第一个命中的类别）+ 命中词。

**不让模型自己找价值观**——它在 13 万字里「找价值观」会套话；
我们把带信号的句子挑出来给它，任务就简单了。

### 5.6 角色分级

按「显式指称次数 + 覆盖章节数」：

| role | 判据 |
|---|---|
| `protagonist` | 出现在 ≥ 20% 的场景，且 ≥ 5 个章节 |
| `major` | 出现在 ≥ 5% 的场景 |
| `minor` | 其余 |

---

## 6. Stage ③ 事件账本（LLM）

### 6.1 分批

```python
def batch_scenes(scenes, batch_size=5, max_chars=8000) -> list[list[Scene]]
```

按 `seq` 顺序切，**批次之间不重叠**（避免同一事件抽两次）。
一批的场景文本超过 `max_chars` 就提前截断（并在覆盖度里记 `skipped`）。

### 6.2 模型输出

```python
class _EventItem(BaseModel):
    scene_id: str = ""
    chapter: int = 0
    actor: str = Field(..., description="本批次中出现的人名；不确定写 other")
    kind: EventKind = "action"
    summary: str = Field(..., description="一句话概括这条事件")
    quote: str = Field(..., description="逐字原文（必填）")
    target: str = ""
    outcome: str = ""
    time_marker: str = ""
    value_marker: str = ""

class _EventResult(BaseModel):
    events: list[_EventItem] = Field(default_factory=list)
```

### 6.3 提示词（`prompts.py::EVENT_PROMPT`）

```
【角色：人物事件抽取】
你只能依据下面给出的原文片段作答。每条事件都必须附**逐字原文**。

【要抽取什么】
把片段里**目标人物**「{name}」的言行拆成结构化事件。
只写目标人物本人的事；其他人的行为不要写。

【事件类型】
action    做了什么（移动、查看、询问、操作…）
dialogue  说了什么（必须是**他本人的台词**，不是叙述者的转述）
decision  做了什么决定（选择、拒绝、改变计划…）
inference 推理或判断（分析、排除、得出结论…）
emotion   情绪反应（生气、犹豫、得意…）
belief    信念或主张（认为、相信、断言…）
relation  与他人的关系变化（信任、怀疑、亲近…）

【硬性要求】
1. quote 必须是片段里的**逐字**片段，截短到一句即可。
2. actor 只能是片段里真实出现的人名；不确定就写 other。
3. kind=dialogue 时，quote 必须是**人物说的话**（引号里的原话）。
   叙述者转述他说了什么，不算 dialogue。
4. 没有明确 outcome 就留空，不要编。
5. 没有 time_marker 就留空。
6. 宁可少写，不要凑数。

【原文片段】
{scenes}

【输出】
{"events": [...]}
```

### 6.4 校验（代码兜底，不只靠 prompt）

| 检查 | 动作 | 理由 |
|---|---|---|
| `quote` 逐字不在批次文本里 | **丢弃** | 铁律 |
| `actor` 不是别名集里的名字 | **丢弃** | 防张冠李戴 |
| `actor` == 目标人物 | 保留 | — |
| `kind=dialogue`，且该引语在归属表里说话人 ≠ 目标人物 | **丢弃** | 防张冠李戴（最关键的一条） |
| `kind=dialogue`，但该引语没有归属记录 | 保留，`attribution='uncertain'` | 不丢弃，但标弱 |
| `kind=dialogue`，但 quote 不在任何引号内 | 降级为 `action` | 转述不是台词 |

「该引语在归属表里」的匹配方式：归属表里某条 `quote` 与事件 `quote`
**互为子串**（事件引文是原句的截短）。

### 6.5 事件落库

每条事件生成 `event_id = sha1(character_id + scene_id + quote)[:16]`。
同一条事件在重跑时 id 相同 → 幂等。

---

## 6.6 Stage ③.5 章级摘要（LLM）

### 6.6.1 为什么中间必须有这一层

用户对流程的要求是三步：

```
按章总结相关人物的故事 / 对话 / 行动 → 拼接起来 → 基于拼接结果再总结
```

旧链路是「每 5 个场景抽一次事件 → 全书几百条事件一次性喂给归纳模型」。
从真实书（《东方快车谋杀案》，32 章 81 场景 353 条事件）实测暴露三个问题：

1. **事件是碎的**。「他检查了窗框」「他问了玛丽」——
   单看事件，模型推不出「这一章他在收网」。事件丢掉了**因果和顺序**。
2. **批次跨章**。每 5 个场景一批，第 3 章结尾和第 4 章开头落在同一批里，
   模型看到的是一个没有章节边界的片段。
3. **没有中间层**。碎事件直接跳到「观察入微」这种抽象结论，
   中间那条叙事线丢了——结论于是变成对事件的复述。

实测证据：早期实跑里「经验」维度产出的是桥段流水账
（「他检查了窗框；他去问玛丽；……」），而不是桥段的故事。

### 6.6.2 摘要的内容

一章 → 一段摘要，三个字段对应用户要的三样东西：

| 字段 | 含义 | 约束 |
|---|---|---|
| `story` | 这一章围绕他发生了什么（起因 + 经过） | 按叙事顺序，不下性格结论 |
| `dialogue` | 本人关键台词 `[{quote, gist}]` | `quote` **逐字**；`gist` 说这句起了什么作用 |
| `actions` | 关键动作 | 按叙事顺序，写「做了什么」不写评价 |
| `outcome` | 这一章的落点 / 转折 | 没有明显转折就写「局面未变」 |

摘要是**章 × 人物**的：同一章对不同人物给出不同摘要，
因为「他这一章经历了什么」因人而异。

### 6.6.3 校验（代码兜底）

摘要里的台词必须：

1. **逐字**出现在这一章的原文里；
2. **不是别人说的**——复用 Stage ② 的 `attribute_quote()`，
   `other` 一律丢弃。

> 这条铁律在这一层尤其重要：章级摘要是后面**所有**结论的输入，
> 它里面混进一句别人的台词，后面全跟着错。

### 6.6.4 拼接（第二步）

`build_storyline()` 把各章摘要按叙事顺序连成一条故事线。

超长时**按章分组压缩**，而不是从头截断——
从头截断等于只讲了前半本书，后面几十章的信息全丢，
用户还以为扫描读完了。

```
【第1章　一位重要的旅客】
故事：波洛在阿勒颇月台与杜波斯克中尉告别后登上陶鲁斯快车……
行动：登上列车；给列车员小费
台词：「一次只应该前进一步。」（定下证据标准）
落点：波洛抵达伊斯坦布尔并直接前往托凯琳旅馆。
```

### 6.6.5 缓存

一章一次模型调用，一本书几十章——**没有缓存，重扫一次就是几十次白花的钱**。

```
cache_key = sha256(
    f"digest:{content_hash}:{material_id}:{chapter_no}"
    f":{prompt_version}:{algorithm_version}"
)[:16]
```

正文哈希、章号、提示词版本、算法版本全部参与。
命中缓存的章直接复用旧摘要，不调模型。

---

## 7. Stage ④ 分维度归纳（LLM）

### 7.1 输入是「故事线 + 事件列表」，不是只有事件

每个维度吃**故事线**（叙事与因果）和**自己相关的事件子集**（证据）：

```
【他在这本书里的故事线（按章顺序拼接）】
【第1章　一位重要的旅客】
故事：波洛在阿勒颇月台与杜波斯克中尉告别后登上陶鲁斯快车……

【支撑事件清单】
[E12] 第5章 · action · 波洛要求列车员打开死者的行李
      引文：“把行李打开，我看看。”
      结果：发现了一把手枪
```

几百条事件也放得下（比几千字原文省得多）。

**故事线带来的是顺序和因果**，事件带来的是证据编号和逐字引文。
两者说的是同一件事的两个层次：故事线是**叙事**，事件是**证据**。
结论要从叙事里长出来，用事件来钉住。

> 「经历」维度是分批归纳的（每 8 章一批），
> 所以传给它的故事线也要**切成本批对应的章节**——
> 否则模型会忍不住把全书的阶段都写一遍。

### 7.2 六个维度的规则

| 维度 | 事件筛选 | 归纳规则 | 门槛 | 输出模型 |
|---|---|---|---|---|
| 性格 trait | action / decision / emotion / belief | 跨场景复现的行为模式才算特质 | ≥2 个**不同场景** | `_TraitItems` |
| 表达习惯 speech_habit | dialogue | 可复用的语用模式 | ≥3 条 | `_TraitItems` |
| 思考习惯 thinking_habit | inference / decision | 推理的**步骤结构** | ≥2 条 | `_TraitItems` |
| 经历 experience | 全部（按 chapter, seq 排序） | 按叙事顺序归并成**阶段** | — | `_PhaseItems` |
| 经验 case | 有 `outcome` 的事件 | 聚成案例：起因/处置/结果/收获 | 每案 ≥1 事件 | `_CaseItems` |
| 三观 values / worldview / life_philosophy | `value_marker` 非空 + 有代价的 decision | 归纳**原则**，必须引用原话 | ≥1 条 | `_PrincipleItems` |

### 7.3 输出模型

```python
class _TraitItems(BaseModel):
    items: list[_TraitItem]

class _TraitItem(BaseModel):
    title: str = Field(..., description="条目标题，如「观察入微」")
    detail: str = Field(default="", description="展开说明")
    support: list[int] = Field(default_factory=list, description="支持事件序号（E 编号的数字）")
    quote: str = Field(default="", description="代表性引文（逐字）")

class _PhaseItems(BaseModel):
    phases: list[_PhaseItem]

class _PhaseItem(BaseModel):
    title: str = Field(..., description="阶段名，如「初到伦敦」")
    span: str = Field(default="", description="章节范围，如「第 1~3 章」")
    summary: str = Field(default="", description="这个阶段发生了什么")
    events: list[int] = Field(default_factory=list, description="事件序号，按叙事顺序")
    outcome: str = Field(default="", description="这个阶段的结果/转折")

class _CaseItems(BaseModel):
    cases: list[_CaseItem]

class _CaseItem(BaseModel):
    title: str
    origin: str = Field(default="", description="起因")
    handling: str = Field(default="", description="处置")
    result: str = Field(default="", description="结果")
    lesson: str = Field(default="", description="收获")
    support: list[int] = Field(default_factory=list)

class _PrincipleItems(BaseModel):
    items: list[_PrincipleItem]

class _PrincipleItem(BaseModel):
    title: str = Field(..., description="原则，如「眼见为实」")
    detail: str = Field(default="")
    quote: str = Field(..., description="支撑这条原则的原话（逐字，必填）")
    support: list[int] = Field(default_factory=list)
```

### 7.4 反向验证（把归纳幻觉关在门外）

模型返回的每个条目都必须给出 `support`（支持事件序号）。
代码校验：

1. `support` 非空；
2. 每个序号都指向**该维度筛选后的事件子集**里的真实事件；
3. 门槛（性格 ≥2 个不同场景、表达习惯 ≥3 条）达标。

不达标 → **降级**为「单次表现」（进 `weak_items`），不进正式结论。

引文 `quote` 同样要逐字出现在**事件引文**里——
模型的「代表性引文」如果不是真的，就丢掉这条引文。

### 7.5 结论落库

归纳出的条目写成 `ExtractedFact`，`source_kind='scan'`：

| 维度 | category | title | detail |
|---|---|---|---|
| 性格 | `trait` | 条目标题 | 展开 + 支持场景数 |
| 表达习惯 | `speech_habit` | 模式名 | 展开 |
| 思考习惯 | `thinking_habit` | 步骤模板 | 展开 |
| 经历 | `experience` | 阶段名 | 摘要 + 章节范围 + 结果 |
| 经验 | `case` | 案例名 | 起因/处置/结果/收获 |
| 三观 | `values` / `worldview` / `life_philosophy` | 原则 | 展开 + 原话 |

这样它们和 `work` / `library` 两个通道的事实**同构**，
`build_card` 不用改就能把它们编译进人物卡。

---

---

## 7.5 Stage ④.5 人物总纲（LLM）

> 完整设计见 **[character-profile-overview.md](./character-profile-overview.md)**。
> 这里只记它在流水线里的位置与接口。

### 7.5.1 为什么它是独立的一层

八维归纳出来的是**并列的特征条目**（40 来条）。
它们回答「他有哪些属性」，不回答「**这个人整体是什么样的人**」。

不能让归纳阶段顺手产出一段总纲——
归纳的注意力在单个维度上，让它兼顾总纲，
结果要么是「性格：……；思考习惯：……」的**拼接**，
要么是**牺牲单维度的质量**。

所以总纲是独立的一层，有不同的输入和不同的任务：

| | 归纳（④） | 总纲（④.5） |
|---|---|---|
| 输入 | 原始事件账本（几百条） | **八个维度的归纳结论**（40 来条） |
| 任务 | 从事件归纳出<维度> | **这个人整体是什么样的人？** |
| 输出 | 并列条目 | **一段总纲 + 因果主线** |

用「维度结论」而不是原始事件，有两个理由：

1. **不重新消化原文**。总纲的工作是「**建立关系**」，不是「再抽一遍」。
   给它原始事件，它会退化成事件清单的另一种排版。
2. **规模可控**。4~9 千字一次调用放得下；原始事件放不下。

### 7.5.2 输出形态

```
总纲      一段散文（150~300 字）：这个人整体是什么样的人？
主线      3~5 条，每条是**因果链**：A → 所以 B → 因此 C
```

因果链与并列条目的区别：

```
❌ 并列：  他很细心 / 他很固执 / 他很自信
✅ 因果：  他相信只有事实能定案
          → 所以他宁可慢一步也不肯猜
          → 这让他在别人都急着下结论时反而最接近真相
```

### 7.5.3 代码兜底（不只靠提示词）

| 检查 | 判据 | 不合格时 |
|---|---|---|
| 不是拼接 | 总纲里出现 ≥3 个维度名 | 重试 |
| 长度 | < 80 字 / > 600 字 | 重试 |
| 主线数 | < 3 或 > 6 | 重试 |
| 主线是并列 | ≥2 条主线没有因果连接词 | 重试 |
| 引文逐字 | 必须逐字出现在被引用的维度条目里 | 丢弃引文，不降级成推断 |

重试一次，重试提示明确写出上一轮哪里不合格。

### 7.5.4 触发条件与失败

| 条件 | 行为 |
|---|---|
| 维度结论 ≥6 条且 ≥3 个非空维度 | 生成 |
| 素材不足 | **跳过**（`profile_status="skipped"`）——「这本书里还拼不出一个人」 |
| 模型调用失败 | `profile_status="failed"`，**维度结论照常保留** |

总纲是**附加层**，失败绝不影响已产出的维度结论。

### 7.5.5 落库与运行时

落库复用 `source_kind="scan"` 的事实通道，两个类别：

| category | 形状 | 标题 |
|---|---|---|
| `profile_overview` | 段落型 | 「人物总纲」 |
| `profile_throughline` | 条目型 | 主线名 |

**不进 `SAVED_DIMENSION_GROUPS`**——它不是第七个维度大类。
前端作为独立区块渲染，人工确认后写入 `card.profile`。

运行时放在提示词**最前面**（身份之后、性格之前）——
这份提示词其余部分全是并列清单，
总纲是唯一有因果结构的段落。

---

## 8. Stage ⑤ 覆盖度报告

```python
def build_coverage(material, scenes, char_scenes, events, dimensions) -> ScanCoverage
```

报告内容：

| 字段 | 含义 |
|---|---|
| `total_scenes` | 资料切出的场景总数 |
| `character_scenes` | 目标人物出场的场景数 |
| `scanned_scenes` | 实际读过（进入过批次）的场景数 |
| `skipped_scenes` | 因为批次超长被跳过的场景数 |
| `failed_batches` | LLM 调用失败的批次数 |
| `chapters_total` / `chapters_covered` / `chapters_missed` | 章节覆盖 |
| `dimension_counts` | 每个维度产出的条目数 |
| `weak_items` | 证据薄弱的条目（支持度不达门槛） |

**这个报告必须在 UI 上显式展示**——否则用户无法判断结果可不可信。

---

## 9. 增量与缓存

### 9.1 缓存键

```python
batch_id = sha256(
    f"{content_hash}:{material_id}:{batch_index}:{scene_ids}"
    f":{prompt_version}:{algorithm_version}"
)[:16]
```

- `content_hash` = `sha256(material.content)`
- `prompt_version` = `prompts.py` 里的 `PROMPT_VERSION` 常量
- `algorithm_version` = `prompts.py` 里的 `ALGORITHM_VERSION` 常量

> **两个版本都要参与。**
> `PROMPT_VERSION` 管「模型看到什么」，
> `ALGORITHM_VERSION` 管「我们怎么校验」（归属规则、逐字校验、转述降级）。
> 只改校验逻辑而不改提示词时，结果同样会变——
> 不失效缓存的话会读到旧结果，
> 而且这种 bug 最难查（代码是新的，数据是旧的）。
>
> 2026-02 加 `ALGORITHM_VERSION` 的原因：
> 对话归属改成「前置优先」+ 新增归属兜底后，
> 事件数从 602 变 775、归属确定率从 43% 变 48%——
> 旧缓存里的数字全是过时的。

### 9.2 复用规则

批次开始前先查 `character_events` 里是否已有相同 `batch_id` 的事件：
有 → 直接跳过这个批次（不调模型）。

效果：
- 正文没变 → 重跑 = 0 次调用；
- 加一本书 → 只跑新书；
- 改了某一段 → 只有那一批的 `content_hash` 变 → 重跑那一批。

### 9.3 归纳层的缓存

归纳是**整个 character × dimension** 级别的，
缓存在 `character_events` 的 `batch_id` 上不行——
单独加一张 `character_scan_runs` 表？**不**。
改用：归纳结果直接写成 `ExtractedFact(source_kind='scan')`，
事实本身带 `fact_id = sha1(character_id + category + title + 'scan')`，
所以「重跑归纳」= 先删该 character's scan 事实，再写新的。
幂等，且不引入新表。

### 9.4 归纳失败的三种形态（都要可见）

「这个维度 0 条」有**三种**完全不同的原因，混在一起就没法排查：

| 形态 | 判据 | 含义 | 覆盖度字段 |
|---|---|---|---|
| 调用挂了 | 模型调用抛异常 | 要重试 | `failed_dimensions` |
| 没有可用事件 | 该维度需要的事件类型在书里没出现 | **是事实**，不用管 | `empty_dimensions` |
| 证据不够 | 模型给了结论，但全部卡在门槛下 | 要**再试一次** | `weak_items` |

第三种最隐蔽：模型返回了东西，但每条只引了 1 条事件（门槛是 2 条），
于是这个维度产出 0 条——看起来像「这个人没有这个维度」。

所以归纳层加了一次**带提示的重试**：
全部结论卡门槛时，把门槛明确写进提示词（「每条结论至少引用 N 条事件。
上一轮的引用数量不够，全部作废了。」）、提高温度换一次采样。

实测《东方快车谋杀案》：
重试前 `weak` 有 89 条、世界观产出 0 条；
重试后 `weak` 降到 3 条、八个维度全部有产出。

> 这一条也说明了为什么「0 条」不能一律当成失败：
> 归错类别会把「事实」标成「故障」，用户白折腾。

### 9.5 引文形态要统一

模型有时返回 `“你也来了。”`（带引号），有时返回 `你也来了。`。
两种都逐字，但**混在一起**会让：

- 事件引文一会儿带引号一会儿不带；
- 与对话归属表的比对变难（归属表存的是引号**内**的内容）。

所以统一用 `_normalize_quote()` 剥掉外层引号。
这改变了事件引文的形态，所以 `ALGORITHM_VERSION` 从 `scan-algo-v2` 升到 `scan-algo-v3`，
旧缓存自动失效重跑。

---

## 10. 归纳质量：怎么让 LLM 真的在「归纳」

这是 M11 之后又一轮修正的核心。

### 10.1 病根：模型把「归纳」做成了「摘抄」

第一版实现在《东方快车谋杀案》上的产出是这样的：

```
[trait] 怀疑一切、不轻下结论
  detail: 表示在最后一分钟之前怀疑每一个人；强调一次只前进一步、尚无确凿证据；
          否认自己是魔术师，承认也迷惑不解。

[case] 案件时间表与名单整理
  detail: 起因：...；处置：A；B；C；D；E；F；G；H；结果：...；收获：...
```

看得出问题：
**这是把事件清单里的描述用「；」串起来了**，不是归纳。
内容不少，但**没有提升**——用户看到的是一份带分类的流水账。

根因有两个：
1. prompt 只说了「归纳」，没说「**不能照抄事件描述**」；
2. 模型看到事件清单里每条都带一句简短描述（`summary`），
   而 `support` 又要求列事件编号——
   最省力且不违反显式约束的做法就是把描述也列上。

### 10.2 修法一：prompt 明确禁止，并给正反例

`INDUCE_SYSTEM` 里加了「最重要的一节」：

- 明确说「你不是在复述发生了什么，你是在回答『这说明他是个怎样的人』」；
- 明确说「禁止把事件清单里『事件：』那一行的描述原样抄下来、用分号串成清单」；
- 给一个**反面例子**和一个**正面例子**。

各维度规则也补了「写作角度」，并特别区分三观的三个角度：

| 维度 | 角度 |
|---|---|
| 价值观 | 他看重什么、什么不可交换 |
| 世界观 | 他对人和事的**基本假设**（默认每个人都有可能？默认巧合太多就有人操纵？） |
| 人生观 | 他怎么对待生活与自身（时间、耐心、挫折、命运） |

### 10.3 修法二：代码兜底——检测「罗列」并强制重试

不能只靠 prompt。所以加了 `_looks_like_listing()`：

事件清单里每条都带一句简短的 `summary`（如「波洛看着炉火」）。
**归纳应该转述，不该照抄**——所以：

| 判据 | 含义 |
|---|---|
| 照抄事件描述的字符占比 > 25% | 在复述，不是在归纳 |
| 照抄了 ≥ 3 条不同的事件描述 | 同上 |
| 一句里 ≥ 3 个分号 | 清单式排版 |

命中就判定为「不合格」，**重试一次**，
并把整改要求明确写进提示词（「那是摘抄不是归纳，全部作废」）。

### 10.4 修法三：模型返回空也要重试

还有一种失败长得像「这个维度不存在」：**模型返回了空 `items`**。

实测踩到：世界观和经验两个维度偶发返回空，
于是这两个维度产出 0 条——看上去像「这个人没有这两面」。

所以重试条件从「全部结论卡门槛下」扩到：

| 情况 | 重试时的提示 |
|---|---|
| 模型什么都没写 | 「上一轮你什么都没写……请至少写出 1 条」 |
| 写了但没通过校验 | 「support 里必须是真实存在的编号」 |
| 写成了罗列 | 「那是摘抄不是归纳，重新写」 |

### 10.5 修法四：三观三维度语义去重（用 LLM 判断）

价值观 / 世界观 / 人生观吃的是**同一批**事件，
所以模型很容易产出三条几乎一样的结论。

**为什么不能靠字面相似度**：

| 情况 | 字面相似度 | 该不该删 |
|---|---|---|
| 「不因请求而动摇的判断」vs「对无法答应的事直接说不」 | 只有 0.3 | **该删**（同一件事，换了说法） |
| 「一次只前进一步」（价值观）vs「人生要一步一步走」（人生观） | 接近 | **不该删**（角度确实不同） |

中文里讲同一件事可以有一百种说法，字面相似度抓不住；
反过来，角度不同的两条字面却可能很像。

所以去重交给 **LLM**：把候选条目列出来，让它**分组**（哪些在讲同一件事），
再由**代码**按维度优先级决定保留哪条
（价值观 > 世界观 > 人生观）。

> **为什么「保留哪条」不让模型选**：
> 实测模型选「更贴切的那条」时不稳定——
> 把价值观的条目判给了人生观。
> 而优先级是明知的，写死在代码里更可靠。
> 模型只回答它擅长的那件事：这两条是不是在讲同一件事。

### 10.6 修法五：输出被截断的半句话

模型输出超过服务端 `max_tokens` 时，JSON 会被拦腰截断，
宽松解析再把半句话填回来——用户看到的是：

```
收获：他学会盘问不是照本宣科，而
```

两个修法：
1. **限制每条结论的 support 数量**（上限 8 条）——
   不限的话模型会把整个场景的 30~56 条事件全列上，JSON 必然超长；
2. **收尾修剪**——`_trim_incomplete_tail()` 去掉末尾不完整的句子，
   `_limit_detail()` 把过长的详情截到 600 字以内。

### 10.7 修正效果

同一本书、同一条事件账本（事件没变，只重跑归纳）：

| | 修正前 | 修正后 |
|---|---|---|
| `[trait]` 示例 | 「表示…怀疑每一个人；强调…；否认…」 | 「波洛在旅途中始终把眼睛睁着：不露声色地研究同车旅客…这种观察不是被动的看，而是带着目的的搜集——他习惯先把人看透，再决定怎么应对。」 |
| `[case]` 处置字段 | 8 条事件用分号罗列 | 「波洛没有照单全收，而是边听边记，对犹豫的回答格外留意…他用温和的态度让证人放松，再用细节追问戳破编造的故事。」 |
| 三观重复 | 价值观/世界观/人生观各 3 条，其中 6 条实质重复 | 去重后共 3 条，无重复 |
| 截断 | 有（「收获：…而」） | 无 |
| 归纳条数 | 60 条 | 37~47 条（**每条更密**） |

> 条数变少不是退化——去掉的是重复项和罗列式的低质量条目。
> 用户看到的是「这个人是什么样的人」，而不是「他做过哪 56 件事」。


---

## 10. 接口

### 10.1 REST

| 接口 | 说明 |
|---|---|
| `POST /api/library/characters/{id}/scan` | 启动扫描（后台任务），body：`{material_ids?, dimensions?, batch_size?}` |
| `GET /api/library/characters/{id}/scan` | 最近一次扫描的进度 + 覆盖度 |
| `GET /api/library/characters/{id}/scan/{job_id}` | 指定任务的进度 + 覆盖度 |
| `GET /api/library/characters/{id}/scan/{job_id}/stream` | SSE 实时进度 |
| `GET /api/library/characters/{id}/events` | 事件账本（分页 + 按 kind 过滤） |
| `GET /api/library/characters/{id}/scenes` | 场景树 + 出场索引 |
| `DELETE /api/library/characters/{id}/scan` | 清空扫描结果（只清 scan 通道） |

### 10.2 SSE 事件

复用 `contracts/events.py` 的事件模型：

```
scan.started   {job_id, material_id, total_scenes, character_scenes, batches}
scan.progress  {job_id, done_batches, total_batches, elapsed}
scan.batch_ok  {job_id, batch_id, events_found}
scan.batch_err {job_id, batch_id, error}
scan.induce    {job_id, dimension, items}
scan.finished  {job_id, coverage}
scan.failed    {job_id, error}
```

### 10.3 选项

`/api/options` 新增：

| 分组 | 内容 |
|---|---|
| `scan_dimensions` | 六个维度的 key + label（与 `SAVED_DIMENSION_GROUPS` 一致） |
| `scan_event_kinds` | 七种事件类型的 key + label |
| `scan_roles` | 三种角色分级的 key + label |

---

## 11. 分阶段实施

| 阶段 | 内容 | 依赖 | 验收 |
|---|---|---|---|
| **M11-a** | 契约 + FS-16 存储 + Stage ① 切分 + Stage ② 出场索引 | — | 章节/场景数正确；对《东方快车》章节覆盖 100%；别名集能命中；对白归属能解析 |
| **M11-b** | Stage ③ 事件账本（提示 + 校验 + 落库） | M11-a | 事件带逐字引文；**张冠李戴被拦截**（构造用例）；quote 不逐字的被丢弃 |
| **M11-c** | Stage ④ 归纳 + Stage ⑤ 覆盖度 + 写回 `ExtractedFact` | M11-b | 六维都有产出；门槛生效（单次行为不进正式结论）；覆盖度报告正确 |
| **M11-d** | 增量缓存 + 后台任务 + SSE + API + 前端面板 | M11-c | 二次运行 0 次模型调用；进度实时可见 |
| **M11-e** | 评测集 + 回归守护 + 灰度切换 | M11-d | 指标下限守护生效；旧链路仍可用 |

每个阶段独立可验收、可回滚。

---

## 11.5 维度定义：一份规格，三处共用

### 11.5.1 问题：同一个维度，三处说法不一样

用户对每个维度都有明确的产品定义：

| 维度 | 定义 |
|---|---|
| 经验 | 直接总结整个小说中的各个桥段和经历 |
| 人生观 | 通过小说中的人物的言行，总结他的人生观 |
| 价值观 | 通过人物的言行，总结他的价值观 |
| 世界观 | 通过小说中的人物的言行，总结他的世界观 |
| 表达习惯 | 根据他的语言，提取他表达事物和思想的习惯，**为了以后能够演绎新的故事** |
| 思考习惯 | 根据人物的言行去推测他的思考习惯，**为了以后在新的故事去演绎这个人物的思考，并且可以在新故事里驱动人物去行动** |

而实现里这三处是**各写各的**：

1. 界面上的维度选择器只有个**名字**，用户勾选时不知道会得到什么；
2. 扫描 / 资料库抽取的**提示词**另写一套说法，和界面对不上；
3. **运行时人物提示词**不知道抽出来的东西是干什么用的——
   经验、表达习惯、思考习惯要么没进去，要么只进去前三条。

结果就是「抽了一堆东西，但演绎时用不上」。

### 11.5.2 解法：`DIMENSION_SPECS` 作为唯一定义源

`src/digital_person/contracts/library.py`：

```python
DIMENSION_SPECS: dict[str, dict[str, str]] = {
    "case": {
        "label": "经验",
        "definition": "直接总结整个小说中的各个桥段和经历。",
        "purpose": (
            "作为可复用的素材：他在新故事里遇到类似局面时，"
            "可以调用以前处理过的桥段。"
        ),
    },
    ...
}
```

三处都从它派生：

| 位置 | 怎么用 |
|---|---|
| `GET /api/options` | 下发 `definition` + `purpose`，界面直接显示 |
| 扫描 `DIMENSION_RULES` / 资料库 `CATEGORY_LIBRARY_NOTES` | 提示词按它写，不再另编一套 |
| 运行时 `PersonaRenderer` | 按 `purpose` 标注这段在演绎时怎么用 |

**`definition` 和 `purpose` 分开**是有意的：

- `definition` = **抽什么**；
- `purpose` = **抽出来干什么用**。

后者决定内容该怎么写——
「为了驱动角色行动」和「为了存档」要写的不是一回事：

```
思考习惯：……写成**可以直接照着做的行动倾向**——
「遇到信息不足时先确认事实再下结论」这样的句子，
而不是「他思考很谨慎」这种无法执行的评价。
```

### 11.5.3 运行时提示词的补全

之前运行时人物提示词只带了 `reasoning_style` / `tone`（各是前三条的拼接），
其余抽出来的条目**根本没进 prompt**。现在全部进：

| 段落 | 内容 |
|---|---|
| `[思考习惯 —— 遇到事情时你脑子里怎么转]` | 全部 `thinking_habits` + 「遇到需要你拿主意的事，按这些套路推进」 |
| `[表达习惯的细节 —— 你怎么把一件事说出来]` | 全部 `habits` + 「这是表达事物和思想时反复出现的方式」 |
| `[经验 —— 你以前处理过的桥段]` | 全部 `known_cases`（**带正文**）+ 「遇到类似局面时可以调用这些经验」 |

### 11.5.1 「经验」的正文与证据：最后一步丢了

实测真实书时发现「经验」这一维度在**最后一步**丢掉了大半内容。

| 阶段 | 「经验」长什么样 |
|---|---|
| 扫描产出（`material_facts`） | 完整：「起因 / 处置 / 结果 / 收获」+ 逐字引文 + 章号 |
| 编译进人物卡（`build_card`） | **只剩标题** ——「接手案件与现场勘查」 |
| 运行时提示词 | 「- 接手案件与现场勘查」 |

后果很直接：提示词里写着

> ※ 遇到类似局面时可以调用这些经验：**当时怎么想、怎么做的、结果如何**。

但模型实际拿到的是几个**光秃秃的标题**——
承诺给模型的东西根本没给。

**根因**：`Experience.known_cases` 是 `list[str]`。
字符串装不下「标题 + 正文 + 证据」三样东西，
于是正文和证据在编译那一步被挤掉了。

**修复**：引入 `CaseStudy`（`title` + `detail` + `evidence`），
`known_cases` 改成 `list[CaseStudy]`；`TimelineEvent` 同样补上 `detail`。

```python
class CaseStudy(BaseModel):
    title: str        # 桥段名
    detail: str       # 起因 / 处置 / 结果 / 收获
    evidence: list[Evidence] = []
```

连带要改的地方：合并预览（「修改前」那一栏要显示完整内容）、
`_saved_dimensions`（前端「已保存的人物要素 → 经验」）、
运行时提示词、前端 `cardEvidence()`（把「经验」的证据也收进去）。

> **通用教训**：跨层传递结构化内容时，
> 「用一个字符串装下所有东西」是个陷阱——
> 字符串没有地方放证据，最后只能靠拼接把人读的内容和模型读的内容割裂开。

---

## 11.6 三观三维度：取材、合并与「0 条」

### 11.6.1 取材：不能只给「带价值信号的句子」

三观吃的是同一批素材，所以三个维度天然会产出重合的结论。
一开始的去重思路是「同一件事只留一条」。

但实测发现更基础的问题：**素材太少**。

在《东方快车谋杀案》上，带价值信号的事件只有 **3~8 条**，
模型拿着这点素材要写「他对人和事的基本假设」，
写不出来就**交白卷**（两次重试都空）。

试过「把 belief + decision + action 合并起来给模型」——
素材从 5 条变成 18 条，但**那 18 条里 15 条是噪音**：
「这回可没闩上」「事情复杂着哩」「我属于全世界」全被归成了 `belief`。

**根因不在数量，在 `belief` 的判定太宽**。
原来的定义是：

```
belief    信念或主张（认为、相信、断言…）
```

「断言」两个字让模型把所有断言都归成 belief。
收紧成：

```
belief    信念或主张——他**据以行动的原则性判断**
          （如「一次只应该前进一步」「证据不足就不能下结论」）。
          **单纯的观察、推论、断言、结论都不算 belief**——
          那些是 inference。
          判据：这句话能不能被当成「他相信什么」来引用？
          不能，就不要用 belief。
```

噪音从源头就没了。

### 11.6.2 三个维度用**不同的取材侧重**

光改 `belief` 还不够：三个维度吃同一批事件，产出必然高度重合，
只能靠事后去重收拾——而去重会随机把某一维度清空。

所以让三个维度**刻意用不同的取材侧重**：

| 维度 | 取材 | 理由 |
|---|---|---|
| 价值观 | `belief` + `decision` | 他信什么、他怎么取舍 |
| 世界观 | `belief` + `inference` + `decision` | 他怎么理解世界 |
| 人生观 | `decision` + `action` + `belief` | 他怎么对待生活与自身 |

### 11.6.3 去重判据：只删「同一句原文」

即使取材不同，仍会有真正的重复。用 LLM 分组判断「哪些在讲同一件事」，
但**合并判据收紧到「引用了同一句原文」**：

```
证据未到，一步不越（价值观）      ←「一次只应该前进一步…」
一步一步来，不急于求成（人生观）  ←「我们一步一步来，不要着急。」
```

这两条模型判为「讲同一件事」，但引用的是**不同原文**，
讲的是两件事：前者是「什么算证据」的规矩，后者是「对待过程的节奏」。

删掉之后**人生观整个空了**——用户勾的「人生观」白勾了。

所以规则变成：

> **只有「同一句原文被讲了两遍」才删。**
> 三个维度吃同一批素材、角度重叠是**正常**的——
> 那正是用户要的东西：价值观 / 世界观 / 人生观各写各的角度。

### 11.6.4 「0 条」现在有四种可能

| 形态 | 字段 | 含义 |
|---|---|---|
| 调用挂了 | `failed_dimensions` | 要重试 |
| 模型没给结论 | `failed_dimensions`（`kind=no_conclusion`） | 事件明明有，模型就是没写——重试后仍空 |
| 书里真没有 | `empty_dimensions` | 事实 |
| 被合并过去 | `merged_dimensions` | 不是「没有」，是归到另一维度去了 |

最后一种**必须单列**：
混进「本书里没有相应事件」是**错的**——
会让用户以为这个人物真的没有这一面。

SSE 相应分三个事件：
`scan.dimension_failed` / `scan.dimension_empty` / `scan.dimension_merged`。

---

## 11.7 资料库通道：为什么抽出来的人生观是别人的话

### 11.7.1 现象

从资料库对《东方快车谋杀案》提取波洛的「人生观」，得到：

> **人生观**：「怎么样？」鲍克先生问道，「你相信这个美国人的话吗？」

这句话是**鲍克**说的，内容与人生观毫无关系。

同一批结果里还有一条更隐蔽的：

> **世界观**：「可能是为了更为忠实吧。给破案添些麻烦。」

原文是：

```
“又是一个谎言，她为什么要这样呢？”      ← 波洛
“可能是为了更为忠实吧。给破案添些麻烦。” ← 另一个人
```

两句话挨在一起、都没有说话人标签，**后一句被安到了波洛头上**。

### 11.7.2 根因：资料库通道只做了「逐字」，没做「归属」

扫描通道（Stage ② / ③）早就有说话人归属：
`find_speaker_lines` 解析显式标签、`find_quote_owner` 抓「这句其实是别人说的」、
`attribution: certain | uncertain` 一路带到事件账本。

**资料库通道（RAG 链路）完全没有这一层。** 它的证据校验只有一句：

```python
valid = [ev for ev in evidence if _quote_in(ev.quote, corpus)]   # 逐字出现在片段里
```

「逐字出现过」和「这句话是他说」是两件完全不同的事。
前者只防**编造**，不防**张冠李戴**——而张冠李戴才是这条链路的主要错误形态。

三个叠加的缺陷：

| # | 缺陷 | 后果 |
|---|---|---|
| 1 | 引文归属从未校验 | 别人的台词算到主角头上 |
| 2 | 检索 query 与维度不匹配时仍强行产出 | 《东方快车》没有人生观材料，模型只能硬抽一句 |
| 3 | 「0 条」没有出口 | 模型不敢交白卷，用户也看不到「这本书里没有」 |

第 2 条最要命。`life_philosophy` 的检索词是
`人生观 人生 命运 生死 活法 处世 无为 长安 求道`——
在一本侦探小说里几乎不出现，召回的还是普通对话块，
而提示词只说「提取人生观」，模型于是抓一句凑数。

### 11.7.3 实测：能确认归属的台词只有四成

按 `“…”` 统计全书 3113 句台词：

| 归属线索 | 占比 |
|---|---|
| 说话标签在引文**内部**（`“……”鲍克先生问道，“……”`） | 22.5% |
| 说话标签紧跟在引文**后面** | 20.6% |

也就是说**约六成台词在字面上根本没有说话人**，是中英文小说里最常见的
交替对白。对这些台词做归属，必须显式承认「查不出来」，
而不是默认算给主角。

### 11.7.4 修法：三道门槛 + 一个诚实的出口

**① 引文归属三态判定（代码硬门槛）**

`attribute_quote()` 返回 `target | other | unknown` 三态，
而不是 `find_quote_owner()` 的「有权 / 无权」两态：

```
if 是台词:
    other   → 丢弃（这句是别人说的）
    unknown → 丢弃（无法确认是他说的）
    target  → 采纳
else:  # 叙述文字
    附近的窗口里得出现本人
```

「unknown 也丢弃」是刻意的：把「查不出来」当成「是他」，
就是把交替对白里别人的台词算到他头上——这正是第 2 个 bug 的成因。

**② 引文内部的说话标签必须夹在两对引号之间**

第一版把「引文里出现说 / 问 / 道」当成标签，于是：

```
“我要指出，我们手头还没有证据”       → 说话人成了「我要」
“我还能想出另外十一种高明的解释”     → 说话人成了「十一种高明的」
```

反而把**本该采纳**的证据判死。正确的结构是「台词 + 旁白 + 台词」：

```python
_INNER_TAG = re.compile(r"”\s*([一-鿿]{2,4}?)…(?:说|问|道…)…[^“”]{0,6}?“")
```

位置约束把假阳性几乎降到零。另外排掉**介词引导的听者**：
`福尔摩斯对人说` 里「人」是被说的对象，不是说话人。

**③ 引文必须是一句完整的话**

模型把「可截短到一句」执行成「截半个短语」，
`「不，」`、`「这就是，」` 这类证据用户根本无法核验。

```
长度 ≥ 6 且以 。！？… 收尾
```

**④ 允许并说明「0 条」**

提示词明确写「返回空列表是正确答案」，
并且每个维度都上报一条原因：

```
✗ 人生观 0 条 —— 这些片段里确实没有可用材料
✗ 价值观 0 条 —— 证据不符合要求（无法确认这句是本人说的）
✗ 经验   0 条 —— 没有召回到相关片段
```

三种「0 条」含义完全不同，混成一句「提取完成：0 条」，
用户没法判断该重试、该换资料、还是这本书里本来就没有。

### 11.7.5 修复前后对比（《东方快车谋杀案》，真实模型）

| 维度 | 修复前 | 修复后 |
|---|---|---|
| 人生观 | 2 条，含鲍克先生的台词 | **0 条**（附原因） |
| 世界观 | 5 条，含他人台词 | 1~2 条，全部可归属 |
| 价值观 | 4 条 | 2~3 条，全部可归属 |
| 表达习惯 | 有半句碎片 | 4 条，均为完整台词 |
| 思考习惯 | — | 4 条 |

**代价是产出变少**。这是正确的方向：证据要么能追溯，要么不要。
「人生观看不出来」对一本侦探小说是**正确答案**，不是失败。

### 11.7.6 仍未解决

- **无标签交替对白**仍然查不出归属，只能判 `unknown` 而丢弃。
  要真正解决，得做交替说话人推断（两人对白轮替）或多说话人归属模型。
  当前选择是「宁可少一条」。
- **`「」` 引号**暂未纳入台词判定（中文小说多用 `“”`）。
  用 `「」` 的文本会走「叙述文字」通道，检查弱一档。
- 资料库通道本质上是**短文本降级路径**。
  十几万字的长篇，正确做法是走深度扫描（Stage ①~⑤），
  那里有场景、出场索引和事件账本。

---

## 12. 风险与对策（实施层面）

| 风险 | 对策 |
|---|---|
| 场景切分质量差（无章节标记） | 多级识别 + 回退；覆盖度报告显式标 `structure: flat` |
| 对话归属误判（同名 / 昵称冲突） | 别名集去重；匹配不到就 `uncertain` 而不是猜 |
| LLM 事件抽取漂移 | 逐字铁律 + actor 白名单 + 说话人核对；不达标就丢 |
| 归纳幻觉 | `support` 反向验证 + 门槛 + 引文逐字校验 |
| 成本高 | 缓存 + 快模型跑 Stage ③ + 粗筛（次要人物只读重要场景） |
| 长任务阻塞 | 后台 asyncio 任务 + SSE 进度；接口立即返回 `job_id` |
| 与旧事实混淆 | 新 `source_kind='scan'`，分开存、分开清、编译时合并 |

---

## 13. 与旧链路的关系

```
短文本（一篇文章 / 一个片段）
    → extract / extract-library（旧链路，快，1~4 次调用）

长文本（整本书）
    → scan（新链路，16~25 次调用，覆盖全章）
```

两者产出的都是 `ExtractedFact`，只是 `source_kind` 不同，
所以**人物卡、合并预览、保存到人物卡**这些下游功能完全复用。

UI 上按资料字数自动选择，用户也可手动切换。

---

## 14. 评测集与指标下限（M11-e）

### 14.1 为什么必须有

深度扫描是一条**长链路**：切场景 → 出场索引 → 事件账本 → 分维度归纳。
每一环都可能悄悄坏掉，而坏掉的表现往往是「看起来还挺像回事」：

- 出场索引漏了 30% 的章节 → 归纳出来的要素少一半，但读起来没毛病；
- 事件账本把别人的台词算成主角的 → 「表达习惯」全是别人的习惯；
- 归纳把单次行为当成稳定特质 → 人物画像看着丰富，其实全是噪声。

**光看输出没法判断对错**，必须有标注集 + 指标下限。

### 14.2 评测用例

在 `src/digital_person/eval/cases/*.json`：

```json
{
  "name": "张冠李戴陷阱：别人的台词不能算成主角的",
  "material": "第一章　对话\n\n“你怎么能这样做？”老王怒气冲冲地说。\n\n波洛平静地答道：“因为不得不这样做。”\n...",
  "character": { "name": "波洛", "aliases": [] },
  "expect": {
    "scenes_min": 1,
    "chapters_total": 1,
    "chapters_covered": 1,
    "events_min": 3,
    "dimensions": ["speech_habit"],
    "must_include": []
  }
}
```

现有四个用例：

| 用例 | 考的是什么 |
|---|---|
| 单人物短场景 | 基本链路：切分 → 出场 → 事件 → 归纳 |
| **张冠李戴陷阱** | 老王的台词不能算成波洛的 |
| 称号处理 | 「波洛先生」必须能认出是同一个人 |
| 多章节覆盖 | 不能只扫开头 |

### 14.3 指标与下限

在 `src/digital_person/eval/scan_metrics.py::METRIC_FLOORS`：

| 指标 | 下限 | 含义 |
|---|---|---|
| `chapter_coverage` | 0.80 | 章节覆盖率——漏章节是旧链路最大的问题 |
| `scene_coverage` | 0.70 | 实际扫描的场景 / 人物出场的场景 |
| `event_verbatim` | 0.95 | 引文逐字率——铁律 |
| `attribution_accuracy` | 0.20 | 归属确定率 |
| `dimension_recall` | 0.50 | 标注要求的维度里有产出的比例 |
| `keyword_recall` | 0.50 | 必须出现的关键词命中率 |

低于下限 **测试直接失败**——这是回归护栏。
否则改一次提示词、换一个模型，指标悄悄掉了都没人知道。

### 14.4 结构性下限

比例类指标在样本很少时会失真，所以绝对数量也要卡一道：

- 场景数 ≥ `scenes_min`
- 事件数 ≥ `events_min`
- 章节总数 / 覆盖章节数必须**等于**标注值（不是「至少」——
  覆盖多了说明切分或统计有 bug）

### 14.5 静态守护（不止一个）

除了指标，还有两个静态守护：

| 守护 | 抓什么 |
|---|---|
| `tests/test_frontend_has_no_undefined_function_calls` | 前端调用了从未声明的函数 |
| `tests/frontend_smoke.mjs` | **真跑**一遍前端，捕获作用域错误 |

第二个尤其重要：
`node --check` 只能查语法，语法完全合法的代码照样能在运行时炸。
实测踩过：`loadScanCoverage(cid)` 里的 `cid` 在那个作用域根本不存在——
点进人物卡详情页就抛 `ReferenceError`，**整个详情页渲染中断**，
页面上没有任何报错提示。

静态正则抓不到这类问题（`cid` 在文件别处确实声明过），
所以用 DOM 桩把 app.js 加载起来、把各个页面的渲染函数跑一遍。
