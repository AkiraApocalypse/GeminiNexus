"""Оркестратор нескольких моделей: режимы и их настройки."""

from __future__ import annotations

import asyncio
import contextvars
from dataclasses import dataclass, field
import json
import logging
import os
import re
import time
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Set, Tuple
import uuid

logger = logging.getLogger("gnx.providers.orchestrator")


CURRENT_ROLE: "contextvars.ContextVar[str]" = contextvars.ContextVar("gnx_orch_role", default="")
CURRENT_LABEL: "contextvars.ContextVar[str]" = contextvars.ContextVar("gnx_orch_label", default="")

_INLINE_PREVIEW_CHARS = 2500

_RUN_WORKSPACE: "contextvars.ContextVar[Optional[Dict[str, Any]]]" = contextvars.ContextVar(
    "gnx_orch_workspace", default=None
)

ORCHESTRATOR_MODES: Dict[str, Dict[str, str]] = {
    "council": {
        "id": "council",
        "emoji": "🏛",
        "label": "Совет",
        "short": "Параллельный опрос слотов + синтез Главной моделью",
        "detail": (
            "Все включённые модели одновременно отвечают по своей роли на исходный запрос, "
            "после чего Главная модель объединяет лучшие идеи в единый ответ."
        ),
    },
    "pipeline": {
        "id": "pipeline",
        "emoji": "⛓",
        "label": "Конвейер",
        "short": "Последовательная передача от слота к слоту + финал Главной",
        "detail": (
            "Каждый включённый слот получает запрос и результаты предыдущих шагов, "
            "дорабатывая решение по цепочке, затем Главная модель подводит итог."
        ),
    },
    "delegate": {
        "id": "delegate",
        "emoji": "🎯",
        "label": "Делегирование",
        "short": "Главная модель сама решает, каких воркеров вызвать",
        "detail": (
            "Главная модель анализирует задачу, при необходимости запрашивает помощь "
            "выбранных слотов раундами и сама формирует финальный ответ."
        ),
    },
}

ORCHESTRATOR_MODE_ORDER: Tuple[str, ...] = ("council", "pipeline", "delegate")

ORCHESTRATOR_ROLES: Dict[str, Dict[str, str]] = {
    "architect": {
        "id": "architect",
        "emoji": "📐",
        "label": "Архитектор",
        "prompt": "Сфокусируйся на архитектуре, декомпозиции, интерфейсах и системных рисках.",
    },
    "coder": {
        "id": "coder",
        "emoji": "💻",
        "label": "Кодер",
        "prompt": "Сфокусируйся на точном, рабочем коде, крайних случаях и деталях реализации.",
    },
    "critic": {
        "id": "critic",
        "emoji": "🔍",
        "label": "Критик",
        "prompt": "Найди слабые места, баги, противоречия, скрытые допущения и риски.",
    },
    "researcher": {
        "id": "researcher",
        "emoji": "🧭",
        "label": "Поиск / Факты",
        "prompt": "Проверь факты, альтернативные подходы, совместимость и недостающий контекст.",
    },
    "analyst": {
        "id": "analyst",
        "emoji": "🧠",
        "label": "Аналитик",
        "prompt": "Дай структурированный, глубокий разбор задачи с плюсами и минусами вариантов.",
    },
    "editor": {
        "id": "editor",
        "emoji": "✍️",
        "label": "Редактор",
        "prompt": "Улучши ясность, структуру, формулировки и практическую пользу ответа.",
    },
}

ORCHESTRATOR_ROLE_ORDER: Tuple[str, ...] = (
    "architect",
    "coder",
    "critic",
    "researcher",
    "analyst",
    "editor",
)

DEFAULT_CLI_PROVIDERS: Set[str] = {
    "agy",
    "codex",
    "claude_code",
    "opencode",
    "gh_copilot",
    "qwen_cli",
}

LEGACY_PROVIDER_ALIASES: Dict[str, str] = {"gemini_cli": "agy"}

DEFAULT_PRESETS: Dict[str, Dict[str, Any]] = {
    "code_council": {
        "id": "code_council",
        "name": "Совет по коду",
        "description": "AGY + Codex + Claude Code -> AGY арбитр",
        "builtin": True,
        "mode": "council",
        "master": {"provider": "agy", "model": "auto"},
        "workers": [
            {"id": "w_coder", "provider": "codex", "model": "auto", "role": "coder", "enabled": True},
            {"id": "w_critic", "provider": "claude_code", "model": "auto", "role": "critic", "enabled": True},
        ],
    },
    "build_pipeline": {
        "id": "build_pipeline",
        "name": "Конвейер: Архитектор → Кодер → Критик",
        "description": "Пошаговая разработка и ревью по цепочке",
        "builtin": True,
        "mode": "pipeline",
        "master": {"provider": "agy", "model": "auto"},
        "workers": [
            {"id": "w_arch", "provider": "google", "model": "auto", "role": "architect", "enabled": True},
            {"id": "w_dev", "provider": "codex", "model": "auto", "role": "coder", "enabled": True},
            {"id": "w_rev", "provider": "claude_code", "model": "auto", "role": "critic", "enabled": True},
        ],
    },
    "smart_delegate": {
        "id": "smart_delegate",
        "name": "Умный делегат",
        "description": "Главная модель динамически вызывает нужные слоты",
        "builtin": True,
        "mode": "delegate",
        "master": {"provider": "agy", "model": "auto"},
        "workers": [
            {"id": "w_codex", "provider": "codex", "model": "auto", "role": "coder", "enabled": True},
            {"id": "w_gem", "provider": "google", "model": "auto", "role": "researcher", "enabled": True},
            {"id": "w_crit", "provider": "claude_code", "model": "auto", "role": "critic", "enabled": True},
        ],
    },
}

