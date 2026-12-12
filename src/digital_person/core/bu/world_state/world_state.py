"""BU-07 世界状态 —— 默认实现（事件驱动 + 存储化）。"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.events import DomainEvent, EventType
from digital_person.contracts.world import Clue, Fact, Scene, WorldState
from digital_person.core.bu.world_state.world_state_base import (
    COLLECTION,
    NameResolver,
    WorldStateServiceBase,
)
from digital_person.core.fs.event_bus.event_bus_base import EventBusBase
from digital_person.core.fs.storage.storage_base import StorageBase


def _as_name_list(value: object) -> list[str]:
    """把模型返回的 known_to 统一为列表。

    模型可能返回单个字符串（"holmes"）或字符串列表；直接 list() 会把字符串拆成字符。
    """
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value)]


def _as_text(value: object) -> str:
    """把模型返回的文本字段统一为字符串。

    真实模型经常把 ``text`` / ``dialogue`` / ``desc`` 写成对象，例如
    ``{"fact_id": "fact_x", "text": "..."}`` 或 ``{"content": "..."}``。
    直接当成 str 会让 pydantic 校验炸掉，整条故事中断。
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        for key in ("text", "content", "description", "desc", "summary", "value", "detail"):
            got = value.get(key)
            if isinstance(got, str) and got.strip():
                return got.strip()
        return ""
    if isinstance(value, (list, tuple)):
        parts = [_as_text(v) for v in value]
        return "；".join(p for p in parts if p)
    return str(value).strip()


def _content_chars(text: str) -> set[str]:
    """取文本的字符集合（忽略标点与空白），用于语义近似比较。"""
    return {ch for ch in (text or "") if ch.isalnum()}


def _id_stem(clue_id: str) -> str:
    """线索 id 的词干：折叠单复数变体。

    模型常把同一线索写成单复数两种 id
    （clue_lock_scratch / clue_lock_scratches、glove_powder / glove_powders），
    它们是同一条线索。直接比较词干即可精确识别，
    且不会像字符集相似度那样把 clue_1 / clue_2 误判为同一条。
    """
    s = (clue_id or "").strip().lower()
    for suffix in ("es", "s"):
        if len(s) > len(suffix) + 2 and s.endswith(suffix):
            return s[: -len(suffix)]
    return s


def _same_id(a: str, b: str) -> bool:
    """两个线索 id 是否为同一条（词干相同）。"""
    return bool(a) and bool(b) and _id_stem(a) == _id_stem(b)


def _similar(a: str, b: str, threshold: float = 0.6) -> bool:
    """判断两段描述是否语义近似（字符集合 Jaccard 相似度）。

    模型常常对同一件事给出不同 id、措辞略异的线索
    （如「手套内衬有粉末」与「白色粉末残留于手套切口」），
    不去重会让线索列表迅速膨胀、稀释故事。
    """
    ca, cb = _content_chars(a), _content_chars(b)
    if not ca or not cb:
        return False
    inter = len(ca & cb)
    union = len(ca | cb)
    if union == 0:
        return False
    return (inter / union) >= threshold


