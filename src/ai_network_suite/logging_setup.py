"""统一日志配置（REQ-D-08）。

问题背景（评估缺陷 F-12）
------------------------
重构前整个项目**没有一处** ``logging``（``getLogger`` 命中数为 0），只有 ``print()``
和 GUI 文本框。生成失败时唯一线索是一段 200 字符的模型返回预览，无法复现、无法定位。

本模块提供
----------
* :func:`setup_logging` —— 进程内一次性日志初始化：
  默认写 stderr；打包运行（``--windowed`` 无控制台）或显式指定时写日志文件；
  可用环境变量 ``AI_NETWORK_SUITE_LOG_LEVEL`` / ``AI_NETWORK_SUITE_LOG_FILE`` 覆盖。
* :func:`redact` —— 从任意文本中抹掉密钥形态的串，保证**日志里永远不出现 API Key**。

安全约束
--------
日志是密钥泄露的常见途径（用户把日志贴到 issue 里）。因此：

1. 所有日志出口经 :func:`redact` 过滤；
2. ``requests``/``urllib3`` 的日志级别被压到 WARNING，避免把请求头整体打进日志。

**这句声明的边界（第七轮验收 B-4 如实收窄）**：:func:`redact` 认的是**已知形态**
（厂商前缀令牌、``Bearer``/``Basic`` 头、``键名=值`` 赋值），它保证的是"应用自己
打印密钥"这条路被堵住，而不是"从任意文本里识别高熵字符串"。因此准确的表述是
**"已知形态的密钥不会进日志出口"**，而不是"日志里永远不会出现密钥"。

**第八轮复核 S-1 又收窄了一档**：连字符**粘连**在字母/数字之后的短形态，只有
"本体含数字（≥6 字符）或本身像密钥（≥8 含数字的分段、≥13 且非全小写字母的分段）"
才被掩。``xsk-abcdefghijkl``（连字符 + 全小写纯字母）与英文复合词
``network-attached`` 在字符层面**不可区分**，本模块选择**不掩**——因为误掩会改坏
用户可见的配置文本（第八轮 F-1/F-2 正是这类缺陷），而这两种形态都不是真实 Key 的
形态。真实长度的 Key 在 ``api_base`` 通道上由 :func:`nlp_parser._sanitize_api_base`
在源头剥掉（它只认 ``sk-``/``rk-`` 前缀本身，不看本体长度）。
"""

from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
import unicodedata
from collections.abc import Callable
from pathlib import Path
from urllib.parse import unquote

from . import paths

__all__ = ["LOG_FILE_ENV", "LOG_LEVEL_ENV", "get_logger", "redact", "setup_logging"]

LOG_LEVEL_ENV = "AI_NETWORK_SUITE_LOG_LEVEL"
LOG_FILE_ENV = "AI_NETWORK_SUITE_LOG_FILE"


