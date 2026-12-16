# 里程碑计划：重新生成前端与 Electron 客户端

> **历史记录说明**：本文中的测试数（350 / 416 / 605 等）是各里程碑完成时的当时快照；
> 当前全量测试数以 `README.md` 为准（678 项）。部分早期模块之后继续演进，
> 最新结构见 `data-model.md` / `code-skeleton.md`。
>
> 需求：**重新生成前端和 Electron**。
>
> 背景：本次开发给 Web 客户端加了**三步引导流程**（选人物卡 → 选故事背景 → 按章节演绎）、
> 公平线索与单故事 SSE 实时流。前端源码（`src/digital_person/web/static/`）已经改完，
> 但**分发产物**还是 11/30 的旧构建——里面没有引导流程，跑起来是旧界面。
>
> 本文把这件事拆成可独立验收的 milestone。

---

## 0. 为什么「改了前端」不等于「重新生成了前端」

本项目的前端只有**一份**，在 `src/digital_person/web/static/`：

```
src/digital_person/web/static/          ← 唯一真相源
        │
        ├── dist/mac/digital-person-ui            （PyInstaller 单文件，内嵌）
        └── dist-electron/…/数字人物.app/…/backend/  （同上，架构隔离）
```

Electron **不复制**前端，而是加载 backend 提供的 `http://127.0.0.1:<port>/`。
所以「重新生成前端」实际是三件事：

1. 前端源码本身（向导 UI、SSE 实时流）——本次已重写完毕；
2. 把新前端**重新打包**进 backend 可执行文件；
3. 把新 backend 重新装进 Electron app 并产出安装包。

> 漏掉 2、3 是最常见的错误：源码看着是新的，装出来的 app 还是旧的。

---

## 1. Milestone 总览

| # | Milestone | 交付物 | 状态 | 验收方式 |
|---|---|---|---|---|
| **M0** | 前端源码重做 | 三步向导 + 实时流 | ✅ 完成 | jsdom 驱动真实后端跑通全流程 |
| **M1** | 构建环境隔离 | `scripts/lib/build_env.sh` | ✅ 完成 | 干净 venv 构建，产物 17MB |
| **M2** | 单文件 backend 重建 | `dist/mac/digital-person-ui` | ✅ 完成 | 启动后校验 API 与前端 |
| **M3** | Electron 打包 | `数字人物.app` / `.dmg` / `.zip` | ✅ 完成 | `build_app.sh` 成功 + 架构校验 |
| **M4** | 端到端验收 | 截图 + DOM 摘要 + API 校验 | ✅ 完成 | `--capture` 输出 + 人工核对 |
| **M5** | 文档同步 | `electron.md` / `runbook.md` | ✅ 完成 | 文档与脚本行为一致 |
| **M6** | 遗留问题跟进 | 见 §5 | ⬜ 待办 | — |
| **M7** | 资料管理模块 | `core/fs/material_store/` + 资料库 Tab | ✅ 完成 | 三层封装测试 + 打包版实机上传 |
| **M8** | 从资料库提取 | BU-13 扩展 + 人物卡 detail 页 | ✅ 完成 | 真实模型四维抽取 + 打包版实机 |
| **M9** | 合并到人物卡 | BU-13 `merge_card` + detail 页对比区 | ✅ 完成 | 真实模型六栏对比 + 打包版实机 |
| **M10** | 前端不写死数据 | IS-12 `OptionsService` + `GET /api/options` | ✅ 完成 | 打包版 DOM 断言 + 静态扫描守护测试 |
| **M11** | 长篇小说要素抽取重设计 | 见 `docs/long-novel-extraction.md` | ✅ 完成 | 真实模型全维度非零 + 评测集指标下限守护 |
| **M12** | 章节优先链路 | FS-17 / BU-17 / IS-14，见 `docs/chapter-first-extraction-design.md` | ✅ 完成 | 27 项单测 + mock 全链路 + 重扫零调用 |
| **M13** | 全本实测 + 标题归并 | Stage ③.5 `TitleCanonicalizer` + 两个实测 bug 修复 | ✅ 完成 | 全本 32/32 章 + 习惯三类 0→45 条 + 605 项测试 |

---

## 2. 各 Milestone 详情

### M0 · 前端源码重做

**目标**：把「故事演绎」页从单页表单改成三步向导。

| 子任务 | 产出 |
|---|---|
| 引导流程 DOM | `#wizardSteps` / `#wizardStep1..3` / `#scenarioList` / `#chapterList` / `#storyPanels` |
| 案卷选择 | `GET /api/scenarios` 拉取；点卡片自动带上建议阵容、章节骨架、线索政策 |
| 演绎舞台 | 章节清单（回目导航）+ 台词流（按 `beat_index` 分组）+ 人物方法论对照 |
| 实时流 | `GET /api/story/{id}/stream`（SSE）→ 台词/线索/事实边生成边显示 |
| 去重 | 键 `角色\|章节\|台词`，避免流式与接口结果重复渲染 |

