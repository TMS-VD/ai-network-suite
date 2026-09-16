"""分层布局引擎测试：交叉数 / 重叠 / 层级 / 对齐 / 确定性 / 降级 / 边界场景。

对应需求 REQ-C-01~C-11。断言对象是**可量化的布局质量指标**，而不是坐标字面量，
这样调整间距参数不会误伤测试。

基准场景（REQ-C-11 要求 ≥3 个）：中型公司三层架构、校园网、数据中心。
另有边界场景：单设备、全部孤立、无边界设备、双出口冗余、孤立设备混入。
"""

from __future__ import annotations

import itertools
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

from ai_network_suite import layout, pkt_crypto, roles, topology_builder
from ai_network_suite import topology_quality as tq

# ---------------------------------------------------------------------------
# 基准场景
# ---------------------------------------------------------------------------

#: 中型公司：ISP + 防火墙 + 3560 核心 + 2×2960 接入（双上行）+ 4 PC + 1 Server
MEDIUM_COMPANY: dict = {
    "devices": [
        {"name": "ISP1", "type": "router"},
        {"name": "FW1", "type": "router"},
        {"name": "CoreSW", "type": "switch", "model": "3560-24PS"},
        {"name": "SW1", "type": "switch", "model": "2960-24TT"},
        {"name": "SW2", "type": "switch", "model": "2960-24TT"},
        {"name": "PC1", "type": "pc"},
        {"name": "PC2", "type": "pc"},
        {"name": "PC3", "type": "pc"},
        {"name": "PC4", "type": "pc"},
        {"name": "Server1", "type": "server"},
    ],
    "links": [
        {"src": "ISP1", "src_port": "FastEthernet0/0", "dst": "FW1", "dst_port": "FastEthernet0/0"},
        {
            "src": "FW1",
            "src_port": "FastEthernet0/1",
            "dst": "CoreSW",
            "dst_port": "FastEthernet0/1",
        },
        {
            "src": "CoreSW",
            "src_port": "FastEthernet0/2",
            "dst": "SW1",
            "dst_port": "FastEthernet0/1",
        },
        {
            "src": "CoreSW",
            "src_port": "FastEthernet0/3",
            "dst": "SW1",
            "dst_port": "FastEthernet0/2",
        },
        {
            "src": "CoreSW",
            "src_port": "FastEthernet0/4",
            "dst": "SW2",
            "dst_port": "FastEthernet0/1",
        },
        {
            "src": "CoreSW",
            "src_port": "FastEthernet0/5",
            "dst": "SW2",
            "dst_port": "FastEthernet0/2",
        },
        {
            "src": "CoreSW",
            "src_port": "FastEthernet0/6",
            "dst": "Server1",
            "dst_port": "FastEthernet0",
        },
        {"src": "SW1", "src_port": "FastEthernet0/3", "dst": "PC1", "dst_port": "FastEthernet0"},
        {"src": "SW1", "src_port": "FastEthernet0/4", "dst": "PC2", "dst_port": "FastEthernet0"},
        {"src": "SW2", "src_port": "FastEthernet0/3", "dst": "PC3", "dst_port": "FastEthernet0"},
        {"src": "SW2", "src_port": "FastEthernet0/4", "dst": "PC4", "dst_port": "FastEthernet0"},
    ],
}

#: 校园网：核心 + 2 接入 + 多 VLAN + 2 台服务器 + 出口路由器
CAMPUS: dict = {
    "devices": [
        {"name": "R1", "type": "router"},
        {"name": "CoreSW", "type": "switch", "model": "3560-24PS"},
        {"name": "SW1", "type": "switch"},
        {"name": "SW2", "type": "switch"},
        {"name": "PC1", "type": "pc"},
        {"name": "PC2", "type": "pc"},
        {"name": "PC3", "type": "pc"},
        {"name": "PC4", "type": "pc"},
        {"name": "SRV1", "type": "server"},
        {"name": "SRV2", "type": "server"},
    ],
    "links": [
        {"src": "R1", "dst": "CoreSW"},
        {"src": "CoreSW", "dst": "SW1"},
        {"src": "CoreSW", "dst": "SW2"},
        {"src": "CoreSW", "dst": "SRV1"},
        {"src": "CoreSW", "dst": "SRV2"},
        {"src": "SW1", "dst": "PC1"},
        {"src": "SW1", "dst": "PC2"},
        {"src": "SW2", "dst": "PC3"},
        {"src": "SW2", "dst": "PC4"},
    ],
}