_MAX_SLOTS = 12
_DEFAULT_TIMEOUT_S = 180
_DEFAULT_MAX_ROUNDS = 3


def _new_slot_id() -> str:
    return f"w_{uuid.uuid4().hex[:6]}"


def _clean_text(value: Any, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return text if text else default


def _clamp_int(value: Any, low: int, high: int, default: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, num))


def get_role_meta(role: str, role_custom: str = "") -> Dict[str, str]:
    custom = _clean_text(role_custom)
    role_key = _clean_text(role, "analyst").lower()
    if role_key == "custom" and custom:
        return {
            "id": "custom",
            "emoji": "🧩",
            "label": custom,
            "prompt": f"Выполни роль «{custom}». Отвечай строго в рамках этой специализации.",
        }
    meta = ORCHESTRATOR_ROLES.get(role_key)
    if meta:
        if custom:
            return {
                "id": meta["id"],
                "emoji": meta["emoji"],
                "label": custom,
                "prompt": f"{meta['prompt']} Дополнительный фокус: {custom}.",
            }
        return dict(meta)
    fallback_label = custom or _clean_text(role, "Аналитик")
    return {
        "id": "custom",
        "emoji": "🧩",
        "label": fallback_label,
        "prompt": f"Выполни роль «{fallback_label}» максимально точно и по делу.",
    }


def make_worker_slot(
    provider: str,
    model: str = "auto",
    role: str = "analyst",
    role_custom: str = "",
    enabled: bool = True,
    slot_id: Optional[str] = None,
    system_prompt: str = "",
) -> Dict[str, Any]:
    prov = _clean_text(provider, "google").lower()
    prov = LEGACY_PROVIDER_ALIASES.get(prov, prov)
    if prov == "orchestrator":
        prov = "google"
    mod = _clean_text(model, "auto")
    role_clean = _clean_text(role, "analyst").lower()
    custom_clean = _clean_text(role_custom)
    if role_clean not in ORCHESTRATOR_ROLES and role_clean != "custom":
        if not custom_clean:
            custom_clean = _clean_text(role)
        role_clean = "custom"
    sid = _clean_text(slot_id) or _new_slot_id()
    return {
        "id": sid,
        "provider": prov,
        "model": mod,
        "role": role_clean,
        "role_custom": custom_clean,
        "enabled": bool(enabled),
        "system_prompt": str(system_prompt or "").strip()[:4000],
    }


def _normalize_master(raw_master: Any) -> Dict[str, str]:
    if not isinstance(raw_master, dict):
        return {"provider": "agy", "model": "auto"}
    prov = _clean_text(raw_master.get("provider"), "agy").lower()
    prov = LEGACY_PROVIDER_ALIASES.get(prov, prov)
    if prov == "orchestrator":
        prov = "agy"
    mod = _clean_text(raw_master.get("model"), "auto")
    return {"provider": prov, "model": mod}


def _normalize_workers(raw_workers: Any) -> List[Dict[str, Any]]:
    if not isinstance(raw_workers, list):
        raw_workers = DEFAULT_PRESETS["code_council"]["workers"]
    slots: List[Dict[str, Any]] = []
    seen_ids: Set[str] = set()
    for item in raw_workers[:_MAX_SLOTS]:
        if not isinstance(item, dict):
            continue
        slot = make_worker_slot(
            provider=item.get("provider", "google"),
            model=item.get("model", "auto"),
            role=item.get("role", "analyst"),
            role_custom=item.get("role_custom", ""),
            enabled=item.get("enabled", True),
            slot_id=item.get("id"),
            system_prompt=item.get("system_prompt", ""),
        )
        while slot["id"] in seen_ids:
            slot["id"] = _new_slot_id()
        seen_ids.add(slot["id"])
        slots.append(slot)
    return slots


def _normalize_user_presets(raw_presets: Any) -> Dict[str, Dict[str, Any]]:
    if not isinstance(raw_presets, dict):
        return {}
    clean: Dict[str, Dict[str, Any]] = {}
    for pid, pdata in list(raw_presets.items())[:25]:
        if not isinstance(pdata, dict):
            continue
        key = _clean_text(pid)
        if not key or key in DEFAULT_PRESETS:
            continue
        mode = _clean_text(pdata.get("mode"), "council").lower()
        if mode not in ORCHESTRATOR_MODES:
            mode = "council"
        clean[key] = {
            "id": key,
            "name": _clean_text(pdata.get("name"), key)[:48],
            "description": _clean_text(pdata.get("description"), "Пользовательский пресет")[:80],
            "builtin": False,
            "mode": mode,
            "master": _normalize_master(pdata.get("master")),
            "workers": _normalize_workers(pdata.get("workers")),
        }
    return clean