#: **格式/控制字符**（"前缀与本体被隔开"的间隔符）：不用枚举，直接按 Unicode
#: **类别** ``Cf`` 取——第九/十轮复核各枚举一次，每次都能找到没列全的码位
#: （U+202E 右到左覆盖、U+2060 词连接符、U+061C 阿拉伯字母标记…）。
#: 这里把 BMP+SMP 里 `Cf` 的**区间**列全，并由
#: ``tests/test_security.py::test_every_unicode_format_char_is_a_gap`` 用
#: ``unicodedata.category`` 逐码位验证（枚举式判据必须能被机器复核）。
_FORMAT_RANGES = (
    (0x00AD, 0x00AD),
    (0x0600, 0x0605),
    (0x061C, 0x061C),
    (0x06DD, 0x06DD),
    (0x070F, 0x070F),
    (0x0890, 0x0891),
    (0x08E2, 0x08E2),
    (0x180E, 0x180E),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x2064),
    (0x2066, 0x206F),
    (0xFEFF, 0xFEFF),
    (0xFFF9, 0xFFFB),
    (0x110BD, 0x110BD),
    (0x110CD, 0x110CD),
    (0x13430, 0x1343F),
    (0x1BCA0, 0x1BCA3),
    (0x1D173, 0x1D17A),
    (0xE0001, 0xE0001),
    (0xE0020, 0xE007F),
)
#: 间隔字符类的正则片段：Unicode 空白（``\s`` 已含 Zs/Zl/Zp）+ C0/C1 控制字符 +
#: 全部 ``Cf`` 区间。
_GAP_CHAR_CLASS = "\\s\\x00-\\x1f\\x7f-\\x9f" + "".join(
    rf"\U{lo:08X}-\U{hi:08X}" if lo != hi else rf"\U{lo:08X}" for lo, hi in _FORMAT_RANGES
)
#: ``sk``/``rk`` 前缀的各种书写形态：全角字母（NFKC 会折成 ASCII，但脱敏是在
#: 原文上做的）与 URL 编码的连字符都要认（第八轮复核 A21–A23）。
_SK_RK_PREFIX = r"(?:[sｓ][kｋ]|[rｒ][kｋ])"
#: **连字符族**分隔符——不再靠人工枚举，而是按 Unicode 类别 **``Pd``（Dash_Punctuation）**
#: 取全（第九轮枚举 11 个、第十轮复核者按类别一扫就找出 16 个漏的：U+058A/05BE/1400/1806/
#: 2E17/2E1A/2E3A/2E3B/2E40/301C/3030/30A0/FE31/FE32/FE58/10EAD），再补几个**形似连字符/减号**
#: 但不在 ``Pd`` 的码位（U+2212 减号、U+02D7 修饰字母减号、U+2043 连字符项目符号、
#: U+2796 重减号、U+2500 制表横线、U+30FC 片假名长音、U+FF5E 全角波浪）。
#: 为什么必须认全：中文输入法/文字处理器的"自动更正"会把 ``-`` 换成别的破折号，
#: 而 ``requests`` 又会把它百分号编码——两头都对不上时 Key 就整段进了 stdout 与日志
#: （第九/十轮都在真实 CLI 上复现过）。完备性由
#: ``test_every_dash_punctuation_char_is_a_separator`` 按类别逐码位验证。
#: 形似连字符/减号/波浪的**符号与标点**码位——**纯机械推导**，不含任何手工项：
#: 类别 ∈ {Sm,So,Sk,Po,Pc} 且名称含 DASH/MINUS/HYPHEN/SWUNG/TILDE/MACRON
#: （第十一轮复核按类别扫 `Pd` 找出 16 个漏项之后，本轮索性把这一类也按规则取全，
#: 免得再来第三轮）。**共 104 个码位**，由
#: ``test_every_dash_like_symbol_is_a_separator`` 用 ``unicodedata`` 现场枚举复验。
#:
#: **不要把手工项加进这张表**（第十二轮复核 R12-1）：U+2500 曾混在这里，而它的名称
#: （BOX DRAWINGS LIGHT HORIZONTAL）**不含**任何关键词、并不满足上面的规则——于是
#: "按注释机械重生成这张表"会**静默**丢掉它的掩码，而反向规则扫描用例照样全绿
#: （因为那份用例校验的正是"规则 ⊆ 实现"，手工项不在它的射程内）。
#: 手工补充一律只放 :data:`_DASH_LOOKALIKES`；本表的"纯规则"不变量由本文件底部的
#: ``assert`` 钉住（含 U+2500 缺席检查）。
_DASH_LIKE_SYMBOL_RANGES = (
    (0x007E, 0x007E),
    (0x00AF, 0x00AF),
    (0x00B1, 0x00B1),
    (0x02D7, 0x02D7),
    (0x02DC, 0x02DC),
    (0x02F7, 0x02F7),
    (0x2027, 0x2027),
    (0x2043, 0x2043),
    (0x2052, 0x2053),
    (0x207B, 0x207B),
    (0x208B, 0x208B),
    (0x21E0, 0x21E3),
    (0x2212, 0x2213),
    (0x2216, 0x2216),
    (0x2238, 0x2238),
    (0x223C, 0x223D),
    (0x2241, 0x2242),
    (0x224B, 0x224B),
    (0x2296, 0x2296),
    (0x229D, 0x229D),
    (0x229F, 0x229F),
    (0x22CD, 0x22CD),
    (0x2368, 0x2368),
    (0x236B, 0x236B),
    (0x236D, 0x236D),
    (0x2371, 0x2372),
    (0x2448, 0x2448),
    (0x2504, 0x250B),
    (0x254C, 0x254F),
    (0x2756, 0x2756),
    (0x2796, 0x2796),
    (0x279F, 0x27A0),
    (0x290C, 0x2910),
    (0x293C, 0x293C),
    (0x296A, 0x296D),
    (0x2972, 0x2974),
    (0x29E4, 0x29E4),
    (0x2A24, 0x2A24),
    (0x2A26, 0x2A26),
    (0x2A29, 0x2A2C),
    (0x2A3A, 0x2A3A),
    (0x2A41, 0x2A41),
    (0x2A5C, 0x2A5D),
    (0x2A6A, 0x2A6C),
    (0x2A73, 0x2A73),
    (0x2AC7, 0x2AC8),
    (0x2AD8, 0x2AD8),
    (0x2AE6, 0x2AE6),
    (0x2AF3, 0x2AF3),
    (0x2B37, 0x2B37),
    (0x2B41, 0x2B41),
    (0x2B47, 0x2B47),
    (0x2B49, 0x2B49),
    (0x2B4B, 0x2B4C),
    (0x2B6A, 0x2B6D),
    (0x2E1B, 0x2E1B),
    (0x2E1E, 0x2E1F),
    (0x2E43, 0x2E43),
    (0xFE49, 0xFE49),
    (0xFE4D, 0xFE4D),
    (0xFF5E, 0xFF5E),
    (0xFFE3, 0xFFE3),
    (0x1D104, 0x1D104),
    (0x1F4A8, 0x1F4A8),
)
_DASH_PUNCTUATION_RANGES = (
    (0x002D, 0x002D),
    (0x058A, 0x058A),
    (0x05BE, 0x05BE),
    (0x1400, 0x1400),
    (0x1806, 0x1806),
    (0x2010, 0x2015),
    (0x2E17, 0x2E17),
    (0x2E1A, 0x2E1A),
    (0x2E3A, 0x2E3B),
    (0x2E40, 0x2E40),
    (0x301C, 0x301C),
    (0x3030, 0x3030),
    (0x30A0, 0x30A0),
    (0xFE31, 0xFE32),
    (0xFE58, 0xFE58),
    (0xFE63, 0xFE63),
    (0xFF0D, 0xFF0D),
    (0x10EAD, 0x10EAD),
)
#: 形似连字符/减号但**不在** ``Pd`` 的码位（逐个列出并注明来源类别）。
#: **手工补充**的"形似分隔符"码位（**规则的射程之外**，因此只能手工维护）。
#: U+30FC 是唯一的"只此一处"项（名称 KATAKANA-HIRAGANA PROLONGED SOUND MARK 不含任何
#: 关键词、类别 `Lm` 也不在规则里），其余 6 项与 :data:`_DASH_LIKE_SYMBOL_RANGES` 重复
#: （放进正则是冗余但**无害**的：重复码位不改变字符类语义）。U+2500 属于手工项，
#: 第十二轮复核 R12-1 之前它被误放进上面那张"纯规则表"。
_DASH_LOOKALIKES = (
    "\u02d7"  # Sk MODIFIER LETTER MINUS SIGN
    "\u2043"  # Po HYPHEN BULLET
    "\u2212"  # Sm MINUS SIGN
    "\u2500"  # So BOX DRAWINGS LIGHT HORIZONTAL（**手工**：名称不含关键词）
    "\u2796"  # So HEAVY MINUS SIGN
    "\u30fc"  # Lm KATAKANA-HIRAGANA PROLONGED SOUND MARK（**手工**：规则完全不覆盖）
    "\uff5e"  # Sm FULLWIDTH TILDE
)
#: 把区间摊平成字符串。**``-``（U+002D）必须排在最前**，否则在正则字符类里
#: 会与后面的码位构成 ``X-Y`` 区间，吞掉成百上千个无关字符（第十轮踩过这个坑）。
_DASH_SEPARATORS = (
    "".join(
        chr(cp)
        for ranges in (_DASH_PUNCTUATION_RANGES, _DASH_LIKE_SYMBOL_RANGES)
        for lo, hi in ranges
        for cp in range(lo, hi + 1)
    )
    + _DASH_LOOKALIKES
)
assert _DASH_SEPARATORS[0] == "-", "连字符族必须让 ASCII 连字符排在最前（字符类区间陷阱）"

