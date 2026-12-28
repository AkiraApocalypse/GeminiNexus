"""Сборка запроса из сообщения и вложений, текст из документов."""

import os
import io
import asyncio
import contextlib
import zipfile
from heroku import utils
from herokutl.tl.types import DocumentAttributeFilename, DocumentAttributeSticker, Message
from herokutl.utils import get_display_name
from ..base import (
    DB_MEMORY_DISABLED_KEY,
    DOCX_AVAILABLE,
    Image,
    PDF_AVAILABLE,
    _PdfReader,
    _REQUEST_CUSTOM_EMOJI,
    _REQUEST_EMOJI_IMAGES,
    _TRANSCRIPT_ENGINE,
    _TRANSCRIPT_TRIED,
    _docx,
    logger,
    types,
)


class MediaPrepareMixin:
    def _extract_request_text_for_display(self, parts: list, fallback: str = None) -> str:
        if fallback:
            return str(fallback).strip()
        if any(getattr(part, "inline_data", None) for part in (parts or [])):
            return self.strings.get("media_reply_placeholder", "[медиа-запрос]")
        return self.strings.get("no_text_query", "[запрос без текста]")

    def _save_memory_disabled_chats(self):
        self.db.set(
            self.strings["name"],
            DB_MEMORY_DISABLED_KEY,
            sorted(self.memory_disabled_chats),
        )

    async def _prepare_parts(self, message: Message, custom_text: str=None, reply_obj=None, *, media_client=None):
        dl_client = media_client or getattr(self, "client", None)
        final_parts, warnings=[], []
        prompt_text_chunks=[]
        user_args=custom_text if custom_text is not None else utils.get_args_raw(message)
        reply = reply_obj if reply_obj is not None else await message.get_reply_message()
        if types is None:
            text = user_args or ""
            if reply:
                reply_txt = getattr(reply, "message", None) or getattr(reply, "text", "") or self._rich_plain_text(reply)
                if not reply_txt and (getattr(reply, "media", None) or getattr(reply, "sticker", None) or self._rich_has_media(reply)):
                    reply_txt = "[Медиа/Стикер]"
                if reply_txt:
                    text = f"[Сообщение-реплай msg_id={reply.id}]: {reply_txt}\n\n[Текущее сообщение msg_id={message.id}]: {text}"
            return [text.strip() or " "], warnings
        if reply:
            try:
                reply_sender = await reply.get_sender()
                reply_author_name = get_display_name(reply_sender) if reply_sender else "Unknown"
                reply_raw_text = getattr(reply, "text", "") or getattr(reply, "message", "") or ""
                has_media = bool(reply.media or reply.sticker or self._rich_has_media(reply))
                reply_body = self._text_with_custom_emoji_hints(reply, reply_raw_text) if reply_raw_text else ("[Медиа/Стикер]" if has_media else "")
                if reply_body:
                    prompt_text_chunks.append(
                        f"[Сообщение-реплай msg_id={reply.id}] {reply_author_name}: {reply_body}"
                    )
            except Exception:
                reply_raw = getattr(reply, "text", "") or getattr(reply, "message", "") or ""
                if reply_raw:
                    prompt_text_chunks.append(
                        f"[Сообщение-реплай msg_id={reply.id}]: {self._text_with_custom_emoji_hints(reply, reply_raw)}"
                    )
        try:
            if getattr(message, "out", False) and getattr(self, "me", None):
                current_user_name = get_display_name(self.me)
            else:
                current_sender = await message.get_sender()
                current_user_name = get_display_name(current_sender) if current_sender else "User"
            prompt_text_chunks.append(
                f"[Текущее сообщение msg_id={message.id}] {current_user_name}: {self._text_with_custom_emoji_hints(message, user_args or '')}"
            )
        except Exception:
            prompt_text_chunks.append(
                f"[Текущее сообщение msg_id={message.id}]: {self._text_with_custom_emoji_hints(message, user_args or '')}"
            )
        import re
        urls = re.findall(r'https?://\S+', "\n".join(prompt_text_chunks))
        for url in urls:
            try:
                screenshot_path = await self._take_screenshot(url)
                if screenshot_path and await asyncio.to_thread(os.path.exists, screenshot_path):
                    data = await asyncio.to_thread(self._read_and_remove_sync, screenshot_path)
                    if types:
                        final_parts.append(types.Part(inline_data=types.Blob(mime_type="image/png", data=data)))
            except Exception as e:
                warnings.append(f"⚠️ Ошибка создания скриншота для {url}: {e}")
        own_media = await self._message_attachments(message)
        media_source = message if own_media or message.sticker else reply
        media_messages = []
        async def _fetch_album(m_source):
            try:
                msgs = await dl_client.get_messages(m_source.chat_id, limit=10, min_id=m_source.id - 10, max_id=m_source.id + 10)
                msgs = [m for m in msgs if getattr(m, "grouped_id", None) == m_source.grouped_id and (m.media or m.sticker)]
                if not any(m.id == m_source.id for m in msgs):
                    msgs.append(m_source)
                msgs.sort(key=lambda x: x.id)
                return msgs
            except Exception as e:
                logger.warning(f"Failed to fetch album: {e}")
                return [m_source]

        if media_source and getattr(media_source, "grouped_id", None):
            media_messages = await _fetch_album(media_source)
        elif media_source:
            media_messages = [media_source]
        attachments = []
        for m_obj in media_messages:
            found = await self._message_attachments(m_obj) or ([m_obj] if m_obj.sticker else [])
            if len(found) > self._RICH_MEDIA_MAX:
                warnings.append(f"⚠️ В сообщении {len(found)} вложений, взяты первые {self._RICH_MEDIA_MAX}.")
            attachments.extend(found[:self._RICH_MEDIA_MAX])
        media_messages = attachments
        has_media = bool(media_messages)
        async def get_bytes(m_obj):
            bio = io.BytesIO()
            await dl_client.download_media(m_obj, bio)
            return bio.getvalue()

        processed_ids = set()
        for m_src in media_messages:
            doc_obj = getattr(m_src, "document", None)
            photo_obj = getattr(m_src, "photo", None)
            if getattr(doc_obj, "id", None) is not None:
                seen_key = ("doc", doc_obj.id)
            elif getattr(photo_obj, "id", None) is not None:
                seen_key = ("photo", photo_obj.id)
            else:
                seen_key = ("msg", m_src.id)
            if seen_key in processed_ids:
                continue
            processed_ids.add(seen_key)
            if m_src.sticker and hasattr(m_src.sticker, 'mime_type') and m_src.sticker.mime_type=='application/x-tgsticker':
                alt_text=next((attr.alt for attr in m_src.sticker.attributes if isinstance(attr, DocumentAttributeSticker)), "?")
                strip = None
                with contextlib.suppress(Exception):
                    strip = await self._sticker_storyboard_png(await get_bytes(m_src.sticker), "application/x-tgsticker")
                if strip:
                    final_parts.append(types.Part(inline_data=types.Blob(mime_type="image/png", data=strip)))
                    prompt_text_chunks.append(f"[Анимированный стикер {alt_text}: картинка - 3 кадра анимации слева направо]")
                else:
                    prompt_text_chunks.append(f"[Отправлен анимированный стикер: {alt_text}]")
            elif m_src.sticker and hasattr(m_src.sticker, 'mime_type'):
                sticker_mime = str(getattr(m_src.sticker, 'mime_type', '') or '')
                alt_text = next(
                    (attr.alt for attr in m_src.sticker.attributes if isinstance(attr, DocumentAttributeSticker)),
                    "?",
                )
                try:
                    raw_sticker = await get_bytes(m_src.sticker)
                except Exception as e:
                    warnings.append(f"⚠️ Ошибка скачивания стикера: {e}")
                    raw_sticker = b""
                if raw_sticker and sticker_mime in ("image/webp", "image/png", "image/jpeg"):
                    try:
                        img = Image.open(io.BytesIO(raw_sticker)).convert("RGBA")
                        bio_out = io.BytesIO()
                        img.save(bio_out, format="PNG")
                        final_parts.append(
                            types.Part(inline_data=types.Blob(mime_type="image/png", data=bio_out.getvalue()))
                        )
                        if alt_text and alt_text != "?":
                            prompt_text_chunks.append(f"[Стикер: {alt_text}]")
                    except Exception as e:
                        warnings.append(f"⚠️ Ошибка конвертации стикера: {e}")
                elif raw_sticker and sticker_mime.startswith("video/"):
                    strip = None
                    with contextlib.suppress(Exception):
                        strip = await self._sticker_storyboard_png(raw_sticker, sticker_mime)
                    if strip:
                        final_parts.append(types.Part(inline_data=types.Blob(mime_type="image/png", data=strip)))
                        prompt_text_chunks.append(f"[Видео-стикер {alt_text}: картинка - 3 кадра анимации слева направо]")
                    else:
                        prompt_text_chunks.append(f"[Видео-стикер: {alt_text}]")
                else:
                    prompt_text_chunks.append(f"[Стикер: {alt_text}]")
            else:
                media, mime_type, filename = m_src.media, "application/octet-stream", "file"
                if m_src.photo: mime_type="image/jpeg"
                elif hasattr(m_src, "document") and m_src.document:
                    mime_type=getattr(m_src.document, "mime_type", mime_type)
                    doc_attr=next((attr for attr in m_src.document.attributes if isinstance(attr, DocumentAttributeFilename)), None)
                    if doc_attr: filename=doc_attr.file_name
                if mime_type.startswith("image/"):
                    try:
                        data = await get_bytes(media)
                        if data and "gif" not in mime_type:
                            try:
                                with Image.open(io.BytesIO(data)) as im:
                                    max_dim = 1600
                                    w, h = im.size
                                    if max(w, h) > max_dim or len(data) > 500 * 1024:
                                        if max(w, h) > max_dim:
                                            ratio = max_dim / max(w, h)
                                            new_w, new_h = max(1, int(w * ratio)), max(1, int(h * ratio))
                                            im = im.resize((new_w, new_h), Image.Resampling.LANCZOS)
                                        if im.mode in ("RGBA", "P", "LA"):
                                            im = im.convert("RGB")
                                        buf = io.BytesIO()
                                        im.save(buf, format="JPEG", quality=85, optimize=True)
                                        data = buf.getvalue()
                                        mime_type = "image/jpeg"
                            except Exception as _e_img:
                                logger.debug("Failed to optimize image: %s", _e_img)
                        final_parts.append(types.Part(inline_data=types.Blob(mime_type=mime_type, data=data)))
                    except Exception as e: warnings.append(f"⚠️ Ошибка обработки изображения '{filename}': {e}")
                elif mime_type in self.TEXT_MIME_TYPES or filename.split('.')[-1] in ('txt', 'py', 'js', 'json', 'md', 'html', 'css', 'sh', 'yaml', 'yml', 'toml', 'ini', 'cfg', 'conf', 'csv', 'xml', 'sql', 'go', 'rs', 'java', 'kt', 'rb', 'php', 'c', 'cpp', 'h', 'ts', 'jsx', 'tsx', 'vue', 'svelte'):
                    try:
                        data = await get_bytes(media)
                        file_content=data.decode('utf-8', errors='replace')
                        prompt_text_chunks.insert(0, f"[Содержимое файла '{filename}']: \n```\n{file_content}\n```")
                    except Exception as e: warnings.append(f"⚠️ Ошибка чтения файла '{filename}': {e}")
                elif mime_type == "application/pdf" or filename.lower().endswith(".pdf"):
                    try:
                        data = await get_bytes(media)
                        pdf_text = await self._extract_pdf_text_async(data)
                        if pdf_text:
                            prompt_text_chunks.insert(0, f"[PDF файл '{filename}']: \n{pdf_text}")
                        else:
                            warnings.append(f"⚠️ PDF '{filename}': текст не извлечён (возможно, отсканированный документ).")
                    except Exception as e:
                        warnings.append(f"⚠️ Ошибка чтения PDF '{filename}': {e}")
                elif mime_type in ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/msword") or filename.lower().endswith((".docx", ".doc")):
                    try:
                        data = await get_bytes(media)
                        docx_text = await self._extract_docx_text_async(data)
                        if docx_text:
                            prompt_text_chunks.insert(0, f"[DOCX файл '{filename}']: \n{docx_text}")
                        else:
                            warnings.append(f"⚠️ DOCX '{filename}': текст не извлечён.")
                    except Exception as e:
                        warnings.append(f"⚠️ Ошибка чтения DOCX '{filename}': {e}")
                elif mime_type in ("application/zip", "application/x-zip-compressed", "multipart/x-zip") or filename.lower().endswith(".zip"):
                    try:
                        data = await get_bytes(media)
                        zip_text, zip_warning = self._extract_zip_text(data, filename)
                        if zip_text:
                            prompt_text_chunks.insert(0, zip_text)
                        if zip_warning:
                            warnings.append(zip_warning)
                    except Exception as e:
                        warnings.append(f"⚠️ Ошибка чтения ZIP '{filename}': {e}")
                elif mime_type.startswith("audio/"):
                    audio_data, transcript, err = await self._process_audio_file(media, filename, media_client=dl_client)
                    if err: warnings.append(err)
                    if transcript:
                        engine = _TRANSCRIPT_ENGINE.get()
                        src = f" ({engine})" if engine else ""
                        prompt_text_chunks.insert(0, f"[Транскрипция аудиофайла '{filename}'{src}]: \n«{transcript}»")
                    if audio_data: final_parts.append(types.Part(inline_data=types.Blob(mime_type="audio/mpeg", data=audio_data)))
                elif mime_type.startswith("video/"):
                    video_data, transcript, err = await self._process_video_file(media, filename, media_client=dl_client)
                    if err: warnings.append(err)
                    if transcript:
                        engine = _TRANSCRIPT_ENGINE.get()
                        src = f" ({engine})" if engine else ""
                        prompt_text_chunks.insert(0, f"[Транскрипция аудиодорожки видео '{filename}'{src}]: \n«{transcript}»")
                    elif not err and _TRANSCRIPT_TRIED.get():
                        prompt_text_chunks.insert(0, f"[Видео '{filename}': аудиодорожка без распознаваемой речи (фоновая музыка / звуковые эффекты)]")
                    if video_data: final_parts.append(types.Part(inline_data=types.Blob(mime_type="video/mp4", data=video_data)))
        with contextlib.suppress(Exception):
            _REQUEST_CUSTOM_EMOJI.set(tuple(self._custom_emoji_fragments(message)))
        with contextlib.suppress(Exception):
            emoji_imgs = await self._custom_emoji_images([message, reply])
            _REQUEST_EMOJI_IMAGES.set(len(emoji_imgs))
            for png, alt, doc_id in emoji_imgs:
                final_parts.append(types.Part(inline_data=types.Blob(mime_type="image/png", data=png)))
                prompt_text_chunks.append(
                    f"[Премиум-эмодзи {alt or ''} (emoji-id {doc_id}) - приложен картинкой: смотри, что на ней изображено]"
                )
        if not user_args and has_media and not final_parts and not any("[Содержимое файла" in chunk for chunk in prompt_text_chunks):
            prompt_text_chunks.append(self.strings["media_reply_placeholder"])
        full_prompt_text="\n".join(chunk for chunk in prompt_text_chunks if chunk and chunk.strip()).strip()
        if full_prompt_text:
            if types is not None:
                final_parts.insert(0, types.Part(text=full_prompt_text))
            else:
                final_parts.insert(0, full_prompt_text)
        if any(getattr(p, "inline_data", None) is not None for p in final_parts):
            self._schedule_heap_trim()
        return final_parts, warnings

    def _extract_pdf_text(self, data: bytes) -> str:
        if not PDF_AVAILABLE or _PdfReader is None:
            return ""
        MAX_PAGES = 256
        MAX_CHARS = 500_000
        try:
            reader = _PdfReader(io.BytesIO(data))
            pages_text = []
            total_chars = 0
            for i, page in enumerate(reader.pages):
                if i >= MAX_PAGES:
                    pages_text.append(f"\n[…усечено на {MAX_PAGES}-й странице]")
                    break
                text = page.extract_text() or ""
                if text.strip():
                    pages_text.append(f"[Страница {i+1}]\n{text}")
                    total_chars += len(text)
                    if total_chars >= MAX_CHARS:
                        pages_text.append(f"\n[…усечено по лимиту {MAX_CHARS} символов]")
                        break
            return "\n\n".join(pages_text)
        except Exception as e:
            logger.warning(f"PDF extract error: {e}")
            return ""

    async def _extract_pdf_text_async(self, data: bytes) -> str:
        return await asyncio.to_thread(self._extract_pdf_text, data)

    def _extract_docx_text(self, data: bytes) -> str:
        if not DOCX_AVAILABLE or _docx is None:
            try:
                import zipfile as _zf, re as _re
                with _zf.ZipFile(io.BytesIO(data)) as z:
                    if "word/document.xml" in z.namelist():
                        xml = z.read("word/document.xml").decode("utf-8", errors="replace")
                        text = _re.sub(r"<[^>]+>", " ", xml)
                        text = _re.sub(r"\s{2,}", "\n", text).strip()
                        return text[:500_000]
            except Exception:
                pass
            return ""
        try:
            doc = _docx.Document(io.BytesIO(data))
            paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
            joined = "\n".join(paragraphs)
            return joined[:500_000]
        except Exception as e:
            logger.warning(f"DOCX extract error: {e}")
            return ""

    async def _extract_docx_text_async(self, data: bytes) -> str:
        return await asyncio.to_thread(self._extract_docx_text, data)

    def _extract_zip_text(self, data: bytes, filename: str, max_files: int = 24, max_chars: int = 180000) -> tuple:
        text_exts = {
            "txt", "md", "markdown", "py", "js", "ts", "jsx", "tsx", "json", "jsonl",
            "html", "htm", "css", "xml", "csv", "yml", "yaml", "toml", "ini", "cfg",
            "conf", "sql", "go", "rs", "java", "kt", "rb", "php", "c", "cpp", "h",
            "hpp", "cs", "sh", "bat", "ps1", "dockerfile", "env", "log",
        }
        try:
            chunks = []
            skipped = 0
            used_chars = 0
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                members = [info for info in archive.infolist() if not info.is_dir()]
                for info in members:
                    if len(chunks) >= max_files or used_chars >= max_chars:
                        skipped += 1
                        continue
                    member_name = info.filename.replace("\\", "/")
                    base = os.path.basename(member_name).lower()
                    ext = base.rsplit(".", 1)[-1] if "." in base else base
                    if ext not in text_exts and base != "dockerfile":
                        skipped += 1
                        continue
                    if info.file_size > 2 * 1024 * 1024:
                        skipped += 1
                        continue
                    raw = archive.read(info)
                    content = raw.decode("utf-8", errors="replace").strip()
                    if not content:
                        continue
                    remaining = max_chars - used_chars
                    if len(content) > remaining:
                        content = content[:remaining] + "\n...[обрезано]"
                    used_chars += len(content)
                    chunks.append(f"[ZIP {filename} :: {member_name}]\n```\n{content}\n```")
            if not chunks:
                return "", f"⚠️ ZIP '{filename}': не найдено поддерживаемых текстовых файлов."
            warning = ""
            if skipped:
                warning = f"ℹ️ ZIP '{filename}': часть файлов пропущена ({skipped}), в контекст добавлены первые {len(chunks)}."
            return "\n\n".join(chunks), warning
        except Exception as e:
            logger.warning("ZIP extract error: %s", e)
            return "", f"⚠️ Ошибка чтения ZIP '{filename}': {e}"
