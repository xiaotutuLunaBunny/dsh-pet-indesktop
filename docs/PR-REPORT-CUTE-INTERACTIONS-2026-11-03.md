# PR 报告：可爱互动（抚摸 / 双击连击 / 犯困小憩）

> **基线**：`7aac0f7`（修复 ubuntu26+i3 开发态输入框打不进中文）
> **分支**：`main`　**日期**：`2026-11-03`
> **范围**：34 个文件（实现 3 新 + 15 改、测试 5 新 + 7 改、文档 2 新 + 2 改）
> **关联**：设置门禁记录见 [`SETTINGS-CHANGE-GATES.md`](SETTINGS-CHANGE-GATES.md)
> 的「2026-11-03 — 可爱互动」一节

---

## 一、核心特性

桌宠此前只有「点一下给随机回应」「按住把它搬走」两种触摸语义：指针在原地来回揉
和一路搬到别处，收尾完全一样；连点两下和隔三秒点两下完全一样；没人理它时它永远
精神抖擞。本刀在这三条既有路径上**各加一层识别**，把「撸它」「急着叫它」「它无聊
到睡着」变成能被认出来、并有各自回应的交互，同时保留全部既有反馈。

| # | 能力 | 用户看到什么 | 判据 |
|---|---|---|---|
| 1 | **来回抚摸** | 按住拖动时指针在原地来回揉 → 松手不再只回待机，而是播一段「被撸」回应并冒一句撒娇台词（「呼噜呼噜…（眯起眼睛）」之类） | `PatStrokeTracker`：往复折点 ≥2 次、单程 ≥10px、相邻折点间隔 ≤1.2s、参与判定的折点整体跨度 ≤140px、且往复落在松手前 2.5s 的新鲜窗口内 |
| 2 | **双击连击** | 短间隔内点两下 → 第二下不重播随机点击动画，换成更热烈的专属回应。第一下的 Q 弹 + 点击动画 + 点击台词逐字不变 | `DoubleTapGate`：两次按下间隔 ≤0.45s（兼容 macOS 默认双击间隔）；第三下重新起一对，不会连成机关枪 |
| 3 | **犯困小憩** | 长时间没有任何互动 → 先打哈欠、再小憩一次；期间碰一下就「惊醒」并给一句台词，刚醒有冷却不会立刻又困 | `SleepyMachine`：`awake → 75s → yawned → 120s → napping`，任何触摸唤醒并进入 12s 冷却；关闭开关即清空困意状态 |

**红线 / 不变量**（都在测试里钉住，不是承诺）：

- **不替换任何既有反馈**：普通拖拽松手仍走原待机收尾链（`test_plain_drag_release_stays_on_the_idle_chain`、
  `test_carrying_the_pet_away_is_just_a_drag`）；单击仍走原点击反馈（只有短间隔内的第二下被消费）。
- **开关关掉 = 回到改动前**：三键任一关，对应链的簿记与出演全部消失（`test_pat_switch_off_records_nothing`、
  `test_double_tap_switch_off_keeps_plain_clicks`、`test_sleepy_switch_off_never_starts_the_beat`）。
- **不抢既有表演的画面**：唱歌中、Agent 联动在播/在排队、sprite 飞行中、被拎着时——可爱互动
  **跳过而不是排队**（`test_busy_pet_is_not_interrupted`、`test_reactions_are_skipped_while_the_sprite_is_flying`）。
- **素材缺失只降不炸**：`clip_for` 取第一个存在的候选，一个都没有就只出台词；出演回调失败也只是不演
  （`test_missing_clips_degrade_to_a_line_only`、`test_clip_for_returns_none_without_material`）。
- **既有优先级不动**：「点击触发黄金回旋」开着时，连点继续用来累计圈数，双击让位
  （`test_double_tap_yields_to_golden_spin_on_click` 两侧拓扑各一条）。
- **开关默认值只有一个口径**：`FLAG_DEFAULTS` 是唯一声明处，配置出厂值、`normalize`、
  两个拓扑的运行期热读、菜单勾选初值全读它，`test_flag_defaults_match_the_config_defaults`
  拿 `Config._initial_data()` 逐键对账（本仓红线：声明的默认与运行期缺省不许分家）。

## 二、修改文件说明

数据取自 `git diff --numstat`（已跟踪）与新增文件的实际行数（未跟踪，全部为新增）。

