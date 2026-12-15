"""Mock LLM Provider —— 离线可跑的确定性 Provider。

用途：
1. 无需 API Key 即可跑通全链路 Demo 与测试。
2. 作为真实 Provider 的契约参考（实现 LLMProvider 即可接入）。
"""

from __future__ import annotations

import hashlib
import random
import json
import re
from typing import Any

from digital_person.core.fs.llm_gateway import LLMProvider, LLMRequest, LLMResponse


def _split_merge_sections(payload: str) -> dict[str, str]:
    """把合并提示拆成「维度 → 段落」。"""
    labels = {
        "性格": "trait",
        "性格摘要": "trait_summary",
        "思考习惯": "thinking_habit",
        "推理方式": "reasoning_style",
        "行为习惯": "behavior_habit",
        "表达习惯": "speech_habit",
        "句式": "sentence_style",
        "口头禅": "catchphrase",
        "称呼方式": "address_habit",
        "用词": "vocabulary",
        "语气": "tone",
        "经历": "experience",
        "经验": "case",
        "世界观": "worldview",
        "价值观": "values",
        "人生观": "life_philosophy",
        "人物总纲": "profile_overview",
        "行事主线": "profile_throughline",
        "长处": "strength",
        "短处": "weakness",
        "关系": "relation",
    }
    sections: dict[str, str] = {}
    # 段落标题形如「【性格】（这一栏只放：……）」——括号里的说明要一并切掉
    blocks = re.split(r"\n【.+?】[^\n]*\n", "\n" + payload)
    names = re.findall(r"【(.+?)】", payload)
    for name, block in zip(names, blocks[1:], strict=False):
        key = labels.get(name)
        if not key:
            continue
        if key in sections:
            sections[key] += "\n" + block
        else:
            sections[key] = block
    return sections


#: 中文小说里常见的称号——用来从原文里找「另一个人」。
_MOCK_HONORIFICS = (
    "先生", "中尉", "医生", "小姐", "太太", "上校", "教授", "夫人",
)

#: 名字前面出现这些字，说明它是词的一部分而不是人名开头。
_MOCK_STOP = set(
    "与和把向对的了给是在从跟同里中为及也很就都又再才被让使请说看听拿送带"
    "以及、，。！？：；“”）】 \n\t"
)


def _mock_person_names(text: str, limit: int = 3) -> list[str]:
    """从原文里挑若干「带称号的人名」（mock 专用）。

    从称号往左找最近的词边界，取 2~4 字：
    「里与华生医生」→「华生医生」，「杜波斯克中尉」→「杜波斯克中尉」。
    """
    names: list[str] = []
    for honorific in sorted(_MOCK_HONORIFICS, key=len, reverse=True):
        idx = text.find(honorific)
        while idx != -1 and len(names) < limit:
            for length in (2, 3, 4):
                start = idx - length
                if start < 0:
                    break
                prev = text[start - 1] if start > 0 else " "
                if prev in _MOCK_STOP:
                    name = text[start:idx] + honorific
                    if name not in names:
                        names.append(name)
                    break
            idx = text.find(honorific, idx + 1)
        if len(names) >= limit:
            break
    return names


def _mock_person_name(text: str) -> str:
    """兼容旧调用：只要一个名字。"""
    names = _mock_person_names(text, 1)
    return names[0] if names else ""


def _section_items(text: str, marker: str) -> list[str]:
    """从一个段落里取出某个标记下面的条目。"""
    if not text:
        return []
    idx = text.find(marker)
    if idx < 0:
        return []
    rest = text[idx + len(marker):]
    items: list[str] = []
    for line in rest.split("\n"):
        line = line.strip()
        if not line:
            continue
        # 遇到非条目行就停——不然会一路读进后面的
        # 「要求：」段落甚至 JSON 字段说明里去。
        if not line.startswith("-"):
            break
        items.append(line.lstrip("- ").strip())
    return items


def _entry_name(item: str) -> str:
    """「标题：展开」→ 标题。"""
    if "：" in item:
        return item.split("：", 1)[0].strip()
    return item


def _entry_detail(item: str) -> str:
    """「标题：展开」→ 展开。"""
    if "：" in item:
        return item.split("：", 1)[1].strip()
    return ""


def _strip_label(text: str) -> str:
    """去掉「标签：」前缀。

    整段文字型维度在提示里会写成「语气：冷静、自信」，
    搬回输出字段时要还原成纯文本，不然会变成「语气：语气：……」。
    """
    if "：" in text:
        head, rest = text.split("：", 1)
        if len(head) <= 6 and rest.strip():
            return rest.strip()
    return text.strip()


def _parse_address_habits(items: list[str]) -> dict[str, str]:
    """「对华生 → 我亲爱的华生」→ {"华生": "我亲爱的华生"}。"""
    out: dict[str, str] = {}
    for item in items:
        if "→" not in item:
            continue
        key, value = item.split("→", 1)
        key = key.strip()
        if key.startswith("对"):
            key = key[1:]
        if key:
            out[key] = value.strip()
    return out


