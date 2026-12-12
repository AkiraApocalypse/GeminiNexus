"""Eval моста выполняется в отдельном пустом процессе; Telegram доступен ему через посредника."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import os
import re
import socket
import struct
import sys
import time
from typing import Awaitable, Callable, Dict, Iterable, List, Optional

FD_ENV = "GNX_EVAL_FD"
MAX_FRAME = 48 * 1024 * 1024
MAX_OPS = 3000
SERVICE_USER_ID = 777000



async def recv_frame(reader: asyncio.StreamReader) -> Optional[dict]:
    try:
        head = await reader.readexactly(4)
    except (asyncio.IncompleteReadError, ConnectionError):
        return None
    (size,) = struct.unpack(">I", head)
    if size > MAX_FRAME:
        raise ValueError("eval worker: frame too large")
    try:
        body = await reader.readexactly(size)
    except (asyncio.IncompleteReadError, ConnectionError):
        return None
    return json.loads(body.decode("utf-8"))


async def send_frame(writer: asyncio.StreamWriter, msg: dict) -> None:
    body = json.dumps(msg, ensure_ascii=False, default=str).encode("utf-8")
    if len(body) > MAX_FRAME:
        raise ValueError("eval worker: answer too large")
    writer.write(struct.pack(">I", len(body)) + body)
    await writer.drain()


def _tlobject_cls():
    from herokutl.tl.tlobject import TLObject

    return TLObject


def enc(value):
    if value is None or isinstance(value, (bool, int, float, str)):
        return {"j": value}
    if isinstance(value, (bytes, bytearray)):
        return {"b": base64.b64encode(bytes(value)).decode()}
    if isinstance(value, (list, tuple)):
        return {"l": [enc(v) for v in value]}
    if isinstance(value, dict):
        return {"d": {str(k): enc(v) for k, v in value.items()}}
    if isinstance(value, _tlobject_cls()):
        return {"tl": base64.b64encode(bytes(value)).decode()}
    return {"j": repr(value)}


def dec(value):
    if not isinstance(value, dict):
        return value
    if "j" in value:
        return value["j"]
    if "b" in value:
        return base64.b64decode(value["b"])
    if "l" in value:
        return [dec(v) for v in value["l"]]
    if "d" in value:
        return {k: dec(v) for k, v in value["d"].items()}
    if "tl" in value:
        from herokutl.extensions import BinaryReader

        return BinaryReader(base64.b64decode(value["tl"])).tgread_object()
    return None



_LOGIN_NAMESPACES = {"auth", "account", "smsjobs"}
_MONEY_NAMESPACES = {"payments", "fragment", "wallet", "toncenter"}
_DENY_NAMESPACES = _LOGIN_NAMESPACES | _MONEY_NAMESPACES
_RAW_DOWNLOAD_NAMES = {"GetFileRequest", "GetCdnFileRequest", "GetWebFileRequest", "GetFileHashesRequest",
                       "GetCdnFileHashesRequest", "ReuploadCdnFileRequest"}
_ACCOUNT_ALLOW = {
    "UpdateProfileRequest", "UpdateStatusRequest", "CheckUsernameRequest",
    "GetNotifySettingsRequest", "UpdateNotifySettingsRequest", "UpdateEmojiStatusRequest",
    "UpdateBirthdayRequest", "UpdatePersonalChannelRequest", "GetThemesRequest", "GetWallPapersRequest",
}
_DENY_NAMES = {
    "AcceptUrlAuthRequest", "RequestUrlAuthRequest", "CheckUrlAuthMatchCodeRequest",
    "AcceptLoginTokenRequest", "ExportLoginTokenRequest",
    "RequestWebViewRequest", "RequestSimpleWebViewRequest", "RequestAppWebViewRequest", "RequestMainWebViewRequest",
    "RequestChatJoinWebViewRequest", "ProlongWebViewRequest", "InvokeWebViewCustomMethodRequest",
    "ExportBotTokenRequest",
}
_STARS_NAMES = {"SendPaidReactionRequest"}


def _spends_stars(request) -> bool:
    if type(request).__name__ in _STARS_NAMES:
        return True
    if getattr(request, "allow_paid_stars", None) or getattr(request, "allow_paid_floodskip", None):
        return True
    post = getattr(request, "suggested_post", None)
    price = getattr(post, "price", None) if post is not None else None
    return bool(price is not None and (getattr(price, "amount", 0) or getattr(price, "nanos", 0)))


_CRITICAL_NAMES = {
    "EditAdminRequest", "EditChatAdminRequest", "EditCreatorRequest", "EditChatCreatorRequest",
    "UpdateUsernameRequest", "ToggleUsernameRequest", "ReorderUsernamesRequest", "DeactivateAllUsernamesRequest",
    "AddUsernameRequest", "RemoveUsernameRequest",
    "DeleteChannelRequest", "DeleteChatRequest", "DeleteHistoryRequest", "LeaveChannelRequest",
}
CALLBACK_NAMES = {"GetBotCallbackAnswerRequest", "SendBotRequestedPeerRequest"}
_SERVICE_PEER_TYPES = {"InputPeerUser", "InputUser", "PeerUser", "InputPeerUserFromMessage", "InputUserFromMessage"}
_CHANNEL_PEER_TYPES = {"InputPeerChannel", "InputChannel", "PeerChannel", "InputPeerChannelFromMessage",
                       "InputChannelFromMessage"}


def _walk(obj, visit, depth: int = 0, budget: Optional[list] = None):
    if budget is None:
        budget = [50000]
    budget[0] -= 1
    if depth > 16 or budget[0] < 0:
        return
    visit(obj)
    if isinstance(obj, (list, tuple)):
        for item in obj:
            _walk(item, visit, depth + 1, budget)
    elif isinstance(obj, _tlobject_cls()):
        for key, val in list(vars(obj).items()):
            if not key.startswith("_"):
                _walk(val, visit, depth + 1, budget)


def _secret_in(value, known: Iterable[str]) -> bool:
    if isinstance(value, str):
        return any(k in value for k in known)
    if isinstance(value, (bytes, bytearray)):
        data = bytes(value)
        return any(k.encode() in data for k in known)
    return False


def _starts_with_command(text, prefixes: Iterable[str]) -> bool:
    t = str(text or "").lstrip()
    return any(p and t.startswith(p) for p in prefixes)


def command_text_denied(request, prefixes: Iterable[str], is_command: Optional[Callable[[str], bool]] = None) -> str:
    prefixes = [p for p in prefixes if p]
    name = type(request).__name__
    deferred = bool(getattr(request, "schedule_date", None)) or any(
        getattr(request, key, None) for key in ("quick_reply_shortcut", "quick_reply_shortcut_id"))
    if deferred and name in ("ForwardMessagesRequest", "SendInlineBotResultRequest"):
        return f"{name}: scheduled forwards/inline results are not allowed from eval (they could carry a command)"
    if not (prefixes or is_command) or not (deferred or name == "EditMessageRequest"):
        return ""
    texts = [getattr(request, "message", None)]
    for item in getattr(request, "multi_media", None) or []:
        texts.append(getattr(item, "message", None))

    def looks_like_command(text) -> bool:
        if is_command is not None:
            return bool(text) and is_command(str(text))
        return _starts_with_command(text, prefixes)

    if any(looks_like_command(t) for t in texts):
        return ("a scheduled/edited message starting with the userbot's command prefix would run as the owner's "
                "command when Telegram publishes it - not allowed from eval")
    return ""


def request_denied(request, known: Iterable[str] = (), carry: bytes = b"", prefixes: Iterable[str] = (),
                   is_command: Optional[Callable[[str], bool]] = None, blocked_peers: Optional[dict] = None,
                   secret_shape: Optional[Callable[[object], bool]] = None, after: bytes = b"") -> str:
    from herokutl.tl.tlobject import TLRequest

    if not isinstance(request, TLRequest):
        return "not a Telegram request"
    module = type(request).__module__
    name = type(request).__name__
    namespace = module.rsplit(".", 1)[-1]
    if module.endswith("tl.functions"):
        return f"{name}: wrapper requests (invokeWithLayer, initConnection…) are not allowed from eval"
    if namespace in _MONEY_NAMESPACES:
        return f"{namespace}.{name}: Telegram Stars, gifts, payments and the TON wallet are not allowed from eval"
    if namespace in _LOGIN_NAMESPACES and not (namespace == "account" and name in _ACCOUNT_ALLOW):
        return f"{namespace}.{name}: login and account security are not allowed from eval"
    if name in _DENY_NAMES:
        return f"{namespace}.{name}: logging in elsewhere with this account (sites, mini apps) or bot tokens are not allowed from eval"
    if namespace == "upload" and name in _RAW_DOWNLOAD_NAMES:
        return (f"upload.{name}: raw file downloads are not allowed from eval - use client.download_media "
                "(it checks the file first)")
    if _spends_stars(request):
        return f"{namespace}.{name}: this spends the owner's Telegram Stars - not allowed from eval"
    if name in _CRITICAL_NAMES:
        return (f"{namespace}.{name}: critical for the account (admin rights, usernames, deleting or leaving chats) - "
                "eval doesn't do it; use the bridge action, which always asks the owner")
    why = command_text_denied(request, prefixes, is_command)
    if why:
        return why
    known = [k for k in known if k]
    found: List[str] = []

    def visit(node):
        if found:
            return
        kind = type(node).__name__
        uid = getattr(node, "user_id", None) if kind in _SERVICE_PEER_TYPES else None
        if uid is None and kind in _CHANNEL_PEER_TYPES:
            uid = getattr(node, "channel_id", None)
        if uid == SERVICE_USER_ID and kind in _SERVICE_PEER_TYPES:
            found.append("Telegram service notifications (login codes) are off-limits for eval")
        elif uid is not None and blocked_peers and uid in blocked_peers:
            found.append(blocked_peers[uid])
        elif known and _secret_in(node, known):
            found.append("the request carries a secret of this userbot (API key, token) - not sent")
        elif secret_shape is not None and isinstance(node, (str, bytes, bytearray)) and secret_shape(node):
            found.append("the request carries something shaped like an API key, token or session - keys never "
                         "leave through eval, not sent")

    _walk(request, visit)
    if not found and (carry or after) and (known or secret_shape is not None):
        data = getattr(request, "bytes", None)
        if isinstance(data, (bytes, bytearray)):
            for joined in ((carry + bytes(data[:4096])) if carry else b"", (bytes(data[-4096:]) + after) if after else b""):
                if not joined:
                    continue
                if known and _secret_in(joined, known):
                    found.append("the uploaded file carries a secret of this userbot - not sent")
                elif secret_shape is not None and secret_shape(joined):
                    found.append("the uploaded file carries something shaped like a key or session - not sent")
                if found:
                    break
    return found[0] if found else ""


_READ_NAME = re.compile(r"^(Get|Search|Resolve|Check)(?![a-z])")
_LOOKS_LIKE_READ_BUT_ACTS = {"GetBotCallbackAnswerRequest", "GetInlineBotResultsRequest", "GetWebPageRequest",
                             "GetWebPagePreviewRequest"}
_READS_WITHOUT_THE_NAME = {"TranslateTextRequest"}
_STAGING = {"SaveFilePartRequest", "SaveBigFilePartRequest"}

_CHANGE_HUMAN = {
    "SendMessageRequest": "отправить сообщение", "SendMediaRequest": "отправить файл или медиа",
    "SendMultiMediaRequest": "отправить альбом", "SendInlineBotResultRequest": "отправить результат inline-бота",
    "EditMessageRequest": "изменить сообщение", "DeleteMessagesRequest": "удалить сообщения",
    "ForwardMessagesRequest": "переслать сообщения", "SendReactionRequest": "поставить реакцию",
    "UpdatePinnedMessageRequest": "закрепить или открепить сообщение",
    "GetBotCallbackAnswerRequest": "нажать кнопку под сообщением", "GetInlineBotResultsRequest": "спросить inline-бота",
    "GetWebPageRequest": "открыть ссылку через сервер Telegram", "JoinChannelRequest": "вступить в канал или группу",
    "UpdateProfileRequest": "изменить профиль", "ReadHistoryRequest": "отметить чат прочитанным",
    "SetTypingRequest": "показать «печатает»",
}


def request_changes_things(request) -> bool:
    from herokutl.tl.tlobject import TLRequest

    if not isinstance(request, TLRequest):
        return True
    name = type(request).__name__
    if name in _STAGING:
        return False
    if name in _LOOKS_LIKE_READ_BUT_ACTS:
        return True
    if getattr(request, "increment", False):
        return True
    if name in _READS_WITHOUT_THE_NAME:
        return False
    base = name[:-7] if name.endswith("Request") else name
    return not _READ_NAME.match(base)


def _short(value, limit: int = 300) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[:limit] + "…"


def describe_change(request, target: str = "") -> str:
    name = type(request).__name__
    namespace = type(request).__module__.rsplit(".", 1)[-1]
    raw = f"{namespace}.{name[:-7] if name.endswith('Request') else name}"
    human = _CHANGE_HUMAN.get(name)
    line = f"{human} ({raw})" if human else raw
    if target:
        line += f" → {_short(target, 160)}"
    text = getattr(request, "message", None)
    if not (isinstance(text, str) and text.strip()):
        text = getattr(request, "url", None)
    if isinstance(text, str) and text.strip():
        line += f": «{_short(text)}»"
    return line


def describe_answer(text) -> str:
    return f"ответить в этом чате: «{_short(text)}»"


def describe_helper(name: str, args) -> str:
    what = "открыть ссылку с сервера" if name == "fetch_url" else "искать в сети"
    return f"{what}: «{_short((list(args) or [''])[0])}»"


def _is_service_peer(peer) -> bool:
    return type(peer).__name__ == "PeerUser" and getattr(peer, "user_id", None) == SERVICE_USER_ID


async def callback_target_denied(client, request, blocked_peers: Optional[dict]) -> str:
    if type(request).__name__ not in CALLBACK_NAMES or not blocked_peers:
        return ""
    try:
        message = await client.get_messages(request.peer, ids=int(request.msg_id))
    except Exception:
        message = None
    if message is None:
        return "the message with this button could not be checked - not pressed from eval"
    for uid in (getattr(message, "via_bot_id", None), getattr(message, "sender_id", None)):
        if uid in blocked_peers:
            return blocked_peers[uid]
    return ""


def redact_result(result, known: Iterable[str] = (), hidden_peers: Iterable[int] = ()):
    known = sorted({k for k in known if k}, key=len, reverse=True)
    hidden = set(hidden_peers or ())

    def hidden_peer(peer) -> bool:
        return bool(hidden) and type(peer).__name__ == "PeerChannel" and getattr(peer, "channel_id", None) in hidden

    def visit(node):
        if hasattr(node, "message") and hasattr(node, "peer_id"):
            if (_is_service_peer(getattr(node, "peer_id", None)) or _is_service_peer(getattr(node, "from_id", None))
                    or hidden_peer(getattr(node, "peer_id", None))):
                with contextlib.suppress(Exception):
                    node.message = "[hidden: service message]"
                    node.media = None
                    node.entities = None
                    node.reply_markup = None
                return
        if known and isinstance(node, (list,)):
            for i, item in enumerate(node):
                if isinstance(item, str) and any(k in item for k in known):
                    node[i] = scrub_known(item, known)
        if known and hasattr(node, "__dict__") and not isinstance(node, (str, bytes)):
            for key, val in list(vars(node).items()):
                if not key.startswith("_") and isinstance(val, str) and any(k in val for k in known):
                    with contextlib.suppress(Exception):
                        setattr(node, key, scrub_known(val, known))

    _walk(result, visit)
    return result


def scrub_known(text: str, known: Iterable[str]) -> str:
    for k in sorted({k for k in known if k}, key=len, reverse=True):
        text = text.replace(k, "***REDACTED***")
    return text


def scrub_known_bytes(data: bytes, known: Iterable[str]) -> bytes:
    for k in sorted({k for k in known if k}, key=len, reverse=True):
        kb = k.encode()
        data = data.replace(kb, b"*" * len(kb))
    return data




class Denied(Exception):
    pass


Handler = Callable[[dict], Awaitable[object]]


class DownloadBudget:

    def __init__(self, each: int = 200 * 1024 * 1024, total: int = 500 * 1024 * 1024):
        self.each, self.total, self.used = each, total, 0

    def take(self, size: int) -> None:
        size = int(size or 0)
        if size > self.each:
            raise Denied(f"the file is {size // (1024 * 1024)} MB: eval downloads files up to {self.each // (1024 * 1024)} MB")
        if self.used + size > self.total:
            raise Denied(f"eval downloaded {self.used // (1024 * 1024)} MB already: the limit is "
                         f"{self.total // (1024 * 1024)} MB per run")
        self.used += size


class Clock:

    def __init__(self, seconds: float):
        self._end = time.monotonic() + float(seconds)
        self._holds = 0
        self._since = 0.0

    @contextlib.contextmanager
    def paused(self):
        if self._holds == 0:
            self._since = time.monotonic()
        self._holds += 1
        try:
            yield
        finally:
            self._holds -= 1
            if self._holds == 0:
                self._end += time.monotonic() - self._since

    def left(self) -> Optional[float]:
        return None if self._holds else self._end - time.monotonic()

    async def within(self, awaitable):
        task = asyncio.ensure_future(awaitable)
        try:
            while True:
                left = self.left()
                if left is not None and left <= 0:
                    raise asyncio.TimeoutError()
                done, _ = await asyncio.wait({task}, timeout=0.2 if left is None else min(left, 0.2))
                if done:
                    return task.result()
        finally:
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task


class WriteGate:

    def __init__(self, ask: Callable[[str], Awaitable[bool]], clock: Optional[Clock] = None):
        self._ask = ask
        self._clock = clock
        self._lock = asyncio.Lock()
        self.allowed: Optional[bool] = None

    async def require(self, what: str) -> None:
        if self.allowed is None:
            async with self._lock:
                if self.allowed is None:
                    self.allowed = await self._decide(what)
        if not self.allowed:
            raise Denied("the owner did not allow this eval to change anything in Telegram - do not retry the change, "
                         "report what you found and what you wanted to do")

    async def _decide(self, what: str) -> bool:
        with (self._clock.paused() if self._clock is not None else contextlib.nullcontext()):
            try:
                return bool(await self._ask(what))
            except asyncio.CancelledError:
                raise
            except Exception:
                return False


def child_env(home: str = "") -> dict:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": home or os.path.expanduser("~"),
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    return env


def child_command(python: str = "") -> List[str]:
    return [python or sys.executable or "python3", "-E", "-c", WORKER_SRC]


async def run(*, cmd: List[str], env: dict, start: dict, handlers: Dict[str, Handler], timeout: float,
              cwd: Optional[str] = None, max_parallel: int = 4, clock: Optional[Clock] = None) -> dict:
    parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
    env = dict(env)
    env[FD_ENV] = str(child.fileno())
    proc = None
    outcome: dict = {"timed_out": False}
    pending: set = set()
    stderr_chunks: List[bytes] = []
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd, env=env, cwd=cwd, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, pass_fds=(child.fileno(),),
        )
        child.close()
        reader, writer = await asyncio.open_unix_connection(sock=parent)

        async def drain(stream):
            while True:
                chunk = await stream.read(65536)
                if not chunk:
                    return
                if sum(len(c) for c in stderr_chunks) < 64000:
                    stderr_chunks.append(chunk)

        drains = [asyncio.ensure_future(drain(proc.stdout)), asyncio.ensure_future(drain(proc.stderr))]
        write_lock = asyncio.Lock()
        limit = asyncio.Semaphore(max_parallel)
        ops = [0]

        async def reply(msg):
            async with write_lock:
                with contextlib.suppress(Exception):
                    await send_frame(writer, msg)

        async def handle(msg):
            mid = msg.get("id")
            handler = handlers.get(str(msg.get("op")))
            async with limit:
                try:
                    if handler is None:
                        raise Denied(f"unknown operation {msg.get('op')!r}")
                    res = await handler(msg)
                    await reply({"id": mid, "res": enc(res)})
                except Denied as exc:
                    await reply({"id": mid, "err": {"type": "PermissionError", "msg": str(exc)}})
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    await reply({"id": mid, "err": {"type": type(exc).__name__, "msg": str(exc)[:800]}})

        async def serve():
            await send_frame(writer, start)
            while True:
                msg = await recv_frame(reader)
                if msg is None:
                    outcome.setdefault("error", "eval worker exited without an answer")
                    return
                if msg.get("op") == "done":
                    outcome.update({k: msg.get(k) for k in ("result", "error", "trace", "stdout", "stdout_truncated")})
                    return
                ops[0] += 1
                if ops[0] > MAX_OPS:
                    await reply({"id": msg.get("id"), "err": {"type": "PermissionError",
                                                              "msg": f"more than {MAX_OPS} Telegram requests in one eval"}})
                    continue
                task = asyncio.ensure_future(handle(msg))
                pending.add(task)
                task.add_done_callback(pending.discard)

        try:
            await (clock or Clock(timeout)).within(serve())
        except asyncio.TimeoutError:
            outcome["timed_out"] = True
        finally:
            for task in list(pending):
                task.cancel()
            with contextlib.suppress(Exception):
                writer.close()
    finally:
        with contextlib.suppress(Exception):
            child.close()
        with contextlib.suppress(Exception):
            parent.close()
        if proc is not None:
            if proc.returncode is None:
                with contextlib.suppress(Exception):
                    proc.kill()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 5)
            with contextlib.suppress(Exception):
                await asyncio.wait_for(asyncio.gather(*drains, return_exceptions=True), 2)
    outcome["stderr"] = b"".join(stderr_chunks).decode("utf-8", "replace")[-4000:]
    return outcome



WORKER_SRC = r'''
import sys
sys.path[:] = [p for p in sys.path if p not in ("", ".")]
import asyncio, base64, contextlib, datetime, inspect, io, json, os, re, socket, struct, time, traceback
import urllib.parse

MAX_FRAME = 48 * 1024 * 1024
OUT_LIMIT = 32000


async def recv_frame(reader):
    try:
        head = await reader.readexactly(4)
    except (asyncio.IncompleteReadError, ConnectionError):
        return None
    (size,) = struct.unpack(">I", head)
    if size > MAX_FRAME:
        raise ValueError("frame too large")
    return json.loads((await reader.readexactly(size)).decode("utf-8"))


def enc(value):
    from herokutl.tl.tlobject import TLObject
    if value is None or isinstance(value, (bool, int, float, str)):
        return {"j": value}
    if isinstance(value, (bytes, bytearray)):
        return {"b": base64.b64encode(bytes(value)).decode()}
    if isinstance(value, (list, tuple)):
        return {"l": [enc(v) for v in value]}
    if isinstance(value, dict):
        return {"d": {str(k): enc(v) for k, v in value.items()}}
    if isinstance(value, TLObject):
        return {"tl": base64.b64encode(bytes(value)).decode()}
    return {"j": repr(value)}


def dec(value):
    if not isinstance(value, dict):
        return value
    if "j" in value:
        return value["j"]
    if "b" in value:
        return base64.b64decode(value["b"])
    if "l" in value:
        return [dec(v) for v in value["l"]]
    if "d" in value:
        return {k: dec(v) for k, v in value["d"].items()}
    if "tl" in value:
        from herokutl.extensions import BinaryReader
        return BinaryReader(base64.b64decode(value["tl"])).tgread_object()
    return None


class Rpc:
    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer
        self.next_id = 0
        self.waiting = {}
        self.lock = asyncio.Lock()
        self.task = asyncio.ensure_future(self._loop())

    async def _loop(self):
        while True:
            msg = await recv_frame(self.reader)
            if msg is None:
                for fut in self.waiting.values():
                    if not fut.done():
                        fut.set_exception(ConnectionError("the userbot closed the eval channel"))
                return
            fut = self.waiting.pop(msg.get("id"), None)
            if fut is not None and not fut.done():
                fut.set_result(msg)

    async def send(self, msg):
        body = json.dumps(msg, ensure_ascii=False, default=str).encode("utf-8")
        async with self.lock:
            self.writer.write(struct.pack(">I", len(body)) + body)
            await self.writer.drain()

    async def call(self, op, **kw):
        self.next_id += 1
        mid = self.next_id
        fut = asyncio.get_running_loop().create_future()
        self.waiting[mid] = fut
        await self.send({"op": op, "id": mid, **{k: enc(v) for k, v in kw.items()}})
        msg = await fut
        err = msg.get("err")
        if err:
            if err.get("type") == "PermissionError":
                raise PermissionError(err.get("msg"))
            raise RuntimeError(f"{err.get('type')}: {err.get('msg')}")
        return dec(msg.get("res"))


def install_hook(start):
    name_re = re.compile(start.get("secret_name_re") or r"(?!)", re.I)
    dir_parts = tuple(start.get("secret_dir_parts") or ())
    deny_roots = tuple(os.path.realpath(p).rstrip("/") + "/" for p in start.get("deny_roots") or ())
    me = os.getpid()
    proc_re = re.compile(r"^/proc/(\d+)(/|$)")
    blocked = {
        "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty",
        "pty.spawn", "ctypes.dlopen", "ctypes.dlsym", "ctypes.dlsym/handle", "ctypes.cdata",
        "ctypes.call_function", "ctypes.addressof", "ctypes.string_at", "ctypes.wstring_at",
        "socket.connect", "socket.bind", "socket.sendto", "socket.sendmsg", "socket.getaddrinfo",
        "socket.gethostbyname", "socket.gethostbyaddr", "socket.getnameinfo",
        "os.kill", "os.killpg", "signal.pthread_kill", "sys.addaudithook", "sys.remote_exec",
    }
    path_events = {
        "open": (0,), "os.listdir": (0,), "os.scandir": (0,), "os.chdir": (0,), "os.remove": (0,),
        "os.rmdir": (0,), "os.rename": (0, 1), "os.replace": (0, 1), "os.link": (0, 1), "os.symlink": (0, 1),
        "os.truncate": (0,), "os.chmod": (0,), "os.chown": (0,), "os.mkdir": (0,), "os.utime": (0,),
        "shutil.copyfile": (0, 1), "shutil.copytree": (0, 1), "shutil.rmtree": (0,), "shutil.move": (0, 1),
        "shutil.make_archive": (0, 1), "shutil.unpack_archive": (0, 1), "sqlite3.connect": (0,),
        "glob.glob": (0,), "os.walk": (0,), "pathlib.Path.glob": (0,), "pathlib.Path.rglob": (0,),
    }

    def reason(raw):
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        elif hasattr(raw, "__fspath__"):
            raw = os.fspath(raw)
        if not isinstance(raw, str) or not raw:
            return ""
        cands = {raw, os.path.expanduser(raw)}
        try:
            cands.add(os.path.realpath(os.path.expanduser(raw)))
        except Exception:
            pass
        for c in cands:
            norm = c.replace("\\", "/")
            m = proc_re.match(norm)
            if m and int(m.group(1)) != me:
                return "another process"
            if any((norm.rstrip("/") + "/").startswith(r) for r in deny_roots):
                return "the userbot's folder"
            base = os.path.basename(norm.rstrip("/"))
            if name_re.search(base):
                return base
            low = "/" + norm.lower().lstrip("/") + "/"
            for part in dir_parts:
                if part in low:
                    return part.strip("/")
        return ""

    def hook(event, args):
        if event in blocked:
            raise PermissionError(f"eval sandbox: '{event}' is not available in eval (separate process, no network/shell)")
        positions = path_events.get(event)
        if not positions:
            return
        for pos in positions:
            if pos < len(args):
                why = reason(args[pos])
                if why:
                    raise PermissionError(f"eval sandbox: '{why}' is a secret of the server - not readable from eval")

    sys.addaudithook(hook)


def set_limits(start):
    with contextlib.suppress(Exception):
        import resource
        mem = int(start.get("mem_mb") or 0) * 1024 * 1024
        if mem > 0:
            resource.setrlimit(resource.RLIMIT_AS, (mem, mem))
        cpu = int(start.get("cpu_s") or 0)
        if cpu > 0:
            resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu + 5))
        size = 1024 * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_FSIZE, (size, size))


class Unavailable:
    def __init__(self, name):
        object.__setattr__(self, "_name", name)

    def __getattr__(self, item):
        raise RuntimeError(
            f"'{self._name}' is not available: eval runs in a separate process without the userbot's objects "
            "(module, db, other modules). Use client, message and the helpers.")

    def __call__(self, *a, **k):
        self.__getattr__("__call__")

    def __repr__(self):
        return f"<{self._name}: not available in eval>"


def make_client(rpc):
    from herokutl import TelegramClient, utils as tl_utils
    from herokutl.sessions import MemorySession

    class ProxyClient(TelegramClient):

        async def _call(self, sender, request, ordered=False, flood_sleep_threshold=None):
            many = tl_utils.is_list_like(request)
            out = []
            for req in (list(request) if many else [request]):
                await req.resolve(self, tl_utils)
                res = await rpc.call("call", req=req)
                with contextlib.suppress(Exception):
                    self.session.process_entities(res)
                out.append(res)
            return out if many else out[0]

        async def get_input_entity(self, peer):
            try:
                return await super().get_input_entity(peer)
            except (ValueError, TypeError):
                return await rpc.call("entity", peer=peer)

        async def download_media(self, message, file=None, *, thumb=None, progress_callback=None):
            media = getattr(message, "media", message)
            if media is None:
                rich = getattr(message, "rich_message", None)
                items = [*(getattr(rich, "photos", None) or []), *(getattr(rich, "documents", None) or [])]
                if not items:
                    return None
                media = items[0]
            path = await rpc.call("download", media=media, thumb=thumb if isinstance(thumb, int) else None)
            if not path:
                return None
            if file is bytes:
                with open(path, "rb") as fh:
                    data = fh.read()
                with contextlib.suppress(Exception):
                    os.remove(path)
                return data
            if file is not None and hasattr(file, "write"):
                with open(path, "rb") as fh:
                    file.write(fh.read())
                return file
            if isinstance(file, str) and file:
                import shutil
                dest = os.path.join(file, os.path.basename(path)) if os.path.isdir(file) else file
                shutil.move(path, dest)
                return dest
            return path

        async def download_profile_photo(self, *a, **k):
            raise NotImplementedError("download_profile_photo is not proxied: get the photo message/Photo and use download_media")

        def iter_download(self, *a, **k):
            raise NotImplementedError("iter_download is not proxied: use download_media")

        async def download_file(self, *a, **k):
            raise NotImplementedError("download_file is not proxied: use download_media")

        async def connect(self):
            return None

        async def disconnect(self):
            return None

        def is_connected(self):
            return True

    return ProxyClient(MemorySession(), 1, "0" * 32)


async def main():
    fd = int(os.environ.pop("GNX_EVAL_FD"))
    sock = socket.socket(fileno=fd)
    reader, writer = await asyncio.open_unix_connection(sock=sock)
    start = await recv_frame(reader)
    set_limits(start)
    import herokutl
    from herokutl import functions, types, utils as tl_utils
    from herokutl.tl.custom import Message
    install_hook(start)
    rpc = Rpc(reader, writer)
    client = make_client(rpc)

    chunks, size, truncated = [], 0, False

    def eval_print(*values, sep=" ", end="\n", file=None, flush=False):
        nonlocal size, truncated
        text = sep.join(str(v) for v in values) + end
        left = max(0, OUT_LIMIT - size)
        truncated = truncated or len(text) > left
        if left:
            chunks.append(text[:left])
            size += min(len(text), left)

    def tl_or_none(key):
        val = dec(start.get(key))
        if val is not None and hasattr(val, "_finish_init"):
            with contextlib.suppress(Exception):
                val._finish_init(client, {}, None)
        return val

    message = tl_or_none("message")
    reply = tl_or_none("reply")
    chat_id = start.get("chat_id")

    async def resolve_peer(ref):
        return await rpc.call("resolve", ref=ref)

    async def answer(text=None, **kw):
        file = kw.pop("file", None)
        if file is not None:
            return await client.send_file(chat_id, file, caption=(None if text is None else str(text)) or kw.get("caption"),
                                          reply_to=kw.get("reply_to"), parse_mode=kw.get("parse_mode"))
        allowed = {k: kw[k] for k in ("reply_to", "parse_mode", "link_preview") if k in kw}
        return await rpc.call("answer", text="" if text is None else str(text), kw=allowed)

    async def fetch_url(url, download=False):
        return await rpc.call("helper", name="fetch_url", args=[str(url), bool(download)])

    async def search_web(query, limit=5):
        return await rpc.call("helper", name="search_web", args=[str(query), int(limit)])

    def clean_url(url):
        parts = urllib.parse.urlsplit(str(url))
        query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
                 if not re.match(r"^(utm_|fbclid$|gclid$|yclid$|mc_)", k)]
        return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))

    class _Utils:
        @staticmethod
        async def run_sync(func, *a, **k):
            return await asyncio.to_thread(func, *a, **k)

        @staticmethod
        def escape_html(text):
            return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

        def __getattr__(self, item):
            raise RuntimeError(f"utils.{item} is not available in eval (separate process); run_sync and escape_html are")

    ns = {
        "__name__": "__heroku_eval__",
        "client": client, "herokutl": herokutl, "telethon": herokutl,
        "functions": functions, "tl_functions": functions, "types": types, "tg_types": types,
        "get_display_name": tl_utils.get_display_name, "get_peer_id": tl_utils.get_peer_id,
        "message": message, "event": message, "reply": reply, "reply_message": reply,
        "reply_user_id": start.get("reply_user_id"), "chat_id": chat_id, "current_chat_id": chat_id,
        "target": dec(start.get("target")), "target_peer": dec(start.get("target")),
        "resolve_peer": resolve_peer, "answer": answer, "workspace": start.get("workspace"),
        "action": start.get("action") or {}, "BytesIO": io.BytesIO, "inspect": inspect, "asyncio": asyncio,
        "contextlib": contextlib, "datetime": datetime.datetime, "timedelta": datetime.timedelta,
        "timezone": datetime.timezone, "json": json, "re": re, "os": os, "time": time, "urllib": urllib,
        "fetch_url": fetch_url, "search_web": search_web, "clean_url": clean_url, "utils": _Utils(),
        "print": eval_print,
    }
    for name in ("self", "module", "db", "allmodules", "lookup", "loader", "bot", "inline"):
        ns[name] = Unavailable(name)
    with contextlib.suppress(Exception):
        from bs4 import BeautifulSoup
        ns["BeautifulSoup"] = ns["bs4"] = BeautifulSoup

    out = {"op": "done"}
    try:
        exec(compile(start["source"], "<heroku-eval>", "exec"), ns)
        res = ns[start["entry"]]()
        if inspect.isawaitable(res):
            res = await res
        if inspect.isawaitable(res):
            res = await res
        if res is not None:
            out["result"] = res if isinstance(res, str) else repr(res)
    except BaseException as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:2000]
        out["trace"] = traceback.format_exc()[-3000:]
    out["stdout"] = "".join(chunks)
    out["stdout_truncated"] = truncated
    if isinstance(out.get("result"), str):
        out["result"] = out["result"][:20000]
    await rpc.send(out)


asyncio.run(main())
'''
