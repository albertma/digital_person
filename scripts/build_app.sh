#!/usr/bin/env bash
# 构建桌面客户端（Electron 壳 + Python backend 打包成一个 app）。
#
# 产物：
#   macOS   → dist-electron/mac/数字人物.app（+ .dmg / .zip）
#   Windows → dist-electron/win/数字人物 Setup.exe
#   Linux   → dist-electron/linux/数字人物 AppImage / .deb
#
# 关键点：
#   1. Python backend 作为 extraResources 拷进 app 内部，用户无需安装 Python。
#   2. **按架构隔离**：backend 放在 dist/backend/<arch>/，
#      electron-builder 通过 ${arch} 宏取对应目录。
#      否则会出现「x64 的壳里塞了 arm64 的 backend」——Intel Mac 上直接崩溃。
#
# 用法：
#   ./scripts/build_app.sh                 # 当前架构
#   ./scripts/build_app.sh --mac           # 指定平台（当前架构）
#   ./scripts/build_app.sh --mac --arm64   # 指定平台 + 架构
#   ./scripts/build_app.sh --mac --both    # macOS 双架构（x64 + arm64）
#
# 跨平台说明：PyInstaller **不支持交叉编译**——
#   产出 Windows 版必须在 Windows 上运行本脚本；
#   macOS 的 x64 版本需要 x86_64 的 Python 解释器（或 universal2）。

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
export DP_ROOT="$ROOT"

PY="${PYTHON:-python3}"

# 隔离的构建环境（只装运行时依赖 + pyinstaller 的干净 venv）——
# 否则开发机（尤其 anaconda）装的 numpy/pandas/Qt 会被拖进依赖图：
# 产物暴涨，且同时装 PyQt6 + PySide6 时 PyInstaller 会直接中止构建。
# shellcheck source=scripts/lib/build_env.sh
source "$ROOT/scripts/lib/build_env.sh"

# ── 参数解析 ─────────────────────────────────────────
PLATFORM=""
ARCH=""
BOTH=false
while [[ $# -gt 0 ]]; do
    case "$1" in
        --mac)   PLATFORM="mac" ;;
        --win)   PLATFORM="win" ;;
        --linux) PLATFORM="linux" ;;
        --x64)   ARCH="x64" ;;
        --arm64) ARCH="arm64" ;;
        --both)  BOTH=true ;;
        *) echo "未知参数: $1"; exit 1 ;;
    esac
    shift
done

# ── 平台与架构默认值 ─────────────────────────────────
if [[ -z "$PLATFORM" ]]; then
    case "$(uname -s)" in
        Darwin) PLATFORM="mac" ;;
        Linux)  PLATFORM="linux" ;;
        *)      PLATFORM="win" ;;
    esac
fi

HOST_ARCH="$(uname -m)"
case "$HOST_ARCH" in
    arm64|aarch64) DEFAULT_ARCH="arm64" ;;
    x86_64|amd64)  DEFAULT_ARCH="x64" ;;
    *) echo "不支持的宿主架构: $HOST_ARCH"; exit 1 ;;
esac

if [[ "$BOTH" == true ]]; then
    ARCH_LIST=("x64" "arm64")
elif [[ -n "$ARCH" ]]; then
    ARCH_LIST=("$ARCH")
else
    ARCH_LIST=("$DEFAULT_ARCH")
fi

echo "═══════════════════════════════════════════════════"
echo " 数字人物 · 桌面客户端构建"
echo "  平台: $PLATFORM   架构: ${ARCH_LIST[*]}"
echo "═══════════════════════════════════════════════════"

# ── electron-builder 架构名 → PyInstaller 架构名 ─────
pi_arch() {
    case "$1" in
        x64)   echo "x86_64" ;;
        arm64) echo "arm64" ;;
        *)     echo "$1" ;;
    esac
}

