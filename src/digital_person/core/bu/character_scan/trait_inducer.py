"""Stage ④ 归纳：事件账本 → 人物要素。

归纳这一步最容易产生幻觉——模型看着十几条事件，
很容易写出一句「他是一个谨慎而敏锐的侦探」这种漂亮但没依据的话。

所以这里的每个结论都必须**过反向验证**：

1. 模型必须给出 ``support``（支持它的事件编号）；
2. 编号必须指向该维度筛选后的事件子集里的**真实事件**；
3. 必须达到该维度的**复现门槛**：
   - 性格：≥2 个**不同场景**；
   - 表达习惯：≥3 条台词；
   - 思考习惯：≥2 条推理/决定事件；
4. 引文必须逐字出现在事件引文里。

不达标的**降级**为「单次表现」，进覆盖度报告的 ``weak_items``，
不进正式结论——这样用户能看见「模型想说什么、但证据不够」。
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from digital_person.contracts.scan import (
    SCAN_DIMENSION_LABELS,
    CharacterEvent,
)
from digital_person.core.bu.character_scan.prompts import (
    DIMENSION_RULES,
    INDUCE_PROMPT,
    INDUCE_SYSTEM,
    OUTPUT_SPECS,
)
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)

#: 六个维度 → 落库的 category。
#:
#: 与 `contracts/library.py` 的 `FACT_CATEGORIES` 对齐，
#: 这样扫描结果和另外两条通道的事实**同构**，
#: `build_card` 不用改就能把它们编译进人物卡。
DIMENSION_FACT_CATEGORY: dict[str, str] = {
    "trait": "trait",
    "speech_habit": "speech_habit",
    "thinking_habit": "thinking_habit",
    "experience": "experience",
    "case": "case",
    "values": "values",
    "worldview": "worldview",
    "life_philosophy": "life_philosophy",
}

#: 参与归纳的维度（三观是三个维度）。
INDUCTION_DIMENSIONS: tuple[str, ...] = (
    "trait",
    "speech_habit",
    "thinking_habit",
    "experience",
    "case",
    "values",
    "worldview",
    "life_philosophy",
)

#: 每个维度吃哪些事件类型。
DIMENSION_EVENT_KINDS: dict[str, tuple[str, ...]] = {
    "trait": ("action", "decision", "emotion", "belief"),
    "speech_habit": ("dialogue",),
    "thinking_habit": ("inference", "decision"),
    "experience": (
        "action",
        "dialogue",
        "decision",
        "inference",
        "emotion",
        "belief",
        "relation",
    ),
    "case": ("action", "decision", "inference"),
    "values": ("belief", "decision"),
    # 世界观看的是「他怎么理解世界」——推理与信念是主要来源。
    "worldview": ("belief", "inference", "decision"),
    # 人生观看的是「他怎么对待生活与自身」——决定与行动是主要来源。
    "life_philosophy": ("decision", "action", "belief"),
}

#: 三观三个维度**刻意用不同的取材侧重**。
#:
#: 之前三个维度吃的是同一批事件（belief + decision + action），
#: 于是它们必然产出高度重合的结论，只能靠事后去重收拾——
#: 而去重会随机地把某一维度清空（「世界观 0 条」）。
#:
#: 取材侧重不同，角度自然不同：
#:   价值观   ← 信念 + 决定（他信什么、他怎么取舍）
#:   世界观   ← 信念 + 推理（他怎么理解世界）
#:   人生观   ← 决定 + 行动（他怎么对待生活与自身）
#:
#: 这不是为了让三个维度「各写各的」，
#: 而是让每个维度都有**足够多且对口**的素材——
#: 素材对口了，模型才写得出来；写得出来，就不必事后去重。

#: 三观维度最多给模型多少条事件。
#:
#: 太少（实测只有 5 条）模型写不出东西；
#: 太多则提示词过长、一次调用吃太多 token。
MAX_PRINCIPLE_EVENTS = 24

#: 复现门槛：(不同场景数下限, 事件数下限)
DIMENSION_THRESHOLDS: dict[str, tuple[int, int]] = {
    "trait": (2, 2),
    "speech_habit": (0, 3),
    "thinking_habit": (0, 2),
    "experience": (0, 1),
    "case": (0, 1),
    "values": (0, 1),
    "worldview": (0, 1),
    "life_philosophy": (0, 1),
}

#: 事件里带这些标记的才允许进三观类维度。
_VALUE_KINDS = ("belief", "decision", "action")


class _TraitItem(BaseModel):
    """性格 / 表达习惯 / 思考习惯的归纳条目。"""

    title: str = Field(..., description="条目标题，如「观察入微」")
    detail: str = Field(default="", description="展开说明")
    support: list[int] = Field(default_factory=list, description="支持事件编号")
    quote: str = Field(default="", description="代表性引文（逐字）")


class _TraitItems(BaseModel):
    items: list[_TraitItem] = Field(default_factory=list)


class _PhaseItem(BaseModel):
    """经历的一个阶段。"""

    title: str = Field(default="", description="阶段名")
    span: str = Field(default="", description="章节范围，如「第 1~3 章」")
    summary: str = Field(default="", description="这个阶段发生了什么")
    events: list[int] = Field(default_factory=list, description="事件编号，按叙事顺序")
    outcome: str = Field(default="", description="这个阶段的结果/转折")


class _PhaseItems(BaseModel):
    phases: list[_PhaseItem] = Field(default_factory=list)


class _CaseItem(BaseModel):
    """经验的一个案例。"""

    title: str = Field(default="")
    origin: str = Field(default="", description="起因")
    handling: str = Field(default="", description="处置")
    result: str = Field(default="", description="结果")
    lesson: str = Field(default="", description="收获")
    support: list[int] = Field(default_factory=list)


class _CaseItems(BaseModel):
    cases: list[_CaseItem] = Field(default_factory=list)


class _PrincipleItem(BaseModel):
    """三观的一条原则。"""

    title: str = Field(default="")
    detail: str = Field(default="")
    quote: str = Field(default="", description="支撑这条原则的原话")
    support: list[int] = Field(default_factory=list)


class _PrincipleItems(BaseModel):
    items: list[_PrincipleItem] = Field(default_factory=list)


class _DedupeResult(BaseModel):
    """语义去重的结果。

    只让模型回答「哪些条目在讲同一件事」，
    **不**让它决定保留哪一条——那是规则的事。

    理由：模型选「更贴切的那条」时不稳定，
    实测把价值观的条目判给了人生观。
    而「保留哪个维度」有明确的优先级，
    交给代码更可靠。
    """

    groups: list[list[int]] = Field(
        default_factory=list,
        description=(
            "重复组。每组是讲同一件事的条目编号（1 起）；"
            "没有重复就返回空列表"
        ),
    )
    reason: str = Field(default="", description="整体判断说明")


def _model_for(dimension: str) -> type[BaseModel]:
    if dimension == "experience":
        return _PhaseItems
    if dimension == "case":
        return _CaseItems
    if dimension in ("values", "worldview", "life_philosophy"):
        return _PrincipleItems
    return _TraitItems


def _slice_storyline(storyline: str, start: int, end: int) -> str:
    """从整条故事线里切出「第 start ~ end 章」这一段。

    「经历」维度是分批归纳的（每 8 章一批）。
    整条故事线给进去，模型会忍不住把全书的阶段都写一遍；
    切成本批对应的章节，阶段才会落在这几章里。
    """
    if not storyline:
        return "（未生成章级摘要，只能依据下面的支持事件归纳）"
    blocks = [b for b in storyline.split("\n\n") if b.strip()]
    if not blocks:
        return storyline
    picked: list[str] = []
    for block in blocks:
        m = re.match(r"【第(\d+)", block)
        if not m:
            picked.append(block)
            continue
        no = int(m.group(1))
        if start <= no <= end:
            picked.append(block)
    return "\n\n".join(picked) or storyline


def _format_events(events: list[CharacterEvent]) -> str:
    """把事件清单格式化给模型看。

    编号从 1 开始，模型在 ``support`` 里回引这些编号。
    """
    lines: list[str] = []
    for idx, ev in enumerate(events, start=1):
        head = f"[E{idx}] 第{ev.chapter_no}章 · {ev.kind} · {ev.actor}"
        if ev.target:
            head += f" → {ev.target}"
        lines.append(head)
        if ev.summary:
            lines.append(f"      事件：{ev.summary}")
        if ev.quote:
            lines.append(f"      引文：“{ev.quote}”")
        if ev.outcome:
            lines.append(f"      结果：{ev.outcome}")
        if ev.value_marker:
            lines.append(f"      价值信号：{ev.value_marker}")
    return "\n".join(lines)


#: 「经历」维度的分块大小（多少个章节一批）。
#:
#: 一整本书的事件可能有几百条，一次全塞给模型既超上下文，
#: 也让模型在一个回答里编几十个阶段——质量会崩。
#: 按章节分块归纳、再合并，顺序才稳。
EXPERIENCE_CHUNK_CHAPTERS = 8


def _parse_index(raw: Any) -> int | None:
    """从模型给的 support 项里解析出事件编号。

    模型可能返回 ``3``、``"3"``、``"E3"``、``"#3"``——
    都要能认。认不出来的返回 None。
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return raw
    match = re.search(r"(\d+)", str(raw))
    return int(match.group(1)) if match else None


