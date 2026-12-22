"""Заголовок и подвал ответа."""

import re
import io
import json
import html
from heroku import utils
from pathlib import Path
from gnx.ui import placeholders as gnx_placeholders
from ..base import GENERATED_FILE_RE, _scrub_secrets, _scrub_secrets_deep, logger


class UiResponseMixin:
    def _normalize_provider_name(self, provider: str = None) -> str:
        provider = str(provider or self.config["provider"] or "google").strip().lower()
        return {
            "gemini": "google", "chatgpt": "openai", "hf": "huggingface",
            "claude": "anthropic", "grok": "xai", "x.ai": "xai",
            "pplx": "perplexity", "sonar": "perplexity",
            "antigravity": "agy", "agy_cli": "agy",
            "orch": "orchestrator", "orchestrator": "orchestrator",
        }.get(provider, provider)

    def _provider_spec(self, provider: str = None) -> dict:
        return self.PROVIDER_SPECS.get(self._normalize_provider_name(provider), {})

    def _provider_label(self, provider: str = None) -> str:
        provider = self._normalize_provider_name(provider)
        return self._provider_spec(provider).get("label") or provider.capitalize()

    def _provider_response_style(self, provider: str = None) -> dict:
        provider = self._normalize_provider_name(provider)
        styles = {
            "google": {"icon": "✨", "request": "💬", "response": "Gemini", "file": "gemini"},
            "agy": {"icon": "🛸", "request": "💬", "response": "Antigravity", "file": "agy"},
            "antigravity": {"icon": "🛸", "request": "💬", "response": "Antigravity", "file": "agy"},
            "openai": {"icon": "🧠", "request": "💬", "response": "OpenAI", "file": "openai"},
            "openrouter": {"icon": "🛰", "request": "💬", "response": "OpenRouter", "file": "openrouter"},
            "deepseek": {"icon": "🔷", "request": "💬", "response": "DeepSeek", "file": "deepseek"},
            "anthropic": {"icon": "🪶", "request": "💬", "response": "Anthropic", "file": "anthropic"},
            "huggingface": {"icon": "🤗", "request": "💬", "response": "Hugging Face", "file": "huggingface"},
            "qwen": {"icon": "🌪", "request": "💬", "response": "Qwen", "file": "qwen"},
            "perplexity": {"icon": "🔎", "request": "💬", "response": "Perplexity", "file": "perplexity"},
            "groq": {"icon": "⚡", "request": "💬", "response": "Groq", "file": "groq"},
            "xai": {"icon": "🚀", "request": "💬", "response": "xAI", "file": "xai"},
            "nvidia": {"icon": "🟢", "request": "💬", "response": "NVIDIA", "file": "nvidia"},
            "cohere": {"icon": "🫧", "request": "💬", "response": "Cohere", "file": "cohere"},
            "custom": {"icon": "🧩", "request": "💬", "response": "Custom", "file": "custom"},
            "claude_code": {"icon": "🖥", "request": "💬", "response": "Claude Code", "file": "claude_code"},
            "opencode": {"icon": "🖥", "request": "💬", "response": "OpenCode", "file": "opencode"},
            "codex": {"icon": "🖥", "request": "💬", "response": "Codex", "file": "codex"},
            "gh_copilot": {"icon": "🖥", "request": "💬", "response": "GitHub Copilot", "file": "copilot"},
            "qwen_cli": {"icon": "🖥", "request": "💬", "response": "Qwen Code", "file": "qwen_cli"},
            "orchestrator": {"icon": "🎭", "request": "💬", "response": "Orchestrator", "file": "orchestrator"},
        }
        fallback = {"icon": "✨", "request": "💬", "response": self._provider_label(provider), "file": provider or "response"}
        return {**fallback, **styles.get(provider, {})}

    def _request_label_html(self, provider: str = None) -> str:
        style = self._provider_response_style(provider)
        if self._is_minimal_layout():
            return "<b>Prompt:</b>"
        if self._user_is_premium():
            return '<tg-emoji emoji-id="5116468787377341336">💬</tg-emoji> <b>Prompt:</b>'
        if self._ui_theme_mode() == "ascii":
            return "▸ <b>Prompt:</b>"
        return f"{style['request']} <b>Prompt:</b>"

    def _response_label_html(self, provider: str = None, search_icon: str = "") -> str:
        style = self._provider_response_style(provider)
        if self._is_minimal_layout():
            web_suffix = " <i>· web</i>" if "🌐" in (search_icon or "") else ""
            return f"<b>Answer:</b>{web_suffix}"
        if self._user_is_premium():
            search_icon_formatted = self._apply_ui_theme_text(search_icon) if search_icon else ""
            return f'<tg-emoji emoji-id="5409076727341154520">⚙️</tg-emoji>{search_icon_formatted} <b>Answer:</b>'
        if self._ui_theme_mode() == "ascii":
            s_icon = self._apply_ui_theme_text(search_icon) if search_icon else ""
            return f"◈{s_icon} <b>Answer:</b>"
        return f"{style['icon']}{search_icon} <b>Answer:</b>"

    def _response_mode_label(self, provider: str = None, model: str = None) -> str:
        provider = self._normalize_provider_name(provider)
        model_str = str(model or "").strip().lower()

        match = re.search(r"-(low|medium|high|xhigh|max|minimal|none)$", model_str)
        if match:
            return match.group(1).lower()
        if model_str.endswith("-thinking") or ":thinking" in model_str:
            return "thinking"

        if provider in {"agy", "antigravity"}:
            eff = str(self.config.get("agy_reasoning_effort") or "default").strip().lower()
            if eff and eff != "default":
                return eff
        elif provider in {"claude_code", "claudecli"}:
            eff = str(self.config.get("claude_code_reasoning_effort") or "default").strip().lower()
            if eff and eff != "default":
                return eff
        elif provider == "google":
            thinking = str(self.config.get("thinking_effort") or "default").strip().lower()
            if thinking and thinking != "default":
                return thinking

        global_thinking = str(self.config.get("thinking_effort") or "default").strip().lower()
        if global_thinking and global_thinking != "default":
            return global_thinking

        return ""

    def _tool_trace_count(self, tool_trace) -> int:
        return sum(
            1 for item in (tool_trace or [])
            if isinstance(item, dict) and item.get("cycle") != "cli"
        )

    def _response_title_html(
        self,
        provider: str,
        model: str,
        elapsed: float,
        *,
        input_tokens: int = 0,
        output_tokens: int = 0,
        attempt: int = 1,
        tool_count: int = 0,
        memory_hint: str = "",
        is_live: bool = False,
    ) -> str:
        input_tokens = int(input_tokens or 0)
        output_tokens = int(output_tokens or 0)
        attempt = int(attempt or 1)
        tool_count = int(tool_count or 0)

        style = self._provider_response_style(provider)
        provider_raw = str(provider or "google").strip()
        provider_label = utils.escape_html(self._provider_label(provider))
        model_label = utils.escape_html(str(model or self._provider_default_model(provider)))
        mode_label = utils.escape_html(self._response_mode_label(provider, model))

        theme_mode = self._ui_theme_mode()
        is_premium = self._user_is_premium()

        if is_premium:
            icon = f'<tg-emoji emoji-id="5330529399064266580">{style["icon"]}</tg-emoji>'
        elif theme_mode == "ascii":
            icon = "◈"
        else:
            icon = style["icon"]

        default_divider = " ▬▬▬▬▬▬▬▬▬ ◤◢ ▬▬▬▬▬▬▬▬▬"
        raw_div_cfg = self.config.get("response_divider", default_divider)
        div_cfg = "" if raw_div_cfg is None else str(raw_div_cfg)

        try:
            uptime_val = utils.formatted_uptime() if hasattr(utils, "formatted_uptime") else ""
        except Exception:
            uptime_val = ""

        custom_tpl = str(self.config.get("response_header_template") or "").strip()
        if gnx_placeholders:
            tpl_vars = gnx_placeholders.build_header_variables(
                icon=icon,
                title=utils.escape_html(style["response"]),
                provider=utils.escape_html(provider_raw),
                provider_label=provider_label,
                model=model_label,
                elapsed=elapsed,
                uptime=str(uptime_val),
                mode=mode_label,
                attempt=attempt,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                tool_count=tool_count,
                memory_hint=str(memory_hint or ""),
                divider="",
                ping_ms=getattr(self, "_cached_tg_ping_ms", None),
                extra=getattr(self, "_cached_custom_placeholders", None),
            )
        else:
            total_tokens = input_tokens + output_tokens
            tpl_vars = {
                "icon": icon,
                "title": utils.escape_html(style["response"]),
                "response": utils.escape_html(style["response"]),
                "provider": utils.escape_html(provider_raw),
                "provider_name": provider_label,
                "provider_label": provider_label,
                "model": model_label,
                "elapsed": str(elapsed),
                "time": str(elapsed),
                "elapsed_str": f"{elapsed}с",
                "ping": str(round(float(elapsed or 0.0) * 1000.0, 1)),
                "uptime": str(uptime_val),
                "mode": mode_label,
                "profile": mode_label,
                "attempt": str(attempt),
                "in_tokens": str(input_tokens),
                "tok_in": str(input_tokens),
                "out_tokens": str(output_tokens),
                "tok_out": str(output_tokens),
                "total_tokens": str(total_tokens),
                "tokens": str(total_tokens),
                "tools": str(tool_count),
                "memory": str(memory_hint or ""),
                "divider": "",
            }

        if is_live or not div_cfg.strip():
            divider_rendered = ""
        else:
            divider_rendered = self._render_header_template(div_cfg, tpl_vars, is_live=False)
        tpl_vars["divider"] = divider_rendered

        if custom_tpl:
            rendered_custom = self._render_header_template(custom_tpl, tpl_vars, is_live=is_live)
            return self._apply_ui_theme_text(rendered_custom)

        if theme_mode == "minimal":
            live_ic = self._ui_icon("wait", "~") if is_live else self._ui_icon("spark", "✦")
            m_bits = [f"{live_ic} <code>{model_label}</code>"]
            if self.config.get("show_timing", True):
                m_bits.append(f"{elapsed}с")
            if mode_label:
                m_bits.append(mode_label)
            if memory_hint:
                m_bits.append(utils.escape_html(memory_hint))
            if self.config.get("show_tokens", True) and (input_tokens or output_tokens):
                tot = input_tokens + output_tokens
                tok_s = f"{tot / 1000.0:.1f}k tok" if tot >= 1000 else f"{tot} tok"
                m_bits.append(tok_s)
            if attempt > 1:
                m_bits.append(f"#{attempt}")
            return self._apply_ui_theme_text(" · ".join(m_bits))

        bits = [f"{icon} <i>{utils.escape_html(style['response'])}</i>"]
        if self.config.get("show_timing", True):
            bits.append(f"<b>{elapsed}с</b>")
        bits.append(f"<code>{provider_label}/{model_label}</code>")

        if mode_label:
            if is_premium:
                bits.append(f"<b><i>thinking</i></b>: <i>{mode_label}</i>")
            else:
                bits.append(f"<i>thinking</i>: <i>{mode_label}</i>")

        if attempt > 1:
            bits.append(f"<i>{attempt}-я попытка</i>")

        title = " | ".join(bits)

        has_metrics = bool(self.config.get("show_tokens", True) and (input_tokens or output_tokens or tool_count))
        if has_metrics:
            total_tokens = input_tokens + output_tokens
            div_block = f"\n{divider_rendered}\n" if divider_rendered else "\n"
            if is_premium:
                title += (
                    div_block
                    + f'<tg-emoji emoji-id="5283232570660634549">🪙</tg-emoji> <b>in</b> {input_tokens} | '
                    + f"<b>out</b> {output_tokens} | "
                    + f"<b>total</b> {total_tokens} | "
                    + f"<b>tool use</b> <code>{tool_count}</code>"
                )
            elif theme_mode == "ascii":
                title += (
                    div_block
                    + f"▸ <b>in</b> {input_tokens} | "
                    + f"<b>out</b> {output_tokens} | "
                    + f"<b>total</b> {total_tokens} | "
                    + f"<b>tool use</b> <code>{tool_count}</code>"
                )
            else:
                title += (
                    div_block
                    + f"🪙 <b>in</b> {input_tokens} | "
                    + f"<b>out</b> {output_tokens} | "
                    + f"<b>total</b> {total_tokens} | "
                    + f"<b>tool use</b> <code>{tool_count}</code>"
                )
        elif not is_live and divider_rendered and div_cfg.strip() != default_divider.strip():
            title += f"\n{divider_rendered}"
        return self._apply_ui_theme_text(title)

    def _format_tool_trace_html(self, tool_trace, live: bool = False, provider: str = "") -> str:
        if not tool_trace or not self.config.get("show_agent_log", True):
            return ""
        theme_mode = self._ui_theme_mode()
        is_premium = self._user_is_premium()
        if theme_mode == "minimal":
            ok_icon = "✓"
            warn_icon = "!"
            loading_icon = "~"
        elif is_premium:
            ok_icon = '<tg-emoji emoji-id="5123248930124989216">✅</tg-emoji>'
            warn_icon = '<tg-emoji emoji-id="5350477112677515642">⚠️</tg-emoji>'
            loading_icon = '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji>'
        elif theme_mode == "ascii":
            ok_icon = "✓"
            warn_icon = "!"
            loading_icon = "~"
        else:
            ok_icon = "✅"
            warn_icon = "⚠️"
            loading_icon = "⏳"

        lines = []
        for item in tool_trace[-self._TRACE_LINES.get(str(provider or ""), 6):]:
            if not isinstance(item, dict):
                continue
            if theme_mode == "minimal" and item.get("cycle") == "cli":
                continue
            cycle = item.get("cycle")
            action = str(item.get("action") or item.get("status") or item.get("note") or "tool").strip()
            status = str(item.get("status") or item.get("note") or "").strip().lower()
            preview = str(item.get("preview") or item.get("error") or item.get("elapsed") or "").strip()
            if status in {"running", "executing", "thinking", "pending", "in_progress"}:
                marker = loading_icon
            elif status in {"success", "ok"}:
                marker = ok_icon
            elif status in {"error", "unknown", "timeout", "api_error", "dedup_skip"}:
                marker = warn_icon
            else:
                marker = "•"

            action_clean = re.sub(r'</?[a-zA-Z][a-zA-Z0-9:_-]*(?:\s+[^>]*)?>', '', html.unescape(str(action or ""))).strip() or "tool"
            action_code = utils.escape_html(_scrub_secrets(action_clean))

            cycle_str = ""
            if cycle is not None:
                c_text = re.sub(r'</?[a-zA-Z][a-zA-Z0-9:_-]*(?:\s+[^>]*)?>', '', html.unescape(str(cycle))).strip()
                if c_text and c_text.lower() != "none":
                    cycle_str = f" {utils.escape_html(c_text)}:"

            line = f"{marker}{cycle_str} <code>{action_code}</code>"
            if preview:
                preview_clean = re.sub(r'</?[a-zA-Z][a-zA-Z0-9:_-]*(?:\s+[^>]*)?>', '', html.unescape(str(preview))).strip()
                preview_text = utils.escape_html(_scrub_secrets(preview_clean)[:180])
                if preview_text:
                    line += f" - {preview_text}"
            lines.append(line)
        if not lines:
            return ""
        if theme_mode == "minimal":
            header = f"~ <b>tools ({len(lines)})</b>" if live else f"<b>tools ({len(lines)})</b>"
        else:
            header = "<b>Agent Log</b>"
        return f"<blockquote expandable=\"true\">{header}\n" + "\n".join(lines) + "</blockquote>"

    def _safe_generated_filename(self, filename: str, fallback: str = "generated.txt") -> str:
        name = str(filename or "").strip() or fallback
        name = re.sub(r"[^\w.\-]+", "_", name, flags=re.UNICODE).strip("._")
        if not name:
            name = fallback
        if "." not in name:
            suffix = Path(fallback).suffix or ".txt"
            name += suffix
        return name[:96]

    def _extract_generated_file(self, answer: str, fallback_name: str = "generated.txt") -> tuple[str, str]:
        match = GENERATED_FILE_RE.search(answer or "")
        if match:
            return self._safe_generated_filename(match.group(1), fallback_name), match.group(2).strip("\n")
        fence = re.search(r"```([A-Za-z0-9_+.-]*)\n(.*?)```", answer or "", re.DOTALL)
        if fence:
            lang = (fence.group(1) or "").lower()
            ext = {
                "python": ".py", "py": ".py", "javascript": ".js", "js": ".js", "typescript": ".ts", "ts": ".ts",
                "html": ".html", "css": ".css", "json": ".json", "yaml": ".yaml", "yml": ".yml", "bash": ".sh",
                "sh": ".sh", "sql": ".sql", "md": ".md", "markdown": ".md",
            }.get(lang, Path(fallback_name).suffix or ".txt")
            return self._safe_generated_filename("generated" + ext, fallback_name), fence.group(2).strip("\n")
        return self._safe_generated_filename(fallback_name), (answer or "").strip()

    async def _send_answer_file(
        self,
        target_entity,
        provider: str,
        model: str,
        prompt: str,
        answer: str,
        *,
        reply_to: int = None,
        title_html: str = "",
        tool_trace=None,
        fallback_name: str = "response.txt",
    ):
        style = self._provider_response_style(provider)
        file_name = self._safe_generated_filename(fallback_name)
        content = (answer or "").strip()
        if tool_trace:
            tool_lines = []
            for item in tool_trace[-8:]:
                if not isinstance(item, dict):
                    continue
                tool_lines.append(_scrub_secrets(json.dumps(_scrub_secrets_deep(item), ensure_ascii=False)))
            if tool_lines:
                content += "\n\n# Agent Log\n" + "\n".join(tool_lines)
        file_buf = io.BytesIO(content.encode("utf-8"))
        file_buf.name = file_name
        raw_caption = title_html or f"{style['icon']} <b>{utils.escape_html(self._provider_label(provider))}</b> · <code>{utils.escape_html(str(model))}</code>"
        raw_caption += "\n<b>Ответ слишком длинный, отправляю файлом.</b>"
        caption = self._normalize_tg_emoji(raw_caption)
        if hasattr(self, "_is_bot_pm_chat"):
            is_bot_pm = self._is_bot_pm_chat(target_entity)
        else:
            bot_id = getattr(getattr(self, "inline", None), "bot_id", None)
            is_bot_pm = False
            if isinstance(bot_id, int) and bot_id > 0:
                cand = target_entity
                if hasattr(cand, "user_id") and getattr(cand, "user_id", None) is not None:
                    cand = cand.user_id
                elif not isinstance(cand, (int, str)) and hasattr(cand, "id") and getattr(cand, "id", None) is not None:
                    cand = cand.id
                try:
                    is_bot_pm = int(cand) == bot_id
                except (TypeError, ValueError):
                    is_bot_pm = False
        if is_bot_pm:
            bot_client = getattr(getattr(getattr(self, "inline", None), "bot", None), "client", None)
            owner_id = getattr(self, "tg_id", None)
            if bot_client is not None and isinstance(owner_id, int) and owner_id > 0 and hasattr(bot_client, "send_file"):
                await bot_client.send_file(owner_id, file_buf, caption=caption)
                return
            logger.warning("answer file: skipping bot PM send without bot client to avoid self-trigger loop")
            return
        await self.client.send_file(target_entity, file_buf, caption=caption, reply_to=reply_to)

    def _compose_response_html(
        self,
        *,
        provider: str,
        model: str,
        request_text: str,
        result_text: str,
        mem_indicator: str,
        elapsed: float,
        input_tokens: int = 0,
        output_tokens: int = 0,
        attempt: int = 1,
        search_icon: str = "",
        tool_trace=None,
        live: bool = False,
        streaming: bool = False,
    ) -> str:
        is_live_or_streaming = live or streaming or ("⌛" in (search_icon or ""))
        title_html = self._response_title_html(
            provider,
            model,
            elapsed,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            attempt=attempt,
            tool_count=self._tool_trace_count(tool_trace),
            memory_hint=re.sub(r'<[^>]+>', '', str(mem_indicator or '')).strip(),
            is_live=is_live_or_streaming,
        )

        theme_mode = self._ui_theme_mode()
        is_premium = self._user_is_premium()
        result_text = self._sanitize_raw_action_leak(result_text)
        response_html = self._markdown_to_html(result_text)

        if theme_mode == "minimal" and not str(self.config.get("response_header_template") or "").strip():
            question_html = f"<blockquote expandable='true'>{self._prompt_quote_html(str(request_text or '')[:1800])}</blockquote>"
            formatted_body = self._format_response_with_smart_separation(
                response_html,
                use_quotes=True,
                expandable=not is_live_or_streaming,
            )
            tool_html = self._format_tool_trace_html(tool_trace, live=live, provider=provider)
            parts = [
                title_html,
                "",
                self._request_label_html(provider),
                question_html,
                "",
                self._response_label_html(provider, search_icon=search_icon),
                formatted_body,
            ]
            if tool_html:
                parts.extend(["", tool_html])
            text = "\n".join(part for part in parts if part is not None)
            return self._normalize_tg_emoji(text)

        if is_premium and theme_mode != "minimal":
            if "tg-emoji" not in mem_indicator:
                mem_indicator = mem_indicator.replace('🧠', '<tg-emoji emoji-id="5116599934203724812">🧠</tg-emoji>')
                mem_indicator = mem_indicator.replace('🌍', '<tg-emoji emoji-id="5776233299424843260">🌍</tg-emoji>')
                mem_indicator = mem_indicator.replace('🔒', '<tg-emoji emoji-id="5409282701087769434">🔒</tg-emoji>')
                mem_indicator = mem_indicator.replace('🔓', '<tg-emoji emoji-id="5409282701087769434">🔓</tg-emoji>')
                mem_indicator = mem_indicator.replace('🪟', '<tg-emoji emoji-id="5409282701087769434">🔒</tg-emoji>')
                mem_indicator = mem_indicator.replace('📝', '<tg-emoji emoji-id="5352957447701047124">📝</tg-emoji>')
                mem_indicator = mem_indicator.replace('GLOBAL', '<b><i>GLOBAL</i></b>')
        else:
            mem_indicator = mem_indicator.replace('🪟', '🔒')
            mem_indicator = self._apply_ui_theme_text(mem_indicator)

        question_html = f"<blockquote expandable='true'>{self._prompt_quote_html(str(request_text or '')[:1800])}</blockquote>"
        formatted_body = self._format_response_with_smart_separation(
            response_html,
            use_quotes=True,
            expandable=not is_live_or_streaming,
        )
            
        tool_html = self._format_tool_trace_html(tool_trace, live=live, provider=provider)
        parts = [
            title_html,
            mem_indicator,
            "",
            self._request_label_html(provider),
            question_html,
            "",
            self._response_label_html(provider, search_icon=search_icon),
            formatted_body,
        ]
        if tool_html:
            parts.extend(["", tool_html])
        text = "\n".join(part for part in parts if part is not None)
        return self._normalize_tg_emoji(text)
