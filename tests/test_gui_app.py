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
import unittest
from pathlib import Path
from unittest import mock

# 导入阶段就要能容错：如果 runner 的 Python 没有编入 tkinter（部分 Linux 环境如此），
# `import ttkbootstrap` 会在**收集阶段**直接 ImportError，而"无图形则跳过"的逻辑在
# setUpClass 里——那样整份测试文件会变成 error 而不是 skip（对抗式复核"未能确认"项 ①）。
try:
    import ttkbootstrap as tb

    from ai_network_suite import gui_app
except ImportError as _exc:  # pragma: no cover - 取决于运行环境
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

    def test_layout_selector_maps_to_strategy(self):
        """界面下拉项应能映射回布局策略标识（REQ-C-12）。"""
        self.app.layout_var.set(gui_app._LAYOUT_LABELS["grid"])
        self.assertEqual(self.app._current_layout_options().strategy, "grid")
        self.app.layout_var.set(gui_app._LAYOUT_LABELS["hierarchical"])
        self.assertEqual(self.app._current_layout_options().strategy, "hierarchical")

    def test_configured_theme_really_exists(self):
        """选用/兜底的主题名必须是当前 ttkbootstrap 真的提供的。

        对抗式复核 A-5：产品曾硬编码 ``darkly``——它在 2.x 只是"迁移别名"，
        每次选用都会发 DeprecationWarning，并计划在 3.0 移除。这里把"主题名可用"
        变成可验证断言，避免界面在某次依赖升级后直接起不来。
        """
        names = set(self.root.style.theme_names())
        self.assertIn(gui_app.THEME, names, f"主题 {gui_app.THEME} 不在可用主题列表里")
        # 备用主题**不**要求出现在 theme_names() 里：ttkbootstrap 2.x 把 darkly 这类
        # 1.x 名字保留为隐藏别名（theme_use 能用，但列举时不出现），
        # 这正是它被判为"待移除"的原因，因此它只做兜底、不做首选。
        self.assertTrue(gui_app.FALLBACK_THEME)
        self.assertNotEqual(gui_app.FALLBACK_THEME, gui_app.THEME)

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


class TestThemeResolution(unittest.TestCase):
    """主题名按 ttkbootstrap 主版本解析（不建窗口，纯函数）。"""

    @unittest.skipIf(gui_app is None, "环境缺少 tkinter/ttkbootstrap")
    def test_major_version_selects_theme(self):
        cases = {
            "1.10.1": "darkly",
            "2.0.0": "bootstrap-dark",
            "2.2.2": "bootstrap-dark",
            "3.0.0": "bootstrap-dark",
            "": "darkly",
            "not-a-version": "darkly",
        }
        for version, expected in cases.items():
            with (
                self.subTest(version=version),
                mock.patch.object(tb, "__version__", version),
            ):
                self.assertEqual(gui_app._resolve_theme(), expected)

    @unittest.skipIf(gui_app is None, "环境缺少 tkinter/ttkbootstrap")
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
        fake_app = mock.MagicMock()
        fake_app.out_text.winfo_width.return_value = 500
        with (
            tempfile.TemporaryDirectory(prefix="ans_test_smoke2_") as d,
            mock.patch.object(gui_app, "_create_root", return_value=fake_root),
            mock.patch.object(gui_app, "NetConfigGenApp", return_value=fake_app),
            mock.patch.object(gui_app.app_config, "get_app_dir", return_value=Path(d)),
        ):
            self.assertEqual(gui_app.gui_smoke(), 1)
            self.assertIn("ok=False", (Path(d) / "gui_smoke.txt").read_text("utf-8"))
        fake_root.destroy.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
