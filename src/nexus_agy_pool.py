"""Пул аккаунтов Antigravity (agy): вход, квоты и переключение."""

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger("nexus_agy_pool")

try:
    from gnx import paths as _gnx_paths
except ImportError:
    _gnx_paths = None
from gnx import safe_fs as _safe_fs, timezone_utils as _tz
from gnx.providers.cli_subs_pool import _bucket_reset_ts, _fmt_reset_eta

DEFAULT_SERVER_CLI_DIR = str(_gnx_paths.antigravity_cli_dir()) if _gnx_paths else os.path.expanduser("~/.gemini/antigravity-cli")
DEFAULT_SERVER_TOKEN_FILE = str(_gnx_paths.antigravity_token_file()) if _gnx_paths else os.path.expanduser("~/.gemini/antigravity-cli/antigravity-oauth-token")
DEFAULT_POOL_DIR = str(_gnx_paths.antigravity_pool_dir()) if _gnx_paths else os.path.expanduser("~/.gemini/antigravity-pool")
DEFAULT_AGY_BIN = _gnx_paths.agy_bin_path() if _gnx_paths else (shutil.which("agy") or os.path.expanduser("~/.local/bin/agy"))

API_KEY_PROFILE_DIRNAME = "apikey"


def usage_bucket_view(bucket: dict) -> Tuple[float, str]:
    pct = float(bucket.get("remaining_fraction", 0.0) or 0.0) * 100.0
    reset_ts = _bucket_reset_ts({"resets_at": bucket.get("reset_time")})
    if reset_ts and reset_ts <= time.time():
        return 100.0, "↻ сброшен"
    eta = "" if pct >= 99.5 else _fmt_reset_eta(reset_ts)
    return pct, f"↻ {eta}" if eta else ""


def parse_agy_models_output(text: str) -> List[str]:
    models: List[str] = []
    for line in str(text or "").splitlines():
        clean = re.sub(r"\x1b\[[0-9;]*[a-zA-Z]", "", line).strip()
        if not clean or clean.startswith(("Fetching", "Available", "-")):
            continue
        token = clean.split()[0].strip()
        if re.match(r"^[a-z0-9][a-z0-9._-]+$", token) and token not in models:
            models.append(token)
    return models


SHARED_CLI_ENTRIES = (
    "brain",
    "conversations",
    "mcp",
    "builtin",
    "settings.json",
    "annotations",
    "implicit",
    "bin",
)

_MACHINE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
_MOUNT_WRAP_SH = (
    'mid="$1"; shift; '
    'mount --bind "$mid" /etc/machine-id 2>/dev/null || true; '
    'if [ -e /var/lib/dbus/machine-id ] && [ ! -L /var/lib/dbus/machine-id ]; then '
    'mount --bind "$mid" /var/lib/dbus/machine-id 2>/dev/null || true; '
    'fi; '
    'exec "$@"'
)

PRO_MODEL_MARKERS = ("neon", "argon", "carbon", "orchestrator", "opus-5", "sonnet-5")
ULTRA_MODEL_NAMES: frozenset = frozenset()
TIER_CHOICES = ("standard", "pro", "ultra")

RATE_LIMIT_MARKERS = (
    "429",
    "rate limit",
    "ratelimit",
    "rate_limit",
    "too many requests",
    "resource_exhausted",
    "quota",
    "exceeded",
    "exhausted",
    "capacity",
    "overloaded",
    "try again later",
    "limit reached",
)

AUTH_ERROR_MARKERS = (
    "not logged into antigravity",
    "unauthorized",
    "unauthenticated",
    "invalid_grant",
    "token has been expired",
    "401",
    "403",
)


def mask_email(email: str) -> str:
    email = str(email or "").strip()
    if "@" not in email:
        if len(email) <= 4:
            return email or "unknown"
        return f"{email[:2]}***{email[-2:]}"
    local, domain = email.split("@", 1)
    if len(local) <= 2:
        masked_local = local[0] + "***"
    elif len(local) <= 5:
        masked_local = local[:2] + "***"
    else:
        masked_local = local[:3] + "***" + local[-1]
    return f"{masked_local}@{domain}"


def slugify_email(email: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(email or "").strip().lower()).strip("._-")
    if not clean:
        clean = "account"
    digest = hashlib.sha1(str(email).encode("utf-8", errors="ignore")).hexdigest()[:6]
    return f"{clean[:40]}_{digest}"


def is_ultra_model(model_name: str) -> bool:
    m = str(model_name or "").strip().lower()
    if not m:
        return False
    base = re.sub(r"-(?:low|medium|high|xhigh|max|minimal|none)$", "", m)
    return m in ULTRA_MODEL_NAMES or base in ULTRA_MODEL_NAMES or "ultra" in m


def is_pro_model(model_name: str) -> bool:
    m = str(model_name or "").strip().lower()
    return is_ultra_model(m) or any(marker in m for marker in PRO_MODEL_MARKERS)


def tier_priority(tier: str) -> int:
    return {"ultra": 5, "pro": 10, "unknown": 30, "standard": 50}.get(str(tier or "").lower(), 30)


def infer_tier_from_models(models: List[str]) -> str:
    if not models:
        return "unknown"
    if any(is_pro_model(m) for m in models):
        return "pro"
    return "standard"


def infer_tier_from_usage_groups(groups: List[dict]) -> str:
    if not groups:
        return "unknown"
    for g in groups:
        if not isinstance(g, dict):
            continue
        g_name = str(g.get("name") or "").strip().lower()
        g_desc = str(g.get("description") or "").strip().lower()
        b_ids = " ".join(
            str(b.get("id") or "").lower()
            for b in (g.get("buckets") or [])
            if isinstance(b, dict)
        )
        haystack = " ".join((g_name, b_ids, g_desc))
        if "for paid pro plans" in haystack or any(
            k in haystack for k in ("neon", "argon", "carbon", "orchestrator", "opus 5", "sonnet 5")
        ):
            return "pro"
    return "standard"


PLAN_LABEL_RE = re.compile(r"\((Google AI [A-Za-z][A-Za-z ]{1,24}?)\)")
_ANSI_RE = re.compile(r"\x1b\[[0-9;?<>]*[A-Za-z~]|\x1b\][^\x07]*\x07|\x1b[()][A-Z0-9]")
PLAN_CACHE_TTL_SEC = 24 * 3600


def plan_label_to_tier(label: str) -> str:
    low = str(label or "").lower()
    if "ultra" in low:
        return "ultra"
    if "pro" in low or "plus" in low:
        return "pro"
    if "free" in low or "standard" in low:
        return "standard"
    return "unknown"


def probe_plan_label_sync(cmd: List[str], env: dict, cwd: str, timeout: float = 25.0) -> str:
    import fcntl
    import pty
    import select
    import signal
    import struct
    import termios

    master, slave = pty.openpty()
    with contextlib.suppress(Exception):
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 160, 0, 0))
    run_env = dict(env)
    run_env.setdefault("TERM", "xterm-256color")
    proc = subprocess.Popen(
        cmd, stdin=slave, stdout=slave, stderr=slave, env=run_env, cwd=cwd,
        start_new_session=True, close_fds=True,
    )
    os.close(slave)
    buf, label = b"", ""
    deadline = time.time() + timeout
    try:
        while time.time() < deadline and proc.poll() is None:
            ready, _, _ = select.select([master], [], [], 0.4)
            if ready:
                try:
                    chunk = os.read(master, 65536)
                except OSError:
                    break
                if not chunk:
                    break
                buf += chunk
            text = _ANSI_RE.sub("\n", buf.decode("utf-8", errors="replace"))
            match = PLAN_LABEL_RE.search(text)
            if match:
                label = " ".join(match.group(1).split())
                break
            low = text.lower()
            if "do you trust" in low or "choose your color scheme" in low or "terms of service" in low:
                raise RuntimeError("agy first-run setup is not completed for this account")
    finally:
        for _ in range(2):
            with contextlib.suppress(Exception):
                os.write(master, b"\x03")
            time.sleep(0.3)
        try:
            proc.wait(timeout=3)
        except Exception:
            with contextlib.suppress(Exception):
                os.killpg(proc.pid, signal.SIGKILL)
            with contextlib.suppress(Exception):
                proc.wait(timeout=2)
        with contextlib.suppress(Exception):
            os.close(master)
    return label


