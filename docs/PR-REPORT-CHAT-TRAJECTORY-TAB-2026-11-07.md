# PR 报告：AI 对话窗口「轨迹」标签页（时长 / 轮次 / 调用 / 子调用）

> **基线**：`8f58f60`（记忆脑图：检索演示补上参考页的 3D 飞行粒子效果）
> **分支**：`main`　**日期**：`2026-11-07`
> **范围**：6 个文件（实现 3、测试 2、样式 1）；实现净增 `widgets.py +101` / `modern_styles.qss +10`，新增 `trajectory.py` 178 行、`trajectory_widgets.py` 625 行，新增测试 `test_chat_trajectory_model.py` 184 行、`test_chat_trajectory_view.py` 280 行
> **关联**：计划 `Chat_Trajectory_Tab`；复用 [`PR-REPORT-CHAT-TIME-AWARENESS-2026-10-12.md`](PR-REPORT-CHAT-TIME-AWARENESS-2026-10-12.md) 的 `created_at` 时间戳口径与 [`PR-REPORT-CHAT-THINKING-WEB-SEARCH-2026-10-12.md`](PR-REPORT-CHAT-THINKING-WEB-SEARCH-2026-10-12.md) 的 `reasoning`/`activity` 落盘字段

---

## 一、核心特性

在 AI 对话窗口（`ChatWindow`）顶层新增「对话 / 轨迹」两个标签。切到「轨迹」时，
把**当前选中会话已有的持久化数据**（每条 `ChatMessage` 的 `created_at` /
`reasoning` / `activity`）折算成一屏轨迹概览：顶部四枚子标签 **时长 / 轮次 / 调用 /
子调用**、右上搜索框、三栏布局（左步骤列表、中甘特时间线、右详情面板）。
用户看到的是「这次对话一共多少轮、每轮模型想了/答了多久、联网检索了几次、
点开某步看它的来源/状态/时长/正文/思考明细」。

**数据边界（与用户确认过的粒度取舍）**：只有消息级时间戳可用，故

- 时间线**只画 `输入`（用户消息时刻）与 `模型`（用户→助手生成跨度）两行真实段**；
- 工具 / 子调用（`activity` 行）**没有逐条时间戳**，时间线上不画，只在「子调用」
  子视图以列表呈现，单条时长一律显示 `—`，**绝不臆造**；
- **不改会话文件格式、不新增任何持久化配置键**。

| # | 能力 | 说明 |
|---|---|---|
| 1 | 顶层「对话 / 轨迹」切换 | 嵌入标题行，不新增整行（见 §三红线），默认「对话」 |
| 2 | 四子视图 | 时长 / 轮次 / 调用 / 子调用，分段控件切换，`rows_for_mode` 纯函数出列表 |
| 3 | 甘特时间线 | `TimelineGantt` 自绘两行 input/model，横轴按会话总时长归一，点某轮回调选中该轮 |
| 4 | 步骤列表 + 详情面板 | 搜索框按文本过滤步骤；点步骤驱动 `DetailInspector` 展示来源/状态/时长/预览/原文/思考检索 |
| 5 | 会话跟随 | `select_session` / `_load` / `new_session` / `clear_session` 后，若正停在轨迹页则随 `self.session` 重建 |

**红线 / 不变量**：

1. **空态居中不破** —— `test_empty_conversation_centers_prompt_and_composer_as_one_group`
   要求 prompt+composer 作为一组几何居中；切换控件不得给内容区新增整行高度。
2. **稳态零额外子控件** —— 常态停在「对话」页时不得构造甘特/列表/详情这一套重控件
   （否则会放大 offscreen 满载测试的资源压力，实测诱发段错误，见 §七）。
3. **对话主路径逐字节不变** —— 不碰 `ChatService`、气泡渲染、分页、滚动锚定、流式路径。
4. **不猜数据** —— 缺时间戳/不可解析/负值一律 `None` → 界面 `—`。

---

## 二、修改文件说明

### 实现

