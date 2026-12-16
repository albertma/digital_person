# 数字人物系统：系统分析与设计文档（模块分解）

> 配套文档：《[数字人物系统设计文档](./design.md)》给出产品目标、核心概念（人物卡 / 人物运行时 / 故事引擎）与总体架构。
> 本文档在其基础上，把系统**分解为三个层次的模块**：基础服务模块、业务单元服务模块、集成服务模块，并给出每个模块的职责、接口、依赖、数据流与部署/实施建议。

---

## 1. 文档范围与分层原则

### 1.1 目的

回答三个问题：

1. 系统应该拆成哪些**可独立演进、可替换、可测试**的模块？
2. 每个模块的**职责边界、对外接口、依赖关系**是什么？
3. 模块如何被**编排成端到端业务用例**（蒸馏、单人互动、故事演绎）？

### 1.2 三层定义

| 层 | 定义 | 判据 |
|---|---|---|
| **基础服务模块（Foundation, FS）** | 与"文学人物"业务无关的通用技术能力 | 换个业务（如客服 Agent）也能复用 |
| **业务单元服务模块（Business Unit, BU）** | 承载一个领域概念的原子能力 | 直接对应人物卡、蒸馏、导演、世界状态等业务语义 |
| **集成服务模块（Integration, IS）** | 把多个 BU 编排成端到端用例，面向用户/前端 | 对应一个完整的用户流程（蒸馏、互动、演绎） |

### 1.3 架构风格决策

- **逻辑上三层分离、接口先行**：每个模块只通过明确的接口/事件交互，不直接访问彼此的数据库表。
- **物理上先做"模块化单体"（Modular Monolith）**：Phase 0–2 用单进程 + 清晰模块边界（Python 包 + 依赖注入），降低初期成本；**边界稳定后再按需拆成微服务**（如蒸馏、故事演绎是天然的独立扩展单元）。
- **跨模块状态靠"事件 + 领域对象"而非共享内存**：World State、人物卡是领域对象，通过事件总线同步。

---

## 2. 模块全景图

> 下图是早期概念全景图；其后新增的章节优先扫描（FS-17 / BU-17 / IS-14）、
> 人物关系图谱（FS-18 / BU-18）、资料存储与数据库模块（FS-14 / FS-15）等，
> 当前文件与编号清单以 §3.0 / §4.0 / §5.0 以及 `docs/code-skeleton.md` 为准。

```
┌────────────────────────────────────────────────────────────────────────┐
│                       集成服务模块（Integration, IS）                     │
│  ┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌───────────────┐ │
│  │ IS-01 蒸馏    │ │ IS-02 单人   │ │ IS-03 故事   │ │ IS-05 API网关 │ │
│  │     流水线    │ │     互动      │ │     演绎     │ │   / BFF       │ │
│  ├──────────────┤ ├──────────────┤ ├──────────────┤ ├───────────────┤ │
│  │ IS-04 参与模式 │ │ IS-06 实时流  │ │ IS-07 会话编排│ │  ...          │ │
│  └──────┬───────┘ └──────┬───────┘ └──────┬───────┘ └───────────────┘ │
└─────────┼────────────────┼────────────────┼─────────────────────────────┘
          │ 编排/调用        │                │
          ▼                 ▼                ▼
┌────────────────────────────────────────────────────────────────────────┐
│                     业务单元服务模块（Business Unit, BU）                 │
│  ┌────────────┐ ┌────────────┐ ┌────────────┐ ┌────────────┐           │
│  │ BU-01 语料  │ │ BU-02 蒸馏  │ │ BU-03 人物卡│ │ BU-04 人物  │           │
│  │     管理    │ │            │ │     管理    │ │     运行时  │           │
│  ├────────────┤ ├────────────┤ ├────────────┤ ├────────────┤           │
│  │ BU-05 一致性│ │ BU-06 叙事  │ │ BU-07 世界  │ │ BU-08 剧情  │           │
│  │     守卫    │ │     导演    │ │     状态    │ │     骨架    │           │
│  ├────────────┤ ├────────────┤ ├────────────┤ ├────────────┤           │
│  │ BU-09 渲染  │ │ BU-10 评测  │ │ BU-11 审核  │ │            │           │
│  │     回放    │ │            │ │     (HITL)  │ │            │           │
│  └─────┬──────┘ └─────┬──────┘ └─────┬──────┘ └────────────┘           │
└────────┼──────────────┼──────────────┼──────────────────────────────────┘
         │              │              │
         ▼              ▼              ▼
┌────────────────────────────────────────────────────────────────────────┐
│                      基础服务模块（Foundation, FS）                      │
│  ┌────────────┐ ┌────────────┐ ┌────────────┐ ┌────────────┐           │
│  │ FS-01 LLM  │ │ FS-02 编排  │ │ FS-03 向量  │ │ FS-04 存储  │           │
│  │     网关    │ │     引擎    │ │     检索    │ │   (关系/图/对象)│        │
│  ├────────────┤ ├────────────┤ ├────────────┤ ├────────────┤           │
│  │ FS-05 记忆  │ │ FS-06 结构化│ │ FS-07 事件  │ │ FS-08 身份  │           │
│  │     服务    │ │     输出    │ │     总线    │ │     会话    │           │
│  ├────────────┤ ├────────────┤ ├────────────┤ ├────────────┤           │
│  │ FS-09 观测  │ │ FS-10 内容  │ │ FS-11 配置  │ │            │           │
│  │            │ │     安全    │ │     开关    │ │            │           │
│  └────────────┘ └────────────┘ └────────────┘ └────────────┘           │
└────────────────────────────────────────────────────────────────────────┘
```

**调用铁律**：上层可依赖下层；BU 之间通过接口/事件协作；FS 不依赖 BU（无业务泄漏）；IS 不直接操作存储，只编排 BU。

---

## 3. 基础服务模块（Foundation Services）

> 通用技术底座，与业务解耦，可独立替换。

### 3.0 代码位置映射

每个模块在代码中是一个 **folder**，文件名直接对应内容：
`<模块名>_base.py`（契约层）/ `<模块名>.py`（默认实现层）/ `__init__.py`（出口）。
例如 `fs/storage/storage_base.py` 定义 `StorageBase`，`fs/storage/storage.py` 定义 `InMemoryStore`。

