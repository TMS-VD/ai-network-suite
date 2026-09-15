"""兼容启动入口：等价于 ``python -m ai_network_suite``。

真实实现位于 ``src/ai_network_suite/gui_app.py``。保留本文件是为了让既有的
``python gui_app.py`` 用法继续可用（ADR-02 的"根目录薄启动脚本"决定），
本文件**不含任何业务逻辑**。
"""

from __future__ import annotations

import sys
from pathlib import Path

# 未安装为包时把 src/ 加入导入路径，使 `python gui_app.py` 无需 pip install 即可运行。
_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from ai_network_suite.gui_app import main  # noqa: E402  (必须在 sys.path 调整之后)

if __name__ == "__main__":
    main()
