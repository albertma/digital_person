# 数字人物系统 —— 代码骨架说明

> 配套文档：
> - 《[数字人物系统设计文档](./design.md)》—— 产品目标、核心概念、总体架构
> - 《[系统分析与设计文档](./system-analysis-design.md)》—— 三层模块分解
> - 《[真实模型接入指南](./real-model.md)》—— Provider 架构、配置、真实模型下踩过的坑
>
> 本文档说明**代码骨架的结构、模块映射、运行方式与扩展点**。

---

## 1. 快速开始

```bash
# 安装（可编辑模式）
pip install -e ".[dev]"

# 跑端到端 Demo（离线，无需 API Key）
python -m digital_person.demo

# 跑测试
pytest -q

# 接入真实模型（自动探测环境变量中的 Key）
export DEEPSEEK_API_KEY=sk-xxx        # 或 ANTHROPIC_API_KEY / OPENAI_API_KEY
digital-person chat  --character holmes_canon_v1
digital-person story --characters holmes_canon_v1,poirot_canon_v1 --steps 4
```

Demo 依次演示三条链路：

| 链路 | 演示内容 |
|---|---|
| IS-01 | 语料导入 → 蒸馏人物卡 → 静态评测 → 发布 |
| IS-02 | 读者与福尔摩斯一对一对话（返回对白/内心/行动/情绪四元组） |
| IS-03 | 福尔摩斯 × 波罗 在东方快车上共同破案，产出可回放剧本 |

Demo 与单元测试默认使用 **Mock LLM Provider**（确定性、离线）；生产入口（CLI / Web）需配置真实模型 Key，
接入方式与 Provider 协议见 `docs/real-model.md`。

---

## 2. 目录结构

