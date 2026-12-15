/* 数字人物 · 剪影库
 *
 * 关系图谱里每个节点都用一张**人物剪影**，而不是光秃秃的圆点。
 *
 * 为什么单独一个文件：
 *   剪影是**素材**，不是业务逻辑。放在 app.js 里会让本就很大的渲染文件
 *   再膨胀一倍，也没法单独预览和扩充。
 *
 * 组织方式：
 *   - 文化：cn = 中国古代 / west = 西式 / neutral = 看不出来时用
 *   - 性别：male / female / unknown
 *   - 主人公：hero（每个文化一张「经典剪影」，如斗笠侠客、猎鹿帽侦探）
 *
 * 所有图形都在 -50..50 的坐标系里，用 currentColor 着色——
 * 颜色由 CSS 决定（深色剪影 / 主人公白剪影），素材本身不写死颜色。
 *
 * 新增剪影：在 ENTRIES 里加一项，id 用 `<culture>-<gender>` 或 `<culture>-hero`，
 * 图形按「头 + 肩 + 身份特征（帽子 / 发髻 / 斗笠）」组合即可。
 */

const SILHOUETTE_LIBRARY = (() => {
  const HEAD = '<circle cx="0" cy="-16" r="11.5"/>';
  const NECK = '<rect x="-5" y="-8" width="10" height="14" rx="3"/>';
  const BUST_WIDE = '<path d="M-27 48C-27 19-15 4 0 4s27 15 27 44Z"/>';
  const BUST_NARROW = '<path d="M-23 48C-23 19-13 4 0 4s23 15 23 44Z"/>';
  const BODY = HEAD + NECK + BUST_WIDE;
  const BODY_NARROW = HEAD + NECK + BUST_NARROW;

  const ENTRIES = {
    // ── 中国古代 ─────────────────────────────
    'cn-male': {
      label: '古代男子',
      body:
        // 束发：发髻 + 发带（比帽子更像古代中国人）
        '<circle cx="0" cy="-34" r="5"/>'
        + '<rect x="-12" y="-30" width="24" height="4" rx="2"/>'
        + BODY,
    },
    'cn-female': {
      label: '古代女子',
      body:
        // 发髻：头顶单髻 + 两侧鬓发 + 发簪
        '<circle cx="0" cy="-18" r="14"/>'
        + '<circle cx="0" cy="-35" r="6"/>'
        + '<circle cx="-13" cy="-8" r="5.5"/>'
        + '<circle cx="13" cy="-8" r="5.5"/>'
        + '<rect x="7" y="-35" width="15" height="2" rx="1" transform="rotate(-14 7 -35)"/>'
        + BODY_NARROW,
    },
    'cn-unknown': {
      label: '古代人物',
      body: BODY,
    },
    'cn-hero': {
      label: '古代侠客（主人公）',
      body:
        // 斗笠 + 披风
        '<path d="M0 -47 28 -21H-28Z"/>'
        + '<rect x="-32" y="-23" width="64" height="4.5" rx="2"/>'
        + HEAD
        + NECK
        + '<path d="M-34 48C-34 14-18 2 0 2s34 12 34 46Z"/>',
    },

    // ── 西式 ────────────────────────────────
    'west-male': {
      label: '西式男子',
      body:
        '<rect x="-21" y="-32" width="42" height="4.5" rx="2.2"/>'
        + '<rect x="-13" y="-47" width="26" height="16" rx="3"/>'
        + BODY,
    },
    'west-female': {
      label: '西式女子',
      body:
        '<circle cx="0" cy="-18" r="14"/>'
        + '<circle cx="-13" cy="-6" r="5.5"/>'
        + '<circle cx="13" cy="-6" r="5.5"/>'
        + '<rect x="-19" y="-35" width="38" height="4" rx="2"/>'
        + '<rect x="-9" y="-43" width="18" height="9" rx="3"/>'
        + BODY_NARROW,
    },
    'west-unknown': {
      label: '西式人物',
      body:
        '<rect x="-15" y="2" width="30" height="7" rx="3.5"/>'
        + BODY,
    },
    'west-hero': {
      label: '侦探 / 绅士（主人公）',
      body:
        // 猎鹿帽：帽体 + 前后帽檐 + 两侧护耳
        '<path d="M-19 -29C-19 -43 19 -43 19 -29v3H-19Z"/>'
        + '<path d="M-26 -26h52l-5 5H-21Z"/>'
        + '<rect x="-21" y="-26" width="5" height="7" rx="2"/>'
        + '<rect x="16" y="-26" width="5" height="7" rx="2"/>'
        + HEAD
        + NECK
        + '<path d="M-31 48C-31 14-16 2 0 2s31 12 31 46Z"/>',
    },

    // ── 看不出来 ─────────────────────────────
    'neutral-unknown': {
      label: '人物',
      body: BODY,
    },
    'neutral-hero': {
      label: '旅人（主人公）',
      body:
        // 宽檐帽 + 斗篷
        '<rect x="-30" y="-27" width="60" height="4.5" rx="2.2"/>'
        + '<path d="M-14 -27C-14 -41 14 -41 14 -27Z"/>'
        + HEAD
        + NECK
        + '<path d="M-32 48C-32 14-17 2 0 2s32 12 32 46Z"/>',
    },
  };

  const CULTURES = ['cn', 'west', 'neutral'];
  const GENDERS = ['male', 'female', 'unknown'];

  function has(id) {
    return Object.prototype.hasOwnProperty.call(ENTRIES, id);
  }

  function clipId(id) {
    return `sil-clip-${id}`;
  }

  return {
    /** 全部剪影（供预览 / 测试用）。 */
    list() {
      return Object.entries(ENTRIES).map(([id, item]) => ({
        id,
        label: item.label,
        culture: id.split('-')[0],
        gender: id.endsWith('-hero') ? 'hero' : id.split('-')[1],
        hero: id.endsWith('-hero'),
      }));
    },

    has,

    /** 选一张剪影：文化 × 性别 × 是否主人公。 */
    pick(culture, gender, hero = false) {
      const c = CULTURES.includes(culture) ? culture : 'neutral';
      if (hero) {
        return has(`${c}-hero`) ? `${c}-hero` : 'neutral-hero';
      }
      const g = GENDERS.includes(gender) ? gender : 'unknown';
      if (has(`${c}-${g}`)) return `${c}-${g}`;
      return has(`${c}-unknown`) ? `${c}-unknown` : 'neutral-unknown';
    },

    /** 剪影的 `<symbol>` 定义（每次渲染插进 `<defs>`）。
     *
     * ``prefix`` 用来区分同一页里的多张图（图谱 / 合并预览），
     * 否则两个 `<svg>` 里会出现重复 id。
     */
    symbolDefs(prefix = '') {
      let out = '';
      for (const [id, item] of Object.entries(ENTRIES)) {
        const cid = `${prefix}${clipId(id)}`;
        out += `<symbol id="${prefix}sil-${id}" viewBox="-50 -50 100 100">`;
        out += `<clipPath id="${cid}"><circle cx="0" cy="0" r="50"/></clipPath>`;
        out += `<g clip-path="url(#${cid})" fill="currentColor">${item.body}</g>`;
        out += '</symbol>';
      }
      return out;
    },

    /** 单个剪影的 `<use>`（节点里用）。 */
    use(id, size, prefix = '') {
      const cid = has(id) ? id : 'neutral-unknown';
      const half = size / 2;
      return `<use class="rel-avatar" href="#${prefix}sil-${cid}" x="${-half}" y="${-half}" width="${size}" height="${size}"></use>`;
    },
  };
})();

// 浏览器里 `<script>` 共享全局词法环境；这里再挂一份到 globalThis，
// 保证任何宿主（浏览器 / Electron / Node 测试）都能取到。
if (typeof globalThis !== 'undefined') {
  globalThis.SILHOUETTE_LIBRARY = SILHOUETTE_LIBRARY;
}
if (typeof module !== 'undefined' && module.exports) {
  module.exports = { SILHOUETTE_LIBRARY };
}
