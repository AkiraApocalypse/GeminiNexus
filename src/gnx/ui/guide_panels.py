"""The built-in instruction and the three-step first setup. A command in the texts must exist: a test reads them."""

from __future__ import annotations

import pytz
from heroku import utils
from heroku.inline.types import InlineCall

_GUIDE_PAGES = {
    "ask": ("💬 Как спрашивать", (
        "<code>.g вопрос</code> - спросить модель.",
        "Ответь этой командой на сообщение - модель увидит его текст, фото, голосовое, видео или файл.",
        "<code>.gask вопрос</code> - спросить без записи в память.",
        "<code>.gans ответ</code> - ответить, если модель сама задала вопрос и ждёт.",
        "<code>.gstop</code> - остановить то, что выполняется.",
        "<code>.gsh</code> - карта всех команд.",
    )),
    "model": ("🔑 Модель и ключ", (
        "Проще всего - бесплатный ключ Gemini: aistudio.google.com/apikey → Create API key.",
        "<code>.gcfg</code> - настройки: открой Gemini и вставь ключ кнопкой.",
        "<code>.gsubs</code> - если есть подписка Antigravity, Claude или Codex.",
        "<code>.gauth</code> - быстро сменить провайдера.",
        "Подписки работают через CLI-агентов, а они берут около 400 МБ памяти на запрос: на слабом сервере лучше ключ.",
    )),
    "telegram": ("🌉 Доступ к Telegram", (
        "Модель по твоей просьбе ищет и читает сообщения, а если разрешить - пишет и управляет чатами.",
        "По умолчанию выключен. Включить: «Настроить за 3 шага» или «Расширенные настройки».",
        "",
        "Примеры:",
        "<code>.g что обсуждали в этом чате сегодня?</code>",
        "<code>.g найди, где мне присылали адрес</code>",
        "<code>.g напиши в Избранное список дел из этого чата</code> (нужно разрешение писать)",
        "",
        "Перед заметными и опасными действиями модуль спросит кнопкой (если у подписки не включён YOLO: он снимает "
        "вопросы). Если просьбу можно понять по-разному, модель переспросит.",
    )),
    "memory": ("💾 Память", (
        "Обычно в каждом чате своя память разговора.",
        "<code>.gmem show</code> - посмотреть.",
        "<code>.gmem del</code> - убрать последний вопрос с ответом.",
        "<code>.gmem clear</code> - забыть разговор этого чата.",
        "<code>.gmem reset</code> - забыть всё во всех чатах.",
        "<code>.gwindow on</code> - помнить только последние сообщения: дешевле и быстрее.",
        "<code>.gnotes add текст</code> - постоянная заметка, которую модель всегда видит.",
        "<code>.gprompt текст</code> - задать характер и правила ответов.",
    )),
    "tools": ("🧰 Что ещё умеет", (
        "<code>.gimg описание</code> - нарисовать или изменить картинку.",
        "<code>.gmusic описание</code> - музыка (ключ Gemini).",
        "<code>.gresearch тема</code> - долгое подробное исследование (ключ Gemini).",
        "<code>.gch 100 о чём спорили?</code> - разбор последних сообщений чата.",
        "<code>.gorch</code> - несколько моделей работают вместе.",
        "<code>.gauto on</code> - автоответ: отвечает людям от твоего имени, включай осторожно.",
        "<code>.gmcp</code> - свои инструменты.",
    )),
    "problems": ("🩺 Если не работает", (
        "<code>.gdoctor</code> - проверит ключи, CLI-агентов и окружение.",
        "Ошибка модели или пустой ответ - выбери другую модель в настройках.",
        "<code>.gstop all</code> - если запрос завис.",
        "<code>.gsubs</code> - если подписка не отвечает: проверь вход и лимиты.",
        "Бот сам перезапускается на слабом сервере - <code>.gcfg</code> → Общие → «Память» → лёгкий.",
    )),
    "safety": ("🔒 Что видит ИИ", (
        "Провайдеру уходят: твой вопрос, приложенные файлы, история разговора, заметки и то, что модель прочитала "
        "в Telegram.",
        "Ключи и сессию аккаунта модуль в чат не выводит.",
        "С Telegram модель работает только по твоим командам; опасное - по кнопке.",
        "Выполнение Python (eval) и автоответ выключены, пока ты не включишь их сам.",
        "CLI-агентам папка бота закрыта, где это позволяет ядро Linux («Изоляция файлов»).",
    )),
}

_SETUP_ZONES = (
    ("Калининград", "Europe/Kaliningrad"), ("Москва", "Europe/Moscow"), ("Самара", "Europe/Samara"),
    ("Екатеринбург", "Asia/Yekaterinburg"), ("Омск", "Asia/Omsk"), ("Красноярск", "Asia/Krasnoyarsk"),
    ("Иркутск", "Asia/Irkutsk"), ("Владивосток", "Asia/Vladivostok"), ("Киев", "Europe/Kyiv"),
    ("Алматы", "Asia/Almaty"),
)