#: "规则的射程"——与 ``test_every_dash_like_symbol_is_a_separator`` 里的现场枚举判据
#: **逐字相同**（类别与关键词元组是同一套口径）。
_DASH_RULE_CATEGORIES = frozenset({"Sm", "So", "Sk", "Po", "Pc"})
_DASH_RULE_NAME_KEYWORDS = ("DASH", "MINUS", "HYPHEN", "SWUNG", "TILDE", "MACRON")

#: 允许出现在 :data:`_DASH_LIKE_SYMBOL_RANGES` 里的"非规则派生"码位（**手工例外清单**）。
#: 目前为空——表里出现任何新例外都会让下面的断言在 import 期**大声失败**。
#: 例外之所以要显式登记：第十二轮复核 R12-1 抓到 U+2500 曾静默混在这张"纯规则表"里，
#: 而按注释机械重生成这张表就会**丢掉**它的掩码，且反向规则扫描用例照样全绿。
_DASH_RULE_MANUAL_EXCEPTIONS: tuple[int, ...] = ()


def _dash_rule_codepoints() -> frozenset[int]:
    """按规则现场枚举候选码位。

    存在的意义只有一个：让 :data:`_DASH_LIKE_SYMBOL_RANGES` 的"**纯规则**"不变量
    可被机器检查（第十二轮复核 R12-1）。表里混进手工项时，按注释机械重生成这张表
    会**静默**丢掉那些掩码——而反向规则扫描用例只校验"规则 ⊆ 实现"，抓不到它。

    **版本敏感性**：枚举结果取决于运行时的 ``unicodedata`` 版本（3.10→13.0.0、
    3.12→15.0.0）。因此这里只做**单向**校验（表 ⊆ 规则 ∪ 手工例外），不做相等——
    较新的 Unicode 若新增了带关键词的码位，本模块照常导入，而"表落后了"由仓库用例
    ``test_every_dash_like_symbol_is_a_separator``（规则 ⊆ 实现）在 CI 上红出来。
    另外这里守"表不能比规则**少**"，防止表被误删成空表仍全绿。
    """
    found: set[int] = set()
    for cp in range(0x110000):
        char = chr(cp)
        if unicodedata.category(char) not in _DASH_RULE_CATEGORIES:
            continue
        if any(k in unicodedata.name(char, "") for k in _DASH_RULE_NAME_KEYWORDS):
            found.add(cp)
    return frozenset(found)


_dash_rule_expected = _dash_rule_codepoints()
_dash_rule_table = frozenset(cp for lo, hi in _DASH_LIKE_SYMBOL_RANGES for cp in range(lo, hi + 1))
#: 表里任何"不是规则派生、也不在手工例外清单里"的码位 = R12-1 那种静默地雷。
_dash_rule_strays = _dash_rule_table - _dash_rule_expected - set(_DASH_RULE_MANUAL_EXCEPTIONS)
assert not _dash_rule_strays, (
    "符号表只能装规则派生的码位（第十二轮复核 R12-1）："
    f"多出 {[hex(cp) for cp in sorted(_dash_rule_strays)]}。"
    "手工项请放进 _DASH_LOOKALIKES，或显式登记进 _DASH_RULE_MANUAL_EXCEPTIONS"
)
assert len(_dash_rule_table) >= 100, (
    f"符号表只剩 {len(_dash_rule_table)} 个码位（规则派生的应有约 104 个）——"
    "表被误删或被按旧规则重生成，必须在 import 期红出来"
)
assert 0x2500 not in _dash_rule_table, "U+2500 是手工项（名称不含任何关键词），不属于规则表"
assert chr(0x2500) in _DASH_SEPARATORS, "U+2500 必须仍作为分隔符生效（只能在 _DASH_LOOKALIKES 里）"
assert chr(0x30FC) in _DASH_SEPARATORS, "U+30FC 只能靠手工表兜住，不许被重生成丢掉"
#: **下划线族**分隔符（与连字符族分开：它决定粘连形态走"标识符"还是"密钥"分支）。
_UNDERSCORE_SEPARATORS = "_\uff3f"
#: 分隔符的 **UTF-8 百分号编码**形态：`requests` 会把 URL 里的非 ASCII 分隔符编码
#: （`—` → `%E2%80%94`），而它在异常回显里出现时，纯字符类一个都认不出——
#: 第十一轮 R11-2(b) 实测：`api_base=https://h/v1sk%E2%80%940123456789abcdef` 的完整 Key
#: 进了 stdout 与日志。这里对每个分隔符机械地补上它的百分号编码（大小写由 IGNORECASE 兜住）。
_SEPARATOR_ENCODINGS = tuple(
    dict.fromkeys(
        "".join(f"%{byte:02X}" for byte in char.encode("utf-8"))
        for char in _DASH_SEPARATORS + _UNDERSCORE_SEPARATORS
    )
)
_ENCODED_SEPARATOR_ALTERNATIVES = "|".join(re.escape(enc) for enc in _SEPARATOR_ENCODINGS)
_SK_RK_SEP = (
    rf"(?:[{_DASH_SEPARATORS}{_UNDERSCORE_SEPARATORS}]"
    rf"|{_ENCODED_SEPARATOR_ALTERNATIVES}|%2[dD]|%5[fF])"
)
#: 分段切分用：与分隔符族同源（**不含** URL 编码形态——那是"整体"匹配用的）。
_SEGMENT_SPLIT_RE = re.compile(
    rf"[{_DASH_SEPARATORS}{_UNDERSCORE_SEPARATORS}]|{_ENCODED_SEPARATOR_ALTERNATIVES}"
)
#: 密钥**本体**的字符类片段（正则内用）：连字符族 + 字母数字 + 下划线族。
#: 为什么本体里也要认分隔符族：``xsk—live—0123456789abcdef`` 里破折号出现在**本体内部**，
#: 若本体类不认它，匹配会在第一个破折号处截断，本体只剩 ``live``（太短）→ 整串漏掩
#: （第十轮复核 MISS 实测）。连字符族**必须写在整个类的最前面**，否则 ``_-‐`` 会被
#: 解析成 U+005F–U+2010 的**区间**（会吞掉几千个无关字符）。
_BODY_CHAR_CLASS = _DASH_SEPARATORS + r"A-Za-z0-9_" + "\uff3f"

