"""按第七轮验收的 B-1 复现路径，端到端确认凭据不再进 CLI stdout。

复现思路（与复核者一致）：把 Key 与 api_base **粘连**（少写一个 "/"），再用
``python main.py --gen-topology …`` 真实发一次请求（指向一个必然失败的主机），
检查 stdout/stderr 里是否出现完整 Key。

用法（工作目录 = 仓库根；会真实发起网络请求，但目标主机必然解析失败）：

    .\\.venv\\Scripts\\python.exe scripts/verify_no_key_leak.py

退出码：0 = 没有泄漏（期望）；1 = 仍然泄漏，或**没走到请求路径**（后者同样算失败：
"没泄漏"只有在真的发过请求、且错误文本里出现失败信息时才成立）。

为什么单独一个脚本（而不是单元测试）：单元测试用 `requests.post` 的桩，桩会掩盖
"requests 自己如何拼 URL、如何回显 URL"这一层；B-1 恰恰发生在这一层。
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PY = sys.executable

SECRET = "sk-live-0123456789abcdef"
CASES = [
    f"https://nonexistent-host-xyz123.invalid/v1{SECRET}",  # 粘连
    f"https://nonexistent-host-xyz123.invalid/{SECRET}/v1",  # 独占一段
    f"https://nonexistent-host-xyz123.invalid/api_key={SECRET}/v1",  # 键名=值
]


def main() -> int:
    leaked: list[str] = []
    for index, base in enumerate(CASES):
        env = {
            **os.environ,
            "DEEPSEEK_API_KEY": "sk-ok-for-test",
            "DEEPSEEK_API_BASE": base,
            "PYTHONIOENCODING": "utf-8",
        }
        out_pkt = Path(tempfile.gettempdir()) / f"ans_leak_{index}.pkt"
        proc = subprocess.run(
            [PY, str(REPO / "main.py"), "--gen-topology", "两台PC连到交换机", "-o", str(out_pkt)],
            cwd=REPO,
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
            env=env,
        )
        combined = (proc.stdout or "") + (proc.stderr or "")
        hit = SECRET in combined
        print(f"api_base={base}")
        print(f"  exit={proc.returncode}  泄漏={'是' if hit else '否'}")
        if hit:
            leaked.append(base)
            for line in combined.splitlines():
                if SECRET in line:
                    print(f"  泄漏行: {line.strip()[:200]}")
        elif "接口调用失败" not in combined:
            # 没有走到"请求失败"这条路径时判据不成立（例如脚本路径写错、配置没读到）。
            # 这类情况必须判**失败**：否则"没泄漏"只是因为根本没发请求。
            print(f"  [失败] 未走到请求路径，本次判据不成立：{combined[:300]}")
            return 1
    print()
    if leaked:
        print(f"[失败] {len(leaked)}/{len(CASES)} 个用例把凭据打印到了 CLI 输出")
        return 1
    print(f"[通过] {len(CASES)} 个用例均未把凭据打印到 CLI 输出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
