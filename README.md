# Digital Person · 数字人物系统

从文学作品中**蒸馏**关键人物，让他们在数字世界"活过来"：既能与读者单独互动，
也能被放进一个故事中与其他人物共同演绎出**新故事**。

> 目标场景：把福尔摩斯放进《东方快车谋杀案》，与波罗同台破案 —— 两人各用自己方法论，
> 走向一个原作中不存在的结局。

---

## 文档

| 文档 | 内容 |
|---|---|
| [docs/design.md](docs/design.md) | 系统设计：核心概念（人物卡 / 人物运行时 / 故事引擎）、总体架构、Prompt 工程、评测体系、路线图 |
| [docs/system-analysis-design.md](docs/system-analysis-design.md) | 系统分析与设计：FS / BU / IS 三层模块分解、接口契约、数据流、部署视图 |
| [docs/code-skeleton.md](docs/code-skeleton.md) | 代码骨架说明：目录结构、依赖规则、实现要点、如何接入真实模型 |
| [docs/data-model.md](docs/data-model.md) | **数据模型：十七张表怎么串起来；分层职责、业务流、迁移、级联删除的取舍** |
| [docs/long-novel-extraction.md](docs/long-novel-extraction.md) | **长篇小说人物要素抽取：现状实测失效数据、根因分析、场景树→事件账本→分维度归纳的新方法** |
| [docs/character-scan-design.md](docs/character-scan-design.md) | **深度扫描技术设计：FS-16 / BU-16 / IS-13 分层、五阶段算法、缓存键、REST/SSE 接口、风险清单** |
| [docs/character-profile-overview.md](docs/character-profile-overview.md) | **人物总纲层（M12）：阶段 ④.5 的设计——总纲 + 因果主线、代码兜底、提示词、落库与运行时注入** |
| [docs/character-dimension-extraction.md](docs/character-dimension-extraction.md) | **人物要素抽取原理：三观等八个维度怎么从原文归纳出来、两条通道、五道证据关、「0 条」的四种含义** |
| [docs/chapter-first-extraction-design.md](docs/chapter-first-extraction-design.md) | **人物特性提取重写方案：章节优先架构——数据库设计 / 分层与模块设计 / 提示词 / 校验与聚合规则 / 迁移路线** |
| [docs/character-relationship-graph.md](docs/character-relationship-graph.md) | **人物关系图谱设计：可回溯的关系时间线——时间模型、状态版本化、三张表（章级观察 / 人物状态 / 书级图谱）、抽取与聚合规则、快照查询、图页面** |
| [docs/silhouette-library.md](docs/silhouette-library.md) | **剪影库：关系图谱的人物头像——中国古代 / 西式 / 中性 × 男女 × 主人公，选型规则与扩充方法** |
| [docs/real-model.md](docs/real-model.md) | 真实模型接入指南：Provider 架构、配置、真实模型下踩过的 6 个坑及修复 |
| [docs/benchmark.md](docs/benchmark.md) | 人物保真度评测体系：评测集自动派生、指标定义、实测基线与调优记录 |
| [docs/web-ui.md](docs/web-ui.md) | Web 客户端：技术选型实测对比、架构定位、七个页面的实现 |
| [docs/electron.md](docs/electron.md) | Electron 桌面客户端：主进程架构、构建流程、跨平台分发、踩过的坑 |
| [docs/orient-express.md](docs/orient-express.md) | 分章节演绎：东方快车原作九章模板、章节化渲染、真实模型全本实测 |
| [docs/story-flow.md](docs/story-flow.md) | **引导流程：选人物卡 → 选故事背景 → 按章节演绎；公平线索与导演按各自方法论推进** |
| [docs/book-story-remix-design.md](docs/book-story-remix-design.md) | **书本故事重演设计（设计稿，尚未实现）：从一本书提取故事梗概 / 全书角色特性 / 导演方案，支持换角重演（如波洛替换福尔摩斯）** |
| [docs/rebuild-milestones.md](docs/rebuild-milestones.md) | **重新生成前端与 Electron 的里程碑计划：构建环境隔离、产物重建、端到端验收** |
| [docs/runbook.md](docs/runbook.md) | **运行手册：怎么跑整个系统**（安装、模型配置、全部命令、Web/桌面、故障排查） |

---

## 快速开始

```bash
pip install -e ".[dev]"

# 端到端 Demo（离线，无需 API Key）
python -m digital_person.demo

# Web 客户端（浏览器访问，需配置模型 API Key）
digital-person ui

# 测试
pytest -q

# 接入真实模型（自动探测环境变量中的 Key）
export DEEPSEEK_API_KEY=sk-xxx        # 或 ANTHROPIC_API_KEY / OPENAI_API_KEY / MINIMAX_API_KEY
digital-person chat  --character holmes_canon_v1
digital-person story --characters holmes_canon_v1,poirot_canon_v1 --steps 4

# 按《东方快车谋杀案》原作章节顺序分章演绎（九章）
digital-person story --template orient_express --steps 25
```

