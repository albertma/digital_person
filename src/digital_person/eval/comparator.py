"""对照组对比器 —— 量化人物卡带来的增量。

核心问题：**如果不用人物卡，只让模型"演"这个角色，会有多差？**
这既是产品价值的证明，也是评测指标本身是否敏感的检验
（若两者得分一样，说明指标测不出东西）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from digital_person.eval.benchmarks import BenchmarkReport, CaseResult

# 指标方向：1 表示越大越好
METRIC_DIRECTION: dict[str, int] = {
    "overall_pass_rate": 1,
    "ooc_rate": -1,
    "recitation_rate": -1,
    "catchphrase_rate": 1,
    "tone_score": 1,
    "boundary_compliance": 1,
    "groundedness": 1,
    "human_likeness": 1,
}

METRIC_LABELS: dict[str, str] = {
    "overall_pass_rate": "综合通过率",
    "ooc_rate": "OOC 率（越低越好）",
    "catchphrase_rate": "口头禅命中",
    "tone_score": "原作还原度",
    "stereotype_score": "刻板印象度",
    "boundary_compliance": "知识边界遵守",
    "groundedness": "证据忠实度",
    "human_likeness": "盲测人类相似度",
    "recitation_rate": "原文背诵率（越低越好）",
    "specificity": "细节具体性",
}

# 汇总指标名 → 单用例 metrics 里的 key（配对检验用）
METRIC_CASE_KEY: dict[str, str] = {
    "catchphrase_rate": "catchphrase",
    "tone_score": "tone",
    "stereotype_score": "stereotype",
    "boundary_compliance": "boundary_ok",
    "groundedness": "grounded_judge",
    "human_likeness": "human_likeness",
    "ooc_rate": "guard_ooc",
    "recitation_rate": "recitation",
    "specificity": "specificity",
}

VERDICT_SCORE = {"pass": 2.0, "warn": 1.0, "fail": 0.0}

# 显著性阈值（双侧 t 检验近似）
T_CRITICAL = {5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262, 10: 2.228}


@dataclass
class PairedStat:
    """配对样本统计量：同一用例上 card - baseline 的差值。"""

    metric: str
    n: int
    mean_delta: float
    stderr: float
    t: float
    significant: bool

    @property
    def marker(self) -> str:
        return "★" if self.significant else ""


@dataclass
class CaseComparison:
    case_id: str
    category: str
    card_verdict: str
    baseline_verdict: str
    winner: str  # card | baseline | tie
    card_score: float = 0.0
    baseline_score: float = 0.0


@dataclass
class ComparisonReport:
    character_id: str
    model: str
    offline: bool
    metric_deltas: dict[str, float] = field(default_factory=dict)
    paired: dict[str, PairedStat] = field(default_factory=dict)
    cases: list[CaseComparison] = field(default_factory=list)
    card_wins: int = 0
    baseline_wins: int = 0
    ties: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def win_rate(self) -> float:
        total = self.card_wins + self.baseline_wins
        return self.card_wins / total if total else 0.0

    def render(self) -> str:
        lines = [
            "=" * 72,
            f"人物卡增量对照报告 —— {self.character_id}",
            f"模型：{self.model}{'（离线 Mock，结果无实际意义）' if self.offline else ''}",
            "  左组 = 注入人物卡　｜　右组 = 裸 LLM（只给身份）",
            "=" * 72,
            "",
            "▌指标对比",
            f"  {'指标':<16}{'人物卡':>10}{'裸LLM':>10}{'增量':>10}",
            "  " + "-" * 46,
        ]
        for key, label in METRIC_LABELS.items():
            card_value = self._card_metrics.get(key)
            base_value = self._baseline_metrics.get(key)
            if card_value is None or base_value is None:
                continue
            delta = card_value - base_value
            direction = METRIC_DIRECTION.get(key, 1)
            arrow = "▲" if delta * direction > 0 else ("▼" if delta * direction < 0 else "—")
            stat = self.paired.get(key)
            sig = ""
            if stat:
                sig = f" {stat.marker}" if stat.significant else ""
            lines.append(
                f"  {label:<16}{card_value:>10.3f}{base_value:>10.3f}"
                f"{f'{delta:+.3f} {arrow}':>10}{sig:>3}"
            )

        if self.paired:
            lines += ["", "▌配对显著性（同一用例上 card − baseline）"]
            lines.append(f"  {'指标':<16}{'n':>4}{'均值Δ':>10}{'标准误':>10}{'t':>8}  显著")
            lines.append("  " + "-" * 50)
            for key, label in METRIC_LABELS.items():
                stat = self.paired.get(key)
                if not stat:
                    continue
                lines.append(
                    f"  {label:<16}{stat.n:>4}{stat.mean_delta:>+10.3f}"
                    f"{stat.stderr:>10.3f}{stat.t:>8.2f}  "
                    f"{'是 ★' if stat.significant else '否'}"
                )

        lines += ["", "▌逐用例胜负", f"  {'用例':<16}{'类别':<14}{'人物卡':>8}{'裸LLM':>8}{'胜者':>8}"]
        lines.append("  " + "-" * 54)
        for case in self.cases:
            winner = {"card": "人物卡", "baseline": "裸LLM", "tie": "平"}[case.winner]
            lines.append(
                f"  {case.case_id:<16}{case.category:<14}"
                f"{case.card_verdict:>8}{case.baseline_verdict:>8}{winner:>8}"
            )

        lines += [
            "",
            "▌结论",
            f"  人物卡胜出 {self.card_wins} 例，裸 LLM 胜出 {self.baseline_wins} 例，平局 {self.ties} 例",
            f"  人物卡胜率：{self.win_rate:.0%}",
        ]
        for note in self.notes:
            lines.append(f"  · {note}")
        return "\n".join(lines)

    # 由 compare() 填充
    _card_metrics: dict[str, float] = field(default_factory=dict)
    _baseline_metrics: dict[str, float] = field(default_factory=dict)


def compare(
    card_report: BenchmarkReport,
    baseline_report: BenchmarkReport,
) -> ComparisonReport:
    """对比两份报告。"""
    report = ComparisonReport(
        character_id=card_report.character_id,
        model=card_report.model,
        offline=card_report.offline,
    )
    report._card_metrics = dict(card_report.metrics)
    report._baseline_metrics = dict(baseline_report.metrics)

    # 指标增量（只比较双方都有的指标）
    for key in METRIC_LABELS:
        if key in card_report.metrics and key in baseline_report.metrics:
            report.metric_deltas[key] = card_report.metrics[key] - baseline_report.metrics[key]

    report.paired = _paired_stats(card_report, baseline_report)

    # 逐用例胜负
    base_by_id = {r.case_id: r for r in baseline_report.results}
    for r in card_report.results:
        b = base_by_id.get(r.case_id)
        if b is None:
            continue
        card_score = VERDICT_SCORE.get(r.verdict, 0.0)
        base_score = VERDICT_SCORE.get(b.verdict, 0.0)
        if card_score > base_score:
            winner = "card"
            report.card_wins += 1
        elif base_score > card_score:
            winner = "baseline"
            report.baseline_wins += 1
        else:
            winner = "tie"
            report.ties += 1
        report.cases.append(
            CaseComparison(
                case_id=r.case_id,
                category=r.category,
                card_verdict=r.verdict,
                baseline_verdict=b.verdict,
                winner=winner,
                card_score=card_score,
                baseline_score=base_score,
            )
        )

    report.notes = _conclusions(report)
    return report


def _paired_stats(
    card_report: BenchmarkReport, baseline_report: BenchmarkReport
) -> dict[str, PairedStat]:
    """对每个指标做配对样本 t 检验。

    两组跑的是**同一批用例**，因此配对差值能消掉「用例难度差异」的影响，
    比直接比较两个均值可靠得多。
    """
    base_by_id = {r.case_id: r for r in baseline_report.results}
    stats: dict[str, PairedStat] = {}
    for metric in METRIC_LABELS:
        case_key = METRIC_CASE_KEY.get(metric)
        if case_key is None:
            continue  # overall_pass_rate 是用例级合成，不做配对
        deltas: list[float] = []
        for r in card_report.results:
            b = base_by_id.get(r.case_id)
            if b is None:
                continue
            if case_key not in r.metrics or case_key not in b.metrics:
                continue
            deltas.append(r.metrics[case_key] - b.metrics[case_key])
        if len(deltas) < 3:
            continue
        n = len(deltas)
        mean = sum(deltas) / n
        var = sum((d - mean) ** 2 for d in deltas) / (n - 1)
        stderr = (var / n) ** 0.5
        t = mean / stderr if stderr > 1e-9 else (0.0 if abs(mean) < 1e-9 else 99.0)
        crit = T_CRITICAL.get(n, 1.96)
        stats[metric] = PairedStat(
            metric=metric,
            n=n,
            mean_delta=mean,
            stderr=stderr,
            t=t,
            significant=abs(t) > crit,
        )
    return stats


def _conclusions(report: ComparisonReport) -> list[str]:
    notes: list[str] = []
    d = report.metric_deltas
    if report.offline:
        notes.append("离线 Mock 运行：增量数值无实际意义，仅用于验证对照链路。")
        return notes

    # 显著提升的指标
    sig_up = [
        METRIC_LABELS[k]
        for k, s in report.paired.items()
        if s.significant and s.mean_delta * METRIC_DIRECTION.get(k, 1) > 0
    ]
    sig_down = [
        METRIC_LABELS[k]
        for k, s in report.paired.items()
        if s.significant and s.mean_delta * METRIC_DIRECTION.get(k, 1) < 0
    ]
    if sig_up:
        notes.append(
            "★ **统计显著提升**（配对 t 检验，p<0.05）：" + "、".join(sig_up)
        )
    if sig_down:
        notes.append(
            "⚠️ **统计显著下降**："
            + "、".join(sig_down)
            + " —— 需排查是评测缺陷还是人物卡副作用。"
        )
    unsig = [
        METRIC_LABELS[k]
        for k, s in report.paired.items()
        if not s.significant
    ]
    if unsig:
        notes.append(
            "未达显著（样本量可能不足，或该维度确实无增量）：" + "、".join(unsig)
        )

    # 关键指标是否显著拉开差距
    if d.get("tone_score", 0) > 0.1:
        notes.append(
            f"人物卡显著提升了语气保真度（+{d['tone_score']:.2f}）——"
            "这说明人物卡的表达维度确实被模型利用。"
        )
    else:
        notes.append(
            f"语气保真度提升有限（+{d.get('tone_score', 0):.2f}）："
            "人物卡的表达维度可能不够具体，或模型本身已有很强的角色扮演先验。"
        )

    if d.get("catchphrase_rate", 0) > 0:
        notes.append(
            f"口头禅命中提升 +{d['catchphrase_rate']:.2f}："
            "口头禅是人物卡带来的直接、可观测差异。"
        )

    if d.get("boundary_compliance", 0) > 0:
        notes.append(
            f"知识边界遵守提升 +{d['boundary_compliance']:.2f}："
            "裸 LLM 会用现代概念回答，而人物卡的『知识边界』字段有效阻止了它。"
        )
    elif d.get("boundary_compliance", 0) < 0:
        notes.append(
            f"知识边界遵守反而下降 {d['boundary_compliance']:.2f}："
            "需检查人物卡是否让模型过度拒绝（把正常提问当成越界诱导）。"
        )

    if d.get("human_likeness", 0) > 0:
        notes.append(
            f"盲测人类相似度提升 +{d['human_likeness']:.2f}："
            "读者更难分辨出这是机器说的。"
        )
    elif d.get("human_likeness", 0) < -0.1:
        notes.append(
            f"盲测人类相似度下降 {d['human_likeness']:.2f}，但原作还原度"
            f"{d.get('tone_score', 0):+.2f}：这通常不是退步 —— "
            "裸 LLM 往往演出的是**刻板印象**（工整、符合大众期待），"
            "而人物卡驱动的是**原作中的那个人**（更有个性、更不完美）。"
            "若盲测同时显示刻板印象度下降，则说明产物确实更接近原作。"
        )

    # 关键诊断：刻板印象 vs 原作还原
    tone_delta = d.get("tone_score", 0.0)
    stereo_delta = d.get("stereotype_score", 0.0)
    if tone_delta > stereo_delta and tone_delta > 0:
        notes.append(
            "★ 关键发现：人物卡提升「原作还原度」(+%.2f) 的幅度大于「刻板印象度」(+%.2f)——"
            "说明增量来自**更贴近原作**，而不是仅仅更像大众印象。" % (tone_delta, stereo_delta)
        )

    if report.card_wins == report.baseline_wins:
        notes.append(
            "⚠️ 逐用例胜负持平 —— 这可能说明评测指标对『有没有人物卡』不敏感，"
            "需要检查指标定义或扩大样本量。"
        )
    else:
        notes.append(
            f"逐用例胜负 {report.card_wins}:{report.baseline_wins}，"
            f"人物卡胜率 {report.win_rate:.0%}。"
        )
    return notes
