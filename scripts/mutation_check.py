"""定向变异复验：把"删掉这行代码，测试照样全绿"这件事变成可复跑的检查。

背景：独立审查者对提交 `c342dbf` 做了 30 个单行变异，其中 **12 个存活**
（SURVIVED）——即"该防线没有测试保护"。项目方随后为每一条补了针对性用例，
本脚本在**临时副本**上重放这些变异，断言现在全部被杀死。

用法（默认对当前仓库工作树取副本，可指定任意目录）：
    .\\.venv\\Scripts\\python.exe scripts/mutation_check.py [被变异目录]
    .\\.venv\\Scripts\\python.exe scripts/mutation_check.py out\\frozen_r5

退出码：全部被杀死 → 0；出现存活变异或 HARNESS-ERROR → 1。

约定（两条都很重要）：

* 副本放在临时目录里跑，**不碰**被变异目录本身（否则会留下 `__pycache__`）；
* 写回一律 UTF-8（无 BOM）+ LF：仓库自己有"LF 卫生"测试，用 CRLF 写回会让
  每个变异都被它无条件杀掉——那是**假杀**，会掩盖真实的覆盖缺口。
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SNAPSHOT = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else REPO
#: 用**当前解释器**跑副本里的测试（venv 或 CI 的 python 都对）
PY = sys.executable

#: 复制副本时跳过的东西：既省时间，也避免把产物/缓存带进去
_SKIP = shutil.ignore_patterns(
    "__pycache__",
    "*.pyc",
    ".git",
    ".venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "out",
    "build",
    "dist",
    "legacy",
    "*.exe",
)

#: (说明, 相对路径, 原文, 替换后, 期望被触发的测试目标)
MUTATIONS: list[tuple[str, str, str, str, list[str]]] = [
    (
        "P1 解压上限抬到 1<<62",
        "src/ai_network_suite/pkt_crypto.py",
        "_MAX_DECOMPRESSED_BYTES = 128 * 1024 * 1024",
        "_MAX_DECOMPRESSED_BYTES = 1 << 62",
        ["tests/test_security.py"],
    ),
    (
        "P2 有界解压去掉 max_length",
        "src/ai_network_suite/pkt_crypto.py",
        "            out = decompressor.decompress(blob[4:], declared)",
        "            out = decompressor.decompress(blob[4:])",
        ["tests/test_security.py"],
    ),
    (
        "P6 16 字节边界放宽",
        "src/ai_network_suite/pkt_crypto.py",
        "if len(pkt) <= 16:",
        "if len(pkt) < 16:",
        ["tests/test_security.py"],
    ),
    (
        "P7 取消头部长度检查",
        "src/ai_network_suite/pkt_crypto.py",
        "if len(blob) < 4:",
        "if len(blob) < 0:",
        ["tests/test_security.py"],
    ),
    (
        "L2 赋值形态阈值抬到 6",
        "src/ai_network_suite/logging_setup.py",
        '_TOKEN_CHARS.replace("{3,}", "{2,}")',
        '_TOKEN_CHARS.replace("{3,}", "{6,}")',
        ["tests/test_logging_setup.py"],
    ),
    (
        "N1 取消 Key 的'粘贴事故字符'预检",
        "src/ai_network_suite/nlp_parser.py",
        "if _looks_like_a_paste_artifact(api_key):",
        "if False:",
        ["tests/test_security.py", "tests/test_nlp_parser.py"],
    ),
    (
        "N4 位数预检阈值放宽到 30",
        "src/ai_network_suite/nlp_parser.py",
        # 锚点必须带唯一上下文：`nlp_parser.py` 里 `if len(digits) > 3:` 出现
        # **两次**（无型号分支 / 型号已知分支），而 `_apply` 用的是
        # `replace(old, new, 1)`——只改第一处。第一处恰好没有用例覆盖，
        # 于是这条变异长期"存活"（每次门禁都报 2 个 SURVIVED）。
        #
        # 第十四轮实测澄清两者并**不等价**：
        #   * 改第一处（无型号分支）：`Fa0/9999` 仍会被后面的
        #     `min(max(9999, 1), 24)` 夹成 `/24`，对外行为不变 → 无法被杀死；
        #   * 改第二处（型号已知分支）：`Fa0/9999` 从"直接拒绝、给默认端口"
        #     退化成"截断成 /24" → `test_digit_precheck_threshold_is_exactly_three_digits`
        #     立刻变红。
        # 用例盯的是后者的语义，所以锚点指向后者（带下一行做去重）。
        (
            "if len(digits) > 3:\n            return fallback, "
            'f"端口 {port} 超出范围，已修正为 {fallback}"\n        lo = 1'
        ),
        (
            "if len(digits) > 30:\n            return fallback, "
            'f"端口 {port} 超出范围，已修正为 {fallback}"\n        lo = 1'
        ),
        ["tests/test_nlp_parser.py", "tests/test_device_library.py"],
    ),
    (
        "G1 GUI 输出不脱敏",
        "src/ai_network_suite/gui_app.py",
        "return logging_setup.redact(str(text))",
        "return str(text)",
        ["tests/test_gui_app.py"],
    ),
    (
        "G2 输出区最小高度阈值清零",
        "src/ai_network_suite/gui_app.py",
        "_MIN_OUT_TEXT_H = 120",
        "_MIN_OUT_TEXT_H = 0",
        ["tests/test_gui_app.py"],
    ),
    (
        "G4 文件名主干上限放宽到 100000",
        "src/ai_network_suite/gui_app.py",
        "_MAX_FILENAME_STEM = 100",
        "_MAX_FILENAME_STEM = 100000",
        ["tests/test_gui_app.py"],
    ),
    (
        # 名字改正：锚点 `except BaseException as exc:` 在 gui_app.py 里出现 **5 次**，
        # `_apply` 的 `replace(old, new, 1)` 只改**第一处** —— 那是
        # `_on_close_window` 的关窗保存处理器，不是原名字说的 worker。
        # 第十四轮以前它一直"存活"，根因就是**用例覆盖的是另一处**：
        # `test_worker_failure_of_any_baseexception_kind_still_releases_the_latch`
        # 打的是 `_work_refresh_models`（第 3 处），第一处无人问津。
        # 本轮补了 `test_close_is_not_blocked_by_a_non_exception_throwable`
        # 覆盖关窗这一侧，于是这条变异真的被杀死。
        "G5 关窗保存只捕 Exception（原 G5 锚点实际命中的就是这一处）",
        "src/ai_network_suite/gui_app.py",
        "except BaseException as exc:",
        "except Exception as exc:",
        ["tests/test_gui_app.py"],
    ),
    (
        "G6 model_err 分支不复位闩锁",
        "src/ai_network_suite/gui_app.py",
        'self._refreshing_models = False\n                        self.status_var.set(f"拉取模型列表失败:',
        'self.status_var.set(f"拉取模型列表失败:',
        ["tests/test_gui_app.py"],
    ),
    (
        "V6 type 不做归一化",
        "src/ai_network_suite/nlp_parser.py",
        'fixed["type"] = str(dev.get("type", "")).strip().lower()',
        'fixed["type"] = str(dev.get("type", ""))',
        ["tests/test_nlp_parser.py", "tests/test_e2e_local_llm.py", "tests/test_layout.py"],
    ),
    (
        "V8 导出文件名不去重",
        "src/ai_network_suite/gui_app.py",
        "safe = _dedupe_stem(safe, used_stems)",
        "pass  # no dedupe",
        ["tests/test_gui_app.py"],
    ),
    (
        "V7 管线不做写盘后回读",
        "src/ai_network_suite/pipeline.py",
        "    _verify_written_pkt(spec, out_path)",
        "    pass  # no verify",
        ["tests/test_pipeline.py", "tests/test_e2e_local_llm.py"],
    ),
    # ---- 第六轮（第五轮复核报告里的突破项）----
    (
        "B5 根启动脚本丢弃退出码",
        "main.py",
        "raise SystemExit(main())",
        "main()",
        ["tests/test_main.py"],
    ),
    (
        "B4 测试连接的 worker 只捕 Exception",
        "src/ai_network_suite/gui_app.py",
        "        except BaseException as exc:\n"
        "            # 第五轮复核 B4：这里原本是 `except Exception`",
        "        except Exception as exc:\n"
        "            # 第五轮复核 B4：这里原本是 `except Exception`",
        ["tests/test_gui_app.py"],
    ),
    (
        "B6 selftest 报告不脱敏 api_base",
        "src/ai_network_suite/gui_app.py",
        "logging_setup.redact(str(cfg.get('api_base') or ''))",
        "str(cfg.get('api_base') or '')",
        ["tests/test_gui_app.py"],
    ),
    (
        "B7 config 不做列表校验",
        "src/ai_network_suite/spec_contract.py",
        "if config_lines is not None and not isinstance(config_lines, list):",
        "if False:",
        ["tests/test_spec_contract.py", "tests/test_pipeline.py"],
    ),
    (
        "B8 端口归一化不清理 Cf/NFKC",
        "src/ai_network_suite/spec_contract.py",
        'kept = [ch for ch in text if unicodedata.category(ch) != "Cf" and ch != "\\u00ad"]',
        "kept = [ch for ch in text]",
        ["tests/test_spec_contract.py", "tests/test_quality.py"],
    ),
    (
        "B9 空载荷解压走短路分支",
        "src/ai_network_suite/pkt_crypto.py",
        "            out = decompressor.decompress(blob[4:])\n",
        "            out = b''\n",
        ["tests/test_security.py"],
    ),
    (
        "B2 redact 误伤配置文本（放开 sk- 本体约束）",
        "src/ai_network_suite/logging_setup.py",
        "        return not _is_hostname_shaped(body)",
        "        return True",
        ["tests/test_gui_app.py", "tests/test_security.py"],
    ),
    # ---- 第六轮（docs 复核者独立跑的 8 个存活变异）----
    (
        "M1 __main__ 只拦 '-' 开头参数",
        "src/ai_network_suite/__main__.py",
        "unknown = [arg for arg in sys.argv[1:] if arg not in _GUI_FLAGS]",
        "unknown = [a for a in sys.argv[1:] if a.startswith('-') and a not in _GUI_FLAGS]",
        ["tests/test_main.py"],
    ),
    (
        "M2 重试白名单去掉网关码 507/520/522/524",
        "src/ai_network_suite/nlp_parser.py",
        "frozenset({408, 409, 425, 429, 500, 502, 503, 504, 507, 520, 522, 524})",
        "frozenset({408, 409, 425, 429, 500, 502, 503, 504})",
        ["tests/test_nlp_parser.py"],
    ),
    (
        "M3 清空 _PERMANENT_TRANSPORT",
        "src/ai_network_suite/nlp_parser.py",
        "requests.exceptions.SSLError,\n    requests.exceptions.ProxyError,\n",
        "",
        ["tests/test_nlp_parser.py"],
    ),
    (
        "M4 去掉 _mask_to_prefix 位数预检",
        "src/ai_network_suite/topology_reader.py",
        "if len(octet) > 4 or not octet.isdigit():",
        "if not octet.isdigit():",
        ["tests/test_topology_reader.py"],
    ),
    (
        "M6 短路 XML 非法字符检测",
        "src/ai_network_suite/spec_contract.py",
        "    hit = _XML_ILLEGAL_RE.search(text)",
        "    hit = None",
        ["tests/test_spec_contract.py"],
    ),
    (
        "M8 used_ports 存原文",
        "src/ai_network_suite/topology_quality.py",
        "used_ports[end].add(spec_contract.normalize_port(port) or port.strip())",
        "used_ports[end].add(port.strip())",
        ["tests/test_quality.py"],
    ),
    # ---- 第七轮（最终验收）----
    (
        # 这两条规则是**同一目的的纵深防御**（键名=值 与 像密钥的分段），去掉任一条
        # 仍被另一条覆盖；只有一起去掉才会漏，因此变异也一起改。
        "X2/X3 路径凭据对与像密钥分段两条规则一起去掉",
        "src/ai_network_suite/nlp_parser.py",
        '    path = _CREDENTIAL_PAIR_RE.sub("", parsed.path)\n'
        '    path = re.sub(r"/{2,}", "/", path)\n'
        "    path = _strip_secretish_segments(path)\n",
        "    path = parsed.path\n",
        ["tests/test_security.py"],
    ),
    (
        "X3 路径里像密钥的分段不删（单独）",
        "src/ai_network_suite/nlp_parser.py",
        "    path = _strip_secretish_segments(path)\n",
        "",
        ["tests/test_security.py"],
    ),
    (
        "X4 前缀规则加回词边界（粘连形态漏掩）",
        "src/ai_network_suite/logging_setup.py",
        'rf"((?:[{_BODY_CHAR_CLASS}]|{_ENCODED_SEPARATOR_ALTERNATIVES}){{3,}})",',
        'rf"((?:[A-Za-z0-9_\\-]|%2[dD]){{3,}})",',
        ["tests/test_security.py"],
    ),
    (
        "X5 主机名判据失效（设备名一律被掩 → 显示与导出不一致）",
        "src/ai_network_suite/logging_setup.py",
        "        len(seg) > _HOSTNAME_MAX_SEGMENT or not _HOSTNAME_SEGMENT_RE."
        "match(seg) for seg in segments",
        "        len(seg) > 0 or not _HOSTNAME_SEGMENT_RE.match(seg) for seg in segments",
        ["tests/test_security.py", "tests/test_gui_app.py"],
    ),
    (
        "X6 尾巴规则的日期豁免去掉",
        "src/ai_network_suite/logging_setup.py",
        '    if re.match(r"\\d{4}-\\d{2}-\\d{2}", tail):\n        return match.group(0)\n',
        "",
        ["tests/test_security.py"],
    ),
    (
        "X7 XML 非法码位放宽到 XML 1.1 口径",
        "src/ai_network_suite/spec_contract.py",
        '"[\\x00-\\x08\\x0b\\x0c\\x0e-\\x1f\\ud800-\\udfff\\ufffe\\uffff]"',
        '"[\\x7f-\\x9f]"',
        ["tests/test_spec_contract.py"],
    ),
    (
        "X8 端口族名不折叠",
        "src/ai_network_suite/spec_contract.py",
        "    for pattern, canonical in _PORT_FAMILY_FOLD:",
        "    for pattern, canonical in ():",
        ["tests/test_spec_contract.py"],
    ),
    (
        "X9 端口空白/反斜杠/尾随点不归一",
        "src/ai_network_suite/spec_contract.py",
        'compact = re.sub(r"\\s+", "", text).replace("\\\\", "/")',
        "compact = text",
        ["tests/test_spec_contract.py"],
    ),
    (
        "X10 主机名分段上限退回 12（第八轮 F-1 的长分段误掩）",
        "src/ai_network_suite/logging_setup.py",
        "        len(seg) > _HOSTNAME_MAX_SEGMENT or not _HOSTNAME_SEGMENT_RE."
        "match(seg) for seg in segments",
        "        len(seg) > 12 or not _HOSTNAME_SEGMENT_RE.match(seg) for seg in segments",
        ["tests/test_security.py"],
    ),
    (
        "X11 去掉厂商二级前缀分支（sk-proj-/sk-live- 短形态漏掩）",
        "src/ai_network_suite/logging_setup.py",
        "        if _prefix_is_lowercase(prefix_and_sep) and _VENDOR_SUBPREFIX_RE.match(body):\n"
        "            return True\n",
        "",
        ["tests/test_security.py"],
    ),
    (
        "X12 破折号族只留 ASCII 连字符（Unicode 破折号漏掩）",
        "src/ai_network_suite/logging_setup.py",
        "        for ranges in (_DASH_PUNCTUATION_RANGES, _DASH_LIKE_SYMBOL_RANGES)",
        "        for ranges in (((0x002D, 0x002D),), ())",
        ["tests/test_security.py"],
    ),
    (
        "X13 间隔类去掉 Cf 区间（sk-<ZWSP>… 等格式字符漏掩）",
        "src/ai_network_suite/logging_setup.py",
        '    rf"\\U{lo:08X}-\\U{hi:08X}" if lo != hi else rf"\\U{lo:08X}"'
        " for lo, hi in _FORMAT_RANGES",
        '    "" for lo, hi in ()',
        ["tests/test_security.py"],
    ),
    (
        "X14 去掉'大写前缀 + 纯字母 = 设备名'分支（SK-DISTRIBUTION 被误掩）",
        "src/ai_network_suite/logging_setup.py",
        "        if _prefix_is_uppercase(prefix_and_sep) and body.isalpha():\n"
        "            return False\n",
        "",
        ["tests/test_security.py"],
    ),
    (
        "X15 本体字符类退回 ASCII（分隔符出现在本体内部时截断 → 漏掩）",
        "src/ai_network_suite/logging_setup.py",
        'rf"((?:[{_BODY_CHAR_CLASS}]|{_ENCODED_SEPARATOR_ALTERNATIVES}){{3,}})",',
        'rf"((?:[A-Za-z0-9_\\-]){{3,}})",',
        ["tests/test_security.py"],
    ),
    (
        "X16 厂商二级前缀表只留 live|test|proj（svcacct/admin/ant/or-v1 漏掩）",
        "src/ai_network_suite/logging_setup.py",
        'r"^(?:live|test|proj|svcacct|admin|ant(?:-api\\d+)?|or-v1)[-_]"',
        'r"^(?:live|test|proj)[-_]"',
        ["tests/test_security.py"],
    ),
    (
        "X17 厂商二级前缀表去掉 live（sk-live- 短形态漏掩）",
        "src/ai_network_suite/logging_setup.py",
        'r"^(?:live|test|proj|svcacct|admin|ant(?:-api\\d+)?|or-v1)[-_]"',
        'r"^(?:test|proj|svcacct|admin|ant(?:-api\\d+)?|or-v1)[-_]"',
        ["tests/test_security.py"],
    ),
    (
        "X18 分隔符不做百分号解码（编码形态的粘连密钥漏掩）",
        "src/ai_network_suite/logging_setup.py",
        "    return unquote(separator) in _DASH_SEPARATORS",
        "    return False",
        ["tests/test_security.py"],
    ),
    # --- 第十五/十六轮：连接方式（`capabilities.CABLE_METHODS`）---
    # 四条都对应"实测出来的事实"，不是形式化的覆盖率填充：
    #   K1 改的是"只有铜缆才写 CABLE/TYPE"这条结论；
    #   K2 改的是"外层 LINK/TYPE 必须跟着介质改"；
    #   K3 改的是"串口必须有 DCEDEV/DCEPORT 指时钟源"；
    #   K4 改的是"没有 8.2 样本的介质必须被拒"这条判据。
    (
        "K1 非铜缆介质也写 CABLE/TYPE（偏离官方 800 条链路的事实）",
        "src/ai_network_suite/topology_builder.py",
        "    if method.cpt_cable_type:\n        if existing is None:\n"
        '            existing = ET.SubElement(cable, "TYPE")\n'
        "        existing.text = method.cpt_cable_type\n",
        "    if True:\n        if existing is None:\n"
        '            existing = ET.SubElement(cable, "TYPE")\n'
        '        existing.text = method.cpt_cable_type or "eStraightThrough"\n',
        ["tests/test_cable_methods.py"],
    ),
    (
        "K2 只改 CABLE/TYPE 不改外层 LINK/TYPE",
        "src/ai_network_suite/topology_builder.py",
        "    type_el.text = method.cpt_link_type",
        "    pass  # 变异：不改外层",
        ["tests/test_cable_methods.py"],
    ),
    # K3 被 K4 顶掉过一次：第十五轮串口因"8.2 格式零样本"被撤下，它钉的
    # "串口不写 DCE 字段"无处施加。第十六轮用户交出 8.2 实测样本
    # （`设备库/connections.pkt`），串口按真样本恢复，K3 重新成立，请回来。
    (
        "K3 串口链路不写 DCEDEV/DCEPORT（CPT 无法确定时钟源）",
        "src/ai_network_suite/topology_builder.py",
        '    if "DCEDEV" in method.needs:',
        '    if False and "DCEDEV" in method.needs:',
        ["tests/test_cable_methods.py"],
    ),
    (
        "K4 无 8.2 样本的连接方式重新被放行（『判据是目标格式有没有样本』失效）",
        "src/ai_network_suite/capabilities.py",
        "    if resolved is not None and resolved in CABLE_METHODS:\n"
        "        return resolved\n"
        "    return None",
        "    if resolved is not None:\n        return resolved\n    return key",
        ["tests/test_cable_methods.py"],
    ),
    # --- 第十五轮之二：端口必须真实存在（用户报"文件打不开"的那个缺陷）---
    # 这三条都来自一次**真实事故**，不是形式化覆盖率：
    # 给 2811（只有 2 个 FastEthernet）写链路 Serial0/0/0，产物引用了不存在的端口，
    # CPT 报 "not compatible with this version"、画布空白。用户实测发现。
    (
        "L1 去掉产物层的'端口必须存在'守卫",
        "src/ai_network_suite/topology_builder.py",
        "bad_ports = _find_links_to_missing_ports(devices, links)",
        "bad_ports = []",
        ["tests/test_cable_methods.py"],
    ),
    (
        "L2 守卫比对失效（归一化后不比大小写）",
        "src/ai_network_suite/topology_builder.py",
        "            if not any(spec_contract.normalize_port(r).lower() == want for r in real):",
        "            if not any(spec_contract.normalize_port(r) == want for r in real):",
        ["tests/test_cable_methods.py"],
    ),
    (
        "L3 _fix_port 退回同族端口的策略失效（串口被换掉族）",
        "src/ai_network_suite/nlp_parser.py",
        "        if same_family:",
        "        if False:",
        ["tests/test_cable_methods.py"],
    ),
]


def _prepare_copy(tmp: Path) -> Path:
    """把目标目录复制到临时目录（跳过缓存/产物/.git，省时间也避免污染源目录）。"""
    dest = tmp / "mut"
    shutil.copytree(SNAPSHOT, dest, ignore=_SKIP)
    return dest


def _apply(path: Path, old: str, new: str) -> None:
    raw = path.read_bytes()
    if b"\r\n" in raw:
        raise SystemExit(f"[HARNESS-ERROR] {path} 含 CRLF，变异会与 LF 卫生测试混淆，已中止")
    text = raw.decode("utf-8")
    if old not in text:
        raise SystemExit(f"[HARNESS-ERROR] 未找到变异目标片段: {path} :: {old[:60]!r}")
    path.write_bytes(text.replace(old, new, 1).encode("utf-8"))


def main() -> int:
    if not SNAPSHOT.is_dir():
        print(f"[错误] 快照目录不存在: {SNAPSHOT}", file=sys.stderr)
        return 1
    env = {**os.environ, "PYTHONPATH": "", "COVERAGE_FILE": ""}
    results: list[tuple[str, str, str]] = []
    with tempfile.TemporaryDirectory(prefix="ans_mut_") as tmpdir:
        tmp = Path(tmpdir)
        for name, rel, old, new, targets in MUTATIONS:
            work = _prepare_copy(tmp)
            _apply(work / rel, old, new)
            env_run = {
                **env,
                "PYTHONPATH": str(work / "src"),
                "COVERAGE_FILE": str(tmp / "cov.dat"),
            }
            proc = subprocess.run(
                [PY, "-m", "pytest", *targets, "-q", "-p", "no:cacheprovider"],
                cwd=work,
                capture_output=True,
                text=True,
                timeout=900,
                check=False,
                env=env_run,
            )
            tail = (proc.stdout or "").strip().splitlines()[-1:] or [""]
            # pytest -q 的失败汇总行形如 "4 failed, 20 passed"，而 "FAILED ..." 行
            # 只在带 -r 时输出，因此判据用"退出码非零 **且** 报告里有 failed 计数"。
            reported_failures = re.search(r"\d+ failed", proc.stdout or "")
            killed = proc.returncode != 0 and bool(reported_failures)
            if proc.returncode != 0 and not reported_failures:
                results.append((name, "HARNESS-ERROR", tail[0]))
            else:
                results.append((name, "KILLED" if killed else "SURVIVED", tail[0]))
            print(f"{name}: {results[-1][1]} :: {results[-1][2]}", flush=True)
            shutil.rmtree(work, ignore_errors=True)

    survived = [r for r in results if r[1] != "KILLED"]
    print("\n=== 汇总 ===")
    print(
        f"总计 {len(results)} 个变异，KILLED {len(results) - len(survived)}，未杀死 {len(survived)}"
    )
    for name, status, tail in survived:
        print(f"  [{status}] {name} :: {tail}")
    return 1 if survived else 0


if __name__ == "__main__":
    raise SystemExit(main())
