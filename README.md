# AI 网络拓扑一体化工具

> **自然语言 → 高可用企业级网络拓扑（`.pkt`）+ 每台设备的完整 Cisco IOS 配置。**
> 在 Cisco Packet Tracer 中直接打开生成好的拓扑，粘贴配套配置，即可演示真实网络。

[![CI](https://github.com/TMS-VD/ai-network-suite/actions/workflows/ci.yml/badge.svg)](https://github.com/TMS-VD/ai-network-suite/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-blue.svg)](pyproject.toml)
[![Tests](https://img.shields.io/badge/tests-620-brightgreen.svg)](tests/)
[![Ruff](https://img.shields.io/badge/lint-ruff-261230.svg)](https://github.com/astral-sh/ruff)
[![mypy](https://img.shields.io/badge/types-mypy-blue.svg)](https://mypy-lang.org/)

**版本**：0.3.0 · 详见 [CHANGELOG](CHANGELOG.md) — 0.2.0 为面向企业审核级的工程化升级，
包含**项目结构变更**，升级前请阅读其中的 `BREAKING` 段；0.2.1 / 0.2.2 是交付前对抗式复核的
修复版本（门禁真实化、脱敏与解压炸弹防护、端口/自环等数据完整性、打包挂死、界面与文档声明校正）。
0.3.0 是**功能版**：设备库 6 → **52 个型号**、连接方式扩到**六种介质**（已在真实 CPT 中
打开成功）、两个功能都有了内置提示词预设，并把这十六轮踩过的坑按
**问题 → 原因 → 解决** 重写进 `CHANGELOG.md`。

---

## 目录

- [这是什么](#这是什么)
- [核心特性](#核心特性)
- [界面](#界面)
- [架构](#架构)
- [环境要求与兼容性](#环境要求与兼容性)
- [快速开始](#快速开始)
- [使用方式](#使用方式)
- [配置文件位置](#配置文件位置)
- [项目结构](#项目结构)
- [构建单文件 exe](#构建单文件-exe)
- [质量机制](#质量机制)
- [测试与质量门禁](#测试与质量门禁)
- [扩充设备模板](#扩充设备模板)
- [故障排查](#故障排查)
- [路线图](#路线图)
- [参与贡献](#参与贡献)
- [许可](#许可)
- [致谢](#致谢)

---

## 这是什么

网络实验与教学里最耗时的一步，往往不是"想清楚拓扑"，而是"把拓扑在
Cisco Packet Tracer 里摆出来、再把每台设备的配置敲进去"。
本项目把这两步自动化：

1. 用中文描述你想要的网络（例如"搭建一个高可用的中型公司网络：2 台接入交换机
   双上行到 3560 核心，核心接防火墙，防火墙接互联网，4 台 PC + 1 台 Server"）；
2. 程序调用大模型产出**结构化拓扑规格**，再用**确定性代码**把它变成可被 Packet
   Tracer 打开的 `.pkt`（含设备、连线、已注入的 running-config、自动排布的布局）；
3. 或者反过来，读入一个已有 `.pkt`，为每台设备生成可直接粘贴的完整 IOS 配置。

**设计立场**：大模型负责"想法"，代码负责"正确性"。凡是可以确定的事情
（布局、防环路、端口合法性、默认路由兜底）都由代码完成，不依赖模型的自觉。

---

## 核心特性

| 能力 | 说明 |
| --- | --- |
| **① 生成拓扑** | 自然语言 → LLM → 带配置的 `.pkt`。支持三层架构、防火墙、互联网出口、双上行冗余（EtherChannel）、Server（DHCP/DNS） |
| **② 生成配置** | 读取已有 `.pkt` / `.xml` → 每台设备的完整 IOS 配置（SVI / DHCP 中继 / NAT / 回程路由 / EtherChannel），复制即用 |
| **分层自动布局** | 按互联网 → 防火墙 → 核心 → 汇聚 → 接入 → 主机的网络层次自动排布，父设备居中于其子设备之上；可切换布局策略 |
| **确定性兜底** | 即使模型布错线，代码也会纠正（移除接入交换机互环、把违规主机改接接入交换机、补默认路由） |
| **可视化面板** | ttkbootstrap 暗色界面；两个功能相互独立（不串联、互不阻塞）；场景模板与配置需求预设、多 API 提供商、进度反馈 |
| **可分发** | PyInstaller 单文件 exe，目标机免装 Python；API Key 由使用者自备 |

### 布局改进的实测结果

0.2.0 之前，布局逻辑只有两行、按数组下标摆 3 列网格，与网络逻辑结构无关。
现在改为分层布局（`layout.py`）。下图为**同一份拓扑规格**在两种策略下的坐标示意
（由 `layout` 引擎产出的真实坐标渲染，非 CPT 截图，因此可复现）：

![旧网格与分层布局对比](docs/images/layout-comparison.png)

*由 `scripts/make_layout_comparison.py` 生成：用**同一份拓扑规格**分别跑两种布局策略，
图上的交叉数/同层 y 极差等指标由 `layout` 引擎现场计算（因此图与引擎不会脱节）。*

标准三层场景（10 设备 / 11 链路，双上行）实测：

| 指标 | 旧网格 | 分层布局 |
| --- | --- | --- |
| 直线连线交叉数 | **5** | **0** |
| 父设备居中对齐偏差<sup>①</sup> | 466.7 px | **≤0.05 px** |
| 同层 y 极差<sup>②</sup> | 440 px | **0 px** |
| 设备重叠 | 0 | 0 |

> ① **父设备居中对齐偏差** = 各「有下挂设备」的设备，其 x 与全部子设备 x 重心之差的
> 最大值。这是分层布局**新增**的性质，旧网格不具备；表中的 466.7 px 是把旧坐标
> 代入同一指标算出的结果。分层布局下该偏差为**取整误差级别**——布局按精确值计算，
> 最后统一保留一位小数，故实测约 0.03 px（远小于设备图标尺寸，视觉上即"严格居中"）。
>
> ② **同层 y 极差** = 同一层级内 y 坐标的极差。0 表示同层严格共线；
> 旧网格下"同一层级"的设备被分散在 440 px 的纵向范围内（即 ISP/防火墙/核心被压平
> 到一起、主机被拆散）。
>
> **不做的承诺**：分层布局不保证"每台子设备都紧贴父设备正下方"。当父设备下挂较多
> 子设备时会向两侧展开，最外侧子设备与父设备的水平距离可达数百像素——这是正常的
> 树形排布。同样，"需要人工拖动多少台设备"是主观感受，本项目**不把它作为指标**；
> 可验证的是上表这些机械性成因（交叉、层级压平、兄弟散落）已被消除。

三个基准场景的交叉数（断言见 [`tests/test_layout.py`](tests/test_layout.py)）：

| 场景 | 旧网格 | 分层布局 | 可达下界 |
| --- | --- | --- | --- |
| 中型公司（树状） | 5 | **0** | 0 |
| 校园网（树状） | 2 | **0** | 0 |
| 数据中心（核心-汇聚 2×2 全互联） | 2 | **1** | **1**（该拓扑在分层直线画法下的固有下界） |

链路还会**按语义着色**，让"哪条是公网、哪条是上联、哪条是接入"一眼可辨：
公网段（红）、防火墙段（橙）、服务器接入（紫）、核心-接入上联（蓝）、接入-主机（绿）。

---

## 界面

![可视化面板](docs/images/gui-main.png)

*由当前代码实际渲染后截图（`docs/images/gui-main.png`，2026-09），可复现生成：
`python scripts/screenshot_gui.py`（用产品入口建窗，并以 Win32 `PrintWindow` 只抓本窗口，
不会把使用者的其它窗口拍进去）。*

界面分两个相互独立的区域（各自有独立的忙碌状态与进度，一个在跑时另一个仍可操作）：

- **① 生成拓扑**：场景模板 → 需求描述 → 输出路径 → **布局策略** → 生成
- **② 生成配置指令**：配置模板 → 拓扑文件 → 配置需求 → 生成 → 可按设备导出 `.txt`
- 顶部为两个功能共用的 **AI 接口设置**（提供商预设 / 模型 / 服务地址 / API Key）

---

## 架构

```mermaid
flowchart TB
    subgraph input["输入"]
        NL["自然语言需求<br/>（或场景模板）"]
        PKT["已有 .pkt / .xml 拓扑"]
    end

    subgraph llm["LLM 层"]
        CLIENT["llm 客户端<br/>重试 / 退避 / 截断检测<br/>JSON 稳健解析"]
    end

    subgraph domain["领域与质量层"]
        ROLES["roles<br/>设备角色识别"]
        QUALITY["topology_quality<br/>防呆检查 + 确定性修复"]
    end

    subgraph layoutl["布局层"]
        LAYOUT["layout<br/>分层 / 降交叉 / 对齐"]
    end

    subgraph pktl[".pkt 层"]
        CRYPTO["pkt_crypto<br/>加解密桥"]
        BUILDER["topology_builder<br/>模板银行 + 骨架克隆"]
        READER["topology_reader<br/>解析为拓扑摘要"]
    end

    subgraph res["资源"]
        SKEL["骨架 skeleton_82.pkt<br/>（真实 CPT 8.2）"]
        TPL["设备模板银行"]
        VENDOR["vendored Unpacket<br/>Twofish-EAX + qCompress"]
    end

    NL --> CLIENT --> QUALITY --> LAYOUT --> BUILDER
    ROLES --> QUALITY
    ROLES --> LAYOUT
    SKEL --> BUILDER
    TPL --> BUILDER
    CRYPTO --> BUILDER
    CRYPTO --> READER
    VENDOR --> CRYPTO
    PKT --> READER --> CLIENT
    BUILDER --> OUT["带配置的 .pkt"]
    CLIENT --> CFGOUT["逐设备 IOS 配置"]
```

**两条互不依赖的链路：**

- **生成拓扑**：自然语言 → LLM 产出规格 JSON → 确定性修复 → 分层布局 → 克隆模板重建
  `DEVICES`/`LINKS` → 加密回写 `.pkt`
- **生成配置**：`.pkt` → 解密 → 解析为紧凑拓扑摘要 → LLM 产出逐设备配置 → 确定性兜底补全

两条链路共用 `roles`（角色判定唯一来源）与 `pipeline`（业务序列唯一实现），
CLI 与 GUI 都只是对它们的薄封装。

---

## 环境要求与兼容性

| 项 | 要求 |
| --- | --- |
| 操作系统 | Windows 10 / 11（打包脚本与 GUI 面向 Windows；核心库为纯 Python） |
| Python | **3.10 / 3.11 / 3.12**（CI 三个版本均验证） |
| Cisco Packet Tracer | **8.2.0.0162 内部格式**——生成的 `.pkt` 在该格式下测试通过（含保存后重开） |
| 网络 | 需要访问你配置的 LLM API 端点（离线快速模式除外） |
| LLM API | DeepSeek 官方端点，或任何 OpenAI 兼容端点（GUI 内置多个提供商预设） |

### 兼容性边界（重要）

> **`.pkt` 的加解密与格式版本强绑定。** 本项目仅支持 **8.2.0.0162** 内部格式的重加密。
> CPT 自带样例文件属 8.2.1 的另一内部格式，**不可用于重打包**。
> 若你用其它版本的 CPT 保存设备模板，需要该版本恰好与骨架同代，否则生成的拓扑可能无法打开。
>
> 这是格式层的硬约束，不是可以通过配置绕开的问题。

---

## 快速开始

### 方式一：源码运行（推荐用于开发与验证）

```powershell
git clone https://github.com/TMS-VD/ai-network-suite.git
cd ai-network-suite

# 1) 创建虚拟环境（需要 Python 3.10+，安装时勾选 Add python.exe to PATH）
python -m venv .venv

# 2) 可编辑安装本包与开发依赖
.\.venv\Scripts\python -m pip install --upgrade pip setuptools wheel
.\.venv\Scripts\python -m pip install -e ".[dev]"

# 3) 配置 API（也可跳过，直接启动 GUI 在界面里填）
Copy-Item .env.example .env
notepad .env          # 填入 DEEPSEEK_API_KEY

# 4) 运行
.\.venv\Scripts\python gui_app.py            # 可视化面板
.\.venv\Scripts\python main.py --help        # 命令行用法
```

### 方式二：直接使用 exe（免装 Python）

从 [Releases](https://github.com/TMS-VD/ai-network-suite/releases) 下载
`NetConfigSuite.exe`，双击运行即可。或自行构建（见[构建单文件 exe](#构建单文件-exe)）。

exe 运行时会从同目录的 `config.json` 读取配置；该文件在你在界面里点「保存配置」
（或走一次生成流程）之后才会被创建，内容是明文 API Key
（仅本机、可随时删除；详见 [SECURITY.md](SECURITY.md)）。

### 第一次跑通建议

没有 API Key 也能验证程序本身是否正常——用离线快速模式：

```powershell
.\.venv\Scripts\python main.py --offline --input "两台PC连到交换机，划分VLAN 10"
```

---

## 使用方式

### 可视化面板

```powershell
.\.venv\Scripts\python gui_app.py
```

界面分两个相互独立的功能区（互不串联、各自有独立的状态与进度）：

- **① 生成拓扑**：选场景模板（或自己写需求）→ 选布局策略 → 选输出路径 → 生成
- **② 生成配置指令**：选配置模板（或自己写需求）→ 选拓扑文件 → 生成 → 可"导出配置 .txt（按设备）"
- **需求留空时两者行为不同（有意如此）**：① 会提示"请输入拓扑需求描述"并拦下
  （空需求生成拓扑没有意义）；② 自动改用**内置默认提示词**，让模型直接读取拓扑
  自行判断最佳配置，且这句默认词会填进输入框——看得见、改得动

两个功能区各有独立的忙碌标志：一个在跑时另一个仍可操作。

### 命令行

```powershell
# ① 自然语言 -> 带配置的 .pkt
.\.venv\Scripts\python main.py --gen-topology "搭建一个高可用的中型公司网络：2台接入交换机双上行到3560核心，核心接防火墙，防火墙接互联网，4台PC+1台Server（DHCP/DNS）" -o out/topo.pkt

# ② 读取拓扑 -> 为该拓扑生成完整配置
.\.venv\Scripts\python main.py --topology out/topo.pkt --input "为全网生成完整配置"

# ② 省略 --input 时使用内置默认配置需求（让模型自行判断最佳配置）
.\.venv\Scripts\python main.py --topology out/topo.pkt

# 离线快速模式（不调用 API，用于自检与体验）
.\.venv\Scripts\python main.py --offline --input "两台PC连到交换机"
```

**布局相关参数**（仅对 ① 生效）：

```powershell
--layout {hierarchical,grid}   # 默认 hierarchical（符合网络层次）；grid 为旧版 3 列网格
--h-spacing 200                # 同层最小水平间距（px）
--v-spacing 160                # 层间垂直间距（px）
```

安装为包后也可使用控制台入口（与上面的命令等价）：

```powershell
ai-network-suite --help          # 命令行
ai-network-suite-gui             # 可视化面板
```

### 读拓扑 → 生成配置的注意事项

- 支持 `.pkt`（8.2.0.0162）与明文 `.xml`。
- 非网络设备（如配电设备）会被自动标注并排除出配置生成。
- 生成结果是**逐设备的完整 running-config**，直接粘贴进 CPT 设备的 CLI 即可。

---

## 配置文件位置

配置文件的解析规则（`paths.py`，环境变量 `AI_NETWORK_SUITE_CONFIG_DIR` 可覆盖）：

| 运行方式 | `config.json` 默认位置 |
| --- | --- |
| 打包运行（exe） | **exe 同目录**（便携：拷走 exe 即带走配置） |
| 源码运行 | **仓库根目录** |
| 设置 `AI_NETWORK_SUITE_CONFIG_DIR` | 该目录 |

配置优先级：`config.json` > 环境变量 > `.env` > 内置默认值。

其它可选环境变量：

| 变量 | 作用 | 默认 |
| --- | --- | --- |
| `AI_NETWORK_SUITE_LOG_LEVEL` | 日志级别 | `INFO` |
| `AI_NETWORK_SUITE_LOG_FILE` | 日志文件路径 | 打包运行自动落到 exe 同目录；源码运行输出到终端 |
| `AI_NETWORK_SUITE_CONFIG_DIR` | `config.json` 所在目录 | 见上表 |

---

## 项目结构

```
ai-network-suite/
├── src/ai_network_suite/          # 包源码（唯一实现所在）
│   ├── __init__.py                # 版本号
│   ├── __main__.py                # python -m ai_network_suite
│   ├── paths.py                   # 资源/数据目录解析（唯一入口）
│   ├── app_config.py              # config.json 读写（原子写入）
│   ├── logging_setup.py           # 日志与密钥脱敏
│   ├── xml_safe.py                # 安全 XML 解析（defusedxml）
│   ├── spec_contract.py           # 拓扑规格结构契约（畸形输入 → 带定位的报错）
│   ├── roles.py                   # 设备角色识别（唯一来源）
│   ├── layout.py                  # 分层布局引擎
│   ├── topology_builder.py        # 规格 -> .pkt
│   ├── topology_reader.py         # .pkt -> 拓扑摘要
│   ├── topology_quality.py        # 防呆检查 + 确定性修复
│   ├── pkt_crypto.py              # .pkt 加解密桥
│   ├── _vendor.py                 # vendored Unpacket 导入桥
│   ├── nlp_parser.py              # LLM 交互（重试/截断检测/JSON 稳健解析）
│   ├── pipeline.py                # 业务序列（CLI 与 GUI 共用）
│   ├── cli_generator.py           # 离线 CLI 配置生成
│   ├── api_providers.py           # API 提供商注册表
│   ├── capabilities.py            # 设备类别与端口命名的唯一真源
│   ├── models.py                  # Pydantic 数据模型
│   ├── topology_scenarios.py      # 场景模板（功能①）
│   ├── config_scenarios.py        # 配置需求预设 + 内置默认提示词（功能②）
│   ├── gui_app.py                 # 可视化面板 + 自检模式
│   ├── main.py                    # 命令行入口
│   ├── collect_templates.py       # 模板收集工具
│   └── resources/                 # 运行时资源（随包分发）
│       ├── skeleton_82.pkt        # CPT 8.2 骨架
│       ├── templates/             # 设备模板银行
│       └── fixtures/              # 兼容性夹具（自造拓扑 + 真实 .pkt 加密容器，自检用）
├── tests/                         # 620 项测试
├── scripts/                       # 可复现截图 + 只读目录验证脚本
├── tools/unpacket/                # vendored Unpacket（MIT，未修改）
├── docs/                          # 详细文档
├── samples/                       # 示例规格
├── gui_app.py / main.py           # 根目录薄启动脚本（保持既有用法）
├── pyproject.toml                 # 包元数据与工具配置（依赖的唯一来源）
├── NetConfigSuite.spec            # PyInstaller 配置（打包参数的唯一来源）
├── build_exe.ps1                  # 一键构建 + 两级自检
└── .github/                       # CI 与 issue/PR 模板
```

更详细的文件说明见 [`docs/FILES.md`](docs/FILES.md)。

> **关于根目录的 `gui_app.py` / `main.py`**：它们只是薄启动脚本（不含业务逻辑），
> 存在的目的是让 `python gui_app.py` 这类既有用法继续可用，
> 等价于 `python -m ai_network_suite`。

---

## 构建单文件 exe

仓库只存源代码（构建产物不入库）。exe 由你一键构建，全程约 1~2 分钟。

**前提**：Windows 10/11 + Python 3.10+（安装时勾选 *Add python.exe to PATH*）。

```powershell
git clone https://github.com/TMS-VD/ai-network-suite.git
cd ai-network-suite
.\build_exe.ps1
```

产物：`dist\NetConfigSuite.exe`（单文件，目标机无需安装 Python）

**脚本做的事情**：

1. 缺少 `.venv` 时**自动创建**虚拟环境
2. `pip install -e . pyinstaller` 安装依赖与打包工具
3. 按 `NetConfigSuite.spec` 打包（**该文件是打包参数的唯一来源**）
4. **两级自检**（`--selftest` 共 10 项检查）：
   - `--selftest`：无界面验证核心链路，共 10 项——API 提供商、模型列表、拓扑生成、
     模板银行完整性、Server 与三层交换机、**分层布局（交叉数=0 且无重叠）**、
     离线 CLI 生成、拓扑解密、**XML 实体防御（XXE 必须被拒绝）**、配置读写往返
   - `--gui-smoke`：验证窗口与主题资源（窗口可映射、输出区已渲染）
   - 自检报告中出现任一 `FAIL` 时，exe 以**非零退出码**结束；
     报告缺失或未包含 `RESULT=PASS` 时，脚本同样红字报错并**中止构建**；
     自检/冒烟进程超过 300 秒未退出（例如模态错误框挂死）时被强制结束并判失败

**等价手动命令**（不包含两级自检；`NetConfigSuite.spec` 才是参数的单一来源）：

```powershell
.\.venv\Scripts\python -m pip install -e . pyinstaller
.\.venv\Scripts\pyinstaller --noconfirm NetConfigSuite.spec

# 打完包务必手动跑一次自检。
# 注意：exe 是 GUI 子系统产物（console=False），**不能**直接 `& .\dist\...exe --selftest`——
# PowerShell 不会等待它，命令立刻返回、没有任何输出，退出码也为空（三轮+五轮复核实测约 0.2 s 返回）。
# 必须用 Start-Process 显式等待，再读报告文件：
(Start-Process .\dist\NetConfigSuite.exe -ArgumentList --selftest -PassThru -Wait).ExitCode  # 0 才算通过
Get-Content .\dist\selftest.txt | Select-Object -Last 3
(Start-Process .\dist\NetConfigSuite.exe -ArgumentList --gui-smoke -PassThru -Wait).ExitCode  # 0 才算通过
Get-Content .\dist\gui_smoke.txt

# 发布前建议再验一次"exe 放在不可写目录"的场景（真实 ACL，会自行恢复）：
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify_readonly_exe.ps1
```

---

## 质量机制

核心思路：**凡能确定性完成的事，就不交给模型。**

- **提示词硬规则**：三层架构、内网设备禁连 ISP、双上行不串联、Server 必配 DHCP/DNS、
  EtherChannel、回程路由
- **确定性修复层** `sanitize_topology`：模型布错线也会被代码纠正（防环路、主机改接）
- **确定性配置兜底**：ISP 默认路由自动补、Server/PC 输出 CPT 图形界面配置步骤
- **防呆质量检查** `check_topology_quality`：缺核心层 / 串联 / 单点 / 直连 ISP / 缺服务器
- **端口白名单校验**：非法端口自动修正并给出告警
- **分层布局**：不依赖模型输出坐标，全部由代码计算
- **XML 加固**：外部拓扑文件经 `defusedxml` 解析，拒绝实体膨胀与外部实体
- **日志脱敏**：所有日志出口抹掉 `sk-*` / `Bearer` / `api_key` 形态的密钥
- **传输层韧性**：429/5xx/超时自动指数退避重试；输出被 `max_tokens` 截断时给出明确错误

---

## 测试与质量门禁

```powershell
.\.venv\Scripts\python -m pytest --cov          # 测试 + 覆盖率
.\.venv\Scripts\python scripts/check_doc_numbers.py  # 文档里的覆盖率数字必须等于实测值
.\.venv\Scripts\python scripts/mutation_check.py      # 防线变异复验：每个被点名的防线都要能被用例杀死
.\.venv\Scripts\python -m unittest discover tests   # 等价的 unittest 入口

.\.venv\Scripts\ruff check .                    # 静态检查
.\.venv\Scripts\ruff format --check .           # 格式检查
.\.venv\Scripts\mypy src/ai_network_suite       # 类型检查
```

**当前状态**：620 项测试通过 · 整体覆盖率 89%（门禁阈值 80%，低于即失败）· ruff 全绿 ·
ruff format 全绿 · mypy 23 个源文件零错误。

覆盖内容包括：拓扑规格解析与端口修正、确定性修复与兜底、spec→`.pkt` 往返、
8.2 格式连接解析、模板银行、物理槽唯一性、**布局引擎（3 个基准场景 + 边界场景）**、
**XML 加固与密钥脱敏**、**HTTP 重试与截断检测**、GUI 双功能独立性与安全消毒。

CI（[`.github/workflows/ci.yml`](.github/workflows/ci.yml)）在
**ubuntu-latest 与 windows-latest × Python 3.10/3.11/3.12** 上执行同样四项检查
（外加"文档覆盖率 vs 实测"这一步）。
GUI 测试在无图形显示环境下自动跳过，因此 Linux runner 也能跑完整套件。

---

## 扩充设备模板

模板银行（`src/ai_network_suite/resources/templates/`）决定"能生成哪些设备型号"，
当前 **52 个模板 / 10 个设备类别**（交换机、路由器、防火墙、无线控制器、AP、
无线路由器、集线器、中继器、主机、服务器，以及同轴/电话线设备）。

**先看类别，再看型号**：一个 CPT 设备能不能用，取决于它有没有**可接链路的口**
（骨架的电缆模板原本只有铜缆直通，第十五轮起支持直通/交叉/串口/同轴/电话线/光纤）。
无线口、蓝牙口不是链路端点——设备库 192 台设备里有 149 个这样的端口，它们不会得到
端口名，也不该进模板银行。`SMARTPHONE-PT` / `TabletPC-PT` 就是因此被剔除的
（可用端口 0 个）。

要加入新型号：

1. 用与骨架**同代**的 CPT 搭一个只含目标设备的最小拓扑并保存为 `.pkt`
2. 运行收集工具：

```powershell
.\.venv\Scripts\python -m ai_network_suite.collect_templates 你的文件.pkt
# 等价：python -m ai_network_suite.collect_templates 你的文件.pkt --out <输出目录>
```

3. 生成的 `resources/templates/<型号>.xml` 会被自动纳入模板银行
4. **登记型号**（否则提示词不会推荐它、`canonical_model` 也归一不了它）：
   * 在 `roles.MODEL_CATALOG` 加一行 `"型号": ("类别", "层级", 端口数, ("别名",))`
   * 若它属于**新类别**，在 `capabilities.DEVICE_CLASSES` 与 `capabilities.DEVICE_CLASS`
     各加一行——端口语法、兜底白名单、默认口、端口上限、布局层级全部自动跟上
   * **别名只写"完整写法"**：两三个字母的缩写（`ap`/`asa`）会与别的规范名共用前缀，
     落进包含式回退就可能命中另一台设备（第十四轮 `AccessPoint-PT` 被解成
     `AccessPoint-PT-A` 就是这个机制）

> 若生成时提示"缺少某型号模板"，程序会跳过该设备并给出提示，不会中断整体流程。

> **端口名是推定的，不是实测的**：`.pkt` 文件里**不存端口名**（只有 `<PORT><TYPE>`
> 电气类型），端口名由 CPT 打开文件时自己推导。交换机的 `FastEthernet0/1`、
> 路由器的 `FastEthernet0/0`、主机的 `FastEthernet0` 已用真实 `.pkt` 里写入的链路
> 端口名验证；防火墙 `Ethernet0/0`、AP `FastEthernet0` 等按真机 IOS 命名惯例推定
> （见 `capabilities.PORT_NAME_EVIDENCE`）。**若在 CPT 里发现端口名不对，
> 那就是这里要改的一行。**

---

## 故障排查

### 生成的 `.pkt` 在 CPT 里打不开

1. 先确认产物本身没坏：

   ```powershell
   (Start-Process .\dist\NetConfigSuite.exe -ArgumentList --selftest -PassThru -Wait).ExitCode
   Get-Content .\dist\selftest.txt | Select-Object -Last 5
   ```

   退出码非 0 说明是打包产物的问题，请把完整输出附到 issue 里。
   （`exit` 码为 0 但 `RESULT=FAIL` 同样算失败；报告文件才是最终判据。）

2. 确认 CPT 版本为 **8.2.x**。9.x 的 CPT 可能无法读取 8.2.0 格式文件。
3. 若提示 *Incompatible*：通常意味着使用了未经实证的格式取值。
   请附上你的需求描述与操作步骤。

### 布局不符合我的预期

- 确认没有使用 `--layout grid`（旧版 3 列网格）。
- 布局依据**设备名称与型号**判断角色，例如 `CoreSW`/`3560-24PS` 会被识别为核心，
  `AggSW1`/`汇聚交换机` 为汇聚，`FW1`/`防火墙` 为防火墙，`ISP1` 为出口。
  名称起得越符合惯例，分层越准。
- 想让某类设备更靠上/靠下：改名即可。也可以用 `--h-spacing` / `--v-spacing` 调整疏密。

### 报错"未配置 DEEPSEEK_API_KEY"但我明明填了

- 检查 `.env` 里是否仍是占位符。`.env.example` 的模板**刻意留空**，
  因为填了占位符会让程序以为"已配置"，从而绕过该提示直接撞上鉴权失败。
- 检查 GUI 是否已"保存配置"，以及 `config.json` 的实际位置（见[配置文件位置](#配置文件位置)）。

### 生成很慢 / 一直转圈

- 大拓扑（多 VLAN + 多设备）的配置生成可能超过 3 分钟，界面会给出慢速提示，**不会卡死**。
- 报错会显示在输出区，不会静默失败。
- 网络不稳时，429/5xx 会自动重试（1s/2s/4s 退避）。若最终失败，错误信息会附带配置诊断建议。

### 想在没有 API Key 的情况下验证程序

```powershell
.\.venv\Scripts\python main.py --offline --input "两台PC连到交换机，划分VLAN 10"
(Start-Process .\dist\NetConfigSuite.exe -ArgumentList --selftest -PassThru -Wait).ExitCode
```

### 日志在哪

- 源码运行：终端输出（设置 `AI_NETWORK_SUITE_LOG_LEVEL=DEBUG` 看细节）
- 打包运行：exe 同目录的 `ai-network-suite.log`

日志中的 API Key 已自动脱敏，但贴到公开 issue 前仍请自行检查一遍。

---

## 路线图

### 已完成（0.2.0）

- [x] 迁移为 `src/` 布局可安装包 + `pyproject.toml`
- [x] 分层拓扑布局引擎（连线交叉 5 → 0，父子严格对齐）
- [x] 打包参数单一来源（`.spec` 入库）+ 自检门禁真实生效
- [x] CI（2 OS × 3 Python）+ ruff + mypy + 覆盖率门禁（`fail_under = 80`）
- [x] XML 加固 / 日志脱敏 / 路径消毒 / LLM 重试
- [x] 开源治理文件（Apache-2.0、NOTICE、第三方声明、贡献指南等）

### 计划中

- [x] **连接方式可选**（第十五、十六轮）：spec 的每条链路可带 `cable` 字段，支持
      `straight`（直通）/ `cross`（交叉）/ `serial`（串口，含 DCE/DTE）/ `coaxial`（同轴）/
      `phone`（电话线）/ `fiber`（光纤）。结构不是猜的，而是有**目标格式的样本**：
      安装目录 `saves/` 下 238 个 Cisco 自带拓扑、800 条链路的实测统计
      （`eCrossOver` 144 条 …），加上用户在 CPT 里亲手连出、保存后交回来的
      `设备库/connections.pkt`（串口/同轴/电话线/光纤各一条，8.2 格式）。
      * **判据是"这个格式有没有样本"**，不是"官方有没有这种连接方式"：串口有 58 条样本
        但全在 6.1 格式里，照它拼出来的 8.2 文件 CPT 直接判为不兼容（实测两次）。
        所以 `octal`/`iot`/`usb` 仍明确不支持，并给出**带原因的拒绝**而不是"不认识"。
      * **非铜缆介质不写 `CABLE/TYPE`**：因为只有铜缆以太网有两种物理线；
        串口/同轴/电话线/光纤在 CPT 里各只有一种线，官方数据里这个元素**根本不存在**。
      * **端口名以实测为准**：`.pkt` 只存电气类型不存端口名，CPT 按插槽布局自己推名字，
        所以无法反解。用户确认过的名字（如 `1841` 的三段式 `Serial0/0/0`、
        `Switch-PT` 的 `FastEthernet4/1`）登记在 `capabilities.MODEL_PORT_NAMES`，
        未实测的型号**不猜**，宁可由"端口必须存在"守卫拦下也不写不存在的名字。
      * **不写 `cable` 时行为与历轮完全一致**（铜缆直通），不引入回归。
- [x] **两个功能的内置提示词预设**（第十七轮）：功能① 场景模板 4 → **8 个真实场景**
      （新增单臂路由 / 中型园区网 / 企业边界 + DMZ / 双出口冗余），功能② 新增
      `config_scenarios.py`（**6 个配置预设** + 内置默认提示词），GUI 新增「配置模板」下拉框，
      选中即填充、仍可编辑。**空需求时两个功能有意不同**：① 继续拦截（用户原话"这是无意义的
      生成"），② 自动改用默认提示词让模型直接读取拓扑自行判断最佳配置，并把这句默认词
      **填回输入框**（看得见、改得动）；CLI 的 `--topology` 不带 `--input` 走**同一份**默认词。
- [x] 覆盖率阈值写入配置强制（`fail_under = 80`；当前整体覆盖率 89%、`cli_generator` 100%、布局引擎 99%），分模块 ≥90% 由 `test_repo_hygiene.py` 的聚焦子集覆盖率断言锁定
- [x] 界面截图可复现生成（`scripts/screenshot_gui.py`）与英文文档（[`README.en.md`](README.en.md)）
- [ ] 更多设备型号模板（**同轴/电话线类**：Cell-Tower、TV、Home-VoIP 等）——
      连接方式已支持（`coaxial`/`phone`），`Cable/DSL Modem`、`CoAxialSplitter`、
      `Analog-Phone` 已入库（52 个型号），其余缺的是可用链路端口
- [ ] **无线链路**（`eAccessPointWireless*`）：无线端口已能识别，但不会为它写链路——
      那需要无线链路的模板，光有端口名不够
- [ ] 布局策略扩展（正交连线、层次压缩）

---

## 参与贡献

欢迎提交 issue 与 PR。**提交前请务必阅读 [`CONTRIBUTING.md`](CONTRIBUTING.md)**，
其中列出了必须通过的本地门禁，以及若干**不可破坏的 `.pkt` 格式约束**
（违反会导致生成的拓扑无法在 Packet Tracer 中打开）。

- 缺陷报告 → [新建 Bug 报告](https://github.com/TMS-VD/ai-network-suite/issues/new?template=bug_report.md)
- 功能建议 → [新建功能建议](https://github.com/TMS-VD/ai-network-suite/issues/new?template=feature_request.md)
- 安全问题 → **请勿公开提交**，见 [`SECURITY.md`](SECURITY.md)
- 项目行为准则 → [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md)

---

## 许可

本项目采用 **Apache License 2.0** —— 见 [`LICENSE`](LICENSE)。

```
Copyright 2026 TMS-VD

Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0
```

本项目的 NOTICE 见 [`NOTICE`](NOTICE)。

### 第三方组件

项目再分发若干第三方组件（vendored 源码、随 exe 打包的依赖、CPT 派生素材），
其来源、版本、许可与版权人集中声明于
**[`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md)**，其中主要项：

| 组件 | 许可 | 版权 |
| --- | --- | --- |
| [Unpacket](https://github.com/Punkcake21/Unpacket)（`tools/unpacket/`） | MIT | © 2026 Punkcake21 |
| Twofish 纯 Python 实现（`tools/unpacket/Decipher/twofish.py`） | 依源文件头部授权声明 | Bjorn Edstrom (2007)，派生自 Dr Brian Gladman (1999) |
| Cisco Packet Tracer 设备/拓扑派生素材（`resources/`） | — | Cisco Systems, Inc.（商标） |

### 商标与非关联声明

> Cisco Packet Tracer and all related trademarks are the property of Cisco Systems, Inc.
> This project is not affiliated with, authorized, sponsored, or endorsed by Cisco Systems, Inc.
>
> 本项目为独立开发的辅助工具，与 Cisco Systems, Inc. 无任何隶属、授权、赞助或背书关系；
> 相关资源仅用于教育、研究与互操作性目的。

---

## 致谢

- [Unpacket](https://github.com/Punkcake21/Unpacket) —— 纯 Python 的 `.pkt` 解密/重打包实现，
  其逆向成果是本项目能操作 Packet Tracer 文件格式的基础。
- Bjorn Edstrom 与 Dr Brian Gladman —— Twofish 的 Python / C 参考实现。
- [ttkbootstrap](https://github.com/israel-dryer/ttkbootstrap) —— 界面主题。
