"""真实模型装配（`app/real.py`）的探测逻辑测试。

探测顺序与「多把钥匙同时存在时怎么办」是这套代码里最容易出错的地方，
所以全部用 monkeypatch 钉死。
"""

from __future__ import annotations

from digital_person.app.real import detect_model_settings


def _clear(monkeypatch) -> None:
    """清掉所有模型相关的环境变量，保证每个用例从同一状态出发。"""
    for key in (
        "ANTHROPIC_API_KEY",
        "ANTHROPIC_BASE_URL",
        "ANTHROPIC_MODEL",
        "DEEPSEEK_API_KEY",
        "DEEPSEEK_BASE_URL",
        "DEEPSEEK_MODEL",
        "MINIMAX_API_KEY",
        "MINIMAX_CN_API_KEY",
        "MINIMAX_BASE_URL",
        "MINIMAX_CN_BASE_URL",
        "MINIMAX_MODEL",
        "ZHIPU_API_KEY",
        "GLM_API_KEY",
        "ZHIPU_BASE_URL",
        "GLM_BASE_URL",
        "ZHIPU_MODEL",
        "GLM_MODEL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "LLM_API_KEY",
        "LLM_BASE_URL",
        "LLM_MODEL",
        "LLM_PROVIDER",
    ):
        monkeypatch.delenv(key, raising=False)
    # 关掉 .env 加载——否则本地的 MiniMax 配置会泄漏进「什么都没配」的用例。
    monkeypatch.setenv("DIGITAL_PERSON_NO_DOTENV", "1")
    global _DOTENV_LOADED
    from digital_person.app import real
    real._DOTENV_LOADED = False


def test_detect_minimax_from_env(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-mm")
    monkeypatch.setenv("MINIMAX_BASE_URL", "https://api.minimaxi.com/v1")

    settings = detect_model_settings()
    assert settings is not None
    assert settings.provider_name == "minimax"
    assert settings.api_key == "sk-mm"
    assert settings.base_url == "https://api.minimaxi.com/v1"
    assert settings.model == "MiniMax-M4"


def test_detect_minimax_cn_env_alias(monkeypatch):
    """国内站的变量名是 MINIMAX_CN_*——两个名字都认。"""
    _clear(monkeypatch)
    monkeypatch.setenv("MINIMAX_CN_API_KEY", "sk-cn")
    monkeypatch.setenv("MINIMAX_CN_BASE_URL", "https://api.minimaxi.com/v1")

    settings = detect_model_settings()
    assert settings is not None
    assert settings.provider_name == "minimax"
    assert settings.api_key == "sk-cn"
    assert settings.base_url == "https://api.minimaxi.com/v1"


def test_minimax_does_not_send_thinking_field(monkeypatch):
    """``thinking`` 是智谱的参数，MiniMax 不认——必须不下发。"""
    _clear(monkeypatch)
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-mm")

    settings = detect_model_settings()
    assert settings is not None
    assert settings.thinking == "auto"


def test_zhipu_uses_low_thinking_level(monkeypatch):
    """GLM-5.x 始终思考：禁用思考会 400（code 1210），必须走 low 档。"""
    _clear(monkeypatch)
    monkeypatch.setenv("ZHIPU_API_KEY", "sk-zp")

    settings = detect_model_settings()
    assert settings is not None
    assert settings.provider_name == "zhipu"
    assert settings.thinking == "low"


def test_llm_provider_env_forces_minimax_over_deepseek(monkeypatch):
    """开发机常同时配好几把钥匙——LLM_PROVIDER 决定用哪一家。"""
    _clear(monkeypatch)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds")
    monkeypatch.setenv("MINIMAX_API_KEY", "sk-mm")
    monkeypatch.setenv("LLM_PROVIDER", "minimax")

    settings = detect_model_settings()
    assert settings is not None
    assert settings.provider_name == "minimax"

    # 不指定时按默认顺序：DeepSeek 在 MiniMax 之前
    monkeypatch.delenv("LLM_PROVIDER")
    settings = detect_model_settings()
    assert settings is not None
    assert settings.provider_name == "deepseek"


def test_explicit_minimax_base_url_and_key_win(monkeypatch):
    """命令行传的 base_url 里带 minimax → 直接走 MiniMax 分支。"""
    _clear(monkeypatch)
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-ds")

    settings = detect_model_settings(
        api_key="sk-explicit", base_url="https://api.minimaxi.com/v1", model="MiniMax-M3"
    )
    assert settings is not None
    assert settings.provider_name == "minimax"
    assert settings.api_key == "sk-explicit"
    assert settings.model == "MiniMax-M3"


def test_no_keys_returns_none(monkeypatch):
    _clear(monkeypatch)
    assert detect_model_settings() is None


def test_dotenv_fills_missing_keys_only(monkeypatch, tmp_path):
    """`.env` 填空缺、不覆盖已有环境变量；优先级永远是 环境变量 > .env。"""
    _clear(monkeypatch)
    import digital_person.app.real as real
    monkeypatch.delenv("DIGITAL_PERSON_NO_DOTENV", raising=False)
    real._DOTENV_LOADED = False
    env_file = tmp_path / ".env"
    env_file.write_text(
        "MINIMAX_API_KEY=sk-from-dotenv\n"
        "MINIMAX_BASE_URL=https://api.minimaxi.com/v1\n"
        "# 注释行\n\n"
        "MINIMAX_MODEL='MiniMax-M3'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(real, "_dotenv_candidates", lambda: [env_file])
    monkeypatch.setenv("MINIMAX_MODEL", "MiniMax-M4")  # 环境变量优先

    s = detect_model_settings()
    assert s is not None
    assert s.provider_name == "minimax"
    assert s.api_key == "sk-from-dotenv"
    assert s.model == "MiniMax-M4"  # 来自环境变量，而不是 .env 的 M3


def test_dotenv_kill_switch(monkeypatch, tmp_path):
    """DIGITAL_PERSON_NO_DOTENV=1 时完全不读 .env。"""
    _clear(monkeypatch)  # 已设 kill switch
    import digital_person.app.real as real
    env_file = tmp_path / ".env"
    env_file.write_text("MINIMAX_API_KEY=sk-should-not-load\n", encoding="utf-8")
    monkeypatch.setattr(real, "_dotenv_candidates", lambda: [env_file])

    assert detect_model_settings() is None