### 实现

| 文件 | 增删 | 改动意图 |
|---|---|---|
| `pet/cute_touch.py` | +361（新） | 三条链的**纯判据层**：`PatStrokeTracker` / `DoubleTapGate` / `SleepyMachine` 三个状态机 + 阈值常量 + `CLIP_CANDIDATES` 素材候选 + 台词池 + `FLAG_DEFAULTS`/`CUTE_FLAG_KEYS`/`flag_on`（开关默认值的**唯一来源**，见下方「默认值只有一个口径」）。与渲染拓扑无关、不读墙钟、不起定时器（时钟由调用方注入或显式传 `now`/`dt`），所以 offscreen 测试能同步直调、不用 sleep 赌时序 |
| `pet/window_cute_touch.py` | +227（新） | legacy `PetWindow` 侧接线：把鼠标采样点/松手/点击喂给判据层，按配置决定出演与台词，用**一张 1s 单发节拍**推进困意。`sync_enabled` 收口启停——犯困关掉时表根本不启动。`_flag` 的兜底走 `FLAG_DEFAULTS`，`_react(…, quiet_if_played=True)` 让「演成了就不冒泡」 |
| `pet/sprite_cute_touch.py` | +283（新） | overlay 侧接线（同一份判据的第二份薄接线）：困意节拍挂在 `host.extras` 的 tick 链上、**不新建 QTimer**；按下当场惊醒（不等 1s）；忙时跳过不排队。出演/台词/忙判定都经注入回调落到壳层，本模块不 import shell，只读 sprite 的 `interaction_state`/`dragging`/`library` 三面。`_flag` 与窗口侧同口径（同一个 `FLAG_DEFAULTS`），`_react` 同样支持 `quiet_if_played` |
| `pet/config.py` | +13 / −0 | `_initial_data` 加三键（默认 **True**，与 `cute_touch.FLAG_DEFAULTS` 逐键一致，注释写明「加在既有反馈之上」）、`normalize` 用 `_bool_or_default` 防字符串布尔误开、三键进 reload 白名单（热改生效的前提） |
| `pet/window.py` | +4 / −0 | 两处采样调用：`mousePressEvent` 里 `_effects_on_press()`（作废上一把的抚摸往复）、`mouseMoveEvent` 拖拽分支里 `_effects_note_drag_motion(g.x())`。窗口文件不长逻辑，接线面全在 mixin |
| `pet/window_optional_services.py` | +56 / −1 | `WindowFeatureGateMixin`：`_cute` 槽位与惰性安装、三个 `set_cute_*_enabled` 写入口（写配置 + 落盘 + `sync_enabled`）、`_effects_consume_click` 收口双击、`_effects_on_release`/`_on_hidden`/`_on_shown`/`sync_*` 四个既有钩子各加一行转发 |
| `pet/overlay_shell.py` | +106 / −4 | 壳侧接线：`_build_host` 建世界并放进 `host.extras` 尾段（消费方读结算后的 sprite 状态）；`_wire_host_overlay` 注入 `_press_cb`/`_drag_motion_cb` 两个采样面；`_on_sprite_click_release` 里双击消费排在既有点击路由之后、`committed` 分支里拖拽松手接抚摸；三个注入回调 `_cute_play`（走该 sprite 宿主的 `behavior.play_once`）/`_cute_say`（走它自己的自言自语落点，**不硬塞主宠气泡**）/`_cute_busy`（唱歌 + 联动在播/排队）；`_wire_sprite_removed_hooks` 补第四条注销监听（漏挂 = 每退一只宠泄漏一份强引用）；整窗 pause/resume 各转发一次 |
| `pet/overlay_window.py` | +11 / −0 | 通用 overlay 窗口的两个可选回调位（`_press_cb`、`_drag_motion_cb`）：按下通知放在**拖拽闸门之前**（锁定位/未按 SHIFT 的按下同样是真实触摸，犯困中被点该醒，只是不许挪窝）；拖拽采样取**全局 x**（跨屏移交后本窗原点变了，全局口径才不会把换屏跳变读成折返）。未接线 = 零副作用 |
| `pet/screen_host.py` | +1 / −0 | `ScreenHost.cute` 字段（与 `probe`/`throw_egg` 同处的每宿主世界位） |
| `pet/context_menus/shared.py` | +32 / −0 | `CUTE_TOUCH_SWITCHES` 三元组常量 + `add_cute_touch_menu`：一个子菜单三行可勾选，勾选初值走 `cute_touch.flag_on`（与运行期热读同一个函数）。宿主缺任一套方法名 → **整组从菜单退场**（不摆点了没反应的活开关）；三行都不挂 `closeOnTrigger`（勾完一项还要接着看下一项） |
| `pet/context_menus/registry.py` | +6 / −0 | `cute_touch` 的 label/icon/`MenuActionSpec`（`MENU_ACTIONS.ids` 与 `available_ids` 都从 `_specs` 派生，注册即完成） |
| `pet/menu_templates/modern-default-v1.json` | +2 / −1 | 默认模板「桌宠控制」末位加 `cute_touch`（紧随「边缘探头」） |
| `pet/sprite_menu_facade.py` | +23 / −0 | overlay 菜单宿主的三个 setter，`_set_cute_flag` 只写 config 键 + 落盘。等价性注释：sprite 世界每次判定前热读同一个键，直写配置即等价、立即生效——窗口版多那次 `sync_enabled()` 只负责停常驻节拍，sprite 侧节拍在宿主 tick 链上没有单独要停的 QTimer |
| `pet/settings_pet_controls.py` | +11 / −0 | 三个 `ToggleSwitch` 的构造与初值（从配置读，默认开） |
| `pet/settings_interaction.py` | +33 / −0 | `build_cute_rows`：三行 `SettingRow`（标题/说明/hint 里如实披露与黄金回旋的互斥）；`build_interaction_domain` 的「点击与音效」标签末尾挂上「可爱互动」组 |
| `pet/modern_settings_dialog.py` | +4 / −0 | `_write_config` 里三键写回（紧跟 `edge_probe_enabled`，随设置窗关闭的既有保存路径，不新增） |
| `pet/settings_default_marks.py` | +3 / −0 | 行键→配置键映射（与顶层键同名，登记后「已修改」标记与单项重置覆盖这三行） |
| `pet/settings_page_guide.py` | +1 / −0 | `SECTION_GUIDE` 补「可爱互动」组描述（覆盖率守卫是机器门，缺了直接红） |

