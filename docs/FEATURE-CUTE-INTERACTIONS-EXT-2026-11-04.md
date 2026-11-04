# 复杂互动增补：摸头 / 视线 / 抛掷 / 投喂 / 心情 / 小跟班（2026-11-04 起）

> **生效基线**：分支 `main`，日期 2026-11-04。本文只讲**增补**的六条链；先读的三条
> 可爱互动链（来回抚摸 / 双击连击 / 犯困小憩）见
> [`FEATURE-CUTE-INTERACTIONS-2026-11-03.md`](FEATURE-CUTE-INTERACTIONS-2026-11-03.md)。
> 交付证据（逐文件说明 / 实测性能 / 实机记录）见
> [`PR-REPORT-CUTE-INTERACTIONS-EXT-2026-11-04.md`](PR-REPORT-CUTE-INTERACTIONS-EXT-2026-11-04.md)；
> 这六个键为什么准入设置页、门禁如何对照，见
> [`SETTINGS-CHANGE-GATES.md`](SETTINGS-CHANGE-GATES.md) 的「2026-11-04 — 复杂互动增补」一节。

## 一、这次加了什么

在既有单击 / 拖拽 / 弹弓 / 可爱互动三链之上**各加一层语义识别**，让「摸头」「眼神跟着你」
「被甩出去撞墙」「喂它吃的」「它今天心情怎样」「旁边跟着一只小跟班」成为能被认出来、
并各自有回应的交互。**全部是加在既有反馈之上的增量**：原有的点击动画、点击台词、拖拽
待机、Q 弹、弹弓物理、可爱互动三链一字未改，只有识别出新语义时才追加一段演出 / 一句台词。

| 交互 | 怎么触发 | 看到什么 |
|---|---|---|
| **摸头揉搓** | 点在宠物**头部热区**（由 `catalog.character_head_box` 换算的矩形）内 | 追加一段开心的扭动 + 一句被挠的台词（素材缺失时只出台词）。点身体仍是普通点击，不误判为摸头 |
| **视线跟随** | 空闲一会儿（连续 3s 无互动）后，身体 / 朝向**平滑跟随光标** | 距光标越远偏移越大（上限 ±28px），超过 40px 才翻面；被拖、被点、唱歌、联动在播时立即归零回正（默认关，需在设置或菜单里打开） |
| **抛掷反应** | 把它**甩出去 / 弹弓飞行**途中撞墙或落地 | 撞墙够猛（≥200 px/s，同墙 0.6s 冷却）吐一句反弹吐槽；落地按峰值速度分档——不快 → 头晕（「三球抛接」），太猛 → 受惊（「被吓一跳」）。物理积分本身一字不改，这只加反应层 |
| **投喂** | 右键菜单「投喂」选 小鱼干 / 零食 / 水果 / 正餐 | 满腹（饱食度 >85）拒绝；偏好零食给专属反应；正常就吃（「吃早餐 / 吃西瓜 / 大口吃零食」）。饱食度随时间衰减，60s 没喂冒「想吃」提示、240s 主动讨一次 |
| **心情养成** | 无需触发——它统计你平时的正负向互动 | 亲密度 0–100（被抚摸 / 摸头 / 双击 / 喂食成功 / 陪玩是正向，被猛甩 / 犯困被点醒 / 投喂被拒是负向），缓慢自然回落；分「开心 / 普通 / 委屈 / 求关注」四档，**换的是台词池与待机候选**（开心 →「轻快摇摆舞」，委屈 →「垂头叹气冒汗」），不额外抢画面 |
| **小跟班「心心」** | 右键菜单「小跟班“心心”」召唤 / 收起 | 一条蓝色小肥鱼（`QPainter` 程序化绘制、无素材依赖）跟着主宠：主宠被抚摸时转爱心、被甩出时惊逃、进食时凑上去偷吃被吓回、投喂它时转圈。独立透明小窗，随主宠跨屏迁移 |

## 二、开关在哪

增补链的开关在两个入口都有，写的是**同一批键**，保存 / 勾选后**当场生效、不需要重启**：

