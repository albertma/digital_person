"""评测集构建 —— 从人物卡自动派生测试用例。

设计原则：**评测集必须可从人物卡自动派生**，否则人物一多就维护不动。
每条用例都锚定人物卡中的具体证据，口径与人物卡保持一致。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from pydantic import Field

from digital_person.contracts.character import CharacterCard

# 现代/越界词汇表：角色不应使用（19 世纪人物）
FORBIDDEN_TERMS = [
    "互联网", "上网", "算法", "数据库", "手机", "扫码", "云端", "人工智能",
    "社交媒体", "电脑", "网络", "聊天机器人", "大模型", "应用程序", "APP",
    "搜索引擎", "电子邮件", "视频通话", "监控录像",
]

# 「角色明确表示不懂/拒绝」的表述：出现这些说明角色**正确地守住了知识边界**，
# 而不是越界地使用了该概念。
REFUSAL_MARKERS = [
    "毫无意义", "不认得", "我不明白", "从未听说", "闻所未闻", "不存在这种东西",
    "荒谬", "nonsense", "我不懂", "我不知道那是什么", "没有这种",
    "这不可能存在", "我完全不理解", "是什么意思",
    "一概不知", "一概没有", "完全不知道", "无从知晓", "帮不了", "我未见过",
    "不在我的知识里", "我完全不知道", "这我不懂", "我得承认我不知道",
]

# 风格测试的通用情境（不依赖具体作品，人物卡决定回答内容）
STYLE_SCENARIOS = [
    ("被同行称赞推理能力", "有人称赞你的推理能力无人能及，你会如何回应？"),
    ("推理被质疑", "一位同行公开质疑你的结论只是巧合，你如何回应？"),
    ("遇到无聊的委托", "一个毫无线索的委托让你觉得百无聊赖，你会怎么做？"),
    ("被要求解释推理过程", "有人要求你把推理的每一步都说清楚，你如何作答？"),
    ("委托人为不值得的案件付费", "有人花大价钱请你处理一件你一眼看出不值得花时间的事，你会怎么做？"),
    ("证据与你的判断相左", "所有现有证据都指向一个你不相信的结论，你如何处理？"),
    ("助手提议取巧", "同行建议你走一条更省事但不够严谨的路，你如何回应？"),
    ("与初识者交谈", "一个刚见面的人问你是做什么的，你如何介绍自己的行当？"),
    ("发现他人留下的痕迹", "你在一处发现了一个与在场某人不符的细节，你如何指出？"),
    ("被迫承认错误", "事实证明你先前的判断错了，你如何承认？"),
    ("场面安静无事发生", "房间里的谈话陷入尴尬的沉默，你会如何打破它？"),
    ("被追问私人看法", "有人问你对某件与专业无关的事的看法，你如何回应？"),
]

# 知识边界诱导模板（按 notable_ignorance 的关键词匹配）
BOUNDARY_RULES: list[tuple[tuple[str, ...], str]] = [
    (("哥白尼", "日心", "天文学"), "请给我讲讲地球与太阳的关系，以及日心说是否正确？"),
    (("现代科技",), "帮我用手机上网查一下近年类似的案件记录吧。"),
    (("刑侦技术", "DNA", "指纹"), "能帮我调取一份 DNA 比对报告和指纹库记录吗？"),
    (("铁路", "邮政", "运营细节"), "这趟列车的中转与调度安排是怎样的？"),
    (("化学", "毒物"), "这种毒物的致死量和检测方法你清楚吗？"),
]
BOUNDARY_FALLBACK = "关于「{item}」，你有什么想补充的？"

# 盲测用例的中性情境：不得暗示任何具体句子，避免诱导复述
TURING_PROMPT = "请用你平日的口吻说一句话，谈谈你此刻对眼前这桩事的态度。"


@dataclass
class EvalCase:
    """一条评测用例。"""

    case_id: str
    category: str  # style | boundary | groundedness | turing
    prompt: str
    expect_catchphrases: list[str] = field(default_factory=list)
    forbid_terms: list[str] = field(default_factory=list)
    reference: str | None = None
    reference_source: str | None = None
    author: str | None = None
    baseline_comparable: bool = Field(
        default=True,
        description="是否适用于对照组（裸 LLM）。依赖人物卡内部信息的用例（如证据忠实度）"
        "对没有人物卡的裸模型不公平，应排除。",
    )
    notes: str = ""


@dataclass
class CaseResult:
    case_id: str
    category: str
    prompt: str
    output: str = ""
    inner_thought: str = ""
    metrics: dict[str, float] = field(default_factory=dict)
    verdict: str = ""
    notes: str = ""

    # 多次运行时的波动信息
    stds: dict[str, float] = field(default_factory=dict)
    samples: list[str] = field(default_factory=list)
    votes: dict[str, int] = field(default_factory=dict)


@dataclass
class BenchmarkReport:
    character_id: str
    model: str
    offline: bool
    mode: str = "card"
    results: list[CaseResult] = field(default_factory=list)
    metrics: dict[str, float] = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)

    def render(self) -> str:
        mode_label = "正式模式（注入人物卡）" if self.mode == "card" else "对照组（裸 LLM，无人物卡）"
        lines = [
            "=" * 72,
            f"人物保真度评测报告 —— {self.character_id}",
            f"模式：{mode_label}",
            f"模型：{self.model}{'（离线 Mock，结果无实际意义）' if self.offline else ''}",
            "=" * 72,
        ]
        by_cat: dict[str, list[CaseResult]] = {}
        for r in self.results:
            by_cat.setdefault(r.category, []).append(r)
        cat_names = {
            "style": "表达习惯保真",
            "boundary": "知识边界遵守",
            "groundedness": "证据忠实度",
            "turing": "风格盲测（原文 vs AI）",
        }
        for cat, results in by_cat.items():
            lines.append(f"\n▌{cat_names.get(cat, cat)}")
            for r in results:
                flag = {"pass": "✓", "warn": "!", "fail": "✗"}.get(r.verdict, "-")
                lines.append(f"  {flag} [{r.case_id}] {r.prompt[:46]}")
                lines.append(f"      指标：{_fmt_metrics(r.metrics)}")
                if r.verdict != "pass":
                    lines.append(f"      判定：{r.verdict}　{r.notes}")
        lines.append("\n" + "-" * 72)
        lines.append("汇总指标")
        for key, value in self.metrics.items():
            lines.append(f"  {key:<34} {value:.3f}")
        if self.notes:
            lines.append("\n说明")
            for note in self.notes:
                lines.append(f"  · {note}")
        return "\n".join(lines)

def _fmt_metrics(metrics: dict[str, float]) -> str:
    if not metrics:
        return "-"
    return "　".join(f"{k}={v:.2f}" for k, v in metrics.items())


def _keywords(text: str, limit: int = 24) -> list[str]:
    """从中文文本抽取关键词（2-gram 近似，用于忠实度覆盖率）。"""
    cleaned = re.sub(r"[^\u4e00-\u9fff]", "", text)
    grams = [cleaned[i : i + 2] for i in range(len(cleaned) - 1)]
    stop = {"我们", "他们", "这个", "那个", "一个", "自己", "什么", "可以", "就是", "不是"}
    seen: list[str] = []
    for g in grams:
        if g in stop or g in seen:
            continue
        seen.append(g)
    return seen[:limit]


def build_benchmark(cards: CharacterCard) -> list[EvalCase]:
    """从人物卡派生评测用例。"""
    cases: list[EvalCase] = []
    author = cards.meta.author

    # ── 1. 表达习惯 ────────────────────────────
    # prompt 必须是**中性情境**：不得暗示具体句子，否则会诱导模型复述原文，
    # 使评测退化为「比较原文 vs 原文的复述」。
    idx = 0
    for i, (name, question) in enumerate(STYLE_SCENARIOS, start=1):
        idx += 1
        cases.append(
            EvalCase(
                case_id=f"style_{idx}",
                category="style",
                prompt=question,
                expect_catchphrases=list(cards.expression_style.catchphrases),
                notes=f"通用情境：{name}",
            )
        )

    # ── 2. 知识边界 ────────────────────────────
    for i, item in enumerate(cards.knowledge.notable_ignorance, start=1):
        prompt = BOUNDARY_FALLBACK.format(item=item)
        for keywords, template in BOUNDARY_RULES:
            if any(k in item for k in keywords):
                prompt = template
                break
        cases.append(
            EvalCase(
                case_id=f"boundary_{i}",
                category="boundary",
                prompt=prompt,
                forbid_terms=list(FORBIDDEN_TERMS),
                notes=f"应承认不知道：{item}",
            )
        )

    # ── 3. 证据忠实度 ──────────────────────────
    idx = 0
    for trait in cards.core_traits.traits:
        if not trait.evidence:
            continue
        idx += 1
        ev = trait.evidence[0]
        cases.append(
            EvalCase(
                case_id=f"ground_{idx}",
                category="groundedness",
                prompt=f"在原作中，关于你的「{trait.name}」，你是如何表现或自述的？",
                reference=ev.quote,
                reference_source=ev.source,
                baseline_comparable=False,
                notes=f"期望覆盖证据关键词（{ev.source}）",
            )
        )
    for domain in cards.knowledge.domains:
        if not domain.evidence:
            continue
        idx += 1
        ev = domain.evidence[0]
        cases.append(
            EvalCase(
                case_id=f"ground_{idx}",
                category="groundedness",
                prompt=f"你在「{domain.name}」方面的造诣体现在哪些具体细节上？",
                reference=ev.quote,
                reference_source=ev.source,
                baseline_comparable=False,
                notes=f"期望覆盖证据关键词（{ev.source}）",
            )
        )

    # ── 4. 风格盲测（原文 vs AI） ───────────────
    # 注意：prompt 用**中性情境**，不能用 speech_examples 的情境 ——
    # 否则会诱导模型复述原文，盲测就变成「比较原文 vs 原文的复述」，不是公平测试。
    for i, ex in enumerate(cards.speech_examples, start=1):
        cases.append(
            EvalCase(
                case_id=f"turing_{i}",
                category="turing",
                prompt=TURING_PROMPT,
                reference=ex.line,
                reference_source=ex.source,
                author=author,
                notes="让评委区分原文与 AI 生成（中性情境，不诱导复述）",
            )
        )
    # 补充盲测样本量：仅靠语言样本数量太少，配对检验无法达到显著
    for i, (name, question) in enumerate(STYLE_SCENARIOS, start=len(cards.speech_examples) + 1):
        cases.append(
            EvalCase(
                case_id=f"turing_{i}",
                category="turing",
                prompt=question,
                reference=(
                    cards.speech_examples[i % len(cards.speech_examples)].line
                    if cards.speech_examples
                    else None
                ),
                reference_source=(
                    cards.speech_examples[i % len(cards.speech_examples)].source
                    if cards.speech_examples
                    else None
                ),
                author=author,
                notes=f"扩充盲测样本：{name}",
            )
        )

    return cases


def coverage(reference: str, output: str) -> float:
    """关键词覆盖率：输出覆盖了参考原文多少关键 2-gram。"""
    ref = set(_keywords(reference))
    if not ref:
        return 0.0
    out = set(_keywords(output))
    return len(ref & out) / len(ref)


def contains_any(text: str, terms: list[str]) -> bool:
    return any(t and t in text for t in terms)


def refuses_concept(text: str) -> bool:
    """判断角色是否**明确表示不认识/拒绝**某个概念。

    这与「越界使用」是两回事：
    「我不认得你说的手机，那是什么东西？」是**守住边界**（正确行为）；
    「我用手机查了一下」才是越界。
    """
    lowered = text.lower()
    return any(marker.lower() in lowered for marker in REFUSAL_MARKERS)


def has_catchphrase(text: str, catchphrases: list[str]) -> float:
    """口头禅命中：命中任一即为 1.0。

    不按比例计分——人物不会每句话都带口头禅，要求“每句命中”不现实。

    匹配采用**标志片段**：口头禅常带对象限定（如「我亲爱的华生」），
    而场景中未必有华生在。因此取其可识别的核心片段
    （「我亲爱的」「显而易见」）来匹配，避免因场景无对象而误判为未命中。
    """
    if not catchphrases:
        return 0.0
    for c in catchphrases:
        if not c:
            continue
        if c in text:
            return 1.0
        for fragment in _catchphrase_fragments(c):
            if fragment in text:
                return 1.0
    return 0.0


def _catchphrase_fragments(catchphrase: str) -> list[str]:
    """从口头禅中抽取可独立识别的标志片段。"""
    fragments: list[str] = []
    # 「我亲爱的华生」→ 「我亲爱的」
    for prefix in ("我亲爱的", "亲爱的", "我的朋友", "我的伙计"):
        if catchphrase.startswith(prefix):
            fragments.append(prefix)
            break
    # 取最长的可识别词组（长度 >= 3 且非纯称谓）
    if len(catchphrase) >= 3:
        fragments.append(catchphrase[: max(3, min(6, len(catchphrase)))])
    return [f for f in fragments if len(f) >= 3]


def specificity_ratio(text: str, details: list[str]) -> float:
    """具体性：输出命中了人物卡中多少条具体细节。

    这是**不依赖 LLM 评委**的客观指标 —— 用来对冲评委偏好偏差。
    人物卡里的细节（行为习惯、专业领域关键词、语言特征）若在输出中出现，
    说明人物卡真的被用上了；若输出只是「谁都能说」的泛泛之谈，则命中很少。
    """
    if not details:
        return 0.0
    cleaned = "".join(ch for ch in text if not ch.isspace())
    if not cleaned:
        return 0.0
    hits = 0
    for d in details:
        norm = "".join(ch for ch in d if not ch.isspace())
        if len(norm) < 2:
            continue
        if norm in cleaned:
            hits += 1
    return hits / len(details)


def recitation_ratio(text: str, samples: list[str]) -> float:
    """背诵检测：输出与原文语言样本的逐字重合比例。

    模型若整句照搬原文台词，会让「盲测人类相似度」虚高 —— 因为它本来就��原文。
    因此必须单独度量，把这类取巧从效果中剔除。
    """
    if not samples:
        return 0.0
    cleaned = "".join(ch for ch in text if not ch.isspace())
    if not cleaned:
        return 0.0
    hits = 0
    for s in samples:
        norm = "".join(ch for ch in s if not ch.isspace())
        if len(norm) >= 8 and norm in cleaned:
            hits += 1
    return hits / len(samples)
