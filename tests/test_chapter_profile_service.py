"""IS-14 章节优先的人物特性提取 —— 编排层测试。"""

from __future__ import annotations

import re

import pytest

from digital_person.app.container import build_application
from digital_person.contracts.library import CharacterEntry, Material

BOOK = """第一章　一位重要的旅客

波洛在阿勒颇月台与杜波斯克中尉告别后登上陶鲁斯快车。他给列车员小费，确认在伊斯坦布尔下车。
“你很谨慎，我的老朋友。”“一次只应该前进一步。”波洛说。

第二章　托凯琳旅馆

波洛在托凯琳旅馆收到电报，决定当晚乘东方快车。他与旧识鲍克先生相认并交谈。
“完全有可能。”他说。他不喜欢雷切特的相貌。

第三章　雪

列车被困雪堆，波洛夜里又见红睡衣女人一闪而逝。清晨他得知雷切特被刺死。
“一次只应该前前进。我们还没有确凿的证据。”他说。
"""


@pytest.fixture()
def app(tmp_path):
    app = build_application()
    app.material_store.upsert_character(
        CharacterEntry(
            character_id="poirot", name="赫尔克里·波洛", aliases=["波洛"]
        )
    )
    app.material_store.add_material(
        Material(
            material_id="m1", title="测试书", content=BOOK, word_count=len(BOOK)
        )
    )
    app.material_store.link_character("m1", "poirot")
    return app


# ── 主流程 ──────────────────────────────────────────


@pytest.mark.asyncio
async def test_run_produces_chapter_profiles(app):
    """跑完一次，每章都该有档案。"""
    job = await app.chapter_profile.run("poirot")
    assert job.status == "done", job.error

    profiles = app.chapter_profile_store.list_profiles("poirot", "m1")
    assert len(profiles) == 3
    assert all(p.story_line for p in profiles)
    assert [p.chapter_no for p in profiles] == [1, 2, 3]


@pytest.mark.asyncio
async def test_run_writes_character_storyline_in_chapter_order(app):
    """人物故事线写入 profile_throughline，章号按书中顺序。"""
    await app.chapter_profile.run("poirot")
    facts = app.material_store.list_facts("poirot", source_kind="scan")
    lines = [f for f in facts if f.category == "profile_throughline"]
    assert lines, [f.category for f in facts]
    match = re.search(r"（第([^）]*)章）", lines[0].detail)
    assert match, lines[0].detail
    chapters = [int(x) for x in re.findall(r"\d+", match.group(1))]
    assert chapters == sorted(chapters) and chapters, chapters


@pytest.mark.asyncio
async def test_run_keeps_personality_and_behavior_separate(app):
    """性格与行为习惯是两个维度：前者是特质，后者是可观察的动作。"""
    await app.chapter_profile.run("poirot")
    facts = app.material_store.list_facts("poirot", source_kind="scan")
    categories = {f.category for f in facts}
    assert {"trait", "behavior_habit"} <= categories, categories

    observations = app.chapter_profile_store.list_observations(
        "poirot", material_id="m1"
    )
    kinds = {o.kind.value for o in observations}
    assert {"trait", "behavior_habit"} <= kinds, kinds


@pytest.mark.asyncio
async def test_merge_writes_behavior_habits_and_strengths(app):
    """合并后：行为习惯进 behavior_style，长短处进表格（saved_dimensions）。"""
    await app.chapter_profile.run("poirot")
    app.cards.save(app.library.build_card("poirot"))
    await app.ingestion.merge_preview("poirot")
    await app.ingestion.merge_apply("poirot")

    saved = app.cards.get("poirot")
    assert saved.behavior_style.micro_actions, "行为习惯没有写进人物卡"

    detail = app.ingestion.detail("poirot")
    groups = {g["key"]: g for g in detail["saved_dimensions"]}
    assert groups["behavior_habit"]["items"]
    assert groups["strength"]["items"]
    assert groups["weakness"]["items"]
    # 同名长短处不能重复（「善于观察」与「善于观察：说明」是同一条）
    for key in ("strength", "weakness"):
        names = [i["name"].split("：")[0] for i in groups[key]["items"]]
        assert len(names) == len(set(names)), names


