"""整合版 CLI 入口：两个独立功能。

① 生成拓扑：  python main.py --gen-topology "3台PC通过交换机接入路由器，划分VLAN 10" -o out/topo.pkt
② 生成配置：  python main.py --topology lab.pkt --input "为所有交换机划分VLAN 10"
② 默认需求：  python main.py --topology lab.pkt      （省略 --input 时用内置默认需求）
快速模式：    python main.py --offline --input "两台PC连到交换机"
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys

from . import cli_generator, config_scenarios, layout, logging_setup, nlp_parser, pipeline

_log = logging_setup.get_logger(__name__)


def _setup_console_encoding() -> None:
    """把标准输出/错误切到 UTF-8。

    Windows 控制台默认编码并非 UTF-8，中文输出会乱码甚至抛
    ``UnicodeEncodeError``；逐流尝试重设（非 TTY 或已重定向时可能不支持，
    因此逐个 hasattr 判断而不是只看 stdout）。
    """
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            with contextlib.suppress(ValueError, OSError):
                stream.reconfigure(encoding="utf-8")


def _handle_error(exc: Exception) -> int:
    """打印可读错误并返回**非零**退出码。

    对抗式复核 B2：原先错误路径也 exit 0，于是 ``main.py --topology missing.pkt``
    之类的失败在脚本/CI 里完全无法检测。现在错误一律以退出码 1 结束
    （打印仍然保持中文友好，两者不冲突）。
    """
    _log.error("命令执行失败: %s", exc, exc_info=_log.isEnabledFor(10))
    # 用户可见的错误出口同样必须脱敏：异常文本可能带出 api_base 上的 api_key
    # 查询参数，或 requests 回显的 Authorization 值（对抗式复核 A1）。
    print(f"[错误] {logging_setup.redact(str(exc))}")
    return 1


def run_gen_topology(
    user_text: str,
    out_path: str,
    layout_options: layout.LayoutOptions | None = None,
) -> None:
    """① 自然语言 -> 带配置的 .pkt（业务序列见 :mod:`ai_network_suite.pipeline`）。"""
    result = pipeline.generate_topology(
        user_text,
        out_path,
        layout_options=layout_options,
        progress=lambda msg: print(f"==> {msg}"),
    )
    print("\n".join(result.summary_lines()))


def run_gen_configs(topo_path: str, user_text: str) -> None:
    """② 读取拓扑 -> 每台设备配置。"""
    result = pipeline.generate_configs(
        topo_path,
        user_text,
        progress=lambda msg: print(f"==> {msg}"),
    )
    print("【拓扑解析成功】")
    print(result.summary)
    for w in result.warnings:
        print(f"[提示] {w}")
    print("\n【生成的设备配置】")
    for dev in result.devices:
        print(f"===== {dev['name']} ({dev['type']}) =====")
        print("\n".join(dev["config"]) if dev["config"] else "(主机设备，无需配置)")
        print()


def main() -> int:
    _setup_console_encoding()
    parser = argparse.ArgumentParser(description="AI 网络拓扑一体化工具（生成拓扑 / 生成配置指令）")
    parser.add_argument(
        "--gen-topology", metavar="需求", help="① 自然语言 -> 生成带配置的 .pkt（需配合 -o）"
    )
    parser.add_argument("-o", "--output", help="① 输出 .pkt 路径")
    parser.add_argument(
        "--topology",
        metavar="FILE",
        help="② 读取 .pkt/.xml 拓扑（不给 --input 时用内置默认配置需求）",
    )
    parser.add_argument("--input", help="② 配置需求描述（省略则用内置默认需求）")
    parser.add_argument(
        "--offline", action="store_true", help="快速模式：本地离线解析（不调用 AI）"
    )
    parser.add_argument(
        "--layout",
        choices=["hierarchical", "grid"],
        default="hierarchical",
        help="① 拓扑布局策略：hierarchical=分层（默认，符合网络层次）；grid=旧版 3 列网格",
    )
    parser.add_argument("--h-spacing", type=float, default=None, help="① 同层最小水平间距（px）")
    parser.add_argument("--v-spacing", type=float, default=None, help="① 层间垂直间距（px）")
    args = parser.parse_args()

    if args.gen_topology:
        out = args.output or os.path.join("out", "topology.pkt")
        overrides = {}
        if args.h_spacing is not None:
            overrides["h_spacing"] = args.h_spacing
        if args.v_spacing is not None:
            overrides["v_spacing"] = args.v_spacing
        layout_options = layout.LayoutOptions(strategy=args.layout, **overrides)
        try:
            run_gen_topology(args.gen_topology, out, layout_options=layout_options)
        except Exception as exc:
            return _handle_error(exc)
        return 0

    if args.topology:
        # ② 的空需求不再报错：与 GUI 走**同一份**内置默认需求（用户要求，
        # 单一真源在 config_scenarios.DEFAULT_CONFIG_PROMPT）。① 仍要求显式需求。
        req = args.input or config_scenarios.DEFAULT_CONFIG_PROMPT
        if not args.input:
            print(f"[提示] 未提供 --input，使用内置默认配置需求：\n{req}\n")
        try:
            run_gen_configs(args.topology, req)
        except Exception as exc:
            return _handle_error(exc)
        return 0

    if args.input:
        try:
            data = nlp_parser.parse(args.input, offline=args.offline)
            print("【解析得到的 JSON】")
            print(json.dumps(data, ensure_ascii=False, indent=2))
            print("【生成的 CLI 配置】")
            print(cli_generator.generate_cli(data))
        except Exception as exc:
            return _handle_error(exc)
        return 0

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
