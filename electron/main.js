/**
 * Electron 主进程 —— 桌面客户端的宿主。
 *
 * 职责（仅此四件事，不含任何业务逻辑）：
 *   1. 拉起 Python backend（打包后是 standalone 可执行文件；开发时是源码进程）
 *   2. 等待 backend 就绪（轮询 /api/health）
 *   3. 打开窗口加载 http://127.0.0.1:<port>
 *   4. 退出时清理子进程
 *
 * 关键设计：**前端静态资源由 Python backend 提供**，Electron 不复制第二份。
 * 这样前端只有一份真相，不会出现"Electron 里改了、Python 里没改"的两份前端。
 *
 * 安全基线：contextIsolation 开启、nodeIntegration 关闭、sandbox 关闭
 * （sandbox 关闭是为了让 preload 里的 additionalArguments 正常透传）。
 */

'use strict';

const { app, BrowserWindow, dialog, shell, Menu } = require('electron');
const { spawn } = require('node:child_process');
const net = require('node:net');
const path = require('node:path');
const fs = require('node:fs');
const http = require('node:http');
const os = require('node:os');

const IS_DEV = process.argv.includes('--dev');
const HOST = '127.0.0.1';

/** backend 启动超时（毫秒） */
const BOOT_TIMEOUT = 30_000;
/** health 轮询间隔（毫秒） */
const POLL_INTERVAL = 250;

// ── backend 定位 ──────────────────────────────────────
/**
 * 找到可用的 backend 启动命令。
 *
 * 优先级：
 *   1. DP_BACKEND_BIN 环境变量（显式指定）
 *   2. 打包后：process.resourcesPath/backend/...（electron-builder extraResources）
 *   3. 开发时：仓库源码，用 python -m digital_person.cli ui
 */
function resolveBackend() {
  const explicit = process.env.DP_BACKEND_BIN;
  if (explicit && fs.existsSync(explicit)) {
    return { cmd: explicit, args: ['ui'], kind: 'binary' };
  }

  if (app.isPackaged) {
    const resources = process.resourcesPath;
    const base = path.join(resources, 'backend');
    const candidates =
      process.platform === 'win32'
        ? ['digital-person-ui.exe', 'digital-person-ui/backend.exe']
        : ['digital-person-ui', 'digital-person-ui/digital-person-ui'];
    for (const rel of candidates) {
      const full = path.join(base, rel);
      if (fs.existsSync(full)) {
        return { cmd: full, args: ['ui'], kind: 'binary' };
      }
    }
    throw new Error(`未找到 backend 可执行文件（期望在 ${base}）`);
  }

  // 开发模式：从源码启动
  const repoRoot = path.resolve(__dirname, '..');
  const python = process.env.DP_PYTHON || 'python3';
  return {
    cmd: python,
    args: ['-m', 'digital_person.cli', 'ui'],
    kind: 'source',
    cwd: path.join(repoRoot, 'src'),
    env: { PYTHONPATH: path.join(repoRoot, 'src') },
  };
}

// ── 端口 ─────────────────────────────────────────────
/** 向操作系统要一个空闲端口，避免与已运行的实例冲突。 */
function findFreePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.unref();
    server.on('error', reject);
    server.listen(0, HOST, () => {
      const { port } = server.address();
      server.close(() => resolve(port));
    });
  });
}

// ── backend 进程 ─────────────────────────────────────
let backendProc = null;
/** backend 是否已完成启动（用于区分"启动失败"与"运行中崩溃"） */
let bootstrapped = false;
/** 启动阶段的错误，由 health 轮询读取 */
let bootError = null;

/**
 * 启动 backend 并等待就绪。
 * @returns {Promise<{port:number, apiKey:string}>}
 */
