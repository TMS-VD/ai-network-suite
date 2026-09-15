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
    """

    def __init__(self, content: str, ok: bool = True, status_code: int | None = None):
        self._content = content
        self._ok = ok
        self.status_code = status_code if status_code is not None else (200 if ok else 500)

    def raise_for_status(self):
        if not self._ok:
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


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
            content = nlp_parser._chat([{"role": "user", "content": "x"}], self.CFG, timeout=10)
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

    def test_truncated_output_detected(self):
        """finish_reason=length 时应给出明确的"被截断"错误，而不是盲目重试/解析失败。"""

        class _Truncated(FakeResponse):
            def json(self):
                return {
                    "choices": [
                        {"message": {"content": '{"devices": ['}, "finish_reason": "length"}
                    ]
                }

        with self._post(_Truncated("")), self.assertRaises(RuntimeError) as ctx:
            nlp_parser._chat(
                [{"role": "user", "content": "x"}], self.CFG, timeout=10, max_tokens=64
            )
        msg = str(ctx.exception)
        self.assertIn("截断", msg)
        self.assertIn("64", msg)


if __name__ == "__main__":
    unittest.main(verbosity=2)
