"""IS-14 章节优先的人物特性提取 —— 编排层。

把 BU-17 的两个部件（章级抽取 + 跨章聚合）串成一次完整任务，
并把结果落进**现有**的事实通道（``material_facts``，``source_kind='scan'``）。

## 为什么只换「抽取」这一步

```
抽取（新）  →  material_facts(source_kind='scan')  →  编译 / 合并 / 人工确认（旧）
```

人物卡的数据结构、合并预览、运行时提示词、前端展示
**全部零改动**。只有「怎么从原文得到结论」换了实现。

## 与 IS-13（事件优先）的差异

| | IS-13 | IS-14 |
|---|---|---|
| 单位 | 5 个场景一批 → 扁平事件 | **一章一次** → 全维度档案 |
| 归纳 | 8 次全局归纳（LLM） | **无**——跨章聚合是规则 |
| 缓存粒度 | 场景批次 | **章**（与人的心智模型对齐） |
| 并发 | 全串行（有依赖） | **各章并行**（无依赖） |
| 调用数（32 章书） | 58 | **33** |
"""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from digital_person.contracts.chapter_profile import (
    KIND_LABELS,
    BookChapterSummary,
    BookStoryFlow,
    ChapterProfile,
    ProfileCoverage,
)
from digital_person.contracts.library import (
    STORY_SYNOPSIS_CATEGORY,
    ExtractedFact,
    Material,
)
from digital_person.contracts.scan import Scene, SpeakerLine
from digital_person.core.bu.character_scan.presence_index import (
    build_aliases,
    find_speaker_lines,
    index_presence,
)
from digital_person.core.bu.character_scan.scene_segmenter import segment_scenes
from digital_person.core.bu.character_scan.profile_facts import (
    build_profile_facts,
)
from digital_person.core.bu.chapter_profile.chapter_overview import (
    BookSynopsisBuilder,
    ChapterOverviewBuilder,
    CharacterStorylineBuilder,
)
from digital_person.core.bu.chapter_profile.chapter_profiler import (
    ChapterProfiler,
    digest_key,
)
from digital_person.core.bu.chapter_profile.profile_aggregator import (
    ProfileAggregator,
)
from digital_person.core.bu.chapter_profile.title_canonicalizer import (
    TitleCanonicalizer,
)

#: 事实通道。与 IS-13 共用——下游零改动的前提。
SCAN_SOURCE_KIND = "scan"

#: 章节之间的并发上限。
#:
#: 各章互不依赖，理论上可以全并发；但 coding 套餐的并发额度很低，
#: 429 会滚成雪崩（实测踩过）。所以必须有上限，且可配。
DEFAULT_CONCURRENCY = 3


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _fact_id(character_id: str, category: str, title: str) -> str:
    """稳定事实 id——与 IS-13 同一套规则。

    id 由「人物:分类:标题:通道」哈希而来，重跑时同一结论落同一行
    （upsert 幂等）。**不能**留空：``fact_id`` 是主键，
    全部传空会让 N 条事实互相覆盖，最后只剩 1 条
    （实测踩过：160 条聚合结论落库后只剩 1 条）。
    """
    raw = f"{character_id}:{category}:{title}:{SCAN_SOURCE_KIND}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


class ChapterProfileJob:
    """一次章节优先提取任务的状态。"""

    def __init__(self, job_id: str, character_id: str) -> None:
        self.job_id = job_id
        self.character_id = character_id
        self.status = "pending"
        self.total_chapters = 0
        self.done_chapters = 0
        self.cached_chapters = 0
        self.failed_chapters = 0
        #: Stage Ⅳ 章节总纲的状态（done/partial/skipped/failed）。
        self.profile_status = ""
        #: 总纲阶段的问题（失败/跳过原因）。
        self.overview_errors: list[dict[str, Any]] = []
        self.error = ""
        self.coverage: ProfileCoverage | None = None
        self.started_at = ""
        self.finished_at = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "character_id": self.character_id,
            "status": self.status,
            "total_chapters": self.total_chapters,
            "done_chapters": self.done_chapters,
            "cached_chapters": self.cached_chapters,
            "failed_chapters": self.failed_chapters,
            "profile_status": self.profile_status,
            "error": self.error,
            "coverage": (
                self.coverage.model_dump(mode="json")
                if self.coverage is not None
                else None
            ),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }


