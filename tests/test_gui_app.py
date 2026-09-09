"""整合版 GUI 测试：两个功能区块独立（互不串联）。"""

import unittest
from unittest import mock

import ttkbootstrap as tb

import gui_app

THEME = "darkly"


class _AppTestCase(unittest.TestCase):
    def setUp(self):
        self.root = tb.Window(themename=THEME)
        self.app = gui_app.NetConfigGenApp(self.root)
        self.root.update_idletasks()
        self.root.update()

    def tearDown(self):
        poll_after = getattr(self.app, "_poll_after", None)
        if poll_after:
            try:
                self.root.after_cancel(poll_after)
            except Exception:
                pass
        self.root.destroy()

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
        with mock.patch("gui_app.threading.Thread"):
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
        with mock.patch("gui_app.threading.Thread") as thr:
            self.app.on_gen_topo()
            self.assertTrue(self.app._busy_topo)
            self.assertFalse(self.app._busy_cfg)
            self.app._busy_topo = False
            self.app.on_gen_cfg()
            self.assertFalse(self.app._busy_topo)
            self.assertTrue(self.app._busy_cfg)
        self.assertEqual(thr.call_count, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
