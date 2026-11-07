# PR 报告：记忆脑图 UI 接入（原生 QGraphicsView 全功能重写）

> **基线**：`a41a7f0`（main，记忆脑移植 Phase 5 之后）
> **分支**：`main`　**日期**：`2026-11-07`
> **范围**：24 个文件（实现 9：8 新增 + `map_view` 重写；接线 5：`app`/`features`/`registry`/`facade`/菜单模板；测试 9：6 新增 + 3 回归；基准脚本 1）
> **关联**：移植自参考页 `memory-brain-map.html`；前置报告 [`PR-REPORT-MEMORY-BRAIN-PHASE5-2026-11-07.md`](PR-REPORT-MEMORY-BRAIN-PHASE5-2026-11-07.md)（Phase 2–4 构件 + `runtime` 编排 + `BrainMapWidget` 首版）

## 一、核心特性

把只读演示页 `memory-brain-map.html` 的「记忆脑图」以**原生 PySide6 `QGraphicsView` 即时模式投影**重写并接进桌宠：用户右键菜单点「打开脑图」即开一个非模态单例窗，看到伪 3D 的 13 脑区神经网络（hub/功能卡/神经元/实体球/长期记忆格点 + 分类连线），可旋转/缩放/平移、点选看详情、跟随实时事件冒光点；三个页签提供**检索演示**（五路打分）与**时间推演**（FSRS‑5 未来态），数据源优先真实记忆、库空回退示例。

**红线 / 不变量**（全部由测试守住）：

1. **不引 QtWebEngine**——渲染 100% 原生 `QPainter` + 精灵图加色混合；
2. **GUI 线程绝不复用后台 worker 的 SQLite 连接**——窗口自开只读 `graph.db`（`mode=ro` URI）、只读 JSON、`ChatMemory.load()` 走既有三层锁；
3. **代谢语义本地化**：FSRS‑5 **只冻结不删除**（`frozen = R < 0.5`），HTML 的 archive/purge 一律重映射为「冻结淡出、不冒出、查到即解冻」，**无删除态**；
4. **门控挡在一切之前**：`memory_brain` 未激活时 `open_brain_map` 连 `pet.brain` 都不 import 直接 return（实测 `import pet.app` 后脑图子模块加载数 = 0）；
5. 旧 `BrainMapWidget` 公开测试 API 不回归（`bind_bus`/`handle_event`/`refresh_counts`/`node_count_for` 等）。

## 二、修改文件说明

`git diff --numstat` 汇总：**add=3738 / del=179 / 24 文件**。

### 实现

| 文件 | 增删 | 改动意图 |
|---|---|---|
| `pet/brain/map_examples.py` | +435 / −0 | HTML 示例 MEMS/PEOPLE/SESS/TOPICS/KINDS/LEX/RELS/CONFLICTS 移植成本地区域语义示例快照；固定种子 PRNG（mulberry32 平移，种子 20261028）保证布局逐帧可复现。**无 Qt。** |
| `pet/brain/map_snapshot.py` | +287 / −0 | `build_snapshot()` 只读枚举 `graph.db`（carries/edges）+ 读 `memory-decay.json` + `ChatMemory.load()` + `bus.region_counts()`，产出统一 snapshot；每条记忆用 FSRS‑5 纯函数现算 `S/R/frozen`；**真实数据为空→回退示例**。`decay_state()`/`enrich_with_decay()` 供时间模型复用。 |
| `pet/brain/map_layout.py` | +314 / −0 | snapshot → 3D 节点/边模型：每区 hub + 功能卡 + fib 球神经元填充、graph 实体球（按关联记忆数定大小）、ltm 记忆规则格点（按 kind 分扇区、越新越靠内）、区间断线扇出、me/rel/conflict/lattice/flow 分类边。 |
| `pet/brain/recall_model.py` | +169 / −0 | 五路打分本地化：kw（复用 BM25 词法）、sem（无 embedding 恒 0 并标注「未配置向量」）、graph、imp、rec（`decay.retrievability`）；意图重排 ±0.05、bigram 去重≥0.82、门槛 private 3 条≥0.30 / group 1 条≥0.45；产出六路分量 + 6 阶段计划。 |
| `pet/brain/time_model.py` | +82 / −0 | `project(snapshot, day)` 用 `retrievability(days=age+day, S)` 逐条算未来 R；**活跃/冻结两态**（R<0.5 判冻结，**无 purge**）；tiles + 0–240 天折线 + 逐条说明。 |
| `pet/brain/region_docs.py` | +147 / −0 | 本地化 13 区文案模型（graph/decay/life_loop/emotion/archive/distill 的真实职责与参数，不抄 HTML 里不存在的 bge‑m3/FTS5/whisper）。 |
| `pet/brain/map_view.py` | +595 / −172 | **重写** `BrainMapWidget`：`QTimer`(33ms≈30fps) 逐帧推进（弹性趋位/闪烁/自动旋转）+ 视口 `paintEvent` 手绘透视投影 `s=F/(F+z)`(F=1100)；发光精灵 + 分类边 + hub/fn/kind 描边环 + 只读外壳 + 命中 pill；左键旋转/滚轮缩放/Shift 平移/拾取（深度加权）/hover tooltip；`bind_bus`/`handle_event` 保留并加 `play_recall(stages)`/`set_snapshot`/`focus_region`/`select_node`/`set_day`。 |
| `pet/brain/map_panels.py` | +556 / −0 | `RegionLegend`（13 区互斥高亮）、`DetailPanel`（按选中类型渲染卡片 + 权重条 + 可点 chip）、`RecallPanel`（会话/输入/示例句/六步 steps/命中 sbar/注入预览）、`TimePanel`（天数滑条/播放/tiles/折线/未来态说明）。 |
| `pet/brain/map_window.py` | +319 / −0 | `BrainMapDialog(QDialog)`：装配 canvas + legend + 三页签 + 视角按钮；构造 snapshot、`get_bus`、`bind_bus`；联动 `map_view`；`closeEvent` 里 `unbind_bus`+`detach`；`WA_DeleteOnClose`；深色 token QSS；窄屏图例转横条/面板转抽屉。 |

