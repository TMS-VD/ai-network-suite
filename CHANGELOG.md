# 变更日志

本文件记录本项目的所有重要变更。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。
> **分类说明**：`Added` 新增 · `Changed` 变更 · `Fixed` 修复 · `Removed` 移除
> · `Security` 安全 · `Docs` 文档 · `BREAKING` 破坏性变更
>
> **本版起，条目按「问题 → 原因 → 解决」写**（用户 2026-09-18 指定）。理由很直接：
> 改动清单回答不了"为什么会有这个改动"，而后人真正需要的是"这个坑当时是怎么踩进去的、
> 最后靠什么判据收口"。本项目十六轮对抗式复核里**同一类错误踩两次以上的有四处**，
> 每一处都是靠**换判据**才真正收口的——判据只留在提交信息里就会丢，写进这里才留得住。
> 分类标题保留，便于按类型检索。

---

## [Unreleased]

（暂无未发布变更。）

## [0.3.0] — 2026-09-18

第十三~十七轮的功能版：设备库 6 → **52 个型号**（4 → 10 个设备类别），连接方式从写死的
一条铜缆直通扩到**六种介质**并在真实 CPT 里打开成功，两个功能都有了内置提示词预设。
**本版无破坏性变更**：不写 `cable` 字段时的产物与 `0.2.2` 完全一致（有用例钉着）。

### Added

#### 1. 连接方式可选：从"一条写死的铜缆直通"到六种介质

- **问题**：用户问"如图所示的连接方式没有专门存入过……模型是否能根据需要使用不同的
  连接方式"。答案是**改之前不能**——所有链路都写死骨架里那一条铜缆直通。
- **原因**：`spec` 的链路只有 `src/src_port/dst/dst_port` 四个字段，没有表达介质的位置；
  构建层也只认一种 `<CABLE><TYPE>` 写法。
- **解决**：新增 `links[].cable`（`straight` / `cross` / `serial` / `coaxial` / `phone` /
  `fiber`）与 `links[].dce`（串口 DCE 在哪一端）；中英文别名都收（`交叉线` / `crossover` /
  `StraightThrough`…）。取值与 XML 结构**逐字取自 CPT 官方示例**，不是猜的：CPT 8.2.2
  安装目录 `saves/` 下有 Cisco 自带的 **263 个示例拓扑**（解密成功 238 个 / **800 条链路**），
  全部统计后得到 `eCrossOver` **144 条**（83 个文件）、`eSerial` 58 条、`eCoaxial` 11 条、
  `eOctal` 8 条、`ePhoneLine` 2 条、`eUsb` 2 条、`eCustomIOLink` 112 条。由此得到两条此前
  不知道的格式事实：
  - **`CABLE/TYPE` 只有铜缆以太网才有**——因为只有它有两种物理线；串口/同轴/电话线/USB/IoT
    线在 CPT 里各只有一种线，官方 800 条链路里这个元素**根本不存在**；
  - **`LINK/TYPE` 必须跟着介质一起改**（只改内层会得到官方数据里从未出现过的组合）。

  新增 `capabilities.CABLE_METHODS`（连接方式登记表）：一种介质登记一行——CPT 外层枚举 /
  内层枚举 / 是否需要额外字段 / 能接哪些电气类型 / **证据等级**；构建层按表写 XML，
  提示词的可选清单也从表生成。契约层对**不认识的取值直接报错并列出合法值**，而不是让
  `"corss"` 这种错别字静默退回直通——那会表现为"我要的交叉线没生效"，且一条告警都没有。
  **不写 `cable` 时行为与历轮完全一致**（铜缆直通），不引入回归。
  `tests/test_cable_methods.py`（17 个用例 / 20 subtests）钉住枚举逐字正确、非铜缆**不写**
  `CABLE/TYPE`、串口带 DCE 字段、DCE 可放在任一端、**不指定 `cable` 时产物不变**、
  错别字与光纤在契约层被拒。

#### 2. 端口名以实测为准（`capabilities.MODEL_PORT_NAMES`）

- **问题**：`1841` 的串口在代码里叫 `Serial0/0`，用户实测是 `Serial0/0/0`（三段式）；
  `Switch-PT` 只有 `FastEthernet4/1`、`4/2`。端口名写错 → CPT 直接打不开文件。
- **原因**：`.pkt` 里**只存电气类型、不存端口名**（`<PORT><TYPE>eSerial</TYPE></PORT>`），
  CPT 自己按模块/插槽布局推名字——**端口名无法从文件里反解**，只能实测。
- **解决**：把用户实测确认过的端口名登记成表，解析器**优先查表**，查不到才退回按电气类型
  推导。**未实测的型号不猜**：宁可按电气类型推导、再由"端口必须存在"守卫拦下，也不写一个
  看起来合理、实际不存在的名字——那正是让 CPT 打不开文件的原因。
  （`1841` → `Serial0/0/0` / `Serial0/0/1`（需插 WIC-2T 卡）/ `FastEthernet0/0`、`0/1`；
  `2621XM` → `Serial0/0`；`CoAxialSplitter-PT` → `Coaxial0`/`1`/`2`；
  `Cable-Modem-PT` / `DSL-Modem-PT` → `Port 0`、`FastEthernet0/0`；
  `Analog-Phone-PT` → `Port 0`；`Switch-PT` → `FastEthernet4/1`、`4/2`。）

#### 3. 设备库：6 → 52 个型号，`capabilities.py` 成为唯一真源

- **问题**：常用设备只有 6 个型号；而剩下的"防火墙 / 无线 AP / 无线控制器 / 无线路由器 /
  集线器 / 网桥 / 中继器 / 嗅探器"横跨 20 多个 CPT 类型，**必须新增设备类别**才能用。
- **原因**：类别与端口命名的事实原本散在多张表里（端口语法、兜底白名单、默认口、端口上限、
  布局层级各一份），**同一个事实写在四处，改一处漏三处**——第十三轮已经因为"语法表 vs
  范围表"混用砍掉过 `3650` 的 4 个口。
- **解决**：`capabilities.DEVICE_CLASSES` 作唯一真源，下游五张表全部**派生**（新增一个设备
  类别只改一行，下游五张表自动跟上）；模块内同时登记每个类别的**端口名证据等级**
  （`verified` = 与真实 `.pkt` 里写入的链路端口名逐字一致；`inferred` = 按真机 IOS 命名
  惯例推定），**不把"推定"说成"实测"**。型号 6 → 27（用户提供 CPT 五大类：192 台设备 /
  144 个型号，定向提取而非全量倒入）→ 48（补齐全部"有铜缆口"的常用设备）→ **52**。
  新增 `tests/test_device_library.py`（17 个用例 / 117 subtests）与
  `tests/test_device_classes.py`（24 个用例 / 252 subtests）。

#### 4. 配置需求预设与空需求默认词（第十七轮，用户指定）

- **问题**：功能②「生成配置指令」此前**没有任何预设**（需求框里只有一句硬编码占位提示），
  而用户要求"两个功能的模板预设增加"，并要求功能② 需求留空时也能**自动生成最佳配置指令**。
