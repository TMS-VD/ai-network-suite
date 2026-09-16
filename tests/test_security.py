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

        **注意"独立出现"与"粘连"是两套判据**：``sk-proj-abcd1234``、``sk-test-abc123``
        这类**独立出现**且带厂商二级前缀（``proj-``/``test-``/``live-``/``ant-``…）的
        形态一律掩（见 :func:`logging_setup._looks_like_prefixed_secret` 的 ① 分支），
        它们与"粘连"侧的 ``xsk-abcdefghijkl`` 不是同一类。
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
            "risk- Administration",
            "risk- administration",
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

    def test_adversarial_device_names_and_key_shapes_round9(self):
        """第九轮复核给出的**验收集**：41 个形态两侧都要成立。

        第九轮用真实产品路径（``generate_cli()`` → ``_redact_out()``）穷举了 33 个
        合法设备名与 8 个真 Key 形态，第一版判据在两侧各错了 5 个和 2 个：
        ``SK-Core-Switch``（无编号的多段名）被掩、``sk-live-abcdef0123456789``
        （分段像词的密钥）被放过。这里把那份清单原样固化，避免同类判据再次漂移。
        """
        legal = (
            # 带数字/分段式
            "SK-Distribution-Access-Switch-01",
            "SK-INFRASTRUCTURE-SW-01",
            "SK-Core-SW1",
            "SK-DIST-ACC-SW-01",
            "SK-Access-Switch-Floor1",
            "SK-SW-01",
            "SK-SW01",
            "SK01",
            # 大小写混排
            "sk-core-sw1",
            "Sk-Core-SW2",
            "sK-CORE-SW01",
            "SK-CORE-sw01",
            # 下划线
            "SK_Floor1_SW01",
            "sk_floor1_sw01",
            "SK_DIST_ACCESS_SW_01",
            # 无 sk 前缀的常规名
            "core-sw1",
            "SW1",
            "Switch1",
            "R1",
            "PC1",
            "Floor1-SW01",
            # 中文
            "核心交换机-01",
            "交换机一号",
            "接入层交换机1",
            "SK-核心交换机-01",
            "sk-办公楼-接入交换机-1",
            # 无编号的 sk 前缀名（第九轮新增的误掩面）
            "SK-Core-Switch",
            "sk-access-switch",
            "SK-ACCESS-SWITCH",
            "SK-Core-Switch-Main",
            # 超长分段
            "SK-INTERNATIONALIZATION-SW-01",
            "SK-" + "A" * 24 + "-01",
            "SK-" + "A" * 25 + "-01",
            # 本项目会写的编号风格
            "SK-SW100",
            "SK-Floor1201",
            "SK-GW-2024",
            "SK-EC-01",
            "SK-TEST-01",
            "SK-PROJ-01",
            "SK-LIVE-01",
            # 大写前缀 + 单段纯字母（第十轮复核的误掩清单：这是项目设备名习惯，
            # 而真实厂商 Key 一律小写前缀）
            "SK-" + "A" * 25,
            "SK-" + "C" * 32,
            "SK-" + "C" * 33,
            "SK-DISTRIBUTION",
            "SK-CORE",
            "RK-CORE",
        )
        for name in legal:
            with self.subTest(legal=name):
                self.assertEqual(
                    logging_setup.redact(name), name, "合法设备名被误掩（第九轮验收集）"
                )
                # 界面输出区与"复制"按钮都过 `_redact_out`（= `logging_setup.redact`，
                # 见 tests/test_gui_app.py::test_config_text_is_not_corrupted_by_redaction
                # 走真实 generate_cli() 的端到端断言）
                self.assertEqual(
                    logging_setup.redact(f"hostname {name}"),
                    f"hostname {name}",
                    "hostname 行被改坏：界面显示与导出 .txt 会不一致",
                )
        secrets = (
            "SK-ABCDEF123456",
            "sk-live-0123456789abcdef",
            "sk-ABCDEFGHIJKLMNOPQRSTUVWX",
            "sk-ABCDEFGHIJKLMNOP",
            "sk-live-abcdef0123456789",
            "xsk-abc123",
            "sk-proj-abcdefg1234567",
            "sk_test_51H8xYzAbCdEfGhIjKlMnOpQr",
            # 厂商二级前缀 + 短本体（第九轮判据收紧后必须掩）
            "sk-proj-abcd1234",
            "sk-test-abc123",
            "sk-live-key123456",
            "sk-ant-api03-" + "A" * 95,
            # 第十轮 R10-5：厂商二级前缀表里每一条都要有"只靠它才被掩"的用例
            # （删掉对应分支时这些形态会回到"设备名"侧 → 真 Key 形态漏掩）
            "sk-svcacct-abcd1234",
            "sk-admin-abcd1234",
            "sk-ant-abcd1234",
            "sk-or-v1-abcd1234",
            "sk-live-abcd1234",
            "sk-test-abcd1234",
            # `%2D` 必须算连字符：`xsk%2Dabc123` 的字母数字分隔形态只有它才掩得住
            "xsk%2Dabc123",
            "xsk%2dabc123",
            # 对照：**小写**前缀 + 单段纯字母仍是密钥侧（只有大写前缀才是设备名）
            "sk-" + "A" * 25,
            "rk-" + "C" * 32,
            "Sk-abcdefghij",
            "sK-abcdefghij",
            # 第十轮复核者矩阵里的**逐字面量**（原先只覆盖了同类别，没覆盖这些写法）
            "SK-LIVE-abcdef0123456789",
            "Sk-Live-Abcdef0123456789",
            "sk-LIVE-abcdef0123456789",
            "rk-live-abcdef0123456789",
            "rk_live_0123456789abcdef",
            "sk_live_abcdef0123456789",
            "sk-proj-AbCdEf0123456789",
            "sk-abcdef012345",
            "sk-abcdef0123456",
            "sk-a123456",
            "sk-abc123456",
            "sk-abcdefghijkl123456",
            "sk%5Fabcdef0123456789",
            "sk%2Dabcdef0123456789",
            "ｓｋ＿abcdef0123456789",
        )
        for secret in secrets:
            with self.subTest(secret=secret[:40]):
                self.assertNotIn(
                    secret, logging_setup.redact(secret), "真 Key 形态被原样放行（第九轮验收集）"
                )
                self.assertIn("***", logging_setup.redact(secret))

    def test_unicode_dash_and_isolator_variants_are_masked(self):
        """**Unicode 破折号族**与**零宽字符**必须被当作分隔符（第九轮 F-2，安全项）。

        实测的真实场景：中文输入法/文字处理器的"自动更正"会把 ``-`` 换成 ``—``，
        于是 ``sk—0123456789abcdef`` 的 Key 在真实 ``main.py`` 上整段进了 stdout 与
        日志——分隔符只认 ASCII 时，``redact`` 对不上，``requests`` 又会把 ``—``
        百分号编码成 ``%E2%80%94``，两头都对不上。这里把整族分隔符与隔离字符逐一钉住。
        """
        dash_family = (
            "-",  # ASCII
            "\u2010",  # HYPHEN
            "\u2011",  # NON-BREAKING HYPHEN
            "\u2012",  # FIGURE DASH
            "\u2013",  # EN DASH
            "\u2014",  # EM DASH ← 自动更正常见
            "\u2015",  # HORIZONTAL BAR
            "\u2212",  # MINUS SIGN
            "\u2500",  # BOX DRAWINGS LIGHT HORIZONTAL
            "\u30fc",  # KATAKANA-HIRAGANA PROLONGED SOUND MARK
            "\ufe63",  # SMALL HYPHEN-MINUS
            "\uff0d",  # FULLWIDTH HYPHEN-MINUS
            "_",  # 下划线族（带长本体时同样要掩）
            "\uff3f",  # FULLWIDTH LOW LINE
        )
        for sep in dash_family:
            for template in (
                "sk{s}0123456789abcdef",
                "v1sk{s}0123456789abcdef",
                "rk{s}abcdef123456",
            ):
                text = template.format(s=sep)
                with self.subTest(sep=repr(sep), text=text):
                    self.assertIn(
                        "***", logging_setup.redact(text), "Unicode 分隔符形态未掩（第九轮 F-2）"
                    )
        # 前缀与本体之间夹零宽/格式字符（ZWSP/ZWNJ/ZWJ/LRM/RLM/U+180E/SHY/BOM）
        for gap in (
            "\u200b",
            "\u200c",
            "\u200d",
            "\u200e",
            "\u200f",
            "\u180e",
            "\u00ad",
            "\ufeff",
            "\x00",
            "\x1f",
            " ",
            "\t",
            "\n",
            "\u3000",
        ):
            text = f"sk-{gap}0123456789abcdef"
            with self.subTest(gap=repr(gap), text=text):
                self.assertIn("***", logging_setup.redact(text), "隔离字符形态未掩（第九轮 F-2）")
        # 隔离字符前面还有空白的情况也要覆盖（`sk- \u200b0123…`）
        self.assertIn("***", logging_setup.redact("sk- \u200b0123456789abcdef"))
        # **分隔符出现在本体内部**（第十轮复核 MISS）：本体类若不认破折号，匹配会在第一个
        # 破折号处截断成 `live`（太短）→ 整串漏掩
        for text in (
            "xsk\u2014live\u20140123456789abcdef",
            "v1sk\u2013live\u20130123456789abcdef",
            "sk\u2014live\u20140123456789abcdef",
            "xsk\u30fclive\u30fc0123456789abcdef",
        ):
            with self.subTest(text=text):
                self.assertIn("***", logging_setup.redact(text), "分隔符在本体内部时漏掩")
        # 分段切分用 `_SEGMENT_SPLIT_RE`（连字符族 + 下划线族）——第十一轮 N16 变异把
        # 它退回 ASCII 时会存活，因为粘连密钥即便不切分也仍像密钥；真正的差异在
        # **破折号形态的设备名**上：切分后是"多段设备名"→ 保留；不切分则整段不成词 → 被掩。
        for text in (
            "SK\u2014Core\u2014Switch",
            "sk\u2013access\u2013switch",
            "SK\u2015CORE\u2015SW1",
        ):
            with self.subTest(text=text):
                self.assertEqual(
                    logging_setup.redact(text), text, "破折号形态的设备名被误掩（N16 类）"
                )
        # 对照：破折号形态的英文复合词仍不能被误掩
        for text in (
            "risk\u2014assessment",
            "network\u2014attached",
            "risk\u2013 Assessment",
            "task\u2014runner started",
        ):
            with self.subTest(text=text):
                self.assertEqual(logging_setup.redact(text), text, "破折号版英文复合词被误掩")
        # 对照：下划线族**不含数字**的普通标识符仍不能被误掩
        for text in ("task_runner", "risk_assessment", "disk_usage", "ai_network_suite.main"):
            with self.subTest(identifier=text):
                self.assertEqual(logging_setup.redact(text), text, "普通标识符被误掩")

    def test_every_dash_punctuation_char_is_a_separator(self):
        """**全部** ``Pd``（Dash_Punctuation）码位都要被当作分隔符（第十一轮复核）。

        第九轮枚举了 11 个破折号，第十轮按类别一扫就找出 16 个漏的
        （U+058A/05BE/1400/1806/2E17/2E1A/2E3A/2E3B/2E40/301C/3030/30A0/FE31/FE32/FE58/10EAD），
        实测这些形态的完整 Key 会进 stdout 与日志。教训与 ``Cf`` 那次一样：
        **枚举必然漏，按类别取全才完备**。这里反过来扫 BMP+SMP 的每一个 ``Pd`` 码位，
        逐一断言"前缀 + 该字符 + 本体"仍被掩（粘连形态再验一遍）。
        """
        import unicodedata

        checked = 0
        for codepoint in range(0x110000):
            char = chr(codepoint)
            if unicodedata.category(char) != "Pd":
                continue
            checked += 1
            for template in (
                "sk{c}0123456789abcdef",
                "xsk{c}live{c}0123456789abcdef",
                "sk{c}abc{c}0123456789abcdef",
                "rk{c}abcdef123456",
            ):
                text = template.format(c=char)
                if "***" not in logging_setup.redact(text):
                    self.fail(f"U+{codepoint:04X}（Pd）未被当作分隔符：{text!r}")
        self.assertGreaterEqual(checked, 25, f"只扫到 {checked} 个 Pd 码位，枚举可能失效")
        # 形似连字符/减号但不在 Pd 的码位（来源类别见常量注释）同样要认
        for codepoint in (0x02D7, 0x2043, 0x2212, 0x2500, 0x2796, 0x30FC, 0xFF5E):
            with self.subTest(codepoint=f"U+{codepoint:04X}"):
                self.assertIn(
                    "***",
                    logging_setup.redact(
                        f"xsk{chr(codepoint)}live{chr(codepoint)}0123456789abcdef"
                    ),
                    f"U+{codepoint:04X} 未被当作分隔符",
                )
        # 对照：破折号/连字符形态的英文复合词与设备名仍不能被误掩
        for text in (
            "task_runner",
            "risk_assessment",
            "network-attached",
            "risk- Administration",
            "ai_network_suite.main",
            "SK-Core-Switch",
            "SK-CORE",
        ):
            with self.subTest(text=text):
                self.assertEqual(logging_setup.redact(text), text, "普通文本被误掩")

    def test_every_dash_like_symbol_is_a_separator(self):
        """按**规则**取全分隔符：类别 ∈ {Pd,Sm,So,Sk,Po,Pc} 且名称含
        DASH/MINUS/HYPHEN/SWUNG/TILDE/MACRON 的码位都必须是分隔符。

        前两轮分别按 ``Cf``、按 ``Pd`` 各找出一次"枚举必然漏"，因此这里改成
        **反向规则扫描**：用 ``unicodedata.name`` + ``category`` 现场列出所有形似
        破折号/减号的码位，逐一断言"前缀 + 该字符 + 本体"仍被掩。规则一旦扩表未跟上，
        这个用例会直接红。

        **方向性说明（第十二轮复核 R12-1）**：本用例只保证"**规则 ⊆ 实现**"
        （漏掩会红），抓不到"手工项混进规则表"（过量收录）——U+2500 就曾这么混进去，
        而它一旦被按注释机械重生成就会**静默**丢掉掩码。那一侧由
        ``logging_setup._DASH_LIKE_SYMBOL_RANGES`` 的 import 期断言
        （表 ⊆ 规则 ∪ 手工例外清单）与下面的表纯度自检共同把关。
        """
        import unicodedata

        roots = ("DASH", "MINUS", "HYPHEN", "SWUNG", "TILDE", "MACRON")
        categories = {"Pd", "Sm", "So", "Sk", "Po", "Pc"}

        # 表纯度自检：规则表里不许有"非规则派生"的码位（否则机械重生成会静默丢掩码）
        strays = sorted(
            set(logging_setup._dash_rule_table)
            - logging_setup._dash_rule_codepoints()
            - set(logging_setup._DASH_RULE_MANUAL_EXCEPTIONS)
        )
        self.assertEqual(
            strays,
            [],
            f"符号表里混进了非规则派生的码位 {[hex(cp) for cp in strays]}："
            "手工项必须放 _DASH_LOOKALIKES（或登记进 _DASH_RULE_MANUAL_EXCEPTIONS），"
            "否则按注释机械重生成这张表会静默丢掉它们的掩码",
        )

        checked = 0
        missing: list[str] = []
        for codepoint in range(0x110000):
            char = chr(codepoint)
            try:
                name = unicodedata.name(char)
            except ValueError:
                continue
            if unicodedata.category(char) not in categories:
                continue
            if not any(root in name for root in roots):
                continue
            checked += 1
            for template in ("sk{c}0123456789abcdef", "xsk{c}live{c}0123456789abcdef"):
                if "***" not in logging_setup.redact(template.format(c=char)):
                    missing.append(f"U+{codepoint:04X} {name}")
                    break
        self.assertGreaterEqual(checked, 100, f"只扫到 {checked} 个候选码位，规则可能失效")
        self.assertEqual(missing, [], f"以下形似分隔符的码位未被识别: {missing}")
        for text in ("task_runner", "risk_assessment", "network-attached", "SK-Core-Switch"):
            with self.subTest(text=text):
                self.assertEqual(logging_setup.redact(text), text, "普通文本被误掩")

    def test_every_unicode_format_char_is_a_gap(self):
        """**全部** ``Cf`` 码位都要被当作"前缀与本体之间的间隔"（第十轮 R10-2）。

        第九轮只枚举了 8 个常见零宽字符，复核者立刻找出没列全的（U+202E 右到左覆盖、
        U+2060 词连接符、U+061C 阿拉伯字母标记…），实测完整 Key 进了 stdout 与日志。
        枚举式判据必然漏，所以这里反过来**按 Unicode 类别穷举**：
        用 ``unicodedata.category`` 扫 BMP+SMP 的每一个 ``Cf`` 码位，逐一断言它夹在
        ``sk-`` 与本体之间时整串仍被掩。
        """
        import unicodedata

        checked = 0
        for codepoint in range(0x110000):
            char = chr(codepoint)
            if unicodedata.category(char) != "Cf":
                continue
            checked += 1
            text = f"sk-{char}0123456789abcdef"
            if "***" not in logging_setup.redact(text):
                self.fail(f"U+{codepoint:04X}（Cf）未被当作间隔符：{text!r}")
        self.assertGreater(checked, 100, f"只扫到 {checked} 个 Cf 码位，枚举可能失效")
        # 空白类（Zs/Zl/Zp）与 C1 控制字符同样要认
        for codepoint in (0x00A0, 0x1680, 0x2007, 0x2028, 0x2029, 0x3000, 0x0085, 0x009F):
            with self.subTest(codepoint=f"U+{codepoint:04X}"):
                self.assertIn(
                    "***",
                    logging_setup.redact(f"sk-{chr(codepoint)}0123456789abcdef"),
                    f"U+{codepoint:04X} 未被当作间隔符",
                )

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
            "sw1": True,  # 短词 + 1–4 位编号
            "switch1": True,
            "SW01": True,
            "SW100": True,  # 3 位编号仍是设备名
            "Floor1201": True,  # 4 位编号仍是设备名
            "ABCDEF123456": False,  # 6 位数字尾 → 更像十六进制令牌
            "DEADBEEF1234": False,  # 8 个字母 + 4 位数字 → 字母段过长
            "abcdef0123456789": False,  # 单段：字母 + 10 位数字尾
            "a" * 25: False,  # 单段纯字母（无编号）
            "core-sw1": True,
            "aaaa-bbbb": True,  # 多段词组合，**不要求带编号**（第九轮 F-1：SK-Core-Switch）
            "DISTRIBUTION-ACCESS-SWITCH-01": True,
            "Core-Switch": True,
            "ACCESS-SWITCH": True,
            "Core-Switch-Main": True,
            "INFRASTRUCTURE-SW-01": True,  # 分段 14 字符（第八轮 F-1 修复点）
            "INTERNATIONALIZATION-SW-01": True,  # 分段 20 字符（第九轮 F-1）
            "ADMINISTRATION-ACCESS-01": True,
            "A" * 25 + "-01": True,  # 25 ≤ 32，仍是设备名词（第九轮 F-1）
            "abcdefg1234567": False,  # 7 位数字尾 → 像密钥本体
            "live-abcdef0123456789": False,  # 分段"像词"但数字尾 10 位 → 密钥
            "live-0123456789abcdef": False,  # 分段非"词"形态
            "ethernet0/1": False,  # 含结构字符
            "DISTRIBUTION-ACCESS-SWITCH-01-X": True,  # 末段是字母
            "x" * 40: False,  # 单段 40 字母、无编号 → 不是设备名
            "x" * 40 + "-01": False,  # 分段超过 32 → 更像长本体
            # 第九/十轮（R10-7）边界：分段上限**恰好**是 32
            "x" * 32 + "-01": True,
            "x" * 33 + "-01": False,
            # R10-7：字母 + 数字尾的门槛**恰好**是 6 位
            "core-abcdef12345": True,  # 5 位数字尾 → 仍是设备名
            "core-abcdef123456": False,  # 6 位数字尾 → 判为密钥本体
            # 第九轮 Q-8（N04）边界：单段 = "≤6 字母 + 1–4 位编号"
            "ABCDE1234": True,  # 5 字母 + 4 位编号 → 设备名
            "ABCDE12345": False,  # 5 位编号 → 超出
            "ABCDEF1": True,  # 6 字母 + 1 位编号 → 设备名
            "ABCDEFG1": False,  # 7 字母 → 超出
            "abcdefghijklmno1": False,  # 15 字母 + 1 位编号 → 令牌形态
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
            # 第九轮 Q-8（N07）边界：非全小写的"长分段"门槛恰好是 13
            "ABCDEFGHIJKL": False,  # 12 个字母 → 未达门槛
            "ABCDEFGHIJKLM": True,  # 13 个字母 → 达门槛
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

    def test_separated_and_tail_thresholds_are_pinned(self):
        """钉住"分离形态"与"尾巴形态"的阈值边界（第九轮 Q-8：N14/N19 零防线）。

        * N14：``_looks_like_secret_tail`` 的 ``len(tail) >= 20`` 分支——``***`` 后面
          跟一个**不含数字、非全大写**的 ≥20 字符长串时一并掩掉；
        * N19：``_SECRETISH_SEGMENT_RE`` 的"无前缀高熵分段"门槛 ``\\d[A-Za-z0-9_\\-]{19,}``
          ——20 字符（含数字）的分段整段删除，19 字符的保留；
        * 顺带钉住第九轮 F-2 残留：``risk- Administration``（Title 式单词）不再被掩。
        """
        from ai_network_suite import nlp_parser

        # N14：≥20 字符的长尾巴被掩——用**不含其它掩码来源**的输入，避免空断言
        # （第十轮 R10-6 指出 `api_key=SECRET …` 里的 `***` 来自赋值规则，断言恒真）
        self.assertEqual(
            logging_setup.redact("*** abcdefghijklmnopqrst"),
            "*** ***",
            "≥20 字符的长尾巴应被一并掩掉（N14 的真判据）",
        )
        self.assertEqual(
            logging_setup.redact("*** authentication"),
            "*** authentication",
            "普通英文单词的尾巴不应被掩",
        )
        # N19：路径分段 "含数字且总长 ≥20" 整段删除；19 字符的保留
        self.assertEqual(
            nlp_parser._sanitize_api_base("https://host/1abcdefghijklmnopqrs/v1"),
            "https://host/v1",
            "无前缀高熵分段（≥20 字符、含数字）应被整段删除",
        )
        self.assertEqual(
            nlp_parser._sanitize_api_base("https://host/1abcdefghijklmnopqr/v1"),
            "https://host/1abcdefghijklmnopqr/v1",
            "19 字符的分段属于边界内，应保留",
        )
        # N19 的"数字位置"边界：数字在最后 19 个字符里 → 不算高熵（与旧正则支路等价）
        self.assertTrue(nlp_parser._is_high_entropy_segment("1" + "a" * 19))
        self.assertFalse(nlp_parser._is_high_entropy_segment("a" * 19 + "1"))
        # 第十一轮复核的自写变异打出了三个存活项，这三条把它们钉死：
        #   长度门槛 20 → 19
        self.assertFalse(nlp_parser._is_high_entropy_segment("1" + "a" * 18))
        #   "数字位置窗口" 再放宽一个字符（`length - 20 + 1` → `+2`）
        self.assertFalse(nlp_parser._is_high_entropy_segment("a1" + "a" * 18))
        #   字符集检查恒真（含非法字符的分段不该算高熵）
        self.assertFalse(nlp_parser._is_high_entropy_segment("1" + "a" * 18 + "!"))
        # 第十一轮 R11-1：旧正则是**无锚 search**，只要求"存在一段 ≥20 的允许字符游程"，
        # 不要求整段都在字符集内——夹了 `.` 之类的段也要命中（否则是相对旧版的回归）
        self.assertTrue(nlp_parser._is_high_entropy_segment("v1.0123456789abcdef0123"))
        self.assertFalse(nlp_parser._is_high_entropy_segment("v1.0123456789abcdef"))
        # 第十一轮 R11-2(b)：**百分号编码的 Unicode 分隔符**（requests 的产物）也要认
        for text in (
            "sk%E2%80%940123456789abcdef",
            "xsk%E2%80%94abc123",
            "xsk%E2%80%94live%E2%80%940123456789abcdef",
            "sk%E2%80%930123456789abcdef",
            "sk%E3%80%9C0123456789abcdef",
        ):
            with self.subTest(text=text):
                self.assertIn("***", logging_setup.redact(text), "编码分隔符形态未掩（R11-2b）")
        self.assertEqual(
            logging_setup.redact("network%E2%80%94attached"),
            "network%E2%80%94attached",
            "编码形态的英文复合词被误掩",
        )
        for base in (
            "https://h/v1sk%E2%80%940123456789abcdef/v1",
            "https://h/sk%E2%80%94live%E2%80%940123456789abcdef/v1",
        ):
            with self.subTest(api_base=base):
                self.assertNotIn(
                    "0123456789abcdef",
                    nlp_parser._sanitize_api_base(base),
                    "路径里的编码密钥未被剥",
                )
        # 第十轮 R10-4：纯字母长分段必须**线性**处理（旧正则会二次回溯，16k ≈ 3.9 s）
        import time

        started = time.perf_counter()
        nlp_parser._sanitize_api_base("https://host/" + "a" * 20000 + "/v1")
        elapsed = time.perf_counter() - started
        self.assertLess(elapsed, 0.5, f"长分段处理耗时 {elapsed:.2f}s，疑似回溯爆炸（R10-4）")
        # 第九轮 F-2 残留：Title 式英文单词（首字母大写）不再被掩
        for text in ("risk- Administration", "risk- administration", "Host- Administration"):
            with self.subTest(text=text):
                self.assertEqual(logging_setup.redact(text), text, "Title 式英文单词被误掩")
        # 但真正像密钥的长串（全大写/混合大小写）仍要掩
        for text in ("sk- ABCDEFGHIJKLMNOPQRSTUV", "sk-AbCdEfGhIjKlMnOpQrSt"):
            with self.subTest(text=text):
                self.assertIn("***", logging_setup.redact(text), "像密钥的长串未被掩")

    def test_netloc_glued_secret_masking_is_pinned(self):
        """**主机名里的**粘连密钥，挡住靠的是出口 ``redact``——两侧都要钉住。

        为什么单列一条：``_sanitize_api_base`` 只剥 scheme/userinfo/路径，**不剥
        netloc**（第八轮复核 R10 的第一手证据：``https://1sk-live-…example/v1``
        原样发出去），所以"Key 粘进主机名"这条路上唯一的一层是
        ``_post_with_retry`` 里的 ``redact(str(last_exc))``。

        实测（本轮）：真实形态的 Key（含数字 / 下划线 / 全大写长分段）在出口**被掩**；
        只有"连字符 + **纯小写字母**、无数字"这种非真实 Key 形态**不被掩**——它与英文
        复合词同形（见 ``test_short_glued_forms_are_a_documented_boundary``）。
        这里把两侧都写成断言：**真 Key 漏了必须红**；边界形态的行为一旦被翻转，
        也必须显式改这里（而不是悄悄变成"以为兜住了"）。
        """
        import requests

        from ai_network_suite import nlp_parser

        def _probe(secret: str) -> tuple[str, str]:
            api_base = f"https://1x{secret}.example.invalid/v1"
            seen: list[str] = []

            def _echo(url, *_a, **_k):
                seen.append(url)
                # InvalidURL 是**非重试型**错误（_PERMANENT_TRANSPORT 之外的收敛分支），
                # 因此单个用例只发一次请求、不会为退避等待 7 秒。
                raise requests.exceptions.InvalidURL(f"Invalid URL {url!r}: No host supplied")

            cfg = {"api_base": api_base, "api_key": "sk-ok", "model": "m"}
            with (
                mock.patch.object(nlp_parser.requests, "post", side_effect=_echo),
                self.assertRaises(RuntimeError) as ctx,
            ):
                nlp_parser._chat([{"role": "user", "content": "hi"}], cfg, 3)
            self.assertEqual(len(seen), 1, "应发出一次请求（非重试型错误）")
            return seen[0], str(ctx.exception)

        # ① 真实形态：发出的 URL 里有完整 Key（L1 不管 netloc），但错误文本被出口掩掉
        for secret in (
            "sk-live-0123456789abcdef",
            "sk-live-abcdef0123456789",  # 第九轮 Q-1 的回归形态（字母在前）
            "sk-proj-abcdefg1234567",
            "sk-abc123",
            "sk_live_0123456789abcdef",
            "sk-ABCDEFGHIJKLMNOP",
            "xsk-live-0123456789abcdef",
            "sk-ant-api03-" + "A" * 40,
            "sk_test_51H8xYzAbCdEfGhIjKlMnOpQr",
        ):
            with self.subTest(secret=secret):
                url, message = _probe(secret)
                self.assertIn(secret, url, "前置条件变了：这些形态本应原样发出去")
                self.assertNotIn(secret, message, "主机名里的真 Key 没有被出口掩掉")
                self.assertIn("***", message)
                # 出口文本必须幂等（GUI/日志会再过一次 redact）
                self.assertEqual(message, logging_setup.redact(message))

        # ② 边界形态（连字符 + 全小写纯字母、无数字）：当前**不掩**，属文档化残留
        for secret in ("sk-abcdefghijkl", "sk-abcdefghijklmno"):
            with self.subTest(secret=secret, boundary=True):
                _url, message = _probe(secret)
                self.assertIn(
                    secret,
                    message,
                    "边界形态的行为被翻转为『掩』了——请同步更新 redact() 的边界说明"
                    "与 docs/02 §0.7 的残留窗口表",
                )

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
