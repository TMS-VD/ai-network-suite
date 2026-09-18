"""拓扑构建器：结构化 JSON -> Cisco Packet Tracer 可打开的 .pkt（逆向方向）。

设计（关键：不让 LLM 直接写 XML）：
  用户自然语言 -> LLM 输出结构化 JSON（设备/连接/配置）
  -> 本模块以真实 CPT 8.2 文件（resources/skeleton_82.pkt）为骨架模板，
     设备元素优先从"模板银行"（resources/templates/<型号>.xml）取用，
     克隆后改写 NAME / SAVE_REF_ID / DEV_ADDR / 坐标 / RUNNINGCONFIG
  -> 重建 LINKS -> 自动为 ISP 设备注入默认路由 -> repacket 加密 -> .pkt

模板银行：从真实 CPT 8.2 文件提取设备元素（collect_templates.py），
保证任意设备型号（Server/ASA/3560…）都能被生成——用户用 CPT 保存一个
含目标设备的 8.2 文件即可扩充设备库。

JSON 规格（spec）：
{
  "devices": [
    {"name": "SW1", "type": "switch", "config": ["hostname SW1", "vlan 10", ...]},
    {"name": "PC1", "type": "pc"}
  ],
  "links": [
    {"src": "SW1", "src_port": "FastEthernet0/1", "dst": "PC1", "dst_port": "FastEthernet0"}
  ]
}

config 为 running-config 内容（hostname/vlan/interface...），会自动剥掉
enable/configure terminal/end/write memory 等模式包装命令。
"""

from __future__ import annotations

import copy
import os
import re
import uuid as _uuid_mod
import xml.etree.ElementTree as ET
from typing import Any

from . import capabilities, layout, paths, pkt_crypto, roles, spec_contract, xml_safe
from .pkt_crypto import decrypt_pkt_bytes, encrypt_xml_bytes

# 路径统一由 paths 模块解析：源码运行与打包运行行为一致。
# 不再使用 os.path.dirname(__file__)——包化后它会指向源码包目录而非仓库根。
_DEFAULT_SKELETON = str(paths.skeleton_path())
_TEMPLATES_DIR = str(paths.templates_dir())

# 物理工作区（PHYSICALWORKSPACE）常量：骨架中定义过的容器链。
# 每台设备必须拥有独立的物理槽 UUID，并在 PHYSICALWORKSPACE 中有对应 NODE，
# 否则 CPT 保存时会写出损坏的物理工作区数据（重开崩溃/空白画布）。
_PW_ROOT_CHAIN = (
    "{1f350a80-0eaa-46c1-9db9-911bf7770134},"
    "{a19cffa7-331c-4348-9d67-986362de9008},"
    "{6be1396f-179b-46b3-8086-a4099a7b96d1},"
    "{7d48e3e9-77c2-40d0-91bb-2e8ab9a377ee}"
)
_PW_DEVICE_CONTAINER = "{bfa606fd-ed19-4e8d-9cb6-d1d7a75be7b6}"

# 支持生成的设备类型 -> 模板银行/骨架中取模板时优先匹配的型号（模糊即可）。
#
# 第十四轮从 4 类扩到 10 类：用户要求"尽可能覆盖常用设备，为后续扩充场景做准备"。
# 新类别的端口命名/可用端口/配置能力都在 `capabilities.DEVICE_CLASSES` 里定义，
# 这里只回答"没指定型号时用哪个模板兜底"。
SUPPORTED_TYPES = (
    "switch",
    "router",
    "firewall",
    "wlc",
    "ap",
    "wireless_router",
    "hub",
    "repeater",
    "pc",
    "server",
)
_TEMPLATE_HINT = {
    "switch": "2960",
    "router": "2811",
    # 兜底型号取"最有代表性的那一台"，不是最便宜的：5505 有 8 个交换口，
    # 够撑起一个企业边界场景；WLC/AP 同理。
    "firewall": "5505",
    "wlc": "WLC-2504",
    "ap": "AccessPoint-PT",
    "wireless_router": "Linksys-WRT300N",
    "hub": "Hub-PT",
    "repeater": "Repeater-PT",
    "pc": "PC-PT",
    "server": "Server-PT",
}


def canonical_model(device_type: str, model_hint: str | None = None) -> str | None:
    """把"用户/模型给的型号"**规范化**为模板银行里真实存在的型号（单一事实源）。

    为什么要它（用户反馈 + 能力测试）：
    提示词、规格校验、模板匹配三处各自硬编码型号名，用户写 ``3560`` / ``C3560`` /
    ``Catalyst 3560-24PS`` 都落到同一个模板上，但**没有任何一处**把它们收敛成同一个
    规范名；模板银行里到底有哪些型号，也只有 :func:`has_template` 的报错才说得清。

    规范名与别名表由 :data:`ai_network_suite.roles.MODEL_CATALOG` 统一给出
    （避免再次出现"三处各写一份"的老问题：REQ-D-09 那次是 ``is_edge``）。

    Returns:
        规范型号（如 ``"3560-24PS"``）；无法归类时返回 ``None``（调用方按"该类型默认"
        处理，与既有行为一致）。
    """
    return roles.canonical_model(device_type, model_hint)


# 端口命名约定（供 spec 编写与后续 LLM 提示词使用）
PORT_CONVENTIONS = {
    "switch": "FastEthernet0/1 ~ FastEthernet0/24（2960 系列），上联口 GigabitEthernet0/1/2",
    "router": "FastEthernet0/0、FastEthernet0/1、Serial0/0/0、Serial0/0/1（2811/1841）",
    "pc": "FastEthernet0",
}

_MODE_WRAP = {"enable", "configure terminal", "end", "write memory"}


# ---------- 规格处理 ----------
def normalize_running_config(lines: list[str]) -> list[str]:
    """剥掉 enable/configure terminal/end/write memory 等模式包装命令。"""
    out = []
    for line in lines or []:
        s = line.strip()
        if not s:
            continue
        if s.lower() in _MODE_WRAP:
            continue
        out.append(s)
    return out or ["!"]


# ---------- 构建 ----------
_ADDR_BASE = 2096000000000
_addr_counter = [0]


