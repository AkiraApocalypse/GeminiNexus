"""Пути модуля без жёстко заданных каталогов."""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path
from typing import List, Mapping


def classify_environment(os_name: str, platform: str, env: Mapping[str, str],
                         proc_version: str = "", userland_marker: bool = False) -> str:
    if os_name == "nt" or platform == "win32":
        return "windows"
    if platform == "darwin":
        return "macos"
    release = proc_version.partition("(")[0]
    if (env.get("WSL_DISTRO_NAME") or env.get("WSL_INTEROP")
            or re.search(r"\b(?:microsoft|wsl2?)\b", release, re.I)):
        return "wsl"
    if (userland_marker or env.get("USERLAND_PREFIX") or env.get("USERLAND")
            or env.get("ANDROID_ROOT", "").rstrip("/") == "/system"):
        return "userland"
    for key in ("HOME", "PREFIX", "PATH"):
        for path in env.get(key, "").lower().split(":"):
            if (path.startswith("/support/") or "tech.ula" in path.split("/")
                    or ("/userland/" in path and not path.startswith("/home/userland/"))):
                return "userland"
    return "linux"


def detect_environment() -> str:
    version, marker = "", False
    if os.name != "nt" and sys.platform.startswith("linux"):
        try:
            with open("/proc/version", encoding="utf-8", errors="replace") as source:
                version = source.readline(4096)
        except OSError:
            pass
        marker = os.path.isfile("/etc/userland-release") or os.path.isdir("/support")
    return classify_environment(os.name, sys.platform, os.environ, version, marker)


def heroku_root() -> Path:
    for env_key in ("GEMINI_NEXUS_ROOT", "HEROKU_ROOT"):
        val = str(os.environ.get(env_key) or "").strip()
        if val:
            return Path(val).expanduser().resolve()
    file_path = Path(__file__)
    if file_path.is_file():
        pkg_parent = file_path.resolve().parent.parent
        if pkg_parent.is_dir():
            return pkg_parent
    heroku_mod = sys.modules.get("heroku") or sys.modules.get("hikka")
    heroku_file = getattr(heroku_mod, "__file__", None) if heroku_mod else None
    if heroku_file and Path(heroku_file).is_file():
        heroku_parent = Path(heroku_file).resolve().parent.parent
        if heroku_parent.is_dir():
            return heroku_parent
    return Path.cwd().resolve()


def home_dir() -> Path:
    return Path.home().resolve()


def python_bin() -> str:
    return sys.executable or shutil.which("python3") or "python3"


def venv_bin_dir() -> Path:
    if sys.executable:
        return Path(sys.executable).resolve().parent
    return heroku_root() / "venv" / "bin"


def local_bin_dir() -> Path:
    return home_dir() / ".local" / "bin"


def agy_bin_path() -> str:
    env_bin = str(os.environ.get("AGY_PATH") or "").strip()
    if env_bin:
        return env_bin
    found = shutil.which("agy")
    if found:
        return found
    candidate = local_bin_dir() / "agy"
    return str(candidate)


def claude_bin_path() -> str:
    env_bin = str(os.environ.get("CLAUDE_PATH") or "").strip()
    if env_bin:
        return env_bin
    found = shutil.which("claude")
    if found:
        return found
    candidate = local_bin_dir() / "claude"
    if candidate.is_file():
        return str(candidate)
    return "claude"


def codex_bin_path() -> str:
    env_bin = str(os.environ.get("CODEX_PATH") or "").strip()
    if env_bin:
        return env_bin
    found = shutil.which("codex")
    if found:
        return found
    codex_dir_bin = home_dir() / ".local" / "share" / "codexcli" / "codex" / "bin" / "codex"
    if codex_dir_bin.is_file():
        return str(codex_dir_bin)
    candidate = local_bin_dir() / "codex"
    if candidate.is_file():
        return str(candidate)
    return "codex"


def ai_skills_file() -> Path:
    return heroku_root() / "AI_SKILLS.md"


def mcp_server_file() -> Path:
    return heroku_root() / "tg_mcp_server.py"


def mcp_tools_json_file() -> Path:
    return heroku_root() / "telegram_mcp_tools.json"


def mcp_tools_json_candidates(module_file: str | None = None) -> List[Path]:
    candidates: List[Path] = []
    if module_file:
        try:
            mp = Path(module_file).resolve()
            candidates.append(mp.parent / "telegram_mcp_tools.json")
            candidates.append(mp.parent.parent / "telegram_mcp_tools.json")
        except Exception:
            pass
    root = heroku_root()
    candidates.extend([
        root / "telegram_mcp_tools.json",
        root / "loaded_modules" / "telegram_mcp_tools.json",
        home_dir() / "telegram_mcp_tools.json",
    ])
    unique: List[Path] = []
    seen = set()
    for p in candidates:
        key = str(p)
        if key not in seen:
            seen.add(key)
            unique.append(p)
    return unique


def mcp_config_file() -> Path:
    return home_dir() / ".gemini" / "config" / "mcp_config.json"


def antigravity_cli_dir() -> Path:
    return home_dir() / ".gemini" / "antigravity-cli"


ANTIGRAVITY_TOKEN_NAMES = ("antigravity-oauth-token", "antigravity-oauth-token-unified")


def freshest_token_file(directory) -> Path:
    base = Path(directory)
    found = []
    for rank, name in enumerate(ANTIGRAVITY_TOKEN_NAMES):
        try:
            info = (base / name).stat()
        except OSError:
            continue
        if (base / name).is_file() and info.st_size > 0:
            found.append((info.st_mtime_ns, rank, base / name))
    return max(found)[2] if found else base / ANTIGRAVITY_TOKEN_NAMES[0]