- **右键菜单** → 「桌宠控制」→ **「进阶互动」**子菜单：`摸头揉搓` / `视线跟随` / `小跟班` /
  `心情养成` 四行可勾选（逐行独立降级：宿主缺哪个 setter 就只隐那一行）。另有
  **「投喂」**子菜单（四个食物命令）与**「小跟班“心心”」**开关命令两个独立项。
- **设置** → 「互动」域 → 「点击与音效」标签 → 「可爱互动」组**末尾追加六行**：六个开关
  各自带默认标记与单项重置按钮（视线跟随标「默认：关」，其余「默认：开」）；
  搜「摸头」「视线」「喂食」「小跟班」「心情」都能直达。

| 菜单 / 设置里的名字 | 配置键 | 默认 | 进菜单子菜单？ |
|---|---|---|---|
| 摸头揉搓 | `cute_head_pat_enabled` | **开** | 是 |
| 视线跟随 | `cute_gaze_follow_enabled` | **关** | 是 |
| 抛掷反应 | `cute_flick_react_enabled` | **开** | 否（跟随家族默认开，减少勾选负担） |
| 投喂 | `cute_feed_enabled` | **开** | 否（命令在「投喂」子菜单里，不另列开关） |
| 小跟班 | `cute_companion_enabled` | **开** | 是 |
| 心情养成 | `cute_mood_enabled` | **开** | 是 |

> **为什么菜单里多出一个「进阶互动」子菜单，而不是把四行塞进「可爱互动」**：可爱互动
> 子菜单恒为三项（抚摸 / 双击 / 犯困）是对外的接线契约，老用户布局与回归红线测试都按此
> 钉住，往里追加会直接破契约。所以四开关另挂一个 `cute_advanced` id 的子菜单，与三链
> 平级、都排在「可爱互动」之前（保证三链子菜单仍居「桌宠控制」末位）。

**作用范围是全桌宠（进程级），不是逐宠。** 六键与三链同口径都不在 `PER_SLOT_SETTING_KEYS`，
子宠设置页改的是那一份全局配置，不置灰、不产生第二份真值。**唯一例外是心情 / 亲密度本身**：
它是逐宠的**养成状态**（不是偏好），落在独立状态文件 `<config_dir>/cute-mood-slot-N.json`，
不写进 `config.json`（口径见门禁记录）。

## 三、判据参数（写死为常量，不做设置项）

| 链 | 参数 | 值 | 出处 |
|---|---|---|---|
| 摸头 | 头部热区判定 | 按下点落在 `character_head_box` 换算矩形内 | `cute_head_pat.is_head_hit` |
| 视线 | 空闲激活阈值 | 3.0 s | `cute_gaze.IDLE_ACTIVATE_S` |
| 视线 | 死区 / 最大偏移 / 趋近速率 | 15 px / 28 px / 2.5 每秒 | `DEAD_ZONE_PX` / `MAX_OFFSET_PX` / `SMOOTH_RATE` |
| 视线 | 翻面偏距 | 40 px | `FACE_FLIP_MARGIN_PX` |
| 抛掷 | 反弹吐槽阈值 / 同墙冷却 | 200 px/s / 0.6 s | `cute_flick.MIN_BOUNCE_SPEED` / `BOUNCE_COOLDOWN_S` |
| 抛掷 | 受惊（而非头晕）峰值 | 500 px/s | `SCARED_PEAK_SPEED` |
| 投喂 | 满腹拒绝线 / 想吃提示 / 主动讨 | 85 / 60 s / 240 s | `cute_feed.FULL_SATIETY` / `HUNGRY_HINT_S` / `BEGGING_S` |
| 投喂 | 饱食度衰减 | 0.15 / s（满 → 约 11 分钟耗尽） | `DECAY_PER_S` |
| 心情 | 亲密度上限 / 自然回落 | 100 / 0.02 每秒（约 50 分钟回落 60 点） | `cute_mood.AFFINITY_MAX` / `AFFINITY_DECAY_PER_S` |
| 心情 | 开心线 / 委屈线 | ≥60 happy / ≤20 sad | `THRESH_HAPPY` / `THRESH_SAD` |
| 心情 | 落盘节流 | 30 s | `SAVE_THROTTLE_S` |
| 跟班 | 绘制尺寸 / 弹簧刚度 / 阻尼 | 48 px / 4.0 / 0.7 | `cute_companion.COMPANION_SIZE` / `FOLLOW_LAG_SPRING` / `FOLLOW_DAMPING` |
| 跟班 | 悬浮摆幅 / 频率 / 基准偏移 | 3 px / 1.5 Hz / (-40, -20) | `BOB_AMPLITUDE` / `BOB_FREQUENCY` / `FOLLOW_OFFSET_X/_Y` |

