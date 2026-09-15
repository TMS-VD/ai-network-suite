# AI 网络拓扑一体化工具（ai-network-suite）

> 自然语言 → 高可用企业级网络拓扑（.pkt） + 每台设备的完整配置。
> 一句话工作流：**在 Cisco Packet Tracer 里直接打开生成好的拓扑，粘贴配套配置，即可演示真实网络。**

由三个子项目合并而成的最终项目：
- **01 ai-network-config-generator**：读拓扑 → 生成配置（历史版）
- **02 ai-topology-generator**：JSON → 带配置的 .pkt（历史版，逆向原型）
- **ai-network-topology-suite**：两功能整合的成品（本目录根）

## 功能

| 功能 | 说明 |
| --- | --- |
| **① 生成拓扑** | 自然语言 → LLM → 带配置的 .pkt：接入/核心三层架构、Server、防火墙、互联网、双上行冗余（EtherChannel）、自动布局。CPT 打开即用 |
| **② 生成配置指令** | 读取已有 .pkt/.xml → 每台设备完整 IOS 配置（含三层核心 SVI/DHCP 中继/NAT/回程路由/EtherChannel），复制粘贴即可 |
| 可视化面板 | ttkbootstrap 暗色现代风，两功能独立（不串联），场景模板、提供商预设、进度反馈、非阻塞报错 |

## 目录结构

```
ai-network-suite/
├── gui_app.py            # 可视化控制面板（主入口：python gui_app.py）
├── main.py               # CLI（--gen-topology 生成拓扑 / --topology 生成配置）
├── nlp_parser.py         # LLM 交互：拓扑规格生成 + 逐设备配置生成（含确定性兜底）
├── topology_builder.py   # spec → 带配置的 .pkt（模板银行 + 骨架克隆 + 独立物理槽）
├── topology_reader.py    # .pkt/.xml → LLM 可读拓扑摘要（兼容 6.1/8.2 格式）
├── topology_quality.py   # 防呆检查（环路/直连ISP/串联等）+ 确定性拓扑修复
├── topology_scenarios.py # 场景模板（中型公司/小型办公/校园网/数据中心）
├── api_providers.py      # API 提供商注册表（DeepSeek/OpenAI/Ollama…）
├── app_config.py         # config.json（自提供 API，便携）
├── cli_generator.py      # 快速模式（离线确定性生成）
├── models.py             # Pydantic 数据模型
├── collect_templates.py  # 从 CPT 8.2 文件扩充设备模板
├── build_exe.ps1         # 一键打包 + 自检 + GUI 冒烟
├── data/
│   ├── skeleton_82.pkt   # 骨架（真实 CPT 8.2 文件，容器模板）
│   └── templates/        # 设备模板银行（2960/3560/2811/PC/Server）
├── tools/unpacket/       # vendored Unpacket（.pkt 逆向解密/加密，MIT）
├── tests/                # unittest（89 项用例）
├── samples/              # 示例规格
└── legacy/               # 历史版本（01/02，仅本地参考，不入库）
```

## 快速开始

```powershell
# 1. 环境
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt

# 2. 配置 API（复制 .env.example 为 .env 填写；或 GUI 里填）
Copy-Item .env.example .env

# 3. 运行
.\.venv\Scripts\python gui_app.py                       # 可视化面板
.\.venv\Scripts\python main.py --gen-topology "搭建一个高可用的中型公司网络：2台接入交换机双上行到3560核心，核心接防火墙，防火墙接互联网，4台PC+1台Server（DHCP/DNS）" -o out/topo.pkt
.\.venv\Scripts\python main.py --topology out/topo.pkt --input "为全网生成完整配置"

# 4. 打包单文件 exe（免 Python，双击即用）
.\build_exe.ps1     # -> dist\NetConfigSuite.exe（含 selftest + gui-smoke 自动验证）
```

## 构建 Windows 单文件 exe

仓库只存源代码（构建产物不入库，这是标准做法），**exe 由你自己一键构建**，全程约 1~2 分钟。

**前提**：Windows 10/11 + Python 3.10+（安装时勾选 *Add python.exe to PATH*）。

```powershell
# 1. 克隆或进入本项目目录
git clone https://github.com/TMS-VD/ai-network-suite.git
cd ai-network-suite

# 2. 一键构建（自动创建虚拟环境 + 装依赖 + PyInstaller 打包 + 两级自检）
.\build_exe.ps1
```

构建成功后，产物在：

```
dist\NetConfigSuite.exe    ← 单文件，目标机无需安装 Python，双击即用
```

**脚本自动做了四件事**（不用手动操作）：
1. 缺少 `.venv` 时自动执行 `python -m venv .venv` 创建虚拟环境（需系统已装 Python 并在 PATH 中）
2. `pip install -r requirements.txt pyinstaller` —— 安装依赖
3. PyInstaller 单文件打包（内置设备模板银行与 .pkt 加解密库）
4. **两级自检**：`--selftest` 无界面验证核心链路（模板完整性 / 拓扑生成 / 配置往返），`--gui-smoke` 验证界面资源。
   自检报告中出现任一 `FAIL`，或报告未能生成，exe 都会以**非零退出码**结束，脚本随即红字报错并中止——防止"打出来的包是坏的"

