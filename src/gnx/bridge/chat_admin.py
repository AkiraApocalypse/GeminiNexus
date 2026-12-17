"""Мост: управление чатами, диалогами и правами участников."""

import re
import time
import asyncio
import contextlib
import inspect
from datetime import datetime
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name
from gnx.bridge.catalog import (
    CODEX_TG_ADMIN_RIGHT_KEYS,
    CODEX_TG_PERMISSION_KEYS,
    CODEX_TG_SEND_PARALLEL_LIMIT,
    _BRIDGE_REQUEST,
)


def _fill_new_flags(signature, kwargs: dict) -> None:
    for name, parameter in signature.parameters.items():
        if name == "self" or name in kwargs or parameter.default is not inspect.Parameter.empty:
            continue
        if str(parameter.annotation) in ("bool", "<class 'bool'>"):
            kwargs[name] = False


def _relative_or_absolute(value: int) -> int:
    if 0 < value < 10**9:
        return int(time.time()) + value
    return value


class BridgeChatAdminMixin:
    @staticmethod
    def _build_codex_admin_rights_kwargs(rights: dict) -> dict:
        return {
            key: bool(rights[key])
            for key in CODEX_TG_ADMIN_RIGHT_KEYS
            if key in rights and isinstance(rights[key], bool)
        }

    @staticmethod
    def _build_codex_permission_kwargs(permissions: dict) -> dict:
        kwargs = {
            key: permissions[key]
            for key in CODEX_TG_PERMISSION_KEYS
            if key in permissions and isinstance(permissions[key], bool)
        }
        until_date = permissions.get("until_date")
        if until_date is not None:
            kwargs["until_date"] = until_date
        return kwargs

    def _filter_codex_edit_permissions_kwargs(self, kwargs: dict) -> dict:
        filtered = dict(kwargs or {})
        try:
            signature = inspect.signature(self.client.edit_permissions)
        except Exception:
            return filtered

        parameters = signature.parameters
        if any(
            parameter.kind == inspect.Parameter.VAR_KEYWORD
            for parameter in parameters.values()
        ):
            return filtered
        allowed = {
            name
            for name, parameter in parameters.items()
            if name not in {"self", "entity", "user"}
            and parameter.kind
            in {
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                inspect.Parameter.KEYWORD_ONLY,
            }
        }
        if not allowed:
            return filtered
        return {key: value for key, value in filtered.items() if key in allowed}

    async def _edit_codex_bridge_permissions(
        self, target_peer, user_entity=None, **permissions
    ):
        filtered = self._filter_codex_edit_permissions_kwargs(permissions)
        while True:
            try:
                if user_entity is None:
                    return await self.client.edit_permissions(target_peer, **filtered)
                return await self.client.edit_permissions(
                    target_peer, user_entity, **filtered
                )
            except TypeError as exc:
                match = re.search(
                    r"unexpected keyword argument ['\"]([^'\"]+)['\"]", str(exc or "")
                )
                if match and match.group(1) in filtered:
                    filtered.pop(match.group(1), None)
                    continue
                raise

    async def _run_codex_bridge_user_operation_batch(
        self, users: list, worker, *, parallel_limit=None
    ) -> tuple[list, list]:
        user_items = [user for user in (users or []) if user is not None]
        if not user_items:
            return [], []
        try:
            concurrency = int(parallel_limit or CODEX_TG_SEND_PARALLEL_LIMIT)
        except Exception:
            concurrency = CODEX_TG_SEND_PARALLEL_LIMIT
        concurrency = max(
            1, min(concurrency, CODEX_TG_SEND_PARALLEL_LIMIT, len(user_items))
        )
        semaphore = asyncio.Semaphore(concurrency)

        async def _guarded(user_entity):
            async with semaphore:
                try:
                    await worker(user_entity)
                    return True, user_entity, ""
                except Exception as exc:
                    return (
                        False,
                        user_entity,
                        self._format_codex_bridge_send_error_reason(exc),
                    )

        gathered = await asyncio.gather(*(_guarded(user) for user in user_items))
        successes = [user for ok, user, _reason in gathered if ok]
        failures = [(user, reason) for ok, user, reason in gathered if not ok]
        return successes, failures

    async def _auto_unmute_codex_bridge_users(
        self, target_peer, users: list, delay: float
    ):
        await asyncio.sleep(max(1.0, float(delay or 1.0)))
        for user_entity in list(users or []):
            with contextlib.suppress(Exception):
                await self._edit_codex_bridge_permissions(target_peer, user_entity)

    def _schedule_codex_bridge_auto_unmute(
        self, target_peer, users: list, until_date: int | None
    ) -> int:
        if not until_date:
            return 0
        delay = int(until_date) - int(time.time())
        if delay <= 0 or delay > 7 * 24 * 3600:
            return 0
        selected = list(users or [])
        if not selected:
            return 0
        self._spawn_background_task(
            self._auto_unmute_codex_bridge_users(target_peer, selected, delay)
        )
        return delay

    async def _call_codex_tl_request(self, request_cls, **kwargs):
        filtered_kwargs = dict(kwargs)
        with contextlib.suppress(Exception):
            signature = inspect.signature(request_cls)
            allowed = {
                name
                for name, parameter in signature.parameters.items()
                if name != "self" and parameter.kind != inspect.Parameter.VAR_KEYWORD
            }
            if allowed:
                filtered_kwargs = {
                    key: value for key, value in kwargs.items() if key in allowed
                }
            _fill_new_flags(signature, filtered_kwargs)
        return await self.client(request_cls(**filtered_kwargs))

    @staticmethod
    def _build_codex_tl_object(type_cls, **kwargs):
        filtered_kwargs = dict(kwargs)
        with contextlib.suppress(Exception):
            signature = inspect.signature(type_cls)
            allowed = {
                name
                for name, parameter in signature.parameters.items()
                if name != "self" and parameter.kind != inspect.Parameter.VAR_KEYWORD
            }
            if allowed:
                filtered_kwargs = {
                    key: value for key, value in kwargs.items() if key in allowed
                }
            _fill_new_flags(signature, filtered_kwargs)
        return type_cls(**filtered_kwargs)

    @staticmethod
    def _resolve_codex_bridge_expire_date(
        expire_date, expire_in_seconds=None
    ) -> int | None:
        if expire_in_seconds is not None:
            return int(time.time()) + int(expire_in_seconds)
        if expire_date is None:
            return None
        if isinstance(expire_date, int) and not isinstance(expire_date, bool):
            return _relative_or_absolute(expire_date)
        value = str(expire_date).strip()
        if not value:
            return None
        if value.lstrip("-").isdigit():
            return _relative_or_absolute(int(value))
        normalized = value.replace("Z", "+00:00")
        with contextlib.suppress(Exception):
            return int(datetime.fromisoformat(normalized).timestamp())
        raise ValueError(
            "telegram action field 'expire_date' must be a unix timestamp or ISO datetime"
        )

    async def _coerce_codex_bridge_peer_entity(self, target_peer):
        if isinstance(target_peer, (tg_types.User, tg_types.Channel, tg_types.Chat)):
            return target_peer
        if target_peer is None:
            req = _BRIDGE_REQUEST.get()
            active_chat = int(getattr(req, "chat_id", 0) or 0) if req is not None else 0
            if active_chat:
                target_peer = active_chat
            else:
                raise RuntimeError("Target chat/user not specified (target is required).")
        ref = target_peer
        if isinstance(ref, str):
            ref = ref.strip()
            if ref.lstrip("-").isdigit():
                ref = int(ref)
        try:
            entity = await self.client.get_entity(ref)
        except Exception as exc:
            raise RuntimeError(
                f"unsupported peer type for Telegram bridge action: {type(target_peer).__name__} ({exc})"
            ) from exc
        if isinstance(entity, (tg_types.User, tg_types.Channel, tg_types.Chat)):
            return entity
        raise RuntimeError(
            f"unsupported peer type for Telegram bridge action: {type(entity).__name__}"
        )

    @staticmethod
    def _extract_codex_bridge_invite_hash(value: str) -> str:
        raw = str(value or "").strip()
        if not raw:
            return ""
        invite_patterns = (
            r"(?:https?://)?t\.me/\+([A-Za-z0-9_-]+)",
            r"(?:https?://)?telegram\.me/\+([A-Za-z0-9_-]+)",
            r"(?:https?://)?t\.me/joinchat/([A-Za-z0-9_-]+)",
            r"(?:https?://)?telegram\.me/joinchat/([A-Za-z0-9_-]+)",
            r"^joinchat/([A-Za-z0-9_-]+)$",
            r"^\+([A-Za-z0-9_-]+)$",
        )
        for pattern in invite_patterns:
            match = re.search(pattern, raw, flags=re.IGNORECASE)
            if match:
                return match.group(1)
        return ""

    async def _join_codex_bridge_target(self, raw_target: str):
        target_value = str(raw_target or "").strip()
        invite_hash = self._extract_codex_bridge_invite_hash(target_value)
        if invite_hash:
            request_cls = getattr(
                tl_functions.messages, "ImportChatInviteRequest", None
            )
            if request_cls is None:
                raise RuntimeError(
                    "invite import is not supported by this Telegram client"
                )
            result = await self._call_codex_tl_request(request_cls, hash=invite_hash)
            for entity in getattr(result, "chats", []) or []:
                if isinstance(entity, (tg_types.Channel, tg_types.Chat)):
                    return entity
            return result

        entity = await self.client.get_entity(
            int(target_value) if target_value.lstrip("-").isdigit() else target_value
        )
        if isinstance(entity, tg_types.Channel):
            request_cls = getattr(tl_functions.channels, "JoinChannelRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "channel join is not supported by this Telegram client"
                )
            await self._call_codex_tl_request(request_cls, channel=entity)
            return entity
        if isinstance(entity, tg_types.Chat):
            return entity
        raise RuntimeError("unsupported join target")

    async def _leave_codex_bridge_target(self, target_peer):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if isinstance(target_peer, tg_types.Channel):
            request_cls = getattr(tl_functions.channels, "LeaveChannelRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "channel leave is not supported by this Telegram client"
                )
            await self._call_codex_tl_request(request_cls, channel=target_peer)
            return target_peer
        if isinstance(target_peer, tg_types.Chat):
            request_cls = getattr(tl_functions.messages, "DeleteChatUserRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "chat leave is not supported by this Telegram client"
                )
            await self._call_codex_tl_request(
                request_cls,
                chat_id=target_peer.id,
                user_id=self.me,
                revoke_history=False,
            )
            return target_peer
        raise RuntimeError("unsupported leave target")

    async def _set_codex_bridge_dialog_folder(self, target_peer, folder_id: int):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        edit_folder = getattr(self.client, "edit_folder", None)
        if callable(edit_folder):
            await edit_folder(target_peer, folder=folder_id)
            return
        request_cls = getattr(
            getattr(tl_functions, "folders", None), "EditPeerFoldersRequest", None
        )
        input_folder_peer_cls = getattr(tg_types, "InputFolderPeer", None)
        input_entity_getter = getattr(self.client, "get_input_entity", None)
        if (
            request_cls is None
            or input_folder_peer_cls is None
            or not callable(input_entity_getter)
        ):
            raise RuntimeError(
                "dialog folder editing is not supported by this Telegram client"
            )
        input_peer = await input_entity_getter(target_peer)
        await self._call_codex_tl_request(
            request_cls,
            folder_peers=[
                input_folder_peer_cls(peer=input_peer, folder_id=int(folder_id))
            ],
        )

    async def _list_codex_bridge_dialog_folders(self) -> str:
        request_cls = getattr(tl_functions.messages, "GetDialogFiltersRequest", None)
        if request_cls is None:
            return "<b>Dialog folders:</b>\n• This Telegram client does not support folder listing."
        result = await self._call_codex_tl_request(request_cls)
        raw_filters = getattr(result, "filters", None)
        if raw_filters is None and isinstance(result, (list, tuple)):
            raw_filters = result
        filters = list(raw_filters or [])
        lines = ["<b>Dialog folders:</b>"]
        shown = 0
        for item in filters:
            filter_id = getattr(item, "id", None)
            title = ""
            title_obj = getattr(item, "title", None)
            if isinstance(title_obj, str):
                title = title_obj
            elif title_obj is not None:
                with contextlib.suppress(Exception):
                    title = "".join(
                        getattr(part, "text", "")
                        for part in (getattr(title_obj, "text", None) or title_obj)
                        if getattr(part, "text", "")
                    )
            title = title or getattr(item, "title_noanimate", None) or "Unnamed"
            emoticon = str(getattr(item, "emoticon", None) or "").strip()
            line = f"• <code>{int(filter_id) if filter_id is not None else '?'}</code> · <b>{utils.escape_html(str(title))}</b>"
            if emoticon:
                line += f" · {utils.escape_html(emoticon)}"
            pinned = getattr(item, "pinned_peers", None) or []
            include = getattr(item, "include_peers", None) or []
            exclude = getattr(item, "exclude_peers", None) or []
            line += (
                f" · <code>pinned:{len(pinned)}</code>"
                f" · <code>include:{len(include)}</code>"
                f" · <code>exclude:{len(exclude)}</code>"
            )
            lines.append(line)
            shown += 1
        if shown == 0:
            lines.append("• No folders.")
        return "\n".join(lines)

    async def _set_codex_bridge_dialog_mute(
        self, target_peer, muted: bool, until_date=None
    ):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        request_cls = getattr(
            getattr(tl_functions, "account", None), "UpdateNotifySettingsRequest", None
        )
        input_notify_peer_cls = getattr(tg_types, "InputNotifyPeer", None)
        input_peer_notify_settings_cls = getattr(
            tg_types, "InputPeerNotifySettings", None
        )
        if (
            request_cls is None
            or input_notify_peer_cls is None
            or input_peer_notify_settings_cls is None
        ):
            raise RuntimeError(
                "dialog mute settings are not supported by this Telegram client"
            )
        input_entity_getter = getattr(self.client, "get_input_entity", None)
        input_peer = target_peer
        if callable(input_entity_getter):
            input_peer = await input_entity_getter(target_peer)
        mute_until = 0
        if muted:
            resolved_until = self._resolve_codex_bridge_expire_date(until_date)
            mute_until = int(resolved_until or (time.time() + 365 * 24 * 3600))
        settings = input_peer_notify_settings_cls(
            show_previews=None,
            silent=None,
            mute_until=mute_until,
            sound=None,
        )
        await self._call_codex_tl_request(
            request_cls,
            peer=input_notify_peer_cls(peer=input_peer),
            settings=settings,
        )

    async def _toggle_codex_bridge_dialog_pin(self, target_peer, pinned: bool):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        pin_dialog = getattr(self.client, "pin_dialog", None)
        if callable(pin_dialog):
            await pin_dialog(target_peer, pinned=bool(pinned))
            return
        request_cls = getattr(tl_functions.messages, "ToggleDialogPinRequest", None)
        if request_cls is None:
            raise RuntimeError(
                "dialog pin toggle is not supported by this Telegram client"
            )
        await self._call_codex_tl_request(
            request_cls,
            peer=target_peer,
            pinned=bool(pinned),
        )

    async def _mark_codex_bridge_dialog_unread(self, target_peer, unread: bool):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        request_cls = getattr(tl_functions.messages, "MarkDialogUnreadRequest", None)
        if request_cls is None:
            if not unread:
                await self.client.send_read_acknowledge(target_peer)
                return
            raise RuntimeError(
                "dialog unread toggle is not supported by this Telegram client"
            )
        await self._call_codex_tl_request(
            request_cls,
            peer=target_peer,
            unread=bool(unread),
        )

    async def _list_codex_bridge_join_requests(
        self, target_peer, limit: int = 20, link: str = ""
    ) -> dict:
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        request_cls = getattr(
            tl_functions.messages, "GetChatInviteImportersRequest", None
        )
        input_user_empty_cls = getattr(tg_types, "InputUserEmpty", None)
        if request_cls is None or input_user_empty_cls is None:
            raise RuntimeError(
                "join request listing is not supported by this Telegram client"
            )
        result = await self._call_codex_tl_request(
            request_cls,
            peer=target_peer,
            requested=True,
            subscription_expired=False,
            link=str(link or "").strip() or None,
            q="",
            offset_date=None,
            offset_user=input_user_empty_cls(),
            limit=max(1, min(int(limit or 20), 100)),
        )
        return {
            "peer": target_peer,
            "importers": list(getattr(result, "importers", None) or []),
            "users": list(getattr(result, "users", None) or []),
        }

    async def _build_codex_bridge_join_requests_summary(
        self, target_peer, limit: int = 20, link: str = ""
    ) -> str:
        payload = await self._list_codex_bridge_join_requests(
            target_peer, limit=limit, link=link
        )
        peer = payload["peer"]
        importers = list(payload.get("importers") or [])
        users_map = {
            int(getattr(user, "id", 0) or 0): user
            for user in (payload.get("users") or [])
            if getattr(user, "id", None) is not None
        }
        lines = [
            f"<b>Join requests in {utils.escape_html(get_display_name(peer) or 'chat')}:</b>"
        ]
        if link:
            lines.append(f"• Link: <code>{utils.escape_html(str(link))}</code>")
        lines.append(f"• join requests: <code>{len(importers)}</code>")
        if not importers:
            lines.append("• No active requests.")
            return "\n".join(lines)
        for importer in importers[: max(1, min(int(limit or 20), 50))]:
            user_id = int(getattr(importer, "user_id", 0) or 0)
            user = users_map.get(user_id)
            display_name = "Unknown"
            username = "-"
            if user is not None:
                display_name = get_display_name(user) or "Unknown"
                username = self._format_codex_bridge_username(user)
            date_value = getattr(importer, "date", None)
            date_text = (
                self._format_datetime_user_tz(date_value)
                if hasattr(date_value, "strftime")
                else "unknown time"
            )
            about_text = utils.escape_html(
                str(getattr(importer, "about", "") or "").strip()
            )
            line = (
                f"• <b>{utils.escape_html(display_name)}</b> · {utils.escape_html(username)} · "
                f"<code>{user_id}</code> · <code>{utils.escape_html(date_text)}</code>"
            )
            if about_text:
                line += f"\n  <blockquote expandable>{about_text[:700]}</blockquote>"
            lines.append(line)
        return "\n".join(lines)

    async def _handle_codex_bridge_join_request(
        self, target_peer, user_entity, approved: bool, link: str = ""
    ):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        request_cls = getattr(tl_functions.messages, "HideChatJoinRequestRequest", None)
        if request_cls is None:
            raise RuntimeError(
                "single join request moderation is not supported by this Telegram client"
            )
        await self._call_codex_tl_request(
            request_cls,
            peer=target_peer,
            user_id=user_entity,
            approved=bool(approved),
            link=str(link or "").strip() or None,
        )

    async def _handle_all_codex_bridge_join_requests(
        self, target_peer, approved: bool, link: str = ""
    ):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        request_cls = getattr(
            tl_functions.messages, "HideAllChatJoinRequestsRequest", None
        )
        if request_cls is None:
            raise RuntimeError(
                "bulk join request moderation is not supported by this Telegram client"
            )
        await self._call_codex_tl_request(
            request_cls,
            peer=target_peer,
            approved=bool(approved),
            link=str(link or "").strip() or None,
        )

    async def _invite_codex_bridge_users(self, target_peer, user_entities: list) -> int:
        if not user_entities:
            return 0
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if isinstance(target_peer, tg_types.Channel):
            await self.client(
                tl_functions.channels.InviteToChannelRequest(
                    channel=target_peer,
                    users=user_entities,
                )
            )
            return len(user_entities)
        if isinstance(target_peer, tg_types.Chat):
            invited = 0
            for user_entity in user_entities:
                await self.client(
                    tl_functions.messages.AddChatUserRequest(
                        chat_id=target_peer.id,
                        user_id=user_entity,
                        fwd_limit=0,
                    )
                )
                invited += 1
            return invited
        raise RuntimeError("unsupported invite target")

    async def _delete_codex_bridge_peer(self, target_peer) -> str:
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if isinstance(target_peer, tg_types.Channel):
            delete_channel_request = getattr(
                tl_functions.channels, "DeleteChannelRequest", None
            )
            leave_channel_request = getattr(
                tl_functions.channels, "LeaveChannelRequest", None
            )
            with contextlib.suppress(Exception):
                if delete_channel_request is not None:
                    await self._call_codex_tl_request(
                        delete_channel_request,
                        channel=target_peer,
                    )
                    return "deleted"
            with contextlib.suppress(Exception):
                if leave_channel_request is not None:
                    await self._call_codex_tl_request(
                        leave_channel_request,
                        channel=target_peer,
                    )
                    return "left"
        elif isinstance(target_peer, tg_types.Chat):
            delete_chat_user_request = getattr(
                tl_functions.messages, "DeleteChatUserRequest", None
            )
            with contextlib.suppress(Exception):
                if delete_chat_user_request is not None:
                    await self._call_codex_tl_request(
                        delete_chat_user_request,
                        chat_id=target_peer.id,
                        user_id=self.me,
                        revoke_history=True,
                    )
                    return "left"

        with contextlib.suppress(Exception):
            await self.client.delete_dialog(target_peer)
            return "deleted"
        raise RuntimeError("unable to delete or leave this Telegram peer")

    async def _delete_codex_bridge_history(
        self,
        target_peer,
        *,
        revoke: bool = False,
        just_clear: bool = True,
        max_id: int = 0,
    ) -> dict:
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        request_cls = getattr(tl_functions.messages, "DeleteHistoryRequest", None)
        if request_cls is None:
            raise RuntimeError(
                "history delete is not supported by this Telegram client"
            )
        total_deleted = 0
        loops = 0
        max_loops = 100
        while True:
            result = await self._call_codex_tl_request(
                request_cls,
                peer=target_peer,
                max_id=int(max_id or 0),
                revoke=bool(revoke),
                just_clear=bool(just_clear),
            )
            loops += 1
            pts_count = getattr(result, "pts_count", None)
            if isinstance(pts_count, int):
                total_deleted += pts_count
            offset = int(getattr(result, "offset", 0) or 0)
            if offset <= 0 or loops >= max_loops:
                break
        return {
            "peer": target_peer,
            "deleted": total_deleted,
            "loops": loops,
            "revoke": bool(revoke),
            "just_clear": bool(just_clear),
        }

    async def _edit_codex_bridge_peer_title(self, target_peer, title: str):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if isinstance(target_peer, tg_types.Channel):
            request_cls = getattr(tl_functions.channels, "EditTitleRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "channel title edit is not supported by this Telegram client"
                )
            await self._call_codex_tl_request(
                request_cls,
                channel=target_peer,
                title=title,
            )
            return
        if isinstance(target_peer, tg_types.Chat):
            request_cls = getattr(tl_functions.messages, "EditChatTitleRequest", None)
            if request_cls is None:
                raise RuntimeError(
                    "chat title edit is not supported by this Telegram client"
                )
            await self._call_codex_tl_request(
                request_cls,
                chat_id=target_peer.id,
                title=title,
            )
            return
        raise RuntimeError(
            f"unsupported peer type for title edit: {type(target_peer).__name__}"
        )

    async def _edit_codex_bridge_peer_about(self, target_peer, about: str):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        request_cls = getattr(tl_functions.messages, "EditChatAboutRequest", None)
        if request_cls is None:
            raise RuntimeError(
                "chat about edit is not supported by this Telegram client"
            )
        await self._call_codex_tl_request(
            request_cls,
            peer=target_peer,
            about=about,
        )

    async def _set_codex_bridge_peer_username(self, target_peer, username: str):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if not isinstance(target_peer, tg_types.Channel):
            raise RuntimeError(
                "username can only be changed for channels and supergroups"
            )
        request_cls = getattr(tl_functions.channels, "UpdateUsernameRequest", None)
        if request_cls is None:
            raise RuntimeError(
                "username update is not supported by this Telegram client"
            )
        await self._call_codex_tl_request(
            request_cls,
            channel=target_peer,
            username=username,
        )

    async def _toggle_codex_bridge_peer_forum(self, target_peer, enabled: bool):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        if not isinstance(target_peer, tg_types.Channel):
            raise RuntimeError(
                "forum mode is only available for channels and supergroups"
            )
        request_cls = getattr(tl_functions.channels, "ToggleForumRequest", None)
        if request_cls is None:
            raise RuntimeError("forum toggle is not supported by this Telegram client")
        await self._call_codex_tl_request(
            request_cls,
            channel=target_peer,
            enabled=enabled,
        )

    def _build_codex_bridge_reactions_payload(self, action: dict):
        if action.get("reactions_enabled") is False or action.get("reactions_mode") in {
            "off",
            "none",
            "disabled",
        }:
            return tg_types.ChatReactionsNone()
        if action.get("reactions_mode") in {"all", "full", "enabled"}:
            with contextlib.suppress(Exception):
                return tg_types.ChatReactionsAll()
            return tg_types.ChatReactionsAll(allow_custom=False)
        reactions = [
            item for item in (action.get("reactions") or []) if str(item).strip()
        ]
        if reactions:
            reaction_items = [
                tg_types.ReactionEmoji(emoticon=str(item).strip()) for item in reactions
            ]
            with contextlib.suppress(Exception):
                return tg_types.ChatReactionsSome(reactions=reaction_items)
            return tg_types.ChatReactionsSome(reaction_items)
        if action.get("reactions_enabled") is True:
            with contextlib.suppress(Exception):
                return tg_types.ChatReactionsAll()
            return tg_types.ChatReactionsAll(allow_custom=False)
        raise RuntimeError("no reaction settings provided")

    async def _set_codex_bridge_peer_reactions(self, target_peer, action: dict):
        target_peer = await self._coerce_codex_bridge_peer_entity(target_peer)
        reactions_payload = self._build_codex_bridge_reactions_payload(action)
        request_cls = getattr(
            tl_functions.messages, "SetChatAvailableReactionsRequest", None
        )
        if request_cls is None:
            request_cls = getattr(
                getattr(tl_functions, "channels", None),
                "SetChatAvailableReactionsRequest",
                None,
            )
        if request_cls is None:
            raise RuntimeError(
                "available reactions request is not supported by this Telegram client"
            )
        with contextlib.suppress(Exception):
            await self._call_codex_tl_request(
                request_cls,
                peer=target_peer,
                available_reactions=reactions_payload,
            )
            return
        await self._call_codex_tl_request(
            request_cls,
            peer=target_peer,
            reactions=reactions_payload,
        )