### 测试

| 文件 | 增删 | 覆盖 |
|---|---|---|
| `tests/test_cute_touch.py` | +284（新，26 例） | 纯判据 seam：往复计数、幅度/节奏/跨度/新鲜度四条负例、会话重置、双击窗口与第三下重起、困意三段与重复哈欠、唤醒冷却、关闭清态、`clip_for` 三种降级、台词池与坏 rng 兜底、**`FLAG_DEFAULTS` 与 `Config._initial_data()` 逐键对齐**、`flag_on` 缺键/非配置对象/`.get` 抛异常时回落到声明的默认值而不是关、四个台词池非空 |
| `tests/test_pet_cute_touch_window.py` | +293（新，12 例） | 真实 `PetWindow` + 合成 `QMouseEvent`：摸→松手出演、普通拖拽不受影响、开关关掉回到旧行为、双击升级第二下、第三下回落普通、与黄金回旋让位、闲到打哈欠再小憩、小憩中被碰醒、犯困关掉时不起表、三开关写穿到控制器、**无哈欠素材时降级成一句台词** |
| `tests/test_sprite_cute_touch.py` | +307（新，19 例） | 世界层：作用对象是**被点/被摸的那只**、搬走只是拖拽、开关关时不记账、双 sprite 会话不串、双击只消费第二下、慢点不算双击、黄金回旋让位、无气泡小憩（演成才闭嘴）、按下惊醒、冷却、拖拽中不推进困意、关掉清簿记、素材缺失降级只出台词、**缺哈欠素材时哈欠补台词**、忙时打断、飞行中跳过、`forget`  dropped 全部簿记、隐藏 overlay 冻结困意时钟 |
| `tests/test_overlay_cute_touch.py` | +189（新，6 例） | 端到端接线：世界进 `host.extras` 链、真实 `ShellOverlayWindow` 事件链下原地揉给出抚摸、跨屏搬走不是摸、双击升级第二下、抚摸开关关掉时拖拽收尾一字不动、困意沿宿主 tick 推进 |
| `tests/test_cute_touch_menu_settings.py` | +246（新，9 例） | 两个入口的契约：单 id 子菜单 + 模板锚点、布局解析保留、三行可勾选且初值镜像 cfg、toggle 打到对应 setter、宿主缺能力时整组退场、两个宿主都暴露三 setter、设置页三行在互动域且默认勾选、保存写回三 False 并 round-trip、三行进默认标记（含「默认：开」与单项重置）、三行按「抚摸/双击/犯困」可搜 |
| `tests/test_menu_layout.py` | +3 / −0 | 注册 id 集加 `cute_touch`；`pet_controls` 期望标签序列加「可爱互动」 |
| `tests/test_settings_interaction_tabs.py` | +1 / −1 | `section_titles("click")` == `["输入", "点击反馈", "可爱互动"]` |
| `tests/test_config_schema.py` | +3 / −0 | reload 白名单快照加三键 |
| `tests/test_feature_modules_gating.py` | +3 / −0 | `cute_touch` 进 `CORE_MENU_ACTION_IDS`（触摸本身的反馈，不是可停用模块，永远不被门控） |
| `tests/test_sprite_menu_parity.py` | +13 / −0 | 面板奇偶校验：菜单三行初值 True、取消勾选直写 config 键，并断言 sprite 世界的 `_flag` 真的读到 False（写回↔热读闭环同一条用例内验证） |
| `tests/test_settings_slot_config_route.py` | +5 / −1 | `main_only` 清单登记三键（子宠页改它们落主配置，与 `edge_probe_enabled` 同口径） |
| `tests/test_architecture.py` | +4 / −1 | `MODERN_SETTINGS_DIALOG_PY_LINE_BUDGET` 按实测校准（带日期注释，只随实测上调，不为达标压行） |

