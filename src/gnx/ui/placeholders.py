"""Плейсхолдеры заголовка ответа и custom_placeholders Heroku."""

from __future__ import annotations

import getpass
import platform
from typing import Any, Dict, Optional

try:
    from heroku import utils as _heroku_utils
except Exception:
    _heroku_utils = None


def system_placeholders() -> Dict[str, str]:
    plat = ""
    if _heroku_utils and hasattr(_heroku_utils, "get_platform_name"):
        try:
            plat = str(_heroku_utils.get_platform_name() or "")
        except Exception:
            plat = ""
    if not plat:
        plat = platform.system() or "Linux"
    try:
        user_name = getpass.getuser()
    except Exception:
        user_name = ""
    return {
        "hostname": platform.node() or "",
        "user": user_name,
        "platform": plat,
    }


def build_header_variables(
    *,
    icon: str,
    title: str,
    provider: str,
    provider_label: str,
    model: str,
    elapsed: float,
    uptime: str = "",
    mode: str = "",
    attempt: int = 1,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_tokens: int = 0,
    prior_context_tokens: Optional[int] = None,
    fresh_input_tokens: Optional[int] = None,
    thinking_tokens: int = 0,
    tool_count: int = 0,
    memory_hint: str = "",
    divider: str = "",
    ping_ms: Optional[float] = None,
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    in_tok = int(input_tokens or 0)
    out_tok = int(output_tokens or 0)
    tot_tok = in_tok + out_tok
    raw_prior = prior_context_tokens if prior_context_tokens is not None else cached_tokens
    ctx_tok = min(in_tok, max(0, int(raw_prior or 0)))
    fresh_tok = max(0, int(fresh_input_tokens)) if fresh_input_tokens is not None else max(0, in_tok - ctx_tok)
    think_tok = max(0, int(thinking_tokens or 0))
    elapsed_f = float(elapsed or 0.0)
    if ping_ms is not None:
        ping_val = str(round(float(ping_ms), 3))
    else:
        ping_val = str(round(elapsed_f * 1000.0, 1))

    sys_vars = system_placeholders()
    out: Dict[str, str] = {
        "icon": str(icon or ""),
        "title": str(title or ""),
        "response": str(title or ""),
        "provider": str(provider or ""),
        "provider_name": str(provider_label or ""),
        "provider_label": str(provider_label or ""),
        "model": str(model or ""),
        "elapsed": str(elapsed),
        "time": str(elapsed),
        "elapsed_str": f"{elapsed}с",
        "ping": ping_val,
        "uptime": str(uptime or ""),
        "mode": str(mode or ""),
        "profile": str(mode or ""),
        "attempt": str(int(attempt or 1)),
        "in_tokens": str(in_tok),
        "tok_in": str(in_tok),
        "fresh_in_tokens": str(fresh_tok),
        "ctx_tokens": str(ctx_tok),
        "out_tokens": str(out_tok),
        "tok_out": str(out_tok),
        "thinking_tokens": str(think_tok),
        "total_tokens": str(tot_tok),
        "tokens": str(tot_tok),
        "tools": str(int(tool_count or 0)),
        "memory": str(memory_hint or ""),
        "divider": str(divider or ""),
        **sys_vars,
    }
    if extra:
        for k, v in extra.items():
            if v is not None:
                out[str(k)] = str(v)
    return out


async def resolve_heroku_placeholders(template: str, data: Dict[str, str]) -> Dict[str, str]:
    if not template or _heroku_utils is None or not hasattr(_heroku_utils, "get_placeholders"):
        return data
    try:
        resolved = await _heroku_utils.get_placeholders(dict(data), template)
        return {str(k): str(v) for k, v in resolved.items()}
    except Exception:
        return data


def format_header_config_doc(base_doc: str) -> str:
    if _heroku_utils and hasattr(_heroku_utils, "config_placeholders"):
        try:
            ph = _heroku_utils.config_placeholders()
            if ph:
                return f"{base_doc}\n\nГлобальные плейсхолдеры Heroku:\n{ph}"
        except Exception:
            pass
    return base_doc