#: 第八轮复核（probe_redact）给出的**误伤**清单成了判据的来源：
#: ``SK-DISTRIBUTION-ACCESS-SWITCH-01``、``sk-core-sw1``、``sk-switch1`` 这些
#: **主机名形态**不能被掩（本项目生成的配置里到处都是这种名字，被掩就会让界面显示
#: 的配置与导出的 ``.txt`` 不一致），而 ``/v1sk-live-0123456789abcdef``、
#: ``xsk-abc123`` 这些**粘连的密钥**必须掩。
#:
#: 判据拆成三条互不重叠的规则（第八轮 F-1/F-2、第九轮 Q-1/Q-2 之后）：
#:
#: 1. **小写前缀 + 厂商二级前缀**（``sk-proj-…``/``sk_live_…``/``sk-ant-api03-…``）
#:    → 掩（见 :data:`_VENDOR_SUBPREFIX_RE`；大写 ``SK-`` 设备名不受影响）。
#: 2. **前缀独立出现**（前面是串首/空白/标点）→ 除"设备名形态"外一律掩：
#:    多段设备名（``SK-Core-Switch``/``SK-Distribution-Access-Switch-01``）与单段设备名
#:    （``SK-SW100``/``sk-switch1``）都放过；其余一律掩——``sk-abc``、
#:    ``Sk-abcdefghij``、``SK-ABCDEF123456``、``sk-live-abcdef0123456789`` 都算。
#:    （第九轮 Q-6：早先这里只写"除**多段**设备名外一律掩"，与实现不符。）
#: 3. **前缀粘在字母/数字后**（``v1sk-live-…``、``xsk-abc123``）→ 只在**连字符族/``%2D``**
#:    分隔**且（本体含数字 或 像密钥）**时才掩。下划线分隔的粘连
#:    （``task_runner``/``risk_assessment``）以及**纯字母**的粘连本体
#:    （``network-attached``/``work-in-progress``）一律放过——后者与 ``xsk-abcdefghijkl``
#:    这种短密钥同形，**不可区分**，取舍见 :func:`redact` 的能力边界说明。
_HOSTNAME_MAX_SEGMENT = 32
#: 主机名分段的形态：字母（可带尾随数字，如 ``SW1``）或纯数字（如 ``01``）。
_HOSTNAME_SEGMENT_RE = re.compile(r"^(?:[A-Za-z]+\d*|\d+)\Z")
#: **像密钥本体**的分段：字母 + **≥6 位数字尾**（``abcdef0123456789``、``abcdefg1234567``）。
#: 为什么是 6：设备名里的编号通常是 1–4 位（``SW1``/``SW01``/``Floor1201``/``GW-2024``）；
#: 6 位以上的数字尾在设备名里几乎不出现，而在密钥本体里很常见（时间戳/随机数）。
#: 这一条把 ``sk-live-abcdef0123456789`` 这类**分段看起来像词**的密钥拉回掩码侧，
#: 同时不误伤 ``SK-SW100``/``SK-Floor1201``（数字尾 3–4 位）。
_KEY_LIKE_SEGMENT_RE = re.compile(r"^[A-Za-z]+\d{6,}\Z")
#: **单段**设备名：``Switch1``/``SW01``/``SW100``/``Floor1201`` 这种"短词 + 1–4 位编号"。
#: 单段不设约束的话，``SK-ABCDEF123456``（6 位数字尾）、``SK-DEADBEEF1234``（8 个字母）
#: 这类十六进制令牌会被当成设备名放过。
_HOSTNAME_SINGLE_SEGMENT_RE = re.compile(r"^[A-Za-z]{1,6}\d{1,4}\Z")
#: 真实厂商 Key 的**二级前缀**（``sk-proj-…``、``sk_live_…``、``sk-ant-api03-…``）。
#: 只在**前缀本身是小写**时生效：``SK-``/``RK-`` 是本项目设备名的书写习惯
#: （``SK-Core-SW1``、``SK-TEST-01``），而真实厂商 Key 一律小写——这样
#: ``SK-PROJ-01`` 这类设备名不会被打中，``sk-proj-…`` 一定被掩。
_VENDOR_SUBPREFIX_RE = re.compile(r"^(?:live|test|proj|svcacct|admin|ant(?:-api\d+)?|or-v1)[-_]")


def _is_key_like_segment(segment: str) -> bool:
    """分段是否更像**密钥本体**（字母 + ≥6 位数字尾）。"""
    return bool(_KEY_LIKE_SEGMENT_RE.match(segment))


