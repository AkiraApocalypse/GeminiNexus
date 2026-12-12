"""Списки моделей и ключи провайдеров."""

import re
import os
import shutil
import sys
import time
import asyncio
import aiohttp
import uuid
import json
import contextlib
from heroku import utils
from gnx import paths as gnx_paths
from gnx.providers import orchestrator as gnx_orchestrator
from ..base import WINDOWS_CLI_ENV, _scrub_secrets, genai, logger


class ProvidersCatalogMixin:
    def _model_catalog_cache_key(self, provider: str) -> str:
        if provider in {"agy", "antigravity"} and self._agy_uses_api_keys():
            return "agy@api_key"
        return provider

    async def _get_provider_model_catalog(self, provider: str):
        provider = self._normalize_provider_name(provider)
        cache_key = self._model_catalog_cache_key(provider)
        cache_entry = self._model_catalog_cache.get(cache_key)
        if cache_entry:
            ts, models = cache_entry
            if time.time() - ts < 3600 and models:
                return models
        models = await self._fetch_provider_model_catalog(provider)
        if models:
            self._model_catalog_cache[cache_key] = (time.time(), models)
        return models

    def _opencode_first_key(self, cfg_keys) -> str:
        for cfg_name in cfg_keys:
            raw = str(self.config.get(cfg_name, "") or "").strip()
            if raw:
                first = raw.split(",")[0].strip()
                if first:
                    return first
        return ""

    def _cli_env_allowed(self, name: str) -> bool:
        if name in self._OPENCODE_ENV_ALLOW or name.startswith("LC_"):
            return True
        return sys.platform in ("win32", "cygwin") and name.upper() in WINDOWS_CLI_ENV

    def _private_cli_env(self, provider: str, base_env: dict) -> dict:
        src = dict(base_env or os.environ)
        own = set(self._PRIVATE_CLI_AUTH_ENV.get(provider, ()))
        prefixes = self._PRIVATE_CLI_ENV_PREFIXES.get(provider, ())
        env = {
            k: v for k, v in src.items()
            if self._cli_env_allowed(k) or k in own or k.startswith(prefixes)
        }
        env["NO_COLOR"] = "1"
        return env

    def _opencode_env(self, base_env: dict, model: str = "", *, full_access: bool = False, all_keys: bool = False) -> dict:
        src = dict(base_env or os.environ)
        env = {
            k: v for k, v in src.items()
            if self._cli_env_allowed(k)
            or (k.startswith("OPENCODE_") and k not in self._OPENCODE_ENV_DROP_PREFIXED)
        }
        env.update({
            "OPENCODE_DISABLE_AUTOUPDATE": "1",
            "OPENCODE_DISABLE_CLAUDE_CODE": "1",
            "OPENCODE_DISABLE_EXTERNAL_SKILLS": "1",
            "NO_COLOR": "1",
        })
        prov = str(model or "").split("/", 1)[0].strip().lower()
        for pid, (env_name, cfg_keys) in self._OPENCODE_KEY_ENV.items():
            if all_keys or pid == prov:
                key = self._opencode_first_key(cfg_keys)
                if key:
                    env[env_name] = key
        permission = {"read": {"*": "allow", **{g: "deny" for g in self._OPENCODE_SECRET_READ_GLOBS}}}
        if not full_access:
            permission.update({"edit": "deny", "bash": "deny", "external_directory": "deny"})
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps({"share": "disabled", "autoupdate": False, "permission": permission})
        return env

    async def _opencode_major(self, cli: str, env: dict) -> int:
        try:
            key = (cli, os.path.getmtime(shutil.which(cli) or cli))
        except OSError:
            key = (cli, 0.0)
        known = getattr(self, "_opencode_versions", None)
        if known is None:
            known = self._opencode_versions = {}
        if key not in known:
            try:
                proc = await asyncio.create_subprocess_exec(
                    cli, "--version",
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL, env=env,
                )
                out, _ = await self._communicate_or_kill(proc, 30)
                found = re.search(r"\b(\d+)\.\d+\.\d+", out.decode("utf-8", errors="replace"))
            except Exception as exc:
                logger.debug("opencode --version failed: %s", exc)
                found = None
            if not found:
                return 1
            known[key] = int(found.group(1))
        return known[key]

    def _opencode_run_args(self, major: int, *, model: str, effort: str, yolo: bool, files, workdir: str) -> list:
        args = ["run", "--format", "json"]
        effort = effort if effort in {"minimal", "low", "medium", "high", "max"} else ""
        if major >= 2:
            args.append("--standalone")
            if model:
                args.extend(["-m", f"{model}#{effort}" if effort and "#" not in model else model])
        else:
            if model:
                args.extend(["-m", model])
            if effort:
                args.extend(["--variant", effort])
        if yolo:
            args.append("--auto")
        for path in files or ():
            args.extend(["-f", str(path)])
        if major < 2:
            args.extend(["--dir", workdir])
        return args

    def _opencode_parse_result(self, stdout: str, stderr: str, rc, *, trace_sink=None, on_step=None, model_name: str = "") -> str:
        steps, cur = [], []
        tokens_in = tokens_out = 0
        errors = []
        for line in (stdout or "").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except Exception:
                continue
            etype = ev.get("type")
            part = ev.get("part") or {}
            if etype == "step_start":
                cur = []
            elif etype == "text":
                txt = str(part.get("text") or "")
                if txt:
                    cur.append(txt)
            elif etype == "tool_use":
                state = part.get("state") or {}
                status = str(state.get("status") or "")
                if trace_sink is not None:
                    trace_sink.append({
                        "cycle": "opencode",
                        "action": str(part.get("tool") or "tool"),
                        "status": "success" if status == "completed" else ("error" if status == "error" else status),
                        "preview": _scrub_secrets(str(state.get("error") or state.get("title") or "")[:180]),
                    })
            elif etype == "step_finish":
                tok = part.get("tokens") or {}
                tokens_in += int(tok.get("input") or 0)
                tokens_out += int(tok.get("output") or 0) + int(tok.get("reasoning") or 0)
                steps.append("".join(cur).strip())
                cur = []
            elif etype == "error":
                err = ev.get("error") or part.get("error") or ev
                if isinstance(err, dict):
                    data = err.get("data") if isinstance(err.get("data"), dict) else err
                    err = data.get("message") or err
                errors.append(str(err)[:400])
        if cur:
            steps.append("".join(cur).strip())
        answer = next((t for t in reversed(steps) if t), "")
        if tokens_in or tokens_out:
            self._remember_provider_usage("opencode", model_name, {
                "input_tokens": tokens_in, "output_tokens": tokens_out, "total_tokens": tokens_in + tokens_out,
            })
        if answer:
            return _scrub_secrets(answer)
        detail = "; ".join(errors) or re.sub(r"\x1b\[[0-9;]*m", "", stderr or "").strip()
        raise RuntimeError(f"OpenCode exit {rc}: {_scrub_secrets(detail)[:500] or 'пустой ответ'}")

    async def _fetch_opencode_model_catalog(self) -> list:
        oc_bin = self._get_cli_binary("opencode")
        if not oc_bin:
            return []
        env = self._opencode_env(os.environ.copy(), all_keys=True, full_access=True)
        private = ["--standalone"] if await self._opencode_major(oc_bin, env) >= 2 else []
        try:
            proc = await asyncio.create_subprocess_exec(
                oc_bin, "models", *private,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=env,
            )
            out, _ = await self._communicate_or_kill(proc, 60)
        except Exception as e:
            logger.debug("opencode models failed: %s", e)
            return []
        models = [ln.strip() for ln in out.decode("utf-8", errors="replace").splitlines() if "/" in ln and " " not in ln.strip()]
        if models and hasattr(self, "_model_catalog_cache"):
            self._model_catalog_cache["opencode"] = (time.time(), models)
        return models

    async def _fetch_codex_model_catalog(self) -> list:
        codex_bin = self._get_cli_binary("codex")
        if not codex_bin:
            return []
        env = os.environ.copy()
        env["NO_COLOR"] = "1"
        try:
            proc = await asyncio.create_subprocess_exec(
                codex_bin, "debug", "models",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                env=env,
            )
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=20)
            data = json.loads(out.decode("utf-8", errors="replace") or "[]")
        except Exception as e:
            logger.debug("codex debug models failed: %s", e)
            return []
        items = data.get("models", []) if isinstance(data, dict) else data
        rows = []
        for it in items if isinstance(items, list) else []:
            if not isinstance(it, dict) or not it.get("slug"):
                continue
            if str(it.get("visibility") or "list") == "hide":
                continue
            rows.append((int(it.get("priority") or 999), str(it["slug"])))
        return [slug for _, slug in sorted(rows)]

    async def _fetch_provider_model_catalog(self, provider: str):
        provider = self._normalize_provider_name(provider)
        if provider == "opencode":
            live = await self._fetch_opencode_model_catalog()
            per = str(self.config.get("opencode_model") or "").strip()
            if live:
                free = [m for m in live if m.startswith("opencode/")]
                rest = [m for m in live if not m.startswith("opencode/")]
                return list(dict.fromkeys(["default"] + ([per] if per else []) + free + rest))
            return self._provider_curated_models(provider)
        if provider == "codex":
            live = await self._fetch_codex_model_catalog()
            per = str(self.config.get("codex_model") or "").strip()
            if live:
                return list(dict.fromkeys(["default"] + ([per] if per else []) + live))
            return self._provider_curated_models(provider)
        if provider == "google":
            models = set()
            try:
                http_opts = self._google_http_options()
            except self.NetRouteError:
                return self._provider_curated_models(provider)
            for api_key in self._get_sorted_keys():
                try:
                    client = genai.Client(api_key=api_key, http_options=http_opts)
                    models_iter = await asyncio.to_thread(client.models.list)
                    for model in models_iter:
                        name = str(getattr(model, "name", "") or "")
                        actions = list(getattr(model, "supported_actions", []) or [])
                        if actions and "generateContent" not in actions:
                            continue
                        if name:
                            models.add(name.split("/")[-1])
                except Exception:
                    continue
            return sorted(models) if models else self._provider_curated_models(provider)
        if provider == "openrouter":
            api_key = self._provider_api_key(provider)
            if not api_key:
                return self._provider_curated_models(provider)
            try:
                async with self._aiohttp_session(self._net_proxy(self._net_route_for(provider))) as session:
                    async with session.get(
                        self._provider_base_url(provider).rstrip("/") + "/models",
                        headers={"Authorization": f"Bearer {api_key}"},
                        timeout=aiohttp.ClientTimeout(total=30),
                    ) as resp:
                        if resp.status != 200:
                            raise ValueError(f"HTTP {resp.status}")
                        data = await resp.json()
                models = sorted({item.get("id") for item in data.get("data", []) if item.get("id")})
                return models or self._provider_curated_models(provider)
            except Exception:
                return self._provider_curated_models(provider)
        if provider in {"openai", "deepseek", "huggingface", "qwen", "custom", "nvidia", "cohere", "groq", "xai", "perplexity"}:
            api_key = self._provider_api_key(provider)
            base_url = self._provider_base_url(provider)
            keyless_custom = provider == "custom" and bool(base_url)
            if not base_url or not (api_key or keyless_custom):
                return self._provider_curated_models(provider)
            try:
                async with self._aiohttp_session(self._net_proxy(self._net_route_for(provider))) as session:
                    async with session.get(
                        base_url.rstrip("/") + "/models",
                        headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
                        timeout=aiohttp.ClientTimeout(total=30),
                    ) as resp:
                        if resp.status != 200:
                            raise ValueError(f"HTTP {resp.status}")
                        data = await resp.json()
                raw_items = data.get("data", []) if isinstance(data, dict) else []
                models = sorted({item.get("id") for item in raw_items if isinstance(item, dict) and item.get("id")})
                return models or self._provider_curated_models(provider)
            except Exception:
                return self._provider_curated_models(provider)
        if provider == "anthropic":
            api_key = self._provider_api_key(provider)
            base_url = self._provider_base_url(provider)
            if api_key and base_url:
                try:
                    async with self._aiohttp_session(self._net_proxy(self._net_route_for(provider))) as session:
                        async with session.get(
                            base_url.rstrip("/") + "/v1/models",
                            headers={
                                "x-api-key": api_key,
                                "anthropic-version": "2023-06-01",
                            },
                            timeout=aiohttp.ClientTimeout(total=30),
                        ) as resp:
                            if resp.status != 200:
                                raise ValueError(f"HTTP {resp.status}")
                            data = await resp.json()
                    models = sorted({item.get("id") for item in data.get("data", []) if item.get("id")})
                    if models:
                        return models
                except Exception:
                    pass
            return self._provider_curated_models(provider)
        if provider in {"agy", "antigravity"}:
            agy_bin = self.config.get("agy_path") or (gnx_paths.agy_bin_path() if gnx_paths else "agy")
            extra_env = {}
            try:
                self._net_proxy_env(extra_env, await self._net_proxy_async("agy"), agy=True)
            except self.NetRouteError:
                return self._provider_curated_models(provider)
            if getattr(self, "agy_pool", None) and self._agy_uses_api_keys():
                for key in self._get_sorted_keys()[:3]:
                    try:
                        models = await self.agy_pool.fetch_models_api_key(
                            key,
                            agy_path=agy_bin,
                            extra_env=extra_env,
                            settings_json=self._AGY_API_KEY_SETTINGS,
                            timeout=20,
                        )
                        if models:
                            return models
                    except Exception as e:
                        logger.debug("Live agy models fetch (API key) failed: %s", e)
                return self._provider_curated_models(provider)
            if getattr(self, "agy_pool", None):
                try:
                    self.agy_pool.sync_server_active_account()
                    models = await self.agy_pool.fetch_models_for_account(
                        agy_path=agy_bin,
                        extra_env=extra_env,
                        timeout=20,
                    )
                    if models:
                        return models
                except Exception as e:
                    logger.debug("Live agy models fetch via pool failed: %s", e)
            return self._provider_curated_models(provider)
        return self._provider_curated_models(provider)

    async def _show_provider_model_catalog(self, entity, provider: str):
        provider = self._normalize_provider_name(provider)
        models = await self._get_provider_model_catalog(provider)
        if not models:
            raise ValueError(self.strings["model_catalog_empty"])
        profiles = self._provider_profile_models(provider)
        profile_index = {}
        for profile_name, profile_model in profiles.items():
            profile_index.setdefault(profile_model, []).append(profile_name)
        title = f"📋 <b>{utils.escape_html(self._cli_label(provider) if provider in self.CLI_PROVIDERS else self._provider_label(provider))} Models</b>"
        docs_url = self._provider_spec(provider).get("docs_url") or ""
        lines = [
            title,
            f"🧭 <b>Профиль:</b> <code>{utils.escape_html(str(self.config.get('model_profile') or 'manual'))}</code> · <b>Auto:</b> <code>{'on' if self.config.get('auto_model', False) else 'off'}</code>",
        ]
        if docs_url:
            lines.append(f"📚 <a href=\"{utils.escape_html(docs_url)}\">Официальная документация моделей</a>")
        lines.append("")
        active_model = str(self.config.get("model_name") or "")
        if provider != "orchestrator":
            with contextlib.suppress(Exception):
                active_model = self._resolve_effective_model(provider, self.config.get("model_name"), [], "")
        if active_model and active_model not in models and active_model != "default":
            lines.append(f"✓ <code>{utils.escape_html(active_model)}</code> <i>текущая</i>")
        for model in models:
            marker = "•"
            if model == active_model:
                marker = "✓"
            tags = ", ".join(profile_index.get(model, []))
            suffix = f" <i>{utils.escape_html(tags)}</i>" if tags else ""
            lines.append(f"{marker} <code>{utils.escape_html(model)}</code>{suffix}")
        text = "\n".join(lines)
        if len(text) <= 3800:
            await self._ui_answer(entity, text)
            return
        chunks = self._paginate_text(text, 3400)
        uid = uuid.uuid4().hex[:6]
        self._save_pager_entry(
            uid,
            {
                "chunks": chunks,
                "total": len(chunks),
                "header": "",
                "chat_id": getattr(entity, "chat_id", None) or getattr(entity, "chat_id", 0),
                "msg_id": getattr(entity, "id", None) or getattr(entity, "message_id", None),
            },
        )
        await self._render_page(uid, 0, entity)

    def _provider_key_candidates(self, provider: str) -> tuple:
        provider = self._normalize_provider_name(provider)
        mapping = {
            "google": ("api_key",),
            "openrouter": ("Openrouter_api_key",),
            "openai": ("Openai_api_key", "Chatgpt_api_key"),
            "deepseek": ("Deepseek_api_key",),
            "huggingface": ("Huggingface_api_key",),
            "anthropic": ("Anthropic_api_key",),
            "qwen": ("Qwen_api_key",),
            "perplexity": ("Perplexity_api_key",),
            "groq": ("Groq_api_key",),
            "xai": ("Xai_api_key",),
            "nvidia": ("Nvidia_api_key",),
            "cohere": ("Cohere_api_key",),
            "custom": ("Custom_api_key",),
        }
        return mapping.get(provider, ())

    def _provider_primary_key_name(self, provider: str) -> str:
        key_names = self._provider_key_candidates(provider)
        return key_names[0] if key_names else "api_key"

    def _provider_api_key(self, provider: str) -> str:
        keys = self._get_provider_keys(provider)
        return keys[0] if keys else ""

    def _get_provider_keys(self, provider: str) -> list:
        provider = self._normalize_provider_name(provider)
        keys = []
        for cfg_name in self._provider_key_candidates(provider):
            val = str(self.config.get(cfg_name, "") or "").strip()
            if val:
                keys.extend(k.strip() for k in val.split(",") if k.strip())
        return list(dict.fromkeys(keys))

    def _provider_base_url(self, provider: str) -> str:
        provider = self._normalize_provider_name(provider)
        spec = self._provider_spec(provider)
        cfg_name = spec.get("base_url_config")
        if cfg_name:
            configured = str(self.config.get(cfg_name, "") or "").strip()
            if provider == "cohere" and configured.rstrip("/") in {"https://api.cohere.com/v1", "https://api.cohere.ai/v1"}:
                configured = ""
            if configured:
                return configured.rstrip("/")
        return str(spec.get("base_url") or "").rstrip("/")

    def _sync_google_keys_cache(self):
        api_key_str = str(self.config.get("api_key", "") or "").strip()
        self.api_keys = [k.strip() for k in api_key_str.split(",") if k.strip()] if api_key_str else []
        if self.current_api_key_index >= len(self.api_keys):
            self.current_api_key_index = 0

    def _switch_provider(self, provider: str) -> str:
        provider = self._normalize_provider_name(provider)
        if not provider or (provider not in self.PROVIDER_SPECS and provider not in self.CLI_PROVIDERS):
            raise ValueError(f"Unknown provider: {provider}")
        previous_provider = self._normalize_provider_name()
        current_model = str(self.config.get("model_name") or "").strip()
        if current_model and (
            not self.config.get("auto_model", False)
            or str(self.config.get("model_profile") or "").lower() == "manual"
        ):
            self._remember_provider_model(previous_provider, current_model, manual=True)
        if provider == "orchestrator" and previous_provider and previous_provider != "orchestrator":
            with contextlib.suppress(Exception):
                self.db.set(self.strings["name"], "orch_prev_provider", previous_provider)
        self.config["provider"] = provider
        return self._restore_provider_model(provider)

    def _set_provider_model_direct(self, provider: str, model_name: str):
        provider = self._normalize_provider_name(provider)
        model_name = self._clean_model_name(model_name)
        if not provider or not model_name:
            raise ValueError("Model is empty")
        if provider == "orchestrator":
            modes = tuple(gnx_orchestrator.ORCHESTRATOR_MODES) if gnx_orchestrator else ("council", "pipeline", "delegate")
            if model_name.lower() not in modes:
                raise ValueError(f"orchestrator mode must be one of: {', '.join(modes)}")
            cfg = self._get_orchestrator_config()
            cfg["mode"] = model_name.lower()
            cfg["active_preset"] = ""
            self._save_orchestrator_config(cfg)
            return
        cli_key = self.CLI_MODEL_KEYS.get(provider)
        if cli_key:
            self.config[cli_key] = "" if model_name.lower() in {"default", "auto"} else model_name
        if provider == self._normalize_provider_name():
            self.config["model_name"] = model_name
            self.config["auto_model"] = False
            self.config["model_profile"] = "manual"
            self._remember_provider_model(provider, model_name, manual=True)
            return
        self.provider_models[provider] = {
            "model": model_name,
            "manual": True,
            "profile": "manual",
            "auto_model": False,
        }
        self._save_provider_models()

    def _provider_check_model(self, provider: str) -> str:
        provider = self._normalize_provider_name(provider)
        current = str(self.config.get("model_name") or "").strip() if provider == self._normalize_provider_name() else ""
        if current and self._model_matches_provider(current, provider):
            return current
        saved = self._saved_provider_model(provider)
        if saved and self._model_matches_provider(saved, provider):
            return saved
        curated = self._provider_curated_models(provider)
        if curated:
            return curated[0]
        return self._provider_default_model(provider)

    def _normalize_provider_key_alias(self, raw: str) -> str:
        value = str(raw or "").strip().lower().replace("-", "_")
        aliases = {
            "gemini": "google",
            "google": "google",
            "gemini_key": "google",
            "google_ai": "google",
            "openai": "openai",
            "chatgpt": "openai",
            "openrouter": "openrouter",
            "deepseek": "deepseek",
            "huggingface": "huggingface",
            "hugging_face": "huggingface",
            "hf": "huggingface",
            "anthropic": "anthropic",
            "claude": "anthropic",
            "qwen": "qwen",
            "perplexity": "perplexity",
            "pplx": "perplexity",
            "sonar": "perplexity",
            "groq": "groq",
            "xai": "xai",
            "grok": "xai",
            "nvidia": "nvidia",
            "cohere": "cohere",
            "custom": "custom",
        }
        provider = aliases.get(value, self._normalize_provider_name(value))
        if provider and self._provider_key_candidates(provider):
            return provider
        return None

    def _mask_key(self, key: str) -> str:
        value = str(key or "").strip()
        if len(value) <= 10:
            return value
        return f"{value[:6]}…{value[-4:]}"

    async def _key_check_route(self, provider: str):
        name = self._normalize_provider_name(provider) if provider else ""
        if name not in self._NET_ACCOUNT_PROVIDERS:
            return None
        await self._net_region_guard(name)
        return await self._net_proxy_async("accounts")

    async def _http_json_simple(self, method: str, url: str, *, headers=None, json_body=None, provider: str = ""):
        proxy = await self._key_check_route(provider)
        timeout = aiohttp.ClientTimeout(total=max(3, int(self.config.get("check_keys_timeout") or 20)))
        last_error = None
        retries = max(0, int(self.config.get("check_keys_retries") or 0))
        for attempt in range(retries + 1):
            try:
                async with self._aiohttp_session(proxy, timeout=timeout) as session:
                    async with session.request(
                        method,
                        url,
                        headers=headers or {},
                        json=json_body,
                    ) as response:
                        text = await response.text()
                        data = None
                        with contextlib.suppress(Exception):
                            data = json.loads(text)
                        if response.status in {429, 500, 502, 503, 504} and attempt < retries:
                            await asyncio.sleep(min(1.5 + attempt, 3.5))
                            continue
                        return response.status, data, text
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                last_error = e
                if attempt < retries:
                    await asyncio.sleep(min(1.5 + attempt, 3.5))
                    continue
                raise
        raise last_error or RuntimeError("request failed")
