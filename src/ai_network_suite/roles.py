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
    "MODEL_ALIASES",
    "MODEL_CATALOG",
    "MODEL_TIER_OF",
    "Role",
    "canonical_model",
    "edge_names",
    "is_aggregation",
    "is_core",
    "is_edge",
    "is_firewall",
    "is_l3_switch",
    "l3_switch_models",
    "layout_tier",
    "model_vocabulary_for_prompt",
]

# ---------------------------------------------------------------------------
# 设备型号目录（**唯一事实源**）
# ---------------------------------------------------------------------------
#
# 为什么单列一张目录（用户反馈"模板要规范化、多样化" + 能力测试发现）：
# 型号名此前散落在三处——提示词里的文字说明、`topology_builder._TEMPLATE_HINT` 的
# 模糊提示、`is_l3_switch` 的正则。结果是：模型写 `3560` 能命中模板，写
# `Catalyst 3560-24PS` 也命中，但**没有任何一处**能回答"到底有哪些型号可选"，
# 用户与模型都只能猜；而 `has_template` 的报错文案才是唯一线索。
#
# 这张表把"规范名 / 别名 / 类型 / 层级 / 端口规模"收敛到一处，供：
# 1. `canonical_model()` 做别名归一（大小写、连字符、"Catalyst"前缀等）；
# 2. `model_vocabulary_for_prompt()` 生成提示词里的**可选项清单**（多样化输入）；
# 3. 模板银行自检（每个规范名都应当有对应模板，否则提示词不该推荐它）。
#
# 字段：规范名 -> (设备类型, 层级标签, 典型端口数, 别名元组)
#
# 第十三轮：用户提供了 CPT 全部 5 大类共 192 台设备（144 个型号），
# 从中**定向提取**了 21 个属于现有四类（switch/router/pc/server）的型号进来。
# IoT/无线/云/ASA/配电器等需要新增设备大类，不在本轮范围。
MODEL_CATALOG: dict[str, tuple[str, str, int, tuple[str, ...]]] = {
    # ---- 接入交换机（二层） ----
    "2960-24TT": ("switch", "access", 24, ("2960", "c2960", "ws-c2960")),
    "2950-24": ("switch", "access", 24, ("2950", "c2950")),
    "2950T-24": ("switch", "access", 24, ("2950t", "c2950t")),
    "Switch-PT": ("switch", "access", 6, ("switchpt", "switch-pt", "ptswitch")),
    # ---- 三层交换机（核心/汇聚）：能做 SVI 与 ip routing ----
    "3560-24PS": (
        "switch",
        "l3",
        24,
        ("3560", "c3560", "ws-c3560", "catalyst3560", "multilayerswitch"),
    ),
    "3650-24PS": ("switch", "l3", 24, ("3650", "c3650", "ws-c3650", "catalyst3650")),
    "IE-2000": ("switch", "l3", 10, ("ie2000", "ie-2000", "ie2000-8t")),
    # ---- 路由器 ----
    "2811": ("router", "edge-router", 2, ("c2811", "cisco2811", "isr2811")),
    "1841": ("router", "edge-router", 2, ("c1841", "cisco1841", "isr1841")),
    "1941": ("router", "edge-router", 2, ("c1941", "cisco1941", "isr1941")),
    "2620XM": ("router", "edge-router", 1, ("c2620", "2620")),
    "2621XM": ("router", "edge-router", 2, ("c2621", "2621")),
    "2901": ("router", "edge-router", 2, ("c2901", "isr2901", "isr2900")),
    "2911": ("router", "edge-router", 3, ("c2911", "isr2911")),
    "ISR4321": ("router", "edge-router", 2, ("4321", "isr4321", "c4321")),
    "ISR4331": ("router", "edge-router", 3, ("4331", "isr4331", "c4331")),
    "819HGW": ("router", "edge-router", 4, ("819", "c819", "819hg")),
    "829": ("router", "edge-router", 4, ("c829",)),
    "CGR1240": ("router", "edge-router", 4, ("cgr1240", "cgr", "1240")),
    "Router-PT": ("router", "edge-router", 4, ("routerpt", "router-pt", "ptrouter")),
    # ---- 终端（都只有 FastEthernet0，可作主机） ----
    "PC-PT": ("pc", "host", 1, ("pc", "pcpt", "pc-pt")),
    "Laptop-PT": ("pc", "host", 1, ("laptop", "laptoppt", "laptop-pt")),
    "Printer-PT": ("pc", "host", 1, ("printer", "printerpt", "printer-pt")),
    "7960": ("pc", "host", 1, ("ip-phone", "ipphone", "ipphonept", "phone7960")),
    "WiredEndDevice-PT": (
        "pc",
        "host",
        1,
        ("wiredenddevice", "wiredenddevicept", "enddevice"),
    ),
    # ---- 服务器 ----
    "Server-PT": ("server", "server", 1, ("server", "serverpt", "server-pt")),
    # ---- 第十四轮：防火墙（企业边界场景的主角）----
    # 真源是设备库 `network devices.pkt`（CPT 8.2 自带）。ASA 5505 的 8 个交换口在
    # CPT 里是 `eCopperEthernet`（真机 `Ethernet0/0`–`Ethernet0/7`）。
    #
    # 别名只写"完整写法"：`asa` 这类两三个字母的缩写会与 `asa5505` 共用前缀，
    # 落进包含式回退就可能命中另一台（第十四轮 `AccessPoint-PT` 被解成
    # `AccessPoint-PT-A` 就是这个机制）。
    "5505": ("firewall", "firewall", 8, ("asa5505", "asa-5505", "c5505")),
    "5506-X": (
        "firewall",
        "firewall",
        9,
        ("asa5506", "asa-5506", "5506x", "asa5506-x", "firepower5506"),
    ),
    # Meraki MX65W 在 CPT 里的类型是 `SecurityAppliance`（10 千兆口 + 1 无线口）。
    "Meraki-MX65W": ("firewall", "firewall", 10, ("merakimx65w", "mx65w")),
    # ---- 第十四轮：无线 ----
    # AP 与 WLC 分属两类：AP 由 WLC 下发配置（自身不跑 IOS），WLC 有管理地址。
    "AccessPoint-PT": ("ap", "wireless", 1, ("accesspointpt",)),
    "AccessPoint-PT-A": ("ap", "wireless", 1, ("accesspointpta",)),
    "AccessPoint-PT-N": ("ap", "wireless", 1, ("accesspointptn",)),
    "AccessPoint-PT-AC": ("ap", "wireless", 1, ("accesspointptac",)),
    "LAP-PT": ("ap", "wireless", 1, ("lappt", "lightweightap")),
    "3702i": ("ap", "wireless", 1, ("air-cap3702i", "cap3702i")),
    "WLC-PT": ("wlc", "wireless", 1, ("wlcpt",)),
    "WLC-2504": ("wlc", "wireless", 4, ("wlc2504", "c2504")),
    "WLC-3504": ("wlc", "wireless", 3, ("wlc3504", "c3504")),
    "NetworkController": ("wlc", "wireless", 2, ("networkcontroller", "netcontroller")),
    # 无线路由器：可配（真机有 IOS/Web 两种），端口从 0 起。
    "Linksys-WRT300N": ("wireless_router", "edge-router", 5, ("wrt300n", "linksyswrt300n")),
    "HomeRouter-PT-AC": (
        "wireless_router",
        "edge-router",
        5,
        ("homerouterptac", "homerouter-ac"),
    ),
    "DLC100": ("wireless_router", "edge-router", 5, ("dlc100", "homegateway")),
    # ---- 第十四轮：铜缆哑设备（参与连接与布局，不生成 IOS 配置）----
    "Hub-PT": ("hub", "hub", 6, ("hubpt", "hub-pt")),
    "Bridge-PT": ("repeater", "hub", 2, ("bridgept", "bridge-pt")),
    "Repeater-PT": ("repeater", "hub", 2, ("repeaterpt", "repeater-pt")),
    "Sniffer": ("repeater", "hub", 2, ("snifferpt",)),
    # ---- 第十四轮：其它可接铜缆的终端/服务器 ----
    "Meraki-Server": ("server", "server", 1, ("merakiserver",)),
    # ---- 第十五轮：同轴 / 电话 / 光纤设备（用户样本 connections.pkt 实测）----
    # 这些是"哑设备/终端"：参与画布与连线，但不生成 IOS 配置。
    # 端口名以**实测为准**（见 capabilities.MODEL_PORT_NAMES）——Modem 叫 `Port 0`、
    # Splitter 叫 `Coaxial0`，电气类型推导不出来。
    "Cable-Modem-PT": ("repeater", "wan", 2, ("cablemodem", "cablemodem-pt")),
    "CoAxialSplitter-PT": (
        "repeater",
        "wan",
        3,
        ("coaxialsplitter", "coaxialsplitter-pt", "splitter"),
    ),
    "DSL-Modem-PT": ("repeater", "wan", 2, ("dslmodem", "dslmodem-pt")),
    "Analog-Phone-PT": ("pc", "host", 1, ("analogphone", "analogphone-pt", "phone")),
    # ---- 基础设施（不作为网络设备推荐） ----
    "Power Distribution Device": (
        "power",
        "infra",
        0,
        ("power", "powerdistributiondevice", "pdu"),
    ),
}

