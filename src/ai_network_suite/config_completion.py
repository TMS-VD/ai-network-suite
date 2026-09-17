"""配置**合理推测补全**：LLM 漏掉的"必需件"由确定性代码补齐。

为什么需要这个模块（能力测试的实测结论）
----------------------------------------
用户给的测试方案是"预设完整拓扑 + 专业提示词作对照，再逐级简化提示词"。
实机三档跑下来的结果是：

======================  ======  ======  ======
指标                    L1 专业  L2 中    L3 极简
======================  ======  ======  ======
设备 / 链路             10/11   10/11   10/11
角色 / VLAN / 双上行冗余  全对    全对    全对
违规连线 / 型号 / 端口     全对    全对    全对
**DHCP 地址池**          **无**  **无**  **无**
**ip helper-address**    **无**  **无**  **无**
**Loopback（公网模拟）**   **无**  **无**  **无**
======================  ======  ======  ======

结论很清楚：**结构性要求（哪怕提示词只写 19 个字）模型都能做对**，
因为提示词里有硬规则；而**"用户没说的必需件"一个都没补**——
连 L1 明确写了"要有 DHCP 与 DNS 服务"都没落地。后果是致命的：
PC 的 config 是空的（按设计"通过 DHCP 获取"），但**全网没有任何 DHCP 池**，
于是仿真里没有一台 PC 能拿到 IP，功能②"让全网互通"的要求根本达不到。

对策：不指望提示词（提示词已加强，但**确定性代码才是保证**）。
这里按"缺什么补什么"的原则补齐，并且：

* **幂等**：已经配了就跳过（不覆盖模型自己的方案）；
* **一致**：DHCP 池的网关与 ``interface VlanN`` 的地址取同一份数据源，
  不会出现"池里网段和 SVI 不是一个网段"这种互不通的配置；
* **可解释**：每次补齐都产出一条 warning，用户能看到"程序替你补了什么"。
"""

from __future__ import annotations

import re
from typing import Any

from . import roles

__all__ = [
    "complete_spec_configs",
    "extract_svi_networks",
    "find_server_ip",
    "host_vlans",
    "synthesize_server_config",
]

_SVI_RE = re.compile(r"^interface\s+Vlan(\d+)$", re.IGNORECASE)
_IP_RE = re.compile(r"^ip\s+address\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)$", re.IGNORECASE)
_ACCESS_VLAN_RE = re.compile(r"^switchport\s+access\s+vlan\s+(\d+)$", re.IGNORECASE)
_DHCP_POOL_RE = re.compile(r"^ip\s+dhcp\s+pool\b", re.IGNORECASE)
_HELPER_RE = re.compile(r"^ip\s+helper-address\b", re.IGNORECASE)
_LOOPBACK_RE = re.compile(r"^interface\s+Loopback\s*\d*$", re.IGNORECASE)

#: 终端设备的类型
_TERMINALS = frozenset({"pc", "server"})

#: 每个 LAN 的 DHCP 池名（VLAN 号 -> 池名），保持可读且稳定
_POOL_PREFIX = "VLAN"


def extract_svi_networks(cfg_lines: list[str]) -> dict[int, tuple[str, str]]:
    """从一台设备的配置里提取 ``{VLAN 号: (网关IP, 掩码)}``。

    只认 ``interface VlanN`` 紧跟 ``ip address A.B.C.D MASK`` 的形态——
    这正是本项目生成的 SVI 写法（实测输出为 ``interface Vlan10``）。
    """
    out: dict[int, tuple[str, str]] = {}
    current: int | None = None
    for raw in cfg_lines:
        line = str(raw).strip()
        m = _SVI_RE.match(line)
        if m:
            current = int(m.group(1))
            continue
        if line.lower().startswith("interface "):
            current = None  # 离开 SVI 段
            continue
        if current is None:
            continue
        m = _IP_RE.match(line)
        if m:
            out[current] = (m.group(1), m.group(2))
    return out


