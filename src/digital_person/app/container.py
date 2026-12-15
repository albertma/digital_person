"""依赖装配（Composition Root）—— 唯一负责"组装模块"的地方。

各模块之间不互相 import 具体实现，只在此处连线。
"""

from __future__ import annotations

from dataclasses import dataclass

from digital_person.core.bu.character_card import CharacterCardService
from digital_person.core.bu.character_library import CharacterLibraryService
from digital_person.core.bu.material_library import MaterialLibraryService
from digital_person.core.bu.consistency_guard import ConsistencyGuard
from digital_person.core.bu.corpus import CorpusService
from digital_person.core.bu.director import NarrativeDirector
from digital_person.core.bu.distillation import DistillationService
from digital_person.core.bu.evaluation import EvaluationService
from digital_person.core.bu.review import ReviewService
from digital_person.core.bu.story_renderer import StoryRenderer
from digital_person.core.bu.story_scenario import StoryScenarioService
from digital_person.core.bu.runtime import CharacterRuntime
from digital_person.core.bu.story_beats import StoryBeatsService
from digital_person.core.bu.world_state import WorldStateService
from digital_person.core.fs.event_bus import EventBus
from digital_person.core.fs.content_safety import ContentSafetyService
from digital_person.core.fs.feature_flags import AppConfig, FeatureFlags
from digital_person.core.fs.identity import IdentityService
from digital_person.core.fs.llm_gateway import LLMGateway, ModelRouter
from digital_person.core.fs.memory import MemoryService
from digital_person.core.fs.observability import Observability
from digital_person.core.fs.orchestration import OrchestrationEngine
from digital_person.core.fs.database import Database
from digital_person.core.fs.database.card_model import CARD_TABLES
from digital_person.core.fs.database.card_repo import CharacterCardRepo
from digital_person.core.fs.database.material_repo import MaterialRepo
from digital_person.core.fs.material_store import (
    MATERIAL_TABLES,
    MaterialStore,
    material_migrations,
)
from digital_person.core.fs.rag_store import SqliteRagStore
from digital_person.core.fs.chapter_profile_store import (
    ChapterProfileRepo,
    ChapterProfileStore,
    SCAN_PROFILE_TABLES,
    chapter_profile_migrations,
)
from digital_person.core.fs.relation_store import (
    RELATION_TABLES,
    RelationRepo,
    RelationStore,
    relation_migrations,
)
from digital_person.core.fs.scan_store import (
    SCAN_TABLES,
    ScanRepo,
    ScanStore,
    scan_migrations,
)
from digital_person.core.fs.storage import InMemoryStore
from digital_person.core.fs.structured_output import StructuredOutputService
from digital_person.core.fs.vector import VectorService
from digital_person.core.integration import (
    APIGateway,
    ChapterProfileService,
    CharacterIngestionService,
    CharacterProfileService,
    CharacterScanService,
    MaterialManagementService,
    DistillationPipeline,
    InteractionService,
    ParticipationService,
    RealtimeStreamService,
    ReviewConsoleService,
    OptionsService,
    RelationGraphService,
    ScenarioCatalogService,
    SessionOrchestrationService,
    StoryImprovisationService,
)


@dataclass
class Application:
    """组装好的应用实例。"""

    # FS
    bus: EventBus
    obs: Observability
    store: InMemoryStore
    database: Database
    config: AppConfig
    rag_store: SqliteRagStore
    material_store: MaterialStore
    scan_store: ScanStore
    chapter_profile_store: ChapterProfileStore
    relation_store: RelationStore
    materials: MaterialLibraryService
    vectors: VectorService
    memory: MemoryService
    gateway: LLMGateway
    structured: StructuredOutputService
    engine: OrchestrationEngine
    identity: IdentityService
    safety: ContentSafetyService
    flags: FeatureFlags

    # BU
    corpus: CorpusService
    distillation: DistillationService
    cards: CharacterCardService
    library: CharacterLibraryService
    material_library: MaterialLibraryService
    runtime: CharacterRuntime
    guard: ConsistencyGuard
    world: WorldStateService
    beats: StoryBeatsService
    scenarios: StoryScenarioService
    director: NarrativeDirector
    renderer: StoryRenderer
    evaluation: EvaluationService
    review: ReviewService

    # IS
    interaction: InteractionService
    story: StoryImprovisationService
    catalog: ScenarioCatalogService
    options: OptionsService
    profiles: CharacterProfileService
    ingestion: CharacterIngestionService
    material_service: MaterialManagementService
    scan: CharacterScanService
    chapter_profile: ChapterProfileService
    relations: RelationGraphService
    pipeline: DistillationPipeline
    participation: ParticipationService
    realtime: RealtimeStreamService
    sessions: SessionOrchestrationService
    review_console: ReviewConsoleService
    api: APIGateway


