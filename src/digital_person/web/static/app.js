/* 数字人物 · Web 客户端
   零依赖、零构建：原生 ES6 + SSE。

   同一份前端有三种宿主：
     1. 浏览器（python -m digital_person.cli ui）—— 用户手填 API Key
     2. Electron 桌面客户端 —— 主进程通过 preload 注入 baseUrl 与 apiKey
     3. 未来其他宿主 —— 同 2 的注入协议
   注入协议见 electron/preload.js。*/

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

/** Electron preload 注入的配置（浏览器下为空对象）。 */
const HOST_CONFIG = window.__DP__ || {};

const state = {
  characters: [],
  selected: null,      // 当前对话人物
  storyChars: [],      // 故事出场人物
  storyId: null,
  scenarios: [],       // 故事背景列表
  scenario: null,      // 当前选中的故事背景
  chapters: [],        // 章节清单
  panels: [],          // 人物方法论对照
  step: 1,             // 引导流程当前步骤
  events: null,        // EventSource（全局事件流）
  storyStream: null,   // EventSource（当前故事的实时事件流）
  lastBeat: null,      // 台词流里上一个章节坐标，用于插入章节分隔
  liveSpeechKeys: null,// 本轮已实时渲染过的发言（避免与接口结果重复）
  library: [],         // 人物库列表（名称/角色/国家/来自作品）
  materials: [],       // 资料库列表（书籍/文章/剧本）
  materialDetail: null,// 当前资料详情页的数据
  libraryDetail: null, // 当前人物档案页的数据
  profileId: null,     // 当前查看档案的人物
  profileNation: '',   // 当前人物的国家 / 地域（决定剪影风格）
  profileRole: '',     // 当前人物的角色（辅助判断文化风格）
  profileText: '',     // 人物总纲（辅助判断性别）
  addCharacterId: null,// 「添加人物」页正在编辑的人物
  libExtractCharacterId: null, // 「从资料库提取」当前针对的人物
  libExtractName: '',  // 同上，名字（面板标题用）
  libExtractDraft: {}, // 抽取结果草稿（可编辑，未保存）
  scanStream: null,   // EventSource（深度扫描进度）
  scanPoll: null,     // SSE 断线时的状态轮询兜底
  scanDigestTimer: null, // 逐章刷新章级档案的防抖计时器
  scanJobId: null,    // 当前扫描任务 id
  scanChapterTotal: 0,// 本次扫描总章数
  scanChapterDone: 0, // 已完成章数（成功 / 命中缓存 / 失败）
  scanStatus: '',     // 扫描状态提示（重渲染后要恢复，不然会被清空）
  reviewQueue: [],    // 审核台待审队列
  reviewId: null,     // 当前查看的待审实例
  // 人物关系图谱：当前书 / 时间轴位置 / 只看建立 / 最近一次数据。
  rel: {
    materialId: '',
    atChapter: 0,
    formedOnly: false,
    data: null,
    timer: null,
    // 关系图的视图状态：缩放 / 平移 / 节点位置 / 选中边。
    view: { scale: 1, tx: 0, ty: 0, positions: {}, signature: '', selected: null, showLabels: true },
  },
  // 合并预览里「修改后的关系图谱」：整本书图谱 + 当前书/标签开关。
  mergeRel: {
    materialId: '',
    preview: null,
    showLabels: true,
  },
  // 后端下发的可选项（类别 / 标签 / 模板）。
  // 前端**不写死**这些——后端加一项，这里自动多一项。
  options: {
    fact_categories: [],
    library_categories: [],
    library_person_categories: [],
    material_categories: [],
    evidence_policies: [],
    beat_templates: [],
  },
};

/** 读后端下发的选项；没拿到时返回空列表（不填默认值）。 */
function optionsOf(name) {
  return (state.options && state.options[name]) || [];
}

/** 按 key 找显示名；找不到就退回 key 本身。 */
function optionLabel(listName, key) {
  const found = optionsOf(listName).find((o) => o.key === key);
  return found ? found.label : key;
}

/**
 * 用后端下发的选项填一个 select。
 *
 * 前端不写死 option——后端加一项，这个下拉框就多一项。
 */
function fillSelect(sel, listName, { keep = true } = {}) {
  if (!sel) return;
  const previous = keep ? sel.value : '';
  sel.innerHTML = '';
  for (const opt of optionsOf(listName)) {
    const o = el('option', '', opt.label);
    o.value = opt.key;
    sel.appendChild(o);
  }
  if (previous && optionsOf(listName).some((o) => o.key === previous)) {
    sel.value = previous;
  }
}

/** 把后端下发的选项铺到各个下拉框与选择器上。 */
function renderOptions() {
  fillSelect($('#storyTemplate'), 'beat_templates');
  fillSelect($('#storyPolicy'), 'evidence_policies');
  fillSelect($('#mCategory'), 'material_categories');
  renderCatPicker();
  renderLibCatPicker();
}

// ── 工具 ────────────────────────────────────────────
function apiKey() {
  // Electron 下由主进程注入，优先于界面输入
  if (HOST_CONFIG.apiKey) return HOST_CONFIG.apiKey;
  return $('#apiKey').value.trim() || 'dev-key';
}

/** 请求基址：Electron 下指向 backend 端口，浏览器下同源。 */
function baseUrl() {
  return HOST_CONFIG.baseUrl || '';
}

async function api(path, options = {}) {
  const opts = { ...options, headers: { 'X-API-Key': apiKey(), ...(options.headers || {}) } };
  if (opts.body && typeof opts.body !== 'string') {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(opts.body);
  }
  const res = await fetch(baseUrl() + path, opts);
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

function el(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined) n.textContent = text;
  return n;
}

/** 发言去重键：同一角色同一章节的同一句话只渲染一次。 */
function speechKey(ev) {
  const pl = ev.payload || {};
  return `${ev.actor}|${pl.beat_index}|${pl.dialogue || ''}`;
}

function time() {
  const d = new Date();
  return d.toTimeString().slice(0, 8);
}

// ── 标签页 ──────────────────────────────────────────
$$('#profileTabs .ptab').forEach((btn) => {
  btn.addEventListener('click', () => switchProfileTab(btn.dataset.ptab));
});
const PROFILE_TAB_BY_STEP = {
  1: 'profile',
  2: 'current-relations',
  3: 'extract',
  4: 'relations',
  5: 'merge',
};
$$('#extractFlow .flow-step').forEach((step) => {
  step.addEventListener('click', () => {
    switchProfileTab(PROFILE_TAB_BY_STEP[Number(step.dataset.step)] || 'profile');
  });
});
$('#btnToCurrentRelations').addEventListener('click', () =>
  switchProfileTab('current-relations'));
$('#btnCurrentToGraph').addEventListener('click', () => switchProfileTab('relations'));
$('#btnToExtract').addEventListener('click', () => switchProfileTab('extract'));
$('#btnToGraph').addEventListener('click', () => switchProfileTab('relations'));
$('#btnToMerge').addEventListener('click', () => switchProfileTab('merge'));
$('#btnBackToProfile').addEventListener('click', () => switchProfileTab('profile'));
$('#btnRelBack').addEventListener('click', () => switchProfileTab('profile'));
$('#btnRelRebuild').addEventListener('click', runRelationRebuild);
$('#relZoomIn').addEventListener('click', () => zoomRelGraph(1.2));
$('#relZoomOut').addEventListener('click', () => zoomRelGraph(1 / 1.2));
$('#relZoomReset').addEventListener('click', () => {
  if (!state.rel.view) return;
  state.rel.view.signature = '';
  if (state.rel.data) renderRelations(state.rel.data);
});
$('#relGraph').addEventListener(
  'wheel',
  (ev) => {
    const box = $('#relGraph');
    if (!box || !state.rel.data || !box.querySelector('svg')) return;
    ev.preventDefault();
    const rect = box.getBoundingClientRect();
    const x = ((ev.clientX - rect.left) / (rect.width || 1)) * REL_VIEW.width;
    const y = ((ev.clientY - rect.top) / (rect.height || 1)) * REL_VIEW.height;
    zoomRelGraph(ev.deltaY < 0 ? 1.1 : 0.9, { x, y });
  },
  { passive: false },
);
$('#relWork').addEventListener('change', () => {
  state.rel.materialId = $('#relWork').value;
  state.rel.atChapter = 0;
  loadRelations();
});
$('#relChapter').addEventListener('input', () => {
  state.rel.atChapter = Number($('#relChapter').value) || 0;
  renderRelationChapterLabel(state.rel.data);
  if (state.rel.timer) clearTimeout(state.rel.timer);
  state.rel.timer = setTimeout(() => loadRelations(), 250);
});
$('#relFormedOnly').addEventListener('change', () => {
  state.rel.formedOnly = !!$('#relFormedOnly').checked;
  if (state.rel.data) renderRelations(state.rel.data);
});
$('#relShowLabels').addEventListener('change', () => {
  if (!state.rel.view) return;
  state.rel.view.showLabels = !!$('#relShowLabels').checked;
  if (state.rel.data) renderRelations(state.rel.data);
});
const mergeRelWork = $('#mergeRelWork');
if (mergeRelWork) {
  mergeRelWork.addEventListener('change', () => {
    state.mergeRel.materialId = mergeRelWork.value;
    loadMergeRelationGraph();
  });
}
const mergeRelShowLabels = $('#mergeRelShowLabels');
if (mergeRelShowLabels) {
  mergeRelShowLabels.addEventListener('change', () => {
    state.mergeRel.showLabels = !!mergeRelShowLabels.checked;
    if (state.mergeRel.preview) renderMergedRelationGraph(state.mergeRel.preview);
  });
}

$$('.tab').forEach((tab) => {
  tab.addEventListener('click', () => {
    $$('.tab').forEach((t) => t.classList.remove('active'));
    $$('.panel').forEach((p) => p.classList.remove('active'));
    tab.classList.add('active');
    $('#tab-' + tab.dataset.tab).classList.add('active');
    if (tab.dataset.tab === 'review') loadReviewQueue();
  });
});

// ── 人物列表 ────────────────────────────────────────
function renderCharLists() {
  const list = $('#charList');
  const storyList = $('#storyChars');
  list.innerHTML = ''; storyList.innerHTML = '';

  for (const c of state.characters) {
    // 对话侧栏
    const item = el('div', 'char-item');
    item.appendChild(el('div', 'name', c.name));
    item.appendChild(el('div', 'meta', `${c.character_id} · ${c.source_works.join('、') || '—'}`));
    item.addEventListener('click', () => {
      state.selected = c.character_id;
      $$('#charList .char-item').forEach((x) => x.classList.remove('selected'));
      item.classList.add('selected');
      $('#chatInput').placeholder = `对${c.name}说点什么…（Enter 发送，Shift+Enter 换行）`;
    });
    list.appendChild(item);

    // 故事侧栏（可多选）—— 引导流程第 1 步
    const sItem = el('label', 'char-item pick');
    const cb = el('input');
    cb.type = 'checkbox';
    cb.value = c.character_id;
    cb.addEventListener('change', () => {
      state.storyChars = cb.checked
        ? [...new Set([...state.storyChars, c.character_id])]
        : state.storyChars.filter((x) => x !== c.character_id);
      syncStep1();
    });
    sItem.appendChild(cb);
    const text = el('div', 'pick-text');
    text.appendChild(el('div', 'name', c.name));
    text.appendChild(el('div', 'meta', c.summary?.slice(0, 60) || ''));
    sItem.appendChild(text);
    storyList.appendChild(sItem);

  }

  if (state.characters.length) {
    state.selected = state.characters[0].character_id;
    list.firstChild.classList.add('selected');
    $('#chatInput').placeholder = `对${state.characters[0].name}说点什么…（Enter 发送，Shift+Enter 换行）`;
  }
}

// ── 对话 ────────────────────────────────────────────
$('#chatForm').addEventListener('submit', (e) => {
  e.preventDefault();
  sendChat();
});

$('#chatInput').addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault();
    sendChat();
  }
});

function addUserMsg(text) {
  const m = el('div', 'msg user');
  m.appendChild(el('div', 'line', text));
  $('#chatLog').appendChild(m);
  $('#chatLog').scrollTop = $('#chatLog').scrollHeight;
}

function addCharMsg(name) {
  const m = el('div', 'msg char');
  m.appendChild(el('div', 'who', name));
  const thought = el('div', 'thought hidden');
  const line = el('div', 'line');
  const meta = el('div', 'meta-row');
  m.append(thought, line, meta);
  $('#chatLog').appendChild(m);
  $('#chatLog').scrollTop = $('#chatLog').scrollHeight;
  return { root: m, thought, line, meta };
}

async function sendChat() {
  const input = $('#chatInput');
  const text = input.value.trim();
  if (!text || !state.selected) return;

  input.value = '';
  $('#chatSend').disabled = true;
  addUserMsg(text);

  const name = state.characters.find((c) => c.character_id === state.selected)?.name || state.selected;
  const msg = addCharMsg(name);

  try {
    // 分阶段流式
    const res = await fetch(baseUrl() + '/api/chat/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-API-Key': apiKey() },
      body: JSON.stringify({ character_id: state.selected, message: text }),
    });
    if (!res.ok) throw new Error(await res.text());

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buf = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += decoder.decode(value, { stream: true });
      const chunks = buf.split('\n\n');
      buf = chunks.pop();

      for (const chunk of chunks) {
        const evName = (chunk.match(/^event: (.+)$/m) || [])[1];
        const dataLine = (chunk.match(/^data: (.+)$/m) || [])[1];
        if (!evName || !dataLine) continue;
        const data = JSON.parse(dataLine);

        if (evName === 'status') {
          msg.line.textContent = '（思考中…）';
        } else if (evName === 'thought' && data) {
          msg.thought.textContent = data;
          msg.thought.classList.remove('hidden');
        } else if (evName === 'dialogue' && data) {
          msg.line.textContent = data;
        } else if (evName === 'action' && data) {
          const label = data.type ? `${data.type}${data.target ? ' → ' + data.target : ''}` : '行动';
          msg.meta.appendChild(el('span', '', label));
        } else if (evName === 'emotion' && data) {
          msg.meta.appendChild(el('span', '', `情绪：${data}`));
        } else if (evName === 'done') {
          if (data.memory_updates?.length) {
            msg.meta.appendChild(el('span', '', `记忆 +${data.memory_updates.length}`));
          }
          if (data.knowledge_needed?.length) {
            msg.meta.appendChild(el('span', '', `检索 ${data.knowledge_needed.length}`));
          }
        } else if (evName === 'error') {
          msg.line.textContent = '（出错：' + (data.message || '未知错误') + '）';
          msg.line.style.color = 'var(--err)';
        }
      }
    }
  } catch (err) {
    msg.line.textContent = '（请求失败：' + err.message + '）';
    msg.line.style.color = 'var(--err)';
  } finally {
    $('#chatSend').disabled = false;
    input.focus();
  }
}

// ── 人物卡 Tab ──────────────────────────────────────
// 四个视图：列表（精简）/ 人物档案 / 添加人物（detail）/ 删除人物
// 列表只显示：人物名称、角色、国家、来自作品。
// 添加与删除在**另外的页面**完成。

const CARD_VIEWS = ['cardsListView', 'profileStep', 'cardsAddView', 'cardsDeleteView'];

/** 切换人物卡 Tab 的视图。 */
function showCardsView(view) {
  for (const id of CARD_VIEWS) {
    $('#' + id).classList.toggle('hidden', id !== view);
  }
}

/** 视图 1：人物列表（精简）。 */
function renderExtractList() {
  const box = $('#extractList');
  const q = ($('#extractSearch')?.value || '').trim().toLowerCase();
  const items = state.library.filter((c) => {
    if (!q) return true;
    return [c.name, c.role, c.nation, c.author, ...(c.source_works || [])]
      .filter(Boolean).join(' ').toLowerCase().includes(q);
  });

  box.innerHTML = '';
  if (!items.length) {
    box.appendChild(el('p', 'placeholder', q ? '没有匹配的人物。' : '还没有人物，点「+ 添加人物」开始。'));
    return;
  }

  const head = el('div', 'lib-row lib-head');
  for (const t of ['人物名称', '角色', '国家', '来自作品', '状态', '']) {
    head.appendChild(el('div', 'lib-cell', t));
  }
  box.appendChild(head);

  for (const c of items) {
    const row = el('div', 'lib-row');
    row.appendChild(el('div', 'lib-cell lib-name', c.name));
    row.appendChild(el('div', 'lib-cell', c.role || '—'));
    row.appendChild(el('div', 'lib-cell', c.nation || '—'));
    const works = el('div', 'lib-cell lib-works');
    for (const w of (c.source_works || [])) works.appendChild(el('span', 'tag', w));
    if (!(c.source_works || []).length) works.appendChild(el('span', 'x-muted', '—'));
    row.appendChild(works);
    row.appendChild(el('div', 'lib-cell', statusLabel(c.status)));

    const ops = el('div', 'lib-cell lib-ops');
    const detail = el('button', 'link', '详情');
    detail.addEventListener('click', () => openProfile(c.character_id));
    ops.appendChild(detail);
    row.appendChild(ops);

    row.addEventListener('click', (e) => {
      if (e.target.closest('button')) return;
      openProfile(c.character_id);
    });
    box.appendChild(row);
  }
}

function statusLabel(status) {
  return { draft: '草稿', extracted: '已抽取', published: '已发布' }[status] || status || '—';
}

/** 带标签的一段文字。 */
function field(label, text) {
  const box = el('div', 'x-field');
  box.appendChild(el('div', 'x-label', label));
  box.appendChild(el('div', 'x-text', text || '（未记录）'));
  return box;
}