### 接线

| 文件 | 增删 | 改动意图 |
|---|---|---|
| `pet/app.py` | +69 / −0 | `AppShell.open_brain_map()`：**先过** `feature_activation.is_active("memory_brain")`（未激活 `logging.info` + return，早于任何 import/懒建），再取 `_brain_runtime`、复用 `get_bus`、非模态单例建 `BrainMapDialog`（parent 非 QWidget 则 None）、经 `instance._present_dialog` 展示；`_brain_map_finished/_destroyed` 身份核对收口。`_wire_window` 加 `win.on_open_brain_map`。 |
| `pet/context_menus/registry.py` | +21 / −0 | `ACTION_LABELS/ACTION_ICONS["brain_map"]`（图标复用既有语义名 `automation`）；新增 `add_open_brain_map` 建造器（`close_on_trigger=True`）；`_specs["brain_map"]` 配 `_callback_available("on_open_brain_map")`。 |
| `pet/features.py` | +4 / −6 | `memory_brain.menu_action_ids=()`→`("brain_map",)`；从 `MENU_LESS_FEATURES` 移除 `memory_brain`；更新注释与 `entry_names`。 |
| `pet/sprite_menu_facade.py` | +12 / −0 | overlay 拓扑补 `on_open_brain_map` property → `_first_callable(hosts, ("open_brain_map",))`。 |
| `pet/menu_templates/modern-default-v1.json` | +1 / −0 | `proactive_screen` 与 `todo_panel` 之间插入 `brain_map`（`section:tools`），未激活时被 `available_ids` 过滤。 |

### 测试（6 新增 + 3 回归 + 1 基准脚本）

| 文件 | 增删 | 覆盖 |
|---|---|---|
| `tests/test_brain_map_layout.py` | +90 | 种子确定性（同 snapshot 两次布局节点数/坐标一致）；13 区都建 hub、graph 实体球、ltm 分扇区；回退示例分支。 |
| `tests/test_brain_map_snapshot.py` | +88 | graph.db 只读枚举、空库回退示例、snapshot 无越界字段；decay 冻结态计数。 |
| `tests/test_brain_recall_model.py` | +119 | 五路分量求和=总分、门槛/去重/意图、未配置向量时 sem=0 且标注。 |
| `tests/test_brain_time_model.py` | +104 | FSRS 未来 R 单调下降、R<0.5→frozen、**无 purge 态**、tiles 与折线一致。 |
| `tests/test_brain_map_view.py` | +44 | 保留旧 API 契约 + 补 `play_recall`/`set_snapshot` 用例。 |
| `tests/test_brain_map_panels.py` | +93 | 面板 + `BrainMapDialog` offscreen 装配回归。 |
| `tests/test_feature_modules_gating.py` | +81 | 新增 4 个 brain_map 门控测试：ownership / projection（未激活剔除）/ 未激活裸壳不懒建 / 激活单例复用 bus。 |
| `tests/test_menu_layout.py` | +7 / −1 | 3 处菜单树断言补「打开脑图」/brain_map（registered set + 期望节点 + 原始模板列表）。 |
| `tests/test_desktop_pet_features.py` | +1 | `test_modern_context_menu_has_compact_semantic_groups` 的 `expected_labels` 在 `主动识屏` 后、`待办提醒` 前补「打开脑图」。 |
| `scripts/bench_brain_map_kernel.py` | +100 | 内核基准实测（见第四节），供后来者同命令复测。 |

