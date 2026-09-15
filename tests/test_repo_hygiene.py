"""仓库工程卫生的机器校验：把"曾经只能靠人工发现"的门禁/卫生问题钉成断言。

背景（对抗式复核 A-1/A-2/A-5/C/D-1）
------------------------------------
这一轮复核发现的缺陷有一个共同点：**它们都不是业务逻辑 bug，而是"仓库自身
的状态与声明不一致"**，且全部只能靠人工/外部审查发现：

* 根启动脚本 `gui_app.py` 是唯一带 UTF-8 BOM 的受控文件 → CI 的
  `ruff format --check .` 红，而 README 写的却是更窄的 `src tests`（看起来全绿）；
* 仓库里**没有** `fail_under`，"覆盖率门禁"名不副实；
* `ttkbootstrap` 的约束没有上界，而代码用的主题名在该依赖 3.0 会被删除；
* `build_exe.ps1` 用无超时的 `Start-Process -Wait` 等待产物，产物一旦弹模态框
  就永久挂死。

这些都不该再依赖"下次审查时记得看"。
"""

from __future__ import annotations

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: 与 ruff 的 extend-exclude 保持一致的扫描范围（.venv/历史快照/产物不参与）
_SKIP_DIRS = {
    ".git",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "build",
    "dist",
    "docs",
    "legacy",
    "out",
    "tools",
}


def _iter_python_files() -> list[Path]:
    """项目自身的一方 Python 文件（不含 vendored / 产物 / 历史快照）。"""
    found: list[Path] = []
    for path in REPO.rglob("*.py"):
        if _SKIP_DIRS & set(path.relative_to(REPO).parts):
            continue
        found.append(path)
    return sorted(found)


class TestFileEncodingHygiene(unittest.TestCase):
    """受控文本文件不得带 BOM，Python 文件必须是 LF。"""

    def test_no_bom_in_python_files(self):
        """BOM 会让 ruff 的格式化器输出与源文件不一致（并曾导致它 panic）。

        `.gitattributes` 已声明 `*.py text eol=lf`，但那只约束 git；如果某个工具
        （例如 PowerShell 5.1 的 `Out-File -Encoding utf8`）写出带 BOM 的文件，
        CI 的 `ruff format --check .` 就会红。这里直接对**工作区字节**设防。
        """
        offenders = [
            str(path.relative_to(REPO))
            for path in _iter_python_files()
            if path.read_bytes().startswith(b"\xef\xbb\xbf")
        ]
        self.assertEqual(offenders, [], f"以下文件带 UTF-8 BOM，请改为无 BOM: {offenders}")

    def test_python_files_use_lf(self):
        offenders = [
            str(path.relative_to(REPO))
            for path in _iter_python_files()
            if b"\r\n" in path.read_bytes()
        ]
        self.assertEqual(offenders, [], f"以下文件含 CRLF，请统一为 LF: {offenders}")

    def test_root_launchers_are_thin(self):
        """根启动脚本必须是薄壳（ADR-02）：不含业务逻辑，只转发到包内实现。"""
        for name in ("gui_app.py", "main.py"):
            text = (REPO / name).read_text(encoding="utf-8")
            self.assertIn("from ai_network_suite", text, f"{name} 未转发到包内实现")
            self.assertLess(len(text.splitlines()), 40, f"{name} 已不再是薄启动脚本")


class TestCoverageGateIsReal(unittest.TestCase):
    """覆盖率阈值必须真的写在配置里，否则"覆盖率门禁"不是门禁。"""

    def test_fail_under_is_configured(self):
        text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        hit = re.search(r"^\s*fail_under\s*=\s*(\d+)\s*$", text, re.MULTILINE)
        self.assertIsNotNone(hit, "pyproject.toml 未配置 [tool.coverage.report] fail_under")
        if hit is not None:
            self.assertGreaterEqual(int(hit.group(1)), 80, "覆盖率阈值低于 NFR-03 的 80% 目标")


class TestGateCommandsMatchDocs(unittest.TestCase):
    """CI 真正执行的命令必须与 README/CONTRIBUTING 里写的逐字一致。

    曾经 ci.yml 跑 `ruff format --check .`，而文档写 `src tests`：文档显示全绿、
    CI 实际是红的。这类"文档与门禁脱钩"必须由测试拦住。
    """

    @classmethod
    def setUpClass(cls):
        cls.ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        cls.readme = (REPO / "README.md").read_text(encoding="utf-8")
        cls.contributing = (REPO / "CONTRIBUTING.md").read_text(encoding="utf-8")

    def test_format_command_is_identical(self):
        for label, text in (("README.md", self.readme), ("CONTRIBUTING.md", self.contributing)):
            with self.subTest(doc=label):
                self.assertIn("ruff format --check .", text, f"{label} 未记录 CI 的格式命令")
                self.assertNotIn(
                    "ruff format --check src tests",
                    text,
                    f"{label} 仍在记录比 CI 更窄的格式命令（会掩盖红门禁）",
                )

    def test_lint_and_type_commands_are_identical(self):
        self.assertIn("ruff check .", self.ci)
        self.assertIn("ruff check .", self.readme)
        self.assertIn("mypy src/ai_network_suite", self.ci)
        self.assertIn("mypy src/ai_network_suite", self.readme)


class TestDependencyBounds(unittest.TestCase):
    """主题名依赖的第三方库必须有上界，避免上游删名后界面直接起不来。"""

    def test_ttkbootstrap_has_upper_bound(self):
        text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        hit = re.search(r'"(ttkbootstrap[^"]*)"', text)
        self.assertIsNotNone(hit, "pyproject.toml 未声明 ttkbootstrap 依赖")
        if hit is not None:
            self.assertRegex(
                hit.group(1),
                r"<3",
                f"ttkbootstrap 约束缺少 <3 上界（3.0 会移除 darkly 等旧主题名）: {hit.group(1)}",
            )


class TestBuildScriptCannotHang(unittest.TestCase):
    """打包脚本等待产物时必须带超时（产物弹模态框会永久挂住构建）。"""

    @classmethod
    def setUpClass(cls):
        cls.script = (REPO / "build_exe.ps1").read_text(encoding="utf-8")

    def test_no_unbounded_wait(self):
        self.assertNotIn(
            "-PassThru -Wait",
            self.script,
            "build_exe.ps1 使用了无超时的 -Wait：产物挂死时构建会永久等待",
        )

    def test_wait_has_explicit_timeout(self):
        self.assertIn("WaitForExit(", self.script)
        self.assertIn("$TimeoutSec", self.script)
        self.assertIn("Kill()", self.script, "超时后必须强制结束产物进程")


if __name__ == "__main__":
    unittest.main(verbosity=2)
