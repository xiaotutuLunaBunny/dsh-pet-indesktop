# 复杂互动增补与小跟班「心心」（2026-11-04）

> **基线**：`main`（2026-11-03 可爱互动三链之上）
> **分支**：`main`　**日期**：`2026-11-04`
> **范围**：30 个文件（实现 10 新 + 15 改、测试 9 新 + 4 改、文档 3）
> **关联**：先例见 [`PR-REPORT-CUTE-INTERACTIONS-2026-11-03.md`](PR-REPORT-CUTE-INTERACTIONS-2026-11-03.md)；
> 设置准入见 [`SETTINGS-CHANGE-GATES.md`](SETTINGS-CHANGE-GATES.md) 的「2026-11-04」一节；
> 功能说明见 [`FEATURE-CUTE-INTERACTIONS-EXT-2026-11-04.md`](FEATURE-CUTE-INTERACTIONS-EXT-2026-11-04.md)。

## 一、核心特性

在既有单击 / 拖拽 / 弹弓 / 可爱互动三链**之上**再叠六条增量链：摸头揉搓（点头部热区）、
视线跟随（空闲跟随光标）、抛掷反应（甩出撞墙 / 落地分档）、投喂饥饿（喂四食 + 饱食衰减）、
心情亲密度（正负互动养成换台词池与待机）、小跟班「心心」（程序化蓝色小肥鱼跟随主宠）。
用户看到的变化：摸头有专属开心回应、可选的眼神跟随、被甩会吐槽 / 装晕 / 吓一跳、能喂它、
它有了"心情"、旁边可跟一条小鱼。**原有反馈一字不改**——每条链只在识别出新语义时追加演出。

| # | 能力 | 说明 |
|---|---|---|
| 1 | 摸头揉搓 | `cute_head_pat.is_head_hit` 用 `catalog.character_head_box` 换算矩形判定落点；命中在普通点击之上追加回应 |
| 2 | 视线跟随 | `cute_gaze.GazeFollow.tick(dt, cursor_x, center_x)`：空闲 >3s 后指数趋近，死区 15px、限幅 ±28px、翻面 40px；忙则归零 |
| 3 | 抛掷反应 | `cute_flick.FlickReaction`：碰壁 ≥200px/s（同墙 0.6s 冷却）吐槽，落地 peak≥500 受惊 / ≥2 撞头晕；不碰物理积分 |
| 4 | 投喂饥饿 | `cute_feed.HungerMachine` 0–100 衰减 0.15/s；`offer` 满腹(≥85)拒绝 / 偏好零食专属 / 正常吃；60s 提示、240s 讨食 |
| 5 | 心情养成 | `cute_mood.MoodMachine` 亲密度 0–100（正负事件累积、0.02/s 回落）；四档换台词池与待机候选；逐宠落 `cute-mood-slot-N.json` |
| 6 | 小跟班 | `cute_companion` 七态状态机 + `QPainter` 程序化绘制；独立跟随透明小窗 `cute_companion_window`（复用气泡跟随器模式） |

**红线 / 不变量**：既有 8 个可爱互动测试文件一字不改且全绿；`cute_touch` 子菜单恒三行、
`pet_controls.children[-1] == "cute_touch"`、`host.extras[-1] is host.cute`、click 页组名
（输入 / 点击反馈 / 可爱互动）——这些对外契约全部保持，为本刀改的是**生产代码去适配契约**，
不是改契约测试。

## 二、修改文件说明

### 实现

