# Web 客户端：技术选型说明

> 对应问题：**给数字人物系统加一个 client UI，用哪种轻量级跨平台方案？**

---

## 1. 结论

**选定：FastAPI + 零构建单页前端（原生 HTML/CSS/JS + SSE）**

启动方式：

```bash
digital-person ui              # 默认 http://127.0.0.1:8000
digital-person ui --host 0.0.0.0 --port 9000
```

浏览器打开即用；无 API Key 时自动回退 Mock 模型，**离线可完整演示**。

---

## 2. 候选方案实测对比

不靠印象，选型前把每个方案的**完整依赖树**拉下来实测体积：

| 方案 | 完整依赖 | 包数 | 跨平台 | 交互自由度 | 流式 | 结论 |
|---|---|---|---|---|---|---|
| **FastAPI + 静态前端** | **3.4 MB** | 14 | 浏览器（任意设备） | 最高 | SSE | ✅ **选定** |
| Textual（TUI） | 2.6 MB | 9 | 仅终端 | 中 | 支持 | 备选：SSH / 容器内无浏览器时用 |
| Flet | 1.5 MB + **Flutter 引擎 ~100 MB** | 12 | 桌面应用 | 中高 | 支持 | ❌ wheel 小是假的，运行时仍要下引擎 |
| NiceGUI | **17.4 MB** | 49 | 浏览器 | 高 | 支持 | ❌ Python 方案里最重；状态管理受限、升级有破坏性变更 |
| Gradio | 大 | 40+ | 浏览器 | 低 | 弱 | ❌ 适合数据看板，不适合聊天/故事的定制交互 |
| Electron / Tauri + React | 大 | 需 npm 工具链 | 桌面 | 最高 | 支持 | ❌ 与「轻量」相悖；且要引入第二语言栈 |

### 为什么是 FastAPI 而不是 NiceGUI / Flet

1. **依赖已经预埋**。`pyproject.toml` 早已声明 `api = ["fastapi>=0.110", "uvicorn>=0.29"]`，
   而 IS-05 `APIGateway` 的 docstring 就写着「框架无关，可挂到 FastAPI」。
   本次工作是**把已有的设计兑现**，而不是引入新框架。
2. **零框架锁定**。NiceGUI 要求每个页面写一个 Python 函数 + 状态管理；
   FastAPI + 原生前端则是普通 HTTP，任何人接手都能改。
3. **前端零构建**。静态资源是纯 HTML/CSS/JS，**不需要 npm、不需要打包**，
   可以直接随 Python 包分发——`pip install` 后就能跑。
4. **体量最小**。3.4 MB vs NiceGUI 的 17.4 MB。

### 为什么不用 Textual 作为主 UI

Textual 最轻（2.6 MB）、纯 Python、无子进程，在终端里体验很好。
但本项目需要展示：**人物卡的多维度结构**、**故事回放**、**实时事件流**——
这些在终端里要么退化成纯文本，要么需要大量自绘。

因此定位为**互补而非替代**：
- 浏览器 = 主 UI（演示、审核台、移动端）
- 终端 = 无浏览器环境（SSH 到服务器、容器内）的兜底，CLI 已覆盖这个场景

### SSE 而非 WebSocket

服务端 → 客户端是**单向**的（对话结果、故事事件、OOC 标记）。
SSE 在 HTTP/1.1 下更简单：自带断线重连、不需要额外依赖、可以直接用 `curl -N` 调试。
只有需要**客户端主动高频推送**（如协同编辑）时才值得上 WebSocket。

---

## 3. 架构定位

Web 层是**表现层适配器**，不参与业务编排：

```
web/  （HTTP 适配：路由、校验、响应整形、SSE 序列化）
  │
  ▼
core/integration/  （IS-01~IS-07：用例编排）
  │
  ▼
core/bu/ → core/fs/
```

`web/` **不得**直接 import BU 或 FS 的实现——否则同一份业务逻辑会在 web 里
出现第二份实现。这条约束由 `tests/test_architecture.py` 自动校验：

```python
def test_web_is_presentation_adapter_only():
    """web/ 是表现层适配器：只能依赖 IS 层，不得直接碰 BU/FS 的实现。"""
```

---

## 4. 实现的七个页面

| 页面 | 能力 | 后端接口 |
|---|---|---|
| **人物卡** | **列表**（只显示名称 / 角色 / 国家 / 来自作品）→ **人物档案**（简历 / 性格特点 / 长处 / 短处 / 生活年代 + 抽取结果）→ **详情**（著作相关内容：原文引用与出处、知识领域与证据）；**添加人物**与**删除人物**在另外的页面 | `GET /api/library/characters`、`/api/characters/{id}/profile`、`/api/characters/{id}/works` |
| **资料库** | **列表**（标题 / 作者 / 类型 / 字数 / 分块）→ **上传资料**（文件或正文）→ **详情**（正文预览 / 检索片段 / 关联人物） | `GET/POST /api/materials`、`/api/materials/{id}` |
| **对话** | 选人物 → 分阶段流式聊天 → 展示内心独白 / 对白 / 行动 / 情绪 | `POST /api/chat/stream` |
| **故事演绎** | 多选人物 → 选章节骨架 → 创建故事 → 逐步推进 → 实时看事实/线索 → 导出剧本 | `POST /api/story`、`/step`、`/script` |
| **事件流** | 订阅领域事件总线，观察对话与故事的内部流转 | `GET /api/events`（SSE） |
| **审核台** | 待审队列 → 看人物卡与证据 → 通过 / 驳回 / 留意见 → 发布或退回 | `GET /api/review/queue`、`/api/review/{id}`、`POST /api/review/{id}/approve` 等 |
| **模型配置** | 只读展示 MiniMax / 智谱 GLM / DeepSeek 等模型的环境变量名、Base URL、默认模型与额度提示；**页面不接收密钥** | 环境变量 / `.env` 配置（前端仅展示说明） |

