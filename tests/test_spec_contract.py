"""拓扑规格结构契约的测试（:mod:`ai_network_suite.spec_contract`）。

为什么需要这些测试
------------------
对抗式复核（B-2/B-3/B-4/B-7）确认：``None``、列表、字符串、缺字段的规格会让
``spec.get`` / ``d["name"]`` 抛 **AttributeError / KeyError**，消息里既没有
字段名也没有位置，用户拿到手完全无法据此修正提示词；而"同一端口接两台设备"
这种物理上不可能的规格此前能被原样写进 ``.pkt``。

因此这里把"畸形输入 → 带定位信息的 ValueError"与"重复端口必须被找出"
钉成断言。派生类必须仍是 ``ValueError``——CLI/GUI 都用它统一兜底。
"""

from __future__ import annotations

import unittest

from ai_network_suite import spec_contract
from ai_network_suite.spec_contract import SpecValidationError

GOOD = {
    "devices": [
        {"name": "SW1", "type": "switch", "model": "2960-24TT"},
        {"name": "PC1", "type": "pc"},
    ],
    "links": [
        {"src": "SW1", "src_port": "FastEthernet0/1", "dst": "PC1", "dst_port": "FastEthernet0"}
    ],
}


class TestValidateSpec(unittest.TestCase):
    def test_valid_spec_passes_and_is_returned_as_is(self):
        self.assertIs(spec_contract.validate_spec(GOOD), GOOD)

    def test_error_type_is_value_error_subclass(self):
        """CLI/GUI 用 `except ValueError` 兜底，因此必须是 ValueError 的子类。"""
        self.assertTrue(issubclass(SpecValidationError, ValueError))
        with self.assertRaises(ValueError):
            spec_contract.validate_spec(None)

    def test_malformed_inputs_raise_with_location(self):
        """每条畸形输入都要抛 ValueError，且消息里带字段定位。"""
        cases = [
            (None, "spec 必须是 dict"),
            ([1, 2], "spec 必须是 dict"),
            ({"devices": "abc"}, "devices 必须是列表"),
            ({"devices": {"a": 1}}, "devices 必须是列表"),
            ({"devices": [None]}, "devices[0] 必须是对象"),
            ({"devices": [{"type": "switch"}]}, "devices[0] 缺少有效的 name"),
            ({"devices": [{"name": "   "}]}, "devices[0] 缺少有效的 name"),
            ({"devices": [{"name": "A"}, {"name": " A "}]}, "与 devices[0] 重复"),
            ({"devices": [], "links": "xy"}, "links 必须是列表"),
            ({"devices": [], "links": [42]}, "links[0] 必须是对象"),
            ({"devices": [], "links": [{"dst": "A"}]}, "links[0] 缺少有效的 src"),
            ({"devices": [], "links": [{"src": "A", "dst": ""}]}, "links[0] 缺少有效的 dst"),
            (
                {"devices": [], "links": [{"src": "A", "dst": "B", "src_port": 7}]},
                "src_port 必须是字符串",
            ),
            ({"devices": [], "warnings": "not-a-list"}, "warnings 必须是字符串列表"),
            ({"devices": [], "warnings": [1]}, "warnings 必须是字符串列表"),
            ({"devices": [{"name": "A", "model": 7}]}, "model 必须是字符串"),
        ]
        for spec, expected in cases:
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError) as ctx:
                    spec_contract.validate_spec(spec)
                self.assertIn(
                    expected,
                    str(ctx.exception),
                    f"错误信息缺少定位/原因: {ctx.exception}",
                )

    def test_type_is_only_required_when_asked(self):
        """布局质量检查不需要 type；写 .pkt 的路径必须要求 type。"""
        spec = {"devices": [{"name": "X"}], "links": []}
        spec_contract.validate_spec(spec)
        with self.assertRaises(ValueError) as ctx:
            spec_contract.validate_spec(spec, require_type=True)
        self.assertIn("type", str(ctx.exception))

    def test_ports_are_only_required_when_asked(self):
        """布局只需设备名；写 XML 时缺端口必须报错（否则写出空端口名）。"""
        spec = {"devices": [{"name": "A"}, {"name": "B"}], "links": [{"src": "A", "dst": "B"}]}
        spec_contract.validate_spec(spec)
        with self.assertRaises(ValueError) as ctx:
            spec_contract.validate_spec(spec, require_ports=True)
        self.assertIn("src_port", str(ctx.exception))

    def test_missing_devices_key_is_tolerated_by_contract(self):
        """缺 devices 键在契约层是可容忍的（空拓扑），由 builder 报"至少需要一个设备"。"""
        spec_contract.validate_spec({})

    def test_explicit_none_devices_is_rejected(self):
        """键存在但值为 None 属非法（与文档"devices 必须是列表"一致，复核 A18）。"""
        with self.assertRaises(ValueError) as ctx:
            spec_contract.validate_spec({"devices": None})
        self.assertIn("NoneType", str(ctx.exception))
        with self.assertRaises(ValueError):
            spec_contract.validate_spec({"devices": [], "links": None})

    def test_overlong_device_name_is_rejected(self):
        spec = {"devices": [{"name": "A" * 200, "type": "pc"}], "links": []}
        with self.assertRaises(ValueError) as ctx:
            spec_contract.validate_spec(spec, require_type=True)
        self.assertIn("过长", str(ctx.exception))

    def test_config_must_be_a_list_of_strings(self):
        """`config` 的类型必须校验（第五轮复核 B7）。

        不校验的后果（复核实测）：`config` 是**字符串**时，下游
        `topology_builder` 会逐**字符**写成一行行配置（"hostname SW1" → 11 行单字符），
        产物静默损坏且仍报"生成成功"；是整数/嵌套列表时抛裸英文 `AttributeError`。
        """
        for bad_config, expected in (
            ("hostname SW1", "必须是字符串列表"),
            (123, "必须是字符串列表"),
            ([["hostname SW1"]], "必须是字符串"),
            ([1, 2], "必须是字符串"),
        ):
            spec = {"devices": [{"name": "SW1", "type": "switch", "config": bad_config}]}
            with self.subTest(config=bad_config), self.assertRaises(ValueError) as ctx:
                spec_contract.validate_spec(spec, require_type=True)
            self.assertIn(expected, str(ctx.exception))
            self.assertIn("devices[0]", str(ctx.exception))

    def test_valid_config_still_passes(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch", "config": ["hostname SW1", "vlan 10"]},
                {"name": "PC1", "type": "pc", "config": []},
            ],
            "links": [],
        }
        self.assertIs(spec_contract.validate_spec(spec, require_type=True), spec)

    def test_xml_illegal_characters_are_rejected_with_location(self):
        """XML 1.0 无法表示的码位必须被拒绝（第五轮复核 M6/V7）。

        为什么必须拦：``ElementTree`` 会把这些字符**原样**写进 `.pkt`——写盘"成功"，
        但 CPT 与任何 XML 解析器都读不回来（``not well-formed``），错误被推迟到用户
        打开文件那一刻。XML 无法用字符引用表示它们，所以只能拒绝。
        这里逐字段验证，并把"给出 U+XXXX 定位"钉住（否则短路掉检测也不红）。
        """
        cases = (
            ("name", "PC1\x00X"),
            ("name", "PC\x0bY"),
            ("type", "switch\x1f"),
            ("model", "2960\x0e"),
            ("config", ["hostname SW1", "banner\x00motd"]),
        )
        for field, value in cases:
            device = {"name": "SW1", "type": "switch"}
            device[field] = value
            spec = {"devices": [device], "links": []}
            with self.subTest(field=field, value=repr(value)), self.assertRaises(ValueError) as ctx:
                spec_contract.validate_spec(spec, require_type=True)
            message = str(ctx.exception)
            self.assertIn("XML 非法字符", message)
            self.assertIn("U+", message, f"缺少码位定位：{message}")

    def test_normal_unicode_is_not_rejected(self):
        """正常的中文/emoji/制表符不能被误拒（XML 允许 \\t 与全部可打印 Unicode）。"""
        spec = {
            "devices": [
                {
                    "name": "核心交换机🚀",
                    "type": "switch",
                    "config": ["hostname SW1", "\tswitchport mode access", "banner 中文"],
                }
            ],
            "links": [],
        }
        self.assertIs(spec_contract.validate_spec(spec, require_type=True), spec)

    def test_xml10_legal_c1_characters_are_not_rejected(self):
        """``\\x7f``-``\\x9f`` 在 XML 1.0 里**是合法字符**，不得误拒（第七轮验收 B-7）。

        依据 XML 1.0 的 ``Char`` 产生式（``#x20-#xD7FF`` 合法），DEL 与 C1 控制区
        都属于合法范围；实测 ``ElementTree`` 能写入并原样回读。此前把它们一并拒绝，
        理由写的是"XML 无法表示"——理由不成立，而且会误拒从 Windows-1252 粘贴进来
        的常见文本（``\\x92`` 是右单引号）。这里把"只拒真正非法的码位"钉住。
        """
        for ch in ("\x7f", "\x85", "\x92", "\x9f"):
            spec = {
                "devices": [{"name": "SW1", "type": "switch", "config": [f"banner{ch}motd"]}],
                "links": [],
            }
            with self.subTest(char=repr(ch)):
                self.assertIs(spec_contract.validate_spec(spec, require_type=True), spec)