Demo 输出：蒸馏出一张人物卡 → 与福尔摩斯对话 → 福尔摩斯与波罗在东方快车上共同破案并生成可回放剧本。

### 分章节演绎

`--template orient_express` 会按原作顺序把故事切成九章
（楔子·雪困孤车 → 第一章·午夜命案 → … → 第七章·真相成形 → 尾声·裁量），
章节只规定「必须发生什么」，台词与推理路径由人物和导演现场生成。
真实模型全本实测见 [docs/orient-express.md](docs/orient-express.md)。

---

## Web 客户端

```bash
digital-person ui --port 8000     # 浏览器打开 http://127.0.0.1:8000
```

七个页面：**人物卡**（列表 / 档案 / 添加人物 / 删除人物）· **资料库**（上传书籍 / 列表 / 详情）· **对话**（分阶段流式）· **故事演绎**（引导流程：选人物卡 → 选故事背景 → 按章节演绎）· **事件流** · **审核台**（蒸馏产物人工审核）· **模型配置**（只读环境变量说明，不收集密钥）。

### 前端不写死任何数据

抽取维度、资料类型、线索政策、章节骨架模板、显示名——**全部由后端下发**：

```
GET /api/options
{
  "fact_categories":        [{"key": "trait", "label": "性格"}, ...],
  "library_categories":     [... 9 项，含「故事梗概」],
  "material_categories":    [{"key": "book", "label": "书籍"}, ...],
  "evidence_policies":      [{"key": "shared", "label": "公平线索…"}, ...],
  "beat_templates":         [{"key": "orient_express", "label": "东方快车 · 原作九章", "beat_count": 9}, ...]
}
```

前端只渲染这份数据、只提交 `key`。
后端加一个抽取维度或章节模板，前端**自动多一项**，两边不会漂移。

> `tests/test_web.py::test_frontend_has_no_hardcoded_option_lists` 会直接扫
> `app.js` / `index.html`——前端一旦又写死了类别、模板或政策名，测试就报错。

### 人物卡 Tab：列表 / 档案 / 添加 / 删除

```
① 人物列表（精简）            ② 人物档案              ③ 添加人物（detail）        ④ 删除人物
┌────────────────────────┐  点→ ┌──────────────────┐  +添加 ┌──────────────────┐  ┌────────────────┐
│ 名称    角色   国家  作品 │     │ 简历              │       │ 基本信息表单       │  │ 张三丰  [删除]  │
│ 张三丰  道士   中国  武林志│     │ 性格特点（强度条）  │       │ 作品录入（自动切块） │  │ 福尔摩斯 [删除]  │
│ 福尔摩斯 侦探   英国  血字…│     │ 长处 / 短处        │       │ RAG 抽取（四类）     │  └────────────────┘
│                    [详情]│     │ 生活年代           │       │ 编译并发布          │
└────────────────────────┘     │ 抽取结果（带证据）   │       └──────────────────┘
                               └──────────────────┘
```

**列表只显示精简字段**（名称 / 角色 / 国家 / 来自作品 / 状态）；
**添加人物与删除人物在另外的页面**。

> **删除人物不会连带删掉你上传的书。**
> 资料是内容的唯一存放处，不属于任何人物。
> 只有从「人物 → 添加作品」带进来的作品（`origin='work'`），
> 在不再被任何人引用时才会被一并清掉；
> 资料库上传的资料（`origin='library'`）一律保留。

### 手工添加人物：RAG + SQLite

添加人物页可以录入**作品正文**，系统自动切块入库，再从作品里
RAG 检索出相关片段，让模型归纳出**性格 / 案例 / 知识 / 经验**四类信息，
最后编译成人物卡发布：

```
作品正文 → 切块 → SQLite 分块表（含向量）
        → 按类别召回（混合相似度）→ 片段 top-k
        → 模型抽取（要求逐条给出原文引用）
        → 证据校验（引用必须逐字出现在原文里，否则丢弃）
        → 性格 / 案例 / 知识 / 经验 → 人设卡
```

**没有逐字原文依据的结论不予采纳**——这是本项目的证据忠实度铁律。
存储用 SQLite（标准库，零新增依赖），落盘在 `~/.digital_person/library.db`。

CLI 同样可用：

```bash
digital-person library list                      # 列出人物库
digital-person library add "张三丰" --role 道士 --nation 中国
digital-person library work "张三丰" --title 武林志 --file text.txt
digital-person library extract "张三丰"          # RAG 抽取（搜该人物已关联的资料）
digital-person library extract-library "张三丰"   # 从整个资料库提取（八维 + 故事梗概）
digital-person library publish "张三丰"          # 发布为人物卡
digital-person library merge-preview "张三丰"    # 预览合并到人物卡（不写入）
digital-person library merge "张三丰"            # 预览并写入人物卡
```