def _join_texts(parts) -> str:
    """把几段文字拼成一段——句号后面不再加顿号。"""
    out = ""
    for p in parts:
        p = (p or "").strip()
        if not p:
            continue
        if not out:
            out = p
        elif out.endswith(("。", "！", "？", "；", "，")):
            out += p
        else:
            out += "；" + p
    return out


def _stable_int(text: str, modulo: int) -> int:
    return int(hashlib.sha256(text.encode("utf-8")).hexdigest(), 16) % modulo


class MockProvider:
    """按请求内容做确定性响应。"""

    def __init__(self, name: str = "mock") -> None:
        self.name = name
        self.calls = 0

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.calls += 1
        payload = request.messages[-1].content if request.messages else ""
        system = request.system or ""
        schema = request.response_schema or {}

        text = self._dispatch(system, payload, schema)
        return LLMResponse(
            text=text,
            model=request.model or self.name,
            prompt_tokens=len(payload) // 4,
            completion_tokens=len(text) // 4,
            latency_ms=5,
            cost_usd=0.0,
            metadata={"mock": True},
        )

    # ── 分派 ────────────────────────────────────
    def _dispatch(self, system: str, payload: str, schema: dict[str, Any]) -> str:
        """按 system 中的显式角色标记分派，避免关键词误伤。"""
        if "【角色：一致性裁判】" in system:
            return self._ooc_verdict(payload)
        if "【角色：评测评委】" in system:
            return self._judge(payload)
        if "【角色：行动仲裁】" in system:
            return self._arbitration(payload)
        if "【角色：叙事导演】" in system:
            return self._director_decision(payload)
        if "【角色：人物蒸馏】" in system:
            return self._character_card(payload)
        if "【角色：人物知识抽取】" in system:
            return self._extraction(payload)
        if "【角色：文学梗概提炼】" in system:
            return self._synopsis(payload)
        if "【角色：人物卡合并】" in system:
            return self._merge_card(payload)
        if "【角色：人物卡归纳】" in system:
            return self._synthesize_card(payload)
        if "【角色：人物事件抽取】" in system:
            return self._scan_events(payload)
        if "【角色：章节叙事整理】" in system:
            return self._scan_digest(payload)
        if "【角色：章节人物档案整理】" in system:
            return self._chapter_profile(payload)
        if "【角色：标题归并】" in system:
            return self._title_groups(payload)
        if "【角色：引文补抄】" in system:
            return self._quote_backfill(payload)
        if "【角色：人物要素归纳】" in system:
            return self._scan_induce(payload)
        if "【角色：人物总纲】" in system:
            return self._profile(payload)
        if "【角色：全书梗概】" in system:
            return self._book_synopsis(payload)
        if "【角色：人物故事线】" in system:
            return self._character_storyline(payload)
        # 默认：人物四元组输出
        return self._character_output(payload)

    def _judge(self, payload: str) -> str:
        """评测评委：确定性打分，仅用于跑通评测链路。"""
        if '"answer"' in payload:
            answer = "A" if _stable_int(payload, 2) == 0 else "B"
            return json.dumps({"answer": answer, "reason": "mock 判定"}, ensure_ascii=False)
        score = 3 + _stable_int(payload, 3)
        return json.dumps(
            {"score": score, "reason": "mock 评分"}, ensure_ascii=False
        )

    # ── 各场景的确定性响应 ──────────────────────
    def _character_output(self, payload: str) -> str:
        n = _stable_int(payload, 1000)
        other = self._extract_between(payload, "【在场人物】", "\n") or "在场诸人"
        emotion = random.choice(["专注", "微微怃怒", "淡然", "兴致勃勃"])
        return json.dumps(
            {
                "inner_thought": f"（第 {n} 次推演）先确认已知事实，再看有无被忽略的细节。",
                "dialogue": f"事实如此，{other}若不认可，便拿出你的证据来。",
                "action": {"type": "examine", "target": "环境细节", "note": "俯身查看"},
                "emotion": emotion,
                "memory_updates": [
                    {"type": "episodic", "content": "在场景中与他人交换了看法", "importance": 0.6}
                ],
                "knowledge_needed": [],
            },
            ensure_ascii=False,
        )

    def _director_decision(self, payload: str) -> str:
        present = self._extract_between(payload, "在场：", "\n")
        names = [
            p.strip()
            for p in present.replace("、", ",").replace("，", ",").split(",")
            if p.strip()
        ]
        return json.dumps(
            {
                "scene_update": {},
                "dispatch": names,
                "beat_guidance": "让其中一人先提出与其他人不一致的方法论",
                "arbitration": [],
                "notes": "调度一轮对话",
            },
            ensure_ascii=False,
        )

    def _arbitration(self, payload: str) -> str:
        return json.dumps(
            {
                "result": "行动取得进展，但只推进了一小步。",
                "discovered_clue": {
                    "clue_id": f"clue_{_stable_int(payload, 99)}",
                    "desc": "一处此前无人注意的痕迹",
                    "known_to": [],
                },
                "established_fact": None,
                "scene_change": None,
                "notes": "线索被发现",
            },
            ensure_ascii=False,
        )

    def _ooc_verdict(self, payload: str) -> str:
        # 关键词启发式：出现现代词汇判为越界
        modern = ["互联网", "算法", "数据库", "手机", "扫码", "云端", "AI", "模型训练"]
        hit = [m for m in modern if m in payload]
        if hit:
            return json.dumps(
                {
                    "ooc": True,
                    "severity": "major",
                    "violated_dimension": "知识边界",
                    "reason": f"出现了人物不应掌握的概念: {hit}",
                    "suggested_fix": None,
                },
                ensure_ascii=False,
            )
        return json.dumps(
            {
                "ooc": False,
                "severity": "none",
                "violated_dimension": None,
                "reason": None,
                "suggested_fix": None,
            },
            ensure_ascii=False,
        )

    def _extraction(self, payload: str) -> str:
        """人物知识抽取：mock 版逐字回引召回片段，保证证据校验能通过。"""
        name = self._extract(payload, "提取人物「")
        name = name.split("」")[0] if "」" in name else "人物"
        # 用正则取类别，避免把后面的中文标点一起吃进来
        found = re.search(r'category\s*固定为\s*"?(\w+)"?', payload)
        category = found.group(1) if found else "trait"
        if category not in (
            "trait",
            "case",
            "knowledge",
            "experience",
            "speech_habit",
            "thinking_habit",
            "values",
            "worldview",
            "life_philosophy",
            "story_synopsis",
        ):
            category = "trait"
        # 抓取第 1 段原文，作为该条的逐字引用
        blocks = self._extract_between(payload, "【原文片段】", "\n\n要求")
        quote = ""
        source = "mock 作品"
        if blocks:
            first = blocks.split("\n\n")[0]
            lines = [ln for ln in first.split("\n") if ln.strip()]
            quote = lines[-1].strip() if lines else ""
            # 首行形如 "[1] 《书名》" —— 取出真实书名做出处
            if lines:
                m = re.search(r"《(.+?)》", lines[0])
                if m:
                    source = m.group(1)
        return json.dumps(
            {
                "items": [
                    {
                        "category": category,
                        "title": f"{name}的{mock_category_label(category)}",
                        "detail": f"由《{source}》相关原文片段归纳得出。",
                        "evidence": [
                            {
                                "quote": quote,
                                "source": source,
                                "signal": "narrator",
                                "strength": "canon",
                            }
                        ],
                    }
                ]
            },
            ensure_ascii=False,
        )

    def _synopsis(self, payload: str) -> str:
        """故事梗概：mock 版用第一段原文逐字回引。"""
        title = "作品"
        m = re.search(r"《(.+?)》", payload)
        if m:
            title = m.group(1)
        blocks = self._extract_between(payload, "【原文片段】", "\n\n要求")
        quote = ""
        if blocks:
            first = blocks.split("\n\n")[0]
            lines = [ln for ln in first.split("\n") if ln.strip()]
            quote = lines[-1].strip() if lines else ""
        return json.dumps(
            {
                "synopsis": f"《{title}》讲述了一个以「{quote}」为线索展开的故事。",
                "key_points": [f"故事围绕《{title}》展开。"],
                "evidence": [
                    {
                        "quote": quote,
                        "source": title,
                        "signal": "narrator",
                        "strength": "canon",
                    }
                ],
            },
            ensure_ascii=False,
        )

    def _character_storyline(self, payload: str) -> str:
        """人物故事线：mock 版按章节顺序拼出一条流水账。"""
        chapters = []
        for line in payload.splitlines():
            m = re.match(r"第 (\d+) 章", line.strip())
            if m:
                chapters.append(int(m.group(1)))
        if not chapters:
            return json.dumps({"storylines": []}, ensure_ascii=False)
        return json.dumps(
            {
                "storylines": [
                    {
                        "title": "按章推进的调查",
                        "chain": "；".join(f"第{c}章继续调查" for c in chapters),
                        "chapters": chapters,
                    }
                ]
            },
            ensure_ascii=False,
        )

    def _book_synopsis(self, payload: str) -> str:
        """全书梗概：mock 版按章节顺序拼起每章的故事脉络。"""
        lines = []
        for line in payload.splitlines():
            line = line.strip()
            if line.startswith("故事脉络："):
                lines.append(line[len("故事脉络："):])
        synopsis = "。".join(lines)
        if len(synopsis) > 500:
            synopsis = synopsis[:500] + "……"
        return json.dumps(
            {"synopsis": synopsis, "key_points": lines[:5]},
            ensure_ascii=False,
        )

    def _scan_events(self, payload: str) -> str:
        """深度扫描 · 阶段③事件抽取：mock 版逐字回引原文。

        mock 必须遵守**逐字引用**铁律——否则校验层会把事件全丢掉，
        下游测试就测不到东西了。
        """
        name = self._extract(payload, "目标人物**「")
        if "」" not in name:
            name = self._extract(payload, "目标人物「")
        name = name.split("」")[0] if "」" in name else "人物"

        events: list[dict[str, Any]] = []
        # 从【原文片段】里逐段抓引号里的原话
        blocks = self._extract_between(payload, "【原文片段】", "\n\n【输出】")
        if not blocks:
            blocks = payload
        scene_id = ""
        for raw_block in blocks.split("\n\n"):
            block = raw_block.strip()
            if not block:
                continue
            head = block.split("\n")[0]
            m = re.match(r"\[(sc_[0-9a-f]+)", head)
            if m:
                scene_id = m.group(1)
            quotes = [q.strip() for q in re.findall(r"“([^”]{2,200})”", block)]
            if quotes:
                # mock 故意把所有台词都说成目标人物的——
                # 「张冠李戴」那一关正是要把它剔掉。
                for quote in quotes:
                    events.append(
                        {
                            "scene_id": scene_id,
                            "actor": name,
                            "kind": "dialogue",
                            "summary": f"{name}说了一句话。",
                            "quote": quote,
                            "target": "",
                            "outcome": "",
                            "time_marker": "",
                        }
                    )
            # 叙述句 → 行为 / 推理 / 决定事件（按关键词粗分）
            body = block.split("\n", 1)[1] if "\n" in block else block
            # 先把引号里的内容抠掉——否则「“你怎么能这样做？”老王怒气冲冲地说」
            # 会被从句号处截成「“你怎么能这样做」这种碎片。
            body = re.sub(r"“[^”]*”", "", body)
            for sentence in re.split(r"[。！？\n]", body):
                sentence = sentence.strip()
                if len(sentence) < 4:
                    continue
                if any(q in sentence for q in quotes):
                    continue
                kind = "action"
                if any(k in sentence for k in ("认为", "觉得", "以为", "明白", "猜", "怀疑")):
                    kind = "inference"
                elif any(k in sentence for k in ("决定", "拒绝", "同意", "答应", "提出")):
                    kind = "decision"
                events.append(
                    {
                        "scene_id": scene_id,
                        "actor": name,
                        "kind": kind,
                        "summary": f"{name}做了一件事。",
                        "quote": sentence,
                        "target": "",
                        "outcome": "",
                        "time_marker": "",
                    }
                )
        return json.dumps({"events": events}, ensure_ascii=False)

    def _profile(self, payload: str) -> str:
        """深度扫描 · 阶段④.5 总纲：mock 版按维度结论生成总纲 + 主线。

        必须产出**因果链**（含连接词），否则兜底逻辑会判定不合格。
        """
        name = self._extract(payload, "【目标人物】")
        if not name:
            m = re.search(r"【目标人物】\s*\n\s*(\S+)", payload)
            name = m.group(1) if m else ""
        name = name.split("\n")[0].strip() if name else "人物"

        # 从维度结论里抓标题，用来填主线的 dimensions。
        dims: list[str] = []
        current = ""
        for line in payload.split("\n"):
            m = re.match(r"【(.+?)】", line.strip())
            if m:
                current = m.group(1)
                continue
            if line.strip()[:2].isdigit() or re.match(r"^\d+\.", line.strip()):
                if current and current not in dims:
                    dims.append(current)

        overview = (
            f"{name}是一个把查清事实看得比讨人喜欢更重的人。"
            f"他习惯先把已知的东西一件件摆开，逐条排除做不到的解释，"
            f"再把剩下的可能按可信度排开。"
            f"他不愿意在证据不够的时候给出一个让人满意的答案，"
            f"这让他在旁人急着下结论时反而最接近真相，"
            f"也显得固执、扫兴、不近人情。"
        )
        chains = [
            ("只认事实，不认印象",
             "他要求判断落在可核对的证据上 → 所以宁可停在还没有确凿证据这一步"
             "也不肯跳 → 这让他在别人急着下结论时反而最接近真相"),
            ("不受人情左右",
             "面对示好与利诱他先退一步 → 所以他宁可直接回绝也不肯权衡接受"
             " → 这让他显得不近人情"),
            ("沉默地搜集",
             "他不露声色地研究每个人 → 所以先看透再决定怎么应对"
             " → 这让他在开口前就已经掌握了大半"),
        ]
        lines = []
        # 从【关键事件清单】里取逐字引文——
        # mock 也要能验证「引文回填」这条链路（模型编的引文要被丢掉）。
        quotes = re.findall(r"引文：“([^”]{4,200})”", payload)
        for i, (title, chain) in enumerate(chains):
            # 一条主线要**同时落在多个维度上**——
            # 只挂一个维度会被当成「某条维度结论的复述」丢掉。
            src: list[str] = []
            if dims:
                src = [dims[i % len(dims)]]
                if len(dims) > 1:
                    src.append(dims[(i + 1) % len(dims)])
            picked: list[str] = []
            if quotes:
                # 每条主线挂一条**真实出现**的引文
                picked = [quotes[i % len(quotes)]]
            lines.append(
                {
                    "title": title,
                    "chain": chain,
                    "dimensions": src,
                    "quotes": picked,
                }
            )
        return json.dumps(
            {"overview": overview, "throughlines": lines}, ensure_ascii=False
        )

    def _scan_digest(self, payload: str) -> str:
        """深度扫描 · 阶段③.5章级摘要：mock 版逐字回引原文。

        quote 必须逐字出现在这一章的原文里，否则会被校验丢掉。
        """
        m = re.search(r"【这一章的原文】\n(.+?)\n\n【", payload, re.S)
        chapter_text = m.group(1) if m else ""
        quotes = re.findall(r"“([^”]{4,60})”", chapter_text)[:2]
        dialogue = [{"quote": q, "gist": "mock 台词作用"} for q in quotes]

        actions: list[str] = []
        for line in chapter_text.split("\n"):
            line = line.strip()
            if line and not line.startswith("第") and len(actions) < 3:
                actions.append(line[:24])
        story_src = chapter_text.replace("\n", "").strip()
        return json.dumps(
            {
                "story": f"这一章：{story_src[:60]}",
                "dialogue": dialogue,
                "actions": actions,
                "outcome": "局面发生变化。",
            },
            ensure_ascii=False,
        )

    def _chapter_profile(self, payload: str) -> str:
        """章节优先链路 · 章级档案：mock 版。

        逐字引文必须真的出现在这一章的原文里，否则会被校验丢掉。

        **标题按章换同义说法**——真实模型逐章独立措辞，
        同一习惯在两章里几乎不会字面相同。
        Mock 若每章给同一标题，就测不出「标题漂移 → 复现统计失效」
        这条真实链路（全本实测踩过：零个标题组复现 ≥2 章）。
        """
        m = re.search(r"【本章原文】\n(.+?)\n\n【", payload, re.S)
        chapter_text = m.group(1) if m else ""
        quotes = re.findall(r"“([^”]{4,60})”", chapter_text)[:3]
        dialogue_quote = quotes[0] if quotes else ""
        m_no = re.search(r"第\s*(\d+)\s*章", payload)
        chapter_no = int(m_no.group(1)) if m_no else 1
        m_name = re.search(r"「(.+?)」在第", payload)
        self_name = m_name.group(1) if m_name else ""

        def _vary(variants: list[str]) -> str:
            """第 N 章拿第 N 个说法（模长度）——同义但字面不同。"""
            return variants[(chapter_no - 1) % len(variants)]

        def _items(titles: list[str]) -> list[dict[str, str]]:
            return [
                {"title": t, "detail": f"{t}的说明", "quote": dialogue_quote}
                for t in titles
            ]

        return json.dumps(
            {
                "story_line": f"这一章：{chapter_text.replace(chr(10), '')[:80]}",
                "turning_point": "局面发生了变化。",
                "traits": _items(
                    [_vary(["冷静克制", "沉着冷静", "处变不惊"])]
                ),
                "speech_habits": _items(
                    [
                        _vary(["连环短问推进", "连续的短促提问", "短句连问"]),
                        _vary(["敬称开场", "以敬称开头", "开口先敬称"]),
                    ]
                ),
                "thinking_patterns": _items(
                    [_vary(["先钉死事实再谈推论", "先核实事实再推理", "事实先行再推论"])]
                ),
                "behavior_habits": _items(
                    [_vary(["先看现场再问话", "现场优先再问人", "先勘查后询问"])]
                ),
                "values": _items([_vary(["证据先于结论", "证据优先于结论"])]),
                "worldview": _items(["表象之下必有真相"]),
                "life_philosophy": _items(["一步一步来"]),
                "strengths": _items(
                    [_vary(["观察入微", "洞察敏锐", "善于观察"])]
                ),
                "weaknesses": _items(
                    [_vary(["对非理性缺乏耐心", "不耐烦迷信说法", "厌恶非理性"])]
                ),
                "relations": self._mock_relations(
                    chapter_text, self_name, chapter_no
                ),
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _mock_relations(
        chapter_text: str, self_name: str, chapter_no: int
    ) -> list[dict[str, str]]:
        """Mock 版关系观察（含非主人公之间的人物关系）。

        两端都必须是**本章原文里真的出现过的称呼**——
        否则会被校验丢掉，测不出链路。
        """
        names = _mock_person_names(chapter_text)
        if self_name:
            names = [
                n for n in names
                if n not in self_name and self_name not in n
            ]
        if not names:
            return []

        pairs: list[tuple[str, str]] = []
        if self_name:
            for target in names[:2]:
                pairs.append((self_name, target))
        if len(names) >= 2:
            pairs.append((names[0], names[1]))
        if not pairs:
            return []

        stage = (chapter_no - 1) % 3
        kinds = (
            ("formed", "first_meeting", "初次相见", "positive"),
            ("strengthened", "favor", "共同经历后更加信任", "positive"),
            ("strained", "conflict", "因做法分歧起了争执", "negative"),
        )
        change_kind, basis, summary, polarity = kinds[stage]

        out: list[dict[str, str]] = []
        for source, target in pairs:
            quote = ""
            for sentence in re.split(r"(?<=[。！？])", chapter_text):
                text = sentence.strip()
                if len(text) >= 4 and (target in text or source in text):
                    quote = text
                    break
            out.append(
                {
                    "source": source,
                    "target": target,
                    "relation_type": "friend",
                    "label": "熟人",
                    "change_kind": change_kind,
                    "basis": basis,
                    "polarity": polarity,
                    "summary": summary,
                    "quote": quote,
                }
            )
        return out

    #: 同义词表：_title_groups 据此归并（键 = 习惯，值 = 各章的变体说法）。
    _SYNONYM_SETS: list[list[str]] = [
        ["冷静克制", "沉着冷静", "处变不惊"],
        ["连环短问推进", "连续的短促提问", "短句连问"],
        ["敬称开场", "以敬称开头", "开口先敬称"],
        ["先钉死事实再谈推论", "先核实事实再推理", "事实先行再推论"],
        ["先看现场再问话", "现场优先再问人", "先勘查后询问"],
        ["证据先于结论", "证据优先于结论"],
        ["观察入微", "洞察敏锐", "善于观察"],
        ["对非理性缺乏耐心", "不耐烦迷信说法", "厌恶非理性"],
    ]

    def _quote_backfill(self, payload: str) -> str:
        """引文补抄：mock 版。

        从【本章原文】里摘一句**逐字**的句子当引文——
        保证能过逐字校验（模拟「模型挑对了贴切引文」）。
        """
        m = re.search(r"【本章原文】\n(.+?)\n\n【", payload, re.S)
        chapter_text = m.group(1) if m else ""
        # 找一句含人物名/代词的完整句子；找不到就退回任意 ≥4 字句
        sentence = ""
        for s in re.split(r"(?<=[。！？])", chapter_text):
            s = s.strip()
            if len(s) >= 4 and ("波洛" in s or "他" in s):
                sentence = s
                break
        if not sentence:
            for s in re.split(r"(?<=[。！？])", chapter_text):
                if len(s.strip()) >= 4:
                    sentence = s.strip()
                    break

        titles = re.findall(r"^-\s*\w+｜(.+)$", payload, re.M)
        items = [{"title": t.strip(), "quote": sentence} for t in titles if t.strip()]
        return json.dumps({"items": items}, ensure_ascii=False)

    def _title_groups(self, payload: str) -> str:
        """标题归并（Stage ③.5）：mock 版。

        从提示词里抽出编号标题清单，按同义词表归组。
        这模拟的是「模型认出同义」——真实模型靠语义，mock 靠词表。
        """
        titles = re.findall(r"^\s*\d+\.\s*(.+)$", payload, re.M)
        titles = [t.strip() for t in titles if t.strip()]
        groups: list[dict[str, list[str]]] = []
        for syn_set in self._SYNONYM_SETS:
            members = [t for t in titles if t in syn_set]
            if len(members) >= 2:
                groups.append({"canonical": members[0], "members": members})
        return json.dumps({"groups": groups}, ensure_ascii=False)

    def _scan_induce(self, payload: str) -> str:
        """深度扫描 · 阶段④归纳：mock 版按事件清单生成条目。

        support 必须引用真实存在的事件编号——
        否则反向验证会把它当幻觉丢弃。
        """
        name = self._extract(payload, "【目标人物】")
        if not name:
            m = re.search(r"【目标人物】\s*\n\s*(\S+)", payload)
            name = m.group(1) if m else ""
        name = name.split("\n")[0].strip() if name else "人物"

        events: list[str] = []
        kinds: list[str] = []
        chapters: list[str] = []
        in_events = False
        for line in payload.split("\n"):
            if line.startswith("【事件清单】") or line.startswith("【支撑事件清单】"):
                in_events = True
                continue
            if in_events and line.startswith("【输出】"):
                break
            if in_events:
                m = re.match(r"\[E(\d+)\]", line.strip())
                if m:
                    events.append(m.group(1))
                    kinds.append(line.strip())
                    chapters.append(line.strip())
        if not events:
            return json.dumps({"items": [], "phases": [], "cases": []}, ensure_ascii=False)

        # support 要**跨场景**——性格维度的门槛是「至少两个不同场景」。
        # mock 如果只引前几条（都在第一个场景），会被当成单次表现丢弃。
        picked: list[int] = []
        seen_chapter: set[str] = set()
        for idx, line in enumerate(kinds):
            m = re.search(r"第(\d+)章", line)
            chapter = m.group(1) if m else line
            if chapter not in seen_chapter:
                seen_chapter.add(chapter)
                picked.append(int(events[idx]))
            if len(picked) >= 3:
                break
        # 不够 3 条就补齐——表达习惯的门槛是 3 条。
        for idx in range(len(events)):
            if len(picked) >= 3:
                break
            if int(events[idx]) not in picked:
                picked.append(int(events[idx]))
        if not picked:
            picked = [int(events[0])]
        support = picked
        quote = ""
        m = re.search(r"引文：“([^”]+)”", payload)
        if m:
            quote = m.group(1)

        return json.dumps(
            {
                "items": [
                    {
                        "title": f"{name}的行事风格",
                        "detail": f"由 {len(support)} 处事件归纳得出。",
                        "support": support,
                        "quote": quote,
                    }
                ],
                "phases": [
                    {
                        "title": "第一阶段",
                        "span": "第 1~2 章",
                        "summary": f"{name}在早期章节的行动。",
                        "events": support,
                        "outcome": "推动局面。",
                    }
                ],
                "cases": [
                    {
                        "title": f"{name}处理过的一件事",
                        "origin": "问题出现",
                        "handling": f"{name}介入处理",
                        "result": "问题解决",
                        "lesson": "积累了判断经验",
                        "support": support[:1],
                    }
                ],
            },
            ensure_ascii=False,
        )

    def _merge_card(self, payload: str) -> str:
        """人物卡合并：mock 版把「现有内容」和「新抽取到的」并在一起。

        规则很简单——现有条目全部保留，新抽取的条目追加到后面，
        这样测试能验证「前后对比」里确实多出了东西。
        """
        sections = _split_merge_sections(payload)
        out: dict[str, Any] = {}
        for dim, key in (
            ("trait", "traits"),
            ("thinking_habit", "thinking_habits"),
            ("speech_habit", "expression_habits"),
            ("experience", "timeline"),
            ("case", "known_cases"),
            ("behavior_habit", "behavior_habits"),
            ("relation", "relations"),
        ):
            existing = _section_items(sections.get(dim, ""), "现有内容：")
            pending = _section_items(sections.get(dim, ""), "新抽取到的：")
            merged = existing + [i for i in pending if i not in existing]
            out[key] = [
                {"name": _entry_name(i), "detail": _entry_detail(i)}
                for i in merged
            ]
        # 纯字符串列表（口头禅）
        existing = _section_items(sections.get("catchphrase", ""), "现有内容：")
        pending = _section_items(sections.get("catchphrase", ""), "新抽取到的：")
        merged_plain = existing + [i for i in pending if i not in existing]
        out["catchphrases"] = merged_plain
        # 长处 / 短处：卡片上就是一串简短条目，合并=现有 + 新抽取（去重）
        for dim, key in (
            ("strength", "strengths"),
            ("weakness", "weaknesses"),
        ):
            existing = _section_items(sections.get(dim, ""), "现有内容：")
            pending = _section_items(sections.get(dim, ""), "新抽取到的：")
            out[key] = existing + [i for i in pending if i not in existing]
        # 称呼方式：对象 → 称呼
        existing = _section_items(sections.get("address_habit", ""), "现有内容：")
        pending = _section_items(sections.get("address_habit", ""), "新抽取到的：")
        out["address_habits"] = _parse_address_habits(existing + pending)
        # 文本类维度：现有 + 新抽取，拼接
        for dim, key in (
            ("trait_summary", "trait_summary"),
            ("reasoning_style", "reasoning_style"),
            ("sentence_style", "sentence_style"),
            ("vocabulary", "vocabulary"),
            ("tone", "tone"),
            ("worldview", "worldview"),
            ("values", "values"),
            ("life_philosophy", "life_philosophy"),
        ):
            existing = _section_items(sections.get(dim, ""), "现有内容：")
            pending = _section_items(sections.get(dim, ""), "新抽取到的：")
            parts = existing + [i for i in pending if i not in existing]
            out[key] = _join_texts(_strip_label(p) for p in parts)
        # 人物总纲：现有 + 新抽取拼成一段（mock 不去重）
        existing = _section_items(sections.get("profile_overview", ""), "现有内容：")
        pending = _section_items(sections.get("profile_overview", ""), "新抽取到的：")
        parts = existing + [i for i in pending if i not in existing]
        out["overview"] = _join_texts(_strip_label(p) for p in parts)
        # 行事主线：条目合并
        existing = _section_items(
            sections.get("profile_throughline", ""), "现有内容："
        )
        pending = _section_items(
            sections.get("profile_throughline", ""), "新抽取到的："
        )
        merged = existing + [i for i in pending if i not in existing]
        out["throughlines"] = [
            {"name": _entry_name(i), "detail": _entry_detail(i)} for i in merged
        ]
        return json.dumps(out, ensure_ascii=False)

    def _synthesize_card(self, payload: str) -> str:
        """人物卡归纳：在合并结果上再总结一遍。

        mock 不做真正的模型级改写，但要复现两条关键行为：
        1. 去掉提示里「原有 / 本次并入」的来源标记；
        2. 去掉「（复现于 N 章）」这类统计标注——它们不该出现在人物卡上。
        """
        clean_payload = payload.replace("[原有] ", "").replace("[本次并入] ", "")
        data = json.loads(self._merge_card(clean_payload))
        recurrence = re.compile(r"（复现于[^）]*章）")

        def clean(value: str) -> str:
            return recurrence.sub("", str(value or "")).strip()

        for key in (
            "traits", "thinking_habits", "expression_habits",
            "timeline", "known_cases", "throughlines", "relations",
            "behavior_habits",
        ):
            for item in data.get(key) or []:
                if isinstance(item, dict):
                    item["name"] = clean(item.get("name", ""))
                    item["detail"] = clean(item.get("detail", ""))
        data["catchphrases"] = [clean(x) for x in (data.get("catchphrases") or [])]
        for key in ("strengths", "weaknesses"):
            data[key] = [clean(x) for x in (data.get(key) or [])]
        data["address_habits"] = {
            clean(k): clean(v)
            for k, v in (data.get("address_habits") or {}).items()
        }
        for key in (
            "trait_summary", "reasoning_style", "sentence_style",
            "vocabulary", "tone", "worldview", "values",
            "life_philosophy", "overview",
        ):
            data[key] = clean(data.get(key, ""))
        return json.dumps(data, ensure_ascii=False)

    def _character_card(self, payload: str) -> str:
        name = self._extract(payload, "meta.name = '")
        name = name.split("'")[0] if "'" in name else "人物"
        return json.dumps(
            {
                "meta": {
                    "character_id": f"mock_{_stable_int(payload, 9999)}",
                    "name": name,
                    "aliases": [],
                    "source_works": [],
                    "snapshot": "canon",
                    "version": "1.0",
                    "distilled_by": "model",
                    "license_note": None,
                },
                "core_traits": {
                    "summary": "冷静、观察敏锐、坚持己见。",
                    "traits": [
                        {
                            "name": "观察入微",
                            "intensity": 0.8,
                            "evidence": [
                                {"quote": "他注意到常人忽略的细节", "source": "原文片段 · §1", "signal": "narrator", "strength": "canon"}
                            ],
                            "note": None,
                        }
                    ],
                    "contradictions": [],
                },
                "intellect": {
                    "reasoning_style": "先观察后假设，逐一排除不可能。",
                    "cognitive_strengths": ["观察", "逻辑推演"],
                    "cognitive_biases": ["对无聊缺乏耐心"],
                    "intelligence_level": "高",
                },
                "knowledge": {
                    "domains": [
                        {"name": "刑侦", "depth": "expert", "evidence": []}
                    ],
                    "notable_ignorance": ["现代科技"],
                },
                "experience": {"timeline": [], "skills_and_habits": [], "known_cases": []},
                "worldview": {
                    "worldview": "世事皆有因果。",
                    "values": "真相高于一切。",
                    "life_philosophy": "求知即是意义。",
                    "moral_boundaries": ["不伤害无辜"],
                },
                "expression_style": {
                    "tone": "冷静而自信",
                    "sentence_style": "简洁、以断言为主",
                    "catchphrases": ["显而易见"],
                    "vocabulary": "精准",
                    "taboo_topics": [],
                    "address_habits": {},
                },
                "behavior_style": {
                    "micro_actions": ["指尖相抵"],
                    "decision_pattern": "先收集证据再下判断",
                    "social_pattern": "礼貌但疏离",
                    "under_stress": "更专注",
                },
                "relationships": [],
                "motivations": ["破解谜题"],
                "speech_examples": [],
                "hard_constraints": ["不提及现代科技"],
            },
            ensure_ascii=False,
        )

    @staticmethod
    def _extract(text: str, marker: str) -> str:
        idx = text.find(marker)
        if idx == -1:
            return ""
        return text[idx + len(marker) :].split("\n")[0].strip()

    @staticmethod
    def _extract_between(text: str, start: str, end: str) -> str:
        i = text.find(start)
        if i == -1:
            return ""
        j = text.find(end, i)
        if j == -1:
            return ""
        return text[i + len(start) : j].strip()


def mock_category_label(category: str) -> str:
    return {
        "trait": "性格特征",
        "case": "典型案例",
        "knowledge": "知识领域",
        "experience": "人生经验",
        "speech_habit": "表达习惯",
        "thinking_habit": "思考习惯",
        "story_synopsis": "故事梗概",
        "values": "价值观",
        "worldview": "世界观",
        "life_philosophy": "人生观",
    }.get(category, "特征")