def host_vlans(spec: dict[str, Any]) -> set[int]:
    """拓扑里"终端真正落在哪些 VLAN"（由接入端口的 access vlan 推断）。"""
    vlans: set[int] = set()
    for dev in spec.get("devices") or []:
        if str(dev.get("type", "")).lower() != "switch":
            continue
        for raw in dev.get("config") or []:
            m = _ACCESS_VLAN_RE.match(str(raw).strip())
            if m:
                vlans.add(int(m.group(1)))
    return vlans


def _find_l3_device(spec: dict[str, Any]) -> dict[str, Any] | None:
    """找出承载 SVI 的那台三层设备（优先有 ``interface Vlan`` 的）。"""
    best: dict[str, Any] | None = None
    best_vlans = 0
    for dev in spec.get("devices") or []:
        vlans = len(extract_svi_networks(list(dev.get("config") or [])))
        if vlans > best_vlans:
            best, best_vlans = dev, vlans
    return best


def find_server_ip(spec: dict[str, Any]) -> str | None:
    """内网 Server 的 IP：优先从**已有配置**里取，其次按约定合成。"""
    for dev in spec.get("devices") or []:
        if str(dev.get("type", "")).lower() != "server":
            continue
        for raw in dev.get("config") or []:
            text = str(raw)
            if text.strip().startswith("!"):
                m = re.search(r"IP\s+(\d+\.\d+\.\d+\.\d+)", text)
                if m:
                    return m.group(1)
                continue
            m = _IP_RE.match(text.strip())
            if m:
                return m.group(1)
    return None


def _port_vlan_map(spec: dict[str, Any]) -> dict[tuple[str, str], int]:
    """``{(设备名, 端口名小写): VLAN}``——从各交换机 access 口配置反查。"""
    out: dict[tuple[str, str], int] = {}
    for dev in spec.get("devices") or []:
        if str(dev.get("type", "")).lower() != "switch":
            continue
        name = str(dev.get("name") or "")
        current: str | None = None
        for raw in dev.get("config") or []:
            line = str(raw).strip()
            m = re.match(r"^interface\s+(\S+)$", line, re.IGNORECASE)
            if m:
                current = m.group(1)
                continue
            m = _ACCESS_VLAN_RE.match(line)
            if m and current:
                out[(name, current.lower())] = int(m.group(1))
    return out


def _server_actual_vlan(spec: dict[str, Any]) -> int | None:
    """服务器**实际接在**哪个 VLAN：顺着链路找到交换机端口，再查该端口的 access vlan。

    为什么不直接取"最小 VLAN 号"：本模块第一版就是这么干的，结果在用例里把服务器
    地址放进了 VLAN 10——而它物理上接在别处。地址放错网段，服务器与主机就不在同一个
    广播域，DHCP/DNS 全都不通，偏偏配置**看起来**是齐的，属于最难排查的那类问题。
    """
    servers = {
        str(d.get("name"))
        for d in spec.get("devices") or []
        if str(d.get("type", "")).lower() == "server"
    }
    if not servers:
        return None
    portmap = _port_vlan_map(spec)
    for link in spec.get("links") or []:
        src, dst = str(link.get("src")), str(link.get("dst"))
        pairs = ((src, dst, link.get("dst_port")), (dst, src, link.get("src_port")))
        for near, far, port in pairs:
            if near not in servers:
                continue
            vlan = portmap.get((far, str(port or "").lower()))
            if vlan is not None:
                return vlan
    return None


def _server_networks(spec: dict[str, Any], l3: dict[str, Any] | None) -> list[tuple[int, str]]:
    """服务器可落的 ``(VLAN, 网段前缀)`` 列表，**优先按实际接线**判断。

    优先级：① 顺着链路推出的实际 VLAN → ② VLAN 30（项目约定）→ ③ 最大的 VLAN 号。
    合成地址取该网段的 **.254**（本项目文档一直写的约定），网关是 SVI 的 .1。
    """
    if l3 is None:
        return [(0, "192.168.30")]
    svlan = extract_svi_networks(list(l3.get("config") or []))
    if not svlan:
        return [(0, "192.168.30")]
    actual = _server_actual_vlan(spec)
    if actual is not None and actual in svlan:
        pref = [actual]
    elif 30 in svlan:
        pref = [30]
    else:
        pref = sorted(svlan, reverse=True)
    return [(v, ".".join(svlan[v][0].split(".")[:3])) for v in pref]