class TestPortNormalisation(unittest.TestCase):
    """端口名归一化：同一物理端口的不同拼写必须被判为同一端口（复核 A8/B1）。"""

    def test_case_and_leading_zero_variants_collapse(self):
        for variant in ("FastEthernet0/1", "fastethernet0/1", "Fa0/1", "FastEthernet0/01"):
            with self.subTest(variant=variant):
                self.assertEqual(spec_contract.normalize_port(variant), "FastEthernet0/1")

    def test_format_characters_and_fullwidth_are_normalised(self):
        """零宽/格式字符与全角数字不得成为绕过查重的路径（第五轮复核 B8）。

        复核实测：``FastEthernet0/1`` 与 ``FastEthernet0/1\\u200e`` 被判为不同端口，
        于是 ``build_pkt`` 能把两条电缆写进同一个物理口。这里把
        "所有 Unicode 格式字符（Cf）+ NFKC 归一化"这条约束钉住。
        """
        variants = (
            "FastEthernet0/1\u200b",
            "FastEthernet0/1\u200e",
            "FastEthernet0/1\u200f",
            "FastEthernet0/1\u00ad",
            "FastEthernet0/1\u180e",
            "FastEthernet0/1\u061c",
            "FastEthernet0/1\u2066",
            "FastEthernet\uff10/1",  # 全角 0
            "Fast Eth 0/1",
            "FastEthernet 0/ 1",
        )
        for variant in variants:
            with self.subTest(variant=repr(variant)):
                self.assertEqual(
                    spec_contract.normalize_port(variant),
                    "FastEthernet0/1",
                    f"{variant!r} 未被归一成同一物理端口",
                )

    def test_host_port_variants_collapse(self):
        self.assertEqual(spec_contract.normalize_port("FastEthernet0"), "FastEthernet0")
        self.assertEqual(spec_contract.normalize_port("fa0"), "FastEthernet0")

    def test_unknown_forms_are_only_lowercased(self):
        self.assertEqual(spec_contract.normalize_port("Serial0/0/0"), "serial0/0/0")
        self.assertEqual(spec_contract.normalize_port(None), "")
        self.assertEqual(spec_contract.normalize_port("  "), "")

    def test_port_family_abbreviations_collapse(self):
        """``Gi0/1`` / ``GigE0/1`` / ``GigabitEthernet0/1`` 是同一个物理口（B-8）。

        第七轮验收实测：兜底分支只做小写归一，于是这几种拼写被判成不同端口，
        ``build_pkt``（文档化的公共 API）能把两条电缆写进同一个口。产品主流程
        由 `_fix_port` 先行规范化兜住，但公共 API 必须自己成立。
        """
        groups = {
            "gigabitethernet0/1": (
                "GigabitEthernet0/1",
                "Gi0/1",
                "GigE0/1",
                "GE0/1",
                "gigabit ethernet 0/1",
                "GigabitEthernet0/1.",
                "GigabitEthernet0//1",
                "GigabitEthernet0\\1",
            ),
            "serial0/0/0": ("Serial0/0/0", "S0/0/0", "Ser 0/0/0", "Se0/0/0", "se 0/0/0"),
            "management0": ("Management0", "Mgmt0", "Ma0"),
        }
        for expected, variants in groups.items():
            for variant in variants:
                with self.subTest(variant=variant):
                    self.assertEqual(
                        spec_contract.normalize_port(variant),
                        expected,
                        f"{variant!r} 未折叠成 {expected!r}",
                    )

    def test_port_family_prefix_is_not_replaced_without_a_following_digit(self):
        """族名折叠必须"别名后面紧跟数字"，不能凭空拼出族名（第八轮 F-3）。

        早期实现是**无边界**前缀替换：``GEthernet0/1`` 先被 ``ge`` 吃掉，再拼上
        ``gigabitethernet``，得到 ``gigabitethernetthernet0/1``（凭空造出
        ``thernet``）；``switch0`` 同理变成 ``serialwitch0``。这类拼坏的名字会被
        写进 ``.pkt`` 与配置，比"没折叠"更糟。
        """
        for text, forbidden in (
            ("GEthernet0/1", "thernetthernet"),
            ("GEthernet0/1", "gigabitethernetthernet"),
            ("switch0", "serialwitch"),
            ("serialize0", "serialialize"),
            ("managementx0", "managementx0management"),
            ("giggle0", "gigabitethernetgle"),
        ):
            with self.subTest(text=text):
                got = spec_contract.normalize_port(text)
                self.assertNotIn(forbidden, got, f"{text!r} 被拼坏了: {got!r}")

    def test_duplicate_detection_sees_family_abbreviations(self):
        """查重必须把族名缩写视为同一端口（与上一条配套的端到端判据）。"""
        spec = {
            "links": [
                {"src": "SW1", "src_port": "Gi0/1", "dst": "PC1", "dst_port": "FastEthernet0"},
                {
                    "src": "SW1",
                    "src_port": "GigabitEthernet0/1",
                    "dst": "PC2",
                    "dst_port": "FastEthernet0",
                },
            ]
        }
        self.assertTrue(
            spec_contract.find_duplicate_ports(spec),
            "Gi0/1 与 GigabitEthernet0/1 未被判为重复端口",
        )


