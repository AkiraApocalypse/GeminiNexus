"""Подтверждения и вопросы владельцу."""

import re
import io
import time
import asyncio
import uuid
import base64
import json
import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl import types as tg_types
from gnx import eval_worker as gnx_eval_worker
from gnx.bridge.catalog import BRIDGE_PREVIEW_FIELD_CHARS, BridgeActionError, BridgeResult, _BRIDGE_REQUEST
from ..base import _IPC_PEER_ALIVE, _PictureB64, _spawn, logger


class BridgeAskUserMixin:
    def _bridge_confirm_timeout(self) -> float:
        timeout = max(30, int(self.config["bridge_confirm_timeout"]))
        request = _BRIDGE_REQUEST.get()
        if str(getattr(request, "provider", "") or "").strip().lower() == "agy":
            timeout = min(timeout, 180)
        return float(timeout)

    def _bridge_confirm_reminder_delay(self) -> float:
        return 30.0

    @staticmethod
    def _bridge_preview_value(value):
        if isinstance(value, bytes):
            return f"<{len(value)} bytes>"
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
        if len(text) <= BRIDGE_PREVIEW_FIELD_CHARS:
            return value
        return f"{text[:BRIDGE_PREVIEW_FIELD_CHARS]}…[обрезано {len(text) - BRIDGE_PREVIEW_FIELD_CHARS}]"

    async def _bridge_target_label(self, peer) -> str:
        if peer is None:
            return ""
        try:
            entity = peer if isinstance(peer, (tg_types.User, tg_types.Channel, tg_types.Chat)) else await asyncio.wait_for(
                self.client.get_entity(peer), timeout=5
            )
        except Exception:
            return ""
        ent_id = getattr(entity, "id", None)
        if ent_id is not None and self._is_codex_bridge_self_id(ent_id):
            return "Избранное (ты сам)"
        name = (getattr(entity, "title", None)
                or " ".join(x for x in (getattr(entity, "first_name", ""), getattr(entity, "last_name", "")) if x)
                or "")
        extra = [f"@{entity.username}"] if getattr(entity, "username", None) else []
        if isinstance(entity, tg_types.Channel):
            extra.append("канал" if getattr(entity, "broadcast", False) else "группа")
        elif isinstance(entity, tg_types.Chat):
            extra.append("группа")
        elif getattr(entity, "bot", False):
            extra.append("бот")
        if ent_id is not None:
            extra.append(f"id {ent_id}")
        return f"{name or '-'} ({', '.join(extra)})" if extra else (name or "")

    async def _bridge_confirm_text(self, action_name: str, action: dict) -> str:
        esc = utils.escape_html
        action = action or {}
        if action_name.startswith("custom."):
            args = "\n".join(f"{k}: {v}" for k, v in action.items() if k != "action" and not str(k).startswith("_"))
            if len(args) > 2500:
                args = f"{args[:2500]}\n… показано начало из {len(args)} символов"
            return "\n".join([
                self.strings["bridge_confirm_title"], "",
                f"<b>Действие:</b> {esc(action_name)}", "",
                "⚠️ <b>Это твой инструмент:</b> что он сделает внутри, мост не проверяет.", "",
                f"<b>Что передаёт модель:</b>\n<blockquote expandable>{esc(args) or '-'}</blockquote>", "",
                f"<i>Без ответа - отказ через {max(1, int(self._bridge_confirm_timeout() // 60))} мин.</i>",
            ])
        public = {
            key: value for key, value in action.items()
            if not str(key).startswith("_") and value not in (None, "", [], False)
        }
        target = str(public.get("target") or public.get("user") or public.get("query") or "current_chat")
        label = str(action.get("_target_label") or "").strip()
        human = self._BRIDGE_ACTION_HUMAN.get(action_name)
        if not human:
            with contextlib.suppress(Exception):
                human = str(self._bridge_action_specs().get(action_name, {}).get("name") or "")
        lines = [
            self.strings["bridge_confirm_title"],
            "",
            f"<b>Действие:</b> {esc(human or action_name)}",
        ]
        if action_name != "telegram_eval":
            lines.append(f"<b>Куда:</b> {esc(label[:160]) if label else '<code>' + esc(target[:120]) + '</code>'}")
        timeout_min = max(1, int(self._bridge_confirm_timeout() // 60))
        footer = f"<i>Без ответа - отказ через {timeout_min} мин.</i>"
        if action_name == "telegram_eval":
            write = str(action.get("_eval_write") or "").strip()
            if write:
                done = int(action.get("_eval_free_done") or 0)
                before = (f"Без вопроса уже разрешено простых действий: {done}." if done
                          else "Читать он уже начал без вопросов, это первая запись.")
                lines += [
                    f"<b>Хочет изменить:</b> {esc(write[:500])}",
                    "",
                    "🛡 <b>Код идёт в песочнице</b>: отдельный процесс без сессии, ключей и файлов бота, без сети и shell. "
                    "Вход в аккаунт, платежи (звёзды, подарки, TON), критичные действия и отложенные команды закрыты.",
                    f"⚠️ <b>{before}</b> Если разрешишь, до конца этого "
                    "запуска код сможет менять Telegram от твоего аккаунта без новых вопросов. Посмотри код и реши.",
                ]
                if action.get("_eval_yolo"):
                    lines.append("⚡️ <i>С YOLO без карточки идут только сообщение, правка, реакция и «прочитано», "
                                 "не больше 5 за запуск («печатает» не считается).</i>")
            else:
                lines += [
                    "",
                    "🛡 <b>Код выполнится в песочнице</b>: отдельный процесс без сессии, ключей и файлов бота, "
                    "без сети и shell. Вход в аккаунт, коды входа, платежи (звёзды, подарки, TON) и отложенные команды закрыты.",
                    "⚠️ <b>Но он действует от твоего аккаунта</b>: может писать, читать, удалять сообщения и менять "
                    "чаты. Посмотри код и разреши, если он делает то, о чём ты просил.",
                ]
            code = str(public.get("code") or "")
            if len(code) > 1800:
                review = io.BytesIO(code.encode("utf-8"))
                review.name = "eval_review.py"
                await self.client.send_file("me", review, caption="Eval: код ждёт подтверждения")
                lines += ["", self.strings["bridge_confirm_eval_file"]]
            else:
                lines += ["", f'<pre><code class="language-python">{esc(code)}</code></pre>']
            return "\n".join(lines + ["", footer])
        critical = str(action.get("_critical_reason") or "").strip()
        if critical:
            lines += ["", f"🚨 <b>Критичное действие:</b> {esc(critical)}", "Спрашиваю всегда, даже с YOLO."]
        files = self._bridge_local_file_values(action)
        if files:
            shown = ", ".join(esc(f[-80:]) for f in files[:3])
            lines += [
                "",
                f"⚠️ <b>Файл с сервера:</b> <code>{shown}</code>",
                "Проверь, что это за файл и кому он уйдёт.",
            ]
        text_val = str(public.get("text") or public.get("caption") or public.get("message") or "").strip()
        skill_keys = ("content", "instructions", "instruction", "body")
        if action_name == "telegram_skill_create":
            text_val = str(next((public[k] for k in skill_keys if public.get(k)), "") or text_val).strip()
        if text_val:
            limit = 2500 if action_name == "telegram_skill_create" else 700
            preview = text_val if len(text_val) <= limit else text_val[:limit] + "…"
            lines += ["", f"<b>Текст:</b>\n<blockquote expandable>{esc(preview)}</blockquote>"]
        skip = {"target", "user", "query", "text", "caption", "message", "action", "path", "file", "files"}
        if action_name == "telegram_skill_create":
            skip.update(skill_keys)
        rest = []
        for key, value in public.items():
            if key in skip:
                continue
            val = self._bridge_preview_value(value)
            val = val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, default=str)
            rest.append(f"{esc(str(key))}: {esc(val[:200])}")
        if rest:
            lines += ["", "<b>Подробности:</b>", "<blockquote expandable>" + "\n".join(rest[:15]) + "</blockquote>"]
        return "\n".join(lines + ["", footer])

    async def _confirm_agent_tool_action(self, status_entity, action_name: str, action: dict) -> bool:
        request = _BRIDGE_REQUEST.get()
        where = (getattr(request, "origin_chat_id", 0) or 0) or status_entity
        if where is None:
            return False
        token = uuid.uuid4().hex[:16]
        future = asyncio.get_running_loop().create_future()
        self._agent_tool_confirmation_waiters[token] = future
        embedded_tokens = self.__dict__.setdefault("_agent_tool_confirm_embedded", set())
        timeout = self._bridge_confirm_timeout()
        peer_alive = _IPC_PEER_ALIVE.get()
        session = (getattr(self, "_request_sessions", None) or {}).get(where) if peer_alive else None
        form = None
        bot_msg = None
        ping_msg = None
        ping_task = None
        remind_at = None
        ping_text = ""
        live_state = None
        reply_to = ((getattr(request, "origin_message_id", 0) or 0)
                    or (getattr(request, "source_message_id", 0) or 0)) or None
        bot_id = getattr(getattr(self, "inline", None), "bot_id", None)
        owner_id = getattr(self, "tg_id", None)
        bot = getattr(getattr(self, "inline", None), "bot", None)
        is_bot_pm = bool(
            isinstance(bot_id, int) and bot_id > 0
            and where == bot_id
            and isinstance(owner_id, int) and owner_id > 0
            and bot is not None
        )

        async def open_standalone_card(text, markup):
            nonlocal bot_msg, form
            if is_bot_pm:
                if self._rich_enabled() and hasattr(bot, "send_rich_message") and hasattr(self, "_rich_confirm_block"):
                    rich_md = self._rich_confirm_block({"html": text, "rows": markup})
                    if rich_md:
                        try:
                            from herokutl.tl import types as tl_types

                            sent = await self._rich_send_keeping_emoji(
                                lambda body: bot.send_rich_message(
                                    owner_id,
                                    rich_message=tl_types.InputRichMessageMarkdown(markdown=body),
                                ),
                                rich_md,
                            )
                            if sent is not None:
                                bot_msg = sent
                                return True
                        except Exception:
                            logger.debug("bridge: direct bot PM Rich confirm card failed, falling back to HTML", exc_info=True)
                if hasattr(bot, "send_message") and hasattr(getattr(self, "inline", None), "generate_markup"):
                    try:
                        tg_markup = self.inline.generate_markup(markup)
                        try:
                            bot_msg = await bot.send_message(owner_id, text, reply_markup=tg_markup)
                        except Exception as send_exc:
                            if "EMOJI_INVALID" in str(send_exc).upper() and hasattr(self, "_rich_without_premium_emoji"):
                                bot_msg = await bot.send_message(owner_id, self._rich_without_premium_emoji(text), reply_markup=tg_markup)
                            else:
                                raise
                        if bot_msg is not None:
                            return True
                    except Exception:
                        logger.debug("bridge: direct bot PM HTML confirm card failed, falling back to inline.form", exc_info=True)
                        bot_msg = None
            try:
                form = await self.inline.form(text, message=where, reply_markup=markup, ttl=int(timeout) + 60,
                                              force_me=True, reply_to=reply_to)
            except Exception:
                if reply_to is None:
                    raise
                form = None
            if not form and reply_to is not None:
                form = await self.inline.form(text, message=where, reply_markup=markup, ttl=int(timeout) + 60,
                                              force_me=True, reply_to=None)
            return bool(form)

        try:
            text = self._apply_ui_theme_text(await self._bridge_confirm_text(action_name, action), promote_leading=True)
            markup = self._theme_buttons([[
                {"text": self.strings["bridge_confirm_run"], "data": f"gemini:confirm:{token}:1", "style": "success"},
                {"text": self.strings["bridge_confirm_cancel"], "data": f"gemini:confirm:{token}:0", "style": "danger"},
            ]])
            candidate_live = self._rich_live_state_for(where) if self._rich_enabled() else None
            if (
                candidate_live is not None
                and not candidate_live.get("bot_pm_draft")
                and not candidate_live.get("confirm")
            ):
                live_state = candidate_live
                live_state["confirm"] = {"token": token, "html": text, "rows": markup}
                embedded_tokens.add(token)
                with contextlib.suppress(Exception):
                    await live_state["_runner"](force=True)
                if live_state.get("rich_failed") or live_state.get("stopped"):
                    if (live_state.get("confirm") or {}).get("token") == token:
                        live_state.pop("confirm", None)
                    embedded_tokens.discard(token)
                    live_state = None
                elif (
                    where != bot_id
                    and isinstance(owner_id, int) and owner_id > 0
                    and bot is not None and hasattr(bot, "send_message")
                ):
                    meta = (self._bridge_action_specs().get(action_name) or {}) if hasattr(self, "_bridge_action_specs") else {}
                    action_label = str(meta.get("name") or action_name)
                    ping_text = (
                        f"🛡️ <b>Модель ждёт разрешения</b> (<code>{utils.escape_html(action_label)}</code>) "
                        "- открой окно ответа модели."
                    )
                    remind_at = time.monotonic() + max(0.0, float(self._bridge_confirm_reminder_delay()))
            if live_state is None:
                if not await open_standalone_card(text, markup):
                    return False
            deadline = time.monotonic() + timeout
            with gnx_eval_worker.owner_wait():
                while True:
                    now = time.monotonic()
                    left = deadline - now
                    if left <= 0:
                        return False
                    if live_state is not None and form is None and bot_msg is None and live_state.get("rich_failed") and not live_state.get("stopped"):
                        if (live_state.get("confirm") or {}).get("token") == token:
                            live_state.pop("confirm", None)
                        embedded_tokens.discard(token)
                        live_state = None
                        remind_at = None
                        if not await open_standalone_card(text, markup):
                            return False
                    if remind_at is not None and ping_msg is None and ping_task is None and live_state is not None and not future.done():
                        if now >= remind_at:
                            remind_at = None

                            async def _send_reminder():
                                nonlocal ping_msg
                                with contextlib.suppress(Exception):
                                    ping_msg = await bot.send_message(
                                        owner_id,
                                        self._apply_ui_theme_text(ping_text, promote_leading=True),
                                    )

                            ping_task = asyncio.create_task(_send_reminder())
                    wait_s = min(2.0, left)
                    if remind_at is not None and ping_msg is None and ping_task is None and live_state is not None:
                        wait_s = min(wait_s, max(0.02, remind_at - time.monotonic()))
                    done, _ = await asyncio.wait({future}, timeout=wait_s)
                    if done:
                        if time.monotonic() >= deadline:
                            return False
                        return bool(future.result())
                    if peer_alive is not None and not peer_alive():
                        return False
                    task = (session or {}).get("task")
                    if task is not None and task.done():
                        return False
        except asyncio.TimeoutError:
            return False
        except Exception:
            logger.warning("bridge: confirmation form failed", exc_info=True)
            return False
        finally:
            self._agent_tool_confirmation_waiters.pop(token, None)
            embedded_tokens.discard(token)
            if live_state is not None:
                if (live_state.get("confirm") or {}).get("token") == token:
                    live_state.pop("confirm", None)
                runner = live_state.get("_runner")
                if callable(runner) and not live_state.get("stopped"):
                    with contextlib.suppress(Exception):
                        _spawn(runner(force=True))
            if ping_task is not None:
                if not ping_task.done():
                    ping_task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await ping_task
            for m in (ping_msg, bot_msg):
                if m is not None and bot is not None and hasattr(bot, "delete_message"):
                    msg_id = getattr(m, "message_id", None) or getattr(m, "id", None)
                    if msg_id:
                        with contextlib.suppress(Exception):
                            await bot.delete_message(owner_id, msg_id)
            if form:
                with contextlib.suppress(Exception):
                    await form.delete()

    def _bridge_ask_timeout(self) -> float:
        return float(max(60, min(900, int(self.config.get("bridge_ask_timeout") or 360))))

    @staticmethod
    def _ask_user_options(raw) -> list:
        if isinstance(raw, str):
            raw = [part for part in re.split(r"[|\n]", raw)]
        if not isinstance(raw, (list, tuple)):
            return []
        out = []
        for item in raw:
            label = str(item.get("text") or item.get("label") or "") if isinstance(item, dict) else str(item or "")
            label = " ".join(label.split())[:60]
            if label and label not in out:
                out.append(label)
        return out[:8]

    async def _tg_act_ask_user(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", None) or {}
        question = str(action.get("question") or action.get("text") or action.get("query") or action.get("body") or "").strip()
        if not question:
            raise BridgeActionError("INVALID_ARGUMENT", "question is required")
        options = self._ask_user_options(action.get("options") or action.get("choices") or action.get("buttons"))
        allow_text = action.get("allow_text")
        allow_text = (not options) if allow_text is None else bool(allow_text)
        if not options:
            allow_text = True
        multiple = bool(action.get("multiple") or action.get("multi_select") or action.get("multiselect")) and len(options) > 1
        request = _BRIDGE_REQUEST.get()
        where = (getattr(request, "origin_chat_id", 0) or 0) or getattr(ctx, "current_chat_id", None)
        status, answer = await self._ask_owner(where, question[:1500], options, allow_text, multiple=multiple)
        minutes = int(self._bridge_ask_timeout() // 60)
        notes = {
            "answered": None,
            "timeout": f"The owner did not answer within {minutes} min. Continue with your best judgement, "
                       "or finish and put the open question into your final answer.",
            "skipped": "The owner chose not to answer. Continue with your best judgement.",
            "agent_gone": "The question was withdrawn.",
            "unavailable": "Could not show the question to the owner. Continue with your best judgement.",
        }
        if status == "answered":
            text = f"Owner answered: {answer}"
            if "<tg-emoji" in str(answer or ""):
                text += (
                    "\n(The answer is Telegram HTML: <tg-emoji emoji-id=\"…\">X</tg-emoji> is the owner's premium emoji - "
                    "you may reuse it as is in your reply.)"
                )
            images = list(getattr(answer, "images", None) or [])
            emoji_imgs = [img for img in images if img.get("emoji_id")]
            if emoji_imgs and len(emoji_imgs) == len(images):
                text += "\n(Attached as images, in order: " + ", ".join(
                    f"{img.get('alt') or '?'} = emoji-id {img.get('emoji_id')}" for img in images
                ) + " - look at what they show.)"
            elif images:
                text += f"\n({len(images)} image(s) attached: the owner's photos / video frames / premium emoji - look at them.)"
            note = str(getattr(answer, "note", "") or "")
            if note:
                text += "\nAttachments:\n" + note
        else:
            text = notes.get(status) or "No answer."
        data = {"status": status, "answer": str(answer) if status == "answered" and answer is not None else None, "question": question}
        if status == "answered" and getattr(answer, "images", None):
            data["images"] = [
                {"mime_type": str(img.get("mime_type") or "image/png"),
                 "data": _PictureB64(base64.b64encode(img.get("data") or img["png"]).decode("ascii")),
                 "alt": img.get("alt") or "", "emoji_id": str(img.get("emoji_id") or "")}
                for img in answer.images if img.get("data") or img.get("png")
            ]
        if status == "answered" and getattr(answer, "note", ""):
            data["attachments"] = answer.note
        if status == "answered" and getattr(answer, "files", None):
            data["files"] = [f.get("path") for f in answer.files if f.get("path")]
        return BridgeResult(
            utils.escape_html(text),
            data=data,
            ok=True,
            effect="read",
        )

    async def _ask_owner(self, chat_id, question: str, options: list, allow_text: bool, multiple: bool = False) -> tuple:
        if chat_id is None:
            return "unavailable", None
        token = uuid.uuid4().hex[:16]
        future = asyncio.get_running_loop().create_future()
        waiter = {
            "future": future, "options": list(options), "multiple": bool(multiple), "selected": set(),
            "chat_id": chat_id, "created": time.monotonic(),
        }
        request = _BRIDGE_REQUEST.get()
        timeout = self._bridge_ask_timeout()
        peer_alive = _IPC_PEER_ALIVE.get()
        session = (getattr(self, "_request_sessions", None) or {}).get(chat_id) if peer_alive else None
        waiter["allow_text"] = bool(allow_text)
        rows = self._ask_user_rows(token, waiter)
        live_state = self._rich_live_state_for(chat_id) if self._rich_enabled() else None
        if live_state is not None and live_state.get("ask"):
            live_state = None
        minutes = max(1, int(round(timeout / 60)))
        head = (
            "❓ <b>Модель спрашивает</b>\n"
            f"<blockquote>{utils.escape_html(question)}</blockquote>\n"
            f"<i>Жду ответа до {minutes} мин."
            + (" Можно выбрать несколько, затем «✅ Готово»." if multiple else "")
            + (
                f" Свой вариант - кнопкой «✏️ Свой ответ» или командой <code>{utils.escape_html(self._safe_cmd_prefix())}gans текст</code> "
                "(с премиум-эмодзи)."
                if allow_text else ""
            ) + "</i>"
        )
        form = None
        status, answer = "timeout", None

        async def open_form():
            return await self.inline.form(
                self._apply_ui_theme_text(head, promote_leading=True),
                message=chat_id,
                reply_markup=self._theme_buttons(self._ask_user_rows(token, waiter)),
                ttl=int(timeout) + 60,
                force_me=True,
                reply_to=(request.source_message_id or None) if request else None,
            )

        self._ask_user_waiters[token] = waiter
        try:
            if live_state is not None:
                live_state["ask"] = {
                    "token": token, "question": question, "rows": self._theme_buttons(rows),
                    "multiple": bool(multiple), "allow_text": bool(allow_text), "minutes": minutes,
                }
                waiter["live_state"] = live_state
                with contextlib.suppress(Exception):
                    await live_state["_runner"](force=True)
                self._rich_register_unit_buttons(
                    live_state.get("status_msg") or live_state.get("_call"), live_state["ask"]["rows"]
                )
                if live_state.get("rich_failed") or live_state.get("stopped"):
                    if (live_state.get("ask") or {}).get("token") == token:
                        live_state.pop("ask", None)
                    waiter.pop("live_state", None)
                    live_state = None
            if live_state is None:
                form = await open_form()
                if not form:
                    return "unavailable", None
                logger.info("bridge: ask_user shown in a message of its own")
            else:
                logger.info("bridge: ask_user shown in the live message")
            deadline = time.monotonic() + timeout
            with gnx_eval_worker.owner_wait():
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        status = "timeout"
                        break
                    if live_state is not None and form is None and live_state.get("rich_failed") and not live_state.get("stopped"):
                        if (live_state.get("ask") or {}).get("token") == token:
                            live_state.pop("ask", None)
                        waiter.pop("live_state", None)
                        live_state = None
                        form = await open_form()
                        if not form:
                            return "unavailable", None
                        logger.info("bridge: ask_user moved to a message of its own (the live message refused it)")
                    done, _ = await asyncio.wait({future}, timeout=min(2.0, left))
                    if done:
                        status, answer = future.result()
                        break
                    if peer_alive is not None and not peer_alive():
                        status = "agent_gone"
                        break
                    task = (session or {}).get("task")
                    if task is not None and task.done():
                        status = "agent_gone"
                        break
            return status, answer
        except asyncio.CancelledError:
            status = "agent_gone"
            raise
        except Exception:
            logger.warning("bridge: ask_user form failed", exc_info=True)
            status = "unavailable"
            return status, None
        finally:
            self._ask_user_waiters.pop(token, None)
            ls = waiter.pop("live_state", None)
            if ls is not None:
                if (ls.get("ask") or {}).get("token") == token:
                    ls.pop("ask", None)
                runner = ls.get("_runner")
                if callable(runner) and not ls.get("stopped"):
                    with contextlib.suppress(Exception):
                        _spawn(runner(force=True))
            if form:
                shown = waiter.get("answer_html") or utils.escape_html(str(answer or ""))
                closing = {
                    "answered": f"✅ <b>Ответ:</b> {shown}",
                    "timeout": "⌛ <i>Время вышло - модель продолжает сама.</i>",
                    "skipped": "✖️ <i>Пропущено - модель продолжает сама.</i>",
                    "agent_gone": "💤 <i>Агент завершился - вопрос снят.</i>",
                    "unavailable": "⚠️ <i>Вопрос снят.</i>",
                }.get(status, "")
                final = (
                    "❓ <b>Модель спрашивала</b>\n"
                    f"<blockquote expandable>{utils.escape_html(question)}</blockquote>\n{closing}"
                )
                with contextlib.suppress(Exception):
                    await form.edit(self._apply_ui_theme_text(final, promote_leading=True), reply_markup=None)

    def _ask_user_rows(self, token: str, waiter: dict) -> list:
        multiple = waiter.get("multiple")
        selected = waiter.get("selected") or set()
        rows, row = [], []
        for idx, label in enumerate(waiter.get("options") or []):
            text = (("☑️ " if idx in selected else "▫️ ") + label) if multiple else label
            btn = {"text": text, "callback": self._ask_user_choice_cb, "args": (token, idx)}
            if len(label) > 24:
                rows.append([btn])
                continue
            row.append(btn)
            if len(row) == 2:
                rows.append(row)
                row = []
        if row:
            rows.append(row)
        tail = []
        if multiple:
            tail.append({"text": f"✅ Готово ({len(selected)})", "callback": self._ask_user_choice_cb, "args": (token, -2)})
        if waiter.get("allow_text"):
            tail.append({"text": "✏️ Свой ответ", "input": "Ответ для модели", "handler": self._ask_user_input_cb, "args": (token,)})
        tail.append({"text": "✖️ Пропустить", "callback": self._ask_user_choice_cb, "args": (token, -1)})
        rows.append(tail)
        return rows

    def _rich_live_state_for(self, chat_id):
        with contextlib.suppress(Exception):
            sess = (getattr(self, "_request_sessions", None) or {}).get(self._match_session_key(chat_id)) or {}
            for st in reversed(sess.get("live_states") or []):
                if (
                    isinstance(st, dict) and callable(st.get("_runner"))
                    and not st.get("stopped") and not st.get("rich_failed")
                ):
                    return st
        return None

    def _ask_user_resolve(self, token: str, status: str, answer) -> bool:
        entry = self._ask_user_waiters.get(str(token))
        future = (entry or {}).get("future")
        if future is None or future.done():
            return False
        future.set_result((status, answer))
        return True

    async def _ask_user_choice_cb(self, call: InlineCall, token: str, idx: int):
        if not self._bridge_is_owner(self._bridge_call_sender_id(call)):
            return
        entry = self._ask_user_waiters.get(str(token)) or {}
        options = entry.get("options") or []
        idx = int(idx)
        if idx == -1:
            ok = self._ask_user_resolve(token, "skipped", None)
        elif idx == -2:
            chosen = [options[i] for i in sorted(entry.get("selected") or ()) if i < len(options)]
            if not chosen:
                with contextlib.suppress(Exception):
                    await call.answer("Сначала выберите вариант")
                return
            ok = self._ask_user_resolve(token, "answered", "; ".join(chosen))
        elif 0 <= idx < len(options) and entry.get("multiple"):
            selected = entry.setdefault("selected", set())
            selected.symmetric_difference_update({idx})
            with contextlib.suppress(Exception):
                await call.answer()
            ls = entry.get("live_state")
            if ls is not None and isinstance(ls.get("ask"), dict):
                ls["ask"]["rows"] = self._theme_buttons(self._ask_user_rows(token, entry))
                self._rich_register_unit_buttons(ls.get("status_msg") or ls.get("_call"), ls["ask"]["rows"])
                with contextlib.suppress(Exception):
                    await ls["_runner"](force=True)
                return
            with contextlib.suppress(Exception):
                await call.edit(reply_markup=self._theme_buttons(self._ask_user_rows(token, entry)))
            return
        elif 0 <= idx < len(options):
            ok = self._ask_user_resolve(token, "answered", options[idx])
        else:
            ok = False
        with contextlib.suppress(Exception):
            await call.answer("Принято" if ok else "Вопрос уже неактуален")

    def _safe_cmd_prefix(self) -> str:
        try:
            return str(self.get_prefix() or ".")
        except Exception:
            return "."

    def _ask_user_waiter_for(self, chat_id):
        def key(value):
            try:
                return self._bridge_chat_key(value)
            except Exception:
                return value
        open_ = [
            (tok, w) for tok, w in list(self._ask_user_waiters.items())
            if w.get("future") is not None and not w["future"].done()
        ]
        here = [(tok, w) for tok, w in open_ if chat_id is not None and key(w.get("chat_id")) == key(chat_id)]
        pool = here or (open_ if len(open_) == 1 else [])
        if not pool:
            return None, None
        return max(pool, key=lambda item: item[1].get("created", 0))

    async def _ask_user_input_cb(self, call: InlineCall, query: str, token: str):
        text = str(query or "").strip()
        if text:
            self._ask_user_resolve(token, "answered", text[:2000])
