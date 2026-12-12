"""增量补人物总纲：把分章内容汇总起来再总结一次。

用法：
    PYTHONPATH=src python3 scripts/synthesize_overview.py [character_id]

- 读库里已有的章级档案（故事线 + 转折点 + 已校验的逐字引文）；
- 重新跑一次纯规则聚合（不调模型）拿到维度结论；
- **一次**全书级模型调用生成人物总纲 + 行事主线；
- 落成 ``profile_overview`` / ``profile_throughline`` 事实，
  与全量链路同一套落库逻辑。

为什么要单独一个入口：已跑过全本扫描的库想在升级后补上
Stage Ⅳ 的总纲，重跑全流程代价大且不必要——章节全在 DB 里，
聚合是纯规则，缺的只有那一次模型调用。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from digital_person.app.real import build_real_application


def _profile_facts(app, character_id: str) -> dict:
    """总纲事实快照。"""
    facts = app.material_store.list_facts(character_id)
    overviews = [f for f in facts if f.category == "profile_overview"]
    lines = [f for f in facts if f.category == "profile_throughline"]
    return {
        "facts_total": len(facts),
        "overview_facts": len(overviews),
        "throughline_facts": len(lines),
        "overview_chars": sum(len(f.detail) for f in overviews),
        "throughlines_with_evidence": sum(1 for f in lines if f.evidence),
    }


async def main() -> None:
    character_id = sys.argv[1] if len(sys.argv) > 1 else "poirot_canon_v1"
    app, settings = build_real_application()
    assert settings is not None, "未探测到真实模型配置"
    print(f"模型：{settings.provider_name}/{settings.model}", flush=True)
    print(f"人物：{character_id}", flush=True)

    before = _profile_facts(app, character_id)
    print(f"\n补前：{before}", flush=True)

    report = await app.chapter_profile.synthesize_overview(character_id)

    after = _profile_facts(app, character_id)
    print(f"\n补后：{after}", flush=True)
    for mat in report.get("materials", []):
        print(
            f"  资料 {mat.get('material_id')}：{mat.get('status')}，"
            f"总纲 {mat.get('overview_chars', 0)} 字、"
            f"{mat.get('throughlines', 0)} 条主线",
            flush=True,
        )
        for err in (mat.get("errors") or [])[:3]:
            print(f"    ⚠ {err.get('kind', '')}：{err.get('error', '')[:120]}", flush=True)

    out = Path("/tmp/chapter_profiles") / f"{character_id}_overview.json"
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

    # 总纲正文直接打到屏幕——最重要的产物要能当场读。
    facts = app.material_store.list_facts(character_id)
    for f in facts:
        if f.category == "profile_overview":
            print(f"\n=== 人物总纲 ===\n{f.detail}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
