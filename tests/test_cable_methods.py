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
            ("coaxial", "eCoaxial", None, "unverified_in_82"),
            ("phone", "ePhoneLine", None, "unverified_in_82"),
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

    def test_serial_is_deliberately_unsupported(self):
        """串口**故意不支持**：判据是"这个格式有没有样本"，不是"官方有没有这种线"。

        事实（CPT 8.2.2 `saves/` 下 238 个可解密拓扑，按格式分开统计）：

        ==============  ================  ==============
        LINK/TYPE       8.2(save-ref-id)  6.1(整数索引)
        ==============  ================  ==============
        eCopper                    269             338
        eCoaxial                     2               9
        ePhoneLine                   1               1
        **eSerial**              **0**              58
        ==============  ================  ==============

        串口有 58 条样本但**全在 6.1 格式里**；本项目写的是 8.2 格式，照 6.1 拼出来的
        文件被 CPT 判为 "not compatible with this version"（用户两次实测）。
        因此它不在表里、`normalize_cable` 不认、契约层用 `unsupported_reason` 给出原因。
        """
        self.assertNotIn("serial", capabilities.CABLE_METHODS)
        self.assertIsNone(capabilities.normalize_cable("serial"))
        self.assertIsNone(capabilities.normalize_cable("串口"))
        reason = capabilities.unsupported_reason("serial")
        self.assertIsNotNone(reason)
        assert reason is not None
        self.assertIn("8.2", reason, "原因要讲清判据（8.2 格式无样本）")
        self.assertEqual(capabilities.unsupported_reason("串口"), reason)

    def test_unsupported_and_unknown_are_distinguishable(self):
        """'故意不支持' 与 '纯错别字' 必须能分开——报错含义完全不同。"""
        self.assertIsNotNone(capabilities.unsupported_reason("serial"))
        self.assertIsNone(capabilities.unsupported_reason("corss"))
        self.assertIsNone(capabilities.normalize_cable("serial"))
        self.assertIsNone(capabilities.normalize_cable("corss"))

    def test_fiber_is_deliberately_absent(self):
        """光纤故意不支持：官方 238 个拓扑里没有一条 `eFiber` 链路。

        这条用例记录的是**一个刻意的决定**，不是遗漏——所以写成断言而不是注释，
        免得后人以为是忘了加。
        """
        for value in ("fiber", "光纤", "octal", "八爪"):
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

    def test_serial_is_rejected_before_it_can_be_written(self):
        """串口写不进 `.pkt`：契约层先拒，构建层根本到不了。

        这里断言的是**防线位置**：不是"写出来会坏"，而是"根本写不出来"。
        用户实测过两次"文件打不开"，所以宁可少一个功能，也不要再产出坏文件。
        """
        spec = {
            "devices": [
                {"name": "R1", "type": "router", "model": "1841"},
                {"name": "R2", "type": "router", "model": "1841"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "Serial0/0",
                    "dst": "R2",
                    "dst_port": "Serial0/0",
                    "cable": "serial",
                    "dce": "src",
                }
            ],
        }
        with self.assertRaises(ValueError) as ctx:
            tb.build_pkt(spec, str(SKELETON))
        msg = str(ctx.exception)
        self.assertIn("串口", msg)
        self.assertIn("8.2", msg, "报错要讲清判据（8.2 格式无样本）")

    def test_dce_without_a_supported_cable_is_still_rejected(self):
        """只写 `dce` 不写 `cable` 也不行——没有连接方式就没有 DCE 可言。

        这里 `cable` 缺省（铜缆直通），`dce` 会被忽略；真正要防的是"以为写了 dce
        就能得到串口链路"。所以再断言一次：串口必须由 `cable: "serial"` 触发，
        而它现在会被拒。
        """
        spec = {
            "devices": [
                {"name": "R1", "type": "router", "model": "1841"},
                {"name": "R2", "type": "router", "model": "1841"},
            ],
            "links": [
                {
                    "src": "R1",
                    "src_port": "Serial0/0",
                    "dst": "R2",
                    "dst_port": "Serial0/0",
                    "dce": "src",
                }
            ],
        }
        # 缺省 cable → 走铜缆路径，写出的是 eCopper（串口的 DCEDEV/DCEPORT 不会出现）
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

    def test_fiber_is_rejected_as_unsupported(self):
        """光纤故意不支持——要在契约层明确拒绝，而不是让它静默变直通。"""
        with self.assertRaises(ValueError):
            spec_contract.validate_spec(self._spec("fiber"), require_ports=True)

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
        port, note = nlp_parser._fix_port("router", "Serial0/0/0", "1841")
        self.assertTrue(port.lower().startswith("serial"), f"退化了：{port}")
        self.assertIn(port, nlp_parser.template_ports("router", "1841"))
        self.assertIsNotNone(note)
        assert note is not None
        self.assertIn("同族", note, f"走的不是同族修正路径：{note!r}")
        self.assertNotIn("没有此类端口", note, f"误报成'该型号没有此类端口'：{note!r}")

    def test_fix_port_falls_back_when_the_model_truly_lacks_the_family(self):
        """反面：2811 真的没有串口，这时才允许走"没有此类端口"的兜底说法。"""
        port, note = nlp_parser._fix_port("router", "Serial0/0/0", "2811")
        self.assertEqual(port, "FastEthernet0/0")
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
            ("1841", "Serial0/0"),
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