| 文件 | 增删 | 改动意图 |
|---|---|---|
| `pet/cute_extra.py` | 新 +43 | 六键默认值的**唯一集中处** `EXTRA_FLAG_DEFAULTS`（各模块 `FLAG_DEFAULTS` 汇入）+ `flag_on` |
| `pet/cute_head_pat.py` | 新 +100 | 摸头判据：头部热区 + clip 候选 + 台词池 |
| `pet/cute_gaze.py` | 新 +117 | 视线跟随状态机（注入时钟、常量阈值） |
| `pet/cute_flick.py` | 新 +165 | 抛掷反应纯函数（碰壁冷却 + 落地分档） |
| `pet/cute_feed.py` | 新 +199 | 饥饿机 + 投喂判定 + 食物清单唯一来源 `FOODS` |
| `pet/cute_mood.py` | 新 +216 | 心情 / 亲密度养成 + 原子落盘 / 重载 / 节流 |
| `pet/cute_companion.py` | 新 +256 | 跟班七态状态机 + `paint_companion` 纯绘制（不触外部） |
| `pet/cute_companion_window.py` | 新 +169 | 拓扑无关的独立跟随透明小窗 |
| `pet/window_cute_extra.py` | 新 +398 | legacy 一个控制器收六链采样点 |
| `pet/sprite_cute_extra.py` | 新 +376 | overlay `host.extras` 世界（play/say/busy 注入回调） |
| `pet/config.py` | +21 | 六键 `_initial_data` / `normalize`（防字符串布尔）/ reload 白名单三处登记 |
| `pet/context_menus/shared.py` | +82 / −2 | `add_cute_advanced_menu`（四开关逐行独立降级）+ `add_feed_menu` / `add_companion_toggle`；`add_cute_touch_menu` 精简回三行 |
| `pet/context_menus/registry.py` | +16 | 注册 `cute_advanced` / `feed` / `companion_toggle`（LABELS / ICONS / spec / import） |
| `pet/menu_templates/modern-default-v1.json` | +3 | pet_controls 子节点加三 id、置于 cute_touch **之前**（cute_touch 保持末位） |
| `pet/overlay_shell.py` | +167 / −1 | `create_cute_extra_world` + `host.extras=[probe,throw_egg,cute_extra,cute]`（cute 末位）；点击热区 / bounce / feed / companion 接线 |
| `pet/window.py` / `window_optional_services.py` | +19/−3 / +102/−1 | 采样转发（press 坐标 / click / physics / tick 光标）+ 六 setter 面 + 懒装配 |
| `pet/sprite_menu_facade.py` | +45 | 六个 `set_cute_*_enabled` 直写配置 + `on_feed` / `on_companion_toggle` / `companion_active` |
| `pet/sprite_physics.py` | +9 | 结算后抛 bounce/rest 事件供壳层观测 |
| `pet/settings_interaction.py` | +80 / −1 | 六行 `build_cute_extra_rows`（折进「可爱互动」组，不新建组）+ `save_cute_flags`（九键写回一处） |
| `pet/modern_settings_dialog.py` | +4 / −4 | `_write_config` 的九键写回抽成一行 `settings_interaction.save_cute_flags(self)`（行数回预算 2726） |
| `pet/settings_pet_controls.py` | +22 | 六枚 `ToggleSwitch` 建控 + 初值读 `EXTRA_FLAG_DEFAULTS` |
| `pet/settings_default_marks.py` / `settings_search.py` / `screen_host.py` | +6 / +3 / +1 | 默认标记冻结集 + 搜索词 + 跟班窗宿主面 |

### 测试

| 文件 | 行数 | 覆盖（函数数） |
|---|---|---|
| `tests/test_cute_head_pat.py` | 126 | 热区命中 / 身体非头 / head_box=None 降级 / clip 候选 / 默认对齐（14） |
| `tests/test_cute_gaze.py` | 145 | 空闲激活、死区、限幅、翻面、忙归零（11） |
| `tests/test_cute_flick.py` | 133 | 碰壁阈值与同墙冷却、落地分档、候选降级（13） |
| `tests/test_cute_feed.py` | 163 | 满腹拒绝 / 偏好 / 正常、衰减、提示与讨食限频（17） |
| `tests/test_cute_mood.py` | 190 | 正负累积、分档、换池 / 换待机、**落盘往返 / 原子写 / 并发锁**（20） |
| `tests/test_cute_companion.py` | 205 | 七态步进确定性、`paint_companion` 不触外部（17） |
| `tests/test_window_cute_extra.py` | 201 | legacy 真事件循环接线（11） |
| `tests/test_sprite_cute_extra.py` | 299 | overlay 真事件循环接线（19） |
| `tests/test_overlay_cute_extra.py` | 140 | 真 `OverlayShell`：extras 接线 / 头击追加不消费 / 开关热改（4） |
| `tests/test_sprite_menu_parity.py` | +48 | 增补「菜单取消勾选 → 世界热读不到该键」闭环（1） |

既有门快照更新：`test_config_schema`（reload 白名单 +6）、`test_feature_modules_gating`
（3 id 进 `CORE_MENU_ACTION_IDS`）、`test_menu_layout`（registered 集 + pet_controls 标签序列）。
**既有 8 个可爱互动测试文件一字未改。**

### 未改动（刻意为之）

- `pet/cute_touch.py` 与三链接线：回归红线，不动。
- `feature_activation`：六链与可爱互动同属核心交互面，不进功能模块门控。
- 抛掷物理 `throw_strength` / 积分逻辑：只加反应层，不改物理。
- `mood_point` 不写进 `config.json`：养成状态落独立文件。

