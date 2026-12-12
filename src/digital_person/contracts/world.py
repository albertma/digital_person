"""世界状态相关契约 —— 对应 design.md 第 2.2 节。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


# ── 线索政策 ───────────────────────────────────────
#: 可选的线索政策。``shared`` = 本格推理式公平线索（所有在场者看到同一套
#: 线索与**完全相同的细节**）；``private`` = 谁发现谁知晓。
EVIDENCE_POLICIES: tuple[str, ...] = ("shared", "private")

EVIDENCE_POLICY_LABELS: dict[str, str] = {
    "shared": "公平线索（本格推理·细节对所有人等同）",
    "private": "私有线索（谁发现谁知晓）",
}


class Fact(BaseModel):
    """已确立的事实（防矛盾）。"""

    text: str
    established_by: str | None = None


class Clue(BaseModel):
    """线索。`known_to` 决定谁能看到它 —— 感知过滤的数据来源。"""

    clue_id: str
    desc: str
    found_by: str | None = None
    known_to: list[str] = Field(default_factory=list)
    verifiable: bool = True
    source: str | None = Field(
        default=None, description="线索来源（物证 / 证词 / 推理），本格推理里要可追溯"
    )


class Scene(BaseModel):
    """当前场景。"""

    place: str
    time: str
    weather: str | None = None
    present_characters: list[str] = Field(default_factory=list)
    description: str | None = None


class CharacterState(BaseModel):
    """角色在故事中的当前状态 —— 导演调度人物时的依据。

    没有它，导演只能看到「场景 + 事实 + 线索」这些静态世界状态，
    无法根据「谁刚说了什么、现在是什么心情、手上掌握了什么」做调度，
    多角色故事就会退化为轮流发言。
    """

    character_id: str
    location: str | None = None
    emotion: str | None = Field(default=None, description="最近一次情绪")
    current_intent: str | None = Field(default=None, description="导演赋予的当前意图")
    personal_goal: str | None = Field(default=None, description="该角色的私人目标")
    known_clue_ids: list[str] = Field(default_factory=list)
    spoken_turns: int = 0
    last_line: str | None = Field(default=None, description="上一句台词")
    latest_thought: str | None = Field(
        default=None, description="最近一次内心推演 —— 展示「他会怎么做」"
    )
    hypotheses: list[str] = Field(
        default_factory=list, description="该角色自己提出的推断（各家独立，不互通）"
    )
    relations: dict[str, str] = Field(default_factory=dict, description="对其他角色的态度")


class WorldState(BaseModel):
    """故事世界状态 —— 由 BU-07 维护，所有角色通过 perceive 读取。"""

    story_id: str
    title: str | None = Field(default=None, description="故事标题（渲染用）")
    beat_template: str = Field(
        default="default", description="剧情骨架模板 id（决定章节顺序）"
    )
    scene: Scene
    facts: list[Fact] = Field(default_factory=list)
    clues: list[Clue] = Field(default_factory=list)
    events_log: list[dict] = Field(default_factory=list)
    story_goal: str | None = None
    beat_index: int = 0
    narrative_rules: list[str] = Field(default_factory=list)
    scenario_id: str | None = Field(
        default=None, description="所选故事背景 id（引导流程第 2 步）"
    )
    evidence_policy: Literal["private", "shared"] = Field(
        default="private",
        description="线索政策：shared = 本格推理式公平线索，所有在场者看到同一套线索与细节",
    )
    character_states: dict[str, CharacterState] = Field(
        default_factory=dict, description="人物当前状态 —— 导演调度依据"
    )

    def fact_texts(self) -> list[str]:
        return [f.text for f in self.facts]

    def character_state(self, character_id: str) -> CharacterState | None:
        return self.character_states.get(character_id)

    def ensure_character_state(self, character_id: str) -> CharacterState:
        """取人物状态，不存在则创建（供 BU-07 / IS-03 维护）。"""
        st = self.character_states.get(character_id)
        if st is None:
            st = CharacterState(character_id=character_id)
            self.character_states[character_id] = st
        return st


class StorySpec(BaseModel):
    """创建故事时的输入。"""

    title: str
    goal: str
    character_ids: list[str]
    opening_scene: Scene
    narrative_rules: list[str] = Field(default_factory=list)
    beat_template: str = Field(default="default", description="剧情骨架模板 id")
    allow_canon_deviation: bool = Field(
        default=True, description="是否允许偏离原作结局（涌现新故事的关键开关）"
    )
    scenario_id: str | None = Field(
        default=None, description="故事背景 id（引导流程第 2 步所选）"
    )
    evidence_policy: Literal["private", "shared"] = Field(
        default="private",
        description="线索政策：shared = 公平线索（本格推理），shared 线索对所有在场者等同可见",
    )