/** 视图 2：人物档案。 */
async function openProfile(characterId) {
  state.profileId = characterId;
  $('#worksDetail').classList.add('hidden');
  $('#worksDetail').innerHTML = '';
  // 合并区块：先收起来，点了「预览合并结果」再展开
  resetMergeView();
  // 关系图谱：换人物要清掉上一本的书 / 时间轴，避免串台
  state.rel = {
    materialId: '',
    atChapter: 0,
    formedOnly: false,
    data: null,
    timer: null,
    view: { scale: 1, tx: 0, ty: 0, positions: {}, signature: '', selected: null, showLabels: true },
  };
  state.mergeRel = { materialId: '', preview: null, showLabels: true };
  showCardsView('profileStep');
  switchProfileTab('profile');
  const box = $('#profileBody');
  box.innerHTML = '<p class="placeholder">加载中…</p>';
  // 没有在跑的任务时，按钮必须可点——重渲染不该把它留在「扫描中」
  if (!state.scanJobId) {
    const startBtn = $('#btnStartScan');
    if (startBtn && startBtn.disabled) {
      startBtn.disabled = false;
      startBtn.textContent = '开始深度扫描';
    }
  }

  let detail;
  try {
    detail = await api(`/api/library/characters/${characterId}`);
  } catch (err) {
    box.innerHTML = '';
    box.appendChild(el('p', 'placeholder', '加载失败：' + err.message));
    return;
  }
  state.libraryDetail = detail;
  // 「当前人物关系」与「当前人物特性」并列：只展示已写进人物卡的内容。
  renderCurrentRelations(detail);

  const entry = detail.entry || {};
  state.profileNation = entry.nation || '';
  state.profileRole = entry.role || '';
  state.profileText = (detail.card && detail.card.profile && detail.card.profile.overview) || '';
  const card = detail.card;
  box.innerHTML = '';
  box.appendChild(el('h2', 'p-title', entry.name || characterId));

  const subBits = [entry.role, entry.nation, entry.author].filter(Boolean);
  if ((entry.aliases || []).length) subBits.push('别名：' + entry.aliases.join('、'));
  box.appendChild(el('div', 'p-sub', subBits.join(' · ') || '—'));

  const statusBox = el('div', 'p-era');
  statusBox.appendChild(el('span', 'p-era-label', '状态'));
  statusBox.appendChild(el('span', 'p-era-value', statusLabel(entry.status)));
  if ((entry.source_works || []).length) {
    statusBox.appendChild(el('span', 'p-era-stages', '来自：' + entry.source_works.join('、')));
  }
  box.appendChild(statusBox);

  const section = (title, render) => {
    const s = el('div', 'p-section');
    s.appendChild(el('h4', '', title));
    render(s);
    box.appendChild(s);
  };
  const ul = (s, items) => {
    if (!items?.length) return;
    const list = el('ul', 'p-list');
    for (const i of items) list.appendChild(el('li', '', i));
    s.appendChild(list);
  };
  const tags = (s, items, cls) => {
    for (const i of items || []) s.appendChild(el('span', 'tag ' + (cls || ''), i));
  };

  if (card) {
    // 已发布：人物要素分组展示（性格 / 三观 / 思考习惯 / 表达习惯 / 经验 / 经历）
    const meta = card.meta || {};
    const intel = card.intellect || {};
    const exp = card.experience || {};

    // ★ 总体画像 —— 横跨所有维度的**整体判断**。
    //
    // 它不是第七个维度大类，必须和下面的并列维度**分开**：
    // 下面回答「他有哪些属性」，这里回答「这个人整体是什么样的人」。
    const prof = card.profile || {};
    const profLines = prof.throughlines || [];
    if (prof.overview || profLines.length) {
      const s = el('div', 'p-section saved-section profile-section');
      const head = el('h4', '', '总体画像');
      head.appendChild(el('span', 'fact-badge saved', '已保存'));
      s.appendChild(head);
      s.appendChild(el('p', 'side-note',
        '这是把各个维度合起来对「这个人整体是什么样的人」的判断，'
        + '不是某一维度的摘要。演绎时会放在提示词最前面，作为角色定位。'));
      if (prof.overview) {
        s.appendChild(el('p', 'profile-overview', prof.overview));
      }
      if (profLines.length) {
        s.appendChild(el('div', 'profile-tl-heading', '行事主线'));
        for (const line of profLines) {
          const row = el('div', 'profile-tl');
          row.appendChild(el('div', 'profile-tl-name', line.title || ''));
          row.appendChild(el('div', 'profile-tl-chain', line.chain || ''));
          if ((line.chapters || []).length) {
            row.appendChild(el('div', 'profile-tl-chapters',
              '章节：' + line.chapters.join(' → ')));
          }
          if ((line.dimensions || []).length) {
            row.appendChild(el('div', 'profile-tl-dims',
              '来自：' + line.dimensions.join('、')));
          }
          for (const e of line.evidence || []) {
            const q = el('div', 'fact-evidence');
            q.appendChild(el('span', 'w-q-text', `「${e.quote}」`));
            if (e.source) q.appendChild(el('span', 'w-q-src', e.source));
            row.appendChild(q);
          }
          s.appendChild(row);
        }
      }
      box.appendChild(s);
    }

    // ★ 已保存的人物要素 —— 与下面的「抽取结果（草稿）」严格区分：
    //   这里只显示**已经写进人物卡**的内容（来自 detail.saved_dimensions）。
    const dims = detail.saved_dimensions || [];
    if (dims.length) {
      const s = el('div', 'p-section saved-section');
      const head = el('h4', '', '已保存的人物要素');
      head.appendChild(el('span', 'fact-badge saved', '已保存'));
      s.appendChild(head);
      s.appendChild(el('p', 'side-note',
        '这些内容已经写进人物卡（已落库），是运行时的事实来源。'
        + '下面的「抽取结果」是草稿，确认保存后才会出现在这里。'));
      const grid = el('div', 'saved-groups');
      for (const g of dims) {
        const gi = el('div', 'saved-group');
        const gt = el('div', 'saved-group-title', g.label);
        gi.appendChild(gt);
        const items = g.items || [];
        if (!items.length) {
          gi.appendChild(el('div', 'x-muted', '（未记录）'));
        }
        for (const it of items) {
          const row = el('div', 'saved-item');
          row.appendChild(el('div', 'saved-item-name', it.name || ''));
          if (it.detail) row.appendChild(el('div', 'saved-item-detail', it.detail));
          if (typeof it.intensity === 'number') {
            const bar = el('span', 'p-bar');
            const fill = el('span', 'p-bar-fill');
            fill.style.width = Math.round(it.intensity * 100) + '%';
            bar.appendChild(fill);
            row.appendChild(bar);
            row.appendChild(el('span', 'p-trait-val', Math.round(it.intensity * 100) + '%'));
          }
          // 已保存的人物卡只显示结论本身（标题 + 说明）。
          // 逐字引文留在数据里供演绎使用，不在档案页铺开。
          gi.appendChild(row);
        }
        grid.appendChild(gi);
      }
      s.appendChild(grid);
      box.appendChild(s);
    }

    section('生活年代', (s) => {
      s.appendChild(el('p', 'p-text', eraText(meta, exp)));
    });
  } else {
    section('尚未发布', (s) => {
      s.appendChild(el('p', 'p-text', '这位人物还没有发布为人物卡。先在「添加人物」页录入作品并抽取，再发布。'));
      const btn = el('button', 'secondary small', '前往添加人物页');
      btn.addEventListener('click', () => openAddView(characterId));
      s.appendChild(btn);
    });
  }

  // 「合并到人物卡」要有卡才能合——没发布的人物卡先收起来，
  // 免得点了才报错。
  const mergeBlock = $('#mergeBlock');
  if (mergeBlock) mergeBlock.classList.toggle('hidden', !detail.card);

  // 深度扫描：需要至少一份关联资料才能扫
  const scanBlock = $('#scanBlock');
  if (scanBlock) {
    const hasMaterial = (detail.material_ids || []).length > 0;
    scanBlock.classList.toggle('hidden', !hasMaterial);
    $('#scanHint').textContent = hasMaterial
      ? (state.scanStatus || '')
      : '这个人物还没有关联资料——先去资料库上传并关联。';
    // 扫描结果只做展示——写入人物卡统一走「合并到人物卡」，
    // 那条路径会先把新旧内容合并、再重新归纳一遍。
    const scanGroups = detail.facts_by_scan_category || {};
    const scanBox = $('#scanFacts');
    scanBox.innerHTML = '';
    const scanKeys = Object.keys(scanGroups);
    if (scanKeys.length) {
      scanBox.classList.remove('hidden');
      const labels = {};
      for (const d of (state.options.scan_dimensions || [])) labels[d.key] = d.label;
      // 总纲的两个类别不是维度，但也在扫描结果区——标签从后端取。
      for (const c of (state.options.profile_fact_categories || [])) {
        labels[c.key] = c.label;
      }
      for (const [cat, rows] of Object.entries(scanGroups)) {
        scanBox.appendChild(el('div', 'scan-dim-title', labels[cat] || cat));
        for (const r of rows) {
          const item = el('div', 'fact-item scan-fact');
          item.appendChild(el('div', 'fact-title', r.title || ''));
          if (r.detail) item.appendChild(el('div', 'fact-detail', r.detail));
          for (const e of r.evidence || []) {
            const q = el('div', 'fact-evidence');
            q.appendChild(el('span', 'w-q-text', `「${e.quote}」`));
            if (e.source) q.appendChild(el('span', 'w-q-src', e.source));
            item.appendChild(q);
          }
          scanBox.appendChild(item);
        }
      }
    } else {
      scanBox.classList.add('hidden');
    }
    // 关系与特性走同一条流程：这里先展示「解析出来的关系」，
    // 合并到人物卡后才变成「当前关系」。
    renderScanRelations(detail.relation_items || []);
  }
  loadScanCoverage(characterId);

  // 故事梗概：这个人出现在一个什么样的故事里
  const synopses = detail.story_synopses || [];
  if (synopses.length) {
    section('故事梗概', (s) => {
      for (const syn of synopses) {
        const item = el('div', 'p-synopsis');
        item.appendChild(el('div', 'p-synopsis-title', '《' + syn.title + '》'));
        item.appendChild(el('p', 'p-text', syn.detail || ''));
        for (const e of syn.evidence || []) {
          const q = el('div', 'fact-evidence');
          q.appendChild(el('span', 'w-q-text', `「${e.quote}」`));
          if (e.source) q.appendChild(el('span', 'w-q-src', e.source));
          item.appendChild(q);
        }
        s.appendChild(item);
      }
    });
  }

  // 抽取结果：作品通道 + 资料库通道（八维度）
  const facts = detail.facts || [];
  const libGroups = detail.facts_by_library_category || {};
  if (facts.length) {
    section('作品通道抽取结果', (s) => {
      const groups = el('div', 'fact-groups');
      renderFactGroups(groups, detail.facts_by_category || {}, detail.category_labels || {});
      s.appendChild(groups);
    });
  }

  // 资料库通道的草稿 → 渲染进共享面板的「提取结果」区（可编辑）
  // 这样「已保存」与「未保存的草稿」在页面上是两个独立区块，不会混。
  const libFacts = Object.values(libGroups || {}).flat();
  if (libFacts.length) {
    renderLibExtractResult(libFacts);
  }
}

/** 收起合并预览，回到「未预览」状态。 */
function resetMergeView() {
  const block = $('#mergeBlock');
  const preview = $('#mergePreview');
  const actions = $('#mergeActions');
  const hint = $('#mergeHint');
  const graph = $('#mergeRelationGraph');
  if (preview) {
    preview.innerHTML = '';
    preview.classList.add('hidden');
  }
  if (graph) {
    graph.innerHTML = '';
    graph.classList.add('hidden');
  }
  const workSel = $('#mergeRelWork');
  if (workSel) workSel.innerHTML = '';
  const relHint = $('#mergeRelHint');
  if (relHint) relHint.textContent = '';
  const showLabels = $('#mergeRelShowLabels');
  if (showLabels) showLabels.checked = true;
  state.mergeRel = { materialId: '', preview: null, showLabels: true };
  if (actions) actions.classList.add('hidden');
  if (hint) hint.textContent = '';
  if (block) block.classList.remove('hidden');
}

/** 预览合并结果（不写入）。 */
async function runMergePreview() {
  const cid = state.profileId;
  if (!cid) return;
  const btn = $('#btnMergePreview');
  const hint = $('#mergeHint');
  btn.disabled = true;
  hint.textContent = '正在合并并重新归纳…（两次模型调用，约需一分钟）';
  renderMergeSteps(null);
  try {
    const q = state.rel.materialId
      ? `?material_id=${encodeURIComponent(state.rel.materialId)}`
      : '';
    const res = await api(`/api/library/characters/${cid}/merge-preview${q}`, {
      method: 'POST',
      body: {},
    });
    renderMergeSteps(res);
    renderMergePreview(res);
    hint.textContent = res.pending_facts
      ? `合并预览：${res.pending_facts} 条抽取事实参与，${res.dimensions.length} 个维度有改动`
      : '还没有抽取结果，无可合并';
    if (!res.dimensions.length) {
      hint.textContent += '（内容没有变化）';
    }
    $('#mergeActions').classList.toggle('hidden', !res.dimensions.length);
  } catch (err) {
    hint.textContent = '预览失败：' + err.message;
  } finally {
    btn.disabled = false;
  }
}

/** 按特性分步展示合并进度：有改动的标出新增/改写/去掉数量。 */
function renderMergeSteps(res) {
  const box = $('#mergeSteps');
  if (!box) return;
  box.classList.remove('hidden');
  box.innerHTML = '';
  const groups = [
    '性格', '行为习惯', '思考习惯', '表达习惯', '经历', '经验',
    '长处', '短处', '关系', '三观', '总纲',
  ];
  const byGroup = {};
  if (res) for (const d of res.dimensions || []) byGroup[d.group] = d;
  box.appendChild(el('div', 'merge-steps-title',
    res ? '按特性核对合并结果' : '正在按特性合并并重新归纳…'));
  for (const g of groups) {
    const d = byGroup[g];
    const row = el('div', 'merge-step');
    let status = '等待中';
    if (res) {
      status = d
        ? `有改动（新增 ${(d.added || []).length} · 改写 ${(d.modified || []).length} · 去掉 ${(d.removed || []).length}）`
        : '无改动';
      row.classList.add(d ? 'changed' : 'unchanged');
    } else {
      row.classList.add('pending');
    }
    row.appendChild(el('span', 'merge-step-name', g));
    row.appendChild(el('span', 'merge-step-status', status));
    box.appendChild(row);
  }
  box.appendChild(el('div', 'merge-steps-phase',
    res ? '① 合并条目 ✓　② 重新归纳 ✓' : '① 合并条目 …　② 重新归纳 …'));
}

/** 合并预览里的「修改后的关系图谱」。
 *
 * 画的是**所选书的整本书关系图谱**（已持久化在 book_relations）：
 * 书里所有有情节作用的人物都会出现，高亮的是确认写入后人物卡上会有的关系。
 * 旧数据没有 relation_graph 时退回到按 card.relationships 画星形图。
 */
function renderMergedRelationGraph(res) {
  const box = $('#mergeRelationGraph');
  if (!box) return;
  box.innerHTML = '';
  const card = (res && res.card) || {};
  const rels = card.relationships || [];
  const graph = res && res.relation_graph;
  state.mergeRel.preview = res || null;

  const workSel = $('#mergeRelWork');
  const works = (res && res.relation_works) || [];
  if (workSel) {
    workSel.innerHTML = '';
    for (const w of works) {
      const opt = document.createElement('option');
      opt.value = w.material_id;
      opt.textContent = `${w.title}（${w.edges || 0} 条）`;
      workSel.appendChild(opt);
    }
    if (graph && graph.material_id) {
      workSel.value = graph.material_id;
      state.mergeRel.materialId = graph.material_id;
    } else if (works.length) {
      workSel.value = works[0].material_id;
      state.mergeRel.materialId = works[0].material_id;
    }
  }

  if (graph) {
    const edges = graph.edges || [];
    const { nodes, links } = relGraphModel(graph, edges);
    const selfIds = new Set(
      (graph.nodes || []).filter((n) => n.kind === 'self').map((n) => n.id),
    );
    const mid = graph.material_id || '';
    for (const link of links) {
      const edge = link.edge || {};
      link.card =
        selfIds.has(link.source)
        && rels.some(
          (rel) =>
            rel.target === edge.target_name
            && (!rel.material_id || !mid || rel.material_id === mid),
        );
    }
    const positions = relLayout(nodes, links, REL_VIEW.width, REL_VIEW.height);
    const communities = relCommunities(nodes, links);
    box.innerHTML = relSvg(nodes, links, positions, {
      title: '修改后的关系图谱',
      arrowPrefix: 'mergeRelArrow',
      silPrefix: 'merge-',
      culture: cultureOf(
        card.meta && card.meta.nation,
        card.meta && card.meta.role,
      ),
      communities,
      hasCard: links.some((l) => l.card),
      showLabels: state.mergeRel.showLabels !== false,
    });
    box.classList.remove('hidden');
    const hint = $('#mergeRelHint');
    if (hint) {
      const marked = links.filter((l) => l.card).length;
      hint.textContent = `${nodes.length} 人 · ${links.length} 条关系 · 高亮 ${marked} 条人物卡关系`;
    }
    return;
  }

  // 兼容旧数据（或没有整书图谱时）：按人物卡关系画星形图。
  box.classList.toggle('hidden', !rels.length);
  if (!rels.length) {
    box.classList.remove('hidden');
    box.appendChild(el('p', 'x-muted', '合并后人物卡上还没有关系。'));
    return;
  }

  const selfName = (card.meta && card.meta.name) || '本人';
  const selfGender = guessGender(
    selfName,
    card.meta && card.meta.role,
    card.profile && card.profile.overview,
  );
  const nodes = [
    { id: '__self__', name: selfName, kind: 'self', gender: selfGender },
  ];
  const links = rels.map((rel, i) => {
    const id = `rel_${i}`;
    nodes.push({
      id,
      name: rel.target || '',
      kind: 'character',
      gender: guessGender(
        rel.target,
        rel.relation,
        rel.attitude,
        ...((rel.evidence || []).map((e) => e.quote)),
      ),
    });
    return {
      source: '__self__',
      target: id,
      label: rel.relation || '',
      polarity: rel.polarity || 'neutral',
      ended: rel.status === 'ended',
      card: true,
      edge: { source_name: selfName, target_name: rel.target || '', state: rel },
    };
  });
  const positions = relLayout(nodes, links, REL_VIEW.width, REL_VIEW.height);
  box.innerHTML = relSvg(nodes, links, positions, {
    title: '合并后的关系图',
    arrowPrefix: 'mergeRelArrow',
    silPrefix: 'merge-',
    culture: cultureOf(
      card.meta && card.meta.nation,
      card.meta && card.meta.role,
    ),
    showLabels: state.mergeRel.showLabels !== false,
  });
}

/** 合并预览里切换书时，按所选书取整本书关系图谱。 */
async function loadMergeRelationGraph() {
  const cid = state.profileId;
  const sel = $('#mergeRelWork');
  const mid = (sel && sel.value) || state.mergeRel.materialId || '';
  if (!cid || !mid) return;
  const hint = $('#mergeRelHint');
  if (hint) hint.textContent = '加载中…';
  try {
    const graph = await api(
      `/api/library/characters/${cid}/relations?material_id=${encodeURIComponent(mid)}`,
    );
    const prev = state.mergeRel.preview || {};
    renderMergedRelationGraph({
      ...prev,
      relation_graph: graph,
      relation_works: graph.works || prev.relation_works || [],
    });
  } catch (err) {
    if (hint) hint.textContent = '加载失败：' + err.message;
  }
}

/** 渲染「修改前 / 修改后」对比。 */
function renderMergePreview(res) {
  // 先画「修改后的关系图谱」——它和下面的文字对比是同一份预览结果。
  renderMergedRelationGraph(res);
  const box = $('#mergePreview');
  box.innerHTML = '';
  box.classList.remove('hidden');
  if (!res.dimensions.length) {
    box.appendChild(el('p', 'placeholder', '合并后内容没有变化。'));
    return;
  }
  // 按大类分组展示
  const groups = {};
  for (const d of res.dimensions) {
    (groups[d.group] = groups[d.group] || []).push(d);
  }
  for (const [group, dims] of Object.entries(groups)) {
    const g = el('div', 'merge-group');
    g.appendChild(el('div', 'merge-group-title', group));
    for (const d of dims) {
      const item = el('div', 'merge-dim');
      const head = el('div', 'merge-dim-head');
      // 大类和维度同名时（比如大类「思考习惯」），不重复写标题
      if (d.label && d.label !== group) {
        head.appendChild(el('span', 'merge-dim-label', d.label));
      }
      const tags = [];
      if ((d.added || []).length) tags.push(`新增 ${d.added.length}`);
      if ((d.modified || []).length) tags.push(`改写 ${d.modified.length}`);
      if ((d.removed || []).length) tags.push(`去掉 ${d.removed.length}`);
      if (tags.length) head.appendChild(el('span', 'merge-dim-tags', tags.join(' · ')));
      item.appendChild(head);

      const cols = el('div', 'merge-cols');
      const before = el('div', 'merge-col before');
      before.appendChild(el('div', 'merge-col-title', '修改前'));
      for (const t of d.before || []) {
        const line = el('div', 'merge-line');
        const key = t.includes('：') ? t.split('：', 1)[0].trim() : t;
        if ((d.removed || []).includes(key)) line.classList.add('is-removed');
        line.textContent = t;
        before.appendChild(line);
      }
      if (!(d.before || []).length) before.appendChild(el('div', 'x-muted', '（无）'));
      const after = el('div', 'merge-col after');
      after.appendChild(el('div', 'merge-col-title', '修改后'));
      for (const t of d.after || []) {
        const line = el('div', 'merge-line');
        const key = t.includes('：') ? t.split('：', 1)[0].trim() : t;
        if ((d.added || []).includes(key)) line.classList.add('is-added');
        else if ((d.modified || []).includes(key)) line.classList.add('is-modified');
        line.textContent = t;
        after.appendChild(line);
      }
      cols.appendChild(before);
      cols.appendChild(after);
      item.appendChild(cols);
      g.appendChild(item);
    }
    box.appendChild(g);
  }
}

/** 确认合并并写入人物卡。 */
async function runMergeApply() {
  const cid = state.profileId;
  if (!cid) return;
  const btn = $('#btnMergeApply');
  const hint = $('#mergeHint');
  btn.disabled = true;
  hint.textContent = '正在写入人物卡…';
  try {
    const res = await api(`/api/library/characters/${cid}/merge`, {
      method: 'POST',
      body: {},
    });
    hint.textContent = `已合并（人物卡版本 ${res.version_before} → ${res.version_after}）`;
    await openProfile(cid);
    const h = $('#mergeHint');
    if (h) h.textContent = `已合并（人物卡版本 ${res.version_before} → ${res.version_after}）`;
  } catch (err) {
    hint.textContent = '合并失败：' + err.message;
  } finally {
    btn.disabled = false;
  }
}

function eraText(meta, exp) {
  const stages = (exp?.timeline || []).map((e) => e.time).filter(Boolean);
  const years = [];
  for (const t of stages) {
    const m = t.match(/(1[0-9]{3}|20[0-2][0-9])/);
    if (m) years.push(Number(m[1]));
  }
  if (years.length) {
    const lo = Math.min(...years), hi = Math.max(...years);
    return lo === hi ? `${lo} 年前后` : `${lo} 年 — ${hi} 年`;
  }
  if (stages.length) return stages.join(' → ');
  return '未标注确切年份';
}

