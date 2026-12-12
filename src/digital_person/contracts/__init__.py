"""跨模块数据契约（Contracts）。

这些 Pydantic 模型是模块之间唯一的沟通语言：
- 上层（IS/BU）只依赖这里的类型，不依赖彼此的内部实现。
- 契约变更即接口变更，需要同步更新 docs/system-analysis-design.md 第 7 节。

与 `core/<layer>/<module>/<module>_base.py` 的区别：
- 本包（`contracts/`）定义**数据形状**——DTO、枚举、事件负载。
- `<module>_base.py` 定义**服务接口**——抽象基类与 Protocol，规定「有什么能力」。
两者配合使用：`<module>_base.py` 里的方法签名直接引用本包的 DTO。
"""

from digital_person.contracts.character import (
    Action,
    BehaviorStyle,
    CharacterCard,
    CharacterMeta,
    CoreTraits,
    Domain,
    Evidence,
    ExpressionStyle,
    Experience,
    Intellect,
    Relationship,
    SpeechExample,
    TimelineEvent,
    Worldview,
)
from digital_person.contracts.events import (
    DomainEvent,
    EventType,
)
from digital_person.contracts.output import (
    CharacterOutput,
    DirectorDecision,
    MemoryUpdate,
    OOCVerdict,
    Perception,
    SafetyVerdict,
)
from digital_person.contracts.world import (
    Clue,
    Fact,
    Scene,
    StorySpec,
    WorldState,
)

__all__ = [
    "Action",
    "BehaviorStyle",
    "CharacterCard",
    "CharacterMeta",
    "Clue",
    "CoreTraits",
    "DirectorDecision",
    "Domain",
    "DomainEvent",
    "EventType",
    "Evidence",
    "ExpressionStyle",
    "Experience",
    "Fact",
    "Intellect",
    "MemoryUpdate",
    "OOCVerdict",
    "Perception",
    "Relationship",
    "SafetyVerdict",
    "Scene",
    "SpeechExample",
    "StorySpec",
    "TimelineEvent",
    "WorldState",
    "Worldview",
]
