"""topology_builder 的单元测试：spec -> .pkt 构建 + 解密往返校验。

测试隔离：所有中间产物写入 `tempfile.TemporaryDirectory()`，不再污染仓库 `out/`，
以便在 CI 与并行运行下安全执行（REQ-D-12）。
"""

import json
import tempfile
import unittest
from pathlib import Path

from ai_network_suite import paths
from ai_network_suite import topology_builder as tb

PROJECT = Path(__file__).resolve().parent.parent
SAMPLE = PROJECT / "samples" / "example_spec.json"
SKELETON = paths.skeleton_path()


class TestNormalize(unittest.TestCase):
    def test_strips_mode_wrappers(self):
        lines = ["enable", "configure terminal", "hostname SW1", "end", "write memory", "vlan 10"]
        out = tb.normalize_running_config(lines)
        self.assertNotIn("enable", out)
        self.assertNotIn("configure terminal", out)
        self.assertNotIn("end", out)
        self.assertNotIn("write memory", out)
        self.assertEqual(out, ["hostname SW1", "vlan 10"])

    def test_empty_config_gets_placeholder(self):
        self.assertEqual(tb.normalize_running_config([]), ["!"])


class TestBuildRoundtrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(SAMPLE, encoding="utf-8") as f:
            cls.spec = json.load(f)
        # 隔离：临时目录，测试结束自动清理（不再写仓库 out/）
        cls._tmp = tempfile.TemporaryDirectory(prefix="ans_test_builder_")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.pkt_path = Path(cls._tmp.name) / "demo.pkt"
        tb.build_pkt(cls.spec, skeleton_path=str(SKELETON), out_path=str(cls.pkt_path))

    def test_roundtrip_devices(self):
        result = tb.verify_pkt(str(self.pkt_path))
        names = [d["name"] for d in result["devices"]]
        self.assertEqual(names, ["SW1", "PC1", "PC2"])
        sw = next(d for d in result["devices"] if d["name"] == "SW1")
        self.assertEqual(sw["type"], "Switch")

    def test_config_injected_and_normalized(self):
        result = tb.verify_pkt(str(self.pkt_path))
        sw = next(d for d in result["devices"] if d["name"] == "SW1")
        joined = "\n".join(sw["config_lines"])
        self.assertIn("vlan 10", joined)
        self.assertIn("switchport access vlan 10", joined)
        # 模式包装命令已被剥离
        self.assertNotIn("configure terminal", joined)
        self.assertNotIn("\nenable\n", "\n" + joined + "\n")

    def test_roundtrip_links(self):
        result = tb.verify_pkt(str(self.pkt_path))
        self.assertEqual(len(result["links"]), 2)
        self.assertEqual(result["links"][0]["src_port"], "FastEthernet0/1")
        self.assertEqual(result["links"][0]["dst_port"], "FastEthernet0")


class TestSpecValidation(unittest.TestCase):
    def test_duplicate_names_raises(self):
        spec = {
            "devices": [{"name": "A", "type": "switch"}, {"name": "A", "type": "pc"}],
            "links": [],
        }
        with self.assertRaises(ValueError):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))

    def test_unsupported_type_raises(self):
        spec = {"devices": [{"name": "X", "type": "firewall"}], "links": []}
        with self.assertRaises(ValueError):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))

    def test_link_to_unknown_device_raises(self):
        spec = {
            "devices": [{"name": "SW1", "type": "switch"}],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "GHOST",
                    "dst_port": "FastEthernet0",
                }
            ],
        }
        with self.assertRaises(ValueError):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))


if __name__ == "__main__":
    unittest.main(verbosity=2)
