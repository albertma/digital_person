# 真实模型接入指南

> 配套文档：《[代码骨架说明](./code-skeleton.md)》
> 本文档说明如何把系统接到真实 LLM，以及真实模型下暴露的问题与修复。
> Web UI 的「模型配置」Tab 以表格形式展示了 MiniMax / 智谱 GLM
> 两套 API 的环境变量名、默认地址与模型名——**不在页面收密钥**，
> 配置方式和这里完全一致。

---

## 1. 快速开始

```bash
pip install -e ".[dev]"

# 自动探测环境变量中的 API Key
export DEEPSEEK_API_KEY=sk-xxx    # 或 ANTHROPIC_API_KEY / MINIMAX_API_KEY / OPENAI_API_KEY / LLM_API_KEY
digital-person chat  --character holmes_canon_v1
digital-person story --characters holmes_canon_v1,poirot_canon_v1 --steps 4
digital-person distill --work 血字的研究 --character 福尔摩斯 --text "原文..." --output card.json
digital-person cards
digital-person eval  --character holmes_canon_v1
```

生产入口（CLI / Web / Demo）未配置 Key 时会**直接报错**，
不再静默回退到 Mock，也不会用示例人物卡覆盖数据库。
Mock 只保留在测试中；离线评测用 `benchmark --offline` 显式装载示例卡。
`.env` 查找位置：当前目录、源码项目根、打包可执行文件所在目录，
以及 `~/.digital_person/.env`。**Electron 打包版请用最后一项**——
它的当前目录不是项目根。

---

## 2. Provider 架构

```
app/providers/
├── openai_compat.py     # OpenAI 兼容协议 → DeepSeek / MiniMax / 智谱 GLM / Qwen / Kimi / vLLM / Ollama
└── anthropic_provider.py # Anthropic 原生 /v1/messages → Claude
```

两者都**不依赖厂商 SDK**，直接用 `httpx` 调 HTTP，避免 SDK 依赖与版本漂移。

实现 `LLMProvider` 协议即可接入任意模型：

```python
from digital_person.core.fs.llm_gateway import LLMProvider, LLMRequest, LLMResponse

class MyProvider:
    name = "my-model"

    async def generate(self, request: LLMRequest) -> LLMResponse:
        return LLMResponse(
            text="...",
            model=request.model,
            prompt_tokens=0,
            completion_tokens=0,
            latency_ms=0,
            cost_usd=0.0,
        )
```

然后注入：

```python
from digital_person.app.container import build_application
app = build_application(providers={"my-model": MyProvider()})
```

---

## 3. 配置来源与优先级

`detect_model_settings()` 的探测顺序：

| 优先级 | 来源 | Provider |
|---|---|---|
| 1 | `ANTHROPIC_API_KEY` | AnthropicProvider（Claude） |
| 2 | `DEEPSEEK_API_KEY` | OpenAICompatProvider |
| 3 | `MINIMAX_API_KEY`（或 `MINIMAX_CN_API_KEY`） | OpenAICompatProvider（MiniMax） |
| 4 | `ZHIPU_API_KEY` / `GLM_API_KEY` | OpenAICompatProvider（智谱） |
| 5 | `OPENAI_API_KEY` / `LLM_API_KEY` + `*_BASE_URL` | OpenAICompatProvider |
| 6 | 无 | MockProvider（离线） |

命令行 `--model / --base-url / --api-key` 优先级最高。另外两个控制开关：

- **`LLM_PROVIDER`**：多把钥匙共存时强制指定一家（如 `LLM_PROVIDER=minimax`），
  把它提到探测顺序最前面；
- **`.env` 文件**：项目根目录的 `.env` 会自动加载（只填缺失变量，见 §4.9.1）。

模型名可用 `DEEPSEEK_MODEL` / `MINIMAX_MODEL` / `ANTHROPIC_MODEL` / `LLM_MODEL` 覆盖，默认：

- DeepSeek → `deepseek-chat`
- MiniMax → `MiniMax-M4`
- Claude → `claude-sonnet-4-5`

