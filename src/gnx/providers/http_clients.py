"""HTTP-клиенты API: ротация ключей, паузы и форматы запросов."""

from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import re
import time
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple

OPENAI_PROVIDER_SPECS: Dict[str, Dict[str, Any]] = {
    "openrouter": {
        "key_cfg": "Openrouter_api_key",
        "url_suffix": "/chat/completions",
        "extra_headers": {
            "HTTP-Referer": "https://github.com/SenkoGuardian",
            "X-Title": "Gemini Module for Hikka Telegram-userbot",
        },
    },
    "openai": {"key_cfg": "Openai_api_key", "url_suffix": "/chat/completions"},
    "deepseek": {"key_cfg": "Deepseek_api_key", "url_suffix": "/chat/completions"},
    "huggingface": {"key_cfg": "Huggingface_api_key", "url_suffix": "/chat/completions"},
    "chatgpt": {"key_cfg": "Chatgpt_api_key", "url_suffix": "/chat/completions"},
    "qwen": {"key_cfg": "Qwen_api_key", "url_suffix": "/chat/completions"},
    "perplexity": {"key_cfg": "Perplexity_api_key", "url_suffix": "/chat/completions"},
    "groq": {"key_cfg": "Groq_api_key", "url_suffix": "/chat/completions"},
    "xai": {"key_cfg": "Xai_api_key", "url_suffix": "/chat/completions"},
    "nvidia": {"key_cfg": "Nvidia_api_key", "url_suffix": "/chat/completions"},
    "cohere": {"key_cfg": "Cohere_api_key", "url_suffix": "/chat/completions"},
    "custom": {"key_cfg": "Custom_api_key", "url_suffix": "/chat/completions"},
}

_OPENAI_REASONING_MODEL_RE = re.compile(r"^(?:openai/)?(?:o\d|gpt-5)")

_QUOTA_EXHAUSTED_MARKERS = ("insufficient_quota", "exceeded your current quota", "billing", "credit balance")


def classify_http_status_cooldown(status: int, body: str = "") -> Optional[int]:
    low = str(body or "").lower()
    if status == 429:
        if any(m in low for m in _QUOTA_EXHAUSTED_MARKERS):
            return 6 * 3600
        return 120
    if status == 401:
        return 86400 * 365
    if status == 403:
        return 600
    return None


