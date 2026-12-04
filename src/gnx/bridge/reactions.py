"""Мост: реакции."""

import random
import contextlib
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_peer_id
from gnx.bridge.catalog import CODEX_TG_BATCH_ACTION_MAX_MATCHES, CODEX_TG_DEFAULT_RANDOM_REACTIONS


class BridgeReactionsMixin:
    @staticmethod
    def _build_codex_reaction_item(value: str):
        reaction_value = str(value or "").strip()
        if not reaction_value:
            return None
        if (
            reaction_value.lstrip("-").isdigit()
            and len(reaction_value.lstrip("-")) >= 5
        ):
            with contextlib.suppress(Exception):
                return tg_types.ReactionCustomEmoji(document_id=int(reaction_value))
        return tg_types.ReactionEmoji(emoticon=reaction_value)

    def _build_codex_message_reaction_pool(self, action: dict) -> list:
        pool = []
        explicit_reaction = str(action.get("reaction") or "").strip()
        if explicit_reaction and explicit_reaction.lower() != "random":
            pool.append(explicit_reaction)
        for value in action.get("reactions") or []:
            value_str = str(value or "").strip()
            if value_str and value_str not in pool:
                pool.append(value_str)
        random_mode = (
            bool(action.get("random_reaction")) or explicit_reaction.lower() == "random"
        )
        if not pool and random_mode:
            pool.extend(CODEX_TG_DEFAULT_RANDOM_REACTIONS)
        reaction_items = []
        seen = set()
        for value in pool:
            item = self._build_codex_reaction_item(value)
            if item is None:
                continue
            key = str(value)
            if key not in seen:
                seen.add(key)
                reaction_items.append(item)
        if not reaction_items:
            raise RuntimeError(
                "telegram_message_react does not have a valid reaction pool"
            )
        return reaction_items

    @staticmethod
    def _format_codex_reaction_item(item) -> str:
        emoticon = getattr(item, "emoticon", None)
        if emoticon:
            return str(emoticon)
        document_id = getattr(item, "document_id", None)
        if document_id is not None:
            return str(document_id)
        return "reaction"

    @staticmethod
    def _is_codex_message_reaction_clear(action: dict) -> bool:
        if bool(action.get("remove_reaction")):
            return True
        operation = str(action.get("operation") or "").strip().lower()
        if operation in {"remove", "clear", "delete", "unset", "off"}:
            return True
        reaction = str(action.get("reaction") or "").strip().lower()
        return reaction in {"remove", "clear", "delete", "unset", "off", "none", "null"}

    def _pick_codex_message_reaction_items(self, action: dict, index: int = 0) -> list:
        if self._is_codex_message_reaction_clear(action):
            return []
        pool = self._build_codex_message_reaction_pool(action)
        random_mode = (
            bool(action.get("random_reaction"))
            or str(action.get("reaction") or "").strip().lower() == "random"
        )
        if random_mode:
            return [random.choice(pool)]
        if len(pool) == 1:
            return [pool[0]]
        return [pool[index % len(pool)]]

    async def _send_codex_message_reaction(
        self, peer, message_id: int, reaction_items: list
    ):
        request_cls = getattr(tl_functions.messages, "SendReactionRequest", None)
        if request_cls is None:
            raise RuntimeError(
                "message reactions are not supported by this Telegram client"
            )
        set_variants = (
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reaction": reaction_items,
                "add_to_recent": True,
                "big": False,
            },
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reaction": reaction_items,
                "add_to_recent": True,
            },
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reaction": reaction_items,
            },
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reactions": reaction_items,
                "add_to_recent": True,
                "big": False,
            },
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reactions": reaction_items,
            },
        )
        clear_variants = (
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reaction": [],
                "add_to_recent": False,
                "big": False,
            },
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reaction": [],
            },
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reactions": [],
                "add_to_recent": False,
                "big": False,
            },
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reactions": [],
            },
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reaction": None,
            },
            {
                "peer": peer,
                "msg_id": int(message_id),
                "reactions": None,
            },
        )

        async def _try_variants(variants):
            last_error = None
            for kwargs in variants:
                try:
                    return await self._call_codex_tl_request(request_cls, **kwargs)
                except Exception as e:
                    last_error = e
            raise last_error or RuntimeError("failed to send reaction")

        if not reaction_items:
            await _try_variants(clear_variants)
            return

        try:
            await _try_variants(set_variants)
            return
        except Exception:
            with contextlib.suppress(Exception):
                await _try_variants(clear_variants)
            await _try_variants(set_variants)

    def _build_codex_reaction_filter_values(self, action: dict) -> set[str]:
        values = set()
        explicit_reaction = str(action.get("reaction") or "").strip()
        if explicit_reaction and explicit_reaction.lower() not in {
            "random",
            "remove",
            "clear",
            "delete",
            "unset",
            "off",
            "none",
            "null",
        }:
            values.add(explicit_reaction)
        for item in action.get("reactions") or []:
            value = str(item or "").strip()
            if value:
                values.add(value)
        return values

    def _codex_message_peer_reaction_matches_filter(
        self, peer_reaction, allowed_values: set[str]
    ) -> bool:
        if not allowed_values:
            return True
        reaction_obj = getattr(peer_reaction, "reaction", None) or peer_reaction
        return self._format_codex_reaction_item(reaction_obj) in allowed_values

    @staticmethod
    def _resolve_codex_reactor_message_total(
        action: dict, matches_count: int, *, explicit_ids: bool = False
    ) -> int:
        if matches_count <= 0:
            return 0
        total = 1
        if action.get("batch_all"):
            total = matches_count
        elif (
            isinstance(action.get("batch_count"), int) and action.get("batch_count") > 0
        ):
            total = min(matches_count, int(action.get("batch_count")))
        elif isinstance(action.get("batch_min"), int) or isinstance(
            action.get("batch_max"), int
        ):
            batch_min = int(action.get("batch_min") or action.get("batch_max") or 1)
            batch_max = int(
                action.get("batch_max") or action.get("batch_min") or batch_min
            )
            if batch_min > batch_max:
                batch_min, batch_max = batch_max, batch_min
            total = min(matches_count, random.randint(batch_min, batch_max))
        elif explicit_ids and matches_count > 1:
            total = matches_count
        implicit_limit_batch = (
            isinstance(action.get("limit"), int)
            and int(action.get("limit")) > 1
            and (
                bool(action.get("reply_to_source"))
                or not str(action.get("query") or "").strip()
            )
        )
        if total <= 1 and implicit_limit_batch:
            total = min(matches_count, int(action.get("limit") or 1))
        return max(1, total)

    async def _resolve_codex_message_reactor_users(
        self,
        peer,
        message,
        action: dict,
        *,
        max_users: int = CODEX_TG_BATCH_ACTION_MAX_MATCHES,
    ) -> list:
        message_id = int(getattr(message, "id", 0) or 0)
        if not message_id:
            return []
        allowed_values = self._build_codex_reaction_filter_values(action)
        result_users = {}
        reaction_entries = []

        request_cls = getattr(
            tl_functions.messages, "GetMessageReactionsListRequest", None
        )
        request_reaction = None
        if len(allowed_values) == 1:
            with contextlib.suppress(Exception):
                request_reaction = self._build_codex_reaction_item(
                    next(iter(allowed_values))
                )

        if request_cls is not None:
            offset = None
            page_limit = max(
                1, min(int(max_users or CODEX_TG_BATCH_ACTION_MAX_MATCHES), 100)
            )
            with contextlib.suppress(Exception):
                while len(reaction_entries) < max_users:
                    result = await self._call_codex_tl_request(
                        request_cls,
                        peer=peer,
                        id=message_id,
                        reaction=request_reaction,
                        offset=offset,
                        limit=min(page_limit, max_users - len(reaction_entries)),
                    )
                    users_map = {
                        int(getattr(user, "id", 0) or 0): user
                        for user in (getattr(result, "users", None) or [])
                        if isinstance(user, tg_types.User)
                        and getattr(user, "id", None) is not None
                    }
                    chunk = list(getattr(result, "reactions", None) or [])
                    if allowed_values and request_reaction is None:
                        chunk = [
                            entry
                            for entry in chunk
                            if self._codex_message_peer_reaction_matches_filter(
                                entry, allowed_values
                            )
                        ]
                    reaction_entries.extend(chunk)
                    for entry in chunk:
                        peer_ref = getattr(entry, "peer_id", None)
                        if peer_ref is None:
                            continue
                        with contextlib.suppress(Exception):
                            peer_id = int(get_peer_id(peer_ref))
                            entity = users_map.get(peer_id)
                            if isinstance(entity, tg_types.User):
                                result_users[peer_id] = entity
                    offset = getattr(result, "next_offset", None)
                    if not chunk or not offset:
                        break

        if not result_users:
            recent_reactions = list(
                getattr(getattr(message, "reactions", None), "recent_reactions", None)
                or []
            )
            if allowed_values:
                recent_reactions = [
                    entry
                    for entry in recent_reactions
                    if self._codex_message_peer_reaction_matches_filter(
                        entry, allowed_values
                    )
                ]
            for entry in recent_reactions[:max_users]:
                peer_ref = getattr(entry, "peer_id", None)
                if peer_ref is None:
                    continue
                with contextlib.suppress(Exception):
                    entity = await self.client.get_entity(peer_ref)
                    if isinstance(entity, tg_types.User):
                        result_users[int(get_peer_id(entity))] = entity

        me_id = int(getattr(self.me, "id", 0) or 0)
        return [
            entity
            for peer_id, entity in list(result_users.items())[:max_users]
            if isinstance(entity, tg_types.User) and peer_id != me_id
        ]

    async def _collect_codex_reaction_user_targets(
        self,
        current_chat_id: int,
        action: dict,
        *,
        reply_to_source: int = None,
        reply_user_ref: str = None,
    ) -> tuple[list, dict]:
        search_action = self._build_codex_message_source_action(action)
        matches, explicit_ids = await self._collect_codex_batch_message_targets(
            current_chat_id,
            search_action,
            reply_to_source=(
                reply_to_source if search_action.get("reply_to_source") else None
            ),
            reply_user_ref=reply_user_ref,
            default_limit=max(15, int(action.get("batch_count") or 0) * 2 or 15),
        )
        if not matches:
            return [], {
                "kind": "reactions",
                "messages": [],
                "message_count": 0,
                "reactor_count": 0,
                "source_peer": None,
            }

        message_total = self._resolve_codex_reactor_message_total(
            action,
            len(matches),
            explicit_ids=explicit_ids,
        )
        selected_matches = matches[:message_total]
        users = []
        seen = set()
        for item in selected_matches:
            reactors = await self._resolve_codex_message_reactor_users(
                item["peer"],
                item["message"],
                action,
            )
            for entity in reactors:
                peer_id = int(get_peer_id(entity))
                if peer_id in seen:
                    continue
                seen.add(peer_id)
                users.append(entity)
                if len(users) >= CODEX_TG_BATCH_ACTION_MAX_MATCHES:
                    break
            if len(users) >= CODEX_TG_BATCH_ACTION_MAX_MATCHES:
                break

        source_peer = None
        if selected_matches:
            unique_peer_ids = {
                int(get_peer_id(item["peer"]))
                for item in selected_matches
                if item.get("peer") is not None
            }
            if len(unique_peer_ids) == 1:
                source_peer = selected_matches[0].get("peer")

        return users, {
            "kind": "reactions",
            "messages": selected_matches,
            "message_count": len(selected_matches),
            "reactor_count": len(users),
            "source_peer": source_peer,
        }
