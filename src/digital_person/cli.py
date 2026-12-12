"""命令行入口 —— 与真实人物对话 / 运行故事。

用法：
    digital-person chat  --character holmes_canon_v1
    digital-person story --characters holmes_canon_v1,poirot_canon_v1 --steps 4
    digital-person cards
    digital-person distill --work 血字的研究 --character 福尔摩斯
    digital-person eval   --character holmes_canon_v1

模型配置（优先级：命令行 > 环境变量）：
    --model / --base-url / --api-key
    或 DEEPSEEK_API_KEY / ANTHROPIC_API_KEY / OPENAI_API_KEY / LLM_API_KEY
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys

from digital_person.app.fixtures import ALL_CARDS
from digital_person.app.real import build_benchmark_runner, build_real_application
from digital_person.contracts.world import Scene, StorySpec
from digital_person.eval.benchmarks import build_benchmark
from digital_person.eval.comparator import compare


def _banner(text: str) -> None:
    print("\n" + "─" * 72)
    print(text)
    print("─" * 72)


#: CLI 默认标题/目标——用 `--scenario` 时若用户未显式覆盖，则采用案卷自带的设定。
DEFAULT_TITLE = "东方快车谋杀案 · 侦探双璧"
DEFAULT_GOAL = "找出杀害美国富商雷切特的真凶"


async def cmd_chat(args) -> None:
    app, settings = build_real_application(args.model, args.base_url, args.api_key)
    print(f"模型：{settings.model if settings else 'Mock（离线）'}")
    _banner(f"与 {args.character} 对话（输入 exit 退出）")

    while True:
        try:
            message = input("\n你 > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        # 退出指令：支持 exit / quit / q 及其斜杠写法
        if not message or message.lower().lstrip("/").strip() in {"exit", "quit", "q"}:
            break
        try:
            output = await app.interaction.chat(args.character, message)
        except Exception as exc:  # noqa: BLE001
            print(f"（出错：{exc}）")
            continue
        print(f"\n{args.character} > {output.dialogue}")
        if args.show_thought and output.inner_thought:
            print(f"（内心）{output.inner_thought}")
        if output.action:
            print(f"（行动）{output.action.type} → {output.action.target}")
        if output.emotion:
            print(f"（情绪）{output.emotion}")


async def cmd_story(args) -> None:
    app, settings = build_real_application(args.model, args.base_url, args.api_key)
    print(f"模型：{settings.model if settings else 'Mock（离线）'}")

    character_ids = [c.strip() for c in args.characters.split(",") if c.strip()]

    # 引导流程第 2 步：--scenario 直接选用内置案卷（自带章节骨架与叙事规则）
    if args.scenario:
        scenario = app.catalog.get(args.scenario)
        if scenario is None:
            print(f"（出错）故事背景不存在：{args.scenario}")
            print("可选：" + "、".join(s["scenario_id"] for s in app.catalog.list_all()))
            return
        spec = StorySpec(
            title=args.title if args.title != DEFAULT_TITLE else scenario["title"],
            goal=args.goal if args.goal != DEFAULT_GOAL else scenario["goal"],
            character_ids=character_ids,
            opening_scene=Scene(
                place=scenario["place"],
                time=scenario["time"],
                weather=scenario["weather"],
                description=scenario["description"],
                present_characters=list(character_ids),
            ),
            narrative_rules=list(scenario["narrative_rules"]),
            beat_template=scenario["beat_template"],
            scenario_id=scenario["scenario_id"],
            evidence_policy=scenario["evidence_policy"],
        )
        state = await app.story.create(spec)
        _banner(f"{state.title}｜{state.story_id}")
        total = app.beats.total(state.beat_template)
        print(f"故事背景：{scenario['title']}（{scenario['scenario_id']}）")
        print(f"章节模板：{state.beat_template}（{total} 章）")
        print(f"线索政策：{'公平线索（细节对所有人等同）' if state.evidence_policy == 'shared' else '私有线索'}")
        for i in range(args.steps):
            result = await app.story.advance_to_next_chapter(state.story_id, max_turns=8)
            state = app.world.require(state.story_id)
            chapters = result["chapters"]
            cur = next((c for c in chapters if c["status"] == "current"), None)
            print(
                f"\n───── 第 {i + 1} 段 → {cur['name'] if cur else '（已完结）'} "
                f"（{result['turns']} 轮）─────"
            )
            for panel in result["panels"]:
                print(f"  · {panel['name']}｜{panel['methodology'][:40]}…")
                if panel.get("last_line"):
                    print(f"    「{panel['last_line']}」")
            if _story_ended(state):
                print("\n—— 全剧终 ——")
                break
        _banner("剧本（分章节）")
        print(app.story.render(state.story_id))
        return

    is_orient = args.template == "orient_express"
    if is_orient:
        spec = StorySpec(
            title=args.title,
            goal=args.goal,
            character_ids=character_ids,
            opening_scene=Scene(
                place=args.place,
                time="晚餐后，暴雪渐起",
                weather="暴雪，列车因积雪停在温科夫齐附近",
                present_characters=list(character_ids),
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
    else:
        spec = StorySpec(
            title=args.title,
            goal=args.goal,
            character_ids=character_ids,
            opening_scene=Scene(
                place=args.place,
                time="午夜过后",
                weather="暴雪，列车因积雪停驶",
                present_characters=list(character_ids),
                description=(
                    "列车停在被暴雪封锁的山道中。雷切特的尸体已从包厢被发现，"
                    "而包厢门从内侧反锁，窗外雪地却没有任何脚印。"
                ),
            ),
            narrative_rules=[
                "尊重原作核心诡计，但允许因外来侦探介入而产生新走向",
                "两位侦探各用自己方法论，基于各自设定行动",
            ],
        )
    state = await app.story.create(spec)
    _banner(f"{args.title}｜{state.story_id}")
    total = app.beats.total(state.beat_template)
    print(f"章节模板：{state.beat_template}（{total} 章）")

    for i in range(args.steps):
        print(f"\n───── 第 {i + 1} 轮（当前：第 {state.beat_index + 1}/{total} 章）─────")
        state = await app.story.step(state.story_id)
        if _story_ended(state):
            print("\n—— 全剧终 ——")
            break

    _banner("剧本（分章节）" if is_orient else "剧本")
    print(app.story.render(state.story_id))

    _banner("世界状态")
    print(f"场景：{state.scene.place}　{state.scene.time}")
    print(f"事实：{state.fact_texts() or '（无）'}")
    print(f"线索：{[c.clue_id for c in state.clues] or '（无）'}")
    print(f"节拍：{state.beat_index}")


def _story_ended(state) -> bool:
    from digital_person.contracts.events import EventType

    return any(
        e.get("type") == EventType.STORY_ENDED.value for e in state.events_log
    )
    ooc = [e for e in app.bus.history(state.story_id) if e.type.value == "ooc.flagged"]
    print(f"OOC 标记：{len(ooc)}")
    for e in ooc[:5]:
        print(f"  · {e.actor}: {e.payload.get('reason')}")
    print(f"模型用量：{app.gateway.usage}")


async def cmd_distill(args) -> None:
    app, settings = build_real_application(args.model, args.base_url, args.api_key)
    print(f"模型：{settings.model if settings else 'Mock（离线）'}")
    app.corpus.import_work(
        work=args.work,
        text=args.text,
        author=args.author,
        license_note="用户提供",
    )
    result = await app.pipeline.run(
        work=args.work,
        character_name=args.character,
        author=args.author,
        auto_approve=not args.manual_review,
    )
    card = result["card"]
    _banner(f"蒸馏结果：{card.meta.name}")
    print(f"性格：{card.core_traits.summary}")
    print(f"思维：{card.intellect.reasoning_style}")
    print(f"知识边界：{card.knowledge.notable_ignorance}")
    print(f"口头禅：{card.expression_style.catchphrases}")
    print(f"硬约束：{card.hard_constraints}")
    report = result.get("report")
    if report:
        print(f"\n评测：{report.summary()}")
        for note in report.notes:
            print(f"  · {note}")
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(card.model_dump_json(indent=2))
        print(f"\n已写入 {args.output}")


def cmd_cards(args) -> None:
    for card in ALL_CARDS:
        _banner(f"{card.meta.name}（{card.meta.character_id}）")
        print(f"性格：{card.core_traits.summary}")
        print(f"思维：{card.intellect.reasoning_style}")
        print(f"知识：{'、'.join(d.name for d in card.knowledge.domains)}")
        print(f"边界：{'、'.join(card.knowledge.notable_ignorance)}")
        print(f"口头禅：{'、'.join(card.expression_style.catchphrases)}")
        print(f"微动作：{'、'.join(card.behavior_style.micro_actions)}")
        print(f"证据覆盖率：{card.evidence_coverage():.0%}")


async def cmd_eval(args) -> None:
    app, settings = build_real_application(args.model, args.base_url, args.api_key)
    for card in app.cards.list_all():
        app.distillation.build_knowledge_index(card)
    card = app.cards.require(args.character)
    report = app.evaluation.static_eval(card)
    _banner(f"静态评测：{card.meta.name}")
    print(report.summary())
    for dim in report.unknown_dimensions:
        print(f"  · 薄弱维度：{dim}")
    for note in report.notes:
        print(f"  · 建议：{note}")


async def cmd_benchmark(args) -> None:
    """人物保真度评测（可选对照组对比）。"""
    offline = args.offline
    if offline:
        from digital_person.app.container import build_application
        from digital_person.app.real import seed_cards

        app = build_application()
        # 离线评测同样需要人物卡（用例从人物卡自动派生）
        seed_cards(app)
        settings = None
    else:
        app, settings = build_real_application(args.model, args.base_url, args.api_key)

    character_id = args.character
    card = app.cards.require(character_id)
    cases = build_benchmark(card)
    model_name = settings.model if settings else "mock"

    runner = build_benchmark_runner(app, offline=offline, model=model_name, mode="card")
    print(f"评测对象：{card.meta.name}　用例数：{len(cases)}　模型：{model_name}")
    report = await runner.run(card, cases, repeat=args.repeat)
    print(report.render())

    if args.baseline or args.compare:
        base_runner = build_benchmark_runner(
            app, offline=offline, model=model_name, mode="baseline"
        )
        usable = [c for c in cases if c.baseline_comparable]
        print(f"\n正在跑对照组（裸 LLM，{len(usable)} 条可比用例 × {args.repeat} 次）…")
        baseline_report = await base_runner.run(card, usable, repeat=args.repeat)
        print(baseline_report.render())

        comparison = compare(report, baseline_report)
        print()
        print(comparison.render())
        if args.output:
            with open(args.output, "w", encoding="utf-8") as fh:
                fh.write(comparison.render())
            print(f"\n已写入 {args.output}")

    if args.output and not (args.baseline or args.compare):
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(report.render())
        print(f"\n已写入 {args.output}")

    if args.json:
        import json as _json

        with open(args.json, "w", encoding="utf-8") as fh:
            _json.dump(
                {
                    "character_id": report.character_id,
                    "model": report.model,
                    "mode": report.mode,
                    "offline": report.offline,
                    "metrics": report.metrics,
                    "results": [
                        {
                            "case_id": r.case_id,
                            "category": r.category,
                            "verdict": r.verdict,
                            "metrics": r.metrics,
                            "output": r.output,
                        }
                        for r in report.results
                    ],
                    "notes": report.notes,
                },
                fh,
                ensure_ascii=False,
                indent=2,
            )
        print(f"已写入 {args.json}")


async def cmd_materials(args) -> None:
    """资料管理：上传书籍 / 列表 / 详情 / 删除。"""
    from digital_person.app.real import build_real_application

    app, settings = build_real_application(
        model=args.model, base_url=args.base_url, api_key=args.api_key
    )
    if settings:
        print(f"模型：{settings.model}")
    else:
        print("模型：Mock（未检测到 API Key，离线模式）")
    print(f"资料库：{app.rag_store.db_path}")
    print("─" * 72)

    action = args.action

    if action == "list":
        rows = app.material_service.list_materials()
        if not rows:
            print("资料库为空。用 `materials upload` 上传一本书。")
            return
        for r in rows:
            print(f"{r['title']}（{r['material_id']}）")
            print(
                f"    类型：{r['category_label']}    作者：{r['author'] or '—'}"
                f"    字数：{r['word_count']}    分块：{r['chunk_count']}"
            )
            print(f"    状态：{r['status']}    关联人物：{'、'.join(r['character_ids']) or '—'}")
        return

    if action == "upload":
        content = args.text or ""
        file_bytes: bytes | None = None
        file_name: str | None = None
        if args.file:
            file_name = os.path.basename(args.file)
            with open(args.file, "rb") as fh:
                file_bytes = fh.read()
        if not content and not file_bytes:
            print("需要 --text 或 --file 提供内容", file=sys.stderr)
            raise SystemExit(2)
        title = args.title or (os.path.splitext(file_name or "")[0] if file_name else "")
        if not title:
            print("需要 --title 指定标题", file=sys.stderr)
            raise SystemExit(2)
        row = app.material_service.upload(
            title=title,
            content=content,
            author=args.author,
            category=args.category,
            year=args.year,
            file_name=file_name,
            file_bytes=file_bytes,
            character_ids=[c for c in (args.character or []) if c],
        )
        print(f"已入库：《{row['title']}》（{row['material_id']}）")
        print(f"    字数：{row['word_count']}    分块：{row['chunk_count']}    状态：{row['status']}")
        return

    if not args.target:
        print("需要资料 id", file=sys.stderr)
        raise SystemExit(2)

    if action == "detail":
        try:
            row = app.material_service.detail(args.target)
        except KeyError as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(2) from exc
        print(f"{row['title']}（{row['material_id']}）")
        print(f"    作者：{row['author'] or '—'}    类型：{row['category_label']}")
        print(f"    字数：{row['word_count']}    分块：{row['chunk_count']}")
        print(f"    关联人物：{'、'.join(row['character_ids']) or '—'}")
        print("─" * 72)
        print(row.get("preview") or "（无正文）")
        return

    if action == "delete":
        ok = app.material_service.delete_material(args.target)
        if not ok:
            print(f"资料不存在：{args.target}", file=sys.stderr)
            raise SystemExit(2)
        print(f"已删除：{args.target}")
        return


async def cmd_library(args) -> None:
    """人物库：列出 / 添加人物 / 添加作品 / RAG 抽取 / 发布。"""
    from digital_person.app.real import build_real_application

    app, settings = build_real_application(
        model=args.model, base_url=args.base_url, api_key=args.api_key
    )
    if settings:
        print(f"模型：{settings.model}")
    else:
        print("模型：Mock（未检测到 API Key，离线模式）")
    print(f"人物库：{app.rag_store.db_path}")
    print("─" * 72)

    action = args.action
    # 位置参数优先：add 用它当人物名，其余动作用它当人物 id
    target = getattr(args, "target", None)
    if action == "add":
        name = target or args.name
        if not name:
            print("需要人物名称", file=sys.stderr)
            raise SystemExit(2)
        args.name = name
    else:
        args.character_id = target or args.character_id

    if action == "list":
        rows = app.ingestion.list_characters()
        if not rows:
            print("人物库为空。")
            return
        for r in rows:
            works = "、".join(r["source_works"]) or "—"
            print(f"{r['name']}（{r['character_id']}）")
            print(f"    角色：{r['role'] or '—'}    国家：{r['nation'] or '—'}    状态：{r['status']}")
            print(f"    来自作品：{works}")
        return

    if action == "add":
        entry = app.library.create_character(
            name=args.name,
            role=args.role,
            nation=args.nation,
            author=args.author,
            aliases=[a for a in (args.alias or []) if a],
            character_id=args.character_id,
        )
        print(f"已创建：{entry.character_id}（{entry.name}）")
        return

    if action in (
        "work",
        "extract",
        "extract-library",
        "publish",
        "delete",
        "merge",
        "merge-preview",
        "save-extracted",
    ):
        try:
            args.character_id = app.ingestion.resolve_character(args.character_id)
        except KeyError as exc:
            print(str(exc), file=sys.stderr)
            raise SystemExit(2) from exc

    if action == "work":
        content = args.text or ""
        if args.file:
            with open(args.file, encoding="utf-8") as fh:
                content = fh.read()
        if not content:
            print("需要 --text 或 --file 提供作品正文", file=sys.stderr)
            raise SystemExit(2)
        work = app.ingestion.add_work(
            character_id=args.character_id,
            title=args.title,
            content=content,
            author=args.author,
            year=args.year,
        )
        print(f"已入库：《{work['title']}》，切出 {work['chunk_count']} 个检索片段")
        return

    if action == "extract":
        res = await app.ingestion.extract(args.character_id, top_k=args.top_k)
        print(f"抽取完成：{res['extracted']} 条")
        for f in res["facts"]:
            ev = f["evidence"][0]["quote"] if f["evidence"] else ""
            print(f"  [{f['category_label']}] {f['title']}")
            if ev:
                print(f"      证据：「{ev[:60]}」")
        return

    if action == "extract-library":
        cats = args.category or None
        res = await app.ingestion.extract_from_library(
            args.character_id,
            categories=cats,
            top_k=args.top_k,
            replace=bool(getattr(args, "replace", False)),
        )
        if getattr(args, "replace", False):
            print("（已清空资料库通道的旧抽取结果）")
        print(f"从资料库提取完成：{res['extracted']} 条")
        # 分维度说明：0 条到底是「没材料」还是「证据不达标」
        for key, info in (res.get("dimension_report") or {}).items():
            if info["kept"] == 0:
                print(f"  · {info['label']}：0 条 —— {info['reason']}")
        for f in res["facts"]:
            ev = f["evidence"][0]["quote"] if f["evidence"] else ""
            src = f["evidence"][0]["source"] if f["evidence"] else ""
            # 出处里可能已经带了书名号，别再套一层
            src = src.strip()
            if src and not src.startswith("《"):
                src = f"《{src}》"
            print(f"  [{f['category_label']}] {f['title']}")
            if f["category"] == "story_synopsis":
                # 梗概是正文，直接打出来
                print(f"      {f['detail']}")
            elif ev:
                print(f"      证据：「{ev[:60]}」{f'  ——{src}' if src else ''}")
        return

    if action == "publish":
        card = app.ingestion.publish(args.character_id)
        print(f"已发布为人物卡：{card['meta']['character_id']}（{card['meta']['name']}）")
        return

    if action == "merge-preview":
        res = await app.ingestion.merge_preview(args.character_id)
        _print_merge_preview(res)
        return

    if action == "merge":
        res = await app.ingestion.merge_preview(args.character_id)
        _print_merge_preview(res)
        if not res["dimensions"]:
            print("没有变化，未写入")
            return
        applied = await app.ingestion.merge_apply(args.character_id)
        print(
            f"已合并写入人物卡：{applied['version_before']} → {applied['version_after']}"
        )
        return

    if action == "delete":
        ok = app.ingestion.delete_character(args.character_id)
        print("已删除" if ok else "人物不存在")
        return

    if action == "save-extracted":
        # 把库里已有的抽取事实**原样**写进人物卡（不调模型）。
        # 人工改内容在页面上做；这里是无编辑直存。
        detail = app.ingestion.detail(args.character_id)
        items = [
            {
                "category": f["category"],
                "title": f["title"],
                "detail": f["detail"],
                "evidence": f["evidence"],
                "material_id": f.get("material_id"),
            }
            for f in detail.get("facts", [])
            if f.get("category") != "story_synopsis"
        ]
        if not items:
            print("没有可保存的抽取结果", file=sys.stderr)
            raise SystemExit(2)
        res = app.ingestion.save_extracted(args.character_id, items)
        print(
            f"已保存 {res['saved']} 条到人物卡："
            f"{res['version_before'] or '—'} → {res['version_after']}"
        )
        for g in res["saved_dimensions"]:
            names = "、".join(i["name"] for i in g["items"]) or "（空）"
            print(f"  [{g['label']}] {names}")
        return

    if action == "scan":
        # 深度扫描：通读全书 → 事件账本 → 分维度归纳。
        # 后台任务 + SSE 在 Web 端；CLI 是同步等它跑完。
        job = await app.scan.run(args.character_id)
        if job.status == "failed":
            print(f"扫描失败：{job.error}", file=sys.stderr)
            raise SystemExit(1)
        cov = job.coverage
        if cov:
            print(
                f"扫描完成：场景 {cov.total_scenes}（人物出场 {cov.character_scenes}，"
                f"实际扫描 {cov.scanned_scenes}）"
            )
            print(
                f"章节覆盖：{cov.chapters_covered}/{cov.chapters_total}"
                f"（{cov.structure}）"
            )
            # 章级摘要：归纳的输入。它没做出来，后面所有结论都可疑。
            if cov.chapters_total:
                print(
                    f"  章级摘要：{cov.chapters_digested}/{cov.chapters_total} 章"
                )
            if cov.digest_failures:
                # 「这一章该人物没出场」不是失败——
                # 混在一起报，用户会以为扫描漏读了。
                failed = [
                    f for f in cov.digest_failures
                    if f.get("kind") != "no_events"
                ]
                skipped = [
                    f for f in cov.digest_failures
                    if f.get("kind") == "no_events"
                ]
                if failed:
                    print("  章级摘要失败的章：")
                    for f in failed[:5]:
                        print(f"    第{f.get('chapter_no')}章：{f.get('error')}")
                if skipped:
                    print(f"  该人物未出场的章（跳过摘要）：{len(skipped)} 章")
            for key, count in sorted(cov.dimension_counts.items()):
                print(f"  {key}：{count} 条")
            if cov.failed_dimensions:
                print("  归纳失败的维度：")
                for f in cov.failed_dimensions:
                    print(f"    {f['dimension']}：{f['error']}")
            # 「0 条」的三种形态必须分开：
            #   调用挂了（failed）/ 书里真没有（empty）/ 内容被合并到另一维度（merged）。
            # 第三种最容易被误读成「这个人物没有这一面」——
            # 实际是它讲的话与另一维度重复，被归到那边去了。
            if cov.empty_dimensions:
                print("  本书里没有相应事件的维度：")
                for f in cov.empty_dimensions:
                    print(f"    {f['dimension']}：{f['error']}")
            if cov.merged_dimensions:
                print("  内容与另一维度重复、已合并过去的维度：")
                for f in cov.merged_dimensions:
                    print(f"    {f['dimension']}：{f['error']}")
            if cov.weak_items:
                print(f"  证据薄弱（未计入正式结论）：{len(cov.weak_items)} 条")
                for w in cov.weak_items[:5]:
                    print(f"    [{w['dimension']}] {w['title']} —— {w['reason']}")
            # 人物总纲（阶段 ④.5）：状态必须可见——
            # 总纲失败不影响维度结论，但用户要知道它没生成。
            if cov.profile_status and cov.profile_status != "not_run":
                mark = {
                    "done": "已生成",
                    "skipped": "素材不足，已跳过",
                    "failed": "生成失败",
                }.get(cov.profile_status, cov.profile_status)
                print(f"  人物总纲：{mark}")
                if cov.profile_error:
                    print(f"    {cov.profile_error}")
        events = app.scan_store.list_events(args.character_id)
        print(f"事件账本：{len(events)} 条")
        for f in app.material_store.list_facts(
            args.character_id, source_kind="scan"
        ):
            print(f"  [{f.category}] {f.title}")
            if f.detail:
                print(f"      {f.detail[:100]}")
        return

    if action == "scan-clear":
        removed = app.scan.clear(args.character_id)
        print(f"已清空扫描结果：{removed} 条事件")
        return

    raise SystemExit(f"未知动作: {action}")


def _print_merge_preview(res: dict) -> None:
    """打印「修改前 / 修改后」对比。"""
    print(f"参与合并的抽取事实：{res['pending_facts']} 条")
    if not res["dimensions"]:
        print("内容没有变化")
        return
    for d in res["dimensions"]:
        print(f"\n【{d['group']}】")
        print(f"  修改前（{len(d['before'])} 条）：")
        for t in d["before"]:
            print(f"    - {t}")
        print(f"  修改后（{len(d['after'])} 条）：")
        for t in d["after"]:
            mark = " "
            key = t.split("：", 1)[0].strip() if "：" in t else t
            if key in (d.get("added") or []):
                mark = "+"
            elif key in (d.get("modified") or []):
                mark = "~"
            print(f"    {mark} {t}")


def cmd_ui(args) -> None:
    """启动 Web 客户端。

    自动探测真实模型：环境变量里有 Key 就用真实模型，没有则回退到 Mock，
    保证离线也能完整演示。
    """
    from digital_person.app.real import build_real_application
    from digital_person.web.server import run_server

    # 预检：前端资源是否随包分发完整
    from digital_person.web.server import missing_assets

    missing = missing_assets()
    if missing:
        print(
            f"前端资源缺失：{', '.join(missing)}\n"
            "通常是因为安装时未包含 package-data。\n"
            "  修复：pip install --force-reinstall --no-cache-dir digital-person\n"
            "  或从源码安装：pip install -e '.[dev]'",
            file=sys.stderr,
        )
        raise SystemExit(2)

    application, settings = build_real_application(
        model=args.model, base_url=args.base_url, api_key=args.api_key
    )
    api_key = args.web_api_key or os.getenv("DIGITAL_PERSON_API_KEY", "dev-key")

    print("─" * 64)
    print("  数字人物 · Web 客户端")
    print("─" * 64)
    if settings:
        print(f"  模型：{settings.model}（{settings.provider_name}）")
    else:
        print("  模型：Mock（未检测到 API Key，离线模式）")
    print(f"  地址：http://{args.host}:{args.port}")
    print(f"  客户端 Key：{api_key}")
    print("─" * 64)

    run_server(host=args.host, port=args.port, application=application, api_key=api_key)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="digital-person", description="文学人物数字复活系统")
    parser.add_argument("--model", help="模型名，如 deepseek-chat / claude-sonnet-4-5")
    parser.add_argument("--base-url", help="API Base URL")
    parser.add_argument("--api-key", help="API Key（默认读环境变量）")

    sub = parser.add_subparsers(dest="command", required=True)

    p_chat = sub.add_parser("chat", help="与单个人物对话")
    p_chat.add_argument("--character", default="holmes_canon_v1")
    p_chat.add_argument("--no-thought", dest="show_thought", action="store_false")
    p_chat.set_defaults(func=lambda a: cmd_chat(a))

    p_story = sub.add_parser("story", help="运行多人物故事演绎")
    p_story.add_argument("--characters", default="holmes_canon_v1,poirot_canon_v1")
    p_story.add_argument("--title", default=DEFAULT_TITLE)
    p_story.add_argument("--goal", default=DEFAULT_GOAL)
    p_story.add_argument("--place", default="东方快车 · 餐车")
    p_story.add_argument("--steps", type=int, default=4)
    p_story.add_argument(
        "--scenario",
        help="选用内置故事背景（如 orient_express_murder）：自带章节骨架、叙事规则与公平线索",
    )
    p_story.add_argument(
        "--template",
        default="default",
        choices=["default", "orient_express"],
        help="剧情骨架：orient_express 按原作章节顺序（楔子→命案→…→尾声）分章演绎",
    )
    p_story.set_defaults(func=lambda a: cmd_story(a))

    p_dis = sub.add_parser("distill", help="从原文蒸馏人物卡")
    p_dis.add_argument("--work", required=True)
    p_dis.add_argument("--character", required=True)
    p_dis.add_argument("--author")
    p_dis.add_argument("--text", required=True, help="原文内容")
    p_dis.add_argument("--output", help="导出 JSON 路径")
    p_dis.add_argument("--manual-review", action="store_true", help="在审核节点暂停")
    p_dis.set_defaults(func=lambda a: cmd_distill(a))

    p_cards = sub.add_parser("cards", help="浏览示例人物卡")
    p_cards.set_defaults(func=lambda a: cmd_cards(a))

    p_eval = sub.add_parser("eval", help="评测人物卡完备度")
    p_eval.add_argument("--character", default="holmes_canon_v1")
    p_eval.set_defaults(func=lambda a: cmd_eval(a))

    p_bench = sub.add_parser("benchmark", help="人物保真度评测（风格/边界/忠实度/盲测）")
    p_bench.add_argument("--character", default="holmes_canon_v1")
    p_bench.add_argument("--offline", action="store_true", help="用 Mock 模型跑，不消耗额度")
    p_bench.add_argument("--baseline", action="store_true", help="额外跑对照组（裸 LLM）")
    p_bench.add_argument("--compare", action="store_true", help="跑正式 + 对照并输出增量对比")
    p_bench.add_argument("--repeat", type=int, default=1, help="每个用例运行次数（取均值，消除采样波动）")
    p_bench.add_argument("--output", help="导出报告文本")
    p_bench.add_argument("--json", help="导出 JSON 结果")
    p_bench.set_defaults(func=lambda a: cmd_benchmark(a))

    p_lib = sub.add_parser("library", help="人物库：添加人物 / 作品 / RAG 抽取")
    p_lib.add_argument(
        "action",
        choices=[
            "list",
            "add",
            "work",
            "extract",
            "extract-library",
            "publish",
            "delete",
            "merge-preview",
            "merge",
            "save-extracted",
            "scan",
            "scan-clear",
        ],
        help=(
            "list=列出人物；add=添加人物；work=添加作品；extract=RAG 抽取；"
            "extract-library=从整个资料库提取；publish=发布；delete=删除；"
            "merge-preview=预览合并到人物卡；merge=预览并写入人物卡；"
            "save-extracted=把抽取结果直存到人物卡（不调模型）；"
            "scan=深度扫描（通读全书→事件账本→分维度归纳）；"
            "scan-clear=清空扫描结果"
        ),
    )
    p_lib.add_argument(
        "target",
        nargs="?",
        help=(
            "人物名称（add）或人物 id"
            "（work/extract/extract-library/publish/delete/merge-preview/merge）"
        ),
    )
    p_lib.add_argument("--name", help="人物名称（add）")
    p_lib.add_argument("--role", help="角色（add）")
    p_lib.add_argument("--nation", help="国家 / 地域（add）")
    p_lib.add_argument("--author", help="作者")
    p_lib.add_argument("--alias", action="append", help="别名（可重复）")
    p_lib.add_argument(
        "--character-id",
        help="人物 id（add / work / extract / publish / delete / merge）",
    )
    p_lib.add_argument("--title", help="作品标题（work）")
    p_lib.add_argument("--year", help="作品年代（work）")
    p_lib.add_argument("--text", help="作品正文（work）")
    p_lib.add_argument("--file", help="作品正文文件（work）")
    p_lib.add_argument("--top-k", type=int, default=6, help="检索片段数（extract）")
    p_lib.add_argument(
        "--category",
        action="append",
        help=(
            "抽取维度（extract-library），可重复："
            "trait/性格 values/价值观 worldview/世界观 life_philosophy/人生观 "
            "thinking_habit/思考习惯 speech_habit/表达习惯 case/经验 experience/经历 "
            "story_synopsis/故事梗概"
        ),
    )
    p_lib.add_argument(
        "--replace",
        action="store_true",
        help=(
            "先清空该人物在资料库通道的旧抽取结果再抽（extract-library）"
            "——与页面上「重新提取」一致"
        ),
    )
    p_lib.set_defaults(func=lambda a: cmd_library(a))

    p_mat = sub.add_parser("materials", help="资料管理：上传书籍 / 列表 / 详情 / 删除")
    p_mat.add_argument(
        "action",
        choices=["list", "upload", "detail", "delete"],
        help="list=列出资料；upload=上传；detail=详情；delete=删除",
    )
    p_mat.add_argument("target", nargs="?", help="资料 id（detail / delete）")
    p_mat.add_argument("--title", help="资料标题（upload）")
    p_mat.add_argument("--author", help="作者")
    p_mat.add_argument("--category", default="book", choices=["book", "article", "script", "other"])
    p_mat.add_argument("--year", help="年代")
    p_mat.add_argument("--text", help="正文（upload）")
    p_mat.add_argument("--file", help="文件路径：.txt / .md / .epub（upload）")
    p_mat.add_argument("--character", action="append", help="关联人物 id（可重复）")
    p_mat.set_defaults(func=lambda a: cmd_materials(a))

    p_ui = sub.add_parser("ui", help="启动 Web 客户端（浏览器访问）")
    p_ui.add_argument("--host", default="127.0.0.1", help="监听地址；0.0.0.0 可被局域网访问")
    p_ui.add_argument("--port", type=int, default=8000)
    p_ui.add_argument(
        "--web-api-key",
        default=None,
        help="客户端 API Key（默认读 DIGITAL_PERSON_API_KEY，默认 dev-key）",
    )
    p_ui.set_defaults(func=lambda a: cmd_ui(a))

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    coro = args.func(args)
    if asyncio.iscoroutine(coro):
        asyncio.run(coro)
    return 0


if __name__ == "__main__":
    sys.exit(main())
