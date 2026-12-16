# 运行手册：怎么跑整个系统

> 一份照着敲就能跑的命令清单。所有命令均在项目根目录或任意目录可用（包已装成 editable）。

## 0. 环境准备

```bash
cd /Users/albertma/workspace/python/digital_person

# 安装（editable，Python ≥ 3.11）
pip install -e ".[dev]"

# 确认
digital-person --help
pytest -q                             # 678 项测试，应全绿
pytest tests/test_relation_api.py -q  # 只跑人物关系图谱的 API 自动化用例
```

### 接真实模型（可选）

生产入口（CLI / Web / Demo）**必须配置真实模型 Key**，
未配置会直接报错，不再静默回退 Mock、也不再用示例人物卡覆盖数据库。
离线 Mock 只保留在 `tests/` 和显式的 `benchmark --offline` 中。
Electron 打包版的当前目录不是项目根，读不到项目里的 `.env`；
把 `.env` 放到 `~/.digital_person/.env` 后再启动（源码运行仍读项目根目录的 `.env`）。

```bash
# DeepSeek（OpenAI 兼容）
export DEEPSEEK_API_KEY=sk-xxx
export DEEPSEEK_BASE_URL=https://api.deepseek.com
export DEEPSEEK_MODEL=deepseek-chat

# 或 Anthropic
export ANTHROPIC_API_KEY=sk-xxx

# 或任何 OpenAI 兼容服务
export LLM_BASE_URL=https://...
export LLM_API_KEY=sk-xxx
export LLM_MODEL=gpt-4o-mini

# 智谱 GLM（思考型模型，注意见下）
export LLM_BASE_URL=https://open.bigmodel.cn/api/paas/v4
export LLM_API_KEY=...
export LLM_MODEL=glm-5.3
```

也可临时覆盖：`digital-person --model deepseek-chat --base-url ... --api-key ... <子命令>`。

### 思考型模型（GLM-5.3 / DeepSeek-reasoner）的三个坑

实测踩出来的，配置错了会**静默产出 0 条**：

| 坑 | 现象 | 处理 |
|---|---|---|
| **默认开着思维链** | 单批 8000 字抽取跑 **441 秒**、生成 4.9 万 completion token；`max_tokens` 被推理链吃光，结果 `finish_reason=length`、**输出为空** | 默认关闭思维链（`thinking=disabled`）。同一批次 **24 秒**、3000 token、结果完整 |
| **超时太短 → 重试雪崩** | 120 秒客户端超时 → 请求还在服务端跑 → 重试立刻撞 429 → 越滚越死 | 超时提高到 300 秒；429 单独退避（尊重 `Retry-After`） |
| **限流额度很低** | coding 套餐并发小，扫描这种几十次串行调用也容易撞 | 串行调用 + 429 退避 5/10/20/30 秒 |

版本段也不一样：OpenAI 是 `/v1`，智谱是 `/paas/v4`。
`OpenAICompatProvider._endpoint()` 会自动识别（base_url 以 `/vN` 结尾就直接接路径）。

```bash
# 验证连通性
digital-person --model glm-5.3 \
  --base-url https://open.bigmodel.cn/api/paas/v4 \
  --api-key "$LLM_API_KEY" library scan 波洛
```

---

## 1. 一条命令跑通全链路（推荐先跑这个）

```bash
digital-person-demo
```

等价于 `python3 -m digital_person.demo`。输出依次是：

1. 预置 2 张示例人物卡（福尔摩斯 / 波洛）
2. **IS-01 人物蒸馏**：从原文片段抽特质、附证据
3. **IS-02 单人互动**：与福尔摩斯对话
4. **IS-03 故事演绎**：双侦探在东方快车破案，生成剧本
5. 末尾打印 OOC 标记数与 LLM 调用次数（Mock 成本 $0）

---

## 2. 分模块跑

### 2.1 浏览预置人物卡

```bash
digital-person cards
```

打印每张卡的性格 / 思维 / 知识 / 边界 / 口头禅 / 微动作与证据覆盖率。

### 2.2 与单个人物对话

```bash
digital-person chat --character holmes_canon_v1
digital-person chat --character poirot_canon_v1
```

交互式多轮对话，每轮显示：内心独白 → 台词 → 动作 → 情绪。
加 `--no-thought` 可隐藏内心独白。

### 2.3 多人物故事演绎

```bash
# 通用五拍骨架
digital-person story --characters holmes_canon_v1,poirot_canon_v1 --steps 4

# 东方快车原作九章（楔子→命案→…→尾声），分章节输出剧本
digital-person story --template orient_express --steps 25
```

