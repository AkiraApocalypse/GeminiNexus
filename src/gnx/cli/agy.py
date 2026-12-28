"""Запуск Antigravity (agy) и его сессии."""

import re
import glob
import os
import time
import asyncio
import uuid
import json
import contextlib
import html
import shutil
from datetime import datetime
from gnx import agy_cleanup as gnx_agy_cleanup, paths as gnx_paths, safe_fs as gnx_safe_fs
from ..base import CLI_LINE_LIMIT, _kill_process_tree, _scrub_secrets, logger


_AGY_TAG_RE = re.compile(r'</?[a-zA-Z][a-zA-Z0-9:_-]*(?:\s{1,300}[^>]{0,300})?>')


def _agy_plain(text, limit: int = 4000) -> str:
    return _AGY_TAG_RE.sub('', html.unescape(str(text)[:limit]))


class CliAgyMixin:
    def _get_agy_session_id(self, chat_key: str, force_new: bool = False) -> str:
        if not hasattr(self, "_agy_conversations") or not isinstance(self._agy_conversations, dict):
            self._agy_conversations = {}
        chat_key = str(chat_key or "default")
        if force_new or chat_key not in self._agy_conversations or not self._agy_conversations[chat_key]:
            new_id = str(uuid.uuid4())
            self._agy_conversations[chat_key] = new_id
            self.db.set(self.strings["name"], "agy_conversations", self._agy_conversations)
        return self._agy_conversations[chat_key]

    def _reset_agy_session(self, chat_key: str) -> str:
        known = getattr(self, "_agy_conversations", None)
        old_id = known.get(str(chat_key or "default")) if isinstance(known, dict) else None
        new_id = self._get_agy_session_id(chat_key, force_new=True)
        if old_id and old_id != new_id:
            self._erase_agy_history_file(old_id)
        self._write_agy_history_file(new_id, [])
        return new_id

    def _agy_rebind(self, chat_key: str, conversation_id: str) -> None:
        if not isinstance(getattr(self, "_agy_conversations", None), dict):
            self._agy_conversations = {}
        old = self._agy_conversations.get(chat_key)
        if old == conversation_id:
            return
        self._agy_conversations[chat_key] = conversation_id
        self.db.set(self.strings["name"], "agy_conversations", self._agy_conversations)
        if old and old not in self._agy_conversations.values():
            self._erase_agy_history_file(old)

    @staticmethod
    def _agy_history_path(session_id: str) -> tuple:
        root = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli")
        brain_dir = str(gnx_paths.antigravity_session_dir(session_id)) if gnx_paths else os.path.join(root, "brain", str(session_id))
        return os.path.join(brain_dir, "chat_history.txt"), root

    def _forget_agy_sessions(self, keys=None) -> None:
        known = getattr(self, "_agy_conversations", None)
        if not isinstance(known, dict):
            return
        names = list(known) if keys is None else [str(key) for key in keys if str(key) in known]
        for name in names:
            session = known.pop(name, None)
            if session:
                self._erase_agy_history_file(session)
        if names:
            self.db.set(self.strings["name"], "agy_conversations", known)

    def _agy_installed(self) -> bool:
        binary = str(self.config.get("agy_path") or (gnx_paths.agy_bin_path() if gnx_paths else "agy"))
        return os.path.isfile(binary) or bool(shutil.which(binary))

    def _erase_agy_history_file(self, session_id: str) -> None:
        path, root = self._agy_history_path(session_id)
        try:
            gnx_safe_fs.remove(path, root)
        except Exception as e:
            logger.warning(f"Не удалось убрать старый chat_history.txt: {e}")

    async def _sweep_agy_copies_later(self) -> None:
        try:
            removed = await asyncio.to_thread(self._sweep_stale_agy_history_files)
        except Exception as e:
            logger.warning(f"Не удалось убрать старые копии памяти из папки Antigravity: {e}")
            return
        if removed:
            logger.info("Gemini: убрано старых копий памяти из папки Antigravity: %d", removed)

    _AGY_HISTORY_HEADER = "# История диалога сессии Antigravity: "

    def _sweep_stale_agy_history_files(self) -> int:
        root = os.path.join(os.path.expanduser("~"), ".gemini", "antigravity-cli")
        brain = os.path.join(root, "brain")
        known = getattr(self, "_agy_conversations", None)
        active = {str(v) for v in known.values()} if isinstance(known, dict) else set()
        removed = 0
        try:
            names = os.listdir(brain)
        except OSError:
            return 0
        for name in names:
            if name in active:
                continue
            path = os.path.join(brain, name, "chat_history.txt")
            try:
                if os.path.islink(os.path.join(brain, name)) or os.path.islink(path) or not os.path.isfile(path):
                    continue
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    if not fh.read(len(self._AGY_HISTORY_HEADER)).startswith(self._AGY_HISTORY_HEADER):
                        continue
                if gnx_safe_fs.remove(path, root):
                    removed += 1
            except OSError:
                continue
        return removed

    def _write_agy_history_file(self, session_id: str, history: list) -> str:
        hist_path, agy_root = self._agy_history_path(session_id)
        brain_dir = os.path.dirname(hist_path)
        if not os.path.isdir(agy_root) or not self._agy_installed():
            return hist_path
        recent_history = history[-30:] if len(history) > 30 else history
        lines = [
            f"{self._AGY_HISTORY_HEADER}{session_id}",
            f"# Сообщений в файле: {len(recent_history)} (всего в памяти: {len(history)})",
            "",
        ]
        user_tz = self._get_user_tz()
        for idx, item in enumerate(recent_history, 1):
            role = "Пользователь" if item.get("role") == "user" else "Ассистент"
            content = str(item.get("content") or "").strip()
            content = re.sub(r"^\[\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}\]\s*", "", content)
            if len(content) > 1500:
                content = content[:1500] + "... [сокращено]"
            date_str = ""
            if "date" in item and item["date"] and user_tz:
                try:
                    dt = datetime.fromtimestamp(item["date"], user_tz)
                    date_str = f" [{dt.strftime('%d.%m.%Y %H:%M')}]"
                except Exception:
                    pass
            lines.append(f"[{idx}] {role}{date_str}:\n{content}\n")

        try:
            root = agy_root
            if gnx_safe_fs:
                gnx_safe_fs.write_text(hist_path, "\n".join(lines), root)
            else:
                os.makedirs(brain_dir, exist_ok=True)
                with open(hist_path, "w", encoding="utf-8") as f:
                    f.write("\n".join(lines))
        except Exception as e:
            logger.warning(f"Не удалось записать chat_history.txt: {e}")
        return hist_path

    @staticmethod
    def _agy_conversation_exists(conv_id: str) -> bool:
        if not gnx_paths:
            return True
        name = gnx_paths.antigravity_session_dir(conv_id).name + ".db"
        pool = str(gnx_paths.antigravity_pool_dir())
        homes = [str(gnx_paths.home_dir()), os.path.join(pool, "apikey"), *glob.glob(os.path.join(pool, "profiles", "*"))]
        return any(os.path.isfile(os.path.join(home, ".gemini", "antigravity-cli", "conversations", name)) for home in homes)

    _AGY_CLEANUP_DB_KEY = "agy_cleanup_last"

    def _agy_cleanup_keep(self) -> set:
        known = getattr(self, "_agy_conversations", None)
        return {str(cid) for cid in known.values() if cid} if isinstance(known, dict) else set()

    async def _agy_cleanup_once(self) -> dict:
        lock = self.__dict__.setdefault("_agy_cleanup_lock", asyncio.Lock())
        if lock.locked() or not gnx_paths:
            return {}
        async with lock:
            root = str(gnx_paths.antigravity_cli_dir())
            binary = ""
            with contextlib.suppress(Exception):
                binary = self._get_cli_binary("agy") or ""
            if not binary or not os.path.isdir(root):
                return {}
            result = await asyncio.to_thread(
                gnx_agy_cleanup.run_cleanup, binary, root, str(gnx_paths.home_dir()), self._agy_cleanup_keep()
            )
            result["at"] = time.time()
            self.db.set(self.strings["name"], self._AGY_CLEANUP_DB_KEY, result)
            if result["conversations"] or result["brain"]:
                logger.info(
                    "Gemini: чистка agy - диалогов %d, папок brain %d, освобождено %.1f МБ",
                    result["conversations"], result["brain"], result["freed"] / 1048576,
                )
            if result["error"]:
                logger.warning("Gemini: чистка agy - agy ответил ошибкой: %s", result["error"])
            return result

    async def _agy_cleanup_loop(self) -> None:
        await asyncio.sleep(300)
        while True:
            try:
                if self.config.get("agy_cleanup", False):
                    last = self.db.get(self.strings["name"], self._AGY_CLEANUP_DB_KEY, {}) or {}
                    if time.time() - float(last.get("at") or 0) >= 86400:
                        await self._agy_cleanup_once()
            except Exception as e:
                logger.warning(f"Gemini: чистка agy не удалась: {e}")
            await asyncio.sleep(3600)

    def _agy_cleanup_note(self) -> str:
        if not self.config.get("agy_cleanup", False):
            return ("🧹 <b>Чистка диалогов agy:</b> выкл - его диалоги и копии присланных ему видео и картинок "
                    "остаются на диске навсегда.")
        text = ("🧹 <b>Чистка диалогов agy:</b> вкл - раз в сутки удаляются диалоги, которых не трогали 7 дней, "
                "вместе с копиями медиа. Диалоги, за которыми закреплены чаты, остаются.")
        last = self.db.get(self.strings["name"], self._AGY_CLEANUP_DB_KEY, {}) or {}
        if not last.get("at"):
            return text + " Первая чистка - в течение часа."
        when = ""
        with contextlib.suppress(Exception):
            when = datetime.fromtimestamp(float(last["at"]), self._get_user_tz()).strftime("%d.%m %H:%M")
        freed = float(last.get("freed") or 0) / 1048576
        size = f"{freed / 1024:.1f} ГБ" if freed >= 1024 else f"{freed:.0f} МБ"
        text += (f" Последняя: {when} - диалогов {int(last.get('conversations') or 0)}, "
                 f"папок {int(last.get('brain') or 0)}, освобождено {size}.")
        if last.get("error"):
            text += f" ⚠️ agy: <code>{html.escape(str(last['error'])[:150])}</code>"
        return text

    @staticmethod
    def _agy_api_key_error_kind(text: str) -> str:
        low = str(text or "").lower()
        if any(m in low for m in ("api key not valid", "api_key_invalid", "api key expired", "permission_denied", "error 401", "error 403")):
            return "invalid"
        if any(m in low for m in ("exceeded your current quota", "resource_exhausted", "error 429", "quota")):
            return "quota"
        if any(m in low for m in ("error 503", "status 503", "high demand")):
            return "overloaded"
        return ""

    def _agy_api_key_command(self, cmd: list, target_model: str, cli_timeout: int) -> list:
        low_model = str(target_model or "").lower()
        drop_model = bool(low_model) and (not low_model.startswith("gemini-") or "orchestrator" in low_model)
        out = [cmd[0], "--settings", self._AGY_API_KEY_SETTINGS]
        rest = list(cmd[1:])
        i = 0
        while i < len(rest):
            tok = rest[i]
            paired = i + 1 < len(rest)
            if paired and (tok in {"--settings", "--print-timeout"} or (drop_model and tok in {"--model", "--effort"})):
                i += 2
                continue
            out.append(tok)
            i += 1
        out.extend(["--print-timeout", f"{max(30, int(cli_timeout) - 5)}s"])
        return out

    async def _run_agy_on_api_keys(
        self,
        *,
        cmd: list,
        actual_prompt: str,
        env: dict,
        workdir: str,
        chat_id,
        chat_key: str,
        is_sliding: bool,
        force_conv,
        cli_timeout: int,
        on_chunk,
        on_step,
        trace_sink,
        provider: str,
        model_name: str,
        target_model: str,
        keep_conversation: bool = True,
        file_paths=None,
        rebind_conversation=None,
        mcp_ctx=None,
    ) -> str:
        pool = getattr(self, "agy_pool", None)
        if pool is None:
            raise RuntimeError("agy по API-ключу недоступен: не загружен nexus_agy_pool.")
        keys = self._get_sorted_keys()[: self._AGY_API_KEY_MAX_KEYS]
        if not keys:
            raise RuntimeError(
                "agy работает по API-ключу (.gcfg → CLI → Antigravity → 🔑 Вход), но в api_key нет "
                "доступных Google-ключей: добавьте ключ или верните вход «subscription»."
            )
        run_cmd = self._agy_api_key_command(cmd, target_model, cli_timeout)
        initial_sink_len = len(trace_sink) if trace_sink is not None else 0
        t_start = time.time()
        problems = []
        for idx, api_key in enumerate(keys, 1):
            if trace_sink is not None:
                del trace_sink[initial_sink_len:]
            result_text, stdout_lines, stderr_lines, agy_error_text, rc = await self._run_agy_attempt(
                cmd=run_cmd,
                actual_prompt=actual_prompt,
                attempt_env=pool.api_key_subprocess_env(api_key, env),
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
                t_start=t_start,
                file_paths=file_paths,
                keep_conversation=keep_conversation,
                rebind_conversation=rebind_conversation,
                mcp_ctx=mcp_ctx,
            )
            if result_text:
                return _scrub_secrets(result_text.strip())
            err_report = "\n".join(stderr_lines).strip() or agy_error_text or "\n".join(stdout_lines).strip()
            kind = self._agy_api_key_error_kind(err_report)
            tools_ran = bool(trace_sink is not None and self._has_executed_tools(trace_sink[initial_sink_len:]))
            if kind in {"invalid", "quota"} and not tools_ran:
                self._set_key_cooldown(
                    api_key,
                    86400 * 365 if kind == "invalid" else self._extract_retry_delay_seconds(err_report, 3600),
                )
                problems.append(f"ключ #{idx}: {'недействителен' if kind == 'invalid' else 'исчерпана квота'}")
                if idx < len(keys):
                    logger.warning(
                        "agy (API key): key #%d %s, trying the next key",
                        idx,
                        "is invalid" if kind == "invalid" else "is out of quota",
                    )
                    continue
                raise RuntimeError("agy по API-ключу: нет рабочего ключа - " + "; ".join(problems) + ".")
            if kind == "overloaded":
                raise RuntimeError(
                    "Gemini API перегружен (503 «high demand»): повторите позже или выберите другую модель."
                )
            if rc != 0:
                if "conversation" in err_report.lower() and chat_key and keep_conversation:
                    self._reset_agy_session(chat_key)
                raise RuntimeError(f"agy (API key) exit {rc}: {_scrub_secrets(err_report)[:500]}")
            if agy_error_text:
                raise RuntimeError(f"agy (API key) error: {_scrub_secrets(agy_error_text)[:500]}")
            return _scrub_secrets("\n".join(stdout_lines).strip())
        raise RuntimeError("agy по API-ключу: нет рабочего ключа.")

    async def _run_agy_attempt(
        self,
        cmd: list,
        actual_prompt: str,
        attempt_env: dict,
        workdir: str,
        chat_id,
        chat_key: str,
        is_sliding: bool,
        force_conv,
        cli_timeout: int,
        on_chunk,
        on_step,
        trace_sink,
        initial_sink_len: int,
        provider: str,
        model_name: str,
        target_model: str,
        t_start: float,
        file_paths=None,
        keep_conversation: bool = True,
        rebind_conversation=None,
        mcp_ctx=None,
    ) -> tuple:
        run_cmd, run_env, workdir = await self._agy_sandbox_wrap(cmd, attempt_env, workdir, chat_id, file_paths)
        proc = await asyncio.create_subprocess_exec(
            *run_cmd,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=run_env,
            cwd=workdir,
            start_new_session=True,
            limit=CLI_LINE_LIMIT,
        )
        matched_k = self._match_session_key(chat_id)
        if matched_k and matched_k in self._request_sessions:
            self._request_sessions[matched_k]["proc"] = proc
        stdout_lines = []
        stderr_lines = []
        result_text = ""
        agy_error_text = ""
        last_usage = None
        agy_conv_id = force_conv or None
        agy_tool_trace = []
        tool_steps_map = {}
        step_out_tokens = {}
        step_think_tokens = {}
        stream_first_cache = None
        stream_latest_ctx = 0
        stream_latest_cache = 0
        live_thinking_map = {}
        result_seen = killed_after_result = False
        if isinstance(getattr(on_chunk, "state", None), dict) and not on_chunk.state.get("input_tokens"):
            prompt_est = self._estimate_live_tokens(actual_prompt) if hasattr(self, "_estimate_live_tokens") else 0
            has_persisted_conv = bool(
                chat_key and not is_sliding and (force_conv or getattr(self, "_agy_conversations", {}).get(chat_key))
            )
            prior_known = (
                self._get_chat_context_tokens(chat_key, provider)
                if (has_persisted_conv and hasattr(self, "_get_chat_context_tokens"))
                else 0
            )
            prev_est_total = int(on_chunk.state.get("est_input_tokens") or 0)
            prev_est_meta = on_chunk.state.get("est_usage_meta") if isinstance(on_chunk.state.get("est_usage_meta"), dict) else {}
            if prior_known > 0:
                est_total = max(prior_known + prompt_est, prev_est_total)
                prior_ctx = prior_known
                fresh_in = max(0, est_total - prior_ctx)
            else:
                est_total = max(prompt_est, prev_est_total)
                prev_prior = int(prev_est_meta.get("prior_context_tokens") or 0)
                prior_ctx = prev_prior if est_total > prev_prior else 0
                fresh_in = max(0, est_total - prior_ctx)
            if est_total > 0:
                on_chunk.state["est_input_tokens"] = est_total
                on_chunk.state["est_usage_meta"] = {
                    "context_tokens": est_total,
                    "prior_context_tokens": prior_ctx,
                    "fresh_input_tokens": fresh_in,
                    "estimated": True,
                }

        async def _write_stdin():
            try:
                proc.stdin.write(actual_prompt.encode("utf-8"))
                await proc.stdin.drain()
            except Exception as exc:
                logger.debug("agy stdin write error: %s", exc)
            finally:
                with contextlib.suppress(Exception):
                    proc.stdin.close()
                    await proc.stdin.wait_closed()

        async def _sync_trace():
            if trace_sink is not None:
                del trace_sink[initial_sink_len:]
                trace_sink.extend(agy_tool_trace)
            if on_step and self.config.get("show_agent_log", True):
                pub = list(trace_sink) if trace_sink is not None else list(agy_tool_trace)
                with contextlib.suppress(Exception):
                    await on_step(pub)

        done_event = asyncio.Event()

        async def _read_stdout():
            nonlocal result_text, last_usage, agy_conv_id, agy_error_text, result_seen
            while not done_event.is_set():
                line = await proc.stdout.readline()
                if not line:
                    break
                raw_line = line.decode("utf-8", errors="replace")
                text = raw_line.strip()
                if not text:
                    continue
                try:
                    ev = json.loads(raw_line)
                    cid = ev.get("conversation_id") or ev.get("result", {}).get("conversation_id") or ev.get("init", {}).get("conversation_id")
                    if cid:
                        agy_conv_id = cid
                        if isinstance(mcp_ctx, dict):
                            mcp_ctx["agy_conv_id"] = cid
                    st = ev.get("step_update") or {}
                    usage = ev.get("result", {}).get("usage") or st.get("usage") or ev.get("usage")
                    if isinstance(usage, dict):
                        s_idx_u = ev.get("result", {}).get("step_index") if ev.get("result", {}).get("usage") else st.get("step_index")
                        u_raw_in = int(usage.get("input_tokens") or usage.get("prompt_tokens") or 0)
                        u_cache = int(usage.get("cache_read_tokens") or usage.get("cached_input_tokens") or 0)
                        u_out = int(usage.get("output_tokens") or usage.get("completion_tokens") or 0)
                        u_think = int(usage.get("thinking_tokens") or usage.get("reasoning_tokens") or 0)
                        u_ctx = u_raw_in + u_cache
                        if stream_first_cache is None and (u_raw_in or u_cache):
                            stream_first_cache = u_cache
                        if u_ctx > 0:
                            stream_latest_ctx = u_ctx
                            stream_latest_cache = u_cache
                        if s_idx_u is not None and not ev.get("result", {}).get("usage"):
                            step_out_tokens[s_idx_u] = max(step_out_tokens.get(s_idx_u, 0), u_out)
                            step_think_tokens[s_idx_u] = max(step_think_tokens.get(s_idx_u, 0), u_think)
                            agg_out = sum(step_out_tokens.values())
                            agg_think = sum(step_think_tokens.values())
                        else:
                            agg_out = max(sum(step_out_tokens.values()), u_out)
                            agg_think = max(sum(step_think_tokens.values()), u_think)
                        prior_ctx = min(stream_latest_ctx, int(stream_first_cache or 0))
                        fresh_in = max(0, stream_latest_ctx - prior_ctx)
                        last_usage = {
                            "input_tokens": stream_latest_ctx,
                            "output_tokens": agg_out,
                            "cached_tokens": stream_latest_cache,
                            "context_tokens": stream_latest_ctx,
                            "prior_context_tokens": prior_ctx,
                            "fresh_input_tokens": fresh_in,
                            "reasoning_tokens": agg_think,
                            "total_tokens": stream_latest_ctx + agg_out,
                        }
                        if isinstance(getattr(on_chunk, "state", None), dict):
                            on_chunk.state["input_tokens"] = stream_latest_ctx
                            on_chunk.state["output_tokens"] = agg_out
                            on_chunk.state["usage_meta"] = dict(last_usage)

                    if isinstance(st, dict) and (st.get("thinking_delta") or st.get("step_type") in {"thought", "thinking"}):
                        th_idx = st.get("step_index", 0)
                        th_delta = str(st.get("thinking_delta") or st.get("text_delta") or "")
                        if th_delta:
                            cur_total = sum(len(v) for v in live_thinking_map.values())
                            if th_idx in live_thinking_map or len(live_thinking_map) < 32:
                                room = max(0, 60000 - cur_total)
                                if room > 0:
                                    live_thinking_map[th_idx] = live_thinking_map.get(th_idx, "") + th_delta[:room]
                                    if isinstance(getattr(on_chunk, "state", None), dict):
                                        th_steps = [
                                            {"step": i, "title": "размышление", "text": txt}
                                            for i, (_k, txt) in enumerate(sorted(live_thinking_map.items()), 1)
                                        ]
                                        on_chunk.state["thinking_steps"] = self._sanitize_full_thinking_steps(th_steps)
                                        _runner = on_chunk.state.get("_runner")
                                        if callable(_runner):
                                            with contextlib.suppress(Exception):
                                                await _runner()

                    if isinstance(st, dict) and st.get("step_type") == "tool":
                        s_idx = st.get("step_index", len(agy_tool_trace) + 1)
                        s_name = st.get("tool_name") or st.get("tool_info", {}).get("name") or "tool"
                        s_state = str(st.get("state") or "").upper()
                        t_info = st.get("tool_info") or {}
                        t_params = t_info.get("parameters") or {}

                        raw_args = t_params.get("Arguments") or t_params.get("arguments") or t_params.get("args") or {}
                        if isinstance(raw_args, str):
                            with contextlib.suppress(Exception):
                                raw_args = json.loads(raw_args, strict=False)
                        if not isinstance(raw_args, dict):
                            raw_args = {}

                        if s_name in ("call_mcp_tool", "mcp_tool", "call_tool"):
                            real_name = t_params.get("ToolName") or t_params.get("name") or t_params.get("tool")
                            if real_name:
                                s_name = str(real_name).strip()

                        def _pick_preview_value(mapping: dict) -> str:
                            for v in mapping.values():
                                if isinstance(v, str) and v.strip():
                                    return v
                            for v in mapping.values():
                                if isinstance(v, (int, float)) and not isinstance(v, bool):
                                    return str(v)
                            return ""

                        preview = ""
                        if s_name.startswith("telegram_") or t_params.get("ServerName") == "telegram-bridge" or raw_args:
                            mcp_args = raw_args if raw_args else t_params
                            if "summary" in mcp_args and mcp_args["summary"]:
                                preview = str(mcp_args["summary"])
                            elif "question" in mcp_args and mcp_args["question"]:
                                preview = str(mcp_args["question"])
                            elif "text" in mcp_args and mcp_args["text"]:
                                tgt = f"[{mcp_args['target']}] " if mcp_args.get("target") else ""
                                preview = f"{tgt}{mcp_args['text']}"
                            elif "caption" in mcp_args and mcp_args["caption"]:
                                tgt = f"[{mcp_args['target']}] " if mcp_args.get("target") else ""
                                preview = f"{tgt}{mcp_args['caption']}"
                            elif "code" in mcp_args and mcp_args["code"]:
                                code_lines = [cl.strip() for cl in str(mcp_args["code"]).splitlines() if cl.strip()]
                                preview = code_lines[0] if code_lines else "eval"
                            elif "query" in mcp_args and mcp_args["query"]:
                                preview = f"query: {mcp_args['query']}"
                            elif "url" in mcp_args and mcp_args["url"]:
                                preview = f"url: {mcp_args['url']}"
                            elif "path" in mcp_args and mcp_args["path"]:
                                preview = f"file: {os.path.basename(str(mcp_args['path']))}"
                            elif "target" in mcp_args and mcp_args["target"]:
                                preview = f"target: {mcp_args['target']}"
                            elif "name" in mcp_args and mcp_args["name"]:
                                preview = f"name: {mcp_args['name']}"
                            else:
                                preview = _pick_preview_value(mcp_args)

                        if not preview:
                            if "CommandLine" in t_params:
                                preview = str(t_params["CommandLine"])
                            elif "command" in t_params:
                                preview = str(t_params["command"])
                            elif "Path" in t_params:
                                preview = os.path.basename(str(t_params["Path"]))
                            elif "AbsolutePath" in t_params:
                                preview = os.path.basename(str(t_params["AbsolutePath"]))
                            elif "TargetFile" in t_params:
                                preview = os.path.basename(str(t_params["TargetFile"]))
                            elif "query" in t_params:
                                preview = str(t_params["query"])
                            elif "Url" in t_params:
                                preview = str(t_params["Url"])
                            elif t_params:
                                preview = _pick_preview_value(t_params)

                        if preview:
                            preview = _scrub_secrets(_agy_plain(preview).strip())[:120]

                        if s_state == "ACTIVE":
                            item = {
                                "cycle": f"tool #{s_idx}",
                                "action": s_name,
                                "status": "running",
                                "preview": preview or "выполняется...",
                            }
                            if s_idx in tool_steps_map:
                                agy_tool_trace[tool_steps_map[s_idx]] = item
                            else:
                                tool_steps_map[s_idx] = len(agy_tool_trace)
                                agy_tool_trace.append(item)
                            await _sync_trace()
                        elif s_state == "DONE":
                            dur = st.get("duration_seconds")
                            dur_str = f" ({round(dur, 2)}s)" if dur is not None else ""
                            out = t_info.get("output")
                            out_str = ""
                            if isinstance(out, str) and out.strip():
                                clean_out = _scrub_secrets(_agy_plain(out.strip()).strip())
                                first_l = clean_out.split("\n")[0][:80].strip()
                                if first_l:
                                    out_str = f" - {first_l}"
                            item = {
                                "cycle": f"tool #{s_idx}",
                                "action": s_name,
                                "status": "success",
                                "preview": (preview or "готово") + dur_str + out_str,
                            }
                            if s_idx in tool_steps_map:
                                agy_tool_trace[tool_steps_map[s_idx]] = item
                            else:
                                tool_steps_map[s_idx] = len(agy_tool_trace)
                                agy_tool_trace.append(item)
                            await _sync_trace()
                        elif s_state in {"ERROR", "FAILED"}:
                            err_msg = ""
                            for reason in (st.get("error"), t_info.get("error"), t_info.get("output"), st.get("output"),
                                           st.get("message")):
                                if isinstance(reason, str) and reason.strip():
                                    err_msg = reason.strip().split("\n")[0]
                                    break
                            if not err_msg:
                                err_msg = "error"
                                logger.info("agy: tool step %s failed without a message (step fields: %s, tool_info fields: %s)",
                                            s_idx, ", ".join(sorted(map(str, st))), ", ".join(sorted(map(str, t_info))))
                            clean_err = _scrub_secrets(_agy_plain(err_msg).strip())[:120]
                            item = {
                                "cycle": f"tool #{s_idx}",
                                "action": s_name,
                                "status": "error",
                                "preview": (preview or "") + f" [ошибка: {clean_err}]",
                            }
                            if s_idx in tool_steps_map:
                                agy_tool_trace[tool_steps_map[s_idx]] = item
                            else:
                                tool_steps_map[s_idx] = len(agy_tool_trace)
                                agy_tool_trace.append(item)
                            await _sync_trace()

                    delta = ""
                    if ev.get("event") == "step_update":
                        if not (isinstance(st, dict) and st.get("step_type") in {"thought", "thinking"}):
                            delta = (st.get("text_delta") if isinstance(st, dict) else None) or ""
                    elif ev.get("event") == "result" or ev.get("type") == "result":
                        result_seen = True
                        resp = ev.get("result", {}).get("response") or ev.get("response")
                        if resp:
                            if not result_text or len(resp) >= len(result_text) or not result_text.startswith(resp):
                                result_text = resp
                        elif ev.get("result", {}).get("status") == "ERROR":
                            res_err = str(ev.get("result", {}).get("error") or "")
                            agy_error_text = res_err or agy_error_text
                            if any(w in res_err.lower() for w in ("safety", "blocked", "filter", "prohibited")):
                                result_text = "⚠️ В тексте обнаружено стоп-слово или сработал фильтр безопасности."
                        done_event.set()
                        break
                    elif ev.get("type") == "message" and ev.get("role") == "assistant":
                        delta = ev.get("content", "")
                    elif ev.get("type") == "text":
                        delta = ev.get("text", "")
                    elif ev.get("type") == "ERROR_MESSAGE":
                        err_msg = str(ev.get("content") or "")
                        agy_error_text = err_msg or agy_error_text
                        result_text = ""
                    if delta:
                        result_text += delta
                        if on_chunk:
                            with contextlib.suppress(Exception):
                                await on_chunk(result_text, time.time() - t_start)
                except Exception:
                    stdout_lines.append(text)
            done_event.set()

        async def _read_stderr():
            while not done_event.is_set():
                try:
                    line = await asyncio.wait_for(proc.stderr.readline(), timeout=0.5)
                except asyncio.TimeoutError:
                    if done_event.is_set():
                        break
                    continue
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    stderr_lines.append(text)

        cancel_task = None
        sess_obj = self._request_sessions.get(matched_k) if matched_k else None
        if sess_obj and sess_obj.get("cancel_event"):
            async def _watch_cancel():
                ev = sess_obj.get("cancel_event")
                if ev:
                    await ev.wait()
                    _kill_process_tree(proc)
            cancel_task = asyncio.create_task(_watch_cancel())

        try:
            await asyncio.wait_for(
                asyncio.gather(_write_stdin(), _read_stdout(), _read_stderr()),
                timeout=cli_timeout,
            )
        except asyncio.TimeoutError:
            raise asyncio.TimeoutError(f"agy timeout ({cli_timeout}s)")
        finally:
            done_event.set()
            if cancel_task and not cancel_task.done():
                cancel_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await cancel_task
            if proc and proc.returncode is None:
                if result_text or result_seen:
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(proc.wait(), timeout=1.0)
                if proc.returncode is None:
                    killed_after_result = result_seen
                    _kill_process_tree(proc)
                    with contextlib.suppress(Exception):
                        await asyncio.wait_for(proc.wait(), timeout=1.0)

        is_canc = False
        if sess_obj and sess_obj.get("cancel_event"):
            is_canc = sess_obj["cancel_event"].is_set()
        elif matched_k and self._request_sessions.get(matched_k, {}).get("cancel_event"):
            is_canc = self._request_sessions[matched_k]["cancel_event"].is_set()
        if is_canc:
            raise asyncio.CancelledError("Request cancelled by user (.gstop)")

        if trace_sink is not None:
            del trace_sink[initial_sink_len:]
            trace_sink.extend(agy_tool_trace)

        target_cid = agy_conv_id or (self._agy_conversations.get(chat_key) if hasattr(self, "_agy_conversations") and chat_key else None)
        turn_data = await asyncio.to_thread(self._extract_agy_turn_data, target_cid, home_dir=attempt_env.get("HOME"))
        tr_resp = str(turn_data.get("response_text") or "").strip()
        rt_clean = str(result_text or "").strip()
        if tr_resp and rt_clean and len(tr_resp) > len(rt_clean) and tr_resp.startswith(rt_clean):
            logger.info(
                "agy: recovered %d trailing char(s) clipped by stream-json from transcript",
                len(tr_resp) - len(rt_clean),
            )
            result_text = tr_resp
        agy_usage = turn_data.get("usage") or {}
        agy_thinking = turn_data.get("thinking_steps") or []
        if agy_thinking and isinstance(getattr(on_chunk, "state", None), dict):
            on_chunk.state["thinking_steps"] = agy_thinking
        elif live_thinking_map and isinstance(getattr(on_chunk, "state", None), dict):
            th_steps = [
                {"step": i, "title": "размышление", "text": txt}
                for i, (_k, txt) in enumerate(sorted(live_thinking_map.items()), 1)
            ]
            on_chunk.state["thinking_steps"] = self._sanitize_full_thinking_steps(th_steps)
        if agy_usage and (agy_usage.get("input_tokens") or agy_usage.get("output_tokens")):
            if last_usage and not agy_usage.get("reasoning_tokens") and last_usage.get("reasoning_tokens"):
                agy_usage["reasoning_tokens"] = last_usage["reasoning_tokens"]
            last_usage = agy_usage
        elif not last_usage:
            in_est = max(1, len(actual_prompt) // 4)
            out_est = max(1, len(result_text) // 4) if result_text else 0
            last_usage = {
                "input_tokens": in_est,
                "output_tokens": out_est,
                "cached_tokens": 0,
                "context_tokens": in_est,
                "prior_context_tokens": 0,
                "fresh_input_tokens": in_est,
                "reasoning_tokens": 0,
                "total_tokens": in_est + out_est,
            }

        if result_text:
            self._remember_provider_usage(provider, model_name or target_model, last_usage)

        returncode = proc.returncode
        if result_seen and not agy_error_text:
            if not result_text:
                stdout_lines = []
            if killed_after_result:
                returncode = 0
        allow_rebind = bool(keep_conversation and not is_sliding) if rebind_conversation is None else bool(rebind_conversation)
        attempt_ok = bool(result_text) or (returncode == 0 and not agy_error_text and result_seen)
        if chat_key and agy_conv_id and allow_rebind and attempt_ok:
            self._agy_rebind(chat_key, agy_conv_id)
        return result_text, stdout_lines, stderr_lines, agy_error_text, returncode
