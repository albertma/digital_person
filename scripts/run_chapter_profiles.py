"""全本《东方快车谋杀案》章节优先提取（真实模型，断点可续）。

用法：
    PYTHONPATH=src python3 scripts/run_chapter_profiles.py [character_id]

- 走 MiniMax（或 .env 配置的任何真实模型）；
- 每章一次模型调用，已完成的章有 cache_key 缓存，重跑自动跳过；
- 结果（覆盖度 / 章级档案 / 归纳出的事实）落盘到 /tmp/chapter_profiles/。
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path

from digital_person.app.real import build_real_application

OUT_DIR = Path("/tmp/chapter_profiles")


def _print_progress(payload: dict) -> None:
    """把服务层的进度事件打到 stdout。"""
    event = payload.get("event", "?")
    if event == "scan.chapter_ok":
        print(f"  ✓ 第 {payload.get('chapter_no')} 章"
              f"（{payload.get('chapter_title', '')}）"
              f" 观察 {payload.get('observations')} 条", flush=True)
    elif event == "scan.chapter_cached":
        print(f"  · 第 {payload.get('chapter_no')} 章（缓存）", flush=True)
    elif event == "scan.failed":
        print(f"  ✗ 任务失败：{payload.get('error')}", flush=True)
    elif event == "scan.profile_synthesized":
        # Stage Ⅳ：全书级一次调用——成败都要可见
        if payload.get("cached"):
            print("  ◦ 人物总纲：缓存命中", flush=True)
        elif payload.get("status") in ("done", "partial"):
            print(f"  ◦ 人物总纲：{payload.get('overview_chars', 0)} 字、"
                  f"{payload.get('throughlines', 0)} 条行事主线", flush=True)
        else:
            err = (payload.get("errors") or [{}])[0]
            print(f"  ✗ 人物总纲未生成：{err.get('error', '')[:100]}", flush=True)


async def main() -> None:
    character_id = sys.argv[1] if len(sys.argv) > 1 else "poirot_canon_v1"
    app, settings = build_real_application()
    assert settings is not None, "未探测到真实模型配置"
    print(f"模型：{settings.provider_name}/{settings.model}", flush=True)
    print(f"人物：{character_id}", flush=True)

    OUT_DIR.mkdir(parents=True, exist_ok=True)

    service = app.chapter_profile
    started = time.time()
    # 自带 job_id → 能在跑的过程中订阅进度。
    # 长任务（32 章 × 2 次模型调用）没有进度输出，
    # 就只能盯着日志猜卡在哪一章。
    job_id = f"profile_{character_id}_{int(started)}"
    service.subscribe(job_id, _print_progress)
    job = await service.run(character_id, job_id=job_id)

    # 轮询进度——run() 是 await 到底的，这里其实直接拿结果；
    # 但中途打印进度没有意义了，改为结束后汇总。
    elapsed = time.time() - started

    print(f"\n状态：{job.status}（{elapsed:.0f}s）")
    if job.error:
        print(f"错误：{job.error}")

    cov = job.coverage
    if cov is not None:
        print(f"\n== 覆盖度 ==")
        print(f"  章节：{cov.chapters_profiled}/{cov.chapters_total} 抽取成功"
              f"（缓存 {cov.chapters_cached} 章，失败 {len(cov.failed_chapters)} 章）")
        print(f"  场景：人物出场 {cov.character_scenes}/{cov.total_scenes}")
        print(f"  观察项：{sum(cov.observation_counts.values())} 条"
              f" {dict(cov.observation_counts)}")
        if cov.chapters_missed:
            print(f"  缺章：{cov.chapters_missed}")
        for f in cov.failed_chapters:
            print(f"  失败章：第{f.get('chapter_no')}章 {f.get('error', '')[:100]}")
        for k in cov.empty_kinds:
            print(f"  空维度：{k.get('kind')}（{k.get('detail', '')[:60]}）")

    # 章级档案
    profiles = app.chapter_profile_store.list_profiles(character_id)
    print(f"\n== 章级档案：{len(profiles)} 章 ==")
    for p in profiles:
        line = f"  第{p.chapter_no:>2}章"
        if p.chapter_title:
            line += f"（{p.chapter_title[:10]}）"
        if p.story_line:
            line += f"：{p.story_line[:60]}"
        print(line)

    # 归纳落库的事实
    facts = app.material_store.list_facts(character_id)
    print(f"\n== 归纳事实（已落库供人物卡编译）：{len(facts)} 条 ==")
    by_cat: dict[str, int] = {}
    for f in facts:
        by_cat[f.category] = by_cat.get(f.category, 0) + 1
    for cat, n in sorted(by_cat.items()):
        print(f"  {cat}: {n}")

    # 落盘
    payload = {
        "model": f"{settings.provider_name}/{settings.model}",
        "character_id": character_id,
        "elapsed_s": round(elapsed, 1),
        "job": job.to_dict(),
        "profiles": [
            {**p.model_dump(mode="json"),
             "observations": [o.model_dump(mode="json") for o in p.observations]}
            for p in profiles
        ],
        "facts": [f.model_dump(mode="json") if hasattr(f, "model_dump") else dict(f)
                  for f in facts],
    }
    out = OUT_DIR / f"{character_id}_profiles.json"
    out.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n已写入 {out}（{out.stat().st_size // 1024} KB）")


if __name__ == "__main__":
    asyncio.run(main())
