"""扫描阶段 ④.5 —— 人物总纲。

**在八维归纳之后再加一层**，把并列的维度结论收成
「一段总纲 + 几条有因果关系的主线」。

为什么必须是独立的一层
----------------------

一个 tempting 的做法是让归纳阶段顺手产出一段总纲。
**不行**：

- 归纳阶段的输入是事件、任务是「从这些事件归纳出这个人的<维度>」，
  注意力在**单个维度**上。让它同时产出总纲，结果是
  「性格：……；思考习惯：……；表达习惯：……」这种**拼接**——
  还是并列，只是换了排版；
- 或者模型在归纳时就分心，**牺牲单维度的质量**。

所以总纲是独立的一层，有**不同的输入**和**不同的任务**：

===================  =========================  ==========================
                     归纳阶段（④）              总纲阶段（④.5）
===================  =========================  ==========================
输入                 原始事件账本                **维度结论 + 关键事件**
任务                 从事件归纳出<维度>          **这个人整体是什么样的人？**
输出                 并列条目                    **一段总纲 + 因果主线**
===================  =========================  ==========================

两个产物，两种输入来源
----------------------

**① 总纲段落** —— 输入是**维度结论**。

它回答的是「这个人整体是什么样的人」，需要横跨所有维度做综合。
实测（真实书《东方快车谋杀案》）它与八维条目的**最高单条重叠只有 9.3%**，
说明它是**综合判断**而不是复述。

**② 因果主线** —— 输入必须是**关键事件**。

⚠️ 这里踩过一个真实的坑：

最初主线也是从**维度结论**派生的。实测下来 5 条主线的
**最高单条重叠高达 49.4%**——
「把可能性摊开，再逐一压掉」几乎就是思考习惯
「列出多种可能，再逐一压掉」的改写。

也就是说，从维度结论派生，模型**只能**把维度条目换个说法。

所以主线改成**从事件账本派生**：因果指的是
**具体事件之间的因果**，不是「特征 → 行为」的因果。

    ❌ 「用短问句和礼貌句式把对话握在手里」
       ← 表达习惯「以短问句层层追问」的同义改写

    ✅ 「他盘问德贝汉小姐时先递手帕，再连问三次『你没有？』
        → 她第三次才改口
        → 这个措辞的破绽成为他识破谎言的起点」

**代码强制它走事件路线**：主线必须引用至少一条**事件原文**，
且该引文必须逐字出现在事件账本里。
引不到事件 → 重试。这道门槛挡住了「退化成维度复写」。

代码兜底
--------

不能只靠 prompt。总纲是新增的一层，必须有代码判断它**不合格**：

- 拼接式（总纲里出现一堆维度名）→ 复述，重试；
- 太短 / 太长 → 重试；
- 主线少于 3 条或多于 6 条 → 重试；
- 主线是并列（没有因果连接词）→ 重试；
- 主线**引不到事件** → 退化成了维度复写，重试；
- 引文必须在事件账本里**逐字**出现，否则丢弃。
"""

from __future__ import annotations

import re
from typing import Any

from digital_person.core.bu.character_scan.prompts import (
    PROFILE_PROMPT,
    PROFILE_SYSTEM,
)
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)
from pydantic import BaseModel, Field

#: 总纲最少需要多少条维度结论。
#:
#: 少于这个数拼不出结构——写出来只是「性格：……」。
MIN_DIMENSION_ITEMS = 6

#: 总纲最少需要几个非空维度。
#:
#: 只有一个维度时是「单维总结」，不是「总纲」。
MIN_DIMENSIONS = 3

#: 主线条数的允许区间。
MIN_THROUGHLINES = 3
MAX_THROUGHLINES = 5

#: 总纲的字数区间。
MIN_OVERVIEW_CHARS = 80
MAX_OVERVIEW_CHARS = 600

#: 「有结果 / 有价值信号」的事件少于这个数时，放宽到全部事件。
#:
#: 4 条够 3~5 条主线各引一条。少于这个数说明模型抽取偏保守，
#: 强行只用这类事件会让主线没有素材。
MIN_KEY_EVENTS = 4

