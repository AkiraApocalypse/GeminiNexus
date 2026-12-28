"""Долгая память по темам: индексация диалогов и поиск по смыслу."""

import asyncio
import contextlib
import inspect
import json
import logging
import math
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from typing import Any, Callable, List, Optional, Tuple

import sys

try:
    from gnx import paths as _gnx_paths
except ImportError:
    _gnx_paths = None

logger = logging.getLogger("NexusThemesEngine")

DB_PATH = str(_gnx_paths.themes_db_file()) if _gnx_paths else os.path.join(os.path.dirname(os.path.abspath(__file__)), "gemini_themes.db")
MODELS_DIR = str(_gnx_paths.embedding_models_dir()) if _gnx_paths else os.path.join(os.path.dirname(os.path.abspath(__file__)), "skills_data", "models", "embedding_onnx")

def stem_ru_word(word: str) -> str:
    w = word.lower().strip()
    if len(w) <= 4:
        return w
    w = re.sub(
        r"(иями|ыми|ями|ого|его|ему|ому|ых|их|ую|юю|ая|яя|ое|ее|ые|ие|ый|ий|ой|ов|ев|ей|ам|ям|ами|ах|ях|ом|ем|ой|ей|ью|ть|ти|ла|ло|ли|ет|ут|ют|ит|ат|ят|ка|ке|ку|ки|ок|а|я|о|е|ы|и|у|ю|ь)$",
        "",
        w,
    )
    return w if len(w) >= 3 else word.lower().strip()

FTS_STOP_WORDS = {
    "такс", "так", "примеру", "кстати", "попробуй", "найди", "найти", "поищи",
    "поискать", "ищи", "искать", "ищу", "задал", "вспомни", "помнишь", "памяти",
    "память", "диалоге", "чате", "расскажи", "скажи", "что", "как", "это", "был",
    "было", "были", "была", "быть", "когда", "где", "кто", "про", "для", "или",
    "если", "есть", "тоже", "очень", "просто", "давай", "хочу", "можешь", "пожалуйста",
    "теме", "тему", "главе", "главу", "номер", "поводу", "вопрос", "ответ", "сегодня",
    "вчера", "сейчас", "потом", "какой", "какая", "какие", "вместо", "почему", "зачем",
    "откуда", "куда", "the", "and", "for", "with", "about", "from", "this", "that",
    "what", "when", "where", "how", "why", "remember", "search", "find", "memory", "chat", "tell"
}


COMPRESSION_ANCHOR = "[Контекст рабочей сессии - сжато"


def _when(message: dict) -> int:
    try:
        return int(float(message.get("date") or 0))
    except (TypeError, ValueError):
        return 0


def _dated_pairs(history: List[dict]):
    for i in range(0, len(history), 2):
        pair = history[i : i + 2]
        if str(pair[0].get("content") or "").startswith(COMPRESSION_ANCHOR):
            continue
        yield i // 2 + 1, next((_when(m) for m in pair if _when(m)), 0), pair


def _extract_first_json_object(text: str) -> dict:
    decoder = json.JSONDecoder()
    idx = 0
    while True:
        start = text.find("{", idx)
        if start == -1:
            break
        try:
            obj, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            idx = start + 1
            continue
        if isinstance(obj, dict):
            return obj
        idx = start + 1
    raise ValueError("No valid JSON object found in text")


class ThemeRecord:
    def __init__(
        self,
        id: int,
        chat_id: str,
        start_pair: int,
        end_pair: int,
        start_date: int,
        end_date: int,
        title: str,
        synopsis: str,
        keywords: str,
        embedding: Optional[List[float]] = None,
        engine: str = "api",
        created_at: int = 0,
        stale: bool = False,
        embedding_model: str = "",
    ):
        self.stale = stale
        self.id = id
        self.chat_id = chat_id
        self.start_pair = start_pair
        self.end_pair = end_pair
        self.start_date = start_date
        self.end_date = end_date
        self.title = title
        self.synopsis = synopsis
        self.keywords = keywords
        self.embedding = embedding or []
        self.engine = engine
        self.embedding_model = embedding_model or ""
        self.created_at = created_at or int(time.time())

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "chat_id": self.chat_id,
            "start_pair": self.start_pair,
            "end_pair": self.end_pair,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "title": self.title,
            "synopsis": self.synopsis,
            "keywords": self.keywords,
            "engine": self.engine,
            "embedding_model": self.embedding_model,
            "created_at": self.created_at,
        }


