# 变更日志

本文件记录本项目的所有重要变更。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

> **格式说明**：`Added` 新增 · `Changed` 变更 · `Fixed` 修复 · `Removed` 移除
> · `Security` 安全 · `Docs` 文档 · `BREAKING` 破坏性变更

---

## [Unreleased]

### Fixed（交付前对抗式复核发现的缺陷）

- **模板解析缺陷**：`has_template()` 完全忽略 `model` 字段。当 spec 指定了模板银行中
  不存在的型号时，它仍返回 True，导致设备不被跳过，随后取模板抛 `ValueError`——
  **整个生成崩溃**，"缺模板就优雅降级跳过该设备"完全失效。
  新增 `_resolve_template()`：把"请求型号"与"类型默认型号"分开尝试；未知型号回退到
  同类型默认型号并**在 warnings 中显式告警**（不再静默换型号）；确实无模板才抛错。
- **`--selftest` 缺少布局检查**，而 README 声称自检包含布局验证。
  现补上真实的 `layout_ok` 检查（交叉数 = 0 且无重叠），声明与实现一致。
- **构建门禁不完整**：`build_exe.ps1` 此前只在退出码非零时中止，报告缺失仅打印红字。
  现在报告缺失、或未包含 `RESULT=PASS` / `ok=True` 都会**中止构建**。
- **ruff 格式检查会崩溃**：ruff 0.16 在处理含长中文注释的 Markdown 代码块时触发
  渲染器 panic，使 `ruff format --check .` 直接以 101 退出。CI 与文档统一为
  `ruff format --check src tests`（只检查源码），并在配置中排除 Markdown 与 `out/`。

### Changed

- 布局指标改用**同指标可比**的表述：`父设备居中对齐偏差`（466.7px → ≤0.05px，其中
  0.05px 为坐标取整误差）与 `同层 y 极差`（440px → 0px）。此前的"水平偏移 +560px → 0px"
  把两个不同指标混比；"需人工拖动 10/10 → 0/10" 因缺乏测量依据已从指标中移除。
- 文档中所有"三系统 × 三 Python"的矩阵描述更正为 **2 OS × 3 Python**（与 `ci.yml` 一致）；
  所有 2026-01/2026-02 日期更正为实际的 2026-09。
- `docs/01-完成度评估报告.md` 标注为**改造前的历史基线快照**，明确其数字与路径已过时。
- CON 约束编号统一为 CON-01 ~ CON-09（此前 CON-07 有两份冲突定义）。

### Added

- **`README.en.md`**：与中文版信息等价的英文文档。
- **真实界面截图与布局对比图**（`docs/images/`）：GUI 截图由当前代码实际渲染后截取；
  布局对比图由 `layout` 引擎的真实坐标渲染（可复现，非 CPT 截图）。
- **`tests/test_docs_claims.py`**：把最易漂移的文档声明变成机器可验证断言——
  测试数量、README 中的布局指标数字、文档引用的路径、CI 矩阵描述、版本号三处一致性、
  以及所有相对 Markdown 链接可达。"改代码忘改文档"现在会直接让测试失败。
- **补齐测试**：`test_cli_generator.py`（32 项，该模块此前**零测试**，覆盖率 16% → 100%）、
  `test_main.py`、`test_paths_and_config.py`、`test_logging_setup.py`、`test_pipeline.py`。

### Planned

- 需在 CPT 中实测后启用的改进：路由器↔路由器链路使用交叉线（`eCrossOver`）。
  当前刻意不写入该枚举值——真实 CPT 8.2 骨架文件中只出现过 `eStraightThrough`，
  未经实证的枚举值可能导致文件无法打开（详见 `topology_builder._make_link` 注释）。
- 把覆盖率阈值写入 CI 强制（当前实测：整体 83%、`cli_generator` 100%、布局引擎 98%）。

---

## [0.2.0] — 2026-09-15

面向**企业审核级**的一次工程化升级：结构包化、布局引擎重写、质量门禁建立。
本版本**改变了项目结构**，升级方式见下方 BREAKING 段。

### BREAKING

