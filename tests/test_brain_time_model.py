# -*- coding: utf-8 -*-
"""Phase 1 · 时间推演内核 ``pet/brain/time_model.py`` 的 FSRS 未来态回归。

无 Qt：钉住「未来 R 随天数单调下降」「R<0.5 判冻结」「豁免项永不冻结」
**「绝无删除/归档态（只有 active/frozen）」**「tiles 与折线序列一致」。用受控
S 的 snapshot 做精确单调/边界断言，用示例 snapshot 验证整体活跃数随时间不增。"""
from __future__ import annotations

from pet.brain import map_examples, map_snapshot, time_model
from pet.brain.decay import retrievability


def _mem(ref, *, S=7.0, age_days=0.0, exempt=False):
    return {"ref": ref, "S": S, "age_days": age_days, "exempt": exempt}


def _snap(*memories):
    return {"memories": list(memories)}


def test_future_retrievability_monotonic_decreasing():
    m = _mem("ltm:a", S=7.0, age_days=0.0)
    earlier = time_model.future_state(m, day=10)
    later = time_model.future_state(m, day=120)
    assert later["R"] < earlier["R"]
    assert later["age"] > earlier["age"]


def test_retrievability_matches_decay_formula():
    m = _mem("ltm:a", S=7.0, age_days=3.0)
    state = time_model.future_state(m, day=5)
    # 未来第 5 天：age = 3 + 5 = 8，应与 decay.retrievability(8, 7) 一致。
    assert state["R"] == round(retrievability(8.0, 7.0), 4)


def test_crossing_freeze_line_flips_to_frozen():
    m = _mem("ltm:a", S=7.0, age_days=0.0)
    # 冻结线 R<0.5 → 临界 age = 3S/F；在其前活跃、之后冻结。
    from pet.brain.decay import F
    freeze_age = 3.0 * 7.0 / F
    before = time_model.project(_snap(m), day=int(freeze_age) - 1)["details"][0]
    after = time_model.project(_snap(m), day=int(freeze_age) + 1)["details"][0]
    assert before["frozen"] is False
    assert after["frozen"] is True


def test_exempt_memories_never_freeze():
    m = _mem("ltm:core", S=7.0, age_days=0.0, exempt=True)
    far = time_model.project(_snap(m), day=1000)
    assert far["tiles"]["frozen"] == 0
    assert far["tiles"]["active"] == 1
    assert far["tiles"]["exempt"] == 1
    assert far["details"][0]["frozen"] is False


def test_no_purge_or_archive_state_only_active_frozen():
    snap = _snap(_mem("ltm:a", S=7.0), _mem("ltm:b", S=300.0), _mem("ltm:c", S=7.0, exempt=True))
    result = time_model.project(snap, day=240)
    assert set(result["states"]) == {"active", "frozen"}
    assert set(result["tiles"]) == {"active", "frozen", "exempt", "total"}
    # 断言绝无删除/归档态字样。
    assert "purge" not in result and "archived" not in result["tiles"]
    assert "deleted" not in result["tiles"]
    # active + frozen == total（没有第三态吞掉条目）。
    assert result["tiles"]["active"] + result["tiles"]["frozen"] == result["tiles"]["total"]


def test_series_matches_project_and_is_consistent():
    snap = _snap(_mem("ltm:a", S=7.0), _mem("ltm:b", S=300.0))
    seq = time_model.series(snap)
    assert seq[0][0] == 0
    assert seq[-1][0] == time_model.MAX_DAY
    assert len(seq) == time_model.MAX_DAY // time_model.STEP + 1
    prev_active = None
    prev_frozen = None
    for day, active, frozen in seq:
        tiles = time_model.project(snap, day)["tiles"]
        assert active == tiles["active"] and frozen == tiles["frozen"]
        assert active + frozen == tiles["total"]
        if prev_active is not None:
            assert active <= prev_active      # 活跃只减不增
            assert frozen >= prev_frozen      # 冻结只增不减
        prev_active, prev_frozen = active, frozen


def test_explain_days_to_freeze_and_exempt():
    normal = _mem("ltm:a", S=7.0, age_days=0.0)
    info = time_model.explain(normal)
    assert info["never_freezes"] is False
    assert info["days_to_freeze"] is not None and info["days_to_freeze"] > 0

    core = _mem("ltm:b", S=7.0, exempt=True)
    exempt_info = time_model.explain(core)
    assert exempt_info["never_freezes"] is True
    assert exempt_info["days_to_freeze"] is None


def test_example_snapshot_active_never_increases():
    snap = map_examples.build_example_snapshot()
    map_snapshot.enrich_with_decay(snap, now_ms=1_760_000_000_000.0)
    seq = time_model.series(snap)
    actives = [row[1] for row in seq]
    assert actives == sorted(actives, reverse=True)
    assert seq[0][1] + seq[0][2] == len(snap["memories"])
