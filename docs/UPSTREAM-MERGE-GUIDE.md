# 上游合并指南（fork 同步工作流）

基线：2026-12-30 按本文流程完成首次 `upstream/main` 合并（合并提交 `3cb54254`，父提交 `53bf62d3` + `f4346e6a`）。
适用范围：本仓库是 `MerZlin/dsh-pet-indesktop` 的 fork，`origin` 指向 `xiaotutuLunaBunny/dsh-pet-indesktop`，本地 `main` 上叠加了记忆脑、可爱互动、对话轨迹、fcitx 插件修复等自有功能。
相关文档：[`UPSTREAM-INTEGRATION-2026-08-26.md`](UPSTREAM-INTEGRATION-2026-08-26.md)（上一次上游合并与维护边界）、[`CURRENT.md`](CURRENT.md)（当前基线）。

---

## 一、远程与分支约定

| 远程 | 地址 | 用途 |
|---|---|---|
| `origin` | `https://github.com/xiaotutuLunaBunny/dsh-pet-indesktop.git` | 自己的 fork，**唯一推送目标** |
| `upstream` | `https://github.com/MerZlin/dsh-pet-indesktop.git` | 官方仓库，**只 fetch，不 push** |

首次配置（新机器/重新 clone 后）：

```bash
git remote -v                                   # 应看到 origin
git remote add upstream https://github.com/MerZlin/dsh-pet-indesktop.git   # 仅当缺 upstream 时
git config user.name  xiaotuzi                  # 与历史提交一致
git config user.email xiaotuzi@local
```

分支使用建议（长期方案）：

- `main` 是集成分支，**始终保持可运行**，只用来合入整批改动和接收官方合并。
- 本地新功能从 `main` 切 `feature/xxx` 开发，完成后 `--no-ff` 合回 `main`；避免在 `main` 上长期留未提交改动（合并时 `git status` 必须是干净的）。
- 每次合并前打备份分支，出问题可直接 `git reset --hard backup/...` 回滚。
- 选择 **merge 而不是 rebase** 同步官方：本地 `main` 已推送，rebase 会改写历史需要 force-push，备份与追溯都会更麻烦；merge 保留官方原始提交，冲突只需解决一次。

---

## 二、网络与代理（本机）

本环境默认 `HTTPS_PROXY=http://127.0.0.1:35467` 访问 github.com 会 502/超时；可用通道是本地 SOCKS5 `127.0.0.1:7897`。

```bash
# 给单条命令临时指定代理（推荐，不影响其它终端）
git -c http.proxy=socks5h://127.0.0.1:7897 fetch upstream --prune --tags
git -c http.proxy=socks5h://127.0.0.1:7897 push origin main
git -c http.proxy=socks5h://127.0.0.1:7897 ls-remote origin HEAD   # 测试连通性
```

注意必须是 `socks5h://`（让 DNS 也走代理），不是 `http://`。凭据由 `credential.helper=store` 的 `~/.git-credentials` 提供。

---

## 三、每次合并的标准步骤

```bash
# 0) 工作区必须干净：未提交改动先提交或暂存，否则冲突状态会被污染
git status --short

# 1) 备份当前 main
git branch backup/pre-upstream-$(date +%Y%m%d) main

# 2) 拉取官方（带可用代理）
git -c http.proxy=socks5h://127.0.0.1:7897 fetch upstream --prune --tags

# 3) 看清规模与重叠面
git rev-list --left-right --count main...upstream/main     # 左=本地领先，右=落后
MB=$(git merge-base main upstream/main)
comm -12 <(git diff --name-only "$MB" main | sort) \
         <(git diff --name-only "$MB" upstream/main | sort) # 两边都改过的文件=冲突候选

# 4) 启动合并（保留 merge 提交）
git merge upstream/main --no-ff
# 或先预演：git merge --no-commit --no-ff upstream/main 然后逐项检查

# 5) 解决冲突（见下一节），确认无残留标记
grep -rn '^<<<<<<<\|^=======$\|^>>>>>>>' pet tests docs scripts AGENTS.md .gitignore || echo clean
git add -A

# 6) 静态检查 + 架构预算 + 聚焦测试（见验证节）

# 7) 提交合并
git commit   # 或 git commit -m "合并官方 upstream/main（<短哈希>）到本地 main"

# 8) 启动冒烟（见验证节）

# 9) 推送自己的 fork
git -c http.proxy=socks5h://127.0.0.1:7897 push origin main
```

回滚：合并提交前 `git merge --abort`；提交后（未推送时）`git reset --hard backup/pre-upstream-YYYYMMDD`。

---

## 四、冲突处理口径（按类型）

