# 架构说明

本文档说明项目的模块划分、两条核心链路的数据流，以及若干**看起来可以简化、
但实际上不能动**的设计决策。

---

## 1. 分层视图

```
┌─────────────────────────────────────────────────────────────┐
│ 入口层                                                        │
│   gui_app.py（tkinter 面板 + 自检模式）  main.py（CLI）        │
│   两者都只是 pipeline 的薄封装                                │
├─────────────────────────────────────────────────────────────┤
│ 业务层                                                        │
│   pipeline.py        —— 业务序列的唯一实现                    │
│   nlp_parser.py      —— LLM 交互、重试、JSON 稳健解析          │
│   cli_generator.py   —— 离线（不调用 LLM）的 CLI 配置生成      │
├─────────────────────────────────────────────────────────────┤
│ 领域层                                                        │
│   roles.py           —— 设备角色识别（唯一来源）               │
│   topology_quality.py—— 防呆检查 + 确定性修复                  │
│   layout.py          —— 分层布局引擎                          │
│   models.py          —— Pydantic 数据模型                     │
├─────────────────────────────────────────────────────────────┤
│ .pkt 与资源层                                                 │
│   topology_builder.py—— 规格 -> .pkt（模板银行 + 骨架克隆）    │
│   topology_reader.py —— .pkt -> 拓扑摘要                      │
│   pkt_crypto.py      —— 加解密桥（唯一实现）                   │
│   _vendor.py         —— vendored Unpacket 导入桥（唯一注入点）  │
│   resources/         —— 骨架、模板银行、兼容性夹具             │
├─────────────────────────────────────────────────────────────┤
│ 基础设施                                                      │
│   paths.py           —— 资源/数据目录解析（唯一入口）          │
│   app_config.py      —— config.json 读写（原子写入）           │
│   xml_safe.py        —— 安全 XML 解析（defusedxml）            │
│   spec_contract.py   —— 拓扑规格结构契约（畸形输入定位报错）    │
│   logging_setup.py   —— 日志与密钥脱敏                         │
└─────────────────────────────────────────────────────────────┘
```

依赖方向自上而下，**不存在反向依赖**：基础设施不知道业务，业务不知道界面。
`pipeline.py` 不导入 tkinter，因此可以独立单测。

---

## 2. 链路一：自然语言 → 带配置的 `.pkt`

```
自然语言
   │
   ▼
nlp_parser.generate_topology_spec()        ← LLM 产出结构化 JSON 规格
   │   · 传输层：只对连接失败/超时做指数退避重试（参数/头/URL 类错误立即失败）
   │   · 解析层：剥离 Markdown 围栏与前后杂文、最多 3 次尝试（≤2 次重试）、json_mode 交替开关
   │   · 校验层：设备名唯一且不超长、类型白名单、端口白名单修正（含 1..24 下界）、链路引用校验
   ▼
topology_quality.sanitize_topology()       ← 确定性修复（不依赖模型自觉，且**不改写入参**）
   │   · 移除接入交换机之间的互连（防物理环路）与自环链路
   │   · 把违规主机（PC 接到核心/路由器）改接接入交换机
   │   · 端口按归一化形式查重（大小写/前导零/`Fa` 简写视为同一端口）
   ▼
topology_builder.has_template / drop_devices  ← 无模板型号优雅降级
   │
   ▼
layout.compute_layout()                    ← 计算坐标（纯函数，不碰 XML）
   │   · 角色分层 → 层内重心排序降交叉 → 整齐树坐标分配 → 归一化
   ▼
topology_builder.build_topology_xml()      ← 在骨架上克隆重建
   │   · 克隆模板银行中的设备，改写 NAME / SAVE_REF_ID / DEV_ADDR
   │   · 显式写 WORKSPACE/LOGICAL 坐标
   │   · 每台设备独立物理槽 UUID + PHYSICALWORKSPACE NODE
   │   · 克隆真实 LINK 模板，改写端点、着色、估算长度
   │   · 注入 ISP 默认路由
   ▼
pkt_crypto.encrypt_xml_bytes()
   │   qCompress → Stage-2 混淆 → Twofish-EAX → Stage-1 混淆
   ▼
.pkt 文件
   │
   ▼
topology_quality.check_topology_quality()  ← 输出架构质量建议（不阻断）
```

## 3. 链路二：`.pkt` → 逐设备 IOS 配置

```
.pkt / .xml
   │
   ▼
pkt_crypto.decrypt_pkt_bytes()
   ▼
xml_safe.fromstring()                      ← defusedxml：拒绝实体膨胀/外部实体
   ▼
topology_reader.parse_topology_xml()
   │   · 兼容 6.1 与 8.2 两种引用方式（索引 / save-ref-id）
   │   · 端口名权威来源为 LINK；带 IP 的端口按类型启发式命名
   │   · LINK 引用的端口若不在设备端口列表则自愈补入
   │   · 标注非网络设备（configurable=False）
   ▼
紧凑拓扑摘要（LLM 友好文本）
   ▼
nlp_parser.generate_configs_from_topology()  ← LLM 产出逐设备配置
   ▼
_deterministic_fixes()                     ← ISP 默认路由兜底、Server CPT 提示
   ▼
逐设备 running-config
```

---

## 4. 为什么某些"冗余"其实必要

### 4.1 为什么不直接让 LLM 写 XML

