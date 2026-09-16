"""统一日志配置（REQ-D-08）。

问题背景（评估缺陷 F-12）
------------------------
重构前整个项目**没有一处** ``logging``（``getLogger`` 命中数为 0），只有 ``print()``
和 GUI 文本框。生成失败时唯一线索是一段 200 字符的模型返回预览，无法复现、无法定位。

本模块提供
----------
* :func:`setup_logging` —— 进程内一次性日志初始化：
  默认写 stderr；打包运行（``--windowed`` 无控制台）或显式指定时写日志文件；
  可用环境变量 ``AI_NETWORK_SUITE_LOG_LEVEL`` / ``AI_NETWORK_SUITE_LOG_FILE`` 覆盖。
* :func:`redact` —— 从任意文本中抹掉密钥形态的串，保证**日志里永远不出现 API Key**。

安全约束
--------
日志是密钥泄露的常见途径（用户把日志贴到 issue 里）。因此：

1. 所有日志出口经 :func:`redact` 过滤；
2. ``requests``/``urllib3`` 的日志级别被压到 WARNING，避免把请求头整体打进日志。
"""

from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path

from . import paths

__all__ = ["LOG_FILE_ENV", "LOG_LEVEL_ENV", "get_logger", "redact", "setup_logging"]

LOG_LEVEL_ENV = "AI_NETWORK_SUITE_LOG_LEVEL"
LOG_FILE_ENV = "AI_NETWORK_SUITE_LOG_FILE"


#: 带厂商前缀的密钥形态（前缀本身就是强信号，因此长度阈值取 3）。
#: 对抗式复核（B-5 / A15）实测：原实现只认小写 ``sk-`` 且要求 ≥6 字符，于是
#: ``SK-ABCDEF123456``、``sk-abc``、``xoxb-…``、``ghp_…``、``AIza…``、
#: ``hf_…``、``npm_…``、``pypi-…`` 全部原样泄漏。
#:
#: 第五轮复核（B2）补了一条**误伤**约束：``sk-``/``rk-`` 前缀是大小写不敏感的，
#: 于是**生成的 IOS 配置**里 ``hostname SK-CORE-SW1`` 会被掩成 ``hostname ***``——
#: 界面显示与导出的 .txt 内容不一致，用户看到的配置是错的。因此 sk/rk 这一条改为
#: "前缀 + 本体必须像密钥"：本体需含小写字母，或长度 ≥ 12（真 Key 至少这么长）。
#: 其余前缀（xoxb-/ghp_/AIza/AKIA/glpat-/hf_/npm_/pypi-）的形态本身就很强，不需要
#: 这条约束。
def _looks_like_secret_body(body: str) -> bool:
    """``sk-``/``rk-`` 后面的本体是否像密钥（避免误伤 ``SK-CORE-SW1`` 这类名字）。"""
    if len(body) >= 12:
        return True
    return any(ch.islower() for ch in body)


_PREFIX_PATTERNS = (
    # OpenAI / Anthropic 风格：sk-、sk_live_、rk-（带"像密钥"约束，见上面的说明）
    (re.compile(r"\b(?:sk|rk)[-_]([A-Za-z0-9_\-]{3,})", re.IGNORECASE), _looks_like_secret_body),
    # 其余形态：前缀本身即强信号，无附加约束
    (re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{3,}", re.IGNORECASE), None),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{3,}", re.IGNORECASE), None),
    # Google API Key（大小写敏感：AIza + 33 字符）
    (re.compile(r"\bAIza[A-Za-z0-9_\-]{3,}"), None),
    # AWS Access Key ID
    (re.compile(r"\bAKIA[0-9A-Z]{4,}"), None),
    # GitLab personal access token
    (re.compile(r"\bglpat-[A-Za-z0-9_\-]{3,}", re.IGNORECASE), None),
    # HuggingFace / npm / PyPI 令牌
    (re.compile(r"\bhf_[A-Za-z0-9]{3,}", re.IGNORECASE), None),
    (re.compile(r"\bnpm_[A-Za-z0-9]{3,}", re.IGNORECASE), None),
    (re.compile(r"\bpypi-[A-Za-z0-9_\-]{3,}", re.IGNORECASE), None),
)

#: ``Authorization: Bearer <token>``。
#: token 的字符集要**排除**引号/逗号/右括号等结构字符：早期版本用 ``\S{3,}``
#: 会把结尾的 ``'}`` 一起吃掉，导致结构化日志被破坏（对抗式复核 A15）。
_TOKEN_CHARS = r"[^\s\"',;)\]}]{3,}"
_BEARER_RE = re.compile(r"(Bearer\s+)" + _TOKEN_CHARS, re.IGNORECASE)

#: ``Authorization: Basic <base64>``（HTTP 基本认证同样是凭据）
_BASIC_RE = re.compile(r"(Basic\s+)" + _TOKEN_CHARS, re.IGNORECASE)

