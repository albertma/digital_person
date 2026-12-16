# Electron 桌面客户端

> 把「数字人物」Web 客户端打包成跨平台桌面 App（.app / .exe / AppImage）。

---

## 1. 架构

```
┌─────────────────────────────────────────────┐
│  Electron 主进程 (main.js)                  │
│   · 拉起 Python backend 子进程              │
│   · 轮询 /api/health 直到就绪                │
│   · 创建 BrowserWindow                       │
│   · 退出时回收子进程                         │
│   · 零业务逻辑                               │
└──────────────┬──────────────────────────────┘
               │ 127.0.0.1:<随机端口>
               ▼
┌─────────────────────────────────────────────┐
│  Python backend (FastAPI)                   │
│   · 提供前端静态资源（index.html/app.js）    │
│   · 提供 /api/* 与 SSE /api/events          │
│   · 真实模型调用                             │
└─────────────────────────────────────────────┘
```

### 关键设计：前端资源只有一份

Electron **不复制**前端资源，而是加载 backend 提供的
`http://127.0.0.1:<port>/`。

这样避免了「Electron 里改了、Python 里没改」的两份前端——
前端唯一真相源仍是 `src/digital_person/web/static/`。

### 主进程只做四件事

| 职责 | 说明 |
|---|---|
| 拉起 backend | 打包后是 `Resources/backend/digital-person-ui`；开发时是源码进程 |
| 等待就绪 | 轮询 `/api/health`，失败立即报错而非干等超时 |
| 开窗 | 加载 backend 地址，通过 preload 注入 baseUrl 与 apiKey |
| 清理 | `before-quit` / SIGTERM / SIGINT 时回收子进程 |

---

## 2. 构建

```bash
# 当前平台 + 当前架构
./scripts/build_app.sh

# 指定平台 / 架构
./scripts/build_app.sh --mac --arm64
./scripts/build_app.sh --mac --both      # x64 + arm64
./scripts/build_app.sh --linux
```

### 产物

| 平台 | 产物 | 位置 |
|---|---|---|
| macOS | `数字人物.app` + `.dmg` + `.zip` | `dist-electron/` |
| Windows | `数字人物 Setup.exe`（NSIS 安装器） | `dist-electron/win/` |
| Linux | `数字人物 AppImage` + `.deb` | `dist-electron/linux/` |

**app 内含 Python backend**，用户无需安装 Python、无需 pip install。

### 构建流程

```
build_app.sh
├── 0/3  准备隔离构建环境（.build/venv，只装运行时依赖 + pyinstaller）
├── 1/3  安装 Electron 依赖（ensure-electron.js 补齐二进制）
├── 2/3  PyInstaller → dist/backend/<arch>/digital-person-ui
│         （前端资源用 --add-data 内嵌）
└── 3/3  electron-builder → dist-electron/
          backend 作为 extraResources 拷进 app 内部
```

### 构建环境是隔离的

PyInstaller 打包的是**当前解释器的 site-packages**。
如果在 anaconda 之类的“全家桶”环境里直接构建：

- numpy/pandas/scipy/matplotlib 会被拖进依赖图，产物从 17MB 涨到 27MB；
- **同时装了 PyQt6 与 PySide6 时，PyInstaller 直接中止构建**
  （`attempt to collect multiple Qt bindings packages`）。

因此 `scripts/lib/build_env.sh` 会建一个**只装 pydantic/httpx/fastapi/uvicorn/pyinstaller**
的干净 venv（`.build/venv`），并用 `--paths src` 直接从源码取 `digital_person`
（不安装包，永远是最新源码）。

构建结果不再取决于开发机装了什么——换台机器也能构建出同样的东西。

> 离线时 venv 建不起来会自动回退到当前解释器 + 排除列表，构建仍能完成，
> 只是产物会大一些。

详见 [rebuild-milestones.md](rebuild-milestones.md)。

---

## 3. 踩过的坑

### 3.1 `ui` 子命令丢失（打包后必崩）

开发模式下 backend 启动命令是：

