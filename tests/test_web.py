"""Web 客户端（FastAPI + SSE）测试。

重点验证：
- 鉴权（正确 / 错误 key）
- 静态资源可访问
- 人物卡列表与详情
- 流式对话的 SSE 事件序列
- 故事演绎的完整链路
- 事件流订阅与取消订阅
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from digital_person.app.container import build_application  # noqa: E402
from digital_person.app.fixtures import ALL_CARDS  # noqa: E402
from digital_person.web.server import create_app  # noqa: E402

KEY = "test-key"
HEADERS = {"X-API-Key": KEY}


@pytest.fixture()
def client():
    application = build_application()
    for card in ALL_CARDS:
        application.cards.save(card)
    api = create_app(application=application, api_key=KEY)
    with TestClient(api) as c:
        yield c


# ── 基础 ────────────────────────────────────────────
def test_index_served(client):
    res = client.get("/")
    assert res.status_code == 200
    assert "数字人物" in res.text


def test_static_assets_served(client):
    for path in (
        "/static/app.js",
        "/static/style.css",
        "/static/silhouettes.js",
    ):
        assert client.get(path).status_code == 200, path


def test_silhouette_library_is_loaded_before_app(client):
    """剪影是素材：必须单独成文件，且在 app.js 之前加载。"""
    html = client.get("/").text
    assert 'src="/static/silhouettes.js"' in html
    assert html.index("/static/silhouettes.js") < html.index("/static/app.js")
    script = client.get("/static/silhouettes.js").text
    assert "SILHOUETTE_LIBRARY" in script
    for culture in ("cn", "west"):
        for gender in ("male", "female", "unknown"):
            assert f"'{culture}-{gender}'" in script, (culture, gender)
        assert f"'{culture}-hero'" in script


def test_health(client):
    data = client.get("/api/health", headers=HEADERS).json()
    assert data["status"] == "ok"
    assert data["characters"] == len(ALL_CARDS)


def test_requires_api_key(client):
    assert client.get("/api/characters").status_code == 401
    assert client.get("/api/characters", headers={"X-API-Key": "bad"}).status_code == 401


# ── 人物卡 ──────────────────────────────────────────
def test_list_characters(client):
    data = client.get("/api/characters", headers=HEADERS).json()
    ids = {c["character_id"] for c in data}
    assert ids == {c.meta.character_id for c in ALL_CARDS}
    assert all("name" in c and "summary" in c for c in data)


def test_get_character_detail(client):
    res = client.get("/api/characters/holmes_canon_v1", headers=HEADERS)
    assert res.status_code == 200
    data = res.json()
    # 完整人物卡应包含各维度与两类约束
    assert data["core_traits"]["summary"]
    assert data["knowledge"]["notable_ignorance"]
    assert "hard_constraints" in data
    assert "cross_work_constraints" in data


def test_get_character_404(client):
    assert client.get("/api/characters/nobody", headers=HEADERS).status_code == 404


# ── 对话 ────────────────────────────────────────────
def test_chat_returns_quadruple(client):
    res = client.post(
        "/api/chat",
        headers=HEADERS,
        json={"character_id": "holmes_canon_v1", "message": "窗台有泥点。"},
    )
    assert res.status_code == 200
    data = res.json()
    for field in ("inner_thought", "dialogue", "action", "emotion"):
        assert field in data


def test_chat_validates_input(client):
    assert client.post("/api/chat", headers=HEADERS, json={}).status_code == 400
    assert (
        client.post(
            "/api/chat", headers=HEADERS, json={"character_id": "holmes_canon_v1"}
        ).status_code
        == 400
    )


def test_chat_unknown_character_404(client):
    res = client.post(
        "/api/chat", headers=HEADERS, json={"character_id": "nobody", "message": "hi"}
    )
    assert res.status_code == 404


def test_chat_stream_event_sequence(client):
    """流式对话必须按 思考→内心→对白→行动→情绪→完成 的顺序推送。"""
    with client.stream(
        "POST",
        "/api/chat/stream",
        headers=HEADERS,
        json={"character_id": "holmes_canon_v1", "message": "楼梯上有只拖鞋。"},
    ) as res:
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        events = []
        for line in res.iter_lines():
            if line.startswith("event: "):
                events.append(line[7:].strip())

    assert events[0] == "status"
    assert events[-1] == "done"
    assert set(events) >= {"status", "thought", "dialogue", "done"}


def test_chat_stream_reports_error(client):
    with client.stream(
        "POST",
        "/api/chat/stream",
        headers=HEADERS,
        json={"character_id": "nobody", "message": "hi"},
    ) as res:
        body = "".join(res.iter_lines())
    assert "event: error" in body


# ── 故事 ────────────────────────────────────────────
def test_story_full_flow(client):
    created = client.post(
        "/api/story",
        headers=HEADERS,
        json={
            "title": "东方快车",
            "goal": "找出真凶",
            "characters": ["holmes_canon_v1", "poirot_canon_v1"],
        },
    )
    assert created.status_code == 200
    story_id = created.json()["story_id"]

    stepped = client.post(f"/api/story/{story_id}/step", headers=HEADERS, json={})
    assert stepped.status_code == 200
    data = stepped.json()
    assert data["story_id"] == story_id
    assert "scene" in data and "facts" in data and "clues" in data

    script = client.get(f"/api/story/{story_id}/script", headers=HEADERS)
    assert script.status_code == 200
    assert script.json()["script"]


def test_story_requires_characters(client):
    res = client.post("/api/story", headers=HEADERS, json={"characters": []})
    assert res.status_code == 400


def test_story_step_unknown_404(client):
    res = client.post("/api/story/nope/step", headers=HEADERS, json={})
    assert res.status_code == 404


# ── 事件流 ──────────────────────────────────────────
def test_event_stream_emits_domain_events(client):
    """订阅事件流后，一次对话应至少产生一条 character.spoke 事件。"""
    with client.stream("GET", "/api/events", params={"api_key": KEY}) as res:
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")

        # 触发一次对话，让事件总线产生事件
        client.post(
            "/api/chat",
            headers=HEADERS,
            json={"character_id": "poirot_canon_v1", "message": "门从里面反锁。"},
        )

        types = []
        for line in res.iter_lines():
            if line.startswith("data: "):
                payload = json.loads(line[6:])
                if payload.get("type"):
                    types.append(payload["type"])
            if "character.spoke" in types:
                break

    assert "character.spoke" in types


def test_event_stream_rejects_bad_key(client):
    res = client.get("/api/events", params={"api_key": "bad"})
    assert res.status_code == 401


def test_realtime_unsubscribe_removes_queue():
    """取消订阅后队列应从列表移除，避免订阅者无限累积。"""
    import asyncio

    from digital_person.core.fs.event_bus import EventBus
    from digital_person.core.integration.pipeline import RealtimeStreamService

    async def run():
        service = RealtimeStreamService(EventBus())
        queue = service.subscribe()
        assert len(service._queues) == 1
        service.unsubscribe(queue)
        assert len(service._queues) == 0

    asyncio.run(run())


# ── 打包：backend 与 frontend 必须一起分发 ────────────
def test_static_assets_present():
    """前端资源必须存在于包内（随 wheel 一起分发）。"""
    from digital_person.web.server import missing_assets

    assert missing_assets() == [], f"前端资源缺失: {missing_assets()}"


def test_package_data_declares_static_assets():
    """pyproject 必须声明 package-data，否则 wheel 不含前端资源。

    这是真实踩过的坑：static/ 不是 Python 包，
    setuptools 默认不会把它打进 wheel，装完 `digital-person ui` 直接 404。
    """
    import tomllib
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    data = tomllib.loads((root / "pyproject.toml").read_text())
    package_data = data["tool"]["setuptools"]["package-data"]
    assert any(
        "static" in pattern for patterns in package_data.values() for pattern in patterns
    ), "package-data 未声明 static/ 前端资源"


def test_web_dependencies_are_base_dependencies():
    """fastapi / uvicorn 必须在基础依赖里。

    放在 optional extra 里会导致 `pip install digital-person`
    后 `digital-person ui` 直接 ModuleNotFoundError。
    """
    import tomllib
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    data = tomllib.loads((root / "pyproject.toml").read_text())
    deps = " ".join(data["project"]["dependencies"]).lower()
    assert "fastapi" in deps, "fastapi 应在基础依赖中"
    assert "uvicorn" in deps, "uvicorn 应在基础依赖中"


def test_installed_wheel_contains_frontend():
    """构建 wheel 并断言前端资源真的在里面（慢测试，默认跳过）。

    这是对「backend 和 frontend 打包在一起」最直接的验证。
    """
    import subprocess
    import sys
    import tempfile
    import zipfile
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory() as tmp:
        proc = subprocess.run(
            [sys.executable, "-m", "build", "--wheel", "--outdir", tmp, str(root)],
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            pytest.skip(f"无法构建 wheel（可能缺少 build 工具）: {proc.stderr[-300:]}")
        wheels = list(Path(tmp).glob("*.whl"))
        assert wheels, "未生成 wheel"
        with zipfile.ZipFile(wheels[0]) as zf:
            names = zf.namelist()
    for asset in ("index.html", "app.js", "style.css"):
        assert any(
            n.endswith(f"web/static/{asset}") for n in names
        ), f"wheel 缺少前端资源 {asset}"


def test_story_api_accepts_beat_template():
    """Web 端创建故事时必须能指定章节骨架模板。"""
    from fastapi.testclient import TestClient

    from digital_person.web.server import create_app

    app = build_application()
    for card in ALL_CARDS:
        app.cards.save(card)
    client = TestClient(create_app(app))

    resp = client.post(
        "/api/story",
        headers={"X-API-Key": "dev-key"},
        json={
            "title": "章节测试",
            "goal": "找出真凶",
            "characters": ["holmes_canon_v1", "poirot_canon_v1"],
            "beat_template": "orient_express",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["beat_template"] == "orient_express"
    assert data["total_beats"] == 9


def test_story_page_offers_orient_express_template():
    """前端必须提供模板下拉。

    下拉里的选项**不能写死在 HTML 里**——
    必须由 ``/api/options`` 下发，否则后端加模板前端就看不到。
    """
    from fastapi.testclient import TestClient

    from digital_person.web.server import create_app

    client = TestClient(create_app(build_application(), api_key=KEY))
    html = client.get("/").text
    assert 'id="storyTemplate"' in html
    # HTML 里只留空壳，选项由前端从 /api/options 渲染
    assert 'value="orient_express"' not in html
    assert 'value="default"' not in html

    opts = client.get("/api/options", headers=HEADERS).json()
    keys = {t["key"] for t in opts["beat_templates"]}
    assert "orient_express" in keys
    assert "default" in keys


# ── 前端不得写死数据 ─────────────────────────────────
def test_options_endpoint_serves_all_frontend_choices(client):
    """前端要用的可选项全部由后端下发。"""
    res = client.get("/api/options", headers=HEADERS)
    assert res.status_code == 200
    opts = res.json()
    for key in (
        "fact_categories",
        "library_categories",
        "library_person_categories",
        "material_categories",
        "evidence_policies",
        "beat_templates",
    ):
        assert key in opts, f"/api/options 缺 {key}"
        assert opts[key], f"{key} 不能为空"
        for item in opts[key]:
            assert item["key"]
            assert item["label"]


def test_options_categories_match_backend_contract(client):
    """下发的类别必须和后端契约一致——不能自己另搞一套。"""
    from digital_person.contracts.library import (
        LIBRARY_CATEGORIES,
        MATERIAL_CATEGORIES,
    )
    from digital_person.contracts.world import EVIDENCE_POLICIES

    opts = client.get("/api/options", headers=HEADERS).json()
    assert {o["key"] for o in opts["library_person_categories"]} == set(
        LIBRARY_CATEGORIES
    )
    assert {o["key"] for o in opts["material_categories"]} == set(MATERIAL_CATEGORIES)
    assert {o["key"] for o in opts["evidence_policies"]} == set(EVIDENCE_POLICIES)
    # 资料库通道多一项「故事梗概」——它是关于文档的
    lib_keys = {o["key"] for o in opts["library_categories"]}
    assert lib_keys == set(LIBRARY_CATEGORIES) | {"story_synopsis"}


def test_frontend_has_no_hardcoded_option_lists():
    """前端静态资源里不得再出现写死的类别 / 标签 / 模板列表。

    写了就说明有人绕过后端接口直接在前端塞数据——
    后端加一项前端就会漏掉。
    """
    from pathlib import Path

    static = Path(__file__).resolve().parents[1] / "src/digital_person/web/static"
    js = (static / "app.js").read_text(encoding="utf-8")
    html = (static / "index.html").read_text(encoding="utf-8")

    # 后端的枚举 key 一个都不许出现在前端
    enum_keys = (
        "trait",
        "case",
        "knowledge",
        "experience",
        "values",
        "worldview",
        "life_philosophy",
        "thinking_habit",
        "speech_habit",
        "story_synopsis",
        "book",
        "article",
        "script",
        "shared",
        "private",
        "default",
        "orient_express",
    )
    for key in enum_keys:
        assert f"'{key}'" not in js, f"app.js 里写死了枚举 {key}"
        assert f'"{key}"' not in js, f"app.js 里写死了枚举 {key}"
    # 显示名同理
    for label in ("东方快车 · 原作九章", "通用五拍", "公平线索（本格推理"):
        assert label not in js, f"app.js 里写死了显示名 {label}"
    # HTML 里的 select 不带写死的 option
    for sel in ('id="storyTemplate"', 'id="storyPolicy"', 'id="mCategory"'):
        idx = html.index(sel)
        block = html[idx : idx + 400]
        assert "<option" not in block, f"{sel} 里还有写死的 option"


# ── 引导流程：故事背景 → 章节推进 ────────────────────
def test_scenarios_endpoint_lists_backgrounds(client):
    res = client.get("/api/scenarios", headers=HEADERS)
    assert res.status_code == 200
    items = res.json()
    ids = {s["scenario_id"] for s in items}
    assert "orient_express_murder" in ids
    oe = next(s for s in items if s["scenario_id"] == "orient_express_murder")
    assert oe["chapter_count"] == 9
    assert oe["evidence_policy"] == "shared"
    assert len(oe["chapters"]) == 9


def test_scenario_detail_404(client):
    res = client.get("/api/scenarios/nope", headers=HEADERS)
    assert res.status_code == 404


def test_create_story_from_scenario_returns_chapters_and_panels(client):
    res = client.post(
        "/api/story",
        headers=HEADERS,
        json={
            "scenario_id": "orient_express_murder",
            "characters": ["holmes_canon_v1", "poirot_canon_v1"],
        },
    )
    assert res.status_code == 200
    data = res.json()
    assert data["beat_template"] == "orient_express"
    assert data["total_beats"] == 9
    assert data["scenario_id"] == "orient_express_murder"
    assert data["evidence_policy"] == "shared"
    assert len(data["chapters"]) == 9
    assert len(data["panels"]) == 2
    assert data["chapters"][0]["status"] == "current"


def test_next_chapter_endpoint_advances(client):
    created = client.post(
        "/api/story",
        headers=HEADERS,
        json={
            "scenario_id": "orient_express_murder",
            "characters": ["holmes_canon_v1", "poirot_canon_v1"],
        },
    ).json()
    sid = created["story_id"]

    res = client.post(f"/api/story/{sid}/next-chapter", headers=HEADERS, json={})
    assert res.status_code == 200
    data = res.json()
    assert data["advanced"] is True
    assert data["beat_index"] == 1
    assert data["events"]
    assert len(data["chapters"]) == 9
    assert len(data["panels"]) == 2


def test_chapters_endpoint(client):
    created = client.post(
        "/api/story",
        headers=HEADERS,
        json={
            "scenario_id": "orient_express_murder",
            "characters": ["holmes_canon_v1"],
        },
    ).json()
    res = client.get(f"/api/story/{created['story_id']}/chapters", headers=HEADERS)
    assert res.status_code == 200
    data = res.json()
    assert len(data["chapters"]) == 9
    assert data["panels"]


def test_story_page_has_guided_flow(client):
    """前端必须有引导流程的三步结构。"""
    html = client.get("/").text
    assert 'id="wizardSteps"' in html
    assert 'id="wizardStep1"' in html
    assert 'id="wizardStep2"' in html
    assert 'id="wizardStep3"' in html
    assert 'id="scenarioList"' in html
    assert 'id="chapterList"' in html
    assert 'id="storyPanels"' in html
    assert 'id="storyPolicy"' in html


def test_story_stream_endpoint_is_sse(client):
    """单故事事件流：真实模型下一章要几十秒，前端要能边生成边显示。"""
    created = client.post(
        "/api/story",
        headers=HEADERS,
        json={
            "scenario_id": "orient_express_murder",
            "characters": ["holmes_canon_v1", "poirot_canon_v1"],
        },
    ).json()
    # SSE 是长连接，用 stream() 只读响应头——client.get() 会一直读到流结束，
    # 而这个流永远不会结束（每 15s 一次心跳），所以会挂住。
    with client.stream(
        "GET",
        f"/api/story/{created['story_id']}/stream?api_key={KEY}",
        headers=HEADERS,
    ) as res:
        assert res.status_code == 200
        assert "text/event-stream" in res.headers["content-type"]


def test_story_stream_unknown_story_is_404(client):
    res = client.get(f"/api/story/nope/stream?api_key={KEY}", headers=HEADERS)
    assert res.status_code == 404


# ── 人物卡 Tab：人物提取 → 人物档案 → 著作详情 ──────
def test_character_profiles_endpoint_lists_extractable_people(client):
    """第 1 步「人物提取」：每人给出性格/背景/人生事件/成就/作品出处。"""
    res = client.get("/api/character-profiles", headers=HEADERS)
    assert res.status_code == 200
    items = res.json()
    assert len(items) == 2
    holmes = next(i for i in items if i["character_id"] == "holmes_canon_v1")
    # 五个必备字段
    assert holmes["personality"]
    assert holmes["background"]
    assert holmes["key_events"]
    assert holmes["achievements"]
    assert holmes["source_works"] == ["血字的研究", "波希米亚丑闻", "巴斯克维尔的猎犬"]
    # 生活年代
    assert holmes["era"]["explicit"] is True
    assert 1878 in holmes["era"]["years"]


def test_character_profile_endpoint_has_resume_traits_strengths_weaknesses(client):
    """第 2 步「人物档案」：简历/性格特点/长处/短处/生活年代。"""
    res = client.get("/api/characters/holmes_canon_v1/profile", headers=HEADERS)
    assert res.status_code == 200
    d = res.json()
    assert d["resume"]["timeline"]
    assert d["resume"]["timeline"][0]["time"]
    assert d["personality"]["traits"]
    assert d["strengths"]
    assert d["weaknesses"]
    assert d["era"]["label"]


def test_character_profile_unknown_is_404(client):
    res = client.get("/api/characters/nope/profile", headers=HEADERS)
    assert res.status_code == 404


def test_character_works_detail_endpoint(client):
    """「详情」：著作相关内容——原文语例及其出处、知识领域与证据。"""
    res = client.get("/api/characters/holmes_canon_v1/works", headers=HEADERS)
    assert res.status_code == 200
    d = res.json()
    assert d["works"]
    titles = [w["title"] for w in d["works"]]
    assert "血字的研究" in titles
    # 每条原文引用都要带出处
    for w in d["works"]:
        for q in w["quotes"]:
            assert q["source"]
    assert d["knowledge_domains"]
    assert d["hard_constraints"]


def test_character_works_detail_unknown_is_404(client):
    res = client.get("/api/characters/nope/works", headers=HEADERS)
    assert res.status_code == 404


def test_cards_tab_has_four_views(client):
    """前端：人物卡 Tab = 列表 / 人物档案 / 添加人物 / 删除人物 四个视图。"""
    html = client.get("/").text
    # 列表视图
    assert 'id="cardsListView"' in html
    assert 'id="extractList"' in html
    assert 'id="extractSearch"' in html
    # 人物档案视图
    assert 'id="profileStep"' in html
    assert 'id="profileBody"' in html
    assert 'id="worksDetail"' in html
    assert 'id="btnWorksDetail"' in html
    # 添加人物（detail 页）
    assert 'id="cardsAddView"' in html
    assert 'id="fName"' in html
    assert 'id="fRole"' in html
    assert 'id="fNation"' in html
    assert 'id="wTitle"' in html
    assert 'id="wContent"' in html
    assert 'id="btnCreateCharacter"' in html
    assert 'id="btnAddWork"' in html
    assert 'id="btnExtract"' in html
    assert 'id="btnPublish"' in html
    assert 'id="catPicker"' in html
    # 删除人物
    assert 'id="cardsDeleteView"' in html
    assert 'id="deleteList"' in html
    assert 'id="btnAddCharacter"' in html
    assert 'id="btnDeleteCharacter"' in html
    # 人物卡是第一个 Tab（主入口）
    tabs = re.findall(r'data-tab="(\w+)"', html)
    assert tabs[0] == "cards", f"人物卡应为首个 Tab，实际 {tabs}"


# ── 人物库 API：列表 / 添加 / 删除 / 作品 / RAG 抽取 ──
def test_library_list_is_compact(client):
    """列表接口只给精简字段。"""
    res = client.get("/api/library/characters", headers=HEADERS)
    assert res.status_code == 200
    items = res.json()
    assert items
    holmes = next(i for i in items if i["character_id"] == "holmes_canon_v1")
    assert holmes["name"] == "夏洛克·福尔摩斯"
    assert holmes["role"] == "私家侦探"
    assert holmes["nation"] == "英国"
    assert holmes["source_works"]
    # 不返回人物卡内部结构
    assert "core_traits" not in holmes
    assert "intellect" not in holmes


def test_library_create_requires_name(client):
    res = client.post("/api/library/characters", headers=HEADERS, json={"name": "  "})
    assert res.status_code == 400


def test_library_create_accepts_explicit_character_id(client):
    """指定 character_id 要生效——不然会多出一条重名的草稿。"""
    res = client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "夏洛克·福尔摩斯", "character_id": "holmes_canon_v1"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["entry"]["character_id"] == "holmes_canon_v1"
    # 列表里只能有一条
    res = client.get("/api/library/characters", headers=HEADERS)
    names = [c["name"] for c in res.json()]
    assert names.count("夏洛克·福尔摩斯") == 1


def test_library_full_lifecycle(client):
    """添加人物 → 加作品 → RAG 抽取 → 发布 → 删除。"""
    res = client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "张三丰", "role": "道士", "nation": "中国", "author": "金庸"},
    )
    assert res.status_code == 200
    detail = res.json()
    cid = detail["entry"]["character_id"]
    assert detail["entry"]["status"] == "draft"

    res = client.post(
        f"/api/library/characters/{cid}/works",
        headers=HEADERS,
        json={"title": "武林志", "content": "张三丰少时出家。\n他性格沉默寡言。\n曾下山施药救人。\n"},
    )
    assert res.status_code == 200
    assert res.json()["chunk_count"] >= 1

    res = client.get(f"/api/library/characters/{cid}", headers=HEADERS)
    assert res.status_code == 200
    assert len(res.json()["works"]) == 1

    res = client.post(f"/api/library/characters/{cid}/extract", headers=HEADERS, json={})
    assert res.status_code == 200
    assert res.json()["extracted"] > 0

    res = client.post(f"/api/library/characters/{cid}/publish", headers=HEADERS)
    assert res.status_code == 200
    assert res.json()["meta"]["name"] == "张三丰"

    res = client.delete(f"/api/library/characters/{cid}", headers=HEADERS)
    assert res.status_code == 200
    assert res.json()["deleted"] == cid

    assert client.get(f"/api/library/characters/{cid}", headers=HEADERS).status_code == 404


def test_library_delete_can_keep_published_card(client):
    """keep_card=true：只清草稿区，已发布的人物卡要留着。

    内置示例人物（福尔摩斯等）就靠这个保住——
    验收脚本清理库内条目时不能把用户的卡也删了。
    """
    cid = "keepcardprobe"
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "留卡探针", "character_id": cid},
    )
    client.post(
        f"/api/library/characters/{cid}/works",
        headers=HEADERS,
        json={"title": "留卡探针之书", "content": "他谨慎。"},
    )
    client.post(f"/api/library/characters/{cid}/extract", headers=HEADERS, json={})
    client.post(f"/api/library/characters/{cid}/publish", headers=HEADERS)
    assert client.get(f"/api/library/characters/{cid}", headers=HEADERS).status_code == 200

    # 默认：连人带卡一起删
    res = client.delete(f"/api/library/characters/{cid}", headers=HEADERS)
    assert res.status_code == 200
    assert res.json()["card_kept"] is False
    assert client.get(f"/api/library/characters/{cid}", headers=HEADERS).status_code == 404


def test_library_delete_keep_card_preserves_card(client):
    """keep_card=true → 人物卡还在，库内条目没了。"""
    cid = "keepcardprobe2"
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "留卡探针二", "character_id": cid},
    )
    client.post(
        f"/api/library/characters/{cid}/works",
        headers=HEADERS,
        json={"title": "留卡探针二之书", "content": "留卡探针二为人谨慎，从不轻信口供。"},
    )
    client.post(f"/api/library/characters/{cid}/extract", headers=HEADERS, json={})
    client.post(f"/api/library/characters/{cid}/publish", headers=HEADERS)

    res = client.delete(
        f"/api/library/characters/{cid}?keep_card=true", headers=HEADERS
    )
    assert res.status_code == 200
    assert res.json()["card_kept"] is True
    # 人物卡还在
    cards = client.get("/api/characters", headers=HEADERS).json()
    ids = {c["character_id"] for c in cards}
    assert cid in ids
    # 库内条目没了（详情页会回退到「只有人物卡」的状态）
    detail = client.get(f"/api/library/characters/{cid}", headers=HEADERS).json()
    assert detail["works"] == []
    assert detail["facts"] == []


def test_library_delete_work(client):
    res = client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "李四"},
    )
    cid = res.json()["entry"]["character_id"]
    work = client.post(
        f"/api/library/characters/{cid}/works",
        headers=HEADERS,
        json={"title": "江湖录", "content": "李四少时家贫，喜好剑术。"},
    ).json()
    assert client.delete(f"/api/library/works/{work['work_id']}", headers=HEADERS).status_code == 200
    assert client.delete(f"/api/library/works/{work['work_id']}", headers=HEADERS).status_code == 404


def test_library_unknown_character_404(client):
    assert client.get("/api/library/characters/nope", headers=HEADERS).status_code == 404
    assert client.delete("/api/library/characters/nope", headers=HEADERS).status_code == 404
    assert (
        client.post("/api/library/characters/nope/works", headers=HEADERS, json={"title": "x"}).status_code
        == 404
    )


def test_library_endpoints_require_api_key(client):
    for method, path in [
        ("get", "/api/library/characters"),
        ("post", "/api/library/characters"),
        ("get", "/api/library/characters/holmes_canon_v1"),
        ("delete", "/api/library/characters/holmes_canon_v1"),
        ("post", "/api/library/characters/holmes_canon_v1/extract"),
        ("post", "/api/library/characters/holmes_canon_v1/publish"),
    ]:
        fn = getattr(client, method)
        res = fn(path) if method in ("get", "delete") else fn(path, json={})
        assert res.status_code == 401, f"{method} {path} 未鉴权"


# ── 资料管理 API：上传 / 列表 / 详情 / 关联 / 删除 ──
def test_material_upload_list_detail_delete(client):
    """上传书籍 → 列表 → 详情 → 删除。"""
    res = client.post(
        "/api/materials",
        headers=HEADERS,
        json={
            "title": "雾都疑案",
            "author": "某作者",
            "category": "book",
            "content": "第一章 街头\n\n他蹲下查看泥地的脚印。\n\n第二章 证词\n\n他反复追问证人。",
        },
    )
    assert res.status_code == 200
    mid = res.json()["material_id"]
    assert res.json()["title"] == "雾都疑案"
    assert res.json()["category_label"] == "书籍"
    assert res.json()["chunk_count"] >= 1

    items = client.get("/api/materials", headers=HEADERS).json()
    assert mid in [i["material_id"] for i in items]

    detail = client.get(f"/api/materials/{mid}", headers=HEADERS).json()
    assert detail["preview"]
    assert len(detail["chunks"]) == detail["chunk_count"]

    assert client.delete(f"/api/materials/{mid}", headers=HEADERS).status_code == 200
    assert client.delete(f"/api/materials/{mid}", headers=HEADERS).status_code == 404


def test_material_upload_requires_title_and_content(client):
    assert client.post("/api/materials", headers=HEADERS, json={"content": "x"}).status_code == 400
    assert (
        client.post("/api/materials", headers=HEADERS, json={"title": "空书"}).status_code == 400
    )


def test_material_upload_file_base64(client):
    """文件走 Base64 上传。"""
    import base64

    payload = base64.b64encode("第一章\n\n正文内容。".encode("utf-8")).decode()
    res = client.post(
        "/api/materials",
        headers=HEADERS,
        json={"title": "文件上传", "file_name": "a.txt", "content_base64": payload},
    )
    assert res.status_code == 200
    assert "正文内容" in res.json()["word_count"] * " " or res.json()["word_count"] > 0
    assert res.json()["file_name"] == "a.txt"
    client.delete(f"/api/materials/{res.json()['material_id']}", headers=HEADERS)


def test_material_link_character(client):
    """资料关联人物（多对多）。"""
    res = client.post(
        "/api/materials", headers=HEADERS, json={"title": "可关联书", "content": "正文"}
    )
    mid = res.json()["material_id"]
    linked = client.post(
        f"/api/materials/{mid}/characters",
        headers=HEADERS,
        json={"character_id": "holmes_canon_v1"},
    )
    assert linked.status_code == 200
    assert "holmes_canon_v1" in linked.json()["character_ids"]

    filtered = client.get(
        "/api/materials?character_id=holmes_canon_v1", headers=HEADERS
    ).json()
    assert mid in [i["material_id"] for i in filtered]

    unlinked = client.delete(
        f"/api/materials/{mid}/characters/holmes_canon_v1", headers=HEADERS
    )
    assert unlinked.status_code == 200
    assert unlinked.json()["character_ids"] == []
    client.delete(f"/api/materials/{mid}", headers=HEADERS)


def test_material_unknown_id_404(client):
    assert client.get("/api/materials/nope", headers=HEADERS).status_code == 404
    assert client.delete("/api/materials/nope", headers=HEADERS).status_code == 404
    assert (
        client.post(
            "/api/materials/nope/characters", headers=HEADERS, json={"character_id": "x"}
        ).status_code
        == 404
    )


def test_material_endpoints_require_api_key(client):
    for method, path in (
        ("get", "/api/materials"),
        ("post", "/api/materials"),
        ("get", "/api/materials/nope"),
        ("delete", "/api/materials/nope"),
    ):
        fn = getattr(client, method)
        res = fn(path) if method in ("get", "delete") else fn(path, json={})
        assert res.status_code == 401, f"{method} {path} 未鉴权"


def test_material_tab_dom_exists(client):
    """资料库 Tab 及其三个视图在 DOM 里。"""
    html = client.get("/").text
    assert 'data-tab="materials"' in html
    assert 'id="tab-materials"' in html
    for vid in ("matListView", "matUploadView", "matDetailView"):
        assert f'id="{vid}"' in html
    # 上传入口
    assert 'id="btnUploadMaterial"' in html
    assert 'id="mFile"' in html
    assert 'id="mTitle"' in html


def test_material_tab_has_no_character_select_box(client):
    """关联人物不再用多选框——改用「输入人物名」。

    多选框在上传表单里占一整行却极少用到，且详情页需要它时
    再选就行。删掉它，表单才干净。
    """
    html = client.get("/").text
    assert 'id="mCharacters"' not in html
    # 详情页改用输入框 + datalist（JS 运行时生成，这里只验契约）
    app_js = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "digital_person"
        / "web"
        / "static"
        / "app.js"
    ).read_text()
    assert "findCharacterId" in app_js
    assert "mCharOptions" in app_js


def test_material_paste_area_is_large(client):
    """粘贴正文的输入框要给足空间（曾经只有 183px 宽、10 行）。"""
    html = client.get("/").text
    assert 'id="mContent"' in html
    # rows 至少 16
    import re

    m = re.search(r'<textarea id="mContent" rows="(\d+)"', html)
    assert m, "找不到粘贴正文的 textarea"
    assert int(m.group(1)) >= 16


# ══════════════════════════════════════════════════════
# 「从资料库提取」API
# ══════════════════════════════════════════════════════

def test_extract_from_library_api(client):
    """资料库里的书没关联到人物，也能从中抽取经历 / 个性 / 语言习惯 / 思维习惯。"""
    # 先往资料库放一本书（不关联任何人物）
    res = client.post(
        "/api/materials",
        headers=HEADERS,
        json={
            "title": "武林群侠录",
            "content": (
                "张三丰在终南山讲道，弟子问及生死，他答：「生时不必做周年。」\n"
                "他平生不喜人直呼其名，弟子只称「真人」。\n"
                "山下瘟疫流行，张三丰下山施药，救活百姓三百余口。\n"
                "有人问他如何参悟，他说：「先观其行，再断其意。」\n"
            ),
        },
    )
    assert res.status_code == 200

    # 建人物（不加作品）
    res = client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "张三丰", "role": "道士"},
    )
    cid = res.json()["entry"]["character_id"]

    # 从整个资料库提取
    res = client.post(
        f"/api/library/characters/{cid}/extract-library",
        headers=HEADERS,
        json={
            "categories": [
                "trait",
                "values",
                "worldview",
                "life_philosophy",
                "thinking_habit",
                "speech_habit",
                "case",
                "experience",
            ]
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["source_kind"] == "library"
    assert body["extracted"] > 0
    for f in body["facts"]:
        assert f["source_kind"] == "library"
        assert f["evidence"]
        assert f["category"] in {
            "trait",
            "values",
            "worldview",
            "life_philosophy",
            "thinking_habit",
            "speech_habit",
            "case",
            "experience",
        }


def test_extract_from_library_returns_eight_dimension_labels(client):
    """资料库通道的八个维度各自有自己的标签。"""
    res = client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "张三丰"},
    )
    cid = res.json()["entry"]["character_id"]

    res = client.get(f"/api/library/characters/{cid}", headers=HEADERS)
    labels = res.json()["library_category_labels"]
    assert labels == {
        "trait": "性格",
        "values": "价值观",
        "worldview": "世界观",
        "life_philosophy": "人生观",
        "thinking_habit": "思考习惯",
        "speech_habit": "表达习惯",
        "case": "经验",
        "experience": "经历",
        "story_synopsis": "故事梗概",
    }
    # 作品通道的叫法不受影响
    assert res.json()["category_labels"]["case"] == "案例"


def test_extract_from_library_api_requires_auth(client):
    """鉴权：没带 key 一律拒绝。"""
    res = client.post("/api/library/characters/x/extract-library", json={})
    assert res.status_code == 401


def test_extract_from_library_api_404_for_unknown_character(client):
    res = client.post(
        "/api/library/characters/nope/extract-library",
        headers=HEADERS,
        json={},
    )
    assert res.status_code == 404


def test_extract_from_library_api_rejects_empty_library(client):
    """资料库为空 → 400，并说明原因。"""
    res = client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "张三丰"},
    )
    cid = res.json()["entry"]["character_id"]
    res = client.post(
        f"/api/library/characters/{cid}/extract-library",
        headers=HEADERS,
        json={},
    )
    assert res.status_code == 400
    assert "资料库为空" in res.json()["detail"]


def test_extract_library_dom_exists(client):
    """「从资料库提取」区块仍在（挂在「添加人物」页）。

    人物卡 detail 页只保留按章总结的深度扫描；
    资料库检索抽取只在导入人物时使用。
    """
    html = client.get("/").text
    assert 'id="libraryExtractBlock"' in html
    assert 'id="libCatPicker"' in html
    assert 'id="libDocList"' in html
    assert 'id="btnExtractLibrary"' in html
    assert 'id="libExtractResult"' in html
    # 唯一挂载点：添加人物页
    assert 'id="addExtractHost"' in html
    assert 'id="profileExtractHost"' not in html
    # 面板在 template 里，运行时才实例化
    assert 'id="libExtractPanelTpl"' in html


def test_scan_block_dom_exists(client):
    """人物卡 detail 页里有「深度扫描」区块。

    扫描是长任务——没有进度条就是白屏；
    没有覆盖度报告，用户没法判断结果可不可信。

    扫描结果**不提供**直接保存按钮：写入人物卡统一走「合并到人物卡」，
    那条路径会先合并、再重新归纳一遍。
    """
    html = client.get("/").text
    assert 'id="scanBlock"' in html
    assert 'id="btnStartScan"' in html
    assert 'id="btnClearScan"' in html
    assert 'id="scanProgress"' in html
    assert 'id="scanCoverage"' in html
    assert 'id="scanFacts"' in html
    assert 'id="traitSources"' in html
    assert 'id="btnResumeScan"' in html
    assert 'id="btnSaveScan"' not in html
    # 工作流导览：01 看卡 → 02 从书里提 → 03 合并回卡
    assert 'id="extractFlow"' in html
    # 三个 Tab 面板：人物特性 / 提取 / 合并
    assert 'id="profileTabs"' in html
    for panel in (
        'ptab-profile',
        'ptab-current-relations',
        'ptab-extract',
        'ptab-merge',
        'ptab-relations',
    ):
        assert f'id="{panel}"' in html, panel
    for btn in (
        'btnToCurrentRelations',
        'btnCurrentToGraph',
        'btnToExtract',
        'btnToGraph',
        'btnToMerge',
        'btnBackToProfile',
    ):
        assert f'id="{btn}"' in html, btn
    # 当前人物关系面板的容器 + 合并预览里的关系图
    assert 'id="currentRelations"' in html
    assert 'id="mergeRelationGraph"' in html
    # 扫描完成后引导到下一步；合并预览按特性分步显示
    assert 'id="scanNextStep"' in html
    assert 'id="btnGoMerge"' in html
    assert 'id="mergeSteps"' in html
    # 人物关系图谱：书选择 / 时间轴 / 图 / 边列表 / 详情
    for node in (
        'relWork',
        'relChapter',
        'relChapterLabel',
        'relFormedOnly',
        'relGraph',
        'relZoomIn',
        'relZoomOut',
        'relZoomReset',
        'relLegend',
        'relEdges',
        'relDetail',
        'relWeak',
    ):
        assert f'id="{node}"' in html, node
    for label in (
        '01 · 当前人物特性',
        '02 · 当前人物关系',
        '03 · 从书籍中按章提取',
        '04 · 提取的人物关系图谱',
        '05 · 合并到人物卡和关系图谱',
    ):
        assert label in html, label


def test_model_settings_tab_documents_both_providers(client):
    """「模型配置」Tab 只展示说明，不在页面收模型 API Key。"""
    html = client.get("/").text
    assert 'data-tab="models"' in html
    assert 'id="tab-models"' in html
    for needle in (
        "MINIMAX_API_KEY", "ZHIPU_API_KEY", "LLM_PROVIDER",
        "MiniMax-M4", "glm-5.3",
    ):
        assert needle in html, f"模型配置未说明：{needle}"
    # 页面里只有 Web 客户端的 API Key，不应有模型密钥输入框
    assert 'id="modelApiKey"' not in html


def test_merge_preview_and_apply_endpoints(client):
    """人物卡 detail 页的「合并到人物卡」：预览 + 确认写入。"""
    cid = "holmes_canon_v1"

    res = client.get(f"/api/library/characters/{cid}", headers=HEADERS)
    assert res.status_code == 200, res.text
    before = res.json()["card"]
    before_version = before["meta"]["version"]
    before_cases = list(before["experience"]["known_cases"])

    # 建库内条目 + 上传资料 + 抽取
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": before["meta"]["name"], "character_id": cid},
    )
    client.post(
        "/api/materials",
        headers=HEADERS,
        json={
            "title": "福尔摩斯探案手记",
            "content": (
                "福尔摩斯在贝克街接待华生，先看靴子再看袖口。"
                "他说：「观察是推理的一半。」"
                "他推理从物证开始，先列举所有可能，再逐一排除。"
            ),
        },
    )
    res = client.post(
        f"/api/library/characters/{cid}/extract-library",
        headers=HEADERS,
        json={"categories": ["trait", "case"]},
    )
    assert res.status_code == 200, res.text

    # 预览
    res = client.post(
        f"/api/library/characters/{cid}/merge-preview", headers=HEADERS, json={}
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["character_id"] == cid
    assert body["pending_facts"] > 0
    assert body["dimensions"]
    dim = body["dimensions"][0]
    assert "before" in dim and "after" in dim
    assert "added" in dim and "removed" in dim and "modified" in dim
    # 预览不落库
    res = client.get(f"/api/library/characters/{cid}", headers=HEADERS)
    assert res.json()["card"]["meta"]["version"] == before_version

    # 确认合并
    res = client.post(
        f"/api/library/characters/{cid}/merge", headers=HEADERS, json={}
    )
    assert res.status_code == 200, res.text
    res = client.get(f"/api/library/characters/{cid}", headers=HEADERS)
    after = res.json()["card"]
    assert after["meta"]["version"] != before_version
    # 经验栏只保留一条归并后的案例，书名收进 detail
    cases = after["experience"]["known_cases"]
    collapsed = [c for c in cases if "案子" in c["title"]]
    assert len(collapsed) == 1, [c["title"] for c in cases]
    for c in before_cases:
        assert c["title"] in collapsed[0]["detail"]


def test_merge_preview_requires_published_card(client):
    """没发布人物卡的人物不能合并。"""
    res = client.post(
        "/api/library/characters", headers=HEADERS, json={"name": "张三丰"}
    )
    cid = res.json()["entry"]["character_id"]
    res = client.post(
        f"/api/library/characters/{cid}/merge-preview", headers=HEADERS, json={}
    )
    assert res.status_code == 400


def test_scan_overview_shows_up_in_merge_preview(client):
    """扫描产出的总纲必须进「修改前 / 修改后」对比。

    总纲不是第七个维度，但它是会被合并改写的字段——
    不进对比就等于静默覆盖，用户看不到它变了。
    """
    import time

    cid = "holmes_canon_v1"
    before = client.get(f"/api/library/characters/{cid}", headers=HEADERS).json()
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": before["card"]["meta"]["name"], "character_id": cid},
    )
    mat = client.post(
        "/api/materials",
        headers=HEADERS,
        json={
            "title": "总纲探针",
            "content": (
                "第一章　开始\n\n福尔摩斯仔细观察脚印，说：「排除一切不可能之后，"
                "剩下的就是真相。」\n\n"
                "第二章　继续\n\n他再次俯身看脚印，说：「排除一切不可能之后，"
                "剩下的就是真相。」\n"
            ),
        },
    ).json()
    client.post(
        f"/api/materials/{mat['material_id']}/characters",
        headers=HEADERS,
        json={"character_id": cid},
    )
    res = client.post(
        f"/api/library/characters/{cid}/scan", headers=HEADERS, json={}
    )
    assert res.status_code == 200, res.text

    # 扫描是后台任务——等它跑完再取合并预览
    for _ in range(200):
        job = client.get(
            f"/api/library/characters/{cid}/scan", headers=HEADERS
        ).json()
        if job.get("status") in ("done", "failed"):
            break
        time.sleep(0.05)
    assert job.get("status") == "done", job

    res = client.post(
        f"/api/library/characters/{cid}/merge-preview", headers=HEADERS, json={}
    )
    assert res.status_code == 200, res.text
    groups = {d["group"] for d in res.json()["dimensions"]}
    assert "总纲" in groups, f"总纲没进对比：{groups}"


def test_strength_and_weakness_flow_into_merge_preview(client):
    """章节抽取出的长处 / 短处要出现在合并预览的独立对比栏。"""
    import time

    cid = "holmes_canon_v1"
    before = client.get(f"/api/library/characters/{cid}", headers=HEADERS).json()
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": before["card"]["meta"]["name"], "character_id": cid},
    )
    mat = client.post(
        "/api/materials",
        headers=HEADERS,
        json={
            "title": "长短处探针",
            "content": (
                "第一章　观察\n\n福尔摩斯仔细观察脚印，说：「观察入微是我的本事。」\n\n"
                "第二章　盲点\n\n他再次俯身看脚印，说：「我对非理性缺乏耐心。」\n"
            ),
        },
    ).json()
    client.post(
        f"/api/materials/{mat['material_id']}/characters",
        headers=HEADERS,
        json={"character_id": cid},
    )
    res = client.post(
        f"/api/library/characters/{cid}/scan", headers=HEADERS, json={}
    )
    assert res.status_code == 200, res.text
    for _ in range(200):
        job = client.get(
            f"/api/library/characters/{cid}/scan", headers=HEADERS
        ).json()
        if job.get("status") in ("done", "failed"):
            break
        time.sleep(0.05)
    assert job.get("status") == "done", job

    res = client.post(
        f"/api/library/characters/{cid}/merge-preview", headers=HEADERS, json={}
    )
    assert res.status_code == 200, res.text
    dims = res.json()["dimensions"]
    groups = {d["group"] for d in dims}
    assert "长处" in groups, groups
    assert "短处" in groups, groups
    strength = next(d for d in dims if d["group"] == "长处")
    weakness = next(d for d in dims if d["group"] == "短处")
    # 必须是这次扫描抽到的新条目，而不是卡上原有的长处 / 短处
    assert "洞察敏锐" in strength["added"], strength
    assert "不耐烦迷信说法" in weakness["added"], weakness


# ── 抽取结果 → 人工编辑 → 确认保存到人物卡 ──────────
def test_save_extracted_endpoint_writes_to_card(client):
    """确认保存：抽取结果写进人物卡的六个维度。"""
    cid = "saveprobe"
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "保存探针", "character_id": cid},
    )
    res = client.post(
        f"/api/library/characters/{cid}/save-extracted",
        headers=HEADERS,
        json={
            "items": [
                {
                    "category": "trait",
                    "title": "谨慎",
                    "detail": "先看证据再下结论",
                    "evidence": [{"quote": "他先看靴子", "source": "《探针》"}],
                },
                {
                    "category": "values",
                    "title": "重视证据",
                    "detail": "不轻信口供",
                    "evidence": [],
                },
                {
                    "category": "thinking_habit",
                    "title": "先列举可能再逐一排除",
                    "detail": "",
                    "evidence": [],
                },
                {
                    "category": "speech_habit",
                    "title": "语气克制",
                    "detail": "",
                    "evidence": [],
                },
                {"category": "case", "title": "斑点带子案", "detail": "", "evidence": []},
                {
                    "category": "experience",
                    "title": "1878 年：开始执业",
                    "detail": "",
                    "evidence": [],
                },
            ]
        },
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["saved"] == 6
    assert body["card"]["meta"]["character_id"] == cid

    groups = {g["key"]: g for g in body["saved_dimensions"]}
    assert set(groups) == {
        "trait",
        "behavior_habit",
        "thinking_habit",
        "speech_habit",
        "strength",
        "weakness",
        "worldview",
        "case",
        "experience",
    }
    assert [i["name"] for i in groups["trait"]["items"]] == ["谨慎"]
    assert groups["trait"]["items"][0]["detail"] == "先看证据再下结论"
    assert groups["trait"]["items"][0]["evidence"]
    assert [i["name"] for i in groups["thinking_habit"]["items"]] == [
        "先列举可能再逐一排除"
    ]
    assert [i["name"] for i in groups["case"]["items"]] == ["斑点带子案"]
    assert [i["name"] for i in groups["experience"]["items"]] == ["1878 年：开始执业"]
    # 三观：三个段落，只填了价值观；空的段落不占位
    worldview = {i["name"]: i["detail"] for i in groups["worldview"]["items"]}
    assert worldview == {"价值观": "重视证据：不轻信口供"}


def test_saved_dimensions_are_distinct_from_draft_facts(client):
    """「已保存」与「未保存草稿」必须是两回事。

    已保存的维度来自人物卡；抽取出来的草稿只存在事实表里，
    两者不能混在一起。
    """
    cid = "distprobe"
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "区分探针", "character_id": cid},
    )
    client.post(
        "/api/materials",
        headers=HEADERS,
        json={"title": "区分探针之书", "content": "区分探针为人谨慎，从不轻信口供。"},
    )
    res = client.post(
        f"/api/library/characters/{cid}/extract-library",
        headers=HEADERS,
        json={"categories": ["trait"]},
    )
    assert res.status_code == 200, res.text
    extracted = res.json()["extracted"]
    assert extracted > 0

    detail = client.get(f"/api/library/characters/{cid}", headers=HEADERS).json()
    # 草稿在事实表里
    assert detail["facts"]
    # 但人物卡还是空的——抽取 ≠ 保存
    assert detail["card"] is None
    assert detail["saved_dimensions"] == []

    # 保存之后才进人物卡
    client.post(
        f"/api/library/characters/{cid}/save-extracted",
        headers=HEADERS,
        json={
            "items": [
                {"category": "trait", "title": "谨慎", "detail": "从不轻信", "evidence": []}
            ]
        },
    )
    detail = client.get(f"/api/library/characters/{cid}", headers=HEADERS).json()
    assert detail["card"] is not None
    saved = {g["key"]: g for g in detail["saved_dimensions"]}
    assert [i["name"] for i in saved["trait"]["items"]] == ["谨慎"]
    # 草稿还在（可以继续编辑再保存）
    assert detail["facts"]


def test_save_extracted_upserts_without_dropping_other_entries(client):
    """同名条目覆盖，不同名的条目保留。"""
    cid = "upsertprobe"
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "合并探针", "character_id": cid},
    )
    client.post(
        f"/api/library/characters/{cid}/save-extracted",
        headers=HEADERS,
        json={
            "items": [
                {"category": "case", "title": "斑点带子案", "detail": "", "evidence": []},
                {"category": "case", "title": "红发会案", "detail": "", "evidence": []},
            ]
        },
    )
    # 第二次保存：同名覆盖 + 新增
    res = client.post(
        f"/api/library/characters/{cid}/save-extracted",
        headers=HEADERS,
        json={
            "items": [
                {"category": "case", "title": "斑点带子案", "detail": "", "evidence": []},
                {"category": "case", "title": "巴索比谋杀案", "detail": "", "evidence": []},
            ]
        },
    )
    assert res.status_code == 200, res.text
    cases = [
        i["name"]
        for g in res.json()["saved_dimensions"]
        if g["key"] == "case"
        for i in g["items"]
    ]
    assert "斑点带子案" in cases
    assert "巴索比谋杀案" in cases
    # 「红发会案」是上一轮加的，这轮没提到——但**不该被抹掉**
    assert "红发会案" in cases


def test_save_extracted_bumps_card_version(client):
    """保存会让人物卡版本自增。"""
    cid = "verprobe"
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "版本探针", "character_id": cid},
    )
    first = client.post(
        f"/api/library/characters/{cid}/save-extracted",
        headers=HEADERS,
        json={"items": [{"category": "trait", "title": "谨慎", "detail": "", "evidence": []}]},
    ).json()
    assert first["version_before"] == ""
    assert first["version_after"] == "1.0"

    second = client.post(
        f"/api/library/characters/{cid}/save-extracted",
        headers=HEADERS,
        json={"items": [{"category": "trait", "title": "谨慎", "detail": "", "evidence": []}]},
    ).json()
    assert second["version_before"] == "1.0"
    assert second["version_after"] != "1.0"


def test_extract_library_replace_clears_previous_draft(client):
    """「重新提取」= 先清掉资料库通道的旧结果再抽，不留上一轮的残留。"""
    cid = "replaceprobe"
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": "重抽探针", "character_id": cid},
    )
    client.post(
        "/api/materials",
        headers=HEADERS,
        json={"title": "重抽探针之书", "content": "重抽探针为人谨慎，从不轻信口供。他很少说话。"},
    )
    first = client.post(
        f"/api/library/characters/{cid}/extract-library",
        headers=HEADERS,
        json={"categories": ["trait", "speech_habit"]},
    ).json()
    n1 = first["extracted"]
    assert n1 > 0
    detail = client.get(f"/api/library/characters/{cid}", headers=HEADERS).json()
    assert set(detail["facts_by_library_category"]) == {"trait", "speech_habit"}

    # 重新提取：只抽一个维度 → 另一个维度的旧结果必须被清掉
    second = client.post(
        f"/api/library/characters/{cid}/extract-library",
        headers=HEADERS,
        json={"categories": ["trait"], "replace": True},
    ).json()
    assert second["extracted"] > 0
    detail = client.get(f"/api/library/characters/{cid}", headers=HEADERS).json()
    assert set(detail["facts_by_library_category"]) == {"trait"}
    assert len(detail["facts"]) == second["extracted"]


def test_saved_dimension_groups_come_from_backend(client):
    """六个大类的显示名由后端下发——前端不写死。"""
    opts = client.get("/api/options", headers=HEADERS).json()
    groups = opts["saved_dimension_groups"]
    assert [g["key"] for g in groups] == [
        "trait",
        "behavior_habit",
        "thinking_habit",
        "speech_habit",
        "strength",
        "weakness",
        "worldview",
        "case",
        "experience",
    ]
    assert [g["label"] for g in groups] == [
        "性格",
        "行为习惯",
        "思考习惯",
        "表达习惯",
        "长处",
        "短处",
        "三观",
        "经验",
        "经历",
    ]


def test_frontend_has_editable_draft_and_save_controls(client):
    """前端必须有：可编辑的草稿、确认保存、重新提取。"""
    html = client.get("/").text
    assert 'id="btnReExtractLibrary"' in html
    assert 'id="btnSaveExtracted"' in html
    assert 'id="libSaveRow"' in html


def test_frontend_has_no_undefined_function_calls():
    """前端不得调用**从未声明**的函数。

    这不是洁癖——是实测踩过的坑：
    人物卡 detail 页里写了 ``loadScanCoverage(cid)``，
    而那个作用域里根本没有 ``cid`` 这个变量。
    ``node --check`` 查不出来（语法完全合法），
    页面也不报错，只在**点进人物卡详情页**时才抛
    ``ReferenceError: cid is not defined``，
    整个详情页渲染中断——后面所有内容都不显示。

    这种 bug 只有真正跑一遍页面才会发现，
    所以这里用静态扫描把它挡在测试里。
    """
    import re
    from pathlib import Path

    static = Path(__file__).resolve().parents[1] / "src/digital_person/web/static"
    js = (static / "app.js").read_text(encoding="utf-8")

    # 本文件里声明过的名字
    declared = set(
        re.findall(
            r"\b(?:const|let|var|function|class)\s+([A-Za-z_$][\w$]*)", js
        )
    )
    # 解构声明：const { a, b } = ... / const [a, b] = ...
    for m in re.finditer(r"\b(?:const|let|var)\s*\{([^}]*)\}", js):
        for part in m.group(1).split(","):
            name = part.split(":")[-1].split("=")[0].strip()
            if re.fullmatch(r"[A-Za-z_$][\w$]*", name):
                declared.add(name)
    for m in re.finditer(r"\b(?:const|let|var)\s*\[([^\]]*)\]", js):
        for part in m.group(1).split(","):
            name = part.strip()
            if re.fullmatch(r"[A-Za-z_$][\w$]*", name):
                declared.add(name)
    # 函数参数
    for m in re.finditer(r"function\s*\w*\s*\(([^)]*)\)", js):
        for part in m.group(1).split(","):
            name = part.split("=")[0].strip().lstrip(".")
            if re.fullmatch(r"[A-Za-z_$][\w$]*", name):
                declared.add(name)
    for m in re.finditer(r"\(([^()]*)\)\s*=>", js):
        for part in m.group(1).split(","):
            name = part.split("=")[0].strip().lstrip(".")
            if re.fullmatch(r"[A-Za-z_$][\w$]*", name):
                declared.add(name)

    # 浏览器 / 语言内建
    known = {
        "if", "for", "while", "switch", "catch", "return", "typeof",
        "await", "async", "new", "delete", "void", "in", "of", "instanceof",
        "console", "document", "window", "fetch", "JSON", "Object", "Array",
        "String", "Number", "Boolean", "Math", "Date", "Promise", "Set",
        "Map", "RegExp", "Error", "parseInt", "parseFloat", "isNaN",
        "setTimeout", "setInterval", "clearTimeout", "clearInterval",
        "encodeURIComponent", "decodeURIComponent", "EventSource",
        "FormData", "URLSearchParams", "alert", "confirm", "prompt",
        "require", "module", "exports", "process", "structuredClone",
        "Intl", "Symbol", "WeakMap", "WeakSet", "Proxy", "Reflect",
        "ArrayBuffer", "Uint8Array", "TextDecoder", "TextEncoder",
        "btoa", "atob", "queueMicrotask", "requestAnimationFrame",
        "cancelAnimationFrame", "crypto", "performance", "location",
    }

    # 先把字符串字面量去掉——否则 'var(--err)' 会被当成调用
    code = re.sub(r"'(?:[^'\\\n]|\\.)*'", "''", js)
    code = re.sub(r'"(?:[^"\\\n]|\\.)*"', '""', code)
    code = re.sub(r"`(?:[^`\\]|\\.)*`", "``", code)

    called = set(re.findall(r"(?<![\w$.])([A-Za-z_$][\w$]*)\s*\(", code))
    missing = sorted(called - declared - known)
    assert not missing, (
        "app.js 调用了从未声明的函数：" + "、".join(missing)
        + "——这类错误 node --check 查不出来，只在真跑页面时才炸"
    )


def test_frontend_smoke_runs_all_page_renderers():
    """用最小 DOM 桩把 app.js 真跑一遍。

    纯静态检查（``node --check``、正则扫描）抓不到**作用域**错误：
    ``loadScanCoverage(cid)`` 里的 ``cid`` 在那个作用域根本不存在，
    语法完全合法，静态扫描也看不出来（``cid`` 在文件别处确实声明过）。

    只有真跑一遍才会暴露：点进人物卡详情页时抛
    ``ReferenceError``，整个详情页渲染中断——
    页面上没有任何提示，用户只看到「详情页是空的」。

    这个测试用 Node + DOM 桩把各个页面的渲染函数跑一遍，
    任何 ``ReferenceError`` 都会让测试失败。
    """
    import shutil
    import subprocess
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    script = root / "tests" / "frontend_smoke.mjs"
    if shutil.which("node") is None:
        pytest.skip("没有 node，跳过前端冒烟测试")

    proc = subprocess.run(
        ["node", str(script)],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, (
        "前端冒烟测试失败：\n"
        + (proc.stderr or proc.stdout)
    )


def test_scan_digests_endpoint_returns_chapter_data(client):
    """章级数据要能单独取出来核对。

    归纳结论对不对，取决于它上游的章级数据对不对——
    没有这个接口，用户只能看到结论，看不到依据。

    两条链路的产物形态不同，接口一起返回，前端按需渲染。
    """
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"character_id": "poirot", "name": "赫尔克里·波洛"},
    )
    mat = client.post(
        "/api/materials",
        headers=HEADERS,
        json={"title": "测试书", "content": "第一章　开始\n\n波洛走进房间。"},
    ).json()
    client.post(
        f"/api/materials/{mat['material_id']}/characters",
        headers=HEADERS,
        json={"character_id": "poirot"},
    )
    res = client.post(
        "/api/library/characters/poirot/scan",
        headers=HEADERS,
        json={},
    )
    assert res.status_code == 200, res.text

    res = client.get("/api/library/characters/poirot/scan/digests", headers=HEADERS)
    assert res.status_code == 200, res.text
    data = res.json()
    assert "digests" in data
    assert "profiles" in data
    assert "pipeline" in data
    for d in data["digests"]:
        assert "story" in d
        assert "chapter_no" in d
    for p in data["profiles"]:
        assert "story_line" in p
        assert "chapter_no" in p
        assert "observations" in p


def test_relation_panel_is_sibling_not_nested(client):
    """四个 Tab 面板必须是**并列**的。

    踩过的坑：插入新面板时少了一个闭合标签，
    `ptab-relations` 被嵌进了 `ptab-extract` 里。
    切到「④ 人物关系」时父面板是 hidden，页面看起来就是空白。
    这里用结构断言锁住层级——只看字符串是发现不了的。
    """
    import html as html_lib
    from html.parser import HTMLParser

    class _ParentParser(HTMLParser):
        _VOID = {
            "area", "base", "br", "col", "embed", "hr", "img", "input",
            "link", "meta", "param", "source", "track", "wbr",
        }

        def __init__(self) -> None:
            super().__init__()
            self.stack: list[str] = []
            self.parent: dict[str, str | None] = {}

        def handle_starttag(self, tag, attrs):
            if tag in self._VOID:
                return
            node_id = dict(attrs).get("id")
            if node_id:
                self.parent[node_id] = self.stack[-1] if self.stack else None
            self.stack.append(node_id or tag)

        def handle_startendtag(self, tag, attrs):
            return

        def handle_endtag(self, tag):
            if tag in self._VOID:
                return
            if self.stack:
                self.stack.pop()

    parser = _ParentParser()
    parser.feed(client.get("/").text)
    for panel in (
        "ptab-profile",
        "ptab-current-relations",
        "ptab-extract",
        "ptab-merge",
        "ptab-relations",
    ):
        assert parser.parent.get(panel) == "profileStep", (
            f"{panel} 的父节点是 {parser.parent.get(panel)}，应为 profileStep"
        )


def test_options_expose_relation_vocabulary(client):
    """关系类型 / 变化 / 起因 / 倾向都由后端下发，前端不写死。"""
    data = client.get("/api/options", headers=HEADERS).json()
    types = {x["key"] for x in data["relation_types"]}
    assert {"kinship", "friend", "enemy", "romantic"} <= types
    assert data["relation_types"][0]["label"] == "亲属"
    changes = {x["key"] for x in data["relation_change_kinds"]}
    assert {"formed", "strengthened", "broken"} <= changes
    bases = {x["key"] for x in data["relation_bases"]}
    assert {"first_meeting", "betrayal"} <= bases
    polarities = {x["key"] for x in data["relation_polarities"]}
    assert {"positive", "neutral", "negative"} == polarities


def test_scan_profiles_carry_observations(client):
    """章节优先链路：每章的档案 + 观察项都要能取出来核对。"""
    client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"character_id": "poirot", "name": "赫尔克里·波洛"},
    )
    mat = client.post(
        "/api/materials",
        headers=HEADERS,
        json={"title": "测试书", "content": "第一章　开始\n\n波洛走进房间。"},
    ).json()
    client.post(
        f"/api/materials/{mat['material_id']}/characters",
        headers=HEADERS,
        json={"character_id": "poirot"},
    )
    res = client.post(
        "/api/library/characters/poirot/scan",
        headers=HEADERS,
        json={},
    )
    assert res.status_code == 200, res.text

    res = client.get("/api/library/characters/poirot/scan/digests", headers=HEADERS)
    assert res.status_code == 200, res.text
    profiles = res.json()["profiles"]
    assert profiles, "章节优先链路应产出章级档案"
    p = profiles[0]
    assert p["story_line"]
    # 观察项必须真的带回来——早期 bug：list_profiles 不装配观察项，
    # 端点直接读 p.observations 永远是空数组，前端章级档案只剩故事线。
    # 这条断言就是那时候的漏网之鱼。
    assert p["observations"], "档案必须携带观察项（不能只有故事线）"
    for o in p["observations"]:
        assert o["kind"] in (
            "trait",
            "speech_habit", "thinking_pattern", "behavior_habit",
            "value", "worldview", "life_philosophy",
            "strength", "weakness",
        )
        assert o["title"]


# ── 审核台（IS-14）────────────────────────────────
REVIEW_TEXT = (
    "福尔摩斯仔细观察雪地上的脚印，注意到鞋跟的深度，判断出凶手身材高大。"
    "他冷静地说：'排除一切不可能之后，剩下的就是真相。'"
)


def test_review_queue_requires_key(client):
    assert client.get("/api/review/queue").status_code == 401
    assert client.get("/api/review/queue", headers={"X-API-Key": "bad"}).status_code == 401


def test_review_queue_empty_at_first(client):
    res = client.get("/api/review/queue", headers=HEADERS)
    assert res.status_code == 200
    assert res.json() == []


def test_review_start_detail_and_decisions(client):
    started = client.post(
        "/api/review/start",
        headers=HEADERS,
        json={
            "work": "血字的研究",
            "character_name": "福尔摩斯",
            "text": REVIEW_TEXT,
            "author": "柯南·道尔",
        },
    )
    assert started.status_code == 200, started.text
    body = started.json()
    iid = body["instance_id"]
    assert iid

    # 队列里出现这一条
    queue = client.get("/api/review/queue", headers=HEADERS).json()
    assert any(item["instance_id"] == iid for item in queue)

    # 详情：人物卡 + 意见
    detail = client.get(f"/api/review/{iid}", headers=HEADERS)
    assert detail.status_code == 200
    d = detail.json()
    assert d["card"]["core_traits"]["summary"]
    assert d["comments"] == []

    # 留意见
    res = client.post(
        f"/api/review/{iid}/comment",
        headers=HEADERS,
        json={"reviewer": "张三", "comment": "口头禅建议补一条"},
    )
    assert res.status_code == 200, res.text
    assert client.get(f"/api/review/{iid}", headers=HEADERS).json()["comments"]

    # 通过（可能停在回测，也可能直接发布）
    res = client.post(
        f"/api/review/{iid}/approve",
        headers=HEADERS,
        json={"reviewer": "张三", "comment": "通过"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] in {"paused", "published"}


def test_review_reject_marks_and_leaves_queue(client):
    started = client.post(
        "/api/review/start",
        headers=HEADERS,
        json={"work": "血字的研究", "character_name": "福尔摩斯", "text": REVIEW_TEXT},
    ).json()
    iid = started["instance_id"]

    res = client.post(
        f"/api/review/{iid}/reject",
        headers=HEADERS,
        json={"reviewer": "李四", "comment": "证据不足"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["status"] == "rejected"

    queue = client.get("/api/review/queue", headers=HEADERS).json()
    assert not any(item["instance_id"] == iid for item in queue)


def test_review_unknown_instance_returns_404(client):
    res = client.get("/api/review/run_nope", headers=HEADERS)
    assert res.status_code == 404


def test_review_start_validates_input(client):
    res = client.post("/api/review/start", headers=HEADERS, json={"work": "", "character_name": ""})
    assert res.status_code == 400


def test_frontend_has_review_console_tab():
    """审核台的入口必须在页面上——否则接口齐全也没人用。"""
    from pathlib import Path

    static = Path(__file__).resolve().parents[1] / "src" / "digital_person" / "web" / "static"
    html = (static / "index.html").read_text(encoding="utf-8")
    assert 'data-tab="review"' in html
    assert 'id="tab-review"' in html
    assert 'id="reviewQueue"' in html
