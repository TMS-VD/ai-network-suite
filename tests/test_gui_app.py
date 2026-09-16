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
import tkinter as tk
import unittest
import warnings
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

    def test_safe_filename_is_length_limited(self):
        """超长设备名必须被截断（第二轮复核 A16）。

        Windows 单段文件名上限约 255 字符，超长会让 `open` 抛 `OSError Errno 22`——
        而导出循环原先直接 `return`，导致**其余设备一个都导不出去**。
        """
        long_name = "A" * 300
        safe = gui_app._safe_filename(long_name)
        self.assertLessEqual(len(safe), gui_app._MAX_FILENAME_STEM)
        self.assertTrue(safe)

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

    def test_layout_selector_maps_to_strategy(self):
        """界面下拉项应能映射回布局策略标识（REQ-C-12）。"""
        self.app.layout_var.set(gui_app._LAYOUT_LABELS["grid"])
        self.assertEqual(self.app._current_layout_options().strategy, "grid")
        self.app.layout_var.set(gui_app._LAYOUT_LABELS["hierarchical"])
        self.assertEqual(self.app._current_layout_options().strategy, "hierarchical")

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
