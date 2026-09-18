"""第十四轮：常用设备扩库的回归用例（防火墙 / 无线 / 哑设备）。

背景：用户要求"继续扩充设备库，确保能够尽可能覆盖常用设备，为后续扩充场景做准备"。
设备库（CPT 8.2 自带 5 大类 192 台 / 144 型号）里剩下的常用设备横跨 20 多个 CPT
类型（`ASA`、`AccessPoint`、`WirelessLanController`、`Hub`、`Bridge`…），
照"一个类型加一条白名单"的做法会让端口语法、兜底白名单、默认口、端口上限、
布局层级各长一份平行清单。本轮改为按**能力**建模（`capabilities` 模块），
本文件钉住三件事：

  1. **新增 6 个设备类别**都能归一、都有模板、都有可用端口；
  2. **端口名是真实的名**，不是 `Port0/1` 这种编造值 —— 第十四轮修掉的缺陷是
     "未知电气类型一律命名成 `Port0/N`"。实测设备库 192 台里有 149 个端口属于
     非链路端点（蓝牙/无线/同轴/电话线/空槽），它们不该得到端口名；
  3. **老行为不被改坏** —— 尤其是配电设备不能被当成可配置主机
     （那个回归是本轮真踩到的：`classify` 兜底成 `pc` 会让配电盘进入配置清单）。

端口名的证据等级见 `capabilities.PORT_NAME_EVIDENCE`：交换机/路由器/主机的命名
已被 `测试示例/*/topology.pkt` 里真实写入的链路端口名验证；本轮新增的
ASA/AP/WLC/集线器属于**推定**（依据真机 IOS 命名惯例），未在 CPT 里实测。
"""

from __future__ import annotations

import unittest

from ai_network_suite import capabilities, nlp_parser, roles, topology_reader

#: 本轮新增型号 -> (CPT 类型, 期望端口清单)。端口清单**逐台实测自设备库原始 XML**，
#: 不是照抄型号规格书：WLC-3504 在 CPT 里就只有 3 个千兆口（第 4、5 个槽为空元素）。
NEW_MODELS: dict[str, tuple[str, list[str]]] = {
    # 防火墙
    "5505": ("ASA", [f"Ethernet0/{i}" for i in range(8)]),
    "5506-X": ("ASA", [f"GigabitEthernet0/{i}" for i in range(9)]),
    "Meraki-MX65W": ("SecurityAppliance", [f"GigabitEthernet0/{i}" for i in range(10)]),
    # 无线
    "AccessPoint-PT": ("AccessPoint", ["FastEthernet0"]),
    "AccessPoint-PT-A": ("AccessPoint", ["FastEthernet0"]),
    "AccessPoint-PT-N": ("AccessPoint", ["FastEthernet0"]),
    "AccessPoint-PT-AC": ("AccessPoint", ["GigabitEthernet0"]),
    "LAP-PT": ("LightWeightAccessPoint", ["GigabitEthernet0"]),
    "3702i": ("LightWeightAccessPoint", ["GigabitEthernet0"]),
    "WLC-PT": ("WirelessLanController", ["GigabitEthernet0/0"]),
    "WLC-2504": ("WirelessLanController", [f"GigabitEthernet0/{i}" for i in range(4)]),
    "WLC-3504": ("WirelessLanController", [f"GigabitEthernet0/{i}" for i in range(3)]),
    "NetworkController": ("NetworkController", ["GigabitEthernet0/0", "GigabitEthernet0/1"]),
    "Linksys-WRT300N": ("WirelessRouter", [f"FastEthernet0/{i}" for i in range(5)]),
    "HomeRouter-PT-AC": (
        "WirelessRouterNewGeneration",
        [f"GigabitEthernet0/{i}" for i in range(5)],
    ),
    "DLC100": ("HomeGateway", [f"FastEthernet0/{i}" for i in range(5)]),
    # 哑设备
    "Hub-PT": ("Hub", [f"FastEthernet0/{i}" for i in range(1, 7)]),
    "Bridge-PT": ("Bridge", ["Ethernet0/1", "Ethernet0/2"]),
    "Repeater-PT": ("Repeater", ["Ethernet0/1", "Ethernet0/2"]),
    "Sniffer": ("Sniffer", ["Ethernet0/1", "Ethernet0/2"]),
    "Meraki-Server": ("MerakiServer", ["FastEthernet0"]),
}