| 编号 | 代码路径 | 契约层文件 | 默认实现文件 |
|---|---|---|---|
| FS-01 | `core/fs/llm_gateway/` | `llm_gateway_base.py`<br>`LLMGatewayBase` / `ModelRouterBase` / `LLMProvider` | `llm_gateway.py`<br>`LLMGateway` / `ModelRouter` |
| FS-02 | `core/fs/orchestration/` | `orchestration_base.py`<br>`OrchestrationEngineBase` / `Workflow` | `orchestration.py`<br>`OrchestrationEngine` |
| FS-03 | `core/fs/vector/` | `vector_base.py`<br>`VectorServiceBase` / `VectorIndexBase` / `Hit` | `vector.py`<br>`VectorService` / `VectorIndex` |
| FS-04 | `core/fs/storage/` | `storage_base.py`<br>`StorageBase` / `Repository` | `storage.py`<br>`InMemoryStore` |
| FS-05 | `core/fs/memory/` | `memory_base.py`<br>`MemoryServiceBase` / `MemoryEntry` | `memory.py`<br>`MemoryService` |
| FS-06 | `core/fs/structured_output/` | `structured_output_base.py`<br>`StructuredOutputServiceBase` | `structured_output.py`<br>`StructuredOutputService` |
| FS-07 | `core/fs/event_bus/` | `event_bus_base.py`<br>`EventBusBase` | `event_bus.py`<br>`EventBus` |
| FS-08 | `core/fs/identity/` | `identity_base.py`<br>`IdentityServiceBase` / `Session` | `identity.py`<br>`IdentityService` |
| FS-09 | `core/fs/observability/` | `observability_base.py`<br>`ObservabilityBase` | `observability.py`<br>`Observability` |
| FS-10 | `core/fs/content_safety/` | `content_safety_base.py`<br>`ContentSafetyServiceBase` | `content_safety.py`<br>`ContentSafetyService` |
| FS-11 | `core/fs/feature_flags/` | `feature_flags_base.py`<br>`FeatureFlagsBase` / `AppConfig` | `feature_flags.py`<br>`FeatureFlags` |
| FS-13 | `core/fs/rag_store/` | `rag_store_base.py`<br>`RagStoreBase` | `rag_store.py`<br>`SqliteRagStore`（人物库存储门面，复用 FS-14 三层） |
| FS-14 | `core/fs/material_store/` | `material_store_base.py`<br>`MaterialStoreBase` | `material_store.py`<br>`MaterialStore`（资料表 + 迁移） |
| FS-15 | `core/fs/database/` | `database_base.py`<br>`DatabaseBase` / `ConnectionBase` / `RepoBase` | `database.py`<br>`Database`（连接管理 / 模型登记 / 仓储基类） |
| FS-16 | `core/fs/scan_store/` | `scan_store_base.py`<br>`ScanStoreBase` | `scan_store.py`<br>`ScanStore`（场景 / 出场 / 事件账本 / 章级摘要） |
| FS-17 | `core/fs/chapter_profile_store/` | `chapter_profile_store_base.py`<br>`ChapterProfileStoreBase` | `chapter_profile_store.py`<br>`ChapterProfileStore`（章级档案/观察项 + 书级故事摘要流程） |
| FS-18 | `core/fs/relation_store/` | `relation_store_base.py`<br>`RelationStoreBase` | `relation_store.py`<br>`RelationStore`（章级关系 / 人物状态 / 书级图谱） |

依赖约束：契约层不 import 同一模块的实现层；跨层只 import 对方的契约层；组装只在 `app/container.py`。
该约束由 `tests/test_architecture.py` 自动校验。

### FS-01 LLM 网关（LLM Gateway）

| 项 | 内容 |
|---|---|
| **职责** | 统一接入多个模型（Claude/GPT/DeepSeek/Qwen 等），屏蔽差异；提供流式/非流式、重试、超时、降级、限流、成本计量。 |
| **接口** | `complete(prompt, model, params) -> stream`；`chat(messages, ...)`；`generate_structured(schema, ...)`（委托 FS-06） |
| **输入/输出** | 输入：消息/提示词 + 模型策略；输出：文本流、token 用量、成本、延迟。 |
| **依赖** | FS-11 配置（模型路由）；FS-09 观测（埋点） |
| **实现要点** | 模型路由表（质量优先/成本优先）；失败重试与切换；embedding 与生成统一入口；租户级配额。 |

### FS-02 模型编排引擎（Orchestration Engine）

| 项 | 内容 |
|---|---|
| **职责** | 以状态机/图方式执行多步 Agent 流程（蒸馏流水线、故事主循环、导演-人物-守卫的循环）。 |
| **接口** | `register_graph(workflow)`；`invoke(workflow_id, input, checkpoint) -> state` |
| **输入/输出** | 输入：工作流定义 + 初始状态；输出：最终状态 + 中间事件流。 |
| **依赖** | FS-07 事件总线；FS-11 配置 |
| **实现要点** | 建议 LangGraph（支持 human-in-the-loop、checkpoint、流式节点）；自研也可，但需支持"暂停等人审"。 |

### FS-03 向量检索服务（Vector Retrieval / RAG）

| 项 | 内容 |
|---|---|
| **职责** | 文档切分、嵌入、索引、相似/混合检索、重排；为蒸馏（证据检索）与运行时（人物知识/情节记忆检索）提供统一检索。 |
| **接口** | `index(collection, docs, meta)`；`search(collection, query, top_k, filter) -> hits` |
| **输入/输出** | 输入：文本 + 元数据；输出：带分数与元数据的片段列表。 |
| **依赖** | FS-01（embedding）；FS-04 存储 |
| **实现要点** | pgvector/Qdrant；按"作品/人物/证据类型"建集合；支持元数据过滤（如按章节、人物）。 |

### FS-04 存储服务（Storage）

| 项 | 内容 |
|---|---|
| **职责** | 统一提供三类存储：关系库（人物卡、用户、故事、事件日志）、图库（人物关系，可选）、对象存储（原始语料、快照、导出剧本）。 |
| **接口** | 仓储接口（Repository 模式）：`save/get/query/delete`，对上层隐藏具体数据库。 |
| **依赖** | 无（最底层） |
| **实现要点** | PostgreSQL 为主；图可选 Neo4j；对象存储 S3/MinIO；提供事务与版本号。 |

### FS-05 记忆服务（Memory Service）

| 项 | 内容 |
|---|---|
| **职责** | 通用分层记忆读写：近期原文窗口、中期摘要、远期向量检索；为角色/导演/裁判统一提供"记住什么、忘掉什么"。 |
| **接口** | `append(memory_type, scope_id, entry)`；`retrieve(scope_id, query, window) -> context`；`summarize(scope_id) -> summary` |
| **输入/输出** | 输入：记忆条目（episodic/semantic/relationship）+ 作用域（人物/故事）；输出：装配好的上下文片段。 |
| **依赖** | FS-03（检索）；FS-04（存储）；FS-01（摘要生成） |
| **实现要点** | 作用域隔离：`persona`（只读人物卡）/`episodic`（单故事）/`semantic`（知识）/`relationship`（关系）；窗口+摘要+检索三级装配。 |

### FS-06 结构化输出服务（Structured Output）

| 项 | 内容 |
|---|---|
| **职责** | 保证 LLM 输出符合 JSON Schema（人物卡、角色四元组、裁判判定等），做校验与重试修复。 |
| **接口** | `generate(schema, prompt, model) -> validated_object` |
| **依赖** | FS-01；FS-09 |
| **实现要点** | Function Calling / Instructor；schema 版本化；解析失败自动重试一次并带错误反馈。 |

