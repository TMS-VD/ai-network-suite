"""AI 交互层：自然语言 <-> 结构化数据（整合版，双能力）。

能力 1（读拓扑 -> 配置）：.pkt 拓扑摘要 + 自然语言 -> 每台设备配置命令。
能力 2（自然语言 -> 拓扑）：自然语言 -> 拓扑规格 JSON（供 topology_builder
生成带配置的 .pkt）。

API 配置来源（优先级从高到低）：
  config_file（GUI 自提供 API 的 config.json）
  > 环境变量 DEEPSEEK_API_BASE / DEEPSEEK_API_KEY / DEEPSEEK_MODEL
  > 项目根目录 .env（python-dotenv 加载）
  > 内置默认值（base=https://api.deepseek.com/v1, model=deepseek-chat）
"""

from __future__ import annotations

import json
import os
import random
import re
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any

import requests
from dotenv import load_dotenv

from . import api_providers, capabilities, logging_setup, paths, roles, spec_contract
from .models import validate_topology

_log = logging_setup.get_logger(__name__)

DEFAULT_API_BASE = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_SUBNET = "192.168.1.0/24"

# 拓扑驱动的逐设备配置生成提示词（设计调整后的主流程）
TOPO_SYSTEM_PROMPT = """你是一名资深网络工程师与配置专家。下面会给出一份 Cisco Packet Tracer 拓扑摘要（设备、端口、IP、连接关系），以及用户的配置需求。

你的任务：基于该拓扑，为每台网络设备生成完整、可直接粘贴进 Cisco Packet Tracer 设备的 Cisco IOS 配置命令，并输出严格的 JSON：

{"devices": [{"name": "<设备名>", "type": "switch|router|pc|server", "config": ["<命令1>", "<命令2>", ...]}]}

规则：
1. 只输出 JSON，禁止任何解释、注释、前言或 Markdown 代码围栏。
2. 设备名必须与拓扑摘要中的设备名完全一致；只为拓扑中真实存在的设备生成配置。
3. 主机（PC/Server）不需要 IOS 配置：config 给空数组 []。
4. config 中每条命令是完整的一行 Cisco IOS 命令（完整拼写，不用简写变体），层级用缩进体现。
5. 每台设备的 config 必须以 "enable" 开始、以 "end" 结束；模式切换使用 "exit"。
6. 严格遵循用户需求：VLAN 编号、IP 网段、路由协议（OSPF/RIP/静态路由）、DHCP 等，缺什么补什么。
7. 端口名必须使用拓扑摘要中的端口名（如 FastEthernet0/1）；已在拓扑中配置的 IP 必须沿用；未配置的按用户需求规划，用户未指定网段时默认 192.168.1.0/24 并给出每台设备的地址规划。
8. 交换机划分 VLAN 时：创建 vlan 块，并把对应接入端口划入 VLAN；涉及跨 VLAN 互通时按拓扑实际设备给出合理方案。
9. 输出必须完整、可执行，覆盖用户的全部需求，不追问。
10. 主机（PC）必须获得可用的 IP 地址方案，否则仿真无法互通：若拓扑中有路由器/三层设备，请为其配置 DHCP 服务（ip dhcp pool LAN / network <网段> / default-router <网关> / dns-server 8.8.8.8 / exit），并在每台 PC 的 config 里给出说明注释（如 ! PC1: 通过 DHCP 获取 192.168.1.x，网关 192.168.1.1）。
11. 若设备扮演防火墙角色（设备名含 FW/Firewall/Firewall 或用户需求提到"防火墙"），必须配置 NAT（interface 上 ip nat inside / ip nat outside + access-list + ip nat inside source list ... overload）+ 默认路由 + **回程静态路由指向各内网网段（经核心交换机网关，如 ip route 192.168.10.0 255.255.255.0 192.168.100.1）**；若拓扑含多台交换机且需求涉及多个 VLAN/网段，核心交换机需配置 SVI（interface vlan N / ip address）做 VLAN 间路由，接入交换机到核心的端口用 switchport mode trunk。
12. **三层交换机（型号含 3560 / MultiLayerSwitch 等）绝不能跳过配置**：必须输出 ip routing；为每个 VLAN 配置 interface vlan N / ip address 作为网关；与服务器/路由器相连的接口正确放行；这是全网互通的枢纽，缺它所有 VLAN 都会成为孤岛。
13. **若拓扑中有 Server**：给 Server 输出配置注释（建议静态 IP，如 192.168.10.254/24，并提示用户在 CPT 中双击 Server → Services → DHCP/DNS 配置地址池）；同时在核心/三层设备的每个 VLAN SVI 上配置 ip helper-address <Server IP>，使 PC 的 DHCP 请求能到达服务器。
14. **接入交换机双上行到核心时**：两条上联链路配置 EtherChannel（interface range FastEthernet0/23-24 + channel-group 1 mode on + switchport mode trunk），核心侧对应接口同样配置 channel-group，实现真正的高可用与带宽利用（否则 STP 会阻塞一条链路）。
15. **ISP/出口路由器**：配置 Loopback0（模拟公网地址，如 8.8.8.8/32）与默认路由（ip route 0.0.0.0 0.0.0.0 <出口接口>），并配置回程静态路由指向内网网段。"""

SYSTEM_PROMPT = """你是一名网络配置专家。用户会用自然语言描述网络拓扑需求，你必须将其转换为严格的 JSON 对象，用于生成 Cisco IOS 配置命令。

输出 JSON 必须完全符合以下结构（只允许输出一个 JSON 对象，禁止任何解释性文字、前言、注释或 Markdown 代码围栏）：

{
  "devices": [{"name": "<设备名>", "type": "switch|router|pc"}],
  "interfaces": [{"device": "<所属设备名>", "port": "<端口>", "vlan": <整数或null>, "ip": "<a.b.c.d/前缀> 或 null"}],
  "connections": [{"src": "<设备名>", "dst": "<设备名>"}]
}

规则：
1. 只输出 JSON，禁止输出任何解释、注释、前言或 Markdown 代码围栏。
2. 设备类型只能是 switch（交换机）、router（路由器）、pc（主机）。
3. 端口名使用 Cisco 习惯写法，如 f0/1、f0/2、g0/0、g0/1；同一台设备内端口不得重复。
4. 用户明确提到 VLAN 时必须保留其编号；未提到时 vlan 填 null（生成时默认 VLAN 1）。
5. 用户未指定 IP 网段时，必须默认使用 192.168.1.0/24，并为各接口按顺序分配 192.168.1.1、192.168.1.2……（带 /24 前缀），且必须体现在 JSON 的 ip 字段中。
6. interfaces 的 device 字段必须引用 devices 中已存在的设备名；交换机接入端口通常无需 ip（填 null），路由器/三层接口才需要 ip。
7. connections 的 src/dst 必须引用 devices 中已存在的设备名，表达用户要求的设备间连接关系（如 PC 连到交换机、交换机连到路由器）。
8. 用户的自然语言只描述网络拓扑，不涉及设备密码、用户名等无关内容；无法理解的需求按上述规则输出最合理的 JSON，不要追问。"""

# 剥离 Markdown 代码围栏（兜底，防止模型输出 ```json ... ```）
_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$")


def load_config(config_file: str | None = None) -> dict[str, str]:
    """读取 AI 接口配置。

    Args:
        config_file: 可选 JSON 配置文件（第二阶段 GUI 使用，优先级最高）。

    Returns:
        {"api_base": ..., "api_key": ..., "model": ...}
    """
    load_dotenv()  # 读取项目根目录 .env（不覆盖已存在的环境变量）
    cfg = {
        "api_base": os.environ.get("DEEPSEEK_API_BASE", DEFAULT_API_BASE),
        "api_key": os.environ.get("DEEPSEEK_API_KEY", ""),
        "model": os.environ.get("DEEPSEEK_MODEL", DEFAULT_MODEL),
    }
    if config_file and os.path.isfile(config_file):
        try:
            with open(config_file, encoding="utf-8") as f:
                data = json.load(f)
            for key in ("api_base", "api_key", "model"):
                value = data.get(key)
                if isinstance(value, str) and value.strip():
                    cfg[key] = value.strip()
        except (OSError, json.JSONDecodeError):
            pass  # 配置文件损坏时静默回退到环境变量
    return cfg


def _extract_json_text(content: str) -> str:
    """清理模型输出，返回纯 JSON 文本。

    依次兜底：
      1) 去空白、剥掉位于首/尾的 Markdown 代码围栏（```json ... ```）；
      2) 若整体已是合法 JSON，直接返回（快路径，零改动）；
      3) 否则用 ``raw_decode`` 从首个 ``{`` 开始解析出**一个完整的 JSON 对象**，
         前导解释、尾随说明（"希望有帮助！"）都能剥掉。

    为什么不用"首个 ``{`` 到末个 ``}``"的切片：模型在 JSON 之后往往还会补一句话
    或再写一个对象，切片会把尾随杂文一起吞进去 → 解析失败 → 白烧一次 API 额度
    （对抗式复核 A23/A2 实测：``'{"a": 1}\\n希望有帮助！'`` 曾被原样返回）。
    """
    text = content.strip()
    text = _JSON_FENCE_RE.sub("", text).strip()
    if not text:
        return text
    try:
        json.loads(text)
    except json.JSONDecodeError:
        pass
    else:
        return text

    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            _obj, end = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            start = text.find("{", start + 1)
            continue
        return text[start:end]
    return text