class TestNewDeviceClassesPorts(unittest.TestCase):
    """新类别的端口清单必须与设备库原始数据一致（逐字）。"""

    def test_each_new_model_exposes_exactly_its_real_ports(self):
        for model, (dtype, expected) in NEW_MODELS.items():
            with self.subTest(model=model):
                got = nlp_parser.template_ports(dtype, model)
                self.assertEqual(
                    got,
                    expected,
                    f"{model}（{dtype}）端口清单与实测不符",
                )

    def test_wireless_ports_are_not_named(self):
        """无线/蓝牙口不能得到端口名 —— 它们是 `Port0` 这类假名字的来源。"""
        for model, (dtype, _expected) in NEW_MODELS.items():
            with self.subTest(model=model):
                ports = nlp_parser.template_ports(dtype, model)
                self.assertFalse(
                    [p for p in ports if p.startswith("Port")],
                    f"{model} 出现了编造端口名：{ports}",
                )

    def test_no_class_ever_produces_a_fabricated_port_name(self):
        """任何设备类型 + 任何电气类型都不该产出 `Port`/`Fiber` 这类假名字。"""
        for dtype in (t for _m, (t, _p) in NEW_MODELS.items()):
            for elec in (
                "eBluetooth",
                "eHostWirelessN",
                "eAccessPointWirelessAC",
                "eCopperCoaxial",
                "eModem",
                "",
            ):
                with self.subTest(device_type=dtype, electrical=elec):
                    self.assertEqual(
                        topology_reader._derive_port_name(dtype, elec, {}),
                        "",
                        f"{dtype} + {elec!r} 不该有端口名",
                    )


class TestPortNumberingMatchesRealHardware(unittest.TestCase):
    """端口编号规则（跨电气类型累加）必须与真机一致。"""

    def test_multi_layer_switch_gigabit_follows_fast_ethernet(self):
        """3560-24PS 是 24 个 Fa0/1..24 + 2 个 Gi0/25..26（不是 Gi0/1..2）。"""
        ports = nlp_parser.template_ports("switch", "3560-24PS")
        self.assertIn("FastEthernet0/24", ports)
        self.assertIn("GigabitEthernet0/25", ports)
        self.assertIn("GigabitEthernet0/26", ports)
        self.assertNotIn("GigabitEthernet0/1", ports)

    def test_ie2000_has_no_port_number_gaps(self):
        """IE-2000 的真实布局是 4 个百兆口 + 2 个千兆口，编号连续。

        修前：4 个空槽被命名成 `Port0/1..4`，插在百兆口之前，全局计数从 5 起，
        千兆口落到 `Gi0/5`、`Gi0/6`（端口号凭空跳过 1..4）。
        """
        ports = nlp_parser.template_ports("switch", "IE-2000")
        self.assertEqual(
            ports,
            [
                "FastEthernet0/1",
                "FastEthernet0/2",
                "FastEthernet0/3",
                "FastEthernet0/4",
                "GigabitEthernet0/5",
                "GigabitEthernet0/6",
            ],
        )

    def test_829_keeps_its_two_ethernet_ports(self):
        """修前 `eCopperEthernet` 不在前缀表里，829 的两个以太口直接消失。"""
        ports = nlp_parser.template_ports("router", "829")
        self.assertTrue(
            [p for p in ports if p.startswith("Ethernet0/")],
            f"829 的 eCopperEthernet 口丢了：{ports}",
        )

    def test_routers_count_each_interface_family_separately(self):
        """路由器按电气类型各自编号 —— `1841` 的以太口是 `Fa0/0`、`Fa0/1`，**不是** `Fa0/2`。

        这条是本轮实测抓到的**回归**：一度把路由器也改成"跨电气类型连续编号"，
        于是 1841 的两个百兆口从 `/2` 起——把前一版**已交付**的端口名整体后移，
        属于兼容性破坏。

        第十五轮再补一层：`1841` 的**串口名是三段式** `Serial0/0/0`、`Serial0/0/1`
        （插了 WIC-2T 之后的真名），而我们原来推成 `Serial0/0`、`Serial0/1` —— 错的。
        依据：用户实测样本 `设备库/connections.pkt` 与官方 `Multilevel_DNS.pkt` 的
        `RUNNINGCONFIG` 都是三段式。所以 `1841` 进了 `MODEL_PORT_NAMES`（以实测为准）。
        """
        self.assertEqual(
            nlp_parser.template_ports("router", "1841"),
            ["Serial0/0/0", "Serial0/0/1", "FastEthernet0/0", "FastEthernet0/1"],
        )
        self.assertEqual(
            nlp_parser.template_ports("router", "CGR1240"),
            [
                "GigabitEthernet0/0",
                "FastEthernet0/0",
                "FastEthernet0/1",
                "FastEthernet0/2",
                "FastEthernet0/3",
                "GigabitEthernet0/1",
                "GigabitEthernet0/2",
            ],
        )
        # 2621XM 现在也走实测名（用户样本里它只出现过 Serial0/0 这一个口）
        self.assertEqual(nlp_parser.template_ports("router", "2621XM"), ["Serial0/0"])

    def test_switches_count_continuously_across_families(self):
        """交换机反过来：端口号跨电气类型连续（`Fa0/1..24` 接 `Gi0/25..26`）。"""
        self.assertEqual(
            nlp_parser.template_ports("switch", "IE-2000"),
            [
                "FastEthernet0/1",
                "FastEthernet0/2",
                "FastEthernet0/3",
                "FastEthernet0/4",
                "GigabitEthernet0/5",
                "GigabitEthernet0/6",
            ],
        )

    def test_firewall_ports_are_ethernet_on_the_5505(self):
        port, note = nlp_parser._fix_port("ASA", "Ethernet0/3", "5505")
        self.assertEqual(port, "Ethernet0/3")
        self.assertIsNone(note)

    def test_firewall_rejects_a_port_it_does_not_have(self):
        port, note = nlp_parser._fix_port("ASA", "Ethernet0/9", "5505")
        self.assertEqual(port, "Ethernet0/0")
        self.assertIsNotNone(note)

    def test_access_point_port_scheme(self):
        self.assertEqual(nlp_parser.default_port_for("ap", "AccessPoint-PT"), "FastEthernet0")
        self.assertEqual(
            nlp_parser.default_port_for("ap", "AccessPoint-PT-AC"),
            "GigabitEthernet0",
        )

    def test_hub_ports_start_at_one(self):
        self.assertEqual(nlp_parser.default_port_for("hub", "Hub-PT"), "FastEthernet0/1")
        port, note = nlp_parser._fix_port("Hub", "FastEthernet0/7", "Hub-PT")
        self.assertEqual(port, "FastEthernet0/1")
        self.assertIsNotNone(note)


