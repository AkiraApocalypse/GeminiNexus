"""Загрузка и разметка медиа-вложений для Telegram Rich Messages."""

from __future__ import annotations

import asyncio
import io
import mimetypes
import re
from html import escape as _escape_attr
from pathlib import Path
from typing import Iterable

from herokutl.tl import functions as tl_functions, types as tl_types

RICH_MEDIA_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
RICH_MEDIA_REF_RE = re.compile(r"tg://(?:photo|video|audio|document)\?id=([A-Za-z0-9_-]{1,64})", re.I)
RICH_MAX_ATTACHMENTS = 50

_VALID_KINDS = frozenset({"auto", "photo", "video", "audio", "voice", "animation", "document"})
_PHOTO_EXTS = frozenset({".jpg", ".jpeg", ".png", ".webp"})
_VIDEO_EXTS = frozenset({".mp4", ".mov", ".m4v", ".webm", ".mkv"})
_ANIM_EXTS = frozenset({".gif"})
_VOICE_EXTS = frozenset({".ogg", ".opus", ".oga"})
_AUDIO_EXTS = frozenset({".mp3", ".m4a", ".flac", ".wav", ".aac"})


def detect_rich_media_kind(
    filename: str,
    mime_type: str = "",
    raw_bytes: bytes = b"",
    requested: str = "auto",
) -> str:
    req = str(requested or "auto").strip().lower()
    if req in _VALID_KINDS and req != "auto":
        return req
    ext = Path(str(filename or "")).suffix.lower()
    mime = str(mime_type or "").split(";", 1)[0].strip().lower()
    if not mime and filename:
        mime = str(mimetypes.guess_type(filename)[0] or "").lower()
    head = bytes(raw_bytes[:16]) if raw_bytes else b""

    if ext in _ANIM_EXTS or mime == "image/gif" or head[:6] in (b"GIF87a", b"GIF89a"):
        return "animation"
    if (
        ext in _PHOTO_EXTS
        or mime in {"image/jpeg", "image/png", "image/webp"}
        or head.startswith(b"\xff\xd8\xff")
        or head.startswith(b"\x89PNG\r\n\x1a\n")
        or (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP")
    ):
        return "photo"
    if ext in _VOICE_EXTS or mime in {"audio/ogg", "audio/opus"} or head.startswith(b"OggS"):
        return "voice"
    if ext in _AUDIO_EXTS or mime.startswith("audio/"):
        return "audio"
    if ext in _VIDEO_EXTS or mime.startswith("video/"):
        return "video"
    return "document"


def scheme_for_kind(kind: str) -> str:
    norm = str(kind or "document").strip().lower()
    if norm == "photo":
        return "photo"
    if norm in {"video", "animation"}:
        return "video"
    if norm in {"audio", "voice"}:
        return "audio"
    return "document"


def guess_rich_mime(filename: str, kind: str, mime_type: str = "") -> str:
    mime = str(mime_type or "").split(";", 1)[0].strip().lower()
    if mime:
        return mime
    guessed = mimetypes.guess_type(str(filename or ""))[0]
    if guessed:
        return guessed
    return {
        "photo": "image/jpeg",
        "video": "video/mp4",
        "animation": "image/gif",
        "audio": "audio/mpeg",
        "voice": "audio/ogg",
        "document": "application/octet-stream",
    }.get(kind, "application/octet-stream")


def find_referenced_rich_media_ids(text: str) -> set[str]:
    return {m.group(1) for m in RICH_MEDIA_REF_RE.finditer(str(text or ""))}


def format_embed_hint(item: dict) -> str:
    media_id = str(item.get("id") or "")
    kind = str(item.get("kind") or "document")
    scheme = scheme_for_kind(kind)
    caption = str(item.get("caption") or "").replace('"', "'").replace("\n", " ").strip()
    if item.get("spoiler") or item.get("credit"):
        return render_rich_attachment_tag(item)
    if caption:
        return f'![](tg://{scheme}?id={media_id} "{caption}")'
    return f"![](tg://{scheme}?id={media_id})"


def _caption_html(caption: str, credit: str) -> str:
    cap = _escape_attr(str(caption or "").strip(), quote=False)
    cred = _escape_attr(str(credit or "").strip(), quote=False)
    if cap and cred:
        return f"<figcaption>{cap}<cite>{cred}</cite></figcaption>"
    if cap:
        return f"<figcaption>{cap}</figcaption>"
    if cred:
        return f"<figcaption><cite>{cred}</cite></figcaption>"
    return ""


def _inner_media_tag(item: dict) -> str:
    media_id = _escape_attr(str(item.get("id") or ""), quote=True)
    kind = str(item.get("kind") or "document").lower()
    spoiler = " tg-spoiler" if item.get("spoiler") else ""
    if kind == "photo":
        return f'<img src="tg://photo?id={media_id}"{spoiler}/>'
    if kind in {"video", "animation"}:
        return f'<video src="tg://video?id={media_id}"{spoiler}></video>'
    if kind in {"audio", "voice"}:
        return f'<audio src="tg://audio?id={media_id}"></audio>'
    return f'<tg-document src="tg://document?id={media_id}"></tg-document>'


def render_rich_attachment_tag(item: dict) -> str:
    tag = _inner_media_tag(item)
    cap_html = _caption_html(item.get("caption") or "", item.get("credit") or "")
    if cap_html:
        return f"<figure>{tag}{cap_html}</figure>"
    return tag


def render_rich_attachment_blocks(attachments: Iterable[dict] | None, body: str = "") -> str:
    items = [a for a in (attachments or []) if isinstance(a, dict) and RICH_MEDIA_ID_RE.fullmatch(str(a.get("id") or ""))]
    if not items:
        return ""
    referenced = find_referenced_rich_media_ids(body)
    pending = [a for a in items if str(a["id"]) not in referenced]
    if not pending:
        return ""

    blocks = []
    i = 0
    while i < len(pending):
        cur = pending[i]
        grp = str(cur.get("group") or "single").strip().lower()
        kind = str(cur.get("kind") or "document").lower()
        if grp in {"collage", "slideshow"} and kind in {"photo", "video", "animation"}:
            run = [cur]
            j = i + 1
            while j < len(pending):
                nxt = pending[j]
                nxt_grp = str(nxt.get("group") or "single").strip().lower()
                nxt_kind = str(nxt.get("kind") or "document").lower()
                if nxt_grp == grp and nxt_kind in {"photo", "video", "animation"}:
                    run.append(nxt)
                    j += 1
                else:
                    break
            if len(run) >= 2:
                tag_name = "tg-collage" if grp == "collage" else "tg-slideshow"
                inner = "".join(_inner_media_tag(x) for x in run)
                cap_text = next((str(x.get("caption") or "").strip() for x in run if x.get("caption")), "")
                cred_text = next((str(x.get("credit") or "").strip() for x in run if x.get("credit")), "")
                cap_html = _caption_html(cap_text, cred_text)
                blocks.append(f"<{tag_name}>{inner}{cap_html}</{tag_name}>")
                i = j
                continue
        blocks.append(render_rich_attachment_tag(cur))
        i += 1
    return "\n\n".join(blocks)


def build_rich_document_attributes(item: dict) -> list:
    filename = str(item.get("filename") or "file").strip() or "file"
    kind = str(item.get("kind") or "document").lower()
    attrs = [tl_types.DocumentAttributeFilename(file_name=filename)]
    if kind == "video":
        attrs.append(
            tl_types.DocumentAttributeVideo(
                duration=float(item.get("duration") or 0.0),
                w=int(item.get("width") or 0),
                h=int(item.get("height") or 0),
                supports_streaming=True,
            )
        )
    elif kind == "animation":
        attrs.append(tl_types.DocumentAttributeAnimated())
        if item.get("width") or item.get("height") or item.get("duration"):
            attrs.append(
                tl_types.DocumentAttributeVideo(
                    duration=float(item.get("duration") or 0.0),
                    w=int(item.get("width") or 0),
                    h=int(item.get("height") or 0),
                    supports_streaming=True,
                    nosound=True,
                )
            )
    elif kind == "voice":
        attrs.append(
            tl_types.DocumentAttributeAudio(
                duration=int(item.get("duration") or 0),
                voice=True,
            )
        )
    elif kind == "audio":
        attrs.append(
            tl_types.DocumentAttributeAudio(
                duration=int(item.get("duration") or 0),
                voice=False,
                title=str(item.get("title") or "") or None,
                performer=str(item.get("performer") or "") or None,
            )
        )
    return attrs


_PHOTO_UPLOAD_EXTS = {".jpg", ".jpeg", ".png", ".webp"}
_FMT_TO_PHOTO_EXT = {"JPEG": ".jpg", "JPG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


def ensure_rich_photo_filename(filename: str, fmt: str = "") -> str:
    raw = str(filename or "photo").strip() or "photo"
    base = Path(raw.replace("\\", "/")).name or "photo"
    p = Path(base)
    ext = p.suffix.lower()
    fmt_ext = _FMT_TO_PHOTO_EXT.get(str(fmt or "").upper(), "")
    if fmt_ext:
        if ext in _PHOTO_UPLOAD_EXTS:
            stem = p.stem or "photo"
            if ext == fmt_ext or (fmt_ext == ".jpg" and ext == ".jpeg"):
                return f"{stem[:max(1, 160 - len(ext))]}{ext}"
            return f"{stem[:max(1, 160 - len(fmt_ext))]}{fmt_ext}"
        stem = (p.stem if (ext and len(ext) <= 6) else base) or "photo"
        return f"{stem[:max(1, 160 - len(fmt_ext))]}{fmt_ext}"
    if ext in _PHOTO_UPLOAD_EXTS:
        stem = p.stem or "photo"
        return f"{stem[:max(1, 160 - len(ext))]}{ext}"
    new_ext = ".jpg"
    stem = (p.stem if (ext and len(ext) <= 6) else base) or "photo"
    return f"{stem[:max(1, 160 - len(new_ext))]}{new_ext}"


def _prepare_rich_photo_bytes(
    data: bytes,
    filename: str,
    *,
    max_side: int = 2560,
    max_bytes: int = 10_000_000,
) -> tuple[bytes, str]:
    try:
        from PIL import Image, ImageOps
    except ImportError:
        return data, ensure_rich_photo_filename(filename)

    try:
        opened = Image.open(io.BytesIO(data))
    except Exception:
        return data, ensure_rich_photo_filename(filename)

    img = opened
    rgba = None
    canvas = None
    rgb = None
    try:
        fmt = str(img.format or "").upper()
        transposed = False
        try:
            if int(img.getexif().get(274, 1) or 1) != 1:
                transposed_img = ImageOps.exif_transpose(img)
                if transposed_img is not None:
                    img = transposed_img
                    transposed = True
        except Exception:
            pass

        w, h = img.size
        if (
            not transposed
            and w <= max_side
            and h <= max_side
            and len(data) <= max_bytes
            and img.mode == "RGB"
            and fmt in {"JPEG", "JPG", "PNG", "WEBP"}
        ):
            return data, ensure_rich_photo_filename(filename, fmt)

        resample = Image.Resampling.LANCZOS if hasattr(Image, "Resampling") else Image.LANCZOS
        img.thumbnail((max_side, max_side), resample)

        has_alpha = (
            bool(getattr(img, "has_transparency_data", False))
            or img.mode in {"RGBA", "LA", "PA"}
            or "transparency" in img.info
        )
        if has_alpha:
            rgba = img if img.mode == "RGBA" else img.convert("RGBA")
            canvas = Image.new("RGB", rgba.size, (255, 255, 255))
            canvas.paste(rgba, mask=rgba.split()[-1])
            rgb = canvas
        elif img.mode == "I" or img.mode.startswith("I;16"):
            rgb = img.point(lambda x: x / 257).convert("L").convert("RGB")
        elif img.mode != "RGB":
            rgb = img.convert("RGB")
        else:
            rgb = img

        out_bytes = b""
        for quality in (90, 80, 70):
            out_buf = io.BytesIO()
            rgb.save(out_buf, format="JPEG", quality=quality, progressive=True)
            out_bytes = out_buf.getvalue()
            if len(out_bytes) <= max_bytes:
                break
        out_name = ensure_rich_photo_filename(f"{Path(filename).stem or 'photo'}.jpg", "JPEG")
        return out_bytes, out_name
    except Exception:
        return data, ensure_rich_photo_filename(filename)
    finally:
        seen: set[int] = set()
        for obj in (rgb, canvas, rgba, img, opened):
            if obj is not None and id(obj) not in seen:
                seen.add(id(obj))
                try:
                    obj.close()
                except Exception:
                    pass


async def upload_rich_attachment(client, peer, item: dict, *, owner_key: str):
    media_id = str(item.get("id") or "")
    if not RICH_MEDIA_ID_RE.fullmatch(media_id):
        raise ValueError(f"Invalid rich media id: {media_id!r}")
    cache = item.setdefault("_uploaded_cache", {})
    cached = cache.get(owner_key)
    if cached is not None:
        return cached

    data = item.get("data")
    if not isinstance(data, (bytes, bytearray)) or not data:
        raise ValueError(f"Empty attachment data for {media_id}")
    filename = str(item.get("filename") or "file").strip() or "file"
    kind = str(item.get("kind") or "document").lower()
    mime = guess_rich_mime(filename, kind, str(item.get("mime_type") or ""))

    raw = bytes(data)
    if kind == "photo":
        upload_bytes, upload_name = await asyncio.to_thread(_prepare_rich_photo_bytes, raw, filename)
    else:
        upload_bytes, upload_name = raw, filename

    buf = io.BytesIO(upload_bytes)
    buf.name = upload_name
    uploaded = await client.upload_file(buf)

    if kind == "photo":
        input_media = tl_types.InputMediaUploadedPhoto(
            file=uploaded,
            spoiler=bool(item.get("spoiler")) or None,
        )
        res = await client(tl_functions.messages.UploadMediaRequest(peer=peer, media=input_media))
        photo = getattr(res, "photo", None)
        if not isinstance(photo, tl_types.Photo):
            raise ValueError(f"UploadMediaRequest did not return Photo for {media_id}")
        rich_file = tl_types.InputRichFilePhoto(
            id=media_id,
            photo=tl_types.InputPhoto(
                id=photo.id,
                access_hash=photo.access_hash,
                file_reference=photo.file_reference,
            ),
        )
    else:
        attrs = build_rich_document_attributes(item)
        input_media = tl_types.InputMediaUploadedDocument(
            file=uploaded,
            mime_type=mime,
            attributes=attrs,
            force_file=(kind == "document") or None,
            nosound_video=(kind == "video") or None,
            spoiler=bool(item.get("spoiler")) if kind in {"video", "animation"} else None,
        )
        res = await client(tl_functions.messages.UploadMediaRequest(peer=peer, media=input_media))
        doc = getattr(res, "document", None)
        if not isinstance(doc, tl_types.Document):
            raise ValueError(f"UploadMediaRequest did not return Document for {media_id}")
        rich_file = tl_types.InputRichFileDocument(
            id=media_id,
            document=tl_types.InputDocument(
                id=doc.id,
                access_hash=doc.access_hash,
                file_reference=doc.file_reference,
            ),
        )

    cache[owner_key] = rich_file
    return rich_file
