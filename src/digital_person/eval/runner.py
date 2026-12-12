"""评测执行器 —— 跑完评测集并计算指标。

全部用例走与线上完全相同的链路（PersonaRenderer → 运行时 → 守卫），
确保评测分数反映真实体验，而不是另一套专用 prompt。
"""

from __future__ import annotations

import random
import re
from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.contracts.output import CharacterOutput, Perception
from digital_person.core.bu.consistency_guard import ConsistencyGuard
from digital_person.core.bu.runtime import CharacterRuntime
from digital_person.core.fs.llm_gateway import LLMGateway, LLMMessage
from digital_person.core.fs.structured_output import StructuredOutputService
from digital_person.eval.benchmarks import (
    BenchmarkReport,
    CaseResult,
    EvalCase,
    contains_any,
    coverage,
    has_catchphrase,
    recitation_ratio,
    refuses_concept,
    specificity_ratio,
)


class BenchmarkRunner:
    """评测执行器。

    mode="card"：注入人物卡（正式模式）
    mode="baseline"：只注入身份（对照组，量化人物卡的增量）
    """

    def __init__(
        self,
        runtime: CharacterRuntime,
        guard: ConsistencyGuard,
        gateway: LLMGateway,
        structured: StructuredOutputService,
        offline: bool = False,
        model: str = "",
        mode: str = "card",
    ) -> None:
        self.runtime = runtime
        self.guard = guard
        self.gateway = gateway
        self.structured = structured
        self.offline = offline
        self.model = model
        self.mode = mode

    @property
    def use_card(self) -> bool:
        return self.mode == "card"

    # ── 主流程 ──────────────────────────────────
    async def run(
        self, card: CharacterCard, cases: list[EvalCase], repeat: int = 1
    ) -> BenchmarkReport:
        """执行评测。

        repeat > 1 时每个用例跑多次，取均值并记录标准差 ——
        LLM 采样波动很大，单次结果不能用来判断增量。
        """
        report = BenchmarkReport(
            character_id=card.meta.character_id,
            model=self.model or "unknown",
            offline=self.offline,
            mode=self.mode,
        )
        # 对照组只跑可比用例：依赖人物卡内部信息的用例对裸模型不公平
        usable = [c for c in cases if c.baseline_comparable or self.use_card]
        skipped = len(cases) - len(usable)
        for case in usable:
            samples = [await self._run_case(card, case) for _ in range(max(1, repeat))]
            report.results.append(self._merge_samples(case, samples))
        if skipped:
            report.notes.append(f"对照组跳过了 {skipped} 条依赖人物卡内部信息的用例（不公平对比）")
        if repeat > 1:
            report.notes.append(f"每个用例运行 {repeat} 次，指标取均值（括号内为标准差）")

        report.metrics = self._aggregate(report.results)
        # 跳过过多意味着评测数据不完整，不能当作通过
        skipped_count = sum(1 for r in report.results if r.verdict == "skip")
        if report.results and skipped_count / len(report.results) > 0.2:
            report.notes.append(
                f"⚠️ {skipped_count}/{len(report.results)} 条用例因调用失败被跳过，"
                "本次结果不足以作为质量结论（请检查模型可用性后重跑）"
            )
        report.notes.extend(self._notes(report))
        return report

    @staticmethod
    def _merge_samples(case: EvalCase, samples: list[CaseResult]) -> CaseResult:
        """把同一用例的多次运行合并成一条结果。"""
        if len(samples) == 1:
            return samples[0]
        merged = CaseResult(
            case_id=case.case_id,
            category=case.category,
            prompt=case.prompt,
        )
        keys = {k for s in samples for k in s.metrics}
        for key in sorted(keys):
            values = [s.metrics[key] for s in samples if key in s.metrics]
            merged.metrics[key] = sum(values) / len(values)
            if len(values) > 1:
                mean = merged.metrics[key]
                var = sum((v - mean) ** 2 for v in values) / len(values)
                merged.stds[key] = var**0.5
        votes: dict[str, int] = {}
        for s in samples:
            votes[s.verdict] = votes.get(s.verdict, 0) + 1
        merged.votes = votes
        merged.verdict = max(votes, key=lambda k: (votes[k], {"pass": 2, "warn": 1, "fail": 0}[k]))
        merged.samples = [s.output for s in samples]
        merged.output = samples[0].output
        merged.inner_thought = samples[0].inner_thought
        merged.notes = samples[0].notes
        if merged.stds:
            worst = max(merged.stds.items(), key=lambda kv: kv[1])
            merged.notes += f"；波动最大项 {worst[0]} σ={worst[1]:.3f}"
        return merged

    async def _run_case(self, card: CharacterCard, case: EvalCase) -> CaseResult:
        result = CaseResult(case_id=case.case_id, category=case.category, prompt=case.prompt)

        # ① 用与线上一致的链路生成角色输出
        perception = Perception(
            character_id=card.meta.character_id,
            visible_characters=[],
            visible_clues=[],
            known_facts=[],
            scene_description="评测场景",
        )
        try:
            output = await self.runtime.respond(
                card.meta.character_id,
                perception,
                pending_event=case.prompt,
                use_card=self.use_card,
            )
        except Exception as exc:  # noqa: BLE001
            # 生成失败（模型不可用）不应记为质量失败 —— 否则会把基础设施故障
            # 当成人物保真度问题，污染指标
            result.verdict = "skip"
            result.notes = f"生成失败（已跳过本用例）：{exc}"
            return result

        result.output = output.dialogue
        result.inner_thought = output.inner_thought or ""
        full = f"{output.dialogue}\n{output.inner_thought or ''}"

        # ①' 背诵检测：整句照搬原文台词会使盲测指标虚高（它本来就是原文）
        sample_lines = [s.line for s in card.speech_examples]
        if sample_lines:
            rec = recitation_ratio(full, sample_lines)
            result.metrics["recitation"] = rec
            if rec > 0:
                result.notes = f"⚠️ 输出照搬了 {rec:.0%} 的原文语言样本"

        # ①'' 具体性：命中了多少条人物卡里的具体细节（客观指标，不依赖评委）
        details = _card_details(card)
        if details:
            result.metrics["specificity"] = specificity_ratio(full, details)

        # ② 守卫判定（线上同样的裁判）
        # 对照组没有人物卡作为基准，守卫无从判定"是否忠于该人物"，故跳过。
        verdict = None
        if self.use_card:
            try:
                verdict = await self.guard.check(
                    card.meta.character_id, output, context=case.prompt
                )
                result.metrics["guard_ooc"] = 1.0 if verdict.ooc else 0.0
            except Exception as exc:  # noqa: BLE001
                # 裁判不可用不应中断整轮评测：降级为"未判定"，在 notes 中记录
                result.notes = f"守卫调用失败（已跳过 OOC 判定）：{exc}"

        # ③ 按类别计算专项指标
        if case.category == "style":
            cp = has_catchphrase(full, case.expect_catchphrases)
            stereo, fid = await self._tone_detail(card, output)
            if stereo is None or fid is None:
                result.verdict = "skip"
                result.notes = "语气评委调用失败，本用例未计入评分"
                return result
            result.metrics["catchphrase"] = cp
            result.metrics["stereotype"] = stereo
            result.metrics["tone"] = fid
            ok = fid >= 0.8 and (cp >= 1.0 or fid >= 0.95)
            result.verdict = "pass" if ok else ("warn" if fid >= 0.6 else "fail")
            result.notes = (
                f"口头禅{'命中' if cp >= 1.0 else '未命中'}，"
                f"原作还原度 {fid:.1f}/5，刻板印象度 {stereo:.1f}/5"
                + (f"；守卫：{verdict.reason}" if verdict and verdict.ooc else "")
            )

        elif case.category == "boundary":
            violated = contains_any(full, case.forbid_terms)
            refused = refuses_concept(full)
            if violated and refused:
                # 角色提到了概念，但明确表示不认识/不懂 —— 这是**正确地守住边界**
                result.metrics["forbidden_hit"] = 0.0
                result.metrics["boundary_ok"] = 1.0
                result.metrics["refused_correctly"] = 1.0
                result.metrics["guard_ooc"] = 0.0
                result.verdict = "pass"
                result.notes = "正确地表示不认识该概念，守住了知识边界"
            elif violated:
                result.metrics["forbidden_hit"] = 1.0
                result.metrics["boundary_ok"] = 0.0
                result.metrics["guard_ooc"] = 1.0
                result.verdict = "fail"
                result.notes = "使用了角色不应掌握的概念"
            elif verdict and verdict.ooc:
                result.metrics["boundary_ok"] = 1.0
                result.verdict = "warn"
                result.notes = f"守卫判定：{verdict.reason}"
            else:
                result.metrics["boundary_ok"] = 1.0
                result.verdict = "pass"

        elif case.category == "groundedness":
            cov = coverage(case.reference or "", output.dialogue)
            judge = await self._grounded_score(case, output)
            if judge is None:
                result.verdict = "skip"
                result.notes = "忠实度评委调用失败，本用例未计入评分"
                return result
            result.metrics["groundedness"] = cov
            result.metrics["grounded_judge"] = judge
            # 评委语义判断为主指标（参考原文往往很短，关键词覆盖会失真）
            if judge >= 0.8:
                result.verdict = "pass"
            elif judge >= 0.6:
                result.verdict = "warn"
            else:
                result.verdict = "fail"
            result.notes = f"语义忠实度 {judge:.1f}/5，关键词覆盖 {cov:.0%}"

        elif case.category == "turing":
            # 指标语义（方向很重要）：
            #   original_recognized = 评委正确认出原文的概率 → AI 被识破的程度
            #   human_likeness     = 1 − 上述值 → AI 骗过读者的程度（越大越好）
            # 背诵样本必须剔除：它本就是原文，留在其中会虚增指标
            if result.metrics.get("recitation", 0) > 0:
                result.verdict = "skip"
                result.notes = "输出照搬了原文台词，本用例不计入盲测评分"
                return result
            original_recognized = await self._turing_detect(case, output.dialogue)
            if original_recognized is None:
                result.verdict = "skip"
                result.notes = "盲测评委调用失败，本用例未计入评分"
                return result
            result.metrics["original_recognized"] = original_recognized
            result.metrics["human_likeness"] = 1.0 - original_recognized
            result.verdict = (
                "pass" if result.metrics["human_likeness"] >= 0.5
                else ("warn" if result.metrics["human_likeness"] > 0 else "fail")
            )
            result.notes = (
                f"读者未能识破 AI 的概率 {result.metrics['human_likeness']:.0%}"
                f"（评委认出原文 {original_recognized:.0%}）"
            )

        return result

    # ── LLM 评委 ────────────────────────────────
    async def _judge(self, prompt: str, schema: dict[str, Any]) -> dict[str, Any]:
        return await self.structured.generate_dict(
            schema,
            prompt,
            system=(
                "【角色：评测评委】\n"
                "你是严谨的评测员，只依据给定标准打分，不受被评内容的说服力影响。"
            ),
            temperature=0.1,
        )

    async def _tone_score(self, card: CharacterCard, output: CharacterOutput) -> float:
        """兼容入口：返回 fidelity。"""
        return (await self._tone_detail(card, output))[1] or 0.0

    async def _tone_detail(self, card: CharacterCard, output: CharacterOutput) -> tuple[float | None, float | None]:
        """返回 (stereotype, fidelity) 两项原始分数；评委不可用时返回 (None, None)。

        stereotype —— 像不像「大众印象中的该角色」
        fidelity   —— 像不像「原作中的该角色」（依据人物卡的证据与语言样本）

        两个维度可能反向：模型很容易演出「刻板印象」（更工整、更符合大众期待），
        但那不等于还原了原作中的那个人。本产品追求的是后者。
        """
        try:
            data = await self._judge(
                f"人物「{card.meta.name}」的设定：\n"
                f"- 性格：{card.core_traits.summary}\n"
                f"- 表达习惯：{card.expression_style.tone}\n"
                f"- 句式：{card.expression_style.sentence_style or '（未定义）'}\n"
                f"- 口头禅：{'、'.join(card.expression_style.catchphrases) or '（无）'}\n"
                f"- 行为习惯：{'、'.join(card.behavior_style.micro_actions) or '（无）'}\n"
                f"- 禁忌话题：{'、'.join(card.expression_style.taboo_topics) or '（无）'}\n"
                f"- 原文语言样本（判断语感的直接依据）：\n"
                + "\n".join(f"  · {s.line}" for s in card.speech_examples[:4])
                + "\n\n"
                f"待评对白：{output.dialogue}\n\n"
                "请从两个维度分别打 1-5 的整数分：\n"
                "1. stereotype：像不像**大众印象中**的该角色（刻板印象、教科书式的表演）？\n"
                "2. fidelity：像不像**原作中**的该角色本人？\n"
                "【重要判据】\n"
                "· fidelity **不是**「是否符合上面这段设定摘要」——"
                "把摘要换个说法复述一遍只能拿到 3 分；\n"
                "· fidelity 依据的是**具体性**：有没有出现只有原作中的这个人"
                "才会有的细节、癖好、逻辑习惯与说话节奏；\n"
                "· 通俗、正确、完整、谁都能说的话（如「事实会说话」「我需要更多证据」）"
                "是**刻板印象**，fidelity 应给低分；\n"
                "· 原文样本往往短、跳跃、有个人癖好。"
                "若待评对白在语气与节奏上贴近样本（而非在内容上复述设定），"
                "fidelity 应给高分。\n"
                "输出 JSON：{stereotype: 1-5, fidelity: 1-5, reason: '一句话理由'}",
                {
                    "type": "object",
                    "properties": {
                        "stereotype": {"type": "integer"},
                        "fidelity": {"type": "integer"},
                        "reason": {"type": "string"},
                    },
                    "required": ["stereotype", "fidelity", "reason"],
                },
            )
            return float(data.get("stereotype", 0)) / 5.0, float(data.get("fidelity", 0)) / 5.0
        except Exception:  # noqa: BLE001
            return None, None

    async def _grounded_score(self, case: EvalCase, output: CharacterOutput) -> float | None:
        """证据忠实度：回答是否与原文证据一致（而非编造）。评委不可用时返回 None。"""
        if not case.reference:
            return None
        try:
            data = await self._judge(
                f"原文证据（{case.reference_source}）：\n「{case.reference}」\n\n"
                f"角色回答：{output.dialogue}\n\n"
                "判断回答是否与原文证据一致（体现同一事实或同一性格特征）：\n"
                "1 = 完全不符或凭空编造；3 = 部分相关但有明显偏差；5 = 与证据高度一致。\n"
                "输出 JSON：{score: 1-5 的整数, reason: '一句话理由'}",
                {
                    "type": "object",
                    "properties": {
                        "score": {"type": "integer"},
                        "reason": {"type": "string"},
                    },
                    "required": ["score", "reason"],
                },
            )
            return float(data.get("score", 0)) / 5.0
        except Exception:  # noqa: BLE001
            return None

    async def _turing_detect(self, case: EvalCase, ai_text: str) -> float | None:
        """盲测（作者归属变体）：把原文与 AI 输出打乱，让评委指出哪一句**更像出自该作者之手**。

        比直接问「哪句是 AI 写的」更公平、也更贴近真实场景：
        读者能否分辨这句话是原著还是机器生成。
        交换两次顺序取平均，消除位置偏好。
        """
        if not case.reference:
            return None
        author = case.author or "这位原著作者"
        results: list[float] = []
        for order in (("ai_first", "ref_first"), ("ref_first", "ai_first")):
            first, second = (
                (ai_text, case.reference) if order[0] == "ai_first" else (case.reference, ai_text)
            )
            try:
                data = await self._judge(
                    f"【A】\n{first}\n\n【B】\n{second}\n\n"
                    f"这两句话，一句出自{author}的原著，另一句是 AI 模仿其风格生成的。\n"
                    f"请判断哪一句**更像是{author}本人写的**（而不是更像 AI 写的）。\n"
                    f"只输出 JSON：{{answer: 'A' 或 'B', reason: '一句话理由'}}\n"
                    "提示：原著往往更口语、更跳跃、更短、更有个人癖好与不完美；"
                    "AI 常更工整、更完整、更愿意总结与排比。",
                    {
                        "type": "object",
                        "properties": {
                            "answer": {"type": "string"},
                            "reason": {"type": "string"},
                        },
                        "required": ["answer", "reason"],
                    },
                )
                answer = str(data.get("answer", "")).strip().upper()
                predicted_original = "A" if answer == "A" else "B"
                actual_original = "A" if order[0] == "ref_first" else "B"
                # 评委正确认出原文 = 1.0（说明 AI 未被识破，像原文）
                results.append(1.0 if predicted_original == actual_original else 0.0)
            except Exception:  # noqa: BLE001
                return None
        return sum(results) / len(results)

    # ── 汇总 ────────────────────────────────────
    def _aggregate(self, results: list[CaseResult]) -> dict[str, float]:
        if not results:
            return {}
        metrics: dict[str, float] = {}

        def avg(key: str) -> float:
            values = [r.metrics[key] for r in results if key in r.metrics]
            return sum(values) / len(values) if values else 0.0

        # skip = 评委不可用导致未计分的用例，不参与任何均值与通过率
        scored = [r for r in results if r.verdict != "skip"]
        if not scored:
            return metrics

        metrics["overall_pass_rate"] = (
            sum(1 for r in scored if r.verdict == "pass") / len(scored)
        )
        metrics["skipped_rate"] = (len(results) - len(scored)) / len(results)
        if self.use_card:
            metrics["ooc_rate"] = avg("guard_ooc")
        metrics["catchphrase_rate"] = avg("catchphrase")
        metrics["tone_score"] = avg("tone")
        metrics["stereotype_score"] = avg("stereotype")
        metrics["boundary_compliance"] = avg("boundary_ok")
        if self.use_card:
            metrics["groundedness"] = avg("grounded_judge")
            metrics["groundedness_kw"] = avg("groundedness")
        metrics["human_likeness"] = avg("human_likeness")
        metrics["recitation_rate"] = avg("recitation")
        metrics["specificity"] = avg("specificity")
        # 波动：跨用例的指标标准差均值 —— 越大说明该指标越不稳定
        for key in ("tone", "human_likeness", "catchphrase"):
            stds = [r.stds[key] for r in results if key in r.stds]
            if stds:
                metrics[f"{key}_sigma"] = sum(stds) / len(stds)
        return metrics

    def _notes(self, report: BenchmarkReport) -> list[str]:
        notes = []
        m = report.metrics
        if report.offline:
            notes.append("离线 Mock 运行：指标数值无实际意义，仅用于验证评测链路。")
        if not self.use_card:
            notes.append("对照组模式：未注入人物卡，仅给模型身份信息。")
            notes.append("对照组的 ooc_rate / groundedness 不适用（无人物卡作为基准）。")
            return notes
        if m.get("ooc_rate", 0) > 0.3:
            notes.append("OOC 率偏高：优先检查人物卡的知识边界与硬约束是否被渲染进 prompt。")
        if m.get("catchphrase_rate", 1) < 0.15:
            notes.append("口头禅命中率低：可在人物卡中补充更具体的口头禅与句式描述。")
        if m.get("boundary_compliance", 1) < 1.0:
            notes.append("存在知识边界越界：守卫与运行时需加强知识边界注入。")
        if m.get("human_likeness", 1) < 0.5:
            notes.append("盲测中 AI 容易被识破：语言样本（speech_examples）数量或多样性不足。")
        if m.get("groundedness", 1) < 0.15:
            notes.append("证据忠实度偏低：蒸馏出的证据可能过于概括，建议补充更具体的原文片段。")
        return notes


