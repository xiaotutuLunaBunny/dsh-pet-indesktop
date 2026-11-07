# -*- coding: utf-8 -*-
"""脑区文案模型：13 个本地脑区的**静态说明 + 功能卡**（详情页签与布局用）。

对齐源 ``memory-brain-map.html`` 的 ``REGIONS[].desc/fns``，但文案**本地化**：只写
本项目真实存在的模块职责与参数（graph / decay / distill / archive / emotion /
life_loop / bus / feed / replay / memory_recall），**不抄** HTML 里本项目并不存在的
bge‑m3、FTS5、whisper、raw_messages、interests.json 等细节。

功能卡（fn）会被 :mod:`pet.brain.map_layout` 建成脑区里的"功能卡节点"，并被
:mod:`pet.brain.map_panels` 的详情面板展开成卡片。**无 Qt、纯数据。**
"""
from __future__ import annotations

from .constants import REGION_BY_ID

#: 脑区 id → 文案。``desc`` 复用 :mod:`pet.brain.constants` 的一句话职责；
#: ``fns`` 是该区"能做哪些事"的功能卡，``params`` 是 ``[名, 值]`` 参数对。
REGION_DOCS: dict[str, dict] = {
    "input": {
        "desc": REGION_BY_ID["input"]["desc"],
        "fns": [
            {"name": "本地对话消息", "desc": "桌宠收到的每条本地对话都先到这里：写进 SessionStore 存档，再决定是否回应。", "params": [["原料", "SessionStore 本地对话"]], "src": "pet/brain/feed.py · emit('msg.in')"},
            {"name": "事件旁路", "desc": "每条挂点通过只读事件总线发一个事件，落轨迹只写编号与数字，不写原文。", "params": [["缓冲", "300 条"], ["保留", "7 天"]], "src": "pet/brain/bus.py · get_bus"},
        ],
    },
    "vision": {
        "desc": REGION_BY_ID["vision"]["desc"],
        "fns": [
            {"name": "看图 / 截屏提问", "desc": "桌宠调用看图或截屏提问时亮起；收到的图片不会自动描述，平时暗着。", "src": "pet/brain/constants.py · tool_region"},
        ],
    },
    "audio": {
        "desc": REGION_BY_ID["audio"]["desc"],
        "fns": [
            {"name": "发语音（TTS）", "desc": "桌宠发语音（TTS 合成）时亮；语音输入（听）本期未接入。", "src": "pet/brain/constants.py · tool_region"},
        ],
    },
    "working": {
        "desc": REGION_BY_ID["working"]["desc"],
        "fns": [
            {"name": "当前会话上下文", "desc": "一次回应里的上下文：当前会话，加上短期记忆（进行中的话题层）。", "src": "pet/chat/memory.py · ChatMemory"},
            {"name": "恒定注入快照", "desc": "user 层偏好每轮恒定注入，按 importance × 新近度排序，有硬字符上限。", "params": [["注入上限", "600 字"]], "src": "pet/chat/memory_recall.py · render_user_snapshot"},
        ],
    },
    "hippo": {
        "desc": REGION_BY_ID["hippo"]["desc"],
        "fns": [
            {"name": "话题切块", "desc": "把对话切成话题块（chunk），为每块建索引；开了提炼才发模型请求，否则只本地切块。", "params": [["提炼", "默认关"]], "src": "pet/brain/distill.py · ChunkDistiller"},
            {"name": "摘要与实体抽取", "desc": "每块提炼一句摘要，并从摘要抽出人/地方/东西/话题作为实体、抽出关系三元组。", "src": "pet/brain/distill.py"},
            {"name": "写入图谱", "desc": "抽出的实体与关系灌进神经图谱（carries/edges），摘要删除时按编号级联清共现。", "src": "pet/brain/graph.py · build_from_chunks"},
        ],
    },
    "graph": {
        "desc": REGION_BY_ID["graph"]["desc"],
        "fns": [
            {"name": "实体节点", "desc": "摘要里抽出的人、地方、东西、话题是节点；实体按关联记忆数定大小。", "src": "pet/brain/graph.py · EntityGraph"},
            {"name": "1 跳扩散", "desc": "检索时拿种子实体找共享实体的其它记忆（按 Σln(1+N/df) 打分）；联想只走一跳。", "params": [["默认返回", "20 条"]], "src": "pet/brain/graph.py · recall / associate"},
            {"name": "关系边", "desc": "实体之间的三元组关系连成边（a -rel-> b），脑图上按关系画连线。", "src": "pet/brain/graph.py · edges"},
        ],
    },
    "ltm": {
        "desc": REGION_BY_ID["ltm"]["desc"],
        "fns": [
            {"name": "人物账本", "desc": "长期记忆按 性格/事实/事件/约定/备注 五类组织，可到期追踪、核心豁免。", "src": "pet/brain/ledger.py · KINDS"},
            {"name": "四层条目", "desc": "ChatMemory 的四层（user/fact/lesson/topic），每轮按需命中；上限 100 条 / 4000 字。", "params": [["上限", "100 条"], ["字符", "4000"]], "src": "pet/chat/memory.py · ChatMemory"},
        ],
    },
    "core": {
        "desc": REGION_BY_ID["core"]["desc"],
        "fns": [
            {"name": "关键词 × BM25", "desc": "查询切字符二元组，BM25 长度归一打分——中文短句下最稳，权重最高的一路。", "params": [["半衰期", "14 天"]], "src": "pet/chat/memory_recall.py · rank_entries"},
            {"name": "多路 RRF 融合", "desc": "关键词 + 未了结约定 (+ 可选向量/图谱) 按名次做 Reciprocal Rank Fusion；任一路挂了只丢那一路。", "params": [["RRF k", "60"]], "src": "pet/chat/memory_recall.py · recall_fused"},
            {"name": "命中门槛", "desc": "首轮不命中；只保留本轮最高分 25% 以上；user 层与归档话题不参与按需命中。", "params": [["相对门槛", "最高分 × 0.25"]], "src": "pet/chat/memory_recall.py · recall"},
        ],
    },
    "decay": {
        "desc": REGION_BY_ID["decay"]["desc"],
        "fns": [
            {"name": "FSRS‑5 遗忘曲线", "desc": "每条记忆有牢固度 S，可提取度 R=(1+F·t/S)^-0.5；t=S 时恰好 R=0.9。", "src": "pet/brain/decay.py · retrievability"},
            {"name": "冻结不删除", "desc": "R 低于冻结线（0.5）判冻结：不再自己冒出、注入不带——但原话永不删。", "params": [["冻结线", "R < 0.5"], ["删除", "无"]], "src": "pet/brain/decay.py · state"},
            {"name": "查到即解冻", "desc": "工具查到一次（复习一条）就把 R 拉回 1 并拉长 S，即解冻；冷却 1 小时内重复算一次。", "params": [["复习冷却", "1 小时"]], "src": "pet/brain/decay.py · review"},
            {"name": "核心 / 未了结豁免", "desc": "核心条目和未了结约定（pending 且非已了结）豁免，不因淡忘被自动冻结。", "src": "pet/brain/decay.py · ltm_meta"},
        ],
    },
    "limbic": {
        "desc": REGION_BY_ID["limbic"]["desc"],
        "fns": [
            {"name": "情绪判读", "desc": "对相关消息额外判读一次：对方在做什么、强度、显著度，牵动情绪与关系。", "src": "pet/brain/emotion.py"},
            {"name": "情绪一致回忆", "desc": "把当前心情交给检索：心情差时负面记忆略增、心情好时正面略增（本地为可选增强）。", "src": "pet/brain/emotion.py"},
        ],
    },
    "life": {
        "desc": REGION_BY_ID["life"]["desc"],
        "fns": [
            {"name": "定时静默唤醒", "desc": "生活回路定时把桌宠叫醒：带日记与「忽然想起」，图谱联想链喂进工作记忆。", "src": "pet/brain/life_loop.py"},
            {"name": "约定到期提醒", "desc": "扫描未了结约定，到期主动提醒（pending 且状态非已了结）。", "src": "pet/brain/life_loop.py"},
        ],
    },
    "output": {
        "desc": REGION_BY_ID["output"]["desc"],
        "fns": [
            {"name": "注入块", "desc": "唤醒时把命中的记忆块注入给桌宠；关掉开关它就回到原样。", "src": "pet/chat/memory_recall.py · augment_for_turn"},
            {"name": "发出去的消息 / 语音", "desc": "桌宠发出去的消息与语音从表达层出去（msg.out 事件）。", "src": "pet/brain/constants.py · TYPE_REGION"},
        ],
    },
    "introspect": {
        "desc": REGION_BY_ID["introspect"]["desc"],
        "fns": [
            {"name": "账本建议", "desc": "提炼时抽出值得长期记的事，下次给它看，它自己决定记不记。", "src": "pet/brain/distill.py"},
            {"name": "被纠正降权", "desc": "被指「记错了 / 没说过」时，刚注入的记忆降权，并记一条「被纠正过」。", "src": "pet/brain（反馈挂点）"},
        ],
    },
}


