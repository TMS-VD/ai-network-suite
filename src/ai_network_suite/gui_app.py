"""整合版可视化控制面板（ttkbootstrap 暗色现代风）。

两个独立功能（互不串联，各自按钮各自执行）：
  ① 生成拓扑（上）：自然语言 -> LLM -> 拓扑规格 JSON -> 生成带配置的 .pkt
     用户可在 Cisco Packet Tracer 中直接打开。
  ② 生成配置指令（下）：读取已有 .pkt/.xml 拓扑 + 自然语言 -> 每台设备配置文本
     （供复制粘贴）。

共享：API 设置（提供商/模型/Key，config.json 便携持久化）、输出区、状态栏。
健壮性：后台线程 + 队列轮询不卡 UI、忙碌拦截（防重复点击重复扣费）、
阶段进度 + 耗时计时、慢速看门狗、错误非阻塞显示。

自检：--selftest（无界面核心链路）；--gui-smoke（窗口创建验证）。
"""

from __future__ import annotations

import contextlib
import json
import os
import queue
import re
import shutil
import sys
import tempfile
import threading
import time
import tkinter as tk
from collections.abc import Callable
from tkinter import filedialog, messagebox

import ttkbootstrap as tb
from ttkbootstrap.constants import BOTH, END, LEFT, RIGHT, YES, X

from . import (
    api_providers,
    app_config,
    cli_generator,
    config_scenarios,
    layout,
    logging_setup,
    nlp_parser,
    paths,
    pipeline,
    topology_builder,
    topology_reader,
    topology_scenarios,
    xml_safe,
)

_log = logging_setup.get_logger(__name__)


def _safe_filename(name: str, fallback: str = "device") -> str:
    """把设备名消毒为安全的文件名主干。

    设备名来自 LLM 输出，可能包含路径分隔符或 ``..``，直接拼进路径会造成
    目录穿越（写到用户所选目录之外）。此处与 ``topology_builder`` 的模板导出
    采用同一策略，保持全项目一致（REQ-D-10）。

    另外**限制长度**：Windows 单段文件名上限约 255 字符，超长名字会让
    ``open`` 抛 ``OSError Errno 22``；设备名理论上可由模型生成任意长度
    （对抗式复核 A16）。
    """
    cleaned = re.sub(r"[^\w.\-]+", "_", name or "", flags=re.UNICODE).strip("._")
    return (cleaned or fallback)[:_MAX_FILENAME_STEM]


def _dedupe_stem(stem: str, used: set[str]) -> str:
    """保证同一批导出里文件名主干**互不相同**（第三轮复核 A7）。

    消毒/截断会把不同设备名映射成同一个主干（``PC/1`` 与 ``PC_1``、``///`` 与
    ``***`` 都 → ``device``），而 ``open(..., "w")`` 会静默覆盖前一个文件——
    用户看到"已导出 4 个文件"，磁盘上却只有 3 个。这里对重复主干追加 ``-2``/``-3``
    序号；``used`` 由调用方在整批导出期间复用。
    """
    if stem not in used:
        used.add(stem)
        return stem
    index = 2
    while True:
        suffix = f"-{index}"
        base = stem
        if len(base) + len(suffix) > _MAX_FILENAME_STEM:
            base = stem[: _MAX_FILENAME_STEM - len(suffix)]
        candidate = f"{base}{suffix}"
        if candidate not in used:
            used.add(candidate)
            return candidate
        index += 1


#: 文件名主干长度上限（保留扩展名与序号的空间）
_MAX_FILENAME_STEM = 100

#: 「测试连接」用的输出预算（token）。**不要调回 1**（第十二轮用户实测缺陷）：
#: 1 个 token 连"正常"两个字都装不下，``finish_reason`` 必为 ``length``；
#: 虽然截断判定已下移到需要 JSON 的那一层、连接测试不再因此误报，
#: 但给一个能装下简短回答的预算，用户才能真的看到模型的返回内容。
_CONNECTION_TEST_MAX_TOKENS = 32

#: 共享输出区的**最小可用高度**（px）：低于它就算"界面渲染失败"。
#: 由 `--gui-smoke` 用它断言输出区真的可用，防止"默认窗口把输出区压成一条横带"
#: 这类只在肉眼下才看得出的问题（对抗式复核 A5）。
_MIN_OUT_TEXT_H = 120


def _redact_out(text: object) -> str:
    """所有**写进界面**的文本都先做密钥脱敏。

    为什么界面也要脱敏：用户会把输出区的内容直接贴进 issue 或聊天窗口，而错误
    文本里完全可能带出 ``api_base`` 上的 ``api_key=`` 查询参数，或 requests 回显的
    ``Authorization`` 值（对抗式复核 A1/A2 实测：日志已脱敏，界面没有）。
    """
    return logging_setup.redact(str(text))


def _format_worker_error(exc: BaseException) -> str:
    """把 worker 抛出的异常转成可读文案（非 Exception 也要给出类型名）。"""
    if isinstance(exc, Exception):
        return str(exc)
    return f"{type(exc).__name__}: {exc}"


APP_TITLE = "AI 网络拓扑一体化工具"
APP_SUBTITLE = "NetConfigSuite · ① 生成拓扑(.pkt)  ② 读取拓扑生成配置指令"


#: 主题候选顺序：先 ttkbootstrap 2.0+ 的正式名，再 1.x 的旧名。
#: **不按 `__version__` 猜**——打包（PyInstaller）后 ttkbootstrap 取不到发行版元数据，
#: `__version__` 可能缺失，按版本猜会错误地退回待移除的旧别名。
#: （实测：首次按版本判断时，frozen 的 `--gui-smoke` 报告里主题是 `darkly`。）
_THEME_CANDIDATES: tuple[str, ...] = ("bootstrap-dark", "darkly")
#: 首选主题名（2.0+ 的暗色主题）
_MODERN_DARK_THEME = _THEME_CANDIDATES[0]
#: 备用主题名：ttkbootstrap 1.x 的暗色主题。
#: 注意：2.x 仍把它保留为**隐藏别名**（`theme_use` 能用，但不出现在 `theme_names()` 里）
#: 并计划在 3.0 删除，因此它只作为兜底，不作首选。
_LEGACY_THEME = _THEME_CANDIDATES[1]
#: 兼容常量：文档/测试引用的"首选主题名"
THEME = _MODERN_DARK_THEME
FALLBACK_THEME = _LEGACY_THEME

OUT_FONT = ("Consolas", 10)
UI_FONT = "Microsoft YaHei UI"
DEFAULT_TOPO_OUT = os.path.join("out", "topology.pkt")

#: 界面展示名 → 布局策略标识（REQ-C-12）。
#:
#: **只剩 hierarchical（用户实测反馈，2026-09-17）**：原先这里还挂着
#: ``grid``（"旧版 3 列网格"），但那是重构前**按规格数组下标摆位置**的算法——
#: 它不感知设备角色与网络层次，大拓扑下设备与布线会乱成一团，作为**用户可选布局
#: 没有任何意义**，只会在下拉框里误导人（用户原话："旧版的布局方式没有意义了，
#: 完全没法正常布局，会导致组件、布线混乱，全部采用新的布局策略即可"）。
#:
#: ``grid`` 的**实现保留**（它不是死代码，而是对照基线）：
#: ``tests/test_layout.py::TestGridFallback`` 与 ``tests/test_docs_claims.py``
#: 用它断言"旧网格 5 处交叉 vs 分层 0 处交叉"、父设备居中偏差 466.7px vs ≤0.05px，
#: ``docs/ARCHITECTURE.md §4.7`` 说明了保留理由。因此只在**界面**上摘掉它，
#: 代码、CLI（``--layout grid``，面向诊断/对照）与文档一律不动。
_LAYOUT_LABELS: dict[str, str] = {
    "hierarchical": "分层（推荐，符合网络层次）",
}
_LAYOUT_STRATEGIES: dict[str, str] = {v: k for k, v in _LAYOUT_LABELS.items()}


