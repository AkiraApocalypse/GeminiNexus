"""Урезанный eval: скрипт из вызовов обычных действий моста, без файлов, импортов и сети."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Awaitable, Callable, Optional

from . import eval_worker as W

MAX_CODE = 12000
TRACE_CAP = 300
TEXT_CAP = 6000
DATA_CAP = 600_000
ARGS_CAP = 200_000

BLOCKED_ACTIONS = frozenset({
    "telegram_script", "telegram_eval", "telegram_smart_flow", "telegram_agent_context_clear",
    "telegram_agent_context_prune", "telegram_agent_session_new", "telegram_agent_session_use",
    "session.script.run", "session.command.eval", "session.flow.run",
})

LITE_CORE_SRC = r'''
import ast

MAX_SOURCE = 12000
MAX_DEPTH = 90


class ScriptError(Exception):
    pass


EXCEPTIONS = ("Exception ValueError TypeError KeyError IndexError RuntimeError StopIteration ArithmeticError "
              "ZeroDivisionError OverflowError AttributeError LookupError PermissionError").split()
BUILTIN_NAMES = frozenset(("abs all any bool chr dict divmod enumerate filter float frozenset int isinstance iter len "
                           "list map max min next ord pow print range repr reversed round set slice sorted str sum "
                           "tuple zip").split() + EXCEPTIONS)
GLOBAL_NAMES = frozenset("tg chat_id re json math datetime timedelta timezone Counter defaultdict".split())

ATTRS = frozenset((
    "capitalize casefold center count endswith expandtabs find index isalnum isalpha isascii isdecimal isdigit "
    "isidentifier islower isnumeric isprintable isspace istitle isupper join ljust lower lstrip maketrans partition "
    "removeprefix removesuffix replace rfind rindex rjust rpartition rsplit rstrip split splitlines startswith strip "
    "swapcase title translate upper zfill "
    "append clear copy extend insert pop remove reverse sort fromkeys get items keys popitem setdefault update values "
    "add difference difference_update discard intersection intersection_update isdisjoint issubset issuperset "
    "symmetric_difference symmetric_difference_update union is_integer bit_length "
    "fromtimestamp fromisoformat strptime now utc isoformat strftime timestamp year month day hour minute second "
    "microsecond weekday isoweekday date time astimezone total_seconds days seconds "
    "compile match search fullmatch findall finditer sub subn escape IGNORECASE I MULTILINE M DOTALL S VERBOSE X "
    "ASCII A group groups groupdict start end span lastindex lastgroup pattern flags loads dumps "
    "ceil floor sqrt log log2 log10 exp sin cos tan atan atan2 hypot fabs fsum gcd lcm isfinite isnan isinf trunc pi e "
    "tau inf nan most_common elements subtract total"
).split())

ALLOWED = frozenset((
    "Module Expr Assign AugAssign AnnAssign For While If Return Break Continue Pass Raise Try ExceptHandler Assert "
    "Delete FunctionDef Lambda arguments arg keyword BoolOp NamedExpr BinOp UnaryOp IfExp Dict Set ListComp SetComp "
    "DictComp GeneratorExp comprehension Compare Call FormattedValue JoinedStr Constant Attribute Subscript Starred "
    "Name List Tuple Slice Load Store Del And Or Add Sub Mult Div FloorDiv Mod Pow LShift RShift BitOr BitXor BitAnd "
    "Invert Not UAdd USub Eq NotEq Lt LtE Gt GtE Is IsNot In NotIn"
).split())

HINTS = {
    "Import": "import is not available: re, json, math, datetime, timedelta, timezone, Counter and defaultdict are "
              "already there, Telegram is tg('<action>', ...)",
    "ImportFrom": "import is not available: re, json, math, datetime, timedelta, timezone, Counter and defaultdict are "
                  "already there, Telegram is tg('<action>', ...)",
    "ClassDef": "class is not available: use dicts and functions",
    "With": "with is not available: a script has no files and no network",
    "AsyncWith": "async is not available: tg(...) is an ordinary call that waits for its answer",
    "AsyncFor": "async is not available: tg(...) is an ordinary call that waits for its answer",
    "AsyncFunctionDef": "async is not available: tg(...) is an ordinary call that waits for its answer",
    "Await": "await is not available: tg(...) is an ordinary call that waits for its answer",
    "Global": "global is not available: keep values in variables of the script",
    "Nonlocal": "nonlocal is not available: keep values in variables of the script",
    "Yield": "generators are not available: build a list instead",
    "YieldFrom": "generators are not available: build a list instead",
    "Match": "match is not available: use if / elif",
    "TryStar": "except* is not available: use except",
}


def fail(message, node=None):
    line = getattr(node, "lineno", None) or 1
    raise ScriptError(f"{message} (line {line})")


def check(source):
    if not isinstance(source, str):
        raise ScriptError("the script must be text")
    if len(source) > MAX_SOURCE:
        raise ScriptError(f"the script is longer than {MAX_SOURCE} characters")
    if "\x00" in source:
        raise ScriptError("the script contains a null character")
    try:
        tree = ast.parse(source, "<script>", "exec")
    except SyntaxError as exc:
        raise ScriptError(f"SyntaxError: {exc.msg} (line {exc.lineno or 1})") from None
    except (RecursionError, MemoryError, ValueError, OverflowError):
        raise ScriptError("the script is nested too deeply or can not be read") from None
    bound = set()
    loads = []
    stack = [(tree, 0)]
    while stack:
        node, depth = stack.pop()
        kind = type(node).__name__
        if depth > MAX_DEPTH:
            fail("the script is nested too deeply", node)
        if kind not in ALLOWED:
            fail(HINTS.get(kind) or f"{kind} is not available in a script", node)
        if kind == "Name":
            if node.id.startswith("_"):
                fail("names starting with an underscore are not available", node)
            if type(node.ctx).__name__ == "Load":
                loads.append((node.id, node))
            else:
                bound.add(node.id)
        elif kind == "Attribute":
            if node.attr.startswith("_"):
                fail("attributes starting with an underscore are not available", node)
            if node.attr in ("format", "format_map"):
                fail("str.format is not available: use an f-string, f\"{value}\"", node)
            if node.attr not in ATTRS:
                fail(f"attribute '{node.attr}' is not available in a script", node)
            if type(node.ctx).__name__ != "Load":
                fail("attributes can be read in a script, not assigned or deleted", node)
        elif kind == "arg":
            if node.arg.startswith("_"):
                fail("names starting with an underscore are not available", node)
            bound.add(node.arg)
        elif kind == "keyword":
            if node.arg and node.arg.startswith("_"):
                fail("names starting with an underscore are not available", node)
        elif kind == "FunctionDef":
            if node.name.startswith("_"):
                fail("names starting with an underscore are not available", node)
            if node.decorator_list:
                fail("decorators are not available", node)
            bound.add(node.name)
        elif kind == "ExceptHandler":
            if node.type is None:
                fail("a bare except is not available: name the error, except Exception", node)
            if node.name:
                if node.name.startswith("_"):
                    fail("names starting with an underscore are not available", node)
                bound.add(node.name)
        elif kind == "comprehension":
            if node.is_async:
                fail("async is not available: tg(...) is an ordinary call that waits for its answer", node)
        for child in ast.iter_child_nodes(node):
            stack.append((child, depth + 1))
    known = bound | GLOBAL_NAMES | BUILTIN_NAMES
    for name, node in loads:
        if name not in known:
            fail(f"name '{name}' is not defined: a script has no files, no network and no Telegram client, only "
                 "tg('<action>', ...), print, re, json, math, datetime, timedelta, timezone, Counter, defaultdict "
                 "and the plain builtins", node)
    wrapper = ast.parse("def lite_main():\n    pass\n", "<script>").body[0]
    wrapper.body = tree.body or [ast.Pass()]
    module = ast.Module(body=[wrapper], type_ignores=[])
    ast.fix_missing_locations(module)
    return module
'''

_PRELUDE = r'''
import sys
sys.path[:] = [p for p in sys.path if p not in ("", ".")]
import base64, collections, contextlib, datetime, json, math, os, re, socket, struct, time, traceback

MAX_FRAME = 48 * 1024 * 1024
OUT_LIMIT = 32000
RESULT_LIMIT = 20000
'''

_MAIN = r'''

SOCK = None
_dumps = json.dumps
_loads = json.loads
_pack = struct.pack
_unpack = struct.unpack


def read_exact(size):
    buf = bytearray()
    while len(buf) < size:
        chunk = SOCK.recv(min(65536, size - len(buf)))
        if not chunk:
            raise SystemExit("eval-lite: the userbot closed the connection")
        buf += chunk
    return bytes(buf)


def read_frame():
    (size,) = _unpack(">I", read_exact(4))
    if size > MAX_FRAME:
        raise SystemExit("eval-lite: frame too large")
    return _loads(read_exact(size).decode("utf-8"))


def send_frame(msg):
    body = _dumps(msg, ensure_ascii=False, default=str).encode("utf-8")
    if len(body) > MAX_FRAME:
        raise ValueError("the request is too large")
    SOCK.sendall(_pack(">I", len(body)) + body)


def dec(value):
    if not isinstance(value, dict):
        return value
    if "j" in value:
        return value["j"]
    if "b" in value:
        return base64.b64decode(value["b"])
    if "l" in value:
        return [dec(v) for v in value["l"]]
    if "d" in value:
        return {k: dec(v) for k, v in value["d"].items()}
    return None


CALLS = [0]


def call_tool(name, args):
    CALLS[0] += 1
    mid = CALLS[0]
    send_frame({"op": "tool", "id": mid, "name": name, "args": args})
    while True:
        msg = read_frame()
        if msg.get("id") == mid:
            break
    err = msg.get("err")
    if err:
        text = str(err.get("msg") or "")
        if err.get("type") == "PermissionError":
            raise PermissionError(text)
        raise RuntimeError(f"{err.get('type')}: {text}")
    return dec(msg.get("res"))


def tg(action, arguments=None, /, **args):
    if not isinstance(action, str) or not action.strip():
        raise TypeError("tg(): the first argument is the action name, a string")
    payload = {}
    if arguments is not None:
        if not isinstance(arguments, dict):
            raise TypeError("tg(): the second argument is a dict of arguments")
        payload.update(arguments)
    payload.update(args)
    return call_tool(action, payload)


def describe(exc):
    lines = []
    tb = exc.__traceback__
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == "<script>":
            lines.append(tb.tb_lineno)
        tb = tb.tb_next
    text = f"{type(exc).__name__}: {str(exc)[:600]}"
    if lines and "(line " not in text:
        text += f" (line {lines[-1]})"
    return text, [f"line {n}" for n in lines[-6:]]


LITE_IMPORTS = frozenset(("time", "_strptime", "_datetime", "datetime", "locale", "_locale"))


def make_scope(start, out):
    import builtins
    chunks, state = out

    def lite_print(*values, sep=" ", end="\n", file=None, flush=False):
        text = (" " if sep is None else str(sep)).join(str(v) for v in values) + ("\n" if end is None else str(end))
        left = max(0, OUT_LIMIT - state[0])
        state[1] = state[1] or len(text) > left
        if left:
            chunks.append(text[:left])
            state[0] += min(len(text), left)

    real_import = builtins.__import__

    def lite_import(name, globals=None, locals=None, fromlist=(), level=0):
        if level != 0 or name not in LITE_IMPORTS or name not in sys.modules:
            raise ImportError("imports are not available in a script")
        return real_import(name, globals, locals, fromlist, level)

    allowed = {n: getattr(builtins, n) for n in BUILTIN_NAMES if n != "print" and hasattr(builtins, n)}
    allowed["print"] = lite_print
    allowed["__import__"] = lite_import
    return {
        "__builtins__": allowed, "tg": tg, "chat_id": start.get("chat_id"), "re": re, "json": json, "math": math,
        "datetime": datetime.datetime, "timedelta": datetime.timedelta, "timezone": datetime.timezone,
        "Counter": collections.Counter, "defaultdict": collections.defaultdict,
    }


def result_text(value):
    if value is None:
        return None
    try:
        text = _dumps(value, default=str, ensure_ascii=False)
    except (TypeError, ValueError, RecursionError):
        text = repr(value)
    return text[:RESULT_LIMIT]


def main():
    global SOCK
    SOCK = socket.socket(fileno=int(os.environ.pop("GNX_EVAL_FD")))
    SOCK.settimeout(None)
    start = read_frame()
    set_limits(start)
    with contextlib.suppress(Exception):
        import _strptime  # noqa: F401
    require_seccomp()
    install_hook(start)
    chunks, state = [], [0, False]
    result, error, trace = None, None, []
    try:
        tree = check(start.get("source"))
        code = compile(tree, "<script>", "exec")
        scope = make_scope(start, (chunks, state))
        exec(code, scope)
        result = result_text(scope["lite_main"]())
    except ScriptError as exc:
        error = f"ScriptError: {exc}"
    except Exception as exc:
        error, trace = describe(exc)
    send_frame({"op": "done", "result": result, "error": error, "trace": trace, "stdout": "".join(chunks),
                "stdout_truncated": state[1]})


main()
'''


def _hardening() -> str:
    src = W.WORKER_SRC
    return src[src.index("def install_seccomp():"):src.index("class Unavailable:")]


LITE_WORKER_SRC = _PRELUDE + LITE_CORE_SRC + "\n\n" + _hardening() + _MAIN


def load_core() -> dict:
    namespace: dict = {"__name__": "gnx_eval_lite_core"}
    exec(compile(LITE_CORE_SRC, "<eval-lite-core>", "exec"), namespace)
    return namespace


def child_command(python: str = "") -> list:
    return [python or sys.executable or "python3", "-I", "-c", LITE_WORKER_SRC]


Invoke = Callable[[str, dict], Awaitable[dict]]


class Gate:

    def __init__(self, invoke: Invoke, *, canonical: Optional[Callable[[str], str]] = None,
                 effect_of: Optional[Callable[[str], str]] = None, max_calls: int = 300, max_changes: int = 100,
                 call_timeout: float = 900.0):
        self._invoke = invoke
        self._canonical = canonical or (lambda name: str(name).strip().lower())
        self._effect_of = effect_of or (lambda name: "execute")
        self.max_calls, self.max_changes, self.call_timeout = max_calls, max_changes, call_timeout
        self.calls = 0
        self.changes = 0
        self.declined = False
        self.trace: list = []
        self.clock: Optional[W.Clock] = None

    def _refuse(self, key: str, why: str):
        self.trace.append({"action": key, "ok": False})
        raise W.Denied(why)

    @staticmethod
    def _failure(action: str, code: str, message: str, effect: str = "") -> dict:
        return {"ok": False, "status": "error", "error": {"code": code, "message": message}, "data": None,
                "result_text": message, "effect": effect, "action": action}

    def _slim(self, obs, action: str, effect: str) -> dict:
        if not isinstance(obs, dict):
            obs = self._failure(action, "BAD_ANSWER", "the bridge answered with something that is not an observation",
                                effect)
        text = obs.get("result_text")
        if not isinstance(text, str):
            text = obs.get("text") if isinstance(obs.get("text"), str) else ""
        data = obs.get("data")
        try:
            size = len(json.dumps(data, default=str, ensure_ascii=False))
        except (TypeError, ValueError, RecursionError):
            size = DATA_CAP + 1
        if size > DATA_CAP:
            data = {"truncated": True, "note": f"the answer carried {size // 1024} KB of data: narrow the request "
                                               "(smaller limit, filters) and call again"}
        return {"ok": obs.get("ok") is not False, "status": obs.get("status"), "error": obs.get("error"), "data": data,
                "text": text[:TEXT_CAP], "action": obs.get("action") or action, "effect": obs.get("effect") or effect}

    async def handle(self, msg: dict):
        name = msg.get("name")
        args = msg.get("args")
        if not isinstance(name, str) or not name.strip():
            raise W.Denied("tg(): the first argument is the action name, a string")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise W.Denied("tg(): the arguments are a dict")
        raw = name.strip().lower()
        key = str(self._canonical(name) or raw).strip().lower()
        if (key in BLOCKED_ACTIONS or raw in BLOCKED_ACTIONS or key.startswith("custom.") or raw.startswith("custom.")):
            self._refuse(key, f"'{name.strip()}' can not be called from a script: eval, scripts, flows, session "
                              "changes and custom tools are not available inside one")
        try:
            too_big = len(json.dumps(args, default=str, ensure_ascii=False)) > ARGS_CAP
        except (TypeError, ValueError, RecursionError):
            too_big = True
        if too_big:
            self._refuse(key, f"the arguments of tg('{name.strip()}') are too large")
        self.calls += 1
        if self.calls > self.max_calls:
            self._refuse(key, f"a script may make {self.max_calls} calls at most: split the work")
        try:
            effect = str(self._effect_of(key, dict(args)) or "execute")
        except TypeError:
            effect = str(self._effect_of(key) or "execute")
        if effect != "read":
            if self.declined:
                self._refuse(key, "the owner declined a change earlier in this script: no more changes in this run, "
                                  "report what was found and what was not done")
            self.changes += 1
            if self.changes > self.max_changes:
                self._refuse(key, f"a script may make {self.max_changes} changes at most: split the work")
        token = W.OWNER_CLOCK.set(self.clock)
        try:
            obs = await asyncio.wait_for(self._invoke(name.strip(), dict(args)), self.call_timeout)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            obs = self._failure(key, "CALL_TIMEOUT", f"the call did not finish in {int(self.call_timeout)} s", effect)
        except Exception as exc:
            obs = self._failure(key, "CALL_FAILED", f"{type(exc).__name__}: {str(exc)[:300]}", effect)
        finally:
            W.OWNER_CLOCK.reset(token)
        error = obs.get("error") if isinstance(obs, dict) else None
        if isinstance(error, dict) and error.get("code") == "CONFIRMATION_DENIED":
            self.declined = True
        slim = self._slim(obs, key, effect)
        self.trace.append({"action": key, "ok": slim["ok"]})
        return slim


async def run_script(code: str, gate: Gate, *, timeout: float, workspace: str, chat_id=0,
                     start_extra: Optional[dict] = None, wrap: Optional[Callable] = None) -> dict:
    start = {"source": code, "chat_id": chat_id, "workspace": workspace, "secret_name_re": "", "secret_dir_parts": [],
             "deny_roots": [], "mem_mb": 512, "cpu_s": int(timeout) + 10}
    start.update(start_extra or {})
    cmd, env = child_command(), W.child_env()
    if wrap is not None:
        cmd, env = wrap(cmd, env)
    clock = W.Clock(timeout + 5)
    gate.clock = clock
    try:
        outcome = await W.run(cmd=cmd, env=env, start=start, handlers={"tool": gate.handle}, timeout=timeout + 5,
                              cwd=workspace, clock=clock)
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        outcome = {"error": f"the script runner failed: {type(exc).__name__}: {str(exc)[:300]}", "timed_out": False}
    outcome = dict(outcome or {})
    outcome.setdefault("timed_out", False)
    outcome["calls"] = list(gate.trace)
    return outcome