def normalize_orchestrator_config(raw: Any) -> Dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    mode = _clean_text(data.get("mode"), "council").lower()
    if mode not in ORCHESTRATOR_MODES:
        mode = "council"
    return {
        "mode": mode,
        "master": _normalize_master(data.get("master")),
        "workers": _normalize_workers(data.get("workers")),
        "max_rounds": _clamp_int(data.get("max_rounds"), 1, 6, _DEFAULT_MAX_ROUNDS),
        "worker_timeout_s": _clamp_int(data.get("worker_timeout_s"), 15, 600, _DEFAULT_TIMEOUT_S),
        "presets": _normalize_user_presets(data.get("presets")),
        "active_preset": _clean_text(data.get("active_preset")),
    }


def list_all_presets(cfg: Dict[str, Any]) -> List[Dict[str, Any]]:
    norm = normalize_orchestrator_config(cfg)
    result: List[Dict[str, Any]] = []
    for key in ("code_council", "build_pipeline", "smart_delegate"):
        p = DEFAULT_PRESETS[key]
        result.append(
            {
                "id": p["id"],
                "name": p["name"],
                "description": p["description"],
                "builtin": True,
                "mode": p["mode"],
                "master": dict(p["master"]),
                "workers": [dict(w) for w in p["workers"]],
            }
        )
    for key in sorted(norm["presets"].keys()):
        p = norm["presets"][key]
        result.append(
            {
                "id": p["id"],
                "name": p["name"],
                "description": p["description"],
                "builtin": False,
                "mode": p["mode"],
                "master": dict(p["master"]),
                "workers": [dict(w) for w in p["workers"]],
            }
        )
    return result


def apply_preset(cfg: Dict[str, Any], preset_id: str) -> Tuple[Dict[str, Any], bool]:
    norm = normalize_orchestrator_config(cfg)
    pid = _clean_text(preset_id)
    target = DEFAULT_PRESETS.get(pid) or norm["presets"].get(pid)
    if not target:
        return norm, False
    norm["mode"] = target["mode"] if target["mode"] in ORCHESTRATOR_MODES else "council"
    norm["master"] = _normalize_master(target.get("master"))
    norm["workers"] = _normalize_workers(target.get("workers"))
    norm["active_preset"] = pid
    return norm, True


def save_user_preset(cfg: Dict[str, Any], name: str) -> Tuple[Dict[str, Any], str]:
    norm = normalize_orchestrator_config(cfg)
    clean_name = _clean_text(name)[:48]
    if not clean_name:
        clean_name = f"Пресет {len(norm['presets']) + 1}"
    slug = re.sub(r"[^a-zA-Z0-9а-яА-Я_-]+", "_", clean_name.lower()).strip("_")
    if not slug or slug in DEFAULT_PRESETS:
        slug = f"user_{uuid.uuid4().hex[:6]}"
    pid = f"u_{slug[:24]}"
    if pid in norm["presets"]:
        pid = f"{pid[:18]}_{uuid.uuid4().hex[:4]}"
    desc = f"{ORCHESTRATOR_MODES[norm['mode']]['label']} · {len(norm['workers'])} слот(ов)"
    norm["presets"][pid] = {
        "id": pid,
        "name": clean_name,
        "description": desc,
        "builtin": False,
        "mode": norm["mode"],
        "master": _normalize_master(norm["master"]),
        "workers": _normalize_workers(norm["workers"]),
    }
    norm["active_preset"] = pid
    return norm, pid


def delete_user_preset(cfg: Dict[str, Any], preset_id: str) -> Tuple[Dict[str, Any], bool]:
    norm = normalize_orchestrator_config(cfg)
    pid = _clean_text(preset_id)
    if pid not in norm["presets"]:
        return norm, False
    norm["presets"].pop(pid, None)
    if norm.get("active_preset") == pid:
        norm["active_preset"] = ""
    return norm, True


def add_worker_slot(cfg: Dict[str, Any], slot: Dict[str, Any]) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    norm = normalize_orchestrator_config(cfg)
    if len(norm["workers"]) >= _MAX_SLOTS:
        return norm, None
    new_slot = make_worker_slot(
        provider=slot.get("provider", "google"),
        model=slot.get("model", "auto"),
        role=slot.get("role", "analyst"),
        role_custom=slot.get("role_custom", ""),
        enabled=slot.get("enabled", True),
        slot_id=slot.get("id"),
    )
    existing_ids = {s["id"] for s in norm["workers"]}
    while new_slot["id"] in existing_ids:
        new_slot["id"] = _new_slot_id()
    norm["workers"].append(new_slot)
    norm["active_preset"] = ""
    return norm, new_slot


def find_worker_slot(cfg: Dict[str, Any], slot_id: str) -> Tuple[int, Optional[Dict[str, Any]]]:
    for idx, slot in enumerate(cfg.get("workers") or []):
        if slot.get("id") == slot_id:
            return idx, slot
    return -1, None