class TestSelfLoopDetection(unittest.TestCase):
    def test_self_loop_is_found(self):
        spec = {"links": [{"src": "A", "dst": "A"}, {"src": "A", "dst": "B"}]}
        found = spec_contract.find_self_loops(spec)
        self.assertEqual(len(found), 1)
        self.assertIn("links[0]", found[0])

    def test_whitespace_variant_is_still_a_self_loop(self):
        spec = {"links": [{"src": " A ", "dst": "A"}]}
        self.assertEqual(len(spec_contract.find_self_loops(spec)), 1)

    def test_no_self_loop(self):
        spec = {"links": [{"src": "A", "dst": "B"}]}
        self.assertEqual(spec_contract.find_self_loops(spec), [])


class TestFindDuplicatePorts(unittest.TestCase):
    def test_clean_spec_has_no_duplicates(self):
        self.assertEqual(spec_contract.find_duplicate_ports(GOOD), [])

    def test_duplicate_on_same_device_is_found(self):
        spec = {
            "devices": [{"name": "SW1"}, {"name": "PC1"}, {"name": "PC2"}],
            "links": [
                {"src": "SW1", "src_port": "FastEthernet0/1", "dst": "PC1", "dst_port": ""},
                {"src": "SW1", "src_port": "FastEthernet0/1", "dst": "PC2", "dst_port": ""},
            ],
        }
        found = spec_contract.find_duplicate_ports(spec)
        self.assertEqual(len(found), 1)
        self.assertIn("SW1", found[0])
        self.assertIn("FastEthernet0/1", found[0])
        self.assertIn("2 条链路", found[0])

    def test_same_port_number_on_different_devices_is_not_duplicate(self):
        spec = {
            "devices": [{"name": "SW1"}, {"name": "SW2"}],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "SW2",
                    "dst_port": "FastEthernet0/1",
                }
            ],
        }
        self.assertEqual(spec_contract.find_duplicate_ports(spec), [])

    def test_empty_ports_are_ignored(self):
        """空端口由"缺失端口"路径处理，不计入重复。"""
        spec = {
            "devices": [{"name": "SW1"}],
            "links": [
                {"src": "SW1", "src_port": "", "dst": "SW1", "dst_port": ""},
            ],
        }
        self.assertEqual(spec_contract.find_duplicate_ports(spec), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