class WorldStateService(WorldStateServiceBase):
    """BU-07 主实现。"""

    def __init__(
        self,
        store: StorageBase,
        bus: EventBusBase | None = None,
        name_resolver: NameResolver | None = None,
    ) -> None:
        self.store = store
        self.bus = bus
        # 名称 → character_id 的解析器（由组合根注入）
        self.name_resolver = name_resolver

    def _resolve_name(self, raw: str, state: WorldState) -> str:
        """把模型给出的人物名归一化为 character_id。

        模型在 known_to / 仲裁结果里经常填人物名（"福尔摩斯"）而不是 id。
        不归一化会凭空造出 "福尔摩斯" 这个幽灵人物状态，
        它既不在场、也不参与调度，却会污染线索的知情名单。
        """
        return self.resolve_name(raw, state)

    def _normalize_present(self, raw: object) -> list[str]:
        """把导演给出的在场名单归一化为 character_id 列表。

        导演常填人物名（"夏洛克·福尔摩斯"）而不是 id。不归一化会造出
        **幽灵在场者**：它能通过"在场"的检查，于是被调度，
        然后在 `cards.require()` 上抛 KeyError——整个故事当场崩掉。

        解析不出来又不像已知 id 的一律丢弃：宁可少一个在场者，
        也不要一个查不到人物卡的幽灵。
        """
        out: list[str] = []
        for item in raw or []:
            text = str(item).strip()
            if not text:
                continue
            cid = text
            if self.name_resolver is not None:
                resolved = self.name_resolver(text)
                if resolved:
                    cid = resolved
                else:
                    continue  # 解析不出来的名字 —— 丢弃
            if cid not in out:
                out.append(cid)
        return out

    def resolve_name(self, raw: str, state: WorldState | None = None) -> str:
        """公开的名称归一化入口（供 IS 层复用，避免两处实现不一致）。"""
        candidate = (raw or "").strip()
        if not candidate:
            return ""
        if state is not None and candidate in state.scene.present_characters:
            return candidate
        if self.name_resolver is not None:
            resolved = self.name_resolver(candidate)
            if resolved:
                return resolved
        # 解析不了就保留原值（可能是合法的 id）
        return candidate

    # ── 生命周期 ────────────────────────────────
    def create(
        self,
        story_id: str,
        scene: Scene,
        goal: str | None = None,
        narrative_rules: list[str] | None = None,
        title: str | None = None,
        beat_template: str = "default",
        scenario_id: str | None = None,
        evidence_policy: str = "private",
    ) -> WorldState:
        state = WorldState(
            story_id=story_id,
            scene=scene,
            story_goal=goal,
            narrative_rules=narrative_rules or [],
            title=title,
            beat_template=beat_template,
            scenario_id=scenario_id,
            evidence_policy=evidence_policy,
        )
        self.save(state)
        return state

    def save(self, state: WorldState) -> WorldState:
        self.store.save(COLLECTION, state.story_id, state.model_dump(mode="json"))
        return state

    def get(self, story_id: str) -> WorldState | None:
        raw = self.store.get(COLLECTION, story_id)
        return WorldState.model_validate(raw) if raw else None

    def require(self, story_id: str) -> WorldState:
        state = self.get(story_id)
        if state is None:
            raise KeyError(f"故事不存在: {story_id}")
        return state

    # ── 变更 ────────────────────────────────────
    def apply(self, state: WorldState, event: DomainEvent) -> WorldState:
        """把一个领域事件应用到世界状态。"""
        payload = event.payload or {}
        if event.type == EventType.SCENE_UPDATED:
            for key in ("place", "time", "weather", "description"):
                if key in payload:
                    setattr(state.scene, key, payload[key])
            if "present_characters" in payload:
                state.scene.present_characters = self._normalize_present(
                    payload["present_characters"]
                )

        elif event.type == EventType.CLUE_FOUND:
            clue_id = str(payload.get("clue_id", "") or "")
            if not clue_id:
                clue_id = f"clue_{len(state.clues) + 1}"
            # 规范化 id，避免模型给出大小写/格式不同的重复线索
            existing = next(
                (c for c in state.clues if c.clue_id.lower() == clue_id.lower()), None
            )
            # 词干去重：单复数变体是同一条线索
            # （clue_lock_scratch 与 clue_lock_scratches 曾同时出现）
            if existing is None:
                existing = next(
                    (c for c in state.clues if _same_id(c.clue_id, clue_id)), None
                )
            # 语义去重：同一件事的不同措辞不应变成两条线索
            if existing is None:
                desc = _as_text(payload.get("desc"))
                existing = next(
                    (c for c in state.clues if _similar(c.desc, desc)), None
                )
            if existing is None:
                existing = Clue(
                    clue_id=clue_id,
                    desc=_as_text(payload.get("desc")),
                    found_by=event.actor,
                    known_to=[
                        self._resolve_name(w, state)
                        for w in _as_name_list(payload.get("known_to", [event.actor]))
                        if self._resolve_name(w, state)
                    ],
                )
                state.clues.append(existing)
            else:
                for who in _as_name_list(payload.get("known_to", [event.actor])):
                    resolved = self._resolve_name(who, state)
                    if resolved and resolved not in existing.known_to:
                        existing.known_to.append(resolved)
                if event.actor and event.actor not in existing.known_to:
                    existing.known_to.append(event.actor)
            # 知情人的人物状态：手上多了一条线索
            # shared 政策下（本格推理式公平线索）：线索对所有在场者等同可见，
            # 因此每个人的 known_clue_ids 必须一致——差别只在推理路径。
            holders = (
                list(state.scene.present_characters)
                if state.evidence_policy == "shared"
                else existing.known_to
            )
            for who in holders:
                st = state.ensure_character_state(who)
                if existing.clue_id not in st.known_clue_ids:
                    st.known_clue_ids.append(existing.clue_id)

        elif event.type == EventType.FACT_ESTABLISHED:
            text = _as_text(payload.get("text"))
            if text and text not in state.fact_texts():
                state.facts.append(Fact(text=text, established_by=event.actor))

        elif event.type == EventType.CHARACTER_ENTERED:
            if event.actor and event.actor not in state.scene.present_characters:
                state.scene.present_characters.append(event.actor)
            if event.actor:
                state.ensure_character_state(event.actor)

        elif event.type == EventType.CHARACTER_LEFT:
            if event.actor and event.actor in state.scene.present_characters:
                state.scene.present_characters.remove(event.actor)

        elif event.type == EventType.BEAT_ADVANCED:
            state.beat_index = int(payload.get("beat_index", state.beat_index + 1))

        elif event.type == EventType.CHARACTER_SPOKE:
            # 维护人物状态：情绪、上一句、发言轮次、最近推演
            if event.actor:
                st = state.ensure_character_state(event.actor)
                st.spoken_turns += 1
                st.emotion = _as_text(payload.get("emotion")) or st.emotion
                st.last_line = _as_text(payload.get("dialogue")) or st.last_line
                thought = _as_text(payload.get("inner_thought"))
                if thought:
                    st.latest_thought = thought
                    # 每个人只记自己的推断（不互通）—— UI 上用来对比「他们分别怎么做」
                    if thought not in st.hypotheses:
                        st.hypotheses.append(thought)
                    if len(st.hypotheses) > 12:
                        del st.hypotheses[:-12]

        elif event.type == EventType.DIRECTOR_DECISION:
            # 导演赋予的意图写回人物状态
            intents = payload.get("dispatch_intents") or {}
            if isinstance(intents, dict):
                for cid, intent in intents.items():
                    st = state.ensure_character_state(str(cid))
                    st.current_intent = str(intent) or st.current_intent

        state.events_log.append(event.model_dump(mode="json"))
        self.save(state)
        return state

    # ── 感知 ────────────────────────────────────
    def perceive(self, state: WorldState, character_id: str, recent: int = 5) -> Any:
        """返回该角色此刻可见的信息（供 BU-04 使用）。

        感知过滤的两条铁律：
        1. **线索按 known_to 过滤**——没参与的线索不该出现在角色视野里。
        2. **事件按类型取值**——发言事件的文本在 dialogue 而非 text，
           取错字段会让角色看到一堆空事件（曾经真的发生过）。
        """
        from digital_person.contracts.output import Perception

        # 线索政策：
        # - private（默认）：谁发现谁知晓，感知过滤生效；
        # - shared（本格推理式公平线索）：所有在场者看到**完全相同**的线索与细节，
        #   差别只在各自的推理路径与结论。
        if state.evidence_policy == "shared":
            visible_clues = [c.clue_id for c in state.clues]
        else:
            visible_clues = [
                c.clue_id
                for c in state.clues
                if character_id in c.known_to or not c.known_to
            ]
        visible_clue_ids = set(visible_clues)

        recent_events: list[str] = []
        for e in state.events_log[-recent * 3 :]:
            etype = e.get("type")
            payload = e.get("payload") or {}
            if etype == EventType.CHARACTER_SPOKE.value:
                line = _as_text(payload.get("dialogue")) or _as_text(payload.get("text"))
                if line:
                    recent_events.append(f"{e.get('actor', '某人')}说：「{line}」")
            elif etype == EventType.CLUE_FOUND.value:
                clue_id = str(payload.get("clue_id", ""))
                # 只有知情人才能感知到这条线索被发现
                if clue_id and clue_id not in visible_clue_ids:
                    continue
                recent_events.append(f"发现线索 {clue_id}：{_as_text(payload.get('desc'))}")
            elif etype == EventType.FACT_ESTABLISHED.value:
                text = _as_text(payload.get("text"))
                if text:
                    recent_events.append(f"确立事实：{text}")
            elif etype == EventType.USER_INPUT.value:
                text = _as_text(payload.get("text"))
                if text:
                    recent_events.append(f"有人介入了场景：{text}")
        recent_events = recent_events[-recent:]
        details = [
            f"{c.clue_id}：{c.desc}" for c in state.clues if c.clue_id in visible_clue_ids
        ]
        return Perception(
            character_id=character_id,
            visible_characters=[c for c in state.scene.present_characters if c != character_id],
            visible_clues=visible_clues,
            visible_clue_details=details,
            known_facts=state.fact_texts(),
            scene_description=state.scene.description
            or f"{state.scene.place}，{state.scene.time}",
            recent_events=recent_events,
        )