class TestDeviceClassClassification(unittest.TestCase):
    """类别归一：新类型要认得出，未知类型要**不认**（不能兜底成主机）。"""

    def test_new_types_map_to_their_classes(self):
        for dtype, want in (
            ("ASA", "firewall"),
            ("SecurityAppliance", "firewall"),
            ("AccessPoint", "ap"),
            ("LightWeightAccessPoint", "ap"),
            ("WirelessLanController", "wlc"),
            ("NetworkController", "wlc"),
            ("WirelessRouter", "wireless_router"),
            ("WirelessRouterNewGeneration", "wireless_router"),
            ("HomeGateway", "wireless_router"),
            ("Hub", "hub"),
            ("Bridge", "repeater"),
            ("Repeater", "repeater"),
            ("Sniffer", "repeater"),
        ):
            with self.subTest(device_type=dtype):
                self.assertEqual(capabilities.classify(dtype), want)

    def test_unknown_type_is_not_classified_as_a_host(self):
        """回归：配电设备曾被兜底成 `pc`，于是进了"需要生成配置"的清单。"""
        for dtype in ("Power Distribution Device", "MultiuserConnection", "", "Cloud"):
            with self.subTest(device_type=dtype):
                self.assertIsNone(capabilities.classify(dtype))

    def test_classify_is_idempotent_on_its_own_output(self):
        """`classify(classify(t))` 必须等于 `classify(t)`。

        第十五轮的真实缺陷：类别表里只登记了 CPT 的写法（`accesspoint`、
        `wirelesslancontroller`），没有登记**我们自己的类别名** `ap`/`wlc`，
        于是 `classify("ap")` 返回 `None`。后果不只是"不好看"——`nlp_parser` 的
        离线解析路径直接拿 **spec 的 `type` 字段**（提示词教模型写的就是 `ap`/`wlc`）
        来校验，于是 `type="ap"` 被判成"不受支持"、**整份 spec 生成失败**。

        为什么之前没被发现：第十四轮的用例只传 CPT 类型名，从没传过规范类别名。
        不幂等的归一函数是个通用的坑，所以立一条通用断言。
        """
        for key in capabilities.DEVICE_CLASSES:
            with self.subTest(cls=key):
                self.assertEqual(capabilities.classify(key), key)
        # CPT 侧写法同样要收敛到同一个类别
        for cpt_type, want in (
            ("AccessPoint", "ap"),
            ("LightWeightAccessPoint", "ap"),
            ("WirelessLanController", "wlc"),
            ("MultiLayerSwitch", "switch"),
            ("ASA", "firewall"),
            ("SecurityAppliance", "firewall"),
        ):
            with self.subTest(cpt_type=cpt_type):
                self.assertEqual(capabilities.classify(cpt_type), want)

    def test_power_distribution_device_is_not_configurable(self):
        self.assertFalse(topology_reader._category("Power Distribution Device") == "pc")
        self.assertEqual(topology_reader._category("Power Distribution Device"), "other")

    def test_firewall_and_wireless_router_are_configurable(self):
        self.assertTrue(capabilities.DEVICE_CLASSES["firewall"].configurable)
        self.assertTrue(capabilities.DEVICE_CLASSES["wireless_router"].configurable)

    def test_ap_hub_repeater_are_not_configurable(self):
        for key in ("ap", "hub", "repeater"):
            with self.subTest(cls=key):
                self.assertFalse(capabilities.DEVICE_CLASSES[key].configurable)


