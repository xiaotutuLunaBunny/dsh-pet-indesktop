# -*- coding: utf-8 -*-
"""复杂互动增补的 overlay/sprite 世界接线用例（摸头 / 视线 / 抛掷 / 喂食 / 心情）。

判据本身在各 ``pet/cute_*.py``（已由对应 ``test_cute_*.py`` 锁死），本文件只验
**接线层**：事件怎么喂、出演/台词/通知落到哪、开关热读、缺素材只降级不打断既有反馈，
以及与 legacy 窗口版（``test_window_cute_extra.py``）必须一致的同源语义。

纪律（AGENTS.md 时序测试）：时钟全部注入、tick 同步直调，不启真实定时器、不 sleep。
sprite 用最小桩；几何 / 素材名 / 状态路径 / 跟班通知都经注入回调取（offscreen 可测）。
"""
from __future__ import annotations

import json
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pet import cute_head_pat, cute_mood  # noqa: E402
from pet.pet_sprite import INTERACTION_NORMAL, INTERACTION_THROWN  # noqa: E402
from pet.sprite_cute_extra import SpriteCuteExtraWorld  # noqa: E402

HEAD_BOX = (0, 0, 100, 50)  # scale=1 时点 (20,20) 命中头部、点 (200,200) 落在身体
KNOWN = ("点击回应-挠痒咯咯笑", "吃早餐", "大口吃零食", "三球抛接", "被吓一跳")


class FakeConfig:
    def __init__(self, **values):
        self.values = dict(values)

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = float(start)

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += float(seconds)
        return self.now


class FakeLibrary:
    def __init__(self, names):
        self._names = set(names)

    def names(self):
        return sorted(self._names)


class StubSprite:
    def __init__(self, names=KNOWN):
        self.library = FakeLibrary(names)
        self.interaction_state = INTERACTION_NORMAL
        self.dragging = False
        self.scale = 1.0
        self.is_main = True
        self.gaze_offset = 0.0


class Harness:
    """世界 + 录制面（play/say/notify）+ 假钟 + 注入的几何/素材/状态面。"""

    def __init__(self, tmp_path=None, *, busy=False, **config):
        self.cfg = FakeConfig(**config)
        self.clock = FakeClock()
        self.plays: list = []
        self.says: list = []
        self.notices: list = []
        self.cursor_x = 0.0
        self.center_x = 0.0
        self._busy = busy
        self._state_path = str(tmp_path / "mood.json") if tmp_path is not None else None
        self.world = SpriteCuteExtraWorld(
            self.cfg, clock=self.clock,
            play=self._play, say=self._say,
            busy=lambda sprite: bool(self._busy),
            known_names=lambda sprite: set(sprite.library.names()),
            head_box=lambda sprite: HEAD_BOX,
            scale_of=lambda sprite: float(sprite.scale),
            cursor_x=lambda: float(self.cursor_x),
            pet_center_x=lambda sprite: float(self.center_x),
            state_path=lambda sprite: self._state_path,
            notify=lambda event: self.notices.append(event),
        )
        self.sprite = StubSprite()

    def _play(self, sprite, clip):
        self.plays.append((sprite, clip))

    def _say(self, sprite, text):
        self.says.append((sprite, text))

    def click_head(self, sprite=None):
        return self.world.on_sprite_clicked(
            self.sprite if sprite is None else sprite, 20.0, 20.0)

    def click_body(self, sprite=None):
        return self.world.on_sprite_clicked(
            self.sprite if sprite is None else sprite, 200.0, 200.0)


# ------------------------------------------------------------------ 摸头


def test_head_click_appends_reaction_but_never_consumes(tmp_path):
    h = Harness(tmp_path, cute_head_pat_enabled=True)
    consumed = h.click_head()
    assert consumed is False  # 普通点击反馈一个字都不改
    assert h.plays == [(h.sprite, "点击回应-挠痒咯咯笑")]
    assert h.says and h.says[0][1] in cute_head_pat.HEAD_PAT_LINES
    assert "pat" in h.notices  # 通知跟班


def test_head_switch_off_records_nothing(tmp_path):
    h = Harness(tmp_path, cute_head_pat_enabled=False)
    assert h.click_head() is False
    assert h.plays == [] and h.says == [] and h.notices == []


def test_body_click_is_not_a_head_pat(tmp_path):
    h = Harness(tmp_path, cute_head_pat_enabled=True)
    assert h.click_body() is False
    assert h.plays == [] and h.says == []


def test_head_pat_yields_while_busy(tmp_path):
    h = Harness(tmp_path, busy=True, cute_head_pat_enabled=True)
    assert h.click_head() is False
    assert h.plays == [] and h.says == []


def test_head_pat_without_material_only_says(tmp_path):
    h = Harness(tmp_path, cute_head_pat_enabled=True)
    h.sprite = StubSprite(names=("待机",))
    assert h.click_head() is False
    assert h.plays == []  # 没有素材绝不硬绑
    assert h.says and h.says[0][1] in cute_head_pat.HEAD_PAT_LINES


# ------------------------------------------------------------------ 开关热读闭环


def test_switch_off_mid_flight_stops_the_world_reading_it(tmp_path):
    """「菜单取消勾选 → 世界热读不到该键」：写 config 即当场生效，无需重建世界。"""
    h = Harness(tmp_path, cute_head_pat_enabled=True)
    assert h.click_head() is False and h.says
    h.says.clear()
    h.cfg.set("cute_head_pat_enabled", False)  # 模拟取消勾选
    assert h.click_head() is False
    assert h.says == []  # 世界下一击就热读到关，不再出演


# ------------------------------------------------------------------ 抛掷反应


