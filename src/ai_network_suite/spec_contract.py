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

import re
import unicodedata
from typing import Any, NoReturn

from . import capabilities

__all__ = [
    "SpecValidationError",
    "find_duplicate_ports",
    "find_self_loops",
    "normalize_port",
    "validate_spec",
]


class SpecValidationError(ValueError):
    """拓扑规格不合法（结构 / 必填字段 / 字段类型）。

    继承 ``ValueError``：调用方既可以用 ``except ValueError`` 统一兜底，
    也可以精确定位到本类型。
    """


#: 设备名长度上限：真实设备名远短于此，超长名字只会带来下游（导出文件名、
#: CPT 名称字段）的麻烦，因此在校验层直接拒绝。
_MAX_DEVICE_NAME = 128

#: XML 1.0 **无法表示**的字符。
#:
#: 依据 XML 1.0 的 ``Char`` 产生式：合法字符是 ``#x9 | #xA | #xD | [#x20-#xD7FF]
#: | [#xE000-#xFFFD] | [#x10000-#x10FFFF]``。因此**非法**集合正是
#: C0 里除 ``\t``/``\n``/``\r`` 之外的全部控制字符 + 孤立代理项 + ``U+FFFE``/``U+FFFF``。
#:
#: 为什么必须在规格层拦下（第三轮复核 A8）：``ElementTree`` 会**照原样**把
#: ``\x00``/``\x0b``/``\x1f`` 写进文件，产物在磁盘上"生成成功"，但 CPT/任何
#: XML 解析器都读不回来（``not well-formed``）——错误被推迟到用户打开文件那一刻。
#: XML 无法用字符引用表示这些码位，因此只能拒绝，不能转义。
#:
#: **第七轮验收 B-7 修正**：``\x7f``-``\x9f``（DEL 与 C1）在 **XML 1.0 里是合法**的
#: （只有 XML 1.1 才限制它们），实测 ``ElementTree`` 能写入并回读。此前把它们一并
#: 拒绝，理由写的是"XML 无法表示"——理由不成立，而且会误拒从 Windows-1252 粘贴
#: 进来的合法文本（如 ``\x92`` 代表右单引号）。因此按规范只拒真正非法的码位。
_XML_ILLEGAL_RE = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]")