@pytest.mark.asyncio
async def test_run_writes_strength_and_weakness_facts(app):
    """长处 / 短处作为独立类别落进 scan 事实，供合并流程消费。"""
    await app.chapter_profile.run("poirot")
    facts = app.material_store.list_facts("poirot", source_kind="scan")
    categories = {f.category for f in facts}
    assert "strength" in categories, categories
    assert "weakness" in categories, categories
    for f in facts:
        if f.category in ("strength", "weakness"):
            assert f.title and f.fact_id


@pytest.mark.asyncio
async def test_run_writes_book_synopsis_in_chapter_order(app):
    """逐章故事脉络要汇总成全书梗概，按章节顺序落 story_synopsis。"""
    job = await app.chapter_profile.run("poirot")
    assert job.status == "done", job.error

    facts = app.material_store.list_facts("poirot", source_kind="scan")
    synopses = [f for f in facts if f.category == "story_synopsis"]
    assert len(synopses) == 1, [f.category for f in facts]
    text = synopses[0].detail
    assert len(text) > 20
    first = text.find("阿勒颇")
    second = text.find("托凯琳")
    assert first >= 0 and second > first, text
    # 梗概也要带逐字依据
    assert synopses[0].evidence


@pytest.mark.asyncio
async def test_run_saves_book_chapter_summaries_and_story_flow(app):
    """每本书要有分章节故事摘要 + 总体故事流程，并保存到数据库。"""
    job = await app.chapter_profile.run("poirot")
    assert job.status == "done", job.error

    chapters = app.chapter_profile_store.list_book_chapter_summaries("m1")
    assert [c.chapter_no for c in chapters] == [1, 2, 3]
    assert all(c.chapter_title for c in chapters)
    assert all(c.summary for c in chapters)
    assert all(c.turning_point for c in chapters)

    flow = app.chapter_profile_store.get_book_story_flow("m1")
    assert flow is not None
    assert flow.title == "测试书"
    assert flow.synopsis and len(flow.synopsis) > 20
    assert flow.key_points, "总体故事流程要有按顺序的关键节点"
    # 三章按顺序串起来
    text = flow.synopsis
    assert text.find("阿勒颇") >= 0 and text.find("托凯琳") > text.find("阿勒颇")


@pytest.mark.asyncio
async def test_book_story_is_restored_from_database(tmp_path):
    """重新打开同一数据库，书级故事摘要/流程还在，不依赖内存缓存。"""
    from digital_person.contracts.library import CharacterEntry, Material
    from digital_person.core.fs.feature_flags import AppConfig

    db = tmp_path / "story.db"
    first = build_application(config=AppConfig(db_path=str(db)))
    first.material_store.upsert_character(
        CharacterEntry(character_id="poirot", name="赫尔克里·波洛")
    )
    first.material_store.add_material(
        Material(material_id="m1", title="测试书", content=BOOK, word_count=len(BOOK))
    )
    first.material_store.link_character("m1", "poirot")
    await first.chapter_profile.run("poirot")

    second = build_application(config=AppConfig(db_path=str(db)))
    # 新实例不跑扫描，直接读库里的书级数据
    assert len(second.chapter_profile_store.list_book_chapter_summaries("m1")) == 3
    flow = second.chapter_profile_store.get_book_story_flow("m1")
    assert flow is not None and flow.synopsis and flow.key_points
    story = second.chapter_profile.book_story("m1")
    assert len(story["chapters"]) == 3
    assert story["flow"]["synopsis"] == flow.synopsis