成本计量内置常见模型价格表（`openai_compat.PRICING`），未知模型按 0 计。

---

## 4. 真实模型下的关键适配

以下问题**只在接真实模型后才暴露**，均已修复并有回归测试锁定。

### 4.1 OpenAI 兼容的 `json_object` 要求 prompt 含 "json"

DeepSeek（及部分兼容服务）在 `response_format={"type":"json_object"}` 时会校验提示词中是否出现 "json" 字样，否则返回 400。

**修复**：`OpenAICompatProvider._ensure_json_hint()` —— 若整段对话都未提及 json，自动在最后一条 user 消息后追加「请使用 JSON 格式输出。」

### 4.2 模型会省略可选字段 → 人物退化成"只会说话"

`CharacterOutput` 原本允许 `inner_thought / action / emotion` 为空，真实模型常常只填 `dialogue`，导致人物没有内心、没有行动。

**修复**：为 `CharacterOutput` 增加 `model_validator`，要求这三个字段非空；`FS-06 结构化输出服务` 会捕获校验错误并带错误反馈重试一次；重试仍失败时 `BU-04` 降级为可用的最小输出，**不中断故事**。

```python
@model_validator(mode="after")
def _require_core_fields(self): ...
```

### 4.3 `known_to` 被拆成字符

模型返回 `"known_to": "holmes_canon_v1"`（字符串）时，`list(...)` 会拆成 `['h','o','l',...]`，导致线索对所有人可见。

**修复**：`world_state._as_name_list()` 统一归一化。

### 4.4 导演只调度一人 → 其他角色全程失声

真实模型常把 `dispatch` 填成一个人名。

**修复**：`IS-03` 的 `_silent_characters()` —— 若某在场角色在最近 3 轮未发言且本轮未被调度，自动补入本轮。

### 4.5 一致性守卫把「场景内所见」误判为知识越界

守卫曾判定"福尔摩斯推理东方快车的车厢构造"违反其知识边界——但那是他**亲眼所见**的场景细节。

**修复**：守卫 prompt 明确区分「世界观外的知识」与「场景内可观察信息」。

### 4.6 守卫把「跨作品同框」误判为 OOC（最关键）

人物卡原本有硬约束「不与福尔摩斯共享彼此作品中的信息」，导致同框必然被判违规——而**跨作品同框正是本产品的核心功能**。

**修复（架构性）**：把约束分为两类——

| 字段 | 语义 | 混合故事中 |
|---|---|---|
| `hard_constraints` | 绝对约束（不用现代科技、保持仪态…） | 始终生效 |
| `cross_work_constraints` | 跨作品隔离约束 | 默认**不生效**（已授权同框） |

配套：
- `PersonaRenderer.render(card, include_cross_work=False)` 默认不渲染跨作品约束
- 守卫 prompt 增加「当前场景已由故事授权，同框与共查不构成越界」
- Persona prompt 增加「你与在场其他人物同框是既定事实，不要因此惊讶或质疑其存在」

### 4.7 模型输出的「字段形状」不稳定 → 故事进程被校验打死

跑长故事（九章全本）时暴露的系列问题：**LLM 对 schema 的遵循是概率性的**，
同一个字段在不同轮次会返回不同形状。

| 字段 | 模型实际返回 | 后果 |
|---|---|---|
| `DirectorDecision.arbitration` | `["列车员由导演控制…"]`（字符串列表） | `pydantic` 校验失败，进程崩溃 |
| `DirectorDecision.dispatch` | `"福尔摩斯、波洛"`（逗号串） | 同上 |
| `DirectorDecision.dispatch_intents` | `[{"character_id": …, "intent": …}]`（对象列表） | 同上 |
| `DirectorDecision.beat_completed` | `"true"`（字符串布尔） | 同上 |
| `DirectorDecision.scene_update` | `"雪更大了"`（字符串） | 同上 |
| 事实 / 线索 / 台词的 `text` `desc` `dialogue` | `{"fact_id": …, "text": …}`（对象） | `Fact(text=…)` 校验失败，进程崩溃 |
| 人物卡的 `worldview.values` | `[{"value": "…"}]`（对象列表） | `CharacterCard` 校验失败，蒸馏流程中断 |

