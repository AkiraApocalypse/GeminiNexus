"""Rich-сообщения."""

import re
import html
import time
import random
import contextlib
from heroku import utils
from herokutl.tl import functions as tl_functions
from gnx.ui import placeholders as gnx_placeholders, theme_engine as gnx_theme_engine
from ..base import logger


class UiRichMixin:
    async def _refresh_dynamic_placeholders(self, base_data: dict | None = None):
        tpl = str(self.config.get("response_header_template") or "").strip()
        div = str(self.config.get("response_divider") or "").strip()
        combined = f"{tpl}\n{div}"
        if "{" not in combined:
            return
        if "{ping}" in combined:
            now = time.monotonic()
            last_ts = float(getattr(self, "_cached_tg_ping_ts", 0.0) or 0.0)
            if (now - last_ts) >= 20.0 and hasattr(self, "client") and self.client:
                try:
                    t0 = time.perf_counter_ns()
                    if hasattr(tl_functions, "PingRequest"):
                        await self.client(tl_functions.PingRequest(ping_id=random.randint(0, 2**31 - 1)))
                    else:
                        await self.client.get_me()
                    self._cached_tg_ping_ms = (time.perf_counter_ns() - t0) / 10**6
                    self._cached_tg_ping_ts = now
                except Exception:
                    pass
        if gnx_placeholders:
            resolved = await gnx_placeholders.resolve_heroku_placeholders(combined, base_data or {})
            if resolved:
                self._cached_custom_placeholders = resolved

    @staticmethod
    def _rich_blocks_from_tg_html(html_text: str) -> str:
        out = []
        pieces = re.split(r"(<blockquote\b[^>]*>.*?</blockquote>)", str(html_text or ""), flags=re.S | re.I)
        for piece in pieces:
            if not piece or not piece.strip():
                continue
            quote = re.match(r"<blockquote\b([^>]*)>(.*)</blockquote>$", piece.strip(), flags=re.S | re.I)
            if quote:
                attrs, inner = quote.groups()
                tag = "<blockquote expandable>" if "expandable" in attrs.lower() else "<blockquote>"
                inner = "<br>".join(line.rstrip() for line in inner.strip().split("\n"))
                if inner:
                    out.append(f"{tag}{inner}</blockquote>")
                continue
            for para in re.split(r"\n\s*\n", piece):
                lines = [line.rstrip() for line in para.strip("\n").split("\n")]
                body = "<br>".join(line for line in lines if line.strip())
                if body.strip():
                    out.append(f"<p>{body}</p>")
        return "\n\n".join(out)

    @staticmethod
    def _rich_unspace_title(title: str) -> str:
        words = re.split(r"\s{2,}|(\s[•·]\s)", str(title or ""))
        out = []
        for w in words:
            if not w:
                continue
            if w.strip() in {"•", "·"}:
                out.append(f" {w.strip()} ")
            elif re.fullmatch(r"(?:\S )+\S", w.strip()):
                out.append(w.strip().replace(" ", ""))
            else:
                out.append(w.strip())
        return "".join(out).strip() or str(title or "")

    @classmethod
    def _rich_panel_html(cls, html_text: str) -> str:
        out = []
        first = True
        pieces = re.split(r"(<blockquote\b[^>]*>.*?</blockquote>|<pre\b[^>]*>.*?</pre>)", str(html_text or ""),
                          flags=re.S | re.I)
        for piece in pieces:
            if not piece or not piece.strip():
                continue
            if re.match(r"\s*<blockquote\b", piece, flags=re.I):
                block = cls._rich_blocks_from_tg_html(piece)
                if block:
                    out.append(block)
                first = False
                continue
            if re.match(r"\s*<pre\b", piece, flags=re.I):
                out.append(piece.strip())
                first = False
                continue
            para, table = [], []

            def flush_para():
                if para:
                    out.append(f"<p>{'<br>'.join(para)}</p>")
                    para.clear()

            def flush_table():
                if len(table) >= 2:
                    rows = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in table)
                    out.append(f"<table>{rows}</table>")
                elif table:
                    para.extend(f"{k}: {v}" if k[:1] in "<" or not k[:1].isalnum() else f"• {k}: {v}" for k, v in table)
                table.clear()

            for raw in piece.split("\n"):
                line = raw.rstrip()
                frame = cls._RICH_FRAME_TOP_RE.match(line)
                if frame:
                    flush_table()
                    flush_para()
                    tag = "h3" if first else "h4"
                    first = False
                    out.append(f"<{tag}>{cls._rich_unspace_title(frame.group(1))}</{tag}>")
                    continue
                if cls._RICH_FRAME_SKIP_RE.match(line):
                    line = ""
                if not line.strip():
                    flush_table()
                    flush_para()
                    continue
                if first:
                    first = False
                    title = re.sub(r"</?b>", "", line.strip())
                    out.append(f"<h3>{title}</h3>")
                    continue
                kv = cls._RICH_KV_RE.match(line)
                if kv and "<a " not in kv.group(2):
                    flush_para()
                    icon = kv.group(1).strip()
                    icon = "" if icon in {"•", "·", "▸", "◦", "-", "–"} else icon + " "
                    table.append((icon + kv.group(2).strip(), kv.group(3).strip()))
                    continue
                flush_table()
                head = cls._RICH_HEAD_RE.match(line)
                if head:
                    flush_para()
                    out.append(f"<h4>{(head.group(1) or '')}{head.group(3).strip()}</h4>")
                    continue
                para.append(line)
            flush_table()
            flush_para()
        return "\n\n".join(out)

    def _rich_enabled(self) -> bool:
        return bool(self.config.get("rich_messages"))

    def _rich_buttons_html(self, rows, align: str = "", bare: bool = False) -> str:
        from html import escape as _attr

        rows = [list(row) for row in (rows or []) if row]
        if not rows:
            return ""
        with contextlib.suppress(Exception):
            self.inline.generate_markup(rows)
        with contextlib.suppress(Exception):
            rows = [list(r) for r in (self._theme_buttons(rows) or rows)]
        with contextlib.suppress(Exception):
            self.inline.generate_markup(rows)
        emoji_chars = {}
        with contextlib.suppress(Exception):
            try:
                import emoji as _emoji_lib

                def is_emoji(ch: str) -> bool:
                    found = _emoji_lib.emoji_list(ch)
                    return bool(found) and found[0]["match_start"] == 0 and not ch[found[0]["match_end"]:].strip("\ufe0f")
            except Exception:
                is_emoji = None
            for char, doc_id in gnx_theme_engine.BUTTON_EMOJI_ID_MAP.items():
                if is_emoji is None or is_emoji(char):
                    emoji_chars.setdefault(str(doc_id), char)
        out = []
        flat = []
        for row in rows:
            cells = []
            for btn in row:
                if not isinstance(btn, dict):
                    continue
                label = utils.escape_html(str(btn.get("text") or ""))
                emoji_id = str(btn.get("emoji_id") or "").strip()
                if emoji_id.isdigit():
                    label = f'<tg-emoji emoji-id="{emoji_id}">{emoji_chars.get(emoji_id, "⭐")}</tg-emoji> {label}'
                if "url" in btn:
                    attrs = f'type="url" url="{_attr(str(btn["url"]))}"'
                elif "_callback_data" in btn:
                    attrs = f'type="callback_data" data="{_attr(str(btn["_callback_data"]))}"'
                elif "_switch_query" in btn:
                    attrs = f'type="switch_inline_query_current_chat" query="{_attr(str(btn["_switch_query"]) + " ")}"'
                elif "data" in btn:
                    attrs = f'type="callback_data" data="{_attr(str(btn["data"]))}"'
                elif "copy" in btn:
                    attrs = f'type="copy_text" text="{_attr(str(btn["copy"]))}"'
                else:
                    continue
                style = str(btn.get("style") or "")
                if style in {"primary", "danger", "success"}:
                    attrs += f' style="{style}"'
                cells.append(f"<tg-button {attrs}>{label}</tg-button>")
            flat.extend(cells)
            if cells:
                row_open = f'<tg-button-row align="{align}">' if align in {"left", "center", "right"} else "<tg-button-row>"
                out.append(row_open + "".join(cells) + "</tg-button-row>")
        if bare:
            return " ".join(flat)
        return "\n\n".join(out)

    def _rich_register_unit_buttons(self, target, rows) -> None:
        with contextlib.suppress(Exception):
            unit = self.inline._units.get(getattr(target, "unit_id", None))
            if unit is not None and rows:
                unit["buttons"] = [list(r) for r in rows]

    @staticmethod
    def _rich_details(summary: str, lines) -> str:
        lines = [str(x) for x in (lines or []) if str(x or "").strip()]
        if not lines:
            return ""
        return f"<details><summary>{summary}</summary>\n\n<p>{'<br>'.join(lines)}</p>\n\n</details>"

    def _rich_icon(self, emoji_id: str, emoji: str) -> str:
        if self._is_ascii_layout():
            return self._apply_ui_theme_text(emoji)
        return self._normalize_tg_emoji(f'<tg-emoji emoji-id="{emoji_id}">{emoji}</tg-emoji>')

    def _rich_memory_details(self, mem_html: str) -> str:
        text = str(mem_html or "").strip()
        m = re.search(r"\[\s*(.*?)\s*\]\s*$", text, flags=re.S)
        inner = m.group(1) if m else text
        segments = [seg.strip() for seg in re.split(r"\s+·\s+", inner) if seg.strip()]
        if not segments:
            return ""
        lines = []
        for seg in segments:
            plain = re.sub(r"<[^>]+>", "", seg)
            if "GLOBAL" in plain.upper() and "/" in plain:
                what = "пары реплик в общей памяти"
            elif re.search(r"\d+/(\d+|∞)", plain):
                what = "пары реплик в памяти чата / лимит"
            elif "FULL" in plain.upper():
                what = "вся история без скользящего окна"
            elif "вручную" in plain or "man:" in plain:
                what = "скользящее окно, выбранное кнопкой «Окно поменьше»"
            elif "авто" in plain or "auto" in plain:
                what = "скользящее окно (подобрано автоматически)"
            elif re.search(r"\d+\s*-\s*\d+", plain):
                what = "выбранный диапазон пар"
            elif "🔒" in plain or "▪" in plain or "5409282701087769434" in seg or re.fullmatch(r"w\d+", plain.strip()):
                what = "лок скользящего окна (пар)"
            elif "📝" in plain or "✎" in plain or "5352957447701047124" in seg or re.fullmatch(r"n\d+", plain.strip()):
                what = "заметки ИИ"
            else:
                what = ""
            lines.append(f"{seg} - {what}" if what else seg)
        return self._rich_details(" · ".join(segments), lines)

    def _rich_prose_fences_to_quotes(self, body: str) -> str:
        def repl(m):
            lang, content = m.group(1), m.group(2)
            if not lang or lang.lower() in self._RICH_CODE_LANGS:
                return m.group(0)
            lines = [utils.escape_html(x) for x in content.strip("\n").split("\n")]
            return f"\n<blockquote><b>{utils.escape_html(lang)}</b><br>{'<br>'.join(lines)}</blockquote>\n"
        return re.sub(r"(?m)^```[ \t]*([^\s`]+)[ \t]*\n(.*?)\n```[ \t]*$", repl, body, flags=re.S)

    def _rich_ask_block(self, ask: dict) -> str:
        if not isinstance(ask, dict) or not ask.get("question"):
            return ""
        question = "<br>".join(utils.escape_html(line) for line in str(ask["question"]).split("\n"))
        hint = f"Жду ответа до {ask.get('minutes', 6)} мин."
        if ask.get("multiple"):
            hint += " Можно выбрать несколько, затем «✅ Готово»."
        if ask.get("allow_text"):
            prefix = utils.escape_html(self._safe_cmd_prefix())
            hint += f" Свой вариант - «✏️ Свой ответ» или <code>{prefix}gans текст</code> (с премиум-эмодзи)."
        parts = [f"<blockquote><b>❓ Модель спрашивает</b><br>{question}</blockquote>", f"<p><i>{hint}</i></p>"]
        buttons = self._rich_buttons_html(ask.get("rows"))
        if buttons:
            parts.append(buttons)
        return "\n\n".join(parts)

    _MODEL_BUTTON_TAG = re.compile(r"""(<tg-button\b(?:[^<>"']|"[^"]{0,1500}"|'[^']{0,1500}'){0,1500}>)|<tg-button""", re.I)
    _MODEL_BUTTON_ATTR = re.compile(r"""(?<![^\s"'<>/=])(?P<name>[^\s"'<>/=]+)(?P<eq>\s*=\s*)(?P<value>"[^"]*"|'[^']*'|[^\s>]+)""")

    @classmethod
    def _rich_tame_model_buttons(cls, body: str) -> str:
        if "<tg-button" not in body.lower():
            return body

        def attribute(match):
            if html.unescape(match.group("name")).strip().lower() == "data":
                return f'{match.group("name")}{match.group("eq")}"gemini:noop"'
            return match.group(0)

        def tame(match):
            if match.group(1) is None:
                return "&lt;" + match.group(0)[1:]
            return cls._MODEL_BUTTON_ATTR.sub(attribute, match.group(1))

        return cls._MODEL_BUTTON_TAG.sub(tame, body)

    _EMOJI_INNER_FORBIDDEN = re.compile(r"""[A-Za-z<>"'=&/\\]""")

    @classmethod
    def _rich_emoji_inner(cls, text: str) -> str:
        text = text or ""
        return "\u200b" if not text or cls._EMOJI_INNER_FORBIDDEN.search(text) else text

    def _compose_rich_markdown(self, *, provider, model, request_text, result_text, mem_indicator, elapsed,
                               input_tokens, output_tokens, attempt, search_icon="", tool_trace=None,
                               extra_html="", buttons=None, live=False, ask=None, inline_buttons=None, inline_place="blocks") -> str:
        body = self._rich_tame_model_buttons(str(result_text or "").replace("\r\n", "\n").strip())
        if not body and not live:
            return ""
        tools_used = self._tool_trace_count(tool_trace) if tool_trace else 0
        mem = str(mem_indicator or "").strip()
        if mem and self._is_ascii_layout():
            mem = self._apply_ui_theme_text(mem)
        try:
            title = self._response_title_html(
                provider, model, elapsed, attempt=attempt, is_live=live,
                input_tokens=0 if live else int(input_tokens or 0),
                output_tokens=0 if live else int(output_tokens or 0),
                tool_count=0 if live else tools_used,
                memory_hint=re.sub(r"<[^>]+>", "", mem).strip() if self._is_minimal_layout() else "",
            )
        except Exception:
            logger.debug("rich: title failed", exc_info=True)
            return ""
        title_lines = [ln for ln in str(title).split("\n") if ln.strip()]
        title = " | ".join(
            ln.strip() for ln in title_lines
            if not re.fullmatch(r"[\s▬◤◢━─═—\-_~·.]+", re.sub(r"<[^>]+>", "", ln))
        )
        if search_icon:
            title += f" {search_icon}"
        if live:
            title += " " + self._rich_icon("5332688668102525212", "⌛")
        if not live and int(attempt or 1) > 1:
            title += f" | попытка {int(attempt)}"
        title_button = ""
        if inline_buttons and not live and inline_place == "title":
            title_button = self._rich_buttons_html(inline_buttons, bare=True)
        parts = [f"<p>{title} {title_button}</p>" if title_button else f"<p>{title}</p>"]
        if body:
            body = self._rich_safe_emoji(body, live=live)
            if live and body.count("```") % 2:
                body += "\n```"
            parts.append(body)
        else:
            parts.append("<p><i>" + ("агент выполняет действия…" if tool_trace else "думаю…") + "</i></p>")
        ask_block = self._rich_ask_block(ask) if ask else ""
        if ask_block:
            parts.append(ask_block)
        if extra_html and not live:
            parts.append(self._rich_blocks_from_tg_html(str(extra_html)))
        prompt = str(request_text or "").strip()
        if prompt and not live:
            shown = prompt if len(prompt) <= 1500 else prompt[:1500] + "…"
            icon = self._rich_icon(self._RICH_ICON_PROMPT, "💬")
            parts.append(self._rich_details(f"{icon} <b>Prompt:</b>", self._prompt_quote_html(shown).split("\n")))
        if mem and not live:
            block = self._rich_memory_details(mem)
            if block:
                parts.append(block)
        if tool_trace:
            trace_html = self._format_tool_trace_html(tool_trace, live=live, provider=provider)
            if self._is_ascii_layout():
                trace_html = self._apply_ui_theme_text(trace_html)
            inner = re.sub(r"^\s*<blockquote\b[^>]*>|</blockquote>\s*$", "", trace_html.strip(), flags=re.I)
            lines = [line.rstrip() for line in inner.strip().split("\n") if line.strip()]
            if lines:
                summary = re.sub(r"<[^>]+>", "", lines[0]).strip() or "Agent Log"
                steps = len(lines) - 1 if len(lines) > 1 else len(lines)
                if not re.search(r"\d", summary):
                    summary = f"{summary} · {steps}"
                failed = any(
                    isinstance(item, dict) and str(item.get("status") or "").lower() in {"error", "failed", "denied", "timeout"}
                    for item in tool_trace
                )
                icon = (self._rich_icon(self._RICH_ICON_LOG_ERR, "❌") if failed
                        else self._rich_icon(self._RICH_ICON_LOG_OK, "✅"))
                block = self._rich_details(f"{icon} {summary}", lines[1:] or lines)
                if block:
                    parts.append(block)
        inline_html = (self._rich_buttons_html(inline_buttons, align="left")
                       if inline_buttons and not live and inline_place != "title" else "")
        if inline_html:
            parts.append(inline_html)
        buttons_html = self._rich_buttons_html(buttons) if buttons else ""
        if buttons_html:
            parts.append(buttons_html)
        markdown = "\n\n".join(p for p in parts if p) + "\n"
        if len(markdown) > self._RICH_MAX_CHARS:
            if not live:
                return ""
            over = len(markdown) - self._RICH_MAX_CHARS + 200
            return self._compose_rich_markdown(
                provider=provider, model=model, request_text=request_text, result_text="…" + body[over:],
                mem_indicator=mem_indicator, elapsed=elapsed, input_tokens=input_tokens, output_tokens=output_tokens,
                attempt=attempt, search_icon=search_icon, tool_trace=tool_trace, live=True, ask=ask,
            ) if len(body) > over else ""
        return markdown

    @classmethod
    def _rich_safe_emoji(cls, body: str, *, live: bool = False) -> str:
        text = str(body or "")
        if live:
            text = re.sub(r"<[A-Za-z/][^<>]*$", "", text)
            text = re.sub(r'<tg-emoji\b[^<>]*>([^<]*)$', lambda m: cls._rich_emoji_inner(m.group(1)), text)
        return cls._RICH_EMOJI_TAG_RE.sub(
            lambda m: m.group(0) if re.fullmatch(r"\d{5,20}", m.group(1).strip()) else cls._rich_emoji_inner(m.group(2)), text
        )

    @classmethod
    def _rich_without_premium_emoji(cls, markdown: str) -> str:
        return cls._RICH_EMOJI_TAG_RE.sub(lambda m: cls._rich_emoji_inner(m.group(2)), str(markdown or ""))

    async def _rich_repair_emoji(self, markdown: str):
        cache = self.__dict__.setdefault("_rich_emoji_alts", {})
        ids = {m.group(1).strip() for m in self._RICH_EMOJI_TAG_RE.finditer(markdown)}
        valid = {i for i in ids if i.isdigit() and int(i) < 2 ** 63}
        missing = sorted(int(i) for i in valid if i not in cache)[:200]
        if missing:
            try:
                request = tl_functions.messages.GetCustomEmojiDocumentsRequest(document_id=missing)
                docs = await self.client(request)
            except Exception as exc:
                logger.info("rich: premium emoji could not be checked: %s", str(exc)[:200])
                return None
            found = {
                str(getattr(d, "id", "")): next((a.alt for a in getattr(d, "attributes", []) if hasattr(a, "alt")), "")
                for d in docs or []
            }
            cache.update({str(i): found.get(str(i), "") for i in missing})
        unknown = sorted(i for i in ids if not cache.get(i))
        if unknown:
            logger.info("rich: unknown premium emoji sent as plain: %s", ", ".join(unknown)[:200])
        repaired = self._RICH_EMOJI_TAG_RE.sub(
            lambda m: f'<tg-emoji emoji-id="{m.group(1).strip()}">{cache[m.group(1).strip()]}</tg-emoji>'
            if cache.get(m.group(1).strip()) else self._rich_emoji_inner(m.group(2)),
            markdown,
        )
        return repaired if repaired != markdown else None

    async def _rich_send_keeping_emoji(self, send, markdown: str) -> None:
        def refused(exc) -> bool:
            return "EMOJI_INVALID" in str(exc).upper() and "tg-emoji" in markdown

        try:
            return await send(markdown)
        except Exception as exc:
            if not refused(exc):
                raise
        repaired = await self._rich_repair_emoji(markdown)
        if repaired is not None:
            try:
                return await send(repaired)
            except Exception as exc:
                if not refused(exc):
                    raise
        logger.info("rich: an emoji was refused, sending without premium emoji")
        await send(self._rich_without_premium_emoji(markdown))

    async def _send_rich_final(self, target, markdown: str, buttons=None) -> bool:
        if target is None or not markdown:
            return False
        try:
            inline_id = self._inline_id_of(target)
            bot = getattr(getattr(self, "inline", None), "bot", None)
            if inline_id and bot is not None and hasattr(bot, "edit_rich_message"):
                markup = self.inline.generate_markup(buttons) if buttons else None
                await self._rich_send_keeping_emoji(
                    lambda body: self._rich_edit_inline(target, markdown=body, reply_markup=markup), markdown
                )
                return True
            if getattr(target, "peer_id", None) is not None and getattr(target, "out", False) and hasattr(self.client, "edit_rich_message"):
                await self._rich_send_keeping_emoji(
                    lambda body: self.client.edit_rich_message(target.peer_id, target, markdown=body), markdown
                )
                return True
        except Exception as exc:
            if "MessageNotModified" in type(exc).__name__ or "NOT_MODIFIED" in str(exc).upper():
                return True
            logger.info("rich: Telegram refused the rich message, using HTML: %s", str(exc)[:200])
        return False
