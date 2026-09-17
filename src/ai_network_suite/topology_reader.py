"""拓扑读取层：Cisco Packet Tracer 的 .pkt 文件 -> LLM 可读的拓扑摘要。

对应项目设计调整（读取保存出的拓扑文件，让 LLM 基于拓扑 + 自然语言生成设备配置）：

  1. .pkt（二进制、加密混淆）→ 使用 vendored 的 Unpacket（tools/unpacket，MIT）
     完整复现 Packet Tracer 的加密/混淆流程，还原为原始 XML；
  2. XML → 结构化数据（设备、端口、IP、连接）；
  3. 结构化数据 → 紧凑的、LLM 友好的拓扑摘要文本（作为 System Prompt 的一部分）。

端口名策略：LINK 中引用的端口名（如 FastEthernet0/1）是权威来源；
带 IP/子网信息的端口按设备类型启发式命名；未匹配的 LINK 端口自愈补入
设备端口列表，保证摘要中的连接信息始终准确。
"""

from __future__ import annotations

import os
import re
import xml.etree.ElementTree as ET
from typing import Any

from defusedxml.common import DefusedXmlException

from . import capabilities, pkt_crypto, xml_safe
from .pkt_crypto import decrypt_pkt_bytes

#: 端口类型 -> Cisco 端口名前缀。
#:
#: 第十四轮起**不再**在本文件维护：真源搬到 :mod:`ai_network_suite.capabilities`
#: （`LINK_ELECTRICAL_PREFIX`），因为端口命名要同时被本模块、`nlp_parser` 的
#: 模板端口索引、以及能力登记表使用，三处各存一份必然失同步。
#:
#: 兼容保留这个名字：外部/测试若直接引用 `_PORT_PREFIX` 仍可用。
_PORT_PREFIX = capabilities.LINK_ELECTRICAL_PREFIX


#: 单个拓扑文件的大小上限（字节）。
#: 为什么需要：``.pkt`` 是压缩+加密容器，解密是纯 Python 实现（实测约 176 KB/s），
#: 且 vendored 解密路径会**先全量解压再切片**，因此一个 130 KB 的合法密文可以膨胀成
#: 128 MB（放大 1000 倍）。没有上限时一个几十 MB 的恶意/损坏文件就能把进程打爆
#: （对抗式复核 A3 实测）。
#: 值取自 :data:`pkt_crypto.MAX_PKT_FILE_BYTES`，使 ``.pkt`` 的所有入口共用同一个数字。
_MAX_TOPOLOGY_FILE_BYTES = pkt_crypto.MAX_PKT_FILE_BYTES


def decrypt_pkt_to_xml(pkt_path: str) -> str:
    """读取 .pkt 文件并解密为 XML 文本。

    Raises:
        ValueError: 文件超过 :data:`_MAX_TOPOLOGY_FILE_BYTES`（拒绝解压炸弹），
            或底层解密失败（格式不匹配/损坏）。
    """
    try:
        size = os.path.getsize(pkt_path)
    except OSError:
        size = 0
    if size > _MAX_TOPOLOGY_FILE_BYTES:
        raise ValueError(
            f"拓扑文件过大（{size / 1024 / 1024:.1f} MB，上限 "
            f"{_MAX_TOPOLOGY_FILE_BYTES // 1024 // 1024} MB）：已拒绝读取，"
            "以免解压后耗尽内存。请确认文件来自可信来源且未损坏。"
        )
    with open(pkt_path, "rb") as f:
        data = f.read()
    return decrypt_pkt_bytes(data)


def _category(device_type: str) -> str:
    """把 CPT 设备类型归类为 switch / router / pc / server / other。

    第十四轮起改为委托 :func:`capabilities.classify`：类别集合扩到
    switch/router/firewall/wlc/ap/wireless_router/hub/repeater/pc/server，
    但本函数的**旧契约**（4 类 + other）必须保持，因为 `configurable` 与
    下游 `config_*` 模块都是按这 4 类分派的。

    映射规则：
      * 交换机（含三层）→ ``switch``；
      * 路由器 / **防火墙** / **无线路由器** → ``router``
        （都给 IOS 式接口与静态路由，配置生成走同一条路）；
      * 主机类 → ``pc``；服务器类 → ``server``；
      * 无线控制器 → ``server``（它有管理 IP、要进地址规划，但不跑交换/路由配置）；
      * 纯哑设备（集线器/网桥/中继器/嗅探器/AP）→ ``other``（不生成配置）。
    """
    key = capabilities.classify(device_type)
    if key in ("switch", "router", "pc", "server"):
        return key
    if key in ("firewall", "wireless_router"):
        return "router"
    if key == "wlc":
        return "server"
    return "other"


