"""Web 服务端 —— 把 IS-05 适配到 HTTP。

设计要点：

1. **只做适配，不做编排**。所有业务逻辑都在 IS 层（core/integration）；
   本模块只负责 HTTP 语义：路由、请求校验、响应整形、流式传输。
2. **零构建前端**。静态资源是纯 HTML/CSS/JS，不需要 npm、不需要打包，
   整个 UI 可以直接随 Python 包分发。
3. **SSE 而非 WebSocket**。服务端→客户端是单向的（对话结果、故事事件），
   SSE 在 HTTP/1.1 下更简单、自带重连、无需额外依赖。
4. **默认离线可跑**。用 Mock Provider 装配，无 API Key 也能完整演示。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from digital_person.app.container import Application
from digital_person.app.real import build_real_application
from digital_person.contracts.events import EventType
from digital_person.contracts.output import CharacterOutput

def _resolve_static_dir() -> Path:
    """定位前端静态资源目录。

    两种分发形态都要支持：

    1. **普通安装**（wheel / 源码）：资源在包内 ``web/static/``，
       路径就是 ``Path(__file__).parent / "static"``。
    2. **PyInstaller 单文件**：资源被解包到临时目录 ``sys._MEIPASS``，
       此时 ``__file__`` 指向解包后的临时路径，具体层级取决于
       ``--add-data`` 的目标目录，因此优先找 ``_MEIPASS`` 下的副本。
    """
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            for rel in (
                Path("src") / "digital_person" / "web" / "static",
                Path("digital_person") / "web" / "static",
                Path("static"),
            ):
                candidate = Path(meipass) / rel
                if candidate.is_dir():
                    return candidate
    return Path(__file__).parent / "static"


STATIC_DIR = _resolve_static_dir()

# 前端资源清单——安装完整性自检的依据。
# 这些文件必须随 wheel 一起分发，否则 UI 启动后页面是 404。
REQUIRED_ASSETS = ("index.html", "app.js", "style.css")


def missing_assets() -> list[str]:
    """返回缺失的前端资源名；完整时返回空列表。"""
    return [name for name in REQUIRED_ASSETS if not (STATIC_DIR / name).is_file()]


def asset_path(name: str) -> Path:
    """前端资源的绝对路径。"""
    return STATIC_DIR / name

DEFAULT_API_KEY = os.getenv("DIGITAL_PERSON_API_KEY", "dev-key")


# ── SSE 辅助 ────────────────────────────────────────
def _sse(event: str, data: Any) -> str:
    """格式化一条 SSE 消息。"""
    payload = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {payload}\n\n"


def _check_key(x_api_key: str | None, expected: str) -> None:
    """鉴权。

    开发模式下用固定 key；生产应替换为真正的身份校验（FS-08 可扩展）。

    EventSource 无法设置自定义 header，因此 `/api/events` 额外支持
    ``?api_key=`` 查询参数。其余接口用 ``X-API-Key`` 头。
    """
    if expected and x_api_key != expected:
        raise HTTPException(status_code=401, detail="API Key 无效")


# ── 应用工厂 ────────────────────────────────────────
def create_app(application: Application | None = None, api_key: str = DEFAULT_API_KEY) -> FastAPI:
    """创建 FastAPI 应用。

    application=None 时自动探测真实模型，未配置 Key 则回退到 Mock（离线可跑）。
    """
    if application is None:
        application, _settings = build_real_application()

    api = FastAPI(title="Digital Person", version="0.1.0", docs_url="/api/docs")

    def key_of(x_api_key: str | None) -> str:
        _check_key(x_api_key, api_key)
        return x_api_key or ""

    # ── 静态资源 ──────────────────────────────────
    if STATIC_DIR.is_dir():
        api.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    @api.get("/")
    async def index() -> FileResponse:
        return FileResponse(asset_path("index.html"))

    # ── 人物卡 ────────────────────────────────────
    @api.get("/api/characters")
    async def list_characters(x_api_key: str | None = Header(None)) -> list[dict[str, Any]]:
        key_of(x_api_key)
        return [
            {
                "character_id": c.meta.character_id,
                "name": c.meta.name,
                "aliases": c.meta.aliases,
                "source_works": c.meta.source_works,
                "summary": c.core_traits.summary,
                "snapshot": c.meta.snapshot,
            }
            for c in application.cards.list_all()
        ]

    @api.get("/api/characters/{character_id}")
    async def get_character(
        character_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        key_of(x_api_key)
        card = application.cards.get(character_id)
        if card is None:
            raise HTTPException(status_code=404, detail=f"人物不存在: {character_id}")
        return card.model_dump(mode="json")

    # ── 人物提取 / 人物档案 / 著作详情 ──────────────
    @api.get("/api/character-profiles")
    async def list_character_profiles(
        x_api_key: str | None = Header(None),
    ) -> list[dict[str, Any]]:
        """第 1 步「人物提取」：可用人物卡列表。

        每条含：性格 / 背景 / 重大的人生事件 / 重大的成就 / 来自哪些作品——
        让人一眼认出这是谁。
        """
        key_of(x_api_key)
        return application.profiles.list_profiles()

    @api.get("/api/characters/{character_id}/profile")
    async def get_character_profile(
        character_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """第 2 步「人物档案」：简历 / 性格特点 / 长处 / 短处 / 生活年代。"""
        key_of(x_api_key)
        try:
            return application.profiles.profile(character_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/characters/{character_id}/works")
    async def get_character_works(
        character_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """点「详情」后展开的著作相关内容。

        回答「证据在原著哪里」：来源作品、原文语例及其出处、知识领域与证据。
        """
        key_of(x_api_key)
        try:
            return application.profiles.works_detail(character_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── 人物库：添加 / 删除 / 作品 / RAG 抽取 ──────
    @api.get("/api/library/characters")
    async def library_list(x_api_key: str | None = Header(None)) -> list[dict[str, Any]]:
        """人物库列表（精简）：名称 / 角色 / 国家 / 来自作品。"""
        key_of(x_api_key)
        return application.ingestion.list_characters()

    @api.post("/api/library/characters")
    async def library_create(
        body: dict[str, Any], x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """添加人物。"""
        key_of(x_api_key)
        name = (body.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=400, detail="人物名称不能为空")
        try:
            return application.ingestion.create_character(
                name=name,
                role=(body.get("role") or None),
                nation=(body.get("nation") or None),
                aliases=list(body.get("aliases") or []),
                author=(body.get("author") or None),
                notes=(body.get("notes") or None),
                character_id=(body.get("character_id") or None),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/library/characters/{character_id}")
    async def library_detail(
        character_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """「添加人物」详情页：条目 + 作品 + 抽取结果 + 预览人设卡。"""
        key_of(x_api_key)
        try:
            data = application.ingestion.detail(character_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        # 关系图谱：只给「有哪些书 + 各几条边」，图本身按需单独取。
        data["relation_works"] = application.relations.works(character_id)
        return data

    @api.delete("/api/library/characters/{character_id}")
    async def library_delete(
        character_id: str,
        keep_card: bool = False,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """删除人物（级联删除作品、分块、抽取事实与已发布的人物卡）。

        `keep_card=true` 时保留已发布的人物卡——只清草稿区。
        """
        key_of(x_api_key)
        ok = application.ingestion.delete_character(character_id, keep_card=keep_card)
        if not ok:
            raise HTTPException(status_code=404, detail=f"人物不存在: {character_id}")
        return {"deleted": character_id, "card_kept": keep_card}

    @api.post("/api/library/characters/{character_id}/works")
    async def library_add_work(
        character_id: str,
        body: dict[str, Any],
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """添加作品，并立即切块入库（RAG ingest）。"""
        key_of(x_api_key)
        title = (body.get("title") or "").strip()
        if not title:
            raise HTTPException(status_code=400, detail="作品标题不能为空")
        try:
            return application.ingestion.add_work(
                character_id=character_id,
                title=title,
                content=body.get("content") or "",
                author=(body.get("author") or None),
                nation=(body.get("nation") or None),
                year=(body.get("year") or None),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.delete("/api/library/works/{work_id}")
    async def library_delete_work(
        work_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """删除作品及其分块。"""
        key_of(x_api_key)
        ok = application.ingestion.delete_work(work_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"作品不存在: {work_id}")
        return {"deleted": work_id}

    @api.post("/api/library/characters/{character_id}/extract")
    async def library_extract(
        character_id: str,
        body: dict[str, Any] | None = None,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """RAG 抽取：性格 / 案例 / 知识 / 经验。"""
        key_of(x_api_key)
        body = body or {}
        try:
            return await application.ingestion.extract(
                character_id,
                categories=list(body.get("categories") or []) or None,
                top_k=int(body.get("top_k") or 6),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/library/characters/{character_id}/extract-library")
    async def library_extract_from_library(
        character_id: str,
        body: dict[str, Any] | None = None,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """从资料库抽取：人物八维度 + 故事梗概。

        与 ``/extract`` 的区别是检索范围——这里搜的是**整个资料库**
        （除非 ``material_ids`` 指定了具体资料），
        不限于该人物已关联的资料。

        ``replace=true`` = 「重新提取」：先清掉资料库通道的旧抽取结果再抽，
        不带这个参数则是追加。
        """
        key_of(x_api_key)
        body = body or {}
        try:
            return await application.ingestion.extract_from_library(
                character_id,
                categories=list(body.get("categories") or []) or None,
                top_k=int(body.get("top_k") or 6),
                material_ids=list(body.get("material_ids") or []) or None,
                replace=bool(body.get("replace", False)),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/library/characters/{character_id}/save-extracted")
    async def library_save_extracted(
        character_id: str,
        body: dict[str, Any] | None = None,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """把用户**逐条确认过**的抽取结果写进人物卡。落库。

        body: ``{"items": [{"category", "title", "detail", "evidence": [...]}]}``

        不调大模型——写进去的就是页面上看到的那些。
        """
        key_of(x_api_key)
        body = body or {}
        items = list(body.get("items") or [])
        try:
            return application.ingestion.save_extracted(character_id, items)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/library/characters/{character_id}/merge-preview")
    async def library_merge_preview(
        character_id: str,
        material_id: str | None = Query(None),
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """合并预览：用大模型把抽取结果并进人物卡，**不落库**。

        返回各维度的「修改前 / 修改后 / 新增了什么」，
        以及所选书的整本书关系图谱（``relation_graph``）。
        """
        key_of(x_api_key)
        try:
            return await application.ingestion.merge_preview(
                character_id, material_id=material_id
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/library/characters/{character_id}/merge")
    async def library_merge_apply(
        character_id: str,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """确认合并：把合并结果写回人物卡库。"""
        key_of(x_api_key)
        try:
            return await application.ingestion.merge_apply(character_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/library/characters/{character_id}/publish")
    async def library_publish(
        character_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """把抽取结果编译成人物卡并发布。"""
        key_of(x_api_key)
        try:
            return application.ingestion.publish(character_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ── 深度扫描：通读全书 → 事件账本 → 归纳 ──────
    #
    # 两条链路（``scan_pipeline`` feature flag 切换）：
    #   chapter = 章节优先（IS-14）：每章一次调用产出全部维度，跨章聚合是规则
    #   event   = 事件优先（IS-13）：事件账本 + 8 次全局归纳
    #
    # 前端零改动——两条链路的 job 字段兼容（status / coverage）。
    @api.post("/api/library/characters/{character_id}/scan")
    async def library_scan_start(
        character_id: str,
        body: dict[str, Any] | None = None,
        x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """启动深度扫描。

        扫描是**后台任务**（20+ 次模型调用，墙钟 5~6 分钟），
        所以这里立刻返回 job 句柄，进度走 SSE。
        """
        key_of(x_api_key)
        body = body or {}
        material_ids = list(body.get("material_ids") or []) or None
        if application.config.scan_pipeline == "chapter":
            job = application.chapter_profile.start(
                character_id, material_ids=material_ids
            )
            return job.to_dict()
        job = application.scan.start(character_id, material_ids=material_ids)
        return job.model_dump()

    @api.get("/api/library/characters/{character_id}/scan")
    async def library_scan_latest(
        character_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """最近一次扫描的进度 + 覆盖度。"""
        key_of(x_api_key)
        if application.config.scan_pipeline == "chapter":
            job = application.chapter_profile.latest_job(character_id)
            if job is None:
                return {"job": None, "coverage": None}
            return job.to_dict()
        job = application.scan.latest_job(character_id)
        if job is None:
            return {"job": None, "coverage": None}
        return job.model_dump()

    @api.get("/api/library/characters/{character_id}/scan/digests")
    async def library_scan_digests(
        character_id: str,
        material_id: str | None = None,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """章级数据 —— 每章的摘要 / 档案。

        两条链路的章级产物形态不同，这里一起返回，前端按需渲染：

        - ``digests``：事件优先链路（IS-13）的章级摘要
          —— 每章的故事 / 对话 / 行动。
        - ``profiles``：章节优先链路（IS-14）的章级档案
          —— 每章的故事脉络 + 语言/思考/行为习惯 + 三观。

        单独暴露出来是为了让人能核对：
        结论对不对，取决于它上游的章级数据对不对。
        """
        key_of(x_api_key)
        digests = application.scan_store.list_digests(character_id, material_id)
        profiles = application.chapter_profile_store.list_profiles(
            character_id, material_id
        )
        # 观察项在另一张表，list_profiles 不装配——
        # 必须按章号取来对号。早期版本直接读 p.observations，
        # 永远是空数组：前端章级档案只剩故事线，观察项全部不可见。
        # （观察项契约不带章号，改契约要波及校验器；
        #   按章查走 idx_obs_chapter 索引，本地库代价可忽略。）
        profiles = list(profiles)
        obs_by_chapter: dict[int, list] = {}
        for p in profiles:
            obs_by_chapter[p.chapter_no] = (
                application.chapter_profile_store.list_observations_for_chapter(
                    character_id, p.material_id, p.chapter_no
                )
            )
        return {
            "pipeline": application.config.scan_pipeline,
            "digests": [d.model_dump(mode="json") for d in digests],
            "profiles": [
                {
                    **p.model_dump(mode="json"),
                    "observations": [
                        o.model_dump(mode="json")
                        for o in obs_by_chapter.get(p.chapter_no, [])
                    ],
                }
                for p in profiles
            ],
        }

    @api.get("/api/library/characters/{character_id}/scan/{job_id}")
    async def library_scan_job(
        character_id: str,
        job_id: str,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """指定扫描任务的进度 + 覆盖度。

        job_id 前缀决定链路：``scan_`` = 事件优先，``profile_`` = 章节优先。
        """
        key_of(x_api_key)
        if job_id.startswith("profile_"):
            job = application.chapter_profile.job(job_id)
            if job is None or job.character_id != character_id:
                raise HTTPException(
                    status_code=404, detail=f"扫描任务不存在: {job_id}"
                )
            return job.to_dict()
        job = application.scan.job(job_id)
        if job is None or job.character_id != character_id:
            raise HTTPException(status_code=404, detail=f"扫描任务不存在: {job_id}")
        return job.model_dump()

    @api.get("/api/library/characters/{character_id}/scan/{job_id}/stream")
    async def library_scan_stream(
        request: Request,
        character_id: str,
        job_id: str,
        api_key_q: str | None = Query(None, alias="api_key"),
        x_api_key: str | None = Header(None),
    ) -> Any:
        """扫描进度 SSE。

        事件：``scan.started`` / ``scan.batch_ok`` / ``scan.batch_cached`` /
        ``scan.material_started`` / ``scan.digest_started`` /
        ``scan.chapter_digest`` / ``scan.digest_cached`` / ``scan.digest_done`` /
        ``scan.finished`` / ``scan.failed``。

        EventSource 不能设 header，所以 key 优先从 query 取——
        只认 header 的话，前端的 EventSource 会收到 401，
        扫描进度条就永远停在「正在启动…」。
        """
        _check_key(api_key_q or x_api_key, api_key)
        is_chapter = job_id.startswith("profile_")
        if is_chapter:
            job = application.chapter_profile.job(job_id)
        else:
            job = application.scan.job(job_id)
        if job is None or job.character_id != character_id:
            raise HTTPException(status_code=404, detail=f"扫描任务不存在: {job_id}")

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def listener(payload: dict[str, Any]) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, payload)

        if is_chapter:
            application.chapter_profile.subscribe(job_id, listener)
        else:
            application.scan.subscribe(job_id, listener)
        try:
            async def gen() -> Any:
                yield _sse("scan.started", {"job_id": job_id})
                # 已经跑完的任务，直接把终态推出去
                if job.status in ("done", "failed"):
                    yield _sse(
                        "scan.finished" if job.status == "done" else "scan.failed",
                        job.to_dict() if is_chapter else job.model_dump(),
                    )
                    return
                while True:
                    try:
                        payload = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except asyncio.TimeoutError:
                        yield _sse("scan.ping", {"job_id": job_id})
                        current = (
                            application.chapter_profile.job(job_id)
                            if is_chapter
                            else application.scan.job(job_id)
                        )
                        if current and current.status in ("done", "failed"):
                            yield _sse(
                                "scan.finished"
                                if current.status == "done"
                                else "scan.failed",
                                current.to_dict()
                                if is_chapter
                                else current.model_dump(),
                            )
                            return
                        continue
                    event = str(payload.get("event") or "scan.progress")
                    yield _sse(event, payload)
                    if event in ("scan.finished", "scan.failed"):
                        return

            return StreamingResponse(
                gen(),
                media_type="text/event-stream",
                headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
            )
        finally:
            application.scan.unsubscribe(job_id, listener)

    @api.get("/api/library/characters/{character_id}/events")
    async def library_events(
        character_id: str,
        kind: str | None = Query(None),
        material_id: str | None = Query(None),
        limit: int = Query(200, ge=1, le=2000),
        offset: int = Query(0, ge=0),
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """事件账本——扫描的中间产物，可逐条核对。"""
        key_of(x_api_key)
        events = application.scan_store.list_events(
            character_id,
            kind=kind,
            material_id=material_id,
            limit=limit,
            offset=offset,
        )
        return {
            "events": [ev.model_dump() for ev in events],
            "total": application.scan_store.count_events(character_id),
        }

    @api.get("/api/library/characters/{character_id}/scenes")
    async def library_scenes(
        character_id: str,
        material_id: str | None = Query(None),
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """场景树 + 出场索引。"""
        key_of(x_api_key)
        scenes = application.scan_store.list_scenes(
            material_id=material_id, character_id=character_id
        )
        rows = application.scan_store.list_character_scenes(
            character_id=character_id, material_id=material_id
        )
        by_id = {row.scene_id: row for row in rows}
        return {
            "scenes": [
                {
                    "scene_id": s.scene_id,
                    "material_id": s.material_id,
                    "chapter_no": s.chapter_no,
                    "chapter_title": s.chapter_title,
                    "seq": s.seq,
                    "chars": len(s.text),
                    "mention_count": by_id[s.scene_id].mention_count
                    if s.scene_id in by_id
                    else 0,
                    "confidence": by_id[s.scene_id].confidence
                    if s.scene_id in by_id
                    else "",
                    "role": by_id[s.scene_id].role if s.scene_id in by_id else "",
                }
                for s in scenes
            ],
            "total": len(scenes),
        }

    @api.delete("/api/library/characters/{character_id}/scan")
    async def library_scan_clear(
        character_id: str,
        material_id: str | None = Query(None),
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """清空扫描结果（只清 scan 通道，不碰另外两条抽取通道）。

        两条链路的产物都清——用户看到的是「扫描结果」这个整体，
        不该关心底下走的是哪条链路。
        """
        key_of(x_api_key)
        removed = application.scan.clear(character_id, material_id=material_id)
        profile_store = application.chapter_profile_store
        cleared_mids = {
            p.material_id
            for p in profile_store.list_profiles(character_id, material_id)
        }
        profiles = profile_store.delete_profiles(
            character_id, material_id=material_id
        )
        for mid in cleared_mids:
            if not profile_store.list_profiles_for_material(mid):
                profile_store.delete_book_story(mid)
        if material_id:
            application.relation_store.delete_material(material_id)
        else:
            application.relation_store.delete_character(character_id)
        application.relations.invalidate()
        return {
            "deleted_events": removed,
            "deleted_profiles": profiles,
            "character_id": character_id,
        }

    # ── 人物关系图谱 ──────────────────────────
    @api.get("/api/library/characters/{character_id}/relations")
    async def library_relations(
        character_id: str,
        material_id: str | None = Query(None),
        at_chapter: int = Query(0),
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """某一章时点的关系图快照。

        ``at_chapter`` 为空 / 0 表示书末（最新状态）。
        拖动时间轴就是在换这个参数——不需要重放历史。
        """
        key_of(x_api_key)
        try:
            return application.relations.graph(
                character_id, material_id=material_id, at_chapter=at_chapter
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/library/characters/{character_id}/relations/history")
    async def library_relation_history(
        character_id: str,
        material_id: str = Query(...),
        target_name: str = Query(...),
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """一条关系的完整历史（边详情用）。"""
        key_of(x_api_key)
        try:
            return application.relations.history(
                character_id, material_id, target_name
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/library/characters/{character_id}/relations/rebuild")
    async def library_relations_rebuild(
        character_id: str,
        body: dict[str, Any] | None = None,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """只重算关系状态（纯规则，秒级），不调模型、不重扫。"""
        key_of(x_api_key)
        material_id = (body or {}).get("material_id") or None
        try:
            return application.relations.rebuild(character_id, material_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── 资料管理：上传书籍 / 列表 / 详情 / 关联 ────
    @api.get("/api/materials")
    async def material_list(
        character_id: str | None = Query(None),
        category: str | None = Query(None),
        x_api_key: str | None = Header(None),
    ) -> list[dict[str, Any]]:
        """资料列表：书籍 / 文章 / 剧本。"""
        key_of(x_api_key)
        return application.material_service.list_materials(
            character_id=character_id, category=category
        )

    @api.post("/api/materials")
    async def material_upload(
        body: dict[str, Any], x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """上传资料（书籍）。

        两种来源：直接给 ``content`` 正文，或给 ``content_base64`` 文件内容。
        """
        key_of(x_api_key)
        title = (body.get("title") or "").strip()
        content = body.get("content") or ""
        file_bytes: bytes | None = None
        file_name = body.get("file_name") or None
        raw = body.get("content_base64")
        if raw:
            import base64

            try:
                file_bytes = base64.b64decode(raw, validate=False)
            except Exception as exc:  # noqa: BLE001
                raise HTTPException(status_code=400, detail="文件内容不是合法 Base64") from exc
            if not file_name:
                file_name = body.get("file_name") or "upload.bin"
        try:
            return application.material_service.upload(
                title=title,
                content=content,
                author=(body.get("author") or None),
                category=(body.get("category") or "book"),
                nation=(body.get("nation") or None),
                year=(body.get("year") or None),
                language=(body.get("language") or None),
                file_name=file_name,
                file_bytes=file_bytes,
                character_ids=list(body.get("character_ids") or []),
                auto_chunk=bool(body.get("auto_chunk", True)),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.get("/api/materials/{material_id}")
    async def material_detail(
        material_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """资料详情：正文预览 + 分块 + 关联人物。"""
        key_of(x_api_key)
        try:
            return application.material_service.detail(material_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.delete("/api/materials/{material_id}")
    async def material_delete(
        material_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """删除资料（级联删除分块 / 关联 / 抽取事实 / 落盘文件）。"""
        key_of(x_api_key)
        ok = application.material_service.delete_material(material_id)
        if not ok:
            raise HTTPException(status_code=404, detail=f"资料不存在: {material_id}")
        application.relations.invalidate()
        return {"ok": True, "material_id": material_id}

    @api.post("/api/materials/{material_id}/characters")
    async def material_link_character(
        material_id: str,
        body: dict[str, Any],
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """把资料关联到人物。"""
        key_of(x_api_key)
        character_id = (body.get("character_id") or "").strip()
        if not character_id:
            raise HTTPException(status_code=400, detail="需要 character_id")
        try:
            return application.material_service.link_character(material_id, character_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.delete("/api/materials/{material_id}/characters/{character_id}")
    async def material_unlink_character(
        material_id: str,
        character_id: str,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """解除资料与人物的关联。"""
        key_of(x_api_key)
        try:
            return application.material_service.unlink_character(material_id, character_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    # ── 单人对话 ──────────────────────────────────
    @api.post("/api/chat")
    async def chat(
        body: dict[str, Any], x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        key_of(x_api_key)
        character_id = body.get("character_id", "")
        message = body.get("message", "")
        if not character_id or not message:
            raise HTTPException(status_code=400, detail="需要 character_id 与 message")
        try:
            output = await application.interaction.chat(character_id, message)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except PermissionError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return output.model_dump(mode="json")

    @api.post("/api/chat/stream")
    async def chat_stream(
        body: dict[str, Any], x_api_key: str | None = Header(None)
    ) -> StreamingResponse:
        """分阶段流式对话。

        结构化输出是整体 JSON，无法 token 级流式；但可以**分阶段推送**，
        让用户看到"思考中 → 内心 → 对白 → 行动 → 情绪"的推进过程。
        """
        key_of(x_api_key)
        character_id = body.get("character_id", "")
        message = body.get("message", "")
        if not character_id or not message:
            raise HTTPException(status_code=400, detail="需要 character_id 与 message")

        async def gen() -> AsyncIterator[str]:
            yield _sse("status", {"stage": "thinking", "message": "人物正在思考…"})
            try:
                output = await application.interaction.chat(character_id, message)
            except KeyError:
                yield _sse("error", {"message": f"人物不存在: {character_id}"})
                return
            except PermissionError as exc:
                yield _sse("error", {"message": str(exc)})
                return
            except Exception as exc:  # noqa: BLE001
                yield _sse("error", {"message": f"生成失败: {exc}"})
                return

            data = output.model_dump(mode="json")
            # 分阶段推送，让前端可以逐块渲染
            for stage, key in (
                ("thought", "inner_thought"),
                ("dialogue", "dialogue"),
                ("action", "action"),
                ("emotion", "emotion"),
            ):
                if data.get(key):
                    yield _sse(stage, data[key])
            yield _sse("done", data)

        return StreamingResponse(gen(), media_type="text/event-stream")

    # ── 故事背景（引导流程第 2 步）───────────────
    @api.get("/api/scenarios")
    async def list_scenarios(x_api_key: str | None = Header(None)) -> list[dict[str, Any]]:
        key_of(x_api_key)
        return application.catalog.list_all()

    @api.get("/api/scenarios/{scenario_id}")
    async def get_scenario(
        scenario_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        key_of(x_api_key)
        item = application.catalog.get(scenario_id)
        if item is None:
            raise HTTPException(status_code=404, detail=f"故事背景不存在: {scenario_id}")
        return item

    # ── 故事演绎 ──────────────────────────────────
    @api.post("/api/story")
    async def create_story(
        body: dict[str, Any], x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        key_of(x_api_key)
        characters = body.get("characters") or []
        if not characters:
            raise HTTPException(status_code=400, detail="至少需要一个人物")
        from digital_person.contracts.world import Scene, StorySpec

        # 引导流程第 2 步：选了故事背景就用背景的设定做底，用户输入优先覆盖
        scenario_id = body.get("scenario_id")
        scenario = application.catalog.get(scenario_id) if scenario_id else None

        title = body.get("title") or (scenario or {}).get("title") or "东方快车谋杀案"
        goal = body.get("goal") or (scenario or {}).get("goal") or "找出真凶"
        place = (scenario or {}).get("place") or "东方快车 · 餐车"
        time = (scenario or {}).get("time") or "午夜过后"
        weather = (scenario or {}).get("weather") or "暴雪，列车被困"
        description = (scenario or {}).get("description") or None
        rules = (
            body.get("narrative_rules")
            or (scenario or {}).get("narrative_rules")
            or ["尊重原作核心诡计", "允许因侦探介入而产生偏差"]
        )
        template = (
            body.get("beat_template")
            or (scenario or {}).get("beat_template")
            or "default"
        )
        policy = (
            body.get("evidence_policy")
            or (scenario or {}).get("evidence_policy")
            or "shared"
        )

        spec = StorySpec.model_validate(
            {
                "title": title,
                "goal": goal,
                "character_ids": characters,
                "opening_scene": Scene.model_validate(
                    body.get("scene")
                    or {
                        "place": place,
                        "time": time,
                        "weather": weather,
                        "description": description,
                        "present_characters": [],
                    }
                ),
                "narrative_rules": rules,
                "allow_canon_deviation": bool(body.get("allow_canon_deviation", True)),
                "beat_template": template,
                "scenario_id": scenario_id,
                "evidence_policy": policy,
            }
        )
        try:
            state = await application.story.create(spec)
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {
            "story_id": state.story_id,
            "scene": state.scene.model_dump(mode="json"),
            "beat_index": state.beat_index,
            "beat_template": state.beat_template,
            "total_beats": application.beats.total(state.beat_template),
            "scenario_id": state.scenario_id,
            "evidence_policy": state.evidence_policy,
            "chapters": application.story.chapters(state.story_id),
            "panels": application.story.panels(state.story_id),
        }

    @api.post("/api/story/{story_id}/step")
    async def story_step(
        story_id: str,
        body: dict[str, Any] | None = None,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        key_of(x_api_key)
        user_input = (body or {}).get("user_input")
        try:
            state = await application.story.step(story_id, user_input)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        return {
            "story_id": state.story_id,
            "beat_index": state.beat_index,
            "scene": state.scene.model_dump(mode="json"),
            "facts": state.fact_texts(),
            "clues": [c.model_dump(mode="json") for c in state.clues],
            "chapters": application.story.chapters(story_id),
            "panels": application.story.panels(story_id),
            "events": application.story.step_events(story_id),
        }

    @api.post("/api/story/{story_id}/next-chapter")
    async def story_next_chapter(
        story_id: str,
        body: dict[str, Any] | None = None,
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """推进到下一章（可多轮），返回本轮新增发言。"""
        key_of(x_api_key)
        max_turns = int((body or {}).get("max_turns") or 6)
        try:
            return await application.story.advance_to_next_chapter(story_id, max_turns)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/story/{story_id}/chapters")
    async def story_chapters(
        story_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """章节清单 —— 引导流程按章节推进的导航数据。"""
        key_of(x_api_key)
        try:
            return {
                "story_id": story_id,
                "chapters": application.story.chapters(story_id),
                "panels": application.story.panels(story_id),
            }
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/story/{story_id}/script")
    async def story_script(
        story_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        key_of(x_api_key)
        try:
            return {"script": application.story.render(story_id)}
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.get("/api/story/{story_id}/stream")
    async def story_stream(
        request: Request,
        story_id: str,
        api_key_q: str | None = Query(None, alias="api_key"),
    ) -> StreamingResponse:
        """单个故事的实时事件流（SSE）。

        真实模型下一章要演几十秒，没有流式反馈的话界面会一直空着。
        这里把 IS-06 的事件队列**按 story_id 过滤**后推给前端，
        前端就能边生成边显示台词，而不是等整章演完才刷新。

        EventSource 不能设 header，所以 key 从 query 取。
        """
        _check_key(api_key_q or request.headers.get("X-API-Key"), api_key)
        try:
            application.world.require(story_id)  # 不存在则 404
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        queue = application.realtime.subscribe()

        async def gen() -> AsyncIterator[str]:
            try:
                while True:
                    event = await application.realtime.next(queue, timeout=15.0)
                    if event is None:
                        yield ": keep-alive\n\n"
                        continue
                    if event.story_id and event.story_id != story_id:
                        continue
                    yield _sse("domain", event.model_dump(mode="json"))
            except asyncio.CancelledError:  # 客户端断开
                raise
            finally:
                application.realtime.unsubscribe(queue)

        return StreamingResponse(gen(), media_type="text/event-stream")

    # ── 实时事件流（IS-06）────────────────────────
    @api.get("/api/events")
    async def events(
        request: Request,
        api_key_q: str | None = Query(None, alias="api_key"),
    ) -> StreamingResponse:
        """订阅领域事件流。

        直接复用 IS-06 的 `RealtimeStreamService`——它已经把事件总线的
        订阅转成了 asyncio 队列，这里只做 SSE 序列化。

        EventSource 不能设 header，所以 key 从 query 取。
        """
        _check_key(api_key_q or request.headers.get("X-API-Key"), api_key)
        queue = application.realtime.subscribe()

        async def gen() -> AsyncIterator[str]:
            try:
                while True:
                    event = await application.realtime.next(queue, timeout=15.0)
                    if event is None:
                        # 心跳，避免代理层掐断空闲连接
                        yield ": keep-alive\n\n"
                        continue
                    yield _sse("domain", event.model_dump(mode="json"))
            except asyncio.CancelledError:  # 客户端断开
                raise
            finally:
                application.realtime.unsubscribe(queue)

        return StreamingResponse(gen(), media_type="text/event-stream")

    # ── 审核台（IS-14）───────────────────────────
    @api.get("/api/review/queue")
    async def review_queue(x_api_key: str | None = Header(None)) -> list[dict[str, Any]]:
        """待审队列：暂停中的蒸馏实例。"""
        key_of(x_api_key)
        return application.review_console.queue()

    @api.get("/api/review/{instance_id}")
    async def review_detail(
        instance_id: str, x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """待审项详情：人物卡全文 + 评测 + 审核意见。"""
        key_of(x_api_key)
        try:
            return application.review_console.detail(instance_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @api.post("/api/review/start")
    async def review_start(
        body: dict[str, Any], x_api_key: str | None = Header(None)
    ) -> dict[str, Any]:
        """发起一次待人工审核的蒸馏。"""
        key_of(x_api_key)
        try:
            return await application.review_console.start(
                work=(body.get("work") or "").strip(),
                character_name=(body.get("character_name") or "").strip(),
                text=(body.get("text") or ""),
                author=(body.get("author") or None),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except RuntimeError as exc:
            # 模型调用失败（额度 / 限流 / 超时）——给一句人话，而不是 500 堆栈。
            raise HTTPException(status_code=502, detail=f"模型调用失败：{exc}") from exc

    @api.post("/api/review/{instance_id}/comment")
    async def review_comment(
        instance_id: str,
        body: dict[str, Any],
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """只留一条审核意见。"""
        key_of(x_api_key)
        try:
            return application.review_console.comment(
                instance_id=instance_id,
                reviewer=(body.get("reviewer") or "审核员"),
                comment=(body.get("comment") or ""),
                dimension=(body.get("dimension") or "overall"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/review/{instance_id}/approve")
    async def review_approve(
        instance_id: str,
        body: dict[str, Any],
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """通过审核，让流水线继续（可能还需再判一次回测）。"""
        key_of(x_api_key)
        try:
            return await application.review_console.approve(
                instance_id=instance_id,
                reviewer=(body.get("reviewer") or "审核员"),
                comment=(body.get("comment") or ""),
                dimension=(body.get("dimension") or "overall"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @api.post("/api/review/{instance_id}/reject")
    async def review_reject(
        instance_id: str,
        body: dict[str, Any],
        x_api_key: str | None = Header(None),
    ) -> dict[str, Any]:
        """驳回：不发布。"""
        key_of(x_api_key)
        try:
            return application.review_console.reject(
                instance_id=instance_id,
                reviewer=(body.get("reviewer") or "审核员"),
                comment=(body.get("comment") or ""),
                dimension=(body.get("dimension") or "overall"),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    # ── 健康检查 ──────────────────────────────────
    @api.get("/api/health")
    async def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "characters": len(application.cards.list_all()),
            "model": application.flags.get("model_quality"),
        }

    @api.get("/api/options")
    async def options(x_api_key: str | None = Header(None)) -> dict[str, Any]:
        """前端需要的全部可选项。

        前端**不写死**类别、标签、模板这些会变的东西——
        全部由后端下发，后端加一项前端就自动多一项。
        """
        key_of(x_api_key)
        return application.options.list_all()

    @api.exception_handler(KeyError)
    async def key_error_handler(_request: Request, exc: KeyError) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": str(exc)})

    return api


def run_server(
    host: str = "127.0.0.1",
    port: int = 8000,
    application: Application | None = None,
    api_key: str = DEFAULT_API_KEY,
    reload: bool = False,
) -> None:
    """启动 Web 服务。"""
    import uvicorn

    api = create_app(application=application, api_key=api_key)
    uvicorn.run(api, host=host, port=port, log_level="info")
