/**
 * 前端冒烟测试：用最小 DOM 桩把 app.js 真跑一遍。
 *
 * ## 为什么需要它
 *
 * `node --check` 只能查语法。语法完全合法的代码照样能在运行时炸：
 *
 *     loadScanCoverage(cid);   // ← 这个作用域里根本没有 cid
 *
 * 浏览器里表现为：点进人物卡详情页，控制台抛
 * `ReferenceError: cid is not defined`，**详情页渲染中断**——
 * 后面所有内容都不显示，但页面上没有任何报错提示。
 *
 * 静态扫描也抓不到：`cid` 在文件别处确实声明过，
 * 只有做完整的作用域分析才能发现。
 *
 * 所以这里直接**跑**：用 DOM 桩把 app.js 加载起来，
 * 再调用各个页面渲染函数，看有没有 ReferenceError。
 *
 * 用法：node tests/frontend_smoke.mjs
 */

import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const STATIC = path.join(HERE, '..', 'src', 'digital_person', 'web', 'static');

// ── 最小 DOM 桩 ────────────────────────────────────────

/** 当前 document（给 template.content 里的查询用）。 */
let currentDoc = null;

class ClassList {
  constructor(node) { this.node = node; this.set = new Set(); }
  add(...names) { for (const n of names) if (n) this.set.add(n); }
  remove(...names) { for (const n of names) this.set.delete(n); }
  contains(n) { return this.set.has(n); }
  toggle(n, force) {
    const want = force === undefined ? !this.set.has(n) : !!force;
    if (want) this.set.add(n); else this.set.delete(n);
    return want;
  }
  get value() { return [...this.set].join(' '); }
}

class StubNode {
  constructor(tag = 'div') {
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.parentNode = null;
    this.attributes = {};
    this.style = {};
    this.dataset = {};
    this._text = '';
    this._listeners = {};
    this.classList = new ClassList(this);
    this.disabled = false;
    this.value = '';
    this.checked = false;
    this.hidden = false;
    this.type = '';
    this.rows = 0;
    this.options = [];
  }

  /** ``<template>`` 的内容——桩里任何元素都当模板用。 */
  get content() {
    if (!this._content) {
      const doc = currentDoc;
      const frag = new StubNode('#fragment');
      frag.content = new StubNode('#fragment-content');
      frag.querySelector = (sel) => (doc ? doc.querySelector(sel) : null);
      frag.querySelectorAll = (sel) => (doc ? doc.querySelectorAll(sel) : []);
      frag.cloneNode = () => {
        const copy = new StubNode('#fragment');
        copy.querySelector = (sel) => (doc ? doc.querySelector(sel) : null);
        copy.querySelectorAll = (sel) => (doc ? doc.querySelectorAll(sel) : []);
        return copy;
      };
      this._content = frag;
    }
    return this._content;
  }
  set content(v) { this._content = v; }

  get id() { return this.attributes.id || ''; }
  set id(v) { this.attributes.id = v; }

  get className() { return this.classList.value; }
  set className(v) {
    this.classList.set = new Set(String(v).split(/\s+/).filter(Boolean));
  }

  get children() { return this.childNodes.filter((n) => n instanceof StubNode); }

  get textContent() {
    if (this.childNodes.length === 0) return this._text;
    return this.childNodes.map((n) => n.textContent).join('');
  }
  set textContent(v) {
    // 真实 DOM：赋值后文本成为子文本节点——
    // 之后 appendChild 的元素会和文本**共存**。
    // 桩早期只写 _text，appendChild 后 getter 忽略 _text，
    // 「第 1 章」+ 徽标这样的组合就丢了前半段。
    this.childNodes = [];
    const text = v === undefined || v === null ? '' : String(v);
    if (text) {
      const n = new StubNode('#text');
      n._text = text;
      n.parentNode = this;
      this.childNodes.push(n);
    }
    this._text = text;
  }

  get innerHTML() { return this._html || ''; }
  set innerHTML(v) {
    this._html = v === undefined || v === null ? '' : String(v);
    this.childNodes = [];
    this._text = '';
  }

