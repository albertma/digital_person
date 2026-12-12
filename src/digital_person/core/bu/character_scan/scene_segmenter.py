"""Stage ① 结构化：正文 → 场景树。

**纯规则，零模型成本。**

为什么要切场景，而不是直接用检索块（480 字）：

1. 检索块会在场景中间截断——「他打开了箱子」和「箱子里是空的」
   可能被切成两块，模型看到的就是残句。
2. 检索块打散了时空——「经历」这个维度要求**按叙事顺序**
   归并成阶段，顺序丢了就没法归纳。
3. 场景是**完整时空单元**——一章里有几个场景，人物在每个场景里
   做什么，这是归纳要素的最小可靠单位。

切分策略：

    章节识别（多级） → 场景切分（段落聚合 + 分隔符）

复杂度 O(n)，13 万字约 20 ms。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from digital_person.contracts.scan import Scene

# ── 章节识别 ────────────────────────────────────────
#
# 优先级从高到低，命中即停。
# 第 1 级是中文小说的通用写法（最可靠）。
CHAPTER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "chapter",
        re.compile(
            r"^[ \t　]*(第[一二三四五六七八九十百千零〇两0-9]+"
            r"[章回节卷部篇折])[ \t　]*([^\n]{0,40})$",
            re.M,
        ),
    ),
    (
        "preface",
        re.compile(
            r"^[ \t　]*(序[章言]?|楔子|尾声|后记|番外|引子|终章)"
            r"[ \t　]*([^\n]{0,40})$",
            re.M,
        ),
    ),
    ("markdown", re.compile(r"^[ \t　]*#{1,3}[ \t　]+\S+[^\n]*$", re.M)),
    ("numbered", re.compile(r"^[ \t　]*\d+[、.][ \t　]*\S+[^\n]*$", re.M)),
)

#: 行内章节标记。
#:
#: EPUB 抽出来的正文常把多个章节挤在一行：
#: ``第一章　一位重要的旅客第二章　托凯琳旅馆``
#: —— 因为原书的标题和正文是同一个 ``<p>``，去标签后就没了换行。
#: 只按行首匹配会漏掉一半章节，所以这里做**行内**扫描。
#:
#: 判据：标记后面必须跟一个分隔符（空格/全角空格/换行）或行尾，
#: 否则「第三章节」这种词组会被误判。
INLINE_CHAPTER = re.compile(
    r"(第[一二三四五六七八九十百千零〇两0-9]+[章回节卷部篇折])"
    r"(?=[ \t　\n]|$)"
)
INLINE_PREFACE = re.compile(
    r"(序[章言]?|楔子|尾声|后记|番外|引子|终章)(?=[ \t　\n]|$)"
)

# ── 场景切分参数 ────────────────────────────────────
#: 目标场景长度（字符）。1800 是个折中：
#: 太大则一批塞不进模型上下文，太小则场景被切碎、语义不全。
SCENE_TARGET_CHARS = 1800
#: 场景长度上限。超过就硬切。
SCENE_MAX_CHARS = 3000
#: 场景长度下限。太小的场景没有归纳价值，会跟邻居合并。
SCENE_MIN_CHARS = 300
#: 硬切时的步长与重叠。
SCENE_HARD_STEP = 2400
SCENE_HARD_OVERLAP = 400

#: 强分隔符：整行只由这些符号组成（星号、破折号、分隔点）。
STRONG_SEPARATOR = re.compile(r"^[ \t　]*[*＊\-–—=＝#·•\.]{2,6}[ \t　]*$")

#: 弱分隔符：时空跳转。出现在段首就说明换场景了。
TIME_TRANSITIONS: tuple[str, ...] = (
    "次日",
    "翌日",
    "第二天",
    "第三天",
    "与此同时",
    "另一边",
    "另一方面",
    "几小时后",
    "几分钟后",
    "当天晚上",
    "当晚",
    "翌日清晨",
    "第二天早晨",
    "第二天早上",
    "次日上午",
    "同日",
    "稍后",
    "不多时",
    "半晌",
    "翌日午后",
    "傍晚时分",
    "深夜",
    "第二天傍晚",
    "第二天深夜",
    "数日后",
    "三天后",
    "一周后",
    "一个月后",
    "数月后",
    "半年后",
    "第二年",
    "一年后",
)


@dataclass(frozen=True)
class ChapterSpan:
    """一章在原文中的位置。"""

    no: int
    title: str
    start: int
    end: int


def _inline_chapter_spans(text: str) -> list[ChapterSpan]:
    """行内章节标记扫描。

    处理的正是 EPUB 的经典坑：多个章节标题挤在同一行。
    """
    matches: list[re.Match[str]] = list(INLINE_CHAPTER.finditer(text))
    if not matches:
        matches = list(INLINE_PREFACE.finditer(text))
    if not matches:
        return []
    spans: list[ChapterSpan] = []
    for idx, m in enumerate(matches):
        start = m.start()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        # 标题 = 标记到下一个标记/换行之间的内容
        head = text[m.end() : end]
        title = re.split(r"[\n\r]", head)[0].strip()[:40]
        spans.append(
            ChapterSpan(
                no=idx + 1,
                title=f"{m.group(1)}{title}".strip(),
                start=start,
                end=end,
            )
        )
    return spans


def _strip_toc(
    spans: list[ChapterSpan], texts: dict[int, str]
) -> list[ChapterSpan]:
    """剔除开头目录。

    很多书的电子版是「目录 + 正文」拼在一起的：
    目录里列出了每章标题，正文里又出现一遍同样的标题。

    两条判据：

    1. **标题重复**：第一个与前面某章标题完全相同的章节，
       就是正文的开始——之前全是目录。
    2. **短前缀**：开头连续若干章都特别短（只有标题没有正文），
       后面突然变长，那前面那批就是目录。
    """
    if len(spans) < 3:
        return spans

    # 判据 1：标题重复
    seen: set[str] = set()
    for idx, span in enumerate(spans):
        key = span.title.strip()
        if not key:
            continue
        if key in seen:
            return spans[idx:]
        seen.add(key)

    # 判据 2：短前缀
    lengths = [len(texts.get(s.no, "")) for s in spans]
    threshold = 300
    cut = 0
    while cut < len(lengths) and lengths[cut] < threshold:
        cut += 1
    if 2 <= cut < len(lengths) - 1:
        # 短前缀不能吃掉大部分内容
        if cut <= len(lengths) * 0.6:
            return spans[cut:]

    return spans


def _chapter_spans(text: str) -> tuple[list[ChapterSpan], str]:
    """找出章节边界。

    返回 ``(章节列表, 结构类型)``，结构类型是 ``chapters`` 或 ``flat``。
    """
    # 先试行内标记——它能同时处理「正常换行的章节」和
    # 「EPUB 挤在一行的章节」。
    inline = _inline_chapter_spans(text)
    if len(inline) >= 2:
        inline = _renumber(_strip_toc(inline, {s.no: text[s.start:s.end] for s in inline}))
        return inline, "chapters"

    for _kind, pattern in CHAPTER_PATTERNS:
        matches = list(pattern.finditer(text))
        # 至少两个才算「有章节结构」——一个可能是误命中（比如正文里
        # 单独一行写着「第一章」当引文）。
        if len(matches) < 2:
            continue
        spans: list[ChapterSpan] = []
        for idx, m in enumerate(matches):
            start = m.start()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            title = m.group(0).strip()
            spans.append(
                ChapterSpan(no=idx + 1, title=title, start=start, end=end)
            )
        spans = _renumber(_strip_toc(spans, {s.no: text[s.start:s.end] for s in spans}))
        return spans, "chapters"

    # 没有任何章节标记 → 整个正文当一章
    return (
        [ChapterSpan(no=0, title="", start=0, end=len(text))],
        "flat",
    )


def _renumber(spans: list[ChapterSpan]) -> list[ChapterSpan]:
    """重新连续编号（剔除目录后编号会跳号）。"""
    return [
        ChapterSpan(
            no=idx + 1,
            title=span.title,
            start=span.start,
            end=span.end,
        )
        for idx, span in enumerate(spans)
    ]


def _paragraphs(text: str) -> list[tuple[int, str]]:
    """按空行切段，返回 ``(在原文中的偏移, 段落文本)``。

    偏移是**段落首字符**在原文中的位置——
    场景的 ``char_start`` 靠它算出来。
    """
    out: list[tuple[int, str]] = []
    cursor = 0
    for match in re.finditer(r"\n\s*\n", text):
        chunk = text[cursor : match.start()]
        stripped = chunk.strip()
        if stripped:
            out.append((cursor, stripped))
        cursor = match.end()
    tail = text[cursor:]
    stripped = tail.strip()
    if stripped:
        out.append((cursor, stripped))
    return out


def _strip_heading(paragraph: str) -> str:
    """去掉段落开头的章节标题。

    「第一章　对话」→ 「」
    「第一章　对话，然后他离开了。」→ 「然后他离开了。」
    """
    text = paragraph
    for _ in range(2):
        for _kind, pattern in CHAPTER_PATTERNS:
            m = pattern.match(text)
            if m:
                text = text[m.end() :].lstrip()
                break
        else:
            break
    return text


def _is_transition(paragraph: str) -> bool:
    """段首是时空跳转词吗？"""
    head = paragraph[:12]
    return any(head.startswith(word) for word in TIME_TRANSITIONS)


def _scene_id(material_id: str, seq: int) -> str:
    digest = hashlib.sha1(f"{material_id}:{seq}".encode("utf-8")).hexdigest()[:12]
    return f"sc_{digest}"


def segment_scenes(
    material_id: str,
    text: str,
    target_chars: int = SCENE_TARGET_CHARS,
    max_chars: int = SCENE_MAX_CHARS,
    min_chars: int = SCENE_MIN_CHARS,
) -> tuple[list[Scene], str]:
    """把正文切成场景。

    返回 ``(场景列表, 结构类型)``。
    场景带**全局单调的 seq**——那就是叙事顺序，
    「经历」维度靠它把事件排成时间线。
    """
    if not text or not text.strip():
        return [], "flat"

    spans, structure = _chapter_spans(text)
    scenes: list[Scene] = []
    seq = 0

    for span in spans:
        chapter_text = text[span.start : span.end]
        if not chapter_text.strip():
            continue
        base = span.start
        paragraphs = _paragraphs(chapter_text)

        buf: list[str] = []
        buf_start = base
        buf_len = 0
        first_para = True

        def flush() -> None:
            nonlocal buf, buf_len, buf_start, seq
            if not buf:
                return
            body = "\n".join(buf)
            scenes.append(
                Scene(
                    scene_id=_scene_id(material_id, seq),
                    material_id=material_id,
                    chapter_no=span.no,
                    chapter_title=span.title,
                    seq=seq,
                    char_start=buf_start,
                    char_end=buf_start + len(body),
                    text=body,
                )
            )
            seq += 1
            buf = []
            buf_len = 0

        for offset, paragraph in paragraphs:
            absolute = base + offset

            # 章节标题本身不是正文。
            # 不去掉的话它会变成一条「人物做了某事」的事件——
            # 看上去无害，但它污染了事件账本和引文逐字校验。
            if first_para:
                first_para = False
                stripped = _strip_heading(paragraph)
                if stripped != paragraph:
                    paragraph = stripped
                    if not paragraph.strip():
                        continue

            # 强分隔符：这里一定断
            if STRONG_SEPARATOR.match(paragraph):
                flush()
                buf_start = absolute + len(paragraph)
                continue

            # 超长段落：硬切
            if len(paragraph) > max_chars:
                flush()
                step = max(1, SCENE_HARD_STEP)
                overlap = SCENE_HARD_OVERLAP
                for i in range(0, len(paragraph), step):
                    piece = paragraph[i : i + step]
                    if not piece.strip():
                        continue
                    scenes.append(
                        Scene(
                            scene_id=_scene_id(material_id, seq),
                            material_id=material_id,
                            chapter_no=span.no,
                            chapter_title=span.title,
                            seq=seq,
                            char_start=absolute + i,
                            char_end=absolute + i + len(piece),
                            text=piece,
                        )
                    )
                    seq += 1
                buf_start = absolute + len(paragraph)
                continue

            # 弱分隔符：时空跳转，且当前缓冲已经够长
            if buf and _is_transition(paragraph) and buf_len >= min_chars:
                flush()
                buf_start = absolute

            if not buf:
                buf_start = absolute
                buf = [paragraph]
                buf_len = len(paragraph)
            else:
                buf.append(paragraph)
                buf_len += len(paragraph) + 1

            if buf_len >= target_chars:
                flush()
                buf_start = absolute + len(paragraph)

        flush()

    # 末尾可能留下一个很小的场景（章节尾部常常只有一句话）。
    # 它单独成场景没有归纳价值，并入前一个——
    # 但**只在同一章内合并**：跨章合并会丢掉章节归属，
    # 而「经历」这个维度恰恰靠章节顺序。
    if (
        len(scenes) >= 2
        and len(scenes[-1].text) < min_chars
        and scenes[-1].chapter_no == scenes[-2].chapter_no
    ):
        tail = scenes.pop()
        prev = scenes[-1]
        merged = prev.text + "\n" + tail.text
        scenes[-1] = Scene(
            scene_id=prev.scene_id,
            material_id=prev.material_id,
            chapter_no=prev.chapter_no,
            chapter_title=prev.chapter_title,
            seq=prev.seq,
            char_start=prev.char_start,
            char_end=tail.char_end,
            text=merged,
        )

    return scenes, structure
