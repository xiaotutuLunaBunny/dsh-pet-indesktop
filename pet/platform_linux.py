# -*- coding: utf-8 -*-
"""X11 桌面兼容层（4.5 A13，PR #245 的 ``platform_linux``）。

**这个文件存在的理由只有三条**，每一条都是 Linux 上"窗口看起来在那儿、行为不对"
的具体成因：

1. **工作区（虚拟桌面）跟随**。桌宠是常驻窗口，用户切工作区时它应该跟着出现在每个
   工作区；X11 上这件事由 EWMH 的 ``_NET_WM_DESKTOP`` 属性表达（``0xFFFFFFFF`` =
   所有桌面）。窗口管理器不会替我们做，只能自己写这个属性。
2. **合成窗（frameless + translucent）的真实全局原点**。``QWidget.mapToGlobal`` 给
   的是 **client** 原点；窗口被 WM 加上装饰或重新居中之后，client 原点与用户看到的
   那个矩形不是同一个点。EWMH 的 ``_NET_FRAME_EXTENTS`` 给出「frame 到 client」的
   四边距离，补偿之后才是**真实的全局原点**。气泡定位按全局矩形算，差几像素就是
   "气泡飘在桌宠旁边"。
3. **透明脏区必须显式作废**。X11 没有 Windows 的逐像素 alpha 合成语义：搬动一个
   半透明窗口之后，旧位置那一片不一定会被父窗口重画，于是留下"鬼影"。把「旧矩形 ∪
   新矩形」显式作废（:func:`translucent_dirty_rect`）是能落地的做法。

**本机（Windows）无法验证**：本仓库的开发机是 Windows，没有 X11 会话。所以这个文件
被切成两层，验收也只到第一层——

- **纯逻辑层**（本模块的大部分）：会话种类判定、frame extents 补偿、脏区并集、
  要写的属性三元组。它们全是纯函数，在 Windows 上照样能跑真值表
  （``tests/test_platform_linux_x11.py``）——这层没有"猜"的成分，几何与协议值都是
  EWMH 规范原文。
- **执行层**（:func:`apply_all_workspaces` / :func:`query_frame_extents`）：``ctypes``
  调 ``libxcb.so.1``，**只在 ``sys.platform == "linux"`` 且确有 X11 时**才会被走到。
  它靠"失败就返回一句人话原因"来保证不把桌宠拖下水（缺 libxcb、X 连不上、原子不认，
  三种都有单独的原因），但**真机上写属性成没成、WM 认不认，本机验不了**（K 类，
  见报告）。

Qt 依赖**刻意不进来**：本模块只吃整数与字符串，所有 Qt 对象留在 ``speech_bubble`` /
``overlay_window`` 那一侧。这样几何真值表不需要建窗口就能跑，也避免"为了测一个原点
计算去起 QApplication"。
"""

from __future__ import annotations

import ctypes
import ctypes.util
import glob
import logging
import os
import re
import sys
import time
from pathlib import Path

log = logging.getLogger(__name__)

# 输入法插件探测（本地新增，与 X11 兼容层同处一个平台模块）：
# ``QLibrary`` 以模块级名字暴露，测试用 monkeypatch 替换它。
from PySide6.QtCore import QLibrary, Qt  # noqa: E402

#: EWMH「所有工作区」的哨兵值（``_NET_WM_DESKTOP`` 的取值）。
ALL_DESKTOPS = 0xFFFFFFFF

#: 要写的属性名与它的类型名（EWMH 规定 ``_NET_WM_DESKTOP`` 是 ``CARDINAL``）。
DESKTOP_ATOM_NAME = "_NET_WM_DESKTOP"
CARDINAL_TYPE_NAME = "CARDINAL"

#: frame extents 的读取缓存时长（秒）。WM 改装饰（最大化/切主题）不频繁，
#: 每次气泡落位都去问一遍 X 不值得。
FRAME_EXTENTS_TTL_SECONDS = 2.0


def session_kind() -> str:
    """当前图形会话的类型：``"x11"`` / ``"wayland"`` / ``"other"``。

    判定顺序是刻意的：**``WAYLAND_DISPLAY`` 优先于 ``DISPLAY``**。Wayland 会话里
    ``DISPLAY`` 通常**也存在**（XWayland 兼容层），先看 ``DISPLAY`` 会把每个 Wayland
    会话都误判成 X11，于是我们去写一个 XWayland 代理窗口的 EWMH 属性——那条路在
    Wayland 合成器眼里没有意义（它不读 EWMH 的虚拟桌面），纯粹白做。
    """
    if sys.platform != "linux":
        return "other"
    if os.environ.get("WAYLAND_DISPLAY"):
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return "other"