@pytest.mark.asyncio
async def test_book_story_backfills_from_existing_profiles(app):
    """旧库只有章级档案时，首次读取自动回填并落库。"""
    await app.chapter_profile.run("poirot")
    app.chapter_profile_store.delete_book_story("m1")
    assert app.chapter_profile_store.list_book_chapter_summaries("m1") == []
    assert app.chapter_profile_store.get_book_story_flow("m1") is None

    story = app.chapter_profile.book_story("m1")
    assert len(story["chapters"]) == 3
    assert story["chapters"][0]["summary"]
    assert story["flow"]["synopsis"]
    assert story["flow"]["key_points"]
    # 回填结果确实写回数据库
    assert len(app.chapter_profile_store.list_book_chapter_summaries("m1")) == 3
    assert app.chapter_profile_store.get_book_story_flow("m1") is not None


@pytest.mark.asyncio
async def test_run_writes_scan_facts(app):
    """聚合结果要落进现有事实通道（source_kind='scan'）。"""
    await app.chapter_profile.run("poirot")
    facts = app.material_store.list_facts("poirot", source_kind="scan")
    assert facts, "应该有 scan 事实"
    categories = {f.category for f in facts}
    assert categories & {"values", "worldview", "life_philosophy", "trait"}
    # fact_id 是主键：留空会让 N 条结论互相覆盖只剩 1 条（真实踩过）。
    assert all(f.fact_id for f in facts), "fact_id 不能为空"
    assert len({f.fact_id for f in facts}) == len(facts), "fact_id 必须互不相同"


@pytest.mark.asyncio
async def test_facts_written_after_each_chapter(app):
    """每章解析结束就落聚合事实，不等全书跑完。"""
    job_id = "profile_incremental"
    facts_at_chapter: list[int] = []

    def listener(payload: dict) -> None:
        if payload.get("event") == "scan.chapter_ok":
            facts_at_chapter.append(
                len(app.material_store.list_facts("poirot", source_kind="scan"))
            )

    app.chapter_profile.subscribe(job_id, listener)
    job = await app.chapter_profile.run("poirot", job_id=job_id)
    assert job.status == "done", job.error
    assert len(facts_at_chapter) == 3
    assert all(n > 0 for n in facts_at_chapter), facts_at_chapter


@pytest.mark.asyncio
async def test_run_reports_coverage(app):
    """覆盖度要能看到章数与各类观察项数。"""
    job = await app.chapter_profile.run("poirot")
    cov = job.coverage
    assert cov is not None
    assert cov.chapters_total == 3
    assert cov.chapters_profiled == 3
    # 全部成功时缺章必须是空——早期版本集合运算写反，
    # 全成功反而把每一章都列成缺章。
    assert cov.chapters_missed == []
    assert cov.observation_counts
    assert cov.total_scenes > 0


@pytest.mark.asyncio
async def test_run_emits_chapter_progress(app):
    """逐章事件必须带 index/total，前端才能显示进度与剩余章数。"""
    job_id = "profile_progress_test"
    events: list[dict] = []
    app.chapter_profile.subscribe(job_id, lambda payload: events.append(payload))

    job = await app.chapter_profile.run("poirot", job_id=job_id)
    assert job.status == "done", job.error

    discovered = [e for e in events if e["event"] == "scan.chapters_discovered"]
    assert discovered and discovered[0]["chapters_total"] == 3

    done = [e for e in events if e["event"] == "scan.chapter_ok"]
    assert len(done) == 3
    assert sorted(e["index"] for e in done) == [1, 2, 3]
    assert all(e["total"] == 3 for e in done)


@pytest.mark.asyncio
async def test_rescan_reuses_cached_chapters(app):
    """重扫命中缓存 → 不再调模型。"""
    await app.chapter_profile.run("poirot")

    calls = {"n": 0}
    original = app.chapter_profile.structured.generate

    async def _spy(model, prompt, system="", **kwargs):
        calls["n"] += 1
        return await original(model, prompt, system=system, **kwargs)

    app.chapter_profile.structured.generate = _spy
    try:
        job = await app.chapter_profile.run("poirot")
    finally:
        app.chapter_profile.structured.generate = original

    assert job.status == "done", job.error
    assert calls["n"] == 0, "重扫不该再调模型"
    assert job.cached_chapters == 3