**验收**：jsdom 驱动真实后端，断言三步可见、章节栏 9 条、人物对照卡 2 张、
流式渲染的台词数与接口一致。

> ⚠️ 一章要演几十秒（真实模型），没有流式反馈界面会一直空着——
> 这条不是锦上添花，是可用性底线。

---

### M1 · 构建环境隔离

**问题**：第一次直接跑 `build_standalone.sh` **构建失败**：

```
ERROR: Aborting build process due to attempt to collect multiple Qt bindings packages:
attempting to run hook for 'PySide6', while hook for 'PyQt6' has already been run!
```

**根因**：PyInstaller 打包的是**当前解释器的 site-packages**。本机是 anaconda，
装着 PyQt6 + PySide6 + numpy/pandas/scipy/matplotlib。后果有两个：

| 后果 | 说明 |
|---|---|
| 构建中止 | 两种 Qt 绑定共存时 PyInstaller 直接拒绝构建 |
| 产物暴涨 | 无关的科学计算/GUI 栈被打进去，17MB → 27MB |

**方案**：新增 `scripts/lib/build_env.sh`，建一个**只装运行时依赖 + pyinstaller** 的干净 venv：

```
.build/venv/  ← pydantic, httpx, fastapi, uvicorn, pyinstaller
```

- `--paths $ROOT/src` 让打包器直接从源码取 `digital_person`（不装包，永远是最新源码）
- 离线兜底：venv 建不起来就回退当前解释器 + 排除列表（`DP_BUILD_EXCLUDES`）
- 两个构建脚本共用同一份逻辑（`build_standalone.sh` / `build_app.sh`）

**为什么值得单独做一个 milestone**：构建结果不再取决于开发机装了什么。
换一台机器、换个人构建，产物一致——这是可复现构建的前提。

**验收**：

```
干净 venv → 17MB（与文档记载的 ≈16MB 吻合）
```

---

### M2 · 单文件 backend 重建

**命令**：

```bash
./scripts/build_standalone.sh
```

**产出**：`dist/mac/digital-person-ui`（17MB）

**验收**（注意：冻结二进制冷启动要解包，**首次响应需 10~15 秒**，
不能按「起不来」判断失败）：

| 检查 | 结果 |
|---|---|
| `GET /api/health` | `{"status":"ok","characters":2,...}` |
| `GET /` 含 `wizardStep1/2/3` | ✅ |
| `GET /static/app.js` 含 `openStoryStream` | ✅ |
| `GET /api/scenarios` | `orient_express_murder` / `nile_murder` / `free_case` |

---

### M3 · Electron 打包

**命令**：

```bash
./scripts/build_app.sh --mac --arm64
```

**流程**（脚本内 3 步）：

```
0/3  准备隔离构建环境（复用 M1 的 venv）
1/3  安装 Electron 依赖（ensure-electron.js 补齐二进制）
2/3  PyInstaller → dist/backend/arm64/digital-person-ui（前端 --add-data 内嵌）
3/3  electron-builder → dist-electron/
```

**产出**：

| 产物 | 大小 |
|---|---|
| `dist-electron/mac-arm64/数字人物.app` | — |
| `dist-electron/数字人物-0.1.0-arm64.dmg` | 110MB |
| `dist-electron/数字人物-0.1.0-arm64-mac.zip` | 107MB |
| app 内 backend | 17MB |

**架构校验**：脚本末尾自动打印 `Mach-O 64-bit executable arm64`。
这是 M3 的关键防线——Intel Mac 上装错架构会直接 `Bad CPU type` 崩溃。

---

### M4 · 端到端验收

**工具**：`electron/main.js` 的 `--capture` 模式（截图 + 抽取真实 DOM 状态）。

```bash
"dist-electron/mac-arm64/数字人物.app/Contents/MacOS/数字人物" --capture=/tmp/shot.png
```

**实测输出**：

```json
{
  "title": "数字人物 · Digital Person",
  "tabs": ["对话", "故事演绎", "人物卡", "事件流"],
  "badge": "模型 deepseek-chat · 2 张人物卡",
  "keyFieldHidden": true,
  "electronConfigInjected": true,
  "baseUrl": "http://127.0.0.1:50118",
  "wizardSteps": 3,
  "wizardStepIds": ["wizardSteps", "wizardStep1", "wizardStep2", "wizardStep3"],
  "scenarioCards": 0,
  "characterPickers": 2
}
```

同时后端日志确认新前端确实被加载：

