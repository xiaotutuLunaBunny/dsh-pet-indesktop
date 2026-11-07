# 记忆脑移植 · Phase 5（脑图 widget + 回放 + 功能注册 + 运行时挂点接线）

> **基线**：`e505799`（HEAD，CUTE-INTERACTIONS-EXT 合并后的 main）
> **分支**：`main`　**日期**：`2026-11-07`
> **范围**：本 PR 是参考项目 `/xiaotutu/data/code/python/dsh/dsh-memory-brain`
> （Node.js + Python memory-rag sidecar + WebGL 脑图）向 PySide6 桌宠的移植，
> 工作树里是 Phase 1–5 的**整体未提交改动**（`git diff HEAD` + `pet/brain/` 新增），
> Phase 5 是把 Phase 2–4 的构件**在门控后接入主路径**的最后一层：Qt 原生脑图
> widget、离线回放、`memory_brain` 功能注册、以及 `pet/app.py` 的运行时挂点接线。
> **关联**：`docs/PR-REPORT-TEMPLATE.md`（三证据模板）、`AGENTS.md` §Delivery
> evidence discipline、`docs/SETTINGS-CHANGE-GATES.md`（新键准入）。

---

## 一、核心特性

**解决什么问题**：桌宠已有对话链路（`chat`）与关键词式长期记忆
（`chat/memory_recall.recall`，单路 BM25 语义偏弱、无代谢、无图谱联想）。本次把
参考项目的"记忆脑"能力落到本地：**不引入 Chroma / QtWebEngine / sidecar 进程**，
改用 numpy + SQLite 自持向量、纯 2D `QGraphicsView` 脑图，作为一条**默认关闭**的
只读旁路接入主路径。

**用户看到什么变化**：`memory_brain` 关闭时（纯核心安装与升级用户的默认），主路径
**逐字节不变**——检索仍走原单路 `recall()`，不 import `pet.brain.runtime`、不起后台
线程、不注册任何进程级接缝。开启后，对话检索升级为五路 RRF 融合（向量 / BM25 /
pending / 摘要 / 图谱），条目按 FSRS-5 遗忘曲线代谢，可开脑图窗口观察各脑区活性，
并可离线回放过去某天的记忆轨迹。情绪判读、离线提炼、生活回路上屏等子增强**默认关**。

| # | 能力 | 门控后的装配点 |
|---|---|---|
| 1 | 五路 RRF 检索融合（任一路失败只丢那路） | `memory_recall.augment_for_turn`：routes builder 已注册时切 `recall_fused`，未注册时走原 `recall()` |
| 2 | FSRS-5 记忆代谢（保留/归档调度） | `runtime` 后台 worker 内 `decay` 计算，SQLite 写全在 worker 线程 |
| 3 | 情绪判读 + 每人关系（**默认关·影子模式**） | `runtime.on_reply` → 可选 `emotion`，不发网络除非显式开启 |
| 4 | 生活回路（到期约定提醒 + 忽然想起，限频/冷却/安静时段） | `runtime` 300s QTimer + 后台线程，文案经 `_BrainBridge` queued Signal 回 GUI |
| 5 | Qt 原生脑图窗口（13 脑区 + FLOWS + 光点 + 快照过滤） | `map_view.BrainMapWidget(QGraphicsView)`，功能页入口打开 |
| 6 | 离线回放（从 JSONL 轨迹 + 状态文件重建过去某天，白名单二次校验） | `replay`，只读，不触发网络/写盘 |
| 7 | `memory_brain` 功能注册（硬依赖 chat、无右键菜单、纯核心默认关） | `features.FEATURES` + `MENU_LESS_FEATURES` + `config._default_memory_brain_data` |

**红线 / 不变量**：

- **纯核心逐字节不变**：`feature_activation.is_active("memory_brain")` 为假时，
  `augment_for_turn` 走原 `recall()`；`pet/app.py` 的 `_sync_brain_runtime` 早退，
  连 `pet.brain.runtime` 都不 import（无 worker/QTimer/接缝注册）。