- **原因**：预设只做给了功能①（`topology_scenarios`）；空需求被当成错误拦下。
- **解决**：
  - 功能① 场景模板 **4 → 8 个真实场景**（+「自定义」）：新增单臂路由、中型园区网
    （核心-汇聚-接入）、企业边界 + DMZ、双出口冗余；全部对齐 `TOPO_GEN_SYSTEM_PROMPT`
    的硬性规则（三层架构、内网主机不直连出口、接入交换机之间禁止互联、双上行冗余、
    设备 1~12 台），型号逐字取自 `roles.MODEL_CATALOG`（写错型号会被判"型号与类型不符"）。
  - 新增 `config_scenarios.py`：**6 个配置预设**（+「自定义」）与内置默认提示词
    `DEFAULT_CONFIG_PROMPT`——它同时是首个预设「默认（自动最佳配置，推荐）」的正文，
    **同一个字面量只有一处**（改一处两处同步，无需重复维护）。
  - GUI 新增「配置模板」下拉框：选中即填充、选「自定义」清空（与功能① 同构）。
  - **空需求的行为两个功能有意不一致**：① 继续拦截（用户原话"这是无意义的生成"）；
    ② 改用默认词并**填回输入框**（可见、可改），CLI 同步放开（`--topology` 不带 `--input`
    时走**同一份**默认词，并把该需求打印出来——命令行用户看不到输入框，得知道模型读了什么）。
  - 默认词明确写"**不要反问，也不要要求我补充信息**"——功能② 的系统提示词虽已写了"不追问"，
    但"请提供更多细节"仍是最容易出现的退化回答，用户什么都没拿到。

### Changed

#### 5. 布局、导出与"界面显示 ≠ 产物"（全部由用户实测点出）

- **旧版 3 列网格布局从界面摘除**。问题：`grid` 是重构前"按规格数组下标摆位置"的算法，
  不感知设备角色与网络层次，大拓扑下设备与布线乱成一团。用户原话："旧版的布局方式没有
  意义了，完全没法正常布局，会导致组件、布线混乱，全部采用新的布局策略即可。"
  解决：GUI 的下拉框只剩**分层**一项，但 **`grid` 的实现保留**作对照基线
  （`--layout grid`、`TestGridFallback`、以及"旧网格 5 处交叉 vs 分层 0 处交叉、
  父设备居中偏差 466.7px vs ≤0.05px"的对比图与断言都还在）。
- **功能① 的输出终于能导出**。问题：输出栏里的【拓扑生成成功】/跳过设备/警告/架构质量
  建议/完整「拓扑规格 JSON」只能手动复制，点"导出配置 .txt"会弹"无可导出内容"——因为
  那个按钮读的是功能② 的 `last_cfg_result`，而功能① 执行时**故意把它清空**。用户原话：
  "功能① 的信息导出可以便于审查或溯源，以此来排查问题。" 解决：新增「导出拓扑信息」
  按钮，导出到 `<选定目录>/<时间戳>-topology/`：`生成信息.txt`（输出栏全文，已脱敏）
  ＋ `config/<设备名>.txt`（每台设备的配置，可直接粘进 CPT 的 CLI）。
- **导出对话框的默认目录跟随产物所在文件夹**：①的导出默认落在①的 `.pkt` 所在目录，
  ②的默认落在②选中的 `.pkt` 所在目录（拿不到则交给对话框自己的记忆，不瞎猜）。这样
  "这个 `.pkt` 是哪次生成、当时给了什么警告"能放在一起溯源。
- **同层设备的左右关系不再随机**。问题：并列项退化成"模型恰好给的数组顺序"，同样的需求
  每次生成可能左右互换，读图的人得重新找设备。解决：`layout._natural_key()` 做**确定性
  并列打破**（主序仍是重心法，保住 0 交叉这个可量化质量），并列时按名字自然序
  （`SW1` 在 `SW2` 左边、`PC1..PC4` 从左到右、`SW2` 排在 `SW10` 前）。实测把 spec 的设备
  数组**反转**后重新布局，每层左右排列**完全相同**。
- **界面显示 / 导出 `.txt` / `.pkt` 三者不一致（少一行默认路由）**。问题：用户实测发现
  `配置文档.txt` 里 ISP1 是 9 行、而 `.pkt` 内部是 10 行（总计 108 vs 109）。原因：
  `topology_builder._inject_isp_default_route` **只往 XML 里塞**那行
  `ip route 0.0.0.0 0.0.0.0 <WAN 口>`，没有写回 spec——而界面「拓扑规格 JSON」与
  「导出配置 .txt」读的都是 spec，用户照导出文本核对会以为"生成漏了东西"。解决：新增
  `topology_builder.inject_isp_default_route(spec, links)` 并在 `build_pkt` **之前**调用，
  使三者逐行一致；XML 侧的同名注入保留为**幂等**双保险。另外补上"设备**没有** `config`
  键时也要补路由"的分支——此前会被静默跳过。
- **PC / Server 的配置被静默丢弃**。问题：功能② 已文档化的"Server 的 CPT 图形界面配置
  步骤"、"PC 的 DHCP 说明"在导出的 `.txt` 里看得到，写进 `.pkt` 却一个字都不剩
  （用户实测那份 `配置文档.txt` 有 SRV1 段落，而 `.pkt` 里 SRV1 的 LINE 数是 0）。
  原因：`PC-PT.xml` 与 `Server-PT.xml` 的顶层只有 `<ENGINE>` 与 `<WORKSPACE>`，
  **根本没有 `RUNNINGCONFIG` 节点**，而 `_clone_device` 写的是 `if rc is not None:`。
  解决：缺节点时按需创建（网络设备本来就有该节点，所以此前一直没暴露）。
- **导出的配置 `.txt` 是 CRLF**：GUI 用 `open(..., "w")` 在 Windows 文本模式下会把 `\n`
  翻成 `\r\n`，而仓库把 `.txt` 声明为 LF（用户把试验产出放在仓库里就会绊倒
  `test_declared_lf_extensions_are_really_lf`）。解决：导出改 `newline=""`——产出全 LF，
  且配置文本粘进 CPT 的 CLI 时不会夹带多余的 `\r`。
- **导出文件名同秒覆盖**：连续两次导出落在同一时间戳目录里会静默覆盖（写用例时发现的
  **真缺陷**）。解决：同秒连点追加 `-2`/`-3` 序号。
- **本地试验产出目录未忽略**：`测试示例/`（用户放生成物的地方）未进 `.gitignore`，
  其内容会被仓库卫生用例扫到。已加入。

#### 6. 配置"合理推测补全"（`config_completion.py`）——由能力测试驱动

- **问题**：用户给的测试方案（预设完整拓扑 + 专业提示词作对照，再逐级简化提示词）实机跑
  下来：**结构性要求三档全对**（19 个字的提示词也能搭出完整三层结构、双上行冗余、VLAN、
  型号、端口全对），但**"用户没说的必需件"缺失率 100%**——DHCP 池、`ip helper-address`、
  出口 `Loopback` 三档都没补，连明确写了"内网要有 DHCP 与 DNS 服务"的那一档都没落地。
  后果是致命的：PC 的 config 是空的（按设计"通过 DHCP 获取"），而**全网没有一个 DHCP 池**，
  仿真里没有一台 PC 能拿到 IP。
- **原因**：把"必需件"寄托在提示词上，而提示词管不住模型。
- **解决**：不再指望提示词，由确定性代码补齐并**逐条告知用户**（进输出栏与报告）：Server
  静态地址（按**实际接线**推出所在 VLAN 的 `.254/24`）、每个终端 VLAN 的 DHCP 池（网关
  取自该 VLAN 的 SVI）、SVI 下的 `ip helper-address`、出口 Loopback、防火墙 NAT
  （`access-list` + inside/outside 标注 + `overload` + 回程静态路由）。契约：**幂等**
  （补两次 == 补一次，配置与说明都不重复）、不改写入参、**不写错**（不给直连网段写静态
  路由；推不出数据通路就不补）。效果：极简提示词下配置要素命中 **8/13 → 13/13**，
  三档全部 13/13。