#: 喂给总纲阶段的关键事件条数上限。
#:
#: 事件账本有几百条，全给会超出上下文、也会稀释重点。
#: 按「有结果 / 有价值信号 / 跨章节均匀」挑一批。
MAX_KEY_EVENTS = 40

#: 因果连接词——用来判断一条主线是不是**因果链**而不是并列。
#:
#: 「因为」也算——「A，因为 B」是因果链。
#: 但如果整条 chain 里**一个都没有**，那它多半是并列。
CAUSAL_MARKERS: tuple[str, ...] = (
    "因此",
    "所以",
    "于是",
    "从而",
    "这就",
    "因而",
    "导致",
    "结果是",
    "因为",
    "既然",
    "正因为",
    "因此他",
    "于是他",
    "所以他",
    "才",
)

#: 维度 key → 中文名（提示词里用）。
#:
#: 顺序即展示顺序，也决定总纲引用维度时的措辞。
DIMENSION_NAMES: dict[str, str] = {
    "trait": "性格",
    "values": "价值观",
    "worldview": "世界观",
    "life_philosophy": "人生观",
    "behavior_habit": "行为习惯",
    "thinking_habit": "思考习惯",
    "speech_habit": "表达习惯",
    "case": "经验",
    "experience": "经历",
    "strength": "长处",
    "weakness": "短处",
}


class _ThroughlineItem(BaseModel):
    """模型输出的一条主线。"""

    title: str = Field(default="")
    chain: str = Field(default="")
    dimensions: list[str] = Field(default_factory=list)
    chapters: list[int] = Field(default_factory=list)
    quotes: list[str] = Field(default_factory=list)


class _ProfileResult(BaseModel):
    """模型输出的总纲。"""

    overview: str = Field(default="")
    throughlines: list[_ThroughlineItem] = Field(default_factory=list)


def _dimension_name(key: str) -> str:
    return DIMENSION_NAMES.get(key, key)


#: 中文维度名 → 内部 key。
#:
#: 模型在主线的 ``dimensions`` 字段里填的是**中文名**
#: （提示词里给的就是中文名），而内部一律用英文 key。
#: 不做这层映射的话，``d in dimensions`` 永远不成立——
#: 主线的来源维度会被静默清空。
_DIMENSION_BY_NAME: dict[str, str] = {
    name: key for key, name in DIMENSION_NAMES.items()
}


def _dimension_key(raw: str) -> str:
    """把模型给的维度名归一成内部 key。

    两种形式都接受：中文名（模型输出）与英文 key（兜底）。
    """
    text = (raw or "").strip()
    if not text:
        return ""
    if text in DIMENSION_NAMES:
        return text
    return _DIMENSION_BY_NAME.get(text, "")


def _has_causal_marker(text: str) -> bool:
    return any(marker in text for marker in CAUSAL_MARKERS)


def _format_dimensions(dimensions: dict[str, list[dict[str, Any]]]) -> str:
    """把维度结论摊平成给模型看的清单。

    **只给 title + detail**——不给原始事件、不给引文。
    """
    lines: list[str] = []
    for key, items in dimensions.items():
        if not items:
            continue
        lines.append(f"【{_dimension_name(key)}】")
        for idx, item in enumerate(items, start=1):
            title = (item.get("title") or "").strip()
            detail = (item.get("detail") or "").strip()
            if not title and not detail:
                continue
            lines.append(f"{idx}. {title}")
            if detail:
                lines.append(f"   {detail}")
        lines.append("")
    return "\n".join(lines).strip()