class NetConfigGenApp:
    def __init__(self, root: tb.Window):
        self.root = root
        self.q: queue.Queue = queue.Queue()
        self.cfg = app_config.load_app_config()
        self.last_cfg_result: dict | None = None
        #: ①「生成拓扑」在输出栏留下的文本（【拓扑生成成功】+ 警告 + 质量建议 +
        #: 拓扑规格 JSON）。用户反馈：这些信息"没法使用导出功能"——而它们正是
        #: 审查/溯源要用的东西，必须能落盘。
        self.last_topo_text: str = ""
        #: ① 的 .pkt 输出路径（由 worker 回传），用于把导出默认目录定到同一个文件夹
        self.last_topo_out_path: str = ""
        #: ① 的拓扑规格 dict（导出时按设备拆出配置文件）
        self.last_topo_result: dict | None = None

        self._configure_styles()
        self._build_header()
        self._build_api_frame()
        self._build_topo_frame()  # ① 生成拓扑（上）
        self._build_cfg_frame()  # ② 生成配置指令（下）
        self._build_statusbar()
        self._build_output_frame()

        self._load_provider_from_config()
        self._poll_after = None
        self._poll_after = self.root.after(120, self._poll_queue)
        # 忙碌状态（两功能独立）
        self._busy_topo = False
        self._busy_cfg = False
        self._busy_topo_start = 0.0
        self._busy_cfg_start = 0.0
        self._busy_topo_phase = ""
        self._busy_cfg_phase = ""
        # 轻量操作的 busy 保护（评估缺陷 F-21：连点会无限开线程并消耗配额）
        self._testing_connection = False
        self._refreshing_models = False
        self._warned_slow = False
        self._tick_after = None
        self._layout_strategy = layout.LayoutOptions().strategy
        #: 上次落盘的 API 配置快照：关窗时据此判断"有没有没保存的改动"（第十二轮）。
        self._saved_api_cfg = self._current_api_cfg()
        # 关窗时静默保存未落盘的 API 配置。为什么必须做（第十二轮用户实测缺陷）：
        # 原先只有「保存配置」按钮会落盘，用户填完 Key 点「测试连接」就直接关窗口，
        # 于是 config.json 从未生成——下次启动 Key 栏又是空的（"退出后 key 也没法保存"）。
        # 填 Key 后关窗即生效是与 GUI 一致的预期行为。
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_window)

    # ---------- 关窗 ----------
    def _on_close_window(self):
        """关窗前把**未保存**的 API 配置静默落盘，然后关闭。

        只有"文本框里的值与会话开始时不同"才写盘：避免仅打开看一眼就把默认值
        写成 config.json（那会让"配置缺失"变成"配置存在但是空 Key"，反而更难排查）。
        写盘失败**不阻塞关窗**——原样报告到输出区并写日志；关窗本身永远继续。
        """
        try:
            if self._current_api_cfg() != self._saved_api_cfg:
                cfg = dict(self.cfg)
                cfg.update(self._current_api_cfg())
                cfg["provider"] = self._current_provider_id()
                path = app_config.save_app_config(cfg)
                self.cfg = cfg
                self._saved_api_cfg = self._current_api_cfg()
                _log.info("关窗：已自动保存 API 配置到 %s", path)
        except BaseException as exc:  # 关窗不得被任何异常阻断（Kernel/SystemExit 也不例外）
            _log.error("关窗自动保存配置失败: %s", exc)
            with contextlib.suppress(tk.TclError):
                self.out_text.insert(END, f"\n[警告] 关窗时自动保存配置失败: {_redact_out(exc)}\n")
        finally:
            with contextlib.suppress(tk.TclError):
                self.root.destroy()

    # ---------- 样式 ----------
    def _configure_styles(self):
        style = self.root.style
        style.configure("TLabel", font=(UI_FONT, 10))
        style.configure("Title.TLabel", font=(UI_FONT, 16, "bold"))
        style.configure("Subtitle.TLabel", font=(UI_FONT, 9))
        style.configure("TButton", font=(UI_FONT, 10))
        style.configure("TCombobox", font=(UI_FONT, 10))
        style.configure("TEntry", font=(UI_FONT, 10))

    # ---------- 界面构建 ----------
    def _build_header(self):
        header = tb.Frame(self.root, padding=(14, 10))
        header.pack(fill=X)
        tb.Label(header, text=APP_TITLE, style="Title.TLabel", bootstyle="inverse-primary").pack(
            side=LEFT
        )
        tb.Label(header, text=APP_SUBTITLE, style="Subtitle.TLabel", bootstyle="secondary").pack(
            side=LEFT, padx=(10, 0)
        )
        self.badge_var = tk.StringVar(value="● 就绪")
        tb.Label(header, textvariable=self.badge_var, bootstyle="success").pack(side=RIGHT)

    def _section(self, title: str, icon: str) -> tb.Labelframe:
        frame = tb.Labelframe(self.root, text=f"  {icon} {title} ", padding=12, bootstyle="info")
        frame.pack(fill=X, padx=14, pady=(0, 8))
        return frame

    def _build_api_frame(self):
        frame = self._section("AI 接口设置（两功能共用）", "⚙️")
        for col in (1, 3):
            frame.columnconfigure(col, weight=1)

        tb.Label(frame, text="提供商").grid(row=0, column=0, sticky="w")
        self.provider_var = tk.StringVar()
        self.provider_box = tb.Combobox(
            frame,
            textvariable=self.provider_var,
            values=api_providers.provider_names(),
            state="readonly",
            width=22,
        )
        self.provider_box.grid(row=0, column=1, sticky="w", padx=8)
        self.provider_box.bind("<<ComboboxSelected>>", self._on_provider_change)

        tb.Label(frame, text="模型").grid(row=0, column=2, sticky="w", padx=(16, 0))
        self.model_var = tk.StringVar()
        self.model_box = tb.Combobox(frame, textvariable=self.model_var, width=26)
        self.model_box.grid(row=0, column=3, sticky="w", padx=8)
        self.refresh_models_btn = tb.Button(
            frame, text="刷新模型", bootstyle="secondary-outline", command=self._refresh_models
        )
        self.refresh_models_btn.grid(row=0, column=4, sticky="w", padx=2)

        tb.Label(frame, text="服务地址").grid(row=1, column=0, sticky="w", pady=(10, 0))
        self.api_base_var = tk.StringVar()
        self.api_base_entry = tb.Entry(frame, textvariable=self.api_base_var, width=40)
        self.api_base_entry.grid(row=1, column=1, sticky="we", padx=8, pady=(10, 0))

        tb.Label(frame, text="API Key").grid(
            row=1, column=2, sticky="w", padx=(16, 0), pady=(10, 0)
        )
        self.api_key_var = tk.StringVar(value=self.cfg.get("api_key", ""))
        tb.Entry(frame, textvariable=self.api_key_var, width=30, show="•").grid(
            row=1, column=3, sticky="we", padx=8, pady=(10, 0)
        )

        btns = tb.Frame(frame)
        btns.grid(row=2, column=0, columnspan=5, sticky="w", pady=(10, 0))
        tb.Button(btns, text="测试连接", bootstyle="success", command=self.test_connection).pack(
            side=LEFT, padx=(0, 8)
        )
        tb.Button(btns, text="保存配置", bootstyle="primary", command=self.save_config).pack(
            side=LEFT
        )

    def _build_topo_frame(self):
        """① 生成拓扑（上）：自然语言 -> 带配置的 .pkt。"""
        frame = self._section("① 生成拓扑（自然语言 → 带配置的 .pkt）", "🌐")
        frame.columnconfigure(1, weight=1)

        # 场景模板：内置质量提升的预输入提示词（选择后可继续编辑）
        tb.Label(frame, text="场景模板").grid(row=0, column=0, sticky="w")
        self.scenario_var = tk.StringVar(value=topology_scenarios.DEFAULT_SCENARIO)
        # 保留引用：界面回归测试用**真实控件宽度**断言标题不被截断（UI-3 的防线）
        self.scenario_box = tb.Combobox(
            frame,
            textvariable=self.scenario_var,
            values=[s[0] for s in topology_scenarios.SCENARIOS],
            state="readonly",
            # 中文按"两个字符宽"计，场景标题约 17 个汉字 → 需要 ~36 才不截断
            width=38,
        )
        self.scenario_box.grid(row=0, column=1, sticky="w", padx=8)
        self.scenario_box.bind("<<ComboboxSelected>>", self._on_scenario_selected)
        # 原先这里还有一句 19 字的副标题（"选择后自动填充高质量需求描述，可修改"）。
        # 它跨占 column 2-3，把可伸缩的输入列挤到 249px（截图核对时发现），
        # 而信息本身在"场景模板 + 自动填充"的交互里已经不言自明，故删除。

        tb.Label(frame, text="需求描述").grid(row=1, column=0, sticky="nw", pady=(8, 0))
        # 宽度按"实际需要"给（文本域会随列权重自动变宽），避免把提示标签挤到换行/截断
        self.topo_req_text = tb.Text(frame, width=46, height=2, font=(UI_FONT, 10))
        self.topo_req_text.grid(row=1, column=1, sticky="we", padx=8, pady=(8, 0))
        self._on_scenario_selected()  # 默认填充推荐场景

        tb.Label(frame, text="输出路径").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.topo_out_var = tk.StringVar(value=DEFAULT_TOPO_OUT)
        tb.Entry(frame, textvariable=self.topo_out_var).grid(
            row=2, column=1, sticky="we", padx=8, pady=(6, 0)
        )
        tb.Button(
            frame, text="浏览…", bootstyle="secondary-outline", command=self._browse_topo_out
        ).grid(row=2, column=2, padx=2, pady=(6, 0))
        tb.Button(
            frame, text="打开", bootstyle="secondary-outline", command=self._open_topo_out
        ).grid(row=2, column=3, padx=2, pady=(6, 0))

        # 布局策略（REQ-C-12）：界面固定为分层。
        # 这里**故意只放一个只读选项**而不是删掉整行：保持界面结构稳定（几何回归测试
        # 按行列断言控件不重叠），同时让用户看得见"用的是哪种布局"。旧版 3 列网格已从
        # 界面摘除（用户实测反馈），但实现与 CLI `--layout grid` 保留作对照基线，
        # 理由见 `_LAYOUT_LABELS` 的注释。
        tb.Label(frame, text="布局").grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.layout_var = tk.StringVar(value=_LAYOUT_LABELS[layout.LayoutOptions().strategy])
        layout_box = tb.Combobox(
            frame,
            textvariable=self.layout_var,
            values=list(_LAYOUT_LABELS.values()),
            state="readonly",
            width=30,
        )
        layout_box.grid(row=3, column=1, sticky="w", padx=8, pady=(6, 0))
        # 保留引用：界面回归测试用它断言"提示文字没有被主操作按钮压住"
        self.topo_layout_hint = tb.Label(
            frame,
            text="按网络层次自上而下排布（旧版 3 列网格已停用）",
            bootstyle="secondary",
        )
        self.topo_layout_hint.grid(row=3, column=2, columnspan=2, sticky="w", padx=8, pady=(6, 0))

        # 主操作按钮独占**最后一列**（column=4）：放在 column=3 会与
        # "浏览/打开"按钮及跨列的提示标签争用同一单元格，Tk 不会阻止重叠，
        # 结果提示文字被压在大按钮下面（截图与视觉核对发现的界面缺陷）。
        self.gen_topo_btn = tb.Button(
            frame, text="生成拓扑", bootstyle="success", width=14, command=self.on_gen_topo
        )
        self.gen_topo_btn.grid(row=1, column=4, rowspan=3, padx=(12, 0), sticky="ns")
        self.topo_progress = tb.Progressbar(
            frame, mode="indeterminate", bootstyle="success-striped"
        )
        self.topo_progress.grid(row=4, column=1, sticky="we", padx=8, pady=(6, 0))
        self.topo_progress.grid_remove()

    def _current_layout_options(self) -> layout.LayoutOptions:
        """由界面选择构造布局参数（在主线程读取 Tk 变量）。"""
        strategy = _LAYOUT_STRATEGIES.get(self.layout_var.get(), "hierarchical")
        return layout.LayoutOptions(strategy=strategy)

    def _on_scenario_selected(self, _event=None):
        """场景模板选中 -> 填充需求描述（自定义则清空）。"""
        for title, text in topology_scenarios.SCENARIOS:
            if title == self.scenario_var.get():
                self.topo_req_text.delete("1.0", END)
                if text:
                    self.topo_req_text.insert("1.0", text)
                return

    def _build_cfg_frame(self):
        """② 生成配置指令（下）：读取已有拓扑 + 需求 -> 每台设备配置。"""
        frame = self._section("② 生成配置指令（读取已有拓扑 → 每台设备配置）", "📄")
        frame.columnconfigure(1, weight=1)

        # 配置模板：与功能① 的"场景模板"同构（选中即填充，选「自定义」清空）。
        # 与① 的区别是**空输入不拦截**：清空后直接点「生成配置」会回退到内置默认
        # 提示词（用户要求："功能2为空则使用默认配置，自动生成最佳配置指令"）。
        tb.Label(frame, text="配置模板").grid(row=0, column=0, sticky="w")
        self.config_scenario_var = tk.StringVar(value=config_scenarios.DEFAULT_CONFIG_SCENARIO)
        # 同 ①：保留引用供"标题不得被截断"的几何回归用例断言
        self.config_scenario_box = tb.Combobox(
            frame,
            textvariable=self.config_scenario_var,
            values=[s[0] for s in config_scenarios.CONFIG_SCENARIOS],
            state="readonly",
            # 与① 同样的"中文按两个字符宽计"：最长标题约 16 个汉字 → 给 38 才不截断
            width=38,
        )
        self.config_scenario_box.grid(row=0, column=1, sticky="w", padx=8)
        self.config_scenario_box.bind("<<ComboboxSelected>>", self._on_config_scenario_selected)

        tb.Label(frame, text="拓扑文件").grid(row=1, column=0, sticky="w", pady=(8, 0))
        self.topo_var = tk.StringVar()
        tb.Entry(frame, textvariable=self.topo_var).grid(
            row=1, column=1, sticky="we", padx=8, pady=(8, 0)
        )
        tb.Button(
            frame, text="浏览…", bootstyle="secondary-outline", command=self._browse_topo
        ).grid(row=1, column=2, padx=2, pady=(8, 0))
        self.cfg_open_btn = tb.Button(
            frame, text="打开", bootstyle="secondary-outline", command=self._open_topo_with_system
        )
        self.cfg_open_btn.grid(row=1, column=3, padx=2, pady=(8, 0))
        self.topo_info_var = tk.StringVar(
            value="支持 .pkt / .xml（不选则进入快速模式：本地离线演示）"
        )
        tb.Label(frame, textvariable=self.topo_info_var, bootstyle="secondary").grid(
            row=2, column=1, sticky="w", padx=8, pady=(2, 0)
        )

        tb.Label(frame, text="配置需求").grid(row=3, column=0, sticky="nw", pady=(8, 0))
        self.req_text = tb.Text(frame, width=46, height=2, font=(UI_FONT, 10))
        self.req_text.grid(row=3, column=1, sticky="we", padx=8, pady=(8, 0))

        self.gen_cfg_btn = tb.Button(
            frame, text="生成配置", bootstyle="primary", width=14, command=self.on_gen_cfg
        )
        # 同 ①：独占最后一列，否则会盖住"打开"按钮（该按钮曾不可点击）
        self.gen_cfg_btn.grid(row=1, column=4, rowspan=3, padx=(12, 0), sticky="ns")
        self.cfg_progress = tb.Progressbar(frame, mode="indeterminate", bootstyle="info-striped")
        self.cfg_progress.grid(row=4, column=1, sticky="we", padx=8, pady=(6, 0))
        self.cfg_progress.grid_remove()
        self._on_config_scenario_selected()  # 默认填充推荐模板（即内置默认提示词）

    def _on_config_scenario_selected(self, _event=None):
        """配置模板选中 -> 填充配置需求（自定义则清空）。

        与 `_on_scenario_selected` 同样是"预输入"语义：填进去的是可编辑的文本，
        不是只读展示；清空后仍能生成（走默认词），见 `_current_config_req`。
        """
        for title, text in config_scenarios.CONFIG_SCENARIOS:
            if title == self.config_scenario_var.get():
                self.req_text.delete("1.0", END)
                if text:
                    self.req_text.insert("1.0", text)
                return

    def _current_config_req(self) -> str:
        """读取功能② 的配置需求；为空则回退到内置默认提示词，并**填回输入框**。

        "填进输入框"是用户确认的呈现方式：默认词可见、可改，用户在点生成之前就
        知道模型将要读到的需求是什么。功能① 的同类分支**有意保留拦截**——
        用户明确要求"功能1为空时进行阻止，这是无意义的生成"，别顺手统一。
        """
        req = self.req_text.get("1.0", END).strip()
        if req:
            return req
        self.req_text.delete("1.0", END)
        self.req_text.insert("1.0", config_scenarios.DEFAULT_CONFIG_PROMPT)
        return config_scenarios.DEFAULT_CONFIG_PROMPT

    def _build_output_frame(self):
        frame = tb.Labelframe(
            self.root, text="  输出（两功能共用）  ", padding=12, bootstyle="info"
        )
        frame.pack(fill=BOTH, expand=YES, padx=14, pady=(0, 8))
        frame.columnconfigure(0, weight=1)

        self.out_text = tb.ScrolledText(
            frame,
            wrap="none",
            font=OUT_FONT,
            # 10 行（约 250px）为默认高度：既保证输出区在常见屏幕上完整可见，
            # 又不把窗口自然高度推到 1300+ px（那会让小屏用户必须先拉大窗口）
            height=10,
            background="#1e1e2e",
            foreground="#e6e6e6",
            insertbackground="#ffffff",
            selectbackground="#3b3b4f",
            relief="flat",
        )
        self.out_text.grid(row=0, column=0, sticky="nsew")
        frame.rowconfigure(0, weight=1)

        btns = tb.Frame(frame)
        btns.grid(row=1, column=0, sticky="w", pady=(8, 0))
        tb.Button(btns, text="复制全部", bootstyle="info-outline", command=self.copy_output).pack(
            side=LEFT, padx=(0, 8)
        )
        tb.Button(
            btns,
            text="导出配置 .txt（按设备）",
            bootstyle="primary-outline",
            command=self.export_configs,
        ).pack(side=LEFT, padx=(0, 8))
        # ① 的信息也要能导出（用户反馈）：输出栏里的【拓扑生成成功】/警告/质量建议/
        # 完整规格 JSON 正是审查与溯源要用的东西，此前只能手动复制、无法落盘。
        tb.Button(
            btns,
            text="导出拓扑信息",
            bootstyle="success-outline",
            command=self.export_topology_report,
        ).pack(side=LEFT, padx=(0, 8))
        tb.Button(
            btns,
            text="清空",
            bootstyle="secondary-outline",
            command=lambda: self.out_text.delete("1.0", END),
        ).pack(side=LEFT)
        tb.Label(btns, text="两个功能独立执行，互不影响。", bootstyle="secondary").pack(side=RIGHT)

    def _build_statusbar(self):
        self.status_var = tk.StringVar(value="就绪")
        bar = tb.Label(
            self.root,
            textvariable=self.status_var,
            bootstyle="secondary",
            anchor="w",
            padding=(12, 6),
        )
        bar.pack(side="bottom", fill=X, padx=14, pady=(0, 10))

    # ---------- 提供商 / 模型联动 ----------
    def _load_provider_from_config(self):
        provider_id = self.cfg.get("provider") or api_providers.infer_provider(
            self.cfg.get("api_base", "")
        )
        provider = api_providers.provider_by_id(provider_id)
        if not provider:
            provider = api_providers.provider_by_id(api_providers.PROVIDER_DEFAULT)
        self._apply_provider(provider, keep_model=self.cfg.get("model", ""))
        if self.cfg.get("api_base"):
            self.api_base_var.set(self.cfg["api_base"])
        if self.cfg.get("model"):
            self.model_var.set(self.cfg["model"])
        self.api_key_var.set(self.cfg.get("api_key", ""))

    def _on_provider_change(self, _event=None):
        provider = api_providers.provider_by_name(self.provider_var.get())
        if provider:
            self._apply_provider(provider)

    def _apply_provider(self, provider: dict, keep_model: str = ""):
        self.provider_var.set(provider["name"])
        self.api_base_var.set(provider.get("base", ""))
        self.api_base_entry.configure(state="normal")
        models = api_providers.models_for(provider["id"])
        self.model_box.configure(values=models)
        if keep_model and keep_model in models:
            self.model_var.set(keep_model)
        elif models:
            self.model_var.set(models[0])
        else:
            self.model_var.set("")
        self.refresh_models_btn.config(state="normal" if provider.get("dynamic") else "disabled")

    def _refresh_models(self):
        provider = api_providers.provider_by_name(self.provider_var.get())
        if not provider or not provider.get("dynamic"):
            return
        # busy 保护：否则连点会不断新开线程并反复消耗 API 配额（评估缺陷 F-21）
        if self._refreshing_models:
            self.status_var.set("模型列表刷新中，请稍候…")
            return
        self._refreshing_models = True
        self.status_var.set("正在拉取本地模型列表…")
        threading.Thread(
            target=self._work_refresh_models, args=(provider["id"],), daemon=True
        ).start()

    def _work_refresh_models(self, provider_id: str):
        try:
            models = api_providers.models_for(provider_id)
            self.q.put(("models", (provider_id, models)))
        except BaseException as exc:
            _log.error("拉取模型列表失败: %s", exc)
            self.q.put(("model_err", _format_worker_error(exc)))

    # ---------- API 设置 ----------
    def _current_api_cfg(self) -> dict:
        return {
            "api_base": self.api_base_var.get().strip(),
            "api_key": self.api_key_var.get().strip(),
            "model": self.model_var.get().strip() or "deepseek-chat",
        }

    def _current_provider_id(self) -> str:
        provider = api_providers.provider_by_name(self.provider_var.get())
        return provider["id"] if provider else api_providers.PROVIDER_DEFAULT

    def save_config(self):
        self.cfg.update(self._current_api_cfg())
        self.cfg["provider"] = self._current_provider_id()
        # 打包（--windowed）后没有 stderr：写盘失败若不处理，用户点一下按钮
        # 什么都不会发生（Key 也没存下来）。这里必须显式反馈（对抗式复核 A9）。
        try:
            path = app_config.save_app_config(self.cfg)
        except (OSError, ValueError) as exc:
            _log.error("保存配置失败: %s", exc)
            self.out_text.insert(END, f"\n[错误] 保存配置失败: {_redact_out(exc)}\n")
            self.status_var.set("保存配置失败（详见输出区）")
            self.badge_var.set("● 出错")
            messagebox.showerror("保存配置失败", f"无法写入配置：{exc}")
            return
        self.status_var.set(f"配置已保存: {path}")
        self.badge_var.set("● 配置已保存")
        # 同步"已落盘"快照，关窗时就不会再做一次无谓的静默写入（第十二轮）
        self._saved_api_cfg = self._current_api_cfg()

    def test_connection(self):
        cfg = self._current_api_cfg()
        # busy 保护（REQ-D-04 的配套项）：连点不应无限开线程并重复消耗配额
        if self._testing_connection:
            self.status_var.set("连接测试进行中，请稍候…")
            return
        self._testing_connection = True
        self.status_var.set("正在测试连接…")
        threading.Thread(target=self._work_test_connection, args=(cfg,), daemon=True).start()

    def _work_test_connection(self, cfg: dict):
        try:
            content, finish = nlp_parser._chat(
                [{"role": "user", "content": "只回复两个字：正常"}],
                cfg,
                timeout=30,
                # 第十_二轮：原为 max_tokens=1。1 个 token 连"正常"两个字都装不下，
                # 但当时 :func:`_chat` 无条件把 finish_reason=length 当错误抛，
                # 于是"测试连接"**永远显示失败**（用户实测报告：4 条
                # "模型输出被 max_tokens=1 截断，JSON 不完整"）。连通性探测给一个
                # 小但够用的预算：能真正验证鉴权+网络，又不浪费额度。
                max_tokens=_CONNECTION_TEST_MAX_TOKENS,
                json_mode=False,
            )
            shown = content.strip() or "（空响应）"
            note = "（输出被 max_tokens 截断，但连接与鉴权正常）" if finish == "length" else ""
            self.q.put(("test_ok", f"✓ 测试连接成功{note}（模型响应: {shown!r}）"))
        except BaseException as exc:
            # 第五轮复核 B4：这里原本是 `except Exception`，于是 `SystemExit` 之类的
            # 非 Exception 会**逃出 worker**、队列里没有任何消息 → 主线程的
            # `_testing_connection` 闩锁永不复位，"测试连接"按钮从此按不动且无提示。
            # 与另外三个 worker 保持一致（A17 的修复漏了这一处）。
            _log.error("连接测试失败: %s", exc)
            self.q.put(("test_err", f"测试连接失败: {_format_worker_error(exc)}"))
        # 注意：busy 闩锁**只在主线程**（_poll_queue）解除——worker 线程碰 UI 状态
        # 是既有的线程安全边界，且原先 `finally` 里的复位与"处理消息时复位"重复。

    # ---------- ① 生成拓扑 ----------
    def _browse_topo_out(self):
        path = filedialog.asksaveasfilename(
            title="保存生成的拓扑",
            defaultextension=".pkt",
            initialfile=os.path.basename(self.topo_out_var.get() or "topology.pkt"),
            filetypes=[("Packet Tracer 拓扑", "*.pkt")],
        )
        if path:
            self.topo_out_var.set(path)

    def _open_topo_out(self):
        path = self.topo_out_var.get().strip()
        if not path or not os.path.isfile(path):
            messagebox.showinfo("未生成", "请先执行“生成拓扑”，或选择已存在的输出文件。")
            return
        try:
            os.startfile(path)
            self.status_var.set(f"已用系统默认程序打开: {path}")
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc))

    def on_gen_topo(self):
        if self._busy_topo:
            self.status_var.set("拓扑生成进行中，请等待完成。")
            return
        req = self.topo_req_text.get("1.0", END).strip()
        if not req:
            messagebox.showwarning("缺少需求", "请输入拓扑需求描述。")
            return
        out_path = self.topo_out_var.get().strip() or DEFAULT_TOPO_OUT
        cfg = self._current_api_cfg()
        if not cfg["api_base"]:
            messagebox.showwarning("缺少服务地址", "请填写服务地址（API Base）。")
            return
        self.gen_topo_btn.config(state="disabled")
        self._busy_topo = True
        self._busy_topo_start = time.time()
        self._busy_topo_phase = "准备中…"
        self.status_var.set("生成拓扑中…（LLM + 构建 .pkt）")
        self.topo_progress.grid()
        self.topo_progress.start(12)
        self._tick_busy()
        threading.Thread(
            target=self._work_gen_topo,
            args=(req, out_path, cfg, self._current_layout_options()),
            daemon=True,
        ).start()

    def _work_gen_topo(self, req: str, out_path: str, cfg: dict, layout_options=None):
        try:
            result = pipeline.generate_topology(
                req,
                out_path,
                config=cfg,
                layout_options=layout_options,
                progress=lambda msg: setattr(self, "_busy_topo_phase", msg),
            )
            self.q.put(("topo_ok", "\n".join(result.summary_lines()), result.spec, out_path))
        except BaseException as exc:
            # 用 BaseException 兜底：worker 抛 SystemExit/KeyboardInterrupt 时若不入队，
            # 主线程的忙碌闩锁永远不会解除，按钮会永久禁用（对抗式复核 A17）。
            _log.error("拓扑生成失败: %s", exc, exc_info=True)
            self.q.put(("topo_err", _format_worker_error(exc)))

    # ---------- ② 生成配置指令 ----------
    def _browse_topo(self):
        path = filedialog.askopenfilename(
            title="选择 Cisco Packet Tracer 拓扑文件",
            filetypes=[("Packet Tracer 拓扑", "*.pkt *.xml"), ("所有文件", "*.*")],
        )
        if path:
            self.topo_var.set(path)
            self.topo_info_var.set(path)

    def _open_topo_with_system(self):
        topo = self.topo_var.get().strip()
        if not topo:
            messagebox.showinfo("未选择文件", "请先选择拓扑文件。")
            return
        if not os.path.isfile(topo):
            messagebox.showerror("文件不存在", f"找不到文件:\n{topo}")
            return
        try:
            os.startfile(topo)
            self.status_var.set(f"已用系统默认程序打开: {topo}")
        except Exception as exc:
            messagebox.showerror("打开失败", str(exc))

    def on_gen_cfg(self):
        if self._busy_cfg:
            self.status_var.set("配置生成进行中，请等待完成。")
            return
        topo = self.topo_var.get().strip()
        # 空需求**不再拦截**：回退到内置默认提示词（用户要求，见 _current_config_req）。
        # 注意功能① 的 on_gen_topo 仍保留"缺少需求"警告——两者是有意不一致的。
        req = self._current_config_req()
        cfg = self._current_api_cfg()
        if not cfg["api_base"]:
            messagebox.showwarning("缺少服务地址", "请填写服务地址（API Base）。")
            return
        # 关键：provider_id 必须在**主线程**读取（它来自 Tk 变量），
        # 再随参数传入工作线程。此前工作线程里调 self._current_provider_id()
        # 直接读 Tk StringVar，违反 tkinter 线程规则（评估缺陷 F-08/REQ-D-04）。
        provider_id = self._current_provider_id()
        self.gen_cfg_btn.config(state="disabled")
        self._busy_cfg = True
        self._busy_cfg_start = time.time()
        self._busy_cfg_phase = "准备中…"
        self.status_var.set("生成配置中…")
        self.cfg_progress.grid()
        self.cfg_progress.start(12)
        self._tick_busy()
        threading.Thread(
            target=self._work_gen_cfg, args=(topo, req, cfg, provider_id), daemon=True
        ).start()

    def _persist_worker_config(self, cfg: dict, provider_id: str) -> None:
        """在工作线程中持久化 API 配置。

        只使用**传入的参数**（cfg / provider_id），不触碰任何 Tk 对象或共享实例状态，
        因此不构成跨线程界面访问。失败不致命（配置无法落盘不应中断生成流程）。
        """
        merged = dict(cfg)
        merged["provider"] = provider_id
        try:
            app_config.save_app_config(merged)
        except OSError as exc:
            _log.warning("API 配置保存失败: %s", exc)

    def _work_gen_cfg(self, topo: str, req: str, cfg: dict, provider_id: str):
        try:
            self._persist_worker_config(cfg, provider_id)
            if topo:
                self._busy_cfg_phase = "正在解密并解析拓扑文件…"
                t_llm = time.time()
                result = pipeline.generate_configs(
                    topo,
                    req,
                    config=cfg,
                    progress=lambda msg: setattr(self, "_busy_cfg_phase", msg),
                )
                llm_secs = time.time() - t_llm
                parts = [
                    f"【拓扑摘要】（LLM 调用耗时 {llm_secs:.0f}s）",
                    result.summary,
                    "",
                    "【生成的设备配置】",
                ]
                for dev in result.devices:
                    parts.append(f"===== {dev['name']} ({dev['type']}) =====")
                    parts.append(
                        "\n".join(dev["config"]) if dev["config"] else "(主机设备，无需配置)"
                    )
                    parts.append("")
                for w in result.warnings:
                    parts.append(f"[提示] {w}")
                self.q.put(("cfg_ok", "\n".join(parts).rstrip(), {"devices": result.devices}))
            else:
                data = nlp_parser.parse(req, offline=True)
                cli = cli_generator.generate_cli(data)
                text = (
                    "【快速模式：本地离线解析（未读取拓扑）】\n\n"
                    + "【解析得到的 JSON】\n"
                    + json.dumps(data, ensure_ascii=False, indent=2)
                    + "\n\n【生成的 CLI 配置】\n"
                    + cli
                )
                self.q.put(("cfg_ok", text, None))
        except BaseException as exc:
            _log.error("配置生成失败: %s", exc, exc_info=True)
            self.q.put(("cfg_err", _format_worker_error(exc)))

    # ---------- 输出 ----------
    def copy_output(self):
        text = self.out_text.get("1.0", END).strip()
        if not text:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set("已复制到剪贴板")

    # ---------- 导出 ----------
    def _default_export_dir(self, is_topo: bool) -> str:
        """导出对话框的**默认目录**（用户反馈：默认路径应跟随产物所在文件夹）。

        为什么不是笼统地给用户主目录：产物与它的导出报告放在一起才好溯源——
        排查问题时"这个 .pkt 是哪次生成、当时给了什么警告"应当在同一个文件夹里。

        * ① 拓扑信息 → ① 的 ``.pkt`` **所在文件夹**（``last_topo_out_path`` 的目录）；
        * ② 配置指令 → ② 选中的 ``.pkt`` **所在文件夹**（``topo_var`` 的目录）。
        * 都拿不到（例如还没生成过）→ 当前工作目录，交给对话框自己的记忆。

        返回空串时 Tk 会用对话框自己的上次位置，行为与改动前一致。
        """
        candidate = ""
        if is_topo:
            candidate = self.last_topo_out_path or ""
        else:
            candidate = self.topo_var.get().strip() or self.last_topo_out_path or ""
        if not candidate:
            return ""
        directory = os.path.dirname(os.path.abspath(candidate))
        return directory if os.path.isdir(directory) else ""

    def _ask_export_dir(self, title: str, is_topo: bool) -> str:
        """弹出"选择导出目录"对话框，并把默认目录定到产物所在文件夹。

        单独抽出来是为了让 mypy 看得见类型：``filedialog.askdirectory`` 的
        ``initialdir`` 是 ``str | None``，若用 ``**kwargs`` 展开一个
        ``dict[str, str]``，mypy 会报 arg-type（实测 4 处）。
        """
        default = self._default_export_dir(is_topo=is_topo)
        if default:
            return filedialog.askdirectory(title=title, initialdir=default) or ""
        return filedialog.askdirectory(title=title) or ""

    def _write_device_configs(self, out_dir: str, devices: list) -> tuple[int, list[str]]:
        """把每台设备的配置写成 ``<消毒设备名>.txt``，返回 ``(成功数, 失败清单)``。

        抽出来共用（①的拓扑报告与②的配置导出都要按设备落盘），因此
        "设备名消毒 / 重名去重 / LF 换行 / 单个失败不拖垮整批"这四条约束只有一份实现。
        """
        exported = 0
        failed: list[str] = []
        # 文件名去重（第三轮复核 A7）：消毒与截断会把不同设备名映射到同一个主干
        # （`PC/1` 与 `PC_1`、`///` 与 `***` 都 → `device`、超长名截断后相撞），
        # 而原实现对同名文件**静默覆盖**——磁盘上少一个文件，状态栏却仍报
        # "已导出 N 个文件"，用户以为配置齐了。这里改为追加 `-2`/`-3` 序号。
        used_stems: set[str] = set()
        for dev in devices:
            # 设备名来自 LLM 输出，必须消毒后再拼路径：否则形如 "..\\x" 的名字
            # 可以写到用户所选目录之外（评估缺陷 F-17/REQ-D-10）。
            safe = _safe_filename(str(dev.get("name", "")))
            safe = _dedupe_stem(safe, used_stems)
            content = "\n".join(dev["config"]) if dev.get("config") else "(主机设备，无需配置)"
            try:
                # `newline=""`：**不要让 Windows 文本模式把 \n 翻成 \r\n**。
                # 理由有两条：① 仓库的 `.gitignore`/卫生用例把 `.txt` 声明为 LF，
                # 导出的配置文本若与之一致，用户把试验产出放在仓库里就不会让门禁变红
                # （第十二轮交付后实测：`测试示例\1\配置文档.txt` 就这样绊倒了
                # `test_declared_lf_extensions_are_really_lf`）；② 设备配置是要粘进
                # CPT 的 CLI 的，LF 在跨平台复制/粘贴时不会夹带多余的 \r。
                with open(
                    os.path.join(out_dir, f"{safe}.txt"), "w", encoding="utf-8", newline=""
                ) as f:
                    f.write(content + "\n")
                exported += 1
            except OSError as exc:
                # 单个设备失败不应该让**其余设备**都导不出去（原先直接 return）
                _log.error("导出 %s 失败: %s", safe, exc)
                failed.append(f"{safe}: {exc}")
        return exported, failed

    def export_topology_report(self, out_dir: str | None = None, ask: bool = True) -> str | None:
        """导出①「生成拓扑」在输出栏留下的信息（用户反馈新增）。

        用户原话："功能① 的信息导出可以便于审查或溯源，以此来排查问题。"
        产出（写进 ``out_dir/<时间戳>-topology/`` 子目录，避免连续几次导出互相覆盖）：

        * ``生成信息.txt`` —— 输出栏的**全文**（成功行 / 跳过设备 / 警告 /
          架构质量建议 / 完整「拓扑规格 JSON」/ 下一步提示）；
        * ``config/<设备名>.txt`` —— 每台设备的配置（从规格 JSON 里取），
          便于逐台核对或直接粘进 CPT 的 CLI。

        只导出**已脱敏**的文本（``self.last_topo_text`` 来自界面写入路径），
        因此不会把 api_base 里的凭据写进文件。
        """
        if not self.last_topo_text.strip():
            if ask:
                messagebox.showinfo("无拓扑信息", "请先执行功能①「生成拓扑」。")
            return None
        if out_dir is None:
            # 显式分支而不是 **kwargs：Tk 的 askdirectory 签名要求 initialdir 为
            # str | None，展开一个 dict 会让 mypy 拿不到类型（实测 4 处 arg-type）。
            picked = self._ask_export_dir("选择导出目录（① 拓扑生成信息 + 每台设备配置）", True)
            if not picked:
                return None
            out_dir = picked
        stamp = time.strftime("%Y%m%d-%H%M%S")
        # 同一秒内连点两次会算出同一个时间戳目录，而那会**静默覆盖**上一次的导出
        # （与"设备名重名"同一个坑，第三轮复核 A7 的教训）。这里先按磁盘实际情况
        # 去重：目录已存在就追加 -2/-3。
        target = ""
        for suffix in range(1, 100):
            candidate = os.path.join(
                out_dir, f"{stamp}-topology" if suffix == 1 else f"{stamp}-topology-{suffix}"
            )
            if not os.path.exists(candidate):
                target = candidate
                break
        if not target:
            _log.error("同名导出目录过多，放弃本次导出: %s", out_dir)
            if ask:
                messagebox.showerror("导出失败", "同名导出目录过多，请更换目录或稍后重试。")
            return None
        failed: list[str] = []
        try:
            os.makedirs(os.path.join(target, "config"), exist_ok=True)
        except OSError as exc:
            _log.error("创建导出目录失败: %s", exc)
            if ask:
                messagebox.showerror("导出失败", f"无法创建目录：{exc}")
            return None
        try:
            with open(os.path.join(target, "生成信息.txt"), "w", encoding="utf-8", newline="") as f:
                f.write(self.last_topo_text.rstrip() + "\n")
        except OSError as exc:
            _log.error("写入生成信息失败: %s", exc)
            failed.append(f"生成信息.txt: {exc}")
        devices = list((self.last_topo_result or {}).get("devices") or [])
        exported, dev_failed = (
            self._write_device_configs(os.path.join(target, "config"), devices)
            if devices
            else (0, [])
        )
        failed += dev_failed
        if failed:
            if ask:
                messagebox.showerror(
                    "部分内容导出失败", f"失败 {len(failed)} 项：\n" + "\n".join(failed[:5])
                )
            self.status_var.set(f"导出有失败项（详见输出区）: {target}")
            self.badge_var.set("● 部分导出失败")
            return target
        self.status_var.set(f"已导出①的生成信息与 {exported} 台设备配置到: {target}")
        self.badge_var.set("● 已导出")
        return target

    def export_configs(self, out_dir: str | None = None, ask: bool = True):
        if not self.last_cfg_result:
            if ask:
                messagebox.showinfo(
                    "无可导出内容",
                    "请先在“生成配置指令”中生成配置。\n"
                    "（功能①的“生成拓扑”信息请用左边的“导出拓扑信息”按钮。）",
                )
            return None
        if out_dir is None:
            picked = self._ask_export_dir("选择导出目录（每台设备一个 .txt）", False)
            if not picked:
                return None
            out_dir = picked
        exported, failed = self._write_device_configs(out_dir, self.last_cfg_result["devices"])
        if failed:
            if ask:
                messagebox.showerror(
                    "部分设备导出失败",
                    f"成功 {exported} 个，失败 {len(failed)} 个：\n" + "\n".join(failed[:5]),
                )
            self.status_var.set(f"已导出 {exported} 个文件，{len(failed)} 个失败: {out_dir}")
            self.badge_var.set("● 部分导出失败")
            return out_dir
        self.status_var.set(
            f"已导出 {exported} 个文件到: {out_dir}" if exported else "没有可导出的设备"
        )
        return out_dir

    # ---------- 队列轮询（UI 线程更新） ----------
    def _show_result(self, text: str, result: dict | None, is_topo: bool):
        self.out_text.delete("1.0", END)
        self.out_text.insert("1.0", _redact_out(text))
        if is_topo:
            self.last_cfg_result = None
            self.last_topo_text = text
            self.last_topo_result = result
        else:
            self.last_cfg_result = result
            self.last_topo_text = ""
            self.last_topo_result = None
        self.status_var.set("✓ 生成完成")
        self.badge_var.set("● 就绪")

    def _poll_queue(self):
        try:
            while True:
                item = self.q.get_nowait()
                kind = item[0]
                try:
                    if kind == "topo_ok":
                        self._show_result(item[1], item[2], is_topo=True)
                        # 记下①的产物路径：导出①的信息时默认落到**它所在的文件夹**
                        # （用户反馈：默认路径跟随①的输出路径）
                        self.last_topo_out_path = item[3] if len(item) > 3 else ""
                        self._busy_topo = False
                    elif kind == "cfg_ok":
                        self._show_result(item[1], item[2], is_topo=False)
                        self._busy_cfg = False
                    elif kind == "topo_err":
                        self.out_text.insert(END, f"\n[错误-生成拓扑] {_redact_out(item[1])}\n")
                        self.status_var.set("出错（详见输出区）")
                        self.badge_var.set("● 出错")
                        self._busy_topo = False
                    elif kind == "cfg_err":
                        self.out_text.insert(END, f"\n[错误-生成配置] {_redact_out(item[1])}\n")
                        self.status_var.set("出错（详见输出区）")
                        self.badge_var.set("● 出错")
                        self._busy_cfg = False
                    elif kind == "err":  # 其它错误（如配置持久化失败）
                        self.out_text.insert(END, f"\n[错误] {_redact_out(item[1])}\n")
                        self.status_var.set("出错（详见输出区）")
                        self.badge_var.set("● 出错")
                    elif kind == "test_ok":
                        self._testing_connection = False
                        self.status_var.set(_redact_out(item[1]))
                    elif kind == "test_err":
                        self._testing_connection = False
                        self.out_text.insert(END, f"\n[错误] {_redact_out(item[1])}\n")
                        self.status_var.set("测试连接失败（详见输出区）")
                        self.badge_var.set("● 出错")
                    elif kind == "status":
                        self.status_var.set(_redact_out(item[1]))
                    elif kind == "models":
                        provider_id, models = item[1], item[2]
                        # 无论成功还是失败都必须解除闩锁，否则"刷新模型"永久失效
                        # （对抗式复核 A10：原先只在成功分支之外无人复位）
                        self._refreshing_models = False
                        if self._current_provider_id() == provider_id:
                            self.model_box.configure(values=models)
                            if models and self.model_var.get() not in models:
                                self.model_var.set(models[0])
                            self.status_var.set(f"✓ 已刷新模型列表（{len(models)} 个）")
                    elif kind == "model_err":
                        # 失败路径同样要解除闩锁（第三轮复核 A6：原先只有成功分支
                        # `models` 复位，一次失败后按钮永久失效——Ollama 没启动时
                        # 这是最常见的状态，"刷新模型"从此按不动）
                        self._refreshing_models = False
                        self.status_var.set(f"拉取模型列表失败: {_redact_out(item[1])}")
                    else:
                        raise ValueError(f"未知的消息类型: {kind!r}")
                except Exception as exc:
                    self.out_text.insert(END, f"\n[内部错误] 处理结果失败: {_redact_out(exc)}\n")
                    self.status_var.set("出错（详见输出区）")
                    self.badge_var.set("● 出错")
                    self._busy_topo = False
                    self._busy_cfg = False
                    self._refreshing_models = False
                    self._testing_connection = False
        except queue.Empty:
            pass
        finally:
            if not self._busy_topo:
                self.gen_topo_btn.config(state="normal")
                self.topo_progress.stop()
                self.topo_progress.grid_remove()
            if not self._busy_cfg:
                self.gen_cfg_btn.config(state="normal")
                self.cfg_progress.stop()
                self.cfg_progress.grid_remove()
            # 窗口销毁后 after 会抛 TclError，属预期情况
            with contextlib.suppress(tk.TclError):
                self._poll_after = self.root.after(120, self._poll_queue)

    def _tick_busy(self):
        """任一功能忙碌时每秒刷新状态：功能 + 阶段 + 已用时间；超时给慢速提示。"""
        if not (self._busy_topo or self._busy_cfg):
            return
        parts = []
        if self._busy_topo:
            parts.append(
                f"生成拓扑 {int(time.time() - self._busy_topo_start)}s（{self._busy_topo_phase}）"
            )
        if self._busy_cfg:
            parts.append(
                f"生成配置 {int(time.time() - self._busy_cfg_start)}s（{self._busy_cfg_phase}）"
            )
        self.status_var.set("生成中… " + " | ".join(parts))
        if (
            not self._warned_slow
            and (self._busy_topo or self._busy_cfg)
            and max(
                time.time() - self._busy_topo_start if self._busy_topo else 0,
                time.time() - self._busy_cfg_start if self._busy_cfg else 0,
            )
            >= 180
        ):
            self._warned_slow = True
            self.out_text.insert(
                END,
                "\n[提示] 耗时已超过 3 分钟，可能网络/代理不畅；错误会显示在本区域，不会卡住界面。\n",
            )
        with contextlib.suppress(tk.TclError):
            self._tick_after = self.root.after(1000, self._tick_busy)


