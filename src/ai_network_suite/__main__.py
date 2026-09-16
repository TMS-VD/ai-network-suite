"""``python -m ai_network_suite`` 入口：启动可视化面板。

与本仓库根目录的兼容入口 ``python gui_app.py`` 等价（ADR-02）。

命令行（无界面）用法请用根目录的 ``python main.py``，或安装后使用
控制台脚本 ``ai-network-suite``（见 ``pyproject.toml`` 的 ``[project.scripts]``）。

为什么这里要校验参数：GUI 入口不解析命令行，若用户把 CLI 的参数（如
``--topology x.pkt --input y``）写在这里，正确的行为是**提示走错了入口**并退出，
而不是"忽略参数、默默开一个窗口"——后者在自动化脚本里表现为进程挂住
（对抗式复核 B2 实测：探针因此等到 180s 超时）。
"""

from __future__ import annotations

import sys

from . import __version__, gui_app

#: GUI 入口自身认识的两个开关（其余参数一律视为"走错入口"）
_GUI_FLAGS = {"--selftest", "--gui-smoke"}


def main() -> None:
    # 第三轮复核 A11：原先只拦 `-` 开头的参数，于是
    # `python -m ai_network_suite some_file.pkt` 仍然静默开窗挂住
    # （实测 12 s 未返回）——而"防止把 CLI 参数写进 GUI 入口"正是本守卫的目的。
    # 位置参数同样说明走错了入口，因此**任何**多余参数都拦下。
    unknown = [arg for arg in sys.argv[1:] if arg not in _GUI_FLAGS]
    if unknown:
        print(
            f"[错误] 无法识别的参数: {' '.join(unknown)}\n"
            "本入口只启动图形界面（可用 --selftest / --gui-smoke），不接受位置参数。\n"
            "命令行用法请改用:  python main.py --help\n"
            f"（版本 {__version__}）",
            file=sys.stderr,
        )
        raise SystemExit(2)
    gui_app.main()


if __name__ == "__main__":
    main()