def _reconcile_tier_from_cache(info: dict) -> str:
    manual = str(info.get("tier_manual") or "").lower()
    if manual in TIER_CHOICES:
        return manual
    plan_tier = str((info.get("plan") or {}).get("tier") or "").lower()
    if plan_tier in TIER_CHOICES:
        return plan_tier
    cur_tier = str(info.get("tier") or "unknown").lower()
    mc = info.get("models_cache") if isinstance(info.get("models_cache"), dict) else {}
    uc = info.get("usage_cache") if isinstance(info.get("usage_cache"), dict) else {}
    mc_models = mc.get("models") or []
    uc_groups = uc.get("groups") or []
    m_tier = infer_tier_from_models(mc_models)
    u_tier = infer_tier_from_usage_groups(uc_groups)
    rank = {"standard": 1, "pro": 2, "ultra": 3}
    known = [t for t in (m_tier, u_tier) if t in rank]
    if known:
        return max(known, key=rank.get)
    return cur_tier


def model_quota_group(model_name: str) -> str:
    m = str(model_name or "").strip().lower()
    if not m:
        return ""
    if any(k in m for k in ("argon", "orchestrator", "g1-pro")):
        return "argon"
    if any(k in m for k in ("claude", "opus", "sonnet", "gpt", "oss")):
        return "claude"
    if any(k in m for k in ("gemini", "carbon", "hydrogen", "flash", "pro")):
        return "gemini"
    return ""


def usage_group_key(group_name: str) -> str:
    low = str(group_name or "").strip().lower()
    if "argon" in low:
        return "argon"
    if "claude" in low or "gpt" in low:
        return "claude"
    if "gemini" in low:
        return "gemini"
    return ""


def is_rate_limit_error(error_text: str) -> bool:
    low = str(error_text or "").lower()
    return any(marker in low for marker in RATE_LIMIT_MARKERS)


def is_auth_error(error_text: str) -> bool:
    low = str(error_text or "").lower()
    return any(marker in low for marker in AUTH_ERROR_MARKERS)


def _safe_read_text(path: str, root: str, max_bytes: int = 1024 * 1024) -> Optional[str]:
    if _safe_fs:
        return _safe_fs.read_text(path, root, max_bytes=max_bytes)
    if os.path.islink(path) or not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return f.read(max_bytes)


def _atomic_write_json(path: str, data: Any, mode: int = 0o600, root: Optional[str] = None):
    if _safe_fs:
        payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
        _safe_fs.write_bytes(path, payload, root or os.path.dirname(os.path.abspath(path)), mode=mode)
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    with contextlib.suppress(Exception):
        os.chmod(tmp_path, mode)
    os.replace(tmp_path, path)
    with contextlib.suppress(Exception):
        os.chmod(path, mode)


def _make_profile_dir(path: str, root: str) -> None:
    if _safe_fs:
        os.close(_safe_fs.open_dir(path, root))
    else:
        os.makedirs(path, mode=0o700, exist_ok=True)


def _make_profile_link(src: str, dst: str, root: str) -> None:
    if _safe_fs:
        _safe_fs.symlink(src, dst, root)
    else:
        os.symlink(src, dst)


def _write_profile_text(path: str, text: str, root: str, mode: int) -> None:
    if _safe_fs:
        _safe_fs.write_text(path, text, root, mode=mode)
        return
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    with contextlib.suppress(Exception):
        os.chmod(path, mode)


def _token_fingerprint(token_data: dict) -> str:
    if not isinstance(token_data, dict):
        return ""
    tok = token_data.get("token") if isinstance(token_data.get("token"), dict) else {}
    raw = json.dumps(
        {
            "email": token_data.get("id_token_email", ""),
            "refresh": tok.get("refresh_token", ""),
            "access": tok.get("access_token", ""),
        },
        sort_keys=True,
    )
    return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]


def _parse_expiry_ts(token_data: dict) -> float:
    if not isinstance(token_data, dict):
        return 0.0
    tok = token_data.get("token") if isinstance(token_data.get("token"), dict) else {}
    expiry = str(tok.get("expiry") or "").strip()
    if not expiry:
        return 0.0
    with contextlib.suppress(Exception):
        dt = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
        return dt.timestamp()
    return 0.0


def _parse_reset_timestamp(text: str) -> Optional[float]:
    if not text:
        return None
    iso_m = re.search(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))", text)
    if iso_m:
        with contextlib.suppress(Exception):
            dt = datetime.fromisoformat(iso_m.group(1).replace("Z", "+00:00"))
            ts = dt.timestamp()
            if ts > time.time():
                return ts
    rel_compound = re.search(
        r"(?:retry[-_\s]*after|try again|wait|reset)[^0-9a-zA-Z]{0,20}"
        r"(?:(\d+)\s*h(?:ours?|rs?)?\s*)?(?:(\d+)\s*m(?:in(?:utes?)?)?\s*)?(?:(\d+)\s*s(?:ec(?:onds?)?)?)?",
        text.lower(),
    )
    if rel_compound and any(rel_compound.groups()):
        h = int(rel_compound.group(1) or 0)
        m = int(rel_compound.group(2) or 0)
        s = int(rel_compound.group(3) or 0)
        total_sec = h * 3600 + m * 60 + s
        if total_sec > 0:
            return time.time() + max(30, total_sec)
    retry_num = re.search(r"retry[-_\s]*after\s*[:=]\s*(\d+)", text.lower())
    if retry_num:
        return time.time() + max(30, int(retry_num.group(1)))
    return None


@dataclass
class AgyPoolAccount:
    email: str
    slug: str
    profile_home: str
    token_path: str
    tier: str = "unknown"
    enabled: bool = True
    priority: int = 30
    cooldown_until: float = 0.0
    last_used_at: float = 0.0
    last_error: str = ""
    usage_cache: Optional[dict] = None
    models_cache: Optional[dict] = None
    group_cooldowns: Optional[dict] = None
    machine_id: str = ""
    installation_id: str = ""
    machine_id_file: str = ""
    tier_manual: str = ""
    plan_label: str = ""


