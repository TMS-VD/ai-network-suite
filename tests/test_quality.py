"""质量提升机制测试：场景模板、防呆检查、ISP 默认路由注入、模板银行。

测试隔离：所有中间产物写入临时目录，不再污染仓库 `out/`（REQ-D-12）。
"""

import re
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from ai_network_suite import config_scenarios as cs
from ai_network_suite import paths, spec_contract
from ai_network_suite import topology_builder as tb
from ai_network_suite import topology_quality as tq
from ai_network_suite import topology_scenarios as ts

SKELETON = paths.skeleton_path()


class TestScenarios(unittest.TestCase):
    def test_has_recommended_scenario(self):
        titles = [t for t, _ in ts.SCENARIOS]
        self.assertIn("中型公司（高可用三层架构，推荐）", titles)
        self.assertIn("自定义", titles)

    def test_scenario_texts_nonempty_except_custom(self):
        for title, text in ts.SCENARIOS:
            if title != "自定义":
                self.assertTrue(len(text) > 50, f"{title} 提示词过短")

    def test_covers_the_common_scenarios(self):
        """扩容后的场景集合：常用场景都要在，且**推荐项仍在第一位**。

        推荐项的位置不是装饰：`DEFAULT_SCENARIO = SCENARIOS[0][0]`，
        启动时填进输入框的就是它——把它挪走会静默改变默认行为。
        """
        titles = [t for t, _ in ts.SCENARIOS]
        self.assertEqual(ts.DEFAULT_SCENARIO, titles[0])
        for expected in (
            "小型办公网络",
            "校园网（多 VLAN + 服务器）",
            "数据中心（核心-汇聚-接入，冗余）",
            "单臂路由（路由器 + 多 VLAN）",
            "中型园区网（核心-汇聚-接入）",
            "企业边界 + DMZ（防火墙隔离）",
            "双出口冗余（两条上行）",
        ):
            with self.subTest(scenario=expected):
                self.assertIn(expected, titles)
        self.assertGreaterEqual(len(titles), 8, "场景模板应覆盖常用场景（含推荐与自定义）")

    def test_titles_are_unique(self):
        """标题是下拉框的**选中键**（按标题反查正文），重复会让选择错位。"""
        titles = [t for t, _ in ts.SCENARIOS]
        self.assertEqual(len(titles), len(set(titles)), f"场景标题重复: {titles}")

    def test_scenarios_stay_within_the_device_budget(self):
        """场景描述里的设备数量必须落进提示词硬规则（1~12 台）。

        数字写超了会与 `TOPO_GEN_SYSTEM_PROMPT` 规则 6 直接冲突——模型要么违反
        系统规则、要么违反用户需求，两头不讨好。这里只扫**显式台数**，不猜结构。
        """
        for title, text in ts.SCENARIOS:
            if title == "自定义":
                continue
            for count in re.findall(r"(\d+)\s*台", text):
                with self.subTest(scenario=title, count=count):
                    self.assertLessEqual(int(count), 12)