### FS-07 事件总线 / 任务队列（Event Bus / Task Queue）

| 项 | 内容 |
|---|---|
| **职责** | 模块间异步解耦、长任务（蒸馏批处理）、实时事件（行动流、内心独白）分发。 |
| **接口** | `publish(topic, event)`；`subscribe(topic, handler)`；`enqueue(task)`；`consume(queue)` |
| **依赖** | 无 |
| **实现要点** | 领域事件统一结构（事件类型、聚合 ID、时间戳、载荷）；蒸馏任务用队列，实时流用发布订阅。 |

### FS-08 身份与会话服务（Identity & Session）

| 项 | 内容 |
|---|---|
| **职责** | 用户、API Key、会话（Session）、参与模式权限管理。 |
| **接口** | `auth(credential) -> principal`；`open_session(user, mode) -> session`；`check(principal, permission)` |
| **依赖** | FS-04 |
| **实现要点** | 会话承载"模式（观察/扮演/导演）"与上下文；权限区分"只读观众/创作者/管理员"。 |

### FS-09 可观测性服务（Observability）

| 项 | 内容 |
|---|---|
| **职责** | 日志、链路追踪（trace）、指标（延迟/token/成本/一致性分数）、告警。 |
| **接口** | `log(level, msg, ctx)`；`trace_start/end`；`metric(name, value, tags)` |
| **依赖** | 无 |
| **实现要点** | OpenTelemetry 贯穿 FS-01 的每次模型调用；每条对白/行动带 trace_id，便于回放审计。 |

### FS-10 内容安全服务（Content Safety）

| 项 | 内容 |
|---|---|
| **职责** | 输入/输出安全护栏：敏感内容检测、原作争议内容分级、未成年人保护。 |
| **接口** | `check(input) -> verdict`；`check_output(char_output) -> verdict` |
| **依赖** | FS-01（检测模型） |
| **实现要点** | 与 BU-05 一致性守卫区分：**安全**管"合不合规"，**一致性**管"像不像本人"。 |

### FS-11 配置与特性开关（Config & Feature Flags）

| 项 | 内容 |
|---|---|
| **职责** | 运行时配置、模型路由策略、特性开关（如"是否允许偏离原作结局"）。 |
| **接口** | `get(key)`；`flag(name, ctx) -> bool` |
| **依赖** | 无 |

---

## 4. 业务单元服务模块（Business Unit Services）

> 承载领域语义的原子能力；每个模块对应一个明确业务概念，**可独立测试、独立演进**。

### 4.0 代码位置映射

| 编号 | 代码路径 | 契约层文件 | 默认实现文件 |
|---|---|---|---|
| BU-01 | `core/bu/corpus/` | `corpus_base.py`<br>`CorpusServiceBase` / `CorpusChunk` | `corpus.py`<br>`CorpusService` |
| BU-02 | `core/bu/distillation/` | `distillation_base.py`<br>`DistillationServiceBase` | `distillation.py`<br>`DistillationService` |
| BU-03 | `core/bu/character_card/` | `character_card_base.py`<br>`CharacterCardServiceBase` | `character_card.py`<br>`CharacterCardService` |
| BU-04 | `core/bu/runtime/` | `runtime_base.py`<br>`CharacterRuntimeBase` / `PersonaRendererBase` / `PerceptionFilterBase` | `runtime.py`<br>`CharacterRuntime` / `PersonaRenderer` / `PerceptionFilter` |
| BU-05 | `core/bu/consistency_guard/` | `consistency_guard_base.py`<br>`ConsistencyGuardBase` | `consistency_guard.py`<br>`ConsistencyGuard` |
| BU-06 | `core/bu/director/` | `director_base.py`<br>`NarrativeDirectorBase` | `director.py`<br>`NarrativeDirector` |
| BU-07 | `core/bu/world_state/` | `world_state_base.py`<br>`WorldStateServiceBase` | `world_state.py`<br>`WorldStateService` |
| BU-08 | `core/bu/story_beats/` | `story_beats_base.py`<br>`StoryBeatsServiceBase` / `Beat` | `story_beats.py`<br>`StoryBeatsService` |
| BU-09 | `core/bu/story_renderer/` | `story_renderer_base.py`<br>`StoryRendererBase` | `story_renderer.py`<br>`StoryRenderer` |
| BU-10 | `core/bu/evaluation/` | `evaluation_base.py`<br>`EvaluationServiceBase` / `EvalReport` | `evaluation.py`<br>`EvaluationService` |
| BU-11 | `core/bu/review/` | `review_base.py`<br>`ReviewServiceBase` | `review.py`<br>`ReviewService` |
| BU-12 | `core/bu/story_scenario/` | `story_scenario_base.py`<br>`StoryScenarioServiceBase` / `Scenario` | `story_scenario.py`<br>`StoryScenarioService` |
| BU-13 | `core/bu/character_library/` | `character_library_base.py`<br>`CharacterLibraryServiceBase` | `character_library.py`<br>`CharacterLibraryService`（RAG 抽取 / 故事梗概 / 编译合并人物卡） |
| BU-14 | `core/bu/material_library/` | `material_library_base.py`<br>`MaterialLibraryServiceBase` | `material_library.py`<br>`MaterialLibraryService`（上传 / 解析 / 切块 / 关联） |
| BU-17 | `core/bu/chapter_profile/` | `chapter_profile_base.py`<br>`ChapterProfilerBase` / `ProfileAggregatorBase` | `chapter_profile.py`<br>`ChapterProfiler` / `ProfileAggregator`（章节优先抽取与聚合） |
| BU-18 | `core/bu/relation_graph/` | `relation_graph_base.py`<br>`RelationGraphAggregatorBase` | `relation_graph.py`<br>`RelationGraphAggregator`（关系状态聚合与门槛） |

> `core/bu/character_scan/` 现为扫描共享纯规则工具（场景切分 / 出场索引 / 总纲合成），
> 其旧事件优先流水线（BU-16）由 FS-16 / IS-13 配套使用。

BU 层只依赖 FS 层的契约层（如 `CharacterCardService(store: StorageBase)`），
因此换存储、换检索、换观测后端时业务代码零改动。

### BU-01 语料管理服务（Corpus Management）

| 项 | 内容 |
|---|---|
| **职责** | 源材料导入、分章/分节、人物/场景标注、版权元数据、版本管理。 |
| **接口** | `import_work(meta, text) -> corpus_id`；`segment(corpus_id) -> chunks`；`annotate(chunk, entity)` |
| **输入/输出** | 输入：原文 + 元数据（书名/作者/年代/授权）；输出：结构化语料（带章节、实体、信号类型）。 |
| **依赖** | FS-04、FS-03（索引） |
| **实现要点** | 记录"信号类型"（人物自述/他人评价/旁白/行为结果），供蒸馏加权。 |