### 人物卡 Tab：列表 / 档案 / 添加 / 删除

人物卡 Tab 有**四个视图**：

```
① 人物列表（精简）                ② 人物档案                ③ 添加人物（detail）
┌──────────────────────────┐     ┌──────────────────┐     ┌────────────────────┐
│ 名称    角色   国家  作品  │ 点 → │ 简历 / 性格特点    │ +添加│ 基本信息表单          │
│ 张三丰  道士   中国  武林志│     │ 长处 / 短处        │     │ 作品录入（自动切块）  │
│ 福尔摩斯 侦探   英国  血字…  │     │ 生活年代           │     │ RAG 抽取（作品·四类）  │
│                       [详情]│     │ 抽取结果（带证据）   │     │ 从资料库提取（九维）    │
│                          │   │     │                     │     │ 编译并发布            │
└──────────────────────────┘     └──────────────────┘     └────────────────────┘
        │ +添加人物 / 删除人物 →  ④ 删除人物页（逐条删除，级联清理）
```

**列表只显示精简字段**（名称 / 角色 / 国家 / 来自作品 / 状态）——
一眼看清「有哪些人、是谁」，细节留给点开后的档案页。

**添加人物是 detail 页**：先填基本信息（名称 / 角色 / 国家 / 作者 / 别名），
再录入作品正文（自动切块入库），然后跑 RAG 抽取，最后编译并发布为人物卡。

**两条抽取通道**（入口都在「添加人物」页）：

| 通道 | 检索范围 | 抽取维度 | 来源标记 |
|---|---|---|---|
| **RAG 抽取** | 该人物**已关联**的资料 | 性格 / 案例 / 知识 / 经验 | `work` |
| **从资料库提取** | 选中的文档（不选 = 整个资料库） | 性格 / 价值观 / 世界观 / 人生观 / 思考习惯 / 表达习惯 / 经验 / 经历 / **故事梗概** | `library` |

> 人物卡 detail 页**不再提供**这两条检索式抽取，只保留按章总结的深度扫描
> （见下文）。已有的人物想补充要素，走 detail 页的「深度扫描」或
> 「合并到人物卡」。

「从资料库提取」解决的是这个场景：一本《群侠传》里写了几十个人，
张三丰只是其中之一，而且这本书**还没关联到张三丰**名下——
这时只有跨资料检索才找得到他。结果在抽取面板里带「资料库」徽标区分。

### 资料库 Tab：上传书籍

资料库管的是**内容**：书籍、文章、剧本，以及直接粘贴的正文。

```
① 资料列表（精简）              ② 上传资料                  ③ 资料详情
┌──────────────────────────┐   ┌────────────────────┐     ┌────────────────────┐
│ 标题    作者  类型  字数  │   │ 标题 / 作者 / 类型   │ 点→ │ 正文预览            │
│ 雾都疑案 某作者 书籍 3200 │ +上传│ 文件上传（txt/md/epub）│   │ 检索片段（分块列表） │
│ 东方快车 阿加莎 书籍 12800│   │ 或粘贴正文           │     │ 关联人物（增删）     │
│                    [详情]│   │ 关联人物（多选）      │     │ 删除资料            │
└──────────────────────────┘   └────────────────────┘     └────────────────────┘
```

**上传链路**：文件 → 落盘副本 → 解析正文（EPUB 用标准库读 spine）→
入库 → 按段落切块并生成向量 → 关联人物 → 可直接用于 RAG 抽取。

**同一本书只有一份副本**：人物库「添加作品」与资料库「上传资料」
落到同一份资料上（按标题 + 作者去重）。

### 资料库 API

| 接口 | 作用 |
|---|---|
| `GET /api/materials` | 资料列表（可按 `character_id` / `category` 过滤） |
| `POST /api/materials` | 上传资料：`content`（正文）或 `content_base64`（文件） |
| `GET /api/materials/{id}` | 详情：正文预览 + 检索片段 + 关联人物 |
| `DELETE /api/materials/{id}` | 删除资料（级联：分块 / 关联 / 事实 / 落盘副本） |
| `POST /api/materials/{id}/characters` | 关联人物 |
| `DELETE /api/materials/{id}/characters/{cid}` | 解除关联 |

### 选项接口（前端不写死任何列表）

`GET /api/options` 把前端要用的**全部可选项**一次性下发：

| 分组 | 内容 | 来源 |
|---|---|---|
| `fact_categories` | 作品通道的抽取维度 | BU-13 `DEFAULT_CATEGORIES` + 契约标签 |
| `library_categories` | 资料库通道的抽取维度（九个，含「故事梗概」） | 契约 `LIBRARY_CATEGORIES` + `story_synopsis` |
| `library_person_categories` | 人物八维度（不含梗概） | 契约 `LIBRARY_PERSON_CATEGORIES` |
| `material_categories` | 资料类型（书籍 / 文章 / 剧本 / 其他） | 契约 `MATERIAL_CATEGORIES` |
| `evidence_policies` | 线索政策（公平 / 私有） | 契约 `EVIDENCE_POLICIES` |
| `beat_templates` | 章节骨架模板（带显示名与节拍数） | BU-04 `BEAT_TEMPLATES` + `BEAT_TEMPLATE_LABELS` |

每项统一是 `{"key": "...", "label": "..."}`。前端只管渲染和提交 `key`，
**不保留任何写死的列表**——后端加一个维度 / 模板 / 政策，前端自动多一项，
两边不会漂移。

> 这条规则有测试守着：`tests/test_web.py::test_frontend_has_no_hardcoded_option_lists`
> 会直接扫 `app.js` 与 `index.html`，一旦前端又写死了类别、模板或政策名就报错。

### 数据库模块（FS-15）与资料模块（FS-14）

数据访问分两个模块：**数据库模块**是通用设施，**资料模块**是业务实现。

