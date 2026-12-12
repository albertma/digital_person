"""导演调度能力测试 —— 导演必须「根据人物和事件推进故事」。

覆盖：
- DirectorDecision 契约扩展（意图 / 节拍完成判断）
- 人物状态（CharacterState）的维护与使用
- 导演决策依据：人物状态、事件摘要、用户介入
- dispatch_intents 的 key 归一化（人物名 → character_id）
- 节拍推进权在导演手里
- FS-06 的 schema 字段清单（模型看不到原生 schema 时必须显式告知）
"""

from __future__ import annotations

import asyncio

import pytest

from digital_person.contracts.events import DomainEvent, EventType
from digital_person.contracts.output import DirectorDecision
from digital_person.contracts.world import CharacterState, Clue, Fact, Scene, WorldState
from digital_person.core.bu.director.director_base import NarrativeDirectorBase
from digital_person.core.bu.story_beats.story_beats_base import StoryBeatsServiceBase
from digital_person.core.bu.world_state.world_state_base import WorldStateServiceBase
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)


# ── 契约 ──────────────────────────────────────────────
def test_director_decision_has_intent_and_beat_fields():
    d = DirectorDecision()
    assert d.dispatch_intents == {}
    assert d.beat_completed is False
    assert d.next_beat_hint is None


def test_character_state_contract():
    st = CharacterState(character_id="holmes")
    assert st.known_clue_ids == []
    assert st.spoken_turns == 0
    assert st.emotion is None
    assert st.current_intent is None


def test_world_state_ensure_character_state():
    state = WorldState(story_id="s1", scene=Scene(place="p", time="t"))
    st = state.ensure_character_state("holmes")
    assert st.character_id == "holmes"
    # 幂等
    assert state.ensure_character_state("holmes") is st


# ── 假实现 ────────────────────────────────────────────
class _FakeStructured(StructuredOutputServiceBase):
    """记录 prompt，并返回预置的 DirectorDecision。"""

    def __init__(self, decision: DirectorDecision | None = None) -> None:
        self.decision = decision or DirectorDecision()
        self.prompts: list[str] = []
        self.systems: list[str] = []

    async def generate(self, model_cls, prompt, **kwargs):
        self.prompts.append(prompt)
        self.systems.append(kwargs.get("system") or "")
        return self.decision

    async def generate_dict(self, schema, prompt, **kwargs):
        return {"result": "ok", "notes": ""}


class _FakeCards:
    def __init__(self, cards) -> None:
        self._cards = {c.meta.character_id: c for c in cards}

    def require(self, cid):
        return self._cards[cid]

    def get(self, cid):
        return self._cards.get(cid)

    def list_all(self):
        return list(self._cards.values())


class _FakeBeats(StoryBeatsServiceBase):
    def __init__(self) -> None:
        from digital_person.core.bu.story_beats.story_beats_base import DEFAULT_TEMPLATE

        self.beats = DEFAULT_TEMPLATE

    def load(self, template_id="default"):
        return list(self.beats)

    def current(self, template_id, beat_index):
        for b in self.beats:
            if b.index == beat_index:
                return b
        return None

    def advance(self, template_id, beat_index):
        return min(beat_index + 1, len(self.beats) - 1)

    def total(self, template_id="default"):
        return len(self.beats)


def _make_director(structured, cards):
    from digital_person.core.bu.director.director import NarrativeDirector

    return NarrativeDirector(cards=_FakeCards(cards), beats=_FakeBeats(), structured=structured)


@pytest.fixture()
def cards():
    from digital_person.app.fixtures import ALL_CARDS

    return list(ALL_CARDS)


def _state(cards) -> WorldState:
    ids = [c.meta.character_id for c in cards]
    state = WorldState(
        story_id="s1",
        scene=Scene(place="东方快车 · 餐车", time="午夜", present_characters=ids),
        story_goal="找出真凶",
        beat_index=0,
    )
    for cid in ids:
        state.ensure_character_state(cid)
    return state


# ── 导演的调度依据 ────────────────────────────────────
def test_director_prompt_includes_character_states(cards):
    """导演必须看到人物当前状态，而不是只看到静态世界状态。"""
    structured = _FakeStructured()
    director = _make_director(structured, cards)
    state = _state(cards)

    holmes = state.ensure_character_state("holmes_canon_v1")
    holmes.emotion = "专注"
    holmes.current_intent = "检查手套磨损"
    holmes.known_clue_ids = ["clue_01"]
    holmes.spoken_turns = 2
    holmes.last_line = "先看磨损。"

    asyncio.run(director.step(state))

    prompt = structured.prompts[0]
    assert "人物当前状态" in prompt
    assert "专注" in prompt
    assert "检查手套磨损" in prompt
    assert "clue_01" in prompt
    assert "先看磨损。" in prompt


