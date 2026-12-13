"""Клетка CLI-агентов: песочница из пространств имён (gnx/cli_sandbox.py) для Claude Code, Codex, OpenCode, Copilot, Qwen.

Why: Landlock (gnx/landlock.py) closes only the folders it is told about. An agent under it could still write anywhere
else (/etc/cron.d, ~/.bashrc), and `systemd-run` made PID 1 start a process that Landlock does not cover (it restricts
a process and its own children, never one started on request), which opened the userbot's database. The cage covers
the home folder, makes the system read-only and /run empty, and gives the agent back only what it needs: its program,
its login/state folder, its working folder, the bridge's files and socket. Same mechanism and same promise as for agy.
"""

import os
import sys
import shutil
import contextlib
from urllib.parse import urlparse

from heroku import utils
from gnx import cli_sandbox as gnx_cli_sandbox, landlock as gnx_landlock, paths as gnx_paths
from ..base import _ORCH_TURN, logger

CAGE_PROVIDERS = frozenset({"claude_code", "codex", "opencode", "gh_copilot", "qwen_cli"})

_CAGE_HOME = {
    "claude_code": {
        "rw": (".claude",),
        "ro": (".local/share/claude", ".claude.json"),
        "guard": (".claude/settings.json", ".claude/settings.local.json", ".claude/plugins", ".claude/skills",
                  ".claude/commands", ".claude/agents", ".claude/hooks"),
    },
    "codex": {
        "rw": (".codex",),
        "ro": (".codex/packages",),
        "guard": (".codex/config.toml", ".codex/plugins", ".codex/hooks.json"),
    },
    "opencode": {
        "rw": (".local/share/opencode", ".local/state/opencode", ".cache/opencode"),
        "ro": (".config/opencode",),
        "make": (".config/opencode",),
        "guard": (),
    },
    "gh_copilot": {"rw": (".copilot",), "ro": (".config/gh",), "guard": ()},
    "qwen_cli": {"rw": (".qwen",), "ro": (), "guard": (".qwen/settings.json",)},
}

_CAGE_SEED = {
    ".config/opencode": {
        ".gitignore": "node_modules\npackage.json\npackage-lock.json\nbun.lock\n.gitignore",
        "opencode.jsonc": '{\n  "$schema": "https://opencode.ai/config.json"\n}',
    },
}

_SYSTEM_TREES = ("/etc", "/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/boot", "/dev", "/proc", "/sys", "/run",
                 "/var/spool", "/var/lib", "/var/backups", "/var/log")
_SYSTEM_FOLDERS = frozenset(_SYSTEM_TREES) | {"/var", "/opt", "/srv", "/mnt", "/media", "/tmp", "/home", "/root"}


