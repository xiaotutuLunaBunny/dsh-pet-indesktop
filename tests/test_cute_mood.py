# -*- coding: utf-8 -*-
"""心情与亲密度养成判据层的纯逻辑用例。

覆盖：亲密度累积/回落、心情分档、按心情换台词与待机、状态文件重启往返与写盘节流。
纯逻辑、不碰 Qt、不赌墙钟（时钟注入）。拓扑接线用例见 ``test_window_cute_extra.py``
与 ``test_sprite_cute_extra.py``。
"""
from __future__ import annotations

from pet import cute_mood as md


class Clock:
    def __init__(self, now: float = 100.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, dt: float) -> float:
        self.now += dt
        return self.now


def make_machine(**kw) -> tuple[md.MoodMachine, Clock]:
    clock = Clock()
    return md.MoodMachine(clock=clock, **kw), clock


# ------------------------------------------------------------------ 心情分档


def test_mood_for_thresholds() -> None:
    assert md.mood_for(md.THRESH_HAPPY) == md.MOOD_HAPPY
    assert md.mood_for(md.THRESH_HAPPY - 0.1) == md.MOOD_NORMAL
    assert md.mood_for(md.THRESH_SAD) == md.MOOD_NORMAL
    assert md.mood_for(md.THRESH_SAD - 0.1) == md.MOOD_SAD


def test_machine_mood_tracks_affinity() -> None:
    machine, _clock = make_machine(affinity=80.0)
    assert machine.mood == md.MOOD_HAPPY


# ------------------------------------------------------------------ 事件累积


def test_positive_event_raises_affinity() -> None:
    machine, _clock = make_machine(affinity=0.0)
    machine.note_event("feed_eat")
    assert machine.affinity == md.EVENT_SCORES["feed_eat"]


def test_negative_event_lowers_affinity_and_floors_at_zero() -> None:
    machine, _clock = make_machine(affinity=1.0)
    machine.note_event("throw_hard")
    assert machine.affinity == 0.0  # 不会为负


def test_affinity_caps_at_max() -> None:
    machine, _clock = make_machine(affinity=md.AFFINITY_MAX)
    machine.note_event("pat")
    assert machine.affinity == md.AFFINITY_MAX


def test_unknown_event_is_noop() -> None:
    machine, _clock = make_machine(affinity=10.0)
    machine.note_event("不存在的事件")
    assert machine.affinity == 10.0


# ------------------------------------------------------------------ 自然回落


def test_tick_decays_affinity() -> None:
    machine, _clock = make_machine(affinity=50.0)
    machine.tick(10.0)
    assert abs(machine.affinity - (50.0 - md.AFFINITY_DECAY_PER_S * 10.0)) < 1e-6


# ------------------------------------------------------------------ 换台词 / 换待机


def test_mood_lines_prefers_intimate_when_high_affinity() -> None:
    machine, _clock = make_machine(affinity=md.THRESH_HAPPY)
    fallback = ("普通抚摸台词",)
    assert machine.mood_lines_for("pat", fallback) == md.INTIMATE_LINES["pat"]


def test_mood_lines_falls_back_when_low_affinity() -> None:
    machine, _clock = make_machine(affinity=0.0)
    fallback = ("普通抚摸台词",)
    assert machine.mood_lines_for("pat", fallback) == fallback


def test_mood_lines_falls_back_for_uncovered_chain() -> None:
    machine, _clock = make_machine(affinity=md.THRESH_HAPPY)
    fallback = ("喂零食台词",)
    assert machine.mood_lines_for("feed", fallback) == fallback


def test_idle_clip_by_mood() -> None:
    happy, _clock = make_machine(affinity=80.0)
    assert happy.idle_clip({"轻快摇摆舞"}) == "轻快摇摆舞"
    sad, _clock2 = make_machine(affinity=0.0)
    assert sad.idle_clip({"工作状态-垂头叹气冒汗"}) == "工作状态-垂头叹气冒汗"


def test_idle_clip_none_without_material() -> None:
    machine, _clock = make_machine(affinity=80.0)
    assert machine.idle_clip({"无关动画"}) is None


# ------------------------------------------------------------------ 持久化往返


def test_to_from_dict_roundtrip() -> None:
    machine, _clock = make_machine(affinity=42.0)
    machine.note_event("pat")  # 影响 seeking 计数
    data = machine.to_dict()
    restored = md.MoodMachine.from_dict(data, clock=Clock())
    assert restored.affinity == machine.affinity


def test_save_load_file_roundtrip(tmp_path) -> None:
    path = tmp_path / "cute-mood-slot-0.json"
    machine, clock = make_machine(affinity=33.0)
    machine.save(path)
    assert path.exists()
    # 改一点再存（需越过节流）
    machine.note_event("feed_eat")
    clock.advance(md.SAVE_THROTTLE_S + 1.0)
    machine.save(path)
    reloaded = md.MoodMachine.load(path, clock=Clock())
    assert reloaded.affinity == machine.affinity


def test_save_throttles_within_window(tmp_path) -> None:
    path = tmp_path / "cute-mood-slot-1.json"
    machine, clock = make_machine(affinity=20.0)
    machine.save(path)  # 首次落盘（now=100 距 _last_save_at=0 超节流）
    before = path.read_text(encoding="utf-8")
    machine.note_event("feed_eat")  # 内存值变了
    clock.advance(1.0)  # 仍在节流窗口内
    assert machine.save(path) is True
    assert path.read_text(encoding="utf-8") == before  # 文件没被重写


def test_load_missing_file_returns_default(tmp_path) -> None:
    machine = md.MoodMachine.load(tmp_path / "nope.json", clock=Clock())
    assert machine.affinity == 0.0


def test_load_corrupt_file_degrades_to_default(tmp_path) -> None:
    path = tmp_path / "cute-mood-slot-2.json"
    path.write_text("{not valid json", encoding="utf-8")
    machine = md.MoodMachine.load(path, clock=Clock())
    assert machine.affinity == 0.0


def test_load_wrong_version_degrades_to_default(tmp_path) -> None:
    import json

    path = tmp_path / "cute-mood-slot-3.json"
    path.write_text(json.dumps({"version": 99, "affinity": 50.0}), encoding="utf-8")
    machine = md.MoodMachine.load(path, clock=Clock())
    assert machine.affinity == 0.0


# ------------------------------------------------------------------ 开关默认口径


def test_flag_defaults_match_the_config_defaults() -> None:
    from pet.config import Config

    initial = Config._initial_data()
    assert set(md.MOOD_FLAG_KEYS) == set(md.FLAG_DEFAULTS)
    for key in md.MOOD_FLAG_KEYS:
        assert key in initial, f"{key} 没进 Config._initial_data"
        assert bool(initial[key]) is md.FLAG_DEFAULTS[key], key


def test_flag_on_falls_back_to_declared_default() -> None:
    class Boom:
        def get(self, key, default):
            raise RuntimeError("broken config")

    assert md.flag_on({}, "cute_mood_enabled") is True
    assert md.flag_on(Boom(), "cute_mood_enabled") is True
    assert md.flag_on({"cute_mood_enabled": False}, "cute_mood_enabled") is False
