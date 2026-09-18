"""整合版 GUI 测试：两个功能区块独立（互不串联）。

关于 Tk 窗口的创建方式（重要）
------------------------------
**每个测试方法各建一个 Tk 根窗口会不稳定**：Tkinter 在同一进程内反复
创建/销毁 Tcl 解释器时，Tcl 库初始化会间歇性失败（表现为
``Can't find a usable init.tcl`` 或 ``invalid command name "tcl_findLibrary"``）。
实测原先"每个用例 setUp 建窗"的写法 5 次连跑中会出现 1~2 个用例被跳过。

因此这里改为 **每个测试类共用一个 Tk 根窗口**（``setUpClass``/``tearDownClass``），
每个用例只在 ``setUp`` 中重置业务状态。这样既消除了抖动，也更快。

无图形环境下（headless CI）通过 ``setUpClass`` 抛 ``SkipTest`` 整体跳过，
而不是让整个测试套件报错（REQ-D-12）。
"""

from __future__ import annotations

import atexit
import contextlib
import tempfile
import unicodedata
import unittest
import warnings
from pathlib import Path
from typing import ClassVar
from unittest import mock

# 导入阶段就要能容错：如果 runner 的 Python 没有编入 tkinter（部分 Linux 环境如此），
# `import ttkbootstrap` 会在**收集阶段**直接 ImportError，而"无图形则跳过"的逻辑在
# setUpClass 里——那样整份测试文件会变成 error 而不是 skip（对抗式复核"未能确认"项 ①）。
#
# 第五轮复核补充：`import tkinter` 原先写在 try **外面**，于是"没有 tkinter"的环境
# 依然会在收集阶段 error（exit 2），与上面的注释和文档承诺不符——现在一并放进 try。
try:
    import tkinter as tk

    import ttkbootstrap as tb

    from ai_network_suite import (
        cli_generator,
        config_scenarios,
        gui_app,
        layout,
        topology_scenarios,
    )
except ImportError as _exc:  # pragma: no cover - 取决于运行环境
    tk = None  # type: ignore[assignment]
    tb = None  # type: ignore[assignment]
    gui_app = None  # type: ignore[assignment]
    _IMPORT_ERROR: Exception | None = _exc
else:
    _IMPORT_ERROR = None

#: 主题名不再硬编码：与产品代码共用同一解析结果（否则测试会用旧别名，
#: 顺带把上游的 DeprecationWarning 引进测试输出）。
THEME = gui_app.THEME if gui_app is not None else "bootstrap-dark"

# ---------------------------------------------------------------------------
# 整个测试模块共用**唯一**一个 Tk 根窗口
# ---------------------------------------------------------------------------
# Tkinter 在同一进程内多次创建/销毁 Tcl 解释器时，初始化会间歇性失败
# （``Can't find a usable init.tcl`` / ``invalid command name "tcl_findLibrary"``）。
# 实测"每个用例建窗"与"每个测试类建窗"都会让部分用例随机被跳过；
# 只有"全模块一个根窗口"才稳定。因此这里用模块级惰性单例。
_root: tb.Window | None = None
_app: gui_app.NetConfigGenApp | None = None


def _shared_app() -> gui_app.NetConfigGenApp:
    """返回模块级共享的 App 实例；首次调用时创建 Tk 根窗口。"""
    global _root, _app
    if gui_app is None or tb is None:
        raise unittest.SkipTest(f"环境缺少 tkinter/ttkbootstrap: {_IMPORT_ERROR}")
    if _app is None:
        _root = tb.Window(themename=THEME)
        _app = gui_app.NetConfigGenApp(_root)
        _root.update_idletasks()
        _root.update()
        atexit.register(_destroy_shared)
    return _app


def _destroy_shared() -> None:
    """进程退出前清理：停掉 after 循环并销毁窗口，避免 Tk 报错污染 stderr。"""
    global _root, _app
    if _app is not None:
        for attr in ("_poll_after", "_tick_after"):
            handle = getattr(_app, attr, None)
            if handle and _root is not None:
                with contextlib.suppress(Exception):
                    _root.after_cancel(handle)
        for name in ("topo_progress", "cfg_progress"):
            bar = getattr(_app, name, None)
            if bar is not None:
                with contextlib.suppress(Exception):
                    bar.stop()
    if _root is not None:
        with contextlib.suppress(Exception):
            _root.destroy()
    _root = None
    _app = None


class _AppTestCase(unittest.TestCase):
    """共用模块级 Tk 根窗口的 GUI 测试基类。"""

    root: tb.Window
    app: gui_app.NetConfigGenApp

    @classmethod
    def setUpClass(cls):
        try:
            cls.app = _shared_app()
        except Exception as exc:
            raise unittest.SkipTest(f"无可用图形环境，跳过 GUI 测试: {exc}") from exc
        cls.root = _root

    def setUp(self):
        """每个用例前重置业务状态（不重建窗口）。"""
        self.app._busy_topo = False
        self.app._busy_cfg = False
        self.app._busy_topo_phase = ""
        self.app._busy_cfg_phase = ""
        self.app._testing_connection = False
        self.app._refreshing_models = False
        self.app.last_cfg_result = None
        # 下拉预设与需求框是**共享窗口上的状态**：上个用例选过的模板会留给下个用例，
        # 于是用例之间会互相影响（例如"选了自定义"让后面的空需求用例失去意义）。
        # 这里统一回到启动态——默认预设 + 默认提示词已填进框里。
        self.app.config_scenario_var.set(config_scenarios.DEFAULT_CONFIG_SCENARIO)
        self.app._on_config_scenario_selected()

    def _fill_reqs(self):
        self.app.topo_req_text.delete("1.0", "end")
        self.app.topo_req_text.insert("1.0", "需求")
        self.app.req_text.delete("1.0", "end")
        self.app.req_text.insert("1.0", "需求")
        self.app.api_base_var.set("http://x/v1")


class TestTwoSections(_AppTestCase):
    def test_both_buttons_exist(self):
        self.assertIsNotNone(self.app.gen_topo_btn)
        self.assertIsNotNone(self.app.gen_cfg_btn)
        self.assertIsNotNone(self.app.topo_req_text)
        self.assertIsNotNone(self.app.req_text)

    def test_each_busy_flag_guards_own_button(self):
        self._fill_reqs()
        with mock.patch("ai_network_suite.gui_app.threading.Thread"):
            # 生成拓扑忙碌 -> 生成拓扑被拦，生成配置不受影响
            self.app._busy_topo = True
            self.app.on_gen_topo()
            self.app.on_gen_cfg()
            self.assertTrue(self.app._busy_topo)
            self.assertTrue(self.app._busy_cfg)  # 配置流程正常启动
            # 生成配置忙碌 -> 生成配置被拦
            self.app._busy_cfg = True
            self.app._busy_topo = False
            self.app.on_gen_cfg()
            self.app.on_gen_topo()
            self.assertTrue(self.app._busy_topo)  # 拓扑流程正常启动
            self.assertTrue(self.app._busy_cfg)

    def test_no_cross_trigger(self):
        """执行任一功能不应触发另一个功能（无串联）。"""
        self._fill_reqs()
        with mock.patch("ai_network_suite.gui_app.threading.Thread") as thr:
            self.app.on_gen_topo()
            self.assertTrue(self.app._busy_topo)
            self.assertFalse(self.app._busy_cfg)
            self.app._busy_topo = False
            self.app.on_gen_cfg()
            self.assertFalse(self.app._busy_topo)
            self.assertTrue(self.app._busy_cfg)
        self.assertEqual(thr.call_count, 2)


