# -*- coding: utf-8 -*-
"""时间推演：用 FSRS‑5 逐条算未来某天的可提取度 R，判「活跃 / 冻结」两态。

与 HTML 的**刻意差异**（本地实现决定，PR 报告明写理由）：HTML 的代谢有
``archived``（归档）与 ``purged``（彻底删除）三态，本地 FSRS‑5 **只冻结不删除**——
所以时间推演只有**活跃 / 冻结**两态：

- ``R = retrievability(days = age_days + day, S)``（越久没人提 R 越低）；
- ``frozen = (非豁免) 且 R < 0.5``（淡出灰化、不再自己冒出）；
- 豁免项（核心 / 未了结约定）**永不冻结**，查到即解冻；**绝无删除态**。

产出 tiles（活跃/冻结计数）、0–240 天折线序列、以及逐条未来态说明。纯函数、
无 IO、无 Qt。"""
from __future__ import annotations

from typing import Any

from .decay import retrievability

FREEZE_BELOW = 0.5
MAX_DAY = 240
STEP = 4  # 折线采样步长（平移源 ``d += 4``）


def future_state(memory: dict[str, Any], day: int) -> dict[str, Any]:
    """一条记忆推到未来第 ``day`` 天后的态：``{age, R, frozen}``。"""
    s = float(memory.get("S", 7.0) or 7.0)
    age = max(0.0, float(memory.get("age_days", 0.0) or 0.0)) + max(0.0, float(day))
    r = retrievability(age, s)
    exempt = bool(memory.get("exempt"))
    frozen = (not exempt) and r < FREEZE_BELOW
    return {"age": round(age, 2), "R": round(r, 4), "frozen": frozen, "exempt": exempt}


def project(snapshot: dict[str, Any], day: int) -> dict[str, Any]:
    """推演到第 ``day`` 天：活跃 / 冻结两态计数与每条未来态。"""
    day = max(0, int(day))
    memories = snapshot.get("memories", [])
    active = frozen = exempt = 0
    details: list[dict[str, Any]] = []
    for m in memories:
        st = future_state(m, day)
        if st["exempt"]:
            exempt += 1
        if st["frozen"]:
            frozen += 1
        else:
            active += 1
        details.append({"ref": m.get("ref"), "frozen": st["frozen"], "exempt": st["exempt"],
                        "R": st["R"], "age": st["age"]})
    tiles = {"active": active, "frozen": frozen, "exempt": exempt, "total": len(memories)}
    return {"day": day, "tiles": tiles, "details": details,
            "freeze_below": FREEZE_BELOW, "states": ("active", "frozen")}


def series(snapshot: dict[str, Any]) -> list[list[int]]:
    """0–240 天（每 4 天）的 ``[[day, active, frozen], ...]`` 折线序列。"""
    out: list[list[int]] = []
    for day in range(0, MAX_DAY + 1, STEP):
        tiles = project(snapshot, day)["tiles"]
        out.append([day, tiles["active"], tiles["frozen"]])
    return out


def explain(memory: dict[str, Any], *, now_day: int = 0) -> dict[str, Any]:
    """一条记忆的未来态说明：何时越过冻结线、是否豁免。"""
    s = float(memory.get("S", 7.0) or 7.0)
    age = float(memory.get("age_days", 0.0) or 0.0)
    exempt = bool(memory.get("exempt"))
    # R(day)=0.5 → (1+F*t/S)^-0.5=0.5 → 1+F*t/S=4 → t = 3S/F
    from .decay import F
    freeze_age = 3.0 * s / F if s > 0 else float("inf")
    days_to_freeze = None if exempt else max(0.0, freeze_age - age)
    return {
        "ref": memory.get("ref"), "S": round(s, 3), "age_days": round(age, 2),
        "exempt": exempt, "freeze_below": FREEZE_BELOW,
        "days_to_freeze": None if exempt else round(days_to_freeze, 1),
        "never_freezes": exempt,
    }


__all__ = ["FREEZE_BELOW", "MAX_DAY", "explain", "future_state", "project", "series"]