```
GET / 200
GET /static/app.js 200
GET /static/style.css 200
GET /api/scenarios 200     ← 只有新向导进入第 2 步才会请求
```

> `scenarioCards: 0` 是正常的：案卷在**进入第 2 步时**才加载，
> 首屏停在第 1 步（选人物卡）。

**顺带改进**：把向导状态（`wizardSteps` / `wizardStepIds` / `scenarioCards` /
`characterPickers`）加进 `--capture` 的 DOM 摘要。
以前这个摘要只能证明「页面加载了」，现在能直接证明「新版向导在渲染」。

---

### M7 · 资料管理模块（上传书籍 + 三层数据访问）

**目标**：加一个资料管理模块，支持上传书籍；数据访问按
**repo / model / connection** 三层封装。

**新增模块**：

| 编号 | 路径 | 职责 |
|---|---|---|
| FS-14 | `core/fs/material_store/` | 资料存储：connection / model / repo 三层 + `MaterialStore` 组装体 |
| BU-14 | `core/bu/material_library/` | 资料管理领域：上传 / 解析 / 切块 / 关联 / 删除 |
| IS-11 | `core/integration/material.py` | 资料管理编排：HTTP 请求 → BU → 返回 |

**三层划分**：

```
connection.py   SQLite 连接、参数化执行、事务（SAVEPOINT 嵌套）、DDL、线程锁
model.py        表名常量、MATERIAL_SCHEMA（DDL）、行 ↔ 实体映射
repo.py         全部 SQL：人物 / 资料 / 关联 / 分块 / 事实 / 检索
material_store.py  组装体：建表 + 迁移 + 暴露 repo
```

**表结构**：`characters` / `materials` / `material_characters` /
`material_chunks` / `material_facts`。资料与人物**多对多**。

**关键设计决策**：

| 决策 | 理由 |
|---|---|
| 不单建 `works` 表 | 「作品」就是「某人相关的资料」；单建一张表会让同一本书有两份副本 |
| `material_characters.character_id` 不加外键 | 内置示例人物住在卡库里、不在 `characters` 表；加了外键就关联不上 |
| 同一本书按标题+作者去重 | 「人物库添加作品」与「资料库上传资料」必须落到同一份资料 |
| EPUB 用标准库解析 | `zipfile` + `html.parser`，不引第三方依赖，打包体积不变 |
| 旧表改名归档而非删除 | 迁移万一出问题还能回退 |

**踩坑**：

1. `execute()` 每次都提交 → 事务里的中途提交让 rollback 失效。
   改成「事务深度 > 0 时不自行提交」，并用 SAVEPOINT 支持嵌套。
2. 删人物时把**多人共用的**资料也删了。
   改成：删关联后检查是否还有别人引用，没有才删。
3. Electron 验收脚本点「删除」按钮会**卡死**——
   Electron 的 `confirm()` 是阻塞式原生弹窗，渲染进程被卡住，
   `executeJavaScript` 的 Promise 永远不 resolve。
   验收脚本改为直接走 API 清理。

**验收**：

```bash
python3 -m pytest -q                       # 350 passed
digital-person materials upload --title 雾都疑案 --file book.txt
```

打包版实机：Electron `--capture` 走完「列表 → 上传 → 详情 → 清理」，
DOM 摘要确认新行出现且清理后归零。

---

### M8 · 从资料库提取（跨资料检索 + 九个维度）

**目标**：人物卡 **detail 页**（列表点「详情」进去）能
① 在资料库里**勾选文档**、② 检索并抽取目标人物的
**性格 / 价值观 / 世界观 / 人生观 / 思考习惯 / 表达习惯 / 经验 / 经历**、
③ 一并抽出**故事梗概**。

**为什么要有这条通道**：原来只有「从作品抽取」——检索范围限定在该人物
**已关联**的资料里。但实际场景是：一本《群侠传》里写了几十个人，
张三丰只是其中之一，而且这本书**还没关联到张三丰**名下。
这时只有跨资料检索才找得到他。

**改动范围**：

| 层 | 改动 |
|---|---|
| 契约 | `FactCategory` 扩到 10 类（新增 `speech_habit` / `thinking_habit` / `values` / `worldview` / `life_philosophy` / `story_synopsis`）；`ExtractedFact.source_kind` 区分 `work` / `library`；`LIBRARY_CATEGORIES` 定义资料库通道的八个维度；`LIBRARY_CATEGORY_LABELS` 给资料库通道自己的一套叫法（`case` 在这里叫「经验」） |
| 人物卡 | `ExpressionStyle.habits`（表达习惯）、`Intellect.thinking_habits`（思考习惯）、`Worldview.evidence`（观念三件套的原文依据）、`CharacterCard.story_synopses`（故事梗概） |
| FS-13/14 | `search_library_chunks()` 跨人物检索（已关联资料加权）；`material_facts` 加 `source_kind` 列 + 迁移 |
| BU-13 | `extract_from_library()`；资料库通道的 prompt 额外交代「书里可能有多个人物」 |
| IS-10 | `extract_from_library()` 编排；详情返回 `facts_by_source` |
| Web | `POST /api/library/characters/{id}/extract-library`；detail 页新增「从资料库提取」区块 |
| CLI | `digital-person library extract-library "人物名"` |

