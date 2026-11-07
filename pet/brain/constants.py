# -*- coding: utf-8 -*-
"""记忆脑图的纯数据常量（无 Qt、无磁盘、无网络）。

对齐源项目 ``dsh-memory-brain``：

- 脑区清单 / 配色：``public/brain.html`` 的 ``REGIONS``（L339-411）；
- 事件类型 → 脑区：``src/brain-feed.js`` 的 ``TYPE_REGION``（L27-50）；
- 脑区数据流：``public/brain.html`` 的 ``FLOWS``（L437-444）。

桌宠语义适配（不改变脑区 id，只改语义与显示名，便于 widget/replay 直接复用
源项目的映射表）：

- ``input`` 脑区 = 桌宠收到一条本地对话消息（源项目里是「QQ 收消息」，本项目
  存档原料来自 ``SessionStore`` 本地对话，不接 QQ）；
- ``audio`` 脑区 = 桌宠发语音（TTS 合成）；
- ``vision`` 脑区 = 桌宠调用看图 / 截屏提问。
"""
from __future__ import annotations

import re

#: 记忆事件保留天数（与回放的 7 天窗口一致，对齐源 ``retentionDays = 7``）。
RETENTION_DAYS = 7
#: 实时环形缓冲长度（原文只在内存里留这么多条，对齐 ``bufferSize = 300``）。
BUFFER_SIZE = 300
#: 单个脑图窗口同时最多连接的订阅者数（对齐 ``maxClients = 4``）。
MAX_CLIENTS = 4

# ---------------------------------------------------------------- 脑区清单
# 每个脑区：id（跨模块稳定标识）、name（用户向显示名）、color（渲染主色）、
# desc（一句话职责）、region_of（该脑区"拥有"哪些事件类型，仅供文档/replay）。
# 顺序即脑图布局的声明顺序，与源 brain.html 一致。
REGIONS: tuple[dict, ...] = (
    {
        "id": "input", "name": "收到对话", "color": "#b3a6ff",
        "desc": "桌宠收到的每条本地对话消息先到这里：写进聊天存档，再决定要不要回应。",
    },
    {
        "id": "vision", "name": "看图 / 视觉", "color": "#4cc9ff",
        "desc": "桌宠调用看图、截屏提问时亮；收到的图片不会自动描述，平时暗着。",
    },
    {
        "id": "audio", "name": "语音", "color": "#ff6fae",
        "desc": "桌宠发语音时亮（TTS 合成）；语音输入（听）本期未接入。",
    },
    {
        "id": "working", "name": "工作记忆", "color": "#ff9bd0",
        "desc": "一次回应里的上下文：当前会话，加上短期记忆（进行中的话题）。",
    },
    {
        "id": "hippo", "name": "海马体·写入", "color": "#33e3b5",
        "desc": "把发生的事写下来：记账本、给新话题块建索引、提炼摘要与实体关系。",
    },
    {
        "id": "graph", "name": "神经图谱", "color": "#5af2ff",
        "desc": "摘要里抽出的人、地方、东西、话题是节点，关系是边。",
    },
    {
        "id": "ltm", "name": "长期记忆库", "color": "#ffb35c",
        "desc": "人物账本（性格/事实/经历/约定/备注）+ 话题块 + 每块一句的摘要。",
    },
    {
        "id": "core", "name": "中枢·检索", "color": "#ffe57a",
        "desc": "检索记忆时亮：多路融合（向量、BM25、约定、摘要、图谱）；服务不在时退回关键词。",
    },
    {
        "id": "decay", "name": "代谢·治理", "color": "#8c90ff",
        "desc": "遗忘曲线：每条记忆有牢固度，可提取度随时间下降；低于冻结线就不自己冒出。",
    },
    {
        "id": "limbic", "name": "情绪", "color": "#d77bff",
        "desc": "对相关消息额外判读一次：对方在做什么、强度、显著度，牵动情绪与关系。",
    },
    {
        "id": "life", "name": "生活回路", "color": "#8be36f",
        "desc": "桌宠自己的生活：定时静默唤醒带日记与「忽然想起」；约定到期主动提醒。",
    },
    {
        "id": "output", "name": "表达", "color": "#ffa65c",
        "desc": "桌宠发出去的消息/语音，以及唤醒时注入给它的记忆块。",
    },
    {
        "id": "introspect", "name": "内省·反馈", "color": "#ff4f6d",
        "desc": "账本建议：提炼时抽出值得长期记的事，下次给它看，它自己决定记不记。",
    },
)

#: 脑区 id 的有序元组（快照计数按它出全量键，对齐源 ``REGIONS`` map）。
REGION_IDS: tuple[str, ...] = tuple(region["id"] for region in REGIONS)
#: 脑区 id → 脑区定义。
REGION_BY_ID: dict[str, dict] = {region["id"]: region for region in REGIONS}

