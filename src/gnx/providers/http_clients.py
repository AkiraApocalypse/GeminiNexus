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

_OPENAI_REASONING_MODEL_RE = re.compile(r"^(?:openai/)?(?:o\d|gpt-5|gpt-6)", re.I)


def is_openai_reasoning_model(model: str) -> bool:
    return bool(_OPENAI_REASONING_MODEL_RE.match(str(model or "").strip().lower()))


def safe_nonneg_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return max(0, value)
    if isinstance(value, float):
        return max(0, int(value)) if value == value and value not in (float("inf"), float("-inf")) else 0
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return 0
        try:
            return max(0, int(s))
        except ValueError:
            return 0
    return 0


def hidden_reasoning_step(provider: str, reasoning_tokens: int) -> Optional[Dict[str, Any]]:
    r_tok = safe_nonneg_int(reasoning_tokens)
    if str(provider or "").strip().lower() != "openai" or r_tok <= 0:
        return None
    return {
        "step": 1,
        "title": "скрыто API",
        "text": (
            f"Модель использовала {r_tok} токенов размышления - "
            "OpenAI Chat Completions API не возвращает текст размышлений."
        ),
    }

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
    is_reasoning_model = is_openai_reasoning_model(model_low)
    if not (provider == "openai" and is_reasoning_model):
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

    from ..base import _THINKING_SINK
    raw_prior = (
        list(on_chunk.state.get("thinking_steps") or [])
        if isinstance(getattr(on_chunk, "state", None), dict)
        else []
    )
    if not raw_prior:
        cur_sink = _THINKING_SINK.get()
        if isinstance(cur_sink, list):
            raw_prior = list(cur_sink)
    prior_thinking = [dict(s) for s in raw_prior if isinstance(s, dict)]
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
                    raw_thinking_buf = ""
                    started = time.time()
                    if isinstance(getattr(on_chunk, "state", None), dict):
                        if prior_thinking:
                            on_chunk.state["thinking_steps"] = [dict(s) for s in prior_thinking]
                        else:
                            on_chunk.state.pop("thinking_steps", None)
                    t_sink_init = _THINKING_SINK.get()
                    if isinstance(t_sink_init, list):
                        t_sink_init[:] = [dict(s) for s in prior_thinking]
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
                                if delta_obj.get("type") == "thinking_delta":
                                    th_delta = delta_obj.get("thinking") or ""
                                    if th_delta and len(raw_thinking_buf) < 240000:
                                        raw_thinking_buf = (raw_thinking_buf + str(th_delta))[:240000]
                                        scrubbed_th = scrub_fn(raw_thinking_buf)[:60000].strip()
                                        if scrubbed_th:
                                            merged_th = [dict(s) for s in prior_thinking]
                                            merged_th.append({"step": len(merged_th) + 1, "title": "анализ", "text": scrubbed_th})
                                            t_sink = _THINKING_SINK.get()
                                            if isinstance(t_sink, list):
                                                t_sink[:] = list(merged_th)
                                            if isinstance(getattr(on_chunk, "state", None), dict):
                                                on_chunk.state["thinking_steps"] = merged_th
                                                _runner = on_chunk.state.get("_runner")
                                                if callable(_runner):
                                                    with contextlib.suppress(Exception):
                                                        await _runner()
                                elif delta_obj.get("type") == "input_json_delta":
                                    accumulated += delta_obj.get("partial_json") or ""
                                    if delta_obj.get("partial_json") and on_chunk:
                                        with contextlib.suppress(Exception):
                                            await on_chunk(accumulated, time.time() - started)
                                else:
                                    accumulated += delta_obj.get("text") or ""
                                    if delta_obj.get("text") and on_chunk:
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
                    t_sink = _THINKING_SINK.get()
                    for block in result.get("content", []) or []:
                        if isinstance(block, dict) and block.get("type") == "thinking":
                            th_txt = str(block.get("thinking") or "").strip()
                            if th_txt:
                                entry = {"step": 1, "title": "анализ", "text": scrub_fn(th_txt)[:60000]}
                                if isinstance(t_sink, list):
                                    entry["step"] = len(t_sink) + 1
                                    t_sink.append(entry)
                                if isinstance(getattr(on_chunk, "state", None), dict):
                                    cur_th = list(on_chunk.state.get("thinking_steps") or [])
                                    cur_th.append({**entry, "step": len(cur_th) + 1})
                                    on_chunk.state["thinking_steps"] = cur_th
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

    from ..base import _THINKING_SINK
    raw_prior = (
        list(on_chunk.state.get("thinking_steps") or [])
        if isinstance(getattr(on_chunk, "state", None), dict)
        else []
    )
    if not raw_prior:
        cur_sink = _THINKING_SINK.get()
        if isinstance(cur_sink, list):
            raw_prior = list(cur_sink)
    prior_thinking = [dict(s) for s in raw_prior if isinstance(s, dict)]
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
                    raw_reasoning_buf = ""
                    started = time.time()
                    usage_dict: Dict[str, Any] = {}
                    if isinstance(getattr(on_chunk, "state", None), dict):
                        if prior_thinking:
                            on_chunk.state["thinking_steps"] = [dict(s) for s in prior_thinking]
                        else:
                            on_chunk.state.pop("thinking_steps", None)
                        on_chunk.state.pop("_reasoning_buf", None)
                    t_sink_init = _THINKING_SINK.get()
                    if isinstance(t_sink_init, list):
                        t_sink_init[:] = [dict(s) for s in prior_thinking]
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
                                delta_obj = ch.get("delta") or {}
                                delta_reas = delta_obj.get("reasoning_content") or delta_obj.get("reasoning") or ""
                                if delta_reas and (isinstance(getattr(on_chunk, "state", None), dict) or isinstance(_THINKING_SINK.get(), list)):
                                    if len(raw_reasoning_buf) < 240000:
                                        raw_reasoning_buf = (raw_reasoning_buf + str(delta_reas))[:240000]
                                        scrubbed_buf = scrub_fn(raw_reasoning_buf)[:60000]
                                        merged_th = [dict(s) for s in prior_thinking]
                                        merged_th.append({"step": len(merged_th) + 1, "title": "анализ", "text": scrubbed_buf})
                                        t_sink = _THINKING_SINK.get()
                                        if isinstance(t_sink, list):
                                            t_sink[:] = list(merged_th)
                                        if isinstance(getattr(on_chunk, "state", None), dict):
                                            on_chunk.state["thinking_steps"] = merged_th
                                            _runner = on_chunk.state.get("_runner")
                                            if callable(_runner):
                                                with contextlib.suppress(Exception):
                                                    await _runner()
                                delta_text = delta_obj.get("content") or ""
                                if delta_text:
                                    accumulated += delta_text
                                    if on_chunk:
                                        with contextlib.suppress(Exception):
                                            await on_chunk(
                                                accumulated, time.time() - started
                                            )
                            if chunk.get("usage"):
                                usage_dict = chunk["usage"]
                                if isinstance(usage_dict, dict):
                                    comp_details = usage_dict.get("completion_tokens_details")
                                    comp_details = comp_details if isinstance(comp_details, dict) else {}
                                    r_tok = safe_nonneg_int(comp_details.get("reasoning_tokens"))
                                    if r_tok > 0:
                                        usage_dict["reasoning_tokens"] = r_tok
                                    state_dict = on_chunk.state if isinstance(getattr(on_chunk, "state", None), dict) else None
                                    if state_dict is not None:
                                        p_tok = safe_nonneg_int(usage_dict.get("prompt_tokens") or usage_dict.get("input_tokens"))
                                        c_tok = safe_nonneg_int(usage_dict.get("completion_tokens") or usage_dict.get("output_tokens"))
                                        if p_tok:
                                            state_dict["input_tokens"] = max(safe_nonneg_int(state_dict.get("input_tokens")), p_tok)
                                        if c_tok:
                                            state_dict["output_tokens"] = max(safe_nonneg_int(state_dict.get("output_tokens")), c_tok)
                                    hidden = hidden_reasoning_step(provider, r_tok)
                                    if hidden:
                                        t_sink = _THINKING_SINK.get()
                                        cur_steps = (
                                            state_dict.get("thinking_steps") or []
                                            if state_dict is not None
                                            else (t_sink if isinstance(t_sink, list) else [])
                                        )
                                        if len(cur_steps) == len(prior_thinking):
                                            merged_th = [dict(s) for s in prior_thinking]
                                            hidden_entry = dict(hidden)
                                            hidden_entry["step"] = len(merged_th) + 1
                                            merged_th.append(hidden_entry)
                                            if state_dict is not None:
                                                state_dict["thinking_steps"] = merged_th
                                            if isinstance(t_sink, list):
                                                t_sink[:] = list(merged_th)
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
                        msg_obj = ((result.get("choices") or [{}])[0] or {}).get("message") or {}
                        reas_txt = str(msg_obj.get("reasoning_content") or msg_obj.get("reasoning") or "").strip()
                        usage_obj = result.get("usage") if isinstance(result.get("usage"), dict) else {}
                        comp_details = usage_obj.get("completion_tokens_details")
                        comp_details = comp_details if isinstance(comp_details, dict) else {}
                        r_tok = safe_nonneg_int(comp_details.get("reasoning_tokens"))
                        if r_tok > 0:
                            usage_obj["reasoning_tokens"] = r_tok
                        t_sink = _THINKING_SINK.get()
                        if reas_txt:
                            entry = {"step": 1, "title": "анализ", "text": scrub_fn(reas_txt)[:60000]}
                            if isinstance(t_sink, list):
                                entry["step"] = len(t_sink) + 1
                                t_sink.append(entry)
                            if isinstance(getattr(on_chunk, "state", None), dict):
                                cur_th = list(on_chunk.state.get("thinking_steps") or [])
                                cur_th.append({**entry, "step": len(cur_th) + 1})
                                on_chunk.state["thinking_steps"] = cur_th
                        else:
                            hidden = hidden_reasoning_step(provider, r_tok)
                            if hidden:
                                if isinstance(t_sink, list) and not t_sink:
                                    t_sink.append(dict(hidden))
                                if isinstance(getattr(on_chunk, "state", None), dict) and not on_chunk.state.get("thinking_steps"):
                                    on_chunk.state["thinking_steps"] = [dict(hidden)]
                        remember_usage_fn(provider, model, usage_obj)
                        if tools:
                            return result
                        reply_text = extract_text_fn(result)
                        if not reply_text:
                            raise ValueError(f"Пустой ответ. Raw: {scrub_fn(text)[:200]}")
                        return reply_text
                if last_error:
                    continue
            except (aiohttp_module.ClientError, asyncio.TimeoutError) as exc:
                last_error = exc
                continue
    raise last_error or all_keys_paused_error(provider, keys, key_cooldowns, provider)