```
core/fs/database/          FS-15 数据库模块（通用设施 + 全部持久化实现）
├── database_base.py       契约：ConnectionBase / RepoBase / TableDefinition / DatabaseBase
├── connection.py          连接管理：生命周期、事务（SAVEPOINT 嵌套）、参数化执行、DDL
├── model.py               模型登记簿：表定义收集、DDL 汇总、行 ↔ 实体映射
├── database.py            组装体：唯一连接 + 模型登记簿 + repo 登记簿 + 跨模块事务
├── embeddings.py          向量与相似度：分词、嵌入、余弦、关键词重合
├── material_model.py      资料表定义 + 映射
├── material_repo.py       资料仓储：全部 SQL（继承 RepoBase）
├── scan_model.py / scan_repo.py
├── card_model.py / card_repo.py
└── chapter_profile_model.py / chapter_profile_repo.py

core/fs/material_store/    FS-14 资料模块（业务实现）
├── material_store_base.py 契约：MaterialRepoBase
├── material_store.py      迁移钩子 + MaterialStore 门面
└── __init__.py            再导出表定义、门面与契约
```

**业务模块只做两件事**：

```python
db.register_models(MATERIAL_TABLES)                                    # ① 登记表
db.register_repo("material", lambda: MaterialRepo(db.connection))      # ② 登记仓储
db.initialize()                                                        # 统一建表 + 跑迁移
```

**关键收益**：`Database` 持有**唯一连接**，所有 repo 复用它——
不同业务模块的写操作落在**同一个事务边界**里（可以一起提交、一起回滚）。

表结构：`characters` / `materials` / `material_characters` /
`material_chunks` / `material_facts`。资料与人物**多对多**——
一份《东方快车谋杀案》里有很多人物，一个人物也出现在多部作品里。

### 人物库 API

| 接口 | 作用 |
|---|---|
| `GET /api/library/characters` | 统一精简列表（已发布的人物卡 + 库里的草稿条目） |
| `POST /api/library/characters` | 添加人物（建条目） |
| `GET /api/library/characters/{id}` | 详情页数据：条目 + 作品 + 抽取事实 + 预览人设卡 |
| `DELETE /api/library/characters/{id}` | 删除人物（级联：作品 / 分块 / 事实 / 已发布卡片） |
| `POST /api/library/characters/{id}/works` | 添加作品（自动切块入库） |
| `DELETE /api/library/works/{id}` | 删除作品及其分块 |
| `POST /api/library/characters/{id}/extract` | RAG 抽取：性格 / 案例 / 知识 / 经验（搜该人物已关联的资料） |
| `POST /api/library/characters/{id}/extract-library` | 从资料库提取（九维）；body 可带 `material_ids` 限定文档 |
| `POST /api/library/characters/{id}/publish` | 编译抽取结果并发布为人物卡 |

### RAG 抽取链路

```
作品正文
   │ ① 切块（按段落聚合，保留重叠）
   ▼
SQLite 分块表（含向量）
   │ ② 按类别查询召回（哈希向量余弦 + 关键词重合，混合打分）
   ▼
相关片段 top-k
   │ ③ 拼进 prompt，要求逐条给出原文引用
   ▼
模型输出（性格 / 案例 / 知识 / 经验）
   │ ④ 证据校验：引用必须在召回片段里逐字出现，否则丢弃
   ▼
抽取事实（SQLite）→ 编译成人设卡
```

第 ④ 步是铁律：**没有逐字原文依据的结论不予采纳**，
校验不通过的条目直接丢弃，而不是降级成"推断"混进结果里。

### 从资料库提取（跨资料检索 + 故事梗概）

```
整个资料库的分块
   │ ① 跨人物检索（不限归属人物；已关联该人物的资料加权）
   ▼
相关片段 top-k
   │ ② prompt 额外交代：「书里可能有多个人物，
   │     只提取确实写到这个人物本人的信息」
   ▼
模型输出（性格 / 价值观 / 世界观 / 人生观 / 思考习惯 / 表达习惯 / 经验 / 经历）
   │ ③ 证据校验（同上，逐字）
   ▼
抽取事实（source_kind='library'）→ 合并编译成人设卡
```

**故事梗概走的是另一条路**——它是关于**文档**的，不是关于人物的：

```
选中的每份资料
   │ ① 均匀取样全部分块（开头 / 中段 / 结尾都要，
   │     只取最相关的几段会看不到结局）
   ▼
模型输出 synopsis + key_points + evidence
   │ ② 证据校验（同上，逐字）
   ▼
回写 Material.summary（带 summary_evidence）→ 编译进 card.story_synopses
```

因为梗概挂在**资料**上，所以**同一本书只抽一次**：
换个人物再选同一本书时直接复用缓存，不会重复调用模型。
反过来，正文一旦被替换（重新上传），缓存的梗概**立即作废**——
否则会拿旧梗概去回答新内容。

九个维度的落点：

| 维度 | 人物卡字段 |
|---|---|
| 性格 trait | `core_traits.traits` |
| 价值观 values | `worldview.values` |
| 世界观 worldview | `worldview.worldview` |
| 人生观 life_philosophy | `worldview.life_philosophy` |
| 思考习惯 thinking_habit | `intellect.thinking_habits` / `intellect.reasoning_style` |
| 表达习惯 speech_habit | `expression_style.habits` / `expression_style.tone` |
| 经验 case | `experience.known_cases` |
| 经历 experience | `experience.timeline` |
| 长处 strength | `intellect.cognitive_strengths` |
| 短处 weakness | `intellect.cognitive_biases` |
| 故事梗概 story_synopsis | `story_synopses` + 资料 `summary`；书级 `book_story_flows` / `book_chapter_summaries` |

`worldview` / `values` / `life_philosophy` 是单字符串字段，
只取前 4 条拼进去（这三段会**直接进运行时 prompt**），
剩下的条目不丢——全在 `worldview.evidence` 里。