def _derive_port_name(device_type: str, port_type: str, counter: dict[str, int]) -> str:
    """按设备类型与电气类型推导端口名；**不是链路端点则返回空串**。

    第十四轮重写。三条规则各有来历：

    1. **未知/非链路电气类型返回空串**。旧实现一律返回 `Port0/N`，于是一个蓝牙口、
       一个无线口、一个空 WIC 槽都会得到一个"看着像端口"的假名字；它还会通过
       `_PORT_SYNTAX` 之外的一切检查（第十四轮实测：设备库 192 台设备里
       *未知*电气类型共 149 个）。返回空串让调用方明确丢弃。

    2. **命名式与起始序号取自** :data:`capabilities.DEVICE_CLASSES`。以前是散在
       本函数里的 `if t in ("switch", …)`，加上 `MultiLayerSwitch` 那一轮就已经
       出过一次"`FastEthernet0` 少个 `0/`"的事故——分散判断就是会漏。

    3. **序号分两种**：交换机/路由器/防火墙/机箱式设备跨电气类型**累加**
       （真机 829 是 `FastEthernet0/0..3` 后接 `GigabitEthernet0/4`），纯主机
       按同前缀各自计数（`FastEthernet0`、`GigabitEthernet0`）。

    Args:
        device_type: `DEVICE/ENGINE/TYPE` 的文本（如 `MultiLayerSwitch`）。
        port_type: `PORT/TYPE` 的电气类型（如 `eCopperFastEthernet`）。
        counter: 调用方持有的计数器（会被就地更新）。约定：键 `""` 存全局序号，
            其余键存各前缀序号。调用方只需传一个空 dict。
    """
    cls = capabilities.device_class(device_type)
    if cls is None:
        return ""
    prefix = capabilities.electrical_prefix(port_type)
    if not prefix:
        return ""  # 非链路端点（无线/蓝牙/同轴/电话线/空槽）

    if cls.key in capabilities.GLOBAL_INDEX_CLASSES:
        n = counter.get("", 0)
        counter[""] = n + 1
    else:
        n = counter.get(prefix, 0)
        counter[prefix] = n + 1
    return cls.interface.format(prefix=prefix, n=n + cls.first_index)