- **顺带**：型号目录 `roles.MODEL_CATALOG` 成为单一事实源 + `canonical_model()`
  （`3560` / `C3560` / `WS-C3560` / `Catalyst 3560-24PS` / `MultiLayerSwitch` 一律归一为
  `3560-24PS`），提示词的型号清单由目录**生成**、不再硬编码；并修掉一条**比代码落后一轮的
  提示词**——原文写"链路端口只用 FastEthernet，当前不支持 GigabitEthernet 链路"，等于
  **主动劝模型不要用千兆口**，而用户手上的 2901 / ISR4321 / 3650 只有千兆口。

#### 7. 预设扩容的连带改动与防线（第十七轮）

- 功能② 新增「配置模板」下拉框使窗口变高（1266px），`docs/images/gui-main.png` 已按当前
  界面重新渲染——逐像素新鲜度用例守住它，界面改了截图不改就会红。
- 新增 `tests/test_quality.py::TestConfigScenarios` 与 `tests/test_gui_app.py` 两组用例：
  预设**标题唯一**、正文非空、除「自定义」外都能填进输入框、`DEFAULT_CONFIG_PROMPT` 与
  首个预设**是同一个对象**（单一真源）；两个下拉框的标题**显示宽度**（按东亚宽字符
  占两格计）≤ 控件 `width`——这是 `docs/02` UI-3「下拉框文字被截断」的机器化防线，
  **新增长标题忘了调 `width` 会直接红**。

### Fixed

#### 8. 三个"扩库之后才暴露"的真缺陷（第十三轮）

- **千兆口不可用**：`eCopperEthernet` 与 `eCopperGigabitManagement` 缺失于端口前缀表，
  于是 `829` 的两个以太口、`5505` 的全部八个口**直接消失**（可用端口数为 **0**）。
- **`MultiLayerSwitch` 推导不出端口**：这一 CPT 类型名与我们的规范名不同形。
- **端口数被 24 口兜底砍掉**：`3650-24PS` 这类型号的上行口被截。
- 另有 **未知电气类型不再产出 `Port0/N` 这种编造名**：旧实现对任何不在前缀表里的电气类型
  都返回 `Port0/N`；实测设备库 192 台设备里这样的端口有 **149 个**
  （蓝牙 / 无线 / 同轴 / 电话线 / 空模块槽）。它们不是链路端点，却在端口清单里"看着像端口"。
  现在 `_derive_port_name` 对非链路端点返回空串，调用方明确丢弃。
- **`capabilities.classify` 对自己的输出不幂等**：类别表里只登记了 CPT 的写法
  （`accesspoint`、`wirelesslancontroller`），没有登记**我们自己的类别名** `ap` / `wlc`——
  而提示词教模型写的就是 `ap` / `wlc`，于是 `classify("ap")` 返回 `None`。补齐规范类别名，
  并加一条通用断言 `classify(classify(t)) == classify(t)`。此前没被发现，是因为用例只传过
  CPT 类型名，从没传过规范类别名。
- **型号归一误配**：逐字写规范名 `AccessPoint-PT` 被解成 `AccessPoint-PT-A`。根因是短别名
  （`ap` / `apa` / `apn`…）与"包含式回退"相互作用（`raw` 里含子串 `ap`，回退就命中另一台
  设备）。解决：照抄规范名走**精确匹配**，并把本轮 21 个型号的别名收敛为完整写法
  （不再登记两三个字母的缩写）。
- **端口编号：交换机与路由器规则不同**（实测确定）：交换机**跨电气类型连续**编号
  （`3560-24PS` 的上行口是 `Gi0/25`、`Gi0/26`；`IE-2000` 此前因 4 个空模块槽被命名成
  `Port0/1..4` 而把千兆口顶到 `Gi0/5`、`Gi0/6`）；路由器**按电气类型各自编号**
  （`1841` 是 `Fa0/0`、`Fa0/1` 加串口 WIC；`CGR1240` 是 `Gi0/0` + `Fa0/0..0/3` + `Gi0/1..0/2`）。
  本轮一度把路由器也改成"连续编号"，于是 `1841` 的百兆口变成 `Fa0/2`、`Fa0/3`——
  **把上一版已交付的端口名整体后移**，属于兼容性破坏；是在生成设备清单时看到
  `1841: Serial0/0、Serial0/1、FastEthernet0/2` 才发现并回退的。两条规则现分别钉在
  `capabilities.GLOBAL_INDEX_CLASSES`（只含 `switch`）与
  `test_routers_count_each_interface_family_separately` /
  `test_switches_count_continuously_across_families`。

#### 9. 生成的 `.pkt` 被 CPT 判为 "not compatible with this version"、画布空白

- **问题**：用户实测报告。根因：`连接方式对照.pkt` 里给 **2811** 写了串口链路
  `Serial0/0/0`，而 2811 的模板里**只有 2 个 FastEthernet、没有任何串口**——链路指向一个
  **不存在的端口**。
- **原因（更根本）**：`nlp_parser._fix_port` 的"兜底值"是 `default_port_for()`，它在型号
  已知时返回的**可能就是错的入参本身**（串口语法合法 → 原样返回），所以错误一路流到产物，
  直到用户在 CPT 里才发现。
- **解决**：三层修复——
  1. `_fix_port`：型号已知但端口不在模板里时**必须换成真实端口**，且**优先同族**（要串口
     就给串口，写错编号能救回；该型号真没有这类口才降级）；
  2. **`topology_builder.build_pkt` 新增产物层守卫**：任何链路引用了该型号不存在的端口 →
     **直接报错并列出该型号真实可用的端口**，绝不再写出坏文件。这条守卫是"防弹衣"：无论
     错误从 LLM、手写 spec 还是离线解析器进来都拦得住；型号缺失时**放行**（没有事实依据，
     不能凭语法猜）；
  3. 对照包重做：串口演示改用**真正带串口的 1841**（`Serial0/0`、`Serial0/1`），并在生成
     脚本里加了"逐链路核对端口真实存在"的自检——不给用户送坏文件。

#### 10. 离线解析路径的两个"静默丢弃"

同一轮查出的第二、第三处缺陷，共同特征是**一条告警都没有**：

- `cable` / `dce` 被丢掉：该路径重建每条链路时只写回 `src` / `src_port` / `dst` /
  `dst_port` 四个字段，于是模型按提示词写的 `"cable": "cross"` 被无声丢弃、产物退回铜缆
  直通——用户看到的是"我要的交叉线没生效"。现在保留这两个字段，并对不认识的取值给出告警。
- 设备类型白名单仍写死 4 个：`type="firewall"` 会被判成"不受支持"、**整份 spec 生成
  失败**。改用 `capabilities.device_class` 判定，与提示词/构建层同源。

#### 11. `DCEDEV` 写成了裸数字（第十六轮，**交付前被独立核对脚本抓到**）

- **问题**：用户实测样本里 `FROM` / `TO` / `DCEDEV` **三处都是** `save-ref-id:<数字>`，
  而新写的 `DCEDEV` 漏了前缀。
