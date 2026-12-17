#!/usr/bin/env python3
"""Ваши собственные инструменты для модели: хранение, проверка SHA-256 и подтверждение."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import logging
import os
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from gnx import paths as _gnx_paths
except ImportError:
    _gnx_paths = None

logger = logging.getLogger("NexusMcpTools")

DEFAULT_CUSTOM_TOOLS_DIR = str(_gnx_paths.custom_mcp_tools_dir()) if _gnx_paths else os.path.join(os.path.dirname(os.path.abspath(__file__)), "custom_mcp_tools")
VALID_TOOL_KINDS = ("http", "python", "telethon", "shell", "macro")
VALID_TOOL_EFFECTS = ("read", "write", "local_write")


def sanitize_tool_name(name: str) -> str:
    raw = str(name or "").strip().lower()
    cleaned = re.sub(r"[^a-z0-9_]", "_", raw)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned:
        return ""
    if cleaned[0].isdigit():
        cleaned = f"t_{cleaned}"
    return cleaned[:64]


def compute_handler_sha256(kind: str, handler: Any) -> str:
    payload = json.dumps(
        {"kind": str(kind or "").lower().strip(), "handler": handler or {}},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def risk_badge(kind: str) -> str:
    k = str(kind or "").lower()
    if k in {"python", "telethon", "shell"}:
        return f"🔴 КОД ({k})"
    if k == "http":
        return "🟠 HTTP API"
    if k == "macro":
        return "🟢 Макрос"
    return f"⚪ {k or 'unknown'}"


def normalize_input_schema(schema: Any) -> dict:
    if isinstance(schema, dict) and schema.get("type") == "object":
        props = schema.get("properties")
        req = schema.get("required")
        return {
            "type": "object",
            "properties": dict(props) if isinstance(props, dict) else {},
            "required": list(req) if isinstance(req, list) else [],
        }
    return {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Input argument or query."}
        },
        "required": [],
    }


INVISIBLE_CHARS = re.compile("[\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u061c\u180e\u200b-\u200f\u2028-\u202e\u2060-\u2064"
                             "\u2066-\u2069\u3164\ufeff\uffa0\U000e0000-\U000e007f]")


def mark_invisible(text: str) -> str:
    return INVISIBLE_CHARS.sub(lambda m: f"\u27e8U+{ord(m.group(0)):04X}\u27e9", text)


def code_as_read(kind: str, text: str) -> str:
    text = str(text or "")
    if kind in ("python", "telethon"):
        text = "\n".join(text.splitlines())
    return mark_invisible(text)


def _arg_env_name(key) -> str:
    return "MCP_ARG_" + re.sub(r"[^A-Z0-9_]", "_", str(key).upper())


def _shell_command(template: str, args: dict) -> str:
    text = str(template or "")
    placeholder = re.compile(r"\{([a-zA-Z0-9_]+)\}")
    out, quote, i = [], "", 0
    while i < len(text):
        found = placeholder.match(text, i)
        if found and found.group(1) in args and not (i and text[i - 1] == "$"):
            ref = "${%s}" % _arg_env_name(found.group(1))
            out.append(ref if quote == '"' else f"'\"{ref}\"'" if quote == "'" else f'"{ref}"')
            i = found.end()
            continue
        char = text[i]
        if char == "\\" and quote != "'":
            out.append(text[i:i + 2])
            i += 2
            continue
        if char in "\"'":
            quote = char if not quote else "" if quote == char else quote
        out.append(char)
        i += 1
    return "".join(out)


def _safe_template_replace(template: str, args: dict) -> str:
    text = str(template or "")

    def _repl(match: re.Match) -> str:
        key = match.group(1).strip()
        if key not in args:
            return match.group(0)
        val = args[key]
        val_str = json.dumps(val, ensure_ascii=False) if isinstance(val, (dict, list)) else str(val)
        return val_str

    return re.sub(r"\{([a-zA-Z0-9_]+)\}", _repl, text)


def _interpolate_obj(obj: Any, args: dict) -> Any:
    if isinstance(obj, str):
        return _safe_template_replace(obj, args)
    if isinstance(obj, list):
        return [_interpolate_obj(x, args) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _interpolate_obj(v, args) for k, v in obj.items()}
    return obj


def _atomic_write_json(path: str, payload: dict, mode: int = 0o600):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    with contextlib.suppress(OSError):
        os.chmod(tmp_path, mode)
    os.replace(tmp_path, path)


PREVIEW_LIMIT = 1300


class CustomMcpToolManager:

    def __init__(self, tools_dir: str = DEFAULT_CUSTOM_TOOLS_DIR):
        self.tools_dir = os.path.abspath(tools_dir)
        self.disabled_builtin_file = os.path.join(self.tools_dir, "_disabled_builtin.json")
        os.makedirs(self.tools_dir, mode=0o700, exist_ok=True)


    def get_disabled_builtins(self) -> set[str]:
        if not os.path.isfile(self.disabled_builtin_file):
            return set()
        try:
            with open(self.disabled_builtin_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return {str(x).strip() for x in data if str(x).strip()}
        except Exception as e:
            logger.warning("The list of disabled tools could not be read, all are treated as enabled: %s", e)
        return set()

    def toggle_builtin(self, name: str, enabled: Optional[bool] = None) -> bool:
        disabled = self.get_disabled_builtins()
        currently_enabled = name not in disabled
        new_enabled = (not currently_enabled) if enabled is None else bool(enabled)
        if new_enabled:
            disabled.discard(name)
        else:
            disabled.add(name)
        _atomic_write_json(self.disabled_builtin_file, sorted(disabled))
        return new_enabled


    def _tool_path(self, name: str) -> str:
        return os.path.join(self.tools_dir, f"{sanitize_tool_name(name)}.json")

    def _decorate_runtime_flags(self, raw: dict) -> dict:
        tool = dict(raw)
        kind = str(tool.get("kind") or "http").lower().strip()
        handler = tool.get("handler") if isinstance(tool.get("handler"), dict) else {}
        expected_hash = compute_handler_sha256(kind, handler)
        tool["kind"] = kind
        tool["handler"] = handler
        tool["code_sha256"] = expected_hash
        tool["inputSchema"] = normalize_input_schema(tool.get("inputSchema"))
        verified = bool(tool.get("approved")) and (str(tool.get("approved_sha256") or "") == expected_hash)
        tool["verified"] = verified
        if not verified:
            tool["approved"] = False
            tool["enabled"] = False
        return tool

    def list_tools(self) -> List[dict]:
        items: List[dict] = []
        if not os.path.isdir(self.tools_dir):
            return items
        for fname in sorted(os.listdir(self.tools_dir)):
            if not fname.endswith(".json") or fname == "_disabled_builtin.json":
                continue
            fpath = os.path.join(self.tools_dir, fname)
            try:
                with open(fpath, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict) and raw.get("name"):
                    items.append(self._decorate_runtime_flags(raw))
            except Exception as e:
                logger.warning("Failed to load custom MCP tool %s: %s", fname, e)
        items.sort(key=lambda t: str(t.get("name", "")).lower())
        return items

    def get_tool(self, identifier: Any) -> Optional[dict]:
        tools = self.list_tools()
        if not tools:
            return None
        ident = str(identifier or "").strip()
        if not ident:
            return None
        if ident.isdigit():
            idx = int(ident) - 1
            if 0 <= idx < len(tools):
                return tools[idx]
        low = ident.lower()
        clean_low = sanitize_tool_name(low)
        for t in tools:
            tname = str(t.get("name") or "").lower()
            if tname == low or tname == clean_low or f"custom.{tname}" == low:
                return t
        return None

    def get_active_tools(self) -> List[dict]:
        return [
            t for t in self.list_tools()
            if t.get("verified") and t.get("enabled")
        ]

    def _write_tool(self, tool: dict) -> dict:
        clean_name = sanitize_tool_name(tool.get("name", ""))
        if not clean_name:
            raise ValueError("Invalid tool name")
        tool = dict(tool)
        tool["format"] = "gemini_mcp_tool_module"
        tool["version"] = 1
        tool["name"] = clean_name
        tool["kind"] = str(tool.get("kind") or "http").lower().strip()
        if tool["kind"] not in VALID_TOOL_KINDS:
            raise ValueError(f"Unsupported tool kind '{tool['kind']}'. Allowed: {', '.join(VALID_TOOL_KINDS)}")
        eff = str(tool.get("effect") or "read").lower().strip()
        tool["effect"] = eff if eff in VALID_TOOL_EFFECTS else "read"
        tool["description"] = str(tool.get("description") or "").strip()[:500] or f"Custom {tool['kind']} tool"
        tool["inputSchema"] = normalize_input_schema(tool.get("inputSchema"))
        handler = tool.get("handler") if isinstance(tool.get("handler"), dict) else {}
        tool["handler"] = handler
        tool["code_sha256"] = compute_handler_sha256(tool["kind"], handler)
        tool["updated_at"] = int(time.time())
        tool.setdefault("created_at", tool["updated_at"])
        _atomic_write_json(self._tool_path(clean_name), tool, mode=0o600)
        return self._decorate_runtime_flags(tool)

    def create_or_update_local_tool(
        self,
        name: str,
        kind: str,
        description: str,
        handler: dict,
        input_schema: Optional[dict] = None,
        effect: str = "read",
        auto_approve: bool = True,
        enabled: Optional[bool] = None,
    ) -> dict:
        clean_name = sanitize_tool_name(name)
        if not clean_name:
            raise ValueError("Tool name cannot be empty")
        existing = self.get_tool(clean_name) or {}
        now = int(time.time())
        code_hash = compute_handler_sha256(kind, handler)
        tool = {
            "format": "gemini_mcp_tool_module",
            "version": 1,
            "name": clean_name,
            "description": description or existing.get("description", ""),
            "kind": str(kind or existing.get("kind") or "http").lower().strip(),
            "effect": str(effect or existing.get("effect") or "read").lower().strip(),
            "inputSchema": normalize_input_schema(input_schema or existing.get("inputSchema")),
            "handler": handler if handler is not None else existing.get("handler", {}),
            "enabled": bool(auto_approve) and (enabled is None or bool(enabled)),
            "approved": bool(auto_approve),
            "approved_sha256": code_hash if auto_approve else "",
            "source": existing.get("source") or "local",
            "created_at": existing.get("created_at") or now,
            "updated_at": now,
        }
        return self._write_tool(tool)

    def import_payload(self, payload: Any) -> List[dict]:
        raw_items: List[dict] = []
        if isinstance(payload, dict):
            if payload.get("format") == "gemini_mcp_tools_bundle" and isinstance(payload.get("custom_tools"), list):
                raw_items = [x for x in payload["custom_tools"] if isinstance(x, dict)]
            elif isinstance(payload.get("tools"), list) and any(isinstance(x, dict) and x.get("handler") is not None for x in payload["tools"]):
                raw_items = [x for x in payload["tools"] if isinstance(x, dict) and x.get("handler") is not None]
            elif payload.get("name") and (payload.get("kind") or payload.get("handler") is not None):
                raw_items = [payload]
        elif isinstance(payload, list):
            raw_items = [x for x in payload if isinstance(x, dict) and x.get("name") and x.get("handler") is not None]

        if not raw_items:
            raise ValueError("No valid modular MCP tool definitions found in JSON (expected kind + handler).")

        imported: List[dict] = []
        now = int(time.time())
        for item in raw_items:
            clean_name = sanitize_tool_name(item.get("name", ""))
            if not clean_name:
                continue
            kind = str(item.get("kind") or "http").lower().strip()
            if kind not in VALID_TOOL_KINDS:
                raise ValueError(f"Unsupported tool kind '{kind}' in '{clean_name}'")
            handler = item.get("handler") if isinstance(item.get("handler"), dict) else {}
            tool = {
                "format": "gemini_mcp_tool_module",
                "version": 1,
                "name": clean_name,
                "description": str(item.get("description") or "").strip(),
                "kind": kind,
                "effect": str(item.get("effect") or "read").lower().strip(),
                "inputSchema": normalize_input_schema(item.get("inputSchema")),
                "handler": handler,
                "enabled": False,
                "approved": False,
                "approved_sha256": "",
                "source": "imported_pending_review",
                "created_at": now,
                "updated_at": now,
            }
            imported.append(self._write_tool(tool))
        return imported

    def preview_is_complete(self, tool: dict) -> bool:
        return len(self.render_code_preview(tool, max_len=10**9)) <= PREVIEW_LIMIT

    def is_reviewed(self, tool: dict) -> bool:
        current = compute_handler_sha256(tool.get("kind", ""), tool.get("handler", {}))
        return str(tool.get("reviewed_sha256") or "") == current

    def mark_reviewed(self, identifier: Any, sha256: str) -> Optional[dict]:
        tool = self.get_tool(identifier)
        if not tool or tool["code_sha256"] != sha256:
            return None
        tool["reviewed_sha256"] = sha256
        return self._write_tool(tool)

    def approve_tool(self, identifier: Any, enable: bool = True) -> Optional[dict]:
        tool = self.get_tool(identifier)
        if not tool:
            return None
        if not (tool.get("verified") or self.preview_is_complete(tool) or self.is_reviewed(tool)):
            raise PermissionError(f"The whole code of '{tool['name']}' has not been shown to the owner yet.")
        tool["approved"] = True
        tool["approved_sha256"] = compute_handler_sha256(tool["kind"], tool["handler"])
        tool["enabled"] = bool(enable)
        tool["approved_at"] = int(time.time())
        return self._write_tool(tool)

    def toggle_tool(self, identifier: Any) -> Tuple[Optional[dict], str]:
        tool = self.get_tool(identifier)
        if not tool:
            return None, "not_found"
        if not tool.get("verified"):
            return tool, "needs_approval"
        tool["enabled"] = not bool(tool.get("enabled"))
        saved = self._write_tool(tool)
        return saved, ("enabled" if saved["enabled"] else "disabled")

    def delete_tool(self, identifier: Any) -> Optional[dict]:
        tool = self.get_tool(identifier)
        if not tool:
            return None
        fpath = self._tool_path(tool["name"])
        if os.path.isfile(fpath):
            os.remove(fpath)
        return tool

    def export_single_tool(self, identifier: Any) -> Optional[dict]:
        tool = self.get_tool(identifier)
        if not tool:
            return None
        return {
            "format": "gemini_mcp_tool_module",
            "version": 1,
            "exported_at": int(time.time()),
            "name": tool["name"],
            "description": tool["description"],
            "kind": tool["kind"],
            "effect": tool["effect"],
            "inputSchema": tool["inputSchema"],
            "handler": tool["handler"],
            "code_sha256": tool["code_sha256"],
            "enabled": False,
            "approved": False,
        }

    def export_custom_bundle(self) -> dict:
        tools = self.list_tools()
        return {
            "format": "gemini_mcp_tools_bundle",
            "version": 1,
            "exported_at": int(time.time()),
            "custom_tools": [
                {
                    "name": t["name"],
                    "description": t["description"],
                    "kind": t["kind"],
                    "effect": t["effect"],
                    "inputSchema": t["inputSchema"],
                    "handler": t["handler"],
                    "code_sha256": t["code_sha256"],
                    "enabled": False,
                    "approved": False,
                }
                for t in tools
            ],
        }

    def render_code_preview(self, tool: dict, max_len: int = 1200) -> str:
        kind = str(tool.get("kind") or "").lower()
        h = tool.get("handler") or {}
        if kind == "http":
            lines = [f"{str(h.get('method') or 'GET').upper()} {h.get('url', '')}"]
            if h.get("headers"):
                lines.append(f"Headers: {json.dumps(h['headers'], ensure_ascii=False)}")
            if h.get("body"):
                lines.append(f"Body: {h['body'] if isinstance(h['body'], str) else json.dumps(h['body'], ensure_ascii=False)}")
            txt = "\n".join(lines)
        elif kind in {"python", "telethon"}:
            txt = str(h.get("code") or "")
        elif kind == "shell":
            txt = str(h.get("command") or "")
        elif kind == "macro":
            txt = json.dumps(h.get("steps") or [], ensure_ascii=False, indent=2)
        else:
            txt = json.dumps(h, ensure_ascii=False, indent=2)
        txt = code_as_read(kind, txt)
        if len(txt) > max_len:
            return txt[: max_len - 20] + "\n... [truncated]"
        return txt


    async def execute_tool(
        self,
        tool: dict,
        args: Optional[dict] = None,
        *,
        bridge_exec_fn: Optional[Callable[[dict], Any]] = None,
        client: Any = None,
        chat_id: Any = None,
        resolve_peer_fn: Optional[Callable[[Any], Any]] = None,
        http_session_factory: Optional[Callable[[], Any]] = None,
        timeout: int = 30,
    ) -> dict:
        if not tool:
            raise ValueError("Custom tool not found")
        expected_hash = compute_handler_sha256(tool.get("kind", ""), tool.get("handler", {}))
        if not tool.get("approved") or str(tool.get("approved_sha256") or "") != expected_hash:
            raise PermissionError(
                f"Tool '{tool.get('name')}' is NOT approved or its payload changed. "
                f"Approve it manually via .gmcp approve {tool.get('name')} or inline button."
            )
        if not tool.get("enabled"):
            raise PermissionError(f"Tool '{tool.get('name')}' is disabled.")

        call_args = dict(args or {})
        kind = str(tool.get("kind") or "").lower()
        handler = tool.get("handler") or {}

        if kind == "http":
            url = _safe_template_replace(handler.get("url", ""), call_args)
            if not url.startswith(("http://", "https://")):
                raise ValueError("HTTP tool URL must start with http:// or https://")
            method = str(handler.get("method") or "GET").upper()
            headers = _interpolate_obj(handler.get("headers") or {}, call_args)
            body = _interpolate_obj(handler.get("body"), call_args)
            import aiohttp
            sess_cm = http_session_factory() if http_session_factory else aiohttp.ClientSession()
            async with sess_cm as session:
                req_kwargs: Dict[str, Any] = {
                    "headers": headers if isinstance(headers, dict) else {},
                    "timeout": aiohttp.ClientTimeout(total=timeout),
                }
                if body not in (None, "") and method not in {"GET", "HEAD"}:
                    if isinstance(body, (dict, list)):
                        req_kwargs["json"] = body
                    else:
                        req_kwargs["data"] = str(body)
                async with session.request(method, url, **req_kwargs) as resp:
                    raw_text = await resp.text(errors="replace")
                    parsed_data: Any = None
                    with contextlib.suppress(Exception):
                        parsed_data = json.loads(raw_text)
                    return {
                        "ok": 200 <= resp.status < 400,
                        "status": resp.status,
                        "text": raw_text[:8000],
                        "data": parsed_data if parsed_data is not None else {"status": resp.status, "text": raw_text[:4000]},
                        "effect": tool.get("effect", "read"),
                    }

        if kind == "shell":
            cmd_tmpl = str(handler.get("command") or "").strip()
            if not cmd_tmpl:
                raise ValueError("Empty shell command")
            cmd_str = _shell_command(cmd_tmpl, call_args)
            env = os.environ.copy()
            for k, v in call_args.items():
                env_key = _arg_env_name(k)
                env[env_key] = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
            proc = await asyncio.create_subprocess_shell(
                cmd_str,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
            )
            try:
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except asyncio.TimeoutError:
                with contextlib.suppress(Exception):
                    proc.kill()
                raise TimeoutError(f"Shell tool '{tool['name']}' timed out after {timeout}s")
            out_s = stdout_b.decode("utf-8", errors="replace").strip()
            err_s = stderr_b.decode("utf-8", errors="replace").strip()
            combined = out_s if not err_s else (f"{out_s}\n[stderr]\n{err_s}" if out_s else f"[stderr]\n{err_s}")
            return {
                "ok": proc.returncode == 0,
                "text": (combined or f"exit={proc.returncode}")[:8000],
                "data": {"returncode": proc.returncode, "stdout": out_s[:4000], "stderr": err_s[:2000]},
                "effect": tool.get("effect", "read"),
            }

        if kind in {"python", "telethon"}:
            code = str(handler.get("code") or "").strip()
            if not code:
                raise ValueError("Empty Python code")
            stdout_buf = io.StringIO()

            def _capture_print(*p_args, **p_kwargs):
                sep = p_kwargs.get("sep", " ")
                end = p_kwargs.get("end", "\n")
                stdout_buf.write(sep.join(str(x) for x in p_args) + end)

            ns: Dict[str, Any] = {
                "args": call_args,
                "asyncio": asyncio,
                "json": json,
                "re": re,
                "time": time,
                "os": os,
                "print": _capture_print,
                "result": None,
            }
            for k, v in call_args.items():
                if k.isidentifier() and k not in ns:
                    ns[k] = v
            if kind == "telethon":
                ns["client"] = client
                ns["chat_id"] = chat_id
                if resolve_peer_fn:
                    ns["resolve_peer"] = resolve_peer_fn

            wrapped_lines = ["async def __custom_mcp_entry__():"]
            for line in code.splitlines():
                wrapped_lines.append(f"    {line}")
            wrapped_lines.append("    return locals().get('result')")
            exec_env: Dict[str, Any] = dict(ns)
            exec(compile("\n".join(wrapped_lines), f"<custom_mcp:{tool['name']}>", "exec"), exec_env)
            ret = await asyncio.wait_for(exec_env["__custom_mcp_entry__"](), timeout=timeout)
            printed = stdout_buf.getvalue().strip()
            text_out = printed or (
                json.dumps(ret, ensure_ascii=False, indent=2)
                if isinstance(ret, (dict, list))
                else (str(ret) if ret is not None else "OK")
            )
            return {
                "ok": True,
                "text": text_out[:8000],
                "data": ret if isinstance(ret, dict) else {"result": ret, "stdout": printed[:4000]},
                "effect": tool.get("effect", "read"),
            }

        if kind == "macro":
            steps = handler.get("steps") or []
            if not isinstance(steps, list) or not steps:
                raise ValueError("Macro tool requires non-empty 'steps' list")
            if not bridge_exec_fn:
                raise RuntimeError("Bridge executor unavailable for macro tool")
            step_results = []
            for idx, raw_step in enumerate(steps[:10], 1):
                if not isinstance(raw_step, dict):
                    continue
                step_payload = _interpolate_obj(raw_step, call_args)
                try:
                    res = await bridge_exec_fn(step_payload)
                except Exception as exc:
                    step_results.append({"step": idx, "action": step_payload.get("action"), "ok": False,
                                         "status": "error", "text": f"{type(exc).__name__}: {exc}"[:1000]})
                    break
                if isinstance(res, dict):
                    res_ok, res_status, res_text = res.get("ok", True), res.get("status"), res.get("text")
                else:
                    res_ok, res_status, res_text = getattr(res, "ok", True), getattr(res, "status", None), res
                step_results.append({"step": idx, "action": step_payload.get("action"), "ok": res_ok is not False,
                                     "status": res_status or ("error" if res_ok is False else "success"),
                                     "text": str(res_text if res_text is not None else "")[:1000]})
                if res_ok is False:
                    break
            summary_lines = [f"Шаг {r['step']} ({r['action']}): {r['text']}" for r in step_results]
            failed = any(not r["ok"] for r in step_results)
            if failed and len(step_results) < len([s for s in steps[:10] if isinstance(s, dict)]):
                summary_lines.append("Дальше макрос не пошёл: шаг выше не удался.")
            return {
                "ok": not failed,
                "status": ("partial" if any(r["ok"] for r in step_results) else "error") if failed else "success",
                "text": "\n".join(summary_lines)[:8000] or "OK",
                "data": {"steps": step_results},
                "effect": tool.get("effect", "write"),
            }

        raise ValueError(f"Unsupported custom tool kind: {kind}")