### 未改动（有意为之）

- `pet/features.py` / `pet/feature_activation.py`：可爱互动是核心触摸面的一部分，不是可停用模块，
  不进 `feature_activation` 清单。
- `pet/window.py` 的点击反馈、`behavior.play_once` 的待机收尾链、`golden_spin`/`edge_probe` 世界本体：
  零改动，只在既有钩子上多一次转发。
- 台词池不新增 `persona_presets/*.json`：这三条链的台词是固定语料、与「表达风格」正交，
  改预设文件反而会污染 `dialogue_mode`/`dialogue_phrases` 的语义
  （见 `PERSONA-PHRASES-PRESET-STORAGE-2026-09-08.md`）。
- 不新增控件类型、不新增 QSS 令牌（复用 `ToggleSwitch` / `SettingRow` / `add_submenu`）。

## 三、实现要点

**为什么判据层单独一个模块。** 三条链的判据都只是「采样进、事件出」——往复怎么数、
间隔算不算双击、闲了多久该打哈欠，跟宠物是 QMovie 窗口还是 overlay 里的 sprite 毫无
关系。两种拓扑各有一份薄接线，判据只有一份，不会出现「窗口版摸着像摸头、overlay 版
摸着像拖走」的语义漂移。这也是本仓既有 `sprite_edge_probe` / `edge_probe` 的做法。

**抚摸为什么要求「跨度小」。** 按住拖动本来就是搬走宠物；只数方向翻转会把「慢慢拖着
看它」判成抚摸。折点串的整体跨度（`PAT_MAX_SPAN_PX`）+ 单程最小行程（`PAT_STROKE_MIN_PX`）
两条一起，才能把「在原地揉」和「一路搬走」「手抖」分开；再加新鲜窗口（`PAT_WINDOW_S`），
摸完停顿一会儿再松手不会追溯成「刚才在摸」。

**困意的两种时间推进方式刻意不同。** legacy 用一张 1s QTimer（`sync_enabled` 只在开关
开着时启动）；overlay 把困意挂在已有的每帧 tick 链上，`dt` 形参不参与推进、只用注入时钟
比对墙钟差。前者需要一个「不新增常驻高频定时器」的收口，后者本来就有节拍，再建一张表
纯属浪费。副作用是唤醒时机不同：窗口版最晚晚 1 秒，sprite 版按下当场醒——sprite 侧按下
就是按下，没有窗口焦点那层间接。

**忙时「跳过」而不是「排队」。** 窗口版有 `request_link_anim` 队列，可以把哈欠排在联动
动画之后；sprite 世界的困意是**此刻**的状态，排在一段别的表演后面会变成几十秒后的突然
哈欠。所以 sprite 侧在唱歌/联动/飞行/被拎着时直接不演，状态机照常推进（也因此不会演第二遍）。

