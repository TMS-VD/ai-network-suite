"""topology_builder 的单元测试：spec -> .pkt 构建 + 解密往返校验。

测试隔离：所有中间产物写入 `tempfile.TemporaryDirectory()`，不再污染仓库 `out/`，
以便在 CI 与并行运行下安全执行（REQ-D-12）。
"""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from ai_network_suite import paths
from ai_network_suite import topology_builder as tb

PROJECT = Path(__file__).resolve().parent.parent
SAMPLE = PROJECT / "samples" / "example_spec.json"
SKELETON = paths.skeleton_path()


class TestNormalize(unittest.TestCase):
    def test_strips_mode_wrappers(self):
        lines = ["enable", "configure terminal", "hostname SW1", "end", "write memory", "vlan 10"]
        out = tb.normalize_running_config(lines)
        self.assertNotIn("enable", out)
        self.assertNotIn("configure terminal", out)
        self.assertNotIn("end", out)
        self.assertNotIn("write memory", out)
        self.assertEqual(out, ["hostname SW1", "vlan 10"])

    def test_empty_config_gets_placeholder(self):
        self.assertEqual(tb.normalize_running_config([]), ["!"])


class TestBuildRoundtrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(SAMPLE, encoding="utf-8") as f:
            cls.spec = json.load(f)
        # 隔离：临时目录，测试结束自动清理（不再写仓库 out/）
        cls._tmp = tempfile.TemporaryDirectory(prefix="ans_test_builder_")
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.pkt_path = Path(cls._tmp.name) / "demo.pkt"
        tb.build_pkt(cls.spec, skeleton_path=str(SKELETON), out_path=str(cls.pkt_path))

    def test_roundtrip_devices(self):
        result = tb.verify_pkt(str(self.pkt_path))
        names = [d["name"] for d in result["devices"]]
        self.assertEqual(names, ["SW1", "PC1", "PC2"])
        sw = next(d for d in result["devices"] if d["name"] == "SW1")
        self.assertEqual(sw["type"], "Switch")

    def test_config_injected_and_normalized(self):
        result = tb.verify_pkt(str(self.pkt_path))
        sw = next(d for d in result["devices"] if d["name"] == "SW1")
        joined = "\n".join(sw["config_lines"])
        self.assertIn("vlan 10", joined)
        self.assertIn("switchport access vlan 10", joined)
        # 模式包装命令已被剥离
        self.assertNotIn("configure terminal", joined)
        self.assertNotIn("\nenable\n", "\n" + joined + "\n")

    def test_roundtrip_links(self):
        result = tb.verify_pkt(str(self.pkt_path))
        self.assertEqual(len(result["links"]), 2)
        self.assertEqual(result["links"][0]["src_port"], "FastEthernet0/1")
        self.assertEqual(result["links"][0]["dst_port"], "FastEthernet0")


class TestTemplateTypeMatch(unittest.TestCase):
    """模板与 `type` 必须匹配（第二轮复核 A6）。

    模板银行按**型号子串**匹配，原实现从不校验模板的 `ENGINE/TYPE`，于是
    `type=router, model=2960-24TT` 会把交换机模板当路由器写进 `.pkt`，且**零告警**。
    """

    def test_mismatched_model_falls_back_to_type_default_with_note(self):
        root = tb.xml_safe.fromstring(tb.decrypt_pkt_bytes(SKELETON.read_bytes()))
        element, note = tb._resolve_template(root, "router", "2960-24TT")
        self.assertEqual(
            tb.template_device_type(element),
            "router",
            "型号与类型不符时必须改用该类型的默认模板（2811=Router）",
        )
        self.assertIsNotNone(note, "型号被替换必须显式告知用户")
        assert note is not None
        self.assertIn("2960-24TT", note)

    def test_has_template_rejects_type_mismatched_model(self):
        """型号命中但类型不符时，不能靠该模板算"有模板"。

        为了让结论只取决于模板银行，这里把骨架路径指向不存在的文件
        （否则骨架里本来就有 Router，`has_template("router", …)` 仍会因骨架回退而返回 True）。
        """
        missing = str(Path(tempfile.gettempdir()) / "ans_no_such_skeleton.pkt")
        with mock.patch.object(
            tb, "_bank_templates", return_value={"2960-24tt": _switch_template()}
        ):
            self.assertFalse(tb.has_template("router", "2960-24TT", skeleton_path=missing))
            self.assertTrue(tb.has_template("switch", "2960-24TT", skeleton_path=missing))

    def test_matching_model_is_used_as_is(self):
        root = tb.xml_safe.fromstring(tb.decrypt_pkt_bytes(SKELETON.read_bytes()))
        element, note = tb._resolve_template(root, "switch", "2960-24TT")
        self.assertEqual(tb.template_device_type(element), "switch")
        self.assertIsNone(note)


def _switch_template():
    """一个最小的交换机模板元素（只带 ENGINE/TYPE，够类型校验用）。"""
    import xml.etree.ElementTree as ET

    return ET.fromstring("<DEVICE><ENGINE><TYPE model='2960-24TT'>Switch</TYPE></ENGINE></DEVICE>")


class TestSpecValidation(unittest.TestCase):
    def test_duplicate_names_raises(self):
        spec = {
            "devices": [{"name": "A", "type": "switch"}, {"name": "A", "type": "pc"}],
            "links": [],
        }
        with self.assertRaises(ValueError):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))

    def test_unsupported_type_raises(self):
        """未纳入的设备类型必须**明确报错**，而不是静默生成一台奇怪设备。

        第十四轮把 `firewall` 纳入了支持范围（原用例正是拿它当"不支持"的例子），
        所以这里换成仍然不支持的类型：`cloud`（CPT 里只有同轴/电话口，骨架的
        电缆模板接不上）。
        """
        spec = {"devices": [{"name": "X", "type": "cloud"}], "links": []}
        with self.assertRaises(ValueError):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))

    def test_newly_supported_types_do_not_raise(self):
        """第十四轮纳入的类型都要能真正生成 `.pkt`（不是只放进白名单）。"""
        from ai_network_suite import topology_reader
        from ai_network_suite.pkt_crypto import decrypt_pkt_bytes

        with tempfile.TemporaryDirectory() as tmp:
            for dtype, model in (
                ("firewall", "5505"),
                ("wlc", "WLC-2504"),
                ("ap", "AccessPoint-PT"),
                ("wireless_router", "Linksys-WRT300N"),
                ("hub", "Hub-PT"),
                ("repeater", "Repeater-PT"),
            ):
                with self.subTest(device_type=dtype):
                    spec = {
                        "devices": [{"name": "D1", "type": dtype, "model": model}],
                        "links": [],
                    }
                    out = Path(tmp) / f"{dtype}.pkt"
                    tb.build_pkt(spec, str(SKELETON), str(out))
                    self.assertTrue(out.exists(), f"{dtype} 没有产出 .pkt")
                    # 产出必须是可读回的真实 .pkt（而非空文件/异常短文件）
                    data = topology_reader.parse_topology_xml(decrypt_pkt_bytes(out.read_bytes()))
                    self.assertEqual(len(data["devices"]), 1)

    def test_link_to_unknown_device_raises(self):
        spec = {
            "devices": [{"name": "SW1", "type": "switch"}],
            "links": [
                {
                    "src": "SW1",
                    "src_port": "FastEthernet0/1",
                    "dst": "GHOST",
                    "dst_port": "FastEthernet0",
                }
            ],
        }
        with self.assertRaises(ValueError):
            tb.build_pkt(spec, skeleton_path=str(SKELETON))


if __name__ == "__main__":
    unittest.main(verbosity=2)
