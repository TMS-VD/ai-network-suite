"""AI 网络拓扑一体化工具（ai-network-suite）。

自然语言 → 高可用企业级网络拓扑（.pkt）+ 每台设备的完整 IOS 配置。

公开 API
--------
本包不在此处做重量级再导出（避免导入 ``ai_network_suite`` 就拉起 tkinter、
requests 等依赖）。需要具体能力请直接导入子模块，例如::

    from ai_network_suite import topology_builder
    from ai_network_suite import nlp_parser
"""

from __future__ import annotations

__all__ = ["__title__", "__version__"]

__title__ = "ai-network-suite"
__version__ = "0.3.0"
