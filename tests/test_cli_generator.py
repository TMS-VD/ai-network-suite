"""cli_generator 的单元测试：标准化 JSON -> Cisco IOS CLI 配置命令。

这是需求 REQ-D-05 要求的补充测试。此前 `cli_generator.py`（核心转换逻辑）
**一个测试都没有**（覆盖率 16%），而 `legacy/` 的历史版本里是有的——
属测试覆盖回归。本模块把该文件的覆盖率提到 90% 以上。

覆盖点：
* 掩码换算与主机地址剥离的边界（/0 /8 /16 /24 /30 /32、无前缀）
* 接口归属规则（显式 device 优先 / 回退第一台交换机 / 无设备时报错）
* 缩进规范（0/1/2 级）与必含的 enable / configure terminal / end / write memory
* 缺失 IP 的防御性补全，且不与已有地址冲突
* VLAN 去重与 vlan 块生成
* 主机（PC）走注释分支而非 IOS 命令
* 各类错误路径（连接引用不存在的设备、接口归属设备不存在、无设备）
"""

from __future__ import annotations

import unittest

from ai_network_suite import cli_generator as cg


class TestNetmask(unittest.TestCase):
    def test_common_prefixes(self):
        cases = {
            0: "0.0.0.0",
            8: "255.0.0.0",
            16: "255.255.0.0",
            24: "255.255.255.0",
            25: "255.255.255.128",
            30: "255.255.255.252",
            31: "255.255.255.254",
            32: "255.255.255.255",
        }
        for prefix, expected in cases.items():
            with self.subTest(prefix=prefix):
                self.assertEqual(cg._netmask(prefix), expected)


class TestMaskFromIp(unittest.TestCase):
    def test_with_prefix(self):
        self.assertEqual(cg._mask_from_ip("10.1.2.3/30"), "255.255.255.252")

    def test_without_prefix_defaults_to_24(self):
        self.assertEqual(cg._mask_from_ip("192.168.1.1"), cg.DEFAULT_MASK)


class TestHostPart(unittest.TestCase):
    def test_strips_prefix(self):
        self.assertEqual(cg._host_part("192.168.1.5/24"), "192.168.1.5")

    def test_without_prefix_unchanged(self):
        self.assertEqual(cg._host_part("192.168.1.5"), "192.168.1.5")


class TestDefaultIp(unittest.TestCase):
    def test_sequence_starts_at_one(self):
        self.assertEqual(cg._default_ip(1), "192.168.1.1/24")
        self.assertEqual(cg._default_ip(7), "192.168.1.7/24")


class TestOwnerOf(unittest.TestCase):
    """接口归属规则：显式 device > 第一台交换机 > 第一台设备 > 报错。"""

    def _topology(self, data):
        from ai_network_suite.models import validate_topology

        return validate_topology(data)

    def test_explicit_device_wins(self):
        topo = self._topology(
            {
                "devices": [{"name": "SW1", "type": "switch"}, {"name": "R1", "type": "router"}],
                "interfaces": [],
                "connections": [],
            }
        )
        iface = cg.Interface(port="FastEthernet0/0", device="R1")
        self.assertEqual(cg._owner_of(iface, topo).name, "R1")

    def test_falls_back_to_first_switch(self):
        topo = self._topology(
            {
                "devices": [{"name": "R1", "type": "router"}, {"name": "SW1", "type": "switch"}],
                "interfaces": [],
                "connections": [],
            }
        )
        iface = cg.Interface(port="FastEthernet0/1")
        self.assertEqual(cg._owner_of(iface, topo).name, "SW1")

    def test_falls_back_to_first_device_when_no_switch(self):
        topo = self._topology(
            {"devices": [{"name": "R1", "type": "router"}], "interfaces": [], "connections": []}
        )
        self.assertEqual(cg._owner_of(cg.Interface(port="Fa0/0"), topo).name, "R1")

    def test_unknown_explicit_device_raises(self):
        topo = self._topology(
            {"devices": [{"name": "SW1", "type": "switch"}], "interfaces": [], "connections": []}
        )
        with self.assertRaises(ValueError) as ctx:
            cg._owner_of(cg.Interface(port="Fa0/1", device="GHOST"), topo)
        self.assertIn("GHOST", str(ctx.exception))

    def test_no_devices_raises(self):
        topo = self._topology({"devices": [], "interfaces": [], "connections": []})
        with self.assertRaises(ValueError) as ctx:
            cg._owner_of(cg.Interface(port="Fa0/1"), topo)
        self.assertIn("没有设备", str(ctx.exception))


