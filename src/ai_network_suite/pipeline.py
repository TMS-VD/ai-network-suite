"""业务管线：把两条核心流程收敛为**单一实现**。

为什么需要本模块
----------------
评估发现"生成拓扑"的完整业务序列在 ``main.py`` 与 ``gui_app.py`` 中**各写了一遍**
（评估缺陷 F-13）::

    generate_topology_spec → sanitize_topology → has_template/drop_devices
    → build_pkt → check_topology_quality

任何业务调整都必须记得改两处，漏改一处就会造成 CLI 与 GUI 行为不一致。
本模块是唯一实现，CLI 与 GUI 都只做"取参数 → 调管线 → 展示结果"。

设计要点
--------
* **不依赖界面**：管线只做业务与 IO，不导入 tkinter，因此可独立单测。
* **进度回调**：通过 ``progress`` 回调上报阶段（GUI 用它更新状态文本，
  CLI 用它打印），管线自身不关心如何展示。
* **异常交给调用方**：不吞异常，由 CLI/GUI 各自决定如何呈现（GUI 需要把异常
  投回主线程队列，CLI 需要打印中文提示）——因此畸形 spec 也一律抛
  ``SpecValidationError``（``ValueError`` 子类），消息带 ``devices[i]`` 定位。
* **入参不被修改**：入口先做结构契约校验，再对 spec 深拷贝后交给
  ``sanitize_topology``（该函数本身也已改为不改写入参，深拷贝是双保险）。
"""

from __future__ import annotations

import contextlib
import copy
import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import (
    config_completion,
    layout,
    nlp_parser,
    spec_contract,
    topology_builder,
    topology_quality,
    topology_reader,
)

__all__ = ["ConfigsResult", "TopologyResult", "generate_configs", "generate_topology"]

_log = logging.getLogger(__name__)

ProgressFn = Callable[[str], None]


def _noop(_message: str) -> None:
    """默认进度回调（什么也不做）。"""


def _validated_config(config: Any) -> dict[str, str]:
    """校验 API 配置的形状，把裸异常收敛成带原因的中文错误。

    对抗式复核 A13：``generate_topology(..., config={"api_key": "x"})`` 会抛
    ``KeyError: 'api_base'``；``config=[1, 2]`` 会抛 ``AttributeError``——
    而本项目对外的承诺是"畸形输入一律给出带定位信息的中文异常"。
    """
    if not isinstance(config, dict):
        raise ValueError(
            f"API 配置必须是字典（映射），实际是 {type(config).__name__}。"
            "请传入 {'api_base': ..., 'api_key': ..., 'model': ...}"
        )
    cfg = {k: v for k, v in config.items() if isinstance(k, str)}
    if cfg.get("api_base") is None and cfg.get("api_key"):
        raise ValueError("API 配置缺少 api_base（服务地址），例如 https://api.deepseek.com/v1")
    return cfg


def _verify_written_pkt(spec: dict[str, Any], out_path: str) -> None:
    """写盘后把 ``.pkt`` 解密回读，核对设备/链路数量；不一致就删掉产物并报错。

    Raises:
        RuntimeError: 产物无法解密回读，或设备/链路数量与规格不符。
    """
    try:
        verified = topology_builder.verify_pkt(out_path)
    except Exception as exc:
        with contextlib.suppress(OSError):
            os.remove(out_path)
        raise RuntimeError(
            f"生成的 .pkt 无法通过自校验（回读失败：{exc}）。已删除该产物——"
            "这通常意味着设备名/配置里含 XML 非法字符，请检查后重试。"
        ) from exc
    want_devices = len(spec.get("devices") or [])
    want_links = len(spec.get("links") or [])
    got_devices = len(verified.get("devices") or [])
    got_links = len(verified.get("links") or [])
    if got_devices != want_devices or got_links != want_links:
        with contextlib.suppress(OSError):
            os.remove(out_path)
        raise RuntimeError(
            "生成的 .pkt 自校验不一致："
            f"规格 {want_devices} 设备 / {want_links} 链路，回读 {got_devices} 设备 / "
            f"{got_links} 链路。已删除该产物，请检查规格后重试。"
        )


