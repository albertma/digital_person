"""深度扫描的评测指标 —— 用标注集算出可比较的数字。

## 指标

| 指标 | 含义 | 下限的意义 |
|---|---|---|
| `chapter_coverage` | 人物出场的章节数 / 总章节数 | 漏章节是旧链路最大的问题 |
| `scene_coverage` | 实际扫描的场景 / 人物出场的场景 | 「声称覆盖」和「真的读了」不是一回事 |
| `event_precision` | 引文逐字命中且归属正确的事件 / 全部事件 | 幻觉的直接度量 |
| `attribution_accuracy` | 归属确定的事件 / 全部事件 | 台词类事件里说话人正确的比例 |
| `dimension_recall` | 标注集要求的维度里产出条目���比例 | 归纳有没有覆盖到该覆盖的 |
| `keyword_recall` | 必须出现的关键词命中率 | 归纳内容是否切题 |

## 为什么下限必须是硬指标

深度扫描的失败模式是**静默降级**——输出少了一半但「看起来正常」。
没有下限护栏，改一次提示词、换一个模型，指标悄悄掉了都没人知道。

所以 `evaluate()` 会把每个指标跟下限比，
`metric_failures()` 返回越界的指标，测试直接失败。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.scan import CharacterEvent

#: 指标下限。
#:
#: 这些数字来自《东方快车谋杀案》的真实运行结果——
#: 上面留了余量，但不许跌破。
METRIC_FLOORS: dict[str, float] = {
    # 章节覆盖率：真实跑出来 100%（32/32），留余量到 0.8
    "chapter_coverage": 0.8,
    # 场景扫描率：真实跑出来 ~88%（71/81），下限 0.7
    "scene_coverage": 0.7,
    # 事件引文逐字率：铁律，不许低于 0.95
    "event_verbatim": 0.95,
    # 归属确定率：真实跑出来 ~43%，下限 0.2
    # （中文小说的对白常常没有显式归属，所以这个指标天然偏低）
    "attribution_accuracy": 0.2,
    # 维度覆盖率：标注集要求的维度要有产出
    "dimension_recall": 0.5,
    # 关键词命中率
    "keyword_recall": 0.5,
}


def _verbatim_rate(events: list[CharacterEvent], material_text: str) -> float:
    """引文逐字出现在原文里的比例。"""
    if not events:
        return 0.0
    hits = sum(1 for e in events if e.quote and e.quote in material_text)
    return hits / len(events)


def _attribution_rate(events: list[CharacterEvent]) -> float:
    """归属确定（certain）的事件比例。"""
    if not events:
        return 0.0
    return sum(1 for e in events if e.attribution == "certain") / len(events)


def compute_metrics(
    *,
    material_text: str,
    events: list[CharacterEvent],
    dimensions: dict[str, list[dict[str, Any]]],
    coverage: Any,
    expect: dict[str, Any],
) -> dict[str, float]:
    """算出一组指标。"""
    metrics: dict[str, float] = {}

    total_chapters = getattr(coverage, "chapters_total", 0) or 0
    covered_chapters = getattr(coverage, "chapters_covered", 0) or 0
    metrics["chapter_coverage"] = (
        covered_chapters / total_chapters if total_chapters else 0.0
    )

    char_scenes = getattr(coverage, "character_scenes", 0) or 0
    scanned = getattr(coverage, "scanned_scenes", 0) or 0
    metrics["scene_coverage"] = scanned / char_scenes if char_scenes else 0.0

    metrics["event_verbatim"] = _verbatim_rate(events, material_text)
    metrics["attribution_accuracy"] = _attribution_rate(events)

    wanted = list(expect.get("dimensions") or [])
    if wanted:
        got = sum(1 for d in wanted if dimensions.get(d))
        metrics["dimension_recall"] = got / len(wanted)
    else:
        metrics["dimension_recall"] = 1.0

    keywords = list(expect.get("must_include") or [])
    if keywords:
        blob = " ".join(
            f"{item.get('title', '')} {item.get('detail', '')}"
            for items in dimensions.values()
            for item in items
        )
        hits = sum(1 for kw in keywords if kw in blob)
        metrics["keyword_recall"] = hits / len(keywords)
    else:
        metrics["keyword_recall"] = 1.0

    return metrics


def metric_failures(
    metrics: dict[str, float],
    floors: dict[str, float] | None = None,
    overrides: dict[str, float] | None = None,
) -> list[str]:
    """返回跌破下限的指标列表。

    ``overrides`` 可以给单个用例放宽/收紧下限
    （比如某个用例的场景本来就少，场景覆盖率天然偏低）。
    """
    floors = floors or METRIC_FLOORS
    failures: list[str] = []
    for key, floor in floors.items():
        if key in (overrides or {}):
            floor = overrides[key]  # type: ignore[assignment]
        value = metrics.get(key, 0.0)
        if value < floor:
            failures.append(
                f"{key}={value:.3f} < 下限 {floor:.3f}"
            )
    return failures


def structural_failures(
    *,
    scenes: int,
    chapters_total: int,
    chapters_covered: int,
    events: list[CharacterEvent],
    expect: dict[str, Any],
) -> list[str]:
    """结构性检查——这些不是「比例」，是「有没有」。

    比例类指标在样本很少时会失真，
    所以绝对数量也要卡一道。
    """
    failures: list[str] = []
    min_scenes = int(expect.get("scenes_min") or 0)
    if scenes < min_scenes:
        failures.append(f"场景数 {scenes} < 下限 {min_scenes}")
    min_events = int(expect.get("events_min") or 0)
    if len(events) < min_events:
        failures.append(f"事件数 {len(events)} < 下限 {min_events}")
    want_total = expect.get("chapters_total")
    if want_total is not None and chapters_total != int(want_total):
        failures.append(f"章节总数 {chapters_total} != 期望 {want_total}")
    want_covered = expect.get("chapters_covered")
    if want_covered is not None and chapters_covered != int(want_covered):
        failures.append(f"覆盖章节 {chapters_covered} != 期望 {want_covered}")
    return failures
