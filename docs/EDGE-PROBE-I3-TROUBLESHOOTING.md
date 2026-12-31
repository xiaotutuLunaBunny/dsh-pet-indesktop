# 边缘探头特效在 Ubuntu 26 + i3 下不生效 — 排查与修复手册

> **现象**：桌宠拖到屏幕左/右缘时，在 GNOME（如 Ubuntu 24.04 + mutter）下会自动旋转 45°、只露出半个身子"探头"出屏幕外；同样的操作在 **Ubuntu 26 + i3** 下只是普通贴边停住，**没有探头特效**。
> **适用版本**：原生版 `dsh-pet-core`（`petcore/`）；legacy 版 `dsh-pet-standalone`（`pet/`）已自带修复，不受影响。
> **本文目标**：给 i3 那台机器按步骤自查、定位并解决，全部命令可直接粘贴。

---

## 0. 一句话结论

这个特效靠**把窗口移出屏幕边界**来制造"半身出屏"的视觉效果。i3 会接管并钳制普通托管窗口在 workarea 内，不允许越屏，所以探头做不出来。

修复只需两件事，**都不用动 i3 配置**：
1. 代码层给原生版 Linux 窗口补 `Qt.WindowType.BypassWindowManagerHint`（override-redirect，对齐 legacy 版）——**本仓库已提交该修复，i3 那台 `git pull` 即可**。
2. 确认开关 `edge_probe_enabled = true`（默认 `false`）。

---

## 1. 先搞清楚这个特效是什么

截图里的效果叫**边缘探头**（`EdgeProbeController`，`petcore/ui/edge_probe.py`）：

- 桌宠贴到屏幕左/右缘静息约 0.35s 后触发；
- 身体旋转 **45°**（`EDGE_PROBE_ANGLE = 45.0`）、只露出 **55%**（`EDGE_PEEK_EXPOSURE = 0.55`）；
- 点击拉直，5 秒后回到探头。

关键实现在 `petcore/ui/pet_window.py:322`：

```python
def move_probe_to(self, x):
    self.move(int(round(x)), self.y())
```

它**靠 `move()` 把整个窗口平移到屏幕边界之外**来裁掉半个身子。以 1920×1200 屏幕为例（身体框 `body_local=(153,65,156,194)`，窗口 461×259）：

| 阶段 | 窗口 x | 说明 |
|---|---|---|
| 贴左缘 `snap` | 1767 | 正常贴边，身体刚贴住屏幕左缘 |
| 探头 `target` | 1724 | 窗口需越出屏幕左缘 **约 196px** 才能露出 55% |

**所以特效成立的前提是：窗口允许被放到屏幕边界之外。** 这正是 i3 与 GNOME 的分歧点。

---

## 2. 分步排查（i3 那台按序执行）

### Step 1：确认会话是 X11 + i3

```sh
echo "$XDG_SESSION_TYPE / $DISPLAY / $WAYLAND_DISPLAY"
wmctrl -m 2>/dev/null | head -3   # 没有 wmctrl 可看：xprop -root _NET_SUPPORTING_WM_CHECK
```

期望：`x11`、`DISPLAY` 非空、`WAYLAND_DISPLAY` 空，WM 为 `i3`。
> i3 只支持 X11；若拿了 Wayland 会话，先切回 X11 登录 i3。

### Step 2：确认开关 `edge_probe_enabled` 已打开

原生版配置在 `~/.config/dsh-pet-core/config.json`（以及 `config-pet-*.json` 多槽位）：

```sh
python3 -c "
import json, glob
for f in sorted(glob.glob('/home/xiaotuzi/.config/dsh-pet-core/config*.json')):
    d = json.load(open(f))
    print(f, 'edge_probe_enabled =', d.get('edge_probe_enabled'))
"
```

- **期望 `True`**。代码默认 `False`（`petcore/config.py:334`），需要手动打开。
- 打开方式（二选一）：
  - **界面**：桌宠托盘 → 右键菜单「边缘探头」（`menu_actions.py:410`），或 设置 →「屏幕与位置」→ 勾选「边缘探头」（提示语："贴到屏幕左/右缘后自动 45° 探头；点击拉直，5 秒后回到探头。"）。
  - **配置**：先退出桌宠，再改文件（运行中的进程会覆盖回去）：
    ```sh
    for f in ~/.config/dsh-pet-core/config*.json; do
      python3 -c "import json,sys; p=sys.argv[1]; d=json.load(open(p)); d['edge_probe_enabled']=True; json.dump(d,open(p,'w'),ensure_ascii=False,indent=2); print('OK',p)" "$f"
    done
    ```

> 若开关本来就是 `False`，打开后重启即可，通常不用再往下查。若已是 `True` 仍无特效，继续 Step 3。

### Step 3：确认代码含 override-redirect 修复（关键）

查看原生版窗口标志：

```sh
cd /home/xiaotuzi/lyt/code/python/dsh/dsh-pet-indesktop
sed -n '509,530p' petcore/ui/pet_window.py
```

**期望**在 `_apply_flags()` 的 `else`（非直播）分支里能看到这一句：

```python
if sys.platform == "linux":
    flags |= Qt.WindowType.BypassWindowManagerHint
```

- **没有这句** → 就是 bug 所在，执行 `git pull` 更新代码（本仓库已修复并提交）。
- **有这句** → 继续 Step 4 看运行中的窗口是否真的生效。

