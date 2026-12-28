"""Запуск Claude Code и Codex."""

import re
import os
import sys
import time
import asyncio
import json
import contextlib
from typing import Optional
from gnx import paths as gnx_paths, timezone_utils as gnx_tz
from gnx.cli.codex_app_server import (
    _extract_reasoning_text,
    _item_duration_s,
    _item_is_error,
    _safe_image_label,
    _split_reasoning_title,
    run_app_server,
)
from gnx.proc_utils import SUBPROCESS_GROUP_KWARGS, _owned_pgid
from gnx.providers import cli_subs_pool as gnx_cli_subs_pool
from gnx.providers.http_clients import safe_nonneg_int
from ..base import (ASK_BY_BUTTONS_RU, CLI_LINE_LIMIT, _ORCH_TURN, _THINKING_SINK, _kill_process_tree, _scrub_secrets,
                    logger)


class CliClaudeCodexMixin:
    def _cli_access_note(self, provider: str, full_access: bool, workdir: str) -> str:
        label = self._cli_label(provider)
        if full_access:
            return (
                f"Доступ к серверу: ПОЛНЫЙ (shell, запись файлов, любые каталоги, root). Рабочая папка: {workdir}. "
                "Администрирование сервера (nginx, systemd, docker, панели управления и т.п.) разрешено, "
                "если владелец явно об этом просит. Перед разрушительными действиями (удаление, перезапуск сервисов, "
                "смена паролей/портов) кратко опиши, что именно сделаешь."
            )
        limited = (
            f"песочница - запись только в {workdir}, остальная система только для чтения"
            if provider == "codex"
            else f"только чтение файлов в {workdir}; shell-команды и запись запрещены"
        )
        limited += (
            ". Не исследуй файловую систему сервера и не ищи файлы вне этой папки: отвечай по запросу, "
            "а нужный код пиши прямо в ответе"
        )
        return (
            f"Доступ к серверу: ОГРАНИЧЕН ({limited}). "
            "Если для задачи нужен shell, установка пакетов или работа с файлами вне этой папки "
            "(например, настройка nginx, docker, systemd), НЕ пытайся обойти ограничение: ответь, что для этого "
            f"владельцу нужно включить «Полный доступ» - .gcfg → CLI → {label} → «🖥 Полный доступ: off», "
            f"и повторить запрос."
        )

    def _sanitize_claude_code_model(self, model: str) -> str:
        m = str(model or "").strip()
        low = m.lower()
        if not low:
            return "sonnet"
        base = low.split("[", 1)[0]
        if base in self._CLAUDE_CODE_MODEL_ALIASES or base.startswith("claude-") or base.startswith(("anthropic.", "us.anthropic.", "eu.anthropic.")):
            return m
        if base.startswith(("sonnet", "opus", "haiku", "fable")):
            return m
        return "sonnet"

    def _claude_code_mcp_config_json(self, base_env: dict) -> str:
        if not self.config.get("claude_code_mcp", True):
            return ""
        with contextlib.suppress(Exception):
            if not self._bridge_available():
                return ""
        server_path = (
            str(gnx_paths.mcp_server_file())
        )
        if not os.path.isfile(server_path):
            with contextlib.suppress(Exception):
                self._gmcp_perform_setup_sync_note()
        if not os.path.isfile(server_path):
            return ""
        srv_env = {}
        for key in ("GEMINI_MCP_CTX_ID", "GEMINI_MCP_SOCKET", "PYTHONIOENCODING", "TZ"):
            val = str((base_env or {}).get(key) or "").strip()
            if val:
                srv_env[key] = val
        sock = getattr(self, "_MCP_IPC_SOCKET_PATH", None)
        if sock and "GEMINI_MCP_SOCKET" not in srv_env:
            srv_env["GEMINI_MCP_SOCKET"] = str(sock)
        cfg = {
            "mcpServers": {
                "telegram-bridge": {
                    "type": "stdio",
                    "command": gnx_paths.python_bin() if gnx_paths else (sys.executable or "python3"),
                    "args": [server_path],
                    "env": srv_env,
                }
            }
        }
        return json.dumps(cfg, ensure_ascii=False)

    async def _claude_code_trace_tools(self, ev: dict, items: dict, trace_sink, on_step) -> None:
        if trace_sink is None:
            return
        msg_obj = ev.get("message") or {}
        blocks = msg_obj.get("content") if isinstance(msg_obj, dict) else None
        if not isinstance(blocks, list):
            return
        changed = False
        show_cmds = bool(self.config.get("show_agent_commands", False))
        for b in blocks:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                tid = str(b.get("id") or "")
                name = str(b.get("name") or "tool")
                if not tid or tid in items or name.startswith("mcp__telegram-bridge__"):
                    continue
                inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                preview = ""
                for k in ("description", "query", "url", "pattern", "file_path", "path"):
                    if inp.get(k):
                        preview = str(inp[k])
                        break
                if not preview and show_cmds and inp.get("command"):
                    preview = str(inp["command"])
                item = {
                    "cycle": f"tool #{len(items) + 1}",
                    "action": name.replace("mcp__", "").replace("__", ":"),
                    "status": "running",
                    "preview": _scrub_secrets(re.sub(r"\s+", " ", preview)[:160]),
                }
                items[tid] = item
                trace_sink.append(item)
                changed = True
            elif b.get("type") == "tool_result":
                item = items.get(str(b.get("tool_use_id") or ""))
                if item is None:
                    continue
                item["status"] = "error" if b.get("is_error") else "success"
                if b.get("is_error"):
                    content = b.get("content")
                    if isinstance(content, list):
                        content = " ".join(str(c.get("text") or "") for c in content if isinstance(c, dict))
                    err = re.sub(r"\s+", " ", str(content or "")).strip()[:100]
                    if err:
                        item["preview"] = (item.get("preview", "") + f" [ошибка: {_scrub_secrets(err)}]").strip()
                changed = True
        if changed and on_step:
            with contextlib.suppress(Exception):
                await on_step(list(trace_sink))

    async def _run_claude_or_codex_cli(
        self,
        *,
        provider: str,
        cli: str,
        prompt: str,
        sys_p: Optional[str],
        file_paths: Optional[list],
        target_model: str,
        yolo: bool,
        reasoning_effort: str,
        chat_id,
        workdir: str,
        base_env: dict,
        cli_timeout: int,
        on_chunk=None,
        history=None,
        trace_sink=None,
        force_full_memory: bool = False,
        on_step=None,
    ) -> str:
        sub_prov = "claude" if provider == "claude_code" else "codex"
        pool = getattr(self, "cli_subs_pool", None)
        sections = []
        if sub_prov == "codex":
            codex_sys = (sys_p or "").strip()
            if codex_sys and codex_sys in prompt:
                codex_sys = ""
            codex_sys = (codex_sys + "\n\n" + self._cli_access_note("codex", yolo, workdir)).strip()
            sections.append(f"[Системная инструкция]:\n{codex_sys}")
        if history:
            hist_text = self._format_history_for_cli(history, force_full_memory=force_full_memory)
            if hist_text:
                label = "[История диалога (полный контекст)]:" if force_full_memory else "[История предыдущего диалога]:"
                sections.append(f"{label}\n{hist_text}")
        sections.append(f"[Запрос пользователя]:\n{prompt}" if sections else prompt)
        actual_prompt = "\n\n".join(sections)

        cmd = [cli]
        if sub_prov == "claude":
            cmd.extend([
                "-p",
                "--input-format", "text",
                "--output-format", "stream-json",
                "--verbose",
                "--include-partial-messages",
                "--no-session-persistence",
            ])
            target_model = self._sanitize_claude_code_model(target_model)
            if target_model:
                cmd.extend(["--model", target_model])
            mcp_json = self._claude_code_mcp_config_json(base_env)
            if mcp_json:
                cmd.extend(["--strict-mcp-config", "--mcp-config", mcp_json])
            media_dirs = sorted({
                os.path.dirname(os.path.abspath(str(fp)))
                for fp in (file_paths or ())
                if fp and os.path.isfile(str(fp))
            })
            orch_ws = (_ORCH_TURN.get() or {}).get("workspace") if self._orch_role() == "master" else ""
            if orch_ws and orch_ws not in media_dirs:
                media_dirs.append(orch_ws)
            for d in media_dirs:
                if d and os.path.abspath(d) != os.path.abspath(workdir or ""):
                    cmd.extend(["--add-dir", d])
            if yolo:
                cmd.extend(["--dangerously-skip-permissions", "--add-dir", "/"])
                if hasattr(os, "geteuid") and os.geteuid() == 0:
                    base_env = {**base_env, "IS_SANDBOX": "1"}
            else:
                allowed = ["Read", "Glob", "Grep", "WebFetch", "TodoWrite"]
                if self.config.get("claude_code_web_search", True):
                    allowed.append("WebSearch")
                if mcp_json:
                    allowed.append("mcp__telegram-bridge")
                cmd.extend(["--allowedTools", ",".join(allowed)])
            if reasoning_effort and reasoning_effort in {"low", "medium", "high", "xhigh", "max"}:
                cmd.extend(["--effort", reasoning_effort])
            disallowed = ["AskUserQuestion"]
            if not self.config.get("claude_code_web_search", True):
                disallowed.append("WebSearch")
            cmd.extend(["--disallowedTools", ",".join(disallowed)])
            sys_text = (sys_p or "").strip()
            access_note = self._cli_access_note("claude_code", yolo, workdir)
            sys_text = (sys_text + "\n\n" + access_note).strip() if sys_text else access_note
            if mcp_json:
                if self._is_heroku_eval_only_mode():
                    mcp_note = (
                        "Включён автономный режим Heroku Eval (полный Telegram-мост отключён). "
                        "Доступен mcp__telegram-bridge__telegram_eval (client, message, reply, chat_id, target, answer, resolve_peer, functions, types), "
                        "а также mcp__telegram-bridge__telegram_ask_user и mcp__telegram-bridge__telegram_rich_attach. "
                        "Итоговый ответ пиши обычным текстом: он сам уйдёт в чат. "
                    )
                else:
                    mcp_note = (
                        "Инструменты Telegram доступны тебе нативно как MCP-инструменты сервера telegram-bridge "
                        "(mcp__telegram-bridge__telegram_send, ..._telegram_chat_interact, ..._telegram_message_click и др.) - вызывай их напрямую. "
                        "JSON-действия моста в тексте ответа тоже поддерживаются, но нативный вызов предпочтительнее. "
                        "Итоговый ответ пиши обычным текстом: он сам уйдёт в чат. "
                        "Вопрос владельцу - только через mcp__telegram-bridge__telegram_ask_user. "
                    )
                sys_text = ((sys_text + "\n\n") if sys_text else "") + mcp_note + ASK_BY_BUTTONS_RU
            if sys_text:
                cmd.extend(["--append-system-prompt", sys_text])
        else:
            cmd.extend(["exec", "--json", "--skip-git-repo-check", "--ephemeral"])
            if target_model:
                cmd.extend(["-m", target_model])
            codex_eff = str(self.config.get("codex_reasoning_effort") or "default").strip().lower()
            if codex_eff in {"minimal", "low", "medium", "high", "xhigh", "max"}:
                cmd.extend(["-c", f'model_reasoning_effort="{codex_eff}"'])
            else:
                codex_eff = None
            if yolo:
                cmd.append("--dangerously-bypass-approvals-and-sandbox")
            else:
                cmd.append("--approve-for-me")
            if self.config.get("thinking_preview", True):
                cmd.extend(["-c", 'model_reasoning_summary="detailed"'])
            cmd.append("-")
            images = []
            for fp in (file_paths or ()):
                if str(fp).lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif")):
                    images.append(str(fp))
                    cmd.extend(["-i", str(fp)])

        auth_kind = self._cli_pool_auth_kind(provider)
        accounts_count = 0
        if pool:
            with contextlib.suppress(Exception):
                accounts_count = len(pool.filter_by_auth(pool.list_accounts(sub_prov, sync_first=True), auth_kind))
            if auth_kind == "apikey" and accounts_count == 0 and self._import_config_keys_to_cli_pool(provider):
                accounts_count = len(pool.filter_by_auth(pool.list_accounts(sub_prov), auth_kind))
        if auth_kind == "apikey" and accounts_count == 0:
            raise RuntimeError(
                pool.describe_unavailable_reason(sub_prov, auth_kind=auth_kind)
                if pool
                else "Пул ключей недоступен."
            )
        max_attempts = max(1, min(accounts_count, 10))
        tried_ids = set()
        last_pool_err = ""
        matched_k = self._match_session_key(chat_id)
        sess_obj = self._request_sessions.get(matched_k) if matched_k else None
        _live_th_placeholder = "Модель размышляет…"
        _raw_prior = (
            list(on_chunk.state.get("thinking_steps") or [])
            if isinstance(getattr(on_chunk, "state", None), dict)
            else []
        )
        if not _raw_prior:
            _cur_sink = _THINKING_SINK.get()
            if isinstance(_cur_sink, list):
                _raw_prior = list(_cur_sink)
        prior_thinking = [
            dict(s) for s in _raw_prior
            if isinstance(s, dict) and str(s.get("text") or "").strip() not in {"", _live_th_placeholder}
        ]

        def _combine_with_prior(steps: list) -> list:
            merged = []
            for item in (*prior_thinking, *steps):
                if not isinstance(item, dict):
                    continue
                entry = dict(item)
                entry["step"] = len(merged) + 1
                merged.append(entry)
            return self._sanitize_full_thinking_steps(merged)

        for attempt_idx in range(max_attempts):
            pool_acc = (
                pool.select_account(sub_prov, exclude_ids=tried_ids, allow_cooling=False, auth_kind=auth_kind)
                if pool and accounts_count > 0
                else None
            )
            if pool and accounts_count > 0 and pool_acc is None:
                reason = pool.describe_unavailable_reason(sub_prov, exclude_ids=tried_ids, auth_kind=auth_kind)
                if last_pool_err:
                    raise RuntimeError(f"{reason}\n({last_pool_err[:240]})")
                raise RuntimeError(reason)

            attempt_env = pool.prepare_env(pool_acc, base_env) if (pool and pool_acc) else dict(base_env)
            if pool_acc:
                tried_ids.add(pool_acc.id)

            async def _spawn(command, *, server=False):
                env = gnx_tz.cli_env(dict(attempt_env))
                run_cmd, run_env, run_dir = await self._cli_isolate(
                    command, env, provider, workdir, chat_id, file_paths, *self._cli_orch_roots(),
                )
                child = await asyncio.create_subprocess_exec(
                    *run_cmd,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL if server else asyncio.subprocess.PIPE,
                    env=gnx_tz.cli_env(run_env),
                    cwd=run_dir,
                    limit=CLI_LINE_LIMIT,
                    **SUBPROCESS_GROUP_KWARGS,
                )
                if sess_obj is not None:
                    sess_obj["proc"] = child
                return child, run_dir, _owned_pgid(child.pid)

            streamed_text = ""
            assistant_text = ""
            final_result_text = ""
            codex_items: dict = {}
            codex_order: list = []
            exec_used_tools = False
            stdout_plain = []
            stderr_lines = []
            err_from_events = ""
            last_usage = None
            rate_info_holder: dict = {}
            claude_tool_items: dict = {}
            claude_first_cache = None
            claude_latest_ctx = 0
            claude_latest_cache = 0
            claude_out_sum = 0
            claude_cur_msg_out = 0
            thinking_items: list = []
            reasoning_idx_by_id: dict = {}
            live_thinking_buf = ""
            t_start = time.time()
            if isinstance(getattr(on_chunk, "state", None), dict):
                if prior_thinking:
                    on_chunk.state["thinking_steps"] = [dict(s) for s in prior_thinking]
                else:
                    on_chunk.state.pop("thinking_steps", None)
            _init_sink = _THINKING_SINK.get()
            if isinstance(_init_sink, list):
                _init_sink[:] = [dict(s) for s in prior_thinking]

            def _push_thinking_state():
                if not thinking_items and not live_thinking_buf.strip():
                    return
                raw_steps = list(thinking_items)
                if live_thinking_buf.strip():
                    raw_steps.append({"step": len(raw_steps) + 1, "title": "анализ", "text": live_thinking_buf.strip()})
                sanitized = _combine_with_prior(raw_steps)
                if isinstance(getattr(on_chunk, "state", None), dict):
                    on_chunk.state["thinking_steps"] = sanitized
                t_sink = _THINKING_SINK.get()
                if isinstance(t_sink, list):
                    t_sink[:] = list(sanitized)

            async def _notify_thinking_runner():
                if isinstance(getattr(on_chunk, "state", None), dict):
                    _runner = on_chunk.state.get("_runner")
                    if callable(_runner):
                        with contextlib.suppress(Exception):
                            await _runner()

            codex_tool_items: dict = {}
            show_cmds = bool(self.config.get("show_agent_commands", False))

            async def _write_stdin():
                try:
                    proc.stdin.write(actual_prompt.encode("utf-8"))
                    await proc.stdin.drain()
                except Exception as exc:
                    logger.debug("%s stdin write error: %s", provider, exc)
                finally:
                    with contextlib.suppress(Exception):
                        proc.stdin.close()

            async def _read_stdout():
                nonlocal streamed_text, assistant_text, final_result_text, err_from_events, last_usage, exec_used_tools
                nonlocal claude_first_cache, claude_latest_ctx, claude_latest_cache, claude_out_sum, claude_cur_msg_out, live_thinking_buf
                while True:
                    line = await proc.stdout.readline()
                    if not line:
                        break
                    raw = line.decode("utf-8", errors="replace").strip()
                    if not raw:
                        continue
                    try:
                        ev = json.loads(raw)
                    except Exception:
                        stdout_plain.append(raw)
                        continue
                    if not isinstance(ev, dict):
                        continue

                    ev_type = ev.get("type")
                    if sub_prov == "claude":
                        if ev_type == "rate_limit_event":
                            rl_info = ev.get("rate_limit_info")
                            if isinstance(rl_info, dict):
                                rate_info_holder["info"] = rl_info
                                if pool and pool_acc:
                                    with contextlib.suppress(Exception):
                                        pool.update_usage_from_stream("claude", pool_acc.id, rl_info)
                            continue
                        if ev_type in {"assistant", "user"}:
                            await self._claude_code_trace_tools(ev, claude_tool_items, trace_sink, on_step)
                        if ev_type == "stream_event":
                            inner = ev.get("event") or {}
                            if inner.get("type") == "message_start":
                                if claude_cur_msg_out:
                                    claude_out_sum += claude_cur_msg_out
                                    claude_cur_msg_out = 0
                                mu = (inner.get("message") or {}).get("usage")
                                if isinstance(mu, dict):
                                    m_in = int(mu.get("input_tokens") or 0)
                                    m_cr = int(mu.get("cache_read_input_tokens") or 0)
                                    m_cc = int(mu.get("cache_creation_input_tokens") or 0)
                                    u_in = m_in + m_cr + m_cc
                                    if claude_first_cache is None and u_in > 0:
                                        claude_first_cache = m_cr
                                    if u_in > 0:
                                        claude_latest_ctx = u_in
                                        claude_latest_cache = m_cr
                                    if isinstance(getattr(on_chunk, "state", None), dict) and u_in:
                                        prior_ctx = min(claude_latest_ctx, int(claude_first_cache or 0))
                                        on_chunk.state["input_tokens"] = claude_latest_ctx
                                        on_chunk.state["usage_meta"] = {
                                            "input_tokens": claude_latest_ctx,
                                            "output_tokens": claude_out_sum,
                                            "cached_tokens": claude_latest_cache,
                                            "context_tokens": claude_latest_ctx,
                                            "prior_context_tokens": prior_ctx,
                                            "fresh_input_tokens": max(0, claude_latest_ctx - prior_ctx),
                                            "total_tokens": claude_latest_ctx + claude_out_sum,
                                        }
                                if streamed_text and not streamed_text.endswith("\n\n"):
                                    streamed_text = streamed_text.rstrip() + "\n\n"
                            elif inner.get("type") == "message_delta":
                                du = inner.get("usage")
                                if isinstance(du, dict) and du.get("output_tokens"):
                                    claude_cur_msg_out = max(claude_cur_msg_out, int(du.get("output_tokens") or 0))
                                    if isinstance(getattr(on_chunk, "state", None), dict):
                                        agg_out = claude_out_sum + claude_cur_msg_out
                                        on_chunk.state["output_tokens"] = max(int(on_chunk.state.get("output_tokens") or 0), agg_out)
                            if inner.get("type") == "content_block_delta":
                                delta = inner.get("delta") or {}
                                if delta.get("type") == "thinking_delta" and delta.get("thinking"):
                                    used_th = sum(len(str(x.get("text") or "")) for x in thinking_items) + len(live_thinking_buf)
                                    room_th = max(0, 60000 - used_th)
                                    if room_th > 0 and len(thinking_items) < 32:
                                        live_thinking_buf += str(delta["thinking"])[:room_th]
                                        _push_thinking_state()
                                        await _notify_thinking_runner()
                                elif delta.get("type") == "text_delta" and delta.get("text"):
                                    if live_thinking_buf.strip():
                                        thinking_items.append({"step": len(thinking_items) + 1, "title": "анализ", "text": live_thinking_buf.strip()})
                                        live_thinking_buf = ""
                                        _push_thinking_state()
                                    streamed_text += str(delta["text"])
                                    if on_chunk:
                                        with contextlib.suppress(Exception):
                                            await on_chunk(streamed_text, time.time() - t_start)
                        elif ev_type == "assistant":
                            msg_obj = ev.get("message") or {}
                            blocks = msg_obj.get("content") or []
                            for b in blocks:
                                if isinstance(b, dict) and b.get("type") == "thinking" and b.get("thinking"):
                                    t_txt = str(b["thinking"]).strip()
                                    if t_txt and not any(x.get("text") == t_txt for x in thinking_items):
                                        thinking_items.append({"step": len(thinking_items) + 1, "title": "анализ", "text": t_txt})
                                        live_thinking_buf = ""
                                        _push_thinking_state()
                                        await _notify_thinking_runner()
                            txt_parts = [b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text" and b.get("text")]
                            if txt_parts:
                                assistant_text = "\n".join(txt_parts)
                                if not streamed_text and on_chunk:
                                    with contextlib.suppress(Exception):
                                        await on_chunk(assistant_text, time.time() - t_start)
                            u = msg_obj.get("usage")
                            if isinstance(u, dict):
                                m_in = int(u.get("input_tokens") or 0)
                                m_cr = int(u.get("cache_read_input_tokens") or 0)
                                m_cc = int(u.get("cache_creation_input_tokens") or 0)
                                u_in = m_in + m_cr + m_cc
                                u_out = int(u.get("output_tokens") or 0)
                                if claude_first_cache is None and u_in > 0:
                                    claude_first_cache = m_cr
                                if u_in > 0:
                                    claude_latest_ctx = u_in
                                    claude_latest_cache = m_cr
                                claude_cur_msg_out = max(claude_cur_msg_out, u_out)
                                agg_out = claude_out_sum + claude_cur_msg_out
                                prior_ctx = min(claude_latest_ctx, int(claude_first_cache or 0))
                                last_usage = {
                                    "input_tokens": claude_latest_ctx,
                                    "output_tokens": agg_out,
                                    "cached_tokens": claude_latest_cache,
                                    "context_tokens": claude_latest_ctx,
                                    "prior_context_tokens": prior_ctx,
                                    "fresh_input_tokens": max(0, claude_latest_ctx - prior_ctx),
                                    "total_tokens": claude_latest_ctx + agg_out,
                                }
                                if isinstance(getattr(on_chunk, "state", None), dict):
                                    on_chunk.state["input_tokens"] = claude_latest_ctx
                                    on_chunk.state["output_tokens"] = agg_out
                                    on_chunk.state["usage_meta"] = dict(last_usage)
                        elif ev_type == "result":
                            u = ev.get("usage")
                            if isinstance(u, dict):
                                m_in = int(u.get("input_tokens") or 0)
                                m_cr = int(u.get("cache_read_input_tokens") or 0)
                                m_cc = int(u.get("cache_creation_input_tokens") or 0)
                                raw_in = m_in + m_cr + m_cc
                                u_out = int(u.get("output_tokens") or 0)
                                eff_ctx = claude_latest_ctx if claude_latest_ctx > 0 else raw_in
                                eff_cache = claude_latest_cache if claude_latest_ctx > 0 else m_cr
                                eff_prior = min(eff_ctx, int(claude_first_cache if claude_first_cache is not None else m_cr))
                                eff_out = max(claude_out_sum + claude_cur_msg_out, u_out)
                                last_usage = {
                                    "input_tokens": eff_ctx,
                                    "output_tokens": eff_out,
                                    "cached_tokens": eff_cache,
                                    "context_tokens": eff_ctx,
                                    "prior_context_tokens": eff_prior,
                                    "fresh_input_tokens": max(0, eff_ctx - eff_prior),
                                    "total_tokens": eff_ctx + eff_out,
                                }
                                if isinstance(getattr(on_chunk, "state", None), dict):
                                    on_chunk.state["input_tokens"] = eff_ctx
                                    on_chunk.state["output_tokens"] = eff_out
                                    on_chunk.state["usage_meta"] = dict(last_usage)
                            if ev.get("is_error"):
                                err_from_events = str(ev.get("result") or ev.get("error") or err_from_events)
                            elif ev.get("result"):
                                final_result_text = str(ev.get("result"))
                    else:
                        if ev_type in {"item.started", "item.updated", "item.completed"}:
                            item = ev.get("item") or {}
                            item_type = item.get("type") if isinstance(item, dict) else ""
                            if item_type and item_type not in {"agent_message", "message", "reasoning", "todo_list"}:
                                exec_used_tools = True
                                if trace_sink is not None and item_type in {
                                    "command_execution", "mcp_tool_call", "web_search",
                                    "file_change", "tool_call",
                                }:
                                    tk = str(item.get("id") or f"cx_{len(codex_tool_items)}")
                                    prev_raw = ""
                                    action_raw = str(item.get("tool") or item.get("name") or item_type)
                                    if item_type == "command_execution" and show_cmds:
                                        prev_raw = str(item.get("command") or "")
                                    elif item_type == "web_search":
                                        prev_raw = str(item.get("query") or "")
                                    elif item_type == "file_change":
                                        c_names = []
                                        for ch in (item.get("changes") or ()):
                                            pv = ch.get("path") if isinstance(ch, dict) else (ch if isinstance(ch, str) else "")
                                            bn = os.path.basename(str(pv or "").strip())
                                            if bn and bn not in c_names:
                                                c_names.append(bn)
                                            if len(c_names) >= 3:
                                                break
                                        prev_raw = ", ".join(c_names)
                                    elif item_type == "tool_call":
                                        args_obj = item.get("arguments")
                                        if isinstance(args_obj, dict):
                                            if args_obj.get("path"):
                                                prev_raw = _safe_image_label(args_obj["path"])
                                            else:
                                                for k in ("query", "question", "file"):
                                                    if isinstance(args_obj.get(k), str) and args_obj[k].strip():
                                                        prev_raw = args_obj[k].strip()
                                                        break
                                    if tk not in codex_tool_items:
                                        tool_num = sum(
                                            1 for e in trace_sink
                                            if isinstance(e, dict) and e.get("cycle") not in {"cli", "attachment"}
                                        ) + 1
                                        entry = {
                                            "cycle": f"tool #{tool_num}",
                                            "action": _scrub_secrets(action_raw)[:80],
                                            "preview": _scrub_secrets(prev_raw)[:160],
                                            "status": "running",
                                        }
                                        codex_tool_items[tk] = entry
                                        trace_sink.append(entry)
                                    elif not codex_tool_items[tk].get("preview") and prev_raw:
                                        codex_tool_items[tk]["preview"] = _scrub_secrets(prev_raw)[:160]
                                    if ev_type == "item.completed":
                                        failed = _item_is_error(item)
                                        codex_tool_items[tk]["status"] = "error" if failed else "success"
                                        dur = _item_duration_s(item)
                                        if dur is not None and not codex_tool_items[tk].get("preview"):
                                            codex_tool_items[tk]["elapsed"] = f"{dur}s"
                                    if on_step:
                                        with contextlib.suppress(Exception):
                                            await on_step(list(trace_sink))
                            if isinstance(item, dict) and item_type == "reasoning":
                                r_txt = _extract_reasoning_text(item)
                                if r_txt:
                                    scrubbed_r = _scrub_secrets(r_txt)
                                    title, body = _split_reasoning_title(scrubbed_r)
                                    if ev_type == "item.completed":
                                        rid = str(item.get("id") or "")
                                        if rid and rid in reasoning_idx_by_id:
                                            idx_existing = reasoning_idx_by_id[rid]
                                            thinking_items[idx_existing] = {
                                                "step": idx_existing + 1,
                                                "title": title,
                                                "text": body,
                                            }
                                        else:
                                            if rid:
                                                reasoning_idx_by_id[rid] = len(thinking_items)
                                            thinking_items.append({
                                                "step": len(thinking_items) + 1,
                                                "title": title,
                                                "text": body,
                                            })
                                        live_thinking_buf = ""
                                    else:
                                        live_thinking_buf = scrubbed_r
                                    _push_thinking_state()
                                    if isinstance(getattr(on_chunk, "state", None), dict):
                                        _runner = on_chunk.state.get("_runner")
                                        if callable(_runner):
                                            with contextlib.suppress(Exception):
                                                await _runner()
                            if isinstance(item, dict) and item_type in {"agent_message", "message"}:
                                item_id = str(item.get("id") or f"_anon_{len(codex_order)}")
                                txt = str(item.get("text") or "").strip()
                                if not txt and isinstance(item.get("content"), list):
                                    txt = "\n".join(
                                        c.get("text", "") for c in item["content"] if isinstance(c, dict) and c.get("text")
                                    ).strip()
                                if txt:
                                    if item_id not in codex_items:
                                        codex_order.append(item_id)
                                    codex_items[item_id] = txt
                                    combined = "\n\n".join(codex_items[k] for k in codex_order if codex_items.get(k))
                                    if on_chunk and combined:
                                        with contextlib.suppress(Exception):
                                            await on_chunk(combined, time.time() - t_start)
                        elif ev_type == "turn.completed":
                            u = ev.get("usage")
                            if isinstance(u, dict):
                                u_in = safe_nonneg_int(u.get("input_tokens"))
                                u_cached = safe_nonneg_int(u.get("cached_input_tokens"))
                                u_out = safe_nonneg_int(u.get("output_tokens"))
                                u_think = safe_nonneg_int(u.get("reasoning_output_tokens") or u.get("reasoning_tokens"))
                                prior_ctx = min(u_in, u_cached)
                                last_usage = {
                                    "input_tokens": u_in,
                                    "output_tokens": u_out,
                                    "cached_tokens": u_cached,
                                    "context_tokens": u_in,
                                    "prior_context_tokens": prior_ctx,
                                    "fresh_input_tokens": max(0, u_in - prior_ctx),
                                    "reasoning_tokens": u_think,
                                    "total_tokens": u_in + u_out,
                                }
                                if isinstance(getattr(on_chunk, "state", None), dict):
                                    on_chunk.state["input_tokens"] = u_in
                                    on_chunk.state["output_tokens"] = u_out
                                    on_chunk.state["usage_meta"] = dict(last_usage)
                                if u_think > 0 and not thinking_items and not live_thinking_buf.strip():
                                    thinking_items.append({
                                        "step": 1,
                                        "title": "скрыто сервером",
                                        "text": (
                                            f"Модель размышляла ({u_think} ток.) - сервер OpenAI "
                                            "не передал текст summary для этой модели."
                                        ),
                                    })
                                    _push_thinking_state()
                        elif ev_type in {"error", "turn.failed"}:
                            err_obj = ev.get("error") if isinstance(ev.get("error"), dict) else {}
                            err_msg = str(ev.get("message") or err_obj.get("message") or "").strip()
                            if err_msg:
                                err_from_events = err_msg

            async def _read_stderr():
                while True:
                    line = await proc.stderr.readline()
                    if not line:
                        break
                    t = line.decode("utf-8", errors="replace").strip()
                    if t:
                        stderr_lines.append(t)

            cancel_event = sess_obj.get("cancel_event") if sess_obj else None

            async def _attempt():
                nonlocal proc
                if cancel_event and cancel_event.is_set():
                    raise asyncio.CancelledError
                if sub_prov == "codex":
                    proc, cwd, server_pgid = await _spawn([cli, "app-server", "--listen", "stdio://"], server=True)
                    turn = await run_app_server(
                        proc, pgid=server_pgid, timeout=cli_timeout, cwd=cwd, prompt=actual_prompt, images=images,
                        model=target_model, effort=codex_eff, yolo=yolo, on_chunk=on_chunk, trace_sink=trace_sink,
                        on_step=on_step, show_commands=show_cmds,
                        request_summary=bool(self.config.get("thinking_preview", True)),
                        prior_thinking=prior_thinking,
                    )
                    if turn is not None:
                        if turn.thinking_steps:
                            sanitized_th = _combine_with_prior(turn.thinking_steps)
                            if isinstance(getattr(on_chunk, "state", None), dict):
                                on_chunk.state["thinking_steps"] = sanitized_th
                            t_sink = _THINKING_SINK.get()
                            if isinstance(t_sink, list):
                                t_sink[:] = list(sanitized_th)
                        return turn
                    if cancel_event and cancel_event.is_set():
                        raise asyncio.CancelledError
                proc, _, exec_pgid = await _spawn(cmd)
                try:
                    await asyncio.gather(_write_stdin(), _read_stdout(), _read_stderr(), proc.wait())
                except BaseException:
                    _kill_process_tree(proc, pgid=exec_pgid)
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(proc.wait(), timeout=1.0)
                    raise

            proc = None
            attempt = asyncio.create_task(_attempt())
            cancel_task = None
            if cancel_event:
                async def _watch_cancel():
                    await cancel_event.wait()
                    attempt.cancel()
                cancel_task = asyncio.create_task(_watch_cancel())

            try:
                turn = await asyncio.wait_for(attempt, timeout=cli_timeout)
            except asyncio.TimeoutError:
                raise asyncio.TimeoutError(f"{provider} CLI timeout ({cli_timeout}s)")
            finally:
                if cancel_task:
                    cancel_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError):
                        await cancel_task
                if sess_obj and sess_obj.get("proc") is proc:
                    sess_obj.pop("proc", None)

            if cancel_event and cancel_event.is_set():
                raise asyncio.CancelledError("Request cancelled by user (.gstop)")

            if turn is not None:
                result_text, last_usage, err_report = turn.text.strip(), turn.usage, turn.error
                exit_code = 1 if err_report else 0
            else:
                codex_text = "\n\n".join(codex_items[k] for k in codex_order if codex_items.get(k))
                result_text = (final_result_text or streamed_text or assistant_text or codex_text or "\n".join(stdout_plain)).strip()
                err_report = err_from_events or "\n".join(stderr_lines).strip()
                exit_code = proc.returncode

            if result_text and exit_code == 0:
                if pool and pool_acc:
                    pool.mark_success(sub_prov, pool_acc.id)
                if not last_usage:
                    in_est = max(1, len(actual_prompt) // 4)
                    out_est = max(1, len(result_text) // 4)
                    last_usage = {"input_tokens": in_est, "output_tokens": out_est, "total_tokens": in_est + out_est}
                self._remember_provider_usage(provider, target_model, last_usage)
                return _scrub_secrets(result_text)

            combined_err = (err_report or result_text or f"exit={exit_code}").strip()
            had_tools = bool(exec_used_tools or (turn and turn.used_tools) or (trace_sink and self._has_executed_tools(trace_sink)))
            limit_reset_ts = 0.0
            if sub_prov == "claude" and gnx_cli_subs_pool and rate_info_holder.get("info"):
                with contextlib.suppress(Exception):
                    limit_reset_ts = gnx_cli_subs_pool.claude_limit_reset_ts(rate_info_holder["info"])
            if not had_tools and pool and pool_acc and gnx_cli_subs_pool and (
                limit_reset_ts > 0
                or gnx_cli_subs_pool.is_rate_limit_error(combined_err)
                or gnx_cli_subs_pool.is_auth_error(combined_err)
            ):
                pool.mark_rate_limited(sub_prov, pool_acc.id, combined_err, until_ts=limit_reset_ts)
                last_pool_err = combined_err
                if attempt_idx + 1 < max_attempts:
                    continue

            raise RuntimeError(f"{provider} exit {exit_code}: {_scrub_secrets(combined_err)[:500]}")

        raise RuntimeError(f"{provider}: {last_pool_err[:300] or 'all accounts failed'}")