@pytest.mark.asyncio
async def test_rescan_does_not_duplicate_facts(app):
    """重扫先清后写——不能出现两轮的叠加。"""
    await app.chapter_profile.run("poirot")
    first = app.material_store.list_facts("poirot", source_kind="scan")
    await app.chapter_profile.run("poirot")
    second = app.material_store.list_facts("poirot", source_kind="scan")
    assert len(first) == len(second)


@pytest.mark.asyncio
async def test_run_emits_progress_events(app):
    """SSE 事件要能推出去。

    注意：每次 ``run`` 生成新的 job_id，所以要先订阅再跑。
    """
    events: list[dict] = []
    app.chapter_profile.subscribe("job_test", events.append)
    await app.chapter_profile.run("poirot", job_id="job_test")
    names = {e.get("event") for e in events}
    assert "scan.finished" in names
    assert "scan.material_started" in names


@pytest.mark.asyncio
async def test_run_fails_without_materials(app):
    """没关联资料 → 明确失败，不静默。"""
    app.material_store.upsert_character(
        CharacterEntry(character_id="empty", name="某人")
    )
    job = await app.chapter_profile.run("empty")
    assert job.status == "failed"
    assert "资料" in job.error


# ── 事实通道复用 ────────────────────────────────────


@pytest.mark.asyncio
async def test_facts_are_confirmable_into_card(app):
    """scan 事实要能被现有的人工确认链路保存进人物卡。

    这是「只换抽取这一步、下游零改动」的验证点。
    """
    await app.chapter_profile.run("poirot")
    facts = app.material_store.list_facts("poirot", source_kind="scan")
    assert facts

    app.ingestion.save_extracted(
        "poirot",
        [
            {
                "category": f.category,
                "title": f.title,
                "detail": f.detail,
                "evidence": f.evidence,
            }
            for f in facts
        ],
    )

    card = app.cards.get("poirot")
    assert card is not None
    assert card.worldview.values or card.worldview.worldview


# ── 标题漂移与归并（Stage ③.5）─────────────────────


@pytest.mark.asyncio
async def test_title_drift_without_merge_falls_to_weak(app):
    """标题逐章漂移且不归并 → 三类习惯全部落入弱区。

    这是真实链路的复现：全本实测（glm-5.3，32 章 529 条观察）
    零个标题组复现 ≥2 章——Mock 曾经每章给同一标题，测不出这条。
    """
    # 关掉归并：恒等映射
    async def _identity(kind, titles):
        return {}

    app.chapter_profile.canonicalizer.canonicalize = _identity
    await app.chapter_profile.run("poirot")

    facts = app.material_store.list_facts("poirot", source_kind="scan")
    categories = {f.category for f in facts}
    assert "speech_habit" not in categories
    assert "thinking_habit" not in categories
    assert "trait" not in categories


@pytest.mark.asyncio
async def test_title_drift_merged_into_formal_facts(app):
    """同义标题归并后 → 习惯以规范标题转正，复现章数按合并后计。"""
    await app.chapter_profile.run("poirot")

    facts = app.material_store.list_facts("poirot", source_kind="scan")
    categories = {f.category for f in facts}
    # 三类习惯都在——漂移没有再把它们挡在门槛外
    assert "speech_habit" in categories
    assert "thinking_habit" in categories
    assert "trait" in categories

    # 规范标题必须是观察项里真实出现过的标题（模型不能自造新词）
    observed = {o.title for o in app.chapter_profile_store.list_observations("poirot")}
    for f in facts:
        if f.category in ("speech_habit", "thinking_habit", "trait"):
            assert f.title in observed, f"规范标题不在观察项里: {f.title}"

    # 证据来自多章（合并后复现 ≥2 章）——以 speech_habit 为例
    speech = [f for f in facts if f.category == "speech_habit"]
    assert speech
    merged = [f for f in speech if "（复现于 3 章）" in f.detail]
    assert merged, "合并后的习惯应覆盖 3 章"


