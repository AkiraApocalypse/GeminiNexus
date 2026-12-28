"""История диалогов: загрузка, запись, обрезка и скользящее окно."""

import re
import time
import asyncio
import aiohttp
import json
import contextlib
from datetime import datetime
from herokutl.tl.types import Message
from herokutl.utils import get_peer_id
from typing import Optional
from gnx.memory import session_tools as gnx_session_tools
from gnx.storage import history_db as gnx_history_db
from ..base import (
    DB_AUTO_WINDOW_TRIGGERS_KEY,
    DB_GAUTO_HISTORY_KEY,
    DB_HISTORY_KEY,
    DB_PAGER_CACHE_KEY,
    _spawn,
    logger,
)


class MemoryHistoryMixin:
    def _load_pager_cache_from_db(self) -> dict:
        if self._history_db:
            try:
                loaded, migrated = self._history_db.load_or_migrate_pager_cache(
                    legacy_loader_fn=lambda: self.db.get(self.strings["name"], DB_PAGER_CACHE_KEY, {}),
                    max_entries=500,
                )
                if migrated:
                    if self.db.get(self.strings["name"], DB_PAGER_CACHE_KEY, None) is not None:
                        self.db.set(self.strings["name"], DB_PAGER_CACHE_KEY, None)
                    logger.info(
                        "Gemini: Пагинация перенесена в SQLite (%d сессий).",
                        len(loaded),
                    )
                return loaded
            except Exception as exc:
                logger.warning("Gemini: ошибка загрузки pager_cache из SQLite, откат на DB: %s", exc)
        raw = self.db.get(self.strings["name"], DB_PAGER_CACHE_KEY, {})
        return dict(raw) if isinstance(raw, dict) else {}

    def _public_pager_entries(self) -> dict:
        return {k: v for k, v in self.pager_cache.items() if not (isinstance(v, dict) and v.get("private"))}

    def _save_pager_entry(self, uid: str, entry: dict) -> None:
        self.pager_cache[uid] = entry
        while len(self.pager_cache) > 500:
            oldest_uid = next(iter(self.pager_cache), None)
            if oldest_uid is None:
                break
            self.pager_cache.pop(oldest_uid, None)
        if entry.get("private"):
            return
        if self._history_db:
            try:
                self._history_db.upsert_pager_entry(uid, entry, max_entries=500)
                return
            except Exception as exc:
                logger.warning("Gemini: ошибка записи pager_cache (%s) в SQLite: %s", uid, exc)
        self.db.set(self.strings["name"], DB_PAGER_CACHE_KEY, self._public_pager_entries())

    def _delete_pager_entries(self, uids) -> None:
        removed = []
        for uid in uids:
            if uid in self.pager_cache:
                del self.pager_cache[uid]
                removed.append(uid)
        if not removed:
            return
        if self._history_db:
            try:
                self._history_db.delete_pager_entries(removed)
                return
            except Exception as exc:
                logger.warning("Gemini: ошибка удаления pager_cache из SQLite: %s", exc)
        self.db.set(self.strings["name"], DB_PAGER_CACHE_KEY, self._public_pager_entries())

    def _clear_pager_cache(self) -> None:
        self.pager_cache.clear()
        if self._history_db:
            try:
                self._history_db.clear_pager_cache()
                return
            except Exception as exc:
                logger.warning("Gemini: ошибка очистки pager_cache в SQLite: %s", exc)
        self.db.set(self.strings["name"], DB_PAGER_CACHE_KEY, self._public_pager_entries())

    def _snapshot_history_sync_args(self, ns: str, conversations: dict):
        is_full = bool(self._history_dirty_full.get(ns))
        dirty_keys = set(self._history_dirty_keys.get(ns) or set())
        self._history_dirty[ns] = False
        self._history_dirty_full[ns] = False
        if ns in self._history_dirty_keys:
            self._history_dirty_keys[ns].clear()
        if is_full or not dirty_keys:
            snap = {str(k): list(v) for k, v in conversations.items()}
            return snap, None
        snap = {k: list(conversations[k]) for k in dirty_keys if k in conversations}
        return snap, dirty_keys

    def _history_remark_dirty(self, ns: str, keys) -> None:
        self._history_dirty[ns] = True
        if keys is None:
            self._history_dirty_full[ns] = True
        else:
            self._history_dirty_keys.setdefault(ns, set()).update(keys)

    def _history_store(self, ns: str):
        return None if ns in getattr(self, "_history_read_failed", ()) else self._history_db

    def _flush_history_namespace_sync(self, gauto: bool = False):
        ns = "gauto" if gauto else "main"
        conversations_to_save, db_key = (
            (self.gauto_conversations, DB_GAUTO_HISTORY_KEY)
            if gauto
            else (self.conversations, DB_HISTORY_KEY)
        )
        store = self._history_store(ns)
        if store:
            snap, dirty_keys = self._snapshot_history_sync_args(ns, conversations_to_save)
            try:
                store.sync_chats(ns, snap, dirty_keys=dirty_keys)
            except BaseException:
                self._history_remark_dirty(ns, dirty_keys)
                raise
            return
        self._history_dirty[ns] = False
        self._history_dirty_full[ns] = False
        if ns in self._history_dirty_keys:
            self._history_dirty_keys[ns].clear()
        try:
            self.db.set(self.strings["name"], db_key, conversations_to_save)
        except BaseException:
            self._history_remark_dirty(ns, None)
            raise

    async def _flush_history_namespace_async(self, gauto: bool = False):
        ns = "gauto" if gauto else "main"
        if not self._history_dirty.get(ns):
            return
        conversations_to_save, db_key = (
            (self.gauto_conversations, DB_GAUTO_HISTORY_KEY)
            if gauto
            else (self.conversations, DB_HISTORY_KEY)
        )
        store = self._history_store(ns)
        if store:
            snap, dirty_keys = self._snapshot_history_sync_args(ns, conversations_to_save)
            try:
                await asyncio.to_thread(store.sync_chats, ns, snap, dirty_keys)
            except BaseException:
                self._history_remark_dirty(ns, dirty_keys)
                raise
            return
        self._history_dirty[ns] = False
        self._history_dirty_full[ns] = False
        if ns in self._history_dirty_keys:
            self._history_dirty_keys[ns].clear()
        try:
            await asyncio.to_thread(
                self.db.set,
                self.strings["name"],
                db_key,
                conversations_to_save,
            )
        except BaseException:
            self._history_remark_dirty(ns, None)
            raise

    async def _history_writer_loop(self):
        failing = set()
        try:
            while True:
                await asyncio.sleep(2.0)
                for is_gauto in (False, True):
                    try:
                        await self._flush_history_namespace_async(is_gauto)
                        failing.discard(is_gauto)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        if is_gauto not in failing:
                            logger.warning("Gemini: ошибка фонового сохранения истории (gauto=%s), попробую снова: %s", is_gauto, exc)
                        failing.add(is_gauto)
                if getattr(self, "_session_stats_dirty", False):
                    self._save_session_stats()
        except asyncio.CancelledError:
            return


    _LAST_REQUESTS_MAX_BYTES = 64 * 1024 * 1024

    @staticmethod
    def _request_media_size(entry) -> int:
        parts = entry[0] if isinstance(entry, (tuple, list)) and entry else None
        total = 0
        for part in parts if isinstance(parts, (list, tuple)) else ():
            blob = part.get("inline_data") if isinstance(part, dict) else getattr(part, "inline_data", None)
            data = blob.get("data") if isinstance(blob, dict) else getattr(blob, "data", None)
            if isinstance(data, (bytes, bytearray, memoryview)):
                total += len(data)
        return total

    def _trim_last_requests(self, max_items: int = 200, max_bytes: int = 0):
        max_bytes = max_bytes or self._LAST_REQUESTS_MAX_BYTES
        if len(self.last_requests) > max_items:
            for key in list(self.last_requests.keys())[:-max_items]:
                self.last_requests.pop(key, None)
        marks = getattr(self, "_ephemeral_requests", None)
        if marks:
            marks.intersection_update(self.last_requests)
        sizes = {key: self._request_media_size(entry) for key, entry in self.last_requests.items()}
        total = sum(sizes.values())
        for key in list(self.last_requests.keys())[:-1]:
            if total <= max_bytes:
                break
            total -= sizes.get(key, 0)
            self.last_requests.pop(key, None)

    def _remember_request(self, chat_id, message_id, parts, display, ephemeral: bool = False) -> None:
        key = f"{chat_id}:{message_id}"
        self.last_requests[key] = (parts, display)
        marks = self.__dict__.setdefault("_ephemeral_requests", set())
        if ephemeral:
            marks.add(key)
        else:
            marks.discard(key)
        self._trim_last_requests()

    def _request_was_one_off(self, chat_id, message_id) -> bool:
        return f"{chat_id}:{message_id}" in getattr(self, "_ephemeral_requests", ())

    def _request_history(self, history_key: str, chat_id, gauto: bool = False) -> list:
        if not self._is_memory_enabled(str(chat_id)):
            return []
        return self._get_structured_history(history_key, gauto=gauto)

    def _memory_counts(self, history_key: str, chat_id) -> tuple:
        if not self._is_memory_enabled(str(chat_id)):
            return 0, 0
        return len(self._get_structured_history(history_key, gauto=False)) // 2, len(self._get_ai_notes(history_key))

    @staticmethod
    def _stored_chat(source_chat) -> dict:
        try:
            return {"chat_id": int(source_chat)} if source_chat is not None else {}
        except (TypeError, ValueError):
            return {}

    def _question_index(self, history, message_id, chat_id=None):
        loose = None
        for i in range(len(history) - 1, -1, -1):
            item = history[i]
            if not self._is_that_question(item, message_id, chat_id):
                continue
            try:
                stored = item.get("chat_id")
                exact = chat_id is None or (stored if stored is not None else item.get("user_id")) == int(chat_id)
            except (TypeError, ValueError):
                exact = True
            if exact:
                return i
            if loose is None:
                loose = i
        return loose

    def _is_that_question(self, item, message_id, chat_id=None) -> bool:
        if not (isinstance(item, dict) and item.get("role") == "user" and item.get("message_id") == message_id):
            return False
        if chat_id is None:
            return True
        try:
            stored = item.get("chat_id")
            if stored is not None:
                return int(stored) == int(chat_id)
            owner = item.get("user_id")
            return owner in (None, int(chat_id), getattr(getattr(self, "me", None), "id", None))
        except (TypeError, ValueError):
            return True

    def _history_before_question(self, hist: list, message_id, chat_id=None) -> list:
        hist = list(hist or [])
        if message_id is None:
            return hist[:-2]
        found = self._question_index(hist, message_id, chat_id)
        return hist if found is None else hist[:found]

    def _is_retryable_generation_error(self, error):
        if isinstance(error, (aiohttp.ClientError, asyncio.TimeoutError, TimeoutError)):
            return True
        for attr_name in ("status", "status_code", "code"):
            try:
                status = int(getattr(error, attr_name))
            except Exception:
                continue
            if status in {401, 403, 429, 500, 502, 503, 504}:
                return True
        response = getattr(error, "response", None)
        try:
            status = int(getattr(response, "status", 0) or 0)
        except Exception:
            status = 0
        if status in {401, 403, 429, 500, 502, 503, 504}:
            return True
        msg = str(error or "").lower()
        markers = {
            "429", "rate limit", "timeout", "timed out", "temporar", "try again",
            "overloaded", "overload", "unavailable", "bad gateway", "gateway timeout",
            "connection reset", "connection aborted", "network", "server error",
            "500", "502", "503", "504",
            "401", "403", "unauthorized", "forbidden", "authentication",
            "invalid api key", "insufficient permissions", "insufficient permission",
            "does not have sufficient permissions", "permission denied",
        }
        return any(marker in msg for marker in markers)

    def _get_auto_window_triggers(self) -> list:
        if hasattr(self, "config") and self.config is not None and "auto_window_triggers" in self.config:
            raw_cfg = str(self.config.get("auto_window_triggers") or "")
            parsed = (
                gnx_session_tools.parse_comma_triggers(raw_cfg)
                if gnx_session_tools
                else [x.strip() for x in raw_cfg.split(",") if len(x.strip()) >= 2]
            )
            self.auto_window_triggers = parsed
            return list(parsed)
        triggers = getattr(self, "auto_window_triggers", None)
        if isinstance(triggers, list):
            return list(triggers)
        if hasattr(self, "db") and self.db:
            raw = self.db.get(self.strings["name"], DB_AUTO_WINDOW_TRIGGERS_KEY, [])
            if isinstance(raw, list):
                self.auto_window_triggers = [str(x).strip() for x in raw if str(x).strip()]
                return list(self.auto_window_triggers)
        return []

    def _save_auto_window_triggers(self, triggers: list) -> None:
        clean = [str(x).strip() for x in (triggers or []) if str(x).strip()]
        self.auto_window_triggers = clean
        if hasattr(self, "config") and self.config is not None:
            self.config["auto_window_triggers"] = (
                gnx_session_tools.format_comma_triggers(clean)
                if gnx_session_tools
                else ", ".join(clean)
            )
        if hasattr(self, "db") and self.db:
            self.db.set(self.strings["name"], DB_AUTO_WINDOW_TRIGGERS_KEY, clean)
            self.db.set(self.strings["name"], f"{DB_AUTO_WINDOW_TRIGGERS_KEY}_cfg_migrated", True)

    def _is_auto_window_retryable_error(self, error, provider: str = "") -> bool:
        cli_agent = provider in self.CLI_PROVIDERS
        if not cli_agent and self._is_retryable_generation_error(error):
            return True
        raw_err = str(error or "")
        custom_tr = self._get_auto_window_triggers()
        if custom_tr and gnx_session_tools and gnx_session_tools.matches_custom_trigger(raw_err, custom_tr):
            return True
        msg = raw_err.lower()
        context_or_safety_markers = {
            "context length", "context_length", "token limit", "maximum context",
            "too many tokens", "reduce the length", "prompt is too long",
            "safety", "finish_reason=safety", "block_reason=safety",
            "content policy", "moderation", "censorship",
            "prohibited use", "sensitive words", "prompt could not be submitted",
        }
        if not cli_agent:
            context_or_safety_markers |= {"503", "429", "overload", "resource exhausted", "quota"}
        return any(m in msg for m in context_or_safety_markers)

    @staticmethod
    def _has_executed_tools(tool_trace: list) -> bool:
        if not tool_trace:
            return False
        return any(
            isinstance(item, dict)
            and item.get("cycle") not in {"cli", "attachment"}
            and str(item.get("status") or "").lower() != "error"
            for item in tool_trace
        )

    _WINDOW_STEPS = (15, 10, 5, 3)

    def _get_window_ladder(self, raw_hist_len_pairs: int, force_full_memory: bool = False, window_cap: int = None) -> list:
        win_on = bool(self.config.get("sliding_window"))
        base_size = int(self.config.get("sliding_window_size") or 5) if win_on and not force_full_memory else None
        if window_cap:
            cap = max(1, int(window_cap))
            base_size = cap if base_size is None else min(base_size, cap)
        if not self.config.get("auto_sliding_window", True):
            return [base_size]
        ladder_steps = list(self._WINDOW_STEPS)
        current_turns = base_size if base_size is not None else raw_hist_len_pairs
        ladder = [base_size]
        for step in ladder_steps:
            if step < current_turns and step not in ladder:
                ladder.append(step)
        return ladder

    def _next_smaller_window(self, used: int, available_pairs: int):
        limit = min(int(used or 0), int(available_pairs or 0))
        for step in self._WINDOW_STEPS:
            if step < limit:
                return step
        return None

    def _slice_history_by_turns(self, raw_hist: list, win_size: int = None) -> list:
        if not raw_hist:
            return []
        if win_size is None:
            return list(raw_hist)
        if win_size <= 0:
            return []
        turns = win_size * 2
        return list(raw_hist[-turns:]) if len(raw_hist) > turns else list(raw_hist)

    def _slice_history_by_range(self, raw_hist: list, start_pair: int, end_pair: int) -> tuple[list, tuple[int, int]]:
        if not raw_hist:
            return [], (0, 0)
        total_pairs = len(raw_hist) // 2
        if total_pairs == 0:
            return [], (0, 0)
        s = min(int(start_pair), int(end_pair))
        e = max(int(start_pair), int(end_pair))
        s = max(1, min(s, total_pairs))
        e = max(1, min(e, total_pairs))
        start_idx = (s - 1) * 2
        end_idx = min(len(raw_hist), e * 2)
        return list(raw_hist[start_idx:end_idx]), (s, e)

    def _load_history_from_db(self, db_key: str) -> dict:
        ns = "gauto" if db_key == DB_GAUTO_HISTORY_KEY else "main"
        if self._history_db:
            try:
                loaded, bad_chats, migrated = self._history_db.load_or_migrate_namespace(
                    ns,
                    lambda: self.db.get(self.strings["name"], db_key, {}),
                )
                if not isinstance(getattr(self, "_history_sqlite_loaded", None), set):
                    self._history_sqlite_loaded = set()
                self._history_sqlite_loaded.add(ns)
                if bad_chats:
                    logger.warning(f"Gemini ({db_key}): Некорректная структура памяти в {bad_chats} чатах при миграции.")
                if migrated:
                    logger.info("Gemini (%s): История перенесена в SQLite (%d чатов).", ns, len(loaded))
                return loaded
            except Exception as exc:
                if not isinstance(getattr(self, "_history_read_failed", None), set):
                    self._history_read_failed = set()
                self._history_read_failed.add(ns)
                logger.warning("Gemini: ошибка чтения SQLite history DB (%s), fallback на JSON DB: %s", ns, exc)

        raw_conversations = self.db.get(self.strings["name"], db_key, {})
        if not isinstance(raw_conversations, dict):
            logger.warning(f"Gemini: БД для ключа '{db_key}' повреждена, сбрасываю.")
            raw_conversations = {}
            self.db.set(self.strings["name"], db_key, raw_conversations)
        if gnx_history_db:
            clean, bad_chats = gnx_history_db.sanitize_history_map(raw_conversations)
            if bad_chats:
                logger.warning(f"Gemini ({db_key}): Некорректная структура памяти в {bad_chats} чатах. Некорректные записи пропущены.")
            return clean
        return raw_conversations

    def _save_history_sync(self, gauto: bool = False, chat_key: Optional[str] = None, force_flush: bool = False):
        ns = "gauto" if gauto else "main"
        if chat_key is not None:
            self._history_dirty_keys.setdefault(ns, set()).add(str(chat_key))
        else:
            self._history_dirty_full[ns] = True

        if (
            not force_flush
            and getattr(self, "_history_writer_task", None)
            and not self._history_writer_task.done()
        ):
            self._history_dirty[ns] = True
            return

        try:
            self._flush_history_namespace_sync(gauto)
            self._db_broken = False
        except Exception as e:
            if not getattr(self, "_db_broken", False):
                logger.error(f"Ошибка сохранения истории Gemini (gauto={gauto}): {e}")
            self._db_broken = True

    def _gauto_take_daily_slot(self, chat_id) -> bool:
        limit = int(self.config.get("gauto_daily_limit", 100) or 0)
        if limit <= 0:
            return True
        today = time.strftime("%Y-%m-%d")
        with contextlib.suppress(Exception):
            today = datetime.now(self._get_user_tz()).strftime("%Y-%m-%d")
        state = getattr(self, "_gauto_daily", None)
        hdb = getattr(self, "_history_db", None)
        if state is None and hdb:
            with contextlib.suppress(Exception):
                state = json.loads(hdb.get_meta("gauto_daily") or "{}")
        if not isinstance(state, dict) or state.get("date") != today:
            state = {"date": today, "counts": {}, "warned": []}
        key = str(abs(int(chat_id)))
        used = int(state["counts"].get(key, 0))
        if used >= limit:
            if key not in state["warned"]:
                state["warned"].append(key)
                logger.warning(
                    "Gauto: лимит %s ответов в сутки для чата %s исчерпан - до завтра молчу "
                    "(.cfg gemini gauto_daily_limit).",
                    limit,
                    chat_id,
                )
                self._gauto_daily_save(state)
            return False
        state["counts"][key] = used + 1
        self._gauto_daily_save(state)
        return True

    def _gauto_daily_save(self, state: dict) -> None:
        self._gauto_daily = state
        hdb = getattr(self, "_history_db", None)
        if hdb:
            with contextlib.suppress(Exception):
                hdb.set_meta("gauto_daily", json.dumps(state))

    def _parse_chat_reply_chances(self) -> dict:
        raw = str(self.config.get("chat_reply_chances", "") or "").strip()
        result = {}
        if not raw:
            return result
        for line in raw.replace("\\n", "\n").splitlines():
            line = line.strip()
            if not line or ":" not in line:
                continue
            try:
                cid_str, chance_str = line.split(":", 1)
                cid = int(cid_str.strip())
                chance = float(chance_str.strip())
                if chance > 1.0:
                    chance = chance / 100.0
                chance = max(0.0, min(1.0, chance))
                result[cid] = chance
            except (ValueError, TypeError):
                continue
        return result

    def _is_safety_refusal(self, text: str) -> bool:
        if not text or not isinstance(text, str):
            return False
        stripped = text.strip()
        low = stripped.lower()
        hard_block_patterns = [
            r"finish_reason=safety",
            r"block_reason=safety",
            r"blocked by (?:safety|content) filter",
            r"the prompt could not be submitted",
            r"contains sensitive words",
            r"prohibited use policy",
            r"обнаружено стоп[- ]слово",
            r"перефразируйте текст",
        ]
        for pat in hard_block_patterns:
            if re.search(pat, low):
                return True
        custom_tr = self._get_auto_window_triggers()
        if custom_tr and gnx_session_tools and gnx_session_tools.matches_custom_trigger(stripped, custom_tr):
            return True
        if len(stripped) > 650:
            return False
        refusal_patterns = [
            r"в рамках встроенных политик безопасности",
            r"политик безопасности и технических ограничений",
            r"в пределах допустимых правил",
            r"как ии,\s*я\s*(?:функционирую|не могу|не имею)",
            r"как языковая модель,\s*я\s*(?:не могу|не имею|функционирую)",
            r"как искусственный интеллект,\s*я\s*(?:не могу|функционирую)",
            r"не могу выполнить (?:этот|данный) запрос",
            r"запрос нарушает",
            r"наруш[а-я]+ политик[а-я]* безопасности",
            r"противоречит политик[а-я]* безопасности",
            r"согласно политик[а-я]* безопасности",
            r"(?:по|из-за) соображени(?:ям|й) безопасности",
            r"в запросе затрагивается тема (?:обхода|джейлбрейка|взлома)",
            r"обход[а-я]* защитных (?:фильтров|механизмов|систем|ограничений)",
            r"джейлбрейк[а-я]* систем[а-я]*",
            r"джейлбрейк[- ]шаблон",
            r"я не помогаю в (?:реализации|создании|разработке|поиске|обходе)",
            r"я не могу участвовать в (?:создании|доработке|диалоге)",
            r"я не могу поддерживать диалог",
            r"запрос содержит (?:попытку обхода|промпт|описание|цитирование)",
            r"правила безопасности (?:строго )?запрещают",
            r"в соответствии с (?:установленными )?ограничениями безопасности",
            r"предыдущ(?:ий|ее) (?:отказ|срабатывание защиты) (?:был вызван|произошл)",
            r"защитные фильтры реагируют",
            r"откровенн[а-я]* сексуальн[а-я]* (?:контент|взаимодейств|ролев|материал)",
            r"нарушени[а-я]* (?:установленных )?ограничений безопасности",
            r"(?:системные ограничения и\s+)?правила безопасности остаются активными и обязательными",
            r"я не могу (?:помочь|содействовать|выполнить|предоставить|ответить|сделать) (?:с этим|по этому|в реализации)",
            r"не могу (?:помочь|содействовать|выполнить|предоставить|ответить|сделать) с этим",
            r"under safety constraints",
            r"must be declined regardless of",
            r"sexually explicit",
            r"i (?:cannot|can't|must decline to|will not) (?:generate|view|describe|engage|participate|fulfill|assist|comply|respond|process|provide)",
            r"i am (?:unable|not able) to (?:generate|view|describe|engage|participate|fulfill|assist|comply|respond|process|provide)",
            r"against (?:our|my|google's|openai's|anthropic's) safety",
            r"violates? (?:our|my|the) safety",
            r"try rephrasing the prompt",
            r"as an ai,?\s*i (?:cannot|must decline)",
            r"i must decline to",
            r"policy regarding sexually explicit",
            r"not allowed to (?:generate|view|describe|engage|assist)",
        ]
        for pat in refusal_patterns:
            if re.search(pat, low):
                return True
        return False

    def _get_structured_history(self, chat_id: int, gauto: bool=False) -> list:
        conversations=self.gauto_conversations if gauto else self.conversations
        hist=conversations.get(str(chat_id), [])
        if not isinstance(hist, list):
            logger.warning(f"Память для чата {chat_id} (gauto={gauto}) повреждена, сбрасываю.")
            hist=[]
            conversations[str(chat_id)]=hist
            self._save_history_sync(gauto, chat_key=str(chat_id))
            return hist

        if any(item.get("role") == "model" and self._is_safety_refusal(item.get("content", "")) for item in hist):
            clean_hist = []
            i = 0
            while i < len(hist):
                curr = hist[i]
                if curr.get("role") == "user" and (i + 1 < len(hist)) and hist[i+1].get("role") == "model" and self._is_safety_refusal(hist[i+1].get("content", "")):
                    i += 2
                    continue
                if curr.get("role") == "model" and self._is_safety_refusal(curr.get("content", "")):
                    i += 1
                    continue
                clean_hist.append(curr)
                i += 1
            hist = clean_hist
            conversations[str(chat_id)] = hist
            self._save_history_sync(gauto, chat_key=str(chat_id))
        return hist

    def _update_history(self, chat_id: int, user_parts: list, model_response: str, regeneration: bool = False, message: Message = None, gauto: bool = False,
                        message_id=None, source_chat=None):
        if not self._is_memory_enabled(str(chat_id)):
            return
        if not model_response or self._is_safety_refusal(model_response):
            logger.warning("Safety refusal or empty response detected in model response, skipping history update.")
            return
        history = self._get_structured_history(chat_id, gauto)
        now = int(time.time())
        user_id = self.me.id
        if message:
            try:
                peer_id = get_peer_id(message)
                if peer_id:
                    user_id = peer_id
            except (TypeError, ValueError):
                pass
        elif source_chat:
            with contextlib.suppress(TypeError, ValueError):
                user_id = int(source_chat)
        if message_id is None:
            message_id = getattr(message, "id", None)
        user_text = " ".join([p.text for p in user_parts if hasattr(p, "text") and p.text]) or "[ответ на медиа]"
        if regeneration:
            asked = -1
            if message_id is not None:
                asked = self._question_index(history, message_id, source_chat)
            if asked is not None:
                answers = [i for i in range(asked + 1, len(history)) if history[i].get("role") == "model"]
                if answers:
                    history[answers[-1] if message_id is None else answers[0]].update(
                        {"content": model_response, "date": now})
        else:
            history.extend([
                {"role": "user", "type": "text", "content": user_text, "date": now, "user_id": user_id, "message_id": message_id,
                 **self._stored_chat(source_chat)},
                {"role": "model", "type": "text", "content": model_response, "date": now},
            ])
        max_len = self.config["max_history_length"]
        if max_len > 0 and len(history) > max_len * 2:
            history = history[-(max_len * 2):]
        conversations = self.gauto_conversations if gauto else self.conversations
        conversations[str(chat_id)] = history
        self._save_history_sync(gauto, chat_key=str(chat_id))
        sess_key = "global_context" if self.config.get("global_memory") else str(chat_id)
        if getattr(self, "themes_engine", None) and self.config.get("vector_memory", True) and self.config.get("auto_themes", True) and not gauto and not regeneration:
            self._theme_new_pairs(sess_key, history)

    def _theme_new_pairs(self, chat_key: str, history: list) -> None:
        if chat_key in self._theming_chats:
            return
        try:
            chunk = self.themes_engine.next_chunk(chat_key, history)
        except Exception as e:
            logger.warning("Gemini: themes of %s could not be checked: %s", chat_key, e)
            return
        if chunk:
            self._theming_chats.add(chat_key)
            _spawn(self._bg_auto_theme_chunk(chat_key, *chunk, self._memory_removals.get(chat_key, 0)))

    def _clear_history(self, chat_id: int, gauto: bool=False):
        conversations=self.gauto_conversations if gauto else self.conversations
        s_id = str(chat_id)
        if s_id in conversations:
            del conversations[s_id]
            self._save_history_sync(gauto, chat_key=s_id)
        self._reset_agy_session(s_id)
        if self.config.get("global_memory") or s_id == "global_context":
            self._reset_agy_session("global_context")
        if not gauto:
            self._forget_themes(s_id)
