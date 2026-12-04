"""История диалогов в SQLite."""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
import time
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger("gnx.storage.history_db")


def sanitize_history_map(raw_conversations: object) -> Tuple[Dict[str, List[dict]], int]:
    if not isinstance(raw_conversations, dict):
        return {}, 1
    clean: Dict[str, List[dict]] = {}
    bad_chats = 0
    for key, val in list(raw_conversations.items()):
        s_key = str(key)
        if not isinstance(val, list):
            bad_chats += 1
            clean[s_key] = []
            continue
        filtered: List[dict] = []
        bad_found = False
        for entry in val:
            if isinstance(entry, dict) and "role" in entry and "content" in entry:
                filtered.append(entry)
            else:
                bad_found = True
        if bad_found:
            bad_chats += 1
        clean[s_key] = filtered
    return clean, bad_chats


class HistoryDB:

    def __init__(self, db_path: Path | str):
        self.db_path = str(db_path)
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, timeout=15.0, check_same_thread=False)
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    namespace TEXT NOT NULL,
                    chat_key TEXT NOT NULL,
                    history_json TEXT NOT NULL,
                    msg_count INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY (namespace, chat_key)
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_conv_ns_updated ON conversations (namespace, updated_at DESC)"
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS storage_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS pager_cache (
                    uid TEXT PRIMARY KEY,
                    payload_json TEXT NOT NULL,
                    chat_id INTEGER NOT NULL DEFAULT 0,
                    updated_at INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_pager_updated ON pager_cache (updated_at DESC)"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None

    def get_meta(self, key: str, default: Optional[str] = None) -> Optional[str]:
        with self._lock:
            cur = self._conn.execute("SELECT value FROM storage_meta WHERE key = ?", (str(key),))
            row = cur.fetchone()
            return row[0] if row else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO storage_meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(key), str(value)),
            )
            self._conn.commit()

    def load_namespace(self, namespace: str) -> Dict[str, List[dict]]:
        with self._lock:
            cur = self._conn.execute(
                "SELECT chat_key, history_json FROM conversations WHERE namespace = ?",
                (str(namespace),),
            )
            out: Dict[str, List[dict]] = {}
            for chat_key, raw_json in cur.fetchall():
                try:
                    parsed = json.loads(raw_json)
                except (ValueError, TypeError):
                    parsed = None
                if isinstance(parsed, list):
                    out[str(chat_key)] = [
                        e for e in parsed if isinstance(e, dict) and "role" in e and "content" in e
                    ]
                else:
                    self._keep_unreadable(str(namespace), str(chat_key), raw_json)
            return out

    def _keep_unreadable(self, namespace: str, chat_key: str, raw_json: str) -> None:
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS unreadable_conversations "
            "(namespace TEXT, chat_key TEXT, history_json TEXT, found_at INTEGER)"
        )
        self._conn.execute(
            "INSERT INTO unreadable_conversations SELECT ?, ?, ?, ? WHERE NOT EXISTS ("
            "SELECT 1 FROM unreadable_conversations WHERE namespace = ? AND chat_key = ? AND history_json IS ?)",
            (namespace, chat_key, raw_json, int(time.time()), namespace, chat_key, raw_json),
        )
        self._conn.commit()
        logger.warning(
            "The saved memory of chat %s (%s) is damaged; a copy is kept in the table unreadable_conversations",
            chat_key, namespace,
        )

    def load_or_migrate_namespace(
        self,
        namespace: str,
        legacy_loader_fn: Optional[Callable[[], object]] = None,
    ) -> Tuple[Dict[str, List[dict]], int, bool]:
        ns = str(namespace)
        meta_key = f"migrated:{ns}"
        with self._lock:
            existing = self.load_namespace(ns)
            if self.get_meta(meta_key) == "1":
                return existing, 0, False

            bad_chats = 0
            migrated_now = False
            if legacy_loader_fn is not None:
                raw_legacy = legacy_loader_fn()
                clean_legacy, bad_chats = sanitize_history_map(raw_legacy)
                now = int(time.time())
                rows = []
                for chat_key, msgs in clean_legacy.items():
                    if chat_key not in existing:
                        existing[chat_key] = msgs
                    rows.append((ns, chat_key, json.dumps(existing[chat_key], ensure_ascii=False), len(existing[chat_key]), now))
                if rows:
                    self._conn.executemany(
                        "INSERT INTO conversations (namespace, chat_key, history_json, msg_count, updated_at) "
                        "VALUES (?, ?, ?, ?, ?) "
                        "ON CONFLICT(namespace, chat_key) DO UPDATE SET "
                        "history_json = excluded.history_json, "
                        "msg_count = excluded.msg_count, "
                        "updated_at = excluded.updated_at",
                        rows,
                    )
                migrated_now = True

            self._conn.execute(
                "INSERT INTO storage_meta (key, value) VALUES (?, '1') "
                "ON CONFLICT(key) DO UPDATE SET value = '1'",
                (meta_key,),
            )
            self._conn.commit()
            return existing, bad_chats, migrated_now

    def upsert_chat(self, namespace: str, chat_key: str, messages: List[dict]) -> None:
        ns = str(namespace)
        ck = str(chat_key)
        payload = json.dumps(messages, ensure_ascii=False)
        now = int(time.time())
        with self._lock:
            self._conn.execute(
                "INSERT INTO conversations (namespace, chat_key, history_json, msg_count, updated_at) "
                "VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(namespace, chat_key) DO UPDATE SET "
                "history_json = excluded.history_json, "
                "msg_count = excluded.msg_count, "
                "updated_at = excluded.updated_at",
                (ns, ck, payload, len(messages), now),
            )
            self._conn.commit()

    def delete_chat(self, namespace: str, chat_key: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM conversations WHERE namespace = ? AND chat_key = ?",
                (str(namespace), str(chat_key)),
            )
            self._conn.commit()

    def clear_namespace(self, namespace: str) -> None:
        with self._lock:
            self._conn.execute(
                "DELETE FROM conversations WHERE namespace = ?",
                (str(namespace),),
            )
            self._conn.commit()

    def sync_chats(
        self,
        namespace: str,
        conversations: Dict[str, List[dict]],
        dirty_keys: Optional[Iterable[str]] = None,
    ) -> None:
        ns = str(namespace)
        now = int(time.time())
        with self._lock:
            if dirty_keys is None:
                cur = self._conn.execute(
                    "SELECT chat_key FROM conversations WHERE namespace = ?",
                    (ns,),
                )
                existing_keys = {str(r[0]) for r in cur.fetchall()}
                current_keys = {str(k) for k in conversations.keys()}
                to_delete = existing_keys - current_keys
                to_upsert = current_keys
            else:
                key_set = {str(k) for k in dirty_keys}
                if not key_set:
                    return
                to_delete = {k for k in key_set if k not in conversations}
                to_upsert = {k for k in key_set if k in conversations}

            if to_delete:
                self._conn.executemany(
                    "DELETE FROM conversations WHERE namespace = ? AND chat_key = ?",
                    [(ns, k) for k in to_delete],
                )
            if to_upsert:
                rows = [
                    (
                        ns,
                        k,
                        json.dumps(conversations[k], ensure_ascii=False),
                        len(conversations[k]),
                        now,
                    )
                    for k in to_upsert
                ]
                self._conn.executemany(
                    "INSERT INTO conversations (namespace, chat_key, history_json, msg_count, updated_at) "
                    "VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(namespace, chat_key) DO UPDATE SET "
                    "history_json = excluded.history_json, "
                    "msg_count = excluded.msg_count, "
                    "updated_at = excluded.updated_at",
                    rows,
                )
            self._conn.commit()

    def stats(self, namespace: Optional[str] = None) -> Dict[str, int]:
        with self._lock:
            if namespace is None:
                cur = self._conn.execute("SELECT COUNT(*), COALESCE(SUM(msg_count), 0) FROM conversations")
            else:
                cur = self._conn.execute(
                    "SELECT COUNT(*), COALESCE(SUM(msg_count), 0) FROM conversations WHERE namespace = ?",
                    (str(namespace),),
                )
            chats, msgs = cur.fetchone()
            return {"chats": int(chats or 0), "messages": int(msgs or 0)}

    @staticmethod
    def _safe_chat_id(entry: dict) -> int:
        raw_cid = entry.get("chat_id", 0)
        try:
            return int(raw_cid or 0)
        except (TypeError, ValueError):
            return 0

    def _trim_pager_cache_locked(self, max_entries: int) -> None:
        if max_entries <= 0:
            return
        self._conn.execute(
            """
            DELETE FROM pager_cache
            WHERE uid NOT IN (
                SELECT uid FROM pager_cache
                ORDER BY updated_at DESC, rowid DESC
                LIMIT ?
            )
            """,
            (int(max_entries),),
        )

    def load_or_migrate_pager_cache(
        self,
        legacy_loader_fn: Optional[Callable[[], object]] = None,
        max_entries: int = 500,
    ) -> Tuple[Dict[str, dict], bool]:
        migrated = False
        with self._lock:
            if self.get_meta("migrated:pager_cache") != "1" and legacy_loader_fn is not None:
                raw = legacy_loader_fn()
                if isinstance(raw, dict) and raw:
                    items = [(str(k), v) for k, v in raw.items() if isinstance(v, dict)]
                    if max_entries > 0 and len(items) > max_entries:
                        items = items[-max_entries:]
                    now = int(time.time())
                    rows = [
                        (
                            uid,
                            json.dumps(entry, ensure_ascii=False),
                            self._safe_chat_id(entry),
                            now,
                        )
                        for uid, entry in items
                    ]
                    self._conn.executemany(
                        """
                        INSERT OR REPLACE INTO pager_cache (uid, payload_json, chat_id, updated_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        rows,
                    )
                    self._trim_pager_cache_locked(max_entries)
                self._conn.execute(
                    "INSERT OR REPLACE INTO storage_meta (key, value) VALUES (?, ?)",
                    ("migrated:pager_cache", "1"),
                )
                self._conn.commit()
                migrated = True

            cur = self._conn.execute(
                """
                SELECT uid, payload_json
                FROM pager_cache
                ORDER BY updated_at DESC, rowid DESC
                LIMIT ?
                """,
                (max(1, int(max_entries)),),
            )
            rows_desc = cur.fetchall()

        result: Dict[str, dict] = {}
        for uid, payload_json in reversed(rows_desc):
            try:
                parsed = json.loads(payload_json)
            except Exception:
                continue
            if isinstance(parsed, dict):
                result[str(uid)] = parsed
        return result, migrated

    def upsert_pager_entry(self, uid: str, entry: dict, max_entries: int = 500) -> None:
        now = int(time.time())
        payload = json.dumps(entry, ensure_ascii=False)
        chat_id = self._safe_chat_id(entry)
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO pager_cache (uid, payload_json, chat_id, updated_at)
                VALUES (?, ?, ?, ?)
                """,
                (str(uid), payload, chat_id, now),
            )
            self._trim_pager_cache_locked(max_entries)
            self._conn.commit()

    def delete_pager_entries(self, uids: Iterable[str]) -> None:
        uid_list = [str(u) for u in uids if u]
        if not uid_list:
            return
        placeholders = ",".join("?" for _ in uid_list)
        with self._lock:
            self._conn.execute(
                f"DELETE FROM pager_cache WHERE uid IN ({placeholders})",
                uid_list,
            )
            self._conn.commit()

    def clear_pager_cache(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM pager_cache")
            self._conn.commit()

    def pager_stats(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) FROM pager_cache").fetchone()
            return int(row[0] or 0) if row else 0