- **原因**：`_make_link` 把不带前缀的设备引用直接传给了 `_apply_cable_method`——三处引用里
  只有它没走同一套前缀逻辑。
- **解决**：抽出 `topology_builder._save_ref()`，三处引用**共用同一个函数**（将来再加引用
  字段也不会漏）；用例从"有 `<DCEDEV>` 就行"改成断言**它必须等于 `FROM`、`DCEPORT` 必须
  等于源端口**；补一份**不信任生成器**的核对脚本（把落盘的 `.pkt` 重新解密再逐条断言）。
  **"生成后自己看一眼输出"不算验证**——第十四轮那次事故也是这么漏过去的。

#### 12. 两个"用户第一步就会点"的按钮（第十二轮交付后用户实测）

十二轮对抗式复核 + 六道门禁全绿之后，用户拿 `dist/NetConfigSuite.exe` **真机操作**，
立刻报出两个此前没被任何用例覆盖的缺陷：

- **U-1「测试连接」在任何有效凭据下都失败**，文案写着
  `模型输出被 max_tokens=1 截断，JSON 不完整。请调大 max_tokens（大拓扑建议 8192 以上）`，
  而真实故障（断网 / 鉴权失败 / 余额不足）反被这条消息盖住；截断被重试路径重复触发，
  输出区还刷出多条相同报错。
  - **原因**：探测用 `max_tokens=1` + `json_mode=False`（**根本不要 JSON**），而截断判定
    写在 `nlp_parser._chat()` 里**无条件**触发，消息却谎称"JSON 不完整"。
  - **解决**：`_chat()` 改为返回 `(content, finish_reason)`，把"截断是不是错误"的判断
    **下移到 `_chat_json()`**（确实需要 JSON 的那一层）；探测预算 `max_tokens=1` →
    `_CONNECTION_TEST_MAX_TOKENS = 32`，让用户真能看到模型返回；成功文案如实区分"连接
    正常但输出被截断"；"一句话都没输出就被截断"改为明确报错且消息不再谎称 JSON。
    JSON 路径的 **fail-fast 语义不变**（`max_tokens` 是请求参数，重试改不了它，失败一次
    即抛，仍由 `test_truncated_output_detected` 与 e2e 的 `requests == 1` 钉住）。
- **U-2 填完 Key、点测试、关窗口 → `config.json` 从未生成**，下次启动 Key 栏又是空的
  （用户："退出后 key 也没法保存"）。
  - **原因**：只有「保存配置」按钮会落盘；关窗直接 `destroy()`，不保存也不提醒。
  - **解决**：关窗（`WM_DELETE_WINDOW`）把**未保存**的 API 配置静默落盘后再关闭；只在
    "文本框的值与本次会话开始时不同"才写盘（避免"打开看一眼"就把默认值写成 `config.json`，
    把"配置缺失"变成"配置存在但 Key 为空"）；写盘失败只记日志 + 写输出区，**绝不阻塞关窗**。
- **本轮最重要的教训**：前面十二轮全在验**"防线是否牢固"**（字符集合取全、变异是否被杀死、
  门禁能否被证伪、快照是否逐字节一致），**没有一轮验过"这条路径用户走不走得通"**——
  `max_tokens=1` 那条探测路径**从未被任何用例覆盖**（`_work_test_connection` 在 GUI 测试里
  一直被 mock 掉，"测过 worker 会复位闩锁"被当成了"测过它了"）；"关窗要不要保存配置"
  **没人想过需要测**（需求只写了"保存配置"按钮，而按钮确实能用）。
  **`--selftest` / `--gui-smoke` 这类自动化自检证明不了可用性**：六道门禁全绿，仍然可以让
  一个"用户第一步就会点"的按钮永远失败。从此把"人工走查清单"作为发布前置项写进 `docs/02`。

#### 13. 一条**有意保留**的不一致（第十七轮，不是遗漏）

- **现象**：预设扩容后，功能② 空需求不拦，功能① 空需求**仍然拦**。
- **这是设计**：用户先提"两种功能默认内置提示词、在用户没有输入时自动填充"，当天微调
  定稿为**"功能1为空时进行阻止，这是无意义的生成。功能2为空则使用默认配置，自动生成
  最佳配置指令。"**（我先前按"两种都自动填充"写过一版，**已作废**。）
- **防复发**：功能① 的拦截**此前没有用例**，本轮补上
  （`test_topo_empty_req_still_warns_and_does_not_start`），防止哪天有人"顺手统一成
  默认填充"把它静默改掉。

### Removed

- **`octal` / `iot` / `usb` 三种连接方式记为"故意不支持"**。判据：**不是**"官方有没有这种
  连接方式"，而是"这种连接方式在**8.2 格式**（save-ref-id）里有没有样本"——本项目写的就是
  8.2 格式。第一次返工用的判据正是"官方有没有"：串口在 CPT 官方示例里有 58 条，于是我以为
  能做；结果照 `Multilevel_DNS.pkt`（**6.1 格式**）的结构拼 8.2 格式的文件，用户两次实测
  都报 **"not compatible with this version"**，画布空白。按**文件格式**分开统计后真相很清楚：

  | `LINK/TYPE` | 8.2（save-ref-id） | 6.1（整数索引） |
  | --- | --- | --- |
  | `eCopper` | 269 | 338 |
  | `eCustomIOLink` | 47 | 65 |
  | `eCoaxial` | 2 | 9 |
  | `ePhoneLine` | 1 | 1 |
  | `eUsb` | 1 | 1 |
  | `eSerial` | **0** | 58 |
  | `eFiber` | **0** | **0** |
  | `eOctal` | **0** | 8 |

  于是：提示词只列 `CABLE_METHODS` 里的取值（写不出来的东西不会出现在模型的可选项里）；
  契约层用 `capabilities.unsupported_reason()` 给出**带原因的拒绝**（"8.2 格式无样本"
  ≠ "不认识这个取值"，两者对用户的含义完全不同）；构建层的 `DCEDEV` / `DCEPORT` 代码路径
  在串口撤下的那一轮**刻意保留**了下来——这正是它能在第十六轮立刻复活的原因。
  第十六轮用户交出的 8.2 实测样本把 `eSerial` 与 `eFiber` 从 0 补到 1，`serial` / `fiber`
  随之上线；`eOctal` / `eUsb` / `eCustomIOLink` 仍未补上。

  **方法论沉淀（这两轮最大的收获）**：证据要看**目标格式**有没有样本，而不是"这个东西官方
  是否存在"。前两个诊断之所以都错，是因为它们共享同一个错误前提："官方有这种连接方式
  ⇒ 我能写对"。正确的形式是"**这个格式**有样本 ⇒ 我能写对"。这条判据的可操作形态就是：
  **请用户在 CPT 里连一条、存成文件、交回来**——第十五轮留下的四个空白，被第十六轮这一份
  文件一次填掉。

- **`capabilities.auto_cable` 不再自动选交叉线**：`PC↔交换机` 与 `交换机↔交换机` 的电气
  类型完全相同（都是 `eCopperFastEthernet ↔ eCopperFastEthernet`），`.pkt` 里没有
  MDI/MDI-X 信息，推断必然出错。现在只自动选"介质本身唯一"的同轴/电话线，铜缆一律直通；
  要交叉线就显式写 `"cable": "cross"`。（这条原先靠"遍历表时跳过 `straight`"侥幸成立——
  串口一移除就会误选 `cross`，已改成显式白名单 `("coaxial", "phone")`。）

