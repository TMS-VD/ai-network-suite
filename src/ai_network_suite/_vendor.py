"""Vendored 第三方代码的导入桥（``tools/unpacket/``）。

立场（有意为之的取舍）
----------------------
``tools/unpacket/`` 是 Unpacket 上游的**未经修改**副本（MIT，© 2026 Punkcake21）。
本项目刻意不改动其源码，理由是：

1. 保持与上游字节一致，便于许可与署名审计（见 ``THIRD-PARTY-NOTICES.md`` §1.1）；
2. ``Decipher/twofish.py`` 头部版权声明明确要求"不得移除"，保持原样最稳妥。

代价
----
该副本内部使用**顶层绝对导入**（``from Decipher... import`` / ``from repacket import``），
因此源码运行时必须把该目录加入 ``sys.path``。原实现把这段注入**分散**在
``topology_builder`` 与 ``topology_reader`` 两处（各自维护一份 ``_UNPACKET_DIR``）；
现在收敛为**唯一**入口，满足需求 REQ-A-08 的"受控导入"要求。

打包运行时由 PyInstaller 的 ``--paths tools/unpacket`` 与 ``--hidden-import Decipher.*``
处理（见 ``build_exe.ps1`` / ``NetConfigSuite.spec``），本模块不参与。

本模块**只含导入逻辑**；加解密语义封装见 :mod:`ai_network_suite.pkt_crypto`。
"""

from __future__ import annotations

import sys
from typing import Any

from . import paths

__all__ = ["ensure_importable"]

_injected = False


def ensure_importable() -> None:
    """确保 vendored Unpacket 可被顶层导入（幂等）。

    源码检出：把 ``tools/unpacket`` 加入 ``sys.path``。
    打包产物：依赖 PyInstaller 已收集的模块，不做任何路径注入。
    """
    global _injected
    if _injected:
        return
    if not paths.is_frozen():
        vendor = paths.unpacket_dir()
        if vendor is not None:
            entry = str(vendor)
            if entry not in sys.path:
                sys.path.insert(0, entry)
    _injected = True


def _import_decipher() -> Any:
    ensure_importable()
    from Decipher.pt_crypto import decrypt_pkt  # type: ignore[import-not-found]

    return decrypt_pkt


def _import_repacket() -> Any:
    ensure_importable()
    from repacket import (  # type: ignore[import-not-found]
        compress_qt,
        encrypt_pkt,
        obf_stage1,
        obf_stage2,
    )

    return compress_qt, obf_stage2, encrypt_pkt, obf_stage1


def load_crypto() -> tuple[Any, Any, Any, Any, Any]:
    """加载 vendored 加解密函数。

    Returns:
        ``(decrypt_pkt, compress_qt, obf_stage2, encrypt_pkt, obf_stage1)``
    """
    decrypt_pkt = _import_decipher()
    compress_qt, obf_stage2, encrypt_pkt, obf_stage1 = _import_repacket()
    return decrypt_pkt, compress_qt, obf_stage2, encrypt_pkt, obf_stage1
