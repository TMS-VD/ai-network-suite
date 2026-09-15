"""核心转换逻辑：标准化 JSON -> Cisco IOS CLI 配置命令。

对应交接文档 PROJ-NET-001 第 3 节 cli_generator.py。
核心入口：generate_cli(data: dict) -> str

缩进规范（检查点 1）：
  0 级（顶格）：enable / configure terminal / end / write memory
  1 级（2 空格）：vlan N / interface <port> / exit
  2 级（4 空格）：name / switchport ... / ip address ... / no shutdown
输出必然包含 exit 与 end。
"""

from __future__ import annotations

import contextlib

from .models import Device, Interface, NetworkTopology, validate_topology

# 缺省网段（检查点 2：用户未指定 IP 网段时自动补全）
DEFAULT_SUBNET = "192.168.1.0/24"
DEFAULT_MASK = "255.255.255.0"
DEFAULT_VLAN = 1

INDENT1 = "  "
INDENT2 = "    "


def _netmask(prefix_len: int) -> str:
    """把 /N 前缀长度转成点分十进制掩码（如 24 -> 255.255.255.0）。"""
    bits = (0xFFFFFFFF << (32 - prefix_len)) & 0xFFFFFFFF
    return ".".join(str((bits >> shift) & 0xFF) for shift in (24, 16, 8, 0))


def _mask_from_ip(ip: str) -> str:
    """从 'a.b.c.d/prefix' 提取掩码；无前缀时按 /24 处理。"""
    if "/" in ip:
        return _netmask(int(ip.split("/", 1)[1]))
    return DEFAULT_MASK


def _host_part(ip: str) -> str:
    """剥离 '/前缀'，只保留主机地址（Cisco `ip address` 不接受前缀写法）。"""
    return ip.split("/", 1)[0]


def _default_ip(index: int) -> str:
    """按顺序生成 192.168.1.x/24 缺省地址（x 从 1 开始）。"""
    return f"192.168.1.{index}/24"


def _owner_of(iface: Interface, topology: NetworkTopology) -> Device:
    """确定接口归属设备：显式 device 字段优先，否则回退第一台交换机。"""
    if iface.device:
        for d in topology.devices:
            if d.name == iface.device:
                return d
        raise ValueError(f"接口 {iface.port} 归属的设备不存在: {iface.device}")
    for d in topology.devices:
        if d.type == "switch":
            return d
    if topology.devices:
        return topology.devices[0]
    raise ValueError("拓扑中没有设备，无法归属接口")


def generate_cli(data: dict) -> str:
    """接收标准化 JSON（符合 models.py 结构），输出 Cisco IOS 配置命令字符串。

    Raises:
        ValueError: 数据校验失败 / 连接引用了不存在的设备 / 接口归属不存在。
    """
    topology = validate_topology(data)
    lines: list[str] = ["enable", "configure terminal"]

    # 0) 连接引用校验
    device_by_name = {d.name: d for d in topology.devices}
    for conn in topology.connections:
        for ref in (conn.src, conn.dst):
            if ref not in device_by_name:
                raise ValueError(f"连接引用了不存在的设备: {ref}")

    # 1) 接口按设备分组；缺失 ip 的接口做防御性补全（检查点 2 第二道保险）
    by_device: dict[str, list[Interface]] = {d.name: [] for d in topology.devices}
    used_hosts: set[int] = set()
    for iface in topology.interfaces:
        ip = iface.ip
        if ip:
            with contextlib.suppress(ValueError, IndexError):
                used_hosts.add(int(ip.split("/", 1)[0].rsplit(".", 1)[1]))
    idx = 1
    for iface in topology.interfaces:
        owner = _owner_of(iface, topology)
        if iface.ip is None:
            while idx in used_hosts:
                idx += 1
            iface.ip = _default_ip(idx)
            used_hosts.add(idx)
            idx += 1
        by_device[owner.name].append(iface)

    # 2) VLAN 去重，生成 vlan 块
    vlan_ids = sorted({i.vlan or DEFAULT_VLAN for i in topology.interfaces})
    emitted_exit = False
    for vid in vlan_ids:
        lines.append(f"{INDENT1}vlan {vid}")
        lines.append(f"{INDENT2}name VLAN_{vid}")
        lines.append(f"{INDENT1}exit")
        emitted_exit = True

    # 3) 每台设备的接口配置
    for device in topology.devices:
        ifaces = by_device[device.name]
        if not ifaces:
            lines.append(f"! {device.name} ({device.type}, no config)")
            continue
        if device.type == "pc":
            # 主机无 IOS CLI：以注释给出建议 IP（CPT 桌面 IP 配置用）
            lines.append(f"! Device: {device.name} (pc, host - 在 CPT 桌面 IP 配置中设置)")
            for iface in ifaces:
                lines.append(f"!   {iface.port}: {iface.ip or 'DHCP'}")
            continue
        lines.append(f"! Device: {device.name} ({device.type})")
        for iface in ifaces:
            lines.append(f"{INDENT1}interface {iface.port}")
            if device.type == "switch":
                lines.append(f"{INDENT2}switchport mode access")
                lines.append(f"{INDENT2}switchport access vlan {iface.vlan or DEFAULT_VLAN}")
            elif device.type == "router":
                # 缺失 IP 的接口已在前面统一补全；此处仅做类型收窄
                ip = iface.ip or _default_ip(1)
                lines.append(f"{INDENT2}ip address {_host_part(ip)} {_mask_from_ip(ip)}")
            lines.append(f"{INDENT2}no shutdown")
            lines.append(f"{INDENT1}exit")
            emitted_exit = True

    # 4) 收尾：保证必含 exit 与 end（检查点 1；空配置时退出空配置模式）
    if not emitted_exit:
        lines.append(f"{INDENT1}exit")
    lines.append("end")
    lines.append("write memory")
    return "\n".join(lines)