### 抽取结果 → 人工编辑 → 确认保存（草稿 vs 已保存）

「添加人物」页的抽取面板里有两块内容，**必须严格区分**：

| 区块 | 内容 | 徽标 | 能否编辑 |
|---|---|---|---|
| **已保存的人物要素** | 人物卡里**已经落库**的内容（性格 / 三观 / 思考习惯 / 表达习惯 / 经验 / 经历） | 绿色「已保存」 | 只读 |
| **提取结果（草稿）** | 刚从资料库里抽出来、**还没写进人物卡**的内容 | 黄色「未保存 · 可编辑」 | **可编辑** |

草稿区里每一条都是一个标题输入框 + 一个详情文本域，
**原文依据只读**——依据不允许改，改了就对不上原文了。

三个按钮：

- **从资料库提取**：抽取（追加到草稿区）；
- **重新提取**：`replace=true`，先把资料库通道的旧抽取结果清掉再抽一遍；
- **确认保存到人物卡**：把当前草稿**逐条**写进人物卡。**不调模型**——
  写进去的就是页面上看到的那些。

保存规则：

- **条目型**（性格 / 思考习惯 / 表达习惯 / 经验 / 经历）：
  按条目名 upsert——同名条目用新内容替换（含新的原文依据），
  不同名的追加到末尾；原有其他条目一条不动。
- **段落型**（三观里的世界观 / 价值观 / 人生观）：
  整段替换——这三项在卡上本来就是一段话。没确认的那一项保留原值。

接口：

| 接口 | 作用 |
|---|---|
| `POST /api/library/characters/{id}/save-extracted` | 把确认过的条目写进人物卡（落库） |
| `POST /api/library/characters/{id}/extract-library` | 带 `replace=true` = 重新提取 |
| `DELETE /api/library/characters/{id}?keep_card=true` | 只清草稿区，**保留已发布的人物卡** |

> `keep_card=true` 是给「清理库内条目但别删我的卡」用的——
> 比如验收脚本跑完后清探针，就不该把内置示例人物（福尔摩斯等）从卡库里抹掉。

> 人物卡现在**真的落库**了（`character_cards` 表）——
> 以前只存在内存里，进程一退就没了。

两条通道的事实**分开存放、分开清空**（`source_kind` 区分），
但编译人物卡时**合并**——「从作品抽取」不会顺手抹掉「从资料库提取」的结果。

### 合并到人物卡（不是覆盖）

人物卡 detail 页上有一块「合并到人物卡」。

抽取出来的内容**不直接覆盖**已有的人物卡——
`build_card()` 是**从零重编译**，它只知道库里抽到了什么，
不知道人物卡上原有的措辞、强度、时间信息，直接覆盖会把这些全冲掉。

所以走的是**两步**：

```
人物卡现状 ──┐
             ├─→ ① 大模型合并（去重 / 保留原条目 / 补全新信息）
抽取事实 ────┘        │
                      ▼
              ② 大模型重新归纳（条目去重合并；摘要 / 三观 / 总纲重写）
                      │
                      ▼
          「修改前 / 修改后」对比 ──→ 用户确认 ──→ 写入并递增版本
```

第二步不是可有可无的润色：只做第一步得到的是「两块内容并在一起」，
摘要会停在旧版本、总纲只是拼接；第二步才把它们重新提炼成一张卡。

归纳时明确区分「原有」与「本次并入」：

- 原有条目是稳定的既有结论，标题和正文尽量原样保留；
- 本次并入的多是逐章的具体行为观察（如「俯身向前」「点头回应」「轻敲桌面」），
  必须**归并成一条概括性结论**（如「以身体语言施压」），
  每个维度最多新增 3~5 条，不复述场景、不带「（复现于 N 章）」这类统计标注；
- 归并后条目标题可能变了，用 `sources` 把原条目的原文依据回填回来。

- **预览不落库**：`POST /api/library/characters/{id}/merge-preview`（可带 `?material_id=` 选择书；返回 `relation_graph` 整本书图谱与 `relation_works`）
  只算不算写。
- **确认才写入**：`POST /api/library/characters/{id}/merge`
  写入并把人物卡版本从 `1.0` 推到 `1.0+1`。
- **对比按用户看得懂的栏目组织**：性格 / 思考习惯 / 表达习惯 / 经历 / 经验 / 三观，
  外加**总纲**（人物总纲 + 行事主线）。总纲不是第七个维度大类，
  但必须参与对比——否则保存时它被改写，用户却看不到。
  每一栏的「修改前」列的是**该栏现有的全部内容**——
  只列改动项等于没列，用户看不到这个人原本是什么样。
- **套模板的案子会归并**：「《X》是他亲手办下的案子」这种只有书名不同的条目
  合成一条，书名收进 detail；「典型案例：由《X》原文片段归纳得出」是元信息，
  书名已被归并条目收下时不再单独占一行。
- **三观收敛成一段**：世界观 / 价值观 / 人生观各只输出一段，
  「由《X》原文片段归纳得出」是出处说明而非结论，会被丢掉；
  「X：X的说明」这类占位只保留标题。
- **三种变化分开标**：新增（绿）、改写（黄）、去掉（红 + 删除线）。
  「被扩写」和「新增一条」是两回事：模型把「斑点带子案」扩写成
  「斑点带子案：推断出一条印度来的蛇」时算**改写**，
  不算成「删一条 + 加一条」。条目被改短同理。

后端契约在 `contracts/library.py` 的 `DimensionDiff` / `CardMergePreview`，
实现是 `CharacterLibraryService.merge_card()`。
没有已发布人物卡的人物不能合并——那是「发布」，不是「合并」。

存储用 **SQLite**（标准库，零新增依赖，打包产物不变大）：
`~/.digital_person/library.db`，可用 `DIGITAL_PERSON_DB` 覆盖。

