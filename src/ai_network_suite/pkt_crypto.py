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

from ._vendor import load_crypto

__all__ = ["decrypt_pkt_bytes", "encrypt_xml_bytes"]


def decrypt_pkt_bytes(data: bytes) -> str:
    """解密 ``.pkt`` 字节为 XML 文本。

    Args:
        data: ``.pkt`` 文件原始字节。

    Returns:
        XML 文本（无法按 UTF-8 解码的字节以替换字符呈现，保证不抛异常）。

    Raises:
        Exception: 底层 vendored 解密库在格式不匹配时抛出的异常（不吞掉，
            以便调用方给出"版本不支持"的可诊断提示）。
    """
    decrypt_pkt, *_ = load_crypto()
    return decrypt_pkt(data).decode("utf-8", errors="replace")


def encrypt_xml_bytes(xml_bytes: bytes) -> bytes:
    """把 XML 字节加密为 ``.pkt`` 字节（与 :func:`decrypt_pkt_bytes` 互逆）。

    加密管线与 Packet Tracer 保持一致：
    ``qCompress`` → Stage-2 混淆 → Twofish-EAX 加密 → Stage-1 混淆。
    """
    _, compress_qt, obf_stage2, encrypt_pkt, obf_stage1 = load_crypto()
    return obf_stage1(encrypt_pkt(obf_stage2(compress_qt(xml_bytes))))
