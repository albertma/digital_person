"""真实模型全本演绎：东方快车谋杀案（按原作章节顺序）。

用法：
    PYTHONPATH=src python3 scripts/run_orient_express.py
"""

from __future__ import annotations

import asyncio
import sys

from digital_person.app.real import build_real_application
from digital_person.contracts.events import EventType
from digital_person.contracts.world import Scene, StorySpec


async def main() -> None:
    app, settings = build_real_application()
    print(f"模型：{settings.model}", flush=True)

    spec = StorySpec(
        title="东方快车谋杀案 · 双璧重演",
        goal="按原作顺序查明雷切特被害的真相",
        character_ids=["holmes_canon_v1", "poirot_canon_v1"],
        opening_scene=Scene(
            place="东方快车 · 餐车",
            time="晚餐后，暴雪渐起",
            weather="暴雪，列车因积雪停在温科夫齐附近",
            present_characters=["holmes_canon_v1", "poirot_canon_v1"],
            description=(
                "东方快车异常满员。雷切特——那个眼神阴鸷的美国富商——"
                "今晚曾向波洛递上求助的信，被拒绝了。此刻他已在包厢就寝。"
                "福尔摩斯因一桩委托同车而行，是这列车上的意外在场者。"
            ),
        ),
        narrative_rules=[
            "按原作《东方快车谋杀案》的案件顺序推进：雪困→命案→勘查→物证→问询→旧案→真相→裁量",
            "乘客（雷切特、列车员、女仆、各色旅人）由导演作为背景人物引入，不由两位主角扮演",
            "尊重原作核心诡计，但允许福尔摩斯的介入产生新的演绎与结论",
            "两位侦探各用自己方法论：福尔摩斯重物证演绎，波洛重心理与秩序",
        ],
        beat_template="orient_express",
    )
    state = await app.story.create(spec)
    total = app.beats.total("orient_express")
    print(f"章节模板：orient_express（{total} 章）", flush=True)

    for i in range(20):
        beat = app.beats.current("orient_express", state.beat_index)
        print(
            f"\n═══ 第 {i + 1} 轮 ｜ 当前章节：{beat.name if beat else '?'}"
            f"（{state.beat_index + 1}/{total}）═══",
            flush=True,
        )
        state = await app.story.step(state.story_id)
        for e in state.events_log[-10:]:
            t = e.get("type")
            if t == "character.spoke":
                print(f"  [{e['actor'][:7]}] {e['payload']['dialogue'][:70]}", flush=True)
            elif t == "clue.found":
                print(f"  [线索] {e['payload'].get('desc', '')[:60]}", flush=True)
            elif t == "fact.established":
                print(f"  [事实] {e['payload'].get('text', '')[:70]}", flush=True)
        ended = any(x.get("type") == EventType.STORY_ENDED.value for x in state.events_log)
        if ended:
            print("\n—— 全剧终 ——", flush=True)
            break

    script = app.story.render(state.story_id)
    out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/orient_express_script.md"
    with open(out, "w") as f:
        f.write(script)
    print(f"\n剧本已写入 {out}（{len(script)} 字符）", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