def toggle_worker_slot(cfg: Dict[str, Any], slot_id: str) -> Tuple[Dict[str, Any], bool]:
    norm = normalize_orchestrator_config(cfg)
    idx, slot = find_worker_slot(norm, slot_id)
    if idx < 0 or not slot:
        return norm, False
    slot["enabled"] = not bool(slot.get("enabled", True))
    norm["active_preset"] = ""
    return norm, True


def move_worker_slot(cfg: Dict[str, Any], slot_id: str, direction: int) -> Tuple[Dict[str, Any], bool]:
    norm = normalize_orchestrator_config(cfg)
    idx, _ = find_worker_slot(norm, slot_id)
    if idx < 0:
        return norm, False
    step = -1 if direction < 0 else 1
    new_idx = idx + step
    if new_idx < 0 or new_idx >= len(norm["workers"]):
        return norm, False
    norm["workers"][idx], norm["workers"][new_idx] = norm["workers"][new_idx], norm["workers"][idx]
    norm["active_preset"] = ""
    return norm, True


def remove_worker_slot(cfg: Dict[str, Any], slot_id: str) -> Tuple[Dict[str, Any], bool]:
    norm = normalize_orchestrator_config(cfg)
    before = len(norm["workers"])
    norm["workers"] = [s for s in norm["workers"] if s.get("id") != slot_id]
    if len(norm["workers"]) == before:
        return norm, False
    norm["active_preset"] = ""
    return norm, True


@dataclass
class WorkerContribution:

    slot_id: str
    role: str
    role_label: str
    provider: str
    model: str
    round_num: int = 1
    status: str = "ok"
    text: str = ""
    error: str = ""
    elapsed_s: float = 0.0
    task_prompt: str = ""
    file_path: str = ""


@dataclass
class OrchestratorResult:

    final_text: str
    mode: str
    master_provider: str
    master_model: str
    contributions: List[WorkerContribution] = field(default_factory=list)
    elapsed_s: float = 0.0
    master_elapsed_s: float = 0.0
    rounds_used: int = 1


InvokeFn = Callable[[str, str, str, Optional[str], float], Awaitable[str]]
ProgressFn = Callable[[str], Awaitable[None]]


def _format_history_snippet(history: Optional[Sequence[Dict[str, Any]]], max_turns: int = 6) -> str:
    if not history:
        return ""
    lines: List[str] = []
    for item in list(history)[-max_turns:]:
        if not isinstance(item, dict):
            continue
        role = "Пользователь" if item.get("role") == "user" else "Ассистент"
        parts = item.get("parts") or ([item["content"]] if isinstance(item.get("content"), str) else [])
        chunks: List[str] = []
        for part in parts:
            if isinstance(part, dict) and part.get("text"):
                chunks.append(str(part["text"]))
            elif isinstance(part, str):
                chunks.append(part)
        joined = " ".join(chunks).strip()
        if joined:
            if len(joined) > 600:
                joined = joined[:600] + "..."
            lines.append(f"{role}: {joined}")
    return "\n".join(lines)


def _trim_contribution(text: str, limit: int = 5000) -> str:
    clean = (text or "").strip()
    if len(clean) <= limit:
        return clean
    return clean[:limit] + "\n...[обрезано]"


def _parse_delegate_calls(raw_text: str) -> Optional[List[Dict[str, str]]]:
    text = (raw_text or "").strip()
    if not text or "delegate" not in text:
        return None
    candidates: List[str] = []
    for match in re.finditer(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL | re.IGNORECASE):
        candidates.append(match.group(1))
    if not candidates:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end > start:
            candidates.append(text[start : end + 1])

    for cand in candidates:
        try:
            parsed = json.loads(cand)
        except (ValueError, TypeError):
            continue
        if not isinstance(parsed, dict):
            continue
        items = parsed.get("delegate")
        if not isinstance(items, list):
            continue
        valid_calls: List[Dict[str, str]] = []
        for entry in items:
            if not isinstance(entry, dict):
                continue
            wid = _clean_text(entry.get("worker_id"))
            task = _clean_text(entry.get("task"))
            if wid and task:
                valid_calls.append({"worker_id": wid, "task": task})
        if valid_calls:
            return valid_calls
    return None


