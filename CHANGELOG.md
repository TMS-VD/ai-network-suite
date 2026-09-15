# 变更日志

本文件记录本项目的所有重要变更。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

> **格式说明**：`Added` 新增 · `Changed` 变更 · `Fixed` 修复 · `Removed` 移除
> · `Security` 安全 · `Docs` 文档 · `BREAKING` 破坏性变更

---

## [Unreleased]

（暂无——下一轮的改动会先记录在这里。）

---

## [0.2.1] — 2026-09-15

针对交付前**两轮对抗式独立复核**发现的问题做修复。复核方法：冻结提交快照后做变异测试、
只用外部命令测量（不采信仓库自述）、并在打包产物上实测（含只读目录与 defusedxml 探针）。
本轮**证伪了三项门禁声明**（CI 的格式命令其实是红的、覆盖率门禁根本不存在、
文档与 CI 命令不一致），并修复了一批运行时、打包与界面缺陷。

> **版本说明**：`v0.2.0` 的标签保持不变（标签即发布历史，不回写）；
> 本版本是"复核修复 + 门禁真实化"的补丁版本，其树完全通过四项门禁与两级打包自检。

### Fixed（交付前第二轮对抗式复核发现的缺陷）

- **端口耗尽后静默复用已占用端口**（高）：`sanitize_topology` 在 24 个
  `FastEthernet0/N` 用尽后直接返回 `FastEthernet0/1`，于是该端口被多条链路占用、
  零警告，产出物理上不可能却能被写进 `.pkt` 的拓扑。现改为：首选交换机满则尝试
  其它接入交换机，全部用尽即抛 `PortsExhaustedError`（`ValueError` 子类）并说明
  "每台 24 口、请增加接入交换机"。另新增 `build_topology_xml` 的端口重复校验
  （`spec_contract.find_duplicate_ports`），并对**交换机**端口做确定性改号修复。
- **密钥脱敏有 6 类真实泄漏**（中）：`redact()` 只认小写 `sk-` 且要求 ≥6 字符、
  键名与 `=` 之间不允许引号/方括号，于是 `SK-…`、`Bearer xyz`、`sk-abc`、
  `xoxb-…`、`ghp_…`/`AIza…`、`os.environ["api_key"] = "…"` 全部原样落进日志
  （日志里还出现"无害单词被掩码、真 token 保留"）。现按三组模式重写：
  厂商前缀（`sk-`/`rk-`/`xoxb-`/`ghp_`/`AIza`/`AKIA`/`glpat-`，全部大小写不敏感）、
  `Bearer \S{3,}`、赋值形态（允许引号/方括号）。
- **畸形输入抛裸异常**（中）：`compute_layout(None)` / `sanitize_topology(None)` /
  `build_pkt` 缺 `name`、缺 `src_port` / `roles.classify(123)` 分别抛
  `AttributeError`/`KeyError`/正则内部 `TypeError`，而契约与调用方兜的都是 `ValueError`。
  新增 `spec_contract`（唯一结构校验入口，消息带 `devices[i]` 定位）并在
  `layout`/`topology_quality`/`topology_builder`/`pipeline` 入口统一调用；
  `roles` 对非字符串字段抛出说明字段名与类型的 `TypeError`。
- **`sanitize_topology` 原地改写入参**（中）：现在返回新字典，调用方传入的 spec 不再被改写。
- **`layout` 静默合并重名设备**（低）：两台同名设备此前只得到一个坐标；现由
  `spec_contract` 直接报错。
- **`paths.app_dir()` 对环境变量几乎不校验**（低）：空串/纯空白曾被解析成当前工作目录
  （`config.json` 出现在用户没指定的目录），相对路径静默按 CWD 解析。
  现空白值视为未设置，相对路径解析为绝对路径并记 warning。
- **CI 的格式门禁其实是红的**（中）：`ci.yml` 执行 `ruff format --check .`，而根启动脚本
  `gui_app.py` 是全仓库唯一带 UTF-8 BOM 的受控文件（工作区那份 BOM+CRLF 还会让 ruff
  panic，exit 101）。文档记录的是更窄的 `src tests`，于是"文档全绿、CI 红"。
  现已去掉 BOM、统一 LF，CI 与 README/CONTRIBUTING **逐字一致**地用
  `ruff format --check .`，并新增 `tests/test_repo_hygiene.py` 防止复发。
- **"覆盖率门禁"并不存在**（中）：仓库没有任何 `fail_under`。现加入
  `[tool.coverage.report] fail_under = 80`，覆盖率低于阈值即令 `pytest` 非零退出。