def parse_topology_xml(xml_text: str) -> dict[str, Any]:
    """解析拓扑 XML，返回结构化数据。

    Returns:
        {
          "version": str,
          "devices": [
            {"index": int, "name": str, "type": str, "model": str,
             "category": str, "ports": [{"name","ip","subnet","mac"}]}
          ],
          "links": [{"src": {"device": int, "port": str}, "dst": {"device": int, "port": str}}],
        }
    Raises:
        ValueError: XML 结构无法解析，或检测到危险的 XML 构造（实体膨胀 / 外部实体）。
    """
    try:
        root = xml_safe.fromstring(xml_text)
    except ET.ParseError as exc:
        raise ValueError(f"拓扑文件 XML 解析失败（文件可能损坏或不是 .pkt/.xml）: {exc}") from exc
    except DefusedXmlException as exc:
        # 用户提供的文件里出现实体展开/外部实体等构造：直接拒绝并说明原因
        raise ValueError(f"拓扑文件包含被安全策略拒绝的 XML 构造（实体/外部实体）: {exc}") from exc
    version = (root.findtext("VERSION") or "").strip()

    devices: list[dict[str, Any]] = []
    device_elements: list[ET.Element] = []
    ref_map: dict[str, int] = {}  # save-ref-id -> 设备索引（8.2 格式）
    for idx, dev_el in enumerate(root.findall(".//NETWORK/DEVICES/DEVICE")):
        engine = dev_el.find("ENGINE")
        type_el = engine.find("TYPE") if engine is not None else None
        model = type_el.get("model", "") if type_el is not None else ""
        dtype = (type_el.text or "").strip() if type_el is not None else ""
        name_el = engine.find("NAME") if engine is not None else None
        name = (name_el.text or f"Device{idx}").strip() if name_el is not None else f"Device{idx}"
        cat = _category(dtype)

        # 8.2 格式：设备体内存 <SAVE_REF_ID>save-ref-id:<数字></SAVE_REF_ID>，LINK 用它引用设备
        ref_id = ""
        ref_el = dev_el.find(".//SAVE_REF_ID")
        if ref_el is not None and ref_el.text:
            ref_id = ref_el.text.strip()
            if ref_id.startswith("save-ref-id:"):
                ref_id = ref_id[len("save-ref-id:") :]
            if ref_id:
                ref_map[ref_id] = idx

        # 端口：先给全部 PORT 元素按类型/顺序命名（保证命名序号正确），
        # 再只保留有 IP/子网信息量的端口（MAC 对配置生成无意义，视为噪声）。
        #
        # 第十四轮：`_derive_port_name` 对非链路端点（无线/蓝牙/同轴/空槽）返回
        # 空串，这里必须显式跳过——否则会以 `name=""` 混进端口列表，
        # 后面 `port_names_by_device` 自愈逻辑会把空名字当成"一个端口"。
        ports: list[dict[str, str]] = []
        counter: dict[str, int] = {}
        for port_el in dev_el.findall(".//PORT"):
            port_type = (port_el.findtext("TYPE") or "").strip()
            pname = _derive_port_name(dtype, port_type, counter)
            if not pname:
                continue
            ip = (port_el.findtext("IP") or "").strip()
            subnet = (port_el.findtext("SUBNET") or "").strip()
            mac = (port_el.findtext("MACADDRESS") or "").strip()
            if ip or subnet:
                ports.append({"name": pname, "ip": ip, "subnet": subnet, "mac": mac})

        # P2：从 RUNNINGCONFIG 提取已有接口 IP（使生成配置时能沿用已有地址规划）
        rc_lines = []
        rc_el = dev_el.find(".//RUNNINGCONFIG")
        if rc_el is not None:
            rc_lines = [(link.text or "").strip() for link in rc_el.findall("LINE")]
        existing_names = {p["name"] for p in ports}
        cur_iface: str | None = None
        for line in rc_lines:
            m = re.match(r"^interface\s+(\S+)$", line)
            if m:
                cur_iface = m.group(1)
                continue
            m = re.match(r"^ip\s+address\s+(\S+)\s+(\S+)$", line)
            if m and cur_iface and cur_iface not in existing_names:
                ports.append({"name": cur_iface, "ip": m.group(1), "subnet": m.group(2), "mac": ""})
                existing_names.add(cur_iface)

        devices.append(
            {
                "index": idx,
                "name": name,
                "type": dtype,
                "model": model,
                "category": cat,
                # 只有 switch/router/pc/server 参与配置生成；配电设备等非网络设备排除
                "configurable": cat in ("switch", "router", "pc", "server"),
                "ref_id": ref_id,
                "ports": ports,
            }
        )
        device_elements.append(dev_el)

    # 连接：LINK/CABLE 中 FROM/TO 可能是整数索引（6.1 格式）或 save-ref-id（8.2 格式）
    def _resolve(ref: str | None, n_devices: int) -> int | None:
        ref = (ref or "").strip()
        if ref.isdigit():
            # 位数预检：Python 3.10 的 int() 对大十进制串是超二次方开销，
            # 一个 4 MB 的 "9"*4000000 能让线程空转一分钟以上（对抗式复核 A4）。
            # 设备索引不可能超过 7 位（一千万台），超出直接视为无效引用。
            if len(ref) > 7:
                return None
            idx = int(ref)
            return idx if 0 <= idx < n_devices else None
        if ref.startswith("save-ref-id:"):
            return ref_map.get(ref[len("save-ref-id:") :])
        return None

    links: list[dict[str, Any]] = []
    for link in root.findall(".//LINK"):
        cable = link.find("CABLE")
        if cable is None:
            continue
        port_els = cable.findall("PORT")
        from_idx = _resolve(cable.findtext("FROM"), len(devices))
        to_idx = _resolve(cable.findtext("TO"), len(devices))
        if from_idx is None or to_idx is None:
            continue
        from_port = (port_els[0].text or "").strip() if len(port_els) > 0 else ""
        to_port = (port_els[1].text or "").strip() if len(port_els) > 1 else ""
        links.append(
            {
                "src": {"device": from_idx, "port": from_port},
                "dst": {"device": to_idx, "port": to_port},
            }
        )

    # 自愈：LINK 引用的端口若不在设备端口列表，补入（保证摘要连接信息准确）
    port_names_by_device: dict[int, set[str]] = {
        d["index"]: {p["name"] for p in d["ports"]} for d in devices
    }
    for conn in links:
        for end in (conn["src"], conn["dst"]):
            idx, pname = end["device"], end["port"]
            if pname and pname not in port_names_by_device[idx]:
                devices[idx]["ports"].append({"name": pname, "ip": "", "subnet": "", "mac": ""})
                port_names_by_device[idx].add(pname)

    return {"version": version, "devices": devices, "links": links}