/** 详情：著作相关内容（按作品分组的原文依据）。 */
async function loadWorksDetail() {
  const box = $('#worksDetail');
  const detail = state.libraryDetail;
  if (!detail) return;
  const card = detail.card;
  box.classList.remove('hidden');
  box.innerHTML = '';

  box.appendChild(el('h3', 'w-title', '著作相关内容'));
  const works = detail.works || [];
  if (works.length) {
    box.appendChild(el('div', 'p-sub', '来源作品：' + works.map((w) => `《${w.title}》`).join(' ')));
  }

  // 按作品分组展示抽取事实的原文依据
  const byWork = new Map();
  for (const f of detail.facts || []) {
    const key = f.work_id || 'unknown';
    if (!byWork.has(key)) byWork.set(key, []);
    byWork.get(key).push(f);
  }
  const ws = el('div', 'w-works');
  // 库里的作品（已入库、可检索）
  for (const w of works) {
    const item = el('div', 'w-work');
    const head = el('div', 'w-work-head');
    head.appendChild(el('span', 'w-work-title', `《${w.title}》`));
    head.appendChild(el('span', 'w-work-count', `${w.chunk_count} 个检索片段`));
    item.appendChild(head);
    for (const f of byWork.get(w.work_id) || []) {
      for (const e of f.evidence || []) {
        const quote = el('blockquote', 'w-quote');
        quote.appendChild(el('span', 'w-q-text', `「${e.quote}」`));
        quote.appendChild(el('span', 'w-q-src', e.source || w.title));
        quote.appendChild(el('span', 'w-q-ctx', f.title));
        item.appendChild(quote);
      }
    }
    if (w.content_preview) {
      const prev = el('blockquote', 'w-quote');
      prev.appendChild(el('span', 'w-q-text', w.content_preview));
      prev.appendChild(el('span', 'w-q-src', '正文开头'));
      item.appendChild(prev);
    }
    ws.appendChild(item);
  }
  // 人物卡上标注的来源作品（蒸馏产物，尚未入库为可检索作品）
  const cardWorks = card?.meta?.source_works || [];
  for (const title of cardWorks) {
    if (works.some((w) => w.title === title)) continue;
    const item = el('div', 'w-work');
    const head = el('div', 'w-work-head');
    head.appendChild(el('span', 'w-work-title', `《${title}》`));
    head.appendChild(el('span', 'w-work-count', '来自人物卡的来源作品'));
    item.appendChild(head);
    // 该作品下的原文引用：库里的抽取事实 + 人物卡自带的证据
    const seen = new Set();
    const pushQuote = (text, source, ctx) => {
      const key = text + '|' + (source || '');
      if (seen.has(key)) return;
      seen.add(key);
      const quote = el('blockquote', 'w-quote');
      quote.appendChild(el('span', 'w-q-text', `「${text}」`));
      quote.appendChild(el('span', 'w-q-src', source || title));
      if (ctx) quote.appendChild(el('span', 'w-q-ctx', ctx));
      item.appendChild(quote);
    };
    for (const f of detail.facts || []) {
      for (const e of f.evidence || []) {
        if (!String(e.source || '').includes(title)) continue;
        pushQuote(e.quote, e.source, f.title);
      }
    }
    for (const ev of cardEvidence(card)) {
      if (!String(ev.source || '').includes(title)) continue;
      pushQuote(ev.quote, ev.source, ev.label);
    }
    ws.appendChild(item);
  }
  if (!ws.children.length) {
    ws.appendChild(el('p', 'placeholder', '这位人物还没有录入作品。'));
  }
  box.appendChild(ws);

  // 已发布人物的原著知识证据
  const domains = card?.knowledge?.domains || [];
  if (domains.length) {
    const s = el('div', 'w-section');
    s.appendChild(el('h4', '', '知识领域'));
    for (const dom of domains) {
      const row = el('div', 'w-domain');
      row.appendChild(el('span', 'w-domain-name', dom.name));
      row.appendChild(el('span', 'tag', depthLabel(dom.depth)));
      s.appendChild(row);
      for (const ev of dom.evidence || []) {
        const q = el('blockquote', 'w-quote');
        q.appendChild(el('span', 'w-q-text', `「${ev.quote}」`));
        q.appendChild(el('span', 'w-q-src', ev.source));
        s.appendChild(q);
      }
    }
    box.appendChild(s);
  }
}

/** 视图 3：添加人物（detail 页）。 */
async function openAddView(characterId) {
  state.addCharacterId = characterId || null;
  $('#basicFormBlock').classList.toggle('hidden', Boolean(characterId));
  $('#worksBlock').classList.toggle('hidden', !characterId);
  $('#extractResult').innerHTML = '';
  $('#extractHint').textContent = '';
  $('#publishHint').textContent = '';
  $('#createHint').textContent = '';
  $('#workHint').textContent = '';
  renderCatPicker();
  showCardsView('cardsAddView');
  // 资料库是「从资料库提取」的检索范围，先把它拉下来
  await loadMaterials();
  // 共享面板：挂到「添加人物」页
  mountLibExtractPanel('addExtractHost', characterId || null);
  const libResult = $('#libExtractResult');
  if (libResult) libResult.innerHTML = '';
  const libHint = $('#libExtractHint');
  if (libHint) libHint.textContent = '';
  $('#btnExtract').disabled = !characterId;
  $('#btnPublish').disabled = true;
  if (characterId) loadAddDetail(characterId);
}

/**
 * 把一组维度渲染成多选框。
 *
 * ``box`` 为空就直接返回——不生成任何写死的内容。
 */
function fillCatPicker(box, listName) {
  if (!box) return;
  box.innerHTML = '';
  const cats = optionsOf(listName);
  if (!cats.length) {
    box.appendChild(el('p', 'placeholder', '后端没有下发可抽取的维度。'));
    return;
  }
  for (const c of cats) {
    const item = el('label', 'cat-item');
    const cb = el('input');
    cb.type = 'checkbox';
    cb.value = c.key;
    cb.checked = true;
    item.appendChild(cb);
    const text = el('span', 'cat-item-text');
    text.appendChild(el('b', '', c.label || c.key));
    // 后端下发的维度定义——勾选前就知道会得到什么。
    if (c.definition) {
      const def = el('em', 'cat-item-def', c.definition);
      text.appendChild(def);
    }
    if (c.purpose) {
      const pur = el('em', 'cat-item-purpose', '用途：' + c.purpose);
      text.appendChild(pur);
    }
    item.appendChild(text);
    // 悬停也能看到完整说明
    if (c.definition || c.purpose) {
      item.title = [c.label || c.key, c.definition, c.purpose && ('用途：' + c.purpose)]
        .filter(Boolean)
        .join('\n');
    }
    box.appendChild(item);
  }
}

function renderCatPicker() {
  fillCatPicker($('#catPicker'), 'fact_categories');
}

/**
 * 「从资料库提取」的维度由后端下发（``state.options.library_categories``）。
 *
 * 前八个是**关于人物**的；最后一项「故事梗概」是**关于作品**的——
 * 它回答的是「这个人出现在一个什么样的故事里」，
 * 所以按每份资料各抽一份，而不是按人物抽一条。
 *
 * 这里**不写死列表**：后端加一个维度，前端自动多一项。
 */

/**
 * 「从资料库提取」面板是**共享**的。
 *
 * 它只实例化一次，然后在「添加人物」页和「人物卡 detail」页之间搬来搬去——
 * 两处共用同一套控件，不会出现两份实现各自跑偏。
 */
let libExtractPanel = null;

function ensureLibExtractPanel() {
  if (libExtractPanel) return libExtractPanel;
  const tpl = document.getElementById('libExtractPanelTpl');
  if (!tpl) return null;
  const frag = tpl.content.cloneNode(true);
  libExtractPanel = frag.querySelector('#libraryExtractBlock');
  bindLibExtractEvents();
  return libExtractPanel;
}

/**
 * 绑定共享面板的事件。
 *
 * 面板一开始在 ``<template>`` 里，DOM 里没有这些元素——
 * 所以只能在实例化之后绑定，而不是在页面加载时。
 */
function bindLibExtractEvents() {
  const btn = libExtractPanel.querySelector('#btnExtractLibrary');
  if (btn) btn.addEventListener('click', () => runExtractLibrary(false));
  const reBtn = libExtractPanel.querySelector('#btnReExtractLibrary');
  if (reBtn) reBtn.addEventListener('click', () => runExtractLibrary(true));
  const saveBtn = libExtractPanel.querySelector('#btnSaveExtracted');
  if (saveBtn) saveBtn.addEventListener('click', saveLibExtract);
  const list = libExtractPanel.querySelector('#libDocList');
  if (list) list.addEventListener('change', updateLibDocsHint);
  const all = libExtractPanel.querySelector('#btnLibDocsAll');
  if (all) {
    all.addEventListener('click', () => setAllLibDocs(true));
  }
  const none = libExtractPanel.querySelector('#btnLibDocsNone');
  if (none) {
    none.addEventListener('click', () => setAllLibDocs(false));
  }
}

function setAllLibDocs(checked) {
  for (const cb of $$('#libDocList input[type=checkbox]')) {
    cb.checked = checked;
  }
  updateLibDocsHint();
}

/** 把共享面板挂到指定容器（appendChild 会把节点「搬」过去）。 */
function mountLibExtractPanel(hostId, characterId) {
  const panel = ensureLibExtractPanel();
  const host = $('#' + hostId);
  if (!panel || !host) return;
  host.appendChild(panel);
  panel.classList.remove('hidden');
  state.libExtractCharacterId = characterId || null;
  if (characterId) {
    const nm = $('#libExtractName');
    if (nm) nm.textContent = state.libExtractName || '该人物';
  }
  renderLibCatPicker();
  renderLibDocPicker();
  refreshLibExtractState();
}

/**
 * 渲染「从资料库提取」的维度。
 *
 * 面板住在 ``<template>`` 里时它不在文档树上，``$('#libCatPicker')`` 找不到；
 * 所以模板内部的那份也要填——否则克隆出来的面板是空的。
 */
function renderLibCatPicker() {
  const tpl = document.getElementById('libExtractPanelTpl');
  if (tpl && tpl.content) {
    fillCatPicker(tpl.content.querySelector('#libCatPicker'), 'library_categories');
  }
  fillCatPicker($('#libCatPicker'), 'library_categories');
}

/** 资料选择器：勾选要抽取的资料；一个都不勾 = 整个资料库。 */
function renderLibDocPicker() {
  const box = $('#libDocList');
  if (!box) return;
  const previously = new Set(
    $$('#libDocList input:checked').map((cb) => cb.value),
  );
  const hadSelection = previously.size > 0;
  box.innerHTML = '';
  const materials = state.materials || [];
  if (!materials.length) {
    box.appendChild(el('p', 'placeholder', '资料库还是空的。'));
    updateLibDocsHint();
    return;
  }
  for (const m of materials) {
    const item = el('label', 'lib-doc');
    const cb = el('input');
    cb.type = 'checkbox';
    cb.value = m.material_id;
    // 之前勾过就保持勾上；第一次进来默认全选
    cb.checked = hadSelection ? previously.has(m.material_id) : true;
    item.appendChild(cb);
    const meta = el('span', 'lib-doc-meta');
    meta.appendChild(el('span', 'lib-doc-title', '《' + m.title + '》'));
    const bits = [];
    if (m.author) bits.push(m.author);
    if (m.chunk_count) bits.push(m.chunk_count + ' 个片段');
    if (m.word_count) bits.push(m.word_count + ' 字');
    if (bits.length) meta.appendChild(el('span', 'lib-doc-sub', bits.join(' · ')));
    item.appendChild(meta);
    box.appendChild(item);
  }
  updateLibDocsHint();
}

function updateLibDocsHint() {
  const hint = $('#libDocsHint');
  if (!hint) return;
  const n = $$('#libDocList input:checked').length;
  const total = (state.materials || []).length;
  hint.textContent = n
    ? `已选 ${n} / ${total} 份`
    : `未选 —— 将检索整个资料库（${total} 份）`;
}

/**
 * 刷新「从资料库提取」区块的可用状态。
 *
 * 资料库是另一个 Tab——用户可能先在这里建好人物，
 * 再去资料库上传书，然后回来提取。按钮的禁用状态不能是
 * 建人物那一刻的快照，否则会一直点不动。
 */
function refreshLibExtractState() {
  const btn = $('#btnExtractLibrary');
  if (!btn) return;
  const empty = !(state.materials || []).length;
  const noChar = !state.libExtractCharacterId;
  btn.disabled = empty || noChar;
  const reBtn = $('#btnReExtractLibrary');
  if (reBtn) reBtn.disabled = empty || noChar;
  const hint = $('#libExtractHint');
  if (empty && hint) {
    const cur = hint.textContent.trim();
    // 只在提示还是「空态」时改写，不覆盖上一次的结果 / 报错
    if (!cur || cur.includes('资料库为空')) {
      hint.textContent = '资料库为空——请先到「资料库」上传资料。';
    }
  }
}

/** 从资料库提取。
 *
 * ``replace=true`` = 「重新提取」：先把资料库通道的旧抽取结果清掉再抽，
 * 不带这个参数则是追加——反复点会越积越多。
 */
async function runExtractLibrary(replace = false) {
  const cid = state.libExtractCharacterId;
  if (!cid) return;
  const cats = $$('#libCatPicker input:checked').map((cb) => cb.value);
  if (!cats.length) {
    $('#libExtractHint').textContent = '至少选一个维度。';
    return;
  }
  const materialIds = $$('#libDocList input:checked').map((cb) => cb.value);
  const topK = parseInt($('#libTopK').value, 10) || 6;
  const btn = $('#btnExtractLibrary');
  const reBtn = $('#btnReExtractLibrary');
  btn.disabled = true;
  if (reBtn) reBtn.disabled = true;
  $('#libExtractHint').textContent = materialIds.length
    ? `在选中的 ${materialIds.length} 份资料里检索并归纳中…（真实模型约需数十秒）`
    : '在整个资料库里检索并归纳中…（真实模型约需数十秒）';
  try {
    const res = await api(`/api/library/characters/${cid}/extract-library`, {
      method: 'POST',
      body: {
        categories: cats,
        top_k: topK,
        material_ids: materialIds,
        replace: replace,
      },
    });
    const zero = Object.entries(res.dimension_report || {})
      .filter(([, info]) => info.kept === 0);
    let hint = `${replace ? '重新提取完成' : '提取完成'}：${res.extracted} 条（每条都带原文依据）`;
    // 0 条不是说「没做完」——必须说清是哪一种 0 条。
    if (zero.length) {
      hint += '｜' + zero
        .map(([, info]) => `${info.label} 0 条（${info.reason}）`)
        .join('；');
    }
    $('#libExtractHint').textContent = hint;
    renderLibExtractResult(res.facts || []);
    await loadLibrary();
    if (state.addCharacterId === cid) await loadAddDetail(cid);
    if (state.profileId === cid) await openProfile(cid);
  } catch (err) {
    $('#libExtractHint').textContent = '提取失败：' + err.message;
  } finally {
    btn.disabled = false;
    refreshLibExtractState();
  }
}

/** 渲染一组抽取结果（按类别分组）。 */
function renderFactGroups(box, groups, labels, sourceBadge, exclude) {
  for (const [cat, items] of Object.entries(groups || {})) {
    if (!items || !items.length) continue;
    // 「故事梗概」有自己的专门章节，这里不重复显示
    if (exclude && exclude.includes(cat)) continue;
    const g = el('div', 'fact-group');
    const title = el('div', 'fact-group-title', labels[cat] || cat);
    if (sourceBadge) title.appendChild(el('span', 'fact-source', sourceBadge));
    g.appendChild(title);
    for (const f of items) {
      const row = el('div', 'fact-item');
      const ft = el('div', 'fact-title', f.title);
      // 标出这条事实来自哪条通道
      if (f.source_kind === 'library' && !sourceBadge) {
        ft.appendChild(el('span', 'fact-source', '资料库'));
      }
      row.appendChild(ft);
      if (f.detail) row.appendChild(el('div', 'fact-detail', f.detail));
      for (const e of f.evidence || []) {
        const q = el('div', 'fact-evidence');
        q.appendChild(el('span', 'w-q-text', `「${e.quote}」`));
        if (e.source) q.appendChild(el('span', 'w-q-src', e.source));
        row.appendChild(q);
      }
      g.appendChild(row);
    }
    box.appendChild(g);
  }
}

/** 渲染「从资料库提取」的结果。 */
/**
 * 渲染「从资料库提取」的结果——**可编辑**。
 *
 * 这里显示的是**草稿**：还没写进人物卡。
 * 用户可以改标题、改详情，改完点「确认保存到人物卡」才落库。
 *
 * 草稿存在 ``state.libExtractDraft``：
 * ``{ fact_id: {category, title, detail, evidence, material_id} }``。
 */
function renderLibExtractResult(facts) {
  const box = $('#libExtractResult');
  if (!box) return;
  box.innerHTML = '';
  state.libExtractDraft = {};
  if (!facts.length) {
    box.appendChild(el('p', 'placeholder', '没有抽到带原文依据的内容。'));
    updateLibSaveState();
    return;
  }
  const byCat = {};
  for (const f of facts) {
    (byCat[f.category] = byCat[f.category] || []).push(f);
  }
  const synopsisKey = state.options?.story_synopsis_category;
  for (const [cat, items] of Object.entries(byCat)) {
    // 梗概是关于文档的，有专门的章节——不混在人物维度里
    if (synopsisKey && cat === synopsisKey) continue;
    const label = optionLabel('library_categories', cat);
    const g = el('div', 'fact-group');
    const head = el('div', 'fact-group-title', label);
    head.appendChild(el('span', 'fact-badge draft', '未保存 · 可编辑'));
    g.appendChild(head);
    for (const f of items) {
      state.libExtractDraft[f.fact_id] = {
        fact_id: f.fact_id,
        category: f.category,
        title: f.title || '',
        detail: f.detail || '',
        evidence: f.evidence || [],
        material_id: f.material_id || null,
      };
      g.appendChild(renderEditableFact(state.libExtractDraft[f.fact_id]));
    }
    box.appendChild(g);
  }
  updateLibSaveState();
}

/** 一条可编辑的抽取结果：标题输入框 + 详情文本域 + 只读的原文依据。 */
function renderEditableFact(item) {
  const row = el('div', 'fact-item editable');

  const titleInput = el('input', 'fact-edit-title');
  titleInput.type = 'text';
  titleInput.value = item.title;
  titleInput.placeholder = '标题（如「谨慎」）';
  titleInput.addEventListener('input', () => { item.title = titleInput.value; });
  row.appendChild(titleInput);

  const detailInput = el('textarea', 'fact-edit-detail');
  detailInput.value = item.detail || '';
  if (item.category === 'profile_overview') {
    // 总纲是一整段长文——给足行数，别挤成两三行。
    detailInput.placeholder = '总纲正文：这个人整体是什么样的人？';
    detailInput.rows = 7;
  } else if (item.category === 'profile_throughline') {
    detailInput.placeholder = '因果链：他看重什么 → 因此他会怎么做 → 这带来什么';
    detailInput.rows = 3;
  } else {
    detailInput.placeholder = '展开说明（可留空）';
    detailInput.rows = 2;
  }
  detailInput.addEventListener('input', () => { item.detail = detailInput.value; });
  row.appendChild(detailInput);

  for (const e of item.evidence || []) {
    const q = el('div', 'fact-evidence');
    q.appendChild(el('span', 'w-q-text', `「${e.quote}」`));
    if (e.source) q.appendChild(el('span', 'w-q-src', e.source));
    row.appendChild(q);
  }
  return row;
}

/** 「确认保存」按钮的可用状态：有草稿、且已经绑定了人物。 */
function updateLibSaveState() {
  const row = $('#libSaveRow');
  const btn = $('#btnSaveExtracted');
  if (!row || !btn) return;
  const n = Object.keys(state.libExtractDraft || {}).length;
  const hasChar = !!state.libExtractCharacterId;
  row.classList.toggle('hidden', n === 0);
  btn.disabled = n === 0 || !hasChar;
}

/** 确认保存：把草稿写进人物卡。 */
async function saveLibExtract() {
  const cid = state.libExtractCharacterId;
  if (!cid) return;
  const items = Object.values(state.libExtractDraft || {})
    .filter((i) => (i.title || '').trim())
    .map((i) => ({
      category: i.category,
      title: (i.title || '').trim(),
      detail: (i.detail || '').trim(),
      evidence: i.evidence || [],
      material_id: i.material_id || null,
    }));
  if (!items.length) {
    $('#libSaveHint').textContent = '没有可保存的内容。';
    return;
  }
  const btn = $('#btnSaveExtracted');
  btn.disabled = true;
  $('#libSaveHint').textContent = '保存中…';
  try {
    const res = await api(`/api/library/characters/${cid}/save-extracted`, {
      method: 'POST',
      body: { items },
    });
    $('#libSaveHint').textContent =
      `已保存 ${res.saved} 条到人物卡（版本 ${res.version_before || '—'} → ${res.version_after}）`;
    if (state.profileId === cid) await openProfile(cid);
    if (state.addCharacterId === cid) await loadAddDetail(cid);
  } catch (err) {
    $('#libSaveHint').textContent = '保存失败：' + err.message;
  } finally {
    btn.disabled = false;
    updateLibSaveState();
  }
}

/** 载入添加人物页的数据（作品列表 + 已有抽取结果）。 */
async function loadAddDetail(characterId) {
  const list = $('#workList');
  list.innerHTML = '<p class="placeholder">加载中…</p>';
  let detail;
  try {
    detail = await api(`/api/library/characters/${characterId}`);
  } catch (err) {
    list.innerHTML = '';
    list.appendChild(el('p', 'placeholder', '加载失败：' + err.message));
    return;
  }
  state.addCharacterId = characterId;

  list.innerHTML = '';
  const works = detail.works || [];
  if (!works.length) {
    list.appendChild(el('p', 'x-muted', '还没有作品。在下方录入作品正文，系统会自动切块入库。'));
  }
  for (const w of works) {
    const row = el('div', 'work-row');
    const main = el('div', 'work-main');
    main.appendChild(el('div', 'work-title', `《${w.title}》`));
    main.appendChild(el('div', 'work-meta',
      [w.author, w.year].filter(Boolean).join(' · ') + ` · ${w.chunk_count} 个片段 · ${w.content_length} 字`));
    row.appendChild(main);
    const del = el('button', 'link danger', '删除');
    del.addEventListener('click', async () => {
      if (!confirm(`删除《${w.title}》及其分块？`)) return;
      try {
        await api(`/api/library/works/${w.work_id}`, { method: 'DELETE' });
        loadAddDetail(characterId);
      } catch (err) {
        $('#workHint').textContent = '删除失败：' + err.message;
      }
    });
    row.appendChild(del);
    list.appendChild(row);
  }

  // 已有抽取结果
  const result = $('#extractResult');
  result.innerHTML = '';
  renderFactGroups(result, detail.facts_by_category || {}, detail.category_labels || {});
  $('#btnPublish').disabled = !(detail.facts || []).length;
  $('#btnExtract').disabled = !(detail.works || []).length;

  // 资料库通道的草稿 → 共享面板的「提取结果」区（可编辑）
  const libFacts = Object.values(detail.facts_by_library_category || {}).flat();
  renderLibExtractResult(libFacts);

  // 从资料库提取：资料库为空时不可用
  state.libExtractName = detail.entry?.name || '该人物';
  const libName = $('#libExtractName');
  if (libName) libName.textContent = state.libExtractName;
  refreshLibExtractState();
}