def enabled() -> bool:
    """本平台是否该走这条兼容层（**只有真 X11**）。

    非 Linux、无显示器、Wayland 一律 ``False``——调用点据此**一个字节都不改**原来的
    行为（Windows 上这条链路的输出必须与引入之前逐位一致）。
    """
    return session_kind() == "x11"


def desktop_property_request() -> tuple[str, str, int, tuple[int, ...]]:
    """要写的属性：``(属性名, 类型名, 格式, 数据)``。

    单独抽成函数是为了让它能被真值表钉住——EWMH 的 ``_NET_WM_DESKTOP`` 必须是
    ``CARDINAL`` / 32 位 / 一个 ``0xFFFFFFFF``。写成 ``STRING`` 或 64 位，WM 会静默
    忽略（不报错，属性就在那儿但没人读），那是最难查的一类失败。
    """
    return (DESKTOP_ATOM_NAME, CARDINAL_TYPE_NAME, 32, (ALL_DESKTOPS,))


def corrected_origin(
    point: tuple[int, int],
    extents: tuple[int, int, int, int] = (0, 0, 0, 0),
) -> tuple[int, int]:
    """把 Qt 报的 **client** 全局原点补偿成用户看到的那个矩形的原点。

    ``extents`` 是 EWMH ``_NET_FRAME_EXTENTS`` 的 ``(left, right, top, bottom)``：
    frame 比 client 每边多出多少像素。补偿量就是左上两个值——**只加不减**，因为
    client 永远在 frame 之内（``left`` / ``top`` 非负）。下界按 0 夹取：脏数据（某个
    WM 把 extents 报成负数）不许把窗口推出屏幕。
    """
    left, _right, top, _bottom = (int(value) for value in extents)
    x, y = point
    return (int(x) + max(0, left), int(y) + max(0, top))


def translucent_dirty_rect(
    old: tuple[int, int, int, int] | None,
    new: tuple[int, int, int, int] | None,
) -> tuple[int, int, int, int] | None:
    """搬动一个半透明窗口后必须重画的那块区域：``旧 ∪ 新``（``(x, y, w, h)``）。

    两边都为空（第一次落位且没有旧位置）时返回 ``None``——没有要作废的东西。只有一边
    时返回那一边：首次落位要重画新位置，销毁/隐藏要重画旧位置。
    """
    if old is None:
        return new
    if new is None:
        return old
    ox, oy, ow, oh = (int(v) for v in old)
    nx, ny, nw, nh = (int(v) for v in new)
    left = min(ox, nx)
    top = min(oy, ny)
    right = max(ox + ow, nx + nw)
    bottom = max(oy + oh, ny + nh)
    return (left, top, max(0, right - left), max(0, bottom - top))


# ---------------------------------------------------------------- 执行层（仅 X11）
_frame_cache: tuple[float, tuple[int, int, int, int]] | None = None
_lib_cache: object | None = None
_lib_failed = False