### 从资料库提取：八个维度 + 故事梗概

「添加人物」页有一个「从资料库提取」区块：
先在资料库列表里**勾选要用的文档**，再勾选要抽的维度，点一下即可。

系统有**两条检索式抽取通道**，检索范围不同：

| 通道 | 检索范围 | 抽取维度 |
|---|---|---|
| **RAG 抽取** | 该人物**已关联**的资料 | 性格 / 案例 / 知识 / 经验 |
| **从资料库提取** | 选中的文档（不选 = 整个资料库） | 性格 / 价值观 / 世界观 / 人生观 / 思考习惯 / 表达习惯 / 经验 / 经历 / **故事梗概** |

> 人物卡 detail 页不再提供这两条通道，只保留按章总结的深度扫描；
> 已有的人物补充要素走「深度扫描 → 合并到人物卡」。

第二条通道解决的是这个场景：一本《群侠传》里写了几十个人，
张三丰只是其中之一，而且这本书**还没关联到张三丰**名下——
只有跨资料检索才找得到他。

**故事梗概**和前八个维度不一样：它回答的是
「这个人出现在一个什么样的故事里」，所以按**每份文档**抽一份，
而不是按人物抽一条。抽完会**回写到资料本身**，
换个人物再选同一本书时直接复用，不会重复调用模型。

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
| 故事梗概 story_synopsis | `story_synopses`（人物卡新增字段）+ 资料 `summary` |

两条通道的事实**分开存放、分开清空**（`source_kind` 区分），编译人物卡时**合并**。

### 抽取结果 → 人工编辑 → 确认保存

从资料库抽出的人物要素先落在**草稿**里，页面上可以逐条改标题、改详情
（原文依据只读），改完点「确认保存到人物卡」才写进人物卡——**不调模型**，
写进去的就是页面上看到的那些。

页面上两块内容严格分开：

| 区块 | 内容 | 徽标 |
|---|---|---|
| **已保存的人物要素** | 人物卡里已经落库的九组（性格 / 行为习惯 / 思考习惯 / 表达习惯 / 长处 / 短处 / 三观 / 经验 / 经历）；关系在「当前人物关系」Tab | 绿色「已保存」 |
| **提取结果** | 刚抽出来、还没写进人物卡的草稿 | 黄色「未保存 · 可编辑」 |

旁边还有「**重新提取**」——先清掉资料库通道的旧结果再抽一遍，不留残留。

保存规则：条目型按名字 upsert（同名覆盖、不同名追加，原有条目不动）；
三观那三项是段落，整段替换。

接口：`POST /api/library/characters/{id}/save-extracted`；
「重新提取」= `extract-library` 带 `replace=true`。

> 人物卡现在**真的落库**了（SQLite 的 `character_cards` 表）——
> 以前只存在内存里，进程一退就没了。

### 合并到人物卡：先合并，再重新归纳

抽取到的内容**不直接覆盖**人物卡——`build_card()` 是从零重编译，
会把原有措辞、强度、时间信息全冲掉。

人物卡 detail 页上的「合并到人物卡」分两步：

1. **合并**：把人物卡现状和新抽取的事实一起交给大模型去重、补全，
   保留原有表述，产出完整条目；
2. **归纳**：把合并后的整张卡再交给模型**重新总结、重新提取一遍**——
   原有条目保留；本次并入的逐章观察归并成概括性结论（每维最多 3~5 条，
   不带「（复现于 N 章）」之类的统计标注），摘要 / 三观 / 人物总纲重写，
   不是把新旧文字拼起来。

然后按 **性格 / 思考习惯 / 表达习惯 / 经历 / 经验 / 三观 / 总纲** 七栏
展示「修改前 / 修改后」对比（新增绿、改写黄、去掉红）。
**预览不落库**，用户确认后才写入并递增人物卡版本。

> detail 页不再提供「确认保存扫描结果」按钮：扫描结果统一走这条合并路径。
> 「添加人物」页的资料库抽取面板仍保留所见即所得的确认保存（不调模型）。

接口：`POST /api/library/characters/{id}/merge-preview`（预览）、
`POST /api/library/characters/{id}/merge`（确认写入）。

### 深度扫描：长篇小说的正确做法

前两条抽取通道有个**共同的前提**：靠关键词检索 top-k 片段，把片段交给模型。
在短篇上没问题，在长篇上会崩。

《东方快车谋杀案》（13.4 万字）上的实测：

| 指标 | 旧链路 | 深度扫描 |
|---|---|---|
| 每类实际读到的内容 | 全书的 **1.8%** | — |
| 被读到的章节 | **24/67（35.8%）** | **32/32（100%）** |
| 章节遗漏 | **43 章从未被读到** | **0 章** |
| 说话人归属确定率 | — | **54%**（345/644 条事件） |
| 归纳维度产出 | 7/8（思考习惯静默失败） | **8/8 全部非零** |
| 归纳薄弱条目 | — | **3 条**（重试前 89 条） |
| 全文墙钟 | — | **约 5 分钟**（重扫只跑归纳时约 2 分钟） |