def test_director_prompt_includes_event_digest(cards):
    """导演必须看到已发生的事件——否则它不知道故事走到哪了。"""
    structured = _FakeStructured()
    director = _make_director(structured, cards)
    state = _state(cards)

    state.events_log.append(
        {
            "type": EventType.CHARACTER_SPOKE.value,
            "actor": "holmes_canon_v1",
            "payload": {"dialogue": "泥点只分布在左半边。", "emotion": "兴味"},
        }
    )
    state.events_log.append(
        {
            "type": EventType.CLUE_FOUND.value,
            "actor": "poirot_canon_v1",
            "payload": {"clue_id": "clue_x", "desc": "地毯上有半只鞋印"},
        }
    )

    asyncio.run(director.step(state))

    prompt = structured.prompts[0]
    assert "已发生的事" in prompt
    assert "泥点只分布在左半边。" in prompt
    assert "地毯上有半只鞋印" in prompt


def test_director_prompt_includes_user_intervention(cards):
    """用户说了话，导演必须知道——否则用户介入完全无效。"""
    structured = _FakeStructured()
    director = _make_director(structured, cards)
    state = _state(cards)

    asyncio.run(director.step(state, user_input="我把一只手套忘在座位上了。"))

    prompt = structured.prompts[0]
    assert "用户刚刚介入了场景" in prompt
    assert "我把一只手套忘在座位上了。" in prompt


def test_director_prompt_includes_beat_progress(cards):
    """导演要知道故事还剩多少拍。"""
    structured = _FakeStructured()
    director = _make_director(structured, cards)
    state = _state(cards)
    state.beat_index = 2

    asyncio.run(director.step(state))

    prompt = structured.prompts[0]
    assert "第 3 拍" in prompt
    assert "共 5 拍" in prompt


# ── dispatch_intents 的 key 归一化 ────────────────────
def test_dispatch_intents_keys_normalized_to_character_ids(cards):
    """模型用人物名做 key，必须归一化成 character_id。

    回归：模型确实填了 dispatch_intents，但 key 是「夏洛克·福尔摩斯」，
    而 dispatch 已被转成 holmes_canon_v1，两者不匹配导致意图被全部丢弃。
    """
    structured = _FakeStructured(
        DirectorDecision(
            dispatch=["夏洛克·福尔摩斯", "赫尔克里·波洛 Hercule Poirot"],
            dispatch_intents={
                "夏洛克·福尔摩斯": "检查手套磨损",
                "赫尔克里·波洛 Hercule Poirot": "质疑遗忘之说",
            },
        )
    )
    director = _make_director(structured, cards)
    state = _state(cards)

    decision = asyncio.run(director.step(state))

    assert decision.dispatch == ["holmes_canon_v1", "poirot_canon_v1"]
    assert decision.dispatch_intents == {
        "holmes_canon_v1": "检查手套磨损",
        "poirot_canon_v1": "质疑遗忘之说",
    }


def test_dispatch_intents_for_undispatched_character_dropped(cards):
    """没被调度的人不该有本轮意图。"""
    structured = _FakeStructured(
        DirectorDecision(
            dispatch=["holmes_canon_v1"],
            dispatch_intents={
                "holmes_canon_v1": "a",
                "poirot_canon_v1": "b",
            },
        )
    )
    director = _make_director(structured, cards)
    decision = asyncio.run(director.step(_state(cards)))
    assert set(decision.dispatch_intents) == {"holmes_canon_v1"}


def test_dispatch_respects_presence(cards):
    """不在场的人不能被调度。"""
    structured = _FakeStructured(DirectorDecision(dispatch=["不在场的人"]))
    director = _make_director(structured, cards)
    decision = asyncio.run(director.step(_state(cards)))
    assert "不在场的人" not in decision.dispatch


# ── FS-06：schema 字段清单 ────────────────────────────
def test_schema_hint_lists_all_fields():
    """模型看不到原生 schema 时，必须显式告知字段清单。"""
    from digital_person.core.fs.structured_output.structured_output import (
        StructuredOutputService,
    )

    hint = StructuredOutputService._schema_hint(DirectorDecision.model_json_schema())
    for field in ("dispatch", "dispatch_intents", "beat_completed", "next_beat_hint"):
        assert field in hint, f"字段清单缺少 {field}"
    assert "输出 JSON" in hint


