"""核对"文档里写的整体覆盖率"与**实测值**是否一致（发布门禁的第 5 步）。

为什么需要它
------------
`tests/test_docs_claims.py::TestEnglishReadmeParity::test_overall_coverage_is_one_number_everywhere`
只能保证"四份文档互相一致"——如果有人删了测试、覆盖率从 88% 掉到 82%，四份文档
仍然会一致地写着 88%（第三轮复核把这类"声明没有防线"列为 C2 类缺陷）。

覆盖率数字必须与**实测**比较，而实测只有在跑完 `pytest --cov` 之后才有。因此这一步
放在覆盖率收集**之后**、作为独立脚本执行（CI 里紧跟 `pytest --cov`，本地门禁同序）：

    .\\.venv\\Scripts\\python -m pytest --cov
    .\\.venv\\Scripts\\python scripts/check_doc_numbers.py

判据：四份文档（README.md / README.en.md / docs/02 / pyproject.toml）声明的整体覆盖率
必须都等于 `.coverage` 里的四舍五入值。不一致时打印"文档写了什么、实测是多少"并非零退出。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

#: 声明"整体覆盖率"的规范写法（与 tests/test_docs_claims.py 保持一致）
ZH = re.compile(r"整体覆盖率\s*[:：]?\s*\**\s*(\d+)%")
EN = re.compile(r"overall coverage\s*[:：]?\s*\**\s*(\d+)%", re.IGNORECASE)

SOURCES: tuple[tuple[str, str], ...] = (
    ("README.md", "zh"),
    ("README.en.md", "en"),
    ("docs/02-企业级升级需求分析.md", "zh"),
    ("pyproject.toml", "zh"),
)


def documented_values() -> dict[str, set[int]]:
    """各文档声明的整体覆盖率（百分数整数）。"""
    found: dict[str, set[int]] = {}
    for rel, lang in SOURCES:
        text = (REPO / rel).read_text(encoding="utf-8")
        pattern = ZH if lang == "zh" else EN
        found[rel] = {int(v) for v in pattern.findall(text)}
    return found


def measured_percent() -> float:
    """从 `.coverage` 读实测整体覆盖率（百分数，保留小数）。"""
    import io

    import coverage  # 延迟导入：缺 coverage 时给出可读提示

    data_file = REPO / ".coverage"
    if not data_file.is_file():
        raise SystemExit(
            "未找到 .coverage：请先运行 `pytest --cov` 再执行本脚本"
            "（它是覆盖率门禁的第 5 步，必须在收集之后）。"
        )
    cov = coverage.Coverage(data_file=str(data_file), config_file=str(REPO / "pyproject.toml"))
    cov.load()
    buf = io.StringIO()
    percent = cov.report(file=buf, show_missing=False)
    total_line = next(
        (ln for ln in reversed(buf.getvalue().splitlines()) if ln.strip().startswith("TOTAL")),
        "",
    )
    return float(percent), total_line


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        measured, total_line = measured_percent()
    except SystemExit as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        return 1
    expected = round(measured)

    declared = documented_values()
    problems: list[str] = []
    for rel, values in declared.items():
        if not values:
            problems.append(f"{rel}: 未用规范写法声明整体覆盖率")
            continue
        if len(values) > 1:
            problems.append(f"{rel}: 内部给了多个值 {sorted(values)}（存在漏改的一处）")
        for value in sorted(values):
            if value != expected:
                problems.append(f"{rel}: 文档写 {value}%，实测 {measured:.2f}%（应为 {expected}%）")

    if problems:
        print("[失败] 文档的覆盖率声明与实测不一致：", file=sys.stderr)
        for line in problems:
            print(f"  - {line}", file=sys.stderr)
        if total_line:
            print(f"  实测明细：{total_line.strip()}", file=sys.stderr)
        print(
            "请同步更新 README.md / README.en.md / docs/02-企业级升级需求分析.md / "
            "pyproject.toml 里的整体覆盖率数字（规范写法：`整体覆盖率 NN%` / `overall coverage NN%`）。",
            file=sys.stderr,
        )
        return 1

    print(f"[通过] 文档声明的整体覆盖率 {expected}% 与实测 {measured:.2f}% 一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
