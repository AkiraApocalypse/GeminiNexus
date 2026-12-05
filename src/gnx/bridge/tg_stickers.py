"""Мост, действия: стикеры, GIF и паки эмодзи."""

import re
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from gnx.bridge.catalog import BridgeActionError, BridgeResult, _BRIDGE_EXPECTED_TL_ERRORS


class BridgeTgStickersMixin:
    async def _tg_act_stickerset_install(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        short_name = (action.get("short_name") or "").strip()
        if not short_name and action.get("url"):
            m = re.search(r"addstickers/([\w_]+)|addemoji/([\w_]+)", str(action["url"]))
            if m:
                short_name = m.group(1) or m.group(2) or ""
        if not short_name:
            raise RuntimeError("stickerset_install requires short_name")
        InputStickerSetShortName = getattr(tg_types, "InputStickerSetShortName", None)
        InstallStickerSetRequest = getattr(
            tl_functions.messages, "InstallStickerSetRequest", None
        )
        if not InputStickerSetShortName or not InstallStickerSetRequest:
            raise RuntimeError(
                "Not available in this Telegram client: sticker install support"
            )
        await self.client(
            InstallStickerSetRequest(
                stickerset=InputStickerSetShortName(short_name=short_name),
                archived=False,
            )
        )
        return f"✓ stickerset installed: {short_name}"

    async def _tg_act_stickerset_uninstall(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        short_name = (action.get("short_name") or "").strip()
        if not short_name:
            raise RuntimeError("stickerset_uninstall requires short_name")
        InputStickerSetShortName = getattr(tg_types, "InputStickerSetShortName", None)
        UninstallStickerSetRequest = getattr(
            tl_functions.messages, "UninstallStickerSetRequest", None
        )
        if not InputStickerSetShortName or not UninstallStickerSetRequest:
            raise RuntimeError(
                "Not available in this Telegram client: sticker uninstall support"
            )
        await self.client(
            UninstallStickerSetRequest(
                stickerset=InputStickerSetShortName(short_name=short_name)
            )
        )
        return f"✓ stickerset uninstalled: {short_name}"

    async def _tg_act_gif_list(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        try:
            limit = max(1, min(int(action.get("limit") or 30), 200))
        except (TypeError, ValueError):
            limit = 30
        GetSavedGifsRequest = getattr(
            tl_functions.messages, "GetSavedGifsRequest", None
        )
        if not GetSavedGifsRequest:
            raise RuntimeError("Not available in this Telegram client: GetSavedGifs")
        result = await self.client(GetSavedGifsRequest(hash=0))
        gifs = list(getattr(result, "gifs", []) or [])
        lines = [f"saved gifs: {len(gifs)}"]
        for g in gifs[:limit]:
            gid = getattr(g, "id", "?")
            mime = getattr(g, "mime_type", "")
            size = getattr(g, "size", 0)
            lines.append(f"  · id={gid} · {mime} · {size} bytes")
        return "\n".join(lines)

    async def _tg_act_gif_save(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        mid = action.get("message_id") or action.get("id")
        if mid is None:
            raise RuntimeError("gif_save requires message_id")
        try:
            mid = int(mid)
        except (TypeError, ValueError):
            raise RuntimeError("message_id must be int") from None
        peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("target", "peer", "chat"), allow_current_chat=True
        )
        msg = await self.client.get_messages(peer, ids=mid)
        msg = await self._rich_file_reply(msg)
        if msg is None or not getattr(msg, "document", None):
            raise RuntimeError("message has no document/gif")
        doc = msg.document
        InputDocument = getattr(tg_types, "InputDocument", None)
        SaveGifRequest = getattr(tl_functions.messages, "SaveGifRequest", None)
        if not InputDocument or not SaveGifRequest:
            raise RuntimeError("Not available in this Telegram client: SaveGif support")
        input_doc = InputDocument(
            id=doc.id, access_hash=doc.access_hash, file_reference=doc.file_reference
        )
        await self.client(SaveGifRequest(id=input_doc, unsave=False))
        return f"✓ gif saved (doc_id={doc.id})"

    async def _tg_act_gif_unsave(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        mid = action.get("message_id") or action.get("id")
        if mid is None:
            raise RuntimeError("gif_unsave requires message_id")
        try:
            mid = int(mid)
        except (TypeError, ValueError):
            raise RuntimeError("message_id must be int") from None
        peer = await self._bridge_resolve_peer_arg(
            ctx, keys=("target", "peer", "chat"), allow_current_chat=True
        )
        msg = await self.client.get_messages(peer, ids=mid)
        msg = await self._rich_file_reply(msg)
        if msg is None or not getattr(msg, "document", None):
            raise RuntimeError("message has no document/gif")
        doc = msg.document
        InputDocument = getattr(tg_types, "InputDocument", None)
        SaveGifRequest = getattr(tl_functions.messages, "SaveGifRequest", None)
        if not InputDocument or not SaveGifRequest:
            raise RuntimeError("Not available in this Telegram client: SaveGif support")
        input_doc = InputDocument(
            id=doc.id, access_hash=doc.access_hash, file_reference=doc.file_reference
        )
        await self.client(SaveGifRequest(id=input_doc, unsave=True))
        return f"✓ gif unsaved (doc_id={doc.id})"

    async def _tg_act_sticker_recent_list(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        attached = bool(action.get("attached"))
        try:
            limit = max(1, min(int(action.get("limit") or 30), 200))
        except (TypeError, ValueError):
            limit = 30
        GetRecentStickersRequest = getattr(
            tl_functions.messages, "GetRecentStickersRequest", None
        )
        if not GetRecentStickersRequest:
            raise RuntimeError("Not available in this Telegram client: GetRecentStickers")
        result = await self.client(GetRecentStickersRequest(attached=attached, hash=0))
        stickers = list(getattr(result, "stickers", []) or [])
        lines = [f"recent stickers: {len(stickers)} (attached={attached})"]
        for s in stickers[:limit]:
            sid = getattr(s, "id", "?")
            mime = getattr(s, "mime_type", "")
            lines.append(f"  · id={sid} · {mime}")
        return "\n".join(lines)

    async def _tg_act_sticker_recent_clear(self, ctx) -> str:
        action = getattr(ctx, "action", {}) or {}
        attached = bool(action.get("attached"))
        ClearRecentStickersRequest = getattr(
            tl_functions.messages, "ClearRecentStickersRequest", None
        )
        if not ClearRecentStickersRequest:
            raise RuntimeError(
                "Not available in this Telegram client: ClearRecentStickers"
            )
        await self.client(ClearRecentStickersRequest(attached=attached))
        return f"✓ recent stickers cleared (attached={attached})"

    async def _tg_act_sticker_packs_list(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        kind = str(action.get("kind") or action.get("type") or "stickers").lower()
        try:
            limit = max(1, min(int(action.get("limit") or 100), 500))
        except (TypeError, ValueError):
            limit = 100
        req_name = {
            "masks": "GetMaskStickersRequest",
            "mask": "GetMaskStickersRequest",
            "emoji": "GetEmojiStickersRequest",
            "emojis": "GetEmojiStickersRequest",
        }.get(kind, "GetAllStickersRequest")
        req_cls = getattr(tl_functions.messages, req_name, None)
        if req_cls is None:
            req_cls = getattr(tl_functions.messages, "GetAllStickersRequest", None)
        if req_cls is None:
            raise BridgeActionError("UNSUPPORTED_BY_RUNTIME", "This build has no installed sticker catalog support")
        try:
            result = await self._call_codex_tl_request(req_cls, hash=0)
        except _BRIDGE_EXPECTED_TL_ERRORS as exc:
            raise BridgeActionError("ACTION_FAILED", f"Sticker catalog: {type(exc).__name__}: {exc}") from exc
        sets = list(getattr(result, "sets", None) or [])
        if not sets:
            return BridgeResult("Installed sticker packs: 0", data={"packs": [], "total": 0, "kind": kind})
        lines = [f"installed sticker packs: {len(sets)} ({kind})"]
        for st in sets[:limit]:
            title = utils.escape_html(str(getattr(st, "title", "") or "?"))
            short = str(getattr(st, "short_name", "") or "")
            count = int(getattr(st, "count", 0) or 0)
            tags = []
            if getattr(st, "videos", False):
                tags.append("video")
            elif getattr(st, "animated", False):
                tags.append("animated")
            if getattr(st, "emojis", False):
                tags.append("emoji")
            if getattr(st, "masks", False):
                tags.append("mask")
            tag_str = (" · " + "/".join(tags)) if tags else ""
            url_prefix = "t.me/addemoji" if getattr(st, "emojis", False) or kind in {"emoji", "emojis"} else "t.me/addstickers"
            link = (
                f" · <code>{utils.escape_html(short)}</code>"
                f" ({url_prefix}/{utils.escape_html(short)})"
                if short
                else ""
            )
            lines.append(f"  · <b>{title}</b> - {count}{tag_str}{link}")
        packs = [{"id": getattr(st, "id", None), "title": str(getattr(st, "title", "") or ""), "short_name": str(getattr(st, "short_name", "") or ""), "count": int(getattr(st, "count", 0) or 0)} for st in sets[:limit]]
        return BridgeResult("\n".join(lines), data={"packs": packs, "total": len(sets), "kind": kind, "truncated": len(sets) > limit})

    async def _tg_act_emoji_packs_list(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        query = str(action.get("query") or "").strip()
        try:
            limit = max(1, min(int(action.get("limit") or 100), 500))
        except (TypeError, ValueError):
            limit = 100
        show_titles = bool(action.get("include_titles", False))

        saved = self._get_saved_tgp_packs()
        packs = list(saved.values())
        if query:
            q_lower = query.lower()
            packs = [
                p for p in packs
                if q_lower in str(p.get("title", "")).lower()
                or q_lower in str(p.get("short_name", "")).lower()
            ]

        msgs = self._format_tgp_saved_messages(query=query, show_titles=show_titles)
        formatted_text = msgs[0] if msgs else ""
        return BridgeResult(
            formatted_text,
            data={
                "packs": [
                    {
                        "id": p.get("id"),
                        "title": p.get("title"),
                        "short_name": p.get("short_name"),
                        "url": p.get("url"),
                        "count": p.get("count"),
                        "emoji_samples": [e.get("tag") for e in p.get("emojis", [])[:10]],
                    }
                    for p in packs[:limit]
                ],
                "total": len(packs),
                "formatted": formatted_text,
                "truncated": len(packs) > limit,
            }
        )

    async def _tg_act_emoji_packs_send(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        raw_target = action.get("target") or "current_chat"
        query = str(action.get("query") or "").strip()
        show_titles = bool(action.get("include_titles", False))

        current_chat_id = getattr(ctx, "current_chat_id", None) or getattr(self, "_active_chat_id", None)
        if current_chat_id is None:
            msg = getattr(ctx, "message", None)
            if msg and hasattr(msg, "chat_id"):
                current_chat_id = msg.chat_id

        entity, label, is_current = await self._resolve_codex_telegram_target(
            current_chat_id, raw_target
        )

        msgs = self._format_tgp_saved_messages(query=query, show_titles=show_titles)

        sent_count = 0
        for text in msgs:
            await self.client.send_message(entity, text)
            sent_count += 1

        saved = self._get_saved_tgp_packs()
        return BridgeResult(
            f"✓ Sent Telegram Premium emoji list to {label} ({sent_count} message(s))",
            data={"target": label, "messages_sent": sent_count, "packs_total": len(saved)}
        )

    async def _tg_act_emoji_packs_add(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        query = str(action.get("pack") or action.get("query") or action.get("url") or "").strip()
        msg = getattr(ctx, "message", None)
        if not query and not msg:
            raise BridgeActionError("INVALID_ARGUMENT", "Specify pack URL or short name in 'pack' parameter")

        packs = await self._resolve_and_fetch_emoji_packs(query=query, message=msg)
        if not packs:
            raise BridgeActionError("NOT_FOUND", f"Could not find or resolve emoji pack from '{query}'")

        saved = self._get_saved_tgp_packs()
        added_names = []
        for p in packs:
            s_name = p["short_name"].lower()
            saved[s_name] = p
            added_names.append(f"{p['title']} ({p['short_name']})")
        self._save_tgp_packs(saved)

        return BridgeResult(
            f"✓ Added emoji pack(s) to TGP list: {', '.join(added_names)}. Total curated packs: {len(saved)}",
            data={"added": [p["short_name"] for p in packs], "total": len(saved)}
        )

    async def _tg_act_emoji_packs_remove(self, ctx) -> BridgeResult:
        action = getattr(ctx, "action", {}) or {}
        query = str(action.get("pack") or action.get("query") or action.get("short_name") or "").strip().lower()
        if not query:
            raise BridgeActionError("INVALID_ARGUMENT", "Specify pack short name or URL in 'pack' parameter")

        m = re.search(r"(?:addemoji|addstickers)/([A-Za-z0-9_]+)", query)
        if m:
            query = m.group(1).lower()

        saved = self._get_saved_tgp_packs()
        found_key = None
        for k, p in saved.items():
            if k == query or str(p.get("short_name", "")).lower() == query or str(p.get("title", "")).lower() == query:
                found_key = k
                break

        if not found_key:
            raise BridgeActionError("NOT_FOUND", f"Emoji pack '{query}' not found in curated TGP list")

        removed = saved.pop(found_key)
        self._save_tgp_packs(saved)
        return BridgeResult(
            f"✓ Removed emoji pack '{removed.get('title')}' ({removed.get('short_name')}) from TGP list. Total remaining: {len(saved)}",
            data={"removed": removed.get("short_name"), "total": len(saved)}
        )

    async def _tg_act_emoji_packs_clear(self, ctx) -> BridgeResult:
        saved = self._get_saved_tgp_packs()
        count = len(saved)
        self._save_tgp_packs({})
        return BridgeResult(
            f"✓ Cleared all curated emoji packs from TGP list ({count} pack(s) removed)",
            data={"cleared_count": count}
        )