### BU-02 人物蒸馏服务（Character Distillation）

| 项 | 内容 |
|---|---|
| **职责** | 从语料抽取人物相关片段 → 按维度模板抽取特质（带证据）→ 冲突消解/时间线分层 → 合成人物卡。 |
| **接口** | `distill(corpus_id, character, snapshot) -> character_card_draft` |
| **输入/输出** | 输入：语料 + 指定人物 + 快照；输出：带证据的人物卡草稿（对齐 design.md 2.1 schema）。 |
| **依赖** | BU-01；FS-03（证据检索）；FS-06（结构化抽取）；FS-02（流程） |
| **实现要点** | 维度模板 = 性格/智商/知识/经历/经验/三观/表达/行为；**每个特质强制 quote+出处**；矛盾证据标记 `contradictions`；无证据标记 `inferred`。 |

### BU-03 人物卡管理服务（Character Card Management）

| 项 | 内容 |
|---|---|
| **职责** | 人物卡 CRUD、版本、快照、发布/停用、只读发布（运行时读取）。 |
| **接口** | `create/get/update/publish(card)`；`list_by_work(work_id)`；`get_snapshot(character, snapshot)` |
| **依赖** | FS-04 |
| **实现要点** | 人物卡是**唯一真相源**；发布即冻结版本，运行时只读；支持多快照（青年/后期）。 |

### BU-04 人物运行时服务（Character Runtime）

| 项 | 内容 |
|---|---|
| **职责** | 把人物卡 + 场景 + 记忆渲染成"像本人"的对白与行动；含感知过滤与记忆装配。 |
| **接口** | `respond(character_id, context, scene_perception) -> CharacterOutput` |
| **输入/输出** | 输入：可感知的场景状态 + 待响应事件；输出四元组 `{inner_thought, dialogue, action, emotion, memory_updates}`。 |
| **依赖** | BU-03（读人物卡）；FS-05（记忆）；FS-03（知识检索）；FS-06（结构化输出）；FS-01 |
| **实现要点** | 感知过滤（防上帝视角）；"做自己、不推剧情"约束；few-shot 用原文例句；knowledge_needed 触发 RAG。 |

### BU-05 一致性守卫服务（Consistency Guard / OOC）

| 项 | 内容 |
|---|---|
| **职责** | 独立裁判：检查角色输出是否忠于人物卡，违规则重写/降级/标记。 |
| **接口** | `check(character_id, output, context) -> OOCVerdict` |
| **输入/输出** | 输入：人物卡 + 待检输出；输出 `{ooc, violated_dimension, reason, suggested_fix, severity}`。 |
| **依赖** | BU-03；FS-06；FS-01 |
| **实现要点** | 与 BU-04 完全解耦（裁判不吃演员的上下文偏见）；轻违规重写、重违规中断。 |

### BU-06 叙事导演服务（Narrative Director）

| 项 | 内容 |
|---|---|
| **职责** | 场景管理、人物调度、剧情节拍推进、冲突裁决、世界观与因果一致性维护、章节化。 |
| **接口** | `setup(story_spec) -> scene`；`step(scene, events) -> director_decision`；`arbitrate(action, scene) -> result` |
| **依赖** | BU-07（世界状态）；BU-08（节拍）；FS-05、FS-06、FS-01 |
| **实现要点** | **不替角色说话**；决策输出为结构化"调度指令 + 场景更新 + 节拍推进 + 行动裁决"。 |

### BU-07 世界状态服务（World State）

| 项 | 内容 |
|---|---|
| **职责** | 维护场景状态：地点/时间/在场人物/事实库/线索池/事件日志；控制信息可见性（谁知道了什么）。 |
| **接口** | `create(world_spec)`；`apply(event)`；`perceive(character_id) -> perception`；`get_log()` |
| **依赖** | FS-04；FS-07（发布状态变化事件） |
| **实现要点** | `facts` 防矛盾；线索带 `known_to` 做感知过滤的数据来源；事件日志可回放。 |

### BU-08 剧情骨架服务（Story Beats）

| 项 | 内容 |
|---|---|
| **职责** | 管理"半开放演绎"的剧情节拍（开端/冲突/转折/高潮/收尾），供导演查询进度与引导。 |
| **接口** | `load(template_id) -> beats`；`current(beat_index)`；`advance(beat_index)` |
| **依赖** | FS-04 |
| **实现要点** | 每节只写"必须发生什么"，不写台词；人物不可见骨架。 |

### BU-09 故事渲染与回放服务（Story Renderer）

| 项 | 内容 |
|---|---|
| **职责** | 把事件日志 + 对白 + 行动 + 内心独白渲染成剧本式文本/回放流/导出（Markdown/JSON/字幕）。 |
| **接口** | `render(story_id, format) -> doc`；`replay(story_id, from_t) -> stream` |
| **依赖** | BU-07（事件日志）；FS-04 |
| **实现要点** | 支持"含内心独白/纯对白/行动流"多种视图；支持章节切分。 |

### BU-10 评测服务（Evaluation）

| 项 | 内容 |
|---|---|
| **职责** | 一致性/OOC 率、蒸馏证据覆盖率、故事因果一致性、风格盲测、LLM-as-Judge。 |
| **接口** | `run_benchmark(character_id, suite) -> report`；`judge_pair(a, b, criteria)` |
| **依赖** | BU-02/03/04/05；FS-01、FS-04 |
| **实现要点** | 评测集与脚本化；盲测（原文 vs AI 对白）作为发布门禁。 |

### BU-11 蒸馏审核服务（Distillation Review / HITL）

| 项 | 内容 |
|---|---|
| **职责** | 人工在环审核：增删改特质、修正证据、锁定 hard_constraint、批准发布。 |
| **接口** | `submit_review(card_draft)`；`approve/reject/comment(card, diff)` |
| **依赖** | BU-02、BU-03；FS-04 |
| **实现要点** | 与 FS-02 的 checkpoint 结合，实现"暂停等人审"再继续。 |

---

## 5. 集成服务模块（Integration Services）

> 面向用户的端到端流程编排，实现业务用例。

### 5.0 代码位置映射

IS 层是**用例编排层**，内部差异大且尚未稳定，因此暂不采用 FS/BU 的 folder 封装，
仍为扁平文件：

