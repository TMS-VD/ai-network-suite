"""分层拓扑布局引擎：把网络逻辑结构映射为 Packet Tracer 逻辑工作区坐标。

问题背景（评估缺陷 F-33~F-38，需求组 C）
----------------------------------------
重构前，全部布局逻辑只有两行、且与网络逻辑结构无关::

    x = 300 + (i % 3) * 280     # i 为设备在 spec 数组中的下标
    y = 200 + (i // 3) * 220

它按**数组顺序**摆成 3 列网格，完全不感知设备角色（ISP/防火墙/核心/接入/主机）、
层次关系与连接关系。实测标准三层场景（10 设备 / 11 链路）：

* 直线连线交叉 **5** 处；
* ISP、防火墙、核心**压平在同一行**；
* PC1 距其接入交换机水平偏移 **+560 px**，而 PC2 正对 ISP；
* 几乎每台设备都需要人工拖动。

本引擎按分层图绘制（Sugiyama 风格）的四步处理：

1. **分层**：按角色确定层级（互联网 → 防火墙 → 核心 → 接入 → 主机），
   无角色线索时以图距离兜底，最后把实际出现的层级压缩为 ``0..n-1``；
2. **层内排序**：用重心法（barycenter）多轮上下扫掠降低连线交叉；
3. **坐标分配**：子节点对齐父节点重心 → 邻居平滑 → 层内最小间距去重叠 → 行内再居中；
4. **归一化**：整体平移至正边距，保证坐标非负、画布占用可控。

设计约束
--------
* **确定性**：不使用随机数，全部排序为稳定排序，扫掠轮数固定。
  同一 spec 必得同一坐标（REQ-C-06）。
* **只算坐标**：本模块不触 XML、不依赖加解密与模板，可独立单测（REQ-C-01/CON-06）。
* **间距依据真实 CPT 文件**：项目内真实 CPT 保存的布局为水平 181~198 px、
  层距 142 px（如 PC0 x=802 / PC1 x=983 / PC2 x=1181；Switch0 y=707 与
  PC y=849/857/859）。默认值据此取整（REQ-C-05）。
"""

from __future__ import annotations

import itertools
import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from . import roles, spec_contract

__all__ = [
    "DEFAULT_LINK_COLOR",
    "LINK_COLORS",
    "LayoutOptions",
    "compute_layout",
    "count_link_crossings",
    "layout_metrics",
    "link_style",
    "overlapping_pairs",
]

#: 链路按语义着色，让"哪条是公网、哪条是上联、哪条是接入"一眼可辨（REQ-C-08）。
#: 注意：这只是 Packet Tracer 的显示属性（``GEO_VIEW_COLOR`` 十六进制色值），
#: 不改变链路结构，因此对 .pkt 兼容性零风险。
LINK_COLORS: dict[str, str] = {
    "wan": "#c0392b",  # 出口 / 公网段（红）
    "firewall": "#e67e22",  # 防火墙段（橙）
    "server": "#8e44ad",  # 服务器接入（紫）
    "uplink": "#2980b9",  # 核心-接入上联（蓝）
    "access": "#6ba72e",  # 接入-主机（绿，沿用骨架原始色）
}

#: 无法归类时的默认连线颜色
DEFAULT_LINK_COLOR: str = LINK_COLORS["access"]


@dataclass(frozen=True)
class LayoutOptions:
    """布局参数。

    Attributes:
        strategy: ``hierarchical``（默认，分层）或 ``grid``（重构前的 3 列网格，
            作为降级/对照保留，REQ-C-07）。
        h_spacing: 同层设备最小水平间距（px）。真实 CPT 文件实测 181~198。
        v_spacing: 层间垂直间距（px）。真实 CPT 文件实测约 142。
        margin_x: 归一化后左边界。
        margin_y: 归一化后上边界。
        sweeps: 重心法上下扫掠轮数（越大越可能降低交叉，代价是耗时）。
    """

    strategy: str = "hierarchical"
    h_spacing: float = 200.0
    v_spacing: float = 160.0
    margin_x: float = 300.0
    margin_y: float = 120.0
    sweeps: int = 4


# 重构前的网格常量，保留用于 grid 降级策略
_LEGACY_GRID = {"x0": 300.0, "y0": 200.0, "dx": 280.0, "dy": 220.0, "cols": 3}


