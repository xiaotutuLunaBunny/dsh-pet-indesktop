# -*- coding: utf-8 -*-
"""设置页「互动」域：页内任务标签（点击与音效 / 自言自语 / 天气 / 趣味）+ 本域全部设置行。

**为什么单独一个模块**：``modern_settings_dialog.py`` 是"上帝对话框"（行数预算
反复触顶），本域的行定义与页装配搬到这里，收益是双向的——既让互动域长得像
「菜单」域那样可分页（主人反馈「单页面太多东西了」），又把 60+ 行从该文件搬出。

**为什么用页内标签而不是再拆一个侧栏域**：侧栏域清单是外部契约
（``SETTINGS_DOMAIN_NAV``，多处测试与截图脚本按索引/名称依赖）；同一个能力域内的
多个**同级任务**适合页内标签（先例：菜单域的 菜单编排 / 快捷启动 / 外观）。本域四个
标签就是四个同级任务：**点击与音效**（输入 + 点击反馈）、**自言自语**（周期气泡的
节奏，加上两条链路共用的台词与配图）、**天气**、**趣味**（卡片名仍是「抽签」）——后两个都是"用户主动
拉一次、桌宠给一个结果"的互动面，行与控件由各自模块构建（本模块只挂页）。

**接线契约**（与 ``settings_file_interpret`` 同口径）：

- 行在本模块构建、由 ``build_interaction_domain`` 挂进「互动」域；
- 行**不在** ``_rebuild_domain_navigation`` 开头的 ``all_rows`` 快照里，因此不需要
  ``claim``，也不会被判成「待分类（开发期）」；
- ``objectName`` 仍是 ``settingRow_<配置键>``，所以显隐联动（``_update_self_talk_controls``
  等按 objectName ``findChild``）与设置搜索索引照旧工作；
- 保存链一字不用改：``_write_config`` 全部基于控件属性。
"""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from .settings_widgets import SettingRow, SettingsSection, SettingsTabContainer
from .settings_pet_controls import BUBBLE_CLICK_THROUGH_HINT

TAB_KEYS = ("click", "self_talk", "weather", "divination", "hotkeys")
TAB_LABELS = ("点击与音效", "自言自语", "天气", "趣味", "快捷键")


def _page(dialog, title: str, sections: list[tuple]) -> QWidget:
    """标签页内容 = 若干 ``SettingsSection`` 竖排（与域页里的组渲染一致）。

    元组第三项为真 = 高级折叠组（与骨架 ``page_content`` 同一口径）：低频参数
    （例如「看看屏幕」的外部截图命令）放在折叠层，术语不必压成大白话。
    """
    content = QWidget(dialog)
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(18)
    for section_title, rows, *options in sections:
        layout.addWidget(
            SettingsSection(section_title, rows, content, advanced=bool(options and options[0])))
    layout.addStretch(1)
    return content


