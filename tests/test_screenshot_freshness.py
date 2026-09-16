"""提交的界面截图必须与**当前界面**一致（防止"文档里的截图悄悄过期"）。

为什么需要这条测试
------------------
README 把 `docs/images/gui-main.png` 当作"当前界面的样子"展示给读者。
界面一改而截图不换，README 就在说谎——而这类过期**只看代码是发现不了的**，
必须真的把界面渲染出来逐像素比。

做法：用 `scripts/screenshot_gui.py`（产品自己的入口建窗 + Win32 `PrintWindow`
只抓本窗口）在**子进程**里渲染到临时目录（子进程可避免与别的 GUI 测试共用 Tk
解释器时的抖动），再与仓库里的截图逐像素比较。

无图形环境、缺 Pillow 或缺 Windows 抓图 API 时整体跳过——这条**不是**功能门禁，
而是"文档不得过期"的守门人，因此允许在 CI 里跳过。
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COMMITTED = REPO / "docs" / "images" / "gui-main.png"
SCRIPT = REPO / "scripts" / "screenshot_gui.py"

#: 比对时排除的最右侧像素宽度（输出区滚动条：hover 高亮依赖物理指针位置）
SCROLLBAR_STRIP_PX = 30

try:
    from PIL import Image, ImageChops
except ImportError:  # pragma: no cover - 取决于环境（Pillow 属 dev 依赖）
    Image = None  # type: ignore[assignment]
    ImageChops = None  # type: ignore[assignment]


class TestScreenshotMatchesCurrentUi(unittest.TestCase):
    def test_committed_screenshot_exists_and_is_sane(self):
        self.assertTrue(COMMITTED.is_file(), f"缺少界面截图: {COMMITTED}")
        self.assertGreater(COMMITTED.stat().st_size, 10_000, "截图文件过小，疑似占位图")

    @unittest.skipIf(Image is None, "未安装 Pillow（dev 依赖），跳过截图比对")
    @unittest.skipIf(sys.platform != "win32", "截图抓取依赖 Win32 PrintWindow，非 Windows 跳过")
    def test_committed_screenshot_is_pixel_identical_to_current_ui(self):
        with tempfile.TemporaryDirectory(prefix="ans_shot_") as tmp:
            rendered = Path(tmp) / "gui-now.png"
            proc = subprocess.run(
                [sys.executable, str(SCRIPT), "--out", str(rendered)],
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            if proc.returncode != 0 or not rendered.is_file():
                self.skipTest(
                    "无法渲染界面（多为无图形环境）: "
                    f"exit={proc.returncode} {(proc.stderr or proc.stdout).strip()[:300]}"
                )

            assert Image is not None and ImageChops is not None  # 上面已按 None 跳过
            committed = Image.open(COMMITTED).convert("RGB")
            current = Image.open(rendered).convert("RGB")
            self.assertEqual(
                committed.size,
                current.size,
                "截图尺寸与当前界面不一致 —— 请运行 python scripts/screenshot_gui.py 更新截图",
            )
            # 右侧 30px 一律排除：那是输出区的滚动条，其 hover 高亮取决于**物理指针**
            # 是否停在该区域，属于渲染非确定性（实测会让同一界面出现 ~0.1% 的像素差异）。
            # 其余区域仍要求逐像素一致，因此"界面改动而忘记更新截图"依然会被抓到。
            strip = committed.size[0] - SCROLLBAR_STRIP_PX
            diff = ImageChops.difference(
                committed.crop((0, 0, strip, committed.size[1])),
                current.crop((0, 0, strip, current.size[1])),
            ).convert("L")
            changed = sum(diff.histogram()[8:])  # 忽略极轻微的抗锯齿差异
            self.assertEqual(
                changed,
                0,
                f"截图与当前界面有 {changed} 个像素不同 —— 界面已改动，"
                "请运行 python scripts/screenshot_gui.py 重新生成截图",
            )


class TestLayoutComparisonIsReproducible(unittest.TestCase):
    """`docs/images/layout-comparison.png` 必须能由脚本重新生成出**逐像素相同**的图。

    README 声称该图"由 `layout` 引擎产出的真实坐标渲染、因此可复现"，但第二轮
    对抗式复核（B4）发现仓库里**没有任何脚本**能复现它——声明无法被复核。
    现在生成脚本已入库（`scripts/make_layout_comparison.py`），并在此比对像素。

    字体是渲染结果的一部分：只有加载到中日韩字体时才会与提交的图一致，
    因此拿不到字体时跳过（图像本身仍会生成，只是标签退回英文）。
    """

    COMMITTED = REPO / "docs" / "images" / "layout-comparison.png"
    SCRIPT = REPO / "scripts" / "make_layout_comparison.py"

    def test_committed_figure_exists(self):
        self.assertTrue(self.COMMITTED.is_file(), f"缺少布局对比图: {self.COMMITTED}")
        self.assertGreater(self.COMMITTED.stat().st_size, 5_000, "对比图过小，疑似占位图")

    @unittest.skipIf(Image is None, "未安装 Pillow（dev 依赖），跳过图像比对")
    def test_committed_figure_matches_generator(self):
        with tempfile.TemporaryDirectory(prefix="ans_layout_fig_") as tmp:
            rendered = Path(tmp) / "layout-now.png"
            proc = subprocess.run(
                [sys.executable, str(self.SCRIPT), "--out", str(rendered)],
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
            if proc.returncode != 0 or not rendered.is_file():
                self.skipTest(f"生成脚本未能运行: exit={proc.returncode} {proc.stderr[-200:]}")
            if "字体=CJK" not in proc.stdout:
                self.skipTest("本机没有中日韩字体，渲染结果会与提交的图不同（标签退回英文）")

            assert Image is not None and ImageChops is not None
            committed = Image.open(self.COMMITTED).convert("RGB")
            current = Image.open(rendered).convert("RGB")
            self.assertEqual(
                committed.size,
                current.size,
                "布局对比图尺寸与生成结果不一致 —— 请运行 python scripts/make_layout_comparison.py",
            )
            diff = ImageChops.difference(committed, current).convert("L")
            changed = sum(diff.histogram()[8:])
            self.assertEqual(
                changed,
                0,
                f"布局对比图与生成结果有 {changed} 个像素不同 —— 请重新运行 "
                "python scripts/make_layout_comparison.py",
            )


if __name__ == "__main__":
    unittest.main(verbosity=2)