#: ``api_key=xxx`` / ``"api_key": "xxx"`` / ``os.environ["api_key"] = "xxx"`` 等赋值形态。
#: 键名与 ``=``/``:`` 之间允许夹引号、方括号、空格以及控制字符
#: （``token\x00=abcdef`` 这种形态原实现会漏掉）；长度阈值降到 2，覆盖短测试 Key。
#: ``%3D`` 是 ``=`` 的 URL 编码形态（``api_key%3Dsk-…``，第三轮复核 A1 实测漏网）。
_ASSIGN_RE = re.compile(
    r"((?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token|secret|client[_-]?secret"
    r"|password|passwd|accountkey|bearer|token|key)"
    r"[\"'\]]*[^\w]{0,3}(?:[=:]|%3[dD])\s*[\"']?)"
    r"(" + _TOKEN_CHARS.replace("{3,}", "{2,}") + r")",
    re.IGNORECASE,
)

#: 前缀与密钥本体之间被空白/控制字符隔开的形态（``sk-\nABCDEF123456``、
#: ``sk- ABCDEF123456``）。紧邻的形态由 :data:`_PREFIX_PATTERNS` 覆盖，这里补
#: "被拆开"的情况——粘贴密钥时混进换行/空格很常见，而原正则要求前缀后**紧跟**
#: 3 个以上 token 字符，于是整段原样泄漏（第三轮复核 A1 实测）。
_SEPARATED_SECRET_RE = re.compile(r"\b(?:sk|rk)[-_]\s+[A-Za-z0-9_\-]{6,}", re.IGNORECASE)

#: 掩码**后面**还跟着一段"像密钥继续写下去"的内容
#: （``Bearer *** SUPERSECRETKEYMATERIAL9876``）。token 字符集必须排除空白，
#: 否则 ``Bearer <token>"}`` 会把结构化日志的收尾一起吃掉，所以密钥里一旦有空格，
#: 掩码就只覆盖到空格为止。这里补一条**启发式**兜底。
#:
#: 判据（第五轮复核 B3 修正过一版）：尾巴必须**看起来像密钥的延续**——
#: 含数字、或含小写字母、或全大写且长度 ≥16。原先只认"含数字"，于是
#: ``Bearer sk-AAAA SUPERSECRETKEYMATERIALXYZ``（纯大写、无数字）整段泄漏；
#: 而放宽之后普通英文单词（``response``：无数字、小写）仍然不会被误伤——
#: 注意"含小写字母"这一条不能单独用，否则 ``response`` 会被吃掉，
#: 因此它与长度一起判断：**含数字 或（全大写 且 ≥16）**。
_MASK_TAIL_RE = re.compile(r"(\*\*\*)(\s+)([A-Za-z0-9_\-]{8,})")


def _looks_like_secret_tail(match: re.Match[str]) -> str:
    """判定 ``*** <tail>`` 里的尾巴是否像密钥延续；像则一并掩掉。

    刻意排除"日期/时间"形态（``2026-09-16T12:09:52``）：它含数字、看起来像密钥，
    但把前半段掩掉会得到 ``***:09:52`` 这种**被改坏**的时间戳——掩码宁可漏一点，
    也不该把可读信息切成碎片（第五轮复核 S1）。
    """
    tail = match.group(3)
    if re.match(r"\d{4}-\d{2}-\d{2}", tail):
        return match.group(0)
    masked = f"{match.group(1)}{match.group(2)}***"
    if len(tail) >= 12 and any(ch.isdigit() for ch in tail):
        return masked
    if tail.isupper() and len(tail) >= 16:
        return masked
    if len(tail) >= 20:
        return masked
    return match.group(0)


_configured = False


def _sub_with_predicate(
    pattern: re.Pattern[str],
    text: str,
    predicate: Callable[[str], bool],
) -> str:
    """按 ``predicate`` 决定是否把匹配替换成 ``***``（本体不像密钥时保持原样）。

    抽成具名函数而不是内联 lambda：mypy 无法推断带默认参数的 lambda 类型
    （``Cannot infer type of lambda``），而且具名函数在这里更好读。
    """

    def _replace(match: re.Match[str]) -> str:
        return "***" if predicate(match.group(1)) else match.group(0)

    return pattern.sub(_replace, text)


