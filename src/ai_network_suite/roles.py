"""设备角色识别——全项目角色判定的**唯一**来源。

为什么需要本模块
----------------
评估发现"内网/边界设备"的判定逻辑重复实现于**三处**，且各自维护一份字面量：

===============================  ==================================================
位置                              形态
===============================  ==================================================
``nlp_parser._ISP_NAME_RE``       ``r"(isp|internet|公网|edge|出口|wan)"``
``topology_builder._ISP_NAME_RE`` 同上，但分支顺序不同
``topology_quality.is_edge()``    内联元组 ``("isp","internet","公网","edge","出口","wan")``
===============================  ==================================================

三处不一致会导致"质量检查认为是边界设备、但默认路由注入不认"这类难以定位的偏差。
本模块把判定收敛为单一实现（REQ-D-09），同时供：

* 拓扑质量检查（:mod:`ai_network_suite.topology_quality`）
* 默认路由注入（:mod:`ai_network_suite.topology_builder`）
* LLM 输出兜底（:mod:`ai_network_suite.nlp_parser`）
* **分层布局引擎**（:mod:`ai_network_suite.layout`）——需要按角色分级

兼容性约束
----------
:func:`is_edge` / :func:`is_firewall` / :func:`is_core` 保持与重构前**完全一致**的
语义（同样的关键词、同样的子串匹配、同样忽略大小写），以免改变既有质量检查与
默认路由注入的行为；布局分层所需的更宽泛判定另由 :func:`layout_tier` 提供。
"""

from __future__ import annotations

import re
from enum import Enum
from typing import Any

__all__ = [
    "AGGREGATION_KEYWORDS",
    "CORE_KEYWORDS",
    "CORE_ONLY_KEYWORDS",
    "EDGE_KEYWORDS",
    "FIREWALL_KEYWORDS",
    "Role",
    "edge_names",
    "is_aggregation",
    "is_core",
    "is_edge",
    "is_firewall",
    "is_l3_switch",
    "l3_switch_models",
    "layout_tier",
]

# ---------------------------------------------------------------------------
# 关键词表（与重构前的字面量逐字保持一致）
# ---------------------------------------------------------------------------

#: 边界/出口设备关键词（原先重复于三个模块）
EDGE_KEYWORDS: tuple[str, ...] = ("isp", "internet", "公网", "出口", "edge", "wan")

#: 防火墙关键词
#: 说明：``防火墙``/``asa`` 是相对重构前的**增强**——原 ``_FW_RE = ("fw","firewall")``
#: 只认英文，而本项目的提示词与场景模板都是中文，模型完全可能把设备命名为
#: ``防火墙``。加宽检测只会让更多设备被正确识别为防火墙，不会误伤既有行为。
FIREWALL_KEYWORDS: tuple[str, ...] = ("fw", "firewall", "防火墙", "asa")

#: 核心层关键词
CORE_KEYWORDS: tuple[str, ...] = ("core", "agg", "核心", "汇聚")

#: 汇聚层关键词（用于布局分层：汇聚应与核心区分开，形成 核心-汇聚-接入 四级）
AGGREGATION_KEYWORDS: tuple[str, ...] = ("agg", "汇聚")

#: 仅表示"核心"（不含汇聚）的关键词
CORE_ONLY_KEYWORDS: tuple[str, ...] = ("core", "核心")

_EDGE_RE = re.compile("|".join(re.escape(k) for k in EDGE_KEYWORDS), re.IGNORECASE)
_FIREWALL_RE = re.compile("|".join(re.escape(k) for k in FIREWALL_KEYWORDS), re.IGNORECASE)
_CORE_RE = re.compile("|".join(re.escape(k) for k in CORE_KEYWORDS), re.IGNORECASE)
_AGG_RE = re.compile("|".join(re.escape(k) for k in AGGREGATION_KEYWORDS), re.IGNORECASE)
_CORE_ONLY_RE = re.compile("|".join(re.escape(k) for k in CORE_ONLY_KEYWORDS), re.IGNORECASE)

#: 三层交换机型号特征（用于布局分层：L3 交换机应与核心/路由器同层）
_L3_MODEL_RE = re.compile(r"(3560|3650|3750|3850|multilayer|l3)", re.IGNORECASE)


class Role(str, Enum):
    """设备在网络层次中的角色。"""

    INTERNET = "internet"  # 互联网/ISP/出口
    FIREWALL = "firewall"  # 防火墙/边界安全设备
    CORE = "core"  # 核心层（含三层交换机、内网路由器）
    AGGREGATION = "aggregation"  # 汇聚层
    ACCESS = "access"  # 接入层交换机
    SERVER = "server"  # 服务器
    HOST = "host"  # 终端主机
    OTHER = "other"  # 无法归类


