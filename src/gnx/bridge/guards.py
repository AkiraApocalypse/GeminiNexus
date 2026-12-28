"""Мост: защиты - секреты, команды, подтверждения."""

import re
import os
import stat
import time
import asyncio
import base64
import contextlib
import glob
import json
from heroku import utils
from heroku.inline.types import InlineCall
from herokutl.utils import get_peer_id
from urllib.parse import urlparse
from gnx import eval_worker as gnx_eval_worker
from gnx.paths import ANTIGRAVITY_TOKEN_NAMES
from gnx.bridge.catalog import (
    BRIDGE_BOTFATHER_ID,
    BRIDGE_CHAT_REF_KEYS,
    BRIDGE_CRITICAL_ACTIONS,
    BRIDGE_SENSITIVE_BOTS,
    BridgeActionError,
    BridgeResult,
    _BRIDGE_REQUEST,
)
from ..base import (_PictureB64, _gnx_secret_reason_with, _has_secret_shape, _scrub_secrets, _set_secret_source,
                    _shape_views, logger)



def _read_checked_file(real: str) -> bytes:
    try:
        fd = os.open(real, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
    except OSError as e:
        raise BridgeActionError("SECRET_FILE", f"Refused: the checked file cannot be read now ({e.strerror}). "
                                               "Nothing was done.") from e
    with os.fdopen(fd, "rb") as fh:
        if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
            raise BridgeActionError("SECRET_FILE", "Refused: not a regular file. Nothing was done.")
        opened = f"/proc/self/fd/{fh.fileno()}"
        if os.path.islink(opened) and os.path.realpath(opened) != real:
            raise BridgeActionError("SECRET_FILE", "Refused: the file changed after the check. Nothing was done.")
        return fh.read()

class BridgeGuardsMixin:
    _INLINE_DELIVER_KEYS = ("deliver_target", "send_to", "deliver_to", "forward_to")

    @classmethod
    def _inline_query_sends(cls, action: dict) -> bool:
        flag = action.get("send")
        if isinstance(flag, str):
            flag = flag.strip().lower()
            flag = None if not flag else flag in {"1", "true", "yes", "on", "да"}
        if flag is not None:
            return bool(flag)
        return any(str(action.get(key) or "").strip() for key in cls._INLINE_DELIVER_KEYS)

    def _agent_tool_confirmation_level(self, action_name: str, action: dict) -> str:
        name = self._normalize_codex_tg_action_name(action_name)
        spec = self._bridge_action_specs().get(name, {})
        if name == "telegram_inline_query":
            if self._inline_query_sends(action):
                return "medium"
            return spec.get("confirmation", "")
        if name == "telegram_chat_interact" and any(action.get(key) for key in ("text", "message")):
            return "medium"
        if name in {"telegram_message_search", "telegram_peer_info", "telegram_message_translate"}:
            if any(action.get(key) for key in ("reply_text", "send", "send_to", "deliver_to", "deliver_target", "reply_with_translation")):
                return "medium"
        if name == "telegram_topic_manage":
            operation = str(action.get("operation") or "list").lower()
            return "" if operation == "list" else "high" if operation == "delete" else "medium"
        return spec.get("confirmation", "high")

    def _bridge_acting_provider(self) -> str:
        provider = self._normalize_provider_name()
        if provider == "orchestrator":
            with contextlib.suppress(Exception):
                provider = self._normalize_provider_name(
                    str((self._get_orchestrator_config().get("master") or {}).get("provider") or "")
                ) or provider
        return provider

    def _is_yolo_active(self) -> bool:
        thresh = str(self.config.get("bridge_confirm_threshold", "")).lower()
        if thresh in {"never", "off", "none", "yolo", "false"}:
            return True
        provider = self._bridge_acting_provider()
        if provider == "agy":
            return bool(self.config.get("agy_yolo", True))
        yolo_key = f"{provider}_yolo"
        if provider in self.CLI_PROVIDERS and yolo_key in self.config:
            return bool(self.config.get(yolo_key, False))
        if provider not in self.CLI_PROVIDERS and provider != "orchestrator":
            return bool(self.config.get("api_yolo", False))
        return False

    @classmethod
    def _bridge_secret_reason(cls, value: str) -> str:
        return _gnx_secret_reason_with(cls._BRIDGE_SECRET_NAME_RE, tuple(cls._BRIDGE_SECRET_DIR_PARTS), value)

    _AGY_BRAIN_DIR = "/.gemini/antigravity-cli/brain/"
    _AGY_BRAIN_MEDIA_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".mp4")

    @staticmethod
    def _media_head_matches(ext: str, head: bytes) -> bool:
        if ext in (".jpg", ".jpeg"):
            return head[:3] == b"\xff\xd8\xff"
        if ext == ".png":
            return head[:8] == b"\x89PNG\r\n\x1a\n"
        if ext == ".gif":
            return head[:6] in (b"GIF87a", b"GIF89a")
        if ext == ".webp":
            return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
        if ext == ".mp4":
            return head[4:8] == b"ftyp"
        return False

    @classmethod
    def _bridge_agy_brain_media(cls, value: str, *, allowed_conv_id: str | None = None) -> bool:
        raw = str(value or "").strip()
        if not raw:
            return False
        try:
            real = os.path.realpath(os.path.expanduser(raw))
            norm = real.replace("\\", "/")
            at = (norm.lower() if os.name == "nt" else norm).find(cls._AGY_BRAIN_DIR)
            if at < 0:
                return False
            parts = norm[at + len(cls._AGY_BRAIN_DIR):].split("/")
            if len(parts) < 2 or any(not part or part.startswith(".") for part in parts):
                return False
            if allowed_conv_id is not None and parts[0] != allowed_conv_id:
                return False
            if len(parts) > 2 and parts[1] != "scratch":
                return False
            ext = os.path.splitext(norm)[1].lower()
            if ext not in cls._AGY_BRAIN_MEDIA_EXT:
                return False
            others = tuple(part for part in cls._BRIDGE_SECRET_DIR_PARTS
                           if part not in ("/antigravity-cli/", "/antigravity-pool/"))
            if any(_gnx_secret_reason_with(cls._BRIDGE_SECRET_NAME_RE, others, path) for path in (raw, real)):
                return False
            fd = os.open(real, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_CLOEXEC", 0))
            try:
                st = os.fstat(fd)
                if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
                    return False
                return cls._media_head_matches(ext, os.read(fd, 16))
            finally:
                os.close(fd)
        except (OSError, ValueError):
            return False

    @classmethod
    def _bridge_secret_file_reason(cls, value: str) -> str:
        req = _BRIDGE_REQUEST.get()
        if req is not None and getattr(req, "provider", ""):
            if req.provider not in {"agy", "antigravity"}:
                return cls._bridge_secret_reason(value)
            allowed_cid = str(getattr(req, "agy_conv_id", "") or "").strip()
            if not allowed_cid:
                return cls._bridge_secret_reason(value)
            return "" if cls._bridge_agy_brain_media(value, allowed_conv_id=allowed_cid) else cls._bridge_secret_reason(value)
        return "" if cls._bridge_agy_brain_media(value) else cls._bridge_secret_reason(value)

    _TOKEN_FIELD_RE = re.compile(r"^(access_?token|refresh_?token|id_?token|openai_api_key|(anthropic_?)?api_?key)$",
                                 re.IGNORECASE)

    def _subscription_tokens(self) -> list:
        files = []
        subs = getattr(self, "cli_subs_pool", None)
        if subs is not None:
            codex_home = os.environ.get("CODEX_HOME") or os.path.join(subs.home_dir, ".codex")
            files += [os.path.join(subs.home_dir, ".claude", ".credentials.json"), os.path.join(codex_home, "auth.json")]
            profiles = os.path.join(glob.escape(subs.pool_dir), "*", "*")
            files += glob.glob(os.path.join(profiles, "auth.json"))
            files += glob.glob(os.path.join(profiles, ".claude", ".credentials.json"))
        agy = getattr(self, "agy_pool", None)
        if agy is not None:
            files.append(agy.server_token_file)
            server_dir = os.path.dirname(agy.server_token_file)
            files += [os.path.join(server_dir, name)
                      for name in ANTIGRAVITY_TOKEN_NAMES]
            files += glob.glob(os.path.join(glob.escape(agy.profiles_dir), "*", ".gemini", "antigravity-cli",
                                            "antigravity-oauth-token*"))
        signature = []
        for path in files:
            with contextlib.suppress(OSError):
                info = os.stat(path)
                signature.append((path, info.st_mtime_ns, info.st_size, info.st_ino))
        cached = getattr(self, "_sub_tokens_cache", None)
        if cached and cached[0] == signature:
            return cached[1]
        values = set(cached[1] if cached else ())

        def walk(node):
            if isinstance(node, dict):
                for key, item in node.items():
                    if isinstance(item, str) and len(item) >= 12 and self._TOKEN_FIELD_RE.match(str(key)):
                        values.add(item)
                    else:
                        walk(item)
            elif isinstance(node, list):
                for item in node:
                    walk(item)

        for path, *_changed in signature:
            with contextlib.suppress(Exception):
                with open(path, "rb") as fh:
                    walk(json.loads(fh.read(1_000_000)))
        self._sub_tokens_cache = (signature, sorted(values))
        return self._sub_tokens_cache[1]

    def _secret_values_cached(self) -> list:
        now = time.monotonic()
        cached = getattr(self, "_secret_cache", None)
        if not cached or now - cached[0] > 3:
            cached = self._secret_cache = (now, self._bridge_known_secrets())
        return cached[1]

    def _register_secret_source(self) -> None:
        self._secret_cache = None
        _set_secret_source(self._secret_values_cached)

    def _bridge_known_secrets(self) -> list:
        out = set()

        def take(value, from_option=False):
            if isinstance(value, (list, tuple, set)):
                for item in value:
                    take(item, from_option)
                return
            if not isinstance(value, str):
                return
            parts = [part.strip().strip("'\"") for part in re.split(r"[\s,;|]+", value)]
            parts = [part for part in parts if part]
            for part in parts:
                if (len(part) >= 12 and not part.lower().startswith(("http://", "https://"))
                        and not re.fullmatch(r"[a-z][a-z_.\-]*", part)):
                    word = part.strip("()[]«».,:!?#")
                    if (from_option and len(parts) > 1 and word.replace("-", "").isalpha()
                            and (not word.isascii() or word.istitle())):
                        continue
                    out.add(part)

        with contextlib.suppress(Exception):
            for name in list(self.config.keys()):
                if self._KNOWN_SECRET_OPTION_RE.search(str(name)):
                    with contextlib.suppress(Exception):
                        take(self.config[name], from_option=True)
        with contextlib.suppress(Exception):
            own = self._own_proxy_raw()
            if own:
                parsed_own = urlparse(own)
                if own.lower().startswith("vless://"):
                    take([own, parsed_own.username or ""])
                elif parsed_own.password:
                    take([parsed_own.password])
        for name in ("proxy", "keycheck_proxy", "ag_unlocker_proxy"):
            with contextlib.suppress(Exception):
                raw = str(self.config.get(name, "") or "").strip()
                parsed_proxy = urlparse(raw if "://" in raw else f"http://{raw}")
                if parsed_proxy.password:
                    out.add(parsed_proxy.netloc)
                    take([parsed_proxy.password])
        with contextlib.suppress(Exception):
            out.update(self._subscription_tokens())
        with contextlib.suppress(Exception):
            take(getattr(self.client, "api_hash", None))
        with contextlib.suppress(Exception):
            take(getattr(getattr(self, "inline", None), "_token", None))
        with contextlib.suppress(Exception):
            key = self.client.session.auth_key.key
            if key:
                out.add(key.hex())
                out.add(base64.b64encode(key).decode())
                out.add(base64.urlsafe_b64encode(key).decode())
        return sorted(out)

    @classmethod
    def _bridge_local_file_values(cls, action: dict) -> list:
        out = []

        def take(v):
            if isinstance(v, (list, tuple)):
                for x in v:
                    take(x)
                return
            if isinstance(v, dict):
                for key in ("path", "file", "url", "src", "filepath", "local_path"):
                    if key in v:
                        take(v[key])
                return
            if not isinstance(v, str):
                return
            t = v.strip()
            if not t or re.match(r"^(https?|tg)://", t, re.I) or re.fullmatch(r"-?\d+", t):
                return
            if ("/" in t or "\\" in t or t.startswith("~") or re.search(r"\.[A-Za-z0-9]{1,8}$", t)
                    or os.path.lexists(t)):
                out.append(t)

        for key in cls._BRIDGE_FILE_KEYS:
            if key in (action or {}):
                take(action[key])
        return out

    def _bridge_file_guard(self, action_name: str, action: dict) -> bool:
        action = action or {}
        if action_name == "telegram_eval":
            return not self._eval_sandbox_ready()
        self._bridge_command_guard(action_name, action)
        files = self._bridge_local_file_values(action)
        for value in files:
            reason = self._bridge_secret_file_reason(value)
            if reason:
                raise BridgeActionError(
                    "SECRET_FILE",
                    f"Refused: '{reason}' is a secret on the server (session, keys or logins). It is never sent "
                    "or read through the bridge. Nothing was done.",
                )
        return bool(files)

    def _bridge_command_prefixes(self) -> list:
        prefixes = set()
        with contextlib.suppress(Exception):
            prefixes.add(str(self.get_prefix() or ""))
        with contextlib.suppress(Exception):
            prefixes.update(str(p) for p in utils.user_prefixes(self.db, "heroku.main"))
        with contextlib.suppress(Exception):
            raw = self.db.get("heroku.main", "command_prefix", "")
            prefixes.update(str(p) for p in (raw if isinstance(raw, (list, tuple)) else [raw]))
        return sorted(p for p in prefixes if p) or ["."]

    def _bridge_layout_table(self) -> dict:
        with contextlib.suppress(Exception):
            import heroku.dispatcher as _core_dispatcher

            table = getattr(_core_dispatcher, "_LAYOUT_TRANSLATION", None)
            if isinstance(table, dict) and table:
                return table
        return self._BRIDGE_LAYOUT_TRANSLATION

    def _bridge_command_exists(self, name: str) -> bool:
        modules = getattr(self, "allmodules", None)
        try:
            _text, handlers = modules.dispatch_candidates(name)
            return bool(handlers)
        except Exception:
            return True

    def _bridge_text_is_command(self, text: str) -> bool:
        raw = str(text or "")
        variants = {raw}
        with contextlib.suppress(Exception):
            from herokutl.extensions import html as _tl_html

            variants.add(_tl_html.parse(raw)[0])
        with contextlib.suppress(Exception):
            from herokutl.extensions import markdown as _tl_md

            variants.add(_tl_md.parse(raw)[0])
        prefixes = sorted(self._bridge_command_prefixes(), key=len, reverse=True)
        table = self._bridge_layout_table()
        for variant in variants:
            body = str(variant or "").lstrip()
            for prefix in prefixes:
                for typed, switched in ((prefix, False), (prefix.translate(table), True)):
                    if not typed or not body.startswith(typed):
                        continue
                    msg = body.translate(table) if switched else body
                    rest = msg[len(prefix):].strip()
                    if not rest:
                        continue
                    command = rest.split(maxsplit=1)[0].split("@", 1)[0]
                    if command and self._bridge_command_exists(command):
                        return True
        return False

    def _bridge_command_guard(self, action_name: str, action: dict) -> None:
        name = self._normalize_codex_tg_action_name(action_name)
        scheduled = name in {"telegram_scheduled_send", "telegram_message_edit"} or any(
            ("schedul" in str(k).lower() or "quick_reply" in str(k).lower()) and v for k, v in (action or {}).items()
        )
        if not scheduled:
            return
        texts = []

        def take(v):
            if isinstance(v, str):
                texts.append(v)
            elif isinstance(v, (list, tuple)):
                for x in v:
                    take(x)
            elif isinstance(v, dict):
                for k2, v2 in v.items():
                    if self._BRIDGE_TEXT_KEY_RE.search(str(k2)):
                        take(v2)

        for key, val in (action or {}).items():
            if self._BRIDGE_TEXT_KEY_RE.search(str(key)):
                take(val)
        for text in texts:
            if self._bridge_text_is_command(text):
                raise BridgeActionError(
                    "COMMAND_TEXT",
                    "Refused: this scheduled or edited message would be run as the owner's own userbot command when "
                    f"Telegram publishes it (prefix {', '.join(self._bridge_command_prefixes())}, also typed in the "
                    "other keyboard layout or wrapped in formatting). Nothing was done.",
                )

    async def _bridge_guarded_peers(self) -> dict:
        out = {}
        bot_id = getattr(getattr(self, "inline", None), "bot_id", None)
        if isinstance(bot_id, int) and bot_id > 0:
            out[bot_id] = ("own", "the userbot's own inline bot runs the owner's forms and commands (confirmations, "
                                  "settings, terminal) - the model never talks to it or presses its buttons")
        cache = getattr(self, "_bridge_sensitive_bot_cache", None)
        if not cache or time.time() - cache[0] > 12 * 3600:
            found = {BRIDGE_BOTFATHER_ID: "@BotFather"}
            unknown = []
            for username in BRIDGE_SENSITIVE_BOTS:
                try:
                    uid = int(await asyncio.wait_for(self.client.get_peer_id(username), timeout=10))
                except ValueError:
                    continue
                except Exception as e:
                    logger.warning("Gemini bridge: could not look up @%s, will retry: %s", username, e)
                    unknown.append(username)
                    continue
                if uid > 0:
                    found.setdefault(uid, f"@{username}")
            stamp = time.time()
            if unknown:
                for uid, label in (cache[1] if cache else {}).items():
                    found.setdefault(uid, label)
                stamp -= 12 * 3600 - 600
            cache = (stamp, found)
            self._bridge_sensitive_bot_cache = cache
        for uid, label in cache[1].items():
            out.setdefault(uid, ("sensitive", f"{label} holds money or bot tokens - eval doesn't talk to it; the "
                                              "bridge does it only after the owner's button"))
        for key in self._bridge_secret_chat_keys():
            out[key] = ("secret", "Heroku's own service channel (database backups with keys, logs, KeyScanner finds) "
                                  "is off-limits for the model")
        return out

    async def _bridge_hidden_from_lookup(self) -> frozenset:
        hidden = set(self._bridge_secret_chat_keys())
        hidden.update(await self._bridge_guarded_peers())
        hidden.update(self._bridge_parse_chat_list(self.config["bridge_blocked_chats"])[0])
        return frozenset(hidden)

    async def _bridge_eval_limits(self) -> tuple:
        guarded = await self._bridge_guarded_peers()
        blocked = {uid: why for uid, (_kind, why) in guarded.items()}
        hidden = set(guarded)
        for key in self._bridge_parse_chat_list(self.config["bridge_blocked_chats"])[0]:
            blocked.setdefault(key, "this chat is closed for the Telegram bridge")
            hidden.add(key)
        return blocked, frozenset(hidden)

    def _bridge_real_server_file(self, given: str, resolved: str) -> str:
        real = os.path.realpath(resolved)
        reason = self._bridge_secret_file_reason(given) or self._bridge_secret_file_reason(real)
        if reason:
            raise BridgeActionError(
                "SECRET_FILE",
                f"Refused: '{reason}' is a secret on the server (session, keys or logins). It is never sent "
                "or read through the bridge. Nothing was done.",
            )
        return real

    async def _bridge_read_server_file(self, real: str) -> bytes:
        data = await asyncio.to_thread(_read_checked_file, real)
        if self._bridge_secret_reason(real):
            if not self._media_head_matches(os.path.splitext(real)[1].lower(), data[:16]):
                raise BridgeActionError("SECRET_FILE", "Refused: the file changed after the check. Nothing was done.")
        return data

    def _bridge_secret_chat_keys(self) -> frozenset:
        keys = set()
        with contextlib.suppress(Exception):
            cid = self.db.get("heroku.forums", "channel_id", 0)
            if cid:
                keys.add(self._bridge_chat_key(int(cid)))
        with contextlib.suppress(Exception):
            logchat = getattr(getattr(self, "allmodules", None), "logchat", None)
            if logchat:
                keys.add(self._bridge_chat_key(logchat if isinstance(logchat, int) else get_peer_id(logchat)))
        return frozenset(k for k in keys if k)

    def _bridge_drop_secret_chats(self, matches: list) -> list:
        secret = set(self._bridge_secret_chat_keys()) | {BRIDGE_BOTFATHER_ID}
        cache = getattr(self, "_bridge_sensitive_bot_cache", None)
        if cache:
            secret.update(cache[1])
        out = []
        for item in matches:
            peer = item.get("peer") if isinstance(item, dict) else None
            if peer is not None and peer != "me" and type(peer).__name__ != "InputPeerSelf":
                try:
                    if self._bridge_chat_key(peer) in secret:
                        continue
                except Exception as e:
                    logger.warning("Gemini bridge: a search result that could not be checked was left out: %s", e)
                    continue
            out.append(item)
        return out

    def _bridge_secret_document_name(self, message) -> str:
        document = (getattr(getattr(message, "media", None), "document", None) or getattr(message, "document", None)
                    or (message if hasattr(message, "attributes") else None))
        rich_documents = getattr(getattr(message, "rich_message", None), "documents", None)
        for item in [document, *(rich_documents or [])]:
            for attr in getattr(item, "attributes", None) or []:
                name = str(getattr(attr, "file_name", "") or "")
                if name and self._BRIDGE_SECRET_NAME_RE.search(name):
                    return name
        return ""

    def _bridge_check_resend(self, items) -> None:
        known = self._bridge_known_secrets()
        for item in items or []:
            message = item.get("message") if isinstance(item, dict) else item
            name = self._bridge_secret_document_name(message)
            if name:
                raise BridgeActionError(
                    "SECRET_FILE",
                    f"Refused: '{name}' is a secret file (session, config or a database backup). It never leaves "
                    "through the bridge. Nothing was done.",
                )
            text = str(getattr(message, "message", None) or getattr(message, "text", None) or "")
            plain = self._rich_plain_text(message)
            if self._bridge_text_is_secret(text, known) or self._bridge_text_is_secret(plain, known):
                raise BridgeActionError(
                    "SECRET_TEXT",
                    "Refused: this message carries a secret of this userbot (API key, token). It never leaves through "
                    "the bridge. Nothing was done.",
                )

    async def _bridge_check_resend_whole(self, items) -> None:
        messages = await self._rich_full_messages(items)
        if any(getattr(getattr(m, "rich_message", None), "part", False) for m in messages):
            raise BridgeActionError(
                "UNCHECKED_MESSAGE",
                "Refused: Telegram did not return the whole long message, so it could not be checked for secrets. "
                "Nothing was done.",
            )
        self._bridge_check_resend(messages)

    _BRIDGE_EGRESS_READS = frozenset({
        "telegram_web_search", "telegram_web_fetch", "web.search", "web.fetch", "utility.web_search",
        "utility.web_fetch", "telegram_inline_query", "telegram_ask_user",
    })
    _BRIDGE_SENDING_FIELDS = ("reply_text", "send", "send_to", "deliver_to", "deliver_target", "forward_to",
                              "reply_with_translation")

    def _bridge_text_is_secret(self, value, known=None) -> bool:
        known = self._bridge_known_secrets() if known is None else known
        if known:
            if isinstance(value, (bytes, bytearray)):
                if any(k.encode() in value for k in known):
                    return True
            elif isinstance(value, str) and any(k in view for view in _shape_views(value) for k in known):
                return True
        return _has_secret_shape(value)

    def _bridge_outgoing_secret_guard(self, action_name: str, action: dict) -> None:
        name = self._normalize_codex_tg_action_name(action_name)
        effect = (self._bridge_action_specs().get(name) or {}).get("effect", "write")
        sends_text = any((action or {}).get(key) for key in self._BRIDGE_SENDING_FIELDS)
        if effect == "read" and name not in self._BRIDGE_EGRESS_READS and not sends_text:
            return
        known = self._bridge_known_secrets()
        found = []

        def walk(value, depth=0):
            if found or depth > 8:
                return
            if isinstance(value, (str, bytes, bytearray)):
                if self._bridge_text_is_secret(value, known):
                    found.append(True)
            elif isinstance(value, dict):
                for k2, v2 in value.items():
                    if not str(k2).startswith("_"):
                        walk(v2, depth + 1)
            elif isinstance(value, (list, tuple)):
                for v2 in value:
                    walk(v2, depth + 1)

        walk({k: v for k, v in (action or {}).items() if not str(k).startswith("_")})
        if found:
            raise BridgeActionError(
                "SECRET_TEXT",
                "Refused: the action carries a secret of this userbot (API key, token, session). It never leaves "
                "through the bridge. Nothing was done.",
            )

    def _bridge_scrub_result(self, result):
        known = self._bridge_known_secrets()

        def clean(text: str) -> str:
            if gnx_eval_worker and known:
                text = gnx_eval_worker.scrub_known(text, known)
            return _scrub_secrets(text)

        def deep(value, depth=0):
            if depth > 12:
                return value
            if isinstance(value, _PictureB64):
                return value
            if isinstance(value, str):
                return clean(value)
            if isinstance(value, dict):
                return {k: deep(v, depth + 1) for k, v in value.items()}
            if isinstance(value, list):
                return [deep(v, depth + 1) for v in value]
            return value

        if isinstance(result, BridgeResult):
            return BridgeResult(clean(str(result)), data=deep(result.data), ok=result.ok, status=result.status,
                                effect=result.effect, error=deep(result.error))
        if isinstance(result, str):
            return clean(result)
        return deep(result)

    _OWN_BOT_LOCAL_ACTIONS = frozenset({
        "telegram_rich_attach",
        "telegram_ask_user",
        "telegram_agent_thinking_note",
        "telegram_agent_context_clear",
        "telegram_agent_context_prune",
        "telegram_agent_session_new",
        "telegram_agent_session_list",
        "telegram_agent_session_use",
        "telegram_skill_list",
        "telegram_skill_create",
        "telegram_skill_get",
        "telegram_skill_delete",
        "telegram_skill_clear",
    })

    _EXPLICIT_DEST_KEYS = ("deliver_target", "send_to", "deliver_to", "forward_to")

    async def _bridge_critical_reason(self, ctx, action_name: str, action: dict) -> str:
        action = action or {}
        reason = BRIDGE_CRITICAL_ACTIONS.get(action_name, "")
        refs = [*(getattr(ctx, "send_targets", None) or [])]
        has_explicit_dest = any(
            str(action.get(k) or "").strip() and str(action.get(k) or "").strip().lower() not in {"current_chat", "this_chat", "here", "current"}
            for k in self._EXPLICIT_DEST_KEYS
        )
        raw_target = str(action.get("target") or action.get("peer") or action.get("chat") or "").strip().lower()
        target_is_implicit_current = raw_target in {"", "current_chat", "this_chat", "here", "current"}
        if not (has_explicit_dest and target_is_implicit_current and getattr(ctx, "is_current_chat", False)):
            refs.append(getattr(ctx, "target_peer", None))
        for key in (*BRIDGE_CHAT_REF_KEYS, *self._BRIDGE_BOT_REF_KEYS):
            if has_explicit_dest and target_is_implicit_current and key in {"target", "peer", "chat"}:
                continue
            value = action.get(key)
            refs.extend(value if isinstance(value, list) else [value])
        if action_name == "telegram_inline_query" and not any(action.get(k) for k in self._BRIDGE_BOT_REF_KEYS):
            for src in (action.get("query"), action.get("q"), action.get("text"), getattr(ctx, "request_text", "")):
                m = re.search(r"@([A-Za-z][A-Za-z0-9_]{3,31})", str(src or ""))
                if m:
                    refs.append("@" + m.group(1))
                    break
        keys = set()
        for ref in refs:
            if ref in (None, ""):
                continue
            with contextlib.suppress(Exception):
                resolved = await self._bridge_resolve_chat_ref(ref, ctx)
                if resolved is not None:
                    keys.add(resolved)
        if not keys:
            return reason
        guarded = await self._bridge_guarded_peers()
        effect = (self._bridge_action_specs().get(action_name) or {}).get("effect", "write")
        for key in keys:
            kind, _why = guarded.get(key, ("", ""))
            if kind == "secret":
                raise BridgeActionError(
                    "SECRET_CHAT",
                    "Refused: this is Heroku's own service channel (database backups with keys, logs) - the bridge "
                    "never reads or writes it. Nothing was done.",
                )
            if kind == "own" and action_name not in self._OWN_BOT_LOCAL_ACTIONS and (effect != "read" or action_name == "telegram_inline_query"):
                raise BridgeActionError(
                    "OWN_BOT",
                    "Refused: this is the userbot's own inline bot - its buttons and inline commands are the owner's "
                    "confirmations, settings and terminal, so the bridge never writes to it. Nothing was done.",
                )
            if kind == "sensitive":
                label = next((lbl for uid, lbl in self._bridge_sensitive_bot_cache[1].items() if uid == key), "бот")
                return reason or f"{label}: бот с деньгами или токенами"
        return reason

    def _requires_agent_tool_confirmation(self, action_name: str, action: dict) -> bool:
        if self._is_yolo_active():
            return False
        if self._normalize_codex_tg_action_name(action_name) == "telegram_eval" and self._eval_sandbox_ready():
            return False
        level = self._agent_tool_confirmation_level(self._normalize_codex_tg_action_name(action_name), action or {})
        if not level:
            return False
        thresh = str(self.config.get("bridge_confirm_threshold", "medium")).lower()
        if thresh in {"never", "off", "none", "yolo", "false"}:
            return False
        if level == "high":
            return True
        rank = {"low": 1, "medium": 2, "high": 3}
        return rank.get(level, 3) >= rank.get(thresh, 2)

    async def _agent_tool_confirm_callback(self, call: InlineCall, token: str, approved: bool):
        if not self._bridge_is_owner(self._bridge_call_sender_id(call)):
            return
        await self._safe_answer_call(call, "✅ Разрешено" if approved else "✖️ Отклонено")
        logger.info("bridge: confirm callback token=%s approved=%s", str(token)[:8], bool(approved))
        future = self._agent_tool_confirmation_waiters.get(str(token))
        if future is None or future.done():
            return
        future.set_result(bool(approved))
        for entry in list(getattr(self, "active_codex_runs", {}).values()):
            state = (entry or {}).get("state")
            if isinstance(state, dict) and state.get("agent_confirm_token") == token:
                state.pop("agent_confirm_token", None)
                state.pop("agent_confirm_action", None)
        if str(token) in (getattr(self, "_agent_tool_confirm_embedded", None) or ()):
            return
        text = "<b>Action approved</b>" if approved else "<b>Action cancelled</b>"
        with contextlib.suppress(Exception):
            await self._safe_edit_entity(call, text, reply_markup=None)

    @staticmethod
    def _bridge_user_request(payload: dict) -> str:
        if "user_request_text" in payload:
            return str(payload.get("user_request_text") or "").strip()
        if payload.get("reply_context"):
            return ""
        return str(payload.get("text") or "").strip()

    async def _bridge_check_custom_tool(self, name: str, args: dict, current_chat_id, status_entity) -> None:
        blocked, invalid = self._bridge_parse_chat_list(self.config["bridge_blocked_chats"])
        if invalid:
            raise BridgeActionError("CHAT_LIST_INVALID", f"bridge_blocked_chats has entries that are not chat ids: {invalid[:3]}")
        if current_chat_id and self._bridge_chat_key(int(current_chat_id)) in blocked:
            raise BridgeActionError("CHAT_BLOCKED", "This chat is closed for the Telegram bridge")
        if self._get_codex_tg_bridge_mode() != "lookup" and self._is_yolo_active():
            return
        if not await self._confirm_agent_tool_action(status_entity, name, {**args, "action": name}):
            raise BridgeActionError("CONFIRMATION_DENIED", f"Bridge action '{name}' was not confirmed.")
