"""Изоляция CLI-агентов и eval, лимиты памяти для слабых серверов."""

import re
import os
import sys
import shutil
import gc
import time
import asyncio
import contextlib
import stat
import nexus_agy_pool
from heroku import utils
from urllib.parse import urlparse
from gnx import cli_sandbox as gnx_cli_sandbox, landlock as gnx_landlock, memguard as gnx_memguard, paths as gnx_paths
from ..base import NO_ISOLATION_SYSTEMS, _glibc_malloc_trim, _process_rss_mb, _spawn, logger


class CliIsolationMixin:
    def _memory_limit_mb(self):
        now = time.monotonic()
        cached = getattr(self, "_mem_limit_cache", None)
        if cached and now - cached[0] < 600:
            return cached[1]
        value = gnx_memguard.detect_limit_mb() if gnx_memguard else None
        self._mem_limit_cache = (now, value)
        return value

    def _memory_light(self) -> bool:
        if not gnx_memguard:
            return False
        try:
            return gnx_memguard.is_light(self.config.get("memory_mode", "auto"), self._memory_limit_mb())
        except Exception:
            return False

    def _refuse_unprotected_cli(self) -> None:
        if self.config.get("cli_isolation", True) and sys.platform in NO_ISOLATION_SYSTEMS:
            raise RuntimeError(
                "Изоляция файлов на этой системе невозможна (она есть только в Linux): CLI-агент мог бы прочитать "
                "сессию Telegram и ключи, поэтому не запускается. Выбери API-провайдера или, на свой риск, выключи "
                "«🔒 Изоляция» в .gcfg.")

    def _cli_isolation_wrap(self, cmd: list, env: dict, provider: str = "") -> tuple:
        self._refuse_unprotected_cli()
        if not self.config.get("cli_isolation", True) or not gnx_landlock:
            return cmd, env
        if gnx_landlock.supported_abi() < 1:
            if not getattr(self, "_landlock_warned", False):
                self._landlock_warned = True
                logger.warning("Gemini: Landlock is not available on this kernel - CLI agents run without file isolation.")
            return cmd, env
        try:
            home = os.path.expanduser("~")
            own_root = str(gnx_paths.heroku_root()) if gnx_paths else os.getcwd()
            installs = gnx_landlock.find_heroku_installs(home, [own_root])
            deny = installs + [os.path.join(home, ".ssh")]
            logins = [".netrc", ".git-credentials", ".config/git/credentials"]
            if provider != "gh_copilot":
                logins.append(".config/gh")
            deny += [p for p in (os.path.join(home, e) for e in logins) if os.path.lexists(p)]
            allow = []
            for root in installs:
                allow += [os.path.join(root, "tg_mcp_server.py"), os.path.join(root, "telegram_mcp_tools.json")]
            with contextlib.suppress(Exception):
                allow.append(str(gnx_paths.mcp_server_file()))
            return gnx_landlock.wrap(list(cmd), env, deny, allow, python=sys.executable or "python3")
        except Exception as exc:
            logger.warning("Gemini: CLI isolation failed, run refused: %s", exc)
            raise RuntimeError(f"изоляция CLI не собралась ({exc}) - запуск отменён") from exc

    def _agy_sandbox_plan(self, cmd: list, env: dict, workdir: str, chat_id=None, file_paths=None) -> dict:
        home = os.path.realpath(os.path.expanduser("~"))
        profile = os.path.realpath(str((env or {}).get("HOME") or home))
        own_root = str(gnx_paths.heroku_root()) if gnx_paths else os.getcwd()
        installs = gnx_landlock.find_heroku_installs(home, [own_root]) if gnx_landlock else [os.path.realpath(own_root)]
        ro, rw, hide = [], [], []
        agy_bin = self._get_cli_binary("agy") or shutil.which("agy") or ""
        if agy_bin:
            ro += [agy_bin, os.path.realpath(agy_bin)]
        for p in (sys.prefix, getattr(sys, "base_prefix", ""), os.path.dirname(os.path.realpath(sys.executable or ""))):
            if p:
                ro.append(p)
        for root in installs:
            ro += [os.path.join(root, "tg_mcp_server.py"), os.path.join(root, "telegram_mcp_tools.json")]
            if not (root + os.sep).startswith(home + os.sep):
                hide.append(root)
        mcp_cfg = os.path.join(home, ".gemini", "config", "mcp_config.json")
        ro += [mcp_cfg, os.path.realpath(mcp_cfg)]
        gem = os.path.join(home, ".gemini")
        rw_roots = []

        def _under(path: str, roots) -> bool:
            return any(path == r or path.startswith(r.rstrip(os.sep) + os.sep) for r in roots if r)

        if profile != home:
            rw.append(profile)
            rw_roots.append(profile)
            server_cli = os.path.realpath(os.path.join(gem, "antigravity-cli"))
            shared = getattr(nexus_agy_pool, "SHARED_CLI_ENTRIES", None) if nexus_agy_pool else None
            for name in shared or ("brain", "conversations", "mcp", "builtin", "annotations", "implicit", "bin"):
                target = os.path.join(server_cli, name)
                with contextlib.suppress(OSError):
                    if stat.S_ISDIR(os.lstat(target).st_mode):
                        rw.append(target)
                        rw_roots.append(target)
        else:
            with contextlib.suppress(OSError):
                for name in os.listdir(gem):
                    if name in {"antigravity-pool", "cli-subs-pool"} or re.search(r"(credential|token|oauth|secret)", name, re.I):
                        continue
                    path = os.path.join(gem, name)
                    if name in {"antigravity-cli", "tmp", "history", "gnx-workspace"}:
                        rw.append(path)
                        rw_roots.append(os.path.realpath(path))
                    else:
                        ro.append(path)
        sandbox_base = os.path.realpath(os.path.join(gem, "gnx-workspace"))
        wd_roots = [sandbox_base] + ([profile] if profile != home else [])
        for key in ("agy_workdir", "cli_workdir"):
            with contextlib.suppress(Exception):
                value = str(self.config.get(key) or "").strip()
                if value:
                    configured = os.path.normpath(os.path.expanduser(value))
                    if not _under(configured, [gem, os.path.realpath(gem)]):
                        wd_roots.append(os.path.realpath(configured))
        chat_ws = ""
        if chat_id is not None:
            with contextlib.suppress(Exception):
                chat_ws = os.path.realpath(self._get_chat_workspace(chat_id))
                wd_roots.append(chat_ws)
        wd = os.path.realpath(str(workdir or ""))
        if (not wd or wd == home or not os.path.isdir(wd) or not _under(wd, wd_roots)
                or any(wd == r or wd.startswith(r + os.sep) for r in installs)):
            wd = self._cli_sandbox_dir("agy")
            if not wd:
                raise RuntimeError("no safe working folder for agy (~/.gemini/gnx-workspace/agy)")
        rw.append(wd)
        rw_roots.append(wd)
        if chat_ws:
            rw.append(chat_ws)
            rw_roots.append(chat_ws)
        for fp in file_paths or ():
            real = os.path.realpath(str(fp or ""))
            if real and os.path.isfile(real) and not self._bridge_secret_reason(real):
                ro.append(real)
        hide += [p for p in gnx_cli_sandbox.SYSTEM_SECRETS if os.path.lexists(p)] if gnx_cli_sandbox else []
        sockets = [str(env.get("GEMINI_MCP_SOCKET"))] if (env or {}).get("GEMINI_MCP_SOCKET") else []
        ports = set(gnx_cli_sandbox.DEFAULT_TCP_PORTS) if gnx_cli_sandbox else {443, 80, 53}
        for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy", "AG_LS_PROXY"):
            with contextlib.suppress(Exception):
                port = urlparse(str((env or {}).get(key) or "")).port
                if port:
                    ports.add(int(port))
        return {"home": home, "ro": ro, "rw": rw, "hide": hide, "sockets": sockets, "ports": sorted(ports), "workdir": wd,
                "rw_roots": rw_roots}

    async def _agy_sandbox_wrap(self, cmd: list, env: dict, workdir: str, chat_id=None, file_paths=None) -> tuple:
        self._refuse_unprotected_cli()
        if not self.config.get("cli_isolation", True) or not gnx_cli_sandbox:
            return cmd, env, workdir
        py = sys.executable or "python3"
        if not await utils.run_sync(gnx_cli_sandbox.available, py):
            if not getattr(self, "_agy_sandbox_warned", False):
                self._agy_sandbox_warned = True
                logger.warning("Gemini: agy sandbox is not available on this server (%s) - agy runs without isolation.",
                               gnx_cli_sandbox.probe_error())
            return cmd, env, workdir
        env = dict(env or {})
        try:
            plan = self._agy_sandbox_plan(cmd, env, workdir, chat_id, file_paths)
            with contextlib.suppress(OSError):
                tmp_dir = os.path.join(plan["workdir"], ".tmp")
                os.makedirs(tmp_dir, mode=0o700, exist_ok=True)
                env["TMPDIR"] = tmp_dir
            run_cmd, run_env = gnx_cli_sandbox.wrap(
                cmd, env, home=plan["home"], keep_ro=plan["ro"], keep_rw=plan["rw"], hide=plan["hide"],
                sockets=plan["sockets"], tcp_ports=plan["ports"], python=py, rw_roots=plan["rw_roots"],
            )
        except Exception as exc:
            logger.warning("Gemini: agy sandbox refused to start: %s", exc)
            raise RuntimeError(f"песочница agy не собралась ({exc}) - запуск отменён") from exc
        return run_cmd, run_env, plan["workdir"]

    def _agy_sandbox_wrap_sync(self, cmd: list, env: dict, workdir=None) -> tuple:
        self._refuse_unprotected_cli()
        if not self.config.get("cli_isolation", True) or not gnx_cli_sandbox:
            return cmd, env, workdir
        py = sys.executable or "python3"
        if not gnx_cli_sandbox.available(py):
            return cmd, env, workdir
        try:
            plan = self._agy_sandbox_plan(cmd, env, workdir or "")
            run_cmd, run_env = gnx_cli_sandbox.wrap(
                cmd, env, home=plan["home"], keep_ro=plan["ro"], keep_rw=plan["rw"], hide=plan["hide"],
                sockets=plan["sockets"], tcp_ports=plan["ports"], python=py, rw_roots=plan["rw_roots"],
            )
        except Exception as exc:
            logger.warning("Gemini: agy sandbox refused to start for a pool check: %s", exc)
            raise RuntimeError(f"песочница agy не собралась ({exc})") from exc
        return run_cmd, run_env, plan["workdir"]

    def _eval_sandbox_ready(self) -> bool:
        return bool(gnx_landlock and gnx_landlock.supported_abi() >= 1)

    def _eval_isolation_wrap(self, cmd: list, env: dict, workspace: str = "", read_only: bool = False) -> tuple:
        if not gnx_landlock or gnx_landlock.supported_abi() < 1:
            if not getattr(self, "_eval_landlock_warned", False):
                self._eval_landlock_warned = True
                logger.warning("Gemini: Landlock is not available - the bridge's eval worker relies on its audit hook only.")
            return cmd, env
        deny = self._eval_deny_roots()
        allow = []
        for p in [sys.prefix, getattr(sys, "base_prefix", ""), os.path.dirname(os.path.realpath(sys.executable or ""))]:
            if p:
                allow.append(p)
        for p in sys.path:
            if p and ("site-packages" in p or "dist-packages" in p):
                allow.append(p)
        allow = [p for p in allow if not any(
            os.path.realpath(p) == os.path.realpath(d) or os.path.realpath(d).startswith(os.path.realpath(p) + os.sep)
            for d in deny)]
        return gnx_landlock.wrap(list(cmd), env, deny, allow, python=sys.executable or "python3", isolate=True,
                                 strict=True,
                                 write_roots=["/dev/null"] if read_only else [p for p in (workspace, "/dev/null") if p])

    def _eval_deny_roots(self) -> list:
        home = os.path.expanduser("~")
        own_root = str(gnx_paths.heroku_root()) if gnx_paths else os.getcwd()
        installs = gnx_landlock.find_heroku_installs(home, [own_root]) if gnx_landlock else [own_root]
        extra = [".ssh", ".gnupg", ".claude", ".claude.json", ".codex", ".gemini", ".aws", ".docker", ".kube",
                 ".netrc", ".git-credentials", ".pgpass", ".config/antigravity", ".config/gh", ".config/opencode",
                 ".local/share/opencode", ".qwen", ".copilot", ".config/git/credentials"]
        return sorted({*installs, *(os.path.join(home, e) for e in extra)})

    def _eval_memory_problem(self, what: str = "eval") -> str:
        if not gnx_memguard or not self._memory_light():
            return ""
        free_mb = gnx_memguard.headroom_mb()
        if free_mb is not None and free_mb < 160:
            return f"мало памяти для {what}: свободно ~{free_mb} МБ, нужно ~160"
        return ""

    def _codex_eval_wrapper_source(self, code: str) -> tuple:
        source = str(code or "").strip()
        if self._codex_eval_is_expression(source):
            body = f"return ({source})"
        else:
            body = self._codex_eval_return_last_expr(source)
        entry = "__claudechatgpt_eval_main__"
        return (
            f"async def {entry}():\n"
            f"{self._codex_indent_python_block(body)}\n"
            "    pass\n",
            entry,
        )

    def _cli_memory_problem(self):
        if not gnx_memguard or not self._memory_light():
            return ""
        need = gnx_memguard.CLI_MIN_HEADROOM_MB
        now = time.monotonic()
        recent = [t for t in getattr(self, "_cli_recent_spawns", []) if now - t < 10]
        free_mb = gnx_memguard.headroom_mb()
        if free_mb is None:
            return ""
        free_mb -= len(recent) * need
        if free_mb < need:
            gc.collect()
            trim = _glibc_malloc_trim()
            if trim is not None:
                with contextlib.suppress(Exception):
                    trim(0)
            again = gnx_memguard.headroom_mb()
            free_mb = (again if again is not None else 0) - len(recent) * need
        if free_mb >= need:
            recent.append(now)
            self._cli_recent_spawns = recent
            return ""
        free_mb = max(0, free_mb)
        return (
            f"Мало памяти: свободно ~{free_mb} МБ, а CLI-агенту нужно ~{gnx_memguard.CLI_MIN_HEADROOM_MB} МБ - "
            "запуск мог бы уронить юзербот. Подожди окончания других запросов или переключись на API-провайдера "
            "(.gcfg). Режим памяти: memory_mode."
        )

    def _schedule_heap_trim(self, delay: float = 60.0) -> None:
        if getattr(self, "_heap_trim_pending", False) or _glibc_malloc_trim() is None:
            return
        self._heap_trim_pending = True

        async def _later():
            try:
                await asyncio.sleep(delay)
                trim = _glibc_malloc_trim()
                if trim is not None:
                    await asyncio.to_thread(trim, 0)
            except Exception:
                pass
            finally:
                self._heap_trim_pending = False

        with contextlib.suppress(Exception):
            _spawn(_later())

    async def _heap_trim_loop(self) -> None:
        trim = _glibc_malloc_trim()
        if trim is None:
            return
        try:
            for _ in range(180):
                loader_mod = self.lookup("loader")
                if not loader_mod or getattr(loader_mod, "fully_loaded", True):
                    break
                await asyncio.sleep(5)
            while True:
                before = _process_rss_mb()
                await asyncio.to_thread(trim, 0)
                after = _process_rss_mb()
                if before - after >= 5:
                    logger.info(
                        "Gemini: вернул ОС %.0f МБ освобождённой памяти (RSS %.0f → %.0f МБ).",
                        before - after,
                        before,
                        after,
                    )
                await asyncio.sleep(3600)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Gemini: heap trim skipped: %s", exc)