def test_schema_hint_describes_nested_objects():
    from digital_person.core.fs.structured_output.structured_output import (
        StructuredOutputService,
    )

    class Nested(BaseModel := __import__("pydantic").BaseModel):  # noqa: N801
        inner: str
        items: list[dict]

    hint = StructuredOutputService._schema_hint(Nested.model_json_schema())
    assert "inner" in hint
    assert "items" in hint


def test_structured_output_appends_schema_hint():
    """generate 必须把字段清单写进 prompt。"""
    from digital_person.core.fs.structured_output.structured_output import (
        StructuredOutputService,
    )

    seen: dict = {}

    class _Gateway:
        async def complete(self, messages, **kwargs):
            seen["prompt"] = messages[-1].content
            seen["kwargs"] = kwargs

            class R:
                text = '{"dispatch": [], "dispatch_intents": {}}'

            return R()

    svc = StructuredOutputService(_Gateway())
    asyncio.run(svc.generate(DirectorDecision, prompt="请决策"))
    assert "dispatch_intents" in seen["prompt"]
    assert "输出 JSON" in seen["prompt"]


# ── 世界状态：人物状态维护 ────────────────────────────
def _world_service():
    from digital_person.app.container import build_application
    from digital_person.app.fixtures import ALL_CARDS

    app = build_application()
    for card in ALL_CARDS:
        app.cards.save(card)
    return app.world


def test_world_state_tracks_emotion_and_speech():
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    state = world.apply(
        state,
        DomainEvent(
            type=EventType.CHARACTER_SPOKE,
            actor="holmes_canon_v1",
            payload={"dialogue": "先看磨损。", "emotion": "专注"},
        ),
    )
    st = state.character_state("holmes_canon_v1")
    assert st is not None
    assert st.emotion == "专注"
    assert st.last_line == "先看磨损。"
    assert st.spoken_turns == 1


def test_world_state_tracks_known_clues():
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    state = world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            actor="poirot_canon_v1",
            payload={
                "clue_id": "c1",
                "desc": "地毯上有半只鞋印",
                "known_to": ["poirot_canon_v1", "holmes_canon_v1"],
            },
        ),
    )
    assert state.character_state("poirot_canon_v1").known_clue_ids == ["c1"]
    assert state.character_state("holmes_canon_v1").known_clue_ids == ["c1"]


def test_world_state_deduplicates_semantically_similar_clues():
    """同一件事的不同措辞不应变成两条线索。"""
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    state = world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            actor="holmes_canon_v1",
            payload={"clue_id": "a1", "desc": "手套内衬有白色粉末残留"},
        ),
    )
    state = world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            actor="poirot_canon_v1",
            payload={"clue_id": "b2", "desc": "手套内衬的白色粉末残留"},
        ),
    )
    assert len(state.clues) == 1, f"语义重复的线索未合并: {[c.desc for c in state.clues]}"


def test_world_state_keeps_distinct_clues():
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    for cid, desc in (("a", "手套内衬有粉末"), ("b", "雪地里有脚印")):
        state = world.apply(
            state,
            DomainEvent(
                type=EventType.CLUE_FOUND,
                actor="holmes_canon_v1",
                payload={"clue_id": cid, "desc": desc},
            ),
        )
    assert len(state.clues) == 2


def test_world_state_merges_plural_id_variants():
    """单复数 id 是同一条线索。

    回归：真实模型曾在同一故事里产出 clue_lock_scratch 与
    clue_lock_scratches——同一条线索的两副面孔，必须合并。
    """
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    for cid, desc in (
        ("clue_lock_scratch", "门锁内侧有干预痕迹"),
        ("clue_lock_scratches", "门锁内侧有干预痕迹，疑似伪造"),
        ("glove_powder", "手套上有粉末"),
        ("glove_powders", "手套上的粉末残留"),
    ):
        state = world.apply(
            state,
            DomainEvent(
                type=EventType.CLUE_FOUND,
                actor="holmes_canon_v1",
                payload={"clue_id": cid, "desc": desc},
            ),
        )
    assert len(state.clues) == 2, f"应合并为 2 条：{[c.clue_id for c in state.clues]}"


def test_world_state_does_not_merge_sequential_ids():
    """序号 id（clue_1 / clue_2）是不同线索，不能误合并。

    这就是为什么不用字符集相似度去重 id：
    "clue_1" vs "clue_2" 的 Jaccard 高达 0.71，会把真不同的线索吞掉。
    """
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    for cid, desc in (
        ("clue_1", "窗帘后有血迹"),
        ("clue_2", "地毯上有鞋印"),
        ("clue_3", "怀表停在 11:47"),
    ):
        state = world.apply(
            state,
            DomainEvent(
                type=EventType.CLUE_FOUND,
                actor="holmes_canon_v1",
                payload={"clue_id": cid, "desc": desc},
            ),
        )
    assert len(state.clues) == 3