| 文件 | 增删 | 改动意图 |
|---|---|---|
| `pet/chat/trajectory.py` | 新增 178 行 | **纯逻辑、无 Qt、无副作用**：`build_trajectory(session)` 把消息配对成轮、求每轮时长（复用 `prompt._local_time`）、从 `activity` 收子调用；`timeline_segments()` 只产 input/model 两类段；`format_duration()` 把 `None` 显成 `—`。对脏数据（空会话/孤立助手/时间戳不可解析/负值）全部安全降级为 `None`，不抛异常。 |
| `pet/chat/trajectory_widgets.py` | 新增 625 行 | **Qt 呈现层**：`TrajectoryView`（四子标签 + 搜索 + 三栏）、`TimelineGantt`（`paintEvent` 自绘 + 命中回调）、`StepListWidget`（按轮分组、`currentChanged` 驱动详情）、`DetailInspector`（来源/状态/时长/预览/原文/思考检索）。样式统一走项目 QSS token 与 `set_accent(accent_color)`；`rows_for_mode(data, mode, query)` 是出列表的纯函数，便于无 Qt 单测。 |
| `pet/chat/widgets.py` | +101 / −0 | `ChatWindow` 接线（全部为新增，无删除）：<br>① `_build` 标题行内嵌 `view_tab_bar`（对话/轨迹两枚 `QToolButton`）；`self.trajectory_view = None`（懒建标记）；<br>② `_switch_view`：切换可见性（隐藏 `scroll`/`composer_card`、显示 `trajectory_view`）+ 折叠两侧 spacer + 进入时 `_rebuild_trajectory`；<br>③ `_ensure_trajectory_view`：**首次进入轨迹页才** `TrajectoryView(self.chat_main)` + `chat_main_layout.addWidget(view, 1)` + `set_accent`；<br>④ `_rebuild_trajectory` / `_sync_trajectory`：按 `self.session` 重建，仅当已建且停在轨迹页时执行；<br>⑤ `_load`（select/delete/append 都经此）、`new_session`、`clear_session` 末尾各调一次 `_sync_trajectory()`；<br>⑥ `_update_conversation_height` 顶部加「轨迹页折叠 spacer 早退」守卫；<br>⑦ `_style` 末尾 `if trajectory_view is not None: set_accent`。 |
| `pet/chat/modern_styles.qss` | +10 / −0 | `#view-tab-bar` 透明无边框（嵌进标题行、不改内容区几何）；`#view-tab` `min-height: 26`、选中态 accent 强调，对齐既有 `@ACCENT@` 占位符与 `#chat-window` 主题。 |

### 测试

| 文件 | 增删 | 覆盖 |
|---|---|---|
| `tests/test_chat_trajectory_model.py` | 新增 184 行（11 例） | 纯逻辑：正常多轮的轮数/调用数/子调用数/每轮时长/总时长；孤立助手 / 缺助手 / 空会话 / `created_at` 不可解析 → 时长 `None` 不抛异常；`timeline_segments` 仅 input/model 且相对起点单调。 |
| `tests/test_chat_trajectory_view.py` | 新增 280 行（9 例） | Qt offscreen：切到轨迹→`trajectory_view` 可见且 composer/scroll 隐藏、切回恢复；子标签切换改 mode 与行；搜索框过滤；`select_session` 后随会话重建；详情面板字段与选中步一致；点时间线选中对应轮。 |

### 未改动（刻意保留）

- **`pet/chat/models.py`**：`ChatMessage` / `ChatSession` 结构、`created_at`/`reasoning`/`activity`
  字段、会话落盘格式**一字未动** —— 轨迹只用现有字段派生。
- **`pet/chat/prompt.py`**：只 `import _local_time` / `format_elapsed` 复用，未修改（全量红里的
  `test_memory_recall` 恰好 import 本模块，见 §六归属证明它受不到本次改动影响）。
- **`ChatService` / 流式 / 分页 / 滚动锚定**：整条对话主路径未触碰。

---

## 三、实现要点

**① 为什么用「可见性切换」而不是 `QStackedWidget`（对计划的偏离，如实登记）**
计划原写「把会话区与 `TrajectoryView` 包进一个 `QStackedWidget`（`view_stack`）」。
实现时改为**隐藏/显示既有 `scroll`+`composer_card`、显示 `trajectory_view`、折叠两侧 spacer**：
`_build` 里 scroll/composer 被 `_update_conversation_height` 的 spacer/stretch 逻辑精细管理
（空态居中、贴底跟随），塞进 `QStackedWidget` 会把这条高度链拆断，风险远大于收益。
可见性切换保持原布局树不动，只在轨迹页临时折叠 spacer。测试断言也相应针对可见性
（`isVisible()`）而非 `view_stack`。

**② 为什么切换控件嵌进标题行、不新增整行（红线 1 的直接后果）**
初版把 `view_tab_bar` 作为 `chat_main_layout` 一整行插入，实测 `test_empty_conversation_centers_*`
的 group_center 偏移 **55.5 > 40** 阈值 —— 整行（含 margins 20/6/20/6）占 ~111px 把居中组顶偏。
改嵌进 `title_layout` 行内、QSS 透明无边框后，内容区几何零变化，该测试回绿。

