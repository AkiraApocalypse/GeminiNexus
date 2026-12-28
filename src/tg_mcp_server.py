#!/usr/bin/env python3
"""Программа-посредник между CLI-агентом и модулем (MCP)."""

import sys
import json
import asyncio
import os


def resolve_socket_path() -> str:
    env_sock = str(os.environ.get("GEMINI_MCP_SOCKET") or "").strip()
    if env_sock:
        return env_sock
    if hasattr(os, "getuid"):
        uid = os.getuid()
        uid_sock = f"/tmp/gemini_mcp_ipc_{uid}.sock"
        if os.path.exists(uid_sock):
            return uid_sock
        legacy_sock = "/tmp/gemini_mcp_ipc.sock"
        if os.path.lexists(legacy_sock):
            try:
                if os.lstat(legacy_sock).st_uid == uid:
                    return legacy_sock
            except OSError:
                pass
        return uid_sock
    return "/tmp/gemini_mcp_ipc.sock"


SOCKET_PATH = resolve_socket_path()

def log(*args):
    print("[tg-mcp-server]", *args, file=sys.stderr, flush=True)


_FALLBACK_EXCLUDED_TOOLS = frozenset({
    "telegram_eval",
    "telegram_script",
    "telegram_reaction_paid_send",
    "telegram_account_web_authorization_revoke",
    "telegram_account_web_authorizations_reset",
    "telegram_account_general_settings_set",
    "telegram_agent_context_clear",
    "telegram_agent_context_prune",
})


def _filter_fallback_tools(tools: list) -> list:
    return [
        t for t in tools
        if isinstance(t, dict) and t.get("name") not in _FALLBACK_EXCLUDED_TOOLS
    ]


def _tools_from_static_catalog(cat: dict) -> list:
    action_metadata = cat.get("action_metadata")
    if not isinstance(action_metadata, dict):
        return []
    action_schemas = cat.get("action_schemas") if isinstance(cat.get("action_schemas"), dict) else {}
    param_schemas = cat.get("parameter_schemas") if isinstance(cat.get("parameter_schemas"), dict) else {}
    tools = []
    for canonical, meta in sorted(action_metadata.items()):
        if canonical in _FALLBACK_EXCLUDED_TOOLS or not isinstance(meta, dict):
            continue
        properties = {
            key: dict(param_schemas.get(key, {}))
            for key in (meta.get("parameters") or ())
        }
        override = action_schemas.get(canonical) if isinstance(action_schemas.get(canonical), dict) else {}
        if isinstance(override.get("properties"), dict):
            properties.update(override["properties"])
        raw_req = override.get("required")
        required = list(raw_req) if isinstance(raw_req, list) else []
        description = str(override.get("description", meta.get("description", "")) or "")
        tools.append({
            "name": canonical,
            "description": description,
            "inputSchema": {
                "type": "object",
                "properties": properties,
                "required": required,
            },
        })
    return tools


def _load_tools_fallback(tools_path: str) -> list:
    if not os.path.exists(tools_path):
        return []
    try:
        with open(tools_path, "r", encoding="utf-8") as f:
            cat = json.load(f)
        if isinstance(cat, dict):
            if isinstance(cat.get("tools"), list):
                return _filter_fallback_tools(cat["tools"])
            if isinstance(cat.get("action_metadata"), dict):
                return _tools_from_static_catalog(cat)
        log("Invalid telegram_mcp_tools.json format: expected dict with 'tools' list or 'action_metadata'")
    except Exception as e:
        log("Error reading telegram_mcp_tools.json:", e)
    return []

async def send_ipc_request(req: dict) -> dict:
    sock_path = resolve_socket_path()
    if not os.path.exists(sock_path):
        return {
            "ok": False,
            "error": f"Telegram userbot IPC socket not found ({sock_path}). Ensure the userbot is running."
        }
    ctx_id = os.environ.get("GEMINI_MCP_CTX_ID", "").strip()
    if ctx_id and "ctx_id" not in req:
        req = {**req, "ctx_id": ctx_id}
    writer = None
    try:
        reader, writer = await asyncio.open_unix_connection(sock_path, limit=10 * 1024 * 1024)
        data = json.dumps(req, ensure_ascii=False) + "\n"
        writer.write(data.encode("utf-8"))
        await writer.drain()

        line = await reader.readline()
        if not line:
            return {"ok": False, "error": "Empty response from userbot IPC"}
        return json.loads(line.decode("utf-8"))
    except Exception as exc:
        return {"ok": False, "error": f"IPC error: {exc}"}
    finally:
        if writer is not None:
            writer.close()
            try:
                await writer.wait_closed()
            except Exception:
                pass

