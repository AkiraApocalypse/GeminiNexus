"""Официальный JSON-RPC транспорт для Codex app-server (stdio)."""

import asyncio
import contextlib
import json
import os
import re
import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlparse

from gnx.base import _scrub_secrets
from gnx.proc_utils import _owned_pgid, kill_process_tree
from gnx.providers.http_clients import safe_nonneg_int

_INITIALIZE_TIMEOUT = 10
_MAX_PENDING_BYTES = 8 * 1024 * 1024
_RAW_REASONING_CAP = 240000
_PARTIAL_CRED_URL_RE = re.compile(r"(?i)([a-z][a-z0-9+.-]*://)([^/\s@:]+:[^\s@]*)$")
_REASONING_TITLE_RE = re.compile(r"^\*\*([^\n*]{1,80})\*\*\s*\n?(.*)$", re.S)
_SAFE_TOOL_PREVIEW_KEYS = ("question", "query", "file")
_FAILED_STATUSES = frozenset({"failed", "declined", "interrupted"})
_RELEVANT_TURN_METHODS = frozenset({
    "turn/completed",
    "error",
    "thread/tokenUsage/updated",
    "item/agentMessage/delta",
    "item/reasoning/summaryPartAdded",
    "item/reasoning/summaryTextDelta",
    "item/reasoning/textDelta",
    "item/started",
    "item/completed",
})
_TOOLS = {
    "commandExecution", "fileChange", "mcpToolCall", "dynamicToolCall",
    "collabAgentToolCall", "webSearch", "imageView", "imageGeneration",
}


@dataclass
class TurnResult:
    text: str = ""
    usage: dict | None = None
    error: str = ""
    used_tools: bool = False
    thinking_steps: list | None = None


class _ProtocolError(Exception):
    pass


def _redact(text):
    return _scrub_secrets(re.sub(r"(://)[^/\s@]+@", r"\1***@", text))


def _redact_stream(text):
    return _PARTIAL_CRED_URL_RE.sub(r"\1***", _redact(text))


def _error_message(error):
    if not isinstance(error, dict):
        raise _ProtocolError("Invalid Codex error response")
    details = error.get("data")
    info = error.get("codexErrorInfo")
    if not info and isinstance(details, dict):
        info = details.get("codexErrorInfo")
    if isinstance(info, str):
        if info in ("usageLimitExceeded", "rateLimitExceeded") or info.endswith("SpendLimitExceeded"):
            return "Codex rate limit exceeded"
        if info == "unauthorized":
            return "Codex unauthorized"
    code = error.get("code")
    if isinstance(info, dict):
        for detail in info.values():
            if isinstance(detail, dict) and detail.get("httpStatusCode"):
                code = detail["httpStatusCode"]
    prefix = f"{code} " if isinstance(code, int) else ""
    return prefix + _redact(str(error.get("message") or "Codex request failed"))[:500]


async def _send(proc, message):
    proc.stdin.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
    await proc.stdin.drain()


async def _receive(proc):
    while True:
        try:
            line = await proc.stdout.readline()
            if not line:
                raise _ProtocolError("Codex app-server closed stdout")
            message = json.loads(line)
        except ValueError as exc:
            raise _ProtocolError("Invalid Codex app-server frame") from exc
        if not isinstance(message, dict):
            raise _ProtocolError("Invalid Codex app-server message")
        if "id" not in message or "method" not in message:
            return message
        await _send(proc, {"id": message["id"], "error": {
            "code": -32601, "message": "Client method not supported",
        }})


