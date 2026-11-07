# -*- coding: utf-8 -*-
"""Phase 5 recall 接缝热路径基准（临时脚本，跑完即删）。"""
import statistics
import time
from datetime import datetime, timezone

from pet.chat import memory_recall as mr

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)


def _entry(eid, text, keywords, cat=None):
    row = {"id": eid, "text": text, "layer": "fact", "source": "auto",
           "created_at": NOW.isoformat(), "updated_at": NOW.isoformat(),
           "keywords": keywords}
    if cat:
        row["cat"] = cat
    return row


class M:
    def __init__(self, mid):
        self.message_id = mid
        self.created_at = NOW.isoformat()


TOPICS = ["吃辣", "爬山", "看牙", "会议", "旅行", "买菜", "健身", "读书", "音乐", "电影"]
CORPUS = []
for i in range(40):
    kw = TOPICS[i % len(TOPICS)]
    cat = "pending" if i % 5 == 0 else None
    CORPUS.append(_entry(f"e{i}", f"关于{kw}的第{i}条记忆记录内容若干若干", [kw], cat))
HIST = [M("m0")]
QUERIES = [f"今天{TOPICS[i % len(TOPICS)]}怎么安排" for i in range(200)]

N = 2000


def _bench(label, register):
    if register:
        mr.set_routes_builder(
            lambda q, e: {"pending": [x["id"] for x in e if x.get("cat") == "pending"]})
    else:
        mr.set_routes_builder(None)
    times = []
    for n in range(N):
        sess = f"bench-{label}-{n}"
        t0 = time.perf_counter()
        mr.augment_for_turn(CORPUS, sess, HIST, QUERIES[n % len(QUERIES)], now=NOW)
        times.append((time.perf_counter() - t0) * 1e6)
    mr.set_routes_builder(None)
    return statistics.median(times), statistics.mean(times), max(times)


off = _bench("off", False)
on = _bench("on", True)
print(f"样本量 N={N} 每条语料=40 环境=offscreen 单线程")
print(f"未注册(纯核心单路 recall):         median={off[0]:.2f}us mean={off[1]:.2f}us p_max={off[2]:.2f}us")
print(f"注册 builder(recall_fused+pending): median={on[0]:.2f}us mean={on[1]:.2f}us p_max={on[2]:.2f}us")
print(f"每轮增量中位数: {on[0]-off[0]:+.2f}us  (相对 {100*(on[0]-off[0])/off[0]:+.1f}%)")

b = lambda q, e: {"pending": [x["id"] for x in e if x.get("cat") == "pending"]}  # noqa: E731
bt = []
for _ in range(20000):
    t0 = time.perf_counter()
    b("q", CORPUS)
    bt.append((time.perf_counter() - t0) * 1e6)
print(f"_routes_builder 纯内存扫描(40条): median={statistics.median(bt):.2f}us")
