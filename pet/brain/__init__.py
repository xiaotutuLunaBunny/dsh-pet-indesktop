# -*- coding: utf-8 -*-
"""记忆脑（Memory-Brain）——把桌宠的记忆模块与实时脑图能力组织在一起。

移植自参考项目 ``dsh-memory-brain`` 的「记忆引擎 + 实时脑图」。与源项目的
关键差异（详见移植计划）：

- 源项目是 Node.js 桥接 + Python sidecar + WebGL 网页；本项目是纯 PySide6
  桌面应用，脑图用 Qt 原生 widget 重写；
- 聊天存档原料是桌宠**本地对话记录**（``SessionStore``），不接 QQ。

模块分层（分期落地）：

- ``constants``：脑区/事件映射等纯数据常量（无 Qt、无磁盘）；
- ``feed``：只读事件总线（对齐 ``src/brain-feed.js``）——emit 同步、绝不抛、
  绝不 await；轨迹只落编号与数字，原文只在内存；主路径零影响；
- ``bus``：把 ``feed`` 接成 Qt queued 信号（对齐"跨线程用信号"纪律），供脑图
  widget 订阅；
- ``archive`` / ``distill`` / ``vectors`` / ``graph`` / ``recall`` / ``decay``
  / ``emotion`` / ``life_loop`` / ``map_view`` / ``replay``：各脑区实现，分期加入。

本包禁止在 ``constants`` / ``feed`` 顶层 import Qt——它们是事件地基，会在启动
早期、任何可选服务构造之前被引用。
"""
