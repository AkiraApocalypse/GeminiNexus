"""Мост: значения внутри telegram_smart_flow - прошлые результаты, шаблоны и условия."""

from __future__ import annotations

import contextlib
import json
import re

try:
    import re._parser as _sre_parse
except ImportError:
    import sre_parse as _sre_parse

_FLOW_REGEX_MAX_PAT = 256
_FLOW_REGEX_MAX_TEXT = 16384
_FLOW_REGEX_MAX_FINITE_REPEAT = 100
_FLOW_REGEX_MAX_UNBOUNDED_REPEATS = 4
_REPEAT_OPS = frozenset(
    op for op in (
        getattr(_sre_parse, "MAX_REPEAT", None),
        getattr(_sre_parse, "MIN_REPEAT", None),
        getattr(_sre_parse, "POSSESSIVE_REPEAT", None),
    )
    if op is not None
)
_BACKREF_OPS = frozenset(
    op for op in (
        getattr(_sre_parse, "GROUPREF", None),
        getattr(_sre_parse, "GROUPREF_EXISTS", None),
        getattr(_sre_parse, "GROUPREF_IGNORE", None),
    )
    if op is not None
)


def _is_safe_flow_regex(pattern: str) -> bool:
    if not pattern or len(pattern) > _FLOW_REGEX_MAX_PAT:
        return False
    try:
        parsed = _sre_parse.parse(pattern, flags=re.IGNORECASE | re.DOTALL)
    except (re.error, TypeError, ValueError, OverflowError):
        return False
    unbounded = 0

    def _walk(nodes, in_repeat: bool) -> bool:
        nonlocal unbounded
        for op, av in nodes:
            if op in _BACKREF_OPS:
                return False
            if op in _REPEAT_OPS:
                if in_repeat:
                    return False
                _lo, hi, sub = av
                if hi == _sre_parse.MAXREPEAT:
                    unbounded += 1
                    if unbounded > _FLOW_REGEX_MAX_UNBOUNDED_REPEATS:
                        return False
                elif hi > _FLOW_REGEX_MAX_FINITE_REPEAT:
                    return False
                if not _walk(sub, True):
                    return False
            elif op == _sre_parse.SUBPATTERN:
                if not _walk(av[3], in_repeat):
                    return False
            elif op == _sre_parse.BRANCH:
                if in_repeat:
                    return False
                for branch in av[1]:
                    if not _walk(branch, in_repeat):
                        return False
            elif op in (_sre_parse.ASSERT, _sre_parse.ASSERT_NOT):
                if not _walk(av[1], in_repeat):
                    return False
        return True

    return _walk(parsed, False)


def split_path(path: str) -> list[str]:
    raw = str(path or "").strip()
    if not raw:
        return []
    parts = []
    for chunk in raw.split("."):
        if chunk == "":
            continue
        cursor = 0
        for match in re.finditer(
            r"([^\[\]]+)|\[(\d+|[\"'][^\"']+[\"'])\]", chunk
        ):
            if match.start() > cursor:
                extra = chunk[cursor : match.start()].strip()
                if extra:
                    parts.append(extra)
            token = (
                match.group(1) if match.group(1) is not None else match.group(2)
            )
            token = str(token or "").strip()
            if (token.startswith("'") and token.endswith("'")) or (
                token.startswith('"') and token.endswith('"')
            ):
                token = token[1:-1]
            if token:
                parts.append(token)
            cursor = match.end()
        if cursor < len(chunk):
            tail = chunk[cursor:].strip()
            if tail:
                parts.append(tail)
    return parts


class FlowValues:

    def __init__(self, context: dict, truncate):
        self.context = context
        self.truncate = truncate

    def get(self, path, default=None):
        if not path:
            return default
        cur = self.context
        for part in split_path(str(path)):
            if part == "":
                continue
            if isinstance(cur, dict):
                cur = cur.get(part, default)
            elif isinstance(cur, list) and part.isdigit():
                index = int(part)
                cur = cur[index] if 0 <= index < len(cur) else default
            else:
                return default
        return cur if cur is not None else default

    def render(self, value):
        if isinstance(value, str):

            def _sub(match):
                ref = (match.group(1) or "").strip()
                resolved = self.get(ref, "")
                if isinstance(resolved, (dict, list)):
                    return json.dumps(resolved, ensure_ascii=False)
                return str(resolved)

            return re.sub(r"\{\{\s*([^}]+)\s*\}\}", _sub, value)
        if isinstance(value, dict):
            return {key: self.render(item) for key, item in value.items()}
        if isinstance(value, list):
            return [self.render(item) for item in value]
        return value

    def check(self, cond) -> bool:
        if not isinstance(cond, dict):
            return True
        left = self.get(cond.get("path"), None)
        if "exists" in cond:
            return (left is not None) == bool(cond.get("exists"))
        if "eq" in cond:
            return str(left) == str(self.render(cond.get("eq")))
        if "ne" in cond:
            return str(left) != str(self.render(cond.get("ne")))
        if "contains" in cond:
            needle = str(self.render(cond.get("contains"))).lower()
            return needle in str(left).lower()
        if "not_contains" in cond:
            needle = str(self.render(cond.get("not_contains"))).lower()
            return needle not in str(left).lower()
        if "regex" in cond or "matches" in cond:
            pattern = str(self.render(cond.get("regex", cond.get("matches"))))
            raw_left = str(left)
            if len(raw_left) > _FLOW_REGEX_MAX_TEXT or not _is_safe_flow_regex(pattern):
                return False
            try:
                return bool(
                    re.search(pattern, raw_left, flags=re.IGNORECASE | re.DOTALL)
                )
            except (re.error, TypeError, ValueError, OverflowError):
                return False
        for op_name, operator in (
            ("gt", lambda a, b: a > b),
            ("gte", lambda a, b: a >= b),
            ("lt", lambda a, b: a < b),
            ("lte", lambda a, b: a <= b),
        ):
            if op_name in cond:
                with contextlib.suppress(Exception):
                    return bool(
                        operator(
                            float(left), float(self.render(cond.get(op_name)))
                        )
                    )
                return False
        return True

    def compact(self, value, *, depth: int = 0):
        if isinstance(value, dict):
            compact = {}
            preferred = (
                "ok",
                "status",
                "data",
                "effect",
                "action",
                "target",
                "query",
                "error",
                "observed_at",
                "elapsed_ms",
                "result_text",
                "raw_result_html",
            )
            for key in preferred:
                if key not in value:
                    continue
                item = value.get(key)
                if isinstance(item, str):
                    limit = 3200 if key == "result_text" else 1600
                    compact[key] = self.truncate(item, limit)
                elif isinstance(item, (bool, int, float)) or item is None:
                    compact[key] = item
                elif depth < 2:
                    compact[key] = self.compact(item, depth=depth + 1)
            if compact:
                return compact
            for key, item in list(value.items())[:8]:
                if isinstance(item, str):
                    compact[str(key)] = self.truncate(item, 600)
                elif isinstance(item, (bool, int, float)) or item is None:
                    compact[str(key)] = item
                elif depth < 2:
                    compact[str(key)] = self.compact(item, depth=depth + 1)
            return compact
        if isinstance(value, list):
            return [
                self.compact(item, depth=depth + 1) for item in value[:40]
            ]
        if isinstance(value, str):
            return self.truncate(value, 1400)
        return value