```
src/digital_person/
├── contracts/              # 跨模块数据契约（唯一真相源）
│   ├── character.py        # 人物卡、证据、行动
│   ├── world.py            # 世界状态、线索、事实、故事定义
│   ├── events.py           # 领域事件（贯穿事件总线与回放）
│   ├── library.py          # 人物库契约（资料 / 分块 / 事实 / 类别）
│   ├── scan.py             # 扫描共享契约（场景 / 出场索引 / 台词）
│   ├── chapter_profile.py  # 章节优先提取契约（章级档案 / 观察项 / 书级故事）
│   ├── relation.py         # 人物关系图谱契约（关系观察 / 状态 / 图快照）
│   └── output.py           # 模块间调用契约（四元组、OOC 判定、导演决策）
│
├── core/
│   ├── fs/                 # 基础服务模块 FS-01 ~ FS-18
│   │   ├── llm_gateway/        # FS-01 模型接入/路由/重试/降级/成本
│   │   ├── orchestration/       # FS-02 工作流引擎（支持 async 节点 + HITL 暂停）
│   │   ├── vector/             # FS-03 向量检索（RAG）
│   │   ├── storage/            # FS-04 存储（InMemory / 可换 PG）
│   │   ├── memory/             # FS-05 分层记忆
│   │   ├── structured_output/  # FS-06 JSON Schema 校验与修复重试
│   │   ├── event_bus/          # FS-07 事件总线
│   │   ├── identity/           # FS-08 身份会话
│   │   ├── observability/      # FS-09 日志/指标/trace
│   │   ├── content_safety/     # FS-10 内容安全
│   │   ├── feature_flags/      # FS-11 配置开关
│   │   ├── database/           # FS-15 数据库模块（连接管理 / 模型登记 / 仓储基类）
│   │   ├── rag_store/          # FS-13 人物库存储门面（复用 FS-15）
│   │   ├── material_store/     # FS-14 资料存储（表定义 + 仓储 + 迁移）
│   │   ├── scan_store/         # FS-16 扫描存储（场景 / 出场 / 事件账本 / 章级摘要）
│   │   ├── chapter_profile_store/ # FS-17 章级档案 + 书级故事摘要/流程
│   │   └── relation_store/     # FS-18 关系观察 / 人物状态 / 书级关系图谱
│   │                            #   → 表结构详见 docs/data-model.md（17 张表）
│   │
│   ├── bu/                 # 业务单元服务模块 BU-01 ~ BU-18
│   │   ├── corpus/             # BU-01 语料管理
│   │   ├── distillation/       # BU-02 人物蒸馏
│   │   ├── character_card/     # BU-03 人物卡管理
│   │   ├── runtime/            # BU-04 人物运行时（+ PersonaRenderer / PerceptionFilter）
│   │   ├── consistency_guard/  # BU-05 一致性守卫（OOC）
│   │   ├── director/           # BU-06 叙事导演（core/bu/director/）
│   │   ├── world_state/        # BU-07 世界状态（core/bu/world_state/）
│   │   ├── story_beats/        # BU-08 剧情骨架（default 五拍 / orient_express 原作九章）
│   │   ├── story_renderer/     # BU-09 渲染回放
│   │   ├── evaluation/         # BU-10 评测
│   │   ├── review/             # BU-11 审核
│   │   ├── story_scenario/     # BU-12 故事背景（案卷库：章节骨架引用 / 阵容 / 线索政策）
│   │   ├── character_library/  # BU-13 人物库（手工录入 + RAG 抽取）
│   │   ├── material_library/   # BU-14 资料管理（上传书籍 / 切块 / 关联人物）
│   │   ├── character_scan/     # 扫描共享工具（场景切分 / 出场索引 / 总纲合成；旧事件链路遗留）
│   │   ├── chapter_profile/    # BU-17 章节优先抽取（提示词 / 校验 / 聚合 / 总纲 / 书级故事）
│   │   └── relation_graph/     # BU-18 人物关系图谱聚合（状态区间 / 门槛 / 弱关系）
│   │
│   └── integration/        # 集成服务模块（用例编排）
│       ├── pipeline.py           # IS-01 蒸馏流水线 / IS-04 参与模式
│       │                         # IS-05 API 网关 / IS-06 实时流 / IS-07 会话编排
│       ├── interaction.py        # IS-02 单人互动
│       ├── story.py              # IS-03 故事演绎主循环
│       ├── scenario.py           # 故事背景目录（编号待统一）
│       ├── profile.py            # IS-09 人物档案整形
│       ├── library.py            # IS-10 人物入库编排
│       ├── material.py           # IS-11 资料管理编排
│       ├── options.py            # IS-12 前端选项下发
│       ├── scan.py               # IS-13 深度扫描编排（后台任务 + SSE 进度）
│       ├── chapter_profile.py    # IS-14 章节优先提取编排 + 书级故事摘要/流程
│       ├── relations.py          # IS-15 人物关系图谱编排
│       └── review_console.py     # 审核台编排
│
├── app/                    # 依赖装配
│   ├── container.py        # Composition Root：唯一组装模块的地方
│   ├── real.py             # 真实模型装配（环境变量探测）
│   ├── mock_provider.py    # 离线 Mock LLM Provider
│   ├── providers/          # 真实 Provider（OpenAI 兼容 / Anthropic）
│   └── fixtures.py         # 示例人物卡（福尔摩斯 / 波罗）
│
├── web/                   # Web 客户端（表现层适配器，不参与业务编排）
│   ├── server.py             # FastAPI 应用：路由 + SSE + 静态挂载
│   └── static/               # 零构建前端（原生 HTML/CSS/JS）
│
├── electron/              # 桌面客户端（Electron 壳）
│   ├── main.js               # 主进程：拉起 backend、等就绪、开窗、清理
│   ├── preload.js            # 注入 backend 地址与 API Key
│   └── assets/icon.png       # 应用图标
│
├── cli.py                  # 命令行入口（chat / story / distill / cards / eval / benchmark / ui / library / materials）
├── eval/                   # 评测套件
│   ├── benchmarks.py          # 人物保真度基准
│   ├── comparator.py          # 对比报告
│   ├── runner.py              # 基准运行器
│   ├── scan_cases.py          # 深度扫描评测集加载
│   ├── scan_metrics.py        # 深度扫描指标与下限
│   └── cases/                 # 标注的评测用例（JSON）
└── demo/                   # 端到端演示脚本
```

> `web/` 是**表现层**，只做 HTTP 适配（路由、校验、响应整形、SSE 序列化），
> 不得直接 import BU / FS 的实现——业务逻辑一律走 IS 层。
> 该约束由 `tests/test_architecture.py::test_web_is_presentation_adapter_only` 校验。
> 选型理由与实测数据见 `docs/web-ui.md`。
>
> `electron/` 同为**表现层**，且**前端资源不复制第二份**——
> 窗口直接加载 backend 提供的页面，避免两份前端漂移。
> 详见 `docs/electron.md`。

### 2.1 每个模块的内部结构：`<模块>_base.py` + `<模块>.py`

FS / BU 下的**每个模块都是一个 folder**，文件名直接对应它承载的内容：

```
core/fs/storage/
├── __init__.py        # 统一出口：同时导出契约与实现
├── storage_base.py    # 契约层：StorageBase、Repository（只声明「有什么」）
└── storage.py         # 实现层：InMemoryStore（「怎么做」）
```

| 文件 | 职责 | 谁可以依赖 |
|---|---|---|
| `<模块>_base.py` | 契约层：DTO、Protocol、抽象基类，不含任何实现逻辑 | 所有人 |
| `<模块>.py` | 实现层：默认的零依赖参考实现 | 仅组合根 |
| `__init__.py` | 对外统一导出 | 外部调用方 |