def _next_addr() -> int:
    """生成全局唯一的内存地址（设备/端口/链接端点共用）。"""
    _addr_counter[0] += 1
    return _ADDR_BASE + _addr_counter[0]


def _bank_templates() -> dict[str, ET.Element]:
    """加载模板银行 resources/templates/*.xml（每个文件为一个 DEVICE 元素，按型号小写索引）。

    用 ``sorted(os.listdir(...))`` 保证跨文件系统/机器的一致性：目录列举顺序在不同
    平台上是未定义的，若存在多个键匹配同一 hint，未排序会导致选到不同模板。
    """
    bank: dict[str, ET.Element] = {}
    if not os.path.isdir(_TEMPLATES_DIR):
        return bank
    for fn in sorted(os.listdir(_TEMPLATES_DIR)):
        if not fn.lower().endswith(".xml"):
            continue
        try:
            el = xml_safe.parse(os.path.join(_TEMPLATES_DIR, fn)).getroot()
        except ET.ParseError:
            continue
        if el is None:
            continue
        type_el = el.find("./ENGINE/TYPE")
        model = type_el.get("model", "") if type_el is not None else ""
        key = model.lower() or os.path.splitext(fn)[0].lower()
        bank.setdefault(key, el)
    return bank


#: spec 的 ``type`` 字段 → 可接受的 CPT 模板 ``ENGINE/TYPE`` 取值（小写比较）。
#: 为什么要这张表（对抗式复核 A6）：模板银行按**型号子串**匹配，于是
#: ``type=router, model=2960-24TT`` 会取到交换机模板并把它当路由器写进 `.pkt`，
#: 全程**零告警**，用户只能在 CPT 里才发现。现在取模板时同时校验类型。
#:
#: 第十四轮起这只是**兜底**：主判据是 `capabilities.classify` 的类别比对
#: （见 :func:`_template_type_ok`）。本表仍保留，用于"两侧有一侧认不出来"
#: 时的旧行为兼容，也作为可选类型的书面清单。
_TYPE_ACCEPTS: dict[str, tuple[str, ...]] = {
    "switch": ("switch", "multilayerswitch"),
    "router": ("router",),
    "firewall": ("asa", "securityappliance", "firewall"),
    "wlc": ("wirelesslancontroller", "networkcontroller"),
    "ap": ("accesspoint", "lightweightaccesspoint", "wirelessenddevice"),
    "wireless_router": ("wirelessrouter", "wirelessrouternewgeneration", "homegateway"),
    "hub": ("hub",),
    "repeater": ("repeater", "bridge", "sniffer"),
    "pc": ("pc",),
    "server": ("server", "merakiserver"),
}


def template_device_type(el: ET.Element) -> str:
    """模板元素声明的 CPT 设备类型（小写；取不到时返回空串）。"""
    return (el.findtext("./ENGINE/TYPE") or "").strip().lower()


def _template_type_ok(el: ET.Element, device_type: str) -> bool:
    """模板的实际类型是否与 spec 请求的 ``device_type`` 相符。

    第十四轮起改为**按能力类别比对**（`capabilities.classify`），而不是靠
    :data:`_TYPE_ACCEPTS` 里的子串白名单。原因：新增的 6 个类别在 CPT 里的
    类型名与我们的规范名并非同形——防火墙是 ``ASA`` 与 ``SecurityAppliance``、
    无线控制器是 ``WirelessLanController``、网桥/中继器/嗅探器分属
    ``Bridge``/``Repeater``/``Sniffer``，靠手写子串既写不全也容易写错
    （把 `Firewall` 放进去还会误伤 `ASA` 之外的型号）。

    两侧都归一到 capability 类别；有一侧认不出来时退回旧的白名单匹配，
    保证未登记类型的行为与第十四轮之前一致，不会因为"我们还不认识它"而失效。
    """
    actual = template_device_type(el)
    want_key = capabilities.classify(device_type)
    actual_key = capabilities.classify(actual)
    if want_key and actual_key:
        return want_key == actual_key
    return any(want == actual or want in actual for want in _TYPE_ACCEPTS.get(device_type, ()))