async def handle_request(req: dict) -> dict | None:
    req_id = req.get("id")
    method = req.get("method")
    params = req.get("params", {}) or {}

    if req_id is None and method.startswith("notifications/"):
        return None

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {
                    "tools": {"listChanged": False}
                },
                "serverInfo": {
                    "name": "telegram-bridge",
                    "version": "1.0.0"
                }
            }
        }

    if method == "ping":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {}
        }

    if method == "tools/list":
        try:
            ipc_res = await asyncio.wait_for(send_ipc_request({"action": "tools_list"}), timeout=15)
        except asyncio.TimeoutError:
            ipc_res = {"ok": False, "error": "IPC timeout"}
        if ipc_res.get("ok"):
            return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": ipc_res.get("tools") or []}}
        try:
            from gnx import paths as _gnx_paths
            tools_path = str(_gnx_paths.mcp_tools_json_file())
        except Exception:
            tools_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "telegram_mcp_tools.json")
        tools = await asyncio.to_thread(_load_tools_fallback, tools_path)

        if not tools:
            tools = [
                {
                    "name": "telegram_send_message",
                    "description": "Send a Telegram message (waiting for userbot reconnect...)",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "text": {"type": "string", "description": "Message to send"},
                            "target": {"type": "string", "description": "Target chat: chat title, @username, or chat ID (e.g. -100...). For Saved Messages / Избранное pass 'me'. If sending to a chat, pass the chat title/ID (or use telegram_dialogs_list)."}
                        },
                        "required": ["text"]
                    }
                },
                {
                    "name": "telegram_action_call",
                    "description": "Call any Telegram action (waiting for userbot reconnect...)",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "action": {"type": "string", "description": "Action name"},
                            "args": {"type": "object", "description": "Arguments"}
                        },
                        "required": ["action"]
                    }
                }
            ]
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "tools": tools
            }
        }

    if method == "tools/call":
        tool_name = params.get("name")
        tool_args = params.get("arguments", {})
        ipc_res = await send_ipc_request({
            "action": "tools_call",
            "name": tool_name,
            "arguments": tool_args
        })

        def image_parts(data):
            parts = []
            if data and isinstance(data, dict):
                for img in data.get("images") or []:
                    if isinstance(img, dict) and img.get("data"):
                        parts.append({
                            "type": "image",
                            "data": str(img["data"]),
                            "mimeType": str(img.get("mime_type") or "image/png"),
                        })
            return parts

        if not ipc_res.get("ok"):
            err_msg = ipc_res.get("error") or ipc_res.get("text") or "Unknown error"
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": f"Error executing {tool_name}: {err_msg}"
                        }
                    ] + image_parts(ipc_res.get("data")),
                    "isError": True
                }
            }

        result_text = ipc_res.get("text") or "Action executed successfully."
        data = ipc_res.get("data")
        content = [{"type": "text", "text": str(result_text)}] + image_parts(data)

        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "content": content,
                "isError": False
            }
        }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {
            "code": -32601,
            "message": f"Method '{method}' not found"
        }
    }

async def main():
    log("Server starting (Stdio JSON-RPC)...")
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    await loop.connect_read_pipe(lambda: protocol, sys.stdin)
    pending = {}

    def write(resp):
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()

    async def run_call(req):
        try:
            write(await handle_request(req))
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            log("Unhandled error in tools/call:", exc)
        finally:
            pending.pop(req.get("id"), None)

    while True:
        try:
            line = await reader.readline()
            if not line:
                break
            line_str = line.decode("utf-8").strip()
            if not line_str:
                continue
            try:
                req = json.loads(line_str)
            except Exception as e:
                log("JSON parse error:", e)
                continue
            method = req.get("method") or ""
            if method == "notifications/cancelled":
                task = pending.get((req.get("params") or {}).get("requestId"))
                if task is not None:
                    task.cancel()
                continue
            if method == "tools/call" and req.get("id") is not None:
                pending[req["id"]] = asyncio.create_task(run_call(req))
                continue
            write(await handle_request(req))
        except (asyncio.CancelledError, KeyboardInterrupt):
            break
        except Exception as exc:
            log("Unhandled error in main loop:", exc)
    for task in list(pending.values()):
        task.cancel()
    if pending:
        await asyncio.gather(*pending.values(), return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