def _quote_in_events(quote: str, events: list[CharacterEvent]) -> bool:
    """引文是否逐字出现在某条事件的引文里。"""
    q = (quote or "").strip()
    if not q:
        return False
    for ev in events:
        if q and (q in ev.quote or ev.quote in q):
            return True
    return False


def _first_support_quote(
    idxs: list[int], events: list[CharacterEvent]
) -> str:
    """取第一条支撑事件的引文。

    「经历」和「经验」是阶段/案例级归纳，
    模型不给具体引文（它给的是一段概述）。
    但人工确认保存到人物卡时，**必须能看到原文依据**——
    否则用户只能盲信模型。

    所以这里拿第一条支撑事件的引文当依据。
    它必然逐字来自原文（事件已经过了逐字铁律）。
    """
    for i in idxs:
        if 1 <= i <= len(events):
            quote = (events[i - 1].quote or "").strip()
            if quote:
                return quote
    return ""


def _support_quotes(
    idxs: list[int], events: list[CharacterEvent], limit: int = 3
) -> list[str]:
    """取前 N 条支撑事件的引文（去重）。

    一条结论往往由好几处原文共同支撑。
    只给一条，用户就没法判断归纳对不对；
    给全部，条目会变得又长又乱——所以给 3 条。
    """
    out: list[str] = []
    for i in idxs:
        if 1 <= i <= len(events):
            quote = (events[i - 1].quote or "").strip()
            if quote and quote not in out:
                out.append(quote)
            if len(out) >= limit:
                break
    return out


