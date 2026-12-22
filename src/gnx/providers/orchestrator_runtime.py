"""Работа оркестратора из нескольких моделей."""

import re
import os
import shutil
import time
import asyncio
import uuid
import tempfile
import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl.utils import get_display_name
from gnx.providers import (
    http_clients as gnx_provider_http,
    orchestrator as gnx_orchestrator,
    routing as gnx_provider_routing,
)
from gnx.ui import renderer as gnx_renderer
from ..base import DB_ORCHESTRATOR_KEY, Image, PRIVACY_CLI_PROVIDERS, _ORCH_TURN, _USAGE_SINK, logger


class ProvidersOrchestratorRuntimeMixin:

    def _get_orchestrator_config(self) -> dict:
        if not gnx_orchestrator:
            return {
                "mode": "council",
                "master": {"provider": "agy", "model": "auto"},
                "workers": [],
                "max_rounds": 3,
                "worker_timeout_s": 180,
                "presets": {},
                "active_preset": "",
            }
        raw = self.db.get(self.strings["name"], DB_ORCHESTRATOR_KEY, None)
        norm = gnx_orchestrator.normalize_orchestrator_config(raw)
        if raw is None:
            self.db.set(self.strings["name"], DB_ORCHESTRATOR_KEY, norm)
        return norm

    def _save_orchestrator_config(self, cfg: dict) -> dict:
        norm = gnx_orchestrator.normalize_orchestrator_config(cfg) if gnx_orchestrator else dict(cfg or {})
        self.db.set(self.strings["name"], DB_ORCHESTRATOR_KEY, norm)
        return norm

    def _orchestrator_effective_model_label(self) -> str:
        cfg = self._get_orchestrator_config()
        mode = cfg.get("mode", "council")
        master = cfg.get("master", {})
        mp = str(master.get("provider") or "agy")
        mm = str(master.get("model") or "auto")
        enabled_cnt = sum(1 for w in (cfg.get("workers") or []) if w.get("enabled", True))
        return f"{mode} · {mp}/{mm} ({enabled_cnt}w)"

    def _orchestrator_resolve_slot_model(self, provider: str, model: str) -> str:
        prov = self._normalize_provider_name(provider)
        clean_m = str(model or "").strip()
        if not clean_m or clean_m.lower() == "auto":
            if prov in {"agy", "antigravity"}:
                cand = str(self.config.get("agy_model", "") or "").strip()
                return self._sanitize_agy_model(cand, str(self.config.get("agy_reasoning_effort") or ""))
            if prov in self.CLI_MODEL_KEYS:
                return self._cli_effective_model(prov, "")
            return self._provider_default_model(prov)
        if prov in {"agy", "antigravity"}:
            return self._sanitize_agy_model(clean_m, "")
        return clean_m

    async def _orchestrator_invoke_provider(
        self,
        provider: str,
        model: str,
        prompt: str,
        system_prompt: str = None,
        timeout: float = 180.0,
    ) -> str:
        turn = _ORCH_TURN.get() or {}
        if turn.get("sinks") is None:
            return await self._orch_invoke_impl(provider, model, prompt, system_prompt, None)
        prov = self._normalize_provider_name(provider)
        if prov == "orchestrator":
            prov = "google"
        eff_model = self._orchestrator_resolve_slot_model(prov, model)
        sink = []
        turn["sinks"].append((f"{prov}/{eff_model}" if eff_model else prov, sink))
        label = ""
        if gnx_orchestrator:
            with contextlib.suppress(Exception):
                label = str(gnx_orchestrator.CURRENT_LABEL.get() or "")
        label = label or ("Главная" if self._orch_role() == "master" else "вызов")
        t0 = time.monotonic()
        try:
            text = await self._orch_invoke_impl(provider, model, prompt, system_prompt, sink)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            sink.append({"action": label, "status": "error", "preview": f"{type(exc).__name__}: {exc}"[:160]})
            await self._orch_trace_changed(turn)
            raise
        sink.append({
            "action": label,
            "status": "success",
            "preview": f"{len(text or '')} симв. · {time.monotonic() - t0:.1f}s",
        })
        await self._orch_trace_changed(turn)
        return text

    @staticmethod
    async def _orch_trace_changed(turn) -> None:
        cb = (turn or {}).get("on_trace")
        if cb:
            with contextlib.suppress(Exception):
                await cb()

    async def _orch_invoke_impl(self, provider, model, prompt, system_prompt, sink) -> str:
        system_prompt = self._with_secrets_directive(system_prompt)
        prov = self._normalize_provider_name(provider)
        if prov == "orchestrator":
            prov = "google"
        eff_model = self._orchestrator_resolve_slot_model(prov, model)
        turn = _ORCH_TURN.get() or {}
        is_master = bool(turn) and self._orch_role() == "master"
        on_chunk = turn.get("on_master_chunk") if is_master else None
        chat_id = turn.get("chat_id")
        request_text = str(turn.get("request_text") or prompt or "")

        async def on_step(current=None):
            if current is not None and sink is not None and current is not sink:
                sink[:] = list(current)
            await self._orch_trace_changed(turn)

        bridge_route = self._bridge_route(prov) if is_master and chat_id is not None else ""

        if prov in gnx_provider_routing.CLI_PROVIDERS:
            explicit = bool(str(model or "").strip()) and str(model).strip().lower() != "auto"
            cli_prompt = prompt
            if system_prompt and prov not in {"agy", "antigravity", "claude_code", "codex"}:
                cli_prompt = f"[Системная инструкция]:\n{system_prompt}\n\n[Запрос]:\n{prompt}"
            return await self._cli_gen(
                prov,
                cli_prompt,
                sys_p=system_prompt,
                file_paths=list(turn.get("cli_files") or []) or None,
                model_name=eff_model,
                chat_id=chat_id,
                on_chunk=on_chunk,
                history=None,
                on_step=on_step if sink is not None else None,
                trace_sink=sink,
                skip_conv=True,
                keep_conversation=False,
                force_full_memory=False,
                force_model=explicit,
            )

        if prov == "google":
            trace_out = [] if bridge_route == "google" else None
            try:
                return await self._google_generate_text_ephemeral(
                    model_name=eff_model,
                    prompt=prompt,
                    parts=list(turn.get("media_parts") or []) or None,
                    system_instruction=system_prompt,
                    bridge_chat_id=chat_id if bridge_route == "google" else None,
                    on_step=on_step if bridge_route == "google" else None,
                    trace_out=trace_out,
                    on_chunk=None if bridge_route else on_chunk,
                )
            finally:
                if trace_out and sink is not None:
                    sink[:] = trace_out

        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        images = list(turn.get("api_images") or [])
        messages.append({"role": "user", "content": [{"type": "text", "text": prompt}, *images] if images else prompt})
        temp = self._temperature_for(prov)

        if bridge_route in {"anthropic", "openai", "text"} and (
            prov == "anthropic" or prov in gnx_provider_http.OPENAI_PROVIDER_SPECS
        ):
            if bridge_route == "anthropic":
                text, b_trace = await self._bridge_anthropic_loop(eff_model, messages, chat_id, request_text, on_step=on_step)
            elif bridge_route == "openai":
                text, b_trace = await self._bridge_openai_loop(prov, eff_model, messages, chat_id, request_text, on_step=on_step)
            else:
                text_messages = self._bridge_messages_with_contract(messages, chat_id, "text")

                async def ask_text(followups):
                    return await self._send_to_OpenAI_format_api(prov, eff_model, [*text_messages, *followups], temp)

                text, b_trace = await self._bridge_text_loop(chat_id, request_text, ask_text, on_step=on_step)
            if sink is not None:
                sink[:] = list(b_trace or [])
            return text

        if prov == "anthropic":
            return await self._send_to_anthropic_api(
                eff_model,
                messages,
                temp,
                stream=on_chunk is not None,
                on_chunk=on_chunk,
            )

        if prov in gnx_provider_http.OPENAI_PROVIDER_SPECS:
            return await self._send_to_OpenAI_format_api(
                prov,
                eff_model,
                messages,
                temp,
                stream=on_chunk is not None,
                on_chunk=on_chunk,
            )

        raise ValueError(f"Провайдер '{prov}' не поддерживается в оркестраторе")

    def _orch_trace_view(self, turn) -> list:
        out = []
        for tag, entries in list((turn or {}).get("sinks") or []):
            for entry in list(entries):
                if isinstance(entry, dict):
                    out.append({**entry, "action": f"{tag} · {entry.get('action', '')}"})
        return out

    async def _orch_prepare_turn(self, parts: list, request_text: str, chat_id) -> dict:
        turn = {
            "chat_id": chat_id, "request_text": request_text, "sinks": [],
            "cli_files": [], "media_parts": [], "api_images": [], "workspace": "",
        }
        with contextlib.suppress(Exception):
            turn["workspace"] = await asyncio.to_thread(tempfile.mkdtemp, prefix="gnx_orch_")
        media = [p for p in (parts or []) if getattr(p, "inline_data", None) is not None]
        if not media:
            return turn
        turn["media_parts"] = media
        with contextlib.suppress(Exception):
            _, turn["cli_files"] = await gnx_provider_routing.prepare_cli_media_and_prompt(
                parts,
                request_text,
                extract_video_keyframes_fn=self._extract_video_keyframes,
                image_module=Image,
                logger=logger,
                video_frames_only=self._memory_light(),
            )
        with contextlib.suppress(Exception):
            content = await gnx_provider_routing.build_openai_content_parts(
                parts,
                request_text,
                extract_video_preview_fn=self._extract_video_preview_frame,
            )
            if isinstance(content, list):
                turn["api_images"] = [c for c in content if isinstance(c, dict) and c.get("type") == "image_url"]
        return turn

    async def _orch_release_turn(self, turn) -> None:
        for path in (turn or {}).get("cli_files") or []:
            with contextlib.suppress(Exception):
                if await asyncio.to_thread(os.path.isfile, path):
                    await asyncio.to_thread(os.remove, path)
        workspace = (turn or {}).get("workspace")
        if workspace and os.path.basename(workspace).startswith("gnx_orch_"):
            await asyncio.to_thread(shutil.rmtree, workspace, True)

    @staticmethod
    def _orch_file_readers() -> set:
        return {p for p in gnx_provider_routing.CLI_PROVIDERS if p not in PRIVACY_CLI_PROVIDERS}

    def _get_orchestrator_runner(self):
        if not gnx_orchestrator:
            raise RuntimeError("Модуль gnx.providers.orchestrator недоступен")
        runner = getattr(self, "_orch_runner", None)
        if runner is None:
            runner = gnx_orchestrator.OrchestratorRunner(
                invoke_fn=self._orchestrator_invoke_provider,
                cli_providers=set(gnx_provider_routing.CLI_PROVIDERS),
            )
            self._orch_runner = runner
        with contextlib.suppress(Exception):
            runner.single_cli_slot_fn = self._memory_light
        with contextlib.suppress(Exception):
            runner.cli_timeout_s = float(self.config.get("request_timeout") or 0)
        return runner

    def _orch_build_trace_pages(self, result) -> list:
        modes = gnx_orchestrator.ORCHESTRATOR_MODES if gnx_orchestrator else {}
        mode_meta = modes.get(result.mode, {})
        ic_brain = self._ui_icon("brain", "🎭")
        ic_master = self._ui_icon("diamond", "👑")
        ic_ok = self._ui_icon("ok", "✅")
        ic_wait = self._ui_icon("wait", "⏱")
        ic_err = self._ui_icon("err", "❌")
        header = (
            f"{ic_brain} <b>Ход оркестрации: {mode_meta.get('emoji', '')} {utils.escape_html(mode_meta.get('label', result.mode))}</b>\n"
            f"{ic_master} Главная модель: <code>{utils.escape_html(result.master_provider)}/{utils.escape_html(result.master_model)}</code> "
            f"(<code>{result.master_elapsed_s:.1f}s</code> · всего <code>{result.elapsed_s:.1f}s</code>)\n"
        )
        items = list(result.contributions or [])
        if not items:
            return [self._apply_ui_theme_text(header + "\n<i>Воркеры не вызывались (прямой ответ Главной модели).</i>")]
        pages = []
        chunk_size = self._ORCH_TRACE_PER_PAGE
        for start in range(0, len(items), chunk_size):
            slice_items = items[start : start + chunk_size]
            lines = [header, f"<b>Вклады моделей ({start + 1}-{start + len(slice_items)} из {len(items)}):</b>", ""]
            for idx, item in enumerate(slice_items, start=start + 1):
                badge = ic_ok if item.status == "ok" else (ic_wait if item.status == "timeout" else ic_err)
                round_note = f" · R{item.round_num}" if result.mode == "delegate" else ""
                lines.append(
                    f"{badge} <b>[{idx}] {utils.escape_html(item.role_label)}</b> "
                    f"(<code>{utils.escape_html(item.provider)}/{utils.escape_html(item.model)}</code>{round_note}, <code>{item.elapsed_s:.1f}s</code>)"
                )
                body = item.text if item.status == "ok" else f"{item.status}: {item.error}"
                body_trim = (body or "").strip()
                cut = len(body_trim) > 1300
                if cut:
                    body_trim = body_trim[:1300]
                body_html = self._orch_contrib_html(body_trim) if item.status == "ok" else utils.escape_html(body_trim)
                if cut:
                    body_html += f"\n<i>...[обрезано - полностью по кнопке «📖 #{idx} целиком»]</i>"
                lines.append(f"<blockquote expandable=\"true\">{body_html}</blockquote>")
            pages.append(self._apply_ui_theme_text("\n".join(lines)))
        return pages

    def _orch_contrib_html(self, text: str) -> str:
        html_text = self._markdown_to_html(text)
        html_text = (
            gnx_renderer.flatten_blockquotes(html_text)
            if gnx_renderer
            else re.sub(r"(?i)</?blockquote[^>]*>", "", html_text)
        )
        html_text = re.sub(r"(?i)<pre[^>]*>\s*(?:<code[^>]*>)?", "<code>", html_text)
        html_text = re.sub(r"(?i)(?:</code>\s*)?</pre>", "</code>", html_text)
        if gnx_renderer:
            html_text = gnx_renderer.telegram_safe_html(html_text)
        return self._normalize_tg_emoji(html_text)

    def _orch_store_trace(self, result) -> str:
        cache = getattr(self, "_orch_trace_cache", None)
        if cache is None:
            cache = {}
            self._orch_trace_cache = cache
        uid = uuid.uuid4().hex[:10]
        cache[uid] = {
            "pages": self._orch_build_trace_pages(result),
            "final_html": "",
            "markup": None,
            "contribs": [
                {
                    "title": f"[{idx}] {c.role_label} ({c.provider}/{c.model}, {c.elapsed_s:.1f}s)",
                    "ok": c.status == "ok",
                    "text": c.text if c.status == "ok" else f"{c.status}: {c.error}",
                }
                for idx, c in enumerate(result.contributions or [], start=1)
            ],
        }
        while len(cache) > 40:
            oldest_key = next(iter(cache))
            cache.pop(oldest_key, None)
        return uid

    async def _orch_show_trace_page(self, call: InlineCall, uid: str, page: int = 0):
        cache = getattr(self, "_orch_trace_cache", {}) or {}
        entry = cache.get(uid)
        if not entry or not entry.get("pages"):
            return await call.answer("Трассировка оркестрации устарела.", show_alert=True)
        pages = entry["pages"]
        idx = max(0, min(len(pages) - 1, int(page)))
        nav_row = []
        if idx > 0:
            nav_row.append({"text": "◀️", "data": f"gemini:orch:{uid}:{idx - 1}"})
        if len(pages) > 1:
            nav_row.append({"text": f"{idx + 1}/{len(pages)}", "data": "gemini:noop"})
        if idx < len(pages) - 1:
            nav_row.append({"text": "▶️", "data": f"gemini:orch:{uid}:{idx + 1}"})
        btns = []
        n_items = len(entry.get("contribs") or [])
        first = idx * self._ORCH_TRACE_PER_PAGE + 1
        full_row = [
            {"text": f"📖 #{n} целиком", "data": f"gemini:orchw:{uid}:{n}:0"}
            for n in range(first, min(first + self._ORCH_TRACE_PER_PAGE, n_items + 1))
        ]
        if full_row:
            btns.append(full_row)
        if nav_row:
            btns.append(nav_row)
        btns.append([{"text": "⬅️ Назад к итогу", "data": f"gemini:orch_back:{uid}"}])
        await self._panel_edit(call, pages[idx], btns)

    def _orch_full_html(self, text: str) -> str:
        html_text = self._markdown_to_html(text)
        if gnx_renderer:
            html_text = gnx_renderer.flatten_blockquotes(html_text)
            html_text = gnx_renderer.telegram_safe_html(html_text)
        else:
            html_text = re.sub(r"(?i)</?blockquote[^>]*>", "", html_text)
        return self._normalize_tg_emoji(html_text)

    async def _orch_show_worker_full(self, call: InlineCall, uid: str, num: int, page: int = 0):
        entry = (getattr(self, "_orch_trace_cache", {}) or {}).get(uid)
        contribs = (entry or {}).get("contribs") or []
        if not 1 <= num <= len(contribs):
            return await call.answer("Ответы моделей устарели.", show_alert=True)
        item = contribs[num - 1]
        body = str(item.get("text") or "").strip() or "-"
        chunks = self._paginate_text(body, limit=3300) or [body]
        idx = max(0, min(len(chunks) - 1, int(page)))
        page_note = f" · лист {idx + 1}/{len(chunks)}" if len(chunks) > 1 else ""
        chunk_html = self._orch_full_html(chunks[idx]) if item.get("ok") else utils.escape_html(chunks[idx])
        text = self._apply_ui_theme_text(
            f"{self._ui_icon('brain', '🎭')} <b>{utils.escape_html(item.get('title') or '')}</b>{page_note}\n\n"
        ) + chunk_html
        text = self._clamp_rendered_html(text, max_chars=4000)
        nav_row = []
        if idx > 0:
            nav_row.append({"text": "◀️", "data": f"gemini:orchw:{uid}:{num}:{idx - 1}"})
        if len(chunks) > 1:
            nav_row.append({"text": f"{idx + 1}/{len(chunks)}", "data": "gemini:noop"})
        if idx < len(chunks) - 1:
            nav_row.append({"text": "▶️", "data": f"gemini:orchw:{uid}:{num}:{idx + 1}"})
        btns = [nav_row] if nav_row else []
        back_page = (num - 1) // self._ORCH_TRACE_PER_PAGE
        btns.append([{"text": "⬅️ К ответам моделей", "data": f"gemini:orch:{uid}:{back_page}"}])
        await self._panel_edit(call, text, btns)

    async def _orch_restore_final(self, call: InlineCall, uid: str):
        cache = getattr(self, "_orch_trace_cache", {}) or {}
        entry = cache.get(uid)
        pager_uid = (entry or {}).get("pager_uid")
        if pager_uid and pager_uid in (getattr(self, "pager_cache", None) or {}):
            return await self._render_page(pager_uid, 0, call)
        if not entry or not entry.get("final_html"):
            return await call.answer("Исходный ответ уже не в кэше.", show_alert=True)
        if entry.get("final_rich") and self._rich_enabled() and await self._send_rich_final(call, entry["final_rich"]):
            self._rich_register_unit_buttons(call, entry.get("markup"))
            return
        await call.edit(entry["final_html"], reply_markup=entry.get("markup"))

    async def _handle_orchestrator_request(
        self,
        *,
        message,
        parts: list,
        regeneration: bool,
        call: InlineCall,
        status_msg,
        chat_id,
        base_message_id,
        msg_obj,
        impersonation_mode: bool,
        display_prompt: str,
        attempt: int,
        is_retry: bool,
        ephemeral: bool,
        force_full_memory: bool,
        memory_slice,
        window_cap: int = None,
    ):
        is_global = bool(self.config["global_memory"]) and not impersonation_mode
        history_key = "global_context" if is_global else str(chat_id)
        if regeneration or is_retry:
            current_turn_parts, request_text_for_display = self.last_requests.get(
                f"{chat_id}:{base_message_id}", (parts, "[регенерация]")
            )
            if parts and parts != current_turn_parts:
                current_turn_parts = parts
                self.last_requests[f"{chat_id}:{base_message_id}"] = (current_turn_parts, request_text_for_display)
        else:
            current_turn_parts = parts
            request_text_for_display = self._extract_request_text_for_display(parts, display_prompt) or "[медиа-запрос]"
            self._remember_request(chat_id, base_message_id, current_turn_parts, request_text_for_display, ephemeral)
        if chat_id is not None and base_message_id is not None:
            orch_keys = getattr(self, "_orch_request_keys", None)
            if orch_keys is None:
                orch_keys = set()
                self._orch_request_keys = orch_keys
            orch_keys.add(f"{chat_id}:{base_message_id}")
            if len(orch_keys) > 200:
                orch_keys.clear()

        memory_on = self._is_memory_enabled(str(chat_id))
        hist_len_pairs, notes_cnt = self._memory_counts(history_key, chat_id)
        mem_indicator = self._format_memory_indicator(
            hist_len_pairs,
            is_global=is_global,
            full_mem=force_full_memory,
            memory_slice=memory_slice,
            notes_count=notes_cnt,
            manual_win=window_cap,
        )
        cfg = self._get_orchestrator_config()
        model_label = self._orchestrator_effective_model_label()
        t_start = time.time()
        orch_trace = []
        turn = None
        live_state = {
            "ts": 0.0, "text": "", "task": None, "trace": [], "busy": False, "pending": False,
            "last_body": "", "stopped": False, "t_start": t_start, "mem_indicator": mem_indicator,
        }
        live_cb = stream_cb = None
        self._attach_live_state(chat_id, live_state)
        if not impersonation_mode and (status_msg or call):
            live_kw = dict(
                provider="orchestrator", model=model_label, request_text=request_text_for_display,
                mem_indicator=mem_indicator, attempt=attempt,
            )
            live_cb = self._make_live_trace_debouncer(status_msg, call, t_start=t_start, shared_state=live_state, **live_kw)
            stream_cb = self._make_stream_debouncer(status_msg, call, shared_state=live_state, **live_kw)

        async def _render_live(force: bool = True):
            runner_fn = live_state.get("_runner")
            if runner_fn:
                with contextlib.suppress(Exception):
                    await runner_fn(force=force)

        async def _progress_cb(stage_text: str):
            if impersonation_mode:
                return
            live_state["text"] = f"<i>{utils.escape_html(stage_text)}</i>"
            live_state["last_elapsed"] = round(time.time() - t_start, 1)
            await _render_live()

        async def _on_trace():
            if live_cb:
                await live_cb(self._orch_trace_view(turn))

        is_delegate = str(cfg.get("mode") or "") == "delegate"

        async def _master_chunk(partial_text, _elapsed=0.0):
            if not stream_cb:
                return
            head = str(partial_text or "").lstrip()
            if is_delegate and (head.startswith("{") or (head.startswith("```") and ("delegate" in head[:160] or len(head) < 40))):
                return
            await stream_cb(partial_text, round(time.time() - t_start, 1))

        try:
            sys_instruct = self.config["system_instruction"] or None
            if impersonation_mode:
                my_name = get_display_name(self.me)
                chat_history_text = await self._get_recent_chat_text(chat_id)
                sys_instruct = self._with_secrets_directive(self.config["impersonation_prompt"].format(
                    my_name=my_name, chat_history=chat_history_text
                ))
            else:
                sys_instruct = self._enrich_system_instruction(sys_instruct, history_key, memory=memory_on)
                theme_ctx = await self._retrieve_theme_context(history_key, request_text_for_display, memory=memory_on)
                if theme_ctx:
                    sys_instruct = (sys_instruct + f"\n\n{theme_ctx}") if sys_instruct else theme_ctx

            raw_hist = self._request_history(history_key, chat_id, gauto=impersonation_mode)
            if regeneration:
                raw_hist = self._history_before_question(raw_hist, base_message_id, chat_id)
            if memory_slice:
                raw_hist, memory_slice = self._slice_history_by_range(raw_hist, memory_slice[0], memory_slice[1])
                force_full_memory = True
                mem_indicator = self._format_memory_indicator(
                    hist_len_pairs,
                    is_global=is_global,
                    full_mem=force_full_memory,
                    memory_slice=memory_slice,
                    notes_count=notes_cnt,
                )
            if window_cap:
                raw_hist = self._slice_history_by_turns(raw_hist, window_cap)

            live_state["mem_indicator"] = mem_indicator
            runner = self._get_orchestrator_runner()
            turn = await self._orch_prepare_turn(current_turn_parts, request_text_for_display, chat_id)
            turn["on_trace"] = _on_trace
            turn["on_master_chunk"] = _master_chunk if not impersonation_mode else None
            usage = []
            turn_token = _ORCH_TURN.set(turn)
            usage_token = _USAGE_SINK.set(usage)
            try:
                orch_res = await runner.run(
                    prompt=request_text_for_display,
                    config=cfg,
                    system_prompt=sys_instruct,
                    history=raw_hist,
                    on_progress=_progress_cb,
                    history_text=self._format_history_for_cli(raw_hist, force_full_memory=force_full_memory),
                    results_dir=turn.get("workspace") or "",
                    file_readers=self._orch_file_readers(),
                )
            finally:
                _USAGE_SINK.reset(usage_token)
                _ORCH_TURN.reset(turn_token)
                await self._stop_live_callbacks(live_cb, stream_cb)
                orch_trace = self._orch_trace_view(turn)
                await self._orch_release_turn(turn)
            tokens_in = sum(int(u.get("input_tokens") or 0) for u in usage)
            tokens_out = sum(int(u.get("output_tokens") or 0) for u in usage)

            result_text = gnx_provider_routing.clean_model_response_text(
                self._sanitize_raw_action_leak(orch_res.final_text or "")
            )
            elapsed = round(time.time() - t_start, 1)
            if not impersonation_mode:
                self._record_session_stats_turn(elapsed, tokens_in, tokens_out)
            result_text, _ = self._extract_and_apply_ai_notes(
                history_key, result_text, apply=self._is_memory_enabled(str(chat_id)) and not ephemeral)
            if self._is_memory_enabled(str(chat_id)) and not ephemeral:
                self._update_history(
                    history_key,
                    current_turn_parts,
                    result_text,
                    regeneration,
                    msg_obj,
                    gauto=impersonation_mode,
                    message_id=base_message_id,
                    source_chat=chat_id,
                )
            if impersonation_mode:
                return result_text

            hist_len = self._memory_counts(history_key, chat_id)[0]
            mem_indicator = self._format_memory_indicator(
                hist_len,
                is_global=is_global,
                full_mem=force_full_memory,
                memory_slice=memory_slice,
                notes_count=self._memory_counts(history_key, chat_id)[1],
                manual_win=window_cap,
            )
            orch_uid = self._orch_store_trace(orch_res)
            _sess_map = getattr(self, "_request_sessions", None) or {}
            _sess_key = self._match_session_key(chat_id) if (chat_id and hasattr(self, "_match_session_key")) else chat_id
            _active_sess = _sess_map.get(_sess_key) if _sess_key else None
            _rich_atts = _active_sess.get("rich_attachments") if isinstance(_active_sess, dict) else None
            await self._dispatch_final_response(
                chat_id=chat_id,
                base_message_id=base_message_id,
                status_msg=status_msg,
                call=call,
                provider="orchestrator",
                target_model=model_label,
                request_text_for_display=request_text_for_display,
                result_text=result_text,
                mem_indicator=mem_indicator,
                _elapsed=elapsed,
                _tokens_in=tokens_in,
                _tokens_out=tokens_out,
                attempt=attempt,
                tool_trace=list(orch_trace),
                pin_tool_log=True,
                orch_trace_uid=orch_uid,
                orch_contrib_count=len(orch_res.contributions),
                private=ephemeral or not self._is_memory_enabled(str(chat_id)),
                window_used=window_cap,
                rich_attachments=_rich_atts,
            )
            return ""
        except Exception as e:
            await self._reply_with_generation_error(
                e,
                chat_id=chat_id,
                base_message_id=base_message_id,
                attempt=attempt,
                regeneration=regeneration,
                impersonation_mode=impersonation_mode,
                call=call,
                status_msg=status_msg,
                log_prefix="Orchestrator error",
            )
            return None if impersonation_mode else ""
