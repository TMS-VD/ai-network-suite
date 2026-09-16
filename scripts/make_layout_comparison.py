"""可复现地生成 ``docs/images/layout-comparison.png``（旧网格 vs 分层布局）。

为什么需要脚本（而不是手工画图）
--------------------------------
README 用这张图说明布局改进，并声称它"由 ``layout`` 引擎产出的真实坐标渲染、
因此可复现"。第二轮对抗式复核（B4）指出：仓库里**没有任何**脚本或测试能复现它——
这类"看起来可复现、实际无法复核"的声明正是本项目的审计重点。

本脚本用**同一份拓扑规格**分别按两种策略算坐标（``strategy="grid"` 与默认分层），
再把两台坐标画成并排示意图；判定指标（交叉数/重叠/层级数）由 ``layout`` 现场计算，
因此图上的数字与引擎永远一致。

用法::

    .\\.venv\\Scripts\\python scripts/make_layout_comparison.py [--out 路径]

无 Pillow 或无法加载字体时给出明确提示；无中日韩字体时标签自动退回英文
（图像仍可复现，只是语言不同）。
"""

from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from ai_network_suite import layout, roles  # noqa: E402  (必须在 sys.path 调整之后)

OUT = REPO / "docs" / "images" / "layout-comparison.png"

#: 与测试基准一致的中型公司场景（ISP + 防火墙 + 3560 核心 + 2×2960 接入双上行 + 4 PC + Server）
SPEC: dict = {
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

#: 设备框边框色（按角色区分，与 README 里"链路按语义着色"的说明呼应）
_ROLE_BORDER = {
    roles.Role.INTERNET: layout.LINK_COLORS["wan"],
    roles.Role.FIREWALL: layout.LINK_COLORS["firewall"],
    roles.Role.CORE: layout.LINK_COLORS["uplink"],
    roles.Role.AGGREGATION: layout.LINK_COLORS["uplink"],
    roles.Role.ACCESS: layout.LINK_COLORS["access"],
    roles.Role.SERVER: layout.LINK_COLORS["server"],
    roles.Role.HOST: "#8a8a8a",
    roles.Role.OTHER: "#8a8a8a",
}

PANEL = (780, 430)
MARGIN = 24
#: 面板内留给标题/指标行的顶部空间（否则示意区会压到标题上）
TOP = 62
BOX = (86, 34)
FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/msyh.ttf",
    "C:/Windows/Fonts/simhei.ttf",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/System/Library/Fonts/PingFang.ttc",
)


def _load_font(size: int) -> tuple[ImageFont.FreeTypeFont | ImageFont.ImageFont, bool]:
    """返回 (字体, 是否支持中日韩)。"""
    for candidate in FONT_CANDIDATES:
        if Path(candidate).is_file():
            try:
                return ImageFont.truetype(candidate, size), True
            except OSError:
                continue
    return ImageFont.load_default(), False


def _text(cjk: bool, chinese: str, english: str) -> str:
    return chinese if cjk else english


def _fit(positions: dict[str, tuple[float, float]]) -> tuple[float, float, float]:
    """把任意坐标缩放进一个面板，返回 (scale, dx, dy)。"""
    xs = [p[0] for p in positions.values()]
    ys = [p[1] for p in positions.values()]
    span_x = max(max(xs) - min(xs), 1.0)
    span_y = max(max(ys) - min(ys), 1.0)
    inner_w = PANEL[0] - 2 * MARGIN - BOX[0]
    inner_h = PANEL[1] - TOP - MARGIN - BOX[1]
    scale = min(inner_w / span_x, inner_h / span_y)
    dx = MARGIN + (inner_w - span_x * scale) / 2 - min(xs) * scale
    dy = TOP + (inner_h - span_y * scale) / 2 - min(ys) * scale
    return scale, dx, dy