def _support_evidence(
    idxs: list[int], events: list[CharacterEvent], limit: int = 3
) -> list[dict[str, str]]:
    """支撑证据：**引文 + 它在哪一章**。

    ⚠️ 之前这里只返回引文，章号是在写库时用
    ``item.get('chapter', '')`` 现拼的——
    但归纳结果里根本没有 ``chapter`` 字段，
    于是每条证据的来源都变成了光秃秃的「第章」。

    章号必须在**归纳的时候**就知道：支撑事件带着 chapter_no。
    """
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for i in idxs:
        if not (1 <= i <= len(events)):
            continue
        ev = events[i - 1]
        quote = (ev.quote or "").strip()
        if not quote or quote in seen:
            continue
        seen.add(quote)
        chapter = getattr(ev, "chapter_no", 0)
        out.append(
            {
                "quote": quote,
                "source": f"第{chapter}章" if chapter else "",
            }
        )
        if len(out) >= limit:
            break
    return out


def _same_conclusion(
    a: dict[str, Any], b: dict[str, Any], threshold: float = 0.62
) -> bool:
    """两条结论是不是实质上说的同一件事？

    判据两条：

    1. **文本高度相似**——标题 + 详情的字面重合度超阈值；
    2. **引文相同且文本也接近**——同一句原文支撑两条结论时，
       如果讲法也差不多，那就是重复。

    第 2 条为什么要加「文本也接近」的条件：
    **同一句原文可以支撑不同角度的结论**。
    实测遇到过——「一次只应该前进一步」这一句，
    从价值观看是「证据先行」，从人生观看是「人生要一步一步走」，
    两句话角度不同，都该保留。
    只看引文相同就判重，会把这种有价值的区分误杀。

    只用字面相似度也不够：中文里「坚持原则」和「坚守底线」字面差得远，
    意思却一样。所以两条判据是互补的，不是替代关系。
    """
    ta = f"{a.get('title', '')}{a.get('detail', '')}"
    tb = f"{b.get('title', '')}{b.get('detail', '')}"
    if not ta.strip() or not tb.strip():
        return False

    similarity = _char_similarity(ta, tb)
    if similarity >= threshold:
        return True

    qa = (a.get("quote") or "").strip()
    qb = (b.get("quote") or "").strip()
    if qa and qb and qa == qb and similarity >= 0.45:
        return True

    return False


def _char_similarity(a: str, b: str) -> float:
    """字面重合度（字符二元组 Dice 系数）。

    用二元组而不是单字：中文单字重合容易误判
    （「的」「是」「他」到处都有），二元组更能反映真实重复。
    """
    def bigrams(text: str) -> set[str]:
        text = "".join(ch for ch in text if not ch.isspace())
        if len(text) < 2:
            return {text} if text else set()
        return {text[i : i + 2] for i in range(len(text) - 1)}

    ga, gb = bigrams(a), bigrams(b)
    if not ga or not gb:
        return 0.0
    return 2 * len(ga & gb) / (len(ga) + len(gb))


#: 一条结论最多引用多少条事件。
#:
#: 不限的话，模型会把整个场景的 30~56 条事件全列进 support，
#: JSON 就会长得离谱——然后在服务端 max_tokens 处被**截断**，
#: 产出「收获：他学会盘问不是照本宣科，而」这种半句话。
#:
#: 引用太多事件本来也不对：一条结论应该由**几处**关键证据支撑，
#: 不是把现场所有东西都挂上去。
MAX_SUPPORT_PER_ITEM = 8

#: 详情文字的长度上限（字符）。
#:
#: 太长会拖垮人物卡的 prompt，也会撑爆前端卡片。
MAX_DETAIL_CHARS = 600


def _trim_incomplete_tail(text: str) -> str:
    """去掉末尾被截断的半句话。

    模型输出超过服务端 max_tokens 时，JSON 会被拦腰截断，
    宽松解析再把半句话填回来——用户看到的是
    「收获：他学会盘问不是照本宣科，而」这种断句。

    与其展示半句话，不如把它去掉：
    句子不完整用户一眼能看出来，缺一句话只当是简写。
    """
    body = (text or "").strip()
    if not body:
        return body
    if body[-1] in "。！？!?）)”" + "'" + "…":
        return body
    # 找最后一个完整句子的结尾
    cut = max(body.rfind("。"), body.rfind("！"), body.rfind("？"),
              body.rfind("."), body.rfind("!"), body.rfind("?"))
    if cut > 0:
        return body[: cut + 1].strip()
    # 一句完整句子都没有——那就退到最后一个逗号。
    # 逗号后面那一截一定是没写完的从句。
    comma = max(body.rfind("，"), body.rfind(","))
    if comma > 0:
        return body[:comma].rstrip("，, ") + "。"
    return body


