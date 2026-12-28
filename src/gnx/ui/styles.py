"""Темы оформления, кнопки, панели и формы."""

import re
import os
import time
import asyncio
import contextlib
import inspect
import pytz
from datetime import timezone
from heroku import utils
from herokutl.tl.types import Message
from gnx import timezone_utils as gnx_tz_utils
from gnx.ui import renderer as gnx_renderer, theme_engine as gnx_theme_engine
from ..base import RichPanelText, logger

_HINT_PATTERNS: dict = {}


def _command_hint_re(cls, markup: bool):
    pattern = _HINT_PATTERNS.get((cls, markup))
    if pattern is None:
        names = {"cfg", "config"}
        for attr in dir(cls):
            func = getattr(cls, attr, None)
            if getattr(func, "is_command", False):
                names.add(attr[:-3] if attr.endswith("cmd") else attr)
                names.update(getattr(func, "aliases", None) or [])
                if getattr(func, "alias", None):
                    names.add(func.alias)
        union = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
        before, after = (r"(?<=<code>)", r"(?=[^\n]*</code>)") if markup else (r"(?<![\w./\\-])", "")
        pattern = _HINT_PATTERNS[(cls, markup)] = re.compile(
            before + r"\.(?=(?:%s)(?![\w/\\-]|\.\w))" % union + after)
    return pattern


