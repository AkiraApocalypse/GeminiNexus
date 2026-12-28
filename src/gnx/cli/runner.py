"""Общий запуск запроса к CLI-агенту."""

import os
import time
import asyncio
import uuid
import contextlib
import nexus_agy_pool
from gnx import paths as gnx_paths, timezone_utils as gnx_tz
from gnx.bridge.catalog import _BRIDGE_REQUEST
from gnx.opencode_run import OpenCodeRun
from ..base import (
    CLI_LINE_LIMIT,
    AI_SKILLS_FILE,
    ASK_BY_BUTTONS_RU,
    GEMINI_TIMEOUT,
    PRIVACY_CLI_PROVIDERS,
    SECRETS_DIRECTIVE_RU,
    _CLI_UNTRUSTED,
    _ORCH_TURN,
    _kill_process_tree,
    _scrub_secrets,
    logger,
)


class CliRunnerMixin:
    def _agy_media_directive(self) -> str:
        tail = " Картинки: image-generator → session.message.send(path=...) → стоп."
        if self._agent_watches_video("agy"):
            return ("• Медиа: @путь читай напрямую (read_file). Видео открывай сам - увидишь и услышишь целиком; "
                    "у слишком большого ролика вместо файла приходят кадры @...frame_*.jpg (учитывай надписи/мемы, "
                    "НЕ запускай транскрибацию в shell)." + tail)
        return ("• Медиа: @путь читай напрямую; у видео уже готовы транскрипция и кадры @...frame_*.jpg (учитывай "
                "надписи/мемы, НЕ перезапускай транскрибацию в shell)." + tail)

    def _agy_other_tools_directive(self) -> str:
        allowed = self._get_codex_tg_allowed_actions()
        items = []
        if "telegram_script" in allowed:
            items.append("session.script.run(code) (цикл по обычным действиям моста через tg(action, ...), без файлов и сети)")
        if "telegram_eval" in allowed:
            items.append("session.command.eval(code) (MTProto/пакетные задачи)")
        packs = [op for op in ("list", "send", "add", "remove", "clear") if f"telegram_emoji_packs_{op}" in allowed]
        if packs:
            items.append("session.emoji.packs.{" + "|".join(packs) + "}")
        skills = [op for op in ("list", "get", "create", "delete") if f"telegram_skill_{op}" in allowed]
        if skills:
            items.append("session.skill.{" + "|".join(skills) + "}")
        if "telegram_memory_search" in allowed:
            items.append("session.memory.search(query|theme_id)")
        items.append("заметки [NOTE: ...] / [DEL_NOTE: №]")
        return "  - Прочее: " + " · ".join(items) + "."

    async def _cli_gen(self, provider, prompt, sys_p=None, file_paths=None, model_name=None, chat_id=None, on_chunk=None, history=None, on_step=None, trace_sink=None, force_conv=None, force_full_memory: bool = False, skip_conv: bool = False, force_model: bool = False, keep_conversation: bool = True):
        mem_problem = self._cli_memory_problem()
        if mem_problem:
            raise RuntimeError(mem_problem)
        await self._net_region_guard(provider)
        _default_agy = gnx_paths.agy_bin_path() if gnx_paths else "agy"
        _default_claude = self._get_cli_binary("claude_code") or (gnx_paths.claude_bin_path() if gnx_paths else "claude")
        _default_codex = self._get_cli_binary("codex") or (gnx_paths.codex_bin_path() if gnx_paths else "codex")
        cli_map = {
            "agy": self.config.get("agy_path") or _default_agy,
            "antigravity": self.config.get("agy_path") or _default_agy,
            "claude_code": (
                self.config.get("claude_code_path")
                if self.config.get("claude_code_path") and os.path.isfile(str(self.config.get("claude_code_path")))
                else _default_claude
            ),
            "codex": (
                self.config.get("codex_path")
                if self.config.get("codex_path") and os.path.isfile(str(self.config.get("codex_path")))
                else _default_codex
            ),
        }
        cli = self._cli_program(provider) if provider in PRIVACY_CLI_PROVIDERS else cli_map.get(provider) or provider
        if os.pathsep == ";" and provider in {"agy", "antigravity"}:
            cli = self._get_cli_binary("agy") or cli
        cmd = [cli]
        target_model = self._per_cli_model(provider, model_name or "")
        if force_model and model_name and provider not in {"agy", "antigravity"}:
            target_model = (
                self._sanitize_claude_code_model(model_name) if provider == "claude_code" else str(model_name).strip()
            )
        target_sys = self._cli_target_sys(provider, sys_p)
        yolo_keys = {
            "agy": "agy_yolo",
            "antigravity": "agy_yolo",
            "claude_code": "claude_code_yolo",
            "opencode": "opencode_yolo",
            "codex": "codex_yolo",
            "gh_copilot": "gh_copilot_yolo",
            "qwen_cli": "qwen_cli_yolo",
        }
        yolo = bool(self.config.get(yolo_keys.get(provider, ""), True if provider in {"agy", "antigravity"} else False))
        if not keep_conversation:
            skip_conv = True
        untrusted = bool(_CLI_UNTRUSTED.get())
        if untrusted:
            yolo = False
            skip_conv = True
            keep_conversation = False
        orch_worker = self._orch_role() == "worker"
        if orch_worker:
            yolo = False
            keep_conversation = False
        reasoning_keys = {
            "agy": "agy_reasoning_effort",
            "antigravity": "agy_reasoning_effort",
            "claude_code": "claude_code_reasoning_effort",
            "opencode": "opencode_reasoning_effort",
        }
        reasoning_effort = str(self.config.get(reasoning_keys.get(provider, ""), "default") or "default").lower()

        full_prompt = prompt
        if file_paths:
            seen_fp = set()
            unique_fps = []
            for fp in file_paths:
                fp_s = str(fp)
                if not fp_s or fp_s in seen_fp:
                    continue
                seen_fp.add(fp_s)
                if f"@{fp_s}" not in str(prompt or ""):
                    unique_fps.append(fp_s)
            if unique_fps:
                refs = " ".join(f"@{p}" for p in unique_fps)
                full_prompt = f"{refs}\n\n{prompt}"

        is_agy = provider in {"agy", "antigravity"} or ("agy" in os.path.basename(cli).lower())

        if is_agy:
            target_model = self._sanitize_agy_model(target_model, reasoning_effort)
            chat_key = "global_context" if self.config.get("global_memory") else (str(chat_id) if chat_id is not None else "")
            if untrusted:
                chat_key = f"gauto:{chat_id}"
            sliding_on = bool(self.config.get("sliding_window"))
            is_sliding = sliding_on and not force_full_memory
            is_orch_worker = self._orch_role() == "worker"
            memory_on = chat_id is None or self._is_memory_enabled(str(chat_id))
            if not memory_on:
                skip_conv = True
                keep_conversation = False
            active_conv = force_conv or ("" if (untrusted or is_orch_worker or skip_conv or sliding_on) else self._get_agy_session_id(chat_key))
            allow_rebind = bool(keep_conversation and not sliding_on and not untrusted and not is_orch_worker)

            if active_conv and not force_conv:
                t_log = str(gnx_paths.antigravity_transcript_file(active_conv)) if gnx_paths else os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli", "brain", str(active_conv), ".system_generated", "logs", "transcript.jsonl")
                if os.path.exists(t_log):
                    with contextlib.suppress(Exception):
                        if os.path.getsize(t_log) > 50 * 1024:
                            active_conv = self._reset_agy_session(chat_key)

            if active_conv and not untrusted and not is_orch_worker and memory_on and not skip_conv:
                full_history = self._get_structured_history(chat_key)
                self._write_agy_history_file(active_conv, full_history)

            bridge_available = self._bridge_available()
            ask_rule_line = "• Вопрос владельцу: встроенный ask_question здесь НЕ работает (сразу возвращает пусто). " + ASK_BY_BUTTONS_RU
            if is_orch_worker:
                sys_parts = [
                    "[DIRECTIVES]",
                    "• Роль: участник команды моделей. Твой ответ читает Главная модель, а не пользователь: пиши по существу, обычным текстом/Markdown.",
                    "• Без premium-эмодзи, <tg-emoji> и оформления под Telegram. Инструментов Telegram у тебя нет.",
                    "• Медиа: @путь читай напрямую; у видео уже готовы транскрипция и кадры @...frame_*.jpg.",
                ]
            elif not bridge_available:
                sys_parts = [
                    "[DIRECTIVES]",
                    "• Роль: ИИ-ассистент в Telegram. Разметка ответа - HTML или Markdown.",
                    "• Вывод: строго обычный текст (prose) - он идёт напрямую в чат. ЗАПРЕЩЕНЫ сырые JSON-вызовы моста и системные команды терминала/сканирование логов без явной просьбы.",
                    "• Встроенный ask_question здесь не работает: если нужно уточнение, задай вопрос в самом ответе.",
                ]
            elif self._is_heroku_eval_only_mode():
                sys_parts = [
                    "[DIRECTIVES]",
                    "• Роль: ИИ-ассистент в Telegram (режим Heroku Eval: полный мост отключён).",
                    "• Prose vs Eval: на обычные вопросы отвечай СРАЗУ обычным текстом (prose). Для задач в Telegram вызывай telegram_eval / session.command.eval(code, timeout=1..300).",
                    "• Песочница eval: client, message, reply, chat_id, target, answer, resolve_peer, functions, types. Чтение сразу, изменения - по подтверждению владельца (в YOLO до 5 простых).",
                    ask_rule_line,
                    "• Вложения в Rich-ответ: telegram_rich_attach(path=...).",
                    self._agy_media_directive(),
                    "• Границы: ЗАПРЕЩЕНО запускать shell/логи/grep, читать TELEGRAM_BRIDGE_TOOLS.md или loaded_modules/* без явной просьбы владельца. В eval не выводи секреты/токены/auth_key.",
                ]
            else:
                sys_parts = [
                    "[DIRECTIVES]",
                    "• Роль: ИИ-ассистент в Telegram.",
                    "• Prose vs Tools: на обычные вопросы и беседу отвечай СРАЗУ обычным текстом (prose, без JSON и без session.chat.interact - бот сам отправит ответ в чат).",
                    ask_rule_line,
                    "• Протокол действий: нативные MCP-тулы telegram-bridge вызывай напрямую; либо верни СТРОГО один чистый JSON {\"action\": \"...\", ...} БЕЗ предварительного текста. Финальный ответ пиши один раз без JSON.",
                    "• Границы: ЗАПРЕЩЕНО запускать shell/логи/grep, читать TELEGRAM_BRIDGE_TOOLS.md или loaded_modules/* без явной просьбы владельца. В eval не выводи секреты/токены/auth_key.",
                    "• Веб: для свежих фактов, цен, новостей и ссылок ОБЯЗАТЕЛЬНО используй web.search(query, limit) и web.fetch(url) - никогда не выдумывай поиск.",
                    self._agy_media_directive(),
                    "• Targets: current_chat | me/saved_messages | reply_user | название чата (ищется автоматически) | @username | numeric ID.",
                    "• Основные действия моста:",
                    "  - Чаттинг (только по просьбе пообщаться в чате, до 6-8 шагов): session.chat.interact(target, text?, reply_to?, limit?, wait_seconds=2..4)",
                    "  - Чтение: session.message.history(target, limit, from_user?) · session.message.search(target, query, limit) · session.message.get(target, message_ids) · session.dialogs.list(limit)",
                    "  - Отправка/реплаи/кнопки (никогда через eval!): session.message.send(target, text?, path?, caption?, reply_to='reply'|'current'|id) · session.message.click(target, message_id?, text|row+col|index|data) - нажать инлайн-кнопку.",
                    self._agy_other_tools_directive(),
                ]
            target_sys = str(target_sys or "").replace(SECRETS_DIRECTIVE_RU, "").strip()
            if SECRETS_DIRECTIVE_RU not in "\n".join(sys_parts):
                sys_parts.extend(["", SECRETS_DIRECTIVE_RU])
            target_sys_str = str(target_sys or "")
            has_tgp = "[TGP_EMOJIS]" in target_sys_str or "ДОСТУПНЫЕ PREMIUM ЭМОДЗИ (TGP):" in target_sys_str
            tgp_injection = "" if (is_orch_worker or has_tgp) else self._get_tgp_prompt_injection()
            if tgp_injection:
                sys_parts.extend(["", tgp_injection])
            has_skills = f"[SKILLS ({AI_SKILLS_FILE})" in target_sys_str
            skills = [] if (is_orch_worker or has_skills) else [s for s in self._get_ai_skills() if s.get("enabled", True)]
            if skills:
                skills_desc = "\n".join(f"  {i+1}. {s['name']} - {s.get('description', '')}" for i, s in enumerate(skills))
                sys_parts.extend(["", f"[SKILLS ({AI_SKILLS_FILE}) - применяй по контексту; полный текст через session.skill.get]:\n{skills_desc}"])
            if target_sys:
                if not is_orch_worker:
                    sys_parts.append("• Характер, стиль и язык ответа - из [USER_PROMPT] ниже.")
                sys_parts.append(f"\n[USER_PROMPT]:\n{target_sys}")
            system_block = "\n".join(sys_parts).strip()

            prompt_sections = []
            if system_block:
                prompt_sections.append(f"[Системная инструкция]:\n{system_block}")
            if history:
                hist_text = self._format_history_for_cli(history, force_full_memory=force_full_memory)
                if hist_text:
                    if force_full_memory:
                        label = "[История диалога (полный контекст)]:"
                    elif is_sliding or skip_conv:
                        label = "[История диалога (последние сообщения скользящего окна)]:"
                    else:
                        label = "[История предыдущего диалога]:"
                    prompt_sections.append(f"{label}\n{hist_text}")
            prompt_sections.append(f"[Запрос пользователя]:\n{full_prompt}")
            actual_prompt = "\n\n".join(prompt_sections)

            cmd = [cli, "--input-format", "text", "--output-format", "stream-json"]
            if active_conv and not sliding_on and not skip_conv and (force_conv or self._agy_conversation_exists(active_conv)):
                cmd.extend(["--conversation", active_conv])
            if yolo:
                cmd.append("--dangerously-skip-permissions")
            elif untrusted or orch_worker:
                cmd.append("--sandbox")
            if target_model:
                cmd.extend(["--model", target_model])
            if reasoning_effort and reasoning_effort.lower() in {"low", "medium", "high", "xhigh", "max"}:
                if (
                    not any(target_model.endswith(sfx) for sfx in ("-high", "-medium", "-low", "-xhigh", "-max", "-thinking"))
                    and "claude" not in target_model
                    and "orchestrator" not in target_model
                ):
                    cmd.extend(["--effort", reasoning_effort.lower()])
        elif provider == "claude_code":
            pass
        elif provider == "opencode":
            pass
        elif provider == "codex":
            pass
        elif provider == "gh_copilot":
            if target_model:
                cmd.extend(["--model", target_model])
            if yolo:
                cmd.append("--allow-all-tools")
        elif provider == "qwen_cli":
            if target_model:
                cmd.extend(["--model", target_model])
            if yolo:
                cmd.append("--yolo")

        orch_ws = (_ORCH_TURN.get() or {}).get("workspace") if orch_worker else ""
        if orch_ws and os.path.isdir(orch_ws):
            workdir = orch_ws
        elif provider == "opencode" and (untrusted or orch_worker):
            workdir = self._opencode_workdir("", False)
        else:
            workdir = self._resolve_cli_workdir(provider)
        env = os.environ.copy()
        
        env["PATH"] = gnx_paths.build_cli_path_env(env.get("PATH"))
        env["HOME"] = os.path.expanduser("~")

        _route = self._net_route_for(provider)
        self._net_proxy_env(env, await self._net_proxy_async(_route), agy=_route == "agy")

        env["TERM"] = "dumb"
        env["CI"] = "true"
        env["PAGER"] = "cat"
        env["PYTHONIOENCODING"] = "utf-8"
        gnx_tz.cli_env(env)

        cli_timeout = int(self.config.get("request_timeout") or GEMINI_TIMEOUT)
        mcp_ctx_id = uuid.uuid4().hex
        env["GEMINI_MCP_CTX_ID"] = mcp_ctx_id
        if getattr(self, "_MCP_IPC_SOCKET_PATH", None):
            env["GEMINI_MCP_SOCKET"] = str(self._MCP_IPC_SOCKET_PATH)
        mcp_ctxs = getattr(self, "_active_mcp_contexts", None)
        if mcp_ctxs is None:
            mcp_ctxs = {}
            self._active_mcp_contexts = mcp_ctxs
        _sess_map = getattr(self, "_request_sessions", None) or {}
        _sess_key = self._match_session_key(chat_id) if (chat_id and hasattr(self, "_match_session_key")) else chat_id
        _sess = _sess_map.get(_sess_key) if _sess_key else None
        _rich_atts = _sess.setdefault("rich_attachments", []) if isinstance(_sess, dict) else []
        mcp_ctxs[mcp_ctx_id] = {
            "untrusted": untrusted,
            "no_telegram": self._orch_role() == "worker",
            "request": _BRIDGE_REQUEST.get(),
            "chat_id": chat_id,
            "provider": provider,
            "agy_conv_id": active_conv if is_agy else "",
            "prompt": str(prompt or ""),
            "trace_sink": trace_sink,
            "on_step": on_step,
            "rich_attachments": _rich_atts,
        }
        self._latest_mcp_context_id = mcp_ctx_id
        self._active_cli_chat_id = chat_id

        try:
            if is_agy and self._agy_uses_api_keys():
                return await self._run_agy_on_api_keys(
                    cmd=cmd,
                    actual_prompt=actual_prompt,
                    env=env,
                    workdir=workdir,
                    chat_id=chat_id,
                    chat_key=chat_key,
                    is_sliding=is_sliding,
                    force_conv=force_conv,
                    cli_timeout=cli_timeout,
                    on_chunk=on_chunk,
                    on_step=on_step,
                    trace_sink=trace_sink,
                    provider=provider,
                    model_name=model_name,
                    target_model=target_model,
                    keep_conversation=keep_conversation,
                    file_paths=file_paths,
                    rebind_conversation=allow_rebind,
                    mcp_ctx=mcp_ctxs[mcp_ctx_id],
                )
            if is_agy:
                _t_start = time.time()
                initial_sink_len = len(trace_sink) if trace_sink is not None else 0
                pool = getattr(self, "agy_pool", None)
                tried_emails = set()
                accounts_count = 0
                if pool:
                    with contextlib.suppress(Exception):
                        accounts_count = len(pool.list_accounts(sync_first=True))
                max_attempts = max(1, min(accounts_count, 4))
                last_pool_err = ""
                for attempt in range(max_attempts):
                    pool_acc = (
                        pool.select_account(
                            model_name=target_model,
                            exclude_emails=tried_emails,
                            allow_cooling=False,
                        )
                        if pool
                        else None
                    )
                    if pool and accounts_count > 0 and pool_acc is None:
                        reason = pool.describe_unavailable_reason(target_model, tried_emails)
                        if last_pool_err:
                            raise RuntimeError(f"{reason}\n({last_pool_err[:240]})")
                        raise RuntimeError(reason)
                    run_cmd = list(cmd)
                    attempt_env = dict(env)
                    if pool and pool_acc:
                        tried_emails.add(pool_acc.email)
                        run_cmd, attempt_env = pool.prepare_account_subprocess(cmd, pool_acc, env)
                    if trace_sink is not None:
                        del trace_sink[initial_sink_len:]

                    result_text, stdout_lines, stderr_lines, agy_error_text, rc = await self._run_agy_attempt(
                        cmd=run_cmd,
                        actual_prompt=actual_prompt,
                        attempt_env=attempt_env,
                        workdir=workdir,
                        chat_id=chat_id,
                        chat_key=chat_key,
                        is_sliding=is_sliding,
                        force_conv=force_conv,
                        cli_timeout=cli_timeout,
                        on_chunk=on_chunk,
                        on_step=on_step,
                        trace_sink=trace_sink,
                        initial_sink_len=initial_sink_len,
                        provider=provider,
                        model_name=model_name,
                        target_model=target_model,
                        t_start=_t_start,
                        file_paths=file_paths,
                        keep_conversation=keep_conversation,
                        rebind_conversation=allow_rebind,
                        mcp_ctx=mcp_ctxs[mcp_ctx_id],
                    )

                    if result_text:
                        if pool and pool_acc:
                            pool.mark_success(pool_acc.email, model_name=target_model)
                        return _scrub_secrets(result_text.strip())

                    err_report = "\n".join(stderr_lines).strip() or agy_error_text or "\n".join(stdout_lines).strip()
                    had_executed_tools = bool(
                        trace_sink is not None and self._has_executed_tools(trace_sink[initial_sink_len:])
                    )
                    is_model_tier_err = "not recognized as a known model" in (err_report or "").lower()
                    if not had_executed_tools and pool and pool_acc and nexus_agy_pool and err_report and (
                        nexus_agy_pool.is_rate_limit_error(err_report)
                        or nexus_agy_pool.is_auth_error(err_report)
                        or is_model_tier_err
                    ):
                        if not is_model_tier_err:
                            pool.mark_rate_limited(pool_acc.email, err_report, model_name=target_model)
                        last_pool_err = err_report
                        if attempt + 1 < max_attempts:
                            logger.warning(
                                "agy pool failover from %s due to %s; trying next account",
                                nexus_agy_pool.mask_email(pool_acc.email),
                                "model/tier mismatch" if is_model_tier_err else "limit/auth error",
                            )
                            continue

                    if rc != 0:
                        if "conversation" in err_report.lower() and hasattr(self, "_agy_conversations") and chat_key and keep_conversation:
                            self._reset_agy_session(chat_key)
                        raise RuntimeError(f"agy exit {rc}: {err_report[:500]}")

                    if agy_error_text:
                        raise RuntimeError(f"agy error: {agy_error_text[:500]}")

                    return _scrub_secrets("\n".join(stdout_lines).strip())

            cage_rw, cage_ro = self._cli_orch_roots()
            workdir = await self._cli_effective_workdir(provider, env, workdir, chat_id, cage_rw)
            if provider in {"claude_code", "codex"}:
                return await self._run_claude_or_codex_cli(
                    provider=provider,
                    cli=cli,
                    prompt=full_prompt,
                    sys_p=target_sys,
                    file_paths=file_paths,
                    target_model=target_model,
                    yolo=yolo,
                    reasoning_effort=reasoning_effort,
                    chat_id=chat_id,
                    workdir=workdir,
                    base_env=env,
                    cli_timeout=cli_timeout,
                    on_chunk=on_chunk,
                    history=history,
                    trace_sink=trace_sink,
                    force_full_memory=force_full_memory,
                    on_step=on_step,
                )

            gen_sections = [f"[Доступ]:\n{self._cli_access_note(provider, yolo, workdir)}"]
            if target_sys and str(target_sys).strip() not in full_prompt:
                gen_sections.append(f"[Системная инструкция]:\n{target_sys}")
            if history:
                hist_text = self._format_history_for_cli(history, force_full_memory=force_full_memory)
                if hist_text:
                    gen_sections.append(f"[История диалога]:\n{hist_text}")
            gen_prompt = "\n\n".join(gen_sections + [full_prompt]) if gen_sections else full_prompt
            if provider in PRIVACY_CLI_PROVIDERS:
                gen_prompt = _scrub_secrets(gen_prompt)
            if provider in {"qwen_cli", "gh_copilot"}:
                env = self._private_cli_env(provider, env)
            if provider == "opencode":
                env = self._opencode_env(env, target_model, full_access=yolo)
                env["PWD"] = workdir
                cmd.extend(self._opencode_run_args(
                    await self._opencode_major(cli, env), model=target_model, effort=reasoning_effort,
                    yolo=yolo, files=file_paths, workdir=workdir,
                ))
            matched_k = self._match_session_key(chat_id)
            run_cmd, run_env, run_dir = await self._cli_isolate(cmd, env, provider, workdir, chat_id, file_paths,
                                                                cage_rw, cage_ro)
            proc = await asyncio.create_subprocess_exec(
                *run_cmd, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE, env=run_env, cwd=run_dir, start_new_session=True,
                **({"limit": CLI_LINE_LIMIT} if provider == "opencode" else {}),
            )
            if matched_k and matched_k in self._request_sessions:
                self._request_sessions[matched_k]["proc"] = proc
            try:
                if provider == "opencode":
                    run = OpenCodeRun(self, model_name or target_model, trace_sink, on_chunk=on_chunk)
                    return await asyncio.wait_for(run.stream(proc, gen_prompt.encode("utf-8"), on_step), timeout=cli_timeout)
                stdout, stderr = await asyncio.wait_for(proc.communicate(gen_prompt.encode("utf-8")), timeout=cli_timeout)
            except asyncio.TimeoutError:
                raise asyncio.TimeoutError(f"CLI timeout ({cli_timeout}s)")
            finally:
                if proc and proc.returncode is None:
                    _kill_process_tree(proc)
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(proc.wait(), timeout=1.0)
            if proc.returncode != 0:
                raise RuntimeError(f"CLI error {proc.returncode}: {_scrub_secrets(stderr.decode('utf-8', errors='replace'))[:500]}")
            res_str = _scrub_secrets(stdout.decode("utf-8", errors="replace").strip())
            in_est = max(1, len(full_prompt) // 4)
            out_est = max(1, len(res_str) // 4)
            self._remember_provider_usage(provider, model_name or target_model, {
                "input_tokens": in_est,
                "output_tokens": out_est,
                "total_tokens": in_est + out_est,
            })
            return res_str
        finally:
            mcp_ctxs.pop(mcp_ctx_id, None)
            rem_ids = list(mcp_ctxs.keys())
            self._latest_mcp_context_id = rem_ids[-1] if rem_ids else ""
            if mcp_ctxs:
                self._active_cli_chat_id = mcp_ctxs[self._latest_mcp_context_id].get("chat_id")
            elif getattr(self, "_active_cli_chat_id", None) == chat_id:
                self._active_cli_chat_id = None
