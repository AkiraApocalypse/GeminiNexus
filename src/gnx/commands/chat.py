"""Команды диалога: .g, .gask, .gproxy, .gsh, .gstat, .gkeys."""

import re
import time
import types
import asyncio
import contextlib
from heroku import loader, utils
from herokutl.errors.rpcerrorlist import MessageTooLongError
from herokutl.tl.types import Message
from pathlib import Path
from gnx import net_egress as gnx_net_egress, paths as gnx_paths
from ..base import DB_SESSION_STATS_KEY, MODULE_TITLE, ProxyConnector, _cancel_and_wait, _scrub_secrets, logger


_SUBCOMMAND_SPECS = {
    "ggen": {
        "img": "gimg", "image": "gimg", "gimg": "gimg",
        "music": "gmusic", "audio": "gmusic", "gmusic": "gmusic",
        "3d": "g3d", "g3d": "g3d",
        "code": "gcode", "file": "gcode", "gcode": "gcode",
        "research": "gresearch", "deep": "gresearch", "gresearch": "gresearch",
        "ch": "gch", "chat": "gch", "analyze": "gch", "gch": "gch",
        "compact": "gcompact", "gcompact": "gcompact",
        "window": "gwindow", "win": "gwindow", "gwindow": "gwindow",
        "notes": "gnotes", "note": "gnotes", "gnotes": "gnotes",
        "themes": "gthemes", "gthemes": "gthemes",
        "kb": "gkb", "gkb": "gkb",
        "prompt": "gprompt", "gprompt": "gprompt",
        "presets": "gpresets", "preset": "gpresets", "gpresets": "gpresets",
        "auto": "gauto", "gauto": "gauto",
        "tgp": "tgp", "emoji": "tgp",
        "mcp": "gmcp", "gmcp": "gmcp",
        "skills": "gskills", "skill": "gskills", "gskills": "gskills",
        "keys": "gskey", "skey": "gskey", "gskey": "gskey",
        "proxy": "gproxy", "gproxy": "gproxy",
        "auth": "gauth", "provider": "gauth", "gauth": "gauth",
        "theme": "gtheme", "ui": "gtheme", "gtheme": "gtheme",
        "doctor": "gdoctor", "gdoctor": "gdoctor",
        "stat": "gstat", "stats": "gstat", "gstat": "gstat",
        "info": "ginfo", "ginfo": "ginfo",
        "map": "gsh", "sh": "gsh", "gsh": "gsh",
    },
    "gcfg": {
        "profile": "gprofile", "gprofile": "gprofile",
        "think": "gthink", "gthink": "gthink",
        "tools": "gtools", "gtools": "gtools",
        "model": "_gcfg_cmd_model",
        "perf": "gperf", "gperf": "gperf",
        "preview": "gpreview", "gpreview": "gpreview",
        "log": "glog", "glog": "glog",
        "cmdlog": "gcmdlog", "gcmdlog": "gcmdlog",
        "window": "gwindow", "gwindow": "gwindow",
        "gen": "ggen", "ext": "ggen", "ggen": "ggen",
        "auth": "gauth", "gauth": "gauth",
        "keys": "gskey", "skey": "gskey", "gskey": "gskey",
        "proxy": "gproxy", "gproxy": "gproxy",
        "theme": "gtheme", "gtheme": "gtheme",
        "tgp": "tgp",
        "auto": "gauto", "gauto": "gauto",
        "doctor": "gdoctor", "gdoctor": "gdoctor",
        "stat": "gstat", "stats": "gstat", "gstat": "gstat",
        "mcp": "gmcp", "gmcp": "gmcp",
        "skills": "gskills", "skill": "gskills", "gskills": "gskills",
        "info": "ginfo", "ginfo": "ginfo",
        "map": "gsh", "sh": "gsh", "gsh": "gsh",
    },
    "gmem": {
        "compact": "gcompact", "gcompact": "gcompact",
        "window": "gwindow", "win": "gwindow", "gwindow": "gwindow",
        "notes": "gnotes", "note": "gnotes", "gnotes": "gnotes",
        "themes": "gthemes", "theme": "gthemes", "gthemes": "gthemes",
        "kb": "gkb", "gkb": "gkb",
        "prompt": "gprompt", "gprompt": "gprompt",
        "presets": "gpresets", "preset": "gpresets", "gpresets": "gpresets",
        "ch": "gch", "analyze": "gch", "gch": "gch",
    },
}