| 类型 | 处理方式 |
|---|---|
| 文档/索引（`docs/INDEX.md`、`docs/SETTINGS-CHANGE-GATES.md`） | **并集**：保留双方条目，按日期倒序/原表格结构插入；不要整文件取一边。 |
| 配置/内存（`pet/config.py`、`pet/chat/memory.py`、`memory_recall.py`） | **并集**：保留本地新增键/函数，同时接入上游新增参数与行为（如 `dismissed` 透传、rejected 凭据闸日志）。 |
| 构建脚本（`scripts/build_pyside6_fcitx_plugin.sh`） | 保留本地关键修正（`-DCMAKE_PREFIX_PATH`、先取 `nm` 符号到变量再匹配，避免 `pipefail` 下 `nm | grep -q` 假阴性），在其上叠加官方新增参数。 |
| 大重构文件（`pet/app.py`、`pet/overlay_shell.py`、`pet/chat/widgets.py`、`pet/platform_linux.py`） | **先取上游**：`git checkout --theirs <file>`，再按第五节「本地功能清单」把本地功能以函数/方法块/hook 形式逐项补回；不要手工双向合还原。 |
| 测试 | 优先采用上游版本；本地独有用例保留，集合型断言取并集（如 `test_features.py` 的功能集合）。 |
| `README.md` 等被上游整体重写的文档 | 采用上游版本，本地若有必须保留的段落再单独补。 |

> 上游重构过的文件里，本地新增代码经常「看起来还冲突」其实只是上下文错位——取上游后重新插入比逐 hunk 手工合并快得多，也避免漏掉上游新增的调用点。

---

## 五、本地功能清单（每次合并后逐项确认仍在）

| 本地功能 | 核心实现位置 | 合并后必须核对的接线点 |
|---|---|---|
| 记忆脑 `memory_brain` | `pet/brain/*`、`pet/brain/runtime.py`、`pet/memory_brain/module.toml`（声明目录，实现入口 `entry = "pet.brain"`） | `pet/services/brain_runtime.py::BrainRuntimeAssembly`（`_sync_brain_runtime`/`_close_brain_runtime`/`open_brain_map` 等），`AppShell` 继承该 mixin；`pet/services/window_wiring.py` 的 `on_open_brain_map`；`pet/services/app_exit.py` 的关闭步骤；`pet/services/island.py` 的 `runtime.on_reply`；`pet/context_menus/registry.py::add_open_brain_map`；`pet/config.py` 的 `_merge_memory_brain_data`；`pet/chat/memory_recall.py` 的 `rrf`/`recall_fused`。 |
| 可爱互动 / 复杂互动 | `pet/cute_touch.py`、`pet/cute_extra*.py`、`pet/cute_companion_window.py`、`pet/cute_shell_hooks.py` | `OverlayShell(CuteShellHooks, ScreenHosts, ScreenGeometry, QObject)`；`pet/screen_host/hosts.py` 的 `_cute` 属性、`host.cute`/`host.cute_extra` 构建、`extras` 顺序、`cute.forget` 监听；`pet/overlay_shell.py` 的鼠标事件与显隐/退出钩子；legacy 侧 `pet/window.py` + `pet/window_optional_services.py` 的 press/drag/click/物理转发。 |
| 对话轨迹标签页 | `pet/chat/trajectory.py`、`pet/chat/trajectory_widgets.py` | `pet/chat/widgets.py` 标题行 `view_tab_bar`、`trajectory_view` 懒构建、`_switch_view`/`_ensure_trajectory_view`/`_rebuild_trajectory`/`_sync_trajectory`；`pet/chat/window_base.py` 的 `_sync_trajectory` 基方法与 `_load`/`clear_session` 调用。 |
| Linux fcitx 插件 ABI 诊断 | `pet/platform_linux.py`（`prime_qt_runtime_libraries`、`find_input_method_plugins`、`probe_input_method_plugin`、`warn_if_fcitx_plugin_unusable`、`_x11_bypass_wm_flag`） | `pet/app.py` 中 `main()` 在 `_setup_logging` 后调用 `_warn_if_fcitx_plugin_unusable`（别名指向 `platform_linux.warn_if_fcitx_plugin_unusable`）；`pet/overlay_window.py` 导入 `_x11_bypass_wm_flag`；`scripts/build_pyside6_fcitx_plugin.sh`；`./petctl.sh setup-im`。 |
| 本地启停脚本 | `petctl.sh` | 默认运行时 `PET_RUNTIME=petcore`（5.0 新架构，`python -m petcore`，日志 `.run/petcore.log`）；`PET_RUNTIME=pet` 可回退 4.5 旧架构；start 的额外参数原样透传（如 `--root .scratch/dev-data --character shenshen`）。`.run/<runtime>.meta` 记录启动时的 `git HEAD` 与版本串，拉取新代码后再次 `./petctl.sh start` 会自动检测并重启到最新代码；`start`/`status` 输出都带 `git describe` 版本串（如 `5.0.0-28-gdf40b8b6`，有未提交改动带 `-dirty`）、模块版本（petcore 0.5.0）与分支，启动日志标题行也写入同一版本串；`stop`/启动前会清理首行 pid 已死的 `petcore.lock` 残锁。 |
| 文档与报告 | `docs/*.md` | 新文档必须登记到 `docs/INDEX.md`；PR 报告按日期插入「PR 报告存档」列表。 |

