"""Модели, системные подсказки и рабочие папки CLI-агентов."""

import re
import hashlib
import os
import contextlib
from gnx import paths as gnx_paths
from ..base import logger


class CliModelsMixin:
    def _resolve_max_tokens(self, provider: str = None) -> int:
        rp = str(self.config.get("resource_profile", "medium") or "medium").lower()
        if rp == "off":
            return 1024
        if rp == "max":
            return 32768
        return 0

    @staticmethod
    def _cli_sandbox_dir(provider: str) -> str:
        path = os.path.join(os.path.expanduser("~"), ".gemini", "gnx-workspace", str(provider or "cli"))
        try:
            if os.path.islink(path):
                os.unlink(path)
            os.makedirs(path, mode=0o700, exist_ok=True)
            if os.path.islink(path) or not os.path.isdir(path):
                return ""
        except OSError:
            return ""
        return path

    @staticmethod
    def _opencode_workspace_name() -> str:
        root = os.path.normcase(os.path.realpath(gnx_paths.heroku_root()))
        return "opencode-" + hashlib.sha256(os.fsencode(root)).hexdigest()[:12]

    def _opencode_workdir(self, configured: str, full_access: bool) -> str:
        if configured:
            path = os.path.realpath(os.path.expanduser(configured))
            if not os.path.isdir(path):
                raise RuntimeError("Указанная рабочая папка OpenCode недоступна. Проверьте её в .gcfg.")
            if not full_access and self.config.get("cli_workdir_strict", True):
                base = os.path.realpath(os.path.expanduser(str(self.config.get("cli_workdir") or gnx_paths.heroku_root())))
                try:
                    inside = os.path.commonpath([base, path]) == base
                except ValueError:
                    inside = False
                if not inside:
                    raise RuntimeError("Рабочая папка OpenCode вне cli_workdir. Проверьте путь в .gcfg.")
        else:
            name = self._opencode_workspace_name()
            path = self._cli_sandbox_dir(name)
            expected = os.path.join(os.path.realpath(os.path.expanduser("~")), ".gemini", "gnx-workspace", name)
            if not path or os.path.normcase(os.path.realpath(path)) != os.path.normcase(expected):
                raise RuntimeError("Не удалось открыть отдельную рабочую папку OpenCode.")
            path = expected
        root = os.path.normcase(os.path.realpath(gnx_paths.heroku_root()))
        if os.path.isfile(os.path.join(path, "heroku", "loader.py")) or os.path.normcase(path) == root:
            raise RuntimeError("Для OpenCode выберите отдельную папку проекта или сбросьте путь в .gcfg.")
        return path

    def _cli_workdir_label(self, provider: str) -> str:
        try:
            return self._resolve_cli_workdir(provider)
        except RuntimeError as exc:
            return str(exc)

    def _resolve_cli_workdir(self, provider: str) -> str:
        per_cli_keys = {
            "agy": "agy_workdir",
            "claude_code": "claude_code_workdir",
            "opencode": "opencode_workdir",
            "codex": "codex_workdir",
            "gh_copilot": "gh_copilot_workdir",
            "qwen_cli": "qwen_cli_workdir",
        }
        per_cli_path = str(self.config.get(per_cli_keys.get(provider, ""), "") or "").strip()
        full_access = bool(self.config.get(f"{provider}_yolo", provider in {"agy", "antigravity"}))
        if provider == "opencode":
            return self._opencode_workdir(per_cli_path, full_access)
        if not full_access and not per_cli_path:
            sandbox = self._cli_sandbox_dir(provider)
            if sandbox:
                return sandbox
        base_path = str(self.config.get("cli_workdir") or (str(gnx_paths.heroku_root()) if gnx_paths else os.getcwd())).strip()
        candidate = per_cli_path or base_path
        candidate = os.path.expanduser(candidate)
        try:
            resolved = os.path.realpath(candidate)
        except Exception:
            resolved = candidate
        if not os.path.isdir(resolved):
            return os.path.expanduser("~")
        if self.config.get("cli_workdir_strict", True) and not self.config.get(f"{provider}_yolo", False):
            try:
                base_resolved = os.path.realpath(os.path.expanduser(base_path))
                rel = os.path.relpath(resolved, base_resolved)
                if rel.startswith(".."):
                    logger.warning(
                        "CLI workdir для %s (%s) выходит за %s; использую базовую.",
                        provider, resolved, base_resolved
                    )
                    if os.path.isdir(base_resolved):
                        return base_resolved
                    return os.path.expanduser("~")
            except Exception:
                pass
        return resolved

    @staticmethod
    def _clean_model_name(model_name) -> str:
        m = str(model_name or "").strip()
        half = len(m) // 2
        if m and len(m) % 2 == 0 and m[:half] == m[half:]:
            m = m[:half]
        return m

    def _sanitize_agy_model(self, model_name: str, effort: str = "") -> str:
        m = self._clean_model_name(model_name).lower().replace("_", "-")
        raw_eff = str(effort or "").strip().lower()
        eff_x = raw_eff if raw_eff in {"low", "medium", "high", "xhigh"} else ("xhigh" if raw_eff == "max" else "medium")
        eff_3 = "high" if eff_x == "xhigh" else eff_x
        has_explicit_eff = raw_eff in {"low", "medium", "high", "xhigh", "max"}

        valid_models = {
            "gemini-4-carbon-high", "gemini-4-carbon-medium", "gemini-4-carbon-low",
            "gemini-pro-orchestrator", "gemini-pro-orchestrator-argon",
            "gemini-pro-orchestrator-neon",
            "gemini-4-neon-xhigh", "gemini-4-neon-high", "gemini-4-neon-medium", "gemini-4-neon-low",
            "gemini-4-argon-high", "gemini-4-argon-medium", "gemini-4-argon-low",
            "gemini-4-hydrogen-xhigh", "gemini-4-hydrogen-high", "gemini-4-hydrogen-medium", "gemini-4-hydrogen-low",
            "gemini-pro-orchestrator-g1-pro",
            "gemini-3.8-flash-high", "gemini-3.8-flash-medium", "gemini-3.8-flash-low",
            "gemini-3.7-flash-high", "gemini-3.7-flash-medium", "gemini-3.7-flash-low",
            "gemini-3.6-flash-high", "gemini-3.6-flash-medium", "gemini-3.6-flash-low",
            "gemini-3.1-pro-high", "gemini-3.1-pro-low",
            "claude-opus-5-5-high", "claude-opus-5-5-medium", "claude-opus-5-5-low",
            "claude-sonnet-5-5-high", "claude-sonnet-5-5-medium", "claude-sonnet-5-5-low",
            "claude-sonnet-4-6", "claude-opus-4-6-thinking", "gpt-oss-120b-medium",
        }
        cache_map = getattr(self, "_model_catalog_cache", None) or {}
        cache_key = self._model_catalog_cache_key("agy") if hasattr(self, "_model_catalog_cache_key") else "agy"
        cached_agy = (cache_map.get(cache_key) or (0, []))[1]
        if cached_agy:
            valid_models.update(str(x).strip().lower() for x in cached_agy if x)
        if getattr(self, "agy_pool", None):
            with contextlib.suppress(Exception):
                valid_models.update(str(x).strip().lower() for x in self.agy_pool.get_cached_models() if x)

        if m in valid_models:
            if has_explicit_eff:
                base_m = re.sub(r"-(?:low|medium|high|xhigh|max)$", "", m)
                if base_m != m and not any(t in base_m for t in ("claude", "orchestrator")):
                    exact = f"{base_m}-{raw_eff}"
                    if exact in valid_models:
                        return exact
                    avail = [lvl for lvl in ("low", "medium", "high", "xhigh", "max") if f"{base_m}-{lvl}" in valid_models]
                    if avail:
                        order = ("low", "medium", "high", "xhigh", "max")
                        target_idx = order.index(raw_eff)
                        best = min(avail, key=lambda c: (abs(order.index(c) - target_idx), -order.index(c)))
                        return f"{base_m}-{best}"
                for xbase in ("gemini-4-hydrogen", "gemini-4-neon"):
                    if m.startswith(xbase):
                        return f"{xbase}-{eff_x}"
                for base in ("gemini-4-carbon", "gemini-4-argon", "gemini-3.8-flash", "gemini-3.7-flash", "gemini-3.6-flash", "claude-opus-5-5", "claude-sonnet-5-5"):
                    if m.startswith(base):
                        return f"{base}-{eff_3}"
                if m.startswith("gemini-3.1-pro"):
                    return "gemini-3.1-pro-low" if eff_3 == "low" else "gemini-3.1-pro-high"
            return m

        if has_explicit_eff:
            m = re.sub(r"-(?:low|medium|high|xhigh|max)$", "", m)

        if "orchestrator" in m or "g1-pro" in m:
            if "argon" in m:
                return "gemini-pro-orchestrator-argon"
            if "g1-pro" in m:
                return "gemini-pro-orchestrator-g1-pro"
            if "gemini-pro-orchestrator" in valid_models:
                return "gemini-pro-orchestrator"
            return "gemini-pro-orchestrator-g1-pro"
        if "carbon" in m:
            for sfx in ("high", "medium", "low"):
                if m.endswith(f"-{sfx}") or f" {sfx}" in m:
                    return f"gemini-4-carbon-{sfx}"
            return f"gemini-4-carbon-{eff_3}"
        if "hydrogen" in m:
            for sfx in ("xhigh", "high", "medium", "low"):
                if m.endswith(f"-{sfx}") or f" {sfx}" in m:
                    return f"gemini-4-hydrogen-{sfx}"
            return f"gemini-4-hydrogen-{eff_x}"
        if "neon" in m:
            for sfx in ("xhigh", "high", "medium", "low"):
                if m.endswith(f"-{sfx}") or f" {sfx}" in m:
                    return f"gemini-4-neon-{sfx}"
            return f"gemini-4-neon-{eff_x}"
        if "argon" in m:
            for sfx in ("high", "medium", "low"):
                if m.endswith(f"-{sfx}") or f" {sfx}" in m:
                    return f"gemini-4-argon-{sfx}"
            return f"gemini-4-argon-{eff_3}"
        if "opus" in m:
            if "4-6" in m or "4.6" in m:
                return "claude-opus-4-6-thinking"
            for sfx in ("high", "medium", "low"):
                if m.endswith(f"-{sfx}"):
                    return f"claude-opus-5-5-{sfx}"
            return f"claude-opus-5-5-{eff_3}"
        if "claude" in m or "sonnet" in m:
            if "4-6" in m or "4.6" in m:
                return "claude-sonnet-4-6"
            for sfx in ("high", "medium", "low"):
                if m.endswith(f"-{sfx}"):
                    return f"claude-sonnet-5-5-{sfx}"
            return f"claude-sonnet-5-5-{eff_3}"
        if "gpt" in m or "120b" in m:
            return "gpt-oss-120b-medium"
        if "3.1" in m:
            return "gemini-3.1-pro-low" if eff_3 == "low" else "gemini-3.1-pro-high"
        if "3.7" in m:
            return f"gemini-3.7-flash-{eff_3}"
        if "3.6" in m:
            return f"gemini-3.6-flash-{eff_3}"
        if "3.8" in m or "flash" in m or "gemini" in m or "preview" in m:
            return f"gemini-3.8-flash-{eff_3}"

        return f"gemini-3.8-flash-{eff_3}"

    def _cli_effective_model(self, provider: str, fallback_model: str = "") -> str:
        provider = self._normalize_provider_name(provider)
        cfg_key = self.CLI_MODEL_KEYS.get(provider, "")
        per = str(self.config.get(cfg_key, "") or "").strip() if cfg_key else ""
        if per.lower() in {"default", "auto"}:
            per = ""
        fb = str(fallback_model or "").strip()
        if fb.lower() in {"default", "auto"}:
            fb = ""
        if provider == "claude_code":
            if per:
                return self._sanitize_claude_code_model(per)
            return self._sanitize_claude_code_model(fb if fb and self._model_matches_provider(fb, provider) else "")
        if per:
            return per
        if fb and self._model_matches_provider(fb, provider):
            low = fb.lower()
            agy_only = low.endswith(("-low", "-medium", "-high", "-xhigh", "-thinking")) or any(
                t in low for t in ("hydrogen", "argon", "carbon", "orchestrator")
            )
            if not agy_only:
                return fb
        return str(self._provider_spec(provider).get("default_model") or "")

    def _per_cli_model(self, provider: str, fallback_model: str = "") -> str:
        provider = self._normalize_provider_name(provider)
        if provider in self.CLI_MODEL_KEYS and provider not in {"agy", "antigravity"}:
            return self._cli_effective_model(provider, fallback_model or self.config.get("model_name") or "")
        keys = {
            "agy": "agy_model",
            "claude_code": "claude_code_model",
            "opencode": "opencode_model",
            "codex": "codex_model",
            "gh_copilot": "gh_copilot_model",
            "qwen_cli": "qwen_cli_model",
        }
        cfg_key = keys.get(provider)
        if not cfg_key:
            res = fallback_model or self.config["model_name"]
            if provider in {"agy", "antigravity"}:
                return self._sanitize_agy_model(res)
            return res
        per = str(self.config.get(cfg_key, "") or "").strip()
        if provider in {"agy", "antigravity"}:
            eff = str(self.config.get("agy_reasoning_effort", "") or "").strip()
            cand = per
            if not cand:
                if fallback_model and self._model_matches_provider(fallback_model, "agy"):
                    cand = fallback_model
                else:
                    cand = ""
            return self._sanitize_agy_model(cand, eff)
        return per or fallback_model or self.config["model_name"]

    def _cli_target_sys(self, provider: str, sys_p) -> str:
        base = sys_p if sys_p else self._per_cli_system_prompt(provider)
        return base if provider in {"agy", "antigravity"} else self._with_secrets_directive(base)

    def _per_cli_system_prompt(self, provider: str) -> str:
        keys = {
            "agy": "agy_system_prompt",
            "claude_code": "claude_code_system_prompt",
            "opencode": "opencode_system_prompt",
            "codex": "codex_system_prompt",
            "gh_copilot": "gh_copilot_system_prompt",
            "qwen_cli": "qwen_cli_system_prompt",
        }
        per = str(self.config.get(keys.get(provider, ""), "") or "").strip()
        return per or str(self.config.get("system_instruction", "") or "").strip()