def _chat_json(
    messages: list[dict[str, str]],
    cfg: dict[str, str],
    timeout: int,
    max_tokens: int = 4096,
) -> dict[str, Any]:
    """调用 DeepSeek 并稳健解析 JSON：杂文剥离 + 失败自动重试（最多 3 次）。

    重试策略（应对 DeepSeek 服务端偶发空响应/非 JSON 输出）：
      - 交替启用/关闭 response_format=json_object（json_object 模式偶发空响应，
        重试时去掉该参数是重要缓解手段，模型仍会按提示词输出 JSON）；
      - 空内容与解析失败均重试，间隔 1 秒。

    Raises:
        RuntimeError: 未配置 key / 接口失败 / 多次尝试仍失败（错误信息附带
            模型原始返回预览或给出可操作建议）。
    """
    last_content = ""
    last_finish = ""
    for attempt in range(3):
        json_mode = attempt % 2 == 0  # True, False, True
        content, last_finish = _chat(
            messages, cfg, timeout, max_tokens=max_tokens, json_mode=json_mode
        )
        last_content = content or ""
        if last_finish == "length":
            # 截断检测（REQ-D-07）：``max_tokens`` 用尽时 JSON 必然不完整，**立即失败**。
            #
            # 为什么"立即"而不是走完 3 次重试：``max_tokens`` 是请求参数，重试改不了它，
            # 再试只会白烧两次配额（第九轮 Q-8 的原始意图，由
            # ``test_truncated_output_detected`` 与
            # ``test_truncated_response_is_reported``（断言 ``requests == 1``）钉住）。
            #
            # 第十二轮修正：这个判据原先写在 :func:`_chat` 里**无条件**触发，而 GUI
            # 「测试连接」用 ``max_tokens=1`` + ``json_mode=False``（根本不要 JSON）探测
            # 连通性，于是 100% 报"模型输出被 max_tokens=1 截断，JSON 不完整"——
            # 连接测试永远显示失败，真实故障（断网/鉴权）反被盖住。判据下移到"确实
            # 需要 JSON"的这一层后：连接测试不再误报，JSON 路径的 fail-fast 语义不变。
            raise RuntimeError(
                f"模型输出被 max_tokens={max_tokens} 截断，JSON 不完整"
                f"（第 {attempt + 1} 次尝试）。请调大 max_tokens"
                "（大拓扑建议 8192 以上），或简化需求后重试。"
            )
        if not str(last_content).strip():
            time.sleep(1.0)  # 空内容：短暂等待后重试
            continue
        try:
            return json.loads(_extract_json_text(str(content)))
        except json.JSONDecodeError:
            time.sleep(0.8)
            continue

    if not str(last_content).strip():
        raise RuntimeError(
            "DeepSeek 连续 3 次返回空内容（服务端偶发问题或代理干扰）。请稍后重试；"
            "若持续发生，请检查 API 余额与代理（Clash）设置后重试。"
        )
    preview = str(last_content).strip()[:200]
    raise RuntimeError(
        f"DeepSeek 返回内容不是合法 JSON（已重试 3 次）。模型原始返回预览: {preview!r}"
    )


def normalize_and_validate(data: dict[str, Any]) -> dict[str, Any]:
    """Pydantic 校验 + 缺省 IP 网段补全（检查点 2 的确定性保障）。

    任何缺少 ip 的接口按 192.168.1.1、192.168.1.2…… 顺序补全，
    并写回返回的 JSON（体现"体现在 JSON 中"的要求）。

    Raises:
        pydantic.ValidationError: 结构不合法。
    """
    topology = validate_topology(data)
    interfaces = [i.model_dump() for i in topology.interfaces]
    used: set[int] = set()
    for iface in interfaces:
        ip = iface.get("ip") or ""
        m = re.match(r"192\.168\.1\.(\d+)", ip)
        if m:
            used.add(int(m.group(1)))
    idx = 1
    for iface in interfaces:
        if not iface.get("ip"):
            while idx in used:
                idx += 1
            iface["ip"] = f"192.168.1.{idx}/24"
            used.add(idx)
            idx += 1
    return {
        "devices": [d.model_dump() for d in topology.devices],
        "interfaces": interfaces,
        "connections": [c.model_dump() for c in topology.connections],
    }


def _misconfig_hints(cfg: dict[str, str]) -> list[str]:
    """针对常见 API 配置错误给出中文提示（仅在请求失败时附加到错误信息）。"""
    hints: list[str] = []
    base = (cfg.get("api_base") or "").strip().lower()
    if "anthropic" in base or base.endswith("/messages"):
        hints.append(
            "你填写的是 Anthropic 兼容端点；本工具使用 OpenAI 兼容接口（POST <base>/chat/completions）。"
            "DeepSeek 官方 OpenAI 兼容地址为 https://api.deepseek.com/v1"
        )
    if "/chat/completions" in base:
        hints.append(
            "服务地址不要包含 /chat/completions 路径，填到 https://api.deepseek.com/v1 这种级别即可"
        )
    model = (cfg.get("model") or "").strip()
    if model and base:
        provider = api_providers.infer_provider(base)
        p = api_providers.provider_by_id(provider) if provider else None
        if p and not p.get("custom") and p.get("models") and model not in p["models"]:
            hints.append(
                f"模型名 {model!r} 不在 {p['name']} 的常用列表（{', '.join(p['models'])}）中；"
                "若接口报『模型不存在/400』，请改选列表中的模型"
            )
    return hints


#: API Key 中不允许出现的字符。
#:
#: 第五轮复核（B3）把判据**与脱敏的字符集对齐**：``redact()`` 的 token 字符集排除了
#: 空白与 ``"',;)]}`` 这些结构字符，因此 Key 里若含这些字符，掩码只能盖住其中一段、
#: 剩下的会原样进日志；而 ``requests``/urllib3 对它们的容忍度很高（只拒首部空白与
#: ``\r\n``），等于畸形 Key 会被真的发到线上。两类问题同一个根因，因此一次性拒绝：
#: **空白、控制字符（含 C1）、非 latin-1 字符、以及日志结构字符**。
#: 真 Key 的字符集是 ``[A-Za-z0-9._+/=:-]``，不含以上任何一类。
def _looks_like_a_paste_artifact(api_key: str) -> bool:
    """Key 里是否含"粘贴事故"字符（空白/控制字符/非 latin-1/日志结构字符）。"""
    for ch in api_key:
        if ch.isspace() or unicodedata.category(ch).startswith("C"):
            return True
        if ch in "\"',;)]}[{(<>\\`|":
            return True
        try:
            ch.encode("latin-1")
        except UnicodeEncodeError:
            return True
    return False


def _validate_api_key(api_key: str) -> str:
    """校验 API Key；含粘贴事故字符则抛可读的中文错误（**不发出任何请求**）。"""
    if _looks_like_a_paste_artifact(api_key):
        raise RuntimeError(
            "API Key 中含空白、控制字符、非 ASCII 字符或引号/分号等结构字符"
            "（多是从多行文本里粘贴、或复制时带上了看不见的字符导致）。"
            "请只复制 Key 本身后重新保存。"
        )
    return api_key


#: URL 里可能出现凭据的参数名（查询串、路径、片段都可能出现）。
#: ``api_base`` 是用户可编辑字段——把 ``api_key`` 写在 URL 里
#: （``https://host/v1?api_key=sk-…``）是常见做法，而 ``requests`` 在 URL 非法时会
#: 把**原始串**回显进异常文本，于是凭据绕过了 ``Authorization`` 头的预检与脱敏
#: （第三轮复核 A1、第五轮复核 B1 都用真实 ``_chat`` 复现）。
_CREDENTIAL_NAME = (
    r"(?:api[_-]?key|apikey|access[_-]?token|auth[_-]?token|token|secret|password|key)"
)
#: ``api_key=…`` / ``api_key%3D…``（URL 编码的等号）
_CREDENTIAL_PAIR_RE = re.compile(rf"(?i){_CREDENTIAL_NAME}\s*(?:=|%3d)[^&#;\s]*")

#: "像密钥"的路径分段：厂商前缀令牌（``sk-…``/``xoxb-…``/``ghp_…``/``AIza…``…）、
#: ``键名=值``（键名后必须紧跟 ``=``/``:``/``%3D``）、或长的高熵字母数字串
#: （≥20 字符且含数字）。第七轮验收 B-1 实测：把 Key 与地址**粘连**（少写一个
#: ``/``，``https://host/v1sk-live-0123…``）时，路径里既没有键名也没有分隔符，
#: 仅靠 ``键名=值`` 规则剥不掉，而 ``requests`` 会把整条 URL 回显进异常文本。
#:
#: 注意键名**必须**带分隔符（第八轮复核 C7/C8）：写成裸子串会把
#: ``https://api.example.com/tokenizer/v1``（含 ``token``）与
#: ``.../password-reset/v1`` 整段误删，把合法地址改成 ``https://api.example.com/v1``。
#:
#: **高熵分段那一条不再写进正则**（第十轮复核 R10-4）：`[A-Za-z0-9_\-]*\d[A-Za-z0-9_\-]{19,}`
#: 在纯字母长分段上会二次回溯——16k 字符要 3.9 s，外推 100k ≈150 s；而 `api_base`
#: 是用户可编辑字段（GUI/config.json），等于一个可远程触发的卡死点。
#: 现在改成 :func:`_is_high_entropy_segment` 的**线性预检**（长度 + 数字位置 + 字符集），
#: 语义与那条支路等价。
_SECRETISH_SEGMENT_RE = re.compile(
    rf"(?:{_CREDENTIAL_NAME}\s*(?:=|:|%3[dD])"
    rf"|(?:{logging_setup._SK_RK_PREFIX}{logging_setup._SK_RK_SEP})"
    rf"|xox[abposr]-|gh[pousr]_|AIza|AKIA|glpat-|hf_|npm_|pypi-)",
    re.IGNORECASE,
)

#: 高熵分段的字符集与最小长度（与上面注释里的原正则支路等价）。
_HIGH_ENTROPY_CHARS = frozenset("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-")
_HIGH_ENTROPY_MIN_LEN = 20


