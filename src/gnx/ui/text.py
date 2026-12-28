"""Разметка, страницы, ошибки и тексты справки."""

import re
import socket
import asyncio
import aiohttp
import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl.tl.types import DocumentAttributeSticker, Message
from herokutl.utils import get_display_name
from markdown_it import MarkdownIt
from gnx import net_egress as gnx_net_egress
from gnx.ui import renderer as gnx_renderer
from ..base import _scrub_secrets, google_exceptions, logger


class UiTextMixin:
    def _help_block(self, title: str, *lines: str) -> str:
        body = "\n".join(str(line) for line in lines if str(line).strip()).strip()
        tokens = re.split(r'(<tg-emoji\s+[^>]+>.*?</tg-emoji>)', str(title), flags=re.DOTALL)
        clean_title = "".join(
            tok if (tok.startswith('<tg-emoji') and tok.endswith('</tg-emoji>')) else utils.escape_html(tok)
            for tok in tokens
        )
        return f"<blockquote expandable><b>{clean_title}</b>\n{body}</blockquote>"

    def _gstat_help_text(self) -> str:
        return "\n\n".join(
            [
                "<b>📊 gstat</b> <i>Сводки и диагностические статусы модуля.</i>",
                self._help_block(
                    "1. Основное",
                    "<code>.ggen stat</code> - статистика текущей сессии (запросы, токены, время).",
                    "<code>.ggen stat build</code> / <code>.ggen stat info</code> - архитектура GeminiNexus (или <code>.ggen info</code>).",
                    "<code>.ggen stat reset</code> - сбросить накопленную статистику сессии.",
                    "<code>.ggen stat runtime</code> - runtime-состояние модуля.",
                    "<code>.ggen stat config</code> - быстрый snapshot настроек.",
                ),
                self._help_block(
                    "2. Провайдеры и ключи",
                    "<code>.ggen stat providers</code> - провайдеры, модели и возможности.",
                    "<code>.ggen stat keys</code> - краткий статус ключей по провайдерам.",
                    "<code>.ggen skey check ...</code> - полноценная проверка ключей.",
                ),
            ]
        )

    def _gmem_help_text(self) -> str:
        return "\n\n".join(
            [
                "<b>🧠 gmem</b> <i>Управление памятью, историей и импортом/экспортом.</i>",
                self._help_block(
                    "1. Просмотр и поиск",
                    "<code>.gmem show</code> - память текущего чата.",
                    "<code>.gmem show auto</code> - память gauto.",
                    "<code>.gmem find слово</code> - поиск по истории.",
                    "<code>.gmem chats</code> - чаты с сохраненной памятью.",
                ),
                self._help_block(
                    "2. Очистка",
                    "<code>.gmem clear</code> - очистить память текущего scope.",
                    "<code>.gmem clear global</code> - только общая память.",
                    "<code>.gmem clear auto</code> - память gauto текущего чата.",
                    "<code>.gmem reset [global/auto]</code> - полная очистка.",
                    "<code>.gmem del [N] [global/auto]</code> - удалить последние N пар.",
                ),
                self._help_block(
                    "3. Импорт, экспорт, режим",
                    "<code>.gmem export [-s] [auto/global]</code>",
                    "<code>.gmem import [auto/global]</code> - ответом на json-файл.",
                    "<code>.gmem on</code> / <code>.gmem off</code> - память в текущем чате.",
                    "<i>Глобальная память как и раньше импортируется только в Saved Messages.</i>",
                ),
                self._help_block(
                    "4. Заметки, окно, сжатие и промпты",
                    "<code>.gmem notes [add/del/clear]</code> - заметки ИИ вне окна.",
                    "<code>.gmem compact [keep=N]</code> - сжать рабочую сессию.",
                    "<code>.gmem window [on/off/N]</code> - скользящее окно контекста.",
                    "<code>.gmem themes [лист/cfg/reindex]</code> - векторные главы памяти.",
                    "<code>.gmem kb &lt;add/list/forget&gt;</code> - база знаний.",
                    "<code>.gmem prompt</code> / <code>.gmem presets</code> - системный промпт и пресеты.",
                    "<code>.gmem ch [chat] &lt;N&gt; &lt;вопрос&gt;</code> - анализ истории чата.",
                ),
            ]
        )

    def _cli_label(self, cli_provider: str) -> str:
        return {
            "agy": "Antigravity (agy)",
            "claude_code": "Claude Code",
            "opencode": "OpenCode",
            "codex": "Codex (OpenAI)",
            "gh_copilot": "GitHub Copilot",
            "qwen_cli": "Qwen Code",
        }.get(cli_provider, cli_provider)

    def _hide_proxy_address(self, text, extra: str = "") -> str:
        if not gnx_net_egress:
            return str(text)
        raws = [str(self.config.get(k, "") or "") for k in ("proxy", "keycheck_proxy", "ag_unlocker_proxy")]
        return gnx_net_egress.hide_proxy_address(text, raws + [extra])

    def _handle_error(self, e: Exception) -> str:
        return self._own_prefix(self._hide_proxy_address(self._error_text(e)), plain=True)

    def _error_text(self, e: Exception) -> str:
        logger.exception("Gemini execution error")
        if isinstance(e, asyncio.TimeoutError):
            return self.strings["api_timeout"]
        if isinstance(e, RuntimeError) and "Все ключи исчерпали квоту" in str(e):
             return self.strings["all_keys_exhausted"].format(len(self.api_keys))
        if isinstance(e, google_exceptions.GoogleAPIError):
            msg = _scrub_secrets(str(e))
            if any(marker in msg.lower() for marker in ["prohibited use", "sensitive words", "the prompt could not be submitted", "стоп-слово", "стоп слово"]):
                return "⚠️ <b>В тексте обнаружено стоп-слово, перефразируйте текст.</b>"
            if "quota" in msg.lower() or "exceeded" in msg.lower():
                model_name = self.config.get("model_name", "unknown")
                model_name_match = re.search(r'key: "model"\s+value: "([^"]+)"', msg)
                if model_name_match:
                    model_name = model_name_match.group(1)
                return (
                    f"❗️ <b>Превышен лимит Google Gemini API для модели <code>{utils.escape_html(model_name)}</code>.</b>"
                    "\n\nЧаще всего это происходит на бесплатном тарифе. Вы можете:\n"
                    "• Подождать, пока лимит сбросится (обычно раз в сутки).\n"
                    "• Проверить свой тарифный план в <a href='https://aistudio.google.com/app/billing'>Google AI Studio</a>.\n"
                    "• Узнать больше о лимитах <a href='https://ai.google.dev/gemini-api/docs/rate-limits'>здесь</a>.\n\n"
                    f"<b>Детали ошибки:</b>\n<code>{utils.escape_html(msg)}</code>"
                )
            if "500 An internal error has occurred" in msg:
                return (
                    "❗️ <b>Ошибка 500 от Google API.</b>\n"
                    "Это значит, что формат медиа (файл или еще что то) который ты отправил, не поддерживается.\n"
                    "Такое случается, по такой причине:\n  "
                    "• Если формат файла в принципе не поддерживается Gemini/Гуглом.\n  "
                    "• Временный сбой на серверах Google. Попробуйте повторить запрос позже."
                )
            if "User location is not supported for the API use" in msg or "location is not supported" in msg:
                return (
                    '❗️ <b>В данном регионе Gemini API не доступен.</b>\n'
                    'Скачайте VPN (для пк/тел) или поставьте прокси (платный/бесплатный).\n'
                    'Или воспользуйтесь инструкцией <a href="https://t.me/SenkoGuardianModules/23">вот тут</a>\n'
                    'А для тех у кого UserLand инструкция <a href="https://t.me/SenkoGuardianModules/35">тут</a>'
                )
            if "API key not valid" in msg:
                return self.strings["invalid_api_key"]
            if "blocked" in msg.lower():
                return self.strings["blocked_error"].format(utils.escape_html(msg))
            return self.strings["api_error"].format(utils.escape_html(msg))
        if isinstance(e, (OSError, aiohttp.ClientError, socket.timeout)):
            return "❗️ <b>Сетевая ошибка:</b>\n<code>{}</code>".format(utils.escape_html(_scrub_secrets(str(e))))
        msg = _scrub_secrets(str(e))
        if any(marker in msg.lower() for marker in ["prohibited use", "sensitive words", "the prompt could not be submitted", "стоп-слово", "стоп слово"]):
            return "⚠️ <b>В тексте обнаружено стоп-слово, перефразируйте текст.</b>"
        if "No API_KEY or ADC found" in msg or "GOOGLE_API_KEY environment variable" in msg or "genai.configure(api_key" in msg:
            return self.strings["no_api_key"]
        return self.strings["generic_error"].format(utils.escape_html(msg))

    @staticmethod
    def _strip_blocks(text: str, opener: str, closer: str) -> str:
        parts, pos = [], 0
        while True:
            start = text.find(opener, pos)
            if start < 0:
                break
            end = text.find(closer, start + len(opener))
            if end < 0:
                break
            parts.append(text[pos:start])
            pos = end + len(closer)
        parts.append(text[pos:])
        return "".join(parts)

    def _markdown_to_html(self, text: str) -> str:
        text = self._strip_blocks(text, "<think>", "</think>")
        text = self._strip_blocks(text, "<thought>", "</thought>")
        text = re.sub(r"(?i)<br\s*/?>", "\n", text)
        def heading_replacer(match): level=len(match.group(1)); title=match.group(2).strip(); indent="   " * (level - 1); return f"{indent}<b>{title}</b>"
        text=re.sub(r"^(#+)\s+(.*)", heading_replacer, text, flags=re.MULTILINE)
        def list_replacer(match): indent=match.group(1); return f"{indent}• "
        text=re.sub(r"^([ \t]*)[-*+]\s+", list_replacer, text, flags=re.MULTILINE)
        def _strip_emojis_in_code_fences(match):
            block = match.group(0)
            cleaned = re.sub(r"<(?:tg-)?emoji[^>]*>(.*?)</(?:tg-)?emoji>", r"\1", block, flags=re.DOTALL | re.IGNORECASE)
            cleaned = re.sub(r"</?(?:tg-)?emoji[^>]*>", "", cleaned, flags=re.IGNORECASE)
            return cleaned

        text = re.sub(r"```[\s\S]*?(?:```|$)", _strip_emojis_in_code_fences, text)
        text = re.sub(r"`[^`\n]+(?:`|$)", _strip_emojis_in_code_fences, text)

        md = MarkdownIt("commonmark", {"html": True, "linkify": True, "breaks": True})
        md.enable("strikethrough"); md.disable("hr"); md.disable("heading"); md.disable("list")
        html_text = md.render(text)
        html_text = re.sub(r"<p>(<pre>[\s\S]*?</pre>)</p>", r"\1", html_text, flags=re.DOTALL)
        html_text = html_text.replace("<p>", "").replace("</p>", "\n\n")
        html_text = re.sub(r"(?i)<br\s*/?>\n?", "\n", html_text)
        html_text = re.sub(r"\n{3,}", "\n\n", html_text).strip()
        return html_text

    def _format_response_with_smart_separation(self, text: str, use_quotes: bool = True, expandable: bool = True) -> str:
        if use_quotes and gnx_renderer and "<blockquote" in str(text or "").lower():
            text = gnx_renderer.flatten_blockquotes(text)
        pattern = r"(<pre.*?>[\s\S]*?</pre>)"
        parts = re.split(pattern, text, flags=re.DOTALL)
        result_parts = []
        quote_open = '<blockquote expandable="true">' if expandable else '<blockquote>'
        for i, part in enumerate(parts):
            if not part or part.isspace():
                continue
            if i % 2 == 1:
                result_parts.append(part.strip())
            else:
                stripped_part = part.strip()
                if stripped_part:
                    if use_quotes:
                        result_parts.append(f"{quote_open}{stripped_part}</blockquote>")
                    else:
                        result_parts.append(stripped_part)
        return "\n\n".join(result_parts)

    def _get_inline_buttons(
        self,
        chat_id,
        base_message_id,
        orch_trace_uid: str = None,
        orch_contrib_count: int = 0,
        think_uid: str = None,
    ):
        if chat_id is None or base_message_id is None:
            return None
        try:
            int(chat_id)
            int(base_message_id)
        except (ValueError, TypeError):
            return None
        is_min = self._is_minimal_layout()
        if is_min:
            clear_lbl = "× " + (re.sub(r"^[^\wА-Яа-яЁё\u3040-\u9fff]+\s*", "", self.strings["btn_clear"]) or "Очистить")
            regen_lbl = "↻ " + (re.sub(r"^[^\wА-Яа-яЁё\u3040-\u9fff]+\s*", "", self.strings["btn_regenerate"]) or "Другой ответ")
            orch_lbl = f"Ответы моделей ({orch_contrib_count})"
            think_lbl = "Размышление"
        else:
            clear_lbl = self.strings["btn_clear"]
            regen_lbl = self.strings["btn_regenerate"]
            orch_lbl = f"👁 Ответы моделей ({orch_contrib_count})"
            think_lbl = "🧠 Размышление"
        rows = [[
            {"text": clear_lbl, "callback": self._clear_callback, "args": (chat_id,)},
            {"text": regen_lbl, "data": f"gemini:regen:{chat_id}:{base_message_id}"},
        ]]
        if think_uid:
            rows.append([
                {"text": think_lbl, "data": f"gemini:think:{think_uid}:0"}
            ])
        if orch_trace_uid and orch_contrib_count > 0:
            rows.append([
                {"text": orch_lbl, "data": f"gemini:orch:{orch_trace_uid}:0"}
            ])
        return self._theme_buttons(rows)

    async def _clear_callback(self, call: InlineCall, chat_id: int):
        self._clear_history(chat_id, gauto=False)
        await self._panel_edit(call, self.strings["memory_cleared"], None)

    async def _get_recent_chat_text(self, chat_id: int, count: int = None, skip_last: bool = False) -> str:
        history_limit = count or self.config["impersonation_history_limit"]
        fetch_limit = history_limit + 1 if skip_last else history_limit
        chat_history_lines = []
        try:
            messages = await self.client.get_messages(chat_id, limit=fetch_limit)
            if skip_last and messages:
                messages = messages[1:]
            for msg in messages:
                if not msg:
                    continue
                if not msg.text and not msg.sticker and not msg.photo and not (msg.media and not hasattr(msg.media, "webpage")):
                    continue
                sender = await msg.get_sender()
                sender_name = get_display_name(sender) if sender else "Unknown"
                text_content = msg.text or ""
                if msg.sticker and hasattr(msg.sticker, 'attributes'):
                    alt_text = next((attr.alt for attr in msg.sticker.attributes if isinstance(attr, DocumentAttributeSticker)), None)
                    text_content += f" [Стикер: {alt_text or '?'}]"
                elif msg.photo:
                    text_content += " [Фото]"
                elif msg.document and not hasattr(msg.media, "webpage"):
                    text_content += " [Файл]"
                if text_content.strip():
                    chat_history_lines.append(f"{sender_name}: {text_content.strip()}")
        except Exception as e:
            logger.warning(f"Не удалось получить историю для авто-ответа: {e}")
        return "\n".join(reversed(chat_history_lines))

    def _paginate_text(self, text: str, limit: int, first_limit: int = None) -> list:
        pages = []
        current_page_lines = []
        current_len = 0
        in_code_block = False
        current_code_lang = ""
        current_limit = first_limit if (first_limit and first_limit > 200) else limit
        lines = text.split('\n')
        for line in lines:
            line_len = len(line) + 1
            stripped = line.strip()
            if stripped.startswith("```"):
                if in_code_block:
                    in_code_block = False
                    current_code_lang = ""
                else:
                    in_code_block = True
                    current_code_lang = stripped.replace("```", "").strip()
            if current_len + line_len > current_limit:
                if current_page_lines:
                    if in_code_block:
                        current_page_lines.append("```")
                    pages.append("\n".join(current_page_lines))
                    current_page_lines = []
                    current_len = 0
                    current_limit = limit
                    if in_code_block:
                        header = f"```{current_code_lang}"
                        current_page_lines.append(header)
                        current_len += len(header) + 1
                if line_len > current_limit:
                    chunks = [line[i:i+current_limit] for i in range(0, len(line), current_limit)]
                    for chunk in chunks:
                        if current_len + len(chunk) > current_limit:
                            pages.append("\n".join(current_page_lines))
                            current_page_lines = [chunk]
                            current_len = len(chunk)
                            current_limit = limit
                        else:
                            current_page_lines.append(chunk)
                            current_len += len(chunk)
                    continue
            current_page_lines.append(line)
            current_len += line_len
        if current_page_lines:
            pages.append("\n".join(current_page_lines))
        return pages

    async def _render_page(self, uid, page_num, entity):
        data = self.pager_cache.get(uid)
        if not data:
            if isinstance(entity, InlineCall):
                with contextlib.suppress(Exception):
                    await entity.edit(
                        "⚠️ <b>Сессия истекла или бот был перезагружен с потерей данных.</b>",
                        reply_markup=self._theme_buttons([[{"text": "🗑 Удалить", "data": f"gemini:close:{uid}"}]])
                    )
            return
        chunks = data["chunks"]
        total = data["total"]
        chat_id = data.get("chat_id")
        base_msg_id = data.get("msg_id")
        raw_text_chunk = chunks[page_num] if 0 <= page_num < len(chunks) else chunks[0]
        safe_text = self._markdown_to_html(raw_text_chunk)
        is_min = self._is_minimal_layout()
        formatted_body = self._format_response_with_smart_separation(safe_text, use_quotes=True)
        tool_html = data.get("tool_html", "")

        if page_num == 0:
            header = data.get("header", "")
        else:
            compact = data.get("compact_header", "")
            if compact:
                header = f"{compact} <i>(лист {page_num + 1}/{total})</i>"
            else:
                header = data.get("header", "")

        page_content = f"{header}\n{formatted_body}"
        if tool_html and (page_num == total - 1 or data.get("pin_tool")) and (self._rendered_len(page_content) + self._rendered_len(tool_html) + 2 <= 4000):
            page_content += f"\n\n{tool_html}"
        text_to_show = self._normalize_tg_emoji(page_content)
        text_to_show = self._clamp_rendered_html(text_to_show, max_chars=4000)

        nav_row = []
        if page_num > 0:
            nav_row.append({
                "text": "‹" if is_min else "◀️",
                "data": f"gemini:pg:{uid}:{page_num - 1}"
            })
        nav_row.append({"text": f"{page_num + 1}/{total}", "data": "gemini:noop"})
        if page_num < total - 1:
            nav_row.append({
                "text": "›" if is_min else "▶️",
                "data": f"gemini:pg:{uid}:{page_num + 1}"
            })
        extra_row = [{"text": "× Закрыть" if is_min else "❌ Закрыть", "data": f"gemini:close:{uid}"}]
        if chat_id and base_msg_id:
             extra_row.append({
                "text": "↻" if is_min else "🔄",
                "data": f"gemini:regen:{chat_id}:{base_msg_id}"
            })
        rows = [nav_row, extra_row]
        if not data.get("private") and chat_id and base_msg_id and self.config.get("interactive_buttons", True):
            mem_rows = self._compact_button_rows(chat_id) + (
                [] if data.get("window_fixed") else self._window_button_rows(chat_id, base_msg_id, data.get("window_used"))
            )
            if mem_rows:
                rows.extend(mem_rows)
        if data.get("think_uid"):
            think_text = "Размышление" if is_min else "🧠 Размышление"
            rows.append([{"text": think_text, "data": f"gemini:think:{data['think_uid']}:0:{page_num}"}])
        if data.get("orch_uid") and data.get("orch_count"):
            orch_text = f"{'' if is_min else '👁 '}Ответы моделей ({data['orch_count']})"
            rows.append([{"text": orch_text, "data": f"gemini:orch:{data['orch_uid']}:0"}])
        buttons = self._theme_buttons(rows)

        edit_ok = False
        try:
            if hasattr(entity, "edit"):
                res = await entity.edit(text=text_to_show, reply_markup=buttons)
                if res is not False and res is not None:
                    edit_ok = True
        except Exception as e:
            if "FloodWait" in type(e).__name__:
                sec = getattr(e, "seconds", 5)
                logger.warning(f"FloodWait during pagination: waiting {sec} seconds")
                await asyncio.sleep(sec + 1)
                return await self._render_page(uid, page_num, entity)
            logger.debug("Render page edit with markup failed: %s", e)

        if not edit_ok:
            try:
                if isinstance(entity, InlineCall):
                    await entity.edit(text=text_to_show, reply_markup=buttons)
                    edit_ok = True
                elif isinstance(entity, Message):
                    form = await self.inline.form(text=text_to_show, message=entity, reply_markup=buttons)
                    if form:
                        edit_ok = True
            except Exception as e:
                logger.debug("Render page form/call failed: %s", e)

        if not edit_ok:
            try:
                res = await utils.answer(entity, text_to_show, reply_markup=buttons)
                if res is not False and res is not None:
                    edit_ok = True
            except Exception as e:
                logger.debug("Render page utils.answer failed: %s", e)

        if not edit_ok:
            real_chat = chat_id
            real_msg_id = None
            if entity and hasattr(entity, "unit_id") and hasattr(self, "inline") and hasattr(self.inline, "_units"):
                unit = self.inline._units.get(entity.unit_id) or {}
                real_chat = unit.get("chat") or real_chat
                real_msg_id = unit.get("message_id")
            if real_chat and real_msg_id:
                try:
                    await self.client.edit_message(real_chat, real_msg_id, text_to_show, parse_mode="html")
                    edit_ok = True
                except Exception as e:
                    if "MessageNotModified" in type(e).__name__:
                        edit_ok = True
                    logger.debug("Render page direct client.edit_message failed: %s", e)

        if not edit_ok:
            try:
                target_peer = chat_id or getattr(entity, "chat_id", None)
                if target_peer:
                    logger.warning("Render page all edits failed, sending fresh message to chat...")
                    sent = False
                    fb_no_emoji = re.sub(r'</?(?:tg-)?emoji[^>]*>', '', text_to_show)
                    plain = re.sub(r'<[^>]+>', '', text_to_show)[:4000]
                    if hasattr(self, "_is_bot_pm_chat"):
                        is_bot_pm = self._is_bot_pm_chat(target_peer)
                    else:
                        bot_id = getattr(getattr(self, "inline", None), "bot_id", None)
                        is_bot_pm = False
                        if isinstance(bot_id, int) and bot_id > 0:
                            cand = target_peer
                            if hasattr(cand, "user_id") and getattr(cand, "user_id", None) is not None:
                                cand = cand.user_id
                            elif not isinstance(cand, (int, str)) and hasattr(cand, "id") and getattr(cand, "id", None) is not None:
                                cand = cand.id
                            try:
                                is_bot_pm = int(cand) == bot_id
                            except (TypeError, ValueError):
                                is_bot_pm = False
                    if is_bot_pm:
                        if hasattr(self, "_send_bot_pm_html_fallback"):
                            sent = await self._send_bot_pm_html_fallback(text_to_show, reply_markup=buttons)
                        else:
                            logger.warning("Render page: skipping bot PM send without bot fallback to avoid self-trigger loop")
                    else:
                        for candidate, mode in [(text_to_show, "html"), (fb_no_emoji, "html"), (plain, None)]:
                            try:
                                await self.client.send_message(target_peer, candidate, reply_to=base_msg_id, reply_markup=buttons, parse_mode=mode)
                                sent = True
                                break
                            except Exception as send_err:
                                logger.debug("Render page terminal send candidate failed: %s", send_err)
                    if sent:
                        if entity and hasattr(entity, "delete"):
                            with contextlib.suppress(Exception):
                                await entity.delete()
                        edit_ok = True
            except Exception as e:
                logger.error(f"Render page ultimate fallback failed: {e}")