def build_click_rows(dialog) -> list[SettingRow]:
    """「点击反馈」组的行（顺序与既有渲染顺序一致，多处用例按顺序/组名断言）。"""
    rows = [
        SettingRow("click_sound", "点击音效", "点击桌宠时播放轻量反馈音效。", dialog.click_sound_check),
        SettingRow("click_sound_pack", "音效音源", "选择预设音效包、自定义音频文件或文件夹随机播放。", dialog.click_sound_picker, stacked=True),
        SettingRow("click_sound_volume", "音效音量", "调整点击音效播放音量。", dialog.click_sound_volume_spin),
        SettingRow("click_sound_preview", "试听音效", "测试当前选择的点击音效。", dialog.click_sound_preview_btn),
        # 动作专属音效（issue #344）：默认关。素材随角色包下发（sounds/<动画名>.wav）
        # 或用户自定义覆盖；没有素材时打开也不会有声音（不伪造）。
        SettingRow("action_sound_enabled", "动作音效", "动画播放时播放该动作的专属音效（随角色包下发，或用自定义 wav 覆盖）。默认关闭；语音报时 / 歌词播放 / 点击音效正在发声时自动让路，不会打断它们。", dialog.action_sound_check),
        SettingRow("action_sound_volume", "动作音效音量", "调整动作音效的音量（全局生效，与其它音效各自独立）。", dialog.action_sound_volume_spin),
        # 音效包导入 + 逐段试听（issue #344b）：整块界面住在
        # ``pet/settings_domains/sound_pack.py``。导入落在自定义覆盖层（配置目录的
        # ``sounds/actions/``），运行时索引 5 秒保鲜期自动生效；试听不看开关、只走
        # 唯一播放出口。只收 .wav，其余文件逐条拒绝并写明原因。
        SettingRow(
            "action_sound_pack",
            "动作音效包",
            "导入一个音效包（目录或 zip）并逐段试听。导入的内容落在自定义覆盖层，"
            "最多 5 秒后生效、不用重启；只收 .wav，其它格式会逐条说明原因。"
            "试听按「动作音效音量」发声，不受开关影响。",
            dialog.action_sound_pack_panel,
            stacked=True,
        ),
    ]
    # 「点击显示余额」是灵动岛模块的子能力（余额查询链）：岛未激活时不出现
    # （控件保留、配置不丢；运行时入口已被 show_balance 挡住）。
    from . import feature_activation as _fa

    if (getattr(dialog, "click_balance_check", None) is not None
            and _fa.is_active("dynamic_island")):
        # 余额能力可用时才出现（与控件创建口径一致），位置保持在「试听音效」之后。
        rows.append(
            SettingRow(
                "click_balance",
                "点击显示余额",
                "点击桌宠时查询并用气泡展示模型服务余额。",
                dialog.click_balance_check,
            )
        )
    # 「点击触发自言自语」（文字气泡）是核心交互；「读出来」两行是语音模块的
    # 增强——语音未激活时不出现（控件保留、配置不丢，重新激活原样回来）。
    rows.append(
        SettingRow("click_self_talk", "点击触发自言自语", "点击时随机显示一条自言自语内容；打开后可用下方两项把同一句读出来。", dialog.click_self_talk_check),
    )
    if _fa.is_active("voice"):
        rows.extend(
            [
                SettingRow(
                    "click_self_talk_speak",
                    "点击台词朗读",
                    "点击触发自言自语时，用语音报时的音色把这句话读出来（与报时共用音频通道，不会叠音）。",
                    dialog.click_self_talk_speak_check,
                ),
                SettingRow(
                    "click_self_talk_precache",
                    "台词自动预缓存",
                    "保存设置后，在后台把点击台词与点击动画绑定台词合成为本机语音文件，"
                    "点击时秒出、断网也能说（用与语音报时相同的语音后端和音色，可先在"
                    "语音报时里点一次试听确认能出声；不想占磁盘就保持关闭，新台词仍走在线合成）。",
                    dialog.self_talk_voice_precache_check,
                ),
            ]
        )
    rows.extend(
        [
            SettingRow("click_talk_bindings", "点击动画台词绑定", "为每个点击动画设置专属自言自语台词。", dialog.click_talk_bindings_btn),
            SettingRow(
                "golden_spin_click",
                "点击触发黄金回旋",
                "开启后点击桌宠触发原地逆时针 360° 旋转；下方子开关可选择跳过点击动画直接回旋。",
                dialog.golden_spin_click_check,
            ),
            SettingRow(
                "golden_spin_direct",
                "点击回旋跳过动画",
                "开启后点击直接开始黄金回旋，不播放 Q 弹与点击素材；连续点击会累计旋转圈数并逐圈加速。",
                dialog.golden_spin_direct_check,
                stacked=True,
            ),
        ]
    )
    return rows