def all_keys_paused_error(provider_label: str, keys: List[str], key_cooldowns: Dict[str, float], prefix: str) -> ValueError:
    now = time.time()
    waits = [key_cooldowns.get(f"{prefix}:{k}", 0) - now for k in keys]
    waits = [w for w in waits if w > 0]
    if waits:
        mins = max(1, int(min(waits) // 60))
        return ValueError(
            f"Все {provider_label} API-ключи ({len(keys)}) на паузе после ошибок "
            f"(лимит/недействительный ключ); ближайший освободится через ~{mins} мин."
        )
    return ValueError(f"Все {provider_label} ключи ({len(keys)}) исчерпаны или недоступны")


def parse_api_error_message(
    body_text: str,
    scrub_fn: Callable[[str], str],
) -> str:
    err_msg = body_text
    try:
        parsed = json.loads(body_text)
        if isinstance(parsed, dict):
            err_obj = parsed.get("error")
            if isinstance(err_obj, dict) and err_obj.get("message") is not None:
                err_msg = str(err_obj["message"])
    except Exception:
        err_msg = body_text
    return scrub_fn(str(err_msg))[:300]


async def iter_sse_json_events(resp: Any) -> AsyncIterator[dict]:
    async for raw_line in resp.content:
        if not raw_line:
            continue
        line = raw_line.decode("utf-8", errors="replace").strip()
        if not line.startswith("data:"):
            continue
        payload_part = line[5:].strip()
        if not payload_part or payload_part == "[DONE]":
            continue
        try:
            evt = json.loads(payload_part)
        except Exception:
            continue
        if isinstance(evt, dict):
            yield evt


def prepare_anthropic_payload(
    model: str,
    system_prompt: str,
    anthropic_messages: List[dict],
    temperature: float,
    *,
    max_tokens: int = 4096,
    tools: Optional[list] = None,
    stream: bool = False,
) -> Tuple[Dict[str, str], Dict[str, Any]]:
    extra_headers: Dict[str, str] = {}
    if max_tokens > 8192:
        extra_headers["anthropic-beta"] = "output-128k-2025-02-19"
    payload: Dict[str, Any] = {
        "model": model,
        "max_tokens": max_tokens,
        "messages": anthropic_messages,
    }
    if "claude-opus-4-7" not in str(model).lower():
        payload["temperature"] = min(float(temperature), 1.0)
    if system_prompt:
        payload["system"] = system_prompt.strip()
    if tools:
        payload["tools"] = tools
    if stream:
        payload["stream"] = True
    return extra_headers, payload


def prepare_openai_payload(
    provider: str,
    model: str,
    prepared_messages: List[dict],
    temperature: float,
    *,
    json_mode: bool = False,
    shared_max_tokens: int = 0,
    model_profile: str = "",
    reasoning_effort: str = "medium",
    tools: Optional[list] = None,
    stream: bool = False,
) -> Dict[str, Any]:
    msgs = copy.deepcopy(prepared_messages)
    model_low = str(model).lower()
    payload: Dict[str, Any] = {
        "model": model,
        "messages": msgs,
    }
    if not (provider == "openai" and re.match(r"^(gpt-5|o\d)", model_low)):
        payload["temperature"] = min(float(temperature), 2.0)
    if provider == "openai":
        payload["store"] = False
    if provider == "perplexity":
        payload["return_citations"] = True
        payload["return_images"] = False
    if provider == "groq" and re.match(r"^(deepseek-r1|qwq)", model_low):
        for msg in payload["messages"]:
            if msg.get("role") == "system":
                msg["role"] = "user"
                msg["content"] = f"[System]: {msg['content']}"
    is_reasoning_model = bool(_OPENAI_REASONING_MODEL_RE.match(model_low))
    if provider in {"openai", "openrouter"} and is_reasoning_model:
        for msg in payload["messages"]:
            if msg.get("role") == "system":
                msg["role"] = "developer"
    if (
        provider == "deepseek"
        and "v4" in model_low
        and str(model_profile or "").lower() in {"reasoning", "coding"}
    ):
        payload["thinking"] = {"type": "enabled", "reasoning_effort": "high"}
    elif provider == "openai" and is_reasoning_model:
        effort = str(reasoning_effort or "medium").strip().lower()
        if effort and effort not in {"default", "none"}:
            payload["reasoning_effort"] = effort
    if json_mode and provider not in {"perplexity", "huggingface"}:
        payload["response_format"] = {"type": "json_object"}
    if shared_max_tokens:
        if provider == "openai" and is_reasoning_model:
            payload["max_completion_tokens"] = shared_max_tokens
        else:
            payload["max_tokens"] = shared_max_tokens
    if tools:
        payload["tools"] = tools
    if stream:
        payload["stream"] = True
        if provider in {"openai", "deepseek"}:
            payload["stream_options"] = {"include_usage": True}
    return payload


def _handle_non_200(
    *,
    provider_label: str,
    cd_key: str,
    api_key: str,
    status: int,
    err_body: str,
    now: float,
    key_cooldowns: Dict[str, float],
    scrub_fn: Callable[[str], str],
) -> ConnectionError:
    cooldown = classify_http_status_cooldown(status, err_body)
    if cooldown is not None:
        key_cooldowns[cd_key] = now + cooldown
    if status == 429:
        return ConnectionError(f"{provider_label} 429: лимит ключа ...{api_key[-6:]}")
    err_msg = parse_api_error_message(err_body, scrub_fn)
    return ConnectionError(f"{provider_label} API Error {status}: {err_msg}")


async def send_anthropic_messages(
    *,
    aiohttp_module: Any,
    session_factory: Callable[[], Any],
    keys: List[str],
    key_cooldowns: Dict[str, float],
    base_url: str,
    model: str,
    system_prompt: str,
    anthropic_messages: List[dict],
    temperature: float,
    max_tokens: int,
    timeout_seconds: float,
    scrub_fn: Callable[[str], str],
    remember_usage_fn: Callable[[str, str, dict], None],
    stream: bool = False,
    on_chunk: Optional[Callable[[str, float], Any]] = None,
    tools: Optional[list] = None,
) -> Any:
    if tools:
        stream = False
    now = time.time()
    last_error: Optional[Exception] = None
    extra_headers, payload = prepare_anthropic_payload(
        model,
        system_prompt,
        anthropic_messages,
        temperature,
        max_tokens=max_tokens,
        tools=tools,
        stream=stream,
    )
    endpoint = f"{base_url.rstrip('/')}/v1/messages"
    timeout_cfg = aiohttp_module.ClientTimeout(total=timeout_seconds)

    async with session_factory() as session:
        for api_key in keys:
            cd_key = f"anthropic:{api_key}"
            if key_cooldowns.get(cd_key, 0) > now:
                continue
            headers = {
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
                **extra_headers,
            }
            try:
                if stream:
                    accumulated = ""
                    started = time.time()
                    async with session.post(
                        endpoint, headers=headers, json=payload, timeout=timeout_cfg
                    ) as resp:
                        if resp.status != 200:
                            err_text = await resp.text()
                            last_error = _handle_non_200(
                                provider_label="Anthropic",
                                cd_key=cd_key,
                                api_key=api_key,
                                status=resp.status,
                                err_body=err_text,
                                now=now,
                                key_cooldowns=key_cooldowns,
                                scrub_fn=scrub_fn,
                            )
                            continue
                        async for evt in iter_sse_json_events(resp):
                            etype = evt.get("type") or ""
                            if etype == "message_start":
                                msg_usage = (evt.get("message") or {}).get("usage") or {}
                                if isinstance(msg_usage, dict) and isinstance(getattr(on_chunk, "state", None), dict):
                                    u_in = (
                                        int(msg_usage.get("input_tokens") or 0)
                                        + int(msg_usage.get("cache_read_input_tokens") or 0)
                                        + int(msg_usage.get("cache_creation_input_tokens") or 0)
                                    )
                                    if u_in:
                                        on_chunk.state["input_tokens"] = max(int(on_chunk.state.get("input_tokens") or 0), u_in)
                            elif etype == "content_block_delta":
                                delta_obj = evt.get("delta") or {}
                                if delta_obj.get("type") == "input_json_delta":
                                    accumulated += delta_obj.get("partial_json") or ""
                                else:
                                    accumulated += delta_obj.get("text") or ""
                                if (
                                    delta_obj.get("text") or delta_obj.get("partial_json")
                                ) and on_chunk:
                                    with contextlib.suppress(Exception):
                                        await on_chunk(accumulated, time.time() - started)
                            elif etype == "message_delta":
                                usage = evt.get("usage") or {}
                                if usage:
                                    remember_usage_fn("anthropic", model, usage)
                                    if isinstance(getattr(on_chunk, "state", None), dict) and usage.get("output_tokens"):
                                        on_chunk.state["output_tokens"] = max(
                                            int(on_chunk.state.get("output_tokens") or 0),
                                            int(usage.get("output_tokens") or 0),
                                        )
                    if accumulated:
                        return accumulated.strip()
                    last_error = ValueError("Anthropic stream: пустой ответ")
                    continue

                async with session.post(
                    endpoint, headers=headers, json=payload, timeout=timeout_cfg
                ) as resp:
                    text = await resp.text()
                    if resp.status != 200:
                        last_error = _handle_non_200(
                            provider_label="Anthropic",
                            cd_key=cd_key,
                            api_key=api_key,
                            status=resp.status,
                            err_body=text,
                            now=now,
                            key_cooldowns=key_cooldowns,
                            scrub_fn=scrub_fn,
                        )
                        continue
                    try:
                        result = json.loads(text)
                    except json.JSONDecodeError:
                        raise ValueError(
                            f"Anthropic вернул не JSON: {scrub_fn(text)[:200]}"
                        )
                    if "content" not in result or not result["content"]:
                        if "error" in result:
                            raise ValueError(
                                f"Anthropic Error: {scrub_fn(str(result['error']))[:300]}"
                            )
                        raise ValueError(f"Пустой ответ. Raw: {scrub_fn(text)[:200]}")
                    remember_usage_fn("anthropic", model, result.get("usage") or {})
                    if tools:
                        return result
                    parts = [
                        block["text"]
                        for block in (result.get("content", []) or [])
                        if isinstance(block, dict)
                        and block.get("type") == "text"
                        and block.get("text")
                    ]
                    return "\n".join(parts).strip() or str(
                        result["content"][0].get("text") or ""
                    )
            except (aiohttp_module.ClientError, asyncio.TimeoutError) as exc:
                last_error = exc
                continue
    raise last_error or all_keys_paused_error("Anthropic", keys, key_cooldowns, "anthropic")


async def send_openai_compatible(
    *,
    aiohttp_module: Any,
    session_factory: Callable[[], Any],
    provider: str,
    keys: List[str],
    key_cooldowns: Dict[str, float],
    base_url: str,
    model: str,
    prepared_messages: List[dict],
    temperature: float,
    timeout_seconds: float,
    scrub_fn: Callable[[str], str],
    remember_usage_fn: Callable[[str, str, dict], None],
    extract_text_fn: Callable[[dict], str],
    json_mode: bool = False,
    shared_max_tokens: int = 0,
    model_profile: str = "",
    reasoning_effort: str = "medium",
    stream: bool = False,
    on_chunk: Optional[Callable[[str, float], Any]] = None,
    tools: Optional[list] = None,
) -> Any:
    cfg = OPENAI_PROVIDER_SPECS.get(provider)
    if not cfg:
        raise ValueError(f"Неизвестный провайдер: {provider}")
    if tools:
        stream = False
    url = cfg.get("url") or (base_url.rstrip("/") + cfg["url_suffix"])
    extra_headers = cfg.get("extra_headers", {})
    now = time.time()
    last_error: Optional[Exception] = None
    payload = prepare_openai_payload(
        provider,
        model,
        prepared_messages,
        temperature,
        json_mode=json_mode,
        shared_max_tokens=shared_max_tokens,
        model_profile=model_profile,
        reasoning_effort=reasoning_effort,
        tools=tools,
        stream=stream,
    )
    timeout_cfg = aiohttp_module.ClientTimeout(total=timeout_seconds)

    async with session_factory() as session:
        for api_key in keys:
            cd_key = f"{provider}:{api_key}"
            if key_cooldowns.get(cd_key, 0) > now:
                continue
            headers = {
                **({"Authorization": f"Bearer {api_key}"} if api_key else {}),
                "Content-Type": "application/json",
                **extra_headers,
            }
            try:
                if stream:
                    accumulated = ""
                    started = time.time()
                    usage_dict: Dict[str, Any] = {}
                    async with session.post(
                        url, headers=headers, json=payload, timeout=timeout_cfg
                    ) as resp:
                        if resp.status != 200:
                            err_text = await resp.text()
                            last_error = _handle_non_200(
                                provider_label=provider,
                                cd_key=cd_key,
                                api_key=api_key,
                                status=resp.status,
                                err_body=err_text,
                                now=now,
                                key_cooldowns=key_cooldowns,
                                scrub_fn=scrub_fn,
                            )
                            continue
                        async for chunk in iter_sse_json_events(resp):
                            for ch in chunk.get("choices") or []:
                                delta_text = (ch.get("delta") or {}).get("content") or ""
                                if delta_text:
                                    accumulated += delta_text
                                    if on_chunk:
                                        with contextlib.suppress(Exception):
                                            await on_chunk(
                                                accumulated, time.time() - started
                                            )
                            if chunk.get("usage"):
                                usage_dict = chunk["usage"]
                                if isinstance(getattr(on_chunk, "state", None), dict) and isinstance(usage_dict, dict):
                                    p_tok = int(usage_dict.get("prompt_tokens") or usage_dict.get("input_tokens") or 0)
                                    c_tok = int(usage_dict.get("completion_tokens") or usage_dict.get("output_tokens") or 0)
                                    if p_tok:
                                        on_chunk.state["input_tokens"] = max(int(on_chunk.state.get("input_tokens") or 0), p_tok)
                                    if c_tok:
                                        on_chunk.state["output_tokens"] = max(int(on_chunk.state.get("output_tokens") or 0), c_tok)
                        if usage_dict:
                            remember_usage_fn(provider, model, usage_dict)
                    if accumulated:
                        return accumulated.strip()
                    last_error = ValueError(f"{provider} stream: пустой ответ")
                    continue

                for attempt in range(2):
                    async with session.post(
                        url, headers=headers, json=payload, timeout=timeout_cfg
                    ) as resp:
                        text = await resp.text()
                        if resp.status == 402 and provider == "openrouter" and attempt == 0:
                            try:
                                err_msg = json.loads(text).get("error", {}).get("message", text)
                                match = re.search(r"can only afford (\d+)", err_msg)
                                if match:
                                    payload["max_tokens"] = int(match.group(1))
                                    continue
                            except Exception:
                                pass
                        if resp.status != 200:
                            last_error = _handle_non_200(
                                provider_label=provider,
                                cd_key=cd_key,
                                api_key=api_key,
                                status=resp.status,
                                err_body=text,
                                now=now,
                                key_cooldowns=key_cooldowns,
                                scrub_fn=scrub_fn,
                            )
                            break
                        try:
                            result = json.loads(text)
                        except json.JSONDecodeError:
                            raise ValueError(
                                f"{provider} вернул не JSON: {scrub_fn(text)[:200]}"
                            )
                        if "choices" not in result or not result["choices"]:
                            if "error" in result:
                                raise ValueError(
                                    f"{provider} Error: {scrub_fn(str(result['error']))[:300]}"
                                )
                            raise ValueError(f"Пустой ответ. Raw: {scrub_fn(text)[:200]}")
                        if tools:
                            remember_usage_fn(provider, model, result.get("usage") or {})
                            return result
                        reply_text = extract_text_fn(result)
                        if not reply_text:
                            raise ValueError(f"Пустой ответ. Raw: {scrub_fn(text)[:200]}")
                        remember_usage_fn(provider, model, result.get("usage") or {})
                        return reply_text
                if last_error:
                    continue
            except (aiohttp_module.ClientError, asyncio.TimeoutError) as exc:
                last_error = exc
                continue
    raise last_error or all_keys_paused_error(provider, keys, key_cooldowns, provider)