**③ 为什么懒构建（红线 2 的直接后果，本轮最关键的一处）**
初版每个 modern `ChatWindow._build` 都 eager 构造 `TrajectoryView`（甘特 + 步骤列表 +
详情面板 + 四枚子标签），全量套件里数百个窗口的构造累积放大 offscreen 资源压力，
实测**非确定性段错误**（exit=139 SIGSEGV，崩在 `test_chat_themes.py:121`，伴
inotify「No space left on device」）。改为 `trajectory_view = None` + `_ensure_trajectory_view()`
**首次进入轨迹页才构造**：常态停在「对话」页零额外子控件，段错误随之消失
（改后 chat 家族 **188 passed / 1 skipped / 0 segfault**，见 §六）。
`chat_main_layout.addWidget(view, 1)` 的 stretch 也随之延后到构造时施加。

**④ 数据口径**：单轮时长 = 助手 `created_at` − 用户 `created_at`（覆盖思考+流式+打字机
整段）；会话总时长 = 末条 − 首条；调用数 = 助手消息条数；子调用数 = 各轮 `activity` 行长之和。
时间线原点取第一条可解析的 `created_at`。

---

## 四、性能分析

派生是 **O(n) 单遍**、纯内存、无网络、无线程、无磁盘写，且**只在进入轨迹页或会话切换时**
重建一次（非每帧、非每输入）。懒构建保证常态对话页**根本不走这条路径**（稳态增量 = 0）。

**方法（可复现）**：`QT_QPA_PLATFORM=offscreen PYTHONPATH=. .venv/bin/python .scratch/trajectory_perf_probe.py`
（n=300 取 p50/p95）　环境：Linux / Python 3 / PySide6（venv `.venv`）

| 指标 | 实测 | 归属 |
|---|---|---|
| `build_trajectory` 100 消息（50 轮） | p50 **0.320 ms** / p95 0.384 ms | 新增（进页/切会话触发） |
| `build_trajectory` 400 消息（200 轮） | p50 **1.239 ms** / p95 1.413 ms | 新增 |
| `build_trajectory` 800 消息（400 轮） | p50 **2.554 ms** / p95 2.838 ms | 新增 |
| `timeline_segments` 800 消息（复用 data） | p50 **3.417 ms** / p95 4.456 ms | 新增 |
| 常态停在「对话」页的每次输入/渲染 | 增量 **0**（懒构建，不构造视图、不派生） | 既有热路径 |

**结论（逐条）**：

1. **稳态开销无变化**：不切到轨迹页时，`trajectory_view is None`，`_switch_view`/`_sync_trajectory`
   都不构造、不派生，对话主路径逐字节不变。
2. **新增路径绝对成本与触发频率**：即便 800 条消息的重会话，`build_trajectory` p50 2.55 ms、
   加时间线 p50 约 6 ms，**仅在用户主动进入轨迹页或切换会话时一次**，远低于一帧 16.7 ms，
   且非任何高频路径。
3. **无新系统调用/网络/磁盘/线程**：全程只读内存中的 `session.messages`。
4. **内存增长**：懒构建使未访问轨迹页的窗口**零增长**；访问过的窗口多一份 `TrajectoryData`
   与一套子控件，随窗口销毁释放。

基准脚本：`.scratch/trajectory_perf_probe.py`（后来者用同一条命令复测）。

---

## 五、实机运行记录

本机（Linux，offscreen 平台，无真实上屏）实跑，非 mock：

- **前提现场复现（段错误的根因归属）**：eager 构造版本下跑全量套件在 ~327s 崩
  `exit=139`（SIGSEGV，`test_chat_themes.py:121`），并打印
  `inotify_add_watch(...) failed: (No space left on device)`；改懒构建后同一 chat 家族
  重跑**不再段错误**（`188 passed / 1 skipped`）。
- **用户可见行为确认（自动化等价）**：`test_switch_to_trajectory_shows_view_and_hides_composer`
  验证切到轨迹 → `trajectory_view` 可见、`scroll`/`composer_card` 隐藏、数据随会话；
  `test_switch_back_restores_conversation` 验证切回恢复。9 项 Qt 用例全绿（真实事件循环 `_pump`）。
- **红线守护**：`test_empty_conversation_centers_prompt_and_composer_as_one_group`
  在嵌入标题行方案下 **passed**（整行方案下曾以偏移 55.5>40 失败）。
- **失败路径实机观察**：空会话进轨迹页走 `_EmptySession` 空态提示，不抛异常
  （`test_new_session_on_trajectory_rebuilds_empty` 断 `data.empty is True` 且步骤列表为空）。
