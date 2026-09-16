"""文档声明与代码事实的一致性测试。

为什么需要这个测试
------------------
本项目的升级过程中，最容易反复出问题的一类缺陷**不是代码 bug，而是文档说谎**：
测试数量、覆盖率、CI 矩阵、"自检包含布局检查"、"报告缺失会中止构建" 等声明
都曾与实际不符。人工核对只能保证"当时"正确，之后必然漂移。

因此把最能漂移的几类声明**变成机器可验证的断言**：

* 测试数量声明 == 实际 `test_` 方法数
* README 里的布局指标数字 == 现场用布局引擎实测出来的数字
* 文档中的相对链接与关键路径真实存在
* CI 操作系统矩阵的描述 == `ci.yml` 的实际配置
* 版本号三处一致（`__init__` / `pyproject` 动态源 / CHANGELOG 最新版本段）

这样"改代码忘了改文档"会在测试里直接暴露，而不是等到评审时被发现。
"""

from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path
from typing import ClassVar

import ai_network_suite
from ai_network_suite import layout

REPO = Path(__file__).resolve().parent.parent
TESTS = REPO / "tests"


def _count_test_methods() -> int:
    """统计 tests/ 下的 test_ 方法数（与 pytest 的收集数一致）。"""
    total = 0
    for path in sorted(TESTS.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith(
                "test_"
            ):
                total += 1
    return total


#: 覆盖率关键词行上允许出现、且**不随覆盖率变化**的百分比：
#: `fail_under = 80`（全局门禁阈值）与分模块 ≥90% 的目标。
STABLE_COVERAGE_PERCENTS = frozenset({"80", "90"})

#: 历史对照值的两种写法：`72% → 87%`（箭头式）与"整改前 72%"（叙述式）。
_HISTORY_ARROW = re.compile(r"\d+%\s*(?:→|->)")
_HISTORY_WORD = re.compile(
    r"(?:整改前|修复前|优化前|提升前|之前|此前|原为|previously|before)\s*[:：]?\s*\**\s*\d+%"
)

#: 覆盖率声明行的关键词。**必须大小写不敏感**——第三轮复核 A4 里真正漏网的那行
#: 是 `- [x] Coverage thresholds enforced in config (... currently 86% overall,`，
#: 首字母大写的 `Coverage` 让大小写敏感的关键词直接跳过了整行。
#: `overall` / `整体` 也一并纳入：漂移句 `currently 86% overall` 即使不写
#: coverage 二字，也应当被判为覆盖率声明。
_COVERAGE_LINE = re.compile(r"覆盖率|coverage|overall|整体", re.IGNORECASE)


def _drifting_coverage_percents(
    text: str,
    allowed: set[str] | frozenset[str],
) -> list[tuple[int, str]]:
    """返回覆盖率声明行上"会漂移"的百分比 `(行号, 值)`。

    判定规则（**负向**列举，而不是只匹配正确写法）：

    * 只看含 `覆盖率` / `coverage` / `overall` / `整体` 的行（**大小写不敏感**）；
    * 先剥离历史对照值——`72% → 87%` 与"整改前 72%"都不算当前声明；
    * 剩余百分比里，除 `allowed`（整体覆盖率本身 + 固定门禁值 `80`/`90`）以外，
      任何 **< 90** 的值都视为漂移：≥90 的百分比是分模块覆盖率目标/实测值，
      与"整体覆盖率"无关。

    第三轮复核 A4 的教训：原断言要求 `coverage` 紧邻数字，于是
    `currently 86% overall`（正确值 87% 同时存在）溜过了检查。这里把它变成
    可单独测试的纯函数，并有 `TestStaleNumberGuardsItself` 用例证明它真的会红。
    """
    offenders: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        if not _COVERAGE_LINE.search(line):
            continue
        scrubbed = _HISTORY_WORD.sub("→", _HISTORY_ARROW.sub("→", line))
        for value in re.findall(r"(\d+)%", scrubbed):
            if value in allowed:
                continue
            if int(value) < 90:
                offenders.append((lineno, value))
    return offenders


def _released_sections_with_current_count(text: str, current: int) -> list[str]:
    """返回"已发布版本条目里写进了当前测试总数"的版本号列表。

    已发布小节（`## [x.y.z]`）是**冻结历史**，`## [Unreleased]` 不属于此列。
    第三轮复核 A7：`[0.2.0]` 段的测试数被从 401 改成 402（当前值），而该版本
    实测只有 148——典型的"全局替换把历史条目一起改掉"。

    第八轮复核附带发现：`[0.2.x]` 里有一处 UI 尺寸 `486px`，当测试总数恰好走到
    486 时这条守卫会**假红**。因此把"后面紧跟 `px` 的数字"排除——像素值不是测试数。
    判据仍只看已发布小节，`[Unreleased]` 可以写当前总数（那条由别的用例钉）。
    """
    headings = list(re.finditer(r"^## \[(\d+\.\d+\.\d+)\]", text, re.MULTILINE))
    pattern = re.compile(rf"(?<!\d){current}(?!\d)(?!\s*px)")
    offenders: list[str] = []
    for index, match in enumerate(headings):
        end = headings[index + 1].start() if index + 1 < len(headings) else len(text)
        if pattern.search(text[match.start() : end]):
            offenders.append(match.group(1))
    return offenders


#: 标准三层场景（与 test_layout.MEDIUM_COMPANY 同构；此处自带一份避免跨模块耦合）
MEDIUM_COMPANY: dict = {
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
        {"src": "ISP1", "dst": "FW1"},
        {"src": "FW1", "dst": "CoreSW"},
        {"src": "CoreSW", "dst": "SW1"},
        {"src": "CoreSW", "dst": "SW1"},
        {"src": "CoreSW", "dst": "SW2"},
        {"src": "CoreSW", "dst": "SW2"},
        {"src": "CoreSW", "dst": "Server1"},
        {"src": "SW1", "dst": "PC1"},
        {"src": "SW1", "dst": "PC2"},
        {"src": "SW2", "dst": "PC3"},
        {"src": "SW2", "dst": "PC4"},
    ],
}