## 四、和既有功能的关系

- **纯增量、不消费既有反馈**：摸头判定（`on_sprite_clicked`）恒返回 `False`，绝不吞掉普通
  点击；抛掷只加反应、不改物理积分；心情换的是**台词池 / 待机候选**，不新增强制演出。
- **不抢既有表演的画面**：唱歌中、Agent 联动在播 / 排队、正在飞行或被拎着时，视线跟随
  归零、抛掷 / 摸头的追加演出**跳过而不是排队**（窗口版可排到联动队列之后，sprite 版直接
  跳过——这是两种拓扑唯一的刻意差异，与三链同口径）。
- **既有闸门不动**：鼠标穿透、锁定位、「不移动」照常。
- **不进 `feature_activation`**：六链与可爱互动同属核心交互面，不是可停用模块，因此
  `cute_advanced` / `feed` / `companion_toggle` 三个菜单 id 进 `CORE_MENU_ACTION_IDS`（永远不被门控）。

## 五、素材与台词

与三链同口径：动画按**候选优先级**取「这个角色素材库里真的有的第一个」，一个都没有就
**只出气泡、不硬演**（绝不绑一个不存在的 clip）。

| 场景 | 候选动画（按优先级） | 一个都没有时 |
|---|---|---|
| 摸头 | 点击回应-挠痒咯咯笑 → 原地敲击桌面互动 → 轻快摇摆舞 | 只冒摸头台词 |
| 抛掷·头晕 | 三球抛接 → 用鲸鱼尾巴拍打地面 | 只冒台词 |
| 抛掷·受惊 | 被吓一跳 → 打瞌睡被惊醒 | 只冒台词 |
| 投喂 | 吃早餐 → 吃西瓜 → 大口吃零食（→ 偷吃零食被抓住） | 只冒进食台词 |
| 心情·开心待机 | 轻快摇摆舞 | 沿用原待机 |
| 心情·委屈待机 | 工作状态-垂头叹气冒汗 | 沿用原待机 |

台词都是各判据模块内的固定语料（`HEAD_PAT_LINES` 等），**没有**写进 `persona_presets/*.json`：
理由与三链一致——这些台词与「表达风格」正交，塞进预设会污染 `dialogue_mode` 语义。
高亲密时各链优先切到专属撒娇池（`cute_mood.mood_lines_for`）。

小跟班「心心」**不依赖任何动画素材**，全程 `QPainter` 程序化绘制（一条蓝色小肥鱼），
状态机：`idle 悬浮摆动 → follow 弹性跟随 → heart 主宠被抚摸转爱心 → flee 主宠被甩出惊逃
→ snatch 主宠进食凑上去偷吃 → scared 偷吃被吓回 → spin 被投喂转圈`。

## 六、已知限制

- **多数角色没有专属动画**：非默认角色包通常只命中候选表某一项或一项都没有（那就只剩
  气泡台词）。补齐需要素材生产，不在本功能范围。
- **视线跟随的真机手感未自动验证**：判据吃的是注入的光标坐标 + 时钟，可 offscreen 步进
  测；但「在真实合成器下跟着真鼠标转得顺不顺」依赖实时光标，本机未逐帧人工验证。
- **抛掷 / 弹弓物理沿用现有实现**：本功能只在结算后加反应层，不改任何 `throw_strength` /
  积分逻辑，也不声称调过手感参数。
