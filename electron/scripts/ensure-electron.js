/**
 * 确保 node_modules/electron 的二进制完整可用。
 *
 * 背景：npm 11 默认拦截依赖的 install script（需显式 approve），
 * 而 electron 的二进制正是由 postinstall 下载解压的。
 * 结果是 node_modules/electron/dist 里只有一个残缺的 Electron.app，
 * 启动时报 "Electron failed to install correctly" 或 dyld 缺 Framework。
 *
 * 本脚本幂等：已完整则跳过；否则手动下载官方 zip 并解压，
 * 再补上 install.js 该写但没写的 path.txt。
 */

'use strict';

const fs = require('node:fs');
const path = require('node:path');
const os = require('node:os');
const { execFileSync } = require('node:child_process');

const ELECTRON_DIR = path.join(__dirname, '..', 'node_modules', 'electron');
const DIST = path.join(ELECTRON_DIR, 'dist');

/** 平台 → 官方 zip 名后缀 */
function platformSuffix() {
  const arch = os.arch();
  switch (os.platform()) {
    case 'darwin':
      return arch === 'arm64' ? 'darwin-arm64' : 'darwin-x64';
    case 'win32':
      return arch === 'x64' ? 'win32-x64' : 'win32-arm64';
    case 'linux':
      return arch === 'arm64' ? 'linux-arm64' : 'linux-x64';
    default:
      return null;
  }
}

/** 平台 → path.txt 应写的内容（相对 dist/ 的可执行文件路径） */
function platformPath() {
  switch (os.platform()) {
    case 'darwin':
      return 'Electron.app/Contents/MacOS/Electron';
    case 'win32':
      return 'electron.exe';
    default:
      return 'electron';
  }
}

/** 检查现有安装是否完整 */
function isComplete() {
  const exe = path.join(DIST, platformPath());
  if (!fs.existsSync(exe)) return false;
  if (!fs.existsSync(path.join(ELECTRON_DIR, 'path.txt'))) return false;
  // macOS 还要确认 Framework 存在
  if (os.platform() === 'darwin') {
    const fw = path.join(
      DIST, 'Electron.app', 'Contents', 'Frameworks', 'Electron Framework.framework'
    );
    if (!fs.existsSync(fw)) return false;
  }
  return true;
}

function main() {
  if (!fs.existsSync(ELECTRON_DIR)) {
    console.error('[electron] node_modules/electron 不存在，请先 npm install');
    process.exit(1);
  }

  if (isComplete()) {
    console.log('[electron] 二进制已完整，跳过');
    return;
  }

  const suffix = platformSuffix();
  if (!suffix) {
    console.error('[electron] 不支持的平台:', os.platform());
    process.exit(1);
  }

  const version = require(path.join(ELECTRON_DIR, 'package.json')).version;
  const url = `https://github.com/electron/electron/releases/download/v${version}/electron-v${version}-${suffix}.zip`;
  const zip = path.join(os.tmpdir(), `electron-v${version}-${suffix}.zip`);

  console.log(`[electron] 下载 ${url}`);
  execFileSync('curl', ['-fsSL', '-o', zip, url], { stdio: 'inherit' });

  fs.rmSync(DIST, { recursive: true, force: true });
  fs.mkdirSync(DIST, { recursive: true });
  execFileSync('unzip', ['-q', '-o', zip, '-d', DIST], { stdio: 'inherit' });

  fs.writeFileSync(path.join(ELECTRON_DIR, 'path.txt'), platformPath());
  console.log('[electron] 二进制已就绪:', path.join(DIST, platformPath()));
}

main();
