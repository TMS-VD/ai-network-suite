"""设备能力登记表：**设备类别**与**端口命名**的唯一真源。

为什么要有这个模块
------------------
第十四轮扩充设备库时，常用设备横跨 20+ 个 CPT 类型（`ASA`、`AccessPoint`、
`WirelessLanController`、`Hub`、`Bridge`、`Sniffer`…）。如果照"一个 CPT 类型
加一条白名单"的做法，`SUPPORTED_TYPES`、`_PORT_SYNTAX`、`_PORT_DEFAULT`、
`_PORT_MAX`、`_PORT_PREFIX`、`layout` 层级表会各自长出一份平行清单，五处不同步
就是五类新 bug。所以这里按**能力**（能不能接铜缆链路、算哪一类设备）建模：

* :data:`ELECTRICAL_TYPE` —— 电气类型 → 端口名前缀 / 不支持。
* :data:`DEVICE_CLASS`    —— CPT 设备类型 → 设备类别。
* :class:`DeviceClass`    —— 类别 → 端口命名式、默认口、兜底上限、能否配置。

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
DEVICE_CLASS: dict[str, str] = {
    # 传统四类
    "switch": "switch",
    "multilayerswitch": "switch",
    "l3switch": "switch",
    "router": "router",
    "pc": "pc",
    "server": "server",
    # 第十四轮：防火墙
    "asa": "firewall",
    "firewall": "firewall",
    # Meraki 的 `SecurityAppliance`（MX65W 等）就是防火墙/安全网关：
    # 10 个千兆口 + 1 个无线口，真机跑的是安全网关镜像。第十四轮实测：
    # 漏登记它会让类别兜底成 `pc`，于是 10 个千兆口全部推导成同名
    # `GigabitEthernet0`（`{prefix}0` 命名式没有 `{n}`，编号被丢掉）。
    "securityappliance": "firewall",
    "merakiserver": "server",
    # 第十四轮：无线
    "accesspoint": "ap",
    "lightweightaccesspoint": "ap",
    "wirelessenddevice": "ap",
    "wirelesslancontroller": "wlc",
    "networkcontroller": "wlc",
    "wirelessrouter": "wireless_router",
    "wirelessrouternewgeneration": "wireless_router",
    "homegateway": "wireless_router",
    # 第十四轮：哑设备
    "hub": "hub",
    "repeater": "repeater",
    "bridge": "repeater",
    "sniffer": "repeater",
    # 未纳入本轮的设备（保留在表里是为了"已知但不支持"与"完全不认识"可区分，
    # 报错信息能说清是哪一种）。这些类别的模板未入库。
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