**九个维度的落点**：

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
| 故事梗概 story_synopsis | `story_synopses` + 资料 `summary` |

**关键设计决策**：

| 决策 | 理由 |
|---|---|
| 两条通道的事实用 `source_kind` 分开存放 | 「从作品抽取」（`replace=True`）不该顺手抹掉「从资料库提取」的结果；编译人物卡时再合并 |
| 资料库通道的 prompt 强调「书中可能有多个人物」 | 否则模型会把书里**别人**的描写安到目标人物头上 |
| 已关联该人物的资料在检索结果里加权 | 相关度相同时，已确认关联的书理应排前面 |
| 证据铁律不放宽 | 没有逐字原文依据的条目一律丢弃——跨资料检索更容易张冠李戴，这条更不能松 |

**踩坑**：

1. **schema 清单没展开 `$defs`** —— pydantic 生成的 schema 把嵌套对象放进
   `$defs`，正文只留 `{"$ref": "#/$defs/_ExtractedItem"}`。
   而 `_schema_hint` 只认 `properties`，于是模型看到的清单只有一行
   「- items (array)」，**根本不知道每项有哪些字段**，
   于是经常漏填 `evidence`——漏填的条目全被证据校验丢掉，
   表现为「某个维度偶尔抽不出东西」。
   修法：`_schema_hint` 加 `resolve()` 展开 `$ref`。
   这个 bug 影响**所有**结构化输出，不止抽取链路。
2. `evidence` 原来是可选字段 → 模型漏填不会触发校验失败。
   改成必填后，结构化输出层的「修复重试」会把缺失字段要回来。
3. `model_construct` 对缺失的必填字段不赋值 → 访问会抛 `AttributeError`。
   用 `getattr(item, "evidence", None) or []` 兜住。

**验收**：

```bash
python3 -m pytest -q                       # 350 passed
digital-person library extract-library "张三丰"
```

真实模型八维度一次跑出 52 条，八个维度**全部有产出**：
`{trait: 8, values: 7, worldview: 7, life_philosophy: 5, thinking_habit: 5, speech_habit: 7, case: 7, experience: 6}`。

---

### M9 · 合并到人物卡（对比 + 确认写入）

**目标**：人物卡 detail 页上
① 展示这个人物**现有**的经验 / 经历 / 三观 / 表达习惯 / 思考习惯 / 性格；
② 从资料库抽取的新内容**合并进**现有内容，而不是覆盖；
③ 页面展示「修改前 / 修改后」对比，用户确认后才写入。

**为什么不能直接覆盖**：`build_card()` 是**从零重编译**——
它只知道库里抽到了什么，不知道人物卡上原有的措辞、强度、时间信息。
直接覆盖会把这些全冲掉，而且用户看不到自己改了什么。

**改动范围**：

| 层 | 改动 |
|---|---|
| 契约 | `DimensionDiff`（before / after / added / removed / modified）、`CardMergePreview`（含合并后但未保存的人物卡） |
| BU-13 | `merge_card()`：把现状和抽取事实一起交给大模型去重补全；`_apply_merge()` 把结果写回卡片副本，同时保住原有条目的证据、强度、时间 |
| IS-10 | `merge_preview()` / `merge_apply()`；预览结果缓存，确认写入时**不重复调模型** |
| Web | `POST /api/library/characters/{id}/merge-preview`、`POST .../merge`；detail 页新增「合并到人物卡」区块 |
| CLI | `digital-person library merge-preview "人物名"` / `digital-person library merge "人物名"` |

**六个大类的组织**（页面上就是这六栏）：

| 大类 | 包含的维度 | 人物卡字段 |
|---|---|---|
| 性格 | 性格、性格摘要 | `core_traits.traits` / `.summary` |
| 思考习惯 | 思考习惯、推理方式 | `intellect.thinking_habits` / `.reasoning_style` |
| 表达习惯 | 表达习惯、句式、口头禅、称呼方式、用词、语气 | `expression_style.*` |
| 经历 | 经历 | `experience.timeline` |
| 经验 | 经验 | `experience.known_cases` |
| 三观 | 世界观、价值观、人生观 | `worldview.*` |

**关键设计决策**：