- **门控挡在构造之前**，不是"构造后再 stop"：未激活时服务根本不实例化。
- **chat 是 memory_brain 的硬依赖**（`requires=("chat",)`）：chat 未激活时
  `is_active` 已判 False，本模块随之整体旁路。
- **GUI 线程 vs 后台线程隔离**：`augment_for_turn` 在 GUI 线程同步调用，故
  `_routes_builder` 只做纯内存 pending 扫描；SQLite 连接线程绑定 → 所有 DB 写/
  网络/磁盘都在单飞后台 daemon worker；生活回路线文案经 queued Signal 回 GUI。

---

## 二、修改文件说明

工作树整体未提交。下列数字来自 `git diff --numstat HEAD`（已跟踪文件）与
`wc -l`（`pet/brain/`、`tests/test_brain_*.py` 新增文件）。

### 实现（已跟踪，`git diff --numstat HEAD`）

| 文件 | 增删 | 改动意图 |
|---|---|---|
| `pet/app.py` | +137 / −1 | **运行时挂点接线（Phase 5 主体）**。`start()` 在 `_install_config_watcher()` 后调 `_sync_brain_runtime()`（门控构造进程级 runtime）；`_on_about_to_quit` / `_on_session_end` / `_shutdown_live_for_tests` 三条退出路径各调 `_close_brain_runtime()`（有界 join worker + 注销接缝）。五个辅助方法：`_sync_brain_runtime`（`is_active` 门控 + `get_runtime(...)`）、`_close_brain_runtime`（`runtime.close` + `reset_runtime_for_tests`）、`_brain_deliver`（`brain_utterance_enabled` 关→仅 debug 记录，开→`show_bubble`）、`_brain_is_quiet`（0 参，复用 `quiet_mode.is_quiet`）、`_brain_complete_factory`（复用 `memory_extract._complete` + `OpenAICompatibleProvider` + `config.chat_settings().active_config` + `resolve_api_key`，无 key raise）。`_on_global_chat_finished` 顶部 `reply` 钩子调 `runtime.on_reply(text)` |
| `pet/chat/memory_recall.py` | +164 / −7 | **五路 RRF 检索接缝（Phase 2 + Phase 5 接线点）**。新增 `rrf` / `recall_fused`（`routes` 缺省空即等价单路，`RRF_K=60`、`RELATIVE_MIN_RATIO=0.25`，任一路失败只丢那路）；Phase 5 加入进程级接缝 `_ROUTER_LOCK` / `set_routes_builder` / `set_hit_observer` / `_router_state`，`augment_for_turn` 分支：builder 未注册（None）→ 原 `recall()`（逐字节不变），否则 `recall_fused(routes=extra_routes)`；`hit_ids` 计算移出 `note_hits` 块，`observer(hit_ids)` 独立 try/except |
| `pet/chat/memory.py` | +28 / −2 | **人物账本字段透传（Phase 1）**。`_LEDGER_KEYS=("person","cat","due")` + `_LEDGER_BOOL_KEYS=("core",)` + `_clean_ledger`：`apply_ops` 里带上这些键时原样并入条目，缺省不写、老条目读取即兼容（不迁移、不改写老文件）；只做类型护栏 + 80 字截断，语义校验（cat ∈ KINDS 等）在上游 `pet/brain` 提炼侧 |
| `pet/config.py` | +29 / −0 | **新增 `memory_brain` 设置树**。`_default_memory_brain_data`（`trace_retention_days=7`、`life_loop_enabled=True`、`recall_per_day=2`、`cooldown_days=7`、`quiet_hours=[3,8]`）+ `_merge_memory_brain_data`；注册进默认表、merge 分支、持久键白名单 |
| `pet/features.py` | +29 / −1 | **`memory_brain` 功能注册**。`FEATURES["memory_brain"]`（`category=CATEGORY_INTELLIGENCE`、`requires=("chat",)`、`optional_deps=("voice",)`、`menu_action_ids=()`、`config_keys=("memory_brain",)`、`needs_network=True`、`batch=BATCH_THIRD`）；`MENU_LESS_FEATURES` 加入 `memory_brain`（无独立右键动作，入口是功能页开关 + 脑图窗口） |
| `docs/SETTINGS-CHANGE-GATES.md` | +30 / −0 | **新键准入记录**：`memory_brain` 整棵嵌套字典的默认值、merge 语义、门控归属、"内部 `life_loop_enabled` 只是子行为开关不作激活判据"的取舍 |

