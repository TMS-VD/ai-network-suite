"""第十五轮：**连接方式**（CPT 连接工具栏里的那些线）的回归用例。

用户提问："还需要注意的是，如图所示的连接方式没有专门存入过，我需要确定模型是否能
根据需要使用不同的连接方式。"

答案分两半：**改之前不能**（写死骨架里那一条铜缆直通），**现在能了**。本文件钉住：

  1. 连接方式登记表与官方数据一致（取值、结构差异）；
  2. `links[].cable` 真的改写 `.pkt` 里的 `LINK/TYPE` 与 `CABLE/TYPE`；
  3. **非铜缆介质不写 `CABLE/TYPE`** —— 这是官方 800 条链路里的事实，
     写上去反而偏离实证；
  4. 串口链路带 `DCEDEV`/`DCEPORT`；
  5. **不指定 `cable` 时行为与历轮完全一致**（不引入回归）；
  6. 错别字与"我们故意不支持的介质"要在契约层就报错，而不是静默退回直通。

证据来源见 `capabilities.CABLE_METHODS` 上方的注释：CPT 8.2.2 安装目录
`saves/` 下 263 个 Cisco 官方拓扑（解密成功 238 个 / 800 条链路）的实测统计。
"""

from __future__ import annotations

import pathlib
import unittest
import xml.etree.ElementTree as ET
from typing import ClassVar

from ai_network_suite import capabilities, nlp_parser, spec_contract
from ai_network_suite import topology_builder as tb
from ai_network_suite.pkt_crypto import decrypt_pkt_bytes
from ai_network_suite.topology_reader import parse_topology_xml

SKELETON = tb._DEFAULT_SKELETON


def _build_xml(spec: dict) -> str:
    """构建 .pkt 并返回**解密后的 XML 文本**（不落盘）。"""
    xml = decrypt_pkt_bytes(tb.build_pkt(spec, str(SKELETON)))
    return xml if isinstance(xml, str) else xml.decode("utf-8", "replace")


