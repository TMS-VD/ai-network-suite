# 第三方组件与许可声明（THIRD-PARTY NOTICES）

> **用途**：本项目再分发若干第三方源码与派生资源。本文档按 Apache License 2.0 §4(b)/§4(c)/§4(d) 与 MIT 许可的署名要求，集中声明**随本项目分发或再分发**的第三方组件的来源、版本、许可与版权人（开发期工具另见 §4）。
>
> **维护要求**：新增或升级任何第三方组件（vendored 源码、随产物分发的依赖、派生素材）时，必须同步更新本文档。

---

## 0. 本项目自身许可

| 项 | 内容 |
| --- | --- |
| 项目许可 | **Apache License 2.0**（见根目录 `LICENSE`） |
| 版权 | Copyright 2026 **TMS-VD** |
| NOTICE | 见根目录 `NOTICE`（依 Apache-2.0 §4(d) 提供） |
| 修改声明 | 依 Apache-2.0 §4(b)，对第三方源码的所有修改均在本文档 §1 中逐项列明 |

---

## 1. Vendored 第三方源码（源码副本随仓库分发）

### 1.1 Unpacket — Cisco Packet Tracer `.pkt` 解密/重打包工具

| 项 | 内容 |
| --- | --- |
| 组件 | Unpacket |
| 位置 | `tools/unpacket/`（`unpacket.py`、`repacket.py`、`Decipher/{pt_crypto,eax,cmac,ctr,twofish}.py`） |
| 上游 | https://github.com/Punkcake21/Unpacket |
| 版权人 | Copyright (c) 2026 Punkcake21 |
| 许可 | **MIT License** |
| 许可全文 | `tools/unpacket/LICENSE`（**必须随分发保留**） |
| 组件说明 | `tools/unpacket/README.md` |
| 本项目修改 | **无**——vendored 源码按上游原样保留，未作任何修改（故不触发 Apache-2.0 §4(b) 的"修改文件名"义务） |
| 引入提交 | `acdddaf` |

**MIT 许可要求的署名声明**：

