"""应用配置：config.json 的读写（自提供 API）。

config.json 存放位置：
  - 打包运行（PyInstaller）：exe 同目录（便携，随 exe 走，不依赖本机任何路径）；
  - 源码运行：项目根目录。

字段：provider / api_base / api_key / model
优先级（见 nlp_parser.load_config）：config.json > 环境变量 > .env > 默认值。
"""

from __future__ import annotations

import json
import os
import sys

CONFIG_FILENAME = "config.json"


def get_app_dir() -> str:
    """应用数据目录：打包后为 exe 所在目录，源码运行为项目根目录。"""
    if getattr(sys, "frozen", False):  # PyInstaller
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


def config_path() -> str:
    return os.path.join(get_app_dir(), CONFIG_FILENAME)


def default_config() -> dict:
    """默认配置：优先继承环境变量（便于开发环境无缝衔接）。"""
    return {
        "provider": "deepseek",
        "api_base": os.environ.get("DEEPSEEK_API_BASE", "https://api.deepseek.com/v1"),
        "api_key": os.environ.get("DEEPSEEK_API_KEY", ""),
        "model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
    }


def load_app_config(path: str | None = None) -> dict:
    """读取应用配置；文件缺失或损坏时回退默认值（不报错）。"""
    path = path or config_path()
    cfg = default_config()
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for key in cfg:
                value = data.get(key)
                if isinstance(value, str):
                    cfg[key] = value
        except (OSError, json.JSONDecodeError):
            pass  # 配置损坏时静默回退
    return cfg


def save_app_config(cfg: dict, path: str | None = None) -> str:
    """保存应用配置，返回写入路径。"""
    path = path or config_path()
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)
    return path