| 编号 | 代码路径 | 主类 | 职责 |
|---|---|---|---|
| IS-01 | `core/integration/pipeline.py` | `DistillationPipeline` | 蒸馏流水线 |
| IS-04* | `core/integration/pipeline.py` | `ParticipationService` | 四种参与模式与输入路由 |
| IS-05 | `core/integration/pipeline.py` | `APIGateway` | 对外统一 REST/Stream 接口 |
| IS-06 | `core/integration/pipeline.py` | `RealtimeStreamService` | 实时事件流 |
| IS-07 | `core/integration/pipeline.py` | `SessionOrchestrationService` | 会话生命周期编排 |
| IS-02 | `core/integration/interaction.py` | `InteractionService` | 单人互动 |
| IS-03 | `core/integration/story.py` | `StoryImprovisationService` | 故事演绎主循环 |
| IS-04*/IS-08* | `core/integration/scenario.py` | `ScenarioCatalogService` | 故事背景目录（引导流程第 2 步的案卷列表；代码 docstring 标 IS-04，旧文档标 IS-08） |
| IS-09 | `core/integration/profile.py` | `CharacterProfileService` | 人物档案整形（人物提取列表 / 人物档案 / 著作详情） |
| IS-10 | `core/integration/library.py` | `CharacterIngestionService` | 人物入库编排（添加人物 / 作品 / RAG 抽取 / 发布 / 删除） |
| IS-11 | `core/integration/material.py` | `MaterialManagementService` | 资料管理编排（上传书籍 / 列表 / 详情 / 关联人物） |
| IS-12 | `core/integration/options.py` | `OptionsService` | 前端选项下发（抽取维度 / 资料类型 / 线索政策 / 章节骨架模板） |
| IS-13 | `core/integration/scan.py` | `CharacterScanService` | 事件优先深度扫描编排（后台任务 / SSE / 落库） |
| IS-14 | `core/integration/chapter_profile.py` | `ChapterProfileService` | 章节优先的人物特性提取编排 + 书级故事摘要/流程 |
| IS-15* | `core/integration/relations.py` | `RelationGraphService` | 人物关系图谱编排（快照 / 历史 / 重建 / 归一） |
| IS-15* | `core/integration/review_console.py` | `ReviewConsoleService` | 审核台编排（待审队列 / 看卡 / 通过 / 驳回 / 留意见） |
| （设计稿） | `core/integration/book_story_remix.py` | 书本故事重演 | 见 `docs/book-story-remix-design.md`（尚未实现） |

> *编号冲突待统一：`scenario.py` 在代码 docstring 标 IS-04、旧表标 IS-08；
> `relations.py` 与 `review_console.py` 的 docstring 都标了 IS-15。本文保留现状标注，避免文档与代码漂移。

> 同一文件承载多个 IS 编号，是因为它们**共用同一条装配路径**（都是“接到请求 → 调 BU → 返回”）。
> 待 IS 层接口稳定后，再拆成 `<编号>_base.py` + `<编号>.py` 的 folder 形式。

IS 只负责**编排**，不直接操作存储、不含业务规则；所有领域行为都在 BU 里。

### FS-13 RAG 存储服务（SQLite Rag Store）

- **职责**：人物库的持久化与检索底座——人物条目、作品、分块、抽取事实全部落在 SQLite。
- **对外接口**：`upsert_character()` / `add_work()` / `replace_chunks()` / `search_chunks()` / `add_facts()` 等（见 `RagStoreBase`）。
- **依赖**：无（标准库 `sqlite3`）。
- **实现要点**：
  - 单独一个 FS 模块而不是塞进 FS-04 `StorageBase`：后者是通用键值存储，没有表结构也没有检索；人物库需要「有 schema 的关系表 + 向量召回」。
  - 检索用**确定性哈希嵌入**（hashing trick，256 维）+ **关键词重合度**混合打分。打包后不能依赖网络与 GPU，这样零依赖可用；换成真 embedding 只需替换两个私有方法。
  - 删人物 → 删作品 → 删分块 → 删事实，级联在存储层做，不给应用层留脏活。

### FS-15 数据库模块（Database）

- **职责**：通用数据访问设施——**连接管理、模型登记、仓储基类、跨模块事务**。
- **为什么独立成模块**：仓库、连接、表结构是基础设施，不是某个业务域的私产。
  本项目不止一个上层模块要落库（资料库、人物库，以及将来的记忆库 / 场景库）。
  若各模块自建连接、各自建表，「一个事务里同时写资料和记忆」就做不到——
  两个模块各持一个连接，事务边界互相看不见。
- **对外接口**：
  | 类型 | 职责 |
  |---|---|
  | `Database` | 组装体：持有**唯一连接**、模型登记簿、repo 登记簿、迁移钩子、跨模块事务 |
  | `SqliteConnection` | 连接生命周期、事务（SAVEPOINT 嵌套）、参数化执行、DDL、表检查 |
  | `ModelRegistry` / `TableDefinition` | 表定义登记簿：汇总 DDL、按表取行 ↔ 实体映射 |
  | `RepoBase` | 仓储基类：持有连接，提供通用存取助手 |
- **业务模块的接入方式**（两步）：
  ```python
  db.register_models(MATERIAL_TABLES)                        # ① 登记表
  db.register_repo("material", lambda: MaterialRepo(db.connection))  # ② 登记仓储
  db.initialize()                                             # 统一建表 + 跑迁移
  ```
- **关键收益**：
  - **唯一连接**：所有 repo 复用 `db.connection` → 跨模块写操作天然在同一事务里。
  - **DDL 统一汇总**：建表顺序即登记顺序（父表在前，外键才不会被拒）。
  - **迁移钩子**：`db.register_migration(fn)` 在全部 DDL 之后执行，
    迁移里可以放心判断"新表在不在""旧结构在不在"。
  - **换存储只动一层**：SQLite → PostgreSQL 只需改 `connection.py` + 少量方言差异的 repo。

### FS-14 资料存储（Material Store）

- **职责**：所有「内容」的存放处——书籍、文章、剧本、粘贴的正文。
- **与数据库模块的关系**：本模块**不碰连接、不碰 DDL 汇总**，
  只做两件事——登记自己的表 + 写自己的 SQL。
  连接、模型登记、仓储基类、事务边界全部由 FS-15 提供。
- **分层**：

  | 层 | 文件 | 职责 |
  |----|------|------|
  | model | `core/fs/database/material_model.py` | 表定义（DDL）+ 行 ↔ 实体映射 + `MATERIAL_TABLES` 登记表 |
  | repo | `core/fs/database/material_repo.py` | 全部 SQL：人物 / 资料 / 关联 / 分块 / 事实 / 检索（继承 `RepoBase`） |
  | 迁移 | `material_store.py` | `migrate_legacy_works()` / `migrate_material_characters_fk()` |
  | 门面 | `material_store.py` | `MaterialStore` —— 仓储接口的资料视角命名空间 |

- **表结构**：

  ```
  characters            人物条目（手工添加的草稿人物）
     │
     │  material_characters（多对多关联）
     ▼
  materials             资料：书籍 / 文章 / 剧本 / 正文
     ├── material_chunks 分块：RAG 的检索单元（vector 存 JSON）
     └── material_facts  抽取事实：source_kind 区分 work / library 两条通道
  ```