def _parent_centring_deviation(spec: dict, pos: dict) -> float:
    """各"有下挂设备"的父设备，其 x 与全部子设备 x 重心之差的最大值。"""
    names = [d["name"] for d in spec["devices"]]
    type_of = {d["name"]: d.get("type", "") for d in spec["devices"]}
    model_of = {d["name"]: d.get("model") for d in spec["devices"]}
    adj: dict[str, list[str]] = {n: [] for n in names}
    for link in spec["links"]:
        a, b = link["src"], link["dst"]
        if a in adj and b in adj and b not in adj[a]:
            adj[a].append(b)
            adj[b].append(a)
    tier = layout._assign_tiers(names, type_of, model_of, adj)
    worst = 0.0
    for name in names:
        kids = [m for m in adj[name] if tier.get(m, 0) > tier.get(name, 0)]
        if not kids:
            continue
        centroid = sum(pos[k][0] for k in kids) / len(kids)
        worst = max(worst, abs(pos[name][0] - centroid))
    return worst


class TestTestCountClaim(unittest.TestCase):
    """测试数量声明必须与实际一致（最容易漂移的一类声明）。"""

    def setUp(self):
        self.actual = _count_test_methods()
        self.assertTrue(self.actual > 0)

    def _assert_declares(self, path: Path, pattern: str) -> None:
        text = path.read_text(encoding="utf-8")
        found = re.findall(pattern, text)
        self.assertTrue(found, f"{path.name} 中没有找到测试数量声明（模式 {pattern!r}）")
        for value in found:
            self.assertEqual(
                int(value),
                self.actual,
                f"{path.name} 声明 {value} 项测试，实际 {self.actual} 项——请同步更新文档",
            )

    def test_readme_badge_matches(self):
        self._assert_declares(REPO / "README.md", r"tests-(\d+)-brightgreen")

    def test_readme_text_matches(self):
        self._assert_declares(REPO / "README.md", r"(\d+) 项测试通过")

    def test_readme_structure_matches(self):
        self._assert_declares(REPO / "README.md", r"# (\d+) 项测试")

    def test_files_doc_matches(self):
        self._assert_declares(REPO / "docs" / "FILES.md", r"(\d+) 项单元测试")

    def test_english_readme_matches(self):
        self._assert_declares(REPO / "README.en.md", r"tests-(\d+)-brightgreen")


class TestLayoutNumbersInReadme(unittest.TestCase):
    """README 里的布局指标必须等于现场实测值。

    这一条把项目最核心的卖点（"交叉 5 → 0"）变成可验证声明：
    若有人调整布局算法或间距导致数字变化，测试会立刻失败并要求同步文档。
    """

    @classmethod
    def setUpClass(cls):
        cls.grid = layout.compute_layout(MEDIUM_COMPANY, layout.LayoutOptions(strategy="grid"))
        cls.hier = layout.compute_layout(MEDIUM_COMPANY)
        cls.grid_m = layout.layout_metrics(MEDIUM_COMPANY, cls.grid)
        cls.hier_m = layout.layout_metrics(MEDIUM_COMPANY, cls.hier)
        cls.readme = (REPO / "README.md").read_text(encoding="utf-8")

    def test_crossings_claim(self):
        self.assertEqual(self.grid_m["crossings"], 5, "旧网格基线应为 5 处交叉")
        self.assertEqual(self.hier_m["crossings"], 0, "分层布局应为 0 处交叉")
        self.assertIn("| 直线连线交叉数 | **5** | **0** |", self.readme)

    def test_parent_centring_claim(self):
        grid_dev = _parent_centring_deviation(MEDIUM_COMPANY, self.grid)
        hier_dev = _parent_centring_deviation(MEDIUM_COMPANY, self.hier)
        # 分层布局的偏差只来自坐标取整（统一保留 1 位小数），量级 ≤0.05 px；
        # 视觉上即"严格居中"。旧网格同指标为 466.7 px。
        self.assertLess(hier_dev, 0.06, f"分层布局偏差应仅为取整误差，实测 {hier_dev}")
        self.assertAlmostEqual(grid_dev, 466.7, places=1)
        self.assertIn("| 父设备居中对齐偏差<sup>①</sup> | 466.7 px | **≤0.05 px** |", self.readme)

    def test_same_tier_spread_claim(self):
        self.assertAlmostEqual(self.grid_m["max_y_spread_in_tier"], 440.0, places=1)
        self.assertAlmostEqual(self.hier_m["max_y_spread_in_tier"], 0.0, places=6)
        self.assertIn("| 同层 y 极差<sup>②</sup> | 440 px | **0 px** |", self.readme)

    def test_default_spacing_claim(self):
        """README 文档的间距默认值必须等于 LayoutOptions 的默认值。"""
        opts = layout.LayoutOptions()
        self.assertIn(f"--h-spacing {int(opts.h_spacing)}", self.readme)
        self.assertIn(f"--v-spacing {int(opts.v_spacing)}", self.readme)


