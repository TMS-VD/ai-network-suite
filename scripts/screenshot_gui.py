"""可复现的 GUI 截图脚本：生成 ``docs/images/gui-main.png``。

为什么需要一个脚本（而不是手工截图）
------------------------------------
文档里的界面截图是**可验证声明**的一部分：如果界面换了主题、改了区块，
而截图没跟着换，README 就在说谎。手工截图无法复现、也无法在 CI 里复核，
因此把"截图"变成一条可重复执行的命令：

    .\\.venv\\Scripts\\python scripts/screenshot_gui.py

实现要点
--------
* 用产品自己的入口（``gui_app._create_root`` + ``NetConfigGenApp``）建窗，
  因此截图颜色/字体/主题与交付产物**完全一致**（主题切换会自动反映）；
* 用 Win32 ``PrintWindow(PW_RENDERFULLCONTENT)`` 抓**该窗口自己**的像素，
  不抓整个桌面——不会把使用者的其它窗口拍进去；
* 依赖 Pillow（dev 组依赖），仅此脚本使用，不进运行时依赖。
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import sys
import tkinter as tk
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

from PIL import Image

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from ai_network_suite import gui_app  # noqa: E402  (必须在 sys.path 调整之后)

OUT = REPO / "docs" / "images" / "gui-main.png"

PW_RENDERFULLCONTENT = 0x00000002
DIB_RGB_COLORS = 0


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def capture_window(hwnd: int) -> Image.Image:
    """抓取指定窗口的客户区像素（不抓桌面）。"""
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    rect = wintypes.RECT()
    if not user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)):
        raise OSError("GetWindowRect 失败")
    width, height = rect.right - rect.left, rect.bottom - rect.top
    if width <= 0 or height <= 0:
        raise OSError(f"窗口尺寸异常: {width}x{height}")

    window_dc = user32.GetWindowDC(wintypes.HWND(hwnd))
    mem_dc = gdi32.CreateCompatibleDC(window_dc)
    bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
    gdi32.SelectObject(mem_dc, bitmap)
    try:
        if not user32.PrintWindow(wintypes.HWND(hwnd), mem_dc, PW_RENDERFULLCONTENT):
            raise OSError("PrintWindow 失败（窗口可能尚未完成绘制）")
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = width
        info.bmiHeader.biHeight = -height  # 负数 = 自上而下
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 0
        buffer = ctypes.create_string_buffer(width * height * 4)
        copied = gdi32.GetDIBits(
            mem_dc, bitmap, 0, height, buffer, ctypes.byref(info), DIB_RGB_COLORS
        )
        if copied == 0:
            raise OSError("GetDIBits 失败")
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(wintypes.HWND(hwnd), window_dc)
    return Image.frombuffer("RGB", (width, height), buffer, "raw", "BGRX", 0, 1)


def _parse_out(argv: list[str]) -> Path:
    """解析可选的 ``--out`` 输出路径（测试用它渲染到临时目录做逐像素比对）。"""
    if "--out" in argv:
        index = argv.index("--out")
        if index + 1 >= len(argv):
            raise SystemExit("--out 需要一个路径参数")
        return Path(argv[index + 1]).resolve()
    return OUT


def _park_cursor() -> Callable[[], None]:
    """把鼠标指针移到屏幕左上角并在返回的闭包里还原。

    为什么必须做（第五轮复核 C5 的同类问题）：ttkbootstrap 的按钮/滚动条会按
    **物理指针位置**渲染 hover 高亮。只要用户（或另一个进程）把鼠标停在界面上，
    同一次渲染就会与提交的截图差出成片像素——而"逐像素一致"是 README 的承诺，
    不能取决于指针恰好停在哪里。实测：指针停在"生成配置"按钮上时差异 32459 像素，
    两次渲染彼此一致，因此看起来像"界面改了"，实际只是 hover。
    """
    user32 = ctypes.windll.user32
    saved = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(saved)):
        return lambda: None
    user32.SetCursorPos(0, 0)

    def _restore() -> None:
        user32.SetCursorPos(saved.x, saved.y)

    return _restore


def main(argv: list[str] | None = None) -> int:
    out = _parse_out(list(sys.argv[1:] if argv is None else argv))
    # **先**把指针挪开再建窗：ttkbootstrap 只在指针进入时打 hover 高亮，但指针
    # 若本来就在（将来的）控件位置上，控件第一次绘制就已经是 hover 态，之后再
    # SetCursorPos 并不会自动清除（窗口没收到 <Leave>）。实测：先建窗再挪指针，
    # 仍有 32783 像素差异；先挪指针再建窗 → 0。
    restore_cursor = _park_cursor()
    try:
        return _render(out)
    finally:
        restore_cursor()


def _render(out: Path) -> int:
    gui_app._enable_dpi_awareness()
    root = gui_app._create_root()
    gui_app.NetConfigGenApp(root)
    # 用**产品默认几何**（`main()` 用的同一段逻辑），这样截图就是用户启动后
    # 实际看到的样子——否则截图会与产品默认外观不一致（对抗式复核 A5）。
    root.geometry(gui_app._default_geometry(root))
    root.update_idletasks()
    root.update()
    # 固定"窗口处于激活态"这一前提：焦点相关的绘制（输入框光标、焦点环、控件激活态）
    # 会让同一界面在**有其它窗口抢占焦点**时渲染出不同像素
    # （实测：在 pytest 里与 test_gui_app 的隐藏 Tk 根窗口共存时出现 ~0.8% 差异）。
    with contextlib.suppress(tk.TclError):
        root.lift()
        root.focus_force()
    try:
        for _ in range(5):  # 让 ttkbootstrap 的惰性绘制完成，避免抓到半张图
            root.update_idletasks()
            root.update()
        image = capture_window(root.winfo_id())
    finally:
        root.destroy()

    out.parent.mkdir(parents=True, exist_ok=True)
    image.save(out)
    try:
        shown = out.relative_to(REPO)
    except ValueError:  # 输出到仓库之外（例如测试的临时目录）
        shown = out
    print(f"已写出 {shown} ({image.width}x{image.height}, {os.path.getsize(out)} 字节)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
