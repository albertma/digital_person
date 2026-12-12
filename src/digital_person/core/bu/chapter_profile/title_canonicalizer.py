"""Stage ③.5 标题规范化 —— 把「同一习惯的不同说法」归到同一规范标题。

## 为什么必须有这一步

跨章聚合的复现判据是「**同名标题**出现在几个不同章节」
（SQL ``COUNT(DISTINCT chapter_no)``，规则判定，见 profile_aggregator.py）。
但各章档案是**独立抽取**的——模型逐章自由措辞：

    第 3 章「先观察再判断」
    第 4 章「不贸然介入，先观察再定行动」
    第 5 章「对反常言行先存疑、不下结论」

这是同一个思考习惯的三种说法。字面不同，复现统计就永远数不到 2，
于是三类习惯（语言 / 思考 / 行为）**全部**落进弱区。

实测（全本《东方快车谋杀案》，glm-5.3，32 章 529 条观察）：
零个标题组复现 ≥2 章。Mock 之所以从未暴露这个问题，
是因为 mock 的标题每章都一样——稳定得不像真实模型。

## 设计边界（这是关键，别越界）

模型**只提议**「哪些标题是同义」，仅此而已：

- 不判定复现章数 —— 仍由聚合器用 SQL 数；
- 不删条目、不改证据 —— 观察项原样保留；
- 规范标题必须是输入标题之一 —— 代码校验，不接受模型自造新词；
- 每个标题至多归入一组 —— 代码校验；
- 校验不过的组**整组丢弃**，不影响其他组；
- 调用失败 → 恒等映射，聚合回到无规范化的行为，流程不中断。

默认实现见 :class:`TitleCanonicalizer`。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from digital_person.contracts.chapter_profile import KIND_LABELS
from digital_person.core.bu.chapter_profile.chapter_profile_base import (
    TitleCanonicalizerBase,
)
from digital_person.core.bu.chapter_profile.chapter_prompts import (
    CANONICALIZE_PROMPT,
    CANONICALIZE_SYSTEM,
)
from digital_person.core.fs.structured_output.structured_output_base import (
    StructuredOutputServiceBase,
)


class _SynonymGroup(BaseModel):
    """一组同义标题。"""

    canonical: str = Field(description="组内最能代表的标题（必须逐字复制自 members）")
    members: list[str] = Field(description="同义标题（必须逐字复制自输入清单）")


class _SynonymGroups(BaseModel):
    """全部同义组。"""

    groups: list[_SynonymGroup] = Field(default_factory=list)


class TitleCanonicalizer(TitleCanonicalizerBase):
    """Stage ③.5 主实现。"""

    def __init__(self, structured: StructuredOutputServiceBase) -> None:
        self.structured = structured
        #: 最近一次失败原因（观测用；不影响返回——失败即恒等映射）。
        self.last_error: str = ""

    async def canonicalize(self, kind: str, titles: list[str]) -> dict[str, str]:
        """把同义标题归组。

        返回 ``{原始标题: 规范标题}``，只包含**实际会被合并**的条目
        （恒等项不占位）。任何失败都返回空 dict——恒等是合法输出。
        """
        uniq = sorted({(t or "").strip() for t in titles if (t or "").strip()})
        if len(uniq) <= 1:
            return {}

        kind_label = KIND_LABELS.get(kind, kind)
        prompt = CANONICALIZE_PROMPT.format(
            kind_label=kind_label,
            titles="\n".join(f"{i}. {t}" for i, t in enumerate(uniq, 1)),
        )

        raw: _SynonymGroups | None = None
        self.last_error = ""
        try:
            raw = await self.structured.generate(
                _SynonymGroups,
                prompt=prompt,
                system=CANONICALIZE_SYSTEM,
                temperature=0.1,
                strict=True,
            )
        except Exception as exc:  # noqa: BLE001 —— 失败即恒等，不中断流程
            self.last_error = f"模型调用失败: {exc}"
            return {}

        mapping = self._validated_mapping(kind, uniq, raw)
        if mapping is None:
            return {}
        return mapping

    # ── 校验 ────────────────────────────────────
    @staticmethod
    def _validated_mapping(
        kind: str, uniq: list[str], raw: _SynonymGroups
    ) -> dict[str, str] | None:
        """把模型输出校验成 ``{标题: 规范标题}``。

        逐组校验，坏组丢弃、好组保留；全部坏掉返回空 dict。
        返回 ``None`` 仅在内部不变量被破坏时（实际不会发生）。
        """
        allowed = set(uniq)
        mapping: dict[str, str] = {}
        seen: set[str] = set()

        for group in raw.groups:
            members = [(m or "").strip() for m in group.members if (m or "").strip()]
            canonical = (group.canonical or "").strip()

            bad: str = ""
            if not members or not canonical:
                bad = "空组"
            elif canonical not in members:
                bad = "canonical 不在 members 里"
            elif not set(members) <= allowed:
                bad = "members 含输入清单之外的标题"
            elif len(set(members)) != len(members):
                bad = "members 内部重复"
            elif canonical in seen or any(m in seen for m in members):
                bad = "与其他组重叠"
            elif len(members) < 2:
                bad = "单条不成组（保持恒等即可）"

            if bad:
                # 记录但不中断：丢一组不影响其余组。
                # 规范化是「锦上添花」，绝不能因为它把流程搞挂。
                continue
            seen.update(members)
            for m in members:
                if m != canonical:
                    mapping[m] = canonical

        # 模型可能把整个清单归成一组（偷懒行为）——
        # 这种「全并」几乎必然是错的（六类观察不可能只有一条习惯），
        # 宁可全部作废，退回恒等。
        if len(seen) == len(allowed) and len(allowed) > 4 and len(raw.groups) == 1:
            return {}

        _ = kind  # kind 只用于日志/观测，这里保留参数形状
        return mapping
