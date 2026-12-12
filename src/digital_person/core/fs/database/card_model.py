"""BU-03 人物卡存储 —— 表定义（model 层）。

人物卡以前只存在内存里（`InMemoryStore`）——
进程一退，用户在页面上确认保存的修改就没了。
既然人物卡是**运行时唯一真相源**，它必须落库。

所以这里登记 `character_cards` 表：
一份人物卡存成一行（`payload` 是卡片的 JSON），
另开几列放常用的标量（名称 / 版本），方便列表页直接查。
"""

from __future__ import annotations

import json
from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.core.fs.database.database_base import TableDefinition

TABLE_CARDS = "character_cards"


# ── 行 → 实体 ─────────────────────────────────────
def _upgrade_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """把**旧结构**的卡升级到当前契约。

    卡的结构会演进，而库里存着历史版本——
    读的时候必须能认出来，否则用户自己的卡直接打不开。

    目前唯一一处演进：``experience.known_cases``
    从 ``list[str]``（只有标题）变成 ``list[CaseStudy]``
    （标题 + 正文 + 证据）。

    旧数据是字符串，就当成「只有标题的桥段」——
    正文确实是那时候就没有的，不能凭空造。
    """
    exp = payload.get("experience")
    if not isinstance(exp, dict):
        return payload
    cases = exp.get("known_cases")
    if not isinstance(cases, list):
        return payload
    upgraded: list[Any] = []
    changed = False
    for item in cases:
        if isinstance(item, str):
            upgraded.append({"title": item, "detail": "", "evidence": []})
            changed = True
        else:
            upgraded.append(item)
    if changed:
        exp["known_cases"] = upgraded
    return payload


def row_to_card(row: Any) -> CharacterCard:
    """一行 → 人物卡。

    ``payload`` 存的是整张卡的 JSON——卡的结构会演进，
    用 JSON 存比拆成几十列更耐改。

    读的时候先做一次**结构升级**（见 :func:`_upgrade_payload`），
    这样历史上按旧契约存进去的卡还能打开。
    """
    payload = json.loads(row["payload"] or "{}")
    payload = _upgrade_payload(payload)
    return CharacterCard.model_validate(payload)


# ── DDL ───────────────────────────────────────────
CHARACTER_CARDS_DDL = """
CREATE TABLE IF NOT EXISTS character_cards (
    character_id TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    version      TEXT NOT NULL DEFAULT '1.0',
    payload      TEXT NOT NULL DEFAULT '{}',
    updated_at   TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_cards_name ON character_cards(name);
"""


# ── 表定义（登记到数据库模块） ─────────────────────
CARD_TABLES: tuple[TableDefinition, ...] = (
    TableDefinition(TABLE_CARDS, CHARACTER_CARDS_DDL, row_to_card),
)


def card_ddl() -> str:
    """人物卡相关的建表语句。"""
    return "\n".join(definition.ddl for definition in CARD_TABLES)