def _limit_detail(text: str, limit: int = MAX_DETAIL_CHARS) -> str:
    """把过长的详情文字截到上限，并在末尾补上省略号。

    同时去掉被截断的半句话。
    """
    body = (text or "").strip()
    if len(body) <= limit:
        return body
    cut = body[:limit]
    # 别停在句子中间
    stop = max(cut.rfind("。"), cut.rfind("！"), cut.rfind("？"),
               cut.rfind("."), cut.rfind("!"), cut.rfind("?"))
    if stop > limit * 0.5:
        cut = cut[: stop + 1]
    return cut.rstrip("，、；：,;: ") + "……"


#: 判断一段归纳文字是不是「把事件描述拼起来了」的阈值。
#:
#: 归纳必须是**提升**，不能是复述。
#: 复述的特征：文字大段来自事件清单里「事件：」那一行。
_LISTING_OVERLAP_LIMIT = 0.25

#: 照抄了这么多条事件描述 → 一定是在罗列，不管占比多少。
_LISTING_HIT_LIMIT = 3


def _looks_like_listing(text: str, events: list[CharacterEvent]) -> bool:
    """这段归纳是不是只是把事件描述**拼**起来了？

    实测踩到过：prompt 里没禁止罗列时，模型会把 11 条事件的描述
    用「；」串成一段——看起来内容不少，但**没有归纳**，
    只是把清单换了个格式。用户看到的就是一堆流水账。

    怎么检测：
    事件清单里每条都带一句简短的 ``summary``（如「波洛看着炉火」）。
    归纳应该**转述**这些事件，不该**照抄**。
    所以：待检验文字里照抄的事件描述占比一高，就是复述而不是归纳。

    三条判据，命中任一即算罗列：
    - 照抄比例超阈值；
    - 照抄了三条以上不同的事件描述；
    - 清单式排版（一句里三个以上分号）。
    """
    body = (text or "").strip()
    if len(body) < 20:
        return False

    # ① 照抄事件描述的占比（重复出现要重复计数）
    copied = 0
    hits = 0
    for ev in events:
        summary = (ev.summary or "").strip()
        if len(summary) >= 5 and summary in body:
            hits += 1
            copied += len(summary) * body.count(summary)
    if copied and copied / len(body) > _LISTING_OVERLAP_LIMIT:
        return True
    if hits >= _LISTING_HIT_LIMIT:
        return True

    # ② 清单式排版：一句里三个以上分号
    if body.count("；") + body.count(";") >= 3:
        return True

    return False