# ---------- 自检模式（验证打包产物 / 无界面回归） ----------
class SelfTestReport:
    """自检结果收集器：每项检查记录**真实布尔值**，任一失败即整体失败。

    设计要点（对应评估缺陷 F-01/F-02）：

    - 检查结果是 ``bool``，而不是被格式化进字符串、永远为真的字面量；
    - ``SKIP`` 只在"源码运行"时被容忍（夹具不在 bundle 目录）；
      **打包产物（frozen）缺少必需资源一律计为 FAIL**，因为 `--add-data` 必须打入；
    - 失败项汇总后由 ``main()`` 转为非零退出码，构建脚本才能真正拦截坏包。
    """

    def __init__(self) -> None:
        self._lines: list[str] = []
        self.failures: list[str] = []

    def info(self, text: str) -> None:
        """记录一条不计入成败的观察值。"""
        self._lines.append(text)

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        """记录一项检查；``ok`` 为 False 时计入失败列表。"""
        suffix = f"  {detail}" if detail else ""
        self._lines.append(f"{name}={'PASS' if ok else 'FAIL'}{suffix}")
        if not ok:
            self.failures.append(name)
        return ok

    def skip(self, name: str, reason: str) -> None:
        """记录一项被跳过的检查（不计入失败）。"""
        self._lines.append(f"{name}=SKIP  {reason}")

    @property
    def ok(self) -> bool:
        return not self.failures

    def render(self) -> str:
        tail = (
            "RESULT=PASS (全部检查通过)"
            if self.ok
            else f"RESULT=FAIL ({len(self.failures)} 项失败: {', '.join(self.failures)})"
        )
        head = [f"selftest_frozen={bool(getattr(sys, 'frozen', False))}", ""]
        return "\n".join(head + self._lines + ["", tail])


