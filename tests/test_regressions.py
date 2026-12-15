"""真实模型接入后暴露的缺陷的回归测试。"""

from __future__ import annotations

import pytest
from pathlib import Path

from digital_person.app.fixtures import ALL_CARDS, HOLMES, POIROT
from digital_person.app.providers.openai_compat import OpenAICompatProvider
from digital_person.core.bu.runtime import PersonaRenderer
from digital_person.core.bu.world_state import _as_name_list
from digital_person.contracts.events import DomainEvent, EventType
from digital_person.contracts.world import Clue, Scene


# ── known_to 被字符串拆成字符 ────────────────────────
def test_as_name_list_handles_plain_string():
    assert _as_name_list("holmes_canon_v1") == ["holmes_canon_v1"]
    assert _as_name_list(["a", "b"]) == ["a", "b"]
    assert _as_name_list(None) == []
    assert _as_name_list("") == []


def test_clue_known_to_is_not_split_into_characters(app):
    state = app.world.create("s_str", Scene(place="餐车", time="午夜"))
    app.world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            story_id="s_str",
            actor="holmes_canon_v1",
            payload={"clue_id": "c1", "desc": "怀表", "known_to": "holmes_canon_v1"},
        ),
    )
    clue = app.world.require("s_str").clues[0]
    assert clue.known_to == ["holmes_canon_v1"]
    assert all(len(k) > 1 for k in clue.known_to)


def test_duplicate_clue_id_is_normalized(app):
    state = app.world.create("s_dup", Scene(place="餐车", time="午夜"))
    for cid in ("clue_001", "CLUE_001"):
        app.world.apply(
            state,
            DomainEvent(
                type=EventType.CLUE_FOUND,
                story_id="s_dup",
                actor="holmes_canon_v1",
                payload={"clue_id": cid, "desc": "x", "known_to": ["holmes_canon_v1"]},
            ),
        )
    clues = app.world.require("s_dup").clues
    assert len(clues) == 1
    assert clues[0].known_to == ["holmes_canon_v1"]


# ── 跨作品隔离约束 ──────────────────────────────────
def test_cross_work_constraints_are_separated_from_absolute_ones():
    assert POIROT.cross_work_constraints
    assert not any("福尔摩斯" in c for c in POIROT.hard_constraints)
    assert not any("福尔摩斯" in c for c in HOLMES.hard_constraints)


def test_persona_renderer_hides_cross_work_constraints_by_default():
    prompt = PersonaRenderer().render(POIROT)
    assert "另一作品体系" not in prompt
    assert "不使用现代刑侦技术术语" in prompt  # 绝对约束仍在


def test_persona_renderer_can_include_cross_work_constraints():
    prompt = PersonaRenderer().render(POIROT, include_cross_work=True)
    assert "另一作品体系" in prompt


def test_persona_renderer_tells_character_cross_world_meeting_is_allowed():
    prompt = PersonaRenderer().render(HOLMES)
    assert "同框是既定事实" in prompt


# ── 一致性守卫不应把"跨作品同框"判为越界 ───────────
@pytest.mark.asyncio
async def test_guard_prompt_states_scene_authorization(app):
    card = app.cards.require("poirot_canon_v1")
    prompt = app.guard._judge_prompt(card)
    assert "不构成" in prompt and "越界" in prompt
    assert "亲眼所见" in prompt


# ── 发言轮转保障 ────────────────────────────────────
def test_silent_characters_are_detected(app):
    from digital_person.contracts.world import WorldState

    state = WorldState(
        story_id="s1",
        scene=Scene(
            place="餐车", time="午夜", present_characters=["holmes_canon_v1", "poirot_canon_v1"]
        ),
    )
    # 没有任何人发言过 → 两人都是"被冷落"的
    assert set(app.story._silent_characters(state, ["holmes_canon_v1"])) == {"poirot_canon_v1"}

    # 波洛已发言过 → 不再补入
    state.events_log.append(
        {"type": EventType.CHARACTER_SPOKE.value, "actor": "poirot_canon_v1", "payload": {}}
    )
    assert app.story._silent_characters(state, ["holmes_canon_v1"]) == []


# ── OpenAI 兼容层的 json_object 兜底 ────────────────
def test_provider_adds_json_hint_when_missing():
    provider = OpenAICompatProvider(api_key="k", model="m")
    messages = [{"role": "user", "content": "请给出一个调度决策"}]
    result = provider._ensure_json_hint(messages)
    assert "JSON" in result[-1]["content"]


