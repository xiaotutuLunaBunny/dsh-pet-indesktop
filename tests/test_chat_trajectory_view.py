# -*- coding: utf-8 -*-
"""ChatWindow「轨迹」标签页视图测试（offscreen，真实事件循环）。

钉住「对话 / 轨迹」切换契约：
- 切到轨迹 → ``trajectory_view`` 可见、composer / scroll 隐藏；切回反之；
- 子标签（时长 / 轮次 / 调用 / 子调用）切换会更新 mode 与步骤列表；
- 搜索框按文本过滤步骤；
- 会话切换（``select_session`` / ``new_session``）时轨迹数据随 ``self.session`` 重建；
- 详情面板字段（来源 / 状态 / 时长）与选中步骤一致。

采用可见性切换（非 QStackedWidget），故断言落在 ``isVisible`` 而非堆栈索引。
"""
from __future__ import annotations

import time

from PySide6.QtWidgets import QApplication

from pet.chat.trajectory import build_trajectory, format_duration
from pet.chat.trajectory_widgets import rows_for_mode


def _app():
    return QApplication.instance() or QApplication([])


def _pump(app, seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def _seed(tmp_path, sessions_spec):
    """在临时 store 里造若干带时间戳的会话，返回 (cfg, [session, ...])。"""
    from pet.chat.models import ChatMessage
    from pet.chat.session_store import SessionStore
    from pet.config import Config

    cfg = Config(tmp_path)
    store = SessionStore(cfg.dir)
    created = []
    for spec in sessions_spec:
        title, msgs = spec["title"], spec["msgs"]
        session = store.create("shenshen", "openai-main", "sys")
        session.custom_title = title
        for role, content, created_at, extra in msgs:
            session.messages.append(ChatMessage(role, content, created_at, **extra))
        store.save(session)
        created.append(session)
    return cfg, created


_TWO_TURN = [{
    "title": "A",
    "msgs": [
        ("user", "查天气", "2026-11-07T10:00:00+08:00", {}),
        ("assistant", "晴", "2026-11-07T10:00:02+08:00",
         {"activity": ["🔍 搜索：天气", "📄 抓取：页面"], "reasoning": "先想查哪座城"}),
        ("user", "再查空气质量", "2026-11-07T10:01:00+08:00", {}),
        ("assistant", "优", "2026-11-07T10:01:05+08:00",
         {"activity": ["🔍 搜索：空气质量"]}),
    ],
}]

_ONE_TURN = [{
    "title": "B",
    "msgs": [
        ("user", "你好呀", "2026-11-07T11:00:00+08:00", {}),
        ("assistant", "早", "2026-11-07T11:00:01+08:00", {}),
    ],
}]


def _window(tmp_path, spec=_TWO_TURN):
    from pet.chat.widgets import ChatWindow

    cfg, sessions = _seed(tmp_path, spec)
    win = ChatWindow(cfg, "shenshen")
    win.select_session(sessions[0].session_id)
    return win, sessions[0]


# ---------------------------------------------------------------- 切换


def test_switch_to_trajectory_shows_view_and_hides_composer(tmp_path):
    app = _app()
    win, session = _window(tmp_path)
    try:
        win.resize(1000, 720)
        win.show()
        _pump(app, 0.2)
        assert win._current_view == "对话"
        assert win.scroll.isVisible() and win.composer_card.isVisible()
        # 懒构建：未进入轨迹页前不构造 TrajectoryView
        assert win.trajectory_view is None

        win._switch_view("轨迹")
        _pump(app, 0.1)
        assert win._current_view == "轨迹"
        assert win.trajectory_view.isVisible()
        assert not win.composer_card.isVisible()
        assert not win.scroll.isVisible()
        # 数据跟随当前会话
        expected = build_trajectory(session)
        assert win.trajectory_view.data.call_count == expected.call_count
        assert win.trajectory_view.data.sub_call_count == expected.sub_call_count
    finally:
        win.close()


def test_switch_back_restores_conversation(tmp_path):
    app = _app()
    win, _session = _window(tmp_path)
    try:
        win.resize(1000, 720)
        win.show()
        _pump(app, 0.2)
        win._switch_view("轨迹")
        _pump(app, 0.1)
        win._switch_view("对话")
        _pump(app, 0.1)
        assert win._current_view == "对话"
        assert win.scroll.isVisible() and win.composer_card.isVisible()
        assert not win.trajectory_view.isVisible()
    finally:
        win.close()


def test_view_tab_buttons_reflect_current_view(tmp_path):
    app = _app()
    win, _session = _window(tmp_path)
    try:
        win.show()
        _pump(app, 0.1)
        win.view_tab_buttons["轨迹"].click()
        assert win._current_view == "轨迹"
        assert win.view_tab_buttons["轨迹"].isChecked()
        assert not win.view_tab_buttons["对话"].isChecked()
    finally:
        win.close()


# ---------------------------------------------------------------- 子标签 / 搜索


def test_sub_tab_switch_changes_mode_and_rows(tmp_path):
    app = _app()
    win, _session = _window(tmp_path)
    try:
        win.show()
        _pump(app, 0.1)
        win._switch_view("轨迹")
        view = win.trajectory_view

        view.sub_tab_buttons["子调用"].click()
        assert view.mode == "子调用"
        rows = view.step_list._rows
        assert rows and all(step.kind == "sub" for step in rows)
        assert len(rows) == view.data.sub_call_count

        view.sub_tab_buttons["调用"].click()
        assert view.mode == "调用"
        assert all(step.kind == "call" for step in view.step_list._rows)

        view.sub_tab_buttons["时长"].click()
        assert view.mode == "时长"
    finally:
        win.close()


def test_search_filters_steps(tmp_path):
    app = _app()
    win, _session = _window(tmp_path)
    try:
        win.show()
        _pump(app, 0.1)
        win._switch_view("轨迹")
        view = win.trajectory_view
        view.set_mode("时长")
        view.search.setText("空气")
        rows = view.step_list._rows
        assert rows, "有匹配内容时不应为空"
        assert all("空气" in (step.raw + step.preview) for step in rows)
        view.search.setText("绝不存在的关键字zzz")
        assert view.step_list._rows == []
    finally:
        win.close()


# ---------------------------------------------------------------- 会话跟随


def test_trajectory_follows_selected_session(tmp_path):
    app = _app()
    from pet.chat.widgets import ChatWindow

    cfg, sessions = _seed(tmp_path, _TWO_TURN + _ONE_TURN)
    win = ChatWindow(cfg, "shenshen")
    try:
        win.show()
        _pump(app, 0.1)
        win._switch_view("轨迹")
        win.select_session(sessions[0].session_id)
        _pump(app, 0.1)
        first_calls = win.trajectory_view.data.call_count
        assert win.trajectory_view._session is win.session

        win.select_session(sessions[1].session_id)
        _pump(app, 0.1)
        assert win._current_view == "轨迹"
        assert win.trajectory_view._session is win.session
        assert win.trajectory_view.data.call_count == 1
        assert win.trajectory_view.data.call_count != first_calls
    finally:
        win.close()


def test_new_session_on_trajectory_rebuilds_empty(tmp_path):
    app = _app()
    win, _session = _window(tmp_path)
    try:
        win.show()
        _pump(app, 0.1)
        win._switch_view("轨迹")
        assert win.trajectory_view.data.turns
        win.new_session()
        _pump(app, 0.1)
        assert win._current_view == "轨迹"
        assert win.trajectory_view.data.empty is True
        assert win.trajectory_view.step_list._rows == []
    finally:
        win.close()


# ---------------------------------------------------------------- 详情面板


def test_detail_inspector_fields_match_selected_step(tmp_path):
    app = _app()
    win, _session = _window(tmp_path)
    try:
        win.show()
        _pump(app, 0.1)
        win._switch_view("轨迹")
        view = win.trajectory_view
        view.set_mode("时长")
        rows = rows_for_mode(view.data, "时长")
        idx = next(
            i for i, step in enumerate(rows)
            if step.kind == "call" and step.duration_s is not None
        )
        view.step_list.setCurrentRow(idx)
        step = view.step_list.current_step()
        inspector = view.inspector
        assert inspector.field_source.text() == step.source
        assert inspector.field_status.text() == "已完成"
        assert inspector.field_duration.text() == format_duration(step.duration_s)
        assert inspector.overview_preview.text() == (step.raw or "—")
    finally:
        win.close()


def test_clicking_timeline_selects_matching_turn(tmp_path):
    app = _app()
    win, _session = _window(tmp_path)
    try:
        win.resize(1000, 720)
        win.show()
        _pump(app, 0.2)
        win._switch_view("轨迹")
        view = win.trajectory_view
        view.set_mode("时长")
        # 直接经信号入口驱动，等价于甘特命中某轮
        view.step_list_select_turn(2)
        step = view.step_list.current_step()
        assert step is not None and step.turn_index == 2
    finally:
        win.close()