**菜单是一个 id 挂子菜单，不是三个 id。** 用户自己编排过的布局与 `modern-default-v1`
模板里只会出现 `cute_touch` 这一个 id；新增三个 id 对老布局不生效（凭空多出的 id 不落位），
等于老用户看不到新功能。`add_quiet_mode_menu` / `add_harness` 已是同一先例。

**写回与热读是一对。** 三键都进 reload 白名单，两个拓扑的运行期每次判定现读配置
（`_flag`），所以菜单勾选或设置页保存**当场生效**，不需要重启；面板奇偶校验用例把「写回
→ 世界读到」放在同一条用例里断言，防止将来某一侧改成缓存而静默失联。

**「宿主缺能力时整组退场」。** 菜单 builder 先探测宿主的三个 setter，缺任何一个就返回
`None`——整组不进菜单。测试用一个刻意对这三个名字抛 `AttributeError` 的 fake 来验证这条路
（fake 若用 `__getattr__` 返回万能 lambda，这条判据永远测不到）。

**默认值只有一个口径（实机探针逼出来的一条）。** 首版把「运行期热读缺省」写成
`config.get(key, False)`，而 `Config._initial_data` / `normalize` 声明的默认是 **True**。
mock 配置里键总是存在，用例全绿；真机用真实 `Config` 跑事件链时三条链**一个都不响应**——
这就是本仓 AGENTS.md「配置默认值 / 规范化默认值 / 运行时缺省必须同一个值」红线要防的事故。
修法是把默认收成一个来源：`cute_touch.FLAG_DEFAULTS`（唯一声明处）+ `flag_on(config, key)`
（缺键、非配置对象、`.get` 抛异常都回落到声明的默认，显式 `False` 仍然赢），两个接线层的
`_flag` 与菜单勾选初值全部改读它；`test_flag_defaults_match_the_config_defaults` 直接拿
`Config._initial_data()` 与 `FLAG_DEFAULTS` 逐键对比，把「以后有人只改一处」钉死在测试里。

**「无声的表演」只在**演成了**之后才闭嘴。** 犯困链刻意让打哈欠不冒泡（困意不该吵到用户），
但真实角色库里没有哈欠素材时，第一步变成完全不可见，与「素材缺失只出台词」的降级口径自相
矛盾。`_react(..., quiet_if_played=True)` 把判据从「事件是不是 yawn」改成「这一段到底播出
去了吗」：播出动动画就闭嘴，没素材才补一句 `YAWN_LINES`。

## 四、性能分析

**方法（可复现）**：`.venv/bin/python .scratch/cute-interactions-2026-11-03/real_machine_probe.py`
（原始输出同目录 `probe-output.txt`；`.scratch/` 是本仓 issue tracker 的本地目录、按
`.gitignore` 不入库，所以探针本身不在本次提交里——复现命令与原始输出已原样抄在本节与 §五）。
环境：Ubuntu 26 / i3，Python 3.x + PySide6（venv `.venv`），真实 `xcb` 平台插件，
双屏 DP-4 2560×1600 + HDMI-0 1920×1080；采样在**全量测试套件结束后**的空载机器上进行
（避免 CPU 争抢污染计时）。样本量：世界 tick 每档 3 次 × 4000 帧取最小值；菜单装配
best-of-40，并重复整轮探针 3 次取 delta 区间。

### 1. 稳态开销：世界每帧 tick（overlay 拓扑，每宿主每帧一次）

| 指标 | 实测 | 归属 |
|---|---|---|
| 三开关全开、3 宠 | **3.30 µs/帧** | 新增（本刀） |
| 三开关全开、1 宠 | 3.06 µs/帧 | 新增 |
| 三开关全关、3 宠 | 2.35 µs/帧 | 新增的**下限成本**（早退路径） |
| 净增（3 宠全开 − 全关） | **+0.95 µs/帧** ≈ 0.32 µs/宠/帧 | 新增 |
| 占 60 Hz 帧预算（16.67 ms） | 3.30 µs = **0.020%**；净增 0.95 µs = 0.0057% | — |

其余两份探针轮次给出 3.25/3.32 µs（全开）与 2.31/2.33 µs（全关），波动 <3%。

