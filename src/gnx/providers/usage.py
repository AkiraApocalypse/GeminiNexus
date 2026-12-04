"""Подсчёт токенов и статистика."""

import re
import time
import json
from pathlib import Path
from gnx import paths as gnx_paths
from ..base import DB_SESSION_STATS_KEY, _USAGE_SINK, _reported, logger


class ProvidersUsageMixin:
    @staticmethod
    def _safe_int(value) -> int:
        try:
            return int(value or 0)
        except Exception:
            return 0

    def _normalize_usage(self, usage: dict) -> dict:
        usage = usage or {}
        prompt_details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details") or {}
        completion_details = usage.get("completion_tokens_details") or usage.get("output_tokens_details") or {}
        input_tokens = self._safe_int(usage.get("input_tokens") or usage.get("prompt_tokens"))
        output_tokens = self._safe_int(usage.get("output_tokens") or usage.get("completion_tokens"))
        cached_tokens = self._safe_int(
            prompt_details.get("cached_tokens")
            or usage.get("cached_input_tokens")
            or usage.get("prompt_cache_hit_tokens")
        )
        reasoning_tokens = self._safe_int(completion_details.get("reasoning_tokens") or usage.get("reasoning_tokens"))
        total_tokens = self._safe_int(usage.get("total_tokens")) or (input_tokens + output_tokens)
        return {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cached_tokens": cached_tokens,
            "reasoning_tokens": reasoning_tokens,
            "total_tokens": total_tokens,
        }

    def _save_session_stats(self, force: bool = False):
        if not (hasattr(self, "session_stats") and isinstance(self.session_stats, dict)):
            return
        now = time.monotonic()
        last = getattr(self, "_session_stats_saved_at", None)
        if not force and last is not None and now - last < self._SESSION_STATS_SAVE_INTERVAL:
            self._session_stats_dirty = True
            return
        self._session_stats_dirty = False
        self._session_stats_saved_at = now
        with _reported("saving session stats"):
            self.db.set(self.strings["name"], DB_SESSION_STATS_KEY, self.session_stats)

    def _remember_provider_usage(self, provider: str, model: str, usage: dict):
        sink = _USAGE_SINK.get()
        if sink is not None:
            sink.append(self._normalize_usage(usage or {}))
        self._last_provider_usage = {
            "provider": self._normalize_provider_name(provider),
            "model": str(model or ""),
            "usage": self._normalize_usage(usage or {}),
            "ts": time.time(),
        }

    def _extract_agy_tokens(self, cid: str = None) -> dict:
        try:
            candidates = []
            if cid:
                if gnx_paths:
                    candidates.append(gnx_paths.antigravity_transcript_file(str(cid)))
                candidates.append(
                    Path.home() / ".gemini" / "antigravity-cli" / "brain" / str(cid) / ".system_generated" / "logs" / "transcript.jsonl"
                )
            t_path = None
            for p in candidates:
                if p.is_file():
                    t_path = p
                    break
            if not t_path:
                brain_dirs = [gnx_paths.antigravity_brain_dir()] if gnx_paths else []
                brain_dirs.append(Path.home() / ".gemini" / "antigravity-cli" / "brain")
                all_transcripts = []
                for bdir in brain_dirs:
                    if bdir.is_dir():
                        all_transcripts.extend(bdir.glob("*/.system_generated/logs/transcript.jsonl"))
                if all_transcripts:
                    t_path = max(all_transcripts, key=lambda p: p.stat().st_mtime)
            if not t_path or not t_path.is_file():
                return {}

            with open(t_path, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()

            total_in = 0
            total_out = 0
            for line in reversed(lines):
                line = line.strip()
                if not line:
                    continue
                try:
                    step = json.loads(line, strict=False)
                except Exception:
                    continue
                stype = step.get("type")
                if stype == "USER_INPUT":
                    break
                if stype == "PLANNER_RESPONSE":
                    sin = int(step.get("input_tokens") or 0)
                    scache = int(step.get("cache_read_tokens") or 0)
                    sout = int(step.get("output_tokens") or 0)
                    total_in += (sin + scache)
                    total_out += sout

            if total_in > 0 or total_out > 0:
                return {
                    "input_tokens": total_in,
                    "output_tokens": total_out,
                    "total_tokens": total_in + total_out,
                }
        except Exception as exc:
            logger.debug("Failed to extract agy tokens: %s", exc)
        return {}

    def _get_last_provider_usage(self, provider: str, model: str) -> dict:
        data = getattr(self, "_last_provider_usage", {}) or {}
        norm_p = self._normalize_provider_name(provider)
        if data.get("provider") != norm_p:
            return {}
        max_age = 900 if norm_p in getattr(self, "CLI_PROVIDERS", set()) or norm_p in ("agy", "antigravity", "claude_code", "opencode", "codex", "gh_copilot", "qwen_cli") else 300
        if time.time() - float(data.get("ts") or 0) > max_age:
            return {}
        if norm_p in getattr(self, "CLI_PROVIDERS", set()) or norm_p in ("agy", "antigravity", "claude_code", "opencode", "codex", "gh_copilot", "qwen_cli"):
            return data.get("usage") or {}
        req_m = str(model or "").strip().lower()
        rec_m = str(data.get("model") or "").strip().lower()
        if req_m and rec_m and req_m != rec_m:
            if req_m not in rec_m and rec_m not in req_m:
                return {}
        return data.get("usage") or {}

    def _extract_chat_message_text(self, result: dict) -> str:
        choices = result.get("choices") or []
        if not choices:
            return ""
        message = choices[0].get("message") or choices[0].get("delta") or {}
        content = message.get("content")
        if isinstance(content, str):
            return content
        if isinstance(content, list):
            texts = []
            for part in content:
                if isinstance(part, dict):
                    texts.append(str(part.get("text") or part.get("content") or ""))
            return "\n".join([text for text in texts if text]).strip()
        return str(content or "").strip()

    def _extract_retry_delay_seconds(self, text: str, default: int = 3600) -> int:
        raw = str(text or "")
        match = re.search(r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+)s", raw, flags=re.IGNORECASE)
        if match:
            return max(60, min(int(match.group(1)), 86400))
        match = re.search(r"retry in\s+(\d+)h(?:(\d+)m)?", raw, flags=re.IGNORECASE)
        if match:
            hours = int(match.group(1) or 0)
            minutes = int(match.group(2) or 0)
            return max(60, min(hours * 3600 + minutes * 60, 86400))
        match = re.search(r"retry after\s+(\d+)", raw, flags=re.IGNORECASE)
        if match:
            return max(60, min(int(match.group(1)), 86400))
        return default

    def _is_memory_enabled(self, chat_id: str) -> bool: return chat_id not in self.memory_disabled_chats


    def _extract_usage_info(self, usage_data: dict) -> dict:
        if not usage_data or not isinstance(usage_data, dict):
            return {}
        return {
            "input_tokens": int(usage_data.get("input_tokens") or usage_data.get("prompt_tokens") or 0),
            "output_tokens": int(usage_data.get("output_tokens") or usage_data.get("completion_tokens") or 0),
            "total_tokens": int(usage_data.get("total_tokens") or 0),
        }

    def _normalize_usage_info(self) -> dict:
        return {"input_tokens": 0, "output_tokens": 0, "total_tokens": 0}