# ---------------------------------------------------------------- 事件类型
#: 事件来源（对齐源 ``ORIGINS``）：ai = 桌宠自己触发，bridge = 内部管线，console = 设置/脑图页手动。
ORIGINS: tuple[str, ...] = ("ai", "bridge", "console")

#: 事件类型 → 脑区（逐条对齐源 ``TYPE_REGION``，L27-50）。
#: ``tool`` 按工具名另算（见 :func:`tool_region`）。
TYPE_REGION: dict[str, str] = {
    "msg.in": "input",
    "archive": "input",
    "msg.out": "output",
    "wake": "working",
    "inject": "output",
    "search": "core",
    "recall": "core",
    "remember": "hippo",
    "update": "hippo",
    "forget": "decay",
    "decay.review": "decay",
    "recall.auto": "core",
    "life.ownLife": "life",
    "life.recall": "life",
    "life.assoc": "life",
    "life.promiseDue": "life",
    "suggest.shown": "introspect",
    "suggest.adopted": "introspect",
    "persona.appraisal": "limbic",
    "persona.nightly": "introspect",
    "rag.index": "hippo",
    "rag.distill": "hippo",
    "tool": "output",
}

#: 全部合法事件类型（emit 白名单，对齐源 ``EVENT_TYPES``）。
EVENT_TYPES: tuple[str, ...] = tuple(TYPE_REGION)
_TYPE_SET = frozenset(EVENT_TYPES)

#: 工具名 → 脑区（对齐源 ``toolRegion``：图片/表情 → vision；语音 → audio；
#: 短期记忆 → working；其它 → output）。
def tool_region(name: object) -> str:
    """``tool`` 事件按工具名落到具体脑区。"""
    text = str(name or "")
    lowered = text.lower()
    if "tts" in lowered or lowered.endswith("send_voice") or "voice" in lowered:
        return "audio"
    if lowered.startswith("memory_") or "_memory_" in lowered:
        return "working"
    if any(token in lowered for token in ("image", "sticker", "emoji", "face", "screen", "vision", "capture")):
        return "vision"
    return "output"


def region_for(event_type: str, tool_name: object = None) -> str:
    """事件类型（+ 可选工具名）→ 脑区 id；未知类型按工作记忆（对齐源 ``regionFor``）。"""
    if event_type == "tool":
        return tool_region(tool_name)
    return TYPE_REGION.get(event_type, "working")


# ---------------------------------------------------------------- 数据流
#: 脑区之间的数据流（只画连线；对齐源 ``FLOWS``，L437-444）。
FLOWS: tuple[tuple[str, str, str], ...] = (
    ("input", "working", "唤醒"),
    ("input", "hippo", "存档 / 索引"),
    ("input", "limbic", "判读"),
    ("working", "core", "检索"),
    ("hippo", "ltm", "记下 / 提炼"),
    ("hippo", "graph", "实体与关系"),
    ("core", "ltm", "多路检索"),
    ("core", "graph", "图谱路"),
    ("core", "output", "注入"),
    ("limbic", "output", "语气"),
    ("life", "working", "own-life 唤醒"),
    ("life", "ltm", "忽然想起"),
    ("graph", "life", "联想链"),
    ("decay", "ltm", "复习 / 冻结"),
    ("introspect", "working", "账本建议"),
    ("output", "introspect", "报表"),
    ("vision", "working", "看图"),
    ("audio", "output", "语音"),
)

# ---------------------------------------------------------------- 校验
#: 事件 key（会话命名空间）。桌宠里一次对话归属一个角色/会话，用
#: ``chat``/``char``/``user`` 前缀 + 标识；也保留 ``private``/``group`` 形态便于
#: 直接复用源项目回放的键（对齐源 ``KEY_RE``，这里放宽到标识符）。
KEY_RE = re.compile(r"^(private|group|chat|char|user):[A-Za-z0-9_.\-]{1,40}$")

#: 节点编号（记忆条目/话题块/摘要/实体/日记/消息/人格）。对齐源 ``NODE_RE`` 的
#: 八类前缀；只接受这些前缀，防注入越界编号。
NODE_PREFIXES = ("ltm", "chunk", "sum", "ent", "note", "diary", "msg", "persona")
NODE_RE = re.compile(r"^(ltm|chunk|sum|ent|note|diary|msg|persona):[A-Za-z0-9_.:\-]{1,80}$")

#: 记录 kind → 脑区（对齐源 ``regionOfKind``，L506-514）。
KIND_REGION: dict[str, str] = {
    "ltm": "ltm",
    "chunk": "ltm",
    "sum": "ltm",
    "ent": "graph",
    "note": "introspect",
    "diary": "life",
    "persona": "limbic",
    "msg": "input",
}


def region_of_kind(kind: object, node_id: object = None) -> str:
    """一条记忆记录落在哪个脑区（对齐源 ``regionOfKind``，缺省归长期记忆库）。"""
    return KIND_REGION.get(str(kind or ""), "ltm")


def is_valid_event_type(event_type: object) -> bool:
    return isinstance(event_type, str) and event_type in _TYPE_SET