class TestConfigScenarios(unittest.TestCase):
    """功能② 的配置需求预设（`config_scenarios`，本阶段新增）。"""

    def test_has_default_entry_and_custom(self):
        titles = [t for t, _ in cs.CONFIG_SCENARIOS]
        self.assertEqual(cs.DEFAULT_CONFIG_SCENARIO, titles[0])
        self.assertIn("自定义", titles)

    def test_default_prompt_is_the_first_preset_body(self):
        """单一真源：空输入的回退值与首个预设的正文必须是**同一个字面量**。

        两处各写一份的话，改了一处就会出现"选模板得到的需求"与"清空后自动用的
        需求"不一样——而两者在用户眼里是同一件事。
        """
        self.assertIs(cs.CONFIG_SCENARIOS[0][1], cs.DEFAULT_CONFIG_PROMPT)
        self.assertEqual(cs.CONFIG_SCENARIOS[0][0], cs.DEFAULT_CONFIG_SCENARIO)

    def test_texts_nonempty_except_custom(self):
        for title, text in cs.CONFIG_SCENARIOS:
            if title == "自定义":
                self.assertEqual(text, "", "「自定义」必须是空的（选中即清空输入框）")
            else:
                self.assertTrue(len(text) > 50, f"{title} 提示词过短")

    def test_titles_are_unique(self):
        titles = [t for t, _ in cs.CONFIG_SCENARIOS]
        self.assertEqual(len(titles), len(set(titles)), f"配置预设标题重复: {titles}")

    def test_default_prompt_forbids_asking_back(self):
        """默认词必须**明确禁止反问**。

        功能② 的系统提示词已写了"不追问"，但实测里"请提供更多细节"仍是最容易
        出现的退化回答——用户什么都没拿到。这条断言把"不许反问"钉在用户可见的
        需求文本里，改词时不会顺手删掉它。
        """
        self.assertIn("不要反问", cs.DEFAULT_CONFIG_PROMPT)
        self.assertIn("不要要求我补充信息", cs.DEFAULT_CONFIG_PROMPT)
        # 也必须点名"直接读取该拓扑"，否则模型可能当成纯离题的配置问答
        self.assertIn("直接读取该拓扑", cs.DEFAULT_CONFIG_PROMPT)

    def test_presets_address_the_documented_config_areas(self):
        """预设要覆盖功能② 的既有能力面（README 的 CLI 示例 + config_completion）。

        这些是"用户真的会点"的几类需求；少一条就是少一种常用入口。
        """
        titles = [t for t, _ in cs.CONFIG_SCENARIOS]
        for keyword in ("VLAN", "DHCP", "NAT", "EtherChannel"):
            with self.subTest(keyword=keyword):
                self.assertTrue(any(keyword in t for t in titles), f"没有覆盖 {keyword} 的预设入口")


class TestQualityCheck(unittest.TestCase):
    """防呆规则：**恰好达到阈值**的情况也要触发（变异测试 M08/M09 的防线）。

    第二轮复核的变异测试发现：把 "多台接入交换机但缺核心" 的阈值从 `>=2` 改成 `>=3`、
    以及把"多台交换机直连防火墙"的阈值从 `>=2` 改成 `>=3`，**全套测试仍然全绿**。
    根因就是既有用例的规模都大于 2，正好卡在阈值上的场景没人测。
    """

    def test_exactly_two_switches_without_core_is_flagged(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW2", "type": "switch"},
                {"name": "FW1", "type": "router"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {"src": "PC1", "src_port": "FastEthernet0", "dst": "SW1", "dst_port": "Fa0/1"},
            ],
        }
        joined = "\n".join(tq.check_topology_quality(spec))
        self.assertIn("缺少核心", joined, "恰好 2 台接入交换机且无核心层时必须给出建议")

    def test_exactly_two_switches_directly_on_firewall_is_flagged(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW2", "type": "switch"},
                {"name": "FW1", "type": "router"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {"src": "SW1", "src_port": "Fa0/24", "dst": "FW1", "dst_port": "Fa0/0"},
                {"src": "SW2", "src_port": "Fa0/24", "dst": "FW1", "dst_port": "Fa0/1"},
            ],
        }
        joined = "\n".join(tq.check_topology_quality(spec))
        self.assertIn("直连防火墙", joined, "恰好 2 台交换机直连防火墙时必须给出冗余建议")

    def test_no_core_with_two_switches_warns(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW2", "type": "switch"},
                {"name": "FW1", "type": "router"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/24",
                    "dst": "FW1",
                    "dst_port": "FastEthernet0/0",
                },
                {
                    "src": "SW2",
                    "src_port": "FastEthernet0/24",
                    "dst": "FW1",
                    "dst_port": "FastEthernet0/1",
                },
            ],
        }
        warns = tq.check_topology_quality(spec)
        joined = "\n".join(warns)
        self.assertIn("核心", joined)
        self.assertIn("直连", joined)

    def test_core_present_no_core_warning(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "CoreSW", "type": "switch"},
                {"name": "FW1", "type": "router"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/24",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "CoreSW",
                    "src_port": "FastEthernet0/24",
                    "dst": "FW1",
                    "dst_port": "FastEthernet0/0",
                },
            ],
        }
        warns = "\n".join(tq.check_topology_quality(spec))
        self.assertNotIn("缺少核心", warns)

    def test_missing_server_warns_for_larger_topo(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "CoreSW", "type": "switch"},
                {"name": "FW1", "type": "router"},
                {"name": "PC1", "type": "pc"},
                {"name": "PC2", "type": "pc"},
            ],
            "links": [],
        }
        warns = "\n".join(tq.check_topology_quality(spec))
        self.assertIn("Server", warns)

    def test_server_present_no_server_warning(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "CoreSW", "type": "switch"},
                {"name": "FW1", "type": "router"},
                {"name": "PC1", "type": "pc"},
                {"name": "SRV1", "type": "server"},
            ],
            "links": [],
        }
        warns = "\n".join(tq.check_topology_quality(spec))
        self.assertNotIn("缺少 Server", warns)

    def test_pc_direct_to_isp_is_severe_warning(self):
        """内网 PC 直连 ISP 必须给出严重警告。"""
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "CoreSW", "type": "switch"},
                {"name": "FW1", "type": "router"},
                {"name": "ISP1", "type": "router"},
                {"name": "PC1", "type": "pc"},
                {"name": "PC3", "type": "pc"},
            ],
            "links": [
                {
                    "src": "PC1",
                    "src_port": "FastEthernet0",
                    "dst": "SW1",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "PC3",
                    "src_port": "FastEthernet0",
                    "dst": "ISP1",
                    "dst_port": "FastEthernet0/1",
                },
            ],
        }
        warns = "\n".join(tq.check_topology_quality(spec))
        self.assertIn("PC3", warns)
        self.assertIn("严重", warns)
        self.assertIn("ISP1", warns)

    def test_daisy_chain_switch_warns_dual_uplink_ok(self):
        """接入交换机串联（SW1->SW2->Core）应警告；双上行直连则不警告。"""
        chain = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW2", "type": "switch"},
                {"name": "CoreSW", "type": "switch"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/24",
                    "dst": "SW2",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "SW2",
                    "src_port": "FastEthernet0/24",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/1",
                },
            ],
        }
        chain_warns = "\n".join(tq.check_topology_quality(chain))
        self.assertIn("SW1", chain_warns)
        self.assertIn("串联", chain_warns)

        dual = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW2", "type": "switch"},
                {"name": "CoreSW", "type": "switch"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/24",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "SW2",
                    "src_port": "FastEthernet0/24",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/2",
                },
            ],
        }
        dual_warns = "\n".join(tq.check_topology_quality(dual))
        self.assertNotIn("串联", dual_warns)

    def test_triangle_loop_warning(self):
        """接入交换机之间互连（三角形环路）应警告；双星型则不警告。"""
        tri = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW2", "type": "switch"},
                {"name": "CoreSW", "type": "switch"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/24",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "SW2",
                    "src_port": "FastEthernet0/24",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/2",
                },
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/23",
                    "dst": "SW2",
                    "dst_port": "FastEthernet0/23",
                },
            ],
        }
        warns = "\n".join(tq.check_topology_quality(tri))
        self.assertIn("环路", warns)
        self.assertIn("SW1", warns)

        star = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW2", "type": "switch"},
                {"name": "CoreSW", "type": "switch"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/24",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "SW2",
                    "src_port": "FastEthernet0/24",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/2",
                },
            ],
        }
        self.assertNotIn("环路", "\n".join(tq.check_topology_quality(star)))


