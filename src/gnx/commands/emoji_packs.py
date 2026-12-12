"""Паки премиум-эмодзи (.tgp, .gtgp)."""

import re
import random
import html
from heroku import loader, utils
from heroku.inline.types import InlineCall
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.tl.types import Message
from ..base import logger


class CommandsEmojiPacksMixin:

    def _get_saved_tgp_packs(self) -> dict:
        return dict(self.db.get(self.strings["name"], "tgp_saved_packs", {}) or {})

    def _save_tgp_packs(self, packs: dict) -> None:
        self.db.set(self.strings["name"], "tgp_saved_packs", packs or {})

    async def _resolve_and_fetch_emoji_packs(self, query: str = "", message: Message = None) -> list[dict]:
        query_str = str(query or "").strip()
        names_to_fetch = set()
        sets_to_fetch = []
        doc_ids_to_fetch = set()

        url_patterns = [
            r"(?:https?://)?(?:t(?:elegram)?\.me|telegram\.dog)/(?:addemoji|addstickers)/([A-Za-z0-9_]+)",
            r"tg://(?:addemoji|addstickers)\?set=([A-Za-z0-9_]+)",
        ]
        if query_str:
            for pat in url_patterns:
                for match in re.finditer(pat, query_str, flags=re.IGNORECASE):
                    names_to_fetch.add(match.group(1))

            if not names_to_fetch and re.fullmatch(r"[A-Za-z0-9_]{3,}", query_str):
                names_to_fetch.add(query_str)

        if message:
            for ent in getattr(message, "entities", None) or []:
                if hasattr(ent, "document_id") and ent.document_id:
                    doc_ids_to_fetch.add(ent.document_id)

        reply = None
        if message and hasattr(message, "get_reply_message"):
            try:
                reply = await message.get_reply_message()
            except Exception:
                reply = None

        if reply:
            reply_text = getattr(reply, "raw_text", "") or getattr(reply, "message", "") or ""
            for pat in url_patterns:
                for match in re.finditer(pat, reply_text, flags=re.IGNORECASE):
                    names_to_fetch.add(match.group(1))
            for ent in getattr(reply, "entities", None) or []:
                if hasattr(ent, "document_id") and ent.document_id:
                    doc_ids_to_fetch.add(ent.document_id)
            doc_ids_to_fetch.update(doc_id for _alt, doc_id in self._custom_emoji_fragments(reply))
            media = getattr(reply, "media", None)
            doc = getattr(media, "document", None) or getattr(reply, "document", None)
            if doc:
                for attr in getattr(doc, "attributes", []):
                    st = getattr(attr, "stickerset", None)
                    if st:
                        sets_to_fetch.append(st)

        if doc_ids_to_fetch:
            try:
                req_cls = getattr(tl_functions.messages, "GetCustomEmojiDocumentsRequest", None)
                if req_cls:
                    doc_res = await self._call_codex_tl_request(req_cls, document_id=list(doc_ids_to_fetch))
                    for doc in doc_res or []:
                        for attr in getattr(doc, "attributes", []):
                            st = getattr(attr, "stickerset", None)
                            if st:
                                sets_to_fetch.append(st)
            except Exception as e:
                logger.warning("Failed to resolve custom emoji documents: %s", e)

        for name in names_to_fetch:
            if hasattr(tg_types, "InputStickerSetShortName"):
                sets_to_fetch.append(tg_types.InputStickerSetShortName(short_name=name))

        resolved_packs = []
        seen_short_names = set()

        get_set_cls = getattr(tl_functions.messages, "GetStickerSetRequest", None)
        if not get_set_cls:
            return []

        for st_input in sets_to_fetch:
            try:
                full_set = await self._call_codex_tl_request(get_set_cls, stickerset=st_input, hash=0)
            except Exception as e:
                logger.warning("Failed to get stickerset %s: %s", st_input, e)
                try:
                    full_set = await self.client(get_set_cls(stickerset=st_input, hash=0))
                except Exception as e2:
                    logger.warning("Retry client stickerset failed for %s: %s", st_input, e2)
                    continue

            set_obj = getattr(full_set, "set", None)
            if not set_obj:
                continue

            short_name = getattr(set_obj, "short_name", "") or ""
            if not short_name or short_name.lower() in seen_short_names:
                continue
            seen_short_names.add(short_name.lower())

            title = getattr(set_obj, "title", "") or short_name
            count = getattr(set_obj, "count", 0)

            doc_alt_map = {}
            for sp in getattr(full_set, "packs", []):
                emo = getattr(sp, "emoticon", "")
                for d_id in getattr(sp, "documents", []):
                    if d_id not in doc_alt_map:
                        doc_alt_map[d_id] = emo

            emojis_data = []
            for doc in getattr(full_set, "documents", []):
                d_id = getattr(doc, "id", None)
                if not d_id:
                    continue
                alt = doc_alt_map.get(d_id)
                if not alt:
                    for attr in getattr(doc, "attributes", []):
                        if hasattr(attr, "alt") and attr.alt:
                            alt = attr.alt
                            break
                alt = alt or "🌟"
                emojis_data.append({
                    "id": int(d_id),
                    "alt": str(alt),
                    "tag": f'<tg-emoji emoji-id="{d_id}">{alt}</tg-emoji>',
                })

            pack_dict = {
                "short_name": short_name,
                "title": title,
                "url": f"https://t.me/addemoji/{short_name}",
                "id": getattr(set_obj, "id", None),
                "count": count or len(emojis_data),
                "emojis": emojis_data,
            }
            resolved_packs.append(pack_dict)

        return resolved_packs

    def _get_tgp_prompt_injection(self) -> str:
        saved = self._get_saved_tgp_packs()
        if not saved:
            return ""

        lines = [
            "[TGP_EMOJIS]: Используй кастомные эмодзи органично в тексте (разнообразно, без повторения одного ID).",
            'Формат: <tg-emoji emoji-id="ID">эмодзи</tg-emoji> - ТОЛЬКО реальные ID из списка, НЕ внутри ```code```/<code>, без разделителей ---/***/<hr>.',
        ]

        for s_name, pack in saved.items():
            title = pack.get("title") or s_name
            emojis = pack.get("emojis", [])
            if not emojis:
                continue
            if len(emojis) <= 30:
                samples = list(emojis)
                random.shuffle(samples)
            else:
                samples = random.sample(emojis, 30)
            tags = " ".join(e.get("tag") or f'<tg-emoji emoji-id="{e.get("id")}">{e.get("alt", "🌟")}</tg-emoji>' for e in samples)
            lines.append(f"• {title}: {tags}")

        return "\n".join(lines)

    def _format_tgp_saved_messages(self, query: str = "", show_titles: bool = False) -> list[str]:
        header = '<tg-emoji emoji-id="5370755624671932418">🌟</tg-emoji>Telegram Premium emoji list:'
        saved = self._get_saved_tgp_packs()
        packs = list(saved.values())

        if query:
            q_lower = query.lower()
            packs = [
                p for p in packs
                if q_lower in str(p.get("title", "")).lower()
                or q_lower in str(p.get("short_name", "")).lower()
            ]

        if not packs:
            if not saved:
                return [self._own_prefix(f"{header}\n<blockquote expandable>Список пуст.\nДобавьте эмодзи-паки командой: <code>.tgp add &lt;ссылка/реплай&gt;</code></blockquote>")]
            return [self._own_prefix(f"{header}\n<blockquote expandable>По запросу «{utils.escape_html(query)}» ничего не найдено.</blockquote>")]

        if show_titles:
            links = []
            for p in packs:
                pack_url = p.get("url", "https://t.me/addemoji/" + str(p.get("short_name")))
                pack_title = utils.escape_html(p.get("title") or p.get("short_name"))
                links.append(
                    f'• <a href="{html.escape(str(pack_url), quote=True)}">{pack_title}</a> ({p.get("count", 0)})'
                )
        else:
            links = [
                p.get("url") or f"https://t.me/addemoji/{p.get('short_name')}"
                for p in packs
            ]

        max_chunk_len = 3800
        chunks = []
        cur_chunk = []
        cur_len = len(header) + 32

        for link in links:
            line_len = len(link) + 1
            if cur_chunk and (cur_len + line_len > max_chunk_len):
                chunks.append(cur_chunk)
                cur_chunk = [link]
                cur_len = len(header) + 32 + line_len
            else:
                cur_chunk.append(link)
                cur_len += line_len

        if cur_chunk:
            chunks.append(cur_chunk)

        result_messages = []
        for chunk in chunks:
            body = "\n".join(chunk)
            result_messages.append(f"{header}\n<blockquote expandable>{body}</blockquote>")
        return [self._own_prefix(text) for text in result_messages]

    async def _tgp_send_cb(self, call: InlineCall, query: str = "", show_titles: bool = False):
        try:
            await call.delete()
        except Exception:
            pass
        msgs = self._format_tgp_saved_messages(query=query, show_titles=show_titles)
        for text in msgs:
            await self.client.send_message(call.chat_id, text)

    @loader.command(
        ru_doc="Управление и список кастомных эмодзи-паков Telegram Premium (TGP).\n"
               "Использование:\n"
               "• .tgp - показать список паков\n"
               "• .tgp add <ссылка/название/reply> - добавить пак\n"
               "• .tgp del <название/номер/reply> - удалить пак\n"
               "• .tgp clear - очистить весь список паков",
    )
    async def tgp(self, message: Message):
        """[add/del/clear/flags] [args] - управление и просмотр кастомных эмодзи-паков Telegram Premium."""
        await self._tgp_handler(message)

    @loader.command(
        ru_doc="Алиас для .tgp - управление кастомными эмодзи-паками Telegram Premium.",
    )
    async def gtgp(self, message: Message):
        """[add/del/clear/flags] [args] - алиас для .tgp."""
        await self._tgp_handler(message)

    async def _tgp_handler(self, message: Message):
        raw_args = utils.get_args_raw(message) or ""
        clean_args = raw_args.strip()
        tokens = clean_args.split()
        subcmd = tokens[0].lower() if tokens else ""

        if subcmd in {"add", "добавить", "+"}:
            sub_args = clean_args[len(tokens[0]):].strip()
            return await self._addtgp_handler(message, custom_args=sub_args)
        if subcmd in {"del", "rm", "remove", "delete", "удалить", "-"}:
            sub_args = clean_args[len(tokens[0]):].strip()
            return await self._deltgp_handler(message, custom_args=sub_args)
        if subcmd in {"clear", "очистить", "reset"}:
            return await self._cleartgp_handler(message)

        lower_args = clean_args.lower()
        send_to_chat = any(flag in lower_args for flag in {"-s", "--send", "send", "чат", "отправить"})
        show_titles = any(flag in lower_args for flag in {"-t", "--titles", "title", "titles", "названия"})

        query = clean_args
        for flag in ["--send", "-s", "send", "--titles", "-t", "titles", "title", "--window", "-w", "window", "win", "list"]:
            query = re.sub(rf"(?i)\b{re.escape(flag)}\b", "", query)
        query = query.strip()

        msgs = self._format_tgp_saved_messages(query=query, show_titles=show_titles)
        full_text = msgs[0] if msgs else '<tg-emoji emoji-id="5370755624671932418">🌟</tg-emoji>Telegram Premium emoji list:'

        if not send_to_chat and getattr(self, "inline", None):
            btns = [
                [
                    {"text": "📤 Отправить в чат", "callback": self._tgp_send_cb, "args": (query, show_titles)},
                    {"text": "❌ Закрыть", "callback": self._gcfg_close_cb},
                ]
            ]
            try:
                return await self.inline.form(
                    text=full_text,
                    message=message,
                    reply_markup=self._theme_buttons(btns),
                )
            except Exception as exc:
                logger.debug("Inline form failed for .tgp, falling back to direct send: %s", exc)

        for idx, text in enumerate(msgs):
            if idx == 0:
                await utils.answer(message, self._normalize_tg_emoji(text))
            else:
                await self.client.send_message(message.chat_id, text)

    async def _addtgp_handler(self, message: Message, custom_args: str = None):
        args = custom_args if custom_args is not None else (utils.get_args_raw(message) or "")
        clean_args = args.strip()

        status_msg = await utils.answer(message, f"{self._ui_icon('wait', '⏳')} <i>Поиск и загрузка эмодзи-пака...</i>")
        if not status_msg:
            status_msg = message

        packs = await self._resolve_and_fetch_emoji_packs(query=clean_args, message=message)
        if not packs:
            return await utils.answer(
                status_msg,
                "<tg-emoji emoji-id=5350477112677515642>⚠️</tg-emoji> <b>Не удалось найти эмодзи-пак.</b>\n"
                "Укажите ссылку (<code>https://t.me/addemoji/...</code>), шортнейм пака или ответьте на сообщение с кастомным эмодзи."
            )

        saved = self._get_saved_tgp_packs()
        added_lines = []
        for p in packs:
            s_name = p["short_name"].lower()
            saved[s_name] = p
            sample = " ".join(e["tag"] for e in p.get("emojis", [])[:10])
            added_lines.append(
                f'• <b><a href="{p["url"]}">{utils.escape_html(p["title"])}</a></b> '
                f'(<code>{p["short_name"]}</code>) - {p["count"]} эмодзи\n  {sample}'
            )

        self._save_tgp_packs(saved)
        packs_text = "\n".join(added_lines)
        return await utils.answer(
            status_msg,
            f'<tg-emoji emoji-id="5370755624671932418">🌟</tg-emoji> <b>Эмодзи-пак успешно добавлен в TGP:</b>\n'
            f'{packs_text}\n\n'
            f'<i>Всего в списке: {len(saved)}. ИИ сразу получил доступ к этим эмодзи и может использовать их в ответах!</i>'
        )

    async def _deltgp_handler(self, message: Message, custom_args: str = None):
        args = custom_args if custom_args is not None else (utils.get_args_raw(message) or "")
        clean_args = args.strip()
        saved = self._get_saved_tgp_packs()

        if not saved:
            return await utils.answer(
                message,
                "<tg-emoji emoji-id=5350477112677515642>⚠️</tg-emoji> <b>Список TGP эмодзи-паков пуст.</b>"
            )

        target = clean_args
        if not target and hasattr(message, "get_reply_message"):
            try:
                reply = await message.get_reply_message()
                if reply:
                    p_res = await self._resolve_and_fetch_emoji_packs(query="", message=reply)
                    if p_res:
                        target = p_res[0]["short_name"]
            except Exception:
                pass

        if not target:
            lines = [
                f"{i + 1}. <b>{utils.escape_html(p.get('title') or k)}</b> (<code>{p.get('short_name', k)}</code>)"
                for i, (k, p) in enumerate(saved.items())
            ]
            return await utils.answer(
                message,
                f"<tg-emoji emoji-id=5350477112677515642>⚠️</tg-emoji> <b>Укажите название, ссылку или номер для удаления:</b>\n"
                f"<code>{self._hint('tgp del')} &lt;название/номер&gt;</code>\n\n"
                f"Сохранённые паки:\n" + "\n".join(lines)
            )

        m = re.search(r"(?:addemoji|addstickers)/([A-Za-z0-9_]+)", target)
        if m:
            target = m.group(1)

        target_lower = target.lower()
        found_key = None

        if target.isdigit():
            idx = int(target) - 1
            keys_list = list(saved.keys())
            if 0 <= idx < len(keys_list):
                found_key = keys_list[idx]

        if not found_key:
            for k, p in saved.items():
                if k == target_lower or str(p.get("short_name", "")).lower() == target_lower or str(p.get("title", "")).lower() == target_lower:
                    found_key = k
                    break

        if not found_key:
            return await utils.answer(
                message,
                f"<tg-emoji emoji-id=5350477112677515642>⚠️</tg-emoji> <b>Пак «{utils.escape_html(target)}» не найден в списке TGP.</b>"
            )

        removed = saved.pop(found_key)
        self._save_tgp_packs(saved)
        return await utils.answer(
            message,
            f'<tg-emoji emoji-id="5370755624671932418">🌟</tg-emoji> <b>Эмодзи-пак удалён из TGP:</b> '
            f'«{utils.escape_html(removed.get("title") or removed.get("short_name"))}» '
            f'(<code>{removed.get("short_name")}</code>).\n'
            f'<i>Осталось паков в списке: {len(saved)}.</i>'
        )

    async def _cleartgp_handler(self, message: Message):
        saved = self._get_saved_tgp_packs()
        count = len(saved)
        self._save_tgp_packs({})
        return await utils.answer(
            message,
            f'<tg-emoji emoji-id="5370755624671932418">🌟</tg-emoji> <b>Список TGP эмодзи-паков очищен.</b> '
            f'Удалено паков: <code>{count}</code>.\n'
            f'<i>ИИ больше не использует кастомные эмодзи.</i>'
        )
