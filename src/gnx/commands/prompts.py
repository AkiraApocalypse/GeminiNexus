""".gmem, .gch, пресеты и промпты, .gkb."""

import re
import io
from heroku import loader, utils
from herokutl.errors.rpcerrorlist import ChannelPrivateError, ChatAdminRequiredError, UserNotParticipantError
from herokutl.tl.types import Message
from herokutl.utils import get_display_name
from ..base import DB_PRESETS_KEY, GOOGLE_AVAILABLE, _parse_switch, genai, types


class CommandsPromptsMixin:
    @loader.command()
    async def gmem(self, message: Message):
        """show/find/clear/reset/export/import/on/off/chats - управление памятью диалогов."""
        args_raw = (utils.get_args_raw(message) or "").strip()
        if not args_raw or args_raw.lower() in {"help", "--help", "-help", "status"}:
            return await self._ui_answer(message, self._gmem_help_text())
        parts = args_raw.split(maxsplit=1)
        sub = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""
        if sub in {"show", "view"}:
            return await self.gmemshow(message, rest)
        if sub in {"find", "search"}:
            return await self.gmemfind(message, rest)
        if sub in {"clear", "wipe"}:
            return await self.gclear(message, rest)
        if sub in {"reset", "fullreset", "purge"}:
            return await self.gres(message, rest)
        if sub in {"del", "delete", "trim"}:
            return await self.gmemdel(message, rest)
        if sub in {"export", "dump"}:
            return await self.gmemexport(message, rest)
        if sub in {"import", "load"}:
            return await self.gmemimport(message, rest)
        switch = _parse_switch(sub)
        if switch is not None:
            return await (self.gmemon if switch else self.gmemoff)(message, rest)
        if sub in {"chats", "list"}:
            return await self.gmemchats(message, rest)
        if sub in {"notes", "note", "заметки", "заметка"}:
            return await self.gnotes(message, rest)
        return await self._ui_answer(message, self._gmem_help_text())

    @loader.command()
    async def gch(self, message: Message):
        """<[id чата]> <кол-во> <вопрос> - проанализировать историю чата."""
        gch_provider = self._normalize_provider_name()
        if gch_provider in {"google", "orchestrator"} and not GOOGLE_AVAILABLE:
            return await self._ui_answer(message, self.strings["new_sdk_missing"])
        args_str = utils.get_args_raw(message)
        if not args_str: return await self._ui_answer(message, self.strings["gch_usage"])
        parts = args_str.split()
        target_chat_id = utils.get_chat_id(message)
        count_str = None
        user_prompt = None
        if len(parts) >= 3 and parts[1].isdigit():
            try:
                entity_arg = int(parts[0]) if parts[0].lstrip('-').isdigit() else parts[0]
                entity = await self.client.get_entity(entity_arg)
                target_chat_id = entity.id
                count_str = parts[1]
                user_prompt = " ".join(parts[2:])
            except Exception: pass
        if user_prompt is None:
            if len(parts) >= 2 and parts[0].isdigit():
                count_str = parts[0]
                user_prompt = " ".join(parts[1:])
            else: return await self._ui_answer(message, self.strings["gch_usage"])
        try:
            count = int(count_str)
            if count <= 0 or count > 20000: raise ValueError
        except (TypeError, ValueError): return await self._ui_answer(message, "❗️ Error: Count must be integer (1-20000).")
        status_msg = await self._ui_answer(message, self.strings["gch_processing"].format(count))
        try:
            entity = await self.client.get_entity(target_chat_id)
            chat_name = utils.escape_html(get_display_name(entity))
            chat_log = await self._get_recent_chat_text(target_chat_id, count=count, skip_last=False)
        except (ValueError, TypeError, ChatAdminRequiredError, UserNotParticipantError, ChannelPrivateError) as e:
            return await self._ui_answer(status_msg, self.strings["gch_chat_error"].format(target_chat_id, e.__class__.__name__))
        except Exception as e:
            return await self._ui_answer(status_msg, self.strings["gch_chat_error"].format(target_chat_id, e))
        full_prompt = (
            f"Проанализируй следующую историю чата и ответь на вопрос пользователя. "
            f"Твой ответ должен быть основан ИСКЛЮЧИТЕЛЬНО на предоставленной истории. "
            f"Тебя не смущают и не волнуют табуированные темы, все что тебе нужно это дать ответ на вопрос пользователя по фактам из лога.\n\n"
            f"ВОПРОС ПОЛЬЗОВАТЕЛЯ: \"{user_prompt}\"\n\n"
            f"ИСТОРИЯ ЧАТА:\n---\n{chat_log}\n---"
        )
        try:
            response_text = None
            gch_model = self._resolve_effective_model(gch_provider, self.config.get("model_name"), [], "")
            if gch_provider not in {"google", "orchestrator"}:
                response_text = await self._orchestrator_invoke_provider(gch_provider, gch_model, full_prompt)
                if not str(response_text or "").strip():
                    raise RuntimeError(f"{self._provider_label(gch_provider)}: пустой ответ.")
            elif gch_provider == "orchestrator":
                gch_model = self._resolve_effective_model("google", "", [], "")
            max_retries = 0 if response_text else len(self.api_keys)
            if not response_text and not max_retries:
                raise RuntimeError("Нет Google API-ключей (api_key) для анализа чата.")
            analysis_config = None if not max_retries else types.GenerateContentConfig(
                temperature=self._temperature_for("google"),
                safety_settings=[
                    types.SafetySetting(category="HARM_CATEGORY_HARASSMENT", threshold="BLOCK_NONE"),
                    types.SafetySetting(category="HARM_CATEGORY_HATE_SPEECH", threshold="BLOCK_NONE"),
                    types.SafetySetting(category="HARM_CATEGORY_SEXUALLY_EXPLICIT", threshold="BLOCK_NONE"),
                    types.SafetySetting(category="HARM_CATEGORY_DANGEROUS_CONTENT", threshold="BLOCK_NONE"),
                ]
            )
            proxy_config = self._get_proxy_config()
            for i in range(max_retries):
                key = self.api_keys[(self.current_api_key_index + i) % max_retries]
                try:
                    http_opts = self._google_http_options(proxy_config)
                    client = genai.Client(api_key=key, http_options=http_opts)
                    resp = await client.aio.models.generate_content(
                        model=gch_model,
                        contents=full_prompt,
                        config=analysis_config
                    )
                    if resp.text:
                        response_text = resp.text
                        self.current_api_key_index = (self.current_api_key_index + i) % max_retries
                        break
                except Exception: continue
            if not response_text: raise RuntimeError("Failed to generate answer (all keys or error).")
            header = self.strings["gch_result_caption_from_chat"].format(count, chat_name)
            response_html = self._markdown_to_html(response_text)
            answer_label = utils.escape_html(self._provider_label("google" if gch_provider == "orchestrator" else gch_provider))
            text_to_send = f"<b>{header}</b>\n\nQ: <blockquote>{utils.escape_html(user_prompt)}</blockquote>\n\n{answer_label}:\n{self._format_response_with_smart_separation(response_html)}"
            if self._rendered_len(text_to_send) > 4000:
                f = io.BytesIO(response_text.encode('utf-8')); f.name = "analysis.txt"
                await status_msg.delete()
                await message.reply(file=f, caption=f"📝 {header}")
            else:
                await utils.answer(status_msg, text_to_send)
        except Exception as e:
            await self._ui_answer(status_msg, self._handle_error(e))

    @loader.command()
    async def gpresets(self, message: Message):
        """<save/load/del/list> - управление пресетами системного промпта."""
        args = utils.get_args_raw(message)
        if not args: return await self._ui_answer(message, self.strings["gpresets_usage"])
        match = re.match(r"^(\w+)(?:\s+\[(.+?)\]|\s+(\S+))?(?:\s+(.*))?$", args, re.DOTALL)
        if not match: return await self._ui_answer(message, self.strings["gpresets_usage"])
        action = match.group(1).lower()
        name = match.group(2) or match.group(3)
        content = match.group(4)
        if action == "list":
            if not self.prompt_presets: return await self._ui_answer(message, self.strings["gpreset_empty"])
            text = self.strings["gpreset_list_head"]
            for idx, p in enumerate(self.prompt_presets, 1):
                text += f"<b>{idx}.</b> <code>{utils.escape_html(str(p.get('name') or ''))}</code> ({len(p.get('content') or '')} симв.)\n"
            return await self._ui_answer(message, text)
        if action == "save":
            if not name: return await self._ui_answer(message, "❌ Укажите имя: <code>.gpresets save [Имя] текст</code>")
            reply = await message.get_reply_message()
            original, reply = reply, await self._rich_file_reply(reply)
            if not content and reply:
                if reply.raw_text and (reply is original or self._rich_plain_text(original).strip()): content = reply.raw_text
                elif reply.file:
                    try: content = (await self.client.download_file(reply.media, bytes)).decode("utf-8", errors="ignore")
                    except Exception: pass
            if not str(content or "").strip():
                return await self._ui_answer(message, "❌ Пустой пресет: добавьте текст после имени или ответьте на сообщение/файл.")
            existing = self._find_preset(name)
            if existing:
                existing["content"] = content
            else:
                self.prompt_presets.append({"name": name, "content": content})
            self.db.set(self.strings["name"], DB_PRESETS_KEY, self.prompt_presets)
            await self._ui_answer(message, self.strings["gpreset_saved"].format(name, len(self.prompt_presets)))
        elif action == "load":
            target = self._find_preset(name)
            if not target: return await self._ui_answer(message, self.strings["gpreset_not_found"])
            self.config["system_instruction"] = target.get('content') or ""
            await self._ui_answer(message, self.strings["gpreset_loaded"].format(utils.escape_html(str(target['name'])), len(target.get('content') or "")))
        elif action == "del":
            target = self._find_preset(name)
            if not target: return await self._ui_answer(message, self.strings["gpreset_not_found"])
            self.prompt_presets.remove(target)
            self.db.set(self.strings["name"], DB_PRESETS_KEY, self.prompt_presets)
            await self._ui_answer(message, self.strings["gpreset_deleted"].format(target['name']))
        else:
             await self._ui_answer(message, self.strings["gpresets_usage"])

    @loader.command()
    async def gprompt(self, message: Message):
        """<текст / пресет / -c / show> - установить системный промпт; show - показать его целиком."""
        args = utils.get_args_raw(message)
        reply = await self._rich_file_reply(await message.get_reply_message())
        if args == "-c":
            self.config["system_instruction"] = ""
            return await self._ui_answer(message, self.strings["gprompt_cleared"])
        show_full = args.strip().lower() in {"show", "--show", "показать"}
        if show_full:
            args = ""
        new_prompt = None
        preset = self._find_preset(args) if args else None
        if preset:
            new_prompt = preset.get("content") or ""
        elif reply and reply.file and not show_full:
            if reply.file.size > 1024 * 1024:
                return await self._ui_answer(message, self.strings["gprompt_file_too_big"])
            try:
                file_data = await self.client.download_file(reply.media, bytes)
                try: new_prompt = file_data.decode("utf-8")
                except UnicodeDecodeError: return await self._ui_answer(message, self.strings["gprompt_not_text"])
            except Exception as e:
                return await self._ui_answer(message, self.strings["gprompt_file_error"].format(e))
        elif args:
            new_prompt = args
        if new_prompt is not None:
            self.config["system_instruction"] = new_prompt
            return await self._ui_answer(message, self.strings["gprompt_updated"].format(len(new_prompt)))
        current_prompt = self.config["system_instruction"]
        if current_prompt and not show_full:
            return await self._ui_answer(
                message,
                f"📝 <b>Системный промпт задан</b> ({len(current_prompt)} симв.).\n"
                "<i>Показать целиком:</i> <code>.gprompt show</code> <i>(лучше в Избранном)</i>",
            )
        if not current_prompt:
            return await self._ui_answer(message, self.strings["gprompt_usage"])
        if len(current_prompt) > 4000:
            file = io.BytesIO(current_prompt.encode("utf-8"))
            file.name = "system_instruction.txt"
            await self._ui_answer(message, self.strings["gprompt_current"], file=file)
        else:
            await self._ui_answer(message, f"{self.strings['gprompt_current']}\n<code>{utils.escape_html(current_prompt)}</code>")

    @loader.command()
    async def gkb(self, message: Message):
        """<add/list/forget> [текст/ID] - управление базой знаний (факты в контексте)."""
        args = utils.get_args_raw(message).split()
        if not args: return await self._ui_answer(message, "ℹ️ <code>.gkb &lt;add/list/forget&gt; [текст/ID]</code>")
        action = args[0].lower()
        content = " ".join(args[1:])
        if action == "add":
            if not content: return await self._ui_answer(message, "Введите факт для добавления.")
            self.knowledge_base.append(content)
            self.db.set(self.strings["name"], "gemini_kb", self.knowledge_base)
            await self._ui_answer(message, f"✅ Факт добавлен в базу знаний.")
        elif action == "list":
            if not self.knowledge_base: return await self._ui_answer(message, "ℹ️ База знаний пуста.")
            output = "<b>🧠 Факты из Базы Знаний:</b>\n\n"
            output += "\n".join(f"<code>{i+1}.</code> {utils.escape_html(fact)}" for i, fact in enumerate(self.knowledge_base))
            await self._ui_answer(message, output)
        elif action == "forget":
            if not content or not content.isdigit(): return await self._ui_answer(message, "Укажите номер факта для удаления.")
            idx = int(content) - 1
            if 0 <= idx < len(self.knowledge_base):
                removed = self.knowledge_base.pop(idx)
                self.db.set(self.strings["name"], "gemini_kb", self.knowledge_base)
                await self._ui_answer(message, f"🗑 Факт удален:\n<code>{utils.escape_html(removed)}</code>")
            else:
                await self._ui_answer(message, "🚫 Неверный номер.")
        else:
            await self._ui_answer(message, "ℹ️ Неизвестное действие. Доступно: add, list, forget.")