- **实现要点**：
  - **不单建 works 表**：作品就是「某个人物相关的资料」。单建一张表会让同一本书有两份副本，所以统一用 `materials` + 关联表。
  - `material_characters.character_id` **不加外键**：内置示例人物（福尔摩斯）住在卡库里、不在 `characters` 表里，加了外键就关联不上。删人物时由仓储层显式清理关联。
  - 事务支持嵌套（SAVEPOINT）；`execute()` 在事务中不自行提交，避免中途提交导致 rollback 失效。
  - 迁移：旧版 `works / chunks / facts` 一次性搬进新体系，旧表改名归档（`_legacy_*`）保留回退可能。
  - 检索：256 维确定性哈希嵌入 + 关键词重合度混合打分，支持按 `material_ids` / `character_id` 过滤。

### BU-14 资料管理（Material Library）

- **职责**：资料的上传与管理——接收正文或文件、解析、落盘、切块、关联人物。
- **对外接口**：`upload()` / `list_materials()` / `detail()` / `link_character()` / `delete_material()` / `chunk_text()` / `rechunk()`。
- **依赖**：FS-14（存储与检索）。
- **上传链路**：
  ```
  上传（文件 或 正文）
     ├─ 文件 → 落盘副本（materials/<标题>_<id>.<ext>）→ 解析正文
     │          ├─ .txt/.md/.csv → 按编码解码（UTF-8 → GB18030 → Big5）
     │          └─ .epub        → 标准库解析：container.xml → OPF → spine → 去标签
     ├─ 正文 → 入库 materials 表
     ├─ 关联人物 → material_characters
     └─ 切块 → material_chunks（带向量，可被 RAG 召回）
  ```
- **实现要点**：
  - **EPUB 用标准库解析**（`zipfile` + `html.parser`），不引第三方依赖，打包体积不变。
  - **去重**：同一本书只有一份副本。人物库「添加作品」与资料库「上传资料」落到同一份资料上。
  - 删除资料时连落盘副本一起清掉，不留孤儿文件。

### IS-11 资料管理服务（Material Management）

- **编排**：上传 → 解析 → 入库 → 切块 → 关联 → 列表 / 详情。
- **对外接口**：`GET /api/materials`、`POST /api/materials`、`GET /api/materials/{id}`、`DELETE /api/materials/{id}`、`POST /api/materials/{id}/characters`。
- **实现要点**：文件走 Base64（不引 multipart 依赖）；与人物库共用同一份资料，不产生副本。

### IS-12 前端选项服务（Options）

- **职责**：把「会变的枚举」——抽取维度、资料类型、线索政策、章节骨架模板——
  汇成一份 payload 下发给前端。
- **对外接口**：`GET /api/options`。
- **为什么需要它**：
  - 前端写死列表 = 两份真相源。后端加一个维度，前端忘了改就静默缺失。
  - 分类还分两条通道（作品 / 资料库），标签还不一样
    （`case` 在作品通道叫「案例」，在资料库通道叫「经验」）——写死必然张冠李戴。
- **实现要点**：
  - 维度清单取自 **BU-13 的 `DEFAULT_CATEGORIES`**（后端「不指定时默认抽哪几类」的真实口径），
    标签取自契约 `FACT_CATEGORY_LABELS` / `LIBRARY_CATEGORY_LABELS`；
    资料类型取契约 `MATERIAL_CATEGORIES`；线索政策取契约 `EVIDENCE_POLICIES`；
    骨架模板取 BU-04 的 `BEAT_TEMPLATES` + `BEAT_TEMPLATE_LABELS`。
  - 统一格式 `{"key": ..., "label": ...}`；前端只提交 `key`。
  - 标签缺失时退回 `key` 本身——宁可显示英文 key，也不让这一项凭空消失。

### BU-13 人物库（Character Library）

- **职责**：手工录入的人物与作品的管理域，以及 RAG 抽取链路。
- **对外接口**：`create_character()` / `add_work()` / `chunk_text()` / `retrieve()` / `extract()` / `build_card()`。
- **依赖**：FS-13（存储与召回）、FS-06（结构化输出）。
- **RAG 链路**：
  ```
  作品正文 → ① 切块（按段落聚合，保留重叠）→ 分块表（含向量）
          → ② 按类别查询召回（混合相似度）→ 相关片段 top-k
          → ③ 拼进 prompt，要求逐条给出原文引用 → 模型输出
          → ④ 证据校验：引用必须能在召回片段里逐字找到 → 抽取事实
  ```
- **实现要点**：
  - 第 ④ 步是铁律——**没有逐字原文依据的结论不予采纳**，校验不通过的条目直接丢弃，而不是降级成"推断"混进结果里。
  - 抽取结果按类别映射到人物卡：
    - 作品通道（`source_kind='work'`）：`性格→core_traits.traits`、`案例→experience.known_cases`、`知识→knowledge.domains`、`经历→experience.timeline`。
    - 资料库通道（`source_kind='library'`，检索范围是**整个资料库**或用户选中的文档）：
      `性格→core_traits.traits`、`价值观→worldview.values`、`世界观→worldview.worldview`、
      `人生观→worldview.life_philosophy`、`思考习惯→intellect.thinking_habits`、
      `表达习惯→expression_style.habits`、`经验→experience.known_cases`、`经历→experience.timeline`、
      `故事梗概→story_synopses`（并回写资料 `summary`）。
    - **故事梗概的粒度不同**：它关于文档而不是关于人物，
      所以每份资料抽一份（均匀取样全部分块，看得见开头和结局），
      并回写 `Material.summary` + `Material.summary_evidence`——
      同一本书只抽一次，换人物时复用缓存；正文被替换时缓存立即作废。
  - 两条通道的事实在库里**分开存放、分开清空**，编译人物卡时**合并**——
    「从作品抽取」不会顺手抹掉「从资料库提取」的结果。

### IS-01 蒸馏流水线服务（Distillation Pipeline）

- **编排**：BU-01 语料 → BU-02 蒸馏 → BU-11 审核（HITL）→ BU-10 回测 → BU-03 发布 → FS-03 建知识索引。
- **对外接口**：`POST /distillations`（提交作品+人物）；`GET /distillations/{id}`（进度）；`POST /distillations/{id}/approve`。
- **实现要点**：异步长任务（FS-02 + FS-07）；进度与中间产物可视化；回测不达标自动回到蒸馏步。

### IS-02 单人互动服务（1:1 Interaction）

- **编排**：用户消息 → BU-04 人物运行时（感知+记忆+生成）→ BU-05 守卫 → FS-10 安全 → 返回四元组 + 记忆/关系更新。
- **对外接口**：`POST /chat/{character_id}`（流式）；`GET /chat/{session_id}/history`。
- **实现要点**：这是"读者与单个人物对话"用例；支持角色长期记忆（跨会话）。

### IS-03 故事演绎服务（Story Improvisation）

