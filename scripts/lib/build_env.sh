#!/usr/bin/env bash
# 构建环境隔离 —— 给 build_standalone.sh / build_app.sh 共用。
#
# ## 为什么需要它
#
# PyInstaller 打包的是「**当前解释器的 site-packages**」。
# 如果在 anaconda / 装了全家桶的机器上直接构建：
#   - numpy / pandas / scipy / matplotlib / cryptography / zmq 会被拖进依赖图，
#     产物从 16MB 涨到 27MB+；
#   - 同时装了 PyQt6 与 PySide6 时，PyInstaller 直接**中止构建**
#     （attempt to collect multiple Qt bindings packages）。
#
# 所以这里建一个**只装运行时依赖 + pyinstaller** 的干净 venv：
# 构建结果不再取决于开发机装了什么，换台机器也能构建出同样的东西。
#
# 用法（在被 source 的脚本里）：
#   BUILD_PY="$(dp_prepare_build_python)"     # 拿到用于打包的解释器
#
# 离线兜底：venv 创建或 pip 安装失败时，回退到当前解释器 + 排除列表，
#          构建仍能完成（只是体积大一些）。

DP_BUILD_VENV="${DP_BUILD_VENV:-$ROOT/.build/venv}"
DP_BUILD_PY="$ROOT/.build/build-python.sh"

# 只装运行时真正需要的依赖（见 pyproject.toml 的 [project].dependencies）
DP_BUILD_REQS="pydantic>=2.5 httpx>=0.27 fastapi>=0.110 uvicorn>=0.29"

# 兜底排除列表：即使回退到当前解释器，也别把 GUI/科学计算栈打进去
DP_BUILD_EXCLUDES=(
    --exclude-module matplotlib
    --exclude-module qtpy
    --exclude-module PyQt5 --exclude-module PyQt6
    --exclude-module PySide2 --exclude-module PySide6
    --exclude-module tkinter --exclude-module _tkinter
    --exclude-module IPython --exclude-module jupyter
    --exclude-module notebook --exclude-module nbformat
    --exclude-module pytest --exclude-module _pytest
    --exclude-module scipy --exclude-module pandas --exclude-module numpy
)

# 准备干净构建环境，返回可用于打包的解释器路径。
dp_prepare_build_python() {
    local base_py="${PYTHON:-python3}"
    local venv_py="$DP_BUILD_VENV/bin/python"

    if [ -x "$venv_py" ]; then
        echo "  · 复用构建 venv：$DP_BUILD_VENV" >&2
        echo "$venv_py"
        return 0
    fi

    echo "  · 创建构建 venv：$DP_BUILD_VENV" >&2
    if ! "$base_py" -m venv "$DP_BUILD_VENV" >/dev/null 2>&1; then
        echo "  ! venv 创建失败，回退到当前解释器（产物会更大）" >&2
        echo "$base_py"
        return 0
    fi

    echo "  · 安装构建依赖（pydantic/httpx/fastapi/uvicorn/pyinstaller）…" >&2
    if ! "$venv_py" -m pip install -q --upgrade pip >/dev/null 2>&1; then
        echo "  ! pip 不可用（可能离线），回退到当前解释器" >&2
        echo "$base_py"
        return 0
    fi
    # shellcheck disable=SC2086
    if ! "$venv_py" -m pip install -q $DP_BUILD_REQS pyinstaller >/dev/null 2>&1; then
        echo "  ! 依赖安装失败（可能离线），回退到当前解释器" >&2
        echo "$base_py"
        return 0
    fi

    echo "$venv_py"
}

# 是否用的干净 venv（决定要不要加排除列表）
dp_is_clean_venv() {
    [ -x "$DP_BUILD_VENV/bin/python" ] && [ "$1" = "$DP_BUILD_VENV/bin/python" ]
}
