"""Мост: выполнение действия."""

import re
import os
import asyncio
import contextlib
import copy
from gnx.bridge.catalog import BridgeActionError, BridgeResult, _BRIDGE_REQUEST
from ..base import logger


class BridgeExecuteMixin:
    async def _execute_custom_mcp_tool(self, tool: dict, args: dict, current_chat_id: int) -> BridgeResult:
        mgr = getattr(self, "custom_mcp", None)
        if mgr is None:
            raise BridgeActionError("UNAVAILABLE", "Custom MCP manager is not initialized")

        async def _resolve_peer(ref):
            if isinstance(ref, str):
                s = ref.strip()
                if s.lower() in {"me", "self"}:
                    return await self.client.get_input_entity("me")
                if s.lower() in {"here", "current_chat", "chat"} and current_chat_id:
                    return await self.client.get_input_entity(int(current_chat_id))
                if s.lstrip("-").isdigit():
                    return await self.client.get_input_entity(int(s))
                return await self.client.get_input_entity(s)
            if isinstance(ref, int):
                return await self.client.get_input_entity(ref)
            return ref

        async def _bridge_exec(act_payload: dict):
            sub_res = await self._execute_codex_telegram_action(
                current_chat_id=current_chat_id,
                action=dict(act_payload or {}),
                user_request_text=f"custom_mcp:{tool.get('name')}",
            )
            return {
                "ok": getattr(sub_res, "ok", True) is not False,
                "status": getattr(sub_res, "status", None),
                "text": str(sub_res),
                "data": getattr(sub_res, "data", {}),
                "effect": getattr(sub_res, "effect", "read"),
            }

        try:
            res = await mgr.execute_tool(
                tool,
                args,
                bridge_exec_fn=_bridge_exec,
                client=self.client,
                chat_id=current_chat_id,
                resolve_peer_fn=_resolve_peer,
                http_session_factory=self._aiohttp_session,
            )
        except PermissionError as exc:
            raise BridgeActionError("SECURITY_BLOCKED", str(exc)) from exc
        return BridgeResult(
            str(res.get("text") or ""),
            data=res.get("data") if isinstance(res.get("data"), dict) else {"result": res.get("data")},
            ok=bool(res.get("ok", True)),
            status=res.get("status") if res.get("status") in ("success", "error", "partial", "unknown") else None,
            effect=str(res.get("effect") or tool.get("effect") or "read"),
        )

    def _bridge_not_allowed(self, action_name: str) -> BridgeActionError:
        needed = self._bridge_eval_blockers() if action_name == "telegram_eval" else []
        if action_name == "telegram_script":
            needed = self._bridge_script_blockers()
        hint = f". Что нужно владельцу: {', '.join(needed)}" if needed else ""
        return BridgeActionError("ACTION_UNAVAILABLE",
                                 f"{action_name} is not allowed in the current bridge mode{hint}")

    async def _execute_codex_telegram_action(
        self,
        current_chat_id: int,
        action: dict,
        reply_to_source: int = None,
        status_entity=None,
        user_request_text: str = None,
    ) -> str:
        eval_only = self._is_heroku_eval_only_mode()
        if not self.config["bridge_enabled"] and not eval_only:
            raise BridgeActionError("BRIDGE_DISABLED", self.strings["codex_tg_action_disabled"])
        if _BRIDGE_REQUEST.get() is None:
            raise BridgeActionError("BRIDGE_NOT_PERMITTED", "Telegram bridge is available only in owner commands")
        action = copy.deepcopy(action)
        action.pop("_confirmed", None)
        raw_act = str(action.get("action") or "").strip()
        if eval_only:
            canon_check = self._normalize_codex_tg_action_name(raw_act or "")
            if canon_check not in self._HEROKU_EVAL_ONLY_ACTIONS:
                code = "BRIDGE_DISABLED" if not self.config["bridge_enabled"] else "ACTION_UNAVAILABLE"
                raise BridgeActionError(code, self.strings["codex_tg_action_disabled"] if code == "BRIDGE_DISABLED" else f"{canon_check or raw_act} is not allowed in eval mode")
        mgr = getattr(self, "custom_mcp", None)
        if mgr and raw_act and not eval_only:
            lookup = raw_act[7:] if raw_act.startswith("custom.") else raw_act
            if raw_act.startswith("custom.") or lookup not in type(self)._CODEX_TG_ACTION_DISPATCH:
                custom_tool = mgr.get_tool(lookup)
                if custom_tool is not None:
                    custom_args = {
                        k: v
                        for k, v in action.items()
                        if k not in {"action", "_user_request_text", "_confirmed"}
                    }
                    self._bridge_outgoing_secret_guard(f"custom.{lookup}", custom_args)
                    await self._bridge_check_custom_tool(f"custom.{lookup}", custom_args, current_chat_id, status_entity)
                    return self._bridge_scrub_result(await self._execute_custom_mcp_tool(custom_tool, custom_args, current_chat_id))
        action_name = self._normalize_codex_tg_action_name(raw_act or "telegram_send")
        if not self._is_codex_tg_action_allowed(action_name):
            raise self._bridge_not_allowed(action_name)
        current_request = str(user_request_text if user_request_text is not None else action.get("_user_request_text", ""))
        action["_user_request_text"] = current_request
        ctx = await self._build_codex_tg_ctx(current_chat_id, action, reply_to_source)
        action, action_name = ctx.action, ctx.action_name
        ctx.status_entity = status_entity
        if not self._is_codex_tg_action_allowed(action_name):
            raise self._bridge_not_allowed(action_name)
        action["_user_request_text"] = current_request
        self._bridge_validate_action(action_name, action)
        await self._bridge_check_chats(ctx, action_name, action)
        handler = type(self)._CODEX_TG_ACTION_DISPATCH.get(action_name)
        if handler is None:
            raise BridgeActionError("UNKNOWN_ACTION", f"Unknown bridge action: {action_name}")
        server_files = self._bridge_file_guard(action_name, action)
        critical = await self._bridge_critical_reason(ctx, action_name, action)
        if critical:
            action["_critical_reason"] = critical
        self._bridge_outgoing_secret_guard(action_name, action)
        if server_files or critical or self._requires_agent_tool_confirmation(action_name, action):
            with contextlib.suppress(Exception):
                action["_target_label"] = await self._bridge_target_label(getattr(ctx, "target_peer", None))
            approved = await self._confirm_agent_tool_action(status_entity, action_name, action)
            if not approved:
                raise BridgeActionError("CONFIRMATION_DENIED", f"Bridge action '{action_name}' was not confirmed.")
        flood_attempt = 0
        while True:
            try:
                result = await handler(self, ctx)
                if not isinstance(result, BridgeResult):
                    result = BridgeResult(result, ok=None, effect=self._bridge_action_specs()[action_name]["effect"])
                return self._bridge_scrub_result(result)
            except BridgeActionError:
                raise
            except (asyncio.TimeoutError, ConnectionError, OSError) as exc:
                raise BridgeActionError(
                    "OUTCOME_UNKNOWN", "Bridge request interrupted; inspect current state before retrying a write"
                ) from exc
            except Exception as exc:
                tl_code = self._tl_error_code(exc)
                if type(exc).__name__ == "ScamDetectionError":
                    raise BridgeActionError("UNSUPPORTED_BY_RUNTIME", f"{action_name}: недоступно в этом рантайме") from exc
                if tl_code in ("FLOOD_WAIT", "SLOWMODE_WAIT"):
                    wait_seconds = getattr(exc, "seconds", None)
                    if not isinstance(wait_seconds, int):
                        wait_match = re.search(r"(\d+)", str(exc))
                        wait_seconds = int(wait_match.group(1)) if wait_match else None
                    if (
                        isinstance(wait_seconds, int)
                        and wait_seconds <= self._BRIDGE_FLOOD_AUTORETRY_MAX
                        and flood_attempt < self._BRIDGE_FLOOD_AUTORETRY_ATTEMPTS
                        and self._bridge_action_specs()[action_name]["effect"] == "read"
                        and not self._agent_tool_confirmation_level(action_name, action)
                    ):
                        flood_attempt += 1
                        await asyncio.sleep(wait_seconds + 1)
                        continue
                    shown = wait_seconds if wait_seconds is not None else "unknown"
                    raise RuntimeError(
                        f"Telegram rate limit (FloodWait): must wait {shown} seconds before retrying "
                        f"action '{action_name}'."
                    ) from exc
                if tl_code == "CHAT_WRITE_FORBIDDEN":
                    target_label = str(action.get("target") or "target").strip()
                    raise RuntimeError(
                        f"Cannot write to '{target_label}': chat write is forbidden. "
                        "The bot/user may lack permission to send messages in this chat."
                    ) from exc
                if tl_code == "USER_BANNED_IN_CHANNEL":
                    raise RuntimeError(
                        f"Cannot execute '{action_name}': user is banned in this channel."
                    ) from exc
                if tl_code == "CHAT_ADMIN_REQUIRED":
                    raise RuntimeError(
                        f"Cannot execute '{action_name}': admin privileges are required."
                    ) from exc
                if tl_code == "PEER_FLOOD":
                    raise RuntimeError(
                        f"Telegram peer flood protection triggered for '{action_name}'. "
                        "Too many requests to new users/chats. Try again later."
                    ) from exc
                if tl_code == "MESSAGE_TOO_LONG":
                    raise RuntimeError(
                        f"Message too long for Telegram (action '{action_name}'). "
                        "Try shortening the text or splitting into multiple messages."
                    ) from exc
                if tl_code in ("MEDIA_INVALID", "MEDIA_EMPTY"):
                    raise RuntimeError(
                        f"Invalid or missing media for action '{action_name}'. "
                        "The file may be too large, corrupted, or in an unsupported format."
                    ) from exc
                if tl_code == "USER_NOT_PARTICIPANT":
                    raise RuntimeError(
                        f"Cannot execute '{action_name}': the user is not a participant of this chat."
                    ) from exc
                if tl_code in ("CHANNEL_PRIVATE", "CHANNEL_INVALID"):
                    target_label = str(action.get("target") or "target").strip()
                    raise RuntimeError(
                        f"Cannot access '{target_label}': the channel/group is private or invalid."
                    ) from exc
                if tl_code == "PARTICIPANT_JOIN_MISSING":
                    raise RuntimeError(
                        f"Cannot execute '{action_name}': you need to join this chat first."
                    ) from exc
                raw_msg = str(exc).strip()
                if raw_msg and len(raw_msg) < 400:
                    raise RuntimeError(
                        f"Bridge action '{action_name}' failed: {raw_msg}"
                    ) from exc
                raise RuntimeError(
                    f"Bridge action '{action_name}' failed with {exc.__class__.__name__}. "
                    "Check logs for details."
                ) from exc

    async def _build_codex_tg_ctx(
        self, current_chat_id: int, action: dict, reply_to_source
    ):
        import types

        action, action_name, user_summary, _followup_applied = (
            self._prepare_codex_telegram_action_for_execution(
                current_chat_id,
                action,
            )
        )
        request_text = str(action.get("_request_text") or "")
        reply_user_ref = str(
            action.get("_reply_user_ref")
            or self._get_codex_reply_user_ref(None, chat_id=current_chat_id)
            or ""
        ).strip()
        target_peer = None
        is_current_chat = False
        if action_name not in {
            "telegram_bridge_actions_list",
            "telegram_dialogs_list",
            "telegram_contact_add",
            "telegram_contact_delete",
            "telegram_channel_create",
            "telegram_group_create",
            "telegram_chat_create",
            "telegram_chat_join",
            "telegram_invite_accept",
            "telegram_message_stats",
            "telegram_message_search",
            "telegram_reply_batch",
            "telegram_message_react",
            "telegram_message_translate",
            "telegram_message_pin_batch",
            "telegram_poll_stop",
            "telegram_dialog_folder_list",
            "telegram_self_profile_update",
            "telegram_self_username_set",
            "telegram_global_search",
            "telegram_smart_flow",
            "telegram_script",
            "telegram_account_emoji_status_set",
            "telegram_account_emoji_status_clear",
            "telegram_account_color_set",
            "telegram_account_birthday_set",
            "telegram_account_birthday_clear",
            "telegram_account_personal_channel_set",
            "telegram_stickerset_install",
            "telegram_stickerset_uninstall",
            "telegram_default_reaction_set",
            "telegram_profile_photo_set",
            "telegram_profile_photo_remove",
            "telegram_story_send",
            "telegram_story_delete",
            "telegram_gifts_available",
            "telegram_saved_gifts",
            "telegram_business_intro_set",
            "telegram_business_location_set",
            "telegram_dialogs_search",
            "telegram_public_search",
            "telegram_blocked_list",
            "telegram_top_peers_list",
            "telegram_resolve_phone",
            "telegram_gif_list",
            "telegram_sticker_recent_list",
            "telegram_sticker_recent_clear",
            "telegram_folder_create",
            "telegram_folder_delete",
            "telegram_drafts_list",
            "telegram_gift_upgrade",
            "telegram_poll_results",
            "telegram_sticker_packs_list",
            "telegram_agent_tool_help",
            "telegram_agent_tools_list",
            "telegram_web_search",
            "telegram_web_fetch",
            "telegram_agent_context_clear",
            "telegram_agent_context_prune",
            "telegram_agent_session_new",
            "telegram_agent_session_list",
            "telegram_agent_session_use",
            "telegram_agent_thinking_note",
            "telegram_rich_attach",
            "telegram_skill_list",
            "telegram_skill_create",
            "telegram_skill_get",
            "telegram_skill_delete",
            "telegram_skill_clear",
            "telegram_memory_search",
            "telegram_ask_user",
        }:
            raw_target = action.get("target")
            _current_chat_aliases = {
                "",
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
            }
            _generic_chat_words = {
                "chat",
                "чат",
                "вчат",
                "беседа",
                "вбеседу",
                "группа",
                "вгруппу",
            }
            should_resolve_target = action_name != "telegram_lookup" or bool(
                str(raw_target or "").strip()
            )
            is_self_chat = self._is_codex_bridge_self_id(current_chat_id)
            if action_name == "telegram_send":
                raw_target_alias = self._normalize_codex_bridge_target_alias(
                    str(raw_target or "")
                )
                if (
                    raw_target_alias in _current_chat_aliases
                    and not (is_self_chat and raw_target_alias in _generic_chat_words)
                    and not str(action.get("pick_user_from") or "").strip()
                    and not str(action.get("target_query") or "").strip()
                ):
                    target_peer = current_chat_id
                    is_current_chat = True
                    should_resolve_target = False
                elif (
                    str(action.get("pick_user_from") or "").strip()
                    and raw_target_alias in _current_chat_aliases
                ):
                    should_resolve_target = False
                elif (
                    str(action.get("target_query") or "").strip()
                    and raw_target_alias in _current_chat_aliases
                ):
                    should_resolve_target = False
            elif action_name in {
                "telegram_chat_interact",
                "telegram_media_group_send",
                "telegram_scheduled_send",
                "telegram_rich_send",
            }:
                raw_target_alias = self._normalize_codex_bridge_target_alias(
                    str(raw_target or "")
                )
                if (
                    raw_target_alias in _current_chat_aliases
                    and not (is_self_chat and raw_target_alias in _generic_chat_words)
                ):
                    target_peer = current_chat_id
                    is_current_chat = True
                    should_resolve_target = False
            if should_resolve_target:
                target_peer, _target_label, is_current_chat = (
                    await self._resolve_codex_telegram_target(
                        current_chat_id,
                        raw_target,
                        reply_user_ref=reply_user_ref,
                    )
                )
        if not is_current_chat and target_peer is not None and current_chat_id:
            with contextlib.suppress(Exception):
                if self._bridge_chat_key(target_peer) == self._bridge_chat_key(current_chat_id):
                    is_current_chat = True
        explicit_reply_to = action.get("reply_to") if "reply_to" in action else action.get("reply_to_message_id")
        req = _BRIDGE_REQUEST.get()
        req_reply_id = int((getattr(req, "reply_context", {}) or {}).get("message_id") or 0) if req else 0
        req_source_id = int(getattr(req, "source_message_id", 0) or action.get("_source_message_id") or 0)
        req_topic_id = int(getattr(req, "topic_id", 0) or action.get("_topic_id") or 0)
        raw_topic_arg = str(action.get("topic_id") or "").strip()
        explicit_topic_id = 0
        if raw_topic_arg and action_name != "telegram_topic_manage":
            if raw_topic_arg.lstrip("-").isdigit():
                explicit_topic_id = max(0, int(raw_topic_arg))
            elif target_peer is not None:
                with contextlib.suppress(Exception):
                    resolved_t = await self._resolve_codex_forum_topic(target_peer, raw_topic_arg)
                    explicit_topic_id = int(getattr(resolved_t, "id", 0) or 0)
        effective_topic_id = explicit_topic_id if raw_topic_arg else (req_topic_id if is_current_chat else 0)
        topic_fallback = effective_topic_id if effective_topic_id > 1 else None

        if explicit_reply_to is not None:
            if explicit_reply_to is False or explicit_reply_to == 0 or explicit_reply_to == "" or str(explicit_reply_to).strip().lower() in ("false", "null", "none", "0"):
                reply_to = topic_fallback
            elif explicit_reply_to is True or str(explicit_reply_to).strip().lower() in ("true", "reply", "reply_to", "replied", "reply_user", "target_user"):
                reply_to = req_reply_id or reply_to_source or req_source_id or topic_fallback
            elif str(explicit_reply_to).strip().lower() in ("current", "source", "me", "this", "author", "user", "command", "my"):
                reply_to = req_source_id or reply_to_source or topic_fallback
            else:
                try:
                    reply_to = int(explicit_reply_to)
                    if reply_to <= 1:
                        reply_to = req_reply_id or reply_to_source or req_source_id or topic_fallback or reply_to
                except (ValueError, TypeError):
                    reply_to = req_reply_id or reply_to_source or req_source_id or topic_fallback
        elif action.get("reply_to_source") is True and is_current_chat:
            reply_to = req_reply_id or reply_to_source or req_source_id or topic_fallback
        else:
            reply_to = topic_fallback
        text_value_raw = str(action.get("text") or action.get("caption") or "").strip()
        text_items_raw = [
            str(item).strip()
            for item in (action.get("texts") or [])
            if str(item).strip()
        ]
        text_value = self._truncate_codex_bridge_outbound_text(text_value_raw)
        text_chunks = []
        for outbound_text in text_items_raw or (
            [text_value_raw] if text_value_raw else []
        ):
            text_chunks.extend(self._split_codex_bridge_outbound_text(outbound_text))
        send_preview_text = (
            text_value_raw if text_value_raw else "\n\n".join(text_items_raw)
        )
        payload_data = action.get("data") or b""
        raw_action_path = str(action.get("path") or action.get("file") or "").strip()
        if not payload_data and raw_action_path:
            resolved_file_path = os.path.expanduser(raw_action_path)
            if not os.path.isabs(resolved_file_path):
                req_obj = _BRIDGE_REQUEST.get()
                req_provider = str(getattr(req_obj, "provider", "") or "").strip() if req_obj is not None else ""
                cli_provider = self._normalize_provider_name(req_provider) if req_provider else self._normalize_provider_name()
                workdir = self._resolve_cli_workdir(cli_provider) if hasattr(self, "_resolve_cli_workdir") else os.getcwd()
                cand_path = os.path.join(workdir, resolved_file_path)
                if os.path.isfile(cand_path):
                    resolved_file_path = cand_path
            if await asyncio.to_thread(os.path.isfile, resolved_file_path):
                real_path = self._bridge_real_server_file(raw_action_path, resolved_file_path)
                action["path" if str(action.get("path") or "").strip() else "file"] = real_path
                try:
                    payload_data = await self._bridge_read_server_file(real_path)
                    action["data"] = payload_data
                    if not action.get("filename"):
                        action["filename"] = os.path.basename(resolved_file_path)
                except BridgeActionError:
                    raise
                except Exception as _err:
                    logger.warning(f"Failed to read file from path {resolved_file_path}: {_err}")

        raw_action_paths = action.get("paths") or []
        if isinstance(raw_action_paths, str):
            raw_action_paths = [raw_action_paths]
        if raw_action_paths and not action.get("data_items"):
            items, shown_paths = [], []
            for p in raw_action_paths:
                p_str = str(p).strip()
                if not p_str:
                    continue
                res_p = os.path.expanduser(p_str)
                if not os.path.isabs(res_p):
                    req_obj = _BRIDGE_REQUEST.get()
                    req_provider = str(getattr(req_obj, "provider", "") or "").strip() if req_obj is not None else ""
                    cli_provider = self._normalize_provider_name(req_provider) if req_provider else self._normalize_provider_name()
                    workdir = self._resolve_cli_workdir(cli_provider) if hasattr(self, "_resolve_cli_workdir") else os.getcwd()
                    cand_p = os.path.join(workdir, res_p)
                    if os.path.isfile(cand_p):
                        res_p = cand_p
                if await asyncio.to_thread(os.path.isfile, res_p):
                    real_p = self._bridge_real_server_file(p_str, res_p)
                    shown_paths.append(real_p)
                    try:
                        items.append({"data": await self._bridge_read_server_file(real_p), "filename": os.path.basename(res_p)})
                    except BridgeActionError:
                        raise
                    except Exception as _err:
                        logger.warning(f"Failed to read file from paths entry {res_p}: {_err}")
                else:
                    shown_paths.append(p_str)
            if items:
                action["data_items"] = items
                action["paths"] = shown_paths
        send_source_peer = None
        selected_send_peer = None
        send_targets = [target_peer] if target_peer is not None else []
        desired_send_count = 1
        if action_name in {"telegram_send", "telegram_scheduled_send"}:
            send_targets, send_source_peer, selected_send_peer, desired_send_count = (
                await self._resolve_codex_bridge_send_target(
                    current_chat_id,
                    action,
                    target_peer,
                )
            )
            target_peer = send_targets[0] if send_targets else target_peer
        return types.SimpleNamespace(
            current_chat_id=current_chat_id,
            action=action,
            action_name=action_name,
            user_summary=user_summary,
            request_text=request_text,
            reply_user_ref=reply_user_ref,
            reply_to_source=reply_to_source,
            reply_to=reply_to,
            topic_id=effective_topic_id,
            target_peer=target_peer,
            is_current_chat=is_current_chat,
            text_value_raw=text_value_raw,
            text_items_raw=text_items_raw,
            text_value=text_value,
            text_chunks=text_chunks,
            send_preview_text=send_preview_text,
            payload_data=payload_data,
            send_source_peer=send_source_peer,
            selected_send_peer=selected_send_peer,
            send_targets=send_targets,
            desired_send_count=desired_send_count,
        )
