"""引文补抄：给丢掉引文的观察项补一次**逐字**引文。

为什么需要这一层
----------------

事实层的证据完全来自观察项的引文。实测（v2 提示词，全本 32 章）：

- 观察项引文率 **59%**（314/529）；
- 聚合成事实后，**只有 64% 的事实带引文**。

也就是说，四成的结论用户**没法逐字核对**。这不是「抽错了」，
是「抽对了但没留下可验证的痕迹」——对一个人物档案系统来说，
不可验证的结论和没结论差别不大。

模型第一轮没给引文、或给了但没逐字过校验，条目本身会被保留
（标题、说明都在），只是引文被丢掉。补抄就是**回头补证据**，
而不是重抽条目。

两条硬规矩
----------

1. 补抄只做一件事：从原文里逐字摘抄。
2. 补抄的结果**过同一套校验**（逐字 + 归属三态）。
   不合格的引文直接丢弃——**绝不降低标准**。
   宁可留空，不留假引文。
"""

from __future__ import annotations

from digital_person.contracts.chapter_profile import (
    ChapterObservation,
    ObservationKind,
)
from digital_person.core.bu.chapter_profile.chapter_prompts import (
    QUOTE_RETRY_PROMPT,
    QUOTE_RETRY_SYSTEM,
)
from digital_person.core.bu.chapter_profile.observation_validator import (
    validate_observation,
)
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)


#: 模型常把待补行的前缀「kind｜」一起抄进 title ——
#: 对号时要去掉这个前缀（kind 集合是固定的，能安全识别）。
_KIND_PREFIXES = tuple(
    f"{k}{sep}"
    for k in (
        "trait",
        "speech_habit",
        "thinking_pattern",
        "behavior_habit",
        "value",
        "worldview",
        "life_philosophy",
        "strength",
        "weakness",
    )
    for sep in ("｜", "|")
)


def _strip_kind_prefix(title: str) -> str:
    """去掉模型多抄的「kind｜」前缀。"""
    t = title.strip()
    for prefix in _KIND_PREFIXES:
        if t.startswith(prefix):
            return t[len(prefix):].strip()
    return t


class QuoteBackfiller:
    """引文补抄器。"""

    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured
        self.errors: list[dict] = []

    async def backfill(
        self,
        name: str,
        chapter_text: str,
        aliases: list[str],
        observations: list[ChapterObservation],
    ) -> int:
        """给 ``observations`` 里缺引文的条目补引文。

        返回补成功的条数。已带引文的条目不动。
        """
        missing = [o for o in observations if not (o.quote or "").strip()]
        if not missing:
            return 0

        prompt = QUOTE_RETRY_PROMPT.format(
            name=name,
            items="\n".join(f"- {o.kind.value}｜{o.title}" for o in missing),
            chapter_text=chapter_text,
        )
        raw = await self._generate(prompt)
        if raw is None:
            return 0

        by_title: dict[str, str] = {}
        for item in raw:
            title = _strip_kind_prefix(item.title or "")
            quote = (item.quote or "").strip()
            if title and quote:
                by_title[title] = quote

        filled = 0
        for o in missing:
            quote = by_title.get(o.title)
            if not quote:
                continue
            checked = validate_observation(
                kind=o.kind,
                title=o.title,
                detail=o.detail,
                quote=quote,
                scene_id=o.scene_id,
                source=o.source,
                chapter_text=chapter_text,
                aliases=aliases,
            )
            if checked is None or not checked.quote:
                # 不合格 → 丢弃，条目保留但仍无引文
                continue
            o.quote = checked.quote
            o.strength = checked.strength
            filled += 1
        return filled

    async def _generate(self, prompt: str):
        """调模型拿补抄结果；失败返回 ``None``（不阻流程）。

        配额型 429（Token Plan / 分钟窗口）在网关层是**快速失败**，
        但补抄很便宜——隔一会儿重试一次值得。
        """
        import asyncio

        from digital_person.core.bu.chapter_profile.chapter_profiler import (
            _QuoteBackfill,
        )

        for attempt in range(2):
            try:
                raw = await self.structured.generate(
                    _QuoteBackfill,
                    prompt=prompt,
                    system=QUOTE_RETRY_SYSTEM,
                    temperature=0.1,
                    strict=False,
                )
                return raw.items or []
            except Exception as exc:  # noqa: BLE001 —— 补抄失败不阻主线
                self.errors.append(
                    {"attempt": attempt, "error": f"{type(exc).__name__}: {exc}"}
                )
                if attempt == 0:
                    # 立刻重试只会再撞一次同样的限流——隔 20s
                    await asyncio.sleep(20)
        return None
