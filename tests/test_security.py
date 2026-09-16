"""安全加固测试：XML 实体膨胀/外部实体拒绝、导出文件名消毒、密钥脱敏。

对应需求 REQ-D-10（路径穿越）、REQ-D-11（XML 加固），以及日志脱敏约束。
这些测试是"安全声明可被验证"的依据——没有它们，加固只是代码里的一句话。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from defusedxml.common import DefusedXmlException

from ai_network_suite import logging_setup, pkt_crypto, roles, topology_reader, xml_safe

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

    def test_parse_missing_file_raises_filenotfound(self):
        """缺文件的异常类型要稳定（文档已声明），不能被包装成 ValueError。"""
        with self.assertRaises(FileNotFoundError):
            xml_safe.parse(str(Path(tempfile.gettempdir()) / "ans_does_not_exist_12345.xml"))

    def test_fromstring_rejects_non_text(self):
        with self.assertRaises(TypeError):
            xml_safe.fromstring(123)  # type: ignore[arg-type]

    def test_non_utf8_xml_reports_the_file_name(self):
        """非 UTF-8 的 .xml 必须给出**带文件名**的错误（原先只有裸解码错误）。"""
        with tempfile.TemporaryDirectory(prefix="ans_test_sec_") as d:
            p = Path(d) / "utf16.xml"
            p.write_bytes('<?xml version="1.0"?><a/>'.encode("utf-16"))
            with self.assertRaises(ValueError) as ctx:
                topology_reader.load_topology(str(p))
            self.assertIn("utf16.xml", str(ctx.exception))
            self.assertIn("UTF-8", str(ctx.exception))


def _pack_pkt(payload: bytes) -> bytes:
    """用 vendored 原语把 XML 载荷打包成**合法**的 .pkt（本测试组构造样本用）。"""
    from ai_network_suite._vendor import load_crypto

    _decrypt, compress_qt, obf_stage2, encrypt_pkt, obf_stage1 = load_crypto()
    return obf_stage1(encrypt_pkt(obf_stage2(compress_qt(payload))))


class TestPktDecompressionBomb(unittest.TestCase):
    """`.pkt` 是"压缩+加密"容器，必须防解压炸弹（第二轮复核 A3）。

    实测放大倍数可达 ~1000 倍：130 KB 的合法密文曾解出 128 MB。加固后
    在**解压前**先校验 qCompress 头部声明的长度。
    """

    def test_normal_payload_still_round_trips(self):
        payload = b"<PACKETTRACER5><VERSION>8.2.0.0162</VERSION></PACKETTRACER5>"
        self.assertEqual(pkt_crypto.decrypt_pkt_bytes(_pack_pkt(payload)), payload.decode())

    def test_declared_size_over_limit_is_rejected_before_decompressing(self):
        """声明长度超限时必须**在解压前**拒绝。

        做法：把上限临时调到 1 KB，再喂一个 4 KB 的合法载荷——如果实现是
        "先解压再检查"，这里也会抛错，但内存已经吃满；本用例同时断言错误信息
        说明是**声明长度**超限（即走的是头部预检分支）。
        """
        blob = _pack_pkt(b"A" * 4096)
        with (
            mock.patch.object(pkt_crypto, "_MAX_DECOMPRESSED_BYTES", 1024),
            self.assertRaises(ValueError) as ctx,
        ):
            pkt_crypto.decrypt_pkt_bytes(blob)
        self.assertIn("解压体积异常", str(ctx.exception))
        self.assertIn("上限", str(ctx.exception))

    def test_legit_large_payload_within_limit_is_accepted(self):
        payload = (b"<a>ok</a>" * 4096)[:200_000]
        self.assertEqual(len(pkt_crypto.decrypt_pkt_bytes(_pack_pkt(payload))), len(payload))

    def test_controlled_decrypt_matches_vendored(self):
        """受控实现必须与 vendored 逐字节一致（否则等于悄悄改了格式语义）。

        受控实现只是把 vendored 的步骤重排以在解压前设限；这条测试保证两者输出相同。
        """
        from ai_network_suite._vendor import load_crypto
        from ai_network_suite.paths import skeleton_path

        vendored_decrypt = load_crypto()[0]
        data = skeleton_path().read_bytes()
        mine = pkt_crypto.decrypt_pkt_bytes(data)
        theirs = vendored_decrypt(data).decode("utf-8", errors="replace")
        self.assertEqual(mine, theirs)

    def test_truncated_and_garbage_pkt_fail_cleanly(self):
        for blob in (b"", b"ab", b"x" * 20):
            with self.subTest(size=len(blob)), self.assertRaises(ValueError):
                pkt_crypto.decrypt_pkt_bytes(blob)

    def test_oversized_input_file_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_sec_") as d:
            p = Path(d) / "huge.pkt"
            p.write_bytes(b"\x00" * (topology_reader._MAX_TOPOLOGY_FILE_BYTES + 1))
            with self.assertRaises(ValueError) as ctx:
                topology_reader.decrypt_pkt_to_xml(str(p))
            self.assertIn("过大", str(ctx.exception))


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