| 决策 | 理由 |
|---|---|
| 对比按**大类**出，不按字段出 | 用户看的就是这六栏；每一栏的「修改前」要列全该栏现有内容，只列改动项等于没列 |
| 整段文字也带「标签：」前缀 | 否则一整段没法判断是新增还是改写——前后对比对不上号 |
| 「被扩写」和「新增一条」分开 | 模型把「斑点带子案」扩写成「斑点带子案：推断出一条蛇」时算**改写**，不是删+增；条目被改短同理 |
| 没发布人物卡就不给合并 | 那是「发布」，不是「合并」；页面直接收起这块，不让用户点了才报错 |
| 确认写入复用预览结果 | 再调一次模型要几十秒，还可能算出不一样的结果 |

**踩坑**：

1. **Electron capture 里的 `\n` 被吃掉了**——写 `main.js` 时用 Python 字符串替换，
   `\n` 变成 `
`，模板字符串求值后变成真的换行，
   注入脚本里就成了「字符串没闭合」的 SyntaxError。
   表现是 `Script failed to execute`，但 `node --check` 查不出来。
2. **等待条件撞上了「进行中」的文案**——等 `mergeHint` 里出现「合并」，
   结果「正在用大模型合并…」里就有这两个字，循环立刻退出，
   于是拿到的是「正在合并…」而不是结果。
   改成等「预览」/「已合并」这类只出现在结果里的词。

**验收**：

```bash
python3 -m pytest -q                       # 350 passed
digital-person library merge "夏洛克·福尔摩斯"
```

真实模型合并后六个大类全部有改动，原有条目一条没丢；
打包版实机：合并预览 → 确认写入，人物卡版本 `1.0 → 1.0+1`。

---

### M10 · 前端不写死数据（选项全部由后端下发）

- **问题**：前端把抽取维度、资料类型、线索政策、章节骨架模板、显示名
  全写死在 `app.js` / `index.html` 里。后端加一项，前端不会跟着动——
  两份真相源必然漂移。
- **解法**：新增 **IS-12 `OptionsService`**（`core/integration/options.py`），
  由 `GET /api/options` 一次性下发所有可选项：
  | 分组 | 来源 |
  |---|---|
  | `fact_categories` | BU-13 `DEFAULT_CATEGORIES` + 契约标签 |
  | `library_categories` | 契约 `LIBRARY_CATEGORIES` + `story_synopsis` |
  | `library_person_categories` | 契约 `LIBRARY_PERSON_CATEGORIES` |
  | `material_categories` | 契约 `MATERIAL_CATEGORIES` |
  | `evidence_policies` | 契约 `EVIDENCE_POLICIES` |
  | `beat_templates` | BU-04 `BEAT_TEMPLATES` + `BEAT_TEMPLATE_LABELS` |
  | `story_synopsis_category` | 契约 `STORY_SYNOPSIS_CATEGORY` |
- **前端改造**：
  - HTML 里的三个 `<select>` 只留空壳，选项由 JS 渲染。
  - `renderCatPicker()` / `renderLibCatPicker()` 改成读 `state.options`；
    共享面板在 `<template>` 里的那份也一起填（否则克隆出来是空的）。
  - 场景卡片的骨架 / 线索政策文案改用后端标签。
  - 故事目标 / 标题不再预填写死文案，改为选背景后自动带入。
- **守护**：`tests/test_web.py::test_frontend_has_no_hardcoded_option_lists`
  直接扫 `app.js` / `index.html`——枚举 key 或显示名一旦写死就报错。
- **验收**：打包版 `--capture` 断言五个下拉/选择器的 option 与
  `/api/options` **完全一致**，且场景卡片文案用的是后端标签。

---

### M11 · 长篇小说人物要素抽取（方法重设计）

- **问题**：现有抽取链路是「关键词检索 top-6 块 → 让模型直接抽性格/三观/…」。
  在《东方快车谋杀案》（13.4 万字 / 52 章）上实测：
  - 每类只读全书的 **1.8%**（人物出场 79.8%，实际只读到约 2%）；
  - **28/52 章从未被读到**（前 20 章几乎全落空）；
  - 查询里的抽象词（「原则」「底线」「口头禅」「优点」）在正文里出现 **0 次**；
  - 召回结果按相似度排序，叙事顺序被打乱 → 「经历」必然失序；
  - 依据只校验「逐字在片段里」，**不校验是不是这个人** →
    实测出现「使用雪貂策略 / 依据：波洛打开搭扣，掀起箱盖」这类张冠李戴。
