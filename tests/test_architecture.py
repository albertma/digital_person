"""分层与目录结构的架构约束测试。

这些测试把"FS/BU 每个模块必须提供契约层 + 默认实现层且用 folder 封装"
以及"依赖只能向下、契约层不依赖实现层"变成**可执行的约束**，
避免后续开发悄悄破坏分层。

命名约定（由模块名推导，不允许各模块各写一套）：
- 契约层：``<module>_base.py``   —— 只声明"有什么"
- 实现层：``<module>.py``        —— "怎么做"
- 出口：  ``__init__.py``        —— 对外统一导出
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

CORE = Path(__file__).resolve().parents[1] / "src" / "digital_person" / "core"

FS_MODULES = {
    "llm_gateway": "FS-01",
    "orchestration": "FS-02",
    "vector": "FS-03",
    "storage": "FS-04",
    "memory": "FS-05",
    "structured_output": "FS-06",
    "event_bus": "FS-07",
    "identity": "FS-08",
    "observability": "FS-09",
    "content_safety": "FS-10",
    "feature_flags": "FS-11",
    "rag_store": "FS-13",
    "material_store": "FS-14",
    "database": "FS-15",
    "scan_store": "FS-16",
    "chapter_profile_store": "FS-17",
    "relation_store": "FS-18",
}

BU_MODULES = {
    "corpus": "BU-01",
    "distillation": "BU-02",
    "character_card": "BU-03",
    "runtime": "BU-04",
    "consistency_guard": "BU-05",
    "director": "BU-06",
    "world_state": "BU-07",
    "story_beats": "BU-08",
    "story_renderer": "BU-09",
    "evaluation": "BU-10",
    "review": "BU-11",
    "story_scenario": "BU-12",
    "character_library": "BU-13",
    "chapter_profile": "BU-17",
    "relation_graph": "BU-18",
}

LAYERS = [("fs", FS_MODULES), ("bu", BU_MODULES)]


def base_file(module: str) -> str:
    """契约层文件名。"""
    return f"{module}_base.py"


def impl_file(module: str) -> str:
    """默认实现层文件名。"""
    return f"{module}.py"


@pytest.mark.parametrize("layer,modules", LAYERS)
def test_every_module_is_a_folder_with_base_and_impl(layer: str, modules: dict) -> None:
    """每个模块必须是一个 folder，且含契约层与实现层。"""
    base = CORE / layer
    for name, code in modules.items():
        folder = base / name
        assert folder.is_dir(), f"{code} {layer}/{name} 必须是目录（不是单文件）"
        assert (folder / base_file(name)).is_file(), (
            f"{code} {layer}/{name} 缺少契约层 {base_file(name)}"
        )
        assert (folder / impl_file(name)).is_file(), (
            f"{code} {layer}/{name} 缺少实现层 {impl_file(name)}"
        )
        assert (folder / "__init__.py").is_file(), f"{code} {layer}/{name} 缺少 __init__.py"


@pytest.mark.parametrize("layer,modules", LAYERS)
def test_no_flat_module_files_left(layer: str, modules: dict) -> None:
    """不允许残留扁平的 .py 模块文件。"""
    base = CORE / layer
    flat = [p.name for p in base.glob("*.py") if p.name != "__init__.py"]
    assert not flat, f"{layer} 下仍有扁平模块文件：{flat}"


@pytest.mark.parametrize("layer,modules", LAYERS)
def test_contract_never_imports_impl(layer: str, modules: dict) -> None:
    """契约层不得依赖实现层。"""
    for name in modules:
        text = (CORE / layer / name / base_file(name)).read_text()
        assert f".{impl_file(name)} import" not in text, (
            f"{layer}/{name}/{base_file(name)} 不得依赖 {impl_file(name)}"
        )


def test_bu_never_imports_fs_impl():
    """BU 层跨层依赖 FS 时，只能走 FS 的契约层。"""
    # 匹配所有 `from digital_person.core.fs.<模块>.<文件> import`
    pattern = re.compile(r"from digital_person\.core\.fs\.(\w+)\.(\w+) import")
    for p in (CORE / "bu").rglob("*.py"):
        for module, fname in pattern.findall(p.read_text()):
            assert module in FS_MODULES, f"{p} 引用了不存在的 FS 模块 {module}"
            assert fname == base_file(module)[:-3], (
                f"{p} 必须依赖 FS 的契约层 {base_file(module)}，"
                f"实际依赖了 {fname}"
            )


def test_fs_never_imports_bu_or_is():
    """FS 是最底层，不得反向依赖 BU / IS。"""
    for p in (CORE / "fs").rglob("*.py"):
        text = p.read_text()
        assert "core.bu" not in text, f"{p} 反向依赖 BU"
        assert "core.is" not in text, f"{p} 反向依赖 IS"


def test_bu_never_imports_is():
    """BU 不得依赖 IS。"""
    for p in (CORE / "bu").rglob("*.py"):
        assert "core.is" not in p.read_text(), f"{p} 反向依赖 IS"


def test_web_is_presentation_adapter_only():
    """web/ 是表现层适配器：只能依赖 IS 层，不得直接碰 BU/FS 的实现。

    业务逻辑必须在 IS/BU 里，web 只做 HTTP 适配——
    否则同一份业务逻辑会在 web 里出现第二份实现。
    """
    web = Path(__file__).resolve().parents[1] / "src" / "digital_person" / "web"
    if not web.is_dir():
        return
    imported: set[str] = set()
    for p in web.rglob("*.py"):
        tree = ast.parse(p.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)

    for mod in imported:
        assert "core.bu" not in mod, f"web 直接依赖 BU（{mod}），应改走 IS 层"
        assert "core.fs" not in mod, f"web 直接依赖 FS（{mod}），应改走 IS 层"
    assert any(
        m.startswith("digital_person.core.integration")
        or m.startswith("digital_person.app.")
        for m in imported
    ), "web 未通过 IS 层或组合根访问后端"


def test_electron_layer_does_not_duplicate_backend_logic():
    """electron/ 只是桌面壳，不得出现业务实现。

    它只负责：拉起 backend、等就绪、开窗、清理。
    前端资源也不复制第二份——直接加载 backend 提供的页面，
    否则会出现「Electron 里改了、Python 里没改」的两份前端。
    """
    electron = Path(__file__).resolve().parents[1] / "electron"
    if not electron.is_dir():
        return
    for p in list(electron.glob("*.js")) + list(electron.glob("scripts/*.js")):
        text = p.read_text()
        for forbidden in ("digital_person.core", "from digital_person", "require('digital_person"):
            assert forbidden not in text, f"{p} 不得直接引用 Python 业务层"

    # Electron 不得自带一份前端资源
    assert not (electron / "renderer").exists(), (
        "electron/ 不应复制前端资源，应加载 backend 提供的页面"
    )
    assert not list(electron.glob("static/*.html")), (
        "electron/ 不应复制前端资源，应加载 backend 提供的页面"
    )


@pytest.mark.parametrize("layer,modules", LAYERS)
def test_base_defines_abstract_contract(layer: str, modules: dict) -> None:
    """契约层必须真的定义抽象契约（ABC 或 Protocol），不能是空壳。"""
    for name, code in modules.items():
        tree = ast.parse((CORE / layer / name / base_file(name)).read_text())
        has_abstract = False
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef):
                bases = {
                    b.id if isinstance(b, ast.Name) else getattr(b, "attr", "")
                    for b in node.bases
                }
                if bases & {"ABC", "Protocol"}:
                    has_abstract = True
        assert has_abstract, f"{code} {layer}/{name}/{base_file(name)} 未定义任何 ABC/Protocol 契约"


@pytest.mark.parametrize("layer,modules", LAYERS)
def test_impl_implements_its_contract(layer: str, modules: dict) -> None:
    """实现层的主实现必须继承本模块契约层里的契约。"""
    for name, code in modules.items():
        base_src = (CORE / layer / name / base_file(name)).read_text()
        impl_src = (CORE / layer / name / impl_file(name)).read_text()
        tree = ast.parse(base_src)
        contracts = [
            node.name
            for node in tree.body
            if isinstance(node, ast.ClassDef)
            and (
                {b.id if isinstance(b, ast.Name) else getattr(b, "attr", "") for b in node.bases}
                & {"ABC", "Protocol"}
            )
        ]
        assert contracts, f"{code} {layer}/{name}/{base_file(name)} 未定义契约类"
        impl_tree = ast.parse(impl_src)
        inherited: set[str] = set()
        for node in ast.walk(impl_tree):
            if isinstance(node, ast.ClassDef):
                for b in node.bases:
                    inherited.add(b.id if isinstance(b, ast.Name) else getattr(b, "attr", ""))
        assert inherited & set(contracts), (
            f"{code} {layer}/{name}/{impl_file(name)} 的实现未继承契约 {contracts}"
        )


@pytest.mark.parametrize("layer,modules", LAYERS)
def test_package_exports_base_and_impl(layer: str, modules: dict) -> None:
    """包的 __init__ 必须同时导出契约与实现。"""
    for name, code in modules.items():
        text = (CORE / layer / name / "__init__.py").read_text()
        assert f"from digital_person.core.{layer}.{name}.{base_file(name)[:-3]} import" in text
        assert f"from digital_person.core.{layer}.{name}.{impl_file(name)[:-3]} import" in text


def test_module_file_names_are_unique_and_meaningful():
    """所有模块文件名必须全局唯一，避免"到处都叫同一个名字"的同质化。"""
    seen: dict[str, str] = {}
    for layer, modules in LAYERS:
        for name in modules:
            for fname in (base_file(name), impl_file(name)):
                key = f"{layer}/{name}/{fname}"
                assert fname not in seen, f"文件名重复：{fname}（{seen[fname]} 与 {key}）"
                seen[fname] = key
            # 文件名必须由模块概念名派生，保证"名称对应内容"
            assert base_file(name) == f"{name}_base.py"
            assert impl_file(name) == f"{name}.py"