class CliCageMixin:
    def _cli_cage_wanted(self, provider: str) -> bool:
        return bool(self.config.get("cli_cage", False)) and self.config.get("cli_isolation", True) \
            and str(provider or "") in CAGE_PROVIDERS

    @staticmethod
    def _cli_cage_alt_state(provider: str, env: dict, home: str) -> str:
        profile = os.path.realpath(str((env or {}).get("HOME") or home))
        if profile != home:
            return profile
        codex_home = str((env or {}).get("CODEX_HOME") or "").strip()
        if provider == "codex" and codex_home and os.path.realpath(codex_home) != os.path.realpath(os.path.join(home, ".codex")):
            return os.path.realpath(codex_home)
        return ""

    def _cli_orch_roots(self):
        ws = str((_ORCH_TURN.get() or {}).get("workspace") or "")
        if not ws or not os.path.isdir(ws):
            return [], []
        role = self._orch_role()
        return ([ws], []) if role == "worker" else ([], [ws] if role == "master" else [])

    @staticmethod
    def _cli_install_roots(program: str, env: dict, home: str) -> list:
        found = []

        def below_home(path: str, depth: int = 2) -> bool:
            rel = os.path.relpath(path, home)
            return not rel.startswith("..") and len(rel.split(os.sep)) >= depth

        real = os.path.realpath(program) if program else ""
        if real and below_home(real):
            here = os.path.dirname(real)
            for _ in range(8):
                if not below_home(here):
                    break
                if os.path.isfile(os.path.join(here, "package.json")):
                    found.append(here)
                    break
                here = os.path.dirname(here)
        node = shutil.which("node", path=str((env or {}).get("PATH") or "")) or ""
        node = os.path.realpath(node) if node else ""
        if node and below_home(node):
            prefix = os.path.dirname(os.path.dirname(node))
            whole = below_home(prefix) and any(os.path.isdir(os.path.join(prefix, rel))
                                              for rel in ("lib/node_modules", "include/node"))
            found.append(prefix if whole else node)
        return found

    def _cli_cage_plan(self, provider: str, cmd: list, env: dict, workdir: str, chat_id=None, file_paths=None,
                       extra_roots=(), ro_roots=()) -> dict:
        home = os.path.realpath(os.path.expanduser("~"))
        profile = os.path.realpath(str((env or {}).get("HOME") or home))
        own_root = str(gnx_paths.heroku_root()) if gnx_paths else os.getcwd()
        installs = gnx_landlock.find_heroku_installs(home, [own_root]) if gnx_landlock else [os.path.realpath(own_root)]
        table = _CAGE_HOME.get(provider, {"rw": (), "ro": (), "guard": ()})
        ro, rw, ro_late, hide = [], [], [], []

        program = str(cmd[0]) if cmd else ""
        for p in (program, os.path.realpath(program) if program else ""):
            if p and os.path.exists(p):
                ro.append(p)
        ro += self._cli_install_roots(program, env, home)
        for p in (sys.prefix, getattr(sys, "base_prefix", ""), os.path.dirname(os.path.realpath(sys.executable or ""))):
            if p:
                ro.append(p)
        for root in installs:
            ro += [os.path.join(root, "tg_mcp_server.py"), os.path.join(root, "telegram_mcp_tools.json")]
            if not (root + os.sep).startswith(home + os.sep):
                hide.append(root)
        rw_roots = []
        alt_state = self._cli_cage_alt_state(provider, env, home)
        if alt_state:
            rw.append(alt_state)
            rw_roots.append(alt_state)
            if provider == "claude_code":
                server_claude = os.path.realpath(os.path.join(home, ".claude"))
                for name, bucket in (("plugins", ro), ("projects", rw)):
                    link = os.path.join(alt_state, ".claude", name)
                    target = os.path.realpath(link) if os.path.islink(link) else ""
                    if target and os.path.isdir(target) and target == os.path.join(server_claude, name):
                        bucket.append(target)
                        if bucket is rw:
                            rw_roots.append(target)
        else:
            for rel in table["rw"]:
                path = os.path.join(home, rel)
                if os.path.lexists(path) and not os.path.islink(path):
                    rw.append(path)
                    rw_roots.append(os.path.realpath(path))
        for rel in (*table["ro"], *(() if alt_state else table["guard"])):
            path = os.path.join(home, rel)
            if os.path.lexists(path) and not os.path.islink(path):
                (ro_late if any(path.startswith(w + os.sep) for w in rw) else ro).append(path)
        sandbox_base = os.path.realpath(os.path.join(home, ".gemini", "gnx-workspace"))
        wd_roots = [sandbox_base] + ([profile] if profile != home else [])

        def secret_dot_folder(path: str) -> bool:
            if path == sandbox_base or path.startswith(sandbox_base + os.sep):
                return False
            rel = os.path.relpath(path, home)
            return not rel.startswith("..") and rel.split(os.sep)[0].startswith(".")

        for key in (f"{provider}_workdir", "cli_workdir"):
            with contextlib.suppress(Exception):
                value = str(self.config.get(key) or "").strip()
                if value:
                    configured = os.path.realpath(os.path.normpath(os.path.expanduser(value)))
                    if not any(configured == r or configured.startswith(r + os.sep) for r in installs) \
                            and not secret_dot_folder(configured):
                        wd_roots.append(configured)
        wd_roots += [os.path.realpath(str(r)) for r in extra_roots if r and not secret_dot_folder(os.path.realpath(str(r)))]
        chat_ws = ""
        if chat_id is not None:
            with contextlib.suppress(Exception):
                chat_ws = os.path.realpath(self._get_chat_workspace(chat_id))
                wd_roots.append(chat_ws)

        def under(path: str, roots) -> bool:
            return any(path == r or path.startswith(r.rstrip(os.sep) + os.sep) for r in roots if r)

        def too_wide(path: str) -> bool:
            if path == os.sep or any(inner == path or inner.startswith(path.rstrip(os.sep) + os.sep)
                                     for inner in [home, *installs]):
                return True
            return path in _SYSTEM_FOLDERS or any(path.startswith(top + os.sep) for top in _SYSTEM_TREES)

        wd = os.path.realpath(str(workdir or ""))
        if (not wd or wd == home or not os.path.isdir(wd) or not under(wd, wd_roots) or under(wd, installs)
                or too_wide(wd) or under(wd, [os.path.join(home, rel) for rel in table["ro"]])):
            wanted = wd
            wd = self._cli_sandbox_dir(provider)
            if not wd:
                raise RuntimeError(f"нет безопасной рабочей папки для {provider} (~/.gemini/gnx-workspace/{provider})")
            seen = self.__dict__.setdefault("_cli_cage_fallback_seen", set())
            if wanted and wanted != os.path.realpath(wd) and (provider, wanted) not in seen:
                seen.add((provider, wanted))
                logger.warning("Gemini: the folder %r is not allowed as a working folder inside the CLI cage; %s works in %s.",
                               wanted, provider, wd)
        rw.append(wd)
        rw_roots.append(os.path.realpath(wd))
        if chat_ws:
            rw.append(chat_ws)
            rw_roots.append(chat_ws)
        for r in extra_roots:
            if r and os.path.isdir(str(r)):
                rw.append(os.path.realpath(str(r)))
                rw_roots.append(os.path.realpath(str(r)))
        for r in ro_roots:
            if r and os.path.isdir(str(r)):
                ro.append(os.path.realpath(str(r)))
        for fp in file_paths or ():
            real = os.path.realpath(str(fp or ""))
            if real and os.path.isfile(real) and not self._bridge_secret_reason(real):
                ro.append(real)
        hide += [p for p in gnx_cli_sandbox.SYSTEM_SECRETS if os.path.lexists(p)]
        sock = str((env or {}).get("GEMINI_MCP_SOCKET") or "")
        sockets = [sock] if sock else []
        ports = set(gnx_cli_sandbox.DEFAULT_TCP_PORTS)
        for key in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
            with contextlib.suppress(Exception):
                port = urlparse(str((env or {}).get(key) or "")).port
                if port:
                    ports.add(int(port))
        return {"home": home, "ro": ro, "rw": rw, "ro_late": ro_late, "hide": hide, "sockets": sockets,
                "ports": sorted(ports), "workdir": wd, "rw_roots": rw_roots}

    def _cli_cage_state_dirs(self, provider: str, env: dict) -> None:
        home = os.path.realpath(os.path.expanduser("~"))
        if self._cli_cage_alt_state(provider, env, home):
            return
        table = _CAGE_HOME.get(provider, {})
        for rel in (*table.get("rw", ()), *table.get("make", ())):
            path = os.path.join(home, rel)
            if not os.path.lexists(path):
                with contextlib.suppress(OSError):
                    os.makedirs(path, mode=0o700)
            seed = _CAGE_SEED.get(rel)
            if seed and os.path.isdir(path) and not os.path.islink(path) and not os.listdir(path):
                for name, text in seed.items():
                    with contextlib.suppress(OSError), open(os.path.join(path, name), "x", encoding="utf-8") as fh:
                        fh.write(text)

    @staticmethod
    def _cli_cage_tmpdir(workdir: str) -> str:
        tmp = os.path.join(workdir, ".tmp")
        try:
            if os.path.islink(tmp):
                os.unlink(tmp)
            os.makedirs(tmp, mode=0o700, exist_ok=True)
            if os.path.realpath(tmp) != os.path.join(os.path.realpath(workdir), ".tmp"):
                return ""
        except OSError:
            return ""
        return tmp

    async def _cli_cage_wrap(self, cmd: list, env: dict, provider: str, workdir: str, chat_id=None, file_paths=None,
                             extra_roots=(), ro_roots=()):
        py = sys.executable or "python3"
        if not await utils.run_sync(gnx_cli_sandbox.available, py):
            if not getattr(self, "_cli_cage_warned", False):
                self._cli_cage_warned = True
                logger.warning("Gemini: the CLI cage is not available on this server (%s) - Landlock is used.",
                               gnx_cli_sandbox.probe_error())
            return None
        env = dict(env or {})
        try:
            self._cli_cage_state_dirs(provider, env)
            plan = self._cli_cage_plan(provider, cmd, env, workdir, chat_id, file_paths, extra_roots, ro_roots)
            tmp_dir = self._cli_cage_tmpdir(plan["workdir"])
            if tmp_dir:
                env["TMPDIR"] = tmp_dir
            if "PWD" in env:
                env["PWD"] = plan["workdir"]
            run_cmd, run_env = gnx_cli_sandbox.wrap(
                cmd, env, home=plan["home"], keep_ro=plan["ro"], keep_rw=plan["rw"], keep_ro_late=plan["ro_late"],
                hide=plan["hide"], sockets=plan["sockets"], tcp_ports=plan["ports"], python=py,
                rw_roots=plan["rw_roots"],
            )
        except Exception as exc:
            logger.warning("Gemini: CLI cage refused to start: %s", exc)
            raise RuntimeError(f"клетка CLI не собралась ({exc}) - запуск отменён") from exc
        return run_cmd, run_env, plan["workdir"]

    async def _cli_effective_workdir(self, provider: str, env: dict, workdir: str, chat_id=None, extra_roots=()) -> str:
        if not self._cli_cage_wanted(provider):
            return workdir
        if not await utils.run_sync(gnx_cli_sandbox.available, sys.executable or "python3"):
            return workdir
        try:
            return self._cli_cage_plan(provider, [], dict(env or {}), workdir, chat_id, None, extra_roots)["workdir"]
        except Exception:
            return workdir

    async def _cli_isolate(self, cmd: list, env: dict, provider: str, workdir: str, chat_id=None, file_paths=None,
                           extra_roots=(), ro_roots=()):
        self._refuse_unprotected_cli()
        if self._cli_cage_wanted(provider):
            caged = await self._cli_cage_wrap(cmd, env, provider, workdir, chat_id, file_paths, extra_roots, ro_roots)
            if caged:
                return caged
        run_cmd, run_env = self._cli_isolation_wrap(cmd, env, provider)
        return run_cmd, run_env, workdir