- **新方法**（详见 `docs/long-novel-extraction.md`）：
  | 阶段 | 内容 | 模型成本 |
  |---|---|---|
  | ① 场景树 | 正文 → 章 → 场景（带叙事序号） | 0（规则） |
  | ② 出场索引 | 别名 + 代词延续 + 对话归属 → 谁在哪个场景 | 0（规则） |
  | ③ 事件账本 | 场景分批 → 结构化事件（引文 + 说话人 + 价值信号） | ⌈场景数/5⌉ 次 |
  | ④ 分维度归纳 | 事件 → 六维（性格要跨场景复现、经历按叙事顺序、经验要有结果、三观只吃有代价的选择） | 6 次 |
  | ⑤ 覆盖度报告 | 读了多少场景/章节、哪条证据薄弱 | 0 |
- **不破坏现状**：旧链路保留为**短文本降级路径**；
  新链路产出走同一套「草稿 → 人工编辑 → 确认保存」机制与合并预览。
- **实施节奏**：M11-a（场景树+出场索引）→ M11-b（事件账本）→
  M11-c（归纳+覆盖度）→ M11-d（缓存+SSE 进度）→ M11-e（评测集+守护）。
- **首要指标**：**归因准确率**（依据确实指向目标人物的比例）> 95%。

**实施结果（M11-a ~ M11-e 全部落地）**

| 子项 | 交付物 | 状态 |
|---|---|---|
| M11-a | `contracts/scan.py`、`scene_segmenter.py`、`presence_index.py` | ✅ |
| M11-b | `event_ledger.py`（四道校验：逐字 / actor 白名单 / 说话人核对 / 转述降级） | ✅ |
| M11-c | `trait_inducer.py`（八维度 + 复现门槛）、`coverage.py`（含 `failed_dimensions`） | ✅ |
| M11-d | FS-16 `scan_store/`、IS-13 `integration/scan.py`、REST + SSE 进度 | ✅ |
| M11-e | `eval/scan_cases.py` + `eval/scan_metrics.py` + `tests/test_scan_evaluation.py` | ✅ |

**真实模型验证结果**（《东方快车谋杀案》，13.4 万字）

| 指标 | 改造前 | 改造后 |
|---|---|---|
| 实际扫描章节 | 24/67（35.8%） | **32/32（100%）** |
| 事件条数 | —（旧链路无事件层） | **775** |
| 说话人归属确定率 | — | **47.9%**（371/775） |
| 归纳维度产出 | 7/8（思考习惯静默失败） | **8/8 全部非零** |
| 全文墙钟 | — | **325 秒**（含 71 个场景批次的模型调用） |

**静默失败修复**：`thinking_habit` 曾整轮为 0，看上去像「这个人没有思考习惯」，
实际是模型调用挂了。现在失败会进 `failed_dimensions`，
SSE 也会推 `scan.dimension_failed`，**「没有」和「挂了」必须能分开**。

**张冠李戴修复**：别名驱动的归属表只能回答「这句是不是他说的」，
回答不了「这句明明是别人说的」。新增 `find_quote_owner()`：
在引文前后找**实际的**说话人，找到不是本人的就直接丢弃。
同时把说话人归属改为**前置优先**（「老王答道：“……”」后面的
「波洛冷冷地说」是下一句的说话人，不是这句的）。

**评测集与指标下限**（M11-e）

评测用例在 `src/digital_person/eval/cases/*.json`，指标下限在
`eval/scan_metrics.py::METRIC_FLOORS`：

| 指标 | 下限 | 含义 |
|---|---|---|
| `chapter_coverage` | 0.80 | 章节覆盖率——漏章节是旧链路最大的问题 |
| `scene_coverage` | 0.70 | 实际扫描的场景 / 人物出场的场景 |
| `event_verbatim` | 0.95 | 引文逐字率——铁律 |
| `attribution_accuracy` | 0.20 | 归属确定率 |
| `dimension_recall` | 0.50 | 标注要求的维度里有产出的比例 |
| `keyword_recall` | 0.50 | 必须出现的关键词命中率 |

低于下限 **测试直接失败**——这是回归护栏，
否则改一次提示词指标悄悄掉了都没人知道。

**缓存键包含算法版本**：`PROMPT_VERSION` 之外新增 `ALGORITHM_VERSION`。
改了归属/校验规则而不只是提示词时，旧批次同样必须失效——
否则会读到旧结果，而这种 bug 最难查（代码是新的，数据是旧的）。

**M11 之后的修正（验收中发现）**

