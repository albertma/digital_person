"""模块间调用契约 —— 对应 design.md 第 7 节。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import AliasChoices, BaseModel, Field, field_validator, model_validator

from digital_person.contracts.character import Action


class Perception(BaseModel):
    """角色此刻能感知到的信息（感知过滤后的结果）。"""

    character_id: str
    visible_characters: list[str] = Field(default_factory=list)
    visible_clues: list[str] = Field(default_factory=list)
    visible_clue_details: list[str] = Field(
        default_factory=list,
        description="可见线索的完整描述（id：内容）——本格推理要求细节对所有人等同",
    )
    known_facts: list[str] = Field(default_factory=list)
    scene_description: str | None = None
    recent_events: list[str] = Field(default_factory=list)


class MemoryUpdate(BaseModel):
    """角色产出的记忆更新请求。"""

    type: Literal["episodic", "semantic", "relationship"]
    content: str
    importance: float = Field(default=0.5, ge=0.0, le=1.0)

    @field_validator("type", mode="before")
    @classmethod
    def _normalize_type(cls, value: Any) -> Any:
        """模型可能写成 "记忆"/"episodic memory" 等，统一归一。"""
        if isinstance(value, str):
            v = value.strip().lower()
            if "episod" in v or "情节" in v or "事件" in v:
                return "episodic"
            if "semantic" in v or "语义" in v or "知识" in v:
                return "semantic"
            if "relation" in v or "关系" in v:
                return "relationship"
        return value


class CharacterOutput(BaseModel):
    """人物运行时输出四元组 —— 对白 + 行动 + 内心 + 记忆。"""

    inner_thought: str | None = None
    dialogue: str
    action: Action | None = None
    emotion: str | None = None
    memory_updates: list[MemoryUpdate] = Field(default_factory=list)
    knowledge_needed: list[str] = Field(default_factory=list)

    @field_validator("memory_updates", mode="before")
    @classmethod
    def _normalize_memory_updates(cls, value: Any) -> Any:
        """模型有时直接给字符串列表，统一包成对象。"""
        if isinstance(value, list):
            normalized = []
            for item in value:
                if isinstance(item, str):
                    normalized.append({"type": "episodic", "content": item, "importance": 0.5})
                else:
                    normalized.append(item)
            return normalized
        return value

    @model_validator(mode="after")
    def _require_core_fields(self) -> "CharacterOutput":
        """运行时要求输出完整：内心独白与行动不得缺失。

        校验失败会被 FS-06 结构化输出服务捕获并触发一次带错误反馈的重试，
        确保人物不会退化成"只会说话"的角色。
        """
        if not (self.inner_thought or "").strip():
            raise ValueError("inner_thought 不得为空：请写出角色的内心推演")
        if self.action is None:
            raise ValueError("action 不得为空：请给出角色此刻采取的具体行动")
        if not (self.emotion or "").strip():
            raise ValueError("emotion 不得为空：请给出此刻的情绪")
        return self


class OOCVerdict(BaseModel):
    """一致性守卫判定。"""

    ooc: bool
    severity: Literal["none", "minor", "major"] = "none"
    violated_dimension: str | None = None
    reason: str | None = None
    suggested_fix: str | None = None


class DirectorDecision(BaseModel):
    """叙事导演的一次决策。

    各字段都带 before 校验器做宽容归一：LLM 对 schema 的遵循是概率性的
    （会返回字符串列表、字符串化的布尔值、对象列表等），
    严格的类型校验会让整个故事进程崩溃 —— 真实模型上实际发生过。
    """

    scene_update: dict[str, Any] = Field(default_factory=dict)
    dispatch: list[str] = Field(default_factory=list, description="本轮让哪些人物行动")
    dispatch_intents: dict[str, str] = Field(
        default_factory=dict,
        description="character_id → 本轮意图。导演告诉人物「为什么要现在行动」",
    )
    beat_guidance: str | None = None
    beat_completed: bool = Field(
        default=False,
        description="导演判断当前节拍是否已完成。节拍推进权在导演手里，不靠外部启发式",
    )
    next_beat_hint: str | None = Field(default=None, description="下一拍的方向预告")
    arbitration: list[dict] = Field(default_factory=list)
    notes: str | None = None

    @field_validator("arbitration", mode="before")
    @classmethod
    def _normalize_arbitration(cls, value: Any) -> Any:
        """模型有时把仲裁写成字符串列表，包成 {note: str}。"""
        if isinstance(value, str):
            return [{"note": value}] if value.strip() else []
        if isinstance(value, list):
            return [
                {"note": item} if isinstance(item, str) else item for item in value
            ]
        return value

    @field_validator("dispatch", mode="before")
    @classmethod
    def _normalize_dispatch(cls, value: Any) -> Any:
        """模型可能返回逗号分隔的字符串或对象列表。"""
        if isinstance(value, str):
            return [part.strip() for part in value.replace("、", ",").split(",") if part.strip()]
        if isinstance(value, list):
            out = []
            for item in value:
                if isinstance(item, str):
                    if item.strip():
                        out.append(item.strip())
                elif isinstance(item, dict):
                    # {"character_id": ..., "intent": ...} 形式
                    cid = item.get("character_id") or item.get("character") or item.get("name")
                    if cid:
                        out.append(str(cid))
            return out
        return value

    @field_validator("dispatch_intents", mode="before")
    @classmethod
    def _normalize_intents(cls, value: Any) -> Any:
        """模型可能返回 [{character_id, intent}] 对象列表。"""
        if isinstance(value, list):
            out: dict[str, str] = {}
            for item in value:
                if isinstance(item, dict):
                    cid = item.get("character_id") or item.get("character") or item.get("name")
                    intent = item.get("intent") or item.get("goal") or item.get("note")
                    if cid and intent:
                        out[str(cid)] = str(intent)
                elif isinstance(item, str):
                    pass  # 无法配对，忽略
            return out
        if isinstance(value, str):
            return {}
        return value

    @field_validator("beat_completed", mode="before")
    @classmethod
    def _normalize_bool(cls, value: Any) -> Any:
        """模型有时把布尔值写成字符串。"""
        if isinstance(value, str):
            return value.strip().lower() in ("true", "yes", "是", "1")
        return value

    @field_validator("scene_update", mode="before")
    @classmethod
    def _normalize_scene_update(cls, value: Any) -> Any:
        """模型偶尔把场景更新写成字符串（描述性文本）。"""
        if isinstance(value, str):
            return {"description": value} if value.strip() else {}
        return value


class SafetyVerdict(BaseModel):
    """内容安全判定。"""

    allowed: bool = True
    category: str | None = None
    reason: str | None = None
    redacted: bool = False
