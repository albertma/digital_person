# 数据库层布局收敛：执行记录

状态：**已完成**（2026-12-12）。当时 `pytest` 605 项全绿，改动前后一致。
> 历史记录：后续新增了 `relation_model.py` / `relation_repo.py`（FS-18，关系图谱三张表）
> 与书级故事表等，最新表/目录清单见 `docs/data-model.md` 与 `docs/code-skeleton.md`；
> 当前全量测试数见 `README.md`。

目标：把数据库 model、repository、connection 收敛到同一个目录树，满足
`AGENTS.md`「后端项目（src 布局）」的约定。原先 connection + model 已在
`core/fs/database/`，各领域 model / repo 分散在 `*_store/` 与 `character_card/` 里。

## 最终布局

```
src/digital_person/core/fs/database/
├── __init__.py                    （未改动：不导出任何 repo）
├── connection.py  database.py  database_base.py  model.py   （原有）
├── embeddings.py                 分词 / 嵌入 / 余弦 / 关键词重合
├── material_model.py  material_repo.py
├── scan_model.py      scan_repo.py
├── card_model.py      card_repo.py
├── chapter_profile_model.py  chapter_profile_repo.py
└── relation_model.py  relation_repo.py   （后续 FS-18 新增）
```

各 `*_store/` 只剩门面与契约：`<module>_store.py`、`<module>_store_base.py`、
`__init__.py`；`bu/character_card/` 只剩 `character_card.py`、`character_card_base.py`。

## 与原计划的四处偏差

原清单写完后，`tests/test_architecture.py` 暴露了两条硬约束，执行时据此调整：

1. **`MaterialRepoBase` 没有搬走。**
   原计划把它挪进 `database/` 以打破循环，但 `test_base_defines_abstract_contract`
   要求 `material_store_base.py` 必须定义 ABC/Protocol，搬走会让它变成纯再导出。
   真正的循环源是 `material_store/__init__.py` 再导出了 `MaterialRepo`：
   `database.material_repo` → `material_store_base` → 包 `__init__` → `database.material_repo`（半初始化）。
   改为**移除该再导出**后循环消失，契约留在原地。

2. **新增 `database/embeddings.py`。**
   `material_store.py` 在迁移时要在模块级使用 `embed`；若从
   `database.material_repo` 导入，同样会踩上面的半初始化。这几个函数本来就是
   纯计算、无数据库依赖，独立成文件既解循环，也正好是未来 `utils/` 的落点。

3. **BU-03 改为依赖自有 Protocol。**
   `test_bu_never_imports_fs_impl` 规定 BU 只能 import `fs.<模块>.<模块>_base`。
   `character_card.py` 原先直接 import `CharacterCardRepo`，repo 迁进 `database/`
   后即违规。改为在 `character_card_base.py` 声明 `CharacterCardRepoBase(Protocol)`，
   由组合根注入实仓（依赖倒置，FS 侧不反向依赖 BU）。

4. **`material_store.py` 的 `MaterialRepo` 改为 `TYPE_CHECKING` 导入**，
   它只用于类型标注，运行时不需要。

`database/__init__.py` 全程未改——不导出 repo 是避免循环的前提，后续新增 repo
同样不要加进这个出口。

## 每步改动

### 1. scan

- 移动 `scan_store/scan_model.py`、`scan_store/scan_repo.py` → `database/`
- `scan_store/scan_store.py`、`scan_store/__init__.py` 改为从 `database.*` 导入并再导出
- `tests/test_docs.py` 的深层 model import 同步

### 2. card

- 移动 `character_card/card_model.py`、`card_repo.py` → `database/`
- `character_card.py` 改依赖 `CharacterCardRepoBase`（BU 侧 Protocol）
- `character_card_base.py` 新增 `CharacterCardRepoBase`
- `app/container.py` 改从 `database.card_model` / `database.card_repo` 导入，位置并入 database 分组
- `tests/test_docs.py`、`tests/test_character_library.py` 深层 import 同步

### 3. chapter_profile

- 移动 `chapter_profile_model.py`、`chapter_profile_repo.py` → `database/`
- `chapter_profile_store.py`、`__init__.py` 改为从 `database.*` 导入并再导出
- 文档 `chapter-first-extraction-design.md` 的文件清单与代码块标题同步

### 4. material

- 移动 `material_model.py` → `database/`；`repo.py` → `database/material_repo.py`（改名）
- 抽出 `_tokenize` / `embed` / `cosine` / `keyword_overlap` → `database/embeddings.py`
- `material_store/__init__.py` 移除 `MaterialRepo` 再导出
- `material_store.py`：`embed` 从 `embeddings` 导入，`MaterialRepo` 改为 `TYPE_CHECKING`
- `rag_store.py`、`app/container.py`、`tests/test_database.py`、`tests/test_material_library.py`
  改从 `database.material_repo` / `database.material_model` 导入
- 文档 `system-analysis-design.md`、`character-dimension-extraction.md`、
  `web-ui.md`、`data-model.md`、`character-scan-design.md` 路径同步

## 验证

```sh
python -c "import digital_person.app.container"   # 先挡 import 环
pytest -q                                         # 605 passed
```

## 回退

改动前已把 `src/` 与 `tests/` 打包：

```
/private/var/folders/c6/wkkqj5gx6tq3mpnzsbmc9b_w0000gn/T/opencode/db-layout-backup/src-tests.tgz
```

仓库没有 git，回退时用该备份覆盖，不要逐行撤销。
