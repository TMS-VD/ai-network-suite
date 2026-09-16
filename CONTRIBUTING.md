# 贡献指南

感谢你愿意为本项目做出贡献。本文档说明本地开发环境、代码规范与提交要求。

> 本项目是一个**个人独立开发**的实践项目，维护带宽有限。提交前请先开 issue 讨论，
> 避免投入大量工作后因方向不符被拒绝。

---

## 1. 开发环境

**要求**：Windows 10/11 · Python 3.10+（本项目在 3.10.6 上开发与验证）

```powershell
git clone https://github.com/TMS-VD/ai-network-suite.git
cd ai-network-suite

# 创建虚拟环境并安装（含开发依赖）
python -m venv .venv
.\.venv\Scripts\python -m pip install --upgrade pip setuptools wheel
.\.venv\Scripts\python -m pip install -e ".[dev]"
```

`pip install -e ".[dev]"` 会以可编辑方式安装本包，因此
`from ai_network_suite import ...` 在任何目录下都可用，无需设置 `PYTHONPATH`。

### 说明：为什么需要 `pip install -e .`

项目采用 `src/` 布局。包必须被安装（哪怕只是可编辑安装）才能被导入；
这避免了"只有在仓库根目录下才能 import"的隐式依赖。

---

## 2. 提交前必须通过的门禁

```powershell
# 1) 静态检查
.\.venv\Scripts\ruff check .
.\.venv\Scripts\ruff format --check .

# 2) 类型检查
.\.venv\Scripts\mypy src/ai_network_suite

# 3) 测试与覆盖率
.\.venv\Scripts\python -m pytest --cov

# 4) 文档里的整体覆盖率必须等于实测值（必须在第 3 步之后跑：它读 .coverage）
.\.venv\Scripts\python scripts/check_doc_numbers.py

# 5) 防线变异复验（约 2 分钟）：确认每条被点名过的防线都有能杀死它的用例
.\.venv\Scripts\python scripts/mutation_check.py
```

CI（`.github/workflows/ci.yml`）会在 2 个操作系统（ubuntu-latest / windows-latest）× 3 个 Python 版本上执行同样的
四项检查，外加第 4 步"文档覆盖率 vs 实测"与第 5 步"防线变异复验"（合计 6 条命令）。**全部通过**是合并的前提。

> GUI 相关测试在无图形显示的环境下会自动跳过（`tests/test_gui_app.py`），
> 因此 Linux runner 也能通过整套检查。

---

## 3. 代码规范

| 项 | 约定 |
| --- | --- |
| 行宽 | 100 字符（`E501` 暂在忽略列表，历史长行待清理） |
| 格式 | 由 `ruff format` 统一，不要手工对抗格式化结果 |
| 类型 | 公共 API 必须有注解；`mypy` 必须零错误 |
| 命名 | 标识符用英文；注释与用户可见文案用中文（与本项目定位一致） |
| 文档字符串 | 公共函数必须有 docstring；说明"为什么"而不只是"做什么" |
| 异常 | 避免裸 `except Exception`；确实需要在边界处兜底时，写清理由 |

### 硬性约束（修改前务必阅读）

以下约束来自 `.pkt` 格式的实测结论，**破坏它们会导致生成的拓扑无法在
Cisco Packet Tracer 中打开**，因此不接受"顺手改一下"。
编号与 [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) 的第 5 节、
[`docs/02-企业级升级需求分析.md`](docs/02-企业级升级需求分析.md) 的 CON 表一致：

| 编号 | 约束 |
| --- | --- |
| **CON-01** | 不得修改 `.pkt` 加解密实现，仅在 **8.2.0.0162** 内部格式下重加密 |
| **CON-02** | 设备模板必须与骨架**同代（8.2.0）**，跨代模板会导致 CPT 打开失败 |
| **CON-03** | 空元素必须写成**显式开闭对**（`ET.tostring(..., short_empty_elements=False)`），自闭合 `<A/>` 会被 CPT 判为 Incompatible |
| **CON-04** | 每台设备必须拥有**独立物理槽 UUID + `PHYSICALWORKSPACE` NODE**，共享槽会导致 CPT 保存时写出损坏的物理工作区数据 |
| **CON-05** | 链路必须**克隆真实 LINK 模板**并保留完整 `CABLE` 字段 |
| **CON-06** | 布局改动**只改坐标值**，不得改动设备/链路结构 |
| **CON-07** | **不得写入未经实证的枚举值**。例如 `CABLE/TYPE` 目前只使用骨架中出现过的 `eStraightThrough`；`eCrossOver` 虽在语义上更正确，但在 CPT 实测确认前不得启用 |
| **CON-08** | 不得降低既有质量：测试全通过、exe 可构建、`.pkt` 可打开 |
| **CON-09** | 保持"用户自供 API Key + 可离线"的定位，不引入强制云依赖 |

### 布局改动


布局引擎（`layout.py`）的改动必须保持以下不变量，并补充相应测试：

- 同一 spec 必得同一坐标（确定性）；
- 同层设备严格共线，且同层最小水平间距不小于 `h_spacing`；
- 三个基准场景的交叉数不超过其可达下界（见 `tests/test_layout.py` 的
  `MIN_CROSSINGS` 说明）；
- **只改坐标**，不改动设备/链路结构。

---

## 4. 提交信息

采用 [约定式提交](https://www.conventionalcommits.org/zh-hans/)：

```
<类型>(<范围>): <简短描述>

<正文：说明为什么这样改，以及影响面>
```

常用类型：`feat` / `fix` / `refactor` / `perf` / `test` / `docs` / `chore` / `security`。

示例：

```
fix(layout): 修正无子设备节点抢占叶槽位导致交叉的问题

第二台核心（同层、无下挂）此前被当作叶节点排到兄弟子树最右侧，
造成它与汇聚层连线交叉。改为对齐到其父节点下方。
新增 TestTierRefinement 覆盖。
```

---

## 5. 测试要求

- 新增功能必须附带测试；修 bug 必须补上能复现该 bug 的测试。
- 测试必须**自包含**：不得依赖网络、真实 API Key、已安装的 CPT，
  也不得写入仓库目录（用 `tempfile.TemporaryDirectory()`）。
- 测试必须是**确定性**的：不得依赖执行顺序或真实等待
  （重试类测试请 patch 掉 `time.sleep`）。

---

## 6. 第三方代码

- 引入任何第三方组件（vendored 源码、新增依赖、派生资源）时，
  **必须**同步更新 [`THIRD-PARTY-NOTICES.md`](THIRD-PARTY-NOTICES.md)。
- `tools/unpacket/` 是上游的未修改副本（MIT）。**不要修改其中的源码**，
  以保持与上游字节一致、许可与署名审计清晰。
- 新增运行时依赖需要说明理由；倾向于用标准库解决。

---

## 7. 文档

- 用户可见的行为变化 → 更新 `README.md` 与 `docs/`。
- 版本层面的变更 → 在 [`CHANGELOG.md`](CHANGELOG.md) 的 `Unreleased` 下记录。
- 重要技术决策 → 在 `docs/02-企业级升级需求分析.md` 的 ADR 章节追加一条。

**README 中的每一句都必须可被验证。** 不要写入尚未实现的能力或不准确的数字
（例如测试数量、是否自动创建虚拟环境）。