class TraitInducer:
    """Stage ④ 主实现。"""

    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured
        #: 归纳阶段的失败记录（维度 → 错误）。
        #: 「这个维度产出 0 条」有两种完全不同的原因：
        #: 真的没有，和调用挂了。必须能分开。
        self.errors: list[dict[str, Any]] = []

    def select_events(
        self, dimension: str, events: list[CharacterEvent]
    ) -> list[CharacterEvent]:
        """按维度筛事件。

        三观类维度优先吃「带价值信号」的事件——
        没有信号的普通行为推不出人生观。
        但信号词只是启发式，不能当唯一入口：
        实在没有，就退回「信念类事件」，再退回「有代价的决定」。
        """
        kinds = DIMENSION_EVENT_KINDS.get(dimension, ())
        picked = [ev for ev in events if ev.kind in kinds]
        if dimension in ("values", "worldview", "life_philosophy"):
            # 三观的取材：**价值信号优先**，不够再逐级回退。
            #
            # 曾经试过「把三类事件合并起来给模型」——
            # 素材是多了（5 条变 18 条），但那 18 条里 15 条是噪音：
            # 模型看到一堆「这回可没闩上」这类断言，直接交白卷。
            #
            # 真正的解法不是灌更多，而是让 ``belief`` 只收原则性判断
            # （见 ``EVENT_PROMPT``），噪音从源头就没了。
            marked = [ev for ev in picked if ev.value_marker]
            if marked:
                return marked[:MAX_PRINCIPLE_EVENTS]
            # 没有信号就退回信念类（``belief`` 的判定已经收紧过，
            # 现在的 belief 确实是原则性判断，不是随口一句断言）。
            beliefs = [ev for ev in picked if ev.kind == "belief"]
            if beliefs:
                return beliefs[:MAX_PRINCIPLE_EVENTS]
            decisive = [ev for ev in picked if ev.outcome]
            if decisive:
                return decisive[:MAX_PRINCIPLE_EVENTS]
        return picked

    async def induce(
        self,
        name: str,
        events: list[CharacterEvent],
        storyline: str = "",
    ) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
        """归纳所有维度。

        ``storyline`` 是**按章拼接的故事线**（阶段 ③.5 的产物）。

        为什么归纳要看故事线，而不只看事件清单：

        - 事件是碎的，没有因果和顺序；
        - 故事线是「这一章他做了什么、局面怎么变」的叙事，
          结论才有可能长成「他先…所以…于是…」而不是「他又…又…」；
        - 事件仍然保留，用来做 ``support`` 和证据校验。

        返回 ``(各维度的正式条目, 证据薄弱的条目)``。
        """
        results: dict[str, list[dict[str, Any]]] = {}
        weak: list[dict[str, Any]] = []

        for dimension in INDUCTION_DIMENSIONS:
            subset = self.select_events(dimension, events)
            if not subset:
                # 没有可用事件 → 这个维度「确实没有」。
                #
                # 但它和「调用挂了」长得一模一样（都是 0 条），
                # 所以要单独记一笔，让覆盖度报告能分开说。
                self.errors.append(
                    {
                        "dimension": dimension,
                        "error": "没有可用事件（该维度所需的事件类型在本书里没有出现）",
                        "kind": "no_events",
                    }
                )
                results[dimension] = []
                continue
            if dimension == "experience":
                good, bad = await self._induce_experience(name, subset, storyline)
                results[dimension] = good
                weak.extend(bad)
                continue
            model = _model_for(dimension)
            raw = None
            last_error: Exception | None = None
            for attempt in range(2):
                try:
                    raw = await self.structured.generate(
                        model,
                        prompt=INDUCE_PROMPT.format(
                            name=name,
                            dimension=_dimension_label(dimension),
                            dim_rules=DIMENSION_RULES.get(dimension, ""),
                            storyline=storyline
                            or "（未生成章级摘要，只能依据下面的支持事件归纳）",
                            events=_format_events(subset),
                            output_spec=OUTPUT_SPECS.get(
                                dimension, '{"items": []}'
                            ),
                            max_support=MAX_SUPPORT_PER_ITEM,
                        ),
                        system=INDUCE_SYSTEM,
                        temperature=0.2,
                        strict=False,
                    )
                    last_error = None
                    break
                except Exception as exc:  # pragma: no cover - 取决于服务端
                    last_error = exc
            if raw is None:
                # 失败**不能静默**——静默失败的表现是「这个维度产出 0 条」，
                # 看的人会以为「这个人没有这个维度」，其实是调用挂了。
                self.errors.append(
                    {
                        "dimension": dimension,
                        "error": str(last_error),
                    }
                )
                results[dimension] = []
                continue

            good, bad = self._verify(dimension, raw, subset)
            good, bad = await self._retry_if_poor(
                dimension, name, subset, model, good, bad, storyline
            )
            results[dimension] = good
            weak.extend(bad)

            if not good and not bad:
                # 模型两次都返回空，而事件清单里明明有东西。
                #
                # 这既不是「调用挂了」（raw 拿到了），
                # 也不是「这本书里没有这类事件」（subset 非空）——
                # 而是**模型没给出结论**。
                #
                # 不记一笔的话，这个维度在覆盖度报告里彻底消失：
                # 用户看到“三观 0 条”，却不知道是没抽出来还是本来就没有。
                self.errors.append(
                    {
                        "dimension": dimension,
                        "error": (
                            f"模型没有给出任何结论（重试后仍为空）；"
                            f"事件清单里有 {len(subset)} 条可用事件"
                        ),
                        "kind": "no_conclusion",
                    }
                )

        await self._dedupe_principles(results)
        return results, weak

    async def _dedupe_principles(
        self, results: dict[str, list[dict[str, Any]]]
    ) -> None:
        """三观三个维度之间去重（就地修改 ``results``）。

        价值观 / 世界观 / 人生观吃的是**同一批**事件
        （信念、决定、有代价的取舍），
        所以模型很容易产出三条几乎一样的结论——

            价值观：不因请求而动摇的判断
            人生观：对无法答应的事直接说不，不勉强自己

        实测就出现过：两条引用同一句原文、讲的是同一件事，
        只是措辞不同（字面相似度只有 0.3）。

        **为什么必须用 LLM 判断**：
        字面相似度抓不住这种情况。
        中文里讲同一件事可以有一百种说法：
        「坚持原则」和「坚守底线」字面差得远，意思却一样；
        反过来，「一次只前进一步」从价值观看是「证据先行」、
        从人生观看是「人生要一步一步走」，
        字面接近但角度确实不同——这种**不该删**。

        所以这里把候选条目交给模型判断「哪些在讲同一件事」。
        一次调用，成本可接受。

        规则层面的字面相似度只作为**兜底**
        （模型调用失败时仍然能去掉明显的重复）。
        """
        group = ("values", "worldview", "life_philosophy")
        flat: list[tuple[str, dict[str, Any]]] = []
        for dim in group:
            for item in results.get(dim, []):
                flat.append((dim, item))

        if len(flat) < 2:
            return

        dropped = await self._llm_dedupe(flat)
        if dropped is None:
            # 模型调用失败 → 退回字面判据
            dropped = self._literal_dedupe(flat)

        for idx in sorted(dropped):
            if not (0 <= idx < len(flat)):
                continue
            dim_j, item_j = flat[idx]
            results.setdefault(dim_j, [])
            if item_j in results.get(dim_j, []):
                results[dim_j].remove(item_j)
                # 去重不是「丢弃」，是「合并到更贴切的维度」。
                # 记一笔，让覆盖度能解释这个维度为什么变空了。
                self.errors.append(
                    {
                        "dimension": dim_j,
                        "error": (
                            f"「{item_j.get('title', '')}」与另一维度的一条结论"
                            f"讲的是同一件事，已合并"
                        ),
                        "kind": "merged",
                    }
                )

    async def _llm_dedupe(
        self, flat: list[tuple[str, dict[str, Any]]]
    ) -> set[int] | None:
        """让模型判断哪些结论在讲同一件事。

        返回要**删掉**的条目下标；调用失败返回 ``None``。
        """
        lines: list[str] = []
        for i, (dim, item) in enumerate(flat, start=1):
            label = SCAN_DIMENSION_LABELS.get(dim, dim)
            lines.append(f"[{i}]（{label}）{item.get('title', '')}")
            detail = (item.get("detail") or "").strip()
            if detail:
                lines.append(f"     说明：{detail}")
            quote = (item.get("quote") or "").strip()
            if quote:
                lines.append(f"     引文：{quote}")

        prompt = (
            "下面是**同一个人**的三组结论（价值观 / 世界观 / 人生观）。\n"
            "它们可能互相重复——同一件事被从不同角度讲了两遍。\n"
            "请指出**实质重复**的条目。\n\n"
            "【判断标准】\n"
            "- **引用了同一句原文**、讲的是同一件事 → 重复；\n"
            "- 讲的是同一件事但角度确实不同，且这个区别有意义 → **不是重复**；\n"
            "- 只是用词像、但内容不同 → 不是重复。\n\n"
            "把讲同一件事的条目放进**同一组**（groups 里每个数组是一组）。\n"
            "你只负责分组，**不要**判断留哪一条——系统会按维度优先级自己留。\n"
            "没有重复就返回空的 groups。\n\n"
            "【条目清单】\n" + "\n".join(lines)
        )

        try:
            raw = await self.structured.generate(
                _DedupeResult,
                prompt=prompt,
                system=(
                    "你负责判断一组结论里哪些在讲同一件事。"
                    "宁可保守——拿不准就不分组。"
                ),
                temperature=0.0,
                strict=False,
            )
        except Exception:  # pragma: no cover - 取决于服务端
            return None

        # 维度优先级：同一件事留在**最贴切**的维度里。
        # 价值观看「坚持什么原则」，世界观看「怎么看世界」，
        # 人生观看「怎么对待生活」——这个顺序是明知的，写死在代码里，
        # 不让模型来选（它选得不稳定）。
        priority = {"values": 0, "worldview": 1, "life_philosophy": 2}

        out: set[int] = set()
        for group in raw.groups or []:
            idxs: list[int] = []
            for raw_idx in group or []:
                idx = _parse_index(raw_idx)
                if idx is None:
                    continue
                if 1 <= idx <= len(flat):
                    idxs.append(idx - 1)
            if len(idxs) < 2:
                continue
            # **只删引用了同一句原文的**。
            #
            # 实测踩到过：模型把「证据未到，一步不越」（价值观）
            # 和「一步一步来，不急于求成」（人生观）判成重复——
            # 它们引用的是**不同**的原文，讲的却是两件事：
            # 前者是「什么算证据」的规矩，后者是「对待过程的节奏」。
            # 删掉之后人生观整个空了，用户勾的「人生观」白勾了。
            #
            # 三个维度吃的是同一批素材，**角度重叠是正常的**，
            # 那正是用户要的东西——价值观/世界观/人生观各写各的角度。
            # 真正要删的只有「同一句原文被讲了两遍」。
            by_quote: dict[str, list[int]] = {}
            for i in idxs:
                q = (flat[i][1].get("quote") or "").strip()
                if not q:
                    continue
                by_quote.setdefault(q, []).append(i)
            for same_quote in by_quote.values():
                if len(same_quote) < 2:
                    continue
                # 保留优先级最高的那条，其余删掉
                same_quote.sort(key=lambda i: (priority.get(flat[i][0], 9), i))
                out.update(same_quote[1:])
        return out

    def _literal_dedupe(
        self, flat: list[tuple[str, dict[str, Any]]]
    ) -> set[int]:
        """字面判据去重（模型调用失败时的兜底）。

        保守：只删「引文完全相同 **且** 文本高度相似」的，
        宁可漏删也不要误杀不同角度的结论。
        """
        out: set[int] = set()
        for i, (_dim_i, item_i) in enumerate(flat):
            if i in out:
                continue
            for j in range(i + 1, len(flat)):
                if j in out:
                    continue
                _dim_j, item_j = flat[j]
                qa = (item_i.get("quote") or "").strip()
                qb = (item_j.get("quote") or "").strip()
                if not (qa and qb and qa == qb):
                    continue
                ta = f"{item_i.get('title', '')}{item_i.get('detail', '')}"
                tb = f"{item_j.get('title', '')}{item_j.get('detail', '')}"
                if _char_similarity(ta, tb) >= 0.55:
                    out.add(j)
        return out

    async def _retry_if_poor(
        self,
        dimension: str,
        name: str,
        subset: list[CharacterEvent],
        model: Any,
        good: list[dict[str, Any]],
        bad: list[dict[str, Any]],
        storyline: str = "",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """归纳结果不合格时重试一次。

        两种不合格：

        1. **全部结论卡在门槛下**（比如世界观只引了 1 条事件，
           而门槛要求更多）——模型没按要求引够证据。
        2. **结论是「罗列」而不是「归纳」**——
           把事件描述用「；」串起来，看着内容不少，其实只是复述。

        两种都不是「这个人没有这个维度」，
        也不能就这么交出去——用户看到的会是一堆流水账。
        所以重试，并把问题明确写进提示词。
        """
        listing = [g for g in good if g.get("listing")]
        need = DIMENSION_THRESHOLDS.get(dimension, (0, 1))[1]

        # 有产出、且不是罗列 → 不用重试
        if good and not listing:
            return good, bad

        hint = ""
        if not good and bad:
            # 写了，但**没通过校验**：引用的编号不存在，或数量不够。
            hint = (
                f"\n**硬性要求**：每条结论至少引用 {need} 条事件，"
                f"而且 support 里必须是事件清单里真实存在的编号"
                f"（第一条是 [E1]、第二条是 [E2]，以此类推）。"
                f"上一轮的结论没有通过校验，全部作废，重新写。"
            )
        elif not good:
            # 模型**什么都没写**。
            #
            # 这不是「这个维度没有内容」——事件清单里明明有东西。
            # 实测踩到过：世界观和经验两个维度偶发返回空 items，
            # 于是这两个维度产出 0 条，看上去像「这个人没有这两面」。
            #
            # 空着不写等于放弃了归纳，必须让它再试一次。
            hint = (
                "\n**上一轮你什么都没写**：事件清单里明明有可归纳的内容，"
                "空着不写等于放弃了这次归纳。"
                "请至少写出 1 条。写不出来时，就写这个维度里"
                "**最不重要但确实存在**的那一条。全部作废，重新写。"
            )
        elif listing:
            hint = (
                "\n**上一轮被判为不合格**：你把事件清单里的描述"
                "用分号串成了一段，那是**摘抄**不是**归纳**。"
                "全部作废。这一轮请先看出这些事件的共同点，"
                "再用一段连贯的话把这个共同点讲清楚"
                "（说清「什么样」「怎么表现的」「所以说明了什么」）。"
            )
        else:
            hint = (
                f"\n**硬性要求**：每条结论至少引用 {need} 条事件。"
                f"上一轮的引用数量不够，全部作废了。"
            )

        raw2 = None
        for attempt in range(2):
            try:
                raw2 = await self.structured.generate(
                    model,
                    prompt=INDUCE_PROMPT.format(
                        name=name,
                        dimension=_dimension_label(dimension),
                        dim_rules=DIMENSION_RULES.get(dimension, "") + hint,
                        storyline=storyline
                        or "（未生成章级摘要，只能依据下面的支持事件归纳）",
                        events=_format_events(subset),
                        output_spec=OUTPUT_SPECS.get(
                            dimension, '{"items": []}'
                        ),
                        max_support=MAX_SUPPORT_PER_ITEM,
                    ),
                    system=INDUCE_SYSTEM,
                    temperature=0.4,
                    strict=False,
                )
                break
            except Exception:  # pragma: no cover - 取决于服务端
                continue

        if raw2 is None:
            return good, bad

        good2, bad2 = self._verify(dimension, raw2, subset)
        if not good2:
            return good, bad
        return good2, bad2

    async def _induce_experience(
        self,
        name: str,
        events: list[CharacterEvent],
        storyline: str = "",
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """「经历」维度：按章节分块归纳，再合并成阶段序列。

        整本书几百条事件一次塞给模型，模型会编出一堆糊在一起的阶段。
        分块之后每个阶段都落在确定的章节区间里，顺序也就稳了。
        """
        by_chapter: dict[int, list[CharacterEvent]] = {}
        for ev in events:
            by_chapter.setdefault(ev.chapter_no, []).append(ev)
        chapters = sorted(by_chapter)

        good: list[dict[str, Any]] = []
        weak: list[dict[str, Any]] = []
        for start in range(0, len(chapters), EXPERIENCE_CHUNK_CHAPTERS):
            group = chapters[start : start + EXPERIENCE_CHUNK_CHAPTERS]
            subset: list[CharacterEvent] = []
            for chapter in group:
                subset.extend(by_chapter[chapter])
            try:
                raw = await self.structured.generate(
                    _PhaseItems,
                    prompt=INDUCE_PROMPT.format(
                        name=name,
                        dimension=_dimension_label("experience"),
                        dim_rules=DIMENSION_RULES.get("experience", "")
                        + f"\n本次只处理第 {group[0]} ~ {group[-1]} 章。",
                        storyline=_slice_storyline(
                            storyline, group[0], group[-1]
                        ),
                        events=_format_events(subset),
                        output_spec=OUTPUT_SPECS["experience"],
                        max_support=MAX_SUPPORT_PER_ITEM,
                    ),
                    system=INDUCE_SYSTEM,
                    temperature=0.2,
                    strict=False,
                )
            except Exception:
                self.errors.append(
                    {"dimension": "experience", "error": "分块归纳失败"}
                )
                continue
            chunk_good, chunk_weak = self._verify("experience", raw, subset)
            chunk_good, chunk_weak = await self._retry_if_poor(
                "experience",
                name,
                subset,
                _model_for("experience"),
                chunk_good,
                chunk_weak,
            )
            good.extend(chunk_good)
            weak.extend(chunk_weak)
        return good, weak

    def _verify(
        self,
        dimension: str,
        raw: BaseModel,
        subset: list[CharacterEvent],
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """反向验证：support 有效性 + 复现门槛 + 引文逐字。"""
        min_scenes, min_events = DIMENSION_THRESHOLDS.get(dimension, (0, 1))
        good: list[dict[str, Any]] = []
        weak: list[dict[str, Any]] = []

        if dimension == "experience":
            for phase in getattr(raw, "phases", []):
                idxs = self._valid_indices(phase.events, subset)
                if not idxs:
                    weak.append(
                        {"dimension": dimension, "title": phase.title,
                         "reason": "没有引用任何已知事件"}
                    )
                    continue
                scenes = {subset[i - 1].scene_id for i in idxs}
                if len(idxs) < min_events:
                    weak.append(
                        {"dimension": dimension, "title": phase.title,
                         "reason": f"只引用了 {len(idxs)} 条事件，"
                                   f"门槛是 {min_events} 条"}
                    )
                    continue
                good.append(
                    {
                        "title": phase.title or "未命名阶段",
                        "detail": _limit_detail(
                            _trim_incomplete_tail(phase.summary or "")
                        ),
                        "span": phase.span or "",
                        "outcome": phase.outcome or "",
                        "support": idxs,
                        "scenes": sorted(scenes),
                        "quote": _first_support_quote(idxs, subset),
                        "quotes": _support_quotes(idxs, subset),
                        "evidence": _support_evidence(idxs, subset),
                        "fact_category": DIMENSION_FACT_CATEGORY[dimension],
                        "listing": _looks_like_listing(
                            phase.summary or "", subset
                        ),
                    }
                )
            return good, weak

        if dimension == "case":
            for case in getattr(raw, "cases", []):
                idxs = self._valid_indices(case.support, subset)
                if not idxs:
                    weak.append(
                        {"dimension": dimension, "title": case.title,
                         "reason": "没有引用任何已知事件"}
                    )
                    continue
                detail = "；".join(
                    part
                    for part in (
                        f"起因：{case.origin}" if case.origin else "",
                        f"处置：{case.handling}" if case.handling else "",
                        f"结果：{case.result}" if case.result else "",
                        f"收获：{case.lesson}" if case.lesson else "",
                    )
                    if part
                )
                good.append(
                    {
                        "title": case.title or "未命名案例",
                        "detail": _limit_detail(_trim_incomplete_tail(detail)),
                        "support": idxs,
                        "scenes": sorted(
                            {subset[i - 1].scene_id for i in idxs}
                        ),
                        "quote": _first_support_quote(idxs, subset),
                        "quotes": _support_quotes(idxs, subset),
                        "evidence": _support_evidence(idxs, subset),
                        "fact_category": DIMENSION_FACT_CATEGORY[dimension],
                        "listing": _looks_like_listing(detail, subset),
                    }
                )
            return good, weak

        # 性格 / 表达习惯 / 思考习惯 / 三观
        for item in getattr(raw, "items", []):
            idxs = self._valid_indices(item.support, subset)
            title = item.title or "未命名"
            if not idxs:
                weak.append(
                    {"dimension": dimension, "title": title,
                     "reason": "没有引用任何已知事件"}
                )
                continue

            scenes = {subset[i - 1].scene_id for i in idxs}
            if len(idxs) < min_events or len(scenes) < min_scenes:
                weak.append(
                    {
                        "dimension": dimension,
                        "title": title,
                        "reason": (
                            f"只引用了 {len(idxs)} 条事件 / {len(scenes)} 个场景，"
                            f"门槛是 {min_events} 条 / {min_scenes} 个场景"
                        ),
                    }
                )
                continue

            quote = (getattr(item, "quote", "") or "").strip()
            if quote and not _quote_in_events(quote, subset):
                # 引文不是真的 → 丢掉引文，但条目本身还有 support 撑着
                quote = ""

            detail = _limit_detail(
                _trim_incomplete_tail(
                    (getattr(item, "detail", "") or "").strip()
                )
            )
            good.append(
                {
                    "title": title,
                    "detail": detail,
                    "support": idxs,
                    "scenes": sorted(scenes),
                    "quote": quote,
                    "quotes": _support_quotes(idxs, subset),
                    "evidence": _support_evidence(idxs, subset),
                    "fact_category": DIMENSION_FACT_CATEGORY[dimension],
                    "listing": _looks_like_listing(detail, subset),
                }
            )
        return good, weak

    def _valid_indices(
        self, support: list[int], subset: list[CharacterEvent]
    ) -> list[int]:
        """过滤掉越界/非法的 support 编号。

        模型可能返回 ``[1, 2]``、``["E1", "E2"]`` 或 ``["1"]``——
        都要能认。认不出来的一律丢弃。
        """
        out: list[int] = []
        for raw_idx in support or []:
            idx = _parse_index(raw_idx)
            if idx is None:
                continue
            if 1 <= idx <= len(subset) and idx not in out:
                out.append(idx)
                if len(out) >= MAX_SUPPORT_PER_ITEM:
                    break
        return out


def _dimension_label(dimension: str) -> str:
    return SCAN_DIMENSION_LABELS.get(dimension, dimension)