class UiStylesMixin:
    _UI_EDIT_UNSET = object()


    def _ui_theme_mode(self) -> str:
        ui_theme = self.config.get("ui_theme")
        prem_flag = self.config.get("premium_emojis", True)
        if gnx_theme_engine:
            return gnx_theme_engine.resolve_theme_mode(ui_theme, prem_flag)
        return "premium" if bool(prem_flag) else "emoji"

    def _is_ascii_layout(self) -> bool:
        mode = self._ui_theme_mode()
        return gnx_theme_engine.is_ascii_layout(mode) if gnx_theme_engine else mode in ("ascii", "hybrid")

    def _is_minimal_layout(self) -> bool:
        mode = self._ui_theme_mode()
        return gnx_theme_engine.is_minimal_layout(mode) if gnx_theme_engine else mode == "minimal"

    def _uses_premium_theme(self) -> bool:
        return self._ui_theme_mode() in ("premium", "hybrid", "minimal")

    def _user_is_premium(self) -> bool:
        if not self._uses_premium_theme() or not bool(self.config.get("premium_emojis", True)):
            return False
        if hasattr(self, "_cached_is_premium") and self._cached_is_premium is not None:
            return self._cached_is_premium
        if hasattr(self, "me") and self.me:
            prem = getattr(self.me, "premium", None)
            if prem is not None:
                self._cached_is_premium = bool(prem)
                return self._cached_is_premium
        if bool(self._get_saved_tgp_packs()):
            self._cached_is_premium = True
            return True
        return False

    def _ui_icon(self, key: str, fallback: str = "•") -> str:
        if gnx_theme_engine:
            return gnx_theme_engine.resolve_ui_icon(
                key,
                self._ui_theme_mode(),
                is_premium=self._user_is_premium(),
                fallback=fallback,
            )
        return fallback

    @staticmethod
    def _ascii_bar(pct: float, width: int = 10) -> str:
        if gnx_theme_engine:
            return gnx_theme_engine.ascii_bar(pct, width=width)
        val = max(0.0, min(100.0, float(pct or 0.0)))
        filled = max(0, min(width, int(round(val / 100.0 * width))))
        return "▰" * filled + "▱" * (width - filled)

    @staticmethod
    def _minimal_bar(pct: float, width: int = 8) -> str:
        if gnx_theme_engine:
            return gnx_theme_engine.minimal_bar(pct, width=width)
        val = max(0.0, min(100.0, float(pct or 0.0)))
        filled = max(0, min(width, int(round(val / 100.0 * width))))
        return "━" * filled + "─" * (width - filled)

    @staticmethod
    def _ui_ascii_panel(title: str, sections: list, footer: str = "G E M I N I   N E X U S") -> str:
        if gnx_theme_engine:
            return gnx_theme_engine.ui_ascii_panel(title, sections, footer=footer)
        return "\n".join(str(s) for s in sections if s)

    def _hint(self, command: str, html: bool = True) -> str:
        get = getattr(self, "get_prefix", None)
        prefix = str(get() or ".") if callable(get) else "."
        return (utils.escape_html(prefix) if html else prefix) + command

    def _own_prefix(self, text, plain: bool = False):
        if not isinstance(text, str):
            return text
        prefix = self._hint("")
        if prefix == ".":
            return text
        shown = _command_hint_re(type(self), not plain).sub(lambda m: prefix, text)
        if isinstance(text, RichPanelText):
            return RichPanelText(shown, [self._own_prefix(part, plain) for part in text.sections])
        return shown

    def _apply_ui_theme_text(self, text: str, *, promote_leading: bool = False) -> str:
        text = self._own_prefix(text)
        if gnx_theme_engine:
            return gnx_theme_engine.apply_ui_theme_text(
                text,
                self._ui_theme_mode(),
                is_premium=self._user_is_premium(),
                promote_leading=promote_leading,
            )
        return self._normalize_tg_emoji(text)

    def _supports_button_emoji(self) -> bool:
        return hasattr(getattr(self, "inline", None), "_get_button_emoji_id")

    def _theme_buttons(self, reply_markup):
        if not reply_markup or not gnx_theme_engine:
            return reply_markup
        return gnx_theme_engine.theme_buttons(
            reply_markup,
            self._ui_theme_mode(),
            is_premium=self._user_is_premium(),
            supports_button_emoji=self._supports_button_emoji(),
        )

    async def _ui_answer(self, target, text=None, **kwargs):
        if "reply_markup" in kwargs and kwargs["reply_markup"] is not None:
            kwargs["reply_markup"] = self._theme_buttons(kwargs["reply_markup"])
        if isinstance(text, str):
            text = self._apply_ui_theme_text(text, promote_leading=True)
        return await utils.answer(target, text, **kwargs)

    async def _ui_edit(self, entity, text=None, reply_markup=_UI_EDIT_UNSET, **kwargs):
        themed_text = self._apply_ui_theme_text(text, promote_leading=True) if isinstance(text, str) else text
        if reply_markup is not self._UI_EDIT_UNSET:
            kwargs["reply_markup"] = self._theme_buttons(reply_markup) if reply_markup is not None else None
        if "reply_markup" in kwargs and isinstance(themed_text, str) and set(kwargs) == {"reply_markup"}:
            return await self._panel_edit(entity, themed_text, kwargs["reply_markup"])
        return await entity.edit(themed_text, **kwargs)

    @staticmethod
    async def _rich_edit_inline_on_its_dc(bot, html, markdown, inline_message_id, reply_markup, rich_message=None) -> bool:
        client = getattr(bot, "client", None)
        try:
            msg_id = bot._coerce_inline_message_id(inline_message_id)
            target_dc = getattr(msg_id, "dc_id", None)
            home_dc = getattr(getattr(client, "session", None), "dc_id", None)
            if not target_dc or not home_dc or target_dc == home_dc or not hasattr(client, "_borrow_exported_sender"):
                return False
            from herokutl.tl.functions.messages import EditInlineBotMessageRequest

            request = EditInlineBotMessageRequest(
                id=msg_id,
                message=bot._rich_fallback_text(html, markdown, rich_message),
                no_webpage=True,
                rich_message=bot._rich_input(html, markdown, rich_message),
                reply_markup=bot._build_reply_markup(reply_markup),
            )
        except Exception:
            return False
        sender = await client._borrow_exported_sender(target_dc)
        try:
            await client._call(sender, request)
        finally:
            await client._return_exported_sender(sender)
        return True

    def _inline_id_of(self, entity):
        own = getattr(entity, "inline_message_id", None)
        if own:
            return own
        units = getattr(getattr(self, "inline", None), "_units", None) or {}
        return (units.get(getattr(entity, "unit_id", None)) or {}).get("inline_message_id") or None

    @staticmethod
    def _bot_chat_msg_of(entity):
        if entity is None or getattr(entity, "peer_id", None) is not None or getattr(entity, "out", False):
            return None
        chat_id = getattr(entity, "chat_id", None)
        msg_id = getattr(entity, "message_id", None) or getattr(entity, "id", None)
        if isinstance(chat_id, int) and isinstance(msg_id, int) and msg_id > 0:
            return (chat_id, msg_id)
        return None

    async def _rich_edit_inline(self, entity, *, html=None, markdown=None, rich_message=None, reply_markup=None) -> None:
        bot = self.inline.bot
        if rich_message is not None:
            kw = {"rich_message": rich_message}
        elif html is not None:
            kw = {"html": html}
        else:
            kw = {"markdown": markdown}
        inline_id = self._inline_id_of(entity)
        if not inline_id:
            bot_ref = self._bot_chat_msg_of(entity)
            if not bot_ref:
                raise ValueError("No inline_message_id or bot chat_id/message_id for rich edit")
            chat_id, message_id = bot_ref
            try:
                await bot.edit_rich_message(**kw, chat_id=chat_id, message_id=message_id, reply_markup=reply_markup)
            except Exception as exc:
                if "MessageNotModified" in type(exc).__name__ or "NOT_MODIFIED" in str(exc).upper():
                    return
                raise
            return
        try:
            if not await self._rich_edit_inline_on_its_dc(
                bot, html, markdown, inline_id, reply_markup, rich_message=rich_message
            ):
                await bot.edit_rich_message(**kw, inline_message_id=inline_id, reply_markup=reply_markup)
            return
        except Exception as exc:
            if "MessageNotModified" in type(exc).__name__ or "NOT_MODIFIED" in str(exc).upper():
                return
            unit = self.inline._units.get(getattr(entity, "unit_id", None)) or {}
            chat_id, message_id = unit.get("chat"), unit.get("message_id")
            if not (chat_id and message_id):
                raise
            first_exc = exc
        try:
            await bot.edit_rich_message(**kw, chat_id=chat_id, message_id=message_id, reply_markup=reply_markup)
        except Exception as exc:
            if "MessageNotModified" in type(exc).__name__ or "NOT_MODIFIED" in str(exc).upper():
                return
            raise first_exc from exc

    def _rich_panel_text(self, text, sections):
        return RichPanelText(text, sections)

    def _rich_panel_source(self, text, reply_markup):
        sections = getattr(text, "sections", None)
        if sections:
            blocks, all_rows = [], []
            for sec in sections:
                if isinstance(sec, str):
                    if sec.strip():
                        blocks.append(sec.strip())
                    continue
                rows = [list(r) for r in (sec or []) if r]
                if rows:
                    btn_html = self._rich_buttons_html(rows)
                    if btn_html:
                        blocks.append(btn_html)
                        all_rows.extend(rows)
            return "\n\n".join(blocks), all_rows
        html_blocks = self._rich_panel_html(text)
        if not html_blocks:
            return "", []
        rows = (self.inline._validate_markup(reply_markup) or []) if reply_markup is not None else []
        rows = [list(r) for r in rows]
        buttons_html = self._rich_buttons_html(rows) if rows else ""
        if buttons_html:
            html_blocks += "\n\n" + buttons_html
        return html_blocks, rows

    async def _panel_open_rich(self, message, text, reply_markup):
        if not (self._rich_enabled() and isinstance(text, str) and text.strip()):
            return None
        try:
            html_blocks, rows = self._rich_panel_source(text, reply_markup)
            if not html_blocks or len(html_blocks.encode("utf-8")) > 32000:
                return None
            kwargs = {"text": "⌛", "message": message, "silent": True}
            reply_to = self._rich_reply_to(message)
            if reply_to:
                kwargs["reply_to"] = reply_to
            form = await asyncio.wait_for(self.inline.form(**kwargs), timeout=8.5)
            if not form:
                return None
        except Exception as exc:
            logger.info("rich: panel opens as HTML: %s", str(exc)[:200])
            return None
        try:
            await self._rich_edit_inline(form, html=html_blocks)
            unit = self.inline._units.get(getattr(form, "unit_id", None))
            if unit is not None:
                unit["buttons"] = rows
                unit["text"] = str(text)
        except Exception as exc:
            logger.info("rich: panel stays HTML: %s", str(exc)[:200])
            with contextlib.suppress(Exception):
                await form.edit(str(text), reply_markup=reply_markup)
        return form

    def _release_stale_unit_callbacks(self, unit, new_rows=None) -> None:
        if not isinstance(unit, dict):
            return
        inline = getattr(self, "inline", None)
        custom_map = getattr(inline, "_custom_map", None)
        if not isinstance(custom_map, dict):
            return
        old_keys = {
            btn.get("_callback_data")
            for row in (unit.get("buttons") or [])
            if isinstance(row, list)
            for btn in row
            if isinstance(btn, dict) and btn.get("_callback_data")
        }
        if not old_keys:
            return
        new_keys = {
            btn.get("_callback_data")
            for row in (new_rows or [])
            if isinstance(row, list)
            for btn in row
            if isinstance(btn, dict) and btn.get("_callback_data")
        }
        for stale in old_keys - new_keys:
            custom_map.pop(stale, None)

    async def _panel_try_rich(self, entity, text: str, reply_markup) -> bool:
        inline_id = self._inline_id_of(entity)
        bot_ref = None if inline_id else self._bot_chat_msg_of(entity)
        bot = getattr(getattr(self, "inline", None), "bot", None)
        if not (inline_id or bot_ref) or bot is None or not hasattr(bot, "edit_rich_message"):
            return False
        try:
            html_blocks, rows = self._rich_panel_source(text, reply_markup)
            if not html_blocks or len(html_blocks.encode("utf-8")) > 32000:
                return False
            await self._rich_edit_inline(entity, html=html_blocks)
            unit = self.inline._units.get(getattr(entity, "unit_id", None))
            if unit is not None:
                self._release_stale_unit_callbacks(unit, rows)
                unit["buttons"] = rows
                unit["text"] = str(text)
            return True
        except Exception as exc:
            logger.info("rich: panel stays HTML: %s", str(exc)[:200])
            return False

    async def _panel_edit(self, entity, text, reply_markup=None):
        text = self._own_prefix(text)
        if self._rich_enabled() and isinstance(text, str) and text.strip():
            if await self._panel_try_rich(entity, text, reply_markup):
                return True
        return await entity.edit(text, reply_markup=self._theme_buttons(reply_markup))

    def _rich_reply_to(self, message):
        if self._rich_enabled() and isinstance(message, Message) and getattr(message, "out", False):
            return getattr(message, "id", None)
        return None

    async def _panel_form(self, **kwargs):
        if "text" in kwargs:
            kwargs["text"] = self._own_prefix(kwargs["text"])
        if set(kwargs) <= {"text", "message", "reply_markup"}:
            form = await self._panel_open_rich(kwargs.get("message"), kwargs.get("text"), kwargs.get("reply_markup"))
            if form:
                return form
        if not kwargs.get("reply_to"):
            reply_to = self._rich_reply_to(kwargs.get("message"))
            if reply_to:
                kwargs["reply_to"] = reply_to
        form = await self.inline.form(**kwargs)
        text = kwargs.get("text")
        if form and self._rich_enabled() and isinstance(text, str):
            with contextlib.suppress(Exception):
                await self._panel_try_rich(form, text, kwargs.get("reply_markup"))
        return form

    @staticmethod
    def _render_header_template(template: str, variables: dict, *, is_live: bool = False) -> str:
        if gnx_renderer:
            return gnx_renderer.render_header_template(template, variables, is_live=is_live)
        return str(template or "")

    def _normalize_tg_emoji(self, text: str) -> str:
        if gnx_theme_engine:
            return gnx_theme_engine.normalize_tg_emoji(
                text,
                self._ui_theme_mode(),
                is_premium=self._user_is_premium(),
            )
        return str(text or "")

    @staticmethod
    def _rendered_len(html_text: str) -> int:
        if gnx_renderer:
            return gnx_renderer.default_rendered_len(html_text)
        return len(re.sub(r"<[^>]+>", "", str(html_text or "")))

    def _clamp_rendered_html(self, html_text: str, max_chars: int = 4000) -> str:
        if gnx_renderer:
            return gnx_renderer.clamp_rendered_html(
                html_text,
                max_chars=max_chars,
                rendered_len_fn=self._rendered_len,
            )
        return html_text

    def _get_user_tz(self):
        tz_name = self.config.get("timezone", "Europe/Moscow") or "Europe/Moscow"
        if pytz:
            try:
                return pytz.timezone(tz_name)
            except Exception:
                pass
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(tz_name)
        except Exception:
            return timezone.utc

    def _apply_timezone_env(self):
        tz_name = self.config.get("timezone", "Europe/Moscow") or "Europe/Moscow"
        if gnx_tz_utils:
            gnx_tz_utils.apply_process_timezone(str(tz_name))
            return
        os.environ["TZ"] = str(tz_name)
        with contextlib.suppress(Exception):
            time.tzset()

    def _format_datetime_user_tz(self, date_value, fmt: str = "%Y-%m-%d %H:%M") -> str:
        if not hasattr(date_value, "strftime"):
            return "unknown time"
        try:
            user_tz = self._get_user_tz()
            local_dt = date_value.astimezone(user_tz) if getattr(date_value, "tzinfo", None) else (
                user_tz.localize(date_value) if hasattr(user_tz, "localize") else date_value
            )
            return local_dt.strftime(fmt)
        except Exception:
            try:
                return date_value.strftime(fmt)
            except Exception:
                return str(date_value)

    def _format_memory_indicator(self, pairs_count: int, is_global: bool = False, full_mem: bool = False, is_premium: bool = None, auto_win: int = None, memory_slice: tuple = None, notes_count: int = 0, manual_win: int = None) -> str:
        max_hist = self.config.get("max_history_length", 800)
        win_on = bool(self.config.get("sliding_window"))
        win_size = int(self.config.get("sliding_window_size") or 5)
        if self._is_minimal_layout():
            base_m = f"global/{pairs_count}" if is_global else (f"{pairs_count}/∞" if max_hist == 0 else f"{pairs_count}/{max_hist}")
            m_parts = [base_m]
            if memory_slice and len(memory_slice) >= 2:
                m_parts.append(f"{memory_slice[0]}-{memory_slice[1]}")
            elif full_mem:
                m_parts.append("full")
            elif auto_win is not None:
                m_parts.append(f"w{win_size}·auto:{auto_win}" if win_on else f"auto:{auto_win}")
            elif manual_win is not None:
                m_parts.append(f"w{win_size}·man:{manual_win}" if win_on else f"man:{manual_win}")
            elif win_on:
                m_parts.append(f"w{win_size}")
            if notes_count > 0:
                m_parts.append(f"n{notes_count}")
            return " · ".join(m_parts)
        if is_premium is None:
            is_premium = self._user_is_premium()

        if is_premium:
            brain_icon = '<tg-emoji emoji-id="5116599934203724812">🧠</tg-emoji>'
            globe_icon = '<tg-emoji emoji-id="5776233299424843260">🌍</tg-emoji>'
            lock_icon = '<tg-emoji emoji-id="5409282701087769434">🔒</tg-emoji>'
            unlock_icon = '<tg-emoji emoji-id="5409282701087769434">🔓</tg-emoji>'
            note_icon = '<tg-emoji emoji-id="5352957447701047124">📝</tg-emoji>'
            global_label = '<b><i>GLOBAL</i></b>'
        else:
            brain_icon = "🧠"
            globe_icon = "🌍"
            lock_icon = "🔒"
            unlock_icon = "🔓"
            note_icon = "📝"
            global_label = "GLOBAL"

        if is_global:
            inner = f"{globe_icon} {global_label}/{pairs_count}"
        elif max_hist == 0:
            inner = f"{pairs_count}/∞"
        else:
            inner = f"{pairs_count}/{max_hist}"

        if memory_slice and len(memory_slice) >= 2:
            inner += f" · {lock_icon} {memory_slice[0]}-{memory_slice[1]}"
        elif full_mem:
            inner += f" · {unlock_icon} FULL"
        elif auto_win is not None:
            if win_on:
                inner += f" · {lock_icon} {win_size} (авто: {auto_win})"
            else:
                inner += f" · {lock_icon} авто: {auto_win}"
        elif manual_win is not None:
            if win_on:
                inner += f" · {lock_icon} {win_size} (вручную: {manual_win})"
            else:
                inner += f" · {lock_icon} вручную: {manual_win}"
        elif win_on:
            inner += f" · {lock_icon} {win_size}"

        if notes_count > 0:
            inner += f" · {note_icon} {notes_count}"

        return f"{brain_icon} [ {inner} ]"

    async def _call_inline_form_compat(
        self,
        *,
        text: str,
        message: Message,
        reply_markup: list,
        silent: bool = True,
        timeout: float = 8.5,
        reply_to=None,
    ):
        kwargs = {
            "text": text,
            "message": message,
            **({"reply_to": reply_to} if reply_to else {}),
            "reply_markup": self._theme_buttons(reply_markup),
            "silent": silent,
        }
        use_fast_open = False
        try:
            sig = inspect.signature(self.inline.form)
            use_fast_open = "fast_open" in sig.parameters or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
            )
        except Exception:
            use_fast_open = False
        if use_fast_open:
            kwargs["fast_open"] = True
        try:
            return await asyncio.wait_for(self.inline.form(**kwargs), timeout=timeout)
        except TypeError as exc:
            if "fast_open" in kwargs and "fast_open" in str(exc):
                kwargs.pop("fast_open", None)
                return await asyncio.wait_for(self.inline.form(**kwargs), timeout=timeout)
            raise

    async def _open_fast_panel(self, message: Message, text: str, reply_markup: list, timeout: float = 8.5):
        themed_text = self._apply_ui_theme_text(text, promote_leading=True)
        if getattr(text, "sections", None):
            themed_text = RichPanelText(themed_text, self._own_prefix(text).sections)
        themed_markup = self._theme_buttons(reply_markup)
        form = await self._panel_open_rich(message, themed_text, themed_markup)
        if form:
            return form
        try:
            form = await self._call_inline_form_compat(
                text=themed_text,
                message=message,
                reply_markup=themed_markup,
                silent=True,
                timeout=timeout,
                reply_to=self._rich_reply_to(message),
            )
        except Exception:
            form = False
        if not form:
            await utils.answer(message, themed_text)
        elif self._rich_enabled():
            with contextlib.suppress(Exception):
                await self._panel_try_rich(form, themed_text, themed_markup)
        return form

    async def _open_inline_status_form(self, message: Message, initial_text: str, reply_to=None):
        t0 = time.monotonic()
        opening_html = self._normalize_tg_emoji(
            '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>открываю инлайн форму ответа</b>'
        )
        if self._rich_enabled():
            opening_html = self._normalize_tg_emoji('<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <i>думаю…</i>')
            if isinstance(message, Message) and getattr(message, "out", False) and getattr(message, "id", None):
                reply_to = message.id
        status_msg = None
        try:
            status_msg = await asyncio.wait_for(
                self.inline.form(
                    text=opening_html,
                    message=message,
                    reply_to=reply_to,
                    silent=True,
                ),
                timeout=8.5,
            )
        except asyncio.TimeoutError:
            logger.warning(
                "inline.form timed out (>8.5s) in chat %s; falling back to regular message.",
                utils.get_chat_id(message),
            )
            status_msg = None
        except Exception as exc:
            logger.debug("inline.form failed in chat %s: %s", utils.get_chat_id(message), exc)
            status_msg = None

        t_form = time.monotonic() - t0
        if t_form > 1.5:
            logger.warning("Slow inline.form in chat %s: %.2fs", utils.get_chat_id(message), t_form)

        if status_msg:
            return status_msg

        fallback_text = initial_text if self.config.get("streaming", True) else opening_html
        status_msg = await self._ui_answer(message, fallback_text)
        if isinstance(status_msg, list) and status_msg:
            status_msg = status_msg[0]
        if status_msg and hasattr(status_msg, "chat_id") and hasattr(status_msg, "id"):
            with contextlib.suppress(Exception):
                fetched = await self.client.get_messages(status_msg.chat_id, ids=status_msg.id)
                if fetched:
                    status_msg = fetched
        return status_msg
