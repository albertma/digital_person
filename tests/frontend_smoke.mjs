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
    { key: 'strength', label: '长处' },
    { key: 'weakness', label: '短处' },
  ],
  profile_fact_categories: [
    { key: 'profile_overview', label: '人物总纲' },
    { key: 'profile_throughline', label: '行事主线' },
    { key: 'strength', label: '长处' },
    { key: 'weakness', label: '短处' },
  ],
  relation_types: [
    { key: 'friend', label: '朋友' },
    { key: 'enemy', label: '敌人' },
  ],
  relation_change_kinds: [
    { key: 'formed', label: '建立' },
    { key: 'strengthened', label: '加深' },
    { key: 'strained', label: '裂痕' },
  ],
  relation_bases: [
    { key: 'first_meeting', label: '初次相见' },
    { key: 'favor', label: '恩义相助' },
  ],
  relation_polarities: [
    { key: 'positive', label: '亲近' },
    { key: 'negative', label: '对立' },
    { key: 'neutral', label: '中性' },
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

const REL_GRAPH_CLUSTERED = {
  character_id: CHARACTER_ID,
  material_id: 'm1',
  material_title: '探针书',
  at_chapter: 0,
  chapters_total: 3,
  works: [{ material_id: 'm1', title: '探针书', edges: 4, chapters_total: 3 }],
  nodes: [
    { id: CHARACTER_ID, name: '探针人物', kind: 'self' },
    { id: 'name:m1:华生', name: '华生', kind: 'unresolved' },
    { id: 'name:m1:雷斯垂德', name: '雷斯垂德', kind: 'unresolved' },
    { id: 'name:m1:哈德森', name: '哈德森', kind: 'unresolved' },
  ],
  edges: [
    {
      source: CHARACTER_ID, source_name: '探针人物',
      target: 'name:m1:华生', target_name: '华生', material_id: 'm1',
      material_title: '探针书',
      state: { relation_type: 'friend', label: '搭档', polarity: 'positive', change_kind: 'formed', basis: 'favor', summary: '', from_chapter: 1, until_chapter: null, evidence: [] },
      history: [],
    },
    {
      source: 'name:m1:雷斯垂德', source_name: '雷斯垂德',
      target: 'name:m1:哈德森', target_name: '哈德森', material_id: 'm1',
      material_title: '探针书',
      state: { relation_type: 'colleague', label: '同僚', polarity: 'neutral', change_kind: 'sustained', basis: 'employment', summary: '', from_chapter: 1, until_chapter: null, evidence: [] },
      history: [],
    },
  ],
  weak: [],
};


const MERGE_PREVIEW = {
  character_id: CHARACTER_ID,
  name: '探针人物',
  version_before: '1.0',
  version_after: '1.0+1',
  pending_facts: 1,
  dimensions: [
    {
      dimension: '关系',
      group: '关系',
      label: '关系',
      before: ['华生：搭档'],
      after: ['华生：长期搭档'],
      added: [],
      removed: [],
      modified: ['华生'],
    },
  ],
  card: {
    meta: { name: '探针人物' },
    relationships: [
      { target: '华生', relation: '长期搭档', polarity: 'positive', status: 'active' },
    ],
  },
};


const REL_GRAPH = {
  character_id: CHARACTER_ID,
  material_id: 'm1',
  material_title: '探针书',
  at_chapter: 0,
  chapters_total: 3,
  works: [{ material_id: 'm1', title: '探针书', edges: 1, chapters_total: 3 }],
  nodes: [
    { id: CHARACTER_ID, name: '探针人物', kind: 'self' },
    { id: 'name:m1:华生', name: '华生', kind: 'unresolved' },
  ],
  edges: [
    {
      source: CHARACTER_ID,
      source_name: '探针人物',
      target: 'name:m1:华生',
      target_name: '华生',
      material_id: 'm1',
      material_title: '探针书',
      state: {
        state_id: 's1',
        target_name: '华生',
        relation_type: 'friend',
        label: '搭档',
        polarity: 'positive',
        change_kind: 'strengthened',
        basis: 'favor',
        summary: '共同破案后成为长期合作者',
        from_chapter: 2,
        until_chapter: null,
        evidence: [{ quote: '这一次你来记录。', source: '第2章' }],
      },
      history: [
        { from_chapter: 2, change_kind: 'formed', summary: '初见', relation_type: 'friend', basis: 'first_meeting' },
        { from_chapter: 3, change_kind: 'strengthened', summary: '共同破案后互相信任', relation_type: 'friend', basis: 'favor' },
      ],
    },
  ],
  weak: [
    {
      source_name: '探针人物',
      target_name: '雷斯垂德',
      reason: '只在 1 章出现，门槛是 2 章',
    },
  ],
};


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
    relationships: [
      {
        target: '华生',
        relation: '搭档',
        attitude: '高度信赖',
        material_id: 'm1',
        since_chapter: 1,
        status: 'active',
        polarity: 'positive',
        evidence: [{ quote: '这一次你来记录。', source: '第1章' }],
        history: [{ chapter_no: 1, change_kind: 'formed', summary: '初见' }],
      },
    ],
  },
  saved_dimensions: [],
  relation_items: [
    {
      target: '华生',
      material_id: 'm1',
      material_title: '探针书',
      relation_type: 'friend',
      label: '搭档',
      polarity: 'positive',
      change_kind: 'formed',
      summary: '初见即认可对方的观察力',
      from_chapter: 1,
      until_chapter: null,
      status: 'active',
      evidence: [{ quote: '这一次你来记录。', source: '第1章' }],
      history: [{ chapter_no: 1, change_kind: 'formed', summary: '初见' }],
    },
  ],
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
  [/^\/api\/library\/characters\/[^/]+\/relations$/, REL_GRAPH],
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
  URLSearchParams,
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