def synthesize_server_config(dev: dict[str, Any], vlan: int, net: str) -> list[str]:
    """给 Server 生成"CPT 图形界面"静态地址说明（项目一贯的 Server 处理方式）。

    为什么必须合成（能力测试实测）：三档提示词下 **SRV1 的 config 全是空的**，
    于是"内网有 DHCP/DNS 服务器"这句话在产物里**没有任何载体**——
    DHCP 池没法指向它、``ip helper-address`` 也无从写起，功能②的"全网互通"
    因此不可能成立。这里按文档既有的约定（.254 / 网关 .1）补出静态地址，
    并明确写出 CPT 的操作路径（Server 的地址要在图形界面里设，不是 CLI）。
    """
    return [
        f"! {dev.get('name')} 配置步骤（CPT 图形界面，无需 CLI）：",
        f"! ① Desktop → IP Configuration 选 Static：IP {net}.254 / 子网掩码 255.255.255.0 / "
        f"网关 {net}.1 / DNS 8.8.8.8",
        "! ② Services → DHCP：可在此启用服务器自带的地址池（本拓扑已在三层设备上配了池，"
        "保持关闭也可以）",
        "! ③ Services → DNS：如需内网域名解析，在此添加记录",
    ]


def _has_server_static(dev: dict[str, Any]) -> bool:
    for raw in dev.get("config") or []:
        text = str(raw)
        if text.strip().startswith("!") and re.search(r"IP\s+\d+\.\d+\.\d+\.\d+", text):
            return True
        if _IP_RE.match(text.strip()):
            return True
    return False


def _has_hosts_on(spec: dict[str, Any], vlan: int) -> bool:
    """该 VLAN 是否真的有终端（接入端口划入过它，或存在 pc/server 设备）。"""
    if vlan in host_vlans(spec):
        return True
    return any(str(d.get("type", "")).lower() in _TERMINALS for d in spec.get("devices") or [])


#: 服务端配置里的"已补全"标记：用它判断"这份 spec 已经被补全过"，
#: 使整函数**完全幂等**（配置不重复、**说明也不重复**）。
_COMPLETION_MARK = "配置步骤（CPT 图形界面，无需 CLI）"


def _has_pool_for(cfg: list[str], pool_name: str) -> bool:
    """该池名是否已存在（大小写不敏感，允许模型自己起同名池）。"""
    pattern = re.compile(rf"^ip\s+dhcp\s+pool\s+{re.escape(pool_name)}\s*$", re.IGNORECASE)
    return any(pattern.match(str(line).strip()) for line in cfg)


def _has_pool_for_network(cfg: list[str], network: str) -> bool:
    """是否已有**别的名字**的池覆盖了同一个网段。

    为什么不能只看池名：模型自己也写 DHCP 时完全可能用 ``POOL_OFFICE`` 这种名字，
    只比名字就会重复下发同一网段的两个池——IOS 上后一个池会与前面冲突，
    而且两者的 ``default-router`` 可能不一致，排查起来极其费劲。
    """
    pattern = re.compile(rf"^network\s+{re.escape(network)}\s+\S+", re.IGNORECASE)
    return any(pattern.match(str(line).strip()) for line in cfg)


def _has_excluded(cfg: list[str], gateway: str) -> bool:
    """该网关是否已被排除（``ip dhcp excluded-address <gw>``）。"""
    pattern = re.compile(rf"^ip\s+dhcp\s+excluded-address\s+{re.escape(gateway)}\b", re.IGNORECASE)
    return any(pattern.match(str(line).strip()) for line in cfg)


def _iface_names(cfg: list[str]) -> list[str]:
    """配置里出现过的接口名（按出现顺序）。"""
    return re.findall(r"^interface\s+(\S+)$", "\n".join(str(x) for x in cfg), re.IGNORECASE | re.M)


