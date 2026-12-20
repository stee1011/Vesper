from copy import deepcopy
from typing import Any


def normalize_gemini_tool_schemas(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    def normalize(value: Any) -> Any:
        if isinstance(value, dict):
            normalized = {key: normalize(item) for key, item in value.items()}
            schema_type = normalized.get("type")
            if isinstance(schema_type, list):
                normalized.pop("type")
                normalized["anyOf"] = [{"type": item} for item in schema_type]
            return normalized
        if isinstance(value, list):
            return [normalize(item) for item in value]
        return value

    return normalize(deepcopy(tools))


def apply_model_overrides(
    body: dict[str, object],
    model: str,
    premium_model: str,
    minimax_model: str,
    reasoning_effort: str,
    nemotron_model: str = "",
    custom_model: bool = False,
) -> None:
    if model == premium_model:
        body.update({"frequency_penalty": 0, "presence_penalty": 0})
    elif model == minimax_model:
        body.update({"max_tokens": 16384, "seed": 0, "top_p": 0.95})
    elif model == nemotron_model:
        body.update({"max_tokens": 16384, "reasoning_effort": reasoning_effort})
    elif custom_model:
        return
    else:
        body["reasoning_effort"] = reasoning_effort
