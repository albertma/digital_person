# 剪影库：关系图谱里的人物头像

> 关系图谱的节点不画成光秃秃的圆点，而是用**人物剪影**：
> 一眼看出男女、看出作品风格（中国古代 / 西式），
> 主人公用一张更有辨识度的「经典剪影」。
>
> 素材在 `src/digital_person/web/static/silhouettes.js`，
> 零依赖、纯 SVG，颜色由 CSS 控制。
>
> ![剪影库预览](./silhouette-preview.svg)

---

## 1. 为什么单独成一个库

剪影是**素材**，不是业务逻辑：

- 放在 `app.js` 里会让渲染文件继续膨胀，也没法单独预览 / 替换；
- 以后要加「道士」「将军」「水手」等剪影，只改这个文件，不碰图谱代码；
- 所有图形用 `currentColor` 着色，深色剪影 / 主人公白剪影由 CSS 决定，
  素材本身不写死颜色，换主题不用改素材。

加载顺序（`index.html`）：

```html
<script src="/static/silhouettes.js"></script>
<script src="/static/app.js"></script>
```

---

## 2. 目录

| id | 名称 | 用途 |
|---|---|---|
| `cn-male` | 古代男子 | 束发（发髻 + 发带）+ 宽肩 |
| `cn-female` | 古代女子 | 双髻 + 发簪 + 窄肩 |
| `cn-unknown` | 古代人物 | 只有头肩，看不出版本 |
| `cn-hero` | 古代侠客（主人公） | 斗笠 + 披风 |
| `west-male` | 西式男子 | 礼帽 + 宽肩 |
| `west-female` | 西式女子 | 卷发 + 小礼帽 + 窄肩 |
| `west-unknown` | 西式人物 | 头肩 + 围巾 |
| `west-hero` | 侦探 / 绅士（主人公） | 猎鹿帽 + 风衣 |
| `neutral-unknown` | 人物 | 看不出来源时的默认头肩 |
| `neutral-hero` | 旅人（主人公） | 兜帽（脸留空） |

每个剪影都是 `<symbol>`，在 `-50..50` 的坐标系里绘制，
由 `SILHOUETTE_LIBRARY.symbolDefs()` 一次插进 SVG 的 `<defs>`。

---

## 3. 怎么选（selection）

```
culture：中国古代 / 西式 / 中性
   ← 人物的「国家 / 地域 + 角色」关键字
gender：男 / 女 / 未知
   ← 名字 + 关系文本（称谓、他/她、夫人/先生…）
hero：是否主人公
   ← 图谱的焦点人物
```

规则在 `app.js`：

- `cultureOf(nation, role)`：命中「中国 / 唐 / 宋 / 明 / 清 / 江湖 / 道士 / 侠…」→ `cn`；
  国家为空 → `neutral`；其余 → `west`。
- `guessGender(name, ...texts)`：先看女性称谓（夫人 / 小姐 / 姑娘 / 她…），
  再看男性称谓（先生 / 公子 / 大人 / 他…），都没有 → `unknown`。
  文本除名字、关系摘要外，还包含**原文引文**——「她」/「他」往往是最可靠的线索。
- 焦点人物（`kind === 'self'`）一律用 `hero` 剪影。

推断不出来就用中性剪影——**宁可中性，也不要给错性别**。

`SILHOUETTE_LIBRARY.pick(culture, gender, hero)` 负责兜底：

```js
pick('cn', 'female', false)  // → 'cn-female'
pick('cn', 'male', true)     // → 'cn-hero'
pick('neutral', 'female')    // → 'neutral-unknown'（没有中性女版）
pick('xx', 'female')         // → 'neutral-unknown'
```

---

## 4. 加一张新剪影

在 `silhouettes.js` 的 `ENTRIES` 里加一项即可，`symbolDefs()` /
`pick()` / `list()` 会自动带上：

```js
'cn-official': {
  label: '古代官员',
  body:
    '<rect x="-18" y="-38" width="36" height="7" rx="2"/>'  // 乌纱帽
    + '<rect x="-9" y="-47" width="18" height="12" rx="2"/>'
    + '<circle cx="0" cy="-15" r="12"/>'                     // 头
    + '<path d="M-27 48C-27 19-15 7 0 7s27 12 27 41Z"/>',    // 肩
},
```

约定：

- 画在 `-50..50` 内，超出部分会被自带的圆形裁剪切掉；
- 只用 `fill="currentColor"` / `stroke="currentColor"`，不要写死颜色；
- id 用 `<culture>-<gender>` 或 `<culture>-hero`；
- 头部在 `(0,-15)` 附近、肩从 `y≈7` 往下，和现有剪影比例一致。

---

## 5. 图形里的落点

| 位置 | 用法 |
|---|---|
| ④ 提取的人物关系图谱 | 每个节点一张剪影（按节点性别 / 是否本人） |
| ⑤ 合并预览的「修改后的关系图谱」 | 同一套剪影，保证两处视觉一致 |
| 节点悬停 | 剪影保留，外圈描边高亮，其余节点淡出 |

剪影尺寸随节点半径变化（本人 28px、其余 16–24px），
所以素材必须**在缩小后仍然可辨认**：细节靠轮廓（帽子 / 发髻 / 斗篷），
不靠内部线条。