模型输出不可控。让它写 XML 意味着任何语法/字段偏差都会产出**打不开的文件**，
且错误难以定位。当前设计把模型的输出限制在**结构化 JSON 规格**这一窄接口，
XML 的每个字节都由代码生成——出问题时一定是我们自己的 bug，可以复现与修复。

### 4.2 为什么布局引擎完全不看模型的坐标

模型给出的坐标在语义上不可靠（它没有画布概念）。坐标全部由 `layout.py` 计算，
模型只负责"有哪些设备、怎么连"。这也让布局可以脱离 LLM 独立测试。

### 4.3 为什么每台设备要有独立物理槽 UUID

实测结论：多台设备共享同一物理槽时，CPT 保存后会写出损坏的物理工作区数据，
表现为重开后崩溃或画布空白。因此每台设备都必须有唯一 UUID，
并在 `PHYSICALWORKSPACE` 中注册对应的 `NODE`。

### 4.4 为什么坐标要显式写到 `WORKSPACE/LOGICAL`

设备子树里存在**两组** `X`/`Y`：逻辑工作区（`WORKSPACE/LOGICAL`）与
物理槽（`WORKSPACE/PHYSICAL_CPUR`）。早期实现用 `element.iter("X")` 批量赋值，
会同时命中这两组——只是恰好因为"随后再覆盖物理槽"的调用顺序才没出错。
现在改为精确定位 `WORKSPACE/LOGICAL/X`，消除对调用顺序的隐式依赖。

### 4.5 为什么 `tools/unpacket` 不做成子包

它是上游的**未修改副本**（MIT）。保持与上游字节一致，可以让许可与署名审计
变得简单（`THIRD-PARTY-NOTICES.md` 里可以明确写"未作任何修改"）。
代价是它的内部使用顶层绝对导入，因此需要把该目录 `append` 到 `sys.path`
（**追加到末尾**而非插到最前：插到最前会让该目录优先于标准库，
里面的任意 `*.py` 都能劫持后续的新导入）。这段注入被收敛在 `_vendor.py`
这一个地方（早期版本分散在两个模块里）；缺该目录时会抛带中文说明的
`RuntimeError`，而不是让 `import Decipher` 抛裸 `ModuleNotFoundError`。

### 4.6 为什么 `config.json` 的定位要显式解析

包化之前 `app_config.py` 位于仓库根，`dirname(__file__)` 恰好等于项目根。
模块移入 `src/ai_network_suite/` 之后，同一写法会把**含 API Key 的配置文件
写进源码包目录**。这类"移动文件导致的静默行为变化"很难在测试中发现，
因此改为 `paths.app_dir()` 显式解析（打包=exe 同目录 / 源码=向上探测
`pyproject.toml` 得到仓库根 / 可用环境变量覆盖）。

### 4.7 为什么布局策略保留 `grid`

`grid` 是重构前的 3 列网格行为。保留它有两个作用：
一是作为**对照基线**（测试里直接比较"旧网格 5 处交叉 vs 分层 0 处交叉"），
二是布局算法在极端输入下若有退化，用户有可回退的选项。

---

## 5. 不可破坏的格式约束

以下约束来自对真实 CPT 文件的逆向实测。改动 `topology_builder` / `pkt_crypto`
之前请先读这一节：

| 编号 | 约束 | 违反后果 |
| --- | --- | --- |
| CON-01 | 仅支持 8.2.0.0162 内部格式重加密 | 其它版本无法重打包 |
| CON-02 | 设备模板必须与骨架同代（8.2.0） | CPT 无法打开 |
| CON-03 | 空元素必须写成显式开闭对（`short_empty_elements=False`） | 自闭合 `<A/>` 被判 Incompatible |
| CON-04 | 每台设备独立物理槽 UUID + `PHYSICALWORKSPACE` NODE | 保存后重开崩溃 |
| CON-05 | 链路必须克隆真实 LINK 模板并保留完整 `CABLE` 字段 | CPT 解析失败 |
| CON-06 | 布局改动只改坐标，不改结构 | 触碰脆弱格式面 |
| CON-07 | 不写入未经实证的枚举值 | 例如 `eCrossOver` 未被验证，故未启用 |
| CON-08 | 不得降低既有质量（测试全通过、exe 可构建、`.pkt` 可打开） | 升级不得引入回归 |
| CON-09 | 保持"用户自供 API Key + 可离线"的定位 | 不引入强制云依赖 |

---

## 6. 扩展点

| 想做的事 | 改哪里 | 注意 |
| --- | --- | --- |
| 支持新设备型号 | `resources/templates/` + `collect_templates` | 模板必须与骨架同代 |
| 调整布局策略/间距 | `layout.LayoutOptions` | 保持确定性；补测不变量 |
| 新增 API 提供商 | `api_providers.py` | 需为 OpenAI 兼容协议 |
| 修改提示词规则 | `nlp_parser.py` 的 `*_PROMPT` 常量 | 与 `topology_quality` 的判定保持一致 |
| 新增场景模板 | `topology_scenarios.py` | 选择后仍可编辑 |
| 改设备角色判定 | `roles.py`（唯一来源） | 不要再在别处写正则 |

---

## 相关文档

- [`FILES.md`](FILES.md) —— 逐文件职责说明
- [`02-企业级升级需求分析.md`](02-企业级升级需求分析.md) —— 需求条目、验收标准、ADR
- [`01-完成度评估报告.md`](01-完成度评估报告.md) —— 改造前的基线评估
- [`../CONTRIBUTING.md`](../CONTRIBUTING.md) —— 开发环境与门禁