def region_doc(region_id: str) -> dict:
    """脑区文案（含 ``desc`` 与 ``fns``）；未知区返回空壳。"""
    meta = REGION_BY_ID.get(region_id, {})
    doc = REGION_DOCS.get(region_id, {})
    return {
        "id": region_id,
        "name": str(meta.get("name") or region_id),
        "color": str(meta.get("color") or "#888888"),
        "desc": str(doc.get("desc") or meta.get("desc") or ""),
        "fns": list(doc.get("fns") or []),
    }


#: 检索演示的六路权重/配色（本地化：sem 常态关闭、graph 走 EntityGraph、
#: imp/rec 走 decay；权重沿用 HTML 口径）。
RECALL_CHANNELS: dict[str, dict] = {
    "kw": {"name": "关键词", "weight": 0.46, "color": "#ffe57a"},
    "sem": {"name": "语义", "weight": 0.18, "color": "#5cc8ff"},
    "imp": {"name": "重要性", "weight": 0.14, "color": "#ffa65c"},
    "rec": {"name": "新鲜度", "weight": 0.11, "color": "#8be36f"},
    "graph": {"name": "图谱", "weight": 0.11, "color": "#33e3b5"},
    "intent": {"name": "意图", "weight": 0.0, "color": "#e9ecff"},
}

#: 时间推演两态（本地语义：活跃 / 冻结，无删除）。
TIME_STATES: dict[str, dict] = {
    "active": {"name": "活跃", "color": "#ffe57a"},
    "frozen": {"name": "冻结", "color": "#8c90ff"},
}


__all__ = ["RECALL_CHANNELS", "REGION_DOCS", "TIME_STATES", "region_doc"]