class TestDocumentedPathsExist(unittest.TestCase):
    """文档里以 ``code`` 形式引用的关键路径必须真实存在。"""

    CRITICAL_PATHS: ClassVar[list[str]] = [
        "README.md",
        "README.en.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CODE_OF_CONDUCT.md",
        "LICENSE",
        "NOTICE",
        "THIRD-PARTY-NOTICES.md",
        "pyproject.toml",
        "requirements.txt",
        "NetConfigSuite.spec",
        "build_exe.ps1",
        ".env.example",
        ".gitattributes",
        ".editorconfig",
        ".gitignore",
        ".github/workflows/ci.yml",
        ".github/PULL_REQUEST_TEMPLATE.md",
        ".github/ISSUE_TEMPLATE/bug_report.md",
        ".github/ISSUE_TEMPLATE/feature_request.md",
        "docs/ARCHITECTURE.md",
        "docs/FILES.md",
        "docs/01-完成度评估报告.md",
        "docs/02-企业级升级需求分析.md",
        "docs/images/gui-main.png",
        "docs/images/layout-comparison.png",
        "src/ai_network_suite/__init__.py",
        "src/ai_network_suite/paths.py",
        "src/ai_network_suite/layout.py",
        "src/ai_network_suite/roles.py",
        "src/ai_network_suite/pipeline.py",
        "src/ai_network_suite/logging_setup.py",
        "src/ai_network_suite/xml_safe.py",
        "src/ai_network_suite/pkt_crypto.py",
        "src/ai_network_suite/_vendor.py",
        "src/ai_network_suite/resources/skeleton_82.pkt",
        "src/ai_network_suite/resources/templates/3560-24PS.xml",
        "src/ai_network_suite/resources/fixtures/sample_topology.pkt",
        "tools/unpacket/LICENSE",
        "tools/unpacket/Decipher/twofish.py",
    ]

    def test_critical_paths_exist(self):
        missing = [p for p in self.CRITICAL_PATHS if not (REPO / p).exists()]
        self.assertEqual(missing, [], f"文档引用了不存在的路径: {missing}")

    def test_no_stale_data_dir_references_in_license_docs(self):
        """`data/` 目录已迁走：授权与第三方声明里不得再引用它。"""
        for name in ("NOTICE", "THIRD-PARTY-NOTICES.md"):
            text = (REPO / name).read_text(encoding="utf-8")
            self.assertNotIn("data/skeleton_82.pkt", text, f"{name} 仍引用旧路径")
            self.assertNotIn("data/templates", text, f"{name} 仍引用旧路径")


