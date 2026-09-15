"""``python -m ai_network_suite`` 入口：启动可视化面板。

与本仓库根目录的兼容入口 ``python gui_app.py`` 等价（ADR-02）。

命令行（无界面）用法请用根目录的 ``python main.py``，或安装后使用
控制台脚本 ``ai-network-suite``（见 ``pyproject.toml`` 的 ``[project.scripts]``）。
"""

from __future__ import annotations

from .gui_app import main

if __name__ == "__main__":
    main()
