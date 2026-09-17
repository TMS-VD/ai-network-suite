"""nlp_parser 的单元测试。

用 unittest.mock 伪造 DeepSeek 的 OpenAI 兼容响应，验证：
  - 解析链路（json_object 内容 -> JSON -> Pydantic 校验 -> 规范化补 IP）；
  - 代码围栏剥离；
  - 非法模型输出 / 缺 key 的友好错误；
  - parse_locally 离线解析（检查点 2：自动补全 192.168.1.0/24 并体现在 JSON）。
"""

import json
import os
import tempfile
import unittest
from typing import ClassVar
from unittest import mock

import requests

from ai_network_suite import nlp_parser
from ai_network_suite.nlp_parser import (
    _extract_json_text,
    load_config,
    normalize_and_validate,
    parse_locally,
    parse_with_llm,
)


class FakeResponse:
    """模拟 requests.Response（模拟真实 requests 的异常类型）。

    提供 ``status_code``：真实 Response 必有该属性，缺了就无法覆盖
    "对 429/5xx 做退避重试"（REQ-D-07）这条分支。
    提供 ``finish_reason``（第十二轮补）：真实响应必有该字段，而截断判定
    （``finish_reason == "length"``）依赖它——缺了就只能测到"正常返回"这一条路。
    """

    def __init__(
        self,
        content: str,
        ok: bool = True,
        status_code: int | None = None,
        finish_reason: str = "stop",
    ):
        self._content = content
        self._ok = ok
        self.status_code = status_code if status_code is not None else (200 if ok else 500)
        self.finish_reason = finish_reason

    def raise_for_status(self):
        if not self._ok:
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return {
            "choices": [
                {"message": {"content": self._content}, "finish_reason": self.finish_reason}
            ]
        }


def _fake_post(content: str):
    return mock.patch(
        "ai_network_suite.nlp_parser.requests.post", return_value=FakeResponse(content)
    )


class TestLoadConfig(unittest.TestCase):
    def test_defaults_without_env(self):
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch("ai_network_suite.nlp_parser.load_dotenv"),
        ):
            cfg = load_config()
        self.assertEqual(cfg["api_base"], "https://api.deepseek.com/v1")
        self.assertEqual(cfg["model"], "deepseek-chat")
        self.assertEqual(cfg["api_key"], "")

    def test_env_overrides_defaults(self):
        env = {
            "DEEPSEEK_API_BASE": "http://127.0.0.1:9999/v1",
            "DEEPSEEK_API_KEY": "sk-test",
            "DEEPSEEK_MODEL": "deepseek-chat",
        }
        with (
            mock.patch.dict(os.environ, env, clear=True),
            mock.patch("ai_network_suite.nlp_parser.load_dotenv"),
        ):
            cfg = load_config()
        self.assertEqual(cfg["api_base"], "http://127.0.0.1:9999/v1")
        self.assertEqual(cfg["api_key"], "sk-test")

    def test_config_file_highest_priority(self):
        env = {"DEEPSEEK_API_BASE": "http://env/v1", "DEEPSEEK_API_KEY": "sk-env"}
        with tempfile.TemporaryDirectory(prefix="ans_test_cfg_") as d:
            cfg_file = os.path.join(d, "cfg.json")
            with open(cfg_file, "w", encoding="utf-8") as f:
                json.dump({"api_base": "http://file/v1", "api_key": "sk-file", "model": "m2"}, f)
            with (
                mock.patch.dict(os.environ, env, clear=True),
                mock.patch("ai_network_suite.nlp_parser.load_dotenv"),
            ):
                cfg = load_config(cfg_file)
            self.assertEqual(cfg["api_base"], "http://file/v1")
            self.assertEqual(cfg["api_key"], "sk-file")
            self.assertEqual(cfg["model"], "m2")


class TestExtractJsonText(unittest.TestCase):
    def test_strips_fences(self):
        self.assertEqual(_extract_json_text('```json\n{"a": 1}\n```'), '{"a": 1}')
        self.assertEqual(_extract_json_text('```\n{"a": 1}\n```'), '{"a": 1}')
        self.assertEqual(_extract_json_text('{"a": 1}'), '{"a": 1}')


class TestNormalizeAndValidate(unittest.TestCase):
    def test_fills_missing_ips(self):
        data = {
            "devices": [{"name": "R1", "type": "router"}],
            "interfaces": [{"device": "R1", "port": "g0/0"}, {"device": "R1", "port": "g0/1"}],
            "connections": [],
        }
        out = normalize_and_validate(data)
        ips = [i["ip"] for i in out["interfaces"]]
        self.assertEqual(ips, ["192.168.1.1/24", "192.168.1.2/24"])

    def test_keeps_explicit_ips_and_avoids_collision(self):
        data = {
            "devices": [{"name": "R1", "type": "router"}],
            "interfaces": [
                {"device": "R1", "port": "g0/0", "ip": "192.168.1.1/24"},
                {"device": "R1", "port": "g0/1"},
            ],
            "connections": [],
        }
        out = normalize_and_validate(data)
        self.assertEqual(out["interfaces"][1]["ip"], "192.168.1.2/24")

    def test_invalid_schema_raises(self):
        with self.assertRaises(ValueError):  # pydantic.ValidationError 是 ValueError 子类
            normalize_and_validate({"devices": [{"name": "X", "type": "firewall"}]})


