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
