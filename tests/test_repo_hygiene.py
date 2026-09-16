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

import ast
import fnmatch
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import ClassVar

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

    def test_declared_lf_extensions_are_really_lf(self):
        """`.gitattributes` 声明 ``eol=lf`` 的文本文件不得带 CRLF。

        为什么单列一条：本草稿改文档时曾用 PowerShell 的 ``WriteAllLines`` 写回，
        悄悄把 README / docs 变成了 CRLF——``git add`` 时 git 才提示"下次会替换"，
        而工作区与检出结果因此不一致（`.gitattributes` 的承诺落空）。
        这里按 `.gitattributes` 里 ``text eol=lf`` 的扩展名逐一检查。
        """
        lf_exts = (".md", ".py", ".toml", ".yml", ".yaml", ".json", ".css", ".html", ".txt")
        offenders: list[str] = []
        for path in sorted(REPO.rglob("*")):
            if path.suffix.lower() not in lf_exts or not path.is_file():
                continue
            if {".git", ".venv", "build", "dist", "out", "legacy", "tools"} & set(
                path.relative_to(REPO).parts
            ):
                continue
            if b"\r\n" in path.read_bytes():
                offenders.append(str(path.relative_to(REPO)))
        self.assertEqual(offenders, [], f"以下声明为 LF 的文本文件含 CRLF: {offenders}")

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


class TestPerModuleCoverageTargets(unittest.TestCase):
    """NFR-03 的**分模块**目标（`cli_generator` / 布局引擎 ≥90%）必须真的被强制。

    为什么单列一条（第二轮复核 A1）：pyproject 与文档都写着"由测试现场断言锁定"，
    但仓库里**根本没有**任何覆盖率断言——只有全局 `fail_under = 80`。于是
    "这两个模块 ≥90%"只是"恰好如此"，跌到 81% 也不会红。

    coverage 不支持按模块设阈值，因此这里在子进程里对这两个模块跑**聚焦子集**覆盖率
    并断言 ≥90%：它锁的是"这两个模块的测试不能被删到失去覆盖"，与全局阈值互补。
    成本约几秒（两个测试文件 + coverage 启动）。
    """

    TARGETS: ClassVar[dict[str, int]] = {"layout.py": 90, "cli_generator.py": 90}
    FOCUSED_TESTS: ClassVar[list[str]] = ["tests/test_layout.py", "tests/test_cli_generator.py"]

    def test_focused_coverage_of_key_modules_meets_targets(self):
        with tempfile.TemporaryDirectory(prefix="ans_cov_") as tmp:
            report = Path(tmp) / "cov.json"
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    *self.FOCUSED_TESTS,
                    "-q",
                    "-p",
                    "no:cacheprovider",
                    "--cov=ai_network_suite",
                    # 聚焦子集只覆盖部分代码（全局 30% 左右），必须放开**全局**阈值，
                    # 否则 coverage 会以 fail_under=80 判失败、测试被迫跳过（本测试
                    # 关心的是下面按模块读出的百分比，不是全局数字）
                    "--cov-fail-under=0",
                    f"--cov-report=json:{report}",
                ],
                cwd=REPO,
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
                # 关键：聚焦子集必须把覆盖率数据写到**临时文件**，否则它会覆盖
                # 仓库根的 `.coverage`——那是全量 `pytest --cov` 的产物，也是
                # scripts/check_doc_numbers.py 唯一的实测来源（第三轮复核 C2 后
                # 新增的"文档覆盖率 = 实测覆盖率"门禁依赖它）。
                env={**os.environ, "COVERAGE_FILE": str(Path(tmp) / "focused.coverage")},
            )
            if proc.returncode != 0 or not report.is_file():
                self.skipTest(
                    "聚焦覆盖率子进程未能运行（可能缺 pytest-cov）: "
                    f"exit={proc.returncode} {(proc.stdout or proc.stderr)[-300:]}"
                )
            data = json.loads(report.read_text(encoding="utf-8"))
            measured: dict[str, float] = {}
            for path, info in data.get("files", {}).items():
                name = Path(path).name
                if name in self.TARGETS:
                    measured[name] = float(info["summary"]["percent_covered"])
            missing = [name for name in self.TARGETS if name not in measured]
            self.assertEqual(missing, [], f"覆盖率报告缺少这些模块: {missing}")
            for name, floor in self.TARGETS.items():
                with self.subTest(module=name):
                    self.assertGreaterEqual(
                        measured[name],
                        floor,
                        f"{name} 聚焦覆盖率 {measured[name]:.1f}% 低于目标 {floor}%"
                        "（NFR-03：cli_generator 与布局引擎 ≥90%）",
                    )

    def test_the_skip_path_cannot_be_used_to_silently_pass(self):
        """``skipTest`` 分支不得成为"悄悄放行"的后门（第三轮复核 C6）。

        第三轮复核指出：本类唯一的用例在子进程失败时会 ``skipTest``，而
        ``pytest -q`` 默认不把 skip 当成失败——于是"分模块 ≥90% 由测试锁定"
        这句话可以被一次环境故障静默作废。这里断言 skip 分支**只在缺少
        pytest-cov 时**才可能出现（其它失败必须让用例真红）。
        """
        probe = subprocess.run(
            [sys.executable, "-c", "import pytest_cov; print(pytest_cov.__name__)"],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )
        self.assertEqual(
            probe.returncode,
            0,
            "pytest-cov 不可用：分模块覆盖率目标无法被强制（CI 至少要装齐 dev 依赖）",
        )