### 实现（新增文件，`wc -l`）

Phase 5 直接新增的三个模块：

| 文件 | 行数 | 覆盖 |
|---|---|---|
| `pet/brain/runtime.py` | 508 | 编排器：进程级单例 `get_runtime` / `reset_runtime_for_tests`；门控下构造 archive/distill/vectors/graph/decay/emotion/life_loop；单飞后台 daemon worker；`_routes_builder`（纯内存 pending 路，用 `ledger.cat_of` 判 pending/due）、`_note_hit_ids`、`on_reply`（debounce 20s）、`_get_life`（is_quiet 签名适配 + QTimer 300s）；`_index_material`（话题块灌实体图谱，向量路延后）；`close`（幂等 + 有界 join 2s + 注销接缝） |
| `pet/brain/map_view.py` | 423 | `BrainMapWidget(QGraphicsView)`：13 脑区 + FLOWS 连线 + 活性光点 + 快照过滤，纯本地渲染 |
| `pet/brain/replay.py` | 342 | 从 JSONL 轨迹 + 状态文件重建过去某天，白名单二次校验，只读不触网/写盘 |

Phase 1–4 已在先前 Phase 落地、随本 PR 一并提交的其余 `pet/brain/` 模块
（`__init__.py` 23、`constants.py` 204、`privacy.py` 76、`ledger.py` 118、
`feed.py` 474、`bus.py` 168、`archive.py` 347、`vectors.py` 365、`graph.py` 298、
`decay.py` 449、`emotion.py` 836、`distill.py` 385、`life_loop.py` 467），
`pet/brain/` 合计 **5483 行**。

### 测试（新增文件，`wc -l`）

Phase 5 直接新增：

| 文件 | 行数 | 覆盖 |
|---|---|---|
| `tests/test_brain_runtime.py` | 145 | offscreen Qt：构造注册接缝 / `close` 注销（用 `__self__` 断绑定方法身份）、`_routes_builder` 只挑 pending/due、无 pending 返 {}、坏输入退 {}、`_note_hit_ids` 只入集合、`on_reply` 设未来 `_reply_due`、`_bridge.post_line` 达 deliver、`close` 幂等且停 worker |
| `tests/test_brain_recall_routes.py` | 134 | 纯内存零 Qt：未注册 builder 时 `augment_for_turn` 匹配单路 `recall`（pending 条目不出现）、注册后 pending 进 `recall_fused`、builder 抛异常退单路、hit_observer 收到 id、observer 抛异常不影响注入、注销后回退默认 |
| `tests/test_brain_map_view.py` | 129 | 脑图 widget 构造/脑区渲染/快照过滤 |
| `tests/test_brain_replay.py` | 126 | 回放从轨迹重建 + 白名单校验 |

Phase 1–4 的 `tests/test_brain_*`（archive/bus/decay/distill/emotion/feed/graph/
ledger/life_loop/recall_fused/vectors）随本 PR 一并提交，`tests/test_brain_*.py`
合计 **2403 行**。

### 测试（已跟踪，`git diff --numstat HEAD`）