class TestGuiSafety(_AppTestCase):
    """界面层的安全与健壮性（不是功能正确性，是可被利用/被误用面）。"""

    def test_safe_filename_strips_path_separators(self):
        """设备名含路径分隔符时不得逃出导出目录（REQ-D-10）。"""
        self.assertEqual(gui_app._safe_filename("..\\..\\evil"), "evil")
        self.assertEqual(gui_app._safe_filename("../../evil"), "evil")
        self.assertNotIn("/", gui_app._safe_filename("a/b"))
        self.assertNotIn("\\", gui_app._safe_filename("a\\b"))
        self.assertNotIn("..", gui_app._safe_filename(".."))

    def test_safe_filename_keeps_normal_names(self):
        self.assertEqual(gui_app._safe_filename("SW1"), "SW1")
        self.assertEqual(gui_app._safe_filename("核心交换机"), "核心交换机")

    def test_safe_filename_has_fallback(self):
        self.assertEqual(gui_app._safe_filename("", fallback="device"), "device")
        self.assertEqual(gui_app._safe_filename("..."), "device")

    def test_safe_filename_is_length_limited(self):
        """超长设备名必须被截断（第二轮复核 A16）。

        Windows 单段文件名上限约 255 字符，超长会让 `open` 抛 `OSError Errno 22`——
        而导出循环原先直接 `return`，导致**其余设备一个都导不出去**。
        """
        long_name = "A" * 300
        safe = gui_app._safe_filename(long_name)
        self.assertLessEqual(len(safe), gui_app._MAX_FILENAME_STEM)
        self.assertTrue(safe)

    def test_safe_filename_result_is_really_writable(self):
        """不只断言"小于常量"——真的把它落到文件系统上（第三轮复核 G4）。

        原用例只写 ``assertLessEqual(len(safe), _MAX_FILENAME_STEM)``，属于**自指**
        断言：把常量改成 100000 它照样通过，而超长名字在 Windows 上会让
        ``open`` 抛 ``OSError Errno 22``（正是第二轮 A16 修的那个坑）。
        这里同时钉住"低于操作系统上限"与"确实写得进去"。
        """
        with tempfile.TemporaryDirectory(prefix="ans_gui_name_") as d:
            for name in ("A" * 300, "B" * 5000, "PC/" + "C" * 400):
                safe = gui_app._safe_filename(name)
                with self.subTest(length=len(name)):
                    self.assertLessEqual(len(safe), 255, "文件名主干必须低于文件系统的单段上限")
                    target = Path(d) / f"{safe}.txt"
                    target.write_text("ok", encoding="utf-8")
                    self.assertEqual(target.read_text(encoding="utf-8"), "ok")

    def test_dedupe_stem_prevents_silent_overwrite(self):
        """消毒后同名的主干必须各自成文件（第三轮复核 A7）。

        真实场景：``PC/1`` 与 ``PC_1``、``///`` 与 ``***`` 都会消毒成同一个主干，
        而 ``open(..., "w")`` 静默覆盖 → 状态栏报"已导出 4 个文件"，磁盘上只有 3 个。
        """
        used: set[str] = set()
        stems = [
            gui_app._dedupe_stem(gui_app._safe_filename(n), used)
            for n in ("PC/1", "PC_1", "///", "***", "device")
        ]
        self.assertEqual(len(set(stems)), len(stems), f"主干出现重复: {stems}")
        self.assertEqual(stems[0], "PC_1")
        self.assertEqual(stems[2], "device")

    def test_export_writes_one_file_per_device_even_with_colliding_names(self):
        """同名消毒结果的设备必须各写一个文件（端到端版 A7 回归）。"""
        self.app.last_cfg_result = {
            "devices": [
                {"name": "PC/1", "types": "pc", "config": ["hostname A"]},
                {"name": "PC_1", "types": "pc", "config": ["hostname B"]},
                {"name": "///", "types": "pc", "config": ["hostname C"]},
                {"name": "***", "types": "pc", "config": ["hostname D"]},
            ]
        }
        with tempfile.TemporaryDirectory(prefix="ans_gui_export_") as d:
            with mock.patch.object(gui_app.filedialog, "askdirectory", return_value=d):
                gui_app.NetConfigGenApp.export_configs(self.app)
            files = sorted(p.name for p in Path(d).glob("*.txt"))
        self.assertEqual(len(files), 4, f"应导出 4 个文件，实际 {files}")
        self.assertEqual(len(set(files)), 4)
        self.assertIn("PC_1.txt", files)
        self.assertIn("PC_1-2.txt", files)
        self.assertIn("device.txt", files)
        self.assertIn("device-2.txt", files)

    def test_output_area_min_height_has_an_absolute_anchor(self):
        """输出区最小可用高度的阈值必须有绝对锚点（第三轮复核 G2）。

        原用例断言 ``_MIN_OUT_TEXT_H - 1``（同比缩放），把常量改成 0 它照样通过——
        于是"输出区被压成 4px"这个 A5 回归的防线可以被静默关闭
        （CI 里的 GUI 冒烟又是 continue-on-error，不阻断）。
        """
        self.assertGreaterEqual(
            gui_app._MIN_OUT_TEXT_H, 100, "输出区最小高度被设得过小，等于没有防线"
        )
        self.assertLessEqual(gui_app._MIN_OUT_TEXT_H, 400, "阈值过大反而会误判正常窗口")

    def test_config_text_is_not_corrupted_by_redaction(self):
        """脱敏不能改坏生成的 IOS 配置（第五轮 B2 / 第八轮 F-1）。

        界面输出区与"复制"按钮都会过 ``_redact_out``，而 ``gui_app`` 导出 ``.txt``
        写的是**原样**的 ``dev["config"]``（``gui_app.py`` 的导出循环）——只要
        ``redact`` 改动配置里的任意一行，界面显示与导出文件就不一致，用户复制到
        CPT 里的内容就是错的。

        第八轮 F-1 的实例：``SK-Distribution-Access-Switch-01``（本体 29 字符）
        被"本体 ≥24 即掩"的判据整段掩成 ``***``。此处走**真实产品路径**
        （``cli_generator.generate_cli``）而不是手写字符串，避免用例与实现脱节。
        """
        spec = {
            "devices": [
                {"name": "SK-Distribution-Access-Switch-01", "type": "switch"},
                {"name": "SK-Core-SW1", "type": "switch"},
                {"name": "SK-INFRASTRUCTURE-SW-01", "type": "switch"},
                {"name": "PC1", "type": "pc"},
            ],
            "interfaces": [
                {"device": "SK-Core-SW1", "port": "Gi0/1", "vlan": 10, "ip": None},
                {"device": "SK-INFRASTRUCTURE-SW-01", "port": "Gi0/3", "vlan": 10, "ip": None},
                {
                    "device": "SK-Distribution-Access-Switch-01",
                    "port": "Gi0/2",
                    "vlan": 10,
                    "ip": None,
                },
            ],
            "connections": [
                {
                    "src": "SK-Core-SW1",
                    "src_port": "Gi0/1",
                    "dst": "SK-Distribution-Access-Switch-01",
                    "dst_port": "Gi0/2",
                },
            ],
        }
        exported = cli_generator.generate_cli(spec)
        shown = gui_app._redact_out(exported)
        self.assertEqual(shown, exported, "界面显示的配置与导出的 .txt 不一致（脱敏改坏了配置）")
        for name in ("SK-Distribution-Access-Switch-01", "SK-INFRASTRUCTURE-SW-01"):
            self.assertIn(name, shown, f"设备名 {name} 被脱敏吃掉")

        config = "\n".join(
            [
                "hostname SK-CORE-SW1",
                "hostname SK-Distribution-Access-Switch-01",
                "enable secret 5 $1$abcd$EFGH",
                "interface FastEthernet0/1",
                " switchport mode access",
                "username admin password 7 0822455D0A16",
                "! risk- assessment note",
            ]
        )
        self.assertEqual(gui_app._redact_out(config), config, "配置文本被脱敏改坏了")
        # 但真正的密钥形态仍然要掩掉
        secret = "sk-live-9f3a2b7c8d1e4f5a6b0c"
        self.assertNotIn(secret, gui_app._redact_out(f"k={secret}"))

    def test_selftest_report_does_not_leak_api_base_credentials(self):
        """自检报告是唯一不经 `_redact_out` 的明文落盘口（第五轮 B6 / 第九轮 Q-1②）。

        报告会写进 exe 同目录的 `selftest.txt` 并 print 到 stdout，因此 `api_base`
        里的凭据必须先脱敏。（这里打桩"已保存的配置"来注入凭据。）

        第九轮 Q-1 实测过一条**真实泄漏**：交付 exe 的 `--selftest` 把
        `api_base=https://sk-live-abcdef0123456789.host.example/v1`（字母在前、
        每段都"像词"的形态）**原样**写进了 `dist\\selftest.txt`——因为当时的判据
        把这种形态当成了设备名。这里把该形态与另外几种一起钉住。
        """
        for secret in (
            "sk-live-9f3a2b7c8d1e4f5a6b0c",
            "sk-live-abcdef0123456789",
            "sk-proj-abcdefg1234567",
            "sk_test_51H8xYzAbCdEfGhIjKlMnOpQr",
            "sk-ant-api03-" + "A" * 40,
        ):
            with self.subTest(secret=secret[:30]):
                with mock.patch.object(
                    gui_app.app_config,
                    "load_app_config",
                    return_value={
                        "api_base": f"https://h/v1?api_key={secret}",
                        "api_key": "",
                        "provider": "deepseek",
                    },
                ):
                    report, _ok = gui_app.run_selftest()
                self.assertIn("api_base=", report, "报告里应仍有一行 api_base")
                self.assertNotIn(secret, report, "自检报告里出现了凭据原文")
                # 更强的判据（第七轮验收 B-11）：那一行必须**确实被掩码**，而不是因为
                # 其它检查失败、报告提前结束才恰好没出现。
                api_lines = [ln for ln in report.splitlines() if ln.startswith("api_base=")]
                self.assertEqual(len(api_lines), 1, f"api_base 行异常: {api_lines}")
                self.assertIn("***", api_lines[0], f"api_base 未被脱敏: {api_lines[0]}")
        # 主机名里的 Key（netloc 形态）同样不能落盘
        netloc_secret = "sk-live-abcdef0123456789"
        with mock.patch.object(
            gui_app.app_config,
            "load_app_config",
            return_value={
                "api_base": f"https://{netloc_secret}.host.example/v1",
                "api_key": "",
                "provider": "deepseek",
            },
        ):
            report, _ok = gui_app.run_selftest()
        self.assertNotIn(netloc_secret, report, "自检报告把主机名里的 Key 原样落盘了")

    def test_every_user_visible_sink_redacts(self):
        """写进界面的文本必须过脱敏（第三轮复核 G1：``_redact_out`` 零测试）。"""
        secret = "sk-abcdef123456"
        for text in (
            f"Authorization: Bearer {secret}",
            f"api_key={secret}",
            f"https://x/v1?api_key={secret}",
        ):
            with self.subTest(text=text):
                out = gui_app._redact_out(text)
                self.assertNotIn(secret, out, "GUI 输出区泄漏了密钥")
                self.assertIn("***", out)
        self.assertEqual(gui_app._redact_out(""), "")

    def test_export_loop_continues_after_one_failure(self):
        """单个设备导出失败不应中断其余设备（原实现直接 return）。"""
        self.app.last_cfg_result = {
            "devices": [
                {"name": "BAD", "types": "pc", "config": []},
                {"name": "PC1", "types": "pc", "config": []},
            ]
        }
        written: list[str] = []

        class _FakeFile:
            def __init__(self, path, *_a, **_k):
                self._path = path
                if "BAD" in str(path):
                    raise OSError(22, "Invalid argument", str(path))
                written.append(str(path))

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                return False

            def write(self, _text):
                return None

        with (
            mock.patch.object(gui_app.filedialog, "askdirectory", return_value="C:/tmp/out"),
            mock.patch("builtins.open", side_effect=_FakeFile),
            mock.patch.object(gui_app.messagebox, "showerror") as err,
        ):
            gui_app.NetConfigGenApp.export_configs(self.app)
        self.assertEqual(len(written), 1, "另一个设备仍应被导出")
        err.assert_called_once()

    def test_model_refresh_latch_is_released_on_failure(self):
        """ "刷新模型"失败后按钮必须能再按（第三轮复核 A6/G6）。

        原实现只在成功分支复位 ``_refreshing_models``，所以**一次失败**（Ollama
        没启动是最常见的状态）就把按钮永久锁死：``_refresh_models`` 直接 return，
        连线程都不再开。这条用例把两个分支都走一遍。
        """
        # 失败分支
        self.app._refreshing_models = True
        self.app.q.put(("model_err", "connection refused"))
        gui_app.NetConfigGenApp._poll_queue(self.app)
        self.assertFalse(self.app._refreshing_models, "model_err 分支未解除闩锁 → 按钮永久失效")
        # 成功分支
        self.app._refreshing_models = True
        provider_id = self.app._current_provider_id()
        self.app.q.put(("models", (provider_id, ["m1", "m2"])))
        gui_app.NetConfigGenApp._poll_queue(self.app)
        self.assertFalse(self.app._refreshing_models)

    def test_refresh_models_starts_a_thread_after_a_failure(self):
        """失败之后再次点击必须真的开线程（闩锁是可复位的，不只是变量为 False）。"""
        self.app._refreshing_models = True
        self.app.q.put(("model_err", "boom"))
        gui_app.NetConfigGenApp._poll_queue(self.app)
        provider = next(p for p in gui_app.api_providers.PROVIDERS.values() if p.get("dynamic"))
        self.app.provider_var.set(provider["name"])
        with mock.patch("ai_network_suite.gui_app.threading.Thread") as thr:
            gui_app.NetConfigGenApp._refresh_models(self.app)
        self.assertTrue(thr.called, "失败一次之后按钮仍开不出线程")
        self.assertTrue(self.app._refreshing_models)

    def test_test_connection_worker_releases_latch_on_any_baseexception(self):
        """ "测试连接"的 worker 同样不许漏掉非 Exception（第五轮复核 B4）。

        另外三个 worker 都改了 `BaseException`，唯独 `_work_test_connection` 没有：
        `SystemExit` 会逃出 worker、队列里没有任何消息 → 主线程的
        `_testing_connection` 闩锁永久为 True，"测试连接"按钮从此按不动且无提示。
        """
        self.app._testing_connection = True
        with mock.patch.object(gui_app.nlp_parser, "_chat", side_effect=SystemExit(3)):
            gui_app.NetConfigGenApp._work_test_connection(
                self.app, {"api_base": "http://x/v1", "api_key": "sk-a", "model": "m"}
            )
        # 队列里必须有消息（worker 不许"静默逃出"），且主线程处理后闩锁复位
        self.assertFalse(self.app.q.empty(), "worker 崩溃后队列里没有任何消息")
        gui_app.NetConfigGenApp._poll_queue(self.app)
        self.assertFalse(self.app._testing_connection, "闩锁未复位 → 按钮永久失效")
        shown = self.app.out_text.get("1.0", "end")
        self.assertIn("SystemExit", shown, f"输出区未给出非 Exception 的类型名：{shown!r}")

    def test_worker_failure_of_any_baseexception_kind_still_releases_the_latch(self):
        """worker 抛非 ``Exception``（如 ``SystemExit``）也必须解锁（第三轮复核 G5）。

        ``except Exception`` 会漏掉 ``SystemExit``/``KeyboardInterrupt``，于是
        "忙碌闩锁永不解除"，按钮永久禁用。这里直接跑真实 worker 方法，断言
        队列里一定有一条 ``*_err`` 消息。
        """
        self.app._testing_connection = True
        with mock.patch.object(
            gui_app.api_providers, "models_for", side_effect=SystemExit("worker 自杀")
        ):
            gui_app.NetConfigGenApp._work_refresh_models(self.app, "ollama")
        kind, payload = self.app.q.get_nowait()
        self.assertEqual(kind, "model_err")
        self.assertIn("SystemExit", payload, "非 Exception 的错误必须带类型名")
        self.app.q.task_done()
        gui_app.NetConfigGenApp._poll_queue(self.app)
        self.assertFalse(self.app._refreshing_models)

    def test_layout_selector_maps_to_strategy(self):
        """界面下拉项应能映射回布局策略标识（REQ-C-12）。"""
        self.app.layout_var.set(gui_app._LAYOUT_LABELS["hierarchical"])
        self.assertEqual(self.app._current_layout_options().strategy, "hierarchical")

    def test_gui_no_longer_offers_the_legacy_grid_layout(self):
        """界面**不得**再把旧版 3 列网格当成可选布局（用户实测反馈）。

        旧网格是重构前"按规格数组下标摆位置"的算法，不感知设备角色与网络层次，
        大拓扑下设备与布线会乱成一团——作为用户可选项只会误导人。用户原话：
        "旧版的布局方式没有意义了，完全没法正常布局，会导致组件、布线混乱，
        全部采用新的布局策略即可。"

        但 ``grid`` 的**实现必须保留**：它是对照基线，
        ``tests/test_layout.py::TestGridFallback`` 与 ``test_docs_claims`` 用它断言
        "旧网格 5 处交叉 vs 分层 0 处"。所以这里同时钉住两件事：
        界面没有它（用户选不到）、代码里还有它（基线没被删）。
        """
        self.assertNotIn("grid", gui_app._LAYOUT_LABELS, "界面不得再暴露旧版网格布局")
        self.assertEqual(list(gui_app._LAYOUT_LABELS), ["hierarchical"])
        self.assertEqual(
            self.app._current_layout_options().strategy,
            "hierarchical",
            "默认必须是分层布局",
        )
        # 下拉框里实际列出的选项也不许含"网格"字样
        shown = [str(v) for v in gui_app._LAYOUT_LABELS.values()]
        self.assertFalse([s for s in shown if "网格" in s], f"下拉项仍写着旧网格: {shown}")
        # 实现仍在（对照基线不能被顺手删掉）：用一个最小规格自证 grid 还能算出坐标，
        # 不去 import test_layout 的场景常量（避免跨测试模块耦合）。
        tiny = {
            "devices": [
                {"name": "R1", "type": "router"},
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {"src": "R1", "src_port": "Fa0/0", "dst": "SW1", "dst_port": "Fa0/1"},
                {"src": "SW1", "src_port": "Fa0/2", "dst": "PC1", "dst_port": "Fa0"},
            ],
        }
        baseline = layout.compute_layout(tiny, layout.LayoutOptions(strategy="grid"))
        self.assertEqual(len(baseline), 3, "grid 基线实现被删了？测试与文档都依赖它")

    def test_configured_theme_really_exists(self):
        """实际应用的主题必须是 ttkbootstrap 真的提供的。

        对抗式复核 A-5：产品曾硬编码 ``darkly``——它在 2.x 只是"迁移别名"，
        每次选用都会发 DeprecationWarning，并计划在 3.0 移除。
        打包实测又暴露一层：**不能按 `ttkbootstrap.__version__` 判断**（frozen 下
        该属性可能缺失，会错误地退回旧别名），因此改为在真实窗口上探测可用主题名。
        """
        names = set(self.root.style.theme_names())
        used = gui_app._resolve_theme(self.root)
        self.assertEqual(used, self.root.style.theme.name, "解析结果应已实际应用")
        self.assertIn(used, names, f"应用的主题 {used} 不在可用主题列表里")
        if gui_app._MODERN_DARK_THEME in names:
            self.assertEqual(used, gui_app._MODERN_DARK_THEME, "有正式暗色主题时不应使用旧别名")
        self.assertNotEqual(gui_app._MODERN_DARK_THEME, gui_app._LEGACY_THEME)

    def test_main_action_buttons_do_not_overlap_other_widgets(self):
        """主操作按钮不得压住别的控件（Tk 的 grid 不会阻止跨格重叠）。

        这是截图视觉核对发现的真实界面缺陷：``生成拓扑`` 曾与跨列的说明标签
        抢用同一单元格（提示文字被压在按钮下），``生成配置`` 更是直接盖住了
        "打开"按钮——该按钮**完全点不到**。修复方式是把主按钮挪到独占的最后一列，
        这里用几何矩形把"不许重叠"钉成断言。
        """
        pairs = [
            (self.app.gen_topo_btn, self.app.topo_layout_hint, "生成拓扑按钮与布局提示"),
            (self.app.gen_cfg_btn, self.app.cfg_open_btn, "生成配置按钮与打开按钮"),
        ]
        for first, second, label in pairs:
            with self.subTest(label=label):
                self.root.update_idletasks()
                self.assertFalse(
                    self._overlaps(first, second),
                    f"{label} 重叠: {self._rect(first)} vs {self._rect(second)}",
                )

    @staticmethod
    def _rect(widget) -> tuple[int, int, int, int]:
        x, y = widget.winfo_rootx(), widget.winfo_rooty()
        return (x, y, x + widget.winfo_width(), y + widget.winfo_height())

    def _overlaps(self, first, second) -> bool:
        a, b = self._rect(first), self._rect(second)
        return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


