"""Gemini API: настройки генерации и инструменты."""

import re
import time
import asyncio
import contextlib
from urllib.parse import urlparse
from ..base import GOOGLE_AVAILABLE, _THINKING_SINK, _USAGE_SINK, _scrub_secrets, genai, logger, types


class ProvidersGoogleMixin:
    def _is_google_search_quota_error(self, text: str) -> bool:
        low = str(text or "").lower()
        return "search_grounding" in low or "searchgroundingrequests" in low or ("google search" in low and "quota" in low)

    def _gemini_thinking_config(self, model: str, effort: str = None):
        if not types:
            return None
        effort = str(
            effort if effort is not None else self.config.get("thinking_effort", "default")
        ).strip().lower()
        include_thoughts = bool(self.config.get("show_thought_summaries", False))
        if effort == "default" and not include_thoughts:
            return None
        model_l = str(model or "").strip().lower()
        kwargs: dict = {}
        if include_thoughts:
            kwargs["include_thoughts"] = True
        is_gemini_3 = "gemini-3" in model_l
        if is_gemini_3:
            level_map = {
                "none": "minimal",
                "minimal": "minimal",
                "low": "low",
                "medium": "medium",
                "high": "high",
            }
            level = level_map.get(effort)
            if level:
                if "pro" in model_l and level == "minimal":
                    level = "low"
                kwargs["thinking_level"] = level
        else:
            budget_map = {
                "none": 0,
                "minimal": 512,
                "low": 1024,
                "medium": 8192,
                "high": 24576,
            }
            budget = budget_map.get(effort)
            if budget is not None and not ("2.5-pro" in model_l and budget == 0):
                kwargs["thinking_budget"] = budget
        if not kwargs:
            return None

        attempts = [dict(kwargs)]
        if "include_thoughts" in kwargs:
            reduced = {k: v for k, v in kwargs.items() if k != "include_thoughts"}
            if reduced:
                attempts.append(reduced)
        if is_gemini_3 and "thinking_level" in kwargs:
            compat_budget = {
                "minimal": 512, "low": 1024, "medium": 8192, "high": 24576,
            }.get(kwargs.get("thinking_level"))
            if compat_budget is not None:
                compat = {k: v for k, v in kwargs.items() if k != "thinking_level"}
                compat["thinking_budget"] = compat_budget
                attempts.append(compat)
        for candidate in attempts:
            try:
                return types.ThinkingConfig(**candidate)
            except Exception:
                continue
        return None

    def _google_generate_config(
        self,
        temperature,
        system_instruction=None,
        tools=None,
        thinking_config=None,
        *,
        response_mime_type: str = None,
        max_output_tokens: int = None,
        top_p: float = None,
        stop_sequences: list = None,
    ):
        safety_categories = [
            "HARM_CATEGORY_HARASSMENT",
            "HARM_CATEGORY_HATE_SPEECH",
            "HARM_CATEGORY_SEXUALLY_EXPLICIT",
            "HARM_CATEGORY_DANGEROUS_CONTENT",
        ]
        try:
            safety_settings = [
                types.SafetySetting(category=cat, threshold="BLOCK_NONE")
                for cat in safety_categories
            ]
        except Exception:
            safety_settings = None
        kwargs = {
            "temperature": float(temperature) if temperature is not None else None,
            "system_instruction": system_instruction,
            "tools": tools if tools else None,
            "safety_settings": safety_settings,
        }
        if top_p is not None:
            kwargs["top_p"] = float(top_p)
        if max_output_tokens is not None:
            kwargs["max_output_tokens"] = int(max_output_tokens)
        if stop_sequences:
            kwargs["stop_sequences"] = list(stop_sequences)
        if response_mime_type:
            kwargs["response_mime_type"] = response_mime_type
        if thinking_config is not None:
            kwargs["thinking_config"] = thinking_config

        def _clean(d: dict) -> dict:
            return {k: v for k, v in d.items() if v is not None}

        drop_order = [
            "response_mime_type",
            "thinking_config",
            "top_p",
            "stop_sequences",
            "max_output_tokens",
            "safety_settings",
        ]
        current = dict(kwargs)
        while True:
            try:
                return types.GenerateContentConfig(**_clean(current))
            except TypeError as exc:
                dropped = False
                for field in drop_order:
                    if field in current:
                        current.pop(field, None)
                        drop_order.remove(field)
                        dropped = True
                        break
                if not dropped:
                    logger.warning("Gemini GenerateContentConfig build failed: %s", exc)
                    raise

    def _google_tool_config(self, tool_name: str):
        tool_name = str(tool_name or "").strip().lower()
        if not types:
            return None
        if tool_name == "google_search":
            try:
                return types.Tool(google_search=types.GoogleSearch())
            except Exception:
                return {"google_search": {}}
        if tool_name == "url_context":
            try:
                url_context_cls = getattr(types, "UrlContext", None)
                if url_context_cls:
                    return types.Tool(url_context=url_context_cls())
            except Exception:
                pass
            return {"url_context": {}}
        if tool_name == "code_execution":
            try:
                code_exec_cls = getattr(types, "ToolCodeExecution", None)
                code_exec = code_exec_cls() if callable(code_exec_cls) else {}
                return types.Tool(code_execution=code_exec)
            except Exception:
                return {"code_execution": {}}
        if tool_name == "google_maps":
            try:
                maps_cls = getattr(types, "GoogleMaps", None)
                if maps_cls:
                    return types.Tool(google_maps=maps_cls())
            except Exception:
                pass
            try:
                return types.Tool(google_maps={})
            except Exception:
                return {"google_maps": {}}
        return None

    def _build_google_tools(self, use_url_context: bool = False, request_text: str = ""):
        tools = []
        labels = []
        if self.config.get("google_search", False):
            tool = self._google_tool_config("google_search")
            if tool is not None:
                tools.append(tool)
                labels.append("search")
        has_url = bool(use_url_context or re.search(r"https?://\S+", str(request_text or "")))
        if self.config.get("google_url_context", True) and has_url:
            tool = self._google_tool_config("url_context")
            if tool is not None:
                tools.append(tool)
                labels.append("url")
        if self.config.get("google_code_execution", False):
            tool = self._google_tool_config("code_execution")
            if tool is not None:
                tools.append(tool)
                labels.append("code")
        if self.config.get("google_maps", False):
            tool = self._google_tool_config("google_maps")
            if tool is not None:
                tools.append(tool)
                labels.append("maps")
        return tools, labels

    def _google_tool_badge(self, labels: list) -> str:
        if not labels:
            return ""
        icons = {"search": "🌐", "url": "🔗", "code": "🧮", "maps": "🗺️"}
        return " " + "".join(icons.get(label, "⚙️") for label in labels)

    def _node_get(self, obj, *names):
        for name in names:
            if isinstance(obj, dict) and name in obj:
                return obj.get(name)
            if hasattr(obj, name):
                value = getattr(obj, name)
                if value is not None:
                    return value
        return None

    def _extract_google_usage_tokens(self, response) -> tuple:
        usage = self._node_get(response, "usage_metadata", "usageMetadata") or {}
        input_tokens = self._safe_int(
            self._node_get(usage, "prompt_token_count", "promptTokenCount", "input_tokens", "inputTokens")
        )
        output_tokens = self._safe_int(
            self._node_get(usage, "candidates_token_count", "candidatesTokenCount", "output_tokens", "outputTokens")
        )
        return input_tokens, output_tokens

    def _format_google_sources_block(self, response) -> str:
        if not self.config.get("show_grounding_sources", True):
            return ""
        candidates = self._node_get(response, "candidates") or []
        candidate = candidates[0] if candidates else None
        if not candidate:
            return ""
        blocks = []
        grounding = self._node_get(candidate, "grounding_metadata", "groundingMetadata")
        if grounding:
            queries = self._node_get(grounding, "web_search_queries", "webSearchQueries") or []
            chunks = self._node_get(grounding, "grounding_chunks", "groundingChunks") or []
            sources = []
            for chunk in chunks:
                web = self._node_get(chunk, "web") or {}
                uri = str(self._node_get(web, "uri") or "").strip()
                title = str(self._node_get(web, "title") or urlparse(uri).netloc or "source").strip()
                if uri and not any(item[1] == uri for item in sources):
                    sources.append((title, uri))
                if len(sources) >= 6:
                    break
            if sources:
                lines = ["<b>Источники:</b>"]
                for idx, (title, uri) in enumerate(sources, 1):
                    lines.append(f"{idx}. {title} - {uri}")
                blocks.append("\n".join(lines))
            if queries:
                query_text = ", ".join(str(q) for q in queries[:4] if q)
                if query_text:
                    blocks.append(f"<b>Поиск:</b> {query_text}")
        url_meta = self._node_get(candidate, "url_context_metadata", "urlContextMetadata")
        url_items = self._node_get(url_meta, "url_metadata", "urlMetadata") if url_meta else None
        if url_items:
            urls = []
            for item in url_items:
                retrieved_url = str(self._node_get(item, "retrieved_url", "retrievedUrl", "url") or "").strip()
                status = str(self._node_get(item, "url_retrieval_status", "urlRetrievalStatus", "status") or "").strip()
                if retrieved_url and retrieved_url not in urls:
                    urls.append(f"{retrieved_url}" + (f" ({status})" if status else ""))
                if len(urls) >= 5:
                    break
            if urls:
                blocks.append("<b>URL Context:</b>\n" + "\n".join(f"• {u}" for u in urls))
        return "\n\n".join(blocks)

    def _split_google_parts(self, response) -> tuple[list[str], list[str], list[str]]:
        candidates = self._node_get(response, "candidates") or []
        candidate = candidates[0] if candidates else None
        content = self._node_get(candidate, "content") if candidate else None
        parts = self._node_get(content, "parts") or []
        answer_parts: list[str] = []
        thought_parts: list[str] = []
        tool_parts: list[str] = []
        show_summaries = bool(self.config.get("show_thought_summaries", False))
        for part in parts:
            text = self._node_get(part, "text")
            if text:
                if self._node_get(part, "thought") is True:
                    thought_parts.append(str(text))
                else:
                    answer_parts.append(str(text))
            executable = self._node_get(part, "executable_code", "executableCode")
            if executable:
                code = self._node_get(executable, "code")
                language = self._node_get(executable, "language") or "python"
                if code and show_summaries:
                    tool_parts.append(f"<b>Code Execution ({language}):</b>\n```python\n{code}\n```")
            code_result = self._node_get(part, "code_execution_result", "codeExecutionResult")
            if code_result:
                output = self._node_get(code_result, "output")
                if output and show_summaries:
                    tool_parts.append(f"<b>Code Result:</b>\n```\n{output}\n```")
        return answer_parts, thought_parts, tool_parts

    def _extract_google_thought_texts(self, response) -> list[str]:
        return self._split_google_parts(response)[1]

    def _extract_google_response_text(self, response, *, record_thoughts: bool = True) -> str:
        answer_parts, thought_parts, tool_parts = self._split_google_parts(response)
        result_text = "".join(answer_parts)
        if not result_text:
            result_text = str(getattr(response, "text", "") or "")
        if record_thoughts and thought_parts:
            sink = _THINKING_SINK.get()
            if isinstance(sink, list):
                for t_txt in thought_parts:
                    t_clean = _scrub_secrets(str(t_txt or "").strip())[:60000]
                    if t_clean:
                        sink.append({"step": len(sink) + 1, "title": "анализ", "text": t_clean})
        if thought_parts and self.config.get("show_thought_summaries", False):
            result_text = "<b>Thought summary:</b>\n" + "\n\n".join(thought_parts) + ("\n\n" + result_text if result_text else "")
        if tool_parts and self.config.get("show_thought_summaries", False):
            result_text = (result_text + "\n\n" if result_text else "") + "\n\n".join(tool_parts)
        sources = self._format_google_sources_block(response)
        if sources:
            result_text = (result_text + "\n\n" if result_text else "") + sources
        return result_text

    def _clean_model_output_prefixes(self, text: str) -> str:
        text = str(text or "")
        text = re.sub(r"^\[System Info:.*?\]\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"^\[System info:.*?\]\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"^\[\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}\]\s*(?:Gemini:|Model:|Ассистент:|AI:)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"^\[\d{2}:\d{2}\]\s*(?:Gemini:|Model:|Ассистент:|AI:)?\s*", "", text, flags=re.IGNORECASE)
        return text.strip()

    async def _google_generate_content_once(
        self,
        gclient,
        target_model,
        contents,
        gen_config,
        *,
        stream: bool = False,
        on_chunk=None,
    ):
        if stream:
            stream_iter = None
            try:
                maybe = gclient.aio.models.generate_content_stream(
                    model=target_model, contents=contents, config=gen_config
                )
                stream_iter = await maybe if asyncio.iscoroutine(maybe) else maybe
            except AttributeError:
                stream = False
            else:
                aggregated_text_parts: list = []
                raw_thought_buf = ""
                raw_prior = (
                    list(on_chunk.state.get("thinking_steps") or [])
                    if isinstance(getattr(on_chunk, "state", None), dict)
                    else []
                )
                if not raw_prior:
                    cur_sink = _THINKING_SINK.get()
                    if isinstance(cur_sink, list):
                        raw_prior = list(cur_sink)
                prior_thinking = [dict(s) for s in raw_prior if isinstance(s, dict)]
                tokens_in_last = 0
                tokens_out_last = 0
                started_at = time.time()
                final_response = None
                async for chunk in stream_iter:
                    final_response = chunk
                    t_in, t_out = self._extract_google_usage_tokens(chunk)
                    tokens_in_last = t_in or tokens_in_last
                    tokens_out_last = t_out or tokens_out_last
                    if callable(on_chunk) and isinstance(getattr(on_chunk, "state", None), dict):
                        if tokens_in_last:
                            on_chunk.state["input_tokens"] = max(int(on_chunk.state.get("input_tokens") or 0), int(tokens_in_last))
                        if tokens_out_last:
                            on_chunk.state["output_tokens"] = max(int(on_chunk.state.get("output_tokens") or 0), int(tokens_out_last))
                    chunk_thoughts = self._extract_google_thought_texts(chunk)
                    if chunk_thoughts and len(raw_thought_buf) < 240000:
                        raw_thought_buf = (raw_thought_buf + "".join(chunk_thoughts))[:240000]
                        scrubbed_th = _scrub_secrets(raw_thought_buf)[:60000].strip()
                        if scrubbed_th:
                            merged_th = [dict(s) for s in prior_thinking]
                            merged_th.append({"step": len(merged_th) + 1, "title": "анализ", "text": scrubbed_th})
                            t_sink = _THINKING_SINK.get()
                            if isinstance(t_sink, list):
                                t_sink[:] = list(merged_th)
                            if isinstance(getattr(on_chunk, "state", None), dict):
                                on_chunk.state["thinking_steps"] = merged_th
                                _runner = on_chunk.state.get("_runner")
                                if callable(_runner):
                                    with contextlib.suppress(Exception):
                                        await _runner()
                    chunk_text = self._extract_google_response_text(chunk, record_thoughts=False)
                    if chunk_text:
                        aggregated_text_parts.append(chunk_text)
                        if callable(on_chunk):
                            try:
                                maybe_coro = on_chunk(
                                    "".join(aggregated_text_parts), time.time() - started_at
                                )
                                if asyncio.iscoroutine(maybe_coro):
                                    await maybe_coro
                            except Exception:
                                pass
                full_text = "".join(aggregated_text_parts).strip()
                if not full_text and final_response is not None:
                    full_text = self._extract_google_response_text(final_response, record_thoughts=not raw_thought_buf)
                if not full_text:
                    raise ValueError("Empty response")
                full_text = self._clean_model_output_prefixes(full_text)
                return full_text, tokens_in_last, tokens_out_last

        response = await gclient.aio.models.generate_content(
            model=target_model,
            contents=contents,
            config=gen_config,
        )
        result_text = self._extract_google_response_text(response)
        if not result_text:
            prompt_feedback = self._node_get(response, "prompt_feedback", "promptFeedback")
            block_reason = self._node_get(prompt_feedback, "block_reason", "blockReason") if prompt_feedback else None
            candidates = self._node_get(response, "candidates") or []
            finish = ""
            if candidates:
                finish = str(
                    self._node_get(candidates[0], "finish_reason", "finishReason") or ""
                ).strip()
            diagnostic = []
            if block_reason:
                diagnostic.append(f"block_reason={block_reason}")
            if finish and finish.upper() not in {"STOP", "MAX_TOKENS", ""}:
                diagnostic.append(f"finish_reason={finish}")
            detail = "; ".join(diagnostic)
            raise ValueError(f"Empty response{(' (' + detail + ')') if detail else ''}")
        result_text = self._clean_model_output_prefixes(result_text)
        tokens_in, tokens_out = self._extract_google_usage_tokens(response)
        return result_text, tokens_in, tokens_out

    async def _google_generate_text_ephemeral(
        self,
        model_name: str,
        prompt: str = "",
        parts: list = None,
        system_instruction: str = None,
        temperature: float = None,
        use_url_context: bool = False,
        *,
        bridge_chat_id=None,
        on_step=None,
        trace_out: list = None,
        on_chunk=None,
    ) -> str:
        model_name = str(model_name or "").strip() or self._provider_default_model("google")
        request_text = str(prompt or "").strip()
        request_parts = []
        fallback_images = []
        fallback_texts = []
        for part in parts or []:
            text = getattr(part, "text", None)
            inline_data = getattr(part, "inline_data", None)
            if text:
                text = str(text)
                fallback_texts.append(text)
                if types:
                    request_parts.append(types.Part(text=text))
                continue
            if not inline_data:
                continue
            mime_type = str(getattr(inline_data, "mime_type", "") or "")
            data = getattr(inline_data, "data", None)
            if not data:
                continue
            if types:
                request_parts.append(
                    types.Part(inline_data=types.Blob(mime_type=mime_type or "application/octet-stream", data=data))
                )
            if mime_type.startswith("image/"):
                fallback_images.append(data)
        if request_text and (not fallback_texts or request_text not in "\n".join(fallback_texts)):
            fallback_texts.insert(0, request_text)
            if types:
                request_parts.insert(0, types.Part(text=request_text))
        if GOOGLE_AVAILABLE and genai and types:
            keys = self._get_sorted_keys()
            if not keys:
                raise ValueError("Нет доступных API ключей")
            if not request_parts and request_text:
                request_parts = [types.Part(text=request_text)]
            if request_parts:
                contents = [types.Content(role="user", parts=request_parts)]
                tools, _labels = self._build_google_tools(
                    use_url_context=use_url_context,
                    request_text=request_text or "\n".join(fallback_texts),
                )
                thinking_config = self._gemini_thinking_config(model_name)
                gen_config = self._google_generate_config(
                    temperature=self._temperature_for("google") if temperature is None else temperature,
                    system_instruction=system_instruction,
                    tools=tools,
                    thinking_config=thinking_config,
                )
                proxy_config = self._get_proxy_config()
                last_error = None
                for api_key in keys:
                    try:
                        http_opts = self._google_http_options(proxy_config)
                        gclient = genai.Client(api_key=api_key, http_options=http_opts)
                        if bridge_chat_id is not None:
                            result_text, t_in, t_out, b_trace = await self._bridge_google_loop(
                                gclient, model_name, contents, gen_config, bridge_chat_id, request_text, on_step=on_step,
                            )
                            if trace_out is not None:
                                trace_out[:] = list(b_trace or [])
                        else:
                            result_text, t_in, t_out = await self._google_generate_content_once(
                                gclient, model_name, contents, gen_config,
                                stream=on_chunk is not None, on_chunk=on_chunk,
                            )
                        sink = _USAGE_SINK.get()
                        if sink is not None:
                            sink.append({"input_tokens": int(t_in or 0), "output_tokens": int(t_out or 0)})
                        return result_text
                    except Exception as e:
                        err_str = str(e).lower()
                        last_error = e
                        if any(x in err_str for x in ["quota", "exhausted", "429"]):
                            self._set_key_cooldown(api_key, self._extract_retry_delay_seconds(str(e), 3600))
                            continue
                        if any(x in err_str for x in ["permission_denied", "client application", "api key not valid", "api_key_invalid"]) and "model" not in err_str:
                            self._set_key_cooldown(api_key, 86400 * 365)
                            continue
                        if any(x in err_str for x in ["500", "503", "internal", "unavailable", "timeout"]):
                            continue
                        raise
                raise last_error or RuntimeError("Google generation failed")
        rest_prompt = request_text or "\n".join(text for text in fallback_texts if text).strip()
        if not rest_prompt and not fallback_images:
            raise ValueError("Нет текста или поддерживаемого медиа для Google-запроса")
        response = await self._call_google_rest(model_name, rest_prompt, input_imgs=fallback_images or None)
        error_message = self._node_get(response, "error", "message")
        if error_message:
            raise ValueError(str(error_message))
        result_text = self._clean_model_output_prefixes(self._extract_google_response_text(response))
        if not result_text:
            raise ValueError("Empty response")
        return result_text