#: 数据中心：2 核心 + 2 汇聚 + 2 接入 + 服务器，双链路冗余
DATACENTER: dict = {
    "devices": [
        {"name": "ISP1", "type": "router"},
        {"name": "FW1", "type": "router"},
        {"name": "CoreSW1", "type": "switch", "model": "3560-24PS"},
        {"name": "CoreSW2", "type": "switch", "model": "3560-24PS"},
        {"name": "AggSW1", "type": "switch"},
        {"name": "AggSW2", "type": "switch"},
        {"name": "AccSW1", "type": "switch"},
        {"name": "AccSW2", "type": "switch"},
        {"name": "SRV1", "type": "server"},
        {"name": "SRV2", "type": "server"},
    ],
    "links": [
        {"src": "ISP1", "dst": "FW1"},
        {"src": "FW1", "dst": "CoreSW1"},
        {"src": "FW1", "dst": "CoreSW2"},
        {"src": "CoreSW1", "dst": "AggSW1"},
        {"src": "CoreSW1", "dst": "AggSW2"},
        {"src": "CoreSW2", "dst": "AggSW1"},
        {"src": "CoreSW2", "dst": "AggSW2"},
        {"src": "AggSW1", "dst": "AccSW1"},
        {"src": "AggSW2", "dst": "AccSW2"},
        {"src": "AccSW1", "dst": "SRV1"},
        {"src": "AccSW2", "dst": "SRV2"},
    ],
}

BENCHMARKS = {
    "中型公司": MEDIUM_COMPANY,
    "校园网": CAMPUS,
    "数据中心": DATACENTER,
}

#: 各基准场景在"分层 + 直线连线"画法下**可达的最小交叉数**。
#:
#: 中型公司与校园网是树状结构，可做到 0；
#: 数据中心的核心层与汇聚层之间是 2x2 全互联（K2,2）：两条层各占一行时，
#: CoreSW1→AggSW2 与 CoreSW2→AggSW1 必然相交，故可达下界为 1。
#: 因此这里断言"达到该下界"，而不是不切实际地一律要求 0。
MIN_CROSSINGS = {"中型公司": 0, "校园网": 0, "数据中心": 1}


