"""IS-13 深度扫描服务 —— 编排「通读全书 → 事件账本 → 归纳 → 覆盖度报告」。

web 层只做 HTTP 适配，业务编排在这里。

## 与另外两条抽取通道的关系

| 通道 | `source_kind` | 适用 | 调用量 |
|---|---|---|---|
| 作品抽取 | `work` | 短文本 | 1~4 次 |
| 资料库检索抽取 | `library` | 中等文本 | 1~8 次 |
| **深度扫描** | `scan` | **整本长篇** | 16~25 次 |

三条通道产出的都是 `ExtractedFact`，所以下游
（人物卡编译 / 合并预览 / 人工确认保存）完全复用。

## 为什么扫描是后台任务

一次扫描 20 多次模型调用，墙钟 5~6 分钟。
HTTP 请求不可能等这么久，所以：

    POST /scan  →  立刻返回 job_id
    GET  /scan/{job_id}/stream  →  SSE 实时进度

## 增量缓存

批次键 = `sha256(正文哈希 + 场景 id + 提示词版本)`。
正文没变 → 二次扫描 0 次模型调用。
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from digital_person.contracts.library import ExtractedFact, Material
from digital_person.contracts.scan import (
    CharacterEvent,
    CharacterScene,
    Scene,
    ScanCoverage,
    ScanJob,
    SpeakerLine,
)
from digital_person.core.bu.character_scan.coverage import CoverageReporter
from digital_person.core.bu.character_scan.chapter_digest import (
    ChapterDigester,
    build_storyline,
)
from digital_person.core.bu.character_scan.event_ledger import (
    DEFAULT_BATCH_SIZE,
    EventLedger,
    batch_key,
    batch_scenes,
)
from digital_person.core.bu.character_scan.presence_index import (
    build_aliases,
    find_speaker_lines,
    index_presence,
)
from digital_person.core.bu.character_scan.profile_synthesizer import (
    DIMENSION_NAMES,
    ProfileSynthesizer,
)
from digital_person.core.bu.character_scan.scene_segmenter import segment_scenes
from digital_person.core.bu.character_scan.trait_inducer import (
    INDUCTION_DIMENSIONS,
    TraitInducer,
)
from digital_person.core.fs.scan_store import ScanStore
from digital_person.core.fs.structured_output.structured_output import (
    StructuredOutputService,
)

#: 扫描通道的 `source_kind`
SCAN_SOURCE_KIND = "scan"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fact_id(character_id: str, category: str, title: str) -> str:
    raw = f"{character_id}:{category}:{title}:{SCAN_SOURCE_KIND}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


class CharacterScanService:
    """IS-13 深度扫描服务。"""

    def __init__(
        self,
        scan_store: ScanStore,
        material_store: Any,
        structured: StructuredOutputService,
    ) -> None:
        self.scan_store = scan_store
        self.material_store = material_store
        self.structured = structured
        self.ledger = EventLedger(structured)
        #: 阶段 ③.5：章级摘要（故事 / 对话 / 行动）。
        #:
        #: 事件账本与维度归纳之间**必须**有这一层：
        #: 事件是碎的，直接归纳出来的结论也是对事件的复述。
        self.digester = ChapterDigester(structured)
        self.inducer = TraitInducer(structured)
        #: 阶段 ④.5：把维度结论收成总纲。
        self.synthesizer = ProfileSynthesizer(structured)
        self.coverage = CoverageReporter()
        self._jobs: dict[str, ScanJob] = {}
        self._tasks: dict[str, asyncio.Task[Any]] = {}
        self._listeners: dict[str, list[Callable[[dict[str, Any]], None]]] = {}

    # ── 辅助 ───────────────────────────────────
    def _character(self, character_id: str) -> Any:
        return self.material_store.get_character(character_id)

    def _display_name(self, character_id: str) -> str:
        """人物显示名（用于提示词）。认不出就退回 id。"""
        entry = self._character(character_id)
        return entry.name if entry is not None else character_id

    def _aliases(self, character_id: str) -> list[str]:
        """别名集 = 条目名 + 条目别名 + 已发布人物卡的别名。"""
        entry = self._character(character_id)
        aliases: list[str] = []
        name = character_id
        if entry is not None:
            name = entry.name
            aliases.extend(entry.aliases or [])
        return build_aliases(name, aliases)

    def _materials_for(
        self, character_id: str, material_ids: list[str] | None
    ) -> list[Material]:
        """要扫描哪些资料。

        - 显式给了 ``material_ids`` → 就用这些；
        - 否则 → 该人物**关联**的全部资料。
        """
        if material_ids:
            out = []
            for mid in material_ids:
                material = self.material_store.get_material(mid)
                if material is not None:
                    out.append(material)
            return out
        # 该人物**关联**的全部资料
        return list(self.material_store.list_materials(character_id=character_id))

    # ── 阶段 ①②：结构化（同步、纯规则）────────
    def structure(
        self, character_id: str, material: Material
    ) -> tuple[list[Scene], list[CharacterScene], dict[str, list[SpeakerLine]], str]:
        """切场景 + 建出场索引。

        纯规则，毫秒级，所以**同步**做完再进 LLM 阶段。
        """
        scenes, structure = segment_scenes(material.material_id, material.content)
        self.scan_store.replace_scenes(material.material_id, scenes)

        aliases = self._aliases(character_id)
        speaker_lines: dict[str, list[SpeakerLine]] = {}
        for scene in scenes:
            lines = find_speaker_lines(scene.scene_id, scene.text, aliases)
            if lines:
                speaker_lines[scene.scene_id] = lines

        rows = index_presence(character_id, scenes, aliases, speaker_lines)
        self.scan_store.replace_character_scenes(character_id, rows)
        return scenes, rows, speaker_lines, structure

    # ── 阶段 ③：事件账本 ───────────────────────
    async def build_events(
        self,
        character_id: str,
        material: Material,
        scenes: list[Scene],
        speaker_lines: dict[str, list[SpeakerLine]],
        on_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> tuple[list[CharacterEvent], int, int]:
        """跑完事件账本。

        返回 ``(事件, 失败批次数, 跳过场景数)``。
        """
        aliases = self._aliases(character_id)
        name = self._character(character_id)
        display = name.name if name is not None else character_id

        content_hash = hashlib.sha256(material.content.encode("utf-8")).hexdigest()
        batches = batch_scenes(scenes, DEFAULT_BATCH_SIZE)
        events: list[CharacterEvent] = []
        failed = 0
        skipped = 0

        for idx, batch in enumerate(batches):
            key = batch_key(material.material_id, content_hash, batch)
            if self.scan_store.has_batch(character_id, key):
                # 增量缓存命中：这个批次已经扫过了
                cached = self.scan_store.list_events(
                    character_id, material_id=material.material_id
                )
                events.extend(
                    ev for ev in cached if ev.batch_id == key
                )
                if on_progress:
                    on_progress(
                        {
                            "event": "scan.batch_cached",
                            "batch": idx + 1,
                            "total_batches": len(batches),
                            "events": 0,
                        }
                    )
                continue

            batch_events = await self.ledger.extract_batch(
                display, batch, aliases, speaker_lines
            )
            if self.ledger.last_error:
                failed += 1
                if on_progress:
                    on_progress(
                        {
                            "event": "scan.batch_err",
                            "batch": idx + 1,
                            "total_batches": len(batches),
                            "error": self.ledger.last_error,
                        }
                    )
                continue
            for ev in batch_events:
                ev.batch_id = key
                ev.character_id = character_id
            if batch_events:
                self.scan_store.add_events(batch_events)
                events.extend(batch_events)
            if on_progress:
                on_progress(
                    {
                        "event": "scan.batch_ok",
                        "batch": idx + 1,
                        "total_batches": len(batches),
                        "events": len(batch_events),
                    }
                )

        return events, failed, skipped

    # ── 阶段 ④：归纳 ───────────────────────────
    async def induce(
        self,
        character_id: str,
        events: list[CharacterEvent],
        on_progress: Callable[[dict[str, Any]], None] | None = None,
        storyline: str = "",
    ) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
        name = self._character(character_id)
        display = name.name if name is not None else character_id
        self.inducer.errors = []
        # 归纳同时吃「故事线」和「事件清单」：
        # 故事线给顺序与因果，事件给 support 编号与逐字证据。
        result = await self.inducer.induce(display, events, storyline)
        if on_progress and self.inducer.errors:
            # 三种「0 条」必须走三条路，混在一起用户就分不清了：
            #   failed  —— 调用挂了 / 模型没给结论：要重试
            #   empty   —— 书里真没有这类事件：事实
            #   merged  —— 内容与另一维度重复、归到那边去了：不是「没有」
            real_failed = [
                e
                for e in self.inducer.errors
                if e.get("kind") not in ("no_events", "merged")
            ]
            empty = [
                e for e in self.inducer.errors if e.get("kind") == "no_events"
            ]
            merged = [
                e for e in self.inducer.errors if e.get("kind") == "merged"
            ]
            if real_failed:
                on_progress(
                    {
                        "event": "scan.dimension_failed",
                        "errors": real_failed,
                    }
                )
            if empty:
                on_progress(
                    {
                        "event": "scan.dimension_empty",
                        "errors": empty,
                    }
                )
            if merged:
                on_progress(
                    {
                        "event": "scan.dimension_merged",
                        "errors": merged,
                    }
                )
        return result

    # ── 阶段 ⑤：覆盖度 ─────────────────────────
    def report(
        self,
        material: Material,
        scenes: list[Scene],
        rows: list[CharacterScene],
        events: list[CharacterEvent],
        dimensions: dict[str, list[dict[str, Any]]],
        structure: str,
        weak: list[dict[str, Any]],
        failed_dimensions: list[dict[str, Any]] | None = None,
        failed_batches: int = 0,
        skipped_scenes: int = 0,
        chapters_digested: int = 0,
        digest_failures: list[dict[str, Any]] | None = None,
    ) -> ScanCoverage:
        return self.coverage.build(
            material.material_id,
            material.title,
            scenes,
            rows,
            events,
            dimensions,
            structure=structure,
            weak_items=weak,
            failed_dimensions=failed_dimensions,
            failed_batches=failed_batches,
            skipped_scenes=skipped_scenes,
            chapters_digested=chapters_digested,
            digest_failures=digest_failures or [],
        )

    # ── 归纳结果 → 事实 ────────────────────────
    def write_facts(
        self,
        character_id: str,
        material_id: str,
        dimensions: dict[str, list[dict[str, Any]]],
    ) -> list[ExtractedFact]:
        """把归纳结果写成事实（``source_kind='scan'``）。

        与另外两条通道同构 → 人物卡编译、合并预览、
        人工确认保存全部复用。

        **先清后写**：重新扫描要把上一轮的扫描结果换掉，
        否则两轮的条目会叠加（标题不同就都留着），
        用户看到的是「扫了两次的混合物」。
        """
        self.material_store.delete_facts(
            character_id, material_id=material_id, source_kind=SCAN_SOURCE_KIND
        )
        facts: list[ExtractedFact] = []
        for dimension, items in dimensions.items():
            for item in items:
                category = item.get("fact_category") or dimension
                title = item.get("title") or ""
                if not title:
                    continue
                detail = item.get("detail") or ""
                support = item.get("support") or []
                scenes = item.get("scenes") or []
                extra = ""
                if item.get("span"):
                    extra += f"（{item['span']}）"
                if support:
                    extra += f"（依据 {len(support)} 处）"
                # 一条结论往往由好几处原文支撑。
                # 只给一条，用户没法判断归纳对不对；
                # 全部给出又会挤爆卡片——取前 3 条。
                # 证据带章号——章号由归纳阶段从支撑事件带出来。
                evidence: list[dict[str, str]] = []
                seen_q: set[str] = set()
                for ev in item.get("evidence") or []:
                    q = (ev.get("quote") or "").strip()
                    if not q or q in seen_q:
                        continue
                    seen_q.add(q)
                    evidence.append(
                        {"quote": q, "source": ev.get("source", "")}
                    )
                    if len(evidence) >= 3:
                        break
                facts.append(
                    ExtractedFact(
                        fact_id=_fact_id(character_id, category, title),
                        character_id=character_id,
                        material_id=material_id,
                        category=category,  # type: ignore[arg-type]
                        title=title,
                        detail=(detail + extra).strip(),
                        evidence=evidence,
                        source_kind=SCAN_SOURCE_KIND,
                        created_at=_now(),
                    )
                )
        if facts:
            self.material_store.add_facts(facts)
        return facts

    async def _synthesize_profile(
        self,
        character_id: str,
        dimensions: dict[str, list[dict[str, Any]]],
        events: list[Any],
        materials: list[Any],
        coverage: ScanCoverage | None,
        emit: Callable[[dict[str, Any]], None],
    ) -> None:
        """阶段 ④.5：维度结论 → 人物总纲。

        总纲失败**不影响**维度结论——它是附加层，不是前置条件。
        失败/跳过都要让用户看得见。
        """
        self.synthesizer.errors = []
        emit({"event": "scan.profile_started", "job_id": ""})
        entry = self._character(character_id)
        name = entry.name if entry is not None else character_id
        try:
            profile = await self.synthesizer.synthesize(
                name,
                dimensions,
                events,
            )
        except Exception as exc:  # pragma: no cover - 兜底
            self.synthesizer.errors.append(
                {"kind": "failed", "error": str(exc)}
            )
            profile = {"overview": "", "throughlines": []}

        if profile.get("overview") or profile.get("throughlines"):
            material_id = (
                materials[0].material_id if materials else None
            )
            if material_id:
                self.write_profile_facts(
                    character_id, material_id, profile
                )
            if coverage is not None:
                coverage.profile_status = "done"
                # 部分不合格时把丢掉了什么说清楚——
                # 状态仍是 done（内容出来了），但不能让用户以为产出是完整的。
                coverage.profile_error = self._profile_warning(profile)
            emit(
                {
                    "event": "scan.profile_done",
                    "overview": profile.get("overview", ""),
                    "throughlines": profile.get("throughlines") or [],
                }
            )
            return

        errors = self.synthesizer.errors
        kind = errors[0].get("kind") if errors else "skipped"
        if coverage is not None:
            coverage.profile_status = kind if kind in ("skipped", "failed") else "failed"
            coverage.profile_error = (
                errors[0].get("error", "") if errors else ""
            )
        emit(
            {
                "event": "scan.profile_failed",
                "kind": kind,
                "error": errors[0].get("error", "") if errors else "",
            }
        )

    def _profile_warning(
        self, profile: dict[str, Any]
    ) -> str:
        """总纲**部分**不合格时的说明。

        重试后仍有问题，但内容已经出来了（比如总纲合格、
        有一条主线是维度复述被丢掉）——
        这时状态是「done」，但要把丢掉了什么说清楚，
        不能让用户以为产出是完整的。
        """
        errors = self.synthesizer.errors
        if not errors:
            return ""
        if errors[0].get("kind") == "failed":
            return errors[0].get("error", "")
        return ""

    def write_profile_facts(
        self,
        character_id: str,
        material_id: str,
        profile: dict[str, Any],
    ) -> list[ExtractedFact]:
        """把总纲写成事实（``source_kind='scan'``）。

        总纲**不是维度**，所以不跟 ``write_facts`` 一起写——
        它单独走，因为：
        - ``write_facts`` 遍历的是维度结论，总纲不在其中；
        - 总纲要落成**两种形状**的事实：段落型（总纲）+ 条目型（主线）。
        """
        overview = (profile.get("overview") or "").strip()
        lines = profile.get("throughlines") or []
        if not overview and not lines:
            return []

        facts: list[ExtractedFact] = []
        if overview:
            facts.append(
                ExtractedFact(
                    fact_id=_fact_id(character_id, "profile_overview", "人物总纲"),
                    character_id=character_id,
                    material_id=material_id,
                    category="profile_overview",
                    title="人物总纲",
                    detail=overview,
                    evidence=[],
                    source_kind=SCAN_SOURCE_KIND,
                    created_at=_now(),
                )
            )
        for line in lines:
            title = (line.get("title") or "").strip()
            chain = (line.get("chain") or "").strip()
            if not title or not chain:
                continue
            # 来源维度用**中文名**展示（内部是英文 key）。
            # 保存时 `apply_extracted_to_card` 会把这段标注拆回 dimensions。
            dims = [
                DIMENSION_NAMES.get(d, d) for d in (line.get("dimensions") or [])
            ]
            extra = ""
            if dims:
                extra += "（来自 " + "、".join(dims) + "）"
            chapters = line.get("chapters") or []
            if chapters:
                extra += "（第 " + "、".join(str(c) for c in chapters) + " 章）"
            facts.append(
                ExtractedFact(
                    fact_id=_fact_id(
                        character_id, "profile_throughline", title
                    ),
                    character_id=character_id,
                    material_id=material_id,
                    category="profile_throughline",
                    title=title,
                    detail=(chain + extra).strip(),
                    evidence=list(line.get("evidence") or []),
                    source_kind=SCAN_SOURCE_KIND,
                    created_at=_now(),
                )
            )
        if facts:
            self.material_store.add_facts(facts)
        return facts

    # ── 任务编排 ───────────────────────────────
    async def run(
        self,
        character_id: str,
        material_ids: list[str] | None = None,
        job_id: str | None = None,
    ) -> ScanJob:
        """完整跑一遍扫描。

        这是后台任务的主体；`start()` 会把它丢进 asyncio。
        """
        job_id = job_id or f"scan_{uuid.uuid4().hex[:12]}"
        job = ScanJob(
            job_id=job_id,
            character_id=character_id,
            status="running",
            started_at=_now(),
        )
        self._jobs[job_id] = job

        def emit(payload: dict[str, Any]) -> None:
            self._emit(job_id, payload)

        try:
            materials = self._materials_for(character_id, material_ids)
            if not materials:
                job.status = "failed"
                job.error = "没有可扫描的资料：请先上传资料并关联到该人物。"
                job.finished_at = _now()
                emit({"event": "scan.failed", "job_id": job_id, "error": job.error})
                return job

            all_scenes: list[Scene] = []
            all_rows: list[CharacterScene] = []
            all_speakers: dict[str, list[SpeakerLine]] = {}
            all_events: list[CharacterEvent] = []
            structure = "flat"
            dimensions: dict[str, list[dict[str, Any]]] = {}
            weak: list[dict[str, Any]] = []
            coverage: ScanCoverage | None = None

            for material in materials:
                emit(
                    {
                        "event": "scan.material_started",
                        "job_id": job_id,
                        "material_id": material.material_id,
                        "title": material.title,
                    }
                )
                scenes, rows, speakers, structure = self.structure(
                    character_id, material
                )
                all_scenes.extend(scenes)
                all_rows.extend(rows)
                all_speakers.update(speakers)
                job.total_scenes = len(all_scenes)
                job.character_scenes = len(all_rows)

                events, failed_batches, skipped_scenes = await self.build_events(
                    character_id, material, scenes, speakers, on_progress=emit
                )
                all_events.extend(events)

                # ── 阶段 ③.5：章级摘要 ──────────────
                #
                # 事件账本是**碎的**：单看「他检查了窗框」「他问了玛丽」，
                # 推不出「这一章他在收网」。
                # 先把每一章的故事 / 对话 / 行动讲清楚，
                # 后面才有可能归纳出有因果的结论。
                emit(
                    {
                        "event": "scan.digest_started",
                        "job_id": job_id,
                        "material_id": material.material_id,
                        "title": material.title,
                    }
                )
                # 增量缓存：上一轮的摘要，正文没变就复用。
                #
                # 章级摘要一章一次模型调用，一本书几十章——
                # 重扫一次全重跑，钱白花一遍。
                content_hash = hashlib.sha256(
                    material.content.encode("utf-8")
                ).hexdigest()
                cached: dict[int, Any] = {}
                for old_digest in self.scan_store.list_digests(
                    character_id, material.material_id
                ):
                    if old_digest.cache_key:
                        cached[old_digest.chapter_no] = old_digest

                digests = await self.digester.digest_material(
                    self._display_name(character_id),
                    character_id,
                    material.material_id,
                    scenes,
                    events,
                    aliases=self._aliases(character_id),
                    on_progress=emit,
                    content_hash=content_hash,
                    cached=cached,
                )
                # 整份替换：避免两轮摘要叠加。
                # 缓存命中的章也在 digests 里（内容原样带回来）。
                self.scan_store.replace_digests(
                    character_id, material.material_id, digests
                )
                emit(
                    {
                        "event": "scan.digest_done",
                        "job_id": job_id,
                        "material_id": material.material_id,
                        "digested": len(digests),
                        "failures": list(self.digester.errors),
                    }
                )

                # ── 拼接：章级摘要 → 故事线 ────────
                #
                # 这是用户要的第二步。归纳时同时给故事线和事件清单：
                # 故事线给顺序与因果，事件给 support 编号与逐字证据。
                material_storyline = build_storyline(digests)
                material_dims, material_weak = await self.induce(
                    character_id,
                    events,
                    on_progress=emit,
                    storyline=material_storyline,
                )
                for dimension, items in material_dims.items():
                    dimensions.setdefault(dimension, []).extend(items)
                weak.extend(material_weak)

                coverage = self.report(
                    material,
                    scenes,
                    rows,
                    events,
                    material_dims,
                    structure,
                    material_weak,
                    failed_dimensions=list(self.inducer.errors),
                    failed_batches=failed_batches,
                    skipped_scenes=skipped_scenes,
                    chapters_digested=len(digests),
                    digest_failures=list(self.digester.errors),
                )
                # 归纳结果落成事实（草稿区）
                self.write_facts(
                    character_id, material.material_id, material_dims
                )

            # ── 阶段 ④.5：人物总纲 ──────────────────
            #
            # 在**所有资料都扫完之后**生成一次，不按书生成。
            #
            # 「这个人整体是什么样的人」不该按作品切分：
            # 每本书各生成一段，多本书时它们会互相矛盾。
            await self._synthesize_profile(
                character_id,
                dimensions,
                all_events,
                materials,
                coverage,
                emit,
            )

            job.coverage = coverage
            job.status = "done"
            job.finished_at = _now()
            emit(
                {
                    "event": "scan.finished",
                    "job_id": job_id,
                    "coverage": coverage.model_dump() if coverage else None,
                }
            )
        except Exception as exc:  # pragma: no cover - 兜底
            job.status = "failed"
            job.error = str(exc)
            job.finished_at = _now()
            emit({"event": "scan.failed", "job_id": job_id, "error": str(exc)})
        return job

    def start(
        self,
        character_id: str,
        material_ids: list[str] | None = None,
    ) -> ScanJob:
        """启动后台扫描，立刻返回 job 句柄。"""
        job_id = f"scan_{uuid.uuid4().hex[:12]}"
        job = ScanJob(job_id=job_id, character_id=character_id, status="pending")
        self._jobs[job_id] = job
        task = asyncio.create_task(self.run(character_id, material_ids, job_id))
        self._tasks[job_id] = task
        return job

    def job(self, job_id: str) -> ScanJob | None:
        return self._jobs.get(job_id)

    def latest_job(self, character_id: str) -> ScanJob | None:
        jobs = [j for j in self._jobs.values() if j.character_id == character_id]
        if not jobs:
            return None
        return max(jobs, key=lambda j: j.started_at or j.job_id)

    # ── 事件订阅（SSE 用）──────────────────────
    def subscribe(
        self, job_id: str, listener: Callable[[dict[str, Any]], None]
    ) -> None:
        self._listeners.setdefault(job_id, []).append(listener)

    def unsubscribe(
        self, job_id: str, listener: Callable[[dict[str, Any]], None]
    ) -> None:
        listeners = self._listeners.get(job_id)
        if not listeners:
            return
        try:
            listeners.remove(listener)
        except ValueError:
            pass

    def _emit(self, job_id: str, payload: dict[str, Any]) -> None:
        for listener in list(self._listeners.get(job_id, [])):
            try:
                listener(payload)
            except Exception:  # pragma: no cover - 监听器不该拖垮扫描
                continue

    # ── 清理 ───────────────────────────────────
    def clear(self, character_id: str, material_id: str | None = None) -> int:
        """清空扫描结果（只清 scan 通道，不碰另外两条通道）。"""
        removed = self.scan_store.delete_events(character_id, material_id)
        self.material_store.delete_facts(
            character_id, material_id=material_id, source_kind=SCAN_SOURCE_KIND
        )
        return removed
