"""拓扑质量防呆检查：在生成 .pkt 后对规格做架构合理性校验，给出改进建议。

不阻断生成，只把建议追加到输出区，引导用户（或下一轮提示词）改进设计：
  - 缺少核心层（多台接入交换机直连防火墙/路由器）
  - 接入交换机单上联（单点故障隐患）
  - 规模较大但缺少服务器（中型公司业务特性缺失）
"""

from __future__ import annotations

from typing import Any

from . import roles, spec_contract

# 关键词与判定统一由 roles 模块提供（原先本文件自持一份 _FW_RE/_CORE_RE 与内联
# 的边界设备元组，与 nlp_parser / topology_builder 三处重复；REQ-D-09）。
_FW_RE = roles.FIREWALL_KEYWORDS
_CORE_RE = roles.CORE_KEYWORDS

#: 接入交换机可分配的端口（2960-24TT 的 24 个百兆口）。
#: 集中成常量是为了让"端口耗尽"判定有唯一来源，不再散落在魔术数字 25 里。
_ACCESS_PORTS: tuple[str, ...] = tuple(f"FastEthernet0/{n}" for n in range(1, 25))


class PortsExhaustedError(spec_contract.SpecValidationError):
    """接入层（或核心）端口已用尽，无法为不合规主机找到空闲端口。

    继承 :class:`SpecValidationError`（``ValueError`` 子类），因此 CLI/GUI 既有的
    ``except ValueError`` 仍能兜住；抛出而非复用已占用端口是**有意**的：
    复用会生成物理上不存在的拓扑并写进 `.pkt`（对抗式复核 B-1）。
    """


def check_topology_quality(spec: dict[str, Any]) -> list[str]:
    """返回质量建议列表（无则返回空列表）。"""
    spec_contract.validate_spec(spec)
    devices = spec.get("devices") or []
    links = spec.get("links") or []
    if not devices:
        return []
    warnings: list[str] = []
    names = [str(d.get("name", "")).strip() for d in devices]
    type_of = {n: str(d.get("type", "")).lower() for n, d in zip(names, devices, strict=False)}
    nl = {n.lower(): n for n in names}

    def has(substr: tuple) -> bool:
        return any(any(k in n.lower() for k in substr) for n in names)

    has_fw = has(_FW_RE)
    has_core = has(_CORE_RE)
    fw_name = next((nl[k] for k in nl if any(x in k for x in _FW_RE)), None)

    deg: dict[str, int] = dict.fromkeys(names, 0)
    for link in links:
        src, dst = link.get("src"), link.get("dst")
        if src in deg:
            deg[src] += 1
        if dst in deg:
            deg[dst] += 1

    switches = [n for n in names if type_of.get(n) == "switch"]
    has_server = any(type_of.get(n) == "server" for n in names)

    # 1) 多台接入交换机但缺核心层
    if len(switches) >= 2 and not has_core:
        warnings.append(
            "架构建议：存在多台接入交换机但缺少核心/汇聚层——建议增加一台核心交换机"
            "（接入交换机上联核心，核心连接防火墙），避免接入层直连边界设备，消除单点故障与流量瓶颈。"
        )
    # 2) 接入交换机直连防火墙（无核心隔层）
    if has_fw and fw_name and not has_core:
        direct = [
            n
            for n in switches
            if n != fw_name
            and any(
                (link.get("src") == n and link.get("dst") == fw_name)
                or (link.get("dst") == n and link.get("src") == fw_name)
                for link in links
            )
        ]
        if len(direct) >= 2:
            warnings.append(
                f"冗余建议：{', '.join(direct)} 直连防火墙，一旦核心路径中断将整体断网；"
                "建议经核心交换机上联（双链路更佳）。"
            )
    # 3) 接入交换机单上联
    if has_core:
        for n in switches:
            if deg.get(n, 0) <= 1:
                warnings.append(
                    f"冗余建议：接入交换机 {n} 只有 {deg.get(n, 0)} 条上联链路，建议双链路冗余。"
                )
    # 4) 公司/多设备规模缺少服务器
    if len(devices) >= 4 and not has_server:
        warnings.append(
            "业务建议：规模较大但缺少 Server——中型公司通常需要 DHCP/DNS/文件服务器，可加入 Server 设备。"
        )

    # 5) 内网主机直连出口路由器（严重：公网暴露）
    def is_edge(n: str) -> bool:
        return roles.is_edge(n)

    for link in links:
        a, b = link.get("src"), link.get("dst")
        if a not in type_of or b not in type_of:
            continue
        for host, peer in ((a, b), (b, a)):
            if type_of.get(host) in ("pc", "server") and is_edge(peer):
                warnings.append(
                    f"严重：内网设备 {host}（{type_of[host]}）直连了出口路由器 {peer}——"
                    "真实网络绝不允许（公网暴露风险），请将 {host} 改接到接入/核心交换机。".replace(
                        "{host}", host
                    )
                )
    # 6) 接入交换机串联（菊花链）单点故障
    if has_core:
        core_name = next(nl[k] for k in nl if any(x in k for x in _CORE_RE))
        for n in switches:
            if n == core_name:
                continue  # 核心交换机本身不需要上联核心
            direct_uplink = any(
                (link.get("src") == n and link.get("dst") == core_name)
                or (link.get("dst") == n and link.get("src") == core_name)
                for link in links
            )
            if not direct_uplink and deg.get(n, 0) >= 1:
                warnings.append(
                    f"冗余建议：接入交换机 {n} 未直接上联核心 {core_name}（疑似经其他交换机串联），"
                    "存在单点故障——建议直接上联核心交换机（可双链路 + STP 防环）。"
                )
    # 7) 接入交换机之间互连（三角形物理环路）
    if has_core:
        core_name = next(nl[k] for k in nl if any(x in k for x in _CORE_RE))
        for link in links:
            a, b = link.get("src"), link.get("dst")
            if (
                a in type_of
                and b in type_of
                and type_of[a] == "switch"
                and type_of[b] == "switch"
                and a != core_name
                and b != core_name
            ):
                warnings.append(
                    f"环路警告：接入交换机 {a} 与 {b} 之间直接互连，会形成物理环路（三角形）——"
                    "接入层应只上联核心，请移除该连线（或改经核心），保持双星型结构。"
                )
                break  # 只提示一次
    return warnings


