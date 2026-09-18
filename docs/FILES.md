# 文件职责说明

逐文件说明"这个文件负责什么、不要往里塞什么"。目的是让新加入的人（或半年后的自己）
能快速定位改动点。

---

## 包源码 `src/ai_network_suite/`

### 基础设施

| 文件 | 职责 | 不要放什么 |
| --- | --- | --- |
| `__init__.py` | 版本号 `__version__` | 重量级再导出（导入本包不应拉起 tkinter/requests） |
| `__main__.py` | `python -m ai_network_suite` → 启动 GUI | 命令行参数解析（那在 `main.py`） |
| `paths.py` | **唯一**的资源/数据目录解析入口 | 业务逻辑 |
| `app_config.py` | `config.json` 读写（原子写入） | 其它配置来源（环境变量/`.env` 在 `nlp_parser.load_config`） |
| `logging_setup.py` | 日志初始化 + 密钥脱敏（`redact` 覆盖厂商前缀/Bearer/赋值三种形态） | 业务日志文案 |
| `xml_safe.py` | **唯一**的 XML 解析入口（defusedxml，`fromstring` 与 `parse` 双入口都加固） | 序列化（仍用标准库 `ET.tostring`） |
| `spec_contract.py` | 拓扑规格的**结构契约**（畸形输入 → 带 `devices[i]` 定位的 `SpecValidationError`；重复端口检测） | 业务判断（端口是否合法、拓扑是否合理都不在这里） |

### 领域层

| 文件 | 职责 | 不要放什么 |
| --- | --- | --- |
| `roles.py` | 设备角色识别（**唯一来源**） | 不要在任何其它模块里再写一套边界/核心/防火墙关键词 |
| `capabilities.py` | 设备**类别**与**端口命名**的唯一真源（CPT 类型 → 类别、电气类型 → 端口名前缀、命名式/默认口/端口上限/证据等级） | 不要在任何其它模块里再写一套端口语法或端口上限（第十四轮起 `nlp_parser` 的四张端口表全部由它派生） |
| `layout.py` | 分层布局引擎（纯函数：spec → 坐标） | XML 操作、加解密、模板 |
| `topology_quality.py` | 防呆检查 + 确定性拓扑修复 | 布局计算（那是 `layout.py`） |
| `models.py` | 能力①（自然语言→CLI 配置）的 Pydantic 模型 | 能力②的拓扑规格（那是 `nlp_parser` 的 dict 结构） |

### `.pkt` 与资源

| 文件 | 职责 | 不要放什么 |
| --- | --- | --- |
| `pkt_crypto.py` | `.pkt` 加解密的**唯一**调用点 | 路径解析（用 `paths`）、vendor 注入（用 `_vendor`） |
| `_vendor.py` | vendored Unpacket 的**唯一** `sys.path` 注入点与导入封装 | 加解密语义（那是 `pkt_crypto.py`） |
| `topology_builder.py` | 规格 → `.pkt`（模板银行 + 骨架克隆 + 坐标写入 + 链路重建） | LLM 调用、布局算法 |
| `topology_reader.py` | `.pkt`/`.xml` → LLM 可读的紧凑拓扑摘要 | 生成配置（那在 `nlp_parser`） |
| `resources/skeleton_82.pkt` | CPT 8.2 骨架（容器模板、LINK 模板来源） | — |
| `resources/templates/*.xml` | 设备模板银行（每文件一个 `DEVICE` 元素，当前 **52 个模板 / 10 个设备类别**） | — |
| `resources/fixtures/*.pkt` | 兼容性夹具：**容器是真实的 .pkt 加密格式**，内容是本项目自造的拓扑 XML（自检与测试共用） | — |

### LLM 与业务

| 文件 | 职责 | 不要放什么 |
| --- | --- | --- |
| `nlp_parser.py` | LLM 交互：提示词常量、HTTP 重试、JSON 稳健解析、离线正则解析器 | 界面状态 |
| `pipeline.py` | 两条业务序列的**唯一**实现（CLI 与 GUI 共用） | tkinter / print（用 `progress` 回调） |
| `cli_generator.py` | 离线（不调用 LLM）的 Cisco IOS 配置生成 | LLM 调用 |
| `api_providers.py` | API 提供商注册表与模型列表 | 配置持久化 |
| `topology_scenarios.py` | 功能① 的场景模板（高质量预置提示词） | 业务规则（那些在提示词与 `topology_quality`） |
| `config_scenarios.py` | 功能② 的配置需求预设 + 内置默认提示词 `DEFAULT_CONFIG_PROMPT`（空需求的单一回退源） | 界面状态、业务规则 |

### 入口

| 文件 | 职责 | 不要放什么 |
| --- | --- | --- |
| `gui_app.py` | tkinter 面板 + `--selftest` / `--gui-smoke` 自检模式 | 业务序列（调 `pipeline`） |
| `main.py` | 命令行参数解析与输出呈现 | 业务序列（调 `pipeline`） |
| `collect_templates.py` | 从真实 CPT 文件提取设备模板的小工具 | — |

---

## 包外