const silhouetteSrc = fs.readFileSync(
  path.join(STATIC, 'silhouettes.js'),
  'utf-8',
);
vm.runInContext(silhouetteSrc, ctx, { filename: 'silhouettes.js' });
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

// 当前人物关系面板：只显示人物卡上已保存的关系
{
  const box = sandbox.document.querySelector('#currentRelations');
  const text = (box && box.textContent) || '';
  for (const needle of ['华生', '搭档', '第 1 章起', '已保存 1 条关系', '初见']) {
    if (!text.includes(needle)) failures.push('当前人物关系缺少：' + needle);
  }
}

// 提取面板：关系与人物特性并列展示（合并前的草稿）
{
  const box = sandbox.document.querySelector('#scanRelations');
  const text = (box && box.textContent) || '';
  for (const needle of ['人物关系', '华生', '搭档', '第 1 章', '探针书']) {
    if (!text.includes(needle)) failures.push('提取面板关系清单缺少：' + needle);
  }
}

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

// 特性来源：每条观察项要能追到它在哪章、凭什么原文总结出来
{
  await call('renderTraitSources', [CHAPTER_PROFILE]);
  const box = sandbox.document.querySelector('#traitSources');
  const text = (box && box.textContent) || '';
  for (const needle of ['下结论必留余地', '第 1 章', '那就但愿如此吧', '1 章']) {
    if (!text.includes(needle)) failures.push('特性来源缺少：' + needle);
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

// 扫描收尾：按钮必须复位，并提示下一步
{
  await call('finishScan', CHARACTER_ID, { status: 'done', coverage: {} });
  const btn = sandbox.document.querySelector('#btnStartScan');
  const next = sandbox.document.querySelector('#scanNextStep');
  if (!btn || btn.disabled || btn.textContent !== '重新扫描') {
    failures.push('扫描完成后按钮没有复位：' + (btn && btn.textContent));
  }
  if (next && next.classList.contains('hidden')) failures.push('扫描完成后没有提示下一步');
}

// 合并预览：修改后的关系图谱 + 文字对比
{
  await call('renderMergePreview', MERGE_PREVIEW);
  const graph = sandbox.document.querySelector('#mergeRelationGraph');
  const svg = String((graph && graph.innerHTML) || '');
  if (!svg.includes('<svg')) failures.push('合并预览没有渲染关系图');
  if (!svg.includes('华生')) failures.push('合并后的关系图缺少对方');
  if (!svg.includes('长期搭档')) failures.push('合并后的关系图缺少关系描述');
  const preview = sandbox.document.querySelector('#mergePreview');
  const text = (preview && preview.textContent) || '';
  if (!text.includes('长期搭档')) failures.push('合并预览缺少关系改动');
}

// 合并预览：有整本书图谱时画整本书（不只人物卡那几条），并高亮人物卡关系
{
  const previewWithGraph = {
    ...MERGE_PREVIEW,
    relation_works: [{ material_id: 'm1', title: '探针书', edges: 2 }],
    relation_graph: REL_GRAPH_CLUSTERED,
  };
  await call('renderMergePreview', previewWithGraph);
  const graph = sandbox.document.querySelector('#mergeRelationGraph');
  const svg = String((graph && graph.innerHTML) || '');
  if (!svg.includes('哈德森') || !svg.includes('雷斯垂德')) {
    failures.push('合并预览没有显示整本书的其他人物');
  }
  if (!svg.includes('has-card-edges') || !svg.includes('is-card')) {
    failures.push('合并预览没有高亮人物卡关系');
  }
  const hint = sandbox.document.querySelector('#mergeRelHint');
  const hintText = (hint && hint.textContent) || '';
  if (!hintText.includes('4 人') || !hintText.includes('2 条关系')) {
    failures.push('合并预览没有显示整本书图谱人数/关系数：' + hintText);
  }
}

// 合并预览：按特性分步显示
{
  await call('renderMergeSteps', null);
  const box = sandbox.document.querySelector('#mergeSteps');
  const pending = (box && box.textContent) || '';
  if (!pending.includes('等待中') || !pending.includes('性格')) {
    failures.push('合并步骤未显示等待状态：' + pending.slice(0, 120));
  }
  if (!pending.includes('长处') || !pending.includes('短处')) {
    failures.push('合并步骤缺少长处/短处：' + pending.slice(0, 160));
  }
  if (!pending.includes('关系')) {
    failures.push('合并步骤缺少关系：' + pending.slice(0, 200));
  }
  await call('renderMergeSteps', {
    dimensions: [{ group: '性格', added: ['a'], modified: [], removed: [] }],
  });
  const done = (sandbox.document.querySelector('#mergeSteps').textContent) || '';
  if (!done.includes('有改动') || !done.includes('无改动')) {
    failures.push('合并步骤未显示改动结果：' + done.slice(0, 160));
  }
}

// detail 页 Tab 切换：一次只显示一个面板
{
  await call('switchProfileTab', 'extract');
  const ex = sandbox.document.querySelector('#ptab-extract');
  const pr = sandbox.document.querySelector('#ptab-profile');
  if (ex.classList.contains('hidden')) failures.push('提取面板应显示');
  if (!pr.classList.contains('hidden')) failures.push('人物特性面板应隐藏');
}
{
  await call('switchProfileTab', 'current-relations');
  const cur = sandbox.document.querySelector('#ptab-current-relations');
  if (cur.classList.contains('hidden')) failures.push('当前人物关系面板应显示');
}
{
  await call('switchProfileTab', 'relations');
  const rel = sandbox.document.querySelector('#ptab-relations');
  const ex = sandbox.document.querySelector('#ptab-extract');
  if (rel.classList.contains('hidden')) failures.push('关系面板应显示');
  if (!ex.classList.contains('hidden')) failures.push('切到关系后提取面板应隐藏');
}

// 人物关系图谱：图 + 边列表 + 边详情（时间 / 书 / 怎么建立）
{
  await call('renderRelations', REL_GRAPH);
  const graph = sandbox.document.querySelector('#relGraph');
  const svg = String((graph && graph.innerHTML) || '');
  if (!svg.includes('<svg')) failures.push('关系图没有渲染 SVG');
  for (const needle of [
    'rel-link', 'data-node', 'marker-end', 'rel-viewport',
    'rel-avatar-bg', 'sil-cn-hero',
  ]) {
    if (!svg.includes(needle)) failures.push('关系图缺少交互结构：' + needle);
  }
  const library = ctx.SILHOUETTE_LIBRARY || sandbox.SILHOUETTE_LIBRARY;
  if (!library || library.list().length < 8) {
    failures.push('剪影库没有加载或条目不足');
  }
  const legend = sandbox.document.querySelector('#relLegend');
  const legendText = (legend && legend.textContent) || '';
  for (const needle of ['亲近', '对立', '已结束', 'A → B']) {
    if (!legendText.includes(needle)) failures.push('图例缺少：' + needle);
  }
  const list = sandbox.document.querySelector('#relEdges');
  const listText = (list && list.textContent) || '';
  for (const needle of ['探针人物 → 华生', '搭档', '第 2 章起']) {
    if (!listText.includes(needle)) failures.push('关系列表缺少：' + needle);
  }
  if (!svg.includes('rel-svg-edge')) failures.push('关系图没有画连线上的关系标签');
  const weak = sandbox.document.querySelector('#relWeak');
  if (!((weak && weak.textContent) || '').includes('门槛')) {
    failures.push('弱关系区没有渲染门槛原因');
  }
  const label = sandbox.document.querySelector('#relChapterLabel');
  if (!((label && label.textContent) || '').includes('共 3 章')) {
    failures.push('时间轴标签缺少总章数');
  }
  await call('renderRelationDetail', REL_GRAPH.edges[0]);
  const detail = sandbox.document.querySelector('#relDetail');
  const detailText = (detail && detail.textContent) || '';
  for (const needle of ['探针书', '第 2 章建立', '初次相见', '这一次你来记录', '加深']) {
    if (!detailText.includes(needle)) failures.push('边详情缺少：' + needle);
  }
}

// 力导向 + 社区归类：人多时要散开，并把「一伙人」圈出来
{
  await call('renderRelations', REL_GRAPH_CLUSTERED);
  const svg = String(
    (sandbox.document.querySelector('#relGraph') || {}).innerHTML || '',
  );
  if (!svg.includes('rel-hull')) failures.push('关系图没有画社区背景圈');
  if (!svg.includes('等')) failures.push('社区背景圈缺少分组标签');
}

// 章节进度行：显示已完成/总数与剩余章数
{
  await call('bumpScanChapter', { total: 3, index: 1 });
  const node = sandbox.document.querySelector('#scanChapterProgress');
  const text = (node && node.textContent) || '';
  if (!text.includes('1 / 3') || !text.includes('剩余 2 章')) {
    failures.push('章节进度行没有显示完成数与剩余数：' + text);
  }
}

// 扫描终态兜底：SSE 漏事件时，轮询拿到终态也要恢复按钮
{
  await call('finishScan', CHARACTER_ID, {
    status: 'done',
    coverage: { chapters_total: 2, chapters_profiled: 2, observation_counts: {} },
  });
  const btn = sandbox.document.querySelector('#btnStartScan');
  if (!btn || btn.disabled || btn.textContent !== '重新扫描') {
    failures.push('扫描完成后按钮没有恢复：' + (btn && btn.textContent));
  }
}

// 已保存的人物卡只显示总结（标题 + 说明），不显示逐字引文或条数
{
  const previous = DETAIL.saved_dimensions;
  DETAIL.saved_dimensions = [{
    key: 'trait',
    label: '性格',
    items: [{
      name: '先看现场再问话',
      detail: '先到现场核对物证，再询问证人。',
      intensity: 0.6,
      evidence: [
        { quote: '在卧铺车厢门口的踏脚板旁，站着一个年轻的法国陆军中尉…', source: '第1章' },
        { quote: '列车预定要在九点十五分再开出…', source: '第4章' },
      ],
    }],
  }];
  await call('openProfile', CHARACTER_ID);
  const box = sandbox.document.querySelector('#profileBody');
  const text = (box && box.textContent) || '';
  if (!text.includes('先看现场再问话') || !text.includes('先到现场核对物证')) {
    failures.push('总结条目没有显示：' + text.slice(0, 200));
  }
  if (text.includes('踏脚板') || text.includes('原文依据')) {
    failures.push('人物卡档案页不该展示逐字引文或条数：' + text.slice(0, 200));
  }
  DETAIL.saved_dimensions = previous;
}

if (failures.length) {
  console.error('前端冒烟测试失败：');
  for (const f of failures) console.error('  - ' + f);
  process.exit(1);
}
console.log('前端冒烟测试通过：' + calls.length + ' 次后端调用，' +
  Object.keys(ctx).filter((k) => typeof ctx[k] === 'function').length + ' 个函数可用');
