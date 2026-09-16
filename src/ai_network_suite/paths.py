"""路径解析：包资源目录与运行时数据目录的**唯一**入口。

为什么需要这个模块
------------------
包化（``src/`` 布局）之前，代码用 ``os.path.dirname(__file__)`` 同时充当
"资源基准目录"和"项目根目录"。一旦模块移入包内，这两个语义就会冲突：
``config.json``（含用户 API Key）会被写进**源码包目录**而不是仓库根。

因此这里把两类路径显式分开，并作为全项目唯一解析点：

===============  ====================================================
类别             规则
===============  ====================================================
资源（只读）     源码运行 → ``<包目录>/resources/``；
                打包运行 → ``_MEIPASS/resources/``
运行时数据       默认"便携"：打包运行 → exe 同目录；
（可写，如       源码运行 → **仓库根**（向上探测 ``pyproject.toml``）；
 config.json）   两者都可用环境变量 ``AI_NETWORK_SUITE_CONFIG_DIR`` 覆盖
===============  ====================================================

一致性约束
----------
``resources/`` 的打包目标路径必须与 ``build_exe.ps1`` / ``NetConfigSuite.spec``
中的 ``--add-data`` 目标（``resources``）保持一致，否则打包后资源定位失败。
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

_log = logging.getLogger(__name__)

__all__ = [
    "CONFIG_DIR_ENV",
    "app_config_file",
    "app_dir",
    "fixtures_dir",
    "is_frozen",
    "package_dir",
    "resource_dir",
    "skeleton_path",
    "source_root",
    "templates_dir",
    "unpacket_dir",
]

#: 覆盖 config.json 所在目录的环境变量
CONFIG_DIR_ENV = "AI_NETWORK_SUITE_CONFIG_DIR"

#: 判定"是否处于源码检出"的标记文件
_SOURCE_MARKER = "pyproject.toml"


def is_frozen() -> bool:
    """是否运行于 PyInstaller 打包产物中。"""
    return bool(getattr(sys, "frozen", False))


def package_dir() -> Path:
    """本包的安装/检出目录。"""
    return Path(__file__).resolve().parent


def resource_dir() -> Path:
    """只读资源目录（骨架文件、设备模板、兼容性夹具）。"""
    if is_frozen():
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        return base / "resources"
    return package_dir() / "resources"


def skeleton_path() -> Path:
    """CPT 8.2 骨架文件路径。"""
    return resource_dir() / "skeleton_82.pkt"


def templates_dir() -> Path:
    """设备模板银行目录。"""
    return resource_dir() / "templates"


def fixtures_dir() -> Path:
    """内置兼容性夹具目录（加密容器 + 自造拓扑内容的样例，供自检使用）。"""
    return resource_dir() / "fixtures"


def source_root() -> Path | None:
    """源码检出根目录；不在检出中（如已安装到 site-packages）时返回 ``None``。

    向上探测 ``pyproject.toml`` 作为标记，避免"模块所在目录即项目根"的错误假设。
    """
    for parent in package_dir().parents:
        if (parent / _SOURCE_MARKER).is_file():
            return parent
    return None


def unpacket_dir() -> Path | None:
    """vendored Unpacket 源码目录（``tools/unpacket``）；仅源码检出下存在。"""
    root = source_root()
    if root is None:
        return None
    candidate = root / "tools" / "unpacket"
    return candidate if candidate.is_dir() else None


def app_dir() -> Path:
    """运行时数据目录（``config.json`` 所在目录）。

    优先级：环境变量 ``AI_NETWORK_SUITE_CONFIG_DIR`` >
    打包运行（exe 同目录，便携）> 源码检出根目录 > 用户主目录兜底。

    环境变量处理（对抗式复核 B-7 后收紧）：

    * 空串/纯空白**视为未设置**（原实现会被 ``Path("   ")`` 解析成当前工作目录，
      导致 ``config.json`` 出现在随机目录里）；
    * 相对路径按**当前工作目录**解析，并记一条 warning 说明解析结果——
      否则"把 Key 写到了哪儿"完全不可见。
    """
    override = (os.environ.get(CONFIG_DIR_ENV) or "").strip()
    if override:
        raw = Path(override).expanduser()
        resolved = raw.resolve()
        if resolved.exists() and not resolved.is_dir():
            # 指向文件（含 NUL 这类特殊设备名）时明确告警并回退，避免"配置写到
            # 一个用户无法理解的位置"（对抗式复核 A14）
            _log.warning(
                "%s=%r 指向的是文件而不是目录，已忽略该设置并回退到默认位置。",
                CONFIG_DIR_ENV,
                override,
            )
        else:
            if not raw.is_absolute():
                _log.warning(
                    "%s=%r 是相对路径，已按当前工作目录解析为 %s；建议改为绝对路径。",
                    CONFIG_DIR_ENV,
                    override,
                    resolved,
                )
            return resolved
    if is_frozen():
        return Path(sys.executable).resolve().parent
    root = source_root()
    if root is not None:
        return root
    return Path.home() / ".ai-network-suite"


def app_config_file() -> Path:
    """``config.json`` 的完整路径。"""
    return app_dir() / "config.json"