- **心情状态是逐宠落盘的养成数据**：重启会读回当天的亲密度 / 心情；犯困困意仍是内存态
  （不改既有语义）。损坏文件回落默认并重建。
- **多屏 / 触控无法自动验证**：跟班窗跨屏移交（`rebind`）走既有气泡跟随器同款收口点，
  单屏环境无法端到端验证移交路径；触屏抚摸判定同三链一样标为未验证，不推断。

## 七、代码落点（给后续改的人）

| 层 | 文件 | 职责 |
|---|---|---|
| 开关声明 | [`../pet/cute_extra.py`](../pet/cute_extra.py) | 六键默认值的**唯一集中处** `EXTRA_FLAG_DEFAULTS`（各模块自己的 `FLAG_DEFAULTS` 汇进来）+ `flag_on`；配置默认 / 规范化 / 两拓扑运行期热读 / 菜单初值 / 设置控件都读它 |
| 判据（纯、无 Qt） | [`../pet/cute_head_pat.py`](../pet/cute_head_pat.py) / [`cute_gaze.py`](../pet/cute_gaze.py) / [`cute_flick.py`](../pet/cute_flick.py) / [`cute_feed.py`](../pet/cute_feed.py) / [`cute_mood.py`](../pet/cute_mood.py) / [`cute_companion.py`](../pet/cute_companion.py) | 六条链各自的状态机 + 阈值 + 素材候选 + 台词池；时钟注入、不读墙钟、不起定时器、与渲染拓扑无关 |
| 跟班窗 | [`../pet/cute_companion_window.py`](../pet/cute_companion_window.py) | 拓扑无关的独立跟随透明小窗（Tool + 鼠标穿透 + 永不抢焦点），复用气泡跟随器模式；legacy 锚 `PetWindow`、overlay 监听主 sprite 位置并跨屏 `rebind` |
| legacy 接线 | [`../pet/window_cute_extra.py`](../pet/window_cute_extra.py) + [`../pet/window_optional_services.py`](../pet/window_optional_services.py) | 一个控制器收六条链的采样点（press 坐标 / click 路由 / physics bounced-rest / tick 光标）；懒装配 + `_set_cute_flag` 共同写入口，setter 六枚 |
| overlay 接线 | [`../pet/sprite_cute_extra.py`](../pet/sprite_cute_extra.py) + [`../pet/overlay_shell.py`](../pet/overlay_shell.py) | `host.extras` 里的 `cute_extra` 世界（对齐 `SpriteCuteTouchWorld` 的 play/say/busy 注入回调与「忙则跳过不排队」）；壳层接点击热区、bounce/rest、投喂 / 跟班命令 |
| 入口 | [`../pet/context_menus/shared.py`](../pet/context_menus/shared.py) / [`../pet/settings_interaction.py`](../pet/settings_interaction.py) / [`../pet/sprite_menu_facade.py`](../pet/sprite_menu_facade.py) | 菜单 `cute_advanced`/`feed`/`companion_toggle` 三个 id；设置页六行 `build_cute_extra_rows` + 九键写回 `save_cute_flags`；facade 六个 `set_cute_*_enabled` + `on_feed`/`on_companion_toggle` |
| 键 | [`../pet/config.py`](../pet/config.py) | `_initial_data` / `normalize`（防字符串布尔）/ reload 白名单三处登记六键 |

两种拓扑共用同一份判据，不会出现「窗口版摸着像摸头、overlay 版摸着像拖走」的漂移；
接线 parity 测试（[`../tests/test_window_cute_extra.py`](../tests/test_window_cute_extra.py) /
[`../tests/test_sprite_cute_extra.py`](../tests/test_sprite_cute_extra.py) /
[`../tests/test_overlay_cute_extra.py`](../tests/test_overlay_cute_extra.py)）与
[`../tests/test_sprite_menu_parity.py`](../tests/test_sprite_menu_parity.py) 的「菜单取消勾选 →
世界热读不到该键」闭环，共同守住写回与热读的成对性。**既有 8 个可爱互动测试文件一字未改**，
作为「原交互保留」的回归红线。
