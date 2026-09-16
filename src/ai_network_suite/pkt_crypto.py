"""``.pkt`` 加解密桥：把 vendored Unpacket 的调用语义收敛到一处。

原实现中 ``topology_builder`` 与 ``topology_reader`` **各自**维护了一份
"注入 sys.path + import Decipher + 包一层 decrypt" 的代码；本模块是唯一实现，
同时对外提供**打包无关**的字节级 API，调用方无需关心 vendor 细节。

格式约束（CON-01，不可破坏）
----------------------------
仅支持 Cisco Packet Tracer **8.2.0.0162** 内部格式的重加密。
其他版本（如供应商样例的 8.2.1 内部格式）不可用——这是格式层的硬约束，
不是本模块可以规避的问题。
"""

from __future__ import annotations

import os
import struct
import zlib

from ._vendor import load_crypto, load_crypto_parts

__all__ = ["MAX_PKT_FILE_BYTES", "check_pkt_file_size", "decrypt_pkt_bytes", "encrypt_xml_bytes"]

#: 单个 ``.pkt`` 输入文件的大小上限（字节）。
#:
#: 为什么所有读 ``.pkt`` 的入口都必须先过这一关：解密是**纯 Python** 实现，
#: 实测吞吐约 176 KB/s，64 MB 要跑约 6 分钟、1 GB 约 100 分钟，且整文件先读进内存。
#: 第三轮复核 A3 发现该上限原先只在 ``topology_reader`` 生效，
#: ``topology_builder.verify_pkt`` 与 ``export_device_templates``
#: （``collect_templates.py`` 的 CLI 可达）对同一个 64 MB+1 文件 40 s 仍在跑。
MAX_PKT_FILE_BYTES = 64 * 1024 * 1024


def check_pkt_file_size(path: str | os.PathLike[str]) -> None:
    """拒绝过大的 ``.pkt`` 输入；供**所有**读 ``.pkt`` 的入口统一调用。

    Raises:
        ValueError: 文件超过 :data:`MAX_PKT_FILE_BYTES`。取不到大小（文件不存在等）
            时不在这里报错——让后续真实读取给出更准确的错误。
    """
    try:
        size = os.path.getsize(path)
    except OSError:
        return
    if size > MAX_PKT_FILE_BYTES:
        raise ValueError(
            f"拓扑文件过大（{size / 1024 / 1024:.1f} MB，上限 "
            f"{MAX_PKT_FILE_BYTES // 1024 // 1024} MB）：已拒绝读取，"
            "以免解密时耗尽内存或长时间占用 CPU。请确认文件来自可信来源且未损坏。"
        )


#: 解密后 XML 的体积上限（字节）。
#: ``.pkt`` 是"压缩 + 加密"容器：很小的密文也能膨胀出巨大的明文
#: （对抗式复核 A3 实测：130 KB → 128 MB，放大 1000 倍）。上限按正常 8.2 骨架
#: 解压后仅数十 KB 到数 MB 的量级留足余量。
_MAX_DECOMPRESSED_BYTES = 128 * 1024 * 1024

#: vendored 格式常量（与 ``Decipher/pt_crypto.py`` 一致：Twofish 密钥与 EAX nonce）
_KEY = bytes([137]) * 16
_IV = bytes([16]) * 16


