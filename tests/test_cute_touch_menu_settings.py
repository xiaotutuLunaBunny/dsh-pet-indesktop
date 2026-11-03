# -*- coding: utf-8 -*-
"""可爱互动（抚摸 / 双击 / 犯困）的菜单与设置页入口回归。

三开关的**判定**已由 ``tests/test_cute_touch.py`` / ``test_pet_cute_touch_window.py``
/ ``test_sprite_cute_touch.py`` / ``test_overlay_cute_touch.py`` 覆盖；本文件只管
用户够不够得着它们：菜单项在两个宿主（legacy 的 ``PetWindow``、overlay 的
``SpriteMenuFacade``）都写得出配置、设置页三行存得回盘，开关才不是死开关。
overlay 侧「菜单勾一下 → 世界热读到」那条端到端在
``tests/test_sprite_menu_parity.py`` 的逐项点击路由里钉。

纪律：``QT_QPA_PLATFORM=offscreen``；菜单从 ``populate_context_menu`` 这个真实装配面
走，设置页从真实 ``ModernSettingsDialog`` + 真实 ``Config`` 走。
"""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from pet.menu_layout import load_default_menu_layout, resolve_menu_layout

CUTE_LABELS = ("来回抚摸", "双击惊喜", "犯困小憩")
CUTE_ROW_KEYS = ("cute_pat", "cute_double_tap", "cute_sleepy")
CUTE_CONFIG_KEYS = ("cute_pat_enabled", "cute_double_tap_enabled", "cute_sleepy_enabled")
CUTE_SETTERS = (
    "set_cute_pat_enabled",
    "set_cute_double_tap_enabled",
    "set_cute_sleepy_enabled",
)


def _app():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])


def _find(container, label: str):
    for action in container.actions():
        if action.text() == label:
            return action
        submenu = action.menu()
        if submenu is not None:
            found = _find(submenu, label)
            if found is not None:
                return found
    return None


class _FakePet:
    """只长菜单需要的面：三开关的记录桩 + 其余属性一律回空实现。

    ``allow_setters=False`` 时连 ``__getattr__`` 也拒绝这三个名字——普通宿主上
    「没有写回面」就是 ``AttributeError``， fake 不能把它洗成万能 lambda，
    否则「宿主缺能力时整组退场」这条判据永远测不到。
    """

    def __init__(self, values=None, *, allow_setters=True):
        self.cfg = type("_Cfg", (), {"get": lambda self, key, default=None:
                                    dict(values or {}).get(key, default)})()
        self.calls: list[tuple[str, bool]] = []
        self._allow_setters = allow_setters
        # 其余菜单项在装配时会摸这些标量面（同 tests/test_menu_layout.py 的 FakePet）；
        # __getattr__ 只能回 callable，回不了数值。
        self.idles = ["待机"]
        self.turns = self.moves = self.clicks = self.acts = []
        self.playback_speed = self.scale = 1.0
        self.drag_physics = self.no_move = self.mouse_through = False
        if allow_setters:
            for name in CUTE_SETTERS:
                setattr(self, name, self._make_recorder(name))

    def _make_recorder(self, name):
        def _setter(on):
            self.calls.append((name, bool(on)))

        return _setter

    def icon_pixmap(self, size=64):
        from PySide6.QtGui import QPixmap

        pixmap = QPixmap(size, size)
        pixmap.fill()
        return pixmap

    def __getattr__(self, name):
        if name in CUTE_SETTERS and not self.__dict__.get("_allow_setters", True):
            raise AttributeError(name)
        if name.startswith("_") or name in {"cfg", "calls"}:
            raise AttributeError(name)
        return lambda *args, **kwargs: None


def _render_menu(pet):
    from PySide6.QtWidgets import QMenu

    from pet.context_menu import populate_context_menu

    menu = QMenu()
    populate_context_menu(menu, pet)
    return menu


# ------------------------------------------------------------------ 菜单面
def test_cute_touch_is_registered_as_a_single_submenu_id():
    """子菜单挂**一个** id：老布局里凭空多出三个 id 不会成活（同 quiet_mode 口径）。"""
    from pet.context_menus.registry import ACTION_LABELS, MENU_ACTIONS

    assert "cute_touch" in MENU_ACTIONS.ids
    assert ACTION_LABELS["cute_touch"] == "可爱互动"

    layout = load_default_menu_layout()
    pet_controls = next(n for n in layout["nodes"] if n.get("id") == "pet_controls")
    children = [child["id"] for child in pet_controls["children"]]
    assert children[-1] == "cute_touch"
    assert children.count("cute_touch") == 1


def test_default_layout_keeps_cute_touch_inside_pet_controls():
    from pet.context_menus.registry import MENU_ACTIONS

    registered = MENU_ACTIONS.ids
    result = resolve_menu_layout(
        None, registered_actions=registered, available_actions=registered
    )
    pet_controls = next(n for n in result.nodes if n["id"] == "pet_controls")
    assert "cute_touch" in [child["id"] for child in pet_controls["children"]]