class TestBenchmarkScenarios(unittest.TestCase):
    """三个基准场景都必须满足布局质量下限（REQ-C-03/C-04/C-05/C-11）。"""

    def test_reaches_min_crossings(self):
        """每个基准场景都应达到其可达的最小交叉数（REQ-C-03）。"""
        for label, spec in BENCHMARKS.items():
            with self.subTest(scenario=label):
                pos = layout.compute_layout(spec)
                self.assertEqual(
                    layout.count_link_crossings(spec, pos),
                    MIN_CROSSINGS[label],
                    f"{label}: 未达到可达的最小交叉数",
                )

    def test_hierarchical_beats_legacy_grid(self):
        """分层布局相对重构前的 3 列网格必须有确定的可量化改进。"""
        for label, spec in BENCHMARKS.items():
            with self.subTest(scenario=label):
                hier = layout.compute_layout(spec)
                grid = layout.compute_layout(spec, layout.LayoutOptions(strategy="grid"))
                self.assertLessEqual(
                    layout.count_link_crossings(spec, hier),
                    layout.count_link_crossings(spec, grid),
                    f"{label}: 分层布局的交叉数不应多于旧网格",
                )
        # 中型公司：实测 5 -> 0（评估报告 5.3 节的基线）
        grid = layout.compute_layout(MEDIUM_COMPANY, layout.LayoutOptions(strategy="grid"))
        hier = layout.compute_layout(MEDIUM_COMPANY)
        self.assertEqual(layout.count_link_crossings(MEDIUM_COMPANY, grid), 5)
        self.assertEqual(layout.count_link_crossings(MEDIUM_COMPANY, hier), 0)

    def test_no_overlaps(self):
        for label, spec in BENCHMARKS.items():
            with self.subTest(scenario=label):
                pos = layout.compute_layout(spec)
                self.assertEqual(layout.overlapping_pairs(pos), [], f"{label}: 不应有设备重叠")

    def test_each_tier_on_single_row(self):
        """同一层级的设备必须严格共线（y 相同）。"""
        for label, spec in BENCHMARKS.items():
            with self.subTest(scenario=label):
                pos = layout.compute_layout(spec)
                metrics = layout.layout_metrics(spec, pos)
                self.assertEqual(
                    metrics["max_y_spread_in_tier"],
                    0.0,
                    f"{label}: 同层设备应共线",
                )
                self.assertEqual(
                    set(metrics["tier_row_counts"].values()),
                    {1},
                    f"{label}: 每层只应占一行",
                )

    def test_coordinates_non_negative_and_bounded(self):
        for label, spec in BENCHMARKS.items():
            with self.subTest(scenario=label):
                pos = layout.compute_layout(spec)
                for name, (x, y) in pos.items():
                    self.assertGreaterEqual(x, 0, f"{label}/{name}: x 不应为负")
                    self.assertGreaterEqual(y, 0, f"{label}/{name}: y 不应为负")
                metrics = layout.layout_metrics(spec, pos)
                self.assertLess(metrics["canvas"]["x"][1], 4000, f"{label}: 画布不应过宽")
                self.assertLess(metrics["canvas"]["y"][1], 3000, f"{label}: 画布不应过高")

    def test_same_tier_min_horizontal_separation(self):
        """同层任意两设备的水平间距不小于 h_spacing（不重叠的强保证）。"""
        opts = layout.LayoutOptions()
        for label, spec in BENCHMARKS.items():
            with self.subTest(scenario=label):
                pos = layout.compute_layout(spec, opts)
                by_row: dict[float, list[float]] = {}
                for x, y in pos.values():
                    by_row.setdefault(y, []).append(x)
                for y, xs in by_row.items():
                    xs.sort()
                    for a, b in itertools.pairwise(xs):
                        self.assertGreaterEqual(
                            b - a,
                            opts.h_spacing - 1e-6,
                            f"{label}: y={y} 行内间距 {b - a} < {opts.h_spacing}",
                        )


class TestAlignment(unittest.TestCase):
    """父设备应居中于其子设备之上——这是"不需要人工拖动"的关键视觉属性。"""

    def test_access_switch_centered_over_its_pcs(self):
        pos = layout.compute_layout(MEDIUM_COMPANY)
        for sw, kids in (("SW1", ["PC1", "PC2"]), ("SW2", ["PC3", "PC4"])):
            with self.subTest(switch=sw):
                kids_center = sum(pos[k][0] for k in kids) / len(kids)
                self.assertAlmostEqual(
                    pos[sw][0],
                    kids_center,
                    delta=1.0,
                    msg=f"{sw} 应居中于 {kids} 之上",
                )

    def test_siblings_grouped_under_same_parent(self):
        """同一交换机下的 PC 必须相邻（中间不插别的设备的子节点）。"""
        pos = layout.compute_layout(MEDIUM_COMPANY)
        bottom = sorted(
            (n for n in pos if roles.classify(n, _type_of(MEDIUM_COMPANY, n)) == roles.Role.HOST),
            key=lambda n: pos[n][0],
        )
        self.assertEqual(bottom, ["PC1", "PC2", "PC3", "PC4"])

    def test_edge_chain_vertically_aligned(self):
        """ISP → 防火墙 → 核心 应大致处于同一竖列，避免斜向漂移。"""
        pos = layout.compute_layout(MEDIUM_COMPANY)
        xs = [pos["ISP1"][0], pos["FW1"][0], pos["CoreSW"][0]]
        self.assertLess(max(xs) - min(xs), 1.0, "边界链路应垂直对齐")


class TestDeterminism(unittest.TestCase):
    """REQ-C-06：同一 spec 必得同一坐标。"""

    def test_repeated_runs_identical(self):
        for label, spec in BENCHMARKS.items():
            with self.subTest(scenario=label):
                self.assertEqual(layout.compute_layout(spec), layout.compute_layout(spec))

    def test_reordered_input_still_produces_valid_layout(self):
        """spec 内设备的书写顺序只作为稳定的平局裁决，不得破坏布局不变量。"""
        reordered = {
            "devices": list(reversed(MEDIUM_COMPANY["devices"])),
            "links": list(MEDIUM_COMPANY["links"]),
        }
        pos = layout.compute_layout(reordered)
        self.assertEqual(set(pos), set(layout.compute_layout(MEDIUM_COMPANY)))
        metrics = layout.layout_metrics(reordered, pos)
        self.assertEqual(metrics["crossings"], 0)
        self.assertEqual(metrics["overlaps"], 0)
        self.assertEqual(metrics["max_y_spread_in_tier"], 0.0)