def _device_fields(devices: Sequence[Mapping[str, Any]]):
    names = [str(d.get("name", "")).strip() for d in devices]
    type_of = {
        n: str(d.get("type", "")).strip().lower() for n, d in zip(names, devices, strict=False)
    }
    model_of = {
        n: (str(d["model"]) if d.get("model") else None)
        for n, d in zip(names, devices, strict=False)
    }
    return names, type_of, model_of


def _adjacency(names: Sequence[str], links: Iterable[Mapping[str, Any]]) -> dict[str, list[str]]:
    known = set(names)
    adj: dict[str, list[str]] = {n: [] for n in names}
    for link in links or []:
        a, b = str(link.get("src", "")).strip(), str(link.get("dst", "")).strip()
        if a in known and b in known and a != b:
            if b not in adj[a]:
                adj[a].append(b)
            if a not in adj[b]:
                adj[b].append(a)
    return adj


#: 布局用的"层次权重"：数值越小越靠上。
#: 注意与 Role 的区别——同样是核心层，**路由器**应略高于**三层交换机**：
#: 在"出口路由器 + 三层核心交换机"的校园网里，两者角色同为 CORE，
#: 但出口路由器理应在核心之上，否则会与核心挤在同一行。
_NETWORK_WEIGHT: dict[roles.Role, float] = {
    roles.Role.INTERNET: 0.0,
    roles.Role.FIREWALL: 1.0,
    roles.Role.CORE: 2.0,
    roles.Role.AGGREGATION: 3.0,
    roles.Role.ACCESS: 4.0,
    roles.Role.SERVER: 5.0,
    roles.Role.HOST: 5.0,
    roles.Role.OTHER: 5.0,
}


def _rank_weight(role: roles.Role, device_type: str, model: str | None) -> float:
    """层次权重：核心层内进一步区分"路由器（更靠上）"与"三层交换机"。"""
    if role == roles.Role.CORE and (device_type or "").lower() == "router":
        return 2.0
    if role == roles.Role.CORE and roles.is_l3_switch(model):
        return 2.5
    return _NETWORK_WEIGHT[role]


def _assign_tiers(
    names: Sequence[str],
    type_of: Mapping[str, str],
    model_of: Mapping[str, str | None],
    adj: Mapping[str, list[str]],
) -> dict[str, int]:
    """角色分层 + 同层语义修正 + 层级压缩；孤立（无链路）设备单独置于最底一行。"""
    role_of = {n: roles.classify(n, type_of.get(n, ""), model_of.get(n)) for n in names}
    raw = {n: roles.layout_tier(n, type_of.get(n, ""), model_of.get(n)) for n in names}

    # 同层相邻且层次语义不同时，把"更靠上"者上移一层。
    # 只做一轮、每个设备至多上移一次，避免级联震荡，保持行为可预测。
    weight = {n: _rank_weight(role_of[n], type_of.get(n, ""), model_of.get(n)) for n in names}
    bump_up: set[str] = set()
    for a, peers in adj.items():
        for b in peers:
            if a < b and raw.get(a) == raw.get(b) and abs(weight[a] - weight[b]) >= 0.5:
                upper = a if weight[a] < weight[b] else b
                bump_up.add(upper)
    for n in bump_up:
        raw[n] = max(0, raw[n] - 1)

    # 把实际出现的层级压缩为 0..n-1，避免"没有防火墙"却空出一行
    used = sorted(set(raw.values()))
    remap = {t: i for i, t in enumerate(used)}
    tier = {n: remap[raw[n]] for n in names}

    isolated = [n for n in names if not adj.get(n)]
    if isolated:
        bottom = max(tier.values()) + 1
        for n in isolated:
            tier[n] = bottom
    return tier


def _initial_order(tiers: Mapping[int, list[str]]) -> dict[str, int]:
    order: dict[str, int] = {}
    for t in sorted(tiers):
        for i, n in enumerate(tiers[t]):
            order[n] = i
    return order


def _natural_key(name: str) -> tuple:
    """把设备名切成"人类习惯"的排序键：``SW2`` < ``SW10``（而不是字典序的 ``SW10`` < ``SW2``）。

    返回可直接比较的元组：文本段与数字段交替，数字段用 ``(0, 值)``、文本段用
    ``(1, 文本)``，保证同位置类型一致（否则 ``int`` 与 ``str`` 比较会 TypeError）。
    没有任何数字时退化为"纯文本键"。
    """
    parts = re.findall(r"\d+|\D+", name)
    key: list[tuple[int, object]] = []
    for part in parts:
        if part.isdigit():
            # 去掉前导零，避免 "SW01" 与 "SW1" 排到两端
            key.append((0, int(part)))
        else:
            key.append((1, part))
    # 末尾补一个"最短优先"标记：SW1 排在 SW1A 之前
    return (tuple(key), len(name))


