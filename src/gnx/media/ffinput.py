"""Вход ffmpeg для чужих медиа: формат по первым байтам и только локальный файл - плейлист под видом mp4 не заставит ffmpeg читать другие файлы."""

from __future__ import annotations

from typing import List, Optional

HEAD_BYTES = 200


def demuxer_for(head: bytes) -> str:
    head = bytes(head or b"")
    if head[4:8] == b"ftyp":
        return "mov"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "matroska"
    if head[:4] == b"OggS":
        return "ogg"
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        return "wav"
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "avi"
    if head[:4] == b"fLaC":
        return "flac"
    if head[:6] == b"#!AMR\n":
        return "amr"
    if head[:3] == b"FLV":
        return "flv"
    if head[:3] == b"ID3":
        return "mp3"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xF0) == 0xF0 and (head[1] & 0x06) == 0:
        return "aac"
    if len(head) >= 2 and head[0] == 0xFF and (head[1] & 0xE0) == 0xE0 and (head[1] & 0x06) != 0:
        return "mp3"
    if len(head) > 188 and head[0] == 0x47 and head[188] == 0x47:
        return "mpegts"
    return ""


def input_args_for(head: bytes) -> Optional[List[str]]:
    demuxer = demuxer_for(head)
    return ["-f", demuxer, "-protocol_whitelist", "file"] if demuxer else None


def input_args(path: str) -> Optional[List[str]]:
    try:
        with open(path, "rb") as fh:
            head = fh.read(HEAD_BYTES)
    except (OSError, TypeError, ValueError):
        return None
    return input_args_for(head)
