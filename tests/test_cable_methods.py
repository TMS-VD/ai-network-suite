"""第十五轮：**连接方式**（CPT 连接工具栏里的那些线）的回归用例。

用户提问："还需要注意的是，如图所示的连接方式没有专门存入过，我需要确定模型是否能
根据需要使用不同的连接方式。"

答案分两半：**改之前不能**（写死骨架里那一条铜缆直通），**现在能了**。本文件钉住：

  1. 连接方式登记表与官方数据一致（取值、结构差异）；
  2. `links[].cable` 真的改写 `.pkt` 里的 `LINK/TYPE` 与 `CABLE/TYPE`；
  3. **非铜缆介质不写 `CABLE/TYPE`** —— 这是官方 800 条链路里的事实，
     写上去反而偏离实证；
  4. 串口链路带 `DCEDEV`/`DCEPORT`；
  5. **不指定 `cable` 时行为与历轮完全一致**（不引入回归）；
  6. 错别字与"我们故意不支持的介质"要在契约层就报错，而不是静默退回直通。

证据来源见 `capabilities.CABLE_METHODS` 上方的注释：CPT 8.2.2 安装目录
`saves/` 下 263 个 Cisco 官方拓扑（解密成功 238 个 / 800 条链路）的实测统计。
"""

from __future__ import annotations

import unittest
from typing import ClassVar

from ai_network_suite import capabilities, spec_contract
from ai_network_suite import topology_builder as tb
from ai_network_suite.pkt_crypto import decrypt_pkt_bytes
from ai_network_suite.topology_reader import parse_topology_xml

SKELETON = tb._DEFAULT_SKELETON


def _build_xml(spec: dict) -> str:
    """构建 .pkt 并返回**解密后的 XML 文本**（不落盘）。"""
    xml = decrypt_pkt_bytes(tb.build_pkt(spec, str(SKELETON)))
    return xml if isinstance(xml, str) else xml.decode("utf-8", "replace")


class TestCableMethodTable(unittest.TestCase):
    """登记表本身：取值、枚举、结构差异。"""

    def test_every_verified_method_matches_official_enums(self):
        """`verified` 的取值必须逐字等于官方文件里出现过的枚举。"""
        for key, want_link, want_cable in (
            ("straight", "eCopper", "eStraightThrough"),
            ("cross", "eCopper", "eCrossOver"),
            ("serial", "eSerial", None),
            ("coaxial", "eCoaxial", None),
            ("phone", "ePhoneLine", None),
        ):
            with self.subTest(cable=key):
                m = capabilities.CABLE_METHODS[key]
                self.assertEqual(m.cpt_link_type, want_link)
                self.assertEqual(m.cpt_cable_type, want_cable)
                self.assertEqual(m.evidence, "verified")

    def test_only_copper_carries_a_cable_type(self):
        """只有铜缆以太网有 `CABLE/TYPE` —— 官方 800 条链路里的事实。

        串口/同轴/电话线在 CPT 里各只有一种线，所以**不存**这个元素。
        如果哪天有人"顺手"给它们也补一个 `CABLE/TYPE`，这条用例会拦下来。
        """
        for key, m in capabilities.CABLE_METHODS.items():
            with self.subTest(cable=key):
                if m.cpt_link_type == "eCopper":
                    self.assertIsNotNone(m.cpt_cable_type)
                else:
                    self.assertIsNone(
                        m.cpt_cable_type,
                        f"{key}（{m.cpt_link_type}）不该有 CABLE/TYPE",
                    )

    def test_serial_declares_its_extra_fields(self):
        self.assertEqual(set(capabilities.CABLE_METHODS["serial"].needs), {"DCEDEV", "DCEPORT"})

    def test_fiber_is_deliberately_absent(self):
        """光纤故意不支持：官方 238 个拓扑里没有一条 `eFiber` 链路。

        这条用例记录的是**一个刻意的决定**，不是遗漏——所以写成断言而不是注释，
        免得后人以为是忘了加。
        """
        self.assertNotIn("fiber", capabilities.CABLE_METHODS)
        self.assertIsNone(capabilities.normalize_cable("fiber"))
        self.assertIsNone(capabilities.normalize_cable("光纤"))

    def test_auto_cable_only_commits_when_the_medium_is_unambiguous(self):
        """自动选线只在"端口类型本身就能定线"时才切换介质。

        铜缆一律 `straight`：PC↔交换机与交换机↔交换机**都是**
        `eCopperFastEthernet ↔ eCopperFastEthernet`，前者要直通、后者要交叉，
        只看电气类型分不开——凭它推断会给出理直气壮的错答案。
        """
        self.assertEqual(
            capabilities.auto_cable("eCopperFastEthernet", "eCopperFastEthernet"),
            "straight",
        )
        self.assertEqual(capabilities.auto_cable("eSerial", "eSerial"), "serial")
        self.assertEqual(capabilities.auto_cable("eCopperCoaxial", "eCopperCoaxial"), "coaxial")
        self.assertEqual(capabilities.auto_cable("eModem", "eModem"), "phone")

    def test_prompt_vocabulary_lists_every_method(self):
        text = capabilities.cable_vocabulary_for_prompt()
        for key in capabilities.CABLE_METHODS:
            with self.subTest(cable=key):
                self.assertIn(key, text)


