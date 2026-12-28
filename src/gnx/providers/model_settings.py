"""Модели провайдеров и преобразование форматов сообщений."""

import re
from ..base import DB_PROVIDER_MODELS_KEY, MODEL_PROFILE_CHOICES


class ProvidersModelSettingsMixin:
    _PROVIDER_EFFORTS_DB_KEY = "gemini_provider_efforts"
    _ALLOWED_OPENAI_EFFORTS = frozenset({"default", "none", "minimal", "low", "medium", "high"})

    def _provider_effort_overrides(self) -> dict:
        data = self.db.get(self.strings["name"], self._PROVIDER_EFFORTS_DB_KEY, {}) if getattr(self, "db", None) else {}
        return dict(data) if isinstance(data, dict) else {}

    def _openai_reasoning_effort(self) -> str:
        val = str(self._provider_effort_overrides().get("openai") or "").strip().lower()
        if val in self._ALLOWED_OPENAI_EFFORTS:
            return val
        legacy = str(self.config.get("reasoning_effort") or "").strip().lower()
        return legacy if legacy in self._ALLOWED_OPENAI_EFFORTS else "default"

    def _set_provider_effort(self, provider: str, value: str | None) -> str:
        provider = self._normalize_provider_name(provider)
        data = self._provider_effort_overrides()
        if value is None or str(value).strip().lower() in {"", "default", "reset", "auto"}:
            data.pop(provider, None)
            self.db.set(self.strings["name"], self._PROVIDER_EFFORTS_DB_KEY, data)
            return "default"
        eff = str(value).strip().lower()
        if eff not in self._ALLOWED_OPENAI_EFFORTS:
            raise ValueError("effort")
        data[provider] = eff
        self.db.set(self.strings["name"], self._PROVIDER_EFFORTS_DB_KEY, data)
        return eff

    def _provider_default_model(self, provider: str = None) -> str:
        norm = self._normalize_provider_name(provider)
        if norm in self.CLI_MODEL_KEYS and norm not in {"agy", "antigravity"}:
            return self._provider_spec(norm).get("default_model") or "default"
        if norm == "custom":
            return self._provider_spec(norm).get("default_model") or ""
        return self._provider_spec(provider).get("default_model") or "gemini-3-flash-preview"

    def _save_provider_models(self):
        self.db.set(self.strings["name"], DB_PROVIDER_MODELS_KEY, self.provider_models)

    def _provider_temperature_overrides(self) -> dict:
        data = self.db.get(self.strings["name"], self._PROVIDER_TEMPS_DB_KEY, {}) if getattr(self, "db", None) else {}
        return dict(data) if isinstance(data, dict) else {}

    def _temperature_for(self, provider: str = None) -> float:
        provider = self._normalize_provider_name(provider)
        val = self._provider_temperature_overrides().get(provider)
        if val is None or val == "":
            val = self.config.get("temperature", 0.7)
        try:
            return float(0.7 if val is None or val == "" else val)
        except (TypeError, ValueError):
            return 0.7

    def _set_provider_temperature(self, provider: str, value):
        provider = self._normalize_provider_name(provider)
        data = self._provider_temperature_overrides()
        if value is None:
            data.pop(provider, None)
        else:
            data[provider] = float(value)
        self.db.set(self.strings["name"], self._PROVIDER_TEMPS_DB_KEY, data)

    def _provider_model_entry(self, provider: str = None) -> dict:
        provider = self._normalize_provider_name(provider)
        entry = self.provider_models.get(provider, "")
        if isinstance(entry, dict):
            return {
                "model": str(entry.get("model") or "").strip(),
                "manual": bool(entry.get("manual", True)),
                "profile": str(entry.get("profile") or "manual").strip().lower(),
                "auto_model": bool(entry.get("auto_model", False)),
            }
        value = str(entry or "").strip()
        return {"model": value, "manual": bool(value), "profile": "manual", "auto_model": False}

    def _saved_provider_model(self, provider: str = None) -> str:
        return self._clean_model_name(self._provider_model_entry(provider).get("model", ""))

    def _remember_provider_model(self, provider: str = None, model_name: str = None, manual: bool = None):
        provider = self._normalize_provider_name(provider)
        model_name = str(model_name or self.config.get("model_name") or "").strip()
        if not provider or not model_name:
            return
        if manual is None:
            manual = (not self.config.get("auto_model", False)) or str(self.config.get("model_profile") or "").lower() == "manual"
        existing = self._provider_model_entry(provider)
        if not manual and existing.get("manual") and existing.get("model"):
            return
        self.provider_models[provider] = {
            "model": model_name,
            "manual": bool(manual),
            "profile": str(self.config.get("model_profile") or ("manual" if manual else "auto")).strip().lower(),
            "auto_model": bool(self.config.get("auto_model", False)) if not manual else False,
        }
        self._save_provider_models()

    def _restore_provider_model(self, provider: str) -> str:
        provider = self._normalize_provider_name(provider)
        entry = self._provider_model_entry(provider)
        saved_model = entry.get("model", "")
        if provider in self.CLI_MODEL_KEYS and provider not in {"agy", "antigravity"}:
            saved_model = self._cli_effective_model(provider, saved_model) or "default"
            entry = {**entry, "manual": True}
        if saved_model:
            self.config["model_name"] = saved_model
            if entry.get("manual", True):
                self.config["auto_model"] = False
                self.config["model_profile"] = "manual"
            else:
                self.config["auto_model"] = bool(entry.get("auto_model", False))
                profile = str(entry.get("profile") or "auto").strip().lower()
                self.config["model_profile"] = profile if profile in MODEL_PROFILE_CHOICES else "auto"
            return saved_model
        default_model = self._provider_default_model(provider)
        self.config["model_name"] = default_model
        return default_model

    def _provider_curated_models(self, provider: str) -> list:
        provider = self._normalize_provider_name(provider)
        spec = self._provider_spec(provider)
        models = list(spec.get("fallback_models", ()) or ())
        if provider == "opencode":
            cached = (getattr(self, "_model_catalog_cache", {}) or {}).get("opencode")
            if cached and cached[1]:
                live = list(cached[1])
                models = [m for m in live if m.startswith("opencode/")] + [m for m in live if not m.startswith("opencode/")]
        if provider in self.CLI_MODEL_KEYS and provider not in {"agy", "antigravity"}:
            per = str(self.config.get(self.CLI_MODEL_KEYS[provider]) or "").strip()
            head = [] if provider == "claude_code" else ["default"]
            models = head + ([per] if per else []) + models
        return list(dict.fromkeys([str(model).strip() for model in models if str(model).strip()]))

    def _provider_profile_models(self, provider: str = None) -> dict:
        provider = self._normalize_provider_name(provider)
        profiles = dict(self._provider_spec(provider).get("profiles", {}) or {})
        default_model = self._provider_default_model(provider)
        profiles.setdefault("balanced", default_model)
        profiles.setdefault("auto", default_model)
        profiles.setdefault("manual", self.config.get("model_name") or default_model)
        return profiles

    def _parts_have_image_like_media(self, parts: list) -> bool:
        for part in parts or []:
            inline = getattr(part, "inline_data", None)
            if not inline:
                continue
            mime = str(getattr(inline, "mime_type", "") or "").lower()
            if mime.startswith(("image/", "video/")) or mime == "application/pdf":
                return True
        return False

    def _guess_model_profile_from_request(self, parts: list, request_text: str = "") -> str:
        if self._parts_have_image_like_media(parts):
            return "vision"
        text = str(request_text or "")
        for part in parts or []:
            if isinstance(part, str):
                text += "\n" + part
            elif getattr(part, "text", None):
                text += "\n" + str(part.text)
        low = text.lower()
        code_hints = (
            "код", "скрипт", "ошибка", "traceback", "stack trace", "рефактор",
            "python", "javascript", "typescript", "java", "c++", "sql", "regex",
            "diff", "patch", "api", "docker", "npm", "pytest", "unittest",
        )
        reasoning_hints = (
            "докажи", "объясни почему", "разбери", "проанализируй", "сравни",
            "план", "архитектур", "math", "solve", "reason", "proof",
        )
        research_hints = (
            "deep research", "research", "исследуй", "исследование", "обзор рынка",
            "источники", "цитаты", "найди источники", "свежие данные", "latest",
        )
        if any(hint in low for hint in research_hints):
            return "research"
        if any(hint in low for hint in code_hints):
            return "coding"
        if any(hint in low for hint in reasoning_hints):
            return "reasoning"
        return "balanced"

    def _resolve_effective_model(self, provider: str, configured_model: str = None, parts: list = None, request_text: str = "") -> str:
        provider = self._normalize_provider_name(provider)
        if provider == "orchestrator":
            return self._orchestrator_effective_model_label()
        configured = self._clean_model_name(configured_model or self.config.get("model_name") or "")
        default_model = self._provider_default_model(provider)
        if provider in {"agy", "antigravity"}:
            per = str(self.config.get("agy_model", "") or "").strip()
            eff = str(self.config.get("agy_reasoning_effort", "") or "").strip()
            cand = per or (configured if self._model_matches_provider(configured, provider) else "")
            return self._sanitize_agy_model(cand, eff)
        if provider in self.CLI_MODEL_KEYS:
            return self._cli_effective_model(provider, configured) or "default"
        if configured and not self._model_matches_provider(configured, provider):
            if configured != str(self._saved_provider_model(provider) or "").strip():
                configured = ""
        if not self.config.get("auto_model", False):
            return configured or default_model
        profile = str(self.config.get("model_profile") or "auto").strip().lower()
        if profile not in MODEL_PROFILE_CHOICES:
            profile = "auto"
        if profile == "manual":
            return configured or default_model
        selected_profile = self._guess_model_profile_from_request(parts or [], request_text) if profile == "auto" else profile
        profiles = self._provider_profile_models(provider)
        profile_model = profiles.get(selected_profile) or profiles.get("balanced") or default_model
        auto_owned_models = set(self._provider_curated_models(provider)) | set(profiles.values()) | {default_model}
        if not configured or configured in auto_owned_models:
            return profile_model
        return configured

    def _provider_supports_image_input(self, provider: str, model: str) -> bool:
        provider = self._normalize_provider_name(provider)
        model_l = str(model or "").lower()
        if provider in {"google", "openai", "anthropic"}:
            return True
        if provider in {"xai", "groq", "perplexity", "nvidia"}:
            return any(token in model_l for token in ("vision", "vl", "llama-4", "grok-4", "grok-2-vision", "sonar", "maverick", "scout", "qwen3.8"))
        if provider == "openrouter":
            return any(token in model_l for token in ("gemini", "claude", "vision", "vl", "gpt-4o", "gpt-5", "qwen-vl"))
        if provider == "huggingface":
            return any(token in model_l for token in ("vision", "vl", "glm-4.5v", "command-a-vision"))
        if provider == "qwen":
            return any(token in model_l for token in ("vl", "vision", "omni"))
        return False

    def _openai_content_to_plain_text(self, content) -> str:
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            return str(content or "")
        chunks = []
        for part in content:
            if not isinstance(part, dict):
                continue
            part_type = part.get("type")
            if part_type == "text":
                chunks.append(str(part.get("text") or ""))
            elif part_type == "image_url":
                chunks.append("[изображение приложено, но текущая модель/провайдер не принимает image_url]")
            elif part.get("text"):
                chunks.append(str(part.get("text")))
        return "\n".join([chunk for chunk in chunks if chunk]).strip()

    def _prepare_openai_messages_for_provider(self, provider: str, model: str, messages: list) -> list:
        provider = self._normalize_provider_name(provider)
        keep_images = self._provider_supports_image_input(provider, model)
        normalized = []
        for message in messages or []:
            item = dict(message)
            content = item.get("content")
            if isinstance(content, list) and not keep_images:
                item["content"] = self._openai_content_to_plain_text(content)
            elif isinstance(content, list) and provider in {"deepseek"}:
                item["content"] = self._openai_content_to_plain_text(content)
            normalized.append(item)
        return normalized

    @staticmethod
    def _data_url_to_mime_and_b64(url: str):
        match = re.match(r"^data:([^;,]+);base64,(.+)$", str(url or ""), flags=re.DOTALL)
        if not match:
            return None, None
        return match.group(1), match.group(2)

    def _openai_content_to_anthropic_blocks(self, content):
        if isinstance(content, str):
            return content
        if not isinstance(content, list):
            return str(content or "")
        blocks = []
        for part in content:
            if not isinstance(part, dict):
                continue
            if part.get("type") == "text":
                text = str(part.get("text") or "")
                if text:
                    blocks.append({"type": "text", "text": text})
            elif part.get("type") in {"tool_use", "tool_result"}:
                blocks.append(part)
            elif part.get("type") == "image_url":
                url = ((part.get("image_url") or {}).get("url") or "").strip()
                mime, data = self._data_url_to_mime_and_b64(url)
                if mime and data:
                    blocks.append({
                        "type": "image",
                        "source": {"type": "base64", "media_type": mime, "data": data},
                    })
                elif url.startswith(("http://", "https://")):
                    blocks.append({"type": "image", "source": {"type": "url", "url": url}})
                else:
                    blocks.append({"type": "text", "text": "[изображение не удалось передать в Anthropic]"})
        return blocks or ""

    def _openai_messages_to_anthropic(self, messages: list):
        system_prompt = []
        anthropic_messages = []
        for message in messages or []:
            role = message.get("role")
            content = message.get("content", "")
            if role == "system":
                system_prompt.append(self._openai_content_to_plain_text(content))
                continue
            if role not in {"user", "assistant"}:
                role = "user"
            anthropic_messages.append({
                "role": role,
                "content": self._openai_content_to_anthropic_blocks(content),
            })
        merged = []
        for msg in anthropic_messages:
            role = msg.get("role")
            content = msg.get("content")
            if merged and merged[-1].get("role") == role:
                prev_content = merged[-1]["content"]
                if isinstance(prev_content, list) and isinstance(content, list):
                    merged[-1]["content"] = prev_content + content
                elif isinstance(prev_content, list):
                    prev_content.append({"type": "text", "text": str(content)})
                elif isinstance(content, list):
                    merged[-1]["content"] = [{"type": "text", "text": str(prev_content)}] + content
                else:
                    merged[-1]["content"] = str(prev_content) + "\n\n" + str(content)
            else:
                merged.append(dict(msg))
        return "\n".join([line for line in system_prompt if line]).strip(), merged