新功能请登记到本表，下次合并照着核对。

---

## 六、架构行数预算（红线）

`tests/test_architecture.py` 对骨架文件设置**只许下调**的行数预算（`APP_PY_LINE_BUDGET`、`OVERLAY_SHELL_PY_LINE_BUDGET`、`CHAT_WIDGETS_PY_LINE_BUDGET`、`WINDOW_PY_LINE_BUDGET`、`MODERN_SETTINGS_DIALOG_PY_LINE_BUDGET` 等）。

超预算时按顺序处理：

1. **先拆职责**：把整块方法挪进独立职责模块（本次例子：记忆脑方法 → `pet/services/brain_runtime.py::BrainRuntimeAssembly`，壳侧互动方法 → `pet/cute_shell_hooks.py::CuteShellHooks`，fcitx 告警函数 → `pet/platform_linux.py`），骨架只留 import/一行委派。
2. **只有确实无法拆的钩子**（如散在事件流里的控制点）才按规则校准：常量改为「实测行数 + 10 行余量」，在常量上方写日期 + 实测数 + 理由注释，并**同步更新 `AGENTS.md` 里的预算表和段落**。本次校准：`WINDOW_PY_LINE_BUDGET = 4305`（实测 4295）、`OVERLAY_SHELL_PY_LINE_BUDGET = 6851`（实测 6841）。
3. 不要用压行/删注释去凑预算。

---

## 七、验证清单

```bash
# 静态检查
.venv/bin/python -m ruff check pet tests scripts        # 期望 All checks passed

# 架构预算守卫
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests/test_architecture.py

# 本地功能与合并热点聚焦集（2026-12-30 实测 343 passed）
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q \
  tests/test_architecture.py tests/test_config_schema.py tests/test_features.py \
  tests/test_linux_input_method.py tests/test_pet_cute_touch_window.py \
  tests/test_overlay_cute_touch.py tests/test_overlay_cute_extra.py \
  tests/test_window_cute_extra.py tests/test_sprite_cute_touch.py \
  tests/test_cute_touch_menu_settings.py \
  tests/test_chat_trajectory_model.py tests/test_chat_trajectory_view.py \
  tests/test_brain_runtime.py tests/test_brain_recall_fused.py \
  tests/test_memory_recall.py tests/test_menu_response.py

# 声明层 / 清单 / 设置页 / 文档引用守卫（合并后必须全绿；2026-12-30 修复后 515 passed, 3 skipped）
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q \
  tests/test_feature_gate_guards.py tests/test_feature_config_key_liveness.py \
  tests/test_module_manifest.py tests/test_feature_modules_gating.py \
  tests/test_feature_activation.py tests/test_settings_features.py \
  tests/test_product_e2e_manifest.py tests/test_reference_citations.py

# app / 平台相关（2026-12-30：71 passed, 3 skipped, 2 failed 均为已知环境红）
QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q \
  tests/test_app_exit_order.py tests/test_app_lazy_imports.py \
  tests/test_app_menu_install.py tests/test_app_services_coupling.py \
  tests/test_app_shell_f2.py tests/test_app_startup_fallback.py \
  tests/test_platform_linux_x11.py tests/test_overlay_instance_gate.py
```

已知环境性失败（纯上游 `upstream/main` 在本机 Linux 环境同样失败，不是合并回归）：

- `tests/test_platform_linux_x11.py` 中 2 条：本机是 Linux/X11，X11 兼容层实际启用，测试却按「在非 X11 上关闭」断言。
- `tests/test_menu_layout.py` 中 3 条响应式编辑器用例：`layoutMode == 'wide'` 而非断言中的 `'medium'`。
- `tests/test_island_alert_colors.py`（2 条）：offscreen 下找不到满足条件的收缩级。
- `tests/test_owner_widget_thread_lifetime.py`（偶发 1 条）：用例对 Qt 对象释放时机敏感，单跑与全量结果不一致。
- `tests/test_assistant_self_drawn_theme.py`（2 条）、`tests/test_petcore_net.py`（1 条，本机代理拦截导致未抛 HTTPError）、`tests/test_assistant_migration_ui.py`（1 条）也已在纯上游复现。
- 需要真实执行引擎二进制的 `tests/test_agent_headless.py`、`tests/test_c4_*.py`、`tests/test_scheduler_*.py`、`tests/test_harness_projection.py`：本机未构建 pet-harness（`PET_HARNESS_BIN` 缺省），属环境红而非合并回归。