class TestGenerateCliStructure(unittest.TestCase):
    """骨架命令、缩进规范与模式包装。"""

    def _simple(self):
        return cg.generate_cli(
            {
                "devices": [{"name": "SW1", "type": "switch"}],
                "interfaces": [
                    {
                        "port": "FastEthernet0/1",
                        "vlan": 10,
                        "ip": "192.168.10.2/24",
                        "device": "SW1",
                    }
                ],
                "connections": [],
            }
        )

    def test_begins_with_enable_and_configure(self):
        lines = self._simple().splitlines()
        self.assertEqual(lines[0], "enable")
        self.assertEqual(lines[1], "configure terminal")

    def test_ends_with_end_and_write_memory(self):
        lines = self._simple().splitlines()
        self.assertEqual(lines[-2:], ["end", "write memory"])

    def test_indentation_levels(self):
        text = self._simple()
        self.assertIn("  vlan 10", text)  # 1 级：2 空格
        self.assertIn("    name VLAN_10", text)  # 2 级：4 空格
        self.assertIn("  interface FastEthernet0/1", text)
        self.assertIn("    switchport mode access", text)
        self.assertIn("    no shutdown", text)
        self.assertIn("  exit", text)

    def test_switch_gets_mode_and_vlan(self):
        text = self._simple()
        self.assertIn("switchport mode access", text)
        self.assertIn("switchport access vlan 10", text)

    def test_router_gets_ip_address_without_prefix(self):
        text = cg.generate_cli(
            {
                "devices": [{"name": "R1", "type": "router"}],
                "interfaces": [{"port": "FastEthernet0/0", "ip": "10.0.0.1/30", "device": "R1"}],
                "connections": [],
            }
        )
        # 掩码必须换算为点分十进制，且地址不带 /前缀（Cisco 不接受前缀写法）
        self.assertIn("ip address 10.0.0.1 255.255.255.252", text)
        self.assertNotIn("10.0.0.1/30", text)

    def test_device_header_comment_present(self):
        self.assertIn("! Device: SW1 (switch)", self._simple())


class TestVlanDedup(unittest.TestCase):
    def test_single_vlan_block_for_repeated_vlan(self):
        text = cg.generate_cli(
            {
                "devices": [{"name": "SW1", "type": "switch"}],
                "interfaces": [
                    {"port": "FastEthernet0/1", "vlan": 10, "device": "SW1"},
                    {"port": "FastEthernet0/2", "vlan": 10, "device": "SW1"},
                    {"port": "FastEthernet0/3", "vlan": 20, "device": "SW1"},
                ],
                "connections": [],
            }
        )
        self.assertEqual(text.count("  vlan 10\n"), 1)
        self.assertEqual(text.count("  vlan 20\n"), 1)

    def test_vlan_blocks_are_sorted(self):
        text = cg.generate_cli(
            {
                "devices": [{"name": "SW1", "type": "switch"}],
                "interfaces": [
                    {"port": "FastEthernet0/1", "vlan": 30, "device": "SW1"},
                    {"port": "FastEthernet0/2", "vlan": 10, "device": "SW1"},
                ],
                "connections": [],
            }
        )
        self.assertLess(text.index("vlan 10"), text.index("vlan 30"))

    def test_interface_without_vlan_defaults_to_vlan_1(self):
        text = cg.generate_cli(
            {
                "devices": [{"name": "SW1", "type": "switch"}],
                "interfaces": [{"port": "FastEthernet0/1", "device": "SW1"}],
                "connections": [],
            }
        )
        self.assertIn("vlan 1", text)
        self.assertIn("switchport access vlan 1", text)


class TestIpAutofill(unittest.TestCase):
    """缺失 IP 的防御性补全（检查点 2），且不得与已有地址冲突。"""

    def test_missing_ip_filled(self):
        text = cg.generate_cli(
            {
                "devices": [{"name": "R1", "type": "router"}],
                "interfaces": [{"port": "FastEthernet0/0", "device": "R1"}],
                "connections": [],
            }
        )
        self.assertIn("ip address 192.168.1.1 255.255.255.0", text)

    def test_autofill_skips_hosts_already_in_use(self):
        text = cg.generate_cli(
            {
                "devices": [{"name": "R1", "type": "router"}, {"name": "R2", "type": "router"}],
                "interfaces": [
                    {"port": "FastEthernet0/0", "ip": "192.168.1.1/24", "device": "R1"},
                    {"port": "FastEthernet0/0", "device": "R2"},  # 应补 192.168.1.2
                ],
                "connections": [],
            }
        )
        self.assertIn("ip address 192.168.1.1 255.255.255.0", text)
        self.assertIn("ip address 192.168.1.2 255.255.255.0", text)
        self.assertNotIn(
            "ip address 192.168.1.1 255.255.255.0\n    no shutdown\n  exit\n  interface "
            "FastEthernet0/0\n    ip address 192.168.1.1",
            text,
        )

    def test_ip_without_prefix_uses_default_mask(self):
        text = cg.generate_cli(
            {
                "devices": [{"name": "R1", "type": "router"}],
                "interfaces": [{"port": "FastEthernet0/0", "ip": "10.1.1.1", "device": "R1"}],
                "connections": [],
            }
        )
        self.assertIn("ip address 10.1.1.1 255.255.255.0", text)

    def test_malformed_existing_ip_does_not_crash(self):
        """已有 IP 格式异常时，用于去重的解析应被忽略而不是抛异常。"""
        text = cg.generate_cli(
            {
                "devices": [{"name": "R1", "type": "router"}],
                "interfaces": [
                    {"port": "FastEthernet0/0", "ip": "not-an-ip", "device": "R1"},
                    {"port": "FastEthernet0/1", "device": "R1"},
                ],
                "connections": [],
            }
        )
        self.assertIn("192.168.1.1", text)