def run_selftest() -> tuple[str, bool]:
    """无界面跑核心链路。

    Returns:
        ``(report_text, ok)``。``ok`` 为 False 时调用方**必须**以非零退出码结束，
        否则构建脚本无法拦截坏包（这正是评估缺陷 F-01 的根因）。
    """
    rep = SelfTestReport()

    # --- 配置层 ---
    cfg_path = app_config.config_path()
    cfg = app_config.load_app_config(cfg_path)
    rep.info(f"config_path={cfg_path}")
    rep.info(f"api_key_configured={bool(cfg.get('api_key'))}")
    # 报告会写到 exe 同目录的 selftest.txt（并 print 到 stdout），因此 api_base 必须
    # 先脱敏：用户可能把凭据写在地址里（`?api_key=…`），而这是唯一一个
    # 不经过 `_redact_out` 的明文落盘口（第五轮复核 B6）。
    rep.info(f"api_base={logging_setup.redact(str(cfg.get('api_base') or ''))}")
    rep.info(f"provider={cfg.get('provider')}")

    # --- API 提供商注册表 ---
    providers = api_providers.provider_ids()
    rep.check("providers_ok", len(providers) > 0, f"count={len(providers)}")
    models = api_providers.models_for("deepseek")
    rep.check("deepseek_models_ok", bool(models), f"models={models}")

    # 临时目录：不再把自检产物写进 exe/项目目录（原实现会污染发布目录）
    scratch = tempfile.mkdtemp(prefix="ans_selftest_")
    try:
        # --- 能力2：离线生成拓扑（不依赖 LLM）---
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch", "config": ["hostname SW1", "vlan 10", "exit"]},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                }
            ],
        }
        tmp_pkt = os.path.join(scratch, "topo.pkt")
        topology_builder.build_pkt(spec, out_path=tmp_pkt)
        check = topology_builder.verify_pkt(tmp_pkt)
        gen_names = [d["name"] for d in check["devices"]]
        rep.check(
            "topo_gen_ok",
            gen_names == ["SW1", "PC1"] and len(check["links"]) == 1,
            f"devices={gen_names} links={len(check['links'])}",
        )

        # --- 模板银行校验（打包回归防护：Server/3560 模板必须随 exe 打入）---
        bank = topology_builder._bank_templates()
        bank_ok = "server-pt" in bank and "3560-24ps" in bank
        rep.check("templates_ok", bank_ok, f"templates={sorted(bank.keys())}")
        if bank_ok:
            srv_spec = {
                "devices": [
                    {"name": "SRV1", "type": "server"},
                    {"name": "CoreSW", "type": "switch", "model": "3560-24PS"},
                ],
                "links": [],
            }
            srv_pkt = os.path.join(scratch, "srv.pkt")
            topology_builder.build_pkt(srv_spec, out_path=srv_pkt)
            srv_check = topology_builder.verify_pkt(srv_pkt)
            types = {d["type"] for d in srv_check["devices"]}
            rep.check(
                "server_3560_ok",
                "Server" in types and "MultiLayerSwitch" in types,
                f"types={sorted(types)}",
            )

        # --- 分层布局引擎（打包回归防护：布局代码与资源必须可用）---
        # 用一个最小三层场景验证布局质量下限：交叉数为 0 且无设备重叠。
        layout_spec = {
            "devices": [
                {"name": "ISP1", "type": "router"},
                {"name": "CoreSW", "type": "switch", "model": "3560-24PS"},
                {"name": "SW1", "type": "switch", "model": "2960-24TT"},
                {"name": "SW2", "type": "switch", "model": "2960-24TT"},
                {"name": "PC1", "type": "pc"},
                {"name": "PC2", "type": "pc"},
            ],
            "links": [
                {"src": "ISP1", "dst": "CoreSW"},
                {"src": "CoreSW", "dst": "SW1"},
                {"src": "CoreSW", "dst": "SW2"},
                {"src": "SW1", "dst": "PC1"},
                {"src": "SW2", "dst": "PC2"},
            ],
        }
        layout_positions = layout.compute_layout(layout_spec)
        crossings = layout.count_link_crossings(layout_spec, layout_positions)
        overlaps = len(layout.overlapping_pairs(layout_positions))
        rep.check(
            "layout_ok",
            crossings == 0 and overlaps == 0,
            f"crossings={crossings} overlaps={overlaps} "
            f"tiers={len({y for _x, y in layout_positions.values()})}",
        )

        # --- 能力1：离线快速模式（不依赖 API）---
        data = nlp_parser.parse("两台PC连到交换机，划分VLAN 10", offline=True)
        cli = cli_generator.generate_cli(data)
        rep.check("offline_cli_ok", "end" in cli and "exit" in cli)

        # --- 能力1：拓扑解密（内置夹具：真实 .pkt 加密容器 + 自造拓扑内容）---
        # 该夹具现在是**包资源**（resources/fixtures/），源码运行与打包运行都能取到，
        # 因此"缺失"在任何模式下都是失败，不再需要 SKIP 分支。
        fx = paths.fixtures_dir() / "sample_topology.pkt"
        if fx.is_file():
            tdata, _summary = topology_reader.load_topology(str(fx))
            read_names = [d["name"] for d in tdata["devices"]]
            rep.check("topo_read_ok", len(read_names) == 4, f"devices={read_names}")
        else:
            rep.check("topo_read_ok", False, f"缺少内置兼容性夹具: {fx}")

        # --- XML 实体防御（打包自证：冻结态下 defusedxml 必须真的生效）---
        # 只"间接读到包内夹具"不足以证明加固存在——它只能证明解析器能工作。
        # 这里写入一个真实的外部实体（XXE）文件，走 topology_reader 的正式入口：
        # 必须被拒绝，且同一进程里的正常 XML 仍能解析（避免"解析器坏了也算通过"）。
        valid_parsed = False
        try:
            xml_safe.fromstring("<a>ok</a>")
            valid_parsed = True
        except Exception:
            valid_parsed = False
        evil_file = os.path.join(scratch, "evil.xml")
        with open(evil_file, "w", encoding="utf-8") as f:
            f.write(
                '<?xml version="1.0"?>\n'
                '<!DOCTYPE a [<!ENTITY xxe SYSTEM "file:///C:/Windows/win.ini">]>\n'
                "<a>&xxe;</a>\n"
            )
        xxe_blocked = False
        try:
            topology_reader.load_topology(evil_file)
        except Exception as exc:  # 预期 ValueError（包装自 DefusedXmlException）
            xxe_blocked = "实体" in str(exc)
        rep.check(
            "xml_hardening_ok",
            valid_parsed and xxe_blocked,
            f"valid_parsed={valid_parsed} xxe_blocked={xxe_blocked}",
        )

        # --- 配置读写往返 ---
        tmp_cfg = os.path.join(scratch, "_selftest_config.json")
        app_config.save_app_config({"api_key": "sk-test", "provider": "deepseek"}, tmp_cfg)
        loaded = app_config.load_app_config(tmp_cfg)
        rep.check("config_roundtrip", loaded.get("api_key") == "sk-test")
    finally:
        shutil.rmtree(scratch, ignore_errors=True)

    return rep.render(), rep.ok