class OrchestratorRunner:

    def __init__(
        self,
        invoke_fn: InvokeFn,
        cli_providers: Optional[Set[str]] = None,
    ) -> None:
        self.invoke_fn = invoke_fn
        self.cli_providers: Set[str] = set(cli_providers) if cli_providers is not None else set(DEFAULT_CLI_PROVIDERS)
        self._cli_semaphores: Dict[Tuple[int, str], asyncio.Semaphore] = {}
        self.cli_timeout_s: float = 0.0
        self.single_cli_slot_fn: Optional[Callable[[], bool]] = None

    def _get_cli_semaphore(self, provider: str) -> Optional[asyncio.Semaphore]:
        if provider not in self.cli_providers:
            return None
        loop = asyncio.get_running_loop()
        shared = False
        if self.single_cli_slot_fn is not None:
            try:
                shared = bool(self.single_cli_slot_fn())
            except Exception:
                shared = False
        key = (id(loop), "*cli*" if shared else provider)
        sem = self._cli_semaphores.get(key)
        if sem is None:
            sem = asyncio.Semaphore(1)
            self._cli_semaphores[key] = sem
        return sem

    async def _notify(self, on_progress: Optional[ProgressFn], text: str) -> None:
        if on_progress is None:
            return
        try:
            await on_progress(text)
        except Exception:
            pass

    async def _invoke_isolated(
        self,
        provider: str,
        model: str,
        prompt: str,
        system_prompt: Optional[str],
        timeout: float,
        role: str = "",
        label: str = "",
    ) -> Tuple[str, str, str, float]:
        t0 = time.monotonic()
        role_token = CURRENT_ROLE.set(role)
        label_token = CURRENT_LABEL.set(label)
        if provider in self.cli_providers and self.cli_timeout_s:
            timeout = max(float(timeout), float(self.cli_timeout_s))
        sem = self._get_cli_semaphore(provider)
        try:
            coro = self.invoke_fn(provider, model, prompt, system_prompt, timeout)
            if sem is not None:
                async with sem:
                    raw = await asyncio.wait_for(coro, timeout=timeout)
            else:
                raw = await asyncio.wait_for(coro, timeout=timeout)
            text = (raw or "").strip()
            elapsed = round(time.monotonic() - t0, 2)
            if not text:
                return "", "error", "Пустой ответ от модели", elapsed
            return text, "ok", "", elapsed
        except asyncio.TimeoutError:
            return (
                "", "timeout",
                f"Таймаут ({int(timeout)}s) - модель не успела. Увеличьте таймаут слота в .gorch → Настройки"
                + (" или request_timeout" if provider in self.cli_providers else ""),
                round(time.monotonic() - t0, 2),
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return "", "error", f"{type(exc).__name__}: {str(exc)[:240]}", round(time.monotonic() - t0, 2)
        finally:
            CURRENT_LABEL.reset(label_token)
            CURRENT_ROLE.reset(role_token)

    async def _run_worker(
        self,
        slot: Dict[str, Any],
        prompt: str,
        timeout: float,
        round_num: int = 1,
        extra_instruction: str = "",
        label: str = "",
    ) -> WorkerContribution:
        role_meta = get_role_meta(slot.get("role", "analyst"), slot.get("role_custom", ""))
        sys_parts = []
        own = str(slot.get("system_prompt") or "").strip()
        if own:
            sys_parts.append(own)
        sys_parts.append(
            f"Твоя роль в команде моделей: {role_meta['label']}.\n"
            f"{role_meta['prompt']}\n"
            "Отвечай содержательно, без воды и самоповторов.\n"
            "Отвечай по запросу из своих знаний и приложенных материалов. Не исследуй сервер, файлы и "
            "код бота, не запускай команды: ты участник обсуждения, а не исполнитель."
        )
        if extra_instruction:
            sys_parts.append(extra_instruction)
        worker_sys = "\n\n".join(sys_parts)

        text, status, error, elapsed = await self._invoke_isolated(
            provider=slot["provider"],
            model=slot["model"],
            prompt=prompt,
            system_prompt=worker_sys,
            timeout=timeout,
            role="worker",
            label=label or role_meta["label"],
        )
        contrib = WorkerContribution(
            slot_id=slot["id"],
            role=slot.get("role", "analyst"),
            role_label=role_meta["label"],
            provider=slot["provider"],
            model=slot["model"],
            round_num=round_num,
            status=status,
            text=text,
            error=error,
            elapsed_s=elapsed,
            task_prompt=prompt,
        )
        ws = _RUN_WORKSPACE.get()
        if status == "ok" and ws and ws.get("dir"):
            contrib.file_path = await self._save_contribution(contrib, ws)
        return contrib

    async def _save_contribution(self, contrib: WorkerContribution, ws: Dict[str, Any]) -> str:
        ws["saved"][0] += 1
        safe_role = re.sub(r"[^\w-]+", "_", contrib.role or "worker")[:24]
        path = os.path.join(ws["dir"], f"{ws['saved'][0]:02d}_{safe_role}_{contrib.provider}.md")
        body = (
            f"# {contrib.role_label} ({contrib.provider} / {contrib.model}, раунд {contrib.round_num})\n\n"
            f"{contrib.text}\n"
        )

        def _write() -> None:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(body)

        try:
            await asyncio.to_thread(_write)
            return path
        except Exception as e:
            logger.warning("Orchestrator: the worker's answer could not be saved to a file: %s", e)
            return ""

    async def _invoke_master(
        self,
        master: Dict[str, str],
        prompt: str,
        system_prompt: Optional[str],
        timeout: float,
        label: str = "Главная",
    ) -> Tuple[str, float]:
        text, status, error, elapsed = await self._invoke_isolated(
            provider=master["provider"],
            model=master["model"],
            prompt=prompt,
            system_prompt=system_prompt,
            timeout=timeout,
            role="master",
            label=label,
        )
        if status != "ok":
            raise RuntimeError(
                f"Главная модель ({master['provider']}/{master['model']}) завершилась с ошибкой: {error}"
            )
        return text, elapsed

    def _build_master_sys(self, base_system_prompt: Optional[str], mode_note: str) -> str:
        parts: List[str] = []
        if base_system_prompt:
            parts.append(base_system_prompt.strip())
        parts.append(mode_note.strip())
        return "\n\n".join(parts)

    def _format_contributions_block(self, contributions: Sequence[WorkerContribution], reader: str = "") -> str:
        ws = _RUN_WORKSPACE.get() or {}
        can_read = bool(reader) and reader in (ws.get("readers") or ())
        blocks: List[str] = []
        for idx, item in enumerate(contributions, start=1):
            header = f"[{idx}] {item.role_label} ({item.provider} / {item.model}, {item.elapsed_s:.1f}s)"
            if item.status == "ok":
                text = (item.text or "").strip()
                if can_read and item.file_path and len(text) > _INLINE_PREVIEW_CHARS:
                    body = (
                        text[:_INLINE_PREVIEW_CHARS]
                        + f"\n...[превью; полный ответ ({len(text)} симв.) в файле {item.file_path} - прочитай, если нужен целиком]"
                    )
                else:
                    body = _trim_contribution(text)
            else:
                body = f"[СБОЙ: {item.status} - {item.error}]"
            blocks.append(f"### {header}\n{body}")
        return "\n\n".join(blocks)

    async def run(
        self,
        prompt: str,
        config: Dict[str, Any],
        system_prompt: Optional[str] = None,
        history: Optional[Sequence[Dict[str, Any]]] = None,
        on_progress: Optional[ProgressFn] = None,
        history_text: str = "",
        results_dir: str = "",
        file_readers: Optional[Set[str]] = None,
    ) -> OrchestratorResult:
        ws_token = _RUN_WORKSPACE.set(
            {"dir": results_dir, "readers": set(file_readers or ()), "saved": [0]} if results_dir else None
        )
        try:
            norm = normalize_orchestrator_config(config)
            mode = norm["mode"]
            if mode == "pipeline":
                return await self.run_pipeline(prompt, norm, system_prompt, history, on_progress, history_text=history_text)
            if mode == "delegate":
                return await self.run_delegate(prompt, norm, system_prompt, history, on_progress, history_text=history_text)
            return await self.run_council(prompt, norm, system_prompt, history, on_progress, history_text=history_text)
        finally:
            _RUN_WORKSPACE.reset(ws_token)

    async def run_council(
        self,
        prompt: str,
        config: Dict[str, Any],
        system_prompt: Optional[str] = None,
        history: Optional[Sequence[Dict[str, Any]]] = None,
        on_progress: Optional[ProgressFn] = None,
        history_text: str = "",
    ) -> OrchestratorResult:
        t0 = time.monotonic()
        norm = normalize_orchestrator_config(config)
        master = norm["master"]
        workers = [w for w in norm["workers"] if w.get("enabled", True)]
        timeout = float(norm["worker_timeout_s"])
        hist_text = _format_history_snippet(history)
        master_hist = history_text or hist_text

        if not workers:
            await self._notify(
                on_progress,
                f"👑 Прямой вызов Главной модели ({master['provider']}/{master['model']})...",
            )
            direct_prompt = f"Контекст диалога:\n{master_hist}\n\nЗапрос пользователя:\n{prompt}" if master_hist else prompt
            final_text, m_elapsed = await self._invoke_master(master, direct_prompt, system_prompt, timeout)
            return OrchestratorResult(
                final_text=final_text,
                mode="council",
                master_provider=master["provider"],
                master_model=master["model"],
                contributions=[],
                elapsed_s=round(time.monotonic() - t0, 2),
                master_elapsed_s=m_elapsed,
                rounds_used=1,
            )

        await self._notify(
            on_progress,
            f"🏛 Совет: опрос {len(workers)} слотов параллельно...",
        )
        worker_prompt = (
            f"Контекст диалога:\n{hist_text}\n\nЗапрос пользователя:\n{prompt}" if hist_text else prompt
        )
        tasks = [
            self._run_worker(slot, worker_prompt, timeout, round_num=1)
            for slot in workers
        ]
        contributions = list(await asyncio.gather(*tasks))

        await self._notify(
            on_progress,
            f"👑 Синтез арбитром ({master['provider']}/{master['model']})...",
        )
        synth_prompt = (
            f"Запрос пользователя:\n{prompt}\n\n"
            + (f"Контекст диалога:\n{master_hist}\n\n" if master_hist else "")
            + f"Ответы моделей-участников совета:\n{self._format_contributions_block(contributions, master['provider'])}\n\n"
            "Собери лучший, проверенный и цельный итоговый ответ для пользователя. "
            "Устрани противоречия, не цитируй ответы участников дословно без нужды и не перекладывай выбор на пользователя."
        )
        master_sys = self._build_master_sys(
            system_prompt,
            "Ты - Главная модель-арбитр совета моделей. Объедини сильные стороны ответов участников в один точный ответ.",
        )
        final_text, m_elapsed = await self._invoke_master(master, synth_prompt, master_sys, timeout, label="Главная · синтез")
        return OrchestratorResult(
            final_text=final_text,
            mode="council",
            master_provider=master["provider"],
            master_model=master["model"],
            contributions=contributions,
            elapsed_s=round(time.monotonic() - t0, 2),
            master_elapsed_s=m_elapsed,
            rounds_used=1,
        )

    async def run_pipeline(
        self,
        prompt: str,
        config: Dict[str, Any],
        system_prompt: Optional[str] = None,
        history: Optional[Sequence[Dict[str, Any]]] = None,
        on_progress: Optional[ProgressFn] = None,
        history_text: str = "",
    ) -> OrchestratorResult:
        t0 = time.monotonic()
        norm = normalize_orchestrator_config(config)
        master = norm["master"]
        workers = [w for w in norm["workers"] if w.get("enabled", True)]
        timeout = float(norm["worker_timeout_s"])
        hist_text = _format_history_snippet(history)
        master_hist = history_text or hist_text

        if not workers:
            await self._notify(
                on_progress,
                f"👑 Прямой вызов Главной модели ({master['provider']}/{master['model']})...",
            )
            direct_prompt = f"Контекст диалога:\n{master_hist}\n\nЗапрос пользователя:\n{prompt}" if master_hist else prompt
            final_text, m_elapsed = await self._invoke_master(master, direct_prompt, system_prompt, timeout)
            return OrchestratorResult(
                final_text=final_text,
                mode="pipeline",
                master_provider=master["provider"],
                master_model=master["model"],
                contributions=[],
                elapsed_s=round(time.monotonic() - t0, 2),
                master_elapsed_s=m_elapsed,
                rounds_used=1,
            )

        contributions: List[WorkerContribution] = []
        total = len(workers)
        for idx, slot in enumerate(workers, start=1):
            role_meta = get_role_meta(slot.get("role", "analyst"), slot.get("role_custom", ""))
            await self._notify(
                on_progress,
                f"⛓ Конвейер: шаг {idx}/{total} - {role_meta['emoji']} {role_meta['label']} ({slot['provider']}/{slot['model']})...",
            )
            prior_block = self._format_contributions_block(contributions, slot["provider"]) if contributions else ""
            step_prompt_parts = [f"Исходная задача пользователя:\n{prompt}"]
            if hist_text:
                step_prompt_parts.append(f"Контекст диалога:\n{hist_text}")
            if prior_block:
                step_prompt_parts.append(
                    f"Результаты предыдущих этапов конвейера:\n{prior_block}\n\n"
                    "Опирайся на предыдущие этапы, исправь найденные огрехи и сделай вклад согласно своей роли."
                )
            contrib = await self._run_worker(
                slot,
                "\n\n".join(step_prompt_parts),
                timeout,
                round_num=idx,
                label=f"{role_meta['label']} · шаг {idx}/{total}",
            )
            contributions.append(contrib)

        await self._notify(
            on_progress,
            f"👑 Финальная сборка Главной моделью ({master['provider']}/{master['model']})...",
        )
        final_prompt = (
            f"Исходная задача пользователя:\n{prompt}\n\n"
            + (f"Контекст диалога:\n{master_hist}\n\n" if master_hist else "")
            + f"Прохождение конвейера по этапам:\n{self._format_contributions_block(contributions, master['provider'])}\n\n"
            "Сформируй чистый итоговый ответ пользователю на основе итогов конвейера."
        )
        master_sys = self._build_master_sys(
            system_prompt,
            "Ты - Главная модель, завершающая конвейер специализированных моделей. Оформь итоговый проверенный результат.",
        )
        final_text, m_elapsed = await self._invoke_master(master, final_prompt, master_sys, timeout, label="Главная · сборка")
        return OrchestratorResult(
            final_text=final_text,
            mode="pipeline",
            master_provider=master["provider"],
            master_model=master["model"],
            contributions=contributions,
            elapsed_s=round(time.monotonic() - t0, 2),
            master_elapsed_s=m_elapsed,
            rounds_used=len(contributions) or 1,
        )

    async def run_delegate(
        self,
        prompt: str,
        config: Dict[str, Any],
        system_prompt: Optional[str] = None,
        history: Optional[Sequence[Dict[str, Any]]] = None,
        on_progress: Optional[ProgressFn] = None,
        history_text: str = "",
    ) -> OrchestratorResult:
        t0 = time.monotonic()
        norm = normalize_orchestrator_config(config)
        master = norm["master"]
        workers = [w for w in norm["workers"] if w.get("enabled", True)]
        timeout = float(norm["worker_timeout_s"])
        max_rounds = int(norm["max_rounds"])
        hist_text = _format_history_snippet(history)
        master_hist = history_text or hist_text

        if not workers:
            await self._notify(
                on_progress,
                f"👑 Прямой вызов Главной модели ({master['provider']}/{master['model']})...",
            )
            direct_prompt = f"Контекст диалога:\n{master_hist}\n\nЗапрос пользователя:\n{prompt}" if master_hist else prompt
            final_text, m_elapsed = await self._invoke_master(master, direct_prompt, system_prompt, timeout)
            return OrchestratorResult(
                final_text=final_text,
                mode="delegate",
                master_provider=master["provider"],
                master_model=master["model"],
                contributions=[],
                elapsed_s=round(time.monotonic() - t0, 2),
                master_elapsed_s=m_elapsed,
                rounds_used=1,
            )

        roster_lines: List[str] = []
        slot_by_id: Dict[str, Dict[str, Any]] = {}
        for slot in workers:
            slot_by_id[slot["id"]] = slot
            rmeta = get_role_meta(slot.get("role", "analyst"), slot.get("role_custom", ""))
            roster_lines.append(
                f"- worker_id=\"{slot['id']}\" | роль: {rmeta['label']} | модель: {slot['provider']}/{slot['model']}"
            )
        roster_text = "\n".join(roster_lines)

        delegate_sys = self._build_master_sys(
            system_prompt,
            (
                "Ты - Главная модель-оркестратор. В твоём распоряжении команда моделей:\n"
                f"{roster_text}\n\n"
                "Если нужно делегировать подзадачи участникам (можно нескольким сразу), "
                "ответь СТРОГО одним JSON-блоком вида:\n"
                '```json\n{"delegate": [{"worker_id": "id_слота", "task": "точная подзадача"}]}\n```\n'
                "Без лишнего текста до/после JSON, пока хочешь делегировать.\n"
                "Когда собрал всё нужное (или делегирование не требуется), дай сразу готовый финальный ответ пользователю обычным текстом."
            ),
        )

        transcript: List[str] = []
        if master_hist:
            transcript.append(f"Контекст диалога:\n{master_hist}")
        transcript.append(f"Запрос пользователя:\n{prompt}")

        contributions: List[WorkerContribution] = []
        master_elapsed_total = 0.0
        rounds_used = 0

        for round_num in range(1, max_rounds + 1):
            rounds_used = round_num
            await self._notify(
                on_progress,
                f"🎯 Делегирование (раунд {round_num}/{max_rounds}): решение Главной модели...",
            )
            step_prompt = "\n\n".join(transcript)
            raw_master, m_elapsed = await self._invoke_master(master, step_prompt, delegate_sys, timeout, label=f"Главная · раунд {round_num}")
            master_elapsed_total += m_elapsed

            calls = _parse_delegate_calls(raw_master)
            if not calls:
                return OrchestratorResult(
                    final_text=raw_master,
                    mode="delegate",
                    master_provider=master["provider"],
                    master_model=master["model"],
                    contributions=contributions,
                    elapsed_s=round(time.monotonic() - t0, 2),
                    master_elapsed_s=round(master_elapsed_total, 2),
                    rounds_used=rounds_used,
                )

            valid_tasks = []
            observations: List[str] = []
            for call in calls:
                target_slot = slot_by_id.get(call["worker_id"])
                if not target_slot:
                    observations.append(f"- Неизвестный worker_id={call['worker_id']}; доступно: {', '.join(slot_by_id.keys())}")
                    continue
                valid_tasks.append((target_slot, call["task"]))

            if valid_tasks:
                names = ", ".join(
                    f"{get_role_meta(s.get('role', ''), s.get('role_custom', ''))['label']}({s['provider']})"
                    for s, _ in valid_tasks
                )
                await self._notify(
                    on_progress,
                    f"🎯 Раунд {round_num}: выполняют {len(valid_tasks)} слот(а) [{names}]...",
                )
                coros = [
                    self._run_worker(
                        slot=target_slot,
                        prompt=f"Исходная задача пользователя:\n{prompt}\n\nТвоя подзадача от оркестратора:\n{subtask}",
                        timeout=timeout,
                        round_num=round_num,
                        label=f"{get_role_meta(target_slot.get('role', ''), target_slot.get('role_custom', ''))['label']} · раунд {round_num}",
                    )
                    for target_slot, subtask in valid_tasks
                ]
                round_contribs = list(await asyncio.gather(*coros))
                contributions.extend(round_contribs)
                observations.append(self._format_contributions_block(round_contribs, master["provider"]))

            transcript.append(f"Твой запрос делегирования (раунд {round_num}):\n{raw_master}")
            transcript.append(f"Ответы вызванных моделей (раунд {round_num}):\n" + "\n".join(observations))

        await self._notify(
            on_progress,
            f"👑 Финальный синтез Главной моделью ({master['provider']}/{master['model']})...",
        )
        transcript.append(
            "Достигнут лимит раундов делегирования. Больше НЕ выводи JSON-делегирование - "
            "дай итоговый полный ответ пользователю на основе полученных результатов."
        )
        final_text, m_elapsed = await self._invoke_master(
            master,
            "\n\n".join(transcript),
            self._build_master_sys(
                system_prompt,
                "Ты - Главная модель. Сформируй финальный ответ пользователю, делегирование запрещено.",
            ),
            timeout,
            label="Главная · итог",
        )
        master_elapsed_total += m_elapsed
        return OrchestratorResult(
            final_text=final_text,
            mode="delegate",
            master_provider=master["provider"],
            master_model=master["model"],
            contributions=contributions,
            elapsed_s=round(time.monotonic() - t0, 2),
            master_elapsed_s=round(master_elapsed_total, 2),
            rounds_used=rounds_used,
        )