def test_provider_does_not_duplicate_json_hint():
    provider = OpenAICompatProvider(api_key="k", model="m")
    messages = [{"role": "user", "content": "请输出 json"}]
    result = provider._ensure_json_hint(messages)
    assert result[-1]["content"].count("JSON") == 0


def test_provider_builds_correct_messages():
    provider = OpenAICompatProvider(api_key="k", model="m")
    from digital_person.core.fs.llm_gateway import LLMMessage, LLMRequest

    request = LLMRequest(
        messages=[LLMMessage(role="user", content="hi")],
        system="你是导演",
    )
    messages = provider._messages(request)
    assert messages[0] == {"role": "system", "content": "你是导演"}
    assert messages[1]["role"] == "user"


# ── 人物卡 schema 新增字段 ──────────────────────────
def test_character_card_has_cross_work_constraints_field():
    for card in ALL_CARDS:
        assert isinstance(card.cross_work_constraints, list)


# ── 真实模型 payload 形状鲁棒性 ──────────────────────
def test_director_decision_accepts_loose_model_shapes():
    """真实模型会给 DirectorDecision 塞各种形状，校验必须宽容。

    这是线上真实踩过的坑：模型把 arbitration 写成字符串列表，
    导致整个故事进程被 pydantic 校验直接打死。
    """
    from digital_person.contracts.output import DirectorDecision

    d = DirectorDecision.model_validate(
        {
            "arbitration": ["列车员由导演控制并发出警报。"],
            "dispatch": "福尔摩斯、波洛",
            "dispatch_intents": [{"character_id": "福尔摩斯", "intent": "验尸"}],
            "beat_completed": "true",
            "scene_update": "雪更大了",
        }
    )
    assert d.arbitration == [{"note": "列车员由导演控制并发出警报。"}]
    assert d.dispatch == ["福尔摩斯", "波洛"]
    assert d.dispatch_intents == {"福尔摩斯": "验尸"}
    assert d.beat_completed is True
    assert d.scene_update == {"description": "雪更大了"}


def test_world_state_accepts_dict_shaped_text_fields():
    """模型把 fact.text / clue.desc / dialogue 写成 dict 时不得炸。"""
    from digital_person.app.container import build_application
    from digital_person.contracts.events import DomainEvent, EventType
    from digital_person.contracts.world import Scene

    app = build_application()
    state = app.world.create("s_dict", Scene(place="p", time="t"))
    app.world.apply(
        state,
        DomainEvent(
            type=EventType.FACT_ESTABLISHED,
            story_id="s_dict",
            actor="holmes_canon_v1",
            payload={"text": {"fact_id": "fact_1", "text": "门从内侧反锁"}},
        ),
    )
    assert "门从内侧反锁" in state.fact_texts()

    app.world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            story_id="s_dict",
            actor="holmes_canon_v1",
            payload={"clue_id": "clue_1", "desc": {"text": "窗台有水渍"}},
        ),
    )
    assert state.clues[0].desc == "窗台有水渍"


def test_story_renderer_renders_dict_dialogue():
    """payload 中 dialogue 为 dict 时，剧本仍应输出可读文本。"""
    from digital_person.app.container import build_application
    from digital_person.contracts.events import DomainEvent, EventType
    from digital_person.contracts.world import Scene

    app = build_application()
    state = app.world.create("s_r", Scene(place="p", time="t"))
    app.world.apply(
        state,
        DomainEvent(
            type=EventType.CHARACTER_SPOKE,
            story_id="s_r",
            actor="holmes_canon_v1",
            payload={"dialogue": {"content": "数据是 Vegetarian 的客人"}, "emotion": {"text": "冷静"}},
        ),
    )
    script = app.renderer.render(state)
    assert "数据是 Vegetarian 的客人" in script
    assert "{'content'" not in script