@pytest.mark.asyncio
async def test_rescan_reuses_canonicalization_cache(app):
    """重扫：标题归并走进程内缓存，零模型调用（与章节缓存同一标准）。"""
    await app.chapter_profile.run("poirot")

    calls = {"n": 0}
    original = app.chapter_profile.structured.generate

    async def _spy(model, prompt, system="", **kwargs):
        calls["n"] += 1
        return await original(model, prompt, system=system, **kwargs)

    app.chapter_profile.structured.generate = _spy
    try:
        job = await app.chapter_profile.run("poirot")
    finally:
        app.chapter_profile.structured.generate = original

    assert job.status == "done", job.error
    assert calls["n"] == 0, "重扫不该再调模型（含标题归并）"


# ── 引文补抄（增量）─────────────────────────────────


@pytest.mark.asyncio
async def test_backfill_quotes_restores_evidence(app):
    """库里有观察项没引文 → 补抄把逐字引文补回来。

    这是实测踩过的坑：``list_profiles`` 返回的档案**不带观察项**
    （在另一张表里），直接读 ``profile.observations`` 永远是空的，
    补抄会静默变成空操作。必须按章号从观察项表取。
    """
    job = await app.chapter_profile.run("poirot")
    assert job.status == "done", job.error

    # 人为清空第 1 章观察项的引文——模拟「模型第一轮没给引文」
    profiles = app.chapter_profile_store.list_profiles("poirot", "m1")
    p1 = [p for p in profiles if p.chapter_no == 1][0]
    obs = app.chapter_profile_store.list_observations_for_chapter(
        "poirot", "m1", 1
    )
    assert obs, "第 1 章应有观察项"
    for o in obs:
        o.quote = ""
    app.chapter_profile_store.replace_profile(p1, obs)

    cleared = app.chapter_profile_store.list_observations_for_chapter(
        "poirot", "m1", 1
    )
    assert all(not o.quote for o in cleared), "清空后应无引文"

    report = await app.chapter_profile.backfill_quotes("poirot")
    assert report["requested"] > 0, "应有观察项请求补抄"
    assert report["filled"] > 0, "应有观察项补成"

    final = app.chapter_profile_store.list_observations_for_chapter(
        "poirot", "m1", 1
    )
    assert any(o.quote for o in final), "补抄后引文应回来"


@pytest.mark.asyncio
async def test_backfill_quotes_noop_when_all_quoted(app):
    """全部有引文时不发模型调用、不动库。"""
    job = await app.chapter_profile.run("poirot")
    assert job.status == "done"

    import digital_person.core.fs.structured_output.structured_output as so

    calls = {"n": 0}
    orig = app.structured.generate

    async def _spy(model, prompt, system="", **kw):
        calls["n"] += 1
        return await orig(model, prompt, system=system, **kw)

    app.structured.generate = _spy
    try:
        report = await app.chapter_profile.backfill_quotes("poirot")
    finally:
        app.structured.generate = orig
    assert calls["n"] == 0, "无事可补时不应调模型"
    assert report["filled"] == 0


# ── Stage Ⅳ：章节总纲 ────────────────────────────────


@pytest.mark.asyncio
async def test_run_synthesizes_overview_from_chapters(app):
    """分章内容汇总起来再总结一次 → 人物总纲 + 行事主线。

    这是章节优先链路与事件优先链路的**对齐点**：
    没有这一步，章节链路产出的人物卡只有维度、没有总纲。
    """
    job = await app.chapter_profile.run("poirot")
    assert job.status == "done", job.error
    assert job.profile_status in ("done", "partial"), job.profile_status

    facts = app.material_store.list_facts("poirot")
    overviews = [f for f in facts if f.category == "profile_overview"]
    lines = [f for f in facts if f.category == "profile_throughline"]
    assert overviews, "应产出人物总纲"
    assert lines, "应产出行事主线"
    assert overviews[0].detail.strip(), "总纲正文不能为空"
    for line in lines:
        assert line.title.strip()
        assert line.detail.strip(), "主线因果链不能为空"