/** 视图 4：删除人物。 */
function openDeleteView() {
  const box = $('#deleteList');
  box.innerHTML = '';
  if (!state.library.length) {
    box.appendChild(el('p', 'placeholder', '没有可删除的人物。'));
  }
  for (const c of state.library) {
    const row = el('div', 'lib-row');
    row.appendChild(el('div', 'lib-cell lib-name', c.name));
    row.appendChild(el('div', 'lib-cell', c.role || '—'));
    row.appendChild(el('div', 'lib-cell', c.nation || '—'));
    const works = el('div', 'lib-cell lib-works');
    for (const w of (c.source_works || [])) works.appendChild(el('span', 'tag', w));
    row.appendChild(works);
    row.appendChild(el('div', 'lib-cell', statusLabel(c.status)));
    const ops = el('div', 'lib-cell lib-ops');
    const del = el('button', 'link danger', '删除');
    del.addEventListener('click', () => deleteCharacter(c));
    ops.appendChild(del);
    row.appendChild(ops);
    box.appendChild(row);
  }
  showCardsView('cardsDeleteView');
}

async function deleteCharacter(c) {
  if (!confirm(`删除「${c.name}」？\n其作品、分块、抽取事实与已发布的人物卡都会一并删除。`)) return;
  try {
    await api(`/api/library/characters/${c.character_id}`, { method: 'DELETE' });
    await loadLibrary();
  await loadMaterials();
    openDeleteView();
  } catch (err) {
    alert('删除失败：' + err.message);
  }
}

/** 拉取人物库列表。 */
async function loadLibrary() {
  try {
    state.library = await api('/api/library/characters');
  } catch (err) {
    state.library = [];
    $('#extractList').innerHTML = '';
    $('#extractList').appendChild(el('p', 'placeholder', '人物库加载失败：' + err.message));
    return;
  }
  renderExtractList();
}

/** 创建人物（基本信息表单提交）。 */
async function createCharacter() {
  const name = $('#fName').value.trim();
  if (!name) {
    $('#createHint').textContent = '请填写人物名称';
    return;
  }
  const btn = $('#btnCreateCharacter');
  btn.disabled = true;
  try {
    const aliases = $('#fAliases').value.split(/[,，]/).map((s) => s.trim()).filter(Boolean);
    const detail = await api('/api/library/characters', {
      method: 'POST',
      body: {
        name,
        role: $('#fRole').value.trim() || null,
        nation: $('#fNation').value.trim() || null,
        author: $('#fAuthor').value.trim() || null,
        notes: $('#fNotes').value.trim() || null,
        aliases,
      },
    });
    state.addCharacterId = detail.entry.character_id;
    $('#basicFormBlock').classList.add('hidden');
    $('#worksBlock').classList.remove('hidden');
    // 「从资料库提取」面板也要跟着切到这个新人物——刚创建的人同样能用
    state.libExtractName = detail.entry.name || '';
    mountLibExtractPanel('addExtractHost', detail.entry.character_id);
    const libName = $('#libExtractName');
    if (libName) libName.textContent = state.libExtractName;
    $('#btnExtract').disabled = true;
    $('#createHint').textContent = '已创建，下一步：添加作品。';
    await loadLibrary();
    await loadMaterials();
  } catch (err) {
    $('#createHint').textContent = '创建失败：' + err.message;
  } finally {
    btn.disabled = false;
  }
}

/** 添加作品（自动切块入库）。 */
async function addWork() {
  const cid = state.addCharacterId;
  if (!cid) return;
  const title = $('#wTitle').value.trim();
  const content = $('#wContent').value;
  if (!title) {
    $('#workHint').textContent = '请填写作品标题';
    return;
  }
  const btn = $('#btnAddWork');
  btn.disabled = true;
  $('#workHint').textContent = '正在切块入库…';
  try {
    const work = await api(`/api/library/characters/${cid}/works`, {
      method: 'POST',
      body: {
        title,
        content,
        author: $('#wAuthor').value.trim() || null,
        year: $('#wYear').value.trim() || null,
      },
    });
    $('#wTitle').value = '';
    $('#wContent').value = '';
    $('#wAuthor').value = '';
    $('#wYear').value = '';
    $('#workHint').textContent = `已入库：《${work.title}》，切出 ${work.chunk_count} 个检索片段。`;
    await loadLibrary();
  await loadMaterials();
    await loadAddDetail(cid);
  } catch (err) {
    $('#workHint').textContent = '添加失败：' + err.message;
  } finally {
    btn.disabled = false;
  }
}

/** RAG 抽取。 */
async function runExtract() {
  const cid = state.addCharacterId;
  if (!cid) return;
  const cats = $$('#catPicker input:checked').map((cb) => cb.value);
  const btn = $('#btnExtract');
  btn.disabled = true;
  $('#extractHint').textContent = '检索原文片段并归纳中…（真实模型约需数十秒）';
  try {
    const res = await api(`/api/library/characters/${cid}/extract`, {
      method: 'POST',
      body: { categories: cats },
    });
    $('#extractHint').textContent = `抽取完成：${res.extracted} 条（每条都带原文依据）`;
    await loadLibrary();
  await loadMaterials();
    await loadAddDetail(cid);
  } catch (err) {
    $('#extractHint').textContent = '抽取失败：' + err.message;
  } finally {
    btn.disabled = false;
  }
}

/** 编译并发布为人物卡。 */
async function publishCharacter() {
  const cid = state.addCharacterId;
  if (!cid) return;
  const btn = $('#btnPublish');
  btn.disabled = true;
  $('#publishHint').textContent = '编译中…';
  try {
    await api(`/api/library/characters/${cid}/publish`, { method: 'POST' });
    $('#publishHint').textContent = '已发布为人物卡，可以在列表与故事中使用。';
    await loadLibrary();
  await loadMaterials();
  } catch (err) {
    $('#publishHint').textContent = '发布失败：' + err.message;
  } finally {
    btn.disabled = false;
  }
}

/** 人物卡上全部带出处的证据（按区块标注来源）。 */
function cardEvidence(card) {
  const out = [];
  if (!card) return out;
  const collect = (items, label) => {
    for (const it of items || []) {
      for (const ev of it.evidence || []) {
        out.push({ quote: ev.quote, source: ev.source, label });
      }
    }
  };
  collect(card.core_traits?.traits, '性格');
  collect(card.core_traits?.contradictions, '矛盾点');
  collect(card.knowledge?.domains, '知识');
  collect(card.experience?.timeline, '经历');
  // 「经验」也是带证据的条目——之前它只是字符串，证据无处可放。
  collect(card.experience?.known_cases, '经验');
  return out;
}

function depthLabel(depth) {
  return { novice: '入门', familiar: '熟悉', proficient: '精通', expert: '专家' }[depth] || depth;
}

// ── 故事演绎：引导流程 ──────────────────────────────
// 步骤 1 选人物卡 → 步骤 2 选故事背景 → 步骤 3 按章节演绎

/** 切换引导步骤。 */
function gotoStep(n) {
  state.step = n;
  $$('.wstep').forEach((s) => s.classList.toggle('active', Number(s.dataset.step) === n));
  $$('.wizard-pane').forEach((p, i) => p.classList.toggle('active', i + 1 === n));
}

function syncStep1() {
  const n = state.storyChars.length;
  $('#btnToStep2').disabled = n === 0;
  $('#step1Hint').textContent = n === 0 ? '请至少选择一位人物' : `已选 ${n} 位人物`;
}

$('#btnToStep2').addEventListener('click', () => {
  gotoStep(2);
  renderScenarios();
});

$('#btnBackToStep1').addEventListener('click', () => gotoStep(1));

/** 渲染故事背景卡片。 */
function renderScenarios() {
  const box = $('#scenarioList');
  box.innerHTML = '';
  if (!state.scenarios.length) {
    box.appendChild(el('p', 'placeholder', '没有可用背景'));
    return;
  }
  for (const sc of state.scenarios) {
    const card = el('div', 'scenario-card');
    card.classList.toggle('selected', state.scenario?.scenario_id === sc.scenario_id);
    card.appendChild(el('div', 'sc-title', sc.title));
    card.appendChild(el('div', 'sc-tag', sc.tagline || ''));
    card.appendChild(el('p', 'sc-synopsis', sc.synopsis || ''));
    card.appendChild(el('div', 'sc-meta',
      `${sc.chapter_count} 章 · 骨架 ${optionLabel('beat_templates', sc.beat_template)}`
      + ` · 线索政策 ${optionLabel('evidence_policies', sc.evidence_policy)}`));
    if (sc.suggested_cast?.length) {
      const names = sc.suggested_cast
        .map((id) => state.characters.find((c) => c.character_id === id)?.name || id)
        .join('、');
      card.appendChild(el('div', 'sc-meta', `建议阵容：${names}`));
    }
    // 章节预览
    const ol = el('ol', 'sc-chapters');
    (sc.chapters || []).forEach((c) => {
      const li = el('li', c.is_turning_point ? 'turning' : '');
      li.appendChild(el('span', 'cn', c.name));
      li.appendChild(el('span', 'cm', c.must_happen));
      ol.appendChild(li);
    });
    card.appendChild(ol);
    card.addEventListener('click', () => {
      state.scenario = sc;
      $('#storyTitle').value = sc.title || '';
      $('#storyGoal').value = sc.goal || '';
      // 骨架 / 线索政策从后端下拉的选项里选——
      // 后端没给就保持下拉框当前值，不在前端写死默认。
      const tpl = $('#storyTemplate');
      if (sc.beat_template && optionsOf('beat_templates').some((o) => o.key === sc.beat_template)) {
        tpl.value = sc.beat_template;
      }
      const pol = $('#storyPolicy');
      if (sc.evidence_policy && optionsOf('evidence_policies').some((o) => o.key === sc.evidence_policy)) {
        pol.value = sc.evidence_policy;
      }
      // 建议阵容一键勾选
      if (sc.suggested_cast?.length) {
        state.storyChars = [...sc.suggested_cast];
        $$('#storyChars input[type=checkbox]').forEach((cb) => {
          cb.checked = state.storyChars.includes(cb.value);
        });
        syncStep1();
      }
      renderScenarios();
    });
    box.appendChild(card);
  }
}

$('#btnCreateStory').addEventListener('click', async () => {
  if (!state.storyChars.length) { alert('请至少选择一位出场人物'); return; }
  const btn = $('#btnCreateStory');
  btn.disabled = true; btn.textContent = '创建中…';
  try {
    const res = await api('/api/story', {
      method: 'POST',
      body: {
        title: $('#storyTitle').value,
        goal: $('#storyGoal').value,
        characters: state.storyChars,
        scenario_id: state.scenario?.scenario_id || null,
        beat_template: $('#storyTemplate').value,
        evidence_policy: $('#storyPolicy').value,
      },
    });
    state.storyId = res.story_id;
    state.chapters = res.chapters || [];
    state.panels = res.panels || [];
    state.lastBeat = null;
    state.liveSpeechKeys = new Set();
    $('#storyLog').innerHTML = '';
    $('#storyFacts').innerHTML = '';
    $('#storyClues').innerHTML = '';
    $('#stageStatus').textContent = '';
    gotoStep(3);
    renderStage();
  } catch (err) {
    alert('创建失败：' + err.message);
  } finally {
    btn.disabled = false; btn.textContent = '开始演绎';
  }
});

/** 渲染舞台：章节清单 + 人物方法论对照 + 头部。 */
function renderStage() {
  const head = $('#storyHeader');
  head.classList.remove('hidden');
  head.innerHTML = '';
  const cur = state.chapters.find((c) => c.status === 'current');
  head.append(
    el('div', 'sh-scene', '场景：见开场设定'),
    el('div', 'sh-goal', `目标：${$('#storyGoal').value}`),
    el('div', 'sh-chapter', cur ? `当前章节：${cur.name}` : '章节推进中'),
    el('div', 'sh-policy',
      `线索政策：${optionLabel('evidence_policies', $('#storyPolicy').value)}`)
  );

  // 章节清单
  renderChapters();
  // 人物方法论对照
  renderPanels();
}

/** 章节清单（回目导航）。 */
function renderChapters() {
  const ol = $('#chapterList');
  ol.innerHTML = '';
  for (const c of state.chapters) {
    const li = el('li', 'chapter ' + c.status);
    li.appendChild(el('span', 'ch-name', c.name));
    li.appendChild(el('span', 'ch-what', c.must_happen || ''));
    if (c.is_turning_point) li.classList.add('turning');
    ol.appendChild(li);
  }
}

/** 人物方法论对照 —— 回答「他们分别会怎么做」。 */
function renderPanels() {
  const box = $('#storyPanels');
  box.innerHTML = '';
  for (const p of state.panels || []) {
    const card = el('div', 'panel-card');
    card.appendChild(el('div', 'p-name', p.name));
    card.appendChild(el('div', 'p-method', p.methodology || ''));
    const bits = [];
    if (p.emotion) bits.push('情绪 ' + p.emotion);
    if (p.spoken_turns) bits.push(`发言 ${p.spoken_turns} 次`);
    if (p.known_clue_ids?.length) bits.push(`线索 ${p.known_clue_ids.length}`);
    if (bits.length) card.appendChild(el('div', 'p-meta', bits.join(' · ')));
    if (p.intent) card.appendChild(el('div', 'p-intent', '意图：' + p.intent));
    if (p.latest_thought) card.appendChild(el('div', 'p-thought', '（' + p.latest_thought + '）'));
    if (p.hypotheses?.length) {
      card.appendChild(el('div', 'p-hypo', '假设：' + p.hypotheses.join(' / ')));
    }
    if (p.last_line) card.appendChild(el('div', 'p-line', '「' + p.last_line + '」'));
    box.appendChild(card);
  }
}

/** 把一条发言事件渲染到台词流（按章节分组）。 */
function appendSpeech(ev) {
  const pl = ev.payload || {};
  const beatIdx = pl.beat_index;
  // 章节分隔：只在章节坐标变化时插入
  if (beatIdx !== null && beatIdx !== undefined && beatIdx !== state.lastBeat) {
    state.lastBeat = beatIdx;
    const ch = state.chapters.find((c) => c.index === beatIdx);
    if (ch) $('#storyLog').appendChild(el('div', 'beat', `— ${ch.name} —`));
  }
  const who = state.panels.find((p) => p.character_id === ev.actor)?.name || ev.actor;
  const row = el('div', 'speak');
  row.appendChild(el('div', 'who', who));
  row.appendChild(el('div', 'line', pl.dialogue || ''));
  if (pl.inner_thought) row.appendChild(el('div', 'thought', '（' + pl.inner_thought + '）'));
  $('#storyLog').appendChild(row);
  $('#storyLog').scrollTop = $('#storyLog').scrollHeight;
}

/** 订阅当前故事的 SSE：真实模型下一章要几十秒，边生成边显示。 */
function openStoryStream() {
  closeStoryStream();
  const src = new EventSource(
    `${baseUrl()}/api/story/${state.storyId}/stream?api_key=${encodeURIComponent(apiKey())}`
  );
  state.storyStream = src;
  src.addEventListener('domain', (e) => {
    const d = JSON.parse(e.data);
    if (d.type === 'character.spoke') {
      // 记下已实时渲染的发言，避免接口返回时重复渲染
      (state.liveSpeechKeys || (state.liveSpeechKeys = new Set())).add(speechKey(d));
      appendSpeech(d);
      $('#stageStatus').textContent = '演绎中…';
      schedulePanelRefresh();
    } else if (d.type === 'clue.found') {
      const li = el('li', '', d.payload?.desc || '');
      li.title = `知情人：${(d.payload?.known_to || []).join('、') || '（共享线索池）'}`;
      $('#storyClues').appendChild(li);
    } else if (d.type === 'fact.established') {
      $('#storyFacts').appendChild(el('li', '', d.payload?.text || ''));
    }
  });
  src.onerror = () => { /* 连接中断不致命：完成后仍会用接口结果兜底 */ };
}

/** 人物对照面板的实时刷新（合并请求，避免每句都打一次接口）。 */
let panelTimer = null;
function schedulePanelRefresh() {
  if (panelTimer) return;
  panelTimer = setTimeout(async () => {
    panelTimer = null;
    if (!state.storyId) return;
    try {
      const res = await api(`/api/story/${state.storyId}/chapters`);
      state.panels = res.panels || state.panels;
      state.chapters = res.chapters || state.chapters;
      renderPanels();
    } catch (_) { /* 刷新失败不影响主线 */ }
  }, 1200);
}

function closeStoryStream() {
  if (state.storyStream) { state.storyStream.close(); state.storyStream = null; }
}

$('#btnStep').addEventListener('click', async () => {
  if (!state.storyId) return;
  const btn = $('#btnStep');
  btn.disabled = true; btn.textContent = '演绎中…';
  $('#stageStatus').textContent = '演绎中…';
  state.liveSpeechKeys = new Set();
  // 先订阅事件流，让台词边生成边出现
  openStoryStream();
  try {
    // 推进到下一章（导演在章内自由调度，直到本章目标达成）
    const res = await api(`/api/story/${state.storyId}/next-chapter`, { method: 'POST', body: {} });
    state.chapters = res.chapters || state.chapters;
    state.panels = res.panels || state.panels;

    // 接口返回的增量发言：SSE 已经显示过的就不重复渲染
    const seen = state.liveSpeechKeys || new Set();
    for (const ev of res.events || []) {
      const key = speechKey(ev);
      if (seen.has(key)) continue;
      appendSpeech(ev);
    }

    // 线索池（以接口返回为准，覆盖流式追加）
    $('#storyClues').innerHTML = '';
    for (const c of res.clues || []) {
      const li = el('li', '', c.desc);
      li.title = `知情人：${(c.known_to || []).join('、') || '（共享线索池）'}`;
      $('#storyClues').appendChild(li);
    }
    // 事实
    $('#storyFacts').innerHTML = '';
    for (const f of res.facts || []) $('#storyFacts').appendChild(el('li', '', f));

    renderStage();
    $('#stageStatus').textContent = res.advanced
      ? `已进入：${(state.chapters.find((c) => c.status === 'current') || {}).name || '下一章'}`
      : '本章尚未完成，可再推进一次';
  } catch (err) {
    $('#storyLog').appendChild(el('div', 'event-line', '演绎失败：' + err.message));
    $('#stageStatus').textContent = '演绎失败';
  } finally {
    closeStoryStream();
    btn.disabled = false; btn.textContent = '推进一章';
  }
});

$('#btnScript').addEventListener('click', async () => {
  if (!state.storyId) return;
  try {
    const res = await api(`/api/story/${state.storyId}/script`);
    const box = el('div', 'event-line');
    box.style.whiteSpace = 'pre-wrap';
    box.style.marginTop = '10px';
    box.textContent = res.script;
    $('#storyLog').appendChild(box);
  } catch (err) {
    alert('获取剧本失败：' + err.message);
  }
});

$('#btnRestart').addEventListener('click', () => {
  closeStoryStream();
  state.storyId = null;
  state.chapters = [];
  state.panels = [];
  state.lastBeat = null;
  state.liveSpeechKeys = new Set();
  $('#storyLog').innerHTML = '<p class="placeholder">点击「推进一章」开始演绎。</p>';
  $('#storyFacts').innerHTML = '';
  $('#storyClues').innerHTML = '';
  $('#stageStatus').textContent = '';
  $('#storyHeader').classList.add('hidden');
  gotoStep(2);
});

// ── 事件流 ──────────────────────────────────────────
function connectEvents() {
  if (state.events) { state.events.close(); state.events = null; }
  const badge = $('#eventStatus');
  badge.textContent = '连接中…';
  badge.className = 'badge';

  // EventSource 不支持自定义 header，这里用 query 传 key
  const src = new EventSource(
    `${baseUrl()}/api/events?api_key=${encodeURIComponent(apiKey())}`
  );
  state.events = src;

  src.addEventListener('domain', (e) => {
    badge.textContent = '已连接';
    badge.className = 'badge on';
    const d = JSON.parse(e.data);
    const row = el('div', 'event-row');
    if (d.type && d.type.includes('ooc')) row.classList.add('flag');
    row.appendChild(el('span', 't', time() + '  '));
    row.appendChild(el('span', 'ty', d.type || '—'));
    row.appendChild(el('span', 'ac', d.actor ? '  ' + d.actor : ''));
    row.appendChild(el('span', 'pl', '  ' + JSON.stringify(d.payload || {}).slice(0, 160)));
    $('#eventLog').prepend(row);
  });

  src.onerror = () => {
    badge.textContent = '未连接';
    badge.className = 'badge off';
  };
}

$('#btnReconnect').addEventListener('click', connectEvents);

// ── 人物卡 Tab：列表 / 档案 / 添加 / 删除 ────────────
$('#extractSearch').addEventListener('input', renderExtractList);

$('#btnAddCharacter').addEventListener('click', () => openAddView(null));
$('#btnDeleteCharacter').addEventListener('click', openDeleteView);

$('#btnBackToExtract').addEventListener('click', () => {
  state.profileId = null;
  showCardsView('cardsListView');
});

$('#btnBackFromAdd').addEventListener('click', () => {
  state.addCharacterId = null;
  showCardsView('cardsListView');
});

$('#btnBackFromDelete').addEventListener('click', () => {
  showCardsView('cardsListView');
});

$('#btnCreateCharacter').addEventListener('click', createCharacter);
$('#btnAddWork').addEventListener('click', addWork);
$('#btnExtract').addEventListener('click', runExtract);
$('#btnPublish').addEventListener('click', publishCharacter);