**等价手动命令**（`build_exe.ps1` 是这些参数的单一来源，改这里请同步改脚本；下列命令**不包含**上述两级自检）：

```powershell
.\.venv\Scripts\pyinstaller --noconfirm --onefile --windowed --name NetConfigSuite `
  --paths tools/unpacket `
  --hidden-import Decipher.pt_crypto --hidden-import Decipher.eax `
  --hidden-import Decipher.twofish --hidden-import Decipher.cmac `
  --hidden-import Decipher.ctr `
  --collect-data ttkbootstrap `
  --add-data "tests/fixtures/sample_topology.pkt;fixtures" `
  --add-data "data/skeleton_82.pkt;data" `
  --add-data "data/templates;data/templates" `
  gui_app.py

# 打完包务必手动跑一次自检（脚本里是自动的）：
.\dist\NetConfigSuite.exe --selftest    # 退出码 0 才算通过
.\dist\NetConfigSuite.exe --gui-smoke   # 退出码 0 才算通过
```

> 说明：`--windowed` 表示无控制台窗口的图形程序；`--onefile` 产出单文件。
> exe 首次运行会在同目录生成 `config.json` 保存你填写的 API Key（仅本机，可随时删除）。

## 质量机制（工具层提质量，不依赖 LLM 自觉）

- **场景模板 + 提示词硬规则**：三层架构、内网设备禁连 ISP、双上行不串联、Server 必配 DHCP/DNS、EtherChannel、回程路由
- **确定性修复层** `sanitize_topology`：LLM 布错线也会被代码纠正（防环路、主机改接）
- **确定性配置兜底**：ISP 默认路由自动补、Server/PC 输出 CPT 图形界面配置步骤（字段精确对应）
- **防呆检查**：输出架构质量建议（缺核心层/串联/单点/直连ISP/缺服务器）
- **打包自检**：模板银行完整性、Server/3560 构建、GUI 冒烟——防止打包回归

## 关键实现细节（踩坑记录）

- `.pkt` 加密/混淆：vendored Unpacket（Twofish-EAX + qCompress），仅支持 8.2.0.0162 格式重加密；CPT 自带样例为 8.2.1 内部格式不可用
- 设备模板必须与骨架同代（8.2.0）；跨文件模板需归一化容器/物理路径引用
- **每台设备独立物理槽 UUID + PHYSICALWORKSPACE NODE**：否则 CPT 保存后重开崩溃（corrupted Physical Workspace data）
- 空元素须写成显式开闭对（自闭合 `<A/>` 会被判 Incompatible）；链接须克隆真实 LINK 模板（完整 CABLE 字段）

## 测试与验证

```powershell
.\.venv\Scripts\python -m unittest discover tests -v
```

覆盖：拓扑规格解析、端口修正、确定性修复/兜底、spec→.pkt 往返、解密、8.2 格式连接解析、模板银行、GUI 双功能独立性、物理槽唯一性等。

## 从 GitHub 获取

```powershell
git clone https://github.com/TMS-VD/ai-network-suite.git
cd ai-network-suite
# 首次使用：见上方"快速开始"（装依赖 -> 配 API -> 运行；要 exe 见"构建 Windows 单文件 exe"）
```

- 运行：`python gui_app.py`（或 `python main.py --help` 看 CLI 用法）
- 要免 Python 的 exe：`.\build_exe.ps1`（详见"构建 Windows 单文件 exe"）
- 反馈问题 / 建议：GitHub Issues

## 许可

本项目采用 **Apache License 2.0** —— 见 [`LICENSE`](LICENSE)。

```
Copyright 2026 TMS-VD

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
```

本项目的 NOTICE 见 [`NOTICE`](NOTICE)。项目再分发若干第三方组件（vendored 源码、随 exe 打包的依赖、CPT 派生素材），
其来源、版本、许可与版权人集中声明于 **[`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md)**，其中包括：

| 组件 | 许可 | 版权 |
| --- | --- | --- |
| [Unpacket](https://github.com/Punkcake21/Unpacket)（`tools/unpacket/`） | MIT | © 2026 Punkcake21 |
| Twofish 纯 Python 实现（`tools/unpacket/Decipher/twofish.py`） | 依源文件头部授权声明 | Bjorn Edstrom (2007)，派生自 Dr Brian Gladman (1999) |
| Cisco Packet Tracer 设备/拓扑派生素材（`data/`） | — | Cisco Systems, Inc.（商标） |

### 商标与非关联声明

> Cisco Packet Tracer and all related trademarks are the property of Cisco Systems, Inc.
> This project is not affiliated with, authorized, sponsored, or endorsed by Cisco Systems, Inc.
>
> 本项目为独立开发的辅助工具，与 Cisco Systems, Inc. 无任何隶属、授权、赞助或背书关系；
> 相关资源仅用于教育、研究与互操作性目的。