class TestCableIsWrittenToPkt(unittest.TestCase):
    """连接方式必须真的落到 `.pkt` 的 XML 里。"""

    SPEC: ClassVar[dict] = {
        "devices": [
            {"name": "R1", "type": "router", "model": "2811"},
            {"name": "R2", "type": "router", "model": "2811"},
        ],
        "links": [],
    }

    def _xml(self, cable: str | None, extra: dict | None = None) -> str:
        link = {
            "src": "R1",
            "src_port": "FastEthernet0/0",
            "dst": "R2",
            "dst_port": "FastEthernet0/0",
        }
        if cable:
            link["cable"] = cable
        if extra:
            link.update(extra)
        return _build_xml({**self.SPEC, "links": [link]})

    def test_default_is_unchanged_straight_through(self):
        """不指定 `cable` → 与历轮完全一致（`eCopper` + `eStraightThrough`）。"""
        xml = self._xml(None)
        self.assertIn("<TYPE>eCopper</TYPE>", xml)
        self.assertIn("<TYPE>eStraightThrough</TYPE>", xml)

    def test_cross_is_written(self):
        xml = self._xml("cross")
        self.assertIn("<TYPE>eCopper</TYPE>", xml)
        self.assertIn("<TYPE>eCrossOver</TYPE>", xml)
        self.assertNotIn("eStraightThrough", xml)

    def test_serial_changes_the_outer_type_and_drops_cable_type(self):
        """串口：外层变 `eSerial`，且**不写** `CABLE/TYPE`，改带 DCE 字段。"""
        spec = {
            "devices": [
                {"name": "R1", "type": "router", "model": "2811"},
                {"name": "R2", "type": "router", "model": "2811"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "Serial0/0/0",
                    "dst": "R2",
                    "dst_port": "Serial0/0/0",
                    "cable": "serial",
                    "dce": "src",
                }
            ],
        }
        text = _build_xml(spec)
        self.assertIn("<TYPE>eSerial</TYPE>", text)
        self.assertNotIn("eStraightThrough", text)
        self.assertNotIn("eCrossOver", text)
        self.assertIn("<DCEDEV>", text)
        self.assertIn("<DCEPORT>Serial0/0/0</DCEPORT>", text)

    def test_dce_can_be_put_on_the_other_end(self):
        spec = {
            "devices": [
                {"name": "R1", "type": "router", "model": "2811"},
                {"name": "R2", "type": "router", "model": "2811"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "Serial0/0/0",
                    "dst": "R2",
                    "dst_port": "Serial0/0/0",
                    "cable": "serial",
                    "dce": "dst",
                }
            ],
        }
        text = _build_xml(spec)
        # DCE 在 dst 端时，DCEDEV 不应等于 R1 的 save-ref-id
        start = text.index("<DCEDEV>") + len("<DCEDEV>")
        end = text.index("</DCEDEV>")
        dce_dev = text[start:end]
        from_el = text.index("<FROM>") + len("<FROM>")
        from_end = text.index("</FROM>")
        self.assertNotEqual(dce_dev, text[from_el:from_end])

    def test_cable_is_reported_by_the_reader(self):
        """读回时链路仍然成立（连接方式不破坏拓扑结构）。"""
        spec = {
            **self.SPEC,
            "links": [
                {
                    "src": "R1",
                    "src_port": "FastEthernet0/0",
                    "dst": "R2",
                    "dst_port": "FastEthernet0/0",
                    "cable": "cross",
                }
            ],
        }
        data = parse_topology_xml(_build_xml(spec))
        self.assertEqual(len(data["devices"]), 2)
        self.assertEqual(len(data["links"]), 1)


class TestCableContractValidation(unittest.TestCase):
    """契约层：不认识的 `cable` 要报错，而不是静默退回直通。"""

    def _spec(self, cable) -> dict:
        return {
            "devices": [
                {"name": "R1", "type": "router"},
                {"name": "R2", "type": "router"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "FastEthernet0/0",
                    "dst": "R2",
                    "dst_port": "FastEthernet0/0",
                    "cable": cable,
                }
            ],
        }

    def test_unknown_cable_is_rejected_with_a_helpful_message(self):
        with self.assertRaises(ValueError) as ctx:
            spec_contract.validate_spec(self._spec("corss"), require_ports=True)
        msg = str(ctx.exception)
        self.assertIn("corss", msg)
        self.assertIn("straight", msg, "报错信息要列出合法取值")

    def test_fiber_is_rejected_as_unsupported(self):
        """光纤故意不支持——要在契约层明确拒绝，而不是让它静默变直通。"""
        with self.assertRaises(ValueError):
            spec_contract.validate_spec(self._spec("fiber"), require_ports=True)

    def test_valid_cable_passes(self):
        for key in capabilities.CABLE_METHODS:
            with self.subTest(cable=key):
                spec_contract.validate_spec(self._spec(key), require_ports=True)

    def test_chinese_alias_is_accepted(self):
        spec_contract.validate_spec(self._spec("交叉线"), require_ports=True)

    def test_bad_dce_is_rejected(self):
        spec = self._spec("serial")
        spec["links"][0]["dce"] = "middle"
        with self.assertRaises(ValueError):
            spec_contract.validate_spec(spec, require_ports=True)


class TestBackwardCompatibility(unittest.TestCase):
    """历轮 spec（没有 `cable` 字段）必须一字不差地照旧工作。"""

    def test_spec_without_cable_builds_a_normal_copper_link(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch", "model": "2960-24TT"},
                {"name": "PC1", "type": "pc", "model": "PC-PT"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                }
            ],
        }
        text = _build_xml(spec)
        self.assertIn("<TYPE>eCopper</TYPE>", text)
        self.assertIn("<TYPE>eStraightThrough</TYPE>", text)


if __name__ == "__main__":
    unittest.main()