- **`README` 路线图里一条已过时的自述**：原文写"交叉线支持：当前刻意未启用——真实 8.2
  骨架中只出现过 `eStraightThrough`，凭空写入未经实证的枚举值可能导致文件无法打开"。
  这个理由本身没错（骨架里确实只有直通），但**证据范围找窄了**：CPT 自己带了 263 个示例
  拓扑，里面的 `eCrossOver` 有 144 条。结论从"不做"改成"做"，并写清依据。

### Security

> 这是本项目最长的一段连载：`redact()` 的判据演化了**三代**，同一类错误被打了**四次**。
> 共同教训先写在前面：**凡"字符集合 / 阈值集合"判据，第一版就按类别或规则取全，并配一条
> "反向规则扫描"用例**——人工枚举永远不可能完备，"看着像覆盖全了"是靠不住的。

#### 14. 判据为什么会来回摇摆：用"形状"区分"设备名 vs 密钥"本质是启发式

- **问题**：误掩设备名 ↔ 漏掩真 Key 来回摇摆。`hostname SK-CORE-SW1` 曾被掩成
  `hostname ***`；而导出 `.txt` 写的是原样 `dev["config"]`、界面显示过 `_redact_out`，
  于是**界面显示与导出文件不一致**，用户复制到 CPT 里的内容是错的。
- **原因**：用"形状"区分"设备名 vs 密钥"**本质是启发式**，没有正解，只能在两侧取舍之间
  画一条线。
- **解决（现行判据与取舍）**：小写前缀 + 厂商二级前缀 → 掩；大写前缀 + 纯字母 → 设备名；
  游程 / 数字尾 / 单段规则；**边界全部写进 `redact()` 的 docstring + `docs/02` §0.7~§0.9
  + 用例钉住**。
  **文档化取舍（不是 bug，别再当缺陷改）**：小写前缀 + 单段纯字母的设备名
  （`sk-core` / `sk-switch` / `sk-router`）**会被掩**；真实产品路径 57 条里实测 **20 条**
  "界面 ≠ 导出"；消掉它们就会放过 `sk-abcdefghij` 这类真 Key 形态。大写前缀的同类名
  （`SK-CORE` / `SK-DISTRIBUTION`）保留。`_sanitize_api_base` **不剥 netloc**（剥标签会
  改变目标主机），该通路由出口 `redact()` 兜住；含 `sk-` / `rk-` 词根的合法主机名
  （`api.task-runner.example`）不受影响。

#### 15. 逐个被证伪的安全声明（第七~十一轮）

- **密钥与 `api_base` 粘连时原样泄漏**（第七轮 B-1，本轮唯一被**证伪**的安全声明）：厂商
  前缀规则要求 `\b` 词边界，于是"少写一个 `/`"的 `/v1sk-live-0123…` 不匹配；而 `requests`
  会把整条 URL 回显进异常 → CLI stdout / GUI 输出区 / 日志文件同时出现完整 Key（无桩真实
  网络复现）。三层一起改：① 前缀与分隔规则去掉 `\b`；② `_sanitize_api_base` 增加"路径里
  像密钥的分段整段删除"；③ `_post_with_retry` 在**源头**对原始异常文本过一遍 `redact()`。
  三层都补了端到端用例（断言**发出的 URL** 里不含秘密，不依赖出口脱敏），并入库
  `scripts/verify_no_key_leak.py` 走真实 `main.py` 复现。
- **第八轮 F-1 / F-2 / F-3（修复自己引入的同类回归）**：判据"本体总长 ≥24 即掩"误掩长设备名
  （`SK-Distribution-Access-Switch-01` → `hostname ***`）；去 `\b` 时漏给
  `_SEPARATED_SECRET_RE` 加判据，于是 `risk- assessment` → `ri***`、
  `network- attached` / `framework- generated` / `benchmark- results` /
  `work- in-progress` 同类（复核者构造的真实 48 行 IOS 配置里
  `banner motd #… risk- assessment required#` 被改坏），粘连分支的
  `network-attached` / `mask-aligned` 同样中招；`normalize_port` 的族名前缀是无边界替换，
  `GEthernet0/1` → `gigabitethernetthernet0/1`（凭空造出 `thernet`）、
  `switch0` → `serialwitch0`。
- **第九轮 Q-1：判据"两侧同时错"**。复核者用真实产品路径穷举 33 个合法设备名与 8 个真
  Key 形态：`SK-Core-Switch`、`sk-access-switch`、`SK-ACCESS-SWITCH`、
  `SK-Core-Switch-Main`、`SK-` + "A"×25 + `-01` 这 5 个**不带编号/长分段**的合法名被误掩；
  而 `sk-live-abcdef0123456789`、`sk-proj-abcdefg1234567` 这两个**分段看起来像词**的真 Key
  形态被原样放行 → netloc 通道与交付 exe 的 `--selftest` 都把完整 Key 写进
  `dist\selftest.txt`（自检报告是唯一不经 `_redact_out` 的明文落盘口）。
- **第九轮 Q-3 / Q-4：Unicode 破折号与零宽字符**。中文输入法 / 文字处理器的自动更正会把
  `-` 换成 `—`，于是 `sk—0123456789abcdef` 在真实 `main.py` 上把**完整 Key** 打进了 CLI
  输出与日志文件；零宽字符同理（`\u200e/\u200f/\u00ad/\u180e/\u061c/\u2066` 等）。
- **第十轮 R10-1：本体在 Unicode 分隔符处被截断** → 整段漏掩，含 exe 自检落盘。根因是
  本体字符类不含非 ASCII 分隔符，匹配在第一个 `—` 处截断成 `live`，于是
  `redact("xsk—live—0123456789abcdef")` 原样返回。现在本体字符类改为 `_BODY_CHAR_CLASS`
  （连字符族 + 字母数字 + 下划线族），分段切分同步用 `_SEGMENT_SPLIT_RE`。
- **第十轮 R10-4：正则二次回溯** → `_SECRETISH_SEGMENT_RE` 的高熵支路在纯字母长分段上
  16k 要 **3.9 s**（每翻倍 ×4，外推 100k ≈ 150 s），而 `api_base` 是用户可编辑字段。
  该支路移出正则、改为 O(n) 的 `_is_high_entropy_segment`（长度 + 数字位置 + 字符集三重
  判据，语义与原支路**逐例等价**）：16k → 0.48 ms、100k → 3.2 ms。
- **第十一轮 R11-1：我引入的回归**。"整段在字符集内" ≠ 旧正则的"无锚搜索"，于是旧正则能
  剥的路径分段被放过，真实 Key 尾段进 stdout / 日志。改为**游程扫描**（20 万例差分 0 差异，
  1M 72.5 ms）。
- **第十轮 R10-3：揭穿上一轮自己的假阳性核对**。"快照逐字节一致"的核对方法本身是错的
  （见 §21 的 `git hash-object` 一行）。

#### 16. 同一类错误打了四次：字符集合判据必须"按规则取全"