def build_topology_summary(data: dict[str, Any]) -> str:
    """把结构化拓扑转成紧凑的 LLM 可读摘要文本。"""
    lines: list[str] = []
    devices, links = data["devices"], data["links"]
    lines.append(
        f"【拓扑概览】格式版本 {data.get('version') or '未知'}，设备 {len(devices)} 台，连接 {len(links)} 条。"
    )
    lines.append("【设备列表】")
    for dev in devices:
        port_desc = []
        for p in dev["ports"]:
            info = p["name"]
            if p["ip"]:
                mask = f"/{_mask_to_prefix(p['subnet'])}" if p["subnet"] else ""
                info += f" (IP {p['ip']}{mask})"
            port_desc.append(info)
        suffix = "（非网络设备，不参与配置生成）" if not dev.get("configurable", True) else ""
        lines.append(f"- {dev['name']}（{dev['type']}，型号 {dev['model'] or '未知'}）{suffix}")
        if port_desc:
            lines.append(f"    端口: {'; '.join(port_desc)}")
    lines.append("【连接关系】")
    for link in links:
        src = devices[link["src"]["device"]]
        dst = devices[link["dst"]["device"]]
        lines.append(
            f"- {src['name']}.{link['src']['port']} <-> {dst['name']}.{link['dst']['port']}"
        )
    return "\n".join(lines)


def _mask_to_prefix(subnet: str) -> int:
    """点分十进制掩码 -> 前缀长度（如 255.255.255.0 -> 24）。

    **位数预检是必需的**：CPython 3.10 的 ``int()`` 对超长数字是超二次方开销，
    4 MB 的 ``"9"*4M`` 会让 ``int()`` 空转几十秒，而它持 GIL —— 在 GUI 里
    表现为整个界面冻结且无法取消（第三轮复核 A4 实测：0.5 MB→0.9 s、
    1 MB→4.6 s、2 MB→18.7 s，每次翻倍×4）。掩码点分十进制的合法值最多 3 位，
    因此 >4 位直接视为非法并返回 0（与解析失败同一条路径）。
    """
    try:
        bits = 0
        for octet in subnet.split("."):
            if len(octet) > 4 or not octet.isdigit():
                return 0
            bits += bin(int(octet)).count("1")
        return bits
    except ValueError:
        return 0


def load_topology(path: str) -> tuple[dict[str, Any], str]:
    """按扩展名加载拓扑：.pkt 解密，.xml 直读。返回 (结构化数据, 摘要文本)。

    Raises:
        ValueError: 格式不支持、文件过大、XML 被安全策略拒绝/解析失败、
            或文件不是 UTF-8 文本（错误信息里带上文件名，便于定位）。
    """
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pkt":
        xml_text = decrypt_pkt_to_xml(path)
    elif ext in (".xml",):
        size = os.path.getsize(path) if os.path.exists(path) else 0
        if size > _MAX_TOPOLOGY_FILE_BYTES:
            raise ValueError(
                f"拓扑文件过大（{size / 1024 / 1024:.1f} MB，上限 "
                f"{_MAX_TOPOLOGY_FILE_BYTES // 1024 // 1024} MB）：已拒绝读取。"
            )
        try:
            with open(path, encoding="utf-8") as f:
                xml_text = f.read()
        except UnicodeDecodeError as exc:
            # 原先会抛出 `'utf-8' codec can't decode byte 0xff in position 0`——
            # 用户看不出是哪个文件坏了（对抗式复核 A19）
            raise ValueError(
                f"拓扑文件不是 UTF-8 文本（{os.path.basename(path)}）: {exc}。"
                "若是 Packet Tracer 导出的文件，请改用 .pkt 原文件。"
            ) from exc
    else:
        raise ValueError(f"不支持的拓扑文件格式: {ext}（仅支持 .pkt / .xml）")
    data = parse_topology_xml(xml_text)
    return data, build_topology_summary(data)
