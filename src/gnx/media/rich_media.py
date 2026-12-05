"""Картинки, видео и файлы из rich-сообщений - остальной модуль видит их как обычные вложения."""

import copy

from herokutl.tl import functions, types
from herokutl.tl.tlobject import TLObject

from ..base import logger

_RICH_MEDIA_MAX = 50


def rich_nodes(node):
    if isinstance(node, TLObject):
        yield node
        for value in vars(node).values():
            yield from rich_nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from rich_nodes(item)


class MediaRichMediaMixin:

    _RICH_MEDIA_MAX = _RICH_MEDIA_MAX

    @classmethod
    def _rich_has_media(cls, message) -> bool:
        rich = getattr(message, "rich_message", None)
        if rich is None or getattr(message, "media", None) is not None:
            return False
        return bool(getattr(rich, "part", False) or cls._rich_media_objects(rich))

    @staticmethod
    def _rich_media_objects(rich) -> list:
        photos = {item.id: item for item in getattr(rich, "photos", None) or [] if isinstance(item, types.Photo)}
        documents = {
            item.id: item for item in getattr(rich, "documents", None) or []
            if isinstance(item, types.Document)
            and not any(isinstance(a, types.DocumentAttributeCustomEmoji) for a in item.attributes)
        }
        ordered = []
        for node in rich_nodes(getattr(rich, "blocks", None) or []):
            for field, pool in (("photo_id", photos), ("video_id", documents), ("audio_id", documents),
                                ("document_id", documents)):
                found = pool.pop(getattr(node, field, None), None)
                if found is not None:
                    ordered.append(found)
        return ordered + list(photos.values()) + list(documents.values())

    @staticmethod
    def _rich_plain_text(message) -> str:
        blocks = getattr(getattr(message, "rich_message", None), "blocks", None) or []
        return "".join(node.text for node in rich_nodes(blocks) if isinstance(getattr(node, "text", None), str))

    @classmethod
    def _rich_media_views(cls, message) -> list:
        if not cls._rich_has_media(message):
            return []
        views = []
        for item in cls._rich_media_objects(message.rich_message):
            view = copy.copy(message)
            view.media = (types.MessageMediaPhoto(photo=item) if isinstance(item, types.Photo)
                          else types.MessageMediaDocument(document=item))
            view._file = None
            views.append(view)
        return views

    async def _rich_full_message(self, message):
        try:
            peer = getattr(message, "input_chat", None) or message.peer_id
            result = await self.client(functions.messages.GetRichMessageRequest(peer=peer, id=message.id))
            for item in getattr(result, "messages", None) or []:
                if item.id == message.id and getattr(item, "rich_message", None) is not None:
                    full = copy.copy(message)
                    full.rich_message = item.rich_message
                    return full
        except Exception as exc:
            logger.warning("Gemini: the full rich message could not be fetched: %s", type(exc).__name__)
        return message

    async def _rich_full_messages(self, items) -> list:
        out = []
        for item in items or []:
            message = item.get("message") if isinstance(item, dict) else item
            if getattr(getattr(message, "rich_message", None), "part", False):
                message = await self._rich_full_message(message)
            out.append(message)
        return out

    async def _message_attachments(self, message) -> list:
        if message is None:
            return []
        if getattr(message, "media", None) is not None:
            return [message]
        if not self._rich_has_media(message):
            return []
        return self._rich_media_views((await self._rich_full_messages([message]))[0])

    def _rich_file_view(self, message, ext: str = "py"):
        documents = [view for view in self._rich_media_views(message) if view.document]
        for view in documents:
            if str(getattr(view.file, "name", "") or "").lower().endswith(f".{ext}"):
                return view
        return documents[0] if documents else message

    async def _rich_file_reply(self, message):
        for view in await self._message_attachments(message):
            if view.document:
                return view
        return message