def _draw_panel(
    draw: ImageDraw.ImageDraw,
    origin: tuple[int, int],
    positions: dict[str, tuple[float, float]],
    title: str,
    metrics: str,
    title_font,
    small_font,
) -> None:
    x0, y0 = origin
    draw.rectangle([x0, y0, x0 + PANEL[0], y0 + PANEL[1]], outline="#d0d0d0", width=1)
    draw.text((x0 + MARGIN, y0 + 12), title, fill="#111111", font=title_font)
    draw.text((x0 + MARGIN, y0 + 40), metrics, fill="#555555", font=small_font)

    scale, dx, dy = _fit(positions)

    def point(name: str) -> tuple[float, float]:
        px, py = positions[name]
        return x0 + px * scale + dx + BOX[0] / 2, y0 + py * scale + dy + BOX[1] / 2

    role_of = {
        d["name"]: roles.classify(d["name"], d.get("type", ""), d.get("model"))
        for d in SPEC["devices"]
    }
    # 1) 先画连线（让设备框压在上面）
    for link in SPEC["links"]:
        src, dst = link["src"], link["dst"]
        colour = layout.link_style(role_of[src], role_of[dst])
        draw.line([point(src), point(dst)], fill=colour, width=2)
    # 2) 再画设备框与名字
    for name, (px, py) in positions.items():
        bx, by = x0 + px * scale + dx, y0 + py * scale + dy
        border = _ROLE_BORDER.get(role_of.get(name, roles.Role.OTHER), "#8a8a8a")
        draw.rounded_rectangle(
            [bx, by, bx + BOX[0], by + BOX[1]], radius=8, outline=border, width=2, fill="#ffffff"
        )
        tw = draw.textlength(name, font=small_font)
        draw.text((bx + (BOX[0] - tw) / 2, by + 8), name, fill="#222222", font=small_font)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    out = OUT
    if "--out" in args:
        index = args.index("--out")
        if index + 1 >= len(args):
            raise SystemExit("--out 需要一个路径参数")
        out = Path(args[index + 1]).resolve()

    grid = layout.compute_layout(SPEC, layout.LayoutOptions(strategy="grid"))
    hier = layout.compute_layout(SPEC)
    grid_m = layout.layout_metrics(SPEC, grid)
    hier_m = layout.layout_metrics(SPEC, hier)

    title_font, cjk = _load_font(20)
    small_font, _ = _load_font(14)
    width = PANEL[0] * 2 + 3 * 20
    height = PANEL[1] + 96
    image = Image.new("RGB", (width, height), "#ffffff")
    draw = ImageDraw.Draw(image)

    draw.text(
        (20, 16),
        _text(
            cjk,
            "同一份拓扑规格（10 设备 / 11 链路）在两种布局策略下的坐标示意",
            "Same topology spec (10 devices / 11 links) under two layout strategies",
        ),
        fill="#111111",
        font=title_font,
    )
    _draw_panel(
        draw,
        (20, 66),
        grid,
        _text(cjk, "旧版：按数组下标摆 3 列网格", "Old: 3-column grid by array index"),
        _text(
            cjk,
            f"交叉 {grid_m['crossings']} · 重叠 {grid_m['overlaps']} · 层级 {grid_m['tiers']}",
            f"crossings {grid_m['crossings']} · overlaps {grid_m['overlaps']} · tiers {grid_m['tiers']}",
        ),
        title_font,
        small_font,
    )
    _draw_panel(
        draw,
        (PANEL[0] + 40, 66),
        hier,
        _text(cjk, "新版：分层布局（按网络层次自动排布）", "New: hierarchical layout"),
        _text(
            cjk,
            (
                f"交叉 {hier_m['crossings']} · 重叠 {hier_m['overlaps']} · "
                f"层级 {hier_m['tiers']} · 同层 y 极差 {hier_m['max_y_spread_in_tier']:.0f}px"
            ),
            (
                f"crossings {hier_m['crossings']} · overlaps {hier_m['overlaps']} · "
                f"tiers {hier_m['tiers']} · same-tier Y spread {hier_m['max_y_spread_in_tier']:.0f}px"
            ),
        ),
        title_font,
        small_font,
    )

    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    try:
        shown = out.relative_to(REPO)
    except ValueError:
        shown = out
    print(
        f"已写出 {shown} ({image.width}x{image.height}, {out.stat().st_size} 字节) "
        f"grid 交叉={grid_m['crossings']} 分层交叉={hier_m['crossings']} "
        f"字体={'CJK' if cjk else 'default'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