class TestPresetTemplatesInGui(_AppTestCase):
    """两个功能的下拉预设：单一真源、标题不被截断、选中即填充（本阶段新增）。"""

    @staticmethod
    def _display_width(text: str) -> int:
        """按 Tk 的口径估算显示宽度：东亚宽/全角字符占两格，其余占一格。

        这正是 UI-3 那条缺陷的判据——"场景模板/布局下拉框文字被截断：中文按两个
        字符宽计，`width` 给少了"。**标题字符数**与**显示宽度**是两回事：13 个汉字
        的标题占 26 格，按字符数给 width 必然截断，而且只有真的渲染出来才看得出来。
        """
        return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in text)

    def _assert_titles_fit(self, box, titles: list[str], label: str):
        width = int(box.cget("width"))
        for title in titles:
            with self.subTest(widget=label, title=title):
                self.assertLessEqual(
                    self._display_width(title),
                    width - 2,  # 给下拉箭头留 2 格
                    f"{label} 的「{title}」显示宽度 {self._display_width(title)} "
                    f"超过下拉框 width={width}，会被截断",
                )

    def test_scenario_titles_fit_the_combobox(self):
        self._assert_titles_fit(
            self.app.scenario_box,
            [t for t, _ in topology_scenarios.SCENARIOS],
            "场景模板",
        )

    def test_config_scenario_titles_fit_the_combobox(self):
        """功能② 的配置模板与功能① 同样受 UI-3 约束。"""
        self._assert_titles_fit(
            self.app.config_scenario_box,
            [t for t, _ in config_scenarios.CONFIG_SCENARIOS],
            "配置模板",
        )

    def test_combobox_values_come_from_the_single_source(self):
        self.assertEqual(
            list(self.app.scenario_box.cget("values")),
            [t for t, _ in topology_scenarios.SCENARIOS],
        )
        self.assertEqual(
            list(self.app.config_scenario_box.cget("values")),
            [t for t, _ in config_scenarios.CONFIG_SCENARIOS],
        )

    def test_selecting_a_config_preset_fills_the_box(self):
        """选中即填充；「自定义」清空——与功能① 的语义一致。"""
        for title, text in config_scenarios.CONFIG_SCENARIOS:
            with self.subTest(title=title):
                self.app.config_scenario_var.set(title)
                self.app._on_config_scenario_selected()
                self.assertEqual(
                    self.app.req_text.get("1.0", "end").strip(),
                    text.strip(),
                    f"选「{title}」后输入框内容与该预设正文不一致",
                )

    def test_selecting_a_topo_scenario_fills_the_box(self):
        for title, text in topology_scenarios.SCENARIOS:
            with self.subTest(title=title):
                self.app.scenario_var.set(title)
                self.app._on_scenario_selected()
                self.assertEqual(self.app.topo_req_text.get("1.0", "end").strip(), text.strip())

    def test_default_selection_is_the_builtin_config_prompt(self):
        """启动即选中「默认」预设，输入框里就是那句内置默认提示词（可见、可改）。"""
        self.app.config_scenario_var.set(config_scenarios.DEFAULT_CONFIG_SCENARIO)
        self.app._on_config_scenario_selected()
        self.assertEqual(
            self.app.req_text.get("1.0", "end").strip(),
            config_scenarios.DEFAULT_CONFIG_PROMPT.strip(),
        )


