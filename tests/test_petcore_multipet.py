from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication

from petcore import paths
from petcore.config import Config
from petcore.contracts.content import CharacterSpec
from petcore.ui.pet_manager import PetManager


class FakeHost:
    def __init__(self, characters):
        self._characters = characters
        self.pets = None

    def characters(self):
        return list(self._characters)

    def character_for(self, character_id):
        for character in self._characters:
            if character.id == character_id:
                return character
        return self._characters[0]

    def build_menu(self, parent=None):
        return None

    def open_settings(self, initial_page=None):
        return None

    def reload_mods(self):
        return None

    def open_data_dir(self):
        return None

    def quit_app(self):
        return None


def fallback() -> CharacterSpec:
    return CharacterSpec(id="fallback", name="Fallback", root=Path("."), media_kind="none", animations=())


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_spawn_restore_and_close(app, tmp_path: Path) -> None:
    config = Config(tmp_path)
    config.set("character", "fallback")
    host = FakeHost([fallback()])
    manager = PetManager(host, tmp_path, config)
    host.pets = manager
    try:
        primary = manager.create_primary(fallback())
        assert primary.slot == 0
        assert manager.active_slots() == [0]
        child = manager.spawn()
        assert child is not None
        assert child.slot == 1
        assert manager.active_slots() == [0, 1]
        assert paths.pet_config_path(tmp_path, 1).exists()
        assert child.config.get("character") == "fallback"
        assert config.get("active_pets") == [0, 1]
        assert manager.close_slot(1) is True
        assert manager.active_slots() == [0]
        assert config.get("active_pets") == [0]
    finally:
        manager.shutdown()


def test_spawn_stops_at_limit(app, tmp_path: Path, monkeypatch) -> None:
    """上限是一个常量（99）；这里把它压到 4 来验边界，不真的开 99 个窗口。"""
    from petcore.ui import pet_manager as pet_manager_mod

    monkeypatch.setattr(pet_manager_mod, "MAX_PETS", 4)
    config = Config(tmp_path)
    config.set("active_pets", [0])
    host = FakeHost([fallback()])
    manager = PetManager(host, tmp_path, config)
    host.pets = manager
    try:
        manager.create_primary(fallback())
        for _ in range(10):
            manager.spawn()
        assert manager.active_slots() == [0, 1, 2, 3]
        assert manager.spawn() is None
    finally:
        manager.shutdown()


def test_active_pets_normalization_uses_the_same_cap(tmp_path: Path) -> None:
    """配置归一化与管理器同一口径：slot 98 保留、99 起丢弃（不许各写一个 16）。"""
    from petcore.config import MAX_PETS

    config = Config(tmp_path)
    config.set("active_pets", [0, 55, 98, 99, 128, -1])
    assert config.get("active_pets") == [0, 55, 98]
    assert MAX_PETS == 99


def test_seed_config_inherits_and_overrides_size(app, tmp_path: Path) -> None:
    config = Config(tmp_path)
    config.set("spawn_inherit_size", False)
    config.set("spawn_scale", 1.25)
    host = FakeHost([fallback()])
    manager = PetManager(host, tmp_path, config)
    host.pets = manager
    try:
        manager.create_primary(fallback())
        child = manager.spawn()
        assert child is not None
        assert child.config.get("scale") == pytest.approx(1.25)
        assert child.config.get("character") == "shenshen"
    finally:
        manager.shutdown()


def test_restore_reads_active_pets(app, tmp_path: Path) -> None:
    config = Config(tmp_path)
    config.set("active_pets", [0, 1])
    host = FakeHost([fallback()])
    manager = PetManager(host, tmp_path, config)
    host.pets = manager
    try:
        manager.create_primary(fallback())
        manager.seed_config(1)
        manager.restore()
        assert manager.active_slots() == [0, 1]
    finally:
        manager.shutdown()