class CommandsChatMixin:
    @loader.command()
    async def g(self, message: Message):
        """[текст или reply] - спросить у модели (-m: вся память, -nm X-Y: срез пар). Все настройки в .gcfg."""
        if not self._has_any_model_access():
            text, btns = self._onboarding_view()
            return await self._open_fast_panel(message, text, btns)
        clean_args = utils.get_args_raw(message) or ""
        if not clean_args and getattr(message, "text", None):
            raw_text = message.text.strip()
            m = re.match(r'^\.(?:g|г|gemini|д|гемини)\s*(.*)$', raw_text, re.IGNORECASE)
            if m:
                clean_args = m.group(1).strip()
        force_full_memory = False
        memory_slice = None
        if clean_args.startswith("-- "):
            clean_args = clean_args[3:].strip()
        else:
            nm_pattern = r"(?:^|\s)(?:-(?:nm|нм)|--nm)\s*([0-9]+(?:\s*(?:-|:|\.\.)\s*[0-9]+)?)(?:\s|$)"
            nm_match = re.search(nm_pattern, clean_args, re.IGNORECASE)
            if nm_match:
                raw_range = nm_match.group(1).strip()
                clean_args = re.sub(nm_pattern, " ", clean_args, flags=re.IGNORECASE).strip()
                nums = [int(n) for n in re.findall(r"\d+", raw_range)]
                if len(nums) == 1:
                    memory_slice = (1, nums[0])
                elif len(nums) >= 2:
                    memory_slice = (nums[0], nums[1])
            else:
                m_pattern = r"(?:^|\s)(?:-(?:m|м|ь|full|память)|--memory)(?:\s|$)"
                m_match = re.search(m_pattern, clean_args, re.IGNORECASE)
                if m_match:
                    force_full_memory = True
                    clean_args = re.sub(m_pattern, " ", clean_args, flags=re.IGNORECASE).strip()
            if clean_args.startswith("-- "):
                clean_args = clean_args[3:].strip()
            else:
                unknown = re.match(r"(--[^\W\d_][\w-]{0,24}(?:=\S*)?|-[A-Za-z]{1,12}|-(?:нм|[А-Яа-яЁё]))(?=\s|$)", clean_args)
                if unknown:
                    return await self._ui_answer(
                        message,
                        f"⚠️ Неизвестный флаг <code>{utils.escape_html(unknown.group(1))}</code>. Есть: "
                        "<code>-m</code> (вся память), <code>-nm 10-40</code> (срез пар). Если это часть вопроса, "
                        "поставьте перед ним <code>--</code> и пробел.",
                    )
        reply = await message.get_reply_message()
        use_url_context = False
        text_to_check = clean_args
        if reply and getattr(reply, "text", None):
            text_to_check += " " + reply.text
        if re.search(r"https?://\S+", text_to_check):
            use_url_context = True

        parts, warnings = await self._prepare_parts(message, custom_text=clean_args, reply_obj=reply)
        if not parts:
            err_msg = self.strings["no_prompt_or_media"]
            await self._ui_answer(message, err_msg)
            return

        streaming_enabled = bool(self.config.get("streaming", True))
        if streaming_enabled:
            chat_id = utils.get_chat_id(message)
            is_global = self.config["global_memory"]
            history_key = "global_context" if is_global else str(chat_id)
            hist_len_pairs, notes_cnt = self._memory_counts(history_key, chat_id)
            mem_indicator = self._format_memory_indicator(hist_len_pairs, is_global=is_global, full_mem=force_full_memory, memory_slice=memory_slice, notes_count=notes_cnt)

            provider = self._normalize_provider_name()
            request_text_for_display = self._extract_request_text_for_display(parts, clean_args) or "[медиа-запрос]"
            target_model = self._resolve_effective_model(provider, self.config.get("model_name"), parts, request_text_for_display)

            initial_text = self._compose_response_html(
                provider=provider,
                model=target_model,
                request_text=request_text_for_display,
                result_text="<i>думаю...</i>",
                mem_indicator=mem_indicator,
                elapsed=0.0,
                input_tokens=0,
                output_tokens=0,
                attempt=1,
                search_icon=" ⌛",
                tool_trace=[],
            )
        else:
            initial_text = self._normalize_tg_emoji(self.strings["processing"])
        reply_to_target = reply.id if reply else getattr(message, "reply_to_msg_id", None)
        status_msg = None
        status_task = None
        bot_pm_draft = (not warnings) and self._is_owner_bot_pm_draft(utils.get_chat_id(message), message)
        if warnings:
            status_msg = await self._open_inline_status_form(message, initial_text, reply_to=reply_to_target)
            if status_msg:
                warning_text = "\n".join(warnings)
                try:
                    await status_msg.edit(self._normalize_tg_emoji(f"{initial_text}\n\n{warning_text}"))
                except MessageTooLongError:
                    await message.reply(warning_text)
        elif not bot_pm_draft:
            status_task = asyncio.create_task(
                self._open_inline_status_form(message, initial_text, reply_to=reply_to_target)
            )

        await self._send_to_gemini(
            message=message,
            parts=parts,
            status_msg=status_msg,
            status_task=status_task,
            use_url_context=use_url_context,
            display_prompt=clean_args or None,
            force_full_memory=force_full_memory,
            memory_slice=memory_slice,
            bot_pm_draft=bot_pm_draft,
        )

    def _bot_pm_command_prefixes(self, owner_id=None) -> list[str]:
        prefixes = set()
        if hasattr(self, "_bridge_command_prefixes"):
            with contextlib.suppress(Exception):
                prefixes.update(str(p) for p in (self._bridge_command_prefixes() or ()))
        get_pref = getattr(self, "get_prefix", None)
        if callable(get_pref):
            with contextlib.suppress(Exception):
                if owner_id is not None:
                    prefixes.add(str(get_pref(owner_id) or ""))
            with contextlib.suppress(Exception):
                prefixes.add(str(get_pref() or ""))
        db = getattr(self, "db", None)
        if db is not None:
            with contextlib.suppress(Exception):
                prefixes.update(str(p) for p in utils.user_prefixes(db, "heroku.main", owner_id, owner_id))
        return sorted((p for p in prefixes if p), key=len, reverse=True) or ["."]

    def _bot_pm_is_command(self, text: str, owner_id=None) -> bool:
        raw = str(text or "").lstrip()
        if not raw:
            return False
        if raw.startswith("/"):
            return True
        if hasattr(self, "_bridge_text_is_command"):
            with contextlib.suppress(Exception):
                if self._bridge_text_is_command(raw):
                    return True
        prefixes = self._bot_pm_command_prefixes(owner_id)
        for p in prefixes:
            if not raw.startswith(p) or len(raw) <= len(p):
                continue
            rest = raw[len(p):]
            if p == "." and rest.startswith("."):
                continue
            if not rest[0].isspace():
                return True
            if len(p) == 1 and not p.isalnum():
                first_tok = rest.lstrip().split(maxsplit=1)[0].split("@", 1)[0]
                if not first_tok:
                    continue
                if getattr(self, "allmodules", None) is not None and hasattr(self, "_bridge_command_exists"):
                    if self._bridge_command_exists(first_tok):
                        return True
                if p == "," and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,31}", first_tok):
                    return True
        if (
            getattr(self, "allmodules", None) is not None
            and hasattr(self, "_bridge_command_exists")
            and raw.startswith(".")
            and not raw.startswith("..")
            and len(raw) > 1
            and not raw[1].isspace()
        ):
            tok = raw[1:].split(maxsplit=1)[0].split("@", 1)[0]
            if tok and self._bridge_command_exists(tok):
                return True
        return False

    _BOT_PM_STOP_CMD = "stop"
    _BOT_PM_STOP_DESC = "Остановить активный запрос ИИ"

    async def _sync_bot_pm_commands(self) -> bool:
        from herokutl.tl import types as tl_types
        from herokutl.tl.functions import bots as tl_bots

        bot_client = getattr(getattr(getattr(self, "inline", None), "bot", None), "client", None)
        if bot_client is None or not hasattr(self, "_rich_bot_upload_peer"):
            return False
        try:
            owner_peer = await self._rich_bot_upload_peer(bot_client)
            if owner_peer is None or isinstance(owner_peer, tl_types.InputPeerEmpty):
                return False
            scope = tl_types.BotCommandScopePeer(peer=owner_peer)
            try:
                existing = list(await bot_client(tl_bots.GetBotCommandsRequest(scope=scope, lang_code="")) or [])
            except Exception:
                existing = []
            enabled = bool(self.config.get("bot_pm_chat", False))
            if enabled:
                if any(str(getattr(c, "command", "") or "").lower() == self._BOT_PM_STOP_CMD for c in existing):
                    return True
                base = existing
                if not base:
                    try:
                        base = list(await bot_client(tl_bots.GetBotCommandsRequest(
                            scope=tl_types.BotCommandScopeDefault(), lang_code="",
                        )) or [])
                    except Exception:
                        base = []
                if any(str(getattr(c, "command", "") or "").lower() == self._BOT_PM_STOP_CMD for c in base):
                    return True
                updated = [*base, tl_types.BotCommand(command=self._BOT_PM_STOP_CMD, description=self._BOT_PM_STOP_DESC)]
                await bot_client(tl_bots.SetBotCommandsRequest(scope=scope, lang_code="", commands=updated))
                return True
            remaining = [
                c for c in existing
                if not (
                    str(getattr(c, "command", "") or "").lower() == self._BOT_PM_STOP_CMD
                    and str(getattr(c, "description", "") or "") == self._BOT_PM_STOP_DESC
                )
            ]
            if len(remaining) == len(existing):
                return True
            if remaining:
                await bot_client(tl_bots.SetBotCommandsRequest(scope=scope, lang_code="", commands=remaining))
            elif hasattr(tl_bots, "ResetBotCommandsRequest"):
                await bot_client(tl_bots.ResetBotCommandsRequest(scope=scope, lang_code=""))
            else:
                await bot_client(tl_bots.SetBotCommandsRequest(scope=scope, lang_code="", commands=[]))
            return True
        except Exception as exc:
            logger.debug("bot_pm_chat: failed to sync /stop bot command: %s", exc)
            return False

    async def _handle_bot_pm_gstop(self, text: str, bot_id: int) -> bool:
        parts = str(text or "").strip().split(maxsplit=1)
        if not parts:
            return False
        cmd_raw = parts[0].split("@", 1)
        cmd = cmd_raw[0].lower()
        target_bot = cmd_raw[1].lower() if len(cmd_raw) > 1 else ""
        if cmd not in {"/gstop", "/гстоп", "/stop", "/стоп"}:
            return False
        bot_username = str(getattr(getattr(self, "inline", None), "bot_username", "") or "").lstrip("@").lower()
        if target_bot and bot_username and target_bot != bot_username:
            return False
        if cmd in {"/stop", "/стоп"} and not self.config.get("bot_pm_chat", False):
            reg = self._stop_registry() if hasattr(self, "_stop_registry") else {}
            has_active = any(self._chat_ids_match(e.get("chat_id"), bot_id) for e in reg.values())
            if not has_active:
                return False
        arg = parts[1].strip().lower() if len(parts) > 1 else ""
        stop_all = arg in {"all", "все", "всё"}
        lines, others = await self._stop_matching_sessions(chat_ids={bot_id}, stop_all=stop_all)
        if not lines:
            html_text = "💤 <b>Сейчас здесь ничего не выполняется.</b>"
            if others:
                html_text += f"\n<i>В других чатах: {others}</i> - <code>/gstop all</code>"
        else:
            head = "🛑 <b>Остановлено</b>" if len(lines) == 1 else f"🛑 <b>Остановлено: {len(lines)}</b>"
            html_text = head + "\n<blockquote>" + "\n".join(lines) + "</blockquote>"
        rich_md = self._rich_blocks_from_tg_html(html_text) if hasattr(self, "_rich_blocks_from_tg_html") else None
        if hasattr(self, "_send_bot_pm_notice"):
            await self._send_bot_pm_notice(html_text, rich_markdown=rich_md)
        return True

    async def bot_watcher(self, message):
        owner_id = getattr(self, "tg_id", None)
        bot_id = getattr(getattr(self, "inline", None), "bot_id", None)
        if not (isinstance(owner_id, int) and owner_id > 0 and isinstance(bot_id, int) and bot_id > 0):
            return
        sender_id = getattr(getattr(message, "from_user", None), "id", None) or getattr(message, "sender_id", None)
        if sender_id != owner_id:
            return
        raw_msg = getattr(message, "_message", None)
        if raw_msg is None or getattr(raw_msg, "out", False):
            return
        if getattr(raw_msg, "via_bot_id", None) or getattr(message, "via_bot_id", None):
            return
        text = str(getattr(message, "text", "") or getattr(raw_msg, "raw_text", "") or "").strip()
        if text.startswith("/") and await self._handle_bot_pm_gstop(text, bot_id):
            return
        if not self.config.get("bot_pm_chat", False):
            return
        if self._bot_pm_is_command(text, owner_id=owner_id):
            return
        has_media = bool(getattr(raw_msg, "media", None) or getattr(raw_msg, "sticker", None) or self._rich_has_media(raw_msg))
        if not text and not has_media:
            return
        if not self._has_any_model_access():
            return
        bot = getattr(getattr(self, "inline", None), "bot", None)
        bot_client = getattr(bot, "client", None)
        reply = None
        if hasattr(raw_msg, "get_reply_message"):
            with contextlib.suppress(Exception):
                reply = await raw_msg.get_reply_message()
        reply_text = str(getattr(reply, "text", "") or "") if reply is not None else ""
        use_url_context = bool(re.search(r"https?://\S+", f"{text} {reply_text}"))
        parts, warnings = await self._prepare_parts(raw_msg, custom_text=text, reply_obj=reply, media_client=bot_client)
        if not parts:
            return
        bot_pm_draft = (not warnings) and self._is_owner_bot_pm_draft(bot_id, raw_msg)
        status_msg = None
        if not bot_pm_draft and bot is not None and hasattr(bot, "send_message"):
            initial_text = self._normalize_tg_emoji(self.strings["processing"])
            if warnings:
                initial_text += "\n" + "\n".join(warnings)
            with contextlib.suppress(Exception):
                status_msg = await bot.send_message(owner_id, initial_text)
        await self._send_to_gemini(
            message=raw_msg,
            parts=parts,
            status_msg=status_msg,
            status_task=None,
            chat_id_override=bot_id,
            use_url_context=use_url_context,
            display_prompt=text or None,
            bot_pm_draft=bot_pm_draft,
        )


    async def _run_key_check_command(self, message: Message, raw_arg: str = ""):
        arg = str(raw_arg or "").strip().lower()
        supported = [
            "google", "openrouter", "openai", "deepseek", "huggingface",
            "anthropic", "qwen", "perplexity", "groq", "xai", "nvidia", "custom",
        ]
        if arg and arg != "all":
            provider = self._normalize_provider_key_alias(arg) or self._normalize_provider_name(arg)
            if provider not in supported:
                return await self._ui_answer(
                    message,
                    "\u26a0\ufe0f Используйте <code>.ggen skey check all</code> или имя провайдера, например "
                    "<code>google</code>, <code>openrouter</code>, <code>openai</code>.",
                )
            providers = [provider]
        else:
            providers = supported

        providers = [p for p in providers if self._get_provider_keys(p)]
        if not providers:
            return await self._ui_answer(message, "\u26a0\ufe0f Нет настроенных ключей для проверки.")

        status_msg = await self._ui_answer(message, "\U0001f553 <b>Проверяю ключи...</b>")
        status_ref = {"entity": status_msg}
        status_state = {
            "done": False,
            "current_provider": "",
            "current_key": "",
            "providers_order": providers,
            "providers": {provider: {"done": 0, "total": len(self._get_provider_keys(provider)), "running": 0} for provider in providers},
        }
        status_task = asyncio.create_task(self._run_gcheck_status(status_ref, status_state))
        lines = ["<b>Проверка ключей</b>"]
        try:
            for provider in providers:
                keys = self._get_provider_keys(provider)
                lines.append("")
                lines.append(f"<b>{utils.escape_html(self._provider_label(provider))}</b>")
                for key in keys:
                    masked = self._mask_key(key)
                    status_state["current_provider"] = provider
                    status_state["current_key"] = masked
                    status_state["providers"][provider]["running"] = 1
                    try:
                        if provider == "google":
                            result = await self._check_google_key(key)
                        elif provider == "openrouter":
                            result = await self._check_openrouter_key(key)
                        elif provider == "deepseek":
                            result = await self._check_deepseek_key(key)
                        elif provider == "openai":
                            result = await self._check_openai_key(key)
                        elif provider == "huggingface":
                            result = await self._check_huggingface_key(key)
                        elif provider == "anthropic":
                            result = await self._check_anthropic_key(key)
                        else:
                            result = await self._check_openai_compatible_key(provider, key)
                        status = "ok" if result.get("ok") else "fail"
                        extra = result.get("extra")
                        head = f"\u2022 <code>{utils.escape_html(masked)}</code> \xb7 <code>{status}</code>"
                        if extra:
                            head += f" \xb7 <code>{utils.escape_html(str(extra))}</code>"
                        lines.append(head)
                        for model_name, ok, detail in result.get("models") or []:
                            line = f"  {utils.escape_html(str(model_name))}: <code>{'ok' if ok else 'fail'}</code>"
                            if detail and not ok:
                                line += f" \xb7 <code>{utils.escape_html(str(detail)[:160])}</code>"
                            lines.append(line)
                        if result.get("error") and not result.get("models"):
                            lines.append(f"  error: <code>{utils.escape_html(str(result['error'])[:160])}</code>")
                    except Exception as e:
                        lines.append(f"\u2022 <code>{utils.escape_html(masked)}</code> \xb7 <code>{utils.escape_html(str(e)[:160])}</code>")
                    finally:
                        status_state["providers"][provider]["done"] += 1
                        status_state["providers"][provider]["running"] = 0
            status_state["done"] = True
            await _cancel_and_wait(status_task)
            await self._ui_answer(status_ref["entity"], "\n".join(lines))
        except BaseException:
            status_state["done"] = True
            await _cancel_and_wait(status_task)
            raise

    @loader.command()
    async def gask(self, message: Message):
        '''[текст или reply] - Быстрый вопрос БЕЗ сохранения в память.'''
        clean_args = utils.get_args_raw(message)
        if not clean_args and not await message.get_reply_message():
            return await self._ui_answer(message, self.strings.get("gask_no_prompt", "⚠️ Введите вопрос."))

        parts, warnings = await self._prepare_parts(message, custom_text=clean_args)
        if not parts:
            return await self._ui_answer(message, self.strings["no_prompt_or_media"])

        streaming_enabled = bool(self.config.get("streaming", True))
        if streaming_enabled:
            chat_id = utils.get_chat_id(message)
            is_global = self.config["global_memory"]
            history_key = "global_context" if is_global else str(chat_id)
            hist_len_pairs, _notes = self._memory_counts(history_key, chat_id)
            mem_indicator = self._format_memory_indicator(hist_len_pairs, is_global=is_global)

            provider = self._normalize_provider_name()
            request_text_for_display = self._extract_request_text_for_display(parts, clean_args) or "[медиа-запрос]"
            target_model = self._resolve_effective_model(provider, self.config.get("model_name"), parts, request_text_for_display)

            initial_text = self._compose_response_html(
                provider=provider,
                model=target_model,
                request_text=request_text_for_display,
                result_text="<i>думаю...</i>",
                mem_indicator=mem_indicator,
                elapsed=0.0,
                input_tokens=0,
                output_tokens=0,
                attempt=1,
                search_icon=" ⌛",
                tool_trace=[],
            )
        else:
            initial_text = self.strings["processing"]
        status_msg = await self._open_inline_status_form(message, initial_text)

        await self._send_to_gemini(
            message=message, parts=parts, status_msg=status_msg,
            display_prompt=clean_args or None, ephemeral=True
        )

    def _resolve_subcommand(self, scope: str, raw_sub: str):
        token = (raw_sub or "").strip().lower().lstrip(".")
        method_name = _SUBCOMMAND_SPECS.get(scope, {}).get(token)
        return getattr(self, method_name, None) if method_name else None

    def _call_history_key(self, call):
        if bool(self.config.get("global_memory")):
            return "global_context"
        raw_chat_id = getattr(call, "chat_id", None)
        if raw_chat_id is None:
            unit = (getattr(getattr(self, "inline", None), "_units", None) or {}).get(getattr(call, "unit_id", None)) or {}
            raw_chat_id = unit.get("chat")
        if raw_chat_id is None:
            return None
        return str(utils.get_chat_id(types.SimpleNamespace(chat_id=raw_chat_id)))

    def _ggen_context_labels(self) -> tuple:
        txt_label = ""
        img_label = ""
        with contextlib.suppress(Exception):
            cur_p = self._normalize_provider_name()
            if cur_p in getattr(self, "CLI_PROVIDERS", ()):
                txt_label = f"{self._cli_label(cur_p)} (CLI)"
            else:
                txt_label = self._provider_label(cur_p)
        with contextlib.suppress(Exception):
            cur_img = self._current_image_provider()
            img_label = self._image_provider_specs().get(cur_img, {}).get("label", cur_img)
        return txt_label, img_label

    @staticmethod
    def _ggen_rich_cmd_table(pairs: list, col1: str = "Команда", col2: str = "Описание") -> str:
        rows = [f"<tr><th>{col1}</th><th>{col2}</th></tr>"]
        rows.extend(f"<tr><td>{cmd}</td><td>{desc}</td></tr>" for cmd, desc in pairs)
        return f'<table bordered striped compact>{"".join(rows)}</table>'

    def _ggen_view(self, section: str = "home", notice: str = "") -> tuple:
        sec_id = section if section in {"home", "gen", "mem", "tools", "diag"} else "home"
        p = utils.escape_html(self.get_prefix() if hasattr(self, "get_prefix") else ".")
        action_rows = []
        rich_on = self._rich_enabled()
        rich_blocks = []

        if sec_id == "gen":
            title_icon = self._ui_icon("paint", "🎨")
            title_plain = "Генерация и разбор"
            cmd_pairs = [
                (f"<code>{p}ggen img &lt;промпт&gt;</code>", "картинки (реплай на фото для правки)"),
                (f"<code>{p}ggen music &lt;промпт&gt;</code>", "музыка/аудио (Lyria)"),
                (f"<code>{p}ggen 3d &lt;текст/фото&gt;</code>", "3D-модель (NVIDIA TRELLIS)"),
                (f"<code>{p}ggen code &lt;запрос&gt; [--py/--md/--txt/--js]</code>", "ответ файлом"),
                (f"<code>{p}ggen research [--max] &lt;запрос&gt;</code>", "Deep Research"),
                (f"<code>{p}ggen ch [chat] &lt;N&gt; &lt;вопрос&gt;</code>", "разбор истории чата"),
            ]
            lines = [f"• {cmd} - {desc}" for cmd, desc in cmd_pairs]
            ascii_sections = [lines]
            if rich_on:
                rich_blocks = [
                    f"<h3>{title_icon} {title_plain}</h3>",
                    self._ggen_rich_cmd_table(cmd_pairs),
                ]
            if hasattr(self, "_gcfg_image_home_cb"):
                action_rows.append([{"text": "🎨 Провайдеры картинок", "callback": self._gcfg_image_home_cb, "args": ("gen",)}])
        elif sec_id == "mem":
            title_icon = self._ui_icon("brain", "🧠")
            title_plain = "Память и промпты"
            cmd_pairs = [
                (f"<code>{p}gmem compact [keep=N]</code>", f"сжать сессию (или <code>{p}ggen compact</code>)"),
                (f"<code>{p}gmem window [on/off/N]</code>", "скользящее окно"),
                (f"<code>{p}gmem notes [add/del/clear]</code>", "заметки ИИ вне окна"),
                (f"<code>{p}gmem themes [лист/cfg/reindex]</code>", "векторные главы памяти"),
                (f"<code>{p}gmem kb &lt;add/list/forget&gt;</code>", "база знаний"),
                (f"<code>{p}gmem prompt &lt;текст/show/-c&gt;</code>", "системный промпт"),
                (f"<code>{p}gmem presets &lt;save/load/del/list&gt;</code>", "пресеты промпта"),
            ]
            lines = [f"• {cmd} - {desc}" for cmd, desc in cmd_pairs]
            ascii_sections = [lines]
            if rich_on:
                rich_blocks = [
                    f"<h3>{title_icon} {title_plain}</h3>",
                    self._ggen_rich_cmd_table(cmd_pairs),
                ]
            action_rows.extend([
                [
                    {"text": "📝 Заметки", "callback": self._ggen_open_panel_cb, "args": ("notes",)},
                    {"text": "🗺️ Главы памяти", "callback": self._ggen_open_panel_cb, "args": ("themes",)},
                ],
                [
                    {"text": "🛡️ Триггеры окна", "callback": self._ggen_open_panel_cb, "args": ("triggers",)},
                ],
            ])
        elif sec_id == "tools":
            title_icon = self._ui_icon("toolbox", "🧰")
            title_plain = "Инструменты и авто"
            cmd_pairs = [
                (f"<code>{p}ggen skey</code>", f"скан и панель API-ключей (или <code>{p}gcfg keys</code>)"),
                (f"<code>{p}ggen proxy [url/off]</code>", "прокси для проверки ключей"),
                (f"<code>{p}ggen mcp [setup/add/edit/...]</code>", "Telegram MCP и свои тулы"),
                (f"<code>{p}ggen skills [list/add/edit/...]</code>", "библиотека навыков ИИ"),
                (f"<code>{p}ggen auto [on/off/chats/chance/mod]</code>", "автоответ и модерация"),
                (f"<code>{p}ggen tgp [add/del/clear]</code>", "кастомные эмодзи-паки"),
                (f"<code>{p}ggen auth [provider]</code>", "выбор провайдера"),
            ]
            lines = [f"• {cmd} - {desc}" for cmd, desc in cmd_pairs]
            ascii_sections = [lines]
            if rich_on:
                rich_blocks = [
                    f"<h3>{title_icon} {title_plain}</h3>",
                    self._ggen_rich_cmd_table(cmd_pairs),
                ]
            second_row = [{"text": "🧩 Навыки", "callback": self._ggen_open_panel_cb, "args": ("skills",)}]
            if hasattr(self, "_gcfg_net_home_cb"):
                second_row.append({"text": "🌐 Сеть", "callback": self._gcfg_net_home_cb, "args": ("", "tools")})
            action_rows.extend([
                [
                    {"text": "🔑 Ключи", "callback": self._ggen_open_panel_cb, "args": ("skey",)},
                    {"text": "🔌 MCP", "callback": self._ggen_open_panel_cb, "args": ("mcp",)},
                ],
                second_row,
            ])
        elif sec_id == "diag":
            title_icon = self._ui_icon("med", "🩺")
            title_plain = "Система и диагностика"
            cmd_pairs = [
                (f"<code>{p}ggen theme [minimal/premium/emoji/ascii/hybrid]</code>", "стиль UI"),
                (f"<code>{p}ggen doctor</code>", "диагностика окружения и CLI"),
                (f"<code>{p}ggen stat [keys/providers/runtime/reset]</code>", "статистика сессии"),
                (f"<code>{p}ggen info</code>", "архитектура и статус модуля"),
                (f"<code>{p}ggen map</code>", "полная карта всех команд"),
            ]
            lines = [f"• {cmd} - {desc}" for cmd, desc in cmd_pairs]
            ascii_sections = [lines]
            if rich_on:
                rich_blocks = [
                    f"<h3>{title_icon} {title_plain}</h3>",
                    self._ggen_rich_cmd_table(cmd_pairs),
                ]
            action_rows.append([
                {"text": "🎨 Тема UI", "callback": self._ggen_open_panel_cb, "args": ("theme",)},
                {"text": "🔑 Ключи", "callback": self._ggen_open_panel_cb, "args": ("skey",)},
            ])
        else:
            title_icon = self._ui_icon("box", "📦")
            title_plain = f"{MODULE_TITLE} - доп. команды"
            txt_label, img_label = self._ggen_context_labels()
            ctx_lines = []
            ctx_rows = []
            if txt_label:
                ctx_lines.append(f"• <b>Текст:</b> <code>{utils.escape_html(txt_label)}</code>")
                ctx_rows.append(
                    f"<tr><td>{self._ui_icon('spark', '✨')} Текст</td>"
                    f"<td><code>{utils.escape_html(txt_label)}</code></td></tr>"
                )
            if img_label:
                ctx_lines.append(f"• <b>Картинки:</b> <code>{utils.escape_html(img_label)}</code>")
                ctx_rows.append(
                    f"<tr><td>{self._ui_icon('paint', '🎨')} Картинки</td>"
                    f"<td><code>{utils.escape_html(img_label)}</code></td></tr>"
                )
            intro_lines = [
                f"Формат: <code>{p}ggen &lt;команда&gt; [аргументы]</code>. "
                f"Старые имена (например <code>{p}ggen gimg</code>, <code>{p}ggen gskey</code>) тоже работают.",
            ]
            quick_pairs = [
                (f"<code>{p}ggen img кот в космосе</code>", "сгенерировать картинку"),
                (f"<code>{p}ggen skey -h</code>", "открыть панель ключей"),
                (f"<code>{p}ggen doctor</code>", "проверить окружение и CLI"),
            ]
            quick_lines = [f"• {cmd} - {desc}" for cmd, desc in quick_pairs]
            lines = []
            if ctx_lines:
                lines.extend(ctx_lines)
                lines.append("")
            lines.extend(intro_lines)
            lines.append("")
            lines.append("<b>Быстрый старт</b>")
            lines.extend(quick_lines)
            ascii_sections = ([ctx_lines] if ctx_lines else []) + [intro_lines, quick_lines]
            if rich_on:
                rich_blocks = [f"<h3>{title_icon} {title_plain}</h3>"]
                if ctx_rows:
                    rich_blocks.append(f'<table bordered compact>{"".join(ctx_rows)}</table>')
                rich_blocks.append(f"<p>{intro_lines[0]}</p>")
                rich_blocks.append(f"<h4>{self._ui_icon('spark', '✨')} Быстрый старт</h4>")
                rich_blocks.append(self._ggen_rich_cmd_table(quick_pairs, col1="Команда", col2="Что делает"))
            action_rows.append([
                {"text": "🔑 Ключи", "callback": self._ggen_open_panel_cb, "args": ("skey",)},
                {"text": "🔌 MCP", "callback": self._ggen_open_panel_cb, "args": ("mcp",)},
                {"text": "🧩 Навыки", "callback": self._ggen_open_panel_cb, "args": ("skills",)},
            ])

        plain_blocks = [f"{title_icon} <b>{title_plain}</b>"]
        if notice:
            clean_notice = str(notice).strip()
            plain_blocks.extend(["", clean_notice])
            if rich_on:
                rich_blocks.insert(1, f"<blockquote>{clean_notice.replace(chr(10), '<br>')}</blockquote>")
            ascii_sections.insert(0, [clean_notice])
        plain_blocks.extend(["", "\n".join(lines)])

        def _tab(sec, label):
            mark = "✓ " if sec == sec_id else ""
            return {"text": f"{mark}{label}", "callback": self._ggen_cb, "args": (sec,)}

        close_btn = {"text": "✖️ Закрыть", "callback": self._ggen_close_cb}
        settings_btn = (
            {"text": "⚙️ Настройки", "callback": self._gcfg_home_cb}
            if hasattr(self, "_gcfg_home_cb")
            else _tab("home", "📋 Обзор")
        )
        tab_rows = [
            [_tab("gen", "🎨 Генерация"), _tab("mem", "🧠 Память")],
            [_tab("tools", "🧰 Инструменты"), _tab("diag", "🩺 Система")],
        ]
        if sec_id == "home":
            nav_row = [settings_btn, close_btn]
        elif sec_id == "diag":
            nav_row = [settings_btn, _tab("home", "📋 Обзор"), close_btn]
        else:
            nav_row = [_tab("home", "📋 Обзор"), close_btn]

        raw_rows = list(action_rows) + tab_rows + [nav_row]
        if self._is_ascii_layout():
            body = self._ui_ascii_panel("G E N  •  C O M M A N D S", ascii_sections)
        else:
            body = "\n".join(plain_blocks)

        text = self._apply_ui_theme_text(body, promote_leading=True)
        if rich_on:
            themed_rich_blocks = [
                self._apply_ui_theme_text(blk, promote_leading=False) for blk in rich_blocks
            ]
            rich_sections = list(themed_rich_blocks)
            if action_rows:
                rich_sections.append(action_rows)
            rich_sections.append(tab_rows)
            rich_sections.append([nav_row])
            text = self._rich_panel_text(text, rich_sections)
        return text, self._theme_buttons(raw_rows)

    async def _ggen_cb(self, call: InlineCall, section: str = "home"):
        text, btns = self._ggen_view(section)
        await self._panel_edit(call, text, btns)

    async def _ggen_open_panel_cb(self, call: InlineCall, panel: str):
        if panel == "skey":
            text, btns = self._gskey_view("overview")
        elif panel == "mcp":
            text, btns = self._gmcp_home_view()
        elif panel == "skills":
            text, btns = self._gskills_list_view(page=1)
        elif panel == "theme":
            text, btns = self._gtheme_view()
        elif panel == "notes":
            history_key = self._call_history_key(call)
            if history_key is None:
                with contextlib.suppress(Exception):
                    await call.answer("Не удалось определить чат.", show_alert=True)
                return
            text, btns = self._gnotes_view(history_key)
        elif panel == "themes":
            history_key = self._call_history_key(call)
            if history_key is None:
                with contextlib.suppress(Exception):
                    await call.answer("Не удалось определить чат.", show_alert=True)
                return
            text, btns = self._gthemes_list_view(history_key, page=1)
        elif panel == "triggers":
            text, btns = self._gwindow_triggers_view()
        else:
            text, btns = self._ggen_view("home")
        await self._panel_edit(call, text, btns)
        with contextlib.suppress(Exception):
            await call.answer()

    async def _ggen_close_cb(self, call: InlineCall):
        await self._close_fast_panel_call(call, "<b>Панель расширенных команд закрыта.</b>")

    @loader.command()
    async def ggen(self, message: Message, raw_args: str = None):
        """[команда] [аргументы] - расширенные команды (img, music, 3d, code, research, mcp, skills, doctor и др.)."""
        args_raw = ((raw_args if raw_args is not None else utils.get_args_raw(message)) or "").strip()
        if not args_raw or args_raw.lower() in {"help", "--help", "-help", "list", "menu"}:
            text, btns = self._ggen_view("home")
            await self._open_fast_panel(message, text, btns)
            return
        parts = args_raw.split(maxsplit=1)
        sub = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""
        if sub in {"gen", "mem", "tools", "diag"} and not rest:
            text, btns = self._ggen_view(sub)
            await self._open_fast_panel(message, text, btns)
            return
        handler = self._resolve_subcommand("ggen", sub)
        if handler is None:
            looks_secret = bool(
                re.match(r"^(?:sk-|aiza|gsk_|hf_|xai-|pplx-|ghp_|gho_|bearer)", sub, re.IGNORECASE)
                or re.search(r"\d{6,}", sub)
            )
            is_safe_label = (
                not looks_secret
                and bool(re.fullmatch(r"[a-zа-яё0-9_-]{1,16}", sub, re.IGNORECASE))
                and _scrub_secrets(sub) == sub
            )
            notice = (
                f"⚠️ Неизвестная команда: <code>{utils.escape_html(sub)}</code>"
                if is_safe_label
                else "⚠️ Неизвестная команда."
            )
            text, btns = self._ggen_view("home", notice=notice)
            await self._open_fast_panel(message, text, btns)
            return
        return await handler(message, rest)

    async def gproxy(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip()
        if not args:
            reply = await message.get_reply_message()
            if reply and getattr(reply, "raw_text", None):
                args = reply.raw_text.strip()
        if not args:
            return await self._ui_answer(
                message,
                "🌐 <b>Gemini key-check proxy:</b> "
                f"{self._masked_proxy_text()}\n"
                "<code>.ggen proxy socks5://user:pass@host:port</code>\n"
                "<code>.ggen proxy http://host:port</code>\n"
                "<code>.ggen proxy off</code>\n\n"
                "ℹ️ <code>tg://proxy</code> (MTProto) подходит для Telegram, но не для HTTP API ключей. "
                "Если ссылка <code>tg://socks</code>, я сам превращу ее в <code>socks5://</code>."
            )
        proxy, warning = self._normalize_proxy_url(args)
        if warning:
            return await self._ui_answer(
                message,
                f"❗️ <b>Прокси не установлен:</b>\n{utils.escape_html(warning)}\n\n"
                "Для <code>.ggen skey</code> нужен именно HTTP/SOCKS-прокси. "
                "Обычный MTProto можешь включить в Telegram отдельно, но Gemini API через него не пойдет."
            )
        if not proxy:
            self.config["keycheck_proxy"] = ""
            return await self._ui_answer(message, "🌐 <b>Прокси для проверки ключей выключен.</b>")
        self.config["keycheck_proxy"] = proxy
        extra = ""
        if ProxyConnector is None:
            extra = "\n⚠️ <i>aiohttp-socks пока не загружен. После перезагрузки модуля зависимость должна подтянуться, иначе SOCKS не применится.</i>"
        shown = gnx_net_egress.mask_proxy(proxy) if gnx_net_egress else "•••"
        await self._ui_answer(message, f"🌐 <b>Прокси для проверки ключей установлен:</b> <code>{utils.escape_html(shown)}</code>{extra}")

    async def gsh(self, message: Message, raw_args: str = None):
        head_icon = self._ui_icon("map", "🗺️")
        spark_icon = self._ui_icon("spark", "✨")
        brain_icon = self._ui_icon("brain", "🧠")
        cfg_icon = self._ui_icon("gear", "⚙️")
        mcp_icon = self._ui_icon("plug", "🔌")
        stat_icon = self._ui_icon("stats", "📊")
        if self._is_minimal_layout():
            spark_icon, brain_icon, cfg_icon, mcp_icon, stat_icon = "1.", "2.", "3.", "4.", "5."

        text = "\n\n".join(
            [
                f"<b>{head_icon} {MODULE_TITLE} Command Map</b>",
                self._help_block(
                    f"{spark_icon} 1. Основные команды (верхний уровень - 9)",
                    "• <code>.g</code> - основной запрос (<code>-m</code> фулл память, <code>-nm 10-40</code> срез пар).",
                    "• <code>.gask</code> - быстрый вопрос без записи в память.",
                    "• <code>.gstop</code> - остановить генерацию в чате (или <code>.gstop all</code>).",
                    "• <code>.gans</code> - ответить на вопрос модели (<code>ask_user</code>).",
                    "• <code>.gcfg</code> - настройки · <code>.gsubs</code> - подписки · <code>.gorch</code> - оркестратор.",
                    "• <code>.gmem</code> - память и промпты · <code>.ggen</code> - расширенные команды.",
                ),
                self._help_block(
                    f"{brain_icon} 2. Генерация (.ggen)",
                    "• <code>.ggen img</code> - картинки · <code>.ggen music</code> - музыка · <code>.ggen 3d</code> - 3D.",
                    "• <code>.ggen code</code> - ответ файлом · <code>.ggen research</code> - Deep Research · <code>.ggen ch</code> - разбор чата.",
                ),
                self._help_block(
                    f"{cfg_icon} 3. Память и контекст (.gmem / .ggen)",
                    "• <code>.gmem show|find|clear|reset|export|import|chats</code> - история.",
                    "• <code>.gmem compact</code> - сжать сессию · <code>.gmem window</code> - скользящее окно.",
                    "• <code>.gmem notes</code> - заметки · <code>.gmem themes</code> - главы · <code>.gmem kb</code> - база знаний.",
                    "• <code>.gmem prompt</code> / <code>.gmem presets</code> - системный промпт и пресеты.",
                ),
                self._help_block(
                    f"{mcp_icon} 4. Инструменты и авто (.gcfg / .ggen)",
                    "• <code>.gcfg mcp</code> - Telegram MCP и свои тулы · <code>.gcfg skills</code> - навыки ИИ.",
                    "• <code>.gcfg auto</code> - автоответчик и модерация · <code>.gcfg tgp</code> - эмодзи-паки.",
                ),
                self._help_block(
                    f"{stat_icon} 5. Провайдеры, сеть и диагностика (.gcfg / .ggen)",
                    "• <code>.gcfg auth</code> - провайдер · <code>.gcfg keys</code> - API-ключи · <code>.gcfg proxy</code> - прокси.",
                    "• <code>.gcfg theme</code> - стиль UI · <code>.gcfg doctor</code> - диагностика · <code>.gcfg stat</code> - статистика · <code>.gcfg info</code> - о модуле.",
                ),
            ]
        )
        await utils.answer(message, self._apply_ui_theme_text(text))

    async def gstat(self, message: Message, raw_args: str = None):
        args_raw = ((raw_args if raw_args is not None else utils.get_args_raw(message)) or "").strip()
        if args_raw.lower() in {"help", "--help", "-help"}:
            return await self._ui_answer(message, self._gstat_help_text())
        if args_raw:
            parts = args_raw.split(maxsplit=1)
            sub = parts[0].lower()
            rest = parts[1].strip() if len(parts) > 1 else ""
            if sub in {"keys", "key"}:
                return await self.gkeys(message, rest)
            if sub in {"providers", "provider"}:
                return await self.gproviders(message, rest)
            if sub in {"runtime", "prod", "production"}:
                return await self.gprod(message, rest)
            if sub in {"config", "cfg", "cfgcheck"}:
                return await self.gcfgcheck(message, rest)
            if sub in {"build", "info", "version"}:
                return await self.ginfo(message)
            if sub in {"reset", "clear", "zero"}:
                self.session_stats = {"requests": 0, "tokens_in": 0, "tokens_out": 0, "times": [], "start_time": time.time()}
                self._save_session_stats(force=True)
                return await self._ui_answer(message, "✅ <b>Статистика сессии сброшена.</b>")
            if sub in {"session", "status"}:
                args_raw = ""
            else:
                return await self._ui_answer(message, self._gstat_help_text())
        stats = self.session_stats
        requests = stats.get("requests", 0)
        tok_in = stats.get("tokens_in", 0)
        tok_out = stats.get("tokens_out", 0)
        if requests == 0 and tok_in == 0 and tok_out == 0:
            db_stats = self.db.get(self.strings["name"], DB_SESSION_STATS_KEY, {}) or {}
            if isinstance(db_stats, dict) and db_stats.get("requests"):
                requests = int(db_stats.get("requests", 0))
                tok_in = int(db_stats.get("tokens_in", 0))
                tok_out = int(db_stats.get("tokens_out", 0))
                times = list(db_stats.get("times", []))
                stats["requests"] = requests
                stats["tokens_in"] = tok_in
                stats["tokens_out"] = tok_out
                stats["times"] = times
        times = stats.get("times", [])
        avg_time = round(sum(times) / len(times), 1) if times else 0
        min_time = min(times) if times else 0
        max_time = max(times) if times else 0
        total_time = round(sum(times), 1) if times else 0
        uptime_sec = int(time.time() - stats.get("start_time", time.time()))
        h, rem = divmod(uptime_sec, 3600)
        m_up, s_up = divmod(rem, 60)
        uptime_str = f"{h}ч {m_up}м {s_up}с" if h else f"{m_up}м {s_up}с"
        provider = self._provider_label()
        provider_id = self._normalize_provider_name()
        model = self._resolve_effective_model(provider_id, self.config.get("model_name"), [], "")
        now = time.time()
        google_total = len(self.api_keys)
        google_cooldown = sum(1 for key in self.api_keys if self.key_cooldowns.get(key, 0) > now)
        provider_counts = []
        for p in list(self.CORE_PROVIDER_ORDER) + list(self.EXTRA_PROVIDER_ORDER):
            if p == "google":
                provider_counts.append(f"Gemini <code>{google_total - google_cooldown}/{google_total}</code>")
                continue
            keys = self._get_provider_keys(p)
            if keys:
                provider_counts.append(f"{self._provider_label(p)} <code>{len(keys)}</code>")
        hist_key = "global_context" if self.config.get("global_memory") else str(utils.get_chat_id(message))
        hist_len = len(self._get_structured_history(hist_key)) // 2
        if hist_len == 0 and hist_key != "global_context":
            g_len = len(self._get_structured_history("global_context")) // 2
            if g_len > 0:
                hist_len = g_len
        if hist_len == 0 and provider_id in ("agy", "antigravity"):
            active_cid = getattr(self, "_agy_conversations", {}).get(hist_key) or getattr(self, "_agy_conversations", {}).get("global_context")
            if active_cid:
                t_cand = gnx_paths.antigravity_transcript_file(active_cid) if gnx_paths else (Path.home() / ".gemini" / "antigravity-cli" / "brain" / str(active_cid) / ".system_generated" / "logs" / "transcript.jsonl")
                if t_cand.is_file():
                    with contextlib.suppress(Exception):
                        def _count_user_inputs(cand_path):
                            with open(cand_path, "r", encoding="utf-8", errors="replace") as f:
                                return sum(1 for line in f if '"type":"USER_INPUT"' in line or '"type": "USER_INPUT"' in line)
                        hist_len = await asyncio.to_thread(_count_user_inputs, t_cand)
        max_hist = self.config.get("max_history_length", 0)
        max_str = f"max <code>{max_hist}</code>" if max_hist > 0 else "max <code>∞</code>"
        win_info = f" (окно <code>{self.config.get('sliding_window_size', 5)}</code>)" if self.config.get("sliding_window") else ""
        profile = str(self.config.get("model_profile") or "manual")
        auto_state = "on" if self.config.get("auto_model", False) else "off"
        search_state = "on" if self.config.get("google_search", False) else "off"
        url_state = "on" if self.config.get("google_url_context", True) else "off"
        code_state = "on" if self.config.get("google_code_execution", False) else "off"
        thinking_state = str(self.config.get("thinking_effort") or "default")
        tools_row = (
            f"{self._ui_icon('tools', '🧩')} <b>Tools:</b> search <code>{search_state}</code> · url <code>{url_state}</code> · code <code>{code_state}</code>"
        )
        stat_prov = self._normalize_provider_name()
        if stat_prov in self.CLI_PROVIDERS:
            thinking_state = (
                str(self.config.get(f"{stat_prov}_reasoning_effort") or "default")
                if stat_prov in self.CLI_EFFORT_CHOICES else "-"
            )
            full_access = bool(self.config.get(f"{stat_prov}_yolo", stat_prov == "agy"))
            tools_row = (
                f"{self._ui_icon('tools', '🧩')} <b>Агент:</b> доступ <code>{'полный' if full_access else 'ограничен'}</code>"
                f" · workdir <code>{utils.escape_html(self._cli_workdir_label(stat_prov))}</code>"
            )
        elif stat_prov != "google":
            thinking_state = "-"
            tools_row = f"{self._ui_icon('tools', '🧩')} <b>Tools:</b> <code>Google-инструменты только для Gemini</code>"
        core_rows = [
            f"<tg-emoji emoji-id=5253590213917158323>💬</tg-emoji> <b>Запросов:</b> <code>{requests}</code>",
            f"<tg-emoji emoji-id=5253549669425882943>🔋</tg-emoji> <b>Токены:</b> in <code>{tok_in:,}</code> · out <code>{tok_out:,}</code>",
            f"<tg-emoji emoji-id=5255971360965930740>🕔</tg-emoji> <b>Время:</b> avg <code>{avg_time}с</code> · min <code>{min_time}с</code> · max <code>{max_time}с</code> · total <code>{total_time}с</code>",
            f"<tg-emoji emoji-id=5253884483601442590>🔔</tg-emoji> <b>Аптайм:</b> <code>{uptime_str}</code>",
            f"<tg-emoji emoji-id=5256054975389247793>📛</tg-emoji> <b>Провайдер:</b> <code>{provider}</code>",
            f"<tg-emoji emoji-id=5256230583717079814>📝</tg-emoji> <b>Модель:</b> <code>{utils.escape_html(model)}</code>",
            f"<tg-emoji emoji-id=5253952855185829086>⚙️</tg-emoji> <b>Профиль:</b> <code>{utils.escape_html(profile)}</code> · auto <code>{auto_state}</code> · thinking <code>{utils.escape_html(thinking_state)}</code>",
        ]
        sys_rows = [
            tools_row,
            f"{self._ui_icon('brain', '🧠')} <b>Память:</b> <code>{hist_len}</code> пар{win_info} · {max_str}",
            f"{self._ui_icon('keys', '🔑')} <b>Ключи:</b> {', '.join(provider_counts) if provider_counts else '<code>нет</code>'}",
        ]
        if self._is_minimal_layout():
            text = "\n".join([
                f"{self._ui_icon('stats', '≡')} <b>Gemini Status</b> · <code>{provider}</code> / <code>{utils.escape_html(model)}</code>",
                f"· <b>Запросов:</b> <code>{requests}</code> · <b>Токены:</b> in <code>{tok_in:,}</code> / out <code>{tok_out:,}</code>",
                f"· <b>Время:</b> avg <code>{avg_time}с</code> (min <code>{min_time}с</code> · max <code>{max_time}с</code>) · <b>Аптайм:</b> <code>{uptime_str}</code>",
                f"· <b>Профиль:</b> <code>{utils.escape_html(profile)}</code> · auto <code>{auto_state}</code> · thinking <code>{utils.escape_html(thinking_state)}</code>",
                tools_row,
                f"· <b>Память:</b> <code>{hist_len}</code> пар{win_info} · {max_str}",
                f"· <b>Ключи:</b> {', '.join(provider_counts) if provider_counts else '<code>нет</code>'}",
            ])
        elif self._is_ascii_layout():
            text = self._ui_ascii_panel("G E M I N I  •  S T A T U S", [core_rows, sys_rows])
        else:
            text = (
                "<tg-emoji emoji-id=5253713110111365241>📍</tg-emoji> <b>Gemini status</b>\n"
                "━━━━━━━━━━━━━━━━━━━━\n"
                + "\n".join(core_rows + sys_rows)
            )
        await utils.answer(message, self._apply_ui_theme_text(text))

    async def gkeys(self, message: Message, raw_args: str = ""):
        now = time.time()
        lines = []
        total_g = len(self.api_keys)
        active_g = sum(1 for k in self.api_keys if self.key_cooldowns.get(k, 0) <= now)
        lines.append(f"{self._ui_icon('blue_dot', '🔵')} <b>Google Gemini:</b> {active_g}/{total_g} активных")
        provider_configs = [
            ("OpenRouter", "openrouter"),
            ("OpenAI", "openai"),
            ("Anthropic", "anthropic"),
            ("DeepSeek", "deepseek"),
            ("HuggingFace", "huggingface"),
            ("Qwen", "qwen"),
            ("Perplexity", "perplexity"),
            ("Groq", "groq"),
            ("xAI / Grok", "xai"),
        ]
        for label, p_name in provider_configs:
            keys = self._get_provider_keys(p_name)
            if not keys:
                continue
            active = sum(1 for k in keys if self.key_cooldowns.get(f"{p_name}:{k}", 0) <= now)
            dot = self._ui_icon("green_dot", "🟢") if active else self._ui_icon("red_dot", "🔴")
            lines.append(f"{dot} <b>{label}:</b> {active}/{len(keys)} активных")
        if not lines:
            lines.append(f"{self._ui_icon('info', 'ℹ️')} Нет настроенных ключей.")
        entries = "\n".join(lines)
        if self._is_ascii_layout():
            text = self._ui_ascii_panel("K E Y S  •  S T A T U S", [lines])
        else:
            head_icon = self._ui_icon("keys", "🔑")
            raw_tpl = self.strings.get("gkeys_status", f"{head_icon} <b>Ключи:</b>\n{{entries}}")
            if raw_tpl.startswith("🔑 "):
                raw_tpl = f"{head_icon} " + raw_tpl[len("🔑 "):]
            text = raw_tpl.format(entries=entries)
        await utils.answer(message, self._apply_ui_theme_text(text))