class TestEmptyRequirementBehaviour(_AppTestCase):
    """空输入时两个功能的**行为有意不一致**（用户 2026-09-18 明确要求）。

    * ① 生成拓扑：空输入**继续拦截**——"这是无意义的生成"；
    * ② 生成配置：空输入**不再拦截**——回退到内置默认提示词。

    两条都得有用例钉住：否则哪天有人"顺手统一成默认填充"，功能① 的拦截会
    静默消失；或者反过来，② 又退回弹窗。
    """

    def test_config_empty_req_uses_default_prompt_without_warning(self):
        self.app.req_text.delete("1.0", "end")
        self.app.api_base_var.set("http://x/v1")
        with (
            mock.patch("ai_network_suite.gui_app.threading.Thread") as thr,
            mock.patch("ai_network_suite.gui_app.messagebox.showwarning") as warn,
        ):
            self.app.on_gen_cfg()
        warn.assert_not_called()  # 不再弹"缺少需求"
        thr.assert_called_once()
        # 传给 worker 的需求必须**逐字**是内置默认提示词
        self.assertEqual(
            thr.call_args.kwargs["args"][1],
            config_scenarios.DEFAULT_CONFIG_PROMPT,
        )
        # 用户确认的呈现方式：填回输入框，可见可改
        self.assertEqual(
            self.app.req_text.get("1.0", "end").strip(),
            config_scenarios.DEFAULT_CONFIG_PROMPT.strip(),
        )
        self.app._busy_cfg = False  # 别把忙碌闩锁留给下个用例

    def test_config_whitespace_only_req_also_falls_back(self):
        """只敲了空格/换行也算空——否则用户会拿到一份"需求是空白"的配置。"""
        self.app.req_text.delete("1.0", "end")
        self.app.req_text.insert("1.0", "   \n  \t ")
        self.app.api_base_var.set("http://x/v1")
        with mock.patch("ai_network_suite.gui_app.threading.Thread") as thr:
            self.app.on_gen_cfg()
        self.assertEqual(thr.call_args.kwargs["args"][1], config_scenarios.DEFAULT_CONFIG_PROMPT)
        self.app._busy_cfg = False

    def test_config_explicit_req_is_passed_through_unchanged(self):
        """用户写了需求就用他自己的，默认词不得覆盖。"""
        self.app.req_text.delete("1.0", "end")
        self.app.req_text.insert("1.0", "只给 VLAN 10 配 DHCP")
        self.app.api_base_var.set("http://x/v1")
        with mock.patch("ai_network_suite.gui_app.threading.Thread") as thr:
            self.app.on_gen_cfg()
        self.assertEqual(thr.call_args.kwargs["args"][1], "只给 VLAN 10 配 DHCP")
        self.app._busy_cfg = False

    def test_topo_empty_req_still_warns_and_does_not_start(self):
        """功能① 的空输入拦截**有意保留**（别顺手统一成默认填充）。"""
        self.app.topo_req_text.delete("1.0", "end")
        self.app.api_base_var.set("http://x/v1")
        with (
            mock.patch("ai_network_suite.gui_app.threading.Thread") as thr,
            mock.patch("ai_network_suite.gui_app.messagebox.showwarning") as warn,
        ):
            self.app.on_gen_topo()
        warn.assert_called_once()
        self.assertEqual(warn.call_args.args[0], "缺少需求")
        thr.assert_not_called()
        self.assertFalse(self.app._busy_topo, "被拦截时不得置忙碌闩锁")


