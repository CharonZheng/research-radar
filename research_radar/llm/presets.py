"""Built-in LLM provider presets (OpenAI-compatible & native Anthropic)."""

from __future__ import annotations

from typing import Any, Dict

LLM_PRESETS: Dict[str, Dict[str, Any]] = {
    "deepseek": {
        "label": "DeepSeek",
        "protocol": "openai",
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "api_key_required": True,
        "notes": "高性价比中文/英文总结，OpenAI 兼容接口。",
    },
    "glm": {
        "label": "GLM",
        "protocol": "openai",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-plus",
        "api_key_required": True,
        "notes": "智谱 GLM OpenAI 兼容接口。",
    },
    "minimax": {
        "label": "MiniMax",
        "protocol": "openai",
        "base_url": "https://api.minimax.io/v1",
        "model": "MiniMax-M2",
        "api_key_required": True,
        "notes": "MiniMax OpenAI 兼容接口；模型名可自行修改。",
    },
    "local": {
        "label": "Local OpenAI-Compatible Model",
        "protocol": "openai",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "local-model",
        "api_key_required": False,
        "notes": "本机 OpenAI 兼容模型服务。",
    },
    "qwen": {
        "label": "Qwen (通义千问 / DashScope)",
        "protocol": "openai",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "api_key_required": True,
        "notes": "阿里云百炼 OpenAI 兼容端点。",
    },
    "openai": {
        "label": "OpenAI",
        "protocol": "openai",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "api_key_required": True,
        "notes": "OpenAI 官方 API。",
    },
    "claude": {
        "label": "Anthropic Claude",
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-20250514",
        "api_key_required": True,
        "notes": "Anthropic 原生 Messages API（无需中转）。",
    },
    "gemini": {
        "label": "Google Gemini (OpenAI 兼容端点)",
        "protocol": "openai",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.5-flash",
        "api_key_required": True,
        "notes": "Google AI Studio OpenAI 兼容接口。",
    },
    "ollama": {
        "label": "Local Ollama (本地模型)",
        "protocol": "openai",
        "base_url": "http://localhost:11434/v1",
        "model": "qwen2.5:7b",
        "api_key_required": False,
        "notes": "本地运行，无需 API Key，需先 `ollama serve` 并拉取模型。",
    },
    "openrouter": {
        "label": "OpenRouter",
        "protocol": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "deepseek/deepseek-chat",
        "api_key_required": True,
        "notes": "聚合多模型统一路由。",
    },
    "custom": {
        "label": "Custom OpenAI-Compatible Endpoint",
        "protocol": "openai",
        "base_url": "http://localhost:8000/v1",
        "model": "your-model-name",
        "api_key_required": False,
        "notes": "任意 OpenAI 兼容服务（vLLM / LM Studio / SiliconFlow / 中转站等）。",
    },
}


def get_preset(provider: str) -> Dict[str, Any]:
    return dict(LLM_PRESETS.get(provider.lower(), LLM_PRESETS["custom"]))
