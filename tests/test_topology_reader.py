"""topology_reader 的单元测试：XML 解析、端口/IP 提取、连接提取、.pkt 解密往返。

夹具位置：
  tests/fixtures/sample_topology.xml      —— 手写的小型拓扑（SW1 2950-24 + PC1/PC2 + R1 1841）
  tests/fixtures/sample_topology_v82.xml  —— 8.2 内部格式（save-ref-id）的明文样例
  <包资源>/resources/fixtures/sample_topology.pkt
      —— **容器是真实的 .pkt 加密格式，内容是本项目自造的拓扑 XML**
         （由 vendored 加密链生成，内部版本串 6.1.0.0073）；
         它是**包资源**（自检也依赖它），因此自 tests/fixtures/ 移至包内，
         测试通过 paths 解析而非硬编码相对路径。
"""

import unittest
from pathlib import Path

from ai_network_suite import paths
from ai_network_suite import topology_reader as tr

FIXTURES = Path(__file__).resolve().parent / "fixtures"
#: 加密容器夹具（包资源，同时被 --selftest 使用）
PKT_FIXTURE = paths.fixtures_dir() / "sample_topology.pkt"


class TestParseXml(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(FIXTURES / "sample_topology.xml", encoding="utf-8") as f:
            cls.data = tr.parse_topology_xml(f.read())

    def test_devices(self):
        names = [d["name"] for d in self.data["devices"]]
        self.assertEqual(names, ["SW1", "PC1", "PC2", "R1"])
        by_name = {d["name"]: d for d in self.data["devices"]}
        self.assertEqual(by_name["SW1"]["model"], "2950-24")
        self.assertEqual(by_name["SW1"]["category"], "switch")
        self.assertEqual(by_name["R1"]["category"], "router")
        self.assertEqual(by_name["PC1"]["category"], "pc")

    def test_ports_with_ips(self):
        by_name = {d["name"]: d for d in self.data["devices"]}
        pc1_ports = {p["name"]: p for p in by_name["PC1"]["ports"]}
        self.assertEqual(pc1_ports["FastEthernet0"]["ip"], "192.168.1.2")
        r1_ports = {p["name"]: p for p in by_name["R1"]["ports"]}
        self.assertEqual(r1_ports["FastEthernet0/0"]["ip"], "192.168.1.1")
        self.assertEqual(r1_ports["FastEthernet0/1"]["ip"], "10.0.0.1")

    def test_links(self):
        self.assertEqual(len(self.data["links"]), 3)
        first = self.data["links"][0]
        self.assertEqual(first["src"], {"device": 0, "port": "FastEthernet0/1"})
        self.assertEqual(first["dst"], {"device": 1, "port": "FastEthernet0"})

    def test_switch_ports_self_healed_from_links(self):
        by_name = {d["name"]: d for d in self.data["devices"]}
        names = [p["name"] for p in by_name["SW1"]["ports"]]
        self.assertIn("FastEthernet0/1", names)
        self.assertIn("FastEthernet0/2", names)
        self.assertIn("FastEthernet0/24", names)

    def test_summary_contains_key_info(self):
        summary = tr.build_topology_summary(self.data)
        for needle in ("SW1", "R1", "192.168.1.1/24", "FastEthernet0/1", "<->"):
            self.assertIn(needle, summary)

    def test_mask_to_prefix(self):
        self.assertEqual(tr._mask_to_prefix("255.255.255.0"), 24)
        self.assertEqual(tr._mask_to_prefix("255.0.0.0"), 8)

    def test_mask_to_prefix_rejects_overlong_octets(self):
        """超长数字段必须被位数预检拦下，且不得进入 `int()` 的超二次方路径。

        第五轮复核（M4）：去掉这段预检时全量测试仍全绿，因此这条声明没有防线。
        端口/掩码里出现 5 位以上的数字只可能是畸形或恶意输入——`int()` 在
        CPython 3.10 上对超长数字是超二次方开销，且持 GIL（可冻结 GUI）。
        """
        import time

        # 5 位即视为非法（返回 0 = 无法解析），不参与计数
        self.assertEqual(tr._mask_to_prefix("99999.0.0.0"), 0)
        self.assertEqual(tr._mask_to_prefix("255.255.255.0.99999"), 0)
        self.assertEqual(tr._mask_to_prefix("255.255.255.abc"), 0)

        start = time.perf_counter()
        self.assertEqual(tr._mask_to_prefix("9" * 400_000 + ".0.0.0"), 0)
        elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 1.0, f"超长数字段处理耗时 {elapsed:.2f}s（应快速拒绝）")

    def test_multilayerswitch_is_configurable_switch(self):
        """三层交换机（MultiLayerSwitch / 3560）必须归为 switch 并参与配置生成。"""
        self.assertEqual(tr._category("MultiLayerSwitch"), "switch")
        self.assertEqual(tr._category("Switch"), "switch")
        self.assertEqual(tr._category("WirelessRouter"), "router")