- **编排**：实现"导演 → 调度 → 多人物响应 → 守卫 → 世界状态更新 → 节拍推进"主循环。
- **对外接口**：`POST /stories`（设定目标+出场人物）；`POST /stories/{id}/step`（推进/用户介入）；`GET /stories/{id}/replay`。
- **依赖**：BU-06/07/08（导演、世界、节拍）、BU-04/05（人物、守卫）、BU-09（渲染）、BU-12（故事背景）、IS-04（参与模式）、IS-06（实时流）。
- **实现要点**：主循环状态机落在 FS-02；每次"step"产出可回放的增量事件；支持断点续演。
- **章节推进**：`chapters()` 给出回目清单与状态；`advance_to_next_chapter()` 一直演到下一章；`panels()` 给出每位人物的方法论与当前状态。
- **公平线索**：`evidence_policy=shared` 时（本格推理），所有在场者看到**完全相同**的线索集合与细节描述（`Perception.visible_clue_details`），差别只在各自的方法论与结论。

### IS-08 故事背景目录服务（Scenario Catalog）

- **职责**：把 BU-12 的案卷库适配成表现层可直接用的纯数据（含章节预览、建议阵容、线索政策）。
- **对外接口**：`list_all() -> list[dict]`；`get(scenario_id) -> dict | None`。
- **依赖**：BU-12（案卷库）、BU-08（章节骨架，用于章节预览）。
- **实现要点**：**不复制章节内容**——案卷只引用 `beat_template` id，章节正文仍只有 BU-08 一处真相源。

### IS-09 人物档案服务（Character Profile）

- **职责**：把 BU-03 的人物卡整形成**给人看**的两段式视图。
- **对外接口**：`list_profiles() -> list[dict]`（人物提取）；`profile(id) -> dict`（人物档案）；`works_detail(id) -> dict`（著作详情）。
- **依赖**：BU-03（人物卡仓储）。
- **实现要点**：
  - 人物卡是**给模型看的**结构（特质带 evidence、知识带边界），界面要的是**给人看的**结构（简历、成就、年代）。这层翻译既不属于 BU，也不该写进 web。
  - **只换视角，不造新数据**：所有字段均来自同一张 `CharacterCard`。
  - 「生活年代」从时间线抽确切年份；无年份则退回阶段描述，**不臆造**。
  - 人物提取卡片给出：性格 / 背景 / 重大的人生事件 / 重大的成就 / 来自哪些作品——让人一眼认出这是谁。
  - 著作详情回答「证据在原著哪里」：来源作品、原文引用及其出处、知识领域与证据、硬约束。

### IS-10 人物入库服务（Character Ingestion）

- **职责**：编排「添加人物 → 录入作品 → RAG 抽取 → 发布为人物卡 → 删除」的全程。
- **对外接口**：`list_characters()`；`create_character()`；`add_work()`；`extract()`；`publish()`；`delete_character()`；`detail()`；`resolve_character()`。
- **依赖**：BU-13（人物库领域逻辑）、BU-03（发布时写回人物卡）。
- **实现要点**：
  - **入库是草稿区，发布才是真相源**——BU-03 的人物卡发布即冻结，直接手写一张卡进去等于绕过证据链。手工录入的人物先停在库里（draft），经 RAG 抽取拿到带原文依据的事实后才编译成人设卡。
  - 列表把「已发布的人物卡」与「库里的草稿条目」合成一张**统一精简列表**（名称 / 角色 / 国家 / 来自作品 / 状态）。
  - 删除是级联的：条目 → 作品 → 分块 → 抽取事实 → 已发布的人物卡。

### IS-04 参与模式服务（Participation Modes）

- **职责**：管理四种用户模式（观察/扮演/导演/混合），并把用户输入路由为不同形态：观察者→旁白/提问；扮演者→其角色输入；导演→导演指令。
- **对外接口**：`set_mode(session, mode)`；`route_input(session, input) -> routed_event`。
- **实现要点**：扮演模式下，用户输入进入该角色的"感知"，其余角色由 AI 补全；导演模式下用户指令优先于 BU-06 默认决策。

### IS-05 API 网关 / BFF（Backend for Frontend）

- **职责**：对外统一 REST/Stream 接口、鉴权（FS-08）、限流、聚合前端所需数据、版本管理。
- **实现要点**：面向前端（聊天/故事回放/审核台）做数据整形，避免前端直连多服务。

### IS-06 实时流服务（Real-time Stream）

- **职责**：把对白、行动、内心独白、场景更新实时推给前端（WebSocket/SSE）。
- **依赖**：FS-07 事件总线。
- **实现要点**：订阅 BU-04/BU-06/BU-07 发布的事件；支持按会话/故事过滤。

### IS-07 会话编排服务（Session Orchestration）

- **职责**：把 IS-02/IS-03/IS-04 组合成一个连续会话生命周期：开新对话、切换模式、恢复故事、结束并导出。
- **实现要点**：维护"用户 → 会话 → （单人物 or 故事）"的绑定关系，与 FS-08 会话存储协同。

---

## 6. 模块间调用关系与关键数据流

### 6.1 蒸馏流水线（IS-01）

```
用户 ─> IS-01 ─> BU-01(导入/切分/标注) ─> FS-03(建语料索引)
                  └─> BU-02(蒸馏) ──FS-03(证据检索)──FS-06(结构化抽取)─> 人物卡草稿
                        └─> BU-11(人工审核, HITL) ──FS-02(暂停/恢复)
                              └─> BU-10(回测校验) ──不达标→回 BU-02
                                    └─> BU-03(发布人物卡) ─> FS-03(建人物知识索引)
```

### 6.2 单人互动（IS-02）

```
用户消息 ─> IS-02
            ├─> FS-08(鉴权/会话)
            ├─> BU-04: BU-03(读人物卡) + FS-05(装配记忆) + FS-03(知识检索)
            │           └─> FS-06(结构化生成) ─> CharacterOutput(四元组)
            ├─> BU-05(一致性守卫) ──违规→重写──> 回 BU-04
            ├─> FS-10(内容安全)
            └─> FS-05(记忆/关系更新) ─> IS-06(流式推送)
```

### 6.3 故事演绎主循环（IS-03）

```
IS-03: 初始化 BU-07(World State) + BU-08(Beats) + 出场人物(BU-03)
  循环：
    BU-06(导演) ──FS-06──> 场景更新 + 调度指令(谁行动) + 节拍引导
    BU-04(被调度人物) ──BU-07.perceive(感知过滤)──> 对白/行动/内心
    BU-05(守卫) ──> 通过则 BU-07.apply(行动/事件) 写回世界状态
    BU-06(导演仲裁行动结果) ──> BU-08(节拍推进判断)
    FS-05(记忆更新) ─> FS-07(发布事件) ─> IS-06(实时流) ─> BU-09(可回放日志)
  结束：BU-09(渲染/导出剧本)
```