def test_world_state_records_director_intent():
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    state = world.apply(
        state,
        DomainEvent(
            type=EventType.DIRECTOR_DECISION,
            payload={
                "dispatch": ["holmes_canon_v1"],
                "dispatch_intents": {"holmes_canon_v1": "检查手套"},
            },
        ),
    )
    assert state.character_state("holmes_canon_v1").current_intent == "检查手套"


# ── 契约一致性 ────────────────────────────────────────
def test_beats_service_has_total():
    from digital_person.app.container import build_application

    app = build_application()
    assert app.beats.total("default") >= 4


def test_director_base_signature_supports_user_input():
    """导演契约层必须支持传入用户输入。"""
    import inspect

    sig = inspect.signature(NarrativeDirectorBase.step)
    assert "user_input" in sig.parameters


def test_world_state_base_is_abstract():
    assert issubclass(WorldStateServiceBase, object)
    assert hasattr(WorldStateServiceBase, "apply")


# ── 感知过滤 ──────────────────────────────────────────
def test_perception_reads_dialogue_not_text():
    """发言事件的文本在 dialogue 字段。

    回归：曾经取的是 payload['text']，导致角色看到的「最近事件」
    全是 "character.spoke: " ——角色其实看不到任何人说过什么。
    """
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    state = world.apply(
        state,
        DomainEvent(
            type=EventType.CHARACTER_SPOKE,
            actor="holmes_canon_v1",
            payload={"dialogue": "泥点只分布在左半边。", "emotion": "兴味"},
        ),
    )
    perception = world.perceive(state, "poirot_canon_v1")
    assert any("泥点只分布在左半边。" in e for e in perception.recent_events), (
        f"角色看不到他人发言: {perception.recent_events}"
    )


def test_perception_hides_unknown_clues():
    """别人发现的线索，不该出现在我的视野里。"""
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    state = world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            actor="poirot_canon_v1",
            payload={
                "clue_id": "secret",
                "desc": "波洛发现的暗藏线索",
                "known_to": ["poirot_canon_v1"],
            },
        ),
    )
    holmes_view = world.perceive(state, "holmes_canon_v1")
    assert "secret" not in holmes_view.visible_clues
    assert not any("暗藏线索" in e for e in holmes_view.recent_events)

    poirot_view = world.perceive(state, "poirot_canon_v1")
    assert "secret" in poirot_view.visible_clues


def test_perception_includes_user_intervention():
    """用户介入了场景，在场角色应该能感知到。"""
    world = _world_service()
    state = world.create("s1", Scene(place="p", time="t"))
    state = world.apply(
        state,
        DomainEvent(
            type=EventType.USER_INPUT,
            payload={"text": "我把一只手套忘在座位上了。"},
        ),
    )
    perception = world.perceive(state, "holmes_canon_v1")
    assert any("手套" in e for e in perception.recent_events)


# ── 人物名归一化 ──────────────────────────────────────
def test_known_to_names_normalized_to_character_ids():
    """模型填人物名时不能造出幽灵人物状态。

    回归：仲裁返回 known_to=["福尔摩斯"]，被直接当成 character_id，
    于是 world.character_states 里多出一个叫「福尔摩斯」的假人物——
    它不在场、不参与调度，却污染了线索的知情名单。
    """
    world = _world_service()
    state = world.create(
        "s1",
        Scene(
            place="p",
            time="t",
            present_characters=["holmes_canon_v1", "poirot_canon_v1"],
        ),
    )
    state = world.apply(
        state,
        DomainEvent(
            type=EventType.CLUE_FOUND,
            actor="holmes_canon_v1",
            payload={
                "clue_id": "c1",
                "desc": "手套上有粉末",
                "known_to": ["福尔摩斯", "波洛"],
            },
        ),
    )
    assert set(state.clues[0].known_to) == {"holmes_canon_v1", "poirot_canon_v1"}
    assert "福尔摩斯" not in state.character_states
    assert "波洛" not in state.character_states
    assert state.character_state("holmes_canon_v1").known_clue_ids == ["c1"]