class NexusThemesDB:
    def __init__(self, db_path: str = DB_PATH):
        self.db_path = db_path
        self._init_db()

    @contextlib.contextmanager
    def _get_conn(self):
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except BaseException:
            with contextlib.suppress(Exception):
                conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self):
        with self._get_conn() as conn:
            conn.execute("BEGIN IMMEDIATE")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS themes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id TEXT NOT NULL,
                    start_pair INTEGER NOT NULL,
                    end_pair INTEGER NOT NULL,
                    start_date INTEGER NOT NULL,
                    end_date INTEGER NOT NULL,
                    title TEXT NOT NULL,
                    synopsis TEXT NOT NULL,
                    keywords TEXT NOT NULL,
                    embedding TEXT,
                    engine TEXT NOT NULL DEFAULT 'api',
                    embedding_model TEXT NOT NULL DEFAULT '',
                    created_at INTEGER NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_themes_chat ON themes(chat_id)
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_themes_pairs ON themes(chat_id, start_pair, end_pair)
                """
            )
            columns = {row[1] for row in conn.execute("PRAGMA table_info(themes)")}
            if "stale" not in columns:
                conn.execute("ALTER TABLE themes ADD COLUMN stale INTEGER NOT NULL DEFAULT 0")
            if "embedding_model" not in columns:
                conn.execute("ALTER TABLE themes ADD COLUMN embedding_model TEXT NOT NULL DEFAULT ''")
            conn.execute(
                "CREATE TABLE IF NOT EXISTS theme_marks (chat_id TEXT PRIMARY KEY, covered_until INTEGER NOT NULL)"
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS themes_fts USING fts5(
                        title,
                        synopsis,
                        keywords,
                        content='themes',
                        content_rowid='id'
                    )
                    """
                )
            except Exception:
                pass
            conn.commit()

    def add_theme(
        self,
        chat_id: str,
        start_pair: int,
        end_pair: int,
        start_date: int,
        end_date: int,
        title: str,
        synopsis: str,
        keywords: str,
        embedding: Optional[List[float]] = None,
        engine: str = "api",
        embedding_model: str = "",
    ) -> int:
        emb_json = json.dumps(embedding) if embedding else ""
        with self._get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                """
                INSERT INTO themes (chat_id, start_pair, end_pair, start_date, end_date, title, synopsis, keywords, embedding, engine, embedding_model, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(chat_id),
                    start_pair,
                    end_pair,
                    start_date,
                    end_date,
                    title.strip(),
                    synopsis.strip(),
                    keywords.strip(),
                    emb_json,
                    engine,
                    embedding_model or "",
                    int(time.time()),
                ),
            )
            theme_id = cur.lastrowid
            try:
                cur.execute(
                    """
                    INSERT INTO themes_fts (rowid, title, synopsis, keywords)
                    VALUES (?, ?, ?, ?)
                    """,
                    (theme_id, title.strip(), synopsis.strip(), keywords.strip()),
                )
            except Exception:
                pass
            conn.commit()
            return theme_id

    def update_theme_embedding(
        self,
        theme_id: int,
        embedding: List[float],
        engine: str = "api",
        embedding_model: str = "",
    ):
        emb_json = json.dumps(embedding)
        with self._get_conn() as conn:
            conn.execute(
                "UPDATE themes SET embedding = ?, engine = ?, embedding_model = ? WHERE id = ?",
                (emb_json, engine, embedding_model or "", theme_id),
            )
            conn.commit()

    def get_theme(self, theme_id: int) -> Optional[ThemeRecord]:
        with self._get_conn() as conn:
            row = conn.execute("SELECT * FROM themes WHERE id = ?", (theme_id,)).fetchone()
            if not row:
                return None
            return self._row_to_record(row)

    def get_theme_by_pairs(self, chat_id: str, start_pair: int, end_pair: int) -> Optional[ThemeRecord]:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM themes WHERE chat_id = ? AND start_pair = ? AND end_pair = ?",
                (str(chat_id), start_pair, end_pair),
            ).fetchone()
            if not row:
                return None
            return self._row_to_record(row)

    def get_all_themes(self, chat_id: Optional[str] = None) -> List[ThemeRecord]:
        with self._get_conn() as conn:
            if chat_id:
                rows = conn.execute(
                    "SELECT * FROM themes WHERE chat_id = ? ORDER BY id ASC",
                    (str(chat_id),),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM themes ORDER BY id ASC").fetchall()
            return [self._row_to_record(r) for r in rows]

    def get_themes_page(
        self, chat_id: Optional[str] = None, page: int = 1, per_page: int = 50
    ) -> Tuple[List[ThemeRecord], int, int]:
        offset = max(0, (page - 1) * per_page)
        with self._get_conn() as conn:
            if chat_id:
                total = conn.execute("SELECT COUNT(*) FROM themes WHERE chat_id = ?", (str(chat_id),)).fetchone()[0]
                rows = conn.execute(
                    "SELECT * FROM themes WHERE chat_id = ? ORDER BY start_date, start_pair, id LIMIT ? OFFSET ?",
                    (str(chat_id), per_page, offset),
                ).fetchall()
            else:
                total = conn.execute("SELECT COUNT(*) FROM themes").fetchone()[0]
                rows = conn.execute(
                    "SELECT * FROM themes ORDER BY start_date, start_pair, id LIMIT ? OFFSET ?",
                    (per_page, offset),
                ).fetchall()
            total_pages = max(1, math.ceil(total / per_page))
            return [self._row_to_record(r) for r in rows], total, total_pages

    def search_fts(self, query: str, limit: int = 5, chat_id: Optional[str] = None) -> List[ThemeRecord]:
        clean_query = re.sub(r"[^\w\sа-яА-ЯёЁ]", " ", query).strip().lower()
        if not clean_query:
            return []
        words = [w for w in clean_query.split() if len(w) > 2]
        meaningful = [w for w in words if w not in FTS_STOP_WORDS]
        tokens_to_use = meaningful if meaningful else words

        stems = [stem_ru_word(w) for w in tokens_to_use[:15]]
        tokens = [f'"{s}"*' for s in stems if len(s) >= 3]
        if not tokens:
            return []
        match_expr = " OR ".join(tokens)
        with self._get_conn() as conn:
            try:
                rows = conn.execute(
                    """
                    SELECT t.* FROM themes t
                    JOIN themes_fts f ON t.id = f.rowid
                    WHERE themes_fts MATCH ? AND (? IS NULL OR t.chat_id = ?)
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (match_expr, chat_id, chat_id, limit),
                ).fetchall()
                return [self._row_to_record(r) for r in rows]
            except Exception:
                first_word = stems[0] if stems else clean_query[:20]
                like_expr = f"%{first_word}%"
                rows = conn.execute(
                    "SELECT * FROM themes WHERE (title LIKE ? OR synopsis LIKE ? OR keywords LIKE ?) "
                    "AND (? IS NULL OR chat_id = ?) LIMIT ?",
                    (like_expr, like_expr, like_expr, chat_id, chat_id, limit),
                ).fetchall()
                return [self._row_to_record(r) for r in rows]

    @staticmethod
    def _rebuild_fts(conn):
        try:
            conn.execute("INSERT INTO themes_fts(themes_fts) VALUES('rebuild')")
        except Exception:
            pass

    def mark_stale(self, theme_ids: List[int]) -> None:
        with self._get_conn() as conn:
            conn.executemany("UPDATE themes SET stale = 1 WHERE id = ?", [(i,) for i in theme_ids])

    def rewrite_theme(self, theme_id: int, **fields) -> None:
        fields["embedding"] = json.dumps(fields["embedding"]) if fields.get("embedding") else None
        if "embedding_model" in fields:
            fields["embedding_model"] = str(fields["embedding_model"] or "")
        columns = ", ".join(f"{name} = ?" for name in fields)
        with self._get_conn() as conn:
            conn.execute(f"UPDATE themes SET {columns}, stale = 0 WHERE id = ?", (*fields.values(), theme_id))
            self._rebuild_fts(conn)

    @staticmethod
    def _remember_covered(conn, where: str, params: tuple):
        conn.execute(
            "INSERT INTO theme_marks (chat_id, covered_until) "
            f"SELECT chat_id, MAX(end_date) FROM themes WHERE {where} GROUP BY chat_id "
            "ON CONFLICT(chat_id) DO UPDATE SET covered_until = MAX(covered_until, excluded.covered_until)",
            params,
        )

    def covered_until(self, chat_id: str) -> int:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT MAX(d) FROM (SELECT end_date AS d FROM themes WHERE chat_id = ? "
                "UNION ALL SELECT covered_until FROM theme_marks WHERE chat_id = ?)",
                (str(chat_id), str(chat_id)),
            ).fetchone()
            return int(row[0] or 0)

    def get_theme_by_dates(self, chat_id: str, start_date: int, end_date: int) -> Optional[ThemeRecord]:
        with self._get_conn() as conn:
            row = conn.execute(
                "SELECT * FROM themes WHERE chat_id = ? AND start_date = ? AND end_date = ?",
                (str(chat_id), start_date, end_date),
            ).fetchone()
            return self._row_to_record(row) if row else None

    def delete_theme(self, theme_id: int):
        with self._get_conn() as conn:
            self._remember_covered(conn, "id = ?", (theme_id,))
            conn.execute("DELETE FROM themes WHERE id = ?", (theme_id,))
            self._rebuild_fts(conn)
            conn.commit()

    def clear_themes(self, chat_id: Optional[str] = None) -> int:
        with self._get_conn() as conn:
            if chat_id:
                cur = conn.execute("DELETE FROM themes WHERE chat_id = ?", (str(chat_id),))
                conn.execute("DELETE FROM theme_marks WHERE chat_id = ?", (str(chat_id),))
            else:
                self._remember_covered(conn, "1", ())
                cur = conn.execute("DELETE FROM themes")
            removed = cur.rowcount or 0
            self._rebuild_fts(conn)
            conn.commit()
            return removed

    def get_stats(self) -> dict:
        with self._get_conn() as conn:
            total = conn.execute("SELECT COUNT(*) FROM themes").fetchone()[0]
            api_count = conn.execute("SELECT COUNT(*) FROM themes WHERE engine = 'api'").fetchone()[0]
            local_count = conn.execute("SELECT COUNT(*) FROM themes WHERE engine = 'local'").fetchone()[0]
            fts_count = conn.execute("SELECT COUNT(*) FROM themes WHERE engine = 'fts'").fetchone()[0]
            size_bytes = os.path.getsize(self.db_path) if os.path.exists(self.db_path) else 0
            return {
                "total_themes": total,
                "api_themes": api_count,
                "local_themes": local_count,
                "fts_themes": fts_count,
                "db_size_kb": round(size_bytes / 1024, 1),
            }

    def _row_to_record(self, row: sqlite3.Row) -> ThemeRecord:
        emb = []
        if row["embedding"]:
            try:
                emb = json.loads(row["embedding"])
            except Exception:
                emb = []
        keys = row.keys()
        embedding_model = row["embedding_model"] if "embedding_model" in keys and row["embedding_model"] else ""
        return ThemeRecord(
            id=row["id"],
            chat_id=row["chat_id"],
            start_pair=row["start_pair"],
            end_pair=row["end_pair"],
            start_date=row["start_date"],
            end_date=row["end_date"],
            title=row["title"],
            synopsis=row["synopsis"],
            keywords=row["keywords"],
            embedding=emb,
            engine=row["engine"],
            created_at=row["created_at"],
            stale=bool(row["stale"]),
            embedding_model=embedding_model,
        )


