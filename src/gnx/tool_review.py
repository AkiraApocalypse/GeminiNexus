"""Что владелец видит перед одобрением своего тула: весь код и что он трогает."""

from __future__ import annotations

import ast
import json
import re
from urllib.parse import urlsplit

from nexus_mcp_tools import INVISIBLE_CHARS, code_as_read, mark_invisible

NETWORK_MODULES = frozenset({"aiohttp", "requests", "httpx", "urllib", "urllib3", "socket", "smtplib", "ftplib",
                             "websockets", "websocket", "http", "telnetlib", "paramiko", "asyncssh"})
PROCESS_MODULES = frozenset({"subprocess", "pty"})
SENSITIVE_NAMES = (".session", "config-", "database.db", ".env", ".ssh", "id_rsa", "authorized_keys", "/etc/",
                   ".claude", ".codex", ".gemini", ".aws")
_PROCESS_CALL = re.compile(r"^(subprocess\.|os\.(system|popen|exec|spawn|posix_spawn)|asyncio\.create_subprocess|pty\.)")
_FILE_CALL = re.compile(r"^((io\.)?open$|shutil\.|os\.(remove|unlink|rmdir|rename|replace|listdir|walk|scandir|chmod|"
                        r"chown|makedirs|mkdir|open)$)")
_FILE_METHODS = frozenset({"open", "read_text", "read_bytes", "write_text", "write_bytes", "unlink", "rmtree",
                           "iterdir", "rglob"})
_DYNAMIC_NAMES = frozenset({"__builtins__", "__subclasses__", "__globals__"})
_DYNAMIC_CALL = re.compile(r"^(exec|eval|compile|__import__|importlib\.import_module|bytes\.fromhex|codecs\.decode|"
                           r"marshal\.loads|pickle\.loads|zlib\.decompress|(base64\.)?(urlsafe_)?(standard_)?"
                           r"b(16|32|64|85)decode)$")
_URL = re.compile(r"\b(?:https?|wss?|ftp)://[^\s'\"<>`)]+", re.IGNORECASE)
_ENCODED = re.compile(r"^(?:[A-Za-z0-9+/=_\-]{120,}|(?:\\x[0-9a-fA-F]{2}){40,})$")
_WIDE = re.compile(r"\S[ \t]{30,}\S|^[ \t]{60,}\S|^.{200}", re.MULTILINE)


def _unique(items, limit: int = 8, room: int = 150) -> str:
    seen = list(dict.fromkeys(mark_invisible(" ".join(str(item).split())) for item in items if item))
    shown = []
    for item in seen[:limit]:
        short = item if len(item) <= 48 else f"{item[:24]}...{item[-20:]}"
        if shown and len(", ".join(shown + [short])) > room:
            break
        shown.append(short)
    return ", ".join(shown) + (f" и ещё {len(seen) - len(shown)}" if len(seen) > len(shown) else "")


def _hosts(texts) -> list:
    found = []
    for text in texts:
        for url in _URL.findall(str(text)):
            try:
                host = urlsplit(url).hostname or ""
            except ValueError:
                host = ""
            found.append("адрес собирается из переменных" if not host or "{" in host else host)
    return found


def _dotted(node, depth: int = 12) -> str:
    parts = []
    while isinstance(node, ast.Attribute) and len(parts) < depth:
        parts.append(node.attr)
        node = node.value
    parts.append(node.id if isinstance(node, ast.Name) else "?")
    return ".".join(reversed(parts))


def _imported_names(tree) -> dict:
    names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update({alias.asname: alias.name for alias in node.names if alias.asname})
        elif isinstance(node, ast.ImportFrom) and node.module:
            names.update({alias.asname or alias.name: f"{node.module}.{alias.name}" for alias in node.names})
    return names


