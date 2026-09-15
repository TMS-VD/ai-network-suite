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
from pathlib import Path

from . import paths

__all__ = ["LOG_FILE_ENV", "LOG_LEVEL_ENV", "get_logger", "redact", "setup_logging"]

LOG_LEVEL_ENV = "AI_NETWORK_SUITE_LOG_LEVEL"
LOG_FILE_ENV = "AI_NETWORK_SUITE_LOG_FILE"

#: 带厂商前缀的密钥形态（前缀本身就是强信号，因此长度阈值取 3）。
#: 对抗式复核（B-5）实测：原实现只认小写 ``sk-`` 且要求 ≥6 字符，于是
#: ``SK-ABCDEF123456``、``sk-abc``、``xoxb-…``、``ghp_…``、``AIza…`` 全部原样泄漏。
_PREFIX_PATTERNS = (
    # OpenAI / Anthropic 风格：sk-、sk_live_、rk-
    re.compile(r"\b(?:sk|rk)[-_][A-Za-z0-9_\-]{3,}", re.IGNORECASE),
    # Slack：xoxb-/xoxp-/xoxa-/xoxr-/xoxs-
    re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{3,}", re.IGNORECASE),
    # GitHub：ghp_/gho_/ghu_/ghs_/ghr_
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{3,}", re.IGNORECASE),
    # Google API Key（大小写敏感：AIza + 33 字符）
    re.compile(r"\bAIza[A-Za-z0-9_\-]{3,}"),
    # AWS Access Key ID
    re.compile(r"\bAKIA[0-9A-Z]{4,}"),
    # GitLab personal access token
    re.compile(r"\bglpat-[A-Za-z0-9_\-]{3,}", re.IGNORECASE),
)

#: ``Authorization: Bearer <token>`` —— 长度阈值从 6 降到 3：
#: 曾经 3 字符的真 token 会因 `Bearer\s+\S{3,}` 不匹配而**原样落进日志**，
#: 同时无害的单词 "Bearer" 反而被误掩码。
_BEARER_RE = re.compile(r"(Bearer\s+)\S{3,}", re.IGNORECASE)

#: ``api_key=xxx`` / ``"api_key": "xxx"`` / ``os.environ["api_key"] = "xxx"`` 等赋值形态。
#: 键名与 ``=``/``:`` 之间允许夹引号、右方括号、空格（原实现漏掉了
#: ``os.environ["api_key"] = "…"`` 这种最常见的手写形态）。
_ASSIGN_RE = re.compile(
    r"((?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token|secret|token)"
    r"[\"'\]]*\s*[=:]\s*[\"']?)"
    r"([^\s\"',}\]]{3,})",
    re.IGNORECASE,
)

_configured = False


def redact(text: str) -> str:
    """把文本中的密钥形态替换为掩码。

    覆盖：厂商前缀令牌（``sk-``/``xoxb-``/``ghp_``/``AIza``/``AKIA``/``glpat-``）、
    ``Bearer <token>``、以及 ``api_key`` 类赋值（含 ``os.environ["api_key"] = …``）。
    宁可多掩码（把可疑串变成 ``***``），也不放真密钥进日志。
    """
    if not text:
        return text
    out = text
    for pattern in _PREFIX_PATTERNS:
        out = pattern.sub("***", out)
    out = _BEARER_RE.sub(r"\1***", out)
    out = _ASSIGN_RE.sub(r"\1***", out)
    return out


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
        实际写入的文件路径；仅记录到 stderr 时返回 ``None``。
    """
    global _configured
    root = logging.getLogger()
    if _configured:
        return getattr(root, "_ans_log_file", None)

    resolved_level = (level or os.environ.get(LOG_LEVEL_ENV) or "INFO").upper()
    root.setLevel(getattr(logging, resolved_level, logging.INFO))

    formatter = _RedactingFormatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    # 第三方库日志压到 WARNING：requests/urllib3 在 DEBUG 下会打印完整请求头（含 Authorization）
    for noisy in ("urllib3", "requests", "charset_normalizer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    target: Path | None = None
    explicit = log_file or os.environ.get(LOG_FILE_ENV)
    if explicit:
        target = Path(explicit).expanduser()
    elif paths.is_frozen():
        # 打包运行默认无控制台，必须落文件，否则日志全部丢失
        target = _default_log_file()

    handler: logging.Handler
    if target is not None:
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(target, encoding="utf-8")
        except OSError:
            handler = logging.StreamHandler(sys.stderr)
            target = None
    else:
        handler = logging.StreamHandler(sys.stderr)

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