$('#btnWorksDetail').addEventListener('click', loadWorksDetail);
$('#btnMergePreview').addEventListener('click', runMergePreview);
$('#btnGoMerge').addEventListener('click', () => {
  switchProfileTab('merge');
  runMergePreview();
});
$('#btnMergeApply').addEventListener('click', runMergeApply);
$('#btnMergeCancel').addEventListener('click', resetMergeView);

// ── 深度扫描（M11）───────────────────────────────
$('#btnStartScan').addEventListener('click', runScan);
$('#btnClearScan').addEventListener('click', clearScan);
$('#btnResumeScan').addEventListener('click', runScan);

/**
 * 启动深度扫描。
 *
 * 扫描是后台任务：接口立即返回 job_id，进度走 SSE。
 * 扫完的结果会写成 `source_kind=scan` 的事实，
 * 落进「未保存的草稿」区——和另外两条通道一样，
 * 要人工确认过才写进人物卡。
 */
async function runScan() {
  const cid = state.profileId;
  if (!cid) return;
  const btn = $('#btnStartScan');
  btn.disabled = true;
  btn.textContent = '扫描中…';
  switchProfileTab('extract');
  state.scanStatus = '正在启动…';
  $('#scanHint').textContent = state.scanStatus;
  $('#scanProgress').classList.remove('hidden');
  $('#scanProgress').innerHTML = '';
  state.scanChapterTotal = 0;
  state.scanChapterDone = 0;
  const chapterLine = el('div', 'scan-chapter-progress', '章节进度：等待发现章节…');
  chapterLine.id = 'scanChapterProgress';
  $('#scanProgress').appendChild(chapterLine);

  let job;
  try {
    job = await api(`/api/library/characters/${cid}/scan`, {
      method: 'POST',
      body: {},
    });
  } catch (err) {
    state.scanStatus = '启动失败：' + err.message;
    $('#scanHint').textContent = state.scanStatus;
    btn.disabled = false;
    btn.textContent = '开始深度扫描';
    return;
  }
  state.scanJobId = job.job_id;
  openScanStream(cid, job.job_id);
}

/** 订阅扫描进度 SSE。 */
function openScanStream(cid, jobId) {
  closeScanStream();
  const src = new EventSource(
    `${baseUrl()}/api/library/characters/${cid}/scan/${jobId}/stream?api_key=${encodeURIComponent(apiKey())}`
  );
  state.scanStream = src;
  // SSE 可能丢事件（代理断连 / 页面后台节流）。
  // 定期查一次任务终态，保证进度条不会永远停在「扫描中」。
  state.scanPoll = setInterval(async () => {
    const jobId = state.scanJobId;
    if (!jobId) return;
    try {
      const job = await api(`/api/library/characters/${cid}/scan`);
      if (!job || job.job_id !== jobId) return;  // 不是这一轮的任务
      if (job.status === 'done' || job.status === 'failed') {
        await finishScan(cid, job);
      }
    } catch (_) { /* 查询失败就等下一轮 */ }
  }, 3000);
  src.addEventListener('scan.started', () => {
    state.scanStatus = '扫描进行中…';
    $('#scanHint').textContent = state.scanStatus;
  });
  src.addEventListener('scan.material_started', (e) => {
    const d = JSON.parse(e.data);
    appendScanLine(`开始读取《${d.title || d.material_id}》…`);
  });
  src.addEventListener('scan.chapters_discovered', (e) => {
    const d = JSON.parse(e.data);
    state.scanChapterTotal = d.chapters_total || 0;
    state.scanChapterDone = 0;
    updateScanChapterProgress();
  });
  // 逐章抽取 → 标题归并 → 跨章聚合。
  src.addEventListener('scan.chapter_ok', (e) => {
    const d = JSON.parse(e.data);
    bumpScanChapter(d);
    scheduleScanDigestsRefresh(cid);
    const title = d.chapter_title ? `「${d.chapter_title}」` : '';
    appendScanLine(
      `  第 ${d.chapter_no} 章${title}抽取完成（${d.observations || 0} 条观察）`
    );
  });
  src.addEventListener('scan.chapter_cached', (e) => {
    const d = JSON.parse(e.data);
    bumpScanChapter(d);
    scheduleScanDigestsRefresh(cid);
    appendScanLine(`  第 ${d.chapter_no} 章命中缓存，已跳过`);
  });
  src.addEventListener('scan.chapter_failed', (e) => {
    const d = JSON.parse(e.data);
    bumpScanChapter(d);
    scheduleScanDigestsRefresh(cid);
    appendScanLine(`  第 ${d.chapter_no} 章抽取失败：${d.error || '未知错误'}`);
  });
  src.addEventListener('scan.canonicalized', (e) => {
    const d = JSON.parse(e.data);
    appendScanLine(
      d.cached
        ? '标题归并命中缓存'
        : `标题归并完成（合并 ${d.merged_titles || 0} 组同义标题）`
    );
  });
  src.addEventListener('scan.aggregated', (e) => {
    const d = JSON.parse(e.data);
    const counts = d.dimension_counts || {};
    const dims = Object.keys(counts).length;
    const total = Object.values(counts).reduce((a, b) => a + b, 0);
    appendScanLine(`跨章聚合完成：${total} 条正式事实（${dims} 个维度）`);
  });
  src.addEventListener('scan.book_synopsis', (e) => {
    const d = JSON.parse(e.data);
    appendScanLine(`全书梗概已生成（${d.chars || 0} 字）`);
  });
  // Stage Ⅳ：分章内容汇总起来再总结一次。
  src.addEventListener('scan.profile_synthesized', (e) => {
    const d = JSON.parse(e.data);
    if (d.cached) {
      appendScanLine('人物总纲已生成（命中缓存）');
      return;
    }
    const n = d.throughlines || 0;
    if (d.status === 'done' || d.status === 'partial') {
      appendScanLine(`人物总纲已生成（${n} 条行事主线）`);
    } else if (d.status === 'skipped') {
      appendScanLine('人物总纲：素材不足，跳过（不影响维度结论）');
    } else {
      const err = (d.errors || [])[0] || {};
      appendScanLine(`人物总纲生成失败：${err.error || '未知错误'}`);
    }
  });
  src.addEventListener('scan.finished', async (e) => {
    const d = JSON.parse(e.data);
    if (d.job_id && d.job_id !== state.scanJobId) return;
    await finishScan(cid, { status: 'done', coverage: d.coverage });
  });
  src.addEventListener('scan.failed', async (e) => {
    const d = JSON.parse(e.data);
    if (d.job_id && d.job_id !== state.scanJobId) return;
    await finishScan(cid, { status: 'failed', error: d.error });
  });
  src.onerror = () => { /* 断线后仍可用接口查终态 */ };
}

/** 每章结束后刷新章级档案列表（并发事件防抖，避免几十次请求）。 */
function scheduleScanDigestsRefresh(cid) {
  if (state.scanDigestTimer) clearTimeout(state.scanDigestTimer);
  state.scanDigestTimer = setTimeout(() => {
    state.scanDigestTimer = null;
    loadScanDigests(cid);
  }, 300);
}

/** 更新「已完成 N / 总 M 章」进度行。 */
function updateScanChapterProgress() {
  const node = $('#scanChapterProgress');
  if (!node) return;
  const total = state.scanChapterTotal || 0;
  if (!total) {
    node.textContent = '章节进度：等待发现章节…';
    return;
  }
  const done = Math.min(state.scanChapterDone, total);
  const pct = Math.round((done / total) * 100);
  node.textContent = `章节进度：${done} / ${total} 章（剩余 ${total - done} 章 · ${pct}%）`;
}

/** 收到一章的终态事件后推进计数（并发下以事件里的 index 为准）。 */
function bumpScanChapter(d) {
  if (d && d.total) state.scanChapterTotal = d.total;
  const index = d && d.index ? d.index : state.scanChapterDone + 1;
  state.scanChapterDone = Math.max(state.scanChapterDone, index);
  updateScanChapterProgress();
}

function closeScanStream() {
  if (state.scanDigestTimer) { clearTimeout(state.scanDigestTimer); state.scanDigestTimer = null; }
  if (state.scanPoll) { clearInterval(state.scanPoll); state.scanPoll = null; }
  if (state.scanStream) { state.scanStream.close(); state.scanStream = null; }
}

/** 扫描收尾（SSE 终态与轮询兜底共用）。 */
async function finishScan(cid, job) {
  closeScanStream();
  state.scanJobId = null;
  const failed = job.status === 'failed';
  state.scanStatus = failed
    ? `扫描失败：${job.error || '未知错误'}`
    : '扫描完成';
  $('#scanHint').textContent = state.scanStatus;
  $('#btnStartScan').disabled = false;
  $('#btnStartScan').textContent = failed ? '开始深度扫描' : '重新扫描';
  const next = $('#scanNextStep');
  if (next) next.classList.toggle('hidden', failed);
  const cov = job.coverage || (job.job && job.job.coverage);
  if (cov) renderScanCoverage(cov);
  // 扫完刷新数据，但留在「从书籍中提取」面板提示下一步
  await openProfile(cid);
  switchProfileTab('extract');
}

/** 切换 detail 页的三个工作流 Tab（人物特性 / 提取 / 合并）。 */
/** 「当前人物关系」面板：人物卡上**已经保存**的关系。 */
function renderCurrentRelations(detail) {
  const box = $('#currentRelations');
  if (!box) return;
  box.innerHTML = '';

  const card = detail && detail.card;
  if (!card) {
    box.appendChild(
      el('p', 'placeholder', '还没有发布人物卡——先完成提取并发布，关系才会有「当前」版本。'),
    );
    return;
  }
  const list = card.relationships || [];
  if (!list.length) {
    box.appendChild(
      el(
        'p',
        'x-muted',
        '人物卡上还没有关系。去「③ 从书籍中提取」解析，'
          + '再在「④ 合并到人物卡」里确认写入。',
      ),
    );
    return;
  }

  const titles = {};
  for (const work of detail.relation_works || []) {
    titles[work.material_id] = work.title;
  }
  box.appendChild(el('div', 'cur-rel-count', `已保存 ${list.length} 条关系`));

  for (const rel of list) {
    const item = el('div', 'cur-rel-item');
    const top = el('div', 'cur-rel-top');
    top.appendChild(el('span', 'rel-dot ' + (rel.polarity || 'neutral')));
    top.appendChild(el('span', 'rel-edge-name', rel.target || ''));
    top.appendChild(el('span', 'rel-edge-type', rel.relation || ''));
    if (rel.status && rel.status !== 'active') {
      top.appendChild(
        el(
          'span',
          'rel-status-badge',
          rel.status === 'ended' ? '已结束' : '待确认',
        ),
      );
    }
    item.appendChild(top);

    const meta = [];
    if (rel.material_id) {
      meta.push(
        titles[rel.material_id]
          ? `《${titles[rel.material_id]}》`
          : rel.material_id,
      );
    }
    if (rel.since_chapter) meta.push(`第 ${rel.since_chapter} 章起`);
    if (meta.length) item.appendChild(el('div', 'cur-rel-meta', meta.join(' · ')));

    for (const ev of rel.evidence || []) {
      const quote = el('div', 'fact-evidence');
      quote.appendChild(el('span', 'w-q-text', `「${ev.quote}」`));
      if (ev.source) quote.appendChild(el('span', 'w-q-src', ev.source));
      item.appendChild(quote);
    }

    const history = rel.history || [];
    if (history.length) {
      item.appendChild(el('div', 'flow-substep', '这条关系的变化'));
      for (const h of history) {
        item.appendChild(
          el(
            'div',
            'rel-history-row',
            `第 ${h.chapter_no} 章 · `
              + `${relLabel('relation_change_kinds', h.change_kind)}`
              + (h.summary ? '：' + h.summary : ''),
          ),
        );
      }
    }
    box.appendChild(item);
  }
}

/** 「从书籍中提取」面板：逐章解析出来的关系（合并前）。 */
function renderScanRelations(items) {
  const box = $('#scanRelations');
  if (!box) return;
  box.innerHTML = '';
  const list = items || [];
  box.classList.toggle('hidden', !list.length);
  if (!list.length) return;

  box.appendChild(el('div', 'scan-dim-title', '人物关系（逐章解析）'));
  box.appendChild(
    el(
      'p',
      'side-note',
      '这些关系是从书里逐章解析出来的草稿；'
        + '在「③ 合并到人物卡」确认后，才会并入人物卡的当前关系。',
    ),
  );

  const byBook = {};
  for (const item of list) {
    const book = item.material_title || item.material_id || '';
    (byBook[book] = byBook[book] || []).push(item);
  }
  for (const [book, rows] of Object.entries(byBook)) {
    if (book) box.appendChild(el('div', 'rel-book-title', `《${book}》`));
    for (const item of rows) {
      const row = el('div', 'rel-scan-item');
      const head = el('div', 'rel-scan-head');
      head.appendChild(el('span', 'rel-dot ' + (item.polarity || 'neutral')));
      const pair = item.source && item.source !== item.target
        ? `${item.source} → ${item.target}`
        : (item.target || '');
      head.appendChild(el('span', 'rel-edge-name', pair));
      head.appendChild(
        el(
          'span',
          'rel-edge-type',
          item.label || relLabel('relation_types', item.relation_type),
        ),
      );
      const span = item.until_chapter
        ? `第 ${item.from_chapter}–${item.until_chapter} 章`
        : `第 ${item.from_chapter} 章起`;
      head.appendChild(el('span', 'rel-edge-since', span));
      if (item.status === 'ended') {
        head.appendChild(el('span', 'rel-ended-badge', '已结束'));
      }
      row.appendChild(head);
      if (item.summary) row.appendChild(el('div', 'fact-detail', item.summary));
      for (const ev of item.evidence || []) {
        const quote = el('div', 'fact-evidence');
        quote.appendChild(el('span', 'w-q-text', `「${ev.quote}」`));
        if (ev.source) quote.appendChild(el('span', 'w-q-src', ev.source));
        row.appendChild(quote);
      }
      box.appendChild(row);
    }
  }
}

// ── 人物关系图谱 ────────────────────────────────────
//
// 页面上是「一本书一条时间轴」：拖动滑杆 → 请求 at_chapter 快照，
// 不在前端重放历史。图的布局是**放射**（焦点居中），
// 节点几十个时稳定、可解释、截图可比对。

/** 从后端下发的枚举里取中文名（前端不写死）。 */
function relLabel(kind, key) {
  const list = (state.options && state.options[kind]) || [];
  const hit = list.find((x) => x.key === key);
  return hit ? hit.label : (key || '');
}

function esc(text) {
  return String(text === undefined || text === null ? '' : text).replace(
    /[&<>"']/g,
    (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]),
  );
}

/** 一条关系「第一次建立」的章号。 */
function relFirstChapter(edge) {
  const history = (edge && edge.history) || [];
  const first = history.find((s) => s.change_kind === 'formed') || history[0];
  if (first && first.from_chapter) return first.from_chapter;
  return (edge && edge.state && edge.state.from_chapter) || 0;
}

async function loadRelations() {
  const cid = state.profileId;
  if (!cid) return;
  const hint = $('#relHint');
  if (hint) hint.textContent = '加载中…';
  const q = new URLSearchParams();
  if (state.rel.materialId) q.set('material_id', state.rel.materialId);
  if (state.rel.atChapter) q.set('at_chapter', String(state.rel.atChapter));
  try {
    const res = await api(
      `/api/library/characters/${cid}/relations?${q.toString()}`,
    );
    state.rel.data = res;
    if (res.material_id) state.rel.materialId = res.material_id;
    renderRelations(res);
    if (hint) {
      hint.textContent = (res.edges || []).length
        ? `${res.edges.length} 条关系`
        : '还没有关系数据——先对这本书做深度扫描';
    }
  } catch (err) {
    if (hint) hint.textContent = '加载失败：' + err.message;
  }
}

function renderRelationChapterLabel(res) {
  const label = $('#relChapterLabel');
  if (!label) return;
  const total = (res && res.chapters_total) || 0;
  const at = state.rel.atChapter || total;
  label.textContent = total
    ? `第 ${at} 章 / 共 ${total} 章${at >= total ? '（书末）' : ''}`
    : '（还没有章节数据）';
}

/** 当前时间轴上要显示的关系。
 *
 * 「只看建立」不是筛掉边，而是把每条边**换回它建立时的状态**——
 * 这样拖时间轴看到的是「关系网怎么长出来的」，而不是「现在怎么样了」。
 */
function relVisibleEdges(res) {
  const edges = (res && res.edges) || [];
  if (!state.rel.formedOnly) return edges;
  return edges.map((edge) => {
    const first =
      (edge.history || []).find((s) => s.change_kind === 'formed')
      || (edge.history || [])[0]
      || edge.state;
    return { ...edge, state: { ...edge.state, ...first } };
  });
}

function renderRelations(res) {
  // 书目切换器
  const sel = $('#relWork');
  if (sel) {
    sel.innerHTML = '';
    for (const work of res.works || []) {
      const opt = document.createElement('option');
      opt.value = work.material_id;
      opt.textContent = `${work.title}（${work.edges || 0} 条）`;
      sel.appendChild(opt);
    }
    if (res.material_id) sel.value = res.material_id;
  }

  // 时间轴
  const range = $('#relChapter');
  const total = Math.max(1, res.chapters_total || 1);
  if (range) {
    range.min = 1;
    range.max = total;
    range.value = state.rel.atChapter || total;
    range.disabled = !(res.chapters_total || 0);
  }
  renderRelationChapterLabel(res);

  const edges = relVisibleEdges(res);
  renderRelGraph(res, edges);
  renderRelEdges(res, edges);
  renderRelWeak(res.weak);
}

// ── 关系图的几何与渲染 ─────────────────────────────
//
// 经典网络图的几个要素：曲线边 + 箭头、节点按度数放大、
// 悬停聚焦、拖拽节点、滚轮缩放、空白处拖拽平移、图例。
// 零依赖：全部用 SVG + pointer 事件实现。

const REL_VIEW = { width: 1000, height: 640 };

/** 作品风格：中国古代 / 西式 / 看不出来。
 *
 * 只看「国家 + 角色」这两个已有字段，不猜内容——
 * 猜内容的误判（翻译腔的西方小说）比直接给中性剪影更糟。
 */
function cultureOf(nation, role) {
  const text = `${nation || ''} ${role || ''}`.trim();
  if (!text) return 'neutral';
  if (
    /中国|中土|中原|华夏|汉|唐|宋|元|明|清|北宋|南宋|大明|大清|民国|江湖|武林|道士|侠|和尚|僧|公子|小姐|夫人|将军|朝廷|衙门|镖|客栈/.test(
      text,
    )
  ) {
    return 'cn';
  }
  return 'west';
}

/** 从名字与关系文本里推断性别；推断不出就用 unknown（中性剪影）。 */
function guessGender(name, ...texts) {
  const text = [name, ...texts].filter(Boolean).join(' ');
  if (
    /夫人|太太|小姐|姑娘|女士|婆婆|嫂|姐姐|妹妹|母亲|妻子|公主|贵妃|娘娘|侍女|丫鬟|她/.test(
      text,
    )
  ) {
    return 'female';
  }
  if (
    /先生|公子|大人|老爷|少爷|兄|弟弟|父亲|伯|叔|将军|和尚|僧人|道士|他/.test(
      text,
    )
  ) {
    return 'male';
  }
  return 'unknown';
}

/** 力导向布局：散开、不重叠，连接多的人自然靠近。
 *
 * 旧版是固定放射：人多就挤成一圈、标签互相压。
 * 这里用 Fruchterman-Reingold：
 *   - 所有节点两两排斥（带碰撞半径，避免头像和名字重叠）
 *   - 有关系的节点互相吸引（关系越密越靠近）
 *   - 主人公额外受一点向心力，保持在画面中间附近
 */