class TestMarkdownLinksResolve(unittest.TestCase):
    """所有相对 Markdown 链接都必须指向存在的文件。"""

    DOCS: ClassVar[list[str]] = [
        "README.md",
        "README.en.md",
        "CHANGELOG.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CODE_OF_CONDUCT.md",
        "THIRD-PARTY-NOTICES.md",
        "docs/ARCHITECTURE.md",
        "docs/FILES.md",
        "docs/01-完成度评估报告.md",
        "docs/02-企业级升级需求分析.md",
    ]
    LINK_RE = re.compile(r"\[[^\]]*\]\(([^)]+)\)")

    def test_relative_links_resolve(self):
        broken: list[str] = []
        for rel in self.DOCS:
            path = REPO / rel
            text = path.read_text(encoding="utf-8")
            for target in self.LINK_RE.findall(text):
                target = target.strip()
                if target.startswith(("http://", "https://", "mailto:", "#")):
                    continue
                pure = target.split("#", 1)[0]
                if not pure:
                    continue
                resolved = (path.parent / pure).resolve()
                if not resolved.exists():
                    broken.append(f"{rel} -> {target}")
        self.assertEqual(broken, [], f"存在失效链接: {broken}")

    #: GitHub 生成锚点的规则（够用的近似）：去掉 Markdown 标记与标点，空格换连字符
    _ANCHOR_STRIP_RE = re.compile(r"[^\w\s\-]", re.UNICODE)

    @classmethod
    def _github_anchor(cls, heading: str) -> str:
        text = heading.lstrip("#").strip()
        text = text.replace("`", "").replace("*", "").replace("<sup>", "").replace("</sup>", "")
        text = cls._ANCHOR_STRIP_RE.sub("", text)
        return text.strip().lower().replace(" ", "-")

    def test_in_document_anchors_resolve(self):
        """目录里的 `#锚点` 必须真的指向本文件中的某个标题。

        链接检查原先跳过了 `#` 目标，于是"目录指向一个不存在的章节"这类问题
        完全没有防线（英文 README 是逐节翻译的，最易出现锚点写错）。
        """
        broken: list[str] = []
        for rel in self.DOCS:
            path = REPO / rel
            text = path.read_text(encoding="utf-8")
            anchors = {
                self._github_anchor(line)
                for line in text.splitlines()
                if re.match(r"^#{1,6} ", line)
            }
            for target in self.LINK_RE.findall(text):
                target = target.strip()
                if not target.startswith("#") or target == "#":
                    continue
                anchor = target[1:].lower()
                if anchor not in anchors:
                    broken.append(f"{rel} -> {target}（本文件中无此标题）")
        self.assertEqual(broken, [], f"存在失效的文档内锚点: {broken}")

    def test_reference_style_links_are_defined(self):
        """引用式链接 `[x]` / `[x]: url` 必须成对出现。

        第二轮复核 A11：CHANGELOG 的 `[0.2.1]`、`[0.1.0]` 版本标题没有对应的链接
        定义（GitHub 上会渲染成字面文本），而行内链接检查抓不到这类问题。
        """
        broken: list[str] = []
        for rel in self.DOCS:
            text = (REPO / rel).read_text(encoding="utf-8")
            defined = {
                m.group(1).strip().lower()
                for m in re.finditer(r"^\[([^\]]+)\]:\s*\S+", text, re.MULTILINE)
            }
            used: set[str] = set()
            for line in text.splitlines():
                # 行内引用式链接 [text][ref] / 折叠式 [ref][]
                for m in re.finditer(r"\[([^\]\n]+)\]\[", line):
                    used.add(m.group(1).strip().lower())
                # 版本标题（## [0.2.1] …）——Keep a Changelog 依赖链接定义
                if re.match(r"^#{1,6}\s+\[[^\]]+\]", line):
                    m = re.match(r"^#{1,6}\s+\[([^\]]+)\]", line)
                    if m is not None:
                        used.add(m.group(1).strip().lower())
            missing = sorted(u for u in used if u and u not in defined)
            if missing:
                broken.append(f"{rel}: 缺少链接定义 {missing}")
        self.assertEqual(broken, [], f"引用式链接缺少定义: {broken}")


class TestCiMatrixClaim(unittest.TestCase):
    """文档对 CI 矩阵的描述必须与 ci.yml 一致。"""

    @classmethod
    def setUpClass(cls):
        cls.ci = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
        m = re.search(r"os:\s*\[([^\]]+)\]", cls.ci)
        cls.os_list = [x.strip() for x in m.group(1).split(",")] if m else []
        m2 = re.search(r"python-version:\s*\[([^\]]+)\]", cls.ci)
        cls.py_list = [x.strip() for x in m2.group(1).split(",")] if m2 else []

    def test_ci_os_count_is_two(self):
        self.assertEqual(len(self.os_list), 2, f"ci.yml 的实际 OS 列表: {self.os_list}")

    #: 出现这些词的行是在"记录曾经的错误/修复过程"，其中的旧说法属正常引用
    HISTORICAL_MARKERS: ClassVar[tuple[str, ...]] = (
        "曾",
        "此前",
        "原先",
        "改为",
        "修正",
        "统一为",
        "历史",
        "复核",
    )

    def test_docs_say_two_os(self):
        """文档不得**肯定地**把 CI 矩阵描述成 2 个以外的操作系统数。

        只扫描"肯定句"：修复记录里引用旧说法（"README 一处曾写 3 OS"）不应被判红，
        否则记录历史的文档会与"不得说谎"的测试互相打架。
        """
        patterns = (re.compile(r"CI（(\d+) OS"), re.compile(r"(\d+) 个操作系统"))
        for rel in (
            "README.md",
            "CHANGELOG.md",
            "CONTRIBUTING.md",
            "docs/02-企业级升级需求分析.md",
        ):
            text = (REPO / rel).read_text(encoding="utf-8")
            for lineno, line in enumerate(text.splitlines(), 1):
                if any(marker in line for marker in self.HISTORICAL_MARKERS):
                    continue
                for pattern in patterns:
                    hit = pattern.search(line)
                    if hit is not None:
                        self.assertEqual(
                            hit.group(1),
                            "2",
                            f"{rel}:{lineno} 把 CI 矩阵写成 {hit.group(0)!r}（实际为 2 个操作系统）",
                        )

    def test_docs_name_the_actual_runners(self):
        self.assertIn("ubuntu-latest", self.os_list)
        self.assertIn("windows-latest", self.os_list)
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        self.assertIn("ubuntu-latest", readme)
        self.assertIn("windows-latest", readme)

    def test_python_versions_documented(self):
        self.assertEqual(len(self.py_list), 3, f"ci.yml 的 Python 列表: {self.py_list}")
        readme = (REPO / "README.md").read_text(encoding="utf-8")
        for v in self.py_list:
            self.assertIn(v.strip('"'), readme, f"README 未提及 CI 覆盖的 Python {v}")