class TestPcBranch(unittest.TestCase):
    """PC 无 IOS CLI：走注释分支给出建议 IP。"""

    def test_pc_gets_comment_not_ios_commands(self):
        text = cg.generate_cli(
            {
                "devices": [{"name": "PC1", "type": "pc"}, {"name": "SW1", "type": "switch"}],
                "interfaces": [{"port": "FastEthernet0", "ip": "192.168.1.10/24", "device": "PC1"}],
                "connections": [],
            }
        )
        self.assertIn("! Device: PC1 (pc, host", text)
        self.assertIn("!   FastEthernet0: 192.168.1.10/24", text)
        self.assertNotIn("interface FastEthernet0\n", text)

    def test_pc_without_ip_shows_dhcp(self):
        text = cg.generate_cli(
            {
                "devices": [{"name": "PC1", "type": "pc"}],
                "interfaces": [{"port": "FastEthernet0", "device": "PC1"}],
                "connections": [],
            }
        )
        # 注意：缺失 IP 会被统一补全，因此这里断言"要么是 DHCP 要么是补全后的地址"
        self.assertTrue("DHCP" in text or "192.168.1." in text)


class TestNoInterfaceFallback(unittest.TestCase):
    """没有任何接口/设备时，仍需保证输出含 exit 与 end。"""

    def test_device_without_interfaces(self):
        text = cg.generate_cli(
            {"devices": [{"name": "SW1", "type": "switch"}], "interfaces": [], "connections": []}
        )
        self.assertIn("! SW1 (switch, no config)", text)
        self.assertIn("end", text.splitlines())
        self.assertIn("exit", text)

    def test_completely_empty_topology(self):
        text = cg.generate_cli({"devices": [], "interfaces": [], "connections": []})
        lines = text.splitlines()
        self.assertEqual(lines[0], "enable")
        # 空配置时也要显式退出配置模式（1 级缩进），再接 end / write memory
        self.assertIn("  exit", lines)
        self.assertIn("end", lines)
        self.assertEqual(lines[-1], "write memory")


class TestErrorPaths(unittest.TestCase):
    def test_connection_to_unknown_device_raises(self):
        with self.assertRaises(ValueError) as ctx:
            cg.generate_cli(
                {
                    "devices": [{"name": "SW1", "type": "switch"}],
                    "interfaces": [],
                    "connections": [{"src": "SW1", "dst": "GHOST"}],
                }
            )
        self.assertIn("不存在的设备", str(ctx.exception))

    def test_unsupported_device_type_raises(self):
        from pydantic import ValidationError

        with self.assertRaises(ValidationError):
            cg.generate_cli(
                {
                    "devices": [{"name": "X", "type": "firewall"}],
                    "interfaces": [],
                    "connections": [],
                }
            )

    def test_interface_with_unknown_device_raises(self):
        with self.assertRaises(ValueError):
            cg.generate_cli(
                {
                    "devices": [{"name": "SW1", "type": "switch"}],
                    "interfaces": [{"port": "FastEthernet0/1", "device": "GHOST"}],
                    "connections": [],
                }
            )


class TestInputNotMutatedInUnexpectedWays(unittest.TestCase):
    """generate_cli 会为缺失 IP 的接口补地址（有意的原地补全），
    但要确保它不会破坏调用方传入的既有值。"""

    def test_existing_values_preserved(self):
        data = {
            "devices": [{"name": "R1", "type": "router"}],
            "interfaces": [{"port": "Fa0/0", "ip": "10.9.9.9/24", "device": "R1"}],
            "connections": [],
        }
        cg.generate_cli(data)
        self.assertEqual(data["interfaces"][0]["ip"], "10.9.9.9/24")


if __name__ == "__main__":
    unittest.main(verbosity=2)