# ── 构建 Python backend（按架构）──────────────────────
build_backend() {
    local arch="$1"
    local out="$ROOT/dist/backend/$arch"
    mkdir -p "$out" "$ROOT/.build/spec"

    if ! "$PY" -c "import PyInstaller" 2>/dev/null; then
        "$PY" -m pip install -q pyinstaller
    fi

    echo "  → 构建 backend ($arch) → dist/backend/$arch"
    DP_ARCH="$arch" DP_OUT="$out" DP_BUILD_PY="$BUILD_PY" \
    DP_EXCLUDE="$DP_EXCLUDE_ARG" "$PY" - <<'PYEOF'
import os
import subprocess
import sys
from pathlib import Path

root = Path(os.environ["DP_ROOT"])
arch = os.environ["DP_ARCH"]
out = Path(os.environ["DP_OUT"])
build = root / ".build"
spec = build / "spec"
out.mkdir(parents=True, exist_ok=True)
spec.mkdir(parents=True, exist_ok=True)

entry = build / "entry.py"
entry.write_text(
    "import multiprocessing\n"
    "import sys\n"
    "from digital_person.cli import main\n"
    "if __name__ == '__main__':\n"
    "    multiprocessing.freeze_support()\n"
    "    sys.exit(main())\n"
)

PI_ARCH = {"x64": "x86_64", "arm64": "arm64"}.get(arch, arch)

# 用隔离环境里的解释器打包（回退到当前解释器时加排除列表）
build_py = os.environ.get("DP_BUILD_PY") or sys.executable
excludes = [x for x in os.environ.get("DP_EXCLUDE", "").split() if x]

args = [
    build_py, "-m", "PyInstaller",
    "--onefile",
    "--name", "digital-person-ui",
    "--distpath", str(out),
    "--workpath", str(build / ("work-" + arch)),
    "--specpath", str(spec),
    "--target-architecture", PI_ARCH,
    "--paths", str(root / "src"),
    "--add-data", f"{root/'src'/'digital_person'/'web'/'static'}:src/digital_person/web/static",
    "--hidden-import", "digital_person.web.server",
    "--hidden-import", "uvicorn.logging",
    "--hidden-import", "uvicorn.loops.auto",
    "--collect-submodules", "uvicorn",
]
for i in range(0, len(excludes), 2):
    args += excludes[i : i + 2]
args.append(str(entry))
subprocess.check_call(args, cwd=root)
PYEOF
}

# ── 主流程 ───────────────────────────────────────────
cd "$ROOT/electron"

echo
echo "▸ 0/3  准备隔离构建环境"
BUILD_PY="$(dp_prepare_build_python)"
echo "  · 打包解释器：$BUILD_PY"
# 只有回退到当前解释器时才需要排除列表（干净 venv 里本来就没有那些包）
DP_EXCLUDE_ARG=""
if ! dp_is_clean_venv "$BUILD_PY"; then
    DP_EXCLUDE_ARG="${DP_BUILD_EXCLUDES[*]}"
fi

echo
echo "▸ 1/3  安装 Electron 依赖"
if [ ! -d node_modules/electron ]; then
    npm install --ignore-scripts
fi
node ./scripts/ensure-electron.js

for arch in "${ARCH_LIST[@]}"; do
    echo
    echo "▸ 2/3  构建 Python backend（${arch}）"
    build_backend "$arch"

    echo
    echo "▸ 3/3  electron-builder 打包（${arch}）"
    npx electron-builder --"$PLATFORM" --"$arch"
done

echo
echo "═══════════════════════════════════════════════════"
echo " ✓ 构建完成"
echo "═══════════════════════════════════════════════════"
echo "  产物目录：dist-electron/"
find "$ROOT/dist-electron" -maxdepth 2 \
    \( -name "*.app" -o -name "*.exe" -o -name "*.dmg" -o -name "*.AppImage" -o -name "*.deb" \) \
    2>/dev/null | sed 's/^/    /'

echo
echo "  架构校验："
for app in "$ROOT"/dist-electron/mac*/数字人物.app; do
    [ -d "$app" ] || continue
    be="$app/Contents/Resources/backend/digital-person-ui"
    [ -f "$be" ] && echo "    $(basename "$(dirname "$app")"): $(file -b "$be" | cut -d, -f1)"
done 2>/dev/null || true
echo
echo "  app 内含 Python backend，用户无需安装 Python。"