### 人物卡 detail：提取系统工作流

detail 页现在按一条明确的工作流组织：**顶部五步导览 + 五个 Tab 面板**，
每个面板只放一个阶段的东西，进入不同阶段会高亮当前步：

```
01 当前人物特性  →  02 当前人物关系  →  03 从书籍中提取  →  04 提取的关系图谱  →  05 合并到人物卡和关系图谱
   已落库的人物卡     已落库的关系        按章提取与汇总       按章节回溯            修改内容 + 修改后的关系图
                                        全书梗概 / 故事线                            → 确认写入
                                        总纲 / 特性 / 关系
                                        每章落库 + 断点续作
```

前两个是**当前状态**（人物卡上的事实来源），中间是**解析结果**，
最后一步把解析结果合并回人物卡，并同时展示「修改后的关系图谱」。

- **01** 是既有的人物特性页：总体画像、已保存的人物要素、故事梗概、著作详情。
- **02** 是当前人物关系：只显示**已经写进人物卡**的关系（对方 / 关系 /
  哪本书 / 第几章起 / 状态 / 原文依据 / 变化历史），与「当前人物特性」并列。
- **03** 是深度扫描区：先按章提取与汇总，再列出「逐章保存 / 断点续作」，
  最后引导到「合并到当前人物特性」。
  面板里**同时展示两个维度的解析结果**：人物特性（扫描事实）与
  人物关系（按书分组的逐章关系，带对方 / 类型 / 建立章 / 原文 / 是否已结束）。
- **04** 是提取的人物关系图谱：一本书一条时间轴，拖动滑杆回溯到任意一章，
  看当时谁和谁是什么关系、何时建立、怎么建立、在哪本书里建立。
  底部「下一步：合并到人物卡 →」进入最后一步。
- **05** 是合并到人物卡和关系图谱：
  - 上半部分是**修改后的关系图谱**——画所选书的**整本书关系网络**
    （每本书一份，已持久化到 `book_relations`），可切换书、切换关系标签；
    **高亮**的是确认写入后人物卡上会有的关系，其他人之间的关系留在图谱里；
  - 下半部分是**人物卡的修改内容**：十一栏对比（性格 / 行为习惯 / 思考习惯 /
    表达习惯 / 经历 / 经验 / 长处 / 短处 / 关系 / 三观 / 总纲）；
  - 关系与人物特性走**同一条流程**：先解析、再预览、确认后才**并入**当前关系；
    模型没返回的旧关系不会被覆盖掉。

扫描结束后按钮会复位成「重新扫描」，并在提取面板里出现一条引导：
**只有一个主按钮**「下一步：查看关系图谱 →」，
「直接预览合并结果」作为次要入口放在旁边——
避免两个同名「下一步」把用户带向不同方向；
点合并预览时会按**特性**逐项显示进度（性格 / 行为习惯 / 思考习惯 / 表达习惯 /
经历 / 经验 / 长处 / 短处 / 关系 / 三观 / 总纲），结果返回后逐项标出
「有改动（新增/改写/去掉）」或「无改动」。

五个 Tab 面板各带「下一步」按钮引导用户走完流程
（当前特性 → 当前关系 → 从书籍中提取 → 提取的关系图谱 → 合并到人物卡和关系图谱）；
点顶部导览的任意一步也能直接跳到对应面板。
五步只是**导航与说明**，没有改变任何底层接口；所有原有按钮与 dom id 保持不变。

### 人物关系图谱

**一本书一条时间轴**——不同作品是各自独立的宇宙，跨书不共享章节号。

| 控件 | 作用 |
|---|---|
| 书 `#relWork` | 切换作品；换书时时间轴长度跟着变 |
| 时间轴 `#relChapter` | 拖到第 N 章 → 请求 `?at_chapter=N` 快照 |
| 「只看建立」`#relFormedOnly` | 把每条边**换回建立时的状态**——看关系网怎么长出来的 |
| 关系图 `#relGraph` | 可交互网络图：**包含全书人物之间**的关系（不止主人公）、力导向布局（散开不重叠）、社区背景圈（自动归类「一伙人」）、曲线边 + 箭头、**人物剪影头像**；滚轮缩放、拖空白平移、拖节点、悬停聚焦、点击边看详情 |
| 缩放 `#relZoomIn/Out/Reset` | 放大 / 缩小 / 复位布局 |
| 关系标签 `#relShowLabels` | 把具体关系（夫妻 / 母女 / 教母 / 主仆 / 旧识…）直接写在连线上，默认开；太长的截断显示，完整看悬停/详情 |
| 图例 `#relLegend` | 亲近 / 中性 / 对立 / 已结束 + **箭头说明**：`A → B` 表示 A 对 B 的关系（有方向） |
| 边列表 `#relEdges` | 可点的关系清单：对方 / 类型 / 从第几章起 |
| 边详情 `#relDetail` | 哪本书、第几章建立、怎么建立（basis）、原文引文、变化时间线 |
| 弱关系 `#relWeak` | 复现不足、不画进主图的关系（带门槛原因） |
| 「重算关系」 | `POST .../relations/rebuild`，纯规则、秒级，不重扫 |

图不引入图形库：力导向布局（排斥 + 吸引 + 碰撞半径），节点散开不重叠；
社区自动归类成背景圈。连线上的文字是**具体关系**，可由「关系标签」开关控制；
**箭头有方向**：`A → B` 表示 A 对 B 的关系，双向都抽到时会画两条。
关系数据是**按书**存的：任何人物打开这本书，看到的都是同一张网络，
中心节点换成自己——不需要每个人都亲自扫一遍。
节点头像来自独立的剪影库（`static/silhouettes.js`，见
《[剪影库](./silhouette-library.md)》），按「国家 + 角色」判断古代/西式，
按名字与关系文本推断男女，主人公用经典剪影。
交互全部用原生 SVG + pointer 事件实现（零依赖、Electron 体积不变）：
滚轮以光标为中心缩放、空白处拖拽平移、节点可拖、悬停高亮相邻边、
点击边在右侧打开详情。合并预览里的「修改后的关系图谱」复用同一套渲染，但读的是整本书图谱
（`book_relations`）而不是只剩人物卡关系，并高亮人物卡关系。
所有关系类型 / 变化 / 起因的中文名都由 `/api/options` 下发，前端不写死。