def redact(text: str) -> str:
    """把文本中的密钥形态替换为掩码。

    覆盖：厂商前缀令牌（``sk-``/``xoxb-``/``ghp_``/``AIza``/``AKIA``/``glpat-``/
    ``hf_``/``npm_``/``pypi-``）、``Bearer``/``Basic`` 认证头、以及 ``api_key``
    类赋值（含 ``os.environ["api_key"] = …``、``"key": "…"``、``AccountKey=…``）。
    宁可多掩码（把可疑串变成 ``***``），也不放真密钥进日志/界面。

    **但掩码不能改坏正常内容**（第五轮复核 B2）：`redact()` 会被用在"展示生成的
    IOS 配置"的出口上，而配置里合法地存在 ``hostname SK-CORE-SW1`` 这类名字——
    它曾被 ``sk-`` 前缀规则误掩成 ``hostname ***``，导致界面显示的配置与导出的
    ``.txt`` 不一致。因此带前缀的规则只掩"看起来像密钥"的本体
    （见 :func:`_looks_like_secret_body`），并有 ``test_config_text_is_not_corrupted``
    把这条约束钉住。

    注意范围：本函数只保证**它被调用的出口**（本模块安装的 handler、CLI 打印、
    GUI 输出区）已脱敏；若调用方自己先用 ``logging.basicConfig`` 装了别的 handler，
    那个 handler 不受本模块控制——因此正确做法是让本模块负责日志初始化。
    """
    if not text:
        return text
    out = text
    for pattern, predicate in _PREFIX_PATTERNS:
        if predicate is None:
            out = pattern.sub("***", out)
        else:
            out = _sub_with_predicate(pattern, out, predicate)
    out = _SEPARATED_SECRET_RE.sub("***", out)
    out = _BEARER_RE.sub(r"\1***", out)
    out = _BASIC_RE.sub(r"\1***", out)
    out = _ASSIGN_RE.sub(r"\1***", out)
    # 最后处理"掩码没覆盖到的尾巴"（见 _MASK_TAIL_RE 的说明）
    return _MASK_TAIL_RE.sub(_looks_like_secret_tail, out)


class _RedactingFormatter(logging.Formatter):
    """在格式化出口统一做密钥脱敏。"""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def _default_log_file() -> Path:
    """默认日志文件位置：应用数据目录（与 config.json 同级）。"""
    return paths.app_dir() / "ai-network-suite.log"


def setup_logging(level: str | None = None, log_file: str | Path | None = None) -> Path | None:
    """初始化根日志（幂等）。

    Args:
        level: 日志级别名（DEBUG/INFO/...）；缺省读环境变量，再缺省 INFO。
        log_file: 日志文件路径；缺省读环境变量；打包运行（无控制台）时
            自动落到应用目录，便于事后排查。

    Returns:
        实际写入的文件路径；**确实**无法写文件时返回 ``None``（此时日志只进 stderr）。

    Raises:
        ValueError: 已初始化之后又传入一个**不同**的显式 ``log_file``。
            第三轮复核 A9：原实现直接返回第一次的路径、既不切换也不告警，
            调用方以为自己指定的文件在写，实际那个文件根本没被创建。切换
            handler 会牵动全局状态，因此这里选择**显式拒绝**而不是静默成功。
    """
    global _configured
    root = logging.getLogger()
    if _configured:
        current = getattr(root, "_ans_log_file", None)
        if log_file is not None:
            requested = Path(str(log_file)).expanduser()
            if current is None or requested != Path(current):
                raise ValueError(
                    f"日志已初始化为 {current}，无法再切换到 {requested}。"
                    "请在程序启动时一次性指定 log_file（或在初始化前设置 "
                    f"环境变量 {LOG_FILE_ENV}）。"
                )
        return current

    resolved_level = (level or os.environ.get(LOG_LEVEL_ENV) or "INFO").upper()
    root.setLevel(getattr(logging, resolved_level, logging.INFO))

    formatter = _RedactingFormatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    # 第三方库日志压到 WARNING：requests/urllib3 在 DEBUG 下会打印完整请求头（含 Authorization）
    for noisy in ("urllib3", "requests", "charset_normalizer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    explicit = str(log_file).strip() if log_file else (os.environ.get(LOG_FILE_ENV) or "").strip()
    # 候选路径按优先级排列，逐个尝试；最后一个候选是"临时目录"，
    # 因为打包后（--windowed）stderr 是 None，回退到 stderr 等于**彻底丢日志**
    # （对抗式复核 A11：Program Files 这类只读目录下完全无法诊断）。
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    if paths.is_frozen():
        candidates.append(_default_log_file())
        candidates.append(Path(tempfile.gettempdir()) / "ai-network-suite.log")

    handler: logging.Handler | None = None
    target: Path | None = None
    for candidate in candidates:
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(candidate, encoding="utf-8")
        except OSError:
            continue
        target = candidate
        break
    if handler is None:
        handler = logging.StreamHandler(sys.stderr)
        if candidates and sys.stderr is not None:
            # 有期望的日志路径但全部写不进去：必须让用户知道
            # （windowed 冻结进程中 stderr 为 None，此时无处可打印）
            print(
                f"[警告] 无法写入日志文件（已尝试 {len(candidates)} 个位置），本次运行不保留日志。",
                file=sys.stderr,
            )

    handler.setFormatter(formatter)
    root.addHandler(handler)

    _configured = True
    root._ans_log_file = target  # type: ignore[attr-defined]
    logging.getLogger(__name__).debug("日志已初始化：level=%s file=%s", resolved_level, target)
    return target


def get_logger(name: str) -> logging.Logger:
    """获取子日志器（并确保日志系统已初始化）。"""
    setup_logging()
    return logging.getLogger(name)