def _separator_is_dash(prefix_and_sep: str) -> bool:
    """``sk``/``rk`` 后面的分隔符是否属于**连字符族**（含 URL 编码的 ``%2D``）。

    ``_SK_RK_PREFIX`` 恰好是两个字符，因此分隔符是 ``prefix_and_sep[2:]``。
    下划线族走"标识符"分支（``task_runner``/``risk_assessment``），连字符族走
    "粘贴事故"分支（``xsk-live-…``），两者判据不同，必须分开。
    """
    separator = prefix_and_sep[2:]
    if separator in _DASH_SEPARATORS:
        return True
    # 百分号编码形态（`%2D` → `-`、`%E2%80%94` → `—`）：解码后再判族。
    # 第十一轮 R11-2(b)：不认编码形态时 `xsk%E2%80%94abc123` 会被当成"下划线族"，
    # 于是走"标识符"分支放过整串。
    return unquote(separator) in _DASH_SEPARATORS


def _prefix_is_lowercase(prefix_and_sep: str) -> bool:
    """``sk``/``rk`` 两个字母是否都是小写（``ｓｋ`` 等全角小写也算）。"""
    letters = [ch for ch in prefix_and_sep if ch.isalpha()]
    return len(letters) >= 2 and all(ch.islower() for ch in letters[:2])


def _prefix_is_uppercase(prefix_and_sep: str) -> bool:
    """``SK``/``RK`` 两个字母是否都是大写（全角大写 ``ＳＫ`` 也算）。

    与 :func:`_prefix_is_lowercase` 配对使用：**大写**前缀是本项目设备名的书写习惯
    （``SK-CORE-SW1``），而真实厂商 Key 一律**小写**前缀（``sk-``/``rk-``）。
    混排（``Sk``/``sK``）两侧都不算——它们既不是设备名习惯也不是厂商写法，按"像不像
    密钥"处理（第十轮复核的 ``Sk-abcdefghij`` 就落在这条上，仍被掩）。
    """
    letters = [ch for ch in prefix_and_sep if ch.isalpha()]
    return len(letters) >= 2 and all(ch.isupper() for ch in letters[:2])


def _is_hostname_shaped(body: str) -> bool:
    """本体是否像"设备名/主机名"（``Core-Switch``、``DISTRIBUTION-ACCESS-SWITCH-01``）。

    判据（第九轮复核后收敛，四条都要过）：

    * 至少一段；
    * **没有**任何一段"像密钥本体"（:func:`_is_key_like_segment`：字母 + ≥6 位数字尾）；
    * 每段都是"字母（可带尾随数字）"或纯数字，且长度 ≤ :data:`_HOSTNAME_MAX_SEGMENT`；
    * **单段**额外要求"短词 + 1–4 位编号"（:data:`_HOSTNAME_SINGLE_SEGMENT_RE`）
      ——``SW100`` 是设备名，``ABCDEF123456``/``DEADBEEF1234`` 是十六进制令牌。

    三次修订的原因（每一版都被独立复核打回，记下来避免再犯）：

    1. 第八轮：原判据是"本体总长 ≥24 即掩"，于是 ``SK-Distribution-Access-Switch-01``
       （本体 29、最长分段 12）被整段掩成 ``***`` → 界面显示与导出 ``.txt`` 不一致；
    2. 第八轮修复版要求**多段必须含数字**，于是 ``SK-Core-Switch``、``SK-ACCESS-SWITCH``
       这类**不带编号**的合法设备名仍被误掩（第九轮复核实测 5 例）；
    3. 第九轮：分段上限放宽到 32（覆盖 ``INTERNATIONALIZATION`` 等真实词汇，仍挡住
       ``sk-ant-api03-<95 位>`` 这种长本体），改用"数字尾 ≥6 位"识别密钥本体
       ——``sk-live-abcdef0123456789`` 因此回到掩码侧。
    """
    segments = [seg for seg in _SEGMENT_SPLIT_RE.split(body) if seg]
    if not segments:
        return False
    if any(_is_key_like_segment(seg) for seg in segments):
        return False
    if any(
        len(seg) > _HOSTNAME_MAX_SEGMENT or not _HOSTNAME_SEGMENT_RE.match(seg) for seg in segments
    ):
        return False
    if len(segments) == 1:
        return bool(_HOSTNAME_SINGLE_SEGMENT_RE.match(body))
    return True


def _is_secret_shaped(body: str) -> bool:
    """本体是否像密钥。

    两条判据：

    1. 某分段"**含数字**且 ≥8 字符"（``0123456789abcdef``、``abc12345``）；
    2. 某分段 ≥13 字符，且既**不是全小写字母**、也**不是 Title 式单词**
       （``ABCDEFGHIJKLMNOP``/``AbCdEfGhIjKlMnOp`` 命中；``administration`` 与
       ``Administration`` 不命中）。

    第 2 条的排除项与 :data:`_MASK_TAIL_RE` 的全大写规则同源：真密钥不会是一长串
    普通英文单词——那个形态与复合词不可区分（第八轮 F-2 的 ``network-administration``、
    第九轮 F-2 残留的 ``risk- Administration`` 都是反例；后者还曾被误吃掉一个空格）。
    全大写或大小写混排的长串仍按密钥处理。
    """
    for segment in _SEGMENT_SPLIT_RE.split(body):
        if len(segment) >= 8 and any(ch.isdigit() for ch in segment):
            return True
        if len(segment) >= 13 and not (
            segment.isalpha() and (segment.islower() or segment.istitle())
        ):
            return True
    return False


#: 粘连形态下"含数字即掩"所需的最短本体长度：``xsk-abc123``（6）要掩，
#: 而 ``benchmark-v2``/``network-2fa`` 这类"复合词 + 短编号"的分段只有 2-5 字符。
_GLUED_DIGIT_MIN_LEN = 6