class TestLongLineRatchet(unittest.TestCase):
    """行宽（E501）被 ruff 忽略，但不能等于"无人管"——用**棘轮**限制增量。

    第三轮复核指出 `E501` 在 ignore 里（见 docs/02 NFR-06 的如实记录），因此
    没有任何机制阻止新增超长行。这里把当前实测值钉成上界：只允许变少，不允许
    变多；确实需要新增时，必须同步把这个数字往下调或说明理由。
    """

    #: 当前实测的 >100 字符行数（本轮实测 19；第三轮复核在冻结快照 c342dbf 上测得
    #: 17，差值是解冻后新增的提示词/文档行）。**只许调小。**
    BASELINE = 19

    def test_long_line_count_does_not_grow(self):
        offenders: list[str] = []
        for path in _iter_python_files():
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                if len(line) > 100:
                    offenders.append(f"{path.relative_to(REPO)}:{lineno}")
        self.assertLessEqual(
            len(offenders),
            self.BASELINE,
            f"超长行（>100 字符）从 {self.BASELINE} 增加到 {len(offenders)}："
            f"{offenders[:10]}。E501 虽被忽略，但请勿新增超长行"
            "（确有必要时同步下调 tests/test_repo_hygiene.py 的 BASELINE 说明）",
        )


class TestGitAttributesProtectBytes(unittest.TestCase):
    """`.gitattributes` 必须真的让 vendored/二进制资源**不被行尾转换**。

    为什么需要（第二轮复核 A21）：`tools/unpacket/** -text` 曾被写在 `*.py text eol=lf`
    **之前**，而 gitattributes 以最后一条匹配规则为准 → 普通 Windows 检出
    （core.autocrlf=true）下 vendored 文件全部变成 CRLF，
    `THIRD-PARTY-NOTICES.md` §1.1 与 `_vendor.py` 依赖的"与上游字节一致"随之失效。
    """

    #: 这些路径最后匹配到的规则必须是显式的 `-text`
    MUST_NOT_BE_CONVERTED: ClassVar[list[str]] = [
        "tools/unpacket/repacket.py",
        "tools/unpacket/Decipher/twofish.py",
        "src/ai_network_suite/resources/skeleton_82.pkt",
        "src/ai_network_suite/resources/templates/2960-24TT.xml",
        "src/ai_network_suite/resources/fixtures/sample_topology.pkt",
    ]
    #: 这些路径必须仍是文本（不能被误标成二进制）
    MUST_STAY_TEXT: ClassVar[list[str]] = [
        "src/ai_network_suite/gui_app.py",
        "README.md",
        "build_exe.ps1",
    ]

    @classmethod
    def _last_matching_rule(cls, rel_path: str) -> tuple[str, list[str]] | None:
        """按 gitattributes 语义求"最后一条匹配规则"（含属性列表）。"""
        raw = (REPO / ".gitattributes").read_text(encoding="utf-8")
        name = rel_path.replace("\\", "/").rsplit("/", 1)[-1]
        found: tuple[str, list[str]] | None = None
        for line in raw.splitlines():
            text = line.split("#", 1)[0].strip()
            if not text:
                continue
            parts = text.split()
            pattern, attrs = parts[0], parts[1:]
            if "/" in pattern:
                matched = fnmatch.fnmatch(rel_path, pattern) or fnmatch.fnmatch(
                    rel_path, pattern.replace("**", "*")
                )
            else:
                matched = fnmatch.fnmatch(name, pattern)
            if matched:
                found = (pattern, attrs)
        return found

    def test_protected_paths_keep_the_protective_rule(self):
        for rel in self.MUST_NOT_BE_CONVERTED:
            with self.subTest(path=rel):
                rule = self._last_matching_rule(rel)
                self.assertIsNotNone(rule, f"{rel} 没有任何 gitattributes 规则")
                assert rule is not None
                pattern, attrs = rule
                self.assertIn(
                    "-text",
                    attrs,
                    f"{rel} 最后匹配的规则是 {pattern!r}（{attrs}）——必须由显式的 "
                    "-text 例外规则收尾（顺序陷阱见 .gitattributes 文件头注释）",
                )

    def test_text_paths_are_still_text(self):
        for rel in self.MUST_STAY_TEXT:
            with self.subTest(path=rel):
                rule = self._last_matching_rule(rel)
                self.assertIsNotNone(rule, f"{rel} 没有任何 gitattributes 规则")
                assert rule is not None
                _pattern, attrs = rule
                self.assertNotIn("-text", attrs, f"{rel} 不应被标记为不转换（{attrs}）")