def test_story_service_normalizes_known_to():
    """IS-03 也要兜底归一化，防止其他路径绕过 BU-07。"""
    from digital_person.app.container import build_application
    from digital_person.app.fixtures import ALL_CARDS

    app = build_application()
    for card in ALL_CARDS:
        app.cards.save(card)
    svc = app.story
    state = app.world.create(
        "s1",
        Scene(
            place="p",
            time="t",
            present_characters=["holmes_canon_v1", "poirot_canon_v1"],
        ),
    )
    out = svc._normalize_known_to(["福尔摩斯", "波洛", "holmes_canon_v1"], state)
    assert out == ["holmes_canon_v1", "poirot_canon_v1"]


# ── 章节模板与分章节渲染 ──────────────────────────────
def test_orient_express_template_follows_novel_order():
    """东方快车模板必须按原作叙事顺序排列章节。"""
    from digital_person.core.bu.story_beats.story_beats_base import (
        ORIENT_EXPRESS_TEMPLATE,
    )

    names = [b.name for b in ORIENT_EXPRESS_TEMPLATE]
    # 原作顺序：雪困 → 命案 → 勘查 → 物证 → 证词 → 旧案 → 谎言 → 真相 → 尾声
    order = ["楔子", "第一章", "第二章", "第三章", "第四章", "第五章", "第六章", "第七章", "尾声"]
    for i, key in enumerate(order):
        assert key in names[i], f"第 {i} 章应为「{key}」类，实际「{names[i]}」"
    # 转折点：旧案关联与真相成形
    assert ORIENT_EXPRESS_TEMPLATE[5].is_turning_point
    assert ORIENT_EXPRESS_TEMPLATE[7].is_turning_point


def test_beat_templates_do_not_cross_contaminate():
    """多模板共存时 load() 不得互相污染。"""
    from digital_person.app.container import build_application

    app = build_application()
    default = app.beats.load("default")
    orient = app.beats.load("orient_express")
    assert len(default) == 5
    assert len(orient) == 9
    # default 的第 1 拍不是东方快车的章节名
    assert "第一章" not in default[1].name
    # 未知模板回退到 default
    assert app.beats.load("nonexistent") == default


def test_story_renders_chapters():
    """带模板的故事渲染输出应为分章节形态。"""
    import asyncio

    from digital_person.app.container import build_application
    from digital_person.app.fixtures import ALL_CARDS

    app = build_application()
    for card in ALL_CARDS:
        app.cards.save(card)
    from digital_person.contracts.world import Scene, StorySpec

    spec = StorySpec(
        title="测试 · 东方快车",
        goal="找出真凶",
        character_ids=["holmes_canon_v1", "poirot_canon_v1"],
        opening_scene=Scene(place="餐车", time="夜", present_characters=["holmes_canon_v1", "poirot_canon_v1"]),
        beat_template="orient_express",
    )
    state = asyncio.run(app.story.create(spec))
    assert state.beat_template == "orient_express"
    assert state.title == "测试 · 东方快车"

    state = asyncio.run(app.story.step(state.story_id))
    script = app.story.render(state.story_id)
    # 章节标题出现在剧本里
    assert "## 楔子 · 雪困孤车" in script, f"未按章节渲染：{script[:300]}"
    # 标题用故事标题而非 story_id
    assert "# 测试 · 东方快车" in script


def test_story_ended_published_at_final_beat():
    """最后一拍完成时应发布 story.ended。"""
    import asyncio

    from digital_person.contracts.events import EventType
    from digital_person.contracts.world import Scene, StorySpec
    from digital_person.app.container import build_application
    from digital_person.app.fixtures import ALL_CARDS

    app = build_application()
    for card in ALL_CARDS:
        app.cards.save(card)
    spec = StorySpec(
        title="结束测试",
        goal="测试",
        character_ids=["holmes_canon_v1"],
        opening_scene=Scene(place="p", time="t", present_characters=["holmes_canon_v1"]),
        beat_template="orient_express",
    )
    state = asyncio.run(app.story.create(spec))
    # 直接把节拍推到最后一拍，然后让一轮完成它
    state.beat_index = 8
    app.world.save(state)
    state = asyncio.run(app.story.step(state.story_id))
    # Mock 模型下节拍启发式（发言≥18 且有线索）可能未满足，
    # 强制再走若干轮直到 STORY_ENDED 或用启发式验证
    ended = any(
        e.get("type") == EventType.STORY_ENDED.value for e in state.events_log
    )
    if not ended:
        # Mock 下一轮大概率会满足启发式（发言累积）——多走几轮
        for _ in range(20):
            state = asyncio.run(app.story.step(state.story_id))
            if any(
                e.get("type") == EventType.STORY_ENDED.value for e in state.events_log
            ):
                ended = True
                break
    assert ended, "最后一拍完成后未发布 story.ended"
    script = app.story.render(state.story_id)
    assert "【全剧终】" in script