## 三、实现要点

- **一个控制器收多链**：`WindowCuteExtra` / `SpriteCuteExtraWorld` 各把六条链的采样点收在
  一处，避免 `window.py` / `overlay_shell.py` 因每链一个挂载点而膨胀；两条接线共用同一份纯
  判据，杜绝"窗口版摸着像摸头、overlay 版摸着像拖走"的拓扑漂移。
- **默认值单源**：`EXTRA_FLAG_DEFAULTS` 是唯一声明处，配置出厂、`normalize`、两拓扑热读、
  菜单初值、设置控件都经 `cute_extra.flag_on()` 读同一张表——正是 11-03 立下的「配置 / 规范化 /
  运行时缺省必须同一个值」红线的延续。
- **忙则跳过不排队**：唱歌 / 联动 / 飞行中，追加演出直接跳过（sprite 版）或排到队列之后
  （窗口版），与三链同口径。头击 `on_sprite_clicked` **恒返回 False**，绝不吞掉普通点击。
- **偏离记录（受红线强制）**：
  1. 计划 line 56 要"把 4 开关塞进 cute_touch 子菜单"——但 `test_cute_touch_menu_settings` 钉死
     三链子菜单恒三行、cute_touch 居末位。改为另起 `cute_advanced` 子菜单放四开关。
  2. 计划要"设置页新组「进阶互动」"——但 `test_settings_interaction_tabs` 钉死 click 页组名。
     改为把六行折进既有「可爱互动」组。
  3. `host.extras` 追加 cute_extra 会破坏 `test_overlay_cute_touch` 的 `extras[-1] is cute`。
     改为重排为 `[probe, throw_egg, cute_extra, cute]`，cute 保持末位。
  4. 九键写回会把 `modern_settings_dialog.py` 顶破行数预算 2726。改为抽 `save_cute_flags` 委托。
  以上四处都是**改生产代码满足冻结契约**，非改契约测试。

## 四、性能分析

**方法（可复现）**：`PYTHONPATH=. QT_QPA_PLATFORM=offscreen python .scratch/cute-extra-ext-2026-11-04/evidence.py`
环境：本机 Ubuntu（`DISPLAY=:0`, x11），Python（`.venv`），PySide6；每段 100,000 次 `time.perf_counter` 均值。

| 指标 | 实测 | 归属 |
|---|---|---|
| `GazeFollow.tick` | 1.38 µs/次 | 新增·热路径（仅视线开着时每帧一次） |
| `FlickReaction.on_bounce` | 0.42 µs/次 | 新增·事件驱动（仅碰壁瞬间） |
| `HungerMachine.tick` | 0.50 µs/次 | 新增·热路径（仅投喂开着时每帧一次） |

**结论**：① 稳态新增只有每帧一到两次 µs 级纯函数调用（视线 / 饥饿开着时），相对既有 tick
预算可忽略；② 摸头 / 抛掷是零成本事件记账（开关关时第一次配置读即返回，不建簿记）；
③ 无新增网络 / 系统调用；心情落盘是 30s 节流 + 退出一次的原子写，非每帧磁盘；④ 跟班窗
是又一张 Tool 透明窗（复用气泡跟随器），开关关时不建窗、无常驻成本。

## 五、实机运行记录

> **诚实边界**：本节是 **offscreen / 真实窗口类的自动化 seam 驱动**，**不是**人工鼠标逐链触控。
> 本机是 `DISPLAY=:0` 的活动桌面，直接拉起完整桌宠会抢占用户实时输入并触发联网后端（DeepSeek
> 余额 / 天气），故**未**在用户实时会话里跑整程序、也**未**伪造"人工摸头 / 甩出 / 投喂"的逐链走查。
> 逐链行为由下列真实输出证明；不可自动验证项如实标注。

自动化 seam harness（真实 `Config` / 真实 `registry.populate` / 真实 `ModernSettingsDialog`）实跑输出摘录：