  appendChild(node) {
    node.parentNode = this;
    this.childNodes.push(node);
    return node;
  }
  insertBefore(node, ref) {
    const i = ref ? this.childNodes.indexOf(ref) : -1;
    node.parentNode = this;
    if (i < 0) this.childNodes.push(node);
    else this.childNodes.splice(i, 0, node);
    return node;
  }
  removeChild(node) {
    const i = this.childNodes.indexOf(node);
    if (i >= 0) this.childNodes.splice(i, 1);
    node.parentNode = null;
    return node;
  }
  replaceChildren(...nodes) {
    this.childNodes = [];
    this._text = '';
    for (const n of nodes) this.appendChild(n);
  }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }

  addEventListener(type, fn) {
    (this._listeners[type] = this._listeners[type] || []).push(fn);
  }
  removeEventListener(type, fn) {
    const arr = this._listeners[type] || [];
    const i = arr.indexOf(fn);
    if (i >= 0) arr.splice(i, 1);
  }
  dispatchEvent(evt) {
    const arr = this._listeners[evt.type] || [];
    for (const fn of arr.slice()) fn.call(this, evt);
    return true;
  }
  click() { this.dispatchEvent({ type: 'click', target: this }); }
  focus() {}
  blur() {}

  setAttribute(k, v) { this.attributes[k] = v; }
  getAttribute(k) { return this.attributes[k]; }
  removeAttribute(k) { delete this.attributes[k]; }
  hasAttribute(k) { return k in this.attributes; }

  closest() { return null; }
  getBoundingClientRect() {
    return { x: 0, y: 0, width: 0, height: 0, top: 0, left: 0, right: 0, bottom: 0 };
  }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  get scrollWidth() { return 0; }
  get clientWidth() { return 0; }
  get scrollHeight() { return 0; }
}

