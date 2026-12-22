"""Мост, действия агента: eval, цепочки действий, веб, навыки и поиск по памяти."""

import re
import os
import sys
import time
import asyncio
import json
import contextlib
from datetime import datetime, timezone
from heroku import utils
from gnx import eval_lite as gnx_eval_lite
from gnx import eval_worker as gnx_eval_worker
from gnx.bridge import flow_values
from gnx.bridge.catalog import (
    BridgeActionError,
    BridgeResult,
    CODEX_TG_FLOW_MAX_ITEMS,
    CODEX_TG_FLOW_MAX_STEPS,
    CODEX_TG_FLOW_PARALLEL_LIMIT,
    _BRIDGE_REQUEST,
)
from ..base import AI_SKILLS_FILE, _BRIDGE_PRIVATE, _has_secret_shape, _scrub_secrets, _scrub_secrets_deep, logger


class BridgeTgAgentMixin:
    async def _tg_act_bridge_actions_list(self, ctx) -> str:
        user_summary = ctx.user_summary
        return self._merge_codex_bridge_result(
            user_summary, self._build_codex_bridge_actions_summary()
        )

    async def _tg_act_eval(self, ctx) -> BridgeResult:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        reply_to_source = ctx.reply_to_source
        target_peer = ctx.target_peer
        code = self._normalize_codex_bridge_eval_imports(
            self._cleanup_codex_bridge_eval_code(action.get("code") or "")
        )
        if not code:
            raise RuntimeError("telegram_eval requires non-empty code")
        if len(code) > 12000:
            raise RuntimeError("telegram_eval code is too large")
        blocked_call = self._codex_eval_blocked_payment_call(code)
        if blocked_call:
            error_text = (
                f"Telegram eval refuses payment calls: {blocked_call}. "
                "Stars, gifts and invoices are irreversible, so the owner runs them manually."
            )
            return BridgeResult(
                f"<b>Telegram eval:</b> {utils.escape_html(error_text)}",
                ok=False, data={"blocked_call": blocked_call},
                error={"code": "EVAL_BLOCKED", "message": error_text,
                       "instruction": "Do not retry: rewrite the code without payment, stars or gift requests."},
            )

        source_message = None
        source_message_id = int(action.get("_source_message_id") or 0)
        if source_message_id:
            with contextlib.suppress(Exception):
                source_message = await asyncio.wait_for(
                    self.client.get_messages(current_chat_id, ids=source_message_id),
                    timeout=15,
                )
        reply_message = None
        if source_message is not None:
            with contextlib.suppress(Exception):
                reply_message = await asyncio.wait_for(source_message.get_reply_message(), timeout=15)
        if reply_message is None:
            req = _BRIDGE_REQUEST.get()
            rep_id = int((getattr(req, "reply_context", {}) or {}).get("message_id") or 0) if req else 0
            if rep_id and rep_id != source_message_id:
                with contextlib.suppress(Exception):
                    reply_message = await asyncio.wait_for(
                        self.client.get_messages(current_chat_id, ids=rep_id),
                        timeout=15,
                    )
        if reply_message is None and reply_to_source and int(reply_to_source) != source_message_id:
            with contextlib.suppress(Exception):
                reply_message = await asyncio.wait_for(
                    self.client.get_messages(current_chat_id, ids=int(reply_to_source)),
                    timeout=15,
                )
        if source_message is None and reply_message is not None:
            source_message = reply_message
        real_source_message = source_message
        if source_message is None:
            source_message = await asyncio.wait_for(
                self._build_codex_eval_fallback_message(
                    current_chat_id, action, reply_to_source=reply_to_source,
                    topic_id=int(getattr(ctx, "topic_id", 0) or 0) or None,
                ),
                timeout=15,
            )

        reply_user_id = getattr(reply_message, "sender_id", None)
        reply_user_ref = reply_user_id or getattr(ctx, "reply_user_ref", None)

        async def resolve_peer(reference):
            peer, _, _ = await asyncio.wait_for(
                self._resolve_codex_telegram_target(
                    current_chat_id, reference, reply_user_ref=reply_user_ref,
                ),
                timeout=30,
            )
            return peer

        workspace = await utils.run_sync(
            self._get_chat_workspace, current_chat_id, "gemini",
        )

        async def answer(text=None, **kwargs):
            payload = "" if text is None else str(text)
            if real_source_message is not None:
                return await self._ui_answer(real_source_message, payload, **kwargs)
            file_payload = kwargs.pop("file", None)
            allowed = {
                key: value
                for key, value in kwargs.items()
                if key
                in {
                    "reply_to",
                    "parse_mode",
                    "link_preview",
                    "buttons",
                }
            }
            if file_payload is not None:
                caption = payload or kwargs.get("caption") or None
                file_allowed = {
                    key: value for key, value in allowed.items() if key != "link_preview"
                }
                return await self.client.send_file(
                    current_chat_id,
                    file_payload,
                    caption=caption,
                    **file_allowed,
                )
            return await self.client.send_message(
                current_chat_id,
                payload,
                **allowed,
            )

        timeout = action.get("timeout")
        try:
            timeout = int(timeout) if timeout is not None else 60
        except Exception:
            timeout = 60
        timeout = max(1, min(timeout, 300))

        def fail(code_name: str, text: str, **data):
            return BridgeResult(
                f"<b>Telegram eval:</b> {utils.escape_html(text)}", ok=False, effect="execute",
                data=data, error={"code": code_name, "message": text},
            )

        if not gnx_eval_worker:
            return fail("EVAL_UNAVAILABLE", "eval worker is missing from this build; eval is refused.")
        memory_problem = self._eval_memory_problem()
        if memory_problem:
            return fail("EVAL_MEMORY", memory_problem)
        ask_write = None
        free_writes = gnx_eval_worker.YOLO_FREE_WRITES if self._is_yolo_active() else 0
        if self._eval_sandbox_ready():
            async def ask_write(what, done=0):
                card = {"action": "telegram_eval", "code": code, "_eval_write": what,
                        "_eval_yolo": bool(free_writes), "_eval_free_done": done}
                return await self._confirm_agent_tool_action(getattr(ctx, "status_entity", None), "telegram_eval", card)

        outcome = await self._run_bridge_eval_worker(
            code, timeout=timeout, current_chat_id=current_chat_id, workspace=workspace, action=action,
            source_message=source_message, reply_message=reply_message, reply_user_id=reply_user_id,
            target_peer=target_peer, resolve_peer=resolve_peer, answer=answer, ask_write=ask_write,
            free_writes=free_writes,
        )
        known = outcome.pop("_known", [])

        def clean(text) -> str:
            text = "" if text is None else str(text)
            return _scrub_secrets(gnx_eval_worker.scrub_known(text, known))

        raw_stdout = clean(outcome.get("stdout")).strip()
        stdout_truncated = bool(outcome.get("stdout_truncated"))
        if outcome.get("timed_out"):
            error_text = (f"Telegram eval timed out after {timeout}s. Inspect state before retrying; "
                          "earlier writes may have completed.")
            return BridgeResult(
                f"<b>Telegram eval:</b> {utils.escape_html(error_text)}",
                ok=False, status="unknown", effect="execute",
                data={"stdout": raw_stdout[:8000], "stdout_truncated": stdout_truncated or len(raw_stdout) > 8000,
                      "outcome_unknown": True},
                error={"code": "EVAL_TIMEOUT", "message": error_text},
            )
        if outcome.get("error"):
            error_text = clean(outcome.get("error"))
            if "exited without an answer" in error_text and outcome.get("stderr"):
                error_text += " - " + clean(outcome.get("stderr"))[-600:]
            partial = self._format_codex_eval_value(raw_stdout, limit=2200)
            error_lines = ["<b>Eval:</b>"]
            if partial:
                error_lines.append(
                    "<blockquote expandable><b>stdout</b>\n"
                    f"<code>{utils.escape_html(partial)}</code></blockquote>"
                )
            error_lines.append(f"• error: <code>{utils.escape_html(error_text[:1200])}</code>")
            return BridgeResult(
                "\n".join(error_lines), ok=False, effect="execute",
                data={"stdout": raw_stdout[:8000], "stdout_truncated": stdout_truncated or len(raw_stdout) > 8000,
                      "outcome_unknown": True, "trace": clean(outcome.get("trace"))[-2000:]},
                error={"code": "EVAL_ERROR", "message": error_text[:1200],
                       "instruction": "Inspect state and partial output before retrying: earlier writes may have completed."},
            )
        result = outcome.get("result")
        result = None if result is None else clean(result)
        stdout_chunks = [raw_stdout]

        if action.get("skip_output"):
            return BridgeResult(self.strings["codex_tg_action_done"].format("eval"), data={"output_suppressed": True}, effect="execute")

        stdout_text = self._format_codex_eval_value(
            "".join(stdout_chunks), limit=2200
        )
        result_text = self._format_codex_eval_value(result, limit=2200)
        lines = ["<b>Eval:</b>"]
        if stdout_text:
            lines.append(
                f"<blockquote expandable><b>stdout</b>\n<code>{utils.escape_html(stdout_text)}</code></blockquote>"
            )
        if result_text:
            lines.append(
                f"<blockquote expandable><b>result</b>\n<code>{utils.escape_html(result_text)}</code></blockquote>"
            )
        if len(lines) == 1:
            lines.append("• ok")
        rendered = "\n".join(lines)
        raw_stdout = "".join(stdout_chunks).strip()
        raw_result = "" if result is None else (result if isinstance(result, str) else repr(result))
        return BridgeResult(rendered, data={
            "stdout": raw_stdout[:8000], "result": raw_result[:8000],
            "stdout_truncated": stdout_truncated or len(raw_stdout) > 8000,
            "result_truncated": len(raw_result) > 8000,
        }, effect="execute")

    async def _run_bridge_eval_worker(self, code, *, timeout, current_chat_id, workspace, action, source_message,
                                      reply_message, reply_user_id, target_peer, resolve_peer, answer,
                                      ask_write=None, free_writes: int = 0) -> dict:
        worker = gnx_eval_worker
        clock = worker.Clock(timeout + 8)
        gate = worker.WriteGate(ask_write, clock, free=free_writes) if ask_write is not None else None
        downloads = worker.DownloadBudget(each=64 * 1024 * 1024)
        known = self._bridge_known_secrets()
        blocked, secret_chats = await self._bridge_eval_limits()
        upload_parts = {}
        dl_dir = os.path.join(workspace, "eval_downloads")

        def tl(value):
            from herokutl.tl.tlobject import TLObject

            return value if isinstance(value, TLObject) else None

        async def h_call(msg):
            req = await worker.as_sent(self.client, worker.dec(msg.get("req")))
            fid = getattr(req, "file_id", None)
            number = getattr(req, "file_part", None)
            seen = upload_parts.get(fid, {}) if fid is not None and isinstance(number, int) else {}
            carry = seen.get(number - 1, (b"", b""))[1] if seen else b""
            after = seen.get(number + 1, (b"", b""))[0] if seen else b""
            why = worker.request_denied(req, known, carry, prefixes=self._bridge_command_prefixes(),
                                        is_command=self._bridge_text_is_command, blocked_peers=blocked,
                                        secret_shape=_has_secret_shape, after=after,
                                        self_id=int(getattr(self, "tg_id", 0) or 0))
            if not why:
                why = await worker.callback_target_denied(self.client, req, blocked)
            if why:
                raise worker.Denied(why)
            if gate is not None and gate.allowed is not True and worker.request_changes_things(req):
                label = ""
                if gate.allowed is None:
                    with contextlib.suppress(Exception):
                        label = await self._bridge_target_label(worker.target_of(req))
                await gate.require(worker.describe_change(req, label), worker.simple_change_cost(req))
            data = getattr(req, "bytes", None)
            if fid is not None and isinstance(number, int) and isinstance(data, (bytes, bytearray)):
                if fid not in upload_parts and len(upload_parts) >= 32:
                    upload_parts.pop(next(iter(upload_parts)))
                parts = upload_parts.setdefault(fid, {})
                if len(parts) < 4000:
                    parts[number] = (bytes(data[:600]), bytes(data[-600:]))
            res = await self.client(req)
            return worker.redact_result(res, known, hidden_peers=secret_chats)

        async def h_entity(msg):
            return await self.client.get_input_entity(worker.dec(msg.get("peer")))

        async def h_download(msg):
            media = worker.dec(msg.get("media"))
            if tl(media) is None:
                raise worker.Denied("download_media needs a Telegram message or media object")
            secret_name = self._bridge_secret_document_name(media)
            if secret_name:
                raise worker.Denied(f"'{secret_name}' is a secret file (session, config or a database backup)")
            planned = self._eval_media_size(media)
            downloads.take(planned)
            thumb = worker.dec(msg.get("thumb"))
            path, _size = await self._download_into_workspace(
                media, dl_dir, self._eval_download_name(media), workspace, thumb=thumb,
                scrub=(lambda data: worker.scrub_known_bytes(data, known)) if known else None,
            )
            if path and _size:
                try:
                    downloads.settle(planned, _size)
                except worker.Denied:
                    with contextlib.suppress(OSError):
                        os.remove(path)
                    raise
            return path or None

        async def h_answer(msg):
            text = str(worker.dec(msg.get("text")) or "")
            kw = worker.dec(msg.get("kw")) or {}
            kw = worker.answer_options(kw)
            if worker._secret_in(text, known):
                raise worker.Denied("the text carries a secret of this userbot (API key, token) - not sent")
            if _has_secret_shape(text):
                raise worker.Denied("the text is shaped like an API key, token or session - keys never leave through eval")
            if gate is not None:
                await gate.require(worker.describe_answer(text), 1)
            sent = await answer(text, **kw)
            return tl(sent)

        async def h_resolve(msg):
            peer = await resolve_peer(worker.dec(msg.get("ref")))
            if tl(peer) is not None or isinstance(peer, (int, str)):
                return peer
            return None

        async def h_helper(msg):
            name = str(worker.dec(msg.get("name")) or "")
            args = list(worker.dec(msg.get("args")) or [])
            if any(worker._secret_in(str(a), known) for a in args):
                raise worker.Denied("the request carries a secret of this userbot - not sent")
            if any(_has_secret_shape(str(a)) for a in args):
                raise worker.Denied("the request is shaped like an API key, token or session - keys never leave through eval")
            if gate is not None and name in ("fetch_url", "search_web"):
                await gate.require(worker.describe_helper(name, args))
            if name == "fetch_url":
                res = await utils.run_sync(self._fetch_url_helper, str(args[0]), download=bool(args[1:2] and args[1]),
                                           workspace=workspace)
            elif name == "search_web":
                res = await utils.run_sync(self._search_web_helper, str(args[0]), limit=int(args[1] if len(args) > 1 else 5))
            else:
                raise worker.Denied(f"unknown helper {name!r}")
            return json.loads(json.dumps(res, default=str))

        def as_tl(value):
            with contextlib.suppress(Exception):
                if tl(value) is not None:
                    bytes(value)
                    return value
            return None

        target = as_tl(target_peer) if tl(target_peer) is not None else (
            target_peer if isinstance(target_peer, (int, str)) else None)
        source, entry = self._codex_eval_wrapper_source(code)
        start = {
            "source": source, "entry": entry, "chat_id": current_chat_id, "workspace": workspace,
            "reply_user_id": reply_user_id, "action": json.loads(json.dumps(
                {k: v for k, v in (action or {}).items() if not str(k).startswith("_") and k != "code"}, default=str)),
            "message": worker.enc(as_tl(source_message)), "reply": worker.enc(as_tl(reply_message)),
            "target": worker.enc(target),
            "secret_name_re": self._BRIDGE_SECRET_NAME_RE.pattern,
            "secret_dir_parts": list(self._BRIDGE_SECRET_DIR_PARTS),
            "deny_roots": self._eval_deny_roots(),
            "mem_mb": 640 if self._memory_light() else 1024,
            "cpu_s": int(timeout) + 10,
        }
        cmd, env = self._eval_isolation_wrap(worker.child_command(sys.executable), worker.child_env(), workspace)
        outcome = await worker.run(
            cmd=cmd, env=env, start=start, timeout=timeout + 8, cwd=workspace, clock=clock,
            handlers={"call": h_call, "entity": h_entity, "download": h_download, "answer": h_answer,
                      "resolve": h_resolve, "helper": h_helper},
        )
        if "[landlock]" in (outcome.get("stderr") or ""):
            logger.warning("Gemini: eval worker isolation: %s",
                           " | ".join(l for l in outcome["stderr"].splitlines() if "[landlock]" in l)[:500])
        outcome["_known"] = known
        return outcome

    async def _tg_act_script(self, ctx) -> BridgeResult:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        request_text = str(getattr(ctx, "request_text", "") or "")

        def fail(code_name: str, text: str, **data):
            return BridgeResult(
                f"<b>Script:</b> {utils.escape_html(text)}", ok=False, effect="read",
                data=data, error={"code": code_name, "message": text},
            )

        if not self.config.get("bridge_script", True):
            return fail("SCRIPT_OFF", "scripts are switched off (bridge_script); call the actions one by one.")
        if not sys.platform.startswith("linux"):
            return fail("SCRIPT_UNAVAILABLE", "scripts run on Linux only; call the actions one by one.")
        code = self._cleanup_codex_bridge_eval_code(action.get("code") or "")
        if not code:
            raise RuntimeError("telegram_script requires non-empty code")
        if len(code) > gnx_eval_lite.MAX_CODE:
            raise RuntimeError("telegram_script code is too large")
        memory_problem = self._eval_memory_problem("скрипта")
        if memory_problem:
            return fail("SCRIPT_MEMORY", memory_problem)
        try:
            timeout = int(action.get("timeout")) if action.get("timeout") is not None else 60
        except Exception:
            timeout = 60
        timeout = max(1, min(timeout, 300))
        workspace = await utils.run_sync(self._get_chat_workspace, current_chat_id, "gemini")
        known = self._bridge_known_secrets()
        specs = self._bridge_action_specs()
        private = bool(_BRIDGE_PRIVATE.get())

        async def invoke(name, arguments):
            obs = await self._bridge_call(current_chat_id, request_text, {**arguments, "action": name})
            return _scrub_secrets_deep(obs) if private else obs

        def effect_of(name, arguments=None):
            effect = str((specs.get(name) or {}).get("effect") or "execute")
            if effect == "read" and arguments and self._agent_tool_confirmation_level(name, arguments):
                return "write"
            return effect

        gate = gnx_eval_lite.Gate(invoke, canonical=self._normalize_codex_tg_action_name, effect_of=effect_of)
        light = self._memory_light()
        outcome = await gnx_eval_lite.run_script(
            code, gate, timeout=timeout, workspace=workspace, chat_id=current_chat_id,
            start_extra={"secret_name_re": self._BRIDGE_SECRET_NAME_RE.pattern,
                         "secret_dir_parts": list(self._BRIDGE_SECRET_DIR_PARTS),
                         "deny_roots": self._eval_deny_roots(), "mem_mb": 384 if light else 768},
            wrap=lambda cmd, env: self._eval_isolation_wrap(cmd, env, workspace, read_only=True),
        )
        if "[landlock]" in (outcome.get("stderr") or ""):
            logger.warning("Gemini: script worker isolation: %s",
                           " | ".join(l for l in outcome["stderr"].splitlines() if "[landlock]" in l)[:500])

        def clean(text) -> str:
            text = "" if text is None else str(text)
            return _scrub_secrets(gnx_eval_worker.scrub_known(text, known))

        calls = [dict(c) for c in outcome.get("calls") or []][:gnx_eval_lite.TRACE_CAP]
        raw_stdout = clean(outcome.get("stdout")).strip()
        stdout_truncated = bool(outcome.get("stdout_truncated"))
        partial = {"stdout": raw_stdout[:8000], "stdout_truncated": stdout_truncated or len(raw_stdout) > 8000, "calls": calls}
        if outcome.get("timed_out"):
            text = (f"the script timed out after {timeout}s. Inspect state before retrying: "
                    f"the calls it already made ({len(calls)}) may have changed things.")
            return BridgeResult(
                f"<b>Script:</b> {utils.escape_html(text)}", ok=False, status="unknown", effect="mixed",
                data={**partial, "outcome_unknown": True}, error={"code": "SCRIPT_TIMEOUT", "message": text},
            )
        if outcome.get("error"):
            error_text = clean(outcome.get("error"))
            if "exited without an answer" in error_text and outcome.get("stderr"):
                error_text += " - " + clean(outcome.get("stderr"))[-600:]
            rejected = error_text.startswith("ScriptError:")
            shown = self._format_codex_eval_value(raw_stdout, limit=2200)
            lines = ["<b>Script:</b>"]
            if shown:
                lines.append(f"<blockquote expandable><b>stdout</b>\n<code>{utils.escape_html(shown)}</code></blockquote>")
            lines.append(f"• error: <code>{utils.escape_html(error_text[:1200])}</code>")
            return BridgeResult(
                "\n".join(lines), ok=False, effect="mixed" if calls else "read",
                data={**partial, "error": error_text[:1200], "outcome_unknown": bool(calls)},
                error={"code": "SCRIPT_REJECTED" if rejected else "SCRIPT_ERROR", "message": error_text[:1200],
                       "instruction": ("Rewrite the script: it uses something the script runner does not allow."
                                       if rejected else
                                       "Inspect state and partial output before retrying: earlier calls may have changed things.")},
            )
        result = outcome.get("result")
        result = None if result is None else clean(result)
        stdout_text = self._format_codex_eval_value(raw_stdout, limit=2200)
        result_text = self._format_codex_eval_value(result, limit=2200)
        lines = ["<b>Script:</b>"]
        if stdout_text:
            lines.append(f"<blockquote expandable><b>stdout</b>\n<code>{utils.escape_html(stdout_text)}</code></blockquote>")
        if result_text:
            lines.append(f"<blockquote expandable><b>result</b>\n<code>{utils.escape_html(result_text)}</code></blockquote>")
        if len(lines) == 1:
            lines.append("• ok")
        raw_result = "" if result is None else str(result)
        declined = {}
        if gate.declined:
            note = "Вы не подтвердили изменение, после этого скрипт больше ничего не менял."
            lines.append(f"• {note}")
            declined = {"ok": False, "error": {
                "code": "CONFIRMATION_DENIED", "message": note,
                "instruction": "The owner did not confirm a change. Do not repeat it; say what was and was not done."}}
            partial = {**partial, "declined": True}
        return BridgeResult("\n".join(lines), **declined, data={**partial, "result": raw_result[:8000],
                                                      "result_truncated": len(raw_result) > 8000},
                            effect="mixed" if gate.changes else "read")

    async def _tg_act_smart_flow(self, ctx) -> BridgeResult:
        current_chat_id = ctx.current_chat_id
        action = ctx.action
        request_text = ctx.request_text
        reply_user_ref = ctx.reply_user_ref
        reply_to_source = ctx.reply_to_source

        steps = [step for step in (action.get("steps") or []) if isinstance(step, dict)]
        try:
            max_steps = int(action.get("max_steps") or len(steps) or 1)
        except Exception:
            max_steps = len(steps) or 1
        max_steps = max(1, min(max_steps, CODEX_TG_FLOW_MAX_STEPS))
        steps = steps[:max_steps]
        if not steps:
            raise RuntimeError("telegram_smart_flow requires non-empty steps")
        planned_step_count = len(steps)

        context = {
            "input": dict(action),
            "results": {},
            "trace": [],
            "chat_id": current_chat_id,
            "started_at": datetime.now(timezone.utc).isoformat(),
        }
        continue_on_error = bool(action.get("continue_on_error"))

        values = flow_values.FlowValues(context, self._chatgpt_agent_truncate_text)
        _ctx_get, _render_templates = values.get, values.render
        _check_condition, _compact_flow_result = values.check, values.compact

        inherited = {
            "_request_text": request_text,
            "_source_message_id": int(action.get("_source_message_id") or 0),
            "_has_reply_context": bool(action.get("_has_reply_context")),
            "_disable_followup": True,
        }
        if reply_user_ref:
            inherited["_reply_user_ref"] = reply_user_ref
        reply_user_name = str(action.get("_reply_user_name") or "").strip()
        if reply_user_name:
            inherited["_reply_user_name"] = reply_user_name

        async def _run_single_payload(step_payload: dict) -> dict:
            started_at = time.monotonic()
            normalized = None
            sub_action_name = ""
            try:
                normalized = self._extract_codex_telegram_action(
                    json.dumps(step_payload, ensure_ascii=False),
                    prompt_text=request_text,
                )
                if not normalized:
                    return {
                        "ok": False,
                        "error": "invalid telegram action",
                        "elapsed_ms": int((time.monotonic() - started_at) * 1000),
                    }
                sub_action_name = self._normalize_codex_tg_action_name(
                    normalized.get("action") or ""
                )
                if sub_action_name == "telegram_smart_flow":
                    return {
                        "ok": False,
                        "action": sub_action_name,
                        "error": "nested smart_flow is not allowed",
                        "elapsed_ms": int((time.monotonic() - started_at) * 1000),
                    }
                for key, value in inherited.items():
                    normalized.setdefault(key, value)
                timeout_seconds = normalized.get("timeout_seconds") or step_payload.get(
                    "timeout_seconds"
                )
                coro = self._execute_codex_telegram_action(
                    current_chat_id,
                    normalized,
                    reply_to_source=reply_to_source,
                    status_entity=getattr(ctx, "status_entity", None),
                    user_request_text=str(action.get("_user_request_text") or ""),
                )
                if (
                    timeout_seconds is not None
                    and str(timeout_seconds).strip().isdigit()
                ):
                    result_text = await asyncio.wait_for(
                        coro, timeout=max(1, min(int(timeout_seconds), 300))
                    )
                else:
                    result_text = await coro
                observation = self._build_codex_tg_agent_observation(sub_action_name, normalized, result_text)
                if self._bridge_strip_picture_bytes(observation):
                    observation["images_note"] = ("Pictures are not repeated inside a flow: run telegram_media_download "
                                                  "on its own to see them.")
                observation["elapsed_ms"] = int((time.monotonic() - started_at) * 1000)
                return observation
            except Exception as exc:
                return {
                    "ok": False,
                    "action": sub_action_name
                    or str((normalized or step_payload or {}).get("action") or ""),
                    "target": str(
                        (normalized or step_payload or {}).get("target") or ""
                    ).strip(),
                    "query": str(
                        (normalized or step_payload or {}).get("query") or ""
                    ).strip(),
                    "error": self._format_codex_bridge_send_error_reason(exc),
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                    "elapsed_ms": int((time.monotonic() - started_at) * 1000),
                }

        async def _run_payloads(
            payloads: list, *, parallel: bool = False, parallel_limit=None
        ) -> list:
            normalized_payloads = [
                payload if isinstance(payload, dict) else {"_invalid_payload": payload}
                for payload in (payloads or [])
            ]
            if not normalized_payloads:
                return []
            for payload in normalized_payloads:
                canonical = self._normalize_codex_tg_action_name(payload.get("action") or "")
                spec = self._bridge_action_specs().get(canonical, {})
                if spec.get("effect") != "read" or self._agent_tool_confirmation_level(canonical, payload):
                    parallel = False
            if not parallel or len(normalized_payloads) <= 1:
                results = []
                for payload in normalized_payloads:
                    if "_invalid_payload" in payload:
                        results.append(
                            {"ok": False, "error": "step must render to object"}
                        )
                    else:
                        results.append(await _run_single_payload(payload))
                return results
            try:
                concurrency = int(
                    parallel_limit
                    or action.get("parallel_limit")
                    or CODEX_TG_FLOW_PARALLEL_LIMIT
                )
            except Exception:
                concurrency = CODEX_TG_FLOW_PARALLEL_LIMIT
            concurrency = max(
                1,
                min(
                    concurrency, CODEX_TG_FLOW_PARALLEL_LIMIT, len(normalized_payloads)
                ),
            )
            semaphore = asyncio.Semaphore(concurrency)

            async def _guarded(payload: dict) -> dict:
                if "_invalid_payload" in payload:
                    return {"ok": False, "error": "step must render to object"}
                async with semaphore:
                    return await _run_single_payload(payload)

            return list(
                await asyncio.gather(
                    *(_guarded(payload) for payload in normalized_payloads)
                )
            )

        def _flow_step_has_runtime_dependency(step: dict) -> bool:
            if not isinstance(step, dict):
                return True
            if step.get("foreach") or step.get("if"):
                return True
            with contextlib.suppress(Exception):
                encoded = json.dumps(step, ensure_ascii=False, default=str)
                return bool(
                    re.search(r"\{\{\s*(?:results|last|_item|_index)\b", encoded)
                )
            return True

        top_level_parallel = bool(
            action.get("parallel") is True
            or str(action.get("mode") or "").strip().lower()
            in {"parallel", "concurrent", "all"}
        )
        if (
            top_level_parallel
            and len(steps) > 1
            and not any(_flow_step_has_runtime_dependency(step) for step in steps)
        ):
            steps = [
                {
                    "parallel": steps,
                    "save_as": str(action.get("save_as") or "parallel").strip()
                    or "parallel",
                    "parallel_limit": action.get("parallel_limit"),
                    "continue_on_error": bool(action.get("continue_on_error")),
                }
            ]

        for index, raw_step in enumerate(steps, start=1):
            if not _check_condition(raw_step.get("if")):
                context["trace"].append(
                    {"step": index, "status": "skipped", "reason": "condition_failed"}
                )
                continue

            save_as = str(
                raw_step.get("save_as") or raw_step.get("var") or f"step_{index}"
            ).strip()
            parallel_steps = raw_step.get("parallel")
            if parallel_steps is True:
                parallel_steps = (
                    raw_step.get("actions")
                    or raw_step.get("steps")
                    or raw_step.get("items")
                )
            elif (
                not isinstance(parallel_steps, list)
                and isinstance(raw_step.get("actions"), list)
                and str(raw_step.get("mode") or "").strip().lower()
                in {"parallel", "concurrent"}
            ):
                parallel_steps = raw_step.get("actions")
            if isinstance(parallel_steps, list):
                payloads = []
                labels = []
                for child_index, child_step in enumerate(
                    parallel_steps[:CODEX_TG_FLOW_MAX_ITEMS], start=1
                ):
                    if not isinstance(child_step, dict) or not _check_condition(
                        child_step.get("if")
                    ):
                        continue
                    child_save_as = str(
                        child_step.get("save_as")
                        or child_step.get("var")
                        or f"{save_as}_{child_index}"
                    ).strip()
                    child_payload = _render_templates(
                        {
                            key: value
                            for key, value in child_step.items()
                            if key
                            not in {
                                "if",
                                "save_as",
                                "var",
                                "foreach",
                                "do",
                                "continue_on_error",
                            }
                        }
                    )
                    if (
                        isinstance(child_payload, dict)
                        and "action" not in child_payload
                        and child_step.get("action")
                    ):
                        child_payload["action"] = child_step.get("action")
                    payloads.append(child_payload)
                    labels.append(child_save_as)
                group_results = await _run_payloads(
                    payloads,
                    parallel=True,
                    parallel_limit=raw_step.get("parallel_limit"),
                )
                for label, result_obj in zip(labels, group_results):
                    if label:
                        context["results"][label] = result_obj
                if save_as:
                    context["results"][save_as] = group_results
                context["last"] = group_results
                ok = (
                    all((item.get("ok") is not False) for item in group_results)
                    if group_results
                    else False
                )
                ok_count = sum(1 for item in group_results if (item.get("ok") is not False))
                context["trace"].append(
                    {
                        "step": index,
                        "status": "success" if ok else "error",
                        "action": "parallel",
                        "parallel": len(group_results),
                        "ok": ok_count,
                        "failed": max(0, len(group_results) - ok_count),
                        "save_as": save_as,
                        "error": "" if ok else "one or more parallel steps failed",
                    }
                )
                if not ok and not (
                    continue_on_error or raw_step.get("continue_on_error")
                ):
                    break
                continue

            foreach_path = raw_step.get("foreach")
            if foreach_path:
                items = _ctx_get(foreach_path, [])
                if isinstance(items, dict):
                    items = list(items.values())
                if not isinstance(items, list):
                    result_obj = {"ok": False, "error": "foreach path is not a list"}
                    context["trace"].append(
                        {"step": index, "status": "error", "error": result_obj["error"]}
                    )
                    if save_as:
                        context["results"][save_as] = result_obj
                    if not (continue_on_error or raw_step.get("continue_on_error")):
                        break
                    continue
                template = raw_step.get("do") or {}
                payloads = []
                try:
                    foreach_limit = int(
                        raw_step.get("foreach_limit")
                        or raw_step.get("limit")
                        or CODEX_TG_FLOW_MAX_ITEMS
                    )
                except Exception:
                    foreach_limit = CODEX_TG_FLOW_MAX_ITEMS
                foreach_limit = max(1, min(foreach_limit, CODEX_TG_FLOW_MAX_ITEMS))
                for loop_index, item in enumerate(items[:foreach_limit]):
                    context["_item"] = item
                    context["_index"] = loop_index
                    payload = _render_templates(template)
                    if (
                        isinstance(payload, dict)
                        and "action" not in payload
                        and raw_step.get("action")
                    ):
                        payload["action"] = raw_step.get("action")
                    if not isinstance(payload, dict):
                        payload = {"_invalid_payload": payload}
                    payloads.append(payload)
                context.pop("_item", None)
                context.pop("_index", None)
                loop_results = await _run_payloads(
                    payloads,
                    parallel=bool(
                        raw_step.get("parallel_foreach")
                        or raw_step.get("parallel") is True
                    ),
                    parallel_limit=raw_step.get("parallel_limit"),
                )
                if save_as:
                    context["results"][save_as] = loop_results
                context["last"] = loop_results
                foreach_ok = (
                    all((item.get("ok") is not False) for item in loop_results)
                    if loop_results
                    else True
                )
                ok_count = sum(1 for item in loop_results if (item.get("ok") is not False))
                context["trace"].append(
                    {
                        "step": index,
                        "status": "success" if foreach_ok else "error",
                        "foreach": len(loop_results),
                        "ok": ok_count,
                        "failed": max(0, len(loop_results) - ok_count),
                        "save_as": save_as,
                        "error": (
                            "" if foreach_ok else "one or more foreach items failed"
                        ),
                    }
                )
                if not foreach_ok and not (
                    continue_on_error or raw_step.get("continue_on_error")
                ):
                    break
                continue

            payload = _render_templates(
                {
                    key: value
                    for key, value in raw_step.items()
                    if key
                    not in {
                        "if",
                        "save_as",
                        "var",
                        "foreach",
                        "do",
                        "continue_on_error",
                    }
                }
            )
            if not isinstance(payload, dict):
                result_obj = {"ok": False, "error": "step must render to object"}
            else:
                result_obj = await _run_single_payload(payload)
            if save_as:
                context["results"][save_as] = result_obj
            context["last"] = result_obj
            trace_entry = {
                "step": index,
                "status": result_obj.get("status") or ("success" if result_obj.get("ok") else "error"),
                "action": payload.get("action") if isinstance(payload, dict) else None,
                "elapsed_ms": (
                    result_obj.get("elapsed_ms")
                    if isinstance(result_obj, dict)
                    else None
                ),
                "save_as": save_as,
                "error": result_obj.get("error"),
            }
            if result_obj.get("ok") is False and isinstance(result_obj, dict):
                trace_entry["target"] = str(
                    result_obj.get("target")
                    or (payload.get("target") if isinstance(payload, dict) else "")
                    or ""
                )[:200]
                trace_entry["error_detail"] = str(result_obj.get("error") or "")[:200]
            context["trace"].append(trace_entry)
            if result_obj.get("ok") is False and not (
                continue_on_error or raw_step.get("continue_on_error")
            ):
                break

        lines = [
            "<b>Telegram smart flow:</b>",
            f"• Steps planned: <code>{planned_step_count}</code>",
            f"• Steps executed: <code>{len(context['trace'])}</code>",
            f"• Observed: <code>{utils.escape_html(datetime.now(timezone.utc).isoformat())}</code>",
        ]
        for item in context["trace"][:20]:
            status = utils.escape_html(str(item.get("status") or "unknown"))
            action_label = utils.escape_html(
                str(
                    item.get("action")
                    or item.get("save_as")
                    or f"step_{item.get('step')}"
                )
            )
            target_label = str(item.get("target") or "").strip()
            line = f"• #{int(item.get('step') or 0)} <code>{status}</code> · <code>{action_label}</code>"
            if target_label:
                line += (
                    f" · target: <code>{utils.escape_html(target_label[:80])}</code>"
                )
            if item.get("error"):
                line += (
                    f" · <code>{utils.escape_html(str(item.get('error'))[:200])}</code>"
                )
            elif item.get("elapsed_ms") is not None:
                line += f" · <code>{int(item.get('elapsed_ms') or 0)}ms</code>"
            if item.get("ok") is not None or item.get("failed") is not None:
                line += f" · <code>ok {int(item.get('ok') or 0)} · fail {int(item.get('failed') or 0)}</code>"
            lines.append(line)
        if len(context["trace"]) > 20:
            lines.append(f"• +steps: <code>{len(context['trace']) - 20}</code>")
        if context["results"]:
            compact_results = _compact_flow_result(context["results"])
            result_json = self._chatgpt_agent_truncate_text(
                json.dumps(compact_results, ensure_ascii=False),
                15000,
            )
            lines.append("<b>Flow results for next AI step:</b>")
            lines.append(f"<blockquote>{utils.escape_html(result_json)}</blockquote>")
        failed = any(item.get("status") == "error" for item in context["trace"])
        unverified = any(item.get("status") == "unverified" for item in context["trace"])
        return BridgeResult("\n".join(lines), ok=False if failed else None if unverified else True, status="partial" if failed else "unverified" if unverified else "success", data={"steps": context["trace"], "results": context["results"], "last": context.get("last")}, effect="mixed")

    async def _tg_act_agent_tools_list(self, ctx) -> BridgeResult:
        action = ctx.action
        data = self._bridge_tool_catalog(action.get("query", ""), action.get("offset", 0), action.get("limit", 30))
        lines = [f"<b>Tools</b> · <code>{data['total']}</code>"]
        for item in data["tools"]:
            lines.append(f"<code>{utils.escape_html(item['name'])}</code> - {utils.escape_html(item['description'])}")
        if data["next_offset"] is not None:
            lines.append(f"offset: <code>{data['next_offset']}</code>")
        return BridgeResult("\n".join(lines), data=data, effect="read")

    async def _tg_act_agent_tool_help(self, ctx) -> BridgeResult:
        action = ctx.action
        name = str(action.get("tool") or action.get("name") or action.get("query") or action.get("text") or action.get("body") or "").strip().lower()
        if not name:
            return await self._tg_act_agent_tools_list(ctx)
        canonical = self._AGENT_LOCAL_TOOL_ACTIONS.get(name) or self._normalize_codex_tg_action_name(name)
        spec = self._bridge_action_specs().get(canonical)
        if not spec:
            raise BridgeActionError("UNKNOWN_ACTION", f"Unknown tool: {name}. Use utility.list_tools to find available tools.")
        if canonical not in self._get_codex_tg_allowed_actions():
            raise BridgeActionError("ACTION_UNAVAILABLE", "This action is not available in the current bridge mode")
        details = {**spec, "action": canonical, "confirmation_required": self._requires_agent_tool_confirmation(canonical, {})}
        rendered = json.dumps(details, ensure_ascii=False, indent=2)
        return BridgeResult(f"<b>Tool help</b>\n<pre>{utils.escape_html(rendered)}</pre>", data=details, effect="read")

    async def _tg_act_agent_thinking_note(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        note = str(action.get("note") or action.get("text") or action.get("body") or "")
        return f"<b>Note</b>\n{utils.escape_html(note[:1200])}" if note else "<b>Note</b>"

    async def _tg_act_web_search(self, ctx) -> BridgeResult:
        action = ctx.action
        query = str(action.get("query") or action.get("q") or "").strip()
        if not query:
            raise BridgeActionError("INVALID_ARGUMENT", "query is required for web.search")
        limit = max(1, min(int(action.get("limit") or 5), 20))
        try:
            results = await utils.run_sync(self._search_web_helper, query, limit)
        except Exception as exc:
            return BridgeResult(
                f"<b>Ошибка поиска:</b> {utils.escape_html(str(exc))}",
                ok=False,
                error={"code": "SEARCH_FAILED", "message": str(exc)},
                effect="read",
            )
        data = {"query": query, "results": results, "returned_count": len(results)}
        lines = [f"<b>Поиск в сети:</b> <code>{utils.escape_html(query)}</code>\n"]
        if not results:
            lines.append("<i>Ничего не найдено по данному запросу.</i>")
        else:
            for idx, item in enumerate(results, 1):
                t = utils.escape_html(item.get("title") or "")
                u = utils.escape_html(item.get("url") or "")
                s = utils.escape_html(item.get("snippet") or "")
                lines.append(f"{idx}. <a href=\"{u}\"><b>{t}</b></a>\n{s}")
        return BridgeResult("\n\n".join(lines), data=data, effect="read")

    async def _tg_act_web_fetch(self, ctx) -> BridgeResult:
        action = ctx.action
        url = str(action.get("url") or action.get("avatar_url") or "").strip()
        if not url:
            raise BridgeActionError("INVALID_ARGUMENT", "url is required for web.fetch")
        download = bool(action.get("download") or False)
        workspace = await utils.run_sync(self._get_chat_workspace, ctx.current_chat_id, "gemini")
        try:
            res = await utils.run_sync(self._fetch_url_helper, url, download, workspace)
        except Exception as exc:
            return BridgeResult(
                f"<b>Ошибка загрузки URL:</b> {utils.escape_html(str(exc))}",
                ok=False,
                error={"code": "FETCH_FAILED", "message": str(exc)},
                effect="read",
            )
        if res.get("downloaded"):
            text = f"<b>Файл загружен:</b> <code>{utils.escape_html(res.get('saved_path',''))}</code> ({res.get('size',0)} байт)"
        else:
            title = res.get("title") or url
            raw_text = str(res.get("text") or "")
            body = raw_text[:6000]
            truncated = bool(res.get("truncated")) or len(raw_text) > 6000
            suffix = "..." if truncated else ""
            text = f"<b>{utils.escape_html(title)}</b>\n\n{utils.escape_html(body)}{suffix}"
            imgs = [utils.escape_html(str(u)) for u in (res.get("images") or [])[:8] if u]
            if imgs:
                text += "\n\n<b>Изображения:</b>\n" + "\n".join(imgs)
        return BridgeResult(text, data=res, effect="read")

    async def _tg_act_skill_list(self, ctx) -> BridgeResult:
        skills = self._get_ai_skills()
        if not skills:
            return BridgeResult(
                "<b>Библиотека кастомных навыков пуста.</b>",
                data={"skills": [], "count": 0},
                ok=True,
                effect="read",
            )
        lines = [f"<b>Библиотека кастомных навыков ({len(skills)}):</b>"]
        for idx, s in enumerate(skills, 1):
            name = utils.escape_html(s.get("name", f"skill_{idx}"))
            desc = utils.escape_html(s.get("description", ""))
            off = "" if s.get("enabled", True) else " [выкл]"
            lines.append(
                f"• <b>{idx}.</b> <code>{name}</code>{off} - {desc}"
                if desc
                else f"• <b>{idx}.</b> <code>{name}</code>{off}"
            )
        return BridgeResult(
            "\n".join(lines),
            data={"skills": skills, "count": len(skills)},
            ok=True,
            effect="read",
        )

    async def _tg_act_skill_create(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        name = str(action.get("name") or action.get("skill") or action.get("title") or "").strip()
        description = str(action.get("description") or action.get("desc") or action.get("summary") or "").strip()
        content = str(
            action.get("content")
            or action.get("instructions")
            or action.get("instruction")
            or action.get("body")
            or action.get("text")
            or ""
        ).strip()
        if not name:
            raise BridgeActionError("INVALID_ARGUMENT", "Skill name is required")
        if not content:
            raise BridgeActionError("INVALID_ARGUMENT", "Skill content / instructions are required")
        try:
            skill = self._add_or_update_ai_skill(name, description, content)
        except Exception as exc:
            raise BridgeActionError("SAVE_FAILED", str(exc))
        return BridgeResult(
            f"<b>Кастомный навык сохранён:</b> <code>{utils.escape_html(skill['name'])}</code>\n"
            f"<b>Описание:</b> {utils.escape_html(skill.get('description') or 'без описания')}\n"
            f"<i>Синхронизировано с {utils.escape_html(AI_SKILLS_FILE)}</i>",
            data=skill,
            ok=True,
            effect="local_write",
        )

    async def _tg_act_skill_get(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        identifier = action.get("name") or action.get("skill") or action.get("id") or action.get("number") or action.get("query")
        if identifier is None or str(identifier).strip() == "":
            raise BridgeActionError("INVALID_ARGUMENT", "Skill name, number or id is required")
        skill = self._get_ai_skill(identifier)
        if not skill:
            raise BridgeActionError("SKILL_NOT_FOUND", f"Skill '{identifier}' was not found in AI_SKILLS.md")
        name = utils.escape_html(skill.get("name", ""))
        desc = utils.escape_html(skill.get("description", ""))
        content = utils.escape_html(skill.get("content", ""))
        return BridgeResult(
            f"<b>Навык:</b> <code>{name}</code>\n"
            + (f"<b>Описание:</b> {desc}\n" if desc else "")
            + f"<b>Инструкция:</b>\n<pre>{content}</pre>",
            data=skill,
            ok=True,
            effect="read",
        )

    async def _tg_act_skill_delete(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        identifier = action.get("name") or action.get("skill") or action.get("id") or action.get("number") or action.get("query")
        if identifier is None or str(identifier).strip() == "":
            raise BridgeActionError("INVALID_ARGUMENT", "Skill name, number or id is required")
        removed = self._delete_ai_skill(identifier)
        if not removed:
            raise BridgeActionError("SKILL_NOT_FOUND", f"Skill '{identifier}' was not found to delete")
        return BridgeResult(
            f"🗑 <b>Навык удалён:</b> <code>{utils.escape_html(removed.get('name', ''))}</code>\n"
            f"<i>Синхронизировано с {utils.escape_html(AI_SKILLS_FILE)}</i>",
            data=removed,
            ok=True,
            effect="local_write",
        )

    async def _tg_act_skill_clear(self, ctx) -> BridgeResult:
        cnt = self._clear_ai_skills()
        return BridgeResult(
            f"🗑 <b>Все кастомные навыки удалены ({cnt}).</b>\n<i>AI_SKILLS.md очищен.</i>",
            data={"cleared_count": cnt},
            ok=True,
            effect="local_write",
        )

    async def _tg_act_memory_search(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        query = str(action.get("query") or action.get("q") or action.get("text") or "").strip()
        theme_id_raw = action.get("theme_id") or action.get("id")
        start_pair_raw = action.get("start_pair")
        end_pair_raw = action.get("end_pair")
        limit = max(1, min(int(action.get("limit") or 5), 15))

        own_chat = getattr(ctx, "current_chat_id", None)
        origin_chat = getattr(_BRIDGE_REQUEST.get(), "origin_chat_id", 0) or 0
        for asked_from in (origin_chat, own_chat):
            if asked_from and not self._is_memory_enabled(str(asked_from)):
                raise BridgeActionError("NOT_AVAILABLE", "The memory of this chat is turned off")
        chat_key = "global_context" if self.config.get("global_memory") else str(own_chat or "global_context")
        themes_eng = getattr(self, "themes_engine", None)

        if theme_id_raw is not None or (start_pair_raw is not None and end_pair_raw is not None):
            theme = None
            if theme_id_raw is not None:
                if not themes_eng:
                    raise BridgeActionError("NOT_AVAILABLE", "Themes engine is not loaded")
                try:
                    tid = int(str(theme_id_raw).lstrip("#"))
                except ValueError:
                    raise BridgeActionError("INVALID_ARGUMENT", "Invalid theme_id")
                theme = themes_eng.db.get_theme(tid)
                if not theme or chat_key not in ("global_context", theme.chat_id):
                    raise BridgeActionError("NOT_FOUND", f"Theme #{tid} not found")
            else:
                try:
                    sp = max(1, int(start_pair_raw))
                    ep = max(sp, int(end_pair_raw))
                except (TypeError, ValueError):
                    raise BridgeActionError("INVALID_ARGUMENT", "Invalid start_pair / end_pair")

            if theme:
                found = themes_eng.theme_pairs(self._get_structured_history(theme.chat_id, gauto=False), theme)
                actual_range = (found[0][0], found[-1][0]) if found else (0, 0)
            else:
                hist = self._get_structured_history(chat_key, gauto=False)
                sliced, actual_range = self._slice_history_by_range(hist, sp, ep)
                found = [(actual_range[0] + i // 2, sliced[i : i + 2]) for i in range(0, len(sliced), 2)]
            pairs_out = []
            lines = []
            if theme and theme.stale:
                lines.append(f"<b>Тема #{theme.id}</b> (от {self._theme_when(theme)}): из неё удалены реплики")
            elif theme:
                lines.append(
                    f"<b>Тема #{theme.id}:</b> «{utils.escape_html(theme.title)}» "
                    f"(от {self._theme_when(theme)})"
                )
                lines.append(f"<i>Суть:</i> {utils.escape_html(theme.synopsis)}")
            else:
                lines.append(f"<b>Архив пар {actual_range[0]}-{actual_range[1]}:</b>")
            for pair_no, pair in found:
                u_msg = str(pair[0].get("content", "") or "")
                m_msg = str(pair[1].get("content", "") or "") if len(pair) > 1 else ""
                pairs_out.append({"pair": pair_no, "user": u_msg[:600], "model": m_msg[:900]})
                lines.append(
                    f"<b>#{pair_no} User:</b> {utils.escape_html(u_msg[:350])}\n"
                    f"<b>#{pair_no} AI:</b> {utils.escape_html(m_msg[:500])}"
                )
            if not pairs_out:
                lines.append(
                    "<i>Сообщения этой темы уже не в истории - осталось только краткое содержание.</i>"
                    if theme
                    else "<i>В выбранном диапазоне нет сохранённых сообщений.</i>"
                )
            theme_data = None
            if theme:
                hidden = ("start_pair", "end_pair") + (("title", "synopsis", "keywords") if theme.stale else ())
                theme_data = {k: v for k, v in theme.to_dict().items() if k not in hidden}
            return BridgeResult(
                "\n\n".join(lines)[:3900],
                data={"theme": theme_data, "range": list(actual_range), "pairs": pairs_out},
                ok=True,
                effect="read",
            )

        if not query:
            raise BridgeActionError("INVALID_ARGUMENT", "Provide query or theme_id for memory search")

        results = []
        if themes_eng:
            google_k, openai_k = self._get_active_embedding_keys()
            engine = self.config.get("embedding_engine", "api")
            matches = await themes_eng.search_themes(
                query=query,
                limit=limit,
                threshold=0.22,
                engine=engine,
                google_api_key=google_k,
                openai_api_key=openai_k,
                chat_id=chat_key,
            )
            for theme, score in matches:
                results.append({
                    "theme_id": theme.id,
                    "title": theme.title,
                    "date": self._theme_when(theme),
                    "score": score,
                    "synopsis": theme.synopsis,
                    "keywords": theme.keywords,
                })

        if results:
            lines = [f"<b>Найдено тем в архивной памяти ({len(results)}):</b>"]
            for item in results:
                lines.append(
                    f"• <b>#{item['theme_id']}</b> «{utils.escape_html(item['title'])}» "
                    f"(от {item['date']}, score {int(item['score']*100)}%)\n"
                    f"  <i>{utils.escape_html(item['synopsis'])}</i>"
                )
            lines.append("<i>Для чтения сообщений главы вызовите session.memory.search с theme_id.</i>")
            return BridgeResult(
                "\n".join(lines)[:3900],
                data={"query": query, "engine": self.config.get("embedding_engine", "api"), "themes": results},
                ok=True,
                effect="read",
            )

        hist = self._get_structured_history(chat_key, gauto=False)
        q_low = query.lower()
        kw_hits = []
        for idx in range(0, len(hist), 2):
            u_txt = str(hist[idx].get("content", "") or "")
            m_txt = str(hist[idx + 1].get("content", "") or "") if idx + 1 < len(hist) else ""
            if q_low in u_txt.lower() or q_low in m_txt.lower():
                pair_no = (idx // 2) + 1
                kw_hits.append({"pair": pair_no, "user": u_txt[:350], "model": m_txt[:500]})
        if kw_hits:
            tail_hits = kw_hits[-limit:]
            lines = [f"<b>Прямые совпадения в архиве истории ({len(tail_hits)}):</b>"]
            for h in tail_hits:
                lines.append(
                    f"<b>#{h['pair']} User:</b> {utils.escape_html(h['user'])}\n"
                    f"<b>#{h['pair']} AI:</b> {utils.escape_html(h['model'])}"
                )
            return BridgeResult("\n\n".join(lines)[:3900], data={"query": query, "pairs": tail_hits}, ok=True, effect="read")

        return BridgeResult(
            f"По запросу <code>{utils.escape_html(query)}</code> ничего не найдено в архивной памяти.",
            data={"query": query, "themes": [], "pairs": []},
            ok=True,
            effect="read",
        )
