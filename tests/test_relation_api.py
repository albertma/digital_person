"""人物关系图谱 —— API 层自动化测试（HTTP / 状态码 / 响应契约）。

与 `test_relation_graph.py` 的分工：

- 那边测**链路**（抽取 → 聚合 → 合并），可以直接调服务；
- 这里只从 HTTP 入口打，验证**接口契约**：鉴权、错误码、参数边界、
  响应字段、跨书隔离、重建幂等、清空语义。

所有用例都走 `TestClient`，离线（Mock Provider），不依赖网络与密钥。
"""

from __future__ import annotations

import time

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from digital_person.app.container import build_application  # noqa: E402
from digital_person.web.server import create_app  # noqa: E402

KEY = "api-test-key"
HEADERS = {"X-API-Key": KEY}
CID = "api_holmes"

BOOK = """第一章　初见

福尔摩斯在实验室里与华生医生初次相见，说：「你从阿富汗回来。」

第二章　合作

福尔摩斯把备用枪交给华生医生，说：「这一次你来记录。」

第三章　分歧

福尔摩斯与华生医生起了争执，说：「你不该把这事写进去。」
"""

SECOND_BOOK = """第一章　重逢

福尔摩斯在乡下与华生医生重逢，说：「好久不见。」

第二章　同行

福尔摩斯又与华生医生同行，说：「这一回你跟着我。」
"""


# ── 夹具与工具 ──────────────────────────────────────
@pytest.fixture()
def client():
    application = build_application()
    api = create_app(application=application, api_key=KEY)
    with TestClient(api) as c:
        yield c


def _create_character(client: TestClient, cid: str = CID, name: str = "福尔摩斯") -> None:
    res = client.post(
        "/api/library/characters",
        headers=HEADERS,
        json={"name": name, "character_id": cid},
    )
    assert res.status_code == 200, res.text


def _add_material(
    client: TestClient,
    cid: str = CID,
    title: str = "探案集",
    content: str = BOOK,
) -> str:
    res = client.post(
        "/api/materials", headers=HEADERS, json={"title": title, "content": content}
    )
    assert res.status_code == 200, res.text
    mid = res.json()["material_id"]
    res = client.post(
        f"/api/materials/{mid}/characters",
        headers=HEADERS,
        json={"character_id": cid},
    )
    assert res.status_code == 200, res.text
    return mid


def _wait_scan(client: TestClient, cid: str = CID, timeout: float = 20.0) -> dict:
    deadline = time.time() + timeout
    job: dict = {}
    while time.time() < deadline:
        job = client.get(
            f"/api/library/characters/{cid}/scan", headers=HEADERS
        ).json()
        if job.get("status") in ("done", "failed"):
            return job
        time.sleep(0.05)
    return job


def _scan(client: TestClient, cid: str = CID, **material_kwargs) -> str:
    """建人物 → 传书 → 关联 → 扫描完成，返回 material_id。"""
    _create_character(client, cid=cid)
    mid = _add_material(client, cid=cid, **material_kwargs)
    res = client.post(
        f"/api/library/characters/{cid}/scan", headers=HEADERS, json={}
    )
    assert res.status_code == 200, res.text
    job = _wait_scan(client, cid)
    assert job.get("status") == "done", job
    return mid


# ── 鉴权与错误码 ────────────────────────────────────
@pytest.mark.parametrize(
    "method,path",
    [
        ("get", f"/api/library/characters/{CID}/relations"),
        (
            "get",
            f"/api/library/characters/{CID}/relations/history"
            "?material_id=m1&target_name=x",
        ),
        ("post", f"/api/library/characters/{CID}/relations/rebuild"),
    ],
)
def test_relation_endpoints_require_api_key(client, method, path):
    """三个关系接口都必须鉴权：缺 key / 错 key 一律 401。"""
    assert getattr(client, method)(path).status_code == 401
    assert (
        getattr(client, method)(path, headers={"X-API-Key": "bad"}).status_code
        == 401
    )