| 问题 | 症状 | 修法 |
|---|---|---|
| 删人物会连带删掉用户上传的书 | 把《东方快车谋杀案》关联到探针人物，删掉探针 → **书没了** | `materials` 加 `origin` 列（`library`/`work`），只删 `origin='work'` 的 |
| 删人物留下孤儿扫描行 | 人物删除绕过了 IS-11 的资料删除入口 | IS-10 在删人物时补清扫描痕迹（含被连带删掉的资料） |
| 「0 条」分不清是「没有」还是「挂了」 | 两种情况在列表上一模一样 | `ScanCoverage` 拆出 `empty_dimensions`，SSE 加 `scan.dimension_empty` |
| 全部结论卡门槛就交白卷 | 世界观产出 0 条，看上去像「这个人没有世界观」 | 归纳层加一次带提示的重试（把门槛写进提示词 + 提高温度） |
| 事件引文形态不统一 | 模型有时返回 `“你也来了。”`，有时返回 `你也来了。` | `_normalize_quote()` 统一；`ALGORITHM_VERSION` 升到 v3 使旧缓存失效 |
| 重传同一本书堆出一堆文件副本 | 磁盘上全是没人认领的副本 | 先解析后落盘；去重命中时不写新文件；正文变长才换副本并删旧的那份 |

修正后的真实书结果：

| 指标 | 旧链路（RAG 检索） | 新链路（深度扫描） |
|---|---|---|
| 章节覆盖率 | 35.8% | **100%**（32/32） |
| 遗漏章节 | 43 章 | **0** |
| 维度产出 | 三观几乎为空 | **8 个维度全部非零** |
| 事件数 | —— | 644（归属确定 345，54%） |
| 归纳薄弱条目 | —— | 3 条（重试前 89 条） |


---

### M5 · 文档同步

- `docs/electron.md` —— 构建流程新增「隔离构建环境」一节
- `docs/runbook.md` —— 构建命令与产物说明更新
- `README.md` —— 测试数同步（416 项）

---

## 3. 踩坑记录

### 3.1 PyInstaller 的 Qt 绑定冲突

见 M1。这是本次唯一的**硬失败**（不是体积问题，是构建直接中止）。

### 3.2 Electron 单实例锁：静默退出

```javascript
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) app.quit();   // ← 没有任何日志，exit code 0
```

开发版 Electron（`electron/package.json` 的 `name: digital-person-ui`）与
打包版 app **共用同一个 userData 目录**，因此共用同一把单实例锁。
后台跑打包版 app 时，再跑开发版会**静默退出**——不报错、不打日志。

**排查方法**：

```bash
ps aux | grep "[数]字人物"          # 看有没有实例占着锁
pkill -9 -f "数字人物"              # 清掉后再跑
```

→ 记为 M6。

### 3.3 冻结二进制冷启动慢

`digital-person-ui ui` 首次启动要解包（onefile），**10~15 秒**才有响应。
用「8 秒没响应」判断构建失败会误报。验收时要给足时间。

### 3.4 验证二进制内容不能靠 `strings`

PyInstaller 的 PYZ 是压缩归档，`strings` 搜不到 `wizardStep1`。
**必须实际跑起来再打接口**。

---

## 4. 复现命令清单

```bash
cd /Users/albertma/workspace/python/digital_person

# 1) 单元测试（构建前必须全绿）
python3 -m pytest -q                       # 350 passed

# 2) 单文件 backend
./scripts/build_standalone.sh              # → dist/mac/digital-person-ui（17MB）

# 3) Electron 打包
./scripts/build_app.sh --mac --arm64       # → dist-electron/*.dmg

# 4) 端到端验收
"dist-electron/mac-arm64/数字人物.app/Contents/MacOS/数字人物" \
    --capture=/tmp/shot.png                # → DOM 摘要 + 截图
```

---

## 5. M6 · 遗留问题

| # | 问题 | 建议 | 优先级 |
|---|---|---|---|
| 1 | ~~开发版与打包版共用单实例锁，后台跑一个会让另一个**静默退出**~~ | ✅ 已修：开发版单独 `userData` 目录 + 拿不到锁时打印日志 | ~~中~~ |
| 2 | 打包版 app 未签名，macOS 首次打开需右键→打开 | 文档已说明；长期需开发者证书 | 低 |
| 3 | `build_app.sh` 只构建当前平台，跨平台需在各平台分别执行（PyInstaller 不支持交叉编译） | 文档已说明 | 低 |
| 4 | 冻结二进制冷启动 10~15 秒，Electron 有 30s 超时余量但用户会觉得「没反应」 | 启动时显示「正在启动后端…」的窗口 | 低 |
| 5 | `dist/` 与 `dist-electron/` 未纳入 `.gitignore` 的历史包袱 | 检查忽略规则 | 低 |

---

## 6. 验收清单（Definition of Done）