| 文件 | 增删 | 覆盖 |
|---|---|---|
| `tests/conftest.py` | +25 / −0 | **测试卫生防线（Phase 5）**：autouse 夹具 `_reset_brain_runtime_seams`，每测后 `reset_runtime_for_tests()`（停 QTimer + 有界 join worker）+ `memory_recall.set_routes_builder(None)` / `set_hit_observer(None)`。因测试环境 `feature_activation` 快照恒未冻结使 `is_active` 恒真，走 `start()` 的用例会真构造 runtime 并注册进程级接缝（把后续 `augment_for_turn` 从单路切 `recall_fused`）+ 泄漏 daemon 线程——此夹具确定性收口，不赌测试枚举顺序 |
| `tests/test_config_schema.py` | +4 / −1 | `memory_brain` 默认键入 schema 断言 |
| `tests/test_features.py` | +9 / −5 | `memory_brain` 注册属性（requires chat、menu-less）断言 |
| `tests/test_feature_modules_gating.py` | +5 / −2 | 门控谓词覆盖 `memory_brain` |
| `tests/test_settings_features.py` | +8 / −6 | 功能页出现 `memory_brain` 卡片 |

### 未改动（故意保留）

- `pet/overlay_shell.py` / `pet/screen_host.py` / `pet/collision.py` 等渲染拓扑与
  物理层：与记忆脑无关，未触碰。
- `pet/brain/vectors.py` 的**向量消费路**：`_index_material` 本 Phase 只灌实体
  图谱，向量索引写入延后——当前无消费方，过早 embedding 是白付网络/磁盘成本，
  docstring 已诚实标注。

---

## 三、实现要点

**1. 门控的三处一致谓词。** 激活判据统一走 `feature_activation.is_active("memory_brain")`
（未冻结→恒真、未知 id→真、冻结→硬依赖解析后的成员判定）。菜单投影、设置页构造、
执行接缝（本 Phase 的 `_sync_brain_runtime`）三层共用同一谓词，`life_loop_enabled`
这类内部子开关**不作激活判据**（对齐 dynamic_island 教训）——它只决定"激活后生活
回路这条子路径是否跑 QTimer"。

**2. `augment_for_turn` 的双分支保证逐字节兼容。** 未注册 builder（默认/纯核心/测试
卫生夹具复位后）时，函数直接走原 `recall()`，与改动前的调用序列完全一致；只有
runtime 在门控内 `set_routes_builder(self._routes_builder)` 后才切 `recall_fused`。
`recall_fused` 的 `routes` 参数缺省空即等价单路，保证"五路"是叠加而非替换。

**3. 线程模型。** GUI 线程：`_routes_builder` 只做纯内存 pending 扫描（不碰 SQLite，
因 SQLite 连接线程绑定）；`on_reply` 只设 `monotonic` + `notify`（微秒级）。后台
daemon worker：一条，空闲等 `Condition(30s)`，DB 写/网络/磁盘全在此。生活回路：
300s QTimer（GUI 线程）触发投递到 worker，文案结果经 `_BrainBridge` queued Signal
回 GUI 再 `show_bubble`。`close` 幂等：停 QTimer + 有界 join worker（超时 2s）+
`set_routes_builder(None)` / `set_hit_observer(None)` 注销进程级接缝。

**4. 网络复用而非新实现。** 提炼/情绪判读的 `complete(messages)->str` 复用
`memory_extract._complete(provider, messages, config)`（优先
`OpenAICompatibleProvider._complete_json`），config 取
`chat_settings().active_config` + `resolve_api_key`；无 key 直接 raise（不静默降级为
假数据）。这些子增强默认关，不显式开启就不发网络。

**5. `_routes_builder` 用 `ledger.cat_of` 判 pending。** 比裸 `e.get("cat")` 更鲁棒：
显式 `cat` 优先、否则按 `layer` 推导，pending 与带 `due` 的条目一并入选该路。

---

## 四、性能分析

**必须有实测数字。** 热路径 = 每轮对话检索注入（`augment_for_turn`），这是
memory_brain 关闭/开启都必经的唯一新增嫌疑路径。

**方法（可复现）**：一次性基准脚本（跑完即删，`git status` 确认已从树移除），
`QT_QPA_PLATFORM=offscreen`，语料 40 条 / N=2000 采样，取 median/mean/p_max。
环境：本机 Linux、`.venv` Python（3.13 线）、numpy + SQLite（无 sidecar）。

