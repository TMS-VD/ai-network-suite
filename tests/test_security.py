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


def _pack_raw_blob(blob: bytes) -> bytes:
    """把**已构造好的** ``4 字节长度 + zlib 流`` 载荷加密成合法容器（不压缩）。

    用于构造"头部声明撒谎"的样本：容器本身合法，内部结构由调用方给定。
    """
    from ai_network_suite._vendor import load_crypto

    _decrypt, _compress_qt, obf_stage2, encrypt_pkt, obf_stage1 = load_crypto()
    return obf_stage1(encrypt_pkt(obf_stage2(blob)))


def _pack_pkt_with_incomplete_stream(declared: int, partial: bytes) -> bytes:
    """构造"头部声明完整、实际压缩流未结束"的合法容器（第三轮复核 A13 用）。

    qCompress 的布局是 ``4 字节大端长度 + zlib 流``。这里用 ``Z_SYNC_FLUSH``
    写出一个**没有结束标记**的 zlib 流，并把头部长度写成完整的 ``declared``：
    容器本身合法（EAX 标签是对真实字节算的），但解压出来的字节数少于声明值。
    """
    import struct
    import zlib as _zlib

    from ai_network_suite._vendor import load_crypto

    compressor = _zlib.compressobj()
    body = compressor.compress(partial) + compressor.flush(_zlib.Z_SYNC_FLUSH)
    blob = struct.pack(">I", declared) + body
    _decrypt, _compress_qt, obf_stage2, encrypt_pkt, obf_stage1 = load_crypto()
    return obf_stage1(encrypt_pkt(obf_stage2(blob)))


