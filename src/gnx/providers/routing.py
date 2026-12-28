"""Какому провайдеру что можно отдать: подготовка медиа и очистка ответов."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import os
import re
import tempfile
from typing import Any, Callable, List, Optional, Tuple

from gnx.proc_utils import SUBPROCESS_GROUP_KWARGS, communicate_or_kill
from gnx.media import ffinput as gnx_ffinput

OPENAI_COMPAT_OR_CLI_PROVIDERS = frozenset(
    {
        "openrouter",
        "openai",
        "deepseek",
        "huggingface",
        "anthropic",
        "qwen",
        "perplexity",
        "groq",
        "xai",
        "nvidia",
        "cohere",
        "custom",
        "agy",
        "claude_code",
        "opencode",
        "codex",
        "gh_copilot",
        "qwen_cli",
    }
)

CLI_PROVIDERS = frozenset(
    {
        "agy",
        "claude_code",
        "opencode",
        "codex",
        "gh_copilot",
        "qwen_cli",
    }
)

SAFETY_ERROR_MARKERS: Tuple[str, ...] = (
    "prohibited use",
    "sensitive words",
    "prompt could not be submitted",
    "safety",
    "blocked",
)

STOP_WORD_NOTICE = "⚠️ В тексте обнаружено стоп-слово, перефразируйте текст."


def is_safety_error_text(error: object) -> bool:
    msg = str(error or "").lower()
    return any(marker in msg for marker in SAFETY_ERROR_MARKERS)


def classify_google_api_error(err_text: str) -> str:
    low = str(err_text or "").lower()
    if any(tok in low for tok in ("quota", "exhausted", "429")):
        return "quota"
    if (
        any(
            tok in low
            for tok in (
                "permission_denied",
                "client application",
                "api key not valid",
                "api_key_invalid",
            )
        )
        and "model" not in low
    ):
        return "invalid_key"
    if any(tok in low for tok in ("500", "503", "internal", "unavailable", "timeout")):
        return "transient"
    return "other"


def max_tokens_for_resource_profile(resource_profile: object) -> Optional[int]:
    prof = str(resource_profile or "medium").lower()
    if prof == "off":
        return 1024
    if prof == "max":
        return 32768
    return None


def clean_model_response_text(text: str) -> str:
    cleaned = str(text or "").strip()
    cleaned = re.sub(r"^\[System Info:.*?\]\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^\[System info:.*?\]\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(
        r"^\[\d{2}\.\d{2}\.\d{4} \d{2}:\d{2}\]\s*(?:Gemini:|Model:|Ассистент:|AI:)?\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(
        r"^\[\d{2}:\d{2}\]\s*(?:Gemini:|Model:|Ассистент:|AI:)?\s*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    return cleaned


def build_retry_error_markup(
    chat_id: Any,
    base_message_id: Any,
    attempt: int,
    *,
    regeneration: bool,
    impersonation_mode: bool,
) -> Optional[list]:
    if impersonation_mode or not base_message_id:
        return None
    btn_action = "regen_att" if regeneration else "retry"
    is_regen_flag = "1" if regeneration else "0"
    return [
        [
            {
                "text": f"🔄 Повторить ({attempt + 1})",
                "data": f"gemini:{btn_action}:{chat_id}:{base_message_id}:{attempt + 1}",
            },
            {
                "text": "👁 Запрос",
                "data": f"gemini:shreq:{is_regen_flag}:{chat_id}:{base_message_id}:{attempt + 1}",
            },
        ]
    ]


async def build_openai_content_parts(
    current_turn_parts: list,
    request_text_for_display: str,
    *,
    extract_video_preview_fn: Optional[Callable[[bytes, str], Any]] = None,
) -> Any:
    content_list: List[dict] = []
    stripped_media_note: List[str] = []
    for part in current_turn_parts or ():
        if hasattr(part, "text") and part.text:
            content_list.append({"type": "text", "text": part.text})
        elif hasattr(part, "inline_data") and part.inline_data:
            mime = str(getattr(part.inline_data, "mime_type", "") or "")
            data = getattr(part.inline_data, "data", b"")
            if mime.startswith("image/"):
                b64_img = base64.b64encode(data).decode("utf-8")
                content_list.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{mime};base64,{b64_img}"},
                    }
                )
            elif mime.startswith("video/"):
                preview = None
                if extract_video_preview_fn is not None:
                    preview = await extract_video_preview_fn(data, ".mp4")
                if preview:
                    b64_preview = base64.b64encode(preview).decode("utf-8")
                    content_list.append(
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{b64_preview}"},
                        }
                    )
                    stripped_media_note.append("[кадр из видео]")
                else:
                    stripped_media_note.append("[видеофайл]")
            elif mime.startswith("audio/"):
                stripped_media_note.append("[аудиофайл]")
            else:
                stripped_media_note.append("[файл]")
    if stripped_media_note:
        note = "⚠️ Контекст медиа: " + ", ".join(stripped_media_note)
        if content_list and content_list[0].get("type") == "text":
            content_list[0]["text"] = note + "\n\n" + content_list[0]["text"]
        else:
            content_list.insert(0, {"type": "text", "text": note})
    return content_list if content_list else request_text_for_display


def _media_extension_for_mime(mime: str) -> str:
    if "png" in mime:
        return ".png"
    if "webp" in mime:
        return ".webp"
    if "gif" in mime:
        return ".gif"
    if "mp4" in mime or "video" in mime:
        return ".mp4"
    if "mp3" in mime or "audio" in mime or "ogg" in mime:
        return ".mp3"
    if "pdf" in mime:
        return ".pdf"
    return ".jpg"


def _media_fallback_label(mime: str) -> str:
    if mime.startswith("image/"):
        return "[изображение]"
    if mime.startswith("video/"):
        return "[видео]"
    if mime.startswith("audio/"):
        return "[аудио]"
    return "[файл]"


def _optimize_and_write_cli_temp_sync(
    data: bytes,
    mime: str,
    ext: str,
    image_module: Any = None,
    logger: Any = None,
) -> str:
    if mime.startswith("image/") and "gif" not in mime and image_module is not None:
        try:
            with image_module.open(io.BytesIO(data)) as im:
                max_dim = 1600
                w, h = im.size
                if max(w, h) > max_dim or len(data) > 500 * 1024:
                    if max(w, h) > max_dim:
                        ratio = max_dim / max(w, h)
                        new_w = max(1, int(w * ratio))
                        new_h = max(1, int(h * ratio))
                        im = im.resize((new_w, new_h), image_module.Resampling.LANCZOS)
                    if im.mode in ("RGBA", "P", "LA"):
                        im = im.convert("RGB")
                    buf = io.BytesIO()
                    im.save(buf, format="JPEG", quality=85, optimize=True)
                    data = buf.getvalue()
                    ext = ".jpg"
        except Exception as exc:
            if logger is not None:
                logger.debug("Failed to optimize CLI image: %s", exc)
    with tempfile.NamedTemporaryFile(
        suffix=ext, prefix="gemini_cli_media_", dir="/tmp", delete=False
    ) as tmp_f:
        tmp_f.write(data)
        tmp_path = tmp_f.name
    os.chmod(tmp_path, 0o600)
    return tmp_path


async def prepare_cli_media_and_prompt(
    current_turn_parts: list,
    request_text_for_display: str,
    *,
    extract_video_keyframes_fn: Optional[Callable[..., Any]] = None,
    image_module: Any = None,
    logger: Any = None,
    video_frames_only: bool = False,
    frames_only_over: int = 0,
) -> Tuple[str, List[str]]:
    prompt_text = " ".join(
        [
            (p.text if hasattr(p, "text") else str(p))
            for p in current_turn_parts
            if (hasattr(p, "text") and p.text) or isinstance(p, str)
        ]
    )
    media_labels: List[str] = []
    cli_media_files: List[str] = []
    seen_media_hashes = set()

    for part in current_turn_parts or ():
        if isinstance(part, str) or not getattr(part, "inline_data", None):
            continue
        mime = str(getattr(part.inline_data, "mime_type", "") or "")
        data = getattr(part.inline_data, "data", None)
        if not data:
            media_labels.append(_media_fallback_label(mime))
            continue
        import hashlib
        blob_key = await asyncio.to_thread(
            lambda m=mime.lower(), d=data: (m, hashlib.sha256(bytes(d)).hexdigest())
        )
        if blob_key in seen_media_hashes:
            continue
        seen_media_hashes.add(blob_key)
        ext = _media_extension_for_mime(mime)
        try:
            tmp_path = await asyncio.to_thread(
                _optimize_and_write_cli_temp_sync,
                data,
                mime,
                ext,
                image_module,
                logger,
            )
            first_new = len(cli_media_files)
            cli_media_files.append(tmp_path)
            if tmp_path.endswith(".mp4"):
                oversized = bool(
                    frames_only_over
                    and await asyncio.to_thread(os.path.getsize, tmp_path) > frames_only_over
                )
                drop_mp4 = bool(video_frames_only or oversized)
                frames_needed = bool(drop_mp4 or not frames_only_over)
                got_audio = False
                got_frames = 0
                if frames_needed:
                    with contextlib.suppress(Exception):
                        audio_fd, audio_name = tempfile.mkstemp(
                            suffix=".mp3", prefix="gemini_cli_audio_", dir="/tmp"
                        )
                        os.close(audio_fd)
                        try:
                            only = await asyncio.to_thread(gnx_ffinput.input_args, tmp_path)
                            if only is None:
                                raise ValueError("not a media format")
                            proc_ea = await asyncio.create_subprocess_exec(
                                "ffmpeg",
                                "-y",
                                "-v",
                                "error",
                                *only,
                                "-i",
                                tmp_path,
                                "-vn",
                                "-c:a",
                                "libmp3lame",
                                "-q:a",
                                "4",
                                audio_name,
                                stdout=asyncio.subprocess.DEVNULL,
                                stderr=asyncio.subprocess.DEVNULL,
                                **SUBPROCESS_GROUP_KWARGS,
                            )
                            await communicate_or_kill(proc_ea, 8)
                            if (
                                proc_ea.returncode == 0
                                and await asyncio.to_thread(os.path.exists, audio_name)
                                and await asyncio.to_thread(os.path.getsize, audio_name) > 1000
                            ):
                                await asyncio.to_thread(os.chmod, audio_name, 0o600)
                                cli_media_files.append(audio_name)
                                got_audio = True
                        finally:
                            if audio_name not in cli_media_files:
                                with contextlib.suppress(OSError):
                                    os.remove(audio_name)
                if extract_video_keyframes_fn is not None and frames_needed:
                    with contextlib.suppress(Exception):
                        kfs = await extract_video_keyframes_fn(tmp_path, count=4)
                        if kfs:
                            cli_media_files.extend(kfs)
                            got_frames = len(kfs)
                if drop_mp4:
                    for path in [p for p in cli_media_files[first_new:] if p == tmp_path]:
                        cli_media_files.remove(path)
                        with contextlib.suppress(Exception):
                            await asyncio.to_thread(os.remove, path)
                    parts_desc = []
                    if got_frames:
                        parts_desc.append(f"кадры ({got_frames})")
                    if got_audio:
                        parts_desc.append("аудиодорожка")
                    prefix = "режим памяти «лёгкий»" if video_frames_only else "видео слишком большое"
                    if parts_desc:
                        media_labels.append(f"[Видео ({prefix}): переданы {' и '.join(parts_desc)}]")
                    else:
                        media_labels.append(f"[Видео не передано ({prefix}): кадры и аудио извлечь не удалось]")
        except Exception as exc:
            if logger is not None:
                logger.warning("Failed to save CLI media temp file: %s", exc)
            media_labels.append(_media_fallback_label(mime))

    if media_labels:
        prompt_text = " ".join(media_labels) + (
            "\n\n" + prompt_text if prompt_text else ""
        )
    if not prompt_text:
        prompt_text = request_text_for_display
    return prompt_text, cli_media_files