def test_relation_endpoints_404_for_unknown_character(client):
    """查错人返回 404，而不是静默给一张空图。"""
    assert (
        client.get(
            "/api/library/characters/nobody/relations", headers=HEADERS
        ).status_code
        == 404
    )
    assert (
        client.get(
            "/api/library/characters/nobody/relations/history",
            headers=HEADERS,
            params={"material_id": "m1", "target_name": "华生"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/library/characters/nobody/relations/rebuild",
            headers=HEADERS,
            json={},
        ).status_code
        == 404
    )


def test_relation_graph_rejects_bad_query_params(client):
    """at_chapter 不是整数 → 422；history 缺必填参数 → 422。"""
    _create_character(client)
    res = client.get(
        f"/api/library/characters/{CID}/relations",
        headers=HEADERS,
        params={"at_chapter": "abc"},
    )
    assert res.status_code == 422
    res = client.get(
        f"/api/library/characters/{CID}/relations/history", headers=HEADERS
    )
    assert res.status_code == 422


# ── 空数据 ──────────────────────────────────────────
def test_relation_graph_is_empty_before_scan(client):
    """已建人物但没扫过书：200 + 空图，不报错。"""
    _create_character(client)
    for at in (0, 1, 99):
        res = client.get(
            f"/api/library/characters/{CID}/relations",
            headers=HEADERS,
            params={"at_chapter": at},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["edges"] == []
        assert body["works"] == []
        # 空图仍然带「本人」这一个节点——前端图需要一个焦点。
        assert [n["kind"] for n in body["nodes"]] == ["self"]
        assert body["nodes"][0]["id"] == CID
        assert body["chapters_total"] == 0


def test_relation_graph_unknown_material_returns_empty(client):
    """material_id 指向不存在的资料：返回空图，不偷偷回退到别的书。"""
    mid = _scan(client)
    res = client.get(
        f"/api/library/characters/{CID}/relations",
        headers=HEADERS,
        params={"material_id": "no_such_material"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["material_id"] == "no_such_material"
    assert body["edges"] == []
    assert mid  # 真实那本书确实存在，只是没被选中


# ── 响应契约 ────────────────────────────────────────
def test_relation_graph_response_shape(client):
    """响应字段是前端契约的一部分，缺一个前端就渲染不出来。"""
    mid = _scan(client)
    body = client.get(
        f"/api/library/characters/{CID}/relations", headers=HEADERS
    ).json()

    assert set(body) >= {
        "character_id",
        "material_id",
        "material_title",
        "at_chapter",
        "chapters_total",
        "works",
        "nodes",
        "edges",
        "weak",
    }
    assert body["character_id"] == CID
    assert body["material_id"] == mid
    assert body["material_title"] == "探案集"
    assert body["chapters_total"] == 3

    work = body["works"][0]
    assert set(work) >= {"material_id", "title", "edges", "chapters_total"}
    assert work["material_id"] == mid

    node = body["nodes"][0]
    assert set(node) == {"id", "name", "kind"}
    assert node["kind"] == "self"

    edge = body["edges"][0]
    assert set(edge) >= {
        "source",
        "target",
        "target_name",
        "material_id",
        "material_title",
        "state",
        "history",
    }
    state = edge["state"]
    assert set(state) >= {
        "state_id",
        "target_name",
        "relation_type",
        "polarity",
        "change_kind",
        "basis",
        "summary",
        "from_chapter",
        "until_chapter",
        "evidence",
    }
    assert state["relation_type"] == "friend"
    assert state["evidence"], "关系状态必须带原文依据"


# ── 时间回溯 ────────────────────────────────────────
def test_relation_graph_backtracks_by_chapter(client):
    """拖时间轴：不同章看到不同的状态。"""
    mid = _scan(client)
    seen = {}
    for at in (1, 2, 3):
        body = client.get(
            f"/api/library/characters/{CID}/relations",
            headers=HEADERS,
            params={"material_id": mid, "at_chapter": at},
        ).json()
        assert len(body["edges"]) == 1
        seen[at] = body["edges"][0]["state"]["change_kind"]
    assert seen == {1: "formed", 2: "strengthened", 3: "strained"}


def test_relation_graph_book_end_aliases(client):
    """at_chapter=0 与超过总章数都等价于书末。"""
    mid = _scan(client)
    latest = client.get(
        f"/api/library/characters/{CID}/relations",
        headers=HEADERS,
        params={"material_id": mid},
    ).json()["edges"][0]["state"]
    for at in (0, 3, 999, -1):
        body = client.get(
            f"/api/library/characters/{CID}/relations",
            headers=HEADERS,
            params={"material_id": mid, "at_chapter": at},
        ).json()
        assert body["edges"][0]["state"]["change_kind"] == latest["change_kind"]


# ── 历史 ────────────────────────────────────────────
def test_relation_history_returns_all_states_in_order(client):
    mid = _scan(client)
    res = client.get(
        f"/api/library/characters/{CID}/relations/history",
        headers=HEADERS,
        params={"material_id": mid, "target_name": "华生"},
    )
    assert res.status_code == 200
    body = res.json()
    assert body["material_title"] == "探案集"
    states = body["states"]
    assert [s["from_chapter"] for s in states] == [1, 2, 3]
    assert [s["change_kind"] for s in states] == [
        "formed",
        "strengthened",
        "strained",
    ]
    # 只有最后一段仍未结束
    assert [s["until_chapter"] for s in states] == [1, 2, None]


def test_relation_history_normalizes_target_name(client):
    """「华生医生」要能命中「华生」——名字归一在接口层同样生效。"""
    mid = _scan(client)
    res = client.get(
        f"/api/library/characters/{CID}/relations/history",
        headers=HEADERS,
        params={"material_id": mid, "target_name": "华生医生"},
    )
    assert res.status_code == 200
    assert res.json()["target_name"] == "华生"
    assert len(res.json()["states"]) == 3


def test_relation_history_unknown_target_is_empty(client):
    mid = _scan(client)
    res = client.get(
        f"/api/library/characters/{CID}/relations/history",
        headers=HEADERS,
        params={"material_id": mid, "target_name": "莫里亚蒂"},
    )
    assert res.status_code == 200
    assert res.json()["states"] == []


# ── 重建 ────────────────────────────────────────────
def test_relation_rebuild_is_idempotent(client):
    """重算两次结果一致，且图不变化。"""
    mid = _scan(client)
    before = client.get(
        f"/api/library/characters/{CID}/relations",
        headers=HEADERS,
        params={"material_id": mid},
    ).json()

    first = client.post(
        f"/api/library/characters/{CID}/relations/rebuild",
        headers=HEADERS,
        json={"material_id": mid},
    )
    assert first.status_code == 200
    entry = first.json()["materials"][0]
    assert entry["material_id"] == mid
    assert entry["edges"] == 1
    assert entry["states"] == 3
    assert entry["weak"] == 0

    second = client.post(
        f"/api/library/characters/{CID}/relations/rebuild",
        headers=HEADERS,
        json={},
    )
    assert second.status_code == 200
    assert second.json()["materials"][0]["states"] == 3

    after = client.get(
        f"/api/library/characters/{CID}/relations",
        headers=HEADERS,
        params={"material_id": mid},
    ).json()
    assert after["edges"] == before["edges"]


# ── 跨书隔离 ────────────────────────────────────────
def test_relations_are_isolated_per_book(client):
    """两本书各自一条边、各自一条时间轴，不合并。"""
    _create_character(client)
    first = _add_material(client, title="第一本", content=BOOK)
    second = _add_material(client, title="第二本", content=SECOND_BOOK)
    client.post(f"/api/library/characters/{CID}/scan", headers=HEADERS, json={})
    assert _wait_scan(client).get("status") == "done"

    works = client.get(
        f"/api/library/characters/{CID}/relations", headers=HEADERS
    ).json()["works"]
    assert {w["material_id"] for w in works} == {first, second}
    assert {w["title"] for w in works} == {"第一本", "第二本"}

    for mid, total in ((first, 3), (second, 2)):
        body = client.get(
            f"/api/library/characters/{CID}/relations",
            headers=HEADERS,
            params={"material_id": mid},
        ).json()
        assert body["material_id"] == mid
        assert body["chapters_total"] == total
        assert len(body["edges"]) == 1
        assert body["edges"][0]["material_id"] == mid


# ── 与人物卡联动 ────────────────────────────────────
def test_material_detail_exposes_book_story(client):
    """资料详情要带每本书的分章故事摘要和总体故事流程（来自数据库）。"""
    mid = _scan(client)
    detail = client.get(f"/api/materials/{mid}", headers=HEADERS)
    assert detail.status_code == 200
    body = detail.json()
    chapters = body["story_chapters"]
    assert [c["chapter_no"] for c in chapters] == [1, 2, 3]
    assert all(c["summary"] for c in chapters)
    flow = body["story_flow"]
    assert flow["material_id"] == mid
    assert flow["synopsis"]
    assert flow["key_points"]


def test_detail_reports_relation_works(client):
    """详情页要能拿到「有哪些书可切换」+ 逐章解析的关系清单。"""
    _scan(client)
    body = client.get(f"/api/library/characters/{CID}", headers=HEADERS).json()
    assert body["relation_works"]
    assert body["relation_works"][0]["chapters_total"] == 3

    items = body["relation_items"]
    assert items, "提取面板需要关系清单"
    item = items[0]
    assert set(item) >= {
        "target",
        "material_id",
        "material_title",
        "relation_type",
        "summary",
        "from_chapter",
        "until_chapter",
        "status",
        "evidence",
        "history",
    }
    assert item["target"] == "华生"
    assert item["material_title"] == "探案集"
    assert item["status"] == "active"
    assert item["history"]


def test_merge_preview_includes_relation_group(client):
    """合并预览必须出现「关系」栏，并带上整本书关系图谱。"""
    mid = _scan(client)
    res = client.post(
        f"/api/library/characters/{CID}/publish", headers=HEADERS
    )
    assert res.status_code == 200, res.text

    res = client.post(
        f"/api/library/characters/{CID}/merge-preview", headers=HEADERS, json={}
    )
    assert res.status_code == 200, res.text
    body = res.json()
    groups = {d["group"] for d in body["dimensions"]}
    assert "关系" in groups, groups
    graph = body["relation_graph"]
    assert graph["material_id"] == mid
    assert graph["edges"], "合并预览的关系图不能只剩人物卡那几条"
    assert {w["material_id"] for w in body["relation_works"]} == {mid}


# ── 清空 ────────────────────────────────────────────
def test_clear_scan_removes_relations(client):
    """清空扫描后关系也清空——否则会留下指向已删章节的幽灵边。"""
    mid = _scan(client)
    res = client.delete(
        f"/api/library/characters/{CID}/scan",
        headers=HEADERS,
        params={"material_id": mid},
    )
    assert res.status_code == 200, res.text

    body = client.get(
        f"/api/library/characters/{CID}/relations",
        headers=HEADERS,
        params={"material_id": mid},
    ).json()
    assert body["edges"] == []
    assert body["works"] == []