```
MIT License

Copyright (c) 2026 Punkcake21

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### 1.2 Twofish（纯 Python 实现）— **二级 vendoring，需特别注意**

Unpacket 自身又内嵌了一份第三方 Twofish 实现，构成**二级 vendoring**。该文件的版权声明**明确要求不得移除**：

| 项 | 内容 |
| --- | --- |
| 文件 | `tools/unpacket/Decipher/twofish.py` |
| 作者 | Bjorn Edstrom `<be@bjrn.se>`，2007-12-13 |
| 来源 | 派生自 Dr Brian Gladman 的 C 实现（1999-01-14） |
| 版权归属 | **Copyright in this implementation is held by Dr B R Gladman** |
| 授权方式 | "hereby give permission for its free direct or derivative use subject to acknowledgment of its origin and compliance with any conditions that the originators of the algorithm place on its exploitation." |
| 强制要求 | 源文件头部第 28 行明示：**"The above copyright notice must not be removed."** |
| 本项目修改 | **无**——原始版权声明完整保留于文件头部 `twofish.py:1-28` |

**已满足的合规动作**：① 原版权声明完整保留在源文件中；② 在本文件中显式列出并致谢其来源（履行 "acknowledgment of its origin" 义务）。

**算法出处**：Twofish 由 Bruce Schneier 及其同事设计，曾为美国 NIST 高级加密标准（AES）计划候选算法。

---

## 2. 从 Cisco Packet Tracer 派生的资源

| 项 | 位置 | 说明 |
| --- | --- | --- |
| 拓扑骨架 | `src/ai_network_suite/resources/skeleton_82.pkt` | 由 Cisco Packet Tracer 8.2.0.0162 保存的真实 `.pkt` 文件，作为生成骨架与容器模板 |
| 设备模板银行 | `src/ai_network_suite/resources/templates/*.xml`（2811 / 2960-24TT / 3560-24PS / PC-PT / Server-PT / Power_Distribution_Device） | 由真实 CPT 8.2 文件提取的设备元素（见 `collect_templates.py`），用于克隆生成同代设备 |
| 兼容性夹具 | `src/ai_network_suite/resources/fixtures/sample_topology.pkt` | **容器格式真实**（由 vendored 加密链生成、可被本项目解密），**内容为本项目自造**的拓扑 XML（内部版本串 6.1.0.0073）；同时被 `--selftest` 与测试使用（随包分发，不再从 `tests/` 打入产物） |
| 测试夹具（仅测试用） | `tests/fixtures/sample_topology.xml`、`sample_topology_v82.xml` | 手写的明文拓扑样例，仅参与测试，**不随产物分发** |

**商标与关联声明**：

> Cisco Packet Tracer and all related trademarks are the property of Cisco Systems, Inc.
> This project is not affiliated with, authorized, sponsored, or endorsed by Cisco Systems, Inc.
>
> 本项目为独立开发的辅助工具，与 Cisco Systems, Inc. 无任何隶属、授权、赞助或背书关系。相关资源仅用于**教育、研究与互操作性**目的。

---

## 3. 随发布产物（单文件 exe）分发的第三方运行时依赖

以下依赖会被 PyInstaller 打入 `NetConfigSuite.exe`，属于**二进制再分发**，其许可与署名要求同样适用。
版本取自项目 `.venv` 实测（Python 3.10.6），许可字段取自各包**自身元数据**：

| 包 | 版本 | 许可（依包元数据） | 上游 |
| --- | --- | --- | --- |
| `requests` | 2.34.2 | Apache-2.0 | https://github.com/psf/requests |
| `urllib3` | 2.7.0 | 未在元数据声明（MIT） | https://github.com/urllib3/urllib3 |
| `certifi` | 2026.7.22 | MPL-2.0 | https://github.com/certifi/python-certifi |
| `charset-normalizer` | 3.5.1 | MIT | https://github.com/Ousret/charset_normalizer |
| `idna` | 3.19 | 未在元数据声明（BSD-3-Clause） | https://github.com/kjd/idna |
| `pydantic` | 2.13.4 | 未在元数据声明（MIT） | https://github.com/pydantic/pydantic |
| `pydantic_core` | 2.46.4 | 未在元数据声明（MIT） | https://github.com/pydantic/pydantic |
| `annotated-types` | 0.8.0 | MIT | https://github.com/annotated-types/annotated-types |
| `typing_extensions` | 4.16.0 | 未在元数据声明（PSF-2.0） | https://github.com/python/typing_extensions |
| `typing-inspection` | 0.4.4 | 未在元数据声明（MIT） | https://github.com/pydantic/typing-inspection |
| `python-dotenv` | 1.2.3 | BSD-3-Clause | https://github.com/theskumar/python-dotenv |
| `defusedxml` | 0.7.1 | PSF-2.0 | https://github.com/tiran/defusedxml |
| `ttkbootstrap` | 2.2.2 | 未在元数据声明（MIT） | https://github.com/israel-dryer/ttkbootstrap |
| `pillow` | 12.3.0 | 未在元数据声明（MIT-CMU / HPND） | https://github.com/python-pillow/Pillow |
| `PyInstaller`（bootloader） | 6.22.2 | **GPL-2.0-or-later，附特别例外** | https://pyinstaller.org |

> **关于 PyInstaller 的 GPL 例外**：其元数据原文为 *"GPLv2-or-later with a special exception which allows to use PyInstaller to build and distribute non-free programs (including commercial ones)"*。该例外允许本项目（Apache-2.0）使用 PyInstaller 打包并分发产物，**不要求**本项目转为 GPL。仅 bootloader 二进制随产物分发。
>
> **待核实项**：上表中标注"未在元数据声明"的条目，其许可系依各项目官方仓库声明填写，**尚未由机器校验**。落地 NFR-03 的 CI 时，应引入自动化许可扫描（如 `pip-licenses`）将其变为可验证数据。

---

## 4. 仅开发期使用（不随发布产物分发）

以下为本项目**直接使用**的构建/测试/静态检查组件，**不进入** `NetConfigSuite.exe`：

| 包 | 版本 | 许可 | 用途 |
| --- | --- | --- | --- |
| `PyInstaller` | 6.22.2 | GPL-2.0-or-later（含例外） | 打包 |
| `pyinstaller-hooks-contrib` | 2026.6 | Apache-2.0 / GPLv2（元数据双列） | 打包钩子 |
| `altgraph` | 0.17.5 | MIT | 打包（依赖图） |
| `pefile` | 2024.8.26 | MIT | 打包（PE 处理） |
| `pywin32-ctypes` | 0.2.3 | BSD-3-Clause | 打包（Windows） |
| `packaging` | 26.3 | 未在元数据声明（Apache-2.0 或 BSD-2-Clause 双许可） | 打包依赖 |
| `pytest` | 9.1.1 | MIT | 测试运行器 |
| `pytest-cov` | 7.1.0 | MIT | 覆盖率插件 |
| `coverage` | 7.16.1 | Apache-2.0 | 覆盖率统计 |
| `ruff` | 0.16.7 | MIT | 静态检查与格式化 |
| `mypy` | 2.3.1 | MIT | 类型检查 |
| `setuptools` / `pip` | 84.0.0 / 22.2.1 | MIT | 环境与安装（setuptools 已升级以支持 PEP 660 可编辑安装） |

> 上表只列**直接**使用的工具；它们各自的间接依赖（如 `pytest` → `pluggy`/`iniconfig`/`Pygments`、
> `mypy` → `mypy_extensions`/`pathspec`、`coverage` → `tomli`）不在此逐条展开——
> 完整清单请用 §5 的命令现场导出，或 `python -m pip list`。

---

## 5. 复核方法

上述依赖版本与声明可按下述命令复核（工作目录 = 仓库根）：

```powershell
# 1) 一览当前环境全部包的版本与声明许可
#    用 here-string 把 Python 代码喂给解释器：这样**不需要**任何引号转义，
#    在 PowerShell 5.1 / 7+ 与 cmd 下都一样。早先文档里那条 `-c "...''Name''..."`
#    的一行式写法在双引号参数里会把 `''` 原样传给 Python，直接 SyntaxError。
$code = @'
import importlib.metadata as md
for dist in sorted(md.distributions(), key=lambda x: (x.metadata["Name"] or "").lower()):
    print(dist.metadata["Name"], dist.version, (dist.metadata.get("License") or "")[:40])
'@
$code | .\.venv\Scripts\python.exe -

# 1b) 只要版本清单时（更简单）
.\.venv\Scripts\python.exe -m pip list

# 2) 确认 vendored 许可文件仍在
Test-Path .\tools\unpacket\LICENSE

# 3) 确认 twofish 版权声明未被移除（必须输出该行）
Select-String -Path .\tools\unpacket\Decipher\twofish.py -Pattern "must not be removed"

# 4) 确认仓库全历史中没有**真实**密钥
#    注意：这条扫描**必然**有命中——测试夹具与脱敏规则的说明里都有合成的假密钥
#    （形如 `sk-live-9f3a…`，用于验证脱敏与 401 处理），"输出为空"不是正确判据。
#    **本文件自己也会被命中**（下面第 188 行解释里引用了打码示例），因此判据里必须
#    把它算进去——第九轮复核 Q-5 指出早先那句"本文件按脱敏写法引用，因此不会被自己的
#    规则命中"当场不成立，已删除。
#    下面这条命令把**文件路径**打在每条命中前面：
git rev-list --all | ForEach-Object { git grep -n -E "sk-[A-Za-z0-9_-]{16,}" $_ }
#    预期：命中**允许出现在**任何"引用合成示例"的位置；这份清单**会随提交增长**，
#    不要当作封闭集合（当前实测包括但不限于）：
#    · tests/ 下的测试模块（tests/test_main.py、test_nlp_parser.py、
#      test_gui_app.py、test_security.py）；
#    · src/ai_network_suite/logging_setup.py（`redact()` 的判据说明里引用合成示例）；
#    · scripts/verify_no_key_leak.py（B-1 回归脚本里的合成示例）；
#    · CHANGELOG.md 与 docs/02（复核记录里引用同一批示例，用于说明"哪些形态要掩"）；
#    · 本文件（THIRD-PARTY-NOTICES.md）——它必须**描述**这些示例，因此无法同时不被命中。
#    因此判据**不是**"文件是否都在 tests/"（第八轮复核 D-3 指出这条件当场不成立），
#    也不是"本文件不受影响"，而是"命中的都是仓库自造的合成串，没有任何真实密钥"。
#    核对方式：逐条命中都应是 `sk-live-`/`sk-AAAA` 之类的示例常量或注释，且不存在于
#    `.env`/`config.json` 里；条数随"命中处数 × 含该路径的提交数"增长，**不要写死行数**。
#    另注：`.env.example` 在 0.2.0 之前含占位符 `sk-你的密钥`（非真实密钥，已置空）。
#    真实密钥的完整判据见 SECURITY.md：`sk-*` 不得出现在 `.env`/`config.json`/
#    日志/CLI 或 GUI 输出中（后两者由 tests/test_main.py 的脱敏用例断言）。

# 5) 确认生产产物未打入测试资产（**应无输出**：只看生效的配置行，跳过注释）
Select-String -Path .\NetConfigSuite.spec -Pattern "tests[/\\]fixtures" |
    Where-Object { $_.Line -notmatch '^\s*#' }
#    交叉验证（正反两面）：
#    · 反向 —— spec 中没有任何**生效**的 tests/fixtures 引用（上面应无输出）。
#      （第 27 行是注释，说明"不再把 tests/fixtures 打进产物"，故不算引用。）
#    · 正向 —— 产物内置的是**包资源**夹具，自检能真正读到它：
Select-String -Path .\dist\selftest.txt -Pattern "topo_read_ok"
#    预期：`topo_read_ok=PASS  devices=['SW1', 'PC1', 'PC2', 'R1']`
```

---

*本文档由 P-1 阶段（紧急合规修补）建立，对应需求 `REQ-B-01`、`REQ-B-09`。*