def _iface_of_nexthop(cfg: list[str], nexthop: str) -> str | None:
    """下一跳（接口名或 IP）所在的接口。接口名直接返回；IP 则回查配在哪个接口上。"""
    if not nexthop:
        return None
    if nexthop in _iface_names(cfg):
        return nexthop
    current: str | None = None
    for raw in cfg:
        line = str(raw).strip()
        m = re.match(r"^interface\s+(\S+)$", line, re.IGNORECASE)
        if m:
            current = m.group(1)
            continue
        m = re.match(r"^ip\s+address\s+(\d+\.\d+\.\d+\.\d+)\s+\S+$", line, re.IGNORECASE)
        if m and current and _same_subnet(m.group(1), nexthop):
            return current
    return None


def _looks_private(ip: str) -> bool:
    """是否是 RFC1918 私网地址（内网侧接口的判据）。"""
    parts = ip.split(".")
    if len(parts) != 4:
        return False
    try:
        a, b = int(parts[0]), int(parts[1])
    except ValueError:
        return False
    return a == 10 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168)


def _same_subnet(a: str, b: str) -> bool:
    """极简同网段判断：本项目内网都是 /24（及 WAN 的 /30），按前三段比即可。"""
    try:
        return ".".join(a.split(".")[:3]) == ".".join(b.split(".")[:3])
    except Exception:  # 输入畸形时不猜（不把畸形当"同网段"）
        return False


def _firewall_datapath(cfg: list[str]) -> tuple[str | None, str | None]:
    """从防火墙配置推断 ``(inside 接口, outside 接口)``；推不出来返回 ``(None, None)``。

    优先相信模型自己写的 ``ip nat inside`` / ``ip nat outside`` 标注；
    没有标注时用**路由**反推：内网网段静态路由那一侧是 inside，
    默认路由那一侧是 outside。
    """
    inside: str | None = None
    outside: str | None = None
    current: str | None = None
    for raw in cfg:
        line = str(raw).strip()
        m = re.match(r"^interface\s+(\S+)$", line, re.IGNORECASE)
        if m:
            current = m.group(1)
            continue
        low = line.lower()
        if low == "ip nat inside" and current:
            inside = current
        elif low == "ip nat outside" and current:
            outside = current
    if inside and outside:
        return inside, outside

    ifaces = _iface_names(cfg)
    for raw in cfg:
        m = re.match(
            r"^ip\s+route\s+192\.168\.\d+\.0\s+\S+\s+(\S+)$", str(raw).strip(), re.IGNORECASE
        )
        if m and inside is None:
            inside = _iface_of_nexthop(cfg, m.group(1))

    # 还没有 inside：用"内网网段的接口 IP"推断。
    # 为什么需要（能力测试实测）：防火墙**只有默认路由**时（内网回程路由本就该由我们补），
    # 上面按"回程路由"找 inside 会全军覆没——而 inside 完全可以由接口地址认出来
    # （192.168.x / 10.x 是内网侧）。没有这条兜底，NAT 在该场景下会被整段跳过，
    # 形成"要补回程路由才能补 NAT、要补 NAT 才能补回程路由"的死结。
    if inside is None:
        current = None
        for raw in cfg:
            line = str(raw).strip()
            m = re.match(r"^interface\s+(\S+)$", line, re.IGNORECASE)
            if m:
                current = m.group(1)
                continue
            m = re.match(r"^ip\s+address\s+(\d+\.\d+\.\d+\.\d+)\s+\S+$", line, re.IGNORECASE)
            if m and current and _looks_private(m.group(1)):
                inside = current
                break

    for raw in cfg:
        m = re.match(
            r"^ip\s+route\s+0\.0\.0\.0\s+0\.0\.0\.0\s+(\S+)$", str(raw).strip(), re.IGNORECASE
        )
        if m and outside is None:
            outside = _iface_of_nexthop(cfg, m.group(1))
    if not inside or not outside or inside not in ifaces or outside not in ifaces:
        return None, None
    return inside, outside