命名规则是**由模块名派生的**，不允许各模块各写一套：

- 契约层 = `<模块名>_base.py`
- 实现层 = `<模块名>.py`

因此 `fs/story_beats/story_beats.py` 里装的一定是 `StoryBeatsService`，
`bu/review/review.py` 里装的一定是 `ReviewService` —— 文件名即内容。

**依赖规则**：

- 契约层 **绝不** import 同一模块的实现层（契约不得依赖实现）。
- BU 层跨层依赖 FS 时，只能 import FS 的契约层（`from ...fs.storage.storage_base import StorageBase`）。
- 组合根（`app/container.py`）负责把实现层装配进契约层的抽象。

这样替换底层（PostgreSQL / Redis / Qdrant / OpenTelemetry / 别的裁判模型）时，
业务层代码**零改动**——这就是「依赖只能向下」的可执行形态。

> 例：`CharacterCardService.__init__(store: StorageBase)` 接受任意存储实现；
> 换成 PostgreSQL 只需新增一个 `StorageBase` 的子类并在 container 里替换。

---

## 3. 依赖规则（架构约束）

```
IS (集成)  ──依赖──▶  BU (业务单元)  ──依赖──▶  FS (基础服务)
                                   FS 绝不反向依赖 BU
```

- **模块之间不互相 import 实现**，只依赖 `contracts/` 里的类型。
- **每个模块内部再分 `<模块>_base.py` / `<模块>.py`**：
  - 契约层只声明契约，不 import 同一模块的实现层；
  - BU 跨层依赖 FS 时只 import FS 的契约层；
  - 实现层的组装只发生在 `app/container.py`（Composition Root）。
- `core/integration` 而不是 `core/is` —— `is` 是 Python 关键字，不能作为包名。

校验方式：`tests/test_architecture.py` 把上述规则写成**可执行断言**：

| 测试 | 约束 |
|---|---|
| `test_every_module_is_a_folder_with_base_and_impl` | 每个 FS/BU 模块都是 folder 且含 `<模块>_base.py` / `<模块>.py` / `__init__.py` |
| `test_no_flat_module_files_left` | 不残留扁平 `.py` 模块 |
| `test_contract_never_imports_impl` | 契约层不依赖实现层 |
| `test_bu_never_imports_fs_impl` | BU 引用 FS 时只能引契约层 |
| `test_fs_never_imports_bu_or_is` / `test_bu_never_imports_is` | 分层方向 |
| `test_base_defines_abstract_contract` | 契约层真的定义了 ABC/Protocol |
| `test_impl_implements_its_contract` | 实现层继承本模块契约 |
| `test_package_exports_base_and_impl` | 包出口同时暴露契约与实现 |
| `test_module_file_names_are_unique_and_meaningful` | 文件名全局唯一且由模块名派生 |

---

## 4. 关键实现说明

### 4.1 BU-04 人物运行时：四元组输出

人物不是只会说话。每一次响应返回：

```python
CharacterOutput(
    inner_thought="...",     # 内心独白（可选展示）—— 校验器要求非空
    dialogue="...",          # 对白
    action=Action(...),      # 行动 → 会改变世界状态 —— 校验器要求非空
    emotion="专注",           # 情绪 —— 校验器要求非空
    memory_updates=[...],    # 记忆更新 → 写回 FS-05
    knowledge_needed=[...],  # 触发 RAG 检索
)
```

> `inner_thought` / `action` / `emotion` 由 pydantic validator 强制非空。
> 真实模型常省略可选字段 → 人物退化成“只会说话”。`FS-06` 会捕获校验错误并带
> 错误反馈重试一次；仍失败则由 `BU-04` 降级，**不中断故事**。

处理链：**人物卡渲染 → 感知过滤 → 记忆装配 → 知识检索 → 结构化生成 → 记忆写回**。

### 4.2 感知过滤：防"上帝视角"

线索的 `known_to` 字段决定谁能看到。角色只能看到：

- 自己 `known_to` 中的线索
- 已确立的事实
- 在场的其他角色

测试 `test_perception_filter_hides_unknown_clues` 锁定该行为。

### 4.3 一致性守卫：独立裁判

裁判**不继承演员的上下文**，只看「人物卡 + 待检输出」，避免自己给自己打分。
分级处置：轻违规（措辞）就地修补；重违规（知识边界/硬约束）触发重新生成。

### 4.4 叙事导演：演员与导演分离

导演只输出结构化决策（`DirectorDecision`），**绝不替角色写台词**：

```python
DirectorDecision(
    scene_update={...},       # 场景变化
    dispatch=["holmes_id"],   # 调度谁行动（支持人物名或 id，自动解析）
    beat_guidance="...",      # 节拍引导（不规定台词）
    arbitration=[...],        # 行动结果裁定
)
```

