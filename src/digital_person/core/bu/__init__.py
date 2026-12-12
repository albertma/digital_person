"""业务单元服务模块（Business Unit Services）—— BU-01 ~ BU-11。

每个服务是一个独立 folder，文件名直接对应它承载的内容：

- ``<模块名>_base.py`` —— **契约层**：DTO、抽象基类。BU 之间与 BU→FS 的依赖只走这一层。
- ``<模块名>.py``     —— **默认实现层**：可跑 Demo 的参考实现。

例如 ``bu/runtime/runtime_base.py`` 定义 ``CharacterRuntimeBase`` 等契约，
``bu/runtime/runtime.py`` 定义 ``CharacterRuntime`` 等实现。

这样替换实现（如换存储、换裁判模型、换检索后端）时，
上层（IS / app / eval）代码零改动。
"""

from digital_person.core.bu.character_card.character_card_base import COLLECTION, CharacterCardServiceBase
from digital_person.core.bu.character_card.character_card import CharacterCardService
from digital_person.core.bu.consistency_guard.consistency_guard_base import SEVERITY_ORDER, ConsistencyGuardBase
from digital_person.core.bu.consistency_guard.consistency_guard import ConsistencyGuard
from digital_person.core.bu.corpus.corpus_base import CorpusChunk, CorpusServiceBase
from digital_person.core.bu.corpus.corpus import CorpusService
from digital_person.core.bu.director.director_base import NarrativeDirectorBase
from digital_person.core.bu.director.director import NarrativeDirector
from digital_person.core.bu.distillation.distillation_base import DIMENSIONS, DistillationServiceBase
from digital_person.core.bu.distillation.distillation import DistillationService
from digital_person.core.bu.evaluation.evaluation_base import EvalReport, EvaluationServiceBase
from digital_person.core.bu.evaluation.evaluation import EvaluationService
from digital_person.core.bu.review.review_base import ReviewServiceBase
from digital_person.core.bu.review.review import ReviewService
from digital_person.core.bu.runtime.runtime_base import (
    CharacterRuntimeBase,
    PerceptionFilterBase,
    PersonaRendererBase,
)
from digital_person.core.bu.runtime.runtime import CharacterRuntime, PerceptionFilter, PersonaRenderer
from digital_person.core.bu.story_beats.story_beats_base import Beat, StoryBeatsServiceBase
from digital_person.core.bu.story_beats.story_beats import StoryBeatsService
from digital_person.core.bu.story_renderer.story_renderer_base import StoryRendererBase
from digital_person.core.bu.story_renderer.story_renderer import StoryRenderer
from digital_person.core.bu.world_state.world_state_base import WorldStateServiceBase
from digital_person.core.bu.world_state.world_state import WorldStateService

__all__ = [
    "COLLECTION",
    "DIMENSIONS",
    "SEVERITY_ORDER",
    "Beat",
    "CharacterCardService",
    "CharacterCardServiceBase",
    "CharacterRuntime",
    "CharacterRuntimeBase",
    "ConsistencyGuard",
    "ConsistencyGuardBase",
    "CorpusChunk",
    "CorpusService",
    "CorpusServiceBase",
    "DistillationService",
    "DistillationServiceBase",
    "EvalReport",
    "EvaluationService",
    "EvaluationServiceBase",
    "NarrativeDirector",
    "NarrativeDirectorBase",
    "PerceptionFilter",
    "PerceptionFilterBase",
    "PersonaRenderer",
    "PersonaRendererBase",
    "ReviewService",
    "ReviewServiceBase",
    "StoryBeatsService",
    "StoryBeatsServiceBase",
    "StoryRenderer",
    "StoryRendererBase",
    "WorldStateService",
    "WorldStateServiceBase",
]