class ChapterProfileService:
    """IS-14 章节优先的人物特性提取服务。"""

    def __init__(
        self,
        chapter_profile_store: Any,
        scan_store: Any,
        material_store: Any,
        structured: Any,
        concurrency: int = DEFAULT_CONCURRENCY,
        relation_store: Any | None = None,
        relation_service: Any | None = None,
        kind_retry_limit: int = 2,
    ) -> None:
        self.store = chapter_profile_store
        self.scan_store = scan_store
        self.material_store = material_store
        self.structured = structured
        self.concurrency = max(1, int(concurrency))
        #: 关系图谱：原始观察落 FS-18，状态聚合由 IS-15 负责。
        self.relation_store = relation_store
        self.relation_service = relation_service
        self.profiler = ChapterProfiler(
            structured, kind_retry_limit=kind_retry_limit
        )
        self.aggregator = ProfileAggregator(chapter_profile_store)
        self.canonicalizer = TitleCanonicalizer(structured)
        #: Stage Ⅳ：章节总纲——把分章内容汇总起来再总结一次。
        self.overview_builder = ChapterOverviewBuilder(structured)
        #: Stage Ⅳ-b：按章节顺序汇总全书梗概（落 story_synopsis）。
        self.synopsis_builder = BookSynopsisBuilder(structured)
        #: 人物故事线：按章节顺序写这个人物的行动 / 遭遇 / 决定。
        self.storyline_builder = CharacterStorylineBuilder(structured)
        self._synopsis_cache: dict[tuple[str, str, str], dict[str, Any] | None] = {}
        #: 总纲的进程内缓存：``(character, material, content_hash)``。
        #:
        #: 总纲是**全书级**的一次模型调用——不缓存的话，
        #: 重扫一次就要重新总结一遍（几十秒 + 一次配额），
        #: 而章节本身全走 DB 缓存、根本没重抽。
        self._overview_cache: dict[tuple[str, str, str], dict[str, Any]] = {}
        #: 标题同义映射的进程内缓存：``(character, material, content_hash)``。
        #:
        #: 章节（重跑免模型调用）靠 DB 缓存，标题归并靠这份内存缓存——
        #: 同一进程内重扫既不重抽章节，也不重新归并标题。
        self._alias_cache: dict[tuple[str, str, str], dict[str, dict[str, str]]] = {}
        self._jobs: dict[str, ChapterProfileJob] = {}
        self._tasks: dict[str, asyncio.Task] = {}
        self._listeners: dict[str, list[Callable[[dict[str, Any]], None]]] = {}

    # ── 辅助 ───────────────────────────────────
    def _character(self, character_id: str) -> Any:
        return self.material_store.get_character(character_id)

    def _display_name(self, character_id: str) -> str:
        entry = self._character(character_id)
        return entry.name if entry is not None else character_id

    def _aliases(self, character_id: str) -> list[str]:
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
        """要处理哪些资料。"""
        if material_ids:
            out = []
            for mid in material_ids:
                mat = self.material_store.get_material(mid)
                if mat is not None:
                    out.append(mat)
            return out
        out = []
        for mat in self.material_store.list_materials():
            if character_id in (mat.character_ids or []):
                out.append(mat)
        return out

    # ── 事件订阅（SSE 用）────────────────────────────
    def subscribe(
        self, job_id: str, listener: Callable[[dict[str, Any]], None]
    ) -> None:
        self._listeners.setdefault(job_id, []).append(listener)

    def _emit(self, job_id: str, payload: dict[str, Any]) -> None:
        for listener in self._listeners.get(job_id, []):
            try:
                listener(payload)
            except Exception:  # pragma: no cover - 监听器不该拖垮任务
                continue

    def job(self, job_id: str) -> ChapterProfileJob | None:
        return self._jobs.get(job_id)

    def latest_job(self, character_id: str) -> ChapterProfileJob | None:
        candidates = [
            j for j in self._jobs.values() if j.character_id == character_id
        ]
        if not candidates:
            return None
        return max(candidates, key=lambda j: j.started_at or j.job_id)

    def start(
        self,
        character_id: str,
        material_ids: list[str] | None = None,
    ) -> ChapterProfileJob:
        """启动后台任务，立刻返回 job 句柄。

        与 IS-13 的 ``start`` 同构：一次提取几十次模型调用，
        HTTP 请求不可能等这么久，所以立刻返回，进度走 SSE。
        """
        job_id = f"profile_{uuid.uuid4().hex[:12]}"
        job = ChapterProfileJob(job_id, character_id)
        self._jobs[job_id] = job
        task = asyncio.create_task(self.run(character_id, material_ids, job_id))
        self._tasks[job_id] = task
        return job

    # ── 主流程 ─────────────────────────────────
    async def run(
        self,
        character_id: str,
        material_ids: list[str] | None = None,
        job_id: str | None = None,
    ) -> ChapterProfileJob:
        """完整跑一遍章节优先提取。"""
        job_id = job_id or f"profile_{uuid.uuid4().hex[:12]}"
        job = ChapterProfileJob(job_id, character_id)
        job.status = "running"
        job.started_at = _now()
        self._jobs[job_id] = job

        def emit(payload: dict[str, Any]) -> None:
            self._emit(job_id, payload)

        try:
            materials = self._materials_for(character_id, material_ids)
            if not materials:
                job.status = "failed"
                job.error = "没有可处理的资料：请先上传资料并关联到该人物。"
                job.finished_at = _now()
                emit({"event": "scan.failed", "job_id": job_id, "error": job.error})
                return job

            coverage = ProfileCoverage()
            all_weak: list[dict[str, Any]] = []
            failed_chapters: list[dict[str, Any]] = []
            empty_kinds: list[dict[str, Any]] = []
            total_chapters = 0

            for material in materials:
                emit(
                    {
                        "event": "scan.material_started",
                        "job_id": job_id,
                        "material_id": material.material_id,
                        "title": material.title,
                    }
                )
                result = await self._process_material(
                    character_id=character_id,
                    material=material,
                    job=job,
                    emit=emit,
                )
                coverage = result["coverage"]
                all_weak.extend(result["weak"])
                failed_chapters.extend(result["failed_chapters"])
                empty_kinds.extend(result["empty_kinds"])
                total_chapters += result["total_chapters"]

            job.total_chapters = total_chapters
            job.coverage = coverage
            job.coverage.weak_observations = all_weak
            job.coverage.failed_chapters = failed_chapters
            job.coverage.empty_kinds = empty_kinds
            job.status = "done"
            job.finished_at = _now()
            emit(
                {
                    "event": "scan.finished",
                    "job_id": job_id,
                    "coverage": job.coverage.model_dump(mode="json"),
                }
            )
            return job

        except Exception as exc:  # pragma: no cover - 兜底
            job.status = "failed"
            job.error = str(exc)
            job.finished_at = _now()
            emit({"event": "scan.failed", "job_id": job_id, "error": job.error})
            return job

    # ── 单份资料 ───────────────────────────────
    async def _process_material(
        self,
        character_id: str,
        material: Material,
        job: ChapterProfileJob,
        emit: Callable[[dict[str, Any]], None],
    ) -> dict[str, Any]:
        aliases = self._aliases(character_id)
        display = self._display_name(character_id)

        # ① 场景树（复用 BU-16 的纯规则切分）
        scenes, structure = segment_scenes(
            material.material_id, material.content
        )
        self.scan_store.replace_scenes(material.material_id, scenes)

        # ② 出场索引 + 说话人归属（复用 BU-16）
        speaker_lines: dict[str, list[SpeakerLine]] = {}
        for scene in scenes:
            lines = find_speaker_lines(scene.scene_id, scene.text, aliases)
            if lines:
                speaker_lines[scene.scene_id] = lines
        rows = index_presence(character_id, scenes, aliases, speaker_lines)
        self.scan_store.replace_character_scenes(character_id, rows)

        by_chapter: dict[int, list[Scene]] = {}
        for scene in scenes:
            by_chapter.setdefault(scene.chapter_no or 1, []).append(scene)
        for key in by_chapter:
            by_chapter[key].sort(key=lambda s: s.seq)

        content_hash = hashlib.sha256(
            material.content.encode("utf-8")
        ).hexdigest()

        # ③ 逐章抽取（**并行**——各章互不依赖）
        self.profiler.errors = []
        semaphore = asyncio.Semaphore(self.concurrency)
        cached = 0
        finished = 0
        chapters = sorted(by_chapter)
        # 逐章增量落事实：并发抽章时串行化聚合写库，避免互相覆盖。
        agg_lock = asyncio.Lock()

        async def _incremental_aggregate() -> None:
            async with agg_lock:
                aggregated = self.aggregator.aggregate(
                    character_id, material.material_id
                )
                self._write_facts(character_id, material.material_id, aggregated)
                if self.relation_service is not None:
                    self.relation_service.rebuild(
                        character_id, material.material_id
                    )
                emit(
                    {
                        "event": "scan.aggregated",
                        "job_id": job.job_id,
                        "material_id": material.material_id,
                        "incremental": True,
                        "dimension_counts": {
                            k: len(v)
                            for k, v in aggregated.items()
                            if k not in ("weak", "_meta")
                        },
                    }
                )
        total = len(chapters)

        # 立即写进 job 快照：SSE 连接晚于事件发出的场景（页面切后台、
        # 扫描启动很快）下，前端还能从 GET /scan 拿到总章数。
        job.total_chapters += total
        emit(
            {
                "event": "scan.chapters_discovered",
                "job_id": job.job_id,
                "material_id": material.material_id,
                "title": material.title,
                "chapters_total": total,
            }
        )

        def profiler_progress(payload: dict[str, Any]) -> None:
            # profiler 的 chapter_ok 不带进度——由 _one 统一发带 index/total 的版本
            if payload.get("event") == "scan.chapter_ok":
                return
            emit(payload)

        async def _one(chapter_no: int) -> tuple[int, ChapterProfile | None]:
            nonlocal cached, finished
            chapter_scenes = by_chapter[chapter_no]
            title = chapter_scenes[0].chapter_title if chapter_scenes else ""
            key = digest_key(
                material.material_id, character_id, content_hash, chapter_no
            )
            old = self.store.get_profile(
                character_id, material.material_id, chapter_no
            )
            if old is not None and old.cache_key == key:
                self._save_book_chapter_summary(old)
                cached += 1
                job.cached_chapters += 1
                finished += 1
                emit(
                    {
                        "event": "scan.chapter_cached",
                        "job_id": job.job_id,
                        "chapter_no": chapter_no,
                        "chapter_title": title,
                        "index": finished,
                        "total": total,
                    }
                )
                return chapter_no, None

            async with semaphore:
                profile = await self.profiler.profile_chapter(
                    display,
                    character_id,
                    material.material_id,
                    chapter_no,
                    title,
                    chapter_scenes,
                    aliases=aliases,
                    speaker_lines=speaker_lines,
                    content_hash=content_hash,
                    on_progress=profiler_progress,
                )
            if profile is not None:
                self.store.replace_profile(profile, profile.observations)
                self._save_book_chapter_summary(profile)
                if self.relation_store is not None and profile.relations:
                    self.relation_store.replace_chapter_relations(
                        character_id,
                        material.material_id,
                        chapter_no,
                        profile.relations,
                    )
                # 每章一落库：档案 + 观察项 + 关系 + 聚合事实都在这一章结束时写。
                await _incremental_aggregate()
            finished += 1
            if profile is not None:
                job.done_chapters += 1
                emit(
                    {
                        "event": "scan.chapter_ok",
                        "job_id": job.job_id,
                        "chapter_no": chapter_no,
                        "chapter_title": title,
                        "observations": len(profile.observations),
                        "relations": len(profile.relations),
                        "index": finished,
                        "total": total,
                    }
                )
            else:
                job.failed_chapters += 1
                emit(
                    {
                        "event": "scan.chapter_failed",
                        "job_id": job.job_id,
                        "chapter_no": chapter_no,
                        "error": self.profiler.last_error or "没有产出档案",
                        "index": finished,
                        "total": total,
                    }
                )
            return chapter_no, profile

        results = await asyncio.gather(
            *(_one(ch) for ch in chapters), return_exceptions=True
        )
        profiled = 0
        failed_chapters: list[dict[str, Any]] = []
        for item in results:
            if isinstance(item, Exception):
                failed_chapters.append(
                    {"chapter_no": 0, "error": str(item)}
                )
                finished += 1
                job.failed_chapters += 1
                emit(
                    {
                        "event": "scan.chapter_failed",
                        "job_id": job.job_id,
                        "chapter_no": 0,
                        "error": str(item),
                        "index": finished,
                        "total": total,
                    }
                )
                continue
            chapter_no, profile = item
            if profile is not None:
                profiled += 1

        # ④ 标题归并（Stage ③.5，模型只提议同义；门槛仍由代码判定）
        #    → 跨章聚合（**规则**，不调模型）
        aliases = await self._canonicalize_titles(
            character_id, material.material_id, content_hash, job, emit
        )
        aggregated = self.aggregator.aggregate(
            character_id, material.material_id, aliases=aliases
        )

        # Stage Ⅳ-b：按章节顺序把逐章故事脉络写成全书梗概，
        # 落成 source_kind='scan' 的 story_synopsis 事实。
        synopsis_key = (character_id, material.material_id, content_hash)
        if synopsis_key not in self._synopsis_cache:
            profiles_for_synopsis = self.store.list_profiles(
                character_id, material.material_id
            )
            result = await self.synopsis_builder.build(
                material.title, profiles_for_synopsis
            )
            if (result.synopsis or "").strip():
                # ChapterObservation 不带章号，按章逐批取（走章节索引）
                evidence: list[dict[str, str]] = []
                for profile in profiles_for_synopsis:
                    for obs in self.store.list_observations_for_chapter(
                        character_id, material.material_id, profile.chapter_no
                    ):
                        if obs.quote:
                            evidence.append(
                                {
                                    "quote": obs.quote,
                                    "source": f"第{profile.chapter_no}章",
                                }
                            )
                        if len(evidence) >= 3:
                            break
                    if len(evidence) >= 3:
                        break
                self._synopsis_cache[synopsis_key] = {
                    "title": material.title,
                    "detail": result.synopsis.strip(),
                    "evidence": evidence,
                    "key_points": list(result.key_points or []),
                }
            else:
                self._synopsis_cache[synopsis_key] = None
        synopsis_item = self._synopsis_cache[synopsis_key]
        if synopsis_item is not None:
            aggregated.setdefault(STORY_SYNOPSIS_CATEGORY, []).append(
                dict(synopsis_item)
            )
            emit(
                {
                    "event": "scan.book_synopsis",
                    "job_id": job.job_id,
                    "material_id": material.material_id,
                    "chars": len(synopsis_item["detail"]),
                }
            )

        # 每本书一份：分章故事摘要 + 总体故事流程，落进 book_* 表。
        self.sync_book_story(
            material.material_id,
            title=material.title,
            synopsis=(synopsis_item or {}).get("detail", ""),
            key_points=(synopsis_item or {}).get("key_points") or None,
        )

        self._write_facts(character_id, material.material_id, aggregated)
        if self.relation_service is not None:
            self.relation_service.rebuild(character_id, material.material_id)

        emit(
            {
                "event": "scan.aggregated",
                "job_id": job.job_id,
                "material_id": material.material_id,
                "dimension_counts": {
                    k: len(v)
                    for k, v in aggregated.items()
                    if k not in ("weak", "_meta")
                },
            }
        )

        # ⑤ 章节总纲（Stage Ⅳ）：把分章内容汇总起来再总结一次
        #    → 人物总纲 + 行事主线（落成事实，与事件链路同构）
        await self._synthesize_overview(
            character_id=character_id,
            material_id=material.material_id,
            display=display,
            aggregated=aggregated,
            job=job,
            emit=emit,
            content_hash=content_hash,
        )

        # ⑤ 覆盖度
        counts = self.aggregator.observation_counts(
            character_id, material.material_id
        )
        weak = aggregated.get("weak", [])
        empty_kinds = self._empty_kinds(counts)

        # 缺章 = 「有章节却没有档案」——以**库里的档案**为准。
        # 早期版本写成了「全部章节 − 报错章节」，集合运算反了：
        # 全部成功时（无报错）反而把每一章都列成缺章。
        profiled_nos = {
            p.chapter_no
            for p in self.store.list_profiles(character_id, material.material_id)
        }

        coverage = ProfileCoverage(
            material_id=material.material_id,
            title=material.title,
            total_scenes=len(scenes),
            character_scenes=len(rows),
            chapters_total=len(chapters),
            chapters_profiled=profiled,
            chapters_missed=sorted(set(chapters) - profiled_nos),
            chapters_cached=cached,
            observation_counts=counts,
            weak_observations=weak,
            failed_chapters=[
                e for e in self.profiler.errors
                if e.get("kind") != "no_events"
            ],
            empty_kinds=empty_kinds,
            profile_status=job.profile_status or "not_run",
            profile_error=self._overview_error(job),
            structure=structure,
        )
        return {
            "coverage": coverage,
            "weak": weak,
            "failed_chapters": coverage.failed_chapters,
            "empty_kinds": empty_kinds,
            "total_chapters": len(chapters),
        }

    # ── 引文补抄（增量）──────────────────────────
    async def backfill_quotes(
        self,
        character_id: str,
        material_ids: list[str] | None = None,
        emit: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """只补引文，不重抽观察项。

        为什么需要独立入口：模型第一轮没给引文（或给了没逐字过校验）时，
        条目本身是保留的，只是证据被丢掉。全量重抽代价大
        （32 章 × 一次模型调用），而且会把已经抽对的措辞换掉。
        补抄只需要「原文 + 条目标题」，一次调用补一章。

        补抄后的引文过**同一套校验**（逐字 + 归属三态），
        不合格的直接丢弃——宁可留空，不留假引文。

        补完会重跑聚合，事实重新落库。
        """
        report: dict[str, Any] = {
            "character_id": character_id,
            "materials": [],
            "filled": 0,
            "requested": 0,
            "failed_chapters": [],
            "model_errors": [],
        }
        aliases = self._aliases(character_id)
        display = self._display_name(character_id)

        for material in self._materials_for(character_id, material_ids):
            scenes, _structure = segment_scenes(
                material.material_id, material.content
            )
            by_chapter: dict[int, list[Scene]] = {}
            for scene in scenes:
                by_chapter.setdefault(scene.chapter_no or 1, []).append(scene)

            filled = requested = 0
            failed: list[int] = []
            semaphore = asyncio.Semaphore(self.concurrency)

            async def _one(profile) -> tuple[int, int, int]:
                """补一章。返回 (补成的条数, 请求的条数, 章号)。"""
                chapter_scenes = by_chapter.get(profile.chapter_no, [])
                if not chapter_scenes:
                    return (0, 0, profile.chapter_no)
                chapter_text = "\n".join(s.text for s in chapter_scenes)
                # list_profiles 不装配观察项——它们在另一张表，
                # 按章号取（表上本来就有 idx_obs_chapter 索引）
                observations = self.store.list_observations_for_chapter(
                    character_id, material.material_id, profile.chapter_no
                )
                missing = [
                    o for o in observations
                    if not (o.quote or "").strip()
                ]
                if not missing:
                    return (0, 0, profile.chapter_no)
                async with semaphore:
                    n = await self.profiler.backfiller.backfill(
                        name=display,
                        chapter_text=chapter_text,
                        aliases=aliases,
                        observations=observations,
                    )
                if n:
                    self.store.replace_profile(profile, observations)
                if emit is not None:
                    emit(
                        {
                            "event": "scan.quotes_backfilled",
                            "character_id": character_id,
                            "chapter_no": profile.chapter_no,
                            "filled": n,
                            "requested": len(missing),
                        }
                    )
                return (n, len(missing), profile.chapter_no)

            results = await asyncio.gather(
                *[
                    _one(p)
                    for p in self.store.list_profiles(
                        character_id, material.material_id
                    )
                ]
            )
            for n, req, chapter_no in results:
                filled += n
                requested += req
                if req and n == 0:
                    failed.append(chapter_no)

            report["filled"] += filled
            report["requested"] += requested
            report["failed_chapters"].extend(failed)
            # 补抄的模型错误要浮出水面——静默的 0 比失败更难排查
            report["model_errors"].extend(
                {"material_id": material.material_id, **e}
                for e in self.profiler.backfiller.errors
            )
            self.profiler.backfiller.errors = []

            # 重跑聚合（标题归并 + 复现门槛 + 落库）
            content_hash = hashlib.sha256(
                material.content.encode("utf-8")
            ).hexdigest()
            job = ChapterProfileJob("backfill", character_id)
            aliases_map = await self._canonicalize_titles(
                character_id,
                material.material_id,
                content_hash,
                job,
                emit or (lambda _payload: None),
            )
            aggregated = self.aggregator.aggregate(
                character_id,
                material.material_id,
                aliases=aliases_map,
            )
            self._write_facts(character_id, material.material_id, aggregated)
            report["materials"].append(
                {
                    "material_id": material.material_id,
                    "filled": filled,
                    "requested": requested,
                    "failed_chapters": failed,
                    "fact_count": sum(
                        len(v)
                        for k, v in aggregated.items()
                        if k not in ("weak", "_meta")
                    ),
                }
            )
        return report

    async def synthesize_overview(
        self,
        character_id: str,
        material_ids: list[str] | None = None,
        emit: Callable[[dict[str, Any]], None] | None = None,
    ) -> dict[str, Any]:
        """只补人物总纲，不重抽章节、不重新聚合落库。

        为什么需要独立入口：已有章级档案的库（比如跑过全本扫描、
        又补过引文）想在升级后补上 Stage Ⅳ 的总纲，
        重跑全流程代价大且不必要——章节全在 DB 里，
        聚合是纯规则，缺的只有那一次**全书级模型调用**。

        维度结论直接从库里重新聚合（纯规则、不调模型）；
        标题归并若在进程内缓存中命中则免模型调用。

        总纲落成 ``profile_overview`` / ``profile_throughline`` 事实，
        与全量链路同一套落库逻辑。
        """
        report: dict[str, Any] = {"character_id": character_id, "materials": []}
        display = self._display_name(character_id)
        emit = emit or (lambda _payload: None)

        for material in self._materials_for(character_id, material_ids):
            profiles = self.store.list_profiles(
                character_id, material.material_id
            )
            if not profiles:
                report["materials"].append(
                    {
                        "material_id": material.material_id,
                        "status": "skipped",
                        "reason": "没有章级档案（先跑全量扫描）",
                    }
                )
                continue

            observations_by_chapter: dict[int, list[dict[str, Any]]] = {}
            for profile in profiles:
                rows = [
                    {
                        "title": o.title,
                        "kind": o.kind,
                        "quote": (o.quote or "").strip(),
                    }
                    for o in self.store.list_observations_for_chapter(
                        character_id, material.material_id, profile.chapter_no
                    )
                    if (o.quote or "").strip()
                ]
                if rows:
                    observations_by_chapter[profile.chapter_no] = rows

            # 聚合是纯规则——直接重跑（不调模型）；
            # 标题归并走进程内缓存，命中则免模型调用。
            content_hash = hashlib.sha256(
                material.content.encode("utf-8")
            ).hexdigest()
            job = ChapterProfileJob("overview", character_id)
            aliases_map = await self._canonicalize_titles(
                character_id, material.material_id, content_hash, job, emit
            )
            aggregated = self.aggregator.aggregate(
                character_id, material.material_id, aliases=aliases_map
            )
            dimensions = {
                key: items
                for key, items in aggregated.items()
                if key not in ("weak", "_meta") and items
            }

            result = await self.overview_builder.build(
                name=display,
                profiles=profiles,
                observations_by_chapter=observations_by_chapter,
                dimensions=dimensions,
            )
            facts = build_profile_facts(
                character_id, material.material_id, result, created_at=_now()
            )
            if facts:
                self.material_store.add_facts(facts)

            entry = {
                "material_id": material.material_id,
                "status": result["status"],
                "overview_chars": len(result.get("overview") or ""),
                "throughlines": len(result.get("throughlines") or []),
                "errors": result.get("errors") or [],
            }
            report["materials"].append(entry)
            emit(
                {
                    "event": "scan.profile_synthesized",
                    "character_id": character_id,
                    "material_id": material.material_id,
                    "status": result["status"],
                    "overview_chars": entry["overview_chars"],
                    "throughlines": entry["throughlines"],
                    "errors": entry["errors"],
                }
            )
        return report

    # ── Stage Ⅳ：章节总纲 ───────────────────────
    @staticmethod
    def _overview_error(job: ChapterProfileJob) -> str:
        """总纲失败/跳过的原因（给覆盖度报告用）。"""
        for err in getattr(job, "overview_errors", []) or []:
            if err.get("kind") == "failed":
                return str(err.get("error", ""))[:200]
        for err in getattr(job, "overview_errors", []) or []:
            if err.get("kind") == "skipped":
                return str(err.get("error", ""))[:200]
        return ""

    async def _synthesize_overview(
        self,
        character_id: str,
        material_id: str,
        display: str,
        aggregated: dict[str, list[dict[str, Any]]],
        job: ChapterProfileJob,
        emit: Callable[[dict[str, Any]], None],
        content_hash: str = "",
    ) -> None:
        """把分章内容汇总起来再总结一次。

        输入：章级档案（故事线 + 转折点）+ 章内逐字引文 + 聚合后的维度结论。
        输出：人物总纲（段落）+ 行事主线（因果链），
        落成 ``profile_overview`` / ``profile_throughline`` 事实——
        与事件优先链路同构，保存到人物卡时走同一条路径。

        失败**不阻**主线：维度结论已经落库了，总纲只是多一层。
        """
        profiles = self.store.list_profiles(character_id, material_id)
        observations_by_chapter: dict[int, list[dict[str, Any]]] = {}
        for profile in profiles:
            rows = [
                {
                    "title": o.title,
                    "kind": o.kind,
                    "quote": (o.quote or "").strip(),
                }
                for o in self.store.list_observations_for_chapter(
                    character_id, material_id, profile.chapter_no
                )
                if (o.quote or "").strip()
            ]
            if rows:
                observations_by_chapter[profile.chapter_no] = rows

        # 维度结论只取正式事实（weak 区不参与——那里面是只出现一次的）
        dimensions = {
            key: items
            for key, items in aggregated.items()
            if key not in ("weak", "_meta") and items
        }

        # 进程内缓存：重扫时章节全走 DB 缓存，
        # 总纲不该又调一次模型（几十秒 + 配额）。
        cache_key = (character_id, material_id, content_hash)
        cached = self._overview_cache.get(cache_key)
        if cached is not None:
            result = cached
            self._write_overview_facts(
                character_id, material_id, result, job, emit, cached=True
            )
            return

        result = await self.overview_builder.build(
            name=display,
            profiles=profiles,
            observations_by_chapter=observations_by_chapter,
            dimensions=dimensions,
        )

        # 人物故事线：覆盖总纲合成器给的通过线，明确按章节顺序叙述。
        # 与「全书梗概」不同——这里只讲这个人，不讲整本书。
        storylines = await self.storyline_builder.build(display, profiles)
        if storylines:
            result["throughlines"] = [
                {
                    "title": item.title,
                    "chain": item.chain,
                    "dimensions": [],
                    "chapters": sorted(set(item.chapters)),
                    "evidence": [
                        {"quote": row["quote"], "source": f"第{ch}章"}
                        for ch in sorted(set(item.chapters))
                        for row in observations_by_chapter.get(ch, [])[:2]
                    ][:3],
                }
                for item in storylines
            ]
        self._overview_cache[cache_key] = result
        self._write_overview_facts(
            character_id, material_id, result, job, emit, cached=False
        )

    def _write_overview_facts(
        self,
        character_id: str,
        material_id: str,
        result: dict[str, Any],
        job: ChapterProfileJob,
        emit: Callable[[dict[str, Any]], None],
        cached: bool,
    ) -> None:
        """把总纲结果落成事实并广播事件。"""
        job.profile_status = result.get("status", "")
        job.overview_errors = list(result.get("errors") or [])
        facts = build_profile_facts(
            character_id, material_id, result, created_at=_now()
        )
        if facts:
            self.material_store.add_facts(facts)

        emit(
            {
                "event": "scan.profile_synthesized",
                "job_id": job.job_id,
                "material_id": material_id,
                "status": result.get("status", ""),
                "cached": cached,
                "overview_chars": len(result.get("overview") or ""),
                "throughlines": len(result.get("throughlines") or []),
                "errors": result.get("errors") or [],
            }
        )

    # ── 事实落库 ───────────────────────────────
    # ── 标题归并 ────────────────────────────
    async def _canonicalize_titles(
        self,
        character_id: str,
        material_id: str,
        content_hash: str,
        job: ChapterProfileJob,
        emit: Callable[[dict[str, Any]], None],
    ) -> dict[str, dict[str, str]]:
        """把各章的同义标题归到同一规范标题下。

        实测（glm-5.3，全本 32 章 529 条观察）：不做这一步，
        零个标题组复现 ≥2 章，三类习惯全部落入弱区——
        不是习惯不稳定，是**模型逐章措辞漂移**。

        同一 (人物, 资料, 内容哈希) 只算一次（进程内缓存）——
        重扫时章节走 DB 缓存、标题归并走内存缓存，零模型调用。
        """
        cache_key = (character_id, material_id, content_hash)
        cached = self._alias_cache.get(cache_key)
        if cached is not None:
            emit(
                {
                    "event": "scan.canonicalized",
                    "job_id": job.job_id,
                    "material_id": material_id,
                    "cached": True,
                    "merged_titles": sum(len(m) for m in cached.values()),
                }
            )
            return cached

        titles_by_kind: dict[str, list[str]] = {}
        for obs in self.store.list_observations(
            character_id, material_id=material_id
        ):
            titles_by_kind.setdefault(obs.kind.value, []).append(obs.title)

        aliases: dict[str, dict[str, str]] = {}
        failed: list[str] = []

        # 每一类的归并互相独立——串行等 7~9 次模型调用会把尾延迟拖得很长。
        # 用一个小并发窗口并行（不超过扫描并发数），结果再按 kind 收拢。
        tasks: list[tuple[str, list[str]]] = []
        for kind, titles in sorted(titles_by_kind.items()):
            uniq = sorted(set(titles))
            if len(uniq) > 1:
                tasks.append((kind, uniq))

        sem = asyncio.Semaphore(max(1, min(4, self.concurrency)))

        async def _canon_one(kind: str, uniq: list[str]):
            async with sem:
                try:
                    return kind, await self.canonicalizer.canonicalize(
                        kind, uniq
                    ), None
                except Exception as exc:  # noqa: BLE001 —— 归并失败不阻斳聚合
                    return kind, {}, str(exc)

        results = await asyncio.gather(
            *(_canon_one(kind, uniq) for kind, uniq in tasks)
        )
        for kind, mapping, error in results:
            if error:
                failed.append(f"{kind}: {error}")
                continue
            kind_map = {t: c for t, c in mapping.items() if c and c != t}
            if kind_map:
                aliases[kind] = kind_map

        self._alias_cache[cache_key] = aliases
        emit(
            {
                "event": "scan.canonicalized",
                "job_id": job.job_id,
                "material_id": material_id,
                "cached": False,
                "merged_titles": sum(len(m) for m in aliases.values()),
                "kinds": {
                    k: {"titles": len(set(titles_by_kind.get(k, [])))}
                    for k in sorted(titles_by_kind)
                },
                "failed": failed,
            }
        )
        return aliases

    # ── 书级故事摘要 / 总体故事流程 ────────────
    def _save_book_chapter_summary(self, profile: ChapterProfile) -> None:
        """把一章的 story_line / turning_point 写进书级分章摘要表。"""
        if not profile.material_id or not profile.chapter_no:
            return
        summary = (profile.story_line or "").strip()
        turning = (profile.turning_point or "").strip()
        if not summary and not turning:
            return
        self.store.upsert_book_chapter_summary(
            BookChapterSummary(
                material_id=profile.material_id,
                chapter_no=profile.chapter_no,
                chapter_title=(profile.chapter_title or "").strip(),
                summary=summary,
                turning_point=turning,
                source_character_id=profile.character_id,
                updated_at=_now(),
            )
        )

    def _best_chapter_profiles(
        self, material_id: str
    ) -> dict[int, ChapterProfile]:
        """每章挑一份最完整的章级档案（同一本书可能被多人扫过）。"""
        best: dict[int, ChapterProfile] = {}
        for profile in self.store.list_profiles_for_material(material_id):
            if not profile.chapter_no:
                continue
            current = best.get(profile.chapter_no)
            score = len((profile.story_line or "").strip()) + len(
                (profile.turning_point or "").strip()
            )
            old_score = (
                len((current.story_line or "").strip())
                + len((current.turning_point or "").strip())
                if current is not None
                else -1
            )
            if current is None or score > old_score:
                best[profile.chapter_no] = profile
        return best

    def _book_synopsis_fallback(self, material_id: str) -> str:
        """旧库回填时找一份可用的全书梗概。"""
        material = self.material_store.get_material(material_id)
        if material is not None and (material.summary or "").strip():
            return material.summary.strip()
        facts = self.material_store.list_facts(
            material_id=material_id, category=STORY_SYNOPSIS_CATEGORY
        )
        texts = [(f.detail or "").strip() for f in facts if (f.detail or "").strip()]
        return max(texts, key=len) if texts else ""

    def sync_book_story(
        self,
        material_id: str,
        title: str = "",
        synopsis: str = "",
        key_points: list[str] | None = None,
    ) -> dict[str, Any]:
        """把书级分章摘要与总体故事流程写进数据库（幂等，不调模型）。"""
        best = self._best_chapter_profiles(material_id)
        for profile in best.values():
            self._save_book_chapter_summary(profile)

        material = self.material_store.get_material(material_id)
        title = title or (material.title if material is not None else "")
        chapters = self.store.list_book_chapter_summaries(material_id)
        existing = self.store.get_book_story_flow(material_id)

        final_synopsis = (synopsis or "").strip()
        if not final_synopsis and existing is not None:
            final_synopsis = (existing.synopsis or "").strip()
        if not final_synopsis and material is not None:
            final_synopsis = (material.summary or "").strip()
        if not final_synopsis:
            final_synopsis = self._book_synopsis_fallback(material_id)

        points = [p.strip() for p in (key_points or []) if (p or "").strip()]
        if not points and existing is not None:
            points = [p.strip() for p in existing.key_points if (p or "").strip()]
        if not points:
            points = [
                (
                    f"第{c.chapter_no}章"
                    + (f"（{c.chapter_title}）" if c.chapter_title else "")
                    + f"：{c.turning_point}"
                )
                for c in chapters
                if (c.turning_point or "").strip()
            ]

        if final_synopsis or points or chapters:
            self.store.upsert_book_story_flow(
                BookStoryFlow(
                    material_id=material_id,
                    title=title,
                    synopsis=final_synopsis,
                    key_points=points,
                    updated_at=_now(),
                )
            )
        return self.book_story(material_id, sync=False)

    def book_story(
        self, material_id: str, sync: bool = True
    ) -> dict[str, Any]:
        """读取一本书的分章故事摘要与总体故事流程；缺失时从档案回填。"""
        chapters = self.store.list_book_chapter_summaries(material_id)
        flow = self.store.get_book_story_flow(material_id)
        if sync and not chapters:
            return self.sync_book_story(material_id)
        if sync and (flow is None or not flow.key_points):
            return self.sync_book_story(material_id)
        material = self.material_store.get_material(material_id)
        if flow is None:
            flow = BookStoryFlow(
                material_id=material_id,
                title=material.title if material is not None else "",
                synopsis=(material.summary if material is not None else "") or "",
            )
        return {
            "flow": flow.model_dump(mode="json"),
            "chapters": [c.model_dump(mode="json") for c in chapters],
        }

    def _write_facts(
        self,
        character_id: str,
        material_id: str,
        aggregated: dict[str, list[dict[str, Any]]],
    ) -> list[ExtractedFact]:
        """把聚合结果写成事实（``source_kind='scan'``）。

        与 IS-13 完全同构 → 人物卡编译、合并预览、
        人工确认保存全部复用。

        **先清后写**：重跑要把上一轮的扫描结果换掉，
        否则两轮的条目会叠加（标题不同就都留着），
        用户看到的是「抽了两次的混合物」。
        """
        self.material_store.delete_facts(
            character_id,
            material_id=material_id,
            source_kind=SCAN_SOURCE_KIND,
        )
        facts: list[ExtractedFact] = []
        for category, items in aggregated.items():
            if category in ("weak", "_meta"):
                continue
            for item in items:
                title = (item.get("title") or "").strip()
                if not title:
                    continue
                detail = (item.get("detail") or "").strip()
                evidence = []
                seen: set[str] = set()
                for ev in item.get("evidence") or []:
                    quote = (ev.get("quote") or "").strip()
                    if not quote or quote in seen:
                        continue
                    seen.add(quote)
                    evidence.append(
                        {"quote": quote, "source": ev.get("source", "")}
                    )
                    if len(evidence) >= 3:
                        break
                extra = ""
                chapters = item.get("chapters") or []
                if chapters:
                    extra += f"（复现于 {len(chapters)} 章）"
                facts.append(
                    ExtractedFact(
                        fact_id=_fact_id(character_id, category, title),
                        character_id=character_id,
                        material_id=material_id,
                        category=category,
                        title=title,
                        detail=detail + extra,
                        evidence=evidence,
                        source_kind=SCAN_SOURCE_KIND,
                    )
                )
        if facts:
            self.material_store.add_facts(facts)
        return facts

    # ── 辅助 ───────────────────────────────────
    def _empty_kinds(self, counts: dict[str, int]) -> list[dict[str, Any]]:
        """哪些 kind 一条都没抽到。

        这**不等于**「书里没有」——
        可能是模型没写，也可能是这一章本来就没有。
        报告里要分开，否则用户会误读。
        """
        from digital_person.contracts.chapter_profile import ObservationKind

        out = []
        for kind in ObservationKind:
            if not counts.get(kind.value, 0):
                out.append(
                    {
                        "kind": kind.value,
                        "label": KIND_LABELS.get(kind.value, kind.value),
                        "error": "所有章节都没有产出这一类",
                    }
                )
        return out
