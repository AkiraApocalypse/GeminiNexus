"""Поиск программ CLI и вход: подписка или API-ключ."""

import re
import errno
import os
import shutil
import asyncio
import contextlib
from heroku.inline.types import InlineCall
from gnx import paths as gnx_paths
from ..base import _reported


class CliAuthMixin:

    def _get_bootstrap_base_dir(self) -> str:
        if os.name == "nt":
            base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or os.path.expanduser("~")
            return os.path.join(base, "GeminiCLI")
        xdg = os.environ.get("XDG_DATA_HOME", "")
        if xdg:
            return os.path.join(xdg, "gemini-cli")
        return os.path.join(os.path.expanduser("~"), ".local", "share", "gemini-cli")

    def _get_local_cli_binary(self, provider: str) -> str:
        binary = self.CLI_BOOTSTRAP_SPECS.get(provider, {}).get("binary_name")
        if not binary:
            return ""
        prefix = os.path.join(self._get_bootstrap_base_dir(), binary)
        windows = os.name == "nt" or os.pathsep == ";"
        for directory in (os.path.join("node_modules", ".bin"), "bin"):
            for suffix in ((".cmd", ".exe", "") if windows else ("",)):
                path = os.path.join(prefix, directory, binary + suffix)
                if os.path.isfile(path) and (windows or os.access(path, os.X_OK)):
                    return path
        return ""

    async def _install_cli_npm(self, provider: str, npm: str, platform: str) -> str:
        spec = self.CLI_BOOTSTRAP_SPECS[provider]
        pkg = spec["npm_package"]
        prefix = os.path.join(self._get_bootstrap_base_dir(), spec["binary_name"])
        env = {k: v for k, v in os.environ.items() if self._cli_env_allowed(k)}
        env["PATH"] = gnx_paths.build_cli_path_env()
        local = platform == "userland" or (platform in ("linux", "wsl") and os.geteuid() != 0)
        for per_user in ([True] if local else [False, True]):
            if per_user:
                os.makedirs(prefix, mode=0o700, exist_ok=True)
            flags = ("--prefix", prefix) if per_user else ("-g",)
            try:
                proc = await asyncio.create_subprocess_exec(
                    npm, "install", *flags, pkg, "--no-audit", "--no-fund", env=env,
                    stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                )
                out, _ = await self._communicate_or_kill(proc, 300)
            except OSError as exc:
                if isinstance(exc, PermissionError) or exc.errno == errno.EROFS:
                    continue
                raise
            if proc.returncode == 0:
                return self._get_local_cli_binary(provider) if per_user else self._get_cli_binary(provider)
            if not re.search(rb"eacces|eperm|erofs|read[- ]only|permission denied", out or b"", re.I):
                break
        return ""

    @staticmethod
    async def _communicate_or_kill(proc, timeout: float):
        try:
            return await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except BaseException:
            if proc.returncode is None:
                with contextlib.suppress(Exception):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), timeout=2)
            raise

    def _get_cli_binary(self, provider: str) -> str:
        spec = self.CLI_BOOTSTRAP_SPECS.get(provider, {})
        if not spec:
            return ""
        path_cfg = spec.get("path_cfg", "")
        configured = str(self.config.get(path_cfg, "") or "").strip()
        if configured and os.path.isfile(configured) and os.access(configured, os.X_OK):
            return configured
        binary_name = spec.get("binary_name", provider)
        search = gnx_paths.build_cli_path_env()
        system_bin = shutil.which(configured or binary_name, path=search)
        if not system_bin and configured and configured != binary_name:
            system_bin = shutil.which(binary_name, path=search)
        if system_bin:
            return system_bin
        fallback = {"claude_code": gnx_paths.claude_bin_path, "codex": gnx_paths.codex_bin_path,
                    "agy": gnx_paths.agy_bin_path}.get(provider)
        if fallback:
            dyn = fallback()
            if dyn and os.path.isfile(dyn) and os.access(dyn, os.X_OK):
                return dyn
        return self._get_local_cli_binary(provider)

    def _cli_program(self, provider: str) -> str:
        configured = str(self.config.get(self.CLI_BOOTSTRAP_SPECS[provider]["path_cfg"], "") or "").strip()
        search = gnx_paths.build_cli_path_env(os.environ.get("PATH")) if gnx_paths else None
        name = configured or self.CLI_BOOTSTRAP_SPECS[provider]["binary_name"]
        found = shutil.which(name, path=search) or self._get_cli_binary(provider)
        if found:
            return found
        raise RuntimeError(f"{self._provider_label(provider)} не установлен на сервере. Установить: "
                           f"{self._hint('gcfg', html=False)}, страница этого движка.")

    def _agy_uses_api_keys(self) -> bool:
        return str(self.config.get("agy_auth") or "subscription").strip().lower() == "api_key"

    def _cli_auth_mode(self, provider: str) -> str:
        key = self.CLI_AUTH_KEYS.get(provider)
        if not key:
            return ""
        return "api_key" if str(self.config.get(key) or "subscription").strip().lower() == "api_key" else "subscription"

    def _cli_pool_auth_kind(self, provider: str) -> str:
        if self._cli_auth_mode(provider) == "api_key":
            return "apikey"
        pool = getattr(self, "cli_subs_pool", None)
        if pool and provider in {"claude_code", "codex"}:
            with contextlib.suppress(Exception):
                tab = "claude" if provider == "claude_code" else "codex"
                if not pool.filter_by_auth(pool.list_accounts(tab, sync_first=False), "oauth"):
                    return ""
        return "oauth"

    def _import_config_keys_to_cli_pool(self, provider: str) -> int:
        pool = getattr(self, "cli_subs_pool", None)
        names = self._CLI_CONFIG_KEY_NAMES.get(provider)
        if not pool or not names:
            return 0
        raw = ",".join(str(self.config.get(n, "") or "") for n in names)
        keys = [k.strip() for k in re.split(r"[\s,;]+", raw) if k.strip()]
        if not keys:
            return 0
        added = 0
        with _reported("adding the keys from the settings to the account pool"):
            added, _ = pool.import_api_keys("claude" if provider == "claude_code" else "codex", keys)
        return int(added or 0)

    def _cli_auth_summary(self, provider: str) -> str:
        mode = self._cli_auth_mode(provider)
        if provider == "agy":
            if mode == "api_key":
                return f"🔑 Вход: <b>API-ключи Google</b> (<code>{len(self.api_keys)}</code> в api_key, ротация)."
            return "🔑 Вход: <b>подписка</b> - аккаунт, выбранный в <code>.gsubs agy</code>."
        pool = getattr(self, "cli_subs_pool", None)
        tab = "claude" if provider == "claude_code" else "codex"
        accounts = []
        if pool:
            with contextlib.suppress(Exception):
                accounts = pool.list_accounts(tab, sync_first=False)
        n_keys = sum(1 for a in accounts if a.auth_kind == "apikey")
        n_subs = len(accounts) - n_keys
        if mode == "api_key":
            return f"🔑 Вход: <b>API-ключи</b> (<code>{n_keys}</code> в <code>.gsubs {tab} keys</code>, ротация)."
        return f"🔑 Вход: <b>подписка</b> (<code>{n_subs}</code> в <code>.gsubs {tab}</code>, без автопереключения)."

    def _cli_auth_buttons(self, origin: str, providers=None) -> list:
        names = {"agy": "agy", "claude_code": "Claude", "codex": "Codex"}
        provs = [p for p in (providers or self.CLI_AUTH_KEYS) if p in self.CLI_AUTH_KEYS]
        row = []
        for p in provs:
            mode = self._cli_auth_mode(p)
            if len(provs) == 1:
                return [[
                    {
                        "text": ("✓ " if m == mode else "") + label,
                        "callback": self._cli_auth_set_cb,
                        "args": (p, m, origin),
                    }
                    for m, label in (("subscription", "💸 Подписка"), ("api_key", "🔑 API-ключ"))
                ]]
            row.append({
                "text": (f"🔑 {names[p]}: API" if mode == "api_key" else f"💸 {names[p]}: подписка"),
                "callback": self._cli_auth_set_cb,
                "args": (p, "api_key" if mode != "api_key" else "subscription", origin),
            })
        return [row] if row else []

    async def _cli_auth_set_cb(self, call: InlineCall, provider: str, mode: str, origin: str = "cli"):
        key = self.CLI_AUTH_KEYS.get(provider)
        if not key or mode not in {"subscription", "api_key"}:
            return await call.answer("Unavailable")
        try:
            self.config[key] = mode
        except Exception as e:
            return await call.answer(str(e)[:150], show_alert=True)
        note = ""
        if mode == "api_key" and provider in self._CLI_CONFIG_KEY_NAMES:
            added = self._import_config_keys_to_cli_pool(provider)
            if added:
                note = f" (+{added} ключ. из конфига)"
        if origin == "gauth":
            text, btns = self._gauth_home_view()
        elif origin == "clihome":
            text, btns = self._gcfg_cli_home_view()
        elif origin == "prov":
            text, btns = self._gcfg_provider_view(provider)
        else:
            text, btns = self._gcfg_cli_provider_view(provider)
        await self._panel_edit(call, text, btns)
        with contextlib.suppress(Exception):
            await call.answer(("Вход: API-ключ" if mode == "api_key" else "Вход: подписка") + note)