def _decrypt_checked(pkt: bytes) -> bytes:
    """等价于 vendored ``decrypt_pkt``，但在**解压前**校验声明的长度。

    为什么要在本项目里重排这几步（而不是直接调 vendored 函数）：vendored 的
    ``uncompress_qt`` 会先 ``zlib.decompress`` **全量解压**再用头部长度切片，
    因此无法在解压前拦住解压炸弹。而 vendored 文件必须保持与上游字节一致
    （许可与审计要求，见 THIRD-PARTY-NOTICES §1.1），所以只能把同样的步骤
    受控地包一层：deobf → Twofish-EAX 解密 → deobf → **校验头部长度的解压**。

    正确性由 ``tests/test_security.py::test_controlled_decrypt_matches_vendored``
    锁定：与 vendored 输出逐字节一致（否则该测试会失败）。

    内存边界（说清楚，避免声明与事实不符——第三轮复核 A12）：有界解压只约束
    **解压输出**不超过头部声明的 ``declared`` 字节；进程峰值还要加上输入密文本身
    与解压器内部缓冲，实测 130 KB 密文解出 128 MB 时 ``tracemalloc`` 峰值约
    256 MB（≈2×declared）。因此上限的作用是"拒绝炸弹、把内存限制在同一量级"，
    而不是"把峰值压到 declared 以内"。
    """
    deobf_stage1, deobf_stage2, _uncompress_qt, eax_cls, twofish_cls = load_crypto_parts()
    if len(pkt) <= 16:
        raise ValueError("拓扑文件损坏：长度不足以包含校验标签（EAX tag）")
    stage1 = deobf_stage1(pkt)
    eax = eax_cls(twofish_cls(_KEY).encrypt)
    decrypted = eax.decrypt(nonce=_IV, ciphertext=stage1[:-16], tag=stage1[-16:])
    blob = deobf_stage2(decrypted)
    if len(blob) < 4:
        raise ValueError("拓扑文件损坏：缺少 qCompress 头部长度字段")
    declared = struct.unpack(">I", blob[:4])[0]
    if declared > _MAX_DECOMPRESSED_BYTES:
        raise ValueError(
            f"拓扑文件声明的解压体积异常（{declared / 1024 / 1024:.1f} MB，上限 "
            f"{_MAX_DECOMPRESSED_BYTES // 1024 // 1024} MB）：已拒绝解压，"
            "以免耗尽内存。请确认文件未损坏、且来自可信来源。"
        )
    # 有界解压：max_length 与头部声明长度一致，等价于"先全解压再切片"的结果，
    # 但解压**输出**被限制在 declared 字节以内（峰值见上面的说明）。
    # ``declared == 0`` 时不能传 max_length=0——那会让 zlib 一个字节都不消费、
    # ``eof`` 永远为 False，于是**空载荷**（``encrypt_xml_bytes(b"")`` 的产物）
    # 会被误判成"流未正常结束"（第五轮复核 B9）。空流没有放大风险，直接全量解压。
    decompressor = zlib.decompressobj()
    try:
        if declared:
            out = decompressor.decompress(blob[4:], declared)
        else:
            out = decompressor.decompress(blob[4:])
    except zlib.error as exc:
        raise ValueError(f"拓扑文件损坏：解压失败（{exc}）") from exc
    # 截断/空流检查（第三轮复核 A13）：``max_length`` 用尽而流未结束时，zlib 会
    # **静默返回部分数据**，而 vendored 路径对同样的输入抛 ``Error -5``。
    # 不检查就等于"损坏文件被当成合法拓扑"，且与"与 vendored 逐字节一致"的声明矛盾。
    if not decompressor.eof:
        raise ValueError(
            "拓扑文件损坏：压缩流未正常结束（数据被截断或长度声明不实）。已拒绝返回不完整内容。"
        )
    if decompressor.unconsumed_tail:
        raise ValueError("拓扑文件损坏：解压后仍有未消费的数据（容器结构异常）。")
    if len(out) != declared:
        raise ValueError(
            f"拓扑文件损坏：实际解出 {len(out)} 字节，与头部声明的 {declared} 字节不符。"
        )
    return out


def decrypt_pkt_bytes(data: bytes) -> str:
    """解密 ``.pkt`` 字节为 XML 文本。

    Args:
        data: ``.pkt`` 文件原始字节。

    Returns:
        XML 文本（无法按 UTF-8 解码的字节以替换字符呈现，保证不抛异常）。

    Raises:
        ValueError: 文件结构损坏，或解压体积超过
            :data:`_MAX_DECOMPRESSED_BYTES`（解压炸弹防护）。
        Exception: 底层 vendored 加密库在格式不匹配/鉴权失败时抛出的异常
            （不吞掉，以便调用方给出"版本不支持"的可诊断提示）。
    """
    raw = _decrypt_checked(data)
    return raw.decode("utf-8", errors="replace")


def encrypt_xml_bytes(xml_bytes: bytes) -> bytes:
    """把 XML 字节加密为 ``.pkt`` 字节（与 :func:`decrypt_pkt_bytes` 互逆）。

    加密管线与 Packet Tracer 保持一致：
    ``qCompress`` → Stage-2 混淆 → Twofish-EAX 加密 → Stage-1 混淆。
    """
    _, compress_qt, obf_stage2, encrypt_pkt, obf_stage1 = load_crypto()
    return obf_stage1(encrypt_pkt(obf_stage2(compress_qt(xml_bytes))))