class TestSelfTestClaims(unittest.TestCase):
    """README 对 `--selftest` 的描述必须与它实际做的事一致。

    这条把「自检宣称检查 X」变成可验证断言：如果以后从自检里删掉某项，
    或 README 多写了一项，测试都会失败。同时也顺带把自检本身纳入回归保护。
    """

    @classmethod
    def setUpClass(cls):
        from ai_network_suite import gui_app

        cls.report, cls.ok = gui_app.run_selftest()
        cls.check_lines = [
            line
            for line in cls.report.splitlines()
            # 检查行形如 `name=PASS`；注意并非所有名字都以 _ok 结尾
            # （例如 config_roundtrip），因此按 `=<结果>` 判定而不是按名字后缀。
            # 末尾的汇总行 `RESULT=PASS (...)` 也是 name=PASS 形状，但它统计的是
            # 整体结论而非某一项检查，必须排除，否则被当成第 10 项检查。
            if re.match(r"^(?!RESULT=)\w+=(PASS|FAIL|SKIP)", line.strip())
        ]
        cls.readme = (REPO / "README.md").read_text(encoding="utf-8")

    def test_selftest_passes(self):
        self.assertTrue(self.ok, f"自检未通过:\n{self.report}")

    def test_declared_check_count_matches_actual(self):
        m = re.search(r"共 (\d+) 项检查", self.readme)
        self.assertIsNotNone(m, "README 未声明 --selftest 的检查项数")
        self.assertEqual(
            int(m.group(1)),
            len(self.check_lines),
            f"README 声明 {m.group(1)} 项自检，实际 {len(self.check_lines)} 项——请同步更新",
        )

    def test_declared_checks_really_exist(self):
        """README 点名的检查项都必须真实存在于自检输出中。"""
        for name in (
            "providers_ok",
            "deepseek_models_ok",
            "topo_gen_ok",
            "templates_ok",
            "server_3560_ok",
            "layout_ok",
            "offline_cli_ok",
            "topo_read_ok",
            "config_roundtrip",
        ):
            self.assertTrue(
                any(line.startswith(name) for line in self.check_lines),
                f"自检输出缺少 {name}（而 README 声称包含）",
            )

    def test_layout_check_is_real_not_decorative(self):
        """布局检查必须真的能失败：所有设备叠在一点时应被判定为重叠。"""
        from unittest import mock

        from ai_network_suite import gui_app, layout

        degenerate = {d["name"]: (100.0, 100.0) for d in MEDIUM_COMPANY["devices"]}
        with mock.patch.object(layout, "compute_layout", return_value=degenerate):
            report, ok = gui_app.run_selftest()
        self.assertFalse(ok, "布局退化时自检必须失败")
        self.assertIn("layout_ok=FAIL", report)


class TestChangelogHistoricalCounts(unittest.TestCase):
    """已发布版本的条目是**冻结历史**，不得写入"当前"测试总数。

    第三轮复核 A7：`[0.2.0]` 段的测试数被从 `401` 改成 `402`（当前值），而该
    版本实测只有 148——典型的"把全仓库的旧测试数全局换成新值，连历史条目一起改"。
    """

    @classmethod
    def setUpClass(cls):
        cls.text = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
        cls.current = _count_test_methods()

    def test_changelog_has_released_sections(self):
        released = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", self.text, re.MULTILINE)
        self.assertGreaterEqual(len(released), 4, f"CHANGELOG 已发布小节不足：{released}")

    def test_no_released_section_claims_the_current_test_count(self):
        offenders = _released_sections_with_current_count(self.text, self.current)
        self.assertEqual(
            offenders,
            [],
            f"这些已发布版本条目里出现了当前测试总数 {self.current}"
            f"（历史条目应写当时的实测值）：{offenders}",
        )

    def test_released_sections_only_mention_plausible_counts(self):
        """历史条目里的测试数必须是"该版本当时"的量级，而不是随手放大的当前值。"""
        headings = list(re.finditer(r"^## \[(\d+\.\d+\.\d+)\]", self.text, re.MULTILINE))
        for index, match in enumerate(headings):
            end = headings[index + 1].start() if index + 1 < len(headings) else len(self.text)
            body = self.text[match.start() : end]
            with self.subTest(version=match.group(1)):
                for count in (int(n) for n in re.findall(r"\*\*(\d+)\*\*\s*项", body)):
                    self.assertLess(
                        count,
                        self.current,
                        f"[{match.group(1)}] 声称 {count} 项测试，不小于当前总数 {self.current}"
                        "——已发布版本不可能包含当前才新增的用例",
                    )