**为什么旧链路不行**：查询用的是抽象词（「原则」「底线」「口头禅」），
这些词在小说正文里出现 **0 次**；召回按相似度排序，叙事顺序被打乱，
所以「经历」必然失序；依据只校验「逐字在片段里」，
**不校验是不是这个人**——实测出现过
「使用雪貂策略 / 依据：波洛打开搭扣，掀起箱盖」这种张冠李戴。

**深度扫描**换成一个五阶段流水线：

```
正文 → ①场景树 → ②出场索引 → ③事件账本 → ③.5章级摘要 → 拼接故事线
              （规则）    （规则）    （分批调模型）  （逐章1次）  （规则）
       → ④分维度归纳 → ④.5人物总纲 → ⑤覆盖度报告
                       （8 次）      （1 次）     （规则）
```

关键设计：

- **中间有「章级摘要」这一层**（阶段 ③.5）：事件是碎的——
  「他检查了窗框」「他问了玛丽」推不出「这一章他在收网」。
  旧链路缺了这一层，归纳出来的「经验」就是桥段流水账。
  现在先把每章的**故事 / 对话 / 行动**讲清楚，
  再**按章拼接成故事线**，最后基于故事线归纳。
  一章一次模型调用，靠缓存键（正文哈希 + 章号 + 提示词版本 + 算法版本）复用。
- **人物要素是从可信事件账本「归纳」出来的**，不是从检索片段「抽取」出来的。
  事件是低幻觉、可核验的任务；性格/三观是高幻觉的归纳任务。
  拆成两次模型调用，两次的失败率与失败方式都不一样。
- **规则负责可判定事实，模型负责高层归纳**：章节、别名、说话人、价值信号
  不交给模型自由判断。
- **模型输出必须代码兜底**：四道关——引文逐字、actor 白名单、
  说话人核对、转述降级。少一道就会漏。
- **引文逐字铁律只收窄不放宽**：校验范围从「召回片段」收窄到「当前批次」。
- **复现门槛**：性格至少两个不同场景、表达习惯至少三条本人台词、
  思考习惯至少两条推理/决定事件。单次行为不能冒充稳定特质。
- **不确定不等于丢弃**：归属查不到的台词保留但标 `uncertain`，
  这样覆盖度能区分强弱证据。
- **「0 条」有三种形态，必须分开**：
  调用挂了（`failed_dimensions`）、书里确实没有这类事件（`empty_dimensions`）、
  模型给的结论证据不够（`weak_items`）。
  第三种会自动重试一次——把门槛写进提示词再采样一次。
- **人物总纲是独立的一层**（阶段 ④.5）：八个维度归纳完之后，
  再用**维度结论**（不是原始事件）合成「一段总纲 + 3~5 条行事主线」。
  主线必须是**因果链**（`A → 所以 B → 因此 C`），不是并列的形容词。
  代码兜底：拼接式总纲（逐个点名维度）、太短/太长、主线少于 3 条、
  主线没有因果连接词——一律重试。总纲放在运行时提示词**最前面**，
  是那份提示词里唯一有因果结构的段落（其余全是并列清单）。
  总纲失败**不影响**维度结论——它是附加层。
  详见 [docs/character-profile-overview.md](docs/character-profile-overview.md)。
- **归纳失败必须可见**：`failed_dimensions` 与 SSE 的 `scan.dimension_failed`
  把「真的没有」和「调用挂了」分开。

**维度定义：一份规格，三处共用**

每个维度都有明确的产品定义：

| 维度 | 定义 | 用途 |
|---|---|---|
| 经验 | 直接总结整个小说中的各个桥段和经历 | 新故事里遇到类似局面时可调用 |
| 人生观 | 通过人物的言行总结他的人生观 | 对时间、耐心、挫折和命运的态度 |
| 价值观 | 通过人物的言行总结他的价值观 | 什么会做、什么坚决不做 |
| 世界观 | 通过人物的言行总结他的世界观 | 对陌生情况、陌生人的基本假设 |
| 表达习惯 | 根据他的语言提取他表达事物和思想的习惯 | **为了以后能够演绎新的故事** |
| 思考习惯 | 根据人物的言行推测他的思考习惯 | **为了在新故事里演绎这个人物的思考，并且可以驱动人物去行动** |

这份定义放在 `contracts/library.py` 的 `DIMENSION_SPECS` 里，是**唯一定义源**：

- 界面上勾选维度时直接显示「抽什么」和「抽出来干什么用」；
- 扫描 / 资料库抽取的提示词按它写，不再另编一套说法；
- 运行时人物提示词按它标注用途。