**触发频率**：`tick` 由 `ScreenHost.extras` 每帧调用（overlay 拓扑，与探头/彩蛋世界同频）；
全关时是「一次 `config.get` + 两个空表判断」的早退，不做任何簿记。抚摸记账只在**按住
拖动**时的 `mouseMove` 上发生（一次 float 存仓 + 至多一次比较）；双击记账只在点击时发生；
犯困节拍 legacy 侧 1s 一次、且只在开关开着且窗口可见时存在（隐藏即 `on_hidden` 停表）。

### 2. 新增路径的绝对成本：右键菜单装配

| 指标 | 实测 | 归属 |
|---|---|---|
| 装配整个右键菜单（含「可爱互动」子菜单） | 30.01 ms | 既有 |
| 同一菜单、摘掉 `cute_touch` 后 | 28.69 ms | 基线 |
| **一个 id 带三个可勾选行的净成本** | **+1.31 ms**（三轮复测 +0.85 / +1.31 / +1.81 ms） | 新增 |

频率 = 用户每次右击桌宠一次；不在任何循环或每帧路径上。三次复测的散布（±0.5 ms）与
QMenu 装配本身的抖动同量级，量级结论稳定：**个位数毫秒、每次用户主动弹出时一次**。

### 3. 系统调用 / 线程 / 网络 / 磁盘

- **新增线程：0**。legacy 侧只有一个 `QTimer`（1000ms 单发节拍，主线程、`sync_enabled`
  收口启停），overlay 侧完全复用既有 tick 链，**没有**新建定时器。
- **新增系统调用 / 网络：0**。三条链全是内存内判据。
- **磁盘写：只在用户主动改开关时**（菜单勾选或设置窗保存 → 既有 `Config.save`），
  频率 = 用户操作次数，不随帧数或时间增长；运行期读是内存中的 `Config.data`。

### 4. 内存

| 指标 | 实测 |
|---|---|
| 5 宠各按一次 + 各喂一个移动点后 | 世界内 **10** 条簿记（≈2/宠：抚摸会话跟踪器 + 困意机；双击门只在真点击时才建） |
| 逐宠 `forget` 后 | **0**（注销监听接进 `overlay.remove_sprite` 的第四条，退出宠物不残留） |
| 三开关全关时 | **0**（不建表） |
| 上限 | 正比于在窗宠数（身份固定 0..128），每条是几个 float 加一个折点 `deque` |

`_turns` 折点队列在**单次拖拽会话内**只增不减（按新鲜窗口在读取时过滤），下一次按下
`reset()` 即清空——所以它不跨会话累积；极端情形是用户按住揉非常久，每达到 10px 振幅的
方向翻转才存一条，量级为数百条 × 两个 float。

**结论**：① 稳态开销——overlay 每帧 +0.95 µs/3 宠（帧预算的 0.006%），legacy 稳态**无新增
每帧成本**（事件驱动 + 一张可选的 1s 表）；② 新增路径绝对成本——菜单 +1.3 ms/每次弹出，
记账路径 +一次 float 存取/每次拖动采样；③ 无新线程、无新系统调用/网络/磁盘（除用户改开关
那一次落盘）；④ 内存 = 每宠 2 条簿记，`forget` 归零实测，开关全关归零实测。

## 五、实机运行记录

本机真实环境（Ubuntu 26 + i3，**真实 `xcb`**，不是 CI、不是 offscreen、不是 mock 素材库）。
命令：

```
.venv/bin/python .scratch/cute-interactions-2026-11-03/real_machine_probe.py
```

探针用**真 `OverlayShell` + 真 `ShellOverlayWindow` + 真 `QMouseEvent`** 走四条链，
并把**真实角色素材库**（内置角色 shenshen，`MovieLibrary().names()` = 51 段可播素材）
与端到端用例的假库各跑一轮。原始输出全部在 `probe-output.txt`，关键行原样摘录：

**① 素材命中面（回答「用户实际装了的角色上到底演什么」）**

```
real_library character=shenshen playable_clips=51
clip kind=pat chosen='点击回应-挠痒咯咯笑'      candidates=['撸猫', '点击回应-挠痒咯咯笑', '原地敲击桌面互动']
clip kind=double_tap chosen='点击回应-元气挥手'  candidates=[...]
clip kind=yawn chosen=None                      candidates=['哈欠连天', '超大伸懒腰']
clip kind=nap chosen='原地小憩沉眠'              candidates=['原地小憩沉眠']
clip kind=wake chosen=None                      candidates=['打瞌睡被惊醒', '被吓一跳（炸毛）']
```