def _xml_illegal_char(text: str) -> str | None:
    """返回文本里第一个 XML 非法字符（用于拼出可定位的中文错误），无则 ``None``。"""
    hit = _XML_ILLEGAL_RE.search(text)
    if hit is None:
        return None
    return f"U+{ord(hit.group()):04X}"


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
    if devices is None and "devices" in spec:
        # 键存在但值是 None 属非法：文档承诺"devices 必须是列表"，静默当成空表
        # 会让"规格写错了"变成"生成出一个空拓扑"（对抗式复核 A18）
        _fail("devices 必须是列表，实际是 NoneType")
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
        if len(key) > _MAX_DEVICE_NAME:
            # 超长设备名既没有现实意义，又会让导出文件名/CPT 名称字段出问题
            _fail(f"devices[{i}] 的名称过长（{len(key)} 字符，上限 {_MAX_DEVICE_NAME}）")
        bad = _xml_illegal_char(key)
        if bad is not None:
            _fail(
                f"devices[{i}] 的名称含 XML 非法字符（{bad}）："
                "XML 1.0 无法表示该码位，写进 .pkt 后 CPT 将无法打开"
            )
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
        # type / model / config 同样会被写进 XML（ENGINE/TYPE 属性与 RUNNINGCONFIG/LINE）
        for field_name in ("type", "model"):
            value = dev.get(field_name)
            if isinstance(value, str):
                bad = _xml_illegal_char(value)
                if bad is not None:
                    _fail(f"devices[{i}]（{key}）的 {field_name} 含 XML 非法字符（{bad}）")
        config_lines = dev.get("config")
        if config_lines is not None and not isinstance(config_lines, list):
            # 第五轮复核 B7：`config` 是**字符串**时，下游 `topology_builder` 会
            # 逐**字符**写成一行行配置（"hostname SW1" → 11 行单字符），产物静默损坏
            # 且仍报"生成成功"；是整数/嵌套列表时则抛裸英文 AttributeError。
            _fail(
                f"devices[{i}]（{key}）的 config 必须是字符串列表，"
                f"实际是 {type(config_lines).__name__}"
            )
        if isinstance(config_lines, list):
            for j, line in enumerate(config_lines):
                if not isinstance(line, str):
                    _fail(
                        f"devices[{i}]（{key}）的 config[{j}] 必须是字符串，"
                        f"实际是 {type(line).__name__}"
                    )
                bad = _xml_illegal_char(line)
                if bad is not None:
                    _fail(
                        f"devices[{i}]（{key}）的 config[{j}] 含 XML 非法字符"
                        f"（{bad}）：该行会被原样写进 running-config，"
                        "而 XML 无法表示该码位"
                    )

    links = spec.get("links")
    if links is None and "links" in spec:
        _fail("links 必须是列表，实际是 NoneType")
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
        # 连接方式（第十四/十五轮）：写了就必须是登记过且**有 8.2 样本**的取值。
        # 为什么要在这里拦：`cable` 不认识时构建层会**静默**退回铜缆直通，
        # 于是一个错别字（`"corss"`）或一个我们故意不支持的介质（`"serial"`/`"fiber"`）
        # 会表现为"用户要的没生效"，而不是一条能看懂的报错。
        cable = link.get("cable")
        if cable is not None:
            reason = capabilities.unsupported_reason(cable)
            if reason:
                _fail(f"links[{i}]（{link['src']} -> {link['dst']}）{reason}")
            if capabilities.normalize_cable(cable) is None:
                _fail(
                    f"links[{i}]（{link['src']} -> {link['dst']}）的 cable 取值 "
                    f"{cable!r} 不认识；可选：{', '.join(capabilities.CABLE_METHODS)}。"
                    "不指定（或留空）表示按铜缆直通线处理"
                )
        dce = link.get("dce")
        if dce is not None and dce not in ("src", "dst"):
            _fail(f"links[{i}] 的 dce 只能是 'src' 或 'dst'，实际是 {dce!r}")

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

    端口比较走 :func:`normalize_port`：``FastEthernet0/1`` 与 ``FastEthernet0/01``
    是同一个物理端口，按字符串比较会让查重被绕过（对抗式复核 A8）。

    Returns:
        形如 ``["SW1 的 FastEthernet0/1（2 条链路）"]`` 的描述列表，无重复时为空。
    """
    usage: dict[tuple[str, str], int] = {}
    shown: dict[tuple[str, str], str] = {}
    for link in spec.get("links") or []:
        for end, port in (("src", "src_port"), ("dst", "dst_port")):
            device = link.get(end)
            value = link.get(port)
            if not isinstance(device, str) or not isinstance(value, str) or not value.strip():
                continue
            key = (device.strip(), normalize_port(value))
            usage[key] = usage.get(key, 0) + 1
            shown.setdefault(key, value.strip())
    return [
        f"{device} 的 {shown[key]}（{count} 条链路）"
        for key, count in sorted(usage.items())
        if count > 1
        for device in (key[0],)
    ]


def find_self_loops(spec: dict[str, Any]) -> list[str]:
    """找出"自己连自己"的链路。

    一个端口不可能接在它自己所属的设备上；这类链路写进 `.pkt` 会让 ``FROM`` 与
    ``TO`` 指向同一个 save-ref-id（对抗式复核 A5 实测为静默通过）。
    """
    found: list[str] = []
    for i, link in enumerate(spec.get("links") or []):
        src, dst = link.get("src"), link.get("dst")
        if isinstance(src, str) and isinstance(dst, str) and src.strip() == dst.strip():
            found.append(f"links[{i}]：{src.strip()} 与自身相连")
    return found


#: 端口名等价归一化用的正则（交换机带槽位号 / 主机只有端口号两种形态）。
#:
#: * 别名覆盖 ``FastEthernet`` / ``Fast Ethernet`` / ``Fa`` / ``Fa0`` / ``f0``
#:   ——第三轮复核 A15 实测 ``f0/1``、``Fast Ethernet0/1``、``Fa0/1\u200b``
#:   都曾绕过查重，让两条链路写进同一个物理口；
#: * 数字部分限长 ``{1,4}``：端口号不可能是五位以上，而 CPython 3.10 的 ``int()``
#:   对超长数字是超二次方开销（第三轮复核 A4：``int("9"*4M)`` 空转数十秒且持 GIL）。
#:   限长让"超大数字"直接落到兜底分支，不需要额外的位数预检。
_PORT_ALIAS_RE = re.compile(
    r"^\s*(?:f|fa|fast\s*eth(?:ernet)?|eth(?:ernet)?)\s*0\s*/\s*(\d{1,4})\s*$", re.IGNORECASE
)
_HOST_PORT_RE = re.compile(
    r"^\s*(?:f|fa|fast\s*eth(?:ernet)?|eth(?:ernet)?)\s*(\d{1,4})\s*$", re.IGNORECASE
)

#: 零宽字符与其它**格式类**字符（``Cf``）：``str.strip()`` 与 ``\s`` 都不认它们，
#: 但粘贴端口名时经常混进来（``Fa0/1\u200b``）。第五轮复核 B8 把清单扩到"所有
#: Unicode 格式字符"（含 ``\u200e``/``\u200f``/``\u00ad``/``\u180e``/``\u061c``/
#: ``\u2066`` 等），因为它们同样能让"同一物理口"被当成两个端口。
#: 另外做 **NFKC 归一化**：全角 ``ＦａｓｔＥｔｈｅｒｎｅｔ０/１`` 会被折成半角，
#: 否则又是一条绕过查重的路径。


def _clean_port_text(port: str) -> str:
    """去零宽/格式字符 + NFKC 归一化 + 去首尾空白。"""
    text = unicodedata.normalize("NFKC", port)
    kept = [ch for ch in text if unicodedata.category(ch) != "Cf" and ch != "\u00ad"]
    return "".join(kept).strip()


#: 其它常见端口族的前缀别名折叠表（第七轮验收 B-8）。
#: ``Gi0/1``、``GigE0/1``、``GE0/1``、``GigabitEthernet0/1`` 指的是同一个物理口，
#: 而兜底分支只做小写归一 → 它们会被判成不同端口，让 ``build_pkt`` 写出"同口两条电缆"。
#: 这里把族名折叠成规范拼写；顺序敏感（长前缀在前，``ge`` 必须放在 ``gi``/``gig`` 之后）。
#: **别名后面必须紧跟数字**（``\s*(?=\d)``，第八轮 F-3）：早期实现是无边界前缀替换，
#: ``GEthernet0/1`` 会先被 ``ge`` 吃掉再拼上 ``gigabitethernet``，得到
#: ``gigabitethernetthernet0/1``（凭空造出 ``thernet``）；``switch0`` 同理会变成
#: ``serialwitch0``。加一条"后面必须是数字"的断言后，非标准拼写只落到兜底的
#: 小写归一，不再被拼坏。
_PORT_FAMILY_FOLD = (
    (
        re.compile(r"^(?:gigabitethernet|gigabite|gigabit|gige|gig|gi|ge)\s*(?=\d)", re.IGNORECASE),
        "gigabitethernet",
    ),
    (
        re.compile(r"^(?:fastethernet|fasteth|fast|fa|f)\s*(?=\d)", re.IGNORECASE),
        "fastethernet",
    ),
    # 第九轮 Q-7：补上 `Se`（`Se0/0/0` 原先是 `se0/0/0`，与 `Serial0/0/0`/`S0/0/0`
    # 不等价 → 同一个物理口能被写成两条电缆，和第七轮 B-8 同类）
    (re.compile(r"^(?:serial|ser|se|s)\s*(?=\d)", re.IGNORECASE), "serial"),
    (re.compile(r"^(?:management|mgmt|ma)\s*(?=\d)", re.IGNORECASE), "management"),
)


def _fold_port_family(text: str) -> str:
    """把 ``Gi``/``GigE``/``Fa`` 之类的前缀折叠成族名规范拼写。"""
    for pattern, canonical in _PORT_FAMILY_FOLD:
        if pattern.match(text):
            return pattern.sub(canonical, text, count=1)
    return text


def normalize_port(port: object) -> str:
    """把端口名归一化为可比较的规范形式（无法识别时只做大小写/空白归一）。"""
    if not isinstance(port, str):
        return ""
    text = _clean_port_text(port)
    if not text:
        return ""
    m = _PORT_ALIAS_RE.match(text)
    if m is not None:
        return f"FastEthernet0/{int(m.group(1))}"
    m = _HOST_PORT_RE.match(text)
    if m is not None:
        return f"FastEthernet{int(m.group(1))}"
    # 其它形式（Serial0/0/0、GigabitEthernet0/1 …）：先压掉全部 Unicode 空白、
    # 把 Windows 风格的 `\` 当作 `/`，再折叠族名前缀，最后统一小写。
    # 否则 "Gi0/1" 与 "GigabitEthernet0/1"、"Gigabit ethernet 0/1" 与
    # "GigabitEthernet0/1" 会被当成两个端口（第七轮验收 B-8）。
    compact = re.sub(r"\s+", "", text).replace("\\", "/")
    folded = _fold_port_family(compact).rstrip(".").lower()
    return re.sub(r"/{2,}", "/", folded)