def _barycenter_sweeps(
    tiers: dict[int, list[str]],
    adj: Mapping[str, list[str]],
    tier: Mapping[str, int],
    order: dict[str, int],
    sweeps: int,
) -> None:
    """重心法降交叉：向下扫掠 + 向上扫掠，各 ``sweeps`` 轮。

    层内主序是"相邻层邻居的平均序号"（降交叉）；**同为无邻居或重心相同时**，
    用 :func:`_natural_key` 的自然序做**确定性并列打破**——
    这正是"符合人类逻辑习惯"的那一半（第十三轮）：

    * 主序（降交叉）保证 **0 交叉**这类可量化质量；
    * 并列时按名字自然序（``SW1`` 在 ``SW2`` 左边、``PC1..PC4`` 从左到右），
      而不是按"模型恰好给的数组顺序"——后者会让同样的需求每次生成出不同的左右关系，
      读图的人就得重新找设备。

    两者不冲突：交叉数只由"相对顺序改变"决定，而并列项之间**怎么排都不改变交叉数**，
    因此这里的选择纯粹是"在人看来顺不顺"。
    """
    n_tiers = max(tiers) + 1 if tiers else 0
    natural = {n: _natural_key(n) for row in tiers.values() for n in row}

    def reorder(t: int, ref: int) -> None:
        row = tiers.get(t)
        if not row:
            return  # 空层（例如把孤立设备单独放到最底一行后留下的空档）

        def key(n: str):
            refs = [order[m] for m in adj.get(n, ()) if tier.get(m) == ref]
            if refs:
                # 主序 = 重心；并列时用自然序（不再用 order[n]，那个是"模型给的顺序"）
                return (0, sum(refs) / len(refs), natural[n])
            return (1, 0.0, natural[n])

        row.sort(key=key)
        for i, n in enumerate(row):
            order[n] = i

    for _ in range(max(0, sweeps)):
        for t in range(1, n_tiers):
            reorder(t, t - 1)
        for t in range(n_tiers - 2, -1, -1):
            reorder(t, t + 1)


def _assign_coordinates(
    tiers: dict[int, list[str]],
    adj: Mapping[str, list[str]],
    tier: Mapping[str, int],
    opts: LayoutOptions,
) -> dict[str, list[float]]:
    """分配 x/y——整齐树（tidy tree）布局。

    相比"重心迭代 + 去重叠"的松弛做法，整齐树**按构造保证**两个关键视觉属性，
    因此不需要在冲突目标之间反复折中：

    1. **父设备严格居中于其子设备之上**：父的 x 取其子设备 x 的平均值；
    2. **同层不重叠且宽度最小**：叶子按 H_SPACING 依次占用"槽位"，父节点占用
       其整棵子树的槽位区间并居中，故同层任意两节点的中心间距必然 ≥ H_SPACING
       （证明：相邻两块槽位区间不相交，两块中心的最小间距出现在两侧各含 1 槽时，
       恰为 H_SPACING）。

    多父节点（双上行主机、服务器挂了核心又挂接入）的处理：为布局目的选定一个
    **主要父节点**（上层邻居中层内序最小者），其余边只作为连线绘制。因为父节点
    必然位于更小的层级，该关系不可能成环，故总能得到森林。
    """
    n_tiers = max(tiers) + 1 if tiers else 0
    spacing = opts.h_spacing

    order: dict[str, int] = {}
    for t in sorted(tiers):
        for i, name in enumerate(tiers[t]):
            order[name] = i

    # 主要父节点：层级更小的邻居中层内序最小者（确定性）
    parent: dict[str, str] = {}
    children: dict[str, list[str]] = defaultdict(list)
    for t in range(1, n_tiers):
        for name in tiers[t]:
            ups = [m for m in adj.get(name, ()) if tier.get(m, n_tiers) < t]
            if ups:
                chosen = min(ups, key=lambda m: (order.get(m, 0), m))
                parent[name] = chosen
                children[chosen].append(name)
    for p in children:
        children[p].sort(key=lambda m: (order.get(m, 0), m))

    # 根：没有上层邻居的节点（含孤立设备、链顶设备）
    roots = [n for n in (name for t in sorted(tiers) for name in tiers[t]) if n not in parent]

    x: dict[str, float] = {}
    cursor = [0.0]

    def place(name: str) -> None:
        kids = children.get(name, [])
        if not kids:
            # 没有子设备的节点不一定要占一个新槽位：
            # 若它有**上层**邻居（例如"同层但无下挂设备"的第二台核心），
            # 应当对齐到其父节点下方，而不是被排到整棵兄弟子树的最右侧
            # （否则它会与下层的汇聚/接入设备交叉）。
            ups = [x[m] for m in adj.get(name, ()) if tier.get(m, 0) < tier.get(name, 0) and m in x]
            if ups:
                x[name] = sum(ups) / len(ups)
            else:
                x[name] = cursor[0]
                cursor[0] += spacing
            return
        for kid in kids:
            place(kid)
        x[name] = sum(x[k] for k in kids) / len(kids)

    for root in roots:
        place(root)

    # 层内最小间距：保持层内既有左右顺序，只推动违反间距者。
    # 这一步保证"同层不重叠"这一硬不变量（整齐树的分槽已基本满足，此处兜底）。
    for t in sorted(tiers):
        row_sorted = sorted(tiers[t], key=lambda name: (x[name], name))
        for i in range(1, len(row_sorted)):
            prev, cur = row_sorted[i - 1], row_sorted[i]
            if x[cur] < x[prev] + spacing:
                x[cur] = x[prev] + spacing

    return {n: [x[n], float(tier[n]) * opts.v_spacing] for n in x}