#: 规范名的各类写法 -> 规范名（键统一小写、去掉空格/连字符/下划线）
MODEL_ALIASES: dict[str, str] = {}

#: 包含式回退的最小键长：低于它容易误判
#: （``"pc"`` 会命中 ``"Power Distribution Device"`` 里的 "pc"？其实不会——但
#: ``"pc"`` 会命中 ``"spc"``/``"pcie"`` 这类未知型号，所以仍要求 4 字符起）。
_MODEL_CONTAIN_MIN_LEN = 4


def _alias_key(text: str) -> str:
    """把型号写法归一成查表键：小写、去掉空格/连字符/下划线/点。"""
    return re.sub(r"[\s\-_.]+", "", text.strip().lower())


def _build_alias_table() -> None:
    """建别名表：``归一化写法 -> 规范名``。

    第十四轮修一个**真实误配**：用户逐字写 `model="AccessPoint-PT"`（就是目录里的
    规范名）时，`canonical_model` 返回的是 `AccessPoint-PT-A`。

    根因是**别名短键与"包含式回退"相互作用**：AP 四代型号各自登记了两三个字母的
    写法（`ap`、`apa`、`apn`、`ap-ac`…），而 `ap` 归一后只有两个字符。查
    `AccessPoint-PT` 时，`raw` 里确实含子串 `ap`，于是回退匹配命中
    `apa -> AccessPoint-PT-A`（长度优先），用户拿到了另一台设备。

    修法不是去改回退算法，而是让"**照抄规范名**"这条路走**精确匹配**：
    规范名的归一化形式本来就登记为键（见第一行），真正缺的是别名自身的
    归一化形式——本轮补齐后，`accesspointpt` 精确命中 `AccessPoint-PT`，
    回退路径根本不会被走到。

    教训：**短别名不要与别的规范名共用前缀**。本轮的 21 个新型号一律只登记
    "规范名的归一化形式"，不再添加两三个字母的缩写，避免同类误配复发。
    """
    for canonical, (_dtype, _tier, _ports, aliases) in MODEL_CATALOG.items():
        MODEL_ALIASES[_alias_key(canonical)] = canonical
        for alias in aliases:
            MODEL_ALIASES.setdefault(_alias_key(alias), canonical)