内置角色**没有**哈欠与惊醒素材。这直接暴露了一个设计缺陷并促成一次修复：困意链原本是
「无声表演」（打哈欠刻意不冒泡），素材缺失时第一步就**完全不可见**——与本模块自己声明的
「一个素材都没有就只出台词不出动画」的降级口径矛盾。据此把「演成了才闭嘴」写进两侧接线
（`quiet_if_played`），哈欠没素材时降级成一句台词（`YAWN_LINES`）。
消融证据：把 `cute_touch.YAWN_LINES` 临时置空后，新增的两条用例
（`test_sprite_cute_touch.py::test_yawn_without_material_falls_back_to_a_line`、
`test_pet_cute_touch_window.py::test_yawn_without_clip_says_it_is_sleepy`）**双双变红**，
恢复后全绿。

**② 真事件链（真实素材库那一轮，`real_lib`）**

```
chain[real_lib] hit_test=ok pos=(1734, 948)
chain[real_lib] pat  plays=['点击回应-挠痒咯咯笑'] says=['头发要被揉乱啦…但是很舒服']
chain[real_lib] double_tap plays=['点击回应-元气挥手'] says=['在的在的，这么急找我呀？']
chain[real_lib] sleepy yawn_plays=[] yawn_says=['我先眯一下下，有事叫我'] nap_plays=['原地小憩沉眠']
chain[real_lib] wake plays=[] says=['刚刚明明在工作！真的！'] sleepy_after=False
```

四条链在真实素材 + 真实窗口事件下全部命中：原地揉 → 被撸动画 + 撒娇台词；连点两下 →
专属回应；闲到 → 台词顶上的哈欠 + 120s 的小憩动画；小憩中被点 → 当场惊醒台词且
`sleepy_after=False`（困意机确实复位）。假库轮同四步演的是 `撸猫 / 点击回应-元气挥手 /
哈欠连天 / 原地小憩沉眠 / 打瞌睡被惊醒`，逐段与候选首选一致。

**③ 边界与失败路径的实机观察**

- 素材缺失 → 只出台词、**绝不硬绑**（上面 `yawn`/`wake` 两轮，`plays` 为空而 `says` 非空）。
- 「上一条链还在演」时可爱互动让位：探针第一轮（未逐个复位 sprite）双击与惊醒都是
  `plays=[] says=[]`——**忙判据把增量挡住了**，这是预期行为而不是接线断了；逐个手势复位
  `interaction_state` 后同一套事件就正常出演（探针把复位前后的原始行都留在日志里）。
- 命中图过期会让整条链空跑：① 的揉搓把宠物搬走 60px，沿用旧坐标时后续两步静默无反应，
  重新取命中点（`aim`）后恢复——与端到端用例里同一条纪律（换绑后必须重建命中图）。

**④ 为什么「用户肉眼确认」不在本轮记录里**：本机此刻有一个**改动前**启动的常驻实例
（`python -m pet --slot 0`，PID 9986，19:14 启动），它加载的是旧代码；新交互要用户**重启
桌宠**后才能在桌面上看到。为避免与它抢运行时标记/争屏幕，本轮不重启用户的实例，改由
上述真事件链探针承担「用户可见行为的确认」（同一套 Qt 事件路径、真实素材、真实窗口）。
重启后需要人工复核的仅剩两件事：菜单里「可爱互动」子菜单的实际观感、以及设置页
「互动 · 点击与音效 → 可爱互动」三行的排版。

**⑤ 触屏/触控板的抚摸**：本机无触屏设备，无法自动验证，也不推断（登记在 §七）。

## 六、测试与验证