@dataclass
class TopologyResult:
    """① 生成拓扑的结果。"""

    out_path: str
    spec: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    quality: list[str] = field(default_factory=list)
    missing_devices: list[str] = field(default_factory=list)

    def summary_lines(self) -> list[str]:
        """生成人类可读的结果说明（CLI/GUI 共用同一份文案）。"""
        lines = ["【拓扑生成成功】", f"已生成: {os.path.abspath(self.out_path)}"]
        if self.missing_devices:
            lines.append(f"[提示] 已跳过缺少模板的设备: {', '.join(self.missing_devices)}")
        for w in self.warnings:
            lines.append(f"[提示] {w}")
        if self.quality:
            lines += ["", "【架构质量建议】"]
            lines += [f"  - {q}" for q in self.quality]
        lines += [
            "",
            "【拓扑规格 JSON】",
            json.dumps(
                {k: v for k, v in self.spec.items() if k != "warnings"},
                ensure_ascii=False,
                indent=2,
            ),
        ]
        lines += [
            "",
            "【下一步】在 Cisco Packet Tracer 中打开该 .pkt，即可看到分层布局的拓扑与已注入的设备配置。",
        ]
        return lines


@dataclass
class ConfigsResult:
    """② 生成配置的结果。"""

    data: dict[str, Any]
    summary: str
    devices: list[dict[str, Any]]
    warnings: list[str] = field(default_factory=list)


