"""FS-08 身份与会话 —— 默认实现（内存会话表）。"""

from __future__ import annotations

import uuid

from digital_person.core.fs.identity.identity_base import (
    IdentityServiceBase,
    ParticipationMode,
    Principal,
    Session,
)


class IdentityService(IdentityServiceBase):
    """FS-08 主实现（内存版）。"""

    def __init__(self) -> None:
        self._sessions: dict[str, Session] = {}

    def authenticate(self, api_key: str) -> Principal:
        # 骨架：任何非空 key 都通过；生产替换为 JWT / OAuth
        return Principal(user_id=f"user_{api_key[:8]}", roles=["user"])

    def open_session(
        self,
        user_id: str,
        mode: ParticipationMode = ParticipationMode.OBSERVER,
        player_character_id: str | None = None,
    ) -> Session:
        session = Session(
            session_id=f"sess_{uuid.uuid4().hex[:10]}",
            user_id=user_id,
            mode=mode,
            player_character_id=player_character_id,
        )
        self._sessions[session.session_id] = session
        return session

    def get_session(self, session_id: str) -> Session | None:
        return self._sessions.get(session_id)

    def set_mode(self, session_id: str, mode: ParticipationMode) -> Session:
        session = self._sessions[session_id]
        session.mode = mode
        return session
