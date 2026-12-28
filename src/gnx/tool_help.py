"""Инструкция внутри .ggen mcp: как сделать свой тул, с проверенными примерами."""

from __future__ import annotations

import html
import json

_EXAMPLES = (
    ("Погода (http). Город модель передаст в query.",
     "weather | http | Погода: название города в query | https://wttr.in/{query}?format=3"),
    ("Счётчик слов (python).",
     'words | python | Считает слова в тексте query | result = len(str(args.get("query", "")).split())'),
    ("Ваш Telegram ID (telethon).",
     "my_id | telethon | Telegram ID владельца | result = (await client.get_me()).id"),
    ("Место на диске (shell).",
     "disk | shell | Свободное место на диске сервера | df -h /"),
    ("Заметка в Избранное (macro).",
     'note | macro | Сохраняет текст query в Избранное | [{"action": "telegram_send", "target": "me", "text": "{query}"}]'),
)

AI_PROMPT = """Напиши тул для команды ggen mcp import. Он должен: (опишите здесь)
Ответь только одним блоком JSON с полями:
name - латиницей;
kind - http, python, telethon, shell или macro;
description - одно предложение, когда его вызывать;
inputSchema - JSON Schema с аргументами;
handler:
 для http {"method", "url", "headers", "body"}, аргументы пишутся как {имя};
 для python и telethon {"code"}: аргументы в словаре args, ответ положи в result, в telethon есть client и chat_id;
 для shell {"command"}, аргументы как {имя};
 для macro {"steps": [{"action": ...}]}."""


def add_examples(prefix: str = ".") -> list:
    return [f"{prefix}ggen mcp add {body}" for _, body in _EXAMPLES]


def import_example() -> dict:
    return {"name": "weather_check", "kind": "http", "description": "Погода по названию города (query)",
            "handler": {"method": "GET", "url": "https://wttr.in/{query}?format=3"}}


def file_example() -> dict:
    return {
        "name": "to_fahrenheit",
        "kind": "python",
        "description": "Переводит градусы Цельсия в Фаренгейты",
        "inputSchema": {"type": "object",
                        "properties": {"celsius": {"type": "number", "description": "температура в Цельсиях"}},
                        "required": ["celsius"]},
        "handler": {"code": "result = float(args['celsius']) * 9 / 5 + 32"},
    }


def pages(prefix: str = ".") -> list:
    def esc(text: str) -> str:
        return html.escape(text, quote=False)

    p = esc(prefix)

    def block(text: str) -> str:
        return f"<pre>{esc(text)}</pre>"

    total = 4

    def title(number: int, name: str) -> str:
        return f"❓ <b>{name}</b> ({number}/{total})\n"

    basics = [
        title(1, "Как сделать свой тул"),
        "Тул - это действие, которое модель может вызвать сама: узнать погоду, посчитать, выполнить команду. "
        "Описание тула читает модель и по нему решает, когда его звать.",
        "\n<b>Типы</b>",
        "• <code>http</code> - запрос на адрес в интернете",
        "• <code>python</code> - ваш код внутри бота",
        "• <code>telethon</code> - то же и ещё ваш аккаунт",
        "• <code>shell</code> - команда на сервере",
        "• <code>macro</code> - цепочка действий моста",
        "\n<b>Одной командой</b>",
        f"<code>{p}ggen mcp add имя | тип | что делает | адрес, код или команда</code>",
        "Бот покажет карточку тула, включится он после кнопки «Одобрить и включить». Аргумент у него один: query.",
        "Тулы с ключами и токенами добавляйте в Избранном: карточка показывает код прямо в чате.",
        "\n<b>Файлом или JSON</b>",
        f"<code>{p}ggen mcp import</code> - тул приходит выключенным и ждёт вашего одобрения.",
        "\n<b>Дальше</b>",
        "Модель видит тул как custom.имя и перед запуском спрашивает кнопкой (кроме YOLO).",
        f"<code>{p}ggen mcp edit</code> · <code>{p}ggen mcp toggle</code> · <code>{p}ggen mcp del</code> · "
        f"<code>{p}ggen mcp export</code>",
    ]

    commands = [title(2, "Готовые примеры"), "Нажмите на блок, чтобы скопировать, и отправьте в любой чат, "
                "например в Избранное. Потом нажмите «Одобрить и включить»."]
    for (about, _), command in zip(_EXAMPLES, add_examples(prefix)):
        commands += [f"\n{about}", block(command)]

    arguments = [
        title(3, "Импорт и свои аргументы"),
        "Проверить экран одобрения: отправьте это, тул придёт выключенным.",
        block(f"{prefix}ggen mcp import " + json.dumps(import_example(), ensure_ascii=False)),
        "\nСвои аргументы задаются в <code>inputSchema</code>. Сохраните в файл .json и ответьте на него "
        f"<code>{p}ggen mcp import</code>, или вставьте JSON после команды.",
        block(json.dumps(file_example(), ensure_ascii=False, indent=2)),
        "\n<b>В python и telethon:</b> аргументы в <code>args</code>, ответ в <code>result</code> или через "
        "<code>print</code>. В telethon ещё есть <code>client</code> и <code>chat_id</code>.",
        "<b>В http и shell:</b> аргумент пишется как <code>{имя}</code>, значение подставляется как данные.",
    ]

    ask = [
        title(4, "Пусть напишет модель"),
        f"Скопируйте, допишите задачу и отправьте модели (<code>{p}g</code>):",
        block(AI_PROMPT),
        f"\nJSON из ответа отправьте так: <code>{p}ggen mcp import</code> и вставка после пробела. Перед одобрением "
        "прочитайте код: модель тоже ошибается, а тул может всё, что может бот.",
        "\nДлинный код, а также код с двойными подчёркиваниями, звёздочками или обратными кавычками "
        "присылайте файлом: в сообщении Telegram превращает их в оформление, и символы пропадают.",
    ]
    return ["\n".join(page) for page in (basics, commands, arguments, ask)]