def build_cute_rows(dialog) -> list[SettingRow]:
    """「可爱互动」组的行：来回抚摸 / 连点两下 / 闲下来犯困三个开关。

    三条都是**追加**在既有交互之上的呈现，不是替代：普通点击、拖拽物理、黄金回旋
    各有自己的开关与判据。文案里写清互相让位的那一条（双击 vs 点击回旋），否则用户
    开了两个、只看到一个生效会当成 bug。
    """
    return [
        SettingRow(
            "cute_pat",
            "来回抚摸",
            "按住桌宠后左右来回搓（至少两个来回），松手时给一段「被撸」的撒娇回应并配一句话；"
            "慢速大幅拖动、单向拖拽不算抚摸。素材里没有对应的动画时只说话，不硬演。",
            dialog.cute_pat_check,
        ),
        SettingRow(
            "cute_double_tap",
            "双击惊喜",
            "半秒内连点两下，第二下不再走普通点击，改播一段更热烈的专属回应并补一句话。"
            "与「点击触发黄金回旋」互斥：那边开着时，连续点击用来累计旋转圈数，本项让位。",
            dialog.cute_double_tap_check,
        ),
        SettingRow(
            "cute_sleepy",
            "犯困小憩",
            "一段时间没人碰会先打哈欠、再原地小憩；碰它一下当场惊醒。"
            "唱歌、Agent 联动动画等正在播时不插队，也不会打断它们。",
            dialog.cute_sleepy_check,
        ),
    ]


def build_cute_extra_rows(dialog) -> list[SettingRow]:
    """进阶互动六开关的行：摸头 / 视线跟随 / 抛掷反应 / 投喂 / 小跟班 / 心情。

    与「可爱互动」一族同构：都是**加在既有反馈之上的增量**，不替代点击/拖拽/弹弓；
    视线跟随默认关（持续跟随光标有额外开销且干扰感强），其余默认开。

    为什么不另起一个「进阶互动」组：组名清单（输入 / 点击反馈 / 可爱互动）是对
    外契约，由 ``test_settings_interaction_tabs`` 硬断言；且新增组必须同时在
    ``SECTION_GUIDE`` 补一句描述否则被 ``test_settings_page_guide`` 拦下。六开关与
    三链同属「可爱互动」一家，直接追到同组行尾，既不破契约也不少描述。
    """
    return [
        SettingRow(
            "cute_head_pat",
            "摸头揉搓",
            "点击落在头顶时，在普通点击反馈之上追加一段专属开心理回应；"
            "点身体其他部位仍是普通点击。素材缺失时只说话，不硬演。",
            dialog.cute_head_pat_check,
        ),
        SettingRow(
            "cute_gaze_follow",
            "视线跟随（默认关）",
            "空闲时身体与朝向会平滑跟随光标（靠近后才启用，带死区与限速防抖）。"
            "被拖、被点、唱歌或联动在播时自动归零回正。因持续跟随有额外开销，默认不开。",
            dialog.cute_gaze_check,
        ),
        SettingRow(
            "cute_flick_react",
            "抛掷反应",
            "被甩出或弹弓飞行时，碰壁会补一句吐槽，落地按冲击力度分档演“晕眩”或“吓了一跳”。"
            "只加反应层，不改现有抛掷物理。",
            dialog.cute_flick_check,
        ),
        SettingRow(
            "cute_feed",
            "投喂与饥饿",
            "开启后可在右键菜单「投喂」喂零食，桌宠会随时间变饿、适时提醒或讨食；"
            "吃饱了会拒绝。饱食度为进程内存态，重启重新计算。",
            dialog.cute_feed_check,
        ),
        SettingRow(
            "cute_companion",
            "小跟班“心心”",
            "一条程序化绘制的蓝色小肥鱼，用右键菜单「小跟班心心」召唤/收起；"
            "它跟随主宠浮动，主宠被抚摸/被甩/进食时会相应反应。",
            dialog.cute_companion_check,
        ),
        SettingRow(
            "cute_mood",
            "心情与亲密度",
            "根据抚摸/喂食/被猛甩等互动累计亲密度与心情，按当前心情优先专属台词与待机动作。"
            "逐宠持久化到配置目录的独立状态文件。",
            dialog.cute_mood_check,
        ),
    ]


