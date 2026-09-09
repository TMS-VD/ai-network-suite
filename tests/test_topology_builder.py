"""topology_builder 的单元测试：spec -> .pkt 构建 + 解密往返校验。"""

import json
import os
import unittest
from pathlib import Path

import topology_builder as tb

PROJECT = Path(__file__).resolve().parent.parent
SAMPLE = PROJECT / "samples" / "example_spec.json"
OUT = PROJECT / "out"
SKELETON = PROJECT / "data" / "skeleton_82.pkt"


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
        with open(SAMPLE, "r", encoding="utf-8") as f:
            cls.spec = json.load(f)
        OUT.mkdir(exist_ok=True)
        cls.pkt_path = OUT / "_test_demo.pkt"
        tb.build_pkt(cls.spec, skeleton_path=str(SKELETON), out_path=str(cls.pkt_path))

    @classmethod
    def tearDownClass(cls):
        if cls.pkt_path.exists():
            cls.pkt_path.unlink()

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
        spec = {"devices": [{"name": "A", "type": "switch"}, {"name": "A", "type": "pc"}], "links": []}
        with self.assertRaises(ValueError):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))

    def test_unsupported_type_raises(self):
        spec = {"devices": [{"name": "X", "type": "firewall"}], "links": []}
        with self.assertRaises(ValueError):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))

    def test_link_to_unknown_device_raises(self):
        spec = {
            "devices": [{"name": "SW1", "type": "switch"}],
            "links": [{"src": "SW1", "src_port": "FastEthernet0/1", "dst": "GHOST", "dst_port": "FastEthernet0"}],
        }
        with self.assertRaises(ValueError):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))


if __name__ == "__main__":
    unittest.main(verbosity=2)