class TestCableMethodTable(unittest.TestCase):
    """登记表本身：取值、枚举、结构差异。"""

    def test_every_verified_method_matches_official_enums(self):
        """`verified` 的取值必须逐字等于官方文件里出现过的枚举。"""
        for key, want_link, want_cable, want_evidence in (
            ("straight", "eCopper", "eStraightThrough", "verified"),
            ("cross", "eCopper", "eCrossOver", "verified"),
            ("coaxial", "eCoaxial", None, "verified"),
            ("phone", "ePhoneLine", None, "verified"),
            ("serial", "eSerial", None, "verified"),
            ("fiber", "eFiber", None, "verified"),
        ):
            with self.subTest(cable=key):
                m = capabilities.CABLE_METHODS[key]
                self.assertEqual(m.cpt_link_type, want_link)
                self.assertEqual(m.cpt_cable_type, want_cable)
                self.assertEqual(m.evidence, want_evidence)

    def test_only_copper_carries_a_cable_type(self):
        """只有铜缆以太网有 `CABLE/TYPE` —— 官方 800 条链路里的事实。

        串口/同轴/电话线在 CPT 里各只有一种线，所以**不存**这个元素。
        如果哪天有人"顺手"给它们也补一个 `CABLE/TYPE`，这条用例会拦下来。
        """
        for key, m in capabilities.CABLE_METHODS.items():
            with self.subTest(cable=key):
                if m.cpt_link_type == "eCopper":
                    self.assertIsNotNone(m.cpt_cable_type)
                else:
                    self.assertIsNone(
                        m.cpt_cable_type,
                        f"{key}（{m.cpt_link_type}）不该有 CABLE/TYPE",
                    )

    def test_serial_is_supported_now_that_a_82_sample_exists(self):
        """串口**已支持**：8.2 格式的样本来自用户实测（`设备库/connections.pkt`）。

        历程（这条用例记录的是判据本身）：串口一度被撤下，理由是"CPT 官方 58 条串口
        样本**全在 6.1 格式**，本项目写的 8.2 格式零样本"。用户按指引在 CPT 里连了一条
        串口线并保存 → 拿到 8.2 真样本 → 结构清楚了，支持随之补回。

        教训固化在这条用例里：**判据是"这个格式有没有样本"，不是"官方有没有这种线"**。
        """
        self.assertIn("serial", capabilities.CABLE_METHODS)
        m = capabilities.CABLE_METHODS["serial"]
        self.assertEqual(m.cpt_link_type, "eSerial")
        self.assertIsNone(m.cpt_cable_type, "非铜缆不写 CABLE/TYPE（官方样本一致）")
        self.assertEqual(set(m.needs), {"DCEDEV", "DCEPORT"})
        self.assertEqual(m.evidence, "verified")

    def test_fiber_is_supported_now_that_a_sample_exists(self):
        """光纤**已支持**：用户样本里那条是 CPT 全部 313 个拓扑里唯一一条 `eFiber`。

        结构最简：`LINK/TYPE=eFiber`、无 `CABLE/TYPE`、无额外字段。
        """
        self.assertIn("fiber", capabilities.CABLE_METHODS)
        m = capabilities.CABLE_METHODS["fiber"]
        self.assertEqual(m.cpt_link_type, "eFiber")
        self.assertIsNone(m.cpt_cable_type)
        self.assertEqual(m.needs, ())
        self.assertEqual(m.evidence, "verified")

    def test_unsupported_and_unknown_are_distinguishable(self):
        """'故意不支持' 与 '纯错别字' 必须能分开——报错含义完全不同。"""
        # 串口/光纤已支持 → 用仍然不支持的 octal 检验"故意不支持"
        self.assertIsNotNone(capabilities.unsupported_reason("octal"))
        self.assertIsNone(capabilities.unsupported_reason("corss"))  # 纯错别字
        self.assertIsNone(capabilities.normalize_cable("octal"))
        self.assertIsNone(capabilities.normalize_cable("corss"))

    def test_octal_is_deliberately_absent(self):
        """八爪线（Octal）故意不支持：全部格式零样本，且设备库无对应型号。

        这条用例记录的是**一个刻意的决定**，不是遗漏——所以写成断言而不是注释，
        免得后人以为是忘了加。
        """
        for value in ("octal", "八爪"):
            with self.subTest(value=value):
                self.assertNotIn(value, capabilities.CABLE_METHODS)
                self.assertIsNone(capabilities.normalize_cable(value))
                self.assertIsNotNone(capabilities.unsupported_reason(value))

    def test_auto_cable_only_commits_when_the_medium_is_unambiguous(self):
        """自动选线只在"端口类型本身就能定线"时才切换介质。

        铜缆一律 `straight`：PC↔交换机与交换机↔交换机**都是**
        `eCopperFastEthernet ↔ eCopperFastEthernet`，前者要直通、后者要交叉，
        只看电气类型分不开——凭它推断会给出理直气壮的错答案。
        """
        self.assertEqual(
            capabilities.auto_cable("eCopperFastEthernet", "eCopperFastEthernet"),
            "straight",
        )
        # 串口已移出支持范围：自动选线不会再给出它（两个串口之间退回铜缆直通）
        self.assertEqual(capabilities.auto_cable("eSerial", "eSerial"), "straight")
        self.assertEqual(capabilities.auto_cable("eCopperCoaxial", "eCopperCoaxial"), "coaxial")
        self.assertEqual(capabilities.auto_cable("eModem", "eModem"), "phone")

    def test_prompt_vocabulary_lists_every_method(self):
        text = capabilities.cable_vocabulary_for_prompt()
        for key in capabilities.CABLE_METHODS:
            with self.subTest(cable=key):
                self.assertIn(key, text)