def save_cute_flags(dialog) -> None:
    """写回可爱互动三链 + 进阶互动六开关（九枚进程级全局键）。

    从 ``ModernSettingsDialog._write_config`` 抽到本域模块：与 ``save_file_interpret_
    settings`` / ``save_network_settings`` / ``save_quiet_settings`` 同一口径，
    不把「上帝对话框」的行数继续往上顶（行数预算是防膨胀绊线）。两个
    拓扑运行期都热读这九个键，写回即当场生效。控件名与
    ``settings_pet_controls`` 建控处逐一对齐。
    """
    dialog.config.set("cute_pat_enabled", dialog.cute_pat_check.isChecked())
    dialog.config.set("cute_double_tap_enabled", dialog.cute_double_tap_check.isChecked())
    dialog.config.set("cute_sleepy_enabled", dialog.cute_sleepy_check.isChecked())
    dialog.config.set("cute_head_pat_enabled", dialog.cute_head_pat_check.isChecked())
    dialog.config.set("cute_gaze_follow_enabled", dialog.cute_gaze_check.isChecked())
    dialog.config.set("cute_flick_react_enabled", dialog.cute_flick_check.isChecked())
    dialog.config.set("cute_feed_enabled", dialog.cute_feed_check.isChecked())
    dialog.config.set("cute_companion_enabled", dialog.cute_companion_check.isChecked())
    dialog.config.set("cute_mood_enabled", dialog.cute_mood_check.isChecked())


def build_self_talk_rows(dialog) -> list[SettingRow]:
    """「自言自语」组的行（节奏 / 显示时间 / 台词 / 配图）。

    节奏与配图大小只属于周期链路（显隐只跟 ``self_talk``）；显示时间、候选内容、
    图片目录、配图概率是**两条链路共读**的同一份配置，显隐跟「周期或点击任一开启」
    （见 ``ModernSettingsDialog._update_self_talk_content_controls``）。
    """
    rows = [
        SettingRow(
            "self_talk_bubble_style",
            "气泡方案",
            "选择气泡视觉与相对桌宠的位置；贴近屏幕边缘时自动换位。",
            dialog.bubble_style_select,
        ),
        SettingRow("self_talk", "气泡自言自语", "让桌宠偶尔显示一条随机思考气泡。", dialog.self_talk_check),
    ]
    # 「周期气泡朗读」是语音模块的增强（与「点击台词朗读」同一条既有规则：模块未激活
    # 时整行不出现，控件保留、配置不丢，重新激活后原样回来）。位置紧跟它要朗读的那个
    # 开关——先有气泡，才谈"念这一拍"。
    from . import feature_activation as _fa

    if _fa.is_active("voice"):
        rows.append(
            SettingRow(
                "self_talk_periodic_speak",
                "周期气泡朗读",
                "周期气泡出现时把这句话也念出来，音色与语速沿用语音报时。"
                "默认关闭——气泡每隔几十秒一次，一直出声比较吵；免打扰期间不出声，气泡照旧。",
                dialog.self_talk_periodic_speak_check,
            )
        )
    rows.extend(
        [
            SettingRow("self_talk_duration", "显示时间", "每条文字或图片气泡保持显示的时间。", dialog.self_talk_duration_spin),
            SettingRow("self_talk_min", "最短间隔", "上一条气泡消失后，到下一条出现前的最短空闲时间。", dialog.min_spin),
            SettingRow("self_talk_max", "最长间隔", "上一条气泡消失后，到下一条出现前的最长空闲时间。", dialog.max_spin),
            SettingRow("self_talk_texts", "候选内容", "每行一条；留空时恢复内置文本。", dialog.texts_edit, stacked=True),
            SettingRow(
                "self_talk_images",
                "图片目录",
                "从目录中的常见图片格式随机选择；默认使用内置彩蛋图片池，留空时只显示文本。",
                dialog.self_talk_image_dir_picker,
                stacked=True,
            ),
            SettingRow("self_talk_image_scale", "配图大小", "气泡里配图的显示尺寸（100% 为默认）。", dialog.self_talk_image_scale_spin),
            SettingRow(
                "self_talk_image_chance",
                "配图概率",
                "点击/定时自言自语时显示配图的概率，其余显示文本；0% 表示只出文本。"
                "图片目录里往往有几十张图，这一项决定文本还能不能轮到（默认 30%）。",
                dialog.self_talk_image_chance_spin,
            ),
        ]
    )
    return rows


