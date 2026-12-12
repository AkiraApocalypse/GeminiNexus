"""Поток событий OpenCode, журнал инструментов и остановка повторяющихся действий."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import re

from .base import _scrub_secrets

_PRINT_ONLY = re.compile(r"""(?:echo|printf)[ \t]+(?:[\w.-]+|'[\w. -]+'|"[\w. -]+")""", re.I)
_REPEAT_LIMIT = 5


def _short(value):
    return " ".join(_scrub_secrets(str(value or "")).split())[:180]


class OpenCodeRun:

    def __init__(self, owner, model, trace_sink=None):
        self.owner = owner
        self.model = model
        self.trace = trace_sink if trace_sink is not None else []
        self.items = {}
        self.number = 0
        self.last = None
        self.repeats = 0
        self.current = []
        self.answer = ""
        self.tokens_in = self.tokens_out = 0
        self.error = ""

    def _finish_step(self):
        text = "".join(self.current).strip()
        if text:
            self.answer = text
        self.current.clear()

    def _tool(self, part):
        state = part.get("state")
        if not isinstance(state, dict):
            return False
        tool = str(part.get("tool") or "tool")
        status = str(state.get("status") or "")
        key = part.get("callID") or part.get("id")
        key = str(key) if key else None
        previous = self.items.get(key)
        if previous is not None:
            previous = next((x for x in reversed(self.trace) if x.get("cycle") == previous["cycle"]), previous)
            self.items[key] = previous
            if previous["status"] in ("success", "error"):
                return False
        inp = state.get("input")
        inp = inp if isinstance(inp, dict) else {}
        command = str(inp.get("command") or "").strip()
        show = self.owner.config.get("show_agent_commands", False)
        shell = bool(command) or tool.lower() in ("bash", "shell", "powershell")
        preview = command if shell else state.get("title")
        if shell and not show:
            preview = ""
        if previous is None:
            self.number += 1
            previous = {"cycle": f"OpenCode #{self.number}"}
            if key:
                self.items[key] = previous
            self.trace.append(previous)
        previous.update(action=_short(tool), status="success" if status == "completed" else status,
                        preview=_short(preview))
        if status in ("completed", "error"):
            if shell and len(command) <= 64 and _PRINT_ONLY.fullmatch(command):
                signature = b"literal-print"
            elif inp:
                payload = [tool, inp, status, state.get("output"), state.get("error")]
                signature = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).digest()
            else:
                signature = None
            self.repeats = self.repeats + 1 if signature and signature == self.last else 1
            self.last = signature
        return True

    def feed(self, line):
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            return False
        if not isinstance(event, dict):
            return False
        kind = event.get("type")
        part = event.get("part")
        part = part if isinstance(part, dict) else {}
        if kind == "tool_use":
            return self._tool(part)
        if kind == "text":
            text = str(part.get("text") or "")
            if text.strip():
                self.last, self.repeats = None, 0
            self.current.append(text)
        elif kind in ("step_start", "step_finish"):
            self._finish_step()
            if kind == "step_finish":
                tok = part.get("tokens")
                if isinstance(tok, dict):
                    with contextlib.suppress(ValueError, TypeError, OverflowError):
                        self.tokens_in += int(tok.get("input") or 0)
                        self.tokens_out += int(tok.get("output") or 0) + int(tok.get("reasoning") or 0)
        elif kind == "error":
            err = event.get("error") or part.get("error") or event
            if isinstance(err, dict):
                data = err.get("data") if isinstance(err.get("data"), dict) else err
                err = data.get("message") or err.get("message") or "ошибка OpenCode"
            self.error = _scrub_secrets(str(err))[:500]
        return False

    def result(self, stderr, rc):
        self._finish_step()
        if self.tokens_in or self.tokens_out:
            self.owner._remember_provider_usage("opencode", self.model, {
                "input_tokens": self.tokens_in, "output_tokens": self.tokens_out,
                "total_tokens": self.tokens_in + self.tokens_out,
            })
        if self.answer and not self.error and rc == 0:
            return _scrub_secrets(self.answer)
        detail = self.error or _scrub_secrets(re.sub(r"\x1b\[[0-9;]*m", "", stderr or "").strip())[:500]
        raise RuntimeError(f"OpenCode exit {rc}: {detail or 'пустой ответ'}")

    async def stream(self, proc, prompt, on_step):
        async def send():
            try:
                proc.stdin.write(prompt)
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                proc.stdin.close()

        async def read_errors():
            buf = bytearray()
            while chunk := await proc.stderr.read(16384):
                if len(buf) < 65536:
                    buf.extend(chunk)
            return buf.decode("utf-8", "replace")

        async def read_events():
            skipping = False
            while True:
                try:
                    line = await proc.stdout.readuntil(b"\n")
                except asyncio.LimitOverrunError as exc:
                    await proc.stdout.readexactly(exc.consumed)
                    skipping = True
                    continue
                except asyncio.IncompleteReadError as exc:
                    if not exc.partial:
                        break
                    line = exc.partial
                if skipping:
                    skipping = False
                    self.last, self.repeats = None, 0
                    self.trace.append({"cycle": "OpenCode", "action": "Крупное событие пропущено",
                                       "status": "skipped", "preview": ""})
                    continue
                if not self.feed(line):
                    continue
                if on_step and self.owner.config.get("show_agent_log", True):
                    with contextlib.suppress(Exception):
                        await on_step([dict(item) for item in self.trace])
                if self.repeats >= _REPEAT_LIMIT:
                    raise RuntimeError(
                        f"OpenCode остановлен: {_REPEAT_LIMIT} повторов без прогресса подряд. "
                        "Уточните задачу или выберите другую модель."
                    )

        tasks = [asyncio.create_task(coro()) for coro in (send, read_errors, read_events)]
        try:
            _, stderr, _ = await asyncio.gather(*tasks)
            rc = await proc.wait()
            return self.result(stderr, rc)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