def _inside_gateway(cfg: list[str], inside: str) -> str | None:
    """inside 侧对端网关：沿用已有回程路由的下一跳，否则取该接口网段的 .2。"""
    for raw in cfg:
        m = re.match(
            r"^ip\s+route\s+192\.168\.\d+\.0\s+\S+\s+(\d+\.\d+\.\d+\.\d+)$",
            str(raw).strip(),
            re.IGNORECASE,
        )
        if m:
            return m.group(1)
    current: str | None = None
    for raw in cfg:
        line = str(raw).strip()
        m = re.match(r"^interface\s+(\S+)$", line, re.IGNORECASE)
        if m:
            current = m.group(1)
            continue
        m = re.match(r"^ip\s+address\s+(\d+\.\d+\.\d+)\.\d+\s+\S+$", line, re.IGNORECASE)
        if m and current == inside:
            return f"{m.group(1)}.2"
    return None


def _directly_connected_networks(cfg: list[str]) -> set[str]:
    """配置里**直连**的网段（某接口配了该网段的 IP）。

    为什么要排除它们：给直连网段写静态路由是**错的**——IOS 会优先用直连路由，
    而这条静态路由仍会留在配置里误导审阅者（能力测试实测：FW1 的
    ``ip route 192.168.30.0 255.255.255.0 192.168.30.1`` 就是它自己 Fa0/0 所在网段）。
    """
    nets: set[str] = set()
    current: str | None = None
    for raw in cfg:
        line = str(raw).strip()
        m = re.match(r"^interface\s+(\S+)$", line, re.IGNORECASE)
        if m:
            current = m.group(1)
            continue
        m = re.match(
            r"^ip\s+address\s+(\d+\.\d+\.\d+)\.\d+\s+(\d+\.\d+\.\d+)\.\d+$", line, re.IGNORECASE
        )
        if m and current:
            nets.add(f"{m.group(1)}.0")
    return nets


def _ensure_firewall_nat(dev: dict[str, Any], svlan_nets: list[str], warnings: list[str]) -> None:
    """给防火墙补 NAT（overload）+ 回程静态路由 + inside/outside 标注。

    为什么补：功能② 的提示词早就写着"若设备扮演防火墙角色…必须配置 NAT"
    （见 ``TOPO_SYSTEM_PROMPT`` 第 11 条），但**极简需求下模型一次都没配**
    （能力测试 L3 档 NAT / access-list 两项全缺）——而 NAT 正是"内网能上外网"的
    唯一通路，缺了它整个拓扑只能内网互访。
    """
    cfg: list[str] = dev["config"]
    text = "\n".join(str(x) for x in cfg)
    if re.search(r"ip\s+nat\s+inside\s+source", text, re.IGNORECASE):
        return  # 已经有了，不动模型自己的方案
    inside, outside = _firewall_datapath(cfg)
    if not inside or not outside:
        return  # 推不出数据路径就不猜（宁可少补，也不写错）

    nets = svlan_nets or ["192.168.1.0"]

    # ① 在 inside/outside 接口上标注（NAT 生效的前提）
    rebuilt: list[str] = []
    current: str | None = None
    marked: set[str] = set()
    for raw in cfg:
        line = str(raw)
        rebuilt.append(line)
        m = re.match(r"^interface\s+(\S+)$", line.strip(), re.IGNORECASE)
        if m:
            current = m.group(1)
            continue
        if re.match(r"^ip\s+address\s+\S+\s+\S+$", line.strip(), re.IGNORECASE):
            if current == inside and "inside" not in marked:
                rebuilt.append("ip nat inside")
                marked.add("inside")
            elif current == outside and "outside" not in marked:
                rebuilt.append("ip nat outside")
                marked.add("outside")
    # ② ACL + overload 放在配置尾部（IOS 里顺序不敏感）
    rebuilt += [f"access-list 1 permit {net} 0.0.0.255" for net in nets]
    rebuilt.append(f"ip nat inside source list 1 interface {outside} overload")
    # ③ 回程静态路由：内网各网段经 inside 侧网关
    #    **排除直连网段**——能力测试实测抓到过这个错：给 FW1 自己 Fa0/0 所在的
    #    192.168.30.0 也写了一条静态路由，IOS 会优先直连路由，这条纯属误导。
    gw = _inside_gateway(rebuilt, inside)
    if gw:
        direct = _directly_connected_networks(rebuilt)
        have = set(
            re.findall(
                r"^ip\s+route\s+(\d+\.\d+\.\d+\.0)",
                "\n".join(str(x) for x in rebuilt),
                re.IGNORECASE | re.M,
            )
        )
        for net in nets:
            if net in have or net in direct:
                continue
            rebuilt.append(f"ip route {net} 255.255.255.0 {gw}")
            have.add(net)
    cfg[:] = rebuilt

    warnings.append(
        f"已为你补全 {dev.get('name')} 的 NAT：access-list 1 放行 {('、'.join(nets))}，"
        f"{inside} 标 ip nat inside、{outside} 标 ip nat outside、"
        f"ip nat inside source list 1 interface {outside} overload"
        + (f"，并补回程静态路由指向 {gw}" if gw else "")
        + "。没有它内网只能互访、无法上外网。"
    )