def _load_xcb():
    """拿 ``libxcb.so.1`` 的函数表；拿不到返回 ``None``（并只记一次）。

    只登记本模块真正用到的四个函数（``connect`` / ``disconnect`` / ``intern_atom`` /
    ``change_property`` / ``get_property``）。**不设 ``argtypes`` 到共享的
    ``ctypes.CDLL`` 实例上**——曾经有一批 bug 是"两个模块给同一个全局函数设了不同
    签名"，所以这里用私有的 ``CDLL`` 实例（与 ``platform_win`` 的私有绑定同一纪律）。
    """
    global _lib_cache, _lib_failed
    if _lib_cache is not None or _lib_failed:
        return _lib_cache
    if not enabled():
        _lib_failed = True
        return None
    try:
        name = ctypes.util.find_library("xcb") or "libxcb.so.1"
        lib = ctypes.CDLL(name)
        lib.xcb_connect.argtypes = [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]
        lib.xcb_connect.restype = ctypes.c_void_p
        lib.xcb_connection_has_error.argtypes = [ctypes.c_void_p]
        lib.xcb_connection_has_error.restype = ctypes.c_int
        lib.xcb_disconnect.argtypes = [ctypes.c_void_p]
        lib.xcb_disconnect.restype = None
        lib.xcb_intern_atom.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_char_p,
        ]
        lib.xcb_intern_atom.restype = ctypes.c_void_p
        lib.xcb_intern_atom_reply.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                              ctypes.c_void_p]
        lib.xcb_intern_atom_reply.restype = ctypes.c_void_p
        lib.xcb_change_property.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_uint32, ctypes.c_uint8, ctypes.c_uint32, ctypes.c_void_p,
        ]
        lib.xcb_change_property.restype = ctypes.c_int
        lib.xcb_flush.argtypes = [ctypes.c_void_p]
        lib.xcb_flush.restype = ctypes.c_int
        lib.xcb_get_property.argtypes = [
            ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint32, ctypes.c_uint32,
            ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
        ]
        lib.xcb_get_property.restype = ctypes.c_void_p
        lib.xcb_get_property_reply.argtypes = [ctypes.c_void_p, ctypes.c_void_p,
                                               ctypes.c_void_p]
        lib.xcb_get_property_reply.restype = ctypes.c_void_p
        lib.xcb_get_property_value.argtypes = [ctypes.c_void_p]
        lib.xcb_get_property_value.restype = ctypes.POINTER(ctypes.c_uint32)
        lib.xcb_get_property_value_length.argtypes = [ctypes.c_void_p]
        lib.xcb_get_property_value_length.restype = ctypes.c_int
        lib.free.argtypes = [ctypes.c_void_p]
        lib.free.restype = None
    except Exception:
        log.debug("libxcb 不可用（X11 兼容层关闭）", exc_info=True)
        _lib_failed = True
        return None
    _lib_cache = lib
    return lib


def _with_connection(callback):
    """开一个一次性 X 连接跑 ``callback(conn, lib, root)``，无论成败都断开。

    返回 ``(结果, 原因)``：原因为空串表示这一趟没有问题。**一次一个连接**是有意的：
    桌宠是常驻进程，长期挂一个 X 连接意味着 X 重启/合成器重启之后所有后续调用都对着
    一个死连接失败，而"每次开、每次关"最多多花几百微秒，且天然自愈。
    """
    lib = _load_xcb()
    if lib is None:
        return None, "本机没有可用的 libxcb（X11 兼容层不生效）"
    error = ctypes.c_int(0)
    conn = lib.xcb_connect(None, ctypes.byref(error))
    if not conn or lib.xcb_connection_has_error(conn):
        if conn:
            lib.xcb_disconnect(conn)
        return None, "连不上 X 服务器（DISPLAY 无效或已断开）"
    try:
        setup_root = 0  # 0 = 让 X 自己解析 root（xcb 的 RootWindow 常量）
        return callback(conn, lib, setup_root), ""
    except Exception as exc:
        log.debug("X11 兼容层调用失败", exc_info=True)
        return None, f"X11 调用失败（{exc.__class__.__name__}）"
    finally:
        lib.xcb_disconnect(conn)


def _intern(conn, lib, name: str) -> int:
    cookie = lib.xcb_intern_atom(conn, 0, len(name), name.encode("utf-8"))
    reply = lib.xcb_intern_atom_reply(conn, cookie, None)
    if not reply:
        raise RuntimeError(f"intern_atom({name}) 无应答")
    # xcb_intern_atom_reply_t: response_type(u8) pad(u8) sequence(u16) length(u32) atom(u32)
    atom = ctypes.cast(reply, ctypes.POINTER(ctypes.c_uint32))
    value = int(atom[3])
    lib.free(reply)
    return value


def apply_all_workspaces(window_id: int) -> str:
    """把窗口钉到**所有工作区**（EWMH ``_NET_WM_DESKTOP = 0xFFFFFFFF``）。

    返回空串 = 已下发；非空 = 人话原因（**不抛**：桌宠不能因为"工作区跟随没生效"
    就起不来）。``window_id`` 是 ``QWindow.winId()`` 的整数形态（X11 上就是 XID）。
    """
    if not enabled():
        return "不是 X11 会话（Wayland 不读 EWMH 的虚拟桌面）"
    if not window_id:
        return "窗口还没有原生句柄（先 show 再调用）"
    name, type_name, fmt, data = desktop_property_request()

    def _run(conn, lib, root) -> bool:
        atom = _intern(conn, lib, name)
        type_atom = _intern(conn, lib, type_name)
        payload = (ctypes.c_uint32 * len(data))(*data)
        lib.xcb_change_property(
            conn, 0,  # 0 = PROP_MODE_REPLACE
            ctypes.c_uint32(window_id), ctypes.c_uint32(atom), ctypes.c_uint32(type_atom),
            fmt, len(data), ctypes.cast(payload, ctypes.c_void_p),
        )
        lib.xcb_flush(conn)
        return True

    _result, reason = _with_connection(_run)
    if reason:
        return reason
    # **不解读返回值**：``xcb_change_property`` 是 void 请求，错误只能靠
    # ``xcb_request_check`` 取，而"属性写进去了"与"窗口管理器采纳了"是两件事
    # （EWMH 只规定客户端怎么表达意图）。这里如实说"已下发"——是否真的在每个
    # 工作区可见，只能在真机上用 xprop / 切工作区确认（本机无 X11，未验）。
    return ""


