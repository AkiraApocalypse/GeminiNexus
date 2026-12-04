"""Мост: поиск чата или человека по названию."""

import re
import time
import contextlib
import difflib
from heroku import utils
from herokutl import types as tg_types
from herokutl.tl import functions as tl_functions
from herokutl.utils import get_display_name, get_peer_id
from gnx.bridge.catalog import BridgeActionError, CODEX_TG_CYR_TO_LAT_MAP, _BRIDGE_REQUEST


class BridgeTargetsMixin:
    @staticmethod
    def _normalize_codex_bridge_match_key(value: str) -> str:
        return re.sub(r"\s+", " ", str(value or "").strip().lower())

    def _transliterate_codex_bridge_text(self, value: str) -> str:
        text = str(value or "")
        return "".join(
            CODEX_TG_CYR_TO_LAT_MAP.get(char.lower(), char.lower()) for char in text
        )

    def _reverse_transliterate_codex_bridge_text(self, value: str) -> str:
        if not hasattr(self, "_lat_to_cyr_map"):
            multi_map = {}
            single_map = {}
            for cyr, lat in CODEX_TG_CYR_TO_LAT_MAP.items():
                if not lat:
                    continue
                if len(lat) > 1:
                    multi_map[lat] = cyr
                else:
                    single_map[lat] = cyr
            self._lat_to_cyr_map = (multi_map, single_map)
        multi_map, single_map = self._lat_to_cyr_map
        text = str(value or "").lower()
        result = []
        i = 0
        while i < len(text):
            matched = False
            for length in (3, 2):
                chunk = text[i : i + length]
                if chunk in multi_map:
                    result.append(multi_map[chunk])
                    i += length
                    matched = True
                    break
            if not matched:
                result.append(single_map.get(text[i], text[i]))
                i += 1
        return "".join(result)

    @staticmethod
    def _simplify_codex_bridge_match_text(
        value: str, *, drop_digits: bool = False
    ) -> str:
        raw = str(value or "")
        simplified = "".join(char for char in raw if char.isalnum())
        if drop_digits:
            simplified = "".join(char for char in simplified if not char.isdigit())
        return simplified

    @staticmethod
    def _codex_bridge_common_prefix_len(left: str, right: str) -> int:
        size = 0
        for lch, rch in zip(str(left or ""), str(right or "")):
            if lch != rch:
                break
            size += 1
        return size

    def _build_codex_bridge_query_variants(self, value: str) -> list[str]:
        raw = str(value or "").strip()
        variants = []
        seen = set()

        def add_variant(candidate: str):
            normalized = self._normalize_codex_bridge_match_key(candidate)
            if normalized and normalized not in seen:
                seen.add(normalized)
                variants.append(normalized)

        add_variant(raw)
        if raw.startswith("@"):
            add_variant(raw[1:])
        transliterated = self._transliterate_codex_bridge_text(raw)
        add_variant(transliterated)
        if transliterated.startswith("@"):
            add_variant(transliterated[1:])
        reverse_translit = self._reverse_transliterate_codex_bridge_text(raw)
        add_variant(reverse_translit)
        base_snapshot = list(variants)
        for candidate in base_snapshot:
            simplified = self._simplify_codex_bridge_match_text(candidate)
            add_variant(simplified)
            simplified_alpha = self._simplify_codex_bridge_match_text(
                candidate, drop_digits=True
            )
            add_variant(simplified_alpha)
            for expanded in self._expand_codex_bridge_name_forms(candidate):
                add_variant(expanded)
        return variants

    @staticmethod
    def _expand_codex_bridge_name_forms(value: str) -> list[str]:
        raw = str(value or "").strip().lower()
        if not raw:
            return []
        variants = []
        seen = set()

        def add_variant(candidate: str):
            normalized = re.sub(r"\s+", " ", str(candidate or "").strip().lower())
            if len(normalized) >= 4 and normalized not in seen and normalized != raw:
                seen.add(normalized)
                variants.append(normalized)

        suffix_patterns = (
            r"(?:айчика|айчику|айчиком|айчике|айчик)$",
            r"(?:чика|чику|чиком|чике|чик)$",
            r"(?:ушка|ушке|ушку|ушкой|ушек|ушкам|ушками|ушках)$",
            r"(?:ика|ику|иком|ике|иков|икам|иками|иках|ик)$",
            r"(?:aichika|aichiku|aichikom|aichike|aichik)$",
            r"(?:chika|chiku|chikom|chike|chik)$",
            r"(?:ushka|ushke|ushku|ushkoy|ushek|ushkam|ushkami)$",
            r"(?:ika|iku|ikom|ike|ikov|ikam|ikami|ikah|ik)$",
            r"(?:а|у|е|и|ы|ю|я|й|ой|ом|ем)$",
            r"(?:a|u|e|i|y|ya|yu|ye|iy|yi|oy|om|em)$",
        )
        queue = [raw]
        while queue:
            current = queue.pop(0)
            for pattern in suffix_patterns:
                stripped = re.sub(pattern, "", current, flags=re.IGNORECASE)
                if stripped != current and len(stripped) >= 4:
                    add_variant(stripped)
                    if stripped not in queue:
                        queue.append(stripped)

        for candidate in [raw, *variants]:
            add_variant(candidate.replace("ay", "ai"))
            add_variant(candidate.replace("ai", "ay"))
            add_variant(candidate.replace("ya", "ia"))
            add_variant(candidate.replace("ia", "ya"))
            add_variant(candidate.replace("iy", "i"))
            add_variant(candidate.replace("yi", "i"))
        return variants

    def _codex_bridge_match_fields(
        self, fields: list[str], query_variants: list[str], exact_id: str = ""
    ) -> bool:
        candidates = []
        for field in fields:
            normalized = self._normalize_codex_bridge_match_key(field)
            if normalized:
                candidates.append(normalized)
            transliterated = self._normalize_codex_bridge_match_key(
                self._transliterate_codex_bridge_text(field)
            )
            if transliterated and transliterated not in candidates:
                candidates.append(transliterated)
            simplified = self._normalize_codex_bridge_match_key(
                self._simplify_codex_bridge_match_text(field)
            )
            if simplified and simplified not in candidates:
                candidates.append(simplified)
            simplified_alpha = self._normalize_codex_bridge_match_key(
                self._simplify_codex_bridge_match_text(field, drop_digits=True)
            )
            if simplified_alpha and simplified_alpha not in candidates:
                candidates.append(simplified_alpha)
        if not candidates:
            return False
        for variant in query_variants:
            if exact_id and variant == exact_id:
                return True
            for candidate in candidates:
                if variant in candidate or candidate in variant:
                    return True
                common_prefix = self._codex_bridge_common_prefix_len(variant, candidate)
                if common_prefix >= 6:
                    return True
                shorter = min(len(variant), len(candidate))
                if shorter >= 7 and common_prefix >= max(5, shorter - 2):
                    return True
                if difflib.SequenceMatcher(None, variant, candidate).ratio() >= 0.78:
                    return True
        return False

    def _score_codex_bridge_entity_match(
        self, entity, raw_query: str, *, prefer_users: bool = False
    ) -> tuple:
        query_variants = self._build_codex_bridge_query_variants(raw_query)
        raw_candidates = [
            get_display_name(entity) or "",
            getattr(entity, "title", None) or "",
            getattr(entity, "username", None) or "",
            str(int(get_peer_id(entity))),
        ]
        candidates = []
        for candidate in raw_candidates:
            normalized = self._normalize_codex_bridge_match_key(candidate)
            if normalized:
                candidates.append(normalized)
            transliterated = self._normalize_codex_bridge_match_key(
                self._transliterate_codex_bridge_text(candidate)
            )
            if transliterated and transliterated not in candidates:
                candidates.append(transliterated)
            reverse_translit = self._normalize_codex_bridge_match_key(
                self._reverse_transliterate_codex_bridge_text(candidate)
            )
            if reverse_translit and reverse_translit not in candidates:
                candidates.append(reverse_translit)
            simplified = self._normalize_codex_bridge_match_key(
                self._simplify_codex_bridge_match_text(candidate)
            )
            if simplified and simplified not in candidates:
                candidates.append(simplified)
            simplified_alpha = self._normalize_codex_bridge_match_key(
                self._simplify_codex_bridge_match_text(candidate, drop_digits=True)
            )
            if simplified_alpha and simplified_alpha not in candidates:
                candidates.append(simplified_alpha)
        best = 9
        best_ratio = 0.0
        for query in query_variants:
            for candidate in candidates:
                if candidate == query:
                    best = min(best, 0)
                elif candidate.startswith(query) or query.startswith(candidate):
                    best = min(best, 1)
                elif query in candidate or candidate in query:
                    best = min(best, 2)
                elif best > 2:
                    query_words = set(query.split())
                    candidate_words = set(candidate.split())
                    if query_words and query_words <= candidate_words:
                        best = min(best, 2)
                    elif (
                        len(query_words) >= 2
                        and len(query_words & candidate_words) >= len(query_words) - 1
                    ):
                        best = min(best, 3)
                if best > 2:
                    common_prefix = self._codex_bridge_common_prefix_len(
                        query, candidate
                    )
                    if common_prefix >= 6:
                        best = min(best, 2)
                    elif min(len(query), len(candidate)) >= 7 and common_prefix >= 5:
                        best = min(best, 3)
                    best_ratio = max(
                        best_ratio,
                        difflib.SequenceMatcher(None, query, candidate).ratio(),
                    )
        if best == 9:
            if best_ratio >= 0.92:
                best = 3
            elif best_ratio >= 0.84:
                best = 4
            elif best_ratio >= 0.76:
                best = 5
        if prefer_users:
            kind_bias = 0 if isinstance(entity, tg_types.User) else 1
        else:
            kind_bias = (
                0 if isinstance(entity, (tg_types.Channel, tg_types.Chat)) else 1
            )
        title = self._normalize_codex_bridge_match_key(get_display_name(entity) or "")
        return (best, kind_bias, len(title) or 9999, title)

    async def _find_codex_bridge_target_entity(
        self,
        raw_target: str,
        current_chat_id: int = None,
        *,
        account_wide: bool = False,
        prefer_users: bool = False,
    ):
        query = str(raw_target or "").strip()
        if not query:
            return None
        candidates = await self._search_codex_bridge_entities(
            query,
            current_chat_id,
            limit=15,
            account_wide=account_wide,
        )
        if not candidates and query.startswith("@"):
            candidates = await self._search_codex_bridge_entities(
                query[1:],
                current_chat_id,
                limit=15,
                account_wide=account_wide,
            )
        if not candidates:
            return None
        scored = sorted(
            candidates,
            key=lambda entity: self._score_codex_bridge_entity_match(
                entity,
                query,
                prefer_users=prefer_users,
            ),
        )
        if (
            self._score_codex_bridge_entity_match(
                scored[0], query, prefer_users=prefer_users
            )[0]
            >= 9
        ):
            return None
        return scored[0]

    @staticmethod
    def _normalize_codex_bridge_target_alias(value: str) -> str:
        return re.sub(
            r"[\s_\-]+", "", str(value or "").strip().lower().replace("ё", "е")
        )

    def _is_codex_bridge_saved_messages_target(self, value: str) -> bool:
        normalized = self._normalize_codex_bridge_target_alias(value)
        return normalized in {
            "me",
            "self",
            "myself",
            "saved",
            "savedmessages",
            "favorites",
            "favourites",
            "favs",
            "избранное",
            "избранка",
            "избранку",
            "сохраненное",
            "сохраненные",
            "сохраненки",
            "сохраненка",
            "сейвы",
        }

    def _is_codex_bridge_self_id(self, value) -> bool:
        try:
            target_id = abs(int(str(value).strip()))
        except Exception:
            return False
        me_entity = getattr(self, "me", None)
        ids = {
            abs(int(getattr(me_entity, "id", 0) or 0)),
        }
        with contextlib.suppress(Exception):
            ids.add(abs(int(get_peer_id(me_entity))))
        ids.discard(0)
        return bool(target_id in ids)

    def _is_codex_bridge_current_chat_id(
        self, value, current_chat_id: int = None
    ) -> bool:
        if current_chat_id is None:
            return False
        try:
            return abs(int(str(value).strip())) == abs(int(current_chat_id))
        except Exception:
            return False

    def _get_codex_bridge_saved_messages_entity(self):
        return getattr(self, "me", None) or "me"

    async def _cached_get_entity(self, key):
        if isinstance(key, str) and self._is_codex_bridge_saved_messages_target(key):
            return self._get_codex_bridge_saved_messages_entity()
        if self._is_codex_bridge_self_id(key):
            return self._get_codex_bridge_saved_messages_entity()
        now = time.time()
        if now - getattr(self, "_codex_bridge_entity_cache_ts", 0.0) > 60.0:
            self._codex_bridge_entity_cache = {}
            self._codex_bridge_entity_cache_ts = now
        cache = getattr(self, "_codex_bridge_entity_cache", None)
        if cache is None:
            cache = {}
            self._codex_bridge_entity_cache = cache
        cache_key = repr(key)
        cached = cache.get(cache_key)
        if cached is not None:
            return cached
        entity = await self.client.get_entity(key)
        cache[cache_key] = entity
        return entity

    async def _resolve_codex_telegram_target(
        self, current_chat_id: int, raw_target: str, reply_user_ref: str = None
    ):
        resolved = await self._resolve_codex_telegram_target_unchecked(current_chat_id, raw_target, reply_user_ref)
        if _BRIDGE_REQUEST.get() is not None:
            key = None
            with contextlib.suppress(TypeError, ValueError):
                key = self._bridge_chat_key(resolved[0])
            if key and key in self._bridge_secret_chat_keys():
                raise BridgeActionError(
                    "SECRET_CHAT",
                    "Refused: this is Heroku's own service channel (database backups with keys, logs) - the bridge "
                    "never reads or writes it. Nothing was done.",
                )
        return resolved

    async def _resolve_codex_telegram_target_unchecked(
        self, current_chat_id: int, raw_target: str, reply_user_ref: str = None
    ):
        target = str(raw_target or "current_chat").strip()
        user_id_from_link = self._extract_codex_user_id_from_link(target)
        if user_id_from_link:
            try:
                entity = await self._cached_get_entity(user_id_from_link)
                label = get_display_name(entity) or str(user_id_from_link)
                return entity, label, False
            except Exception:
                if current_chat_id:
                    with contextlib.suppress(Exception):
                        async for participant in self.client.iter_participants(current_chat_id, limit=300):
                            if getattr(participant, "id", None) == user_id_from_link:
                                label = get_display_name(participant) or str(user_id_from_link)
                                return participant, label, False
                target = str(user_id_from_link)
        tme_match = re.match(
            r"(?:https?://)?(?:t\.me|telegram\.me)/(?:@)?(\+[A-Za-z0-9_-]+|c/(\d+)(?:/(\d+))?|([A-Za-z][A-Za-z0-9_]{3,})(?:/(\d+))?)",
            target,
        )
        if tme_match:
            if tme_match.group(2):
                target = f"-100{tme_match.group(2)}"
            elif tme_match.group(4):
                target = tme_match.group(4)
            elif tme_match.group(1) and tme_match.group(1).startswith("+"):
                invite_hash = tme_match.group(1)[1:]
                try:
                    check_result = await self.client(
                        tl_functions.messages.CheckChatInviteRequest(hash=invite_hash)
                    )
                    if hasattr(check_result, "chat") and check_result.chat:
                        entity = check_result.chat
                        peer_id = int(get_peer_id(entity))
                        label = get_display_name(entity) or str(peer_id)
                        return entity, label, False
                    elif hasattr(check_result, "title"):
                        raise RuntimeError(
                            f"Invite link resolves to '{check_result.title}' but you need to join first. "
                            "Use telegram_chat_join action with this invite link."
                        )
                except RuntimeError:
                    raise
                except Exception:
                    raise RuntimeError(
                        f"Cannot resolve invite link +{invite_hash}. "
                        "The link may be invalid or expired. Use telegram_chat_join to join first."
                    )
        if target.lower() in {
            "reply_user",
            "reply_sender",
            "replied_user",
            "reply_author",
        }:
            target = str(
                reply_user_ref
                or self._get_codex_reply_user_ref(None, chat_id=current_chat_id)
                or ""
            ).strip()
            if not target:
                raise RuntimeError(
                    self.strings["codex_tg_action_target_not_found"].format(
                        utils.escape_html("reply_user")
                    )
                )
        _target_alias = self._normalize_codex_bridge_target_alias(target)
        if _target_alias in {
            "",
            "current",
            "currentchat",
            "thischat",
            "here",
            "сюда",
            "этотчат",
            "текущий",
            "текущийчат",
            "здесь",
            "тут",
            "chat",
            "чат",
            "вчат",
            "беседа",
            "вбеседу",
            "группа",
            "вгруппу",
        }:
            if self._is_codex_bridge_self_id(current_chat_id) and _target_alias in {
                "chat",
                "чат",
                "вчат",
                "беседа",
                "вбеседу",
                "группа",
                "вгруппу",
            }:
                raise RuntimeError(
                    "Команда вызвана в 'Избранном' (Saved Messages). "
                    "Укажите точное название или ID чата, так как в Избранном нет текущей группы."
                )
            entity = (
                self._get_codex_bridge_saved_messages_entity()
                if self._is_codex_bridge_self_id(current_chat_id)
                else current_chat_id
            )
            with contextlib.suppress(Exception):
                entity = await self._cached_get_entity(current_chat_id)
            return entity, "current_chat", True

        if self._is_codex_bridge_saved_messages_target(
            target
        ) or self._is_codex_bridge_self_id(target):
            return (
                self._get_codex_bridge_saved_messages_entity(),
                "saved_messages",
                self._is_codex_bridge_current_chat_id(target, current_chat_id),
            )

        if self._is_codex_bridge_current_chat_id(target, current_chat_id):
            entity = current_chat_id
            with contextlib.suppress(Exception):
                entity = await self._cached_get_entity(current_chat_id)
            return entity, "current_chat", True

        lookup_key = int(target) if re.fullmatch(r"-?\d+", target) else target
        try:
            entity = await self._cached_get_entity(lookup_key)
        except Exception:
            if isinstance(lookup_key, int) and current_chat_id and lookup_key > 0:
                with contextlib.suppress(Exception):
                    async for participant in self.client.iter_participants(current_chat_id, limit=300):
                        if getattr(participant, "id", None) == lookup_key:
                            label = get_display_name(participant) or str(lookup_key)
                            return participant, label, False
            entity = await self._find_codex_bridge_target_entity(
                target, current_chat_id
            )
            if not entity and " " not in target:
                stripped = re.sub(r"[уюаяеиоыёьъ]+$", "", target)
                if stripped and len(stripped) >= 3 and stripped != target:
                    entity = await self._find_codex_bridge_target_entity(
                        stripped, current_chat_id
                    )
            if not entity:
                raise RuntimeError(
                    self.strings["codex_tg_action_target_not_found"].format(
                        utils.escape_html(target)
                    )
                )

        peer_id = int(get_peer_id(entity))
        label = (
            get_display_name(entity)
            or getattr(entity, "username", None)
            or str(peer_id)
        )
        return entity, label, False

    async def _resolve_codex_bridge_user(
        self,
        raw_user: str,
        target=None,
        reply_user_ref: str = None,
        *,
        current_chat_id: int | None = None,
        account_wide: bool = False,
    ):
        user_value = str(raw_user or "").strip()
        if user_value.lower() in {
            "reply_user",
            "reply_sender",
            "replied_user",
            "reply_author",
        }:
            user_value = str(reply_user_ref or "").strip()
        if not user_value:
            raise RuntimeError(
                self.strings["codex_tg_action_target_denied"].format(
                    utils.escape_html("empty user")
                )
            )
        user_id_from_link = self._extract_codex_user_id_from_link(user_value)
        if user_id_from_link:
            user_value = str(user_id_from_link)
        lookup_key = int(user_value) if re.fullmatch(r"-?\d+", user_value) else user_value
        try:
            entity = await self._cached_get_entity(lookup_key)
        except Exception:
            found_user = None
            if isinstance(lookup_key, int) and lookup_key > 0:
                search_peers = [p for p in (target, current_chat_id) if p is not None]
                for s_peer in search_peers:
                    with contextlib.suppress(Exception):
                        async for participant in self.client.iter_participants(s_peer, limit=300):
                            if getattr(participant, "id", None) == lookup_key:
                                found_user = participant
                                break
                    if found_user:
                        break
            if found_user:
                entity = found_user
            else:
                candidates = await self._search_codex_bridge_entities(
                    user_value,
                    current_chat_id if account_wide else None,
                    target=target,
                    limit=15,
                    account_wide=account_wide,
                )
                user_candidates = [
                    candidate
                    for candidate in candidates
                    if isinstance(candidate, tg_types.User)
                ]
                if not user_candidates:
                    raise RuntimeError(
                        self.strings["codex_tg_action_target_not_found"].format(
                            utils.escape_html(user_value)
                        )
                    )
                entity = sorted(
                    user_candidates,
                    key=lambda candidate: self._score_codex_bridge_entity_match(
                        candidate, user_value
                    ),
                )[0]
        peer_id = int(get_peer_id(entity))
        if peer_id == int(getattr(self.me, "id", 0) or 0):
            raise RuntimeError(
                self.strings["codex_tg_action_target_denied"].format(
                    utils.escape_html(user_value)
                )
            )
        if not isinstance(entity, tg_types.User):
            raise RuntimeError(
                self.strings["codex_tg_action_target_not_found"].format(
                    utils.escape_html(user_value)
                )
            )
        return entity
