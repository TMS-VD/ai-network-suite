"""设备能力登记表：**设备类别**与**端口命名**的唯一真源。

为什么要有这个模块
------------------
第十四轮扩充设备库时，常用设备横跨 20+ 个 CPT 类型（`ASA`、`AccessPoint`、
`WirelessLanController`、`Hub`、`Bridge`、`Sniffer`…）。如果照"一个 CPT 类型
加一条白名单"的做法，`SUPPORTED_TYPES`、`_PORT_SYNTAX`、`_PORT_DEFAULT`、
`_PORT_MAX`、`_PORT_PREFIX`、`layout` 层级表会各自长出一份平行清单，五处不同步
就是五类新 bug。所以这里按**能力**（能不能接铜缆链路、算哪一类设备）建模：

* :data:`LINK_ELECTRICAL_PREFIX` —— 电气类型 → 端口名前缀 / 不支持。
* :data:`DEVICE_CLASS`    —— CPT 设备类型 → 设备类别。
* :class:`DeviceClass`    —— 类别 → 端口命名式、默认口、兜底上限、能否配置。
* :data:`CABLE_METHODS`   —— 连接方式 → CPT 枚举 + 结构差异 + 证据等级。

一个 CPT 类型想获批，只需在这里加一行；下游全部自动跟上。

端口名的证据等级（重要）
------------------------
`.pkt` 文件里**不存端口名**——只有 `<PORT><TYPE>` 电气类型。端口名是 CPT 打开
文件时自己推导的。因此"我们的端口名和 CPT 是否一致"无法从任何 `.pkt` 里反查，
只能靠"与真机 IOS 命名一致"来推定。本文件用 :data:`PORT_NAME_EVIDENCE` 标注
每个类别的证据等级，不把推定说成实测。

已验证（`verified`）：交换机/路由器/主机的 `FastEthernet0/1`、`FastEthernet0/0`、
`FastEthernet0` —— 来源是 `测试示例/*/topology.pkt` 里**真实写入的链路端口名**，
与 :func:`topology_reader._derive_port_name` 的输出逐字一致。

推定（`inferred`）：ASA/AP/WLC/集线器等本机新增类别。依据是真机 IOS 命名惯例
（例如 5505 的 8 个交换口在真机上就是 `Ethernet0/0`–`Ethernet0/7`）。这些类别
的模板与电气类型来自**真实 CPT 8.2 设备库文件**，但端口名未经实测。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# --------------------------------------------------------------------------- #
# 一、电气类型 → 端口名前缀
# --------------------------------------------------------------------------- #

#: 可接链路的**铜缆/串口**电气类型 → 端口名前缀。
#:
#: 只有这里登记的类型才会被命名、才会进入模板型号的端口清单。其余类型
#: （`eBluetooth`、`eHostWireless*`、`eAccessPointWireless*`、`eModem`…）
#: 一律**不命名**——它们不是链路端点，硬起个名字只会造出假端口。
#:
#: `eCopperCoaxial`（同轴）是铜缆，但骨架里的电缆模板只有 `eStraightThrough`
#: 铜缆直通，没有同轴电缆，所以同样不登记：登记了也接不上。
#:
#: 键的大小写按 CPT 实际写法（首字母小写、`e` 后每个词首字母大写），与真实
#: 设备库文件逐字一致；查找时会先做大小写归一再比。
LINK_ELECTRICAL_PREFIX: dict[str, str] = {
    "eCopperFastEthernet": "FastEthernet",
    "eCopperGigabitEthernet": "GigabitEthernet",
    # 第十四轮新增：`eCopperEthernet` 原先不在表里，导致 829 的两个以太口、
    # ASA 5505 的八个交换口全部拿不到名字（表现为这些口"不存在"）。
    "eCopperEthernet": "Ethernet",
    # ASA 5506-X 的带外管理口，是真机上的 GigabitEthernet1/1 同级物理口。
    "eCopperGigabitManagement": "GigabitEthernet",
    # 光纤口：命名规则与铜缆同名（真机就是 Gi0/1 光纤版），但骨架无光纤电缆，
    # 因此这里**给名字**（读旧文件时不至于把已有端口当成噪声丢掉），
    # 是否允许作为**新建链路**的端点由界面/构建层另行判断。
    "eFiberFastEthernet": "FastEthernet",
    "eFiberGigabitEthernet": "GigabitEthernet",
    "eSerial": "Serial",
    # 1841/2621XM 的空 WIC 槽：电气类型是 eSmartSerial 但**没插模块**。
    # 真机上这类槽要先插卡才有接口，所以名字给 `Serial` 但没有 IP，
    # 生成配置时不会用到（见 test_device_library 的 WIC 用例）。
    "eSmartSerial": "Serial",
    "eFiber": "Fiber",
}

#: 端口名前缀 → 电气类型（反查，供界面显示"这个口是什么介质"）。
PREFIX_ELECTRICAL: dict[str, str] = {
    v: k for k, v in LINK_ELECTRICAL_PREFIX.items() if v != "Serial"
}

#: 归一化索引：小写电气类型 → 前缀。CPT 各处大小写不完全统一，比之前先归一。
_PREFIX_BY_LOWER: dict[str, str] = {k.lower(): v for k, v in LINK_ELECTRICAL_PREFIX.items()}

#: **哑设备类别可接的介质**：`repeater` 类别目前覆盖"铜缆直通/同轴/电话"三类哑设备
#: （Bridge/Repeater/Sniffer 用铜缆；Cable-Modem/CoAxialSplitter/DSL-Modem 用同轴或电话）。
#: 这些介质在 :data:`CABLE_METHODS` 里都有实测样本。
#:
#: 明确"不是链路端点"的电气类型。写出来是为了让"我们不支持无线"成为一条
#: **显式**决定而不是遗漏：将来要加无线支持，就从这份名单里往
#: :data:`LINK_ELECTRICAL_PREFIX` 搬。
NON_LINK_ELECTRICAL: frozenset[str] = frozenset(
    t.lower()
    for t in (
        "eBluetooth",
        "eHostWirelessN",
        "eHostWirelessAC",
        "eHostWirelessG",
        "eAccessPointWirelessN",
        "eAccessPointWirelessAC",
        "eAccessPointWirelessG",
        "eAccessPointWirelessA",
        "eModem",
        "eCopperCoaxial",
        "eVlan",
        "eWlcInterface",
        "",
    )
)


def electrical_prefix(electrical_type: str) -> str:
    """电气类型 → 端口名前缀；**不是链路端点则返回空串**。

    空串是"这个口不参与链路"的表示，而不是"名字算不出来"——调用方据此丢弃，
    绝不能退回成 `Port0/1` 这种编造的名字（第十四轮修掉的缺陷：假端口名会被
    当成合法端口写进 `.pkt`）。
    """
    return _PREFIX_BY_LOWER.get((electrical_type or "").strip().lower(), "")


#: 只有极少数型号**实测到**的链路端点介质：它们没有电缆模板，但真实文件里确实连上了。
#:
#: 依据：用户样本 `设备库/connections.pkt`（8.2 格式真实文件）里有两条链路——
#: `eCopperCoaxial`（Cable-Modem-PT ↔ CoAxialSplitter-PT）与
#: `eModem`（DSL-Modem-PT ↔ Analog-Phone-PT）。
#: 骨架没有它们的电缆模板，所以进不了 :data:`LINK_ELECTRICAL_PREFIX`；
#: 但对**已登记实测端口名**的型号（`MODEL_PORT_NAMES`），它们是合法端点。
MEASURED_LINK_ELECTRICAL: frozenset[str] = frozenset({"ecoppercoaxial", "emodem"})


def is_link_endpoint(electrical_type: str, *, measured: bool = False) -> bool:
    """该电气类型能否作为链路端点。

    Args:
        measured: 端口名是否来自**实测**（`MODEL_PORT_NAMES`）。为 True 时放宽到
            :data:`MEASURED_LINK_ELECTRICAL`——那些介质没有电缆模板，
            但真实 `.pkt` 里确实连上了（所以不能因为没有模板就判它不是端点）。
    """
    e = (electrical_type or "").strip().lower()
    if not e:
        return False
    if e in _PREFIX_BY_LOWER:
        return True
    return bool(measured and e in MEASURED_LINK_ELECTRICAL)


def electrical_is_non_link(electrical_type: str) -> bool:
    """该电气类型是否**已知**为非链路端点（无线/蓝牙/同轴/电话线等）。"""
    return (electrical_type or "").strip().lower() in NON_LINK_ELECTRICAL


# --------------------------------------------------------------------------- #
# 二、设备类别
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class DeviceClass:
    """一类设备的端口命名与配置能力。

    Attributes:
        key: 规范类别名，也是端口校验表（`_PORT_SYNTAX` 等）的键。
        interface: 端口命名式（`str.format`，至少含 `{n}`）。
            ``{n}`` 由 `topology_reader` 传入的**序号**决定：交换机/路由器/机箱
            式设备传全局序号（跨电气类型累加，得到真机的 `Fa0/0`+`Gi0/2` 效果）；
            纯主机传同类型内序号（得到 `FastEthernet0`）。
        first_index: `{n}` 的起始值——交换机是 1（`FastEthernet0/1`），
            路由器是 0（`FastEthernet0/0`），主机是 0（`FastEthernet0`）。
        default_port: 无模板可依时的默认口（有模板时以模板第一个真实口为准）。
        fallback_max: 无型号可依时的端口数上限；`None` 表示不设上限。
        configurable: 是否参与 IOS 配置生成。
        prompt_role: 提示词里给模型看的角色词（中文，用于拓扑意图描述）。
    """

    key: str
    interface: str
    first_index: int
    default_port: str
    fallback_max: int | None
    configurable: bool
    prompt_role: str


#: 规范类别 → 端口命名规则。
#:
#: `first_index` 的取值不是随手写的：交换机端口从 **1** 开始（真机 2960 是
#: `FastEthernet0/1`…`0/24`），路由器从 **0** 开始（真机 2811 是
#: `FastEthernet0/0`、`0/1`）。这两条已被 `测试示例/*/topology.pkt` 里的真实
#: 链路端口名验证。
DEVICE_CLASSES: dict[str, DeviceClass] = {
    "switch": DeviceClass(
        key="switch",
        interface="{prefix}0/{n}",
        first_index=1,
        default_port="FastEthernet0/1",
        fallback_max=24,
        configurable=True,
        prompt_role="接入交换机",
    ),
    "router": DeviceClass(
        key="router",
        interface="{prefix}0/{n}",
        first_index=0,
        default_port="FastEthernet0/0",
        fallback_max=2,
        configurable=True,
        prompt_role="路由器",
    ),
    # 防火墙是**可配置的 L3 设备**：它有 IOS 式的 `interface` 命令、静态路由、
    # NAT 与 ACL，是企业拓扑里"边界"角色的主角。归到 router 的端口命名规则
    # （从 0 起、`{prefix}0/{n}`），因为它没有交换口的 `0/1` 起始约定。
    "firewall": DeviceClass(
        key="firewall",
        interface="{prefix}0/{n}",
        first_index=0,
        default_port="Ethernet0/0",
        fallback_max=8,
        configurable=True,
        prompt_role="防火墙",
    ),
    # 无线控制器：可配管理地址与 VLAN 接口，端口从 0 起。
    "wlc": DeviceClass(
        key="wlc",
        interface="{prefix}0/{n}",
        first_index=0,
        default_port="GigabitEthernet0/0",
        fallback_max=4,
        configurable=True,
        prompt_role="无线控制器",
    ),
    # AP 自身不配 IOS（真机由 WLC 下发），但 IP 规划里要算一台设备，
    # 所以 configurable=False，仅参与拓扑连接与地址规划。
    "ap": DeviceClass(
        key="ap",
        interface="{prefix}0",
        first_index=0,
        default_port="FastEthernet0",
        fallback_max=1,
        configurable=False,
        prompt_role="无线接入点",
    ),
    # 家用/无线路由器：**可以**配（真机有 Web/IOS 两种），保留 router 语义，
    # 端口从 0 起。这样 DSL/光猫接它、LAN 口接 PC 的场景能直接生成配置。
    "wireless_router": DeviceClass(
        key="wireless_router",
        interface="{prefix}0/{n}",
        first_index=0,
        default_port="GigabitEthernet0/0",
        fallback_max=5,
        configurable=True,
        prompt_role="无线路由器",
    ),
    # 集线器：共享式设备，无 IOS、无 VLAN。参与连接与画布，不生成配置。
    "hub": DeviceClass(
        key="hub",
        interface="{prefix}0/{n}",
        first_index=1,
        default_port="FastEthernet0/1",
        fallback_max=6,
        configurable=False,
        prompt_role="集线器",
    ),
    # 铜缆直通类哑设备（网桥/中继器/嗅探器）：两个口，无 IOS。
    # 沿用集线器的命名式（真机这类设备的物理口就是从 1 编号）。
    "repeater": DeviceClass(
        key="repeater",
        interface="{prefix}0/{n}",
        first_index=1,
        default_port="Ethernet0/1",
        fallback_max=2,
        configurable=False,
        prompt_role="网桥/中继器",
    ),
    "pc": DeviceClass(
        key="pc",
        interface="{prefix}0",
        first_index=0,
        default_port="FastEthernet0",
        fallback_max=1,
        configurable=True,
        prompt_role="主机",
    ),
    "server": DeviceClass(
        key="server",
        interface="{prefix}0",
        first_index=0,
        default_port="FastEthernet0",
        fallback_max=1,
        configurable=True,
        prompt_role="服务器",
    ),
}

#: 需要**全局序号**的类别：端口号跨电气类型累加。
#:
#: 判据不是"哪种数法更整齐"，而是**与设备在 CPT / 真机上的端口名一致**。
#: 两类设备的规则确实不同，这是实测出来的：
#:
#: * **交换机必须全局计数**。`3560-24PS` 是 24 个 `Fa0/1..0/24` 后接两个
#:   `Gi0/25`、`Gi0/26`；`IE-2000` 是 4 个 `Fa0/1..0/4` 后接 `Gi0/5`、`Gi0/6`。
#:   分类型计数会得到 `Gi0/1`、`Gi0/2`——与真机不符（第十三轮就是这么错的）。
#:
#: * **路由器必须分类型计数**。`1841` 是 2 个 `Fa0/0`、`Fa0/1` 加 2 个串口 WIC；
#:   `CGR1240` 是 `Gi0/0` + `Fa0/0..0/3` + `Gi0/1`、`Gi0/2`；
#:   `819HGW` 是 `Gi0/0` + `Fa0/0..0/3` + `Serial0/0` + `Gi0/1`。
#:   全局计数会得到 `1841` 的 `Fa0/2`、`Fa0/3`——**这是第十四轮实测抓到的回归**：
#:   它还会把前一版已交付的 `1841` 端口名整体后移两位（兼容性破坏）。
#:
#: 所以这张表只放交换机。新增类别时**默认分类型计数**（更保守），
#: 只有拿到"该型号端口号跨类型连续"的证据才收进来。
GLOBAL_INDEX_CLASSES: frozenset[str] = frozenset({"switch"})

#: CPT 设备类型（`DEVICE/ENGINE/TYPE` 的文本）→ 规范类别。
#:
#: 键是**归一化**后的写法（小写、去掉 `-`/`_`/空格），这样 `MultiLayerSwitch`、
#: `multilayer_switch`、`multilayer-switch` 都命中同一条。
#:
#: 第十五轮补：**规范类别名自身也要在这里登记**（`ap`/`wlc` 等）。
#: 缺陷现场：`classify("ap")` 返回 `None`——因为表里只有 CPT 的写法
#: `accesspoint`/`wirelesslancontroller`，没有我们自己的类别名。后果是
#: "把 `classify` 的输出再喂回 `classify`"会失败，而 `nlp_parser` 的离线解析路径
#: 正是直接拿 **spec 的 `type` 字段**（提示词教模型写的就是 `ap`/`wlc`）来判定的，
#: 于是 `type="ap"` 被判成"不受支持"、整份 spec 生成失败。
#: 一条自洽性要求：**`classify(classify(t))` 必须等于 `classify(t)`**（幂等）。
DEVICE_CLASS: dict[str, str] = {
    # 规范类别名自身（保证 classify 幂等）
    "switch": "switch",
    "router": "router",
    "firewall": "firewall",
    "wlc": "wlc",
    "ap": "ap",
    "wireless_router": "wireless_router",
    "hub": "hub",
    "repeater": "repeater",
    "pc": "pc",
    "server": "server",
    # 第十四轮：CPT 实际写法
    "multilayerswitch": "switch",
    "l3switch": "switch",
    "asa": "firewall",
    "securityappliance": "firewall",
    "merakiserver": "server",
    "accesspoint": "ap",
    "lightweightaccesspoint": "ap",
    "wirelessenddevice": "ap",
    "wirelesslancontroller": "wlc",
    "networkcontroller": "wlc",
    "wirelessrouter": "wireless_router",
    "wirelessrouternewgeneration": "wireless_router",
    "homegateway": "wireless_router",
    "bridge": "repeater",
    "sniffer": "repeater",
    # 未纳入本轮的设备（保留在表里是为了"已知但不支持"与"完全不认识"可区分，
    # 报错信息能说清是哪一种）。这些类别的模板未入库。
    # 第十五轮（用户样本 connections.pkt 实测）：同轴/电话/光纤哑设备与终端。
    # 它们各自只有一种介质口，**不生成 IOS 配置**（modem/splitter 在 CPT 里没有 CLI）。
    "cablemodem": "repeater",
    "coaxialsplitter": "repeater",
    "dslmodem": "repeater",
    "analogphone": "pc",
    "tv": "pc",
    "homevoip": "pc",
    "switchpt": "switch",
    "routerpt": "router",
    "wiredenddevice": "pc",
    "laptop": "pc",
    "tabletpc": "pc",
    "smartphone": "pc",
    "printer": "pc",
    "ipphone": "pc",
    "pda": "pc",
    "sbc": "pc",
}

#: 归一化设备类型 → 类别（含 `pc*` 前缀等模糊匹配的兜底规则在 :func:`classify`）。
DEVICE_CLASS_NORMALIZED: dict[str, str] = dict(DEVICE_CLASS)


def normalize_device_type(device_type: str) -> str:
    """设备类型归一化：小写 + 去掉 `-`/`_`/空格。"""
    return (device_type or "").strip().lower().replace("-", "").replace("_", "").replace(" ", "")


def classify(device_type: str) -> str | None:
    """CPT 设备类型 → 规范类别；不认识则返回 `None`。

    **不认识的类型必须返回 `None`**，不能兜底成某个类别。旧的
    `topology_reader._category` 对不认识的类型返回 ``"other"``（不生成配置），
    而这里如果兜底成 `pc`，配电设备（`Power Distribution Device`）、
    多用户连接（`MultiuserConnection`）之类会被当成**可配置主机**——
    第十四轮实测：配电盘会被算进"需要生成配置的设备"清单里，
    并且拓扑摘要里丢掉"（非网络设备，不参与配置生成）"的标注。
    宁可不认识，也不要认错。

    模糊匹配只保留历史已验证的三条（`*switch*`/`*router*`/`pc*` 前缀），
    它们对应真实存在的 CPT 类型（`MultiLayerSwitch`、`WirelessRouterNewGeneration`、
    `PC-PT` 的 `Pc`），不是给未知类型兜底用的。
    """
    key = normalize_device_type(device_type)
    if not key:
        return None
    exact = DEVICE_CLASS.get(key)
    if exact:
        return exact
    if "switch" in key:
        return "switch"
    if "router" in key:
        return "router"
    if key.startswith("pc"):
        return "pc"
    return None


def device_class(device_type: str) -> DeviceClass | None:
    """取端口命名规则对象；类型为空时返回 `None`。"""
    key = classify(device_type)
    return DEVICE_CLASSES.get(key) if key else None


def interface_pattern(cls: DeviceClass) -> re.Pattern[str]:
    """**形状**正则：`{prefix}0/{n}` → `(?:FastEthernet|…)0/\\d{1,3}`。

    刻意**不含** `first_index` 与数量上界——那是 `_PORT_OK`/`fallback_max` 的事。
    把起始值编进形状正则会造成"合法但不在白名单里"的端口被判非法
    （第十四轮实测：`Linksys-WRT300N` 模板里的 `FastEthernet0/0` 因为形状正则
    写死 `0/1` 起而被"修正"掉了）。编号上下界一律交给 :func:`_range_pattern`
    和模板真实端口裁定。
    """
    prefixes = "|".join(sorted(set(LINK_ELECTRICAL_PREFIX.values())))
    body = re.escape(cls.interface)
    body = body.replace(r"\{prefix\}", f"(?:{prefixes})").replace(r"\{n\}", r"\d{1,3}")
    return re.compile(rf"^{body}$")


# --------------------------------------------------------------------------- #
# 三、证据等级（给文档与报告用，避免把推定说成实测）
# --------------------------------------------------------------------------- #

#: 类别 → 端口命名证据等级。
#: * ``verified``：与真实 `.pkt` 里写入的链路端口名逐字一致。
#: * ``inferred``：按真机 IOS 命名惯例推定，未在本机实测。
PORT_NAME_EVIDENCE: dict[str, str] = {
    "switch": "verified",
    "router": "verified",
    "pc": "verified",
    "server": "verified",
    "firewall": "inferred",
    "wlc": "inferred",
    "ap": "inferred",
    "wireless_router": "inferred",
    "hub": "inferred",
    "repeater": "inferred",
}

#: 本轮新增的型号 → (CPT 类型, 类别, 可用端口数)。给文档与用例共用，
#: 免得"文档里写 21 个型号"与代码里实际登记的型号对不上。
#:
#: 端口数逐台**实测自设备库原始 XML**（不是照抄型号规格）：例如 `WLC-3504`
#: 在 CPT 里只有 **3** 个 `eCopperGigabitEthernet`（第 4、5 个槽位为空元素），
#: 虽然真机是 4 个口——本表记的是 CPT 的事实，因为生成 `.pkt` 时以 CPT 为准。
NEW_COMMON_MODELS: dict[str, tuple[str, str, int]] = {
    "5505": ("ASA", "firewall", 8),
    "5506-X": ("ASA", "firewall", 9),
    "AccessPoint-PT": ("AccessPoint", "ap", 1),
    "AccessPoint-PT-A": ("AccessPoint", "ap", 1),
    "AccessPoint-PT-N": ("AccessPoint", "ap", 1),
    "AccessPoint-PT-AC": ("AccessPoint", "ap", 1),
    "LAP-PT": ("LightWeightAccessPoint", "ap", 1),
    "3702i": ("LightWeightAccessPoint", "ap", 1),
    "WLC-PT": ("WirelessLanController", "wlc", 1),
    "WLC-2504": ("WirelessLanController", "wlc", 4),
    "WLC-3504": ("WirelessLanController", "wlc", 3),
    "Linksys-WRT300N": ("WirelessRouter", "wireless_router", 5),
    "HomeRouter-PT-AC": ("WirelessRouterNewGeneration", "wireless_router", 5),
    "DLC100": ("HomeGateway", "wireless_router", 5),
    "Hub-PT": ("Hub", "hub", 6),
    "Bridge-PT": ("Bridge", "repeater", 2),
    "Repeater-PT": ("Repeater", "repeater", 2),
    "Sniffer": ("Sniffer", "repeater", 2),
    "Meraki-MX65W": ("SecurityAppliance", "firewall", 10),
    "Meraki-Server": ("MerakiServer", "server", 1),
    "NetworkController": ("NetworkController", "wlc", 2),
}


# --------------------------------------------------------------------------- #
# 四、连接方式（第八/十四轮：CPT 连接工具栏里的那些线）
# --------------------------------------------------------------------------- #
#
# 证据来源（**这一节的全部结论都不是猜的**）
# ----------------------------------------
# CPT 8.2.2 安装目录 `saves/` 下有 **263 个 Cisco 官方示例拓扑**，解密成功 238 个、
# 共 800 条链路。把它们全部统计一遍，得到：
#
#   LINK/TYPE      条数     CABLE/TYPE
#   eCopper         607      eStraightThrough 463 / eCrossOver 144
#   eCustomIOLink   112      （无 CABLE/TYPE）
#   eSerial          58      （无 CABLE/TYPE，改用 DCEDEV/DCEPORT）
#   eCoaxial         11      （无 CABLE/TYPE）
#   eOctal            8      （无）
#   ePhoneLine        2      （无）
#   eUsb              2      （无）
#
# 由此得到两条硬结论：
#
# 1. **`CABLE/TYPE` 只有铜缆以太网才有**——因为只有它有两种物理线（直通/交叉）。
#    串口、同轴、电话线、USB、IoT 自定义线在 CPT 里各只有一种线，所以**根本不存**
#    这个元素。想"给串口也写个 CABLE/TYPE"是错的：官方 800 条链路里没有一条这样。
#
# 2. **`LINK/TYPE` 必须跟着介质一起改**。只改 `CABLE/TYPE` 不改外层，会得到
#    "eCopper + eCrossOver"以外的组合——官方数据里从没出现过。
#
# 另外单独查证过、**故意不支持**的一项：
#
# * **光纤**。`PacketTracer.exe` 里确实有 `eFiber`（外层）与 `eFiberFastEthernet`/
#   `eFiberGigabitEthernet`（端口电气类型），但 **238 个官方拓扑里没有任何一条
#   `LINK/TYPE=eFiber`**；含光纤口的 6 台设备，其 `RUNNINGCONFIG` 里接口名是
#   `FastEthernetN/M` / `GigabitEthernetN/M`（**没有** `Fiber…`）。也就是说
#   "光纤链路怎么写"在 CPT 自己的示例里都没有样本。按本项目原则（不写入未经
#   实证的格式取值），光纤**不进** :data:`CABLE_METHODS`；光纤口仍可作为端点
#   （用铜缆直通写，与官方那 6 个文件的做法一致）。


@dataclass(frozen=True)
class CableMethod:
    """一种连接方式（CPT 连接工具栏里的一条线）。

    Attributes:
        key: 我们暴露给模型/spec 的规范名（`link["cable"]` 的取值）。
        cpt_link_type: 写进 ``LINK/TYPE`` 的外层介质枚举。
        cpt_cable_type: 写进 ``CABLE/TYPE`` 的值；`None` 表示**不写这个元素**
            （官方数据里除铜缆外都没有）。
        label: 中文名（提示词与报错信息用）。
        needs: 该介质需要额外写入的字段（如串口的 ``DCEDEV``/``DCEPORT``）。
        electrical: 该介质能接的电气类型集合；空集合表示"不限制"。
        evidence: `verified` = 在官方/本仓库真实 `.pkt` 里逐字见过；
            `inferred` = 结构取自官方样本，但组合方式未经 CPT 实测。
    """

    key: str
    cpt_link_type: str
    cpt_cable_type: str | None
    label: str
    needs: tuple[str, ...]
    electrical: frozenset[str]
    evidence: str


#: 连接方式登记表。键即 spec 里 ``links[].cable`` 的合法取值。
CABLE_METHODS: dict[str, CableMethod] = {
    # 铜缆直通：本项目从第一版起就在用（骨架里那 4 条 LINK 全是它），
    # 官方 121 个文件里出现 463 次。**唯一有 `.pkt` 端到端实测的取值。**
    "straight": CableMethod(
        key="straight",
        cpt_link_type="eCopper",
        cpt_cable_type="eStraightThrough",
        label="直通线",
        needs=(),
        electrical=frozenset(
            {
                "ecopperfastethernet",
                "ecoppergigabitethernet",
                "ecopperethernet",
                "ecoppergigabitmanagement",
                "efiberfastethernet",
                "efibergigabitethernet",
            }
        ),
        evidence="verified",
    ),
    # 铜缆交叉：官方 83 个文件里出现 144 次（含路由器↔路由器、交换机↔交换机）。
    # 结构只在 `CABLE/TYPE` 一处与直通不同。
    "cross": CableMethod(
        key="cross",
        cpt_link_type="eCopper",
        cpt_cable_type="eCrossOver",
        label="交叉线",
        needs=(),
        electrical=frozenset(
            {
                "ecopperfastethernet",
                "ecoppergigabitethernet",
                "ecopperethernet",
                "ecoppergigabitmanagement",
            }
        ),
        evidence="verified",
    ),
    # 同轴：官方 8.2 格式里有 **2** 条样本（6.1 里 9 条），用户那份
    # `设备库/connections.pkt` 里也有一条实测链路（Cable-Modem-PT ↔ CoAxialSplitter-PT）。
    # 没有 CABLE/TYPE，但有 FUNCTIONAL。**尚未经过 CPT 打开验证**。
    "coaxial": CableMethod(
        key="coaxial",
        cpt_link_type="eCoaxial",
        cpt_cable_type=None,
        label="同轴电缆",
        needs=(),
        electrical=frozenset({"ecoppercoaxial", "ecoaxial"}),
        evidence="verified",
    ),
    # 电话线：官方 8.2 格式里有 **1** 条样本，用户那份文件里也有
    # 一条（DSL-Modem-PT ↔ Analog-Phone-PT）。同样尚未经过 CPT 打开验证。
    "phone": CableMethod(
        key="phone",
        cpt_link_type="ePhoneLine",
        cpt_cable_type=None,
        label="电话线",
        needs=(),
        electrical=frozenset({"emodem"}),
        evidence="verified",
    ),
    # 串口：样本来自用户实测的 `设备库/connections.pkt`（8.2 格式首份样本）。
    # 官方 58 条串口样本全在 6.1 格式，所以此前一直不敢做——现在有 8.2 真样本了。
    # 结构：**无 CABLE/TYPE**，用 `DCEDEV`/`DCEPORT` 标出哪端是 DCE；
    # 引用与 FROM/TO 同为 `save-ref-id:<数字>` 字符串。
    "serial": CableMethod(
        key="serial",
        cpt_link_type="eSerial",
        cpt_cable_type=None,
        label="串口线（DCE/DTE）",
        needs=("DCEDEV", "DCEPORT"),
        electrical=frozenset({"eserial", "esmartserial", "efrserial"}),
        evidence="verified",
    ),
    # 光纤：样本同样是用户那份文件里的第 4 条链路（Switch-PT ↔ Switch-PT，
    # 端口 `FastEthernet4/1`/`4/2`）—— **CPT 全部 313 个拓扑（8.2 + 6.1）里
    # 唯一一条 `eFiber`**。
    # 结构最简：`LINK/TYPE=eFiber`，**无 CABLE/TYPE**，无额外字段。
    "fiber": CableMethod(
        key="fiber",
        cpt_link_type="eFiber",
        cpt_cable_type=None,
        label="光纤",
        needs=(),
        electrical=frozenset({"efiber", "efiberfastethernet", "efibergigabitethernet"}),
        evidence="verified",
    ),
}

#: **故意不支持**的连接方式 → 不支持的原因（报错信息直接用它）。
#:
#: 判据（第十五轮返工后修正）：**不是**"官方有没有这种连接方式"，而是
#: "这种连接方式在 **8.2 格式**（save-ref-id）里有没有样本"——本项目写的就是 8.2 格式。
#:
#: 各介质按格式分开统计（CPT 8.2.2 `saves/` 下 238 个可解密拓扑）：
#:
#: ==================  ==================  ==================
#: LINK/TYPE           8.2(save-ref-id)    6.1(整数索引)
#: ==================  ==================  ==================
#: eCopper                          269                 338
#: eCustomIOLink                     47                  65
#: eCoaxial                           2                   9
#: ePhoneLine                         1                   1
#: eUsb                               1                   1
#: **eSerial**                  **0**                  58
#: **eFiber**                   **0**                   0
#: **eOctal**                   **0**                   8
#: ==================  ==================  ==================
#:
#: 加上用户实测的 `设备库/connections.pkt`（8.2）：`eSerial` 由 0 → 1、`eFiber` 由 0 → 1。
#:
#: 串口/光纤/同轴/电话线**都曾在这一档里**，理由各不相同：串口有 58 条样本但**全在
#: 6.1 格式**，光纤连一条都没有，同轴/电话线各只有个位数且没在本项目产物里验证过。
#: 我一度照 6.1 样本的结构拼 8.2 文件，结果 CPT 报 "not compatible with this version"、
#: 画布空白（用户两次实测）。前两个诊断都错了，因为它们建立在同一个错误前提上：
#: "官方有这种连接方式 ⇒ 我能写对"。正确的前提是"**这个格式**有样本 ⇒ 我能写对"。
#:
#: 现在四种介质都补回来了，依据是用户按同一判据亲手产出的 8.2 样本
#: `设备库/connections.pkt`（4 条链路：串口 1841↔2621XM、同轴、电话线、光纤）。
#: 它给出了 `eSerial` 在 8.2 格式下的第 1 份样本，以及**全部 313 个官方拓扑里
#: 唯一一条 `eFiber`**（同轴/电话线也因此从"官方样本"升级为"实测样本"）。
#: 剩下三条仍无 8.2 样本，继续留在不支持档：
UNSUPPORTED_CABLES: dict[str, str] = {
    "octal": "八爪线（eOctal）暂不支持：CPT 官方 8.2 格式里没有任何样本，"
    "且设备库 144 个型号里没有任何型号带这种口",
    "iot": "loT Custom Cable 暂不支持：IoT 组件专用（本项目设备库无对应型号）",
    "usb": "USB 线暂不支持：IoT 场景专用（官方 8.2 格式仅 1 条样本）",
}

#: 别名 → 规范连接方式。模型可能写中文或英文全称。
CABLE_ALIASES: dict[str, str] = {
    "straight": "straight",
    "straightthrough": "straight",
    "straight-through": "straight",
    "直通": "straight",
    "直通线": "straight",
    "cross": "cross",
    "crossover": "cross",
    "cross-over": "cross",
    "交叉": "cross",
    "交叉线": "cross",
    "serial": "serial",
    "串口": "serial",
    "串口线": "serial",
    "coaxial": "coaxial",
    "coax": "coaxial",
    "同轴": "coaxial",
    "phone": "phone",
    "phoneline": "phone",
    "电话线": "phone",
    # 故意不支持的取值也要有别名，这样 `unsupported_reason()` 能用**用户的原话**
    # 给出原因，而不是只说一句"不认识"。
    "octal": "octal",
    "八爪": "octal",
    "octalcable": "octal",
    "fiber": "fiber",
    "光纤": "fiber",
    "fibre": "fiber",
}


#: **按型号的端口名覆盖表**：`{型号小写: [真实端口名, …]}`。
#:
#: 为什么需要它（用户样本 `设备库/connections.pkt` 暴露的问题）：
#: 我们原先按**端口电气类型**推导端口名，对交换机/路由器大致成立，但对
#: 这几类型号**根本不成立**——
#:
#:   `Cable-Modem-PT`    同轴口叫 `Port 0`（不是 `Coaxial0/0`）
#:   `CoAxialSplitter-PT` 同轴口叫 `Coaxial0`
#:   `DSL-Modem-PT`      电话口叫 `Port 0`
#:   `Analog-Phone-PT`   电话口叫 `Port 0`
#:   `Switch-PT`         4 个铜口 `FastEthernet0/1-4` + 2 个光纤口 **`FastEthernet4/1`**、
#:                       `FastEthernet4/2`（槽号跳变，电气类型推导永远得不到）
#:
#: 这些名字**无法从电气类型反推**（CPT 是按模块/槽位定的，而槽号规律在不同型号上
#: 并不一致：`3650-24PS` 官方样本全用 `Gi0/N`，若按槽号会变成 `Gi1/N`，反而错）。
#: 所以对这类"推导不成立"的型号，直接用**实测到的真实名字**。
#:
#: 只在**有实测依据**时登记（来源写在每一项后面），不做推测性填写。
#:
#: **约定**：列表与模板的 `<PORT>` **顺序一一对应**；空串表示「这一口没有实测
#: 名字、不登记」。`nlp_parser.template_ports` 会按该位置的**电气类型**判断
#: 它是不是链路端点——是才采用这个实测名。这样 `Port 0`/`Coaxial0` 这类
#: 不合语法正则的名字能通过，而无线口仍被排除。
MODEL_PORT_NAMES: dict[str, list[str]] = {
    # 来源：用户实测 `设备库/connections.pkt`（2026-09-18）
    "cable-modem-pt": ["Port 0", "FastEthernet0/0"],
    "coaxialsplitter-pt": ["Coaxial0", "Coaxial1", "Coaxial2"],
    "dsl-modem-pt": ["Port 0", "FastEthernet0/0"],
    "analog-phone-pt": ["Port 0"],
    # 只登记**实测到的那两个光纤口**：用户文件里 Switch-PT 之间是光纤链路，
    # 端口名逐字为 FastEthernet4/1。它的 4 个铜口叫什么我**没有实测**
    # （电气类型推导会给 FastEthernet0/N，但同族型号的槽号规律并不一致），
    # 所以不填——宁可少一个口，也不要写没依据的名字。
    "switch-pt": ["FastEthernet4/1", "FastEthernet4/2"],
    # 1841：模板 PORT 顺序 = 2×eSmartSerial + 2×eCopperFastEthernet。
    # 串口真名是**三段式** `Serial0/0/0`（我们原来推成 `Serial0/0`，错了）——
    # 依据：用户样本 `connections.pkt` 与官方 `Multilevel_DNS.pkt` 的 RUNNINGCONFIG
    # 都是 `Serial0/0/0` / `Serial0/0/1`。
    "1841": ["Serial0/0/0", "Serial0/0/1", "FastEthernet0/0", "FastEthernet0/1"],
    # 2621XM：用户样本里 2621XM 用 `Serial0/0`（两段式），与 1841 不同。
    # 后 4 个以太口名未实测（官方链路里没出现过该型号的 Fa 口），留空串不登记。
    "2621xm": ["Serial0/0", "", "", "", "", "", "", ""],
}


def model_port_names(model: str | None) -> list[str]:
    """该型号的**实测真实端口名**；没有登记则返回空列表。

    登记过就必须以它为准——推导规则在这些型号上不成立（见 :data:`MODEL_PORT_NAMES`）。
    """
    if not model:
        return []
    return MODEL_PORT_NAMES.get(str(model).strip().lower(), [])


def normalize_cable(value: str | None) -> str | None:
    """把写法归一为 :data:`CABLE_METHODS` 的键；不认识**或故意不支持**时返回 `None`。

    **故意不给 :data:`UNSUPPORTED_CABLES` 里的取值返回键**——它们没有 8.2 格式样本，
    写出来会被 CPT 判为不兼容。调用方应先查 :func:`unsupported_reason` 拿到原因，
    这样报错能说清"是错别字"还是"我们刻意不做"。
    """
    if not value:
        return None
    key = str(value).strip().lower().replace("_", "-").replace(" ", "")
    if key in CABLE_METHODS:
        return key
    resolved = CABLE_ALIASES.get(key) or CABLE_ALIASES.get(str(value).strip().lower())
    if resolved is not None and resolved in CABLE_METHODS:
        return resolved
    return None


def unsupported_reason(value: str | None) -> str | None:
    """该取值是否属于"故意不支持"的连接方式；是则返回原因，否则 `None`。

    与 :func:`normalize_cable` 分开是为了**说清为什么**：八爪线被拒不是"不认识"，
    而是"官方 8.2 格式里没有样本，照 6.1 拼出来的文件 CPT 打不开"。
    这两件事对用户的含义完全不同，报错也不该长一个样。
    """
    if not value:
        return None
    raw = str(value).strip().lower()
    key = raw.replace("_", "-").replace(" ", "")
    for candidate in (key, CABLE_ALIASES.get(key), CABLE_ALIASES.get(raw)):
        if candidate and candidate in UNSUPPORTED_CABLES:
            return UNSUPPORTED_CABLES[candidate]
    return None


def cable_vocabulary_for_prompt() -> str:
    """提示词里给模型看的连接方式清单（由本表生成，不手写）。"""
    return " / ".join(f"{m.key}（{m.label}）" for m in CABLE_METHODS.values())


#: 自动选线：只在**端口类型本身就能定线**时才切换介质。
#:
#: 为什么不按"同类口交叉、异类口直通"来判：那个规则需要知道**端口是 MDI 还是
#: MDI-X**，而 `.pkt` 里只有电气类型。实测反例：PC↔交换机与交换机↔交换机**都是**
#: `eCopperFastEthernet ↔ eCopperFastEthernet`，前者要直通、后者要交叉——只看电气
#: 类型根本分不开。凭这个推断会给出"理直气壮的错答案"，比不推断更糟。
#:
#: 所以本函数只做**有把握**的部分：
#:   * 两端都是串口 → `serial`（串口只有一种线，且必须写 `DCEDEV`/`DCEPORT`）
#:   * 两端都是同轴 → `coaxial`
#:   * 两端都是电话口 → `phone`
#:   * 其余（含一切铜缆以太网）→ `straight`
#:
#: 铜缆到底该直通还是交叉，交给**用户/模型显式指定** `links[].cable`；
#: 不指定就按本项目历轮行为写直通（CPT 的 Auto-Connect 也能连通，不是硬伤）。
def auto_cable(src_electrical: str, dst_electrical: str) -> str:
    """按两端端口电气类型推断连接方式（取不到把握时返回 `straight`）。

    **只自动选"介质本身唯一"的那几类**（同轴、电话线）：
    铜缆的直通/交叉**刻意排除在自动选择之外**——`.pkt` 里没有 MDI/MDI-X 信息，
    "PC↔交换机"与"交换机↔交换机"的电气类型完全相同，推断必然出错。
    铜缆要交叉线就显式写 `"cable": "cross"`。

    串口已移出支持范围（8.2 格式无样本），所以两个串口之间也退回 `straight`，
    不会产出串口链路。
    """
    a = (src_electrical or "").strip().lower()
    b = (dst_electrical or "").strip().lower()
    if not a or not b:
        return "straight"
    for key in ("coaxial", "phone"):
        method = CABLE_METHODS[key]
        if a in method.electrical and b in method.electrical:
            return key
    return "straight"
