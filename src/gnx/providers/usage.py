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
        if isinstance(value, bool):
            return 0
        try:
            return int(value or 0)
        except Exception:
            return 0

    def _normalize_usage(self, usage: dict) -> dict:
        usage = usage if isinstance(usage, dict) else {}
        prompt_details = usage.get("prompt_tokens_details") or usage.get("input_tokens_details")
        prompt_details = prompt_details if isinstance(prompt_details, dict) else {}
        completion_details = usage.get("completion_tokens_details") or usage.get("output_tokens_details")
        completion_details = completion_details if isinstance(completion_details, dict) else {}
        input_tokens = self._safe_int(usage.get("input_tokens") or usage.get("prompt_tokens"))
        output_tokens = self._safe_int(usage.get("output_tokens") or usage.get("completion_tokens"))
        cached_tokens = self._safe_int(
            prompt_details.get("cached_tokens")
            or usage.get("cached_tokens")
            or usage.get("cached_input_tokens")
            or usage.get("cache_read_tokens")
            or usage.get("cache_read_input_tokens")
            or usage.get("prompt_cache_hit_tokens")
        )
        context_tokens = self._safe_int(usage.get("context_tokens")) or input_tokens
        if "prior_context_tokens" in usage and usage.get("prior_context_tokens") is not None:
            prior_context_tokens = min(context_tokens, max(0, self._safe_int(usage.get("prior_context_tokens"))))
        elif cached_tokens > 0 and cached_tokens <= input_tokens:
            prior_context_tokens = cached_tokens
        else:
            prior_context_tokens = 0
        if "fresh_input_tokens" in usage and usage.get("fresh_input_tokens") is not None:
            fresh_input_tokens = max(0, self._safe_int(usage.get("fresh_input_tokens")))
        else:
            fresh_input_tokens = max(0, context_tokens - prior_context_tokens)
        reasoning_tokens = self._safe_int(
            completion_details.get("reasoning_tokens")
            or usage.get("reasoning_tokens")
            or usage.get("thinking_tokens")
            or usage.get("reasoningOutputTokens")
        )
        total_tokens = self._safe_int(usage.get("total_tokens")) or (input_tokens + output_tokens)
        return {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cached_tokens": cached_tokens,
            "context_tokens": context_tokens,
            "prior_context_tokens": prior_context_tokens,
            "fresh_input_tokens": fresh_input_tokens,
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

    @staticmethod
    def _cap_thinking_steps(raw_steps, *, max_steps: int, max_chars: int, max_total: int) -> list[dict]:
        from ..base import _scrub_secrets
        out = []
        used = 0
        for idx, item in enumerate(raw_steps or (), 1):
            if len(out) >= max_steps or used >= max_total:
                break
            if isinstance(item, dict):
                title = str(item.get("title") or "").strip()
                text = str(item.get("text") or "").strip()
                step_num = int(item.get("step") or idx)
            else:
                title = ""
                text = str(item or "").strip()
                step_num = idx
            if not text:
                continue
            text = _scrub_secrets(text)
            title = _scrub_secrets(title)[:80]
            remaining = max_total - used
            limit = min(max_chars, remaining)
            if len(text) > limit:
                if limit <= 1:
                    break
                text = text[:limit - 1].rstrip() + "…"
            used += len(text)
            out.append({"step": step_num, "title": title or "анализ", "text": text})
        return out

    @classmethod
    def _clean_thinking_steps(cls, raw_steps, *, max_steps: int = 8, max_chars: int = 600, max_total: int = 3000) -> list[dict]:
        return cls._cap_thinking_steps(raw_steps, max_steps=max_steps, max_chars=max_chars, max_total=max_total)

    @classmethod
    def _sanitize_full_thinking_steps(cls, raw_steps, *, max_steps: int = 32, max_total: int = 60000) -> list[dict]:
        return cls._cap_thinking_steps(raw_steps, max_steps=max_steps, max_chars=max_total, max_total=max_total)

    @classmethod
    def _thinking_was_truncated(cls, raw_steps) -> bool:
        if not raw_steps:
            return False
        full_steps = cls._sanitize_full_thinking_steps(raw_steps)
        if not full_steps:
            return False
        preview_steps = cls._clean_thinking_steps(raw_steps)
        if len(full_steps) > len(preview_steps):
            return True
        return any(
            len(f_item["text"]) > len(p_item["text"])
            for f_item, p_item in zip(full_steps, preview_steps)
        )

    @staticmethod
    def _read_jsonl_tail_lines(path: Path, max_bytes: int = 512 * 1024) -> list[str]:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            if size <= max_bytes:
                f.seek(0)
                data = f.read()
                return data.decode("utf-8", errors="replace").splitlines()
            f.seek(size - max_bytes)
            data = f.read()
        nl = data.find(b"\n")
        if nl != -1:
            data = data[nl + 1:]
        return data.decode("utf-8", errors="replace").splitlines()

    def _extract_agy_turn_data(self, cid: str = None, *, home_dir: str = None) -> dict:
        try:
            if not cid:
                return {"usage": {}, "thinking_steps": [], "response_text": ""}
            cid_s = str(cid).strip()
            if not cid_s or "/" in cid_s or "\\" in cid_s or ".." in cid_s:
                return {"usage": {}, "thinking_steps": [], "response_text": ""}
            candidates = []
            if home_dir:
                candidates.append(
                    Path(str(home_dir)) / ".gemini" / "antigravity-cli" / "brain" / cid_s / ".system_generated" / "logs" / "transcript.jsonl"
                )
            if gnx_paths:
                candidates.append(gnx_paths.antigravity_transcript_file(cid_s))
            candidates.append(
                Path.home() / ".gemini" / "antigravity-cli" / "brain" / cid_s / ".system_generated" / "logs" / "transcript.jsonl"
            )
            t_path = next((p for p in candidates if p.is_file()), None)
            if not t_path:
                return {"usage": {}, "thinking_steps": [], "response_text": ""}

            lines = self._read_jsonl_tail_lines(t_path)

            turn_steps = []
            prev_step = None
            saw_user_input = False
            for line in reversed(lines):
                line = line.strip()
                if not line:
                    continue
                try:
                    step = json.loads(line, strict=False)
                except Exception:
                    continue
                stype = step.get("type")
                if not saw_user_input:
                    if stype == "USER_INPUT":
                        saw_user_input = True
                        continue
                    if stype == "PLANNER_RESPONSE":
                        turn_steps.append(step)
                else:
                    if stype == "PLANNER_RESPONSE":
                        prev_step = step
                        break

            turn_steps.reverse()
            if not turn_steps:
                return {"usage": {}, "thinking_steps": [], "response_text": ""}

            last_step = turn_steps[-1]
            first_step = turn_steps[0]
            trunc = last_step.get("truncated_fields") or []
            if not (isinstance(trunc, list) and "content" in trunc):
                response_text = str(last_step.get("content") or "")
            else:
                response_text = ""
                full_path = t_path.with_name("transcript_full.jsonl")
                if full_path.is_file():
                    target_idx = last_step.get("step_index")
                    for fline in reversed(self._read_jsonl_tail_lines(full_path)):
                        fline = fline.strip()
                        if not fline:
                            continue
                        try:
                            fstep = json.loads(fline, strict=False)
                        except Exception:
                            continue
                        if fstep.get("type") == "PLANNER_RESPONSE" and fstep.get("step_index") == target_idx:
                            response_text = str(fstep.get("content") or "")
                            break
            last_in = self._safe_int(last_step.get("input_tokens"))
            last_cache = self._safe_int(last_step.get("cache_read_tokens"))
            context_tokens = last_in + last_cache

            if prev_step is not None:
                prev_ctx = (
                    self._safe_int(prev_step.get("input_tokens"))
                    + self._safe_int(prev_step.get("cache_read_tokens"))
                    + self._safe_int(prev_step.get("output_tokens"))
                )
            else:
                prev_ctx = self._safe_int(first_step.get("cache_read_tokens"))

            prior_context_tokens = min(context_tokens, max(0, prev_ctx))
            fresh_input_tokens = max(0, context_tokens - prior_context_tokens)
            total_out = sum(self._safe_int(s.get("output_tokens")) for s in turn_steps)
            total_think = sum(self._safe_int(s.get("thinking_tokens")) for s in turn_steps)

            truncated_think_indices = {
                s.get("step_index")
                for s in turn_steps
                if isinstance(s.get("truncated_fields"), list) and "thinking" in s["truncated_fields"]
            }
            full_thinking_by_idx = {}
            if truncated_think_indices:
                full_path = t_path.with_name("transcript_full.jsonl")
                if full_path.is_file():
                    for fline in reversed(self._read_jsonl_tail_lines(full_path)):
                        fline = fline.strip()
                        if not fline:
                            continue
                        try:
                            fstep = json.loads(fline, strict=False)
                        except Exception:
                            continue
                        s_idx = fstep.get("step_index")
                        if fstep.get("type") == "PLANNER_RESPONSE" and s_idx in truncated_think_indices:
                            full_thinking_by_idx[s_idx] = str(fstep.get("thinking") or "").strip()
                            if len(full_thinking_by_idx) >= len(truncated_think_indices):
                                break

            thinking_raw = []
            for idx, step in enumerate(turn_steps, 1):
                s_idx = step.get("step_index")
                th_text = full_thinking_by_idx.get(s_idx) or str(step.get("thinking") or "").strip()
                if not th_text:
                    continue
                t_calls = step.get("tool_calls") or []
                t_names = []
                if isinstance(t_calls, list):
                    for tc in t_calls[:3]:
                        if isinstance(tc, dict):
                            nm = str(tc.get("name") or (tc.get("function") or {}).get("name") or "").strip()
                            if nm in ("call_mcp_tool", "mcp_tool", "call_tool"):
                                tc_args = tc.get("args") or tc.get("arguments") or (tc.get("function") or {}).get("arguments") or {}
                                if isinstance(tc_args, str):
                                    try:
                                        tc_args = json.loads(tc_args, strict=False)
                                    except (ValueError, TypeError):
                                        tc_args = {}
                                if isinstance(tc_args, dict):
                                    real_nm = tc_args.get("ToolName") or tc_args.get("name") or tc_args.get("tool")
                                    if real_nm:
                                        nm = str(real_nm).strip()
                            if nm:
                                t_names.append(nm)
                title = ", ".join(t_names) if t_names else ("ответ" if idx == len(turn_steps) else "анализ")
                thinking_raw.append({"step": len(thinking_raw) + 1, "title": title, "text": th_text})

            usage = {}
            if context_tokens > 0 or total_out > 0:
                usage = {
                    "input_tokens": context_tokens,
                    "output_tokens": total_out,
                    "cached_tokens": last_cache,
                    "context_tokens": context_tokens,
                    "prior_context_tokens": prior_context_tokens,
                    "fresh_input_tokens": fresh_input_tokens,
                    "reasoning_tokens": total_think,
                    "total_tokens": context_tokens + total_out,
                }
            return {
                "usage": usage,
                "thinking_steps": self._sanitize_full_thinking_steps(thinking_raw),
                "response_text": response_text,
            }
        except Exception as exc:
            logger.debug("Failed to extract agy turn data: %s", exc)
        return {"usage": {}, "thinking_steps": [], "response_text": ""}

    def _extract_agy_tokens(self, cid: str = None, *, home_dir: str = None) -> dict:
        return self._extract_agy_turn_data(cid, home_dir=home_dir).get("usage") or {}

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