class TestCloseWindowPersistsApiConfig(_AppTestCase):
    """关窗时必须把**未保存**的 API 配置落盘（第十二轮用户实测缺陷）。

    现象：用户填完 API Key 点「测试连接」，看报错后直接关窗口 → ``config.json``
    从未生成 → 下次启动 Key 栏又是空的（"退出后 key 也没法保存"）。原先只有
    「保存配置」按钮会落盘，而"填完关窗即生效"才是 GUI 的一致预期。

    注意：这里**不能真的销毁**共享根窗口（全模块共用一个 Tk root，
    销毁会让后续用例全部 error）。因此统一 mock ``root.destroy``，
    只断言"该不该写盘"与"写盘失败会不会阻断关窗"。
    """

    def _close_with(self, current: dict, saved: dict, save_side_effect=None):
        """以给定的"当前输入/已落盘快照"执行关窗，返回 (save_mock, destroy_mock)。"""
        app = self.app
        with (
            mock.patch.object(app, "_current_api_cfg", return_value=dict(current)),
            mock.patch.object(app, "_current_provider_id", return_value="deepseek"),
            mock.patch.object(app.root, "destroy") as destroy,
            mock.patch.object(gui_app.app_config, "save_app_config") as save,
        ):
            if save_side_effect is not None:
                save.side_effect = save_side_effect
            old_saved, old_cfg = app._saved_api_cfg, app.cfg
            app._saved_api_cfg = dict(saved)
            try:
                app._on_close_window()
            finally:
                app._saved_api_cfg = old_saved
                app.cfg = old_cfg
        return save, destroy

    def test_unsaved_api_key_is_persisted_on_close(self):
        """改了 Key 就关窗 → 必须写盘（这就是用户报的"key 没保存"）。"""
        base = "https://api.deepseek.com/v1"
        save, destroy = self._close_with(
            {"api_base": base, "api_key": "sk-live-abcdef0123456789", "model": "deepseek-chat"},
            {"api_base": base, "api_key": "", "model": "deepseek-chat"},
        )
        save.assert_called_once()
        written = save.call_args.args[0]
        self.assertEqual(written["api_key"], "sk-live-abcdef0123456789")
        self.assertEqual(written["provider"], "deepseek")
        destroy.assert_called_once()  # 关窗照常进行

    def test_unchanged_config_is_not_written_on_close(self):
        """没改任何东西就关窗 → **不**写盘。

        否则"打开看一眼"就会把默认值落成 config.json，把"配置缺失"变成
        "配置存在但是空 Key"，反而更难排查。
        """
        same = {
            "api_base": "https://api.deepseek.com/v1",
            "api_key": "sk-x",
            "model": "deepseek-chat",
        }
        save, destroy = self._close_with(same, same)
        save.assert_not_called()
        destroy.assert_called_once()

    def test_close_is_not_blocked_when_save_fails(self):
        """写盘失败不得把用户关在窗口里（只读目录/占位文件等场景）。"""
        save, destroy = self._close_with(
            {"api_base": "https://h/v1", "api_key": "sk-new", "model": "m"},
            {"api_base": "https://h/v1", "api_key": "", "model": "m"},
            save_side_effect=OSError("拒绝访问"),
        )
        save.assert_called_once()
        destroy.assert_called_once()

    def test_close_is_not_blocked_by_a_non_exception_throwable(self):
        """抛 ``SystemExit``/``KeyboardInterrupt`` 也必须能关窗。

        这条是变异测试 G5 逼出来的：G5 名义上是"worker 只捕 Exception"，但它的
        锚点 ``except BaseException as exc:`` 在 `gui_app.py` 里出现 **5 次**，
        `_apply` 只改第一处——也就是本类的**关窗保存处理器**（另一个未被覆盖的
        守卫）。于是 G5 长期"存活"。本用例补上关窗这一侧的覆盖：
        `except Exception` 会让 ``SystemExit`` 逃出 `_on_close_window`，
        `destroy()` 根本不会被调用 → 用户关不掉窗口。

        为什么这个场景不是空想：Tk 的回调里 `sys.exit()`（以及部分 Tcl 错误经
        Python 包装后的形态）走的就是 ``SystemExit``；关窗这条路径**任何**异常
        都不该阻断。

        实现细节（踩过一次）：``KeyboardInterrupt`` 逃出测试会让 **pytest 自己**
        以退出码 2 中断，而 `scripts/mutation_check.py` 判定"变异被杀死"的条件是
        "退出码非零 **且** 输出里有 `N failed`"——于是它会把这个变异误报成
        `HARNESS-ERROR`（看起来像变异脚本坏了，其实是用例没把异常转成失败）。
        所以下面对**调用点**加 try/except（写在 `with subTest` 里不够：`subTest`
        会重抛），把逃逸的异常转成断言失败，让测试以正常失败收场。
        """
        for factory in (lambda: SystemExit(1), KeyboardInterrupt):
            exc_name = factory().__class__.__name__
            with self.subTest(exc=exc_name):
                escaped: BaseException | None = None
                try:
                    save, destroy = self._close_with(
                        {"api_base": "https://h/v1", "api_key": "sk-new", "model": "m"},
                        {"api_base": "https://h/v1", "api_key": "", "model": "m"},
                        save_side_effect=factory(),
                    )
                except BaseException as exc:  # 这里就是要接住逃逸的异常，别缩窄
                    escaped = exc
                    save = destroy = None

                self.assertIsNone(
                    escaped,
                    f"{exc_name} 从 _on_close_window 逃出 —— 关窗被异常阻断"
                    "（只有 except Exception 才会这样）",
                )
                assert save is not None and destroy is not None  # 上一条已断言，供 mypy
                save.assert_called_once()
                destroy.assert_called_once()

    def test_close_handler_is_registered_on_the_window(self):
        """关窗必须真的走到我们的处理器（而不是 Tk 默认的直接销毁）。

        Tk 的 ``protocol`` 查询返回的是已注册的 command 名，其中带方法名。
        """
        self.assertIn("_on_close_window", self.root.protocol("WM_DELETE_WINDOW"))