def _resolve_theme(root: tb.Window) -> str:
    """在**真实窗口**上确定并应用暗色主题，返回最终使用的主题名。

    顺序：先取 ``theme_names()`` 里正式列出的候选（2.x 为 ``bootstrap-dark``）；
    若都不在列表里，再逐个 ``theme_use`` 试一次并吞掉 ``TclError``——
    因为 2.x 把 ``darkly`` 这类旧名保留为**隐藏别名**（可 theme_use，但不列举）。
    宁可退到旧别名也要把界面开起来，同时由调用方留下 warning。
    """
    names = set(root.style.theme_names())
    for candidate in _THEME_CANDIDATES:
        if candidate in names:
            root.style.theme_use(candidate)
            return candidate
    for candidate in _THEME_CANDIDATES:
        try:
            root.style.theme_use(candidate)
            return candidate
        except tk.TclError:
            continue
    return str(root.style.theme.name)


def _default_geometry(root: tb.Window) -> str:
    """按**内容自然尺寸**给出默认窗口几何，并夹在当前屏幕可用区域内。

    为什么不能写死尺寸（对抗式复核 A5）：窗口内容自然高度约 1200+ px，而原实现
    写死 ``1180x1000``，于是**共享输出区被压成一条 4px 的横带**——而 README 声称
    "报错会显示在输出区"、``--gui-smoke`` 又报告 "输出区已渲染"（它用的是自然尺寸，
    与产品默认尺寸不一致）。现在两者走同一段逻辑：

    * 默认尺寸 = 内容自然尺寸（在常见屏幕上输出区完整可见）；
    * 屏幕装不下时按屏幕收缩，并给输出区留出最小可用高度（见 `_MIN_OUT_TEXT_H`）；
    * 仍然保持可自由缩放。
    """
    root.update_idletasks()
    need_w = root.winfo_reqwidth()
    need_h = root.winfo_reqheight()
    screen_w = root.winfo_screenwidth()
    screen_h = root.winfo_screenheight()
    # 屏幕上限：留出任务栏与窗口边框的空间
    max_w = max(900, screen_w - 80)
    max_h = max(600, screen_h - 120)
    width = min(need_w, max_w)
    height = min(need_h, max_h)
    x = max(0, (screen_w - width) // 2)
    y = max(0, (screen_h - height) // 3)
    return f"{width}x{height}+{x}+{y}"


def _create_root() -> tb.Window:
    """创建主窗口并应用可用的暗色主题。

    不依赖 ``ttkbootstrap.__version__``（打包后可能取不到），而是**在窗口上实测**
    可用主题名；这样源码运行、打包运行、1.x 与 2.x 都走同一条判定路径。
    """
    root = tb.Window(title=APP_TITLE)
    used = _resolve_theme(root)
    if used != _THEME_CANDIDATES[0]:
        _log.warning("首选主题 %s 不可用，已使用 %s", _THEME_CANDIDATES[0], used)
    return root


def _write_smoke_report(report: str) -> bool:
    """写出 GUI 冒烟报告，返回是否成功。

    报告是构建门禁的输入：写不出去就等于门禁失效，调用方必须据此判失败
    （只读目录下若抛未处理异常，windowed 引导器会弹**模态**框并永不退出，
    而 build_exe.ps1 在等它 —— 对抗式复核 D-1）。
    """
    out = os.path.join(app_config.get_app_dir(), "gui_smoke.txt")
    try:
        with open(out, "w", encoding="utf-8") as f:
            f.write(report + "\n")
    except OSError as exc:
        _log.warning("无法写入 GUI 冒烟报告 %s: %s", out, exc)
        print(f"[警告] 无法写入 GUI 冒烟报告 {out}: {exc}", file=sys.stderr)
        return False
    return True


def gui_smoke() -> int:
    """GUI 冒烟：按**产品默认几何**创建窗口、验证渲染，并写出报告。

    关键：这里必须用与 `main()` 相同的 `_default_geometry()`，否则"自检通过"
    与"用户实际看到的样子"可以是两回事（对抗式复核 A5 就是这么漏掉输出区被压扁的）。
    新增断言：共享输出区必须**真的可用**（高度 ≥ `_MIN_OUT_TEXT_H`）。
    """
    _enable_dpi_awareness()
    root = _create_root()
    try:
        app = NetConfigGenApp(root)
        root.minsize(900, 600)
        root.geometry(_default_geometry(root))
        root.update_idletasks()
        root.update()
        out_h = app.out_text.winfo_height()
        ok = root.winfo_ismapped() and app.out_text.winfo_width() > 50 and out_h >= _MIN_OUT_TEXT_H
        report = (
            f"gui_smoke window={root.winfo_width()}x{root.winfo_height()} "
            f"theme={root.style.theme.name} "
            f"out_text={app.out_text.winfo_width()}x{out_h} ok={ok}"
        )
        if not _write_smoke_report(report):
            return 1
        return 0 if ok else 1
    finally:
        with contextlib.suppress(tk.TclError):
            root.destroy()


def _enable_dpi_awareness() -> None:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass


def _run_headless(mode: str, func: Callable[[], int]) -> int:
    """执行无界面子模式，并把任何未预期异常转成非零退出码。

    打包后的 windowed 引导器遇到未处理异常会弹出**模态**错误框并且永不退出，
    而 ``build_exe.ps1`` 用 ``Start-Process -Wait`` 等待 → 构建脚本无限挂起
    （对抗式复核 D-1）。因此这里兜住一切，只返回退出码。
    """
    try:
        return func()
    except Exception:
        _log.exception("%s 执行失败", mode)
        print(f"[错误] {mode} 执行失败，详见日志", file=sys.stderr)
        return 1


def main() -> None:
    _enable_dpi_awareness()
    # 日志初始化（REQ-D-08）：打包运行无控制台，自动落到应用目录的日志文件
    log_file = logging_setup.setup_logging()
    logging_setup.get_logger(__name__).info(
        "启动：frozen=%s config=%s log=%s",
        paths.is_frozen(),
        app_config.config_path(),
        log_file,
    )
    if "--selftest" in sys.argv:
        try:
            report, ok = run_selftest()
        except Exception:
            # 自检自身崩溃也算失败：绝不能以 0 退出并把坏包放进 dist/
            _log.exception("自检执行失败")
            print("[错误] 自检执行失败，详见日志", file=sys.stderr)
            sys.exit(1)
        out = os.path.join(app_config.get_app_dir(), "selftest.txt")
        try:
            with open(out, "w", encoding="utf-8") as f:
                f.write(report + "\n")
        except OSError as exc:
            # 报告写不出去不应掩盖真实结论：退出码仍以 ok 为准
            print(f"[警告] 无法写入自检报告 {out}: {exc}", file=sys.stderr)
        print(report)
        # 关键：失败必须以非零退出码结束，否则 build_exe.ps1 无法拦截坏包。
        sys.exit(0 if ok else 1)
    if "--gui-smoke" in sys.argv:
        sys.exit(_run_headless("--gui-smoke", gui_smoke))
    root = _create_root()
    # 先构建界面，再按**内容自然尺寸**决定窗口大小（顺序不能反：内容建好前
    # 请求尺寸只有 200x200，会被 minsize 夹到远小于内容的尺寸）
    NetConfigGenApp(root)
    root.minsize(900, 600)
    root.geometry(_default_geometry(root))
    root.mainloop()


if __name__ == "__main__":
    main()
