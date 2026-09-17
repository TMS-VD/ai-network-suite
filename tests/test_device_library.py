"""设备库扩充的回归用例（第十三轮：用户提供 CPT 全部 5 大类 192 台设备）。

用户把 CPT 的 **network devices / end devices / components / miscellaneous /
multiuser connection** 五个大类各存了一份 `.pkt`，共 192 台设备 / 144 个型号。
其中属于现有四类（switch/router/pc/server）的 21 个型号已定向提取进模板银行。

这些用例钉住"扩库之后仍然可用"这件事——它们**不是**在数模板个数，而是验：
  1. 目录里的每个型号都能被 `canonical_model` 归一（提示词会照它推荐）；
  2. 每个型号在模板银行里**真的能找到**（否则模型选了它会静默跳过）；
  3. 每个型号的端口能被推导出来且合法（否则链路上不去）；
  4. **千兆口可用**（这条是本轮的核心修复：11/23 个型号只有千兆口）；
  5. 端口校验以**模板实际端口**为准，而不是一份会过期的硬编码表。
"""

from __future__ import annotations

import unittest

from ai_network_suite import nlp_parser, roles, topology_builder


def _catalog_types() -> list[tuple[str, str]]:
    return [
        (model, dtype)
        for model, (dtype, _tier, _ports, _aliases) in roles.MODEL_CATALOG.items()
        if dtype != "power"
    ]


class TestModelCatalogIsUsable(unittest.TestCase):
    """目录里的型号必须"能归一 + 能找到模板 + 有可用端口"，三者缺一不可。"""

    def test_every_catalog_model_normalises_back_to_itself(self):
        for model, dtype in _catalog_types():
            with self.subTest(model=model):
                self.assertEqual(
                    roles.canonical_model(dtype, model),
                    model,
                    f"{model} 在目录里却无法被 canonical_model 归一",
                )

    def test_every_catalog_model_has_a_template(self):
        for model, dtype in _catalog_types():
            with self.subTest(model=model):
                self.assertTrue(
                    topology_builder.has_template(dtype, model),
                    f"{model} 被提示词推荐，却没有模板 —— 模型选了它会被静默跳过",
                )

    def test_every_catalog_model_has_usable_ports(self):
        """没有可用端口 = 加了也用不了（实测 SMARTPHONE-PT/TabletPC-PT 就是这样被剔除的）。"""
        for model, dtype in _catalog_types():
            with self.subTest(model=model):
                ports = nlp_parser.template_ports(dtype, model)
                self.assertTrue(ports, f"{model} 没有任何可作链路端点的端口")

    def test_prompt_vocabulary_only_lists_usable_models(self):
        vocab = roles.model_vocabulary_for_prompt()
        self.assertTrue(vocab.get("switch"), "交换机型号清单不能为空")
        self.assertTrue(vocab.get("router"), "路由器型号清单不能为空")
        for dtype, models in vocab.items():
            for model in models:
                with self.subTest(dtype=dtype, model=model):
                    self.assertTrue(nlp_parser.template_ports(dtype, model))
                    self.assertTrue(topology_builder.has_template(dtype, model))


class TestGigabitEthernetSupport(unittest.TestCase):
    """千兆口支持（本轮核心修复）。

    修复前：`_PORT_OK["switch"]` 只认 `FastEthernet0/1..24`，于是
      * 现有模板 `2960-24TT`/`3560-24PS` **本来就有的 2 个千兆口用不了**；
      * 只有千兆口的型号（2901/2911/ISR4321/ISR4331/1941/3650-24PS…）**一个口都用不了**，
        模型写的 `Gi0/1` 会被"修正"成 `Fa0/1` —— 链路指向一个不存在的口。
    """

    def test_existing_switch_templates_expose_their_gigabit_ports(self):
        for model in ("2960-24TT", "3560-24PS"):
            with self.subTest(model=model):
                ports = nlp_parser.template_ports("switch", model)
                self.assertIn("GigabitEthernet0/1", ports)
                self.assertIn("GigabitEthernet0/2", ports)

    def test_gigabit_port_is_accepted_not_rewritten(self):
        port, note = nlp_parser._fix_port("switch", "GigabitEthernet0/1", "2960-24TT")
        self.assertEqual(port, "GigabitEthernet0/1")
        self.assertIsNone(note, "合法端口不该产生警告")

    def test_abbreviated_gigabit_is_normalised_not_rejected(self):
        """`Gi0/2` 与 `GigabitEthernet0/2` 是同一个口，必须归一而不是改端口。"""
        port, note = nlp_parser._fix_port("switch", "Gi0/2", "3560-24PS")
        self.assertEqual(port, "GigabitEthernet0/2")
        self.assertIsNotNone(note)

    def test_gigabit_only_router_gets_its_real_port(self):
        """模块化路由器在画布上只有千兆口：默认端口必须是它真实拥有的那个。"""
        for model in ("2901", "ISR4321", "ISR4331", "1941"):
            with self.subTest(model=model):
                self.assertEqual(
                    nlp_parser.default_port_for("router", model),
                    "GigabitEthernet0/0",
                )

    def test_model_with_more_ports_than_the_fallback_limit(self):
        """3650-24PS 有 28 个千兆口 —— 不能被"24 口"兜底上限限制住。"""
        ports = nlp_parser.template_ports("switch", "3650-24PS")
        self.assertEqual(len(ports), 28)
        port, note = nlp_parser._fix_port("switch", "GigabitEthernet0/28", "3650-24PS")
        self.assertEqual(port, "GigabitEthernet0/28")
        self.assertIsNone(note)