### 资料详情页：每本书的故事摘要与流程

资料详情（`GET /api/materials/{id}`）返回并展示：

- **总体故事流程** `story_flow`：全书梗概 `synopsis` + 按故事顺序排列的关键节点
  `key_points`；
- **分章节故事摘要** `story_chapters`：每章 `chapter_no` / `chapter_title` /
  `summary` / `turning_point`。

这两份数据分别保存在 `book_story_flows` 与 `book_chapter_summaries`，
**按书（`material_id`）归属**，不挂在某个人物下；扫描时自动写入，
旧库第一次打开资料详情时从已有章级档案自动回填并落库。

### 深度扫描（按章总结）

人物卡 detail 页上**只保留这一条**抽取路径——检索式抽取（RAG / 从资料库提取）
只在「添加人物」页提供。深度扫描解决的是检索式抽取最根本的问题：

> 旧链路是「关键词检索 top-6 块 → 让模型直接抽性格/三观」。
> 在 13.4 万字上实测：每类只读全书的 **1.8%**，**28/52 章从未被读到**。

流水线（章节优先，各章互不依赖、可并行）：

```
正文 → ①场景树 → ②出场索引 → ③逐章抽取（每章 1 次，产出全部维度）
      （0 次调用）  （规则）                  （并行，并发上限可配）
     → ③.5 标题归并 → ④跨章聚合 → ④.5 章节总纲 → ⑤覆盖度报告
        （每类 1 次）    （规则）      （1 次）        （规则）
```

**页面上能看到的五件事**：

1. **实时进度**（SSE）：开始 → 每份资料（发现总章数）→
   每章抽完 / 命中缓存 / 失败（带 `index/total`）→
   标题归并 → 跨章聚合 → 人物总纲 → 结束。
   每章完成都会**立即写库**（章级档案 + 观察项 + 当时的聚合事实），
   并防抖刷新章级档案列表——不用等全书跑完才看到结果。
   页面顶部常驻一行「章节进度：12 / 32 章（剩余 20 章 · 38%）」，
   并发抽取时以事件里的 `index` 为准，不会重复计数。
   一次全书扫描要几分钟，没有进度条就是白屏。
2. **覆盖度报告**：场景总数 / 人物出场场景 / 章节覆盖率 / 观察项总数 /
   各类观察产出数 / 未覆盖章节 / **抽取失败的章节** / 薄弱观察 / 总纲状态。
3. **章级档案**：每章的**故事脉络 + 转折点 + 八维度观察项**
   （语言 / 思考 / 行为习惯、三观，以及长处 / 短处），
   每个章卡片带统计徽标「观察 N · 引文 X/N」——章级总结是否合格一眼可判。
   观察项的展示顺序和中文名由后端 `chapter_observation_kinds` 下发，
   后端未登记的维度**兜底追加**（标签退回原始 key），绝不静默丢弃。
   > 早期 bug：`list_profiles` 不装配观察项，端点直接读 `p.observations`
   > 永远是空数组——前端章级档案只剩故事线，观察项全部不可见。
   > 现在按章号从观察项表装配（走 `idx_obs_chapter` 索引）。
4. **全书梗概 / 书级故事**：按**书籍章节顺序**把每章的故事脉络 / 落点写成
   几百字的一段话，落成 `story_synopsis` 事实（source_kind=scan），
   出现在 detail 页的「故事梗概」区；同时把**每本书**的分章摘要
   （`book_chapter_summaries`）和总体故事流程（`book_story_flows`，含 `key_points`）
   写入数据库，并在资料详情页展示；乱序或跳章都不允许。
5. **人物总纲（Stage Ⅳ）**：分章内容汇总后**再总结一次**的产物，
   与聚合后的维度结论同在「抽取内容」区——
   `profile_overview`（人物总纲段落）与 `profile_throughline`
   （行事主线，因果链）两组事实。扫描结果**没有**直接保存按钮，
   统一走「合并到人物卡」：合并后还会把整张卡重新归纳一遍，
   现有总纲与本次总纲融成一段，保存前给出「修改前 / 修改后」对比。
5. **断点继续**：「清空扫描结果」之后可点「断点继续扫描」——
   已有 `cache_key` 的章直接命中缓存跳过，未完成的章接着跑；
   失败的章没有缓存，会在下一次继续时重试。
6. **人物要素的逐章来源**：扫描完成后，「特性来源」区按
   `观察种类 · 标题` 列出它在每一章的原文依据与说明，
   可核对一条人物要素到底由哪几章支撑。
5. **薄弱观察单列**：复现章数没到门槛的观察项不丢，
   单独列出来让人判断——并标出「只在 X 章出现」。
   所有章节都没产出的观察种类也单独列出：那是「没抽到」，不等于「书里没有」。

**深度扫描 REST API**：

| 方法 | 路径 | 说明 |
|---|---|---|
| `POST` | `/api/library/characters/{id}/scan` | 启动扫描（后台任务） |
| `GET` | `/api/library/characters/{id}/scan` | 最近一次扫描状态 + 覆盖度 |
| `GET` | `/api/library/characters/{id}/scan/{job_id}` | 指定任务状态 |
| `GET` | `/api/library/characters/{id}/scan/{job_id}/stream` | **SSE 进度** |
| `GET` | `/api/library/characters/{id}/scan/digests` | **章级档案**（每章的故事脉络 + 观察项） |
| `DELETE` | `/api/library/characters/{id}/scan` | 清空扫描结果 |

