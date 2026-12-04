"""Gemini через REST и Deep Research."""

import time
import random
import asyncio
import aiohttp
import base64
import json
import hashlib
import contextlib
from heroku import utils
from ..base import GEMINI_TIMEOUT, genai


class ProvidersGoogleRestMixin:
    async def _call_google_rest(self, model_name: str, prompt: str, input_imgs=None):
        keys = self._get_sorted_keys()
        if not keys:
            return {"error": {"message": "Нет доступных API ключей"}}
        parts = [{"text": prompt}]
        if input_imgs:
            for img_bytes in input_imgs:
                resized = await utils.run_sync(self._resize_image_ig, img_bytes)
                b64_img = base64.b64encode(resized).decode("utf-8")
                parts.insert(0, {"inlineData": {"mimeType": "image/jpeg", "data": b64_img}})

        generation_config: dict = {
            "candidateCount": 1,
            "temperature": float(self.config.get("temperature", 1.0)),
        }
        effort = str(self.config.get("thinking_effort", "default") or "default").strip().lower()
        model_l = str(model_name or "").strip().lower()
        if effort != "default":
            if "gemini-3" in model_l:
                level_map = {
                    "none": "minimal", "minimal": "minimal",
                    "low": "low", "medium": "medium", "high": "high",
                }
                level = level_map.get(effort)
                if level:
                    if "pro" in model_l and level == "minimal":
                        level = "low"
                    generation_config["thinkingConfig"] = {"thinkingLevel": level}
            else:
                budget_map = {"none": 0, "minimal": 512, "low": 1024, "medium": 8192, "high": 24576}
                budget = budget_map.get(effort)
                if budget is not None and not ("2.5-pro" in model_l and budget == 0):
                    generation_config["thinkingConfig"] = {"thinkingBudget": budget}
        if self.config.get("show_thought_summaries", False):
            generation_config.setdefault("thinkingConfig", {})["includeThoughts"] = True

        payload = {
            "contents": [{"parts": parts}],
            "safetySettings": [
                {"category": "HARM_CATEGORY_HARASSMENT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_HATE_SPEECH", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_SEXUALLY_EXPLICIT", "threshold": "BLOCK_NONE"},
                {"category": "HARM_CATEGORY_DANGEROUS_CONTENT", "threshold": "BLOCK_NONE"},
            ],
            "generationConfig": generation_config,
        }
        proxy_raw = self._net_proxy("api")
        last_error = None
        timeout = aiohttp.ClientTimeout(total=GEMINI_TIMEOUT)
        async with self._aiohttp_session(proxy_raw) as session:
            for i, api_key in enumerate(keys):
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{model_name}:generateContent?key={api_key}"
                )
                try:
                    if i > 0:
                        await asyncio.sleep(0.7 + random.random() * 0.6)
                    async with session.post(url, json=payload, timeout=timeout) as resp:
                        if resp.status == 200:
                            return await resp.json()
                        body_text = await resp.text()
                        body_low = (body_text or "").lower()
                        if resp.status == 429:
                            self._set_key_cooldown(
                                api_key,
                                self._extract_retry_delay_seconds(body_text, 3600),
                            )
                            last_error = f"HTTP 429 quota (key {i + 1})"
                            continue
                        if resp.status in (403, 401):
                            if "model" not in body_low and any(
                                marker in body_low
                                for marker in ("api key", "permission", "invalid", "disabled")
                            ):
                                self._set_key_cooldown(api_key, 86400 * 365)
                            last_error = f"HTTP {resp.status} (key {i + 1}): {body_text[:200]}"
                            continue
                        if resp.status == 400:
                            try:
                                parsed = json.loads(body_text)
                            except Exception:
                                parsed = None
                            return parsed or {"error": {"message": f"HTTP 400: {body_text[:400]}"}}
                        if resp.status in (500, 502, 503, 504):
                            last_error = f"HTTP {resp.status} (key {i + 1})"
                            continue
                        return {
                            "error": {
                                "message": f"HTTP {resp.status}: {body_text[:400]}"
                            }
                        }
                except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                    last_error = f"{type(exc).__name__}: {exc}"
                    continue
                except Exception as exc:
                    last_error = str(exc)
                    continue
        return {
            "error": {
                "message": f"All Google keys exhausted. Last error: {last_error or 'unknown'}"
            }
        }

    def _extract_deep_research_outputs(self, interaction) -> tuple:
        texts = []
        images = []
        seen_texts = set()
        seen_images = set()

        def _remember_text(value):
            text = str(value or "").strip()
            if not text or text in seen_texts:
                return
            seen_texts.add(text)
            texts.append(text)

        def _remember_image(data, mime_type=""):
            if not data:
                return
            try:
                raw = base64.b64decode(data) if isinstance(data, str) else bytes(data)
            except Exception:
                return
            if not raw:
                return
            digest = hashlib.sha1(raw).hexdigest()
            if digest in seen_images:
                return
            seen_images.add(digest)
            mime_type = str(mime_type or "").lower()
            ext = "png"
            if "jpeg" in mime_type or "jpg" in mime_type:
                ext = "jpg"
            elif "webp" in mime_type:
                ext = "webp"
            elif "gif" in mime_type:
                ext = "gif"
            images.append((raw, ext))

        def _scan_items(items):
            block_texts = []
            for item in items or []:
                text = self._node_get(item, "text")
                if text:
                    cleaned = str(text).strip()
                    if cleaned:
                        block_texts.append(cleaned)
                        _remember_text(cleaned)
                output_type = str(self._node_get(item, "type") or "").lower()
                mime_type = self._node_get(item, "mime_type", "mimeType") or ""
                data = self._node_get(item, "data")
                inline_data = self._node_get(item, "inline_data", "inlineData")
                if inline_data:
                    mime_type = self._node_get(inline_data, "mime_type", "mimeType") or mime_type
                    data = self._node_get(inline_data, "data") or data
                if data and ("image" in output_type or str(mime_type).lower().startswith("image/")):
                    _remember_image(data, mime_type)
            return block_texts

        final_text = ""
        steps = self._node_get(interaction, "steps") or []
        for step in steps:
            _scan_items(self._node_get(step, "content") or [])
        for step in reversed(steps):
            step_texts = _scan_items(self._node_get(step, "content") or [])
            if step_texts:
                final_text = "\n\n".join(step_texts).strip()
                break
        _scan_items(self._node_get(interaction, "outputs") or [])
        if not final_text:
            final_text = "\n\n".join(texts).strip()
        if not final_text:
            final_text = str(self._node_get(interaction, "text") or "").strip()
        return final_text, images

    async def _deep_research_get_sdk(self, client, interaction_id: str):
        try:
            return await client.aio.interactions.get(id=interaction_id)
        except TypeError:
            return await client.aio.interactions.get(interaction_id)

    async def _run_deep_research_sdk_once(
        self,
        api_key: str,
        prompt: str,
        agent: str,
        plan_mode: bool = False,
        visualization: bool = False,
        status_msg=None,
    ) -> tuple:
        proxy_config = self._get_proxy_config()
        http_opts = self._google_http_options(proxy_config)
        client = genai.Client(api_key=api_key, http_options=http_opts)
        agent_config = {"type": "deep-research", "thinking_summaries": "auto"}
        if plan_mode:
            agent_config["collaborative_planning"] = True
        if visualization:
            agent_config["visualization"] = "auto"
        interaction = await client.aio.interactions.create(
            agent=agent,
            input=prompt,
            agent_config=agent_config,
            background=True,
            store=True,
        )
        interaction_id = str(self._node_get(interaction, "id", "name") or "")
        if not interaction_id:
            raise RuntimeError("Deep Research не вернул interaction id")
        interaction_id = interaction_id.split("/")[-1]
        started = time.time()
        poll_every = int(self.config.get("deep_research_poll_interval", 10) or 10)
        timeout = int(self.config.get("deep_research_timeout", 900) or 900)
        last_status = ""
        while time.time() - started <= timeout:
            status = str(self._node_get(interaction, "status") or "running").lower()
            last_status = status
            if status in {"completed", "succeeded", "done"}:
                text, images = self._extract_deep_research_outputs(interaction)
                return text, images, interaction_id, status
            if status in {"failed", "cancelled", "canceled"}:
                err = self._node_get(interaction, "error") or "unknown error"
                raise RuntimeError(f"Deep Research failed: {err}")
            if status_msg:
                with contextlib.suppress(Exception):
                    await self._ui_answer(
                        status_msg,
                        self.strings["gresearch_processing"].format(utils.escape_html(agent), utils.escape_html(status)),
                    )
            await asyncio.sleep(poll_every)
            interaction = await self._deep_research_get_sdk(client, interaction_id)
        raise TimeoutError(self.strings["gresearch_timeout"].format(utils.escape_html(interaction_id)))

    async def _run_deep_research_rest_once(
        self,
        api_key: str,
        prompt: str,
        agent: str,
        plan_mode: bool = False,
        visualization: bool = False,
        status_msg=None,
    ) -> tuple:
        agent_config = {"type": "deep-research", "thinking_summaries": "auto"}
        if plan_mode:
            agent_config["collaborative_planning"] = True
        if visualization:
            agent_config["visualization"] = "auto"
        payload = {
            "agent": agent,
            "input": prompt,
            "agent_config": agent_config,
            "background": True,
            "store": True,
        }
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
        base = "https://generativelanguage.googleapis.com/v1beta/interactions"
        proxy = self._net_proxy("api") or ""
        async with self._aiohttp_session(proxy) as session:
            async with session.post(base, headers=headers, json=payload, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                raw = await resp.text()
                if resp.status not in (200, 201):
                    raise RuntimeError(f"Deep Research HTTP {resp.status}: {raw[:500]}")
                interaction = json.loads(raw)
            interaction_id = str(interaction.get("id") or interaction.get("name") or "").strip()
            if not interaction_id:
                raise RuntimeError("Deep Research REST не вернул interaction id")
            interaction_id = interaction_id.split("/")[-1]
            started = time.time()
            poll_every = int(self.config.get("deep_research_poll_interval", 10) or 10)
            timeout = int(self.config.get("deep_research_timeout", 900) or 900)
            while time.time() - started <= timeout:
                status = str(interaction.get("status") or "running").lower()
                if status in {"completed", "succeeded", "done"}:
                    text, images = self._extract_deep_research_outputs(interaction)
                    return text, images, interaction_id, status
                if status in {"failed", "cancelled", "canceled"}:
                    raise RuntimeError(f"Deep Research failed: {interaction.get('error') or 'unknown error'}")
                if status_msg:
                    with contextlib.suppress(Exception):
                        await self._ui_answer(
                            status_msg,
                            self.strings["gresearch_processing"].format(utils.escape_html(agent), utils.escape_html(status)),
                        )
                await asyncio.sleep(poll_every)
                async with session.get(f"{base}/{interaction_id}", headers=headers, timeout=aiohttp.ClientTimeout(total=60)) as resp:
                    raw = await resp.text()
                    if resp.status != 200:
                        raise RuntimeError(f"Deep Research poll HTTP {resp.status}: {raw[:500]}")
                    interaction = json.loads(raw)
        raise TimeoutError(self.strings["gresearch_timeout"].format(utils.escape_html(interaction_id)))

    async def _run_deep_research_once(
        self,
        api_key: str,
        prompt: str,
        agent: str,
        plan_mode: bool = False,
        visualization: bool = False,
        status_msg=None,
    ) -> tuple:
        try:
            return await self._run_deep_research_sdk_once(
                api_key, prompt, agent, plan_mode, visualization, status_msg
            )
        except (AttributeError, TypeError):
            return await self._run_deep_research_rest_once(
                api_key, prompt, agent, plan_mode, visualization, status_msg
            )