---

## 7. 关键接口与数据契约（示例）

> 完整 schema 见 design.md 第 2 节，此处只列模块间契约摘要。

| 接口 | 方向 | 契约 |
|---|---|---|
| `BU-04.respond` | 输入 | `(character_id, perception, pending_event='', extra_context=None, use_card=True)` |
| `BU-04.respond` | 输出 | `CharacterOutput{inner_thought, dialogue, action, emotion, memory_updates, knowledge_needed}` |
| `BU-05.check` | 输入 | `(character_id, output, context='')` |
| `BU-05.check` | 输出 | `OOCVerdict{ooc, severity, violated_dimension, reason, suggested_fix}` |
| `BU-06.step` | 输入 | `(state, beat_template='default', allow_canon_deviation=True, user_input=None)` |
| `BU-06.step` | 输出 | `DirectorDecision{scene_update, dispatch[], dispatch_intents{}, beat_guidance, beat_completed, next_beat_hint, arbitration[], notes}` |
| `BU-06.arbitrate` | 输入 | `(state, character_id, action, beat_template='default')` |
| `BU-06.arbitrate` | 输出 | `{result, discovered_clue, established_fact, scene_change, notes}` |
| `BU-07.apply` | 输入 | `DomainEvent{type, actor, payload}`（enter/examine/speak/clue_found/…） |
| `BU-07.perceive` | 输出 | `Perception{visible_characters, visible_clues, visible_clue_details, known_facts, scene_description, recent_events}` |
| `BU-07.resolve_name` | 输入/输出 | `(name, state=None) → character_id`（模型填人物名时归一化，避免幽灵人物状态） |

> `use_card=False` 是**对照组模式**：只给姓名、别名、出自作品，不注入人物卡细节。
> 这是评测对照实验的唯一变量开关，生产路径恒为 `True`。

**人物状态**（`WorldState.character_states`，BU-07 从事件流自动维护，
是导演调度的依据）：

```python
class CharacterState(BaseModel):
    character_id: str
    location: str | None         # 当前位置
    emotion: str | None          # 最近一次情绪
    current_intent: str | None   # 导演赋予的本轮意图
    personal_goal: str | None    # 私人目标（来自动机）
    known_clue_ids: list[str]    # 手上掌握的线索
    spoken_turns: int
    last_line: str | None
    latest_thought: str | None   # 最近一次内心推演
    hypotheses: list[str]        # 该角色自己的推断（各家独立，不互通）
    relations: dict[str, str]
```

**领域事件示例**（贯穿 FS-07，用于实时流与回放）：

```jsonc
{"type": "character.spoke", "story_id": "s1", "actor": "holmes",
 "payload": {"dialogue": "…", "inner_thought": "…", "emotion": "亢奋"}}
{"type": "clue.found",    "story_id": "s1", "actor": "poirot",
 "payload": {"clue_id": "clue_1", "known_to": ["poirot"]}}
{"type": "scene.updated", "story_id": "s1", "payload": {"place": "餐车"}}
```

---

## 8. 非功能性设计

| 维度 | 设计 |
|---|---|
| **可扩展** | BU-02（蒸馏）、BU-04（运行时）为计算密集，可独立扩容；故事演绎按 story_id 分片。 |
| **可用性** | 模型调用经 FS-01 失败重试/降级；状态经 FS-04 持久化，支持断点续演；checkpoint 保证崩溃恢复。 |
| **性能** | 实时对白目标 P95 < 3s（流式首 token < 1s）；记忆/知识检索 P95 < 300ms；蒸馏离线批处理不占在线资源。 |
| **一致性** | BU-07 事实库防矛盾；导演仲裁保证因果；BU-05 保证人物一致性。 |
| **安全** | FS-10 内容安全 + FS-08 鉴权 + 版权元数据（BU-01）贯穿；敏感操作留审计（FS-09）。 |
| **成本** | FS-01 统一计量；蒸馏用便宜模型、运行时用强模型；记忆检索控制 token。 |
| **可观测** | 每次 LLM 调用带 trace；对白/行动带 trace_id 可回放审计；一致性分数入指标。 |

---

## 9. 部署视图

```
Phase 0–2（模块化单体，推荐起点）—— 当前形态
  单进程：Python + FastAPI
  ├─ core/fs/            # FS-01..FS-11（每个模块一个 folder）
  │                     #   <模块>_base.py 契约层 / <模块>.py 默认实现层
  ├─ core/bu/            # BU-01..BU-11（同上）
  ├─ core/integration/   # IS-01..IS-12（用例编排层）
  └─ 外部：PostgreSQL + pgvector/Qdrant + Redis(队列/总线) + 对象存储

  app/container.py 是唯一的组合根；所有 impl → contract 的装配都在这里完成。
  换存储/换检索/换观测后端时，只改 container.py，业务代码零改动。

Phase 3+（按需拆分，候选微服务）
  ├─ distillation-svc   (IS-01 + BU-01/02/11/10)
  ├─ runtime-svc        (IS-02 + BU-03/04/05)
  ├─ story-svc          (IS-03 + BU-06/07/08/09)
  ├─ gateway-svc        (IS-05/06/07 + FS-08)
  └─ foundation-svc     (FS-*，可共享或各自内嵌)
```

拆分判据：只有当“蒸馏批处理”与“在线互动”的扩容节奏/故障隔离需求冲突时，才拆；
否则维持模块化单体。

> 注意：FS/BU 已在**代码层**按能力切开（每个模块自带契约层与实现层），
> 因此 Phase 3 的“拆微服务”不再需要重写业务代码——只需把 `impl` 换成
> RPC 代理并调整组合根。这是当前分层设计的主要收益。

---

## 10. 实施建议（映射到模块）

| 阶段 | 目标 | 涉及模块 | 状态 |
|---|---|---|---|
| **Phase 0 · MVP** | 单人物蒸馏 + 单人对话 | FS-01/03/04/05/06/07 + BU-01/02/03/04 + IS-01/02/05 | ✅ 已完成 |
| **Phase 1 · 双人互动** | 两个人物同场景互动 | + BU-05/06/07 + IS-03（简化版） | ✅ 已完成 |
| **Phase 2 · 故事演绎** | 半开放完整演绎 | + BU-08/09 + IS-04/06/07 | ✅ 已完成 |
| **Phase 3 · 强化** | 一致性、RAG、审核台 | + BU-10/11 + FS-08/09/10/11 完善 | ✅ 已完成（评测体系含对照组实验） |
| **Phase 4 · 产品化** | 多端、语音、创作工具 | 全量 + 前端产品化 | ⬜ 进行中 |

**已跑通的端到端 Demo**：福尔摩斯 + 波罗，`IS-01 蒸馏 → IS-02 单人互动 → IS-03 故事演绎`，
离线 Mock 与真实模型（DeepSeek-chat）均可运行。