async def _request(proc, request_id, method, params, pending=None, thread_id: str | None = None):
    await _send(proc, {"id": request_id, "method": method, "params": params})
    pending_bytes = 0
    while True:
        message = await _receive(proc)
        if "method" in message:
            if pending is not None:
                ev_method = message.get("method")
                ev_params = message.get("params") or {}
                if ev_method not in _RELEVANT_TURN_METHODS:
                    continue
                if thread_id and isinstance(ev_params, dict) and ev_params.get("threadId") not in (None, thread_id):
                    continue
                ev_size = len(json.dumps(message, ensure_ascii=False).encode("utf-8"))
                if pending_bytes + ev_size > _MAX_PENDING_BYTES:
                    raise _ProtocolError("Too many buffered notifications before turn/start response")
                pending.append(message)
                pending_bytes += ev_size
            continue
        if message.get("id") != request_id:
            raise _ProtocolError("Unexpected Codex response id")
        if "error" in message:
            raise _ProtocolError(_error_message(message["error"]))
        if not isinstance(message.get("result"), dict):
            raise _ProtocolError("Missing Codex result")
        return message["result"]


async def _initialize(proc):
    result = await _request(proc, 1, "initialize", {
        "clientInfo": {"name": "gnx", "version": "1.0"},
    })
    if not isinstance(result.get("userAgent"), str) or not result["userAgent"]:
        raise _ProtocolError("Invalid Codex initialize response")
    await _send(proc, {"method": "initialized"})


def _extract_reasoning_text(item: dict) -> str:
    if not isinstance(item, dict):
        return ""
    summary = item.get("summary")
    if isinstance(summary, list):
        parts = [str(x).strip() for x in summary if x and str(x).strip()]
        if parts:
            return "\n\n".join(parts)
    elif isinstance(summary, str) and summary.strip():
        return summary.strip()
    content = item.get("content")
    if isinstance(content, list):
        parts = []
        for entry in content:
            if isinstance(entry, str) and entry.strip():
                parts.append(entry.strip())
            elif isinstance(entry, dict):
                txt = str(entry.get("text") or "").strip()
                if txt:
                    parts.append(txt)
        if parts:
            return "\n\n".join(parts)
    elif isinstance(content, str) and content.strip():
        return content.strip()
    return str(item.get("text") or "").strip()


def _split_reasoning_title(text: str) -> tuple[str, str]:
    clean = str(text or "").strip()
    m = _REASONING_TITLE_RE.match(clean)
    if m:
        title = " ".join(m.group(1).split())[:60].strip()
        body = m.group(2).strip() or clean
        if title:
            return title, body
    return "анализ", clean


def _safe_image_label(raw: str) -> str:
    val = str(raw or "").strip()
    if not val:
        return "image"
    low = val.lower()
    if low.startswith("data:"):
        return "image"
    if low.startswith(("http://", "https://")):
        path = urlparse(val).path or ""
        return os.path.basename(path) or "image"
    return os.path.basename(val) or "image"


def _tool_preview(item: dict, *, show_commands: bool) -> str:
    kind = str(item.get("type") or "")
    if kind == "commandExecution":
        return str(item.get("command") or "") if show_commands else ""
    if kind == "imageView":
        return _safe_image_label(item.get("path"))
    if kind == "webSearch":
        return str(item.get("query") or "")
    if kind == "fileChange":
        names = []
        for ch in (item.get("changes") or ()):
            path_val = ch.get("path") if isinstance(ch, dict) else (ch if isinstance(ch, str) else "")
            base = os.path.basename(str(path_val or "").strip())
            if base and base not in names:
                names.append(base)
            if len(names) >= 3:
                break
        return ", ".join(names)
    if kind in {"mcpToolCall", "dynamicToolCall"}:
        args = item.get("arguments")
        if isinstance(args, dict):
            keys = ("command", *_SAFE_TOOL_PREVIEW_KEYS) if show_commands else _SAFE_TOOL_PREVIEW_KEYS
            for k in keys:
                val = args.get(k)
                if isinstance(val, str) and val.strip():
                    return val.strip()
        return ""
    if kind == "imageGeneration":
        prompt = str(item.get("revisedPrompt") or "").strip()
        if prompt:
            return prompt
        saved = str(item.get("savedPath") or "").strip()
        return os.path.basename(saved) if saved else ""
    return ""


