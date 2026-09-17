"""pipeline 的测试：两条业务序列的唯一实现。

pipeline 是 CLI 与 GUI 的公共底座，因此它的行为（阶段回调、降级策略、
入参不被污染、参数透传）必须有直接断言，而不是只靠入口层的间接覆盖。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_network_suite import layout, paths, pipeline, spec_contract, topology_builder

CFG_WITH_KEY = {"api_base": "http://x/v1", "api_key": "sk-test", "model": "deepseek-chat"}

GOOD_SPEC = {
    "devices": [
        {"name": "ISP1", "type": "router"},
        {"name": "CoreSW", "type": "switch", "model": "3560-24PS"},
        {"name": "SW1", "type": "switch", "model": "2960-24TT"},
        {"name": "PC1", "type": "pc"},
    ],
    "links": [
        {
            "src": "ISP1",
            "src_port": "FastEthernet0/0",
            "dst": "CoreSW",
            "dst_port": "FastEthernet0/1",
        },
        {
            "src": "CoreSW",
            "src_port": "FastEthernet0/2",
            "dst": "SW1",
            "dst_port": "FastEthernet0/1",
        },
        {"src": "SW1", "src_port": "FastEthernet0/2", "dst": "PC1", "dst_port": "FastEthernet0"},
    ],
}

#: 含违规布线（接入交换机互连 + 端口重复）的规格，用于验证确定性修复确实生效
SPEC_NEEDING_REPAIR = {
    "devices": [
        {"name": "CoreSW", "type": "switch", "model": "3560-24PS"},
        {"name": "SW1", "type": "switch", "model": "2960-24TT"},
        {"name": "SW2", "type": "switch", "model": "2960-24TT"},
        {"name": "PC1", "type": "pc"},
    ],
    "links": [
        {
            "src": "CoreSW",
            "src_port": "FastEthernet0/1",
            "dst": "SW1",
            "dst_port": "FastEthernet0/1",
        },
        {
            "src": "CoreSW",
            "src_port": "FastEthernet0/2",
            "dst": "SW2",
            "dst_port": "FastEthernet0/1",
        },
        # 违规：接入交换机之间互连，会被 sanitize_topology 移除
        {
            "src": "SW1",
            "src_port": "FastEthernet0/23",
            "dst": "SW2",
            "dst_port": "FastEthernet0/23",
        },
        # 违规：SW1 的 FastEthernet0/1 已被上联占用（同一端口接两台设备）
        {"src": "SW1", "src_port": "FastEthernet0/1", "dst": "PC1", "dst_port": "FastEthernet0"},
    ],
}


class TestGenerateTopology(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="ans_test_pipe_")
        self.addCleanup(self._tmp.cleanup)
        self.out = Path(self._tmp.name) / "topo.pkt"

    def _run(self, spec, **kwargs):
        with mock.patch(
            "ai_network_suite.nlp_parser.generate_topology_spec", return_value=spec
        ) as gen:
            result = pipeline.generate_topology(
                "需求", str(self.out), config=CFG_WITH_KEY, **kwargs
            )
        return result, gen

    def test_success_returns_expected_fields(self):
        result, _ = self._run(GOOD_SPEC)
        self.assertEqual(result.out_path, str(self.out))
        self.assertTrue(self.out.is_file(), "应真的产出 .pkt 文件")
        self.assertEqual(len(result.spec["devices"]), 4)
        self.assertEqual(result.missing_devices, [])
        self.assertIsInstance(result.warnings, list)
        self.assertIsInstance(result.quality, list)

    def test_progress_callback_reports_phases(self):
        seen: list[str] = []
        self._run(GOOD_SPEC, progress=seen.append)
        joined = " | ".join(seen)
        self.assertTrue(any("LLM" in s or "规格" in s for s in seen), f"缺少生成阶段回调: {seen}")
        self.assertTrue(any(".pkt" in s for s in seen), f"缺少构建阶段回调: {seen}")
        self.assertGreaterEqual(len(seen), 2, joined)

    def test_written_pkt_is_read_back_before_reporting_success(self):
        """写盘后必须回读自校验，不一致就删产物并报错（第三轮复核 V7/A8）。

        为什么必须有这条：产品路径此前只"写"不"读"，于是设备名里混进 XML 非法
        控制字符时——写盘成功、CPT 却打不开——程序依然报"生成成功"。这条用例把
        "产物不可读回时必须失败"钉住（否则那段校验代码可以被整段删掉而测试全绿）。
        """
        with (
            mock.patch(
                "ai_network_suite.nlp_parser.generate_topology_spec", return_value=GOOD_SPEC
            ),
            # 让"回读"报出与规格不符的设备数：模拟产物被写坏
            mock.patch.object(
                topology_builder,
                "verify_pkt",
                return_value={"devices": [{"name": "SW1"}], "links": []},
            ),
            self.assertRaises(RuntimeError) as ctx,
        ):
            pipeline.generate_topology("需求", str(self.out), config=CFG_WITH_KEY)
        self.assertIn("自校验", str(ctx.exception))
        self.assertFalse(self.out.exists(), "自校验失败的产物必须被删除，不能留在磁盘上")

    def test_unreadable_pkt_is_deleted_and_reported(self):
        """回读直接抛异常（例如 XML 非法）时同样删产物并给出中文错误。"""
        with (
            mock.patch(
                "ai_network_suite.nlp_parser.generate_topology_spec", return_value=GOOD_SPEC
            ),
            mock.patch.object(
                topology_builder, "verify_pkt", side_effect=ValueError("not well-formed")
            ),
            self.assertRaises(RuntimeError) as ctx,
        ):
            pipeline.generate_topology("需求", str(self.out), config=CFG_WITH_KEY)
        self.assertIn("无法通过自校验", str(ctx.exception))
        self.assertFalse(self.out.exists())

    def test_progress_default_is_noop(self):
        """不传 progress 时不应报错（默认回调）。"""
        result, _ = self._run(GOOD_SPEC)
        self.assertTrue(result.out_path)

    def test_missing_api_key_raises_before_calling_llm(self):
        with (
            mock.patch("ai_network_suite.nlp_parser.generate_topology_spec") as gen,
            self.assertRaises(RuntimeError) as ctx,
        ):
            pipeline.generate_topology(
                "需求", str(self.out), config={"api_base": "http://x", "api_key": ""}
            )
        self.assertIn("DEEPSEEK_API_KEY", str(ctx.exception))
        gen.assert_not_called()

    def test_确定性修复_even_when_llm_wires_badly(self):
        """模型给出接入交换机互连时，管线应产出已修复的规格。"""
        result, _ = self._run(SPEC_NEEDING_REPAIR)
        pairs = {(link["src"], link["dst"]) for link in result.spec["links"]}
        self.assertNotIn(("SW1", "SW2"), pairs)
        self.assertNotIn(("SW2", "SW1"), pairs)
        self.assertTrue(
            any("已移除接入交换机" in w for w in result.warnings),
            f"应给出修复告警: {result.warnings}",
        )

    def test_调用方传入的规格对象不被就地修改(self):
        """管线不得污染调用方传入的规格（sanitize 已改为返回新字典，深拷贝是双保险）。"""
        original = {
            "devices": list(SPEC_NEEDING_REPAIR["devices"]),
            "links": [dict(link) for link in SPEC_NEEDING_REPAIR["links"]],
        }
        snapshot = {
            "devices": [dict(d) for d in original["devices"]],
            "links": [dict(link) for link in original["links"]],
        }
        self._run(original)
        self.assertEqual(original, snapshot, "调用方传入的规格被就地修改了")

    def test_端口重复被确定性修复(self):
        """SPEC_NEEDING_REPAIR 里 SW1 的 FastEthernet0/1 被两条链路占用，应被改号。"""
        result, _ = self._run(SPEC_NEEDING_REPAIR)
        ports = [link["dst_port"] for link in result.spec["links"] if link["dst"] == "SW1"]
        ports += [link["src_port"] for link in result.spec["links"] if link["src"] == "SW1"]
        self.assertEqual(len(ports), len(set(ports)), f"端口仍重复: {ports}")
        self.assertTrue(
            any("被多条链路占用" in w for w in result.warnings),
            f"应提示端口已改号: {result.warnings}",
        )

    def test_畸形规格抛带定位信息的_value_error(self):
        """LLM 返回畸形 spec 时必须是可读的 ValueError，而不是裸 KeyError/AttributeError。

        对抗式复核 B-3：原先 ``spec["devices"]`` / ``d["type"]`` 直接取键，
        缺键时抛 ``KeyError: 'devices'``，GUI 只能把它当"未知错误"显示。
        """
        cases = [
            ({"devices": "abc", "links": []}, "devices 必须是列表"),
            ({"devices": [None], "links": []}, "devices[0] 必须是对象"),
            ({"devices": [{"name": "SW1"}], "links": []}, "缺少有效的 type"),
            ({"devices": [{"name": "SW1", "type": "switch"}], "links": "xy"}, "links 必须是列表"),
            (
                {"devices": [{"name": "SW1", "type": "switch"}], "links": [{"dst": "SW1"}]},
                "缺少有效的 src",
            ),
        ]
        for spec, expected in cases:
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError) as ctx:
                    self._run(spec)
                self.assertIn(expected, str(ctx.exception))

    def test_空拓扑抛可读错误(self):
        """完全缺 devices 时也不能抛 KeyError。"""
        with self.assertRaises(ValueError) as ctx:
            self._run({})
        self.assertIn("至少需要一个设备", str(ctx.exception))

    def test_畸形_config_抛可读_value_error(self):
        """API 配置形状不对时给中文 ValueError，而不是 KeyError/AttributeError。

        第二轮复核 A13：``config={"api_key": "x"}`` 曾抛 ``KeyError: 'api_base'``；
        ``config=[1, 2]`` 曾抛 ``AttributeError``。
        """
        with self.assertRaises(ValueError) as ctx:
            pipeline.generate_topology("需求", "x.pkt", config={"api_key": "sk-x"})
        self.assertIn("api_base", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx2:
            pipeline.generate_topology("需求", "x.pkt", config=[1, 2])  # type: ignore[arg-type]
        self.assertIn("必须是字典", str(ctx2.exception))

    def test_自环链路被拒绝(self):
        """自环规格必须在写 XML 前被拦下（第二轮复核 A5）。"""
        spec = {
            "devices": [{"name": "SW1", "type": "switch", "model": "2960-24TT"}],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "SW1",
                    "dst_port": "FastEthernet0/2",
                }
            ],
        }
        self.assertEqual(len(spec_contract.find_self_loops({"links": spec["links"]})), 1)
        spec["links"] = [
            {
                "src": "SW1",
                "src_port": "FastEthernet0/1",
                "dst": "SW1",
                "dst_port": "FastEthernet0/2",
            }
        ]
        with self.assertRaises(ValueError) as ctx:
            topology_builder.build_pkt(spec, skeleton_path=str(paths.skeleton_path()))
        self.assertIn("自环", str(ctx.exception))

    def test_未知型号回退为同类型默认型号并给出提示(self):
        """请求的型号无模板、但该类型有默认模板时：**保留该设备**并提示已回退。

        对抗式验证发现的缺陷：原实现把"请求型号"与"类型默认型号"合成一个 hint，
        于是未知型号会连带跳过模板银行查找，直接掉到骨架回退并崩溃。
        """
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch", "model": "2960-24TT"},
                {"name": "SRV1", "type": "server", "model": "NoSuchModel"},
            ],
            "links": [],
        }
        result, _ = self._run(spec)
        self.assertEqual(result.missing_devices, [], "同类型有模板时不应跳过设备")
        self.assertIn("SRV1", [d["name"] for d in result.spec["devices"]])
        self.assertTrue(
            any("NoSuchModel" in w and "回退" in w for w in result.warnings),
            f"必须显式告知型号已回退，而不是静默换型号: {result.warnings}",
        )
        self.assertTrue(self.out.is_file())

    def test_类型完全无模板时优雅降级跳过(self):
        """该类型在任何来源都没有模板时，应跳过该设备并说明如何补齐，而不是崩溃。"""
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch", "model": "2960-24TT"},
                {"name": "X1", "type": "server", "model": "NoSuchModel"},
            ],
            "links": [],
        }
        # 清空模板银行：此时 server 在骨架里也没有，属"确实无模板"
        with mock.patch("ai_network_suite.topology_builder._bank_templates", return_value={}):
            result, _ = self._run(spec)
        self.assertEqual(result.missing_devices, ["X1"])
        self.assertNotIn("X1", [d["name"] for d in result.spec["devices"]])
        self.assertTrue(any("缺少模板" in w for w in result.warnings))
        self.assertTrue(any("缺少模板的设备" in line for line in result.summary_lines()))
        # 其余设备仍应正常产出
        self.assertIn("SW1", [d["name"] for d in result.spec["devices"]])

    def test_isp_default_route_is_visible_in_spec_not_just_in_pkt(self):
        """默认路由必须**同时**出现在返回的 spec 与 ``.pkt`` 里（用户实测反馈）。

        用户实测（2026-09-17）：`配置文档.txt` 里 ISP1 是 9 行，而 `.pkt` 内部是 10 行
        （总计 108 vs 109）——`_inject_isp_default_route` 只往 XML 塞了那行
        `ip route 0.0.0.0 0.0.0.0 <WAN 口>`，没有写回 spec。于是**界面上显示和导出的
        配置文本比真正落盘的少一行**，用户照导出文本核对会以为"生成漏了东西"。

        这里在**管线**层面钉住三者一致（此前只在 builder 层面测过注入本身）。
        """
        import xml.etree.ElementTree as ET

        from ai_network_suite import pkt_crypto

        result, _ = self._run(GOOD_SPEC)
        spec_cfg = next(list(d["config"]) for d in result.spec["devices"] if d["name"] == "ISP1")
        default_routes = [ln for ln in spec_cfg if ln.startswith("ip route 0.0.0.0 0.0.0.0")]
        self.assertEqual(
            len(default_routes),
            1,
            f"spec 里应当恰好有一条默认路由（界面/导出直接读它）: {spec_cfg}",
        )

        root = ET.fromstring(pkt_crypto.decrypt_pkt_bytes(self.out.read_bytes()))
        pkt_lines: list[str] = []
        for dev in root.findall(".//DEVICES/DEVICE"):
            if (dev.findtext("./ENGINE/NAME") or "").strip() != "ISP1":
                continue
            pkt_lines = [(ln.text or "") for ln in dev.findall(".//RUNNINGCONFIG/LINE")]
        self.assertEqual(
            spec_cfg,
            pkt_lines,
            "spec（界面显示/导出）与 .pkt 内部配置必须逐行一致，不能只差那行默认路由",
        )

    def test_layout_options_are_forwarded(self):
        """布局参数应真的透传到 builder（用 grid 策略验证坐标回退）。"""
        _result, _ = self._run(GOOD_SPEC, layout_options=layout.LayoutOptions(strategy="grid"))
        import xml.etree.ElementTree as ET

        from ai_network_suite import pkt_crypto

        root = ET.fromstring(pkt_crypto.decrypt_pkt_bytes(self.out.read_bytes()))
        coords = {}
        for dev in root.findall(".//DEVICES/DEVICE"):
            name = (dev.findtext("./ENGINE/NAME") or "").strip()
            logical = dev.find("WORKSPACE/LOGICAL")
            coords[name] = (float(logical.findtext("X")), float(logical.findtext("Y")))
        # grid 策略的第 0 台设备固定在 (300, 200)
        self.assertEqual(coords["ISP1"], (300.0, 200.0))
        self.assertIn("ISP1", coords)

    def test_layout_options_default_is_hierarchical(self):
        self._run(GOOD_SPEC)
        # 默认分层布局：ISP 应位于最上方（y 最小）
        import xml.etree.ElementTree as ET

        from ai_network_suite import pkt_crypto

        root = ET.fromstring(pkt_crypto.decrypt_pkt_bytes(self.out.read_bytes()))
        ys = {}
        for dev in root.findall(".//DEVICES/DEVICE"):
            name = (dev.findtext("./ENGINE/NAME") or "").strip()
            ys[name] = float(dev.find("WORKSPACE/LOGICAL").findtext("Y"))
        self.assertEqual(ys["ISP1"], min(ys.values()))

    def test_quality_suggestions_are_reported(self):
        """缺核心层的规格应产出质量建议（不阻断生成）。"""
        spec = {
            "devices": [
                {"name": "R1", "type": "router"},
                {"name": "SW1", "type": "switch", "model": "2960-24TT"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "FastEthernet0/0",
                    "dst": "SW1",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                },
            ],
        }
        result, _ = self._run(spec)
        self.assertIsInstance(result.quality, list)
        self.assertTrue(self.out.is_file(), "即使有质量建议也应正常产出文件")

    def test_summary_lines_contains_path_and_json(self):
        result, _ = self._run(GOOD_SPEC)
        text = "\n".join(result.summary_lines())
        self.assertIn("拓扑生成成功", text)
        self.assertIn("拓扑规格 JSON", text)
        self.assertIn("CoreSW", text)

    def test_config_defaults_to_load_config(self):
        with (
            mock.patch("ai_network_suite.nlp_parser.load_config", return_value=CFG_WITH_KEY) as lc,
            mock.patch(
                "ai_network_suite.nlp_parser.generate_topology_spec", return_value=GOOD_SPEC
            ),
        ):
            pipeline.generate_topology("需求", str(self.out))
        lc.assert_called_once()


class TestGenerateConfigs(unittest.TestCase):
    SUMMARY = "设备: SW1(switch), PC1(pc)"

    def _fake_reader(self):
        data = {
            "devices": [
                {"name": "SW1", "type": "switch", "configurable": True},
                {"name": "PC1", "type": "pc", "configurable": True},
            ]
        }
        return mock.patch(
            "ai_network_suite.topology_reader.load_topology",
            return_value=(data, self.SUMMARY),
        )

    def test_success(self):
        llm_result = {
            "devices": [
                {"name": "SW1", "type": "switch", "config": ["hostname SW1"]},
                {"name": "PC1", "type": "pc", "config": []},
            ],
            "warnings": ["端口已修正"],
        }
        with (
            self._fake_reader(),
            mock.patch(
                "ai_network_suite.nlp_parser.generate_configs_from_topology",
                return_value=llm_result,
            ) as gen,
        ):
            result = pipeline.generate_configs("topo.pkt", "生成配置", config=CFG_WITH_KEY)
        self.assertEqual(result.summary, self.SUMMARY)
        self.assertEqual(len(result.devices), 2)
        self.assertEqual(result.warnings, ["端口已修正"])
        # known_names 应只包含 configurable 的设备
        self.assertEqual(gen.call_args.kwargs["known_names"], ["SW1", "PC1"])

    def test_progress_callback_reports_phases(self):
        seen: list[str] = []
        with (
            self._fake_reader(),
            mock.patch(
                "ai_network_suite.nlp_parser.generate_configs_from_topology",
                return_value={"devices": [], "warnings": []},
            ),
        ):
            pipeline.generate_configs("topo.pkt", "需求", config=CFG_WITH_KEY, progress=seen.append)
        self.assertGreaterEqual(len(seen), 2)
        self.assertTrue(any("解析" in s for s in seen), seen)
        self.assertTrue(any("配置" in s for s in seen), seen)

    def test_non_configurable_devices_excluded_from_known_names(self):
        data = {
            "devices": [
                {"name": "SW1", "type": "switch", "configurable": True},
                {"name": "PDU0", "type": "other", "configurable": False},
            ]
        }
        with (
            mock.patch("ai_network_suite.topology_reader.load_topology", return_value=(data, "s")),
            mock.patch(
                "ai_network_suite.nlp_parser.generate_configs_from_topology",
                return_value={"devices": [], "warnings": []},
            ) as gen,
        ):
            pipeline.generate_configs("topo.pkt", "需求", config=CFG_WITH_KEY)
        self.assertEqual(gen.call_args.kwargs["known_names"], ["SW1"])

    def test_defaults_to_load_config(self):
        with (
            self._fake_reader(),
            mock.patch(
                "ai_network_suite.nlp_parser.generate_configs_from_topology",
                return_value={"devices": [], "warnings": []},
            ),
            mock.patch("ai_network_suite.nlp_parser.load_config", return_value=CFG_WITH_KEY) as lc,
        ):
            pipeline.generate_configs("topo.pkt", "需求")
        lc.assert_called_once()

    def test_progress_default_is_noop(self):
        with (
            self._fake_reader(),
            mock.patch(
                "ai_network_suite.nlp_parser.generate_configs_from_topology",
                return_value={"devices": [], "warnings": []},
            ),
        ):
            result = pipeline.generate_configs("topo.pkt", "需求", config=CFG_WITH_KEY)
        self.assertEqual(result.devices, [])


class TestResultDataclasses(unittest.TestCase):
    def test_topology_result_summary_mentions_next_step(self):
        r = pipeline.TopologyResult(out_path="x.pkt", spec={"devices": [], "links": []})
        text = "\n".join(r.summary_lines())
        self.assertIn("Packet Tracer", text)

    def test_configs_result_defaults(self):
        r = pipeline.ConfigsResult(data={}, summary="s", devices=[])
        self.assertEqual(r.warnings, [])
        self.assertEqual(r.devices, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