class TestSanitizeTopology(unittest.TestCase):
    """确定性拓扑修复：修正 LLM 布线错误。"""

    SPEC: ClassVar[dict] = {
        "devices": [
            {"name": "SW1", "type": "switch"},
            {"name": "SW2", "type": "switch"},
            {"name": "CoreSW", "type": "switch"},
            {"name": "FW1", "type": "router"},
            {"name": "ISP1", "type": "router"},
            {"name": "PC1", "type": "pc"},
            {"name": "PC3", "type": "pc"},
            {"name": "SRV1", "type": "server"},
        ],
        "links": [
            {
                "src": "SW1",
                "src_port": "FastEthernet0/24",
                "dst": "SW2",
                "dst_port": "FastEthernet0/24",
            },
            {
                "src": "PC3",
                "src_port": "FastEthernet0",
                "dst": "CoreSW",
                "dst_port": "FastEthernet0/5",
            },
            {
                "src": "PC1",
                "src_port": "FastEthernet0",
                "dst": "SW1",
                "dst_port": "FastEthernet0/1",
            },
            {
                "src": "SRV1",
                "src_port": "FastEthernet0",
                "dst": "ISP1",
                "dst_port": "FastEthernet0/1",
            },
        ],
    }

    def test_removes_access_switch_interconnect(self):
        fixed = tq.sanitize_topology(self.SPEC)
        self.assertFalse(
            any({link["src"], link["dst"]} == {"SW1", "SW2"} for link in fixed["links"])
        )
        self.assertTrue(any("已移除" in w for w in fixed["warnings"]))

    def test_rewires_hosts_off_core_and_edge(self):
        fixed = tq.sanitize_topology(self.SPEC)
        pc3 = next(link for link in fixed["links"] if link["src"] == "PC3" or link["dst"] == "PC3")
        sw_end = pc3["dst"] if pc3["src"] == "PC3" else pc3["src"]
        self.assertEqual(sw_end, "SW1")  # PC 从核心改接接入交换机
        srv = next(
            link for link in fixed["links"] if link["src"] == "SRV1" or link["dst"] == "SRV1"
        )
        self.assertNotIn("ISP1", (srv["src"], srv["dst"]))
        self.assertIn("CoreSW", (srv["src"], srv["dst"]))  # Server 从路由器改接核心
        self.assertTrue(any("改接" in w for w in fixed["warnings"]))

    def test_server_on_core_is_kept(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "CoreSW", "type": "switch"},
                {"name": "SRV1", "type": "server"},
            ],
            "links": [
                {
                    "src": "SRV1",
                    "src_port": "FastEthernet0",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/6",
                }
            ],
        }
        fixed = tq.sanitize_topology(spec)
        self.assertEqual(len(fixed["links"]), 1)
        self.assertTrue(
            any(link["src"] == "SRV1" and link["dst"] == "CoreSW" for link in fixed["links"])
        )

    def test_keeps_valid_links_and_assigns_free_ports(self):
        fixed = tq.sanitize_topology(self.SPEC)
        self.assertTrue(
            any(link["src"] == "PC1" and link["dst"] == "SW1" for link in fixed["links"])
        )
        pc1 = next(link for link in fixed["links"] if link["src"] == "PC1")
        pc3 = next(link for link in fixed["links"] if link["src"] == "PC3")
        self.assertEqual(pc1["dst_port"], "FastEthernet0/1")
        self.assertEqual(pc3["dst_port"], "FastEthernet0/2")  # 端口不冲突