真实模型下每轮约 1–2 分钟，`--steps` 给足；到最后一拍会打印「全剧终」并停止。

### 2.4 从原文蒸馏新人物卡

```bash
digital-person distill \
  --work "《XX》" \
  --character "角色名" \
  --author "作者" \
  --text "$(cat 原文片段.txt)" \
  --output cards/角色名.json
```

- `--manual-review`：在审核节点暂停，等人工确认后再继续。
- 蒸馏会产出带原文证据的结构化人物卡，`--output` 导出 JSON。

### 2.5 人物卡完备度评测

```bash
digital-person eval --character holmes_canon_v1
```

静态检查：证据覆盖率、OOC 率、薄弱维度、改进建议。

### 2.6 人物保真度评测（对照组实验）

```bash
# 离线跑通链路（指标数值无意义，只验链路）
digital-person benchmark --character holmes_canon_v1 --offline

# 真实模型，只跑人物卡组
digital-person benchmark --character holmes_canon_v1

# 对照实验：唯一变量是「是否注入人物卡」，多次运行取均值
digital-person benchmark --character holmes_canon_v1 --compare --repeat 3
digital-person benchmark --character poirot_canon_v1  --compare --repeat 3

# 导出报告
digital-person benchmark --character holmes_canon_v1 --compare --repeat 3 --output /tmp/report.md
```

---

## 3. Web 客户端（浏览器）

```bash
digital-person ui --port 8000
# 打开 http://127.0.0.1:8000
```

七个标签页：

| 标签页 | 内容 |
|---|---|
| 人物卡 | 列表 / 档案 / 添加 / 删除；详情页可做**深度扫描**、关系图谱与**合并到人物卡** |
| 资料库 | 上传书籍 / 文章 / 剧本 / 粘贴正文；详情页展示每本书的故事摘要、总体故事流程与关联人物 |
| 对话 | 选人物 → 分阶段 SSE 流式渲染（内心独白/台词/动作/情绪） |
| 故事演绎 | 选人物 → 选故事背景 → 创建 → 按章节推进 → 看事实/线索/剧本 |
| 事件流 | 订阅领域事件总线，观察对话与故事的内部流转 |
| 审核台 | 待审队列 → 看人物卡与证据 → 通过 / 驳回 / 留意见 → 发布或退回 |
| 模型配置 | 只读展示环境变量名 / Base URL / 默认模型 / 额度提示；页面不接收密钥 |

常用参数：

```bash
digital-person ui --host 0.0.0.0 --port 8000   # 局域网访问
digital-person ui --web-api-key my-key          # 自定义客户端 Key
export DIGITAL_PERSON_API_KEY=my-key             # 或用环境变量
```

未设 Key 时默认 `dev-key`（前端在 Electron 下会自动隐藏 Key 输入框）。

### Web API 一览

```
GET  /                                  前端页面
GET  /api/health                        健康检查
GET  /api/options                       前端选项（类别/标签/模板枚举）
GET  /api/characters                    人物列表
GET  /api/characters/{character_id}     人物卡详情
POST /api/chat                          单轮对话
POST /api/chat/stream                   流式对话（SSE）
POST /api/story                         创建故事（接受 beat_template）
POST /api/story/{story_id}/step         推进一轮
POST /api/story/{story_id}/next-chapter 推进一章
GET  /api/story/{story_id}/script       章节化剧本
GET  /api/story/{story_id}/stream       单故事事件流（SSE，支持 ?api_key=）
GET  /api/events                        事件流（SSE，支持 ?api_key=）

# 人物库 / 资料库
GET  /api/library/characters            人物列表（精简视图）
POST /api/library/characters            添加人物
GET  /api/library/characters/{id}       人物详情（含各通道抽取结果）
DELETE /api/library/characters/{id}     删除人物（?keep_card=true 只清草稿区）
POST /api/library/characters/{id}/extract         从已关联资料抽取
POST /api/library/characters/{id}/extract-library  从资料库提取（?replace=true 先清旧）
POST /api/library/characters/{id}/publish         发布为人物卡
POST /api/library/characters/{id}/save-extracted  确认保存抽取结果（不调模型）
POST /api/library/characters/{id}/merge-preview   合并预览
POST /api/library/characters/{id}/merge           确认合并写入

# 人物关系图谱
GET  /api/library/characters/{id}/relations         关系图快照（?material_id=&at_chapter=）
GET  /api/library/characters/{id}/relations/history 一条关系的完整历史
POST /api/library/characters/{id}/relations/rebuild 重算关系状态与书级图谱（不调模型）

# 故事背景
GET  /api/scenarios                                 内置案卷列表（含章节预览）
GET  /api/scenarios/{scenario_id}                   单个案卷详情
GET  /api/story/{story_id}/chapters                 章节清单 + 人物对照面板

# 深度扫描（M11）
POST   /api/library/characters/{id}/scan                启动扫描（后台任务）
GET    /api/library/characters/{id}/scan                最近一次扫描状态 + 覆盖度
GET    /api/library/characters/{id}/scan/{job_id}       指定任务状态
GET    /api/library/characters/{id}/scan/{job_id}/stream 进度 SSE（?api_key=）
GET    /api/library/characters/{id}/events              事件账本
GET    /api/library/characters/{id}/scenes              场景树 + 出场索引
DELETE /api/library/characters/{id}/scan                清空扫描结果
```

