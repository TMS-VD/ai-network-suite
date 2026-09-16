---
name: Bug 报告
about: 报告可复现的缺陷（请勿用于安全问题）
title: "[Bug] "
labels: ["bug"]
assignees: []
---

<!--
安全漏洞请勿在此提交：见 SECURITY.md
提交前请先搜索既有 issue，避免重复。
-->

## 环境

| 项 | 值 |
| --- | --- |
| 版本 / 提交 | <!-- 例如 v0.2.0 或 git rev-parse --short HEAD --> |
| 运行方式 | <!-- 源码运行 / dist\NetConfigSuite.exe --> |
| 操作系统 | <!-- 例如 Windows 11 23H2 --> |
| Python 版本 | <!-- 仅源码运行时需要，例如 3.10.6 --> |
| Cisco Packet Tracer 版本 | <!-- 仅涉及 .pkt 打开失败时需要 --> |

## 复现步骤

1.
2.
3.

## 期望行为

## 实际行为

## 日志与报错

<!--
源码运行：设置 AI_NETWORK_SUITE_LOG_LEVEL=DEBUG 后复现，粘贴相关日志。
打包运行：日志在同目录的 ai-network-suite.log。

注意：日志已自动脱敏 API Key，但仍请自行检查一遍再粘贴。
-->

```
（粘贴日志）
```

## 附加信息

<!--
涉及生成的 .pkt 时的排查建议：
  1) 用 --selftest 确认打包产物自身正常（**必须等待它跑完**：exe 是 GUI 子系统产物，
     直接 `& .\dist\NetConfigSuite.exe --selftest` 会立刻返回、无输出、退出码为空）：
     (Start-Process .\dist\NetConfigSuite.exe -ArgumentList --selftest -PassThru -Wait).ExitCode
     Get-Content .\dist\selftest.txt | Select-Object -Last 5
     退出码非 0（或报告里出现 RESULT=FAIL）说明产物有问题，请把完整输出附上；
  2) 说明是"CPT 打不开"还是"能打开但布局/连线不对"；
  3) 若为布局问题，请附上你使用的需求描述，以及期望的设备排布。
-->
