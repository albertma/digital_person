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
  addCharacterId: null,// 「添加人物」页正在编辑的人物
  libExtractCharacterId: null, // 「从资料库提取」当前针对的人物
  libExtractName: '',  // 同上，名字（面板标题用）
  libExtractDraft: {}, // 抽取结果草稿（可编辑，未保存）
  scanStream: null,   // EventSource（深度扫描进度）
  scanJobId: null,    // 当前扫描任务 id
  scanStatus: '',     // 扫描状态提示（重渲染后要恢复，不然会被清空）
  reviewQueue: [],    // 审核台待审队列
  reviewId: null,     // 当前查看的待审实例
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
  showCardsView('profileStep');
  const box = $('#profileBody');
  box.innerHTML = '<p class="placeholder">加载中…</p>';

  let detail;
  try {
    detail = await api(`/api/library/characters/${characterId}`);
  } catch (err) {
    box.innerHTML = '';
    box.appendChild(el('p', 'placeholder', '加载失败：' + err.message));
    return;
  }
  state.libraryDetail = detail;

  const entry = detail.entry || {};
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
          for (const e of it.evidence || []) {
            const q = el('div', 'fact-evidence');
            q.appendChild(el('span', 'w-q-text', `「${e.quote}」`));
            if (e.source) q.appendChild(el('span', 'w-q-src', e.source));
            row.appendChild(q);
          }
          gi.appendChild(row);
        }
        grid.appendChild(gi);
      }
      s.appendChild(grid);
      box.appendChild(s);
    }

    section('长处', (s) => tags(s, intel.cognitive_strengths, 'ok'));
    section('短处', (s) => tags(s, intel.cognitive_biases, 'warn'));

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
  if (preview) {
    preview.innerHTML = '';
    preview.classList.add('hidden');
  }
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
  try {
    const res = await api(`/api/library/characters/${cid}/merge-preview`, {
      method: 'POST',
      body: {},
    });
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

/** 渲染「修改前 / 修改后」对比。 */
function renderMergePreview(res) {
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
$('#btnMergeApply').addEventListener('click', runMergeApply);
$('#btnMergeCancel').addEventListener('click', resetMergeView);

// ── 深度扫描（M11）───────────────────────────────
$('#btnStartScan').addEventListener('click', runScan);
$('#btnClearScan').addEventListener('click', clearScan);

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
  state.scanStatus = '正在启动…';
  $('#scanHint').textContent = state.scanStatus;
  $('#scanProgress').classList.remove('hidden');
  $('#scanProgress').innerHTML = '';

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
  src.addEventListener('scan.started', () => {
    state.scanStatus = '扫描进行中…';
    $('#scanHint').textContent = state.scanStatus;
  });
  src.addEventListener('scan.material_started', (e) => {
    const d = JSON.parse(e.data);
    appendScanLine(`开始读取《${d.title || d.material_id}》…`);
  });
  // 逐章抽取 → 标题归并 → 跨章聚合。
  src.addEventListener('scan.chapter_ok', (e) => {
    const d = JSON.parse(e.data);
    const title = d.chapter_title ? `「${d.chapter_title}」` : '';
    appendScanLine(
      `  第 ${d.chapter_no} 章${title}抽取完成（${d.observations || 0} 条观察）`
    );
  });
  src.addEventListener('scan.chapter_cached', (e) => {
    const d = JSON.parse(e.data);
    appendScanLine(`  第 ${d.chapter_no} 章命中缓存，已跳过`);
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
    closeScanStream();
    state.scanStatus = '扫描完成';
    $('#scanHint').textContent = state.scanStatus;
    $('#btnStartScan').disabled = false;
    $('#btnStartScan').textContent = '重新扫描';
    renderScanCoverage(d.coverage || (d.job && d.job.coverage));
    // 扫完刷新人物档案，把新的草稿显示出来
    await openProfile(cid);
  });
  src.addEventListener('scan.failed', (e) => {
    const d = JSON.parse(e.data);
    closeScanStream();
    state.scanStatus = '扫描失败：' + (d.error || '未知错误');
    $('#scanHint').textContent = state.scanStatus;
    $('#btnStartScan').disabled = false;
    $('#btnStartScan').textContent = '开始深度扫描';
  });
  src.onerror = () => { /* 断线后仍可用接口查终态 */ };
}

function closeScanStream() {
  if (state.scanStream) { state.scanStream.close(); state.scanStream = null; }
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
  } catch (_) { /* 没扫过就没有档案 */ }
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
    state.scanStatus = '已清空';
    $('#scanHint').textContent = state.scanStatus;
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