def _item_duration_s(item: dict, started_ts: float | None = None) -> float | None:
    dur_ms = item.get("durationMs")
    if isinstance(dur_ms, (int, float)) and not isinstance(dur_ms, bool) and dur_ms >= 0:
        return round(float(dur_ms) / 1000.0, 2)
    s_ms = item.get("startedAtMs")
    c_ms = item.get("completedAtMs")
    if (
        isinstance(s_ms, (int, float)) and not isinstance(s_ms, bool)
        and isinstance(c_ms, (int, float)) and not isinstance(c_ms, bool)
        and c_ms >= s_ms
    ):
        return round((float(c_ms) - float(s_ms)) / 1000.0, 2)
    if started_ts is not None:
        elapsed = time.monotonic() - started_ts
        if elapsed >= 0:
            return round(elapsed, 2)
    return None


def _item_error_text(item: dict) -> str:
    err = item.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or err.get("code") or "")
    return str(err or "") if err else ""


def _item_is_error(item: dict) -> bool:
    if str(item.get("status") or "").lower() in _FAILED_STATUSES:
        return True
    for code_key in ("exitCode", "exit_code"):
        code = item.get(code_key)
        if code is not None and not isinstance(code, bool) and code != 0:
            return True
    return bool(_item_error_text(item))


async def _trace_tool(
    item,
    method,
    tools,
    trace_sink,
    on_step,
    show_commands,
    started_map=None,
    *,
    cycle_override: str | None = None,
    action_override: str | None = None,
):
    kind, key = item["type"], item["id"]
    if trace_sink is None:
        return
    preview_raw = _tool_preview(item, show_commands=show_commands)
    if key not in tools:
        tool_num = sum(1 for e in trace_sink if isinstance(e, dict) and e.get("cycle") not in {"cli", "attachment"}) + 1
        tools[key] = {
            "cycle": cycle_override if cycle_override is not None else f"tool #{tool_num}",
            "action": _redact(str(action_override or item.get("tool") or kind))[:80],
            "preview": _redact(preview_raw)[:160],
        }
        trace_sink.append(tools[key])
        if started_map is not None and method == "item/started":
            started_map[key] = time.monotonic()
    elif not tools[key].get("preview") and preview_raw:
        tools[key]["preview"] = _redact(preview_raw)[:160]

    prev_status = str(tools[key].get("status") or "").lower()
    is_err = _item_is_error(item)
    if method == "item/started":
        if prev_status not in {"success", "error"}:
            tools[key]["status"] = "error" if is_err else "running"
    else:
        tools[key]["status"] = "error" if is_err else "success"
        dur = _item_duration_s(item, started_map.pop(key, None) if started_map is not None else None)
        if dur is not None and not tools[key].get("preview"):
            tools[key]["elapsed"] = f"{dur}s"
        if is_err:
            err_txt = _item_error_text(item)
            if err_txt:
                tools[key]["error"] = _redact(err_txt)[:160]
    if on_step:
        with contextlib.suppress(Exception):
            await on_step(list(trace_sink))