```
[1] 六键出厂默认：head_pat=True gaze_follow=False flick_react=True feed=True companion=True mood=True
    改 gaze→True 后热读 = True；落盘重载 = True            （写回↔热读成对，见 §五末 parity）
[2] 摸头：is_head_hit(身体50,300)=False / (头300,110)=True / head_box=None→False
    clip_for({'轻快摇摆舞'})=轻快摇摆舞；clip_for(空集)=None（缺素材只出台词）
[3] 视线：0s tick→None（未达空闲）；空闲>3s 趋近120帧→(27.8,'right')（限幅±28、偏右→right）
[4] 抛掷：120px/s→None；300px/s→bounce_line；0.6s内再撞→None（冷却）；再撞→bounce_line
    落地 peak<500 且≥2撞→dizzy（候选命中「用鲸鱼尾巴拍打地面」）；peak600→scared
[5] 投喂：FOODS=(小鱼干,零食,水果,正餐)；偏好={小鱼干:30,零食:20,水果:5,正餐:15}
    满腹(90≥85)→('refuse_full','不…吃不下了啦…肚子要圆了')；半饱喂零食→eat_favorite
    60s→'hint'、240s→'beg'；衰减 0.15/s（100→0 约 11.1 分钟）
[6] 心情：初始 sad/0；20 次摸头→affinity 60.0/happy；mood_lines_for('head_pat')→撒娇池
    开心待机命中「轻快摇摆舞」；30 次猛甩→affinity 0.0/sad；委屈待机命中「垂头叹气冒汗」
    落盘→重载往返：affinity=70.0 mood=happy
[7] 菜单（真实 registry.populate）：
    顶层顺序=['进阶互动','投喂','小跟班"心心"','可爱互动']（可爱互动仍在末位=红线）
    进阶互动内项=['摸头揉搓','视线跟随','小跟班','心情养成']
    投喂内项=['小鱼干','零食','水果','正餐']；小跟班可勾选=True
    可爱互动内项=['来回抚摸','双击惊喜','犯困小憩']（恒三行=红线）
[8] 设置页（真实 ModernSettingsDialog，全新配置目录）：
    cute_head_pat=True  cute_gaze_follow=False（默认关）  cute_flick_react=True
    cute_feed=True  cute_companion=True  cute_mood=True
```

**两种拓扑的真实代码执行**：`test_overlay_cute_extra.py`（真实 `OverlayShell` + 真实事件循环，
extras 接线 / 头击端到端追加不消费 / 开关热改）、`test_window_cute_extra.py` / `test_sprite_cute_extra.py`
（真 `PetWindow` / 真 sprite 世界）全绿——这是两拓扑接线在**本机真实运行的 Qt 类**上的证据（离屏渲染，
非 mock）。

**边界与降级路径的实机观察**：`head_box=None`→不触发摸头、缺素材 clip→`clip_for` 返回 `None`
只出台词（[2]）、心情落盘损坏回落默认（[6] 往返 + `test_cute_mood` 的并发锁 / 原子写用例）——
都是"本该失败 / 该降级"路径的真实返回值。

**无法自动验证（如实标注，不推断）**：
- 真实光标下视线跟随的**手感顺滑度**（依赖实时光标与合成器，harness 是注入坐标的确定性步进）；
- **人工逐链触控**（摸头 / 甩出 / 投喂的真实鼠标轨迹与观感）——本机为活动桌面，未抢占实时输入跑整程序；
- **多屏跟班窗跨屏 `rebind`**（本机单主屏，无法端到端跑移交）；
- **触屏抚摸判定**（无触屏硬件，与三链同口径标未验证）；
- 真实 **Windows / macOS** GUI 未在本机实跑。

## 六、测试与验证

| 门 | 命令 | 结果 |
|---|---|---|
| 静态检查 | `.venv/bin/ruff check pet tests scripts` | All checks passed |
| 接线 + 判据 + 门快照 | `pytest -q test_window_cute_extra test_sprite_cute_extra test_overlay_cute_extra test_sprite_menu_parity test_config_schema test_architecture test_cute_*` | **237 passed** |
| 菜单 / 设置 / 三链 / overlay 红族 | `pytest -q test_menu_layout test_feature_modules_gating test_cute_touch_menu_settings test_settings_page_guide test_settings_interaction_tabs test_overlay_cute_touch` | **227 passed, 4 skipped**（另 3 例为 `test_settings_page_guide` 的 anchor-bar，**先于本改动即在 clean HEAD 复现**，见下） |
| 受影响时序族满载 3 遍 | `pytest -q test_window_cute_extra test_sprite_cute_extra test_overlay_cute_extra` ×3 | 三遍各 **34 passed**（1.3–1.5 s/遍，无 flake） |
| 全量 | `QT_QPA_PLATFORM=offscreen python -m pytest -q` | **9217 passed / 10 failed / 86 skipped**（41:07）——10 例红**逐条与真基线同现**（见下），本 PR 零新增回归 |
| 架构红线 | `tests/test_architecture.py` | `modern_settings_dialog.py` 行数 = 2726 = 预算（抽 `save_cute_flags` 回到预算） |