class TestRolesAndLayoutForNewTypes(unittest.TestCase):
    """角色与布局：新类型要有合理的层次，不能全挤在同一层。"""

    def test_firewall_type_is_recognised_even_with_a_plain_name(self):
        self.assertEqual(roles.classify("GW1", "firewall"), roles.Role.FIREWALL)

    def test_access_point_stays_below_core(self):
        ap_tier = roles.layout_tier("AP1", "ap")
        core_tier = roles.layout_tier("CoreSW", "switch", "3560-24PS")
        self.assertGreater(ap_tier, core_tier, "AP 不该跑到核心交换机上方")

    def test_hub_is_not_placed_above_the_access_switch(self):
        hub_tier = roles.layout_tier("HUB1", "hub")
        sw_tier = roles.layout_tier("SW1", "switch")
        self.assertGreaterEqual(hub_tier, sw_tier)


class TestModelAliasResolution(unittest.TestCase):
    """型号归一：照抄规范名必须精确命中（本轮修掉一个真实误配）。"""

    def test_writing_the_canonical_name_returns_that_exact_model(self):
        """注意第一个参数是**目录里的类型**（firewall/ap/hub…），不是 CPT 类型。

        `canonical_model(device_type, model_hint)` 的类型校验比的是
        `MODEL_CATALOG[规范名][0]`，与 `TOPOLOGY_SPEC` 的 `type` 字段同一套词汇。
        """
        for model, (_cpt_type, expected_ports) in NEW_MODELS.items():
            dtype = roles.MODEL_CATALOG[model][0]
            with self.subTest(model=model):
                self.assertEqual(
                    roles.canonical_model(dtype, model),
                    model,
                    f"逐字写规范名 {model} 却没归一回自己",
                )
                self.assertTrue(expected_ports)

    def test_ap_generations_do_not_collide(self):
        """`AccessPoint-PT` 曾经被解成 `AccessPoint-PT-A`（短别名 + 包含式回退）。"""
        for dtype, model in (
            ("ap", "AccessPoint-PT"),
            ("ap", "AccessPoint-PT-A"),
            ("ap", "AccessPoint-PT-N"),
            ("ap", "AccessPoint-PT-AC"),
        ):
            with self.subTest(model=model):
                self.assertEqual(roles.canonical_model(dtype, model), model)

    def test_type_mismatch_still_refuses(self):
        """类型与型号不配套时必须返回 None（老行为不能丢）。"""
        self.assertIsNone(roles.canonical_model("router", "2960"))
        self.assertIsNone(roles.canonical_model("switch", "5505"))


class TestNewTypesBuildable(unittest.TestCase):
    """新类型必须能真的写进 `.pkt` 并读回，而不是只进了白名单。"""

    def test_template_type_check_accepts_matching_pairs(self):
        from ai_network_suite import topology_builder as tb

        for dtype, model, expect_ok in (
            ("firewall", "5505", True),
            ("firewall", "Meraki-MX65W", True),
            ("wlc", "WLC-2504", True),
            ("ap", "AccessPoint-PT", True),
            ("hub", "Hub-PT", True),
            ("repeater", "Bridge-PT", True),
            # 类型不配套：交换机模板不能被当防火墙用
            ("firewall", "2960-24TT", False),
            ("switch", "5505", False),
        ):
            with self.subTest(device_type=dtype, model=model):
                bank = tb._bank_templates()
                el = bank.get(model.lower())
                self.assertIsNotNone(el, f"模板银行里没有 {model}")
                self.assertEqual(
                    tb._template_type_ok(el, dtype),
                    expect_ok,
                    f"{dtype} + {model} 的类型校验结果不符预期",
                )


class TestCapabilityEvidenceIsDeclared(unittest.TestCase):
    """证据等级必须覆盖所有类别 —— 免得把"推定"当成"实测"写进文档。"""

    def test_every_class_has_an_evidence_level(self):
        for key in capabilities.DEVICE_CLASSES:
            with self.subTest(cls=key):
                self.assertIn(key, capabilities.PORT_NAME_EVIDENCE)

    def test_new_common_models_table_matches_reality(self):
        """`NEW_COMMON_MODELS` 是文档与用例共用的清单，必须与模板一致。"""
        for model, (dtype, _cls, count) in capabilities.NEW_COMMON_MODELS.items():
            with self.subTest(model=model):
                self.assertEqual(
                    len(nlp_parser.template_ports(dtype, model)),
                    count,
                    f"{model} 的端口数与 NEW_COMMON_MODELS 声明的不符",
                )


if __name__ == "__main__":
    unittest.main()