| 路径 | 职责 | 说明 |
| --- | --- | --- |
| `gui_app.py` / `main.py`（仓库根） | **薄启动脚本** | 仅把 `src/` 加入导入路径后转发到包内实现，不含业务逻辑。存在的目的是让既有的 `python gui_app.py` 用法继续可用 |
| `tests/` | 620 项单元测试 | 自包含、确定性、不写仓库目录 |
| `tests/test_docs_claims.py` | **文档声明 vs 代码事实**：测试数、布局指标数字、路径可达性、CI 矩阵与版本一致性、中英文 README 信息等价 | 这类声明最容易漂移，必须机器校验 |
| `tests/test_layout.py` | 布局质量断言 + 3 个基准场景 | 断言的是**可量化指标**（交叉数/重叠/对齐/确定性），不是坐标字面量 |
| `tests/test_security.py` | XML 实体膨胀/XXE 拒绝（`fromstring` 与**文件入口** `parse` 两条路）、密钥脱敏、中文角色识别 | — |
| `tests/test_spec_contract.py` | 畸形规格 → 带定位信息的 `ValueError`；重复端口检测；端口归一化（大小写/前导零/零宽格式字符/全角/别名）；XML 非法码位拒绝 | — |
| `tests/test_e2e_local_llm.py` | **真实 HTTP** 端到端：本地脚本化 OpenAI 兼容服务 → 真 `.pkt`，覆盖请求拼装、429 重试/401 不重试、截断、畸形规格定位、产物可解密回读 | 不依赖外网与 API Key 配额 |
| `tests/test_repo_hygiene.py` | 仓库工程卫生：无 BOM/LF（含声明为 LF 的文本扩展名）、覆盖率阈值真实存在、CI 命令与文档一致、打包脚本带超时、长行棘轮、分模块覆盖率不得被 skip 放行 | — |
| `tests/test_screenshot_freshness.py` | 界面截图与布局对比图必须能由脚本**逐像素复现** | 无图形/无 Pillow/无中日韩字体时跳过；防止"文档里的图过期" |
| `scripts/screenshot_gui.py` | 生成 `docs/images/gui-main.png`（用产品入口建窗 + `PrintWindow` 抓本窗口，不抓桌面；**建窗前先把指针挪开**，否则 hover 高亮会让"同一界面"差出成片像素） | 依赖 dev 组的 Pillow；不进运行时依赖；`--out` 可指定输出路径 |
| `scripts/make_layout_comparison.py` | 生成 `docs/images/layout-comparison.png`（旧网格 vs 分层布局，指标由布局引擎现场计算） | 同上；无中日韩字体时标签退回英文 |
| `scripts/check_doc_numbers.py` | **第 5 道门禁**：文档里写的整体覆盖率必须等于 `pytest --cov` 的实测值（读 `.coverage` 与四份文档比对） | 必须在覆盖率收集**之后**跑；CI 已挂载 |
| `scripts/mutation_check.py` | **第 6 道门禁**：对每个被点名过的防线施加单行变异，断言对应用例会红（当前 52/52 KILLED） | 在临时副本里跑、不改源目录；约 4 分钟，CI 只在 ubuntu+3.12 跑一次 |
| `scripts/verify_no_key_leak.py` | **B-1 回归验证**：把 Key 与 `api_base` 粘连后真实跑 `python main.py --gen-topology`，断言 stdout/stderr 里没有完整 Key（没走到请求路径同样判失败） | 会真实发一次必失败的请求；不进 CI（依赖外网行为），发布前本地跑 |
| `scripts/verify_readonly_exe.ps1` | 只读目录端到端验证：产物不得挂死、只读时 `--gui-smoke` 必须非零退出 | 仅用于发布前本地验证（需要改 ACL），不进 CI |
| `tools/unpacket/` | vendored Unpacket（MIT，**未修改**） | 不要改其中的源码，以保持与上游字节一致 |
| `docs/` | 详细文档 | 不参与 ruff 格式化（`extend-exclude`） |
| `samples/` | 示例规格 JSON | — |
| `pyproject.toml` | 包元数据 + 依赖 + ruff/mypy/pytest/coverage 配置 | **依赖声明与工具配置的唯一来源** |
| `requirements.txt` | 指向 `pyproject.toml` 的兼容入口 | 不要在此重复列依赖 |
| `NetConfigSuite.spec` | PyInstaller 打包配置（**打包参数唯一来源**） | `build_exe.ps1` 直接调用它，不要在两处各写一份参数 |
| `build_exe.ps1` | 一键构建 + 两级自检 | 打包参数交给 `.spec` |
| `.gitattributes` | 行尾与二进制策略 | `.pkt`/CPT 模板/ vendored 代码锁定字节 |
| `.github/workflows/ci.yml` | CI：ruff + format + mypy + pytest(覆盖率) | — |

---

## 常见改动该去哪里

| 我想…… | 改这里 |
| --- | --- |
| 调整"设备该怎么摆" | `layout.py`（+ `tests/test_layout.py`） |
| 让某类设备名被识别为核心/汇聚/防火墙 | `roles.py` 的关键词表 |
| 加一条架构防呆规则 | `topology_quality.check_topology_quality` |
| 加一条确定性修复规则 | `topology_quality.sanitize_topology` |
| 改提示词里的硬性规则 | `nlp_parser` 的 `*_PROMPT` 常量（并考虑 `topology_quality` 是否也要同步判定） |
| 改生成的 `.pkt` 里的某个字段 | `topology_builder`（**先读** `docs/ARCHITECTURE.md` 第 5 节约束） |
| 让日志多打点东西 | 对应模块的模块级 `_log`（记得脱敏，`logging_setup.redact` 已挂在 formatter 上） |
| 加一个 CLI 参数 | `main.py`（业务参数应透传给 `pipeline`） |
| 加一个界面控件 | `gui_app.py` 的 `_build_*_frame`（注意：Tk 变量只能在主线程读写） |
