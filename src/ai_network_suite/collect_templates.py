"""模板收集工具：从真实 CPT 8.2 文件提取设备模板到 resources/templates/。

用途：扩充"生成拓扑"支持的设备型号。用户用 Cisco Packet Tracer 8.2
手动搭一个含目标设备（Server-PT / ASA / 3560 / 打印机…）的拓扑并保存，
然后运行本工具，即可把这些型号加入模板银行，之后 ① 生成拓扑就能使用。

用法：
  python collect_templates.py <8.2格式.pkt> [--out resources/templates]
"""

from __future__ import annotations

import argparse
import sys

from . import topology_builder as tb

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="从 CPT 8.2 .pkt 提取设备模板")
    parser.add_argument("pkt", help="真实 CPT 8.2 格式的 .pkt 文件路径（需与骨架同代）")
    parser.add_argument(
        "--out", default=tb._TEMPLATES_DIR, help="模板输出目录（默认 resources/templates）"
    )
    args = parser.parse_args()

    written = tb.export_device_templates(args.pkt, out_dir=args.out)
    if not written:
        print("未提取到设备模板（请确认是 CPT 8.2 格式文件）")
        return
    print(f"已提取 {len(written)} 个设备模板到 {args.out}:")
    for w in written:
        print("  ", w)
    print("\n之后运行 gui_app / main.py --gen-topology 即可使用这些型号。")


if __name__ == "__main__":
    main()