class TestIspDefaultRoute(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.spec = {
            "devices": [
                {"name": "SW1", "type": "switch", "config": ["hostname SW1"]},
                {"name": "FW1", "type": "router", "config": ["hostname FW1"]},
                {
                    "name": "ISP1",
                    "type": "router",
                    "config": ["hostname ISP1", "interface FastEthernet0/0"],
                },
                {"name": "PC1", "type": "pc", "config": []},
            ],
            "links": [
                {
                    "src": "PC1",
                    "src_port": "FastEthernet0",
                    "dst": "SW1",
                    "dst_port": "FastEthernet0/1",
                },
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/24",
                    "dst": "FW1",
                    "dst_port": "FastEthernet0/0",
                },
                {
                    "src": "FW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "ISP1",
                    "dst_port": "FastEthernet0/0",
                },
            ],
        }
        cls._tmp = tempfile.TemporaryDirectory(prefix="ans_test_quality_")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.pkt = Path(cls._tmp.name) / "isp.pkt"
        tb.build_pkt(cls.spec, skeleton_path=str(SKELETON), out_path=str(cls.pkt))

    def test_isp_gets_default_route(self):
        result = tb.verify_pkt(str(self.pkt))
        isp = next(d for d in result["devices"] if d["name"] == "ISP1")
        joined = "\n".join(isp["config_lines"])
        self.assertIn("ip route 0.0.0.0 0.0.0.0 FastEthernet0/0", joined)

    def test_fw_unchanged(self):
        result = tb.verify_pkt(str(self.pkt))
        fw = next(d for d in result["devices"] if d["name"] == "FW1")
        self.assertNotIn("ip route 0.0.0.0", "\n".join(fw["config_lines"]))