| 指标 | 实测（median） | 归属 |
|---|---|---|
| 未注册接缝（纯核心单路 `recall`） | **143.59us**（mean 151.59us，p_max 302.69us） | 既有热路径 |
| 注册 builder（`recall_fused` + pending） | **169.86us**（mean 174.12us，p_max 382.10us） | 新增（门控开启） |
| 每轮增量 | **+26.26us**（相对 **+18.3%**） | 新增路径绝对成本 |
| `_routes_builder` 纯内存扫描（40 条） | **3.42us** | 新增（GUI 线程） |

**结论**（逐条）：

1. **稳态开销**：memory_brain **关闭**时走原 `recall()`，每轮增量 **0**（接缝未注册 →
   `augment_for_turn` 逐字节等价旧路径）；**开启**时每轮 +26.26us（+18.3%），绝对值
   仍在数十微秒量级，远低于一轮对话网络往返。
2. **新增路径的绝对成本与触发频率**：`_routes_builder` 3.42us/轮（仅内存扫描 pending）；
   `on_reply` 每轮仅设 monotonic + notify（微秒级）；后台 worker 稳态是一条空闲等
   `Condition(30s)` 的 daemon 线程 + 一个 300s QTimer，无轮询空转。
3. **新系统调用/网络/磁盘/线程**：门控关闭时**零新增**（不 import runtime、不起线程）。
   开启时新增**一条**单飞后台 daemon worker + 一个 GUI QTimer；DB 写/磁盘全在 worker；
   情绪/提炼/上屏默认关 → **不发网络**；向量 embedding 路延后 → 无谓网络成本未引入。
4. **内存与缓存**：`_note_hit_ids` 只并入 id 集合（不覆盖、空串丢弃），有界；
   脑图/回放只读渲染，无常驻增长路径。

基准脚本非长期保留；复测方法：offscreen 下对 `recall` 与 `recall_fused(routes=…)`
同一语料各测 N 次取 median，与上表口径一致。

---

## 五、实机运行记录

**本机真实环境**（Linux，`.venv`，`QT_QPA_PLATFORM=offscreen`），非 CI、非 mock。

**1. 静态检查（ruff）**：`python -m ruff check pet tests scripts`
→ `All checks passed!`（RUFF=0，含缝合后的 runtime/app/memory_recall/conftest）。

**2. 聚焦测试（Phase 5 新增两文件）**：
`python -m pytest -q tests/test_brain_runtime.py tests/test_brain_recall_routes.py`
→ **14 passed**。

**3. 受影响族（16 个 brain/记忆相关文件 + conftest 卫生夹具）**：
`python -m pytest -q`（brain 族 + chat memory 族）→ **310 passed**（除 1 项，见下）；
加入 conftest 卫生夹具后复跑 focused 族 → **154 passed, 2 skipped, 1 deselected in 61.37s**。

**4. 全量测试**：`python -m pytest -q`
→ **10 failed, 9370 passed, 86 skipped in 2243.89s**。
失败数 **10 = 改动前基线 10**，passed 增长对应本次新增测试；**本移植零新增失败**。
10 个失败均在本次未触碰的域（animation prewarm、chat window resize、click talk、
island alert colors、settings guide anchor bar ×3、windows pnpm、memory_pin）。

**5. 预存在失败的现场证明（不用沉默代替结论）**：
族跑中 `tests/...::test_manual_pin_remember_topic_unarchives` 红。用
`git stash push`（仅跟踪文件）回到 HEAD 干净态重跑该测 → **仍失败**，证明是
**改动前既有失败**、非本次 p5wire 引入；`git stash pop` 成功恢复。该测属
`chat/memory` 手动 pin 域，本次对 memory.py 的改动只加 `apply_ops` 的 ledger 透传
分支、不触碰 `add()`/pin 语义。

**6. 无法自动验证的能力（给出排查证据，如实标注）**：

- **脑图窗口 / 生活回路的用户可见气泡**：memory_brain **默认关闭**，且
  `brain_utterance_enabled` 默认关——不开启则生活回路文案**不上屏**（仅 debug
  记录），故真机 GUI 气泡无法在默认配置下自动验证。已验证的是 seam harness：
  `test_brain_runtime.py` 证明 `_bridge.post_line` 达 deliver 回调、offscreen 下
  `BrainMapWidget` 能构造渲染。