- **项目结构迁移为 `src/` 布局**：源码移入 `src/ai_network_suite/`。
  - 既有的 `python gui_app.py` / `python main.py ...` 用法**仍然可用**
    （根目录保留了薄启动脚本，两者等价于 `python -m ai_network_suite`）。
  - 但**模块级导入路径已改变**：`import topology_builder` → `from ai_network_suite import topology_builder`。
    若你有自定义脚本依赖旧的平铺导入，需相应修改。
  - 资源位置由 `data/` 移至 `src/ai_network_suite/resources/`。
- `config.json` 的定位规则改为显式解析（`AI_NETWORK_SUITE_CONFIG_DIR` 可覆盖），
  不再依赖"模块所在目录即项目根"。打包运行仍是 exe 同目录，源码运行仍是仓库根，
  **用户可见行为不变**。

### Added

- **分层拓扑布局引擎**（`layout.py`）：按网络角色分层（互联网 → 防火墙 → 核心
  → 汇聚 → 接入 → 主机），重心法层内排序降交叉，整齐树坐标分配实现
  "父设备严格居中于其子设备之上"，并支持 `hierarchical` / `grid` 两种策略与
  间距、画布边距参数。
  - 实测标准三层场景：**直线连线交叉 5 → 0**，父设备居中对齐偏差 **466.7px → ≤0.05px**，
    ISP/防火墙/核心恢复垂直对齐，同层设备严格共线。
  - 三个基准场景（中型公司 / 校园网 / 数据中心）均达到其可达的最小交叉数。
- **链路按语义着色**：公网段（红）、防火墙段（橙）、服务器接入（紫）、
  核心-接入上联（蓝）、接入-主机（绿）；`LENGTH` 由绘制距离估算，
  不再全部继承为常量 1。
- **设备角色识别单一来源**（`roles.py`）：收敛原先散落三处的边界设备判定；
  防火墙关键词补齐中文「防火墙」与 `asa`。
- **业务管线单一实现**（`pipeline.py`）：CLI 与 GUI 共用同一条生成流程。
- **日志与可观测性**（`logging_setup.py`）：分级日志、打包运行自动落文件、
  全出口密钥脱敏；`requests`/`urllib3` 日志压到 WARNING。
- **LLM 传输层韧性**：对 429/5xx/超时做指数退避重试（含抖动）；
  检测 `finish_reason == "length"` 并给出明确的"输出被截断"错误。
- **XML 解析加固**（`xml_safe.py`，基于 `defusedxml`）：拒绝实体膨胀与外部实体；
  新增依赖见 `pyproject.toml`。
- **项目元数据与工具链**：`pyproject.toml`（PEP 621）、`[project.scripts]` 控制台入口、
  ruff + mypy 配置、pytest 配置与覆盖率配置。
- **CI**（`.github/workflows/ci.yml`）：2 个操作系统（ubuntu-latest / windows-latest）× 3 个 Python 版本上执行
  ruff + ruff format + mypy + pytest（带覆盖率）。
- **仓库治理文件**：`LICENSE`（Apache-2.0）、`NOTICE`、`THIRD-PARTY-NOTICES.md`、
  `.gitattributes`、`.editorconfig`、`CHANGELOG.md`、`CONTRIBUTING.md`、
  `SECURITY.md`、`CODE_OF_CONDUCT.md`、`.github/` 模板。
- **文档**：`docs/01-完成度评估报告.md`、`docs/02-企业级升级需求分析.md`、
  `docs/ARCHITECTURE.md`、`docs/FILES.md`。
- **测试**：89 → **288** 项，新增布局引擎（含 3 个基准场景与边界场景）、
  XML 加固与密钥脱敏、HTTP 重试与截断检测、GUI 安全与布局选择等。

### Changed

- **打包配置统一为单一来源**：`NetConfigSuite.spec` 改为唯一打包参数定义并纳入
  版本控制（此前被 `.gitignore` 忽略，导致干净 clone 无法复现构建，且已与脚本漂移）；
  `build_exe.ps1` 改为直接调用该 spec。
- `build_exe.ps1` 现在**会自动创建 `.venv`**（此前缺少虚拟环境会直接退出，
  与 README 描述不符）。
- 生产产物**不再打入 `tests/fixtures/`**；自检所需的真实 CPT 兼容性夹具改为
  包资源 `resources/fixtures/`。
- 物理工作区的设备槽位顺序改为跟随逻辑布局顺序，不再是按数组下标的无意义网格。
- `requirements.txt` 改为指向 `pyproject.toml`，避免依赖声明两处漂移。

### Fixed