_build_alias_table()

#: 规范名 -> 层级标签（"l3" 表示三层交换，"access" 表示二层接入）
MODEL_TIER_OF: dict[str, str] = {m: v[1] for m, v in MODEL_CATALOG.items()}


def canonical_model(device_type: str, model_hint: str | None = None) -> str | None:
    """把型号写法归一为目录里的规范名；无法归类返回 ``None``。

    归一规则（覆盖实测见过的写法）：
    ``3560`` / ``C3560`` / ``WS-C3560`` / ``Catalyst 3560-24PS`` / ``MultiLayerSwitch``
    → ``"3560-24PS"``；``2960`` / ``C2960`` → ``"2960-24TT"``；
    ``Server`` / ``Server-PT`` → ``"Server-PT"``。

    两级匹配：① 别名表精确命中；② **包含式回退**（``"Catalyst 3560-24PS"`` 里含
    ``"3560"``）。回退要求键长 ≥ :data:`_MODEL_CONTAIN_MIN_LEN`，避免
    ``"PC"`` 这种两字母键把 ``"Power Distribution Device"`` 误判成主机。

    带类型校验：``type=router`` + ``model=2960`` 不会返回 ``"2960-24TT"``
    （那只会在下游被 `_resolve_template` 判为"型号与类型不符"，不如在这里就说不清）。
    """
    if not model_hint:
        return None
    raw = _alias_key(str(model_hint))
    if not raw:
        return None
    canonical = MODEL_ALIASES.get(raw)
    if canonical is None:
        # 包含式回退：按"规范名 -> 别名 -> 规范名自身"的顺序找最长命中，
        # 保证 `catalyst3560-24ps` 命中 `3560-24PS` 而不是被更短的键抢走。
        best: tuple[int, str] | None = None
        for key, name in MODEL_ALIASES.items():
            if len(key) < _MODEL_CONTAIN_MIN_LEN or key not in raw:
                continue
            if best is None or len(key) > best[0]:
                best = (len(key), name)
        canonical = best[1] if best else None
    if canonical is None:
        return None
    expected_type = MODEL_CATALOG[canonical][0]
    if device_type and expected_type != device_type:
        return None
    return canonical