def _resolve_template(
    root: ET.Element, device_type: str, model_hint: str | None = None
) -> tuple[ET.Element, str | None]:
    """解析设备模板，返回 ``(模板元素, 回退提示或 None)``。

    解析优先级：

    1. **按 spec 中请求的型号**（`model` 字段）从模板银行取，且模板的
       ``ENGINE/TYPE`` 必须与请求的类型相符（否则视为不匹配，见
       :data:`_TYPE_ACCEPTS`）；
    2. **按该类型的默认型号**（`_TEMPLATE_HINT`）从模板银行取；
    3. **骨架中同类型设备**回退；
    4. 都取不到 → 抛 :class:`ValueError`（调用方据此跳过该设备）。

    修复的缺陷（对抗式验证发现）：原实现把 `model_hint or 类型默认型号` 合成**一个**
    hint，于是"型号不在银行里"会**连带跳过第 2 步**，直接掉到骨架回退；
    而骨架里没有 server 设备，导致 `type=server, model=未知` 直接崩溃——
    本该走"优雅降级跳过该设备"。现在把"请求型号"与"类型默认型号"分开尝试。

    另修的缺陷（第二轮复核 A6）：型号匹配**从不校验模板类型**，于是
    `type=router, model=2960-24TT` 会把交换机模板当路由器写进 `.pkt` 且无告警。

    返回第二个元素用于把"型号/类型被替换"这件事**显式告知用户**（而不是静默换）。
    """
    bank = _bank_templates()
    default_hint = _TEMPLATE_HINT.get(device_type, "")
    type_mismatch: str | None = None

    # 0) 型号**规范化**：把 `3560`/`C3560`/`Catalyst 3560-24PS` 等写法收敛为目录里的
    #    规范名，再拿去匹配模板。此前这一步不存在，靠 `model_hint.lower() in key`
    #    的模糊包含侥幸命中；一旦模型写出 `Catalyst 3560-24PS` 这种带厂商前缀的写法
    #    就会漏配并静默回退到默认型号（能力测试要求"模板规范化"）。
    canonical = roles.canonical_model(device_type, model_hint)
    match_hint = canonical or model_hint

    # 1) 请求的型号（必须类型相符）
    if match_hint:
        for key, el in bank.items():
            if match_hint.lower() in key:
                if _template_type_ok(el, device_type):
                    return copy.deepcopy(el), None
                type_mismatch = (
                    f"设备型号 {model_hint} 实际是 {template_device_type(el) or '未知'} 类型，"
                    f"与 type={device_type} 不符"
                )
                break

    # 2) 该类型的默认型号（可能是对请求型号的回退，需要提示）
    if default_hint:
        for key, el in bank.items():
            if default_hint.lower() in key and _template_type_ok(el, device_type):
                note = None
                if type_mismatch:
                    note = f"{type_mismatch}；已改用该类型的默认型号（{key}）。"
                elif model_hint and (match_hint or model_hint).lower() not in key:
                    note = (
                        f"设备型号 {model_hint} 没有可用模板，已回退为该类型的默认型号 "
                        f"（{key}）；如需精确型号，请用 collect_templates.py 导入其模板。"
                    )
                return copy.deepcopy(el), note

    # 3) 骨架中同类型设备
    candidates: list[tuple[str, ET.Element]] = []
    for dev in root.findall(".//DEVICES/DEVICE"):
        type_el = dev.find("./ENGINE/TYPE")
        model_name = type_el.get("model", "") if type_el is not None else ""
        dtype = (dev.findtext("./ENGINE/TYPE") or "").strip().lower()
        if dtype == device_type:
            candidates.append((model_name, dev))
    if not candidates:
        raise ValueError(
            f"没有 {device_type} 类型设备的模板。可用 collect_templates.py 从真实 CPT 8.2 "
            f"文件导入该型号模板到 resources/templates/ 后再试"
        )
    for hint in (model_hint, default_hint):
        if not hint:
            continue
        for model_name, dev in candidates:
            if hint.lower() in model_name.lower():
                note = None
                if model_hint and model_hint.lower() not in model_name.lower():
                    note = (
                        f"设备型号 {model_hint} 没有可用模板，已回退为骨架中的 "
                        f"{model_name or device_type}。"
                    )
                return copy.deepcopy(dev), note
    return copy.deepcopy(candidates[0][1]), None


def _find_template(root: ET.Element, device_type: str, model_hint: str | None = None) -> ET.Element:
    """取设备模板（优先模板银行按型号，其次类型默认型号，最后骨架同类型）。

    需要知道"是否发生了型号回退"时请用 :func:`_resolve_template`。
    """
    element, _note = _resolve_template(root, device_type, model_hint)
    return element


def _set_logical_position(dev: ET.Element, x: float, y: float) -> None:
    """显式写入**逻辑工作区**坐标（``WORKSPACE/LOGICAL/X|Y``）。

    为什么不再用 ``_set_all``（REQ-C-10）：``dev.iter("X")`` 会命中设备子树内
    **所有** X 标签——实测每台设备恰有 2 组（``LOGICAL/X`` 与 ``PHYSICAL_CPUR/X``）。
    原实现因此把逻辑坐标一并写进了物理槽位置，仅靠"随后
    :func:`_setup_device_physical` 再覆盖一次"的调用顺序才侥幸正确；
    任何调用顺序调整都会静默串改物理槽位置。此处改为精确定位，消除该隐患。
    """
    ws = dev.find("WORKSPACE")
    if ws is None:
        ws = ET.SubElement(dev, "WORKSPACE")
    logical = ws.find("LOGICAL")
    if logical is None:
        logical = ET.SubElement(ws, "LOGICAL")
    for tag, val in (("X", x), ("Y", y)):
        el = logical.find(tag)
        if el is None:
            el = ET.SubElement(logical, tag)
        el.text = f"{val:.1f}"


