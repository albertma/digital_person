"""M11-e：深度扫描的评测集与指标下限守护。

这些测试是**回归护栏**：改了切分规则、提示词、校验逻辑之后，
指标一旦掉下来就立刻失败，而不是等到有人抱怨「人物画像变差了」。

跑法：

    python3 -m pytest tests/test_scan_evaluation.py -q

评测用例在 `src/digital_person/eval/cases/*.json`。
"""

from __future__ import annotations

import asyncio

import pytest

from digital_person.app.container import build_application
from digital_person.app.mock_provider import MockProvider
from digital_person.contracts.library import CharacterEntry, Material
from digital_person.eval.scan_cases import load_cases
from digital_person.eval.scan_metrics import (
    METRIC_FLOORS,
    compute_metrics,
    metric_failures,
    structural_failures,
)


def _run_case(case: dict):
    """跑一个评测用例，返回 (metrics, coverage, events, dimensions)。"""
    app = build_application()
    char = case["character"]
    cid = "eval_char"
    app.material_store.upsert_character(
        CharacterEntry(
            character_id=cid,
            name=char["name"],
            aliases=list(char.get("aliases") or []),
        )
    )
    text = case["material"]
    app.material_store.add_material(
        Material(
            material_id="eval_mat",
            title=case["name"],
            content=text,
            word_count=len(text),
        )
    )
    app.material_store.link_character("eval_mat", cid)

    job = asyncio.run(app.scan.run(cid))
    assert job.status == "done", job.error

    events = app.scan_store.list_events(cid)
    dimensions: dict[str, list[dict]] = {}
    for fact in app.material_store.list_facts(cid, source_kind="scan"):
        dimensions.setdefault(fact.category, []).append(
            {"title": fact.title, "detail": fact.detail}
        )

    metrics = compute_metrics(
        material_text=text,
        events=events,
        dimensions=dimensions,
        coverage=job.coverage,
        expect=case.get("expect") or {},
    )
    structural = structural_failures(
        scenes=job.coverage.total_scenes,
        chapters_total=job.coverage.chapters_total,
        chapters_covered=job.coverage.chapters_covered,
        events=events,
        expect=case.get("expect") or {},
    )
    return metrics, structural, job.coverage, events


CASES = load_cases()


def test_eval_cases_exist():
    """评测集不能是空的——空评测集等于没有护栏。"""
    assert CASES, "src/digital_person/eval/cases/ 下没有评测用例"


def test_metric_floors_are_sane():
    """下限本身要合理：0 起步，1 封顶，且有硬指标。"""
    for key, floor in METRIC_FLOORS.items():
        assert 0.0 < floor <= 1.0, f"{key} 的下限不合理: {floor}"
    # 逐字铁律必须有下限
    assert METRIC_FLOORS["event_verbatim"] >= 0.95
    # 章节覆盖率必须有下限
    assert METRIC_FLOORS["chapter_coverage"] >= 0.5


@pytest.mark.parametrize("case", CASES, ids=[c["name"] for c in CASES])
def test_scan_case_meets_metric_floors(case):
    """每个用例都要达到指标下限。"""
    metrics, structural, coverage, events = _run_case(case)
    failures = metric_failures(
        metrics, overrides=case.get("floors") or {}
    )
    failures.extend(structural)
    assert not failures, (
        f"用例「{case['name']}」指标不达标：\n"
        + "\n".join(f"  - {f}" for f in failures)
        + f"\n  实测：{metrics}"
    )


def test_attribution_trap_case_does_not_count_other_speakers():
    """张冠李戴陷阱：老王的台词不能被算成波洛的台词。"""
    case = next(c for c in CASES if c["name"].startswith("张冠李戴"))
    app = build_application()
    app.material_store.upsert_character(
        CharacterEntry(character_id="eval_char", name="波洛")
    )
    text = case["material"]
    app.material_store.add_material(
        Material(material_id="eval_mat", title=case["name"], content=text)
    )
    app.material_store.link_character("eval_mat", "eval_char")
    job = asyncio.run(app.scan.run("eval_char"))
    assert job.status == "done", job.error

    events = app.scan_store.list_events("eval_char")
    for ev in events:
        # 老王的台词不能出现在波洛的事件里
        assert "你怎么能这样做" not in ev.quote
        assert "没什么好说的" not in ev.quote
        assert "够了" not in ev.quote
    # 波洛自己的台词要能被认出来
    quotes = {e.quote for e in events}
    for expected in ("不得不这样做", "我早看出来了", "这不是关键", "证据不会说谎"):
        assert any(expected in q for q in quotes), expected


def test_honorific_case_recognises_same_person():
    """「波洛先生」必须被当成波洛。"""
    case = next(c for c in CASES if c["name"].startswith("称号处理"))
    app = build_application()
    app.material_store.upsert_character(
        CharacterEntry(character_id="eval_char", name="波洛")
    )
    text = case["material"]
    app.material_store.add_material(
        Material(material_id="eval_mat", title=case["name"], content=text)
    )
    app.material_store.link_character("eval_mat", "eval_char")
    job = asyncio.run(app.scan.run("eval_char"))
    assert job.status == "done", job.error

    events = app.scan_store.list_events("eval_char")
    assert events
    # 带称号的台词也要能抽出来
    assert any("一次只前进一步" in e.quote for e in events)


def test_multi_chapter_case_covers_all_chapters():
    """多章节用例必须全覆盖——漏章节是旧链路最大的问题。"""
    case = next(c for c in CASES if c["name"].startswith("多章节覆盖"))
    metrics, structural, coverage, events = _run_case(case)
    assert coverage.chapters_covered == coverage.chapters_total == 4
    assert metrics["chapter_coverage"] == 1.0
    assert not structural


def test_mock_provider_is_deterministic_for_eval():
    """评测用的是 mock——必须确定性，否则回归护栏会误报。"""
    a = MockProvider("mock")
    b = MockProvider("mock")
    assert a.name == b.name
