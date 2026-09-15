"""整合版 CLI 入口：两个独立功能。

① 生成拓扑：  python main.py --gen-topology "3台PC通过交换机接入路由器，划分VLAN 10" -o out/topo.pkt
② 生成配置：  python main.py --topology lab.pkt --input "为所有交换机划分VLAN 10"
快速模式：    python main.py --offline --input "两台PC连到交换机"
"""

from __future__ import annotations

import argparse
import json
import os
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")

from . import cli_generator
from . import layout
from . import nlp_parser
from . import topology_builder
from . import topology_quality
from . import topology_reader


def _handle_error(exc: Exception) -> None:
    print(f"[错误] {exc}")


def run_gen_topology(
    user_text: str,
    out_path: str,
    layout_options: layout.LayoutOptions | None = None,
) -> None:
    """① 自然语言 -> 带配置的 .pkt。"""
    cfg = nlp_parser.load_config()
    if not cfg["api_key"]:
        raise RuntimeError("未配置 DEEPSEEK_API_KEY（请在 .env 或 config.json 中设置）")
    print("==> 调用 DeepSeek 生成拓扑规格…")
    spec = nlp_parser.generate_topology_spec(user_text, config=cfg)
    # 确定性拓扑修复（修正 LLM 布线错误：防环路、主机改接接入交换机）
    spec = topology_quality.sanitize_topology(spec)
    # 无模板设备类型优雅降级
    missing = [d["name"] for d in spec["devices"] if not topology_builder.has_template(d["type"])]
    if missing:
        types = {d["name"]: d["type"] for d in spec["devices"]}
        spec = topology_builder.drop_devices(spec, missing)
        spec.setdefault("warnings", []).append(
            f"以下设备因缺少模板已跳过: {', '.join(f'{n}({types[n]})' for n in missing)}；"
            "可用 collect_templates.py 从真实 CPT 8.2 文件导入对应型号模板后重新生成"
        )
    for w in spec.get("warnings", []):
        print(f"[提示] {w}")
    print("==> 构建并加密 .pkt…")
    topology_builder.build_pkt(spec, out_path=out_path, layout_options=layout_options)
    print(f"==> 已生成: {os.path.abspath(out_path)}（可在 Cisco Packet Tracer 中打开）")
    quality = topology_quality.check_topology_quality(spec)
    if quality:
        print("\n【架构质量建议】")
        for q in quality:
            print(f"  - {q}")
    print(json.dumps({k: v for k, v in spec.items() if k != "warnings"}, ensure_ascii=False, indent=2))


def run_gen_configs(topo_path: str, user_text: str) -> None:
    """② 读取拓扑 -> 每台设备配置。"""
    cfg = nlp_parser.load_config()
    data, summary = topology_reader.load_topology(topo_path)
    print("【拓扑解析成功】")
    print(summary)
    known = [d["name"] for d in data["devices"] if d.get("configurable", True)]
    result = nlp_parser.generate_configs_from_topology(summary, user_text, config=cfg, known_names=known)
    for w in result["warnings"]:
        print(f"[提示] {w}")
    print("\n【生成的设备配置】")
    for dev in result["devices"]:
        print(f"===== {dev['name']} ({dev['type']}) =====")
        print("\n".join(dev["config"]) if dev["config"] else "(主机设备，无需配置)")
        print()


def main() -> None:
    parser = argparse.ArgumentParser(description="AI 网络拓扑一体化工具（生成拓扑 / 生成配置指令）")
    parser.add_argument("--gen-topology", metavar="需求", help="① 自然语言 -> 生成带配置的 .pkt（需配合 -o）")
    parser.add_argument("-o", "--output", help="① 输出 .pkt 路径")
    parser.add_argument("--topology", metavar="FILE", help="② 读取 .pkt/.xml 拓扑（需配合 --input）")
    parser.add_argument("--input", help="② 配置需求描述")
    parser.add_argument("--offline", action="store_true", help="快速模式：本地离线解析（不调用 AI）")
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
        except Exception as exc:  # noqa: BLE001
            _handle_error(exc)
        return

    if args.topology:
        if not args.input:
            parser.error("--topology 需要配合 --input 配置需求")
        try:
            run_gen_configs(args.topology, args.input)
        except Exception as exc:  # noqa: BLE001
            _handle_error(exc)
        return

    if args.input:
        try:
            data = nlp_parser.parse(args.input, offline=args.offline)
            print("【解析得到的 JSON】")
            print(json.dumps(data, ensure_ascii=False, indent=2))
            print("【生成的 CLI 配置】")
            print(cli_generator.generate_cli(data))
        except Exception as exc:  # noqa: BLE001
            _handle_error(exc)
        return

    parser.print_help()


if __name__ == "__main__":
    main()