def antigravity_token_file() -> Path:
    return freshest_token_file(antigravity_cli_dir())


def antigravity_pool_dir() -> Path:
    return home_dir() / ".gemini" / "antigravity-pool"


def cli_subs_pool_dir() -> Path:
    return home_dir() / ".gemini" / "cli-subs-pool"


def antigravity_brain_dir() -> Path:
    return antigravity_cli_dir() / "brain"


def antigravity_session_dir(session_id: str) -> Path:
    safe_id = os.path.basename(str(session_id or "").strip()) or "default"
    return antigravity_brain_dir() / safe_id


def antigravity_transcript_file(conv_id: str) -> Path:
    return antigravity_session_dir(conv_id) / ".system_generated" / "logs" / "transcript.jsonl"


def media_output_dir() -> Path:
    return home_dir() / "gemini_media"


def themes_db_file() -> Path:
    return heroku_root() / "gemini_themes.db"


def history_db_file() -> Path:
    return heroku_root() / "gemini_history.db"


def _has_embedding_model(directory: Path) -> bool:
    model = directory / "model.onnx"
    try:
        return model.is_file() and model.stat().st_size > 10 * 1024 * 1024
    except OSError:
        return False


def embedding_models_dir() -> Path:
    shared = home_dir() / ".cache" / "gemininexus" / "embedding_onnx"
    legacy = heroku_root() / "skills_data" / "models" / "embedding_onnx"
    if _has_embedding_model(shared):
        return shared
    if _has_embedding_model(legacy):
        try:
            shared.mkdir(parents=True, exist_ok=True)
            for name in ("tokenizer.json", "model.onnx"):
                src = legacy / name
                if src.is_file():
                    tmp = shared / f".{name}.{os.getpid()}.tmp"
                    shutil.copyfile(src, tmp)
                    os.replace(tmp, shared / name)
            return shared
        except OSError:
            return legacy
    return shared


def custom_mcp_tools_dir() -> Path:
    return heroku_root() / "custom_mcp_tools"


def build_cli_path_env(existing_path: str | None = None) -> str:
    home = home_dir()
    codex_bin_dir = home / ".local" / "share" / "codexcli" / "codex" / "bin"
    parts = [
        str(local_bin_dir()),
        str(venv_bin_dir()),
    ]
    if codex_bin_dir.is_dir():
        parts.append(str(codex_bin_dir))
    inherited = (existing_path or os.environ.get("PATH") or os.defpath).split(os.pathsep)
    user_bins = [str(home / folder / "bin") for folder in (".opencode", ".bun", ".npm-global")]
    prefix = os.environ.get("npm_config_prefix") or os.environ.get("NPM_CONFIG_PREFIX")
    if prefix and os.path.isabs(prefix) and os.pathsep not in prefix:
        user_bins.append(prefix if os.pathsep == ";" else os.path.join(prefix, "bin"))
    if os.pathsep == ";":
        parts.extend(inherited)
        if os.environ.get("APPDATA"):
            parts.append(os.path.join(os.environ["APPDATA"], "npm"))
        parts.extend(user_bins)
        parts.append(str(home / "scoop" / "shims"))
        if os.environ.get("ProgramFiles"):
            parts.append(os.path.join(os.environ["ProgramFiles"], "nodejs"))
    else:
        parts.extend(user_bins)
        parts.extend(inherited)
    out: List[str] = []
    seen = set()
    for chunk in parts:
        entry = chunk.strip()
        key = os.path.normcase(entry)
        if entry and key not in seen:
            seen.add(key)
            out.append(entry)
    return os.pathsep.join(out)


def find_npm() -> str:
    search = build_cli_path_env()
    if os.pathsep == ";":
        return shutil.which("npm.cmd", path=search) or shutil.which("npm", path=search) or ""
    npm = shutil.which("npm", path=search) or ""
    if npm.startswith("/mnt/") and os.path.isfile(npm + ".cmd") and detect_environment() == "wsl":
        native = [p for p in search.split(":") if not re.match(r"^/mnt/[a-zA-Z]/", p)]
        return shutil.which("npm", path=":".join(native)) or ""
    return npm


_WHISPER_MODELS = ("ggml-small.bin", "ggml-base.bin", "ggml-tiny.bin", "ggml-small-q5_1.bin", "ggml-base-q5_1.bin")


def whisper_cpp() -> tuple:
    dirs = [os.environ.get("WHISPER_CPP_DIR") or ""]
    home = Path.home()
    dirs += [str(home / "whisper.cpp"), str(home / "whisper"), "/opt/whisper.cpp", "/opt/whisper"]
    dirs = [d for d in dirs if d and os.path.isdir(d)]
    binary = ""
    for d in dirs:
        for rel in ("build/bin/whisper-cli", "bin/whisper-cli", "whisper-cli"):
            cand = os.path.join(d, rel)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                binary = cand
                break
        if binary:
            break
    binary = binary or shutil.which("whisper-cli") or ""
    if not binary:
        return "", ""
    env_model = os.environ.get("WHISPER_MODEL") or ""
    if env_model and os.path.isfile(env_model):
        return binary, env_model
    model_dirs = [os.path.join(d, "models") for d in dirs]
    model_dirs.append(os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(binary))), "models"))
    for name in _WHISPER_MODELS:
        for md in model_dirs:
            cand = os.path.join(md, name)
            if os.path.isfile(cand) and os.path.getsize(cand) > 10 * 2**20:
                return binary, cand
    return "", ""