def query_frame_extents(window_id: int) -> tuple[int, int, int, int]:
    """读窗口的 ``_NET_FRAME_EXTENTS``；读不到一律 ``(0, 0, 0, 0)``（带 TTL 缓存）。

    ``(0, 0, 0, 0)`` 是**安全默认**：没有装饰信息时"client 原点就是用户看到的原点"，
    与引入本补偿之前的行为一致。读不到不是错误——很多 WM 对无边框窗口根本不设这个
    属性，那正是"不需要补偿"的形状。
    """
    global _frame_cache
    zero = (0, 0, 0, 0)
    if not enabled():
        return zero
    now = time.monotonic()
    if _frame_cache is not None and now - _frame_cache[0] < FRAME_EXTENTS_TTL_SECONDS:
        return _frame_cache[1]
    if not window_id:
        return zero

    def _run(conn, lib, root) -> tuple[int, int, int, int]:
        atom = _intern(conn, lib, "_NET_FRAME_EXTENTS")
        cookie = lib.xcb_get_property(
            conn, 0, ctypes.c_uint32(window_id), ctypes.c_uint32(atom),
            ctypes.c_uint32(0),  # 0 = ANY type
            0, 4,               # offset, length（四个 CARDINAL）
        )
        reply = lib.xcb_get_property_reply(conn, cookie, None)
        if not reply:
            return zero
        try:
            length = int(lib.xcb_get_property_value_length(reply) or 0)
            if length < 4:
                return zero
            values = lib.xcb_get_property_value(reply)
            return tuple(int(values[index]) for index in range(4))
        finally:
            lib.free(reply)

    result, reason = _with_connection(_run)
    if reason:
        log.debug("读 frame extents 失败：%s", reason)
        result = zero
    _frame_cache = (now, result)
    return result


def reset_state() -> None:
    """清掉 frame extents 缓存（测试与"刚换过窗口装饰"时用）。"""
    global _frame_cache
    _frame_cache = None


# ============================================================ X11 覆盖重定向 + 输入法插件探测（本地平台层）
def _x11_bypass_wm_flag() -> Qt.WindowType:
    """X11（linux）返回 ``BypassWindowManagerHint``，其余平台返回空标志。

    空标志可直接 ``flags |= 0``，调用点无需自行判平台（同
    ``platform_mac._mac_no_window_shadow_flag`` 惯例）。Wayland 原生平台会
    忽略该标志（无 override-redirect 概念），无需额外分派；本应用的
    Wayland 会话在 ``app.py`` 已强制走 xcb/XWayland。
    非 linux 返回 ``Qt.WindowType(0)``（同 ``_mac_no_window_shadow_flag``
    惯例；PySide6 的 WindowType 枚举没有 NoFlag 成员）。
    """
    if sys.platform == "linux":
        return Qt.WindowType.BypassWindowManagerHint
    return Qt.WindowType(0)


# ---------------------------------------------------------------- 输入法插件
# 诊断专用：任何 IO/加载失败都降级为"这个候选不行"，绝不对调用方抛异常，
# 更不许改变 Qt 自己的插件选择结果。