def _setup_device_physical(dev: ET.Element, device_uuid: str, slot_index: int) -> None:
    """为克隆设备分配独立物理槽（唯一 UUID + 独立位置）。

    骨架中每台设备都有属于自己的物理槽 UUID 与 PHYSICALWORKSPACE NODE；
    若多台设备共享同一槽，CPT 保存时会写出损坏的物理工作区数据。
    """
    phys = f"{_PW_ROOT_CHAIN},{_PW_DEVICE_CONTAINER},{device_uuid}"
    ws = dev.find("WORKSPACE")
    if ws is None:
        ws = ET.SubElement(dev, "WORKSPACE")
    # WORKSPACE/PHYSICAL（设备物理路径）
    el = ws.find("PHYSICAL")
    if el is None:
        el = ET.SubElement(ws, "PHYSICAL")
    el.text = phys
    # WORKSPACE/PHYSICAL_CPUR
    cp = ws.find("PHYSICAL_CPUR")
    if cp is None:
        cp = ET.SubElement(ws, "PHYSICAL_CPUR")
    for tag, val in (("PARENT_PATH", _PW_ROOT_CHAIN), ("CONTAINER_ID", _PW_DEVICE_CONTAINER)):
        e = cp.find(tag)
        if e is None:
            e = ET.SubElement(cp, tag)
        e.text = val
    x = 100 + (slot_index % 8) * 110
    y = 100 + (slot_index // 8) * 90
    for tag, val in (("X", str(x)), ("Y", str(y))):
        e = cp.find(tag)
        if e is None:
            e = ET.SubElement(cp, tag)
        e.text = val


def _device_node_template(pw: ET.Element, ref_dev_name: str) -> ET.Element | None:
    """从 PHYSICALWORKSPACE 中找一台设备的 NODE 作为克隆模板。"""
    for node in pw.iter("NODE"):
        if (node.findtext("NAME") or "").strip() == ref_dev_name:
            return copy.deepcopy(node)
    return None


_STALE_SKELETON_NAMES = {"Router0", "Switch0", "PC0", "PC1", "PC2", "Power Distribution Device0"}


def _purge_stale_device_nodes(el: ET.Element) -> None:
    """从 PHYSICALWORKSPACE 全树移除骨架旧设备的 NODE（避免残留引用已删除设备）。"""
    for child in list(el):
        if child.tag == "NODE" and (child.findtext("NAME") or "").strip() in _STALE_SKELETON_NAMES:
            el.remove(child)
        else:
            _purge_stale_device_nodes(child)


def _append_device_node(
    pw: ET.Element, template: ET.Element, name: str, device_uuid: str, slot_index: int
) -> None:
    """把设备的 NODE（独立槽）追加到物理父容器 CHILDREN 下。"""
    container = None
    for node in pw.iter("NODE"):
        if (node.findtext("UUID_STR") or "").strip() == _PW_DEVICE_CONTAINER:
            container = node
            break
    if container is None:
        return  # 骨架异常时跳过（不影响逻辑层）
    children = container.find("CHILDREN")
    if children is None:
        children = ET.SubElement(container, "CHILDREN")
    node = copy.deepcopy(template)
    name_el = node.find("NAME")
    if name_el is not None:
        name_el.text = name
    for tag, val in (
        ("X", str(100 + (slot_index % 8) * 110)),
        ("Y", str(100 + (slot_index // 8) * 90)),
    ):
        e = node.find(tag)
        if e is not None:
            e.text = val
    u = node.find("UUID_STR")
    if u is not None:
        u.text = device_uuid
    else:
        ET.SubElement(node, "UUID_STR").text = device_uuid
    children.append(node)


def _clone_device(
    template: ET.Element,
    name: str,
    ref_id: str,
    x: float,
    y: float,
    config: list[str],
) -> ET.Element:
    dev = copy.deepcopy(template)
    # 名称
    name_el = dev.find(".//ENGINE/NAME")
    if name_el is not None:
        name_el.text = name
    # 引用 ID
    ref_el = dev.find(".//SAVE_REF_ID")
    if ref_el is not None:
        ref_el.text = f"save-ref-id:{ref_id}"
    # 设备内存地址：每台克隆设备重新生成唯一值（避免多台同型号设备地址冲突）
    for addr_el in dev.iter("DEV_ADDR"):
        addr_el.text = str(_next_addr())
    # 坐标：显式写逻辑工作区（物理槽坐标由 _setup_device_physical 单独负责）
    _set_logical_position(dev, x, y)
    # 配置注入
    #
    # 模板**没有** RUNNINGCONFIG 节点时要自己建一个（第十三轮能力测试实测）：
    # `PC-PT.xml` 与 `Server-PT.xml` 的顶层只有 `<ENGINE>` 与 `<WORKSPACE>`，
    # 根本没有 RUNNINGCONFIG——于是**给 PC/Server 的任何配置都被静默丢弃**：
    #   * 功能② 已文档化的 "Server 的 CPT 图形界面配置步骤"、"PC 的 DHCP 说明"
    #     在导出的 .txt 里看得到，进了 `.pkt` 却一个字都不剩
    #     （用户实测那份 配置文档.txt 有 SRV1 段落，而 .pkt 里 SRV1 的 LINE 数是 0）；
    #   * 功能① 的 DHCP 补全也因此没法把"服务器地址"告诉用户。
    # 网络设备（交换机/路由器）本来就有该节点，所以此前一直没暴露。
    rc = dev.find(".//RUNNINGCONFIG")
    if rc is None:
        engine = dev.find("./ENGINE")
        rc = ET.SubElement(engine if engine is not None else dev, "RUNNINGCONFIG")
    for stale in rc.findall("LINE"):
        rc.remove(stale)
    for cfg_line in normalize_running_config(config):
        ET.SubElement(rc, "LINE").text = cfg_line
    return dev


def _apply_cable_method(
    link: ET.Element,
    method: capabilities.CableMethod,
    src_ref: str,
    src_port: str,
    dst_ref: str,
    dst_port: str,
    dce: str | None,
) -> None:
    """把克隆来的铜缆 LINK 改写成目标介质的结构。

    这一步的每个判断都有官方数据支撑（统计见 `capabilities.CABLE_METHODS` 上方注释）：

    * ``LINK/TYPE`` **必须**跟着介质改（`eCopper`/`eSerial`/`eCoaxial`/`ePhoneLine`）；
    * ``CABLE/TYPE`` **只有铜缆以太网才写** —— 官方 800 条链路里，串口/同轴/电话线/
      USB/IoT 自定义线**一条都没有**这个元素（它们各只有一种物理线，无需区分）。
      所以这里对非铜缆介质是**删除**该元素，而不是改成别的枚举值；
    * 串口用 ``DCEDEV``/``DCEPORT`` 标出哪一端是 DCE，且**必须**指向真实的
      save-ref-id 与端口名（官方样本 `Multilevel_DNS.pkt` 里就是这样）。

    Args:
        dce: 串口时哪一端是 DCE，``"src"`` / ``"dst"``；其余介质忽略。
    """
    # 外层介质类型
    type_el = link.find("TYPE")
    if type_el is None:
        type_el = ET.Element("TYPE")
        link.insert(0, type_el)
    type_el.text = method.cpt_link_type

    cable = link.find("CABLE")
    if cable is None:
        raise ValueError("LINK 模板缺少 CABLE")

    # CABLE/TYPE：铜缆写枚举值，其余介质**不要这个元素**
    existing = cable.find("TYPE")
    if method.cpt_cable_type:
        if existing is None:
            existing = ET.SubElement(cable, "TYPE")
        existing.text = method.cpt_cable_type
    elif existing is not None:
        cable.remove(existing)

    # 串口：DCE 端
    for tag in ("DCEDEV", "DCEPORT"):
        el = cable.find(tag)
        if el is not None:
            cable.remove(el)
    if "DCEDEV" in method.needs:
        # 默认把 WAN 侧（src）当 DCE —— 串口链路必须有一端是 DCE，
        # 否则 CPT 无法确定时钟来源。
        choose_src = dce != "dst"
        ET.SubElement(cable, "DCEDEV").text = _save_ref(src_ref if choose_src else dst_ref)
        ET.SubElement(cable, "DCEPORT").text = src_port if choose_src else dst_port


def _save_ref(value: str) -> str:
    """设备引用在 CPT 文件里的**唯一**合法形式：``save-ref-id:<数字>``。

    为什么单独拎出来：`CABLE/FROM`、`CABLE/TO` 一直是带前缀写的，而第十六轮新增的
    `DCEDEV` 一开始写成了**裸数字**（`_make_link` 把不带前缀的 ``src_ref`` 传了下去）。
    这是独立核对脚本在交付前发现的真实缺陷——用户样本
    `设备库/connections.pkt` 里 FROM/TO/DCEDEV **三处都是**完整形式。
    写在一个函数里，将来再多一个引用字段也不会漏掉前缀。
    """
    text = str(value).strip()
    return text if text.startswith("save-ref-id:") else f"save-ref-id:{text}"


def _make_link(
    template: ET.Element,
    src_ref: str,
    src_port: str,
    dst_ref: str,
    dst_port: str,
    color: str | None = None,
    length: float | None = None,
    cable: str | None = None,
    dce: str | None = None,
) -> ET.Element:
    """克隆真实 LINK 模板（保留完整 CABLE 结构），改写端点，重新生成地址字段。

    Args:
        color: ``GEO_VIEW_COLOR`` 色值（按链路语义着色，纯显示属性）。
        length: ``LENGTH`` 值。未传时保留模板值。
        cable: 连接方式（:data:`ai_network_suite.capabilities.CABLE_METHODS` 的键）。
            未传或无法识别时保持模板原样（即铜缆直通），**不引入任何行为变化**。
        dce: 串口链路哪一端是 DCE（``"src"``/``"dst"``）；默认 `src`。

    关于**电缆类型**（第十四轮更新）：原先本函数刻意不改写 ``CABLE/TYPE``，理由
    "只有 `eStraightThrough` 经实证"。这个理由现在**部分过时**了——CPT 官方
    `saves/` 里 238 个拓扑有 144 条 `eCrossOver`、58 条 `eSerial`，实证已经拿到。
    因此现在按 :func:`_apply_cable_method` 支持多种介质；但**默认行为不变**
    （不传 `cable` 就是骨架那一条直通线），避免影响已交付结果。
    """
    link = copy.deepcopy(template)
    cable_el = link.find("CABLE")
    if cable_el is None:
        raise ValueError("LINK 模板缺少 CABLE")
    from_el = cable_el.find("FROM")
    to_el = cable_el.find("TO")
    if from_el is None or to_el is None:
        raise ValueError("LINK 模板的 CABLE 缺少 FROM/TO 端点")
    from_el.text = _save_ref(src_ref)
    to_el.text = _save_ref(dst_ref)
    ports = cable_el.findall("PORT")
    if len(ports) >= 2:
        ports[0].text = src_port
        ports[1].text = dst_port
    for tag in (
        "FROM_DEVICE_MEM_ADDR",
        "TO_DEVICE_MEM_ADDR",
        "FROM_PORT_MEM_ADDR",
        "TO_PORT_MEM_ADDR",
    ):
        el = cable_el.find(tag)
        if el is not None:
            el.text = str(_next_addr())
    if color:
        el = cable_el.find("GEO_VIEW_COLOR")
        if el is None:
            el = ET.SubElement(cable_el, "GEO_VIEW_COLOR")
        el.text = color
    if length is not None:
        el = cable_el.find("LENGTH")
        if el is None:
            el = ET.SubElement(cable_el, "LENGTH")
        el.text = f"{length:.4f}".rstrip("0").rstrip(".")

    if cable:
        method = capabilities.CABLE_METHODS.get(capabilities.normalize_cable(cable) or "")
        if method is not None:
            _apply_cable_method(link, method, src_ref, src_port, dst_ref, dst_port, dce)
    return link


def _estimate_cable_length(
    a: tuple[float, float] | None,
    b: tuple[float, float] | None,
) -> float | None:
    """按两端设备在画布上的距离估算 ``CABLE/LENGTH``。

    原实现始终克隆骨架首个 LINK 模板的 ``LENGTH=1``，导致所有链路长度都是常量
    （评估缺陷 F-34）。这里按绘制距离估算一个量级合理的值并夹在 [1, 100]：
    铜缆以太网的常见上限就是 100 m，超过它 CPT 可能把链路判为不可用。

    **假设说明**：CPT 的 ``LENGTH`` 单位未见于公开文档，本实现按"像素距离 / 10"
    近似为米。这只是显示/仿真参数，不影响链路结构与拓扑正确性；
    若在 CPT 实测中发现量级不当，调整本函数即可（单一位置）。
    """
    if a is None or b is None:
        return None
    distance = ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5
    return min(100.0, max(1.0, distance / 10.0))


def _find_links_to_missing_ports(
    devices: list[dict[str, Any]], links: list[dict[str, Any]]
) -> list[str]:
    """找出"引用了我方模板里不存在的端口"的链路，返回可读描述。

    只在**型号已知且模板能给出端口清单**时判定（`nlp_parser.template_ports`）；
    型号缺失/模板缺失时返回空——那种情况没有事实依据，不能凭语法猜。

    为什么要单独一个函数：`build_topology_xml` 里要就地给出定位信息
    （哪条链路、哪台设备、哪个端口），逻辑塞在主流程里会淹没它。
    """
    from . import nlp_parser  # 延迟导入：避免与解析层形成导入环

    by_name: dict[str, dict[str, Any]] = {}
    for entry in devices:
        by_name[str(entry.get("name", "")).strip()] = entry

    probs: list[str] = []
    for link in links:
        for side in ("src", "dst"):
            dev = by_name.get(str(link.get(side, "")).strip())
            if dev is None:
                continue  # 引用不存在的设备由别处的校验负责
            port = str(link.get(f"{side}_port", "") or "").strip()
            if not port:
                continue
            model = dev.get("model")
            if not model:
                continue
            real = nlp_parser.template_ports(str(dev.get("type", "")), str(model))
            if not real:
                continue
            want = spec_contract.normalize_port(port).lower()
            if not any(spec_contract.normalize_port(r).lower() == want for r in real):
                probs.append(
                    f"{dev.get('name')}（{model}）的 {port}"
                    f"（该型号可用：{'、'.join(real[:6])}{' …' if len(real) > 6 else ''}）"
                )
    return probs


def build_topology_xml(
    spec: dict[str, Any],
    skeleton_root: ET.Element,
    layout_options: layout.LayoutOptions | None = None,
) -> ET.Element:
    """按 spec 生成拓扑 XML（在骨架基础上克隆/重建）。

    先做结构契约校验（``require_type`` / ``require_ports``），因此缺 ``name``、
    缺 ``type``、缺端口都会得到**带定位信息**的 ``SpecValidationError``，
    而不是 ``KeyError: 'name'`` 这类裸异常（对抗式复核 B-2）。

    Args:
        layout_options: 布局参数（策略/间距）；缺省使用分层布局默认值。
    """
    spec_contract.validate_spec(spec, require_type=True, require_ports=True)
    devices = spec.get("devices") or []
    links = spec.get("links") or []
    if not devices:
        raise ValueError("spec 至少需要一个设备")

    names = [str(d["name"]).strip() for d in devices]
    # 端口重复：同一交换机端口接两台设备物理上不可能，此前会被原样写进 .pkt（B-4）
    duplicated_ports = spec_contract.find_duplicate_ports(spec)
    if duplicated_ports:
        raise ValueError("同一端口被多条链路占用（物理上不可能）: " + "、".join(duplicated_ports))
    # 自环：同一设备连自己也会让 FROM/TO 指向同一个 save-ref-id（第二轮复核 A5）
    self_loops = spec_contract.find_self_loops(spec)
    if self_loops:
        raise ValueError("存在自环链路（设备与自己相连）: " + "、".join(self_loops))
    for d in devices:
        if d.get("type") not in SUPPORTED_TYPES:
            raise ValueError(
                f"暂不支持设备类型 {d.get('type')!r}（支持: {', '.join(SUPPORTED_TYPES)}）"
            )

    # 端口必须真实存在（第十五轮加，来自一次真实事故）。
    #
    # 事故：给 2811（模板里只有 2 个 FastEthernet）写链路 `Serial0/0/0`，链路指向一个
    # **不存在的端口**，CPT 打开时直接报 "not compatible with this version"、画布空白。
    # 上游 `_fix_port` 本该拦住，但它的"兜底值"恰好就是被请求的那个名字（串口语法合法），
    # 于是错误原样流过整条管线，直到用户在 CPT 里才发现。
    #
    # 为什么放在这里而不是只修 `_fix_port`：这是**产物层**的守卫。只要产物不引用不存在的
    # 端口，CPT 就不会因此打不开——无论错误从哪条路径（LLM、手写 spec、离线解析器）进来。
    bad_ports = _find_links_to_missing_ports(devices, links)
    if bad_ports:
        raise ValueError(
            "链路引用了设备上不存在的端口（会让 CPT 打不开该文件）: "
            + "；".join(bad_ports)
            + "。请改用该型号真实拥有的端口（可用型号可从提示词清单里查）"
        )

    # 重建 DEVICES：先为每个目标设备克隆模板（此时骨架设备还在），再清空重建
    devices_el = skeleton_root.find(".//DEVICES")
    if devices_el is None:
        raise ValueError("骨架缺少 DEVICES 节点")
    pw = skeleton_root.find("PHYSICALWORKSPACE")
    # 设备物理槽 NODE 模板（从骨架第一台设备取）与物理父容器
    node_tpl = None
    if pw is not None and devices_el is not None:
        first_dev = devices_el.find("DEVICE")
        if first_dev is not None:
            node_tpl = _device_node_template(
                pw, (first_dev.findtext(".//ENGINE/NAME") or "").strip()
            )
        # 清理物理父容器下骨架旧设备的 NODE（避免残留引用已删除设备）
        _purge_stale_device_nodes(pw)
        for node in pw.iter("NODE"):
            if (node.findtext("UUID_STR") or "").strip() == _PW_DEVICE_CONTAINER:
                ch = node.find("CHILDREN")
                if ch is not None:
                    for n in list(ch):
                        ch.remove(n)
                break
    clones: list[tuple[str, str, ET.Element]] = []
    base_id = 10**18 + 7919

    # 分层布局：用独立引擎计算坐标（不再按数组下标摆 3 列网格）。
    # 策略/间距可通过 layout_options 调整，亦可降级为 grid（REQ-C-01~C-07）。
    positions = layout.compute_layout(spec, layout_options)

    # 物理槽序号按"布局中的视觉位置"排序，使物理工作区顺序与逻辑层次一致
    # （原实现按数组下标排，与逻辑层级无关；REQ-C-09）。
    slot_order = sorted(
        range(len(devices)),
        key=lambda i: (
            positions.get(devices[i].get("name", "").strip(), (0.0, 0.0))[1],
            positions.get(devices[i].get("name", "").strip(), (0.0, 0.0))[0],
            i,
        ),
    )
    slot_of = {devices[i].get("name", "").strip(): rank for rank, i in enumerate(slot_order)}

    for i, d in enumerate(devices):
        name = d["name"].strip()
        ref_id = str(base_id + i * 65537)
        x, y = positions.get(name, (300.0 + (i % 3) * 280, 200.0 + (i // 3) * 220))
        slot = slot_of.get(name, i)
        template, model_note = _resolve_template(skeleton_root, d["type"], d.get("model"))
        if model_note:
            # 把"型号已被回退"显式告知用户，而不是静默换一个型号
            spec.setdefault("warnings", []).append(model_note)
        clone = _clone_device(template, name, ref_id, x, y, d.get("config") or [])
        # 每台设备独立物理槽（唯一 UUID + PHYSICALWORKSPACE NODE），
        # 防止共享槽导致 CPT 保存时写出损坏的物理工作区数据
        device_uuid = f"{{{_uuid_mod.uuid4()!s}}}"
        _setup_device_physical(clone, device_uuid, slot)
        if pw is not None and node_tpl is not None:
            _append_device_node(pw, node_tpl, name, device_uuid, slot)
        clones.append((name, ref_id, clone))
    for dev in devices_el.findall("DEVICE"):
        devices_el.remove(dev)
    ref_ids: list[str] = []
    for _name, ref_id, clone in clones:
        ref_ids.append(ref_id)
        devices_el.append(clone)

    # 重建 LINKS：先克隆真实 LINK 模板（含完整 CABLE），再清空重建
    links_el = skeleton_root.find(".//LINKS")
    if links_el is None:
        raise ValueError("骨架缺少 LINKS 节点")
    link_template = links_el.find("LINK")
    if link_template is None:
        raise ValueError("骨架中没有 LINK 模板")
    link_template = copy.deepcopy(link_template)
    name_to_id = dict(zip(names, ref_ids, strict=False))
    role_of = {
        d["name"].strip(): roles.classify(d["name"], d.get("type", ""), d.get("model"))
        for d in devices
    }
    new_links: list[ET.Element] = []
    for link in links:
        src, dst = link["src"], link["dst"]
        if src not in name_to_id or dst not in name_to_id:
            raise ValueError(f"连接引用了不存在的设备: {src} -> {dst}")
        new_links.append(
            _make_link(
                link_template,
                name_to_id[src],
                link["src_port"],
                name_to_id[dst],
                link["dst_port"],
                color=layout.link_style(
                    role_of.get(src, roles.Role.OTHER), role_of.get(dst, roles.Role.OTHER)
                ),
                length=_estimate_cable_length(positions.get(src), positions.get(dst)),
                # 连接方式：spec 里给了就用，没给就保持骨架原样（铜缆直通）。
                # 这保证"旧 spec 的产物字节不变"，不引入回归。
                cable=link.get("cable"),
                dce=link.get("dce"),
            )
        )
    for link_el in links_el.findall("LINK"):
        links_el.remove(link_el)
    for new_link in new_links:
        links_el.append(new_link)

    _inject_isp_default_route(skeleton_root, name_to_id, ref_ids, links)
    return skeleton_root


# 默认路由注入：识别 ISP/出口路由器，确保其 RUNNINGCONFIG 有默认路由
# （让生成的 .pkt 打开即具备初步互通条件）
# 判定统一走 roles.is_edge —— 该正则原先在本模块、nlp_parser、topology_quality
# 三处各写了一份（REQ-D-09）。


def _isp_default_route_line(name: str, links: list[dict]) -> str | None:
    """算出"该给这台出口路由器补的默认路由行"，没有可补的则返回 ``None``。

    与 :func:`_inject_isp_default_route` **共用同一套判定**，这样"界面/导出里显示的
    配置"与"真正写进 ``.pkt`` 的配置"不会各说各话。

    为什么需要它（用户实测反馈，2026-09-17）：``_inject_isp_default_route`` 直接往
    XML 里塞一行 ``ip route 0.0.0.0 0.0.0.0 <端口>``，而 ``.pkt`` 之外的可见产物
    （GUI 输出区的「拓扑规格 JSON」、「导出配置 .txt」）用的还是**注入前**的 spec。
    用户文件里实测：``配置文档.txt`` 里 ISP1 有 9 行、``.pkt`` 里有 10 行
    （总计 108 vs 109），相差的正是这行默认路由——用户照着导出文本核对会以为
    "生成少了东西"。
    """
    if not roles.is_edge(name):
        return None
    if not links:
        return None
    wan_port = ""
    for link in links:
        if link.get("src") == name:
            wan_port = link.get("src_port", "")
            break
        if link.get("dst") == name:
            wan_port = link.get("dst_port", "")
            break
    if not wan_port:
        return None
    return f"ip route 0.0.0.0 0.0.0.0 {wan_port}"


def inject_isp_default_route(spec: dict[str, Any], links: list[dict]) -> list[str]:
    """把出口路由器的默认路由**写回 spec**（就地改），返回被补上的设备名。

    调用时机：``pipeline.generate_topology`` 在 ``build_pkt`` **之前**调用它，
    使 ``.pkt`` 与"界面上显示 / 导出的配置文本"完全一致。
    :func:`_inject_isp_default_route` 仍保留为 XML 侧的双保险（幂等：已经含默认路由
    就跳过），因此重复调用不会出现两行。
    """
    added: list[str] = []
    for dev in spec.get("devices") or []:
        name = str(dev.get("name") or "").strip()
        line = _isp_default_route_line(name, links)
        if line is None:
            continue
        cfg = dev.get("config")
        if cfg is None:
            # 设备**没有** config 键时也要补：`VERIFY_SPEC` 这类"只有 name/type"的规格
            # （以及模型漏给 config 的情形）如果被静默跳过，用户在界面上就看不到这行。
            cfg = []
            dev["config"] = cfg
        if not isinstance(cfg, list):
            continue
        if any(re.match(r"^\s*ip\s+route\s+0\.0\.0\.0\s+0\.0\.0\.0", str(x)) for x in cfg):
            continue
        cfg.append(line)
        added.append(name)
    return added


def _inject_isp_default_route(
    root: ET.Element, name_to_id: dict, ref_ids: list[str], links: list[dict]
) -> None:
    isp_name = None
    for name in name_to_id:
        if roles.is_edge(name):
            isp_name = name
            break
    if not isp_name or not name_to_id:
        return
    dev = None
    for d in root.findall(".//DEVICES/DEVICE"):
        if (d.findtext(".//ENGINE/NAME") or "").strip() == isp_name:
            dev = d
            break
    if dev is None:
        return
    rc = dev.find(".//RUNNINGCONFIG")
    if rc is None:
        return
    lines = [(link.text or "") for link in rc.findall("LINE")]
    if any(re.match(r"^\s*ip\s+route\s+0\.0\.0\.0\s+0\.0\.0\.0", ln) for ln in lines):
        return
    # 取 ISP 的第一个链路端口作为默认路由出口
    wan_port = ""
    for link in links:
        if link.get("src") == isp_name:
            wan_port = link.get("src_port", "")
            break
        if link.get("dst") == isp_name:
            wan_port = link.get("dst_port", "")
            break
    if not wan_port:
        return
    ET.SubElement(rc, "LINE").text = f"ip route 0.0.0.0 0.0.0.0 {wan_port}"


def export_device_templates(pkt_path: str, out_dir: str = _TEMPLATES_DIR) -> list[str]:
    """从真实 CPT 8.2 文件提取全部设备元素到模板银行（resources/templates/）。

    用于扩充设备库：用户用 CPT 保存一个含目标设备（Server/ASA/3560…）的
    8.2 文件，运行本函数即可导入对应型号模板。

    Raises:
        ValueError: 文件超过 :data:`pkt_crypto.MAX_PKT_FILE_BYTES`
            （第三轮复核 A3：``collect_templates.py`` 的 CLI 可直达本函数）。
    """
    pkt_crypto.check_pkt_file_size(pkt_path)
    with open(pkt_path, "rb") as f:
        data = f.read()
    root = xml_safe.fromstring(decrypt_pkt_bytes(data))
    os.makedirs(out_dir, exist_ok=True)
    written: list[str] = []
    for i, dev in enumerate(root.findall(".//DEVICES/DEVICE")):
        type_el = dev.find("./ENGINE/TYPE")
        model = type_el.get("model", "") if type_el is not None else ""
        dtype = (type_el.text or "").strip() if type_el is not None else ""
        if not model:
            continue
        safe = re.sub(r"[^\w.\-]+", "_", model) or f"device_{i}"
        path = os.path.join(out_dir, f"{safe}.xml")
        ET.ElementTree(dev).write(
            path, encoding="utf-8", xml_declaration=False, short_empty_elements=False
        )
        written.append(f"{model} ({dtype}) -> {os.path.basename(path)}")
    return written


def build_pkt(
    spec: dict[str, Any],
    skeleton_path: str = _DEFAULT_SKELETON,
    out_path: str | None = None,
    layout_options: layout.LayoutOptions | None = None,
) -> bytes:
    """spec -> .pkt 字节（可写盘）。

    Args:
        layout_options: 布局参数（策略/间距）；缺省为分层布局默认值。
    """
    with open(skeleton_path, "rb") as f:
        skeleton_data = f.read()
    xml_text = decrypt_pkt_bytes(skeleton_data)
    root = xml_safe.fromstring(xml_text)
    build_topology_xml(spec, root, layout_options=layout_options)
    # short_empty_elements=False：空元素写成显式开闭对 <A></A>（CPT 解析器不接受自闭合 <A/>）
    xml_bytes = ET.tostring(root, encoding="utf-8", short_empty_elements=False)
    pkt = encrypt_xml_bytes(xml_bytes)
    if out_path:
        os.makedirs(os.path.dirname(os.path.abspath(out_path)) or ".", exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(pkt)
    return pkt


def verify_pkt(pkt_path: str) -> dict[str, Any]:
    """把生成的 .pkt 解密回来并统计设备/连接（往返校验）。

    Raises:
        ValueError: 文件超过 :data:`pkt_crypto.MAX_PKT_FILE_BYTES`（第三轮复核 A3：
            该上限原先只在本模块之外的 ``topology_reader`` 生效）。
    """
    pkt_crypto.check_pkt_file_size(pkt_path)
    with open(pkt_path, "rb") as f:
        data = f.read()
    xml_text = decrypt_pkt_bytes(data)
    root = xml_safe.fromstring(xml_text)
    devices = []
    for dev in root.findall(".//DEVICES/DEVICE"):
        name = dev.findtext("./ENGINE/NAME") or "?"
        t = dev.findtext("./ENGINE/TYPE") or "?"
        rc_lines = [link.text or "" for link in dev.findall(".//RUNNINGCONFIG/LINE")]
        devices.append({"name": name.strip(), "type": t.strip(), "config_lines": rc_lines})
    links = []
    for cable in root.findall(".//LINKS/LINK/CABLE"):
        frm = cable.findtext("FROM")
        ports = [p.text or "" for p in cable.findall("PORT")]
        to = cable.findtext("TO")
        links.append(
            {
                "src_ref": frm,
                "src_port": ports[0] if ports else "",
                "dst_ref": to,
                "dst_port": ports[1] if len(ports) > 1 else "",
            }
        )
    return {"devices": devices, "links": links}


def has_template(
    device_type: str,
    model: str | None = None,
    skeleton_path: str = _DEFAULT_SKELETON,
) -> bool:
    """检查该 (类型, 型号) 组合是否有可用模板。

    修复的缺陷：原实现**完全忽略** `model` 字段，只按类型判断，因此
    `has_template("server")` 会返回 True（银行里有 Server-PT），
    但当 spec 指定了银行里没有的 `model` 时，后续取模板会抛 ValueError，
    使"缺模板就跳过该设备"的优雅降级失效、变成整体崩溃。

    Args:
        model: spec 中的 ``model`` 字段；为 None 表示按类型默认型号判断。
    """
    # 防御性归一化（第三轮复核 A5）：类型/型号来自用户 JSON 或模型输出，大小写与
    # 首尾空白此前会直接导致"查不到模板"，而调用方会把它归因为"缺少模板"。
    # 这里统一成与 :func:`spec_contract.validate_spec` 相同的口径。
    device_type = str(device_type or "").strip().lower()
    if isinstance(model, str):
        model = model.strip() or None
    # 先做不需要解密的快速判断（模板银行命中）
    bank = _bank_templates()
    default_hint = _TEMPLATE_HINT.get(device_type, "")
    # 型号命中但**类型不符**不算"有模板"：否则会把错误类型的设备写进 .pkt（A6）
    if model and any(
        model.lower() in key and _template_type_ok(el, device_type) for key, el in bank.items()
    ):
        return True
    if default_hint and any(
        default_hint.lower() in key and _template_type_ok(el, device_type)
        for key, el in bank.items()
    ):
        return True
    try:
        with open(skeleton_path, "rb") as f:
            root = xml_safe.fromstring(decrypt_pkt_bytes(f.read()))
    except Exception:
        return False
    return any(
        (dev.findtext("./ENGINE/TYPE") or "").strip().lower() == device_type
        for dev in root.findall(".//DEVICES/DEVICE")
    )


def drop_devices(spec: dict[str, Any], names: list[str]) -> dict[str, Any]:
    """从规格中移除指定设备及其相关连接（用于无模板类型的优雅降级）。"""
    drop_set = set(names)
    devices = [d for d in spec.get("devices", []) if d.get("name") not in drop_set]
    links = [
        link
        for link in spec.get("links", [])
        if link.get("src") not in drop_set and link.get("dst") not in drop_set
    ]
    return {**spec, "devices": devices, "links": links}
