"""对照组（裸 LLM）基线的回归测试。

这些测试锁住对照实验的**实验有效性**：
1. 对照组的 prompt 里绝不能出现人物卡内容；
2. 两组必须跑同一批可比用例；
3. 线上评测链路与对照链路必须同口径。
"""

from __future__ import annotations

import pytest

from digital_person.app.container import build_application
from digital_person.app.fixtures import ALL_CARDS
from digital_person.app.mock_provider import MockProvider
from digital_person.contracts.output import Perception
from digital_person.core.bu.runtime import CharacterRuntime, PersonaRenderer
from digital_person.eval.benchmarks import build_benchmark
from digital_person.eval.comparator import compare
from digital_person.eval.runner import BenchmarkRunner


@pytest.fixture()
def app():
    application = build_application()
    for card in ALL_CARDS:
        application.cards.save(card)
    return application


def _holmes(app):
    return app.cards.require("holmes_canon_v1")


def test_minimal_persona_contains_no_card_details(app):
    """对照组 prompt 不得泄漏任何人物卡设定。"""
    card = _holmes(app)
    minimal = PersonaRenderer().render_minimal(card)

    # 人物卡里极具辨识度的内容不得出现
    for leak in (
        "elementary",  # 口头禅
        "我亲爱的华生",  # 口头禅
        "1887",  # 生卒年
        "gas",  # 化学领域关键词
        " morphine",  # 知识边界关键词
        "小提琴",  # 行为习惯
    ):
        assert leak.lower() not in minimal.lower(), f"对照组 prompt 泄露了人物卡内容：{leak}"

    # 但必须保留身份，否则不构成「扮演该角色」的基线
    assert "福尔摩斯" in minimal or "Sherlock Holmes" in minimal


def test_full_persona_contains_card_details(app):
    """正式模式的 prompt 必须包含人物卡的关键设定。"""
    card = _holmes(app)
    full = PersonaRenderer().render(card)
    assert "elementary" in full.lower()
    assert "福尔摩斯" in full


def test_respond_use_card_flag_changes_prompt(app):
    """use_card=False 时必须走 minimal 分支。"""
    card = _holmes(app)
    app.cards.save(card)
    perception = Perception(character_id=card.meta.character_id, scene_description="场景")

    captured: list[str] = []

    class _Spy(MockProvider):
        async def generate(self, request):  # type: ignore[override]
            captured.append(request.system or "")
            return await super().generate(request)

    for model_name in list(app.gateway.providers):
        app.gateway.providers[model_name] = _Spy(name=model_name)

    import asyncio

    asyncio.run(app.runtime.respond(card.meta.character_id, perception, use_card=False))
    assert captured, "没有捕获到 prompt"
    assert "elementary" not in captured[-1].lower()


def test_baseline_skips_non_comparable_cases(app):
    """对照组必须跳过依赖人物卡内部信息的用例。"""
    card = _holmes(app)
    cases = build_benchmark(card)
    assert any(not c.baseline_comparable for c in cases), "用例集里应有不适用于对照组的用例"

    runner = BenchmarkRunner(
        runtime=app.runtime,
        guard=app.guard,
        gateway=app.gateway,
        structured=app.structured,
        offline=True,
        model="mock",
        mode="baseline",
    )
    report = _run(runner, card, cases)
    # 对照组结果里不应出现 groundedness 类用例
    assert all(r.category != "groundedness" for r in report.results)
    assert len(report.results) < len(cases)


def test_both_modes_use_same_case_set(app):
    """两组必须跑同一批可比用例，否则对比不成立。"""
    card = _holmes(app)
    cases = [c for c in build_benchmark(card) if c.baseline_comparable]

    card_runner = BenchmarkRunner(
        app.runtime, app.guard, app.gateway, app.structured, True, "mock", "card"
    )
    base_runner = BenchmarkRunner(
        app.runtime, app.guard, app.gateway, app.structured, True, "mock", "baseline"
    )
    card_report = _run(card_runner, card, cases)
    base_report = _run(base_runner, card, cases)

    assert {r.case_id for r in card_report.results} == {r.case_id for r in base_report.results}


def test_compare_reports_paired_stats(app):
    """对比器必须输出配对统计量。"""
    card = _holmes(app)
    cases = [c for c in build_benchmark(card) if c.baseline_comparable]
    card_runner = BenchmarkRunner(
        app.runtime, app.guard, app.gateway, app.structured, True, "mock", "card"
    )
    base_runner = BenchmarkRunner(
        app.runtime, app.guard, app.gateway, app.structured, True, "mock", "baseline"
    )
    comparison = compare(
        _run(card_runner, card, cases), _run(base_runner, card, cases)
    )
    assert comparison.paired, "缺少配对统计量"
    assert comparison.card_wins + comparison.baseline_wins + comparison.ties == len(cases)
    assert "配对显著性" in comparison.render()


