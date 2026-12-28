"""Путь запроса: от сообщения до ответа модели."""

import re
import os
import time
import asyncio
import aiohttp
import contextlib
from datetime import datetime
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl.utils import get_display_name
from gnx.bridge.catalog import _BRIDGE_REQUEST
from gnx.providers import http_clients as gnx_provider_http, routing as gnx_provider_routing
from ..base import (
    GEMINI_TIMEOUT,
    GOOGLE_AVAILABLE,
    Image,
    PRIVACY_CLI_PROVIDERS,
    VIDEO_LIGHT_OVER,
    _BRIDGE_PRIVATE,
    _CLI_UNTRUSTED,
    _REQUEST_EMOJI_IMAGES,
    _THINKING_SINK,
    _scrub_secrets,
    genai,
    logger,
    types,
)


class ProvidersRequestMixin:
    @staticmethod
    def _build_google_contents(model_hist: list, current_turn_parts: list, user_tz) -> list:
        contents = []
        for item in model_hist:
            content_text = item.get("content", "")
            if "date" in item and item["date"]:
                dt = datetime.fromtimestamp(item["date"], user_tz)
                content_text = f"[{dt.strftime('%d.%m.%Y %H:%M')}] {content_text}"
            contents.append(types.Content(role=item["role"], parts=[types.Part(text=content_text)]))
        contents.append(types.Content(role="user", parts=list(current_turn_parts)))
        return contents

    def _gauto_api_provider(self) -> str:
        if self.api_keys or self._get_provider_keys("google"):
            return "google"
        for prov in list(self.CORE_PROVIDER_ORDER) + list(self.EXTRA_PROVIDER_ORDER):
            if prov in {"google", "orchestrator"}:
                continue
            with contextlib.suppress(Exception):
                if self._get_provider_keys(prov):
                    return prov
        return ""

    def _impersonation_prompt(self, my_name, chat_history) -> str:
        values = {"my_name": str(my_name), "chat_history": str(chat_history)}
        return re.sub(r"\{(my_name|chat_history)\}", lambda m: values[m.group(1)], str(self.config["impersonation_prompt"]))

    async def _send_to_gemini_impl(self, message, parts: list, regeneration: bool=False, call: InlineCall=None, status_msg=None, status_task=None, chat_id_override: int=None, impersonation_mode: bool=False, use_url_context: bool=False, display_prompt: str=None, attempt: int = 1, is_retry: bool = False, ephemeral: bool = False, force_full_memory: bool = False, memory_slice: tuple = None, force_orchestrator: bool = False, window_cap: int = None):
        msg_obj = None
        if regeneration or is_retry:
            chat_id = chat_id_override; base_message_id = message
            try: msg_obj = await self.client.get_messages(chat_id, ids=base_message_id)
            except Exception: msg_obj = None
            if msg_obj:
                try:
                    fresh_parts, _ = await self._prepare_parts(msg_obj)
                    if fresh_parts:
                        parts = fresh_parts
                except Exception as exc:
                    logger.debug("Failed to re-prepare parts on regeneration: %s", exc)
        else:
            chat_id = chat_id_override or (utils.get_chat_id(message) if message else None)
            base_message_id = message.id if message else None
            msg_obj = message
            if not chat_id and message and getattr(message, "sender_id", None):
                chat_id = message.sender_id
        is_global = self.config["global_memory"] and not impersonation_mode
        history_key = "global_context" if is_global else str(chat_id)
        memory_on = self._is_memory_enabled(str(chat_id))
        hist_len_pairs, notes_cnt = self._memory_counts(history_key, chat_id)
        mem_indicator = self._format_memory_indicator(hist_len_pairs, is_global=is_global, full_mem=force_full_memory, memory_slice=memory_slice, notes_count=notes_cnt, manual_win=window_cap)
        search_icon = ""
        tool_trace = []
        _tokens_in = 0
        provider = self._normalize_provider_name()
        if impersonation_mode and (provider in self.CLI_PROVIDERS or provider == "orchestrator"):
            provider = self._gauto_api_provider()
            if not provider:
                logger.warning(
                    "gauto: active provider is a subscription/CLI agent and no API-key provider is configured - "
                    "not replying (add a Gemini/OpenAI/… API key to enable .gauto)."
                )
                return None
        req_key = f"{chat_id}:{base_message_id}"
        is_orch_regen = (regeneration or is_retry) and req_key in getattr(self, "_orch_request_keys", set())
        if not impersonation_mode and (force_orchestrator or is_orch_regen or provider == "orchestrator"):
            status_msg = await self._resolve_status_msg(status_msg, status_task, chat_id)
            return await self._handle_orchestrator_request(
                message=message,
                parts=parts,
                regeneration=regeneration,
                call=call,
                status_msg=status_msg,
                chat_id=chat_id,
                base_message_id=base_message_id,
                msg_obj=msg_obj,
                impersonation_mode=impersonation_mode,
                display_prompt=display_prompt,
                attempt=attempt,
                is_retry=is_retry,
                ephemeral=ephemeral,
                force_full_memory=force_full_memory,
                memory_slice=memory_slice,
                window_cap=window_cap,
            )
        target_model = self.config["model_name"]
        if provider in gnx_provider_routing.OPENAI_COMPAT_OR_CLI_PROVIDERS:
            return await self._answer_with_other_provider(
                _tokens_in=_tokens_in,
                attempt=attempt,
                base_message_id=base_message_id,
                call=call,
                chat_id=chat_id,
                display_prompt=display_prompt,
                ephemeral=ephemeral,
                force_full_memory=force_full_memory,
                hist_len_pairs=hist_len_pairs,
                history_key=history_key,
                impersonation_mode=impersonation_mode,
                is_global=is_global,
                is_retry=is_retry,
                mem_indicator=mem_indicator,
                memory_slice=memory_slice,
                msg_obj=msg_obj,
                notes_cnt=notes_cnt,
                parts=parts,
                provider=provider,
                regeneration=regeneration,
                search_icon=search_icon,
                status_msg=status_msg,
                status_task=status_task,
                target_model=target_model,
                tool_trace=tool_trace,
                window_cap=window_cap,
            )
        if not GOOGLE_AVAILABLE:
            status_msg = await self._resolve_status_msg(status_msg, status_task, chat_id)
            if not impersonation_mode:
                _early_sess = (getattr(self, "_request_sessions", None) or {}).get(
                    self._match_session_key(chat_id) if (chat_id and hasattr(self, "_match_session_key")) else chat_id
                )
                _early_text = self.strings["new_sdk_missing"]
                if status_msg:
                    await self._ui_answer(status_msg, _early_text)
                elif isinstance(_early_sess, dict) and _early_sess.get("bot_pm_draft") and hasattr(self, "_send_bot_pm_notice"):
                    await self._send_bot_pm_notice(
                        _early_text,
                        rich_markdown=self._rich_blocks_from_tg_html(_early_text) if hasattr(self, "_rich_blocks_from_tg_html") else None,
                    )
                elif msg_obj:
                    await self._ui_answer(msg_obj, _early_text)
            return None if impersonation_mode else ""
        api_keys_to_use = self._get_sorted_keys()
        if not api_keys_to_use:
            status_msg = await self._resolve_status_msg(status_msg, status_task, chat_id)
            if not impersonation_mode:
                _early_sess = (getattr(self, "_request_sessions", None) or {}).get(
                    self._match_session_key(chat_id) if (chat_id and hasattr(self, "_match_session_key")) else chat_id
                )
                _early_text = self.strings["no_api_key"]
                if status_msg:
                    await self._ui_answer(status_msg, _early_text)
                elif isinstance(_early_sess, dict) and _early_sess.get("bot_pm_draft") and hasattr(self, "_send_bot_pm_notice"):
                    await self._send_bot_pm_notice(
                        _early_text,
                        rich_markdown=self._rich_blocks_from_tg_html(_early_text) if hasattr(self, "_rich_blocks_from_tg_html") else None,
                    )
            return None if impersonation_mode else ""
        if regeneration:
            current_turn_parts, request_text_for_display = self.last_requests.get(f"{chat_id}:{base_message_id}", (parts, "[регенерация]"))
        else:
            current_turn_parts = parts
            request_text_for_display = self._extract_request_text_for_display(parts, display_prompt)
            self._remember_request(chat_id, base_message_id, current_turn_parts, request_text_for_display, ephemeral)
        target_model = self._resolve_effective_model("google", self.config.get("model_name"), current_turn_parts, request_text_for_display)
        result_text = ""
        last_error = None
        was_successful = False
        search_icon = ""
        max_retries = len(api_keys_to_use)
        if impersonation_mode:
            my_name = get_display_name(self.me)
            chat_history_text = await self._get_recent_chat_text(chat_id)
            sys_instruct = self._with_secrets_directive(
                self._impersonation_prompt(my_name, chat_history_text))
        else:
            sys_val = self.config["system_instruction"]
            base_sys = (sys_val.strip() if isinstance(sys_val, str) else "") or None
            sys_instruct = self._enrich_system_instruction(base_sys, history_key, memory=memory_on)
            theme_ctx = await self._retrieve_theme_context(history_key, request_text_for_display, memory=memory_on)
            if theme_ctx:
                sys_instruct = (sys_instruct + f"\n\n{theme_ctx}") if sys_instruct else theme_ctx
        raw_hist = self._request_history(history_key, chat_id, gauto=impersonation_mode)
        if regeneration: raw_hist = self._history_before_question(raw_hist, base_message_id, chat_id)
        if memory_slice:
            raw_hist, memory_slice = self._slice_history_by_range(raw_hist, memory_slice[0], memory_slice[1])
            force_full_memory = True
            mem_indicator = self._format_memory_indicator(
                hist_len_pairs, is_global=is_global, full_mem=force_full_memory, memory_slice=memory_slice, notes_count=self._memory_counts(history_key, chat_id)[1]
            )
        ladder = self._get_window_ladder(len(raw_hist) // 2, force_full_memory=force_full_memory, window_cap=window_cap)
        effective_auto_win = None
        user_tz = self._get_user_tz()
        tools, tool_labels = self._build_google_tools(
            use_url_context=use_url_context,
            request_text=request_text_for_display,
        )
        thinking_config = self._gemini_thinking_config(target_model)
        response_mime_type = ""
        max_output_tokens = gnx_provider_routing.max_tokens_for_resource_profile(
            self.config.get("resource_profile", "medium")
        )
        gen_config = self._google_generate_config(
            temperature=self._temperature_for("google"),
            system_instruction=sys_instruct,
            tools=tools,
            thinking_config=thinking_config,
            response_mime_type=response_mime_type,
            max_output_tokens=max_output_tokens,
        )
        proxy_config = self._get_proxy_config()
        _t_start = time.time()
        _tokens_in = 0
        _tokens_out = 0
        tool_trace = []
        bridge_route = self._bridge_route(provider)
        stream_mode = bool(self.config.get("streaming", True))
        _sess_map = getattr(self, "_request_sessions", None) or {}
        _sess_key = self._match_session_key(chat_id) if (chat_id and hasattr(self, "_match_session_key")) else chat_id
        _active_sess = _sess_map.get(_sess_key) if _sess_key else None
        _rich_atts = _active_sess.setdefault("rich_attachments", []) if isinstance(_active_sess, dict) else []
        _bot_draft = bool(_active_sess.get("bot_pm_draft")) if isinstance(_active_sess, dict) else False
        _draft_id = int(_active_sess.get("draft_id") or 0) if isinstance(_active_sess, dict) else 0
        shared_live_state = {
            "ts": 0.0,
            "text": "",
            "task": None,
            "_wait_task": None,
            "trace": list(tool_trace or []),
            "busy": False,
            "last_body": "",
            "stopped": False,
            "status_msg": status_msg,
            "status_task": status_task,
            "chat_id": chat_id,
            "rich_attachments": _rich_atts,
            "bot_pm_draft": _bot_draft,
            "draft_id": _draft_id,
        }
        self._attach_live_state(chat_id, shared_live_state)
        _live_trace_cb = self._make_live_trace_debouncer(
            status_msg, call,
            provider="google",
            model=target_model,
            request_text=request_text_for_display,
            mem_indicator=mem_indicator,
            attempt=attempt,
            t_start=_t_start,
            shared_state=shared_live_state,
        ) if not impersonation_mode else None
        _stream_cb = self._make_stream_debouncer(
            status_msg, call,
            provider="google",
            model=target_model,
            request_text=request_text_for_display,
            mem_indicator=mem_indicator,
            attempt=attempt,
            search_icon=search_icon,
            tool_trace=tool_trace,
            shared_state=shared_live_state,
        ) if (stream_mode and not impersonation_mode) else None
        if shared_live_state.get("bot_pm_draft") and not impersonation_mode and (_stream_cb or _live_trace_cb):
            _init_runner = shared_live_state.get("_runner")
            if _init_runner:
                shared_live_state["task"] = asyncio.create_task(_init_runner(force=True))

        google_thinking = []
        _g_th_tok = _THINKING_SINK.set(google_thinking)
        try:
            for ladder_idx, win_step in enumerate(ladder):
                is_degraded = (ladder_idx > 0)
                model_hist = self._slice_history_by_turns(raw_hist, win_step)
                if is_degraded and isinstance(shared_live_state, dict):
                    shared_live_state.pop("input_tokens", None)
                    shared_live_state.pop("output_tokens", None)
                if hasattr(self, "_seed_live_context_metrics"):
                    self._seed_live_context_metrics(
                        shared_live_state,
                        chat_key=str(history_key),
                        provider="google",
                        model_hist=model_hist,
                        sys_instruct=sys_instruct,
                        prompt_text=request_text_for_display,
                        persistent_session=False,
                    )
                contents = self._build_google_contents(model_hist, current_turn_parts, user_tz)

                if is_degraded:
                    logger.warning(f"Google API auto-sliding: retrying with window={win_step} pairs (step {ladder_idx + 1}/{len(ladder)})...")

                for i in range(max_retries):
                    api_key = api_keys_to_use[i]
                    try:
                        http_opts = self._google_http_options(proxy_config)
                        gclient = genai.Client(api_key=api_key, http_options=http_opts)
                        if bridge_route == "google":
                            result_text, _tokens_in, _tokens_out, bridge_trace = await self._bridge_google_loop(
                                gclient, target_model, contents, gen_config, chat_id, request_text_for_display, on_step=_live_trace_cb,
                            )
                            tool_trace.extend(bridge_trace)
                        else:
                            result_text, _tokens_in, _tokens_out = await self._google_generate_content_once(
                                gclient,
                                target_model,
                                contents,
                                gen_config,
                                stream=stream_mode,
                                on_chunk=_stream_cb if stream_mode else None,
                            )
                        if self._is_safety_refusal(result_text):
                            if ladder_idx < len(ladder) - 1 and not self._has_executed_tools(tool_trace):
                                logger.warning(f"Google API returned safety refusal on window {win_step}, retrying with auto-window...")
                                last_error = RuntimeError("Google API safety refusal")
                                break
                        was_successful = True
                        if tools:
                            search_icon = self._google_tool_badge(tool_labels)
                        break
                    except Exception as e:
                        err_str = str(e).lower()
                        if tools and self._is_google_search_quota_error(err_str):
                            tools = []
                            gen_config = self._google_generate_config(
                                temperature=self._temperature_for("google"),
                                system_instruction=sys_instruct,
                                tools=None,
                                thinking_config=thinking_config,
                            )
                            search_icon = " ⚠️🌐"
                            with contextlib.suppress(Exception):
                                if bridge_route == "google":
                                    result_text, _tokens_in, _tokens_out, bridge_trace = await self._bridge_google_loop(
                                        gclient, target_model, contents, gen_config, chat_id, request_text_for_display, on_step=_live_trace_cb,
                                    )
                                    tool_trace.extend(bridge_trace)
                                else:
                                    result_text, _tokens_in, _tokens_out = await self._google_generate_content_once(
                                        gclient, target_model, contents, gen_config
                                    )
                                result_text = self._sanitize_raw_action_leak(result_text)
                                if not self._is_safety_refusal(result_text):
                                    was_successful = True
                                    break
                            continue
                        err_kind = gnx_provider_routing.classify_google_api_error(err_str)
                        if err_kind == "quota":
                            self._set_key_cooldown(api_key, self._extract_retry_delay_seconds(str(e), 3600))
                            if i == max_retries - 1: last_error = RuntimeError(f"All keys exhausted (429). Last: {e}")
                            continue
                        elif err_kind == "invalid_key":
                            self._set_key_cooldown(api_key, 86400 * 365)
                            if i == max_retries - 1: last_error = RuntimeError(f"All keys blocked/invalid. Last: {e}")
                            continue
                        elif err_kind == "transient":
                            if i == max_retries - 1: last_error = RuntimeError(f"Google API is currently unstable. Last: {e}")
                            continue
                        else:
                            last_error = e
                            break

                if was_successful and not self._is_safety_refusal(result_text):
                    if is_degraded:
                        effective_auto_win = win_step
                    break
                elif ladder_idx < len(ladder) - 1 and not self._has_executed_tools(tool_trace) and (self._is_safety_refusal(result_text) or (last_error and self._is_auto_window_retryable_error(last_error))):
                    continue
                else:
                    if not self._has_executed_tools(tool_trace) and (self._is_safety_refusal(result_text) or (last_error and gnx_provider_routing.is_safety_error_text(last_error))):
                        result_text = gnx_provider_routing.STOP_WORD_NOTICE
                        was_successful = True
                        last_error = None
                        if is_degraded:
                            effective_auto_win = win_step
                    break
        finally:
            _THINKING_SINK.reset(_g_th_tok)
            if google_thinking:
                shared_live_state["thinking_steps"] = list(google_thinking)
        _elapsed = round(time.time() - _t_start, 1)
        if was_successful and not impersonation_mode:
            if _tokens_in > 0 and hasattr(self, "_remember_chat_context_tokens"):
                self._remember_chat_context_tokens(str(history_key), "google", int(_tokens_in) + int(_tokens_out or 0))
            self._record_session_stats_turn(_elapsed, _tokens_in, _tokens_out)
        try:
            if not was_successful: raise last_error or RuntimeError("Unknown generation error")
            result_text = self._sanitize_raw_action_leak(result_text)
            result_text, _ = self._extract_and_apply_ai_notes(
                history_key, result_text, apply=self._is_memory_enabled(str(chat_id)) and not ephemeral)
            if self._is_memory_enabled(str(chat_id)) and not ephemeral:
                self._update_history(history_key, current_turn_parts, result_text, regeneration, msg_obj,
                                     gauto=impersonation_mode, message_id=base_message_id, source_chat=chat_id)
            if impersonation_mode: return result_text
            await self._stop_live_callbacks(_live_trace_cb, _stream_cb)
            status_msg = await self._resolve_status_msg(
                shared_live_state.get("status_msg") or status_msg, status_task, chat_id
            )
            hist_len_pairs = self._memory_counts(history_key, chat_id)[0]
            mem_indicator = self._format_memory_indicator(hist_len_pairs, is_global=is_global, auto_win=effective_auto_win, full_mem=force_full_memory, memory_slice=memory_slice, notes_count=self._memory_counts(history_key, chat_id)[1], manual_win=window_cap if effective_auto_win is None else None)

            await self._dispatch_final_response(
                chat_id=chat_id,
                base_message_id=base_message_id,
                status_msg=status_msg,
                call=call,
                provider="google",
                target_model=target_model,
                request_text_for_display=request_text_for_display,
                result_text=result_text,
                mem_indicator=mem_indicator,
                _elapsed=_elapsed,
                _tokens_in=_tokens_in,
                _tokens_out=_tokens_out,
                attempt=attempt,
                tool_trace=tool_trace,
                search_icon=search_icon,
                private=ephemeral or not self._is_memory_enabled(str(chat_id)),
                window_used=effective_auto_win or window_cap,
                window_fixed=bool(memory_slice) or bool(force_full_memory),
                rich_attachments=shared_live_state.get("rich_attachments"),
                bot_pm_draft=bool(shared_live_state.get("bot_pm_draft")),
                usage_meta=shared_live_state.get("usage_meta"),
                thinking_steps=shared_live_state.get("thinking_steps"),
            )
        except Exception as e:
            await self._stop_live_callbacks(_live_trace_cb, _stream_cb)
            status_msg = await self._resolve_status_msg(
                shared_live_state.get("status_msg") or status_msg, status_task, chat_id
            )
            await self._reply_with_generation_error(
                e,
                chat_id=chat_id,
                base_message_id=base_message_id,
                attempt=attempt,
                regeneration=regeneration,
                impersonation_mode=impersonation_mode,
                call=call,
                status_msg=status_msg,
                log_prefix="Gauto error",
                bot_pm_draft=bool(shared_live_state.get("bot_pm_draft")),
            )
        return None if impersonation_mode else ""

    async def _answer_with_other_provider(
        self,
        *,
        _tokens_in,
        attempt,
        base_message_id,
        call,
        chat_id,
        display_prompt,
        ephemeral,
        force_full_memory,
        hist_len_pairs,
        history_key,
        impersonation_mode,
        is_global,
        is_retry,
        mem_indicator,
        memory_slice,
        msg_obj,
        notes_cnt,
        parts,
        provider,
        regeneration,
        search_icon,
        status_msg,
        status_task,
        target_model,
        tool_trace,
        window_cap=None,
    ):
        memory_on = self._is_memory_enabled(str(chat_id))
        custom_problem = self._custom_provider_problem(target_model) if provider == "custom" else ""
        if custom_problem or (
            provider not in gnx_provider_routing.CLI_PROVIDERS and not self._provider_request_keys(provider)
        ):
            status_msg = await self._resolve_status_msg(status_msg, status_task, chat_id)
            if not impersonation_mode and status_msg:
                await self._ui_answer(status_msg, custom_problem or self._provider_missing_key_text(provider))
            return None if impersonation_mode else ""
        if regeneration or is_retry:
            current_turn_parts, request_text_for_display = self.last_requests.get(f"{chat_id}:{base_message_id}", (parts, "[регенерация]"))
            if parts and parts != current_turn_parts:
                current_turn_parts = parts
                self.last_requests[f"{chat_id}:{base_message_id}"] = (current_turn_parts, request_text_for_display)
        else:
            current_turn_parts = parts
            request_text_for_display = self._extract_request_text_for_display(parts, display_prompt) or "[медиа-запрос]"
            self._remember_request(chat_id, base_message_id, current_turn_parts, request_text_for_display, ephemeral)
        shared_live_state, _live_trace_cb, _stream_cb = {}, None, None
        try:
            sys_instruct = self.config["system_instruction"] or None
            tool_trace = []
            if impersonation_mode:
                my_name = get_display_name(self.me)
                chat_history_text = await self._get_recent_chat_text(chat_id)
                sys_instruct = self._with_secrets_directive(
                    self._impersonation_prompt(my_name, chat_history_text))
            else:
                sys_instruct = self._enrich_system_instruction(sys_instruct, history_key, memory=memory_on)
                theme_ctx = await self._retrieve_theme_context(history_key, request_text_for_display, memory=memory_on)
                if theme_ctx:
                    sys_instruct = (sys_instruct + f"\n\n{theme_ctx}") if sys_instruct else theme_ctx
            raw_hist = self._request_history(history_key, chat_id, gauto=impersonation_mode)
            if regeneration: raw_hist = self._history_before_question(raw_hist, base_message_id, chat_id)
            if memory_slice:
                raw_hist, memory_slice = self._slice_history_by_range(raw_hist, memory_slice[0], memory_slice[1])
                force_full_memory = True
                mem_indicator = self._format_memory_indicator(
                    hist_len_pairs, is_global=is_global, full_mem=force_full_memory, memory_slice=memory_slice, notes_count=notes_cnt
                )
            if (regeneration and memory_on and not ephemeral and hasattr(self, "_agy_conversations")
                    and not self.config.get("sliding_window")):
                self._reset_agy_session(history_key)
            bridge_route = self._bridge_route(provider)
            content_list = await gnx_provider_routing.build_openai_content_parts(
                current_turn_parts,
                request_text_for_display,
                extract_video_preview_fn=self._extract_video_preview_frame,
            )
            if provider == "custom" and isinstance(content_list, list) and content_list and all(
                b.get("type") == "text" for b in content_list
            ):
                content_list = "\n\n".join(b.get("text", "") for b in content_list)
            target_model = self._resolve_effective_model(provider, self.config.get("model_name"), current_turn_parts, request_text_for_display)
            _t_start = time.time()
            _sess_map = getattr(self, "_request_sessions", None) or {}
            _sess_key = self._match_session_key(chat_id) if (chat_id and hasattr(self, "_match_session_key")) else chat_id
            _active_sess = _sess_map.get(_sess_key) if _sess_key else None
            _rich_atts = _active_sess.setdefault("rich_attachments", []) if isinstance(_active_sess, dict) else []
            _bot_draft = bool(_active_sess.get("bot_pm_draft")) if isinstance(_active_sess, dict) else False
            _draft_id = int(_active_sess.get("draft_id") or 0) if isinstance(_active_sess, dict) else 0
            shared_live_state = {
                "text": "",
                "trace": tool_trace,
                "ts": 0.0,
                "task": None,
                "_wait_task": None,
                "busy": False,
                "last_body": "",
                "mem_indicator": mem_indicator,
                "status_msg": status_msg,
                "status_task": status_task,
                "chat_id": chat_id,
                "rich_attachments": _rich_atts,
                "bot_pm_draft": _bot_draft,
                "draft_id": _draft_id,
            }
            self._attach_live_state(chat_id, shared_live_state)
            _live_trace_cb = self._make_live_trace_debouncer(
                status_msg, call,
                provider=provider,
                model=target_model,
                request_text=request_text_for_display,
                mem_indicator=mem_indicator,
                attempt=attempt,
                t_start=_t_start,
                shared_state=shared_live_state,
            ) if not impersonation_mode else None
            stream_provider = bool(self.config.get("streaming", True))
            cli_media_files = []
            prompt_text = ""
            if provider in gnx_provider_routing.CLI_PROVIDERS:
                prompt_text, cli_media_files = await gnx_provider_routing.prepare_cli_media_and_prompt(
                    current_turn_parts,
                    request_text_for_display,
                    extract_video_keyframes_fn=self._extract_video_keyframes,
                    image_module=Image,
                    logger=logger,
                    video_frames_only=self._memory_light(),
                    frames_only_over=VIDEO_LIGHT_OVER if self._agent_watches_video(provider) else 0,
                )

            _stream_cb = self._make_stream_debouncer(
                status_msg, call,
                provider=provider,
                model=target_model,
                request_text=request_text_for_display,
                mem_indicator=mem_indicator,
                attempt=attempt,
                search_icon=search_icon,
                tool_trace=tool_trace,
                shared_state=shared_live_state,
            ) if (stream_provider and not impersonation_mode) else None
            if shared_live_state.get("bot_pm_draft") and not impersonation_mode and (_stream_cb or _live_trace_cb):
                _init_runner = shared_live_state.get("_runner")
                if _init_runner:
                    shared_live_state["task"] = asyncio.create_task(_init_runner(force=True))

            ladder = self._get_window_ladder(len(raw_hist) // 2, force_full_memory=force_full_memory, window_cap=window_cap)
            effective_auto_win = None
            result_text = None
            last_generation_error = None

            ng_thinking = []
            _ng_th_tok = _THINKING_SINK.set(ng_thinking)
            try:
                for ladder_idx, win_step in enumerate(ladder):
                    is_degraded = (ladder_idx > 0)
                    model_hist = self._slice_history_by_turns(raw_hist, win_step)
                    skip_conv_flag = is_degraded or (win_step is not None) or bool(ephemeral) or not memory_on

                    if is_degraded:
                        logger.warning(
                            f"Auto-sliding window: retrying request with window={win_step} pairs "
                            f"(step {ladder_idx + 1}/{len(ladder)})..."
                        )
                        if isinstance(shared_live_state, dict):
                            cur_mem = self._format_memory_indicator(
                                hist_len_pairs, is_global=is_global, full_mem=force_full_memory, auto_win=win_step, memory_slice=memory_slice, notes_count=self._memory_counts(history_key, chat_id)[1]
                            )
                            shared_live_state["mem_indicator"] = cur_mem
                            shared_live_state["text"] = ""
                            shared_live_state["busy"] = False
                            shared_live_state["last_body"] = ""
                            shared_live_state["thinking_steps"] = []
                            shared_live_state.pop("usage_meta", None)
                            shared_live_state.pop("input_tokens", None)
                            shared_live_state.pop("output_tokens", None)
                            shared_live_state.pop("_reasoning_buf", None)
                        ng_thinking.clear()
                        tool_trace = []
                    if hasattr(self, "_seed_live_context_metrics"):
                        persistent_sess = bool(
                            provider in {"agy", "antigravity"}
                            and not skip_conv_flag
                            and getattr(self, "_agy_conversations", {}).get(history_key)
                        )
                        self._seed_live_context_metrics(
                            shared_live_state,
                            chat_key=str(history_key),
                            provider=provider,
                            model_hist=model_hist,
                            sys_instruct=sys_instruct,
                            prompt_text=(prompt_text or request_text_for_display),
                            persistent_session=persistent_sess,
                        )

                    try:
                        openai_messages = self._convert_google_history_to_openai(model_hist, sys_instruct)
                        openai_messages.append({"role": "user", "content": content_list})

                        if provider in ["agy", "claude_code", "opencode", "codex", "gh_copilot", "qwen_cli"]:
                            if bridge_route == "text":
                                cli_sys = self._bridge_system_prompt(chat_id, "text", sys_instruct or self._per_cli_system_prompt(provider), provider=provider)
                                accumulated_prose = []
                                live_bridge_trace = []

                                async def _cli_on_step(cur):
                                    if _live_trace_cb:
                                        await _live_trace_cb([*(cur or ()), *live_bridge_trace])

                                async def _bridge_on_step(cur):
                                    live_bridge_trace[:] = list(cur or ())
                                    if _live_trace_cb:
                                        await _live_trace_cb([*tool_trace, *live_bridge_trace])

                                _cli_step_cb = _cli_on_step if _live_trace_cb else None
                                _bridge_step_cb = _bridge_on_step if _live_trace_cb else None

                                async def ask_cli(followups):
                                    if followups and isinstance(shared_live_state, dict):
                                        shared_live_state["text"] = ""
                                        shared_live_state["had_text"] = False

                                    async def stream_wrapper(chunk_text, el):
                                        if _stream_cb:
                                            c_str = str(chunk_text or "")
                                            await _stream_cb(c_str, el)

                                    if _stream_cb is not None and hasattr(_stream_cb, "state"):
                                        stream_wrapper.state = _stream_cb.state
                                    cb_to_pass = stream_wrapper if _stream_cb else None

                                    if provider == "agy":
                                        if followups:
                                            sections = [prompt_text]
                                            sections.extend(
                                                f"[Твоё действие]: {item['content']}" if item["role"] == "assistant" else item["content"]
                                                for item in followups
                                            )
                                            step = "\n\n".join(sections)
                                            files_for_step = None
                                        else:
                                            step = prompt_text
                                            files_for_step = cli_media_files or None
                                        return await self._cli_gen(
                                            provider, step, sys_p=cli_sys, file_paths=files_for_step, model_name=target_model, chat_id=chat_id, history=model_hist,
                                            on_chunk=cb_to_pass, on_step=_cli_step_cb, trace_sink=tool_trace, force_full_memory=force_full_memory, skip_conv=skip_conv_flag, keep_conversation=not ephemeral and memory_on
                                        )
                                    sections = [] if provider in {"claude_code", "codex"} else [cli_sys]
                                    sections.append(prompt_text)
                                    sections.extend(
                                        f"[Твоё действие]: {item['content']}" if item["role"] == "assistant" else item["content"]
                                        for item in followups
                                    )
                                    return await self._cli_gen(
                                        provider, "\n\n".join(sections), sys_p=cli_sys, file_paths=(None if followups else (cli_media_files or None)), model_name=target_model, chat_id=chat_id, history=model_hist,
                                        on_chunk=cb_to_pass, on_step=_cli_step_cb, trace_sink=tool_trace, force_full_memory=force_full_memory, skip_conv=skip_conv_flag, keep_conversation=not ephemeral and memory_on
                                    )

                                _priv_tok = _BRIDGE_PRIVATE.set(provider in PRIVACY_CLI_PROVIDERS)
                                try:
                                    res_text, bridge_trace = await self._bridge_text_loop(chat_id, request_text_for_display, ask_cli, on_step=_bridge_step_cb, prose_sink=accumulated_prose)
                                finally:
                                    _BRIDGE_PRIVATE.reset(_priv_tok)
                                tool_trace.extend(bridge_trace)
                            else:
                                res_text = await self._cli_gen(
                                    provider, prompt_text, sys_p=sys_instruct, file_paths=(cli_media_files or None), model_name=target_model,
                                    chat_id=chat_id, on_chunk=_stream_cb, history=model_hist,
                                    on_step=_live_trace_cb, trace_sink=tool_trace, force_full_memory=force_full_memory, skip_conv=skip_conv_flag, keep_conversation=not ephemeral and memory_on
                                )
                            n_emoji = int(_REQUEST_EMOJI_IMAGES.get() or 0)
                            if n_emoji:
                                tool_trace.append({
                                    "cycle": "cli",
                                    "action": "premium-emoji",
                                    "status": "success",
                                    "preview": f"{n_emoji} шт. переданы модели картинкой",
                                })
                            tool_trace.append({
                                "cycle": "cli",
                                "action": provider,
                                "status": "success",
                                "preview": f"model={target_model}; chars={len(res_text or '')}",
                            })
                        elif provider == "anthropic":
                            if bridge_route == "anthropic":
                                res_text, bridge_trace = await self._bridge_anthropic_loop(
                                    target_model, openai_messages, chat_id, request_text_for_display, on_step=_live_trace_cb,
                                )
                                tool_trace.extend(bridge_trace)
                            else:
                                res_text = await self._send_to_anthropic_api(
                                    target_model, openai_messages, self._temperature_for(provider),
                                    stream=stream_provider and not impersonation_mode,
                                    on_chunk=_stream_cb,
                                    response_mime_type="",
                                )
                        else:
                            if bridge_route == "openai":
                                res_text, bridge_trace = await self._bridge_openai_loop(
                                    provider, target_model, openai_messages, chat_id, request_text_for_display, on_step=_live_trace_cb,
                                )
                                tool_trace.extend(bridge_trace)
                            elif bridge_route == "text":
                                text_messages = self._bridge_messages_with_contract(openai_messages, chat_id, "text")

                                async def ask_text(followups):
                                    return await self._send_to_OpenAI_format_api(
                                        provider, target_model, [*text_messages, *followups], self._temperature_for(provider)
                                    )

                                res_text, bridge_trace = await self._bridge_text_loop(chat_id, request_text_for_display, ask_text, on_step=_live_trace_cb)
                                tool_trace.extend(bridge_trace)
                            else:
                                res_text = await self._send_to_OpenAI_format_api(
                                    provider, target_model, openai_messages, self._temperature_for(provider),
                                    stream=stream_provider and not impersonation_mode,
                                    on_chunk=_stream_cb,
                                    response_mime_type="",
                                )

                        res_text = gnx_provider_routing.clean_model_response_text(
                            self._sanitize_raw_action_leak(res_text or "")
                        )

                        if self._is_safety_refusal(res_text):
                            if ladder_idx < len(ladder) - 1 and not self._has_executed_tools(tool_trace):
                                logger.warning(
                                    f"Safety refusal stub caught with window={win_step}: {res_text[:80]}... "
                                    f"Retrying with auto-window {ladder[ladder_idx + 1]} pairs."
                                )
                                continue
                            elif not self._has_executed_tools(tool_trace):
                                res_text = gnx_provider_routing.STOP_WORD_NOTICE
                        result_text = res_text
                        if is_degraded:
                            effective_auto_win = win_step
                        break
                    except Exception as e:
                        if ladder_idx < len(ladder) - 1 and not self._has_executed_tools(tool_trace) and self._is_auto_window_retryable_error(e, provider):
                            logger.warning(
                                f"Retryable generation error with window={win_step}: {e}. "
                                f"Retrying with auto-window {ladder[ladder_idx + 1]} pairs..."
                            )
                            last_generation_error = e
                            continue
                        if gnx_provider_routing.is_safety_error_text(e):
                            result_text = gnx_provider_routing.STOP_WORD_NOTICE
                            if is_degraded:
                                effective_auto_win = win_step
                            break
                        raise
                if result_text is None:
                    if last_generation_error and gnx_provider_routing.is_safety_error_text(last_generation_error):
                        result_text = gnx_provider_routing.STOP_WORD_NOTICE
                    else:
                        raise last_generation_error or RuntimeError("Generation failed after auto-sliding retries")
            finally:
                _THINKING_SINK.reset(_ng_th_tok)
                if ng_thinking and not shared_live_state.get("thinking_steps"):
                    shared_live_state["thinking_steps"] = ng_thinking
                if provider in gnx_provider_routing.CLI_PROVIDERS:
                    for mf in cli_media_files:
                        with contextlib.suppress(Exception):
                            if await asyncio.to_thread(os.path.isfile, mf):
                                await asyncio.to_thread(os.remove, mf)
            _elapsed = round(time.time() - _t_start, 1)
            _usage = self._get_last_provider_usage(provider, target_model)
            _tokens_in = int(_usage.get("input_tokens") or 0)
            _tokens_out = int(_usage.get("output_tokens") or 0)
            if provider in {"agy", "antigravity"} and (_tokens_in == 0 and _tokens_out == 0):
                _agy_target_cid = getattr(self, "_agy_conversations", {}).get(history_key)
                _turn_data = await asyncio.to_thread(self._extract_agy_turn_data, _agy_target_cid)
                _ext_u = _turn_data.get("usage") or {}
                if _ext_u:
                    _usage = _ext_u
                    _tokens_in = int(_ext_u.get("input_tokens") or 0)
                    _tokens_out = int(_ext_u.get("output_tokens") or 0)
                if _turn_data.get("thinking_steps") and not shared_live_state.get("thinking_steps"):
                    shared_live_state["thinking_steps"] = _turn_data["thinking_steps"]
            if not impersonation_mode:
                if _tokens_in > 0 and hasattr(self, "_remember_chat_context_tokens"):
                    self._remember_chat_context_tokens(
                        str(history_key),
                        provider,
                        int(_usage.get("context_tokens") or _tokens_in) + int(_tokens_out or 0),
                    )
                self._record_session_stats_turn(_elapsed, _tokens_in, _tokens_out)
            result_text, _ = self._extract_and_apply_ai_notes(
                history_key, result_text, apply=self._is_memory_enabled(str(chat_id)) and not ephemeral)
            if self._is_memory_enabled(str(chat_id)) and not ephemeral:
                self._update_history(history_key, current_turn_parts, result_text, regeneration, msg_obj,
                                     gauto=impersonation_mode, message_id=base_message_id, source_chat=chat_id)
            if impersonation_mode: return result_text
            hist_len = self._memory_counts(history_key, chat_id)[0]
            mem_indicator = self._format_memory_indicator(hist_len, is_global=is_global, auto_win=effective_auto_win, full_mem=force_full_memory, memory_slice=memory_slice, notes_count=self._memory_counts(history_key, chat_id)[1], manual_win=window_cap if effective_auto_win is None else None)
            await self._stop_live_callbacks(_live_trace_cb, _stream_cb)
            status_msg = await self._resolve_status_msg(
                shared_live_state.get("status_msg") or status_msg, status_task, chat_id
            )

            await self._dispatch_final_response(
                chat_id=chat_id,
                base_message_id=base_message_id,
                status_msg=status_msg,
                call=call,
                provider=provider,
                target_model=target_model,
                request_text_for_display=request_text_for_display,
                result_text=result_text,
                mem_indicator=mem_indicator,
                _elapsed=_elapsed,
                _tokens_in=_tokens_in,
                _tokens_out=_tokens_out,
                attempt=attempt,
                tool_trace=tool_trace,
                private=ephemeral or not self._is_memory_enabled(str(chat_id)),
                window_used=effective_auto_win or window_cap,
                window_fixed=bool(memory_slice) or bool(force_full_memory),
                rich_attachments=shared_live_state.get("rich_attachments"),
                bot_pm_draft=bool(shared_live_state.get("bot_pm_draft")),
                usage_meta=_usage or shared_live_state.get("usage_meta"),
                thinking_steps=shared_live_state.get("thinking_steps"),
            )
            return ""
        except Exception as e:
            await self._stop_live_callbacks(_live_trace_cb, _stream_cb)
            status_msg = await self._resolve_status_msg(
                shared_live_state.get("status_msg") or status_msg, status_task, chat_id
            )
            await self._reply_with_generation_error(
                e,
                chat_id=chat_id,
                base_message_id=base_message_id,
                attempt=attempt,
                regeneration=regeneration,
                impersonation_mode=impersonation_mode,
                call=call,
                status_msg=status_msg,
                log_prefix="Gauto/Openrouter error",
                bot_pm_draft=bool(shared_live_state.get("bot_pm_draft")),
            )
            return None

    async def _send_to_anthropic_api(self, model, messages, temperature, *, stream: bool = False, on_chunk=None, response_mime_type: str = "", max_tokens_override: int = 0, tools: list = None):
        await self._net_region_guard("anthropic")
        _proxy = await self._net_proxy_async("accounts")
        keys = self._get_provider_keys("anthropic")
        if not keys:
            raise ValueError("Не указан API Key для Anthropic! Установите в .cfg")
        system_prompt, anthropic_messages = self._openai_messages_to_anthropic(messages)
        rp_max = self._resolve_max_tokens("anthropic")
        anthropic_max_tokens = (
            max_tokens_override if max_tokens_override > 0 else (rp_max or 4096)
        )
        return await gnx_provider_http.send_anthropic_messages(
            aiohttp_module=aiohttp,
            session_factory=lambda **kw: self._aiohttp_session(_proxy, **kw),
            keys=keys,
            key_cooldowns=self.key_cooldowns,
            base_url=self._provider_base_url("anthropic"),
            model=model,
            system_prompt=system_prompt,
            anthropic_messages=anthropic_messages,
            temperature=temperature,
            max_tokens=anthropic_max_tokens,
            timeout_seconds=GEMINI_TIMEOUT,
            scrub_fn=_scrub_secrets,
            remember_usage_fn=self._remember_provider_usage,
            stream=stream,
            on_chunk=on_chunk,
            tools=tools,
        )

    async def _send_to_OpenAI_format_api(self, provider, model, messages, temperature, *, stream: bool = False, on_chunk=None, response_mime_type: str = "", max_tokens_override: int = 0, tools: list = None):
        if provider not in gnx_provider_http.OPENAI_PROVIDER_SPECS:
            raise ValueError(f"Неизвестный провайдер: {provider}")
        await self._net_region_guard(provider)
        _proxy = await self._net_proxy_async(self._net_route_for(provider))
        keys = self._provider_request_keys(provider)
        if not keys:
            raise ValueError(f"Не указан API Key для {provider}! Установите в .cfg")
        rp_max = self._resolve_max_tokens(provider)
        shared_max_tokens = (
            max_tokens_override if max_tokens_override > 0 else (rp_max or 0)
        )
        return await gnx_provider_http.send_openai_compatible(
            aiohttp_module=aiohttp,
            session_factory=lambda **kw: self._aiohttp_session(_proxy, **kw),
            provider=provider,
            keys=keys,
            key_cooldowns=self.key_cooldowns,
            base_url=self._provider_base_url(provider),
            model=model,
            prepared_messages=self._prepare_openai_messages_for_provider(provider, model, messages),
            temperature=temperature,
            timeout_seconds=GEMINI_TIMEOUT,
            scrub_fn=_scrub_secrets,
            remember_usage_fn=self._remember_provider_usage,
            extract_text_fn=self._extract_chat_message_text,
            json_mode=(str(response_mime_type or "").lower() == "application/json"),
            shared_max_tokens=shared_max_tokens,
            model_profile=str(self.config.get("model_profile") or ""),
            reasoning_effort=self._openai_reasoning_effort(),
            stream=stream,
            on_chunk=on_chunk,
            tools=tools,
        )

    def _convert_google_history_to_openai(self, history: list, system_prompt: str) -> list:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        user_tz = self._get_user_tz()
        for item in history:
            role = "assistant" if item['role'] == "model" else "user"
            content = item.get("content", "")
            if 'date' in item and item['date']:
                dt = datetime.fromtimestamp(item['date'], user_tz)
                content = f"[{dt.strftime('%d.%m.%Y %H:%M')}] {content}"
            messages.append({"role": role, "content": content})
        return messages

    def _format_history_for_cli(self, history: list, max_turns: int = 15, force_full_memory: bool = False) -> str:
        if not history:
            return ""
        if force_full_memory:
            recent = history
        elif self.config.get("sliding_window"):
            try:
                win_size = int(self.config.get("sliding_window_size") or 5)
                max_turns = win_size if win_size > 0 else 5
            except (ValueError, TypeError):
                max_turns = 5
            recent = history[-(max_turns * 2):] if (max_turns > 0 and len(history) > max_turns * 2) else history
        else:
            recent = history[-(max_turns * 2):] if (max_turns > 0 and len(history) > max_turns * 2) else history
        lines = []
        user_tz = self._get_user_tz()
        for item in recent:
            role = item.get("role")
            content = str(item.get("content") or "").strip()
            if not content:
                continue
            content = re.sub(r"^\[.*?\]\s*", "", content)
            content = re.sub(r"^\.[gгд]\s*", "", content)
            if len(content) > 1200:
                content = content[:1200] + "... [сокращено]"
            date_prefix = ""
            if item.get("date"):
                try:
                    dt = datetime.fromtimestamp(item["date"], user_tz)
                    date_prefix = f"[{dt.strftime('%d.%m %H:%M')}] "
                except Exception:
                    pass
            prefix = "Пользователь:" if role == "user" else "Ассистент:"
            lines.append(f"{date_prefix}{prefix} {content}")
        return "\n".join(lines).strip()

    async def _bridge_model_text(self, prompt: str) -> str:
        provider = self._normalize_provider_name()
        model_name = self.config.get("model_name")
        if provider == "orchestrator":
            master = {}
            with contextlib.suppress(Exception):
                master = self._get_orchestrator_config().get("master") or {}
            provider = self._normalize_provider_name(str(master.get("provider") or "")) or "google"
            if provider == "orchestrator":
                provider = "google"
            model_name = master.get("model") or ""
        model = self._resolve_effective_model(provider, model_name, [], prompt)
        if provider == "google":
            return await self._google_generate_text_ephemeral(model_name=model, prompt=prompt, temperature=0.2)
        if provider in self.CLI_PROVIDERS:
            return await self._cli_gen(provider, prompt, model_name=model, keep_conversation=False)
        messages = [{"role": "user", "content": prompt}]
        if provider == "anthropic":
            return await self._send_to_anthropic_api(model, messages, 0.2)
        return await self._send_to_OpenAI_format_api(provider, model, messages, 0.2)

    async def _send_to_gemini(self, message, parts: list, **kwargs):
        impersonation_mode = bool(kwargs.get("impersonation_mode"))
        req_bot_pm_draft = bool(kwargs.pop("bot_pm_draft", False))
        chat_id = kwargs.get("chat_id_override")
        if not chat_id:
            chat_id = utils.get_chat_id(message) if message else None
            if not chat_id and message and getattr(message, "sender_id", None):
                chat_id = message.sender_id

        status_msg = kwargs.get("status_msg")
        status_task = kwargs.get("status_task")
        registered_chat = None
        draft_id = 0
        if chat_id and not impersonation_mode:
            registered_chat = chat_id
            cancel_ev = asyncio.Event()
            use_bot_draft = req_bot_pm_draft and self._is_owner_bot_pm_draft(
                chat_id, message, impersonation_mode=impersonation_mode
            )
            if use_bot_draft:
                import secrets
                draft_id = secrets.randbits(63) or 1
                self.__dict__.setdefault("_active_rich_drafts", {})[draft_id] = {
                    "cancel_event": cancel_ev,
                    "chat_id": chat_id,
                }
                self._ensure_rich_draft_stop_handler()
            session_entry = {
                "task": asyncio.current_task(),
                "cancel_event": cancel_ev,
                "status_msg": status_msg,
                "status_task": status_task,
                "proc": None,
                "chat_id": chat_id,
                "start_time": time.time(),
                "rich_attachments": [],
                "bot_pm_draft": bool(use_bot_draft),
                "draft_id": draft_id,
            }
            if draft_id and draft_id in (getattr(self, "_active_rich_drafts", None) or {}):
                self._active_rich_drafts[draft_id]["session"] = session_entry
            self._request_sessions[chat_id] = session_entry
            self._stop_register("chat", f"💬 {self._provider_label()}", chat_id, entry=session_entry)
            if status_task is not None and not status_task.done():
                def _sync_status_msg(done_task, entry=session_entry):
                    if not done_task.cancelled() and not done_task.exception():
                        entry["status_msg"] = done_task.result()
                status_task.add_done_callback(_sync_status_msg)
            self._chat_running.add(chat_id)

        request = await self._bridge_request_for(
            message,
            kwargs.get("call"),
            impersonation_mode,
            chat_id_override=kwargs.get("chat_id_override"),
        )
        token = _BRIDGE_REQUEST.set(request)
        untrusted_token = _CLI_UNTRUSTED.set(bool(impersonation_mode))
        try:
            return await self._send_to_gemini_impl(message, parts, **kwargs)
        except asyncio.CancelledError:
            logger.info("Gemini request in chat %s was cancelled (.gstop)", chat_id)
            if status_msg is None and status_task is not None:
                if status_task.done() and not status_task.cancelled() and not status_task.exception():
                    status_msg = status_task.result()
                else:
                    status_task.cancel()
            stop_target = status_msg or (message if not isinstance(message, int) else None)
            notified = bool(registered_chat and session_entry.get("stop_notified"))
            bot_client = getattr(getattr(getattr(self, "inline", None), "bot", None), "client", None)
            is_bot_pm = bool(
                (registered_chat and session_entry.get("bot_pm_draft"))
                or (bot_client is not None and getattr(message, "client", None) is bot_client)
            )
            if not notified:
                if is_bot_pm and hasattr(self, "_send_bot_pm_notice"):
                    if hasattr(self, "_clear_rich_draft"):
                        with contextlib.suppress(Exception):
                            await self._clear_rich_draft()
                    with contextlib.suppress(Exception):
                        await self._send_bot_pm_notice("🛑 <b>Остановлено</b>", rich_markdown="<p>🛑 <b>Остановлено</b></p>\n")
                elif stop_target:
                    with contextlib.suppress(Exception):
                        await self._ui_answer(stop_target, "🛑 <b>Остановлено</b>")
            return ""
        finally:
            if draft_id:
                (getattr(self, "_active_rich_drafts", None) or {}).pop(draft_id, None)
            if status_task is not None and not status_task.done():
                status_task.cancel()
            _BRIDGE_REQUEST.reset(token)
            _CLI_UNTRUSTED.reset(untrusted_token)
            if registered_chat:
                self._stop_unregister(session_entry)
                if self._request_sessions.get(registered_chat) is session_entry:
                    self._request_sessions.pop(registered_chat, None)
                    self._chat_running.discard(registered_chat)