> 旧事件链路的 `/events`、`/scenes` 接口仍在（数据保留），
> 但人物卡 detail 页不再展示，也没有入口。

**SSE 事件**：`scan.started` / `scan.material_started` /
`scan.chapters_discovered`（本资料总章数）/
`scan.chapter_ok`（一章抽完）/ `scan.chapter_cached`（命中缓存）/
`scan.chapter_failed`（一章失败，三者都带 `index` / `total`）/
`scan.canonicalized`（标题归并）/ `scan.aggregated`（跨章聚合）/
`scan.book_synopsis`（全书梗概）/ `scan.profile_synthesized`（人物总纲）/ `scan.ping` /
`scan.finished` / `scan.failed`。

> 前端只监听这一组。事件优先链路（IS-13）的 `scan.batch_ok`、
> `scan.digest_*`、`scan.dimension_*` 等事件仍由后端发出，
> 但页面上已没有对应展示。

**增量缓存**：章节档案按「正文哈希 + 人物 + 资料 + 章号 + 提示词版本 + 算法版本」
命中 DB 缓存，重扫同一本书零模型调用；标题归并与章节总纲按
`(人物, 资料, 内容哈希)` 进程内缓存。

> 提示词版本、算法版本都参与缓存键：改了归属/校验规则时，
> 旧档案同样必须失效——否则会读到旧结果。
> 这种 bug 最难查（代码是新的，数据是旧的）。

**CLI**：

```bash
digital-person library scan "波洛"          # 深度扫描
digital-person library scan-clear "波洛"     # 清空扫描结果
```

### 人物卡 Tab：两级流程

人物卡是给人看的，但底层卡片是**给模型看的**（每个特质都带 evidence、
知识领域带边界）。因此在 IS 层加了一层翻译（IS-09 `CharacterProfileService`），
把同一份真相源整形成两个可见阶段：

```
① 人物提取（列表）                  ② 人物档案（详情）        ③ 著作详情
┌──────────────────────┐          ┌──────────────────┐      ┌────────────────┐
│ 夏洛克·福尔摩斯       │  点击 →  │ 简历              │ 详情→ │ 《血字的研究》     │
│ 性格：极度理性、观察入微…│          │ 性格特点（带强度条） │      │  「……」— 出处    │
│ 背景：柯南·道尔笔下…    │          │ 长处 / 短处        │      │ 知识领域 + 证据   │
│ 重大人生事件：3 条     │          │ 生活年代：1878—1880│      │ 硬约束           │
│ 重大成就：5 项         │          │ 思维与世界观        │      │ 不知道的事物      │
│ 来自：《血字的研究》…   │          └──────────────────┘      └────────────────┘
└──────────────────────┘
```

**只换视角，不造新数据**：所有字段都来自同一张 `CharacterCard`，
「生活年代」从时间线里抽确切年份，缺年份就退回阶段描述，不臆造。

### 流式策略

**结构化输出是整体 JSON，无法 token 级流式**。但可以**分阶段推送**，
让用户看到推进过程：

```
event: status    → "人物正在思考…"
event: thought   → 内心独白
event: dialogue  → 对白
event: action    → 行动
event: emotion   → 情绪
event: done      → 完整四元组
```

而**故事演绎是真正逐事件流式**的：直接复用 IS-06 `RealtimeStreamService`
（它已把事件总线订阅转成 asyncio 队列），每一步的发言、线索、事实实时推送。

### 审核台 Tab：让人来卡住发布

蒸馏产物**不应该直接发布**——人物卡是模型的真相源，编错了会一路渗透到演绎与评测。
所以审核台直接接管了编排引擎（FS-02）的**暂停实例**：

```
发起蒸馏（auto_approve=False）
        │
        ▼
   ┌─────────┐   看卡 / 看证据 / 看回测
   │ 待人工审核 │ ──────────────┐
   └─────────┘                 │
        │ 通过                  │ 驳回
        ▼                       ▼
   ┌─────────┐            不发布（但意见留痕）
   │ 回测未达标 │ ←──── 覆盖率 < 60% 时再卡一次
   └─────────┘
        │ 再判一次
        ▼
    发布为人物卡
```

接口：

| 接口 | 作用 |
|---|---|
| `GET /api/review/queue` | 待审队列（作品 / 人物 / 阶段 / 证据覆盖率） |
| `GET /api/review/{instance_id}` | 详情：人物卡全文 + 回测报告 + 历史意见 |
| `POST /api/review/start` | 发起一次待审蒸馏 |
| `POST /api/review/{id}/approve` | 通过（可能停在回测，也可能直接发布） |
| `POST /api/review/{id}/reject` | 驳回：不发布，意见留痕 |
| `POST /api/review/{id}/comment` | 只留意见，不做决策 |

业务逻辑在 **IS-15 `ReviewConsoleService`**（`core/integration/review_console.py`），
web 层只做 HTTP 适配——否则同一份审核逻辑会在 web 与 CLI 里各写一遍。

> **顺带修了一个真 bug**：FS-02 编排引擎在暂停时没把 `__paused_at__` 写进
> checkpoint，导致 `resume` 从**入口节点重跑**（而不是从下一个节点继续），
> 而且流程跑完后 checkpoint 仍标记为 `paused=True`——已完成的审核会一直挂在队列里。
> 现在暂停点会入 checkpoint，跑完也会落一次 `paused=False`。

### 鉴权

- 默认 `X-API-Key` 头，key 为 `dev-key`（可用 `DIGITAL_PERSON_API_KEY` 覆盖）
- `/api/events` 额外支持 `?api_key=`——因为 **EventSource 无法设置自定义 header**

> 当前是开发级鉴权。生产应替换为真正的身份校验（FS-08 已预留扩展点）。

