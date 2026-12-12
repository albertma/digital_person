"""共享测试夹具。"""

from __future__ import annotations

import pytest

from digital_person.app.container import Application, build_application
from digital_person.app.fixtures import ALL_CARDS


@pytest.fixture()
def app() -> Application:
    application = build_application()
    for card in ALL_CARDS:
        application.cards.save(card)
        application.distillation.build_knowledge_index(card)
    return application
