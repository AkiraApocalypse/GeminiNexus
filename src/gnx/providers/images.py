"""Картинки: провайдеры, генерация, NVIDIA 3D и галерея."""

import re
import io
import asyncio
import aiohttp
import uuid
import base64
import json
import contextlib
from heroku import utils
from heroku.inline.types import InlineCall
from urllib.parse import quote
from ..base import GEMINI_TIMEOUT, HUGGINGFACE_HUB_AVAILABLE, Image, ImageDraw, InferenceClient, logger


class ProvidersImagesMixin:
    def _image_provider_specs(self) -> dict:
        return {
            "google": {
                "label": "Gemini",
                "fields": {
                    "model": {"label": "Модель картинок", "type": "str", "config_key": "image_model_name"},
                },
            },
            "openai": {
                "label": "OpenAI",
                "fields": {
                    "model": {"label": "Модель картинок", "type": "str", "config_key": "openai_image_model"},
                },
            },
            "openrouter": {
                "label": "OpenRouter",
                "fields": {
                    "model": {"label": "Модель картинок", "type": "str", "config_key": "openrouter_image_model"},
                },
            },
            "huggingface": {
                "label": "Hugging Face",
                "fields": {
                    "model": {"label": "Модель картинок", "type": "str", "config_key": "huggingface_image_model"},
                    "provider": {
                        "label": "Провайдер роутера",
                        "type": "choice",
                        "config_key": "huggingface_image_provider",
                        "choices": ["auto", "hf-inference", "fal-ai", "replicate", "together", "nscale", "wavespeed", "nebius"],
                    },
                },
            },
            "nvidia": {
                "label": "NVIDIA",
                "fields": {
                    "model": {"label": "Модель картинок", "type": "str", "config_key": "nvidia_image_model"},
                    "steps": {"label": "Шаги генерации", "type": "int", "config_key": "nvidia_image_steps"},
                },
            },
        }

    def _normalize_image_provider_name(self, raw: str = None) -> str:
        if raw is None:
            raw = self.config.get("image_auth_method") or self._normalize_provider_name()
        value = str(raw or "").strip().lower().replace("-", "_")
        aliases = {
            "gemini": "google",
            "gemini_key": "google",
            "google": "google",
            "openai": "openai",
            "openrouter": "openrouter",
            "huggingface": "huggingface",
            "hugging_face": "huggingface",
            "hf": "huggingface",
            "nvidia": "nvidia",
        }
        value = aliases.get(value, value)
        return value if value in self._image_provider_specs() else None

    def _current_image_provider(self) -> str:
        image_provider = self._normalize_image_provider_name(self.config.get("image_auth_method"))
        if image_provider:
            return image_provider
        current_provider = self._normalize_provider_name()
        return current_provider if current_provider in self._image_provider_specs() else "google"

    def _set_image_provider(self, provider: str) -> str:
        normalized = self._normalize_image_provider_name(provider)
        if not normalized:
            raise ValueError("unknown image provider")
        self.config["image_auth_method"] = normalized
        return normalized

    def _image_provider_model_name(self, provider: str, fallback: str = None) -> str:
        provider = self._normalize_image_provider_name(provider) or "google"
        cfg_map = {
            "google": "image_model_name",
            "openai": "openai_image_model",
            "openrouter": "openrouter_image_model",
            "huggingface": "huggingface_image_model",
            "nvidia": "nvidia_image_model",
        }
        cfg_key = cfg_map.get(provider, "image_model_name")
        return str(fallback or self.config.get(cfg_key) or self.config.get("image_model_name") or "").strip()

    def _model_matches_provider(self, model_name: str, provider: str) -> bool:
        model = str(model_name or "").strip().lower()
        provider = self._normalize_provider_name(provider)
        if not model:
            return False
        prefixes = tuple(str(item).lower() for item in self._provider_spec(provider).get("model_prefixes", ()))
        if "/" in prefixes and "/" in model:
            return True
        return any(token and token in model for token in prefixes if token != "/")

    def _image_ext_from_mime(self, mime: str, default: str = "png") -> str:
        mime = str(mime or "").strip().lower()
        if mime.startswith("image/"):
            ext = mime.split("/", 1)[1].strip()
            return "jpg" if ext == "jpeg" else (ext or default)
        return default

    def _extract_google_image_from_rest_response(self, response) -> tuple:
        if not isinstance(response, dict):
            raise ValueError("Google image response is invalid")
        if "error" in response:
            err_msg = self._node_get(response.get("error"), "message") or response["error"]
            raise ValueError(str(err_msg))
        candidates = response.get("candidates") or []
        if not candidates:
            raise ValueError("API вернул пустой ответ (нет candidates).")
        candidate = candidates[0]
        if "content" not in candidate:
            reason = candidate.get("finishReason", "Unknown")
            raise ValueError(f"Модель отказалась генерировать. Причина: {reason}")
        for part in candidate["content"].get("parts", []):
            inline_data = part.get("inlineData") or part.get("inline_data") or {}
            data = inline_data.get("data")
            if data:
                mime = inline_data.get("mimeType") or inline_data.get("mime_type") or "image/png"
                return base64.b64decode(data), self._image_ext_from_mime(mime, "png")
        raise ValueError("Модель не вернула изображение (возможно, Safety Filter).")

    def _normalize_huggingface_image_provider(self, raw):
        value = str(raw or "").strip().lower().replace("_", "-")
        aliases = {
            "": "auto",
            "auto": "auto",
            "hf": "hf-inference",
            "hf-inference": "hf-inference",
            "fal": "fal-ai",
            "fal-ai": "fal-ai",
            "replicate": "replicate",
            "together": "together",
            "nscale": "nscale",
            "wavespeed": "wavespeed",
            "wavespeedai": "wavespeed",
            "nebius": "nebius",
        }
        return aliases.get(value, "auto")

    def _resolve_huggingface_image_provider(self, configured_provider, providers):
        available = [str(item or "").strip().lower() for item in (providers or []) if str(item or "").strip()]
        if configured_provider and configured_provider != "auto":
            return configured_provider if not available or configured_provider in available else None
        if available:
            preferred = ["hf-inference", "fal-ai", "replicate", "together", "nscale", "wavespeed", "nebius"]
            for provider_name in preferred:
                if provider_name in available:
                    return provider_name
            return available[0]
        return "hf-inference"

    async def _huggingface_model_providers(self, model):
        model = str(model or "").strip()
        if not model:
            return []
        timeout = aiohttp.ClientTimeout(total=30)
        url = (
            "https://huggingface.co/api/models/"
            f"{quote(model, safe='')}"
            "?expand=inferenceProviderMapping"
        )
        async with self._aiohttp_session(timeout=timeout) as session:
            async with session.get(url) as response:
                if response.status != 200:
                    return []
                data = await response.json()
        mapping = (data or {}).get("inferenceProviderMapping") or {}
        if not isinstance(mapping, dict):
            return []
        live = []
        staging = []
        other = []
        for provider_name, provider_info in mapping.items():
            status = str((provider_info or {}).get("status") or "").strip().lower()
            if status == "live":
                live.append(provider_name)
            elif status == "staging":
                staging.append(provider_name)
            else:
                other.append(provider_name)
        return live + staging + other

    async def _huggingface_image_generate_ephemeral(self, prompt: str, input_imgs=None, model_name: str = None) -> tuple:
        api_keys = list(self._get_provider_keys("huggingface"))
        if not api_keys:
            raise ValueError("Hugging Face API key missing")
        model = str(model_name or self._image_provider_model_name("huggingface") or "black-forest-labs/FLUX.1-schnell").strip()
        configured_provider = self._normalize_huggingface_image_provider(self.config.get("huggingface_image_provider"))
        providers = await self._huggingface_model_providers(model)
        route_provider = self._resolve_huggingface_image_provider(configured_provider, providers)
        if not route_provider:
            raise ValueError(
                "Hugging Face image model has no usable provider: "
                f"{model}"
                + (f" · available: {', '.join(providers[:8])}" if providers else "")
            )
        timeout = aiohttp.ClientTimeout(total=60)
        last_error = None
        for idx in range(len(api_keys)):
            api_key = api_keys[(self.current_huggingface_api_key_index + idx) % len(api_keys)]
            try:
                if input_imgs and HUGGINGFACE_HUB_AVAILABLE:
                    client = InferenceClient(provider=route_provider, api_key=api_key, model=model)
                    image = await asyncio.to_thread(client.image_to_image, input_imgs[0], prompt=prompt, model=model)
                    if image:
                        out = io.BytesIO()
                        image.save(out, format="PNG")
                        self.current_huggingface_api_key_index = (self.current_huggingface_api_key_index + idx + 1) % len(api_keys)
                        return out.getvalue(), "png", model, f"Hugging Face / {route_provider}"
                if input_imgs and not HUGGINGFACE_HUB_AVAILABLE:
                    raise ValueError("Hugging Face image edit requires huggingface_hub")
                async with self._aiohttp_session(timeout=timeout) as session:
                    async with session.post(
                        f"https://router.huggingface.co/{route_provider}/models/{quote(model, safe='')}",
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                        },
                        json={"inputs": prompt},
                    ) as response:
                        blob = await response.read()
                        content_type = response.headers.get("Content-Type", "")
                    if response.status != 200:
                        err_text = blob[:300].decode("utf-8", errors="ignore")
                        raise ValueError(f"Hugging Face image {response.status}: {err_text}")
                    if content_type.startswith("image/") and blob:
                        self.current_huggingface_api_key_index = (self.current_huggingface_api_key_index + idx + 1) % len(api_keys)
                        return blob, self._image_ext_from_mime(content_type, "png"), model, f"Hugging Face / {route_provider}"
                    try:
                        data = json.loads(blob.decode("utf-8", errors="ignore"))
                    except Exception as e:
                        raise ValueError(f"Hugging Face image decode error: {e}")
                if isinstance(data, list) and data:
                    first = data[0]
                    if isinstance(first, dict):
                        image_b64 = str(first.get("image") or first.get("b64_json") or "").strip()
                        if image_b64:
                            self.current_huggingface_api_key_index = (self.current_huggingface_api_key_index + idx + 1) % len(api_keys)
                            return base64.b64decode(image_b64), "png", model, f"Hugging Face / {route_provider}"
                raise ValueError("No image in response")
            except Exception as e:
                last_error = e
                continue
        raise last_error or ValueError("Hugging Face image generation failed")

    async def _openai_image_generate_ephemeral(self, prompt: str, input_imgs=None, model_name: str = None) -> tuple:
        keys = self._get_provider_keys("openai")
        if not keys:
            raise ValueError("OpenAI API key missing")
        model = str(model_name or self._image_provider_model_name("openai") or "gpt-image-1").strip()
        timeout = aiohttp.ClientTimeout(total=60)
        last_error = None
        for api_key in keys:
            headers = {"Authorization": f"Bearer {api_key}"}
            try:
                async with self._aiohttp_session(timeout=timeout) as session:
                    if input_imgs:
                        form = aiohttp.FormData()
                        form.add_field("model", model)
                        form.add_field("prompt", prompt)
                        form.add_field("n", "1")
                        for idx, image_bytes in enumerate(input_imgs, 1):
                            form.add_field(
                                "image[]",
                                image_bytes,
                                filename=f"input_{idx}.png",
                                content_type="image/png",
                            )
                        async with session.post(
                            self._provider_base_url("openai").rstrip("/") + "/images/edits",
                            data=form,
                            headers=headers,
                        ) as response:
                            body = await response.text()
                    else:
                        payload = {"model": model, "prompt": prompt, "n": 1}
                        async with session.post(
                            self._provider_base_url("openai").rstrip("/") + "/images/generations",
                            json=payload,
                            headers={**headers, "Content-Type": "application/json"},
                        ) as response:
                            body = await response.text()
                    if response.status != 200:
                        raise ValueError(f"OpenAI image {response.status}: {body[:300]}")
                    data = json.loads(body)
                    for item in data.get("data", []) or []:
                        if isinstance(item, dict):
                            b64 = item.get("b64_json")
                            if isinstance(b64, str) and b64:
                                return base64.b64decode(b64), "png", model, "OpenAI Image"
                            url = str(item.get("url") or "").strip()
                            if url.startswith(("http://", "https://")):
                                async with session.get(url) as res:
                                    blob = await res.read()
                                    if res.status == 200 and blob:
                                        return blob, self._image_ext_from_mime(res.headers.get("Content-Type", ""), "png"), model, "OpenAI Image"
                    raise ValueError("OpenAI image: no image in response")
            except Exception as e:
                last_error = e
                continue
        raise last_error or ValueError("OpenAI image generation failed")

    async def _openrouter_image_generate_ephemeral(self, prompt: str, input_imgs=None, model_name: str = None) -> tuple:
        keys = self._get_provider_keys("openrouter")
        if not keys:
            raise ValueError("OpenRouter API key missing")
        model = str(model_name or self._image_provider_model_name("openrouter") or "openai/gpt-image-1").strip()
        content = [{"type": "text", "text": prompt}]
        for image_bytes in input_imgs or []:
            b64 = base64.b64encode(image_bytes).decode()
            content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
        payload = {
            "model": model,
            "messages": [{"role": "user", "content": content}],
            "modalities": ["image", "text"],
        }
        timeout = aiohttp.ClientTimeout(total=60)
        last_error = None
        for api_key in keys:
            try:
                async with self._aiohttp_session(timeout=timeout) as session:
                    async with session.post(
                        self._provider_base_url("openrouter").rstrip("/") + "/chat/completions",
                        headers={
                            "Authorization": f"Bearer {api_key}",
                            "Content-Type": "application/json",
                            "HTTP-Referer": "https://github.com/SenkoGuardian",
                            "X-Title": "GeminiNexus",
                        },
                        json=payload,
                    ) as response:
                        raw = await response.text()
                    if response.status != 200:
                        raise ValueError(f"OpenRouter image {response.status}: {raw[:300]}")
                    data = json.loads(raw)
                    choices = data.get("choices") or []
                    if not choices:
                        raise ValueError("OpenRouter image: no choices")
                    message = choices[0].get("message") or {}
                    images = message.get("images") or []
                    for item in images:
                        image_url = ""
                        if isinstance(item, dict):
                            image_url = str(item.get("image_url") or item.get("url") or "").strip()
                        elif isinstance(item, str):
                            image_url = item.strip()
                        if not image_url:
                            continue
                        data_match = re.match(r"^data:(image/[^;]+);base64,(.+)$", image_url, flags=re.I | re.S)
                        if data_match:
                            return base64.b64decode(data_match.group(2)), self._image_ext_from_mime(data_match.group(1), "png"), model, "OpenRouter Image"
                        if image_url.startswith(("http://", "https://")):
                            async with session.get(image_url) as res:
                                blob = await res.read()
                                if res.status == 200 and blob:
                                    return blob, self._image_ext_from_mime(res.headers.get("Content-Type", ""), "png"), model, "OpenRouter Image"
                    raise ValueError("OpenRouter image: no image in response")
            except Exception as e:
                last_error = e
                continue
        raise last_error or ValueError("OpenRouter image generation failed")

    async def _generate_image_with_provider(self, provider: str, prompt: str, input_imgs=None, model_name: str = None):
        provider = self._normalize_image_provider_name(provider) or "google"
        model_name = self._image_provider_model_name(provider, model_name)
        if provider == "openai":
            return await self._openai_image_generate_ephemeral(prompt, input_imgs=input_imgs, model_name=model_name)
        if provider == "openrouter":
            return await self._openrouter_image_generate_ephemeral(prompt, input_imgs=input_imgs, model_name=model_name)
        if provider == "huggingface":
            return await self._huggingface_image_generate_ephemeral(prompt, input_imgs=input_imgs, model_name=model_name)
        if provider == "nvidia":
            media_parts = [{"media_bytes": blob, "mime": "image/jpeg"} for blob in (input_imgs or []) if blob]
            img_bytes, img_ext, _usage = await self._nvidia_image_generate(
                prompt,
                parts=media_parts,
                model_name=model_name,
            )
            return img_bytes, img_ext, (model_name or self._image_provider_model_name("nvidia") or "nvidia-image"), "NVIDIA Image"
        google_model = model_name or self._image_provider_model_name("google")
        response = await self._call_google_rest(google_model, prompt, input_imgs=input_imgs)
        img_bytes, img_ext = self._extract_google_image_from_rest_response(response)
        return img_bytes, img_ext, google_model, "Gemini Image"

    def _resize_image_ig(self, img_bytes):
        try:
            img = Image.open(io.BytesIO(img_bytes))
            img.thumbnail((1024, 1024))
            out = io.BytesIO()
            if img.mode in ("RGBA", "P"): img = img.convert("RGB")
            img.save(out, format='JPEG', quality=85)
            return out.getvalue()
        except Exception: return img_bytes

    async def _gimg_stage_photo(self, img_bytes: bytes, ext: str = "png"):
        bot = getattr(getattr(self, "inline", None), "_bot_client", None)
        if bot is None or not img_bytes:
            return None, None
        buf = io.BytesIO(img_bytes)
        buf.name = f"image.{ext or 'png'}"
        try:
            msg = await bot.send_file(self.tg_id, buf, silent=True)
        except Exception as e:
            logger.debug("gimg: staging photo via inline bot failed: %s", e)
            return None, None
        media = getattr(msg, "photo", None) or getattr(msg, "document", None)

        async def _cleanup():
            with contextlib.suppress(Exception):
                await bot.delete_messages(self.tg_id, [msg.id])

        return media, _cleanup

    def _gimg_prune_sessions(self, keep: int = 20):
        sids = [k for k, v in self.gimg_sessions.items() if isinstance(v, dict) and "img_bytes" in v]
        for k in sids[:-keep]:
            self.gimg_sessions.pop(k, None)

    async def _gimg_show_photo(self, target, img_bytes: bytes, ext: str, caption: str, buttons) -> bool:
        media, cleanup = await self._gimg_stage_photo(img_bytes, ext)
        if media is None:
            return False
        try:
            variants = ([{"reply_markup": self._theme_buttons(buttons)}] if buttons else []) + [{}]
            for extra in variants:
                try:
                    res = await target.edit(caption, photo=media, **extra)
                except Exception as e:
                    logger.debug("gimg: inline photo edit failed: %s", e)
                    continue
                if res is not False:
                    return True
            return False
        finally:
            if cleanup:
                await cleanup()

    async def _gimg_inline_retry(self, call: InlineCall, session_id: str):
        session = self.gimg_sessions.get(session_id)
        if not session:
            return await call.answer("Сессия устарела", show_alert=True)
        await call.answer("Генерирую заново...")
        try:
            provider = session.get("provider") or "google"
            img_bytes, _img_ext, model_name, image_label = await self._run_generation_with_retries(
                lambda: self._generate_image_with_provider(
                    provider,
                    session["prompt"],
                    input_imgs=session.get("input_imgs") or None,
                    model_name=session.get("model"),
                ),
                provider_name=f"{provider} image",
            )
            new_sid = uuid.uuid4().hex[:8]
            self.gimg_sessions[new_sid] = {**session, "img_bytes": img_bytes, "model": model_name, "provider": provider}
            self._gimg_prune_sessions()
            caption = (
                f"🎨 <b>{utils.escape_html(image_label)} (Повтор)</b>\n"
                f"🧠 <code>{model_name}</code>\n"
                f"📜 <code>{utils.escape_html(session['prompt'][:100])}</code>"
            )
            buttons = []
            if self.config["interactive_buttons"]:
                buttons = [[
                    {"text": "🔄 Повтор", "callback": self._gimg_inline_retry, "args": (new_sid,)},
                    {"text": "☁️ Ссылка", "callback": self._gimg_inline_upload, "args": (new_sid,)},
                ]]
            ok = await self._gimg_show_photo(call, img_bytes, _img_ext, caption, buttons if buttons else None)
            if not ok:
                await call.answer("Не удалось обновить сообщение с фото", show_alert=True)
        except Exception as e:
            await call.answer(f"Ошибка: {str(e)[:100]}", show_alert=True)

    async def _gimg_inline_upload(self, call: InlineCall, session_id: str):
        session = self.gimg_sessions.get(session_id)
        if not session:
            return await call.answer("Сессия устарела", show_alert=True)
        await call.answer("Загружаю...", show_alert=False)
        url = await self._gimg_upload_parallel(session["img_bytes"])
        if url:
            await call.answer(f"🔗 {url}", show_alert=True)
        else:
            await call.answer("Все хосты недоступны", show_alert=True)

    async def _gimg_up_catbox(self, session, img_bytes):
        data = aiohttp.FormData()
        data.add_field("reqtype", "fileupload")
        data.add_field("fileToUpload", img_bytes, filename="image.jpg", content_type="image/jpeg")
        try:
            async with session.post("https://catbox.moe/user/api.php", data=data, timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status == 200:
                    t = (await r.text()).strip()
                    return t if t.startswith("http") else None
        except Exception:
            pass
        return None

    async def _gimg_up_0x0(self, session, img_bytes):
        data = aiohttp.FormData()
        data.add_field("file", img_bytes, filename="image.jpg", content_type="image/jpeg")
        try:
            async with session.post("https://0x0.st", data=data, timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status == 200:
                    t = (await r.text()).strip()
                    return t if t.startswith("http") else None
        except Exception:
            pass
        return None

    async def _gimg_up_x0(self, session, img_bytes):
        data = aiohttp.FormData()
        data.add_field("file", img_bytes, filename="image.jpg", content_type="image/jpeg")
        try:
            async with session.post("https://x0.at", data=data, timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status == 200:
                    t = (await r.text()).strip()
                    return t if t.startswith("http") else None
        except Exception:
            pass
        return None

    async def _gimg_upload_parallel(self, img_bytes: bytes) -> str | None:
        async with aiohttp.ClientSession() as session:
            tasks = [
                asyncio.create_task(self._gimg_up_catbox(session, img_bytes)),
                asyncio.create_task(self._gimg_up_0x0(session, img_bytes)),
                asyncio.create_task(self._gimg_up_x0(session, img_bytes)),
            ]
            url = None
            try:
                for coro in asyncio.as_completed(tasks):
                    try:
                        result = await coro
                        if result:
                            url = result
                            break
                    except Exception:
                        pass
            finally:
                for t in tasks:
                    if not t.done():
                        t.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        return url


    def _nvidia_headers(self, api_key: str) -> dict:
        return {
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "SenkoGuardianModules/3.0",
        }

    def _nvidia_artifact_ext(self, artifact: dict, default: str = "bin") -> str:
        if not isinstance(artifact, dict):
            return default
        mime = artifact.get("mime_type") or artifact.get("mimetype") or ""
        if "png" in mime: return "png"
        if "jpg" in mime or "jpeg" in mime: return "jpg"
        if "webp" in mime: return "webp"
        if "glb" in mime or "gltf" in mime: return "glb"
        if "zip" in mime: return "zip"
        if "mp4" in mime: return "mp4"
        return default

    def _nvidia_extract_artifact_bytes(self, data: dict, preferred_exts: set = None) -> tuple:
        artifacts = data.get("artifacts") or []
        if not isinstance(artifacts, list):
            return None, None
        preferred_exts = preferred_exts or set()
        for item in artifacts:
            if not isinstance(item, dict):
                continue
            ext = self._nvidia_artifact_ext(item)
            if preferred_exts and ext not in preferred_exts:
                continue
            for key in ("data", "bytes", "content", "base64"):
                raw = item.get(key)
                if not raw:
                    continue
                try:
                    if key == "base64":
                        return base64.b64decode(raw), item
                    return raw if isinstance(raw, bytes) else raw.encode("utf-8"), item
                except Exception:
                    continue
        return None, None

    def _nvidia_pick_image_input(self, parts: list) -> dict:
        if not parts:
            return None
        for p in parts:
            if not isinstance(p, dict):
                continue
            if "media_bytes" not in p:
                continue
            mime = p.get("mime", "")
            if mime.startswith("image/"):
                return p
        return None

    async def _nvidia_image_generate(self, prompt: str, parts: list = None, model_name: str = None) -> tuple:
        api_key = self._provider_api_key("nvidia")
        if not api_key:
            raise ValueError("NVIDIA API key missing")
        model = str(model_name or self._image_provider_model_name("nvidia") or "black-forest-labs/flux.1-schnell").strip()
        image_input = None
        if "kontext" in model.lower():
            image_input = self._nvidia_pick_image_input(parts)
        steps = int(self.config.get("nvidia_image_steps") or 4)
        payload = {
            "prompt": prompt,
            "width": 1024,
            "height": 1024,
            "num_inference_steps": steps,
            "seed": 0,
        }
        if image_input:
            payload["image"] = f"data:{image_input['mime']};base64,{base64.b64encode(image_input['media_bytes']).decode()}"
        timeout = aiohttp.ClientTimeout(total=GEMINI_TIMEOUT)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"https://ai.api.nvidia.com/v1/genai/{model}",
                headers={**self._nvidia_headers(api_key), "Content-Type": "application/json"},
                json=payload,
            ) as response:
                raw = await response.read()
                if response.status != 200:
                    raise ConnectionError(f"NVIDIA image {response.status}: {raw[:400].decode('utf-8', errors='ignore')}")
                content_type = response.headers.get("Content-Type", "")
        if content_type.startswith("image/"):
            return raw, content_type.split("/")[-1], self._normalize_usage_info()
        try:
            data = json.loads(raw.decode("utf-8", errors="ignore"))
        except Exception as e:
            raise ValueError(f"NVIDIA image decode error: {e}")
        blob, meta = self._nvidia_extract_artifact_bytes(data)
        if not blob:
            raise ValueError("NVIDIA image не вернул картинку")
        return blob, self._nvidia_artifact_ext(meta, "png"), self._extract_usage_info(data.get("usage") or {})

    async def _nvidia_3d_generate(self, prompt: str, parts: list = None) -> dict:
        api_key = self._provider_api_key("nvidia")
        if not api_key:
            raise ValueError("NVIDIA API key missing")
        payload = {"prompt": prompt}
        image_input = self._nvidia_pick_image_input(parts)
        if image_input:
            payload["image"] = f"data:{image_input['mime']};base64,{base64.b64encode(image_input['media_bytes']).decode()}"
        timeout = aiohttp.ClientTimeout(total=GEMINI_TIMEOUT)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(
                f"https://ai.api.nvidia.com/v1/genai/microsoft/trellis",
                headers={**self._nvidia_headers(api_key), "Content-Type": "application/json"},
                json=payload,
            ) as response:
                raw = await response.read()
                if response.status != 200:
                    raise ConnectionError(f"NVIDIA 3D {response.status}: {raw[:400].decode('utf-8', errors='ignore')}")
        try:
            data = json.loads(raw.decode("utf-8", errors="ignore"))
        except Exception as e:
            raise ValueError(f"NVIDIA 3D decode error: {e}")
        model_blob, model_meta = self._nvidia_extract_artifact_bytes(data, preferred_exts={"glb"})
        if not model_blob:
            raise ValueError("NVIDIA 3D не вернул GLB")
        preview_blob = None
        preview_ext = "png"
        artifacts = data.get("artifacts") or []
        if isinstance(artifacts, list):
            for item in artifacts:
                if not isinstance(item, dict):
                    continue
                ext = self._nvidia_artifact_ext(item, "")
                if ext in {"png", "jpg", "jpeg", "webp"}:
                    blob, _ = self._nvidia_extract_artifact_bytes({"artifacts": [item]}, preferred_exts={ext})
                    if blob:
                        preview_blob = blob
                        preview_ext = "jpg" if ext == "jpeg" else ext
                        break
        if preview_blob is None:
            preview_blob = self._nvidia_preview_fallback(prompt)
        return {
            "model_bytes": model_blob,
            "model_ext": self._nvidia_artifact_ext(model_meta, "glb"),
            "preview_bytes": preview_blob,
            "preview_ext": preview_ext,
            "usage": self._extract_usage_info(data.get("usage") or {}),
        }

    def _nvidia_preview_fallback(self, text: str) -> bytes:
        img = Image.new("RGB", (1024, 1024), (20, 24, 32))
        draw = ImageDraw.Draw(img) if hasattr(Image, 'Draw') else None
        if draw:
            lines = ["NVIDIA TRELLIS", "", "3D model generated.", "", (text or "")[:180]]
            y = 100
            for line in lines:
                draw.text((80, y), line, fill=(235, 240, 250))
                y += 60
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()