class NexusAgyPool:

    def __init__(
        self,
        pool_dir: str = DEFAULT_POOL_DIR,
        server_cli_dir: str = DEFAULT_SERVER_CLI_DIR,
        server_token_file: str = DEFAULT_SERVER_TOKEN_FILE,
    ):
        self.pool_dir = os.path.abspath(pool_dir)
        self.profiles_dir = os.path.join(self.pool_dir, "profiles")
        self.registry_path = os.path.join(self.pool_dir, "pool.json")
        self.server_cli_dir = os.path.abspath(server_cli_dir)
        self._server_token_pinned = None if server_token_file == DEFAULT_SERVER_TOKEN_FILE else os.path.abspath(server_token_file)
        os.makedirs(self.profiles_dir, mode=0o700, exist_ok=True)
        with contextlib.suppress(Exception):
            os.chmod(self.pool_dir, 0o700)
            os.chmod(self.profiles_dir, 0o700)
        self.sandbox_wrap = None

    def _sandboxed(self, cmd: List[str], env: dict, cwd: Optional[str] = None) -> Tuple[List[str], dict, Optional[str]]:
        env = _tz.cli_env(dict(env or {}))
        wrap = getattr(self, "sandbox_wrap", None)
        if wrap is None:
            return list(cmd), env, cwd
        return wrap(list(cmd), env, cwd)

    def _load_registry(self) -> dict:
        if os.path.isfile(self.registry_path):
            with open(self.registry_path, "rb") as f:
                raw = f.read()
            try:
                data = json.loads(raw.decode("utf-8"))
            except ValueError:
                data = None
            if isinstance(data, dict):
                data.setdefault("rotation_mode", "failover")
                data.setdefault("active_account", "")
                data.setdefault("auto_refresh_limits", False)
                data.setdefault("last_synced_server_email", "")
                data.setdefault("last_synced_fingerprint", "")
                data.setdefault("accounts", {})
                return data
            kept = f"{self.registry_path}.broken-{hashlib.sha1(raw).hexdigest()[:8]}"
            if not os.path.exists(kept):
                fd = os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as f:
                    f.write(raw)
            logger.error("The agy account list is damaged; its content is kept in %s", kept)
        return {
            "rotation_mode": "failover",
            "active_account": "",
            "auto_refresh_limits": False,
            "last_synced_server_email": "",
            "last_synced_fingerprint": "",
            "accounts": {},
        }

    def _save_registry(self, data: dict):
        _atomic_write_json(self.registry_path, data, mode=0o600)

    def _ensure_profile_identity(self, profile_home: str, profile_cli: str, profile_config: str) -> Tuple[str, str, str]:
        profile_ag_cfg = os.path.join(profile_config, "antigravity")
        if os.path.islink(profile_ag_cfg):
            with contextlib.suppress(Exception):
                if _safe_fs:
                    _safe_fs.remove(profile_ag_cfg, profile_home)
                else:
                    os.unlink(profile_ag_cfg)
        _make_profile_dir(profile_ag_cfg, profile_home)

        _make_profile_dir(os.path.join(profile_home, ".cache"), profile_home)
        _make_profile_dir(os.path.join(profile_home, ".local", "share"), profile_home)

        inst_file = os.path.join(profile_cli, "installation_id")
        if os.path.islink(inst_file):
            with contextlib.suppress(Exception):
                if _safe_fs:
                    _safe_fs.remove(inst_file, profile_home)
                else:
                    os.unlink(inst_file)
        inst_id = ""
        with contextlib.suppress(Exception):
            inst_id = (_safe_read_text(inst_file, profile_home, 4096) or "").strip()
        if not inst_id:
            inst_id = str(uuid.uuid4())
            _write_profile_text(inst_file, inst_id + "\n", profile_home, 0o600)

        mid_file = os.path.join(profile_home, ".machine-id")
        mid = ""
        with contextlib.suppress(Exception):
            cand = (_safe_read_text(mid_file, profile_home, 4096) or "").strip().lower()
            if _MACHINE_ID_RE.match(cand):
                mid = cand
        if not mid:
            mid = uuid.uuid4().hex
            _write_profile_text(mid_file, mid + "\n", profile_home, 0o644)
        return mid_file, mid, inst_id

    def _link_server_mcp_config(self, home: str) -> None:
        server_mcp = os.path.join(os.path.dirname(self.server_cli_dir), "config", "mcp_config.json")
        cfg_dir = os.path.join(home, ".gemini", "config")
        dst_mcp = os.path.join(cfg_dir, "mcp_config.json")
        if not os.path.exists(server_mcp) or os.path.islink(dst_mcp):
            return
        with contextlib.suppress(Exception):
            if not os.path.lexists(dst_mcp):
                if _safe_fs:
                    _safe_fs.symlink(server_mcp, dst_mcp, home)
                else:
                    os.makedirs(cfg_dir, mode=0o700, exist_ok=True)
                    os.symlink(server_mcp, dst_mcp)
                return
            own = {}
            with contextlib.suppress(Exception):
                raw = (_safe_read_text(dst_mcp, home) or "").strip()
                own = json.loads(raw) if raw else {}
            own_servers = own.get("mcpServers") if isinstance(own, dict) else None
            if not own_servers:
                if _safe_fs:
                    _safe_fs.remove(dst_mcp, home)
                    _safe_fs.symlink(server_mcp, dst_mcp, home)
                else:
                    os.unlink(dst_mcp)
                    os.symlink(server_mcp, dst_mcp)
                return
            with open(server_mcp, "r", encoding="utf-8") as f:
                shared = (json.load(f) or {}).get("mcpServers") or {}
            missing = {k: v for k, v in shared.items() if k not in own_servers}
            if missing:
                own_servers.update(missing)
                _atomic_write_json(dst_mcp, own, mode=0o600, root=home)

    def _ensure_shared_dirs(self) -> None:
        for entry in ("brain", "conversations"):
            with contextlib.suppress(OSError):
                os.makedirs(os.path.join(self.server_cli_dir, entry), mode=0o700, exist_ok=True)

    def _ensure_profile_layout(self, slug: str) -> Tuple[str, str]:
        profile_home = os.path.join(self.profiles_dir, slug)
        profile_gemini = os.path.join(profile_home, ".gemini")
        profile_cli = os.path.join(profile_gemini, "antigravity-cli")
        profile_cache = os.path.join(profile_cli, "cache")
        profile_config = os.path.join(profile_home, ".config")

        os.makedirs(profile_home, mode=0o700, exist_ok=True)
        for path in (profile_cli, profile_cache, profile_config):
            _make_profile_dir(path, profile_home)

        self._ensure_shared_dirs()
        for entry in SHARED_CLI_ENTRIES:
            src = os.path.join(self.server_cli_dir, entry)
            dst = os.path.join(profile_cli, entry)
            if os.path.exists(src) and not os.path.lexists(dst):
                with contextlib.suppress(Exception):
                    _make_profile_link(src, dst, profile_home)

        self._link_server_mcp_config(profile_home)
        self._ensure_profile_identity(profile_home, profile_cli, profile_config)
        token_path = str(_gnx_paths.freshest_token_file(profile_cli)) if _gnx_paths else os.path.join(
            profile_cli, "antigravity-oauth-token")
        return profile_home, token_path

    def supports_isolated_machine_id(self) -> bool:
        cached = getattr(self, "_machine_id_mount_supported", None)
        if cached is not None:
            return bool(cached)
        if os.name != "posix" or not os.path.isfile("/etc/machine-id"):
            self._machine_id_mount_supported = False
            return False
        unshare_bin = shutil.which("unshare")
        if not unshare_bin:
            self._machine_id_mount_supported = False
            return False
        probe_file = os.path.join(self.pool_dir, ".probe_machine_id")
        try:
            with open(probe_file, "w", encoding="utf-8") as f:
                f.write("0123456789abcdef0123456789abcdef\n")
            res = subprocess.run(
                [unshare_bin, "-m", "sh", "-c", 'mount --bind "$1" /etc/machine-id', "probe", probe_file],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
            ok = res.returncode == 0
        except Exception:
            ok = False
        finally:
            with contextlib.suppress(Exception):
                if os.path.exists(probe_file):
                    os.remove(probe_file)
        self._machine_id_mount_supported = ok
        return ok

    def prepare_account_subprocess(
        self,
        cmd: List[str],
        acc: Optional[AgyPoolAccount],
        base_env: Optional[dict] = None,
    ) -> Tuple[List[str], dict]:
        env = dict(base_env if base_env is not None else os.environ)
        if not acc:
            return list(cmd), env
        profile_home = acc.profile_home
        self._link_server_mcp_config(profile_home)
        env["HOME"] = profile_home
        env["XDG_CONFIG_HOME"] = os.path.join(profile_home, ".config")
        env["XDG_CACHE_HOME"] = os.path.join(profile_home, ".cache")
        env["XDG_DATA_HOME"] = os.path.join(profile_home, ".local", "share")
        mid_file = acc.machine_id_file or os.path.join(profile_home, ".machine-id")
        if os.path.isfile(mid_file) and self.supports_isolated_machine_id():
            unshare_bin = shutil.which("unshare") or "unshare"
            wrapped = [unshare_bin, "-m", "sh", "-c", _MOUNT_WRAP_SH, "agy_wrap", mid_file, *cmd]
            return wrapped, env
        return list(cmd), env

    def _read_token_file(self, path: str, root: Optional[str] = None) -> Optional[dict]:
        try:
            raw = _safe_read_text(path, root or os.path.dirname(os.path.abspath(path)))
            if not raw:
                return None
            data = json.loads(raw)
            if isinstance(data, dict) and isinstance(data.get("token"), dict):
                return data
        except Exception:
            pass
        return None

    def upsert_token_data(self, token_data: dict, source_mtime: float = 0.0, make_active: bool = False) -> Tuple[Optional[str], bool]:
        if not isinstance(token_data, dict) or not isinstance(token_data.get("token"), dict):
            return None, False


        email = str(token_data.get("id_token_email") or "").strip().lower()
        if not email:
            fp = _token_fingerprint(token_data)
            email = f"account-{fp[:8]}"

        slug = slugify_email(email)
        profile_home, profile_token_path = self._ensure_profile_layout(slug)

        existing_token = self._read_token_file(profile_token_path, profile_home)
        updated = False

        if existing_token is None:
            _atomic_write_json(profile_token_path, token_data, mode=0o600, root=profile_home)
            updated = True
        else:
            old_fp = _token_fingerprint(existing_token)
            new_fp = _token_fingerprint(token_data)
            if old_fp != new_fp:
                old_exp = _parse_expiry_ts(existing_token)
                new_exp = _parse_expiry_ts(token_data)
                profile_mtime = os.path.getmtime(profile_token_path) if os.path.exists(profile_token_path) else 0.0
                if new_exp > old_exp or source_mtime > profile_mtime:
                    _atomic_write_json(profile_token_path, token_data, mode=0o600, root=profile_home)
                    updated = True

        reg = self._load_registry()
        accounts = reg["accounts"]
        now = time.time()
        is_new = email not in accounts
        entry = accounts.get(email) or {
            "email": email,
            "slug": slug,
            "auth_method": str(token_data.get("auth_method") or "consumer"),
            "tier": "unknown",
            "enabled": True,
            "priority": 30,
            "cooldown_until": 0.0,
            "last_used_at": 0.0,
            "last_error": "",
            "added_at": now,
            "updated_at": now,
            "usage_cache": None,
            "models_cache": None,
        }
        entry["slug"] = slug
        new_auth_method = str(token_data.get("auth_method") or entry.get("auth_method") or "consumer")
        meta_changed = is_new or (entry.get("auth_method") != new_auth_method)
        entry["auth_method"] = new_auth_method
        entry.setdefault("group_cooldowns", {})
        if updated:
            entry["updated_at"] = now
            if is_auth_error(entry.get("last_error", "")):
                entry["cooldown_until"] = 0.0
                entry["last_error"] = ""
        accounts[email] = entry

        active_changed = False
        if make_active or not reg.get("active_account"):
            if reg.get("active_account") != email:
                reg["active_account"] = email
                active_changed = True

        if updated or meta_changed or active_changed:
            self._save_registry(reg)
        return email, (is_new or updated)

    def unhide_server_email(self, email: str) -> None:
        em = str(email or "").strip().lower()
        if not em:
            return
        reg = self._load_registry()
        ign = [str(x).lower() for x in (reg.get("ignored_server_emails") or [])]
        if em in ign:
            reg["ignored_server_emails"] = [x for x in ign if x != em]
            self._save_registry(reg)

    @property
    def server_token_file(self) -> str:
        if self._server_token_pinned:
            return self._server_token_pinned
        return str(_gnx_paths.antigravity_token_file()) if _gnx_paths else DEFAULT_SERVER_TOKEN_FILE

    @server_token_file.setter
    def server_token_file(self, value: str) -> None:
        self._server_token_pinned = os.path.abspath(value) if value else None

    def sync_server_active_account(self, force: bool = False) -> Tuple[Optional[str], bool]:
        server_file = self.server_token_file
        token_data = self._read_token_file(server_file)
        if not token_data:
            return None, False
        email_peek = str(token_data.get("id_token_email") or "").strip().lower()
        reg_peek = self._load_registry()
        ignored = [str(x).lower() for x in (reg_peek.get("ignored_server_emails") or [])]
        if email_peek and email_peek in ignored:
            if not force:
                return None, False
            reg_peek["ignored_server_emails"] = [x for x in ignored if x != email_peek]
            self._save_registry(reg_peek)

        mtime = os.path.getmtime(server_file)
        fp = _token_fingerprint(token_data)
        email_raw = str(token_data.get("id_token_email") or "").strip().lower()

        reg = self._load_registry()
        prev_server_email = str(reg.get("last_synced_server_email") or "").strip().lower()
        prev_fp = str(reg.get("last_synced_fingerprint") or "").strip()

        server_login_changed = bool(email_raw and email_raw != prev_server_email) or (fp and fp != prev_fp and email_raw != prev_server_email)
        email, changed = self.upsert_token_data(token_data, source_mtime=mtime, make_active=server_login_changed)

        if email:
            reg = self._load_registry()
            if reg.get("last_synced_server_email") != email or reg.get("last_synced_fingerprint") != fp:
                reg["last_synced_server_email"] = email
                reg["last_synced_fingerprint"] = fp
                self._save_registry(reg)

        return email, (changed or server_login_changed)

    def get_rotation_mode(self) -> str:
        reg = self._load_registry()
        mode = str(reg.get("rotation_mode") or "failover").lower()
        return mode if mode in {"failover", "round_robin"} else "failover"

    def set_rotation_mode(self, mode: str) -> str:
        mode = str(mode or "").strip().lower()
        if mode in {"rr", "round-robin", "round_robin"}:
            mode = "round_robin"
        else:
            mode = "failover"
        reg = self._load_registry()
        reg["rotation_mode"] = mode
        self._save_registry(reg)
        return mode

    def get_auto_refresh(self) -> bool:
        reg = self._load_registry()
        return bool(reg.get("auto_refresh_limits", False))

    def set_auto_refresh(self, enabled: Optional[bool] = None) -> bool:
        reg = self._load_registry()
        cur = bool(reg.get("auto_refresh_limits", False))
        new_val = (not cur) if enabled is None else bool(enabled)
        reg["auto_refresh_limits"] = new_val
        self._save_registry(reg)
        return new_val

    def get_active_email(self) -> str:
        reg = self._load_registry()
        return str(reg.get("active_account") or "").strip().lower()

    def list_accounts(self, sync_first: bool = True) -> List[AgyPoolAccount]:
        if sync_first:
            self.sync_server_active_account()
        reg = self._load_registry()
        items: List[AgyPoolAccount] = []
        registry_dirty = False
        for email, info in reg.get("accounts", {}).items():
            reconciled_tier = _reconcile_tier_from_cache(info)
            if reconciled_tier != "unknown":
                expected_prio = tier_priority(reconciled_tier)
                if info.get("tier") != reconciled_tier or info.get("priority") != expected_prio:
                    info["tier"] = reconciled_tier
                    info["priority"] = expected_prio
                    registry_dirty = True
            slug = str(info.get("slug") or slugify_email(email))
            profile_home, token_path = self._ensure_profile_layout(slug)
            if not os.path.isfile(token_path):
                continue
            profile_cli = os.path.join(profile_home, ".gemini", "antigravity-cli")
            profile_cfg = os.path.join(profile_home, ".config")
            mid_file, mid, inst_id = self._ensure_profile_identity(profile_home, profile_cli, profile_cfg)
            items.append(
                AgyPoolAccount(
                    email=email,
                    slug=slug,
                    profile_home=profile_home,
                    token_path=token_path,
                    tier=str(info.get("tier") or "unknown"),
                    tier_manual=str(info.get("tier_manual") or ""),
                    plan_label=str((info.get("plan") or {}).get("label") or ""),
                    enabled=bool(info.get("enabled", True)),
                    priority=int(info.get("priority", 30)),
                    cooldown_until=float(info.get("cooldown_until", 0.0) or 0.0),
                    last_used_at=float(info.get("last_used_at", 0.0) or 0.0),
                    last_error=str(info.get("last_error") or ""),
                    usage_cache=info.get("usage_cache"),
                    models_cache=info.get("models_cache"),
                    group_cooldowns=dict(info.get("group_cooldowns") or {}),
                    machine_id=mid,
                    installation_id=inst_id,
                    machine_id_file=mid_file,
                )
            )
        if registry_dirty:
            self._save_registry(reg)
        items.sort(key=lambda a: (a.priority, a.email))
        return items

    def resolve_account_identifier(self, ref: str, sync_first: bool = True) -> Optional[AgyPoolAccount]:
        accounts = self.list_accounts(sync_first=sync_first)
        ref_s = str(ref or "").strip().lower()
        if not ref_s:
            return None
        if ref_s.isdigit():
            idx = int(ref_s) - 1
            return accounts[idx] if 0 <= idx < len(accounts) else None
        for acc in accounts:
            if acc.email == ref_s or acc.slug == ref_s:
                return acc
        partial = [acc for acc in accounts if ref_s in acc.email]
        return partial[0] if len(partial) == 1 else None

    def set_tier_override(self, ref: str, tier: Optional[str]) -> Optional[AgyPoolAccount]:
        acc = self.resolve_account_identifier(ref)
        if not acc:
            return None
        tier = str(tier or "").strip().lower()
        reg = self._load_registry()
        info = reg["accounts"].get(acc.email)
        if info is None:
            return None
        if tier in TIER_CHOICES:
            info["tier_manual"] = tier
        else:
            info.pop("tier_manual", None)
        info["tier"] = _reconcile_tier_from_cache(info)
        info["priority"] = tier_priority(info["tier"])
        self._save_registry(reg)
        acc.tier = info["tier"]
        acc.priority = info["priority"]
        acc.tier_manual = str(info.get("tier_manual") or "")
        return acc

    def set_active_account(self, ref: str) -> Optional[AgyPoolAccount]:
        acc = self.resolve_account_identifier(ref)
        if not acc:
            return None
        reg = self._load_registry()
        reg["active_account"] = acc.email
        if acc.email in reg["accounts"]:
            reg["accounts"][acc.email]["enabled"] = True
            reg["accounts"][acc.email]["cooldown_until"] = 0.0
            reg["accounts"][acc.email]["group_cooldowns"] = {}
            reg["accounts"][acc.email]["last_error"] = ""
        self._save_registry(reg)
        return acc

    def toggle_account(self, ref: str, enabled: Optional[bool] = None) -> Optional[AgyPoolAccount]:
        acc = self.resolve_account_identifier(ref)
        if not acc:
            return None
        reg = self._load_registry()
        info = reg["accounts"].get(acc.email)
        if not info:
            return None
        new_state = (not bool(info.get("enabled", True))) if enabled is None else bool(enabled)
        info["enabled"] = new_state
        self._save_registry(reg)
        acc.enabled = new_state
        return acc

    def remove_account(self, ref: str) -> Optional[str]:
        acc = self.resolve_account_identifier(ref, sync_first=False)
        if not acc:
            return None
        reg = self._load_registry()
        reg["accounts"].pop(acc.email, None)
        server_email = str(reg.get("last_synced_server_email") or "").strip().lower()
        if server_email and server_email == str(acc.email or "").strip().lower():
            ignored = [str(x).lower() for x in (reg.get("ignored_server_emails") or [])]
            if server_email not in ignored:
                ignored.append(server_email)
            reg["ignored_server_emails"] = ignored
        if reg.get("active_account") == acc.email:
            remaining = list(reg["accounts"].keys())
            reg["active_account"] = remaining[0] if remaining else ""
        self._save_registry(reg)
        if os.path.isdir(acc.profile_home):
            shutil.rmtree(acc.profile_home, ignore_errors=True)
        return acc.email

    def account_cooldown_for_model(self, acc: AgyPoolAccount, model_name: str = "") -> float:
        cd = float(acc.cooldown_until or 0.0)
        group_key = model_quota_group(model_name)
        if group_key and isinstance(acc.group_cooldowns, dict):
            cd = max(cd, float(acc.group_cooldowns.get(group_key, 0.0) or 0.0))
        if group_key and isinstance(acc.usage_cache, dict):
            groups = acc.usage_cache.get("groups") or []
            effective_gk = group_key
            if effective_gk == "argon" and not any(
                usage_group_key(g.get("name", "")) == "argon" for g in groups if isinstance(g, dict)
            ):
                effective_gk = "gemini"
            now = time.time()
            for g in groups:
                if usage_group_key(g.get("name", "")) != effective_gk:
                    continue
                buckets = g.get("buckets") or []
                if not buckets:
                    continue
                min_frac = min(float(b.get("remaining_fraction", 0.0) or 0.0) for b in buckets)
                if min_frac <= 0.001:
                    for b in buckets:
                        r_str = str(b.get("reset_time") or "").strip()
                        if r_str:
                            with contextlib.suppress(Exception):
                                r_ts = datetime.fromisoformat(r_str.replace("Z", "+00:00")).timestamp()
                                if r_ts > now:
                                    cd = max(cd, r_ts)
        return cd

    def account_supports_model(self, acc: AgyPoolAccount, model_name: str = "") -> bool:
        m = str(model_name or "").strip().lower()
        if not m or m in {"auto", "default"}:
            return True
        need_ultra = is_ultra_model(m)
        need_pro = is_pro_model(m)
        if isinstance(acc.models_cache, dict) and acc.models_cache.get("models"):
            age = time.time() - float(acc.models_cache.get("ts") or 0.0)
            if age <= 7 * 86400:
                cached_norm = {str(x).strip().lower() for x in acc.models_cache["models"] if x}
                base_m = re.sub(r"-(?:low|medium|high|xhigh|max|minimal|none)$", "", m)
                cached_bases = {re.sub(r"-(?:low|medium|high|xhigh|max|minimal|none)$", "", c) for c in cached_norm}
                if m in cached_norm or base_m in cached_bases:
                    return True
                if acc.tier in {"ultra", "pro", "standard"}:
                    return False
        if need_ultra and acc.tier in {"pro", "standard"}:
            return False
        if need_pro and acc.tier == "standard":
            return False
        return True

    def describe_unavailable_reason(self, model_name: str = "", exclude_emails: Optional[set] = None) -> str:
        accounts = self.list_accounts(sync_first=False)
        excluded = {e.lower() for e in (exclude_emails or set())}
        if not accounts:
            return "Пул Antigravity пуст: выполните вход через agy или добавьте токен в .gsubs agy."
        active_email = self.get_active_email()
        active = next((a for a in accounts if a.email == active_email), None)
        if active is not None:
            masked_a = mask_email(active.email)
            if not active.enabled:
                return f"Выбранный аккаунт Antigravity {masked_a} выключен - включите его или выберите другой в .gsubs."
            if not self.account_supports_model(active, model_name):
                return (
                    f"Выбранный аккаунт {masked_a} ({active.tier.upper()}) не поддерживает модель "
                    f"'{model_name}'. Смените модель или выберите другой аккаунт в .gsubs."
                )
            cd_ts = self.account_cooldown_for_model(active, model_name)
            if cd_ts > time.time() or active.email in excluded:
                wait_s = max(0, int(cd_ts - time.time()))
                mins, secs = divmod(wait_s, 60)
                hrs, mins = divmod(mins, 60)
                wait_txt = f"{hrs}ч {mins}м" if hrs else (f"{mins}м {secs}с" if mins else f"{secs}с")
                return (
                    f"⏳ Antigravity: у выбранного аккаунта {masked_a} закончился лимит (сброс через {wait_txt}). "
                    "Подписки сами не переключаются - выберите другой аккаунт в .gsubs вручную, если нужно."
                )
        enabled = [a for a in accounts if a.enabled and a.email not in excluded]
        if not enabled:
            if excluded:
                return "Все подходящие аккаунты Antigravity уже исчерпали попытки или на кулдауне."
            return "Все аккаунты Antigravity отключены в .gsubs agy - включите хотя бы один."
        compatible = [a for a in enabled if self.account_supports_model(a, model_name)]
        if not compatible:
            if is_ultra_model(model_name):
                return (
                    f"Модель '{model_name}' требует ULTRA-аккаунт (или не поддерживается активными аккаунтами). "
                    "Переключите модель или выберите ULTRA-аккаунт в .gsubs agy."
                )
            return (
                f"Модель '{model_name}' требует PRO/ULTRA-аккаунт (или не поддерживается активными аккаунтами). "
                "Переключите модель на gemini-3.8-flash-high или добавьте PRO/ULTRA-аккаунт."
            )
        now = time.time()
        soonest = min(compatible, key=lambda a: self.account_cooldown_for_model(a, model_name))
        cd_ts = self.account_cooldown_for_model(soonest, model_name)
        wait_s = max(0, int(cd_ts - now))
        mins, secs = divmod(wait_s, 60)
        hrs, mins = divmod(mins, 60)
        wait_txt = f"{hrs}ч {mins}м" if hrs else (f"{mins}м {secs}с" if mins else f"{secs}с")
        masked = mask_email(soonest.email)
        return (
            f"⏳ Antigravity: все доступные аккаунты для '{model_name or 'agy'}' на паузе по лимиту "
            f"(ближайший сброс через {wait_txt} у {masked}). "
            "Запрос не отправлен, чтобы не триггерить анти-фрод."
        )

    def select_account(
        self,
        model_name: str = "",
        exclude_emails: Optional[set] = None,
        allow_cooling: bool = False,
    ) -> Optional[AgyPoolAccount]:
        accounts = self.list_accounts(sync_first=True)
        if not accounts:
            return None
        excluded = {e.lower() for e in (exclude_emails or set())}
        enabled_accounts = [a for a in accounts if a.enabled and a.email not in excluded]
        if not enabled_accounts:
            return None

        compatible = [a for a in enabled_accounts if self.account_supports_model(a, model_name)]
        if not compatible:
            return None

        now = time.time()
        active_email = self.get_active_email()
        if not active_email or not any(a.email == active_email for a in accounts):
            def _tier_rank(acc: AgyPoolAccount) -> int:
                return {"ultra": 0, "pro": 1, "unknown": 2}.get(acc.tier, 3)
            pick = sorted(enabled_accounts, key=lambda a: (_tier_rank(a), a.priority, a.email))[0]
            reg0 = self._load_registry()
            reg0["active_account"] = pick.email
            self._save_registry(reg0)
            active_email = pick.email
        chosen = next((a for a in compatible if a.email == active_email), None)
        if chosen is None:
            return None
        if self.account_cooldown_for_model(chosen, model_name) > now and not allow_cooling:
            return None

        reg = self._load_registry()
        if chosen.email in reg["accounts"]:
            reg["accounts"][chosen.email]["last_used_at"] = now
            self._save_registry(reg)
        chosen.last_used_at = now
        return chosen

    def mark_success(self, email: str, model_name: str = ""):
        email = str(email or "").strip().lower()
        if not email:
            return
        reg = self._load_registry()
        info = reg["accounts"].get(email)
        if info:
            group_key = model_quota_group(model_name)
            g_cds = info.get("group_cooldowns")
            group_cleared = bool(group_key and isinstance(g_cds, dict) and group_key in g_cds)
            if group_cleared:
                g_cds.pop(group_key, None)
            streaks = info.get("cooldown_streaks")
            streak_key = group_key or "_global"
            streak_cleared = bool(isinstance(streaks, dict) and streak_key in streaks)
            if streak_cleared:
                streaks.pop(streak_key, None)
            changed = bool(info.get("cooldown_until", 0.0) or info.get("last_error") or group_cleared or streak_cleared)
            info["cooldown_until"] = 0.0
            info["last_error"] = ""
            info["last_used_at"] = time.time()
            if changed:
                self._save_registry(reg)

    def mark_rate_limited(self, email: str, error_text: str = "", default_cooldown_sec: int = 900, model_name: str = "") -> float:
        email = str(email or "").strip().lower()
        if not email:
            return 0.0
        reg = self._load_registry()
        info = reg["accounts"].get(email)
        if not info:
            return 0.0
        now = time.time()
        parsed_until = _parse_reset_timestamp(error_text)
        auth_err = is_auth_error(error_text)
        group_key = "" if auth_err else model_quota_group(model_name)
        streak_key = "_auth" if auth_err else (group_key or "_global")
        streaks = info.setdefault("cooldown_streaks", {})
        streak = int(streaks.get(streak_key, 0) or 0) + 1 if isinstance(streaks, dict) else 1
        if isinstance(streaks, dict):
            streaks[streak_key] = min(streak, 6)

        if auth_err:
            until = max(float(info.get("cooldown_until", 0.0) or 0.0), now + 1800)
        elif parsed_until:
            until = parsed_until
        else:
            backoff_sec = min(21600, int(default_cooldown_sec) * (2 ** (min(streak, 5) - 1)))
            until = now + backoff_sec

        if group_key:
            g_cds = info.setdefault("group_cooldowns", {})
            if isinstance(g_cds, dict):
                g_cds[group_key] = max(float(g_cds.get(group_key, 0.0) or 0.0), until)
        else:
            info["cooldown_until"] = max(float(info.get("cooldown_until", 0.0) or 0.0), until)
        info["last_error"] = str(error_text or "rate limited")[:240]
        self._save_registry(reg)
        return until

    def update_from_models_list(self, email: str, models: List[str]):
        email = str(email or "").strip().lower()
        if not email or not models:
            return
        reg = self._load_registry()
        info = reg["accounts"].get(email)
        if not info:
            return
        info["models_cache"] = {"ts": time.time(), "models": list(models)}
        tier = _reconcile_tier_from_cache(info)
        info["tier"] = tier
        info["priority"] = tier_priority(tier)
        self._save_registry(reg)

    def get_cached_models(self, email: str = "", max_age_sec: int = 86400) -> List[str]:
        reg = self._load_registry()
        target = str(email or reg.get("active_account") or "").strip().lower()
        candidates = []
        if target and target in reg["accounts"]:
            candidates.append(reg["accounts"][target])
        candidates.extend(reg["accounts"].values())
        now = time.time()
        for info in candidates:
            mc = info.get("models_cache")
            if isinstance(mc, dict) and mc.get("models"):
                if now - float(mc.get("ts") or 0) <= max_age_sec:
                    return list(mc["models"])
        return []

    async def fetch_models_for_account(
        self,
        email: str = "",
        agy_path: str = DEFAULT_AGY_BIN,
        extra_env: Optional[dict] = None,
        timeout: int = 20,
    ) -> List[str]:
        if email:
            acc = self.resolve_account_identifier(email)
        else:
            active_email = self.get_active_email()
            acc = self.resolve_account_identifier(active_email) if active_email else None
            if not acc or not acc.enabled:
                acc = self.select_account()
        env = os.environ.copy()
        if extra_env:
            env.update(extra_env)
        if acc:
            run_cmd, env = self.prepare_account_subprocess([agy_path, "models"], acc, env)
        else:
            env["HOME"] = os.path.expanduser("~")
            run_cmd = [agy_path, "models"]
        run_cmd, env, cwd = await asyncio.to_thread(self._sandboxed, run_cmd, env, None)

        proc = await asyncio.create_subprocess_exec(
            *run_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=cwd,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        models = parse_agy_models_output(out.decode("utf-8", errors="replace"))
        if models and acc:
            self.update_from_models_list(acc.email, models)
        return models

    def ensure_api_key_profile(self) -> str:
        home = os.path.join(self.pool_dir, API_KEY_PROFILE_DIRNAME)
        cli_dir = os.path.join(home, ".gemini", "antigravity-cli")
        os.makedirs(home, mode=0o700, exist_ok=True)
        for path in (cli_dir, os.path.join(home, ".config"), os.path.join(home, ".cache"), os.path.join(home, ".local", "share")):
            _make_profile_dir(path, home)
        self._ensure_shared_dirs()
        for entry in SHARED_CLI_ENTRIES:
            src = os.path.join(self.server_cli_dir, entry)
            dst = os.path.join(cli_dir, entry)
            if os.path.exists(src) and not os.path.lexists(dst):
                with contextlib.suppress(Exception):
                    _make_profile_link(src, dst, home)
        self._link_server_mcp_config(home)
        return home

    def api_key_subprocess_env(self, api_key: str, base_env: Optional[dict] = None) -> dict:
        env = dict(base_env if base_env is not None else os.environ)
        home = self.ensure_api_key_profile()
        env["HOME"] = home
        env["XDG_CONFIG_HOME"] = os.path.join(home, ".config")
        env["XDG_CACHE_HOME"] = os.path.join(home, ".cache")
        env["XDG_DATA_HOME"] = os.path.join(home, ".local", "share")
        env["GEMINI_API_KEY"] = str(api_key)
        env.pop("GOOGLE_API_KEY", None)
        return env

    async def fetch_models_api_key(
        self,
        api_key: str,
        agy_path: str = DEFAULT_AGY_BIN,
        extra_env: Optional[dict] = None,
        settings_json: str = '{"modelProvider": "gemini"}',
        timeout: int = 20,
    ) -> List[str]:
        env = os.environ.copy()
        if extra_env:
            env.update(extra_env)
        env = self.api_key_subprocess_env(api_key, env)
        run_cmd, env, cwd = await asyncio.to_thread(
            self._sandboxed, [agy_path, "--settings", settings_json, "models"], env, None)
        proc = await asyncio.create_subprocess_exec(
            *run_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=cwd,
        )
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        return parse_agy_models_output(out.decode("utf-8", errors="replace"))

    async def refresh_plan_for_account(
        self,
        acc: "AgyPoolAccount",
        agy_path: str = DEFAULT_AGY_BIN,
        *,
        force: bool = False,
        extra_env: Optional[dict] = None,
    ) -> str:
        reg = self._load_registry()
        info = reg["accounts"].get(acc.email)
        if info is None:
            return ""
        cached = info.get("plan") or {}
        if not force and (cached.get("label") or cached.get("needs_setup")) and time.time() - float(cached.get("ts") or 0) < PLAN_CACHE_TTL_SEC:
            return str(cached.get("label") or "")
        server_email = str(reg.get("last_synced_server_email") or "").strip().lower()
        base_env = os.environ.copy()
        if extra_env is not None:
            for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY", "all_proxy", "AG_LS_PROXY"):
                base_env.pop(key, None)
                if key in extra_env:
                    base_env[key] = extra_env[key]
        if acc.email == server_email:
            probe_dir = os.path.expanduser("~")
            run_cmd, env = [agy_path], base_env
        else:
            probe_dir = os.path.join(acc.profile_home, "plan-probe")
            if _safe_fs:
                os.close(_safe_fs.open_dir(probe_dir, acc.profile_home))
            else:
                os.makedirs(probe_dir, mode=0o700, exist_ok=True)
            run_cmd, env = self.prepare_account_subprocess([agy_path], acc, base_env)
        try:
            run_cmd, env, probe_dir = await asyncio.to_thread(self._sandboxed, run_cmd, env, probe_dir)
            label = await asyncio.to_thread(probe_plan_label_sync, run_cmd, env, probe_dir)
        except Exception as e:
            logger.debug("agy plan probe failed for %s: %s", mask_email(acc.email), e)
            if "first-run setup" in str(e):
                reg2 = self._load_registry()
                if acc.email in reg2["accounts"]:
                    reg2["accounts"][acc.email]["plan"] = {"label": "", "tier": "", "ts": time.time(), "needs_setup": True}
                    self._save_registry(reg2)
            return ""
        if not label:
            return ""
        reg = self._load_registry()
        info = reg["accounts"].get(acc.email)
        if info is None:
            return label
        info["plan"] = {"label": label, "tier": plan_label_to_tier(label), "ts": time.time()}
        info["tier"] = _reconcile_tier_from_cache(info)
        info["priority"] = tier_priority(info["tier"])
        self._save_registry(reg)
        acc.plan_label = label
        acc.tier = info["tier"]
        acc.priority = info["priority"]
        return label

    async def refresh_usage_for_account(
        self,
        ref: str = "",
        agy_path: str = DEFAULT_AGY_BIN,
        extra_env: Optional[dict] = None,
        timeout: int = 25,
    ) -> Tuple[Optional[AgyPoolAccount], dict]:
        if ref:
            acc = self.resolve_account_identifier(ref)
        else:
            active_email = self.get_active_email()
            acc = self.resolve_account_identifier(active_email) if active_email else self.select_account()
        if not acc:
            raise RuntimeError("Аккаунты в пуле не найдены.")

        env = os.environ.copy()
        if extra_env:
            env.update(extra_env)
        run_cmd, env = self.prepare_account_subprocess(
            [agy_path, "-p", "/usage", "--output-format", "json"],
            acc,
            env,
        )
        run_cmd, env, cwd = await asyncio.to_thread(self._sandboxed, run_cmd, env, None)

        proc = await asyncio.create_subprocess_exec(
            *run_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=cwd,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        raw = out.decode("utf-8", errors="replace").strip()
        if proc.returncode != 0 or not raw:
            err_txt = err.decode("utf-8", errors="replace").strip() or raw or f"exit {proc.returncode}"
            if is_rate_limit_error(err_txt) or is_auth_error(err_txt):
                self.mark_rate_limited(acc.email, err_txt)
            raise RuntimeError(err_txt[:300])

        data = json.loads(raw)
        groups = data.get("command", {}).get("data", {}).get("groups", [])
        compact_groups = []
        now_ts = time.time()
        group_cooldowns: Dict[str, float] = {}
        depleted_groups = 0
        parsed_groups = 0
        soonest_all_reset = 0.0

        for g in groups:
            g_name = str(g.get("name") or "Unknown")
            g_desc = str(g.get("description") or "").strip()
            gk = usage_group_key(g_name)
            buckets = []
            group_min_frac = 1.0
            group_reset = 0.0
            for b in g.get("buckets", []):
                frac = float(b.get("remaining_fraction", 0.0) or 0.0)
                reset_str = str(b.get("reset_time") or "")
                group_min_frac = min(group_min_frac, frac)
                if frac <= 0.001 and reset_str:
                    with contextlib.suppress(Exception):
                        ts = datetime.fromisoformat(reset_str.replace("Z", "+00:00")).timestamp()
                        if ts > group_reset:
                            group_reset = ts
                buckets.append({
                    "id": str(b.get("id") or ""),
                    "window": str(b.get("window") or ""),
                    "remaining_fraction": round(frac, 4),
                    "reset_time": reset_str,
                })
            if buckets:
                parsed_groups += 1
                if group_min_frac <= 0.001:
                    depleted_groups += 1
                    cd_target = group_reset if group_reset > now_ts else (now_ts + 900)
                    if gk:
                        group_cooldowns[gk] = cd_target
                    if soonest_all_reset == 0.0 or cd_target < soonest_all_reset:
                        soonest_all_reset = cd_target
            group_entry = {"name": g_name, "buckets": buckets}
            if g_desc:
                group_entry["description"] = g_desc
            compact_groups.append(group_entry)

        usage_cache = {"ts": now_ts, "groups": compact_groups}
        detected_tier = acc.tier

        reg = self._load_registry()
        info = reg["accounts"].get(acc.email)
        if info:
            info["usage_cache"] = usage_cache
            info["group_cooldowns"] = group_cooldowns
            detected_tier = _reconcile_tier_from_cache(info)
            info["tier"] = detected_tier
            info["priority"] = tier_priority(detected_tier)
            all_depleted = parsed_groups > 0 and depleted_groups >= parsed_groups
            if all_depleted and soonest_all_reset > now_ts:
                info["cooldown_until"] = soonest_all_reset
                info["last_error"] = "quota depleted (from /usage)"
            elif info.get("last_error", "").startswith("quota depleted") or not all_depleted:
                if info.get("last_error", "").startswith("quota depleted"):
                    info["last_error"] = ""
                if not is_auth_error(info.get("last_error", "")):
                    info["cooldown_until"] = 0.0
            self._save_registry(reg)
        else:
            u_tier = infer_tier_from_usage_groups(groups)
            if u_tier != "unknown":
                detected_tier = u_tier

        acc.usage_cache = usage_cache
        acc.group_cooldowns = group_cooldowns
        if detected_tier != "unknown":
            acc.tier = detected_tier
            acc.priority = tier_priority(detected_tier)
        with contextlib.suppress(Exception):
            await self.refresh_plan_for_account(acc, agy_path, extra_env=extra_env)
        return acc, usage_cache

    def format_usage_summary(self, usage_cache: Optional[dict]) -> str:
        if not isinstance(usage_cache, dict) or not usage_cache.get("groups"):
            return "<i>кэш лимитов пуст (обновляется по кнопке)</i>"
        parts = []
        for g in usage_cache.get("groups", []):
            g_name = str(g.get("name") or "")
            low = g_name.lower()
            if "argon" in low:
                label = "Argon"
            elif "gemini" in low:
                label = "Gemini"
            elif "claude" in low or "gpt" in low:
                label = "Claude/GPT"
            else:
                label = g_name[:12]
            b_strs = []
            for b in g.get("buckets", []):
                w = str(b.get("window") or "")
                w_short = "5h" if w == "5h" else ("7d" if w == "weekly" else w)
                pct, tail = usage_bucket_view(b)
                b_strs.append(f"{w_short}: <code>{int(round(pct))}%</code>" + (f" {tail}" if tail else ""))
            if b_strs:
                parts.append(f"<b>{label}</b> ({', '.join(b_strs)})")
        ts = float(usage_cache.get("ts") or 0)
        age_str = ""
        if ts > 0:
            mins = int(max(0, time.time() - ts) // 60)
            if mins < 1:
                age_str = "только что"
            elif mins < 60:
                age_str = f"{mins}м назад"
            else:
                age_str = f"{mins // 60}ч назад"
        joined = " · ".join(parts)
        return f"{joined} <i>({age_str})</i>" if age_str else joined


def _cli_main():
    import argparse

    parser = argparse.ArgumentParser(description="Shared Antigravity OAuth Pool manager")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("list", help="List accounts in the shared pool (local cache only)")
    sub.add_parser("sync", help="Sync active server antigravity-oauth-token into pool")

    p_imp = sub.add_parser("import", help="Import an antigravity-oauth-token JSON file")
    p_imp.add_argument("path")
    p_imp.add_argument("--active", action="store_true")

    p_use = sub.add_parser("use", help="Set preferred active account in pool")
    p_use.add_argument("account")

    p_mode = sub.add_parser("mode", help="Set rotation mode (failover | round_robin)")
    p_mode.add_argument("mode", choices=["failover", "round_robin"])

    p_chk = sub.add_parser("check", help="Check /usage for ONE account (default active)")
    p_chk.add_argument("account", nargs="?", default="")

    args = parser.parse_args()
    pool = NexusAgyPool()

    if args.cmd == "sync":
        email, changed = pool.sync_server_active_account()
        print(f"Synced: {mask_email(email or 'none')} (changed={changed})")
    elif args.cmd == "import":
        with open(args.path, "r", encoding="utf-8") as f:
            data = json.load(f)
        email, changed = pool.upsert_token_data(data, source_mtime=os.path.getmtime(args.path), make_active=args.active)
        print(f"Imported: {mask_email(email or 'invalid')} (updated={changed})")
    elif args.cmd == "use":
        acc = pool.set_active_account(args.account)
        print(f"Active pool account: {mask_email(acc.email) if acc else 'not found'}")
    elif args.cmd == "mode":
        m = pool.set_rotation_mode(args.mode)
        print(f"Rotation mode: {m}")
    elif args.cmd == "check":
        acc, cache = asyncio.run(pool.refresh_usage_for_account(args.account))
        print(f"Account: {mask_email(acc.email)} | Tier: {acc.tier}")
        print(json.dumps(cache, ensure_ascii=False, indent=2))
    else:
        accounts = pool.list_accounts(sync_first=True)
        active = pool.get_active_email()
        mode = pool.get_rotation_mode()
        print(f"Pool dir: {pool.pool_dir} | Mode: {mode} | Accounts: {len(accounts)}")
        for i, acc in enumerate(accounts, 1):
            mark = "*" if acc.email == active else " "
            state = "enabled" if acc.enabled else "disabled"
            if acc.cooldown_until > time.time():
                state = f"cooldown({int(acc.cooldown_until - time.time())}s)"
            print(f"{mark} #{i} {mask_email(acc.email)} | tier={acc.tier} | {state}")


if __name__ == "__main__":
    _cli_main()
