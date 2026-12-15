"""文档与代码的一致性核对。

设计文档里写着契约字段、方法签名、模块路径——
这些一旦与代码脱节，文档就变成误导。
本文件把关键契约做**程序化核对**，改代码忘改文档会直接测试失败。

覆盖面：
- 契约字段（CharacterState / DirectorDecision / Perception）
- 方法签名（Director.step / Beats.total / WorldState.resolve_name）
- 模块路径（BU / FS / IS 的目录与文档表格一致）
- 目录结构（web/、electron/ 在文档中有说明）
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"


def _read(name: str) -> str:
    return (DOCS / name).read_text()


def _class_fields(doc: str, cls_name: str) -> set[str] | None:
    """从 markdown 的 python 代码块里提取 class 的字段名。"""
    for block in re.findall(r"```python\n(.*?)```", doc, re.S):
        m = re.search(
            rf"class {cls_name}\(BaseModel\):\n((?:\s+\w+[^\n]*\n)+)", block
        )
        if m:
            fields = set()
            for line in m.group(1).split("\n"):
                mm = re.match(r"\s+(\w+)\s*:", line)
                if mm:
                    fields.add(mm.group(1))
            return fields
    return None


def _table_contract(doc: str, label: str) -> set[str] | None:
    """从接口契约表格里提取 ``X{field, field}`` 形式的字段集。"""
    for line in doc.split("\n"):
        if label in line and "{" in line:
            body = line.split("{", 1)[1].rsplit("}", 1)[0]
            return {
                f.strip().rstrip("[]{}").split(":")[0]
                for f in body.split(",")
                if f.strip()
            }
    return None


# ── 契约字段 ──────────────────────────────────────────
def test_character_state_fields_match_docs():
    from digital_person.contracts.world import CharacterState

    fields = set(CharacterState.model_fields)
    for doc in ("design.md", "system-analysis-design.md"):
        doc_fields = _class_fields(_read(doc), "CharacterState")
        assert doc_fields is not None, f"{doc} 未记录 CharacterState"
        assert doc_fields == fields, (
            f"{doc} 的 CharacterState 字段与代码不一致："
            f"缺 {fields - doc_fields}，多 {doc_fields - fields}"
        )


def test_director_decision_fields_match_docs():
    from digital_person.contracts.output import DirectorDecision

    fields = set(DirectorDecision.model_fields)
    for doc in ("design.md", "system-analysis-design.md"):
        text = _read(doc)
        doc_fields = _class_fields(text, "DirectorDecision") or _table_contract(
            text, "DirectorDecision{"
        )
        assert doc_fields is not None, f"{doc} 未记录 DirectorDecision"
        assert doc_fields == fields, (
            f"{doc} 的 DirectorDecision 字段与代码不一致："
            f"缺 {fields - doc_fields}，多 {doc_fields - fields}"
        )


def test_perception_fields_match_docs():
    from digital_person.contracts.output import Perception

    fields = set(Perception.model_fields)
    text = _read("system-analysis-design.md")
    doc_fields = _table_contract(text, "`BU-07.perceive`")
    assert doc_fields is not None
    # 表格里省略了 character_id（它是输入而非输出）
    assert fields - {"character_id"} == doc_fields, (
        f"Perception 字段不一致：缺 {fields - doc_fields - {'character_id'}}"
    )


# ── 方法签名 ──────────────────────────────────────────
def test_director_step_signature_documented():
    from digital_person.core.bu.director.director_base import NarrativeDirectorBase

    params = list(inspect.signature(NarrativeDirectorBase.step).parameters)
    assert "user_input" in params
    text = _read("system-analysis-design.md")
    m = re.search(r"`BU-06\.step` \| 输入 \| `([^`]+)`", text)
    assert m, "未记录 BU-06.step 的输入签名"
    assert "user_input" in m.group(1), (
        f"文档未记录 user_input 参数：{m.group(1)}"
    )


def test_beats_total_exists_and_documented():
    """导演要知道故事还剩多少拍，因此 beats 必须有 total()。"""
    from digital_person.core.bu.story_beats.story_beats_base import (
        StoryBeatsServiceBase,
    )

    assert hasattr(StoryBeatsServiceBase, "total")
    assert "total" in _read("design.md")


def test_world_state_resolve_name_exists():
    from digital_person.core.bu.world_state.world_state import WorldStateService

    assert hasattr(WorldStateService, "resolve_name")
    assert "resolve_name" in _read("system-analysis-design.md")


# ── 模块路径 ──────────────────────────────────────────
@pytest.mark.parametrize(
    "doc,needle",
    [
        ("system-analysis-design.md", "core/bu/director/"),
        ("system-analysis-design.md", "core/bu/world_state/"),
        ("system-analysis-design.md", "core/integration/story.py"),
        ("code-skeleton.md", "core/bu/director/"),
        ("design.md", "web/"),
        ("design.md", "electron/"),
    ],
)
def test_docs_reference_existing_paths(doc, needle):
    text = _read(doc)
    assert needle in text, f"{doc} 未提及 {needle}"


def test_code_skeleton_lists_electron_and_web():
    text = _read("code-skeleton.md")
    assert "electron/" in text
    assert "web/" in text
    assert "preload.js" in text


# ── 关键设计要点必须在文档里 ──────────────────────────
def test_docs_explain_director_scheduling_basis():
    """导演"根据人物和事件推进故事"是核心设计，文档必须说明。"""
    text = _read("design.md")
    assert "人物当前状态" in text or "character_states" in text
    assert "已发生的事" in text or "events_log" in text
    assert "dispatch_intents" in text
    assert "beat_completed" in text


def test_docs_mention_name_normalization():
    """名称归一化避免幽灵人物状态——这是踩过的坑，必须留档。"""
    for doc in ("design.md", "system-analysis-design.md"):
        text = _read(doc)
        assert "resolve_name" in text or "归一化" in text, (
            f"{doc} 未说明名称归一化"
        )


# ── 数据模型文档必须与代码一致 ────────────────────────
def test_data_model_doc_lists_all_tables():
    """data-model.md 必须把所有表都写全，且表名不能写错。"""
    from digital_person.core.fs.database.card_model import TABLE_CARDS
    from digital_person.core.fs.database.chapter_profile_model import (
        ALL_TABLES as PROFILE_TABLES,
    )
    from digital_person.core.fs.database.material_model import ALL_TABLES
    from digital_person.core.fs.database.relation_model import (
        ALL_TABLES as RELATION_TABLES,
    )
    from digital_person.core.fs.database.scan_model import ALL_TABLES as SCAN_TABLES

    text = _read("data-model.md")
    for table in (
        *ALL_TABLES,
        TABLE_CARDS,
        *SCAN_TABLES,
        *PROFILE_TABLES,
        *RELATION_TABLES,
    ):
        assert table in text, f"data-model.md 未提到表 {table}"
    # 拼错的表名要挡住——曾经真出现过 materical_*
    assert "materical_" not in text, "表名拼错了（material_ 才对）"


def test_data_model_doc_matches_ddl_columns():
    """文档里写的关键列必须真的在 DDL 里。"""
    from digital_person.core.fs.database.material_model import (
        CHARACTERS_DDL,
        MATERIALS_DDL,
        MATERIAL_CHARACTERS_DDL,
        MATERIAL_CHUNKS_DDL,
        MATERIAL_FACTS_DDL,
    )

    text = _read("data-model.md")
    from digital_person.core.fs.database.card_model import CHARACTER_CARDS_DDL
    from digital_person.core.fs.database.scan_model import (
        CHARACTER_EVENTS_DDL,
        CHARACTER_SCENES_DDL,
        MATERIAL_SCENES_DDL,
    )

    for ddl, columns in (
        (CHARACTERS_DDL, ("character_id", "status", "card_id")),
        (MATERIALS_DDL, ("material_id", "summary", "summary_evidence")),
        (MATERIAL_CHARACTERS_DDL, ("material_id", "character_id")),
        (MATERIAL_CHUNKS_DDL, ("chunk_id", "ordinal", "vector")),
        (MATERIAL_FACTS_DDL, ("fact_id", "evidence", "source_kind")),
        (CHARACTER_CARDS_DDL, ("character_id", "version", "payload")),
        (MATERIAL_SCENES_DDL, ("scene_id", "chapter_no", "seq")),
        (CHARACTER_SCENES_DDL, ("character_id", "scene_id", "confidence")),
        (CHARACTER_EVENTS_DDL, ("event_id", "quote", "attribution")),
    ):
        for col in columns:
            assert col in ddl, f"DDL 里没有列 {col}"
            assert col in text, f"data-model.md 未提到列 {col}"


def test_data_model_doc_states_no_fk_on_material_characters():
    """material_characters.character_id 不加外键——这是有意的，必须写进文档。"""
    from digital_person.core.fs.database.material_model import (
        MATERIAL_CHARACTERS_DDL,
    )

    assert "character_id) REFERENCES characters" not in MATERIAL_CHARACTERS_DDL
    text = _read("data-model.md")
    assert "外键" in text, "data-model.md 必须说明外键的取舍"


def test_data_model_doc_lists_all_migrations():
    """文档里列的迁移钩子必须与代码一致。"""
    from digital_person.core.fs.material_store.material_store import (
        material_migrations,
    )

    text = _read("data-model.md")
    for migration in material_migrations():
        assert migration.__name__ in text, (
            f"data-model.md 未提到迁移 {migration.__name__}"
        )


def test_test_count_consistent_across_docs():
    """测试数必须在各文档中一致，避免新旧口径混用。"""
    import subprocess

    proc = subprocess.run(
        ["python3", "-m", "pytest", "-q", "--collect-only"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")},
    )
    m = re.search(r"(\d+) tests? collected", proc.stdout)
    if not m:
        pytest.skip("无法收集测试")
    count = int(m.group(1))

    readme = (ROOT / "README.md").read_text()
    m2 = re.search(r"(\d+) 项测试通过", readme)
    assert m2, "README 未记录测试数"
    assert int(m2.group(1)) == count, (
        f"README 记录 {m2.group(1)} 项，实际 {count} 项——请同步更新"
    )


# ── 分章节演绎能力的一致性核对 ──────────────────────
def test_orient_express_doc_matches_code():
    """docs/orient-express.md 描述的章节必须与代码中的模板一致。"""
    doc = _read("orient-express.md")
    from digital_person.core.bu.story_beats.story_beats_base import (
        ORIENT_EXPRESS_TEMPLATE,
    )

    # 章节顺序
    doc_order = re.findall(r"^\| \d+ \| (楔子|第一章|第二章|第三章|第四章|第五章|第六章|第七章|尾声)", doc, re.M)
    code_order = []
    for beat in ORIENT_EXPRESS_TEMPLATE:
        for key in ("楔子", "第一章", "第二章", "第三章", "第四章", "第五章", "第六章", "第七章", "尾声"):
            if beat.name.startswith(key):
                code_order.append(key)
                break
    assert doc_order == code_order, f"文档章节顺序 {doc_order} 与代码 {code_order} 不一致"
    assert len(code_order) == 9

    # 转折点一致
    doc_turning = set(re.findall(r"\| (楔子|第一章|第二章|第三章|第四章|第五章|第六章|第七章|尾声)[^|]*\|[^|]*\|\s*\*\*是\*\*\s*\|", doc))
    code_turning = {k for k, b in zip(code_order, ORIENT_EXPRESS_TEMPLATE) if b.is_turning_point}
    assert doc_turning == code_turning, f"转折点文档 {doc_turning} 与代码 {code_turning} 不一致"


def test_beat_template_field_documented_and_used():
    """WorldState.beat_template 与 StorySpec.beat_template 必须存在且被使用。"""
    from digital_person.contracts.world import StorySpec, WorldState

    assert "beat_template" in WorldState.model_fields
    assert "beat_template" in StorySpec.model_fields

    design = _read("design.md")
    assert "beat_template" in design

    # 引擎不得硬编码 default
    story_src = (
        ROOT / "src/digital_person/core/integration/story.py"
    ).read_text()
    assert 'template = "default"' not in story_src, "step() 不得硬编码模板名"


def test_orient_express_doc_linked_from_readme():
    """README 必须链接分章节演绎文档。"""
    readme = (ROOT / "README.md").read_text()
    assert "docs/orient-express.md" in readme
    assert "--template orient_express" in readme


def test_real_model_doc_lists_payload_shape_fix():
    """真实模型文档必须记录 payload 形状不稳定的修复。"""
    doc = _read("real-model.md")
    assert "4.7" in doc
    assert "_as_text" in doc
    assert "director_fallback" in doc or "兜底决策" in doc


# ── 长篇小说抽取设计文档 ─────────────────────────────
def test_long_novel_extraction_doc_linked_from_entry_points():
    """新设计文档必须挂在文档入口上，否则没人找得到。"""
    readme = (ROOT / "README.md").read_text()
    assert "docs/long-novel-extraction.md" in readme
    assert "docs/long-novel-extraction.md" in _read("runbook.md")
    assert "docs/long-novel-extraction.md" in _read("code-skeleton.md")
    assert "docs/long-novel-extraction.md" in _read("rebuild-milestones.md")


def test_long_novel_extraction_doc_keeps_evidence_iron_rule():
    """新方法也不能放宽「引文必须逐字」的铁律。"""
    doc = _read("long-novel-extraction.md")
    assert "逐字" in doc
    # 必须明确说明铁律是保留并收窄，而不是替换
    assert "收窄" in doc


def test_long_novel_extraction_doc_covers_all_six_dimensions():
    """六个维度一个都不能漏。"""
    doc = _read("long-novel-extraction.md")
    for dim in ("性格", "三观", "思考习惯", "表达习惯", "经验", "经历"):
        assert dim in doc, f"设计文档未覆盖维度：{dim}"


def test_long_novel_extraction_doc_declares_new_tables():
    """文档里声明的新表必须是三张，且与数据模型文档口径一致。"""
    doc = _read("long-novel-extraction.md")
    for table in ("material_scenes", "character_scenes", "character_events"):
        assert table in doc, f"设计文档未提到新表 {table}"


def test_long_novel_extraction_doc_has_cost_and_evaluation():
    """设计文档必须给出成本模型和评测指标——否则没法判断值不值得做。"""
    doc = _read("long-novel-extraction.md")
    assert "成本" in doc
    assert "评测" in doc
    # 首要指标必须是归因准确率（现状的主要失败点）
    assert "归因准确率" in doc


# ── 人物总纲层（M12）────────────────────────────────
def test_profile_overview_doc_exists_and_covers_key_decisions():
    """总纲层的设计文档必须存在，并讲清关键决策。"""
    text = _read("character-profile-overview.md")
    # 输入是「维度结论」而不是原始事件——这是整个设计的支点
    assert "维度结论" in text
    # 因果链 vs 并列
    assert "因果链" in text
    # 代码兜底
    assert "拼接" in text
    # 失败不影响维度结论
    assert "附加层" in text
    # 运行时置顶
    assert "最前面" in text


def test_scan_design_doc_mentions_profile_stage():
    """深度扫描设计文档必须写清阶段 ④.5。"""
    text = _read("character-scan-design.md")
    assert "Stage ④.5" in text
    assert "profile_synthesizer.py" in text


def test_readme_documents_the_profile_layer():
    """README 必须提到人物总纲层。"""
    text = _read("../README.md")
    assert "人物总纲" in text
    assert "character-profile-overview.md" in text


def test_profile_is_not_a_dimension_spec():
    """总纲**不是维度**——它不能出现在 DIMENSION_SPECS 里。

    它是横跨所有维度的整体判断。一旦混进维度规格，
    前端的维度选择器、扫描提示词、资料库提示词都会把它当成一维。
    """
    from digital_person.contracts.library import DIMENSION_SPECS

    assert "profile_overview" not in DIMENSION_SPECS
    assert "profile_throughline" not in DIMENSION_SPECS


def test_profile_fact_categories_are_not_library_dimensions():
    """总纲的两个类别不能进 LIBRARY_CATEGORIES / DEFAULT_CATEGORIES。"""
    from digital_person.contracts.library import (
        FACT_CATEGORIES,
        LIBRARY_CATEGORIES,
        LIBRARY_PERSON_CATEGORIES,
    )

    # 总纲**是**合法的事实类别（要能落库）
    assert "profile_overview" in FACT_CATEGORIES
    assert "profile_throughline" in FACT_CATEGORIES
    # 但**不是**资料库的抽取维度
    assert "profile_overview" not in LIBRARY_CATEGORIES
    assert "profile_throughline" not in LIBRARY_CATEGORIES
    assert "profile_overview" not in LIBRARY_PERSON_CATEGORIES
    assert "profile_throughline" not in LIBRARY_PERSON_CATEGORIES
