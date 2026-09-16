## 这个 PR 做了什么

<!-- 一句话说清变更内容与动机 -->

关联 issue：<!-- 例如 Closes #12 -->

## 变更类型

- [ ] `fix` 缺陷修复
- [ ] `feat` 新功能
- [ ] `refactor` 重构（不改变行为）
- [ ] `perf` 性能优化
- [ ] `docs` 文档
- [ ] `test` 测试
- [ ] `chore` 构建 / 依赖 / 工具链
- [ ] `security` 安全加固

## 自检清单

- [ ] 已阅读 [`CONTRIBUTING.md`](../CONTRIBUTING.md)
- [ ] 本地四项门禁 + 覆盖率声明核对 + 防线变异复验全绿（见下）
- [ ] 新增功能附带测试；修复缺陷附带能复现该缺陷的测试
- [ ] 测试自包含（不依赖网络 / API Key / CPT 安装），且不写入仓库目录
- [ ] 如涉及第三方组件，已同步更新 [`THIRD-PARTY-NOTICES.md`](../THIRD-PARTY-NOTICES.md)
- [ ] 如属用户可见的行为变化，已更新 `README.md` / `docs/`
- [ ] 已在 [`CHANGELOG.md`](../CHANGELOG.md) 的 `Unreleased` 下记录

## 门禁验证结果

```powershell
.\.venv\Scripts\ruff check .
.\.venv\Scripts\ruff format --check .
.\.venv\Scripts\mypy src/ai_network_suite
.\.venv\Scripts\python -m pytest --cov
.\.venv\Scripts\python scripts/check_doc_numbers.py
.\.venv\Scripts\python scripts/mutation_check.py
```

> 其中 ruff / ruff format / mypy / pytest 四条与 CI 执行的命令**逐字一致**，第 5、6 条也与 CI 的步骤一致
> （由 `tests/test_repo_hygiene.py` 断言）；
> 最后一条在覆盖率收集**之后**跑：它核对文档里写的整体覆盖率是否等于实测值
> （改了覆盖率就必须同步 README ×2 / docs/02 / pyproject.toml 四处数字）。
> 不要在这里写更窄的范围（例如 `src tests`），否则会出现"文档全绿、CI 变红"。

<!-- 粘贴实际输出摘要，例如 "All checks passed / Success: no issues / <pytest 的通过数>" -->

## 对 `.pkt` 生成的影响

<!--
若改动涉及 topology_builder / pkt_crypto，请说明：
  1) 是否改动坐标以外的 .pkt 结构？（应当只改坐标）
  2) 是否已在 CPT 中实测打开、保存、重开？
  3) 修改了哪些已知约束（CON-01 ~ CON-09，见 docs/ARCHITECTURE.md 第 5 节）？若无，请说明为什么没影响。
若与 .pkt 无关，写"不涉及"即可。
-->

## 破坏性变更

<!-- 有则说明升级方式；无则写"无" -->