def _launch_throw(h):
    """把 sprite 送进抛掷态并推进一帧：起飞 → 建反应 + 通知跟班惊逃。"""
    h.sprite.interaction_state = INTERACTION_THROWN
    h.world.tick([h.sprite], 0.0)
    assert "throw" in h.notices


def test_throw_then_bounce_then_land_scared(tmp_path):
    h = Harness(tmp_path, cute_flick_react_enabled=True)
    _launch_throw(h)
    h.world.on_physics_bounce(h.sprite, 600.0)  # 高速碰壁
    assert h.says  # 吐槽台词
    h.says.clear()
    h.sprite.interaction_state = INTERACTION_NORMAL  # 落地静止
    h.world.tick([h.sprite], 0.0)
    assert h.plays and h.plays[-1][1] in ("被吓一跳", "打瞌睡被惊醒", "三球抛接", "用鲸鱼尾巴拍打地面")


def test_slow_bounce_makes_no_line(tmp_path):
    h = Harness(tmp_path, cute_flick_react_enabled=True)
    _launch_throw(h)
    before = len(h.says)
    h.world.on_physics_bounce(h.sprite, 50.0)  # 低于阈值
    assert len(h.says) == before


def test_flick_switch_off_drops_bookkeeping(tmp_path):
    h = Harness(tmp_path, cute_flick_react_enabled=False)
    h.sprite.interaction_state = INTERACTION_THROWN
    h.world.tick([h.sprite], 0.0)
    assert h.notices == []
    h.world.on_physics_bounce(h.sprite, 600.0)
    assert h.says == []


# ------------------------------------------------------------------ 喂食


def test_feed_plays_says_and_notifies_eating(tmp_path):
    h = Harness(tmp_path, cute_feed_enabled=True, cute_mood_enabled=True)
    h.world.feed("零食", h.sprite)
    assert h.plays and h.plays[-1] == (h.sprite, "大口吃零食")
    assert h.says
    assert "eating" in h.notices
    # 心情记账：吃下了 → 亲密度上升
    m = h.world._mood.get(h.sprite)
    assert m is not None and m.affinity > 0.0


def test_feed_switch_off_is_noop(tmp_path):
    h = Harness(tmp_path, cute_feed_enabled=False)
    h.world.feed("零食", h.sprite)
    assert h.plays == [] and h.says == [] and h.notices == []


def test_feed_busy_is_noop(tmp_path):
    h = Harness(tmp_path, busy=True, cute_feed_enabled=True)
    h.world.feed("零食", h.sprite)
    assert h.plays == [] and h.says == []


def test_refuse_when_full_has_no_notify(tmp_path):
    h = Harness(tmp_path, cute_feed_enabled=True)
    # 先把饱食度顶满：连续喂到拒绝
    for _ in range(10):
        h.world.feed("正餐", h.sprite)
    h.plays.clear(); h.says.clear(); h.notices.clear()
    h.world.feed("正餐", h.sprite)
    assert "eating" not in h.notices  # 拒绝不通知跟班偷吃


# ------------------------------------------------------------------ 心情覆盖台词


def test_high_affinity_switches_head_pat_to_intimate_lines(tmp_path):
    path = tmp_path / "mood.json"
    path.write_text(json.dumps({"version": 1, "affinity": 80.0, "seeking_count": 0}),
                    encoding="utf-8")
    h = Harness(tmp_path, cute_head_pat_enabled=True, cute_mood_enabled=True)
    assert h.click_head() is False
    assert h.says and h.says[0][1] in cute_mood.INTIMATE_LINES["head_pat"]


# ------------------------------------------------------------------ 视线跟随


def test_gaze_sets_primary_offset_when_enabled(tmp_path):
    from pet import cute_gaze as gz

    h = Harness(tmp_path, cute_gaze_follow_enabled=True)
    h.center_x = 0.0
    h.cursor_x = 500.0
    h.world.tick([h.sprite], 0.0)  # 建立 last_tick 基线
    h.clock.advance(gz.IDLE_ACTIVATE_S + 1.0)
    h.world.tick([h.sprite], 0.0)
    assert h.sprite.gaze_offset != 0.0


def test_gaze_off_resets_and_never_offsets(tmp_path):
    from pet import cute_gaze as gz

    h = Harness(tmp_path, cute_gaze_follow_enabled=False)
    h.cursor_x = 500.0
    h.world.tick([h.sprite], 0.0)
    h.clock.advance(gz.IDLE_ACTIVATE_S + 1.0)
    h.world.tick([h.sprite], 0.0)
    assert h.sprite.gaze_offset == 0.0


# ------------------------------------------------------------------ 生命周期


def test_forget_drops_every_table_for_that_sprite(tmp_path):
    h = Harness(tmp_path, cute_flick_react_enabled=True, cute_feed_enabled=True)
    _launch_throw(h)
    h.world.feed("零食", h.sprite)
    h.world.forget(h.sprite)
    assert h.world._flick == {} and h.world._hunger == {}


def test_hidden_world_freezes_progress(tmp_path):
    h = Harness(tmp_path, cute_flick_react_enabled=True)
    h.world.pause()
    h.sprite.interaction_state = INTERACTION_THROWN
    h.world.tick([h.sprite], 0.0)
    assert h.notices == []  # 隐藏期间不推进、不通知
    h.world.resume()


def test_shutdown_forces_mood_persist(tmp_path):
    h = Harness(tmp_path, cute_feed_enabled=True, cute_mood_enabled=True)
    h.world.feed("零食", h.sprite)
    m = h.world._mood[h.sprite]
    m._last_save_at = h.clock()  # 卡住节流，验证 shutdown 强制绕开
    h.world.shutdown()
    reloaded = cute_mood.MoodMachine.load(h._state_path)
    assert reloaded.affinity == m.affinity