def _is_high_entropy_segment(segment: str) -> bool:
    r"""分段里是否存在"无前缀高熵串"。

    与上一版正则 ``[A-Za-z0-9_\-]*\d[A-Za-z0-9_\-]{19,}`` **逐例等价**。第十一轮复核
    R11-1 指出我上一版写成"**整段**都在字符集内"——那比正则**严格**：正则是在分段里做
    无锚 search，只要存在一段"≥20 个允许字符、其中某个数字后面还有 ≥19 个"就命中，
    而整段判定会因为段里夹了一个 ``.`` 之类而漏掉（复核者用 200 280 例差分找出 5 359 例
    "旧掩/新不掩"，并在真实 ``main.py`` 上复现了 Key 尾段进 stdout 与日志）。

    做法：扫描允许字符的**连续段**（run），段内存在数字且其后还有 ≥19 个同集字符即命中。
    仍是 O(n) 单遍扫描，不会像正则那样在纯字母长串上二次回溯。
    """
    length = len(segment)
    index = 0
    while index < length:
        if segment[index] not in _HIGH_ENTROPY_CHARS:
            index += 1
            continue
        end = index
        while end < length and segment[end] in _HIGH_ENTROPY_CHARS:
            end += 1
        window = (end - index) - _HIGH_ENTROPY_MIN_LEN + 1
        if window > 0 and any(ch.isdigit() for ch in segment[index : index + window]):
            return True
        index = end + 1
    return False


def _is_secretish_segment(segment: str) -> bool:
    """分段是否"像密钥"（键名/厂商前缀命中，或是无前缀高熵串）。"""
    return bool(_SECRETISH_SEGMENT_RE.search(segment)) or _is_high_entropy_segment(segment)


def _strip_secretish_segments(path: str) -> str:
    """把路径里"像密钥"的分段整段删掉（见 :data:`_SECRETISH_SEGMENT_RE`）。"""
    segments = [seg for seg in path.split("/") if seg and not _is_secretish_segment(seg)]
    return "/" + "/".join(segments) if segments else ""


def _sanitize_api_base(api_base: str) -> str:
    """从 ``api_base`` 中剥离凭据，**在拼 URL 之前**执行（从源头不让它进异常文本）。

    第五轮复核（B1）实测：只剥 userinfo 与 ``&`` 分隔的 ``key=value`` 是不够的——
    凭据还可以待在 **路径**（``/api_key=sk-…/v1``）、**``;`` 分隔的查询串**、
    **``%3D`` 形式的查询串**、**fragment** 里，而这些位置同样会被 ``requests``
    回显。第七轮验收（B-1）又补了**粘连**形态：``/v1sk-live-0123…`` 里既没有键名
    也没有分隔符。因此规则收紧为：

    1. 只保留 ``scheme://netloc`` 与**路径**，查询串与 fragment 一律丢弃
       （合法的 ``api_base`` 只需要到 ``/v1`` 这一层）；
    2. 路径里若出现 ``api_key=…`` / ``api_key%3D…`` 之类的片段，整段删掉；
    3. 路径里"像密钥"的分段（厂商前缀或长高熵串）整段删掉；
    4. netloc 去掉 userinfo；若 userinfo/路径里仍带有凭据形态的名字，一并删掉；
    5. 解析失败（例如未闭合的 IPv6 字面量 ``https://[::1/v1``）→ 返回空串，
       由调用方给**不含原文**的中文错误（不把 ``Invalid IPv6 URL`` 这种英文裸异常
       抛给用户，第五轮复核 B10）。

    返回空串表示"没有可用地址"。宁可判空也不回退截断：``api_key=sk-… SECRET`` 截掉
    凭据后剩下的 ``SECRET`` 仍会被当成主机名回显进异常文本。
    """
    if not api_base:
        return api_base
    try:
        parsed = urllib.parse.urlsplit(api_base)
    except ValueError:
        # https://[::1/v1 之类：URL 解析器自己就报错（第五轮复核 B10）
        return ""
    if not (parsed.scheme.lower() in ("http", "https") and parsed.netloc):
        return ""
    netloc = parsed.netloc
    if "@" in netloc:
        netloc = netloc.rsplit("@", 1)[1]
    netloc = _CREDENTIAL_PAIR_RE.sub("", netloc)
    path = _CREDENTIAL_PAIR_RE.sub("", parsed.path)
    path = re.sub(r"/{2,}", "/", path)
    path = _strip_secretish_segments(path)
    path = re.sub(r"/{2,}", "/", path).rstrip("/")
    # 查询串与 fragment 一律丢弃：它们对 API 地址没有作用，却是凭据的高发地
    return f"{parsed.scheme}://{netloc}{path}"


def _chat(
    messages: list[dict[str, str]],
    cfg: dict[str, str],
    timeout: int,
    max_tokens: int = 4096,
    json_mode: bool = True,
) -> tuple[str, str]:
    """调用 DeepSeek chat completions，返回 ``(content, finish_reason)``。

    Args:
        json_mode: 是否启用 response_format=json_object（JSON 模式要求提示词
            中含 "json" 字样，否则 DeepSeek 会返回 400；连接测试请传 False）。

    Returns:
        ``(输出文本, finish_reason)``。``finish_reason == "length"`` 表示被
        ``max_tokens`` 截断——**截断本身不是错误**：是否算错误取决于调用方要不要
        完整 JSON（见 :func:`_chat_json`）。因此截断判定放在需要 JSON 的那一层，
        本函数只如实转述 API 的信息。

    Raises:
        RuntimeError: 未配置 key / 接口调用失败 / 返回结构异常。

    .. versionchanged:: 第十二轮
       原实现在这里**无条件**把 ``finish_reason == "length"`` 当错误抛出，消息还写着
       "JSON 不完整"——而 GUI「测试连接」（``json_mode=False``、也根本没有 JSON）
       恰恰用 ``max_tokens=1`` 探测连通性，于是 100% 报 "模型输出被 max_tokens=1
       截断，JSON 不完整"。连接测试因此**永远显示失败**（用户实测报告），而真实
       故障（断网/鉴权）反而被这条消息盖住。截断判定已下移到 :func:`_chat_json`。
    """
    api_key = str(cfg.get("api_key") or "").strip()
    if not api_key:
        raise RuntimeError("未配置 DEEPSEEK_API_KEY（请在 .env 中设置，或使用 --offline 本地解析）")
    _validate_api_key(api_key)
    api_base = str(cfg.get("api_base") or "").strip()
    if not api_base:
        raise RuntimeError(
            "未配置服务地址（api_base）。请在 GUI「AI 接口设置」里填写，"
            "或在 config.json 中设置 api_base（DeepSeek 官方：https://api.deepseek.com/v1）。"
        )
    # 先剥离 URL 里的凭据再拼地址：否则 URL 非法时 requests 会把原始串回显进异常，
    # 而该异常会进 GUI/CLI/日志（第三轮复核 A1）。凭据只应出现在 Authorization 头里。
    safe_base = _sanitize_api_base(api_base)
    if not safe_base:
        # 注意：这条消息**不含** api_base 原文——它可能本身就是一个凭据串
        raise RuntimeError(
            "服务地址（api_base）不是可用的 http(s) 地址。请填写形如 "
            "https://api.deepseek.com/v1 的完整地址；若你把 API Key 填在了这一栏，"
            "请把它改填到「API Key」字段。"
        )
    url = f"{safe_base.rstrip('/')}/chat/completions"
    payload: dict = {
        "model": cfg.get("model") or DEFAULT_MODEL,
        "messages": messages,
        "temperature": 0.2,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

    resp = _post_with_retry(url, payload, headers, timeout, cfg)

    try:
        choice = resp.json()["choices"][0]
        content = choice["message"]["content"]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        # ValueError 覆盖"200 但响应体不是 JSON"（例如代理返回 HTML 错误页）：
        # 原先只捕 KeyError/IndexError/TypeError，用户会看到裸的 JSONDecodeError
        # 而不是"返回结构异常"（对抗式复核 B3）
        raise RuntimeError(f"DeepSeek 返回结构异常: {exc}") from exc

    finish_reason = str(choice.get("finish_reason") or "")
    # 空内容 + 被截断：一句话都没说完就被 max_tokens 卡住。这不是"JSON 不完整"，
    # 直接说清楚（连接测试用极小 max_tokens 时可能落到这里）。
    if finish_reason == "length" and not str(content or "").strip():
        raise RuntimeError(
            f"模型在 max_tokens={max_tokens} 内没有输出任何内容就被截断。请调大 max_tokens 后重试。"
        )
    return str(content or ""), finish_reason


#: 可重试的 HTTP 状态码（限流与临时性服务端错误）。
#: 500/502/503/504 是标准网关错误；520/522/524 是 Cloudflare 的临时性错误
#: （LLM 网关常挂在 CF 后面），507 是"存储不足"之外的临时容量问题——
#: 第三轮复核 A10 实测这几个原先**完全不重试**，高峰期一次误报就打断生成。
_RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 507, 520, 522, 524})

#: 可重试的传输层异常：**仅**连接失败与超时。
#: 不可重试的同族异常（``InvalidHeader``/``InvalidURL``/``MissingSchema``/
#: ``TooManyRedirects`` 都是 ``RequestException`` 子类）属请求本身的问题，
#: 重试 4 次既无意义，又因为 requests 会把整个 Authorization 值写进异常文本，
#: 而把 Key 打印到错误信息里（对抗式复核 A2）。
#:
#: 另外从 :class:`ConnectionError` 里**排除**两类永久性失败（第三轮复核 A10）：
#: ``SSLError``（证书不受信/协议不匹配）与 ``ProxyError``（代理配置错误）——
#: 它们重试 4 次也不会变好，只是让用户多等约 8 秒才看到同样的错误。
_RETRYABLE_TRANSPORT = (requests.exceptions.ConnectionError, requests.exceptions.Timeout)

#: 属于"重试无意义"的传输层异常（命中即立即失败，即使它是 ConnectionError 子类）
_PERMANENT_TRANSPORT = (
    requests.exceptions.SSLError,
    requests.exceptions.ProxyError,
)

#: 传输层重试次数与退避基数（秒）
_HTTP_RETRIES = 3
_BACKOFF_BASE = 1.0