async function startBackend() {
  const backend = resolveBackend();
  const port = await findFreePort();
  const apiKey =
    process.env.DIGITAL_PERSON_API_KEY ||
    process.env.DP_API_KEY ||
    'dev-key';

  const args = [...backend.args, '--port', String(port), '--web-api-key', apiKey];

  console.log(`[electron] 启动 backend: ${backend.cmd} ${args.join(' ')}`);

  backendProc = spawn(backend.cmd, args, {
    cwd: backend.cwd || undefined,
    env: { ...process.env, ...(backend.env || {}) },
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  backendProc.stdout.on('data', (d) => {
    const text = d.toString().trim();
    if (text) console.log(`[backend] ${text}`);
  });
  backendProc.stderr.on('data', (d) => {
    const text = d.toString().trim();
    if (text) console.error(`[backend!] ${text}`);
  });

  backendProc.on('exit', (code, signal) => {
    console.log(`[electron] backend 退出 code=${code} signal=${signal}`);
    backendProc = null;
    if (!bootstrapped) {
      // 还没就绪就退出了 —— 立即失败，不等 health 轮询超时
      bootError = new Error(
        `backend 进程启动后立即退出（code=${code}）。\n` +
        '常见原因：命令行参数不兼容、资源缺失、或被系统安全策略拦截。'
      );
    } else if (!app.isQuiting && code !== 0) {
      dialog.showErrorBox(
        '后端异常退出',
        `数字人物后端进程已退出（code=${code}）。\n请重启应用；若持续出现，请查看终端日志。`
      );
    }
  });

  backendProc.on('error', (err) => {
    console.error('[electron] backend 启动失败:', err);
    if (!bootstrapped) {
      bootError = new Error(`无法启动 backend: ${err.message}`);
    }
  });

  await waitForHealth(port);
  bootstrapped = true;
  return { port, apiKey };
}

/** 轮询 /api/health 直到 backend 就绪。 */
function waitForHealth(port) {
  const deadline = Date.now() + BOOT_TIMEOUT;
  return new Promise((resolve, reject) => {
    const attempt = () => {
      // backend 已报错退出 —— 立即失败
      if (bootError) {
        reject(bootError);
        return;
      }
      if (Date.now() > deadline) {
        reject(new Error(`backend 启动超时（${BOOT_TIMEOUT / 1000}s）`));
        return;
      }
      const req = http.get(
        { host: HOST, port, path: '/api/health', timeout: 1000 },
        (res) => {
          res.resume();
          if (res.statusCode === 200) {
            resolve();
          } else {
            setTimeout(attempt, POLL_INTERVAL);
          }
        }
      );
      req.on('error', () => setTimeout(attempt, POLL_INTERVAL));
      req.on('timeout', () => {
        req.destroy();
        setTimeout(attempt, POLL_INTERVAL);
      });
    };
    attempt();
  });
}

/** 退出时确保子进程被回收，不留孤儿。 */
function stopBackend() {
  if (!backendProc) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/pid', String(backendProc.pid), '/f', '/t']);
    } else {
      backendProc.kill('SIGTERM');
    }
  } catch (err) {
    console.error('[electron] 关闭 backend 失败:', err);
  }
  backendProc = null;
}

// ── 窗口 ─────────────────────────────────────────────
let mainWindow = null;

