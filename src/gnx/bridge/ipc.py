"""Связь с CLI-агентами (MCP) и рабочая папка чата."""

import re
import os
import time
import asyncio
import uuid
import tempfile
import json
import contextlib
import herokutl
from heroku import utils
from gnx import safe_fs as gnx_safe_fs
from gnx.bridge.catalog import (
    BRIDGE_ACTION_METADATA,
    BRIDGE_ACTION_SCHEMAS,
    BRIDGE_PARAMETER_SCHEMAS,
    BridgeActionError,
    BridgeRequest,
    CODEX_TG_ACTION_ALIASES,
    DB_GEMINI_BRIDGE_MEMORY_KEY,
    DB_GEMINI_BRIDGE_STATE_KEY,
    _BRIDGE_REQUEST,
    _SUBJECT_TARGET_ACTIONS,
)
from gnx.bridge.results import mcp_error_hint, mcp_full_texts, mcp_next_note, mcp_status_note
from ..base import (
    ProxyConnector,
    _IPC_PEER_ALIVE,
    _default_mcp_ipc_socket_path,
    _scrub_secrets,
    _unix_socket_alive,
    logger,
)


class BridgeIpcMixin:
    async def _start_mcp_ipc_server(self):
        sock_path = getattr(self, "_MCP_IPC_SOCKET_PATH", None) or _default_mcp_ipc_socket_path()
        self._MCP_IPC_SOCKET_PATH = sock_path
        self._stop_mcp_ipc_server()
        sock_dir = os.path.dirname(sock_path)
        if sock_dir:
            with contextlib.suppress(OSError):
                os.makedirs(sock_dir, exist_ok=True)
        if _unix_socket_alive(sock_path):
            logger.warning("Gemini: MCP IPC socket %s is in use by another process; bridge IPC not started", sock_path)
            self._mcp_ipc_server = None
            return
        if os.path.lexists(sock_path):
            with contextlib.suppress(OSError):
                os.unlink(sock_path)
        try:
            self._mcp_ipc_server = await asyncio.start_unix_server(
                self._handle_mcp_ipc_client,
                path=sock_path,
                limit=10 * 1024 * 1024,
            )
            with contextlib.suppress(OSError):
                os.chmod(sock_path, 0o600)
            logger.info("Gemini: MCP IPC server listening on %s", sock_path)
        except Exception as exc:
            logger.warning("Gemini: Could not start MCP IPC server: %s", exc)
            self._mcp_ipc_server = None
            return
        with contextlib.suppress(Exception):
            self._sync_mcp_server_file()

        self._mcp_ipc_legacy_server = None

    def _stop_mcp_ipc_server(self):
        legacy_was_active = bool(getattr(self, "_mcp_ipc_legacy_server", None))
        main_was_active = bool(getattr(self, "_mcp_ipc_server", None))
        for attr in ("_mcp_ipc_server", "_mcp_ipc_legacy_server"):
            srv = getattr(self, attr, None)
            if srv is not None:
                with contextlib.suppress(Exception):
                    srv.close()
                setattr(self, attr, None)
        sock_path = getattr(self, "_MCP_IPC_SOCKET_PATH", None) or _default_mcp_ipc_socket_path()
        if os.path.lexists(sock_path) and (main_was_active or not _unix_socket_alive(sock_path)):
            with contextlib.suppress(OSError):
                os.unlink(sock_path)
        legacy_sock = "/tmp/gemini_mcp_ipc.sock"
        if not str(os.environ.get("GEMINI_MCP_SOCKET") or "").strip() and hasattr(os, "getuid"):
            try:
                if legacy_was_active or (
                    os.path.lexists(legacy_sock) and os.lstat(legacy_sock).st_uid == os.getuid()
                    and not _unix_socket_alive(legacy_sock)
                ):
                    with contextlib.suppress(OSError):
                        os.unlink(legacy_sock)
            except OSError:
                pass

    async def _handle_mcp_ipc_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
        try:
            while not reader.at_eof():
                line = await reader.readline()
                if not line:
                    break
                try:
                    payload = json.loads(line.decode("utf-8"))
                except Exception as exc:
                    err = json.dumps({"ok": False, "error": f"Invalid JSON: {exc}"}) + "\n"
                    writer.write(err.encode("utf-8"))
                    await writer.drain()
                    continue

                alive_token = _IPC_PEER_ALIVE.set(lambda r=reader: not r.at_eof())
                try:
                    resp = await self._process_mcp_ipc_request(payload)
                finally:
                    _IPC_PEER_ALIVE.reset(alive_token)
                writer.write((json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8"))
                await writer.drain()
        except Exception as exc:
            logger.debug("MCP client error: %s", exc)
        finally:
            with contextlib.suppress(Exception):
                writer.close()
                await writer.wait_closed()

    def _export_mcp_tools_json(self) -> dict:
        mode = self._get_codex_tg_bridge_mode()
        allowed = self._get_codex_tg_allowed_actions(mode)
        specs = self._bridge_action_specs()
        mcp_tools = []
        for canonical, spec in sorted(specs.items()):
            if canonical not in allowed:
                continue
            mcp_tools.append({
                "name": canonical,
                "session_name": spec.get("name", canonical),
                "description": spec.get("description", ""),
                "inputSchema": {
                    "type": "object",
                    "properties": spec.get("input_schema", {}).get("properties", {}),
                    "required": spec.get("input_schema", {}).get("required", []),
                },
            })
        fallback_tools = [
            {
                "name": "telegram_skill_list",
                "session_name": "session.skill.list",
                "description": "List all saved AI custom skills and working recipes from AI_SKILLS.md.",
                "inputSchema": {"type": "object", "properties": {}, "required": []}
            },
            {
                "name": "telegram_skill_get",
                "session_name": "session.skill.get",
                "description": "Get the full step-by-step instructions of a saved AI custom skill by number (1..N) or name.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": ["string", "integer"], "description": "Skill name or number."}
                    },
                    "required": ["name"]
                }
            },
            {
                "name": "telegram_skill_create",
                "session_name": "session.skill.create",
                "description": "Save a newly discovered working procedure or recipe to the AI library (AI_SKILLS.md).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string", "description": "Unique identifier for the skill."},
                        "description": {"type": "string", "description": "Short summary of what it does."},
                        "content": {"type": "string", "description": "Full step-by-step instructions."}
                    },
                    "required": ["name", "content"]
                }
            },
            {
                "name": "telegram_skill_delete",
                "session_name": "session.skill.delete",
                "description": "Delete a custom skill by number (1..N) or name.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "name": {"type": ["string", "integer"], "description": "Skill number (1..N) or name."}
                    },
                    "required": ["name"]
                }
            },
            {
                "name": "telegram_memory_search",
                "session_name": "session.memory.search",
                "description": "Search archival vector memory chapters (.gmem themes) via embeddings/FTS5 or read specific pair ranges outside sliding window.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Semantic search query for archival memory."},
                        "theme_id": {"type": "integer", "description": "Optional theme ID to inspect exact conversation pairs."},
                        "start_pair": {"type": "integer", "description": "Optional start pair number."},
                        "end_pair": {"type": "integer", "description": "Optional end pair number."},
                        "limit": {"type": "integer", "description": "Max results (default 5)."}
                    },
                    "required": []
                }
            }
        ]
        seen = {t["name"] for t in mcp_tools}
        if mode != "eval":
            for tool in fallback_tools:
                if tool["name"] in specs and tool["name"] not in allowed:
                    continue
                if tool["name"] not in seen:
                    mcp_tools.append(tool)
                    seen.add(tool["name"])
            mgr = getattr(self, "custom_mcp", None)
            if mgr:
                for ctool in mgr.get_active_tools():
                    if ctool["name"] in seen:
                        continue
                    seen.add(ctool["name"])
                    mcp_tools.append({
                        "name": ctool["name"],
                        "session_name": f"custom.{ctool['name']}",
                        "description": f"[Custom {ctool.get('kind', 'http')}] {ctool.get('description', '')}".strip(),
                        "inputSchema": ctool.get("inputSchema") or {"type": "object", "properties": {}, "required": []},
                    })
        return {
            "format": "telegram_bridge_mcp",
            "version": "1.0.0",
            "exported_at": int(time.time()),
            "bridge_mode": mode,
            "total_tools": len(mcp_tools),
            "parameter_schemas": BRIDGE_PARAMETER_SCHEMAS,
            "action_schemas": BRIDGE_ACTION_SCHEMAS,
            "action_metadata": BRIDGE_ACTION_METADATA,
            "action_aliases": CODEX_TG_ACTION_ALIASES,
            "tools": mcp_tools,
        }

    async def _process_mcp_ipc_request(self, req: dict) -> dict:
        action_type = req.get("action")
        if action_type == "ping":
            return {"ok": True, "pong": True, "time": int(time.time())}

        if action_type == "tools_list":
            ctx = (getattr(self, "_active_mcp_contexts", None) or {}).get(str(req.get("ctx_id") or "").strip())
            if ctx and ctx.get("no_telegram"):
                return {"ok": True, "tools": [], "mode": "off", "total_actions": 0}
            mode = self._get_codex_tg_bridge_mode()
            catalog = self._export_mcp_tools_json()
            if tuple(t.get("name") for t in catalog["tools"]) != getattr(self, "_mcp_tools_json_names", None):
                with contextlib.suppress(Exception):
                    self._sync_mcp_tools_json_files(catalog)
            return {"ok": True, "tools": catalog["tools"], "mode": mode, "total_actions": catalog["total_tools"]}

        if action_type == "tools_call":
            raw_name = str(req.get("name") or req.get("tool") or "").strip()
            args = req.get("arguments") or req.get("args") or {}
            if not isinstance(args, dict):
                args = {}

            if isinstance(args.get("Arguments"), dict):
                nested = args.pop("Arguments")
                for k, v in nested.items():
                    args.setdefault(k, v)
            elif isinstance(args.get("Arguments"), str):
                with contextlib.suppress(Exception):
                    nested = json.loads(args.pop("Arguments"))
                    if isinstance(nested, dict):
                        for k, v in nested.items():
                            args.setdefault(k, v)

            if raw_name == "telegram_action_call":
                target_action = str(args.get("action") or "").strip()
                action_payload = dict(args.get("args") or {})
                action_payload["action"] = target_action
            elif raw_name == "telegram_action_help":
                target_tool = str(args.get("action") or args.get("tool") or "").strip()
                canonical = self._normalize_codex_tg_action_name(target_tool)
                spec = self._bridge_action_specs().get(canonical)
                if not spec:
                    return {"ok": False, "error": f"Unknown action: {target_tool}"}
                return {"ok": True, "text": json.dumps(spec, ensure_ascii=False, indent=2)}
            else:
                action_payload = dict(args)
                mgr = getattr(self, "custom_mcp", None)
                custom_lookup = raw_name[7:] if raw_name.startswith("custom.") else raw_name
                if mgr and custom_lookup and (raw_name.startswith("custom.") or custom_lookup not in type(self)._CODEX_TG_ACTION_DISPATCH) and mgr.get_tool(custom_lookup):
                    action_payload["action"] = custom_lookup
                else:
                    canonical = self._normalize_codex_tg_action_name(raw_name)
                    if canonical not in type(self)._CODEX_TG_ACTION_DISPATCH:
                        dot_name = raw_name.replace("_", ".")
                        canonical = self._normalize_codex_tg_action_name(dot_name)
                    action_payload["action"] = canonical

            ctx_id = str(req.get("ctx_id") or "").strip()
            mcp_ctxs = getattr(self, "_active_mcp_contexts", None) or {}
            logger.debug(
                "Gemini MCP bridge call %s: context %s",
                str(action_payload.get("action") or raw_name)[:60],
                "own" if ctx_id in mcp_ctxs else ("FOREIGN/expired" if ctx_id else "missing"),
            )
            if not ctx_id:
                return {
                    "ok": False,
                    "error": "Telegram bridge calls need the run's context (GEMINI_MCP_CTX_ID). Nothing was done.",
                }
            if ctx_id not in mcp_ctxs:
                return {
                    "ok": False,
                    "error": "This request's context is unknown to this userbot (another userbot on the same "
                             "server, or the run already ended). Nothing was done.",
                }
            mcp_ctx = mcp_ctxs.get(ctx_id) if ctx_id else None
            if mcp_ctx and mcp_ctx.get("untrusted"):
                return {
                    "ok": False,
                    "error": "Telegram tools are only available for the owner's own requests.",
                }
            if mcp_ctx and mcp_ctx.get("no_telegram"):
                return {
                    "ok": False,
                    "error": "Telegram tools are reserved for the orchestrator's master model. "
                             "Put what you found or need into your answer; the master decides what to do in Telegram.",
                }
            active_chat = (mcp_ctx or {}).get("chat_id") if mcp_ctx else None
            raw_target = str(action_payload.get("target") or "").strip()
            current_words = ("current_chat", "chat", "чат", "в чат", "сюда", "here", "this_chat")
            if active_chat is None and (not raw_target or raw_target.lower() in current_words):
                return {
                    "ok": False,
                    "error": "No request context, so 'current_chat' is unknown here. Give the target explicitly: "
                             "chat_id, @username or 'me' (Saved Messages). Nothing was done.",
                }
            is_send_action = action_payload.get("action") in (
                "telegram_send", "session.message.send", "telegram_media_group_send",
                "telegram_scheduled_send", "telegram_rich_send", "session.message.rich_send",
            ) or (
                action_payload.get("action") in ("telegram_chat_interact", "session.chat.interact")
                and bool(str(action_payload.get("text") or "").strip())
            )
            if action_payload.get("action") in ("telegram_rich_attach", "session.reply.attach") and mcp_ctx is not None:
                mcp_ctx.setdefault("rich_attachments", [])
                action_payload["_mcp_ctx_id"] = ctx_id

            if raw_target and self._is_codex_bridge_saved_messages_target(raw_target):
                action_payload["target"] = "me"
                chat_id = self.tg_id
            elif not raw_target or raw_target.lower() in current_words:
                if active_chat and not self._is_codex_bridge_self_id(active_chat):
                    action_payload["target"] = active_chat
                    chat_id = active_chat
                elif raw_target.lower() in ("chat", "чат", "в чат") and is_send_action:
                    return {
                        "ok": False,
                        "error": "Target chat is required for send action. Specify chat title, username, or chat_id (e.g. -100...), or 'me' for Saved Messages.",
                        "text": "Ошибка: вы находитесь в Избранном. Укажите название или ID чата, либо 'me' для отправки себе в Избранное."
                    }
                else:
                    action_payload["target"] = "me"
                    chat_id = self.tg_id
            elif raw_target.lstrip("-").isdigit():
                chat_id = int(raw_target)
            else:
                chat_id = active_chat or self.tg_id
            if active_chat is not None and self._normalize_codex_tg_action_name(
                action_payload.get("action") or raw_name
            ) in _SUBJECT_TARGET_ACTIONS:
                chat_id = active_chat

            same_active_chat = False
            if chat_id and active_chat:
                with contextlib.suppress(Exception):
                    same_active_chat = self._bridge_chat_key(chat_id) == self._bridge_chat_key(active_chat)
            orig_req = (mcp_ctx or {}).get("request") if (same_active_chat or not raw_target) else None

            origin_chat = int(active_chat or 0) if isinstance(active_chat, int) else 0
            origin_msg = int(getattr((mcp_ctx or {}).get("request"), "source_message_id", 0) or 0)
            if orig_req is not None:
                action_payload.setdefault("_topic_id", int(getattr(orig_req, "topic_id", 0) or 0))
                action_payload.setdefault("_source_message_id", int(getattr(orig_req, "source_message_id", 0) or 0))
                if getattr(orig_req, "reply_context", None):
                    action_payload.setdefault("_has_reply_context", True)
                    rep_uid = str((orig_req.reply_context or {}).get("peer_id") or "").strip()
                    if rep_uid:
                        action_payload.setdefault("_reply_user_ref", rep_uid)
                req_token = _BRIDGE_REQUEST.set(BridgeRequest(
                    source_message_id=int(getattr(orig_req, "source_message_id", 0) or 0),
                    reply_context=dict(getattr(orig_req, "reply_context", None) or {}),
                    chat_id=int(chat_id or 0),
                    chat_title=str(getattr(orig_req, "chat_title", "") or "MCP Request"),
                    chat_type=str(getattr(orig_req, "chat_type", "") or "mcp"),
                    topic_id=int(getattr(orig_req, "topic_id", 0) or 0),
                    origin_chat_id=origin_chat,
                    origin_message_id=origin_msg,
                    provider=str((mcp_ctx or {}).get("provider") or ""),
                    agy_conv_id=str((mcp_ctx or {}).get("agy_conv_id") or ""),
                ))
                reply_src = int((orig_req.reply_context or {}).get("message_id") or orig_req.source_message_id or 0) or None
            else:
                req_token = _BRIDGE_REQUEST.set(BridgeRequest(
                    source_message_id=0,
                    reply_context={},
                    chat_id=int(chat_id or 0),
                    chat_title="MCP Request",
                    chat_type="mcp",
                    topic_id=0,
                    origin_chat_id=origin_chat,
                    origin_message_id=origin_msg,
                    provider=str((mcp_ctx or {}).get("provider") or ""),
                    agy_conv_id=str((mcp_ctx or {}).get("agy_conv_id") or ""),
                ))
                reply_src = None
            try:
                res = await self._execute_codex_telegram_action(
                    current_chat_id=chat_id,
                    action=action_payload,
                    reply_to_source=reply_src,
                    status_entity=chat_id,
                    user_request_text=str(args.get("summary") or args.get("query") or (mcp_ctx or {}).get("prompt") or "MCP Tool Call"),
                )
                res_text = str(res)
                res_data = getattr(res, "data", {})
                res_ok = getattr(res, "ok", True)
                is_ok = (res_ok is not False)
                if mcp_ctx and mcp_ctx.get("trace_sink") is not None and mcp_ctx.get("provider") != "agy":
                    trace_preview = re.sub(r"<[^>]+>", " ", res_text).strip()
                    mcp_ctx["trace_sink"].append({
                        "cycle": "mcp",
                        "action": action_payload.get("action") or raw_name,
                        "status": "success" if is_ok else "error",
                        "preview": _scrub_secrets(re.sub(r"\s+", " ", trace_preview)[:180]),
                    })
                    step_cb = mcp_ctx.get("on_step")
                    if step_cb:
                        with contextlib.suppress(Exception):
                            await step_cb(list(mcp_ctx["trace_sink"]))
                res_status = getattr(res, "status", "success" if is_ok else "error")
                partial = res_status == "partial"
                note = mcp_status_note(res_status, res_data, getattr(res, "error", None)) if (
                    not is_ok or res_status in ("partial", "unknown")) else ""
                note = f"\n\n{note}" if note else ""
                answered = is_ok or partial
                text = res_text + (mcp_full_texts(res_text, res_data) + mcp_next_note(res_data) if is_ok else "")
                return {
                    "ok": bool(answered),
                    "text": text + note if answered else res_text,
                    "error": None if answered else ((res_text or "Action failed") + note),
                    "data": res_data,
                    "effect": getattr(res, "effect", "read"),
                    "status": res_status,
                }
            except Exception as exc:
                if mcp_ctx and mcp_ctx.get("trace_sink") is not None and mcp_ctx.get("provider") != "agy":
                    mcp_ctx["trace_sink"].append({
                        "cycle": "mcp",
                        "action": action_payload.get("action") or raw_name,
                        "status": "error",
                        "preview": _scrub_secrets(f"{type(exc).__name__}: {exc}"[:180]),
                    })
                    step_cb = mcp_ctx.get("on_step")
                    if step_cb:
                        with contextlib.suppress(Exception):
                            await step_cb(list(mcp_ctx["trace_sink"]))
                code = getattr(exc, "code", "") if isinstance(exc, BridgeActionError) else ""
                hint = mcp_error_hint(code)
                return {
                    "ok": False,
                    "error": (f"{code}: {exc}" if code else f"{type(exc).__name__}: {str(exc)}") + hint,
                    "text": f"Error: {exc}",
                    "status": "unknown" if code == "OUTCOME_UNKNOWN" else "error",
                }
            finally:
                _BRIDGE_REQUEST.reset(req_token)

        return {"ok": False, "error": f"Unknown action: {action_type}"}


    def _chat_workspace_root(self) -> str:
        cached = getattr(self, "_chat_ws_root", "")
        if cached and os.path.isdir(cached):
            return cached
        uid = os.getuid() if hasattr(os, "getuid") else 0
        owner = re.sub(r"[^0-9A-Za-z_-]", "", str(getattr(self, "tg_id", "") or "")) or "0"
        root = os.path.join(tempfile.gettempdir(), f"gnx-chats-{uid}-{owner}")
        try:
            root = gnx_safe_fs.private_dir(root) if gnx_safe_fs else root
        except Exception as exc:
            logger.warning("Gemini: %s - chat workspaces go to a fresh private folder", exc)
            root = tempfile.mkdtemp(prefix=f"gnx-chats-{owner}-")
        os.makedirs(root, mode=0o700, exist_ok=True)
        if owner != "0":
            self._chat_ws_root = root
        return root

    async def _download_into_workspace(self, msg, directory: str, name: str, root: str, *, scrub=None,
                                       scrub_limit: int = 64 * 1024 * 1024, **kw) -> tuple:
        path = os.path.join(directory, name)
        if not gnx_safe_fs:
            await utils.run_sync(os.makedirs, directory, 0o700, True)
            saved = await self.client.download_media(msg, path, **kw)
            return (str(saved), await utils.run_sync(os.path.getsize, str(saved))) if saved else ("", 0)
        fh = await utils.run_sync(gnx_safe_fs.open_new, directory, name, root)
        ok = False
        try:
            res = await self.client.download_media(msg, fh, **kw)

            def finish() -> int:
                fh.flush()
                size = os.fstat(fh.fileno()).st_size
                if scrub is not None and size <= scrub_limit:
                    fh.seek(0)
                    data = fh.read()
                    clean = scrub(data)
                    if clean != data:
                        fh.seek(0)
                        fh.write(clean)
                        fh.truncate()
                        fh.flush()
                        size = len(clean)
                return size

            size = await utils.run_sync(finish)
            ok = res is not None
            return (path, size) if ok else ("", 0)
        finally:
            with contextlib.suppress(Exception):
                fh.close()
            if not ok:
                with contextlib.suppress(Exception):
                    gnx_safe_fs.remove(path, root)

    @staticmethod
    def _eval_media_size(media) -> int:
        m = getattr(media, "media", None) or media
        doc = getattr(m, "document", None) or m
        size = getattr(doc, "size", None)
        return int(size) if isinstance(size, int) and not isinstance(size, bool) else 0

    def _eval_download_name(self, media) -> str:
        m = getattr(media, "media", None) or media
        doc = getattr(m, "document", None) or m
        original = ""
        for attr in getattr(doc, "attributes", None) or ():
            if getattr(attr, "file_name", None):
                original = str(attr.file_name)
        ext = ""
        with contextlib.suppress(Exception):
            ext = herokutl.utils.get_extension(m) or ""
        base = self._sanitize_attachment_filename(original, fallback=f"file{ext or '.bin'}")[:120]
        return f"{int(time.time())}_{uuid.uuid4().hex[:6]}_{base}"

    def _get_chat_workspace(self, chat_id, backend: str = "") -> str:
        name = re.sub(r"[^0-9A-Za-z_-]", "_", str(chat_id)) or "chat"
        path = os.path.join(self._chat_workspace_root(), name)
        os.makedirs(path, mode=0o700, exist_ok=True)
        return path

    def _get_codex_state_for_chat(self, chat_id) -> dict:
        state = self._bridge_chat_state.get(str(chat_id), {})
        return state if isinstance(state, dict) else {}

    def _save_codex_state_for_chat(self, chat_id, *, immediate: bool = False, **kwargs):
        current = {**self._get_codex_state_for_chat(chat_id), **kwargs}
        self._bridge_chat_state = {**self._bridge_chat_state, str(chat_id): current}
        self.db.set(self.strings["name"], DB_GEMINI_BRIDGE_STATE_KEY, self._bridge_chat_state)

    def _memory_storage_key(self, cid=None, scope: str = None) -> str:
        return str(cid)

    def _save_agent_tool_memory_sync(self):
        self.db.set(self.strings["name"], DB_GEMINI_BRIDGE_MEMORY_KEY, self._agent_tool_memory)

    def _get_proxy(self, scope: str = "api"):
        return self._own_proxy_url() or None

    def _aiohttp_proxy_parts(self, proxy: str = None) -> tuple:
        proxy = str(proxy or "").strip()
        if not proxy:
            return None, {}
        if proxy.lower().startswith("socks"):
            if ProxyConnector is None:
                raise RuntimeError("Для SOCKS-прокси нужен aiohttp-socks")
            return self._proxy_connector(proxy), {}
        return None, {"proxy": proxy}

    async def _safe_edit_entity(self, entity, text: str, reply_markup=None, **kwargs):
        try:
            if hasattr(entity, "edit"):
                return await self._panel_edit(entity, text, reply_markup)
            return await self._ui_answer(entity, text)
        except Exception:
            logger.debug("bridge: edit failed", exc_info=True)
            return None

    async def _translate_codex_bridge_text(self, text: str, language: str) -> str:
        source = str(text or "").strip()
        if not source:
            return ""
        target = str(language or "").strip() or "русский"
        prompt = f"Переведи текст на язык: {target}. Ответь только переводом.\n\n{source}"
        return (await self._bridge_model_text(prompt)).strip()