class TestDefectRangeClaim(unittest.TestCase):
    """ "缺陷编号 F-01 ~ F-NN"这个区间必须等于 `docs/01` 里真实存在的最大编号。

    为什么需要（第五轮复核）：`docs/01` 实际只到 **F-50**（F-51 从未出现、F-52 只
    出现在那句声明本身里），而三处文档与 CHANGELOG 都写着"F-01 ~ F-52"，且没有任何
    断言拦它——典型的"区间声明漂移"。判据取"最大编号"而不是"条目数"，
    并要求区间内不跳号（否则 F-51 这种空洞会让区间名不副实）。
    """

    #: 只认"上游输入"式的声明（`缺陷编号 F-01 ~ F-NN`），并取**每个文件的第一次**出现。
    #: 表格里引用的历史值（例如"...F-01 ~ F-38"（docs/01 实有至 F-50）"）是刻意保留的
    #: 复核记录，不能被当作当前声明，否则断言会逼着我们把历史记录也改掉。
    DECLARATION = re.compile(r"缺陷编号\s*F-01\s*~\s*F-(\d+)")

    def _real_ids(self) -> list[int]:
        text = (REPO / "docs" / "01-完成度评估报告.md").read_text(encoding="utf-8")
        # 去掉声明行本身，避免它自证
        body = "\n".join(line for line in text.splitlines() if not self.DECLARATION.search(line))
        return sorted({int(n) for n in re.findall(r"F-(\d+)", body)})

    def test_declared_range_matches_the_largest_real_id(self):
        ids = self._real_ids()
        self.assertTrue(ids, "docs/01 里找不到任何缺陷编号")
        largest = ids[-1]
        checked = 0
        for rel in ("docs/01-完成度评估报告.md", "docs/02-企业级升级需求分析.md"):
            text = (REPO / rel).read_text(encoding="utf-8")
            found = self.DECLARATION.findall(text)
            self.assertTrue(found, f"{rel} 未声明缺陷编号区间")
            declared = int(found[0])
            with self.subTest(doc=rel, declared=declared):
                self.assertEqual(
                    declared,
                    largest,
                    f"{rel} 声明缺陷编号到 F-{declared}，而 docs/01 实际最大是 F-{largest}",
                )
            checked += 1
        self.assertEqual(checked, 2)

    def test_defect_ids_are_contiguous(self):
        ids = self._real_ids()
        missing = [n for n in range(1, ids[-1] + 1) if n not in ids]
        self.assertEqual(missing, [], f"缺陷编号不连续，缺 {missing}——区间声明会名不副实")