> **SSE 端点必须支持 `?api_key=`**——
> 浏览器的 `EventSource` 不能设请求头，key 只能走 query。
> 只认 `X-API-Key` 的话，EventSource 会收到 401，
> 界面表现为「进度条卡在『正在启动…』」，完全看不出发生了什么。

### 深度扫描（CLI）

```bash
# 扫描前：人物要有名字出现在正文里，且资料已关联到该人物
digital-person library add "波洛" --character-id poirot
digital-person materials upload --title 东方快车谋杀案 --file book.txt
digital-person library scan "poirot"        # 深度扫描（全文约 5 分钟）
digital-person library scan-clear "poirot"   # 清空扫描结果
```

扫描结果落在**草稿区**（`source_kind='scan'`），
要进人物卡还需在页面上人工确认，或调 `save-extracted`。

### 扫描为什么慢、怎么调

一次 32 章扫描的模型调用大致是：

| 环节 | 次数 | 说明 |
|---|---|---|
| 章级抽取 | 32 | 主体，每章一次，产出全部维度 |
| 引文补抄 | ≤32 | 某些章有观察项没抽到逐字引文时才补 |
| 标题归并 | ≤9 | 每类一次，**已并发**（以前是串行） |
| 全文梗概 / 人物故事线 / 人物总纲 | 3 | 每本书各一次 |

模型调用是**网络 I/O**，所以系统用的是 `asyncio` 并发，不是线程——
真开多线程不会更快（GIL + 等待网络），真正的天花板是模型配额。
默认同时跑 **3 章**；每章内部的「补齐缺失维度」最多补 **2 类**，
不再像以前那样每空一类就补一次（一章最多 9 次额外调用）。

可用环境变量调：

| 变量 | 默认 | 作用 |
|---|---|---|
| `DIGITAL_PERSON_SCAN_CONCURRENCY` | `3` | 同时在跑的章节数。配额允许时调到 6~8 会明显快；撞 429 就降回来 |
| `DIGITAL_PERSON_SCAN_KIND_RETRY` | `2` | 每章最多补写几类；设 `0` 完全不补（最快，漏项更多） |

例：

```bash
DIGITAL_PERSON_SCAN_CONCURRENCY=6 digital-person library scan "poirot"
```

多本书目前按顺序扫；单本 30 章在 6 并发下通常是几分钟到十几分钟，
取决于模型单次延迟（常见 20~60 秒/次）。


---

## 4. 桌面客户端（Electron）

### 开发模式

```bash
cd electron
npm install
npm start                    # 自动拉起 Python backend
npm start -- --dev           # 打开 DevTools
npm start -- --capture=/tmp/shot.png   # 截图 + 打印 DOM 摘要
```

### 打包

```bash
cd /Users/albertma/workspace/python/digital_person
./scripts/build_app.sh --mac --arm64    # macOS Apple Silicon
./scripts/build_app.sh --mac --both     # x64 + arm64
./scripts/build_app.sh --linux          # AppImage
./scripts/build_app.sh --win            # 必须在 Windows 上构建
```

产物：

```
dist-electron/mac-arm64/数字人物.app
dist-electron/数字人物-0.1.0-arm64.dmg
```

未签名，首次打开需右键 → 打开，或 `xattr -cr`。