def _already_completed(spec: dict[str, Any]) -> bool:
    """这份 spec 是否已经被本模块补全过（按标记注释判断）。"""
    for dev in spec.get("devices") or []:
        for raw in dev.get("config") or []:
            if _COMPLETION_MARK in str(raw):
                return True
    return False


def complete_spec_configs(spec: dict[str, Any]) -> dict[str, Any]:
    """对拓扑规格做"必需件"补全，返回**新的** spec（不改写入参）。

    补四类（前两类是实测缺失率 100% 的项）：

    1. **Server 静态地址**：内网 Server 的 config 为空时，按约定补出 ``.254/24``
       与 CPT 图形界面操作说明——否则"有 DHCP/DNS 服务器"在产物里没有载体。
    2. **DHCP 地址池**：终端所落的每个 VLAN 都要有池，网关取自该 VLAN 的 SVI 地址；
       并补 ``ip dhcp excluded-address <网关>``（否则网关地址也会被发出去）。
    3. **ip helper-address**：存在内网 Server 时，在每个终端 VLAN 的 SVI 下指向它。
    4. **Loopback**：出口设备缺 Loopback0 时补 8.8.8.8/32（模拟公网地址）。

    幂等性（本模块第一版在这里翻过车：跑两次 DHCP 池从 3 个变 6 个）：
    所有"要不要补"的判断都基于**当前正在累积的配置**，而不是函数入口时的快照。
    """
    # 浅拷贝足够：只动 config 列表（每个设备新建列表）
    devices = []
    for dev in spec.get("devices") or []:
        new_dev = dict(dev)
        new_dev["config"] = list(dev.get("config") or [])
        devices.append(new_dev)
    out: dict[str, Any] = dict(spec)
    out["devices"] = devices
    warnings = [str(w) for w in (spec.get("warnings") or [])]

    if _already_completed(out):
        # 已经补过：原样返回（配置与说明都不重复），保持完全幂等
        return out

    l3 = _find_l3_device(out)

    # ---- 1) Server 静态地址（先做：DHCP/helper 都要引用它）----
    server_dev = next((d for d in devices if str(d.get("type", "")).lower() == "server"), None)
    server_ip: str | None = find_server_ip(out)
    if server_dev is not None and not server_ip:
        nets = _server_networks(out, l3)
        vlan, net = nets[0]
        server_dev["config"] = synthesize_server_config(server_dev, vlan, net)
        server_ip = f"{net}.254"
        label = f"VLAN{vlan}" if vlan else "默认网段"
        warnings.append(
            f"已为你补全 {server_dev.get('name')} 的静态地址 {server_ip}/24（{label}）："
            "原产物里 Server 的配置是空的，导致 DHCP/helper 无处可指。"
        )
    elif server_ip and server_dev is not None and not _has_server_static(server_dev):
        server_dev["config"] = synthesize_server_config(
            server_dev, 0, ".".join(server_ip.split(".")[:3])
        )

    # ---- 2/3) DHCP 池与 helper（都作用在三层设备上）----
    if l3 is not None:
        cfg: list[str] = l3["config"]
        svlan = extract_svi_networks(cfg)
        terminals_vlans = sorted(v for v in svlan if _has_hosts_on(out, v))
        dns = server_ip or "8.8.8.8"

        for vlan in terminals_vlans:
            gw, mask = svlan[vlan]
            pool_name = f"{_POOL_PREFIX}{vlan}"
            network = f"{'.'.join(gw.split('.')[:3])}.0"
            # 幂等判据（两级）：
            # ① 同名池已存在 → 跳过；
            # ② **别的名字**的池已覆盖同一网段 → 也跳过（避免同一网段下发两个池）。
            # 只看"有没有任何池"是不够的——模型可能只给了一个 VLAN 的池，
            # 那其余 VLAN 的终端仍然拿不到地址，必须逐个 VLAN 判断。
            if _has_pool_for(cfg, pool_name) or _has_pool_for_network(cfg, network):
                continue
            # excluded-address 每个网段一条，同样按网关判重
            if not _has_excluded(cfg, gw):
                cfg.append(f"ip dhcp excluded-address {gw}")
            cfg += [
                f"ip dhcp pool {pool_name}",
                f"network {'.'.join(gw.split('.')[:3])}.0 {mask}",
                f"default-router {gw}",
                f"dns-server {dns}",
                "exit",
            ]
            warnings.append(
                f"已为你补全 DHCP：在 {l3.get('name')} 上新增地址池 {pool_name}"
                f"（网段 {'.'.join(gw.split('.')[:3])}.0 {mask}，网关 {gw}，DNS {dns}）。"
                "模型没给主机配置时，这是让 PC 真能拿到 IP 的关键。"
            )

        # helper-address：有内网 Server 时逐 SVI 补（已存在的跳过）
        if server_ip:
            rebuilt: list[str] = []
            current_vlan: int | None = None
            pending_ip_seen = False
            inserted: list[int] = []
            for raw in cfg:
                line = str(raw)
                m = _SVI_RE.match(line.strip())
                if m:
                    current_vlan = int(m.group(1))
                    pending_ip_seen = False
                    rebuilt.append(line)
                    continue
                if line.strip().lower().startswith("interface "):
                    current_vlan = None
                    pending_ip_seen = False
                    rebuilt.append(line)
                    continue
                if current_vlan in terminals_vlans:
                    if _HELPER_RE.match(line.strip()):
                        pending_ip_seen = False  # 已有 helper，不再补
                        rebuilt.append(line)
                        continue
                    if _IP_RE.match(line.strip()) and not pending_ip_seen:
                        rebuilt.append(line)
                        rebuilt.append(f"ip helper-address {server_ip}")
                        inserted.append(current_vlan)
                        pending_ip_seen = True
                        continue
                rebuilt.append(line)
            if inserted:
                cfg[:] = rebuilt
                warnings.append(
                    f"已为你补全 DHCP 中继：在 {l3.get('name')} 的 "
                    f"{('、'.join(f'VLAN{v}' for v in inserted))} SVI 上加入 "
                    f"ip helper-address {server_ip}（指向内网 DHCP/DNS 服务器）。"
                )

    # ---- 4) 出口设备的 Loopback + 防火墙的 NAT ----
    svlan_nets: list[str] = []
    if l3 is not None:
        for _vlan, (gw, _mask) in sorted(extract_svi_networks(l3["config"]).items()):
            net = ".".join(gw.split(".")[:3]) + ".0"
            if net not in svlan_nets:
                svlan_nets.append(net)

    for dev in devices:
        dtype = str(dev.get("type", "")).lower()
        name = str(dev.get("name") or "")

        # 防火墙：补 NAT（能上外网的关键）
        if roles.is_firewall(name) and dtype == "router":
            _ensure_firewall_nat(dev, svlan_nets, warnings)

        if dtype != "router":
            continue
        if not require_loopback(name):
            continue
        if _LOOPBACK_RE.search("\n".join(str(x) for x in dev["config"])):
            continue
        dev["config"] = [
            "interface Loopback0",
            "ip address 8.8.8.8 255.255.255.255",
            "exit",
            *dev["config"],
        ]
        warnings.append(f"已为你补全 {name} 的 Loopback0（8.8.8.8/32，模拟公网可达地址）。")

    if warnings:
        out["warnings"] = warnings
    return out


def require_loopback(name: str) -> bool:
    """出口/公网设备才需要 Loopback（沿用既有的边界判定，避免又写一份正则）。"""
    return roles.is_edge(name)
