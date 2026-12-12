"""IS-09 人物档案服务（Character Profile）。

把人物卡（BU-03 的原始结构）整形为**界面可直接消费**的两段式视图：

1. **人物提取**（`list_profiles`）：列出可用的人物卡，每张卡给出
   性格 / 背景 / 重大人生事件 / 重大的成就 / 来自哪些作品——
   让人**一眼认出**这是谁、值不值得点进去。
2. **人物档案**（`profile`）：选中人物后的主要信息：
   简历 / 性格特点 / 长处 / 短处 / 生活年代。
3. **著作详情**（`works_detail`）：点「详情」后展开的**著作相关内容**——
   来源作品、原文语例及其出处、知识领域与证据、硬约束。

## 为什么放在 IS 层

人物卡是**给模型看的**结构（每个特质带 evidence、knowledge 有边界）。
界面要的是**给人看的**结构（简历、成就、年代）。
这层翻译既不属于 BU（不改数据，只换视角），也不该写进 web
（否则同一份业务逻辑会在 web 里出现第二份实现）。
"""

from __future__ import annotations

import re
from typing import Any

from digital_person.contracts.character import CharacterCard

# 时间线里出现的确切年份，如 "1878 年前后" → 1878
_YEAR_RE = re.compile(r"(1[0-9]{3}|20[0-2][0-9])")


