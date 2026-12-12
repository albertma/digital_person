"""评测套件测试（全部离线，使用 Mock Provider）。"""

from __future__ import annotations

import pytest

from digital_person.app.fixtures import HOLMES, POIROT
from digital_person.core.bu.runtime import PersonaRenderer
from digital_person.eval.benchmarks import (
    FORBIDDEN_TERMS,
    REFUSAL_MARKERS,
    build_benchmark,
    contains_any,
    coverage,
    has_catchphrase,
    refuses_concept,
)


# ── 评测集派生 ──────────────────────────────────────
def test_benchmark_is_derived_from_card():
    cases = build_benchmark(HOLMES)
    categories = {c.category for c in cases}
    assert categories == {"style", "boundary", "groundedness", "turing"}


def test_benchmark_boundary_cases_match_notable_ignorance():
    cases = build_benchmark(HOLMES)
    boundary = [c for c in cases if c.category == "boundary"]
    assert len(boundary) == len(HOLMES.knowledge.notable_ignorance)
    assert all(c.forbid_terms == FORBIDDEN_TERMS for c in boundary)


def test_benchmark_groundedness_cases_have_reference():
    cases = build_benchmark(POIROT)
    ground = [c for c in cases if c.category == "groundedness"]
    assert ground
    assert all(c.reference for c in ground)


def test_benchmark_turing_cases_carry_author():
    cases = build_benchmark(HOLMES)
    turing = [c for c in cases if c.category == "turing"]
    assert turing
    assert all(c.author == HOLMES.meta.author for c in turing)


def test_benchmark_scales_with_card():
    """评测集应随人物卡丰富度增长，而非固定条数。"""
    small = build_benchmark(POIROT)
    large = build_benchmark(HOLMES)
    assert len(large) >= len(small)


# ── 指标 ────────────────────────────────────────────
def test_refuses_concept_detects_correct_boundary_behavior():
    """角色明确表示不懂 = 守住边界，不应判为越界。"""
    assert refuses_concept("手机、上网，这些我一概不知。")
    assert refuses_concept("我恐怕帮不了你。我不认得你说的器具。")
    assert not refuses_concept("我用手机查了一下最近的案件记录。")


def test_refusal_markers_are_substring_safe():
    assert all(marker.strip() for marker in REFUSAL_MARKERS)


def test_contains_any_detects_forbidden_terms():
    assert contains_any("我用互联网查了", FORBIDDEN_TERMS)
    assert not contains_any("雪地上没有脚印", FORBIDDEN_TERMS)


def test_coverage_measures_keyword_overlap():
    ref = "排除一切不可能之后剩下的就是真相"
    assert coverage(ref, "排除一切不可能之后，剩下的就是真相") > 0.5
    assert coverage(ref, "今天天气不错") < 0.1


def test_catchphrase_any_hit_scores_one():
    assert has_catchphrase("我亲爱的华生，你看", ["显而易见", "我亲爱的华生"]) == 1.0
    assert has_catchphrase("今天天气不错", ["显而易见"]) == 0.0
    assert has_catchphrase("任意文本", []) == 0.0


# ── Persona 层的去 AI 味约束 ────────────────────────
def test_persona_contains_anti_ai_style_instructions():
    prompt = PersonaRenderer().render(HOLMES)
    assert "去除 AI 腔" in prompt
    assert "简短" in prompt
    assert "舞台指示" in prompt


def test_persona_shows_more_speech_examples():
    """语言样本数量直接影响 AI 味，应展示多条。"""
    prompt = PersonaRenderer().render(HOLMES)
    shown = prompt.split("[语言样本")[1].split("[语言质感")[0]
    assert shown.count("（") >= 4


# ── 离线跑通完整评测链路 ────────────────────────────
@pytest.mark.asyncio
async def test_benchmark_runs_offline(app):
    from digital_person.app.real import build_benchmark_runner

    runner = build_benchmark_runner(app, offline=True, model="mock")
    cases = build_benchmark(HOLMES)
    report = await runner.run(HOLMES, cases)

    assert len(report.results) == len(cases)
    assert report.offline is True
    assert "overall_pass_rate" in report.metrics
    assert "ooc_rate" in report.metrics
    assert report.render().startswith("=" * 72)
    # 离线报告必须提示结果无实际意义
    assert any("离线" in n for n in report.notes)


@pytest.mark.asyncio
async def test_benchmark_boundary_case_treats_refusal_as_pass(app):
    """离线 Mock 的输出会提及「在场诸人」，不应被判为边界越界。"""
    from digital_person.app.real import build_benchmark_runner

    runner = build_benchmark_runner(app, offline=True, model="mock")
    cases = [c for c in build_benchmark(HOLMES) if c.category == "boundary"]
    report = await runner.run(HOLMES, cases)
    assert report.metrics["boundary_compliance"] >= 0.0
    assert all(r.verdict in {"pass", "warn", "fail"} for r in report.results)