def sanitize_topology(spec: dict[str, Any]) -> dict[str, Any]:
    """确定性拓扑修复：修正 LLM 布线错误（不依赖 LLM 自觉）。

    规则：
      1) 移除接入交换机之间的互连（防物理环路/三角形）；
      2) 主机（pc/server）若连到核心交换机或路由器（非接入交换机），
         自动改接到第一台接入交换机的空闲端口。

    契约（对抗式复核 B-1/B-6 后收紧）：
      * **不改写入参**：返回新字典（`devices`/`links` 均为新列表），
        调用方传入的 spec 保持原样；
      * 端口**绝不重复分配**：候选交换机端口全部用尽时抛
        :class:`PortsExhaustedError`，而不是复用已占用的端口
        （复用会产出物理上不可能、却能被写进 `.pkt` 的拓扑）；
      * 结构非法（None/字符串/缺 name 等）抛
        :class:`~ai_network_suite.spec_contract.SpecValidationError`。

    Returns:
        修复后的新 spec（warnings 合并进 ``spec["warnings"]``）。
    """
    spec_contract.validate_spec(spec)
    devices = list(spec.get("devices") or [])
    links = [dict(link) for link in (spec.get("links") or [])]
    warnings: list[str] = [str(w) for w in (spec.get("warnings") or [])]
    names = [str(d.get("name", "")).strip() for d in devices]
    type_of = {n: str(d.get("type", "")).lower() for n, d in zip(names, devices, strict=False)}
    core_name = next((n for n in names if any(k in n.lower() for k in _CORE_RE)), None)
    access_switches = sorted(
        (n for n in names if type_of.get(n) == "switch" and n != core_name),
        key=lambda n: (len(n), n),
    )

    used_ports: dict[str, set[str]] = {sw: set() for sw in access_switches}
    if core_name:
        used_ports[core_name] = set()
    for link in links:
        for end, port in (
            (link.get("src"), link.get("src_port")),
            (link.get("dst"), link.get("dst_port")),
        ):
            if end in used_ports and isinstance(port, str) and port.strip():
                # 必须存**归一化**端口（第三轮复核 A14）：分配器按
                # ``FastEthernet0/2`` 这样的字面量比较，若这里存的是原文
                # （``FastEthernet0/02``、``f0/2``、``Fa 0/2``），分配器就会把
                # 已经占用的物理口再分配一次，"绝不返回已占用端口"的承诺失效，
                # 告警还会自相矛盾（"已改接到 SW1 的 FastEthernet0/2"，
                # 而 SW1 的 FastEthernet0/02 本就占着）。
                used_ports[end].add(spec_contract.normalize_port(port) or port.strip())

    def allocate(candidates: list[str], host: str) -> tuple[str, str]:
        """在候选交换机里找一台有空闲端口的，返回 ``(交换机, 端口)``。

        绝不返回已被占用的端口：候选全部用尽时抛 :class:`PortsExhaustedError`，
        并把"哪几台满了"写进消息，便于用户据此增加接入交换机（对抗式复核 B-1）。
        """
        for sw in candidates:
            for port in _ACCESS_PORTS:
                if port not in used_ports[sw]:
                    used_ports[sw].add(port)
                    return sw, port
        detail = "、".join(f"{sw} 已用 {len(used_ports[sw])} 个端口" for sw in candidates)
        raise PortsExhaustedError(
            f"拓扑规格非法：接入层端口耗尽，无法为 {host} 分配空闲端口（{detail}）。"
            f"请增加接入交换机（或减少主机数量）后重试；每台交换机可提供 "
            f"{len(_ACCESS_PORTS)} 个端口。"
        )

    clean: list[dict[str, str]] = []
    for link in links:
        a, b = link.get("src"), link.get("dst")
        if a not in type_of or b not in type_of:
            warnings.append(f"已跳过引用不存在设备的连接: {a} -> {b}")
            continue
        # 0) 自环：同一设备连自己 -> 移除（一个端口不可能接在自己所属设备上，
        #    写进 .pkt 会让 FROM/TO 指向同一个 save-ref-id —— 对抗式复核 A5）
        if isinstance(a, str) and isinstance(b, str) and a.strip() == b.strip():
            warnings.append(f"已移除自环链路: {a} 连接到了它自己（同一设备不能与自己连线）。")
            continue
        # 1) 接入交换机之间互连 -> 移除
        if type_of[a] == "switch" and type_of[b] == "switch" and a != core_name and b != core_name:
            warnings.append(f"已移除接入交换机 {a} 与 {b} 之间的互连（防止物理环路）。")
            continue
        # 2) 主机接线规则：
        #    - PC 必须接接入交换机（接到核心/路由器都改接第一台接入交换机）
        #    - Server 只禁止接路由器（核心/接入都允许）
        # 显式声明类型：host_port 始终是字符串（缺失端口归一为 ""），
        # 避免"先赋 None 再赋 Any"导致后续写入 dict 时类型不确定。
        host: str | None = None
        host_port: str = ""
        peer: str | None = None
        target: str | None = None
        for h, p, other in ((a, link.get("src_port"), b), (b, link.get("dst_port"), a)):
            ht = type_of.get(h)
            if ht not in ("pc", "server"):
                continue
            peer_is_router = type_of.get(other) == "router"
            if ht == "pc" and other not in access_switches:
                # 端口可能缺失（LLM 漏填），统一归一为字符串，后续原样回填
                host, host_port, peer = h, p or "", other
                target = access_switches[0] if access_switches else None
            elif ht == "server" and peer_is_router:
                host, host_port, peer = h, p or "", other
                # 目标必须是**交换机**：核心若被命名为路由器（CoreR1），
                # 往它上面分配 FastEthernet0/N 会写出该型号不存在的端口。
                if core_name and type_of.get(core_name) == "switch":
                    target = core_name
                else:
                    target = access_switches[0] if access_switches else None
            if host is not None:
                break
        if host is not None:
            if target is None:
                warnings.append(f"{host} 连接到 {peer} 不合规且无处可改接，已保留。")
                clean.append(dict(link))
            else:
                # 首选目标满了就退到其它同层交换机（而不是复用已占端口）
                candidates = [target] + [sw for sw in access_switches if sw != target]
                new_switch, new_port = allocate(candidates, host)
                warnings.append(
                    f"{host}（{type_of[host]}）原连接 {peer} 不合规，"
                    f"已改接到 {new_switch} 的 {new_port}。"
                )
                clean.append(
                    {"src": host, "src_port": host_port, "dst": new_switch, "dst_port": new_port}
                )
            continue
        clean.append(dict(link))

    # 3) 端口去重：同一端口被多条链路占用时保留第一条，其余改到该交换机的空闲端口。
    #    放在最后做，避免为"马上要被移除的链路"做无谓改号（也就不会多打无关警告）。
    #    只对**交换机**改号：交换机的端口池是 24 个 FastEthernet0/N，而 2811 路由器
    #    只有 FE0/0-0/1、PC 只有一个 NIC——对它们"随便找个空闲端口"会写出不存在的端口，
    #    因此这类重复留给 build_topology_xml 报错（宁可报错，也不写错）。
    switch_pool = {n for n in names if type_of.get(n) == "switch"}
    claimed: dict[str, set[str]] = {dev: set() for dev in used_ports}
    deduped: list[dict[str, str]] = []
    for link in clean:
        fixed = dict(link)
        for end, port_key in (("src", "src_port"), ("dst", "dst_port")):
            dev = fixed.get(end)
            port = fixed.get(port_key)
            if dev not in claimed or not isinstance(port, str) or not port:
                continue
            # 端口比较前先归一化：FastEthernet0/1 与 FastEthernet0/01 是同一物理端口
            # （对抗式复核 A8：按字符串比较会让查重被绕过）
            if spec_contract.normalize_port(port) in claimed[dev] and dev in switch_pool:
                _switch, new_port = allocate([dev], dev)
                warnings.append(
                    f"{dev} 的端口 {port} 被多条链路占用（一个端口不能接两台设备），"
                    f"已把重复的那条改到 {new_port}。"
                )
                fixed[port_key] = new_port
            claimed[dev].add(spec_contract.normalize_port(fixed[port_key]))
        deduped.append(fixed)
    clean = deduped

    # 返回新字典：不改写调用方的 spec（对抗式复核 B-6）
    return {**spec, "devices": devices, "links": clean, "warnings": warnings}