class TestCableIsWrittenToPkt(unittest.TestCase):
    """连接方式必须真的落到 `.pkt` 的 XML 里。"""

    SPEC: ClassVar[dict] = {
        "devices": [
            {"name": "R1", "type": "router", "model": "2811"},
            {"name": "R2", "type": "router", "model": "2811"},
        ],
        "links": [],
    }

    def _xml(self, cable: str | None, extra: dict | None = None) -> str:
        link = {
            "src": "R1",
            "src_port": "FastEthernet0/0",
            "dst": "R2",
            "dst_port": "FastEthernet0/0",
        }
        if cable:
            link["cable"] = cable
        if extra:
            link.update(extra)
        return _build_xml({**self.SPEC, "links": [link]})

    def test_default_is_unchanged_straight_through(self):
        """不指定 `cable` → 与历轮完全一致（`eCopper` + `eStraightThrough`）。"""
        xml = self._xml(None)
        self.assertIn("<TYPE>eCopper</TYPE>", xml)
        self.assertIn("<TYPE>eStraightThrough</TYPE>", xml)

    def test_cross_is_written(self):
        xml = self._xml("cross")
        self.assertIn("<TYPE>eCopper</TYPE>", xml)
        self.assertIn("<TYPE>eCrossOver</TYPE>", xml)
        self.assertNotIn("eStraightThrough", xml)

    def test_non_copper_method_writes_the_outer_type_and_no_cable_type(self):
        """非铜缆介质：外层换成对应枚举，且**不写** `CABLE/TYPE`。

        为什么直接测 `_apply_cable_method` 而不是走 `build_pkt`：同轴/电话线的型号
        （Cable-Modem / DSL-Modem / Analog-Phone…）**还没进模板银行**，所以从 spec
        这条路上根本构造不出来（产物层守卫会正确地拒绝"引用不存在的端口"）。
        但这段改写逻辑是**活代码**——它决定了非铜缆介质写出来长什么样，
        而且是给"以后把那些型号收进模板银行"准备的，所以必须被用例钉住。

        两条断言分别对应两个真实约束（都在变异清单里）：
          * 外层 `LINK/TYPE` 必须跟着介质改（只改内层会得到官方数据里没出现过的组合）；
          * 非铜缆**不能**有 `CABLE/TYPE`——官方 800 条链路里只有铜缆带这个元素。
        """
        from ai_network_suite import topology_builder as tb

        for key, want_link in (
            ("coaxial", "eCoaxial"),
            ("phone", "ePhoneLine"),
        ):
            with self.subTest(cable=key):
                # 用一个铜缆骨架 LINK 当模板（与生产路径一致：克隆后改写）
                skeleton_root = tb.xml_safe.fromstring(
                    decrypt_pkt_bytes(pathlib.Path(SKELETON).read_bytes())
                )
                tpl = skeleton_root.find(".//LINKS/LINK")
                assert tpl is not None
                link = tb._make_link(tpl, "111", "Coaxial0/0", "222", "Coaxial0/0", cable=key)
                self.assertEqual(link.findtext("TYPE"), want_link, "外层介质没跟着改")
                cable_el = link.find("CABLE")
                assert cable_el is not None
                self.assertIsNone(
                    cable_el.find("TYPE"),
                    f"{key}（{want_link}）不该有 CABLE/TYPE",
                )
                # 端点仍然正确
                self.assertEqual(cable_el.findtext("FROM"), "save-ref-id:111")
                self.assertEqual(cable_el.findtext("TO"), "save-ref-id:222")

    def test_serial_link_is_written_with_dce_and_no_cable_type(self):
        """串口链路能写出来：外层 `eSerial`、**无** `CABLE/TYPE`、带 DCE 字段。

        端口名用**实测值** `Serial0/0/0`（1841 插了 WIC-2T 之后的真名）——
        我们原来推成 `Serial0/0` 是错的，这是用户样本纠正的。
        """
        spec = {
            "devices": [
                {"name": "R1", "type": "router", "model": "1841"},
                {"name": "R2", "type": "router", "model": "2621XM"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "Serial0/0/0",
                    "dst": "R2",
                    "dst_port": "Serial0/0",
                    "cable": "serial",
                    "dce": "src",
                }
            ],
        }
        text = _build_xml(spec)
        self.assertIn("<TYPE>eSerial</TYPE>", text)
        self.assertNotIn("eStraightThrough", text, "非铜缆不该有 CABLE/TYPE")
        self.assertIn("<DCEDEV>", text)
        self.assertIn("<DCEPORT>Serial0/0/0</DCEPORT>", text)

        # DCEDEV 必须是**完整的设备引用**，不是裸数字。
        # 第十六轮真实踩过：FROM/TO 带 `save-ref-id:` 前缀，新写的 DCEDEV 却漏了，
        # 写出来的文件与用户样本不一致（独立核对脚本发现，用户还没看到）。
        cable_el = ET.fromstring(text).find(".//LINKS/LINK/CABLE")
        assert cable_el is not None
        dce_dev = cable_el.findtext("DCEDEV")
        self.assertTrue(
            (dce_dev or "").startswith("save-ref-id:"),
            f"DCEDEV 必须是 save-ref-id 引用（实际 {dce_dev!r}）",
        )
        # DCE 放在 src 端时，DCEDEV 与 FROM 逐字相同（样本里就是这样）
        self.assertEqual(dce_dev, cable_el.findtext("FROM"))
        self.assertEqual(cable_el.findtext("DCEPORT"), cable_el.findall("PORT")[0].text)

    def test_fiber_link_is_written_without_a_cable_type(self):
        """光纤链路：外层 `eFiber`、无 `CABLE/TYPE`、无额外字段。

        端口 `FastEthernet4/1` 来自用户实测（`Switch-PT` 的光纤口）。
        """
        spec = {
            "devices": [
                {"name": "S1", "type": "switch", "model": "Switch-PT"},
                {"name": "S2", "type": "switch", "model": "Switch-PT"},
            ],
            "links": [
                {
                    "src": "S1",
                    "src_port": "FastEthernet4/1",
                    "dst": "S2",
                    "dst_port": "FastEthernet4/1",
                    "cable": "fiber",
                }
            ],
        }
        text = _build_xml(spec)
        self.assertIn("<TYPE>eFiber</TYPE>", text)
        self.assertNotIn("eStraightThrough", text)
        self.assertNotIn("<DCEDEV>", text)

    def test_dce_without_a_cable_stays_copper(self):
        """只写 `dce` 不写 `cable` → 仍按铜缆处理（`dce` 只在串口链路上有意义）。"""
        spec = {
            "devices": [
                {"name": "R1", "type": "router", "model": "1841"},
                {"name": "R2", "type": "router", "model": "1841"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "FastEthernet0/0",
                    "dst": "R2",
                    "dst_port": "FastEthernet0/0",
                    "dce": "src",
                }
            ],
        }
        text = _build_xml(spec)
        self.assertIn("<TYPE>eCopper</TYPE>", text)
        self.assertNotIn("<DCEDEV>", text)

    def test_cable_is_reported_by_the_reader(self):
        """读回时链路仍然成立（连接方式不破坏拓扑结构）。"""
        spec = {
            **self.SPEC,
            "links": [
                {
                    "src": "R1",
                    "src_port": "FastEthernet0/0",
                    "dst": "R2",
                    "dst_port": "FastEthernet0/0",
                    "cable": "cross",
                }
            ],
        }
        data = parse_topology_xml(_build_xml(spec))
        self.assertEqual(len(data["devices"]), 2)
        self.assertEqual(len(data["links"]), 1)