TEST_API_CFG = {"api_base": "http://x/v1", "api_key": "sk-test", "model": "deepseek-chat"}


class _MockApiConfigMixin:
    """测试环境下 patch load_config，避免依赖本机 .env 中的真实 key。"""

    def setUp(self):
        self._lc = mock.patch(
            "ai_network_suite.nlp_parser.load_config", return_value=dict(TEST_API_CFG)
        )
        self._lc.start()

    def tearDown(self):
        self._lc.stop()


class TestParseWithLlm(_MockApiConfigMixin, unittest.TestCase):
    GOOD_JSON = json.dumps(
        {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
                {"name": "PC2", "type": "pc"},
            ],
            "interfaces": [
                {"device": "SW1", "port": "f0/1", "vlan": 10, "ip": None},
                {"device": "SW1", "port": "f0/2", "vlan": 10, "ip": None},
            ],
            "connections": [{"src": "PC1", "dst": "SW1"}, {"src": "PC2", "dst": "SW1"}],
        },
        ensure_ascii=False,
    )

    def test_parses_valid_json(self):
        with _fake_post(self.GOOD_JSON):
            out = parse_with_llm("两台PC连到交换机划分VLAN 10")
        self.assertEqual(out["devices"][0]["name"], "SW1")
        self.assertEqual(out["interfaces"][0]["vlan"], 10)

    def test_strips_code_fences(self):
        with _fake_post("```json\n" + self.GOOD_JSON + "\n```"):
            out = parse_with_llm("测试")
        self.assertEqual(out["devices"][0]["name"], "SW1")

    def test_normalizes_missing_ips_into_json(self):
        """检查点 2：AI 未给 ip 时自动补全 192.168.1.0/24 并体现在 JSON。"""
        data = json.loads(self.GOOD_JSON)
        for i in data["interfaces"]:
            i["ip"] = None
        with _fake_post(json.dumps(data, ensure_ascii=False)):
            out = parse_with_llm("测试")
        ips = [i["ip"] for i in out["interfaces"]]
        self.assertEqual(ips, ["192.168.1.1/24", "192.168.1.2/24"])

    def test_missing_key_raises_friendly_error(self):
        cfg = {"api_base": "http://x/v1", "api_key": "", "model": "m"}
        with self.assertRaises(RuntimeError) as ctx:
            parse_with_llm("测试", config=cfg)
        self.assertIn("DEEPSEEK_API_KEY", str(ctx.exception))

    def test_invalid_model_output_raises(self):
        with _fake_post("这不是 JSON"), self.assertRaises(RuntimeError):
            parse_with_llm("测试")

    def test_http_error_raises_friendly_error(self):
        resp = FakeResponse("", ok=False)
        # 500 属可重试状态码：patch 掉 sleep 以免测试真的等待退避（1+2+4s）
        with (
            mock.patch("ai_network_suite.nlp_parser.requests.post", return_value=resp),
            mock.patch("ai_network_suite.nlp_parser.time.sleep"),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                parse_with_llm("测试")
            self.assertIn("接口调用失败", str(ctx.exception))


class TestParseLocally(unittest.TestCase):
    def test_typical_sentence(self):
        out = parse_locally("帮我把两台PC连到交换机，划分VLAN 10")
        names = [d["name"] for d in out["devices"]]
        self.assertIn("SW1", names)
        self.assertIn("PC1", names)
        self.assertIn("PC2", names)
        vlan10 = [i for i in out["interfaces"] if i["vlan"] == 10]
        self.assertEqual(len(vlan10), 2)
        self.assertEqual([i["ip"] for i in vlan10], ["192.168.1.1/24", "192.168.1.2/24"])
        self.assertEqual(out["connections"][0], {"src": "PC1", "dst": "SW1"})

    def test_default_subnet_reflected_in_json(self):
        out = parse_locally("两台PC连到交换机")
        for i in out["interfaces"]:
            self.assertTrue(i["ip"].endswith("/24"))
            self.assertTrue(i["ip"].startswith("192.168.1."))

    def test_router_support(self):
        out = parse_locally("一台路由器 两台PC 一台交换机")
        names = [d["name"] for d in out["devices"]]
        self.assertIn("R1", names)
        self.assertTrue(any(i["port"] == "g0/0" for i in out["interfaces"]))


class TestGenerateTopologySpecNormalization(_MockApiConfigMixin, unittest.TestCase):
    """模型输出的 `type` 必须被**归一化后**才返回（第三轮复核 A5 / V6）。

    为什么单列一条：`type="Switch"` 能通过校验层（它用 `strip().lower()` 判定），
    但下游 `has_template` 若按原文查模板表就查不到 → 设备被当成"缺模板"静默丢弃，
    告警还把原因归错。修复分两层（nlp_parser 归一 + has_template 防御性归一），
    因此**只在 `has_template` 侧做变异是看不出来的**——必须直接断言
    `generate_topology_spec` 的返回值本身是规范形式。
    """

    def _spec_from(self, payload: dict) -> dict:
        with mock.patch.object(nlp_parser, "_chat_json", return_value=payload):
            return nlp_parser.generate_topology_spec("需求", dict(TEST_API_CFG), timeout=10)

    def test_type_and_model_are_normalised_in_the_returned_spec(self):
        payload = {
            "devices": [
                {"name": " SW1 ", "type": " Switch ", "model": " 2960-24TT "},
                {"name": "PC1", "type": "PC"},
            ],
            "links": [],
        }
        spec = self._spec_from(payload)
        types = {d["name"]: d["type"] for d in spec["devices"]}
        self.assertEqual(types, {"SW1": "switch", "PC1": "pc"})
        self.assertEqual(spec["devices"][0]["model"], "2960-24TT")

    def test_normalised_type_still_has_a_template(self):
        """归一化之后的类型必须真的能命中模板（否则等于没修）。"""
        from ai_network_suite import topology_builder

        spec = self._spec_from({"devices": [{"name": "SW1", "type": "Switch"}], "links": []})
        device = spec["devices"][0]
        self.assertTrue(
            topology_builder.has_template(device["type"], device.get("model")),
            f"归一化后的 {device['type']!r} 仍查不到模板",
        )


class TestGenerateConfigsFromTopology(_MockApiConfigMixin, unittest.TestCase):
    """设计调整后的主流程：拓扑摘要 + 需求 -> 每台设备的配置命令。"""

    def test_prompt_contains_p0_p1_rules(self):
        """P0/P1：提示词必须包含主机 IP 方案、防火墙 NAT、核心 SVI 约束。"""
        prompt = nlp_parser.TOPO_SYSTEM_PROMPT
        self.assertIn("DHCP", prompt)
        self.assertIn("ip nat", prompt)
        self.assertIn("SVI", prompt)
        self.assertIn("trunk", prompt)

    def test_prompt_contains_l3_server_etherchannel_isp_rules(self):
        """三层核心必配/Server/helper-address/EtherChannel/ISP 路由规则。"""
        prompt = nlp_parser.TOPO_SYSTEM_PROMPT
        self.assertIn("ip routing", prompt)
        self.assertIn("helper-address", prompt)
        self.assertIn("channel-group", prompt)
        self.assertIn("Loopback0", prompt)
        self.assertIn("MultiLayerSwitch", prompt)

    SUMMARY = "\n".join(
        [
            "【拓扑概览】设备 3 台，连接 2 条。",
            "【设备列表】",
            "- SW1（Switch，型号 2950-24）",
            "    端口: FastEthernet0/1; FastEthernet0/2",
            "- PC1（Pc，型号 PC-PT）",
            "    端口: FastEthernet0 (IP 192.168.1.2/24)",
            "- PC2（Pc，型号 PC-PT）",
            "    端口: FastEthernet0 (IP 192.168.1.3/24)",
            "【连接关系】",
            "- PC1.FastEthernet0 <-> SW1.FastEthernet0/1",
            "- PC2.FastEthernet0 <-> SW1.FastEthernet0/2",
        ]
    )
    GOOD = json.dumps(
        {
            "devices": [
                {
                    "name": "SW1",
                    "type": "switch",
                    "config": [
                        "enable",
                        "configure terminal",
                        "  vlan 10",
                        "    name VLAN_10",
                        "  exit",
                        "  interface FastEthernet0/1",
                        "    switchport mode access",
                        "    switchport access vlan 10",
                        "  exit",
                        "end",
                    ],
                },
                {"name": "PC1", "type": "pc", "config": []},
                {"name": "PC2", "type": "pc", "config": []},
            ]
        },
        ensure_ascii=False,
    )

    def test_generates_per_device_configs(self):
        with _fake_post(self.GOOD):
            out = nlp_parser.generate_configs_from_topology(
                self.SUMMARY, "划分VLAN 10", known_names=["SW1", "PC1", "PC2"]
            )
        self.assertEqual(len(out["devices"]), 3)
        sw = out["devices"][0]
        self.assertEqual(sw["name"], "SW1")
        self.assertEqual(sw["config"][0], "enable")
        self.assertIn("end", sw["config"])
        self.assertTrue(any("switchport access vlan 10" in link for link in sw["config"]))

    def test_unknown_device_dropped_with_warning(self):
        bad = self.GOOD.replace('"name": "SW1"', '"name": "SW99"')
        with _fake_post(bad):
            out = nlp_parser.generate_configs_from_topology(
                self.SUMMARY, "x", known_names=["SW1", "PC1", "PC2"]
            )
        self.assertTrue(any("SW99" in w for w in out["warnings"]))
        self.assertNotIn("SW99", [d["name"] for d in out["devices"]])

    def test_config_normalization_adds_enable_and_end(self):
        raw = json.dumps(
            {
                "devices": [
                    {
                        "name": "SW1",
                        "type": "switch",
                        "config": ["configure terminal", "  vlan 10", "  exit"],
                    }
                ]
            },
            ensure_ascii=False,
        )
        with _fake_post(raw):
            out = nlp_parser.generate_configs_from_topology(self.SUMMARY, "x", known_names=["SW1"])
        cfg = out["devices"][0]["config"]
        self.assertEqual(cfg[0], "enable")
        self.assertIn("end", cfg)
        self.assertEqual(cfg[-1], "write memory")
        self.assertIn("  vlan 10", cfg)  # 缩进保留

    def test_invalid_output_raises(self):
        with _fake_post('{"foo": 1}'), self.assertRaises(RuntimeError):
            nlp_parser.generate_configs_from_topology(self.SUMMARY, "x")

    def test_deterministic_isp_default_route_and_server_hint(self):
        """ISP 缺默认路由自动补；Server 空配置自动加 CPT 提示（不依赖 LLM）。"""
        raw = json.dumps(
            {
                "devices": [
                    {
                        "name": "ISP1",
                        "type": "router",
                        "config": [
                            "enable",
                            "configure terminal",
                            "interface FastEthernet0/0",
                            "ip address 203.0.113.2 255.255.255.0",
                            "exit",
                            "end",
                        ],
                    },
                    {"name": "SRV1", "type": "server", "config": []},
                ]
            },
            ensure_ascii=False,
        )
        with _fake_post(raw):
            out = nlp_parser.generate_configs_from_topology(
                self.SUMMARY, "x", known_names=["ISP1", "SRV1"]
            )
        isp = next(d for d in out["devices"] if d["name"] == "ISP1")
        self.assertTrue(
            any("ip route 0.0.0.0 0.0.0.0 FastEthernet0/0" in link for link in isp["config"])
        )
        srv = next(d for d in out["devices"] if d["name"] == "SRV1")
        self.assertTrue(any("Services" in link for link in srv["config"]))

    def test_helper_address_substitutes_server_ip_and_pc_hint(self):
        """Server 提示为 CPT 图形界面步骤（用 helper 地址与 SVI 网段精确生成）；PC 补 DHCP 说明。"""
        raw = json.dumps(
            {
                "devices": [
                    {
                        "name": "CoreSW",
                        "type": "switch",
                        "config": [
                            "enable",
                            "configure terminal",
                            "interface Vlan10",
                            "ip address 192.168.10.1 255.255.255.0",
                            "ip helper-address 192.168.30.254",
                            "exit",
                            "end",
                        ],
                    },
                    {"name": "SRV1", "type": "server", "config": []},
                    {"name": "PC1", "type": "pc", "config": []},
                ]
            },
            ensure_ascii=False,
        )
        with _fake_post(raw):
            out = nlp_parser.generate_configs_from_topology(
                self.SUMMARY, "x", known_names=["CoreSW", "SRV1", "PC1"]
            )
        srv = next(d for d in out["devices"] if d["name"] == "SRV1")
        joined = "\n".join(srv["config"])
        self.assertIn("Desktop → IP Configuration", joined)
        self.assertIn("192.168.30.254", joined)  # helper 精确地址
        self.assertIn("Default Gateway 192.168.10.1", joined)  # 从 SVI 提取的池网关
        self.assertIn("Start IP 192.168.10.2", joined)
        pc1 = next(d for d in out["devices"] if d["name"] == "PC1")
        joined_pc = "\n".join(pc1["config"])
        self.assertIn("IP Configuration", joined_pc)
        self.assertIn("DHCP", joined_pc)


class TestChatJsonModeAndHints(unittest.TestCase):
    """_chat 的 json_mode 参数与配置错误诊断提示。"""

    BASE_CFG: ClassVar[dict[str, str]] = {
        "api_base": "http://x/v1",
        "api_key": "sk-test",
        "model": "deepseek-chat",
    }


class TestChatJsonRobustness(unittest.TestCase):
    """_chat_json 的稳健解析：杂文剥离、失败重试、错误预览。"""

    BASE_CFG: ClassVar[dict[str, str]] = {
        "api_base": "http://x/v1",
        "api_key": "sk-test",
        "model": "deepseek-chat",
    }
    GOOD = '{"devices": [{"name": "SW1", "type": "switch"}]}'

    def _side_effect(self, *responses):
        return mock.patch(
            "ai_network_suite.nlp_parser.requests.post",
            side_effect=[FakeResponse(r) for r in responses],
        )

    def test_prose_wrapped_json_extracted(self):
        """模型输出前带前言/解释文字时仍能提取 JSON。"""
        with self._side_effect("好的，以下是结果：\n" + self.GOOD + "\n解释结束") as post:
            data = nlp_parser._chat_json(
                [{"role": "user", "content": "x"}], self.BASE_CFG, timeout=10
            )
        self.assertEqual(data["devices"][0]["name"], "SW1")
        self.assertEqual(post.call_count, 1)

    def test_first_invalid_second_valid_retries(self):
        """首次返回非法内容自动重试，第二次有效则成功。"""
        with self._side_effect("不是JSON", self.GOOD) as post:
            data = nlp_parser._chat_json(
                [{"role": "user", "content": "x"}], self.BASE_CFG, timeout=10
            )
        self.assertEqual(data["devices"][0]["name"], "SW1")
        self.assertEqual(post.call_count, 2)

    def test_retry_drops_json_mode(self):
        """重试时交替关闭 response_format（json_object 偶发空响应的缓解手段）。"""
        with self._side_effect("不是JSON", self.GOOD) as post:
            nlp_parser._chat_json([{"role": "user", "content": "x"}], self.BASE_CFG, timeout=10)
        first_payload = post.call_args_list[0].kwargs["json"]
        second_payload = post.call_args_list[1].kwargs["json"]
        self.assertIn("response_format", first_payload)
        self.assertNotIn("response_format", second_payload)

    def test_twice_invalid_raises_with_preview(self):
        """多次失败时报错并附带模型原始返回预览（最后一次尝试）。"""
        with (
            self._side_effect("乱七八糟的内容", "还是不行", "依旧失败"),
            self.assertRaises(RuntimeError) as ctx,
        ):
            nlp_parser._chat_json([{"role": "user", "content": "x"}], self.BASE_CFG, timeout=10)
        self.assertIn("依旧失败", str(ctx.exception))
        self.assertIn("重试", str(ctx.exception))

    def test_all_empty_content_actionable_error(self):
        """连续空内容时给出可操作建议（而非 JSON 解析报错）。"""
        with self._side_effect("", "", "") as post, self.assertRaises(RuntimeError) as ctx:
            nlp_parser._chat_json([{"role": "user", "content": "x"}], self.BASE_CFG, timeout=10)
        self.assertIn("空内容", str(ctx.exception))
        self.assertIn("重试", str(ctx.exception))
        self.assertEqual(post.call_count, 3)

    def test_extract_json_text_strips_prose_and_fences(self):
        self.assertEqual(
            nlp_parser._extract_json_text('以下是：\n```json\n{"a":1}\n```\n完'), '{"a":1}'
        )
        self.assertEqual(nlp_parser._extract_json_text('{"a":1}'), '{"a":1}')

    def test_extract_json_text_strips_trailing_prose(self):
        """尾随杂文也要剥掉（第二轮复核 A2：原实现只处理"不是以 { 开头"的情况）。"""
        cases = {
            '{"a": 1}\n希望有帮助！': '{"a": 1}',
            'Sure: {"a":1} hope this } helps': '{"a":1}',
            '```json\n{"a":1}\n```': '{"a":1}',
            # 顶层数组本身是合法 JSON：原实现会把它切成内层对象（=**改写**模型输出），
            # 现在原样返回，交给上层 schema/取值逻辑判断（见 _chat 的"返回结构异常"）
            '[{"a":1}]': '[{"a":1}]',
            "完全不是 JSON": "完全不是 JSON",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(nlp_parser._extract_json_text(raw), expected)

    def test_api_key_with_control_chars_is_rejected_early(self):
        """含 CR/LF 的 Key 必须**在发请求前**被拒。

        否则 requests 会把整个 Authorization 值回显进异常文本，
        等于应用自己把 Key 打印到 GUI/CLI（第二轮复核 A2）。
        """
        cfg = dict(self.BASE_CFG, api_key="sk-live-abc\r\ndef")
        with (
            mock.patch("ai_network_suite.nlp_parser.requests.post") as post,
            self.assertRaises(RuntimeError) as ctx,
        ):
            nlp_parser._chat([{"role": "user", "content": "x"}], cfg, timeout=10)
        post.assert_not_called()
        self.assertIn("控制字符", str(ctx.exception))

    def test_missing_api_base_gives_actionable_error(self):
        """缺 api_base 时给中文说明，而不是 KeyError（第二轮复核 A13）。"""
        with self.assertRaises(RuntimeError) as ctx:
            nlp_parser._chat([{"role": "user", "content": "x"}], {"api_key": "sk-x"}, timeout=10)
        self.assertIn("服务地址", str(ctx.exception))

    def test_non_json_body_gives_friendly_error(self):
        """200 但响应体不是 JSON（例如代理返回 HTML）时给出"返回结构异常"。

        真实的 ``requests.Response.json()`` 在这种情况下抛 ``JSONDecodeError``
        （``ValueError`` 子类）；这里用一个 json() 抛 ValueError 的假响应复现。
        """
        html = mock.MagicMock()
        html.status_code = 200
        html.raise_for_status.return_value = None
        html.json.side_effect = ValueError("Expecting value: line 1 column 1 (char 0)")
        with (
            mock.patch("ai_network_suite.nlp_parser.requests.post", return_value=html),
            self.assertRaises(RuntimeError) as ctx,
        ):
            nlp_parser._chat([{"role": "user", "content": "x"}], self.BASE_CFG, timeout=10)
        self.assertIn("返回结构异常", str(ctx.exception))

    def test_json_mode_false_omits_response_format(self):
        with _fake_post('"正常"') as post:
            nlp_parser._chat(
                [{"role": "user", "content": "x"}], self.BASE_CFG, timeout=10, json_mode=False
            )
        self.assertNotIn("response_format", post.call_args.kwargs["json"])

    def test_json_mode_true_includes_response_format(self):
        with _fake_post('"正常"') as post:
            nlp_parser._chat([{"role": "user", "content": "x"}], self.BASE_CFG, timeout=10)
        self.assertEqual(post.call_args.kwargs["json"]["response_format"], {"type": "json_object"})

    def test_anthropic_base_hint_on_failure(self):
        """用户误填 Anthropic 兼容端点时，错误信息应给出中文诊断。"""
        cfg = {
            "api_base": "https://api.deepseek.com/anthropic",
            "api_key": "sk-test",
            "model": "deepseek-v4-flash",
        }
        with (
            mock.patch(
                "ai_network_suite.nlp_parser.requests.post", return_value=FakeResponse("", ok=False)
            ),
            mock.patch("ai_network_suite.nlp_parser.time.sleep"),
            self.assertRaises(RuntimeError) as ctx,
        ):
            nlp_parser._chat([{"role": "user", "content": "x"}], cfg, timeout=10)
        msg = str(ctx.exception)
        self.assertIn("Anthropic 兼容端点", msg)
        self.assertIn("https://api.deepseek.com/v1", msg)
        self.assertIn("deepseek-v4-flash", msg)  # 模型名提示


class TestFixPort(unittest.TestCase):
    """端口修正的边界（第二轮复核 A7）。"""

    def test_out_of_range_high_is_clamped(self):
        self.assertEqual(nlp_parser._fix_port("switch", "FastEthernet0/99")[0], "FastEthernet0/24")

    def test_zero_is_not_a_valid_switch_port(self):
        """`FastEthernet0/0` 在 2960 上不存在，必须被改成 /1（原先"修正成它自己"）。"""
        port, note = nlp_parser._fix_port("switch", "FastEthernet0/0")
        self.assertEqual(port, "FastEthernet0/1")
        self.assertIsNotNone(note)

    def test_huge_digit_string_does_not_hang(self):
        """超长数字串必须快速失败，不能进入 int() 的超二次方路径。"""
        import time

        start = time.perf_counter()
        port, _note = nlp_parser._fix_port("switch", "FastEthernet0/" + "9" * 400_000)
        elapsed = time.perf_counter() - start
        self.assertEqual(port, "FastEthernet0/1")
        self.assertLess(elapsed, 1.0, f"超长数字串处理耗时 {elapsed:.2f}s（应快速拒绝）")

    def test_digit_precheck_threshold_is_exactly_three_digits(self):
        """位数预检的阈值是 3 位（第三轮复核 N4）。

        变异实测：阈值从 ``> 3`` 放宽到 ``> 30`` 时全套测试仍然全绿——现有用例
        只用 6 位（``/99``）与 40 万位两个极端，中间的 4~30 位没人管。阈值语义
        必须是"最多 3 位才进 int()"：4 位就已经不是合法端口号。
        """
        # 3 位以内仍走"数值截断"分支：/999 → /24
        port, note = nlp_parser._fix_port("switch", "FastEthernet0/999")
        self.assertEqual(port, "FastEthernet0/24")
        self.assertIsNotNone(note)
        # 4 位及以上走"超长即拒绝"分支：直接给默认端口，而不是截断成 /24
        for digits in ("9999", "9" * 20):
            with self.subTest(digits=digits):
                port, note = nlp_parser._fix_port("switch", f"FastEthernet0/{digits}")
                self.assertEqual(
                    port,
                    "FastEthernet0/1",
                    f"{len(digits)} 位端口号未被位数预检拦下（被截断成了 {port}）",
                )
                self.assertIn("超出范围", note or "")

    def test_valid_ports_pass_through(self):
        for port in ("FastEthernet0/1", "FastEthernet0/24"):
            with self.subTest(port=port):
                fixed, note = nlp_parser._fix_port("switch", port)
                self.assertEqual(note, None)
                self.assertEqual(fixed, port)

    def test_leading_zero_spelling_is_normalised(self):
        """`FastEthernet0/01` 会被归一成 `/1`（并给出提示）。

        这正是 LLM 路径下"大小写/前导零变体绕过端口查重"被顺带堵住的原因
        （见 spec_contract.normalize_port 的同类归一）。
        """
        fixed, note = nlp_parser._fix_port("switch", "FastEthernet0/01")
        self.assertEqual(fixed, "FastEthernet0/1")
        self.assertIsNotNone(note)


class TestHttpRetry(unittest.TestCase):
    """传输层退避重试与截断检测（REQ-D-07）。"""

    CFG: ClassVar[dict[str, str]] = {
        "api_base": "http://x/v1",
        "api_key": "sk-test",
        "model": "deepseek-chat",
    }

    def _post(self, *responses):
        return mock.patch(
            "ai_network_suite.nlp_parser.requests.post",
            side_effect=list(responses),
        )

    def test_retries_on_429_then_succeeds(self):
        """首次 429、第二次 200 时应自动重试并成功（原实现会直接失败）。"""
        ok = FakeResponse('{"a": 1}')
        with (
            self._post(FakeResponse("", ok=False, status_code=429), ok) as post,
            mock.patch("ai_network_suite.nlp_parser.time.sleep"),
        ):
            content, _finish = nlp_parser._chat(
                [{"role": "user", "content": "x"}], self.CFG, timeout=10
            )
        self.assertEqual(content, '{"a": 1}')
        self.assertEqual(post.call_count, 2)

    def test_gives_up_after_max_retries(self):
        """持续 503 时重试耗尽后抛出，且调用次数为 1 + 重试上限。"""
        failing = [FakeResponse("", ok=False, status_code=503)] * (nlp_parser._HTTP_RETRIES + 1)
        with (
            self._post(*failing) as post,
            mock.patch("ai_network_suite.nlp_parser.time.sleep"),
            self.assertRaises(RuntimeError) as ctx,
        ):
            nlp_parser._chat([{"role": "user", "content": "x"}], self.CFG, timeout=10)
        self.assertEqual(post.call_count, nlp_parser._HTTP_RETRIES + 1)
        self.assertIn("已尝试", str(ctx.exception))

    def test_does_not_retry_on_client_error(self):
        """400 属客户端错误（提示词/参数问题），重试无意义，应立即失败。"""
        with (
            self._post(FakeResponse("", ok=False, status_code=400)) as post,
            mock.patch("ai_network_suite.nlp_parser.time.sleep"),
            self.assertRaises(RuntimeError),
        ):
            nlp_parser._chat([{"role": "user", "content": "x"}], self.CFG, timeout=10)
        self.assertEqual(post.call_count, 1)

    def test_gateway_status_codes_are_retried(self):
        """网关临时错误码必须可重试（第三轮 A10 补的 507/520/522/524）。

        第五轮复核指出：全测试目录**零**处提到这几个码，删掉它们时全量测试仍全绿——
        "补了网关错误码"这句声明没有防线。LLM 网关常挂在 Cloudflare 后面，
        520/522/524 是高峰期最常见的偶发错误，漏掉它们等于把一次抖动变成一次失败。
        """
        for status in (507, 520, 522, 524):
            with self.subTest(status=status):
                server = [
                    FakeResponse("", ok=False, status_code=status),
                    FakeResponse("{}", ok=True),
                ]
                with (
                    self._post(*server) as post,
                    mock.patch("ai_network_suite.nlp_parser.time.sleep"),
                ):
                    nlp_parser._chat([{"role": "user", "content": "x"}], self.CFG, timeout=10)
                self.assertEqual(post.call_count, 2, f"{status} 应重试一次后成功")

    def test_permanent_transport_errors_are_not_retried(self):
        """证书/代理类传输错误**不重试**（第三轮 A10）。

        它们是 ``ConnectionError`` 的子类，因此会被"传输层可重试"这条规则误收；
        但证书不受信、代理配置错误重试 4 次也不会变好，只让用户多等约 8 秒。
        第五轮复核：清空 `_PERMANENT_TRANSPORT` 时全量测试仍全绿 → 这里补上。
        """
        import requests

        for exc in (
            requests.exceptions.SSLError("certificate verify failed"),
            requests.exceptions.ProxyError("cannot connect to proxy"),
        ):
            with self.subTest(exc=type(exc).__name__):
                with (
                    self._post(exc) as post,
                    mock.patch("ai_network_suite.nlp_parser.time.sleep"),
                    self.assertRaises(RuntimeError),
                ):
                    nlp_parser._chat([{"role": "user", "content": "x"}], self.CFG, timeout=10)
                self.assertEqual(post.call_count, 1, f"{type(exc).__name__} 不应重试")

    def test_does_not_retry_on_non_transport_errors(self):
        """参数/头/URL 类异常**不重试**，且不把 Authorization 值带进错误文本。

        第二轮复核 A2：`InvalidHeader` 曾是 `RequestException` 的子类而被无脑重试 4 次，
        而 requests 会把它回显成 ``... header value: 'Bearer sk-…'``——
        应用自己的 Key 就出现在错误信息里。
        """
        import requests

        bad = requests.exceptions.InvalidHeader(
            "Invalid leading whitespace in header value: 'Bearer sk-live-9f3a2b7c8d1e4f5a'"
        )
        with (
            self._post(bad) as post,
            mock.patch("ai_network_suite.nlp_parser.time.sleep"),
            self.assertRaises(RuntimeError) as ctx,
        ):
            nlp_parser._chat([{"role": "user", "content": "x"}], self.CFG, timeout=10)
        self.assertEqual(post.call_count, 1, "非传输层异常不应重试")
        # 错误文本本身可能带出 Key（requests 的行为），因此由出口统一脱敏；
        # 这里断言"重试次数"这一可控行为，脱敏由 test_main/test_gui 的出口用例覆盖。
        self.assertIn("接口调用失败", str(ctx.exception))

    def test_retries_on_connection_error(self):
        """连接失败属传输层错误，应重试。"""
        import requests

        with (
            self._post(
                requests.exceptions.ConnectionError("boom"),
                FakeResponse('{"a": 1}'),
            ) as post,
            mock.patch("ai_network_suite.nlp_parser.time.sleep"),
        ):
            content, _finish = nlp_parser._chat(
                [{"role": "user", "content": "x"}], self.CFG, timeout=10
            )
        self.assertEqual(content, '{"a": 1}')
        self.assertEqual(post.call_count, 2)

    def test_truncated_output_detected(self):
        """finish_reason=length 时应给出明确的"被截断"错误，而不是盲目重试/解析失败。

        第十二轮：判据从 :func:`_chat` 下移到 :func:`_chat_json`（"确实需要 JSON"的
        那一层），因此这里改测 ``_chat_json``。下移的原因见
        ``test_connection_probe_is_not_defeated_by_tiny_max_tokens``：GUI「测试连接」
        用 ``json_mode=False`` + 极小 ``max_tokens``，原先会被这条判据无条件误报。
        """

        class _Truncated(FakeResponse):
            def json(self):
                return {
                    "choices": [
                        {"message": {"content": '{"devices": ['}, "finish_reason": "length"}
                    ]
                }

        with self._post(_Truncated("")) as post, self.assertRaises(RuntimeError) as ctx:
            nlp_parser._chat_json(
                [{"role": "user", "content": "x"}], self.CFG, timeout=10, max_tokens=64
            )
        msg = str(ctx.exception)
        self.assertIn("截断", msg)
        self.assertIn("64", msg)
        # fail-fast：max_tokens 是请求参数，重试改不了它（第九轮 Q-8 的意图）
        self.assertEqual(post.call_count, 1, "截断不应触发重试")

    def test_connection_probe_is_not_defeated_by_tiny_max_tokens(self):
        """连通性探测（``json_mode=False`` + 极小 ``max_tokens``）**不得**被误判为失败。

        用户实测缺陷（第十二轮）：GUI「测试连接」用 ``max_tokens=1`` 且不要 JSON，
        而旧判据在 :func:`_chat` 里**无条件**把 ``finish_reason=length`` 当错误抛出，
        消息还写着"JSON 不完整"——于是测试连接 100% 显示失败，真实故障
        （断网/鉴权失败）反而被这条消息盖住，用户看到 4 条一模一样的报错。

        这里钉住三条边界：
        1. ``json_mode=False`` + 截断 → 返回内容与 ``finish_reason``，**不抛**；
        2. 返回的 ``finish_reason`` 确实是 ``"length"``，GUI 据此提示"连接正常但被截断"；
        3. 一句话都没输出就被截断（空内容）仍要报错，且消息**不再谎称 JSON**。
        """
        with self._post(FakeResponse("正常", finish_reason="length")):
            content, finish = nlp_parser._chat(
                [{"role": "user", "content": "只回复两个字：正常"}],
                self.CFG,
                timeout=10,
                max_tokens=1,
                json_mode=False,
            )
        self.assertEqual(content, "正常", "有内容时不应把自己截断的响应当失败")
        self.assertEqual(finish, "length", "调用方需要 finish_reason 才能如实提示")

        with (
            self._post(FakeResponse("", finish_reason="length")),
            self.assertRaises(RuntimeError) as ctx,
        ):
            nlp_parser._chat(
                [{"role": "user", "content": "x"}],
                self.CFG,
                timeout=10,
                max_tokens=1,
                json_mode=False,
            )
        msg = str(ctx.exception)
        self.assertIn("没有输出任何内容", msg)
        self.assertIn("max_tokens=1", msg)
        self.assertNotIn("JSON", msg, "非 JSON 请求不该被说成 JSON 不完整（用户实测的误导来源）")


if __name__ == "__main__":
    unittest.main(verbosity=2)
