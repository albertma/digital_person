"""基础服务模块（Foundation Services）—— FS-01 ~ FS-11。

每个服务是一个独立 folder，文件名直接对应它承载的内容：

- ``<模块名>_base.py`` —— **契约层**：DTO、Protocol、抽象基类。业务层只依赖这一层。
- ``<模块名>.py``     —— **默认实现层**：零依赖、可跑 Demo 的参考实现。

例如 ``fs/storage/storage_base.py`` 定义 ``StorageBase``（存储契约），
``fs/storage/storage.py`` 定义 ``InMemoryStore``（默认内存实现）。

这样替换底层（PostgreSQL / Redis / OpenTelemetry / Qdrant）时，
业务层代码零改动 —— 这是"依赖只能向下"原则的直接落地。
"""

from digital_person.core.fs.content_safety.content_safety_base import ContentSafetyServiceBase
from digital_person.core.fs.content_safety.content_safety import ContentSafetyService
from digital_person.core.fs.event_bus.event_bus_base import EventBusBase, Handler
from digital_person.core.fs.event_bus.event_bus import EventBus
from digital_person.core.fs.feature_flags.feature_flags_base import AppConfig, FeatureFlagsBase
from digital_person.core.fs.feature_flags.feature_flags import FeatureFlags
from digital_person.core.fs.identity.identity_base import (
    IdentityServiceBase,
    ParticipationMode,
    Principal,
    Session,
)
from digital_person.core.fs.identity.identity import IdentityService
from digital_person.core.fs.llm_gateway.llm_gateway_base import (
    LLMGatewayBase,
    LLMMessage,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    ModelRouterBase,
    parse_json,
)
from digital_person.core.fs.llm_gateway.llm_gateway import (
    LLMSafetyFilter,
    LLMGateway,
    ModelRouter,
)
from digital_person.core.fs.memory.memory_base import MemoryEntry, MemoryServiceBase, MemoryType
from digital_person.core.fs.memory.memory import MemoryService
from digital_person.core.fs.observability.observability_base import ObservabilityBase
from digital_person.core.fs.observability.observability import Observability
from digital_person.core.fs.orchestration.orchestration_base import (
    Checkpoint,
    NodeFn,
    OrchestrationEngineBase,
    Workflow,
)
from digital_person.core.fs.orchestration.orchestration import OrchestrationEngine
from digital_person.core.fs.storage.storage_base import Collection, Repository, StorageBase
from digital_person.core.fs.storage.storage import InMemoryStore
from digital_person.core.fs.structured_output.structured_output_base import StructuredOutputServiceBase
from digital_person.core.fs.structured_output.structured_output import StructuredOutputService
from digital_person.core.fs.vector.vector_base import (
    Document,
    Hit,
    VectorIndexBase,
    VectorServiceBase,
)
from digital_person.core.fs.vector.vector import VectorIndex, VectorService

__all__ = [
    "AppConfig",
    "Checkpoint",
    "Collection",
    "ContentSafetyService",
    "ContentSafetyServiceBase",
    "Document",
    "EventBus",
    "EventBusBase",
    "FeatureFlags",
    "FeatureFlagsBase",
    "Handler",
    "Hit",
    "IdentityService",
    "IdentityServiceBase",
    "InMemoryStore",
    "LLMGateway",
    "LLMGatewayBase",
    "LLMMessage",
    "LLMProvider",
    "LLMRequest",
    "LLMResponse",
    "LLMSafetyFilter",
    "MemoryEntry",
    "MemoryService",
    "MemoryServiceBase",
    "MemoryType",
    "ModelRouter",
    "ModelRouterBase",
    "NodeFn",
    "Observability",
    "ObservabilityBase",
    "OrchestrationEngine",
    "OrchestrationEngineBase",
    "ParticipationMode",
    "Principal",
    "Repository",
    "Session",
    "StorageBase",
    "StructuredOutputService",
    "StructuredOutputServiceBase",
    "VectorIndex",
    "VectorIndexBase",
    "VectorService",
    "VectorServiceBase",
    "Workflow",
    "parse_json",
]