class TestCableContractValidation(unittest.TestCase):
    """契约层：不认识的 `cable` 要报错，而不是静默退回直通。"""

    def _spec(self, cable) -> dict:
        return {
            "devices": [
                {"name": "R1", "type": "router"},
                {"name": "R2", "type": "router"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "FastEthernet0/0",
                    "dst": "R2",
                    "dst_port": "FastEthernet0/0",
                    "cable": cable,
                }
            ],
        }

    def test_unknown_cable_is_rejected_with_a_helpful_message(self):
        with self.assertRaises(ValueError) as ctx:
            spec_contract.validate_spec(self._spec("corss"), require_ports=True)
        msg = str(ctx.exception)
        self.assertIn("corss", msg)
        self.assertIn("straight", msg, "报错信息要列出合法取值")

    def test_unsupported_media_are_rejected_at_the_contract_layer(self):
        """仍不支持的介质要在契约层明确拒绝，而不是静默变直通。

        串口/光纤已有 8.2 实测样本、不再是这一档；现在拒绝的是 octal / iot / usb。
        """
        for value in ("octal", "iot", "usb"):
            with self.subTest(cable=value), self.assertRaises(ValueError):
                spec_contract.validate_spec(self._spec(value), require_ports=True)

    def test_valid_cable_passes(self):
        for key in capabilities.CABLE_METHODS:
            with self.subTest(cable=key):
                spec_contract.validate_spec(self._spec(key), require_ports=True)

    def test_chinese_alias_is_accepted(self):
        spec_contract.validate_spec(self._spec("交叉线"), require_ports=True)

    def test_bad_dce_is_rejected(self):
        spec = self._spec("serial")
        spec["links"][0]["dce"] = "middle"
        with self.assertRaises(ValueError):
            spec_contract.validate_spec(spec, require_ports=True)


