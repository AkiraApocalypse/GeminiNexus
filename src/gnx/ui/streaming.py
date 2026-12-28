"""Ответ по мере генерации."""

import re
import html
import json
import time
import asyncio
import contextlib
from ..base import _scrub_secrets

_BRIDGE_JSON_KEY_RE = re.compile(r'\{\s*"(?:action|telegram_action)"\s*:')
_ACTIVE_STEP_STATUSES = frozenset({"running", "executing", "thinking", "pending", "in_progress"})


class UiStreamingMixin:
    @staticmethod
    def _estimate_live_tokens(text: str) -> int:
        raw = str(text or "")
        return max(1, int(len(raw.encode("utf-8")) / 3.5)) if raw else 0

    @classmethod
    def _estimate_history_context_tokens(cls, history, sys_instruct: str = "") -> int:
        total = cls._estimate_live_tokens(sys_instruct) if sys_instruct else 0
        if not history:
            return total
        for item in history:
            if isinstance(item, str):
                total += cls._estimate_live_tokens(item)
                continue
            if not isinstance(item, dict):
                continue
            content = item.get("content")
            if isinstance(content, str):
                total += cls._estimate_live_tokens(content)
            elif isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        total += cls._estimate_live_tokens(part["text"])
                    elif isinstance(part, str):
                        total += cls._estimate_live_tokens(part)
            parts = item.get("parts")
            if isinstance(parts, list):
                for part in parts:
                    if isinstance(part, dict) and isinstance(part.get("text"), str):
                        total += cls._estimate_live_tokens(part["text"])
                    elif isinstance(part, str):
                        total += cls._estimate_live_tokens(part)
                    elif hasattr(part, "text") and isinstance(getattr(part, "text", None), str):
                        total += cls._estimate_live_tokens(part.text)
        return total

    def _remember_chat_context_tokens(self, chat_key: str, provider: str, total_ctx: int) -> None:
        val = int(total_ctx or 0)
        if val <= 0 or not chat_key:
            return
        cache = self.__dict__.setdefault("_last_chat_context_tokens", {})
        key = (str(chat_key), str(self._normalize_provider_name(provider) if hasattr(self, "_normalize_provider_name") else provider or ""))
        if key in cache:
            cache.pop(key, None)
        cache[key] = val
        while len(cache) > 256:
            oldest = next(iter(cache))
            cache.pop(oldest, None)

    def _get_chat_context_tokens(self, chat_key: str, provider: str) -> int:
        if not chat_key:
            return 0
        cache = getattr(self, "_last_chat_context_tokens", None) or {}
        norm_p = str(self._normalize_provider_name(provider) if hasattr(self, "_normalize_provider_name") else provider or "")
        return int(cache.get((str(chat_key), norm_p), 0) or 0)

    def _seed_live_context_metrics(
        self,
        shared_state: dict,
        *,
        chat_key: str,
        provider: str,
        model_hist,
        sys_instruct: str,
        prompt_text: str,
        persistent_session: bool = False,
    ) -> None:
        if not isinstance(shared_state, dict):
            return
        fresh_in = self._estimate_live_tokens(prompt_text)
        hist_est = self._estimate_history_context_tokens(model_hist, sys_instruct)
        if persistent_session:
            prior_ctx = max(self._get_chat_context_tokens(chat_key, provider), hist_est)
        else:
            prior_ctx = hist_est
        est_in = prior_ctx + fresh_in
        if est_in > 0:
            shared_state["est_input_tokens"] = est_in
            shared_state["est_usage_meta"] = {
                "context_tokens": est_in,
                "prior_context_tokens": prior_ctx,
                "fresh_input_tokens": fresh_in,
                "estimated": True,
            }

    def _clean_stream_chunk(self, text: str) -> str:
        raw = str(text or "")
        if not raw:
            return ""
        cleaned = self._strip_bridge_json_from_text(raw)
        if "```" in cleaned and cleaned.count("```") % 2 == 1:
            idx = cleaned.rfind("```")
            rest = cleaned[idx + 3:].strip()
            rest_low = rest.lower()
            if (
                not rest
                or rest.startswith("{")
                or "action" in rest
                or "json".startswith(rest_low)
                or rest_low.startswith("json")
            ):
                cleaned = cleaned[:idx]
        if cleaned.strip() in {"`", "``"}:
            return ""
        decoder = json.JSONDecoder()
        pos = 0
        while True:
            match = _BRIDGE_JSON_KEY_RE.search(cleaned, pos)
            if not match:
                break
            try:
                obj, end = decoder.raw_decode(cleaned, match.start())
            except (json.JSONDecodeError, ValueError):
                cleaned = cleaned[:match.start()]
                break
            if isinstance(obj, dict) and (obj.get("action") or obj.get("telegram_action")):
                cleaned = cleaned[:match.start()] + cleaned[end:]
                pos = match.start()
            else:
                pos = match.end()
        last_brace = cleaned.rfind("{")
        if last_brace != -1:
            after_norm = re.sub(r"\s+", "", cleaned[last_brace + 1:])
            if not after_norm or any(k.startswith(after_norm) for k in ('"action":', '"telegram_action":')):
                cleaned = cleaned[:last_brace]
        return cleaned.strip()

    async def _resolve_status_msg(self, status_msg=None, status_task=None, chat_id=None):
        if status_msg is not None:
            return status_msg
        if status_task is None:
            return None
        try:
            resolved = await status_task
        except asyncio.CancelledError:
            return None
        except Exception:
            return None
        if chat_id and chat_id in getattr(self, "_request_sessions", {}):
            self._request_sessions[chat_id]["status_msg"] = resolved
        return resolved

    def _get_or_create_live_runner(
        self,
        target,
        status_msg,
        call,
        state: dict,
        *,
        provider: str = "google",
        model: str = "model",
        request_text: str = "",
        mem_indicator: str = "",
        attempt: int = 1,
        search_icon: str = "",
        interval: float = 1.2,
    ):
        if "_runner" in state:
            return state["_runner"]
        if status_msg is not None and state.get("status_msg") is None:
            state["status_msg"] = status_msg
        if call is not None and state.get("_call") is None:
            state["_call"] = call

        async def _do_render(force: bool = False):
            nonlocal status_msg, target
            if state.get("stopped"):
                return
            if status_msg is None and state.get("status_msg") is not None:
                status_msg = state["status_msg"]
                target = status_msg or call
            if status_msg is None and state.get("status_task") is not None:
                st_task = state["status_task"]
                if not st_task.done():
                    state["pending"] = True
                    if not state.get("_wait_task") or state["_wait_task"].done():
                        async def _render_when_ready():
                            resolved = await self._resolve_status_msg(
                                status_task=st_task, chat_id=state.get("chat_id")
                            )
                            state["status_msg"] = resolved
                            if not (resolved or call) and (state.get("ask") or state.get("confirm")):
                                state["rich_failed"] = True
                            if not state.get("stopped") and state.get("pending") and (resolved or call):
                                await _do_render(force=True)
                        state["_wait_task"] = asyncio.create_task(_render_when_ready())
                    return
                status_msg = await self._resolve_status_msg(
                    status_task=st_task, chat_id=state.get("chat_id")
                )
                state["status_msg"] = status_msg
                target = status_msg or call
            use_bot_draft = bool(state.get("bot_pm_draft") and not state.get("draft_failed"))
            if not target and not use_bot_draft:
                if state.get("ask") or state.get("confirm"):
                    state["rich_failed"] = True
                return
            now = time.time()
            diff = now - state.get("ts", 0.0)

            if not force and state.get("ts", 0.0) > 0.0 and diff < interval:
                state["pending"] = True
                if not state.get("task") or state["task"].done():
                    async def _delayed_render():
                        await asyncio.sleep(max(0.1, interval - (time.time() - state.get("ts", 0.0))))
                        if not state.get("stopped") and state.get("pending"):
                            await _do_render(force=True)
                    state["task"] = asyncio.create_task(_delayed_render())
                return

            if state.get("busy"):
                state["pending"] = True
                return

            state["busy"] = True
            state["pending"] = False
            try:
                state["ts"] = time.time()
                cur_text = _scrub_secrets(str(state.get("text") or "").strip())
                cur_trace = state.get("trace") or []
                cur_thinking = state.get("thinking_steps") or []
                real_in = int(state.get("input_tokens") or 0)
                if real_in > 0:
                    live_in = real_in
                    cur_usage_meta = state.get("usage_meta") if isinstance(state.get("usage_meta"), dict) else None
                else:
                    live_in = int(state.get("est_input_tokens") or 0)
                    cur_usage_meta = (
                        state.get("est_usage_meta")
                        if isinstance(state.get("est_usage_meta"), dict)
                        else (state.get("usage_meta") if isinstance(state.get("usage_meta"), dict) else None)
                    )
                res_text = cur_text if cur_text else ("<i>агент выполняет действия...</i>" if cur_trace else "<i>думаю...</i>")
                calc_elapsed = round(state.get("last_elapsed") or (state["ts"] - (state.get("t_start") or state["ts"])), 1)
                cur_mem = state.get("mem_indicator", mem_indicator)
                live_out = int(state.get("output_tokens") or 0) or (self._estimate_live_tokens(cur_text) if cur_text else 0)
                if use_bot_draft and state.get("draft_id") and self._rich_enabled():
                    rich_live = self._compose_rich_markdown(
                        provider=provider, model=model, request_text=request_text, result_text=cur_text,
                        mem_indicator=cur_mem, elapsed=calc_elapsed, input_tokens=live_in, output_tokens=live_out,
                        attempt=attempt, search_icon=search_icon or "", tool_trace=cur_trace, live=True,
                        ask=state.get("ask"), confirm=state.get("confirm"), attachments=state.get("rich_attachments"),
                        omit_empty_placeholder=True, usage_meta=cur_usage_meta, thinking_steps=cur_thinking,
                    )
                    if rich_live:
                        active_step = next(
                            (
                                str(x.get("action") or "").strip()
                                for x in reversed(cur_trace)
                                if isinstance(x, dict) and str(x.get("status") or "").lower() in _ACTIVE_STEP_STATUSES
                            ),
                            "",
                        )
                        thinking_note = ""
                        if active_step:
                            safe_step = html.escape(_scrub_secrets(active_step), quote=False)
                            thinking_note = f"<tg-thinking>выполняю: {safe_step}…</tg-thinking>"
                        elif cur_thinking and not cur_text and self.config.get("thinking_preview", True):
                            last_th = cur_thinking[-1]
                            if isinstance(last_th, dict):
                                th_prev = html.escape(_scrub_secrets(" ".join(str(last_th.get("text") or "").split()))[:90], quote=False)
                                th_title = html.escape(_scrub_secrets(str(last_th.get("title") or "анализ"))[:30], quote=False)
                                thinking_note = f"<tg-thinking>Шаг {last_th.get('step', len(cur_thinking))} · {th_title}: {th_prev}…</tg-thinking>"
                        elif not cur_text:
                            thinking_note = "<tg-thinking>формирую ответ…</tg-thinking>" if cur_trace else "<tg-thinking>выполняю запрос…</tg-thinking>"
                        draft_md = rich_live
                        if thinking_note:
                            head_body = rich_live.split("\n\n", 1)
                            if len(head_body) == 2:
                                draft_md = f"{head_body[0]}\n\n{thinking_note}\n\n{head_body[1]}"
                            else:
                                draft_md = f"{rich_live.rstrip()}\n\n{thinking_note}\n"
                        if state.get("stopped") or draft_md == state.get("last_body"):
                            return
                        if await self._send_rich_draft(self.tg_id, draft_md, int(state["draft_id"]), can_stop=True, keep_on_stop=True):
                            state["last_body"] = draft_md
                            return
                        state["draft_failed"] = True
                        if not target:
                            return
                if not target:
                    return
                if self._rich_enabled() and not state.get("rich_failed"):
                    rich_live = self._compose_rich_markdown(
                        provider=provider, model=model, request_text=request_text, result_text=cur_text,
                        mem_indicator=cur_mem, elapsed=calc_elapsed, input_tokens=live_in, output_tokens=live_out,
                        attempt=attempt, search_icon=search_icon or "", tool_trace=cur_trace, live=True,
                        ask=state.get("ask"), confirm=state.get("confirm"), attachments=state.get("rich_attachments"),
                        usage_meta=cur_usage_meta, thinking_steps=cur_thinking,
                    )
                    if rich_live:
                        if state.get("stopped") or rich_live == state.get("last_body"):
                            return
                        if isinstance(state.get("ask"), dict) and state["ask"].get("rows"):
                            self._rich_register_unit_buttons(target, state["ask"]["rows"])
                        if await self._send_rich_final(target, rich_live):
                            state["last_body"] = rich_live
                            return
                        state["rich_failed"] = True
                    elif state.get("ask") or state.get("confirm"):
                        state["rich_failed"] = True
                live_body = self._compose_response_html(
                    provider=provider,
                    model=model,
                    request_text=request_text,
                    result_text=res_text,
                    mem_indicator=cur_mem,
                    elapsed=calc_elapsed,
                    input_tokens=live_in,
                    output_tokens=live_out,
                    attempt=attempt,
                    search_icon=(search_icon or "") + " ⌛",
                    tool_trace=cur_trace,
                    live=bool(cur_trace),
                    streaming=True,
                    usage_meta=cur_usage_meta,
                    thinking_steps=cur_thinking,
                )
                if self._rendered_len(live_body) > 3900:
                    overflow = self._rendered_len(live_body) - 3750
                    safe_len = max(200, len(res_text) - overflow)
                    capped_text = res_text[:safe_len].rstrip() + "\n\n<i>⏳ [генерация продолжается... ответ будет разбит на листы]</i>"
                    live_body = self._compose_response_html(
                        provider=provider,
                        model=model,
                        request_text=request_text,
                        result_text=capped_text,
                        mem_indicator=cur_mem,
                        elapsed=calc_elapsed,
                        input_tokens=live_in,
                        output_tokens=live_out,
                        attempt=attempt,
                        search_icon=(search_icon or "") + " ⌛",
                        tool_trace=cur_trace,
                        live=bool(cur_trace),
                        streaming=True,
                        usage_meta=cur_usage_meta,
                        thinking_steps=cur_thinking,
                    )
                if state.get("stopped") or live_body == state.get("last_body"):
                    return
                state["last_body"] = live_body
                try:
                    body_to_send = live_body
                    res = None
                    if call and not status_msg:
                        res = await call.edit(body_to_send)
                    elif hasattr(status_msg, "edit"):
                        res = await status_msg.edit(body_to_send)
                    else:
                        res = await self._ui_answer(status_msg, body_to_send)
                    if res is False:
                        real_chat = None
                        real_msg_id = None
                        if status_msg and hasattr(status_msg, "unit_id") and hasattr(self, "inline") and hasattr(self.inline, "_units"):
                            unit = self.inline._units.get(status_msg.unit_id) or {}
                            real_chat = unit.get("chat")
                            real_msg_id = unit.get("message_id")
                        elif status_msg and hasattr(status_msg, "chat_id") and hasattr(status_msg, "id"):
                            real_chat = status_msg.chat_id
                            real_msg_id = status_msg.id
                        if real_chat and real_msg_id:
                            with contextlib.suppress(Exception):
                                await self.client.edit_message(real_chat, real_msg_id, body_to_send, parse_mode="html")
                                res = True
                except Exception as edit_err:
                    fw_sec = getattr(edit_err, "seconds", None)
                    if fw_sec or "FloodWait" in type(edit_err).__name__:
                        state["ts"] = time.time() + float(fw_sec or 3.0)
            finally:
                state["busy"] = False
                if not state.get("stopped") and state.get("pending"):
                    cur_task = asyncio.current_task()
                    if not state.get("task") or state["task"].done() or state["task"] is cur_task:
                        async def _catchup():
                            await asyncio.sleep(max(0.1, interval - (time.time() - state.get("ts", 0.0))))
                            if not state.get("stopped") and state.get("pending"):
                                await _do_render(force=True)
                        state["task"] = asyncio.create_task(_catchup())

        state["_runner"] = _do_render
        return _do_render

    def _make_stream_debouncer(
        self,
        status_msg,
        call=None,
        *,
        interval: float = 0.6,
        provider: str = "google",
        model: str = "model",
        request_text: str = "",
        mem_indicator: str = "",
        attempt: int = 1,
        search_icon: str = "",
        tool_trace = None,
        shared_state: dict = None,
    ):
        target = status_msg or call
        state = shared_state if shared_state is not None else {"ts": 0.0, "text": "", "task": None, "trace": list(tool_trace or []), "busy": False, "pending": False, "last_body": "", "stopped": False}
        runner = self._get_or_create_live_runner(
            target, status_msg, call, state,
            provider=provider, model=model, request_text=request_text,
            mem_indicator=mem_indicator, attempt=attempt, search_icon=search_icon, interval=interval,
        )

        async def on_chunk(partial_text: str, elapsed: float, *, input_tokens: int = 0, output_tokens: int = 0):
            nonlocal state
            if not (target or state.get("status_msg") or state.get("status_task") or (state.get("bot_pm_draft") and not state.get("draft_failed"))) or state.get("stopped"):
                return
            if input_tokens > 0:
                state["input_tokens"] = max(int(state.get("input_tokens") or 0), int(input_tokens))
            if output_tokens > 0:
                state["output_tokens"] = max(int(state.get("output_tokens") or 0), int(output_tokens))
            if not state.get("t_start"):
                state["t_start"] = time.time() - max(0.0, elapsed)
            if not str(partial_text or "").strip():
                return
            clean = self._clean_stream_chunk(partial_text)
            if not clean:
                if state.get("text"):
                    state["text"] = ""
                    state["had_text"] = False
                return
            state["text"] = clean
            state["last_elapsed"] = elapsed
            force_first = False
            if not state.get("had_text") and len(clean) >= 8:
                state["had_text"] = True
                force_first = True
            await runner(force=force_first)

        async def stop():
            if state.get("stopped"):
                return
            state["stopped"] = True
            for tkey in ("task", "_wait_task"):
                t_obj = state.get(tkey)
                if t_obj and not t_obj.done():
                    t_obj.cancel()
            for _ in range(20):
                if not state.get("busy"):
                    break
                await asyncio.sleep(0.05)
            last_ts = state.get("ts", 0.0)
            if last_ts > 0.0:
                elapsed_since_last_edit = time.time() - last_ts
                if elapsed_since_last_edit < 0.35:
                    await asyncio.sleep(0.35 - elapsed_since_last_edit)

        async def flush():
            await stop()

        on_chunk.state = state
        on_chunk.flush = flush
        on_chunk.stop = stop
        return on_chunk

    def _make_live_trace_debouncer(
        self,
        status_msg,
        call=None,
        *,
        provider: str = "google",
        model: str = "model",
        request_text: str = "",
        mem_indicator: str = "",
        attempt: int = 1,
        t_start: float = 0.0,
        interval: float = 1.2,
        shared_state: dict = None,
    ):
        target = status_msg or call
        has_target = bool(target or (isinstance(shared_state, dict) and (shared_state.get("status_msg") or shared_state.get("status_task") or shared_state.get("bot_pm_draft"))))
        if not has_target or not self.config.get("show_agent_log", True):
            return None
        state = shared_state if shared_state is not None else {"ts": 0.0, "task": None, "trace": [], "busy": False, "pending": False, "text": "", "last_body": "", "stopped": False}
        if t_start and not state.get("t_start"):
            state["t_start"] = t_start
        runner = self._get_or_create_live_runner(
            target, status_msg, call, state,
            provider=provider, model=model, request_text=request_text,
            mem_indicator=mem_indicator, attempt=attempt, search_icon="", interval=interval,
        )

        async def on_step(current_trace):
            nonlocal state
            if not (target or state.get("status_msg") or state.get("status_task") or (state.get("bot_pm_draft") and not state.get("draft_failed"))) or state.get("stopped"):
                return
            state["trace"] = list(current_trace) if current_trace else []
            is_active = any(
                isinstance(x, dict) and str(x.get("status") or "").lower() in _ACTIVE_STEP_STATUSES
                for x in state["trace"]
            )
            if is_active:
                state["text"] = ""
                state["had_text"] = False
            await runner(force=is_active)

        async def stop():
            if state.get("stopped"):
                return
            state["stopped"] = True
            if state.get("task") and not state["task"].done():
                state["task"].cancel()
            for _ in range(20):
                if not state.get("busy"):
                    break
                await asyncio.sleep(0.05)
            last_ts = state.get("ts", 0.0)
            if last_ts > 0.0:
                elapsed_since_last_edit = time.time() - last_ts
                if elapsed_since_last_edit < 1.0:
                    await asyncio.sleep(1.0 - elapsed_since_last_edit)

        on_step.state = state
        on_step.stop = stop
        return on_step