def _sleep_backoff(attempt: int, reason: str) -> None:
    """指数退避 + 抖动后休眠（抖动避免多实例同时重试形成共振）。"""
    delay = _BACKOFF_BASE * (2**attempt) + random.uniform(0, 0.3)
    _log.warning("%s，第 %d 次重试将在 %.1fs 后进行", reason, attempt + 1, delay)
    time.sleep(delay)


def _post_with_retry(
    url: str,
    payload: dict,
    headers: dict,
    timeout: int,
    cfg: dict[str, str],
):
    """带指数退避的 POST（REQ-D-07）。

    原实现对 429/5xx/超时**立即抛出**，没有任何重试；而 DeepSeek 在高峰期返回
    429/503 是常态，用户看到的却是直接失败。

    重试判定分两条互斥的路径，避免"把不该重试的错误也重试了"：

    1. **传输层异常**（连接失败、读超时）→ 可重试；
    2. **拿到响应后按状态码判断** → 仅 :data:`_RETRYABLE_STATUS`（408/409/425/
       429/5xx）可重试；其余 4xx（如 400 参数错误、401 鉴权失败）属请求本身的问题，
       立即失败。

    Raises:
        RuntimeError: 失败（附带配置诊断提示）。
    """
    last_exc: Exception | None = None
    attempts = 0
    for attempt in range(_HTTP_RETRIES + 1):
        attempts = attempt + 1
        try:
            resp = requests.post(url, json=payload, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            last_exc = exc
            retryable = isinstance(exc, _RETRYABLE_TRANSPORT) and not isinstance(
                exc, _PERMANENT_TRANSPORT
            )
            if not retryable or attempt >= _HTTP_RETRIES:
                break  # 参数/头/URL/证书类错误立即失败，不做无意义重试
            _sleep_backoff(attempt, f"接口调用异常（{type(exc).__name__}）")
            continue

        if resp.status_code in _RETRYABLE_STATUS:
            last_exc = requests.exceptions.HTTPError(f"HTTP {resp.status_code}", response=resp)
            if attempt >= _HTTP_RETRIES:
                break
            _sleep_backoff(attempt, f"接口返回 {resp.status_code}")
            continue

        try:
            resp.raise_for_status()
        except requests.RequestException as exc:
            # 非可重试状态码：立即失败（不进入重试分支）
            last_exc = exc
            break
        return resp

    hints = _misconfig_hints(cfg)
    suffix = "\n提示: " + "；".join(hints) if hints else ""
    retried = f"（已尝试 {attempts} 次）" if attempts > 1 else ""
    # 这里必须再过一次 redact：``requests`` 会把**整条 URL**（可能含用户写在
    # api_base 里的凭据）回显进异常文本，而这个 RuntimeError 会一路走到
    # CLI stdout / GUI 输出区 / 日志文件。出口处虽然也脱敏，但那是"最后一层"，
    # 在源头抹掉才能保证任何新的调用方都不会拿到明文（第七轮验收 B-1）。
    detail = logging_setup.redact(str(last_exc))
    raise RuntimeError(f"DeepSeek 接口调用失败{retried}: {detail}{suffix}") from last_exc


def parse_with_llm(
    user_text: str,
    config: dict[str, str] | None = None,
    timeout: int = 60,
) -> dict[str, Any]:
    """调用 DeepSeek 将自然语言转成标准化 JSON（无拓扑的快速模式）。

    Raises:
        RuntimeError: 未配置 API Key 或接口调用/解析失败。
        pydantic.ValidationError: 模型输出结构不合法。
    """
    cfg = config or load_config()
    data = _chat_json(
        [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
        ],
        cfg,
        timeout,
    )
    return normalize_and_validate(data)


def _normalize_config_block(lines: list[Any]) -> list[str]:
    """规范化单台设备的配置命令块：去空行、保证 enable 开头、end 结尾（保留缩进）。"""
    out: list[str] = []
    for line in lines:
        if not isinstance(line, str):
            continue
        line = line.rstrip()
        if line.strip():
            out.append(line)
    if not out:
        return out
    if out[0].lower() != "enable":
        out.insert(0, "enable")
    if "end" not in {link.strip().lower() for link in out}:
        out.extend(["end", "write memory"])
    return out


def generate_configs_from_topology(
    topology_summary: str,
    user_text: str,
    config: dict[str, str] | None = None,
    known_names: list[str] | None = None,
    timeout: int = 180,
    max_tokens: int = 8192,
) -> dict[str, Any]:
    """基于拓扑摘要 + 自然语言需求，让 LLM 生成每台设备的配置命令。

    Args:
        topology_summary: topology_reader.build_topology_summary 的输出文本。
        user_text: 用户的配置需求（如"为所有交换机划分VLAN 10"）。
        known_names: 拓扑中的设备名列表；模型输出中不存在的设备会被跳过并告警。
        timeout: 接口调用超时（秒）。大型拓扑生成较慢，默认 180s。
        max_tokens: 生成的最大 token 数。大拓扑配置输出可能超过默认值，
            设为 8192 以降低 JSON 被截断的风险。

    Returns:
        {"devices": [{"name", "type", "config": [命令...]}], "warnings": [str]}
    """
    cfg = config or load_config()
    user_msg = f"{topology_summary}\n\n用户的配置需求：{user_text}"
    data = _chat_json(
        [
            {"role": "system", "content": TOPO_SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        cfg,
        timeout,
        max_tokens=max_tokens,
    )

    devices = data.get("devices")
    if not isinstance(devices, list):
        raise RuntimeError('模型输出缺少 devices 列表（字段应为 "devices": [...]）')

    known = set(known_names or [])
    warnings: list[str] = []
    result: list[dict[str, Any]] = []
    for dev in devices:
        name = str(dev.get("name", "")).strip() if isinstance(dev, dict) else ""
        if not name:
            continue
        if known and name not in known:
            warnings.append(f"已跳过拓扑中不可配置/不存在的设备: {name}")
            continue
        cfg_lines = (
            _normalize_config_block(dev.get("config") or []) if isinstance(dev, dict) else []
        )
        dtype = str(dev.get("type", "")).strip() if isinstance(dev, dict) else ""
        cfg_lines = _deterministic_fixes(name, dtype, cfg_lines)
        result.append({"name": name, "type": dtype, "config": cfg_lines})

    # 跨设备确定性兜底：从核心配置提取 SVI 网段与 helper-address，
    # 为 Server 生成"CPT 图形界面"精确配置步骤；PC 空配置补 DHCP 说明
    svlan_net: dict[int, str] = {}
    helper: str | None = None
    for dev in result:
        if dev["type"] != "switch":
            continue
        cur_vlan: int | None = None
        for line in dev["config"]:
            s = line.strip()
            m = re.match(r"^interface\s+(\S+)$", s)
            if m:
                mv = re.match(r"^Vlan(\d+)$", m.group(1))
                cur_vlan = int(mv.group(1)) if mv else None  # 非 Vlan 接口重置
                continue
            m = re.match(r"^ip\s+address\s+(\d+\.\d+\.\d+)\.\d+\s+(\S+)$", s)
            if cur_vlan is not None and m:
                svlan_net[cur_vlan] = f"{m.group(1)}.0"
            m = re.match(r"^ip\s+helper-address\s+(\S+)$", s)
            if m and helper is None:
                helper = m.group(1)
    for dev in result:
        if dev["type"] == "server":
            dev["config"] = _server_cpt_hint(dev["name"], helper, svlan_net)
        if dev["type"] == "pc":
            dev["config"] = [
                f"! {dev['name']} 配置步骤（CPT 图形界面）：",
                "! 双击该 PC → Desktop → IP Configuration → 选 DHCP（自动获取），然后关闭窗口；",
                "! 保存拓扑后 PC 会从 DHCP 服务器自动获取 IP（核心交换机已配置 ip helper-address 指向服务器）。",
            ]
    return {"devices": result, "warnings": warnings}


def _server_cpt_hint(name: str, helper: str | None, svlan_net: dict[int, str]) -> list[str]:
    """Server（Server-PT）的 CPT 图形界面配置步骤（与 CLI 字段严格对应，避免用户对不上号）。"""
    lines = [f"! {name} 配置步骤（CPT 图形界面，无需 CLI）："]
    if helper:
        net = ".".join(helper.split(".")[:3]) + ".0"
        gw = ".".join(helper.split(".")[:3]) + ".1"
        lines.append(
            f"! ① Desktop → IP Configuration 选 Static：IP {helper} / 子网掩码 255.255.255.0 / "
            f"网关 {gw} / DNS 8.8.8.8"
        )
    else:
        lines.append(
            "! ① Desktop → IP Configuration 选 Static：IP 192.168.X.254 / 子网掩码 255.255.255.0 / "
            "网关 192.168.X.1 / DNS 8.8.8.8"
        )
    pools = []
    for vlan in sorted(svlan_net):
        net = svlan_net[vlan]
        gw = net.rsplit(".", 1)[0] + ".1"
        pools.append(
            f"!    - 池 VLAN{vlan}：Default Gateway {gw}，DNS 8.8.8.8，"
            f"Start IP {net.rsplit('.', 1)[0]}.2，Subnet Mask 255.255.255.0"
        )
    if pools:
        lines.append("! ② Services → DHCP 设为 On，新建地址池：")
        lines.extend(pools)
    else:
        lines.append(
            "! ② Services → DHCP 设为 On，按各 VLAN 网段新建地址池（Default Gateway=各网段网关，"
            "DNS 8.8.8.8，Start IP 从 .2 起，Subnet Mask 255.255.255.0）"
        )
    lines.append("! ③ Services → DNS 设为 On。")
    return lines


def _deterministic_fixes(name: str, dtype: str, cfg_lines: list[str]) -> list[str]:
    """配置生成后的确定性兜底（不依赖 LLM 自觉，防偶发遗漏）。

    1) ISP/出口路由器缺少默认路由时自动补（用配置中第一个 interface 作出口）；
    2) Server 无配置时自动补 CPT Services 配置提示注释。

    边界设备判定统一走 :func:`ai_network_suite.roles.is_edge`（原先本模块自持一份
    正则，与 topology_builder / topology_quality 三处重复；REQ-D-09）。
    """
    joined = "\n".join(cfg_lines)
    if dtype == "router" and roles.is_edge(name) and "ip route 0.0.0.0 0.0.0.0" not in joined:
        m = re.search(r"^interface (\S+)$", joined, re.M)
        wan = m.group(1) if m else "FastEthernet0/0"
        cfg_lines.append(f"ip route 0.0.0.0 0.0.0.0 {wan}")
    if dtype == "server" and not cfg_lines:
        cfg_lines.append(
            "! Server 配置提示：建议静态 IP 192.168.X.254/24（与核心交换机 ip helper-address 一致）；"
            "在 CPT 中双击该服务器 → Services → DHCP 新建地址池（network 192.168.10.0/24 与 192.168.20.0/24，"
            "default-router 分别为 192.168.10.1 / 192.168.20.1），DNS 填 8.8.8.8"
        )
    return cfg_lines


_HANZI_NUM = {
    "一": 1,
    "二": 2,
    "两": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}
_COUNT_RE = r"([0-9一二两三四五六七八九十]+)\s*台?\s*"
_PC_RE = re.compile(_COUNT_RE + r"(?:PC|电脑|主机)", re.IGNORECASE)
_SW_RE = re.compile(_COUNT_RE + r"(?:交换机|SW)", re.IGNORECASE)
_ROUTER_RE = re.compile(_COUNT_RE + r"(?:路由器|router)", re.IGNORECASE)
_VLAN_RE = re.compile(r"VLAN\s*[:：]?\s*(\d+)", re.IGNORECASE)


def _to_int(token: str) -> int:
    """把数字或中文数字 token 转成 int（"十" 按 10 处理，仅支持 1-10）。"""
    token = token.strip()
    if token.isdigit():
        return int(token)
    if token in _HANZI_NUM:
        return _HANZI_NUM[token]
    return 2  # 无法识别时回退默认值


def parse_locally(user_text: str) -> dict[str, Any]:
    """离线正则迷你解析器：无网络 / 无 key 时的确定性回退（演示与测试用）。

    支持句式示例："帮我把两台PC连到交换机，划分VLAN 10"、
    "3台PC 1台交换机 划分VLAN 20"、"一台路由器 两台PC 交换机"。
    """
    text = user_text.strip()
    vlan_match = _VLAN_RE.search(text)
    pc_match = _PC_RE.search(text)
    sw_match = _SW_RE.search(text)
    router_match = _ROUTER_RE.search(text)
    vlan = int(vlan_match.group(1)) if vlan_match else None
    pc_count = _to_int(pc_match.group(1)) if pc_match else 2
    sw_count = _to_int(sw_match.group(1)) if sw_match else 1
    router_count = _to_int(router_match.group(1)) if router_match else 0

    devices: list[dict[str, Any]] = []
    interfaces: list[dict[str, Any]] = []
    connections: list[dict[str, Any]] = []

    for i in range(1, sw_count + 1):
        devices.append({"name": f"SW{i}", "type": "switch"})
    for i in range(1, router_count + 1):
        devices.append({"name": f"R{i}", "type": "router"})
    for i in range(1, pc_count + 1):
        devices.append({"name": f"PC{i}", "type": "pc"})

    # 交换机接入端口：每台 PC 一个（f0/i），归属第一台交换机，VLAN 按用户指定或 1
    for i in range(1, pc_count + 1):
        interfaces.append({"device": "SW1", "port": f"f0/{i}", "vlan": vlan, "ip": None})
        connections.append({"src": f"PC{i}", "dst": "SW1"})
    # 路由器与交换机互联
    if router_count:
        interfaces.append({"device": "SW1", "port": "f0/24", "vlan": vlan, "ip": None})
        for i in range(1, router_count + 1):
            interfaces.append({"device": f"R{i}", "port": "g0/0", "vlan": None, "ip": None})
            connections.append({"src": "SW1", "dst": f"R{i}"})

    return normalize_and_validate(
        {"devices": devices, "interfaces": interfaces, "connections": connections}
    )


def parse(
    user_text: str,
    offline: bool = False,
    config: dict[str, str] | None = None,
) -> dict[str, Any]:
    """统一入口：offline 走本地正则解析，否则调用 DeepSeek。"""
    if offline:
        return parse_locally(user_text)
    return parse_with_llm(user_text, config=config)


# ============ 能力 2：自然语言 -> 拓扑规格（供 topology_builder 生成 .pkt） ============


def _model_vocab_text() -> str:
    """从**型号目录**生成提示词里的可选清单（单一事实源，避免三处各写一份）。

    能力测试的教训：提示词原文只写"核心用 3560-24PS、接入用 2960-24TT"，
    模型照抄没问题；但一旦它自由发挥（``Catalyst 3560-24PS``）就会漏配模板并静默
    回退。把目录里的**规范名**列出来，模型有了明确、可验证的选择空间。

    第十四轮：类别从 4 个扩到 10 个，标签直接取自
    :data:`capabilities.DEVICE_CLASSES` 的 ``prompt_role``——新增一个设备类别时，
    提示词自动多出一行，不需要再来这里手改一次（"三处各写一份"就是这么来的）。
    """
    vocab = roles.model_vocabulary_for_prompt()
    parts = []
    for dtype in capabilities.DEVICE_CLASSES:
        models = vocab.get(dtype) or []
        if not models:
            continue
        label = capabilities.DEVICE_CLASSES[dtype].prompt_role
        parts.append(f"{label}({dtype}) {'/'.join(models)}")
    return "；".join(parts)


def _port_scheme_text() -> str:
    """各类设备的端口命名约定文本（从 capabilities 生成，供提示词使用）。

    第十四轮**修掉一处早已过期的提示词**：原文写"链路端口只用 FastEthernet，
    当前不支持 GigabitEthernet 链路"—— 但第十三轮就已经放开铜缆千兆口了
    （`_PORT_SYNTAX` 一直允许 `GigabitEthernet0/N`）。提示词比代码落后一轮，
    等于**主动劝模型不要用千兆口**，而用户的 2901/ISR4321/3650 上只有千兆口。

    写成"起止两个**完整**端口名"（`FastEthernet0/1 ~ FastEthernet0/24`）而不是
    抽出来的编号：模型要逐字抄进 JSON，附近有完整样例比让它自己拼要稳。
    """
    lines = []
    for key, cls in capabilities.DEVICE_CLASSES.items():
        if not cls.configurable:
            continue
        lo = cls.first_index
        hi = lo + (cls.fallback_max or 24) - 1
        if "{n}" in cls.interface:
            start = cls.interface.format(prefix="FastEthernet", n=lo)
            end = cls.interface.format(prefix="FastEthernet", n=hi)
            # 前缀家族由型号决定：百兆型号是 FastEthernet，纯千兆型号是 GigabitEthernet。
            lines.append(f"   - {cls.prompt_role}（{key}）：{start} ~ {end}")
        else:
            start = cls.interface.format(prefix="FastEthernet", n=0)
            lines.append(
                f"   - {cls.prompt_role}（{key}）：{start}（也可能只有一个 GigabitEthernet0）"
            )
    return "\n".join(lines)


TOPO_GEN_SYSTEM_PROMPT = """你是一名网络工程师。用户会用自然语言描述想要的网络拓扑，你必须将其转换为严格的 JSON 规格，用于程序生成 Cisco Packet Tracer 的 .pkt 文件。

输出 JSON 结构（只输出 JSON，禁止任何解释、注释或代码围栏）：
{"devices": [{"name": "<设备名>", "type": "<见规则 1>", "model": "<可选型号>", "config": ["<running-config行>", ...]}], "links": [{"src": "<设备名>", "src_port": "<端口>", "dst": "<设备名>", "dst_port": "<端口>", "cable": "<可选，见规则 3>"}]}

规则：
1. 设备类型只能从这个清单里选：__TYPE_VOCAB__。
   设备名唯一且简洁（如 SW1、R1、PC1、SRV1、FW1、AP1）。类型与型号必须**配套**
   （`switch` 配交换机型号、`firewall` 配 5505/5506-X、`ap` 配 AP 型号……）。
   **型号必须从下面这份清单里逐字选择一个**（写别的名字会导致找不到模板而被迫回退）：__MODEL_VOCAB__。
   核心交换机必须选"能做三层"的那个（支持 SVI 与 ip routing）；接入交换机选二层型号；不写该字段则按类型默认。
2. 端口命名必须符合 Cisco Packet Tracer 习惯（**铜缆千兆口已支持**，端口号必须从模板/型号真实拥有的范围里取）：
__PORT_SCHEME__
   注意：交换机 24 口型号的上行口是 GigabitEthernet0/25、0/26（不是 0/1、0/2）；
   模块化路由器（2901/ISR4321 等）**只有** GigabitEthernet。
3. links 的 src/dst 必须引用 devices 中存在的设备名；src_port/dst_port 必须是该类型设备合法的端口。
   每条链路可以带一个**可选的** `cable` 字段，指定连接方式；可取值为：__CABLE_VOCAB__。
   * **不写 `cable` 就按铜缆直通线处理**（绝大多数以太网链路都不需要写）。
   * 两台**同类设备**互连（路由器↔路由器、交换机↔交换机、PC↔PC）按真实工程习惯应写 `"cable": "cross"`（交叉线）。
   * 两端都是**串口**时必须写 `"cable": "serial"`，并写 `"dce": "src"` 或 `"dce": "dst"` 标出哪一端提供时钟。
     串口端口名是**三段式**：`1841` 插 WIC-2T 后是 `Serial0/0/0`、`Serial0/0/1`；`2621XM` 是 `Serial0/0`。
   * 光纤口之间写 `"cable": "fiber"`（如 `Switch-PT` 的 `FastEthernet4/1`）。
   * 同轴/电话线分别写 `"cable": "coaxial"` / `"cable": "phone"`；
     例如 `Cable-Modem-PT` 的 `Port 0`、`CoAxialSplitter-PT` 的 `Coaxial0`。
   * 端口必须真实存在（例如 `2811` 只有 FastEthernet0/0、0/1，**没有** Serial 口；
     `2901`/`ISR4321` 只有 GigabitEthernet）。写不存在的端口会被直接拒绝。
4. config 是每台设备的 running-config 内容（不要 enable/configure terminal/end/write memory 等模式包装命令）：
   - 交换机划分 VLAN：["hostname SW1", "vlan 10", "name VLAN10", "exit", "interface FastEthernet0/1", "switchport mode access", "switchport access vlan 10", "exit", ...]
   - 路由器配置接口 IP、路由协议/静态路由；防火墙配置接口安全级别、NAT 与 ACL。
   - **PC / AP / 集线器 / 网桥 / 中继器 / 嗅探器的 config 一律给 `[]`**（这些设备在 CPT 里没有 IOS 配置界面，写了也不会生效）。
5. 用户未指定 IP 网段时默认按 192.168.1.0/24 规划各设备地址。
6. 设备数量控制在 1~12 台；拓扑要贴近真实场景。
7. **架构质量（硬性规则）**：规模>=4 台网络设备时优先三层架构——接入交换机上联核心/汇聚交换机，核心再连接防火墙/路由器等边界设备，**接入层不要直连边界设备**。
8. **内网主机规则（必须遵守）**：PC/Server 等内网主机**只能连接交换机**（接入或核心），**绝不允许直连 ISP/出口路由器**（除非用户明确表示某主机是外网测试机）；"PC" 命名的设备一律视为内网员工电脑。
9. **冗余规则（硬性）**：存在多台接入交换机 + 核心交换机时，每台接入交换机必须**直接**上联核心（禁止接入交换机之间互连，**不得形成 SW1-SW2-Core 三角形环路**）；高可用 = 每台接入交换机用**两根线**分别连到核心（双上行，可配 EtherChannel/STP 防环）。
10. 中型公司场景：**Server 必须保留**（用户明确要求时不得省略，SRV1 连到核心交换机，提供 DHCP/DNS）；可选增强：防火墙第三个接口挂 1 台 DMZ 服务器（对外服务）。
11. **布线示例（中型公司标准）**：接入交换机各 2 根线到核心（SW1: Fa0/23、Fa0/24 → CoreSW: Fa0/1、Fa0/2；SW2: Fa0/23、Fa0/24 → CoreSW: Fa0/3、Fa0/4）；核心到防火墙 1 根（CoreSW: Fa0/5 → FW1: Fa0/0）；防火墙到 ISP 1 根（FW1: Fa0/1 → ISP1: Fa0/0）；每台 PC 1 根到接入交换机（PC1/PC2 → SW1: Fa0/1、Fa0/2；PC3/PC4 → SW2: Fa0/1、Fa0/2）；Server 1 根到核心（SRV1: Fa0 → CoreSW: Fa0/6）。接入交换机之间禁止连线。
12. **用户没说的"必需件"也要补上（合理推测，硬性）**：用户通常只描述"要能上网/内网互通/自动分配 IP"，你必须把这些意图**翻译成具体配置**，不能只搭壳子：
    - 提到"自动分配 IP / DHCP / 员工电脑能上网" → 必须在**三层设备**（核心交换机或内网路由器）的 config 里写完整 DHCP 地址池：
      `ip dhcp excluded-address <网关>`、`ip dhcp pool <名字>`、`network <网段> <掩码>`、`default-router <网关>`、`dns-server <DNS>`、`exit`；
    - 每个**终端所在的 VLAN** 都要有池，池的网关与 `interface VlanN` 的地址**必须一致**；
    - 若用户提到用服务器做 DHCP/DNS（或拓扑里有 Server），还要在每个终端 VLAN 的 SVI 下写 `ip helper-address <服务器IP>`；
    - 出口/ISP 路由器要有 `interface Loopback0`（模拟公网地址，如 8.8.8.8/32）与默认路由。
13. 输出必须完整、可执行，不追问。"""

TOPO_GEN_SYSTEM_PROMPT = TOPO_GEN_SYSTEM_PROMPT.replace("__MODEL_VOCAB__", _model_vocab_text())
TOPO_GEN_SYSTEM_PROMPT = TOPO_GEN_SYSTEM_PROMPT.replace(
    "__TYPE_VOCAB__",
    " / ".join(f"{cls.prompt_role}（{key}）" for key, cls in capabilities.DEVICE_CLASSES.items()),
)
TOPO_GEN_SYSTEM_PROMPT = TOPO_GEN_SYSTEM_PROMPT.replace("__PORT_SCHEME__", _port_scheme_text())
TOPO_GEN_SYSTEM_PROMPT = TOPO_GEN_SYSTEM_PROMPT.replace(
    "__CABLE_VOCAB__", capabilities.cable_vocabulary_for_prompt()
)


# 端口命名约定校验（自动修正到该类型默认端口）
#
# **第十三轮修正：改为"按模板实际端口"校验**（用户扩充设备库时发现）。
# 原先这里硬编码 `switch` 只认 `FastEthernet0/1..24`，而实测：
#   * 现有 6 个模板里，`2960-24TT` 与 `3560-24PS` **本来就有 2 个千兆口**
#     （`eCopperGigabitEthernet`）—— 却被白名单排除，模型写 `Gi0/1` 会被
#     "修正"成 `Fa0/1`，**用户明明有千兆口却用不了**，还多一条误导性警告；
#   * 用户在设备库里给的 23 个型号中 **11 个含千兆口**（2901/2911/ISR4321/
#     ISR4331/1941/3650-24PS/2950T-24/IE-2000/819HGW/829/CGR1240），
#     这些设备在 CPT 画布上**只有千兆口**，硬编码白名单会让它们一个口都用不了。
#
# 关于"千兆会导致 CPT Incompatible"的旧注释：那是**未经实证的照抄**。
# 查证结果：CON-03 实测的 Incompatible 原因是**自闭合空元素**（`<A/>`），
# 与端口类型无关；`spec_contract.py` 一直把 `Gi0/1`/`GigabitEthernet0/1`
# 当合法端口做归一与查重（有专门用例）；README 自己也写着"Incompatible 通常意味着
# 使用了**未经实证**的格式取值"。因此这里放开**铜缆**千兆口；
# **光纤口与无线口仍不支持**（骨架的电缆模板只有铜缆直通，那才是真正的未知项）。
#
# **第十四轮：四处端口表合并成"从 capabilities 派生"**。
# 扩充设备库时要加防火墙/AP/WLC/集线器等 6 个新类别，若照旧手写，`_PORT_SYNTAX`、
# `_PORT_OK`、`_PORT_DEFAULT`、`_PORT_MAX` 会各长一份平行清单——四份不同步就是
# 四类新 bug（第十三轮已经因为"语法表 vs 范围表"混用砍掉过 3650 的 4 个口）。
# 现在四张表全部由 `capabilities.DEVICE_CLASSES` 生成，新增类别只需改一处。
#: **语法**校验（端口名的书写形式是否合法）——**不含**"这一型号有没有这么多口"。
#: 范围由 :func:`_fix_port` 依据模板（型号已知）或该类别的 `fallback_max`（未知）裁定，
#: 这样 28 口的 3650-24PS 不会被"24 口"的兜底上限砍掉端口。
#:
#: （第十四轮删除了原先手写的 4 条正则，改为下方由 capabilities 派生。）
def _shape_pattern(cls: capabilities.DeviceClass) -> re.Pattern[str]:
    """端口名**形状**正则（不含数量上界）。

    委托 :func:`capabilities.interface_pattern`——形状规则只该有一份，
    否则"读回时认不认这个名字"与"校验时认不认"会各说各话。
    `{n}` 展开成 `\\d{1,3}`，天然挡住 `"9"*400000` 这类超长数字串
    （对抗式复核 A4 关心的 O(n^2) 整数转换），位数上限另有 3 位预检。
    """
    return capabilities.interface_pattern(cls)


def _range_pattern(cls: capabilities.DeviceClass) -> re.Pattern[str]:
    """端口名形状 + **数量上界**正则（无型号时的兜底白名单）。

    `fallback_max` 为 `None` 时等价于 :func:`_shape_pattern`。
    """
    if cls.fallback_max is None:
        return _shape_pattern(cls)
    prefixes = "|".join(sorted(set(capabilities.LINK_ELECTRICAL_PREFIX.values())))
    lo, hi = cls.first_index, cls.first_index + cls.fallback_max - 1
    body = re.escape(cls.interface).replace(r"\{prefix\}", f"(?:{prefixes})")
    if hi <= 9:
        rng = f"[{lo}-{hi}]"
    elif lo == 0:
        rng = r"(?:[0-9]|1[0-9]|2[0-4])" if hi >= 24 else rf"(?:[0-9]|1[0-{hi - 10}])"
    else:
        rng = r"(?:[1-9]|1[0-9]|2[0-4])" if hi >= 24 else rf"(?:[1-9]|1[0-{hi - 10}])"
    # `{prefix}0` 这种主机命名式没有 `{n}`，替换不生效即为形状本身。
    body = body.replace(r"\{n\}", rng)
    if r"\{" in body:  # 命名式里还有别的占位符 → 退回形状匹配，不能编一个错正则
        return _shape_pattern(cls)
    return re.compile(rf"^{body}$")


#: 各类别的命名式正则（与 `capabilities.DEVICE_CLASSES` 一一对应，自动派生）。
#: 第十四轮起不再手写：新增一个设备类别只需在 capabilities 里加一行。
_PORT_SYNTAX: dict[str, re.Pattern] = {
    key: _shape_pattern(cls) for key, cls in capabilities.DEVICE_CLASSES.items()
}

#: 兜底白名单：**无型号可用时**按经典规模判定（2960 类 24 口）。
_PORT_OK: dict[str, re.Pattern] = {
    key: _range_pattern(cls) for key, cls in capabilities.DEVICE_CLASSES.items()
}

#: 无型号可用时的默认端口。
_PORT_DEFAULT: dict[str, str] = {
    key: cls.default_port for key, cls in capabilities.DEVICE_CLASSES.items()
}

#: 兜底端口上限（**仅无型号时**）：交换机 24 口、路由器 2 个百兆口、防火墙 8 口…
#: 型号已知时以**模板实际端口数**为准，不吃这个上限（28 口的 3650 照样能用）。
_PORT_MAX: dict[str, int | None] = {
    key: cls.fallback_max for key, cls in capabilities.DEVICE_CLASSES.items()
}

#: `_PORT_MAX` 的整数兜底：`None`（不设上限）时按 48 夹，
#: 免得 `_fix_port` 里出现 `min(n, None)` 这种类型错误。
_PORT_MAX_CLAMP = 48


def _port_max_of(device_type: str) -> int:
    """该类别在**无型号**时的端口数上限（`None` 视为 48）。"""
    return _PORT_MAX.get(device_type) or _PORT_MAX_CLAMP


def _device_model_index() -> dict[str, list[str]]:
    """``{型号小写: [端口名…]}``——模板银行里每个型号的真实端口清单（进程内缓存）。

    端口名从模板的 ``PORT/TYPE``（电气类型）**推导**而来，因为 CPT 的模板里
    ``<PORT>`` 并不存端口名（实测：`2960-24TT.xml` 有 26 个 `<PORT>` 却只有 3 个
    `<NAME>`，且那些 NAME 是 `flash:`/IOS 镜像名）。推导规则**复用**
    :func:`topology_reader._derive_port_name`——那是项目读取真实 `.pkt` 时一直在用的
    同一套规则，不另写一份，免得"写盘用的端口名"与"读回时的端口名"不一致。
    """
    global _MODEL_PORTS_CACHE
    if _MODEL_PORTS_CACHE is not None:
        return _MODEL_PORTS_CACHE

    from . import topology_reader  # 延迟导入：避免与读取层形成导入环

    cache: dict[str, list[str]] = {}
    templates_dir = paths.templates_dir()
    try:
        entries = sorted(os.listdir(templates_dir))
    except OSError:
        entries = []
    for fn in entries:
        if not fn.lower().endswith(".xml"):
            continue
        try:
            root = ET.parse(os.path.join(templates_dir, fn)).getroot()
        except Exception:  # 坏模板不该拖垮端口校验
            continue
        t = root.find("./ENGINE/TYPE")
        if t is None:
            continue
        model = (t.get("model") or "").strip().lower()
        dtype = (t.text or "").strip()
        if not model:
            continue
        # 端口电气类型（与下面 names 一一对应）
        elecs: list[str] = []
        for port in root.iter("PORT"):
            ptype_el = port.find("TYPE")
            elecs.append((ptype_el.text or "").strip() if ptype_el is not None else "")
        # **实测端口名优先**：有些型号的名字根本推不出来（Modem 叫 `Port 0`、
        # Splitter 叫 `Coaxial0`、Switch-PT 的光纤口是 `FastEthernet4/1`、
        # 1841 的串口是三段式 `Serial0/0/0`），只能以实测为准。
        # 见 `capabilities.MODEL_PORT_NAMES` 的说明。
        measured = capabilities.model_port_names(model)
        if measured:
            pairs = [
                (measured[i] if i < len(measured) else "", elecs[i]) for i in range(len(elecs))
            ]
            # 按**电气类型**筛掉不是链路端点的口（无线/蓝牙/空槽）。
            #
            # 判据用 `is_link_endpoint` 而不是 `electrical_prefix`：同轴（`eCopperCoaxial`）
            # 与电话（`eModem`）**不在**前缀表里（骨架本来就没有对应电缆模板），
            # 但用户实测样本证明它们现在真的能连——它们属于"有实测名的介质"，
            # 不能因为没有电缆模板就被当成"不是端点"。
            usable = [n for n, e in pairs if n and capabilities.is_link_endpoint(e, measured=True)]
            if usable:
                cache.setdefault(model, usable)
            continue
        counter: dict[str, int] = {}
        names: list[str] = []
        for e in elecs:
            name = topology_reader._derive_port_name(dtype, e, counter)
            if name:  # 非链路端点（无线/蓝牙/同轴/空槽）已被推导层判空
                names.append(name)
        # 只保留"可作为链路端点"的端口。用**语法**正则而不是 `_PORT_OK`：后者带
        # `fallback_max` 上界，会把 28 口的 3650-24PS 砍成 24 个口
        # （这个错是第十三轮用例抓出来的）。
        #
        # 第十四轮修正：这里原先直接拿**原始**类型名查表（`_PORT_SYNTAX.get(dtype)`），
        # 而表里的键是**规范类别**（`switch`/`router`/…）。于是 `MultiLayerSwitch`
        # 查不到 → `ok is None` → 过滤被跳过。本轮 `_derive_port_name` 已经保证
        # 只产出合法名，所以不是活 bug，但"查不到就不过滤"是错的默认行为，
        # 改为先归一成类别再查。
        cls_key = capabilities.classify(dtype)
        ok = _PORT_SYNTAX.get(cls_key) if cls_key else None
        usable = [n for n in names if ok is None or ok.match(n)]
        if usable:
            cache.setdefault(model, usable)
    _MODEL_PORTS_CACHE = cache
    return cache


#: 型号 -> 端口清单的进程内缓存（模板银行在运行期不变）
_MODEL_PORTS_CACHE: dict[str, list[str]] | None = None


def template_ports(device_type: str, model: str | None) -> list[str]:
    """该型号模板里**真实存在**的端口名（拿不到就返回空列表）。

    这是"端口校验以模板为准"的数据来源：模型写 `Gi0/2` 时，我们查的是
    "这台设备的模板里到底有没有这个口"，而不是"我们允许不允许千兆"。
    """
    if not model:
        return []
    ports = _device_model_index().get(str(model).strip().lower(), [])
    if not ports:
        return []
    # **实测端口名不过滤**：`MODEL_PORT_NAMES` 里的名字来自真实 `.pkt`（如 `Port 0`、
    # `Coaxial0`、`FastEthernet4/1`），它们本来就**不符合**我们的语法正则——
    # 语法正则是"推导出来的名字长什么样"的约束，不该反过来否定实测事实。
    if capabilities.model_port_names(model):
        return list(ports)
    # 按**规范类别**过滤掉不该参与链路的口（例如主机的蓝牙/无线口）。
    # 归一化不可省：调用方传进来的可能是 `MultiLayerSwitch`/`multilayer-switch`
    # 这类原始写法，而表的键是 `switch`。
    cls_key = _normalize_device_type(device_type)
    ok = _PORT_SYNTAX.get(cls_key)
    if ok is None:
        return ports
    return [p for p in ports if ok.match(p)]


def _normalize_device_type(device_type: str) -> str:
    """把设备类型压成端口校验表的键：`MultiLayerSwitch`/`ASA` → `switch`/`firewall`。

    第十四轮起委托 :func:`capabilities.classify`——那是"CPT 类型 → 规范类别"的
    唯一真源。空类型返回空串（而不是硬塞一个 `pc`），调用方据此走"无类别"分支。
    """
    return capabilities.classify(device_type) or ""


def default_port_for(device_type: str, model: str | None = None) -> str:
    """该 (类型, 型号) 的默认端口：**优先用模板里第一个可用口**。

    为什么不能继续硬编码：模块化路由器（2901/ISR4321 等）在 CPT 画布上
    **只有 GigabitEthernet**，硬编码 `FastEthernet0/0` 会给出一个不存在的口。
    防火墙（ASA 5505 的 `Ethernet0/0`）、集线器（`Ethernet0/1`）同理。
    """
    dtype = _normalize_device_type(device_type)
    ports = template_ports(dtype, model)
    if ports:
        return ports[0]
    # 类别不认识时也要先按型号取模板端口（`template_ports` 不依赖类别）；
    # 取不到才退回通用主机口。顺序不能颠倒，否则一个没登记过类别、
    # 但模板里有 `GigabitEthernet0/0` 的型号会被硬塞 `FastEthernet0`。
    if not dtype and model:
        raw = _device_model_index().get(str(model).strip().lower(), [])
        if raw:
            return raw[0]
    return _PORT_DEFAULT.get(dtype) or _PORT_DEFAULT["pc"]


def _fix_port(device_type: str, port: str, model: str | None = None) -> tuple[str, str | None]:
    """校验端口名；不合法则修正为**该型号真实的**第一个可用端口并返回警告。

    判据顺序（第十三轮起）：
      1. 该端口在**这台设备型号的模板里真实存在** → 直接用（这是最强判据：模板
         来自真实 CPT 8.2，端口名与画布完全一致）；
      2. 否则看命名的类型是否合法 → 用该型号的第一个真实端口替换并告知；
      3. 型号取不到（模板缺失）→ 退回按类型默认。

    边界（对抗式复核 A7 保留）：交换机端口号必须是 **1..48**。原实现只有上界
    ``min(n, 24)``，于是 ``FastEthernet0/0`` 会被"修正"成它自己，并带着
    "已修正"的提示原样写进 `.pkt` —— 该端口在 2960 上并不存在。
    """
    port = (port or "").strip()
    device_type = _normalize_device_type(device_type)
    fallback = default_port_for(device_type, model)
    if not port:
        return fallback, f"端口为空，已改为 {fallback}"
    real = template_ports(device_type, model)
    if real:
        # 归一化比较（大小写 + 空白 + 族名缩写 Gi/Fa/Se…），与 spec_contract 的口径一致，
        # 免得"模型写 Gi0/1、模板里写 GigabitEthernet0/1"被误判成不存在。
        want = spec_contract.normalize_port(port).lower()
        for r in real:
            if spec_contract.normalize_port(r).lower() == want:
                if r != port:
                    return r, f"端口 {port} 已归一为 {r}"
                return r, None
        # 不在模板里：可能是"类型对但编号超范围"（如 Fa0/99）
        m = re.match(r"^(?:FastEthernet|GigabitEthernet)0/(\d+)$", port, re.IGNORECASE)
        if m and device_type == "switch":
            digits = m.group(1)
            # 位数预检：不做 int() 于超长数字串（Python 3.10 上大整数转换是 O(n^2)，
            # 一个 4 MB 的 "9"*4000000 可让线程空转一分钟以上——对抗式复核 A4）
            if len(digits) > 3:
                return fallback, f"端口 {port} 超出范围，已修正为 {fallback}"
            n = min(max(int(digits), 1), _port_max_of("switch"))
            family = "GigabitEthernet" if port.lower().startswith("gigabit") else "FastEthernet"
            cand = f"{family}0/{n}"
            if any(x.lower() == cand.lower() for x in real):
                return cand, f"端口 {port} 超出范围，已修正为 {cand}"
            return fallback, f"端口 {port} 在该型号上不存在，已修正为 {fallback}"
        # **有模板但端口不在模板里**：必须替换成真实存在的口，绝不能原样放过。
        #
        # 第十五轮实测的严重缺陷（用户报"文件打不开"）：给 2811（模板里**只有 2 个
        # FastEthernet、没有串口**）写链路 `Serial0/0/0`，`real` 非空、循环没命中，
        # 于是直接 `return fallback, ...` —— 而 `fallback` 是 `default_port_for()`，
        # 它返回的又是**被请求的那个串口名**（因为串口语法合法）。结果链路指向一个
        # **根本不存在的端口**，CPT 直接报 "not compatible with this version"、
        # 画布空白。教训：`fallback` 在"型号已知"时不是安全值，它可能就是错的入参本身。
        #
        # 修正策略**按端口族**：优先换成本型号里**同族**的真实端口（要串口就给串口），
        # 没有同族才退到第一个真实端口。这样"串口写错编号"能被救回来，
        # 而"这台设备压根没有串口"才降级——两种情况都要给出看得懂的告警。
        family_m = re.match(r"^([A-Za-z]+)", port)
        family_want = (family_m.group(1) if family_m else "").lower()
        same_family = [x for x in real if x.lower().startswith(family_want)] if family_want else []
        if same_family:
            return (
                same_family[0],
                f"端口 {port} 在该型号（{model}）上不存在，已改用同族的 {same_family[0]}",
            )
        return (
            fallback,
            f"端口 {port} 在该型号（{model}）上不存在（该型号没有此类端口），已改用 {fallback}",
        )
    # 型号/模板取不到：退回按类型判命名。
    # 兜底正则的上界就是该类别的 `fallback_max`，因此还要再夹一次整数——
    # `Fa0/99` 在这里会被夹到 `/24`，而不是因为"看起来像端口"就原样写进 `.pkt`
    # （第二轮复核 A7 的语义：端口必须真实存在）。
    #
    # 第十四轮：`device_type` 由 `_normalize_device_type` 归一，新增类别
    # （firewall/wlc/ap/…）自动进入这条路径；`_port_max_of` 对不设上限的类别
    # 返回 48，避免出现 `min(n, None)`。
    m = re.match(r"^(FastEthernet|GigabitEthernet)0/(\d+)$", port, re.IGNORECASE)
    if m and device_type in ("switch", "router"):
        digits = m.group(2)
        # 位数预检：不做 int() 于超长数字串（Python 3.10 上大整数转换是 O(n^2)，
        # 一个 4 MB 的 "9"*4000000 可让线程空转一分钟以上——对抗式复核 A4）
        if len(digits) > 3:
            return fallback, f"端口 {port} 超出范围，已修正为 {fallback}"
        lo = 1 if device_type == "switch" else 0
        value = int(digits)
        n = min(max(value, lo), _port_max_of(device_type))
        family = m.group(1)
        cand = f"{family}0/{n}"
        if cand != port:
            # 两种情形都会到这里，提示语要区分开（一个只是写法不标准，一个是真超范围）：
            #   ① `FastEthernet0/01` → `/1`：口是存在的，纯写法问题
            #   ② `FastEthernet0/99` → `/24`：超范围，夹到上限
            reason = "已归一为" if value == n else "超出范围，已修正为"
            return cand, f"端口 {port} {reason} {cand}"
        return port, None
    if _PORT_OK.get(device_type) and _PORT_OK[device_type].match(port):
        return port, None
    # 类别不认识（空类型或没登记过的类型）：默认口通用化为 `FastEthernet0`，
    # 沿用旧实现给 `pc` 的那条兜底——比返回 `""` 安全（空端口名会写进 `.pkt`）。
    return fallback, f"端口 {port!r} 不符合 {device_type or '该'} 类别命名约定，已改为 {fallback}"


def generate_topology_spec(
    user_text: str,
    config: dict[str, str] | None = None,
    timeout: int = 180,
    max_tokens: int = 8192,
) -> dict[str, Any]:
    """自然语言 -> 拓扑规格 JSON（供 topology_builder 生成 .pkt）。

    Returns:
        {"devices": [...], "links": [...], "warnings": [str]}
    """
    cfg = config or load_config()
    data = _chat_json(
        [
            {"role": "system", "content": TOPO_GEN_SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
        ],
        cfg,
        timeout,
        max_tokens=max_tokens,
    )

    devices = data.get("devices")
    links = data.get("links")
    if not isinstance(devices, list) or not devices:
        raise RuntimeError("模型输出缺少 devices 列表")
    if not isinstance(links, list):
        raise RuntimeError("模型输出缺少 links 列表")

    warnings: list[str] = []
    names = [str(d.get("name", "")).strip() for d in devices]
    blank = [f"devices[{i}]" for i, n in enumerate(names) if not n]
    seen: set[str] = set()
    duplicated: list[str] = []
    for name in names:
        if name and name in seen and name not in duplicated:
            duplicated.append(name)
        seen.add(name)
    if blank or duplicated:
        detail = []
        if blank:
            detail.append(f"设备名为空：{', '.join(blank)}")
        if duplicated:
            detail.append(f"设备名重复：{', '.join(duplicated)}")
        # 定位信息与 spec_contract 的 devices[i] 风格保持一致，
        # 这样"模型返回的畸形 spec"与"外部传入的畸形 spec"报错口径相同。
        raise RuntimeError(f"模型输出的设备名非法（{'；'.join(detail)}）")
    type_of = dict(
        zip(names, [str(d.get("type", "")).strip().lower() for d in devices], strict=False)
    )
    # 端口校验要按**该设备的型号**查模板（第十三轮）：模块化路由器在画布上只有千兆口、
    # 交换机的千兆口数量随型号而异，硬编码端口表会把合法端口"修正"掉。
    model_of = {
        str(d.get("name", "")).strip(): (
            str(d.get("model")).strip() if d.get("model") is not None else None
        )
        for d in devices
    }
    for i, (n, t) in enumerate(type_of.items()):
        # 第十四轮把设备类别扩到 10 类，这里的白名单也要跟上——否则离线解析路径下
        # `type="firewall"` 会被判成"不受支持"而整份 spec 生成失败。
        # 用 `capabilities.device_class` 判定，与提示词/构建层同一份真源。
        if capabilities.device_class(t) is None:
            raise RuntimeError(
                f"devices[{i}].type={t!r} 不受支持（设备 {n}；可选："
                f"{'/'.join(capabilities.DEVICE_CLASSES)}）"
            )

    clean_links: list[dict[str, Any]] = []
    for link in links:
        src, dst = link.get("src", "").strip(), link.get("dst", "").strip()
        if src not in type_of or dst not in type_of:
            warnings.append(f"连接引用了不存在的设备，已跳过: {src} -> {dst}")
            continue
        src_port, w1 = _fix_port(type_of[src], link.get("src_port", ""), model_of.get(src))
        dst_port, w2 = _fix_port(type_of[dst], link.get("dst_port", ""), model_of.get(dst))
        if w1:
            warnings.append(f"{src}: {w1}")
        if w2:
            warnings.append(f"{dst}: {w2}")
        # **第十五轮修的缺陷**：原实现只写回 4 个字段，把 `cable`/`dce` 悄悄丢掉了。
        # 后果很隐蔽：模型按提示词写了 `"cable": "cross"`，经本函数后变成直通线，
        # 用户看到的是"我要的交叉线没生效"，而且**没有任何告警**。
        clean: dict[str, Any] = {
            "src": src,
            "src_port": src_port,
            "dst": dst,
            "dst_port": dst_port,
        }
        cable = capabilities.normalize_cable(link.get("cable"))
        if cable:
            clean["cable"] = cable
        elif link.get("cable"):
            warnings.append(
                f"{src} -> {dst}: 连接方式 {link.get('cable')!r} 不认识，已按铜缆直通线处理"
                f"（可选：{'/'.join(capabilities.CABLE_METHODS)}）"
            )
        if link.get("dce") in ("src", "dst"):
            clean["dce"] = link["dce"]
        clean_links.append(clean)
    # **归一化 type 后再返回**（第三轮复核 A5）：校验层用 ``strip().lower()`` 判定，
    # 但原实现把**原始** devices 原样返回，于是 ``type="Switch"``/``" pc"`` 一路传到
    # 下游 —— ``has_template`` 按原文查模板表失败 → 设备被"缺少模板"静默丢弃，
    # 且告警把原因错误归因为"缺模板"。这里统一成规范值，让"通过校验"与"能被使用"
    # 是同一个条件。model 同理去掉首尾空白（模板按子串匹配，空白会破坏命中）。
    normalized: list[dict[str, Any]] = []
    for dev in devices:
        fixed = dict(dev)
        fixed["name"] = str(dev.get("name", "")).strip()
        fixed["type"] = str(dev.get("type", "")).strip().lower()
        if isinstance(fixed.get("model"), str):
            fixed["model"] = fixed["model"].strip()
        normalized.append(fixed)

    return {"devices": normalized, "links": clean_links, "warnings": warnings}
