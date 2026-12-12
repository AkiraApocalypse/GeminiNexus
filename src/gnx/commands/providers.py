""".gproviders и .gauth."""

import contextlib
from heroku import loader, utils
from heroku.inline.types import InlineCall
from herokutl.tl.types import Message
from ..base import PRIVACY_CLI_PROVIDERS


class CommandsProvidersMixin:
    async def gproviders(self, message: Message, raw_args: str = ""):
        current = self._normalize_provider_name()
        rows = ["🧩 <b>Провайдеры Gemini-модуля</b>", ""]
        for provider in list(self.CORE_PROVIDER_ORDER) + list(self.EXTRA_PROVIDER_ORDER):
            spec = self._provider_spec(provider)
            keys_count = len(self.api_keys) if provider == "google" else len(self._get_provider_keys(provider))
            model = self._resolve_effective_model(provider, self._saved_provider_model(provider) or self.config.get("model_name"), [], "")
            caps = ", ".join(spec.get("capabilities", ())[:6])
            marker = "✓" if provider == current else "•"
            docs = spec.get("docs_url") or ""
            docs_line = f"\n  📚 <a href=\"{utils.escape_html(docs)}\">docs</a>" if docs else ""
            rows.append(
                f"{marker} <b>{self._provider_label(provider)}</b> · keys <code>{keys_count}</code>\n"
                f"  🧠 <code>{utils.escape_html(model)}</code>\n"
                f"  ⚙️ <i>{utils.escape_html(caps)}</i>{docs_line}"
            )
        await self._ui_answer(message, "\n\n".join(rows))

    @loader.command()
    async def gauth(self, message: Message):
        '''[provider] | image [provider] - Быстро переключить text/image провайдера или открыть меню.'''
        args = (utils.get_args_raw(message) or "").strip()
        if args:
            parts = args.split(maxsplit=1)
            if parts[0].lower() == "image":
                if len(parts) == 1:
                    current = self._current_image_provider()
                    lines = [
                        f"{self._ui_icon('paint', '🎨')} <b>Генерация картинок</b>",
                        f"Active: <code>{utils.escape_html(self._image_provider_specs().get(current, {}).get('label', current))}</code>",
                    ]
                    btns = []
                    row = []
                    for provider_name, spec in self._image_provider_specs().items():
                        prefix = "✓ " if provider_name == current else ""
                        row.append({
                            "text": f"{prefix}{spec['label']}",
                            **self._provider_button_icon(provider_name),
                            "callback": self._gauth_image_cb,
                            "args": (provider_name, False),
                        })
                        if len(row) == 2:
                            btns.append(row)
                            row = []
                    if row:
                        btns.append(row)
                    themed_img_txt = self._apply_ui_theme_text("\n".join(lines), promote_leading=True)
                    try:
                        return await self.inline.form(text=themed_img_txt, message=message, reply_markup=self._theme_buttons(btns))
                    except Exception:
                        return await self._ui_answer(message, themed_img_txt)
                image_provider = self._normalize_image_provider_name(parts[1])
                if not image_provider:
                    return await self._ui_answer(message, "⚠️ <b>Неизвестный image provider.</b>\nОткройте меню: <code>.gauth image</code>")
                self._set_image_provider(image_provider)
                return await self._ui_answer(
                    message,
                    f"✅ <b>Картинки:</b> <code>{utils.escape_html(self._image_provider_specs().get(image_provider, {}).get('label', image_provider))}</code>\n"
                    f"🎨 <b>Model:</b> <code>{utils.escape_html(self._image_provider_model_name(image_provider))}</code>",
                )
            provider = self._normalize_provider_name(args)
            if not provider:
                return await self._ui_answer(
                    message,
                    "⚠️ <b>Неизвестный провайдер.</b>\n"
                    "Откройте меню: <code>.gauth</code>",
                )
            try:
                restored = self._switch_provider(provider)
            except Exception as e:
                return await self._ui_answer(message, f"❌ <b>Ошибка:</b> <code>{utils.escape_html(str(e))}</code>")
            note = self._provider_privacy_note(provider)
            return await self._ui_answer(
                message,
                f"✅ <b>Провайдер:</b> <code>{utils.escape_html(self._provider_label(provider))}</code>\n"
                f"🧠 <b>Модель:</b> <code>{utils.escape_html(restored)}</code>"
                + (f"\n\n<b>{utils.escape_html(note)}</b>" if note else ""),
            )

        text, btns = self._gauth_home_view(themed=False)
        await self._open_fast_panel(message, text, btns)

    def _gauth_home_view(self, themed: bool = True):
        current = self._normalize_provider_name()
        image_current = self._current_image_provider()
        btns = []
        row = []
        for provider in list(self.CORE_PROVIDER_ORDER) + list(self.EXTRA_PROVIDER_ORDER):
            prefix = "✓ " if provider == current else ""
            row.append({
                "text": f"{prefix}{self._provider_label(provider)}",
                **self._provider_button_icon(provider),
                "callback": self._gauth_cb,
                "args": (provider,),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.extend(self._cli_auth_buttons("gauth"))
        btns.append([{
            "text": f"🎨 Картинки: {self._image_provider_specs().get(image_current, {}).get('label', image_current)}",
            "callback": self._gauth_image_home_cb,
        }])
        text = (
            f"{self._ui_icon('keys', '🔑')} <b>Провайдер:</b> <code>{utils.escape_html(self._provider_label(current))}</code>\n"
            f"{self._ui_icon('paint', '🎨')} <b>Картинки:</b> <code>{utils.escape_html(self._image_provider_specs().get(image_current, {}).get('label', image_current))}</code>\n"
            "<i>Вход agy / Claude / Codex - кнопки ниже: подписка или API-ключ.</i>"
        )
        if not themed:
            return text, btns
        return self._apply_ui_theme_text(text, promote_leading=True), self._theme_buttons(btns)

    def _provider_privacy_note(self, provider: str) -> str:
        provider = self._normalize_provider_name(provider)
        if provider not in PRIVACY_CLI_PROVIDERS:
            return ""
        if provider == "gh_copilot":
            return self._PRIVACY_NOTE_COPILOT
        return self._PRIVACY_NOTE.format(name=self._cli_label(provider))

    async def _gauth_cb(self, call: InlineCall, provider: str, reopen_menu: bool = False):
        provider = self._normalize_provider_name(provider)
        if not provider:
            return await self._ui_edit(call, "⚠️ Unknown provider.", reply_markup=None)
        try:
            restored = self._switch_provider(provider)
        except Exception as e:
            return await call.answer(f"Не удалось переключить: {str(e)[:150]}", show_alert=True)
        note = self._provider_privacy_note(provider)
        if reopen_menu:
            text, btns = self._gcfg_provider_view(provider)
            await self._panel_edit(call, text, btns)
            if note:
                with contextlib.suppress(Exception):
                    await call.answer(note, show_alert=True)
            return
        await self._ui_edit(
            call,
            f"✅ Провайдер: <code>{utils.escape_html(self._provider_label(provider))}</code>\n"
            f"🧠 <code>{utils.escape_html(restored)}</code>"
            + (f"\n\n<b>{utils.escape_html(note)}</b>" if note else ""),
            reply_markup=None,
        )

    async def _gauth_image_home_cb(self, call: InlineCall):
        current = self._current_image_provider()
        lines = [
            f"{self._ui_icon('paint', '🎨')} <b>Генерация картинок</b>",
            f"Active: <code>{utils.escape_html(self._image_provider_specs().get(current, {}).get('label', current))}</code>",
        ]
        btns = []
        row = []
        for provider, spec in self._image_provider_specs().items():
            prefix = "✓ " if provider == current else ""
            row.append({
                "text": f"{prefix}{spec['label']}",
                **self._provider_button_icon(provider),
                "callback": self._gauth_image_cb,
                "args": (provider, False),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.append([{"text": "⬅️ Назад", "callback": self._gauth_back_cb}])
        await self._ui_edit(call, "\n".join(lines), reply_markup=btns)

    async def _gauth_back_cb(self, call: InlineCall):
        current = self._normalize_provider_name()
        image_current = self._current_image_provider()
        btns = []
        row = []
        for provider in list(self.CORE_PROVIDER_ORDER) + list(self.EXTRA_PROVIDER_ORDER):
            prefix = "✓ " if provider == current else ""
            row.append({
                "text": f"{prefix}{self._provider_label(provider)}",
                **self._provider_button_icon(provider),
                "callback": self._gauth_cb,
                "args": (provider,),
            })
            if len(row) == 2:
                btns.append(row)
                row = []
        if row:
            btns.append(row)
        btns.append([{
            "text": f"🎨 Картинки: {self._image_provider_specs().get(image_current, {}).get('label', image_current)}",
            "callback": self._gauth_image_home_cb,
        }])
        await self._ui_edit(
            call,
            (
                f"{self._ui_icon('keys', '🔑')} <b>Провайдер:</b> <code>{utils.escape_html(self._provider_label(current))}</code>\n"
                f"{self._ui_icon('paint', '🎨')} <b>Картинки:</b> <code>{utils.escape_html(self._image_provider_specs().get(image_current, {}).get('label', image_current))}</code>"
            ),
            reply_markup=btns,
        )

    async def _gauth_image_cb(self, call: InlineCall, method: str, reopen_menu: bool = False):
        method = self._normalize_image_provider_name(method)
        if not method:
            return await self._ui_edit(call, "⚠️ Unknown image provider.", reply_markup=None)
        self._set_image_provider(method)
        if reopen_menu:
            text, btns = self._gcfg_image_provider_view(method)
            return await self._panel_edit(call, text, btns)
        await self._ui_edit(
            call,
            f"✅ Image provider changed to: <code>{utils.escape_html(self._image_provider_specs().get(method, {}).get('label', method))}</code>\n"
            f"🎨 <code>{utils.escape_html(self._image_provider_model_name(method))}</code>",
            reply_markup=None,
        )