def build_application(
    providers: dict[str, object] | None = None,
    config: AppConfig | None = None,
) -> Application:
    """构建应用。默认使用 Mock Provider，离线可跑。"""
    from digital_person.app.mock_provider import MockProvider

    config = config or AppConfig()

    # ── FS ─────────────────────────────────────
    bus = EventBus()
    obs = Observability()
    store = InMemoryStore()
    # ── 数据库模块（FS-15）────────────────────
    # 全项目唯一的数据库入口：持有唯一连接，
    # 各业务模块注册自己的表与仓储，共享同一个事务边界。
    database = Database(config.db_path or ":memory:")
    database.register_models(MATERIAL_TABLES)
    database.register_models(CARD_TABLES)
    database.register_models(SCAN_TABLES)
    database.register_models(SCAN_PROFILE_TABLES)
    database.register_models(RELATION_TABLES)
    database.register_repo("material", lambda: MaterialRepo(database.connection))
    database.register_repo("card", lambda: CharacterCardRepo(database.connection))
    database.register_repo("scan", lambda: ScanRepo(database.connection))
    database.register_repo(
        "chapter_profile", lambda: ChapterProfileRepo(database.connection)
    )
    database.register_repo(
        "relation", lambda: RelationRepo(database.connection)
    )
    for migration in material_migrations():
        database.register_migration(migration)
    for migration in scan_migrations():
        database.register_migration(migration)
    for migration in chapter_profile_migrations():
        database.register_migration(migration)
    for migration in relation_migrations():
        database.register_migration(migration)
    database.initialize()

    rag_store = SqliteRagStore(database)
    material_store = MaterialStore(database.repo("material"))
    scan_store = ScanStore(database.repo("scan"))
    chapter_profile_store = ChapterProfileStore(
        database.repo("chapter_profile")
    )
    relation_store = RelationStore(database.repo("relation"))
    # 资料管理：落盘副本目录与数据库同源
    materials = MaterialLibraryService(
        material_store, storage_dir=material_storage_dir(config.db_path)
    )
    vectors = VectorService()
    memory = MemoryService(vectors)

    if providers is None:
        providers = {"mock": MockProvider("mock"), "mock-quality": MockProvider("mock-quality"), "mock-fast": MockProvider("mock-fast")}

    router = ModelRouter(
        routing={"quality": [config.model_quality], "fast": [config.model_fast]},
        default=config.model_quality,
    )
    gateway = LLMGateway(providers=providers, router=router, bus=bus, obs=obs)  # type: ignore[arg-type]
    structured = StructuredOutputService(gateway)
    engine = OrchestrationEngine()
    identity = IdentityService()
    safety = ContentSafetyService()
    flags = FeatureFlags(config)

    # ── BU ─────────────────────────────────────
    corpus = CorpusService(store, vectors)
    distillation = DistillationService(corpus, vectors, structured)
    cards = CharacterCardService(database.repo("card"))
    library = CharacterLibraryService(rag_store, structured)
    runtime = CharacterRuntime(cards, structured, memory, vectors, obs=obs)
    guard = ConsistencyGuard(cards, structured, enabled=config.ooc_guard_enabled)

    def _resolve_character_name(name: str) -> str | None:
        """人物名 / 别名 / 简称 → character_id。供世界状态归一化 known_to。

        模型常填简称（"福尔摩斯" 而非 "夏洛克·福尔摩斯"），
        因此除了精确匹配，还要支持包含关系。
        """
        if not name:
            return None
        for card in cards.list_all():
            if name == card.meta.character_id or name == card.meta.name:
                return card.meta.character_id
            if name in (card.meta.aliases or []):
                return card.meta.character_id
        # 模糊匹配：包含关系（如 "福尔摩斯" ⊂ "夏洛克·福尔摩斯"）
        for card in cards.list_all():
            candidates = [card.meta.name, *(card.meta.aliases or [])]
            if any(name and name in c for c in candidates):
                return card.meta.character_id
        return None

    world = WorldStateService(store, bus, name_resolver=_resolve_character_name)
    beats = StoryBeatsService(store)
    scenarios = StoryScenarioService()
    director = NarrativeDirector(cards, beats, structured)
    renderer = StoryRenderer(store)
    evaluation = EvaluationService(cards, guard)
    review = ReviewService(store)

    # ── IS ─────────────────────────────────────
    interaction = InteractionService(
        runtime, guard, cards, memory, safety, bus, config.show_inner_thought
    )
    story = StoryImprovisationService(
        director,
        runtime,
        guard,
        world,
        beats,
        cards,
        memory,
        renderer,
        bus,
        store,
        config.show_inner_thought,
        config.allow_canon_deviation,
        config.max_story_steps,
    )
    pipeline = DistillationPipeline(corpus, distillation, review, evaluation, cards, engine)
    review_console = ReviewConsoleService(engine, pipeline, review, cards, corpus)
    participation = ParticipationService()
    realtime = RealtimeStreamService(bus)
    sessions = SessionOrchestrationService(identity, participation)
    catalog = ScenarioCatalogService(scenarios, beats)
    options = OptionsService()
    profiles = CharacterProfileService(cards)
    relations = RelationGraphService(
        relation_store,
        material_store,
        chapter_profile_store,
        character_exists=lambda cid: (
            material_store.get_character(cid) is not None
            or cards.get(cid) is not None
        ),
    )
    ingestion = CharacterIngestionService(
        library,
        cards,
        scan_store=scan_store,
        relation_store=relation_store,
        relation_service=relations,
    )
    api = APIGateway(interaction, story, pipeline, identity, participation)
    chapter_profile = ChapterProfileService(
        chapter_profile_store,
        scan_store,
        material_store,
        structured,
        concurrency=config.scan_concurrency,
        relation_store=relation_store,
        relation_service=relations,
        kind_retry_limit=config.scan_kind_retry_limit,
    )

    return Application(
        bus=bus,
        obs=obs,
        store=store,
        database=database,
        config=config,
        rag_store=rag_store,
        material_store=material_store,
        scan_store=scan_store,
        chapter_profile_store=chapter_profile_store,
        relation_store=relation_store,
        materials=materials,
        vectors=vectors,
        memory=memory,
        gateway=gateway,
        structured=structured,
        engine=engine,
        identity=identity,
        safety=safety,
        flags=flags,
        corpus=corpus,
        distillation=distillation,
        cards=cards,
        library=library,
        material_library=materials,
        runtime=runtime,
        guard=guard,
        world=world,
        beats=beats,
        scenarios=scenarios,
        director=director,
        renderer=renderer,
        evaluation=evaluation,
        review=review,
        interaction=interaction,
        story=story,
        catalog=catalog,
        options=options,
        profiles=profiles,
        ingestion=ingestion,
        material_service=MaterialManagementService(
            materials,
            scan_store=scan_store,
            chapter_profile=chapter_profile,
            chapter_profile_store=chapter_profile_store,
            relation_store=relation_store,
        ),
        scan=CharacterScanService(scan_store, material_store, structured),
        chapter_profile=chapter_profile,
        relations=relations,
        pipeline=pipeline,
        participation=participation,
        realtime=realtime,
        sessions=sessions,
        review_console=review_console,
        api=api,
    )


def material_storage_dir(db_path: str) -> str:
    """资料原文件的落盘目录。

    与数据库同源：``<db 所在目录>/materials``。
    内存库时用**独立**的临时目录——必须是独立的：
    共享同一个目录会让并行/相邻的测试互相删对方的落盘副本。
    """
    import tempfile
    from pathlib import Path

    if not db_path or db_path == ":memory:":
        return tempfile.mkdtemp(prefix="digital_person_materials_")
    return str(Path(db_path).resolve().parent / "materials")