**修复（分层）**：

1. **契约层宽容归一**：`contracts/output.py` 为 `DirectorDecision` 的每个字段加
   `field_validator(mode="before")`，把字符串列表、对象列表、字符串布尔统一成契约形状。
2. **世界状态层文本抽取**：`world_state._as_text()` 把 dict 形态的
   `text` / `desc` / `dialogue` 抽出为字符串。
3. **渲染层文本抽取**：`story_renderer._as_text()` 同上，避免剧本渲染出 `{'content': …}`。
   人物卡契约层同样有宽容归一（`contracts/character.py` 的 `_as_text` / `_as_texts`）。
4. **导演降级兜底**：导演决策彻底失败时不再让异常冒泡，而是降级为
   「在场人物依次行动」的兜底决策，故事必须继续推进。
5. **失败样本落盘**：FS-06 在校验失败时把原始 JSON 写到
   `$TMPDIR/dp_structured_failures_<Model>_<ts>.json`，便于事后分析。

> 教训：**严格 schema 校验对"一次性问答"是优点，对"长链路故事"是致命伤**。
> 故事引擎必须在每一层都假设「上游数据形状不可信」。

---

## 4.8 思考型模型（GLM-5.3 / DeepSeek-reasoner）

**思考型模型不是「更聪明的普通模型」，它有自己的一套坑。**
在《东方快车谋杀案》（13.4 万字）上跑深度扫描时全部踩了一遍。

### 4.8.1 思维链默认要关掉

GLM-5.3 默认先生成思维链。同一批 8000 字抽取任务：

| 方案 | 耗时 | completion token | 事件数 | finish_reason |
|---|---|---|---|---|
| 思考链开 | **441 s** | **48732** | — | stop |
| **思考链关** | **24 s** | 2951 | **34** | stop ✅ |
| 思考链开 + `max_tokens=8000` | 83 s | 8000 | **0** | **length** ❌ |

第三行最危险：token 预算被推理链吃光，**正文一个字没输出**。
而它的表象是「这个维度 0 条」——和「书里真没有」长得一模一样。

所以 `OpenAICompatProvider` 默认 `thinking="disabled"`，
单次调用可以用 `metadata["thinking"]` 覆盖。

> **GLM-5.x 例外**：该模型「始终思考」，不支持关闭。
> 下发 `{"type":"disabled"}` 会被 API 以 400（code 1210）拒绝：
> 「请使用 low、high 或 max」。智谱分支固定用 `thinking="low"`，
> `OpenAICompatProvider` 支持 `low / high / max` 三档。

### 4.8.2 超时太短会引发重试雪崩

默认 120 秒超时对思考型模型不够。请求在客户端超时后**仍在服务端跑**，
重试立刻撞上并发额度限制（429），越滚越死。

实测：第一次全量扫描 2757 秒、事件 0 条、32 章全部失败，
错误全是 `HTTP 429 您的账户已达到速率限制`。

修法三件套：

| 措施 | 之前 | 之后 |
|---|---|---|
| 客户端超时 | 120 s | **300 s** |
| 429 退避 | 0.5 / 1 / 2 s | **5 / 10 / 20 / 30 s**，并尊重 `Retry-After` |
| 思维链 | 默认开 | 默认关 |

修好后同一本书：**932 秒**、32/32 章摘要、0 失败、8 个维度全部有产出。

### 4.8.3 base_url 的版本段各家不同

OpenAI 是 `/v1`，智谱 BigModel 是 `/paas/v4`（coding 通道是 `/api/coding/paas/v4`）。
拼错的表现是 404，而错误信息完全看不出是路径问题。

`OpenAICompatProvider._endpoint()` 自动识别：base_url 以 `/vN` 结尾就直接接路径，
否则按 OpenAI 标准补 `/v1`。

### 4.8.4 配置