class TestVersionConsistency(unittest.TestCase):
    """版本号三处必须一致。"""

    def test_changelog_latest_matches_package_version(self):
        text = (REPO / "CHANGELOG.md").read_text(encoding="utf-8")
        versions = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", text, re.MULTILINE)
        self.assertTrue(versions, "CHANGELOG 中没有形如 '## [x.y.z]' 的版本段")
        self.assertEqual(
            versions[0],
            ai_network_suite.__version__,
            "CHANGELOG 最新版本与 ai_network_suite.__version__ 不一致",
        )

    def test_pyproject_uses_dynamic_version_from_package(self):
        text = (REPO / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('dynamic = ["version"]', text)
        self.assertIn('version = { attr = "ai_network_suite.__version__" }', text)


class TestEnglishReadmeParity(unittest.TestCase):
    """`README.en.md` 声称"与中文版信息等价"，这条把该声明变成可验证断言。

    标题是译文、没法逐字比较，因此比较三类**事实**：

    * 结构：两边的二/三级标题数量一一对应（少一节就说明漏译）；
    * 事实：版本号、测试数、覆盖率、门禁阈值、布局指标、CI 矩阵；
    * 命令：四条门禁命令与两个子模式参数必须逐字出现。

    中文版新增内容而忘记同步英文版时，这里会直接失败。
    """

    FACTS: ClassVar[tuple[str, ...]] = (
        "0.2.2",
        "fail_under = 80",
        "466.7 px",
        "≤0.05 px",
        "440 px",
        "**0 px**",
        "ubuntu-latest",
        "windows-latest",
        "3.10",
        "3.11",
        "3.12",
        "ruff check .",
        "ruff format --check .",
        "mypy src/ai_network_suite",
        "pytest --cov",
        "--offline",
        "--selftest",
        "--gui-smoke",
    )

    #: 覆盖率数字两边都要有，且**必须相等**（绝对值需要跑一次 coverage 才能核对，
    #: 因此这里锁"两文件互相一致"，防止只改一边）
    COVERAGE_ZH = re.compile(r"覆盖率\s*(\d+)%")
    COVERAGE_EN = re.compile(r"coverage\s*(\d+)%", re.IGNORECASE)

    #: **规范写法**：整体覆盖率的声明必须写成这两个形式，才能被稳定提取。
    #: 第三轮复核 A4 的教训是——原正则要求 `coverage` **紧邻**数字，于是
    #: `currently 86% overall` 这类语序逃过了断言（两版 README 一个 87% 一个 86%，
    #: 断言却通过）。因此先把"可被判定的写法"固定下来。
    OVERALL_ZH = re.compile(r"整体覆盖率\s*[:：]?\s*\**\s*(\d+)%")
    OVERALL_EN = re.compile(r"overall coverage\s*[:：]?\s*\**\s*(\d+)%", re.IGNORECASE)

    #: 声明"整体覆盖率"的**所有**文件（数字必须一致，不能只改一处）
    OVERALL_SOURCES: ClassVar[tuple[tuple[str, str], ...]] = (
        ("README.md", "zh"),
        ("README.en.md", "en"),
        ("docs/02-企业级升级需求分析.md", "zh"),
        ("pyproject.toml", "zh"),
    )

    #: 覆盖率关键词行上允许出现、且**不随覆盖率变化**的百分比：
    #: `fail_under = 80`（全局门禁阈值）与分模块 ≥90% 的目标。
    #: 其余任何落在 [60,90) 区间的值都是漂移（例如整体 87% 时又出现一个 86%）。
    STABLE_PERCENTS = STABLE_COVERAGE_PERCENTS

    @classmethod
    def setUpClass(cls):
        cls.zh = (REPO / "README.md").read_text(encoding="utf-8")
        cls.en = (REPO / "README.en.md").read_text(encoding="utf-8")
        # 测试数动态取值：避免"补测试 → 忘了改这里的期望值"造成二次维护
        cls.facts = (*cls.FACTS, str(_count_test_methods()))

    def test_section_counts_match(self):
        zh_sections = re.findall(r"^#{2,3} ", self.zh, re.MULTILINE)
        en_sections = re.findall(r"^#{2,3} ", self.en, re.MULTILINE)
        self.assertEqual(
            len(en_sections),
            len(zh_sections),
            "英文 README 的章节数与中文版不一致（疑似漏译整节）",
        )

    def test_table_of_contents_lists_every_section(self):
        """两版 README 的目录条目数必须一致，且覆盖所有二级标题。

        第五轮复核：中文版目录漏了 ``## 致谢``（英文版有对应条目），属于"两版信息
        不等价"的具体形态——章节数一致掩盖了目录的漏项。这里按二级标题逐条核对。
        """
        for name, text in (("README.md", self.zh), ("README.en.md", self.en)):
            headings = re.findall(r"^## (.+)$", text, re.MULTILINE)
            # 目录本身也有一个 `## 目录` / `## Table of contents` 标题，不计入条目
            toc_heading = re.findall(r"^## (?:目录|Table of contents)$", text, re.MULTILINE)
            toc_entries = re.findall(r"^- \[(.+?)\]\(#", text, re.MULTILINE)
            with self.subTest(doc=name):
                self.assertEqual(
                    len(toc_entries),
                    len(headings) - len(toc_heading),
                    f"{name} 的目录条目数（{len(toc_entries)}）与二级标题数"
                    f"（{len(headings) - len(toc_heading)}，不含目录自身）不一致："
                    f"标题={headings}",
                )
        zh_toc = re.findall(r"^- \[(.+?)\]\(#", self.zh, re.MULTILINE)
        en_toc = re.findall(r"^- \[(.+?)\]\(#", self.en, re.MULTILINE)
        self.assertEqual(len(zh_toc), len(en_toc), f"两版目录条目数不一致：{zh_toc} vs {en_toc}")

    def test_coverage_number_is_consistent_across_languages(self):
        zh = self.COVERAGE_ZH.findall(self.zh)
        en = self.COVERAGE_EN.findall(self.en)
        self.assertTrue(zh, "中文 README 未声明覆盖率")
        self.assertTrue(en, "英文 README 未声明覆盖率")
        self.assertEqual(
            set(zh),
            set(en),
            f"两版 README 的覆盖率声明不一致：中文 {sorted(set(zh))} vs 英文 {sorted(set(en))}",
        )

    def test_overall_coverage_is_one_number_everywhere(self):
        """整体覆盖率在**四份文档**里必须是同一个数，且每份内部不得自相矛盾。"""
        declared: dict[str, set[str]] = {}
        for rel, lang in self.OVERALL_SOURCES:
            text = (REPO / rel).read_text(encoding="utf-8")
            pattern = self.OVERALL_ZH if lang == "zh" else self.OVERALL_EN
            found = set(pattern.findall(text))
            with self.subTest(doc=rel):
                self.assertTrue(
                    found,
                    f"{rel} 未用规范写法声明整体覆盖率"
                    "（中文须写 `整体覆盖率 NN%`，英文须写 `overall coverage NN%`）",
                )
                self.assertEqual(
                    len(found),
                    1,
                    f"{rel} 内部对整体覆盖率给出了多个值：{sorted(found)}（存在漏改的一处）",
                )
            declared[rel] = found
        values = {rel: next(iter(v)) for rel, v in declared.items()}
        self.assertEqual(
            len(set(values.values())),
            1,
            f"整体覆盖率声明不一致：{values}",
        )

    def test_no_drifting_coverage_percent_on_claim_lines(self):
        """**负向**漂移扫描：覆盖率关键词行上的低值百分比只能来自固定门禁值。

        只匹配"正确写法"的断言拦不住漏改——第三轮复核里 `currently 86% overall`
        与正确值 87% 并存却全绿。这里反过来列举所有可能漂移的写法。
        """
        overall = self.OVERALL_ZH.findall(self.zh) + self.OVERALL_EN.findall(self.en)
        allowed = set(overall) | self.STABLE_PERCENTS
        for name, text in (("README.md", self.zh), ("README.en.md", self.en)):
            with self.subTest(doc=name):
                self.assertEqual(
                    _drifting_coverage_percents(text, allowed),
                    [],
                    f"{name} 的覆盖率行里出现了会漂移的百分比（允许值：整体覆盖率与"
                    f" {sorted(self.STABLE_PERCENTS)}）",
                )

    def test_every_fact_appears_in_both(self):
        missing_zh = [f for f in self.facts if f not in self.zh]
        missing_en = [f for f in self.facts if f not in self.en]
        self.assertEqual(missing_zh, [], f"中文 README 缺少这些事实: {missing_zh}")
        self.assertEqual(missing_en, [], f"英文 README 缺少这些事实（信息不等价）: {missing_en}")


class TestStaleNumberGuardsItself(unittest.TestCase):
    """证明上述"负向漂移扫描"**真的会红**，而不是又一次形同虚设。

    第三轮复核的原始教训就是：断言写好了、也"通过"了，但它匹配不到真正漂移的
    那句话。因此这里用**真实发生过的**漏改文本做反向用例。
    """

    ALLOWED = frozenset({"87", "80", "90"})

    def test_catches_the_actual_a4_drift(self):
        """第三轮复核 A4 原文：正确 87% 与漏改的 `currently 86% overall` 并存。"""
        leaked = (
            "**Current status**: 412 tests pass · overall coverage 87% (gate: 80%)\n"
            "- [x] Coverage thresholds enforced in config (`fail_under = 80`; "
            "currently 86% overall,\n"
            "      `cli_generator` 100%, layout engine 99%)\n"
        )
        self.assertEqual(
            _drifting_coverage_percents(leaked, self.ALLOWED),
            [(2, "86")],
            "断言必须能抓到 `currently 86% overall` 这种语序（原正则正是此处漏网）",
        )

    def test_accepts_the_fixed_wording(self):
        fixed = (
            "**Current status**: 412 tests pass · overall coverage 87% (gate: 80%)\n"
            "- [x] Coverage thresholds enforced in config (`fail_under = 80`; "
            "currently overall coverage 87%,\n"
            "      `cli_generator` 100%, layout engine 99%); >=90% targets locked\n"
        )
        self.assertEqual(_drifting_coverage_percents(fixed, self.ALLOWED), [])

    def test_ignores_historical_values(self):
        """`72% → 87%` 的箭头左侧、以及"整改前 72%"这类措辞都不是当前声明。"""
        historical = "整体覆盖率 87%（整改前 72%）\n覆盖率：72% → 87%\n"
        self.assertEqual(_drifting_coverage_percents(historical, self.ALLOWED), [])

    def test_ignores_module_level_percentages(self):
        """>=90% 的分模块数值与本规则无关（不参与整体覆盖率漂移判定）。"""
        module = "coverage 87%; `cli_generator` 100%, layout engine 99%, 目标 ≥90%\n"
        self.assertEqual(_drifting_coverage_percents(module, self.ALLOWED), [])

    def test_ignores_lines_without_coverage_keyword(self):
        unrelated = "速度提升 86% · 体积缩小 72%\n"
        self.assertEqual(_drifting_coverage_percents(unrelated, self.ALLOWED), [])

    def test_changelog_guard_catches_the_actual_a7_drift(self):
        """第三轮复核 A7 原文：`[0.2.0]` 段被写成当前测试总数。"""
        text = (
            "# Changelog\n\n## [Unreleased]\n\n- 412 项测试\n\n"
            "## [0.2.0] — 2026-09-15\n\n- **测试**：89 → **412** 项\n"
        )
        self.assertEqual(_released_sections_with_current_count(text, 412), ["0.2.0"])

    def test_changelog_guard_allows_current_count_in_unreleased(self):
        text = (
            "## [Unreleased]\n\n- **测试**：**412** 项\n\n"
            "## [0.2.0]\n\n- **测试**：89 → **148** 项\n"
        )
        self.assertEqual(_released_sections_with_current_count(text, 412), [])

    def test_changelog_guard_does_not_match_inside_longer_numbers(self):
        text = "## [0.2.0]\n\n- 共 1402 个断言 / 4120 字节\n"
        self.assertEqual(_released_sections_with_current_count(text, 412), [])

    def test_changelog_guard_ignores_pixel_values(self):
        """像素尺寸不是测试数（第八轮附带的假红：`[0.2.x]` 里有 `486px`）。

        测试总数每轮都在涨，涨到 486 那天这条守卫会对着 UI 尺寸报红；把
        "紧跟 `px`" 的数字排除，判据仍然只看已发布小节里的**实际计数**。
        """
        text = "## [0.2.2]\n\n- 输入列恢复到 412px；另加 412 项断言\n"
        self.assertEqual(_released_sections_with_current_count(text, 412), ["0.2.2"])
        text_only_px = "## [0.2.2]\n\n- 输入列恢复到 412px\n"
        self.assertEqual(_released_sections_with_current_count(text_only_px, 412), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
