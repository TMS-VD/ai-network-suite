"""拓扑规格的结构契约：把畸形输入收敛为**带定位信息**的 ``SpecValidationError``。

为什么需要本模块
----------------
LLM 返回的 JSON 不可信。对抗式复核（缺陷 B-2 / B-3 / B-4 / B-7）显示：``None``、
字符串、缺字段的规格会以 ::

    KeyError: 'name'
    AttributeError: 'str' object has no attribute 'get'

这类**没有定位信息**的裸异常冒泡到 CLI/GUI，用户既看不懂，也无法据此修改提示词；
而另一端 ``build_topology_xml`` 又"半容忍"（一处用 ``d.get``、另一处用 ``d[...]``），
同一份数据在管线不同阶段得到不同待遇。

因此本模块提供**唯一**的结构校验入口 :func:`validate_spec`：

* 失败时抛出 :class:`SpecValidationError`（``ValueError`` 的子类，既有
  ``except ValueError`` 依然有效），消息形如
  ``拓扑规格非法：devices[3] 缺少有效的 type（必须是非空字符串）``；
* 校验只做"结构 / 必填 / 类型"，不做业务判断（不检查端口是否合法、拓扑是否合理）。

校验范围
--------
===================================  ==========================================
字段                                  规则
===================================  ==========================================
``spec``                             必须是 ``dict``
``devices``                          必须是列表；元素必须是对象；
                                     ``name`` 必须是非空字符串且**不重复**；
                                     ``model`` 若存在必须是字符串
``devices[].type``                   ``require_type=True`` 时必须是非空字符串
``links``                            必须是列表；元素必须是对象；
                                     ``src`` / ``dst`` 必须是非空字符串
``links[].src_port`` / ``dst_port``  若存在必须是字符串；
                                     ``require_ports=True`` 时必须非空
``warnings``                         若存在必须是字符串列表
===================================  ==========================================
"""

from __future__ import annotations

from typing import Any, NoReturn

__all__ = ["SpecValidationError", "find_duplicate_ports", "validate_spec"]


class SpecValidationError(ValueError):
    """拓扑规格不合法（结构 / 必填字段 / 字段类型）。

    继承 ``ValueError``：调用方既可以用 ``except ValueError`` 统一兜底，
    也可以精确定位到本类型。
    """


def _fail(message: str) -> NoReturn:
    raise SpecValidationError(f"拓扑规格非法：{message}")


def validate_spec(
    spec: Any,
    *,
    require_type: bool = False,
    require_ports: bool = False,
) -> dict[str, Any]:
    """校验拓扑规格的结构，返回原对象（不做拷贝、不做修改）。

    Args:
        spec: 待校验的规格。
        require_type: 是否要求每台设备都有非空 ``type``
            （生成 `.pkt` 的路径需要；布局/质量检查不需要）。
        require_ports: 是否要求每条链路都有非空 ``src_port`` / ``dst_port``
            （写 XML 时需要，否则会写出空端口名）。

    Returns:
        原 ``spec`` 对象（便于链式调用）。

    Raises:
        SpecValidationError: 结构不合法（``ValueError`` 子类）。
    """
    if not isinstance(spec, dict):
        _fail(f"spec 必须是 dict，实际是 {type(spec).__name__}")

    devices = spec.get("devices")
    if devices is None:
        devices = []
    if not isinstance(devices, list):
        _fail(f"devices 必须是列表，实际是 {type(devices).__name__}")

    first_index: dict[str, int] = {}
    for i, dev in enumerate(devices):
        if not isinstance(dev, dict):
            _fail(f"devices[{i}] 必须是对象，实际是 {type(dev).__name__}")
        name = dev.get("name")
        if not isinstance(name, str) or not name.strip():
            _fail(f"devices[{i}] 缺少有效的 name（必须是非空字符串）")
        key = name.strip()
        if key in first_index:
            # 重名会让"按名查表"的布局/连线静默丢设备（对抗式复核 B-7），必须拦下
            _fail(f"devices[{i}] 的名称 {key!r} 与 devices[{first_index[key]}] 重复")
        first_index[key] = i
        if require_type:
            dtype = dev.get("type")
            if not isinstance(dtype, str) or not dtype.strip():
                _fail(f"devices[{i}]（{key}）缺少有效的 type（必须是非空字符串）")
        model = dev.get("model")
        if model is not None and not isinstance(model, str):
            _fail(f"devices[{i}]（{key}）的 model 必须是字符串或省略")

    links = spec.get("links")
    if links is None:
        links = []
    if not isinstance(links, list):
        _fail(f"links 必须是列表，实际是 {type(links).__name__}")

    for i, link in enumerate(links):
        if not isinstance(link, dict):
            _fail(f"links[{i}] 必须是对象，实际是 {type(link).__name__}")
        for end in ("src", "dst"):
            value = link.get(end)
            if not isinstance(value, str) or not value.strip():
                _fail(f"links[{i}] 缺少有效的 {end}（必须是非空字符串）")
        for port in ("src_port", "dst_port"):
            value = link.get(port)
            if value is None or (isinstance(value, str) and not value.strip()):
                if require_ports:
                    _fail(f"links[{i}]（{link['src']} -> {link['dst']}）缺少 {port}")
            elif not isinstance(value, str):
                _fail(f"links[{i}] 的 {port} 必须是字符串")

    warnings = spec.get("warnings")
    if warnings is not None and (
        not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings)
    ):
        _fail("warnings 必须是字符串列表")

    return spec


def find_duplicate_ports(spec: dict[str, Any]) -> list[str]:
    """找出被多条链路占用的 ``(设备, 端口)``。

    物理上不可能出现"一个交换机端口接两台设备"，但 LLM 完全可能写出这种规格，
    而此前它会**顺利**写进 `.pkt`（对抗式复核 B-4）。空端口（``""``/缺失）
    不计入——它们由调用方另行处理。

    Returns:
        形如 ``["SW1 的 FastEthernet0/1（2 条链路）"]`` 的描述列表，无重复时为空。
    """
    usage: dict[tuple[str, str], int] = {}
    for link in spec.get("links") or []:
        for end, port in (("src", "src_port"), ("dst", "dst_port")):
            device = link.get(end)
            value = link.get(port)
            if not isinstance(device, str) or not isinstance(value, str) or not value.strip():
                continue
            key = (device, value.strip())
            usage[key] = usage.get(key, 0) + 1
    return [
        f"{device} 的 {port}（{count} 条链路）"
        for (device, port), count in sorted(usage.items())
        if count > 1
    ]