| 次序 | 当时的写法 | 被谁打回 | 收口方式 |
| --- | --- | --- | --- |
| 1 | 人工枚举**零宽 / 格式字符**（8 个） | 第十轮复核按 `Cf` 类别一扫，立刻找出 U+202E / U+2060 / U+061C 等未列码位（完整 Key 进 stdout + 日志） | 改为按 `Cf` 类别穷举（**161 个**码位），用例扫 BMP+SMP 逐码位断言 |
| 2 | 人工枚举**破折号族**（11 个） | 第十一轮复核按 `Pd` 一扫找出 **16 个漏的**（U+058A / 05BE / 1400 / 1806 / 2E17 / 2E1A / 2E3A / 2E3B / 2E40 / 301C / 3030 / 30A0 / FE31 / FE32 / FE58 / 10EAD），另有 7 个"形似连字符"的非 `Pd` 码位 | 按类别取全（25 个 `Pd` + 形似项） |
| 3 | 只按 `Pd` 类别取 | 第四轮同类：`Pd` 覆盖不全，且**百分号编码的 Unicode 分隔符**（`%E2%80%94`）不认 | 类别 ∈ {`Pd`,`Sm`,`So`,`Sk`,`Po`,`Pc`} 且名称含 DASH/MINUS/HYPHEN/SWUNG/TILDE/MACRON 的 **127 个码位**全部并入；补编码形态 + `unquote` 解码判族 |
| 4 | 规则表里**混进了手工项**：`U+2500` 的名称**不含**任何关键词、并不满足那张表自称的规则，却被放在"纯规则派生"的 `_DASH_LIKE_SYMBOL_RANGES` 里（后果是**静默**的：日后按注释机械重生成这张表就会丢掉它的掩码，而反向规则扫描用例照样全绿） | 第十二轮窄核查（R12-1） | 手工项移回 `_DASH_LOOKALIKES`，并给规则表加 **import 期不变量**（表 ⊆ 规则现场枚举 ∪ 手工例外清单，另有"表不得少于 100 码位"防误删）；用例侧补"表纯度"自检 |

四次都配上了**反向规则扫描**用例（用 `unicodedata.name` + `category` 现场列候选、逐码位
断言被掩），规则扩表未跟上就会红。第 4 次的校验方向刻意做成**单向**（表 ⊆ 规则）：本机
`unicodedata` 是 13.0.0 而 CI 跑 3.10 / 3.11 / 3.12 三档（14.0.0 / 15.0.0），相等断言会在
换 Python 时产生假红；"表落后于新 Unicode"由既有的反向规则扫描用例（规则 ⊆ 实现）在 CI
上红出来。行为**零变化**：`U+2500` / `U+30FC` 仍被当作分隔符（`_DASH_SEPARATORS` 去重后
仍是 131 个；原始 136 与去重 131 的差是 5 个码位同时出现在两张表里，正则字符类里冗余但
**语义无害**，不是缺陷）。

#### 17. 密钥脱敏的其他收口

- **`api_base` 的凭据剥离仍可绕过**：凭据待在**路径**（`/api_key=sk-…/v1`）、`;` 分隔的
  查询串、`%3D` 形式、`#fragment` 里时会原样进异常文本与日志。现在一律丢弃查询串与
  fragment、路径里的凭据片段也删掉；未闭合的 IPv6 地址（`https://[::1/v1`）给中文错误
  而不是英文裸 `ValueError`。
- **API Key 预检与脱敏口径不一致**：`;` / `,` / `)` / `"` 这类日志结构字符既会被 urllib3
  照发到线上，又让 `redact()` 只能掩住前半段。判据改为"无空白 / 控制字符 / 非 latin-1 /
  结构字符"，从源头拒绝。另：`U+2028` / `U+3000` 这类字符会让 `requests` 抛
  `UnicodeEncodeError`（不是 `RequestException`，会逃出重试层的收敛）。
- **尾部换行陷阱**：三个分段判据原用 `$` 收尾，`re.match("^…$", "abc\n")` 会因"`$` 允许
  结尾换行"而命中。当前调用点不可达（body 来自 `[A-Za-z0-9_\-]` 字符类），但已全部改为
  `\Z`，消除这一潜在陷阱。
- **解压上限收敛**：64 MB 上限从"只在 `topology_reader` 生效"收敛为 `pkt_crypto` 的公共
  检查，覆盖 `verify_pkt` 与 `export_device_templates`（`collect_templates.py` CLI 可达）；
  有界解压补 `eof` / `unconsumed_tail` / 长度一致性校验，截断流不再静默返回部分数据。
- **空载荷 `.pkt` 被判为损坏**（第五轮引入的回归）：`declared == 0` 时不再传
  `max_length=0`（那会让 zlib 不消费任何字节、`eof` 恒为 False）。
- **"粘连形态已修"这一声明曾被表述过宽**（第八轮 S-1 如实收窄）：实际被掩的是"粘连**且
  本体像密钥**"（含数字、或非全小写字母的长分段）。`xsk-abcdefghijkl`（连字符 + 全小写
  纯字母）与英文复合词 `network-attached` 在字符层面**不可区分**，本模块选择不掩（误掩会
  改坏用户可见的配置文本）；能力边界写进 `redact()` 与模块 docstring，并有
  `test_short_glued_forms_are_a_documented_boundary` 把取舍钉住。
- **自检报告会明文写入 `api_base`**（唯一不经 `_redact_out` 的落盘口）——已收敛，并在
  用例里覆盖 5 种形态 + netloc 形态。

### Docs

#### 18. 六种连接方式拿到真实 CPT 打开记录（2026-09-18 用户实测）

`7-六种同屏.pkt`（12 设备 / 6 链路）一次打开成功，六条链路全部正确画出——串口红色折线、
交叉线黑色虚线、光纤红色线、直通线黑色实线、同轴蓝色线、电话线带红色标记的虚线。
**六种介质结构在同一份文件里被 CPT 同时接受**，比"逐个文件都能开"更强。

这条收掉的是本项目最长寿的风险：`docs/02` §0.3 与交接文档一直写着"CPT 兼容性无法本机
验证"，`eCrossOver` 还因此**刻意未启用过一轮**。现在风险从"完全不可验证"收窄为
"**六种介质已由用户实测确认**；未列出的介质仍不可验证"。记录同时留在
`out/qv_r14/CABLE_METHODS_REPORT.md` §10.5.1 与 `如何补充连接方式.md`。

顺带记下**四种介质的写盘路径实测边界**：`PacketTracer.exe` 里确实有 `eFiber`（外层）与
`eFiberFastEthernet` / `eFiberGigabitEthernet`（端口电气类型），但 238 个官方拓扑里
**没有任何一条 `LINK/TYPE=eFiber`**；含光纤口的 6 台设备，其 `RUNNINGCONFIG` 里接口名是
`FastEthernetN/M` / `GigabitEthernetN/M`（**没有** `Fiber…`，说明我们的前缀映射是对的）。
第十五轮据此"没有样本就不写"并写成断言 `test_fiber_is_deliberately_absent` 而不是注释——
第十六轮拿到样本后，这条断言随之改写为 `test_fiber_is_supported_now_that_a_sample_exists`。
**保留这段记录的意义在于**：不支持时的写法与支持后的写法各自都有断言钉着，后人不会因为
看到"曾经不支持"而以为漏了。

#### 19. `out/*.py` 这类脚本的定位（写清楚，免得后人再踩）

第六~十六轮反复出现同一类事故：**不进仓库、不被门禁扫到的脚本**（放在 `out/` 下）出了
问题也没人拦。现约定：**要入库的脚本放 `scripts/`**（受门禁与卫生用例管辖，
`scripts/check_doc_numbers.py` 与 `scripts/mutation_check.py` 就是两次沉淀的结果）；
一次性的探针与诊断脚本放 `out/<轮次>/`（本机证据，不随仓库分发）。