def _bundled_plugin_root() -> Path | None:
    """PySide6 wheel / 冻结产物自带的 Qt 插件根目录。

    冻结（PyInstaller）= ``sys._MEIPASS/PySide6/Qt/plugins``；开发态 =
    site-packages 里 PySide6 包内的 ``Qt/plugins``。判不出返回 None。
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "PySide6" / "Qt" / "plugins"
        if candidate.is_dir():
            return candidate
    try:
        import PySide6
        candidate = Path(PySide6.__file__).resolve().parent / "Qt" / "plugins"
        if candidate.is_dir():
            return candidate
    except (ImportError, OSError):
        pass
    return None


def _system_plugin_roots() -> list[Path]:
    """发行版系统 Qt6 插件根（dpkg 多架构目录优先，回退 /usr/lib/qt6）。"""
    out: list[Path] = []
    for pattern in ("/usr/lib/*/qt6/plugins", "/usr/lib/qt6/plugins", "/usr/lib64/qt6/plugins"):
        for d in sorted(glob.glob(pattern)):
            p = Path(d)
            if p.is_dir() and p not in out:
                out.append(p)
    return out


def _bundled_qt_lib_dir() -> Path | None:
    """随进程运行的 PySide6 自带 Qt 库目录（与 :func:`_bundled_plugin_root` 同源）。"""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "PySide6" / "Qt" / "lib"
        if candidate.is_dir():
            return candidate
    try:
        import PySide6
        candidate = Path(PySide6.__file__).resolve().parent / "Qt" / "lib"
        if candidate.is_dir():
            return candidate
    except (ImportError, OSError):
        pass
    return None


# 输入法插件的 DT_NEEDED 里会出现的 Qt 运行库（本机对成品插件 ``readelf -d`` 实测）。
_QT_RUNTIME_LIBS = ("libQt6Core.so.6", "libQt6Gui.so.6", "libQt6Widgets.so.6", "libQt6DBus.so.6")


def prime_qt_runtime_libraries() -> list[str]:
    """把输入法插件依赖的 Qt 运行库按 soname 提前映射进来，返回成功的文件名。

    为什么必需：ld.so 按 soname 复用**已映射**的库。成品进程里
    ``import PySide6.QtWidgets`` 已带入 PySide6 自己的 Core/Gui/Widgets，xcb 平台插件
    又带入 QtDBus；但启动诊断跑在 QApplication 之前，QtDBus 往往还没映射——此时
    实测插件会把 DT_NEEDED 的 ``libQt6DBus.so.6`` 解析到**系统 apt 的那一份**，
    报出来的是系统库自己的 undefined symbol（本机 2026-11-02 实测），把“其实能用”
    的插件误判为坏。预热 = 让探测复现 Qt 自己加载插件时的映射状态。
    单个库加载失败不抛：缺了就缺了，后面的实测会说它自己的答案。
    """
    lib_dir = _bundled_qt_lib_dir()
    if lib_dir is None:
        return []
    loaded: list[str] = []
    for name in _QT_RUNTIME_LIBS:
        path = lib_dir / name
        if not path.is_file():
            continue
        try:
            if QLibrary(str(path)).load():
                loaded.append(name)
        except Exception:  # noqa: BLE001 - 预热不是结论，交给实测
            pass
    return loaded


def input_method_plugin_search_dirs() -> list[Path]:
    """Qt 会扫描 ``platforminputcontexts`` 的候选目录（顺序即优先级，去重）：
    随包目录 → 冻结根 → ``QT_PLUGIN_PATH`` → 系统 Qt6 多架构目录。

    不预先检查存在性：缺目录由 :func:`find_input_method_plugins` 的 iterdir
    容错吞掉；这里过早过滤会让开发态（目录尚未装插件）连"找过哪里"都答不出。
    """
    roots: list[Path] = []
    bundled = _bundled_plugin_root()
    if bundled is not None:
        roots.append(bundled)
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        roots.append(Path(meipass))
    for item in os.environ.get("QT_PLUGIN_PATH", "").split(os.pathsep):
        if item.strip():
            roots.append(Path(item.strip()))
    roots.extend(_system_plugin_roots())
    out: list[Path] = []
    for root in roots:
        candidate = root / "platforminputcontexts"
        if candidate not in out:
            out.append(candidate)
    return out


def _plugin_key_pattern(module_key: str) -> re.Pattern:
    """插件文件名的模块键匹配（从词首起算，允许 ``lib`` 前缀与版本号后缀）：
    ``fcitx`` 要命中 ``libfcitx5platforminputcontextplugin.so``，
    但不能命中 ``libcompose…so``/``libibus…so``。"""
    return re.compile(rf"^(?:lib)?{re.escape(module_key)}\d*", re.IGNORECASE)


def find_input_method_plugins(module_key: str, dirs=None) -> list[Path]:
    """按命名惯例列出候选插件文件（``dirs=None`` = 用 Qt 的搜索目录）。

    只做文件名筛选，不解析 ELF 元数据：判据来自实测加载，这里只需要
    "该试哪些文件"。同一目录内排序稳定，跨目录按优先级顺序。
    """
    if dirs is None:
        dirs = input_method_plugin_search_dirs()
    pattern = _plugin_key_pattern(module_key)
    out: list[Path] = []
    seen: set[str] = set()
    for directory in dirs:
        try:
            entries = sorted(directory.iterdir())
        except OSError:
            continue
        for so in entries:
            if so.suffix != ".so" or not so.is_file():
                continue
            if not pattern.match(so.name):
                continue
            key = str(so.resolve() if so.exists() else so)
            if key in seen:
                continue
            seen.add(key)
            out.append(so)
    return out


def probe_input_method_plugin(module_key: str, dirs=None) -> dict:
    """实测 ``module_key`` 的输入法插件能不能被 Qt 加载（``QLibrary`` dlopen）。

    返回 ``{"module": str, "candidates": [str…], "loadable": str | None,
    "errors": {path: 错误文本}}``；``loadable`` 非 None = 至少一个候选加载成功，
    即运行期能拿到输入法上下文。探测会 dlopen 命中的文件（与 Qt 随后自己要做的
    事完全同类，失败不留残留；成功则与 Qt 复用同一份已映射库），但**不注册、
    不实例化、不改变 Qt 的插件选择**。调用方只在 fcitx 会话下用它写日志。

    先 :func:`prime_qt_runtime_libraries` 再实测：不预热会把依赖解析到系统 Qt 的
    同名库上，结果与 Qt 真正加载时不一致（假阴性）。
    """
    prime_qt_runtime_libraries()
    candidates = find_input_method_plugins(module_key, dirs)
    result: dict = {
        "module": module_key,
        "candidates": [str(p) for p in candidates],
        "loadable": None,
        "errors": {},
    }
    for path in candidates:
        try:
            lib = QLibrary(str(path))
            ok = bool(lib.load())
            if ok:
                result["loadable"] = str(path)
                return result
            result["errors"][str(path)] = (lib.errorString() or "unknown error").strip()
        except Exception as exc:  # noqa: BLE001 - 诊断路径：单候选异常不许中断探测
            result["errors"][str(path)] = f"{type(exc).__name__}: {exc}"
    return result


def warn_if_fcitx_plugin_unusable(module_key: str) -> None:
    """fcitx 会话下没有任何输入法插件能加载时告警（纯诊断，绝不影响启动）。

    只在模块键指向 fcitx 系（fcitx / fcitx5）时检查：ibus 等其它前端有自己的
    插件生态，不适用这条判据。告警里带上候选插件路径与 Qt 原始错误文本（就
    是那条 undefined symbol），让“中文打不进去”从现象直接看到根因；探测本身
    任何异常一律吞掉——诊断不许把启动带崩。

    调用时机 = `_setup_logging` 之后：成品从桌面启动时**没有控制台**，stderr 上的
    一行等于没写，能被用户和支持者看到的只有 `pet-<pid>.log` 滚动文件。
    """
    if module_key not in ("fcitx", "fcitx5"):
        return
    try:
        probe = probe_input_method_plugin(module_key)
        if probe["loadable"] is not None:
            return
        if not probe["candidates"]:
            logging.warning(
                "fcitx 会话下未找到任何名为 %s 的 Qt 输入法插件（已搜索：%s）："
                "Qt 将回退 compose 上下文，聊天/设置等所有输入框无法输入中文。"
                "修复：./petctl.sh setup-im；详见 "
                "docs/UBUNTU-I3-ENV-SETUP-TROUBLESHOOTING.md §2.6",
                module_key, ", ".join(str(d) for d in input_method_plugin_search_dirs()) or "(无候选目录)",
            )
            return
        detail = "; ".join(f"{path} -> {err}" for path, err in probe["errors"].items()) or "(无失败原因)"
        logging.warning(
            "fcitx 会话下输入法插件均加载失败（模块键 %s，Qt 回退 compose 上下文，"
            "聊天/设置等所有输入框无法输入中文）：%s——常见原因是插件按另一个 Qt "
            "版本的私有 ABI 编译（undefined symbol）。修复：./petctl.sh setup-im；"
            "详见 docs/UBUNTU-I3-ENV-SETUP-TROUBLESHOOTING.md §2.6",
            module_key, detail,
        )
    except Exception:  # noqa: BLE001 - 诊断路径，任何失败只留痕不拦截
        logging.debug("fcitx 输入法插件可用性探测失败（忽略）", exc_info=True)