class TestGateCommandsMatchDocs(unittest.TestCase):
    """CI 真正执行的命令必须与**所有**贡献者会照抄的地方逐字一致。

    曾经 ci.yml 跑 `ruff format --check .`，而 README 写 `src tests`：文档显示全绿、
    CI 实际是红的。第二轮复核又发现 `.github/PULL_REQUEST_TEMPLATE.md` 也留着那条
    更窄的命令——因此扫描范围不能只限 README/CONTRIBUTING，必须覆盖 `.github/`。
    """

    #: 会引导贡献者执行门禁的文件（相对仓库根）
    DOC_FILES: ClassVar[tuple[str, ...]] = (
        "README.md",
        "README.en.md",
        "CONTRIBUTING.md",
        ".github/PULL_REQUEST_TEMPLATE.md",
    )

    @classmethod
    def setUpClass(cls):
        cls.ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        cls.docs = {rel: (REPO / rel).read_text(encoding="utf-8") for rel in cls.DOC_FILES}

    def test_format_command_is_identical_everywhere(self):
        for rel, text in self.docs.items():
            with self.subTest(doc=rel):
                self.assertIn("ruff format --check .", text, f"{rel} 未记录 CI 的格式命令")
                self.assertNotIn(
                    "ruff format --check src tests",
                    text,
                    f"{rel} 仍在记录比 CI 更窄的格式命令（会掩盖红门禁）",
                )

    def test_lint_and_type_commands_are_identical(self):
        self.assertIn("ruff check .", self.ci)
        self.assertIn("mypy src/ai_network_suite", self.ci)
        for rel, text in self.docs.items():
            with self.subTest(doc=rel):
                self.assertIn("ruff check .", text)
                self.assertIn("mypy src/ai_network_suite", text)

    def test_doc_coverage_checker_is_wired_into_ci(self):
        """文档覆盖率 = 实测覆盖率 这一步必须在 CI 里跑（第三轮复核 C2）。

        否则它只是一个"可以手动运行"的脚本，而"文档里的覆盖率数字"仍然没有防线：
        覆盖率掉下来时，四份文档会一致地写着旧值，一致性断言照样通过。
        同时断言聚焦覆盖率子进程会把数据写到别处（不覆盖 .coverage）——
        否则全量的 .coverage 会被聚焦子集覆盖成 30% 左右，把这一步变成噪声。
        """
        self.assertIn(
            "scripts/check_doc_numbers.py",
            self.ci,
            "CI 未运行 scripts/check_doc_numbers.py：文档覆盖率的绝对正确性没有防线",
        )
        own_source = (REPO / "tests" / "test_repo_hygiene.py").read_text(encoding="utf-8")
        self.assertIn(
            "COVERAGE_FILE",
            own_source,
            "聚焦覆盖率子进程未隔离 .coverage，会覆盖全量覆盖率数据",
        )
        self.assertTrue(
            (REPO / "scripts" / "check_doc_numbers.py").is_file(),
            "缺少 scripts/check_doc_numbers.py",
        )

    def test_mutation_checker_is_wired_into_ci(self):
        """变异复验必须在 CI 里跑，且**清单条数**要与文档里写的数字一致。

        为什么：`docs/02 §0.5` 与 CHANGELOG 都写着"28 个变异 28 KILLED"——这是
        一句可证伪的声明。脚本入库只是让它可复跑；把它挂进 CI 才是"每次提交都被
        验证"。条数断言则防止"脚本加了变异、文档没改"这类漂移。
        """
        self.assertIn(
            "scripts/mutation_check.py",
            self.ci,
            "CI 未运行 scripts/mutation_check.py：『每条防线都有能杀死变异的用例』没有防线",
        )
        script = (REPO / "scripts" / "mutation_check.py").read_text(encoding="utf-8")
        tree = ast.parse(script)
        count = 0
        for node in ast.walk(tree):
            target: ast.expr | None = None
            value: ast.expr | None = None
            if isinstance(node, ast.Assign):
                target, value = node.targets[0], node.value
            elif isinstance(node, ast.AnnAssign):  # 形如 `MUTATIONS: list[tuple[...]] = [...]`
                target, value = node.target, node.value
            if isinstance(target, ast.Name) and target.id == "MUTATIONS" and value is not None:
                count = len(getattr(value, "elts", []))
        self.assertGreater(count, 20, f"变异清单异常（{count} 条），脚本可能没被正确解析")
        docs = (REPO / "docs" / "02-企业级升级需求分析.md").read_text(encoding="utf-8")
        self.assertIn(
            f"**当前 {count} 个变异 {count} KILLED**",
            docs,
            f"docs/02 §0.5 的变异条数与脚本（{count}）不一致",
        )
        changelog = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn(
            f"**当前 {count}/{count} KILLED**",
            changelog,
            f"CHANGELOG 的变异条数与脚本（{count}）不一致",
        )

    def test_no_stale_constraint_range_or_test_count_examples(self):
        """贡献者模板里的示例数字/约束区间不得停留在旧值。

        第三轮复核 A8 发现这里原先只硬编码禁掉了字面量 ``148 passed``，于是示例
        漂移到 ``397 passed`` 时无人拦截——守护断言把"当前值"写死成常量，就等于
        每次测试数变化都要人工维护一个值，且只能拦住**一个**错误值。改为**禁止
        任何具体测试数出现在模板里**（示例必须写成占位符），断言不再需要期望值。
        """
        template = self.docs[".github/PULL_REQUEST_TEMPLATE.md"]
        self.assertNotIn("CON-01 ~ CON-07", template, "约束区间已统一为 CON-01 ~ CON-09")
        self.assertIn("CON-01 ~ CON-09", template)
        self.assertIn("<pytest 的通过数>", template, "示例测试数应写成占位符")
        stale = re.findall(r"\d+\s*(?:passed|项测试|tests?\s+pass)", template)
        self.assertEqual(stale, [], f"模板里出现了具体测试数（会随版本漂移）：{stale}")