class NexusEmbeddingsEngine:

    LOCAL_MODEL_ID = "local:rubert-tiny2-int8"

    def __init__(self, models_dir: str = MODELS_DIR):
        self.models_dir = models_dir
        self._local_session = None
        self._local_tokenizer = None
        self._model_lock = threading.Lock()

    def is_local_model_available(self) -> bool:
        if not os.path.isdir(self.models_dir):
            return False
        model_file = os.path.join(self.models_dir, "model.onnx")
        tok_file = os.path.join(self.models_dir, "tokenizer.json")
        return (
            os.path.isfile(model_file)
            and os.path.getsize(model_file) > 10 * 1024 * 1024
            and os.path.isfile(tok_file)
            and os.path.getsize(tok_file) > 0
        )

    def get_local_model_info(self) -> dict:
        is_avail = self.is_local_model_available()
        disk_size_mb = 0.0
        if is_avail:
            for root, _, files in os.walk(self.models_dir):
                for f in files:
                    disk_size_mb += os.path.getsize(os.path.join(root, f)) / (1024 * 1024)
        return {
            "name": "rubert-tiny2-int8 (quantized ONNX)",
            "available": is_avail,
            "disk_size_mb": round(disk_size_mb, 1) if is_avail else 27.8,
            "ram_usage_mb": 100.0,
            "dimensions": 312,
            "description": "Русскоязычная квантованная ONNX-модель DeepPavlov/cointegrated (27.8 МБ, 312 dims).",
        }

    @staticmethod
    def _download_file(url: str, dest: str, timeout: int = 120, chunk_size: int = 65536) -> None:
        import urllib.request

        req = urllib.request.Request(url, headers={"User-Agent": "GeminiNexus/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(dest, "wb") as out:
            while True:
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                out.write(chunk)

    def _publish_model_staging(self, staging_dir: str) -> None:
        target = os.path.abspath(self.models_dir)
        parent = os.path.dirname(target) or "."
        backup_dir = ""
        if os.path.exists(target):
            backup_dir = tempfile.mkdtemp(prefix=".models-old-", dir=parent)
            os.rmdir(backup_dir)
            os.replace(target, backup_dir)
        try:
            os.replace(staging_dir, target)
        except BaseException:
            if backup_dir and os.path.exists(backup_dir) and not os.path.exists(target):
                with contextlib.suppress(OSError):
                    os.replace(backup_dir, target)
            raise
        if backup_dir and os.path.exists(backup_dir):
            shutil.rmtree(backup_dir, ignore_errors=True)

    async def download_local_model(self, progress_callback: Optional[Callable[[str], Any]] = None) -> bool:
        import subprocess

        async def _emit(stage: str) -> None:
            if not progress_callback:
                return
            try:
                res = progress_callback(stage)
                if inspect.isawaitable(res):
                    await res
            except Exception as e:
                logger.debug(f"progress_callback failed: {e}")

        def _prepare_env() -> None:
            try:
                import onnxruntime
                import tokenizers
            except ImportError:
                subprocess.run(
                    [sys.executable, "-m", "pip", "install", "onnxruntime", "tokenizers"],
                    check=True,
                    timeout=300,
                )

        def _download_and_publish_pair() -> None:
            model_url = "https://huggingface.co/TrendHD/rubert-tiny2-int8/resolve/main/onnx/rubert-tiny2-int8.onnx"
            tok_url = "https://huggingface.co/TrendHD/rubert-tiny2-int8/raw/main/tokenizer.json"
            with self._model_lock:
                target = os.path.abspath(self.models_dir)
                parent = os.path.dirname(target) or "."
                os.makedirs(parent, exist_ok=True)
                staging_dir = tempfile.mkdtemp(prefix=".staging-", dir=parent)
                try:
                    model_tmp = os.path.join(staging_dir, "model.onnx")
                    tok_tmp = os.path.join(staging_dir, "tokenizer.json")
                    self._download_file(model_url, model_tmp)
                    self._download_file(tok_url, tok_tmp)
                    if not (os.path.isfile(model_tmp) and os.path.getsize(model_tmp) > 10 * 1024 * 1024):
                        raise RuntimeError("Downloaded model.onnx is incomplete")
                    if not (os.path.isfile(tok_tmp) and os.path.getsize(tok_tmp) > 0):
                        raise RuntimeError("Downloaded tokenizer.json is empty")
                    self._publish_model_staging(staging_dir)
                    self._local_session = None
                    self._local_tokenizer = None
                finally:
                    if os.path.exists(staging_dir):
                        shutil.rmtree(staging_dir, ignore_errors=True)

        await _emit("Checking dependencies (onnxruntime, tokenizers)...")
        await asyncio.to_thread(_prepare_env)
        await _emit("Downloading model.onnx and tokenizer.json...")
        await asyncio.to_thread(_download_and_publish_pair)
        await _emit("Local embedding model ready.")
        return True

    def delete_local_model(self) -> bool:
        with self._model_lock:
            self._local_session = None
            self._local_tokenizer = None
            if os.path.exists(self.models_dir):
                try:
                    shutil.rmtree(self.models_dir)
                except OSError as e:
                    logger.warning(f"Failed to delete local model directory {self.models_dir}: {e}")
                return not os.path.exists(self.models_dir)
            return False

    async def get_embedding(
        self,
        text: str,
        engine: str = "api",
        google_api_key: Optional[str] = None,
        openai_api_key: Optional[str] = None,
    ) -> List[float]:
        emb, _ = await self.get_embedding_with_model(
            text,
            engine=engine,
            google_api_key=google_api_key,
            openai_api_key=openai_api_key,
        )
        return emb

    async def get_embedding_with_model(
        self,
        text: str,
        engine: str = "api",
        google_api_key: Optional[str] = None,
        openai_api_key: Optional[str] = None,
    ) -> Tuple[List[float], str]:
        text = str(text or "").strip()
        if not text:
            return [], ""

        if engine == "local":
            if self.is_local_model_available():
                try:
                    emb = await self._get_local_embedding(text)
                    if emb:
                        return emb, self.LOCAL_MODEL_ID
                except Exception as e:
                    logger.warning(f"Local ONNX embedding failed: {e}")
            return [], ""

        if engine == "fts":
            return [], ""

        if google_api_key:
            try:
                emb, model_id = await self._get_google_embedding_with_model(text, google_api_key)
                if emb:
                    return emb, model_id
            except Exception as e:
                logger.warning(f"Google GenAI embedding failed: {e}")

        if openai_api_key:
            try:
                emb, model_id = await self._get_openai_embedding_with_model(text, openai_api_key)
                if emb:
                    return emb, model_id
            except Exception as e:
                logger.warning(f"OpenAI embedding failed: {e}")

        if self.is_local_model_available():
            try:
                emb = await self._get_local_embedding(text)
                if emb:
                    return emb, self.LOCAL_MODEL_ID
            except Exception as e:
                logger.warning(f"Fallback to local ONNX failed: {e}")

        return [], ""

    async def _get_google_embedding_with_model(self, text: str, api_key: str) -> Tuple[List[float], str]:
        def _call_sync():
            from google import genai
            client = genai.Client(api_key=api_key)
            for m in ["gemini-embedding-001", "gemini-embedding-2", "text-embedding-004"]:
                try:
                    res = client.models.embed_content(model=m, contents=text)
                    if hasattr(res, "embedding") and hasattr(res.embedding, "values"):
                        return list(res.embedding.values), f"google:{m}"
                    if hasattr(res, "embeddings") and res.embeddings:
                        return list(res.embeddings[0].values), f"google:{m}"
                except Exception:
                    continue
            raise RuntimeError("All Google embedding models failed")

        return await asyncio.to_thread(_call_sync)

    async def _get_openai_embedding_with_model(self, text: str, api_key: str) -> Tuple[List[float], str]:
        def _call_sync():
            import requests
            headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
            model_name = "text-embedding-3-small"
            if api_key.startswith("sk-or-"):
                url = "https://openrouter.ai/api/v1/embeddings"
                provider = "openrouter"
            else:
                url = "https://api.openai.com/v1/embeddings"
                provider = "openai"
            payload = {"input": text, "model": model_name}
            r = requests.post(url, headers=headers, json=payload, timeout=10)
            r.raise_for_status()
            data = r.json()
            return data["data"][0]["embedding"], f"{provider}:{model_name}"

        return await asyncio.to_thread(_call_sync)

    async def _get_local_embedding(self, text: str) -> List[float]:
        def _call_sync():
            import numpy as np
            import onnxruntime as ort
            if self._local_session is None:
                model_file = os.path.join(self.models_dir, "model.onnx")
                opts = ort.SessionOptions()
                opts.intra_op_num_threads = 1
                opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                self._local_session = ort.InferenceSession(model_file, opts, providers=["CPUExecutionProvider"])

            tok_file = os.path.join(self.models_dir, "tokenizer.json")
            if self._local_tokenizer is None:
                if not os.path.isfile(tok_file) or os.path.getsize(tok_file) <= 0:
                    raise RuntimeError("Local tokenizer.json unavailable or invalid")
                try:
                    from tokenizers import Tokenizer
                    tokenizer = Tokenizer.from_file(tok_file)
                    tokenizer.enable_truncation(max_length=512)
                    self._local_tokenizer = tokenizer
                except Exception as e:
                    raise RuntimeError("Local tokenizer.json unavailable or invalid") from e

            enc = self._local_tokenizer.encode(text)
            input_ids = np.array([enc.ids], dtype=np.int64)
            attention_mask = np.array([enc.attention_mask], dtype=np.int64)

            inputs = {"input_ids": input_ids, "attention_mask": attention_mask}
            if "token_type_ids" in [inp.name for inp in self._local_session.get_inputs()]:
                inputs["token_type_ids"] = np.zeros_like(input_ids, dtype=np.int64)

            outputs = self._local_session.run(None, inputs)
            token_embeddings = outputs[0]
            mask_expanded = np.expand_dims(attention_mask, -1)
            sum_embeddings = np.sum(token_embeddings * mask_expanded, axis=1)
            sum_mask = np.clip(mask_expanded.sum(axis=1), a_min=1e-9, a_max=None)
            mean_pooled = sum_embeddings / sum_mask
            vec = mean_pooled[0]
            norm = np.linalg.norm(vec)
            if norm > 0:
                vec = vec / norm
            return vec.tolist()

        return await asyncio.to_thread(_call_sync)

    @staticmethod
    def cosine_similarity(vec1: List[float], vec2: List[float]) -> float:
        if not vec1 or not vec2 or len(vec1) != len(vec2):
            return 0.0
        dot = sum(a * b for a, b in zip(vec1, vec2))
        norm1 = math.sqrt(sum(x * x for x in vec1))
        norm2 = math.sqrt(sum(y * y for y in vec2))
        if norm1 <= 0.0 or norm2 <= 0.0:
            return 0.0
        return dot / (norm1 * norm2)


class NexusThemesEngine:

    def __init__(self, db_path: str = DB_PATH):
        self.db = NexusThemesDB(db_path)
        self.embeddings = NexusEmbeddingsEngine()
        self.chunk_size_pairs = 25

    async def auto_theme_chunk(
        self,
        chat_id: str,
        pairs_slice: List[dict],
        start_pair: int,
        end_pair: int,
        ask_ai_fn: Callable[[str], Any],
        google_api_key: Optional[str] = None,
        openai_api_key: Optional[str] = None,
        engine: str = "api",
        still_wanted: Optional[Callable[[], bool]] = None,
    ) -> Optional[ThemeRecord]:
        if not pairs_slice:
            return None

        dates = [date for _, date, _ in _dated_pairs(pairs_slice) if date]
        start_date, end_date = (min(dates), max(dates)) if dates else (0, 0)
        existing = (
            self.db.get_theme_by_dates(chat_id, start_date, end_date)
            if dates
            else self.db.get_theme_by_pairs(chat_id, start_pair, end_pair)
        )
        if existing:
            return existing

        summary = await self._summarise(pairs_slice, ask_ai_fn)
        if summary:
            title, synopsis, keywords = summary
            title = title or f"Диалог #{start_pair}-{end_pair}"
        else:
            title = f"Диалог (пары {start_pair}-{end_pair})"
            synopsis = "Смысловой блок диалога"
            keywords = "память"

        emb, model_id = await self._embed_with_model(
            title, synopsis, keywords, engine, google_api_key, openai_api_key
        )
        if still_wanted and not still_wanted():
            return None

        theme_id = self.db.add_theme(
            chat_id=chat_id,
            start_pair=start_pair,
            end_pair=end_pair,
            start_date=start_date,
            end_date=end_date,
            title=title,
            synopsis=synopsis,
            keywords=keywords,
            embedding=emb,
            engine=self._engine_for_model(emb, model_id, engine),
            embedding_model=model_id if emb else "",
        )
        return self.db.get_theme(theme_id)

    async def _summarise(self, pairs_slice: List[dict], ask_ai_fn: Callable[[str], Any]):
        dialog_lines = []
        for item in pairs_slice:
            role = "Пользователь" if item.get("role") == "user" else "Ассистент"
            content = str(item.get("content") or "").strip()
            content = re.sub(r"^\[.*?\]\s*", "", content)
            if len(content) > 200:
                content = content[:200] + "..."
            dialog_lines.append(f"{role}: {content}")

        dialog_sample = "\n".join(dialog_lines)
        prompt = (
            "Ты - библиотекарь долгосрочной памяти. Проанализируй этот блок диалога из 25 пар реплик и верни СТРОГО один валидный JSON:\n"
            "{\n"
            '  "title": "краткое емкое название темы (3-6 слов)",\n'
            '  "synopsis": "главная суть и выводы блока в 1 предложение",\n'
            '  "keywords": "тег1, тег2, тег3"\n'
            "}\n\n"
            f"Диалог:\n{dialog_sample}\n\n"
            "JSON:"
        )

        try:
            raw_ai = await ask_ai_fn(prompt)
            clean_json = re.sub(r"^```(?:json)?\s*", "", str(raw_ai).strip(), flags=re.IGNORECASE)
            clean_json = re.sub(r"\s*```$", "", clean_json).strip()
            data = _extract_first_json_object(clean_json)
            if not (data.get("title") or data.get("synopsis")):
                raise ValueError("no title or synopsis in the answer")
            return (
                str(data.get("title") or "").strip(),
                str(data.get("synopsis") or "Обсуждение в чате").strip(),
                str(data.get("keywords") or "память, чат").strip(),
            )
        except Exception as e:
            logger.warning(f"Auto-theme AI generation failed: {e}")
            return None

    def _engine_for_model(self, emb: List[float], model_id: str, requested_engine: str) -> str:
        if not emb:
            return "fts"
        if model_id == self.embeddings.LOCAL_MODEL_ID:
            return "local"
        return "api" if requested_engine == "local" else requested_engine

    async def _embed_with_model(
        self, title, synopsis, keywords, engine, google_api_key, openai_api_key
    ) -> Tuple[List[float], str]:
        return await self.embeddings.get_embedding_with_model(
            f"{title}. {synopsis}. Ключевые слова: {keywords}",
            engine=engine,
            google_api_key=google_api_key,
            openai_api_key=openai_api_key,
        )

    def mark_deleted(self, chat_id: str, history: List[dict], kept_messages: int) -> int:
        hit = [
            theme.id
            for theme in self.db.get_all_themes(chat_id)
            if any(2 * number > kept_messages for number, _ in self.theme_pairs(history, theme))
        ]
        self.db.mark_stale(hit)
        return len(hit)

    async def rebuild_stale(
        self,
        chat_id: str,
        history_of: Callable[[str], List[dict]],
        ask_ai_fn: Callable[[str], Any],
        google_api_key: Optional[str] = None,
        openai_api_key: Optional[str] = None,
        engine: str = "api",
    ) -> Tuple[int, int, int]:
        rewritten = removed = failed = 0
        for theme in self.stale_themes(chat_id):
            found = self.theme_pairs(history_of(theme.chat_id), theme)
            if not found:
                self.db.delete_theme(theme.id)
                removed += 1
                continue
            messages = [m for _, pair in found for m in pair]
            summary = await self._summarise(messages, ask_ai_fn)
            if not summary:
                failed += 1
                continue
            title, synopsis, keywords = summary
            title = title or f"Диалог #{found[0][0]}-{found[-1][0]}"
            emb, model_id = await self._embed_with_model(
                title, synopsis, keywords, engine, google_api_key, openai_api_key
            )
            dates = [date for _, date, _ in _dated_pairs(messages) if date]
            self.db.rewrite_theme(
                theme.id,
                start_pair=found[0][0],
                end_pair=found[-1][0],
                start_date=min(dates) if dates and theme.start_date else theme.start_date,
                end_date=max(dates) if dates and theme.start_date else theme.end_date,
                title=title,
                synopsis=synopsis,
                keywords=keywords,
                embedding=emb,
                engine=self._engine_for_model(emb, model_id, engine),
                embedding_model=model_id if emb else "",
            )
            rewritten += 1
        return rewritten, removed, failed

    def stale_themes(self, chat_id: str) -> List[ThemeRecord]:
        scope = None if chat_id == "global_context" else str(chat_id)
        return [theme for theme in self.db.get_all_themes(scope) if theme.stale]

    async def search_themes(
        self,
        query: str,
        limit: int = 5,
        threshold: float = 0.25,
        engine: str = "api",
        google_api_key: Optional[str] = None,
        openai_api_key: Optional[str] = None,
        chat_id: Optional[str] = None,
    ) -> List[Tuple[ThemeRecord, float]]:
        query = str(query or "").strip()
        if len(query) < 2:
            return []

        chat_id = None if chat_id in (None, "", "global_context") else str(chat_id)
        themes = [t for t in self.db.get_all_themes(chat_id) if not t.stale]
        if not themes:
            return []

        limit = max(1, min(int(limit or 5), 20))
        query_emb, query_model = await self.embeddings.get_embedding_with_model(
            query,
            engine=engine,
            google_api_key=google_api_key,
            openai_api_key=openai_api_key,
        )

        fts_rows = [r for r in self.db.search_fts(query, limit=max(5, limit), chat_id=chat_id) if not r.stale]
        fts_top_id = fts_rows[0].id if fts_rows else None
        fts_ids = {r.id for r in fts_rows}

        scored: List[Tuple[ThemeRecord, float]] = []
        if query_emb:
            for t in themes:
                if (
                    not t.embedding
                    or len(t.embedding) != len(query_emb)
                    or t.embedding_model != query_model
                ):
                    continue
                vec_score = self.embeddings.cosine_similarity(query_emb, t.embedding)
                boost = 0.15 if t.id == fts_top_id else (0.08 if t.id in fts_ids else 0.0)
                total_score = vec_score + boost
                if total_score >= threshold:
                    scored.append((t, round(min(0.99, total_score), 3)))
            if scored:
                scored.sort(key=lambda item: item[1], reverse=True)
                return scored[:limit]

        if fts_rows:
            clean_q = re.sub(r"[^\w\sа-яА-ЯёЁ]", " ", query).strip().lower()
            q_words = [w for w in clean_q.split() if len(w) > 2 and w not in FTS_STOP_WORDS]
            for row in fts_rows[:limit]:
                t_text = f"{row.title} {row.keywords} {row.synopsis}".lower()
                hits = sum(1 for w in q_words if stem_ru_word(w) in t_text)
                if hits >= 1 or not q_words:
                    fts_score = min(0.85, 0.65 + (hits * 0.05))
                    scored.append((row, round(fts_score, 3)))
            return scored[:limit]

        return []

    async def find_matching_theme(
        self,
        chat_id: str,
        query: str,
        threshold: float = 0.48,
        engine: str = "api",
        google_api_key: Optional[str] = None,
        openai_api_key: Optional[str] = None,
    ) -> Optional[Tuple[ThemeRecord, float]]:
        if len(str(query or "").strip()) < 5:
            return None
        matches = await self.search_themes(
            query=query,
            limit=1,
            threshold=threshold,
            engine=engine,
            google_api_key=google_api_key,
            openai_api_key=openai_api_key,
            chat_id=chat_id,
        )
        return matches[0] if matches else None

    async def update_all_embeddings(
        self,
        engine: str = "local",
        google_api_key: Optional[str] = None,
        openai_api_key: Optional[str] = None,
        force: bool = False,
    ) -> int:
        themes = self.db.get_all_themes()
        updated = 0
        target_model_id: Optional[str] = (
            self.embeddings.LOCAL_MODEL_ID if engine == "local" else None
        )
        for t in themes:
            needs_update = (
                force
                or not t.embedding
                or t.engine != engine
                or (target_model_id is not None and t.embedding_model != target_model_id)
            )
            if not needs_update and target_model_id is not None:
                continue

            text = f"{t.title}. {t.synopsis}. Ключевые слова: {t.keywords}"
            emb, model_id = await self.embeddings.get_embedding_with_model(
                text,
                engine=engine,
                google_api_key=google_api_key,
                openai_api_key=openai_api_key,
            )
            if not emb:
                if not needs_update:
                    break
                continue

            effective_engine = self._engine_for_model(emb, model_id, engine)
            if engine == "local" and model_id != self.embeddings.LOCAL_MODEL_ID:
                continue
            if target_model_id is None and effective_engine == engine:
                if model_id:
                    target_model_id = model_id
                    if not needs_update and t.embedding_model == target_model_id:
                        continue
                elif not needs_update:
                    break

            if not force and t.engine == effective_engine and t.embedding_model == model_id and t.embedding:
                continue
            self.db.update_theme_embedding(t.id, emb, engine=effective_engine, embedding_model=model_id)
            updated += 1
        return updated

    def next_chunk(self, chat_id: str, history: List[dict]) -> Optional[Tuple[int, int, List[dict]]]:
        covered = self.db.covered_until(chat_id)
        fresh = [(number, pair) for number, date, pair in _dated_pairs(history) if date > covered]
        if len(fresh) < self.chunk_size_pairs:
            return None
        chunk = fresh[: self.chunk_size_pairs]
        return chunk[0][0], chunk[-1][0], [m for _, pair in chunk for m in pair]

    @staticmethod
    def theme_pairs(history: List[dict], theme: ThemeRecord) -> List[Tuple[int, List[dict]]]:
        pairs = list(_dated_pairs(history))
        if theme.start_date and any(date for _, date, _ in pairs):
            return [(number, pair) for number, date, pair in pairs if theme.start_date <= date <= theme.end_date]
        return [(number, pair) for number, _, pair in pairs if theme.start_pair <= number <= theme.end_pair]

    def _uncovered_runs(self, chat_id: str, history: List[dict]):
        themes = self.db.get_all_themes(chat_id)
        covered = [(t.start_date, t.end_date) for t in themes if t.start_date]
        runs, run = [], []
        for number, date, pair in _dated_pairs(history):
            themed = date and any(start <= date <= end for start, end in covered)
            if not themed:
                run.append((number, date, pair))
            if run and (themed or len(run) == self.chunk_size_pairs):
                runs.append(run)
                run = []
        if run and not themes and not runs:
            runs, run = [run], []

        def done(r):
            return not any(date for _, date, _ in r) and self.db.get_theme_by_pairs(chat_id, r[0][0], r[-1][0])

        return [r for r in runs if not done(r)], 0 if not run or done(run) else len(run)

    def waiting_pairs(self, chat_id: str, history: List[dict]) -> int:
        return self._uncovered_runs(chat_id, history)[1]

    async def reindex_all_history(
        self,
        chat_id: str,
        full_history: List[dict],
        ask_ai_fn: Callable[[str], Any],
        google_api_key: Optional[str] = None,
        openai_api_key: Optional[str] = None,
        engine: str = "api",
        progress_cb: Optional[Callable[[int, int], Any]] = None,
    ) -> int:
        runs, _ = self._uncovered_runs(chat_id, full_history)
        created = 0
        total_chunks = len(runs)
        for i, chunk in enumerate(runs, 1):
            await self.auto_theme_chunk(
                chat_id=chat_id,
                pairs_slice=[m for _, _, pair in chunk for m in pair],
                start_pair=chunk[0][0],
                end_pair=chunk[-1][0],
                ask_ai_fn=ask_ai_fn,
                google_api_key=google_api_key,
                openai_api_key=openai_api_key,
                engine=engine,
            )
            created += 1
            if progress_cb:
                with contextlib.suppress(Exception):
                    await progress_cb(i, total_chunks)

        return created