def test_menu_renders_three_checkable_switches():
    _app()
    pet = _FakePet({"cute_pat_enabled": True, "cute_double_tap_enabled": True,
                    "cute_sleepy_enabled": False})
    menu = _render_menu(pet)

    host = _find(menu, "可爱互动")
    assert host is not None and host.menu() is not None
    inner = host.menu()
    assert [a.text() for a in inner.actions()] == list(CUTE_LABELS)

    for label, key in zip(CUTE_LABELS, CUTE_CONFIG_KEYS):
        action = _find(inner, label)
        assert action.isCheckable() is True
        assert action.isChecked() is bool(pet.cfg.get(key))

    _find(inner, "犯困小憩").setChecked(True)
    assert pet.calls == [("set_cute_sleepy_enabled", True)]
    pet.calls.clear()
    _find(inner, "来回抚摸").setChecked(False)
    assert pet.calls == [("set_cute_pat_enabled", False)]


def test_menu_withholds_the_group_when_the_host_cannot_write_it():
    """宿主没有写回面 = 能力不可用：整组不出现，不摆三个点了没反应的活开关。"""
    _app()
    pet = _FakePet(allow_setters=False)
    menu = _render_menu(pet)
    assert _find(menu, "可爱互动") is None


# ------------------------------------------------------------------ 两种宿主
def test_both_hosts_expose_the_three_setters():
    """legacy 窗口与 overlay facade 都有的面——菜单项在两个拓扑才都点得动。"""
    from pet import window_optional_services as window_services
    from pet.sprite_menu_facade import SpriteMenuFacade

    for name in CUTE_SETTERS:
        assert callable(getattr(window_services.WindowFeatureGateMixin, name))
        assert callable(getattr(SpriteMenuFacade, name)), name


# ------------------------------------------------------------------ 设置页
@pytest.fixture()
def dialog(tmp_path, monkeypatch):
    _app()
    from pet import modern_settings_dialog as settings_mod
    from pet.config import Config
    from pet.modern_settings_dialog import ModernSettingsDialog

    monkeypatch.setattr(settings_mod.autostart_mod, "is_enabled", lambda: False)
    box = ModernSettingsDialog(Config(base=tmp_path), include_ai=False)
    yield box
    box.deleteLater()
    box.setParent(None)


def _row(dialog, key):
    from pet.settings_widgets import SettingRow

    row = dialog.findChild(SettingRow, f"settingRow_{key}")
    assert row is not None, f"设置页缺 settingRow_{key}"
    return row


def test_settings_page_has_three_cute_rows_in_interaction_domain(dialog):
    labels = [dialog.sidebar.item(i).text() for i in range(dialog.sidebar.count())]
    assert "互动" in labels
    for key, title in zip(CUTE_ROW_KEYS, CUTE_LABELS):
        row = _row(dialog, key)
        assert row.label.text() == title
        assert row.control.isChecked() is True, f"{title} 默认应跟随出厂默认（开）"


def test_settings_switches_write_back_on_save_and_round_trip(dialog, tmp_path):
    from pet.config import Config

    for key in CUTE_ROW_KEYS:
        _row(dialog, key).control.setChecked(False)
    dialog.save_exit_button.click()

    disk = Config(base=tmp_path)
    for key in CUTE_CONFIG_KEYS:
        assert disk.get(key) is False, key


def test_cute_rows_take_part_in_the_default_marks(dialog):
    """三个开关与 ``Config`` 出厂默认可比 → 进「已修改」标记与单项重置覆盖面。"""
    from pet import settings_default_marks

    registered = {
        row.objectName()[len("settingRow_"):] for row, _c, _d in dialog._default_mark_rows
    }
    for key in CUTE_ROW_KEYS:
        assert key in registered, f"{key} 应有可比默认值"

    row = _row(dialog, "cute_sleepy")
    assert row.modified_mark.isHidden() is True, "默认态不该有标记"
    row.control.setChecked(False)
    settings_default_marks.refresh(dialog)
    assert row.modified_mark.isHidden() is False
    assert "默认：开" in row.hint_label.text()
    row.default_reset_button.click()
    assert row.control.isChecked() is True


def test_cute_rows_are_searchable(dialog):
    """三行都在「互动 · 点击与音效」标签页里，搜口语词必须把它们捞进候选。"""
    app = _app()
    for query, key in zip(("抚摸", "双击", "犯困"), CUTE_ROW_KEYS):
        dialog.search_edit.setText(query)
        app.processEvents()
        assert _row(dialog, key) in dialog._search_matches, query
        dialog.search_edit.setText("")
        app.processEvents()
