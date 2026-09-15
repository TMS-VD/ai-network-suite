# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置——**打包参数的单一来源**。

``build_exe.ps1`` 直接调用本文件（``pyinstaller NetConfigSuite.spec``），
因此打包参数只在这里定义一次，不再像从前那样在脚本与本文件里各写一份并逐渐漂移
（对应评估缺陷 F-41/F-50、需求 REQ-A-11）。

路径说明
--------
``SPECPATH`` 由 PyInstaller 在执行本文件时注入，指向本文件所在目录（即仓库根），
因此所有路径都由它推导，与当前工作目录无关。

资源打包目标必须是 ``resources``，与 :func:`ai_network_suite.paths.resource_dir`
在打包运行时的解析结果（``_MEIPASS/resources``）保持一致，否则定位失败。
"""

import os

from PyInstaller.utils.hooks import collect_data_files

ROOT = os.path.abspath(SPECPATH)
SRC = os.path.join(ROOT, "src")
RESOURCES = os.path.join(SRC, "ai_network_suite", "resources")
UNPACKET = os.path.join(ROOT, "tools", "unpacket")

# 资源：骨架、设备模板银行、兼容性夹具，统一映射到 exe 内的 resources/
# 注意：不再把 tests/fixtures 打进产物（REQ-D-13）；自检所需的兼容性夹具
# 已作为包资源置于 resources/fixtures/。
datas = [
    (RESOURCES, "resources"),
]
datas += collect_data_files("ttkbootstrap")

a = Analysis(
    [os.path.join(ROOT, "gui_app.py")],
    pathex=[SRC, UNPACKET],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "Decipher.pt_crypto",
        "Decipher.eax",
        "Decipher.twofish",
        "Decipher.cmac",
        "Decipher.ctr",
        "repacket",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="NetConfigSuite",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    # UPX 默认关闭：压缩会显著提高杀软误报率，且使构建结果依赖本机是否装了 UPX
    # （此前 upx=True 却未检测 UPX 是否存在，构建结果不可复现）。
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