function createWindow({ port, apiKey }) {
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 860,
    minWidth: 900,
    minHeight: 620,
    show: false,
    backgroundColor: '#12141a',
    title: '数字人物',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      // 把后端地址与 key 通过命令行参数传给 preload
      additionalArguments: [
        `--dp-base-url=http://${HOST}:${port}`,
        `--dp-api-key=${apiKey}`,
      ],
    },
  });

  mainWindow.once('ready-to-show', () => mainWindow.show());
  mainWindow.on('closed', () => {
    mainWindow = null;
  });

  // 外部链接用系统浏览器打开，不在应用内开新窗口
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (/^https?:\/\//.test(url)) shell.openExternal(url);
    return { action: 'deny' };
  });

  // 阻止应用内导航到外部站点
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (!url.startsWith(`http://${HOST}:`)) {
      event.preventDefault();
      shell.openExternal(url);
    }
  });

  mainWindow.loadURL(`http://${HOST}:${port}/`);

  // 调试用：--capture <path> 截图后退出（无需系统录屏权限）
  const captureArg = process.argv.find((a) => a.startsWith('--capture'));
  if (captureArg) {
    const out = captureArg.includes('=')
      ? captureArg.split('=').slice(1).join('=')
      : process.argv[process.argv.indexOf(captureArg) + 1] || 'screenshot.png';
    mainWindow.webContents.once('did-finish-load', async () => {
      // 等前端完成首屏渲染
      await new Promise((r) => setTimeout(r, 2500));

      // 抽取真实 DOM 状态作为渲染证据（不依赖截图）
      try {
        const summary = await mainWindow.webContents.executeJavaScript(`(() => {
          const q = (s) => document.querySelector(s);
          const list = (s) => Array.from(document.querySelectorAll(s));
          return {
            title: document.title,
            tabs: list('.tab').map(t => t.textContent.trim()),
            badge: q('#modelBadge') ? q('#modelBadge').textContent.trim() : null,
            charItems: list('#charList > *').map(e => e.textContent.trim().slice(0, 24)).slice(0, 6),
            keyFieldHidden: q('#keyField') ? q('#keyField').style.display === 'none' : null,
            electronConfigInjected: typeof window.__DP__ === 'object' && !!window.__DP__.baseUrl,
            baseUrl: window.__DP__ ? window.__DP__.baseUrl : null,
            eventBadge: q('#eventBadge') ? q('#eventBadge').textContent.trim() : null,
            // 引导流程：三步向导是否完整渲染
            wizardSteps: list('.wstep').length,
            wizardStepIds: list('[id^="wizardStep"]').map(e => e.id),
            scenarioCards: list('.scenario-card').length,
            characterPickers: list('#storyChars input[type=checkbox]').length,
            // 人物卡 Tab：列表 / 档案 / 添加 / 删除
            activeTab: (q('.tab.active') || {}).textContent,
            libraryRows: list('#extractList .lib-row:not(.lib-head)').length,
            libraryHeaders: list('#extractList .lib-head .lib-cell').map(e => e.textContent.trim()),
            libraryFirstRow: (() => {
              const row = list('#extractList .lib-row:not(.lib-head)')[0];
              return row ? Array.from(row.querySelectorAll('.lib-cell')).map(e => e.textContent.trim()) : [];
            })(),
          };
        })()`);
        console.log('[electron] 页面摘要: ' + JSON.stringify(summary, null, 2));
      } catch (err) {
        console.error('[electron] 页面摘要提取失败:', err);
      }

      // 走一遍「选项全部来自后端」——前端不得自己写死任何下拉/维度
      try {
        const optsFlow = await mainWindow.webContents.executeJavaScript(`(async () => {
          const q = (s) => document.querySelector(s);
          const list = (s) => Array.from(document.querySelectorAll(s));
          const wait = (ms) => new Promise(r => setTimeout(r, ms));
          const out = {};
          const base = window.__DP__ ? window.__DP__.baseUrl : '';
          const api = await (await fetch(base + '/api/options', {
            headers: { 'X-API-Key': 'dev-key' },
          })).json();
          out.backend = {
            fact: (api.fact_categories || []).map(o => o.key),
            library: (api.library_categories || []).map(o => o.key),
            material: (api.material_categories || []).map(o => o.key),
            policy: (api.evidence_policies || []).map(o => o.key),
            template: (api.beat_templates || []).map(o => o.key),
          };
          // 页面上的下拉/选择器
          out.templateOptions = list('#storyTemplate option').map(o => o.value);
          out.policyOptions = list('#storyPolicy option').map(o => o.value);
          out.materialOptions = list('#mCategory option').map(o => o.value);
          out.catOptions = list('#catPicker .cat-item input').map(i => i.value);
          // 资料库维度在 template 里，展开后才有
          const tpl = q('#libExtractPanelTpl');
          if (tpl) {
            const doc = tpl.content ? tpl.content.cloneNode(true) : null;
            if (doc) {
              const picker = doc.querySelector('#libCatPicker');
              out.libCatOptions = picker
                ? Array.from(picker.querySelectorAll('input')).map(i => i.value)
                : [];
              // 维度定义必须显示在选择器里——
              // 用户勾选前就要知道这个维度抽什么、抽出来干什么用。
              out.libCatText = picker ? picker.textContent.replace(/\s+/g, ' ').trim() : '';
            }
          }
          // 场景卡片的骨架 / 线索政策文案也必须来自后端
          // （场景列表是进到第 2 步才渲染的，这里推一步）
          try {
            const pick = list('#storyChars input[type=checkbox]')[0];
            if (pick) { pick.checked = true; pick.dispatchEvent(new Event('change', { bubbles: true })); }
            await wait(300);
            const toStep2 = q('#btnToStep2');
            if (toStep2 && !toStep2.disabled) { toStep2.click(); await wait(900); }
            out.scenarioCards = list('.scenario-card').length;
            out.scenarioMeta = list('.scenario-card .sc-meta').map(e => e.textContent.trim()).slice(0, 3);
          } catch (e) { out.scenarioError = String(e); }
          return out;
        })()`);
        console.log('[electron] 后端选项驱动: ' + JSON.stringify(optsFlow, null, 2));
      } catch (err) {
        console.error('[electron] 选项驱动验证失败:', err);
      }

      // 走一遍「列表 → 档案 → 详情」与「添加人物 / 删除人物」页面
      try {
        const flow = await mainWindow.webContents.executeJavaScript(`(async () => {
          const q = (s) => document.querySelector(s);
          const list = (s) => Array.from(document.querySelectorAll(s));
          const wait = (ms) => new Promise(r => setTimeout(r, ms));
          const out = {};
          // ① 列表（精简）
          out.listRows = list('#extractList .lib-row:not(.lib-head)').length;
          out.listHeaders = list('#extractList .lib-head .lib-cell').map(e => e.textContent.trim());
          const firstRow = list('#extractList .lib-row:not(.lib-head)')[0];
          out.firstRow = firstRow
            ? Array.from(firstRow.querySelectorAll('.lib-cell')).map(e => e.textContent.trim())
            : [];
          // ② 档案
          const firstDetailBtn = list('#extractList .lib-row:not(.lib-head)')[0]
            .querySelector('button.link');
          firstDetailBtn.click();
          await wait(900);
          out.profileTitle = q('.p-title') ? q('.p-title').textContent.trim() : null;
          out.profileSections = list('.p-section h4').map(e => e.textContent.trim());
          out.era = q('.p-era-value') ? q('.p-era-value').textContent.trim() : null;
          // ③ 详情
          q('#btnWorksDetail').click();
          await wait(900);
          out.works = list('.w-work-title').map(e => e.textContent.trim());
          out.quotes = list('.w-quote').length;
          // ④ 添加人物页
          q('#btnBackToExtract').click();
          await wait(300);
          q('#btnAddCharacter').click();
          await wait(400);
          out.addViewVisible = !q('#cardsAddView').classList.contains('hidden');
          out.addFields = ['fName','fRole','fNation','wTitle','wContent']
            .filter(id => !!q('#' + id)).length;
          out.catOptions = list('#catPicker .cat-item').map(e => e.textContent.trim());
          // ⑤ 删除人物页
          q('#btnBackFromAdd').click();
          await wait(300);
          q('#btnDeleteCharacter').click();
          await wait(400);
          out.deleteViewVisible = !q('#cardsDeleteView').classList.contains('hidden');
          out.deleteRows = list('#deleteList .lib-row').length;
          return out;
        })()`);
        console.log('[electron] 人物卡四视图: ' + JSON.stringify(flow, null, 2));
      } catch (err) {
        console.error('[electron] 四视图验证失败:', err);
      }

      // 走一遍「资料库：列表 → 上传 → 详情」
      try {
        const matFlow = await mainWindow.webContents.executeJavaScript(`(async () => {
          const q = (s) => document.querySelector(s);
          const list = (s) => Array.from(document.querySelectorAll(s));
          const wait = (ms) => new Promise(r => setTimeout(r, ms));
          const out = {};
          // 切到资料库 Tab
          q('.tab[data-tab="materials"]').click();
          await wait(600);
          out.tabActive = q('.tab.active').textContent.trim();
          out.listRows = list('#matList .lib-row').length;
          out.listTitles = list('#matList .lib-main').map(e => e.textContent.trim()).slice(0, 5);
          out.listChips = list('#matList .lib-row')[0]
            ? Array.from(list('#matList .lib-row')[0].querySelectorAll('.chip')).map(e => e.textContent.trim())
            : [];
          // ② 上传页
          q('#btnUploadMaterial').click();
          await wait(400);
          out.uploadVisible = !q('#matUploadView').classList.contains('hidden');
          out.uploadFields = ['mTitle','mAuthor','mCategory','mYear','mFile','mContent']
            .filter(id => !!q('#' + id)).length;
          // 关联人物不再用多选框——确认它真的没了
          out.charSelectGone = !q('#mCharacters');
          out.charOptions = list('#mCharOptions option').length;
          out.steps = list('.side-steps li').length;
          // 布局体检：列表行的网格列 / 子元素几何 / 溢出
          const box = (n) => { const r = n.getBoundingClientRect();
            return { w: Math.round(r.width), h: Math.round(r.height), x: Math.round(r.x), y: Math.round(r.y) }; };
          const gridOf = (n) => getComputedStyle(n).gridTemplateColumns;
          const rows = list('#matList .lib-row');
          if (rows.length) {
            const r = rows[0];
            out.rowGrid = gridOf(r);
            out.rowBox = box(r);
            out.rowChildren = Array.from(r.children).map(c => ({
              cls: c.className, ...box(c),
              overflow: c.scrollWidth > c.clientWidth + 1,
            }));
          } else {
            out.rowGrid = null;
          }
          out.charSelect = q('#mCharacters') ? { ...box(q('#mCharacters')),
            opts: q('#mCharacters').options.length } : null;
          out.contentBox = q('#mContent') ? { ...box(q('#mContent')),
            rows: q('#mContent').rows,
            scrollH: q('#mContent').scrollHeight } : null;
          out.categoryBox = q('#mCategory') ? box(q('#mCategory')) : null;
          out.fileBox = q('#mFile') ? box(q('#mFile')) : null;
          // ③ 真实走一次上传（填表 → 提交 → 列表出现新行 → 删除清理）
          q('#mTitle').value = '__capture_probe__';
          q('#mContent').value = '第一章 探针\\n\\n这是一段用于验收的资料正文。';
          q('#btnDoUpload').click();
          await wait(2500);
          out.afterUploadRows = list('#matList .lib-row').length;
          out.afterUploadTitles = list('#matList .lib-main').map(e => e.textContent.trim());
          out.afterUploadChips = list('#matList .lib-row')[0]
            ? Array.from(list('#matList .lib-row')[0].querySelectorAll('.chip')).map(e => e.textContent.trim())
            : [];
          out.uploadHint = q('#uploadHint') ? q('#uploadHint').textContent.trim() : null;
          // 上传后的列表行几何（验证网格列分配）
          const rows2 = list('#matList .lib-row');
          if (rows2.length) {
            const r2 = rows2[0];
            out.rowGridAfter = getComputedStyle(r2).gridTemplateColumns;
            out.rowBoxAfter = { w: Math.round(r2.getBoundingClientRect().width) };
            out.rowChildrenAfter = Array.from(r2.children).map(c => ({
              cls: c.className,
              w: Math.round(c.getBoundingClientRect().width),
              overflow: c.scrollWidth > c.clientWidth + 1,
            }));
          }
          // ④ 详情页：用「输入人物名」关联（不再用多选框）
          const probeRow2 = list('#matList .lib-row').find(r => r.textContent.includes('__capture_probe__'));
          if (probeRow2) {
            const detailBtn = Array.from(probeRow2.querySelectorAll('button')).find(b => b.textContent.includes('详情'));
            if (detailBtn) {
              detailBtn.click();
              await wait(1500);
              const linkInput = q('#matDetailBody input.form-input');
              out.detailVisible = !q('#matDetailView').classList.contains('hidden');
              out.linkInputPresent = !!linkInput;
              out.detailDatalistOptions = list('#matDetailBody datalist option').length;
              if (linkInput) {
                linkInput.value = '福尔摩斯';
                const linkBtn = Array.from(q('#matDetailBody').querySelectorAll('button')).find(b => b.textContent.includes('关联人物'));
                if (linkBtn) { linkBtn.click(); await wait(1800); }
                out.afterLinkChips = Array.from(q('#matDetailBody').querySelectorAll('.chip')).map(e => e.textContent.trim());
                out.detailVisibleAfter = !q('#matDetailView').classList.contains('hidden');
              }
            }
          }
          // 清理：删掉刚上传的探针，不留测试数据
          // 注意：**不能点删除按钮**——Electron 的 confirm() 是阻塞式原生弹窗，
          // 会把渲染进程卡死，验收脚本就永远等不到 executeJavaScript 的结果。
          // 这里直接走 API 清理。
          try {
            const items = await (await fetch((window.__DP__ ? window.__DP__.baseUrl : '') + '/api/materials', {
              headers: { 'X-API-Key': 'dev-key' },
            })).json();
            for (const it of items) {
              if ((it.title || '').includes('__capture_probe__')) {
                await fetch((window.__DP__ ? window.__DP__.baseUrl : '') + '/api/materials/' + it.material_id, {
                  method: 'DELETE', headers: { 'X-API-Key': 'dev-key' },
                });
              }
            }
          } catch (e) { out.cleanupError = String(e); }
          await wait(1200);
          if (typeof loadMaterials === 'function') { await loadMaterials(); await wait(600); }
          out.afterCleanupRows = list('#matList .lib-row').length;

          return out;
        })()`);
        console.log('[electron] 资料库视图: ' + JSON.stringify(matFlow, null, 2));
      } catch (err) {
        console.error('[electron] 资料库验证失败:', err);
      }

      // 走一遍「人物卡 detail 页：从资料库提取」
      try {
        const libFlow = await mainWindow.webContents.executeJavaScript(`(async () => {
          const q = (s) => document.querySelector(s);
          const list = (s) => Array.from(document.querySelectorAll(s));
          const wait = (ms) => new Promise(r => setTimeout(r, ms));
          const out = {};
          // 切到人物卡 Tab
          q('.tab[data-tab="cards"]').click();
          await wait(600);
          // 新建一个探针人物
          q('#btnAddCharacter').click();
          await wait(500);
          out.addViewVisible = !q('#cardsAddView').classList.contains('hidden');
          const nameInput = q('#fName');
          if (nameInput) {
            nameInput.value = '__libprobe__';
            const form = nameInput.closest('form');
            if (form) form.dispatchEvent(new Event('submit', { cancelable: true, bubbles: true }));
            const btn = q('#btnCreateCharacter');
            if (btn) btn.click();
          }
          await wait(1600);
          out.libBlockVisible = !q('#libraryExtractBlock').classList.contains('hidden');
          out.libBlockFields = ['libCatPicker','libDocList','libTopK','btnExtractLibrary','libExtractResult']
            .filter(id => !!q('#' + id)).length;
          out.libCats = list('#libCatPicker .cat-item').map(e => e.textContent.trim());
          out.libBtnDisabled = q('#btnExtractLibrary') ? q('#btnExtractLibrary').disabled : null;
          out.libName = q('#libExtractName') ? q('#libExtractName').textContent.trim() : null;

          // 资料库里得先有书才能抽——直接走 API 放一本探针资料
          const base = window.__DP__.baseUrl;
          const hdr = { 'X-API-Key': 'dev-key', 'Content-Type': 'application/json' };
          const up = await fetch(base + '/api/materials', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({
              title: '__libprobe_book__',
              content: '__libprobe__在终南山讲道，弟子问及生死，他答：「生时不必做周年。」\\n'
                     + '他平生不喜人直呼其名，弟子只称「真人」。\\n'
                     + '他极少主动开口，旁人问三句，他往往只答一句。\\n'
                     + '山下瘟疫流行，他下山施药，救活百姓三百余口。\\n'
                     + '有人问他如何参悟，他说：「先观其行，再断其意，不可徒信其言。」\\n',
            }),
          });
          const upJson = await up.json();
          out.libMaterialId = upJson.material_id || null;
          await wait(800);
          // 走前端的刷新逻辑（和用户上传完回到人物卡时一样）
          if (typeof loadMaterials === 'function') { await loadMaterials(); await wait(600); }
          out.libBtnDisabledAfterUpload = q('#btnExtractLibrary').disabled;
          out.libDocTitles = list('#libDocList .lib-doc-title').map(e => e.textContent.trim());
          out.libDocChecked = list('#libDocList input:checked').length;

          const cid = state && state.addCharacterId;
          out.libCharId = cid || null;

          // ★ 关键路径：回到「人物卡」列表，点「详情」进入人物卡 detail 页，
          //   在那里做「从资料库提取」——这才是用户实际要用的入口。
          await openProfile(cid);
          await wait(1200);
          out.profileViewVisible = !q('#profileStep').classList.contains('hidden');
          out.profileHasPanel = !!q('#profileExtractHost #libraryExtractBlock');
          out.profilePanelVisible = q('#profileExtractHost #libraryExtractBlock')
            ? !q('#profileExtractHost #libraryExtractBlock').classList.contains('hidden')
            : false;
          out.profilePanelCats = list('#profileExtractHost #libCatPicker .cat-item')
            .map(e => e.textContent.trim());
          out.profileDocCount = list('#profileExtractHost #libDocList .lib-doc').length;
          out.profileBtnDisabled = q('#profileExtractHost #btnExtractLibrary')
            ? q('#profileExtractHost #btnExtractLibrary').disabled
            : null;
          // 合并区块：没发布人物卡的人不能合——先记下来（保存前）
          out.mergeBlockVisibleForDraft = !q('#mergeBlock').classList.contains('hidden');

          // 真正跑一次提取（打包版里也是真实链路），在 detail 页上点
          if (cid && !q('#profileExtractHost #btnExtractLibrary').disabled) {
            // 明确全选文档——不然可能只搜了刚上传的探针书，
            // 语料太少时模型抽不出东西（实测会只抽出故事梗概一条）。
            const docsAll = q('#profileExtractHost #btnLibDocsAll');
            if (docsAll) { docsAll.click(); await wait(400); }
            out.libDocsCheckedBeforeExtract = list(
              '#profileExtractHost #libDocList input:checked'
            ).length;
            q('#profileExtractHost #btnExtractLibrary').click();
            for (let i = 0; i < 240 && q('#libExtractHint').textContent.indexOf('中') >= 0; i++) {
              await wait(1000);
            }
            await wait(1800);
            out.libHint = q('#libExtractHint').textContent.trim();
            out.libResultGroups = list('#libExtractResult .fact-group-title').map(e => e.textContent.trim());
            out.libResultCount = list('#libExtractResult .fact-item').length;
            out.libEvidence = list('#libExtractResult .fact-evidence').length;
            // 故事梗概：detail 页上的专门章节
            out.profileSynopsisTitles = list('.p-synopsis-title').map(e => e.textContent.trim());
            out.profileSynopsisText = list('.p-synopsis .p-text')
              .map(e => e.textContent.trim().slice(0, 60));
            out.profileSynopsisEvidence = list('.p-synopsis .fact-evidence').length;

            // ★ 抽取结果是**可编辑草稿** + 有「确认保存」与「重新提取」
            out.draftEditableTitles = list('#libExtractResult .fact-edit-title').length;
            out.draftEditableDetails = list('#libExtractResult .fact-edit-detail').length;
            out.draftBadge = list('#libExtractResult .fact-badge.draft').length;
            out.hasSaveBtn = !!q('#libSaveRow #btnSaveExtracted');
            out.hasReExtractBtn = !!q('#btnReExtractLibrary');
            out.saveRowVisible = q('#libSaveRow')
              ? !q('#libSaveRow').classList.contains('hidden')
              : false;

            // ★ 「已保存的人物要素」区块：与草稿严格区分
            out.savedSectionPresent = !!q('.saved-section');
            out.savedBadge = list('.saved-section .fact-badge.saved').length;
            out.savedGroupTitles = list('.saved-group-title').map(e => e.textContent.trim());
            out.savedItemCount = list('.saved-item').length;
            // 草稿区与已保存区在 DOM 上是两个独立区块
            out.savedInsideDraft = !!q('#libExtractResult .saved-section');

            // ★ 改一条草稿 → 确认保存 → 已保存区出现对应内容
            const titleInput = q('#libExtractResult .fact-edit-title');
            if (titleInput) {
              titleInput.value = '验收改过的性格';
              titleInput.dispatchEvent(new Event('input', { bubbles: true }));
            }
            const saveBtn = q('#libSaveRow #btnSaveExtracted');
            if (saveBtn) {
              saveBtn.click();
              for (let i = 0; i < 60 && q('#libSaveHint').textContent.indexOf('已保存') < 0
                             && q('#libSaveHint').textContent.indexOf('失败') < 0; i++) {
                await wait(500);
              }
              await wait(1200);
            }
            out.saveHint = q('#libSaveHint') ? q('#libSaveHint').textContent.trim() : null;
            out.savedAfterTitles = list('.saved-group-title').map(e => e.textContent.trim());
            out.savedItemNames = list('.saved-item-name').map(e => e.textContent.trim()).slice(0, 12);
            out.savedAfterCount = list('.saved-item').length;
          }

          // ★ 「合并到人物卡」：预览 → 确认写入
          //   用**自己的探针人物**来测这条链路——不动内置示例人物。
          //   （拿福尔摩斯测的话，合并会改写用户真实数据库里的那张卡。）
          const mergeCid = '__mergeprobe__';
          try {
          // 先建草稿条目 → 走作品通道抽取 → 发布成人物卡
          //   （人物卡的内容来自**作品通道**，才能和后面的资料库抽取形成差异）
          await fetch(base + '/api/library/characters', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({ name: '__mergeprobe__', character_id: mergeCid }),
          });
          await wait(400);
          await fetch(base + '/api/library/characters/' + mergeCid + '/works', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({
              title: '__mergeprobe_work__',
              content: '他作息极不规律，常常整夜不睡。\\n'
                     + '他对化学兴趣浓厚，房间里堆满试管。\\n'
                     + '他相信眼见为实，不轻信传闻。\\n',
            }),
          });
          await wait(800);
          await fetch(base + '/api/library/characters/' + mergeCid + '/extract', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({
              categories: ['trait', 'case', 'experience'],
            }),
          });
          await wait(800);
          // 发布成人物卡——合并只对已发布的人物卡生效
          await fetch(base + '/api/library/characters/' + mergeCid + '/publish', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({}),
          });
          await wait(800);
          // 再从资料库抽一轮（**不同措辞**）→ 合并时才有真差异
          await fetch(base + '/api/materials', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({
              title: '__mergeprobe_book__',
              content: '他在贝克街接待来访者，先看靴子再看袖口。\\n'
                     + '他说：「观察是推理的一半。」\\n'
                     + '他推理从物证开始，先列举所有可能，再逐一排除。\\n'
                     + '他为了实验可以整夜不眠，对化学有近乎痴迷的兴趣。\\n',
            }),
          });
          await wait(800);
          await fetch(base + '/api/library/characters/' + mergeCid + '/extract-library', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({
              categories: ['trait', 'thinking_habit', 'speech_habit', 'case'],
            }),
          });
          await wait(800);
          await openProfile(mergeCid);
          await wait(1200);
          out.mergeBlockVisible = !q('#mergeBlock').classList.contains('hidden');
          if (out.mergeBlockVisible) {
            q('#btnMergePreview').click();
            // 等「合并预览：…」或「预览失败」——
            // 不能等「合并」，因为「正在用大模型合并…」里也有这两个字
            for (let i = 0; i < 300 && q('#mergeHint').textContent.indexOf('预览') < 0
                           && q('#mergeHint').textContent.indexOf('失败') < 0; i++) {
              await wait(1000);
            }
            await wait(2000);
            out.mergeHint = q('#mergeHint').textContent.trim();
            out.mergeGroups = list('#mergePreview .merge-group-title')
              .map(e => e.textContent.trim());
            out.mergeDims = list('#mergePreview .merge-dim-label')
              .map(e => e.textContent.trim());
            out.mergeCols = list('#mergePreview .merge-col').length;
            out.mergeAdded = list('#mergePreview .merge-line.is-added').length;
            out.mergeModified = list('#mergePreview .merge-line.is-modified').length;
            out.mergeBeforeLines = list('#mergePreview .merge-col.before .merge-line').length;
            out.mergeAfterLines = list('#mergePreview .merge-col.after .merge-line').length;
            out.mergeActionsVisible = !q('#mergeActions').classList.contains('hidden');

            // 确认合并
            if (!q('#btnMergeApply').disabled) {
              q('#btnMergeApply').click();
              // 等「已合并」或「合并失败」
              for (let i = 0; i < 180 && q('#mergeHint').textContent.indexOf('已合并') < 0
                             && q('#mergeHint').textContent.indexOf('失败') < 0; i++) {
                await wait(1000);
              }
              await wait(1500);
              out.mergeAppliedHint = q('#mergeHint').textContent.trim();
            }
          }
          } catch (mergeErr) {
            out.mergeError = String(mergeErr && mergeErr.stack || mergeErr);
          }
          // 清理：删掉探针人物（含它刚发布的人物卡）和探针资料
          await fetch(base + '/api/library/characters/' + mergeCid, {
            method: 'DELETE', headers: hdr,
          });
          const mats = await (await fetch(base + '/api/materials', { headers: hdr })).json();
          for (const m of (mats.materials || mats || [])) {
            if (m.title === '__mergeprobe_book__') {
              await fetch(base + '/api/materials/' + m.material_id, {
                method: 'DELETE', headers: hdr,
              });
            }
          }

          // 清理探针（走 API，不点 confirm 按钮）
          if (cid) {
            await fetch(base + '/api/library/characters/' + cid, {
              method: 'DELETE', headers: hdr,
            });
          }
          if (upJson.material_id) {
            await fetch(base + '/api/materials/' + upJson.material_id, {
              method: 'DELETE', headers: hdr,
            });
          }
          return out;
        })()`);
        console.log('[electron] 从资料库提取: ' + JSON.stringify(libFlow, null, 2));
      } catch (err) {
        console.error('[electron] 从资料库提取验证失败:', err);
      }

      // 走一遍「人物卡 detail 页：深度扫描」（M11）
      try {
        const scanFlow = await mainWindow.webContents.executeJavaScript(`(async () => {
          const q = (s) => document.querySelector(s);
          const list = (s) => Array.from(document.querySelectorAll(s));
          const wait = (ms) => new Promise(r => setTimeout(r, ms));
          const out = {};
          const base = window.__DP__.baseUrl;
          const hdr = { 'X-API-Key': 'dev-key', 'Content-Type': 'application/json' };

          // 自己的探针人物 + 一本有章节的探针书
          // 人物名必须**出现在正文里**——出场索引靠名字匹配，
          // 书里没这个人就扫不出任何东西（会显示「未覆盖章节」）。
          const scanCid = '__scanprobe__';
          await fetch(base + '/api/library/characters', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({ name: '波洛', character_id: scanCid, alias: '__scanprobe__' }),
          });
          await wait(400);
          const up = await fetch(base + '/api/materials', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({
              title: '__scanprobe_book__',
              content: '第一章　起\\n\\n老王走进铁匠铺，抡起锤子。\\n\\n“你也来了。”波洛说。\\n\\n老王没有回答。\\n\\n波洛看着炉火，慢慢地说：“事情比我想的复杂。”\\n\\n第二章　承\\n\\n波洛回到旅馆，把外套挂在椅背上。\\n\\n他坐在窗边，翻开那本旧笔记。\\n\\n“再等等。”波洛对侍者说，“我还要再问一个人。”\\n\\n老王答道：“那就等吧。”\\n',
            }),
          });
          const upJson = await up.json();
          out.scanMaterialId = upJson.material_id || null;
          await wait(800);
          await fetch(base + '/api/materials/' + out.scanMaterialId + '/characters', {
            method: 'POST', headers: hdr,
            body: JSON.stringify({ character_id: scanCid }),
          });
          await wait(600);

          await openProfile(scanCid);
          await wait(1500);
          out.scanBlockVisible = !q('#scanBlock').classList.contains('hidden');
          out.scanHasProgress = !!q('#scanProgress');
          out.scanHasCoverage = !!q('#scanCoverage');
          out.scanHasSaveBtn = !!q('#btnSaveScan');

          // 启动扫描，等它跑完
          if (out.scanBlockVisible) {
            q('#btnStartScan').click();
            for (let i = 0; i < 180; i++) {
              await wait(1000);
              const hint = q('#scanHint').textContent || '';
              if (hint.indexOf('完成') >= 0 || hint.indexOf('失败') >= 0) break;
            }
            await wait(2000);
            out.scanHint = q('#scanHint').textContent.trim();
            out.scanCoverageVisible = !q('#scanCoverage').classList.contains('hidden');
            out.scanCells = list('#scanCoverage .scan-cell').length;
            out.scanNotes = list('#scanCoverage .scan-note').map(e => e.textContent.trim());
            out.scanDimTitles = list('#scanFacts .scan-dim-title').map(e => e.textContent.trim());
            out.scanFactCount = list('#scanFacts .scan-fact').length;
            // 扫描结果也应该是**可编辑草稿**
            out.scanEditableTitles = list('#scanFacts .fact-edit-title').length;
            out.scanSaveRowVisible = q('#scanSaveRow')
              ? !q('#scanSaveRow').classList.contains('hidden')
              : false;
            out.scanSaveDisabled = q('#btnSaveScan') ? q('#btnSaveScan').disabled : null;
          }

          // 清理：删掉探针人物 + 探针书
          await fetch(base + '/api/library/characters/' + scanCid, {
            method: 'DELETE', headers: hdr,
          });
          if (out.scanMaterialId) {
            await fetch(base + '/api/materials/' + out.scanMaterialId, {
              method: 'DELETE', headers: hdr,
            });
          }
          return out;
        })()`);
        console.log('[electron] 深度扫描: ' + JSON.stringify(scanFlow, null, 2));
      } catch (err) {
        console.error('[electron] 深度扫描验证失败:', err);
      }

      try {
        const image = await mainWindow.webContents.capturePage();
        fs.writeFileSync(out, image.toPNG());
        console.log(`[electron] 截图已保存: ${out}`);
      } catch (err) {
        console.error('[electron] 截图失败:', err);
      }
      app.isQuiting = true;
      stopBackend();
      app.quit();
    });
  }

  mainWindow.webContents.on(
    'console-message',
    (event, level, message, line, sourceId) => {
      console.log(
        `[renderer:${level}] ${message}  @${sourceId}:${line}`,
      );
    },
  );

  return mainWindow;
}