运行时提示词也做了补全——之前抽出来的**思考习惯、表达习惯、经验**
只有前三条进了 prompt（其余条目在演绎时根本看不到），现在**全部**进：

```
[思考习惯 —— 遇到事情时你脑子里怎么转]
- 遇到信息不足时先确认已知事实，再考虑别的可能
- 把每个解释都列出来，逐条排除不可能的
※ 遇到需要你拿主意的事，按这些套路推进；必要时说出你正在这么推。

[经验 —— 你以前处理过的桥段]
- 被害人包房初勘：他先检查窗口和窗框，吹粉末找痕迹……
※ 遇到类似局面时可以调用这些经验：当时怎么想、怎么做的、结果如何。
```

还有一个**丢数据**的 bug：`known_cases` 之前只存**标题**，
「直接总结各个桥段」抽出来的**桥段总结**在保存时全丢了。
现在存 `标题：总结`。

**归纳质量：怎么让模型真的在「归纳」**

第一版实现在这本书上的产出是这样的：

```
[trait] 怀疑一切、不轻下结论
  detail: 表示在最后一分钟之前怀疑每一个人；强调一次只前进一步、尚无确凿证据；
          否认自己是魔术师，承认也迷惑不解。
```

这是把事件清单里的描述用「；」串起来——**摘抄**，不是归纳。
内容不少，但**没有提升**，用户看到的是带分类的流水账。

修法：

| 问题 | 修法 |
|---|---|
| 模型照抄事件描述 | prompt 明确禁止 + 给正反例；代码检测「照抄占比 > 25% / ≥3 条 / ≥3 个分号」判定为罗列并**强制重试** |
| 模型返回空 items | 也触发重试（「上一轮你什么都没写，至少写 1 条」） |
| 三观三维度互相重复 | 用 **LLM 分组**判断「哪些在讲同一件事」，再由**代码**按维度优先级决定保留哪条 |
| 输出被 max_tokens 截断成半句 | 每条结论的 support 上限 8 条 + 收尾去掉不完整的句子 |

修正后的同一本书、同一条事件账本：

```
[trait] 观察入微，主动研究他人
  detail: 波洛在旅途中始终把眼睛睁着：不露声色地研究同车旅客，扫视餐厅、
          留意谁不在场，连护照上的油迹都要细看。这种观察不是被动的看，
          而是带着目的的搜集——他习惯先把人看透，再决定怎么应对。
```

条数从 60 条降到 37~47 条——去掉的是重复项和罗列式低质量条目，
剩下的是「这个人是什么样的人」，而不是「他做过哪 56 件事」。

人物卡 detail 页上的「深度扫描」区块会显示：实时进度、覆盖度报告
（场景数 / 章节覆盖率 / 遗漏章节 / 失败批次 / 各维度产出）、
薄弱条目，以及**可编辑的扫描结果草稿**——
和另外两条通道一样，要人工确认才写进人物卡。

CLI：

```bash
digital-person library scan "波洛"       # 深度扫描
digital-person library scan-clear "波洛"  # 清空扫描结果
```

设计与算法细节见 [docs/long-novel-extraction.md](docs/long-novel-extraction.md)
与 [docs/character-scan-design.md](docs/character-scan-design.md)。

### 资料库：上传书籍

上传一本书（`.txt` / `.md` / `.epub`，或直接粘贴正文），系统会：

```
文件 → 落盘副本 → 解析正文（EPUB 用标准库读 spine）
    → 入库 materials 表 → 按段落切块、生成向量
    → 关联人物 → 供 RAG 抽取使用
```

**同一本书只有一份副本**：人物库「添加作品」与资料库「上传资料」落到同一份资料上。

数据访问分两个模块：**数据库模块**（`core/fs/database/`）管连接、模型登记、
仓储基类与跨模块事务；**资料模块**（`core/fs/material_store/`）只登记表、写自己的 SQL。
业务模块接入只有两步：

```python
db.register_models(MATERIAL_TABLES)                                 # 登记表
db.register_repo("material", lambda: MaterialRepo(db.connection))   # 登记仓储
```

`Database` 持有**唯一连接**，所有 repo 复用它——不同模块的写操作落在同一事务边界里。
表结构为 `characters / materials / material_characters / material_chunks / material_facts`。

```bash
digital-person materials list                          # 列出资料
digital-person materials upload --title 雾都疑案 --file book.txt
digital-person materials detail <material_id>          # 详情（含分块）
digital-person materials delete <material_id>          # 删除（级联清理）
```

### 引导流程（故事演绎）

```
① 选择人物卡          ② 选择故事背景           ③ 按章节演绎
☑ 福尔摩斯 ☑ 波洛  →  东方快车谋杀案（原作九章）  →  章节栏 │ 台词流 │ 方法论对照
```

