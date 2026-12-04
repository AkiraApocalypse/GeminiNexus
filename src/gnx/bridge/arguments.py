"""Мост: разбор аргументов действий."""

import re
import os
import tempfile
import json
import contextlib
from gnx.bridge import action_extractor as gnx_bridge_extractor
from gnx.bridge.catalog import CODEX_TG_FLOW_MAX_STEPS, CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES


class BridgeArgumentsMixin:
    def _coerce_codex_bridge_ref(self, value, field_name: str) -> str:
        if value is None:
            return ""
        if isinstance(value, int):
            return str(value)
        if isinstance(value, str):
            return value.strip()
        if isinstance(value, (list, tuple)):
            for item in value:
                coerced = self._coerce_codex_bridge_ref(item, field_name)
                if coerced:
                    return coerced
            return ""
        if isinstance(value, dict):
            primary_keys = (
                "id",
                "peer_id",
                "chat_id",
                "channel_id",
                "user_id",
                "username",
                "title",
                "name",
                "value",
                "target",
                "peer",
                "user",
                "selected",
                "match",
                "candidate",
                "entity",
                "dialog",
                "chat",
                "channel",
                "query",
            )
            for key in primary_keys:
                if key in value:
                    coerced = self._coerce_codex_bridge_ref(value.get(key), field_name)
                    if coerced:
                        return coerced
            for item in value.values():
                coerced = self._coerce_codex_bridge_ref(item, field_name)
                if coerced:
                    return coerced
            return ""
        raise ValueError(
            f"telegram action field '{field_name}' must be a string or integer"
        )

    def _coerce_codex_bridge_ref_list(self, value, field_name: str) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            raw_items = [
                item.strip() for item in re.split(r"[\n,]", value) if item.strip()
            ]
            return raw_items or ([value.strip()] if value.strip() else [])
        if isinstance(value, int):
            return [str(value)]
        if isinstance(value, (list, tuple, set)):
            result = []
            seen = set()
            for item in value:
                coerced = self._coerce_codex_bridge_ref(item, field_name)
                if coerced and coerced not in seen:
                    seen.add(coerced)
                    result.append(coerced)
            return result
        if isinstance(value, dict):
            coerced = self._coerce_codex_bridge_ref(value, field_name)
            return [coerced] if coerced else []
        raise ValueError(
            f"telegram action field '{field_name}' must be a list, string or integer"
        )

    def _coerce_codex_message_ids(self, value, single_value=None) -> list[int]:
        raw_values = []
        if value is not None:
            if isinstance(value, str):
                raw_values.extend(
                    item.strip() for item in re.split(r"[\n, ]+", value) if item.strip()
                )
            elif isinstance(value, int):
                raw_values.append(value)
            elif isinstance(value, (list, tuple, set)):
                raw_values.extend(value)
            else:
                raise ValueError(
                    "telegram action field 'message_ids' must be a list, string or integer"
                )
        if single_value is not None:
            raw_values.append(single_value)
        result = []
        seen = set()
        for item in raw_values:
            item_str = str(item).strip()
            if not item_str or not item_str.lstrip("-").isdigit():
                raise ValueError(
                    "telegram action field 'message_id' must be an integer"
                )
            message_id = int(item_str)
            if message_id not in seen:
                seen.add(message_id)
                result.append(message_id)
        return result

    @staticmethod
    def _coerce_codex_string_list(value, field_name: str) -> list[str]:
        if value is None:
            return []
        raw_values = []
        if isinstance(value, str):
            raw_values.extend(
                item.strip() for item in re.split(r"[\n,]+", value) if item.strip()
            )
        elif isinstance(value, (list, tuple, set)):
            raw_values.extend(str(item).strip() for item in value if str(item).strip())
        else:
            raise ValueError(
                f"telegram action field '{field_name}' must be a list or string"
            )
        result = []
        seen = set()
        for item in raw_values:
            if item and item not in seen:
                seen.add(item)
                result.append(item)
        return result

    @staticmethod
    def _parse_codex_message_search_range_spec(value, field_name: str):
        if value is None:
            return None
        if isinstance(value, bool):
            raise ValueError(
                f"telegram action field '{field_name}' must not be boolean"
            )
        if isinstance(value, int):
            if value <= 0:
                raise ValueError(
                    f"telegram action field '{field_name}' must be positive"
                )
            return value

        text = str(value or "").strip().lower()
        if not text:
            return None
        if text in {
            "all",
            "all_found",
            "all_matches",
            "every_match",
            "everything",
            "все",
            "все найденные",
            "все совпадения",
            "сколько найдешь",
            "сколько найдёшь",
            "сколько там найдешь",
            "сколько там найдёшь",
        }:
            return "all"
        if text in {
            "several",
            "multiple",
            "many",
            "few",
            "несколько",
            "несколько раз",
            "много",
            "много раз",
        }:
            return (5, 10)
        if text.isdigit():
            parsed = int(text)
            if parsed <= 0:
                raise ValueError(
                    f"telegram action field '{field_name}' must be positive"
                )
            return parsed
        range_match = re.fullmatch(r"(\d+)\s*[-–—]\s*(\d+)", text)
        if range_match:
            left = int(range_match.group(1))
            right = int(range_match.group(2))
            if left <= 0 or right <= 0:
                raise ValueError(
                    f"telegram action field '{field_name}' range must be positive"
                )
            return (left, right)
        raise ValueError(
            f"telegram action field '{field_name}' must be a positive integer, range like 5-10, or 'all'"
        )

    def _normalize_codex_message_search_reply_options(
        self,
        *,
        reply_count=None,
        reply_min=None,
        reply_max=None,
        reply_range=None,
        reply_all=None,
    ) -> dict:
        normalized_all = False
        if isinstance(reply_all, bool):
            normalized_all = reply_all
        elif reply_all is not None:
            normalized_all = str(reply_all or "").strip().lower() in {
                "1",
                "true",
                "yes",
                "all",
                "all_found",
                "all_matches",
                "every_match",
                "everything",
                "все",
                "все найденные",
                "все совпадения",
                "сколько найдешь",
                "сколько найдёшь",
            }

        normalized_count = None
        normalized_min = None
        normalized_max = None

        range_spec = self._parse_codex_message_search_range_spec(
            reply_range, "reply_range"
        )
        count_spec = self._parse_codex_message_search_range_spec(
            reply_count, "reply_count"
        )
        min_spec = self._parse_codex_message_search_range_spec(reply_min, "reply_min")
        max_spec = self._parse_codex_message_search_range_spec(reply_max, "reply_max")

        if (
            range_spec == "all"
            or count_spec == "all"
            or min_spec == "all"
            or max_spec == "all"
        ):
            normalized_all = True

        if isinstance(range_spec, tuple):
            normalized_min, normalized_max = range_spec
        elif isinstance(range_spec, int):
            normalized_count = range_spec

        if isinstance(count_spec, tuple):
            normalized_min, normalized_max = count_spec
            normalized_count = None
        elif isinstance(count_spec, int):
            normalized_count = count_spec
            normalized_min = None
            normalized_max = None

        if isinstance(min_spec, int):
            normalized_min = min_spec
        if isinstance(max_spec, int):
            normalized_max = max_spec

        if (
            normalized_count is None
            and normalized_min is None
            and normalized_max is None
            and normalized_all
        ):
            return {
                "reply_count": None,
                "reply_min": None,
                "reply_max": None,
                "reply_all": True,
            }

        if normalized_count is not None:
            normalized_count = max(
                1, min(int(normalized_count), CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES)
            )
        else:
            if normalized_min is None and normalized_max is not None:
                normalized_min = normalized_max
            if normalized_max is None and normalized_min is not None:
                normalized_max = normalized_min
            if normalized_min is not None and normalized_max is not None:
                normalized_min = max(
                    1, min(int(normalized_min), CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES)
                )
                normalized_max = max(
                    1, min(int(normalized_max), CODEX_TG_MESSAGE_SEARCH_MAX_MATCHES)
                )
                if normalized_min > normalized_max:
                    normalized_min, normalized_max = normalized_max, normalized_min

        return {
            "reply_count": normalized_count,
            "reply_min": normalized_min,
            "reply_max": normalized_max,
            "reply_all": normalized_all,
        }

    def _normalize_codex_message_batch_options(
        self,
        *,
        count=None,
        min_count=None,
        max_count=None,
        range_value=None,
        all_matches=None,
    ) -> dict:
        normalized = self._normalize_codex_message_search_reply_options(
            reply_count=count,
            reply_min=min_count,
            reply_max=max_count,
            reply_range=range_value,
            reply_all=all_matches,
        )
        return {
            "count": normalized["reply_count"],
            "min_count": normalized["reply_min"],
            "max_count": normalized["reply_max"],
            "all_matches": normalized["reply_all"],
        }

    def _extract_codex_telegram_action(
        self,
        text: str,
        *,
        prompt_text: str = "",
        send_text_override: str = "",
    ) -> dict | None:
        raw_text = str(text or "").strip()
        parsed_tool_calls = self._extract_agent_tool_calls(raw_text)
        if parsed_tool_calls:
            text = json.dumps(parsed_tool_calls[0], ensure_ascii=False)
            raw_text = text
        raw_unfenced = raw_text
        if raw_unfenced.startswith("```"):
            raw_unfenced = re.sub(
                r"^```(?:json)?\s*", "", raw_unfenced, flags=re.IGNORECASE
            )
            raw_unfenced = re.sub(r"\s*```$", "", raw_unfenced)
        if raw_unfenced.startswith("["):
            with contextlib.suppress(Exception):
                parsed = json.loads(raw_unfenced)
                if isinstance(parsed, list) and any(
                    isinstance(item, dict) for item in parsed
                ):
                    text = json.dumps(
                        {
                            "action": "session.flow.run",
                            "steps": [
                                dict(item) for item in parsed if isinstance(item, dict)
                            ],
                        },
                        ensure_ascii=False,
                    )
        try:
            action = self._bridge_public_payload(self._extract_json_object(text))
        except Exception:
            return None

        if (
            isinstance(action, dict)
            and "action" not in action
            and isinstance(action.get("telegram_action"), str)
        ):
            nested = str(action.get("telegram_action") or "").strip()
            if nested.startswith(("{", "[")):
                with contextlib.suppress(Exception):
                    nested_action = self._extract_json_object(nested)
                    if isinstance(nested_action, dict):
                        action = nested_action

        if isinstance(action, dict):
            action = gnx_bridge_extractor.unwrap_flow_envelope(action)

        raw_action_name = str(action.get("action") or "").strip().lower()
        action_name = self._normalize_codex_tg_action_name(action.get("action"))
        if action_name not in type(self)._CODEX_TG_ACTION_DISPATCH:
            return None

        if action_name.startswith("telegram_agent_"):
            prepared = dict(action)
            prepared["action"] = action_name
            prepared.setdefault("target", "current_chat")
            return prepared

        if action_name == "telegram_smart_flow":
            return gnx_bridge_extractor.normalize_smart_flow_action(
                action, action_name, max_steps_cap=CODEX_TG_FLOW_MAX_STEPS
            )

        action_name, fields = gnx_bridge_extractor.extract_raw_action_fields(
            action, action_name, raw_action_name
        )
        target = self._coerce_codex_bridge_ref(fields["target"], "target") or "current_chat"
        user = self._coerce_codex_bridge_ref(fields["user"], "user")
        fields["deliver_target"] = self._coerce_codex_bridge_ref(
            fields["deliver_target"], "deliver_target"
        )
        fields["source_target"] = self._coerce_codex_bridge_ref(
            fields["source_target"], "source_target"
        )
        fields["pick_user_from"] = self._coerce_codex_bridge_ref(
            fields["pick_user_from"], "pick_user_from"
        )

        gnx_bridge_extractor.validate_raw_action_fields(fields, action_name)

        text_value = (fields["text"] or "").strip()
        code = self._normalize_codex_bridge_eval_imports(
            self._cleanup_codex_bridge_eval_code(fields["code"] or "")
        )
        text_items = (
            self._coerce_codex_string_list(fields["texts"], "texts")
            if fields["texts"] is not None
            else []
        )
        text_items = [str(item).strip() for item in text_items if str(item).strip()]
        path = (fields["path"] or "").strip()
        path_list = self._coerce_codex_string_list(fields["paths"], "paths")
        if path and path not in path_list:
            path_list.insert(0, path)
        caption = (fields["caption"] or "").strip()
        folder_id = gnx_bridge_extractor.parse_optional_int(fields["folder_id"])
        user_list = self._coerce_codex_bridge_ref_list(fields["users"], "users")
        reaction_list = gnx_bridge_extractor.split_text_list(
            fields["reactions"], sep_pattern=r"[\n,]"
        )
        message_ids_list = self._coerce_codex_message_ids(
            fields["message_ids"], fields["message_id"]
        )
        only_fields_list = gnx_bridge_extractor.split_text_list(
            fields["only_fields"], sep_pattern=r"[\n,]", lower=True
        )
        queries_list = gnx_bridge_extractor.split_text_list(
            fields["queries"], sep_pattern=r"[\n,;]+"
        )[:12]

        inferred_module_search, skip_current_chat_bool, prefer_files_bool = (
            gnx_bridge_extractor.infer_search_flags(
                action_name,
                module_search=fields["module_search"],
                skip_current_chat=fields["skip_current_chat"],
                prefer_files=fields["prefer_files"],
                target=target,
                query=fields["query"],
                search_mode=fields["search_mode"],
                prompt_text=prompt_text,
            )
        )
        if inferred_module_search and not queries_list:
            queries_list = self._build_codex_bridge_module_search_queries(
                fields["query"] or prompt_text
            )

        if (
            action_name in {"telegram_send", "telegram_scheduled_send"}
            and not text_value
            and not text_items
            and not path
            and not path_list
            and caption
        ):
            text_value = caption
            caption = ""
        if (
            action_name in {"telegram_send", "telegram_scheduled_send"}
            and not text_value
            and not text_items
            and not path
            and not path_list
        ):
            override_text = str(send_text_override or "").strip()
            if override_text and not self._looks_like_codex_bridge_placeholder(
                override_text
            ):
                text_value = override_text
            if not text_value:
                text_value = self._extract_codex_bridge_send_text(prompt_text)
        if action_name == "telegram_eval" and not code:
            code = self._extract_codex_bridge_eval_code(prompt_text)

        has_batch_selector = any(
            fields[k] is not None and str(fields[k]).strip() != ""
            for k in ("batch_count", "batch_range", "batch_min", "batch_max")
        ) or bool(fields["batch_all"])
        limit_int = gnx_bridge_extractor.parse_optional_int(fields["limit"])
        has_reaction_limit_selector = (
            action_name == "telegram_message_react"
            and limit_int is not None
            and limit_int > 0
        )

        operation = gnx_bridge_extractor.validate_action_requirements(
            action_name,
            fields,
            action=action,
            target=target,
            user=user,
            text_value=text_value,
            code=code,
            caption=caption,
            path=path,
            path_list=path_list,
            text_items=text_items,
            user_list=user_list,
            reaction_list=reaction_list,
            message_ids_list=message_ids_list,
            folder_id=folder_id,
            has_batch_selector=has_batch_selector,
            has_reaction_limit_selector=has_reaction_limit_selector,
        )

        reply_options = self._normalize_codex_message_search_reply_options(
            reply_count=fields["reply_count"],
            reply_min=fields["reply_min"],
            reply_max=fields["reply_max"],
            reply_range=fields["reply_range"],
            reply_all=fields["reply_all"],
        )
        batch_options = self._normalize_codex_message_batch_options(
            count=fields["batch_count"],
            min_count=fields["batch_min"],
            max_count=fields["batch_max"],
            range_value=fields["batch_range"],
            all_matches=fields["batch_all"],
        )
        allowed_props = (
            self._bridge_action_specs()
            .get(action_name, {})
            .get("input_schema", {})
            .get("properties", {})
        )
        return gnx_bridge_extractor.build_normalized_action_payload(
            action=action,
            allowed_properties=allowed_props,
            action_name=action_name,
            fields=fields,
            target=target,
            user=user,
            text_value=text_value,
            code=code,
            caption=caption,
            path=path,
            path_list=path_list,
            text_items=text_items,
            user_list=user_list,
            reaction_list=reaction_list,
            only_fields_list=only_fields_list,
            queries_list=queries_list,
            message_ids_list=message_ids_list,
            folder_id=folder_id,
            operation=operation,
            inferred_module_search=inferred_module_search,
            skip_current_chat_bool=skip_current_chat_bool,
            prefer_files_bool=prefer_files_bool,
            reply_options=reply_options,
            batch_options=batch_options,
            parallel_repeat_bool=self._truthy(fields["parallel_repeat"]),
        )

    @staticmethod
    def _resolve_codex_action_path(tempdir: str, path: str) -> str:
        raw_path = (path or "").strip().strip("'\"")
        if not raw_path:
            return ""
        expanded = os.path.expanduser(raw_path)
        if os.path.isabs(expanded):
            return os.path.abspath(expanded)

        root_abs = os.path.abspath(tempdir) if tempdir else ""
        candidates = []
        if root_abs:
            candidates.append(os.path.abspath(os.path.join(root_abs, expanded)))
        candidates.append(os.path.abspath(os.path.join(os.getcwd(), expanded)))
        candidates.append(os.path.abspath(os.path.join(tempfile.gettempdir(), expanded)))

        for candidate in candidates:
            if os.path.isfile(candidate):
                return candidate

        return candidates[0] if candidates else os.path.abspath(expanded)

    def _prepare_codex_telegram_action_files(self, tempdir: str, action: dict) -> dict:
        prepared = dict(action or {})

        raw_paths = [
            str(item or "").strip()
            for item in (prepared.get("paths") or [])
            if str(item or "").strip()
        ]
        if raw_paths:
            data_items = []
            normalized_paths = []
            for raw_path in raw_paths:
                target_path = self._resolve_codex_action_path(tempdir, raw_path)
                if not os.path.isfile(target_path):
                    raise ValueError(f"file does not exist: {raw_path}")
                with open(target_path, "rb") as file_obj:
                    data_items.append(
                        {
                            "path": target_path,
                            "filename": os.path.basename(target_path)
                            or "media",
                            "data": file_obj.read(),
                        }
                    )
                normalized_paths.append(target_path)
            prepared["paths"] = normalized_paths
            prepared["data_items"] = data_items

        raw_path = str(prepared.get("path") or prepared.get("file") or "").strip()
        if raw_path:
            target_path = self._resolve_codex_action_path(tempdir, raw_path)
            if not os.path.isfile(target_path):
                raise ValueError(f"file does not exist: {raw_path}")
            with open(target_path, "rb") as file_obj:
                prepared["data"] = file_obj.read()
            prepared["path"] = target_path
            prepared["name"] = prepared.get("filename") or os.path.basename(target_path)

        return prepared
