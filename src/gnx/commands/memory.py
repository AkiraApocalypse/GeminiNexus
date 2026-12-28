"""Очистка, экспорт, импорт и показ памяти."""

import io
from heroku import utils
from herokutl.tl.types import Message
from herokutl.utils import get_display_name
from ..base import _reported


class CommandsMemoryMixin:
    async def gclear(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).lower().strip()
        chat_id = utils.get_chat_id(message)
        if args == "global":
            self._clear_history("global_context")
            return await self._ui_answer(message, self.strings["memory_cleared_global"])
        if args == "auto":
            if str(chat_id) in self.gauto_conversations:
                self._clear_history(str(chat_id), gauto=True)
                await self._ui_answer(message, self.strings["memory_cleared_gauto"])
            else:
                await self._ui_answer(message, self.strings["no_gauto_memory_to_clear"])
            return
        if self.config["global_memory"]:
            self._clear_history("global_context")
            await self._ui_answer(message, self.strings["memory_cleared_global"])
        else:
            if str(chat_id) in self.conversations:
                self._clear_history(str(chat_id))
                keys_to_del = [k for k, v in self.pager_cache.items() if v.get("chat_id") == chat_id]
                if keys_to_del:
                    self._delete_pager_entries(keys_to_del)
                await self._ui_answer(message, self.strings["memory_cleared"])
            else:
                self._reset_agy_session(str(chat_id))
                await self._ui_answer(message, self.strings["no_memory_to_clear"])

    async def gmemdel(self, message: Message, raw_args: str = None):
        args_str = (raw_args if raw_args is not None else utils.get_args_raw(message) or "").strip()
        tokens = args_str.split() if args_str else []
        n = 1
        scope_override = None
        for tok in tokens:
            low = tok.lower()
            if low in {"global", "auto"}:
                scope_override = low
            elif tok.isdigit():
                n = max(1, int(tok))
        chat_id = utils.get_chat_id(message)
        gauto_mode = scope_override == "auto"
        use_global = (not gauto_mode) and (scope_override == "global" or bool(self.config.get("global_memory")))
        hist_key = "global_context" if use_global else str(chat_id)
        conversations = self.gauto_conversations if gauto_mode else self.conversations
        hist = self._get_structured_history(hist_key, gauto=gauto_mode)
        elements_to_remove = n * 2
        if n > 0 and len(hist) >= elements_to_remove:
            marked = 0
            if not gauto_mode:
                self._memory_removals[hist_key] = self._memory_removals.get(hist_key, 0) + 1
            if not gauto_mode and getattr(self, "themes_engine", None):
                with _reported("marking the themes of the deleted messages"):
                    marked = self.themes_engine.mark_deleted(hist_key, hist, len(hist) - elements_to_remove)
            hist = hist[:-elements_to_remove]
            conversations[hist_key] = hist
            self._save_history_sync(gauto=gauto_mode, chat_key=hist_key)
            if not gauto_mode:
                sess_id = self._reset_agy_session(hist_key)
                self._write_agy_history_file(sess_id, hist)
            scope_label = "глобальной памяти" if use_global else ("памяти gauto" if gauto_mode else "памяти чата")
            note = (
                f"\n⚠️ Они уже были в темах ({marked}) - эти темы помечены. Откройте <code>.gmem themes</code> "
                "и нажмите «⚡ Индексировать»."
                if marked
                else ""
            )
            await self._ui_answer(message, f"🧹 Удалено последних <b>{n}</b> пар сообщений из {scope_label}.{note}")
        else:
            await self._ui_answer(message, "Недостаточно истории для удаления.")

    async def gmemchats(self, message: Message, raw_args: str = None):
        if not self.conversations:
            await self._ui_answer(message, self.strings["no_memory_found"]); return
        out=[]
        shown=set()
        for chat_id_str in list(self.conversations.keys()):
            if not str(chat_id_str).lstrip('-').isdigit():
                continue
            chat_id=int(chat_id_str)
            if chat_id in shown: continue
            shown.add(chat_id)
            try:
                entity=await self.client.get_entity(chat_id)
                name=get_display_name(entity)
            except Exception: name=f"Unknown ({chat_id})"
            out.append(self.strings["memory_chat_line"].format(utils.escape_html(name), chat_id))
        if not out:
            await self._ui_answer(message, self.strings["no_memory_found"]); return
        await self._ui_answer(message, "\n".join([self.strings["memory_chats_title"].format(len(out)), *out]))

    async def gmemexport(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).split()
        save_to_self = "-s" in args
        if save_to_self:
            args.remove("-s")
        gauto_mode = "auto" in args
        if gauto_mode:
            args.remove("auto")
        source_chat_id_str = args[0] if args else None
        is_global_request = source_chat_id_str and source_chat_id_str.lower() == "global"
        target_chat_id = "me" if save_to_self else message.chat_id
        if is_global_request:
            if not save_to_self:
                target_chat_id = "me"
                save_to_self = True
                await self._ui_answer(message, "🔒 Экспорт глобальной памяти перенаправлен в Избранное в целях безопасности.")
            hist = self._get_structured_history("global_context", gauto=False)
            source_chat_id = "Global_Memory"
        elif source_chat_id_str:
            try:
                entity = await self.client.get_entity(
                    int(source_chat_id_str)
                    if source_chat_id_str.lstrip("-").isdigit()
                    else source_chat_id_str
                )
                source_chat_id = entity.id
                hist = self._get_structured_history(source_chat_id, gauto=gauto_mode)
            except Exception:
                await self._ui_answer(message, self.strings["gme_chat_not_found"].format(utils.escape_html(source_chat_id_str)))
                return
        else:
            source_chat_id = utils.get_chat_id(message)
            hist = self._get_structured_history(source_chat_id, gauto=gauto_mode)
        if not hist:
            await self._ui_answer(message, "История для экспорта пуста.")
            return
        user_ids = {e.get("user_id") for e in hist if e.get("role") == "user" and e.get("user_id")}
        user_names = {None: None}
        for uid in user_ids:
            if not uid: continue
            try:
                entity = await self.client.get_entity(uid)
                user_names[uid] = get_display_name(entity)
            except Exception: user_names[uid] = f"Deleted Account ({uid})"
        import json
        def make_serializable(entry):
            entry = dict(entry)
            user_id = entry.get("user_id")
            if user_id: entry["user_name"] = user_names.get(user_id)
            if hasattr(user_id, "user_id"): entry["user_id"] = user_id.user_id
            elif isinstance(user_id, (int, str)): entry["user_id"] = user_id
            elif user_id is not None: entry["user_id"] = str(user_id)
            else: entry["user_id"] = None
            if "message_id" in entry and entry["message_id"] is not None:
                try: entry["message_id"] = int(entry["message_id"])
                except (TypeError, ValueError): entry["message_id"] = None
            return entry
        serializable_hist = [make_serializable(e) for e in hist]
        data = json.dumps(serializable_hist, ensure_ascii=False, indent=2)
        file_suffix = "gauto_history" if gauto_mode else "history"
        file = io.BytesIO(data.encode("utf-8"))
        file.name = f"gemini_{file_suffix}_{source_chat_id}.json"
        caption = "Экспорт истории gauto Gemini" if gauto_mode else "Экспорт памяти Gemini"
        if is_global_request:
            caption += " (GLOBAL)"
        elif source_chat_id != utils.get_chat_id(message):
            caption += f" из чата <code>{source_chat_id}</code>"
        await self.client.send_file(
            target_chat_id,
            file,
            caption=caption,
            reply_to=message.id if target_chat_id == message.chat_id else None,
        )
        if save_to_self:
            if target_chat_id == "me" and message.chat_id != self.me.id:
                 await self._ui_answer(message, self.strings["gme_sent_to_saved"])
            else:
                 await message.delete()

    async def gmemimport(self, message: Message, raw_args: str = None):
        reply = await self._rich_file_reply(await message.get_reply_message())
        if not reply or not reply.document:
            return await self._ui_answer(message, "Ответьте на json-файл с памятью.")
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).lower().strip()
        gauto_mode = args == "auto"
        global_mode = args == "global"
        if global_mode and message.chat_id != self.me.id:
             return await self._ui_answer(message, "🔒 Импорт глобальной памяти разрешен только в Избранном (Saved Messages).")
        file = io.BytesIO()
        await self.client.download_media(reply, file)
        file.seek(0)
        MAX_IMPORT_SIZE = 15 * 1024 * 1024
        if file.getbuffer().nbytes > MAX_IMPORT_SIZE:
            return await self._ui_answer(message, f"Файл слишком большой (>{MAX_IMPORT_SIZE // (1024*1024)} МБ).")
        import json
        try:
            hist = json.load(file)
            if not isinstance(hist, list): raise ValueError("Файл не содержит список истории.")
            new_hist = []
            for e in hist:
                if not isinstance(e, dict) or "role" not in e or "content" not in e:
                    raise ValueError("Некорректная структура памяти.")
                entry = {
                    "role": e["role"],
                    "type": e.get("type", "text"),
                    "content": e["content"],
                    "date": e.get("date")
                }
                if e["role"] == "user":
                    entry["user_id"] = e.get("user_id")
                    entry["message_id"] = e.get("message_id")
                new_hist.append(entry)
            chat_id = "global_context" if global_mode else str(utils.get_chat_id(message))
            if gauto_mode:
                self.gauto_conversations[chat_id] = new_hist
                self._save_history_sync(gauto=True, chat_key=chat_id)
            else:
                self.conversations[chat_id] = new_hist
                self._save_history_sync(gauto=False, chat_key=chat_id)
                self._write_agy_history_file(self._reset_agy_session(chat_id), new_hist)
            mem_type = "Глобальная память" if global_mode else ("Gauto память" if gauto_mode else "Память")
            await self._ui_answer(message, f"✅ {mem_type} успешно импортирована ({len(new_hist)//2} диалогов).")
        except Exception as e:
            await self._ui_answer(message, f"❌ Ошибка импорта: {e}")

    async def gmemfind(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        if not args: return await self._ui_answer(message, "Укажите слово для поиска.")
        chat_id=utils.get_chat_id(message)
        hist_key = "global_context" if self.config.get("global_memory") else chat_id
        hist=self._get_structured_history(hist_key)
        found=[
            f"<b>{utils.escape_html(str(e.get('role', '')))}:</b> {utils.escape_html(str(e.get('content', ''))[:200])}"
            for e in hist if args.lower() in str(e.get("content", "")).lower()
        ]
        if not found: await self._ui_answer(message, "Ничего не найдено.")
        else: await self._ui_answer(message, "\n\n".join(found[:10]))

    async def gmemoff(self, message: Message, raw_args: str = None):
        chat_id=utils.get_chat_id(message)
        self.memory_disabled_chats.add(str(chat_id))
        self._save_memory_disabled_chats()
        await self._ui_answer(
            message,
            "Память в этом чате отключена: новое не записывается, а модель не видит ни прежнюю историю, "
            "ни заметки, ни темы. Сохранённое не удалено, <code>.gmem on</code> вернёт всё как было.",
        )

    async def gmemon(self, message: Message, raw_args: str = None):
        chat_id=utils.get_chat_id(message)
        self.memory_disabled_chats.discard(str(chat_id))
        self._save_memory_disabled_chats()
        await self._ui_answer(message, "Память в этом чате включена.")

    async def gmemshow(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip().lower()
        gauto_mode = args == "auto"
        chat_id=utils.get_chat_id(message)
        hist_key = "global_context" if (self.config.get("global_memory") and not gauto_mode) else chat_id
        hist=self._get_structured_history(hist_key, gauto=gauto_mode)
        if not hist: return await utils.answer(message, "Память пуста.")
        model_label = utils.escape_html(self._provider_label())
        out=[]
        for e in hist[-40:]:
            role=e.get('role')
            content=utils.escape_html(str(e.get('content',''))[:300])
            if role=='user': out.append(f"{content}")
            elif role=='model': out.append(f"<b>{model_label}:</b> {content}")
        text="<blockquote expandable='true'>" + "\n".join(out) + "</blockquote>"
        await utils.answer(message, self._normalize_tg_emoji(text))

    async def gres(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        if args == "global":
            self._forget_themes("global_context")
            if "global_context" in self.conversations:
                del self.conversations["global_context"]
                self._save_history_sync(gauto=False, chat_key="global_context")
                self._forget_agy_sessions(["global_context"])
                await self._ui_answer(message, self.strings["gres_global_cleared"])
            else:
                await self._ui_answer(message, self.strings["gres_no_global"])
            return
        if args == "auto":
            if not self.gauto_conversations:
                return await self._ui_answer(message, self.strings["no_gauto_memory_to_fully_clear"])
            num_chats = len(self.gauto_conversations)
            self.gauto_conversations.clear()
            self._save_history_sync(gauto=True)
            await self._ui_answer(message, self.strings["gauto_memory_fully_cleared"].format(num_chats))
        elif not args:
            if getattr(self, "themes_engine", None):
                chats = {theme.chat_id for theme in self.themes_engine.db.get_all_themes()} | set(self.conversations)
                self._forget_themes(*(chats - {"global_context"}))
            if not self.conversations:
                return await self._ui_answer(message, self.strings["no_memory_to_fully_clear"])
            keys_to_delete = [k for k in self.conversations.keys() if k != "global_context"]
            if not keys_to_delete:
                 return await self._ui_answer(message, self.strings["no_memory_to_fully_clear"])
            for k in keys_to_delete:
                del self.conversations[k]
            self._forget_agy_sessions()
            self._save_history_sync(gauto=False)
            self._clear_pager_cache()
            await self._ui_answer(message, self.strings["memory_fully_cleared"].format(len(keys_to_delete)))
        else:
            await self._ui_answer(message, self.strings["gres_usage"])