```bash
# 环境变量
export ZHIPU_API_KEY=...
export ZHIPU_BASE_URL=https://open.bigmodel.cn/api/paas/v4
export ZHIPU_MODEL=glm-5.3

# 或显式覆盖（优先级最高）
digital-person --model glm-5.3 \
  --base-url https://open.bigmodel.cn/api/paas/v4 \
  --api-key "$KEY" library scan poirot_canon_v1
```

> 注意：`DEEPSEEK_API_KEY` 的探测顺序在 `ZHIPU_API_KEY` 之前。
> 两个都设了的话，要么 unset 掉 DeepSeek，要么用显式参数。

---

## 4.9 MiniMax（M2 / M3 / M4）

MiniMax 走 OpenAI 兼容协议，接入时踩到四个**这家特有**的坑。

### 4.9.1 环境变量与 `.env`

```bash
export MINIMAX_API_KEY=...                # 或国内站别名 MINIMAX_CN_API_KEY
export MINIMAX_BASE_URL=https://api.minimaxi.com/v1
export MINIMAX_MODEL=MiniMax-M4           # 或 M2.7 / M3
```

不想污染环境变量时，把这几行写进**项目根目录的 `.env`**——
`detect_model_settings()` 启动时会自动读取（自实现，零依赖）：

```bash
# .env（已在 .gitignore 中，不会进版本库）
MINIMAX_API_KEY=sk-...
MINIMAX_BASE_URL=https://api.minimaxi.com/v1
MINIMAX_MODEL=MiniMax-M4
LLM_PROVIDER=minimax
```

加载规则：

- 只填**缺失**的变量，环境变量永远优先于 `.env`；
- 每个进程只加载一次；
- `DIGITAL_PERSON_NO_DOTENV=1` 可完全禁用（测试用）；
- 候选位置：当前目录 → 仓库根（在子目录里跑也能找到）。

### 4.9.2 base_url 自带版本段

`https://api.minimaxi.com/v1` 已经以 `/v1` 结尾，
`OpenAICompatProvider._endpoint()` 会直接接 `/chat/completions`，不会拼成 `/v1/v1/...`。

### 4.9.3 `thinking` 字段不能发

`thinking={"type": ...}` 是智谱 GLM 的参数，MiniMax 不认这个键。
MiniMax 分支的 `thinking` 配置为 `"auto"`——含义是**不下发**，交给服务端自己决定。

### 4.9.4 多把钥匙共存：`LLM_PROVIDER`

开发机上经常同时配着 DeepSeek 和 MiniMax 的 Key。
默认探测顺序是 Anthropic → DeepSeek → **MiniMax** → 智谱 → 通用 OpenAI 兼容，
DeepSeek 会先命中。两种解法：

```bash
export LLM_PROVIDER=minimax     # 把 MiniMax 提到探测顺序最前面
# 或者命令行显式指：
digital-person --base-url https://api.minimaxi.com/v1 --api-key "$KEY" chat --character holmes_canon_v1
```

显式传入的 `base_url` 里含 `minimax` 时，`_explicit_vendor()` 会直接认出
是 MiniMax 分支，其他家的环境变量抢不走。

### 4.9.5 M4 是推理型模型：慢但能出结果

M4 每次都会先生成思维链（返回体里有独立的 `reasoning_content` 字段）。实测：

| 任务 | 耗时 | reasoning token | 正式输出 |
|---|---|---|---|
| 单轮对话（人物四元组） | 2~12 s | 少量 | 完整 |
| 人物卡蒸馏（带完整 schema 提示） | 154~233 s | ~11000 | ~3600 字符，校验通过 |

蒸馏这类重任务需要两三分钟。**不要**为此把 `max_tokens` 调小：
思维链先吃 token，调小会重演「finish_reason=length、正文为空」的老问题（见 4.8.1）。

### 4.9.6 配额窗口（429「Token Plan 用量上限」）要快速失败

连续跑两次蒸馏后撞到：

```
HTTP 429: {"message":"已达到 Token Plan 用量上限：请升级 Token Plan 套餐或购买积分 (2056)"}
```