### Step 4：看运行中窗口是否真的成了 override-redirect

启动桌宠后，找桌宠窗口 ID 并检查 X11 属性：

```sh
# 找 root 直属的桌宠窗（override-redirect 窗不会出现在 wmctrl -l 里）
xwininfo -root -tree | grep -i 'dsh-pet-core\|dsh-pet' | head -20

# 拿到 WID 后（把 <WID> 换成上一步的 0x... ）：
xwininfo -id <WID> | grep -i 'Override Redirect'
xprop -id <WID> _NET_WM_WINDOW_TYPE
```

**判据**：

| 项 | 已修复（特效可用） | 未修复（i3 钳制） |
|---|---|---|
| `Override Redirect` | `Yes` | `No` |
| 窗口在 `xwininfo -root -tree` 中的位置 | **root 直属子窗**，不在任何 `i3-frame` 容器里 | 被包进 `i3-frame` |
| `xprop` 窗口类型 | 不受 WM 管理（override-redirect 优先） | `_NET_WM_WINDOW_TYPE_UTILITY` + `_KDE_NET_WM_WINDOW_TYPE_OVERRIDE` |

> 若 `Override Redirect: No`，说明跑的还是旧代码或未重启——更新代码并**完全退出桌宠后重启**。

---

## 3. 根因：为什么 GNOME 能、i3 不能

| | 当前这台 GNOME / mutter | Ubuntu 26 + i3 |
|---|---|---|
| 窗口类型（修复前） | `Qt.Tool`，带 `_KDE_NET_WM_WINDOW_TYPE_OVERRIDE` | 同一个窗口 |
| WM 是否接管 | mutter **认** `_KDE_NET_WM_WINDOW_TYPE_OVERRIDE`，不接管 → 允许窗口越屏 | i3 **不认**该 atom，接管并钳进 workarea |
| 探头越屏 ~196px | ✅ 放行 → 特效成立 | ❌ 被钳回屏幕内 → 只贴边、不探头 |

日常贴边移动都在 workarea 内，i3 允许，所以"能贴边"；唯独探头那一步要越屏，被 i3 拉回来。

对比两套实现：

- **legacy 版** `pet/platform_linux.py:329` 的 `_x11_bypass_wm_flag()` 在 Linux 明确返回 `Qt.WindowType.BypassWindowManagerHint`（真正的 override-redirect），i3 物理上管不了它 → i3 下特效正常。
- **原生版** `petcore/ui/pet_window.py::_apply_flags()` 原先**漏了这一句**，只用了 `Qt.Tool | FramelessWindowHint | WindowDoesNotAcceptFocus`，于是在 GNOME 下靠 mutter 认 atom "侥幸"生效，在 i3 下失效。

> 注：`petcore/ui/pet_window.py::_apply_flags()` 只对**非直播捕获模式**加该 flag；直播捕获模式需要 OBS/直播姬枚举到普通顶层窗口，刻意不加。

---

## 4. 解决方案（i3 那台照做）

**① 拉最新代码**（含 `BypassWindowManagerHint` 修复）：

```sh
cd /home/xiaotuzi/lyt/code/python/dsh/dsh-pet-indesktop
git pull
grep -n 'BypassWindowManagerHint' petcore/ui/pet_window.py   # 确认已包含
```

**② 确认开关**：按 Step 2 保证 `edge_probe_enabled = true`。

**③ 完全退出并重启桌宠**（务必退出干净，旧进程会覆盖配置/持旧窗口标志）：

```sh
./petctl.sh stop 2>/dev/null || true
# 确认无残留
ps -eo pid=,args= | grep -E 'petcore|dsh-pet-core' | grep -v grep
./petctl.sh start
```

**④ 验证**：把桌宠拖到屏幕左/右缘，静息约 0.35s，应看到旋转 45°、半身探出屏幕外；点击拉直、5 秒后回到探头。再用 Step 4 的 `xwininfo -id <WID> | grep -i 'Override Redirect'` 确认是 `Yes`。

---

## 5. 已知取舍与回退

- **override-redirect 的副作用**（与 legacy 版一致，详见 `UBUNTU-I3-ENV-SETUP-TROUBLESHOOTING.md` §3）：不受 WM 层序管理，X11 上「置底（`on_top=False`）」不再能把桌宠压到普通应用之下。桌宠默认 `always_on_top=True`，日常基本无感。
- **不想改代码/不想用原生版**：i3 那台可直接跑自带该 flag 的 **legacy 版**（`pet/`，`dsh-pet-standalone` / `./petctl.sh`），它有同一套边缘探头且 i3 下正常。
- **i3 配置侧无法补救**：i3 不允许托管窗口越出 workarea，单靠 `for_window ... floating enable` 之类规则救不了探头，必须从窗口 override-redirect 入手。

---

## 6. 关联文档

- i3 环境总排障（合成器 picom、托盘 trayer、输入法、窗口 reparent 等）：`docs/UBUNTU-I3-ENV-SETUP-TROUBLESHOOTING.md`
- 边缘探头状态机：`petcore/ui/edge_probe.py`、`petcore/engine/edge.py`
- 窗口标志与几何：`petcore/ui/pet_window.py`（`_apply_flags` / `move_probe_to` / `probe_bounds`）
- legacy 版 override-redirect 实现：`pet/platform_linux.py`（`_x11_bypass_wm_flag`）