class TestPortValidationFollowsTemplate(unittest.TestCase):
    """端口校验以模板为准（而不是一份会过期的硬编码表）。"""

    def test_port_not_in_template_is_replaced_with_a_real_one(self):
        # 2950-24 只有 24 个百兆口、没有千兆口
        port, note = nlp_parser._fix_port("switch", "GigabitEthernet0/1", "2950-24")
        self.assertEqual(port, "FastEthernet0/1")
        self.assertIsNotNone(note)

    def test_unknown_model_falls_back_to_type_defaults(self):
        self.assertEqual(nlp_parser.default_port_for("switch", "不存在的型号"), "FastEthernet0/1")
        self.assertEqual(nlp_parser.default_port_for("router", None), "FastEthernet0/0")

    def test_three_layer_switch_category_derives_slash_ports(self):
        """`MultiLayerSwitch` 类别也要推导成 `X0/N`。

        修复前 `_derive_port_name` 只认 `switch`/`router`，`multilayerswitch`
        会掉进主机分支，得到 `FastEthernet0`（缺 `0/`）—— 于是 3560/3650/IE-2000
        **一个可用端口都没有**（实测端口数为 0）。
        """
        from ai_network_suite import topology_reader

        counter: dict[str, int] = {}
        self.assertEqual(
            topology_reader._derive_port_name("MultiLayerSwitch", "eCopperFastEthernet", counter),
            "FastEthernet0/1",
        )
        self.assertEqual(
            topology_reader._derive_port_name(
                "MultiLayerSwitch", "eCopperGigabitEthernet", counter
            ),
            "GigabitEthernet0/1",
        )

    def test_multi_layer_models_report_their_ports(self):
        for model, expected_min in (("3560-24PS", 26), ("3650-24PS", 28), ("IE-2000", 6)):
            with self.subTest(model=model):
                ports = nlp_parser.template_ports("switch", model)
                self.assertGreaterEqual(len(ports), expected_min, f"{model} 端口数异常: {ports}")


class TestBackwardCompatibility(unittest.TestCase):
    """扩库不能破坏既有行为（第二轮复核 A7 的端口边界）。"""

    def test_out_of_range_is_still_clamped(self):
        self.assertEqual(nlp_parser._fix_port("switch", "FastEthernet0/99")[0], "FastEthernet0/24")

    def test_zero_is_still_not_a_switch_port(self):
        port, note = nlp_parser._fix_port("switch", "FastEthernet0/0")
        self.assertEqual(port, "FastEthernet0/1")
        self.assertIsNotNone(note)

    def test_huge_digit_string_still_fails_fast(self):
        import time

        start = time.perf_counter()
        port, _ = nlp_parser._fix_port("switch", "FastEthernet0/" + "9" * 400_000)
        self.assertEqual(port, "FastEthernet0/1")
        self.assertLess(time.perf_counter() - start, 1.0)

    def test_original_six_models_are_untouched(self):
        """原有 6 个模板的型号必须仍在目录里（扩库是增量的，不是替换）。"""
        for model, dtype in (
            ("2960-24TT", "switch"),
            ("3560-24PS", "switch"),
            ("2811", "router"),
            ("PC-PT", "pc"),
            ("Server-PT", "server"),
        ):
            with self.subTest(model=model):
                self.assertIn(model, roles.MODEL_CATALOG)
                self.assertTrue(topology_builder.has_template(dtype, model))


if __name__ == "__main__":
    unittest.main(verbosity=2)