function relLayout(nodes, links, width, height) {
  const cx = width / 2;
  const cy = height / 2;
  const others = nodes.filter((n) => n.kind !== 'self');
  const seedRadius = Math.min(width, height) * 0.28;
  const pos = {};

  // 用放射布局做初值：确定性、不会有随机抖动
  for (const node of nodes) {
    if (node.kind === 'self') {
      pos[node.id] = { x: cx, y: cy };
      continue;
    }
    const idx = others.indexOf(node);
    const angle = -Math.PI / 2 + (2 * Math.PI * idx) / Math.max(1, others.length);
    pos[node.id] = {
      x: cx + seedRadius * Math.cos(angle),
      y: cy + seedRadius * Math.sin(angle),
    };
  }
  if (nodes.length <= 1) return pos;

  const index = new Map(nodes.map((n, i) => [n.id, i]));
  const pairs = [];
  for (const link of links) {
    const a = index.get(link.source);
    const b = index.get(link.target);
    if (a == null || b == null || a === b) continue;
    pairs.push([a, b]);
  }

  const radii = nodes.map(relRadius);
  const k = Math.sqrt((width * height) / Math.max(1, nodes.length)) * 0.72;
  const padLeft = 110;
  const padRight = 110;
  const padTop = 72;
  const padBottom = 96;
  let temp = Math.min(width, height) / 6;

  for (let iter = 0; iter < 240; iter += 1) {
    const disp = nodes.map(() => ({ x: 0, y: 0 }));

    // 两两排斥 + 碰撞
    for (let i = 0; i < nodes.length; i += 1) {
      for (let j = i + 1; j < nodes.length; j += 1) {
        const pi = pos[nodes[i].id];
        const pj = pos[nodes[j].id];
        let dx = pi.x - pj.x;
        let dy = pi.y - pj.y;
        let d = Math.hypot(dx, dy);
        if (d < 0.01) {
          dx = 0.01 * (i - j || 1);
          dy = 0.01;
          d = Math.hypot(dx, dy);
        }
        const minD = radii[i] + radii[j] + 56;
        let force = (k * k) / d;
        if (d < minD) force += (minD - d) * 4;
        const fx = (dx / d) * force;
        const fy = (dy / d) * force;
        disp[i].x += fx;
        disp[i].y += fy;
        disp[j].x -= fx;
        disp[j].y -= fy;
      }
    }

    // 关系吸引
    for (const [a, b] of pairs) {
      const pa = pos[nodes[a].id];
      const pb = pos[nodes[b].id];
      const dx = pb.x - pa.x;
      const dy = pb.y - pa.y;
      const d = Math.hypot(dx, dy) || 0.01;
      const force = (d * d) / k;
      const fx = (dx / d) * force;
      const fy = (dy / d) * force;
      disp[a].x += fx;
      disp[a].y += fy;
      disp[b].x -= fx;
      disp[b].y -= fy;
    }

    // 向心 + 位移限幅 + 边界
    for (let i = 0; i < nodes.length; i += 1) {
      const node = nodes[i];
      const p = pos[node.id];
      const pull = node.kind === 'self' ? 0.05 : 0.008;
      disp[i].x += (cx - p.x) * pull;
      disp[i].y += (cy - p.y) * pull;
      const d = Math.hypot(disp[i].x, disp[i].y) || 1;
      const step = Math.min(d, temp);
      p.x += (disp[i].x / d) * step;
      p.y += (disp[i].y / d) * step;
      p.x = Math.min(width - padRight, Math.max(padLeft, p.x));
      p.y = Math.min(height - padBottom, Math.max(padTop, p.y));
    }
    temp *= 0.985;
  }

  // 社区分离：不同「一伙人」的质心互相推开，避免背景圈叠在一起
  const groups = relCommunities(nodes, links);
  if (groups.length > 1) {
    const sep = groups.length === 2 ? 340 : 270;
    for (let round = 0; round < 30; round += 1) {
      const centers = groups.map((group) => {
        const pts = group.members.map((id) => pos[id]).filter(Boolean);
        return {
          x: pts.reduce((sum, p) => sum + p.x, 0) / pts.length,
          y: pts.reduce((sum, p) => sum + p.y, 0) / pts.length,
        };
      });
      for (let a = 0; a < groups.length; a += 1) {
        for (let b = a + 1; b < groups.length; b += 1) {
          const dx = centers[b].x - centers[a].x;
          const dy = centers[b].y - centers[a].y;
          const d = Math.hypot(dx, dy) || 0.01;
          if (d >= sep) continue;
          const shift = (sep - d) / 2;
          const ux = dx / d;
          const uy = dy / d;
          for (const id of groups[a].members) {
            pos[id].x -= ux * shift;
            pos[id].y -= uy * shift;
          }
          for (const id of groups[b].members) {
            pos[id].x += ux * shift;
            pos[id].y += uy * shift;
          }
        }
      }
      for (const node of nodes) {
        pos[node.id].x = Math.min(
          width - padRight,
          Math.max(padLeft, pos[node.id].x),
        );
        pos[node.id].y = Math.min(
          height - padBottom,
          Math.max(padTop, pos[node.id].y),
        );
      }
    }
  }
  return pos;
}

/** 社区发现：贪心最大化模块度，把「一伙人」分到一组。 */
function relCommunities(nodes, links) {
  const n = nodes.length;
  if (n < 3) return [];
  const index = new Map(nodes.map((node, i) => [node.id, i]));
  const weights = Array.from({ length: n }, () => new Array(n).fill(0));
  let totalWeight = 0;
  for (const link of links) {
    const a = index.get(link.source);
    const b = index.get(link.target);
    if (a == null || b == null || a === b) continue;
    if (weights[a][b] === 0) totalWeight += 1;
    weights[a][b] += 1;
    weights[b][a] += 1;
  }
  if (!totalWeight) return [];

  const degree = weights.map((row) => row.reduce((sum, v) => sum + v, 0));
  const members = new Map(nodes.map((_, i) => [i, new Set([i])]));
  const tot = new Map(nodes.map((_, i) => [i, degree[i]]));

  const crossWeight = (a, b) => {
    let sum = 0;
    for (const i of members.get(a)) {
      for (const j of members.get(b)) sum += weights[i][j];
    }
    return sum;
  };

  for (;;) {
    let best = null;
    const keys = [...members.keys()];
    for (let x = 0; x < keys.length; x += 1) {
      for (let y = x + 1; y < keys.length; y += 1) {
        const a = keys[x];
        const b = keys[y];
        const w = crossWeight(a, b);
        if (!w) continue;
        const gain =
          w / totalWeight
          - (tot.get(a) * tot.get(b)) / (2 * totalWeight * totalWeight);
        if (!best || gain > best.gain) best = { a, b, gain };
      }
    }
    if (!best || best.gain <= 0) break;
    for (const node of members.get(best.b)) {
      members.get(best.a).add(node);
    }
    members.delete(best.b);
    tot.set(best.a, tot.get(best.a) + tot.get(best.b));
    tot.delete(best.b);
  }

  const groups = [...members.values()].filter((group) => group.size >= 2);
  if (groups.length <= 1) return [];

  const colors = ['#5b8def', '#3fa46a', '#c58af9', '#e0a23c', '#4db6ac', '#c0504d'];
  return groups.map((group, i) => {
    const list = [...group].map((idx) => nodes[idx]);
    list.sort((a, b) => (b.degree || 0) - (a.degree || 0));
    return {
      members: list.map((node) => node.id),
      label: `${list[0].name} 等 ${list.length} 人`,
      color: colors[i % colors.length],
    };
  });
}

/** 凸包 + 外扩，用来画「这一伙人」的背景圈。 */
function relConvexHull(points) {
  const pts = points
    .slice()
    .sort((a, b) => a.x - b.x || a.y - b.y);
  if (pts.length < 3) return pts;
  const cross = (o, a, b) =>
    (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
  const lower = [];
  for (const p of pts) {
    while (
      lower.length >= 2
      && cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0
    ) {
      lower.pop();
    }
    lower.push(p);
  }
  const upper = [];
  for (let i = pts.length - 1; i >= 0; i -= 1) {
    const p = pts[i];
    while (
      upper.length >= 2
      && cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0
    ) {
      upper.pop();
    }
    upper.push(p);
  }
  lower.pop();
  upper.pop();
  return lower.concat(upper);
}

function relHullPath(members, positions, pad) {
  const points = members.map((id) => positions[id]).filter(Boolean);
  if (points.length < 2) return '';

  // 两个人也能圈：画一个胶囊形，而不是退化成一条线
  if (points.length === 2) {
    const [a, b] = points;
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const len = Math.hypot(dx, dy);
    if (!len) return '';
    const ux = dx / len;
    const uy = dy / len;
    const nx = -uy;
    const ny = ux;
    const ext = pad * 0.6;
    const a2 = { x: a.x - ux * ext, y: a.y - uy * ext };
    const b2 = { x: b.x + ux * ext, y: b.y + uy * ext };
    const corners = [
      { x: a2.x + nx * pad, y: a2.y + ny * pad },
      { x: b2.x + nx * pad, y: b2.y + ny * pad },
      { x: b2.x - nx * pad, y: b2.y - ny * pad },
      { x: a2.x - nx * pad, y: a2.y - ny * pad },
    ];
    return (
      corners
        .map(
          (p, i) =>
            `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)},${p.y.toFixed(1)}`,
        )
        .join(' ') + 'Z'
    );
  }

  const cx = points.reduce((sum, p) => sum + p.x, 0) / points.length;
  const cy = points.reduce((sum, p) => sum + p.y, 0) / points.length;
  const expanded = points.map((p) => {
    const dx = p.x - cx;
    const dy = p.y - cy;
    const d = Math.hypot(dx, dy) || 1;
    return { x: p.x + (dx / d) * pad, y: p.y + (dy / d) * pad };
  });
  const hull = relConvexHull(expanded);
  if (hull.length < 3) return '';
  return (
    hull
      .map((p, i) => `${i === 0 ? 'M' : 'L'}${p.x.toFixed(1)},${p.y.toFixed(1)}`)
      .join(' ') + 'Z'
  );
}

/** 节点半径：本人固定，其余按度数放大。 *//** 节点半径：本人固定，其余按度数放大。 */
function relRadius(node) {
  if (!node) return 16;
  if (node.kind === 'self') return 28;
  return 16 + Math.min(8, (node.degree || 0) * 1.5);
}

/** 把连线端点从节点中心收到圆边上——否则箭头会被节点盖住。 */
function relShorten(a, b, radiusA, radiusB) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  return {
    a: { x: a.x + (dx / len) * radiusA, y: a.y + (dy / len) * radiusA },
    b: { x: b.x - (dx / len) * radiusB, y: b.y - (dy / len) * radiusB },
  };
}

/** 二次贝塞尔：相邻边交替向两侧弯，避免标签重叠。 */
function relBezier(a, b, index) {
  const dx = b.x - a.x;
  const dy = b.y - a.y;
  const len = Math.hypot(dx, dy) || 1;
  const bow = (index % 2 === 0 ? 1 : -1) * Math.min(28, len * 0.12);
  const cx = (a.x + b.x) / 2 + (-dy / len) * bow;
  const cy = (a.y + b.y) / 2 + (dx / len) * bow;
  return {
    d: `M${a.x.toFixed(1)},${a.y.toFixed(1)} Q${cx.toFixed(1)},${cy.toFixed(1)} ${b.x.toFixed(1)},${b.y.toFixed(1)}`,
    lx: 0.25 * a.x + 0.5 * cx + 0.25 * b.x,
    ly: 0.25 * a.y + 0.5 * cy + 0.25 * b.y,
  };
}

/** 图数据 → 节点 / 边模型（节点带度数，边带展示文案）。 */
function relGraphModel(res, edges) {
  const degree = {};
  for (const edge of edges) {
    degree[edge.source] = (degree[edge.source] || 0) + 1;
    degree[edge.target] = (degree[edge.target] || 0) + 1;
  }
  const textsOf = (id) =>
    edges
      .filter((edge) => edge.target === id || edge.source === id)
      .flatMap((edge) => [
        edge.source_name,
        edge.target_name,
        edge.state && edge.state.label,
        edge.state && edge.state.summary,
        edge.state && edge.state.attitude,
        ...((edge.state && edge.state.evidence) || []).map((e) => e.quote),
      ]);
  const nodes = (res.nodes || [])
    .filter(
      (n) =>
        n.kind === 'self'
        || edges.some((e) => e.target === n.id || e.source === n.id),
    )
    .map((n) => ({
      ...n,
      degree: degree[n.id] || 0,
      gender:
        n.kind === 'self'
          ? guessGender(n.name, state.profileRole, state.profileText)
          : guessGender(n.name, ...textsOf(n.id)),
    }));
  const links = edges.map((edge, i) => ({
    source: edge.source,
    target: edge.target,
    label:
      (edge.state && edge.state.label)
      || relLabel('relation_types', edge.state && edge.state.relation_type),
    polarity: (edge.state && edge.state.polarity) || 'neutral',
    ended: !(
      edge.state
      && (edge.state.until_chapter === null || edge.state.until_chapter === undefined)
    ),
    edge,
  }));
  return { nodes, links };
}

/** 生成 SVG 字符串。 */
function relSvg(nodes, links, positions, options = {}) {
  const width = REL_VIEW.width;
  const height = REL_VIEW.height;
  const arrow = options.arrowPrefix || 'relArrow';
  const colors = {
    positive: '#3fa46a',
    neutral: '#9aa4b2',
    negative: '#c0504d',
  };

  const culture = options.culture || 'neutral';
  const silPrefix = options.silPrefix || '';
  let out = `<svg viewBox="0 0 ${width} ${height}" class="rel-svg${options.hasCard ? ' has-card-edges' : ''}" role="img" aria-label="${esc(options.title || '人物关系图')}">`;
  out += '<defs>';
  if (typeof SILHOUETTE_LIBRARY !== 'undefined') {
    out += SILHOUETTE_LIBRARY.symbolDefs(silPrefix);
  }
  for (const [name, color] of Object.entries(colors)) {
    out += `<marker id="${arrow}-${name}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="${color}" /></marker>`;
  }
  out += '</defs><g class="rel-viewport">';

  // 社区背景圈：先把「一伙人」圈出来，再画边和节点
  const communities = options.communities || [];
  for (let gi = 0; gi < communities.length; gi += 1) {
    const group = communities[gi];
    const path = relHullPath(group.members, positions, 24);
    if (!path) continue;
    const points = group.members
      .map((id) => positions[id])
      .filter(Boolean);
    const cx =
      points.reduce((sum, p) => sum + p.x, 0) / points.length;
    const topY = Math.min(...points.map((p) => p.y)) - 38;
    out += `<path class="rel-hull" data-hull="${gi}" d="${path}" style="fill:${group.color};stroke:${group.color}"></path>`;
    out += `<text class="rel-hull-label" data-hull-label="${gi}" x="${cx.toFixed(1)}" y="${topY.toFixed(1)}" text-anchor="middle">${esc(group.label)}</text>`;
  }

  const nodeById = new Map(nodes.map((n) => [n.id, n]));
  links.forEach((link, i) => {
    const a0 = positions[link.source];
    const b0 = positions[link.target];
    if (!a0 || !b0) return;
    const { a, b } = relShorten(
      a0,
      b0,
      relRadius(nodeById.get(link.source)) + 2,
      relRadius(nodeById.get(link.target)) + 5,
    );
    const geo = relBezier(a, b, i);
    out += `<path class="rel-link ${link.polarity}${link.ended ? ' is-ended' : ''}${link.card ? ' is-card' : ''}" data-edge="${i}" data-source="${esc(link.source)}" data-target="${esc(link.target)}" d="${geo.d}" marker-end="url(#${arrow}-${link.polarity})"><title>${esc(link.edge.source_name)} → ${esc(link.edge.target_name)}${link.label ? ' · ' + esc(link.label) : ''}</title></path>`;
    // 关系标签直接写在线上（可由工具栏「关系标签」开关控制）；
    // 太长的标签截断显示，完整文字看悬停 tooltip / 右侧详情。
    if (link.label && options.showLabels !== false) {
      const text = String(link.label);
      const shown = text.length > 10 ? `${text.slice(0, 10)}…` : text;
      out += `<text class="rel-svg-edge" data-edge-label="${i}" x="${geo.lx.toFixed(1)}" y="${(geo.ly - 5).toFixed(1)}" text-anchor="middle">${esc(shown)}</text>`;
    }
  });

  for (const node of nodes) {
    const point = positions[node.id];
    if (!point) continue;
    const radius = relRadius(node);
    out += `<g class="rel-node ${node.kind}" data-node="${esc(node.id)}" transform="translate(${point.x.toFixed(1)},${point.y.toFixed(1)})">`;
    out += `<circle class="rel-avatar-bg" r="${radius.toFixed(1)}"></circle>`;
    if (typeof SILHOUETTE_LIBRARY !== 'undefined') {
      const silhouette = SILHOUETTE_LIBRARY.pick(
        culture,
        node.gender,
        node.kind === 'self',
      );
      out += SILHOUETTE_LIBRARY.use(silhouette, radius * 2, silPrefix);
    }
    out += `<text class="rel-svg-node" y="${(radius + 17).toFixed(1)}" text-anchor="middle">${esc(node.name)}</text>`;
    out += `<title>${esc(node.name)}</title></g>`;
  }

  if (!links.length) {
    out += `<text class="rel-svg-empty" x="${width / 2}" y="${height / 2 + 40}" text-anchor="middle">这一章还没有已建立的关系</text>`;
  }
  out += '</g></svg>';
  return out;
}

/** 节点的位置按「节点集合」缓存：拖过之后切章节不跳回去。 */
function relPositions(nodes, links) {
  const view = state.rel.view;
  const signature = nodes.map((n) => n.id).sort().join('|');
  if (view.signature !== signature) {
    view.signature = signature;
    view.positions = relLayout(
      nodes,
      links,
      REL_VIEW.width,
      REL_VIEW.height,
    );
    view.scale = 1;
    view.tx = 0;
    view.ty = 0;
    view.selected = null;
  }
  return view.positions;
}

function applyRelTransform() {
  const box = $('#relGraph');
  const viewport = box && box.querySelector('.rel-viewport');
  if (!viewport) return;
  const view = state.rel.view;
  viewport.setAttribute(
    'transform',
    `translate(${view.tx.toFixed(1)},${view.ty.toFixed(1)}) scale(${view.scale.toFixed(3)})`,
  );
}

function zoomRelGraph(factor, origin) {
  const view = state.rel.view;
  const next = Math.min(3, Math.max(0.5, view.scale * factor));
  const cx = origin ? origin.x : REL_VIEW.width / 2;
  const cy = origin ? origin.y : REL_VIEW.height / 2;
  view.tx = cx - ((cx - view.tx) / view.scale) * next;
  view.ty = cy - ((cy - view.ty) / view.scale) * next;
  view.scale = next;
  applyRelTransform();
}

/** 交互层：悬停聚焦、点击选中、拖拽节点、拖拽平移。 */
function attachRelGraph(box, links, nodes, positions, communities = []) {
  const svg = box.querySelector('svg');
  if (!svg || typeof svg.createSVGPoint !== 'function') return;

  const nodeEls = new Map();
  for (const node of nodes) {
    nodeEls.set(
      node.id,
      svg.querySelector(`[data-node=${JSON.stringify(node.id)}]`),
    );
  }
  const linkEls = links.map((_, i) => svg.querySelector(`[data-edge="${i}"]`));
  const labelEls = links.map((_, i) =>
    svg.querySelector(`[data-edge-label="${i}"]`),
  );
  const hullEls = communities.map((_, i) =>
    svg.querySelector(`[data-hull="${i}"]`),
  );
  const hullLabelEls = communities.map((_, i) =>
    svg.querySelector(`[data-hull-label="${i}"]`),
  );

  const updateHull = (gi) => {
    const group = communities[gi];
    const path = relHullPath(group.members, positions, 24);
    if (hullEls[gi] && path) hullEls[gi].setAttribute('d', path);
    const label = hullLabelEls[gi];
    if (label) {
      const points = group.members
        .map((id) => positions[id])
        .filter(Boolean);
      if (points.length) {
        const cx = points.reduce((sum, p) => sum + p.x, 0) / points.length;
        const topY = Math.min(...points.map((p) => p.y)) - 38;
        label.setAttribute('x', cx.toFixed(1));
        label.setAttribute('y', topY.toFixed(1));
      }
    }
  };

  // 拖拽结束会补发一次 click——用这个标记把它吞掉，避免误选中边。
  let suppressClick = false;

  const clearFocus = () => {
    svg.classList.remove('has-focus');
    for (const el of svg.querySelectorAll('.is-focus')) {
      el.classList.remove('is-focus');
    }
  };
  const focusNode = (id) => {
    clearFocus();
    svg.classList.add('has-focus');
    for (const [key, el] of nodeEls) {
      if (el) el.classList.toggle('is-focus', key === id);
    }
    links.forEach((link, i) => {
      const el = linkEls[i];
      if (el) {
        el.classList.toggle(
          'is-focus',
          link.source === id || link.target === id,
        );
      }
    });
  };
  const focusLink = (index) => {
    clearFocus();
    svg.classList.add('has-focus');
    const link = links[index];
    for (const id of [link.source, link.target]) {
      const el = nodeEls.get(id);
      if (el) el.classList.add('is-focus');
    }
    if (linkEls[index]) linkEls[index].classList.add('is-focus');
  };
  const selectLink = (index) => {
    state.rel.view.selected = index;
    linkEls.forEach((el, i) => {
      if (el) el.classList.toggle('is-selected', i === index);
    });
    renderRelationDetail(links[index].edge);
  };

  for (const [id, el] of nodeEls) {
    if (!el) continue;
    el.addEventListener('mouseenter', () => focusNode(id));
    el.addEventListener('mouseleave', clearFocus);
    el.addEventListener('click', (ev) => {
      ev.stopPropagation();
      if (suppressClick) return;
      const index = links.findIndex(
        (link) => link.source === id || link.target === id,
      );
      if (index >= 0) selectLink(index);
    });
  }
  linkEls.forEach((el, i) => {
    if (!el) return;
    el.addEventListener('mouseenter', () => focusLink(i));
    el.addEventListener('mouseleave', clearFocus);
    el.addEventListener('click', (ev) => {
      ev.stopPropagation();
      if (suppressClick) return;
      selectLink(i);
    });
  });

  const radiusById = new Map(nodes.map((n) => [n.id, relRadius(n)]));
  const moveNode = (id, x, y) => {
    positions[id] = { x, y };
    const el = nodeEls.get(id);
    if (el) el.setAttribute('transform', `translate(${x.toFixed(1)},${y.toFixed(1)})`);
    links.forEach((link, i) => {
      if (link.source !== id && link.target !== id) return;
      const a0 = positions[link.source];
      const b0 = positions[link.target];
      if (!a0 || !b0) return;
      const { a, b } = relShorten(
        a0,
        b0,
        (radiusById.get(link.source) || 16) + 2,
        (radiusById.get(link.target) || 16) + 5,
      );
      const geo = relBezier(a, b, i);
      if (linkEls[i]) linkEls[i].setAttribute('d', geo.d);
      if (labelEls[i]) {
        labelEls[i].setAttribute('x', geo.lx.toFixed(1));
        labelEls[i].setAttribute('y', (geo.ly - 5).toFixed(1));
      }
    });
    for (let gi = 0; gi < communities.length; gi += 1) {
      if (communities[gi].members.includes(id)) updateHull(gi);
    }
  };

  let mode = null;
  const toViewBox = (ev) => {
    const rect = svg.getBoundingClientRect();
    const kx = REL_VIEW.width / (rect.width || 1);
    const ky = REL_VIEW.height / (rect.height || 1);
    return { kx, ky, rect };
  };

  svg.addEventListener('pointerdown', (ev) => {
    const target = ev.target;
    const nodeEl = target.closest ? target.closest('[data-node]') : null;
    if (nodeEl) {
      const id = nodeEl.getAttribute('data-node');
      const start = positions[id] || { x: 0, y: 0 };
      mode = {
        drag: id,
        start,
        clientX: ev.clientX,
        clientY: ev.clientY,
      };
    } else {
      mode = {
        pan: true,
        clientX: ev.clientX,
        clientY: ev.clientY,
        tx: state.rel.view.tx,
        ty: state.rel.view.ty,
      };
    }
    if (svg.setPointerCapture) svg.setPointerCapture(ev.pointerId);
    ev.preventDefault();
  });

  svg.addEventListener('pointermove', (ev) => {
    if (!mode) return;
    const { kx, ky } = toViewBox(ev);
    if (mode.pan) {
      state.rel.view.tx = mode.tx + (ev.clientX - mode.clientX) * kx;
      state.rel.view.ty = mode.ty + (ev.clientY - mode.clientY) * ky;
      mode.moved = true;
      applyRelTransform();
      return;
    }
    if (!mode.moved
      && Math.abs(ev.clientX - mode.clientX) < 3
      && Math.abs(ev.clientY - mode.clientY) < 3) {
      return;
    }
    mode.moved = true;
    const scale = state.rel.view.scale || 1;
    moveNode(
      mode.drag,
      mode.start.x + ((ev.clientX - mode.clientX) * kx) / scale,
      mode.start.y + ((ev.clientY - mode.clientY) * ky) / scale,
    );
  });

  const stop = (ev) => {
    if (mode && mode.moved) {
      suppressClick = true;
      setTimeout(() => { suppressClick = false; }, 0);
    }
    mode = null;
    if (svg.releasePointerCapture) {
      try { svg.releasePointerCapture(ev.pointerId); } catch (_) { /* noop */ }
    }
  };
  svg.addEventListener('pointerup', stop);
  svg.addEventListener('pointercancel', stop);
}