def _looks_like_prefixed_secret(match: re.Match[str]) -> bool:
    """``(sk|rk)<sep><body>`` 是否该被掩码（判据见上面的三条规则）。"""
    prefix_and_sep, body = match.group(1), match.group(2)
    glued = match.start() > 0 and (
        match.string[match.start() - 1].isalnum() or match.string[match.start() - 1] == "_"
    )
    if not glued:
        # 独立出现（token 边界）：
        #  ① 小写前缀 + 厂商二级前缀（`sk-proj-…`/`sk_live_…`/`sk-ant-api03-…`）→ 一律掩。
        #     真实厂商 Key 都是小写；`SK-PROJ-01` 这类**大写**设备名不受影响。
        #  ② 大写前缀 + **纯字母**本体（`SK-DISTRIBUTION`/`SK-AAAAAAAAAAAAAAAAAAAAAAAAA`）
        #     → 设备名，放过。这是本项目的命名习惯（`SK-` 是设备名前缀），而真实厂商 Key
        #     一律小写前缀；第十轮复核的误掩清单正是这一类（单段、纯字母、无编号）。
        #  ③ 其余：设备名形态放过（`SK-Core-Switch`/`SK-Distribution-Access-Switch-01`），
        #     不是设备名的一律掩（`sk-abc`/`Sk-abcdefghij`/`SK-ABCDEF123456`/
        #     `sk-live-0123456789abcdef`/`sk-live-abcdef0123456789`）。
        if _prefix_is_lowercase(prefix_and_sep) and _VENDOR_SUBPREFIX_RE.match(body):
            return True
        if _prefix_is_uppercase(prefix_and_sep) and body.isalpha():
            return False
        return not _is_hostname_shaped(body)
    is_hyphen = _separator_is_dash(prefix_and_sep)
    if not is_hyphen:
        # 下划线分隔的粘连多半是标识符（`task_runner`/`risk_assessment`/`ai_network_suite`）；
        # 但 `v1sk_live_0123456789abcdef` 这类**像密钥**的仍要掩。
        return _is_secret_shaped(body)
    # 连字符分隔：``xsk-abc123``（含数字）掩；纯字母的 `network-attached`
    # 与短密钥同形，选择放过（见 :func:`redact` 的能力边界）。
    return _is_secret_shaped(body) or (
        len(body) >= _GLUED_DIGIT_MIN_LEN and any(ch.isdigit() for ch in body)
    )


_PREFIX_PATTERNS = (
    # OpenAI / Anthropic 风格：sk-、sk_live_、rk-（含全角前缀与 %2D 分隔）
    (
        re.compile(
            rf"({_SK_RK_PREFIX}{_SK_RK_SEP})"
            rf"((?:[{_BODY_CHAR_CLASS}]|{_ENCODED_SEPARATOR_ALTERNATIVES}){{3,}})",
            re.IGNORECASE,
        ),
        _looks_like_prefixed_secret,
    ),
    # 其余形态：前缀本身即强信号，无附加约束（同样不加 \b：粘连时也必须掩）
    (re.compile(r"xox[abposr]-[A-Za-z0-9\-]{3,}", re.IGNORECASE), None),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{3,}", re.IGNORECASE), None),
    # Google API Key（大小写敏感：AIza + 33 字符）
    (re.compile(r"AIza[A-Za-z0-9_\-]{3,}"), None),
    # AWS Access Key ID
    (re.compile(r"AKIA[0-9A-Z]{4,}"), None),
    # GitLab personal access token
    (re.compile(r"glpat-[A-Za-z0-9_\-]{3,}", re.IGNORECASE), None),
    # HuggingFace / npm / PyPI 令牌
    (re.compile(r"hf_[A-Za-z0-9]{3,}", re.IGNORECASE), None),
    (re.compile(r"npm_[A-Za-z0-9]{3,}", re.IGNORECASE), None),
    (re.compile(r"pypi-[A-Za-z0-9_\-]{3,}", re.IGNORECASE), None),
)

#: ``Authorization: Bearer <token>``。
#: token 的字符集要**排除**引号/逗号/右括号等结构字符：早期版本用 ``\S{3,}``
#: 会把结尾的 ``'}`` 一起吃掉，导致结构化日志被破坏（对抗式复核 A15）。
_TOKEN_CHARS = r"[^\s\"',;)\]}]{3,}"
#: 第八轮复核 A20：``Authorization: Bearersk-abc123``（冒号后粘连、没有空格）也要掩，
#: 因此把 ``\s+`` 放宽成 ``\s*``。
_BEARER_RE = re.compile(r"(Bearer\s*)" + _TOKEN_CHARS, re.IGNORECASE)

#: ``Authorization: Basic <base64>``（HTTP 基本认证同样是凭据）
_BASIC_RE = re.compile(r"(Basic\s+)" + _TOKEN_CHARS, re.IGNORECASE)

#: ``api_key=xxx`` / ``"api_key": "xxx"`` / ``os.environ["api_key"] = "xxx"`` 等赋值形态。
#: 键名与 ``=``/``:`` 之间允许夹引号、方括号、空格以及控制字符
#: （``token\x00=abcdef`` 这种形态原实现会漏掉）；长度阈值降到 2，覆盖短测试 Key。
#: ``%3D`` 是 ``=`` 的 URL 编码形态（``api_key%3Dsk-…``，第三轮复核 A1 实测漏网）。
_ASSIGN_RE = re.compile(
    r"((?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token|secret|client[_-]?secret"
    r"|password|passwd|accountkey|bearer|token|key)"
    r"[\"'\]]*[^\w]{0,3}(?:[=:]|%3[dD])\s*[\"']?)"
    r"(" + _TOKEN_CHARS.replace("{3,}", "{2,}") + r")",
    re.IGNORECASE,
)

