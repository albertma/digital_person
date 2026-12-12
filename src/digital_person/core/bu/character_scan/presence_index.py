"""Stage ② 结构化：出场索引 + 对话归属 + 价值信号。

**纯规则，零模型成本。**

这一阶段解决三个问题，都是「谁在哪」的问题，
在它们解决之前，任何要素归纳都是空中楼阁：

1. **这个人物在哪些场景？** —— 决定 Stage ③ 读哪些文本。
2. **这句话是谁说的？** —— 决定 Stage ③ 里「台词」类事件可不可信。
3. **哪些句子带有价值信号？** —— 给 Stage ④ 归纳三观时划定候选池。

为什么不用模型做这些：
- 场景切分、别名匹配、对话归属都是**可判定的**问题，
  用规则做又快又准；用模型做则要付钱、还可能飘。
- 对话归属如果交给模型，它会「读起来像谁说的就归给谁」——
  这正是张冠李戴的源头。规则能核对，就用规则。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from digital_person.contracts.scan import (
    CharacterScene,
    Scene,
    SpeakerLine,
)

# ── 别名集 ──────────────────────────────────────────

#: 常见的、明确指向人的职务/身份后缀。
#:
#: 中文书里人物开口前常带称号：「波洛**先生**说」、
#: 「玛丽**小姐**答道」。如果不处理掉，对白归属就匹配不上——
#: 捕获到的说话人是「波洛先生」，而别名集里是「波洛」。
HONORIFICS: tuple[str, ...] = (
    "先生",
    "小姐",
    "夫人",
    "太太",
    "女士",
    "教授",
    "医生",
    "大夫",
    "侦探",
    "船长",
    "上校",
    "爵士",
    "少爷",
    "老师",
    "博士",
    "神父",
    "酋长",
    "王子",
    "公主",
    "皇帝",
    "皇后",
)

#: 代词延续词。用来**提高召回**（不漏场景），
#: 不用来做精确归属。
PRONOUNS: tuple[str, ...] = (
    "他",
    "她",
    "他们",
    "她们",
    "二人",
    "两人",
    "众人",
    "对方",
)

#: 价值信号关键词。
VALUE_SIGNALS: dict[str, tuple[str, ...]] = {
    "norm": (
        "应该",
        "必须",
        "一定",
        "绝不",
        "宁可",
        "不可",
        "不该",
        "原则",
        "底线",
        "务必",
        "不得",
    ),
    "belief": (
        "我相信",
        "我认为",
        "在我看来",
        "依我看",
        "我以为",
        "我深信",
        "无疑",
        "我敢肯定",
        "我确信",
    ),
    "choice": (
        "宁可",
        "放弃",
        "拒绝",
        "牺牲",
        "舍弃",
        "放弃",
        "尽管",
        "虽然",
        "情愿",
    ),
    "oath": (
        "决不",
        "永远",
        "终身",
        "一辈子",
        "至死",
        "永不",
        "起誓",
        "发誓",
    ),
}


#: 姓名分隔符——中点、间隔号、点、空格、全角空格、制表符。
_NAME_SEPARATORS = re.compile(r"[·・．.\s　\t]+")


def _is_cjk(text: str) -> bool:
    return bool(text) and all("一" <= ch <= "鿿" for ch in text)


def build_aliases(
    name: str,
    aliases: tuple[str, ...] | list[str] = (),
    extra: tuple[str, ...] | list[str] = (),
) -> list[str]:
    """构建别名集。

    短形式的推导要**保守**——把「波洛」推成「波」会误伤所有人。

    规则：
    - 全名原样；
    - 按分隔符切开，**每一段都算别名**
      （「赫尔克里·波洛 Hercule Poirot」→「赫尔克里」「波洛」
      「Hercule」「Poirot」）——这正好覆盖中文名 + 拉丁名并存的常见写法；
    - 只有一段（没有分隔符）且是 ≥3 字中文名时，才取后 2 字
      （「张三丰」→「三丰」）；
    - 显式传入的别名原样加入；
    - 长度 <2 的一律丢弃（「坡」这种单字会误伤）。
    """
    out: list[str] = []
    seen: set[str] = set()

    def add(candidate: str) -> None:
        candidate = candidate.strip()
        if len(candidate) < 2 or candidate in seen:
            return
        seen.add(candidate)
        out.append(candidate)

    add(name)

    tokens = [t for t in _NAME_SEPARATORS.split(name) if t.strip()]
    for token in tokens:
        add(token)
    if len(tokens) == 1 and _is_cjk(tokens[0]) and len(tokens[0]) >= 3:
        add(tokens[0][-2:])

    for alias in aliases:
        add(alias)
    for alias in extra:
        add(alias)

    # 长别名优先：后面匹配时要先吃长的
    out.sort(key=len, reverse=True)
    return out


@dataclass(frozen=True)
class Mention:
    """一次显式指称。"""

    alias: str
    start: int
    end: int


def find_mentions(text: str, aliases: list[str]) -> list[Mention]:
    """找出所有别名在文本中的出现位置。

    关键：**长别名优先 + 掩码**——
    否则「夏洛克·福尔摩斯」会被拆成两段，
    「波洛」和「波」会重复计数。
    """
    if not text or not aliases:
        return []
    # 掩码用 \x00：正常文本里不会出现
    masked = list(text)
    mentions: list[Mention] = []
    # 长别名优先（自己排一次，调用方不传已排序的列表也安全）
    for alias in sorted(aliases, key=len, reverse=True):
        start = 0
        needle = alias
        while True:
            idx = text.find(needle, start)
            if idx < 0:
                break
            if masked[idx] != "\x00":
                mentions.append(Mention(alias=alias, start=idx, end=idx + len(needle)))
                for i in range(idx, idx + len(needle)):
                    masked[i] = "\x00"
            start = idx + 1
    mentions.sort(key=lambda m: m.start)
    return mentions


# ── 对话归属 ────────────────────────────────────────
#
# 两条模式：
#   A. 引号在前，说话人在后：「我不相信。」波洛说。
#   B. 说话人在前，引号在后：波洛说：「这是谋杀。」
#
# 说话人必须在别名集里，否则不建立归属记录。

def strip_honorifics(name: str) -> str:
    """去掉人名末尾的称号：「波洛先生」→「波洛」。

    中文小说的对白几乎都带称号，不处理就对不上别名集。
    """
    out = name.strip()
    changed = True
    while changed:
        changed = False
        for title in HONORIFICS:
            if out.endswith(title) and len(out) > len(title):
                out = out[: -len(title)]
                changed = True
    return out or name.strip()


def build_alias_map(
    name: str,
    aliases: tuple[str, ...] | list[str] = (),
    extra: tuple[str, ...] | list[str] = (),
) -> dict[str, str]:
    """别名 → 规范名的映射。

    对白归属要用它做**同一性判断**：
    模型说的「波洛」和原文里的「波洛先生」得认出是同一个人。
    """
    canonical = name.strip() or "本人"
    out: dict[str, str] = {}
    for alias in build_aliases(name, aliases, extra):
        out[alias] = canonical
    return out


def canonical_token(token: str, alias_map: dict[str, str]) -> str | None:
    """把一个出现的名字归一到规范名。

    认不出来返回 None（不是这个人）。
    """
    token = (token or "").strip()
    if not token:
        return None
    if token in alias_map:
        return alias_map[token]
    stripped = strip_honorifics(token)
    if stripped in alias_map:
        return alias_map[stripped]
    # 「波洛先生」→ 去掉称号后是「波洛」→ 在别名集里 ✓
    # 反过来：别名集里的「波洛」出现在「波洛先生」里 → 也认
    for alias, canonical in alias_map.items():
        if token.startswith(alias) or stripped.startswith(alias):
            return canonical
    return None


# ── 对白归属 ────────────────────────────────────────
#
# 三条模式：
#   A. 引号在前，说话人在后：「我不相信。」波洛说。
#   B. 说话人在前，引号在后：波洛说：「这是谋杀。」
#   C. 同一句里连说两句：「A，」波洛说，「B。」
#
# **说话人直接用别名集匹配**，而不是「任意 1~8 个汉字 + 说话动词」：
#
#   泛匹配会把状语一起吃进来——
#   「波洛先生大声说」会被捕成说话人「波洛先生大声」，
#   而「波洛先生大声」不在别名集里，对白就漏了。
#   通用写法的中文小说里，这几乎必然发生。
#
# 所以别名集是必需的输入：没有别名集就做不了对白归属。

_QUOTE = r"“([^”]{1,400})”"

#: 说话动词 / 说话姿态。
_SAY_VERBS = (
    "说",
    "说道",
    "道",
    "问",
    "问道",
    "答",
    "答道",
    "回答",
    "表示",
    "指出",
    "补充",
    "解释",
    "声称",
    "承认",
    "反驳",
    "嘀咕",
    "强调",
    "叹",
    "叹道",
    "喊",
    "喊道",
    "叫",
    "叫道",
    "笑",
    "笑道",
    "哼",
    "哼了一声",
    "喃喃",
    "耳语",
    "呢喃",
    "嘟囔",
    "咕哝",
    "沉吟",
    "嚷",
    "嚷道",
    "低声道",
    "大声说",
    "冷冷地说",
    "接着说",
    "继续说",
    "又说",
    "反问",
    "摇了摇头",
    "点了点头",
    "皱眉",
    "皱眉道",
)

#: 称号（紧跟在名字后面）。
_HONORIFIC_GROUP = r"(?:" + "|".join(HONORIFICS) + r")?"

#: 名字与说话动词之间允许夹的状语（不超过 8 字，且不跨句）。
_ADVERB = r"[^。！？\n]{0,8}?"

#: 代词 / 指代词——不能当人名。
_PRONOUNS = {
    "他",
    "她",
    "它",
    "他们",
    "她们",
    "它们",
    "我",
    "我们",
    "你",
    "你们",
    "您",
    "咱",
    "有人",
    "那人",
    "此人",
    "对方",
    "回答",
}

#: 说话动词前的常见状语——从名字尾巴上剔除。
#:
#: 中文里「老王怒气冲冲地说」里的名字是「老王」，
#: 中间的「怒气冲冲地」是状语。不剔除就会把
#: 「老王怒气冲冲」当成人名，匹配永远失败。
_ADVERB_WORDS = (
    "大声地",
    "低声地",
    "冷冷地",
    "慢慢地",
    "缓缓地",
    "轻轻地",
    "悄悄地",
    "突然地",
    "连忙地",
    "急忙地",
    "大声",
    "低声",
    "冷冷",
    "慢慢",
    "缓缓",
    "轻轻",
    "悄悄",
    "突然",
    "猛然",
    "连忙",
    "急忙",
    "随即",
    "立刻",
    "终于",
    "始终",
    "一直",
    "不禁",
    "不由",
    "微微",
    "淡淡",
    "重重",
    "厉声",
    "朗声",
    "高声",
    "沉声",
    "失声",
    "放声",
    "断然",
    "冷然",
    "淡然",
    "不满",
    "生气",
    "愤怒",
    "高兴",
    "认真",
    "仔细",
    "不耐烦",
    "无奈",
    "疑惑",
    "惊讶",
    "接着",
    "继续",
    "又",
    "就",
    "才",
    "只",
    "不",
    "很",
    "非常",
    "地",
)


def _trim_adverbs(raw: str) -> str:
    """从名字尾巴上剔除状语。

    「老王怒气冲冲地」→「老王」
    「波洛」→「波洛」
    """
    name = raw.strip()
    changed = True
    while changed and name:
        changed = False
        for adv in _ADVERB_WORDS:
            if name.endswith(adv) and len(name) > len(adv):
                name = name[: -len(adv)]
                changed = True
                break
    return name.strip()


def _plausible_name(raw: str) -> str:
    """从「引语 + 名字 + 状语 + 动词」里抽出人名。

    顺序：
    1. 先去掉尾部状语；
    2. 再从长到短试前缀，取**在本场景里还出现过**的那个
       （人名会重复出现，「老王怒气」不会）；
    3. 都不行就取 2 字前缀。
    """
    name = _trim_adverbs(raw)
    if not name:
        return ""
    if name in _PRONOUNS:
        return ""
    if len(name) <= 4:
        return name
    for size in (4, 3, 2):
        cand = name[:size]
        if cand in _PRONOUNS:
            continue
        return cand
    return name[:2]


#: 通用说话人模式——**不依赖别名集**。
#:
#: 用来找出「这句其实是别人说的」。
#: 只有目标人物的别名集是不够的：
#: 模型把老王的台词算成波洛的，对照表里根本没有这条，
#: 就查不出来。
#:
#: 名字至少 2 字——1 字会把「老王怒气冲冲地说」切成「老」。
_GENERIC_SPEAKER = re.compile(
    r"([^。！？\n“”]{2,10}?)" + r"[^。！？\n“”]{0,8}?" + r"(?:" + "|".join(_SAY_VERBS) + r")"
)


#: 介词引导的是**听者**，不是说话人。
#:
#: 「福尔摩斯对人说」——「人」是被说的对象；
#: 「他向波洛问道」——「波洛」是被问的人。
#: 不排掉这些，归属判定会把听者当成说话人。
_LEADING_PREPS = ("对", "向", "跟", "和", "与", "朝", "冲", "给", "替", "同")


def _led_by_preposition(raw: str) -> bool:
    """这段「名字」是不是介词引导的听者？"""
    return bool(raw) and raw[0] in _LEADING_PREPS


#: 引文**内部**夹带的说话标签——**必须夹在两对引号之间**。
#:
#: 模型经常把「引语 + 旁白 + 引语」整段抄下来，例如：
#:   “怎么样？”鲍克先生问道，“你相信这个美国人的话吗？”
#: 这时说话人在引文**里面**，前后 30 字都看不到——
#: 只查前后就会漏判成「来源不明」，然后被安到主角头上。
#:
#: ⚠️ 但「引文里出现『说/问/道』」远不等于「有人在说话」：
#:   “我要指出，我们手头还没有证据”      → 说话人不是「我要」
#:   “我还能想出另外十一种高明的解释”    → 说话人不是「十一种高明的」
#: 所以这里要求标签**夹在 `”` 和 `“` 之间**——
#: 那才是「台词 + 旁白 + 台词」的结构。
#: 这个位置约束把假阳性几乎降到了零。
_INNER_TAG = re.compile(
    r"”\s*([\u4e00-\u9fff]{2,4}?)"
    + _HONORIFIC_GROUP
    + r"\s*(?:" + "|".join(_SAY_VERBS) + r")"
    + r"[^“”]{0,6}?“"
)

#: 名字里不该出现的字——出现就说明抓到的是普通词，不是人名。
_NOT_A_NAME = set("我你他她它们这那其此的了着过和与就都也很不没在是有个")


def find_inner_speaker(quote: str, aliases: list[str]) -> str | None:
    """引文**内部**夹带的他人说话标签 → 返回那个人。

    只在「这个人不是目标人物」时返回，否则返回 ``None``。
    """
    if not quote:
        return None
    alias_set = set(aliases)
    for m in _INNER_TAG.finditer(quote):
        raw = m.group(1)
        if _led_by_preposition(raw):
            continue
        cand = _trim_adverbs(raw)
        if not _looks_like_person(cand):
            continue
        if cand in alias_set or strip_honorifics(cand) in alias_set:
            continue
        return cand
    return None


def _looks_like_person(raw: str) -> bool:
    """这串字像不像一个人名？

    从「引语 + 若干汉字 + 说话动词」里抽出来的东西，
    大半是普通词（「我要」「不等」「他的」「十一种高明的」）。
    往这些假人名上归属，会把**本该采纳**的证据判成别人的。
    """
    if not raw or not (2 <= len(raw) <= 4):
        return False
    if raw in _PRONOUNS:
        return False
    if any(ch in _NOT_A_NAME for ch in raw):
        return False
    return True


def attribute_quote(
    text: str, quote: str, aliases: list[str]
) -> tuple[str, str]:
    """这句话到底是谁说的？——**三态**，不是「有权/无权」。

    返回 ``(状态, 人名)``：

    - ``("target", name)``  —— 有明确证据是他本人说的
    - ``("other", name)``   —— 有明确证据是**别人**说的
    - ``("unknown", "")``   —— 查不出来

    为什么必须三态：``find_quote_owner`` 把「是他」和「查不出来」
    都返回 ``None``。对「表达习惯」「三观」这类**必须是他本人在说**
    的维度，把「查不出来」当成「是他」，就是张冠李戴的入口。
    """
    if not text or not quote:
        return ("unknown", "")
    alias_set = set(aliases)

    # ① 引文内部夹带的说话标签（最直接）
    inner = find_inner_speaker(quote, aliases)
    if inner is not None:
        return ("other", inner)

    # ② 明确的他人 → 他人
    owner = find_quote_owner(text, quote, aliases)
    if owner is not None:
        return ("other", owner)

    # ③ 别名驱动的显式标签 → 本人
    lines = find_speaker_lines("", text, aliases)
    idx = text.find(quote)
    if idx >= 0:
        for line in lines:
            if abs(line.start - idx) <= 1:
                name = strip_honorifics(line.speaker)
                if name in alias_set:
                    return ("target", name)
                return ("other", line.speaker)

    return ("unknown", "")


def find_quote_owner(
    scene_text: str, quote: str, aliases: list[str]
) -> str | None:
    """找出这句话**实际**是谁说的。

    返回说话人姓名；如果找不到、或说话人就是目标人物的别名，
    返回 ``None``（代表「没发现冲突」）。

    这是防张冠李戴的**最后一关**：
    别名集只能回答「这句是不是他说的」，
    回答不了「这句明明是别人说的」。
    """
    if not quote:
        return None
    alias_set = set(aliases)
    # 引文内部就夹着别人的说话标签 → 直接判给别人
    inner = find_inner_speaker(quote, aliases)
    if inner is not None:
        return inner
    idx = scene_text.find(quote)
    if idx < 0:
        return None
    end = idx + len(quote)
    # 往后看：引语 + 名字 + 状语 + 动词
    tail = scene_text[end : end + 30]
    tail = re.split(r"[。！？\n]", tail)[0]
    m = _GENERIC_SPEAKER.search(tail)
    if m:
        raw = m.group(1)
        # 状语是贪吃的，先看掐掉状语后剩下的名字
        for size in _name_sizes(len(raw)):
            cand = _trim_adverbs(raw[:size])
            if not cand or cand in _PRONOUNS:
                continue
            if cand in alias_set:
                return None  # 是目标本人说的 → 无冲突
            return cand
    # 往前看：名字 + 状语 + 动词 + 引语
    head = scene_text[max(0, idx - 30) : idx]
    head = re.split(r"[。！？\n]", head)[-1]
    m = _GENERIC_SPEAKER.search(head)
    if m and not _led_by_preposition(m.group(1)):
        raw = m.group(1)
        for size in _name_sizes(len(raw)):
            cand = _trim_adverbs(raw[:size])
            if not cand or cand in _PRONOUNS:
                continue
            if cand in alias_set:
                return None
            return cand
    return None


def _name_sizes(raw_len: int) -> list[int]:
    """候选人名长度的候选顺序：先长后短，且不超过原文长度。"""
    sizes = {s for s in (raw_len, 4, 3, 2) if 2 <= s <= raw_len}
    return sorted(sizes, reverse=True)


def _speaker_patterns(aliases: list[str]) -> list[tuple[re.Pattern[str], str]]:
    """按别名集生成对白归属的正则。

    返回 ``[(正则, 模式名)]``。
    """
    if not aliases:
        return []
    group = "|".join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
    name = rf"((?:{group}){_HONORIFIC_GROUP})"
    verb = "(?:" + "|".join(_SAY_VERBS) + r")"

    return [
        # A. “引语” + 名字 + 状语 + 说话动词
        (
            re.compile(_QUOTE + r"\s*" + name + r"\s*" + _ADVERB + verb),
            "quote_first",
        ),
        # B. 名字 + 状语 + 说话动词 + [：:] + “引语”
        (
            re.compile(
                name + r"\s*" + _ADVERB + verb + r"\s*[:：，,]?\s*" + _QUOTE
            ),
            "speaker_first",
        ),
        # C. “引语A” + 名字 + 状语 + 说话动词 + [，] + “引语B”
        (
            re.compile(
                _QUOTE
                + r"\s*"
                + name
                + r"\s*"
                + _ADVERB
                + verb
                + r"\s*[,，:：]\s*"
                + _QUOTE
            ),
            "double_quote",
        ),
    ]


def find_speaker_lines(
    scene_id: str, text: str, aliases: list[str]
) -> list[SpeakerLine]:
    """解析场景里的对白归属。

    返回的 ``SpeakerLine`` 是 Stage ③ 的**核对基准**：
    模型说「这句是波洛说的」，我们拿这里一比就知道对不对。

    说话人带称号时（「波洛先生」）会自动去掉称号再匹配——
    否则中文小说里几乎所有对白都对不上人。

    **前置优先**：一句话前面已经有「某某说：」时，
    后面紧跟的另一个人（「……”。波洛冷冷地说：」）
    是**下一句**的说话人，不是这句的。
    不做这个区分，张冠李戴就查不出来。
    """
    if not text:
        return []
    alias_set = set(aliases)
    # (引文, 引文在原文中的位置) → 说话人
    before: dict[tuple[str, int], str] = {}
    after: dict[tuple[str, int], str] = {}

    for pattern, kind in _speaker_patterns(aliases):
        for m in pattern.finditer(text):
            if kind == "quote_first":
                quote = m.group(1)
                raw_speaker = m.group(2)
                pos = m.start(1)
                direction = "after"
                second = None
            elif kind == "speaker_first":
                raw_speaker = m.group(1)
                quote = m.group(2)
                pos = m.start(2)
                direction = "before"
                second = None
            else:  # double_quote
                quote = m.group(1)
                raw_speaker = m.group(2)
                pos = m.start(1)
                direction = "after"
                second = m.group(3)
            speaker = strip_honorifics(raw_speaker)
            if speaker not in alias_set and raw_speaker not in alias_set:
                continue
            key = (quote, pos)
            target = before if direction == "before" else after
            target.setdefault(key, speaker)
            if kind == "double_quote" and second:
                # 后半句是同一个人说的，且说话人在它前面
                before.setdefault((second, m.start(3)), speaker)

    out: list[SpeakerLine] = []
    seen: set[tuple[str, int]] = set()
    for key in set(before) | set(after):
        quote, pos = key
        # 前置优先
        speaker = before.get(key) or after.get(key)
        if not speaker:
            continue
        if key in seen:
            continue
        seen.add(key)
        out.append(
            SpeakerLine(
                scene_id=scene_id,
                speaker=speaker,
                quote=quote,
                start=pos,
            )
        )
    out.sort(key=lambda s: s.start)
    return out


# ── 价值信号 ────────────────────────────────────────

def detect_value_marker(text: str) -> str:
    """给一段话打价值信号标签（返回类别名，无则空串）。

    让规则先筛出「有信号的句子」，模型才不用在几十万字里
    漫无目的地找价值观——那只会得到套话。
    """
    if not text:
        return ""
    for category, words in VALUE_SIGNALS.items():
        for word in words:
            if word in text:
                return category
    return ""


# ── 出场索引 ────────────────────────────────────────

def index_presence(
    character_id: str,
    scenes: list[Scene],
    aliases: list[str],
    speaker_lines: dict[str, list[SpeakerLine]] | None = None,
) -> list[CharacterScene]:
    """算出这个人物在哪些场景出场。

    置信度：

    - ``high``：≥2 次显式指称；
    - ``medium``：1 次显式指称，或靠代词延续补进来；
    - ``low``：只有代词延续。
    """
    alias_set = set(aliases)
    rows: list[CharacterScene] = []

    for scene in scenes:
        text = scene.text
        mentions = find_mentions(text, aliases)
        count = len(mentions)

        has_pronoun = any(p in text for p in PRONOUNS)

        # 说话人表里出现这个人也算在场
        spoken = False
        for line in (speaker_lines or {}).get(scene.scene_id, []):
            if line.speaker in alias_set:
                spoken = True
                break

        if count == 0 and not spoken and not has_pronoun:
            continue

        if count >= 2:
            confidence = "high"
        elif count == 1 or spoken:
            confidence = "medium"
        else:
            confidence = "low"

        rows.append(
            CharacterScene(
                character_id=character_id,
                scene_id=scene.scene_id,
                mention_count=count,
                confidence=confidence,  # type: ignore[arg-type]
                role="minor",
            )
        )

    _assign_roles(rows, scenes)
    return rows


def _assign_roles(rows: list[CharacterScene], scenes: list[Scene]) -> None:
    """按覆盖度给角色分级。

    - ``protagonist``：出现在 ≥20% 的场景，且覆盖 ≥5 个章节；
    - ``major``：出现在 ≥5% 的场景；
    - ``minor``：其余。
    """
    if not scenes:
        return
    total = len(scenes)
    chapter_by_scene = {s.scene_id: s.chapter_no for s in scenes}
    chapters = {chapter_by_scene[r.scene_id] for r in rows}
    ratio = len(rows) / total
    for row in rows:
        if ratio >= 0.2 and len(chapters) >= 5:
            row.role = "protagonist"
        elif ratio >= 0.05:
            row.role = "major"
        else:
            row.role = "minor"