### 未改动（故意）

- `pet/brain/runtime.py`/`bus.py`/`decay.py`/`memory_recall.py`：本层只**消费**既有编排与只读接缝，不改其语义（Phase 5 已接）。
- `pet/brain/constants.py`：13 区口径沿用本地 `REGIONS`（不用 HTML 的 text/gov/emotion/expr/feedback）。

## 三、实现要点

- **即时模式投影**：`QGraphicsView` 只用作视口/滚动载体，节点不进 `QGraphicsItem` 场景图，而由 `paintEvent` 每帧按相机（`yaw/pitch/zoom/panX/panY`）透视投影手绘，忠实平移 HTML canvas 的 `proj`/`projectAll`；`_tick` 做弹性趋位（`SPRING=0.14`）、闪烁回落（`FLASH_DECAY=0.86`）、自动旋转（`prefers-reduced-motion` 停转）。
- **线程纪律**：`map_snapshot` 只开只读句柄（`sqlite3` URI `mode=ro`，坏库/缺库回空且不抛、绝不写），不经会 import Qt 且带写路径的 `MemoryDecay` 写侧；GUI 与 worker 连接完全隔离。
- **代谢重映射**：本地 FSRS‑5 只冻结不删除，`time_model` 未来推演与 `map_view._apply_day_to_model` 只切 `alpha`（0.42 冻结淡出），**无彻底删除态**、原话永不删、查到即解冻。
- **单例 + 收口**：`brain_map_dialog` 用 `shiboken6.isValid` 判活复用，`WA_DeleteOnClose` + `finished`/`destroyed` 双收口（身份核对同 `network_info`），关窗即销毁唯一 QTimer，回到无逐帧开销的稳态。

## 四、性能分析

**方法（可复现）**：`PYTHONPATH=. QT_QPA_PLATFORM=offscreen .venv/bin/python scripts/bench_brain_map_kernel.py`
**环境**：Linux / Python 3.x（`.venv`）/ `QT_QPA_PLATFORM=offscreen`；示例快照 883 节点、2793 边。

| 指标 | 实测 | 归属 |
|---|---|---|
| 常态无窗：`import pet.app` 后脑图子模块加载数 | **0**（`map_*`/`recall_model`/`time_model`/`region_docs` 全未加载） | 新增路径的门控成本 |
| 逐帧投影数学（纯算式，复刻 `_project`） | **0.358 ms/帧** @ 883 节点 | 新增热路径 |
| 占 30fps 预算（33.3 ms/帧） | **1.07%** | 新增热路径 |
| snapshot enrich（示例 394 记忆） | **1.28 ms** | 一次性装配 |
| layout 生成（883 节点 / 2793 边 / 44 实体 / 53 冻结） | **19.6 ms** | 一次性装配 |
| `BrainMapDialog` 构造（offscreen，含真实数据加载 + widget/QSS） | **4173 ms**（一次性，单例复用后不再发生） | 开窗一次性 |
| 开窗活动 QTimer 数 / 关窗后 | **1** / 0（`WA_DeleteOnClose` 销毁） | 新增热路径 |
| 开窗 Python 堆增量 | **7.7 MB** | 新增一次性 |
| 只读 `graph.db`：缺库 / 坏库 | carries=0 edges=0，**不抛**（0.05 ms） | 新增降级路径 |

**结论**：① 稳态开销：功能未激活或未开窗时**零增量**（模块不 import、无 QTimer）；② 新增逐帧成本仅 0.36 ms（预算的 1%），瓶颈不在此而在一次性构造；③ 未引入新线程/网络，DB 走**只读独立连接**（缺/坏库回空不阻塞 worker）；④ 内存增量为开窗期的 7.7 MB + 一次性布局，关窗即释放。**边界如实标注**：offscreen 无真实 GPU 合成，3D 逐帧**合成帧率/显存**无法在此环境测量；此处只测可复现的纯 Python 投影与装配成本，QPainter 上屏帧率需真机 GUI 会话另测。