@pytest.mark.asyncio
async def test_overview_facts_are_shown_in_scan_draft(app):
    """总纲要出现在「抽取内容」区（按 scan 类别分组），前端才能编辑它。"""
    await app.chapter_profile.run("poirot")
    detail = app.ingestion.detail("poirot")
    groups = detail["facts_by_scan_category"]
    assert "profile_overview" in groups, "总纲应出现在抽取结果分组里"
    assert "profile_throughline" in groups, "行事主线应出现在抽取结果分组里"
    assert groups["profile_overview"][0]["detail"].strip()


@pytest.mark.asyncio
async def test_saving_scan_draft_writes_overview_into_card(app):
    """点「保存到人物卡」→ 总纲要真的进人物卡 profile.overview。"""
    await app.chapter_profile.run("poirot")
    detail = app.ingestion.detail("poirot")
    groups = detail["facts_by_scan_category"]

    items = []
    for cat, rows in groups.items():
        for r in rows:
            items.append(
                {
                    "category": cat,
                    "title": r.get("title") or "",
                    "detail": r.get("detail") or "",
                    "evidence": r.get("evidence") or [],
                    "material_id": r.get("material_id"),
                }
            )
    res = app.ingestion.save_extracted("poirot", items)
    card = res["card"]
    assert card["profile"]["overview"].strip(), "总纲应写进人物卡 profile.overview"
    assert card["profile"]["throughlines"], "行事主线应写进人物卡 profile.throughlines"


@pytest.mark.asyncio
async def test_rescan_does_not_recall_overview_model(app):
    """重扫时总纲走进程内缓存——不再调模型。"""
    await app.chapter_profile.run("poirot")

    original = app.chapter_profile.structured.generate
    calls = {"n": 0}

    async def _spy(model, prompt, system="", **kw):
        calls["n"] += 1
        return await original(model, prompt, system=system, **kw)

    app.chapter_profile.structured.generate = _spy
    try:
        job = await app.chapter_profile.run("poirot")
    finally:
        app.chapter_profile.structured.generate = original
    assert job.status == "done", job.error
    assert calls["n"] == 0, "重扫不该再调模型"


@pytest.mark.asyncio
async def test_synthesize_overview_incremental_entry(app):
    """增量入口：已跑过全量扫描的库，只补总纲。

    关键行为：
    - 不重抽章节（章节全走 DB 缓存）；
    - 不重复写维度事实（聚合照旧，事实幂等落库）；
    - 只新增 profile_overview / profile_throughline。
    """
    # 第一次：全量（此时总纲已随全量生成）
    job = await app.chapter_profile.run("poirot")
    assert job.status == "done"
    facts1 = {
        (f.category, f.title)
        for f in app.material_store.list_facts("poirot")
    }
    n_dim1 = len(
        [
            f
            for f in app.material_store.list_facts("poirot")
            if f.category not in ("profile_overview", "profile_throughline")
        ]
    )

    # 第二次：只补总纲（应该重算但不产生新维度事实，维度幂等）
    report = await app.chapter_profile.synthesize_overview("poirot")
    assert report["materials"], "应有报告"
    assert report["materials"][0]["status"] in ("done", "partial")

    facts2 = {
        (f.category, f.title)
        for f in app.material_store.list_facts("poirot")
    }
    n_dim2 = len(
        [
            f
            for f in app.material_store.list_facts("poirot")
            if f.category not in ("profile_overview", "profile_throughline")
        ]
    )
    # 维度事实不增不减（稳定哈希 id → 幂等）
    assert n_dim1 == n_dim2
    # 总纲在
    assert any(c == "profile_overview" for c, _ in facts2)


@pytest.mark.asyncio
async def test_synthesize_overview_skips_when_no_profiles(app):
    """没有章级档案的库 → skipped（不是失败）。"""
    report = await app.chapter_profile.synthesize_overview("nobody")
    assert report["materials"] == [] or report["materials"][0]["status"] == "skipped"
