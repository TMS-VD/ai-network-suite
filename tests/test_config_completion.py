"""配置"合理推测补全"的回归用例（第十三轮能力优化的防线）。

背景：用户给的能力测试方案（预设完整拓扑 + 专业提示词作对照，再逐级简化）实测出
**三档都不补齐"用户没说的必需件"**：

============  ==========  ==========  ==========
要素            L1 专业     L2 中       L3 极简
============  ==========  ==========  ==========
DHCP 池        缺          缺          缺
ip helper      缺          缺          缺
Loopback       缺          缺          缺
NAT / ACL      有          缺          缺
============  ==========  ==========  ==========

连 L1 明确写了"内网要有 DHCP 与 DNS 服务"都没落地；而 PC 的 config 是空的
（按设计"通过 DHCP 获取"），**全网没有任何 DHCP 池** → 仿真里没有一台 PC 能拿到 IP。

这些用例钉住"补全逻辑"的契约：补齐、幂等、不改入参、不写错（不给直连网段写静态路由）。
"""

from __future__ import annotations

import copy
import unittest

from ai_network_suite import config_completion as cc


def _spec() -> dict:
    """一个"模型只搭了壳子"的典型产物：有 SVI，但没有池/helper/NAT/Server 地址。"""
    return {
        "devices": [
            {
                "name": "CoreSW",
                "type": "switch",
                "model": "3560-24PS",
                "config": [
                    "hostname CoreSW",
                    "ip routing",
                    "vlan 10",
                    "exit",
                    "interface FastEthernet0/1",
                    "switchport mode access",
                    "switchport access vlan 10",
                    "exit",
                    "interface FastEthernet0/2",
                    "switchport mode access",
                    "switchport access vlan 20",
                    "exit",
                    "interface Vlan10",
                    "ip address 192.168.10.1 255.255.255.0",
                    "exit",
                    "interface Vlan20",
                    "ip address 192.168.20.1 255.255.255.0",
                    "exit",
                ],
            },
            {
                "name": "FW1",
                "type": "router",
                "model": "2811",
                "config": [
                    "hostname FW1",
                    "interface FastEthernet0/0",
                    "ip address 192.168.20.2 255.255.255.0",
                    "no shutdown",
                    "exit",
                    "interface FastEthernet0/1",
                    "ip address 203.0.113.2 255.255.255.0",
                    "no shutdown",
                    "exit",
                    "ip route 0.0.0.0 0.0.0.0 203.0.113.1",
                    "ip route 192.168.10.0 255.255.255.0 192.168.20.1",
                ],
            },
            {"name": "ISP1", "type": "router", "model": "2811", "config": ["hostname ISP1"]},
            {"name": "SRV1", "type": "server", "model": "Server-PT", "config": []},
            {"name": "PC1", "type": "pc", "model": "PC-PT", "config": []},
        ],
        # SRV1 接在 CoreSW 的 Fa0/2 上——而那个口配的是 VLAN **20**；
        # 合成服务器地址必须落在这个网段（放进 VLAN 10 就是错的）。
        "links": [
            {
                "src": "SRV1",
                "src_port": "FastEthernet0",
                "dst": "CoreSW",
                "dst_port": "FastEthernet0/2",
            }
        ],
    }


def _text(spec: dict) -> str:
    return "\n".join("\n".join(d.get("config") or []) for d in spec["devices"])