function renderRelGraph(res, edges) {
  const box = $('#relGraph');
  if (!box) return;
  if (!state.rel.view) {
    state.rel.view = {
      scale: 1, tx: 0, ty: 0, positions: {}, signature: '', selected: null,
    };
  }
  const { nodes, links } = relGraphModel(res, edges);
  const positions = relPositions(nodes, links);
  const communities = relCommunities(nodes, links);
  box.innerHTML = relSvg(nodes, links, positions, {
    title: '人物关系图',
    culture: cultureOf(state.profileNation, state.profileRole),
    silPrefix: 'rel-',
    communities,
    showLabels: state.rel.view.showLabels !== false,
  });
  attachRelGraph(box, links, nodes, positions, communities);
  applyRelTransform();
  renderRelLegend();
}

function renderRelLegend() {
  const box = $('#relLegend');
  if (!box) return;
  box.innerHTML = '';
  for (const item of state.options.relation_polarities || []) {
    const chip = el('span', 'rel-legend-item');
    chip.appendChild(el('span', 'rel-dot ' + item.key));
    chip.appendChild(el('span', '', item.label));
    box.appendChild(chip);
  }
  const ended = el('span', 'rel-legend-item');
  ended.appendChild(el('span', 'rel-legend-dash'));
  ended.appendChild(el('span', '', '已结束'));
  box.appendChild(ended);
  const arrow = el('span', 'rel-legend-item rel-legend-arrow');
  arrow.appendChild(el('span', 'rel-legend-arrow-icon', '→'));
  arrow.appendChild(el('span', '', 'A → B：A 对 B 的关系（有方向）'));
  box.appendChild(arrow);
}

function renderRelEdges(res, edges) {
  const box = $('#relEdges');
  if (!box) return;
  box.innerHTML = '';
  if (!edges.length) {
    box.appendChild(el('p', 'x-muted', '这一章还没有已建立的关系。'));
    return;
  }
  for (const edge of edges) {
    const row = el('button', 'rel-edge');
    row.type = 'button';
    row.appendChild(el('span', 'rel-dot ' + (edge.state.polarity || 'neutral')));
    const pair = edge.source_name && edge.source_name !== edge.target_name
      ? `${edge.source_name} → ${edge.target_name}`
      : edge.target_name;
    row.appendChild(el('span', 'rel-edge-name', pair));
    row.appendChild(
      el(
        'span',
        'rel-edge-type',
        edge.state.label || relLabel('relation_types', edge.state.relation_type),
      ),
    );
    row.appendChild(el('span', 'rel-edge-since', `第 ${relFirstChapter(edge)} 章起`));
    row.addEventListener('click', () => renderRelationDetail(edge));
    box.appendChild(row);
  }
}

function renderRelationDetail(edge) {
  const box = $('#relDetail');
  if (!box) return;
  box.innerHTML = '';
  const st = edge.state || {};
  // 回溯到第 N 章时，只看第 N 章之前发生过的事——
  // 不然边详情会提前剧透后面的关系变化。
  const chapter = state.rel.atChapter || 0;
  const history = (edge.history || []).filter(
    (s) => !chapter || s.from_chapter <= chapter,
  );
  // 「怎么建立的」看的是**第一次**状态，不是最新状态。
  const first = history[0] || st;

  const head = el('div', 'rel-detail-head');
  const title = edge.source_name && edge.source_name !== edge.target_name
    ? `${edge.source_name} → ${edge.target_name}`
    : edge.target_name;
  head.appendChild(el('b', '', title));
  const tags = [relLabel('relation_types', st.relation_type)];
  if (st.label) tags.push(st.label);
  head.appendChild(el('span', 'rel-dim-tags', tags.join(' · ')));
  box.appendChild(head);

  const meta = el('div', 'rel-detail-meta');
  meta.textContent =
    `${edge.material_title || edge.material_id || ''} · 第 ${relFirstChapter(edge)} 章建立`
    + ` · ${relLabel('relation_bases', first.basis)}`
    + ` · ${relLabel('relation_polarities', st.polarity)}`;
  box.appendChild(meta);

  if (first.summary) {
    box.appendChild(el('p', 'rel-detail-summary', '建立：' + first.summary));
  }
  if (st.summary && st.summary !== first.summary) {
    box.appendChild(el('p', 'rel-detail-summary', '现在：' + st.summary));
  }
  if (st.attitude) box.appendChild(el('p', 'side-note', '态度：' + st.attitude));

  for (const ev of st.evidence || []) {
    const quote = el('div', 'fact-evidence');
    quote.appendChild(el('span', 'w-q-text', `「${ev.quote}」`));
    if (ev.source) quote.appendChild(el('span', 'w-q-src', ev.source));
    box.appendChild(quote);
  }

  if (history.length) {
    box.appendChild(el('div', 'flow-substep', '这条关系的变化'));
    for (const state of history) {
      const line = el('div', 'rel-history-row');
      const span = state.until_chapter
        ? `第 ${state.from_chapter}–${state.until_chapter} 章`
        : `第 ${state.from_chapter} 章起`;
      line.appendChild(el('span', 'rel-history-when', span));
      line.appendChild(
        el(
          'span',
          'rel-history-what',
          `${relLabel('relation_change_kinds', state.change_kind)}`
            + (state.summary ? '：' + state.summary : ''),
        ),
      );
      box.appendChild(line);
    }
  }
}

function renderRelWeak(weak) {
  const box = $('#relWeak');
  if (!box) return;
  const list = weak || [];
  box.innerHTML = '';
  box.classList.toggle('hidden', !list.length);
  if (!list.length) return;
  box.appendChild(el('div', 'flow-substep', '复现不足的关系（不画进主图）'));
  for (const item of list) {
    const pair = item.source_name && item.source_name !== item.target_name
      ? `${item.source_name} → ${item.target_name}`
      : item.target_name;
    box.appendChild(
      el('div', 'rel-weak-row', `${pair}：${item.reason || ''}`),
    );
  }
}

async function runRelationRebuild() {
  const cid = state.profileId;
  if (!cid) return;
  const hint = $('#relHint');
  if (hint) hint.textContent = '正在重算关系…';
  try {
    await api(`/api/library/characters/${cid}/relations/rebuild`, {
      method: 'POST',
      body: {},
    });
    await loadRelations();
  } catch (err) {
    if (hint) hint.textContent = '重算失败：' + err.message;
  }
}

function switchProfileTab(name) {
  for (const btn of $$('#profileTabs .ptab')) {
    btn.classList.toggle('active', btn.dataset.ptab === name);
  }
  for (const key of [
    'profile',
    'current-relations',
    'extract',
    'merge',
    'relations',
  ]) {
    const panel = $('#ptab-' + key);
    if (panel) panel.classList.toggle('hidden', key !== name);
  }
  const step = {
    profile: 1,
    'current-relations': 2,
    extract: 3,
    relations: 4,
    merge: 5,
  }[name] || 1;
  setActiveFlowStep(step);
  // 关系图是**按需取**的：不切到这个 Tab 就不请求。
  if (name === 'relations') loadRelations();
}

/** 高亮当前工作流阶段（01 特性 / 02 关系 / 03 提取 / 04 图谱 / 05 合并）。 */
function setActiveFlowStep(step) {
  for (const node of $$('#extractFlow .flow-step')) {
    node.classList.toggle('active', node.dataset.step === String(step));
  }
}

function appendScanLine(text) {
  const box = $('#scanProgress');
  box.classList.remove('hidden');
  box.appendChild(el('div', 'scan-line', text));
  box.scrollTop = box.scrollHeight;
}

/** 渲染覆盖度报告——这是判断结果可不可信的关键。 */
function renderScanCoverage(cov) {
  const box = $('#scanCoverage');
  if (!cov) { box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  box.innerHTML = '';

  const kinds = (state.options && state.options.chapter_observation_kinds) || [];
  const kindLabel = (k) => (kinds.find((x) => x.key === k) || {}).label || k;
  const pct = (a, b) => (b ? Math.round((a / b) * 100) : 0);

  const obsCounts = cov.observation_counts || {};
  const obsTotal = Object.values(obsCounts).reduce((a, b) => a + b, 0);

  const grid = el('div', 'scan-grid');
  const stats = [
    ['场景总数', `${cov.total_scenes || 0}`],
    ['人物出场场景', `${cov.character_scenes || 0}`],
    ['章节覆盖', `${cov.chapters_profiled || 0} / ${cov.chapters_total || 0}`],
    ['章节覆盖率', `${pct(cov.chapters_profiled, cov.chapters_total)}%`],
    ['观察项', `${obsTotal} 条`],
  ];
  if (cov.chapters_cached) stats.push(['命中缓存', `${cov.chapters_cached} 章`]);
  for (const [k, v] of stats) {
    const cell = el('div', 'scan-cell');
    cell.appendChild(el('div', 'scan-k', k));
    cell.appendChild(el('div', 'scan-v', v));
    grid.appendChild(cell);
  }
  box.appendChild(grid);

  if (cov.structure === 'flat') {
    box.appendChild(el('p', 'scan-note', '这份资料没有识别出章节结构，已按整体当作一章处理。'));
  }

  // 各类观察项的产出数
  if (Object.keys(obsCounts).length) {
    const box2 = el('div', 'scan-dims');
    for (const [k, v] of Object.entries(obsCounts)) {
      box2.appendChild(el('span', 'scan-chip', `${kindLabel(k)}：${v}`));
    }
    box.appendChild(box2);
  }

  // 没覆盖到的章节（有章节却没有档案）
  if ((cov.chapters_missed || []).length) {
    box.appendChild(el('p', 'scan-note', `未覆盖章节：${cov.chapters_missed.join('、')}`));
  }

  // 抽取失败 / 没给出故事线的章节
  const failed = cov.failed_chapters || [];
  if (failed.length) {
    const list = failed
      .map((f) => `第${f.chapter_no}章（${f.error || f.kind || ''}）`)
      .join('；');
    box.appendChild(el('p', 'scan-note', `抽取失败的章节：${list}`));
  }

  // 所有章节都没产出的观察种类——不等于「书里没有」，
  // 也可能只是模型没写，必须让用户看见。
  const empty = cov.empty_kinds || [];
  if (empty.length) {
    box.appendChild(el('p', 'scan-note', '所有章节都没有产出这几类观察：'));
    for (const k of empty) {
      box.appendChild(
        el('div', 'scan-weak', `${k.label || kindLabel(k.kind)} —— ${k.error || ''}`)
      );
    }
  }

  // 复现未达门槛的观察项：不丢，单独列出来让人判断
  const weak = cov.weak_observations || [];
  if (weak.length) {
    box.appendChild(
      el('p', 'scan-note', `证据薄弱（未计入正式结论）：${weak.length} 条`)
    );
    for (const w of weak.slice(0, 20)) {
      box.appendChild(
        el('div', 'scan-weak', `${kindLabel(w.kind)} · ${w.title || '(无标题)'} —— ${w.reason || ''}`)
      );
    }
  }

  // 人物总纲（Stage Ⅳ）：失败不影响维度结论，但状态必须可见。
  if (cov.profile_status && cov.profile_status !== 'not_run') {
    const map = {
      done: '人物总纲：已生成',
      partial: '人物总纲：部分生成（有些主线不合格）',
      skipped: '人物总纲：素材不足，已跳过（不影响维度结论）',
      failed: '人物总纲：生成失败（不影响维度结论）',
    };
    const text = map[cov.profile_status];
    if (text) {
      box.appendChild(el('p', 'scan-note', text));
      if (cov.profile_error) {
        box.appendChild(el('div', 'scan-weak', cov.profile_error));
      }
    }
  }
}

/** 拉取最近一次扫描的覆盖度报告。 */
async function loadScanCoverage(cid) {
  try {
    const res = await api(`/api/library/characters/${cid}/scan`);
    if (res && res.coverage) renderScanCoverage(res.coverage);
  } catch (_) { /* 没扫过就没有报告 */ }
  loadScanDigests(cid);
}

/**
 * 拉取章级档案并渲染。
 *
 * 这一层是「按章总结 → 聚合 → 再总结」的第一步，
 * 单独展示出来，是为了让人能核对：
 * 下面的结论对不对，取决于它上游的章级档案对不对。
 */
async function loadScanDigests(cid) {
  const box = $('#scanDigests');
  if (!box) return;
  try {
    const res = await api(`/api/library/characters/${cid}/scan/digests`);
    box.innerHTML = '';
    const profiles = (res && res.profiles) || [];
    if (!profiles.length) {
      box.classList.add('hidden');
      return;
    }
    box.classList.remove('hidden');
    const head = el('div', 'scan-dim-title', `章级档案（${profiles.length} 章）`);
    box.appendChild(head);
    box.appendChild(
      el('p', 'scan-note', '每章的故事脉络，以及从这一章里观察到的语言/思考/行为习惯与三观。跨章聚合后成为下方的人物要素。')
    );
    for (const p of profiles) {
      box.appendChild(renderChapterProfile(p));
    }
    renderTraitSources(profiles);
  } catch (_) { /* 没扫过就没有档案 */ }
}

/** 逐章列出每条特性（观察项）是在哪些章、从什么原文总结出来的。 */
function renderTraitSources(profiles) {
  const box = $('#traitSources');
  if (!box) return;
  box.innerHTML = '';
  const kinds = (state.options && state.options.chapter_observation_kinds) || [];
  const kindLabel = (k) => (kinds.find((x) => x.key === k) || {}).label || k;

  const traits = new Map();
  for (const p of profiles || []) {
    for (const o of p.observations || []) {
      const key = `${o.kind}|${o.title}`;
      if (!traits.has(key)) traits.set(key, { kind: o.kind, title: o.title, rows: [] });
      traits.get(key).rows.push({
        chapter: p.chapter_no,
        detail: o.detail || '',
        quote: o.quote || '',
      });
    }
  }
  if (!traits.size) { box.classList.add('hidden'); return; }
  box.classList.remove('hidden');
  box.appendChild(el('div', 'scan-dim-title', `特性来源（${traits.size} 项）`));
  box.appendChild(el('p', 'scan-note',
    '同一条特性在多章复现后才会进入人物要素；这里列出它每一章的原始依据，可逐条核对。'));
  for (const t of traits.values()) {
    const row = el('div', 'trait-source');
    const head = el('div', 'trait-source-head', `${kindLabel(t.kind)} · ${t.title}`);
    head.appendChild(el('span', 'trait-source-count', `${t.rows.length} 章`));
    row.appendChild(head);
    for (const r of t.rows.slice(0, 10)) {
      const text = `第 ${r.chapter} 章：${r.detail}${r.quote ? `（「${r.quote}」）` : ''}`;
      row.appendChild(el('div', 'trait-source-line', text));
    }
    if (t.rows.length > 10) {
      row.appendChild(el('div', 'trait-source-more', `另有 ${t.rows.length - 10} 章，未展开`));
    }
    box.appendChild(row);
  }
}

/** 渲染一章的档案（章节优先链路）。 */
function renderChapterProfile(p) {
  const item = el('div', 'scan-digest');
  const h = el('div', 'scan-digest-head');
  h.textContent = `第 ${p.chapter_no} 章${p.chapter_title ? '　' + p.chapter_title : ''}`;
  // 统计徽标：观察项数 / 引文覆盖——章级总结是否合格一眼可判
  const obs = p.observations || [];
  const quoted = obs.filter((o) => o.quote).length;
  if (obs.length) {
    const badge = el('span', 'scan-chapter-badge');
    badge.textContent = `观察 ${obs.length} · 引文 ${quoted}/${obs.length}`;
    h.appendChild(badge);
  }
  item.appendChild(h);
  if (p.story_line) {
    item.appendChild(el('div', 'scan-digest-story', p.story_line));
  }
  if (p.turning_point) {
    const r = el('div', 'scan-digest-row');
    r.appendChild(el('b', null, '落点：'));
    r.appendChild(document.createTextNode(p.turning_point));
    item.appendChild(r);
  }
  // 观察种类（顺序 + 中文名）**由后端下发**——
  // 前端写死就等于绕过接口，后端加一种观察前端就会漏一种。
  const kinds = (state.options && state.options.chapter_observation_kinds) || [];
  const kindOrder = kinds.map((k) => k.key);
  const kindLabel = (k) => (kinds.find((x) => x.key === k) || {}).label || k;
  const byKind = {};
  for (const o of p.observations || []) {
    (byKind[o.kind] = byKind[o.kind] || []).push(o);
  }
  // 后端没给顺序时，退回「后端返回的顺序」，不自己编一个。
  // ⚠ 后端清单里**未登记**的维度也不能丢——
  // 早期写法只遍历后端清单，后端将来新增第 7 种观察时，
  // 它的观察项会在 UI 里静默消失。未登记的维度追加在后面，
  // 标签退回原始 key（看得见，才能发现该补登记）。
  const extra = Object.keys(byKind).filter((k) => !kindOrder.includes(k));
  const order = [...kindOrder, ...extra];
  for (const k of order) {
    const rows = byKind[k] || [];
    if (!rows.length) continue;
    const r = el('div', 'scan-digest-row');
    r.appendChild(el('b', null, `${kindLabel(k)}：`));
    const txt = rows
      .map((o) => `${o.title}${o.quote ? `（「${o.quote}」）` : ''}${o.strength === 'uncertain' ? '〔归属未确证〕' : ''}`)
      .join('；');
    r.appendChild(document.createTextNode(txt));
    item.appendChild(r);
  }
  return item;
}

/** 清空扫描结果（只清 scan 通道）。 */
async function clearScan() {
  const cid = state.profileId;
  if (!cid) return;
  try {
    await api(`/api/library/characters/${cid}/scan`, { method: 'DELETE' });
    $('#scanCoverage').classList.add('hidden');
    $('#scanCoverage').innerHTML = '';
    $('#scanProgress').classList.add('hidden');
    $('#scanProgress').innerHTML = '';
    closeScanStream();
    state.scanJobId = null;
    state.scanChapterTotal = 0;
    state.scanChapterDone = 0;
    const next = $('#scanNextStep');
    if (next) next.classList.add('hidden');
    state.scanStatus = '已清空';
    $('#scanHint').textContent = state.scanStatus;
    $('#btnStartScan').disabled = false;
    $('#btnStartScan').textContent = '开始深度扫描';
    await openProfile(cid);
  } catch (err) {
    $('#scanHint').textContent = '清空失败：' + err.message;
  }
}

$('#btnUseInStory').addEventListener('click', () => {
  if (!state.profileId) return;
  // 勾选到故事向导第 1 步，并跳过去
  state.storyChars = [...new Set([...state.storyChars, state.profileId])];
  $$('#storyChars input[type=checkbox]').forEach((cb) => {
    cb.checked = state.storyChars.includes(cb.value);
  });
  syncStep1();
  document.querySelector('.tab[data-tab="story"]').click();
  gotoStep(1);
});

// ══════════ 资料库 Tab：上传书籍 / 列表 / 详情 ══════════
const MAT_VIEWS = ['matListView', 'matUploadView', 'matDetailView'];

/** 切换资料库 Tab 的视图。 */
function showMaterialView(view) {
  for (const id of MAT_VIEWS) {
    $('#' + id).classList.toggle('hidden', id !== view);
  }
}

/** 视图 1：资料列表（精简）。 */
function renderMaterialList() {
  const box = $('#matList');
  const q = ($('#matSearch')?.value || '').trim().toLowerCase();
  const rows = state.materials.filter((m) => {
    if (!q) return true;
    return [m.title, m.author, m.category_label].filter(Boolean)
      .join(' ').toLowerCase().includes(q);
  });

  box.innerHTML = '';
  if (!rows.length) {
    box.appendChild(el('p', 'placeholder',
      state.materials.length ? '没有匹配的资料。' : '资料库为空。点「+ 上传资料」上传一本书。'));
    return;
  }

  for (const m of rows) {
    const row = el('div', 'lib-row');
    row.appendChild(el('div', 'lib-main', m.title));
    const meta = el('div', 'lib-meta');
    meta.appendChild(el('span', 'chip', m.category_label));
    if (m.author) meta.appendChild(el('span', 'chip', m.author));
    meta.appendChild(el('span', 'chip', `${m.word_count} 字`));
    meta.appendChild(el('span', 'chip', `${m.chunk_count} 分块`));
    if (m.file_name) meta.appendChild(el('span', 'chip', m.file_name));
    row.appendChild(meta);

    const actions = el('div', 'lib-actions');
    const view = el('button', 'secondary small', '详情');
    view.addEventListener('click', () => openMaterialDetail(m.material_id));
    actions.appendChild(view);
    const del = el('button', 'danger small', '删除');
    del.addEventListener('click', () => deleteMaterial(m.material_id));
    actions.appendChild(del);
    row.appendChild(actions);

    box.appendChild(row);
  }
}

/** 加载资料列表。 */
async function loadMaterials() {
  try {
    state.materials = await api('/api/materials');
  } catch (err) {
    state.materials = [];
    $('#matList').innerHTML = '';
    $('#matList').appendChild(el('div', 'meta', '加载失败：' + err.message));
    return;
  }
  renderMaterialList();
  // 资料库变了，「从资料库提取」的可用状态和资料选择器都得跟着变
  renderLibDocPicker();
  refreshLibExtractState();
}

/** 视图 2：上传资料。 */
function openUploadView() {
  $('#mTitle').value = '';
  $('#mAuthor').value = '';
  $('#mYear').value = '';
  $('#mContent').value = '';
  $('#mFile').value = '';
  $('#mFileInfo').textContent = '';
  $('#uploadHint').textContent = '';
  showMaterialView('matUploadView');
}

/** 所有可选人物（已发布的人物卡 + 人物库里的草稿条目）。 */
function allCharacters() {
  const all = [...state.characters, ...state.library];
  const seen = new Set();
  return all.filter((c) => {
    const id = c.character_id;
    if (!id || seen.has(id)) return false;
    seen.add(id);
    return true;
  });
}

/** 人物名 / 别名 / ID → character_id（模糊匹配也认）。 */
function findCharacterId(text) {
  const q = (text || '').trim();
  if (!q) return null;
  const all = allCharacters();
  for (const c of all) {
    if (c.character_id === q || c.name === q) return c.character_id;
    if ((c.aliases || []).includes(q)) return c.character_id;
  }
  for (const c of all) {
    if (c.name && c.name.includes(q)) return c.character_id;
    if ((c.aliases || []).some((a) => a && a.includes(q))) return c.character_id;
  }
  return null;
}

/** 文件选择后显示基本信息。 */
$('#mFile').addEventListener('change', () => {
  const f = $('#mFile').files[0];
  $('#mFileInfo').textContent = f
    ? `已选择：${f.name}（${(f.size / 1024).toFixed(1)} KB）`
    : '';
  if (f && !$('#mTitle').value.trim()) {
    $('#mTitle').value = f.name.replace(/\.[^.]+$/, '');
  }
});

/** 上传资料。 */
async function doUpload() {
  const title = $('#mTitle').value.trim();
  const content = $('#mContent').value;
  const file = $('#mFile').files[0];
  const hint = $('#uploadHint');

  if (!title) { hint.textContent = '标题不能为空'; return; }
  if (!content && !file) { hint.textContent = '需要正文或文件'; return; }

  hint.textContent = '上传中…（大文件解析需要一点时间）';
  try {
    const body = {
      title,
      content,
      author: $('#mAuthor').value.trim() || null,
      category: $('#mCategory').value,
      year: $('#mYear').value.trim() || null,
    };

    if (file) {
      // 文件走 Base64，避免 multipart 依赖
      const buf = await file.arrayBuffer();
      let bin = '';
      const bytes = new Uint8Array(buf);
      for (let i = 0; i < bytes.length; i += 0x8000) {
        bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
      }
      body.content_base64 = btoa(bin);
      body.file_name = file.name;
      body.content = '';
    }

    const row = await api('/api/materials', { method: 'POST', body });
    hint.textContent = `已入库：《${row.title}》，${row.word_count} 字，切出 ${row.chunk_count} 个检索片段`;
    await loadMaterials();
    showMaterialView('matListView');
  } catch (err) {
    hint.textContent = '上传失败：' + err.message;
  }
}

/** 视图 3：资料详情。 */
async function openMaterialDetail(materialId) {
  showMaterialView('matDetailView');
  const box = $('#matDetailBody');
  box.innerHTML = '';
  box.appendChild(el('p', 'placeholder', '加载中…'));
  try {
    const d = await api(`/api/materials/${materialId}`);
    state.materialDetail = d;
    box.innerHTML = '';

    const head = el('div', 'extract-head');
    const left = el('div');
    left.appendChild(el('h2', null, d.title));
    const meta = el('div', 'lib-meta');
    meta.appendChild(el('span', 'chip', d.category_label));
    if (d.author) meta.appendChild(el('span', 'chip', d.author));
    if (d.year) meta.appendChild(el('span', 'chip', d.year));
    meta.appendChild(el('span', 'chip', `${d.word_count} 字`));
    meta.appendChild(el('span', 'chip', `${d.chunk_count} 分块`));
    if (d.file_name) meta.appendChild(el('span', 'chip', d.file_name));
    left.appendChild(meta);
    head.appendChild(left);
    const acts = el('div', 'head-actions');
    const del = el('button', 'danger small', '删除资料');
    del.addEventListener('click', () => deleteMaterial(d.material_id));
    acts.appendChild(del);
    head.appendChild(acts);
    box.appendChild(head);

    // 关联人物
    const linkBlock = el('div', 'form-block');
    linkBlock.appendChild(el('h4', null, '关联人物'));
    const links = el('div', 'lib-meta');
    if (!d.character_ids.length) {
      links.appendChild(el('span', 'chip', '（未关联任何人物）'));
    } else {
      for (const cid of d.character_ids) {
        const chip = el('span', 'chip', cid);
        const x = el('button', 'chip-x', '×');
        x.addEventListener('click', async () => {
          try {
            await api(`/api/materials/${d.material_id}/characters/${cid}`, { method: 'DELETE' });
            await loadMaterials();
            await openMaterialDetail(d.material_id);
          } catch (err) {
            alert('解除关联失败：' + err.message);
          }
        });
        chip.appendChild(x);
        links.appendChild(chip);
      }
    }
    linkBlock.appendChild(links);

    // 关联人物：输入名字或 ID（不用多选框）
    const addInput = el('input', 'form-input');
    addInput.type = 'text';
    addInput.placeholder = '输入人物名或 ID，回车添加';
    addInput.spellcheck = false;
    const addList = el('datalist');
    addList.id = 'mCharOptions';
    const seen = new Set(d.character_ids);
    for (const c of allCharacters()) {
      if (seen.has(c.character_id)) continue;
      const opt = el('option');
      opt.value = c.character_id;
      opt.label = c.name;
      addList.appendChild(opt);
    }
    linkBlock.appendChild(addInput);
    linkBlock.appendChild(addList);
    const addBtn = el('button', 'secondary small', '关联人物');
    const doLink = async () => {
      const text = addInput.value.trim();
      if (!text) { alert('请输入人物名或 ID'); return; }
      const cid = findCharacterId(text);
      if (!cid) { alert(`找不到人物：${text}`); return; }
      try {
        await api(`/api/materials/${d.material_id}/characters`, {
          method: 'POST', body: { character_id: cid },
        });
        await loadMaterials();
        await openMaterialDetail(d.material_id);
      } catch (err) {
        alert('关联失败：' + err.message);
      }
    };
    addBtn.addEventListener('click', doLink);
    addInput.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); doLink(); }
    });
    linkBlock.appendChild(addBtn);
    box.appendChild(linkBlock);

    // 总体故事流程（每本书一份，已保存到数据库）
    const flow = d.story_flow || {};
    const flowBlock = el('div', 'form-block');
    flowBlock.appendChild(el('h4', null, '总体故事流程'));
    if (flow.synopsis) {
      flowBlock.appendChild(el('p', 'story-flow-synopsis', flow.synopsis));
    }
    const keyPoints = flow.key_points || [];
    if (keyPoints.length) {
      const ol = el('ol', 'story-flow-steps');
      for (const point of keyPoints) ol.appendChild(el('li', '', point));
      flowBlock.appendChild(ol);
    }
    if (!flow.synopsis && !keyPoints.length) {
      flowBlock.appendChild(el('p', 'x-muted', '完成深度扫描后生成全书故事流程。'));
    }
    box.appendChild(flowBlock);

    // 分章节故事摘要（每本书一份，已保存到数据库）
    const chapters = d.story_chapters || [];
    const storyBlock = el('div', 'form-block');
    storyBlock.appendChild(el('h4', null, `分章节故事摘要（${chapters.length}）`));
    if (!chapters.length) {
      storyBlock.appendChild(el('p', 'x-muted', '完成深度扫描后生成逐章故事摘要。'));
    }
    for (const ch of chapters) {
      const item = el('div', 'story-chapter');
      const head = el('div', 'story-chapter-head');
      head.appendChild(el('span', 'story-chapter-no', `第 ${ch.chapter_no} 章`));
      if (ch.chapter_title) {
        head.appendChild(el('span', 'story-chapter-title', ch.chapter_title));
      }
      item.appendChild(head);
      if (ch.summary) item.appendChild(el('div', 'story-chapter-summary', ch.summary));
      if (ch.turning_point) {
        item.appendChild(el('div', 'story-chapter-turn', `落点：${ch.turning_point}`));
      }
      storyBlock.appendChild(item);
    }
    box.appendChild(storyBlock);

    // 正文预览
    const prev = el('div', 'form-block');
    prev.appendChild(el('h4', null, '正文预览'));
    prev.appendChild(el('pre', 'mat-preview', d.preview || '（无正文）'));
    box.appendChild(prev);

    // 分块
    const chunkBlock = el('div', 'form-block');
    chunkBlock.appendChild(el('h4', null, `检索片段（${d.chunks.length}）`));
    for (const c of d.chunks) {
      const item = el('div', 'chunk-item');
      item.appendChild(el('div', 'chunk-no', `#${c.ordinal + 1}`));
      item.appendChild(el('div', 'chunk-text', c.text));
      chunkBlock.appendChild(item);
    }
    box.appendChild(chunkBlock);
  } catch (err) {
    box.innerHTML = '';
    box.appendChild(el('div', 'meta', '加载失败：' + err.message));
  }
}