- **exe 目录不可写时 `--gui-smoke` 永久挂死**（中）：`gui_smoke()` 写报告无 try/except，
  windowed 引导器把未处理异常弹成**模态框**且永不退出，而 `build_exe.ps1` 用
  `Start-Process -Wait` 等待 → 构建脚本无限挂起。现改为：写报告失败即返回非零码并
  `finally` 销毁窗口；`main()` 新增 `_run_headless()` 把子模式任何未预期异常转成非零码；
  构建脚本改为 `WaitForExit(300s)` + 超时 `Kill()`。
- **`--selftest` 不覆盖 XML 实体防御**：自检新增 `xml_hardening_ok`（正常 XML 必须可解析、
  XXE 文件必须被拒绝），使交付产物可自证冻结态下 `defusedxml` 生效。
- **界面控件重叠**（截图视觉核对发现）："生成配置"主按钮与"打开"按钮抢用同一 grid 单元格，
  "打开"被完全盖住、点不到；"生成拓扑"按钮压住布局说明文字，跨列说明还把输入列挤到
  249px。现主按钮独占最后一列、删除冗余副标题，输入列恢复到 486px；新增几何断言
  （主按钮与相邻控件不得矩形相交）与下拉框宽度修正（中文按两格计）。

### Changed

- **ttkbootstrap 主题名不再硬编码、也不按版本猜**：`darkly` 在 2.x 只是迁移别名，
  每次建窗都会发 `DeprecationWarning` 并计划在 3.0 移除。现改为**在真实窗口上探测
  可用主题名**（`bootstrap-dark` 优先、旧别名兜底并记 warning），依赖加上界 `,<3.0`。
  首版按 `ttkbootstrap.__version__` 主版本判断，被打包实测证伪——frozen 产物里该属性
  缺失，于是又退回旧别名（`--gui-smoke` 报告 `theme=darkly`）；改为运行时探测后，
  源码与打包走同一条判定路径。
- 界面截图改为**可复现生成**：新增 `scripts/screenshot_gui.py`（用产品入口建窗 +
  Win32 `PrintWindow` 只抓本窗口），`docs/images/gui-main.png` 随新主题重新生成。
- dev 依赖新增 `pillow>=10`（仅截图脚本使用，不进运行时依赖）。

### Added

- **`src/ai_network_suite/spec_contract.py`**：拓扑规格的结构契约（结构性校验 +
  重复端口检测），全项目唯一入口。
- **测试**：`tests/test_spec_contract.py`、`tests/test_repo_hygiene.py`，并补齐
  变异测试暴露的"零防线"处（XML **文件入口** `xml_safe.parse` 的恶意文件用例、
  日志出口端到端脱敏、扫掠阶段的鉴别性断言）、端口耗尽/端口去重/入参不被修改/
  畸形规格/主题解析/无界面子模式退出码等回归用例。
- **`scripts/verify_readonly_exe.ps1`**：只读目录端到端验证脚本（用真实 ACL 复现
  "exe 所在目录不可写"），实测 `--gui-smoke` 3.9s 内非零退出、`--selftest` 不产报告。
  使"产物不会挂死"这条结论可被他人复核，而不是只凭一次实测的口头结论。

### Fixed（交付前第一轮对抗式复核发现的缺陷）

- **模板解析缺陷**：`has_template()` 完全忽略 `model` 字段。当 spec 指定了模板银行中
  不存在的型号时，它仍返回 True，导致设备不被跳过，随后取模板抛 `ValueError`——
  **整个生成崩溃**，"缺模板就优雅降级跳过该设备"完全失效。
  新增 `_resolve_template()`：把"请求型号"与"类型默认型号"分开尝试；未知型号回退到
  同类型默认型号并**在 warnings 中显式告警**（不再静默换型号）；确实无模板才抛错。
- **`--selftest` 缺少布局检查**，而 README 声称自检包含布局验证。
  现补上真实的 `layout_ok` 检查（交叉数 = 0 且无重叠），声明与实现一致。
- **构建门禁不完整**：`build_exe.ps1` 此前只在退出码非零时中止，报告缺失仅打印红字。
  现在报告缺失、或未包含 `RESULT=PASS` / `ok=True` 都会**中止构建**。
- **格式检查曾"看起来全绿"**：根启动脚本 `gui_app.py` 带 UTF-8 BOM（工作区那份还是
  BOM+CRLF，会让 ruff panic），而文档记的是比 CI 更窄的 `ruff format --check src tests`。
  第一轮的处置是"把 CI 门禁收窄到源码"，那只是把红门禁藏起来；第二轮已改为**修根因**：
  去掉 BOM + 统一 LF，CI 与文档都用 `ruff format --check .`（Markdown 代码块因是
  历史快照引用而整体排除，见 `pyproject.toml` 注释）。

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
- 超大拓扑（同层数百台设备）的层次压缩 / 层内换行：当前布局按层次横向铺开，
  设备极多时画布会拉得很宽（属能力边界，不影响正确性）。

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
- **测试**：89 → **342** 项，新增布局引擎（含 3 个基准场景与边界场景）、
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