class TestPktDecompressionBomb(unittest.TestCase):
    """`.pkt` 是"压缩+加密"容器，必须防解压炸弹（第二轮复核 A3）。

    实测放大倍数可达 ~1000 倍：130 KB 的合法密文曾解出 128 MB。加固后
    在**解压前**先校验 qCompress 头部声明的长度。
    """

    def test_normal_payload_still_round_trips(self):
        payload = b"<PACKETTRACER5><VERSION>8.2.0.0162</VERSION></PACKETTRACER5>"
        self.assertEqual(pkt_crypto.decrypt_pkt_bytes(_pack_pkt(payload)), payload.decode())

    def test_empty_payload_round_trips(self):
        """空载荷必须能往返（第五轮复核 B9）。

        新增的"流未正常结束"检查曾把 ``encrypt_xml_bytes(b"")`` 的产物判成损坏：
        ``declared == 0`` 时若仍传 ``max_length=0``，zlib 一个字节都不消费、
        ``eof`` 永远为 False。空流没有放大风险，应当直接解压并接受。
        """
        self.assertEqual(pkt_crypto.decrypt_pkt_bytes(pkt_crypto.encrypt_xml_bytes(b"")), "")
        self.assertEqual(
            pkt_crypto.decrypt_pkt_bytes(pkt_crypto.encrypt_xml_bytes(b"<a/>")), "<a/>"
        )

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

    def test_length_boundary_and_missing_header_are_explicit_value_errors(self):
        """两条"短输入"检查必须给出自己的 ValueError（第三轮复核 P6/P7）。

        变异实测：把 ``<= 16`` 放宽成 ``< 16``、或取消 ``len(blob) < 4`` 的头部检查，
        全套测试仍然全绿——因为下游的 ``struct.error`` / EAX 异常恰好也是"抛异常"。
        这里断言**错误类型与消息**，让这两条守卫各自有防线。
        """
        # 恰好 16 字节：必须由"长度不足以包含 EAX tag"这条守卫拦下
        with self.assertRaises(ValueError) as ctx:
            pkt_crypto.decrypt_pkt_bytes(b"x" * 16)
        self.assertIn("长度不足", str(ctx.exception))

        # 解密后不足 4 字节（头部长度字段缺失）：必须是 ValueError 而不是 struct.error。
        # 用桩替换 vendored 原语，直接构造"解密后只有 0/2 字节"的中间态——
        # 真实容器受混淆层填充影响，无法从外部把 blob 压到 4 字节以下。
        class _FakeEax:
            def __init__(self, _cipher):
                pass

            def decrypt(self, *, nonce, ciphertext, tag):
                return b""

        class _FakeTwofish:
            def __init__(self, _key):
                pass

            def encrypt(self, data: bytes) -> bytes:
                return data

        def _identity(data: bytes) -> bytes:
            return data

        with mock.patch.object(
            pkt_crypto,
            "load_crypto_parts",
            return_value=(_identity, _identity, None, _FakeEax, _FakeTwofish),
        ):
            for blob in (b"\x00\x00", b""):
                with self.assertRaises(ValueError, msg=f"blob={blob!r}") as inner:
                    pkt_crypto.decrypt_pkt_bytes(b"y" * 32)
                self.assertIn("头部长度字段", str(inner.exception))

    def test_oversized_input_file_is_rejected(self):
        with tempfile.TemporaryDirectory(prefix="ans_test_sec_") as d:
            p = Path(d) / "huge.pkt"
            p.write_bytes(b"\x00" * (topology_reader._MAX_TOPOLOGY_FILE_BYTES + 1))
            with self.assertRaises(ValueError) as ctx:
                topology_reader.decrypt_pkt_to_xml(str(p))
            self.assertIn("过大", str(ctx.exception))

    def test_truncated_stream_is_not_silently_accepted(self):
        """压缩流未结束时必须报错，而不是返回部分数据（第三轮复核 A13）。

        ``zlib.decompressobj().decompress(data, max_length)`` 在 ``max_length``
        用尽而流未结束时**静默返回部分数据**；若不检查 ``eof``/``unconsumed_tail``，
        损坏文件会被当成合法拓扑，且与"与 vendored 逐字节一致"的声明矛盾。
        """
        payload = b"<PACKETTRACER5>" + b"A" * 50_000 + b"</PACKETTRACER5>"
        lying = _pack_pkt_with_incomplete_stream(len(payload), payload)
        with self.assertRaises(ValueError) as ctx:
            pkt_crypto.decrypt_pkt_bytes(lying)
        self.assertIn("损坏", str(ctx.exception))
        # 声明 1024 字节、实际能展开几十 KB 的"说谎头部"同样必须被拒
        big = b"B" * 200_000
        lying_big = _pack_pkt_with_incomplete_stream(1024, big)
        with self.assertRaises(ValueError):
            pkt_crypto.decrypt_pkt_bytes(lying_big)

    def test_bounded_decompress_really_passes_max_length(self):
        """有界解压必须**真的**把 ``max_length`` 传下去（第三轮复核 C1）。

        为什么需要结构断言：删掉 ``max_length`` 参数后，行为上只会"多花内存/时间"，
        任何基于结果的用例都仍然通过——于是这道唯一的实质防线可以静默消失
        （复核者实测：删掉后 402 项测试全绿）。这里用探针记录真实调用参数。
        """
        real_decompressobj = pkt_crypto.zlib.decompressobj
        recorded: list[object] = []

        class _Spy:
            def __init__(self) -> None:
                self._inner = real_decompressobj()

            def decompress(self, data: bytes, max_length: int = 0):
                recorded.append(max_length)
                return self._inner.decompress(data, max_length)

            def __getattr__(self, name: str):
                return getattr(self._inner, name)

        payload = b"<a>ok</a>" * 100
        with mock.patch.object(pkt_crypto.zlib, "decompressobj", _Spy):
            self.assertEqual(pkt_crypto.decrypt_pkt_bytes(_pack_pkt(payload)), payload.decode())
        self.assertEqual(
            recorded,
            [len(payload)],
            "有界解压必须把头部声明的长度作为 max_length 传给 zlib（否则防线形同虚设）",
        )

    def test_decompression_limit_is_a_sane_value(self):
        """解压上限本身要有防线（第三轮复核 C2）：把常量抬到 1<<62 时不得全绿。"""
        self.assertLessEqual(
            pkt_crypto._MAX_DECOMPRESSED_BYTES,
            1024 * 1024 * 1024,
            "解压上限被抬得过大，等于没有防线（内存可被单文件吃光）",
        )
        self.assertGreaterEqual(
            pkt_crypto._MAX_DECOMPRESSED_BYTES,
            8 * 1024 * 1024,
            "上限过小会把正常拓扑文件误判为炸弹",
        )
        # 声明值刚超过上限即拒（边界必须是真的在比较，而不是永不触发）
        blob = pkt_crypto.struct.pack(">I", pkt_crypto._MAX_DECOMPRESSED_BYTES + 1)
        fake = _pack_raw_blob(blob + b"\x00" * 32)
        with self.assertRaises(ValueError) as ctx:
            pkt_crypto.decrypt_pkt_bytes(fake)
        self.assertIn("解压体积异常", str(ctx.exception))

    def test_all_pkt_entry_points_share_the_size_limit(self):
        """``.pkt`` 的**每个**入口都必须先做体积预检（第三轮复核 A3）。

        原先只有 ``topology_reader`` 检查：``verify_pkt`` 与
        ``export_device_templates``（``collect_templates.py`` CLI 可达）
        对同一个 64 MB+1 的文件会一路解密下去（实测 40 s 仍在跑）。
        """
        from ai_network_suite import topology_builder

        with tempfile.TemporaryDirectory(prefix="ans_test_sec_") as d:
            p = Path(d) / "huge.pkt"
            p.write_bytes(b"\x00" * (pkt_crypto.MAX_PKT_FILE_BYTES + 1))
            with self.assertRaises(ValueError) as ctx1:
                topology_builder.verify_pkt(str(p))
            self.assertIn("过大", str(ctx1.exception))
            with self.assertRaises(ValueError) as ctx2:
                topology_builder.export_device_templates(str(p), out_dir=str(Path(d) / "tpl"))
            self.assertIn("过大", str(ctx2.exception))
            # 三个入口共用同一个上限数字，避免"三套阈值漂移"
            self.assertEqual(
                topology_reader._MAX_TOPOLOGY_FILE_BYTES, pkt_crypto.MAX_PKT_FILE_BYTES
            )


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

    def test_masks_secret_tail_after_a_split(self):
        """密钥里混进空格/换行时，掩码不得只盖住前半段（第三轮复核 A1）。

        token 字符集必须排除空白（否则会把结构化日志的收尾一起吃掉），
        于是 ``sk-AAAA SUPERSECRETKEYMATERIAL9876`` 原先只掩到空格为止，
        后半段原样进 GUI/CLI/日志。
        """
        for text in (
            "api_key=sk-AAAA SUPERSECRETKEYMATERIAL9876",
            "Authorization: Bearer sk-AAAA SUPERSECRETKEYMATERIAL9876",
            "sk-\nABCDEF123456",
            "sk- ABCDEF123456",
            "api_key%3Dsk-ABCDEF123456",
        ):
            with self.subTest(text=text):
                out = logging_setup.redact(text)
                self.assertNotIn("SUPERSECRETKEYMATERIAL9876", out)
                self.assertNotIn("ABCDEF123456", out)
                self.assertIn("***", out)

    def test_does_not_eat_ordinary_prose_after_a_mask(self):
        """掩码的"尾巴兜底"不能把普通英文句子一起掩掉（可读性约束）。"""
        out = logging_setup.redact("Bearer *** response is invalid")
        self.assertEqual(out, "Bearer *** response is invalid")

    def test_tail_rule_spares_dates_and_times(self):
        """尾巴兜底的**日期豁免**必须有用例（第七轮验收 B-6 / 存活变异 X6）。

        时间戳（``2026-09-16T12:09:52``）含数字、看起来像密钥延续，但掩掉前半段
        会得到 ``***:09:52`` 这种被改坏的信息——掩码宁可漏一点，也不该把可读信息
        切成碎片。删掉这条豁免时全量测试仍然全绿，因此单列一条。
        """
        for text, expected in (
            ("Bearer *** 2026-09-16T12:09:52", "Bearer *** 2026-09-16T12:09:52"),
            ("Bearer *** 2026-09-16", "Bearer *** 2026-09-16"),
            ("Bearer *** gpt-4o-mini", "Bearer *** gpt-4o-mini"),
        ):
            with self.subTest(text=text):
                self.assertEqual(logging_setup.redact(text), expected)
        # 反过来：真正像密钥的尾巴仍然要掩
        self.assertEqual(
            logging_setup.redact("Bearer *** SUPERSECRETKEYMATERIALXYZ"),
            "Bearer *** ***",
        )

    def test_glued_secret_is_still_masked(self):
        """密钥与前面的字符**粘连**时也必须掩（第七轮验收 B-1）。

        最自然的触发：``api_base`` 少写一个 ``/``，变成 ``.../v1sk-live-0123…``；
        或 Key 前有 ``\\t``/``\\n``，被 ``urlsplit`` 吃掉后与路径粘连。原正则要求
        ``\\b`` 词边界，于是整段原样泄漏，而 ``requests`` 会把这条 URL 回显进异常。
        """
        for text, secret in (
            ("v1sk-live-0123456789abcdef", "sk-live-0123456789abcdef"),
            ("/v1sk-live-0123456789abcdef/chat/completions", "sk-live-0123456789abcdef"),
            ("url: https://h/v1\tsk-live-0123456789abcdef", "sk-live-0123456789abcdef"),
            ("prefix-xoxb-1234567890-abcdef", "xoxb-1234567890-abcdef"),
            ("ghp_abcdefghij1234", "ghp_abcdefghij1234"),
        ):
            with self.subTest(text=text):
                out = logging_setup.redact(text)
                self.assertNotIn(secret, out, f"粘连形态未掩码: {out!r}")
                self.assertIn("***", out)

    def test_hostname_shaped_sk_names_are_not_masked(self):
        """``SK-Core-SW1``/``SK-Distribution-SW1`` 这类配置名字不能被误掩（B-3）。

        第五轮只钉住了 ``SK-CORE-SW1`` 一种拼写，于是大小写混排的主机名
        （``SK-Core-SW1``）仍会被掩成 ``***``——界面显示的配置与导出的 .txt 不一致。
        """
        for name in (
            "hostname SK-CORE-SW1",
            "hostname SK-Core-SW1",
            "hostname SK-Distribution-SW1",
            "hostname RK-Core-SW1",
        ):
            with self.subTest(name=name):
                self.assertEqual(logging_setup.redact(name), name, "主机名被误掩")
        # 但真 Key 形态仍然要掩（含大写前缀的 12 位十六进制样式）
        self.assertEqual(logging_setup.redact("SK-ABCDEF123456"), "***")
        self.assertEqual(logging_setup.redact("sk-abc"), "***")

    def test_ordinary_identifiers_containing_sk_or_rk_are_not_masked(self):
        """含 ``sk_``/``rk_`` 的普通标识符不能被误掩（第七轮 B-1 修复引入的回归）。

        为了堵住粘连泄漏，前缀规则去掉了 ``\\b``；若同时保留"小写前缀一律掩码"，
        日志里的 logger 名字会被改成 ``ai_netwo***.main``（实测），
        ``task_runner``/``risk_assessment``/``disk_usage`` 也会被吃掉。
        因此"粘连 + 小写前缀"必须走"本体像密钥"的判据。
        """
        for text in (
            "ai_network_suite.main",
            "2026-09-16 ERROR ai_network_suite.pipeline: 完成",
            "task_runner 开始",
            "risk_assessment",
            "disk_usage",
        ):
            with self.subTest(text=text):
                self.assertEqual(logging_setup.redact(text), text, "普通标识符被误掩")

    def test_short_glued_forms_are_a_documented_boundary(self):
        """两类"粘连后不可区分"的形态，此处选择不掩（刻意取舍，非回归）。

        第七轮曾把整类"粘连且本体短"的形态都放过（含 ``xsk-abc123``）；第八轮复核
        指出那是**泄漏**。第八轮收紧后的判据是：

        * **含数字**（连字符分隔，本体 ≥6 字符）→ 掩，``xsk-abc123`` 由此被堵住；
        * **像密钥**（≥8 字符且含数字的分段，或 ≥13 字符且非全小写字母的分段）→ 掩。

        仍然**不可区分**的只剩两类，本模块选择"不掩"：

        1. 下划线分隔的粘连：``task_runner2``（标识符）与 ``xsk_abc123``（短密钥）同形；
        2. 连字符分隔 + **全小写纯字母**本体：``network-attached``（复合词）与
           ``xsk-abcdefghijkl``（短密钥）同形。

        取舍理由：下划线标识符（logger 名、函数名、路径）和英文复合词在本项目的
        日志/配置出口里极其常见，误掩会**改坏用户可见的配置文本**（第八轮 F-1/F-2
        正是这类缺陷）；而这两种形态都不是真实 Key 的形态（真 Key 至少含数字）。
        真正长度的 Key 与 ``api_base`` 通道由 ``_sanitize_api_base`` 在源头剥掉。
        这条用例把两侧行为都钉住：取舍一旦被翻转，就必须显式改这里。
        """
        ambiguous = (
            "task_runner2",
            "disk_usage2",
            "xsk_abc123",
            "xsk-abcdefghijkl",
            "xsk-abcdefghijklmno",
            "network-attached",
            "network-administration",
            "work-in-progress",
            "framework-generated",
            "benchmark-results",
            "asterisk-based",
            "bookmark-sync",
            "desk-lamp",
            "remark-only",
            "risk- assessment",
            "task- runner",
        )
        for text in ambiguous:
            with self.subTest(text=text):
                self.assertEqual(
                    logging_setup.redact(text),
                    text,
                    "该形态的处理方式被改动了——请同步更新 docstring 里的边界说明",
                )
        # 含数字 / 非全小写字母的形态**必须**掩（第八轮复核 A1-A21 的泄漏项）
        for text in (
            "xsk-abc123",
            "xrk-abc123",
            "xsk-abcd123",
            "xsk-ABCDEFGHIJKLMNOP",
            "Sk-abcdefghij",
            "sK-abcdefghij",
            "Bearersk-abc123",
            "v1sk_live_0123456789abcdef",
        ):
            with self.subTest(text=text):
                self.assertIn(
                    "***",
                    logging_setup.redact(text),
                    "粘连的短密钥未被掩（第八轮复核 A1-A21）",
                )
        # 而"长本体"的粘连形态必须掩（第七轮 B-1 的修复目标）
        strong = ("v1sk-live-0123456789abcdef", "xSK-ABCDEF123456", "prefix-rk-abcdef123456")
        for text in strong:
            with self.subTest(text=text):
                self.assertIn("***", logging_setup.redact(text), "粘连的长密钥未被掩")

    def test_all_vendor_prefixes_are_masked_when_glued(self):
        """**每一条**厂商前缀规则都不能有词边界（第八轮存活变异 R5/R6）。

        本轮把 ``\\b`` 从全部 9 条前缀规则上摘掉，但仓库用例只覆盖了
        ``sk-``（``v1sk-live-…``）与"有边界"的 ``prefix-xoxb-…``。于是把 ``\\b``
        加回 ``ghp_``/``pypi-`` 时**全量测试仍然全绿**——而"少写一个 ``/`` 把 Key
        粘在路径后面"恰恰是最常见的粘贴事故，加回 ``\\b`` 就会整段泄漏。
        这里逐一钉住 9 条规则的**粘连**形态。
        """
        for text in (
            "v1ghp_abcdefghij1234",
            "v1gho_abcdefghij1234",
            "v1ghs_abcdefghij1234",
            "v1ghu_abcdefghij1234",
            "v1ghr_abcdefghij1234",
            "v1xoxb-1234567890-abcdef",
            "v1xoxp-1234567890-abcdef",
            "v1AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ123456",
            "xAKIAIOSFODNN7EXAMPLE",
            "v1glpat-abcdefghij1234",
            "v1hf_abcdefghij1234",
            "v1npm_abcdefghij1234",
            "xpypi-abcdefghij1234",
        ):
            with self.subTest(text=text):
                self.assertIn(
                    "***",
                    logging_setup.redact(text),
                    "粘连的厂商前缀令牌未被掩（第八轮存活变异 R5/R6）",
                )

    def test_api_error_text_is_redacted_at_the_source(self):
        """``_post_with_retry`` 必须对**原始异常文本**做一次 ``redact``（R10）。

        为什么单列一条：``_sanitize_api_base`` 只剥 scheme/userinfo/路径，**不剥 netloc**，
        所以 ``https://1sk-live-0123456789abcdef.example/v1`` 这种"Key 粘进主机名"的
        写法会把完整 Key 放进 ``requests`` 的异常消息里；而那条消息会写进日志与 GUI。
        唯一挡住它的是 ``detail = redact(str(last_exc))`` 这一行——删掉它时全量测试
        仍然全绿（第八轮存活变异 R10），因此必须有用例直接断言。
        """
        import requests

        from ai_network_suite import nlp_parser

        secret = "sk-live-0123456789abcdef"
        echoed = f"Invalid URL 'https://1{secret}.example/v1': No host supplied"

        def _raise(*_args, **_kwargs):
            raise requests.exceptions.ConnectionError(echoed)

        cfg = {"api_base": "https://h/v1", "api_key": secret, "model": "m"}
        with (
            mock.patch.object(nlp_parser.requests, "post", side_effect=_raise),
            self.assertRaises(RuntimeError) as ctx,
        ):
            nlp_parser._chat([{"role": "user", "content": "hi"}], cfg, 5)
        message = str(ctx.exception)
        self.assertNotIn(secret, message, "原始异常文本未经 redact 就进了错误消息")
        self.assertIn("***", message)

    def test_url_encoded_and_fullwidth_sk_forms_are_masked(self):
        """``%2D`` 分隔与全角前缀也要认（第八轮复核 A22/A23）。

        这两类都是"同一把 Key 的另一种写法"：URL 编码出现在被回显的地址里，
        全角出现在中文输入法下粘贴的文本里。只认 ASCII 的 ``-`` 会整段放过。
        """
        for text in (
            "sk%2Dlive%2D0123456789abcdef",
            "https://h/v1sk%2Dlive%2D0123456789abcdef",
            "SK%2DABCDEF123456",
            "ｓｋ-live-0123456789abcdef",
            "ｒｋ-abcdef123456",
        ):
            with self.subTest(text=text):
                self.assertIn("***", logging_setup.redact(text), "非 ASCII 分隔/前缀形态未掩")

    def test_control_characters_between_prefix_and_body_are_masked(self):
        """前缀与本体之间夹 NUL/控制字符时也要掩（第八轮复核 A22）。

        ``urlsplit``/``http.client`` 会把制表符、NUL 这类字符从首部里吃掉或当分隔，
        于是 Key 在**异常回显**里可能以 ``sk-\\x001234…`` 的面貌出现；只认紧邻
        字符的规则会放过它。
        """
        for text in ("sk-\x000123456789abcdef", "sk-\x0b0123456789abcdef"):
            with self.subTest(text=repr(text)):
                self.assertIn("***", logging_setup.redact(text), "控制字符分隔的密钥未掩")

    def test_realistic_device_names_with_sk_prefix_are_not_masked(self):
        """本项目自己生成的设备名不能被误掩（第八轮复核 F-1 误伤清单）。

        ``SK-DISTRIBUTION-ACCESS-SWITCH-01`` 是真实会出现在配置与界面里的名字：
        本体 29 字符、4 个分段、最长分段 12、只有最后一段带数字。早期判据落在
        "本体总长 ≥24"，于是整个名字被掩成 ``***``，而 GUI 输出区过 ``redact``、
        导出的 ``.txt`` 不过——**界面显示与导出文件不一致**（第八轮 F-1）。
        判据改成"按分段 + 每段 ≤24"之后，长分段名（``SK-INFRASTRUCTURE-SW-01``）
        也不该被误掩。
        """
        for text in (
            "SK-DISTRIBUTION-ACCESS-SWITCH-01",
            "SK-Distribution-Access-Switch-01",
            "hostname SK-ACCESS-SW-01",
            "hostname SK-Distribution-Switch-Floor1",
            "hostname SK-CORE-SWITCH-FLOOR2-ACCESS-01",
            "hostname SK-INFRASTRUCTURE-SW-01",
            "hostname SK-ADMINISTRATION-ACCESS-01",
            " description Uplink-to-SK-Distribution-Switch-01",
            "sk-core-sw1",
            "sk-switch1",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    logging_setup.redact(text),
                    text,
                    "设备名被误掩（第八轮复核 F-1 误伤清单）",
                )
        # 对照：单段的十六进制样式令牌仍必须掩（它没有"词 + 编号"的设备名结构）
        for text in ("SK-ABCDEF123456", "hostname SK-ABCDEF123456", "SK-DEADBEEF1234"):
            with self.subTest(text=text):
                self.assertIn("***", logging_setup.redact(text), "十六进制样式令牌未被掩")

    def test_prefix_judgement_helpers_pin_the_boundary(self):
        """直接钉住两个判据函数的真值表（第八轮 F-1/R3/R4 的根因就在这两行）。

        为什么直接调私有函数：``redact()`` 只能覆盖"经正则匹配到"的形态，而
        :func:`_is_hostname_shaped` 的"分段过长/非词形段"分支与
        :func:`_is_secret_shaped` 的全小写分支会被外层条件遮住。第八轮复核者
        正是靠"改这两行、全量测试仍全绿"证明它们**零防线**。
        """
        hostname_cases = {
            "": False,  # 空本体（正则匹配不到，但函数自身要成立）
            "01": False,  # 纯数字单段不是设备名
            "sw1": True,  # 词 + 至多两位编号
            "switch1": True,
            "SW01": True,
            "ABCDEF123456": False,  # 6 位编号 → 更像十六进制令牌
            "a" * 25: False,  # 单段超长
            "core-sw1": True,
            "DISTRIBUTION-ACCESS-SWITCH-01": True,
            "INFRASTRUCTURE-SW-01": True,  # 分段 14 字符（F-1 修复点）
            "ADMINISTRATION-ACCESS-01": True,
            "aaaa-bbbb": False,  # 多段但无数字
            "live-0123456789abcdef": False,  # 分段非"词"形态
            "ethernet0/1": False,  # 含结构字符
            "DISTRIBUTION-ACCESS-SWITCH-01-X": True,  # 末段是字母
            "x" * 25 + "-01": False,  # 有分段超过 24
        }
        for body, expected in hostname_cases.items():
            with self.subTest(body=body):
                self.assertIs(
                    logging_setup._is_hostname_shaped(body),
                    expected,
                    f"_is_hostname_shaped({body!r}) 判据被改动了",
                )
        secret_cases = {
            "abc12345": True,  # ≥8 且含数字
            "0123456789abcdef": True,
            "ABCDEFGHIJKLMNOP": True,  # ≥13 且非全小写字母
            "abcdefghijklmno": False,  # ≥13 但全小写字母（与英文单词不可区分）
            "live-0123456789abcdef": True,
            "runner": False,
            "abc123": False,  # 6 字符太短
            "": False,
        }
        for body, expected in secret_cases.items():
            with self.subTest(body=body):
                self.assertIs(
                    logging_setup._is_secret_shaped(body),
                    expected,
                    f"_is_secret_shaped({body!r}) 判据被改动了",
                )
        # 粘连形态的"含数字即掩"还有一个最短长度门槛：
        # `xsk-switch12`（8）掩，而 `xsk-sw12`（4）不掩——后者更像被截断的名字。
        self.assertIn("***", logging_setup.redact("xsk-switch12"))
        self.assertEqual(logging_setup.redact("xsk-sw12"), "xsk-sw12")

    def test_rejects_keys_that_would_raise_unicode_encode_error(self):
        """控制字符/空白/非 latin-1 的 Key 必须**提前**拦下（第三轮复核 A2）。

        ``requests`` 对这些 Key 会抛 ``UnicodeEncodeError``——它不是
        ``RequestException``，会逃出 :func:`nlp_parser._post_with_retry` 的收敛，
        用户看到的是英文 codec 裸异常；而 ``\\x1c`` 这类控制字符会被 urllib3
        原样发到线上（它只校验首部空白与 CR/LF）。
        """
        from ai_network_suite import nlp_parser

        for bad in ("sk-a\u2028b", "sk-a\u3000b", "sk-a\x1cb", "sk-a b", "sk-a\x85b", "密钥"):
            with self.subTest(key=repr(bad)), self.assertRaises(RuntimeError):
                nlp_parser._validate_api_key(bad)
        self.assertEqual(nlp_parser._validate_api_key("sk-ok-123"), "sk-ok-123")

    def test_api_base_credential_never_reaches_the_error_text(self):
        """``api_base`` 里的凭据必须在拼 URL 前剥离（第三轮复核 A1）。

        真实通道：``nlp_parser._chat`` 用用户可编辑的 ``api_base`` 拼地址，
        URL 不可解析时 ``requests`` 会把**原始串**回显进异常，而该异常会进
        GUI 输出框、CLI stdout 与日志文件。

        这里用 ``requests.post`` 的桩模拟"回显 URL"这一真实行为（而不是真的去
        连网——那会走 4 次退避重试、让单个用例跑几十秒）。
        """
        import requests

        from ai_network_suite import nlp_parser

        def _echo_url(url, **_kwargs):
            raise requests.exceptions.InvalidURL(f"Invalid URL {url!r}: No host supplied")

        leaked = "SUPERSECRETKEYMATERIAL9876"
        for bad_base in (
            f"api_key=sk-AAAA {leaked}",
            f"https://host/v1?api_key=sk-AAAA-{leaked}",
            f"https://user:{leaked}@host/v1",
        ):
            with self.subTest(api_base=bad_base):
                cfg = {"api_base": bad_base, "api_key": "sk-ok", "model": "m"}
                with (
                    mock.patch.object(nlp_parser.requests, "post", side_effect=_echo_url),
                    self.assertRaises(RuntimeError) as ctx,
                ):
                    nlp_parser._chat([{"role": "user", "content": "hi"}], cfg, 5)
                message = str(ctx.exception)
                self.assertNotIn(leaked, message, "凭据被回显进了错误文本")
                self.assertNotIn("sk-AAAA", message)
                # 无论走哪个分支，错误文本都必须经得起"直接给用户看"
                self.assertEqual(message, logging_setup.redact(message))

    def test_path_and_glued_credentials_are_stripped_before_the_request(self):
        """**路径里的凭据**与**粘连形态**也要被剥掉（第七轮验收 B-1/B-2）。

        为什么单列一条：`_CREDENTIAL_PAIR_RE.sub("", parsed.path)` 这行原先没有任何
        用例——删掉它时全套测试仍然全绿（存活变异 X2）。而它挡的恰恰是最自然的
        误操作：把 Key 接在地址后面少写一个 `/`（`https://host/v1sk-live-0123…`）。
        这里断言"真正发出的 URL 里不含秘密"，因此不依赖出口是否脱敏。
        """
        import requests

        from ai_network_suite import nlp_parser

        secret = "sk-live-0123456789abcdef"
        # 短值也要覆盖：它不像密钥，只能靠"键名=值"这条规则删掉，
        # 否则 `api_key=abc123` 会原样留在 URL 里（存活变异 X2）。
        short = "abc123"
        seen_urls: list[str] = []

        def _capture(url, **_kwargs):
            seen_urls.append(url)
            raise requests.exceptions.InvalidURL("stop here")

        for bad_base, forbidden in (
            (f"https://host/v1{secret}", secret),  # 粘连：少写一个 /
            (f"https://host/{secret}/v1", secret),  # 秘密独占一段
            (f"https://host/api_key={secret}/v1", secret),  # 键名=值 形态
            (f"https://host/api_key={short}/v1", short),  # 键名=短值（不像密钥）
            (f"https://host/token={short}/v1", short),  # 另一种键名
            (f"https://host/v1?token={secret}", secret),  # 查询串
            (f"https://user:{secret}@host/v1", secret),  # userinfo
        ):
            seen_urls.clear()
            cfg = {"api_base": bad_base, "api_key": "sk-ok", "model": "m"}
            with (
                self.subTest(api_base=bad_base),
                mock.patch.object(nlp_parser.requests, "post", side_effect=_capture),
                self.assertRaises(RuntimeError),
            ):
                nlp_parser._chat([{"role": "user", "content": "hi"}], cfg, 5)
            self.assertEqual(len(seen_urls), 1, "应发出一次请求（非重试型错误）")
            self.assertNotIn(forbidden, seen_urls[0], f"发出的 URL 里含凭据: {seen_urls[0]}")

    def test_ordinary_paths_that_merely_look_like_key_names_survive(self):
        """路径里**只是含键名词根**的普通地址不能被吃掉（第八轮复核 C7/C8）。

        ``/tokenizer/v1``、``/password-reset/v1`` 这类地址里含 ``token``/``password``，
        判据若写成"键名子串命中即删"，路径会被截成 ``/v1`` —— 请求打到错误的路由上，
        且这种 bug 在本地自建 LLM 服务（Ollama/vLLM/LM Studio）上极难察觉。
        """
        from ai_network_suite import nlp_parser

        for base in (
            "https://host/tokenizer/v1",
            "https://host/password-reset/v1",
            "https://host/keys/v1",
            "https://host/apikey-notes/v1",
        ):
            with self.subTest(api_base=base):
                self.assertEqual(nlp_parser._sanitize_api_base(base), base, "普通路径被误删")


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