class TestCompletion(unittest.TestCase):
    def test_dhcp_pool_added_for_each_terminal_vlan(self):
        out = cc.complete_spec_configs(_spec())
        text = _text(out)
        self.assertIn("ip dhcp pool VLAN10", text)
        self.assertIn("ip dhcp pool VLAN20", text)
        # 池的网段与网关必须与 SVI 一致（否则 PC 拿到地址也通不了）
        self.assertIn("network 192.168.10.0 255.255.255.0", text)
        self.assertIn("default-router 192.168.10.1", text)
        self.assertIn("network 192.168.20.0 255.255.255.0", text)
        self.assertIn("default-router 192.168.20.1", text)
        # 网关要排除，否则会发出去
        self.assertIn("ip dhcp excluded-address 192.168.10.1", text)

    def test_server_gets_a_static_address_so_dhcp_can_point_at_it(self):
        out = cc.complete_spec_configs(_spec())
        srv = next(d for d in out["devices"] if d["name"] == "SRV1")
        self.assertTrue(srv["config"], "Server 的配置不能是空的（否则 helper 无处可指）")
        self.assertIn("192.168.20.254", "\n".join(srv["config"]))
        # 池的 DNS 应指向这台服务器
        self.assertIn("dns-server 192.168.20.254", _text(out))

    def test_helper_address_added_under_each_terminal_svi(self):
        out = cc.complete_spec_configs(_spec())
        text = _text(out)
        self.assertEqual(text.count("ip helper-address 192.168.20.254"), 2, text)
        # helper 必须在对应 SVI 段内、紧跟 ip address 之后（顺序错 IOS 不认）
        core = next(d for d in out["devices"] if d["name"] == "CoreSW")["config"]
        idx = core.index("ip address 192.168.10.1 255.255.255.0")
        self.assertEqual(core[idx + 1], "ip helper-address 192.168.20.254")

    def test_firewall_nat_is_completed(self):
        out = cc.complete_spec_configs(_spec())
        fw = "\n".join(next(d for d in out["devices"] if d["name"] == "FW1")["config"])
        self.assertIn("ip nat inside", fw)
        self.assertIn("ip nat outside", fw)
        self.assertIn("access-list 1 permit 192.168.10.0 0.0.0.255", fw)
        self.assertIn("ip nat inside source list 1 interface FastEthernet0/1 overload", fw)

    def test_no_static_route_for_directly_connected_subnet(self):
        """给**直连**网段写静态路由是错的（IOS 优先直连路由，那条纯属误导）。

        能力测试实测抓到过：FW1 的 Fa0/0 就在 192.168.20.0/24 上，
        补全逻辑一开始也给它写了 ``ip route 192.168.20.0 … 192.168.20.1``。
        """
        out = cc.complete_spec_configs(_spec())
        fw = next(d for d in out["devices"] if d["name"] == "FW1")["config"]
        static = [ln for ln in fw if ln.startswith("ip route 192.168.20.0")]
        self.assertEqual(static, [], f"不该给直连网段写静态路由: {static}")
        # 但**非直连**的内网网段要有回程路由
        self.assertIn("ip route 192.168.10.0 255.255.255.0 192.168.20.1", fw)

    def test_edge_router_gets_a_loopback(self):
        out = cc.complete_spec_configs(_spec())
        isp = "\n".join(next(d for d in out["devices"] if d["name"] == "ISP1")["config"])
        self.assertIn("interface Loopback0", isp)
        self.assertIn("8.8.8.8", isp)
        # 防火墙不是"出口"，不该被塞 Loopback
        fw = "\n".join(next(d for d in out["devices"] if d["name"] == "FW1")["config"])
        self.assertNotIn("Loopback", fw)

    def test_completion_is_idempotent_for_config_and_warnings(self):
        """补两次 == 补一次（配置不重复、**说明也不重复**）。

        本模块第一版在这里翻过车：跑两次 DHCP 池从 3 个变 6 个。
        """
        once = cc.complete_spec_configs(_spec())
        twice = cc.complete_spec_configs(copy.deepcopy(once))
        self.assertEqual(_text(once), _text(twice), "二次补全改动了配置")
        self.assertEqual(
            len(once.get("warnings") or []),
            len(twice.get("warnings") or []),
            "二次补全重复追加了说明",
        )

    def test_does_not_mutate_input(self):
        spec = _spec()
        before = copy.deepcopy(spec)
        cc.complete_spec_configs(spec)
        self.assertEqual(spec, before, "补全不得改写入参（契约）")

    def test_existing_model_pool_with_other_name_is_respected(self):
        """模型自己起的池名只要覆盖了同一网段，就不该再补一个（避免同网段两个池）。"""
        spec = _spec()
        core = next(d for d in spec["devices"] if d["name"] == "CoreSW")
        core["config"] += [
            "ip dhcp pool OFFICE",
            "network 192.168.10.0 255.255.255.0",
            "default-router 192.168.10.1",
            "exit",
        ]
        out = cc.complete_spec_configs(spec)
        text = _text(out)
        self.assertIn("ip dhcp pool OFFICE", text)
        self.assertNotIn("ip dhcp pool VLAN10", text, "同一网段不该出现第二个池")
        # 但没被覆盖的 VLAN20 仍要补
        self.assertIn("ip dhcp pool VLAN20", text)

    def test_svi_extraction_handles_real_case_variant(self):
        """真实输出是 ``interface Vlan10``（大写 V、数字紧贴），提取必须认。"""
        cfg = ["interface Vlan10", "ip address 192.168.10.1 255.255.255.0", "exit"]
        self.assertEqual(cc.extract_svi_networks(cfg), {10: ("192.168.10.1", "255.255.255.0")})
        # 离开 SVI 段后不该把别的接口 IP 记到该 VLAN 上
        cfg2 = [
            "interface Vlan10",
            "ip address 192.168.10.1 255.255.255.0",
            "exit",
            "interface FastEthernet0/1",
            "ip address 10.0.0.1 255.255.255.0",
        ]
        self.assertEqual(cc.extract_svi_networks(cfg2), {10: ("192.168.10.1", "255.255.255.0")})


if __name__ == "__main__":
    unittest.main(verbosity=2)