实测它**几分钟内会自己恢复**（分钟级窗口，不是永久封顶），但旧重试逻辑把它当瞬时限流：
Provider 退避 3 轮（5/10/20 秒）+ 网关再重试 3 轮，用户等一分多钟才看到真实原因。

**修复**：新增 `PermanentLLMError`（契约层，`llm_gateway_base`）——
401/402/403、配额类 429、模型下架 404 都归入此类，Provider 与网关见到它**直接上抛**，不退避。普通 429 与 5xx 仍走退避重试。回归测试见 `tests/test_permanent_llm_error.py`（桩服务器回放，不烧额度）。

### 4.9.7 实测输出质量

同一段小片段蒸馏：证据覆盖率 1.0，性格归纳明确标注「仅限这一片段」——
模型自己会区分「有证据的判断」与「推断」，没有幻觉。单轮对话示例见 §5。

---

## 5. 真实模型下的实测效果（DeepSeek-chat）

**单人对白**（福尔摩斯 ↔ 读者）：

> **福尔摩斯**：（把十指相抵成尖塔，沉默片刻）我亲爱的朋友，请注意你问的是『我怎么看』——这恰恰是最危险的一种提问方式。波洛先生的结论若真成立，必有支撑它的物证：雪地上有无脚印，车厢两端门闩的状态，死者衣袋里那件不该出现的东西……没有数据，任何『看法』都只是漂亮的空话。
>
> **内心**：波洛。那个比利时人。他惯于坐在扶手椅里，靠对人性的揣度织出结论。而我从不揣度——我只看痕迹。……我此刻并不掌握那节车厢的任何物证，贸然表态便是臆测，而臆测是我最厌恶的懒惰。

> 内心独白自动呈现了 `intellect.reasoning_style`（物证演绎）与对波洛方法论的对照，说明人物卡确实在驱动输出。

**双人演绎**：福尔摩斯与波罗就一枚停在 11:47 的怀表展开正面冲突——

- 福尔摩斯：裂纹从中心发散、表冠完好 ⇒ 正面精准敲击 ⇒ **伪造时间**
- 波洛：裂纹走向说明竖着撞上硬角 ⇒ 撞击角度经过计算 ⇒ **精确记录时间**
- 波洛：「这就像园丁剪枝，剪口越整齐，越说明他清楚自己在做什么。」
- 福尔摩斯：「这不过是 elementary。」

双方微动作（十指相抵成尖塔 / 小指轻捋胡子 / 修剪整齐的指甲轻叩桌面）、称呼（我亲爱的波洛 / 我的朋友）、推理路径均严格来自各自人物卡。

**关键结论**：这个「怀表」线索在原作中并不存在 —— 它由两位侦探各自的性格与世界观在互动中**涌现**出来，正是本产品想要的新故事。

---

## 6. 成本参考

| 场景 | 调用次数 | 成本（deepseek-chat） |
|---|---|---|
| 单次对话 | 1（+守卫 1） | ≈ $0.001 |
| 一轮故事 | 1 导演 + 2 人物 + 2 仲裁 + 2 守卫 ≈ 7 | ≈ $0.002 |
| 3 轮故事 | ≈ 21 | ≈ $0.008 |

优化空间：
- 守卫可用更便宜的模型（当前与主模型同档）
- `inner_thought` 对观众不可见时可关闭，省一次生成
- 长故事可用摘要压缩 `memory_updates`

---

## 7. 测试

```bash
pytest -q          # 678 passed（全部离线，不消耗 API 额度）
```

离线测试里与真实模型相关的是：

- `tests/test_real_model.py` —— provider 探测顺序 / `.env` 加载 / 多钥匙共存
- `tests/test_permanent_llm_error.py` —— 配额类 429 / 402 / 404 快速失败
  （桩 HTTP 服务器回放真实响应体，不烧额度）

真实模型的联调建议手动跑（会消耗额度）：

```bash
pytest -m real --real-model -v
```

> 当前仓库尚未加入 `real` 标记的测试；可按需编写 `tests/test_live.py`，
> 用 `build_real_application()` 装配并跳过无 Key 的环境。
