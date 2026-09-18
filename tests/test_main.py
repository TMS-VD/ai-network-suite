"""main（命令行入口）的测试：参数解析、输出呈现与错误路径。

入口层此前完全没有测试（0% 覆盖）。这里覆盖到"参数是否正确构造并透传"、
"错误是否被友好呈现"这一层，而不重复测试 pipeline 的内部逻辑。
"""

from __future__ import annotations

import contextlib
import io
import os
import unittest
from unittest import mock

from ai_network_suite import config_scenarios, layout, main, pipeline


def _run_main(argv: list[str]) -> tuple[int, str]:
    """以给定 argv 调用 main()，返回 (退出码, stdout+stderr)。

    退出码取 ``main()`` 的**返回值**（入口脚本用 ``raise SystemExit(main())``
    把它变成进程退出码）；若它抛 ``SystemExit`` 则以该码为准。
    """
    buf = io.StringIO()
    code = 0
    with (
        mock.patch("sys.argv", ["main.py", *argv]),
        contextlib.redirect_stdout(buf),
        contextlib.redirect_stderr(buf),
    ):
        try:
            result = main.main()
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else 1
        else:
            code = result if isinstance(result, int) else 0
    return code, buf.getvalue()


class TestConsoleEncoding(unittest.TestCase):
    def test_setup_console_encoding_is_safe(self):
        main._setup_console_encoding()  # 不应抛异常

    def test_handles_stream_without_reconfigure(self):
        class _NoReconfigure:
            pass

        with mock.patch("sys.stdout", _NoReconfigure()), mock.patch("sys.stderr", _NoReconfigure()):
            main._setup_console_encoding()  # 不应抛异常


class TestHandleError(unittest.TestCase):
    def test_prints_chinese_prefix(self):
        with self.assertLogs("ai_network_suite.main", level="ERROR"):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                main._handle_error(ValueError("出错了"))
        self.assertIn("[错误] 出错了", buf.getvalue())