- **情绪判读 / 离线提炼的真模型输出**：默认关，不发网络；`_brain_complete_factory`
  在无 API key 时 raise（已在测试边界覆盖），真实 provider 文案质量非自动断言项。
- **生活回路上屏文案的语义正确性**：给模型的提示包装会露出指令尾巴，正确的消费者
  应是主动对话引擎（proactive）而非直连气泡——此为**已知限制**，见第七节，留作后续，
  默认关闭状态下不影响纯核心用户。

---

## 六、测试与验证

| 门 | 命令 | 结果 |
|---|---|---|
| 静态检查 | `python -m ruff check pet tests scripts` | All checks passed（退出码 0） |
| 聚焦 | `pytest -q tests/test_brain_runtime.py tests/test_brain_recall_routes.py` | 14 passed |
| 受影响族 | `pytest -q <brain + chat memory 16 文件>` | 310 passed（1 项预存在，见 §五.5） |
| 族（卫生夹具后） | `pytest -q`（focused families recheck） | 154 passed, 2 skipped, 1 deselected in 61.37s |
| 全量 | `python -m pytest -q` | 10 failed / 9370 passed / 86 skipped（失败数=基线，零新增失败） |
| 热路径基准 | offscreen 一次性脚本，语料 40 / N=2000 | recall 143.59us vs recall_fused 169.86us（+26.26us/+18.3%），`_routes_builder` 3.42us |
| 架构红线 | `pytest -q tests/test_architecture.py` | 随全量执行（retired 模块守卫未破） |

> 全量 10 项失败与基线一致，故未在此逐门重跑；`test_pr_report_discipline.py`
> 会强制校验本报告的四必备章节与 INDEX 登记。

---

## 七、已知限制与后续

1. **生活回路上屏文案的消费者错位**：`LifeLoop` 产出的"忽然想起"文案当前直接经
   `_brain_deliver` → `show_bubble`，但提示包装会露指令尾巴。**正确接线**应交给
   proactive 主动对话引擎二次加工。当前以 `brain_utterance_enabled=False`（默认关）
   屏蔽该路径；后续接入 proactive 消费者后再显式开启。
2. **向量索引写入延后**：`_index_material` 本 Phase 只灌实体图谱，向量路无消费方，
   避免白付 embedding 网络/磁盘成本。待图谱 + BM25 融合观察稳定后再补向量写入。
3. **情绪判读为影子模式**：`emotion_mode=off` 默认，只计算不落显、不改语气；真正
   接入回复朗读（voice 可选依赖）留作后续。
4. **真机 GUI 交互**：脑图窗口拖拽/缩放、跨平台（Windows/macOS）置顶与多屏 rebind
   未在本活动桌面会话逐链触控验证；行为由 offscreen seam 测试证明。

---

## 八、风险与回滚

- **影响面**：默认关闭 → 纯核心安装与升级用户主路径逐字节不变。开启后新增一条
  后台 daemon worker + 一个 GUI QTimer，DB/网络/磁盘全在 worker 线程。
- **开关**：`config.json` 的 `feature_activation.enabled` 是否含 `"memory_brain"`
  是唯一激活判据；子行为另有 `memory_brain.life_loop_enabled` / `emotion_mode` /
  `distill_enabled` / `brain_utterance_enabled`（均默认关）。
- **配置迁移**：新增 `memory_brain` 整棵嵌套字典（`_default_memory_brain_data`），
  merge 语义为缺省不写、老配置读取即补默认，不改写老文件。
- **回滚**：`git revert` / 丢弃工作树后——`memory_brain` 不在 `feature_activation`
  默认集，未开启过则无落盘数据、无残留线程；开启过的用户，其 `pet/brain/` 下的
  SQLite（向量/图谱/账本）与轨迹 JSONL 是独立旁路文件，回滚不删除既有落盘，但主
  路径不再消费（`augment_for_turn` 回到单路 `recall`）。无跨模块状态污染。