#: 前缀与密钥本体之间被空白/控制字符隔开的形态（``sk-\nABCDEF123456``、
#: ``sk- ABCDEF123456``）。紧邻的形态由 :data:`_PREFIX_PATTERNS` 覆盖，这里补
#: "被拆开"的情况——粘贴密钥时混进换行/空格很常见，而原正则要求前缀后**紧跟**
#: 3 个以上 token 字符，于是整段原样泄漏（第三轮复核 A1 实测）。
#: 第七轮验收同样去掉了 ``\b``（粘连形态也要掩）；第八轮复核又补了两类分隔符：
#: **控制字符**（``sk-\x00123…``）与 URL 编码的连字符（``sk%2Dlive%2D…``）；
#: 第九轮复核再补 **零宽/格式字符**（``sk-\u200b0123…``、ZWSP/ZWNJ/ZWJ/LRM/BOM/
#: U+180E/U+00AD）——它们夹在分隔符与本体之间时，原字符类一个都不认。
#: 同时加了"本体必须像密钥"的谓词——否则 ``risk- assessment``（``sk-`` 藏在
#: ``risk-`` 里）会被误掩成 ``ri*** failed``（第八轮误伤清单 B19/B20）。
_SEPARATED_SECRET_RE = re.compile(
    rf"({_SK_RK_PREFIX}{_SK_RK_SEP})[{_GAP_CHAR_CLASS}]+"
    rf"([A-Za-z0-9_\-]{{6,}})",
    re.IGNORECASE,
)

#: 掩码**后面**还跟着一段"像密钥继续写下去"的内容
#: （``Bearer *** SUPERSECRETKEYMATERIAL9876``）。token 字符集必须排除空白，
#: 否则 ``Bearer <token>"}`` 会把结构化日志的收尾一起吃掉，所以密钥里一旦有空格，
#: 掩码就只覆盖到空格为止。这里补一条**启发式**兜底。
#:
#: 判据（第五轮复核 B3 修正过一版）：尾巴必须**看起来像密钥的延续**——
#: 含数字、或含小写字母、或全大写且长度 ≥16。原先只认"含数字"，于是
#: ``Bearer sk-AAAA SUPERSECRETKEYMATERIALXYZ``（纯大写、无数字）整段泄漏；
#: 而放宽之后普通英文单词（``response``：无数字、小写）仍然不会被误伤——
#: 注意"含小写字母"这一条不能单独用，否则 ``response`` 会被吃掉，
#: 因此它与长度一起判断：**含数字 或（全大写 且 ≥16）**。
_MASK_TAIL_RE = re.compile(r"(\*\*\*)(\s+)([A-Za-z0-9_\-]{8,})")


def _looks_like_secret_tail(match: re.Match[str]) -> str:
    """判定 ``*** <tail>`` 里的尾巴是否像密钥延续；像则一并掩掉。

    刻意排除"日期/时间"形态（``2026-09-16T12:09:52``）：它含数字、看起来像密钥，
    但把前半段掩掉会得到 ``***:09:52`` 这种**被改坏**的时间戳——掩码宁可漏一点，
    也不该把可读信息切成碎片（第五轮复核 S1）。
    """
    tail = match.group(3)
    if re.match(r"\d{4}-\d{2}-\d{2}", tail):
        return match.group(0)
    masked = f"{match.group(1)}{match.group(2)}***"
    if len(tail) >= 12 and any(ch.isdigit() for ch in tail):
        return masked
    if tail.isupper() and len(tail) >= 16:
        return masked
    if len(tail) >= 20:
        return masked
    return match.group(0)


def _mask_separated_secret(match: re.Match[str]) -> str:
    """``sk- <换行/NUL> <本体>`` 形态：只有本体像密钥时才掩（否则误伤 ``risk- x``）。"""
    if _is_secret_shaped(match.group(2)):
        return f"{match.group(1)}***"
    return match.group(0)


_configured = False


def _sub_with_predicate(
    pattern: re.Pattern[str],
    text: str,
    predicate: Callable[[re.Match[str]], bool],
) -> str:
    """按 ``predicate`` 决定是否把匹配替换成 ``***``（不像密钥时保持原样）。

    抽成具名函数而不是内联 lambda：mypy 无法推断带默认参数的 lambda 类型
    （``Cannot infer type of lambda``），而且具名函数在这里更好读。
    """

    def _replace(match: re.Match[str]) -> str:
        return "***" if predicate(match) else match.group(0)

    return pattern.sub(_replace, text)