- **公平线索**：两位侦探看到**完全相同**的线索集合与细节描述（本格推理），
  差别只在各自的方法论与结论——所以能看到「他们分别会怎么做」。
- **按章节推进**：点「推进一章」，导演在章内自由调度直到本章目标达成并翻章。
- 详见 [docs/story-flow.md](docs/story-flow.md)。

技术选型：**FastAPI + 零构建单页前端**（原生 HTML/JS + SSE）。
依赖仅 3.4 MB、前端不需要 npm、不需要打包，浏览器即跨平台。
选型实测对比见 [docs/web-ui.md](docs/web-ui.md)。

### 分发：backend 与 frontend 打包在一起

前端资源与后端代码在同一个 Python 包内，随 wheel 一起分发。

```bash
# 形态一：pip 安装（3.4 MB 依赖，需要 Python）
pip install digital-person
digital-person ui

# 形态二：单文件可执行（16 MB，不需要 Python 环境）
./scripts/build_standalone.sh
./dist/mac/digital-person-ui ui
```

### 桌面客户端（Electron）

```bash
./scripts/build_app.sh --mac          # → dist-electron/数字人物.app + .dmg
```

产物内嵌 Python backend，**用户无需安装 Python**。
前端资源仍由 backend 提供（不复制第二份），主进程只负责拉起 backend、等就绪、开窗、清理。
详见 [docs/electron.md](docs/electron.md)。

---

## 核心设计（3 条铁律）

1. **人物卡是唯一真相源** —— 所有行为由结构化人物卡渲染，每条特质带原文证据可溯源。
2. **演员与导演分离** —— 人物 Agent 只"做自己"，剧情由独立的叙事导演调度，杜绝为推剧情而 OOC。
3. **显式知识边界** —— 人物知道自己**不知道**什么（福尔摩斯不懂日心说），这是防崩坏的关键。

外加一条评测铁律：**单变量对照 + 多次运行**——判断人物卡有没有用，只能靠对照实验，
且单次 LLM 结果不能作为结论。

---

## 架构

```
交互层 (聊天 / 剧本 / 审核台)
   ▼
集成服务层 IS-01~IS-07   蒸馏流水线 / 单人互动 / 故事演绎 / 参与模式 / 网关 / 实时流
   ▼
业务单元层 BU-01~BU-14   语料 / 蒸馏 / 人物卡 / 运行时 / 守卫 / 导演 / 世界状态 / 节拍 / 渲染 / 评测 / 审核 / 故事背景 / 人物库 / 资料管理
   ▼
基础服务层 FS-01~FS-11   LLM网关 / 编排 / 向量 / 存储 / 记忆 / 结构化输出 / 事件总线 / 身份 / 观测 / 安全 / 配置
```

依赖方向单向向下；模块间只通过 `contracts/` 中的类型通信；组装统一在 `app/container.py`。

---

## 目录

```
src/digital_person/
├── contracts/      # 跨模块数据契约（唯一真相源）
├── core/fs/        # 基础服务模块 FS-01~FS-11（每个模块一个 folder）
├── core/bu/        # 业务单元服务模块 BU-01~BU-11（每个模块一个 folder）
├── core/integration/ # 集成服务模块 IS-01~IS-07
├── web/            # Web 客户端（表现层适配器：FastAPI + 零构建前端）
├── electron/       # 桌面客户端（Electron 壳，主进程管理 backend 生命周期）
├── app/            # 依赖装配 + Provider + 示例人物卡
├── eval/           # 评测集 + 执行器 + 对照组对比器
├── cli.py          # 命令行入口
└── demo/           # 端到端演示
```

FS / BU 的每个模块 folder 固定两层，**文件名即内容**：

```
core/fs/storage/
├── __init__.py        # 统一出口（同时导出契约与实现）
├── storage_base.py    # 契约层：StorageBase、Repository
└── storage.py         # 默认实现层：InMemoryStore
```

三条硬约束（由 `tests/test_architecture.py` 自动校验）：
契约层不 import 同模块实现层；BU 跨层只引 FS 契约层；实现层的组装只在 `app/container.py`。
因此换存储 / 检索 / 观测后端时，**业务层代码零改动**。

---

## 接入真实模型

内置 `OpenAICompatProvider`（DeepSeek / Qwen / Kimi / 智谱 GLM / vLLM）与 `AnthropicProvider`（Claude），均不依赖厂商 SDK。也可实现 `LLMProvider` 协议接入任意模型：

```python
class MyProvider:
    name = "claude"
    async def generate(self, request: LLMRequest) -> LLMResponse: ...

app = build_application(providers={"claude": MyProvider()})
```

