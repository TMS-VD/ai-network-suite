"""整合版新增能力测试：自然语言 -> 拓扑规格（generate_topology_spec）。

用 mock 伪造 DeepSeek 响应，验证：规格解析、端口命名修正、悬空连接过滤。
"""

import json
import unittest
from unittest import mock

import requests

from ai_network_suite import nlp_parser


class FakeResp:
    """模拟 requests.Response：必须提供 status_code（真实 Response 必有），
    否则无法覆盖"对 429/5xx 做退避重试"的逻辑。"""

    def __init__(self, content, status_code: int = 200):
        self._content = content
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(f"HTTP {self.status_code}")

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def _fake(content):
    return mock.patch("ai_network_suite.nlp_parser.requests.post", return_value=FakeResp(content))


class TestGenerateTopologySpec(unittest.TestCase):
    """generate_topology_spec 的测试；patch load_config 避免依赖本机 .env 的 key。"""

    def setUp(self):
        self._lc = mock.patch(
            "ai_network_suite.nlp_parser.load_config",
            return_value={
                "api_base": "http://x/v1",
                "api_key": "sk-test",
                "model": "deepseek-chat",
            },
        )
        self._lc.start()

    def tearDown(self):
        self._lc.stop()

    GOOD = json.dumps(
        {
            "devices": [
                {"name": "SW1", "type": "switch", "config": ["hostname SW1", "vlan 10", "exit"]},
                {"name": "PC1", "type": "pc", "config": []},
                {"name": "PC2", "type": "pc", "config": []},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                },
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/2",
                    "dst": "PC2",
                    "dst_port": "FastEthernet0",
                },
            ],
        },
        ensure_ascii=False,
    )

    def test_parses_spec(self):
        with _fake(self.GOOD):
            spec = nlp_parser.generate_topology_spec("3台PC连交换机划分VLAN 10")
        self.assertEqual([d["name"] for d in spec["devices"]], ["SW1", "PC1", "PC2"])
        self.assertEqual(len(spec["links"]), 2)
        self.assertEqual(spec["links"][0]["src_port"], "FastEthernet0/1")

    def test_invalid_port_autofixed_with_warning(self):
        bad = self.GOOD.replace("FastEthernet0/1", "FastEthernet0/99")
        with _fake(bad):
            spec = nlp_parser.generate_topology_spec("测试")
        self.assertEqual(spec["links"][0]["src_port"], "FastEthernet0/24")  # 超范围修正
        self.assertTrue(any("99" in w for w in spec["warnings"]))

    def test_unknown_device_in_link_skipped_with_warning(self):
        bad = self.GOOD.replace('"src": "SW1"', '"src": "GHOST"')
        with _fake(bad):
            spec = nlp_parser.generate_topology_spec("测试")
        self.assertEqual(len(spec["links"]), 0)
        self.assertTrue(any("GHOST" in w for w in spec["warnings"]))

    def test_unsupported_type_raises(self):
        bad = self.GOOD.replace('"type": "switch"', '"type": "firewall"')
        with _fake(bad), self.assertRaises(RuntimeError):
            nlp_parser.generate_topology_spec("测试")

    def test_invalid_json_raises(self):
        with _fake("不是JSON"), self.assertRaises(RuntimeError):
            nlp_parser.generate_topology_spec("测试")


if __name__ == "__main__":
    unittest.main(verbosity=2)