def model_vocabulary_for_prompt() -> dict[str, list[str]]:
    """给提示词用的"可选型号清单"：``{"switch": [...], "router": [...], ...}``。

    只列出**模板银行里真实存在**的规范名（多样性来自目录本身），并按层级排序
    （三层在前），让模型有明确的、可验证的选择空间，而不是自由发挥型号名。
    """
    vocab: dict[str, list[str]] = {}
    for canonical, (dtype, _tier, _ports, _aliases) in MODEL_CATALOG.items():
        if dtype == "power":  # 基础设施，不作为网络设备推荐
            continue
        vocab.setdefault(dtype, []).append(canonical)

    # 同一类型内：三层/核心型号排前面（模型更可能选到"能做 VLAN 间路由"的那台）
    def rank(model: str) -> tuple[int, str]:
        return (0 if MODEL_TIER_OF.get(model) == "l3" else 1, model)

    return {k: sorted(v, key=rank) for k, v in vocab.items()}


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

    第十四轮新增 6 个设备类型（``firewall`` / ``ap`` / ``wlc`` / ``wireless_router``
    / ``hub`` / ``repeater``）。注意：**类型判定不能只看名字**——用户完全可能
    把防火墙命名成 ``GW1``、把 AP 命名成 ``AP2``（含 `ap` 但不在关键词表里），
    所以这里补上按类型判定的分支。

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
    # 防火墙类型：无论叫什么名字都归边界安全层（比 `router` 更该在上方）。
    if dtype == "firewall":
        return Role.FIREWALL
    if dtype == "router":
        return Role.CORE
    # 无线路由器是"出口/接入二合一"：真机上它同时做 NAT 与无线覆盖。
    # 归 CORE 会把它和核心交换机摆同一层（家用场景里它本来就是出口），
    # 归 ACCESS 会让"WAN 在上、LAN 在下"的方向感丢失。这里取 INTERNET 之下、
    # CORE 之上的位置——用 FIREWALL 层会误导（它不是防火墙），所以
    # 保持 CORE，与 `router` 一致。
    if dtype == "wireless_router":
        return Role.CORE
    if dtype == "switch":
        return Role.ACCESS
    # AP / WLC 属于接入侧基础设施：AP 挂在接入层之下，WLC 通常与核心同侧。
    # 布局上二者都放在 ACCESS 层，避免"AP 跑到核心上面"。
    if dtype in ("ap", "wlc"):
        return Role.ACCESS
    if dtype == "server":
        return Role.SERVER
    if dtype in ("pc", "host", "laptop"):
        return Role.HOST
    # 集线器/网桥/中继器/嗅探器：无逻辑层次，交给图距离兜底。
    if dtype in ("hub", "repeater"):
        return Role.OTHER
    return Role.OTHER


def layout_tier(name: str, device_type: str = "", model: str | None = None) -> int:
    """布局用层级序号（未压缩，调用方负责把实际出现的层级压缩为 0..n-1）。"""
    return _ROLE_TIER[classify(name, device_type, model)]