def _python_signs(code: str) -> list:
    wrapped = "async def tool():\n" + "\n".join(f"    {line}" for line in code.splitlines()) + "\n    pass"
    try:
        tree = ast.parse(wrapped)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return ["• Код не разбирается Python - проверьте его вручную."]
    texts, imports, files, processes, dynamic, environment, telegram = [], [], [], [], [], [], []
    names = _imported_names(tree)

    def full(node) -> str:
        head, dot, rest = _dotted(node).partition(".")
        return names.get(head, head) + dot + rest
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports += [alias.name.split(".")[0] for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            imports.append((node.module or "").split(".")[0])
            telegram += [alias.name for alias in node.names if alias.name == "StringSession"]
        elif isinstance(node, ast.JoinedStr):
            texts.append("".join(str(p.value) if isinstance(p, ast.Constant) else "{x}" for p in node.values))
        elif isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
            value = node.value if isinstance(node.value, str) else node.value.decode("latin-1")
            texts.append(value)
            if _ENCODED.match(value):
                dynamic.append("длинная закодированная строка")
        elif isinstance(node, ast.Attribute):
            name = full(node)
            if name == "os.environ":
                environment.append(name)
            if name.startswith("client.") or node.attr == "auth_key" or name.endswith("session.save"):
                telegram.append(name)
            if node.attr in _DYNAMIC_NAMES:
                dynamic.append(node.attr)
        elif isinstance(node, ast.Name):
            if node.id.endswith("Request") or node.id == "StringSession":
                telegram.append(node.id)
            if node.id in _DYNAMIC_NAMES:
                dynamic.append(node.id)
            if names.get(node.id) == "os.environ":
                environment.append("os.environ")
        if isinstance(node, ast.Call):
            name = full(node.func)
            if _PROCESS_CALL.match(name):
                processes.append(name)
            if _FILE_CALL.match(name) or (isinstance(node.func, ast.Attribute) and node.func.attr in _FILE_METHODS):
                files.append(name)
            if _DYNAMIC_CALL.match(name):
                dynamic.append(name)
            if name == "getattr" and len(node.args) > 1 and not isinstance(node.args[1], ast.Constant):
                dynamic.append("getattr с именем из переменной")
            if name in ("os.getenv", "getenv"):
                environment.append(name)
    network = _hosts(texts)
    libraries = [module for module in imports if module in NETWORK_MODULES]
    if libraries and not network:
        network = [f"{_unique(libraries)} (адреса в коде не видны)"]
    processes += [module for module in imports if module in PROCESS_MODULES and not processes]
    files += [mark for mark in SENSITIVE_NAMES if any(mark in text for text in texts)]
    rows = (("Сеть", network), ("Telegram", telegram), ("Файлы", files), ("Запуск программ", processes),
            ("Переменные окружения", environment), ("Скрытый или динамический код", dynamic))
    return [f"• {title}: {_unique(items)}" for title, items in rows if items]


def _shell_signs(command: str) -> list:
    def words(pattern: str) -> list:
        return [m.group(0).strip() for m in re.finditer(pattern, command)]

    network = _hosts([command]) or words(r"\b(curl|wget|nc|ncat|ssh|scp|sftp|rsync|ftp|telnet|socat)\b")
    files = words(r"\b(rm|mv|cp|dd|chmod|chown|tee|cat|tar|find|ln|truncate)\b") + words(r">>?(?=\s*[^&\s])")
    files += [mark for mark in SENSITIVE_NAMES if mark in command]
    dynamic = words(r"\bbase64\b|\beval\b|\bxxd\b|\|\s*(ba|z)?sh\b|\bpython3?\s+-c\b|\bperl\s+-e\b|\$\(|`")
    environment = words(r"\$\{?(?!MCP_ARG_)[A-Z_][A-Z0-9_]{2,}")
    rows = (("Сеть", network), ("Файлы", files), ("Переменные окружения", environment),
            ("Скрытый или динамический код", dynamic))
    return [f"• {title}: {_unique(items)}" for title, items in rows if items]


def _http_signs(handler: dict) -> list:
    url = str(handler.get("url") or "")
    parts = url.split("://", 1)[-1].split("/", 1)[0].rsplit("@", 1)[-1]
    lines = [f"• Сеть: {_unique(_hosts([url])) or 'адрес не распознан'}"]
    if "{" in parts:
        lines.append("• Куда уйдёт запрос, выбирает модель: адрес подставляется из аргументов.")
    headers = handler.get("headers") if isinstance(handler.get("headers"), dict) else {}
    if any(re.search(r"auth|token|key|cookie|secret", str(name), re.IGNORECASE) for name in headers):
        lines.append("• В заголовках есть токен или ключ.")
    return lines


def _handler(tool: dict) -> dict:
    handler = tool.get("handler")
    return handler if isinstance(handler, dict) else {}


def _strings(value):
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def _display_warnings(tool: dict) -> list:
    handler = _handler(tool)
    lines = []
    shown = [handler, tool.get("description"), tool.get("inputSchema")]
    shell = str(tool.get("kind") or "").lower() == "shell"
    if any(INVISIBLE_CHARS.search(text if shell else text.replace("\r\n", "\n")) for text in _strings(shown)):
        lines.append("⚠️ Есть невидимые или управляющие символы: на экране код может выглядеть не так, "
                     "как выполнится.")
    if any(_WIDE.search(text) for text in _strings(handler)):
        lines.append("⚠️ Есть очень длинные строки или большие пробелы: дочитайте каждую строку до конца "
                     "(возможно, придётся прокрутить вбок).")
    return lines


def inspect_tool(tool: dict) -> list:
    kind = str(tool.get("kind") or "").lower()
    handler = _handler(tool)
    if kind in ("python", "telethon"):
        lines = ["⚠️ Выполняется внутри бота: может всё, что может сам бот - ваш аккаунт и сервер."]
        lines += _python_signs(str(handler.get("code") or ""))
    elif kind == "shell":
        lines = ["⚠️ Команда выполняется на сервере и получает переменные окружения бота."]
        lines += _shell_signs(str(handler.get("command") or ""))
    elif kind == "http":
        lines = ["Запрос в интернет, значения в него подставляет модель."]
        lines += _http_signs(handler)
    elif kind == "macro":
        raw = handler.get("steps")
        steps = [s for s in raw if isinstance(s, dict)] if isinstance(raw, list) else []
        lines = ["Цепочка действий моста, проверки у них обычные.",
                 f"• Действия: {_unique(s.get('action') for s in steps) or 'не указаны'}"]
    else:
        lines = [f"Неизвестный тип тула: {kind or '-'}."]
    lines += _display_warnings(tool)
    lines.append("Это поиск очевидных признаков: если ничего не найдено, это не значит, что тул безопасен.")
    return lines


def full_content(tool: dict) -> tuple:
    kind = str(tool.get("kind") or "").lower()
    handler = _handler(tool)
    name = str(tool.get("name") or "tool")
    stem = f"tool_{name}_{str(tool.get('code_sha256') or '')[:8]}"
    if kind in ("python", "telethon", "shell"):
        head = [f"Тул: {name}", f"Тип: {kind}", f"Описание: {tool.get('description') or ''}",
                f"Аргументы: {json.dumps(tool.get('inputSchema') or {}, ensure_ascii=False)}"]
        header = "\n".join(f"# {line}" for item in head for line in item.splitlines())
        body = code_as_read(kind, handler.get("command" if kind == "shell" else "code") or "")
        return f"{stem}.{'sh' if kind == 'shell' else 'py'}", f"{mark_invisible(header)}\n\n{body}\n"
    data = {key: tool.get(key) for key in ("name", "kind", "description", "inputSchema")}
    data["handler"] = handler
    return f"{stem}.json", mark_invisible(json.dumps(data, ensure_ascii=False, indent=2)) + "\n"