#### 20. 文档数字与门禁的联动（一直在踩，现已脚本化）

测试数 / 变异数 / 覆盖率出现在 `README.md`、`README.en.md`、`docs/FILES.md`、`docs/02`、
`CHANGELOG.md`、`pyproject.toml` 六处，**加一个用例就可能要改 6~10 处**——本轮实测至少
完整循环了 10 次。现已脚本化批量同步，并把"覆盖率的唯一事实源"收敛到
`scripts/check_doc_numbers.py`（**必须在全量 `pytest --cov` 之后跑**：单跑某个测试文件会
把 `.coverage` 覆盖成子集，报 87% 之类的假失败）。

另外三处**机器可读字符串**动不得（改了门禁就红）：`docs/02` 的
`**当前 52 个变异 52 KILLED**`、本文件末尾的 `**当前 52/52 KILLED**`（两处都必须等于
`scripts/mutation_check.py` 里 `MUTATIONS` 的实际条数），以及四份文档里规范写法的整体覆盖率。
**已发布版本小节里不得出现当前测试总数**——历史条目写的是当时的实测值，把全仓库的旧数字
全局替换成新值会把历史改错（第三轮复核 A7 就是这么发生的）。

#### 21. 工程与流程：交付前踩过的坑（每条都实际发生过）

| 坑 | 现象 | 根因 | 防复发 |
| --- | --- | --- | --- |
| **交付快照被污染** | 快照从 103 件变 179 件（`.coverage`、`__pycache__`、cache 目录） | 我在快照目录里跑 pytest | 所有写盘命令改在 `%TEMP%` 副本，并**断言** `ai_network_suite.__file__` 指向副本；冻结流程写进 `docs/02` §0.8；exe 也把报告写到**自身目录**（不看 cwd），验产物前先复制 |
| **"逐字节一致"假阳性** | `extra=0 diff=0`，但其实 11 个文件不同 | `git hash-object` 会套 clean 过滤（CRLF→LF），把差异掩盖掉 | 先改 `--no-filters`；后又发现它绕过 `.gitattributes`，把两个完好的 `*.ps1`（`eol=crlf`，设计如此）误报成损坏 → 最终口径是 **`git hash-object --path=<相对路径>`** |
| **快照比对报假的 missing** | `missing=2 / extra=2` | `git ls-tree` 默认 `core.quotepath=true`，非 ASCII 路径被转成八进制转义 | 核对脚本一律加 `-c core.quotepath=false` |
| **`Path.write_text` 写 CRLF** | `nlp_parser.py` 整体变 CRLF，被自家 LF 卫生用例拦下 | Windows 文本模式把 `\n` 翻成 `\r\n` | 一律 `write_bytes(text.encode("utf-8"))` |
| **变异目标随实现改写而失效** | `[HARNESS-ERROR] 未找到变异目标片段`（**不是** KILLED） | 变异的 `old` 串与实现逐字绑死 | 每轮改完实现后跑脚本检查全部 52 条 `old` 是否仍存在；变异必须保持**合法语义 + 用例变红**，否则会被计为 error 而不是 kill（例如把元组写成 `(0x2D, 0x2D)` 会 TypeError） |
| **两条变异长期"存活"** | 门禁每次报 2 个 SURVIVED（`N4` / `G5`） | 锚点串在文件里出现多次，变异脚本 `replace(..., 1)` 只改第一处，而第一处**没有用例覆盖** | 锚点改指唯一处（或改用能覆盖的写法），并补上缺失的用例；`G5` 顺带改名为"关窗保存只捕 Exception"以免继续误导 |
| **`build_exe.ps1` 成功却返回 1** | 打印"完成"却 exit 1 | `-File` 调用继承残留的 `$LASTEXITCODE` | 脚本末尾显式 `exit 0` |
| **486px 与测试总数撞车** | 历史计数守卫假红 | `_released_sections_with_current_count` 把 UI 像素值当测试数 | 守卫加 `(?!\s*px)` 并补自测 |
| **跑门禁期间编辑源码** | 覆盖率被算成 86.90%（应为 89.08%），`check_doc_numbers.py` 报假失败 | 行号错位让**已执行的行显示为未覆盖** | **跑全量门禁期间不编辑任何源文件** |
| **往 `%TEMP%` 副本复制探针** | `21 not less than or equal to 19` + 3 个 BOM/编码用例红 | 卫生用例的超长行棘轮（`BASELINE=19`）扫整个副本树，而仓库里探针放在被 `_SKIP_DIRS` 跳过的 `out/` | **副本里只允许跑、不允许放**；要放就放副本之外，用 `PYTHONPATH` 指向副本。副本内 pytest 会生成 34 件缓存、exe 再生成 3 件，所以"逐字节核对"必须在**全新副本**上、**跑任何测试之前**做 |
| **冻结产物比对误报 FAIL** | 同一份代码被判不一致，还有 1 B / 16 B 差值 | 拿短文件名的 `compile()` 结果与冻结 PYZ 比 marshal 字节，而冻结侧 `co_filename` 是模块全名 `ai_network_suite\logging_setup.py`，必然不等 | 判据改为**递归归一 `co_filename` 后比较整个代码对象** |
| **规则表不变量换 Python 假红** | ── | 「表 == 规则枚举」这种**相等**断言受 Unicode 版本影响 | 改成单向（表 ⊆ 规则 ∪ 手工例外），反向交给规则扫描用例 |
| **二进制资产被行尾检查误伤** | PNG / `.pkt` 天然含 `0D 0A` 字节对 | 行尾检查按文本文件处理二进制 | 白名单按扩展名排除 |

#### 22. 复核成本本身（第十六轮后专门复盘过）

`pytest --cov` 单次约 100 s，`mutation_check.py` 52 条 × ~9 s ≈ 8 min；而每一轮独立复核者
又各跑一遍全量门禁 + 全量变异判杀。十六轮下来这是**最大的一笔时间开销**，且与任务难度无关。
现约定：**复核只跑受影响用例子集**，全量门禁只在交付冻结时跑一次；
复核报告也只看结论摘要与对应条目（整份读入一份 30~45 KB 的报告是另一笔无谓开销）。

---

**当前 52/52 KILLED**（变异清单条数由 `tests/test_repo_hygiene.py` 与本文档交叉校验：
脚本加了变异而这里没改，门禁会红。）
## [0.2.2] — 2026-09-15

第三轮交付前对抗式复核（**三名独立审查者**分工：声明核对 / 门禁证伪 + 变异测试 /
安全与健壮性对抗审查）的修复版本。复核**确认门禁全绿为真**，同时找出一批运行期、
数据完整性、打包与文档声明问题。逐条处置见
[`docs/02`](docs/02-企业级升级需求分析.md) 的 §0.3。

### Security

- **密钥可能经用户可见出口泄漏**：`redact()` 原先只挂在 logging formatter 上，
  而 CLI 的 `print(f"[错误] {exc}")` 与 GUI 输出区不过滤；`requests` 又会把整个
  `Authorization` 头值回显进异常文本。现在所有用户可见出口统一脱敏，并在发请求前
  拒绝含控制字符的 Key（这类 Key 也会让 requests 把 Key 回显出来）。