def test_collision_pair_separates_two_pets(app, tmp_path: Path) -> None:
    config = Config(tmp_path)
    host = FakeHost([fallback()])
    manager = PetManager(host, tmp_path, config)
    host.pets = manager
    try:
        primary = manager.create_primary(fallback())
        child = manager.spawn()
        assert child is not None
        child.move(primary.x() + 10, primary.y())
        before = (primary.x(), child.x())
        manager._collide_pair(primary, child)
        assert (primary.x(), child.x()) != before
    finally:
        manager.shutdown()


def test_collision_timer_only_runs_with_two_pets(app, tmp_path: Path) -> None:
    config = Config(tmp_path)
    config.set("character", "fallback")
    host = FakeHost([fallback()])
    manager = PetManager(host, tmp_path, config)
    host.pets = manager
    try:
        manager.create_primary(fallback())
        assert not manager._collision_timer.isActive(), "单宠不该常驻 62.5Hz 碰撞表"
        assert manager.spawn() is not None
        assert manager._collision_timer.isActive()
        assert manager.close_slot(1) is True
        assert not manager._collision_timer.isActive()
    finally:
        manager.shutdown()


def test_edge_probe_is_shared_with_spawned_pets(app, tmp_path: Path) -> None:
    """生小肥鱼要继承主宠的边缘探头；旧子宠档案里的独立旧值以主宠为准。"""
    config = Config(tmp_path)
    config.set("character", "fallback")
    config.set("edge_probe_enabled", True)
    stale = Config(
        tmp_path,
        {"character": "fallback", "edge_probe_enabled": False},
        filename=paths.pet_config_path(tmp_path, 1).name,
    )
    stale.save()
    host = FakeHost([fallback()])
    manager = PetManager(host, tmp_path, config)
    host.pets = manager
    try:
        primary = manager.create_primary(fallback())
        child = manager.spawn()
        assert child is not None
        assert primary._edge_probe.enabled is True
        assert child.config.get("edge_probe_enabled") is True
        assert child._edge_probe.enabled is True
        # 在任意一只宠上切换开关，主宠和子宠一起变。
        primary.toggle_edge_probe()
        assert primary._edge_probe.enabled is False
        assert child._edge_probe.enabled is False
        assert child.config.get("edge_probe_enabled") is False
        child.toggle_edge_probe()
        assert primary._edge_probe.enabled is True
        assert child._edge_probe.enabled is True
        assert config.get("edge_probe_enabled") is True
    finally:
        manager.shutdown()


def test_edge_probe_works_on_each_screen(app, tmp_path: Path, monkeypatch) -> None:
    """两块屏各自的外缘都要能探头：宠物身体在哪块屏，就以哪块屏为边界。"""
    import time

    from petcore.platform import screens as screen_mod
    from petcore.platform.screens import ScreenInfo, ScreenLayout

    layout = ScreenLayout(
        (
            ScreenInfo("HDMI-0", 0, 0, 1920, 1080),
            ScreenInfo("DP-4", 1920, 0, 2560, 1600),
        ),
        primary="DP-4",
    )
    monkeypatch.setattr(screen_mod, "snapshot_from_qt", lambda app=None: layout)
    config = Config(tmp_path)
    config.set("character", "fallback")
    config.set("edge_probe_enabled", True)
    host = FakeHost([fallback()])
    manager = PetManager(host, tmp_path, config)
    host.pets = manager
    try:
        manager.create_primary(fallback())
        child = manager.spawn()
        assert child is not None
        child._layout = layout
        bx, by, bw, bh = child.body_local_rect()

        def wait_probe(expected):
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                app.processEvents()
                time.sleep(0.01)
                if child.probe_active and expected(child.probe_angle()):
                    break

        # 第二块屏（HDMI-0，副屏）左外缘
        child.move(-bx, 300 - by)
        child._edge_probe.on_release(True)
        wait_probe(lambda angle: angle > 40.0)
        assert child.probe_active is True
        assert child.probe_angle() > 40.0

        # 主屏（DP-4）右外缘
        child._edge_probe.cancel("test", restore=False)
        child.move(4480 - bx - bw, 400 - by)
        child._edge_probe.on_release(True)
        wait_probe(lambda angle: angle < -40.0)
        assert child.probe_active is True
        assert child.probe_angle() < -40.0
    finally:
        manager.shutdown()