---

## 5. 关键实现记录

### 5.1 变量名冲突（真实 bug）

最初 `create_app(app: Application | None = ...)` 里，形参 `app` 被重新赋值为
FastAPI 实例，导致 `app.cards` 立刻失效。改为 `application` / `api` 两个名字。

**教训**：适配层里「后端实例」和「框架实例」不要用同一个变量名。

### 5.2 fixtures 装载收敛到组合根

原先 CLI 的 5 处命令各自 `for card in ALL_CARDS: app.cards.save(card)`，
Web 端也要重复一遍。改为在 `build_real_application()` 里统一 `seed_cards(app)`
（幂等），CLI / Web / 评测三条入口看到同一批人物。

### 5.3 事件订阅泄漏

`RealtimeStreamService` 原本只有 `subscribe()`，客户端断开后队列会无限累积。
补了 `unsubscribe(queue)`，并在 SSE 的 `finally` 中调用。

### 5.4 `StorySpec` 字段名

初版按直觉写成 `characters` / `scene`，实际契约是 `character_ids` / `opening_scene`。
**契约以代码为准**——所以文档里的接口表都做了程序化核对。

---

## 6. 分发形态：backend 与 frontend 打包在一起

前端资源（`web/static/`）与后端代码在**同一个 Python 包**内，由
`pyproject.toml` 的 `package-data` 随 wheel 一起分发。

### 6.1 形态一：pip 安装（推荐）

```bash
pip install digital-person
digital-person ui          # → http://127.0.0.1:8000
```

`fastapi` / `uvicorn` 已并入**基础依赖**，所以装完直接可用，不需额外装东西。

> 这里踩过一个真实的坑：最初 `fastapi` 放在 `api` / `web` extra 里，
> 而 `static/` 不是 Python 包、setuptools 默认不把它打进 wheel。
> 结果是 **`pip install` 后 `digital-person ui` 直接崩溃**——
> 而源码目录下 `python -m digital_person.cli ui` 完全正常，
> 所以本地开发永远发现不了。现已：
> - `package-data` 声明 `"digital_person.web" = ["static/*"]`
> - `fastapi` / `uvicorn` 提入基础依赖
> - `cmd_ui` 启动前预检资源完整性，缺失时给出**可执行的修复提示**而非 404
> - `tests/test_web.py` 用「构建 wheel → 断言前端资源在里面」把这条约束钉死

### 6.2 形态二：单文件可执行

```bash
./scripts/build_standalone.sh          # 构建
./scripts/build_standalone.sh --serve  # 构建并启动
```

产物 `dist/digital-person-ui`（约 **16 MB**），拷到任何机器上直接运行，
**无需 Python 环境**：

```bash
./digital-person-ui ui
```

**实现要点**：PyInstaller 单文件模式会把资源解包到 `sys._MEIPASS` 临时目录，
此时 `Path(__file__).parent / "static"` 会失效。因此 `_resolve_static_dir()`
做了双模式适配：

```python
if getattr(sys, "frozen", False):
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        for rel in (Path("src")/"digital_person"/"web"/"static",
                    Path("digital_person")/"web"/"static",
                    Path("static")):
            candidate = Path(meipass) / rel
            if candidate.is_dir():
                return candidate
return Path(__file__).parent / "static"
```

### 6.3 形态对比

| 形态 | 体积 | 需要 Python | 适用 |
|---|---|---|---|
| pip wheel | 3.4 MB 依赖 | 是 | 开发、服务器部署、CI |
| 单文件可执行 | 16 MB | 否 | 演示、发给非技术同事、离线环境 |

两者前端资源内嵌方式不同，但**业务代码完全一致**——因为前端只有纯静态文件，
没有构建产物差异。

---

## 7. 已知限制与下一步

| 限制 | 说明 | 计划 |
|---|---|---|
| 对话非 token 级流式 | 结构化输出决定的 | 若要 token 流式，需改用非结构化生成 + 增量解析，会牺牲 schema 保证 |
| 事件流用 query 传 key | EventSource 不能设 header | 改用 cookie 或短时令牌 |
| 无故事实时渲染 | 目前故事页只在 step 完成后刷新 | 订阅 `/api/events` 把发言实时插入故事流 |
| 审核台不能改卡 | 目前只能通过 / 驳回 / 留意见，不能在界面里直接改条目 | 后续加「草稿编辑 + 合并回人物卡」（复用资料库抽取的草稿机制） |
| 移动端未专门优化 | 响应式断点未做 | 加上 `@media` 即可 |

---

## 8. 相关文件

```
src/digital_person/web/
├── __init__.py
├── server.py           # FastAPI 应用：路由 + SSE + 静态挂载
└── static/
    ├── index.html      # 单页结构（6 个 tab）
    ├── app.js          # 原生 JS：SSE 消费、状态管理
    └── style.css       # 深色文学风

scripts/
└── build_standalone.sh # PyInstaller 单文件构建（含前端资源）

tests/test_web.py           # 鉴权、静态资源、SSE 序列、故事链路、事件流、审核台、打包完整性
tests/test_review_console.py # 审核台服务：暂停 / 通过 / 驳回 / 意见留痕
```

```
src/digital_person/web/
├── __init__.py
├── server.py           # FastAPI 应用：路由 + SSE + 静态挂载
└── static/
    ├── index.html      # 单页结构（6 个 tab）
    ├── app.js          # 原生 JS：SSE 消费、状态管理
    └── style.css       # 深色文学风

tests/test_web.py           # 鉴权、静态资源、SSE 序列、故事链路、事件流、审核台、打包完整性
tests/test_review_console.py # 审核台服务：暂停 / 通过 / 驳回 / 意见留痕
```

相关文档：`docs/code-skeleton.md`（代码落地）、`docs/design.md`（总体设计）、
`docs/web-ui.md`（本文件）。
