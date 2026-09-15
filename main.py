"""兼容启动入口：等价于 ``python -m ai_network_suite`` 的命令行部分。

真实实现位于 ``src/ai_network_suite/main.py``。保留本文件是为了让既有的
``python main.py --gen-topology ...`` 用法继续可用（ADR-02），
本文件**不含任何业务逻辑**。

用法::

    python main.py --gen-topology "3台PC通过交换机接入路由器" -o out/topo.pkt
    python main.py --topology lab.pkt --input "为所有交换机划分VLAN 10"
"""

from __future__ import annotations

import sys
from pathlib import Path

# 未安装为包时把 src/ 加入导入路径，使 `python main.py` 无需 pip install 即可运行。
_SRC = Path(__file__).resolve().parent / "src"
if _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from ai_network_suite.main import main  # noqa: E402  (必须在 sys.path 调整之后)

if __name__ == "__main__":
    main()