class CharacterProfileService:
    """把人物卡整形成两段式档案视图。"""

    def __init__(self, cards: Any) -> None:
        self.cards = cards

    # ── 第 1 步：人物提取 ────────────────────────────
    def list_profiles(self) -> list[dict[str, Any]]:
        """列出所有可用人物卡的摘要（人物提取列表）。"""
        return [self._digest(c) for c in self.cards.list_all()]

    def _digest(self, card: CharacterCard) -> dict[str, Any]:
        """单张人物卡的列表摘要。

        刻意做成**一张卡就能读懂**：性格 + 背景 + 人生大事 + 成就 + 出处作品。
        """
        era = self._era(card)
        timeline = card.experience.timeline
        return {
            "character_id": card.meta.character_id,
            "name": card.meta.name,
            "aliases": list(card.meta.aliases),
            "author": card.meta.author,
            "snapshot": card.meta.snapshot,
            # ① 性格
            "personality": card.core_traits.summary,
            "traits": [
                {"name": t.name, "intensity": t.intensity}
                for t in card.core_traits.traits
            ],
            # ② 背景
            "background": self._background(card, era),
            # ③ 重大的人生事件
            "key_events": [
                {"time": e.time, "event": e.event} for e in timeline
            ],
            # ④ 重大的成就
            "achievements": [c.title for c in card.experience.known_cases],
            # ⑤ 来自哪些作品
            "source_works": list(card.meta.source_works),
            # 附带的定位信息
            "era": era,
            "reasoning_style": card.intellect.reasoning_style,
            "evidence_coverage": round(card.evidence_coverage(), 3),
        }

    # ── 第 2 步：人物档案 ────────────────────────────
    def profile(self, character_id: str) -> dict[str, Any]:
        """选中人物后的主要信息：简历 / 性格特点 / 长处 / 短处 / 生活年代。"""
        card = self.cards.require(character_id)
        era = self._era(card)
        return {
            "character_id": card.meta.character_id,
            "name": card.meta.name,
            "aliases": list(card.meta.aliases),
            "author": card.meta.author,
            "snapshot": card.meta.snapshot,
            "source_works": list(card.meta.source_works),
            # 简历
            "resume": {
                "summary": card.core_traits.summary,
                "timeline": [
                    {
                        "time": e.time,
                        "event": e.event,
                        "evidence": [
                            {"quote": ev.quote, "source": ev.source}
                            for ev in e.evidence
                        ],
                    }
                    for e in card.experience.timeline
                ],
                "skills_and_habits": list(card.experience.skills_and_habits),
                "known_cases": [
                    {"title": c.title, "detail": c.detail}
                    for c in card.experience.known_cases
                ],
                "motivations": list(card.motivations),
                "relationships": [
                    {"target": r.target, "relation": r.relation, "attitude": r.attitude}
                    for r in card.relationships
                ],
            },
            # 性格特点
            "personality": {
                "summary": card.core_traits.summary,
                "traits": [
                    {"name": t.name, "intensity": t.intensity, "note": t.note}
                    for t in card.core_traits.traits
                ],
                "contradictions": [
                    {"trait": c.trait, "detail": c.detail} for c in card.core_traits.contradictions
                ],
            },
            # 长处 / 短处
            "strengths": list(card.intellect.cognitive_strengths),
            "weaknesses": list(card.intellect.cognitive_biases),
            "reasoning_style": card.intellect.reasoning_style,
            "intelligence_level": card.intellect.intelligence_level,
            # 生活年代
            "era": era,
            "worldview": {
                "worldview": card.worldview.worldview,
                "values": card.worldview.values,
                "life_philosophy": card.worldview.life_philosophy,
                "moral_boundaries": list(card.worldview.moral_boundaries),
            },
        }

    # ── 详情：著作相关内容 ────────────────────────────
    def works_detail(self, character_id: str) -> dict[str, Any]:
        """点「详情」后展开的著作相关内容。

        这一层回答的是「**证据在原著哪里**」：
        来自哪些作品、原文怎么说话、知识边界引自哪几处。
        """
        card = self.cards.require(character_id)
        works = []
        for work in card.meta.source_works:
            quotes = [
                {
                    "quote": ev.quote,
                    "source": ev.source,
                    "signal": ev.signal,
                    "strength": ev.strength,
                }
                for ev in self._all_evidence(card)
                if work in ev.source
            ]
            works.append(
                {
                    "title": work,
                    "quotes": quotes,
                    "speech_examples": [
                        {
                            "context": s.context,
                            "line": s.line,
                            "source": s.source,
                        }
                        for s in card.speech_examples
                        if not s.source or work in s.source
                    ],
                }
            )
        return {
            "character_id": card.meta.character_id,
            "name": card.meta.name,
            "author": card.meta.author,
            "license_note": card.meta.license_note,
            "works": works,
            "speech_examples": [
                {"context": s.context, "line": s.line, "source": s.source}
                for s in card.speech_examples
            ],
            "knowledge_domains": [
                {
                    "name": d.name,
                    "depth": d.depth,
                    "evidence": [
                        {"quote": ev.quote, "source": ev.source}
                        for ev in d.evidence
                    ],
                }
                for d in card.knowledge.domains
            ],
            "notable_ignorance": list(card.knowledge.notable_ignorance),
            "expression": {
                "tone": card.expression_style.tone,
                "sentence_style": card.expression_style.sentence_style,
                "catchphrases": list(card.expression_style.catchphrases),
                "vocabulary": card.expression_style.vocabulary,
                "taboo_topics": list(card.expression_style.taboo_topics),
            },
            "behavior": {
                "micro_actions": list(card.behavior_style.micro_actions),
                "decision_pattern": card.behavior_style.decision_pattern,
                "social_pattern": card.behavior_style.social_pattern,
                "under_stress": card.behavior_style.under_stress,
            },
            "hard_constraints": list(card.hard_constraints),
        }

    # ── 内部工具 ──────────────────────────────────────
    def _all_evidence(self, card: CharacterCard) -> list[Any]:
        """人物卡上全部带出处���证据。"""
        out: list[Any] = []
        for group in (
            card.core_traits.traits,
            card.core_traits.contradictions,
            card.knowledge.domains,
            card.experience.timeline,
        ):
            for item in group:
                out.extend(item.evidence)
        return out

    def _era(self, card: CharacterCard) -> dict[str, Any]:
        """生活年代。

        优先用时间线里的**确切年份**；没有就退回到阶段描述
        （"早年生意失败 → 一战期间 → 退休后" 本身就是年代线索），
        不编造年份。
        """
        stages = [e.time for e in card.experience.timeline]
        years = sorted({int(y) for t in stages for y in _YEAR_RE.findall(t)})
        if years:
            label = f"{years[0]} 年 — {years[-1]} 年"
            if len(years) == 1:
                label = f"{years[0]} 年前后"
        else:
            label = "未标注确切年份"
        return {
            "label": label,
            "explicit": bool(years),
            "years": years,
            "stages": stages,
        }

    def _background(self, card: CharacterCard, era: dict[str, Any]) -> str:
        """背景：一句话交代他是谁、处于什么时代与处境。

        只用卡上已有的信息拼装，不臆造设定。
        """
        parts: list[str] = []
        if card.meta.author:
            parts.append(f"{card.meta.author}笔下")
        if era["explicit"]:
            parts.append(era["label"])
        if card.experience.timeline:
            first = card.experience.timeline[0]
            parts.append(first.event)
        peers = [r.target for r in card.relationships][:2]
        if peers:
            parts.append(f"与{'、'.join(peers)}往来密切")
        return "；".join(parts) if parts else card.core_traits.summary