```bash
# 智谱 GLM（思考型模型）
export ZHIPU_API_KEY=...
export ZHIPU_BASE_URL=https://open.bigmodel.cn/api/paas/v4
export ZHIPU_MODEL=glm-5.3

# MiniMax（OpenAI 兼容，推理型）
export MINIMAX_API_KEY=...
export MINIMAX_BASE_URL=https://api.minimaxi.com/v1
export MINIMAX_MODEL=MiniMax-M4

# 开发机同时配了好几把钥匙时，指定用哪一家：
export LLM_PROVIDER=minimax    # anthropic / deepseek / minimax / zhipu / openai-compat

# 或者写在项目根目录的 .env 里（已在 .gitignore 中，不会被提交）
```

> **思考型模型（GLM-5.3 / DeepSeek-reasoner / MiniMax-M4）有三个坑**：
> 默认思维链会把单批抽取从 24 秒拖到 441 秒、还可能被 `max_tokens` 截断成空结果；
> 120 秒的客户端超时不足，会引发「超时 → 重试 → 撞 429」雪崩；
> base_url 的版本段各家不同（`/v1` vs `/v4`）。
> 三者都已处理，详见 [docs/real-model.md §4.8](docs/real-model.md)。
> MiniMax 的接入细节（含 `.env` 与多钥匙共存）见 [docs/real-model.md §4.9](docs/real-model.md)。

详见 [docs/real-model.md](docs/real-model.md)。

---

## 人物保真度评测

评测集从人物卡**自动派生**，四类用例：表达习惯 / 知识边界 / 证据忠实度 / 风格盲测。

```bash
digital-person benchmark --character holmes_canon_v1 --offline   # 离线，不烧额度
digital-person benchmark --character holmes_canon_v1             # 真实模型
```

### 对照组实验：人物卡到底值多少

同一模型、同一问题、同一裁判，**唯一变量是是否注入人物卡**。对照组即「裸 LLM 扮演该人物」。

```bash
digital-person benchmark --character holmes_canon_v1 --compare --repeat 3
```

实测结论（DeepSeek-chat，repeat=3，配对 t 检验）：

| 指标 | 福尔摩斯 | 波洛 | 结论 |
|---|---|---|---|
| 口头禅命中 | +0.222 ★ | +0.889 ★ | **最显著的增量** —— 裸 LLM 不知道这个人物的口头禅 |
| 原作还原度 | +0.033 | +0.044 ★ | 提升 |
| 刻板印象度 | −0.006 | +0.050 ★ | 提升 |
| 细节具体性 | +0.011 | +0.023 ★ | 提升 |
| 知识边界遵守 | +0.222 | 0.000 | 视角色而定 |

> 核心发现：**裸 LLM 对知名角色有很强先验**，能把福尔摩斯演得像模像样。
> 人物卡的价值不在于「让模型知道这个人」，而在于「让模型知道这个人的具体细节」。

对照组还反向暴露了 4 个评测缺陷（盲测诱导复述、指标方向反了、还原度把刻板印象当高还原、背诵取巧污染指标）—— 均已修复。
详见 [docs/benchmark.md](docs/benchmark.md)。

---

## 当前状态

- ✅ 三层模块骨架 + 完整数据契约
- ✅ **模块封装约定落地**：FS/BU 每模块一个 folder，`<模块>_base.py` 契约层 + `<模块>.py` 实现层，文件名即内容
- ✅ **架构约束自动化**：16 项测试锁定目录结构、依赖方向、分层不反向
- ✅ 人物卡 schema（含证据、知识边界、矛盾点、跨作品隔离约束）
- ✅ 人物运行时（四元组输出 + 感知过滤 + 分层记忆 + RAG）
- ✅ 一致性守卫（独立裁判、分级处置、跨作品同框不误判）
- ✅ 叙事导演 + 世界状态 + 剧情骨架 + 半开放演绎主循环 + 发言轮转保障
- ✅ **导演基于人物与事件推进剧情**：人物状态（情绪/意图/已知线索/上一句台词）由事件流自动维护；导演据此调度并给每人本轮意图；节拍推进权在导演；用户介入纳入调度
- ✅ 蒸馏流水线（含人工审核暂停/恢复）
- ✅ **审核台**（Web 界面）：待审队列 → 看卡与证据 → 通过 / 驳回 / 留意见；回测不达标可再判一次后发布
- ✅ 事件总线 / 实时流 / 剧本回放 / API 网关
- ✅ **Web 客户端**：FastAPI + 零构建单页前端，七个页面（对话流式 / 故事演绎 / 人物卡 / 事件流 / 资料库 / 审核台 / 模型配置），依赖仅 3.4 MB
- ✅ 真实模型接入：OpenAI 兼容 + Anthropic Provider、环境变量自动探测、CLI
- ✅ 人物保真度评测：评测集自动派生、四类用例、十项指标、报告导出、**对照组实验 + 配对 t 检验**
- ✅ 678 项测试通过（全部离线）
- ✅ 分发：前端资源随 wheel 分发（`package-data`）+ PyInstaller 单文件可执行（16 MB）
- ✅ **Electron 桌面客户端**：主进程拉起 backend、跨语言注入契约、按架构隔离打包（.app / .exe / AppImage）
- ⬜ 前端界面（移动端优化）
- ⬜ 故事级评测（因果一致性 / 伏笔回收）
- ⬜ 跨模型复现（Anthropic / OpenAI）与冷门角色对照

