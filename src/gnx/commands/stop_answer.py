""".gstop и .gans."""

import os
import time
import asyncio
import uuid
import tempfile
import contextlib
from heroku import loader, utils
from herokutl.tl.types import Message
from gnx import safe_fs as gnx_safe_fs
from ..base import VIDEO_LIGHT_OVER, AskAnswer, _STOP_ENTRY, _kill_process_tree, _spawn, logger


class CommandsStopAnswerMixin:
    def _match_session_key(self, target_id):
        if not target_id or not hasattr(self, "_request_sessions") or not self._request_sessions:
            return None
        if target_id in self._request_sessions:
            return target_id
        tid_str = str(target_id).strip()
        for k in self._request_sessions:
            if str(k).strip() == tid_str:
                return k
        try:
            t_int = int(target_id)
            t_abs = abs(t_int)
            t_unmarked = int(tid_str.replace("-100", "")) if "-100" in tid_str else t_abs
            for k in self._request_sessions:
                try:
                    k_int = int(k)
                    k_abs = abs(k_int)
                    k_str = str(k).strip()
                    k_unmarked = int(k_str.replace("-100", "")) if "-100" in k_str else k_abs
                    if t_abs == k_abs or t_unmarked == k_unmarked or t_abs == k_unmarked or t_unmarked == k_abs:
                        return k
                except Exception:
                    continue
        except Exception:
            pass
        return None

    def _stop_registry(self) -> dict:
        reg = getattr(self, "_stoppables", None)
        if reg is None:
            reg = self._stoppables = {}
        return reg

    def _stop_register(self, kind: str, label: str, chat_id, entry: dict = None) -> dict:
        entry = entry if entry is not None else {}
        entry.setdefault("cancel_event", asyncio.Event())
        entry.setdefault("task", asyncio.current_task())
        entry.setdefault("proc", None)
        entry.setdefault("status_msg", None)
        entry.setdefault("start_time", time.time())
        entry.update({"kind": kind, "label": label, "chat_id": chat_id, "token": uuid.uuid4().hex[:10]})
        self._stop_registry()[entry["token"]] = entry
        return entry

    def _stop_unregister(self, entry: dict):
        if entry:
            self._stop_registry().pop(entry.get("token"), None)

    @staticmethod
    def _chat_ids_match(a, b) -> bool:
        if a is None or b is None:
            return False
        sa, sb = str(a).strip(), str(b).strip()
        if sa == sb:
            return True
        try:
            na = abs(int(sa.replace("-100", "", 1) if sa.startswith("-100") else sa))
            nb = abs(int(sb.replace("-100", "", 1) if sb.startswith("-100") else sb))
            return na == nb
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _fmt_elapsed(seconds: float) -> str:
        seconds = max(0, int(seconds))
        if seconds < 60:
            return f"{seconds} с"
        m, sec = divmod(seconds, 60)
        if m < 60:
            return f"{m} мин {sec:02d} с"
        h, m = divmod(m, 60)
        return f"{h} ч {m:02d} мин"

    def _stop_status_text(self, session: dict) -> str:
        label = utils.escape_html(str(session.get("label") or "Запрос"))
        elapsed = self._fmt_elapsed(time.time() - float(session.get("start_time") or time.time()))
        return self._apply_ui_theme_text(f"🛑 <b>Остановлено</b>\n<blockquote>{label} · через {elapsed}</blockquote>", promote_leading=True)

    async def _stop_edit_status(self, st_msg, text: str) -> bool:
        if not st_msg:
            return False
        try:
            if isinstance(st_msg, Message):
                await self._ui_answer(st_msg, text)
            elif hasattr(st_msg, "edit"):
                if await st_msg.edit(text, reply_markup=None) is False:
                    return False
            return True
        except Exception as exc:
            logger.debug("stop: status edit failed: %s", exc)
            return False

    def _attach_live_state(self, chat_id, state: dict) -> None:
        with contextlib.suppress(Exception):
            sess = (getattr(self, "_request_sessions", None) or {}).get(self._match_session_key(chat_id))
            if sess is not None:
                sess.setdefault("live_states", []).append(state)

    @staticmethod
    async def _freeze_live_states(states) -> None:
        states = [st for st in (states or []) if isinstance(st, dict)]
        for st in states:
            st["stopped"] = True
            for key in ("task", "_wait_task"):
                t_obj = st.get(key)
                if t_obj and not t_obj.done():
                    t_obj.cancel()
        for _ in range(40):
            if not any(st.get("busy") for st in states):
                break
            await asyncio.sleep(0.05)

    async def _terminate_request_session(self, session: dict, cid=None, *, notify_bot_pm: bool = False):
        if not session:
            return
        ev = session.get("cancel_event")
        if ev and not ev.is_set():
            ev.set()
        session["cancelled"] = True

        proc = session.get("proc")
        if proc:
            with contextlib.suppress(Exception):
                if hasattr(proc, "pid") and proc.pid:
                    _kill_process_tree(proc)
                else:
                    proc.kill()

        session["stop_notified"] = True
        task = session.get("task")
        if task and not task.done():
            with contextlib.suppress(Exception):
                task.cancel()
            await asyncio.sleep(0)

        await self._freeze_live_states(session.get("live_states"))
        stop_text = self._stop_status_text(session)
        if session.get("bot_pm_draft"):
            if notify_bot_pm and hasattr(self, "_send_bot_pm_notice"):
                rich_md = self._rich_blocks_from_tg_html(stop_text) if hasattr(self, "_rich_blocks_from_tg_html") else None
                await self._send_bot_pm_notice(stop_text, rich_markdown=rich_md)
            elif hasattr(self, "_clear_rich_draft"):
                await self._clear_rich_draft()
        if not await self._stop_edit_status(session.get("status_msg"), stop_text):
            async def _retry_notice(st_msg=session.get("status_msg")):
                await asyncio.sleep(2.0)
                await self._stop_edit_status(st_msg, stop_text)
            if session.get("status_msg"):
                _spawn(_retry_notice())

        if cid is not None:
            self._chat_running.discard(cid)
        sess_cid = session.get("chat_id")
        if sess_cid:
            self._chat_running.discard(sess_cid)
        self._stop_unregister(session)

        async def _delayed_cleanup():
            await asyncio.sleep(2.0)
            for key in {cid, sess_cid}:
                if key is not None and self._request_sessions.get(key) is session:
                    self._request_sessions.pop(key, None)
        _spawn(_delayed_cleanup())

    async def _run_stoppable(self, kind: str, label: str, message, impl):
        entry = self._stop_register(kind, label, utils.get_chat_id(message))
        token = _STOP_ENTRY.set(entry)
        try:
            return await impl(message)
        except asyncio.CancelledError:
            if not entry.get("cancelled"):
                raise
            if not entry.get("stop_notified"):
                await self._stop_edit_status(entry.get("status_msg") or message, self._stop_status_text(entry))
            return None
        finally:
            _STOP_ENTRY.reset(token)
            self._stop_unregister(entry)

    @staticmethod
    def _stop_attach_status(status_msg):
        entry = _STOP_ENTRY.get()
        if entry is not None and status_msg is not None:
            entry["status_msg"] = status_msg

    @classmethod
    def _gans_has_media(cls, msg) -> bool:
        return bool(msg is not None and (getattr(msg, "media", None) or getattr(msg, "sticker", None)
                                         or cls._rich_has_media(msg)))

    async def _gans_album(self, msg) -> list:
        gid = getattr(msg, "grouped_id", None)
        if not gid:
            return [msg]
        try:
            around = await self.client.get_messages(msg.chat_id, limit=20, min_id=msg.id - 10, max_id=msg.id + 10)
            group = [m for m in (around or []) if getattr(m, "grouped_id", None) == gid and self._gans_has_media(m)]
        except Exception:
            group = []
        if not any(getattr(m, "id", None) == msg.id for m in group):
            group.append(msg)
        return sorted(group, key=lambda m: m.id)

    @staticmethod
    def _gans_file_kind(msg) -> str:
        if getattr(msg, "photo", None) or getattr(msg, "sticker", None):
            return ""
        mime = str(getattr(getattr(msg, "document", None), "mime_type", "") or "").lower()
        if not getattr(msg, "document", None) or mime.startswith("image/"):
            return ""
        if mime.startswith("video/"):
            return "video"
        if mime.startswith("audio/"):
            return "audio"
        return "file"

    def _gans_prune_files(self, directory: str, root: str = "") -> None:
        cutoff = time.time() - self._GANS_FILE_TTL
        if not gnx_safe_fs or not root:
            return
        with contextlib.suppress(Exception):
            dfd = gnx_safe_fs.open_dir(directory, root, create=False)
            try:
                for entry in os.scandir(dfd):
                    if entry.is_file(follow_symlinks=False) and entry.stat(follow_symlinks=False).st_mtime < cutoff:
                        with contextlib.suppress(Exception):
                            os.remove(entry.name, dir_fd=dfd)
            finally:
                os.close(dfd)

    async def _gans_save_files(self, media_messages, chat_id, *, light_videos: bool = False,
                               ready_light: bytes = b"") -> list:
        out, attachments = [], []
        for item in media_messages:
            attachments.extend((await self._message_attachments(item))[:self._RICH_MEDIA_MAX])
        candidates = [(m, self._gans_file_kind(m)) for m in attachments]
        candidates = [(m, k) for m, k in candidates if k]
        if not candidates:
            return out
        max_bytes = max(1, int(self.config.get("bridge_max_file_mb") or 100)) * 1024 * 1024
        workspace = await utils.run_sync(self._get_chat_workspace, chat_id, "gemini")
        directory = os.path.join(workspace, "gans-media")
        await utils.run_sync(self._gans_prune_files, directory, workspace)
        used_names = set()
        for number, (msg, kind) in enumerate(candidates, 1):
            file_info = getattr(msg, "file", None)
            size = int(getattr(file_info, "size", None) or getattr(getattr(msg, "document", None), "size", 0) or 0)
            if size > max_bytes:
                continue
            name = self._sanitize_attachment_filename(getattr(file_info, "name", None) or "", fallback=f"{kind}")
            ext = getattr(file_info, "ext", None) or ""
            if ext and not name.lower().endswith(ext.lower()):
                name += ext
            fname = f"{int(time.time())}_{getattr(msg, 'id', 0)}_{name}"
            if fname in used_names:
                fname = f"{number}_{fname}"
            used_names.add(fname)
            try:
                saved, saved_size = await self._download_into_workspace(msg, directory, fname, workspace)
            except Exception as exc:
                logger.info("gans: could not save attachment: %s", str(exc)[:200])
                continue
            if not saved:
                continue
            entry = {"path": saved, "kind": kind, "name": name, "size": size or saved_size}
            if kind == "video" and light_videos and entry["size"] > VIDEO_LIGHT_OVER:
                single = sum(1 for _m, k in candidates if k == "video") == 1
                if single and ready_light and len(ready_light) <= VIDEO_LIGHT_OVER:
                    light_name = f"{os.path.splitext(fname)[0][:150]}.light.mp4"
                    with contextlib.suppress(Exception):
                        await utils.run_sync(self._gans_write_new, directory, light_name, ready_light, workspace)
                        entry["light"] = os.path.join(directory, light_name)
                if not entry.get("light"):
                    entry["light"] = await self._workspace_light_video(saved, workspace)
            out.append(entry)
        return out

    @staticmethod
    def _gans_write_new(directory: str, name: str, data: bytes, workspace: str) -> None:
        with gnx_safe_fs.open_new(directory, name, workspace) as fh:
            fh.write(data)

    async def _gans_collect(self, message, reply) -> tuple:
        note_lines, images, videos = [], [], []
        try:
            parts, warnings = await self._prepare_parts(message, custom_text="", reply_obj=reply)
        except Exception as exc:
            parts, warnings = [], [f"⚠️ Вложение не разобрано: {exc}"]
        placeholder = str(self.strings.get("media_reply_placeholder", "") or "")
        for part in parts or ():
            text = part if isinstance(part, str) else getattr(part, "text", None)
            blob = None if isinstance(part, str) else getattr(part, "inline_data", None)
            if text:
                for line in str(text).splitlines():
                    if line.startswith("[Текущее сообщение") or (placeholder and line.strip() == placeholder):
                        continue
                    note_lines.append(line)
                continue
            if blob is None or not getattr(blob, "data", None):
                continue
            mime = str(getattr(blob, "mime_type", "") or "")
            if mime.startswith("image/"):
                images.append({"data": blob.data, "mime_type": mime, "alt": "", "emoji_id": ""})
            elif mime.startswith("video/"):
                videos.append(blob.data)
        note_lines.extend(str(w) for w in warnings or ())
        watches_video = self._agent_watches_video()
        media_source = message if self._gans_has_media(message) else (reply if self._gans_has_media(reply) else None)
        files = []
        if media_source is not None:
            with contextlib.suppress(Exception):
                files = await self._gans_save_files(
                    await self._gans_album(media_source), utils.get_chat_id(message), light_videos=watches_video,
                    ready_light=videos[0] if len(videos) == 1 else b"")
        saved_videos = [f for f in files if f["kind"] == "video"]
        open_whole = watches_video and len(saved_videos) >= len(videos) and all(
            f.get("light") or f["size"] <= VIDEO_LIGHT_OVER for f in saved_videos)
        if not open_whole:
            for data in videos:
                images.extend(await self._gans_keyframes(data))
        if len(images) > self._GANS_MAX_IMAGES:
            note_lines.insert(0, f"[Показаны первые {self._GANS_MAX_IMAGES} картинок, ещё "
                                 f"{len(images) - self._GANS_MAX_IMAGES} не показаны]")
        for f in files:
            if f["kind"] == "video" and open_whole:
                hint = (f" Открой видео через read_file - увидишь и услышишь его целиком: {f.get('light') or f['path']}"
                        + (" (лёгкая копия, меньше оригинала)." if f.get("light") else "."))
            elif f["kind"] == "video":
                hint = " Это полное видео (выше - только 4 кадра): открой файл через view_file, если нужно посмотреть целиком."
            else:
                hint = " Открой через view_file / read_file, если нужно."
            note_lines.append(f"[Полный файл ({f['kind']}, {f['size']} байт): {f['path']}]{hint}")
        note = "\n".join(line for line in note_lines if line.strip()).strip()
        if len(note) > self._GANS_NOTE_MAX:
            note = note[: self._GANS_NOTE_MAX] + "\n… (обрезано; полный файл - по пути выше/ниже)"
        return note, images[: self._GANS_MAX_IMAGES], files

    async def _gans_keyframes(self, video_bytes: bytes) -> list:
        tmp_path, frames = None, []
        try:
            fd, tmp_path = tempfile.mkstemp(suffix=".mp4", prefix="gnx_gans_")
            with os.fdopen(fd, "wb") as fh:
                fh.write(video_bytes)
            for fp in await self._extract_video_keyframes(tmp_path, count=4) or ():
                try:
                    frames.append({"data": await self._read_file_bytes_async(fp), "mime_type": "image/jpeg",
                                   "alt": "кадр видео", "emoji_id": ""})
                finally:
                    with contextlib.suppress(Exception):
                        os.remove(fp)
        except Exception as exc:
            logger.info("gans: keyframes failed: %s", str(exc)[:200])
        finally:
            if tmp_path:
                with contextlib.suppress(Exception):
                    os.remove(tmp_path)
        return frames

    async def _gans_delete_command(self, message) -> None:
        targets = [message]
        if getattr(message, "grouped_id", None):
            with contextlib.suppress(Exception):
                targets = [m for m in await self._gans_album(message) if getattr(m, "out", False)] or [message]
        for m in targets:
            with contextlib.suppress(Exception):
                await m.delete()

    @loader.command(alias="гответ", aliases=["гответ"])
    async def gans(self, message: Message):
        """[текст] (+ медиа или реплай) - ответить на вопрос модели: текст, премиум-эмодзи, фото, файлы, голосовые, видео."""
        html_text = ""
        with contextlib.suppress(Exception):
            html_text = str(utils.get_args_html(message) or "").strip()
        plain = str(utils.get_args_raw(message) or "").strip()
        reply = None
        with contextlib.suppress(Exception):
            getter = getattr(message, "get_reply_message", None)
            reply = await getter() if getter else None
        has_media = self._gans_has_media(message) or self._gans_has_media(reply)
        if not plain and not html_text and not has_media and reply is None:
            await self._ui_answer(message, "⚠️ <b>Напишите ответ:</b> <code>.gans текст</code> (можно с медиа или реплаем)")
            return
        token, waiter = self._ask_user_waiter_for(utils.get_chat_id(message))
        if not token:
            await self._ui_answer(message, "💤 <b>Модель сейчас ничего не спрашивает.</b>")
            return
        if not waiter.get("allow_text"):
            await self._ui_answer(message, "⚠️ <b>В этом вопросе свой ответ не предусмотрен</b> - выберите вариант кнопкой.")
            return
        if has_media:
            with contextlib.suppress(Exception):
                await message.edit("⏳ <i>обрабатываю вложение…</i>")
        note, images, files = "", [], []
        if has_media or reply is not None:
            note, images, files = await self._gans_collect(message, reply)
        if not images and html_text and "<tg-emoji" in html_text:
            with contextlib.suppress(Exception):
                images = [
                    {"png": png, "alt": alt, "emoji_id": doc_id}
                    for png, alt, doc_id in await self._custom_emoji_images([message])
                ]
        text = (html_text or plain)[:4000] or ("(ответ во вложении)" if (has_media or note) else "")
        answer = AskAnswer(text, images=images, note=note, files=files)
        shown = html_text[:4000] if html_text else utils.escape_html(text)
        if has_media or files:
            shown += f"\n📎 <i>вложение: {len(images)} изобр.{', ' + str(len(files)) + ' файл.' if files else ''}</i>"
        waiter["answer_html"] = shown
        if not self._ask_user_resolve(token, "answered", answer):
            waiter.pop("answer_html", None)
            await self._ui_answer(message, "💤 <b>Вопрос уже неактуален.</b>")
            return
        await self._gans_delete_command(message)

    async def _stop_matching_sessions(self, *, chat_ids=None, stop_all: bool = False) -> tuple[list[str], int]:
        reg = self._stop_registry()
        if stop_all:
            targets = list(reg.values())
        else:
            cids = set(chat_ids or ())
            targets = [e for e in reg.values() if any(self._chat_ids_match(e.get("chat_id"), c) for c in cids)]
        if not targets:
            return [], len(reg)
        lines = []
        for entry in targets:
            elapsed = self._fmt_elapsed(time.time() - float(entry.get("start_time") or time.time()))
            lines.append(f"• {utils.escape_html(str(entry.get('label') or 'Запрос'))} · {elapsed}")
            chat_key = self._match_session_key(entry.get("chat_id"))
            await self._terminate_request_session(entry, chat_key, notify_bot_pm=False)
        return lines, len(reg)

    @loader.command(alias="гстоп", aliases=["гстоп", "stop", "стоп"])
    async def gstop(self, message: Message):
        """[all] - остановить то, что выполняется в этом чате (запросы, .gresearch, .gimg, .gmusic); all - везде."""
        args = utils.get_args_raw(message).strip().lower()
        stop_all = args in ("all", "все", "всё")
        chat_ids = {utils.get_chat_id(message), getattr(message, "chat_id", None)}
        lines, others = await self._stop_matching_sessions(chat_ids=chat_ids, stop_all=stop_all)
        if not lines:
            text = "💤 <b>Сейчас здесь ничего не выполняется.</b>"
            if others:
                text += f"\n<i>В других чатах: {others}</i> - <code>.gstop all</code>"
            return await self._ui_answer(message, text)
        head = "🛑 <b>Остановлено</b>" if len(lines) == 1 else f"🛑 <b>Остановлено: {len(lines)}</b>"
        await self._ui_answer(message, head + "\n<blockquote>" + "\n".join(lines) + "</blockquote>")