- **无法自动验证的能力**：**像素级成色与真实上屏甘特观感未验**（本机 offscreen 无真实合成，
  与仓内多份报告一致的限制）。替代证据 = `TimelineGantt` 的 paint 逻辑由 `timeline_segments`
  的纯数据驱动，数据正确性已由 model 单测钉住；命中选择由
  `test_clicking_timeline_selects_matching_turn` 经信号入口验证。**如实说明**：颜色/字体度量
  层面的视觉验收需在真实桌面环境人工过一遍，本轮未做。

---

## 六、测试与验证

| 门 | 命令 | 结果 |
|---|---|---|
| 静态检查 | `.venv/bin/python -m ruff check pet/chat/widgets.py pet/chat/trajectory.py pet/chat/trajectory_widgets.py tests/test_chat_trajectory_view.py tests/test_chat_trajectory_model.py` | **All checks passed!** |
| 聚焦 | `QT_QPA_PLATFORM=offscreen pytest -q tests/test_chat_trajectory_view.py tests/test_chat_trajectory_model.py "…::test_empty_conversation_centers_prompt_and_composer_as_one_group"` | **21 passed** |
| 受影响族 | `QT_QPA_PLATFORM=offscreen pytest -q tests/test_chat_subsystem.py tests/test_chat_trajectory_view.py tests/test_chat_trajectory_model.py tests/test_chat_themes.py` | **188 passed / 1 skipped / 0 segfault**（唯一红 = `test_resize_keeps_following_reader_at_bottom`，见下） |
| 全量 | `QT_QPA_PLATFORM=offscreen pytest -q` | **9455 passed / 86 skipped / 22 failed**（2565s，**无段错误**） |

**22 条全量红的归属（逐条 `git stash` 回 `8f58f60` 复现证明，全在无关子系统、非本改动引入）**：

- 本改动 `git diff --numstat` 只触及 `pet/chat/widgets.py`(+101) 与 `pet/chat/modern_styles.qss`(+10)，
  加 4 个新文件；`prompt.py`/`models.py` **未改**。
- 22 条里 **21 条在完全无关的子系统**（config 热重载 / 后台服务门 / 灵动岛告警色 / 设置页跳转条 /
  animation 预热 / overlay 宿主 / windows node 环境 / click-talk / memory_recall），这些测试文件
  **对本改动代码零引用**（grep 证实；`test_memory_recall` 只 import `pet.chat.prompt`，而本次未改它）。
- **`test_resize_keeps_following_reader_at_bottom`**：`git stash push pet/chat/widgets.py pet/chat/modern_styles.qss`
  后 baseline 跑出**完全相同**的失败（`value=1124 max=1584`）—— 既有 offscreen 时序/flake，非本改动。
- 其余 11 条 stash 到 baseline 单跑：6 条**不依赖本改动即红**（确定性环境项，如 pnpm 节点版本发现
  拿到 `v22.13.1` 而非期望 `v18.20.5`、真实角色名发现），5 条 config-watcher/inotify/hot-reload 项
  **隔离单跑通过、仅在全量 9000+ 用例的 inotify「No space left on device」资源压力下 flake**。
  两集合都不含任何 chat 轨迹代码。

**架构红线**：改动限于 `pet/chat/` 会话展示层，无新增配置键、无平台分派/线程/生命周期变化。

---

## 七、已知限制与后续

- **子调用无逐条时长**：`activity` 行当前不带时间戳，故「子调用」视图单条时长恒显示 `—`。
  **触发条件**：若将来在 `ChatMessage.activity` 落逐条时间戳，`trajectory.py` 可直接补算，
  界面自动显示，无需改视图层。
- **视觉成色未在真实桌面验收**（offscreen 限制，见 §五）；真实上屏后的甘特配色、字体换行、
  三栏比例需人工过一遍。
- **懒构建后首次进轨迹页有一次构造成本**（一套子控件 + 一次 O(n) 派生），重会话（800 条）
  实测约 6 ms，用户无感；未做二次优化（无必要）。

---

## 八、风险与回滚

- **影响面**：只在 `ChatWindow` 顶层加一层「对话/轨迹」可见性切换 + 标题行两枚按钮；
  对话主路径、会话落盘、`ChatService`、分页/滚动/流式全部不动。
- **开关 / 配置迁移**：**无任何新增配置键**；切换状态每次开窗重置为「对话」（计划要求的最小侵入）。
- **回滚**：`git revert` 本提交即移除全部改动 —— 无残留落盘数据、无迁移需回退。
  4 个新增文件（`trajectory.py`、`trajectory_widgets.py` 及两个测试）随回滚删除，
  `widgets.py`/`modern_styles.qss` 恢复到基线。
