"""Electron 桌面客户端的工程完整性测试。

Electron 壳与 Python backend 之间的契约跨语言（JS ↔ Python），
编译器帮不上忙——改了一边忘了另一边只会静默失效。
这里把关键契约固化成测试。

不依赖 node_modules（纯静态检查），因此离线可跑。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
ELECTRON = ROOT / "electron"


# ── 工程结构 ──────────────────────────────────────────
def test_electron_project_exists():
    assert ELECTRON.is_dir(), "缺少 electron/ 目录"
    for name in ("package.json", "main.js", "preload.js"):
        assert (ELECTRON / name).is_file(), f"缺少 electron/{name}"
    assert (ELECTRON / "assets" / "icon.png").is_file(), "缺少应用图标"


def test_package_json_is_valid():
    data = json.loads((ELECTRON / "package.json").read_text())
    assert data["main"] == "main.js"
    assert "build" in data, "缺少 electron-builder 配置"
    assert data["build"]["appId"]
    assert data["build"]["productName"]


def test_package_json_scripts_present():
    data = json.loads((ELECTRON / "package.json").read_text())
    for script in ("start", "build"):
        assert script in data["scripts"], f"缺少 npm script: {script}"


# ── backend 资源定位契约 ──────────────────────────────
def test_extra_resources_point_to_arch_scoped_dir():
    """backend 必须按架构隔离。

    否则会出现「x64 的 Electron 壳里塞了 arm64 的 Python backend」——
    在 Intel Mac 上直接 Bad CPU type 崩溃。
    """
    data = json.loads((ELECTRON / "package.json").read_text())
    extra = data["build"]["extraResources"]
    assert extra, "未配置 extraResources"
    source = extra[0]["from"]
    assert "${arch}" in source, f"backend 未按架构隔离: {source}"
    assert extra[0]["to"] == "backend"


def test_backend_search_paths_match_arch_layout():
    """main.js 里的 backend 查找路径必须与 extraResources 的 to 一致。"""
    data = json.loads((ELECTRON / "package.json").read_text())
    target = data["build"]["extraResources"][0]["to"]
    main_js = (ELECTRON / "main.js").read_text()
    assert f"path.join(resources, '{target}')" in main_js, (
        "main.js 的 backend 目录与 package.json 不一致"
    )


def test_packaged_backend_args_include_ui_subcommand():
    """打包后的 backend 必须带 `ui` 子命令。

    argparse 的子命令是位置参数：`digital-person-ui --port 123`
    会被解析成「尝试执行名为 123 的子命令」而报错。
    """
    main_js = (ELECTRON / "main.js").read_text()
    assert re.search(r"args:\s*\['ui'\]", main_js), (
        "打包模式的 backend 缺少 ui 子命令"
    )


# ── 跨语言注入契约（preload ↔ 前端）──────────────────
def test_preload_exposes_config():
    preload = (ELECTRON / "preload.js").read_text()
    assert "contextBridge.exposeInMainWorld" in preload
    assert "'__DP__'" in preload or '"__DP__"' in preload


def test_preload_and_frontend_agree_on_config_shape():
    """preload 注入的字段名必须与 app.js 读取的完全一致。

    这是最隐蔽的一类 bug：字段名写错时前端不会报错，
    只会静默退回浏览器模式（在 Electron 里表现为 API Key 框不消失、
    请求打到错误地址）。
    """
    preload = (ELECTRON / "preload.js").read_text()
    app_js = (ROOT / "src" / "digital_person" / "web" / "static" / "app.js").read_text()

    exposed = set(re.findall(r"^\s{2}(\w+):", preload, re.MULTILINE))
    assert {"baseUrl", "apiKey", "inElectron"} <= exposed, (
        f"preload 未暴露必需字段: {exposed}"
    )

    # 前端读取的字段
    read = set(re.findall(r"HOST_CONFIG\.(\w+)", app_js))
    assert read, "前端未读取任何注入字段"
    assert read <= exposed, (
        f"前端读取了 preload 未注入的字段: {read - exposed}"
    )


def test_frontend_uses_base_url_for_all_requests():
    """所有后端请求都必须走 baseUrl()，否则 Electron 下会打到错误地址。"""
    app_js = (ROOT / "src" / "digital_person" / "web" / "static" / "app.js").read_text()
    # 裸 fetch('/api/...') 在 Electron 下会打到 file:// 源
    bare = re.findall(r"fetch\(\s*['\"](/api/[^'\"]*)['\"]", app_js)
    assert not bare, f"存在未加 baseUrl 的请求: {bare}"
    # EventSource 同理
    bare_es = re.findall(r"new EventSource\(\s*[`'\"]/api/", app_js)
    assert not bare_es, f"存在未加 baseUrl 的 EventSource: {bare_es}"


def test_frontend_hides_key_field_in_electron():
    """Electron 下主进程已注入 key，应隐藏输入框。"""
    app_js = (ROOT / "src" / "digital_person" / "web" / "static" / "app.js").read_text()
    assert "HOST_CONFIG.inElectron" in app_js
    assert "#keyField" in app_js
    index_html = (ROOT / "src" / "digital_person" / "web" / "static" / "index.html").read_text()
    assert 'id="keyField"' in index_html


# ── 安全基线 ──────────────────────────────────────────
def test_security_baseline():
    """contextIsolation 开启、nodeIntegration 关闭。"""
    main_js = (ELECTRON / "main.js").read_text()
    assert "contextIsolation: true" in main_js
    assert "nodeIntegration: false" in main_js


def test_external_links_open_in_system_browser():
    """外部链接不得在应用内开新窗口，应交给系统浏览器。"""
    main_js = (ELECTRON / "main.js").read_text()
    assert "setWindowOpenHandler" in main_js
    assert "shell.openExternal" in main_js


def test_backend_process_is_cleaned_up_on_exit():
    """退出时必须回收子进程，不能留孤儿。"""
    main_js = (ELECTRON / "main.js").read_text()
    assert "stopBackend" in main_js
    assert "before-quit" in main_js
    assert "SIGTERM" in main_js
    assert "taskkill" in main_js, "Windows 需要 taskkill 才能回收进程树"


# ── 构建脚本契约 ──────────────────────────────────────
def test_build_app_script_exists_and_executable():
    script = ROOT / "scripts" / "build_app.sh"
    assert script.is_file()
    assert script.stat().st_mode & 0o111, "build_app.sh 不可执行"


def test_build_app_script_uses_arch_scoped_backend_dir():
    script = (ROOT / "scripts" / "build_app.sh").read_text()
    assert "dist/backend/" in script, "backend 未按架构分目录"
    assert "target-architecture" in script


def test_ensure_electron_script_exists():
    """npm 11 会拦截 electron 的 postinstall，需要补齐二进制的脚本。"""
    script = ELECTRON / "scripts" / "ensure-electron.js"
    assert script.is_file()
    text = script.read_text()
    assert "path.txt" in text
    assert "Electron.app/Contents/MacOS/Electron" in text


@pytest.mark.parametrize("name", ["build_standalone.sh", "build_app.sh"])
def test_shell_scripts_have_safe_variable_expansion(name):
    """`$var` 后紧跟全角字符时 bash 会把全角也算进变量名。

    例如 `$arch）` 会被解析为变量 `arch）`，
    在 `set -u` 下直接报 "unbound variable"——而且只在中文文案里出现，
    极难定位。所有这类引用必须写成 `${var}`。
    """
    text = (ROOT / "scripts" / name).read_text()
    bad = re.findall(r"\$([A-Za-z_][A-Za-z0-9_]*)(?=[^\x00-\x7F])", text)
    assert not bad, f"{name} 中存在会被误解析的变量引用: {bad}"
