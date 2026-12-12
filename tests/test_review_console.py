"""IS-15 审核台服务测试。

审核台面对的是**暂停中的编排实例**，所以这里重点验证三件事：

1. 蒸馏产物真的会停下来等人审（而不是直接发布）；
2. 人的决策真的能推进/终止流水线；
3. 决策都留下了可追溯的审核意见。
"""

from __future__ import annotations

import pytest

from digital_person.app.container import build_application

TEXT = (
    "福尔摩斯仔细观察雪地上的脚印，注意到鞋跟的深度，判断出凶手身材高大。"
    "他冷静地说：'排除一切不可能之后，剩下的就是真相。'"
)


@pytest.fixture()
def app():
    return build_application()


@pytest.mark.asyncio
async def test_start_creates_pending_review(app):
    """发起审核 → 流水线停在 review 节点，人没批过就不发布。"""
    result = await app.review_console.start(
        work="血字的研究", character_name="福尔摩斯", text=TEXT, author="柯南·道尔"
    )

    assert result["instance_id"]
    assert result["paused"] is True
    assert result["paused_at"] == "review"
    # 没批就不该有人物卡
    assert app.cards.list_all() == []


@pytest.mark.asyncio
async def test_queue_lists_pending_items(app):
    await app.review_console.start(
        work="血字的研究", character_name="福尔摩斯", text=TEXT
    )
    queue = app.review_console.queue()
    assert len(queue) == 1
    item = queue[0]
    assert item["character_name"] == "福尔摩斯"
    assert item["work"] == "血字的研究"
    assert item["stage"] == "待人工审核"
    assert 0 < item["evidence_coverage"] <= 1


@pytest.mark.asyncio
async def test_detail_contains_card_and_report(app):
    started = await app.review_console.start(
        work="血字的研究", character_name="福尔摩斯", text=TEXT
    )
    detail = app.review_console.detail(started["instance_id"])

    assert detail["card"] is not None
    assert detail["card"]["core_traits"]["summary"]
    assert detail["comments"] == []


@pytest.mark.asyncio
async def test_approve_twice_publishes_card(app):
    """两道人工关卡：人眼看卡 → 回测覆盖率达标 → 发布。"""
    started = await app.review_console.start(
        work="血字的研究", character_name="福尔摩斯", text=TEXT
    )
    iid = started["instance_id"]

    first = await app.review_console.approve(iid, reviewer="张三", comment="看着还行")
    assert first["status"] in {"paused", "published"}
    if first["status"] == "paused":
        # 回测未达标 → 再判一次
        assert first["stage"] == "回测未达标"
        second = await app.review_console.approve(iid, reviewer="张三", comment="回测也过")
        assert second["status"] == "published"
        assert second["published"] is True

    assert app.cards.list_all(), "通过后应发布出人物卡"
    # 通过之后队列里不再有待审项
    assert app.review_console.queue() == []


@pytest.mark.asyncio
async def test_reject_keeps_card_out_and_records_opinion(app):
    started = await app.review_console.start(
        work="血字的研究", character_name="福尔摩斯", text=TEXT
    )
    iid = started["instance_id"]

    res = app.review_console.reject(iid, reviewer="李四", comment="证据不足")
    assert res["status"] == "rejected"

    # 驳回 → 不发布、不再出现在队列里，但意见留痕
    assert app.cards.list_all() == []
    assert app.review_console.queue() == []
    detail = app.review_console.detail(iid)
    assert detail["status"] == "rejected"
    assert any(c["comment"] == "证据不足" for c in detail["comments"])


@pytest.mark.asyncio
async def test_comment_only_does_not_decide(app):
    started = await app.review_console.start(
        work="血字的研究", character_name="福尔摩斯", text=TEXT
    )
    iid = started["instance_id"]
    app.review_console.comment(iid, reviewer="王五", comment="口头禅建议补一条")

    detail = app.review_console.detail(iid)
    assert len(detail["comments"]) == 1
    assert detail["status"] == "pending"
    # 只留意见不算决策：东西仍在队列里
    assert len(app.review_console.queue()) == 1


@pytest.mark.asyncio
async def test_unknown_instance_raises_key_error(app):
    with pytest.raises(KeyError):
        app.review_console.detail("run_nope")
    with pytest.raises(KeyError):
        app.review_console.reject("run_nope", reviewer="我", comment="x")


@pytest.mark.asyncio
async def test_start_validates_input(app):
    with pytest.raises(ValueError):
        await app.review_console.start(work="", character_name="福尔摩斯")
    with pytest.raises(ValueError):
        await app.review_console.start(work="血字的研究", character_name="")


@pytest.mark.asyncio
async def test_start_without_text_uses_existing_corpus(app):
    """正文留空 → 用资料库里已有的同名作品语料。"""
    app.corpus.import_work(work="血字的研究", text=TEXT, author="柯南·道尔")
    result = await app.review_console.start(work="血字的研究", character_name="福尔摩斯")
    assert result["instance_id"]
    assert result["paused"] is True


@pytest.mark.asyncio
async def test_start_without_corpus_raises(app):
    """作品没有语料 → 明确报错，而不是拿一张空卡去审核。"""
    with pytest.raises(ValueError):
        await app.review_console.start(work="查无此书", character_name="某人")