class GuideMixin:
    def _guide_pages(self) -> tuple:
        return tuple(_GUIDE_PAGES)

    def _setup_entry_row(self) -> list:
        return [
            {"text": "🚀 Настроить за 3 шага", "callback": self._setup_cb, "args": ("access",)},
            {"text": "❓ Инструкция", "callback": self._guide_cb, "args": ("",)},
        ]

    def _guide_view(self, page: str = ""):
        close = {"text": "❌ Закрыть", "callback": self._gcfg_close_cb}
        if page not in _GUIDE_PAGES:
            text = "\n".join((
                "❓ <b>Инструкция</b>",
                "Начать просто: подключи модель и напиши <code>.g привет</code>.",
                "Доступ к Telegram открывается отдельно, по желанию.",
                "Выбери раздел.",
            ))
            btns = [{"text": title, "callback": self._guide_cb, "args": (key,)}
                    for key, (title, _lines) in _GUIDE_PAGES.items()]
            rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
            rows += [[self._setup_entry_row()[0]], [{"text": "⚙️ Настройки", "callback": self._gcfg_home_cb}, close]]
            return text, rows
        title, lines = _GUIDE_PAGES[page]
        keys = list(_GUIDE_PAGES)
        after = keys[(keys.index(page) + 1) % len(keys)]
        icon, name = _GUIDE_PAGES[after][0].split(" ", 1)
        rows = [
            [{"text": f"{icon} Дальше: {name}", "callback": self._guide_cb, "args": (after,)}],
            [{"text": "⬅️ Все разделы", "callback": self._guide_cb, "args": ("",)}, close],
        ]
        return "\n".join((f"<b>{title}</b>", "", *lines)), rows

    async def _guide_cb(self, call: InlineCall, page: str = ""):
        await self._adv_show(call, self._guide_view(page))

    def _connected_view(self, provider_label: str, check: str, model: str):
        text = "\n".join((
            f"✅ <b>Готово:</b> {utils.escape_html(provider_label)}, {check}.",
            f"🧠 Модель: <code>{utils.escape_html(model)}</code>",
            "",
            "Спроси что-нибудь: <code>.g привет</code>. Или сначала настрой под себя - это минута.",
        ))
        return text, [self._setup_entry_row(), [{"text": "❌ Закрыть", "callback": self._gcfg_close_cb}]]

    def _setup_view(self, step: str, notice: str = ""):
        def choice(text, value):
            return {"text": text, "callback": self._setup_choose_cb, "args": (step, value)}

        close = {"text": "❌ Закрыть", "callback": self._gcfg_close_cb}
        if step == "access":
            lines = [
                "🌉 <b>Шаг 1 из 3. Доступ к Telegram</b>",
                "Можно ли модели по твоей просьбе работать с твоим Telegram?",
                "• <b>Не нужен</b> - только отвечает на вопросы.",
                "• <b>Только читать</b> - ищет и читает чаты. Прочитанное уходит провайдеру ИИ.",
                "• <b>Читать и действовать</b> - ещё пишет и управляет; перед заметными и опасными действиями спросит "
                "кнопкой (если у подписки не включён YOLO: он снимает вопросы).",
            ]
            rows = [[choice("🚫 Не нужен", "off"), choice("👁 Только читать", "lookup")],
                    [choice("✏️ Читать и действовать", "full")]]
        elif step == "memory":
            lines = [
                "💾 <b>Шаг 2 из 3. Память</b>",
                "• <b>Своя в каждом чате</b> - разговоры не смешиваются.",
                "• <b>Одна на все чаты</b> - помнит всё везде; сказанное в одном чате может всплыть в другом.",
            ]
            rows = [[choice("💬 Своя в каждом чате", "chat"), choice("🌐 Одна на все чаты", "global")]]
        elif step == "timezone":
            lines = [
                "⏱ <b>Шаг 3 из 3. Часовой пояс</b>",
                "Чтобы модель знала, который у тебя час.",
                f"Сейчас: <code>{utils.escape_html(str(self.config['timezone']))}</code>",
            ]
            btns = [choice(city, zone) for city, zone in _SETUP_ZONES]
            rows = [btns[i:i + 2] for i in range(0, len(btns), 2)]
            rows.append([
                {"text": "✏️ Другой", "input": "Например Europe/Minsk", "handler": self._setup_zone_input},
                choice("✅ Оставить как есть", ""),
            ])
        else:
            lines = ["✅ <b>Настроено</b>", "Спроси что-нибудь: <code>.g привет</code>.",
                     "Всё это можно поменять в настройках."]
            rows = [[self._setup_entry_row()[1], {"text": "⚙️ Все настройки", "callback": self._gcfg_home_cb}]]
        rows.append([close])
        if notice:
            lines += ["", notice]
        return "\n".join(lines), rows

    async def _setup_cb(self, call: InlineCall, step: str = "access"):
        await self._adv_show(call, self._setup_view(step))

    async def _setup_choose_cb(self, call: InlineCall, step: str, value: str):
        if step == "access":
            self.config["bridge_enabled"] = value != "off"
            if value != "off":
                self.config["bridge_mode"] = value
                self.config["bridge_confirm_threshold"] = "medium"
                self.config["api_yolo"] = False
            return await self._setup_cb(call, "memory")
        if step == "memory":
            self.config["global_memory"] = value == "global"
            return await self._setup_cb(call, "timezone")
        if value:
            self.config["timezone"] = value
        await self._setup_cb(call, "done")

    async def _setup_zone_input(self, call: InlineCall, query: str = None, *args, **kwargs):
        zone = str(query or "").strip()
        if zone in pytz.all_timezones_set:
            self.config["timezone"] = zone
            return await self._setup_cb(call, "done")
        await self._adv_show(call, self._setup_view(
            "timezone", f"⚠️ Такого пояса нет: <code>{utils.escape_html(zone[:60])}</code>. Пример: Europe/Minsk."))
