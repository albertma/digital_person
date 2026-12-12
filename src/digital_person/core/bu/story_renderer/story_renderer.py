"""BU-09 故事渲染与回放 —— 默认实现。"""

from __future__ import annotations

import json
from typing import Any

from digital_person.contracts.events import EventType
from digital_person.contracts.world import WorldState
from digital_person.core.bu.story_beats.story_beats_base import Beat
from digital_person.core.bu.story_renderer.story_renderer_base import StoryRendererBase
from digital_person.core.fs.storage.storage_base import StorageBase


def _as_text(value: object) -> str:
    """把 payload 里的文本字段统一为字符串。

    真实模型常把 dialogue / text 写成对象（{"content": ...} 等），
    直接 f-string 会渲染出 Python repr，破坏剧本可读性。
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("text", "content", "description", "desc", "dialogue", "summary"):
            got = value.get(key)
            if isinstance(got, str) and got.strip():
                return got
        return ""
    if isinstance(value, (list, tuple)):
        return "；".join(_as_text(v) for v in value if _as_text(v))
    return str(value)


class StoryRenderer(StoryRendererBase):
    """把事件日志渲染成剧本式文本。

    支持两种形态：

    - **连续剧本**（默认）：事件按序渲染，适合短故事与调试。
    - **分章节**（传入 ``beats``）：按节拍边界把事件分组，
      每个节拍成为一章，章名取自 Beat.name —— 适合重演原作的长故事，
      如「东方快车」模板的『楔子 / 第一章 / … / 尾声』。
    """

    def __init__(self, store: StorageBase) -> None:
        self.store = store

    def render(
        self,
        state: WorldState,
        name_map: dict[str, str] | None = None,
        show_inner_thought: bool = True,
        format: str = "markdown",
        beats: list[Beat] | None = None,
    ) -> str:
        name_map = name_map or {}
        if format == "json":
            return json.dumps(state.events_log, ensure_ascii=False, indent=2)
        if beats:
            return self._render_chaptered(state, name_map, show_inner_thought, beats)
        return self._render_flat(state, name_map, show_inner_thought)

    # ── 连续形态 ────────────────────────────────
    def _render_flat(
        self, state: WorldState, name_map: dict[str, str], show_inner: bool
    ) -> str:
        scene = state.scene
        lines = [f"# {state.title or state.story_id}"]
        lines.append(f"> {scene.place}　{scene.time}")
        if scene.description:
            lines.append(f"> {scene.description}")
        lines.append("")
        for event in state.events_log:
            text = self._render_event(event, name_map, show_inner)
            if text:
                lines.append(text)
        return "\n".join(lines)

    # ── 分章节形态 ──────────────────────────────
    def _render_chaptered(
        self,
        state: WorldState,
        name_map: dict[str, str],
        show_inner: bool,
        beats: list[Beat],
    ) -> str:
        scene = state.scene
        lines: list[str] = []
        lines.append(f"# {state.title or state.story_id}")
        lines.append("")
        lines.append(f"> {scene.place}　{scene.time}")
        if scene.description:
            lines.append(f"> {scene.description}")
        if state.story_goal:
            lines.append(f"> 故事目标：{state.story_goal}")
        lines.append("")

        # 按节拍边界分组：BEAT_ADVANCED 之前的事件属于当前章
        beat_by_index = {b.index: b for b in beats}
        chapters: list[tuple[Beat | None, list[dict]]] = []
        current_beat = beats[0] if beats else None
        current_events: list[dict] = []
        story_ended = False
        for event in state.events_log:
            etype = event.get("type")
            if etype == EventType.BEAT_ADVANCED.value:
                chapters.append((current_beat, current_events))
                nxt_idx = (event.get("payload") or {}).get("beat_index")
                current_beat = beat_by_index.get(nxt_idx, current_beat)
                current_events = []
                continue
            if etype == EventType.STORY_ENDED.value:
                story_ended = True
                continue
            if etype == EventType.STORY_STARTED.value:
                continue  # 标题区已呈现
            current_events.append(event)
        chapters.append((current_beat, current_events))

        for i, (beat, events) in enumerate(chapters):
            if not events and i == len(chapters) - 1 and beat is not None:
                # 最后一章无内容：并入上一章的结尾标记即可
                continue
            if beat is None:
                title = "序"
            else:
                title = beat.name
            lines.append(f"## {title}")
            lines.append("")
            if beat and beat.must_happen:
                lines.append(f"<!-- 本章应发生：{beat.must_happen} -->")
                lines.append("")
            for event in events:
                text = self._render_event(event, name_map, show_inner)
                if text:
                    lines.append(text)
            lines.append("")

        if story_ended:
            lines.append("---")
            lines.append("")
            lines.append("**【全剧终】**")
        return "\n".join(lines)

    def _render_event(
        self, event: dict[str, Any], name_map: dict[str, str], show_inner: bool
    ) -> str | None:
        etype = event.get("type")
        actor = name_map.get(event.get("actor") or "", event.get("actor") or "")
        payload = event.get("payload") or {}

        if etype == EventType.CHARACTER_SPOKE.value:
            out = f"**{actor}**：{_as_text(payload.get('dialogue'))}"
            if show_inner and payload.get("inner_thought"):
                out += f"\n  > （{_as_text(payload['inner_thought'])}）"
            if payload.get("action"):
                act = payload["action"]
                if isinstance(act, dict):
                    out += f"\n  *（{act.get('type')} {act.get('target') or ''}）*"
                else:
                    out += f"\n  *（{_as_text(act)}）*"
            return out
        if etype == EventType.CLUE_FOUND.value:
            return f"- 🔍 {actor} 发现了线索：**{_as_text(payload.get('desc')) or payload.get('clue_id')}**"
        if etype == EventType.FACT_ESTABLISHED.value:
            return f"- 事实确立：{_as_text(payload.get('text'))}"
        if etype == EventType.SCENE_UPDATED.value:
            return f"— 场景变化：{payload.get('place', '')} {payload.get('time', '')}"
        if etype == EventType.ACTION_RESOLVED.value:
            return f"  ▸ 结果：{payload.get('result', '')}"
        if etype == EventType.USER_INPUT.value:
            return f"— 旁白（用户介入）：{_as_text(payload.get('text'))}"
        return None