确认方法：在干净基线复跑。

```bash
git worktree add /tmp/upstream_check upstream/main
cd /tmp/upstream_check && QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q <失败文件>
# 验证完清理
cd - && git worktree remove /tmp/upstream_check
```

全量测试 `QT_QPA_PLATFORM=offscreen .venv/bin/python -m pytest -q tests` 在本机非常慢（2026-12-30 实测 74 分钟，24189 passed / 1397 skipped），合并时至少跑完上面几组聚焦集；时间允许再跑全量。本次全量暴露并修复了几处合并后集成守卫：`pet/memory_brain/module.toml`（声明层 18 模块）、`brain_runtime.py` 的相对导入（`..brain`）、产品真环境基线（新增 `tests/test_brain_map_panels.py`）、文档行号引用漂移、设置页 17→18 模块断言；修复后相关守卫全绿，余下失败均可在纯上游 `upstream/main` 复现（见上）。全量跑中另有 28 个 setup error（`pet.chat.agent_tools` 属性缺失）在单文件复跑不复现，未定位到合并改动。

启动冒烟（Linux/X11）：

```bash
# 先确认没有残留实例门（锁文件内容持有 pid；只有 ps 确认 pid 已死才手动删锁）
ls -la ~/.config/dsh-pet-standalone/overlay-instance.lock
rm -f ~/.config/dsh-pet-standalone/overlay-instance.lock

# 前台限时启动 12 秒：exit=124 表示一直跑在 Qt 事件循环里，即启动成功
timeout 12 .venv/bin/python -m pet

# 或后台启停（注意本工具会话结束可能回收后台子进程）
./petctl.sh start && ./petctl.sh status && tail -30 .run/pet.log
./petctl.sh stop
```

正常启动日志会出现 `qt.multimedia.ffmpeg: Using Qt multimedia with FFmpeg ...`；`QPixmap::setMask() mask size differs from pixmap size` 与 `pw.conf ... can't load config client.conf` 是已知无害告警。`timeout` 终止后同样可能留下过期锁，按上面 `rm -f` 处理。

---

## 八、本次合并记录（2026-12-30）

- 合并基线：merge-base `34d810b1`；本地 `53bf62d3` 领先 15 个提交，官方 `f4346e6a`（2026-12-29 `Merge pull request #475`）领先 453 个提交。
- 合并提交：`3cb54254`，父提交 `53bf62d3` + `f4346e6a`。
- 冲突文件 18 个：`.gitignore`、`README.md`、`scripts/build_pyside6_fcitx_plugin.sh`、`pet/config.py`、`pet/chat/memory.py`、`pet/chat/memory_recall.py`、`pet/platform_linux.py`、`pet/overlay_window.py`、`pet/chat/widgets.py`、`pet/overlay_shell.py`、`pet/app.py`、`pet/context_menus/registry.py`、`docs/INDEX.md`、`docs/SETTINGS-CHANGE-GATES.md`、`tests/test_features.py`、`tests/test_menu_layout.py`、`tests/test_config_schema.py`、`tests/test_architecture.py`；另有上游新增文件与本地新增文件重叠的 add/add 冲突（如 `pet/platform_linux.py`）。
- 上游主要变化：`pet/app.py` 5575 → 2546 行（拆出 `pet/services/` 多个 Assembly）、`overlay_shell.py` 宿主层拆入 `pet/screen_host/`、`chat/widgets.py` 拆出 `chat/window_base.py::ChatWindowView` 与 `session_controller.py`。
- 本次新增的本地职责模块：`pet/cute_shell_hooks.py`（`CuteShellHooks` mixin，192 行）、`pet/services/brain_runtime.py`（`BrainRuntimeAssembly` mixin，193 行）。
- 顺带修复：`tests/test_pet_cute_touch_window.py` 的双击用例因点击池随机抽到 `"点击回应-元气挥手"` 而偶发失败（约 1/5 概率），已用 `monkeypatch` 固定 `PetWindow._pick` 抽签结果，连跑 8 轮 12 passed。
- 验证结果：`ruff check pet tests scripts` 全过；聚焦集 343 passed（37.61s）；架构预算 26 passed；app/平台组 71 passed / 3 skipped / 2 已知环境失败；`timeout 12 .venv/bin/python -m pet` exit=124（正常驻留事件循环）。
- 环境插曲：启动时发现 19:14 遗留的 `overlay-instance.lock`（持有者 pid 5194 已不存在），POSIX 平台按设计不自动接管残锁，确认无进程后手动删除即可。