class TestBackwardCompatibility(unittest.TestCase):
    """历轮 spec（没有 `cable` 字段）必须一字不差地照旧工作。"""

    def test_spec_without_cable_builds_a_normal_copper_link(self):
        spec = {
            "devices": [
                {"name": "SW1", "type": "switch", "model": "2960-24TT"},
                {"name": "PC1", "type": "pc", "model": "PC-PT"},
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
        text = _build_xml(spec)
        self.assertIn("<TYPE>eCopper</TYPE>", text)
        self.assertIn("<TYPE>eStraightThrough</TYPE>", text)


class TestPortMustExistOnTheModel(unittest.TestCase):
    """**第十五轮真实事故的回归用例**：链路引用了型号上不存在的端口。

    事故现场：给 `2811`（模板里**只有 2 个 FastEthernet、没有任何串口**）写链路
    `Serial0/0/0`。上游 `_fix_port` 本该拦住，但它的"兜底值"
    （`default_port_for`）恰好**就是被请求的那个名字**（串口语法合法），于是错误
    原样流过整条管线；产物里的链路指向一个不存在的端口，**CPT 打开时报
    "not compatible with this version" 并显示空白画布**。

    两条防线都要钉住：
      * `_fix_port`：型号已知时，端口不存在就必须换成真实端口（**优先同族**）；
      * `build_pkt`：产物层的守卫，任何来源的错误 spec 都不许写出坏文件。
    """

    def test_fix_port_replaces_a_port_the_model_does_not_have(self):
        port, note = nlp_parser._fix_port("router", "Serial0/0/0", "2811")
        self.assertNotEqual(port, "Serial0/0/0", "2811 没有串口，不许原样放过")
        self.assertIn(port, nlp_parser.template_ports("router", "2811"))
        self.assertIsNotNone(note)

    def test_fix_port_keeps_the_interface_family_when_it_exists(self):
        """1841 有串口：写错编号应当换成**同族**的串口，而不是退成 FastEthernet。

        这里连**告警文案**一起钉住，原因是踩过一次：变异把"退回同族"那条分支关掉后，
        `fallback`（`default_port_for` → 模板第一个可用口）**恰好也是 `Serial0/0`**，
        于是端口值不变、只查端口的断言照样通过——变异存活。
        两种路径的差别体现在告警上：
          * 同族修正：「…上不存在，已改用同族的 Serial0/0」
          * 退到兜底：「…上不存在（该型号没有此类端口），已改用 Serial0/0」
        后者是**错的说法**（1841 明明有串口）。所以文案也是行为的一部分。
        """
        # 1841 的串口真名是 Serial0/0/0、Serial0/0/1；写 Serial0/9 属于"族对、编号错"
        port, note = nlp_parser._fix_port("router", "Serial0/9", "1841")
        self.assertTrue(port.lower().startswith("serial"), f"退化了：{port}")
        self.assertIn(port, nlp_parser.template_ports("router", "1841"))
        self.assertIsNotNone(note)
        assert note is not None
        self.assertIn("同族", note, f"走的不是同族修正路径：{note!r}")
        self.assertNotIn("没有此类端口", note, f"误报成'该型号没有此类端口'：{note!r}")

    def test_fix_port_falls_back_when_the_model_truly_lacks_the_family(self):
        """反面：`2901` 只有千兆口、**没有串口**，这时才走"没有此类端口"的兜底说法。"""
        port, note = nlp_parser._fix_port("router", "Serial0/0", "2901")
        self.assertEqual(port, "GigabitEthernet0/0")
        assert note is not None
        self.assertIn("没有此类端口", note)

    def test_build_refuses_a_link_to_a_missing_port(self):
        spec = {
            "devices": [
                {"name": "R1", "type": "router", "model": "2811"},
                {"name": "R2", "type": "router", "model": "2811"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "Serial0/0/0",
                    "dst": "R2",
                    "dst_port": "Serial0/0/0",
                }
            ],
        }
        with self.assertRaises(ValueError) as ctx:
            tb.build_pkt(spec, str(SKELETON))
        msg = str(ctx.exception)
        self.assertIn("不存在的端口", msg)
        self.assertIn("Serial0/0/0", msg)
        self.assertIn("FastEthernet0/0", msg, "报错要列出该型号真实可用的端口")

    def test_build_still_accepts_ports_that_do_exist(self):
        """守卫不能误伤正常链路（型号已知、端口真实）。"""
        for model, port in (
            ("2960-24TT", "FastEthernet0/1"),
            # 1841 插 WIC-2T 后串口真名是**三段式**（实测；原来写 Serial0/0 是错的）
            ("1841", "Serial0/0/0"),
            ("1841", "FastEthernet0/0"),
            ("2811", "FastEthernet0/0"),
        ):
            with self.subTest(model=model, port=port):
                dtype = "switch" if model.startswith("29") else "router"
                spec = {
                    "devices": [
                        {"name": "A", "type": dtype, "model": model},
                        {"name": "B", "type": dtype, "model": model},
                    ],
                    "links": [
                        {
                            "src": "A",
                            "src_port": port,
                            "dst": "B",
                            "dst_port": port,
                        }
                    ],
                }
                self.assertTrue(tb.build_pkt(spec, str(SKELETON)))

    def test_build_does_not_second_guess_when_the_model_is_unknown(self):
        """型号缺失时没有事实依据，守卫必须放行（不能凭语法猜）。"""
        spec = {
            "devices": [
                {"name": "A", "type": "router"},
                {"name": "B", "type": "router"},
            ],
            "links": [
                {
                    "src": "A",
                    "src_port": "FastEthernet0/0",
                    "dst": "B",
                    "dst_port": "FastEthernet0/0",
                }
            ],
        }
        self.assertTrue(tb.build_pkt(spec, str(SKELETON)))


class TestCableSurvivesTheParsingLayer(unittest.TestCase):
    """连接方式不能被**解析层**悄悄丢掉（第十五轮修的第二处缺陷）。

    缺陷现场：离线解析路径重建每条链路时只写回 `src/src_port/dst/dst_port` 四个字段，
    于是模型按提示词写的 `"cable": "cross"` 被无声丢弃，产物退回铜缆直通——
    用户看到的是"我要的交叉线没生效"，而且**一条告警都没有**。
    这类"静默降级"比直接报错难查得多，所以单独立一条用例。
    """

    def test_normalize_cable_converges_aliases(self):
        """写进 spec 的 `cable` 必须是规范键（中英文别名收敛到同一套键）。"""
        for raw, want in (
            ("cross", "cross"),
            ("交叉线", "cross"),
            ("StraightThrough", "straight"),
            ("同轴", "coaxial"),
            ("电话线", "phone"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(capabilities.normalize_cable(raw), want)

    def test_reader_still_resolves_links_written_with_a_cable(self):
        """带 `cable` 写出的链路，读回时端点与端口都对得上（不是只写了类型）。"""
        spec = {
            "devices": [
                {"name": "A", "type": "switch", "model": "2960-24TT"},
                {"name": "B", "type": "switch", "model": "2960-24TT"},
            ],
            "links": [
                {
                    "src": "A",
                    "src_port": "FastEthernet0/1",
                    "dst": "B",
                    "dst_port": "FastEthernet0/1",
                    "cable": "cross",
                }
            ],
        }
        data = parse_topology_xml(_build_xml(spec))
        self.assertEqual(len(data["links"]), 1)
        link = data["links"][0]
        by_idx = {d["index"]: d for d in data["devices"]}
        self.assertEqual(by_idx[link["src"]["device"]]["name"], "A")
        self.assertEqual(link["src"]["port"], "FastEthernet0/1")


if __name__ == "__main__":
    unittest.main()
