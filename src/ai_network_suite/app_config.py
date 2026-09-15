"""应用配置：``config.json`` 的读写（用户自提供 API Key）。

落盘位置由 :mod:`ai_network_suite.paths` 统一决定（ADR-03）：

===================  ==========================================================
运行方式             默认 ``config.json`` 位置
===================  ==========================================================
打包运行（exe）       exe 同目录（便携：拷走 exe 即带走配置）
源码运行              **仓库根目录**（向上探测 ``pyproject.toml``）
任意                 环境变量 ``AI_NETWORK_SUITE_CONFIG_DIR`` 覆盖以上两者
===================  ==========================================================

为什么不再用 ``os.path.dirname(__file__)``
------------------------------------------
包化之前 ``app_config.py`` 位于仓库根，``dirname(__file__)`` 恰好等于项目根；
模块移入 ``src/ai_network_suite/`` 后，同一写法会把**含 API Key 的 config.json
写进源码包目录**。这是一处容易漏掉的静默回归，故改为显式解析（见 ADR-03、REQ-A-03）。

字段：``provider`` / ``api_base`` / ``api_key`` / ``model``
优先级（见 :func:`ai_network_suite.nlp_parser.load_config`）：
``config.json`` > 环境变量 > ``.env`` > 内置默认值。
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import tempfile
from pathlib import Path

from . import paths

__all__ = [
    "CONFIG_FILENAME",
    "config_path",
    "default_config",
    "get_app_dir",
    "load_app_config",
    "save_app_config",
]

CONFIG_FILENAME = "config.json"

_log = logging.getLogger(__name__)


def get_app_dir() -> Path:
    """运行时数据目录（``config.json`` 所在目录）。"""
    return paths.app_dir()


def config_path() -> Path:
    """``config.json`` 的完整路径。"""
    return paths.app_config_file()


def default_config() -> dict[str, str]:
    """默认配置：优先继承环境变量（便于开发环境无缝衔接）。"""
    return {
        "provider": "deepseek",
        "api_base": os.environ.get("DEEPSEEK_API_BASE", "https://api.deepseek.com/v1"),
        "api_key": os.environ.get("DEEPSEEK_API_KEY", ""),
        "model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
    }


def load_app_config(path: str | Path | None = None) -> dict[str, str]:
    """读取应用配置。

    文件缺失时返回默认值；文件损坏时返回默认值并**记录原因**（不再完全静默，
    以便用户知道自己填写的配置没被读到）。
    """
    target = Path(path) if path is not None else config_path()
    cfg = default_config()
    if not target.is_file():
        return cfg
    try:
        with open(target, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, json.JSONDecodeError) as exc:
        _log.warning("配置文件无法读取，已回退默认值：%s（%s）", target, exc)
        return cfg
    if not isinstance(data, dict):
        _log.warning("配置文件结构不是对象，已忽略：%s", target)
        return cfg
    for key in cfg:
        value = data.get(key)
        if isinstance(value, str):
            cfg[key] = value
    return cfg


def save_app_config(cfg: dict, path: str | Path | None = None) -> str:
    """保存应用配置，返回写入路径。

    采用**原子写入**（同目录临时文件 + ``os.replace``）：避免写入过程中断
    产生半截 JSON 而使配置损坏（REQ-D-06）。
    """
    target = Path(path) if path is not None else config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, target)
    except BaseException:
        # 失败时清理临时文件，不留垃圾
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise
    return str(target)
