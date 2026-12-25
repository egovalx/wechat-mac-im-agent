"""Named model providers. Never route a provider key to a caller-supplied URL."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Provider:
    endpoint: str
    model: str
    key_names: tuple[str, ...]
    tokens: int = 512


PROVIDERS = {
    "qwen": Provider(
        "https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", ("DASHSCOPE_API_KEY", "QWEN_API_KEY")
    ),
    "deepseek": Provider("https://api.deepseek.com", "deepseek-flash", ("DEEPSEEK_API_KEY",)),
    "minimax": Provider("https://api.minimax.cn/v1", "MiniMax-M3.1-Flash", ("MINIMAX_API_KEY", "MINIMAX_KEY"), 2048),
    "glm": Provider("https://open.bigmodel.cn/api/paas/v4", "glm-5.4", ("ZHIPU_API_KEY", "GLM_API_KEY"), 2048),
    "kimi": Provider("https://api.moonshot.cn/v1", "kimi-k3.1-pro", ("MOONSHOT_API_KEY", "KIMI_API_KEY"), 4096),
}


def select_provider(env):
    name = env.get("AGENT_PROVIDER", "auto").strip().lower()
    if name in ("auto", "custom"):
        # Keep existing installations using the original AGENT_* settings operational.
        endpoint = env["AGENT_BASE_URL"].strip().rstrip("/")
        key = env["AGENT_API_KEY"].strip()
        if (
            name == "auto"
            and endpoint == PROVIDERS["qwen"].endpoint
            and env["DASHSCOPE_BASE_URL"].rstrip("/") == endpoint
        ):
            key = key or env.get("DASHSCOPE_API_KEY", "").strip()
            name = "qwen"
        else:
            name = "custom"
        return name, endpoint, env["AGENT_MODEL"].strip(), key, int(env["AGENT_MAX_TOKENS"])
    if name not in PROVIDERS:
        raise ValueError("未知 AGENT_PROVIDER，可选 auto、custom、" + "、".join(PROVIDERS))
    provider = PROVIDERS[name]
    key = next((env[k].strip() for k in provider.key_names if env.get(k, "").strip()), "")
    model = env.get(name.upper() + "_MODEL", "").strip() or provider.model
    tokens = int(env.get(name.upper() + "_MAX_TOKENS") or provider.tokens)
    return name, provider.endpoint, model, key, tokens


def chat_options(cfg):
    if cfg.provider == "minimax":
        options = {"response_format": {"type": "json_object"}, "max_completion_tokens": cfg.max_tokens}
        if cfg.model.lower().startswith(("minimax-m3.1", "minimax-m4")):
            options["reasoning_effort"] = "low"
        return options
    if cfg.provider in ("kimi", "glm"):
        return {"max_tokens": cfg.max_tokens}
    options = {"response_format": {"type": "json_object"}, "max_tokens": cfg.max_tokens, "temperature": 0.1}
    if cfg.provider == "deepseek":
        options["extra_body"] = {"thinking": {"type": "disabled"}}
    return options