- **打包自检形同虚设**（严重）：`--selftest` 此前**恒定返回成功**——
  `main()` 在自检后无条件 `sys.exit(0)`，且 `topo_read_ok` 的断言是
  格式化进字符串的字面量（产物里写着 `topo_read_ok=len(4) == 4`，永不求值）。
  现在每项检查记录真实布尔值，任一 `FAIL` 都会以非零退出码结束，
  `build_exe.ps1` 也无条件校验退出码并在失败时中止构建。
- **tkinter 跨线程访问**：工作线程此前会读取 Tk `StringVar`（违反 tkinter 线程规则），
  现改为主线程读取后传参。
- **路径穿越**：导出配置时设备名（来自 LLM 输出）未消毒，形如 `..\` 的名字
  可写到用户所选目录之外；现统一消毒。
- **变量名复用导致类型漂移**：`topology_quality` 中 `direct` 先后被用作
  `list[str]` 与 `bool`；`topology_builder`/`topology_reader` 中 `line`/`link`
  先后被用作 XML 元素与字符串/字典。已拆分命名。
- **缺少判空**：`CABLE` 的 `FROM`/`TO`、骨架的 `DEVICES`/`LINKS` 节点、
  `parse_locally` 的正则匹配结果此前未判空。
- `main.py` 用 `sys.stdout` 的能力判断去对 `sys.stderr` 调用 `reconfigure`。
- `app_config.save_app_config` 改为原子写入，避免中断产生损坏的配置文件。
- **GUI 测试存在静默跳过**：原先每个用例各建一个 Tk 根窗口，单进程内反复初始化
  Tcl 会间歇性失败（实测 5 次连跑有 1~2 个用例被跳过）。改为全模块共享唯一根窗口，
  连续 8 次运行稳定通过。
- 测试不再写入仓库 `out/` 与 `tests/_tmp_config.json`（改用临时目录），
  消除并行运行冲突与残留。

### Security

- 新增 `LICENSE`（Apache-2.0）与第三方归属声明。此前公开仓库**没有任何许可证**
  （GitHub 报告 `license: null`），却再分发 MIT 许可的 Unpacket 与 Cisco 派生资源。
- 补全 `tools/unpacket/Decipher/twofish.py` 的**二级 vendoring** 声明
  （Bjorn Edstrom / Dr Brian Gladman，其头部版权声明明确要求不得移除）。
- `.gitignore` 此前只忽略字面 `.env`，`.env.local` / `.env.prod` 等变体会导致
  真实 API Key 被提交；现覆盖 `.env*` 并保留 `!.env.example`。
- `.env.example` 的 Key 占位符此前非空（`sk-你的密钥`），会让"未配置"守卫失效；
  现刻意留空。
- 根目录 20.67 MB 的 `NetConfigSuite.exe` 此前未被忽略，`git add -A` 即会提交；
  现被 `*.exe` 覆盖。
- 日志出口统一脱敏，避免用户把日志贴到 issue 时泄露 Key。

### Docs

- README 全面重构：修正此前与事实不符的陈述（"90+ 用例"、"自动创建虚拟环境"、
  "自检失败会中止"、手工构建命令缺项），补充架构图、兼容性矩阵、
  配置文件位置、故障排查与 Roadmap。

---

## [0.1.0] — 2026-09-09（历史版本，未打标签）

初始整合版本，7 次提交，为下列三个子项目的合并成果：

### Added

- 从拓扑文件生成 Cisco IOS 配置（`--topology` + `--input`）。
- 自然语言生成带配置的 `.pkt` 拓扑（`--gen-topology`）。
- vendored Unpacket（`.pkt` 逆向加解密，MIT）。
- 设备模板银行与骨架文件（CPT 8.2.0.0162）。
- ttkbootstrap 可视化面板与命令行入口。
- 确定性拓扑修复层（`sanitize_topology`）与质量检查。
- 89 项单元测试、PyInstaller 单文件打包脚本。

### Known issues（0.2.0 已修复）

- 自检门禁不生效；无 CI / lint / 类型检查；无许可证；
  布局为 3 列网格（与网络逻辑结构无关，实测 5 处连线交叉）；
  模块平铺在仓库根目录、非可安装包。

---

[Unreleased]: https://github.com/TMS-VD/ai-network-suite/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/TMS-VD/ai-network-suite/releases/tag/v0.2.0