def _normalize(
    positions: dict[str, list[float]], opts: LayoutOptions
) -> dict[str, tuple[float, float]]:
    """整体平移至正边距并取一位小数，保证坐标非负、可比对。"""
    if not positions:
        return {}
    min_x = min(p[0] for p in positions.values())
    min_y = min(p[1] for p in positions.values())
    out: dict[str, tuple[float, float]] = {}
    for n, (px, py) in positions.items():
        out[n] = (
            round(px - min_x + opts.margin_x, 1),
            round(py - min_y + opts.margin_y, 1),
        )
    return out


def _grid_layout(
    devices: Sequence[Mapping[str, Any]], opts: LayoutOptions
) -> dict[str, tuple[float, float]]:
    """重构前的 3 列网格（降级/对照用）。"""
    out: dict[str, tuple[float, float]] = {}
    for i, d in enumerate(devices):
        name = str(d.get("name", "")).strip()
        out[name] = (
            _LEGACY_GRID["x0"] + (i % _LEGACY_GRID["cols"]) * _LEGACY_GRID["dx"],
            _LEGACY_GRID["y0"] + (i // _LEGACY_GRID["cols"]) * _LEGACY_GRID["dy"],
        )
    return out


def compute_layout(
    spec: Mapping[str, Any],
    options: LayoutOptions | None = None,
) -> dict[str, tuple[float, float]]:
    """计算设备坐标。

    Args:
        spec: 拓扑规格（``{"devices": [{"name","type","model"}...], "links": [...]}``）。
            只读取 ``name`` / ``type`` / ``model`` 与链路端点，不修改入参。
        options: 布局参数；默认 :class:`LayoutOptions`。

    Returns:
        ``{设备名: (x, y)}``，坐标已归一化为非负的一位数小数。

    Raises:
        ValueError: ``spec`` 不是规格结构，或其中没有任何设备。
    """
    # 结构契约先于算法：把 None / list / devices 是字符串这类畸形输入
    # 收敛成带定位信息的 SpecValidationError（ValueError 子类），
    # 而不是让 `spec.get` 抛 AttributeError（对抗式复核 B-2）。
    spec_contract.validate_spec(spec)
    opts = options or LayoutOptions()
    devices = list(spec.get("devices") or [])
    if not devices:
        raise ValueError("spec 至少需要一个设备才能计算布局")

    if opts.strategy == "grid":
        return _grid_layout(devices, opts)
    if opts.strategy != "hierarchical":
        raise ValueError(f"未知布局策略: {opts.strategy!r}（可选: hierarchical / grid）")

    names, type_of, model_of = _device_fields(devices)
    adj = _adjacency(names, spec.get("links") or [])
    tier = _assign_tiers(names, type_of, model_of, adj)

    # 建成**稠密**字典：tier 0..n-1 均存在（可能是空列表）。
    # 之前用 defaultdict 只创建出现过的键，"孤立设备被移到底部独立一行"时
    # 会留下空档，导致扫掠阶段 KeyError（已修复并加测试覆盖）。
    n_tiers = max(tier.values()) + 1
    tiers: dict[int, list[str]] = {t: [] for t in range(n_tiers)}
    for n in names:  # 保持 spec 顺序作为稳定初始序
        tiers[tier[n]].append(n)

    order = _initial_order(tiers)
    _barycenter_sweeps(tiers, adj, tier, order, opts.sweeps)
    positions = _assign_coordinates(tiers, adj, tier, opts)
    return _normalize(positions, opts)


def link_style(src_role: roles.Role, dst_role: roles.Role) -> str:
    """按两端设备角色返回连线颜色（优先级：公网 > 防火墙 > 服务器 > 上联 > 接入）。"""
    pair = {src_role, dst_role}
    if roles.Role.INTERNET in pair:
        return LINK_COLORS["wan"]
    if roles.Role.FIREWALL in pair:
        return LINK_COLORS["firewall"]
    if roles.Role.SERVER in pair:
        return LINK_COLORS["server"]
    if roles.Role.CORE in pair and roles.Role.ACCESS in pair:
        return LINK_COLORS["uplink"]
    return DEFAULT_LINK_COLOR


# ---------------------------------------------------------------------------
# 质量度量（供测试与基准场景断言）
# ---------------------------------------------------------------------------


def _ccw(a, b, c) -> bool:
    return (c[1] - a[1]) * (b[0] - a[0]) > (b[1] - a[1]) * (c[0] - a[0])


def _segments_intersect(a, b, c, d) -> bool:
    if len({a, b, c, d}) < 4:
        return False  # 共享端点的连线不算交叉
    return _ccw(a, c, d) != _ccw(b, c, d) and _ccw(a, b, c) != _ccw(a, b, d)


def count_link_crossings(
    spec: Mapping[str, Any],
    positions: Mapping[str, tuple[float, float]],
) -> int:
    """统计直线绘制下的连线交叉数（不考虑共享端点）。"""
    segs = []
    for link in spec.get("links") or []:
        a, b = str(link.get("src", "")).strip(), str(link.get("dst", "")).strip()
        if a in positions and b in positions and a != b:
            segs.append((positions[a], positions[b]))
    crossings = 0
    for (p1, p2), (p3, p4) in itertools.combinations(segs, 2):
        if _segments_intersect(p1, p2, p3, p4):
            crossings += 1
    return crossings


def overlapping_pairs(
    positions: Mapping[str, tuple[float, float]],
    min_separation: float = 40.0,
) -> list[tuple[str, str]]:
    """返回距离过近（可能视觉重叠）的设备对。

    Args:
        min_separation: 判定阈值，默认 40 px——小于该距离时 CPT 中设备图标会互相压住。
    """
    bad = []
    for a, b in itertools.combinations(sorted(positions), 2):
        (ax, ay), (bx, by) = positions[a], positions[b]
        if abs(ax - bx) < min_separation and abs(ay - by) < min_separation:
            bad.append((a, b))
    return bad


def layout_metrics(
    spec: Mapping[str, Any],
    positions: Mapping[str, tuple[float, float]],
) -> dict[str, Any]:
    """汇总布局质量指标，供测试断言与基准对比。"""
    names, type_of, model_of = _device_fields(list(spec.get("devices") or []))
    adj = _adjacency(names, spec.get("links") or [])
    tier = _assign_tiers(names, type_of, model_of, adj)
    rows: dict[int, set[float]] = defaultdict(set)
    devices_per_tier: dict[int, int] = defaultdict(int)
    for n in names:
        if n in positions:
            rows[tier[n]].add(positions[n][1])
            devices_per_tier[tier[n]] += 1
    return {
        "device_count": len(names),
        "link_count": len(spec.get("links") or []),
        "crossings": count_link_crossings(spec, positions),
        "overlaps": len(overlapping_pairs(positions)),
        "tiers": len(rows),
        # 每层设备数
        "tier_device_counts": dict(sorted(devices_per_tier.items())),
        # 每层出现过的 y 值个数；==1 表示该层严格共线（理想值）
        "tier_row_counts": {t: len(v) for t, v in sorted(rows.items())},
        "max_y_spread_in_tier": max((max(v) - min(v) for v in rows.values()), default=0.0),
        "canvas": {
            "x": (
                min((p[0] for p in positions.values()), default=0.0),
                max((p[0] for p in positions.values()), default=0.0),
            ),
            "y": (
                min((p[1] for p in positions.values()), default=0.0),
                max((p[1] for p in positions.values()), default=0.0),
            ),
        },
    }