async def _turn(proc, result, *, cwd, prompt, images, model, effort, yolo,
                on_chunk, trace_sink, on_step, show_commands,
                request_summary: bool = True, prior_thinking: list | tuple = ()):
    settings = {
        "cwd": cwd, "ephemeral": True, "approvalPolicy": "never",
        "sandbox": "danger-full-access" if yolo else "workspace-write",
    }
    if model:
        settings["model"] = model
    thread = await _request(proc, 2, "thread/start", settings)
    thread_id = thread["thread"]["id"]
    inputs = [{"type": "text", "text": prompt}]
    inputs.extend({"type": "localImage", "path": path} for path in images)
    params = {"threadId": thread_id, "input": inputs}
    if effort:
        params["effort"] = effort
    if request_summary:
        params["summary"] = "detailed"
    start = time.monotonic()
    pending = deque()
    response = await _request(proc, 3, "turn/start", params, pending, thread_id=thread_id)
    turn_id = response["turn"]["id"]
    texts = {}
    tools = {}
    tool_started = {}
    seen_attachments: set[str] = set()
    reasoning_order: list[str] = []
    reasoning_items: dict[str, str] = {}
    summary_parts: dict[str, dict[int, str]] = {}
    content_parts: dict[str, dict[int, str]] = {}
    reasoning_meta: dict[str, dict] = {}
    reasoning_tokens = 0
    first_cached = None

    def _register_reasoning(rk: str, *, started_ms=None, completed_ms=None):
        if rk not in reasoning_meta:
            reasoning_order.append(rk)
            reasoning_meta[rk] = {
                "started_ms": started_ms,
                "completed_ms": completed_ms,
            }
        else:
            if started_ms is not None and reasoning_meta[rk].get("started_ms") is None:
                reasoning_meta[rk]["started_ms"] = started_ms
            if completed_ms is not None:
                reasoning_meta[rk]["completed_ms"] = completed_ms

    def _reasoning_total_duration_s() -> float | None:
        total = 0.0
        found = False
        for meta in reasoning_meta.values():
            s_ms = meta.get("started_ms")
            c_ms = meta.get("completed_ms")
            if (
                isinstance(s_ms, (int, float)) and not isinstance(s_ms, bool)
                and isinstance(c_ms, (int, float)) and not isinstance(c_ms, bool)
                and c_ms >= s_ms
            ):
                total += (float(c_ms) - float(s_ms)) / 1000.0
                found = True
        return round(total, 2) if found else None

    def _select_reasoning_text(rk: str) -> str:
        s_map = summary_parts.get(rk) or {}
        s_joined = "\n\n".join(s_map[i] for i in sorted(s_map) if str(s_map[i] or "").strip()).strip()
        item_txt = str(reasoning_items.get(rk) or "").strip()
        if item_txt and (not s_joined or len(item_txt) > len(s_joined)):
            return item_txt
        if s_joined:
            return s_joined
        c_map = content_parts.get(rk) or {}
        return "\n\n".join(c_map[i] for i in sorted(c_map) if str(c_map[i] or "").strip()).strip()

    def _publish_thinking(*, final: bool = False):
        scrub = _redact if final else _redact_stream
        steps = []
        used = 0
        for rk in reasoning_order:
            if len(steps) >= 32:
                break
            raw_txt = _select_reasoning_text(rk)
            if not raw_txt:
                continue
            rtxt = scrub(raw_txt)
            lim = min(60000, 60000 - used)
            if lim <= 1:
                break
            if len(rtxt) > lim:
                rtxt = rtxt[:lim - 1].rstrip() + "…"
            title, body = _split_reasoning_title(rtxt)
            used += len(body)
            steps.append({"step": len(steps) + 1, "title": title, "text": body})
        if not steps and (reasoning_meta or reasoning_tokens > 0):
            if final:
                details = []
                dur = _reasoning_total_duration_s()
                if dur is not None and dur > 0:
                    details.append(f"{dur:.2f}с" if dur < 10 else f"{dur:.1f}с")
                if reasoning_tokens > 0:
                    details.append(f"{reasoning_tokens} ток.")
                suffix = f" ({', '.join(details)})" if details else ""
                steps = [{
                    "step": 1,
                    "title": "скрыто сервером",
                    "text": f"Модель размышляла{suffix} - сервер OpenAI не передал текст summary для этой модели.",
                }]
            elif reasoning_meta:
                steps = [{"step": 1, "title": "анализ", "text": "Модель размышляет…"}]
        if not steps:
            return
        result.thinking_steps = steps
        if isinstance(getattr(on_chunk, "state", None), dict):
            combined = []
            for item in (*prior_thinking, *steps):
                if not isinstance(item, dict):
                    continue
                entry = dict(item)
                entry["step"] = len(combined) + 1
                combined.append(entry)
            on_chunk.state["thinking_steps"] = combined

    async def _notify_runner():
        if isinstance(getattr(on_chunk, "state", None), dict):
            _runner = on_chunk.state.get("_runner")
            if callable(_runner):
                with contextlib.suppress(Exception):
                    await _runner()

    while True:
        event = pending.popleft() if pending else await _receive(proc)
        method = event.get("method")
        data = event.get("params") or {}
        if not isinstance(data, dict):
            continue
        if data.get("threadId") != thread_id or data.get("turnId", turn_id) != turn_id:
            continue
        if method == "turn/completed":
            turn = data["turn"]
            if turn["id"] != turn_id:
                continue
            for item in turn.get("items", ()):
                if item["type"] in _TOOLS:
                    result.used_tools = True
                    await _trace_tool(item, "item/completed", tools, trace_sink, on_step, show_commands, tool_started)
                elif item["type"] == "agentMessage" and item.get("text"):
                    texts[item["id"]] = item["text"]
                elif item["type"] == "reasoning":
                    rk = item.get("id") or f"r_{len(reasoning_order)}"
                    _register_reasoning(rk, started_ms=item.get("startedAtMs"), completed_ms=item.get("completedAtMs"))
                    rtxt = _extract_reasoning_text(item)
                    if rtxt and len(rtxt) >= len(reasoning_items.get(rk, "")):
                        reasoning_items[rk] = rtxt
            _publish_thinking(final=True)
            result.text = _redact("\n\n".join(texts.values()))
            if turn["status"] != "completed":
                result.error = _error_message(turn["error"]) if turn.get("error") else "Codex turn interrupted"
            return
        if method == "error" and not data.get("willRetry"):
            result.error = _error_message(data["error"])
            return
        if method == "thread/tokenUsage/updated":
            tu = data.get("tokenUsage") if isinstance(data.get("tokenUsage"), dict) else {}
            total = tu.get("total") if isinstance(tu.get("total"), dict) else {}
            last = tu.get("last") if isinstance(tu.get("last"), dict) else total
            ctx_in = safe_nonneg_int(last["inputTokens"] if last.get("inputTokens") is not None else total.get("inputTokens"))
            cached = safe_nonneg_int(last["cachedInputTokens"] if last.get("cachedInputTokens") is not None else total.get("cachedInputTokens"))
            if first_cached is None and (ctx_in or cached):
                first_cached = cached
            prior_ctx = min(ctx_in, int(first_cached if first_cached is not None else cached))
            fresh_in = max(0, ctx_in - prior_ctx)
            out_tok = safe_nonneg_int(total.get("outputTokens"))
            think_tok = safe_nonneg_int(total.get("reasoningOutputTokens") or last.get("reasoningOutputTokens"))
            if think_tok > reasoning_tokens:
                reasoning_tokens = think_tok
            tot_tok = safe_nonneg_int(total.get("totalTokens")) or (ctx_in + out_tok)
            result.usage = {
                "input_tokens": ctx_in,
                "output_tokens": out_tok,
                "total_tokens": tot_tok,
            }
            if prior_ctx > 0 or cached > 0 or think_tok > 0:
                result.usage.update({
                    "cached_tokens": cached,
                    "context_tokens": ctx_in,
                    "prior_context_tokens": prior_ctx,
                    "fresh_input_tokens": fresh_in,
                    "reasoning_tokens": think_tok,
                })
            if isinstance(getattr(on_chunk, "state", None), dict):
                on_chunk.state["input_tokens"] = ctx_in
                on_chunk.state["output_tokens"] = out_tok
                on_chunk.state["total_tokens"] = tot_tok
                if prior_ctx > 0 or cached > 0 or think_tok > 0:
                    on_chunk.state["usage_meta"] = dict(result.usage)
            continue
        if method == "item/reasoning/summaryPartAdded":
            rk = data.get("itemId") or "r_0"
            _register_reasoning(rk)
            idx = safe_nonneg_int(data.get("summaryIndex"))
            summary_parts.setdefault(rk, {}).setdefault(idx, "")
            continue
        if method in ("item/reasoning/summaryTextDelta", "item/reasoning/textDelta"):
            rk = data.get("itemId") or "r_0"
            _register_reasoning(rk)
            is_summary = method == "item/reasoning/summaryTextDelta"
            target_store = summary_parts if is_summary else content_parts
            idx = safe_nonneg_int(data.get("summaryIndex" if is_summary else "contentIndex"))
            pmap = target_store.setdefault(rk, {})
            cur_part = pmap.get(idx, "")
            if len(cur_part) < _RAW_REASONING_CAP:
                pmap[idx] = (cur_part + str(data.get("delta") or ""))[:_RAW_REASONING_CAP]
            _publish_thinking(final=False)
            await _notify_runner()
            continue
        if method == "item/agentMessage/delta":
            key = data["itemId"]
            texts[key] = texts.get(key, "") + data["delta"]
        elif method in ("item/started", "item/completed"):
            item = data["item"]
            kind, key = item["type"], item["id"]
            if kind == "userMessage":
                content = item.get("content")
                if isinstance(content, list):
                    for idx, elem in enumerate(content):
                        if isinstance(elem, dict) and elem.get("type") in ("localImage", "image"):
                            img_raw = str(elem.get("path") or elem.get("url") or f"image_{idx + 1}")
                            img_label = _safe_image_label(img_raw)
                            att_key = f"att:{img_label}:{idx}"
                            if att_key in seen_attachments and method == "item/started":
                                continue
                            seen_attachments.add(att_key)
                            await _trace_tool(
                                {
                                    "type": "imageView",
                                    "id": att_key,
                                    "path": img_label,
                                    "startedAtMs": item.get("startedAtMs"),
                                    "completedAtMs": item.get("completedAtMs"),
                                },
                                method,
                                tools,
                                trace_sink,
                                on_step,
                                show_commands,
                                tool_started,
                                cycle_override="attachment",
                                action_override="image",
                            )
                continue
            if kind in _TOOLS:
                result.used_tools = True
                await _trace_tool(item, method, tools, trace_sink, on_step, show_commands, tool_started)
                continue
            if kind == "reasoning":
                _register_reasoning(key, started_ms=item.get("startedAtMs"), completed_ms=item.get("completedAtMs"))
                txt = _extract_reasoning_text(item)
                if txt and len(txt) >= len(reasoning_items.get(key, "")):
                    reasoning_items[key] = txt
                _publish_thinking(final=False)
                await _notify_runner()
                continue
            if kind != "agentMessage" or method != "item/completed" or not item.get("text"):
                continue
            texts[key] = item["text"]
        else:
            continue
        combined = _redact_stream("\n\n".join(texts.values()))
        if combined != result.text:
            result.text = combined
            if on_chunk:
                with contextlib.suppress(Exception):
                    await on_chunk(combined, time.monotonic() - start)


async def run_app_server(proc, *, timeout, pgid: int | None = None, **options) -> TurnResult | None:
    owned_pgid = pgid if pgid is not None else _owned_pgid(getattr(proc, "pid", None))
    result = TurnResult()
    try:
        try:
            await asyncio.wait_for(_initialize(proc), min(_INITIALIZE_TIMEOUT, timeout / 2))
        except (asyncio.TimeoutError, _ProtocolError, ConnectionError):
            return None
        try:
            await _turn(proc, result, **options)
        except _ProtocolError as exc:
            result.error = str(exc)
        except (OSError, ValueError, KeyError, TypeError):
            result.error = "Invalid or incomplete Codex app-server response"
        return result
    finally:
        kill_process_tree(proc, pgid=owned_pgid)
        proc.stdin.close()

        async def drain_stdout():
            while await proc.stdout.read(65536):
                pass

        with contextlib.suppress(asyncio.TimeoutError, OSError):
            await asyncio.wait_for(asyncio.gather(drain_stdout(), proc.wait()), timeout=2)
