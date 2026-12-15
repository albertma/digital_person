"""从环境变量装配真实模型的应用实例。

支持：
  - DEEPSEEK_API_KEY / DEEPSEEK_BASE_URL   （OpenAI 兼容）
  - MINIMAX_API_KEY / MINIMAX_BASE_URL       （OpenAI 兼容）
  - OPENAI_API_KEY / OPENAI_BASE_URL
  - ANTHROPIC_API_KEY / ANTHROPIC_BASE_URL
  - 通用：LLM_BASE_URL / LLM_API_KEY / LLM_MODEL（任何 OpenAI 兼容服务）

也可用 `digital_person.cli --model ... --base-url ... --api-key ...` 覆盖。

**多把钥匙同时存在时**（开发机常常如此），用 `LLM_PROVIDER` 显式指定用哪一家：
`LLM_PROVIDER=minimax` / `deepseek` / `anthropic` / `zhipu` / `openai-compat`。
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path

from digital_person.app.container import Application, build_application
from digital_person.app.providers.anthropic_provider import AnthropicProvider
from digital_person.app.providers.openai_compat import OpenAICompatProvider
from digital_person.core.fs.feature_flags import AppConfig
from digital_person.eval.runner import BenchmarkRunner


@dataclass
class ModelSettings:
    provider_name: str
    api_key: str
    base_url: str
    model: str
    #: 单次请求超时（秒）。
    #:
    #: 默认给到 300 秒：思考型模型（GLM-5.3、DeepSeek-reasoner）
    #: 在长抽取任务上实测能跑到 400 秒以上，
    #: 超时太短会触发「超时→重试→撞限流」的雪崩。
    timeout: float = 300.0
    #: 单次请求的重试次数。
    max_retries: int = 3
    #: 思考型模型的思维链开关（``disabled`` / ``enabled`` / ``auto``）。
    #:
    #: 默认关掉——见 ``providers/openai_compat.py`` 的模块文档。
    thinking: str = "disabled"
    #: 输出 token 上限（None 表示不限）。
    max_tokens: int | None = 16000

    @property
    def is_anthropic(self) -> bool:
        return self.provider_name == "anthropic"


#: 可选的 provider 名（``LLM_PROVIDER`` 环境变量）。
PROVIDER_NAMES = ("anthropic", "deepseek", "minimax", "zhipu", "openai-compat")

#: ``.env`` 是否已加载（每进程一次）。
_DOTENV_LOADED = False


def _dotenv_candidates() -> list[Path]:
    """``.env`` 的候选位置（按优先级）。

    1. 当前工作目录——命令行工具的常规位置；
    2. 仓库根目录（源码安装时的项目根）——在子目录里跑也能用。

    ``.env`` 已在 ``.gitignore`` 里，密钥不会进版本库。
    """
    candidates = [Path.cwd() / ".env"]
    try:
        candidates.append(Path(__file__).resolve().parents[3] / ".env")
    except IndexError:  # pragma: no cover - 安装形态异常时忽略
        pass
    # 打包版（Electron / onefile）的 cwd 通常不是项目根，
    # 源码路径也指向解包临时目录——两处都找不到项目里的 .env。
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / ".env")
    # 跨安装形态都稳定的用户级位置：打包版把 .env 放这里即可。
    candidates.append(Path.home() / ".digital_person" / ".env")
    return candidates


def load_dotenv() -> None:
    """把 ``.env`` 读进 ``os.environ``（**不覆盖**已存在的变量）。

    不引第三方依赖：只解析 ``KEY=VALUE``，忽略空行与 ``#`` 注释，
    去掉值两侧的引号。环境变量的优先级永远高于 ``.env``。

    每个进程只加载一次；设 ``DIGITAL_PERSON_NO_DOTENV=1`` 可完全禁用
    （测试用它构造「什么都没配」的干净状态）。
    """
    global _DOTENV_LOADED
    if _DOTENV_LOADED or os.getenv("DIGITAL_PERSON_NO_DOTENV"):
        return
    _DOTENV_LOADED = True
    seen: set[str] = set()
    for path in _dotenv_candidates():
        if path in seen or not path.is_file():
            continue
        seen.add(path)
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            value = value.strip().strip("'\"")
            if key and key not in os.environ:
                os.environ[key] = value


def detect_model_settings(
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
) -> ModelSettings | None:
    """探测可用的模型配置；找不到则返回 None（调用方回退到 Mock）。

    **顺序**：Anthropic → DeepSeek → MiniMax → 智谱 GLM → OpenAI 兼容通用。
    显式传的 ``api_key``/``base_url`` 优先级最高——
    所以命令行的参数不会被环境变量抢走。

    ``LLM_PROVIDER`` 可以把任意一家提到最前面（开发机常同时配好几把钥匙）。
    """
    load_dotenv()
    branches = {
        "anthropic": _detect_anthropic,
        "deepseek": _detect_deepseek,
        "minimax": _detect_minimax,
        "zhipu": _detect_zhipu,
        "openai-compat": _detect_generic,
    }
    forced = (os.getenv("LLM_PROVIDER") or "").strip().lower()
    order = list(PROVIDER_NAMES)
    if forced in branches:
        order.remove(forced)
        order.insert(0, forced)
    elif forced:
        # 写错了就当没写——但要在日志里说一句，否则用户会以为是 bug。
        print(f"[warn] LLM_PROVIDER={forced!r} 不认识，可选：{', '.join(PROVIDER_NAMES)}")

    for name in order:
        settings = branches[name](model, base_url, api_key)
        if settings is not None:
            return settings
    return None


def _explicit_vendor(base_url: str | None) -> str:
    """从**显式传入**的 base_url 里认出是哪一家。

    认出来才知道该跳过哪些分支——否则开发机上同时配着
    DeepSeek 与 MiniMax 时，`--base-url .../minimaxi.com/v1` 会被
    DeepSeek 的环境变量抢走。
    """
    if not base_url:
        return ""
    b = base_url.lower()
    if "anthropic" in b:
        return "anthropic"
    if "minimax" in b:
        return "minimax"
    if "bigmodel" in b or "zhipu" in b:
        return "zhipu"
    if "deepseek" in b:
        return "deepseek"
    return ""


def _detect_anthropic(
    model: str | None, base_url: str | None, api_key: str | None
) -> ModelSettings | None:
    if _explicit_vendor(base_url) not in ("", "anthropic"):
        return None
    key = api_key if base_url and "anthropic" in base_url else os.getenv("ANTHROPIC_API_KEY")
    if not key:
        return None
    return ModelSettings(
        provider_name="anthropic",
        api_key=key,
        base_url=base_url or os.getenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com"),
        model=model or os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-5"),
    )


def _detect_deepseek(
    model: str | None, base_url: str | None, api_key: str | None
) -> ModelSettings | None:
    if _explicit_vendor(base_url) not in ("", "deepseek"):
        return None
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        return None
    return ModelSettings(
        provider_name="deepseek",
        api_key=api_key or key,
        base_url=base_url or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
        model=model or os.getenv("DEEPSEEK_MODEL", "deepseek-chat"),
    )


def _detect_minimax(
    model: str | None, base_url: str | None, api_key: str | None
) -> ModelSettings | None:
    """MiniMax（OpenAI 兼容）。

    两个容易踩的点：

    1. **base_url 自带版本段**：``https://api.minimaxi.com/v1`` 已经含 ``/v1``，
       OpenAICompatProvider 会直接接 ``/chat/completions``，不要再补一层。
    2. **不发 ``thinking`` 字段**：那是智谱 GLM 的参数，
       MiniMax 不认这个键（认了会报 400），所以这里用 ``auto``=「不下发」。
    """
    key = (
        api_key
        if base_url and "minimax" in base_url
        else os.getenv("MINIMAX_API_KEY") or os.getenv("MINIMAX_CN_API_KEY")
    )
    if not key:
        return None
    if _explicit_vendor(base_url) not in ("", "minimax"):
        return None
    return ModelSettings(
        provider_name="minimax",
        api_key=key,
        base_url=base_url
        or os.getenv("MINIMAX_BASE_URL")
        or os.getenv("MINIMAX_CN_BASE_URL")
        or "https://api.minimaxi.com/v1",
        model=model or os.getenv("MINIMAX_MODEL") or "MiniMax-M4",
        thinking="auto",
    )


def _detect_zhipu(
    model: str | None, base_url: str | None, api_key: str | None
) -> ModelSettings | None:
    if _explicit_vendor(base_url) not in ("", "zhipu"):
        return None
    key = os.getenv("ZHIPU_API_KEY") or os.getenv("GLM_API_KEY")
    if not key:
        return None
    return ModelSettings(
        provider_name="zhipu",
        api_key=api_key or key,
        base_url=base_url
        or os.getenv("ZHIPU_BASE_URL")
        or os.getenv("GLM_BASE_URL")
        or "https://open.bigmodel.cn/api/paas/v4",
        model=model or os.getenv("ZHIPU_MODEL") or os.getenv("GLM_MODEL") or "glm-5.3",
        # GLM-5.x 始终思考，禁用思考会被 API 以 400 拒绝（code 1210）
        thinking="low",
    )


def _detect_generic(
    model: str | None, base_url: str | None, api_key: str | None
) -> ModelSettings | None:
    # base_url 明确指向某一家时，交给那家自己的分支处理。
    if _explicit_vendor(base_url):
        return None
    key = api_key or os.getenv("OPENAI_API_KEY") or os.getenv("LLM_API_KEY")
    url = base_url or os.getenv("OPENAI_BASE_URL") or os.getenv("LLM_BASE_URL")
    if not (key and url):
        return None
    return ModelSettings(
        provider_name="openai-compat",
        api_key=key,
        base_url=url,
        model=model or os.getenv("LLM_MODEL", "gpt-4o-mini"),
    )


def build_provider(settings: ModelSettings):
    if settings.is_anthropic:
        return AnthropicProvider(
            name="anthropic",
            api_key=settings.api_key,
            base_url=settings.base_url,
            model=settings.model,
        )
    return OpenAICompatProvider(
        name=settings.provider_name,
        api_key=settings.api_key,
        base_url=settings.base_url,
        model=settings.model,
        timeout=settings.timeout,
        max_retries=settings.max_retries,
        thinking=settings.thinking,
        default_max_tokens=settings.max_tokens,
    )


def build_real_application(
    model: str | None = None,
    base_url: str | None = None,
    api_key: str | None = None,
    config: AppConfig | None = None,
) -> tuple[Application, ModelSettings]:
    """装配使用真实模型的应用。

    生产入口**不回退到 Mock、不灌示例卡**：人物卡唯一来源是数据库。
    示例卡只由 `benchmark --offline` 等显式离线入口调用 `seed_cards()`。
    """
    settings = detect_model_settings(model, base_url, api_key)
    if settings is None:
        raise RuntimeError(
            "未检测到可用的模型 API Key；请设置 MINIMAX_API_KEY / "
            "ZHIPU_API_KEY 等环境变量，或把 .env 放到 "
            "~/.digital_person/.env（打包版）后重试。"
        )
    config = config or AppConfig()
    # 人物库落盘：手工添加的人物与作品必须跨进程存活。
    # 默认写 ~/.digital_person/library.db，可用 DIGITAL_PERSON_DB 覆盖。
    if not config.db_path:
        config.db_path = default_db_path()

    provider = build_provider(settings)
    config.model_quality = settings.model
    config.model_fast = settings.model
    app = build_application(
        providers={settings.model: provider, settings.provider_name: provider},
        config=config,
    )
    return app, settings


def seed_cards(app: Application) -> None:
    """把示例人物卡装入卡库——**仅供离线评测显式调用**。

    生产入口不得调用：它会用 fixture 覆盖数据库里已经编辑过的卡，
    表现就是「合并写入后当时能看到，重启又回到旧内容」。
    """
    from digital_person.app.fixtures import ALL_CARDS

    for card in ALL_CARDS:
        existing = app.cards.get(card.meta.character_id)
        if existing is None:
            app.cards.save(card)
        elif existing.model_dump(mode="json") != card.model_dump(mode="json"):
            app.cards.save(card)


def build_benchmark_runner(
    app: Application,
    offline: bool = False,
    model: str = "",
    mode: str = "card",
) -> BenchmarkRunner:
    """装配评测执行器。

    mode="card"：注入人物卡（正式模式）
    mode="baseline"：只注入身份（对照组）
    """
    return BenchmarkRunner(
        runtime=app.runtime,
        guard=app.guard,
        gateway=app.gateway,
        structured=app.structured,
        offline=offline,
        model=model,
        mode=mode,
    )


def default_db_path() -> str:
    """人物库 SQLite 的默认落盘路径。

    优先读环境变量 ``DIGITAL_PERSON_DB``；
    否则用 ``~/.digital_person/library.db``（用户目录，Electron 打包版也可用）。
    """
    import os
    from pathlib import Path

    env = os.getenv("DIGITAL_PERSON_DB")
    if env:
        return env
    return str(Path.home() / ".digital_person" / "library.db")