def build_interaction_domain(dialog) -> QWidget:
    """「互动」域整页：一个页内任务标签容器（四个标签各含自己的组）。

    组名 ``输入`` / ``点击反馈`` / ``自言自语`` / ``天气`` / ``抽签`` 保持不变——
    它们是对外契约，既有用例（test_menu_layout / test_desktop_pet_features /
    test_requested_regressions / test_settings_interaction_tabs）按组名硬编码断言。
    """
    tabs = SettingsTabContainer(dialog)
    tabs.addTab(
        TAB_KEYS[0],
        TAB_LABELS[0],
        _page(
            dialog,
            TAB_LABELS[0],
            [
                (
                    "输入",
                    [
                        SettingRow(
                            "mouse_through",
                            "鼠标穿透",
                            "开启后桌宠不接收鼠标事件，点击穿透到下层窗口。",
                            dialog.mouse_through_check,
                        ),
                        # 气泡独立鼠标穿透（issue #367）：与上一行同族（"点了会穿过去"），
                        # 只是对象是气泡而不是桌宠本体，所以摆在它下面而不是塞进
                        # 「自言自语」——用户找"点不动/点到了"时会先看这一组。
                        SettingRow(
                            "bubble_click_through",
                            "气泡鼠标穿透",
                            BUBBLE_CLICK_THROUGH_HINT,
                            dialog.bubble_click_through_check,
                        ),
                    ],
                ),
                ("点击反馈", build_click_rows(dialog)),
                # 三链 + 进阶六开关同属「可爱互动」一个组（组名是对外契约，
                # 不因新开关新建组，见 build_cute_extra_rows 的分量）。
                ("可爱互动", build_cute_rows(dialog) + build_cute_extra_rows(dialog)),
            ],
        ),
    )
    tabs.addTab(
        TAB_KEYS[1],
        TAB_LABELS[1],
        _page(dialog, TAB_LABELS[1], [("自言自语", build_self_talk_rows(dialog))]),
    )
    # 第三个同级任务：天气（"桌宠替你看一眼外部数据"，与「点击显示余额」同族）。
    # 行与控件都由 settings_weather 构建（本模块只挂页，与 file_interpret 同口径）。
    # 模块未激活：标签整页不构造（其 save 在 _write_config 里同样被跳过，
    # 配置与数据保持原样，重新激活后原样回来）。
    from . import feature_activation as _fa

    if _fa.is_active("weather"):
        from .weather.settings import build_weather_tab

        tabs.addTab(TAB_KEYS[2], TAB_LABELS[2], build_weather_tab(dialog))
    # 第四个同级任务：每日一签（"用户主动拉一次、桌宠给一个结果"，同天气一族）。
    # **标签名用「趣味」**：她 2026-10-15 的归类要求是「抽签这个功能…归类为趣味」；
    # 卡片/分组名仍是「抽签」。落地形态是**页内标签而不是一级域**——只有一组的
    # 「趣味」一级域按 docs/SETTINGS-CHANGE-GATES.md 的准入不合格（新域须 ≥2 稳组，
    # 且为塞第 11 个域压缩侧栏间距会损害所有域的点击目标）。两者的区别只在容器层级：
    # 一级域要过准入，页内标签不用——她的归类意图由标签名承载。
    from .divination.settings import build_divination_tab

    if _fa.is_active("divination"):
        tabs.addTab(TAB_KEYS[3], TAB_LABELS[3], build_divination_tab(dialog))
    # 第五个同级任务：全局快捷键（"用户怎么唤出它"）。默认全不绑，见 settings_hotkeys。
    from .settings_hotkeys import build_hotkey_rows

    hotkey_sections = [("快捷键", build_hotkey_rows(dialog))]
    tabs.addTab(
        TAB_KEYS[4],
        TAB_LABELS[4],
        _page(dialog, TAB_LABELS[4], hotkey_sections),
    )
    return tabs
