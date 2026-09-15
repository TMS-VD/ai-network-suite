"""API 提供商注册表：预设 API Base 与可选模型，供 GUI 下拉选择。

设计目标（对应 UI 反馈）：
  - API Base 不让用户手动输入：选提供商即自动带出预设地址；
  - Model 随接入的 API 变化：每个提供商有对应的可选模型列表；
  - 支持 Ollama 本地模型动态拉取（/api/tags），失败时回退内置列表；
  - 提供"自定义"入口（高级用户），此时才允许手动填 Base/Model。

说明：nlp_parser 只消费 api_base/api_key/model 三个字段，
提供商注册表只负责"在 GUI 层把选择翻译成这三个字段"，不改变核心链路。
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

PROVIDER_DEFAULT = "deepseek"

# id -> {name, base, models, note}
PROVIDERS: dict[str, dict] = {
    "deepseek": {
        "name": "DeepSeek 官方",
        "base": "https://api.deepseek.com/v1",
        "models": ["deepseek-chat", "deepseek-reasoner"],
        "note": "深度求索官方 API",
    },
    "openai": {
        "name": "OpenAI",
        "base": "https://api.openai.com/v1",
        "models": ["gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "gpt-4-turbo"],
        "note": "OpenAI 官方 API",
    },
    "siliconflow": {
        "name": "硅基流动 SiliconFlow",
        "base": "https://api.siliconflow.cn/v1",
        "models": [
            "deepseek-ai/DeepSeek-V3",
            "deepseek-ai/DeepSeek-R1",
            "Qwen/Qwen2.5-72B-Instruct",
        ],
        "note": "国内聚合平台，注册送额度",
    },
    "moonshot": {
        "name": "Kimi（月之暗面）",
        "base": "https://api.moonshot.cn/v1",
        "models": ["moonshot-v1-8k", "moonshot-v1-32k", "moonshot-v1-128k"],
        "note": "Kimi 官方 API",
    },
    "zhipu": {
        "name": "智谱 GLM",
        "base": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-4-plus", "glm-4-air", "glm-4-flash"],
        "note": "智谱 AI 开放平台",
    },
    "dashscope": {
        "name": "通义千问（阿里云百炼）",
        "base": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": ["qwen-plus", "qwen-turbo", "qwen-max"],
        "note": "阿里云百炼 OpenAI 兼容模式",
    },
    "ollama": {
        "name": "Ollama 本地（免费离线）",
        "base": "http://127.0.0.1:11434/v1",
        "models": ["llama3", "llama3.2", "qwen2.5", "mistral"],
        "dynamic": True,
        "note": "本地大模型，免 API Key",
    },
    "custom": {
        "name": "自定义（高级）",
        "base": "",
        "models": [],
        "custom": True,
        "note": "手动填写 API Base 与 Model",
    },
}


def provider_ids() -> list[str]:
    return list(PROVIDERS)


def provider_names() -> list[str]:
    return [p["name"] for p in PROVIDERS.values()]


def provider_by_name(name: str) -> dict | None:
    for pid, p in PROVIDERS.items():
        if p["name"] == name:
            return {**p, "id": pid}
    return None


def provider_by_id(pid: str) -> dict | None:
    p = PROVIDERS.get(pid)
    return {**p, "id": pid} if p else None


def models_for(pid: str) -> list[str]:
    """返回某提供商的模型列表；Ollama 尝试动态拉取本地模型。"""
    p = PROVIDERS.get(pid)
    if not p:
        return []
    if p.get("dynamic"):
        fetched = _fetch_ollama_models(p["base"])
        return fetched or p["models"]
    return list(p["models"])


def infer_provider(api_base: str) -> str:
    """根据 api_base 推断提供商 id（供旧 config.json 兼容）；否则返回默认。"""
    base = (api_base or "").rstrip("/").lower()
    for pid, p in PROVIDERS.items():
        if p.get("base") and base == p["base"].rstrip("/").lower():
            return pid
    return PROVIDER_DEFAULT


def _fetch_ollama_models(openai_base: str, timeout: int = 5) -> list[str]:
    """从 Ollama /api/tags 拉取本地模型名（OpenAI 兼容基址去掉 /v1）。"""
    tags_url = openai_base.rstrip("/")
    if tags_url.endswith("/v1"):
        tags_url = tags_url[:-3]
    tags_url += "/api/tags"
    try:
        with urllib.request.urlopen(tags_url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        names = [m.get("name", "") for m in data.get("models", [])]
        return [n for n in names if n]
    except (urllib.error.URLError, OSError, json.JSONDecodeError, KeyError):
        return []
