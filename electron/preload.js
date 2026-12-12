/**
 * 预加载脚本 —— 在页面加载前把后端连接信息注入渲染进程。
 *
 * 通过 contextBridge 暴露只读配置，渲染进程拿不到 Node API，
 * 也不需要知道 API Key 从哪来。
 */

'use strict';

const { contextBridge } = require('electron');

/** 从 Electron 的 additionalArguments 中解析出 `--dp-xxx=yyy` 形式的参数。 */
function parseArgs(argv) {
  const out = {};
  for (const arg of argv) {
    if (typeof arg !== 'string') continue;
    const match = /^--dp-([\w-]+)=(.*)$/.exec(arg);
    if (match) out[match[1]] = match[2];
  }
  return out;
}

const args = parseArgs(process.argv);

contextBridge.exposeInMainWorld('__DP__', {
  /** 后端地址，如 http://127.0.0.1:53211 */
  baseUrl: args['base-url'] || '',
  /** API Key */
  apiKey: args['api-key'] || '',
  /** 是否运行在 Electron 中 */
  inElectron: true,
  /** 平台信息，便于前端做差异化显示 */
  platform: process.platform,
});