```
python -m digital_person.cli ui --port 123
```

打包模式最初写成：

```
digital-person-ui --port 123
```

**少了 `ui`**。argparse 的子命令是位置参数，
`--port 123` 会被当成「尝试执行名为 `123` 的子命令」：

```
digital-person: error: argument command: invalid choice: '123'
```

表现是 **Electron 窗口永远不出现**，而日志里只有一行 exit code=2。
现在 `resolveBackend()` 的两个分支都带 `ui`，并有测试守着
（`test_packaged_backend_args_include_ui_subcommand`）。

### 3.2 架构错配：x64 壳里塞 arm64 backend

最初 `extraResources.from` 指向固定目录 `dist/${os}`，
而 Python backend 只构建了 arm64。结果：

```
dist-electron/mac/数字人物.app/Contents/Resources/backend/digital-person-ui:
  Mach-O 64-bit executable arm64        ← Intel Mac 上 Bad CPU type 崩溃
```

修正：**按架构隔离**。

```
dist/backend/x64/digital-person-ui
dist/backend/arm64/digital-person-ui
```

electron-builder 通过 `${arch}` 宏取对应目录，
`build_app.sh` 逐架构构建：

```json
"extraResources": [{ "from": "../dist/backend/${arch}", "to": "backend" }]
```

### 3.3 npm 11 拦截 install script → Electron 二进制残缺

npm 11 默认不执行依赖的 install script（需显式 approve）。
而 Electron 的二进制正是由 postinstall 下载解压的。后果：

- `node_modules/electron/dist` 里只有一个残缺的 `Electron.app`
- 启动报 `Electron failed to install correctly`
- 或 `dyld: Library not loaded: @rpath/Electron Framework.framework`

`electron/scripts/ensure-electron.js` 幂等地修复：
检测完整性 → 缺失则下载官方 zip → 解压 → 补上 `path.txt`。

> `path.txt` 的内容是**相对 `dist/` 的可执行文件路径**：
> macOS 是 `Electron.app/Contents/MacOS/Electron`，
> Linux 是 `electron`，Windows 是 `electron.exe`。
> 写错会导致 "Electron failed to install correctly"。

### 3.4 bash 的全角括号吞掉变量名

```bash
echo "构建 backend（$arch）"     # ✖ unbound variable: arch）
```

bash 在 UTF-8 locale 下把全角 `）` 当作变量名的一部分，
于是变量名变成 `arch）`，在 `set -u` 下直接报错。

**所有 `$var` 后紧跟非 ASCII 字符处必须写 `${var}`。**
这只会出现在中文文案里，极难定位，已由测试守住：

```python
bad = re.findall(r"\$([A-Za-z_][A-Za-z0-9_]*)(?=[^\x00-\x7F])", text)
```

### 3.5 backend 启动失败要立即报错

最初 backend 启动失败时，health 轮询会一直等到 30 秒超时，
用户看到的是长时间白屏。现在监听 `exit` / `error` 事件，
**一旦在就绪前退出就立即 reject** 并弹出错误对话框。

### 3.6 单实例锁：静默退出，没有任何日志

```javascript
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) app.quit();   // ← 不打日志，exit code 0
```

开发版 Electron（`electron/package.json` 的 `name: digital-person-ui`）与
打包版 app **共用同一个 userData 目录**，因此共用同一把单实例锁。
后台已经跑着打包版时，再跑开发版会**静默退出**——不报错、不打日志，
看起来像“启动失败”，其实是根本没启动。

**已修复**（M6）：

```javascript
// 开发版单独一个 userData 目录 —— 两个版本可以同时跑
if (!app.isPackaged) {
  app.setPath('userData', path.join(app.getPath('appData'), 'digital-person-ui-dev'));
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  console.error('[electron] 已有同版本实例在运行，本次启动退出。…');
  app.quit();
}
```

排查：

```bash
ps aux | grep "[数]字人物"      # 有实例占着锁
pkill -9 -f "数字人物"          # 清掉后再跑
```