- [x] `pytest -q` 全绿（416 项）
- [x] `pytest -q --collect-only` 收集数与 README 记录一致（由 `tests/test_docs.py` 守护）
- [x] `PYTHONHASHSEED=0/1/random` 三种种子下结果一致（确定性哈希嵌入）
- [x] 前端源码含三步向导，且 `GET /` 返回的 HTML 含 `wizardStep1/2/3`
- [x] 前端执行级冒烟测试通过（`node tests/frontend_smoke.mjs`）
- [x] 单文件 backend 重建成功，体积回到 ≈17MB
- [x] Electron app 重建成功，架构校验为 arm64
- [x] app 内 backend 启动后 `/api/scenarios` 返回三个案卷
- [x] `--capture` 的 DOM 摘要显示 `wizardSteps: 3`、`characterPickers: 2`
- [x] 深度扫描链路在打包版跑通：扫描完成、覆盖度可见、草稿可编辑、保存可用
- [x] 验收后真实数据库无残留（探针人物 / 孤儿扫描行 / 重复文件）
- [x] 截图已保存并人工核对
- [x] 文档（`electron.md` / `runbook.md` / `README.md`）与脚本行为一致

---

## M13 · 全本实测 + 标题归并（Stage Ⅲ.5）

> 2026-12-09。起因：把《东方快车谋杀案》全本（35 万字节 / 32 章 / 81 场景）
> 真正跑一遍章节优先链路。跑之前所有测试都是绿的——
> 跑完发现了两个**只有真实数据才会暴露**的 bug 和一个架构缺口。

### 背景

- MiniMax（`api.minimaxi.com/v1`，MiniMax-M4）配额撑不起 32 次重调用
  （每次蒸馏级调用 150~230 秒，且 Token Plan 窗口很快耗尽）；
- 改用智谱 coding 通道（`glm-5.3`，`thinking=disabled`）：
  **209 秒跑完 32 章**，每章约 20 秒、并发 3。

### 发现并修复的问题

| # | 问题 | 根因 | 修复 |
|---|---|---|---|
| 1 | 聚合出 160 条事实，落库只剩 1 条 | `_write_facts` 全部传 `fact_id=""`，主键互相覆盖（`ON CONFLICT DO UPDATE`） | 换成 IS-13 同款稳定 id（sha1 哈希），重跑幂等 |
| 2 | 全部章节成功，覆盖度却列出「缺章 1~32」 | `chapters_missed` 集合运算写反（「全部章 − 报错章」，无报错时全列） | 以库里实际档案为准：`全部章 − 已有档案的章` |
| 3 | 三类习惯（语言/思考/行为）**零条**转正，369 条全落弱区 | 复现门槛按「同名标题跨章」判定，但模型逐章独立措辞——字面漂移，统计数不到 2 章 | 新增 Stage Ⅲ.5 标题归并（见下） |

Mock 为什么从没暴露 1 和 3？
Mock 的章级标题**每章都一样**——稳定得不像真实模型；
事实落库断言只查「非空」——弱到挡不住主键碰撞。
两者都已修正（mock 按章出同义变体 + 断言加严）。

### Stage Ⅲ.5 标题归并（架构补丁）

```
各章观察项（字面各异的同义标题）
        │  TitleCanonicalizer（每 kind 1 次调用）
        ▼
{原始标题: 规范标题}（模型只提议「哪些是同义」）
        │  _apply_aliases（规则：并集合并）
        ▼
COUNT(DISTINCT chapter_no) ≥ 2 ？   ← 门槛仍由代码判定
        │
   正式事实 / 弱区
```

设计边界：模型不判定复现、不自造新词（规范标题必须是输入之一）、
不能重复归类；校验不过整组丢弃；调用失败退回恒等映射；
偷懒全并（>4 条归 1 组）作废。进程内缓存：重扫零模型调用。

### 实测数字（全本，glm-5.3）

| 指标 | 修复前 | 修复后 |
|---|---|---|
| 章节 | 32/32 | 32/32（缓存重跑 0 秒） |
| 观察项 | 529 条 | 529 条 |
| 正式事实·习惯三类 | **0 条** | **speech 13 / thinking 21 / trait 11** |
| 弱区条目 | 369 | 267 |
| 归并调用 | — | 6 次（每 kind 1 次） |
| 全程耗时 | — | 首跑 209s + 归并重跑 117s |

产出样例（真实落库，带原文依据）：

- 说话：「以短问句连环推进」「自言自语式推理」「礼貌的客套措辞」
- 思考：「先实物后推论」「借助书面材料核对口头陈述」「允许结论悬而不决」
- 行为：「沉思时轻敲桌面」「审阅证物时亲手逐项查验」「递烟待人」

### 验收

- [x] `pytest -q` 全绿（605 项，含 28 项新增回归）
- [x] 全本 32/32 章，无失败章、无缺章
- [x] 习惯三类事实非零且标题可溯源到观察项
- [x] 重扫（缓存）零模型调用（章节 + 归并双缓存）
- [x] `docs/chapter-first-extraction-design.md` §8.3 / §11 同步
