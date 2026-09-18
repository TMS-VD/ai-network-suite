# 变更日志

本文件记录本项目的所有重要变更。

格式遵循 [Keep a Changelog](https://keepachangelog.com/zh-CN/1.1.0/)，
版本号遵循 [语义化版本](https://semver.org/lang/zh-CN/)。

> **格式说明**：`Added` 新增 · `Changed` 变更 · `Fixed` 修复 · `Removed` 移除
> · `Security` 安全 · `Docs` 文档 · `BREAKING` 破坏性变更

---

## [Unreleased]

### Added

- **连接方式可选（第十五轮）**：用户指出"如图所示的连接方式没有专门存入过，我需要确定
  模型是否能根据需要使用不同的连接方式"。答案是**改之前不能**（所有链路都写死骨架里
  那一条铜缆直通），现在能了：spec 的每条链路可带 `cable` 字段，取值为
  `straight`（直通线）/ `cross`（交叉线）/ `serial`（串口线，含 DCE/DTE）/ `coaxial`
  （同轴电缆）/ `phone`（电话线）/ `fiber`（光纤）。
  **取值与 XML 结构逐字取自 CPT 官方示例**，不是猜的：CPT 8.2.2 安装目录 `saves/` 下
  有 Cisco 自带的 **263 个示例拓扑**（解密成功 238 个 / **800 条链路**），全部统计后得到：
  * `eCrossOver` **144 条**（83 个文件）—— "交叉线"完全可用，旧注释里"未经实证"
    的说法已经过时；
  * `eSerial` **58 条**、`eCoaxial` 11 条、`eOctal` 8 条、`ePhoneLine` 2 条、`eUsb` 2 条、
    `eCustomIOLink` 112 条；
  * **`CABLE/TYPE` 只有铜缆以太网才有**——因为只有它有两种物理线。串口/同轴/电话线/
    USB/IoT 线在 CPT 里各只有一种线，官方 800 条链路里这个元素**根本不存在**；
  * **`LINK/TYPE` 必须跟着介质一起改**（只改内层会得到官方数据里从未出现过的组合）；
  * 串口用 `DCEDEV`/`DCEPORT` 标出哪一端提供时钟（DCE），**没有** `CABLE/TYPE`。
- **`links[].cable` 与 `links[].dce`（新字段）**：不写 `cable` 时行为与历轮**完全一致**
  （铜缆直通），不引入回归；写了才改写介质。中英文别名都收（`交叉线`/`crossover`/
  `StraightThrough`…）。契约层对**不认识的取值直接报错并列出合法值**，而不是让
  `"corss"` 这种错别字静默退回直通（那会表现为"我要的交叉线没生效"）。
- **`capabilities.CABLE_METHODS`（连接方式登记表）**：与设备类别表同样的思路——一种
  连接方式登记一行（CPT 外层枚举 / 内层枚举 / 是否需要额外字段 / 能接哪些电气类型 /
  证据等级），构建层按表写 XML，提示词的可选清单也从表生成。
- **`tests/test_cable_methods.py`（17 个用例 / 20 subtests）**：钉住枚举逐字正确、
  非铜缆**不写** `CABLE/TYPE`、串口带 DCE 字段、DCE 可放在任一端、
  **不指定 `cable` 时产物不变**、错别字与光纤在契约层被拒。

### Changed

- **四种介质按 8.2 实测样本补回（第十六轮）**：上一轮定下的判据是"**目标格式**有没有
  样本"，而串口/光纤在 CPT 自带的 8.2 示例里一条都没有。用户按这条判据，在 CPT 里
  亲手连了四条线、保存为 `设备库/connections.pkt`（8.2 格式，41780 字节），
  一次把缺口填掉：

  | 链路 | 介质 | 拿到的关键知识 |
  | --- | --- | --- |
  | `1841` ↔ `2621XM` | 串口 | `eSerial` 在 **8.2 格式**下的第 1 份样本；`DCEDEV` 是 `save-ref-id:<数字>` 字符串，`DCEPORT` 是端口名 |
  | `Cable-Modem-PT` ↔ `CoAxialSplitter-PT` | 同轴 | 官方 2 条之外的第 3 条，结构与我们推断的一致（无 `CABLE/TYPE`） |
  | `DSL-Modem-PT` ↔ `Analog-Phone-PT` | 电话线 | 同上 |
  | `Switch-PT` ↔ `Switch-PT` | 光纤 | **全部 313 个官方拓扑（8.2 + 6.1）里唯一一条 `eFiber`** |

  于是 `serial` / `fiber` 回到 `capabilities.CABLE_METHODS`，`coaxial` / `phone`
  的证据等级从"官方示例样本"升级为"用户实测样本"；`UNSUPPORTED_CABLES` 收窄为
  `octal` / `iot` / `usb`。判据一字未改，改的只是样本来源：从"CPT 自带示例"扩到
  "用户实测"。
- **端口名以实测为准（新增 `capabilities.MODEL_PORT_NAMES`）**：`.pkt` 里**只存电气
  类型、不存端口名**（`<PORT><TYPE>eSerial</TYPE></PORT>`），CPT 自己按模块/插槽布局
  推名字——所以端口名**无法从文件里反解**。这一轮为此吃了两次亏：`1841` 的串口叫
  `Serial0/0/0` 而不是 `Serial0/0`（三段式），`Switch-PT` 只有 `FastEthernet4/1`/`4/2`。
  现在把用户实测确认过的端口名登记成表，解析器**优先查表**，查不到才退回按电气类型推导：
  * `1841` → `Serial0/0/0` / `Serial0/0/1`（需插 WIC-2T 卡）/ `FastEthernet0/0` / `0/1`
  * `2621XM` → `Serial0/0`
  * `Cable-Modem-PT` / `DSL-Modem-PT` → `Port 0`、`FastEthernet0/0`
  * `CoAxialSplitter-PT` → `Coaxial0` / `Coaxial1` / `Coaxial2`
  * `Analog-Phone-PT` → `Port 0`
  * `Switch-PT` → `FastEthernet4/1` / `FastEthernet4/2`（只登记实测过的光纤口）

  **未实测的型号不猜**：宁可按电气类型推导、再由"端口必须存在"守卫拦下，
  也不写一个看起来合理、实际不存在的名字——那正是让 CPT 打不开文件的原因。
- **设备库 48 → 52 个型号**：新增 `Cable-Modem-PT`、`CoAxialSplitter-PT`、
  `DSL-Modem-PT`、`Analog-Phone-PT`，模板逐字节取自用户那份文件。
  `TV-PT` / `Home-VoIP-PT` 评估后**不加**：没有可用的链路端口，收了也接不上。

### Fixed

- **串口链路的 `DCEDEV` 写成了裸数字**（第十六轮，**交付前被独立核对脚本抓到**）：
  用户实测样本里 `FROM`/`TO`/`DCEDEV` **三处都是** `save-ref-id:<数字>`，
  而新写的 `DCEDEV` 漏了前缀——`_make_link` 把不带前缀的设备引用直接传给了
  `_apply_cable_method`。
  这类缺陷正是第十五轮事故的同类（"结构看着对、CPT 打不开"），所以修复方式不只是补前缀：
  * 抽出 `topology_builder._save_ref()`，三处引用**共用同一个函数**，
    将来再加引用字段也不会漏；
  * 用例从"有 `<DCEDEV>` 就行"改成断言**它必须等于 `FROM`、`DCEPORT` 必须等于源端口**；
  * 补了一份**不信任生成器**的核对脚本 `out/qv_r14/verify_verify_pack.py`：
    把落盘的 `.pkt` 重新解密再逐条断言（第一版就是被它拦下的）。
    "生成后自己看一眼输出"不算验证——第十四轮那次事故也是这么漏过去的。
- **`README` 路线图里一条已过时的自述**：原文写"交叉线支持：当前刻意未启用——真实 8.2
  骨架中只出现过 `eStraightThrough`，凭空写入未经实证的枚举值可能导致文件无法打开"。
  这个理由本身没错（骨架里确实只有直通），但**证据范围找窄了**：CPT 自己带了 263 个
  示例拓扑，里面的 `eCrossOver` 有 144 条。结论从"不做"改成"做"，并写清依据。

### Removed

- **`octal` / `iot` / `usb` 三种连接方式记为"故意不支持"**（第十五轮定判据，
  第十六轮收窄到这三条）。判据：**不是**"官方有没有这种连接方式"，而是"这种连接方式在
  **8.2 格式**（save-ref-id）里有没有样本"——本项目写的就是 8.2 格式。

  第一次返工用的判据正是"官方有没有"：串口在 CPT 官方示例里有 58 条，于是我以为能做。
  结果照 `Multilevel_DNS.pkt`（**6.1 格式**）的结构拼 8.2 格式的文件，用户两次实测都报
  **"not compatible with this version"**，画布空白。

  按**文件格式**分开统计后真相很清楚（CPT 8.2.2 `saves/` 下 238 个可解密拓扑）：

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

  （第十六轮用户交出的 8.2 实测样本把 `eSerial` 与 `eFiber` 从 0 补到 1，
  见上方 `Changed`；`eOctal` / `eUsb` / `eCustomIOLink` 仍未补上。）
  于是：
  * 提示词只列 `CABLE_METHODS` 里的取值，写不出来的东西不会出现在模型的可选项里；
  * 契约层用 `capabilities.unsupported_reason()` 给出**带原因的拒绝**
    （"8.2 格式无样本" ≠ "不认识这个取值"，两者对用户的含义完全不同）；
  * 构建层的 `DCEDEV`/`DCEPORT` 代码路径在串口撤下的那一轮**刻意保留**了下来 ——
    这正是它能在第十六轮立刻复活的原因。

  **方法论沉淀（这两轮最大的收获）**：证据要看**目标格式**有没有样本，而不是
  "这个东西官方是否存在"。前两个诊断之所以都错，是因为它们共享同一个错误前提：
  "官方有这种连接方式 ⇒ 我能写对"。正确的形式是"**这个格式**有样本 ⇒ 我能写对"。
  这条判据的可操作形态就是：**请用户在 CPT 里连一条、存成文件、交回来** ——
  第十五轮留下的四个空白，被第十六轮这一份文件一次填掉。

- **`capabilities.auto_cable` 不再自动选交叉线**：`PC↔交换机` 与 `交换机↔交换机` 的
  电气类型完全相同（都是 `eCopperFastEthernet ↔ eCopperFastEthernet`），`.pkt` 里没有
  MDI/MDI-X 信息，推断必然出错。现在只自动选"介质本身唯一"的同轴/电话线，铜缆一律直通；
  要交叉线就显式写 `"cable": "cross"`。
  （这条原先靠"遍历表时跳过 `straight`"侥幸成立——串口一移除就会误选 `cross`，
  已改成显式白名单 `("coaxial", "phone")`。）

### Docs

- **六种连接方式拿到真实 CPT 打开记录（2026-09-18 用户实测）**：`7-六种同屏.pkt`
  （12 设备 / 6 链路）一次打开成功，六条链路全部正确画出——串口红色折线、交叉线黑色虚线、
  光纤红色线、直通线黑色实线、同轴蓝色线、电话线带红色标记的虚线。
  **六种介质结构在同一份文件里被 CPT 同时接受**，比"逐个文件都能开"更强。

  这条收掉的是本项目最长寿的风险：`docs/02` §0.3 与交接文档 §9 一直写着
  "CPT 兼容性无法本机验证"，`eCrossOver` 还因此**刻意未启用过一轮**。
  现在风险从"完全不可验证"收窄为"**六种介质已由用户实测确认**；未列出的介质仍不可验证"。
  记录同时留在 `out/qv_r14/CABLE_METHODS_REPORT.md` §10.5.1 与 `如何补充连接方式.md`。

- **产物层守卫"端口必须存在"保持有效**（它修的是另一个真实缺陷：给 2811 写
  `Serial0/0/0`），**不因介质增减而失效**——换任何型号、任何端口名它都拦。
  变异清单同步：第十五轮串口撤下时 `K3` 无处施加，换成了"串口必须被拒"；
  第十六轮串口按实测样本恢复，`K3`（"串口链路不写 `DCEDEV`/`DCEPORT`"）请回，
  `K4` 改为钉住"**没有 8.2 样本的介质必须被拒**"这条判据本身。清单 52 条 52 KILLED。

- **四种介质（串口/光纤/同轴/电话线）写盘路径的实测边界**：`PacketTracer.exe` 里确实有
  `eFiber`（外层）与 `eFiberFastEthernet`/`eFiberGigabitEthernet`（端口电气类型），
  但**238 个官方拓扑里没有任何一条 `LINK/TYPE=eFiber`**；含光纤口的 6 台设备，其
  `RUNNINGCONFIG` 里接口名是 `FastEthernetN/M`/`GigabitEthernetN/M`（**没有** `Fiber…`，
  说明我们的前缀映射是对的）。第十五轮据此"没有样本就不写"并写成断言
  `test_fiber_is_deliberately_absent` 而不是注释——第十六轮拿到样本后，这条断言随之
  改写为 `test_fiber_is_supported_now_that_a_sample_exists`。
  **保留这条记录的意义在于**：不支持时的写法与支持后的写法各自都有断言钉着，
  后人不会因为看到"曾经不支持"而以为漏了。
- **`out/qv_r14/连接方式对照.pkt`（给用户在 CPT 里核对的对照包）**：曾把
  `straight`/`cross`/`serial`（DCE 在左）/`serial`（DCE 在右）各放一条链路，
  设备名直接标出连接方式；用户实测 1、2 能开、3、4 不能，直接暴露了串口问题。
  现在按四种介质的实测样本重做对照包，**仍请用户打开确认后再算通过**——
  结构正确不等于 CPT 认。

- **设备库第二轮扩充：模板 27 → 48 个，设备类别 4 → 10 类**（用户要求"继续扩充设备库，
  确保能够尽可能覆盖常用设备，为后续扩充场景做准备"）。第一轮只收了落在现有四类里的
  型号；常用设备里剩下的（防火墙 / 无线 AP / 无线控制器 / 无线路由器 / 集线器 /
  网桥 / 中继器 / 嗅探器）横跨 20 多个 CPT 类型，**必须新增设备类别**才能用。
  新增 21 个型号 —— 设备库 144 个型号里**全部"有铜缆口"的常用设备**：
  * **防火墙**：`5505`（8×`Ethernet0/0-7`）/ `5506-X`（9×Gi）/ `Meraki-MX65W`（10×Gi）
  * **无线接入点**：`AccessPoint-PT` / `-A` / `-N` / `-AC` / `LAP-PT` / `3702i`
  * **无线控制器**：`WLC-PT` / `WLC-2504` / `WLC-3504` / `NetworkController`
  * **无线路由器**：`Linksys-WRT300N` / `HomeRouter-PT-AC` / `DLC100`
  * **哑设备**：`Hub-PT` / `Bridge-PT` / `Repeater-PT` / `Sniffer`
  * **终端/服务器**：`Meraki-Server`
  **刻意不收**只有同轴/电话/无线口的设备（`Cable-Modem-PT` / `Cell-Tower` /
  `Central-Office-Server` / `TV-PT` / `Analog-Phone-PT` 等）：骨架的电缆模板只有
  铜缆直通，收了也接不上——"能接上"比"型号数量好看"重要。
- **`capabilities.py`（新模块）：设备类别与端口命名的唯一真源**。第一轮的教训是
  "同一个事实写在四处，改一处漏三处"（第十三轮已经因为"语法表 vs 范围表"混用
  砍掉过 3650 的 4 个口）。本轮要把端口语法、兜底白名单、默认口、端口上限、
  布局层级、模板类型校验一次性扩到 10 类，于是全部改为从
  `capabilities.DEVICE_CLASSES` **派生**：新增一个设备类别只改一行，下游五张表
  自动跟上。模块内同时登记每个类别的**端口名证据等级**（`verified` = 与真实
  `.pkt` 里写入的链路端口名逐字一致；`inferred` = 按真机 IOS 命名惯例推定），
  不把"推定"说成"实测"。
- **`tests/test_device_classes.py`（24 个用例 / 252 subtests）**：钉住六件事——
  21 个新型号的端口清单**逐字**等于设备库原始数据、非链路端口**不得**得到端口名、
  端口编号与真机一致、未登记类型**不得**被当成主机、角色分层合理、
  照抄规范名必须精确归一。

### Fixed

- **生成的 `.pkt` 被 CPT 判为 "not compatible with this version"、画布空白**
  （用户实测报告）。根因：`连接方式对照.pkt` 里给 **2811** 写了串口链路
  `Serial0/0/0`，而 2811 的模板里**只有 2 个 FastEthernet、没有任何串口** ——
  链路指向一个**不存在的端口**。三层修复：
  * **`nlp_parser._fix_port`**：型号已知但端口不在模板里时，必须换成真实端口，
    且**优先同族**（要串口就给串口，写错编号能救回；该型号真没有这类口才降级）。
    原实现的"兜底值"是 `default_port_for()`，它在型号已知时返回的**可能就是错的入参
    本身**（串口语法合法 → 原样返回）—— 所以错误一路流到产物，直到用户在 CPT 里才发现。
  * **`topology_builder.build_pkt`（新增产物层守卫）**：任何链路引用了该型号不存在的
    端口 → **直接报错并列出该型号真实可用的端口**，绝不再写出坏文件。
    这条守卫是"防弹衣"：无论错误从 LLM、手写 spec 还是离线解析器进来都拦得住。
    型号缺失时**放行**（没有事实依据，不能凭语法猜）。
  * **对照包重做**：串口演示改用**真正带串口的 1841**（`Serial0/0`、`Serial0/1`），
    并在生成脚本里加了"逐链路核对端口真实存在"的自检——不给用户送坏文件。
- **离线解析路径把 `cable`/`dce` 静默丢掉**（同一轮查出的第二处缺陷）：该路径重建
  每条链路时只写回 `src/src_port/dst/dst_port` 四个字段，于是模型按提示词写的
  `"cable": "cross"` 被无声丢弃、产物退回铜缆直通——用户看到的是"我要的交叉线没
  生效"，而且**一条告警都没有**。现在保留这两个字段，并对不认识的取值给出告警。
- **离线解析路径的设备类型白名单仍写死 4 个**：`type="firewall"` 会被判成"不受支持"、
  **整份 spec 生成失败**。改用 `capabilities.device_class` 判定，与提示词/构建层同源。
- **`capabilities.classify` 对自己的输出不幂等**：类别表里只登记了 CPT 的写法
  （`accesspoint`、`wirelesslancontroller`），没有登记**我们自己的类别名** `ap`/`wlc`，
  于是 `classify("ap")` 返回 `None` —— 而提示词教模型写的就是 `ap`/`wlc`。
  补齐规范类别名，并加一条通用断言 `classify(classify(t)) == classify(t)`。
  之前没被发现的原因是第十四轮的用例只传 CPT 类型名，从没传过规范类别名。
- **变异 `L3` 的覆盖缺口**：给"退回同族端口"加变异后测试仍全绿——因为
  `fallback`（模板第一个可用口）**恰好也是 `Serial0/0`**，只断言端口值查不出差别。
  两种路径的差别在**告警文案**上（"同族" vs 误报"该型号没有此类端口"），
  现在把文案也钉住。

- **端口命名：未知电气类型不再产出 `Port0/N` 这种编造名**（第一轮遗留缺陷）。
  旧实现对任何不在前缀表里的电气类型都返回 `Port0/N`；实测设备库 192 台设备里
  这样的端口有 **149 个**（蓝牙 / 无线 / 同轴 / 电话线 / 空模块槽）。它们不是链路
  端点，却在端口清单里"看着像端口"。现在 `_derive_port_name` 对非链路端点返回
  空串，调用方明确丢弃。
- **`eCopperEthernet` 与 `eCopperGigabitManagement` 补进前缀表**：前者缺失导致
  `829` 的两个以太口、`5505` 的全部八个口**直接消失**（可用端口数为 0）；
  后者是 `5506-X` 的带外管理口。
- **端口编号：交换机与路由器按各自规则编号**（两类设备规则**不同**，实测确定）：
  * **交换机跨电气类型连续**：`3560-24PS` 的上行口是 `Gi0/25`、`Gi0/26`
    （修前是 `Gi0/1`、`Gi0/2`）；`IE-2000` 修前因 4 个空模块槽被命名成
    `Port0/1..4` 而把千兆口顶到 `Gi0/5`、`Gi0/6`，端口号凭空跳过 1..4。
  * **路由器按电气类型各自编号**：`1841` 是 `Fa0/0`、`Fa0/1` 加串口 WIC；
    `CGR1240` 是 `Gi0/0` + `Fa0/0..0/3` + `Gi0/1..0/2`。
    本轮一度把路由器也改成"连续编号"，于是 `1841` 的百兆口变成 `Fa0/2`、`Fa0/3`
    ——**把上一版已交付的端口名整体后移**，属于兼容性破坏；是在生成设备清单时
    看到 `1841: Serial0/0、Serial0/1、FastEthernet0/2` 才发现并回退的。
    两条规则现分别钉在 `capabilities.GLOBAL_INDEX_CLASSES`（只含 `switch`）
    与 `test_routers_count_each_interface_family_separately` /
    `test_switches_count_continuously_across_families`。
- **`capabilities.classify` 不认识的类型返回 `None`，不再兜底成 `pc`**（本轮真踩到的
  回归）：兜底成 `pc` 会让 `Power Distribution Device`（配电盘）变成**可配置主机**，
  进入"需要生成配置"的清单，并且拓扑摘要里丢掉"（非网络设备，不参与配置生成）"
  标注。旧的 `topology_reader._category` 对未知类型返回 `"other"`，语义必须保留。
- **型号归一误配：逐字写规范名 `AccessPoint-PT` 被解成 `AccessPoint-PT-A`**。
  根因是短别名（`ap` / `apa` / `apn`…）与"包含式回退"相互作用：`raw` 里含子串
  `ap`，回退就命中了另一台设备。修法是让"照抄规范名"走**精确匹配**，并把本轮
  21 个型号的别名收敛为完整写法（不再登记两三个字母的缩写）。
- **提示词里一条早已过期的约束**：原文写"链路端口只用 FastEthernet，当前不支持
  GigabitEthernet 链路"——但第十三轮就已放开铜缆千兆口，提示词比代码落后一轮，
  等于**主动劝模型不要用千兆口**，而用户的 2901/ISR4321/3650 上只有千兆口。
  现在端口约定文本由 `capabilities` 生成，并明确"交换机 24 口型号的上行口是
  `Gi0/25`、`Gi0/26`"。
- **两条长期"存活"的变异被查清并杀死**（`scripts/mutation_check.py` 每次门禁都报
  2 个 SURVIVED）：
  * `N4` 的锚点 `if len(digits) > 3:` 在 `nlp_parser.py` 里出现**两次**，而变异脚本
    用 `replace(..., 1)` 只改第一处——第一处（无型号分支）**没有用例覆盖**，且
    放宽到 30 后行为也不变（后面还有 `min(max(...,1),24)` 兜着）。锚点改指第二处
    （型号已知分支）后立刻被 `test_digit_precheck_threshold_is_exactly_three_digits`
    杀死。
  * `G5` 的锚点 `except BaseException as exc:` 在 `gui_app.py` 里出现 **5 次**，
    只改第一处——那是 `_on_close_window` 的**关窗保存**处理器，而用例打的是
    `_work_refresh_models`（第 3 处）。补上
    `test_close_is_not_blocked_by_a_non_exception_throwable`（关窗时 `SystemExit` /
    `KeyboardInterrupt` 也不得阻断关窗）后该变异被杀死，并已改名为
    "G5 关窗保存只捕 Exception"以免继续误导。

### Changed

- **`topology_builder.SUPPORTED_TYPES` 4 → 10 类**，模板类型校验由子串白名单改为
  **按能力类别比对**（`capabilities.classify`）——`ASA` / `SecurityAppliance` /
  `WirelessLanController` / `Bridge` 这些 CPT 类型名与我们的规范名不同形，
  手写子串既写不全也容易写错。
- **`roles.classify` 支持新类型**：`firewall` → 边界安全层（无论设备叫 `GW1` 还是
  `FW1`）、`ap`/`wlc` → 接入侧、`hub`/`repeater` → 交给图距离兜底。AP 不会被摆到
  核心交换机上方。

- **设备库扩充：模板 6 → 27 个，型号目录 6 → 27 个（用户提供 CPT 五大类）**：用户把
  CPT 的 `network devices` / `end devices` / `components` / `miscellaneous` /
  `multiuser connection` 五个大类各存了一份 `.pkt`（共 **192 台设备 / 144 个型号**）。
  其中属于现有四类的 21 个型号已**定向提取**进模板银行（不是"全量倒进去"——那样会把
  IoT/无线/云型号以及同名互覆盖的设备一起带进来）：
  * **路由器**：1841 / 1941 / 2620XM / 2621XM / 2901 / 2911 / ISR4321 / ISR4331 /
    819HGW / 829 / CGR1240 / Router-PT
  * **交换机**：2950-24 / 2950T-24 / Switch-PT
  * **三层交换机**：3650-24PS / IE-2000
  * **终端**：Laptop-PT / Printer-PT / 7960（IP 电话）/ WiredEndDevice-PT
  新增型号同时登记进 `roles.MODEL_CATALOG`，**提示词的可选型号清单自动带上它们**
  （清单由目录生成，不再硬编码）。
  刻意**剔除**：`SMARTPHONE-PT` / `TabletPC-PT`（实测只有无线口，可用
  `FastEthernet` 端口为 **0 个**，加进来也用不了）。
  → 无线与防火墙已在**第二轮扩充**中补齐（见本文件最上面一条）。
- **`tests/test_device_library.py`（17 个用例 / 117 subtests）**：钉住"扩库之后仍然可用"
  ——目录里每个型号都能被归一、都**真的能找到模板**、都有**可作链路端点的端口**；
  提示词清单里的型号全部可用；千兆口可用；端口校验以模板为准；既有 6 个型号未被破坏。

- **配置"合理推测补全"（`config_completion.py`）——能力测试驱动**：用户给的测试方案
  （预设完整拓扑 + 专业提示词作对照，再逐级简化提示词）实机跑下来发现：**结构性要求
  三档全对**（19 个字的提示词也能搭出完整三层结构、双上行冗余、VLAN、型号、端口全对），
  但**"用户没说的必需件"缺失率 100%**——DHCP 池、`ip helper-address`、出口 `Loopback`
  三档都没补，连 L1 明确写了"内网要有 DHCP 与 DNS 服务"都没落地。后果是致命的：
  PC 的 config 是空的（按设计"通过 DHCP 获取"），而**全网没有一个 DHCP 池**，
  仿真里没有一台 PC 能拿到 IP。
  现在不指望提示词，由确定性代码补齐并**逐条告知用户**（进输出栏与报告）：
  Server 静态地址（按**实际接线**推出所在 VLAN 的 `.254/24`）、每个终端 VLAN 的
  DHCP 池（网关取自该 VLAN 的 SVI）、SVI 下的 `ip helper-address`、出口 Loopback、
  防火墙 NAT（`access-list` + inside/outside 标注 + `overload` + 回程静态路由）。
  契约：**幂等**（补两次==补一次，配置与说明都不重复）、不改写入参、
  **不写错**（不给直连网段写静态路由；推不出数据通路就不补）。
  效果：极简提示词下配置要素命中 **8/13 → 13/13**，三档全部 13/13。
- **型号目录 `roles.MODEL_CATALOG`（单一事实源）+ `canonical_model()`**：型号名此前散落
  三处（提示词文字说明、`_TEMPLATE_HINT` 模糊提示、`is_l3_switch` 正则），没有任何一处
  能回答"到底有哪些型号可选"。现在 3560 / C3560 / WS-C3560 / Catalyst 3560-24PS /
  MultiLayerSwitch 一律归一为 `3560-24PS`（别名表精确匹配 + 包含式回退，键长 ≥4 防误判，
  并带类型校验）。`_resolve_template` 先归一再去匹配模板（此前靠模糊包含侥幸命中）；
  提示词的型号清单由 `_model_vocab_text()` 从目录**生成**，不再硬编码。
- **`tests/test_config_completion.py`（10 个用例）**：覆盖 DHCP 池与 SVI 同网段、
  Server 地址与实际接线相符、helper 紧跟 `ip address`（顺序错 IOS 不认）、
  防火墙 NAT、**不给直连网段写静态路由**、出口补 Loopback 而防火墙不补、完全幂等、
  不改写入参、模型自建池不被重复下发、SVI 提取认 `interface Vlan10` 真实大小写。

### Fixed

- **PC / Server 的配置被静默丢弃（能力测试实测）**：`PC-PT.xml` 与 `Server-PT.xml` 的
  顶层只有 `<ENGINE>` 与 `<WORKSPACE>`，**根本没有 `RUNNINGCONFIG` 节点**，而
  `_clone_device` 写的是 `if rc is not None:`——于是给 PC/Server 的任何配置都进不了 `.pkt`。
  受影响的是**既有功能**：功能② 已文档化的"Server 的 CPT 图形界面配置步骤"、
  "PC 的 DHCP 说明"在导出的 `.txt` 里看得到，写进 `.pkt` 却一个字都不剩
  （用户实测那份 `配置文档.txt` 有 SRV1 段落，而 `.pkt` 里 SRV1 的 LINE 数是 0）。
  现在缺节点时按需创建（网络设备本来就有该节点，所以此前一直没暴露）。
- **同层设备的左右关系不再随机**：原先并列项退化成"模型恰好给的数组顺序"，同样的需求
  每次生成可能左右互换，读图的人得重新找设备。新增 `layout._natural_key()` 做**确定性
  并列打破**：主序仍是重心法（保住 0 交叉这个可量化质量），并列时按名字自然序
  （`SW1` 在 `SW2` 左边、`PC1..PC4` 从左到右、`SW2` 排在 `SW10` 前）。
  实测把 spec 的设备数组**反转**后重新布局，每层左右排列**完全相同**。
- **提示词强化**：`TOPO_GEN_SYSTEM_PROMPT` 新增第 12 条"必需件"硬规则，把用户意图
  （"自动分配 IP / 能上网"）翻成具体配置要求（池的网关必须与 SVI 一致、
  有 Server 就写 helper、出口要有 Loopback）。

- **功能①「生成拓扑」的输出也能导出了（用户反馈新增）**：此前输出栏里的
  【拓扑生成成功】/跳过设备/警告/架构质量建议/完整「拓扑规格 JSON」只能手动复制，
  点"导出配置 .txt"会弹"无可导出内容"——因为那个按钮读的是功能② 的 `last_cfg_result`
  （`_show_result` 在①执行时**故意把它清空**）。用户原话："功能① 的信息导出可以便于
  审查或溯源，以此来排查问题。"
  现在新增按钮「导出拓扑信息」（与「导出配置 .txt」并列），导出到
  `<用户选定目录>/<时间戳>-topology/`：`生成信息.txt`（输出栏全文，已脱敏）
  ＋ `config/<设备名>.txt`（每台设备的配置，可直接粘进 CPT 的 CLI）。
  时间戳子目录保证连续导出互不覆盖（同秒连点会追加 `-2`——这是写用例时发现的**真缺陷**：
  同秒内两次导出原本会静默覆盖）。
- **导出对话框的默认目录跟随产物所在文件夹（用户要求）**：①的导出默认落在①的
  `.pkt` 所在目录，②的导出默认落在②选中的 `.pkt` 所在目录（拿不到则交给对话框
  自己的记忆，不瞎猜）。这样"这个 `.pkt` 是哪次生成、当时给了什么警告"能放在一起溯源。

- **端到端真实 HTTP 测试**（`tests/test_e2e_local_llm.py`）：在 `127.0.0.1` 起脚本化的
  OpenAI 兼容服务，用真实网络栈跑"自然语言 → `.pkt`"全流程。补上了前三轮复核共同
  指出的空白——此前所有 LLM 相关测试都把 `requests.post` 打在函数层，**从未真正走过
  一次 HTTP**。覆盖：请求路径/请求头/请求体拼装、429 重试与 401 不重试、截断检测、
  畸形规格的可定位报错、产物可解密回读。
- **第 5 道门禁 `scripts/check_doc_numbers.py`**：文档里写的整体覆盖率必须等于
  `pytest --cov` 的**实测值**（读 `.coverage` 与四份文档比对，不一致即非零退出）。
  为什么需要：此前只有"四份文档互相一致"的断言——覆盖率从 88% 掉下来时，四份文档
  会一致地写着旧值。已接入 CI（紧跟覆盖率收集之后）、CONTRIBUTING 与 PR 模板。
  同时把聚焦覆盖率子进程的 `COVERAGE_FILE` 指向临时文件，避免它覆盖全量 `.coverage`。
- **"声明漂移"负向守护**（`tests/test_docs_claims.py`）：把整体覆盖率定为规范写法
  （`整体覆盖率 NN%` / `overall coverage NN%`），断言 4 份文档给出同一个值、每份内部
  不得自相矛盾，并对覆盖率相关行做**漂移扫描**（除固定门禁值与 ≥90 的分模块数值外，
  任何百分比都判为漂移）。配套 `TestStaleNumberGuardsItself` 用复核**真实发生过的**
  漏改文本证明断言会红，避免"断言通过 = 声明为真"的假安全感。
- **CHANGELOG 历史条目守护**：已发布版本小节里不得出现当前测试总数（曾把 `[0.2.0]`
  的 148 误改成当时的 402），且历史条目的测试数必须小于当前总数。
- **测试防线补强**（让"删掉这行代码"不再能全绿）：有界解压**真的**传 `max_length`
  （探针断言调用参数）、解压上限是合理量级、16 字节边界与头部缺失各自给出明确
  `ValueError`、赋值形态 2–5 字符短值掩码、API Key 的结构字符与粘贴事故字符预检、
  位数预检阈值恰为 3 位、`_redact_out` 的脱敏、`_MIN_OUT_TEXT_H` 绝对锚点、
  `_safe_filename` 结果**真的可写盘**、文件名去重端到端、闩锁在成功/失败/
  `BaseException` 三种路径都复位、`generate_topology_spec` 返回值的 type 归一化、
  管线写盘后回读自校验必须删产物、超长行（E501）棘轮、
  分模块覆盖率用例不得被 `skipTest` 静默放行。
- **可复核的变异复验脚本** `scripts/mutation_check.py`：对指定目录取临时副本，逐个施加
  52 个单行变异（含第二轮复核的 12 个存活变异，以及第六、七、九、十、十四、十五、十六轮独立复核点名的防线）
  并跑对应用例，**当前 52/52 KILLED**（条数本身由 `tests/test_repo_hygiene.py` 与
  文档数字交叉校验）。为什么入库：`"每条防线都有用例保护"`这句声明
  此前**没有防线**——第六轮独立复核者删掉 `__main__` 的位置参数守卫、网关重试码、
  `_PERMANENT_TRANSPORT`、`_mask_to_prefix` 位数预检、XML 非法字符检测、`used_ports`
  归一化等 8 处后全量测试仍然全绿，正是这句话被证伪。
- 补齐上述 8 处缺口的用例：`__main__` 位置参数 → exit 2、507/520/522/524 各重试一次、
  `SSLError`/`ProxyError` 立即失败、`_mask_to_prefix` 超长段返回 0（且不进入 `int()`
  超二次方路径）、XML 非法字符在 name/type/model/config 四处都被拒（含 `U+XXXX` 定位）、
  分配器必须**自己**跳过以别的拼写占用的端口（不留"被多条链路占用"的补救告警）。

### Changed

- **界面不再提供"旧版 3 列网格"布局（用户实测反馈，2026-09-17）**：`grid` 是重构前
  "按规格数组下标摆位置"的算法，不感知设备角色与网络层次，大拓扑下设备与布线会乱成
  一团。用户原话："旧版的布局方式没有意义了，完全没法正常布局，会导致组件、布线混乱，
  全部采用新的布局策略即可。" 现在 GUI 的下拉框只剩**分层**一项，提示文案改为
  "按网络层次自上而下排布（旧版 3 列网格已停用）"，README 界面截图已按新文案重新渲染
  （逐像素新鲜度用例会守住它）。**`grid` 的实现保留**：它是对照基线，
  `tests/test_layout.py::TestGridFallback` 与 `test_docs_claims` 用它断言
  "旧网格 5 处交叉 vs 分层 0 处交叉"、父设备居中偏差 466.7 px vs ≤0.05 px，
  `docs/ARCHITECTURE.md §4.7` 说明了保留理由；CLI 的 `--layout grid` 也保留（面向诊断/对照）。
  新增用例 `test_gui_no_longer_offers_the_legacy_grid_layout` 同时钉住两件事：
  界面没有它（用户选不到）、代码里还有它（基线没被顺手删掉）。
- `docs/02` 新增 §0.4"第四轮复核：残留声明与数字漂移的逐条复验"与 §0.5"第五轮复核：
  防线自身是否可被证伪"两节，逐条记录发现与处置；§0.3 的 A1 行如实标注"本轮遗漏三处、
  第四轮已补齐"。
- `nlp_parser` 对模型输出的报错改为带 `devices[i]` 定位（原先只说"设备名缺失或重复"），
  与 `spec_contract` 的定位风格统一；`pipeline.generate_topology` 的 `Raises` 文档
  明确区分"模型输出不可用"（`RuntimeError`）与"规格契约不满足"（`ValueError`）。
- 设备 `type` 在进入规格时统一为 `strip().lower()` 的规范值（`has_template` 侧也做
  防御性归一）：此前 `type="Switch"` 能通过校验、却因查不到模板被当成"缺模板"静默丢弃，
  告警还把原因归错（第三轮复核 A5）。
- `validate_spec` 拒绝设备名/型号/type/config 行里的 **XML 非法控制字符**（XML 1.0
  无法表示这些码位，只能拒绝）；管线在写盘后新增**回读自校验**，不一致就删除产物并报错，
  不再出现"报生成成功、给出 CPT 打不开的 .pkt"（第三轮复核 A8）。
- 端口归一化覆盖 `f0/1`、`Fast Ethernet0/1`、`Fa0/1\u200b` 等形态，数字部分限长 4 位
  （同时消除超长数字串的 `int()` 超二次方开销）；`sanitize_topology` 的已用端口集合
  改为按归一化值比较，"绝不分配已占用端口"的承诺与实现对得上（第三轮复核 A14/A15/A4）。
- `_mask_to_prefix` 加位数预检（巨型数字串不再冻结 GUI）。
- 重试白名单排除 `SSLError`/`ProxyError`（重试无意义的永久性失败），并补 520/522/524/507
  等网关临时错误。
- GUI "刷新模型"失败分支同样解除忙碌闩锁（此前一次失败即永久失效）；
  `setup_logging` 二次传入不同 `log_file` 改为显式报错，不再静默忽略；
  `python -m ai_network_suite` 连位置参数也拦下（此前会静默开窗挂住）。
- 导出配置时对消毒后重名的文件名追加 `-2`/`-3` 序号，不再静默覆盖丢文件。
- 删除 `per-file-ignores "tests/*" = ["S101"]`：`select` 里没有任何 `S*` 规则，
  这是**死配置**，只会让人误以为"测试里的 assert 已被显式放行"。
- 测试数与覆盖率（86.65% → 当轮实测值）与缺陷编号区间按实测同步到
  `README.md` / `README.en.md` / `docs/FILES.md` / `docs/02` / `pyproject.toml`。

### Fixed

- **界面显示/导出的配置与 `.pkt` 内部不一致（少一行默认路由）**：用户实测发现
  `配置文档.txt` 里 ISP1 是 9 行、而 `.pkt` 内部是 10 行（总计 108 vs 109）。
  根因：`topology_builder._inject_isp_default_route` **只往 XML 里塞**那行
  `ip route 0.0.0.0 0.0.0.0 <WAN 口>`，没有写回 spec——而 GUI 输出区的「拓扑规格 JSON」
  与「导出配置 .txt」读的都是 spec。用户照导出文本核对会以为"生成漏了东西"。
  现在新增 `topology_builder.inject_isp_default_route(spec, links)` 并在
  `pipeline.generate_topology` 里**在 build_pkt 之前**调用，使"界面显示 / 导出 / `.pkt`"
  三者逐行一致；XML 侧的同名注入保留为**幂等**双保险（已有默认路由则跳过）。
  另外补上"设备**没有** `config` 键时也要补路由"的分支——此前会被静默跳过（这个缺口是
  写管线级用例时才暴露的：`test_pipeline` 的规格里路由器本就没有 `config`）。
  新增管线级用例 `test_isp_default_route_is_visible_in_spec_not_just_in_pkt`。
- **导出的配置 `.txt` 是 CRLF**：GUI 用 `open(..., "w")` 在 Windows 文本模式下会把
  `\n` 翻成 `\r\n`，而仓库把 `.txt` 声明为 LF——用户把试验产出放在仓库里就会绊倒
  `test_declared_lf_extensions_are_really_lf`（实测：`测试示例\1\配置文档.txt`）。
  导出改为 `newline=""`：产出全 LF，与仓库约定一致，且配置文本粘进 CPT 的 CLI 时
  不会夹带多余的 `\r`。
- **本地试验产出目录未忽略**：`测试示例/`（用户放生成物的地方）未进 `.gitignore`，
  于是它的内容会被仓库卫生用例扫到。已加入 `.gitignore`（与 `out/` 同类）。
- **「测试连接」永远显示失败（用户实测报告，第十二轮交付后）**：GUI 的连通性探测用
  `max_tokens=1` + `json_mode=False`（根本不要 JSON），而截断判定
  （`finish_reason == "length"`）当时写在 `nlp_parser._chat()` 里**无条件**触发，
  消息还写着"JSON 不完整"。结果：**任何**有效凭据下点「测试连接」都 100% 报
  `模型输出被 max_tokens=1 截断，JSON 不完整。请调大 max_tokens（大拓扑建议 8192 以上）`，
  而真实故障（断网 / 鉴权失败 / 余额不足）反被这条消息盖住；截断被重试路径重复触发，
  输出区还刷出多条相同报错。修法：
  ① `_chat()` 改为返回 `(content, finish_reason)`，把"截断是不是错误"的判断**下移到
  `_chat_json()`**（确实需要 JSON 的那一层）——非 JSON 探测不再误报，
  JSON 路径的 **fail-fast 语义不变**（`max_tokens` 是请求参数，重试改不了它，
  失败一次即抛，仍由 `test_truncated_output_detected` 与 e2e 的 `requests == 1` 钉住）；
  ② 探测预算 `max_tokens=1` → `_CONNECTION_TEST_MAX_TOKENS = 32`，让用户真能看到模型返回；
  ③ 成功文案如实区分"连接正常但输出被截断"；
  ④ "一句话都没输出就被截断"改为明确报错，且消息不再谎称 JSON。
- **API Key 关窗即丢（用户实测报告，第十二轮交付后）**：只有「保存配置」按钮会落盘，
  用户填完 Key 点「测试连接」、看完报错直接关窗口，`config.json` 就从未生成——下次启动
  Key 栏又是空的（用户："退出后 key 也没法保存"）。现在关窗
  （`WM_DELETE_WINDOW`）会把**未保存**的 API 配置静默落盘后再关闭；只在"文本框的值与
  本次会话开始时不同"才写盘（避免"打开看一眼"就把默认值写成 config.json，把"配置缺失"
  变成"配置存在但 Key 为空"）；写盘失败只记日志 + 写输出区，**绝不阻塞关窗**。
- **"规则取全"的分隔符表混进了手工项（第十二轮复核 R12-1）**：`U+2500`
  （BOX DRAWINGS LIGHT HORIZONTAL）的名称**不含** DASH/MINUS/HYPHEN/SWUNG/TILDE/MACRON
  任何关键词、并不满足那张表自称的规则，却被放在"纯规则派生"的
  `_DASH_LIKE_SYMBOL_RANGES` 里。后果是**静默**的：日后按注释机械重生成这张表会丢掉它的
  掩码，而反向规则扫描用例照样全绿（那份用例只校验"规则 ⊆ 实现"，手工项不在它射程内）。
  现在把 `U+2500` 移回 `_DASH_LOOKALIKES`（它本来也只那一处能表达），并给规则表加上
  **import 期不变量**：表 ⊆ 规则现场枚举 ∪ 手工例外清单（`_DASH_RULE_MANUAL_EXCEPTIONS`，
  目前为空），另加"表不得少于 100 个码位"防误删；`U+2500`/`U+30FC` 两个手工项各有一条
  存在性断言。用例侧补"表纯度"自检——这已是同一类错误的**第四次**收口
  （`Cf` → `Pd` → 符号族 → 规则表纯度）。
  校验方向刻意做成**单向**（表 ⊆ 规则）：本机 `unicodedata` 是 13.0.0 而 CI 跑
  3.10/3.11/3.12 三档 Unicode（14.0.0/15.0.0），相等断言会在换 Python 时产生假红；
  "表落后于新 Unicode"由既有的反向规则扫描用例（规则 ⊆ 实现）在 CI 上红出来。
  行为**零变化**：`U+2500`/`U+30FC` 仍被当作分隔符（`_DASH_SEPARATORS` 去重后仍是 131 个）。
- **缺陷编号区间 F-01 ~ F-52 不实**：`docs/01` 实际只到 **F-50**（F-51 从未出现，
  F-52 只出现在那句声明本身里）。改为 F-01 ~ F-50，并新增断言：声明的区间必须等于
  `docs/01` 里真实缺陷编号的最大值且不得跳号。
- **`api_base` 的凭据剥离仍可绕过**：凭据待在**路径**（`/api_key=sk-…/v1`）、
  `;` 分隔的查询串、`%3D` 形式、`#fragment` 里时会原样进异常文本与日志。现在一律
  丢弃查询串与 fragment、路径里的凭据片段也删掉；未闭合的 IPv6 地址（`https://[::1/v1`）
  给中文错误而不是英文裸 `ValueError`。
- **API Key 预检与脱敏口径不一致**：`;`/`,`/`)`/`"` 这类日志结构字符既会被 urllib3
  照发到线上，又让 `redact()` 只能掩住前半段。判据改为"无空白/控制字符/非 latin-1/
  结构字符"，从源头拒绝。
- **`redact()` 会改坏生成的 IOS 配置**（第五轮引入的回归）：`hostname SK-CORE-SW1`
  曾被掩成 `hostname ***`，界面显示与导出 `.txt` 不一致。`sk-`/`rk-` 规则现在要求
  本体"像密钥"（含小写或长度 ≥12），并有 `test_config_text_is_not_corrupted` 钉住。
- **空载荷 `.pkt` 被判为损坏**（第五轮引入的回归）：`declared == 0` 时不再传
  `max_length=0`（那会让 zlib 不消费任何字节、`eof` 恒为 False）。
- **`_work_test_connection` 漏改 `BaseException`**：`SystemExit` 逃出 worker 后队列
  为空，"测试连接"按钮永久失效且无提示。
- **根启动脚本 `main.py` 丢弃退出码**：`python main.py …` 失败时退出码恒为 0，
  抵消了 `_handle_error` 的修复；现为 `raise SystemExit(main())`。
- **`config` 字段类型未校验**：字符串会被下游逐**字符**写成配置且仍报"生成成功"
  （静默数据损坏）；嵌套列表/整数抛裸英文 `AttributeError`。现在校验为字符串列表。
- **`normalize_port` 漏一类绕过**：`\u200e/\u200f/\u00ad/\u180e/\u061c/\u2066` 等
  格式字符与全角数字、`Fast Eth 0/1` 写法不被判等。现在按 Unicode `Cf` 类别清理 +
  NFKC 归一化 + 扩展别名。
- **自检报告会明文写入 `api_base`**（唯一不经 `_redact_out` 的落盘口）。
- `THIRD-PARTY-NOTICES.md` 的两条自带复核命令与注解不符：密钥扫描命令的"应为空"
  已不成立（夹具含 3 处合成假密钥），产物检查命令的"应无输出"实际会命中说明注释。
  前者改判据为"命中必须全出自 `tests/`"并换成能打印文件路径的命令，后者改为只看
  生效配置行并补正向交叉验证；§5 的一行式 `-c` 命令在 PowerShell 双引号参数下是
  **SyntaxError**，改为 here-string 形式。
- `.github/ISSUE_TEMPLATE/bug_report.md` 仍在教"直接调用 exe 自检"（PowerShell 不会
  等待 GUI 子系统产物，命令 0.2 s 返回、无输出、退出码为空）；已改为
  `Start-Process -PassThru -Wait`，并新增"扫描全部 Markdown、禁止此类指令行"的守卫。
- `docs/02` §0.3 的门禁数字 `43/43` 与实测 45 不符；§0 前言仍写"两轮"且未链接
  第三/四/五轮；§0.4 的漂移扫描判据写成区间 `[60,90)`（实现是无下界"除固定门禁值外
  任何 <90"）；§0 的 `LICENSE` 字节数未区分 LF/CRLF 两种落盘形态（11358 / 11560）；
  `_run_headless()` 只覆盖 `--gui-smoke`；NFR-06 的超长行数更新为当前实测 19 并注明棘轮。
- `README.en.md` / `docs/02` 的覆盖率漏改处（一个 87%、一个 86% 并存）。
- `tests/test_gui_app.py` 的 `import tkinter` 原本在 `try` 之外：没有 tkinter 的环境
  会在**收集阶段** error 而不是按文档所说"整体跳过"。
- **第八轮复核 F-2：去 `\b` 时漏给 `_SEPARATED_SECRET_RE` 加判据**（本轮修复自己
  引入的回归，与它自己发现的 W10 同类）。于是"以 `sk`/`rk` 结尾的英文单词 + `- ` +
  至少 6 个 token 字符"被误掩：`risk- assessment` → `ri***`、`network- attached` /
  `framework- generated` / `benchmark- results` / `work- in-progress` 同类；复核者
  构造的真实 48 行 IOS 配置里 `banner motd #… risk- assessment required#` 被改坏。
  同类问题也存在于 `_PREFIX_PATTERNS` 的**粘连**分支（`network-attached`、`mask-aligned`）。
  两条规则现在都只在"本体像密钥"时才掩，并补了 7 类误掩的回归用例。
- **第八轮复核 F-1：`redact()` 误掩长设备名**，根因是"本体总长 ≥24 即掩"——
  `hostname SK-Distribution-Access-Switch-01` → `hostname ***`。而导出 `.txt` 写的是
  原样 `dev["config"]`、界面显示过 `_redact_out`，于是**界面显示与导出文件不一致**，
  用户复制到 CPT 里的内容是错的。判据改为按**分段**判断（每段 ≤24；单段必须是
  "词 + 至多两位编号"），`SK-Distribution-Access-Switch-01`、
  `SK-INFRASTRUCTURE-SW-01`、`sk-switch1` 都不再被掩；`SK-ABCDEF123456` 这类
  单段十六进制令牌仍被掩。新增"走真实 `cli_generator.generate_cli()` 路径、
  界面显示 == 导出内容"的用例（原先只钉住 `SK-CORE-SW1` 一种短拼写）。
- **第八轮复核 F-3：`normalize_port` 的族名前缀是无边界替换**：
  `GEthernet0/1` → `gigabitethernetthernet0/1`（凭空造出 `thernet`）、
  `switch0` → `serialwitch0`。现在族名别名后面**必须紧跟数字**，非标准拼写只落到
  兜底的小写归一。
- **第八轮复核 R5/R6/R10：三处"零防线"补用例**。① 全部 9 条厂商前缀规则都去掉了
  `\b`，但仓库只覆盖 `sk-`；把 `\b` 加回 `ghp_`/`pypi-` 时全量测试仍全绿——现在
  逐一钉住 9 条规则的粘连形态。② `_post_with_retry` 的源头 `redact()` 是唯一挡住
  "Key 粘进主机名"（`_sanitize_api_base` 不剥 netloc）的防线，此前删掉仍全绿——现在
  直接断言错误文本不含原 Key。
- **第九轮复核 F-1（第二波）：判据仍然"过严又过松"，两侧各错 5 例与 2 例**。复核者用
  真实产品路径穷举了 33 个合法设备名与 8 个真 Key 形态：`SK-Core-Switch`、`sk-access-switch`、
  `SK-ACCESS-SWITCH`、`SK-Core-Switch-Main`、`SK-` + "A"×25 + `-01` 这 5 个**不带编号/长
  分段**的合法名被误掩（界面显示与导出 `.txt` 不一致）；而 `sk-live-abcdef0123456789`、
  `sk-proj-abcdefg1234567` 这两个**分段看起来像词**的真 Key 形态被原样放行。判据相应收敛：
  ① 多段设备名**不再要求带编号**；② 分段长度上限 24 → 32（覆盖 `INTERNATIONALIZATION`，
  仍挡住 `sk-ant-api03-<95 位>`）；③ 新增"字母 + **≥6 位数字尾** = 密钥本体"（设备名的
  编号是 1–4 位）；④ 单段设备名改为"短词(≤6 字母) + 1–4 位编号"；⑤ 新增"**小写前缀** +
  厂商二级前缀（`live-`/`test-`/`proj-`/`svcacct-`/`admin-`/`ant-…`/`or-v1-`）"一律掩
  ——`SK-TEST-01`/`SK-PROJ-01` 这类大写设备名不受影响。
- **第九轮复核 F-2（Unicode 分隔符与隔离字符）：`—` 这类破折号让 Key 整段漏进 stdout 与日志**。
  复核者实测 `sk—0123456789abcdef`（**中文输入法/文字处理器的自动更正**会把 `-` 换成 `—`）
  在真实 `main.py` 上把完整 Key 打进了 CLI 输出与日志文件——因为分隔符只认 ASCII `-`/`_`
  与 `%2D`。现在连字符族扩到 U+2010–U+2015、U+2212、U+2500、U+30FC、U+FE63、U+FF0D、
  U+FF3F（并区分下划线族，`task_runner` 仍走标识符分支），URL 编码补 `%5F`；
  "前缀与本体被隔开"的分离规则再补零宽/格式字符（ZWSP/ZWNJ/ZWJ/LRM/RLM/U+180E/
  U+00AD/BOM 共 8 项）。14 个分隔符形态 × 14 个隔离字符形态全部被掩，普通标识符与设备名不受影响。
- **第九轮复核 F-3（尾部换行陷阱）**：三个分段判据原用 `$` 收尾，`re.match("^…$", "abc\n")`
  会因"`$` 允许结尾换行"而命中。当前调用点不可达（body 来自 `[A-Za-z0-9_\-]` 字符类），
  但已全部改为 `\Z`，消除这一潜在陷阱。
- **第九轮复核（主机名前导标签）**：`https://sk-live-…host.example/v1` 这种"Key 作为主机名
  第一个标签"的写法，`_sanitize_api_base` **不剥 netloc**（设计如此：剥标签会改变目标主机）。
  实测出口 `redact()` 对 9 种真 Key 形态（含 `sk-ant-api03-`、`sk_test_…`、
  字母在前的 `sk-live-abcdef0123456789`）**全部掩住**，且 `api.task-runner.example`
  这类含 `sk-`/`rk-` 词根的**合法主机名**不会被吃掉。
- **第九轮 Q-1 的第二条泄漏通道：交付 exe 的 `--selftest` → `dist\selftest.txt`**。
  自检报告是唯一不经 `_redact_out` 的明文落盘口（第五轮 B6 的防线），但当时用例只覆盖
  "数字在前"的形态（`sk-live-9f3a2b…`），字母在前的回归形态会原样落盘。现在用例覆盖
  5 种形态 + netloc 形态。
- **第九轮 F-2 残留**：`risk- Administration`（Title 式单词）被掩成 `risk-*** note`，
  连空格一起吃掉了。`_is_secret_shaped` 的第 2 条判据除"全小写字母"外再排除 **Title 式
  单词**——`administration`/`Administration` 都不掩，`ABCDEFGHIJKLMNOP`/`AbCdEf…` 仍掩。
- **第九轮 Q-5/Q-6/Q-7/Q-8 的订正**：`THIRD-PARTY-NOTICES §5(4)` 删掉"本文件不会被
  自己的规则命中"那句（按其自带命令实测命中自身）；`_PREFIX_PATTERNS` 的规则 2 注释
  改为"除**设备名形态**外一律掩"（原文只写"多段"，与实现不符）；端口族名别名补 `Se`
  （`Se0/0/0` 与 `Serial0/0/0` 现在等价）；补 4 条真值表边界用例（单段总长、长分段门槛
  13、尾巴 `≥20`、路径高熵 `{19,}`），并把 X11/X12/X13 三个新变异补进清单
  → **40 项 40 KILLED**（第十轮又补 X14~X18 → **45 项 45 KILLED**）。
- **分隔符族改为"规则取全"（同一类错误的第三次收口）**：人工枚举 → 按 `Pd` 取全（第十一轮）
  → 本轮把**类别 ∈ {Pd,Sm,So,Sk,Po,Pc} 且名称含 DASH/MINUS/HYPHEN/SWUNG/TILDE/MACRON**
  的 **127 个码位**全部并入，并新增 `test_every_dash_like_symbol_is_a_separator` 做
  **反向规则扫描**（用 `unicodedata.name`+`category` 现场列候选、逐码位断言被掩），
  以后规则扩表未跟上会直接红。同类教训累计三次（`Cf`、`Pd`、名称/符号族）。
- **第十一轮复核（同一类错误的第三次）**：破折号族原先是**人工枚举**的 11 个码位，复核者按
  Unicode 类别 `Pd` 一扫就找出 **16 个漏的**（U+058A/05BE/1400/1806/2E17/2E1A/2E3A/2E3B/
  2E40/301C/3030/30A0/FE31/FE32/FE58/10EAD），另有 7 个"形似连字符"的非 `Pd` 码位
  （U+2043/U+02D7/U+2212/U+2500/U+2796/U+30FC/U+FF5E）——实测完整 Key 会进 stdout 与日志。
  改为按类别取全（`_DASH_PUNCTUATION_RANGES` 列全 25 个 `Pd` + `_DASH_LOOKALIKES`），
  并新增 `test_every_dash_punctuation_char_is_a_separator` 逐码位断言。
  **教训**：字符集合判据的枚举写法迟早被按类别穷举打回（`Cf` 一次、`Pd` 一次）。
- **第十轮 R10-1（漏掩，中）**：粘连 + 键**自身**的连字符被"自动更正"成 Unicode 分隔符时
  整段漏掩——`redact("xsk—live—0123456789abcdef")` 原样，真实 `main.py` 上 stdout 与
  日志均泄漏，交付 exe 的 `--selftest` 还把完整 Key 写进 `dist\selftest.txt`。根因是
  本体字符类不含非 ASCII 分隔符，匹配在第一个 `—` 处截断成 `live`。现在本体字符类改为
  `_BODY_CHAR_CLASS`（连字符族 + 字母数字 + 下划线族）、分段切分同步用 `_SEGMENT_SPLIT_RE`。
- **第十轮 R10-2（漏掩，中）**：零宽字符改为**按 Unicode 类别穷举**——第九轮只枚举了 8 个，
  复核者立刻找出 U+202E/U+2060/U+061C 等未列码位（完整 Key 进 stdout + 日志）。
  `_FORMAT_RANGES` 现列全 `Cf` 区间，并有 `test_every_unicode_format_char_is_a_gap`
  用 `unicodedata.category` 扫 BMP+SMP 的**全部 161 个 `Cf` 码位**逐一断言。
- **第十轮 R10-4（性能，低-中）**：`_SECRETISH_SEGMENT_RE` 的高熵支路在纯字母长分段上
  二次回溯（16k → 3.9 s，外推 100k ≈150 s），而 `api_base` 是用户可编辑字段。
  该支路移出正则、改为 O(n) 的 `_is_high_entropy_segment`（长度 + 数字位置 + 字符集，
  与原支路逐例等价）：16k → 0.48 ms、100k → 3.2 ms。
- **第十轮 R10-5/R10-6/R10-7（覆盖缺口）**：厂商二级前缀表 7 条里 5 条零防线 → 补
  "只靠该分支才被掩"的用例与变异 X16/X17/X18；N14 的尾巴断言原为**空断言**
  （`api_key=***` 自带 `***`）→ 改为 `assertEqual(redact("*** abcdefghijklmnopqrst"), "*** ***")`；
  分段上限 32 与数字尾门槛 6 补恰好边界的用例。清单 **45 项 45 KILLED**。
- **第十轮 R10-8/R10-9（文档化取舍）**：单段**无编号**的小写设备名（`sk-switch`/`sk-router`）
  与"小写前缀 + 厂商前缀"的设备名（`sk-test-01`）仍被掩——真厂商 Key 一律小写前缀，
  把它们当设备名会放过真 Key；大写前缀的同类名字（`SK-CORE`/`SK-DISTRIBUTION`/`SK-<A×25>`）
  本轮改为一律保留（R10-2 的第三波误掩）。
- **第十轮 R10-10（文档数字）**：`docs/02 §0.8` 同节自相矛盾（"28 × 13" 与 "14 × 14"、
  "补 7 类"后列 8 项）→ 按用例实测统一为 **14 个分隔符形态 × 14 个隔离字符形态**、
  "8 项"，并新增 `docs/02 §0.9` 逐条记录第十轮发现与处置。
- **第九轮 Q-10（冻结可复现性）**：本机 `core.autocrlf=true` 时 `git archive` 会把
  `text=auto` 的 8 个根文件写成 CRLF（工作区是 LF，而仓库 LF 卫生用例的扩展名白名单
  不含这些后缀 → 门禁看不见）。**第十轮 R10-3 指出只关 `autocrlf` 不够**：实测它与默认
  产出逐字节相同，必须同时 `-c core.eol=lf`；且核对必须用 `git hash-object --no-filters`
  ——`git hash-object` 会套 clean 过滤（CRLF→LF），"快照有 CRLF"也会报一致（第九轮的
  `extra=0 diff=0` 就是这种假阳性）。另外：交付 exe 把 `selftest.txt`/`gui_smoke.txt`/日志
  写到 **exe 自身所在目录**（不看 cwd），验产物前必须先把快照复制到 `%TEMP%`。

### Security

- **密钥可能经 `api_base` 进入错误文本**：`api_base` 是用户可编辑字段，把凭据写在
  查询串（`?api_key=…`）或 userinfo（`https://user:pass@host`）里时，URL 非法会让
  `requests` 把**原始串**回显进异常，而该异常会进 GUI 输出框、CLI stdout 与日志。
  现在在拼 URL **之前**剥离 userinfo 与凭据型查询参数；地址不是完整 http(s) 时给出
  不含原文的中文错误（第三轮复核 A1）。
- `redact()` 补两类漏网形态：前缀与密钥本体之间被空白/换行拆开（`sk-\nABCDEF123456`）、
  以及掩码之后仍跟着的密钥尾巴（`Bearer sk-AAAA SUPERSECRET…`）；赋值形态同时认
  URL 编码的 `%3D`。
- API Key 预检从"6 个控制字符黑名单"改为"必须是无空白、无控制字符的可打印 latin-1"：
  U+2028/U+3000 这类字符会让 `requests` 抛 `UnicodeEncodeError`（不是
  `RequestException`，会逃出重试层的收敛），而 `\x1c`-`\x1f` 会被 urllib3 原样发到线上
  （第三轮复核 A2）。
- 解压上限（64 MB）从"只在 `topology_reader` 生效"收敛为 `pkt_crypto` 的公共检查，
  覆盖 `verify_pkt` 与 `export_device_templates`（`collect_templates.py` CLI 可达）；
  有界解压补 `eof`/`unconsumed_tail`/长度一致性校验，截断流不再静默返回部分数据
  （第三轮复核 A3/A13）。
- **密钥与 `api_base` 粘连时原样泄漏**（第七轮 B-1，本轮唯一被**证伪**的安全声明）：
  厂商前缀规则要求 `\b` 词边界，于是"少写一个 `/`"的 `/v1sk-live-0123…` 不匹配；
  而 `requests` 会把整条 URL 回显进异常 → CLI stdout / GUI 输出区 / 日志文件同时出现
  完整 Key（无桩真实网络复现）。现在三层一起改：① 前缀与分隔规则去掉 `\b`；
  ② `_sanitize_api_base` 增加"路径里像密钥的分段整段删除"；③ `_post_with_retry` 在
  **源头**对原始异常文本过一遍 `redact()`。三层都补了端到端用例（断言**发出的 URL**
  里不含秘密，不依赖出口脱敏），并用 `scripts/verify_no_key_leak.py` 走真实 `main.py`
  复现。
- **"粘连形态已修"这一声明曾被表述过宽**（第八轮 S-1 如实收窄）：实际被掩的是
  "粘连 **且本体像密钥**"（含数字、或非全小写字母的长分段）。`xsk-abcdefghijkl`
  （连字符 + 全小写纯字母）与英文复合词 `network-attached` 在字符层面**不可区分**，
  本模块选择不掩（误掩会改坏用户可见的配置文本）；能力边界已写进 `redact()` 与模块
  docstring，并有 `test_short_glued_forms_are_a_documented_boundary` 把取舍钉住。

### Docs

- README（中英）把 `.\dist\NetConfigSuite.exe --selftest` 改为
  `Start-Process … -PassThru -Wait` 写法并说明原因：exe 是 GUI 子系统产物
  （`console=False`），PowerShell 不会等待它，直接调用会立刻返回、无输出、退出码为空。
- README / CONTRIBUTING / PR 模板的门禁清单补上第 5 道（`scripts/check_doc_numbers.py`）
  与第 6 道（`scripts/mutation_check.py`，变异复验）。
- **界面截图改为指针无关 + 全宽逐像素比对**：ttkbootstrap 的按钮/滚动条按**物理指针
  位置**渲染 hover 高亮，指针恰好停在界面上时会让"同一界面"差出成片像素（实测 32459
  像素、两次渲染彼此一致，看着像"界面改了"）。`scripts/screenshot_gui.py` 现在在**建窗
  之前**把指针挪到屏幕角落、结束再还原（先建窗再挪无效：控件第一次绘制就已是 hover 态），
  新鲜度用例随之把排除的右侧 30px 收回到 **0**，判据比之前更严。
- 截图新鲜度用例保留"出现差异时再渲染一次确认"：两次渲染互不相同时明确报告是环境竞争，
  而不是误判成"界面已改动"。
- **第八轮复核 D-2/D-3/D-4 的文档订正**：`docs/02` 的变异清单基数"从 **15** 项扩到 36 项"
  不实（实测上一提交是 **28** 项）；`THIRD-PARTY-NOTICES §5(4)` 的自检判据"命中只可能
  出自 `tests/`"当场不成立（`src/ai_network_suite/logging_setup.py` 的注释里含合成示例
  Key，另有一个未列出的 `tests/test_security.py`），改为如实描述；本节补上第七轮
  B-1 修复与第八轮订正的条目（此前 `[Unreleased]` 完全没有记录这次安全修复）。
- `docs/02` 新增 §0.7"第八轮复核：交付快照自身跑门禁会红 + 修复自引入的新误掩回归"，
  逐条记录 D-1/F-1/F-2/F-3 与三条零防线（R5/R6/R10）的发现与处置，并写明
  **冻结流程的修正**：构建证据（`selftest.txt`/`gui_smoke.txt`）留在被卫生测试跳过的
  `dist/` 目录，不得摊平复制到快照根目录。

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

[Unreleased]: https://github.com/TMS-VD/ai-network-suite/compare/v0.2.2...HEAD
[0.2.2]: https://github.com/TMS-VD/ai-network-suite/releases/tag/v0.2.2
[0.2.1]: https://github.com/TMS-VD/ai-network-suite/releases/tag/v0.2.1
[0.2.0]: https://github.com/TMS-VD/ai-network-suite/releases/tag/v0.2.0
[0.1.0]: https://github.com/TMS-VD/ai-network-suite/commit/e5bee52
