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

import struct
import zlib

from ._vendor import load_crypto, load_crypto_parts

__all__ = ["decrypt_pkt_bytes", "encrypt_xml_bytes"]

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
    # 但内存占用被限制在 declared 字节以内。
    decompressor = zlib.decompressobj()
    try:
        out = decompressor.decompress(blob[4:], declared) if declared else b""
    except zlib.error as exc:
        raise ValueError(f"拓扑文件损坏：解压失败（{exc}）") from exc
    return out[:declared]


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