- **`.pkt` 解压炸弹**：解密路径原先"先全量解压再切片"，130 KB 密文可膨胀成 128 MB。
  现在在 `zlib.decompress` 前校验 qCompress 头部声明长度并有界解压，另加输入文件与
  解压结果上限；受控实现与 vendored 输出**逐字节一致**由测试锁定。
- **巨型数字引用导致 CPU 空转**：Python 3.10 上 `int()` 对超长数字串是超二次方开销
  （4 MB 数字串 ≈ 65 秒）。解析与端口修正均改为先做位数预检。
- **不可重试的错误被重试**：`InvalidHeader`/`InvalidURL` 等 `RequestException` 子类
  原先会被重试 4 次；重试白名单收敛为 `ConnectionError`/`Timeout`。

### Fixed

- **大小写/前导零端口变体绕过查重**：`FastEthernet0/1` 与 `fastethernet0/01` 曾被当成
  两个端口，于是"一个端口接两台设备"的拓扑可以写进 `.pkt`，连 `sanitize_topology`
  自己也会在"空闲端口"判定上违约。新增 `spec_contract.normalize_port()` 统一归一。
- **自环链路**（设备连自己）不再静默写进 `.pkt`：`sanitize_topology` 移除并告警，
  `build_topology_xml` 对残留自环报错。
- **模板与类型不匹配**：`type=router, model=2960-24TT` 曾把交换机模板当路由器写进
  `.pkt` 且零告警；现在校验模板的实际类型，不符则回退该类型默认模板并显式告警。
- **交换机端口 `FastEthernet0/0`**：端口修正原先只有上界，`0` 会被"修正成它自己"。
- **GUI "保存配置" 静默失败**（只读目录/非法路径）：现在写输出区 + 状态栏 + 弹窗提示。
- **GUI "刷新模型" 闩锁永久失效**：成功/失败都不复位，功能只能重启恢复；现在只在
  主线程解除闩锁（顺带消除 worker 线程写 UI 状态的越界）。
- **超长设备名中断整批导出**：导出循环改为逐设备容错并汇总结果；文件名主干限长 100。
- **worker 抛非 `Exception` 时按钮永久禁用**：改为 `except BaseException` 并总是复位。
- **冻结运行 + 目录不可写导致日志全丢**：回退链改为 期望路径 → exe 目录 → 临时目录。
- **管线入口对畸形 config 抛裸异常**：统一为带原因的中文 `ValueError`。
- **`app_dir()` 覆盖值指向文件**时给出告警并回退，不再抛底层 `OSError`。
- **`redact()` 覆盖面缺口与"吞标点"**：补 `Basic`/`AccountKey`/`password`/`client_secret`/
  裸 `key`/`hf_`/`npm_`/`pypi-` 与键名混排控制字符；token 字符集排除结构字符，
  不再把结尾引号一起掩掉。
- **非 UTF-8 的 `.xml`** 报错带上文件名；`xml_safe.parse` 缺文件的行为写入文档。
- **vendored 加载把目录插到 `sys.path` 最前**（可劫持后续标准库导入）改为追加；
  缺 `tools/unpacket` 时给出中文说明而不是裸 `ModuleNotFoundError`。
- **`.gitattributes` 规则顺序**导致 vendored 文件在普通 Windows 检出下变 CRLF、
  "与上游字节一致"失效；已调整为"通用在前、例外在后"并重新检出。
- **运行时依赖缺上界**：`requests`/`python-dotenv`/`pydantic`/`defusedxml` 全部加上界。
- **`_extract_json_text` 对"JSON + 尾随说明"**会原样返回、白烧一次 API 额度；改用
  `raw_decode` 取首个完整对象。

### Changed

- **GUI 默认窗口尺寸改为按内容自适应**：原先写死 `1180x1000` 会把共享输出区压成
  4px 横带（而 README 声称"报错会显示在输出区"）；现在输出区默认 10 行，`--gui-smoke`
  用同一段几何逻辑并断言输出区高度 ≥120px。界面截图按新的默认几何重新生成。
- **CI 新增打包 job**（windows-latest）：用仓库的 `.spec` 构建 exe 并对产物跑
  `--selftest`，把原先注释里"Windows runner 验证打包"这句话变成真正执行的门禁；
  `--gui-smoke` 在 CI 中不阻断（需要真实窗口），权威判定仍在发布前的 `build_exe.ps1`。

### Added

- `tests/test_screenshot_freshness.py`：界面截图与布局对比图必须能由脚本**逐像素复现**。
- `scripts/make_layout_comparison.py`：布局对比图的生成脚本（指标由引擎现场计算）。
- `tests/test_repo_hygiene.py` 扩展：分模块覆盖率目标（≥90%）的真实断言、`.gitattributes`
  例外规则校验、门禁命令一致性扫描范围扩到 `.github/`。
- `tests/test_docs_claims.py` 扩展：中英文 README **信息等价**断言、文档内锚点可达性、
  CHANGELOG 引用式链接定义完整性。
- 边界用例补齐：端口耗尽/自环/端口变体/模板类型不符/decompression bomb/密钥形态/
  重试白名单/CLI 退出码/`__main__` 参数守卫/日志回退/`app_dir` 校验等。

### Docs

- `resources/fixtures/` 的**来源描述修正**：容器格式真实，**内容为本项目自造**（原先
  多处写成"真实 CPT 格式样例"，经解密对比证实不实）。
- 英文 README 补齐至与中文版**逐节对应**（37 节 1:1）并补徽章、`unittest` 等价命令、
  兼容性细节与互链；新增机器断言防止再次漂移。
- 覆盖率数字、布局测试项数、缺陷编号区间、依赖注释等全部按实测校正；NFR-06 由
  "✅ 完成"改为 **⚠️ 部分达成**（行宽/函数长度/类型标注三项未达标，实测数字已列出）。
- `docs/02` 新增 §0.3：第三轮复核的逐条发现与处置，含"变异测试假杀"等方法论教训。

### Planned

- 需在 CPT 中实测后启用的改进：路由器↔路由器链路使用交叉线（`eCrossOver`）。
- NFR-06 未达标项（单函数长度 / 行宽 / 公共 API 注解）逐步收紧。
- 超大拓扑（同层数百台设备）的层次压缩 / 层内换行。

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
- **测试**：89 → **148** 项，新增布局引擎（含 3 个基准场景与边界场景）、
  XML 加固与密钥脱敏、HTTP 重试与截断检测、GUI 安全与布局选择等。

### Changed

- **打包配置统一为单一来源**：`NetConfigSuite.spec` 改为唯一打包参数定义并纳入
  版本控制（此前被 `.gitignore` 忽略，导致干净 clone 无法复现构建，且已与脚本漂移）；
  `build_exe.ps1` 改为直接调用该 spec。
- `build_exe.ps1` 现在**会自动创建 `.venv`**（此前缺少虚拟环境会直接退出，
  与 README 描述不符）。
- 生产产物**不再打入 `tests/fixtures/`**；自检所需的兼容性夹具改为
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

[Unreleased]: https://github.com/TMS-VD/ai-network-suite/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/TMS-VD/ai-network-suite/releases/tag/v0.3.0
[0.2.2]: https://github.com/TMS-VD/ai-network-suite/releases/tag/v0.2.2
[0.2.1]: https://github.com/TMS-VD/ai-network-suite/releases/tag/v0.2.1
[0.2.0]: https://github.com/TMS-VD/ai-network-suite/releases/tag/v0.2.0
[0.1.0]: https://github.com/TMS-VD/ai-network-suite/commit/e5bee52