def test_director_falls_back_when_structured_output_fails():
    """导演输出彻底失败时，故事必须继续（降级为在场人物依次行动）。"""
    import asyncio

    from digital_person.app.container import build_application
    from digital_person.contracts.world import Scene

    from digital_person.app.fixtures import ALL_CARDS

    app = build_application()
    for card in ALL_CARDS:
        app.cards.save(card)
    state = app.world.create("s_fb", Scene(place="p", time="t", present_characters=["holmes_canon_v1"]))

    class Boom:
        async def generate(self, *a, **kw):
            raise RuntimeError("模型炸了")

    app.director.structured = Boom()
    decision = asyncio.run(app.director.step(state))
    assert decision.dispatch == ["holmes_canon_v1"]
    assert "director_fallback" in (decision.notes or "")


def test_demo_entrypoint_is_sync():
    """console_scripts 入口必须是同步函数。

    真实踩过的坑：`digital-person-demo` 指向 async 的 `main`，
    直接调用得到一个从未被 await 的协程，脚本静默什么都不做。
    """
    import inspect

    from digital_person.demo import main as demo_main

    assert not inspect.iscoroutinefunction(demo_main.run), "run 入口必须是同步函数"
    assert inspect.iscoroutinefunction(demo_main.main), "main 应保持 async"

    # pyproject 的 entry point 必须指向 run 而不是 main
    pyproject = (
        Path(__file__).resolve().parents[1] / "pyproject.toml"
    ).read_text()
    assert 'digital-person-demo = "digital_person.demo.main:run"' in pyproject
    assert 'digital-person-demo = "digital_person.demo.main:main"' not in pyproject


def test_real_application_never_falls_back_to_mock_or_seeds_cards():
    """生产入口不回退 Mock、不用 fixture 覆盖数据库里的人物卡。"""
    import inspect

    from digital_person.app import real

    src = inspect.getsource(real.build_real_application)
    assert "seed_cards(app)" not in src, "启动时不能把示例卡写回数据库"
    assert "raise RuntimeError" in src, "没有模型配置时应直接报错"


def test_real_application_requires_model_settings(monkeypatch):
    from digital_person.app import real

    monkeypatch.setattr(real, "detect_model_settings", lambda *a, **k: None)
    with pytest.raises(RuntimeError, match="API Key"):
        real.build_real_application()


def test_benchmark_offline_seeds_cards():
    """`benchmark --offline` 必须装载示例人物卡。

    用例集是从人物卡自动派生的，卡库为空会直接 KeyError。
    """
    import inspect

    from digital_person.cli import cmd_benchmark

    src = inspect.getsource(cmd_benchmark)
    assert "seed_cards(app)" in src, "离线评测分支必须调用 seed_cards"


def test_all_cli_entrypoints_are_importable():
    """CLI 的每个子命令都必须存在且可调用。"""
    from digital_person import cli

    for name in ("chat", "story", "distill", "cards", "eval", "benchmark", "ui"):
        assert hasattr(cli, f"cmd_{name}"), f"缺少 cmd_{name}"


def test_character_card_tolerates_loose_model_shapes():
    """人物卡契约必须容忍 LLM 把标量字段写成列表/对象。

    真实踩过的坑：蒸馏输出 worldview.values = [{"value": "..."}]，
    严格校验直接打死整个蒸馏流程。
    """
    from digital_person.contracts.character import Worldview

    w = Worldview.model_validate(
        {
            "worldview": ["a", "b"],
            "values": [{"value": "理解重于知识"}],
            "life_philosophy": {"text": "先观察再判断"},
            "moral_boundaries": [{"value": "不用现代科技"}, "不撒谎"],
        }
    )
    assert w.worldview == "a；b"
    assert w.values == "理解重于知识"
    assert w.life_philosophy == "先观察再判断"
    assert w.moral_boundaries == ["不用现代科技", "不撒谎"]


def test_chat_exit_commands_accept_slash_prefix():
    """`/exit` 应与 `exit` 等价退出聊天。"""
    import inspect

    from digital_person.cli import cmd_chat

    src = inspect.getsource(cmd_chat)
    assert 'lstrip("/")' in src, "聊天退出指令必须支持斜杠写法"


# ── 思考型模型（GLM 等）的适配 ────────────────────────