### 3.7 PyInstaller 的 Qt 绑定冲突

见上文「构建环境是隔离的」。这是构建**直接失败**（不是体积问题）：

```
ERROR: Aborting build process due to attempt to collect multiple Qt bindings packages
```

---

## 4. 注入协议（preload ↔ 前端）

Electron 壳与前端之间通过 `contextBridge` 传递配置：

```
main.js  ──additionalArguments──>  preload.js  ──contextBridge──>  app.js
  --dp-base-url=http://…:port        解析 argv        window.__DP__
  --dp-api-key=dev-key
```

`window.__DP__` 的形状：

```js
{
  baseUrl: 'http://127.0.0.1:51698',  // 后端地址
  apiKey: 'dev-key',                  // API Key
  inElectron: true,                   // 用于隐藏 API Key 输入框
  platform: 'darwin',
}
```

前端兼容三种宿主：Electron（用注入值）、浏览器（用户手填）、
未来其他宿主（同一注入协议）。

> **跨语言契约没有编译器保护**——
> 字段名写错时前端不会报错，只会静默退回浏览器模式。
> `tests/test_electron.py::test_preload_and_frontend_agree_on_config_shape`
> 把这个契约钉死了。

---

## 5. 安全基线

| 项 | 设置 |
|---|---|
| `contextIsolation` | `true`（渲染进程拿不到 Node API） |
| `nodeIntegration` | `false` |
| 外部链接 | `setWindowOpenHandler` → 交给系统浏览器 |
| 应用内导航 | `will-navigate` 拦截非本地地址 |
| 单实例 | `requestSingleInstanceLock` |

---

## 6. 跨平台分发注意事项

- **PyInstaller 不支持交叉编译**：产出 Windows 版必须在 Windows 上构建。
- **macOS 双架构**需要 x86_64 的 Python 解释器（或 universal2），
  否则 `--target-architecture x86_64` 会失败。
- **代码签名**：当前未配置 Developer ID，产物未签名，
  macOS 首次打开需右键 → 打开，或用 `xattr -cr`。
- **Linux AppImage** 需要 `libfuse2`；部分发行版需 `--appimage-extract-and-run`。

建议用 CI matrix 在各平台分别构建：

```yaml
strategy:
  matrix:
    os: [macos-latest, windows-latest, ubuntu-latest]
```

---

## 7. 开发模式

```bash
cd electron
npm install
node ./scripts/ensure-electron.js   # 补齐 Electron 二进制
npm start                           # 开发模式，从源码拉起 backend
```

调试参数：

```bash
npm start -- --capture=/tmp/shot.png    # 截图后退出（无需系统录屏权限）
npm start -- --dev                     # 开发标记
```

`--capture` 会同时打印**页面 DOM 摘要**（tab、人物卡列表、注入状态），
可在无图形环境或无录屏权限时验证渲染：

```json
{
  "tabs": ["人物卡", "资料库", "对话", "故事演绎", "事件流", "审核台", "模型配置"],
  "badge": "模型 deepseek-chat · 2 张人物卡",
  "charItems": ["夏洛克·福尔摩斯holmes_canon_v1", "赫尔克里·波洛 Hercule Poirotpoirot_canon_v1"],
  "keyFieldHidden": true,
  "electronConfigInjected": true
}
```

---

## 8. 相关文件

```
electron/
├── package.json          # electron + electron-builder 配置
├── main.js               # 主进程：backend 生命周期 + 窗口
├── preload.js            # 注入 backend 地址与 key
├── scripts/
│   └── ensure-electron.js # 补齐 Electron 二进制（应对 npm 11）
└── assets/icon.png

scripts/
├── build_standalone.sh   # 仅构建 Python 单文件 backend
└── build_app.sh          # 完整桌面 App 构建（backend + Electron）

tests/test_electron.py    # 18 项测试：工程完整性、跨语言契约、安全基线
```

相关文档：`docs/web-ui.md`（Web 层）、`docs/code-skeleton.md`（代码落地）。