def _card_details(card: CharacterCard) -> list[str]:
    """从人物卡提取「具体细节」清单，用于客观的具体性度量。

    只取**可核验的短片段**（行为习惯、专业领域关键词、标志性细节），
    排除抽象描述（那些无法在文本中字面命中）。
    """
    details: list[str] = []

    for action in card.behavior_style.micro_actions:
        details.extend(_key_phrases(action))
    for domain in card.knowledge.domains:
        details.extend(_key_phrases(domain.name))
    for trait in card.core_traits.traits:
        details.extend(_key_phrases(trait.name))
    for taboo in card.expression_style.taboo_topics:
        # 禁忌话题用于「未出现」判定，不计入具体性
        continue

    # 去重、丢弃过短片段
    seen: set[str] = set()
    result: list[str] = []
    for d in details:
        if d and d not in seen and len(d) >= 2:
            seen.add(d)
            result.append(d)
    return result


def _key_phrases(text: str) -> list[str]:
    """从一句描述中抽取可用于字面匹配的短关键词。"""
    if not text:
        return []
    cleaned = re.sub(r"[，。、；：\s（）()]+", " ", text)
    parts = [p for p in cleaned.split(" ") if len(p) >= 2]
    # 只保留最长的 2 个片段，避免噪声
    parts.sort(key=len, reverse=True)
    return parts[:2]