class TestTemplateBank(unittest.TestCase):
    def test_bank_has_seeded_models(self):
        bank = tb._bank_templates()
        keys = " ".join(bank.keys())
        self.assertIn("2960", keys)
        self.assertIn("2811", keys)
        self.assertIn("pc-pt", keys)

    def test_unknown_model_falls_back_to_type_default_with_warning(self):
        """未知型号不应致命：回退到该类型的默认型号，并在 warnings 中说明。

        对抗式验证发现的缺陷修复前行为：`model` 与"类型默认型号"被合成一个 hint，
        导致未知型号会连带跳过模板银行查找、掉到骨架回退并抛 ValueError——
        而 `type=server` 在骨架里没有对应设备，于是**整个生成崩溃**，
        本该走的"优雅降级"完全失效。
        """
        spec = {
            "devices": [{"name": "SRV1", "type": "server", "model": "NoSuchModel"}],
            "links": [],
        }
        with tempfile.TemporaryDirectory(prefix="ans_test_srvfb_") as d:
            out = Path(d) / "srv.pkt"
            tb.build_pkt(spec, skeleton_path=str(SKELETON), out_path=str(out))
            r = tb.verify_pkt(str(out))
            self.assertEqual(next(x for x in r["devices"])["type"], "Server")
        self.assertTrue(
            any("NoSuchModel" in w and "回退" in w for w in spec.get("warnings", [])),
            f"必须显式提示型号已回退: {spec.get('warnings')}",
        )

    def test_truly_missing_template_gives_guidance(self):
        """该类型在任何来源都没有模板时，报错必须给出 collect_templates 引导。"""
        spec = {"devices": [{"name": "X", "type": "server", "model": "NoSuchModel"}], "links": []}
        with (
            mock.patch.object(tb, "_bank_templates", return_value={}),
            self.assertRaises(ValueError) as ctx,
        ):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))
        self.assertIn("collect_templates", str(ctx.exception))

    def test_server_requires_imported_template(self):
        """server 类型依赖模板银行中的 Server-PT（8.2.0 格式）；已导入则直接生成。"""
        spec = {"devices": [{"name": "SRV1", "type": "server"}], "links": []}
        bank = tb._bank_templates()
        if any("server-pt" in k for k in bank):
            with tempfile.TemporaryDirectory(prefix="ans_test_srv_") as d:
                out = Path(d) / "srv.pkt"
                tb.build_pkt(spec, skeleton_path=str(SKELETON), out_path=str(out))
                r = tb.verify_pkt(str(out))
                self.assertEqual(next(d for d in r["devices"])["type"], "Server")
        else:
            with self.assertRaises(ValueError) as ctx:
                tb.build_pkt(spec, skeleton_path=str(SKELETON))
            self.assertIn("collect_templates", str(ctx.exception))

    def test_model_hint_picks_3560_or_falls_back(self):
        """3560-24PS 模板已导入时生成三层交换机；未导入时回退 2960 不报错。"""
        spec = {
            "devices": [{"name": "CoreSW", "type": "switch", "model": "3560-24PS"}],
            "links": [],
        }
        with tempfile.TemporaryDirectory(prefix="ans_test_core_") as d:
            out = Path(d) / "core.pkt"
            tb.build_pkt(spec, skeleton_path=str(SKELETON), out_path=str(out))
            r = tb.verify_pkt(str(out))
            t = next(d for d in r["devices"])["type"]
            self.assertIn(t, ("MultiLayerSwitch", "Switch"))


