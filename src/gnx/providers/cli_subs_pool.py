"""Несколько аккаунтов Claude Code и Codex: пул и переключение."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import copy
import hashlib
import json
import logging
import os
import re
import shutil
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from gnx import timezone_utils as gnx_tz
from gnx.proc_utils import SUBPROCESS_GROUP_KWARGS, communicate_or_kill

logger = logging.getLogger("gnx.providers.cli_subs_pool")

try:
    from gnx import paths as _gnx_paths
except ImportError:
    _gnx_paths = None

CLI_SUB_TIER_PRIORITY: Dict[str, int] = {
    "max_20x": 4,
    "max_5x": 5,
    "max": 6,
    "pro": 10,
    "team": 12,
    "enterprise": 12,
    "edu": 18,
    "plus": 20,
    "unknown": 30,
    "apikey": 40,
    "free": 50,
}

RATE_LIMIT_MARKERS = (
    "429",
    "rate limit",
    "rate_limit",
    "ratelimit",
    "too many requests",
    "quota",
    "usage limit",
    "spending limit",
    "credit balance",
    "insufficient_quota",
    "hit your limit",
    "resets ",
    "try again later",
)

AUTH_ERROR_MARKERS = (
    "not logged in",
    "please log in",
    "unauthorized",
    "unauthenticated",
    "invalid_grant",
    "token expired",
    "authentication",
    "401",
    "403",
    "invalid api key",
    "invalid_api_key",
    "incorrect api key",
    "invalid x-api-key",
)

BILLING_ERROR_MARKERS = (
    "insufficient_quota",
    "exceeded your current quota",
    "quota exceeded. check your plan",
    "check your plan and billing",
    "billing details",
    "credit balance is too low",
    "credit balance",
    "payment required",
)


def is_billing_error(error_text: str) -> bool:
    low = str(error_text or "").lower()
    return any(m in low for m in BILLING_ERROR_MARKERS)

_ANSIESC_RE = re.compile(r"\x1b\[[0-9;]*[a-zA-Z]")


def default_pool_dir() -> str:
    if _gnx_paths is not None:
        return str(_gnx_paths.cli_subs_pool_dir())
    return os.path.expanduser("~/.gemini/cli-subs-pool")


def tier_priority(tier: str) -> int:
    return CLI_SUB_TIER_PRIORITY.get(str(tier or "").strip().lower(), 30)


def mask_label(raw: str) -> str:
    s = str(raw or "").strip()
    if not s:
        return "unknown"
    if "@" in s:
        local, domain = s.split("@", 1)
        if len(local) <= 2:
            mlocal = local[0] + "***"
        elif len(local) <= 5:
            mlocal = local[:2] + "***"
        else:
            mlocal = local[:3] + "***" + local[-1]
        return f"{mlocal}@{domain}"
    if len(s) >= 12:
        return f"{s[:6]}***{s[-4:]}"
    if len(s) > 4:
        return f"{s[:2]}***{s[-2:]}"
    return s


def slugify_id(raw: str) -> str:
    clean = re.sub(r"[^a-zA-Z0-9._-]+", "_", str(raw or "").strip().lower()).strip("._-") or "sub"
    digest = hashlib.sha1(str(raw).encode("utf-8", errors="ignore")).hexdigest()[:6]
    return f"{clean[:36]}_{digest}"


def decode_jwt_payload(token: str) -> dict:
    tok = str(token or "").strip()
    parts = tok.split(".")
    if len(parts) < 2:
        return {}
    seg = parts[1]
    padded = seg + ("=" * (-len(seg) % 4))
    with contextlib.suppress(Exception):
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        parsed = json.loads(raw.decode("utf-8", errors="replace"))
        return parsed if isinstance(parsed, dict) else {}
    return {}


def normalize_claude_tier(sub_type: str = "", rate_limit_tier: str = "") -> str:
    st = str(sub_type or "").strip().lower()
    rlt = str(rate_limit_tier or "").strip().lower()
    if "20x" in rlt:
        return "max_20x"
    if "5x" in rlt:
        return "max_5x"
    if st in {"max", "pro", "team", "enterprise", "free"}:
        return st
    if "max" in rlt:
        return "max"
    if "pro" in rlt:
        return "pro"
    if "team" in rlt:
        return "team"
    return "unknown"


def _parse_iso_ts(val: object) -> Optional[float]:
    raw = str(val or "").strip()
    if not raw:
        return None
    with contextlib.suppress(Exception):
        return datetime.fromisoformat(raw.replace("Z", "+00:00")).timestamp()
    return None


def _fmt_reset_eta(reset_at: object) -> str:
    if isinstance(reset_at, (int, float)) and reset_at > 0:
        ts = float(reset_at)
    else:
        ts = _parse_iso_ts(reset_at) or 0.0
    if ts <= 0:
        return ""
    rem = int(ts - time.time())
    if rem <= 0:
        return "скоро"
    days, rem = divmod(rem, 86400)
    hrs, rem = divmod(rem, 3600)
    mins = max(1, rem // 60)
    if days:
        return f"{days}д {hrs}ч"
    if hrs:
        return f"{hrs}ч {mins}м"
    return f"{mins}м"


def _extract_claude_buckets(util_map: dict, checked_at: float = 0.0, extra: Optional[dict] = None) -> dict:
    buckets = []
    specs = (
        ("five_hour", "5h"),
        ("seven_day", "7d"),
        ("seven_day_opus", "7d Opus"),
        ("seven_day_sonnet", "7d Sonnet"),
    )
    for key, label in specs:
        entry = util_map.get(key)
        if not isinstance(entry, dict) or entry.get("utilization") is None:
            continue
        used = max(0.0, min(100.0, float(entry.get("utilization") or 0.0)))
        rem = round(max(0.0, 100.0 - used), 1)
        resets_at = entry.get("resets_at") or ""
        buckets.append({
            "window": label,
            "used_pct": round(used, 1),
            "remaining_pct": rem,
            "resets_at": resets_at,
        })
    return {
        "checked_at": float(checked_at or time.time()),
        "buckets": buckets,
        "extra_usage": extra if isinstance(extra, dict) else {},
    }


def parse_claude_cached_usage(claude_json: dict) -> dict:
    if not isinstance(claude_json, dict):
        return {}
    cu = claude_json.get("cachedUsageUtilization")
    if not isinstance(cu, dict):
        return {}
    util_map = cu.get("utilization")
    if not isinstance(util_map, dict):
        return {}
    fetched_ms = float(cu.get("fetchedAtMs") or 0.0)
    checked_at = fetched_ms / 1000.0 if fetched_ms > 1e11 else (fetched_ms or time.time())
    return _extract_claude_buckets(util_map, checked_at=checked_at, extra=util_map.get("extra_usage"))


def parse_claude_api_usage(usage_json: dict) -> dict:
    if not isinstance(usage_json, dict):
        return {}
    return _extract_claude_buckets(usage_json, checked_at=time.time(), extra=usage_json.get("extra_usage"))


_CLAUDE_WINDOW_LABELS = {
    "five_hour": "5h",
    "seven_day": "7d",
    "seven_day_opus": "7d Opus",
    "seven_day_sonnet": "7d Sonnet",
}


def parse_claude_rate_limit_event(info: dict) -> dict:
    if not isinstance(info, dict):
        return {}
    windows = info.get("unifiedWindows")
    if not isinstance(windows, dict) or not windows:
        rl_type = str(info.get("rateLimitType") or "").strip()
        if rl_type and info.get("utilization") is not None:
            windows = {rl_type: {"utilization": info.get("utilization"), "resetsAt": info.get("resetsAt"), "status": info.get("status")}}
        else:
            return {}
    buckets = []
    order = list(_CLAUDE_WINDOW_LABELS) + sorted(k for k in windows if k not in _CLAUDE_WINDOW_LABELS)
    for key in order:
        win = windows.get(key)
        if not isinstance(win, dict) or win.get("utilization") is None:
            continue
        with contextlib.suppress(Exception):
            frac = float(win.get("utilization") or 0.0)
            used = max(0.0, min(100.0, frac * 100.0 if frac <= 1.0 else frac))
            buckets.append({
                "window": _CLAUDE_WINDOW_LABELS.get(key, key.replace("_", " ")),
                "used_pct": round(used, 1),
                "remaining_pct": round(max(0.0, 100.0 - used), 1),
                "resets_at": float(win.get("resetsAt") or 0.0) or "",
                "status": str(win.get("status") or ""),
            })
    if not buckets:
        return {}
    return {
        "checked_at": time.time(),
        "buckets": buckets,
        "source": "stream",
        "status": str(info.get("status") or ""),
        "overage_status": str(info.get("overageStatus") or ""),
    }


def claude_limit_reset_ts(info: dict) -> float:
    if not isinstance(info, dict):
        return 0.0
    resets = []
    if str(info.get("status") or "").lower() == "rejected" and info.get("resetsAt"):
        with contextlib.suppress(Exception):
            resets.append(float(info["resetsAt"]))
    windows = info.get("unifiedWindows") if isinstance(info.get("unifiedWindows"), dict) else {}
    for win in windows.values():
        if isinstance(win, dict) and str(win.get("status") or "").lower() == "rejected" and win.get("resetsAt"):
            with contextlib.suppress(Exception):
                resets.append(float(win["resetsAt"]))
    return max(resets) if resets else 0.0


def parse_limit_reset_from_text(error_text: str) -> float:
    m = re.search(r"limit reached\|(\d{9,11})", str(error_text or ""))
    if m:
        with contextlib.suppress(Exception):
            return float(m.group(1))
    return 0.0


def _bucket_reset_ts(bucket: dict) -> float:
    val = bucket.get("resets_at")
    if isinstance(val, (int, float)):
        return float(val)
    return _parse_iso_ts(val) or 0.0


def _fmt_age(ts: float) -> str:
    if not ts or ts <= 0:
        return ""
    mins = int(max(0.0, time.time() - float(ts)) // 60)
    if mins < 1:
        return "только что"
    if mins < 60:
        return f"{mins}м назад"
    if mins < 60 * 48:
        return f"{mins // 60}ч назад"
    return f"{mins // 1440}д назад"


def parse_codex_wham_usage(wham_json: dict) -> dict:
    if not isinstance(wham_json, dict):
        return {}
    rl = wham_json.get("rate_limit") if isinstance(wham_json.get("rate_limit"), dict) else wham_json
    buckets = []
    for key, label in (("primary_window", "5h"), ("secondary_window", "7d")):
        win = rl.get(key) if isinstance(rl, dict) else None
        if not isinstance(win, dict) or win.get("used_percent") is None:
            continue
        used = max(0.0, min(100.0, float(win.get("used_percent") or 0.0)))
        rem = round(max(0.0, 100.0 - used), 1)
        reset_at = win.get("reset_at")
        if not reset_at and win.get("reset_after_seconds"):
            reset_at = time.time() + float(win.get("reset_after_seconds") or 0.0)
        buckets.append({
            "window": label,
            "used_pct": round(used, 1),
            "remaining_pct": rem,
            "resets_at": reset_at or "",
        })
    plan = str(wham_json.get("plan_type") or "").strip().lower()
    return {
        "checked_at": time.time(),
        "plan_type": plan,
        "buckets": buckets,
    }


def _read_json_file(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return data if isinstance(data, dict) else {}


def _keep_damaged(path: str, raw: bytes) -> None:
    kept = f"{path}.broken-{hashlib.sha1(raw).hexdigest()[:8]}"
    if not os.path.exists(kept):
        fd = os.open(kept, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
    logger.error("The account list %s is damaged; its content is kept in %s", path, kept)


def _restrict(path: str, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError as e:
        logger.warning("Could not restrict access to %s: %s", path, e)


def _atomic_write_json(path: str, data: Any, mode: int = 0o600) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp.{os.getpid()}"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    _restrict(tmp_path, mode)
    os.replace(tmp_path, path)
    _restrict(path, mode)


def is_rate_limit_error(error_text: str) -> bool:
    low = str(error_text or "").lower()
    return any(m in low for m in RATE_LIMIT_MARKERS)


def is_auth_error(error_text: str) -> bool:
    low = str(error_text or "").lower()
    return any(m in low for m in AUTH_ERROR_MARKERS)


@dataclass
class CliSubAccount:
    id: str
    provider: str
    label: str
    raw_email: str
    auth_kind: str
    tier: str
    enabled: bool
    priority: int
    profile_dir: str
    cooldown_until: float = 0.0
    last_error: str = ""
    last_used_at: float = 0.0
    usage_cache: Optional[dict] = None
    logged_in: bool = True
    server_linked: bool = False
    key_status: str = ""

    @classmethod
    def from_dict(cls, provider: str, acc_id: str, data: dict) -> "CliSubAccount":
        tier = str(data.get("tier") or "unknown").lower()
        return cls(
            id=acc_id,
            provider=provider,
            label=str(data.get("label") or mask_label(data.get("raw_email") or acc_id)),
            raw_email=str(data.get("raw_email") or ""),
            auth_kind=str(data.get("auth_kind") or "oauth"),
            tier=tier,
            enabled=bool(data.get("enabled", True)),
            priority=int(data.get("priority", tier_priority(tier))),
            profile_dir=str(data.get("profile_dir") or ""),
            cooldown_until=float(data.get("cooldown_until") or 0.0),
            last_error=str(data.get("last_error") or ""),
            last_used_at=float(data.get("last_used_at") or 0.0),
            usage_cache=data.get("usage_cache") if isinstance(data.get("usage_cache"), dict) else {},
            logged_in=bool(data.get("logged_in", True)),
            server_linked=bool(data.get("server_linked", False)),
            key_status=str(data.get("key_status") or ""),
        )


class NexusCliSubsPool:

    PROVIDERS = ("claude", "codex")

    def __init__(self, pool_dir: Optional[str] = None, home_dir: Optional[str] = None):
        self.pool_dir = os.path.abspath(pool_dir or default_pool_dir())
        self.home_dir = os.path.abspath(home_dir or os.path.expanduser("~"))
        self.registry_path = os.path.join(self.pool_dir, "pool.json")
        self._server_hints: Dict[str, str] = {}
        self._renew_tried: Dict[str, float] = {}
        os.makedirs(self.pool_dir, exist_ok=True)
        for p in self.PROVIDERS:
            os.makedirs(os.path.join(self.pool_dir, p), exist_ok=True)

    @staticmethod
    def _empty_provider_bucket() -> dict:
        return {
            "rotation_mode": "failover",
            "rr_index": 0,
            "active_id": "",
            "accounts": {},
            "ignored_server_ids": [],
        }

    def _load_registry(self) -> dict:
        base = {
            "version": 1,
            "claude": self._empty_provider_bucket(),
            "codex": self._empty_provider_bucket(),
        }
        if not os.path.exists(self.registry_path):
            return base
        with open(self.registry_path, "rb") as f:
            raw = f.read()
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError:
            data = None
        if not isinstance(data, dict):
            _keep_damaged(self.registry_path, raw)
            return base
        for p in self.PROVIDERS:
            pb = data.get(p)
            if not isinstance(pb, dict):
                continue
            bucket = self._empty_provider_bucket()
            bucket["rotation_mode"] = "round_robin" if pb.get("rotation_mode") == "round_robin" else "failover"
            with contextlib.suppress(TypeError, ValueError):
                bucket["rr_index"] = int(pb.get("rr_index") or 0)
            bucket["active_id"] = str(pb.get("active_id") or "")
            if pb.get("token_renewal_off"):
                bucket["token_renewal_off"] = True
            if isinstance(pb.get("accounts"), dict):
                bucket["accounts"] = pb["accounts"]
            if isinstance(pb.get("ignored_server_ids"), list):
                bucket["ignored_server_ids"] = [str(x) for x in pb["ignored_server_ids"]]
            base[p] = bucket
        return base

    def _save_registry(self, reg: dict) -> None:
        _atomic_write_json(self.registry_path, reg, mode=0o600)

    def get_server_hint(self, provider: str) -> str:
        return self._server_hints.get(self.normalize_provider(provider), "")

    @staticmethod
    def normalize_provider(provider: str) -> str:
        p = str(provider or "").strip().lower()
        if p in {"claude", "claude_code", "anthropic", "claudecli"}:
            return "claude"
        if p in {"codex", "openai", "chatgpt"}:
            return "codex"
        return p

    def _profile_dir(self, provider: str, acc_id: str) -> str:
        return os.path.join(self.pool_dir, provider, slugify_id(acc_id))

    @staticmethod
    def _link_shared_entry(src: str, dst: str) -> None:
        if not os.path.exists(src):
            return
        if os.path.islink(dst):
            if os.readlink(dst) == src:
                return
            os.unlink(dst)
        elif os.path.exists(dst):
            return
        with contextlib.suppress(Exception):
            os.symlink(src, dst)

    @staticmethod
    def _claude_creds_expiry(creds: dict) -> float:
        oauth = creds.get("claudeAiOauth") if isinstance(creds, dict) else None
        if not isinstance(oauth, dict):
            return 0.0
        with contextlib.suppress(Exception):
            return float(oauth.get("expiresAt") or 0.0)
        return 0.0

    def _write_claude_profile(self, profile_dir: str, creds_data: dict, claude_json: Optional[dict] = None) -> None:
        claude_dir = os.path.join(profile_dir, ".claude")
        os.makedirs(claude_dir, exist_ok=True)
        creds_path = os.path.join(claude_dir, ".credentials.json")
        keep_existing = False
        if os.path.isfile(creds_path) and creds_data:
            with contextlib.suppress(Exception):
                existing = _read_json_file(creds_path)
                keep_existing = self._claude_creds_expiry(existing) > self._claude_creds_expiry(creds_data) > 0
        if not keep_existing:
            _atomic_write_json(creds_path, creds_data, mode=0o600)
        if isinstance(claude_json, dict):
            _atomic_write_json(os.path.join(profile_dir, ".claude.json"), claude_json, mode=0o600)
        server_claude_dir = os.path.join(self.home_dir, ".claude")
        if os.path.isdir(server_claude_dir):
            src_settings = os.path.join(server_claude_dir, "settings.json")
            dst_settings = os.path.join(claude_dir, "settings.json")
            if os.path.isfile(src_settings) and not os.path.exists(dst_settings):
                with contextlib.suppress(Exception):
                    shutil.copy2(src_settings, dst_settings)
            for shared in ("plugins", "projects"):
                self._link_shared_entry(os.path.join(server_claude_dir, shared), os.path.join(claude_dir, shared))

    def _write_codex_profile(self, profile_dir: str, auth_data: dict) -> None:
        os.makedirs(profile_dir, exist_ok=True)
        auth_path = os.path.join(profile_dir, "auth.json")
        keep_existing = False
        if os.path.isfile(auth_path):
            with contextlib.suppress(Exception):
                cur = _read_json_file(auth_path)
                cur_ts = _parse_iso_ts(cur.get("last_refresh")) or 0.0
                new_ts = _parse_iso_ts(auth_data.get("last_refresh")) or 0.0
                keep_existing = bool(cur.get("tokens")) and cur_ts > new_ts > 0
        if not keep_existing:
            _atomic_write_json(auth_path, auth_data, mode=0o600)
        server_codex_cfg = os.path.join(self.home_dir, ".codex", "config.toml")
        dst_cfg = os.path.join(profile_dir, "config.toml")
        if os.path.isfile(server_codex_cfg) and not os.path.exists(dst_cfg):
            with contextlib.suppress(Exception):
                shutil.copy2(server_codex_cfg, dst_cfg)

    def sync_server_claude(self, force: bool = False) -> Tuple[Optional[str], bool]:
        creds_path = os.path.join(self.home_dir, ".claude", ".credentials.json")
        claude_json_path = os.path.join(self.home_dir, ".claude.json")
        creds: dict = {}
        claude_json: dict = {}
        try:
            if os.path.isfile(creds_path):
                creds = _read_json_file(creds_path)
            if os.path.isfile(claude_json_path):
                claude_json = _read_json_file(claude_json_path)
        except (OSError, ValueError):
            return None, False

        oauth = creds.get("claudeAiOauth") if isinstance(creds.get("claudeAiOauth"), dict) else {}
        access_tok = str(oauth.get("accessToken") or "").strip()
        refresh_tok = str(oauth.get("refreshToken") or "").strip()
        api_key = str(claude_json.get("anthropicApiKey") or creds.get("anthropicApiKey") or "").strip()
        sub_type = str(oauth.get("subscriptionType") or "").strip()
        rate_tier = str(oauth.get("rateLimitTier") or "").strip()
        tier = normalize_claude_tier(sub_type, rate_tier)
        if not (access_tok or refresh_tok or api_key):
            if os.path.isfile(creds_path) or os.path.isfile(claude_json_path):
                tier_hint = f" ({tier})" if tier != "unknown" else ""
                self._server_hints["claude"] = (
                    f"В ~/.claude найден профиль{tier_hint}, но токен пуст/вышел из сессии - "
                    "авторизуйтесь в claude на сервере или импортируйте токен через .gsubs claude add."
                )
            else:
                self._server_hints["claude"] = ""
            self._clear_server_link("claude")
            return None, False

        self._server_hints["claude"] = ""
        oa = claude_json.get("oauthAccount") if isinstance(claude_json.get("oauthAccount"), dict) else {}
        raw_email = str(oa.get("emailAddress") or "").strip().lower()
        auth_kind = "oauth" if (access_tok or refresh_tok) else "apikey"
        if not tier or tier == "unknown":
            tier = "apikey" if auth_kind == "apikey" else "unknown"
        owner = raw_email and self._claude_token_owner(
            raw_email, str(oa.get("accountUuid") or ""), {t for t in (access_tok, refresh_tok) if t}
        )
        if owner:
            self._server_hints["claude"] = (
                f"Файлы входа claude на сервере, похоже, от разных аккаунтов: этот токен уже записан у {owner}. "
                "Ничего не изменено - войдите в claude на сервере заново. "
                "Если вы только сменили почту аккаунта, удалите старую запись в .gsubs."
            )
            self._clear_server_link("claude")
            return None, False
        if raw_email:
            acc_id = raw_email
        elif auth_kind == "apikey":
            acc_id = f"key_{hashlib.sha1(api_key.encode()).hexdigest()[:10]}"
        else:
            fp_src = refresh_tok or access_tok
            acc_id = f"claude_{hashlib.sha1(fp_src.encode()).hexdigest()[:10]}"
        label = mask_label(raw_email or api_key or acc_id)
        if self._is_hidden_server_id("claude", acc_id, force):
            self._clear_server_link("claude")
            return None, False
        usage_cache = parse_claude_cached_usage(claude_json)
        return self._upsert_claude_entry(
            acc_id=acc_id,
            raw_email=raw_email,
            label=label,
            auth_kind=auth_kind,
            tier=tier,
            creds_data=creds or {"claudeAiOauth": oauth},
            claude_json=claude_json or None,
            usage_cache=usage_cache,
            make_active=False,
            server_linked=True,
        )

    def _claude_token_owner(self, raw_email: str, account_uuid: str, tokens: set) -> str:
        for info in self._load_registry()["claude"]["accounts"].values():
            other = str(info.get("raw_email") or "")
            if not other or other == raw_email:
                continue
            profile = str(info.get("profile_dir") or "")
            try:
                saved = _read_json_file(os.path.join(profile, ".claude", ".credentials.json"))["claudeAiOauth"]
                if not tokens & {saved.get("accessToken"), saved.get("refreshToken")}:
                    continue
            except (OSError, ValueError, KeyError, TypeError, AttributeError):
                continue
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                if account_uuid and _read_json_file(os.path.join(profile, ".claude.json"))["oauthAccount"]["accountUuid"] == account_uuid:
                    continue
            return str(info.get("label") or mask_label(other))
        return ""

    def _is_hidden_server_id(self, provider: str, acc_id: str, force: bool) -> bool:
        reg = self._load_registry()
        ignored = (reg.get(provider) or {}).get("ignored_server_ids") or []
        if acc_id not in ignored:
            return False
        if not force:
            return True
        reg[provider]["ignored_server_ids"] = [x for x in ignored if x != acc_id]
        self._save_registry(reg)
        return False

    def unhide_server_id(self, provider: str, acc_id: str) -> None:
        prov = self.normalize_provider(provider)
        reg = self._load_registry()
        ignored = reg[prov].get("ignored_server_ids") or []
        if acc_id in ignored:
            reg[prov]["ignored_server_ids"] = [x for x in ignored if x != acc_id]
            self._save_registry(reg)

    def _clear_server_link(self, provider: str) -> None:
        reg = self._load_registry()
        changed = False
        for info in (reg.get(provider) or {}).get("accounts", {}).values():
            if isinstance(info, dict) and info.get("server_linked"):
                info["server_linked"] = False
                changed = True
        if changed:
            self._save_registry(reg)

    def _upsert_claude_entry(
        self,
        *,
        acc_id: str,
        raw_email: str,
        label: str,
        auth_kind: str,
        tier: str,
        creds_data: dict,
        claude_json: Optional[dict],
        usage_cache: Optional[dict],
        make_active: bool = False,
        server_linked: Optional[bool] = None,
    ) -> Tuple[str, bool]:
        reg = self._load_registry()
        bucket = reg["claude"]
        existing = bucket["accounts"].get(acc_id)
        profile_dir = (existing or {}).get("profile_dir") or self._profile_dir("claude", acc_id)
        self._write_claude_profile(profile_dir, creds_data, claude_json=claude_json)

        fp = hashlib.sha1(json.dumps(creds_data, sort_keys=True).encode("utf-8", errors="ignore")).hexdigest()[:16]
        changed = existing is None or existing.get("fingerprint") != fp
        if changed and existing:
            existing = {**existing, "cooldown_until": 0.0, "last_error": ""}
        merged_usage = (existing or {}).get("usage_cache") or {}
        if usage_cache and usage_cache.get("buckets"):
            if float(usage_cache.get("checked_at") or 0.0) >= float(merged_usage.get("checked_at") or 0.0):
                merged_usage = usage_cache

        entry = dict(existing or {})
        entry.update({
            "label": label or entry.get("label") or mask_label(raw_email or acc_id),
            "raw_email": raw_email or entry.get("raw_email", ""),
            "auth_kind": auth_kind,
            "tier": tier if tier != "unknown" else entry.get("tier", "unknown"),
            "priority": tier_priority(tier if tier != "unknown" else entry.get("tier", "unknown")),
            "profile_dir": profile_dir,
            "enabled": entry.get("enabled", True),
            "cooldown_until": float(entry.get("cooldown_until") or 0.0),
            "last_error": entry.get("last_error", ""),
            "last_used_at": float(entry.get("last_used_at") or 0.0),
            "usage_cache": merged_usage,
            "logged_in": True if changed else bool(entry.get("logged_in", True)),
            "fingerprint": fp,
            "updated_at": time.time(),
        })
        if server_linked is not None:
            entry["server_linked"] = bool(server_linked)
            if server_linked:
                for other_id, other in bucket["accounts"].items():
                    if other_id != acc_id and isinstance(other, dict) and other.get("server_linked"):
                        other["server_linked"] = False
        bucket["accounts"][acc_id] = entry
        if make_active or not bucket.get("active_id") or bucket["active_id"] not in bucket["accounts"]:
            bucket["active_id"] = acc_id
        self._save_registry(reg)
        return acc_id, changed

    @staticmethod
    def _parse_codex_auth_dict(auth_data: dict) -> Optional[dict]:
        if not isinstance(auth_data, dict):
            return None
        auth_mode = str(auth_data.get("auth_mode") or "").strip().lower()
        tokens = auth_data.get("tokens") if isinstance(auth_data.get("tokens"), dict) else {}
        api_key = str(auth_data.get("OPENAI_API_KEY") or "").strip()

        if tokens and (tokens.get("access_token") or tokens.get("id_token") or tokens.get("refresh_token")):
            id_claims = decode_jwt_payload(tokens.get("id_token", ""))
            acc_claims = decode_jwt_payload(tokens.get("access_token", ""))
            auth_claim = id_claims.get("https://api.openai.com/auth") or acc_claims.get("https://api.openai.com/auth") or {}
            prof_claim = acc_claims.get("https://api.openai.com/profile") or {}
            raw_email = str(id_claims.get("email") or prof_claim.get("email") or "").strip().lower()
            plan = str(auth_claim.get("chatgpt_plan_type") or "plus").strip().lower()
            acc_id = raw_email or f"codex_{hashlib.sha1(str(tokens.get('refresh_token') or tokens.get('access_token')).encode()).hexdigest()[:10]}"
            return {
                "acc_id": acc_id,
                "raw_email": raw_email,
                "label": mask_label(raw_email or acc_id),
                "auth_kind": "oauth",
                "tier": plan if plan in CLI_SUB_TIER_PRIORITY else "unknown",
            }
        if api_key or auth_mode == "apikey":
            if not api_key:
                return None
            acc_id = f"key_{hashlib.sha1(api_key.encode()).hexdigest()[:10]}"
            return {
                "acc_id": acc_id,
                "raw_email": "",
                "label": mask_label(api_key),
                "auth_kind": "apikey",
                "tier": "apikey",
            }
        return None

    def sync_server_codex(self, force: bool = False) -> Tuple[Optional[str], bool]:
        codex_home = os.environ.get("CODEX_HOME") or os.path.join(self.home_dir, ".codex")
        auth_path = os.path.join(codex_home, "auth.json")
        if not os.path.isfile(auth_path):
            self._server_hints["codex"] = ""
            self._clear_server_link("codex")
            return None, False
        auth_data: dict = {}
        with contextlib.suppress(Exception):
            auth_data = _read_json_file(auth_path)
        parsed = self._parse_codex_auth_dict(auth_data)
        if not parsed:
            self._server_hints["codex"] = "Файл ~/.codex/auth.json пуст - войдите через .gsubs codex login или .gsubs codex add."
            return None, False
        self._server_hints["codex"] = ""
        if self._is_hidden_server_id("codex", parsed["acc_id"], force):
            self._clear_server_link("codex")
            return None, False
        return self._upsert_codex_entry(parsed=parsed, auth_data=auth_data, make_active=False, server_linked=True)

    def _upsert_codex_entry(
        self,
        *,
        parsed: dict,
        auth_data: dict,
        make_active: bool = False,
        server_linked: Optional[bool] = None,
    ) -> Tuple[str, bool]:
        reg = self._load_registry()
        bucket = reg["codex"]
        acc_id = parsed["acc_id"]
        existing = bucket["accounts"].get(acc_id)
        profile_dir = (existing or {}).get("profile_dir") or self._profile_dir("codex", acc_id)
        self._write_codex_profile(profile_dir, auth_data)

        fp = hashlib.sha1(json.dumps(auth_data, sort_keys=True).encode("utf-8", errors="ignore")).hexdigest()[:16]
        changed = existing is None or existing.get("fingerprint") != fp
        entry = dict(existing or {})
        tier = parsed.get("tier") or entry.get("tier") or "unknown"
        entry.update({
            "label": parsed.get("label") or entry.get("label") or acc_id,
            "raw_email": parsed.get("raw_email") or entry.get("raw_email", ""),
            "auth_kind": parsed.get("auth_kind", "oauth"),
            "tier": tier,
            "priority": tier_priority(tier),
            "profile_dir": profile_dir,
            "enabled": entry.get("enabled", True),
            "cooldown_until": 0.0 if changed else float(entry.get("cooldown_until") or 0.0),
            "last_error": "" if changed else entry.get("last_error", ""),
            "last_used_at": float(entry.get("last_used_at") or 0.0),
            "usage_cache": entry.get("usage_cache") or {},
            "logged_in": True if changed else bool(entry.get("logged_in", True)),
            "fingerprint": fp,
            "updated_at": time.time(),
        })
        if server_linked is not None:
            entry["server_linked"] = bool(server_linked)
            if server_linked:
                for other_id, other in bucket["accounts"].items():
                    if other_id != acc_id and isinstance(other, dict) and other.get("server_linked"):
                        other["server_linked"] = False
        bucket["accounts"][acc_id] = entry
        if make_active or not bucket.get("active_id") or bucket["active_id"] not in bucket["accounts"]:
            bucket["active_id"] = acc_id
        self._save_registry(reg)
        return acc_id, changed

    def sync_server_accounts(self) -> Dict[str, Optional[str]]:
        c_id, _ = self.sync_server_claude()
        x_id, _ = self.sync_server_codex()
        return {"claude": c_id, "codex": x_id}

    def upsert_credentials_payload(
        self,
        raw_text: str,
        provider_hint: Optional[str] = None,
        *,
        make_active: bool = False,
    ) -> Tuple[str, CliSubAccount]:
        raw = str(raw_text or "").strip()
        if not raw:
            raise ValueError("Пустые данные авторизации.")
        hint = self.normalize_provider(provider_hint) if provider_hint else ""

        parsed_json = None
        if raw.startswith("{"):
            try:
                parsed_json = json.loads(raw)
            except Exception as exc:
                raise ValueError(f"Некорректный JSON: {exc}") from exc

        if isinstance(parsed_json, dict):
            is_claude = (
                "claudeAiOauth" in parsed_json
                or "accessToken" in parsed_json
                or "anthropicApiKey" in parsed_json
                or hint == "claude"
            ) and "tokens" not in parsed_json and "OPENAI_API_KEY" not in parsed_json
            if is_claude:
                oauth = parsed_json.get("claudeAiOauth") if isinstance(parsed_json.get("claudeAiOauth"), dict) else (
                    parsed_json if ("accessToken" in parsed_json or "refreshToken" in parsed_json) else {}
                )
                creds_data = parsed_json if "claudeAiOauth" in parsed_json else {"claudeAiOauth": oauth}
                api_key = str(parsed_json.get("anthropicApiKey") or "").strip()
                access_tok = str(oauth.get("accessToken") or "").strip()
                refresh_tok = str(oauth.get("refreshToken") or "").strip()
                if not (access_tok or refresh_tok or api_key):
                    raise ValueError("В JSON Claude не найден accessToken, refreshToken или anthropicApiKey.")
                tier = normalize_claude_tier(oauth.get("subscriptionType", ""), oauth.get("rateLimitTier", ""))
                email = str(parsed_json.get("email") or parsed_json.get("emailAddress") or "").strip().lower()
                if tier == "unknown" and api_key and not (access_tok or refresh_tok):
                    tier = "apikey"
                auth_kind = "oauth" if (access_tok or refresh_tok) else "apikey"
                acc_id = email or (
                    f"key_{hashlib.sha1(api_key.encode()).hexdigest()[:10]}"
                    if auth_kind == "apikey"
                    else f"claude_{hashlib.sha1((refresh_tok or access_tok).encode()).hexdigest()[:10]}"
                )
                claude_json = {"anthropicApiKey": api_key} if api_key else None
                self.unhide_server_id("claude", acc_id)
                self._upsert_claude_entry(
                    acc_id=acc_id,
                    raw_email=email,
                    label=mask_label(email or api_key or acc_id),
                    auth_kind=auth_kind,
                    tier=tier,
                    creds_data=creds_data,
                    claude_json=claude_json,
                    usage_cache=None,
                    make_active=make_active,
                )
                acc = self.resolve_account_identifier("claude", acc_id)
                return "claude", acc

            codex_parsed = self._parse_codex_auth_dict(parsed_json)
            if not codex_parsed:
                raise ValueError("В JSON Codex ожидаются tokens (OAuth) или OPENAI_API_KEY.")
            self.unhide_server_id("codex", codex_parsed["acc_id"])
            self._upsert_codex_entry(parsed=codex_parsed, auth_data=parsed_json, make_active=make_active)
            acc = self.resolve_account_identifier("codex", codex_parsed["acc_id"])
            return "codex", acc

        if raw.startswith("sk-ant-") or hint == "claude":
            acc_id = f"key_{hashlib.sha1(raw.encode()).hexdigest()[:10]}"
            self._upsert_claude_entry(
                acc_id=acc_id,
                raw_email="",
                label=mask_label(raw),
                auth_kind="apikey",
                tier="apikey",
                creds_data={},
                claude_json={"anthropicApiKey": raw},
                usage_cache=None,
                make_active=make_active,
            )
            return "claude", self.resolve_account_identifier("claude", acc_id)

        if raw.startswith("sk-") or hint == "codex":
            auth_data = {"auth_mode": "apikey", "OPENAI_API_KEY": raw}
            parsed_c = self._parse_codex_auth_dict(auth_data)
            self._upsert_codex_entry(parsed=parsed_c, auth_data=auth_data, make_active=make_active)
            return "codex", self.resolve_account_identifier("codex", parsed_c["acc_id"])

        raise ValueError("Не удалось распознать формат токена/ключа Claude или Codex.")

    _KEY_PATTERNS = {
        "claude": re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"),
        "codex": re.compile(r"sk-(?!ant-)[A-Za-z0-9_\-]{20,}"),
    }

    def extract_api_keys(self, provider: str, text: str) -> List[str]:
        prov = self.normalize_provider(provider)
        pat = self._KEY_PATTERNS.get(prov)
        if not pat:
            return []
        return list(dict.fromkeys(pat.findall(str(text or ""))))

    def import_api_keys(self, provider: str, text_or_keys: Any) -> Tuple[int, int]:
        prov = self.normalize_provider(provider)
        if isinstance(text_or_keys, (list, tuple, set)):
            text_or_keys = "\n".join(str(x) for x in text_or_keys)
        keys = self.extract_api_keys(prov, text_or_keys)
        if not keys:
            return 0, 0
        reg = self._load_registry()
        bucket = reg[prov]
        added = dup = 0
        now = time.time()
        for key in keys:
            acc_id = f"key_{hashlib.sha1(key.encode()).hexdigest()[:10]}"
            if acc_id in bucket["accounts"]:
                dup += 1
                continue
            profile_dir = self._profile_dir(prov, acc_id)
            if prov == "codex":
                auth_data = {"auth_mode": "apikey", "OPENAI_API_KEY": key}
                self._write_codex_profile(profile_dir, auth_data)
            else:
                auth_data = {"anthropicApiKey": key}
                os.makedirs(os.path.join(profile_dir, ".claude"), exist_ok=True)
                _atomic_write_json(os.path.join(profile_dir, ".claude.json"), auth_data, mode=0o600)
            bucket["accounts"][acc_id] = {
                "label": mask_label(key),
                "raw_email": "",
                "auth_kind": "apikey",
                "tier": "apikey",
                "priority": tier_priority("apikey"),
                "profile_dir": profile_dir,
                "enabled": True,
                "cooldown_until": 0.0,
                "last_error": "",
                "last_used_at": 0.0,
                "usage_cache": {},
                "logged_in": True,
                "key_status": "unknown",
                "fingerprint": hashlib.sha1(json.dumps(auth_data, sort_keys=True).encode()).hexdigest()[:16],
                "updated_at": now,
            }
            added += 1
        if added:
            if not bucket.get("active_id") or bucket["active_id"] not in bucket["accounts"]:
                bucket["active_id"] = next(iter(bucket["accounts"]))
            self._save_registry(reg)
        return added, dup

    def key_stats(self, provider: str) -> Dict[str, int]:
        prov = self.normalize_provider(provider)
        reg = self._load_registry()
        stats = {"total": 0, "ok": 0, "invalid": 0, "no_balance": 0, "unknown": 0}
        for info in (reg.get(prov) or {}).get("accounts", {}).values():
            if not isinstance(info, dict) or info.get("auth_kind") != "apikey":
                continue
            stats["total"] += 1
            st = str(info.get("key_status") or "unknown")
            if not info.get("logged_in", True):
                st = "invalid"
            stats[st if st in stats else "unknown"] += 1
        return stats

    async def check_api_keys(self, provider: str, *, proxy: str = "", concurrency: int = 8, on_progress=None) -> Dict[str, int]:
        prov = self.normalize_provider(provider)
        accounts = [a for a in self.list_accounts(prov) if a.auth_kind == "apikey"]
        sem = asyncio.Semaphore(max(1, int(concurrency)))
        results: Dict[str, Tuple[Optional[bool], str]] = {}
        done = 0

        async def _one(acc: CliSubAccount):
            nonlocal done
            async with sem:
                results[acc.id] = await self._validate_api_key(prov, acc, proxy)
            done += 1
            if on_progress and (done % 10 == 0 or done == len(accounts)):
                with contextlib.suppress(Exception):
                    await on_progress(done, len(accounts))

        await asyncio.gather(*(_one(a) for a in accounts))
        reg = self._load_registry()
        now = time.time()
        for acc_id, (ok, note) in results.items():
            info = reg[prov]["accounts"].get(acc_id)
            if not isinstance(info, dict):
                continue
            info["key_checked_at"] = now
            if ok is True:
                info.update({"logged_in": True, "cooldown_until": 0.0, "last_error": "", "key_status": "ok"})
            elif ok is False and ("недействителен" in note or "не найден" in note):
                info.update({"logged_in": False, "last_error": note, "key_status": "invalid"})
            elif ok is False:
                info.update({
                    "logged_in": True,
                    "last_error": note,
                    "key_status": "no_balance",
                    "cooldown_until": max(float(info.get("cooldown_until") or 0.0), now + 6 * 3600),
                })
            else:
                info.update({"last_error": note, "key_status": "unknown"})
        self._save_registry(reg)
        return self.key_stats(prov)

    def purge_dead_keys(self, provider: str, include_no_balance: bool = True) -> int:
        prov = self.normalize_provider(provider)
        reg = self._load_registry()
        bucket = reg[prov]
        dead = []
        for acc_id, info in bucket["accounts"].items():
            if not isinstance(info, dict) or info.get("auth_kind") != "apikey" or info.get("server_linked"):
                continue
            st = str(info.get("key_status") or "")
            if not info.get("logged_in", True) or st == "invalid" or (include_no_balance and st == "no_balance"):
                dead.append(acc_id)
        for acc_id in dead:
            info = bucket["accounts"].pop(acc_id, {})
            pdir = str(info.get("profile_dir") or "")
            if pdir and os.path.abspath(pdir).startswith(os.path.abspath(self.pool_dir) + os.sep):
                shutil.rmtree(pdir, ignore_errors=True)
        if dead:
            if bucket.get("active_id") not in bucket["accounts"]:
                bucket["active_id"] = next(iter(bucket["accounts"]), "")
            self._save_registry(reg)
        return len(dead)

    def list_accounts(self, provider: str, sync_first: bool = False) -> List[CliSubAccount]:
        prov = self.normalize_provider(provider)
        if sync_first:
            if prov == "claude":
                self.sync_server_claude()
            elif prov == "codex":
                self.sync_server_codex()
        reg = self._load_registry()
        bucket = reg.get(prov) or self._empty_provider_bucket()
        out = [CliSubAccount.from_dict(prov, k, v) for k, v in bucket.get("accounts", {}).items() if isinstance(v, dict)]
        out.sort(key=lambda a: (a.priority, a.id))
        return out

    def get_active_id(self, provider: str) -> str:
        prov = self.normalize_provider(provider)
        reg = self._load_registry()
        return str((reg.get(prov) or {}).get("active_id") or "")

    def get_rotation_mode(self, provider: str) -> str:
        prov = self.normalize_provider(provider)
        reg = self._load_registry()
        return str((reg.get(prov) or {}).get("rotation_mode") or "failover")

    def set_rotation_mode(self, provider: str, mode: str) -> str:
        prov = self.normalize_provider(provider)
        norm = "round_robin" if str(mode or "").strip().lower() in {"rr", "round_robin", "round-robin"} else "failover"
        reg = self._load_registry()
        reg[prov]["rotation_mode"] = norm
        self._save_registry(reg)
        return norm

    def resolve_account_identifier(self, provider: str, ref: object) -> Optional[CliSubAccount]:
        prov = self.normalize_provider(provider)
        accounts = self.list_accounts(prov, sync_first=False)
        if not accounts:
            return None
        s = str(ref or "").strip()
        if not s:
            active = self.get_active_id(prov)
            return next((a for a in accounts if a.id == active), accounts[0])
        if s.lstrip("#").isdigit():
            idx = int(s.lstrip("#"))
            if 1 <= idx <= len(accounts):
                return accounts[idx - 1]
        low = s.lower()
        for a in accounts:
            if a.id.lower() == low or a.raw_email.lower() == low or a.label.lower() == low:
                return a
        return None

    def set_active_account(self, provider: str, ref: object) -> Optional[CliSubAccount]:
        prov = self.normalize_provider(provider)
        acc = self.resolve_account_identifier(prov, ref)
        if not acc:
            return None
        reg = self._load_registry()
        reg[prov]["active_id"] = acc.id
        if acc.id in reg[prov]["accounts"]:
            reg[prov]["accounts"][acc.id]["enabled"] = True
        self._save_registry(reg)
        acc.enabled = True
        return acc

    def toggle_account(self, provider: str, ref: object) -> Optional[CliSubAccount]:
        prov = self.normalize_provider(provider)
        acc = self.resolve_account_identifier(prov, ref)
        if not acc:
            return None
        reg = self._load_registry()
        entry = reg[prov]["accounts"].get(acc.id)
        if not entry:
            return None
        entry["enabled"] = not bool(entry.get("enabled", True))
        self._save_registry(reg)
        acc.enabled = entry["enabled"]
        return acc

    def remove_account(self, provider: str, ref: object) -> Optional[str]:
        prov = self.normalize_provider(provider)
        acc = self.resolve_account_identifier(prov, ref)
        if not acc:
            return None
        reg = self._load_registry()
        reg[prov]["accounts"].pop(acc.id, None)
        if acc.server_linked:
            ignored = reg[prov].setdefault("ignored_server_ids", [])
            if acc.id not in ignored:
                ignored.append(acc.id)
        if reg[prov].get("active_id") == acc.id:
            remaining = list(reg[prov]["accounts"].keys())
            reg[prov]["active_id"] = remaining[0] if remaining else ""
        self._save_registry(reg)
        pdir = os.path.abspath(acc.profile_dir or "")
        if acc.profile_dir and os.path.isdir(pdir) and pdir.startswith(os.path.abspath(self.pool_dir) + os.sep):
            shutil.rmtree(pdir, ignore_errors=True)
        return acc.label

    def select_account(
        self,
        provider: str,
        *,
        exclude_ids: Optional[set] = None,
        allow_cooling: bool = False,
        auth_kind: str = "",
    ) -> Optional[CliSubAccount]:
        prov = self.normalize_provider(provider)
        accounts = self.filter_by_auth(self.list_accounts(prov, sync_first=True), auth_kind)
        if not accounts:
            return None
        excluded = {str(x).lower() for x in (exclude_ids or set())}
        enabled = [a for a in accounts if a.enabled and a.logged_in and a.id.lower() not in excluded]
        if not enabled:
            return None
        now = time.time()
        active_id = self.get_active_id(prov)
        oauth = [a for a in enabled if a.auth_kind != "apikey"]
        if oauth:
            pinned = next((a for a in oauth if a.id == active_id), None)
            if pinned is None and not any(a.id == active_id for a in accounts):
                pinned = sorted(oauth, key=lambda a: (a.priority, a.id))[0]
                reg0 = self._load_registry()
                reg0[prov]["active_id"] = pinned.id
                self._save_registry(reg0)
                active_id = pinned.id
            enabled = [a for a in enabled if a.auth_kind == "apikey" or (pinned is not None and a.id == pinned.id)]
            if not enabled:
                return None
        ready = [a for a in enabled if float(a.cooldown_until or 0.0) <= now]
        if not ready:
            if not allow_cooling:
                return None
            chosen = min(enabled, key=lambda a: float(a.cooldown_until or 0.0))
        else:
            mode = self.get_rotation_mode(prov)
            if mode == "round_robin":
                ready.sort(key=lambda a: (a.priority, a.last_used_at, a.id))
                chosen = ready[0]
            else:
                active_acc = next((a for a in ready if a.id == active_id), None)
                if active_acc:
                    chosen = active_acc
                else:
                    ready.sort(key=lambda a: (a.priority, a.last_used_at, a.id))
                    chosen = ready[0]
        reg = self._load_registry()
        if chosen.id in reg[prov]["accounts"]:
            reg[prov]["accounts"][chosen.id]["last_used_at"] = now
            self._save_registry(reg)
        chosen.last_used_at = now
        return chosen

    @staticmethod
    def filter_by_auth(accounts: List[CliSubAccount], auth_kind: str = "") -> List[CliSubAccount]:
        kind = str(auth_kind or "").strip().lower()
        if kind == "apikey":
            return [a for a in accounts if a.auth_kind == "apikey"]
        if kind == "oauth":
            return [a for a in accounts if a.auth_kind != "apikey"]
        return list(accounts)

    def describe_unavailable_reason(self, provider: str, exclude_ids: Optional[set] = None, auth_kind: str = "") -> str:
        prov = self.normalize_provider(provider)
        accounts = self.filter_by_auth(self.list_accounts(prov, sync_first=False), auth_kind)
        title = "Claude Code" if prov == "claude" else "Codex"
        if not accounts and auth_kind == "apikey":
            cfg_hint = "Anthropic_api_key" if prov == "claude" else "Openai_api_key"
            return (
                f"Нет API-ключей {title}: добавьте их через .gsubs {prov} keys или в конфиг ({cfg_hint}), "
                "либо переключите вход на подписку в .gcfg."
            )
        if not accounts and auth_kind == "oauth":
            return (
                f"Нет подписок {title} в .gsubs {prov}: войдите (.gsubs {prov} login) "
                "или переключите вход на API-ключ в .gcfg."
            )
        if not accounts:
            hint = self.get_server_hint(prov)
            return hint or f"Пул подписок {title} пуст: добавьте токен или войдите через .gsubs {prov}."
        excluded = {str(x).lower() for x in (exclude_ids or set())}
        usable = [a for a in accounts if a.enabled and a.logged_in and a.id.lower() not in excluded]
        all_keys = all(a.auth_kind == "apikey" for a in accounts)
        noun = "API-ключи" if all_keys else "аккаунты (подписки/ключи)"
        if not usable:
            if excluded:
                return f"Все рабочие {noun} {title} уже попробованы в этом запросе - ни один не ответил."
            return f"Нет рабочих {noun} {title} в .gsubs (недействительны или выключены)."
        soonest = min(usable, key=lambda a: float(a.cooldown_until or 0.0))
        wait_s = max(0, int(float(soonest.cooldown_until or 0.0) - time.time()))
        mins, secs = divmod(wait_s, 60)
        hrs, mins = divmod(mins, 60)
        wait_txt = f"{hrs}ч {mins}м" if hrs else (f"{mins}м {secs}с" if mins else f"{secs}с")
        no_balance = sum(1 for a in usable if a.key_status == "no_balance" or is_billing_error(a.last_error))
        if no_balance and no_balance == len(usable):
            sample = next((a.last_error for a in usable if a.last_error), "")
            return (
                f"💸 {title}: закончилась квота/баланс у всех {'ключей' if all_keys else 'аккаунтов'} пула ({len(usable)})"
                + (f" ({sample[:90]})" if sample else "")
                + f". Пополните баланс аккаунта или добавьте другие ключи; повторная попытка через {wait_txt}."
            )
        return f"⏳ {title}: все {noun} на паузе по лимиту (ближайший {soonest.label} через {wait_txt})."

    def _cli_env(self, acc: CliSubAccount, proxy: str) -> dict:
        env = os.environ.copy()
        env["NO_COLOR"] = "1"
        for k in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "all_proxy"):
            env.pop(k, None)
        if proxy:
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                env[k] = proxy
        return self.prepare_env(acc, env)

    _RENEW_MARGIN = 240.0
    _RENEW_PAUSE = 900.0

    def get_claude_renewal(self) -> bool:
        return not self._load_registry()["claude"].get("token_renewal_off")

    def set_claude_renewal(self, value: Optional[bool] = None) -> bool:
        reg = self._load_registry()
        new = bool(reg["claude"].get("token_renewal_off")) if value is None else bool(value)
        reg["claude"]["token_renewal_off"] = not new
        self._save_registry(reg)
        return new

    def _claude_oauth(self, acc: CliSubAccount) -> Optional[dict]:
        root = self.home_dir if (acc.server_linked and acc.auth_kind == "oauth") else acc.profile_dir
        try:
            oauth = _read_json_file(os.path.join(root, ".claude", ".credentials.json"))["claudeAiOauth"]
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return oauth if isinstance(oauth, dict) else None

    def claude_token_left(self, acc: CliSubAccount) -> Optional[float]:
        oauth = self._claude_oauth(acc)
        if not oauth or not oauth.get("refreshToken"):
            return None
        try:
            return float(oauth.get("expiresAt") or 0.0) / 1000.0 - time.time()
        except (TypeError, ValueError):
            return None

    def claim_claude_renewal(self) -> str:
        if not self.get_claude_renewal():
            return ""
        for synced in (False, True):
            if synced:
                self.sync_server_claude()
            acc = self.resolve_account_identifier("claude", "")
            if not acc or not acc.enabled or not acc.logged_in or acc.auth_kind != "oauth":
                return ""
            left = self.claude_token_left(acc)
            if left is None or left > self._RENEW_MARGIN:
                return ""
            if time.time() - self._renew_tried.get(acc.id, 0.0) < self._RENEW_PAUSE:
                return ""
        self._renew_tried[acc.id] = time.time()
        return acc.id

    def retry_claude_renewal_soon(self, acc_id: str) -> None:
        acc = self.resolve_account_identifier("claude", acc_id)
        if acc and (self.claude_token_left(acc) or 0.0) > 0:
            self._renew_tried.pop(acc_id, None)

    async def renew_claude_token(
        self, acc_id: str, *, claude_bin: str = "claude", proxy: str = "", timeout: float = 60
    ) -> Tuple[bool, str]:
        acc = self.resolve_account_identifier("claude", acc_id)
        if not acc:
            return False, "аккаунт не найден"
        chosen = self.resolve_account_identifier("claude", "")
        if not (self.get_claude_renewal() and chosen and chosen.id == acc.id
                and acc.enabled and acc.logged_in and acc.auth_kind == "oauth"):
            return False, "выбор изменился, токен не трогаю"

        env = self._cli_env(acc, proxy)
        cwd = self.home_dir if acc.server_linked else acc.profile_dir

        async def _run(argv: List[str]) -> Optional[int]:
            proc = await asyncio.create_subprocess_exec(
                claude_bin, *argv,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=cwd,
                **SUBPROCESS_GROUP_KWARGS,
            )
            try:
                await communicate_or_kill(proc, timeout)
                return proc.returncode
            except asyncio.TimeoutError:
                return None

        def _check_result() -> Optional[Tuple[bool, str]]:
            left = self.claude_token_left(acc)
            if left is not None and left > self._RENEW_MARGIN:
                if acc.server_linked:
                    self.sync_server_claude()
                return True, "токен обновлён"
            oauth = self._claude_oauth(acc)
            if oauth is not None and not oauth.get("refreshToken"):
                reg = self._load_registry()
                info = reg["claude"]["accounts"].get(acc.id)
                if isinstance(info, dict):
                    info["logged_in"] = False
                    info["last_error"] = "вход отклонён сервером"
                    self._save_registry(reg)
                return False, "вход отклонён - войдите в claude заново"
            return None

        rc = await _run(["plugin", "list"])
        outcome = _check_result()
        if outcome is not None:
            return outcome
        if rc not in (0, None):
            logger.debug("claude plugin list returned rc=%s; falling back to auth status", rc)
            rc = await _run(["auth", "status", "--json"])
            outcome = _check_result()
            if outcome is not None:
                return outcome
        logger.debug("claude token renewal did not refresh (rc=%s)", rc)
        return False, "токен не обновился, повторю позже"

    def prepare_env(self, acc: CliSubAccount, base_env: Optional[dict] = None) -> dict:
        env = gnx_tz.cli_env(dict(base_env or os.environ))
        if acc.provider == "claude":
            if acc.profile_dir and not (acc.server_linked and acc.auth_kind == "oauth"):
                env["HOME"] = acc.profile_dir
            if acc.auth_kind == "oauth":
                env.pop("ANTHROPIC_API_KEY", None)
                env.pop("ANTHROPIC_AUTH_TOKEN", None)
            elif acc.auth_kind == "apikey" and acc.profile_dir:
                cj = os.path.join(acc.profile_dir, ".claude.json")
                if os.path.isfile(cj):
                    with contextlib.suppress(Exception):
                        k = str(_read_json_file(cj).get("anthropicApiKey") or "").strip()
                        if k:
                            env["ANTHROPIC_API_KEY"] = k
        elif acc.provider == "codex":
            if acc.profile_dir and not (acc.server_linked and acc.auth_kind == "oauth"):
                env["CODEX_HOME"] = acc.profile_dir
            if acc.auth_kind == "oauth":
                env.pop("OPENAI_API_KEY", None)
            elif acc.auth_kind == "apikey" and acc.profile_dir:
                ap = os.path.join(acc.profile_dir, "auth.json")
                if os.path.isfile(ap):
                    with contextlib.suppress(Exception):
                        k = str(_read_json_file(ap).get("OPENAI_API_KEY") or "").strip()
                        if k:
                            env["OPENAI_API_KEY"] = k
        return env

    def mark_success(self, provider: str, acc_id: str) -> None:
        prov = self.normalize_provider(provider)
        reg = self._load_registry()
        info = reg[prov]["accounts"].get(acc_id)
        if not info:
            return
        changed = bool(info.get("cooldown_until") or info.get("last_error") or not info.get("logged_in", True))
        info["cooldown_until"] = 0.0
        info["last_error"] = ""
        info["logged_in"] = True
        info["last_used_at"] = time.time()
        if changed:
            self._save_registry(reg)

    def mark_rate_limited(
        self,
        provider: str,
        acc_id: str,
        error_text: str = "",
        default_cooldown_sec: int = 900,
        until_ts: float = 0.0,
    ) -> float:
        prov = self.normalize_provider(provider)
        reg = self._load_registry()
        info = reg[prov]["accounts"].get(acc_id)
        if not info:
            return 0.0
        now = time.time()
        auth_err = is_auth_error(error_text) and not is_rate_limit_error(error_text)
        hinted = float(until_ts or 0.0) or parse_limit_reset_from_text(error_text)
        if not auth_err and hinted > now:
            until = min(hinted + 30, now + 8 * 86400)
        elif is_billing_error(error_text):
            until = now + 6 * 3600
        else:
            until = now + (1800 if auth_err else int(default_cooldown_sec))
        if auth_err:
            info["logged_in"] = False
            if info.get("auth_kind") == "apikey":
                info["key_status"] = "invalid"
        elif info.get("auth_kind") == "apikey" and is_billing_error(error_text):
            info["key_status"] = "no_balance"
        info["cooldown_until"] = max(float(info.get("cooldown_until") or 0.0), until)
        info["last_error"] = str(error_text or "rate limited")[:220]
        self._save_registry(reg)
        return info["cooldown_until"]

    def update_usage_from_stream(self, provider: str, acc_id: str, rate_limit_info: dict) -> Optional[dict]:
        prov = self.normalize_provider(provider)
        parsed = parse_claude_rate_limit_event(rate_limit_info) if prov == "claude" else {}
        if not parsed:
            return None
        reg = self._load_registry()
        info = (reg.get(prov) or {}).get("accounts", {}).get(acc_id)
        if not isinstance(info, dict):
            return None
        prev = info.get("usage_cache") if isinstance(info.get("usage_cache"), dict) else {}
        if prev.get("extra_usage") and "extra_usage" not in parsed:
            parsed["extra_usage"] = prev["extra_usage"]
        have = {b.get("window") for b in parsed["buckets"]}
        for b in prev.get("buckets") or []:
            if isinstance(b, dict) and b.get("window") not in have:
                parsed["buckets"].append(b)
        info["usage_cache"] = parsed
        reset_ts = claude_limit_reset_ts(rate_limit_info) if prov == "claude" else 0.0
        if reset_ts > time.time():
            info["cooldown_until"] = max(float(info.get("cooldown_until") or 0.0), reset_ts + 30)
        self._save_registry(reg)
        return parsed

    @staticmethod
    def _http_get_json_sync(url: str, headers: dict, proxy: str = "", timeout: float = 12.0) -> Tuple[int, dict, str]:
        req = urllib.request.Request(url, headers=headers, method="GET")
        handlers = []
        if proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        opener = urllib.request.build_opener(*handlers)
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, json.loads(raw) if raw.strip().startswith("{") else {}, raw
        except urllib.error.HTTPError as he:
            raw = ""
            with contextlib.suppress(Exception):
                raw = he.read().decode("utf-8", errors="replace")
            return he.code, {}, raw

    @staticmethod
    def _http_post_json_sync(url: str, headers: dict, body: dict, proxy: str = "", timeout: float = 15.0) -> Tuple[int, dict, str]:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method="POST")
        handlers = []
        if proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        opener = urllib.request.build_opener(*handlers)
        try:
            with opener.open(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return resp.status, json.loads(raw) if raw.strip().startswith("{") else {}, raw
        except urllib.error.HTTPError as he:
            raw = ""
            with contextlib.suppress(Exception):
                raw = he.read().decode("utf-8", errors="replace")
            return he.code, {}, raw

    async def _validate_api_key(self, provider: str, acc: CliSubAccount, proxy: str = "") -> Tuple[Optional[bool], str]:
        key = ""
        if provider == "codex":
            ap = os.path.join(acc.profile_dir or "", "auth.json")
            with contextlib.suppress(Exception):
                key = str(_read_json_file(ap).get("OPENAI_API_KEY") or "").strip()
            url, headers = "https://api.openai.com/v1/models", {"Authorization": f"Bearer {key}"}
        else:
            cj = os.path.join(acc.profile_dir or "", ".claude.json")
            with contextlib.suppress(Exception):
                key = str(_read_json_file(cj).get("anthropicApiKey") or "").strip()
            url, headers = "https://api.anthropic.com/v1/models", {"x-api-key": key, "anthropic-version": "2023-06-01"}
        if not key:
            return False, "ключ не найден в профиле"
        headers["Accept"] = "application/json"
        try:
            code, _, raw = await asyncio.to_thread(self._http_get_json_sync, url, headers, proxy, 12.0)
        except Exception as exc:
            return None, f"сеть: {type(exc).__name__}"
        if code == 200 and provider == "codex":
            probe_headers = {**headers, "Content-Type": "application/json"}
            body = {"model": "gpt-4.1-nano", "input": "ok", "max_output_tokens": 16}
            try:
                p_code, _, p_raw = await asyncio.to_thread(
                    self._http_post_json_sync, "https://api.openai.com/v1/responses", probe_headers, body, proxy, 15.0
                )
            except Exception:
                return True, "ключ рабочий (баланс не проверен)"
            p_low = str(p_raw or "").lower()
            if p_code == 200:
                return True, "ключ рабочий, баланс есть"
            if p_code in (429, 402) and is_billing_error(p_low):
                return False, "нет баланса / квота ключа исчерпана"
            if p_code == 401:
                return False, f"ключ недействителен (HTTP {p_code})"
            return True, f"ключ рабочий (проба баланса: HTTP {p_code})"
        if code == 200:
            return True, "ключ рабочий"
        low = str(raw or "").lower()
        if code == 401:
            return False, f"ключ недействителен (HTTP {code})"
        if code == 403:
            return None, "HTTP 403 (доступ запрещён: страна или права ключа)"
        if code == 429 or code == 402:
            if is_billing_error(low):
                return False, "нет баланса / квота ключа исчерпана"
            return None, "HTTP 429 (лимит запросов)"
        return None, f"HTTP {code}"

    def _save_account_changes(self, prov: str, acc_id: str, before: dict, after: dict) -> dict:
        reg = self._load_registry()
        current = reg[prov]["accounts"].get(acc_id)
        if not isinstance(current, dict):
            return after
        current.update({k: v for k, v in after.items() if k not in before or before[k] != v})
        self._save_registry(reg)
        return current

    async def refresh_account(
        self,
        provider: str,
        ref: object = "",
        *,
        claude_bin: str = "claude",
        codex_bin: str = "codex",
        proxy: str = "",
        timeout: int = 15,
    ) -> Tuple[CliSubAccount, str]:
        prov = self.normalize_provider(provider)
        if prov == "claude":
            self.sync_server_claude()
        else:
            self.sync_server_codex()

        acc = self.resolve_account_identifier(prov, ref)
        if not acc:
            raise RuntimeError(self.describe_unavailable_reason(prov))

        env = self._cli_env(acc, proxy)

        note_parts = []
        info = self._load_registry()[prov]["accounts"].get(acc.id, {})
        before = copy.deepcopy(info)

        if acc.auth_kind == "apikey":
            ok, note = await self._validate_api_key(prov, acc, proxy)
            info["key_checked_at"] = time.time()
            if ok is True:
                info["logged_in"] = True
                info["cooldown_until"] = 0.0
                info["last_error"] = ""
                info["key_status"] = "ok"
            elif ok is False:
                info["logged_in"] = "недействителен" not in note and "не найден" not in note
                info["key_status"] = "no_balance" if info["logged_in"] else "invalid"
                if info["logged_in"]:
                    info["cooldown_until"] = max(float(info.get("cooldown_until") or 0.0), time.time() + 6 * 3600)
                info["last_error"] = note
            info = self._save_account_changes(prov, acc.id, before, info)
            return CliSubAccount.from_dict(prov, acc.id, info), note

        if prov == "claude":
            proc = await asyncio.create_subprocess_exec(
                claude_bin, "auth", "status", "--json",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                **SUBPROCESS_GROUP_KWARGS,
            )
            stdout, stderr = await communicate_or_kill(proc, timeout)
            raw_out = (stdout or stderr).decode("utf-8", errors="replace").strip()
            status_data = {}
            with contextlib.suppress(Exception):
                status_data = json.loads(raw_out)
            logged_in = bool(status_data.get("loggedIn"))
            info["logged_in"] = logged_in
            email = str(status_data.get("email") or "").strip().lower()
            if email:
                info["raw_email"] = email
                info["label"] = mask_label(email)
            sub_t = normalize_claude_tier(
                status_data.get("subscriptionType", ""),
                status_data.get("rateLimitTier", ""),
            )
            if sub_t != "unknown":
                info["tier"] = sub_t
                info["priority"] = tier_priority(sub_t)

            creds_root = self.home_dir if (acc.server_linked and acc.auth_kind == "oauth") else acc.profile_dir
            creds_file = os.path.join(creds_root, ".claude", ".credentials.json")
            access_tok = ""
            if os.path.isfile(creds_file):
                with contextlib.suppress(Exception):
                    c_data = _read_json_file(creds_file)
                    oauth = c_data.get("claudeAiOauth") or {}
                    access_tok = str(oauth.get("accessToken") or "").strip()
                    if "claudeAiOauth" in c_data and not (access_tok or oauth.get("refreshToken")):
                        logged_in = info["logged_in"] = False

            usage_ok = False
            if access_tok:
                code, u_json, _ = await asyncio.to_thread(
                    self._http_get_json_sync,
                    "https://api.anthropic.com/api/oauth/usage",
                    {
                        "Authorization": f"Bearer {access_tok}",
                        "anthropic-beta": "oauth-2025-04-20",
                        "Accept": "application/json",
                        "User-Agent": "claude-code/2.1.267",
                    },
                    proxy,
                    12.0,
                )
                if code == 200 and u_json:
                    parsed_u = parse_claude_api_usage(u_json)
                    if parsed_u.get("buckets"):
                        parsed_u["source"] = "api"
                        info["usage_cache"] = parsed_u
                        usage_ok = True
                        note_parts.append("живые квоты")
                elif code in (401, 403):
                    note_parts.append("токен истёк - обновится при следующем запросе")
                elif code == 429:
                    note_parts.append("API квот ответил 429")
                elif code:
                    note_parts.append(f"API квот: HTTP {code}")

            if not usage_ok:
                cj_path = os.path.join(creds_root, ".claude.json")
                if os.path.isfile(cj_path):
                    with contextlib.suppress(Exception):
                        cj = _read_json_file(cj_path)
                        cached_u = parse_claude_cached_usage(cj)
                        prev_u = info.get("usage_cache") if isinstance(info.get("usage_cache"), dict) else {}
                        if cached_u.get("buckets") and float(cached_u.get("checked_at") or 0) >= float(prev_u.get("checked_at") or 0):
                            info["usage_cache"] = cached_u
                note_parts.append("локальный кэш" if logged_in else "нужен повторный вход")
            if logged_in:
                info["cooldown_until"] = 0.0
                info["last_error"] = ""
            info = self._save_account_changes(prov, acc.id, before, info)
            return CliSubAccount.from_dict(prov, acc.id, info), ", ".join(note_parts) or "проверено"

        proc = await asyncio.create_subprocess_exec(
            codex_bin, "login", "status",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            **SUBPROCESS_GROUP_KWARGS,
        )
        stdout, stderr = await communicate_or_kill(proc, timeout)
        status_txt = _ANSIESC_RE.sub("", (stdout + stderr).decode("utf-8", errors="replace")).strip()
        logged_in = proc.returncode == 0
        info["logged_in"] = logged_in
        if acc.auth_kind == "oauth":
            auth_file = os.path.join(acc.profile_dir, "auth.json")
            tok = ""
            chatgpt_acc_id = ""
            if os.path.isfile(auth_file):
                with contextlib.suppress(Exception):
                    ad = _read_json_file(auth_file)
                    toks = ad.get("tokens") if isinstance(ad.get("tokens"), dict) else {}
                    tok = str(toks.get("access_token") or "").strip()
                    chatgpt_acc_id = str(toks.get("account_id") or "").strip()
            if tok:
                hdrs = {"Authorization": f"Bearer {tok}", "Accept": "application/json"}
                if chatgpt_acc_id:
                    hdrs["ChatGPT-Account-Id"] = chatgpt_acc_id
                code, w_json, _ = await asyncio.to_thread(
                    self._http_get_json_sync,
                    "https://chatgpt.com/backend-api/wham/usage",
                    hdrs,
                    proxy,
                    12.0,
                )
                if code == 200 and w_json:
                    parsed_w = parse_codex_wham_usage(w_json)
                    if parsed_w.get("buckets"):
                        info["usage_cache"] = parsed_w
                        note_parts.append("живые квоты")
                    if parsed_w.get("plan_type") in CLI_SUB_TIER_PRIORITY:
                        info["tier"] = parsed_w["plan_type"]
                        info["priority"] = tier_priority(info["tier"])
        if not note_parts:
            note_parts.append(status_txt[:80] or ("активен" if logged_in else "не авторизован"))
        if logged_in:
            info["cooldown_until"] = 0.0
            info["last_error"] = ""
        info = self._save_account_changes(prov, acc.id, before, info)
        return CliSubAccount.from_dict(prov, acc.id, info), ", ".join(note_parts)

    async def start_codex_device_login(
        self,
        codex_bin: str = "codex",
        proxy: str = "",
        wait_prompt_sec: float = 12.0,
    ) -> Tuple[str, asyncio.subprocess.Process, str, str]:
        staging_dir = os.path.join(self.pool_dir, "codex", f"_staging_{int(time.time())}")
        os.makedirs(staging_dir, exist_ok=True)
        env = gnx_tz.cli_env(os.environ.copy())
        env["CODEX_HOME"] = staging_dir
        env["NO_COLOR"] = "1"
        env["TERM"] = "dumb"
        if proxy:
            for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
                env[k] = proxy
        proc = await asyncio.create_subprocess_exec(
            codex_bin, "login", "--device-auth",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
            env=env,
        )
        captured = []
        url = ""
        code = ""
        deadline = time.monotonic() + wait_prompt_sec
        while time.monotonic() < deadline:
            if proc.stdout is None:
                break
            rem = max(0.2, deadline - time.monotonic())
            try:
                line_b = await asyncio.wait_for(proc.stdout.readline(), timeout=rem)
            except asyncio.TimeoutError:
                break
            if not line_b:
                break
            line = _ANSIESC_RE.sub("", line_b.decode("utf-8", errors="replace")).strip()
            captured.append(line)
            if not url:
                um = re.search(r"(https://[^\s]+)", line)
                if um:
                    url = um.group(1).rstrip(").,")
            if not code:
                cm = re.search(r"\b([A-Z0-9]{4,5}-[A-Z0-9]{4,5})\b", line)
                if cm:
                    code = cm.group(1)
            if url and code:
                break
        if not (url and code) and proc.returncode not in (None, 0):
            shutil.rmtree(staging_dir, ignore_errors=True)
            raise RuntimeError("Codex device-auth завершился с ошибкой: " + " ".join(captured)[:240])
        return staging_dir, proc, url or "https://auth.openai.com/codex/device", code

    async def finalize_codex_device_login(
        self,
        staging_dir: str,
        proc: asyncio.subprocess.Process,
        timeout: float = 300.0,
    ) -> CliSubAccount:
        try:
            await asyncio.wait_for(proc.wait(), timeout=timeout)
            auth_path = os.path.join(staging_dir, "auth.json")
            if proc.returncode != 0 or not os.path.isfile(auth_path):
                raise RuntimeError(f"Вход Codex отменён или истёк (exit={proc.returncode}).")
            with open(auth_path, "r", encoding="utf-8") as f:
                raw = f.read()
            _, acc = self.upsert_credentials_payload(raw, provider_hint="codex", make_active=True)
            return acc
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)

    @staticmethod
    def usage_rows(acc: CliSubAccount) -> Tuple[List[dict], str]:
        uc = acc.usage_cache if isinstance(acc.usage_cache, dict) else {}
        now = time.time()
        rows: List[dict] = []
        for b in uc.get("buckets") or []:
            if not isinstance(b, dict):
                continue
            try:
                rem = float(b.get("remaining_pct", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            reset_ts = _bucket_reset_ts(b)
            was_reset = bool(reset_ts) and reset_ts <= now
            if was_reset:
                rem = 100.0
            rows.append({
                "window": str(b.get("window") or "?"),
                "remaining": max(0.0, min(100.0, rem)),
                "eta": "" if was_reset or rem >= 99.5 else _fmt_reset_eta(reset_ts or b.get("resets_at")),
                "reset_ts": float(reset_ts or 0.0),
                "reset": was_reset,
                "limited": (not was_reset) and (str(b.get("status") or "").lower() == "rejected" or rem <= 0.0),
            })
        return rows, _fmt_age(float(uc.get("checked_at") or 0.0))

    @classmethod
    def format_usage_summary(cls, acc: CliSubAccount, *, minimal: bool = False) -> str:
        if not acc.logged_in:
            return "не авторизован - войдите заново"
        rows, age = cls.usage_rows(acc)
        if not rows:
            return "API Key (без 5h/7d окна)" if acc.auth_kind == "apikey" else "нет данных о квотах (нажмите Проверить)"
        parts = []
        for r in rows[: (2 if minimal else 4)]:
            tail = " ↻сброшен" if r["reset"] else (f" ↻{r['eta']}" if r["eta"] else "")
            parts.append(f"{r['window']}: ост. {r['remaining']:.0f}%{tail}")
        out = " · ".join(parts)
        return f"{out} ({age})" if age else out