class TestExportTopologyReport(_AppTestCase):
    """①「生成拓扑」的输出必须能导出（用户反馈）。

    用户原话："进行功能①后的会在输出栏给出信息，但是这些信息没法使用导出功能…
    我认为两个功能的信息输出都是有必要进行导出的，功能①的信息导出可以便于审查或
    溯源，以此来排查问题。" 且要求默认路径跟随①的输出路径/②选中的 .pkt 所在文件夹。
    """

    SPEC: ClassVar[dict] = {
        "devices": [
            {"name": "CoreSW", "type": "switch", "config": ["hostname CoreSW", "vlan 10"]},
            {"name": "PC/1", "type": "pc", "config": []},
            {"name": "PC_1", "type": "pc", "config": []},  # 消毒后与 PC/1 同名，须去重
        ],
        "links": [],
    }

    def setUp(self):
        super().setUp()
        self._saved = (
            self.app.last_topo_text,
            self.app.last_topo_result,
            self.app.last_topo_out_path,
            self.app.last_cfg_result,
        )
        self.addCleanup(self._restore)

    def _restore(self):
        (
            self.app.last_topo_text,
            self.app.last_topo_result,
            self.app.last_topo_out_path,
            self.app.last_cfg_result,
        ) = self._saved

    def test_report_and_per_device_configs_are_written(self):
        self.app.last_topo_text = "【拓扑生成成功】\n已生成: X\n\n【拓扑规格 JSON】\n{}"
        self.app.last_topo_result = self.SPEC
        with tempfile.TemporaryDirectory() as tmp:
            target = self.app.export_topology_report(out_dir=tmp, ask=False)
            self.assertIsNotNone(target)
            self.assertTrue(target.startswith(tmp), "应写进用户选定的目录")
            report = Path(target) / "生成信息.txt"
            self.assertTrue(report.is_file(), "输出栏全文必须落盘")
            self.assertIn("【拓扑生成成功】", report.read_text(encoding="utf-8"))
            # 导出的文本不得含 CRLF（粘进 CPT CLI 与仓库 LF 约定都要求 LF）
            self.assertNotIn(b"\r\n", report.read_bytes(), "导出文本不应是 CRLF")
            cfg_dir = Path(target) / "config"
            names = sorted(p.name for p in cfg_dir.glob("*.txt"))
            self.assertEqual(len(names), 3, f"3 台设备各一个文件（重名已去重）: {names}")
            self.assertIn("CoreSW.txt", names)
            self.assertIn("PC_1-2.txt", names, "同名设备须追加序号，不能静默覆盖")
            self.assertIn("hostname CoreSW", (cfg_dir / "CoreSW.txt").read_text(encoding="utf-8"))

    def test_two_exports_do_not_overwrite_each_other(self):
        """连续导出两次不能互相覆盖（用时间戳子目录）。"""
        self.app.last_topo_text = "【拓扑生成成功】"
        self.app.last_topo_result = self.SPEC
        with tempfile.TemporaryDirectory() as tmp:
            first = self.app.export_topology_report(out_dir=tmp, ask=False)
            # 同秒内连点也要各留一份：这里直接改状态再导一次，断言目录不同
            self.app.last_topo_text = "【拓扑生成成功】第二次"
            second = self.app.export_topology_report(out_dir=tmp, ask=False)
            self.assertNotEqual(first, second)

    def test_nothing_generated_yet_exports_nothing(self):
        """还没跑①就点导出 → 不写任何文件、不弹窗（ask=False）。"""
        self.app.last_topo_text = ""
        self.app.last_topo_result = None
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(self.app.export_topology_report(out_dir=tmp, ask=False))
            self.assertEqual(list(Path(tmp).iterdir()), [], "不该留下任何产物")

    def test_export_defaults_to_the_product_folder(self):
        """默认导出目录必须跟随产物所在文件夹（用户明确要求）。"""
        with tempfile.TemporaryDirectory() as tmp:
            pkt = Path(tmp) / "topology.pkt"
            pkt.write_bytes(b"x")
            self.app.last_topo_out_path = str(pkt)
            self.assertEqual(self.app._default_export_dir(is_topo=True), tmp)
            # ② 侧跟随选中的 .pkt 所在目录
            self.app.topo_var.set(str(pkt))
            self.assertEqual(self.app._default_export_dir(is_topo=False), tmp)

    def test_default_dir_is_empty_when_nothing_to_follow(self):
        """没有可跟随的产物时返回空串（交给对话框自己的记忆，不要瞎猜目录）。"""
        self.app.last_topo_out_path = ""
        self.app.topo_var.set("")
        self.assertEqual(self.app._default_export_dir(is_topo=True), "")

    def test_feature_one_result_is_remembered_for_export(self):
        """①的结果必须被记下来，否则导出按钮永远"无内容"（用户报的那个弹窗）。"""
        self.app._show_result("【拓扑生成成功】\n{}", self.SPEC, is_topo=True)
        self.assertEqual(self.app.last_topo_text, "【拓扑生成成功】\n{}")
        self.assertEqual(self.app.last_topo_result, self.SPEC)
        # ①执行后②的结果必须清掉（避免导出到上一次的配置）
        self.assertIsNone(self.app.last_cfg_result)
        # 反向：②执行后①的文本要清掉，避免导出误导性的旧报告
        self.app._show_result("配置", {"devices": []}, is_topo=False)
        self.assertEqual(self.app.last_topo_text, "")
        self.assertIsNone(self.app.last_topo_result)


