"""配置需求预设：功能②「生成配置指令」的内置提示词模板。

与 `topology_scenarios`（功能① 的场景模板）同构：用户选一个预设，配置需求框
自动填入；选「自定义」清空。区别在于**空输入的行为**：

* 功能① 空输入 → **继续拦截**（无输入的拓扑生成没有意义，用户已明确要求保留）；
* 功能② 空输入 → 回退到 `DEFAULT_CONFIG_PROMPT`，自动生成最佳配置指令。

因此 `DEFAULT_CONFIG_PROMPT` 既是"空输入的回退值"，也是预设列表里
「默认（自动最佳配置，推荐）」那一项的正文——**同一个字面量只有一处**，
改一处两处同步（这是 `capabilities.py` 以来本项目一贯的单一真源做法）。
"""

#: 功能② 的默认配置提示词（空输入时的回退值，同时是首个预设的正文）。
#:
#: 写法要点（见交接文档 §12.2）：功能② 的系统提示词已经会拿到拓扑摘要，
#: 缺的只是"要它做什么"，所以这里点名 "直接读取该拓扑、自行判断最佳配置"，
#: 让模型按拓扑**实际规模**取舍，而不是套模板；并明确"不要反问、不要要求补充
#: 信息"，否则模型可能只回一句"请提供更多细节"，用户什么都没拿到。
DEFAULT_CONFIG_PROMPT = (
    "请直接读取该拓扑，自行判断并给出最佳配置：按拓扑的实际规模与设备角色决定需要哪些配置"
    "——VLAN 划分与 SVI 三层互通、静态路由与默认路由、DHCP 地址池与 DNS、出口 NAT 与 ACL、"
    "接口描述与端口划分；拓扑摘要里已有的 IP 与端口一律沿用，未指定的按 192.168.1.0/24 规划。"
    "不要反问，也不要要求我补充信息，直接为每台设备输出完整、可直接粘贴的 running-config。"
)

#: 配置需求预设：`(标题, 正文)`，结构、语义与 `topology_scenarios.SCENARIOS` 一致。
#: 标题长度决定 GUI 下拉框 `width`（中文按两个字符宽计），新增标题时同步核对。
CONFIG_SCENARIOS: list[tuple[str, str]] = [
    ("默认（自动最佳配置，推荐）", DEFAULT_CONFIG_PROMPT),
    (
        "全网完整配置",
        "为全网生成完整配置：每台交换机划分 VLAN 并把接入端口划入对应 VLAN，"
        "三层交换机配置 SVI 与 ip routing 完成 VLAN 间路由，接入交换机上联口改为 trunk，"
        "路由器/防火墙配置接口地址、静态路由与默认路由，并配置 DHCP 地址池让 PC 自动获取 IP。",
    ),
    (
        "只做 VLAN 划分与三层互通",
        "只为交换设备做 VLAN 规划与三层互通：在三层交换机上创建各 VLAN 的 SVI 并启用 ip routing，"
        "接入交换机创建 VLAN 并把接入端口划入，上联口改为 trunk；"
        "路由器/防火墙的出口配置与 NAT 保持原样，不要改动。",
    ),
    (
        "只补 DHCP 与 DNS",
        "只补齐地址自动分配：在三层设备上为每个终端 VLAN 配置 DHCP 地址池"
        "（network / default-router / dns-server / ip dhcp excluded-address 齐全，"
        "池的网关必须与该 VLAN 的 SVI 地址一致）；若拓扑里有 Server 提供 DHCP/DNS，"
        "则在各终端 VLAN 的 SVI 下配置 ip helper-address 指向它。其余配置保持不变。",
    ),
    (
        "边界加固（NAT 与 ACL）",
        "加固网络边界：在防火墙/出口路由器上配置 NAT（内网口 ip nat inside、外网口 ip nat outside、"
        "access-list 与 overload）、默认路由与回程静态路由，并用扩展 ACL 按最小权限"
        "放行内网出站流量、限制外网主动访问内网；内网设备的配置不要改动。",
    ),
    (
        "双上行与链路聚合（EtherChannel）",
        "重点处理接入交换机到核心的双上行：把两条上联口配置为 EtherChannel"
        "（interface range + channel-group mode on）并设为 trunk，核心侧对应端口做同样配置，"
        "确认 STP 不会把其中一条链路置为阻塞；同时在三层设备上补齐 VLAN 间路由。",
    ),
    (
        "自定义",
        "",
    ),
]

#: 默认选中的配置预设（与 `DEFAULT_CONFIG_PROMPT` 同源，不重复字面量）。
DEFAULT_CONFIG_SCENARIO = CONFIG_SCENARIOS[0][0]