`dispatch` 会被约束为**只调度在场人物**，且支持模型返回中文人名。

### 4.5 半开放演绎

剧情骨架（BU-08）只规定"必须发生什么"，不规定"人物说什么"。人物看不见骨架，
因此剧情可以真正涌现，甚至偏离原作结局。

---

## 5. 事件流与回放

所有变更都以 `DomainEvent` 形式发布到事件总线（FS-07）：

```
story.started → director.decision → character.spoke → character.thought
   → action.resolved → clue.found → fact.established → beat.advanced
```

事件同时驱动：

- **实时流**（IS-06）：`RealtimeStreamService` 订阅 `"*"`，按 story_id 过滤后推给前端
- **剧本回放**（BU-09）：`StoryRenderer` 把事件日志渲染成 Markdown 剧本
- **审计**：每条事件带 `trace_id`，可回溯到具体 LLM 调用

---

## 6. 接入真实模型

实现 `LLMProvider` 协议即可：

```python
from digital_person.core.fs.llm_gateway import LLMProvider, LLMRequest, LLMResponse

class MyProvider:
    name = "claude"

    async def generate(self, request: LLMRequest) -> LLMResponse:
        # 调用真实 SDK，把响应转成 LLMResponse
        return LLMResponse(
            text=...,
            model=request.model,
            prompt_tokens=...,
            completion_tokens=...,
            latency_ms=...,
            cost_usd=...,
        )
```

然后在 `app/container.py` 中注入：

```python
providers = {"claude": MyProvider()}
app = build_application(providers=providers)
```

> 内置了 `OpenAICompatProvider`（DeepSeek / Qwen / Kimi / vLLM）与 `AnthropicProvider`，
> 也可以直接用 `build_real_application()` 按环境变量自动装配。
> 详见《[真实模型接入指南](./real-model.md)》。

---

## 7. 替换存储与向量库

| 现状（内存实现） | 生产替换 |
|---|---|
| `InMemoryStore`（FS-04） | PostgreSQL + SQLAlchemy；保持 `save/get/query/delete` 语义 |
| `VectorIndex`（FS-03） | pgvector / Qdrant；保持 `index/search` 签名与 metadata 过滤 |
| `EventBus`（FS-07） | Redis Streams / NATS；保持 `publish/subscribe` |
| `OrchestrationEngine`（FS-02） | LangGraph；保持 `invoke/resume` 与 checkpoint 语义 |

---

## 8. 测试覆盖

```
tests/
├── test_contracts.py / test_fs.py / test_bu.py / test_is.py / test_eval.py / test_baseline.py
├── test_architecture.py      # 架构约束：模块目录结构、契约/实现分层、依赖方向、文件名规范
├── test_regressions.py       # 真实模型接入后暴露缺陷的回归测试
├── test_character_scan.py / test_chapter_profile*.py / test_scan_evaluation.py
│                             # 事件优先与章节优先提取、契约/存储/聚合/编排、评测下限
├── test_character_library.py / test_material_library.py / test_review_console.py
├── test_relation_graph.py / test_relation_api.py  # 人物关系图谱链路与 API 契约
├── test_director.py / test_story_flow.py         # 章节模板、公平线索、导演调度与故事推进
├── test_web.py / test_electron.py / frontend_smoke.mjs  # Web API、前端零构建与 Electron 壳
└── test_docs.py / test_database.py / test_export_profile_db.py
```

运行：`pytest -q` → 678 passed（全部离线，不消耗 API 额度；另由 Node 运行前端冒烟 `tests/frontend_smoke.mjs`）

其中 `test_architecture.py` 把架构约定变成**可执行断言**——目录结构、依赖方向、
文件名规范一旦被破坏，测试立即失败，而不是等到 code review 才发现。

---

## 9. 下一步建议

1. **跨模型复现与故事级评测**：补齐 Anthropic / OpenAI 对照、因果一致性与伏笔回收评测。
2. **长故事记忆压缩**：真实模型下长对话的 token 成本会显著上升，需要摘要与检索策略。
3. **拆服务**：当蒸馏批处理与在线互动的扩容节奏冲突时，按 `docs/system-analysis-design.md` §9 拆分。
4. **书本故事重演（设计稿）**：见 `docs/book-story-remix-design.md`——
   从一本书提取故事梗概 / 全书角色特性 / 导演方案，支持换角演绎新故事。
5. **旧事件链路清理/替换**：默认扫描已是章节优先（`docs/chapter-first-extraction-design.md`），
   旧链路 `FS-16 / BU-16 / IS-13`（设计见 `docs/long-novel-extraction.md` 与 `docs/character-scan-design.md`）
   仍保留作回退与对照，后续可评估下线。