## 五、实机运行记录

本机环境为 Linux headless（`QT_QPA_PLATFORM=offscreen`），真实 GPU/窗口合成不可得，以下均为**此刻真实执行**的命令与输出：

- **门控前提现场复现**（未激活不 import）：`PYTHONPATH=. QT_QPA_PLATFORM=offscreen .venv/bin/python -c "import pet.app, sys; print([m for m in sys.modules if 'map_' in m])"` → `[]`（脑图子模块 0 加载，证明门控在懒建之前）。
- **用户可见行为的自动化替代**：offscreen 下 `BrainMapDialog` 可构造并驱动（第四节构造实测 4173 ms、1 QTimer 活动）；三页签联动、点选拾取、旋转/缩放/事件冒光点的**视觉**由 `tests/test_brain_map_view.py` + `tests/test_brain_map_panels.py`（44 passed）覆盖行为契约；逐像素发光观感需真机 GUI 目视确认（本机无法跑，如实标注）。
- **边界/失败路径实机观察**：`map_snapshot._read_graph` 对缺失库与损坏库文件均返回空且不抛（第四节 0.05 ms 实测）；空库→示例回退由 `test_brain_map_snapshot.py` 断言窗口永远有可视内容。
- **无法自动验证项的排查证据**：3D 合成帧率——offscreen QPA 不产生真实 `paintEvent` 上屏节奏，无法测 fps，故改测投影纯算式成本（0.36 ms/帧）并标注边界，而非用沉默代替结论。

## 六、测试与验证

| 门 | 命令 | 结果 |
|---|---|---|
| 静态检查 | `.venv/bin/python -m ruff check pet tests scripts` | **All checks passed!** |
| 聚焦（脑图内核+画布+面板） | `pytest tests/test_brain_map_{layout,snapshot,view,panels}.py tests/test_brain_{recall,time}_model.py -q` | **44 passed** |
| 门控族（含新增 4 测） | `pytest tests/test_feature_modules_gating.py -q` | **92 passed, 2 skipped** |
| 架构红线 | `pytest tests/test_architecture.py -q` | **16 passed** |
| 全量 | `PYTHONPATH=. QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q` | **10 failed / 9428 passed / 86 skipped**（40m47s） |
| 全量失败=基线 | `git stash push -u` 后单跑这 10 个 | **10 failed**（干净基线同样红 → 与本次改动无关） |

**全量 10 项失败的归属（逐条经 `git stash` 在 HEAD `a41a7f0` 复现，先例同 [`PR-REPORT-MEMORY-BRAIN-PHASE5`](PR-REPORT-MEMORY-BRAIN-PHASE5-2026-11-07.md)）**：均在无关子系统且为环境相关——动画预热线程 ×1、聊天滚动贴底（offscreen 布局）×1、`catalog.CLICKS` 与磁盘素材漂移 ×1、岛屿提醒采样/配色时序 ×2、`memory_recall` 归档语义 ×1、设置页锚条 offscreen 布局 ×3、node/pnpm 可执行探测 ×1。本次新增测试令通过数由 9370（Phase 5 报告口径）增至 9428，失败数持平。

## 七、已知限制与后续

- **sem 路常态为 0**：本机多数安装无 embedding 配置，检索演示的语义路恒 0 并显式标注「未配置向量」——这是如实降级，配置向量后自动生效、无需改代码。
- **3D 合成帧率未在本环境实测**：需真机 GUI 会话目视与 `QT_QPA_PLATFORM` 下上屏计时；本层已把逐帧纯算式压到预算的 1%，非瓶颈。
- **推演语义「冻结而非删除」是刻意差异**：与本地 FSRS‑5「只冻结不删除」一致，详情/推演文案已明写理由。

## 八、风险与回滚

- **影响面**：右键菜单新增 1 动作（`brain_map`，`memory_brain` 激活且 `on_open_brain_map` 可用时投影）；`memory_brain` 由 `MENU_LESS` 移出并挂动作；主进程 `AppShell` 新增 seam；`BrainMapWidget` 重写（保留旧测试 API）。
- **开关**：`feature_activation.is_active("memory_brain")`——未激活时 `open_brain_map` 直接 return，菜单动作被 `available_ids` 过滤。
- **配置迁移**：**无新增持久化键**；只读消费 `graph.db`/`memory-decay.json`/`ChatMemory`，不写任何状态。
- **回滚**：`git revert` 本层提交后，`pet.brain.map_*` 新文件随提交移除，无落盘残留；主路径因门控在懒建之前而不受影响。
