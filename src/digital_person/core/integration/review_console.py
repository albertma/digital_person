"""IS-15 审核台服务 —— 把「人工审核」从命令行搬到界面。

BU-11 只提供了**记录审核意见**的能力，真正的审核台还差三件事：

1. **队列**：哪些蒸馏产物正等着人看；
2. **详情**：这张卡长什么样、证据够不够、之前别人怎么批的；
3. **决策**：通过 / 驳回 / 只留意见，并且能接着把流水线跑完。

这三件事都写在这一层（IS），web 只做 HTTP 适配——
否则同一份审核逻辑会在 web 与 CLI 里各写一遍，行为必然漂移。

审核台面对的是**暂停中的编排实例**（FS-02 的 checkpoint），
所以它天然是「流水线的一部分」，而不是另起一套状态。
"""

from __future__ import annotations

from typing import Any

from digital_person.contracts.character import CharacterCard
from digital_person.core.bu.corpus import CorpusService
from digital_person.core.bu.character_card import CharacterCardService
from digital_person.core.bu.review import ReviewService
from digital_person.core.fs.orchestration import OrchestrationEngine


class ReviewConsoleService:
    """IS-14 主实现：审核队列 + 详情 + 决策。"""

    #: 蒸馏工作流 id——只有它会产生待审项。
    WORKFLOW_ID = "distillation"

    def __init__(
        self,
        engine: OrchestrationEngine,
        pipeline: Any,
        review: ReviewService,
        cards: CharacterCardService,
        corpus: CorpusService,
    ) -> None:
        self.engine = engine
        self.pipeline = pipeline
        self.review = review
        self.cards = cards
        self.corpus = corpus

    # ── 队列 ─────────────────────────────────────
    def queue(self) -> list[dict[str, Any]]:
        """待审队列：所有暂停中的蒸馏实例。

        已被驳回的条目不再出现——但意见还在 `comments` 里可查。
        """
        items: list[dict[str, Any]] = []
        for instance_id, checkpoint in self.engine.checkpoints.items():
            if checkpoint.workflow_id != self.WORKFLOW_ID:
                continue
            state = checkpoint.state
            if state.get("review_status") == "rejected":
                continue
            if not checkpoint.paused:
                continue
            items.append(self._summary(instance_id, checkpoint))
        items.sort(key=lambda it: it["instance_id"])
        return items

    def _summary(self, instance_id: str, checkpoint: Any) -> dict[str, Any]:
        """队列条目摘要（不返回人物卡全文——详情页再取）。"""
        state = checkpoint.state
        card = state.get("card")
        return {
            "instance_id": instance_id,
            "work": state.get("work") or "",
            "character_name": state.get("character_name") or "",
            "character_id": getattr(getattr(card, "meta", None), "character_id", "") or "",
            "node": checkpoint.node,
            "stage": self._stage(checkpoint.node),
            "summary": getattr(getattr(card, "core_traits", None), "summary", "") or "",
            "evidence_coverage": self._coverage(card),
            "comments": self._count_comments(state),
        }

    @staticmethod
    def _stage(node: str) -> str:
        """暂停节点 → 人话阶段名。"""
        return {
            "review": "待人工审核",
            "evaluate": "回测未达标",
        }.get(node, f"停在 {node}")

    @staticmethod
    def _coverage(card: Any) -> float:
        if card is None:
            return 0.0
        try:
            return float(card.evidence_coverage())
        except Exception:  # pragma: no cover - 卡结构异常时不应让队列崩掉
            return 0.0

    def _card_id(self, state: dict[str, Any]) -> str:
        card = state.get("card")
        return getattr(getattr(card, "meta", None), "character_id", "") or ""

    def _count_comments(self, state: dict[str, Any]) -> int:
        card_id = self._card_id(state)
        if not card_id:
            return 0
        return len(self.review.comments(card_id))

    # ── 详情 ─────────────────────────────────────
    def detail(self, instance_id: str) -> dict[str, Any]:
        """一条待审项的完整详情。"""
        checkpoint = self.engine.checkpoints.get(instance_id)
        if checkpoint is None:
            raise KeyError(f"审核实例不存在: {instance_id}")
        state = checkpoint.state
        card = state.get("card")
        card_id = self._card_id(state)
        report = state.get("report")
        return {
            "instance_id": instance_id,
            "workflow_id": checkpoint.workflow_id,
            "node": checkpoint.node,
            "stage": self._stage(checkpoint.node),
            "paused": checkpoint.paused,
            "work": state.get("work") or "",
            "character_name": state.get("character_name") or "",
            "status": state.get("review_status") or "pending",
            "card": card.model_dump(mode="json") if isinstance(card, CharacterCard) else None,
            "evidence_coverage": self._coverage(card),
            "report": self._report_payload(report),
            "comments": self.review.comments(card_id) if card_id else [],
        }

    @staticmethod
    def _report_payload(report: Any) -> dict[str, Any] | None:
        """评测报告 → 前端要的 dict。"""
        if report is None:
            return None
        return {
            "character_id": getattr(report, "character_id", ""),
            "evidence_coverage": getattr(report, "evidence_coverage", 0.0),
            "ooc_rate": getattr(report, "ooc_rate", 0.0),
            "unknown_dimensions": list(getattr(report, "unknown_dimensions", []) or []),
            "notes": list(getattr(report, "notes", []) or []),
            "summary": report.summary() if hasattr(report, "summary") else "",
        }

    # ── 发起审核 ─────────────────────────────────
    async def start(
        self,
        work: str,
        character_name: str,
        text: str = "",
        author: str | None = None,
    ) -> dict[str, Any]:
        """发起一次**待人工审核**的蒸馏。

        文本为空时沿用资料库里已有的同名作品语料。
        """
        work = (work or "").strip()
        character_name = (character_name or "").strip()
        if not work:
            raise ValueError("作品名不能为空")
        if not character_name:
            raise ValueError("人物名不能为空")
        if text.strip():
            self.corpus.import_work(
                work=work,
                text=text,
                author=author,
                license_note="用户提供",
            )
        if not self.corpus.chunks(work):
            raise ValueError(f"作品没有可用语料：{work}（请先上传正文或先入库）")
        result = await self.pipeline.run(
            work=work,
            character_name=character_name,
            author=author,
            auto_approve=False,
        )
        instance_id = result.get("__instance_id__") or ""
        return {
            "instance_id": instance_id,
            "paused": bool(result.get("__pause__")),
            "paused_at": result.get("__paused_at__") or "",
            "detail": self.detail(instance_id) if instance_id else None,
        }

    # ── 决策 ─────────────────────────────────────
    def comment(
        self,
        instance_id: str,
        reviewer: str,
        comment: str,
        dimension: str = "overall",
    ) -> dict[str, Any]:
        """只留一条审核意见，不做决策。"""
        state = self._state(instance_id)
        card_id = self._card_id(state)
        if not card_id:
            raise ValueError("该审核实例还没有人物卡，无法记录意见")
        return self.review.comment(
            card_id=card_id,
            reviewer=reviewer or "审核员",
            dimension=dimension or "overall",
            comment=comment or "",
            approved=False,
        )

    def reject(
        self,
        instance_id: str,
        reviewer: str,
        comment: str,
        dimension: str = "overall",
    ) -> dict[str, Any]:
        """驳回：不发布，卡留在待审队列之外。

        驳回**不是删除**——人物卡草稿与意见都还在，
        修正后可以重新发起一次审核。
        """
        state = self._state(instance_id)
        card_id = self._card_id(state)
        if not card_id:
            raise ValueError("该审核实例还没有人物卡，无法驳回")
        record = self.review.comment(
            card_id=card_id,
            reviewer=reviewer or "审核员",
            dimension=dimension or "overall",
            comment=comment or "",
            approved=False,
        )
        state["review_status"] = "rejected"
        state["review_reviewer"] = reviewer or "审核员"
        return {"status": "rejected", "comment": record}

    async def approve(
        self,
        instance_id: str,
        reviewer: str,
        comment: str = "",
        dimension: str = "overall",
    ) -> dict[str, Any]:
        """通过：记一笔意见，然后让流水线继续往下走。

        流水线有两道人工关卡：

        - ``review``：人眼看卡 —— 通过后进入回测；
        - ``evaluate``：回测证据覆盖率不足 —— 再通过一次才发布。

        所以返回的 ``status`` 可能是 ``published``（已发布），
        也可能是 ``paused``（回测没过，等人再判一次）。
        """
        state = self._state(instance_id)
        card_id = self._card_id(state)
        if not card_id:
            raise ValueError("该审核实例还没有人物卡，无法通过")
        record = self.review.comment(
            card_id=card_id,
            reviewer=reviewer or "审核员",
            dimension=dimension or "overall",
            comment=comment or "通过",
            approved=True,
        )
        result = await self.pipeline.approve(instance_id)
        checkpoint = self.engine.checkpoints.get(instance_id)
        paused = bool(checkpoint and checkpoint.paused)
        published = bool(result.get("published"))
        return {
            "status": "paused" if paused and not published else "published",
            "published": published,
            "paused_at": (checkpoint.node if checkpoint else ""),
            "stage": (
                self._stage(checkpoint.node)
                if paused and checkpoint
                else ("已发布" if published else "已处理")
            ),
            "character_id": card_id,
            "comment": record,
            "report": self._report_payload(result.get("report")),
        }

    # ── 内部 ─────────────────────────────────────
    def _state(self, instance_id: str) -> dict[str, Any]:
        checkpoint = self.engine.checkpoints.get(instance_id)
        if checkpoint is None:
            raise KeyError(f"审核实例不存在: {instance_id}")
        return checkpoint.state