def test_openai_compat_endpoint_handles_version_suffixes():
    """base_url 的版本段各家不同：OpenAI `/v1`，智谱 `/v4`。

    拼错路径的表现是 404，而且错误信息完全看不出是路径问题。
    """
    from digital_person.app.providers.openai_compat import OpenAICompatProvider

    cases = {
        "https://api.deepseek.com": "https://api.deepseek.com/v1/chat/completions",
        "https://api.openai.com/v1": "https://api.openai.com/v1/chat/completions",
        "https://open.bigmodel.cn/api/paas/v4":
            "https://open.bigmodel.cn/api/paas/v4/chat/completions",
        "https://open.bigmodel.cn/api/coding/paas/v4":
            "https://open.bigmodel.cn/api/coding/paas/v4/chat/completions",
    }
    for base, want in cases.items():
        assert OpenAICompatProvider(base_url=base)._endpoint() == want


def test_openai_compat_sends_thinking_disabled_by_default():
    """思考型模型默认要关掉思维链。

    实测：开 = 441 秒 / 4.9 万 token / 可能被 max_tokens 截断成空；
    关 = 24 秒 / 3000 token / 结果完整。
    """
    from digital_person.app.providers.openai_compat import OpenAICompatProvider
    from digital_person.core.fs.llm_gateway.llm_gateway_base import (
        LLMMessage,
        LLMRequest,
    )

    provider = OpenAICompatProvider()
    req = LLMRequest(messages=[LLMMessage(role="user", content="x")])
    assert provider._thinking_mode(req) == "disabled"

    # 单次调用可以覆盖
    req2 = LLMRequest(
        messages=[LLMMessage(role="user", content="x")],
        metadata={"thinking": "enabled"},
    )
    assert provider._thinking_mode(req2) == "enabled"

    # 非法值退回 provider 默认
    req3 = LLMRequest(
        messages=[LLMMessage(role="user", content="x")],
        metadata={"thinking": "乱填"},
    )
    assert provider._thinking_mode(req3) == "disabled"


def test_openai_compat_supports_thinking_levels():
    """智谱 GLM-5.x 必须能下发 low / high / max（不能只发 enabled/disabled）。"""
    from digital_person.app.providers.openai_compat import OpenAICompatProvider
    from digital_person.core.fs.llm_gateway.llm_gateway_base import (
        LLMMessage,
        LLMRequest,
    )

    provider = OpenAICompatProvider(thinking="low")
    req = LLMRequest(messages=[LLMMessage(role="user", content="x")])
    assert provider._thinking_mode(req) == "low"
    # GLM-5.x 的参数形状是 {"level": "low"}，不是 {"type": "low"}
    assert provider._thinking_payload("low") == {"level": "low"}
    assert provider._thinking_payload("disabled") == {"type": "disabled"}


def test_openai_compat_strips_inline_think_tags():
    """MiniMax-M2.7 会把 <think> 拼进 content，结构化解析前必须剥掉。"""
    from digital_person.app.providers.openai_compat import OpenAICompatProvider

    text = '<think>先想想。</think>\n{"name": "波洛"}'
    assert OpenAICompatProvider._strip_think(text) == '{"name": "波洛"}'


def test_openai_compat_backs_off_longer_on_rate_limit():
    """429 要退得更久。

    coding 套餐并发额度低，服务端往往还挂着上一个没跑完的请求；
    立刻重试只会再撞一次墙，然后滚成雪崩。
    """
    from digital_person.app.providers.openai_compat import OpenAICompatProvider

    delay = OpenAICompatProvider._retry_delay
    # 普通错误：短退避
    assert delay(0, 500, None) <= 10.0
    # 429：明显更长
    assert delay(0, 429, None) >= 5.0
    assert delay(2, 429, None) > delay(0, 429, None)
    # 尊重 Retry-After
    assert delay(0, 429, "17") == 17.0


def test_structured_output_passes_metadata_through():
    """metadata 要一路透传到 provider（思考链开关靠它）。"""
    from digital_person.core.fs.structured_output.structured_output import (
        StructuredOutputService,
    )
    from digital_person.core.fs.llm_gateway.llm_gateway_base import LLMResponse
    from pydantic import BaseModel

    seen: dict = {}

    class _Gateway:
        async def complete(self, messages, **kwargs):
            seen.update(kwargs)
            return LLMResponse(text='{"ok": true}', model="m")

    class _Out(BaseModel):
        ok: bool = False

    svc = StructuredOutputService(_Gateway())
    import asyncio

    asyncio.run(
        svc.generate(
            _Out, prompt="x", system="y",
            metadata={"thinking": "disabled"},
        )
    )
    assert seen.get("metadata") == {"thinking": "disabled"}