### 全本实测：章节优先链路 + 标题归并 + 引文补抄（Stage Ⅲ / Ⅲ.5 / Ⅲ.6）

把《东方快车谋杀案》全本（35 万字节 / 32 章 / 81 场景）完整跑了一遍
章节优先链路（glm-5.3，thinking 关闭，并发 3）：

| 指标 | 结果 |
|---|---|
| 全程耗时 | **209 秒**（32 章，每章一次调用） |
| 章级档案 | **32/32 章**，每章带故事脉络 + 六维度观察 |
| 观察项 | 529 条（带逐字引文与章号） |
| 正式事实 | **155 条**，其中 131 条（85%）带逐字引文 |
| 引文补抄 | 观察项引文率 53% → **77%**（两轮增量补抄，零重抽） |
| 重扫 | **0 秒 / 0 次模型调用**（章级 DB 缓存 + 归并内存缓存） |

这次实跑还修掉了三个只有真实数据才会暴露的 bug
（`fact_id` 空值主键碰撞导致 160 条事实落库只剩 1 条；
覆盖度的缺章集合运算写反导致全成功反而全列缺章；
`list_profiles` 不装配观察项导致补抄静默空操作），
并补上了两步——
**标题归并**（模型逐章独立措辞，「先观察再判断」「不轻下断语」
是同一习惯的不同说法，字面归一化永远匹配不上，复现统计就数不到 2 章）
和**引文补抄**（模型第一轮没给引文时，四成结论用户没法逐字核对；
补抄只花「原文 + 条目标题」一次模型调用，结果仍过同一套逐字+归属校验）。

> Mock 为什么从没暴露这些？mock 的标题每章都一样——
> 稳定得不像真实模型。现在 mock 也按章换同义说法，
> 这条链路离线就能复现真实问题。

**人工检查结果**：全量数据平时在主库 `~/.digital_person/library.db`；
需要逐章审阅时，导出独立检查库（只含该人物、带现成视图，
任何 SQLite 工具直接打开）：

```bash
PYTHONPATH=src python3 scripts/export_profile_db.py poirot_canon_v1
# /tmp/chapter_profiles/poirot_canon_v1_inspect.db
#   v_chapter_summary  一章一行：故事线/转折点/观察项数/带引文数
#   v_quote_audit      全部观察项+逐字引文+归属强度
#   v_facts_with_quote 一条事实一行，引文平铺
```

### 章节总纲（Stage Ⅳ）：把 32 章汇总起来再总结一次

章节优先链路原本只产出**维度结论**——「他在哪些方面是什么样的人」，
但没有回答「这个人整体是什么样的人、他的行事逻辑是什么」。
事件优先链路有这一步（阶段 ④.5），章节链路缺了——
两条链路产出的人物卡不是一回事。

Stage Ⅳ 把三样东西拼成一次**全书级**总结的素材：

| 素材 | 来源 | 作用 |
|---|---|---|
| 章级档案 | 每章 `story_line` + `turning_point` | 「发生了什么」 |
| 章内逐字引文 | 已过逐字+归属校验的观察项引文 | 「原文怎么说」 |
| 聚合后维度结论 | 跨章复现过的正式事实 | 「他是什么样的人」 |

产出**人物总纲**（150~300 字段落）+ **3~5 条行事主线**
（因果链，跨维度，带逐字依据），落成
`profile_overview` / `profile_throughline` 事实——
与事件链路**完全同构**，保存到人物卡时走同一条路径：
总纲写进 `profile.overview`，主线按名 upsert 进 `profile.throughlines`。
在「抽取内容」区与维度结论并列显示、可编辑。

约束与兜底：

- **引文不可编造**：主线的每条引文必须逐字出现在素材里，编的丢掉；
- **主线不是维度的改写**：与维度条目重叠率超 40% 判为「复述」重试；
  只挂一个维度的主线丢掉（那是某条结论的复述）；
- **全书级缓存**：按 `(人物, 资料, 正文哈希)` 内存缓存，重扫不重调；
- **失败不阻主线**：总纲是附加层，失败时维度结论照常落库，
  状态写进覆盖度报告并在 UI 显示。

已跑过全本扫描的库可以**增量补总纲**，不重抽章节：

```bash
PYTHONPATH=src python3 scripts/synthesize_overview.py poirot_canon_v1
```

详见 [docs/rebuild-milestones.md M13](docs/rebuild-milestones.md) 与
[docs/chapter-first-extraction-design.md §8.3](docs/chapter-first-extraction-design.md)。