class TestThemeResolution(_AppTestCase):
    """主题解析必须在**真实窗口**上探测，而不是按 `__version__` 猜。

    复用模块级共享根窗口（不新建 Tk 解释器，避免反复 init 造成的抖动），
    每个用例结束把主题恢复原状，避免影响同模块其它用例。
    """

    def _restore_theme(self, original: str) -> None:
        with contextlib.suppress(tk.TclError):
            self.root.style.theme_use(original)

    def test_modern_theme_wins_even_after_legacy_alias_is_registered(self):
        """候选顺序必须是"正式名优先"。

        ttkbootstrap 对旧别名是**惰性注册**的：``theme_use("darkly")`` 之后它才会
        出现在 ``theme_names()`` 里。因此本用例先把别名注册进注册表，再让
        `_resolve_theme` 选一次——如果候选顺序写反了（旧的在前），这里就会选中旧别名。
        """
        original = self.root.style.theme.name
        try:
            with warnings.catch_warnings():
                # 这里**故意**使用旧别名来复现惰性注册；上游的弃用警告在本用例中没有信息量
                warnings.simplefilter("ignore", DeprecationWarning)
                with contextlib.suppress(tk.TclError):
                    self.root.style.theme_use(gui_app._LEGACY_THEME)
            names = set(self.root.style.theme_names())
            if gui_app._MODERN_DARK_THEME not in names:
                self.skipTest(f"当前 ttkbootstrap 不提供 {gui_app._MODERN_DARK_THEME}")
            used = gui_app._resolve_theme(self.root)
            self.assertEqual(used, gui_app._MODERN_DARK_THEME, "有正式暗色主题时不应选旧别名")
            self.assertEqual(self.root.style.theme.name, gui_app._MODERN_DARK_THEME)
        finally:
            self._restore_theme(original)

    def test_resolve_theme_applies_what_it_returns(self):
        original = self.root.style.theme.name
        try:
            used = gui_app._resolve_theme(self.root)
            self.assertEqual(used, self.root.style.theme.name)
            self.assertTrue(used)
        finally:
            self._restore_theme(original)

    def test_fallback_is_different_from_primary(self):
        self.assertNotEqual(gui_app.THEME, gui_app.FALLBACK_THEME)


