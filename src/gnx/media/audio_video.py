"""Кадры, расшифровка речи, аудио и видео."""

import os
import time
import shutil
import asyncio
import uuid
import tempfile
import contextlib
from heroku import utils
from gnx import net_security as gnx_net_security, paths as gnx_paths, safe_fs as gnx_safe_fs
from gnx.media import ffinput as gnx_ffinput
from ..base import (
    GOOGLE_AVAILABLE,
    MAX_FFMPEG_SIZE,
    PW_AVAILABLE,
    VIDEO_LIGHT_OVER,
    VIDEO_LIGHT_MAX,
    VIDEO_LIGHT_TARGET,
    _TRANSCRIPT_ENGINE,
    _TRANSCRIPT_TRIED,
    async_playwright,
    logger,
    types,
)


class MediaAudioVideoMixin:
    async def _extract_video_keyframes(self, video_path: str, count: int = 4, *, out_dir: str = None,
                                       container: str = "") -> list:
        if not video_path or not os.path.exists(video_path):
            return []
        only = (["-f", container, "-protocol_whitelist", "file"] if container
                else await asyncio.to_thread(gnx_ffinput.input_args, video_path))
        if only is None:
            return []
        frames_dir = out_dir or "/tmp"
        try:
            probe_cmd = [
                "ffprobe", "-v", "error", *only, "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", video_path
            ]
            proc_p = await asyncio.create_subprocess_exec(
                *probe_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout_p, _ = await self._communicate_or_kill(proc_p, 5)
            dur = float(stdout_p.strip() or 10.0)
            if dur <= 0:
                dur = 10.0
            fps_r = count / max(dur, 1.0)

            prefix = f"gemini_cli_frame_{uuid.uuid4().hex[:6]}_"
            out_pattern = os.path.join(frames_dir, f"{prefix}%02d.jpg")
            ff_cmd = [
                "ffmpeg", "-y", "-v", "error", *only,
                "-i", video_path,
                "-vf", f"fps={fps_r:.3f},scale='min(1280,iw)':-2",
                "-vframes", str(count),
                "-q:v", "3",
                out_pattern
            ]
            proc_ff = await asyncio.create_subprocess_exec(
                *ff_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            await self._communicate_or_kill(proc_ff, 8)
            created = []
            for i in range(1, count + 1):
                f_path = os.path.join(frames_dir, f"{prefix}{i:02d}.jpg")
                if os.path.exists(f_path) and os.path.getsize(f_path) > 500:
                    os.chmod(f_path, 0o644)
                    created.append(f_path)
            return created
        except Exception as exc:
            logger.debug("Keyframe extraction failed: %s", exc)
            return []

    async def _probe_video(self, path: str, only: list, *, pass_fds: tuple = ()) -> tuple:
        duration = fps = 0.0
        try:
            proc = await asyncio.create_subprocess_exec(
                "ffprobe", "-v", "error", *only, "-select_streams", "v:0",
                "-show_entries", "format=duration:stream=avg_frame_rate", "-of", "default=noprint_wrappers=1", path,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, pass_fds=pass_fds,
            )
            out, _ = await self._communicate_or_kill(proc, 15)
        except Exception as exc:
            logger.debug("ffprobe failed: %s", exc)
            return duration, fps
        for line in (out or b"").decode(errors="replace").splitlines():
            key, _, value = line.partition("=")
            with contextlib.suppress(ValueError, ZeroDivisionError):
                if key == "duration":
                    duration = float(value)
                elif key == "avg_frame_rate":
                    num, _, den = value.partition("/")
                    fps = float(num) / float(den or 1)
        return duration, fps

    async def _encode_light_video(self, src: str, dst: str, *, container: str, silent_track: bool = False,
                                  pass_fds: tuple = (), max_size: int = 0) -> bool:
        if container not in ("mov", "matroska"):
            return False
        only = ["-f", container, "-protocol_whitelist", "file"]
        duration, fps = await self._probe_video(src, only, pass_fds=pass_fds)
        if duration > 600:
            box, max_fps, audio_kbps, floor_kbps = 640, 12, 48, 100
        elif duration > 300:
            box, max_fps, audio_kbps, floor_kbps = 854, 15, 64, 200
        else:
            box, max_fps, audio_kbps, floor_kbps = 1280, 24, 96, 200
        if max_size and duration * audio_kbps * 1000 / 8 > max_size:
            logger.info("Gemini: лёгкая копия видео не делается - ролик %.0f мин, даже звук не влезет в %.0f МБ",
                        duration / 60, max_size / 1048576)
            return False
        video_kbps = int(VIDEO_LIGHT_TARGET * 8 * 0.9 / max(duration or 60.0, 1.0) / 1000) - audio_kbps
        video_kbps = max(floor_kbps, min(2500, video_kbps))
        vf = (f"scale='min({box},iw)':'min({box},ih)':force_original_aspect_ratio=decrease,"
              "scale=trunc(iw/2)*2:trunc(ih/2)*2")
        if fps > max_fps + 0.5:
            vf += f",fps={max_fps}"
        cmd = ["nice", "-n", "10"] if shutil.which("nice") else []
        cmd += ["ffmpeg", "-y", "-v", "error", "-nostdin", *only, "-i", src]
        if silent_track:
            cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]
            maps = ["-map", "0:v:0", "-map", "1:a:0", "-shortest"]
        else:
            maps = ["-map", "0:v:0", "-map", "0:a:0?"]
        cmd += [*maps, "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                "-maxrate", f"{video_kbps}k", "-bufsize", f"{video_kbps * 2}k", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", f"{audio_kbps}k", "-ac", "1" if duration > 300 else "2", "-threads", "2",
                "-map_metadata", "-1", "-movflags", "+faststart", dst]
        lock = getattr(self, "_light_video_lock", None)
        if lock is None:
            lock = self._light_video_lock = asyncio.Semaphore(1)
        err = b""
        try:
            async with lock:
                started = time.monotonic()
                proc = await asyncio.create_subprocess_exec(
                    *cmd, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE, pass_fds=pass_fds)
                _, err = await self._communicate_or_kill(proc, 300)
            ok = proc.returncode == 0 and os.path.isfile(dst) and os.path.getsize(dst) > 1000
            if ok and max_size and os.path.getsize(dst) > max_size:
                ok, err = False, f"{os.path.getsize(dst) / 1048576:.1f} МБ - больше {max_size / 1048576:.0f} МБ".encode()
        except Exception as exc:
            ok, err = False, f"{type(exc).__name__}: {exc}".encode()
        if not ok:
            with contextlib.suppress(OSError):
                os.remove(dst)
            logger.info("Gemini: лёгкая копия видео не вышла: %s", (err or b"").decode(errors="replace")[-300:])
            return False
        logger.info("Gemini: лёгкая копия видео - %.1f МБ за %.0f с",
                    os.path.getsize(dst) / 1048576, time.monotonic() - started)
        return True

    def _agent_watches_video(self, provider: str = "") -> bool:
        name = self._normalize_provider_name(provider) if provider else self._bridge_acting_provider()
        return name in ("agy", "antigravity") and not self._memory_light()

    async def _light_video_copy(self, src: str, dst: str, *, silent_track: bool = False) -> bool:
        try:
            with open(src, "rb") as fh:
                head = fh.read(16)
        except OSError:
            return False
        if self._media_kind(head) != "video":
            return False
        return await self._encode_light_video(src, dst, container=self._video_container(head),
                                              silent_track=silent_track)

    @staticmethod
    def _fd_content_digest(fd: int, size: int) -> str:
        import hashlib
        h = hashlib.sha256()
        h.update(f"{size}:{VIDEO_LIGHT_TARGET}:{VIDEO_LIGHT_MAX}:".encode("ascii"))
        pos = 0
        while True:
            chunk = os.pread(fd, 1024 * 1024, pos)
            if not chunk:
                break
            h.update(chunk)
            pos += len(chunk)
        return h.hexdigest()[:12]

    async def _workspace_light_video(self, path: str, workspace: str) -> str:
        if not gnx_safe_fs:
            return ""
        try:
            fh = await utils.run_sync(gnx_safe_fs.open_plain, path, workspace)
        except Exception as exc:
            logger.debug("light video: %s could not be opened: %s", path, exc)
            return ""
        if fh is None:
            return ""
        private = None
        try:
            fd = fh.fileno()
            src_size = os.fstat(fd).st_size
            if src_size <= VIDEO_LIGHT_OVER:
                return ""
            head = os.pread(fd, 16, 0)
            if self._media_kind(head) != "video":
                return ""
            directory, name = os.path.split(os.path.abspath(path))
            stem = os.path.splitext(name)[0][:130]
            digest = await utils.run_sync(self._fd_content_digest, fd, src_size)
            light = f"{stem}.{digest}.light.mp4"
            light_path = os.path.join(directory, light)
            existing_fh = await utils.run_sync(gnx_safe_fs.open_plain, light_path, workspace)
            if existing_fh is not None:
                try:
                    ex_size = os.fstat(existing_fh.fileno()).st_size
                    ex_head = os.pread(existing_fh.fileno(), 16, 0)
                finally:
                    existing_fh.close()
                if 1000 < ex_size <= VIDEO_LIGHT_MAX and self._media_kind(ex_head) == "video":
                    return light_path
                return ""
            private = await utils.run_sync(tempfile.mkdtemp, prefix="gnx-light-")
            out = os.path.join(private, "light.mp4")
            if not await self._encode_light_video(f"/dev/fd/{fd}", out, container=self._video_container(head),
                                                  pass_fds=(fd,), max_size=VIDEO_LIGHT_MAX):
                return ""
            await utils.run_sync(gnx_safe_fs.copy_new, out, directory, light, workspace)
            return light_path
        except Exception as exc:
            logger.info("Gemini: лёгкая копия видео не сохранилась: %s", str(exc)[:200])
            return ""
        finally:
            fh.close()
            if private:
                shutil.rmtree(private, ignore_errors=True)

    async def _transcribe_media_audio(self, file_path: str, max_duration: int = 180) -> str:
        _TRANSCRIPT_TRIED.set(False)
        _TRANSCRIPT_ENGINE.set("")
        if not file_path or not os.path.exists(file_path):
            return ""
        if self._provider_hears_audio():
            return ""
        modes = self._transcribe_modes()
        whisper_bin = model_path = ""
        if "whisper" in modes and not self._memory_light():
            whisper_bin, model_path = gnx_paths.whisper_cpp() if gnx_paths else ("", "")
        use_api = self._transcribe_api_available(modes)
        if not (whisper_bin and model_path) and not use_api:
            return ""

        tmp_wav = None
        only = await asyncio.to_thread(gnx_ffinput.input_args, file_path)
        if only is None:
            return ""
        try:
            probe_cmd = [
                "ffprobe", "-v", "error", *only, "-select_streams", "a:0",
                "-show_entries", "stream=codec_type",
                "-of", "default=noprint_wrappers=1:nokey=1", file_path
            ]
            proc_p = await asyncio.create_subprocess_exec(
                *probe_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout_p, _ = await self._communicate_or_kill(proc_p, 8)
            if not stdout_p.strip():
                return ""

            with tempfile.NamedTemporaryFile(suffix=".wav", prefix="gnx_speech_", dir="/tmp", delete=False) as f_wav:
                tmp_wav = f_wav.name

            ff_cmd = [
                "ffmpeg", "-y", "-v", "error", *only, "-i", file_path,
                "-t", str(max_duration),
                "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", "-f", "wav", tmp_wav
            ]
            proc_ff = await asyncio.create_subprocess_exec(
                *ff_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            await self._communicate_or_kill(proc_ff, 20)
            if proc_ff.returncode != 0 or not os.path.exists(tmp_wav) or os.path.getsize(tmp_wav) < 1000:
                return ""

            text, engine = "", ""
            _TRANSCRIPT_TRIED.set(True)
            if whisper_bin and model_path:
                text = await self._transcribe_whisper(whisper_bin, model_path, tmp_wav)
                engine = "whisper" if text else ""
            if not text and use_api:
                text, engine = await self._transcribe_gemini_api(tmp_wav)
            _TRANSCRIPT_ENGINE.set(engine if text else "")
            if text:
                logger.info("Gemini: речь расшифрована через %s (%d симв.).", engine, len(text))
            return text
        except Exception as exc:
            logger.debug("Transcription failed for %s: %s", file_path, exc)
            return ""
        finally:
            if tmp_wav and os.path.exists(tmp_wav):
                with contextlib.suppress(Exception):
                    os.remove(tmp_wav)

    def _transcribe_modes(self) -> set:
        raw = self.config.get("transcribe", ["whisper"])
        if isinstance(raw, str):
            raw = [x.strip() for x in raw.split(",")]
        return {str(x).strip().lower() for x in (raw or []) if str(x).strip()}

    def _provider_hears_audio(self) -> bool:
        provider = self._normalize_provider_name()
        if provider == "orchestrator":
            with contextlib.suppress(Exception):
                master = self._get_orchestrator_config().get("master") or {}
                provider = self._normalize_provider_name(str(master.get("provider") or ""))
                if provider in {"agy", "antigravity"}:
                    return "gemini" in str(master.get("model") or self._per_cli_model("agy", "")).lower()
        if provider == "google":
            return True
        if provider in {"agy", "antigravity"}:
            return "gemini" in str(self._per_cli_model("agy", "") or "").lower()
        return False

    def _transcribe_api_available(self, modes=None) -> bool:
        modes = self._transcribe_modes() if modes is None else modes
        if "gemini_api" not in modes or not (GOOGLE_AVAILABLE and types):
            return False
        try:
            return bool(self._get_sorted_keys())
        except Exception:
            return False

    async def _transcribe_gemini_api(self, wav_path: str) -> tuple:
        data = await self._read_file_bytes_async(wav_path)
        parts = [
            types.Part(inline_data=types.Blob(mime_type="audio/wav", data=data)),
            types.Part(text=(
                "Transcribe the speech in this audio verbatim, in its original language. "
                "Output only the transcript. If there is no speech, output nothing."
            )),
        ]
        for model in self._TRANSCRIBE_MODELS:
            try:
                text = await self._google_generate_text_ephemeral(model_name=model, parts=parts, temperature=0)
                return str(text or "").strip(), model
            except Exception as exc:
                logger.debug("Gemini transcription with %s failed: %s", model, str(exc)[:200])
        return "", ""

    async def _transcribe_whisper(self, whisper_bin: str, model_path: str, tmp_wav: str) -> str:
        try:
            whisper_cmd = [
                whisper_bin,
                "-m", model_path,
                "-f", tmp_wav,
                "-l", "auto",
                "-nt",
                "-np",
                "-t", str(max(1, min(4, os.cpu_count() or 1))),
            ]
            proc_w = await asyncio.create_subprocess_exec(
                *whisper_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
            )
            stdout_w, _ = await self._communicate_or_kill(proc_w, 45)
            raw_text = stdout_w.decode("utf-8", errors="replace")
            cleaned_lines = []
            for line in raw_text.splitlines():
                l_str = line.strip()
                if not l_str or l_str.startswith("read_audio_data:") or l_str.startswith("whisper_"):
                    continue
                cleaned_lines.append(l_str)
            return " ".join(cleaned_lines).strip()
        except Exception as exc:
            logger.debug("Whisper transcription failed: %s", exc)
            return ""

    async def _process_audio_file(self, media, filename, *, media_client=None):
        input_path, output_path = None, None
        transcript = ""
        dl_client = media_client or self.client
        try:
            with tempfile.NamedTemporaryFile(suffix=f".{filename.split('.')[-1]}", delete=False) as temp_in: input_path = temp_in.name
            await dl_client.download_media(media, input_path)
            if os.path.getsize(input_path) > MAX_FFMPEG_SIZE:
                return None, "", f"⚠️ Аудиофайл '{filename}' слишком большой."
            try:
                transcript = await self._transcribe_media_audio(input_path)
            except Exception as _te:
                logger.debug("Audio transcription failed: %s", _te)
            only = await asyncio.to_thread(gnx_ffinput.input_args, input_path)
            if only is None:
                return None, transcript, f"⚠️ '{filename}': это не аудио известного формата."
            with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as temp_out: output_path = temp_out.name
            ffmpeg_cmd = ["ffmpeg", "-y", *only, "-i", input_path, "-c:a", "libmp3lame", "-q:a", "2", output_path]
            process_ffmpeg = await asyncio.create_subprocess_exec(*ffmpeg_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            await self._communicate_or_kill(process_ffmpeg, 300)
            if process_ffmpeg.returncode != 0: return None, transcript, "FFmpeg error"
            return await self._read_file_bytes_async(output_path), transcript, None
        except Exception as e:
            return None, "", f"⚠️ Ошибка аудио '{filename}': {e}"
        finally:
            if input_path and os.path.exists(input_path):
                with contextlib.suppress(OSError):
                    os.remove(input_path)
            if output_path and os.path.exists(output_path):
                with contextlib.suppress(OSError):
                    os.remove(output_path)

    async def _process_video_file(self, media, filename, *, media_client=None):
        input_path, output_path, light_path = None, None, None
        transcript = ""
        dl_client = media_client or self.client
        try:
            with tempfile.NamedTemporaryFile(suffix=f".{filename.split('.')[-1]}", delete=False) as temp_in: input_path=temp_in.name
            await dl_client.download_media(media, input_path)
            source_size = os.path.getsize(input_path)
            if source_size > MAX_FFMPEG_SIZE:
                return None, "", f"⚠️ Медиафайл '{filename}' слишком большой для конвертации (> {MAX_FFMPEG_SIZE // 1024 // 1024} МБ)."
            only = await asyncio.to_thread(gnx_ffinput.input_args, input_path)
            if only is None:
                return None, "", f"⚠️ '{filename}': это не видео известного формата."
            ffprobe_cmd = ["ffprobe", "-v", "error", *only, "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "default=noprint_wrappers=1:nokey=1", input_path]
            process_probe = await asyncio.create_subprocess_exec(*ffprobe_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            stdout, _ = await self._communicate_or_kill(process_probe, 300)
            has_audio = bool(stdout.strip())

            if has_audio:
                try:
                    transcript = await self._transcribe_media_audio(input_path)
                except Exception as _te:
                    logger.debug("Video transcription failed: %s", _te)

            with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as temp_out: output_path = temp_out.name
            if source_size > VIDEO_LIGHT_OVER and await self._light_video_copy(
                    input_path, output_path, silent_track=not has_audio):
                return await self._read_file_bytes_async(output_path), transcript, None
            ffmpeg_cmd = ["ffmpeg", "-y", *only, "-i", input_path]
            maps = ["-map", "0:v:0"]
            if not has_audio:
                ffmpeg_cmd.extend(["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"])
                maps.extend(["-map", "1:a:0"])
            else:
                maps.extend(["-map", "0:a:0?"])
            ffmpeg_cmd.extend([*maps, "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-shortest", output_path])
            process_ffmpeg = await asyncio.create_subprocess_exec(*ffmpeg_cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            _, stderr = await self._communicate_or_kill(process_ffmpeg, 300)
            if process_ffmpeg.returncode != 0:
                stderr_str = stderr.decode()
                return None, transcript, f"⚠️ <b>Ошибка FFmpeg:</b>\nНе удалось конвертировать '{filename}'. Детали:\n<code>{utils.escape_html(stderr_str)}</code>"
            if source_size <= VIDEO_LIGHT_OVER and os.path.getsize(output_path) > VIDEO_LIGHT_OVER:
                fd, light_path = tempfile.mkstemp(suffix=".mp4")
                os.close(fd)
                if await self._light_video_copy(input_path, light_path, silent_track=not has_audio):
                    os.replace(light_path, output_path)
            return await self._read_file_bytes_async(output_path), transcript, None
        except Exception as e:
            return None, "", f"⚠️ Критическая ошибка при обработке медиа '{filename}': {e}"
        finally:
            for leftover in (input_path, output_path, light_path):
                if leftover and os.path.exists(leftover):
                    with contextlib.suppress(OSError):
                        os.remove(leftover)

    async def _take_screenshot(self, url):
        if not PW_AVAILABLE or getattr(self, "_pw_chromium_missing", False):
            return None
        if gnx_net_security:
            gnx_net_security.validate_public_http_url(str(url or ""), resolve_dns=True)
        media_dir = str(gnx_paths.media_output_dir()) if gnx_paths else os.path.join(os.path.expanduser("~"), "gemini_media")
        os.makedirs(media_dir, exist_ok=True)
        out = os.path.join(media_dir, f"screenshot_{uuid.uuid4().hex[:8]}.png")
        try:
            async with async_playwright() as p:
                browser = await p.chromium.launch(
                    headless=True,
                    args=[
                        "--no-sandbox",
                        "--disable-gpu",
                        "--disable-dev-shm-usage",
                    ],
                )
                page = await browser.new_page(viewport={"width": 1280, "height": 800})
                await page.goto(url, wait_until="networkidle", timeout=30000)
                await page.wait_for_timeout(2000)
                await page.screenshot(path=out, full_page=True)
                await browser.close()
            return out
        except Exception as e:
            err_s = str(e)
            if "Executable doesn't exist" in err_s or "playwright install" in err_s:
                self._pw_chromium_missing = True
                logger.warning("Screenshot disabled for session: Playwright Chromium executable missing.")
            else:
                logger.error(f"Screenshot error: {e}")
            return None
