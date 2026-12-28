"""Автоответы .gauto, автомодерация и watcher."""

import re
import random
import asyncio
import contextlib
from heroku import loader, utils
from herokutl.tl.types import Message
from herokutl.utils import get_display_name
from ..base import (
    DB_GEMINI_AUTOMOD_CHATS_KEY,
    DB_GEMINI_AUTOMOD_RULES_KEY,
    DB_IMPERSONATION_KEY,
    _parse_switch,
    _spawn,
    logger,
)


class CommandsAutoMixin:
    @staticmethod
    def _chance_percent(value) -> int:
        try:
            return int(round(float(value) * 100))
        except (TypeError, ValueError, OverflowError):
            return 0

    def _gauto_help_text(self) -> str:
        return "\n\n".join(
            [
                "<b>\U0001f916 gauto</b> <i>Автоответы, вероятность и automod в одном месте.</i>",
                self._help_block(
                    "1. Основное",
                    "<code>.gcfg auto on</code> - включить автоответ в текущем чате.",
                    "<code>.gcfg auto off</code> - выключить автоответ в текущем чате.",
                    "<code>.gcfg auto @chat on</code> - включить для другого чата.",
                    "<code>.gcfg auto chats</code> - показать активные чаты gauto.",
                ),
                self._help_block(
                    "2. Вероятность ответов",
                    "<code>.gcfg auto chance</code> - показать глобальный шанс и chat overrides.",
                    "<code>.gcfg auto chance 30</code> - поставить 30% для текущего чата.",
                    "<code>.ggen auto chance 50 @chat</code> - поставить 50% для другого чата.",
                    "<code>.ggen auto chance reset</code> - убрать override у текущего чата.",
                ),
                self._help_block(
                    "3. Automod",
                    "<code>.ggen auto mod status</code> - статус автомода.",
                    "<code>.ggen auto mod on</code> / <code>off</code> - включить или выключить.",
                    "<code>.ggen auto mod rules ...</code> - задать правила.",
                    "<code>.ggen auto mod clear</code> - сбросить правила.",
                ),
            ]
        )

    async def _gauto_chats_command(self, message: Message):
        if not self.impersonation_chats:
            await self._ui_answer(message, self.strings["no_auto_mode_chats"])
            return
        out = [self.strings["auto_mode_chats_title"].format(len(self.impersonation_chats))]
        for chat_id in self.impersonation_chats:
            try:
                entity = await self.client.get_entity(chat_id)
                name = utils.escape_html(get_display_name(entity))
                out.append(self.strings["memory_chat_line"].format(name, chat_id))
            except Exception:
                out.append(self.strings["memory_chat_line"].format("Неизвестный чат", chat_id))
        await self._ui_answer(message, "\n".join(out))

    async def _gauto_chance_command(self, message: Message, args_raw: str = ""):
        args_raw = str(args_raw or "").strip()
        if not args_raw:
            chance_cfg = str(self.config.get("chat_reply_chances") or "").strip()
            if not chance_cfg:
                global_pct = self._chance_percent(self.config.get("impersonation_reply_chance") or 0.2)
                return await self._ui_answer(
                    message,
                    f"\U0001f3b2 <b>gauto chance</b>\n"
                    f"\u2022 Глобальный шанс: <code>{global_pct}%</code>\n"
                    f"\u2022 Чат-оверрайды: <i>не настроены</i>\n\n"
                    f"<b>Использование:</b> <code>.ggen auto chance 30</code>\n"
                    f"<code>.ggen auto chance 50 @username</code>\n"
                    f"<code>.ggen auto chance reset</code>"
                )
            lines = ["\U0001f3b2 <b>gauto chance - per-chat вероятности:</b>"]
            for line in chance_cfg.splitlines():
                line = line.strip()
                if ":" in line:
                    cid, val = line.split(":", 1)
                    try:
                        pct = float(val.strip())
                        pct = int(round(pct * 100)) if pct <= 1.0 else int(pct)
                        lines.append(f"  \u2022 <code>{cid.strip()}</code> \u2192 <code>{pct}%</code>")
                    except Exception:
                        lines.append(f"  \u2022 <code>{line}</code>")
            return await self._ui_answer(message, "\n".join(lines))

        args = args_raw.split()
        chat_id = utils.get_chat_id(message)
        target_label = str(chat_id)

        if args[0].lower() in ("reset", "clear", "off", "выкл", "сброс", "-"):
            chance_cfg = str(self.config.get("chat_reply_chances") or "").strip()
            new_lines = []
            for line in chance_cfg.splitlines():
                if ":" in line and line.split(":")[0].strip() in (str(chat_id), str(abs(chat_id))):
                    continue
                if line.strip():
                    new_lines.append(line.strip())
            self.config["chat_reply_chances"] = "\n".join(new_lines)
            return await self._ui_answer(
                message,
                f"\U0001f3b2 Вероятность gauto для чата <code>{chat_id}</code> сброшена на глобальную."
            )

        try:
            pct_val = float(args[0])
            if len(args) >= 2:
                try:
                    target = await self.client.get_entity(args[1])
                    chat_id = target.id
                    target_label = utils.escape_html(getattr(target, "username", None) or str(chat_id))
                except Exception as e:
                    return await self._ui_answer(message, f"\U0001f6ab <b>Чат не найден:</b> <code>{args[1]}</code>\n<i>{e}</i>")
        except ValueError:
            if len(args) < 2:
                return await self._ui_answer(message, "\u26a0\ufe0f <b>Использование:</b> <code>.ggen auto chance [0-100] [chat]</code> или <code>.ggen auto chance reset</code>")
            try:
                target = await self.client.get_entity(args[0])
                chat_id = target.id
                target_label = utils.escape_html(getattr(target, "username", None) or str(chat_id))
                pct_val = float(args[1])
            except Exception as e:
                return await self._ui_answer(message, f"\U0001f6ab <b>Ошибка:</b> <code>{e}</code>")

        if not (0.0 <= pct_val <= 100.0):
            return await self._ui_answer(message, "\u26a0\ufe0f Значение должно быть от 0 до 100.")

        chance_float = round(pct_val / 100.0, 4) if pct_val > 1.0 else round(pct_val, 4)
        pct_display = int(round(chance_float * 100))
        chance_cfg = str(self.config.get("chat_reply_chances") or "").strip()
        new_lines = []
        updated = False
        for line in chance_cfg.splitlines():
            if ":" in line and line.split(":")[0].strip() in (str(chat_id), str(abs(chat_id))):
                new_lines.append(f"{chat_id}:{chance_float}")
                updated = True
            elif line.strip():
                new_lines.append(line.strip())
        if not updated:
            new_lines.append(f"{chat_id}:{chance_float}")
        self.config["chat_reply_chances"] = "\n".join(new_lines)
        await self._ui_answer(
            message,
            f"\U0001f3b2 <b>gauto chance:</b> чат <code>{target_label}</code> \u2192 <code>{pct_display}%</code>\n"
            f"<i>Изменение применяется немедленно для gauto.</i>"
        )

    async def _gautomod_command(self, message: Message, args_raw: str = ""):
        if getattr(message, "is_private", True):
            return await self._ui_answer(message, "\u26a0\ufe0f <b>gauto mod</b> работает только в группах/каналах.")
        chat_id = utils.get_chat_id(message)
        args = str(args_raw or "").strip()
        if not args or args == "status":
            enabled = chat_id in self.automod_chats
            rules = utils.escape_html(self.automod_rules.get(str(chat_id), "- не заданы -"))
            action = self.config.get("automod_action", "delete")
            return await self._ui_answer(
                message,
                f"\U0001f6e1\ufe0f <b>gauto mod</b>: {'✅ включён' if enabled else '❌ выключен'}\n"
                f"<b>Действие:</b> <code>{action}</code>\n"
                f"<b>Правила:</b> {rules}\n\n"
                f"<code>.ggen auto mod on</code>\n"
                f"<code>.ggen auto mod off</code>\n"
                f"<code>.ggen auto mod rules Текст...</code>\n"
                f"<code>.ggen auto mod clear</code>"
            )
        parts = args.split(maxsplit=1)
        action = parts[0].lower()
        payload = parts[1].strip() if len(parts) > 1 else ""
        if _parse_switch(action) is True:
            self.automod_chats.add(chat_id)
            self.db.set(self.strings["name"], DB_GEMINI_AUTOMOD_CHATS_KEY, list(self.automod_chats))
            note = ""
            if not (self._get_sorted_keys() if hasattr(self, "_get_sorted_keys") else list(self.api_keys)):
                note = "\n⚠️ Модерация работает через Gemini API: добавьте Google-ключ (<code>api_key</code>), иначе проверки не будет."
            return await self._ui_answer(message, "\U0001f6e1\ufe0f <b>gauto mod включён</b> для этого чата." + note)
        if _parse_switch(action) is False:
            self.automod_chats.discard(chat_id)
            self.db.set(self.strings["name"], DB_GEMINI_AUTOMOD_CHATS_KEY, list(self.automod_chats))
            return await self._ui_answer(message, "\U0001f6e1\ufe0f <b>gauto mod выключен</b> для этого чата.")
        if action == "rules":
            if not payload:
                return await self._ui_answer(message, "\u26a0\ufe0f Укажи правила после <code>.ggen auto mod rules</code>")
            self.automod_rules[str(chat_id)] = payload[:4000]
            self.db.set(self.strings["name"], DB_GEMINI_AUTOMOD_RULES_KEY, self.automod_rules)
            return await self._ui_answer(message, "\U0001f4cb <b>Правила gauto mod обновлены.</b>")
        if action in {"clear", "сброс"}:
            self.automod_rules.pop(str(chat_id), None)
            self.db.set(self.strings["name"], DB_GEMINI_AUTOMOD_RULES_KEY, self.automod_rules)
            return await self._ui_answer(message, "\U0001f5d1\ufe0f <b>Правила gauto mod сброшены.</b>")
        await self._ui_answer(message, "\u26a0\ufe0f Неизвестное действие: on / off / rules / clear / status")

    async def gauto(self, message: Message, raw_args: str = None):
        args_raw = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        if not args_raw or args_raw.lower() in {"help", "--help", "-help", "status"}:
            return await self._ui_answer(message, self._gauto_help_text())
        parts = args_raw.split(maxsplit=1)
        sub = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""
        if sub in {"chats", "list"}:
            return await self._gauto_chats_command(message)
        if sub in {"chance", "prob", "probability"}:
            return await self._gauto_chance_command(message, rest)
        if sub in {"mod", "automod"}:
            return await self._gautomod_command(message, rest)
        args = args_raw.split()
        if not args:
            await self._ui_answer(message, self.strings["auto_mode_usage"])
            return
        chat_id = utils.get_chat_id(message)
        state_arg = args[0].lower()
        target_chat_id = None
        action = None
        words = {True: "on", False: "off"}
        if len(args) == 1:
            if _parse_switch(state_arg) is not None:
                target_chat_id = chat_id
                action = words[_parse_switch(state_arg)]
        elif len(args) == 2:
            try:
                entity = await self.client.get_entity(args[0])
                target_chat_id = entity.id
                action = words.get(_parse_switch(args[1]))
            except Exception:
                await self._ui_answer(message, self.strings["gauto_chat_not_found"].format(utils.escape_html(args[0])))
                return
        if action == "on":
            self.impersonation_chats.add(abs(target_chat_id))
            self.db.set(self.strings["name"], DB_IMPERSONATION_KEY, list(self.impersonation_chats))
            logger.info("Gauto enabled for chat %s", target_chat_id)
            main_prov = self._normalize_provider_name()
            gauto_note = ""
            if main_prov in self.CLI_PROVIDERS or main_prov == "orchestrator":
                fb = self._gauto_api_provider()
                gauto_note = (
                    f"\nℹ️ Подписки не отвечают посторонним - автоответ пойдёт через <b>{utils.escape_html(self._provider_label(fb))}</b> (API-ключ)."
                    if fb else
                    "\n⚠️ Основной провайдер - подписка, а API-ключей нет: автоответ молчит. Добавьте API-ключ (Gemini/OpenAI/…)."
                )
            if target_chat_id == chat_id:
                await self._ui_answer(message, self.strings["auto_mode_on"].format(self._chance_percent(self.config["impersonation_reply_chance"])) + gauto_note)
            else:
                await self._ui_answer(message, self.strings["gauto_state_updated"].format(f"<code>{target_chat_id}</code>", self.strings["gauto_enabled"]))
        elif action == "off":
            self.impersonation_chats.discard(abs(target_chat_id))
            self.db.set(self.strings["name"], DB_IMPERSONATION_KEY, list(self.impersonation_chats))
            logger.info("Gauto disabled for chat %s", target_chat_id)
            if target_chat_id == chat_id:
                await self._ui_answer(message, self.strings["auto_mode_off"])
            else:
                await self._ui_answer(message, self.strings["gauto_state_updated"].format(f"<code>{target_chat_id}</code>", self.strings["gauto_disabled"]))
        else:
            await self._ui_answer(message, self.strings["auto_mode_usage"])



    async def _gautomod_check(self, message: Message):
        chat_id = utils.get_chat_id(message)
        rules = self.automod_rules.get(str(chat_id), "")
        text = (message.text or "").strip()
        if not text or len(text) < 3:
            return
        system = (
            "You are a Telegram group moderator AI. Given the moderation rules and a message, "
            "respond with ONLY one word: ALLOW if the message is acceptable, or DELETE if it "
            "violates the rules. Rules: " + (rules or "No spam, no offensive content, no NSFW.")
        )
        try:
            if not (self._get_sorted_keys() if hasattr(self, "_get_sorted_keys") else list(self.api_keys)):
                return
            verdict = await self._google_generate_text_ephemeral(
                model_name="gemini-2.5-flash-lite",
                prompt=f"Rules: {rules or 'No spam, no offensive content, no NSFW.'}\nMessage: {text[:500]}",
                system_instruction=system,
                temperature=0.0,
            )
            if not verdict or re.sub(r"[^A-Z]", "", verdict.strip().upper()) != "DELETE":
                return
            action = str(self.config.get("automod_action", "delete"))
            if action in {"delete", "both"}:
                with contextlib.suppress(Exception):
                    await message.delete()
            if action in {"warn", "both"}:
                with contextlib.suppress(Exception):
                    sender = await message.get_sender()
                    name = utils.escape_html(
                        getattr(sender, "first_name", None) or str(getattr(sender, "id", "?"))
                    )
                    warn = await self.client.send_message(
                        chat_id,
                        f"⚠️ Сообщение {name} удалено автомодератором Gemini."
                    )
                    await asyncio.sleep(8)
                    with contextlib.suppress(Exception):
                        await warn.delete()
        except Exception:
            pass

    @loader.watcher(only_incoming=True, ignore_edited=True)
    async def watcher(self, message: Message):
        if not isinstance(message, Message) or not hasattr(message, 'chat_id'):
            return
        chat_id = utils.get_chat_id(message)
        if not message.out and chat_id in self.automod_chats:
            _spawn(self._gautomod_check(message))
        _chat_id_variants = {chat_id, abs(chat_id)}
        if not _chat_id_variants.intersection(self.impersonation_chats):
            return
        if message.is_private and not self.config["gauto_in_pm"]:
            return
        if message.out or getattr(message, "sender_id", None) == self.me.id:
            return
        if message.text and message.text.startswith(self.get_prefix()):
            return
        sender = await message.get_sender()
        is_sender_a_bot = getattr(sender, 'bot', False)
        if not sender or is_sender_a_bot:
            return
        reply_chance = float(self.config.get("impersonation_reply_chance", 0.25))
        chat_chances = self._parse_chat_reply_chances()
        for cid, chance in chat_chances.items():
            if abs(cid) == abs(chat_id):
                reply_chance = chance
                break
        if not random.random() <= reply_chance:
            return
        if not self._gauto_take_daily_slot(chat_id):
            return
        if self.config.get("gauto_reactions", False) and random.random() < 0.5:
            try:
                reaction = random.choice(self.RANDOM_REACTIONS)
                await self.client.send_reaction(message, reaction)
            except Exception:
                pass
        logger.info("Gauto triggered in chat %s by sender %s", chat_id, getattr(sender, 'id', 'unknown'))
        parts, warnings = await self._prepare_parts(message)
        if warnings:
            logger.warning(f"Gauto | Предупреждения при обработке медиа: {warnings}")
        if not parts:
            return
        response_text = await self._send_to_gemini(message=message, parts=parts, impersonation_mode=True)
        if response_text and response_text.strip():
            clean_text = response_text.strip()
            reaction_delay = random.uniform(2.0, 10.0)
            await asyncio.sleep(reaction_delay)
            try:
                await self.client.send_read_acknowledge(message.chat_id, message=message)
            except Exception:
                pass
            if self.config.get("gauto_reactions", False) and random.random() < 0.3:
                try:
                    reaction = random.choice(self.RANDOM_REACTIONS)
                    await self.client.send_reaction(message, reaction)
                except Exception:
                    pass
            char_count = len(clean_text)
            typing_speed = random.uniform(0.1, 0.25)
            typing_duration = char_count * typing_speed
            typing_duration = max(1.5, min(typing_duration, 25.0))
            async with message.client.action(message.chat_id, "typing"):
                await asyncio.sleep(typing_duration)
            await message.reply(clean_text)
            logger.info("Gauto replied in chat %s: %d chars", chat_id, len(clean_text))