class TestHeadlessGuards(unittest.TestCase):
    """无界面子模式必须把异常转成退出码，绝不把未处理异常留给 windowed 引导器。

    对抗式复核 D-1：打包产物在只读目录下写报告失败时弹**模态**错误框且永不退出，
    而 build_exe.ps1 用 `Start-Process -Wait` 等待 → 构建脚本无限挂死。
    """

    @unittest.skipIf(gui_app is None, "环境缺少 tkinter/ttkbootstrap")
    def test_run_headless_returns_func_result(self):
        self.assertEqual(gui_app._run_headless("--selftest", lambda: 0), 0)
        self.assertEqual(gui_app._run_headless("--selftest", lambda: 1), 1)

    @unittest.skipIf(gui_app is None, "环境缺少 tkinter/ttkbootstrap")
    def test_run_headless_converts_exception_to_failure(self):
        def boom() -> int:
            raise RuntimeError("模拟运行时崩溃")

        with mock.patch.object(gui_app._log, "exception") as logged:
            self.assertEqual(gui_app._run_headless("--gui-smoke", boom), 1)
        logged.assert_called_once()

    @unittest.skipIf(gui_app is None, "环境缺少 tkinter/ttkbootstrap")
    def test_smoke_report_write_failure_is_reported_not_raised(self):
        """写报告失败必须返回 False（调用方据此判失败），而不是抛异常挂死。"""
        with (
            tempfile.TemporaryDirectory(prefix="ans_test_smoke_") as d,
            mock.patch.object(gui_app.app_config, "get_app_dir", return_value=Path(d)),
        ):
            self.assertTrue(gui_app._write_smoke_report("gui_smoke ok=True"))
            self.assertIn("gui_smoke ok=True", (Path(d) / "gui_smoke.txt").read_text("utf-8"))
            with mock.patch("builtins.open", side_effect=PermissionError("只读目录")):
                self.assertFalse(gui_app._write_smoke_report("gui_smoke ok=True"))

    @unittest.skipIf(gui_app is None, "环境缺少 tkinter/ttkbootstrap")
    def test_gui_smoke_destroys_window_even_on_failure(self):
        """无论成败都必须销毁窗口并返回退出码，不能把异常抛给引导器。"""
        fake_root = mock.MagicMock()
        with (
            mock.patch.object(gui_app, "_create_root", return_value=fake_root),
            mock.patch.object(gui_app, "NetConfigGenApp", side_effect=RuntimeError("构造失败")),
            self.assertRaises(RuntimeError),
        ):
            gui_app.gui_smoke()
        fake_root.destroy.assert_called_once()

    @unittest.skipIf(gui_app is None, "环境缺少 tkinter/ttkbootstrap")
    def test_gui_smoke_reports_failure_when_root_not_mapped(self):
        fake_root = mock.MagicMock()
        fake_root.winfo_ismapped.return_value = False
        # `_default_geometry()` 会读这两个方法，MagicMock 默认返回 MagicMock，
        # 参与 max()/min() 运算会抛 TypeError —— 显式给出整数。
        fake_root.winfo_reqwidth.return_value = 1200
        fake_root.winfo_reqheight.return_value = 900
        fake_root.winfo_screenwidth.return_value = 1920
        fake_root.winfo_screenheight.return_value = 1080
        fake_app = mock.MagicMock()
        fake_app.out_text.winfo_width.return_value = 500
        fake_app.out_text.winfo_height.return_value = 200
        with (
            tempfile.TemporaryDirectory(prefix="ans_test_smoke2_") as d,
            mock.patch.object(gui_app, "_create_root", return_value=fake_root),
            mock.patch.object(gui_app, "NetConfigGenApp", return_value=fake_app),
            mock.patch.object(gui_app.app_config, "get_app_dir", return_value=Path(d)),
        ):
            self.assertEqual(gui_app.gui_smoke(), 1)
            self.assertIn("ok=False", (Path(d) / "gui_smoke.txt").read_text("utf-8"))
        fake_root.destroy.assert_called_once()

    @unittest.skipIf(gui_app is None, "环境缺少 tkinter/ttkbootstrap")
    def test_gui_smoke_fails_when_output_area_is_squashed(self):
        """输出区被压扁（< _MIN_OUT_TEXT_H）时冒烟必须失败。

        对抗式复核 A5：默认窗口写死 1180x1000 曾把输出区压成 4px，而
        `--gui-smoke` 用自然尺寸测量、照样报 ok=True —— 门禁与用户所见脱节。
        """
        fake_root = mock.MagicMock()
        fake_root.winfo_ismapped.return_value = True
        fake_root.winfo_reqwidth.return_value = 1200
        fake_root.winfo_reqheight.return_value = 900
        fake_root.winfo_screenwidth.return_value = 1920
        fake_root.winfo_screenheight.return_value = 1080
        fake_app = mock.MagicMock()
        fake_app.out_text.winfo_width.return_value = 900
        fake_app.out_text.winfo_height.return_value = gui_app._MIN_OUT_TEXT_H - 1
        with (
            tempfile.TemporaryDirectory(prefix="ans_test_smoke3_") as d,
            mock.patch.object(gui_app, "_create_root", return_value=fake_root),
            mock.patch.object(gui_app, "NetConfigGenApp", return_value=fake_app),
            mock.patch.object(gui_app.app_config, "get_app_dir", return_value=Path(d)),
        ):
            self.assertEqual(gui_app.gui_smoke(), 1)
            self.assertIn("ok=False", (Path(d) / "gui_smoke.txt").read_text("utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