| 门 | 命令 | 结果 |
|---|---|---|
| 静态检查 | `.venv/bin/python -m ruff check pet tests scripts` | **All checks passed!**（缝合改动后重跑，重复定义/残留 import 不交给 CI） |
| 聚焦（新增判据 + 两侧接线 + 端到端 + 菜单/设置） | `.venv/bin/python -m pytest -q tests/test_cute_touch.py tests/test_pet_cute_touch_window.py tests/test_sprite_cute_touch.py tests/test_overlay_cute_touch.py tests/test_cute_touch_menu_settings.py` | **72 passed in 10.94s**（`QT_QPA_PLATFORM=offscreen`） |
| 受影响族 | `tests/test_menu_layout.py tests/test_sprite_menu_parity.py tests/test_settings_interaction_tabs.py tests/test_config_schema.py tests/test_architecture.py tests/test_settings_page_guide.py tests/test_feature_modules_gating.py tests/test_settings_slot_config_route.py tests/test_pr_report_discipline.py` | **579 passed / 4 skipped / 3 failed**，三条失败全是 `test_settings_page_guide.py` 的跳转条几何用例（`anchor_bar_does_not_stick` / `anchor_bar_converges_from_both_initial_states` / `anchor_bar_holds_across_jump_resize_and_domain_navigation`）。**已证明与本刀无关**：`git worktree add --detach /tmp/... HEAD`（干净基线，无本次改动）跑同三条 → **同样 3 failed**（34.20s），本机字体/几何环境问题；单独复跑也是确定性失败（29.50s），不是满载抖动 |
| 满载复跑 3 遍（时序族） | `pytest -q <cute 五文件>` × 3，**与全量套件同时跑**（CPU 打满，比 CI 慢 runner 更狠） | **72 passed 11.86s / 72 passed 11.89s / 72 passed 11.80s**（三轮零抖动；两侧接线与端到端用例都走真实 Qt 事件循环 + 注入时钟，没有固定 sleep） |
| 全量 | `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q -p no:cacheprovider` | 待补 |
| 断言有效性 | 判据/接线未实现时新用例先红（23 例 + 9 例），实现后转绿；默认值对齐用例在首版 `get(key, False)` 下红；缺哈欠素材两条降级用例在 `YAWN_LINES` 置空后**双双变红**（消融） | 见 §五① 与本表 |
| 架构红线 | `tests/test_architecture.py`（退役模块不被重新 import、`MODERN_SETTINGS_DIALOG_PY_LINE_BUDGET = 2726` = 实测 `wc -l` 2726、`WINDOW_PY_LINE_BUDGET` 未动） | **通过**（含在上一条 579 例里） |
| 空白 | `git diff --check` | **通过**（无输出） |

## 七、已知限制与后续

- **素材覆盖不完整**：`CLIP_CANDIDATES` 是「取第一个存在的」，非默认角色包多数只有台词、
  没有专属「被撸/哈欠/小憩」动画。降级路径有测试（`test_missing_clips_degrade_to_a_line_only`），
  但「每个角色都有抚摸动画」需要素材生产，不在本刀。实机记录里逐角色登记实际命中。
- **犯困阈值是全局常量**（75s/120s/12s），没有做成设置行：它不表达偏好，是「多久不理它算闲」
  的产品节奏。真需要调的用户出现后，按门禁第 5 条（`advanced` 披露）再加。
- **双击与「点击触发黄金回旋」互斥**，由优先级而非 UI 置灰承担（说明文字如实披露）。若
  后续要做「两者共存」，得给连点定义第三条语义，不是本刀范围。
- **触摸板/触屏**：抚摸判据吃的是指针水平折点。触控设备上的「抹」是否产生足够的 `mouseMove`
  采样未在本机验证（本机无触屏），如实标记为未验证，不推断。
- 菜单文案与设置行文案同词（「来回抚摸」），若后续要按角色换风格，两处都需同步——
  `CUTE_TOUCH_SWITCHES` 是唯一来源，设置页标题不是（有意保留两处独立措辞的空间）。

## 八、风险与回滚

- **影响面**：`mousePressEvent` / `mouseMoveEvent` / 点击与拖拽松手路由 / overlay 的
  `extras` tick 链 / `_wire_sprite_removed_hooks` / 设置窗写回 / 菜单 builder。默认**开**，
  所以升级用户的交互面会变——这是本刀的目的，不是副作用。
- **配置迁移**：3 个全新键，无旧键改名、无旧入口退役、无别名需要去向；老配置文件缺键时
  由 `normalize` 取默认 True，不会让功能消失。
- **回滚**：`git revert` 即可，无残留状态——三条链都不落盘任何运行时状态（困意是内存态，
  重启清零），新增键在旧版本里只是被 `Config` 忽略的多余字段，回滚后重开旧版本不会崩。
  临时关闭（不回滚代码）用三个开关任一入口：菜单「可爱互动」子菜单或设置「互动 · 点击与音效
  → 可爱互动」，写回即生效。