// ── 菜单 ─────────────────────────────────────────────
function buildMenu() {
  const isMac = process.platform === 'darwin';
  const template = [
    ...(isMac ? [{ role: 'appMenu' }] : []),
    {
      label: '文件',
      submenu: [
        {
          label: '重新加载',
          accelerator: 'CmdOrCtrl+R',
          click: () => mainWindow && mainWindow.reload(),
        },
        { type: 'separator' },
        isMac ? { role: 'close' } : { role: 'quit' },
      ],
    },
    { role: 'editMenu' },
    {
      label: '视图',
      submenu: [
        { role: 'reload' },
        { role: 'toggleDevTools' },
        { type: 'separator' },
        { role: 'resetZoom' },
        { role: 'zoomIn' },
        { role: 'zoomOut' },
        { type: 'separator' },
        { role: 'togglefullscreen' },
      ],
    },
    {
      label: '帮助',
      submenu: [
        {
          label: '关于数字人物',
          click: () => {
            dialog.showMessageBox(mainWindow, {
              type: 'info',
              title: '关于',
              message: `数字人物 ${app.getVersion()}`,
              detail:
                '从文学作品中蒸馏关键人物，并与他们互动、演绎新故事。\n\n' +
                `Electron ${process.versions.electron} · Node ${process.versions.node}\n` +
                `Chromium ${process.versions.chrome}`,
            });
          },
        },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

// ── 生命周期 ─────────────────────────────────────────
//
// 单实例锁的 userData 目录要**区分开发版与打包版**：
// Electron 的单实例锁是按 userData 目录走的，两个版本共用一个目录时，
// 先启动的那个会占住锁，后启动的直接静默退出（开发时表现为“启动没反应”）。
//
// 这里给开发版单独一个目录，两个版本可以同时跑。
if (!app.isPackaged) {
  app.setPath('userData', path.join(app.getPath('appData'), 'digital-person-ui-dev'));
}

const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  console.error(
    '[electron] 已有同版本实例在运行，本次启动退出。' +
      '（开发版与打包版使用不同的 userData 目录，可同时运行）'
  );
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  app.whenReady().then(async () => {
    try {
      const { port, apiKey } = await startBackend();
      buildMenu();
      createWindow({ port, apiKey });
    } catch (err) {
      console.error('[electron] 启动失败:', err);
      dialog.showErrorBox('启动失败', `无法启动数字人物后端：\n${err.message}`);
      app.quit();
    }

    app.on('activate', () => {
      if (BrowserWindow.getAllWindows().length === 0) app.quit();
    });
  });
}

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

app.on('before-quit', () => {
  app.isQuiting = true;
  stopBackend();
});

process.on('exit', stopBackend);
process.on('SIGINT', () => {
  stopBackend();
  process.exit(0);
});
process.on('SIGTERM', () => {
  stopBackend();
  process.exit(0);
});