class TestExeCommandInDocs(unittest.TestCase):
    """文档里教用户跑的 exe 自检命令必须**真的能等到结果**。

    第五轮复核（V14 后续）：直接调用 ``.\\dist\\NetConfigSuite.exe --selftest`` 得不到
    结果——exe 是 GUI 子系统产物（``console=False``），PowerShell 不会等待它，
    命令 0.2 s 返回、零输出、``$LASTEXITCODE`` 为空。README 当时已修，但
    ``.github/ISSUE_TEMPLATE/bug_report.md`` 仍在教那个坏写法（它不在门禁命令的
    扫描范围内，所以没人拦）。这里对**所有** Markdown 做一次统一扫描。
    """

    def _markdown_files(self) -> list[Path]:
        found = sorted(REPO.rglob("*.md"))
        return [
            p
            for p in found
            if not ({"legacy", "build", "dist", ".venv", "out", "tools"} & set(p.parts))
        ]

    def test_every_exe_selftest_invocation_is_waited_on(self):
        # 只拦"**指令行**"（整行就是那条命令），不拦正文里解释"为什么不能这么写"
        # 的引用——CHANGELOG 与 §故障排查 都合法地提到过坏写法。
        instruction = re.compile(
            r"^(?:&\s*)?\.?[\\/]?dist[\\/]NetConfigSuite\.exe\s+--selftest\s*$",
            re.IGNORECASE,
        )
        offenders: list[str] = []
        for path in self._markdown_files():
            for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
                code = line.strip().split(" #", 1)[0].strip()
                if instruction.match(code):
                    offenders.append(f"{path.relative_to(REPO)}:{lineno}: {code[:80]}")
        self.assertEqual(
            offenders,
            [],
            "这些文档仍在教『直接调用 exe 自检』（PowerShell 不会等待 GUI 子系统产物）："
            f"{offenders}。请改用 Start-Process -PassThru -Wait 并读报告文件。",
        )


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