class TestPktDecrypt(unittest.TestCase):
    def test_roundtrip_fixture(self):
        data, summary = tr.load_topology(str(PKT_FIXTURE))
        names = [d["name"] for d in data["devices"]]
        self.assertEqual(names, ["SW1", "PC1", "PC2", "R1"])
        self.assertIn("192.168.1.2/24", summary)
        self.assertIn("FastEthernet0/24 <-> R1.FastEthernet0/0", summary)


class TestV82Format(unittest.TestCase):
    """Packet Tracer 8.2 格式：LINK 用 save-ref-id 引用设备 + 非网络设备标注。"""

    @classmethod
    def setUpClass(cls):
        with open(FIXTURES / "sample_topology_v82.xml", encoding="utf-8") as f:
            cls.data = tr.parse_topology_xml(f.read())
        cls.by_name = {d["name"]: d for d in cls.data["devices"]}

    def test_links_resolved_via_save_ref_id(self):
        """8.2 格式的 save-ref-id 引用必须正确解析为设备连接。"""
        self.assertEqual(len(self.data["links"]), 2)
        first = self.data["links"][0]
        self.assertEqual(self.by_name["R1"]["index"], first["src"]["device"])
        self.assertEqual(first["src"]["port"], "FastEthernet0/0")
        self.assertEqual(self.by_name["SW1"]["index"], first["dst"]["device"])
        self.assertEqual(first["dst"]["port"], "FastEthernet0/1")
        second = self.data["links"][1]
        self.assertEqual(self.by_name["PC1"]["index"], second["dst"]["device"])

    def test_non_network_device_flagged(self):
        """配电设备等非网络设备必须标注 configurable=False，不参与配置生成。"""
        self.assertFalse(self.by_name["PDU1"]["configurable"])
        self.assertEqual(self.by_name["PDU1"]["category"], "other")
        self.assertTrue(self.by_name["R1"]["configurable"])
        self.assertTrue(self.by_name["SW1"]["configurable"])
        self.assertTrue(self.by_name["PC1"]["configurable"])

    def test_summary_annotates_non_network_device(self):
        summary = tr.build_topology_summary(self.data)
        self.assertIn("PDU1", summary)
        self.assertIn("非网络设备，不参与配置生成", summary)
        self.assertIn("R1.FastEthernet0/0 <-> SW1.FastEthernet0/1", summary)

    def test_configurable_names_helper(self):
        """main/gui 用 configurable 过滤 known_names。"""
        names = [d["name"] for d in self.data["devices"] if d.get("configurable", True)]
        self.assertEqual(names, ["R1", "SW1", "R2", "PC1"])

    def test_runningconfig_ip_extracted(self):
        """P2：设备 RUNNINGCONFIG 中的 interface/ip address 应被提取进端口（供生成配置沿用）。"""
        r2 = self.by_name["R2"]
        port_by_name = {p["name"]: p for p in r2["ports"]}
        self.assertIn("FastEthernet0/1", port_by_name)
        self.assertEqual(port_by_name["FastEthernet0/1"]["ip"], "172.16.0.1")
        summary = tr.build_topology_summary(self.data)
        self.assertIn("172.16.0.1", summary)


class TestLoadTopology(unittest.TestCase):
    def test_unsupported_extension(self):
        with self.assertRaises(ValueError):
            tr.load_topology("foo.txt")


if __name__ == "__main__":
    unittest.main(verbosity=2)