class TestGridFallback(unittest.TestCase):
    """REQ-C-07：旧网格作为可选降级策略保留，行为与重构前一致。"""

    def test_grid_reproduces_legacy_placement(self):
        pos = layout.compute_layout(MEDIUM_COMPANY, layout.LayoutOptions(strategy="grid"))
        # 重构前的实现：x = 300 + (i%3)*280, y = 200 + (i//3)*220
        self.assertEqual(pos["ISP1"], (300.0, 200.0))
        self.assertEqual(pos["CoreSW"], (860.0, 200.0))
        self.assertEqual(pos["Server1"], (300.0, 860.0))

    def test_grid_has_more_crossings_than_hierarchical(self):
        """保留对照：说明分层布局确实解决了问题（重构前实测 5 处交叉）。"""
        grid = layout.compute_layout(MEDIUM_COMPANY, layout.LayoutOptions(strategy="grid"))
        hier = layout.compute_layout(MEDIUM_COMPANY)
        self.assertEqual(layout.count_link_crossings(MEDIUM_COMPANY, grid), 5)
        self.assertEqual(layout.count_link_crossings(MEDIUM_COMPANY, hier), 0)

    def test_firewall_is_above_core_even_without_isp(self):
        """没有 ISP 时，防火墙仍必须比核心交换机高一层。

        变异测试（第二轮复核 M11）把 `roles` 里 FIREWALL 的层级从 1 改成 2（=核心层），
        结果两者被压到**同一行**——而全套测试仍然全绿。含 ISP 的场景会被分层权重
        掩盖，因此必须用"无 ISP"场景锁定该层级关系。
        """
        self.assertLess(
            roles.layout_tier("FW1", "router"),
            roles.layout_tier("CoreSW", "switch", "3560-24PS"),
            "防火墙层级必须高于核心层",
        )
        spec = {
            "devices": [
                {"name": "FW1", "type": "router"},
                {"name": "CoreSW", "type": "switch", "model": "3560-24PS"},
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {
                    "src": "FW1",
                    "src_port": "FastEthernet0/0",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "CoreSW",
                    "src_port": "FastEthernet0/2",
                    "dst": "SW1",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/2",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                },
            ],
        }
        pos = layout.compute_layout(spec)
        self.assertLess(pos["FW1"][1], pos["CoreSW"][1], "防火墙必须在核心层之上")
        self.assertLess(pos["CoreSW"][1], pos["SW1"][1], "核心层必须在接入层之上")
        self.assertLess(pos["SW1"][1], pos["PC1"][1], "接入层必须在主机之上")

    def test_unknown_strategy_raises(self):
        with self.assertRaises(ValueError):
            layout.compute_layout(MEDIUM_COMPANY, layout.LayoutOptions(strategy="nope"))

    def test_empty_spec_raises(self):
        with self.assertRaises(ValueError):
            layout.compute_layout({"devices": [], "links": []})

    def test_malformed_spec_raises_value_error_not_attribute_error(self):
        """畸形输入必须是 ValueError（带字段定位），不能是裸 AttributeError。

        对抗式复核 B-2：``compute_layout(None)`` 曾抛
        ``AttributeError: 'NoneType' object has no attribute 'get'``——
        docstring 声称的契约是 ValueError，调用方（CLI/GUI）也只兜 ValueError。
        """
        cases = [
            (None, "spec 必须是 dict"),
            ([1, 2], "spec 必须是 dict"),
            ({"devices": "abc"}, "devices 必须是列表"),
            ({"devices": [None]}, "devices[0] 必须是对象"),
            ({"devices": [{"type": "switch"}]}, "缺少有效的 name"),
            ({"links": "xy"}, "links 必须是列表"),
        ]
        for spec, expected in cases:
            with self.subTest(spec=spec):
                with self.assertRaises(ValueError) as ctx:
                    layout.compute_layout(spec)
                self.assertIn(expected, str(ctx.exception))

    def test_duplicate_device_names_rejected(self):
        """重名设备会让"按名查表"的布局静默丢设备，必须报错而不是合并。"""
        spec = {
            "devices": [{"name": "PC1", "type": "pc"}, {"name": "PC1", "type": "pc"}],
            "links": [],
        }
        with self.assertRaises(ValueError) as ctx:
            layout.compute_layout(spec)
        self.assertIn("重复", str(ctx.exception))


class TestCrossingReductionSweepsBearWeight(unittest.TestCase):
    """证明"重心法多轮扫掠"这一段真的在承重（不是装饰）。

    变异测试（对抗式复核 C 组）曾指出：关掉 ``_barycenter_sweeps`` 时
    **没有任何断言失败**——整齐树布局"父设备居中于子设备之上"本身就消掉了
    基准场景里的交叉，于是整个扫掠阶段对断言不承重。

    这里分两层补上防护：

    1. 直接对扫掠函数做单元测试：给它一个**层内次序与邻居相反**的输入，
       断言它把层内顺序改成按邻居重心排序（关掉函数体这条必然变红）；
    2. 保留一个"输入顺序被打乱仍能 0 交叉"的场景作为端到端回归。

    覆盖边界（诚实说明）：向上扫掠与向下扫掠在同一次调用内交替执行，而本布局
    模型下"单纯把上下顺序对调"会收敛到同一结果，因此只能通过向下扫掠的
    鉴别性断言 + 端到端 0 交叉来覆盖该阶段，不再单列向上扫掠的断言。
    """

    #: 输入顺序被打乱（SW2 的主机排在 SW1 的主机之前）仍应得到 0 交叉
    SCRAMBLED: ClassVar[dict] = {
        "devices": [
            {"name": "ISP1", "type": "router"},
            {"name": "FW1", "type": "router"},
            {"name": "CoreSW", "type": "switch", "model": "3560-24PS"},
            {"name": "SW1", "type": "switch", "model": "2960-24TT"},
            {"name": "SW2", "type": "switch", "model": "2960-24TT"},
            {"name": "PC3", "type": "pc"},
            {"name": "PC4", "type": "pc"},
            {"name": "PC1", "type": "pc"},
            {"name": "PC2", "type": "pc"},
        ],
        "links": [
            {
                "src": "ISP1",
                "src_port": "FastEthernet0/0",
                "dst": "FW1",
                "dst_port": "FastEthernet0/0",
            },
            {
                "src": "FW1",
                "src_port": "FastEthernet0/1",
                "dst": "CoreSW",
                "dst_port": "FastEthernet0/1",
            },
            {
                "src": "CoreSW",
                "src_port": "FastEthernet0/2",
                "dst": "SW1",
                "dst_port": "FastEthernet0/1",
            },
            {
                "src": "CoreSW",
                "src_port": "FastEthernet0/3",
                "dst": "SW2",
                "dst_port": "FastEthernet0/1",
            },
            {
                "src": "SW1",
                "src_port": "FastEthernet0/2",
                "dst": "PC1",
                "dst_port": "FastEthernet0",
            },
            {
                "src": "SW1",
                "src_port": "FastEthernet0/3",
                "dst": "PC2",
                "dst_port": "FastEthernet0",
            },
            {
                "src": "SW2",
                "src_port": "FastEthernet0/2",
                "dst": "PC3",
                "dst_port": "FastEthernet0",
            },
            {
                "src": "SW2",
                "src_port": "FastEthernet0/3",
                "dst": "PC4",
                "dst_port": "FastEthernet0",
            },
        ],
    }

    def test_scrambled_input_still_has_zero_crossings(self):
        pos = layout.compute_layout(self.SCRAMBLED)
        self.assertEqual(layout.count_link_crossings(self.SCRAMBLED, pos), 0)
        self.assertEqual(len(pos), len(self.SCRAMBLED["devices"]))

    # ------------------------------------------------------------------
    # 扫掠函数的单元测试（鉴别力：函数体被去掉时必须失败）
    # ------------------------------------------------------------------

    @staticmethod
    def _tiers():
        # 层 1 的次序（C2, C1）与层 0 的邻居关系相反：C1 属于 P1，C2 属于 P2
        tiers = {0: ["P1", "P2"], 1: ["C2", "C1"]}
        adj = {"P1": ["C1"], "P2": ["C2"], "C1": ["P1"], "C2": ["P2"]}
        tier = {"P1": 0, "P2": 0, "C1": 1, "C2": 1}
        return tiers, adj, tier

    def test_downward_sweep_sorts_tier_by_parent_order(self):
        """鉴别性断言：函数体被去掉（或 sweeps 被强制为 0）时这条必然失败。"""
        tiers, adj, tier = self._tiers()
        layout._barycenter_sweeps(tiers, adj, tier, layout._initial_order(tiers), sweeps=1)
        self.assertEqual(tiers[1], ["C1", "C2"], "层 1 未按父节点重心重排")

    def test_sweeps_are_idempotent_after_first_pass(self):
        """再扫一轮不应改变结果（收敛性：避免"越扫越乱"）。"""
        tiers, adj, tier = self._tiers()
        order = layout._initial_order(tiers)
        layout._barycenter_sweeps(tiers, adj, tier, order, sweeps=4)
        once = list(tiers[1])
        layout._barycenter_sweeps(tiers, adj, tier, order, sweeps=4)
        self.assertEqual(tiers[1], once)

    def test_zero_sweeps_is_a_noop(self):
        """``sweeps=0`` 明确表示"不扫掠"，便于对照实验。"""
        tiers, adj, tier = self._tiers()
        before = list(tiers[1])
        layout._barycenter_sweeps(tiers, adj, tier, layout._initial_order(tiers), sweeps=0)
        self.assertEqual(tiers[1], before)

    def test_default_sweeps_is_at_least_one(self):
        """默认配置必须真的扫掠（否则上面的能力在默认路径上被关掉）。"""
        self.assertGreaterEqual(layout.LayoutOptions().sweeps, 1)


class TestEdgeCases(unittest.TestCase):
    """退化输入必须优雅处理，不能抛异常（REQ-C-02 的降级要求）。"""

    def test_single_device_without_links(self):
        pos = layout.compute_layout({"devices": [{"name": "SW1", "type": "switch"}], "links": []})
        self.assertEqual(list(pos), ["SW1"])

    def test_all_isolated_devices(self):
        spec = {
            "devices": [{"name": "PC1", "type": "pc"}, {"name": "PC2", "type": "pc"}],
            "links": [],
        }
        pos = layout.compute_layout(spec)
        self.assertEqual(len(pos), 2)
        self.assertEqual(layout.count_link_crossings(spec, pos), 0)

    def test_isolated_device_kept_apart(self):
        """孤立设备应被放到单独一行，不与正常层级挤在一起。"""
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
                {"name": "Lonely", "type": "pc"},
            ],
            "links": [{"src": "SW1", "dst": "PC1"}],
        }
        pos = layout.compute_layout(spec)
        self.assertNotEqual(pos["Lonely"][1], pos["PC1"][1])

    def test_no_edge_device_compacts_tiers(self):
        """没有 ISP/防火墙时不应空出顶层。"""
        spec = {
            "devices": [
                {"name": "R1", "type": "router"},
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [{"src": "R1", "dst": "SW1"}, {"src": "SW1", "dst": "PC1"}],
        }
        pos = layout.compute_layout(spec)
        metrics = layout.layout_metrics(spec, pos)
        self.assertEqual(metrics["tiers"], 3)
        self.assertEqual(pos["R1"][1], min(p[1] for p in pos.values()))

    def test_dual_uplink_not_treated_as_two_parents(self):
        """双上行（两条线到同一父设备）不应产生重复邻居。"""
        pos = layout.compute_layout(MEDIUM_COMPANY)
        self.assertEqual(pos["SW1"][1], pos["SW2"][1])  # 同层

    def test_link_to_unknown_device_ignored_by_layout(self):
        spec = {
            "devices": [{"name": "SW1", "type": "switch"}],
            "links": [{"src": "SW1", "dst": "GHOST"}],
        }
        self.assertEqual(list(layout.compute_layout(spec)), ["SW1"])


class TestRoles(unittest.TestCase):
    """角色识别单一来源的正确性（REQ-D-09）。"""

    def test_classify_by_name_and_type(self):
        cases = [
            ("ISP1", "router", None, roles.Role.INTERNET),
            ("出口路由器", "router", None, roles.Role.INTERNET),
            ("FW1", "router", None, roles.Role.FIREWALL),
            ("防火墙", "router", None, roles.Role.FIREWALL),
            ("CoreSW", "switch", None, roles.Role.CORE),
            ("SW1", "switch", "2960-24TT", roles.Role.ACCESS),
            ("CoreSW", "switch", "3560-24PS", roles.Role.CORE),
            ("PC1", "pc", None, roles.Role.HOST),
            ("SRV1", "server", None, roles.Role.SERVER),
        ]
        for name, dtype, model, expected in cases:
            with self.subTest(name=name, dtype=dtype, model=model):
                self.assertEqual(roles.classify(name, dtype, model), expected)

    def test_l3_model_upgrades_switch_to_core(self):
        self.assertTrue(roles.is_l3_switch("3560-24PS"))
        self.assertFalse(roles.is_l3_switch("2960-24TT"))
        self.assertFalse(roles.is_l3_switch(None))

    def test_edge_detection_covers_all_legacy_keywords(self):
        """保持与重构前三处重复实现完全一致的关键词覆盖。"""
        for kw in roles.EDGE_KEYWORDS:
            with self.subTest(keyword=kw):
                self.assertTrue(roles.is_edge(f"dev-{kw}-1"))
        self.assertFalse(roles.is_edge("CoreSW"))

    def test_quality_module_uses_shared_keywords(self):
        self.assertIs(tq._FW_RE, roles.FIREWALL_KEYWORDS)
        self.assertIs(tq._CORE_RE, roles.CORE_KEYWORDS)


class TestTierRefinement(unittest.TestCase):
    """同层语义修正：核心层内"路由器"应高于"三层交换机"。"""

    def test_egress_router_above_l3_core(self):
        """校园网里 R1（出口路由器）与 CoreSW（三层核心）不应挤在同一行。"""
        pos = layout.compute_layout(CAMPUS)
        self.assertLess(pos["R1"][1], pos["CoreSW"][1], "出口路由器应在三层核心之上")

    def test_aggregation_below_core(self):
        """数据中心里汇聚层应位于核心层之下。"""
        pos = layout.compute_layout(DATACENTER)
        cores = max(pos["CoreSW1"][1], pos["CoreSW2"][1])
        aggs = min(pos["AggSW1"][1], pos["AggSW2"][1])
        self.assertLess(cores, aggs, "汇聚层应在核心层之下")

    def test_aggregation_administered_as_core_for_quality_checks(self):
        """质量检查的 *宽口径* 核心判定必须仍然覆盖汇聚设备（保持既有语义）。"""
        self.assertTrue(roles.is_core("AggSW1"))
        self.assertTrue(roles.is_core("汇聚交换机"))
        self.assertTrue(roles.is_aggregation("AggSW1"))
        self.assertFalse(roles.is_aggregation("CoreSW"))
        self.assertEqual(roles.classify("AggSW1", "switch"), roles.Role.AGGREGATION)
        self.assertEqual(roles.classify("CoreSW", "switch"), roles.Role.CORE)


class TestLinkStyle(unittest.TestCase):
    """链路按语义着色（REQ-C-08）。"""

    def test_wan_link_colored_distinctly(self):
        self.assertEqual(
            layout.link_style(roles.Role.INTERNET, roles.Role.FIREWALL),
            layout.LINK_COLORS["wan"],
        )

    def test_uplink_between_core_and_access(self):
        self.assertEqual(
            layout.link_style(roles.Role.CORE, roles.Role.ACCESS),
            layout.LINK_COLORS["uplink"],
        )

    def test_server_link_colored(self):
        self.assertEqual(
            layout.link_style(roles.Role.CORE, roles.Role.SERVER),
            layout.LINK_COLORS["server"],
        )

    def test_host_access_link_keeps_skeleton_color(self):
        self.assertEqual(
            layout.link_style(roles.Role.ACCESS, roles.Role.HOST),
            layout.LINK_COLORS["access"],
        )


class TestIntegrationWithPkt(unittest.TestCase):
    """端到端：布局引擎产出的坐标必须真的写进 .pkt 的逻辑工作区。"""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory(prefix="ans_test_layout_")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.pkt = Path(cls._tmp.name) / "layout.pkt"
        cls.spec = tq.sanitize_topology(dict(MEDIUM_COMPANY))
        topology_builder.build_pkt(cls.spec, out_path=str(cls.pkt))

    def _logical_positions(self) -> dict[str, tuple[float, float]]:
        import xml.etree.ElementTree as ET

        raw = pkt_crypto.decrypt_pkt_bytes(self.pkt.read_bytes())
        root = ET.fromstring(raw)
        out = {}
        for dev in root.findall(".//DEVICES/DEVICE"):
            name = (dev.findtext("./ENGINE/NAME") or "").strip()
            logical = dev.find("WORKSPACE/LOGICAL")
            out[name] = (float(logical.findtext("X")), float(logical.findtext("Y")))
        return out

    def test_pkt_positions_match_engine(self):
        self.assertEqual(self._logical_positions(), layout.compute_layout(self.spec))

    def test_pkt_layout_has_zero_crossings(self):
        self.assertEqual(
            layout.count_link_crossings(self.spec, self._logical_positions()),
            0,
        )

    def test_physical_slot_follows_logical_order(self):
        """REQ-C-09：物理槽顺序应与逻辑布局顺序一致。"""
        import xml.etree.ElementTree as ET

        raw = pkt_crypto.decrypt_pkt_bytes(self.pkt.read_bytes())
        root = ET.fromstring(raw)
        physical = {}
        for dev in root.findall(".//DEVICES/DEVICE"):
            name = (dev.findtext("./ENGINE/NAME") or "").strip()
            cpur = dev.find("WORKSPACE/PHYSICAL_CPUR")
            physical[name] = (float(cpur.findtext("X")), float(cpur.findtext("Y")))
        logical = self._logical_positions()
        by_logical = sorted(logical, key=lambda n: (logical[n][1], logical[n][0]))
        by_physical = sorted(physical, key=lambda n: (physical[n][1], physical[n][0]))
        self.assertEqual(by_logical, by_physical)

    def test_logical_and_physical_are_independent(self):
        """REQ-C-10：逻辑坐标与物理槽坐标必须彼此独立，不得被写成同一组值。"""
        import xml.etree.ElementTree as ET

        raw = pkt_crypto.decrypt_pkt_bytes(self.pkt.read_bytes())
        root = ET.fromstring(raw)
        identical = 0
        for dev in root.findall(".//DEVICES/DEVICE"):
            logical = dev.find("WORKSPACE/LOGICAL")
            cpur = dev.find("WORKSPACE/PHYSICAL_CPUR")
            if logical.findtext("X") == cpur.findtext("X") and logical.findtext(
                "Y"
            ) == cpur.findtext("Y"):
                identical += 1
        self.assertEqual(identical, 0, "逻辑坐标与物理槽坐标不应相同")

    def test_link_colors_and_lengths_written(self):
        import xml.etree.ElementTree as ET

        raw = pkt_crypto.decrypt_pkt_bytes(self.pkt.read_bytes())
        root = ET.fromstring(raw)
        colors = {c.findtext("GEO_VIEW_COLOR") for c in root.findall(".//LINKS/LINK/CABLE")}
        self.assertTrue(colors <= set(layout.LINK_COLORS.values()), f"出现未知色值: {colors}")
        self.assertGreater(len(colors), 1, "不同语义的链路应着不同颜色")
        lengths = {c.findtext("LENGTH") for c in root.findall(".//LINKS/LINK/CABLE")}
        self.assertNotEqual(lengths, {"1"}, "链路长度不应全部继承为常量 1")

    def test_cable_type_left_unmodified(self):
        """刻意不改写电缆类型：eCrossOver 未在真实 8.2 文件中出现，不做猜测。"""
        import xml.etree.ElementTree as ET

        raw = pkt_crypto.decrypt_pkt_bytes(self.pkt.read_bytes())
        root = ET.fromstring(raw)
        types = {c.findtext("TYPE") for c in root.findall(".//LINKS/LINK/CABLE")}
        self.assertEqual(types, {"eStraightThrough"})


def _type_of(spec: dict, name: str) -> str:
    for d in spec.get("devices") or []:
        if d.get("name") == name:
            return str(d.get("type", ""))
    return ""


if __name__ == "__main__":
    unittest.main(verbosity=2)