class TestRunGenTopology(unittest.TestCase):
    def _fake_result(self):
        return pipeline.TopologyResult(
            out_path="out/t.pkt",
            spec={"devices": [{"name": "SW1"}], "links": []},
            warnings=["提示A"],
            quality=["建议B"],
        )

    def test_prints_summary(self):
        buf = io.StringIO()
        with (
            mock.patch(
                "ai_network_suite.main.pipeline.generate_topology", return_value=self._fake_result()
            ),
            contextlib.redirect_stdout(buf),
        ):
            main.run_gen_topology("需求", "out/t.pkt")
        out = buf.getvalue()
        self.assertIn("拓扑生成成功", out)
        self.assertIn("提示A", out)
        self.assertIn("建议B", out)

    def test_progress_is_printed_with_arrow(self):
        buf = io.StringIO()
        captured = {}

        def fake(user_text, out_path, **kwargs):
            captured["progress"] = kwargs.get("progress")
            kwargs["progress"]("阶段一")
            return self._fake_result()

        with (
            mock.patch("ai_network_suite.main.pipeline.generate_topology", side_effect=fake),
            contextlib.redirect_stdout(buf),
        ):
            main.run_gen_topology("需求", "out/t.pkt")
        self.assertIn("==> 阶段一", buf.getvalue())
        self.assertIsNotNone(captured["progress"])

    def test_layout_options_forwarded(self):
        opts = layout.LayoutOptions(strategy="grid", h_spacing=250.0)
        with (
            mock.patch(
                "ai_network_suite.main.pipeline.generate_topology", return_value=self._fake_result()
            ) as gen,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            main.run_gen_topology("需求", "out/t.pkt", layout_options=opts)
        self.assertIs(gen.call_args.kwargs["layout_options"], opts)


class TestRunGenConfigs(unittest.TestCase):
    def _fake_result(self):
        return pipeline.ConfigsResult(
            data={"devices": [{"name": "SW1", "configurable": True}]},
            summary="【摘要】SW1(switch)",
            devices=[
                {"name": "SW1", "type": "switch", "config": ["hostname SW1"]},
                {"name": "PC1", "type": "pc", "config": []},
            ],
            warnings=["端口已修正"],
        )

    def test_prints_summary_configs_and_pc_placeholder(self):
        buf = io.StringIO()
        with (
            mock.patch(
                "ai_network_suite.main.pipeline.generate_configs", return_value=self._fake_result()
            ),
            contextlib.redirect_stdout(buf),
        ):
            main.run_gen_configs("topo.pkt", "需求")
        out = buf.getvalue()
        self.assertIn("拓扑解析成功", out)
        self.assertIn("SW1(switch)", out)
        self.assertIn("hostname SW1", out)
        self.assertIn("主机设备，无需配置", out)
        self.assertIn("端口已修正", out)


class TestArgparseRouting(unittest.TestCase):
    def test_no_args_prints_help(self):
        code, out = _run_main([])
        self.assertEqual(code, 0)
        self.assertIn("usage:", out)
        self.assertIn("--gen-topology", out)

    def test_topology_without_input_uses_the_builtin_default_prompt(self):
        """② 空需求**不再报错**：走与 GUI 同一份内置默认需求（用户 2026-09-18 要求）。

        本条原先断言"缺 --input 时退出码非零 + 提示 --input"，行为已被用户改掉；
        改写而不是删除，是为了让"这里曾经拦截过"留下痕迹——将来若有人把它改回
        报错，红的是这条用例，而不是某个用户。
        """
        with mock.patch("ai_network_suite.main.run_gen_configs") as fn:
            code, out = _run_main(["--topology", "x.pkt"])
        self.assertEqual(code, 0)
        fn.assert_called_once_with("x.pkt", config_scenarios.DEFAULT_CONFIG_PROMPT)
        # 默认需求必须**打印出来**：命令行用户看不到输入框，得知道模型读了什么
        self.assertIn(config_scenarios.DEFAULT_CONFIG_PROMPT, out)

    def test_topology_with_explicit_input_is_still_honoured(self):
        """显式给了 --input 就用它，默认需求不得覆盖用户的原话。"""
        with mock.patch("ai_network_suite.main.run_gen_configs") as fn:
            code, _out = _run_main(["--topology", "x.pkt", "--input", "只配 VLAN 10"])
        self.assertEqual(code, 0)
        fn.assert_called_once_with("x.pkt", "只配 VLAN 10")

    def test_offline_input_prints_json_and_cli(self):
        code, out = _run_main(["--offline", "--input", "两台PC连到交换机，划分VLAN 10"])
        self.assertEqual(code, 0)
        self.assertIn("解析得到的 JSON", out)
        self.assertIn("生成的 CLI 配置", out)
        self.assertIn("enable", out)
        self.assertIn("write memory", out)

    def test_gen_topology_calls_pipeline(self):
        fake = pipeline.TopologyResult(out_path="out/x.pkt", spec={"devices": [], "links": []})
        with mock.patch(
            "ai_network_suite.main.pipeline.generate_topology", return_value=fake
        ) as gen:
            code, _out = _run_main(["--gen-topology", "需求", "-o", "out/x.pkt"])
        self.assertEqual(code, 0)
        self.assertEqual(gen.call_args.args[0], "需求")
        self.assertEqual(gen.call_args.args[1], "out/x.pkt")

    def test_gen_topology_default_output_path(self):
        fake = pipeline.TopologyResult(
            out_path="out/topology.pkt", spec={"devices": [], "links": []}
        )
        with mock.patch(
            "ai_network_suite.main.pipeline.generate_topology", return_value=fake
        ) as gen:
            _run_main(["--gen-topology", "需求"])
        # 用 os.path.join 比较，避免 Windows 分隔符差异
        self.assertEqual(gen.call_args.args[1], os.path.join("out", "topology.pkt"))

    def test_layout_flags_build_layout_options(self):
        fake = pipeline.TopologyResult(out_path="o.pkt", spec={"devices": [], "links": []})
        with mock.patch(
            "ai_network_suite.main.pipeline.generate_topology", return_value=fake
        ) as gen:
            _run_main(
                [
                    "--gen-topology",
                    "需求",
                    "-o",
                    "o.pkt",
                    "--layout",
                    "grid",
                    "--h-spacing",
                    "250",
                    "--v-spacing",
                    "180",
                ]
            )
        opts = gen.call_args.kwargs["layout_options"]
        self.assertEqual(opts.strategy, "grid")
        self.assertEqual(opts.h_spacing, 250.0)
        self.assertEqual(opts.v_spacing, 180.0)

    def test_layout_defaults(self):
        fake = pipeline.TopologyResult(out_path="o.pkt", spec={"devices": [], "links": []})
        with mock.patch(
            "ai_network_suite.main.pipeline.generate_topology", return_value=fake
        ) as gen:
            _run_main(["--gen-topology", "需求", "-o", "o.pkt"])
        opts = gen.call_args.kwargs["layout_options"]
        self.assertEqual(opts.strategy, "hierarchical")
        # 未指定时不应覆盖默认间距
        self.assertEqual(opts.h_spacing, layout.LayoutOptions().h_spacing)

    def test_topology_routes_to_run_gen_configs(self):
        with (
            mock.patch("ai_network_suite.main.run_gen_configs") as fn,
            mock.patch("ai_network_suite.main._setup_console_encoding"),
        ):
            code, _out = _run_main(["--topology", "t.pkt", "--input", "需求"])
        self.assertEqual(code, 0)
        fn.assert_called_once_with("t.pkt", "需求")


class TestErrorPresentation(unittest.TestCase):
    """错误必须**既**友好呈现、**又**给出非零退出码。

    对抗式复核 B2：原先所有错误路径都 exit 0，脚本/CI 无法据退出码发现失败
    （"错误被友好呈现"与"进程以失败码结束"并不冲突，两者都要）。
    """

    def test_gen_topology_failure_is_reported_and_nonzero(self):
        with (
            mock.patch(
                "ai_network_suite.main.pipeline.generate_topology",
                side_effect=RuntimeError("未配置 DEEPSEEK_API_KEY"),
            ),
            self.assertLogs("ai_network_suite.main", level="ERROR"),
        ):
            code, out = _run_main(["--gen-topology", "需求", "-o", "o.pkt"])
        self.assertEqual(code, 1, "失败必须以非零退出码结束（否则自动化无法检测失败）")
        self.assertIn("[错误] 未配置 DEEPSEEK_API_KEY", out)

    def test_gen_configs_failure_is_reported(self):
        with (
            mock.patch(
                "ai_network_suite.main.pipeline.generate_configs", side_effect=ValueError("坏文件")
            ),
            self.assertLogs("ai_network_suite.main", level="ERROR"),
        ):
            code, out = _run_main(["--topology", "t.pkt", "--input", "需求"])
        self.assertEqual(code, 1)
        self.assertIn("[错误] 坏文件", out)

    def test_offline_bad_input_is_reported(self):
        with self.assertLogs("ai_network_suite.main", level="ERROR"):
            code, out = _run_main(["--input", "x"])  # 非 offline 会尝试调用 LLM → 无 key 失败
        self.assertEqual(code, 1)
        self.assertIn("[错误]", out)

    def test_error_message_is_redacted(self):
        """用户可见的错误文本同样要脱敏（密钥可能出现在 api_base 查询参数里）。"""
        leaky = "401 Client Error: url: http://h/v1?api_key=sk-live-9f3a2b7c8d1e4f5a6b0c"
        with (
            mock.patch(
                "ai_network_suite.main.pipeline.generate_topology",
                side_effect=RuntimeError(leaky),
            ),
            self.assertLogs("ai_network_suite.main", level="ERROR"),
        ):
            code, out = _run_main(["--gen-topology", "需求", "-o", "o.pkt"])
        self.assertEqual(code, 1)
        self.assertNotIn("sk-live-9f3a2b7c8d1e4f5a6b0c", out, "CLI 打印了未脱敏的密钥")
        self.assertIn("***", out)


class TestRootLauncherExitCode(unittest.TestCase):
    """根启动脚本 `python main.py …` 必须把失败变成**非零进程退出码**。

    第五轮复核 B5：`main.py` 直接 `main()`（丢弃返回值），于是 README 记录的
    CLI 用法失败时退出码恒为 0——`_handle_error` 的修复在 `python -m` 与
    console-script 两条入口上有效，唯独这个兼容入口被绕过，CI/脚本察觉不到失败。
    这里跑**真实子进程**，因此覆盖的是"进程退出码"而不是函数返回值。
    """

    def test_failing_run_exits_nonzero(self):
        import subprocess
        import sys
        from pathlib import Path

        repo = Path(__file__).resolve().parent.parent
        proc = subprocess.run(
            [
                sys.executable,
                str(repo / "main.py"),
                "--topology",
                str(repo / "definitely_missing.pkt"),
                "--input",
                "需求",
            ],
            cwd=repo,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
            env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        )
        self.assertNotEqual(proc.returncode, 0, "根启动脚本失败时退出码仍为 0")
        self.assertIn("[错误]", proc.stdout + proc.stderr)


class TestPackageEntryGuards(unittest.TestCase):
    """`python -m ai_network_suite` 是 **GUI** 入口：写错参数要立刻提示退出。

    第二轮复核 B2：把 CLI 参数写在这个入口时，原先会"忽略参数、直接开窗口"，
    在自动化脚本里表现为进程挂住（探针因此等到 180s 超时）。
    """

    def test_unknown_flag_exits_with_code_2(self):
        from ai_network_suite import __main__ as pkg_main

        with (
            mock.patch("sys.argv", ["ai_network_suite", "--topology", "x.pkt", "--input", "y"]),
            mock.patch.object(pkg_main.gui_app, "main") as gui_main,
            contextlib.redirect_stderr(io.StringIO()) as err,
            self.assertRaises(SystemExit) as ctx,
        ):
            pkg_main.main()
        self.assertEqual(ctx.exception.code, 2)
        gui_main.assert_not_called()
        self.assertIn("main.py --help", err.getvalue())

    def test_positional_argument_also_exits_with_code_2(self):
        """**位置参数**同样要拦（第三轮 A11 的那一半，第五轮复核指出无测试）。

        原先只拦 `-` 开头的参数，于是 `python -m ai_network_suite some_file.pkt`
        仍然静默开窗挂住（复核实测 12 s 未返回）——而"防止把 CLI 参数写进 GUI 入口"
        正是该守卫的目的。上面的用例传的全是带 `-` 的参数，因此删掉"位置参数也拦"
        这一行时测试依然全绿；这条把它钉住。
        """
        from ai_network_suite import __main__ as pkg_main

        for argv in (["prog", "x.pkt"], ["prog", "需求文本"], ["prog", "x.pkt", "--selftest"]):
            with (
                self.subTest(argv=argv),
                mock.patch("sys.argv", argv),
                mock.patch.object(pkg_main.gui_app, "main") as gui_main,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as ctx,
            ):
                pkg_main.main()
            self.assertEqual(ctx.exception.code, 2, f"{argv} 未被拦下")
            gui_main.assert_not_called()

    def test_gui_flags_are_forwarded(self):
        from ai_network_suite import __main__ as pkg_main

        for flag in ("--selftest", "--gui-smoke"):
            with (
                self.subTest(flag=flag),
                mock.patch("sys.argv", ["ai_network_suite", flag]),
                mock.patch.object(pkg_main.gui_app, "main") as gui_main,
            ):
                pkg_main.main()
            gui_main.assert_called_once()


if __name__ == "__main__":
    unittest.main(verbosity=2)
