"""Pluggable LLM client supporting Anthropic, OpenAI, and Gemini with fallback and visible errors."""
from __future__ import annotations

import json
import logging
import re
import threading
from typing import Any

import httpx
from django.conf import settings

logger = logging.getLogger(__name__)
_state = threading.local()


def _set_last_error(message: str) -> None:
    _state.last_error = message


def get_last_llm_error() -> str:
    """Return the last LLM error encountered on this thread (empty string if last call succeeded)."""
    return str(getattr(_state, "last_error", "") or "")


def _configured_providers() -> list[tuple[str, str]]:
    """Return ordered list of (provider, model) pairs for all configured API keys."""
    pref = getattr(settings, "LLM_PROVIDER", "auto")
    if pref == "none":
        return []

    available: dict[str, tuple[str, str]] = {}
    if getattr(settings, "ANTHROPIC_API_KEY", ""):
        available["anthropic"] = ("anthropic", settings.ANTHROPIC_MODEL)
    if getattr(settings, "OPENAI_API_KEY", ""):
        available["openai"] = ("openai", settings.OPENAI_MODEL)
    if getattr(settings, "GEMINI_API_KEY", ""):
        available["gemini"] = ("gemini", settings.GEMINI_MODEL)

    # Prefer Claude for prose quality when multiple keys are configured in `auto` mode.
    auto_order = ["anthropic", "openai", "gemini"]
    if pref in available:
        order = [pref] + [p for p in auto_order if p != pref]
    else:
        order = auto_order
    return [available[p] for p in order if p in available]


def get_llm_status() -> dict[str, Any]:
    """Return active LLM provider info without exposing secret keys."""
    pref = getattr(settings, "LLM_PROVIDER", "auto")
    providers = _configured_providers()
    active, model = providers[0] if providers else ("deterministic", "built-in keyword matcher")

    return {
        "preference": pref,
        "active": active,
        "model": model,
        "configured": {
            "anthropic": bool(getattr(settings, "ANTHROPIC_API_KEY", "")),
            "openai": bool(getattr(settings, "OPENAI_API_KEY", "")),
            "gemini": bool(getattr(settings, "GEMINI_API_KEY", "")),
        },
        "is_llm_live": active != "deterministic",
    }


def _extract_json(text: str) -> dict[str, Any]:
    """Safely parse JSON even if wrapped in markdown fences."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]
    return json.loads(cleaned)


def _anthropic_supports_sampling(model: str) -> bool:
    """Claude 4.7+ and 5.x reject temperature/top_p/top_k with HTTP 400."""
    m = (model or "").lower()
    if re.search(r"claude-(?:opus|sonnet|haiku|fable)-(?:5|6|7|8|9)\b", m):
        return False
    if re.search(r"claude-(?:opus|sonnet|haiku)-4-(?:[7-9]|\d{2})\b", m):
        return False
    return True


def _gemini_supports_temperature(model: str) -> bool:
    """Gemini 3.x and 4.x general models deprecate/ignore temperature."""
    m = (model or "").lower()
    return not re.search(r"gemini-(?:[3-9]|helium|argon|hydrogen|carbon)\b", m)


def _extract_anthropic_text(data: dict[str, Any]) -> str:
    """Extract concatenated text blocks, skipping thinking blocks."""
    parts = []
    for block in data.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text" and block.get("text"):
            parts.append(str(block["text"]))
    return "\n".join(parts).strip()


def _format_http_error(provider: str, model: str, exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        body = ""
        try:
            body = exc.response.text[:220].replace("\n", " ").strip()
        except Exception:
            pass
        detail = f" ({body})" if body else ""
        return f"{provider}/{model}: HTTP {exc.response.status_code}{detail}"
    return f"{provider}/{model}: {exc.__class__.__name__}: {str(exc)[:180]}"


def _call_single_provider(
    client: httpx.Client,
    provider: str,
    model: str,
    system_prompt: str,
    user_prompt: str,
    *,
    temperature: float | None = 0.3,
    effort: str = "low",
) -> tuple[dict[str, Any], str]:
    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": settings.ANTHROPIC_API_KEY,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload: dict[str, Any] = {
            "model": model,
            "max_tokens": 2500,
            "system": system_prompt + "\nReturn strictly valid JSON only.",
            "messages": [{"role": "user", "content": user_prompt}],
        }
        if _anthropic_supports_sampling(model):
            if temperature is not None:
                payload["temperature"] = temperature
        else:
            payload["output_config"] = {"effort": effort}
        resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        data = resp.json()
        raw_text = _extract_anthropic_text(data)
        return _extract_json(raw_text), f"llm:anthropic:{model}"

    if provider == "openai":
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        if temperature is not None:
            payload["temperature"] = temperature
        resp = client.post(url, headers=headers, json=payload)
        resp.raise_for_status()
        raw_text = resp.json()["choices"][0]["message"]["content"]
        return _extract_json(raw_text), f"llm:openai:{model}"

    if provider == "gemini":
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model}:generateContent?key={settings.GEMINI_API_KEY}"
        )
        gen_cfg: dict[str, Any] = {"responseMimeType": "application/json"}
        if temperature is not None and _gemini_supports_temperature(model):
            gen_cfg["temperature"] = temperature
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": gen_cfg,
        }
        resp = client.post(url, json=payload)
        resp.raise_for_status()
        data = resp.json()
        raw_text = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
        return _extract_json(raw_text), f"llm:gemini:{model}"

    raise ValueError(f"Unsupported LLM provider: {provider}")


def call_llm_json(
    system_prompt: str,
    user_prompt: str,
    timeout: float = 45.0,
    *,
    temperature: float | None = 0.3,
    effort: str = "low",
) -> tuple[dict[str, Any] | None, str]:
    """Call configured LLM provider(s) with fallback and record any errors visibly."""
    _set_last_error("")
    providers = _configured_providers()
    if not providers:
        return None, "deterministic"

    errors: list[str] = []
    with httpx.Client(timeout=timeout) as client:
        for provider, model in providers:
            try:
                result, label = _call_single_provider(
                    client,
                    provider,
                    model,
                    system_prompt,
                    user_prompt,
                    temperature=temperature,
                    effort=effort,
                )
                if errors:
                    logger.warning("LLM fallback succeeded via %s after: %s", label, " | ".join(errors))
                return result, label
            except Exception as exc:
                err_msg = _format_http_error(provider, model, exc)
                errors.append(err_msg)
                logger.warning("LLM call failed (%s)", err_msg)

    combined = " | ".join(errors)
    _set_last_error(combined)
    return None, "deterministic"