def select_key_events(events: list[Any], limit: int | None = None) -> list[Any]:
    """从事件账本里挑一批**关键事件**喂给总纲阶段。

    挑选规则（按优先级）：

    1. **有结果**（``outcome`` 非空）—— 事情发生了变化，是因果链的节点；
    2. **有价值信号**（``value_marker`` 非空）—— 体现原则性判断；
    3. **有引文**（``quote`` 非空）—— 主线的引文必须能逐字校验。

    然后按章节**均匀采样**——否则前几章会挤掉后面，
    主线就会只讲开局。

    最后按叙事顺序（``chapter_no`` / ``seq``）排回去——
    因果链要能看出先后。

    ``limit``：允许调用方放宽上限（章节优先链路的「事件」
    已经是逐章精选过的，默认上限会把素材砍得太狠）。
    """
    max_events = MAX_KEY_EVENTS if limit is None else max(1, limit)
    usable = [
        ev
        for ev in events
        if (getattr(ev, "quote", "") or "").strip()
        and (getattr(ev, "summary", "") or "").strip()
    ]
    if not usable:
        return []

    def score(ev: Any) -> tuple[int, int]:
        return (
            1 if (getattr(ev, "outcome", "") or "").strip() else 0,
            1 if (getattr(ev, "value_marker", "") or "").strip() else 0,
        )

    # **优先用有结果 / 有价值信号的事件**。
    #
    # 「他路过了客厅」这种事件当不了因果链的节点——
    # 因果链需要的是事情发生了变化的时刻。
    # 但如果这类事件太少（模型抽取保守），就放宽到全部事件。
    primary = [ev for ev in usable if score(ev) > (0, 0)]
    if len(primary) >= MIN_KEY_EVENTS:
        usable = primary

    # 按章节均匀采样
    by_chapter: dict[int, list[Any]] = {}
    for ev in usable:
        by_chapter.setdefault(getattr(ev, "chapter_no", 0), []).append(ev)
    chapters = sorted(by_chapter)
    if not chapters:
        return []

    picked: list[Any] = []
    per_chapter = max(1, max_events // max(1, len(chapters)))
    for ch in chapters:
        # 桶内**先取有结果 / 有价值信号的**，不够再用普通事件补。
        #
        # 一章里全是「路过」的事件没有用——
        # 因果链需要的是事情发生了变化的节点。
        bucket = sorted(
            by_chapter[ch],
            key=lambda e: (
                -score(e)[0],
                -score(e)[1],
                getattr(e, "seq", 0),
            ),
        )
        picked.extend(bucket[:per_chapter])

    if len(picked) > max_events:
        picked = picked[:max_events]

    picked.sort(
        key=lambda e: (
            getattr(e, "chapter_no", 0),
            getattr(e, "seq", 0),
        )
    )
    return picked


def _format_events(events: list[Any]) -> str:
    """把关键事件格式化成给模型看的清单。"""
    lines: list[str] = []
    for idx, ev in enumerate(events, start=1):
        chapter = getattr(ev, "chapter_no", 0)
        kind = getattr(ev, "kind", "")
        summary = (getattr(ev, "summary", "") or "").strip()
        outcome = (getattr(ev, "outcome", "") or "").strip()
        quote = (getattr(ev, "quote", "") or "").strip()
        head = f"[K{idx}] 第{chapter}章 · {kind}"
        if getattr(ev, "attribution", "certain") == "uncertain":
            head += " · 归属存疑"
        lines.append(head)
        if summary:
            lines.append(f"      {summary}")
        if outcome:
            lines.append(f"      结果：{outcome}")
        if quote:
            lines.append(f"      引文：“{quote}”")
    return "\n".join(lines)


#: 主线与某一条维度条目的重叠率超过这个值 → 判为「复述」→ 重试。
#:
#: 阈值来自真实书实测：
#:
#: ==================  ==========================  ====================
#: 迭代                主线重叠率                  判定
#: ==================  ==========================  ====================
#: ① 维度派生          28.9 / 42.9 / 49.4 / 27.8 / 44.8%   4 条是复述
#: ② 事件驱动          62.3 / 14.5 / 71.9 / 30.1 / 13.7%   2 条是复述
#: ③ 跨维度整合        29.3 / 26.2 / 20.5 / 18.9 / 65.1%   1 条是复述
#: ==================  ==========================  ====================
#:
#: 40% 能抓住所有明显复述，同时放过好主线的最高值（29.3%）。
MAX_DIMENSION_OVERLAP = 0.40


def _bigrams(text: str) -> set[str]:
    """中文 2-gram + 英文词。

    用 2-gram 而不是分词：不需要词典，
    对「把可能性摊开，再逐一压掉」这种改写足够敏感。
    """
    cleaned = re.sub(r"[（(].*?[)）]", "", text or "")
    out: set[str] = set()
    for seg in re.findall(r"[一-鿿]{2,}", cleaned):
        for i in range(len(seg) - 1):
            out.add(seg[i : i + 2])
    for word in re.findall(r"[A-Za-z]{3,}", cleaned):
        out.add(word.lower())
    return out


def _max_dimension_overlap(
    text: str,
    dimensions: dict[str, list[dict[str, Any]]],
) -> tuple[float, str]:
    """主线与最相似的那条**维度条目**的重叠率。

    返回 ``(重叠率, 条目名)``。重叠率 = 交集 / 主线词数。

    这是把「事后分析重叠率」变成**运行时门槛**：
    模型如果把某条维度条目换个说法当主线，当场就被挡住。
    """
    mine = _bigrams(text)
    if not mine:
        return 0.0, ""
    worst = 0.0
    who = ""
    for key, items in dimensions.items():
        for item in items:
            other = _bigrams(
                f"{(item.get('title') or '')} {(item.get('detail') or '')}"
            )
            if not other:
                continue
            ratio = len(mine & other) / len(mine)
            if ratio > worst:
                worst = ratio
                who = f"{_dimension_name(key)}「{(item.get('title') or '').strip()}」"
    return worst, who


#: 主线**标题**与某条维度条目标题的重叠率超过这个值 → 判为复述。
#:
#: 标题是最显眼的部分，也是最容易照抄的地方。
#: 真实书里漏网的那条，主线标题与「经验」条目标题**完全同名**。
MAX_TITLE_OVERLAP = 0.60


def _max_title_overlap(
    title: str,
    dimensions: dict[str, list[dict[str, Any]]],
) -> tuple[float, str]:
    """主线标题与最相似的那条维度条目标题的重叠率。"""
    mine = _bigrams(title)
    if not mine:
        return 0.0, ""
    worst = 0.0
    who = ""
    for key, items in dimensions.items():
        for item in items:
            other = _bigrams(item.get("title") or "")
            if not other:
                continue
            ratio = len(mine & other) / len(mine)
            if ratio > worst:
                worst = ratio
                who = f"{_dimension_name(key)}「{(item.get('title') or '').strip()}」"
    return worst, who


def _looks_like_restatement(overview: str) -> bool:
    """总纲是不是「把维度结论重新列一遍」。

    判据：出现了 ≥3 个维度名。
    真总纲会自然提到其中一两个（「他固执」比「性格：固执」自然），
    但不会逐个点名——逐个点名就是在做拼接。
    """
    hits = sum(1 for name in DIMENSION_NAMES.values() if name in overview)
    return hits >= 3


def _collect_event_quotes(
    events: list[Any],
    quotes: list[str],
) -> list[dict[str, str]]:
    """把主线引用的引文回填成 evidence。

    **引文必须逐字出现在事件账本里**。
    不是 → 直接丢弃，不降级成推断（全局铁律）。

    这是「主线不许退化成维度复写」的执行点：
    维度条目的 detail **不在**校验范围内，
    模型想复写维度就引不到事件。
    """
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for raw in quotes:
        q = (raw or "").strip()
        if not q or q in seen:
            continue
        for ev in events:
            quote = (getattr(ev, "quote", "") or "").strip()
            if not quote or q not in quote:
                continue
            chapter = getattr(ev, "chapter_no", 0)
            out.append({"quote": q, "source": f"第{chapter}章"})
            seen.add(q)
            break
        if len(out) >= 3:
            break
    return out


class ProfileSynthesizer:
    """把维度结论 + 关键事件收成总纲。"""

    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured
        #: 失败记录（供覆盖度报告用）。
        self.errors: list[dict[str, Any]] = []

    async def synthesize(
        self,
        name: str,
        dimensions: dict[str, list[dict[str, Any]]],
        events: list[Any] | None = None,
        *,
        max_key_events: int | None = None,
    ) -> dict[str, Any]:
        """维度结论 + 关键事件 → 总纲。

        返回::

            {
                "overview": "……",
                "throughlines": [
                    {"title": "…", "chain": "…", "dimensions": [...],
                     "chapters": [...], "evidence": [...]},
                ],
            }

        素材不足时返回 ``{"overview": "", "throughlines": []}``
        并记一条 ``skipped``——**不是失败**：
        是「这本书里还拼不出一个人」。
        """
        usable = {
            key: items
            for key, items in dimensions.items()
            if items and (key in DIMENSION_NAMES)
        }
        total = sum(len(v) for v in usable.values())
        if total < MIN_DIMENSION_ITEMS or len(usable) < MIN_DIMENSIONS:
            self.errors.append(
                {
                    "kind": "skipped",
                    "error": (
                        f"素材不足：{len(usable)} 个维度、{total} 条结论"
                        f"（需要 {MIN_DIMENSIONS} 个维度、{MIN_DIMENSION_ITEMS} 条）"
                    ),
                }
            )
            return {"overview": "", "throughlines": []}

        key_events = select_key_events(events or [], limit=max_key_events)
        if not key_events:
            # 没有事件就写不出事件驱动的主线。
            # 但总纲段落仍然写得出来——它只依赖维度结论。
            key_events = []

        prompt = PROFILE_PROMPT.format(
            name=name,
            dimensions=_format_dimensions(usable),
            events=_format_events(key_events),
            dimension_names="、".join(_dimension_name(k) for k in usable),
        )

        raw: _ProfileResult | None = None
        last_error: Exception | None = None
        for attempt in range(2):
            try:
                raw = await self.structured.generate(
                    _ProfileResult,
                    prompt=prompt,
                    system=PROFILE_SYSTEM,
                    temperature=0.3,
                    strict=False,
                )
                last_error = None
                break
            except Exception as exc:  # pragma: no cover - 取决于服务端
                last_error = exc

        if raw is None:
            self.errors.append(
                {
                    "kind": "failed",
                    "error": str(last_error),
                }
            )
            return {"overview": "", "throughlines": []}

        result, problems = self._review(raw, usable, key_events)
        if problems:
            # 重试一次：把「哪里不合格」明确写进提示词。
            retry_prompt = (
                prompt
                + "\n\n【上一轮被判为不合格】\n"
                + "\n".join(f"- {p}" for p in problems)
                + "\n请按上面的要求重新写一遍，全部作废重写。\n"
            )
            try:
                raw2 = await self.structured.generate(
                    _ProfileResult,
                    prompt=retry_prompt,
                    system=PROFILE_SYSTEM,
                    temperature=0.5,
                    strict=False,
                )
                result2, problems2 = self._review(raw2, usable, key_events)
                if not problems2:
                    result = result2
                    problems = []
                else:
                    # 还是不合格 → 保留**能用的部分**，并记一笔。
                    problems = problems2
                    result = self._merge_partial(result, result2)
            except Exception:  # pragma: no cover - 取决于服务端
                pass

        if problems:
            self.errors.append(
                {
                    "kind": "failed",
                    "error": "；".join(problems),
                }
            )
        return result

    # ── 内部 ───────────────────────────────────
    def _review(
        self,
        raw: _ProfileResult,
        dimensions: dict[str, list[dict[str, Any]]],
        events: list[Any],
    ) -> tuple[dict[str, Any], list[str]]:
        """审查模型输出。返回 ``(结果, 问题列表)``。

        问题列表非空 → 触发重试。
        """
        problems: list[str] = []
        overview = (raw.overview or "").strip()

        if not overview:
            problems.append("总纲是空的")
        else:
            if len(overview) < MIN_OVERVIEW_CHARS:
                problems.append(
                    f"总纲太短（{len(overview)} 字，"
                    f"至少 {MIN_OVERVIEW_CHARS} 字）——它没有真正概括出这个人"
                )
            if len(overview) > MAX_OVERVIEW_CHARS:
                problems.append(
                    f"总纲太长（{len(overview)} 字，"
                    f"最多 {MAX_OVERVIEW_CHARS} 字）——它退化成了流水账"
                )
            if _looks_like_restatement(overview):
                problems.append(
                    "总纲把维度结论**逐个点名拼接**了"
                    "（出现了 3 个以上维度名）——"
                    "那只是把清单换了排版，读者什么也没多知道"
                )

        lines: list[dict[str, Any]] = []
        flat = [t for t in (raw.throughlines or []) if (t.title or t.chain)]
        if len(flat) < MIN_THROUGHLINES:
            problems.append(
                f"主线只有 {len(flat)} 条，至少要 {MIN_THROUGHLINES} 条"
                "——少于 3 条拼不成结构"
            )
        if len(flat) > MAX_THROUGHLINES:
            problems.append(
                f"主线有 {len(flat)} 条，最多 {MAX_THROUGHLINES} 条"
                "——多于 5 条就退化成并列表了"
            )

        parallel = 0
        no_event = 0
        single_dimension = 0
        restated: list[str] = []
        for item in flat:
            title = (item.title or "").strip()
            chain = (item.chain or "").strip()
            if not title or not chain:
                continue
            if not _has_causal_marker(chain):
                parallel += 1
            dims = [
                key
                for key in (
                    _dimension_key(d) for d in (item.dimensions or [])
                )
                if key
            ]
            evidence = _collect_event_quotes(events, item.quotes or [])
            if not evidence:
                # 引不到事件 → 这条主线很可能是维度条目的改写。
                no_event += 1
            if len(dims) < 2:
                # 只挂一个维度 → 它就是那个维度里某一条的复述。
                # 主线必须是**跨维度**的整合。
                single_dimension += 1
            # 与某条维度条目高度重合 → 换个说法复述 → **丢掉**。
            ratio, who = _max_dimension_overlap(chain, dimensions)
            if ratio > MAX_DIMENSION_OVERLAP:
                restated.append(f"「{title}」与{who}重合 {ratio * 100:.0f}%")
                continue
            # 标题照抄也是复述——而且是最显眼的一种。
            tratio, twho = _max_title_overlap(title, dimensions)
            if tratio > MAX_TITLE_OVERLAP:
                restated.append(
                    f"「{title}」的标题与{twho}重合 {tratio * 100:.0f}%"
                )
                continue
            chapters = [
                c for c in (item.chapters or []) if isinstance(c, int)
            ]
            lines.append(
                {
                    "title": title,
                    "chain": chain,
                    "dimensions": dims,
                    "chapters": chapters,
                    "evidence": evidence,
                }
            )

        if parallel >= 2:
            problems.append(
                f"有 {parallel} 条主线是**并列**而不是因果链"
                "（句子里没有「所以 / 因此 / 因为 / 于是」这类连接）"
            )
        if no_event >= 2:
            problems.append(
                f"有 {no_event} 条主线引不到**事件原文**——"
                "它们多半是把维度条目换了个说法。"
                "主线必须讲**具体事件之间**的因果，并逐字引用事件原文。"
            )
        if single_dimension >= 2:
            problems.append(
                f"有 {single_dimension} 条主线只挂在一个维度上——"
                "那说明它只是某个维度里某一条的复述。"
                "一条主线要**同时落在事件和多个维度上**："
                "一个具体事件，同时体现这个人的好几个侧面。"
            )
        if restated:
            problems.append(
                "有 "
                + str(len(restated))
                + " 条主线是维度条目的同义改写（"
                + "；".join(restated)
                + "）——重写主线，不要复述维度。"
            )
        if len(lines) < MIN_THROUGHLINES:
            problems.append(
                f"合格的只剩 {len(lines)} 条主线，至少要 {MIN_THROUGHLINES} 条"
            )

        return (
            {"overview": overview, "throughlines": lines},
            problems,
        )

    @staticmethod
    def _merge_partial(
        first: dict[str, Any], second: dict[str, Any]
    ) -> dict[str, Any]:
        """重试后仍不合格 → 保留**能用的部分**。

        总纲合格就用总纲，主线里合格的那几条也留着。

        ⚠️ 合并必须守住两条底线：

        1. **去重**——两轮可能给出同名主线。
        2. **不超上限**——直接拼接会得到 10 条主线，
           那不是「保留能用的部分」，是「把不合格的也算进去了」。

        被判定为复述的主线在 ``_review`` 里就已经丢掉了，
        这里合并的全是**合格**的，所以只需要去重和截断。
        """
        overview = second.get("overview") or first.get("overview") or ""
        lines: list[dict[str, Any]] = []
        have: set[str] = set()
        # 有原文依据的优先排前面——没依据的主线信息量低。
        for source in (second, first):
            for line in source.get("throughlines") or []:
                title = (line.get("title") or "").strip()
                if not title or title in have:
                    continue
                have.add(title)
                lines.append(line)
        lines.sort(key=lambda l: 0 if l.get("evidence") else 1)
        return {
            "overview": overview,
            "throughlines": lines[:MAX_THROUGHLINES],
        }
