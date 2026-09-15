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
import unittest
from unittest import mock

import ttkbootstrap as tb

from ai_network_suite import gui_app

THEME = "darkly"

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


if __name__ == "__main__":
    unittest.main(verbosity=2)
