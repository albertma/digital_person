"""BU-03 人物卡管理 —— 抽象契约层。

人物卡是**唯一真相源**：发布即冻结版本，运行时只读。
默认实现见 `character_card.py`。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Protocol

from digital_person.contracts.character import CharacterCard

COLLECTION = "character_cards"


class CharacterCardRepoBase(Protocol):
    """BU-03 需要的最小仓储能力，由 FS-15 的 `CharacterCardRepo` 实现。

    契约放在 BU 侧：BU 只声明「我需要什么」，不反向依赖 FS 的实现层，
    具体仓储由组合根（`app/container.py`）注入。
    """

    def save_card(self, card: CharacterCard) -> CharacterCard: ...

    def delete_card(self, character_id: str) -> bool: ...

    def get_card(self, character_id: str) -> CharacterCard | None: ...

    def list_cards(self) -> list[CharacterCard]: ...

    def list_cards_by_work(self, work: str) -> list[CharacterCard]: ...


class CharacterCardServiceBase(ABC):
    """人物卡仓储契约。"""

    @abstractmethod
    def save(self, card: CharacterCard) -> CharacterCard:
        """保存（发布）人物卡。"""

    @abstractmethod
    def update(self, card: CharacterCard) -> CharacterCard:
        """更新人物卡（版本号自增）。"""

    @abstractmethod
    def delete(self, character_id: str) -> bool:
        """删除人物卡。"""

    @abstractmethod
    def get(self, character_id: str) -> CharacterCard | None:
        """按 id 取人物卡，不存在返回 None。"""

    @abstractmethod
    def require(self, character_id: str) -> CharacterCard:
        """按 id 取人物卡，不存在则抛 KeyError。"""

    @abstractmethod
    def list_by_work(self, work: str) -> list[CharacterCard]:
        """列出某部作品出的人物。"""

    @abstractmethod
    def list_all(self) -> list[CharacterCard]:
        """列出全部人物。"""

    @abstractmethod
    def get_snapshot(self, character_id: str, snapshot: str) -> CharacterCard | None:
        """按状态快照取人物卡（青年态 / 后期态）。"""
