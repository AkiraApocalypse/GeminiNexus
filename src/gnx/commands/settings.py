""".gorch, .gcfg, профили, режимы и .ginfo."""

import asyncio
import contextlib
from heroku import loader, utils
from heroku.inline.types import InlineCall
from herokutl.tl.types import Message
from gnx.providers import orchestrator as gnx_orchestrator
from ..base import DB_AUTO_MODEL_OPTIN_KEY, GEMINI_THINKING_CHOICES, MODEL_PROFILE_CHOICES, logger


class CommandsSettingsMixin:
    @loader.command(
        ru_doc="[текст | on | off | council | pipeline | delegate] - конструктор оркестрации моделей или разовый запуск.",
    )
    async def gorch(self, message: Message):
        """[prompt | on | off | council | pipeline | delegate] - multi-model orchestrator builder & runner."""
        args = (utils.get_args_raw(message) or "").strip()
        low = args.lower()

        if not args:
            text, btns = self._gorch_home_view()
            await self._open_fast_panel(message, text, btns)
            return

        if low in {"on", "enable", "вкл"}:
            self._gorch_enable_for_g()
            text, btns = self._gorch_home_view()
            try:
                return await self._panel_form(text=text, message=message, reply_markup=btns)
            except Exception:
                return await self._ui_answer(message, text)

        if low in {"off", "disable", "выкл"}:
            if self._normalize_provider_name() == "orchestrator":
                self._gorch_restore_previous_provider()
            text, btns = self._gorch_home_view()
            try:
                return await self._panel_form(text=text, message=message, reply_markup=btns)
            except Exception:
                return await self._ui_answer(message, text)

        if gnx_orchestrator and low in gnx_orchestrator.ORCHESTRATOR_MODES:
            cfg = self._get_orchestrator_config()
            cfg["mode"] = low
            cfg["active_preset"] = ""
            self._save_orchestrator_config(cfg)
            text, btns = self._gorch_home_view()
            try:
                return await self._panel_form(text=text, message=message, reply_markup=btns)
            except Exception:
                return await self._ui_answer(message, text)

        reply = await message.get_reply_message()
        parts, warnings = await self._prepare_parts(message, custom_text=args, reply_obj=reply)
        if not parts:
            return await self._ui_answer(message, self.strings["no_prompt_or_media"])

        chat_id = utils.get_chat_id(message)
        is_global = bool(self.config["global_memory"])
        history_key = "global_context" if is_global else str(chat_id)
        hist_len_pairs = len(self._get_structured_history(history_key, gauto=False)) // 2
        notes_cnt = len(self._get_ai_notes(history_key))
        mem_indicator = self._format_memory_indicator(
            hist_len_pairs,
            is_global=is_global,
            notes_count=notes_cnt,
        )
        request_text_for_display = self._extract_request_text_for_display(parts, args) or "[медиа-запрос]"
        model_label = self._orchestrator_effective_model_label()
        initial_text = self._compose_response_html(
            provider="orchestrator",
            model=model_label,
            request_text=request_text_for_display,
            result_text="<i>запуск оркестратора...</i>",
            mem_indicator=mem_indicator,
            elapsed=0.0,
            input_tokens=0,
            output_tokens=0,
            attempt=1,
            search_icon=" ⌛",
            tool_trace=[],
        )
        reply_to_target = reply.id if reply else getattr(message, "reply_to_msg_id", None)
        status_msg = None
        status_task = None
        if warnings:
            status_msg = await self._open_inline_status_form(message, initial_text, reply_to=reply_to_target)
            if status_msg:
                with contextlib.suppress(Exception):
                    await status_msg.edit(initial_text + f"\n\n⚠️ {utils.escape_html(' | '.join(warnings))}")
        else:
            status_task = asyncio.create_task(
                self._open_inline_status_form(message, initial_text, reply_to=reply_to_target)
            )

        await self._send_to_gemini(
            message=message,
            parts=parts,
            status_msg=status_msg,
            status_task=status_task,
            display_prompt=args,
            force_orchestrator=True,
        )

    @loader.command()
    async def gcfg(self, message: Message):
        '''[global|provider] [field] [value] | image [provider] [field] [value] - конфиг text/image слоя Gemini.'''
        args = (utils.get_args_raw(message) or "").strip()
        if args.lower() in {"help", "--help", "-help"}:
            return await self._ui_answer(message, self._gcfg_help_text())
        if not args:
            text, btns = self._gcfg_home_view()
            await self._open_fast_panel(message, text, btns)
            return
        parts = args.split(maxsplit=1)
        sub = parts[0].lower()
        rest = parts[1].strip() if len(parts) > 1 else ""
        if sub in {"profile", "think", "tools", "model", "perf", "preview", "log", "cmdlog", "window"}:
            command_map = {
                "profile": self.gprofile,
                "think": self.gthink,
                "tools": self.gtools,
                "model": self._gcfg_cmd_model,
                "perf": self.gperf,
                "preview": self.gpreview,
                "log": self.glog,
                "cmdlog": self.gcmdlog,
                "window": self.gwindow,
            }
            return await command_map[sub](message, rest)

        parts = args.split(maxsplit=3)
        if parts[0].strip().lower() in {"image", "img"}:
            if len(parts) == 1:
                text, btns = self._gcfg_image_home_view()
                try:
                    return await self._panel_form(text=text, message=message, reply_markup=btns)
                except Exception:
                    return await self._ui_answer(message, text)
            if parts[1].strip().lower() in {"provider", "auth", "method"}:
                if len(parts) == 2:
                    current = self._current_image_provider()
                    return await self._ui_answer(
                        message,
                        f"🎨 <b>Картинки:</b> <code>{utils.escape_html(self._image_provider_specs().get(current, {}).get('label', current))}</code>",
                    )
                provider = self._normalize_image_provider_name(parts[2])
                if not provider:
                    return await self._ui_answer(message, "⚠️ <b>Неизвестный image provider.</b>")
                self._set_image_provider(provider)
                return await self._ui_answer(
                    message,
                    f"✅ <b>Картинки:</b> <code>{utils.escape_html(self._image_provider_specs().get(provider, {}).get('label', provider))}</code>",
                )
            provider = self._normalize_image_provider_name(parts[1])
            if not provider:
                return await self._ui_answer(message, "⚠️ <b>Неизвестный image provider.</b>")
            fields = self._gcfg_image_fields(provider)
            if len(parts) == 2:
                text, btns = self._gcfg_image_provider_view(provider)
                try:
                    return await self._panel_form(text=text, message=message, reply_markup=btns)
                except Exception:
                    lines = [f"⚙️ <b>Image / {utils.escape_html(self._image_provider_specs().get(provider, {}).get('label', provider))}</b>"]
                    for alias, meta in fields.items():
                        value = self._gcfg_image_current_value(provider, alias, meta)
                        lines.append(f"• <code>{alias}</code>: {self._gcfg_format_value(meta, value)}")
                    return await self._ui_answer(message, "\n".join(lines))
            field_alias = self._gcfg_image_field_alias(parts[2])
            meta = fields.get(field_alias)
            if not meta:
                return await self._ui_answer(
                    message,
                    "⚠️ <b>Неизвестное поле.</b>\n"
                    f"Доступно: <code>{utils.escape_html(', '.join(fields.keys()))}</code>",
                )
            if len(parts) == 3:
                value = self._gcfg_image_current_value(provider, field_alias, meta)
                return await self._ui_answer(
                    message,
                    f"ℹ️ <b>{utils.escape_html(meta['label'])}:</b> {self._gcfg_format_value(meta, value)}\n"
                    f"<code>.gcfg image {provider} {field_alias} value</code>",
                )
            raw_value = parts[3]
            try:
                self._gcfg_apply_image_field(provider, field_alias, meta, raw_value)
            except ValueError:
                if meta.get("type") == "choice":
                    return await self._ui_answer(
                        message,
                        f"⚠️ Ожидается одно из: <code>{utils.escape_html(', '.join(meta.get('choices') or []))}</code>",
                    )
                return await self._ui_answer(message, "⚠️ Неверное значение.")
            except Exception as e:
                return await self._ui_answer(message, f"❌ <b>Ошибка:</b> <code>{utils.escape_html(str(e))}</code>")
            value = self._gcfg_image_current_value(provider, field_alias, meta)
            return await self._ui_answer(
                message,
                f"✅ <b>Image / {utils.escape_html(self._image_provider_specs().get(provider, {}).get('label', provider))} / {utils.escape_html(meta['label'])}:</b> "
                f"{self._gcfg_format_value(meta, value)}",
            )

        parts = args.split(maxsplit=2)
        target_token = parts[0].strip().lower()
        if target_token == "provider" and len(parts) >= 2:
            parts = ["global", "provider", " ".join(parts[1:]).strip()]
            target_token = "global"
        if target_token in {"cli", "agents"}:
            sub = self._normalize_provider_name(parts[1]) if len(parts) >= 2 else ""
            if sub in self.CLI_PROVIDERS:
                text, btns = self._gcfg_cli_provider_view(sub)
            else:
                text, btns = self._gcfg_cli_home_view()
            try:
                return await self._panel_form(text=text, message=message, reply_markup=btns)
            except Exception:
                return await self._ui_answer(message, text)
        scope = "global" if target_token in {"global", "core", "main"} else "provider"
        provider = None if scope == "global" else self._normalize_provider_name(target_token)
        if scope == "provider" and provider not in self.PROVIDER_SPECS and provider not in self.CLI_PROVIDERS:
            provider = None
        if scope == "provider" and not provider:
            return await self._ui_answer(
                message,
                "⚠️ <b>Неизвестная цель.</b>\n"
                "Используйте <code>.gcfg global</code>, <code>.gcfg cli</code> или <code>.gcfg openai</code>.",
            )

        fields = self._gcfg_global_fields() if scope == "global" else self._gcfg_provider_fields(provider)
        title = "Global settings" if scope == "global" else f"{self._provider_label(provider)} settings"
        if len(parts) == 1:
            if scope == "provider":
                text, btns = self._gcfg_provider_view(provider)
                try:
                    return await self._panel_form(text=text, message=message, reply_markup=btns)
                except Exception:
                    pass
            elif scope == "global":
                text, btns = self._gcfg_global_home_view()
                try:
                    return await self._panel_form(text=text, message=message, reply_markup=btns)
                except Exception:
                    pass
            lines = [f"⚙️ <b>{utils.escape_html(title)}</b>"]
            for alias, meta in fields.items():
                value = self._gcfg_current_value(scope, provider, alias, meta)
                lines.append(f"• <code>{alias}</code>: {self._gcfg_format_value(meta, value)}")
            return await self._ui_answer(message, "\n".join(lines))

        field_alias = self._gcfg_field_alias(parts[1])
        meta = fields.get(field_alias)
        if not meta:
            return await self._ui_answer(
                message,
                "⚠️ <b>Неизвестное поле.</b>\n"
                f"Доступно: <code>{utils.escape_html(', '.join(fields.keys()))}</code>",
            )

        if len(parts) == 2:
            if meta.get("type") == "bool":
                new_value = not bool(self._gcfg_current_value(scope, provider, field_alias, meta))
                self._gcfg_apply_field(scope, provider, field_alias, meta, "on" if new_value else "off")
                value = self._gcfg_current_value(scope, provider, field_alias, meta)
                return await self._ui_answer(
                    message,
                    f"✅ <b>{utils.escape_html(meta['label'])}:</b> {self._gcfg_format_value(meta, value)}",
                )
            value = self._gcfg_current_value(scope, provider, field_alias, meta)
            target_name = "global" if scope == "global" else provider
            return await self._ui_answer(
                message,
                f"ℹ️ <b>{utils.escape_html(meta['label'])}:</b> {self._gcfg_format_value(meta, value)}\n"
                f"<code>.gcfg {utils.escape_html(target_name)} {field_alias} value</code>",
            )

        raw_value = parts[2]
        if meta.get("type") == "model" and raw_value.strip().lower() in {"--s", "--list", "-s", "list"}:
            status_msg = await self._ui_answer(message, self.strings["processing"])
            try:
                await self._show_provider_model_catalog(status_msg, provider)
            except Exception as e:
                await self._ui_answer(status_msg, self.strings["model_catalog_error"].format(utils.escape_html(str(e))))
            return
        try:
            self._gcfg_apply_field(scope, provider, field_alias, meta, raw_value)
        except ValueError:
            if meta.get("type") == "bool":
                return await self._ui_answer(message, "⚠️ Ожидается <code>on/off</code>.")
            if meta.get("type") == "choice":
                return await self._ui_answer(
                    message,
                    f"⚠️ Ожидается одно из: <code>{utils.escape_html(', '.join(meta.get('choices') or []))}</code>",
                )
            return await self._ui_answer(message, "⚠️ Неверное значение.")
        except Exception as e:
            return await self._ui_answer(message, f"❌ <b>Ошибка:</b> <code>{utils.escape_html(str(e))}</code>")
        value = self._gcfg_current_value(scope, provider, field_alias, meta)
        target_name = "global" if scope == "global" else self._provider_label(provider)
        await self._ui_answer(
            message,
            f"✅ <b>{utils.escape_html(target_name)} / {utils.escape_html(meta['label'])}:</b> "
            f"{self._gcfg_format_value(meta, value)}",
        )

    async def _gprovider_cb(self, call: InlineCall, provider: str):
        prev = self._normalize_provider_name()
        current_model = str(self.config.get("model_name") or "").strip()
        try:
            restored = self._switch_provider(provider)
        except Exception as e:
            return await call.answer(f"Не удалось переключить: {str(e)[:150]}", show_alert=True)
        logger.info("Provider switch: %s → %s (model: %s → %s)", prev, self._normalize_provider_name(provider), current_model, restored)
        await self._panel_edit(call, self._provider_switch_text(), self._provider_switch_buttons())

    async def gprofile(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip().lower()
        provider = self._normalize_provider_name()
        if not args:
            effective = self._resolve_effective_model(provider, self.config.get("model_name"), [], "")
            lines = [
                "🧭 <b>Профиль авто-модели</b>",
                f"• <b>Текущий:</b> <code>{utils.escape_html(str(self.config.get('model_profile') or 'manual'))}</code>",
                f"• <b>Auto:</b> <code>{'on' if self.config.get('auto_model', False) else 'off'}</code>",
                f"• <b>Провайдер:</b> <code>{self._provider_label(provider)}</code>",
                f"• <b>Сейчас выберет:</b> <code>{utils.escape_html(effective)}</code>",
                "",
                self.strings["gprofile_usage"],
            ]
            return await self._ui_answer(message, "\n".join(lines))
        if args not in MODEL_PROFILE_CHOICES:
            return await self._ui_answer(message, self.strings["gprofile_usage"])
        self.config["model_profile"] = args
        self.config["auto_model"] = args != "manual"
        self.db.set(self.strings["name"], DB_AUTO_MODEL_OPTIN_KEY, args != "manual")
        effective = self._resolve_effective_model(provider, self.config.get("model_name"), [], "")
        await self._ui_answer(message, self.strings["gprofile_set"].format(utils.escape_html(args), utils.escape_html(effective)))

    async def gthink(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip().lower()
        if not args:
            model = self._resolve_effective_model("google", self.config.get("model_name"), [], "")
            cfg = self._gemini_thinking_config(model)
            state = str(self.config.get("thinking_effort") or "default")
            thoughts = "on" if self.config.get("show_thought_summaries", False) else "off"
            configured = "on" if cfg is not None else "default"
            return await self._ui_answer(
                message,
                "🧠 <b>Gemini thinking</b>\n"
                f"• <b>Effort:</b> <code>{utils.escape_html(state)}</code>\n"
                f"• <b>Thought summaries:</b> <code>{thoughts}</code>\n"
                f"• <b>Модель:</b> <code>{utils.escape_html(model)}</code>\n"
                f"• <b>Config:</b> <code>{configured}</code>\n\n"
                + self.strings["gthink_usage"],
            )
        if args not in GEMINI_THINKING_CHOICES:
            return await self._ui_answer(message, self.strings["gthink_usage"])
        self.config["thinking_effort"] = args
        await self._ui_answer(message, self.strings["gthink_set"].format(utils.escape_html(args)))

    async def gtools(self, message: Message, raw_args: str = None):
        args = (raw_args if raw_args is not None else utils.get_args_raw(message)).strip().lower().split()
        key_map = {
            "search": "google_search",
            "grounding": "google_search",
            "url": "google_url_context",
            "urls": "google_url_context",
            "context": "google_url_context",
            "code": "google_code_execution",
            "python": "google_code_execution",
            "execution": "google_code_execution",
            "maps": "google_maps",
            "map": "google_maps",
            "geo": "google_maps",
            "thoughts": "show_thought_summaries",
            "thinking": "show_thought_summaries",
            "sources": "show_grounding_sources",
            "citations": "show_grounding_sources",
        }
        if not args:
            rows = [
                "🧰 <b>Gemini tools</b>",
                f"• Google Search: <code>{'on' if self.config.get('google_search') else 'off'}</code>",
                f"• URL Context: <code>{'on' if self.config.get('google_url_context') else 'off'}</code>",
                f"• Code Execution: <code>{'on' if self.config.get('google_code_execution') else 'off'}</code>",
                f"• Google Maps: <code>{'on' if self.config.get('google_maps') else 'off'}</code>",
                f"• Thought summaries: <code>{'on' if self.config.get('show_thought_summaries') else 'off'}</code>",
                f"• Sources: <code>{'on' if self.config.get('show_grounding_sources') else 'off'}</code>",
                "",
                self.strings["gtools_usage"],
            ]
            return await self._ui_answer(message, "\n".join(rows))
        if len(args) != 2 or args[0] not in key_map or args[1] not in {"on", "off", "true", "false", "1", "0"}:
            return await self._ui_answer(message, self.strings["gtools_usage"])
        cfg_key = key_map[args[0]]
        enabled = args[1] in {"on", "true", "1"}
        self.config[cfg_key] = enabled
        await self._ui_answer(
            message,
            f"✅ <b>{utils.escape_html(cfg_key)}</b>: <code>{'on' if enabled else 'off'}</code>",
        )
