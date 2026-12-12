"""增量补引文：只补缺引文的观察项，不重抽条目。

用法：
    PYTHONPATH=src python3 scripts/backfill_quotes.py [character_id]

- 读库里已有的章级档案，找出**没有引文**的观察项；
- 每章一次模型调用做「引文补抄」，结果过**同一套校验**
  （逐字 + 归属三态），不合格直接丢弃；
- 补完重跑聚合，事实重新落库；
- 打印补前/补后的证据覆盖率。

为什么要单独一个入口：全量重抽 32 章代价大，而且会把已经抽对的
措辞换掉。补抄只花「原文 + 条目标题」一次调用。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from digital_person.app.real import build_real_application


def _coverage(app, character_id: str) -> dict:
    """证据覆盖率快照。"""
    facts = app.material_store.list_facts(character_id)
    with_ev = sum(1 for f in facts if f.evidence)
    obs = app.chapter_profile_store.list_observations(character_id)
    obs_q = sum(1 for o in obs if (o.quote or "").strip())
    return {
        "facts": len(facts),
        "facts_with_evidence": with_ev,
        "observations": len(obs),
        "observations_with_quote": obs_q,
    }


async def main() -> None:
    character_id = sys.argv[1] if len(sys.argv) > 1 else "poirot_canon_v1"
    app, settings = build_real_application()
    assert settings is not None, "未探测到真实模型配置"
    print(f"模型：{settings.provider_name}/{settings.model}", flush=True)
    print(f"人物：{character_id}", flush=True)

    before = _coverage(app, character_id)
    print(f"\n补前：{before}", flush=True)

    def on_progress(payload: dict) -> None:
        if payload.get("event") == "scan.quotes_backfilled":
            print(
                f"  ✓ 第 {payload.get('chapter_no')} 章："
                f"补 {payload.get('filled')}/{payload.get('requested')} 条",
                flush=True,
            )

    report = await app.chapter_profile.backfill_quotes(
        character_id, emit=on_progress
    )

    after = _coverage(app, character_id)
    print(f"\n补后：{after}", flush=True)
    for err in report.get("model_errors", [])[:5]:
        print(f"  ⚠ 模型错误：{err.get('error', '')[:120]}", flush=True)
    print(f"补抄报告：{json.dumps(report, ensure_ascii=False)}", flush=True)

    out = Path("/tmp/chapter_profiles") / f"{character_id}_backfill.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(
            {"before": before, "after": after, "report": report},
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"已写入 {out}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
