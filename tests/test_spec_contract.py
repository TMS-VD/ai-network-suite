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


class TestPortNormalisation(unittest.TestCase):
    """端口名归一化：同一物理端口的不同拼写必须被判为同一端口（复核 A8/B1）。"""

    def test_case_and_leading_zero_variants_collapse(self):
        for variant in ("FastEthernet0/1", "fastethernet0/1", "Fa0/1", "FastEthernet0/01"):
            with self.subTest(variant=variant):
                self.assertEqual(spec_contract.normalize_port(variant), "FastEthernet0/1")

    def test_host_port_variants_collapse(self):
        self.assertEqual(spec_contract.normalize_port("FastEthernet0"), "FastEthernet0")
        self.assertEqual(spec_contract.normalize_port("fa0"), "FastEthernet0")

    def test_unknown_forms_are_only_lowercased(self):
        self.assertEqual(spec_contract.normalize_port("Serial0/0/0"), "serial0/0/0")
        self.assertEqual(spec_contract.normalize_port(None), "")
        self.assertEqual(spec_contract.normalize_port("  "), "")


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