class TestSanitizeContract(unittest.TestCase):
    """sanitize_topology 的契约：不改写入参、端口绝不重复分配。

    对抗式复核 B-1/B-6 的回归防护：端口耗尽时旧实现会静默**复用已占用的端口**
    （30 台 PC 全挂到 FastEthernet0/1，且零警告），产出物理上不可能、却能写进
    `.pkt` 的拓扑；`sanitize_topology` 同时还在原地改写入参。
    """

    @staticmethod
    def _many_hosts(host_count: int) -> dict:
        devices = [{"name": "SW1", "type": "switch", "model": "2960-24TT"}]
        devices += [{"name": f"PC{i}", "type": "pc"} for i in range(1, host_count + 1)]
        # 所有 PC 都被 LLM 接在核心/路由器上 → 全部需要改接到接入交换机 SW1
        devices.append({"name": "ISP1", "type": "router"})
        links = [
            {
                "src": f"PC{i}",
                "src_port": "FastEthernet0",
                "dst": "ISP1",
                "dst_port": "FastEthernet0/0",
            }
            for i in range(1, host_count + 1)
        ]
        return {"devices": devices, "links": links}

    def test_input_spec_is_not_mutated(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW2", "type": "switch"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {"src": "SW1", "src_port": "FastEthernet0/24", "dst": "SW2", "dst_port": "F0/24"},
                {"src": "PC1", "src_port": "FastEthernet0", "dst": "SW1", "dst_port": "F0/1"},
            ],
        }
        snapshot = {
            "devices": [dict(d) for d in spec["devices"]],
            "links": [dict(link) for link in spec["links"]],
        }
        fixed = tq.sanitize_topology(spec)
        self.assertEqual(spec, snapshot, "入参被就地修改了")
        self.assertIsNot(fixed, spec)
        self.assertIsNot(fixed["links"], spec["links"])
        self.assertIn("warnings", fixed)

    def test_valid_hosts_are_not_rewired(self):
        """合法规格不应产生任何改动或告警（避免"修复"误伤正确输入）。"""
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                }
            ],
        }
        fixed = tq.sanitize_topology(spec)
        self.assertEqual(fixed["links"], spec["links"])
        self.assertEqual(fixed["warnings"], [])

    def test_port_exhaustion_raises_instead_of_reusing_ports(self):
        """24 端口用尽后第 25 台主机必须报错，而不是静默复用 FastEthernet0/1。"""
        spec = self._many_hosts(30)
        with self.assertRaises(tq.PortsExhaustedError) as ctx:
            tq.sanitize_topology(spec)
        message = str(ctx.exception)
        self.assertIn("端口耗尽", message)
        self.assertIn("增加接入交换机", message)
        # 必须是 ValueError 子类，CLI/GUI 的既有兜底才能接住
        self.assertIsInstance(ctx.exception, ValueError)

    def test_hosts_within_capacity_are_rewired_without_duplicates(self):
        """容量之内的多台主机全部改接成功，且端口两两不同。"""
        spec = self._many_hosts(20)
        fixed = tq.sanitize_topology(spec)
        ports = [link["dst_port"] for link in fixed["links"]]
        self.assertEqual(len(ports), 20)
        self.assertEqual(len(set(ports)), 20, f"出现重复端口: {ports}")
        self.assertEqual(len(fixed["links"]), len(spec["links"]))

    def test_duplicate_switch_port_is_repaired(self):
        """同一交换机端口被两条链路占用时，重复的那条改到空闲端口并告警。"""
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
                {"name": "PC2", "type": "pc"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                },
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC2",
                    "dst_port": "FastEthernet0",
                },
            ],
        }
        fixed = tq.sanitize_topology(spec)
        ports = [link["src_port"] for link in fixed["links"]]
        self.assertEqual(len(set(ports)), 2, f"重复端口未被修复: {ports}")
        self.assertTrue(any("被多条链路占用" in w for w in fixed["warnings"]))

    def test_duplicate_host_port_is_not_silently_repaired(self):
        """PC 只有一个 NIC，不"随便找个空闲端口"：留给 builder 报错。"""
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "SW2", "type": "switch"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                },
                {
                    "src": "SW2",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                },
            ],
        }
        fixed = tq.sanitize_topology(spec)
        self.assertEqual(fixed["links"], spec["links"])
        with self.assertRaises(ValueError):
            tb.build_pkt(fixed, skeleton_path=str(SKELETON))

    def test_self_loop_is_removed_with_warning(self):
        """同一设备连自己必须被移除（第二轮复核 A5：原先静默写进 .pkt）。"""
        spec = {
            "devices": [
                {"name": "CoreSW", "type": "switch"},
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                {
                    "src": "CoreSW",
                    "src_port": "FastEthernet0/1",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/2",
                },
                {
                    "src": "CoreSW",
                    "src_port": "FastEthernet0/3",
                    "dst": "SW1",
                    "dst_port": "FastEthernet0/1",
                },
            ],
        }
        fixed = tq.sanitize_topology(spec)
        self.assertEqual(len(fixed["links"]), 1, f"自环未被移除: {fixed['links']}")
        self.assertTrue(any("自环" in w for w in fixed["warnings"]))

    def test_case_variant_port_duplicate_is_detected_and_repaired(self):
        """`FastEthernet0/1` 与 `fastethernet0/01` 是同一物理端口（第二轮复核 B1）。

        按字符串比较会让查重被绕过，最终写出"一个端口接两台设备"的 .pkt；
        而 sanitize 自己的契约是"端口绝不重复分配"。
        """
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
                {"name": "PC2", "type": "pc"},
            ],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                },
                {
                    "src": "SW1",
                    "src_port": "fastethernet0/01",
                    "dst": "PC2",
                    "dst_port": "FastEthernet0",
                },
            ],
        }
        duplicates = spec_contract.find_duplicate_ports(spec)
        self.assertTrue(duplicates, "大小写/前导零变体未被识别为重复端口")
        fixed = tq.sanitize_topology(spec)
        norm = [spec_contract.normalize_port(link["src_port"]) for link in fixed["links"]]
        self.assertEqual(len(set(norm)), 2, f"修复后端口仍重复: {norm}")

    def test_allocator_skips_a_port_occupied_in_another_spelling(self):
        """分配器必须按**归一化**端口判断"已占用"（第五轮复核 M8/V9）。

        为什么单列一条：`used_ports` 若存**原文**，分配器拿字面量 `FastEthernet0/2`
        去比，就看不到 `fastethernet0/02` 已被占用 → 把同一个物理口再分配一次，
        "绝不返回已占用端口"的承诺失效，告警还会自相矛盾。原先的用例只断言
        "修复后不重复"，而后续去重恰好兜住了它，于是这条防线删掉也不红。
        这里直接断言分配器**跳过了**那个已被占用的端口。
        """
        spec = {
            "devices": [
                {"name": "CoreSW", "type": "switch", "model": "3560-24PS"},
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
                {"name": "PC2", "type": "pc"},
            ],
            "links": [
                # SW1 的 /1 已被占用，但用的是另一种拼写
                {
                    "src": "SW1",
                    "src_port": "fastethernet0/01",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                },
                # PC2 直连核心交换机 → 会被改接到接入交换机，需要分配一个空闲口
                {
                    "src": "PC2",
                    "src_port": "FastEthernet0",
                    "dst": "CoreSW",
                    "dst_port": "FastEthernet0/5",
                },
            ],
        }
        fixed = tq.sanitize_topology(spec)
        sw1_ports = []
        for link in fixed["links"]:
            if link["src"] == "SW1":
                sw1_ports.append(spec_contract.normalize_port(link["src_port"]))
            if link["dst"] == "SW1":
                sw1_ports.append(spec_contract.normalize_port(link["dst_port"]))
        self.assertIn("FastEthernet0/1", sw1_ports, "原有链路应保留")
        self.assertNotIn(
            sw1_ports.count("FastEthernet0/1"),
            (2, 3),
            f"同一个物理口被分配了两次：{sw1_ports}",
        )
        self.assertEqual(len(sw1_ports), len(set(sw1_ports)), f"SW1 端口重复: {sw1_ports}")

        # 更强的判据：分配器**自己**就不该给出已占用的端口。若它按原文比较，
        # 会先分配 /1、再由后续去重"补救"，并留下"被多条链路占用"的告警——
        # 那说明"绝不返回已占用端口"的承诺实际靠别的机制兜着（第五轮复核 M8）。
        warnings = fixed.get("warnings") or []
        self.assertFalse(
            [w for w in warnings if "被多条链路占用" in w],
            f"分配器给出了已被占用的端口，靠后续去重兜住：{warnings}",
        )
        self.assertTrue(
            any("FastEthernet0/2" in w for w in warnings),
            f"分配告警里应出现真正分配到的端口 /2：{warnings}",
        )

    def test_malformed_spec_raises_value_error(self):
        for bad in (None, [1, 2], {"devices": "abc"}, {"devices": [None]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                tq.sanitize_topology(bad)

    def test_check_topology_quality_rejects_malformed_spec(self):
        for bad in (None, {"devices": "abc"}, {"devices": [{"type": "switch"}]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                tq.check_topology_quality(bad)

    def test_link_to_unknown_device_is_dropped_with_warning(self):
        """引用了不存在设备的链路必须被丢弃并说明（此前该分支没有测试）。

        变异测试曾指出：把这段"丢弃未知端点"的分支删掉，测试全绿。
        """
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch"},
                {"name": "PC1", "type": "pc"},
            ],
            "links": [
                # 指向不存在的设备
                {"src": "SW1", "src_port": "FastEthernet0/9", "dst": "GHOST", "dst_port": "F0"},
                # 合法链路，必须保留
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "PC1",
                    "dst_port": "FastEthernet0",
                },
            ],
        }
        fixed = tq.sanitize_topology(spec)
        self.assertEqual(len(fixed["links"]), 1, f"未知设备链路未被丢弃: {fixed['links']}")
        self.assertEqual(fixed["links"][0]["dst"], "PC1")
        self.assertTrue(
            any("不存在设备" in w and "GHOST" in w for w in fixed["warnings"]),
            f"应说明跳过了哪条链路: {fixed['warnings']}",
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
