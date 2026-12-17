"""Кастомные эмодзи, стикеры и работа с файлами."""

import os
import io
import shutil
import asyncio
import tempfile
import contextlib
from heroku import utils
from herokutl.tl import functions as tl_functions
from herokutl.tl.types import Message, MessageEntityCustomEmoji
from ..base import Image, _REQUEST_CUSTOM_EMOJI, logger
from .rich_media import rich_nodes
from gnx.media import ffinput as gnx_ffinput


class MediaEmojiFilesMixin:
    @staticmethod
    def _custom_emoji_fragments(message_obj) -> list:
        rich = getattr(message_obj, "rich_message", None)
        if rich is not None:
            return [(node.alt or "", int(node.document_id)) for node in rich_nodes(rich.blocks)
                    if type(node).__name__ == "TextCustomEmoji"]
        raw = str(getattr(message_obj, "raw_text", None) or getattr(message_obj, "message", "") or "")
        if not raw:
            return []
        u16 = raw.encode("utf-16-le")
        out = []
        for ent in getattr(message_obj, "entities", None) or []:
            if not isinstance(ent, MessageEntityCustomEmoji):
                continue
            off, ln = int(getattr(ent, "offset", 0) or 0), int(getattr(ent, "length", 0) or 0)
            frag = u16[off * 2:(off + ln) * 2].decode("utf-16-le", errors="ignore")
            if frag:
                out.append((frag, int(getattr(ent, "document_id", 0) or 0)))
        return out

    def _prompt_quote_html(self, text: str) -> str:
        html_text = utils.escape_html(str(text or ""))
        for frag, doc_id in _REQUEST_CUSTOM_EMOJI.get() or ():
            esc = utils.escape_html(frag)
            if not doc_id or esc not in html_text:
                continue
            idx = html_text.find(esc)
            while idx != -1 and html_text.rfind("<tg-emoji", 0, idx) > html_text.rfind("</tg-emoji>", 0, idx):
                idx = html_text.find(esc, idx + len(esc))
            if idx == -1:
                continue
            html_text = html_text[:idx] + f'<tg-emoji emoji-id="{doc_id}">{esc}</tg-emoji>' + html_text[idx + len(esc):]
        return html_text

    async def _custom_emoji_images(self, messages: list) -> list:
        ids = []
        for msg in messages:
            for ent in (getattr(msg, "entities", None) or []) if msg is not None else []:
                doc_id = getattr(ent, "document_id", None)
                if isinstance(ent, MessageEntityCustomEmoji) and doc_id and doc_id not in ids:
                    ids.append(doc_id)
        ids = ids[: self._CUSTOM_EMOJI_IMG_LIMIT]
        if not ids:
            return []
        cache = getattr(self, "_custom_emoji_png_cache", None)
        if cache is None:
            cache = self._custom_emoji_png_cache = {}
        missing = [i for i in ids if i not in cache]
        if missing:
            req_cls = getattr(tl_functions.messages, "GetCustomEmojiDocumentsRequest", None)
            docs = await self.client(req_cls(document_id=missing)) if req_cls else []
            for doc in docs or []:
                alt = next((getattr(a, "alt", "") for a in getattr(doc, "attributes", []) if hasattr(a, "alt")), "")
                try:
                    raw = await self.client.download_media(doc, bytes)
                    png = await self._sticker_bytes_to_png(raw, str(getattr(doc, "mime_type", "") or ""))
                except Exception as e:
                    logger.debug("custom emoji %s render failed: %s", getattr(doc, "id", "?"), e)
                    png = None
                cache[getattr(doc, "id", None)] = (png, alt)
            while len(cache) > 300:
                cache.pop(next(iter(cache)))
        out = []
        for doc_id in ids:
            png, alt = cache.get(doc_id, (None, ""))
            if png:
                out.append((png, alt, doc_id))
        return out

    async def _sticker_storyboard_png(self, raw: bytes, mime: str, frames: int = 3, size: int = 256):
        if not raw:
            return None
        mime = (mime or "").lower()
        tmp_dir = await asyncio.to_thread(tempfile.mkdtemp, prefix="gnx_sticker_")
        try:
            images = []
            if mime == "application/x-tgsticker":
                def _tgs_frames():
                    from rlottie_python import LottieAnimation
                    path = os.path.join(tmp_dir, "s.tgs")
                    with open(path, "wb") as fh:
                        fh.write(raw)
                    anim = LottieAnimation.from_tgs(path)
                    total = max(1, int(anim.lottie_animation_get_totalframe() or 1))
                    picks = sorted({min(total - 1, int(total * (k + 0.5) / frames)) for k in range(frames)})
                    return [anim.render_pillow_frame(frame_num=f).convert("RGBA") for f in picks]
                try:
                    images = await asyncio.to_thread(_tgs_frames)
                except ImportError:
                    return None
            elif mime.startswith("video/"):
                in_path = os.path.join(tmp_dir, "s.webm")
                def _write():
                    with open(in_path, "wb") as fh:
                        fh.write(raw)
                await asyncio.to_thread(_write)
                only = gnx_ffinput.input_args_for(raw[:gnx_ffinput.HEAD_BYTES])
                if only is None:
                    return None
                proc = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-y", "-v", "error", *only, "-i", in_path, "-vf", f"scale={size}:-1", "-vsync", "0",
                    "-frames:v", "240", os.path.join(tmp_dir, "f%04d.png"),
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                await self._communicate_or_kill(proc, 30)
                names = sorted(n for n in os.listdir(tmp_dir) if n.startswith("f") and n.endswith(".png"))
                if names:
                    picks = sorted({min(len(names) - 1, int(len(names) * (k + 0.5) / frames)) for k in range(frames)})
                    images = [Image.open(os.path.join(tmp_dir, names[i])).convert("RGBA") for i in picks]
            if not images:
                return None

            def _strip() -> bytes:
                tiles = []
                for im in images:
                    im.thumbnail((size, size))
                    tiles.append(im)
                gap = 8
                w = sum(t.width for t in tiles) + gap * (len(tiles) - 1)
                h = max(t.height for t in tiles)
                sheet = Image.new("RGBA", (w, h), (255, 255, 255, 255))
                x = 0
                for t in tiles:
                    sheet.alpha_composite(t, (x, (h - t.height) // 2))
                    x += t.width + gap
                bio = io.BytesIO()
                sheet.convert("RGB").save(bio, format="PNG")
                return bio.getvalue()
            return await asyncio.to_thread(_strip)
        except Exception as exc:
            logger.debug("sticker storyboard failed: %s", exc)
            return None
        finally:
            await asyncio.to_thread(shutil.rmtree, tmp_dir, True)

    async def _sticker_bytes_to_png(self, raw: bytes, mime: str, size: int = 256) -> bytes:
        if not raw:
            return None
        mime = (mime or "").lower()

        def _to_png(img) -> bytes:
            img = img.convert("RGBA")
            img.thumbnail((size, size))
            bg = Image.new("RGBA", img.size, (255, 255, 255, 255))
            bg.alpha_composite(img)
            bio = io.BytesIO()
            bg.convert("RGB").save(bio, format="PNG")
            return bio.getvalue()

        if mime in ("image/webp", "image/png", "image/jpeg"):
            return await asyncio.to_thread(lambda: _to_png(Image.open(io.BytesIO(raw))))
        if mime == "application/x-tgsticker":
            def _render_tgs() -> bytes:
                from rlottie_python import LottieAnimation
                with tempfile.NamedTemporaryFile(suffix=".tgs", delete=False) as f_in:
                    f_in.write(raw)
                    path = f_in.name
                try:
                    anim = LottieAnimation.from_tgs(path)
                    total = int(anim.lottie_animation_get_totalframe() or 1)
                    return _to_png(anim.render_pillow_frame(frame_num=max(0, total // 2)))
                finally:
                    with contextlib.suppress(Exception):
                        os.remove(path)
            try:
                return await asyncio.to_thread(_render_tgs)
            except ImportError:
                return None
        if mime.startswith("video/"):
            in_path = out_path = None
            try:
                with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as f_in:
                    f_in.write(raw)
                    in_path = f_in.name
                with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as f_out:
                    out_path = f_out.name
                only = gnx_ffinput.input_args_for(raw[:gnx_ffinput.HEAD_BYTES])
                if only is None:
                    return None
                proc_ff = await asyncio.create_subprocess_exec(
                    "ffmpeg", "-y", *only, "-i", in_path, "-frames:v", "1", out_path,
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                await self._communicate_or_kill(proc_ff, 30)
                if proc_ff.returncode == 0 and os.path.getsize(out_path) > 0:
                    data = await self._read_file_bytes_async(out_path)
                    return await asyncio.to_thread(lambda: _to_png(Image.open(io.BytesIO(data))))
            finally:
                for p in (in_path, out_path):
                    if p and os.path.exists(p):
                        with contextlib.suppress(Exception):
                            os.remove(p)
        return None

    def _text_with_custom_emoji_hints(self, message_obj: Message, text: str) -> str:
        text = str(text or "")
        entities = list(getattr(message_obj, "entities", None) or [])
        custom = []
        for entity in entities:
            if not isinstance(entity, MessageEntityCustomEmoji):
                continue
            offset = max(0, int(getattr(entity, "offset", 0) or 0))
            length = max(0, int(getattr(entity, "length", 0) or 0))
            fragment = text[offset:offset + length] if length else ""
            custom.append(
                f"{fragment or 'emoji'} (emoji-id {getattr(entity, 'document_id', 'unknown')})"
            )
        if custom:
            text += "\n[Кастомные эмодзи: " + ", ".join(custom) + "]"
        return text

    @staticmethod
    def _read_file_bytes_sync(path: str) -> bytes:
        with open(path, "rb") as handle:
            return handle.read()

    @staticmethod
    def _write_file_bytes_sync(path: str, data: bytes) -> None:
        with open(path, "wb") as handle:
            handle.write(data)

    @staticmethod
    def _write_text_file_sync(path: str, text: str, chmod_mode: int | None = None) -> None:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(text)
        if chmod_mode is not None:
            os.chmod(path, chmod_mode)

    @staticmethod
    def _read_and_remove_sync(path: str) -> bytes:
        with open(path, "rb") as handle:
            data = handle.read()
        os.remove(path)
        return data

    async def _read_file_bytes_async(self, path: str) -> bytes:
        return await asyncio.to_thread(self._read_file_bytes_sync, path)

    async def _write_file_bytes_async(self, path: str, data: bytes) -> None:
        await asyncio.to_thread(self._write_file_bytes_sync, path, data)

    async def _extract_video_preview_frame(self, video_bytes: bytes, suffix: str = ".mp4"):
        input_path = None
        output_path = None
        try:
            def _alloc_temps():
                with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as temp_in:
                    temp_in.write(video_bytes)
                    in_p = temp_in.name
                with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as temp_out:
                    out_p = temp_out.name
                return in_p, out_p

            only = gnx_ffinput.input_args_for(bytes(video_bytes[:gnx_ffinput.HEAD_BYTES]))
            if only is None:
                return None
            input_path, output_path = await asyncio.to_thread(_alloc_temps)
            ffmpeg_cmd = [
                "ffmpeg", "-y", *only, "-i", input_path,
                "-frames:v", "1",
                "-vf", "scale='min(1280,iw)':-2",
                output_path,
            ]
            process = await asyncio.create_subprocess_exec(
                *ffmpeg_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await self._communicate_or_kill(process, 120)
            if process.returncode != 0 or not await asyncio.to_thread(os.path.exists, output_path):
                return None
            return await self._read_file_bytes_async(output_path)
        except Exception:
            return None
        finally:
            for path in (input_path, output_path):
                if path and os.path.exists(path):
                    with contextlib.suppress(Exception):
                        os.remove(path)
