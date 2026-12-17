"""Мост: участники, упоминания, музыка профиля."""

import re
import io
import random
import asyncio
import contextlib
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name, get_peer_id
from gnx.bridge.catalog import (
    BridgeActionError,
    BridgeResult,
    CODEX_TG_BATCH_ACTION_MAX_MATCHES,
    CODEX_TG_MESSAGE_STATS_MAX_SCAN,
)
from ..base import _async_timeout


class BridgePeopleMixin:
    async def _build_codex_participants_summary(
        self, entity, limit: int = 50, admins_only: bool = False
    ) -> str:
        max_limit = max(1, min(limit or 50, 200))
        member_count = await self._get_codex_bridge_peer_member_count(entity)
        lines = [
            (
                f"<b>Admins of {utils.escape_html(get_display_name(entity) or 'peer')}:</b>"
                if admins_only
                else f"<b>Members of {utils.escape_html(get_display_name(entity) or 'peer')}:</b>"
            ),
        ]
        if member_count is not None:
            lines.append(f"• Total members: <code>{member_count}</code>")
        if admins_only:
            participants, _ = await self._collect_codex_bridge_admin_candidates(
                entity,
                limit=max_limit,
            )
            shown = 0
            for participant in participants[:max_limit]:
                lines.append(self._format_codex_bridge_user_line(participant))
                shown += 1
        else:
            shown = 0
            async for participant in self.client.iter_participants(
                entity, limit=max_limit
            ):
                lines.append(self._format_codex_bridge_user_line(participant))
                shown += 1
        if shown == 0:
            lines.append("• Никого не найдено.")
        else:
            lines.append(f"• Shown: <code>{shown}</code>")
        return "\n".join(lines)

    @staticmethod
    def _select_codex_bridge_candidates(
        candidates: list,
        *,
        strategy: str = "random",
        desired_count: int | None = None,
        min_count: int | None = None,
        max_count: int | None = None,
        all_matches: bool = False,
        hard_cap: int = CODEX_TG_BATCH_ACTION_MAX_MATCHES,
    ) -> tuple[list, int]:
        if not candidates:
            return [], 0

        if all_matches:
            target_count = len(candidates)
        elif isinstance(desired_count, int):
            target_count = desired_count
        elif isinstance(min_count, int) or isinstance(max_count, int):
            low = int(min_count or max_count or 1)
            high = int(max_count or min_count or low)
            if low > high:
                low, high = high, low
            low = max(1, min(low, hard_cap))
            high = max(low, min(high, hard_cap))
            target_count = random.randint(low, high)
        else:
            target_count = 1

        target_count = max(1, min(int(target_count), len(candidates), hard_cap))
        strategy_name = str(strategy or "random").strip().lower()
        if strategy_name in {"first", "top", "oldest"}:
            ordered = list(candidates)
        elif strategy_name in {"last", "latest", "newest"}:
            ordered = list(reversed(candidates))
        else:
            ordered = list(candidates)
            random.shuffle(ordered)
        return ordered[:target_count], target_count

    async def _collect_codex_bridge_admin_candidates(
        self,
        source_peer,
        *,
        include_bots: bool = False,
        include_self: bool = False,
        limit: int = 200,
    ) -> tuple[list, object]:
        if isinstance(source_peer, int):
            source_peer = await self.client.get_entity(source_peer)

        if isinstance(source_peer, tg_types.User):
            peer_id = int(get_peer_id(source_peer))
            if peer_id == int(getattr(self.me, "id", 0) or 0) and not include_self:
                raise RuntimeError(
                    self.strings["codex_tg_action_target_denied"].format(
                        utils.escape_html(str(peer_id))
                    )
                )
            if getattr(source_peer, "bot", False) and not include_bots:
                raise RuntimeError(
                    self.strings["codex_tg_action_target_not_found"].format(
                        utils.escape_html(get_display_name(source_peer) or str(peer_id))
                    )
                )
            return [source_peer], source_peer

        max_limit = max(1, min(limit or 200, 500))
        candidates = []
        seen = set()

        def add_candidate(participant):
            if not isinstance(participant, tg_types.User):
                return
            participant_id = int(getattr(participant, "id", 0) or 0)
            if participant_id in seen:
                return
            if (
                participant_id == int(getattr(self.me, "id", 0) or 0)
                and not include_self
            ):
                return
            if getattr(participant, "bot", False) and not include_bots:
                return
            if getattr(participant, "deleted", False):
                return
            seen.add(participant_id)
            candidates.append(participant)

        if isinstance(source_peer, tg_types.Channel):
            with contextlib.suppress(Exception):
                async for participant in self.client.iter_participants(
                    source_peer,
                    filter=tg_types.ChannelParticipantsAdmins(),
                    limit=max_limit,
                ):
                    add_candidate(participant)
            if candidates:
                return candidates, source_peer

        if isinstance(source_peer, tg_types.Chat):
            with contextlib.suppress(Exception):
                full = await self.client(
                    tl_functions.messages.GetFullChatRequest(chat_id=source_peer.id)
                )
                participant_box = getattr(
                    getattr(full, "full_chat", None), "participants", None
                )
                participant_items = getattr(participant_box, "participants", None) or []
                users = getattr(full, "users", None) or []
                user_map = {
                    int(getattr(user, "id", 0) or 0): user
                    for user in users
                    if isinstance(user, tg_types.User)
                }
                admin_types = tuple(
                    item
                    for item in (
                        getattr(tg_types, "ChatParticipantAdmin", None),
                        getattr(tg_types, "ChatParticipantCreator", None),
                    )
                    if item is not None
                )
                for participant_item in participant_items:
                    if admin_types and not isinstance(participant_item, admin_types):
                        continue
                    user_id = int(getattr(participant_item, "user_id", 0) or 0)
                    add_candidate(user_map.get(user_id))
            if candidates:
                return candidates, source_peer

        scan_limit = min(max_limit, 100)
        with contextlib.suppress(Exception):
            async for participant in self.client.iter_participants(
                source_peer, limit=scan_limit
            ):
                with contextlib.suppress(Exception):
                    perms = await self.client.get_permissions(source_peer, participant)
                    if getattr(perms, "is_admin", False) or getattr(
                        perms, "is_creator", False
                    ):
                        add_candidate(participant)

        if not candidates:
            source_label = utils.escape_html(
                get_display_name(source_peer) or str(int(get_peer_id(source_peer)))
            )
            raise RuntimeError(
                self.strings["codex_tg_action_target_not_found"].format(source_label)
            )
        return candidates, source_peer

    @staticmethod
    def _get_codex_user_link(entity_or_id, username: str = None) -> str:
        if username:
            clean_u = str(username).lstrip("@").strip()
            if clean_u:
                return f"https://t.me/{clean_u}"
        if hasattr(entity_or_id, "username") and entity_or_id.username:
            return f"https://t.me/{entity_or_id.username}"
        uid = None
        if isinstance(entity_or_id, int):
            uid = entity_or_id
        elif hasattr(entity_or_id, "id"):
            uid = getattr(entity_or_id, "id", None)
        elif str(entity_or_id or "").lstrip("-").isdigit():
            uid = int(str(entity_or_id))
        if uid is not None and uid > 0:
            return f"tg://user?id={uid}"
        return ""

    @staticmethod
    def _extract_codex_user_id_from_link(value) -> int | None:
        if value is None:
            return None
        if isinstance(value, int):
            return value if value > 0 else None
        text = str(value).strip()
        m = re.search(r"tg://(?:user\?id=|openmessage\?user_id=)(\d+)", text)
        if m:
            try:
                val = int(m.group(1))
                return val if val > 0 else None
            except ValueError:
                return None
        m_id = re.match(r"^(?:user_id|id)\s*[:=]\s*(\d+)$", text, re.IGNORECASE)
        if m_id:
            try:
                val = int(m_id.group(1))
                return val if val > 0 else None
            except ValueError:
                return None
        if re.fullmatch(r"-?\d+", text):
            try:
                val = int(text)
                return val if val > 0 else None
            except ValueError:
                return None
        return None

    @staticmethod
    def _build_codex_bridge_user_mention_html(entity) -> str:
        peer_id = int(get_peer_id(entity))
        name = utils.escape_html(
            get_display_name(entity)
            or getattr(entity, "username", None)
            or str(peer_id)
        )
        return f'<a href="tg://user?id={peer_id}">{name}</a>'

    def _build_codex_bridge_mentions_messages(
        self,
        target_users: list,
        text: str = "",
        *,
        separate_messages: bool = False,
    ) -> list[str]:
        mention_tokens = [
            self._build_codex_bridge_user_mention_html(user)
            for user in (target_users or [])
            if isinstance(user, tg_types.User)
        ]
        prefix = utils.escape_html(str(text or "").strip())
        if not mention_tokens:
            return [prefix] if prefix else []

        if separate_messages:
            messages = []
            for token in mention_tokens:
                if prefix:
                    messages.append(f"{token}\n{prefix}")
                else:
                    messages.append(token)
            return messages

        sep = "\n" if len(mention_tokens) <= 20 else " "
        max_len = 3500
        chunks = []
        current = prefix or ""
        for token in mention_tokens:
            candidate = f"{current}{sep if current else ''}{token}"
            if current and len(candidate) > max_len:
                chunks.append(current)
                current = token
            else:
                current = candidate
        if current:
            chunks.append(current)
        return chunks

    async def _send_codex_profile_photos(
        self, source_entity, deliver_target, limit: int = 3, reply_to: int = None
    ) -> str:
        max_limit = max(1, min(limit or 3, 10))
        kind, owner_name, owner_id = self._bridge_profile_owner(source_entity)
        whose = self._bridge_profile_owner_label(kind, owner_name, owner_id)
        owner_data = {"source_peer_id": owner_id, "source_kind": kind, "source_name": owner_name}
        photos = await self.client.get_profile_photos(source_entity, limit=max_limit)
        if not photos:
            return BridgeResult(
                f"Нечего отправить - Telegram не показывает {whose}.", ok=False, effect="write", data={**owner_data, "sent_count": 0},
                error={"code": "PROFILE_PHOTOS_EMPTY", "message": "Telegram returned no visible profile photos."},
            )
        sent = 0
        base_name = re.sub(
            r"[^A-Za-z0-9._-]+", "_", get_display_name(source_entity) or "profile"
        )
        for idx, photo in enumerate(photos, 1):
            data = await self.client.download_media(photo, bytes)
            if not data:
                continue
            file_obj = io.BytesIO(data)
            file_obj.name = f"{base_name}_profile_{idx}.jpg"
            file_obj.seek(0)
            await self.client.send_file(
                deliver_target,
                file_obj,
                caption=f"{idx}/{len(photos)}",
                reply_to=reply_to,
                force_document=False,
            )
            sent += 1
        return BridgeResult(f"Отправил {whose}: {sent}", effect="write", data={**owner_data, "sent_count": sent})

    def _bridge_profile_owner(self, entity) -> tuple[str, str, int | None]:
        name, peer_id = "", None
        with contextlib.suppress(Exception):
            name = get_display_name(entity) or ""
        with contextlib.suppress(Exception):
            peer_id = int(get_peer_id(entity))
        if isinstance(entity, tg_types.Channel) and getattr(entity, "broadcast", False):
            return "channel", name, peer_id
        if isinstance(entity, (tg_types.Chat, tg_types.Channel, tg_types.ChatForbidden, tg_types.ChannelForbidden)):
            return "chat", name, peer_id
        if peer_id is not None and peer_id > 0:
            own = bool(getattr(entity, "is_self", False)) or peer_id == getattr(self, "tg_id", None)
            return ("self" if own else "user"), name, peer_id
        return "chat", name, peer_id

    @staticmethod
    def _bridge_profile_owner_label(kind: str, name: str, peer_id) -> str:
        safe = utils.escape_html(name or str(peer_id or ""))
        if kind == "self":
            return "фото твоего профиля"
        if kind == "user":
            return f"фото профиля {safe} (id {peer_id})"
        return f"аватар {'канала' if kind == 'channel' else 'чата'} «{safe}»"

    async def _collect_codex_saved_music_documents(
        self, source_entity, limit: int = 1
    ) -> list:
        if not isinstance(source_entity, tg_types.User):
            raise BridgeActionError("INVALID_PROFILE_OWNER", "Музыку нужно получать из профиля пользователя, а не чата. Для своего профиля укажи target=me.")
        documents = []
        seen_ids = set()
        max_count = max(0, int(limit or 0))
        async with _async_timeout(60):
            full_error = None
            try:
                full = await asyncio.wait_for(
                    self.client(tl_functions.users.GetFullUserRequest(id=source_entity)),
                    timeout=20,
                )
                primary = getattr(getattr(full, "full_user", None), "saved_music", None)
                if isinstance(primary, tg_types.Document):
                    documents.append(primary)
                    seen_ids.add(primary.id)
            except Exception as exc:
                full_error = exc
            if max_count and len(documents) >= max_count:
                return documents[:max_count]

            offset = 0
            while True:
                batch = await asyncio.wait_for(
                    self.client(tl_functions.users.GetSavedMusicRequest(
                        id=source_entity, offset=offset, limit=100, hash=0,
                    )),
                    timeout=20,
                )
                if not isinstance(batch, tg_types.users.SavedMusic):
                    raise BridgeActionError("PROFILE_MUSIC_UNAVAILABLE", "Telegram не вернул список музыки профиля; пустым профиль считать нельзя.")
                docs = [doc for doc in batch.documents if isinstance(doc, tg_types.Document)]
                if not docs:
                    if not documents and full_error is not None:
                        raise BridgeActionError("PROFILE_MUSIC_UNAVAILABLE", f"Не удалось проверить трек в профиле: {type(full_error).__name__}: {full_error}") from full_error
                    if offset < batch.count:
                        raise BridgeActionError("PROFILE_MUSIC_INCOMPLETE", "Telegram вернул неполный список музыки профиля.")
                    break
                for doc in docs:
                    if doc.id in seen_ids:
                        continue
                    seen_ids.add(doc.id)
                    documents.append(doc)
                offset += len(docs)
                if max_count and len(documents) >= max_count:
                    break
                if offset >= batch.count:
                    break
        if max_count:
            documents = documents[:max_count]
        return documents

    async def _send_codex_profile_music(
        self, source_entity, deliver_target, limit: int = 1, reply_to: int = None
    ) -> str:
        try:
            documents = await self._collect_codex_saved_music_documents(
                source_entity, limit=limit
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            error_text = f"Не удалось получить музыку профиля: {type(exc).__name__}: {exc}"
            return BridgeResult(
                utils.escape_html(error_text), ok=False, effect="write",
                data={"source_user_id": getattr(source_entity, "id", None), "sent": [], "sent_count": 0},
                error={"code": exc.code if isinstance(exc, BridgeActionError) else "PROFILE_MUSIC_FETCH_FAILED",
                       "message": error_text[:1200]},
            )
        if not documents:
            return BridgeResult(
                "В этом профиле нет доступной музыки.", ok=False, effect="write",
                data={"source_user_id": source_entity.id, "sent": [], "sent_count": 0},
                error={"code": "PROFILE_MUSIC_EMPTY", "message": "Telegram вернул профиль без доступных треков."},
            )
        sent, errors = [], []
        deliver_chat_id = None
        with contextlib.suppress(Exception):
            deliver_chat_id = get_peer_id(deliver_target)
        for document in documents:
            this_reply = reply_to if not sent else None
            try:
                message = await asyncio.wait_for(
                    self.client.send_file(
                        deliver_target, document, reply_to=this_reply, force_document=False,
                    ),
                    timeout=120,
                )
                if not getattr(message, "id", None):
                    raise BridgeActionError("OUTCOME_UNKNOWN", "Telegram не вернул ID отправленного трека. Проверь чат перед повтором.")
                sent.append({
                    "document_id": document.id, "message_id": message.id,
                    "chat_id": getattr(message, "chat_id", None) or deliver_chat_id,
                })
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                unknown = isinstance(exc, (asyncio.TimeoutError, ConnectionError, OSError)) or getattr(exc, "code", None) == "OUTCOME_UNKNOWN"
                errors.append({"document_id": document.id, "code": "OUTCOME_UNKNOWN" if unknown else type(exc).__name__,
                               "message": str(exc)[:800] or type(exc).__name__})
                break
        data = {"source_user_id": source_entity.id, "sent": sent, "sent_count": len(sent),
                "requested_count": len(documents), "errors": errors}
        text = f"Отправлено треков из профиля: {len(sent)}"
        if errors:
            text += f"\nОшибка: {utils.escape_html(errors[0]['message'])}"
        return BridgeResult(
            text, data=data, ok=not errors, effect="write",
            status="partial" if errors and sent else "unknown" if errors and errors[0]["code"] == "OUTCOME_UNKNOWN" else None,
            error={"code": errors[0]["code"], "message": errors[0]["message"],
                   "instruction": "Do not repeat completed sends; inspect the destination before retrying an unknown outcome."} if errors else None,
        )

    async def _collect_codex_bridge_participant_candidates(
        self,
        source_peer,
        *,
        include_bots: bool = False,
        include_self: bool = False,
        limit: int = 500,
    ) -> tuple[list, object]:
        if isinstance(source_peer, int):
            source_peer = await self.client.get_entity(source_peer)

        if isinstance(source_peer, tg_types.User):
            peer_id = int(getattr(source_peer, "id", 0) or 0)
            if peer_id == int(getattr(self.me, "id", 0) or 0) and not include_self:
                raise RuntimeError(
                    self.strings["codex_tg_action_target_denied"].format(
                        utils.escape_html(str(peer_id))
                    )
                )
            if getattr(source_peer, "bot", False) and not include_bots:
                raise RuntimeError(
                    self.strings["codex_tg_action_target_not_found"].format(
                        utils.escape_html(get_display_name(source_peer) or str(peer_id))
                    )
                )
            return [source_peer], source_peer

        max_limit = max(1, min(int(limit or 500), 2000))
        candidates = []
        seen = set()

        def add_candidate(participant):
            if not isinstance(participant, tg_types.User):
                return
            participant_id = int(getattr(participant, "id", 0) or 0)
            if not participant_id or participant_id in seen:
                return
            if (
                participant_id == int(getattr(self.me, "id", 0) or 0)
                and not include_self
            ):
                return
            if getattr(participant, "bot", False) and not include_bots:
                return
            if getattr(participant, "deleted", False):
                return
            seen.add(participant_id)
            candidates.append(participant)

        if isinstance(source_peer, tg_types.Chat):
            with contextlib.suppress(Exception):
                full = await self.client(
                    tl_functions.messages.GetFullChatRequest(chat_id=source_peer.id)
                )
                participant_box = getattr(
                    getattr(full, "full_chat", None), "participants", None
                )
                participant_items = getattr(participant_box, "participants", None) or []
                users = getattr(full, "users", None) or []
                user_map = {
                    int(getattr(user, "id", 0) or 0): user
                    for user in users
                    if isinstance(user, tg_types.User)
                }
                for participant_item in participant_items:
                    user_id = int(getattr(participant_item, "user_id", 0) or 0)
                    add_candidate(user_map.get(user_id))
                    if len(candidates) >= max_limit:
                        break
            if candidates:
                return candidates[:max_limit], source_peer

        get_participants = getattr(self.client, "get_participants", None)
        if callable(get_participants):
            for kwargs in (
                {"limit": max_limit, "aggressive": True},
                {"limit": max_limit},
            ):
                try:
                    participants = await get_participants(source_peer, **kwargs)
                except TypeError:
                    continue
                except Exception:
                    break
                for participant in participants or []:
                    add_candidate(participant)
                    if len(candidates) >= max_limit:
                        break
                if candidates:
                    return candidates[:max_limit], source_peer

        async for participant in self.client.iter_participants(
            source_peer, limit=max_limit
        ):
            add_candidate(participant)
            if len(candidates) >= max_limit:
                break

        if not candidates:
            source_label = utils.escape_html(
                get_display_name(source_peer) or str(int(get_peer_id(source_peer)))
            )
            raise RuntimeError(
                self.strings["codex_tg_action_target_not_found"].format(source_label)
            )
        return candidates[:max_limit], source_peer

    async def _pick_codex_bridge_participants(
        self,
        source_peer,
        *,
        strategy: str = "random",
        include_bots: bool = False,
        include_self: bool = False,
        limit: int = 200,
        desired_count: int | None = None,
        min_count: int | None = None,
        max_count: int | None = None,
        all_matches: bool = False,
        hard_cap: int = CODEX_TG_BATCH_ACTION_MAX_MATCHES,
    ):
        if isinstance(source_peer, int):
            source_peer = await self.client.get_entity(source_peer)

        if isinstance(source_peer, tg_types.User):
            peer_id = int(get_peer_id(source_peer))
            if peer_id == int(getattr(self.me, "id", 0) or 0) and not include_self:
                raise RuntimeError(
                    self.strings["codex_tg_action_target_denied"].format(
                        utils.escape_html(str(peer_id))
                    )
                )
            if getattr(source_peer, "bot", False) and not include_bots:
                raise RuntimeError(
                    self.strings["codex_tg_action_target_not_found"].format(
                        utils.escape_html(get_display_name(source_peer) or str(peer_id))
                    )
                )
            return [source_peer], 1, None, 1

        candidates, source_peer = (
            await self._collect_codex_bridge_participant_candidates(
                source_peer,
                include_bots=include_bots,
                include_self=include_self,
                limit=limit,
            )
        )
        selected, target_count = self._select_codex_bridge_candidates(
            candidates,
            strategy=strategy,
            desired_count=desired_count,
            min_count=min_count,
            max_count=max_count,
            all_matches=all_matches,
            hard_cap=hard_cap,
        )
        return selected, len(candidates), source_peer, target_count

    async def _resolve_codex_bridge_send_target(
        self, current_chat_id: int, action: dict, target_peer
    ):
        reply_user_ref = str(action.get("_reply_user_ref") or "").strip()
        pick_user_from = str(action.get("pick_user_from") or "").strip()
        if not pick_user_from:
            target_query = self._cleanup_codex_bridge_target_phrase(
                str(action.get("target_query") or "").strip()
            )
            if target_query:
                if self._is_codex_bridge_saved_messages_target(
                    target_query
                ) or self._is_codex_bridge_self_id(target_query):
                    selected_peer = self._get_codex_bridge_saved_messages_entity()
                    return [selected_peer], None, selected_peer, 1
                if self._is_codex_bridge_current_chat_id(target_query, current_chat_id):
                    selected_peer = target_peer
                    if selected_peer is None:
                        selected_peer, _label, _is_current = (
                            await self._resolve_codex_telegram_target(
                                current_chat_id,
                                "current_chat",
                                reply_user_ref=reply_user_ref,
                            )
                        )
                    return [selected_peer], None, None, 1
                search_scope = None
                search_target = str(action.get("search_target") or "").strip()
                account_wide = search_target.lower() in {
                    "all_chats",
                    "all_dialogs",
                    "account",
                    "account_users",
                    "global",
                    "everywhere",
                }
                if search_target:
                    if not account_wide:
                        with contextlib.suppress(Exception):
                            search_scope, _scope_label, _scope_is_current = (
                                await self._resolve_codex_telegram_target(
                                    current_chat_id,
                                    search_target,
                                    reply_user_ref=reply_user_ref,
                                )
                            )
                if isinstance(search_scope, int):
                    with contextlib.suppress(Exception):
                        search_scope = await self.client.get_entity(search_scope)
                if search_scope is None and current_chat_id and not account_wide:
                    with contextlib.suppress(Exception):
                        search_scope = await self.client.get_entity(current_chat_id)
                selected_peer = None
                with contextlib.suppress(Exception):
                    selected_peer = await self._resolve_codex_bridge_user(
                        target_query,
                        target=None if account_wide else (search_scope or target_peer),
                        reply_user_ref=reply_user_ref,
                        current_chat_id=current_chat_id,
                        account_wide=account_wide,
                    )
                if selected_peer is None:
                    search_chat_id = current_chat_id
                    if (
                        isinstance(
                            search_scope,
                            (tg_types.User, tg_types.Channel, tg_types.Chat),
                        )
                        and not account_wide
                    ):
                        with contextlib.suppress(Exception):
                            search_chat_id = int(get_peer_id(search_scope))
                    selected_peer = await self._find_codex_bridge_target_entity(
                        target_query,
                        search_chat_id,
                        account_wide=account_wide,
                        prefer_users=True,
                    )
                if selected_peer is None:
                    raise RuntimeError(
                        self.strings["codex_tg_action_target_not_found"].format(
                            utils.escape_html(target_query)
                        )
                    )
                return [selected_peer], search_scope, selected_peer, 1
            return [target_peer], None, None, 1

        source_peer, _source_label, _ = await self._resolve_codex_telegram_target(
            current_chat_id,
            pick_user_from,
            reply_user_ref=reply_user_ref,
        )
        selected_peers, _candidate_count, source_entity, desired_count = (
            await self._pick_codex_bridge_participants(
                source_peer,
                strategy=action.get("pick_strategy") or "random",
                include_bots=bool(action.get("include_bots")),
                include_self=bool(action.get("include_self")),
                limit=action.get("participant_limit") or action.get("limit") or 500,
                desired_count=action.get("batch_count"),
                min_count=action.get("batch_min"),
                max_count=action.get("batch_max"),
                all_matches=bool(action.get("batch_all")),
            )
        )
        primary_peer = selected_peers[0] if selected_peers else None
        return selected_peers, source_entity, primary_peer, desired_count

    def _build_codex_bridge_send_result(
        self,
        base_text: str,
        target_peer,
        *,
        source_peer=None,
        sent_text: str = "",
        filename: str = "",
    ) -> str:
        lines = [str(base_text or "").strip()]
        if source_peer is not None:
            source_label = utils.escape_html(
                get_display_name(source_peer) or str(int(get_peer_id(source_peer)))
            )
            lines.append(
                f"• <code>{source_label}</code> → {self._format_codex_bridge_brief_entity(target_peer)}"
            )
        elif isinstance(target_peer, (tg_types.User, tg_types.Channel, tg_types.Chat)):
            lines.append(f"• {self._format_codex_bridge_brief_entity(target_peer)}")
        if filename:
            lines.append(f"• <code>{utils.escape_html(filename)}</code>")
        preview = self._format_codex_bridge_text_preview(sent_text)
        if preview:
            lines.append(f"• text: {preview}")
        return "\n".join(line for line in lines if line)

    def _build_codex_bridge_multi_send_result(
        self,
        base_text: str,
        target_peers: list,
        *,
        source_peer=None,
        sent_text: str = "",
        filename: str = "",
    ) -> str:
        peers = [
            peer
            for peer in (target_peers or [])
            if isinstance(peer, (tg_types.User, tg_types.Channel, tg_types.Chat))
        ]
        lines = [str(base_text or "").strip()]
        total = len(peers)
        if source_peer is not None:
            source_label = utils.escape_html(
                get_display_name(source_peer) or str(int(get_peer_id(source_peer)))
            )
            lines.append(f"• <code>{source_label}</code> → <code>{total}</code>")
        elif total:
            lines.append(f"• recipients: <code>{total}</code>")
        for peer in peers[:20]:
            lines.append(f"• {self._format_codex_bridge_brief_entity(peer)}")
        if total > 20:
            lines.append(f"• … +<code>{total - 20}</code>")
        if filename:
            lines.append(f"• <code>{utils.escape_html(filename)}</code>")
        preview = self._format_codex_bridge_text_preview(sent_text)
        if preview:
            lines.append(f"• text: {preview}")
        return "\n".join(line for line in lines if line)

    def _build_codex_bridge_multi_user_result(
        self,
        base_text: str,
        target_users: list,
        *,
        source_peer=None,
    ) -> str:
        users = [
            peer for peer in (target_users or []) if isinstance(peer, tg_types.User)
        ]
        lines = [str(base_text or "").strip()]
        total = len(users)
        if source_peer is not None:
            source_label = utils.escape_html(
                get_display_name(source_peer) or str(int(get_peer_id(source_peer)))
            )
            lines.append(f"• <code>{source_label}</code> → <code>{total}</code>")
        elif total:
            lines.append(f"• users: <code>{total}</code>")
        for user in users[:20]:
            lines.append(f"• {self._format_codex_bridge_brief_entity(user)}")
        if total > 20:
            lines.append(f"• … +<code>{total - 20}</code>")
        return "\n".join(line for line in lines if line)

    @classmethod
    def _tl_error_code(cls, exc: Exception) -> str:
        for klass in type(exc).__mro__:
            code = cls._TL_ERROR_CODES.get(klass.__name__)
            if code:
                return code
        upper = " ".join(str(exc or "").split()).upper()
        return next((code for code in cls._TL_ERROR_CODES.values() if code in upper), "")

    @classmethod
    def _format_codex_bridge_send_error_reason(cls, exc: Exception) -> str:
        raw = " ".join(str(exc or "").split())
        payment_match = re.search(r"ALLOW_PAYMENT_REQUIRED_(\d+)", raw.upper())
        if payment_match:
            return f"paid messages required ({payment_match.group(1)})"
        code = cls._tl_error_code(exc)
        if code == "PAYMENT_REQUIRED":
            return "paid messages required"
        if code == "USER_IS_BLOCKED":
            return "user blocked messages"
        if code == "USER_PRIVACY_RESTRICTED":
            return "privacy restricted"
        if code == "CHAT_WRITE_FORBIDDEN":
            return "write forbidden"
        if code == "PEER_FLOOD":
            return "peer flood"
        if code in ("FLOOD_WAIT", "SLOWMODE_WAIT"):
            seconds = getattr(exc, "seconds", None)
            return f"flood wait {seconds}s" if isinstance(seconds, int) else (raw or "flood wait")
        if raw:
            return raw[:180]
        return exc.__class__.__name__

    def _build_codex_bridge_send_failures_summary(self, failures: list) -> str:
        if not failures:
            return ""
        lines = [f"• Skipped: <code>{len(failures)}</code>"]
        for peer, reason in failures[:10]:
            label = (
                self._format_codex_bridge_brief_entity(peer)
                if isinstance(peer, (tg_types.User, tg_types.Channel, tg_types.Chat))
                else f"<code>{utils.escape_html(str(peer))}</code>"
            )
            lines.append(f"• {label} · <code>{utils.escape_html(reason)}</code>")
        if len(failures) > 10:
            lines.append(f"• … +<code>{len(failures) - 10}</code>")
        return "\n".join(lines)

    async def _resolve_codex_bridge_users(
        self, raw_users, target=None, limit: int = 50, reply_user_ref: str = None
    ) -> list:
        values = []
        if isinstance(raw_users, list):
            values = raw_users[: max(1, min(limit, 100))]
        elif raw_users:
            values = self._coerce_codex_bridge_ref_list(raw_users, "users")[
                : max(1, min(limit, 100))
            ]
        resolved = []
        seen = set()
        for raw_user in values:
            entity = await self._resolve_codex_bridge_user(
                raw_user, target=target, reply_user_ref=reply_user_ref
            )
            peer_id = int(get_peer_id(entity))
            if peer_id not in seen:
                seen.add(peer_id)
                resolved.append(entity)
        return resolved

    async def _collect_codex_silent_user_targets(
        self,
        current_chat_id: int,
        action: dict,
        *,
        target_peer=None,
        reply_user_ref: str = None,
    ) -> tuple[list, dict]:
        source_raw = (
            str(action.get("source_target") or "").strip()
            or str(action.get("pick_user_from") or "").strip()
            or str(action.get("target") or "").strip()
            or "current_chat"
        )
        source_peer = target_peer
        if source_raw and source_raw.lower() not in {
            "current_chat",
            "this_chat",
            "here",
        }:
            source_peer, _source_label, _ = await self._resolve_codex_telegram_target(
                current_chat_id,
                source_raw,
                reply_user_ref=reply_user_ref,
            )
        if source_peer is None:
            source_peer, _source_label, _ = await self._resolve_codex_telegram_target(
                current_chat_id,
                "current_chat",
                reply_user_ref=reply_user_ref,
            )

        participant_limit = (
            action.get("participant_limit") or action.get("limit") or 500
        )
        participants, source_peer = (
            await self._collect_codex_bridge_participant_candidates(
                source_peer,
                include_bots=bool(action.get("include_bots")),
                include_self=bool(action.get("include_self")),
                limit=participant_limit,
            )
        )
        participant_ids = {
            int(getattr(user, "id", 0) or 0)
            for user in participants
            if isinstance(user, tg_types.User)
        }

        scan_limit = max(
            1,
            min(
                int(action.get("message_scan_limit") or action.get("limit") or 2000),
                CODEX_TG_MESSAGE_STATS_MAX_SCAN,
            ),
        )
        active_ids = set()
        scanned = 0
        with contextlib.suppress(Exception):
            async for message in self.client.iter_messages(
                source_peer, limit=scan_limit
            ):
                scanned += 1
                sender_id = self._get_codex_bridge_message_sender_id(message)
                if sender_id is not None:
                    sender_id = abs(int(sender_id))
                    if sender_id in participant_ids:
                        active_ids.add(sender_id)
                if scanned >= scan_limit:
                    break

        silent_candidates = [
            user
            for user in participants
            if int(getattr(user, "id", 0) or 0) not in active_ids
        ]
        selected, target_count = self._select_codex_bridge_candidates(
            silent_candidates,
            strategy=action.get("pick_strategy") or "first",
            desired_count=action.get("batch_count"),
            min_count=action.get("batch_min"),
            max_count=action.get("batch_max"),
            all_matches=bool(action.get("batch_all")),
        )
        if not selected:
            raise RuntimeError("no silent users found")
        self._remember_codex_bridge_user_batch(
            current_chat_id,
            selected,
            state_prefix="last_silent_users",
        )
        return selected, {
            "kind": "silent",
            "source_peer": source_peer,
            "participant_count": len(participants),
            "active_count": len(active_ids),
            "silent_count": len(silent_candidates),
            "message_scan_limit": scan_limit,
            "messages_scanned": scanned,
            "target_count": target_count,
        }

    async def _resolve_codex_action_user_entities(
        self,
        current_chat_id: int,
        action: dict,
        *,
        target_peer=None,
        reply_user_ref: str = None,
        reply_to_source: int = None,
        default_pick_count: int = 1,
    ) -> tuple[list, dict]:
        if bool(action.get("users_from_reactions")):
            users, source_info = await self._collect_codex_reaction_user_targets(
                current_chat_id,
                action,
                reply_to_source=reply_to_source or 0,
                reply_user_ref=reply_user_ref,
            )
            if not users:
                raise RuntimeError("no reactor users found")
            if users:
                self._remember_codex_bridge_user(current_chat_id, users[0])
                self._remember_codex_bridge_user_batch(
                    current_chat_id,
                    users,
                    state_prefix="last_reactor_users",
                )
            if source_info.get("messages"):
                self._remember_codex_bridge_message_batch(
                    current_chat_id,
                    source_info["messages"],
                    state_prefix="last_reactor_messages",
                )
            return users, source_info

        if bool(action.get("users_from_silence")):
            users, source_info = await self._collect_codex_silent_user_targets(
                current_chat_id,
                action,
                target_peer=target_peer,
                reply_user_ref=reply_user_ref,
            )
            if users:
                self._remember_codex_bridge_user(current_chat_id, users[0])
                self._remember_codex_bridge_user_batch(
                    current_chat_id,
                    users,
                    state_prefix="last_silent_users",
                )
            return users, source_info

        if list(action.get("users") or []):
            resolved_users = await self._resolve_codex_bridge_users(
                action.get("users") or [],
                target=target_peer,
                limit=CODEX_TG_BATCH_ACTION_MAX_MATCHES,
                reply_user_ref=reply_user_ref,
            )
            return resolved_users, {"kind": "users", "source_peer": None}

        if str(action.get("pick_user_from") or "").strip():
            source_peer, _source_label, _ = await self._resolve_codex_telegram_target(
                current_chat_id,
                str(action.get("pick_user_from") or "").strip(),
                reply_user_ref=reply_user_ref,
            )
            desired_count = action.get("batch_count")
            if not isinstance(desired_count, int) or desired_count <= 0:
                desired_count = default_pick_count
            resolved_users, _candidate_count, _source_entity, _desired_count = (
                await self._pick_codex_bridge_participants(
                    source_peer,
                    strategy=action.get("pick_strategy") or "random",
                    include_bots=bool(action.get("include_bots")),
                    include_self=bool(action.get("include_self")),
                    limit=action.get("participant_limit") or action.get("limit") or 500,
                    desired_count=desired_count,
                    min_count=action.get("batch_min"),
                    max_count=action.get("batch_max"),
                    all_matches=bool(action.get("batch_all")),
                )
            )
            return resolved_users, {"kind": "pick", "source_peer": source_peer}

        user_entity = await self._resolve_codex_bridge_user(
            action.get("user") or action.get("target"),
            target=target_peer,
            reply_user_ref=reply_user_ref,
        )
        return [user_entity], {"kind": "single", "source_peer": None}

    @staticmethod
    def _build_codex_reactor_source_summary(source_info: dict) -> str:
        if not isinstance(source_info, dict):
            return ""
        if source_info.get("kind") == "silent":
            lines = []
            if source_info.get("messages_scanned") is not None:
                lines.append(
                    f"• messages scanned: <code>{int(source_info.get('messages_scanned') or 0)}</code>"
                )
            if source_info.get("participant_count") is not None:
                lines.append(
                    f"• participants checked: <code>{int(source_info.get('participant_count') or 0)}</code>"
                )
            if source_info.get("active_count") is not None:
                lines.append(
                    f"• active users: <code>{int(source_info.get('active_count') or 0)}</code>"
                )
            if source_info.get("silent_count") is not None:
                lines.append(
                    f"• silent users found: <code>{int(source_info.get('silent_count') or 0)}</code>"
                )
            return "\n".join(lines)
        if source_info.get("kind") != "reactions":
            return ""
        lines = []
        message_count = int(source_info.get("message_count") or 0)
        reactor_count = int(source_info.get("reactor_count") or 0)
        if message_count > 0:
            lines.append(f"• source messages: <code>{message_count}</code>")
        if reactor_count > 0:
            lines.append(f"• reactors found: <code>{reactor_count}</code>")
        return "\n".join(lines)

    @staticmethod
    def _extract_codex_created_peer(updates):
        for entity in getattr(updates, "chats", []) or []:
            if isinstance(entity, (tg_types.Channel, tg_types.Chat)) and not getattr(
                entity, "left", False
            ):
                return entity
        return None
