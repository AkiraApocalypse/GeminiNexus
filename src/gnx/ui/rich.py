"""Rich-сообщения."""

import re
import html
import time
import random
import contextlib
from heroku import utils
from herokutl.tl import functions as tl_functions
from gnx.ui import (
    placeholders as gnx_placeholders,
    rich_media_upload as gnx_rich_media_upload,
    theme_engine as gnx_theme_engine,
)
from ..base import _scrub_secrets, logger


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
        active_rows = [
            r_act
            for r_act in ([b for b in r if isinstance(b, dict) and not b.get("disabled")] for r in rows)
            if r_act
        ]
        if active_rows:
            with contextlib.suppress(Exception):
                self.inline.generate_markup(active_rows)
        with contextlib.suppress(Exception):
            rows = [list(r) for r in (self._theme_buttons(rows) or rows)]
        active_themed = [
            r_act
            for r_act in ([b for b in r if isinstance(b, dict) and not b.get("disabled")] for r in rows)
            if r_act
        ]
        if active_themed:
            with contextlib.suppress(Exception):
                self.inline.generate_markup(active_themed)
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
                if btn.get("disabled"):
                    attrs = 'type="disabled"'
                elif "url" in btn:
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
                style = "" if btn.get("disabled") else str(btn.get("style") or "")
                if style in {"primary", "danger", "success"} or (style == "link" and 'type="callback_data"' in attrs):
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

    def _rich_confirm_block(self, confirm: dict) -> str:
        if not isinstance(confirm, dict) or not confirm.get("html"):
            return ""
        parts = []
        body = self._rich_blocks_from_tg_html(str(confirm["html"]))
        if body:
            parts.append(body)
        buttons = self._rich_buttons_html(confirm.get("rows"))
        if buttons:
            parts.append(buttons)
        return "\n\n".join(parts)

    _MODEL_BUTTON_TAG = re.compile(r"""(<tg-button\b(?:[^<>"']|"[^"]{0,1500}"|'[^']{0,1500}'){0,1500}>)|<tg-button""", re.I)
    _MODEL_BUTTON_ATTR = re.compile(r"""(?<![^\s"'<>/=])(?P<name>[^\s"'<>/=]+)(?P<eq>\s*=\s*)(?P<value>"[^"]*"|'[^']*'|[^\s>]+)""")
    _MODEL_MD_IMAGE_RE = re.compile(r"""!\[([^\]]*)\]\(([^)\s]+)(?:\s+(?:"[^"]*"|'[^']*'))?\)""")
    _MODEL_HTML_MEDIA_TAG_RE = re.compile(
        r"""<(img|video|audio|source|tg-document)\b((?:[^<>"']|"[^"]{0,1500}"|'[^']{0,1500}'){0,1500})>""",
        re.I,
    )
    _MODEL_SRC_ATTR_RE = re.compile(r"""\bsrc\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s>]+))""", re.I)

    @classmethod
    def _rich_tame_model_buttons(cls, body: str) -> str:
        if "<tg-button" not in body.lower():
            return body

        def attribute(match):
            name = html.unescape(match.group("name")).strip().lower()
            raw_val = html.unescape(match.group("value").strip().strip("\"'")).strip().lower()
            if name == "data":
                return f'{match.group("name")}{match.group("eq")}"gemini:noop"'
            if name == "type" and raw_val in {
                "switch_inline_query_current_chat",
                "switch_inline_query",
                "switch_inline_query_chosen_chat",
                "web_app",
                "login_url",
                "copy_text",
            }:
                return f'{match.group("name")}{match.group("eq")}"disabled"'
            if name in {"query", "forward-text", "text"}:
                return ""
            if name == "style" and raw_val == "link":
                return ""
            return match.group(0)

        def tame(match):
            if match.group(1) is None:
                return "&lt;" + match.group(0)[1:]
            return cls._MODEL_BUTTON_ATTR.sub(attribute, match.group(1))

        return cls._MODEL_BUTTON_TAG.sub(tame, body)

    @classmethod
    def _rich_allowed_media_src(cls, src: str, allowed_ids: set[str], *, live: bool = False) -> bool:
        s = html.unescape(str(src or "").strip())
        if re.fullmatch(r"tg://emoji\?id=\d{5,20}", s, flags=re.I):
            return True
        if re.fullmatch(r"tg://time\?[^<>\"'\s]+", s, flags=re.I):
            return True
        if live or not allowed_ids:
            return False
        m = re.fullmatch(r"tg://(?:photo|video|audio|document)\?id=([A-Za-z0-9_-]{1,64})", s, flags=re.I)
        return bool(m and m.group(1) in allowed_ids)

    @classmethod
    def _rich_sanitize_model_media(cls, body: str, allowed_ids: set[str] | None = None, *, live: bool = False) -> str:
        text = str(body or "")
        if not text:
            return text
        allowed = set(allowed_ids or ())

        def md_repl(m):
            alt, url = m.group(1), m.group(2)
            if cls._rich_allowed_media_src(url, allowed, live=live):
                return m.group(0)
            if re.match(r"^https?://", url, flags=re.I):
                label = alt.strip() or "media"
                return f"[{label}]({url})"
            label = alt.strip() or "[вложение]"
            return utils.escape_html(label)

        def html_repl(m):
            attrs = m.group(2) or ""
            sm = cls._MODEL_SRC_ATTR_RE.search(attrs)
            src = next((g for g in sm.groups() if g is not None), "") if sm else ""
            if src and cls._rich_allowed_media_src(src, allowed, live=live):
                return m.group(0)
            return html.escape(m.group(0), quote=False)

        if "![" in text:
            text = cls._MODEL_MD_IMAGE_RE.sub(md_repl, text)
        if any(tok in text.lower() for tok in ("<img", "<video", "<audio", "<source", "<tg-document")):
            text = cls._MODEL_HTML_MEDIA_TAG_RE.sub(html_repl, text)
        return text

    _RICH_OPEN_FENCE_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})(.*)$")
    _RICH_INLINE_CODE_RE = re.compile(r"(`+)((?:(?!\1).)*?)\1")

    @classmethod
    def _rich_close_unbalanced_blocks(cls, body: str) -> str:
        open_fence = None
        tags = ("pre", "blockquote", "details")
        opened = {t: 0 for t in tags}
        closed = {t: 0 for t in tags}
        math_dollars = 0
        for line in body.splitlines():
            if open_fence is None:
                m = cls._RICH_OPEN_FENCE_RE.match(line)
                if m:
                    fence, info = m.group(1), m.group(2)
                    if fence[0] == "~" or "`" not in info:
                        open_fence = (fence[0], len(fence))
                        continue
                clean_line = cls._RICH_INLINE_CODE_RE.sub("", line) if "`" in line else line
                for t in tags:
                    opened[t] += len(re.findall(rf"<{t}\b[^>]*>", clean_line, flags=re.I))
                    closed[t] += len(re.findall(rf"</{t}\s*>", clean_line, flags=re.I))
                math_dollars += clean_line.count("$$")
            else:
                fc, flen = open_fence
                if re.match(rf"^[ ]{{0,3}}{re.escape(fc)}{{{flen},}}[ \t]*$", line):
                    open_fence = None
        if open_fence is not None:
            body += "\n" + (open_fence[0] * open_fence[1])
        for t in tags:
            if opened[t] > closed[t]:
                body += "\n" + (f"</{t}>" * (opened[t] - closed[t]))
        if math_dollars % 2:
            body += "\n$$"
        return body

    _EMOJI_INNER_FORBIDDEN = re.compile(r"""[A-Za-z<>"'=&/\\]""")

    @classmethod
    def _rich_emoji_inner(cls, text: str) -> str:
        text = text or ""
        return "\u200b" if not text or cls._EMOJI_INNER_FORBIDDEN.search(text) else text

    _RICH_COPY_CODE_LANGS = frozenset({
        "bash", "sh", "shell", "zsh", "python", "py", "sql", "json", "yaml", "yml",
        "toml", "ini", "dockerfile", "nginx", "js", "javascript", "ts", "typescript",
        "go", "rust", "c", "cpp", "diff",
    })
    _RICH_NOAUTOLINK_PATH_RE = re.compile(r"(?:/(?:etc|var|usr|root|tmp|opt|home|bin|proc|sys)/|\$[A-Z_]{3,})")
    _RICH_SOURCES_BLOCK_RE = re.compile(
        r"(?ms)^<b>Источники:</b>\s*\n((?:\d+\.\s+.+?\s+-\s+https?://\S+\s*\n?)+)"
    )
    _RICH_SOURCE_LINE_RE = re.compile(r"^\d+\.\s+(.+?)\s+-\s+(https?://\S+)\s*$")

    @classmethod
    def _rich_sources_to_footnotes(cls, body: str) -> str:
        text = str(body or "")
        if "<b>Источники:</b>" not in text:
            return text

        def repl(m):
            lines = [ln.strip() for ln in m.group(1).splitlines() if ln.strip()]
            refs, defs = [], []
            for idx, line in enumerate(lines, 1):
                lm = cls._RICH_SOURCE_LINE_RE.match(line)
                if not lm:
                    return m.group(0)
                title = lm.group(1).strip().replace("[", "(").replace("]", ")")
                url = lm.group(2).strip()
                fid = f"src{idx}"
                refs.append(f"[^{fid}]")
                defs.append(f"[^{fid}]: [{title}]({url})")
            if not defs:
                return m.group(0)
            return "Источники: " + " ".join(refs) + "\n\n" + "\n".join(defs)

        return cls._RICH_SOURCES_BLOCK_RE.sub(repl, text)

    @classmethod
    def _rich_code_copy_buttons(cls, body: str) -> str:
        text = str(body or "")
        if "```" not in text:
            return ""
        snippets = []
        seen = set()
        for m in re.finditer(r"(?m)^```[ \t]*([A-Za-z0-9_+.-]+)[ \t]*\n(.*?)\n```[ \t]*$", text, flags=re.S):
            lang = m.group(1).strip().lower()
            if lang not in cls._RICH_COPY_CODE_LANGS:
                continue
            code = m.group(2).strip()
            if not (8 <= len(code) <= 250) or code in seen:
                continue
            seen.add(code)
            snippets.append(code)
            if len(snippets) >= 2:
                break
        if not snippets:
            return ""
        from html import escape as _attr
        cells = []
        for idx, code in enumerate(snippets, 1):
            label = "📋 Копировать код" if len(snippets) == 1 else f"📋 Копировать #{idx}"
            cells.append(f'<tg-button type="copy_text" text="{_attr(code, quote=True)}">{label}</tg-button>')
        return '<tg-button-row align="left">' + "".join(cells) + "</tg-button-row>"

    @classmethod
    def _rich_needs_noautolink(cls, body: str) -> bool:
        text = str(body or "")
        if not text:
            return False
        has_code = "```" in text or "`" in text
        return bool(has_code and cls._RICH_NOAUTOLINK_PATH_RE.search(text))

    def _rich_thinking_details(self, thinking_steps, *, truncated: bool | None = None) -> str:
        if not thinking_steps or not self.config.get("thinking_preview", True):
            return ""
        cleaned = (
            self._clean_thinking_steps(thinking_steps)
            if hasattr(self, "_clean_thinking_steps")
            else []
        )
        if not cleaned:
            return ""
        icon = self._rich_icon("5116599934203724812", "🧠")
        n = len(cleaned)
        word = self._steps_word_ru(n) if hasattr(self, "_steps_word_ru") else "шагов"
        body_lines = []
        for item in cleaned:
            s_title = utils.escape_html(_scrub_secrets(str(item.get("title") or "анализ")))
            s_text = "<br>".join(utils.escape_html(_scrub_secrets(ln)) for ln in str(item.get("text") or "").split("\n"))
            body_lines.append(f"<b>{item['step']}. {s_title}</b><br>{s_text}")
        is_trunc = (
            bool(truncated)
            if truncated is not None
            else (hasattr(self, "_thinking_was_truncated") and self._thinking_was_truncated(thinking_steps))
        )
        if is_trunc:
            body_lines.append("<i>…обрезано (полный текст - по кнопке ниже)</i>")
        return self._rich_details(f"{icon} <b>Размышление · {n} {word}</b>", body_lines)

    def _compose_rich_markdown(self, *, provider, model, request_text, result_text, mem_indicator, elapsed,
                               input_tokens, output_tokens, attempt, search_icon="", tool_trace=None,
                               extra_html="", buttons=None, live=False, ask=None, confirm=None, inline_buttons=None,
                               inline_place="blocks", attachments=None, omit_empty_placeholder=False,
                               usage_meta=None, thinking_steps=None) -> str:
        staged = [
            a for a in (attachments or [])
            if isinstance(a, dict) and gnx_rich_media_upload.RICH_MEDIA_ID_RE.fullmatch(str(a.get("id") or ""))
        ][:gnx_rich_media_upload.RICH_MAX_ATTACHMENTS]
        allowed_ids = {str(a["id"]) for a in staged}
        body = _scrub_secrets(self._rich_tame_model_buttons(str(result_text or "").replace("\r\n", "\n").strip()))
        body = self._rich_sanitize_model_media(body, allowed_ids=allowed_ids, live=live)
        if not body and not live and not staged:
            return ""
        tools_used = self._tool_trace_count(tool_trace) if tool_trace else 0
        mem = str(mem_indicator or "").strip()
        if mem and self._is_ascii_layout():
            mem = self._apply_ui_theme_text(mem)
        try:
            title = self._response_title_html(
                provider, model, elapsed, attempt=attempt, is_live=live,
                input_tokens=int(input_tokens or 0),
                output_tokens=int(output_tokens or 0),
                tool_count=tools_used,
                memory_hint=re.sub(r"<[^>]+>", "", mem).strip() if self._is_minimal_layout() else "",
                usage_meta=usage_meta,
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
        live_steps_block = ""
        if live and not body and hasattr(self, "_format_live_steps_window"):
            live_steps_block = self._format_live_steps_window(
                tool_trace, thinking_steps, rich=True, provider=provider
            )
            if live_steps_block:
                parts.append(live_steps_block)
        if body:
            body = self._rich_safe_emoji(body, live=live)
            if not live:
                body = self._rich_sources_to_footnotes(body)
            body = self._rich_close_unbalanced_blocks(body)
            parts.append(body)
        elif not omit_empty_placeholder and not live_steps_block:
            parts.append("<p><i>" + ("агент выполняет действия…" if tool_trace else "думаю…") + "</i></p>")
        if staged:
            if live:
                parts.append(f"<p><i>📎 Подготовлено вложений: {len(staged)}</i></p>")
            else:
                att_blocks = gnx_rich_media_upload.render_rich_attachment_blocks(staged, body)
                if att_blocks:
                    parts.append(att_blocks)
        if not live and body:
            if buttons is not None:
                copy_row = self._rich_code_copy_buttons(body)
                if copy_row:
                    parts.append(copy_row)
            if len(body) > 5000:
                parts.append('<p><a href="#">↑ Наверх</a></p>')
        ask_block = self._rich_ask_block(ask) if ask else ""
        if ask_block:
            parts.append(ask_block)
        confirm_block = self._rich_confirm_block(confirm) if confirm else ""
        if confirm_block:
            parts.append(confirm_block)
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
        if thinking_steps and not live:
            is_trunc = (hasattr(self, "_thinking_was_truncated") and self._thinking_was_truncated(thinking_steps))
            think_block = self._rich_thinking_details(thinking_steps, truncated=is_trunc)
            if think_block:
                parts.append(think_block)
        if tool_trace and not live:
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
            if len(body) <= over:
                return ""
            cut = over
            lt = body.rfind("<", 0, cut)
            gt_before = body.rfind(">", 0, cut)
            if lt > gt_before:
                gt_after = body.find(">", cut)
                if gt_after != -1:
                    cut = gt_after + 1
            if len(body) <= cut:
                return ""
            return self._compose_rich_markdown(
                provider=provider, model=model, request_text=request_text, result_text="…" + body[cut:],
                mem_indicator=mem_indicator, elapsed=elapsed, input_tokens=input_tokens, output_tokens=output_tokens,
                attempt=attempt, search_icon=search_icon, tool_trace=tool_trace, live=True, ask=ask, confirm=confirm,
                attachments=staged, omit_empty_placeholder=omit_empty_placeholder,
                usage_meta=usage_meta, thinking_steps=thinking_steps,
            )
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
        missing = sorted(int(i) for i in valid if i not in cache)
        if missing:
            found = {}
            try:
                for start in range(0, len(missing), 200):
                    chunk = missing[start:start + 200]
                    request = tl_functions.messages.GetCustomEmojiDocumentsRequest(document_id=chunk)
                    docs = await self.client(request)
                    for d in docs or []:
                        found[str(getattr(d, "id", ""))] = next(
                            (a.alt for a in getattr(d, "attributes", []) if hasattr(a, "alt")), ""
                        )
            except Exception as exc:
                logger.info("rich: premium emoji could not be checked: %s", str(exc)[:200])
                return None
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
        return await send(self._rich_without_premium_emoji(markdown))

    def _is_owner_bot_pm_draft(self, chat_id, message=None, *, impersonation_mode: bool = False) -> bool:
        if impersonation_mode or not self._rich_enabled() or not self.config.get("streaming", True):
            return False
        bot_id = getattr(getattr(self, "inline", None), "bot_id", None)
        owner_id = getattr(self, "tg_id", None)
        if not (isinstance(bot_id, int) and bot_id > 0 and isinstance(owner_id, int) and owner_id > 0):
            return False
        if chat_id != bot_id:
            return False
        if message is not None and not (getattr(message, "out", False) or getattr(message, "sender_id", None) == owner_id):
            return False
        bot = getattr(getattr(self, "inline", None), "bot", None)
        return bool(bot is not None and getattr(bot, "client", None) is not None and hasattr(bot, "send_rich_message"))

    def _ensure_rich_draft_stop_handler(self) -> None:
        if getattr(self, "_rich_draft_stop_handler_installed", False):
            return
        bot_client = getattr(getattr(getattr(self, "inline", None), "bot", None), "client", None)
        if bot_client is None or not hasattr(bot_client, "add_event_handler"):
            return
        try:
            from herokutl import events as tl_events
            from herokutl.tl import types as tl_types
        except Exception:
            return
        update_cls = getattr(tl_types, "UpdateUserTyping", None)
        if update_cls is None:
            return

        async def _on_raw_typing(event):
            owner_id = getattr(self, "tg_id", None)
            if not owner_id or getattr(event, "user_id", None) != owner_id:
                return
            action = getattr(event, "action", None)
            if type(action).__name__ != "SendMessageStopDraftAction":
                return
            rid = getattr(action, "random_id", None)
            drafts = getattr(self, "_active_rich_drafts", None) or {}
            info = drafts.get(rid)
            if not isinstance(info, dict):
                return
            info["stopped_by_user"] = True
            ev = info.get("cancel_event")
            if ev is not None and hasattr(ev, "set"):
                ev.set()
            sess = info.get("session")
            if sess is None and info.get("chat_id") is not None and hasattr(self, "_match_session_key"):
                sess = (getattr(self, "_request_sessions", None) or {}).get(self._match_session_key(info.get("chat_id")))
            if isinstance(sess, dict) and hasattr(self, "_terminate_request_session"):
                await self._terminate_request_session(sess, info.get("chat_id"), notify_bot_pm=True)

        try:
            bot_client.add_event_handler(_on_raw_typing, tl_events.Raw(types=(update_cls,)))
            self._rich_draft_stop_handler_installed = True
        except Exception as exc:
            logger.debug("rich: could not install draft stop handler: %s", exc)

    async def _send_rich_bot_pm_final(
        self,
        markdown: str,
        buttons=None,
        *,
        attachments=None,
        noautolink: bool | None = None,
    ) -> bool:
        owner_id = getattr(self, "tg_id", None)
        bot = getattr(getattr(self, "inline", None), "bot", None)
        if not (isinstance(owner_id, int) and owner_id > 0 and bot is not None and hasattr(bot, "send_rich_message") and markdown):
            return False
        staged = [
            a for a in (attachments or [])
            if isinstance(a, dict) and gnx_rich_media_upload.RICH_MEDIA_ID_RE.fullmatch(str(a.get("id") or ""))
        ][:gnx_rich_media_upload.RICH_MAX_ATTACHMENTS]
        try:
            from herokutl.tl import types as tl_types

            refs = gnx_rich_media_upload.find_referenced_rich_media_ids(markdown)
            to_upload = [a for a in staged if str(a["id"]) in refs][:gnx_rich_media_upload.RICH_MAX_ATTACHMENTS]
            uploaded_files = []
            if to_upload:
                bot_client = getattr(bot, "client", None)
                if bot_client is None or not hasattr(bot_client, "upload_file"):
                    logger.warning("rich bot PM: bot client cannot upload rich media, using HTML + send_file")
                    return False
                peer = await self._rich_bot_upload_peer(bot_client)
                for item in to_upload:
                    uploaded_files.append(
                        await gnx_rich_media_upload.upload_rich_attachment(
                            bot_client, peer, item, owner_key="inline_bot"
                        )
                    )
            markup = self.inline.generate_markup(buttons) if buttons else None
            await self._rich_send_keeping_emoji(
                lambda body: bot.send_rich_message(
                    owner_id,
                    rich_message=tl_types.InputRichMessageMarkdown(
                        markdown=body,
                        noautolink=bool(noautolink) if noautolink is not None else None,
                        files=uploaded_files or None,
                    ),
                    reply_markup=markup,
                ),
                markdown,
            )
            return True
        except Exception as exc:
            if "PeerIdInvalid" in type(exc).__name__ or "PEER_ID_INVALID" in str(exc).upper():
                self._rich_bot_upload_peer_cache = None
            logger.warning("rich bot PM: send_rich_message failed (%s): %s", type(exc).__name__, str(exc)[:300])
            return False

    async def _send_rich_draft(
        self,
        peer,
        markdown: str,
        draft_id: int,
        *,
        can_stop: bool = True,
        keep_on_stop: bool = True,
        top_msg_id: int | None = None,
        client=None,
    ) -> bool:
        from herokutl.tl import types as tl_types

        tg = client or getattr(getattr(self, "inline", None), "bot", None)
        tg_client = getattr(tg, "client", tg)
        if tg_client is None or not draft_id or not markdown:
            return False
        if not hasattr(tl_types, "InputSendMessageRichMessageDraftAction") or not hasattr(tl_functions.messages, "SetTypingRequest"):
            return False
        try:
            input_peer = await tg_client.get_input_entity(peer)
            action = tl_types.InputSendMessageRichMessageDraftAction(
                rich_message=tl_types.InputRichMessageMarkdown(markdown=str(markdown)),
                can_stop=bool(can_stop) or None,
                keep_on_stop=bool(keep_on_stop) or None,
                random_id=int(draft_id),
            )
            await tg_client(tl_functions.messages.SetTypingRequest(
                peer=input_peer,
                action=action,
                top_msg_id=top_msg_id,
            ))
            return True
        except Exception as exc:
            logger.warning("rich: draft failed (%s): %s", type(exc).__name__, str(exc)[:250])
            return False

    async def _clear_rich_draft(self, peer=None, *, client=None) -> bool:
        target = peer if peer is not None else getattr(self, "tg_id", None)
        tg = client or getattr(getattr(self, "inline", None), "bot", None)
        tg_client = getattr(tg, "client", tg)
        if tg_client is None or not target:
            return False
        try:
            from herokutl.tl import types as tl_types

            cancel_cls = getattr(tl_types, "SendMessageCancelAction", None)
            if cancel_cls is None or not hasattr(tl_functions.messages, "SetTypingRequest"):
                return False
            input_peer = await tg_client.get_input_entity(target)
            await tg_client(tl_functions.messages.SetTypingRequest(
                peer=input_peer,
                action=cancel_cls(),
            ))
            return True
        except Exception as exc:
            logger.debug("rich: clear draft failed (%s): %s", type(exc).__name__, str(exc)[:200])
            return False

    async def _send_bot_pm_notice(self, html_text: str, *, rich_markdown: str | None = None) -> bool:
        owner_id = getattr(self, "tg_id", None)
        bot = getattr(getattr(self, "inline", None), "bot", None)
        if not (isinstance(owner_id, int) and owner_id > 0 and bot is not None):
            return False
        if self._rich_enabled() and rich_markdown and hasattr(bot, "send_rich_message"):
            try:
                from herokutl.tl import types as tl_types

                await self._rich_send_keeping_emoji(
                    lambda body: bot.send_rich_message(
                        owner_id,
                        rich_message=tl_types.InputRichMessageMarkdown(markdown=body),
                    ),
                    rich_markdown,
                )
                return True
            except Exception as exc:
                logger.debug("rich bot PM notice failed, falling back to HTML: %s", exc)
        if not hasattr(bot, "send_message"):
            return False
        themed_html = self._apply_ui_theme_text(html_text, promote_leading=True) if hasattr(self, "_apply_ui_theme_text") else html_text
        try:
            await bot.send_message(owner_id, themed_html)
            return True
        except Exception as exc:
            if "EMOJI_INVALID" in str(exc).upper():
                with contextlib.suppress(Exception):
                    await bot.send_message(owner_id, self._rich_without_premium_emoji(themed_html))
                    return True
            logger.debug("bot PM HTML notice failed: %s", exc)
            return False

    async def _rich_bot_upload_peer(self, bot_client):
        from herokutl.tl import types as tl_types

        cached = getattr(self, "_rich_bot_upload_peer_cache", None)
        if cached is not None:
            return cached
        candidates = (
            getattr(self, "tg_id", None),
            getattr(getattr(self, "inline", None), "_me", None),
            getattr(getattr(self, "client", None), "tg_id", None),
            getattr(getattr(self, "me", None), "id", None),
        )
        for cand in candidates:
            if isinstance(cand, int) and cand > 0 and hasattr(bot_client, "get_input_entity"):
                try:
                    peer = await bot_client.get_input_entity(cand)
                    if peer is not None:
                        self._rich_bot_upload_peer_cache = peer
                        return peer
                except Exception as exc:
                    logger.debug("rich: bot upload peer lookup failed for %s: %s", cand, exc)
        return tl_types.InputPeerEmpty()

    async def _send_rich_final(self, target, markdown: str, buttons=None, *, attachments=None, noautolink: bool | None = None) -> bool:
        if target is None or not markdown:
            return False
        staged = [
            a for a in (attachments or [])
            if isinstance(a, dict) and gnx_rich_media_upload.RICH_MEDIA_ID_RE.fullmatch(str(a.get("id") or ""))
        ][:gnx_rich_media_upload.RICH_MAX_ATTACHMENTS]
        use_object = bool(staged or noautolink is not None)
        try:
            from herokutl.tl import types as tl_types

            inline_id = self._inline_id_of(target)
            bot_ref = None if inline_id else self._bot_chat_msg_of(target)
            bot = getattr(getattr(self, "inline", None), "bot", None)
            if (inline_id or bot_ref) and bot is not None and hasattr(bot, "edit_rich_message"):
                markup = self.inline.generate_markup(buttons) if buttons else None
                if not use_object:
                    await self._rich_send_keeping_emoji(
                        lambda body: self._rich_edit_inline(target, markdown=body, reply_markup=markup), markdown
                    )
                    return True
                refs = gnx_rich_media_upload.find_referenced_rich_media_ids(markdown)
                to_upload = [a for a in staged if str(a["id"]) in refs][:gnx_rich_media_upload.RICH_MAX_ATTACHMENTS]
                uploaded_files = []
                if to_upload:
                    bot_client = getattr(bot, "client", None)
                    if bot_client is None or not hasattr(bot_client, "upload_file"):
                        logger.info("rich: inline bot client cannot upload rich media, using HTML + send_file")
                        return False
                    peer = await self._rich_bot_upload_peer(bot_client)
                    for item in to_upload:
                        uploaded_files.append(
                            await gnx_rich_media_upload.upload_rich_attachment(
                                bot_client, peer, item, owner_key="inline_bot"
                            )
                        )
                await self._rich_send_keeping_emoji(
                    lambda body: self._rich_edit_inline(
                        target,
                        rich_message=tl_types.InputRichMessageMarkdown(
                            markdown=body,
                            noautolink=bool(noautolink) if noautolink is not None else None,
                            files=uploaded_files or None,
                        ),
                        reply_markup=markup,
                    ),
                    markdown,
                )
                return True
            if getattr(target, "peer_id", None) is not None and getattr(target, "out", False) and hasattr(self.client, "edit_rich_message"):
                if not use_object:
                    await self._rich_send_keeping_emoji(
                        lambda body: self.client.edit_rich_message(target.peer_id, target, markdown=body), markdown
                    )
                    return True
                refs = gnx_rich_media_upload.find_referenced_rich_media_ids(markdown)
                to_upload = [a for a in staged if str(a["id"]) in refs][:gnx_rich_media_upload.RICH_MAX_ATTACHMENTS]
                uploaded_files = []
                if to_upload:
                    for item in to_upload:
                        uploaded_files.append(
                            await gnx_rich_media_upload.upload_rich_attachment(
                                self.client, target.peer_id, item, owner_key="userbot"
                            )
                        )
                await self._rich_send_keeping_emoji(
                    lambda body: self.client.edit_rich_message(
                        target.peer_id,
                        target,
                        rich_message=tl_types.InputRichMessageMarkdown(
                            markdown=body,
                            noautolink=bool(noautolink) if noautolink is not None else None,
                            files=uploaded_files or None,
                        ),
                    ),
                    markdown,
                )
                return True
        except Exception as exc:
            if "MessageNotModified" in type(exc).__name__ or "NOT_MODIFIED" in str(exc).upper():
                return True
            if "PeerIdInvalid" in type(exc).__name__ or "PEER_ID_INVALID" in str(exc).upper():
                self._rich_bot_upload_peer_cache = None
            if staged:
                logger.warning("rich: failed with %d attachment(s) (%s): %s", len(staged), type(exc).__name__, str(exc)[:300])
            else:
                logger.info("rich: Telegram refused the rich message, using HTML: %s", str(exc)[:200])
        return False