/** 删除资料。 */
async function deleteMaterial(materialId) {
  if (!confirm('删除这份资料？分块、关联与抽取事实会一并清除，且不可恢复。')) return;
  try {
    await api(`/api/materials/${materialId}`, { method: 'DELETE' });
    await loadMaterials();
    showMaterialView('matListView');
  } catch (err) {
    alert('删除失败：' + err.message);
  }
}

// ── 资料库事件绑定 ────────────────────────────────────
$('#btnUploadMaterial').addEventListener('click', openUploadView);
$('#btnBackFromUpload').addEventListener('click', () => showMaterialView('matListView'));
$('#btnBackFromDetail').addEventListener('click', () => showMaterialView('matListView'));
$('#matSearch').addEventListener('input', renderMaterialList);
$('#btnDoUpload').addEventListener('click', doUpload);

// ── 审核台 ────────────────────────────────────────────
/** 审核台：待审队列 + 详情 + 决策（通过 / 驳回 / 只留意见）。 */

async function loadReviewQueue() {
  const box = $('#reviewQueue');
  if (!box) return;
  try {
    state.reviewQueue = await api('/api/review/queue');
  } catch (err) {
    state.reviewQueue = [];
    box.innerHTML = '';
    box.appendChild(el('p', 'placeholder', '加载失败：' + err.message));
    return;
  }
  renderReviewQueue();
}

function renderReviewQueue() {
  const box = $('#reviewQueue');
  box.innerHTML = '';
  if (!state.reviewQueue.length) {
    box.appendChild(el('p', 'placeholder', '没有待审项。发起一次蒸馏就会出现在这里。'));
    return;
  }
  for (const item of state.reviewQueue) {
    const row = el('div', 'review-item' + (item.instance_id === state.reviewId ? ' active' : ''));
    const head = el('div', 'review-item-head');
    head.appendChild(el('span', 'review-item-name', item.character_name || '（未命名）'));
    head.appendChild(el('span', 'badge review-stage', item.stage || ''));
    row.appendChild(head);
    row.appendChild(el('div', 'review-item-sub', `${item.work || '—'} · 证据覆盖 ${pct(item.evidence_coverage)}`));
    if (item.comments) row.appendChild(el('div', 'review-item-sub', `已有 ${item.comments} 条审核意见`));
    row.addEventListener('click', () => openReviewDetail(item.instance_id));
    box.appendChild(row);
  }
}

function pct(v) {
  return `${Math.round((v || 0) * 100)}%`;
}

async function openReviewDetail(instanceId) {
  state.reviewId = instanceId;
  renderReviewQueue();
  const box = $('#reviewDetail');
  box.innerHTML = '<p class="placeholder">加载中…</p>';
  let d;
  try {
    d = await api(`/api/review/${instanceId}`);
  } catch (err) {
    box.innerHTML = '';
    box.appendChild(el('p', 'placeholder', '加载失败：' + err.message));
    return;
  }
  renderReviewDetail(d);
}

/** 审核详情：卡面要点 + 评测 + 意见 + 操作区。 */
function renderReviewDetail(d) {
  const box = $('#reviewDetail');
  box.innerHTML = '';
  const card = d.card || {};
  const meta = card.meta || {};

  box.appendChild(el('h2', 'p-title', meta.name || d.character_name || '（待审人物）'));
  const bits = [d.work, d.stage];
  if (meta.author) bits.push(meta.author);
  bits.push(`证据覆盖 ${pct(d.evidence_coverage)}`);
  box.appendChild(el('div', 'p-sub', bits.filter(Boolean).join(' · ')));

  const section = (title, render) => {
    const s = el('div', 'p-section');
    s.appendChild(el('h4', '', title));
    render(s);
    box.appendChild(s);
  };
  const list = (s, items) => {
    if (!items || !items.length) return;
    const ul = el('ul', 'rv-list');
    for (const it of items) ul.appendChild(el('li', '', it));
    s.appendChild(ul);
  };

  section('性格总纲', (s) => {
    s.appendChild(el('p', 'rv-text', (card.profile && card.profile.overview) || '（未记录）'));
  });

  section('性格与证据', (s) => {
    s.appendChild(el('p', 'rv-text', (card.core_traits && card.core_traits.summary) || '（未记录）'));
    const traits = (card.core_traits && card.core_traits.traits) || [];
    for (const t of traits) {
      const item = el('div', 'rv-trait');
      item.appendChild(el('div', 'rv-trait-name', `${t.name || ''}　强度 ${t.intensity ?? '—'}`));
      for (const ev of (t.evidence || [])) {
        item.appendChild(el('div', 'rv-quote', `「${ev.quote}」——${ev.source || ''}`));
      }
      s.appendChild(item);
    }
  });

  section('思维与知识边界', (s) => {
    s.appendChild(el('p', 'rv-text', (card.intellect && card.intellect.reasoning_style) || '（未记录）'));
    list(s, (card.knowledge && card.knowledge.notable_ignorance) || []);
  });

  section('口头禅与硬约束', (s) => {
    list(s, (card.expression_style && card.expression_style.catchphrases) || []);
    list(s, card.hard_constraints || []);
  });

  if (d.report) {
    section('回测报告', (s) => {
      s.appendChild(el('p', 'rv-text', d.report.summary || ''));
      list(s, d.report.notes || []);
      if ((d.report.unknown_dimensions || []).length) {
        s.appendChild(el('p', 'rv-text', '薄弱维度：' + d.report.unknown_dimensions.join('、')));
      }
    });
  }

  section('审核意见', (s) => {
    if (!(d.comments || []).length) {
      s.appendChild(el('p', 'rv-text', '还没有人批过。'));
    }
    for (const c of (d.comments || [])) {
      const item = el('div', 'rv-comment');
      item.appendChild(el('div', 'rv-comment-head',
        `${c.reviewer || '审核员'} · ${c.approved ? '通过' : '意见/驳回'} · ${c.dimension || 'overall'}`));
      item.appendChild(el('div', 'rv-text', c.comment || ''));
      s.appendChild(item);
    }
  });

  // ── 操作区 ──
  const ops = el('div', 'form-block rv-ops');
  ops.appendChild(el('h4', '', '审核决策'));
  const reviewer = el('input');
  reviewer.id = 'rvReviewer';
  reviewer.value = '审核员';
  const comment = el('textarea');
  comment.id = 'rvComment';
  comment.rows = 2;
  comment.placeholder = '意见（可选）';
  const rlabel = el('label', 'field', '审核人');
  rlabel.appendChild(reviewer);
  const clabel = el('label', 'field', '意见');
  clabel.appendChild(comment);
  ops.appendChild(rlabel);
  ops.appendChild(clabel);

  const row = el('div', 'btn-row');
  const approve = el('button', 'primary', '通过');
  approve.addEventListener('click', () => decideReview('approve'));
  const reject = el('button', 'secondary', '驳回');
  reject.addEventListener('click', () => decideReview('reject'));
  const note = el('button', 'secondary', '仅留意见');
  note.addEventListener('click', () => decideReview('comment'));
  row.appendChild(approve);
  row.appendChild(reject);
  row.appendChild(note);
  ops.appendChild(row);
  const hint = el('span', 'hint', '');
  hint.id = 'rvHint';
  ops.appendChild(hint);
  box.appendChild(ops);
}

/** 审核决策：把结果写回队列与详情。 */
async function decideReview(action) {
  if (!state.reviewId) return;
  const body = {
    reviewer: ($('#rvReviewer')?.value || '审核员').trim(),
    comment: ($('#rvComment')?.value || '').trim(),
    dimension: 'overall',
  };
  const hint = $('#rvHint');
  try {
    const res = await api(`/api/review/${state.reviewId}/${action}`, { method: 'POST', body });
    if (action === 'approve' && res.status === 'paused') {
      hint.textContent = `已通过审核，但回测未达标（停在「${res.stage}」），再判一次即可发布。`;
    } else if (action === 'approve') {
      hint.textContent = '已通过并发布为人物卡。';
    } else if (action === 'reject') {
      hint.textContent = '已驳回：不会发布。';
    } else {
      hint.textContent = '意见已记录。';
    }
    await loadReviewQueue();
    await openReviewDetail(state.reviewId);
  } catch (err) {
    if (hint) hint.textContent = '操作失败：' + err.message;
  }
}

/** 发起一次待人工审核的蒸馏。 */
async function startReview() {
  const hint = $('#rvStartHint');
  const work = ($('#rvWork').value || '').trim();
  const character = ($('#rvCharacter').value || '').trim();
  if (!work || !character) {
    hint.textContent = '作品名与人物名都要填。';
    return;
  }
  hint.textContent = '蒸馏中…（离线 Mock 很快；真实模型是推理型，人物卡蒸馏可能需要几分钟）';
  try {
    const res = await api('/api/review/start', {
      method: 'POST',
      body: { work, character_name: character, text: ($('#rvText').value || '').trim() },
    });
    hint.textContent = `已进入待审队列（${res.instance_id}）。`;
    await loadReviewQueue();
    if (res.instance_id) await openReviewDetail(res.instance_id);
  } catch (err) {
    hint.textContent = '发起失败：' + err.message;
  }
}

$('#btnReviewRefresh').addEventListener('click', loadReviewQueue);
$('#btnReviewStart').addEventListener('click', startReview);

// ── 启动 ────────────────────────────────────────────
(async function init() {
  // Electron 下主进程已注入连接信息，隐藏 API Key 输入框
  if (HOST_CONFIG.inElectron) {
    $('#keyField').style.display = 'none';
    document.body.classList.add('electron');
  }

  try {
    const health = await api('/api/health');
    $('#modelBadge').textContent = `模型 ${health.model} · ${health.characters} 张人物卡`;
  } catch (_) {
    $('#modelBadge').textContent = '后端未就绪';
  }

  try {
    state.characters = await api('/api/characters');
    renderCharLists();
  } catch (err) {
    $('#charList').innerHTML = '';
    $('#charList').appendChild(el('div', 'meta', '加载失败：' + err.message));
  }

  // 选项先到位——后面渲染各类选择器都要用
  try {
    state.options = await api('/api/options');
  } catch (err) {
    state.options = {};
    console.warn('拉取后端选项失败：' + err.message);
  }
  renderOptions();

  await loadLibrary();
  await loadMaterials();

  try {
    state.scenarios = await api('/api/scenarios');
  } catch (err) {
    state.scenarios = [];
  }
  syncStep1();

  connectEvents();
})();
