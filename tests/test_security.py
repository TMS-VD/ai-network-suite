"""安全加固测试：XML 实体膨胀/外部实体拒绝、导出文件名消毒、密钥脱敏。

对应需求 REQ-D-10（路径穿越）、REQ-D-11（XML 加固），以及日志脱敏约束。
这些测试是"安全声明可被验证"的依据——没有它们，加固只是代码里的一句话。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from defusedxml.common import DefusedXmlException

from ai_network_suite import logging_setup, roles, topology_reader, xml_safe

# "billion laughs"：实体指数级展开，标准 ElementTree 会吃满内存
BILLION_LAUGHS = """<?xml version="1.0"?>
<!DOCTYPE lolz [
  <!ENTITY lol "lol">
  <!ENTITY lol2 "&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;&lol;">
  <!ENTITY lol3 "&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;&lol2;">
]>
<PACKETTRACER5><VERSION>&lol3;</VERSION></PACKETTRACER5>
"""

# 外部实体：可用于读取本地文件（XXE）
XXE = """<?xml version="1.0"?>
<!DOCTYPE foo [ <!ENTITY xxe SYSTEM "file:///C:/Windows/win.ini"> ]>
<PACKETTRACER5><VERSION>&xxe;</VERSION></PACKETTRACER5>
"""


class TestXmlHardening(unittest.TestCase):
    """REQ-D-11：危险的 XML 构造必须被拒绝，而不是被解析。"""

    def test_billion_laughs_rejected(self):
        # defusedxml 对内部实体定义直接抛 DefusedXmlException 的子类（EntitiesForbidden）
        with self.assertRaises(DefusedXmlException):
            xml_safe.fromstring(BILLION_LAUGHS)

    def test_xxe_rejected(self):
        with self.assertRaises(DefusedXmlException):
            xml_safe.fromstring(XXE)

    def test_normal_xml_still_parses(self):
        """加固不能误伤正常文件。"""
        root = xml_safe.fromstring("<PACKETTRACER5><VERSION>8.2.0.0162</VERSION></PACKETTRACER5>")
        self.assertEqual(root.findtext("VERSION"), "8.2.0.0162")

    def test_reader_rejects_malicious_file_with_friendly_error(self):
        """通过对外入口（load_topology）喂入恶意 XML，必须抛 ValueError 而非崩溃。"""
        with tempfile.TemporaryDirectory(prefix="ans_test_sec_") as d:
            p = Path(d) / "evil.xml"
            p.write_text(BILLION_LAUGHS, encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                topology_reader.load_topology(str(p))
            self.assertIn("安全策略", str(ctx.exception))

    def test_reader_reports_broken_xml_as_value_error(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_sec_") as d:
            p = Path(d) / "broken.xml"
            p.write_text("<NOT><CLOSED>", encoding="utf-8")
            with self.assertRaises(ValueError) as ctx:
                topology_reader.load_topology(str(p))
            self.assertIn("解析失败", str(ctx.exception))

    def test_parse_file_entry_is_hardened_too(self):
        """**文件**入口同样必须走 defusedxml。

        为什么单列一条：变异测试（对抗式复核 C 组）显示——把 ``xml_safe.parse``
        换回标准库 ``xml.etree.ElementTree.parse`` 时**没有任何测试失败**，
        而模板银行读文件走的正是 ``parse``。也就是说"加固存在"这件事
        之前只被 ``fromstring`` 的用例覆盖，"文件入口"完全没有防线。
        标准库 ``ET.parse`` 会成功展开实体，因此"抛 DefusedXmlException"就是
        "确实走了 defusedxml"的行为证据。
        """
        with tempfile.TemporaryDirectory(prefix="ans_test_sec_") as d:
            p = Path(d) / "evil.xml"
            p.write_text(XXE, encoding="utf-8")
            with self.assertRaises(DefusedXmlException):
                xml_safe.parse(str(p))

    def test_parse_file_entry_parses_normal_file(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_sec_") as d:
            p = Path(d) / "ok.xml"
            p.write_text("<a><b>1</b></a>", encoding="utf-8")
            tree = xml_safe.parse(str(p))
            self.assertEqual(tree.getroot().findtext("b"), "1")


class TestSecretRedaction(unittest.TestCase):
    """日志脱敏：任何日志出口都不得出现完整 API Key。"""

    def test_redacts_sk_style_key(self):
        self.assertNotIn("sk-abcdef123456", logging_setup.redact("key=sk-abcdef123456"))

    def test_redacts_bearer_header(self):
        out = logging_setup.redact("Authorization: Bearer abcdef1234567890")
        self.assertNotIn("abcdef1234567890", out)
        self.assertIn("***", out)

    def test_redacts_api_key_assignment(self):
        out = logging_setup.redact('{"api_key": "supersecret12345"}')
        self.assertNotIn("supersecret12345", out)

    def test_keeps_normal_text(self):
        self.assertEqual(logging_setup.redact("普通日志内容"), "普通日志内容")

    def test_empty_input(self):
        self.assertEqual(logging_setup.redact(""), "")


class TestRoleKeywordsExtended(unittest.TestCase):
    """中文名称识别（相对重构前的增强，需被测试固定住）。"""

    def test_chinese_firewall_name_recognised(self):
        self.assertTrue(roles.is_firewall("防火墙"))
        self.assertEqual(roles.classify("防火墙", "router"), roles.Role.FIREWALL)

    def test_asa_recognised_as_firewall(self):
        self.assertTrue(roles.is_firewall("ASA1"))

    def test_chinese_aggregation_recognised(self):
        self.assertEqual(roles.classify("汇聚交换机", "switch"), roles.Role.AGGREGATION)


if __name__ == "__main__":
    unittest.main(verbosity=2)