> 构建环境是**隔离的**（`.build/venv`，只装运行时依赖 + pyinstaller），
> 产物不随开发机装了什么而变化。
> 若在 anaconda 里直接跑 PyInstaller，会因同时存在 PyQt6/PySide6 而**构建失败**。
> 详见 [electron.md](electron.md#构建环境是隔离的)。

### 单文件 Python 可执行程序（不想要 Electron 时）

```bash
./scripts/build_standalone.sh          # 生成单文件可执行程序（macOS arm64 ≈ 17MB）
```

> 冻结二进制冷启动要解包，**首次响应需 10~15 秒**。
> 验收时别用“8 秒没响应”判断构建失败。

---

## 5. 按原作顺序长篇演绎（进阶）

```bash
# 脚本方式：跑完后剧本写到指定路径
PYTHONPATH=src python3 scripts/run_orient_express.py /tmp/orient_express.md
```

九章全本实测样本见 `docs/samples/orient-express-sample.md`，
实现说明与章节对应度见 `docs/orient-express.md`。

---

## 6. 全量验收清单

```bash
# 1. 测试
pytest -q                                    # 678 passed

# 2. 离线全链路
digital-person-demo                          # IS-01 → IS-02 → IS-03

# 3. 各 CLI 入口
digital-person cards
digital-person eval --character holmes_canon_v1
digital-person benchmark --character holmes_canon_v1 --offline
digital-person ui --port 8000 &             # curl http://127.0.0.1:8000/api/health
```

---

## 7. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `digital-person-demo` 报 "coroutine was never awaited" | 入口点指向 async 函数 | `pip install -e .` 重装（已修，pyproject 指向 `run`） |
| `benchmark` 报「人物卡不存在」 | 卡库未装载 | 加 `--offline` 分支已自动 seed；真实模型路径自动装载 |
| `digital-person ui` 报静态资源缺失 | wheel 未含前端资源 | 重新 `pip install -e .`；`pyproject` 已声明 `package-data` |
| 真实模型调用超时/限流 | 服务端问题 | 换 `--model` 或 `--base-url`；离线用 `--offline` |
| Electron 起不来 | 未 `npm install` 或架构不匹配 | `cd electron && npm install`；确认 backend 与壳同架构 |
| 故事中途进程退出 | 模型输出形状异常 | 已加宽容归一 + 导演兜底；失败样本见 `$TMPDIR/dp_structured_failures_*.json` |
| `distill` 报 `worldview.values` 校验失败 | 模型把标量字段写成对象列表 | 契约层已加宽容归一；若仍复现请提 issue 附失败样本 |

---

## 8. 文档地图

| 文档 | 内容 |
|---|---|
| [docs/design.md](docs/design.md) | 系统设计：人物卡 / 人物运行时 / 故事引擎、Prompt 工程 |
| [docs/system-analysis-design.md](docs/system-analysis-design.md) | FS / BU / IS 三层分解、接口契约、数据流 |
| [docs/code-skeleton.md](docs/code-skeleton.md) | 目录结构、依赖规则、实现要点 |
| [docs/data-model.md](docs/data-model.md) | 数据模型：十七张表的职责、分层、业务流与迁移 |
| [docs/character-profile-overview.md](docs/character-profile-overview.md) | 人物总纲层：阶段 ④.5 设计、代码兜底与实测 |
| [docs/character-dimension-extraction.md](docs/character-dimension-extraction.md) | 人物要素抽取原理：两条通道、五道证据关与「0 条」含义 |
| [docs/chapter-first-extraction-design.md](docs/chapter-first-extraction-design.md) | 章节优先提取架构：默认扫描链路的设计 |
| [docs/character-relationship-graph.md](docs/character-relationship-graph.md) | 人物关系图谱：时间线、三张表、快照回溯与页面 |
| [docs/silhouette-library.md](docs/silhouette-library.md) | 关系图谱人物剪影库与选型规则 |
| [docs/story-flow.md](docs/story-flow.md) | 故事演绎引导流程：公平线索与导演调度 |
| [docs/book-story-remix-design.md](docs/book-story-remix-design.md) | 书本故事重演设计（设计稿，尚未实现） |
| [docs/long-novel-extraction.md](docs/long-novel-extraction.md) | 长篇小说人物要素抽取：失效实测与新方法设计 |
| [docs/real-model.md](docs/real-model.md) | 真实模型接入与踩过的 7 个坑 |
| [docs/benchmark.md](docs/benchmark.md) | 保真度评测体系、指标定义、实测基线 |
| [docs/orient-express.md](docs/orient-express.md) | 分章节演绎：九章模板、渲染、实测 |
| [docs/web-ui.md](docs/web-ui.md) | Web 客户端技术选型与实现 |
| [docs/electron.md](docs/electron.md) | 桌面客户端架构与构建 |