def redact(text: str) -> str:
    """把文本中的密钥形态替换为掩码。

    覆盖：厂商前缀令牌（``sk-``/``xoxb-``/``ghp_``/``AIza``/``AKIA``/``glpat-``/
    ``hf_``/``npm_``/``pypi-``）、``Bearer``/``Basic`` 认证头、以及 ``api_key``
    类赋值（含 ``os.environ["api_key"] = …``、``"key": "…"``、``AccountKey=…``）。
    宁可多掩码（把可疑串变成 ``***``），也不放真密钥进日志/界面。

    **但掩码不能改坏正常内容**（第五轮复核 B2）：`redact()` 会被用在"展示生成的
    IOS 配置"的出口上，而配置里合法地存在 ``hostname SK-Distribution-Access-Switch-01``
    这类名字——它曾被前缀规则误掩成 ``hostname ***``，导致界面显示的配置与导出的
    ``.txt`` 不一致。因此带前缀的规则按"本体形态 + 是否粘连"分流
    （见 :func:`_looks_like_prefixed_secret` 与 :func:`_is_hostname_shaped`），
    并有 ``test_realistic_device_names_with_sk_prefix_are_not_masked`` 把这条约束钉住。

    **能力边界（如实说明，第七轮验收 B-4 / 第八轮 S-1）**：本函数只认**已知形态**——
    厂商前缀令牌、``Bearer``/``Basic`` 头、``键名=值`` 赋值。**没有任何前缀、
    也没有键名的裸 token 不保证被掩掉**；它针对的是"应用自己把 Key 打印出来"，
    而不是"从任意文本里识别高熵字符串"。因此对外声明只能说
    "已知形态的密钥不会进日志"，不能说"永不出现在日志里"。

    两条更细的边界（取舍，不是遗漏）：

    1. 前缀**紧贴在字母/数字后面**、以连字符分隔、且本体**不含数字**时
       （``xsk-abcdefghijkl``），与英文复合词（``network-attached``、
       ``work-in-progress``）在字符层面**不可区分**——掩前者必然误伤后者。
       此处选择"不掩"。
    2. 下划线分隔的粘连形态（``task_runner``、``risk_assessment``）同理放过。

    这两条由 ``test_short_glued_forms_are_a_documented_boundary`` 钉住。
    真正长度的 Key（``xsk-abc123`` 含数字、``v1sk-live-0123…`` 像密钥）仍会被掩；
    而 ``api_base`` 这条路线上还有更粗的一层兜底：
    :func:`nlp_parser._sanitize_api_base` 只认 ``sk-``/``rk-`` 前缀本身、不看本体长度。

    另外它只保证**它被调用的出口**（本模块安装的 handler、CLI 打印、GUI 输出区）
    已脱敏；若调用方自己先用 ``logging.basicConfig`` 装了别的 handler，那个 handler
    不受本模块控制——因此正确做法是让本模块负责日志初始化。
    """
    if not text:
        return text
    out = text
    for pattern, predicate in _PREFIX_PATTERNS:
        if predicate is None:
            out = pattern.sub("***", out)
        else:
            out = _sub_with_predicate(pattern, out, predicate)
    out = _SEPARATED_SECRET_RE.sub(_mask_separated_secret, out)
    out = _BEARER_RE.sub(r"\1***", out)
    out = _BASIC_RE.sub(r"\1***", out)
    out = _ASSIGN_RE.sub(r"\1***", out)
    # 最后处理"掩码没覆盖到的尾巴"（见 _MASK_TAIL_RE 的说明）
    return _MASK_TAIL_RE.sub(_looks_like_secret_tail, out)


class _RedactingFormatter(logging.Formatter):
    """在格式化出口统一做密钥脱敏。"""

    def format(self, record: logging.LogRecord) -> str:
        return redact(super().format(record))


def _default_log_file() -> Path:
    """默认日志文件位置：应用数据目录（与 config.json 同级）。"""
    return paths.app_dir() / "ai-network-suite.log"


def setup_logging(level: str | None = None, log_file: str | Path | None = None) -> Path | None:
    """初始化根日志（幂等）。

    Args:
        level: 日志级别名（DEBUG/INFO/...）；缺省读环境变量，再缺省 INFO。
        log_file: 日志文件路径；缺省读环境变量；打包运行（无控制台）时
            自动落到应用目录，便于事后排查。

    Returns:
        实际写入的文件路径；**确实**无法写文件时返回 ``None``（此时日志只进 stderr）。

    Raises:
        ValueError: 已初始化之后又传入一个**不同**的显式 ``log_file``。
            第三轮复核 A9：原实现直接返回第一次的路径、既不切换也不告警，
            调用方以为自己指定的文件在写，实际那个文件根本没被创建。切换
            handler 会牵动全局状态，因此这里选择**显式拒绝**而不是静默成功。
    """
    global _configured
    root = logging.getLogger()
    if _configured:
        current = getattr(root, "_ans_log_file", None)
        if log_file is not None:
            requested = Path(str(log_file)).expanduser()
            if current is None or requested != Path(current):
                raise ValueError(
                    f"日志已初始化为 {current}，无法再切换到 {requested}。"
                    "请在程序启动时一次性指定 log_file（或在初始化前设置 "
                    f"环境变量 {LOG_FILE_ENV}）。"
                )
        return current

    resolved_level = (level or os.environ.get(LOG_LEVEL_ENV) or "INFO").upper()
    root.setLevel(getattr(logging, resolved_level, logging.INFO))

    formatter = _RedactingFormatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    # 第三方库日志压到 WARNING：requests/urllib3 在 DEBUG 下会打印完整请求头（含 Authorization）
    for noisy in ("urllib3", "requests", "charset_normalizer"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    explicit = str(log_file).strip() if log_file else (os.environ.get(LOG_FILE_ENV) or "").strip()
    # 候选路径按优先级排列，逐个尝试；最后一个候选是"临时目录"，
    # 因为打包后（--windowed）stderr 是 None，回退到 stderr 等于**彻底丢日志**
    # （对抗式复核 A11：Program Files 这类只读目录下完全无法诊断）。
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    if paths.is_frozen():
        candidates.append(_default_log_file())
        candidates.append(Path(tempfile.gettempdir()) / "ai-network-suite.log")

    handler: logging.Handler | None = None
    target: Path | None = None
    for candidate in candidates:
        try:
            candidate.parent.mkdir(parents=True, exist_ok=True)
            handler = logging.FileHandler(candidate, encoding="utf-8")
        except OSError:
            continue
        target = candidate
        break
    if handler is None:
        handler = logging.StreamHandler(sys.stderr)
        if candidates and sys.stderr is not None:
            # 有期望的日志路径但全部写不进去：必须让用户知道
            # （windowed 冻结进程中 stderr 为 None，此时无处可打印）
            print(
                f"[警告] 无法写入日志文件（已尝试 {len(candidates)} 个位置），本次运行不保留日志。",
                file=sys.stderr,
            )

    handler.setFormatter(formatter)
    root.addHandler(handler)

    _configured = True
    root._ans_log_file = target  # type: ignore[attr-defined]
    logging.getLogger(__name__).debug("日志已初始化：level=%s file=%s", resolved_level, target)
    return target


def get_logger(name: str) -> logging.Logger:
    """获取子日志器（并确保日志系统已初始化）。"""
    setup_logging()
    return logging.getLogger(name)