def test_repeat_merges_samples(app):
    """多次运行必须取均值并记录标准差。"""
    card = _holmes(app)
    cases = build_benchmark(card)[:2]
    runner = BenchmarkRunner(
        app.runtime, app.guard, app.gateway, app.structured, True, "mock", "card"
    )
    report = _run(runner, card, cases, repeat=3)
    assert len(report.results) == 2
    for r in report.results:
        assert r.votes, "缺少投票统计"
        assert sum(r.votes.values()) == 3


def _run(runner, card, cases, repeat=1):
    import asyncio

    return asyncio.run(runner.run(card, cases, repeat=repeat))


def test_recitation_ratio_detects_verbatim_copy():
    """背诵检测必须能识别逐字照搬。"""
    from digital_person.eval.benchmarks import recitation_ratio

    samples = ["无趣是这世上唯一真正的罪。华生，去把琴拿来。", "另一句完全不同的话。"]
    copied = "无趣是这世上唯一真正的罪。华生，去把琴拿来。"
    assert recitation_ratio(copied, samples) > 0
    assert recitation_ratio("事实会说话，我需要更多证据。", samples) == 0


def test_specificity_ratio_counts_card_details():
    """具体性指标按命中的人物卡细节比例计分。"""
    from digital_person.eval.benchmarks import specificity_ratio

    details = ["小提琴", "化学", "观察入微"]
    text = "我在小提琴的琴弦上找线索，而化学痕迹说明了一切。"
    assert specificity_ratio(text, details) == 2 / 3  # 命中「小提琴」「化学」

def test_catchphrase_matches_on_flag_fragment():
    """口头禅带对象限定时，应能用标志片段匹配。"""
    from digital_person.eval.benchmarks import has_catchphrase

    cps = ["我亲爱的华生", "显而易见"]
    assert has_catchphrase("我亲爱的朋友，事实摆在眼前。", cps) == 1.0
    assert has_catchphrase("显而易见，这不可能。", cps) == 1.0
    assert has_catchphrase("今天天气不错。", cps) == 0.0


def test_baseline_prompt_has_no_language_samples(app):
    """对照组 prompt 不得包含语言样本（否则裸模型也能抄原文）。"""
    card = _holmes(app)
    minimal = PersonaRenderer().render_minimal(card)
    for ex in card.speech_examples:
        assert ex.line not in minimal


def test_full_persona_forbids_verbatim_recitation(app):
    """正式 prompt 必须禁止照抄原文台词。"""
    card = _holmes(app)
    full = PersonaRenderer().render(card)
    assert "台词库" in full or "整句照搬" in full


def test_skip_results_excluded_from_metrics(app):
    """skip（调用失败）的用例不得计入通过率分母。"""
    from digital_person.eval.benchmarks import CaseResult

    card = _holmes(app)
    runner = BenchmarkRunner(
        app.runtime, app.guard, app.gateway, app.structured, True, "mock", "card"
    )
    results = [
        CaseResult(case_id="a", category="style", prompt="", verdict="pass", metrics={"tone": 1.0}),
        CaseResult(case_id="b", category="style", prompt="", verdict="skip", metrics={}),
        CaseResult(case_id="c", category="style", prompt="", verdict="fail", metrics={"tone": 0.2}),
    ]
    metrics = runner._aggregate(results)
    assert metrics["overall_pass_rate"] == 0.5  # 1 pass / 2 scored
    assert metrics["skipped_rate"] == 1 / 3


def test_profile_overview_is_placed_at_the_top_of_the_persona(app):
    """人物总纲必须放在提示词**最前面**（身份之后、性格之前）。

    这份提示词其余部分全是并列清单
    （性格三条 / 思维三条 / 表达五条 / 行为三条……），
    每一段都在回答「他有哪些属性」，
    总纲是唯一回答「**这个人整体是什么样的人**」的段落。
    """
    from digital_person.contracts.character import Profile, Throughline

    card = _holmes(app)
    card.profile = Profile(
        overview="福尔摩斯是一个把解释力看得比一切都重的人。",
        throughlines=[
            Throughline(
                title="先解释，再怀疑",
                chain="要求每件事都有解释 → 所以先构造假设 → 所以从不接受巧合",
                dimensions=["thinking_habit"],
            )
        ],
    )
    full = PersonaRenderer().render(card)

    assert "[人物总纲]" in full
    assert "福尔摩斯是一个把解释力看得比一切都重的人。" in full
    assert "先解释，再怀疑" in full
    # 总纲在身份之后、性格之前
    assert full.index("[角色身份]") < full.index("[人物总纲]")
    assert full.index("[人物总纲]") < full.index("[性格]")
    # 主线段落也在总纲里
    assert "[这个人的行事主线]" in full


def test_persona_without_profile_has_no_profile_block(app):
    """没有总纲时不应出现空区块。"""
    card = _holmes(app)
    full = PersonaRenderer().render(card)
    assert "[人物总纲]" not in full
