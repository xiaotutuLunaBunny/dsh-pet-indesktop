# -*- coding: utf-8 -*-
"""记忆脑的隐私底线：把"像令牌/密钥"的串在落盘/投递前抹掉（纵深防御）。

桌宠的对话存档、脑图原文、事件载荷都可能被用户不小心贴进 API Key、Token、
密码。这里做的是**保守的形状匹配**——只认"长得像机密"的形态，绝不做语义判断，
所以宁可少抹也不能把正常中文句子抹花。它是**第二道**防线：事件总线轨迹本来
就只落编号数字（见 :mod:`pet.brain.feed`），原文只在内存；存档原料写盘前再过
这一遍。

无 Qt、无磁盘、无网络。
"""
from __future__ import annotations

import re

#: 替换令牌样串后的占位符（可辨识、不含原文任何片段）。
MASK = "[已脱敏]"

# 常见密钥/令牌的稳定形态：厂商前缀 + 足够长的字母数字尾巴。宁可窄，不可宽。
_PATTERNS: tuple[re.Pattern[str], ...] = (
    # OpenAI / Anthropic / 通用 sk- 形态：sk-、sk-proj-、ant-、pk-、rk- 后接 ≥16 位
    re.compile(r"\b(?:sk|ant|pk|rk)(?:-[A-Za-z0-9]+)*-[A-Za-z0-9_\-]{16,}\b"),
    # AWS Access Key ID：AKIA + 16 位大写数字
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    # Google API Key：AIza 后接 35 位
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),
    # GitHub token：ghp_/gho_/ghu_/ghs_/ghr_ + ≥36 位
    re.compile(r"\bgh[pousr]_[0-9A-Za-z]{36,}\b"),
    # Slack token：xox[baprs]-...
    re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}\b"),
    # 私钥/证书 PEM 头（连头带一段内容一起吞掉更稳，这里只标记头部行）
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    # Authorization: Bearer <token>：只抹 token 本体
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._\-]{16,}"),
    # 十六进制/ Base64 长串（≥32 位、混排大小写数字 +/= 特征）：JWT、签名、随机密钥
    re.compile(r"\b[A-Za-z0-9+/]{40,}={0,2}\b(?=[\s\"'`]|$)"),
)

#: 明显是密钥赋值的键名 + 值：api_key=xxx、token: xxx、secret=xxx。
_ASSIGN_RE = re.compile(
    r"(?i)\b(api[_-]?key|apikey|access[_-]?token|auth[_-]?token|secret|password|passwd|pwd)"
    r"\b\s*[:=]\s*(\"[^\"]*\"|'[^']*'|[^\s,;}\]]+)"
)


def _mask_assignment(match: re.Match[str]) -> str:
    # 保留键名与分隔符，只抹值，便于用户看出"这里有个密钥被抹了"。
    head = match.group(0)[: match.start(2) - match.start(0)]
    return f"{head}{MASK}"


def redact_tokens(text: object) -> str:
    """把令牌/密钥样串替换成占位符；非字符串入参先 ``str()``。

    幂等：已经抹过的文本再过一遍不变（占位符不匹配任何形态）。
    """
    if text is None:
        return ""
    result = str(text)
    if not result:
        return result
    for pattern in _PATTERNS:
        result = pattern.sub(MASK, result)
    result = _ASSIGN_RE.sub(_mask_assignment, result)
    return result


def looks_tokenish(text: object) -> bool:
    """只判定"这段里有没有令牌样串"，用于测试与调用方快速跳过。"""
    if text is None:
        return False
    value = str(text)
    return any(pattern.search(value) for pattern in _PATTERNS) or bool(_ASSIGN_RE.search(value))


__all__ = ["MASK", "redact_tokens", "looks_tokenish"]
