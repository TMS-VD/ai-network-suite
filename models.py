"""数据模型定义（Pydantic v2）。

对应交接文档 PROJ-NET-001 第 3 节 models.py：
必须包含 Device(name, type)、Interface(port, vlan, ip)、Connection(src, dst)。

顶层 NetworkTopology 用于对整份拓扑 JSON 做一次性校验，保证 AI 输出
与本地数据都符合同一套结构约束。
"""

from typing import Literal

from pydantic import BaseModel

# 设备类型：switch（交换机）/ router（路由器）/ pc（主机）
DeviceType = Literal["switch", "router", "pc"]


class Device(BaseModel):
    """网络设备。"""

    name: str
    type: DeviceType


class Interface(BaseModel):
    """设备接口。

    port: Cisco 风格端口名，如 f0/1、g0/0、g0/1。
    vlan: 所属 VLAN 编号；缺省（None）时按 VLAN 1 处理。
    ip:   形如 "192.168.1.1/24" 的地址；缺省时由补全逻辑按
          192.168.1.0/24 网段顺序分配（检查点 2）。
    device: 所属设备名（引用 Device.name）。这是对交接文档字段集的
          扩展：当拓扑中有多台设备时用于区分接口归属；缺省时回退到
          拓扑中的第一台交换机。
    """

    port: str
    vlan: int | None = None
    ip: str | None = None
    device: str | None = None


class Connection(BaseModel):
    """设备之间的连接，src/dst 引用 Device.name。"""

    src: str
    dst: str


class NetworkTopology(BaseModel):
    """整份拓扑 JSON 的顶层模型。"""

    devices: list[Device] = []
    interfaces: list[Interface] = []
    connections: list[Connection] = []


def validate_topology(data: dict) -> NetworkTopology:
    """校验原始 dict 是否符合拓扑结构，返回模型实例。

    Raises:
        pydantic.ValidationError: 结构不合法（是 ValueError 的子类，
            由调用方转成友好中文提示）。
    """
    return NetworkTopology.model_validate(data)
