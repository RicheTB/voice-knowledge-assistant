"""Explicit reviewed deployment bounds; no discovery, I/O or provider fallback."""

from dataclasses import dataclass

from vka_core.chat_contracts import AnswerError


@dataclass(frozen=True)
class ProviderProfile:
    model_id: str
    price_version: str
    input_price: int
    output_price: int
    context_tokens_bound: int = 1_048_576
    endpoint: str = "https://api.deepseek.com"


# Reviewed against the primary pricing and Chat Completions documentation on
# 2026-11-05. 2**20 conservatively covers the documented 1M context. Reserving
# the entire context is deliberately conservative until a verified tokenizer is
# available. Peak/cache-miss rates are cost ceilings, not invoice assertions.
_PROFILES = {
    "deepseek-flash": ProviderProfile(
        "deepseek-flash", "deepseek-usd-2026-11-05-peak", 300_000, 1_200_000
    ),
    "deepseek-v4-pro": ProviderProfile(
        "deepseek-v4-pro", "deepseek-usd-2026-11-05-peak", 1_320_000, 3_960_000
    ),
}


def provider_profile(model_id):
    try:
        return _PROFILES[model_id]
    except (KeyError, TypeError):
        raise AnswerError("provider_profile_unverified") from None


def verify_policy_profile(spec, runtime):
    profile = provider_profile(runtime.model_id)
    if (
        spec["provider"] != "deepseek"
        or spec["model_id"] != profile.model_id
        or spec["endpoint"] != profile.endpoint
        or spec["price_version"] != profile.price_version
        or spec["input_price_microusd_per_million"] < profile.input_price
        or spec["output_price_microusd_per_million"] < profile.output_price
        or spec["input_token_limit"] < profile.context_tokens_bound
        or spec["output_token_limit"] < runtime.max_output_tokens
    ):
        raise AnswerError("provider_policy_mismatch")
    return profile
