"""端到端 Demo —— 使用真实模型与数据库里的人物卡。

演示三条链路：
  1. IS-01 蒸馏流水线：语料 → 人物卡草稿 → 评测 → 发布
  2. IS-02 单人互动：读者与福尔摩斯对话
  3. IS-03 故事演绎：福尔摩斯 × 波罗 在东方快车上共同破案

运行：  python -m digital_person.demo
"""

from __future__ import annotations

import asyncio

from digital_person.app.real import build_real_application
from digital_person.contracts.world import Scene, StorySpec


def _rule(title: str) -> None:
    print("\n" + "=" * 72)
    print(f"  {title}")
    print("=" * 72)


async def demo_distillation(app) -> str:
    _rule("IS-01 蒸馏流水线（语料 → 人物卡 → 评测 → 发布）")
    app.corpus.import_work(
        work="血字的研究",
        text=(
            "福尔摩斯把双手的十指相抵成尖塔状，深深地吸了一口气。"
            "“排除一切不可能之后，剩下的无论多么令人难以置信，也一定是真相。”"
            "我对他的观察力佩服得五体投地，而对我亲爱的华生那双过早发亮的眼睛，则不免暗暗担心。"
        ),
        author="柯南·道尔",
        license_note="公版",
    )
    result = await app.pipeline.run(
        work="血字的研究", character_name="福尔摩斯", author="柯南·道尔", auto_approve=True
    )
    card = result["card"]
    report = result.get("report")
    print(f"蒸馏出人物卡：{card.meta.name}（id={card.meta.character_id}）")
    print(f"性格摘要：{card.core_traits.summary}")
    print(f"口头禅：{'、'.join(card.expression_style.catchphrases) or '（无）'}")
    if report:
        print(f"评测：{report.summary()}")
        for note in report.notes:
            print(f"  · 建议：{note}")
    print(f"已发布到人物卡库，当前共 {len(app.cards.list_all())} 张卡")
    return card.meta.character_id


async def demo_chat(app, character_id: str) -> None:
    card = app.cards.require(character_id)
    _rule(f"IS-02 单人互动（读者 ↔ {card.meta.name}）")
    print("读者：你怎么从雪地上的痕迹看出凶手没有离开车厢？")
    output = await app.interaction.chat(
        character_id, "你怎么从雪地上的痕迹看出凶手没有离开车厢？"
    )
    print(f"\n福尔摩斯：{output.dialogue}")
    if output.inner_thought:
        print(f"（内心）{output.inner_thought}")
    if output.action:
        print(f"（行动）{output.action.type} → {output.action.target}")
    print(f"（情绪）{output.emotion}")


async def demo_story(app, character_ids: list[str]) -> None:
    names = " × ".join(app.cards.require(cid).meta.name for cid in character_ids)
    _rule(f"IS-03 故事演绎（{names} @ 东方快车）")
    spec = StorySpec(
        title="东方快车谋杀案 · 侦探双璧",
        goal="找出杀害美国富商雷切特的真凶",
        character_ids=character_ids,
        opening_scene=Scene(
            place="东方快车 · 餐车",
            time="午夜过后",
            weather="暴雪，列车因积雪停驶",
            present_characters=character_ids,
            description="列车停在被暴雪封锁的山道中。雷切特的尸体已从包厢被发现，"
            "而包厢门从内侧反锁，窗外雪地却没有任何脚印。",
        ),
        narrative_rules=[
            "尊重原作核心诡计，但允许因福尔摩斯介入而产生新走向",
            "两位侦探各用自己方法论，基于各自设定行动",
        ],
        allow_canon_deviation=True,
    )
    state = await app.story.create(spec)
    print(f"故事已创建：{state.story_id}｜目标：{state.story_goal}")
    print(f"初始节拍：{app.beats.current('default', 0).name}")

    for i in range(4):
        print(f"\n───── 第 {i + 1} 轮 ─────")
        state = await app.story.step(state.story_id)

    print("\n" + "-" * 72)
    print("  剧本回放")
    print("-" * 72)
    print(app.story.render(state.story_id))

    print("\n" + "-" * 72)
    print("  世界状态")
    print("-" * 72)
    print(f"场景：{state.scene.place}　{state.scene.time}")
    print(f"已确立事实：{state.fact_texts() or '（无）'}")
    print(f"线索：{[c.clue_id for c in state.clues] or '（无）'}")
    print(f"节拍进度：{state.beat_index}")

    ooc_events = [e for e in app.bus.history(state.story_id) if e.type.value == "ooc.flagged"]
    print(f"OOC 标记数：{len(ooc_events)}")
    print(f"LLM 调用次数：{app.gateway.usage}")


async def main() -> None:
    app, settings = build_real_application()
    print(f"模型：{settings.model}｜人物卡库：{len(app.cards.list_all())} 张")

    published_id = await demo_distillation(app)
    ids = [c.meta.character_id for c in app.cards.list_all()]
    if not ids:
        raise RuntimeError("人物卡库为空，无法继续 Demo")
    await demo_chat(app, published_id or ids[0])
    await demo_story(app, ids[:2] if len(ids) >= 2 else [ids[0]])

    _rule("完成")
    print("全链路跑通：IS-01 蒸馏 → IS-02 单人互动 → IS-03 故事演绎")
    print(f"LLM 累计成本估算：${sum(app.gateway.usage.values()):.4f}")


def run() -> None:
    """同步入口：供 console_scripts 使用（`digital-person-demo`）。"""
    asyncio.run(main())


if __name__ == "__main__":
    run()