# ---------------------------------------------------------------------------
# 输入归一
# ---------------------------------------------------------------------------


def _text(value: Any, field: str) -> str:
    """把设备名 / 类型 / 型号归一为字符串。

    ``None`` 视为空串（既有语义：调用方大量传 ``model=None``）；其余非字符串
    一律抛**说明哪个字段、实际是什么类型**的 ``TypeError``——原实现会抛
    ``expected string or bytes-like object`` 这类看不出字段名的正则内部错误
    （对抗式复核 B-2）。
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    raise TypeError(f"{field} 必须是字符串，实际是 {type(value).__name__}: {value!r}")


# ---------------------------------------------------------------------------
# 关键词判定（保持既有语义）
# ---------------------------------------------------------------------------


def is_edge(name: str) -> bool:
    """是否为互联网/出口/边界设备（原三处重复逻辑的统一实现）。"""
    return bool(_EDGE_RE.search(_text(name, "name")))


def is_firewall(name: str) -> bool:
    """是否为防火墙设备。"""
    return bool(_FIREWALL_RE.search(_text(name, "name")))


def is_core(name: str) -> bool:
    """是否为核心/汇聚层设备（**保持重构前语义**：同时匹配 core 与 agg/汇聚）。

    质量检查依赖这一宽口径来判定"是否存在核心层"，因此不在此区分核心与汇聚；
    需要区分时用 :func:`is_aggregation` / :func:`classify`。
    """
    return bool(_CORE_RE.search(_text(name, "name")))


def is_aggregation(name: str) -> bool:
    """是否为**汇聚层**设备（agg / 汇聚），且不同时是纯核心设备。"""
    text = _text(name, "name")
    return bool(_AGG_RE.search(text)) and not _CORE_ONLY_RE.search(text)


def is_l3_switch(model: str | None) -> bool:
    """型号是否表明这是三层交换机（如 3560-24PS）。"""
    if model is None:
        return False
    return bool(_L3_MODEL_RE.search(_text(model, "model")))


def l3_switch_models() -> str:
    """三层交换机型号特征的说明文本（供提示词/文档复用，避免再次硬编码）。"""
    return "3560 / 3650 / 3750 / 3850 / MultiLayerSwitch"


def edge_names(names) -> list[str]:
    """从设备名列表中筛出边界/出口设备名。"""
    return [n for n in names if is_edge(n)]


# ---------------------------------------------------------------------------
# 布局分层
# ---------------------------------------------------------------------------

#: 角色 → 层级（数值越小越靠近"上方"）
_ROLE_TIER: dict[Role, int] = {
    Role.INTERNET: 0,
    Role.FIREWALL: 1,
    Role.CORE: 2,
    Role.AGGREGATION: 3,
    Role.ACCESS: 4,
    Role.SERVER: 5,
    Role.HOST: 5,
    Role.OTHER: 5,
}


def classify(name: str, device_type: str = "", model: str | None = None) -> Role:
    """综合名称、类型与型号判定设备角色。

    判定顺序即优先级：名称线索（ISP/防火墙/核心/汇聚）优先于设备类型——
    因为生成器约定的命名（ISP1 / FW1 / CoreSW / AggSW1）比 ``type=router`` 更具语义。

    Raises:
        TypeError: ``name`` / ``device_type`` / ``model`` 不是字符串（``None`` 视为空）。
    """
    name = _text(name, "name")
    dtype = _text(device_type, "device_type").strip().lower()
    model_text = _text(model, "model") or None

    if is_edge(name):
        return Role.INTERNET
    if is_firewall(name):
        return Role.FIREWALL
    if is_aggregation(name):
        return Role.AGGREGATION
    if is_core(name) or (dtype == "switch" and is_l3_switch(model_text)):
        return Role.CORE
    if dtype == "router":
        return Role.CORE
    if dtype == "switch":
        return Role.ACCESS
    if dtype == "server":
        return Role.SERVER
    if dtype in ("pc", "host", "laptop"):
        return Role.HOST
    return Role.OTHER


def layout_tier(name: str, device_type: str = "", model: str | None = None) -> int:
    """布局用层级序号（未压缩，调用方负责把实际出现的层级压缩为 0..n-1）。"""
    return _ROLE_TIER[classify(name, device_type, model)]
