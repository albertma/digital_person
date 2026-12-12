#!/usr/bin/env bash
# 构建单文件可执行分发包（backend + frontend 打成一个文件）。
#
# 产物：一个二进制文件，拷到任何机器上双击即可运行完整应用
#       （含 Web 客户端前端资源），无需 Python 环境。
#
# 用法：
#   ./scripts/build_standalone.sh              # 构建
#   ./scripts/build_standalone.sh --serve      # 构建并立即启动
#
# 跨平台：macOS / Linux 直接可用；Windows 需在 Windows 上构建
#         （PyInstaller 不支持交叉编译）。
#
# 构建环境是**隔离的**（见 scripts/lib/build_env.sh）：
# 只装运行时依赖 + pyinstaller 的干净 venv，
# 产物不随开发机上装了什么而变化（详见该文件的说明）。

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# shellcheck source=scripts/lib/build_env.sh
source "$ROOT/scripts/lib/build_env.sh"

NAME="digital-person-ui"
DIST="$ROOT/dist"
BUILD="$ROOT/.build"
SPEC="$ROOT/.build/spec"
ENTRY="$BUILD/entry.py"

# electron-builder 的 extraResources 用 ${os} 变量定位，
# 因此按平台分目录存放：dist/mac / dist/win / dist/linux
case "$(uname -s)" in
    Darwin) OS_DIR="mac" ;;
    Linux)  OS_DIR="linux" ;;
    MINGW*|MSYS*|CYGWIN*) OS_DIR="win" ;;
    *) echo "不支持的平台: $(uname -s)"; exit 1 ;;
esac
OS_OUT="$DIST/$OS_DIR"

echo "── 1/4 准备构建环境 ──────────────────────────────"
BUILD_PY="$(dp_prepare_build_python)"
echo "  · 打包解释器：$BUILD_PY"

mkdir -p "$OS_OUT" "$BUILD" "$SPEC"

echo "── 2/4 写入口脚本 ────────────────────────────────"
cat > "$ENTRY" <<'PYEOF'
import multiprocessing
import sys

from digital_person.cli import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
PYEOF

echo "── 3/4 打包（backend + frontend 一起）──────────────"
EXCLUDES=()
if ! dp_is_clean_venv "$BUILD_PY"; then
    # 回退到当前解释器时，必须显式排除 GUI/科学计算栈，
    # 否则 anaconda 里的 PyQt6 + PySide6 会让 PyInstaller 直接中止构建。
    EXCLUDES=("${DP_BUILD_EXCLUDES[@]}")
fi

"$BUILD_PY" -m PyInstaller \
    --onefile \
    --name "$NAME" \
    --distpath "$OS_OUT" \
    --workpath "$BUILD/work" \
    --specpath "$SPEC" \
    --paths "$ROOT/src" \
    --add-data "$ROOT/src/digital_person/web/static:src/digital_person/web/static" \
    --hidden-import digital_person.web.server \
    --hidden-import uvicorn.logging \
    --hidden-import uvicorn.loops.auto \
    --hidden-import uvicorn.protocols.http \
    --hidden-import uvicorn.protocols.websockets \
    --collect-submodules uvicorn \
    ${EXCLUDES[@]+"${EXCLUDES[@]}"} \
    "$ENTRY"

echo "── 4/4 完成 ─────────────────────────────────────"
ls -lh "$OS_OUT/$NAME" 2>/dev/null || ls -lh "$OS_OUT/$NAME.exe" 2>/dev/null || true
echo
echo "  产物：$OS_OUT/$NAME"
echo "  运行：$OS_OUT/$NAME ui"
echo
echo "  说明：前端资源已内嵌（--add-data），"
echo "       server.py 会自动在 sys._MEIPASS 中定位，无需额外文件。"
echo
echo "  下一步：cd electron && npm run build   # 打成 .app / .exe / AppImage"

if [[ "${1:-}" == "--serve" ]]; then
    echo
    echo "  启动中…"
    "$DIST/$NAME" ui
fi