**关于 `test_settings_page_guide` 的 3 例 anchor-bar**：`test_anchor_bar_does_not_stick_shown_inside_its_own_gap`
等三条测的是「自动化与联动」域（`BAND_DOMAIN`）的跳转条双稳态带，依赖**逐像素字体度量**。用
`git worktree` 检出 clean `HEAD`（本改动之前）单跑这三条**同样 3 failed**——属本机字体环境下的
**先于改动即存在的失败**，与本 PR 无关；本 PR 未触及该域内容高度。判定方式（可复现）：

```
git worktree add /tmp/baseline HEAD
PYTHONPATH=/tmp/baseline QT_QPA_PLATFORM=offscreen <venv>/python -m pytest -q <三条 anchor-bar>
→ 3 failed（与本树同结果）
```

> 校正：上面这行只换了 `PYTHONPATH`，但 `python -m pytest` 的 `sys.path[0]` 是 cwd，
> 故实际仍从主仓 import `pet`。为拿**真基线**，改在 worktree 目录内跑（cwd=`/tmp/baseline`）。
> 复跑后确认：本 PR 全量共 **10 例红全部在真基线上同现**（逐条见下），与锚条同处理。

**本 PR 先红后绿一例（真实回归，已修）**：首轮全量把 `test_pet_interaction_locks.py` 的两条
（`test_lock_position_blocks_drag_but_keeps_click` / `test_shift_drag_requires_shift`）拉红——
它们把 `win._on_click` 钉成 **0 参 lambda**（冻结契约），而摸头热区接线曾把松手路径改成
`self._on_click(event.position().toPoint())`（传 1 个位置参），与契约冲突报
`TypeError`。**改生产代码适配契约、不动测试**：局部坐标改由调用方一次性存到
`self._click_local_pos`、`_on_click()` 仍 0 参调用并在内部取用后清空；热区判定从
`self._click_local_pos` 读，普通点击反馈与 `_on_click` 的 0 参调用签名一字不改。修后
`test_pet_interaction_locks` + `test_window_cute_extra` 共 28 passed。

**真基线（worktree 目录内跑）10 例红的归属**（均与本 PR 无关的环境/字体度量/时序类既
有失败，本 PR 未触及这些域）：`test_click_talk_dialog`（内置角色实名发现）、
`test_animation_prewarm_phase2`（预热的可见重排时序）、`test_chat_subsystem`（气泡贴底
布局、逐像素字体）、`test_island_alert_colors`×2（采样 blackout 时序）、`test_memory_recall`
（手动钉选）、`test_windows_node_env`（pnpm bin 发现，本机 nvm v22 vs 用例期望 v18）、
`test_settings_page_guide`×3（anchor-bar）。

**全量连跑观察到一次非确定性段错**（如实登记）：中间一轮全量在 ~10% 的
`test_chat_themes.py:121`（classic/modern 背景主题绘制）SIGSEGV 退出（rc=139）。与
本 PR 无关——`_on_click` 改动是纯 Python 参数传递、不碰 Qt 绘制；单跑
`test_chat_themes.py` 20 passed。首尾两轮全量都正常跑完（未复现段错），属大型 Qt
离屏套件在高负载下的累积原生资源/显存抖动类闪退，非语义失败。

## 七、已知限制与后续

- 多数角色包无专属动画，六链常只剩气泡台词；补齐需素材生产。
- 视线 / 抛掷 / 饥饿阈值写死为常量，不表达偏好，不进设置项（要调再走 `advanced` 披露）。
- 心情逐宠落盘、犯困困意仍内存态（不改既有语义）。
- 真实多屏 rebind、触屏、人工触控手感未自动验证（见 §五）；相应硬件 / 合成器环境到位后可补验，无需改判据。

## 八、风险与回滚

- **影响面**：六条新链，全部**加在既有反馈之上**；关掉任一开关 = 回到改动前行为。
- **开关**：六枚进程级全局键（`cute_*_enabled`），菜单「进阶互动」子菜单与设置页「可爱互动」组两处写同一批键，热读即生效。
- **配置迁移**：6 个全新键，老配置没有 → 取默认（缺失 ≠ 关闭）；无旧键 / 旧入口 / 旧别名需要去向。
- **回滚**：`git revert` 本提交即移除新链；`cute-mood-slot-N.json` 是会残留的状态文件（纯养成数据，删之即清），不影响其余配置。