class StubDocument extends StubNode {
  constructor() {
    super('#document');
    this.byId = new Map();
    this.documentElement = new StubNode('html');
    this.body = new StubNode('body');
    this.appendChild(this.documentElement);
    this.documentElement.appendChild(this.body);
  }
  createElement(tag) { return new StubNode(tag); }
  createTextNode(text) {
    const n = new StubNode('#text');
    n._text = String(text);
    return n;
  }
  getElementById(id) { return this.querySelector('#' + id); }
  querySelector(sel) {
    if (typeof sel !== 'string') return null;
    const id = sel.trim().match(/^#([\w-]+)$/);
    if (id) {
      if (!this.byId.has(id[1])) {
        const n = new StubNode('div');
        n.id = id[1];
        this.byId.set(id[1], n);
        this.body.appendChild(n);
      }
      return this.byId.get(id[1]);
    }
    // 组合选择器（'#a .b'、'.tab'）——桩里返回空
    return null;
  }
  querySelectorAll() { return []; }
}

// ── 后端响应桩 ─────────────────────────────────────────

const OPTIONS = {
  fact_categories: [
    { key: 'trait', label: '性格' },
    { key: 'case', label: '案例' },
    { key: 'experience', label: '经历' },
  ],
  library_categories: [
    { key: 'trait', label: '性格', definition: '从他反复出现的行为里归纳出稳定的性格特质。', purpose: '决定他遇到事情时的第一反应。' },
    { key: 'values', label: '价值观', definition: '通过人物的言行，总结他的价值观。', purpose: '决定他什么会做、什么坚决不做。' },
    { key: 'worldview', label: '世界观', definition: '通过小说中的人物的言行，总结他的世界观。', purpose: '决定他如何理解陌生情况。' },
    { key: 'life_philosophy', label: '人生观', definition: '通过小说中的人物的言行，总结他的人生观。', purpose: '决定他对时间与挫折的态度。' },
    { key: 'thinking_habit', label: '思考习惯', definition: '根据人物的言行去推测他的思考习惯。', purpose: '为了在新故事里演绎这个人物的思考，并且可以驱动人物去行动。' },
    { key: 'speech_habit', label: '表达习惯', definition: '根据他的语言，提取他表达事物和思想的习惯。', purpose: '为了以后能够演绎新的故事。' },
    { key: 'case', label: '经验', definition: '直接总结整个小说中的各个桥段和经历。', purpose: '新故事里可调用的素材。' },
    { key: 'experience', label: '经历', definition: '按书中的先后顺序，归纳他经历过的事。', purpose: '构成他的人生履历。' },
    { key: 'story_synopsis', label: '故事梗概', definition: '这份资料整体讲了一个什么故事。', purpose: '供人检视资料本身。' },
  ],
  library_person_categories: [],
  material_categories: [{ key: 'book', label: '书籍' }],
  evidence_policies: [{ key: 'shared', label: '公平线索' }],
  beat_templates: [{ key: 'default', label: '通用五拍' }],
  saved_dimension_groups: [
    { key: 'trait', label: '性格' },
    { key: 'values', label: '三观' },
  ],
  scan_dimensions: [
    { key: 'trait', label: '性格' },
    { key: 'speech_habit', label: '表达习惯' },
    { key: 'thinking_habit', label: '思考习惯' },
  ],
  scan_event_kinds: [],
  scan_roles: [],
  scan_value_markers: [],
  story_synopsis_category: 'story_synopsis',
  chapter_observation_kinds: [
    { key: 'speech_habit', label: '语言习惯' },
    { key: 'thinking_pattern', label: '思考方式' },
  ],
};

const REVIEW_QUEUE = [
  {
    instance_id: 'run_0000',
    work: '血字的研究',
    character_name: '福尔摩斯',
    character_id: 'holmes',
    node: 'review',
    stage: '待人工审核',
    summary: '冷静、观察敏锐',
    evidence_coverage: 0.5,
    comments: 1,
  },
];

const CHAPTER_PROFILE = {
  chapter_no: 1,
  chapter_title: '第一章一位重要的旅客',
  story_line: '波洛在叙利亚解决危机后登车赴伊斯坦布尔。',
  turning_point: '任务完成转入旅行，留下密谈疑点。',
  observations: [
    { kind: 'speech_habit', title: '下结论必留余地', detail: '不说死，补「有可能」', quote: '那就但愿如此吧。', strength: 'certain' },
    { kind: 'behavior_habit', title: '对服务以小费致意', detail: '给列车员小费', quote: '波洛往他手里放了一张折拢的钞票。', strength: 'uncertain' },
    { kind: 'value', title: '恩义重于荣誉', detail: '谦逊推辞功劳', quote: '', strength: 'certain' },
  ],
};

const REVIEW_DETAIL = {
  instance_id: 'run_0000',
  workflow_id: 'distillation',
  node: 'review',
  stage: '待人工审核',
  paused: true,
  work: '血字的研究',
  character_name: '福尔摩斯',
  status: 'pending',
  card: {
    meta: { name: '福尔摩斯', author: '柯南·道尔' },
    profile: { overview: '观察入微' },
    core_traits: {
      summary: '冷静、观察敏锐',
      traits: [{ name: '观察入微', intensity: 0.9, evidence: [{ quote: '排除一切不可能', source: '《血字的研究》' }] }],
    },
    intellect: { reasoning_style: '先列举可能，再逐一排除' },
    knowledge: { notable_ignorance: ['现代科技'] },
    expression_style: { catchphrases: ['我亲爱的华生'] },
    hard_constraints: ['不得使用现代词汇'],
  },
  evidence_coverage: 0.5,
  report: { summary: '证据覆盖率 50%', notes: ['知识域偏薄'], unknown_dimensions: ['knowledge'] },
  comments: [{ reviewer: '张三', approved: false, dimension: 'overall', comment: '口头禅待补' }],
};

const CHARACTER_ID = 'probe_char';

const DETAIL = {
  entry: {
    character_id: CHARACTER_ID,
    name: '探针人物',
    role: '侦探',
    nation: '中国',
    aliases: ['探针'],
    source_works: ['探针书'],
    author: '某人',
    notes: '',
    status: 'published',
    created_at: '',
    updated_at: '',
  },
  works: [],
  facts: [
    {
      fact_id: 'f1',
      character_id: CHARACTER_ID,
      material_id: 'm1',
      category: 'trait',
      title: '谨慎',
      detail: '先观察再下结论。',
      evidence: [{ quote: '先看靴子。', source: '《探针书》' }],
      source_kind: 'library',
    },
  ],
  facts_by_category: {},
  facts_by_library_category: {
    trait: [
      {
        fact_id: 'f1',
        character_id: CHARACTER_ID,
        material_id: 'm1',
        category: 'trait',
        title: '谨慎',
        detail: '先观察再下结论。',
        evidence: [{ quote: '先看靴子。', source: '《探针书》' }],
        source_kind: 'library',
      },
    ],
  },
  facts_by_scan_category: {
    trait: [
      {
        fact_id: 's1',
        character_id: CHARACTER_ID,
        material_id: 'm1',
        category: 'trait',
        title: '讲究条理',
        detail: '列时间表、清理护照。',
        evidence: [{ quote: '他把吸水纸弄平。', source: '《探针书》' }],
        source_kind: 'scan',
      },
    ],
  },
  facts_by_source: { library: 1, scan: 1 },
  story_synopses: [],
  material_ids: ['m1'],
  category_labels: {},
  library_category_labels: {},
  library_categories: [],
  chunk_total: 1,
  card: {
    meta: {
      character_id: CHARACTER_ID,
      name: '探针人物',
      role: '侦探',
      nation: '中国',
      era: '',
      source_works: ['探针书'],
      aliases: ['探针'],
      version: '1.0',
    },
    core_traits: { traits: [{ name: '谨慎', detail: '先观察再下结论。' }] },
    intellect: { thinking_habits: [], reasoning_style: '归纳' },
    expression_style: { habits: [], tone: '平静' },
    worldview: { worldview: '', values: '', life_philosophy: '' },
    experience: { known_cases: [], timeline: [] },
  },
  saved_dimensions: [],
};

function jsonResponse(payload) {
  return {
    ok: true,
    status: 200,
    statusText: 'OK',
    json: async () => payload,
    text: async () => JSON.stringify(payload),
  };
}

const ROUTES = [
  [/^\/api\/options$/, OPTIONS],
  [/^\/api\/review\/queue$/, REVIEW_QUEUE],
  [/^\/api\/review\/[^/]+$/, REVIEW_DETAIL],
  [/^\/api\/scenarios$/, { scenarios: [] }],
  [/^\/api\/library\/characters$/, []],
  [/^\/api\/materials$/, []],
  [/^\/api\/library\/characters\/[^/]+$/, DETAIL],
  [/^\/api\/library\/characters\/[^/]+\/scan$/, { job_id: 'scan_x' }],
  [/^\/api\/library\/characters\/[^/]+\/events$/, { events: [] }],
  [/^\/api\/library\/characters\/[^/]+\/scenes$/, { scenes: [] }],
];

function makeFetch(calls) {
  return async (url, options = {}) => {
    const path = String(url).replace(/^https?:\/\/[^/]+/, '').split('?')[0];
    calls.push({ path, method: options.method || 'GET' });
    for (const [re, payload] of ROUTES) {
      if (re.test(path)) return jsonResponse(payload);
    }
    return jsonResponse({});
  };
}

// ── 执行 ───────────────────────────────────────────────

const failures = [];
const doc = new StubDocument();
currentDoc = doc;
const calls = [];

class StubEventSource {
  constructor() { this.listeners = {}; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  removeEventListener() {}
  close() {}
}

const sandbox = {
  console,
  setTimeout,
  clearTimeout,
  setInterval,
  clearInterval,
  queueMicrotask,
  document: doc,
  fetch: makeFetch(calls),
  EventSource: StubEventSource,
  Event: class { constructor(type, init = {}) { this.type = type; Object.assign(this, init); } },
  location: { href: 'http://127.0.0.1/', origin: 'http://127.0.0.1' },
  localStorage: {
    _d: {},
    getItem(k) { return this._d[k] ?? null; },
    setItem(k, v) { this._d[k] = String(v); },
    removeItem(k) { delete this._d[k]; },
  },
  navigator: { userAgent: 'node' },
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
sandbox.self = sandbox;

const ctx = vm.createContext(sandbox);

const src = fs.readFileSync(path.join(STATIC, 'app.js'), 'utf-8');
vm.runInContext(src, ctx, { filename: 'app.js' });

// 等初始化 IIFE 跑完
await new Promise((r) => setTimeout(r, 50));

/** 调一个前端函数，把 ReferenceError 之类的抛出来。 */
async function call(name, ...args) {
  const fn = ctx[name];
  if (typeof fn !== 'function') {
    failures.push(`前端没有函数 ${name}`);
    return undefined;
  }
  try {
    return await fn(...args);
  } catch (err) {
    failures.push(`${name}() 抛错：${err && err.stack ? err.stack.split('\n')[0] : err}`);
    return undefined;
  }
}

// ── 各页面渲染路径 ─────────────────────────────────────

await call('openProfile', CHARACTER_ID);          // 人物卡 detail 页
await call('openProfile', 'no_such_character');   // 不存在的人物
await call('loadLibrary');
await call('loadMaterials');
await call('loadScanCoverage', CHARACTER_ID);
await call('renderOptions');

// 审核台：队列 + 详情渲染
await call('loadReviewQueue');
await call('renderReviewDetail', REVIEW_DETAIL);

// 章级档案：故事线 + 转折点 + 观察项（含引文、归属强度、统计徽标）。
// 早期 bug：后端没把观察项装配进 profiles，前端这块只剩故事线——
// 冒烟必须真实渲染一次，徽标文本里就能看出数据在不在。
{
  const before = failures.length;
  const node = await call('renderChapterProfile', CHAPTER_PROFILE);
  const text = (node && node.textContent) || '';
  if (!text.includes('第 1 章')) failures.push('章级档案缺少章号');
  if (!text.includes('波洛在叙利亚')) failures.push('章级档案缺少故事线');
  if (!text.includes('观察 3 · 引文 2/3')) failures.push('章级档案缺少统计徽标');
  if (!text.includes('下结论必留余地')) failures.push('章级档案缺少观察项标题');
  if (!text.includes('那就但愿如此吧')) failures.push('章级档案缺少逐字引文');
  if (!text.includes('〔归属未确证〕')) failures.push('章级档案缺少归属强度标记');
  if (failures.length > before) {
    console.error('  renderChapterProfile 输出：', text.slice(0, 300));
  }
}

// 覆盖度报告：章节链路的字段要真的渲染出来。
// 事件链路的字段（批次 / 章级摘要 / 维度归纳）已经删掉——
// 这里顺带确认没有残留的旧字段读取把渲染炸掉。
{
  const before = failures.length;
  await call('renderScanCoverage', {
    total_scenes: 40,
    character_scenes: 30,
    chapters_total: 3,
    chapters_profiled: 3,
    chapters_cached: 1,
    observation_counts: { speech_habit: 2, thinking_pattern: 1 },
    weak_observations: [
      { kind: 'speech_habit', title: '爱说反话', reason: '只在 1 章出现，门槛是 2 章' },
    ],
    empty_kinds: [
      { kind: 'value', label: '价值观', error: '所有章节都没有产出这一类' },
    ],
    failed_chapters: [{ chapter_no: 2, error: '模型调用失败' }],
    chapters_missed: [4],
    profile_status: 'done',
    structure: 'chapters',
  });
  const node = sandbox.document.querySelector('#scanCoverage');
  const text = (node && node.textContent) || '';
  for (const needle of [
    '3 / 3', '观察项', '第2章', '未覆盖章节：4',
    '所有章节都没有产出这几类观察', '爱说反话', '人物总纲：已生成',
  ]) {
    if (!text.includes(needle)) failures.push(`覆盖度报告缺少：${needle}`);
  }
  if (failures.length > before) {
    console.error('  renderScanCoverage 输出：', text.slice(0, 300));
  }
}

// 资料库抽取面板现在只挂在「添加人物」页
await call('mountLibExtractPanel', 'addExtractHost', CHARACTER_ID);
await call('ensureLibExtractPanel');

// 抽取结果草稿渲染（资料库通道；扫描结果只读展示）
await call('renderLibExtractResult', DETAIL.facts_by_library_category.trait);
await call('updateLibSaveState');

// 维度选择器必须显示后端下发的定义与用途——
// 用户勾选前就要知道会得到什么、抽出来干什么用。
// state 是 app.js 顶层的 const，不挂在 sandbox 上——
// 用一小段代码在同一个上下文里设置它。
vm.runInContext(
  'state.options = ' + JSON.stringify(OPTIONS) + ';',
  ctx,
);
await call('renderLibCatPicker');
// 面板住在 <template> 里，不在文档树上——
// 所以要看模板内容（这正是 renderLibCatPicker 填的那一份）。
const tpl = sandbox.document.getElementById('libExtractPanelTpl');
const picker = (tpl && tpl.content && tpl.content.querySelector('#libCatPicker')) ||
  sandbox.document.querySelector('#libCatPicker');
if (picker) {
  // 桩 DOM 里 appendChild 不写 innerHTML，所以看 textContent。
  const text = picker.textContent || '';
  for (const needle of [
    '直接总结整个小说中的各个桥段和经历',
    '为了以后能够演绎新的故事',
    '驱动人物去行动',
  ]) {
    if (!text.includes(needle)) {
      failures.push(`维度选择器没有显示定义/用途：${needle}`);
    }
  }
}

if (failures.length) {
  console.error('前端冒烟测试失败：');
  for (const f of failures) console.error('  - ' + f);
  process.exit(1);
}
console.log('前端冒烟测试通过：' + calls.length + ' 次后端调用，' +
  Object.keys(ctx).filter((k) => typeof ctx[k] === 'function').length + ' 个函数可用');
