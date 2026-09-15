"""安全的 XML 解析入口（REQ-D-11）。

问题背景（评估缺陷 F-18）
------------------------
重构前直接使用 ``xml.etree.ElementTree`` 解析**用户提供的** ``.pkt``/``.xml``：

* ``ET.fromstring`` 会展开内部实体定义，因此一个精心构造的 XML 可以造成
  "billion laughs" 式实体膨胀，瞬间耗尽内存（DoS）；
* 外部实体（XXE）还可能被用来读取本地文件。

处理方式
--------
统一改用 `defusedxml <https://pypi.org/project/defusedxml/>`_：它是标准库
``xml.etree.ElementTree`` 的**直接替代**（返回同样的 ``Element`` 对象），
只是禁用了实体展开与外部实体，因此调用方无需改动其余逻辑。

本模块是全项目**唯一**的 XML 解析入口，避免以后再出现"某处忘了加固"。
注意：**序列化**仍用标准库 ``ET.tostring``（不受此问题影响）。
"""

from __future__ import annotations

from xml.etree.ElementTree import Element

from defusedxml.ElementTree import fromstring as _safe_fromstring
from defusedxml.ElementTree import parse as _safe_parse

__all__ = ["fromstring", "parse"]


def fromstring(text: str) -> Element:
    """安全地把 XML 文本解析为根元素。

    Raises:
        defusedxml.ElementTree.ParseError: XML 格式错误。
        defusedxml.common.DefusedXmlException: 检测到实体/外部实体等危险构造。
    """
    return _safe_fromstring(text)


def parse(path: str):
    """安全地解析 XML 文件，返回 ``ElementTree``。"""
    return _safe_parse(path)