def generate_topology(
    user_text: str,
    out_path: str,
    *,
    config: dict[str, str] | None = None,
    layout_options: layout.LayoutOptions | None = None,
    progress: ProgressFn | None = None,
) -> TopologyResult:
    """自然语言 → 带配置的 ``.pkt``（完整流程，含确定性兜底与质量检查）。

    Args:
        user_text: 用户的自然语言需求。
        out_path: 输出 ``.pkt`` 路径。
        config: API 配置；缺省时由 :func:`nlp_parser.load_config` 解析。
        layout_options: 布局参数（策略/间距）。
        progress: 阶段回调，用于更新界面状态或打印进度。

    Returns:
        :class:`TopologyResult`

    Raises:
        RuntimeError: 未配置 API Key，或**模型输出**不可用（缺少 `devices`/`links`、
            设备名为空或重复、`type` 不在 switch/router/pc/server 之内）。这些
            报错都带 `devices[i]` 定位信息。
        ValueError: 进入构建阶段前的**规格契约**校验失败（`:func:`spec_contract.validate_spec``），
            消息形如 `devices[1].type 缺失 …`。与上面的 RuntimeError 区分开：
            前者是"模型给了不可用的东西"，后者是"规格本身不满足契约"。
        Exception: LLM 调用或构建失败（由调用方决定如何呈现）。
    """
    report = progress or _noop
    cfg = _validated_config(config or nlp_parser.load_config())
    if not cfg.get("api_key"):
        raise RuntimeError("未配置 DEEPSEEK_API_KEY（请在 .env 或 config.json 中设置）")

    report("调用 LLM 生成拓扑规格…")
    spec = nlp_parser.generate_topology_spec(user_text, config=cfg)
    # 不信任上游返回值：即使 nlp_parser 自己已校验，也在此再校验一次结构契约。
    # 目的不是"防 nlp_parser"，而是保证**管线入口**对畸形 spec 的失败方式是
    # 带定位信息的 ValueError，而不是裸 KeyError/AttributeError（对抗式复核 B-3），
    # 这样 GUI/CLI 才能把可读信息直接展示给用户。
    spec_contract.validate_spec(spec, require_type=True)
    # sanitize_topology 现在返回新字典（不再原地改写入参）；这里的深拷贝保留为
    # 双保险，使管线对"上游是否共享对象"完全不敏感。
    spec = topology_quality.sanitize_topology(copy.deepcopy(spec))

    # 「必需件」确定性补全（能力测试的结论）：结构性要求提示词能保证，但"用户没说的
    # 必需件"（DHCP 池 / ip helper / Server 静态地址 / 出口 Loopback）实测三档全缺，
    # 连明确写了"要有 DHCP 与 DNS"的专业提示词都没落地。这里不指望提示词，直接补，
    # 并把"补了什么"作为 warning 告知用户（可解释、可审计）。
    spec = config_completion.complete_spec_configs(spec)

    # 无模板设备类型优雅降级：跳过并向用户说明如何补齐模板。
    # 必须把 model 一起传进去——只按 type 判断会漏判"型号不在银行里"的情况，
    # 使本该跳过的设备在后续取模板时直接抛错（对抗式验证发现的缺陷）。
    missing = [
        d["name"]
        for d in spec["devices"]
        if not topology_builder.has_template(d["type"], d.get("model"))
    ]
    if missing:
        types = {d["name"]: d["type"] for d in spec["devices"]}
        spec = topology_builder.drop_devices(spec, missing)
        spec.setdefault("warnings", []).append(
            f"以下设备因缺少模板已跳过: {', '.join(f'{n}({types[n]})' for n in missing)}；"
            "可用 collect_templates.py 从真实 CPT 8.2 文件导入对应型号模板后重新生成"
        )

    report("构建并加密 .pkt…")
    # 默认路由先写回 **spec**，再交给 builder：否则 builder 只在 XML 里补这一行，
    # 而界面上显示/导出的「拓扑规格 JSON」用的还是注入前的 spec——用户照导出文本
    # 核对会以为少了一行（用户实测：配置文档.txt 里 ISP1 9 行、.pkt 里 10 行）。
    # builder 侧的同名注入保留为幂等双保险。
    injected = topology_builder.inject_isp_default_route(spec, spec.get("links") or [])
    if injected:
        _log.info("已为出口设备补默认路由：%s", "、".join(injected))
    topology_builder.build_pkt(spec, out_path=out_path, layout_options=layout_options)

    # 写盘后**自校验**：把刚生成的 .pkt 解密回读，确认设备数与链路数一致。
    # 为什么必要（第三轮复核 A8）：设备名里若混进 XML 非法控制字符，写盘会成功、
    # 而解回来直接 "not well-formed" —— 产品路径此前不做回读，于是报"生成成功"
    # 却给出一个 CPT 打不开的 .pkt。这里宁可自曝其丑：删掉坏产物并报错。
    _verify_written_pkt(spec, out_path)

    quality = topology_quality.check_topology_quality(spec)
    _log.info(
        "拓扑生成完成：%d 设备 / %d 链路 → %s（质量建议 %d 条）",
        len(spec.get("devices") or []),
        len(spec.get("links") or []),
        out_path,
        len(quality),
    )
    return TopologyResult(
        out_path=out_path,
        spec=spec,
        warnings=list(spec.get("warnings") or []),
        quality=quality,
        missing_devices=missing,
    )


def generate_configs(
    topo_path: str,
    user_text: str,
    *,
    config: dict[str, str] | None = None,
    progress: ProgressFn | None = None,
) -> ConfigsResult:
    """读取拓扑 → 为每台设备生成完整 IOS 配置。

    Args:
        topo_path: ``.pkt`` 或 ``.xml`` 拓扑文件路径。
        user_text: 配置需求描述。
        config: API 配置。
        progress: 阶段回调。

    Returns:
        :class:`ConfigsResult`
    """
    report = progress or _noop
    cfg = _validated_config(config or nlp_parser.load_config())

    report("解析拓扑文件…")
    data, summary = topology_reader.load_topology(topo_path)

    report("调用 LLM 生成逐设备配置…")
    known = [d["name"] for d in data["devices"] if d.get("configurable", True)]
    result = nlp_parser.generate_configs_from_topology(
        summary, user_text, config=cfg, known_names=known
    )
    _log.info(
        "配置生成完成：拓扑 %s → %d 台设备配置（提示 %d 条）",
        topo_path,
        len(result.get("devices") or []),
        len(result.get("warnings") or []),
    )
    return ConfigsResult(
        data=data,
        summary=summary,
        devices=list(result.get("devices") or []),
        warnings=list(result.get("warnings") or []),
    )
