"""Исследования, музыка, код, картинки и 3D."""

import re
import io
import time
import uuid
from heroku import utils
from herokutl.tl.types import Message
from ..base import GOOGLE_AVAILABLE, genai


class CommandsGenerationMixin:
    async def gresearch(self, message: Message, raw_args: str = None):
        return await self._run_stoppable(
            "research", "🔬 Deep Research", message,
            lambda m: self._gresearch_impl(m, raw_args=raw_args),
        )

    async def _gresearch_impl(self, message: Message, raw_args: str = None):
        raw = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        if not raw:
            return await self._ui_answer(message, self.strings["gresearch_usage"])
        flags = set(re.findall(r"(?<!\S)--[a-zA-Z0-9_-]+", raw))
        prompt = re.sub(r"(?<!\S)--(?:max|plan|viz|visual|fast)\b", "", raw).strip()
        if not prompt:
            return await self._ui_answer(message, self.strings["gresearch_usage"])
        agent = "deep-research-max-preview-04-2026" if "--max" in flags else str(self.config.get("deep_research_agent") or "deep-research-preview-04-2026")
        if "--fast" in flags:
            agent = "deep-research-preview-04-2026"
        plan_mode = "--plan" in flags
        visualization = bool({"--viz", "--visual"}.intersection(flags))
        keys = self._get_sorted_keys()
        if not keys:
            return await self._ui_answer(message, self.strings["no_api_key"])
        status_msg = await self._ui_answer(
            message,
            self.strings["gresearch_processing"].format(utils.escape_html(agent), "starting"),
        )
        status_msg = await self.client.get_messages(status_msg.chat_id, ids=status_msg.id)
        self._stop_attach_status(status_msg)
        last_error = None
        for api_key in keys:
            try:
                text, images, interaction_id, status = await self._run_deep_research_once(
                    api_key,
                    prompt,
                    agent,
                    plan_mode=plan_mode,
                    visualization=visualization,
                    status_msg=status_msg,
                )
                if not text and not images:
                    text = self.strings["gresearch_no_output"]
                caption = (
                    f"🔎 <b>Gemini Deep Research</b>\n"
                    f"🤖 <code>{utils.escape_html(agent)}</code>\n"
                    f"🆔 <code>{utils.escape_html(interaction_id)}</code>\n"
                    f"📌 <code>{utils.escape_html(status)}</code>"
                )
                if text and len(text) <= 3900:
                    response_html = self._markdown_to_html(text)
                    await utils.answer(status_msg, f"{caption}\n\n{self._format_response_with_smart_separation(response_html)}")
                elif text:
                    file = io.BytesIO(text.encode("utf-8"))
                    file.name = f"gemini_deep_research_{interaction_id}.txt"
                    await status_msg.delete()
                    await self.client.send_file(utils.get_chat_id(message), file, caption=caption, reply_to=message.id)
                else:
                    await self._ui_answer(status_msg, caption)
                for idx, (image_bytes, ext) in enumerate(images, 1):
                    image_file = io.BytesIO(image_bytes)
                    image_file.name = f"deep_research_visual_{idx}.{ext or 'png'}"
                    await self.client.send_file(
                        utils.get_chat_id(message),
                        image_file,
                        caption=f"📊 <b>Deep Research visual</b> <code>{idx}</code>",
                        reply_to=message.id,
                    )
                return
            except Exception as e:
                err_str = str(e).lower()
                last_error = e
                if any(x in err_str for x in ["quota", "exhausted", "429", "rate limit"]):
                    self._set_key_cooldown(api_key, self._extract_retry_delay_seconds(str(e), 3600))
                    continue
                if any(x in err_str for x in ["api key not valid", "api_key_invalid", "permission_denied", "client application"]):
                    self._set_key_cooldown(api_key, 86400 * 365)
                    continue
                break
        await self._ui_answer(status_msg, self._handle_error(last_error or RuntimeError("Deep Research failed")))

    async def gmusic(self, message: Message, raw_args: str = None):
        return await self._run_stoppable(
            "music", "🎵 Музыка", message,
            lambda m: self._gmusic_impl(m, raw_args=raw_args),
        )

    async def _gmusic_impl(self, message: Message, raw_args: str = None):
        if not GOOGLE_AVAILABLE:
            return await self._ui_answer(message, self.strings["new_sdk_missing"])
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        if not args:
            return await self._ui_answer(message, "🎵 <b>Введите промпт для генерации музыки.</b>\nПример: <code>.ggen music веселая мелодия на гитаре</code>")
        m = await self._ui_answer(message, "🎵 <b>Генерация аудио...</b>")
        self._stop_attach_status(m)
        keys = self._get_sorted_keys()
        if not keys:
            return await self._ui_answer(m, self.strings["all_keys_exhausted"].format(len(self.api_keys)))
        audio_bytes = None
        lyrics_text = ""
        last_error = None
        for key in keys:
            try:
                client = genai.Client(api_key=key, http_options=self._google_http_options())
                interaction = await client.aio.interactions.create(
                    model="lyria-3-clip-preview",
                    input=args
                )
                if interaction.outputs:
                    for output in interaction.outputs:
                        if output.type == "audio" and output.data:
                            import base64
                            audio_bytes = base64.b64decode(output.data)
                        elif output.type == "text" and output.text:
                            lyrics_text = output.text
                if audio_bytes:
                    break
                raise ValueError("Модель не вернула аудио-данные (возможно, сработал фильтр безопасности)")
            except Exception as e:
                err_str = str(e).lower()
                if any(x in err_str for x in ["429", "quota", "exhausted"]):
                    self._set_key_cooldown(key, 3600)
                elif any(x in err_str for x in ["api key not valid", "api_key_invalid", "permission_denied", "client application"]) and "model" not in err_str:
                    self._set_key_cooldown(key, 86400 * 365)
                last_error = e
                continue
        if not audio_bytes:
            return await self._ui_answer(m, f"❌ <b>Ошибка генерации музыки:</b> {utils.escape_html(str(last_error or 'Не удалось получить аудио'))[:400]}")
        out = io.BytesIO(audio_bytes)
        out.name = f"gemini_music_{uuid.uuid4().hex[:6]}.mp3"
        caption = f"🎵 <b>Gemini Music (Lyria-3)</b>\n📜 <code>{utils.escape_html(args[:100])}</code>"
        if lyrics_text:
            caption += f"\n\n🎤 <b>Текст:</b>\n<blockquote>{utils.escape_html(lyrics_text[:800])}</blockquote>"
        await self.client.send_file(
            utils.get_chat_id(message),
            out,
            caption=caption,
            reply_to=message.id,
            voice=True
        )
        await m.delete()

    async def gcode(self, message: Message, raw_args: str = None):
        args_raw = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        ext_map = {"--py": "py", "--python": "py", "--md": "md", "--markdown": "md",
                   "--js": "js", "--ts": "ts", "--json": "json", "--txt": "txt",
                   "--html": "html", "--css": "css", "--sh": "sh", "--bash": "sh"}
        file_ext = "txt"
        kept = []
        for tok in args_raw.split(" "):
            low = tok.strip().lower()
            if low in ext_map and file_ext == "txt":
                file_ext = ext_map[low]
                continue
            kept.append(tok)
        args_raw = " ".join(kept).strip()
        if not args_raw:
            reply = await message.get_reply_message()
            if reply and reply.raw_text:
                args_raw = reply.raw_text
        if not args_raw:
            return await self._ui_answer(message, "⚠️ <i>Введите текст запроса или ответьте на сообщение.</i>")

        status_msg = await self._ui_answer(message, self.strings.get("processing", '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji> <b>Обработка...</b>'))
        try:
            status_msg = await self.client.get_messages(status_msg.chat_id, ids=status_msg.id)
        except Exception:
            pass
        try:
            parts, warnings = await self._prepare_parts(message, custom_text=args_raw)
            if not parts:
                return await self._ui_answer(status_msg, self.strings.get("no_prompt_or_media", "⚠️ Нет запроса."))
            result_text = None
            provider = self._normalize_provider_name()
            target_model = self._resolve_effective_model(provider, self.config.get("model_name"), parts, args_raw)
            sys_instruct = self._with_secrets_directive(self.config.get("system_instruction") or None)

            if provider == "google":
                if not self._get_sorted_keys():
                    return await self._ui_answer(status_msg, self.strings["no_api_key"])
                result_text = await self._google_generate_text_ephemeral(
                    model_name=target_model,
                    prompt=args_raw,
                    parts=parts,
                    system_instruction=sys_instruct,
                    use_url_context=bool(re.search(r"https?://\S+", args_raw or "")),
                )
            elif provider in self.CLI_PROVIDERS or provider == "orchestrator":
                result_text = await self._orchestrator_invoke_provider(
                    provider, "" if provider == "orchestrator" else target_model, args_raw, system_prompt=sys_instruct
                )
                if provider == "orchestrator":
                    target_model = self._resolve_effective_model("google", "", [], "")
            elif provider == "anthropic":
                openai_msgs = self._convert_google_history_to_openai([], sys_instruct)
                content_list = [{"type": "text", "text": p.text} for p in parts if hasattr(p, "text") and p.text]
                openai_msgs.append({"role": "user", "content": content_list or args_raw})
                result_text = await self._send_to_anthropic_api(target_model, openai_msgs, self._temperature_for("anthropic"))
            else:
                openai_msgs = self._convert_google_history_to_openai([], sys_instruct)
                content_list = [{"type": "text", "text": p.text} for p in parts if hasattr(p, "text") and p.text]
                openai_msgs.append({"role": "user", "content": content_list or args_raw})
                result_text = await self._send_to_OpenAI_format_api(provider, target_model, openai_msgs, self._temperature_for(provider))

            if not result_text:
                return await self._ui_answer(status_msg, "⚠️ <b>Ответ пустой.</b>")

            style = self._provider_response_style(provider)
            safe_prompt = re.sub(r"[^\w\s-]", "", args_raw[:30]).strip().replace(" ", "_")
            fallback_name = f"{style['file']}_{safe_prompt or 'response'}.{file_ext}"
            resolved_name, clean = self._extract_generated_file(result_text, fallback_name=fallback_name)
            resolved_name = self._safe_generated_filename(resolved_name, fallback_name)
            if "." not in resolved_name:
                resolved_name += f".{file_ext}"
            file_buf = io.BytesIO(clean.encode("utf-8"))
            file_buf.name = resolved_name

            await status_msg.delete()
            caption = (
                f"📄 <b>{utils.escape_html(self._provider_label(provider))} → файл</b>\n"
                f"🤖 <code>{utils.escape_html(target_model)}</code>\n"
                f"📝 <code>{file_buf.name}</code>\n"
                f"📏 {len(clean)} символов"
            )
            await self.client.send_file(
                utils.get_chat_id(message),
                file_buf,
                caption=caption,
                reply_to=message.id,
            )
        except Exception as e:
            await self._ui_answer(status_msg, self.strings.get("generic_error", "❗ Ошибка:\n<code>{}</code>").format(utils.escape_html(str(e))))

    async def gimg(self, message: Message, raw_args: str = None):
        return await self._run_stoppable(
            "image", "🎨 Картинка", message,
            lambda m: self._gimg_impl(m, raw_args=raw_args),
        )

    async def _gimg_impl(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)) or ""
        reply = await message.get_reply_message()
        chat_id = utils.get_chat_id(message)
        retry_entry = None
        if args.lower() in ["-h", "--history", "history"]:
            history = self.gimg_sessions.get(str(chat_id), [])
            if not history:
                return await self._ui_answer(message, "ℹ️ <b>История промптов пуста.</b>")
            text = "🕒 <b>История промптов:</b>\n\n"
            for i, entry in enumerate(reversed(history[-15:]), 1):
                entry_provider = self._normalize_image_provider_name(entry.get("provider")) or self._current_image_provider()
                entry_model = entry.get("model") or self._image_provider_model_name(entry_provider)
                text += (
                    f"{i}. <code>{utils.escape_html(entry['prompt'][:160])}</code>\n"
                    f"   <i>{utils.escape_html(self._image_provider_specs().get(entry_provider, {}).get('label', entry_provider))}</i>"
                    f" · <code>{utils.escape_html(str(entry_model)[:80])}</code>\n\n"
                )
            return await self._ui_answer(message, text)
        if args.lower() in ["-r", "--retry", "retry"]:
            history = self.gimg_sessions.get(str(chat_id), [])
            if not history:
                return await self._ui_answer(message, "ℹ️ <b>Нет предыдущего запроса для повтора.</b>")
            retry_entry = history[-1]
            args = retry_entry["prompt"]
        input_imgs = []
        if reply:
            media_messages = []
            if getattr(reply, "grouped_id", None):
                try:
                    msgs = await self.client.get_messages(reply.chat_id, limit=10, min_id=reply.id - 10, max_id=reply.id + 10)
                    msgs = [m for m in msgs if getattr(m, "grouped_id", None) == reply.grouped_id and (m.photo or (m.document and m.document.mime_type.startswith("image/")))]
                    if not any(m.id == reply.id for m in msgs):
                        if reply.photo or (reply.document and reply.document.mime_type.startswith("image/")):
                            msgs.append(reply)
                    msgs.sort(key=lambda x: x.id)
                    media_messages = msgs
                except Exception:
                    media_messages = [reply]
            else:
                media_messages = [reply]
            attachments = []
            for item in media_messages:
                attachments.extend(await self._message_attachments(item))
            for m in attachments[:self._RICH_MEDIA_MAX]:
                if m.photo or (m.document and m.document.mime_type.startswith("image/")):
                    b = await self.client.download_media(m, bytes)
                    if b:
                        input_imgs.append(b)
        if not args and not input_imgs:
            return await self._ui_answer(message, "🎨 <b>Введите промпт.</b>\nПример: <code>.ggen img кот в космосе</code>")
        prompt = args if args else "Describe/Modify this image"
        image_provider = self._normalize_image_provider_name((retry_entry or {}).get("provider")) or self._current_image_provider()
        model = self._image_provider_model_name(image_provider, (retry_entry or {}).get("model"))
        target = None
        try:
            target = await self.inline.form(
                text=self._apply_ui_theme_text(self.strings["gimg_process"].format(model=model), promote_leading=True),
                message=message,
            )
        except Exception:
            pass
        if not target:
            target = await self._ui_answer(message, self.strings["gimg_process"].format(model=model))
        self._stop_attach_status(target)
        hist = self.gimg_sessions.setdefault(str(chat_id), [])
        hist.append({"prompt": prompt, "model": model, "provider": image_provider, "date": time.time()})
        if len(hist) > 15:
            hist.pop(0)
        try:
            img_bytes, img_ext, model, image_label = await self._run_generation_with_retries(
                lambda: self._generate_image_with_provider(
                    image_provider,
                    prompt,
                    input_imgs=input_imgs,
                    model_name=model,
                ),
                provider_name=f"{image_provider} image",
            )
            session_id = uuid.uuid4().hex[:8]
            self.gimg_sessions[session_id] = {
                "img_bytes": img_bytes,
                "prompt": prompt,
                "model": model,
                "chat_id": chat_id,
                "provider": image_provider,
                "input_imgs": input_imgs or None,
            }
            caption = (
                f"🎨 <b>{utils.escape_html(image_label)}</b>\n"
                f"🧠 <code>{model}</code>\n"
                f"📜 <code>{utils.escape_html(prompt[:100])}</code>"
            )
            inline_buttons = []
            if self.config["interactive_buttons"]:
                inline_buttons = [
                    [
                        {"text": "🔄 Повтор", "callback": self._gimg_inline_retry, "args": (session_id,)},
                        {"text": "☁️ Ссылка", "callback": self._gimg_inline_upload, "args": (session_id,)},
                    ]
                ]
            self._gimg_prune_sessions()
            if hasattr(target, "edit"):
                ok = await self._gimg_show_photo(target, img_bytes, img_ext, caption, inline_buttons if inline_buttons else None)
                if ok:
                    return
            if hasattr(target, "delete"):
                try:
                    await target.delete()
                except Exception:
                    pass
            out = io.BytesIO(img_bytes)
            out.name = f"gemini_{session_id}.{img_ext}"
            await self.client.send_file(
                chat_id,
                out,
                caption=caption,
                reply_to=message.id,
            )
        except Exception as e:
            err_text = f"❌ <b>Ошибка:</b>\n<code>{utils.escape_html(str(e))}</code>"
            if hasattr(target, "edit"):
                try:
                    await target.edit(self._own_prefix(err_text))
                    return
                except Exception:
                    pass
            await self._ui_answer(message, err_text)


    async def g3d(self, message: Message, raw_args: str = None):
        if not self._get_provider_keys("nvidia"):
            return await self._ui_answer(
                message,
                "❗️ <b>NVIDIA API key не настроен.</b>\n"
                "<code>.cfg gemini Nvidia_api_key КЛЮЧ</code>\n"
                "Получить: https://build.nvidia.com/explore/discover",
            )
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        status_msg = await self._ui_answer(message, self.strings["processing"])
        parts, warnings = await self._prepare_parts(message, custom_text=args)
        prompt = self._extract_request_text_for_display(parts, args) if parts else args
        if not prompt or prompt in ("[запрос без текста]", self.strings.get("no_text_query", "[запрос без текста]")):
            prompt = args
        image_parts = []
        for p in parts or []:
            blob = getattr(p, "inline_data", None)
            mime = str(getattr(blob, "mime_type", "") or "")
            if blob is not None and mime.startswith("image/") and getattr(blob, "data", None):
                image_parts.append({"media_bytes": blob.data, "mime": mime})
        if not prompt and not image_parts:
            return await self._ui_answer(status_msg, self.strings["no_prompt_or_media"])
        if not prompt:
            prompt = "3D model of the object in the image"
        try:
            data = await self._nvidia_3d_generate(prompt, parts=image_parts or None)
        except Exception as e:
            return await self._ui_answer(status_msg, self.strings["api_error"].format(str(e)))
        preview = io.BytesIO(data["preview_bytes"])
        preview.name = f"trellis_preview.{data['preview_ext']}"
        model_file = io.BytesIO(data["model_bytes"])
        model_file.name = f"trellis_model.{data['model_ext']}"
        cap = (
            f"🤖 <b>NVIDIA TRELLIS 3D</b>\n"
            f"📜 <code>{utils.escape_html(prompt[:100])}</code>\n"
            f"📎 <b>Модель:</b> <code>{model_file.name}</code>"
        )
        await status_msg.delete() if hasattr(status_msg, 'delete') else None
        chat_id = utils.get_chat_id(message)
        await self.client.send_file(chat_id, preview, caption=cap)
        await self.client.send_file(chat_id, model_file, caption="📎 <b>GLB модель</b>")
