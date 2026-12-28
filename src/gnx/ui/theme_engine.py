"""Темы оформления: значки, ASCII-панели и кнопки."""

from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Tuple, Union


UI_ICON_SPECS: Dict[str, Tuple[str, str, str]] = {
    "spark": ('<tg-emoji emoji-id="5330529399064266580">✨</tg-emoji>', "✨", "◈"),
    "tools": ('<tg-emoji emoji-id="5350521329365853639">🧩</tg-emoji>', "🧩", "◈"),
    "brain": ('<tg-emoji emoji-id="5116599934203724812">🧠</tg-emoji>', "🧠", "◆"),
    "wave": ('<tg-emoji emoji-id="4918354603281482671">👋</tg-emoji>', "👋", "»"),
    "pc": ('<tg-emoji emoji-id="5454079785510660283">💻</tg-emoji>', "💻", "▣"),
    "keys": ('<tg-emoji emoji-id="5409282701087769434">🔒</tg-emoji>', "🔑", "#"),
    "lock": ('<tg-emoji emoji-id="5409282701087769434">🔒</tg-emoji>', "🔒", "▪"),
    "unlock": ("🔓", "🔓", "▫"),
    "ufo": ('<tg-emoji emoji-id="5116380246626534280">🛸</tg-emoji>', "🛸", "◈"),
    "rocket": ('<tg-emoji emoji-id="5408942187490610930">🚀</tg-emoji>', "🚀", "»"),
    "plug": ('<tg-emoji emoji-id="5411527152212411235">🔗</tg-emoji>', "🔌", "◈"),
    "skills": ('<tg-emoji emoji-id="5350521329365853639">🧩</tg-emoji>', "🧩", "◈"),
    "gear": ('<tg-emoji emoji-id="4904936030232117798">⚙️</tg-emoji>', "⚙️", "⚙"),
    "ok": ('<tg-emoji emoji-id="5123248930124989216">✅</tg-emoji>', "✅", "✓"),
    "warn": ('<tg-emoji emoji-id="5409235172979672859">⚠️</tg-emoji>', "⚠️", "!"),
    "err": ('<tg-emoji emoji-id="5408830797513784663">🚫</tg-emoji>', "🚫", "✕"),
    "cross": ('<tg-emoji emoji-id="5287611315588707430">❌</tg-emoji>', "❌", "✕"),
    "info": ('<tg-emoji emoji-id="5411134407517964108">💡</tg-emoji>', "ℹ️", "[i]"),
    "stats": ('<tg-emoji emoji-id="5352925201086587223">📊</tg-emoji>', "📊", "≡"),
    "trend": ('<tg-emoji emoji-id="5411252368794746740">📈</tg-emoji>', "📈", "↗"),
    "chart_down": ('<tg-emoji emoji-id="5411594261076412229">📉</tg-emoji>', "📉", "↘"),
    "globe": ('<tg-emoji emoji-id="5352830479877843657">🌐</tg-emoji>', "🌐", "◎"),
    "diamond": ('<tg-emoji emoji-id="5348174889947799367">💎</tg-emoji>', "💎", "◆"),
    "note": ('<tg-emoji emoji-id="5352957447701047124">📝</tg-emoji>', "📝", "✎"),
    "wait": ('<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji>', "⏳", "~"),
    "med": ('<tg-emoji emoji-id="5116493590813475687">🩺</tg-emoji>', "🩺", "◈"),
    "bell": ('<tg-emoji emoji-id="5411335287433364660">🔔</tg-emoji>', "🔔", "•"),
    "bell_off": ('<tg-emoji emoji-id="4918087434840834979">🔕</tg-emoji>', "🔕", "·"),
    "pin": ('<tg-emoji emoji-id="4918327330239152795">📌</tg-emoji>', "📌", "▸"),
    "bolt": ('<tg-emoji emoji-id="5411113989243437844">⚡️</tg-emoji>', "⚡", "*"),
    "blue_dot": ("🔵", "🔵", "●"),
    "green_dot": ("🟢", "🟢", "+"),
    "red_dot": ("🔴", "🔴", "-"),
    "gray_dot": ("⚪", "⚪", "○"),
    "ultra": ('<tg-emoji emoji-id="5332366494015715581">💎</tg-emoji>', "💎", "★"),
    "trash": ('<tg-emoji emoji-id="5348118479847333898">🗑️</tg-emoji>', "🗑️", "✕"),
    "cli": ('<tg-emoji emoji-id="5409076727341154520">🖥</tg-emoji>', "🖥", ">"),
    "paint": ('<tg-emoji emoji-id="5408921580237522074">🎨</tg-emoji>', "🎨", "◈"),
    "shield": ('<tg-emoji emoji-id="5404870695932956023">🛡️</tg-emoji>', "🛡️", "◈"),
    "folder": ('<tg-emoji emoji-id="5409332664442324482">📁</tg-emoji>', "📁", "▸"),
    "export": ('<tg-emoji emoji-id="5411426838956248880">📤</tg-emoji>', "📤", "↗"),
    "import": ('<tg-emoji emoji-id="5404521025465518254">📥</tg-emoji>', "📥", "↓"),
    "box": ('<tg-emoji emoji-id="5332444344592926702">📦</tg-emoji>', "📦", "◈"),
    "refresh": ('<tg-emoji emoji-id="4911241630633165627">🔄</tg-emoji>', "🔄", "↻"),
    "pause": ('<tg-emoji emoji-id="4915890090917495591">⏸</tg-emoji>', "⏸", "||"),
    "stop": ('<tg-emoji emoji-id="5409339965886728904">🛑</tg-emoji>', "🛑", "■"),
    "sleep": ('<tg-emoji emoji-id="5116477497571017377">💤</tg-emoji>', "💤", "~"),
    "clock": ('<tg-emoji emoji-id="5123230779593196220">⏱</tg-emoji>', "⏱", "⏱"),
    "eye": ('<tg-emoji emoji-id="5122983123188974322">👁</tg-emoji>', "👁", "◎"),
    "chat": ('<tg-emoji emoji-id="5116468787377341336">💬</tg-emoji>', "💬", ">"),
    "edit": ('<tg-emoji emoji-id="5411145621677574008">✏️</tg-emoji>', "✏️", "✎"),
    "music": ('<tg-emoji emoji-id="5408850846421124323">🎵</tg-emoji>', "🎵", "♪"),
    "mic": ('<tg-emoji emoji-id="5407016517428610262">🎤</tg-emoji>', "🎤", "▸"),
    "sound": ('<tg-emoji emoji-id="5420367985908947060">🔊</tg-emoji>', "🔊", "▸"),
    "user": ('<tg-emoji emoji-id="4904848288345228262">👤</tg-emoji>', "👤", "▸"),
    "crown": ('<tg-emoji emoji-id="5332764774923009578">👑</tg-emoji>', "👑", "★"),
    "orch": ('<tg-emoji emoji-id="5411236022149219263">🎭</tg-emoji>', "🎭", "◈"),
    "bot": ('<tg-emoji emoji-id="4904565554943099861">🤖</tg-emoji>', "🤖", "◈"),
    "cloud": ("☁️", "☁️", "◎"),
    "coin": ('<tg-emoji emoji-id="5409146941466509739">🪙</tg-emoji>', "🪙", "▸"),
    "wallet": ('<tg-emoji emoji-id="5408994848084624514">💸</tg-emoji>', "💸", "$"),
    "question": ('<tg-emoji emoji-id="5332409813055864515">❓</tg-emoji>', "❓", "?"),
    "fire": ('<tg-emoji emoji-id="5116414868357907335">🔥</tg-emoji>', "🔥", "*"),
    "star": ('<tg-emoji emoji-id="5332567919391963505">⭐</tg-emoji>', "⭐", "★"),
    "ghost": ('<tg-emoji emoji-id="4916016466035213359">👻</tg-emoji>', "👻", "○"),
    "battery": ('<tg-emoji emoji-id="5084813564145828384">🔋</tg-emoji>', "🔋", "="),
    "battery_low": ('<tg-emoji emoji-id="5404733115245562664">🪫</tg-emoji>', "🪫", "="),
    "toolbox": ('<tg-emoji emoji-id="5118686540985271080">🧰</tg-emoji>', "🧰", "◈"),
    "map": ('<tg-emoji emoji-id="5348342251938423329">🗺️</tg-emoji>', "🗺️", "◈"),
    "search": ('<tg-emoji emoji-id="5118590136149345664">🔍</tg-emoji>', "🔍", "?"),
    "stream": ('<tg-emoji emoji-id="5355066006060444466">🌊</tg-emoji>', "🌊", "~"),
    "dna": ('<tg-emoji emoji-id="5355263716289978541">🔬</tg-emoji>', "🔬", "◈"),
    "tag": ('<tg-emoji emoji-id="5409275081815786154">🏷️</tg-emoji>', "🏷️", "#"),
    "sliders": ('<tg-emoji emoji-id="5355096685011837945">🎛️</tg-emoji>', "🎛️", "≡"),
    "donut": ('<tg-emoji emoji-id="5352537335474989428">🛞</tg-emoji>', "🛞", "◎"),
    "saturn": ('<tg-emoji emoji-id="5134452506935427991">🪐</tg-emoji>', "🪐", "◈"),
    "toggle": ('<tg-emoji emoji-id="5346270183621171895">🔛</tg-emoji>', "🔛", "⇄"),
    "hex": ('<tg-emoji emoji-id="5398051516227564108">🔷</tg-emoji>', "🔷", "◆"),
    "list": ('<tg-emoji emoji-id="5352957447701047124">📋</tg-emoji>', "📋", "≡"),
    "docs": ('<tg-emoji emoji-id="5352957447701047124">📖</tg-emoji>', "📚", "▪"),
}

MINIMAL_ADAPTIVE_ICONS: Dict[str, Union[Tuple[str, str], str]] = {
    "spark": ('<tg-emoji emoji-id="5348179313764112796">✳️</tg-emoji>', "✦"),
    "wait": ('<tg-emoji emoji-id="5350601434800889611">⏳</tg-emoji>', "~"),
    "ok": ('<tg-emoji emoji-id="5350552124281368665">✅</tg-emoji>', "✓"),
    "warn": ('<tg-emoji emoji-id="5332431395266524007">❗️</tg-emoji>', "!"),
    "err": ('<tg-emoji emoji-id="5352826511328061481">✖️</tg-emoji>', "×"),
    "cross": ('<tg-emoji emoji-id="5352826511328061481">✖️</tg-emoji>', "×"),
    "gear": ('<tg-emoji emoji-id="5348038425951904524">🎚️</tg-emoji>', "≡"),
    "sliders": ('<tg-emoji emoji-id="5355096685011837945">🎛️</tg-emoji>', "≡"),
    "brain": ('<tg-emoji emoji-id="5352534827214085081">🧠</tg-emoji>', "◆"),
    "wave": ('<tg-emoji emoji-id="4918354603281482671">👋</tg-emoji>', "»"),
    "pc": ('<tg-emoji emoji-id="5454079785510660283">💻</tg-emoji>', "▣"),
    "ufo": ('<tg-emoji emoji-id="5116380246626534280">🛸</tg-emoji>', "◈"),
    "ultra": ('<tg-emoji emoji-id="5332366494015715581">💎</tg-emoji>', "★"),
    "diamond": ('<tg-emoji emoji-id="5330035503595027416">💎</tg-emoji>', "◆"),
    "bolt": ('<tg-emoji emoji-id="5116093437300442328">⚡️</tg-emoji>', "*"),
    "stats": ('<tg-emoji emoji-id="5352925201086587223">📊</tg-emoji>', "≡"),
    "trash": ('<tg-emoji emoji-id="5348118479847333898">🗑️</tg-emoji>', "×"),
    "cli": ('<tg-emoji emoji-id="5409076727341154520">🖥</tg-emoji>', ">"),
    "paint": ('<tg-emoji emoji-id="5355096685011837945">🎛️</tg-emoji>', "◈"),
    "shield": ('<tg-emoji emoji-id="5404870695932956023">🛡️</tg-emoji>', "◈"),
    "map": ('<tg-emoji emoji-id="5348342251938423329">🗺️</tg-emoji>', "◈"),
    "search": ('🔍', "?"),
    "orch": ('<tg-emoji emoji-id="5350737576674243497">💠</tg-emoji>', "◈"),
    "crown": ('<tg-emoji emoji-id="5332764774923009578">👑</tg-emoji>', "★"),
    "box": ('<tg-emoji emoji-id="5332444344592926702">📦</tg-emoji>', "◈"),
    "folder": ('<tg-emoji emoji-id="5409332664442324482">📁</tg-emoji>', "▸"),
    "music": ('<tg-emoji emoji-id="5172447776205702031">🎵</tg-emoji>', "♪"),
    "mic": ('<tg-emoji emoji-id="5407016517428610262">🎤</tg-emoji>', "▸"),
    "sound": ('<tg-emoji emoji-id="5420367985908947060">🔊</tg-emoji>', "▸"),
    "dna": ('<tg-emoji emoji-id="5355263716289978541">🔬</tg-emoji>', "◈"),
    "donut": ('<tg-emoji emoji-id="5352537335474989428">🛞</tg-emoji>', "◎"),
    "saturn": ('<tg-emoji emoji-id="5134452506935427991">🪐</tg-emoji>', "◈"),
    "stop": ('<tg-emoji emoji-id="5345908598914458301">⭕</tg-emoji>', "■"),
    "sleep": ('<tg-emoji emoji-id="5116477497571017377">💤</tg-emoji>', "~"),
    "refresh": ('<tg-emoji emoji-id="5352804838923087092">🔄</tg-emoji>', "↻"),
    "stream": ('<tg-emoji emoji-id="5355066006060444466">🌊</tg-emoji>', "~"),
    "toggle": ('<tg-emoji emoji-id="5346270183621171895">🔛</tg-emoji>', "⇄"),
    "hex": ('<tg-emoji emoji-id="5398051516227564108">🔷</tg-emoji>', "◆"),
    "list": ('<tg-emoji emoji-id="5352957447701047124">📋</tg-emoji>', "≡"),
    "docs": "▪",
    "pin": "›",
    "tools": "·",
    "skills": "·",
    "toolbox": ('<tg-emoji emoji-id="5118686540985271080">🧰</tg-emoji>', "·"),
    "note": "·",
    "globe": ('<tg-emoji emoji-id="5352830479877843657">🌐</tg-emoji>', "◎"),
    "keys": ('<tg-emoji emoji-id="5409282701087769434">🔒</tg-emoji>', "#"),
    "lock": "·",
    "unlock": "◦",
    "rocket": "›",
    "plug": ('<tg-emoji emoji-id="5411527152212411235">🔗</tg-emoji>', "·"),
    "med": ('<tg-emoji emoji-id="5116493590813475687">🩺</tg-emoji>', "·"),
    "bell": "·",
    "bell_off": "·",
    "info": ('<tg-emoji emoji-id="5411134407517964108">💡</tg-emoji>', "·"),
    "trend": "↗",
    "chart_down": "↘",
    "blue_dot": "●",
    "green_dot": "●",
    "red_dot": "◦",
    "gray_dot": "○",
    "pause": "||",
    "question": "?",
    "clock": "~",
    "eye": "·",
    "chat": "›",
    "edit": "✎",
    "user": "·",
    "bot": "◆",
    "cloud": "◎",
    "coin": "·",
    "wallet": "$",
    "fire": "*",
    "star": "★",
    "ghost": "○",
    "battery": "=",
    "battery_low": "=",
    "export": "↗",
    "import": "↓",
    "tag": "#",
}

PREMIUM_EMOJI_MAP: Dict[str, str] = {
    "🌉": '<tg-emoji emoji-id="5411527152212411235">🌉</tg-emoji>',
    "⚠️": '<tg-emoji emoji-id="5409235172979672859">⚠️</tg-emoji>',
    "⚠": '<tg-emoji emoji-id="5409235172979672859">⚠️</tg-emoji>',
    "✅": '<tg-emoji emoji-id="5123248930124989216">✅</tg-emoji>',
    "❌": '<tg-emoji emoji-id="5287611315588707430">❌</tg-emoji>',
    "✖️": '<tg-emoji emoji-id="5352826511328061481">✖️</tg-emoji>',
    "✖": '<tg-emoji emoji-id="5352826511328061481">✖️</tg-emoji>',
    "ℹ️": '<tg-emoji emoji-id="5411134407517964108">ℹ️</tg-emoji>',
    "ℹ": '<tg-emoji emoji-id="5411134407517964108">ℹ️</tg-emoji>',
    "❗️": '<tg-emoji emoji-id="5332431395266524007">❗️</tg-emoji>',
    "❗": '<tg-emoji emoji-id="5332431395266524007">❗️</tg-emoji>',
    "‼️": '<tg-emoji emoji-id="5116275208906343429">‼️</tg-emoji>',
    "🚫": '<tg-emoji emoji-id="5408830797513784663">🚫</tg-emoji>',
    "⛔️": '<tg-emoji emoji-id="4915890090917495591">⛔️</tg-emoji>',
    "⛔": '<tg-emoji emoji-id="4915890090917495591">⛔️</tg-emoji>',
    "🛑": '<tg-emoji emoji-id="5409339965886728904">🛑</tg-emoji>',
    "🗑️": '<tg-emoji emoji-id="5348118479847333898">🗑️</tg-emoji>',
    "🗑": '<tg-emoji emoji-id="5348118479847333898">🗑️</tg-emoji>',
    "🧹": '<tg-emoji emoji-id="5348118479847333898">🧹</tg-emoji>',
    "⏳": '<tg-emoji emoji-id="5332688668102525212">⏳</tg-emoji>',
    "⌛": '<tg-emoji emoji-id="5332688668102525212">⌛</tg-emoji>',
    "⚙️": '<tg-emoji emoji-id="4904936030232117798">⚙️</tg-emoji>',
    "⚙": '<tg-emoji emoji-id="4904936030232117798">⚙️</tg-emoji>',
    "🎛️": '<tg-emoji emoji-id="5355096685011837945">🎛️</tg-emoji>',
    "🔒": '<tg-emoji emoji-id="5409282701087769434">🔒</tg-emoji>',
    "🔑": '<tg-emoji emoji-id="5409282701087769434">🔑</tg-emoji>',
    "🧠": '<tg-emoji emoji-id="5116599934203724812">🧠</tg-emoji>',
    "💻": '<tg-emoji emoji-id="5454079785510660283">💻</tg-emoji>',
    "➕": '<tg-emoji emoji-id="5882207227997066107">➕</tg-emoji>',
    "🏛": '<tg-emoji emoji-id="5411236022149219263">🏛</tg-emoji>',
    "💬": '<tg-emoji emoji-id="5116468787377341336">💬</tg-emoji>',
    "🖥️": '<tg-emoji emoji-id="5409076727341154520">🖥</tg-emoji>',
    "🖥": '<tg-emoji emoji-id="5409076727341154520">🖥</tg-emoji>',
    "⭕️": '<tg-emoji emoji-id="5345908598914458301">⭕️</tg-emoji>',
    "⭕": '<tg-emoji emoji-id="5345908598914458301">⭕</tg-emoji>',
    "🔘": '<tg-emoji emoji-id="5346064553471944862">🔘</tg-emoji>',
    "💎": '<tg-emoji emoji-id="5332366494015715581">💎</tg-emoji>',
    "🧩": '<tg-emoji emoji-id="5350521329365853639">🧩</tg-emoji>',
    "🧰": '<tg-emoji emoji-id="5118686540985271080">🧰</tg-emoji>',
    "🛠️": '<tg-emoji emoji-id="5409076727341154520">🛠️</tg-emoji>',
    "🛠": '<tg-emoji emoji-id="5409076727341154520">🛠</tg-emoji>',
    "⏸️": '<tg-emoji emoji-id="4915890090917495591">⏸️</tg-emoji>',
    "⏸": '<tg-emoji emoji-id="4915890090917495591">⏸</tg-emoji>',
    "🌐": '<tg-emoji emoji-id="5352830479877843657">🌐</tg-emoji>',
    "🌍": '<tg-emoji emoji-id="4906943755644306322">🌍</tg-emoji>',
    "📝": '<tg-emoji emoji-id="5352957447701047124">📝</tg-emoji>',
    "📄": '<tg-emoji emoji-id="5352957447701047124">📄</tg-emoji>',
    "📜": '<tg-emoji emoji-id="5352957447701047124">📜</tg-emoji>',
    "📋": '<tg-emoji emoji-id="5352957447701047124">📋</tg-emoji>',
    "📚": '<tg-emoji emoji-id="5352957447701047124">📖</tg-emoji>',
    "🗺️": '<tg-emoji emoji-id="5348342251938423329">🗺️</tg-emoji>',
    "🗺": '<tg-emoji emoji-id="5348342251938423329">🗺</tg-emoji>',
    "⛩️": '<tg-emoji emoji-id="5348342251938423329">⛩️</tg-emoji>',
    "⛩": '<tg-emoji emoji-id="5348342251938423329">⛩</tg-emoji>',
    "📊": '<tg-emoji emoji-id="5352925201086587223">📊</tg-emoji>',
    "📈": '<tg-emoji emoji-id="5411252368794746740">📈</tg-emoji>',
    "📉": '<tg-emoji emoji-id="5411594261076412229">📉</tg-emoji>',
    "⚡️": '<tg-emoji emoji-id="5411113989243437844">⚡️</tg-emoji>',
    "⚡": '<tg-emoji emoji-id="5411113989243437844">⚡</tg-emoji>',
    "🎨": '<tg-emoji emoji-id="5408921580237522074">🎨</tg-emoji>',
    "🖼️": '<tg-emoji emoji-id="5408921580237522074">🖼️</tg-emoji>',
    "🖼": '<tg-emoji emoji-id="5408921580237522074">🖼</tg-emoji>',
    "✨": '<tg-emoji emoji-id="5330529399064266580">✨</tg-emoji>',
    "👻": '<tg-emoji emoji-id="4916016466035213359">👻</tg-emoji>',
    "📤": '<tg-emoji emoji-id="5411426838956248880">📤</tg-emoji>',
    "📥": '<tg-emoji emoji-id="5404521025465518254">📥</tg-emoji>',
    "📦": '<tg-emoji emoji-id="5332444344592926702">📦</tg-emoji>',
    "📐": '<tg-emoji emoji-id="5332444344592926702">📐</tg-emoji>',
    "💾": '<tg-emoji emoji-id="5404521025465518254">💾</tg-emoji>',
    "📁": '<tg-emoji emoji-id="5409332664442324482">📁</tg-emoji>',
    "📂": '<tg-emoji emoji-id="5409332664442324482">📂</tg-emoji>',
    "⏱️": '<tg-emoji emoji-id="5123230779593196220">⏱️</tg-emoji>',
    "⏱": '<tg-emoji emoji-id="5123230779593196220">⏱</tg-emoji>',
    "⏰": '<tg-emoji emoji-id="5123230779593196220">⏰</tg-emoji>',
    "🕒": '<tg-emoji emoji-id="4904882772637648609">🕒</tg-emoji>',
    "🕐": '<tg-emoji emoji-id="4904882772637648609">🕐</tg-emoji>',
    "🤖": '<tg-emoji emoji-id="4904565554943099861">🤖</tg-emoji>',
    "🛸": '<tg-emoji emoji-id="5116380246626534280">🛸</tg-emoji>',
    "🚀": '<tg-emoji emoji-id="5408942187490610930">🚀</tg-emoji>',
    "❓": '<tg-emoji emoji-id="5332409813055864515">❓</tg-emoji>',
    "❔": '<tg-emoji emoji-id="5332409813055864515">❔</tg-emoji>',
    "👑": '<tg-emoji emoji-id="5332764774923009578">👑</tg-emoji>',
    "🎭": '<tg-emoji emoji-id="5411236022149219263">🎭</tg-emoji>',
    "⛓": '<tg-emoji emoji-id="5411527152212411235">⛓</tg-emoji>',
    "💡": '<tg-emoji emoji-id="5411134407517964108">💡</tg-emoji>',
    "🔌": '<tg-emoji emoji-id="5411527152212411235">🔌</tg-emoji>',
    "🔗": '<tg-emoji emoji-id="5411527152212411235">🔗</tg-emoji>',
    "✏️": '<tg-emoji emoji-id="5411145621677574008">✏️</tg-emoji>',
    "✍️": '<tg-emoji emoji-id="5411145621677574008">✍️</tg-emoji>',
    "⭐️": '<tg-emoji emoji-id="5332567919391963505">⭐️</tg-emoji>',
    "⭐": '<tg-emoji emoji-id="5332567919391963505">⭐</tg-emoji>',
    "🌟": '<tg-emoji emoji-id="5332567919391963505">🌟</tg-emoji>',
    "🎵": '<tg-emoji emoji-id="5408850846421124323">🎵</tg-emoji>',
    "🎶": '<tg-emoji emoji-id="5330541850174457854">🎶</tg-emoji>',
    "🎤": '<tg-emoji emoji-id="5407016517428610262">🎤</tg-emoji>',
    "🔊": '<tg-emoji emoji-id="5420367985908947060">🔊</tg-emoji>',
    "🔇": '<tg-emoji emoji-id="5116466579764151159">🔇</tg-emoji>',
    "👁️": '<tg-emoji emoji-id="5122983123188974322">👁️</tg-emoji>',
    "👁": '<tg-emoji emoji-id="5122983123188974322">👁</tg-emoji>',
    "🔄": '<tg-emoji emoji-id="4911241630633165627">🔄</tg-emoji>',
    "🔁": '<tg-emoji emoji-id="4911241630633165627">🔁</tg-emoji>',
    "🧭": '<tg-emoji emoji-id="6030687898141987254">🧭</tg-emoji>',
    "🎯": '<tg-emoji emoji-id="5348549041728826116">🎯</tg-emoji>',
    "🔍": '<tg-emoji emoji-id="5118590136149345664">🔍</tg-emoji>',
    "🔎": '<tg-emoji emoji-id="5118590136149345664">🔎</tg-emoji>',
    "🔬": '<tg-emoji emoji-id="5355263716289978541">🔬</tg-emoji>',
    "🪙": '<tg-emoji emoji-id="5409146941466509739">🪙</tg-emoji>',
    "💰": '<tg-emoji emoji-id="5116648080787112958">💰</tg-emoji>',
    "💸": '<tg-emoji emoji-id="5408994848084624514">💸</tg-emoji>',
    "🔥": '<tg-emoji emoji-id="5116414868357907335">🔥</tg-emoji>',
    "📍": '<tg-emoji emoji-id="5104989658350093220">📍</tg-emoji>',
    "📌": '<tg-emoji emoji-id="4918327330239152795">📌</tg-emoji>',
    "🔔": '<tg-emoji emoji-id="5411335287433364660">🔔</tg-emoji>',
    "🔕": '<tg-emoji emoji-id="4918087434840834979">🔕</tg-emoji>',
    "🛡️": '<tg-emoji emoji-id="5404870695932956023">🛡️</tg-emoji>',
    "🛡": '<tg-emoji emoji-id="5404870695932956023">🛡</tg-emoji>',
    "🏷️": '<tg-emoji emoji-id="5409275081815786154">🏷️</tg-emoji>',
    "🏷": '<tg-emoji emoji-id="5409275081815786154">🏷</tg-emoji>',
    "👤": '<tg-emoji emoji-id="4904848288345228262">👤</tg-emoji>',
    "💤": '<tg-emoji emoji-id="5116477497571017377">💤</tg-emoji>',
    "🩺": '<tg-emoji emoji-id="5116493590813475687">🩺</tg-emoji>',
    "💊": '<tg-emoji emoji-id="5134469678214677470">💊</tg-emoji>',
    "🌊": '<tg-emoji emoji-id="5355066006060444466">🌊</tg-emoji>',
    "🧬": '<tg-emoji emoji-id="5355263716289978541">🧬</tg-emoji>',
    "🪐": '<tg-emoji emoji-id="5134452506935427991">🪐</tg-emoji>',
    "🪫": '<tg-emoji emoji-id="5404733115245562664">🪫</tg-emoji>',
    "🔋": '<tg-emoji emoji-id="5084813564145828384">🔋</tg-emoji>',
    "🏭": '<tg-emoji emoji-id="5411609108778353727">🏭</tg-emoji>',
    "🔮": '<tg-emoji emoji-id="5332723564711804828">🔮</tg-emoji>',
    "🧪": '<tg-emoji emoji-id="5409384770985557040">🧪</tg-emoji>',
    "🛰️": '<tg-emoji emoji-id="5352830479877843657">🛰️</tg-emoji>',
    "🛰": '<tg-emoji emoji-id="5352830479877843657">🛰</tg-emoji>',
    "📡": '<tg-emoji emoji-id="5120722716260828125">📡</tg-emoji>',
    "🔷": '<tg-emoji emoji-id="5398051516227564108">🔷</tg-emoji>',
    "📎": '<tg-emoji emoji-id="5411527152212411235">📎</tg-emoji>',
    "📏": '<tg-emoji emoji-id="5348038425951904524">📏</tg-emoji>',
    "🔀": '<tg-emoji emoji-id="5121007227779416740">🔀</tg-emoji>',
    "⌨️": '<tg-emoji emoji-id="5409076727341154520">⌨️</tg-emoji>',
    "⌨": '<tg-emoji emoji-id="5409076727341154520">⌨</tg-emoji>',
}

MINIMAL_LEADING_EMOJI_MAP: Dict[str, str] = {
    "✅": '<tg-emoji emoji-id="5350552124281368665">✅</tg-emoji>',
    "⚠️": '<tg-emoji emoji-id="5409235172979672859">⚠️</tg-emoji>',
    "⚠": '<tg-emoji emoji-id="5409235172979672859">⚠️</tg-emoji>',
    "❗️": '<tg-emoji emoji-id="5332431395266524007">❗️</tg-emoji>',
    "❗": '<tg-emoji emoji-id="5332431395266524007">❗️</tg-emoji>',
    "❌": '<tg-emoji emoji-id="5352826511328061481">✖️</tg-emoji>',
    "✖️": '<tg-emoji emoji-id="5352826511328061481">✖️</tg-emoji>',
    "🚫": '<tg-emoji emoji-id="5352826511328061481">🚫</tg-emoji>',
    "⛔️": '<tg-emoji emoji-id="5352826511328061481">⛔️</tg-emoji>',
    "⛔": '<tg-emoji emoji-id="5352826511328061481">⛔</tg-emoji>',
    "🛑": '<tg-emoji emoji-id="5345908598914458301">🛑</tg-emoji>',
    "⏳": '<tg-emoji emoji-id="5350601434800889611">⏳</tg-emoji>',
    "⌛": '<tg-emoji emoji-id="5350601434800889611">⌛</tg-emoji>',
    "🗑️": '<tg-emoji emoji-id="5348118479847333898">🗑️</tg-emoji>',
    "🗑": '<tg-emoji emoji-id="5348118479847333898">🗑️</tg-emoji>',
    "🧹": '<tg-emoji emoji-id="5348118479847333898">🧹</tg-emoji>',
    "⚙️": '<tg-emoji emoji-id="5348038425951904524">⚙️</tg-emoji>',
    "⚙": '<tg-emoji emoji-id="5348038425951904524">⚙️</tg-emoji>',
    "🎛️": '<tg-emoji emoji-id="5355096685011837945">🎛️</tg-emoji>',
    "🔒": '<tg-emoji emoji-id="5409282701087769434">🔒</tg-emoji>',
    "🔑": '<tg-emoji emoji-id="5409282701087769434">🔑</tg-emoji>',
    "🧠": '<tg-emoji emoji-id="5352534827214085081">🧠</tg-emoji>',
    "✨": '<tg-emoji emoji-id="5348179313764112796">✳️</tg-emoji>',
    "📊": '<tg-emoji emoji-id="5352925201086587223">📊</tg-emoji>',
    "📝": '<tg-emoji emoji-id="5352957447701047124">📝</tg-emoji>',
    "📋": '<tg-emoji emoji-id="5352957447701047124">📋</tg-emoji>',
    "📚": '<tg-emoji emoji-id="5352957447701047124">📖</tg-emoji>',
    "📄": '<tg-emoji emoji-id="5352957447701047124">📄</tg-emoji>',
    "🌐": '<tg-emoji emoji-id="5352830479877843657">🌐</tg-emoji>',
    "🌍": '<tg-emoji emoji-id="5352830479877843657">🌍</tg-emoji>',
    "🛡️": '<tg-emoji emoji-id="5404870695932956023">🛡️</tg-emoji>',
    "🛡": '<tg-emoji emoji-id="5404870695932956023">🛡</tg-emoji>',
    "🎨": '<tg-emoji emoji-id="5355096685011837945">🎨</tg-emoji>',
    "🖼️": '<tg-emoji emoji-id="5355096685011837945">🖼️</tg-emoji>',
    "🖼": '<tg-emoji emoji-id="5355096685011837945">🖼</tg-emoji>',
    "🖥️": '<tg-emoji emoji-id="5409076727341154520">🖥</tg-emoji>',
    "🖥": '<tg-emoji emoji-id="5409076727341154520">🖥</tg-emoji>',
    "🧩": '<tg-emoji emoji-id="5350521329365853639">🧩</tg-emoji>',
    "🧰": '<tg-emoji emoji-id="5350521329365853639">🧰</tg-emoji>',
    "🎭": '<tg-emoji emoji-id="5350737576674243497">🎭</tg-emoji>',
    "⛩️": '<tg-emoji emoji-id="5348342251938423329">⛩️</tg-emoji>',
    "🗺️": '<tg-emoji emoji-id="5348342251938423329">🗺️</tg-emoji>',
    "🧭": '<tg-emoji emoji-id="6030687898141987254">🧭</tg-emoji>',
    "🎯": '<tg-emoji emoji-id="5348549041728826116">🎯</tg-emoji>',
    "🔬": '<tg-emoji emoji-id="5355263716289978541">🔬</tg-emoji>',
    "🏭": '<tg-emoji emoji-id="5352537335474989428">🏭</tg-emoji>',
    "💤": '<tg-emoji emoji-id="5116477497571017377">💤</tg-emoji>',
    "⚡️": '<tg-emoji emoji-id="5116093437300442328">⚡️</tg-emoji>',
    "⚡": '<tg-emoji emoji-id="5116093437300442328">⚡</tg-emoji>',
    "🔥": '<tg-emoji emoji-id="5116093437300442328">🔥</tg-emoji>',
    "🪫": '<tg-emoji emoji-id="5404733115245562664">🪫</tg-emoji>',
    "ℹ️": '<tg-emoji emoji-id="5348179313764112796">ℹ️</tg-emoji>',
    "ℹ": '<tg-emoji emoji-id="5348179313764112796">ℹ️</tg-emoji>',
    "💡": '<tg-emoji emoji-id="5348179313764112796">💡</tg-emoji>',
    "🎵": '<tg-emoji emoji-id="5172447776205702031">🎵</tg-emoji>',
    "🎤": '<tg-emoji emoji-id="5407016517428610262">🎤</tg-emoji>',
    "🤖": '<tg-emoji emoji-id="5352534827214085081">🤖</tg-emoji>',
    "🔄": '<tg-emoji emoji-id="5352804838923087092">🔄</tg-emoji>',
    "📤": '<tg-emoji emoji-id="5411426838956248880">📤</tg-emoji>',
    "📥": '<tg-emoji emoji-id="5404521025465518254">📥</tg-emoji>',
    "📦": '<tg-emoji emoji-id="5332444344592926702">📦</tg-emoji>',
    "📐": '<tg-emoji emoji-id="5332444344592926702">📐</tg-emoji>',
    "📁": '<tg-emoji emoji-id="5409332664442324482">📁</tg-emoji>',
    "🕒": '<tg-emoji emoji-id="4904882772637648609">🕒</tg-emoji>',
}

PROVIDER_PREMIUM_EMOJI_IDS: Dict[str, str] = {
    "google": "5330529399064266580",
    "agy": "5330529399064266580",
    "antigravity": "5330529399064266580",
    "openai": "5116599934203724812",
    "openrouter": "5352830479877843657",
    "deepseek": "5398051516227564108",
    "anthropic": "5332723564711804828",
    "huggingface": "5332567919391963505",
    "qwen": "5355066006060444466",
    "groq": "5411113989243437844",
    "xai": "5408942187490610930",
    "cohere": "5350737576674243497",
    "custom": "5350521329365853639",
    "claude_code": "5409076727341154520",
    "opencode": "5409076727341154520",
    "codex": "5409076727341154520",
    "gh_copilot": "5409076727341154520",
    "qwen_cli": "5409076727341154520",
    "orchestrator": "5411236022149219263",
    "perplexity": "5118590136149345664",
}

BUTTON_EMOJI_ID_MAP: Dict[str, str] = {
    "🏷": "5409275081815786154",
    "☑️": "5350552124281368665",
    "▫️": "5350363386238512939",
    "📖": "5352957447701047124",
    "☁️": "5411527152212411235",
    "🔘": "5346064553471944862",
    "⭕": "5345908598914458301",
    "⭕️": "5345908598914458301",
    "📁": "5409332664442324482",
    "🚫": "5408830797513784663",
    "👁️": "5122983123188974322",
    "👁": "5122983123188974322",
    "💬": "5116468787377341336",
    "🚀": "5408942187490610930",
    "🛠️": "5409076727341154520",
    "🛠": "5409076727341154520",
    "🩺": "5116493590813475687",
    "🌉": "5411527152212411235",
    "🔄": "4911241630633165627",
    "🔁": "4911241630633165627",
    "📥": "5404521025465518254",
    "📤": "5411426838956248880",
    "🗑️": "5348118479847333898",
    "🗑": "5348118479847333898",
    "🧹": "5348118479847333898",
    "✖️": "5352826511328061481",
    "✖": "5352826511328061481",
    "❌": "5287611315588707430",
    "⚙️": "4904936030232117798",
    "⚙": "4904936030232117798",
    "🔒": "5409282701087769434",
    "🔑": "5409282701087769434",
    "🎭": "5411236022149219263",
    "📦": "5332444344592926702",
    "🧩": "5350521329365853639",
    "🧰": "5118686540985271080",
    "⚡️": "5411113989243437844",
    "⚡": "5411113989243437844",
    "🎨": "5408921580237522074",
    "🌐": "5352830479877843657",
    "🌍": "4906943755644306322",
    "↕️": "5121007227779416740",
    "↕": "5121007227779416740",
    "🧠": "5116599934203724812",
    "🏛": "5411236022149219263",
    "📐": "5332444344592926702",
    "➕": "5882207227997066107",
    "💻": "5454079785510660283",
    "📝": "5352957447701047124",
    "📌": "4918327330239152795",
    "📋": "5352957447701047124",
    "⌨️": "5409076727341154520",
    "⌨": "5409076727341154520",
    "🖥️": "5409076727341154520",
    "🖥": "5409076727341154520",
    "🖱️": "5409177929655550508",
    "🖱": "5409177929655550508",
    "💸": "5408994848084624514",
    "🗜️": "5404723589008101395",
    "🗜": "5404723589008101395",
    "🔗": "5411527152212411235",
    "🎙️": "5409345167092121703",
    "🎙": "5409345167092121703",
    "🎧": "4904973211763999824",
    "📰": "5352957447701047124",
    "🩹": "5330502134611873552",
    "🧪": "5409384770985557040",
    "🛸": "5116380246626534280",
    "🌊": "5355066006060444466",
    "⏱️": "5123230779593196220",
    "⏱": "5123230779593196220",
    "◀️": "5350645544115020973",
    "▶️": "5350454607048913749",
    "⬅️": "5350645544115020973",
    "➡️": "5350454607048913749",
    "🔙": "5350771730254179227",
    "⬆️": "5350814770121452661",
    "⬇️": "5350456101697529175",
    "💾": "5404521025465518254",
    "✍️": "5411145621677574008",
    "✏️": "5411145621677574008",
    "📡": "5120722716260828125",
    "🤖": "4904565554943099861",
    "👑": "5332764774923009578",
    "🏷️": "5409275081815786154",
    "✅": "5123248930124989216",
    "⛔️": "4915890090917495591",
    "⛔": "4915890090917495591",
    "⏸️": "4915890090917495591",
    "⏸": "4915890090917495591",
    "⚠️": "5409235172979672859",
    "⭐": "5332567919391963505",
    "⭐️": "5332567919391963505",
    "⛓": "5411527152212411235",
    "🛡": "5404870695932956023",
    "🛡️": "5404870695932956023",
    "🔢": "5355096685011837945",
    "📄": "5352957447701047124",
    "🧭": "6030687898141987254",
    "🎯": "5348549041728826116",
    "🔍": "5118590136149345664",
    "🔎": "5118590136149345664",
    "📊": "5352925201086587223",
    "🗺️": "5348342251938423329",
    "🗺": "5348342251938423329",
    "❓": "5332409813055864515",
    "🔨": "5940433880585605708",
    "🔌": "5411527152212411235",
}

ASCII_EMOJI_MAP: Dict[str, str] = {
    "🌉": "⇄",
    "📍": "◈", "💬": ">", "🔋": "=", "🪫": "=", "🕔": "◷", "🔔": "•", "🔕": "·",
    "📛": "▸", "📝": "✎", "⚙️": "⚙", "⚙": "⚙", "🎛️": "≡", "🧩": "◈",
    "🧰": "◈", "🛠": "⚙", "🛠️": "⚙", "🔨": "⚙", "🧠": "◆", "🔑": "#",
    "🔒": "▪", "🔓": "▫", "🪟": "▪", "🌍": "◎", "🌐": "◎", "🩹": "+",
    "🪙": "▸", "💰": "$", "💸": "$", "✅": "✓", "⚠️": "!", "⚠": "!",
    "🚫": "✕", "ℹ️": "[i]", "ℹ": "[i]", "⏸": "||", "⏸️": "||",
    "⏳": "~", "⌛": "~", "🟢": "+", "🔴": "-", "🔵": "●",
    "⚪": "○", "⚪️": "○", "⭕": "-", "⭕️": "-", "🔘": "+", "💎": "◆",
    "🛸": "◈", "🚀": "»", "🔌": "◈", "🩺": "◈", "💊": "◈", "🛰": "▸",
    "🛰️": "▸", "📌": "▸", "🪐": "◈", "⛔": "✕", "⛔️": "✕",
    "🤔": "?", "👩‍💻": ">", "💣": "!", "🤬": "!", "🔄": "~", "🔁": "~",
    "🖥": ">", "🖥️": ">", "🖱": ">", "🖱️": ">", "⌨️": ">", "⌨": ">", "✨": "◈", "⚡": "*", "⚡️": "*",
    "📊": "≡", "📈": "↗", "📉": "↘", "🔗": "~", "💡": "[i]", "✏️": "✎", "✍️": "✎",
    "🗑": "✕", "🗑️": "✕", "🧹": "✕", "🗺": "◈", "🗺️": "◈", "✖️": "✕",
    "✖": "✕", "👩‍🎨": "◈", "👉": "▸", "❓": "?", "❔": "?", "❌": "✕",
    "😀": "▸", "😐": "~", "🤖": "◈", "🔍": "?", "🔎": "?", "🌟": "★", "⭐": "★", "⭐️": "★",
    "❗️": "!", "❗": "!", "‼️": "!!", "🎨": "◈", "🖼️": "◈", "🖼": "◈",
    "📁": "▸", "📂": "▸", "📤": "↗", "📥": "↓", "📦": "◈", "🗜": "◈", "🗜️": "◈", "💾": "▸",
    "📋": "≡", "📄": "▪", "📜": "▪", "📖": "▪", "📚": "▪", "⛩️": "◈", "⛩": "◈",
    "🏷️": "#", "🏷": "#", "👤": "▸", "🦊": "◈", "💤": "~", "🛑": "■",
    "👑": "★", "🎭": "◈", "🏛": "◈", "⛓": "~", "🔬": "◈", "🧬": "◈",
    "🎤": "▸", "🔊": "▸", "🔇": "·", "🎵": "♪", "🎶": "♪", "👁️": "◎", "👁": "◎",
    "👻": "○", "🔥": "*", "🛡️": "◈", "🛡": "◈", "🌊": "~", "🎯": "◎",
    "☁️": "◎", "☁": "◎", "📏": "≡", "🏭": "◈", "🧭": "◎", "🔮": "◈", "🧪": "◈",
    "⏱️": "◷", "⏱": "◷", "⏰": "◷", "🕒": "◷", "🕐": "◷", "🏃": "»", "🐌": "~",
    "🎙": "◉", "🎙️": "◉", "🎧": "◉", "💻": "▣", "📰": "≡", "📐": "△",
    "🔢": "#", "📡": "◈", "🔷": "◆", "📎": "·", "🔀": "⇄", "➕": "+",
    "◀️": "<", "▶️": ">", "⬅️": "<", "➡️": ">", "🔙": "<", "⬆️": "^", "⬇️": "v",
    "🆔": "#", "📩": ">", "🛞": "◎", "🔛": "⇄",
}

MINIMAL_EMOJI_MAP: Dict[str, str] = {
    **ASCII_EMOJI_MAP,
    "✅": "✓",
    "❌": "×",
    "✖️": "×",
    "✖": "×",
    "🚫": "×",
    "⛔": "×",
    "⛔️": "×",
    "🗑": "×",
    "🗑️": "×",
    "🧹": "×",
    "🔄": "↻",
    "🔁": "↻",
    "⚙️": "·",
    "⚙": "·",
    "📌": "›",
    "👉": "›",
    "🟢": "●",
    "⚪": "○",
    "⚪️": "○",
    "🔴": "◦",
    "⭕": "◦",
    "⭕️": "◦",
    "🔘": "●",
    "⏳": "~",
    "⌛": "~",
    "ℹ️": "·",
    "ℹ": "·",
    "💡": "·",
    "✨": "✦",
    "✳️": "✦",
    "✳": "✦",
    "❗️": "!",
    "❗": "!",
    "🤖": "◆",
    "🔎": "?",
    "🔍": "?",
    "🧩": "·",
    "🔀": "⇄",
    "📥": "↓",
    "📤": "↗",
    "⏱": "~",
    "⏱️": "~",
    "◀️": "‹",
    "▶️": "›",
    "⬅️": "‹",
    "➡️": "›",
    "🔙": "‹",
    "⬆️": "↑",
    "⬇️": "↓",
}

_MINIMAL_BUTTON_MAP: Dict[str, str] = {
    **MINIMAL_EMOJI_MAP,
    "⚙️": "⚙",
    "⚙": "⚙",
    "🔒": "",
    "🔑": "",
    "📝": "",
    "📌": "",
    "📋": "",
    "⌨️": "",
    "⌨": "",
    "🌍": "",
    "🌐": "",
    "🌊": "",
    "🎨": "",
    "🎭": "",
    "📦": "",
    "🗜": "",
    "🗜️": "",
    "🧩": "",
    "🧰": "",
    "🧠": "",
    "🏷️": "",
    "📖": "",
    "📡": "",
    "🤖": "",
    "👑": "",
    "💾": "",
    "✍️": "",
    "✏️": "",
    "🔢": "",
    "🖥": "",
    "🖥️": "",
    "🖱": "",
    "🖱️": "",
    "💸": "",
    "⏱": "",
    "⏱️": "",
    "🏛": "",
    "⛓": "",
    "🎯": "",
    "📄": "",
    "🛡": "",
    "🛡️": "",
}


def _compile_emoji_re(mapping: Dict[str, str]) -> re.Pattern:
    ordered = sorted(mapping.keys(), key=len, reverse=True)
    return re.compile("|".join(re.escape(k) for k in ordered))


_PREMIUM_EMOJI_RE = _compile_emoji_re(PREMIUM_EMOJI_MAP)
_ASCII_EMOJI_RE = _compile_emoji_re(ASCII_EMOJI_MAP)
_MINIMAL_EMOJI_RE = _compile_emoji_re(MINIMAL_EMOJI_MAP)
_MINIMAL_BTN_RE = _compile_emoji_re(_MINIMAL_BUTTON_MAP)
_MINIMAL_LEADING_RE = re.compile(
    r"^((?:\s|<(?:b|i|u|s|blockquote(?:\s+[^>]*)?|strong|em)>)*)("
    + "|".join(re.escape(k) for k in sorted(MINIMAL_LEADING_EMOJI_MAP.keys(), key=len, reverse=True))
    + r")"
)
_BTN_LEADING_EMOJI_RE = re.compile(
    r"^((?:[✓·•]\s+)?)(?:"
    + "|".join(re.escape(k) for k in sorted(BUTTON_EMOJI_ID_MAP.keys(), key=len, reverse=True))
    + r")(\s*)"
)
_BTN_EXTRACT_EMOJI_RE = re.compile(
    r"^((?:[✓·•]\s+)?)("
    + "|".join(re.escape(k) for k in sorted(BUTTON_EMOJI_ID_MAP.keys(), key=len, reverse=True))
    + r")(\s*.*)$",
    re.DOTALL,
)

_PROTECTED_SEG_RE = re.compile(
    r"(<tg-emoji\s+[^>]+>.*?</tg-emoji>|<code>.*?</code>|<pre>.*?</pre>|<[^>]+>)",
    flags=re.DOTALL | re.IGNORECASE,
)
_ASCII_PROTECTED_SEG_RE = re.compile(
    r"(<code>.*?</code>|<pre>.*?</pre>|<[^>]+>)",
    flags=re.DOTALL | re.IGNORECASE,
)

_PANEL_SEPARATOR = "﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏﹏"


def resolve_theme_mode(ui_theme: object, premium_emojis: object = True) -> str:
    raw = str(ui_theme or "").strip().lower()
    prem_flag = bool(premium_emojis)
    if raw in ("minimal", "min", "compact", "clean"):
        return "minimal"
    if raw == "ascii":
        return "ascii"
    if raw == "hybrid":
        return "hybrid" if prem_flag else "ascii"
    if not prem_flag:
        return "emoji"
    if raw in ("premium", "emoji"):
        return raw
    return "premium"


def is_ascii_layout(mode: str) -> bool:
    return mode in ("ascii", "hybrid")


def is_minimal_layout(mode: str) -> bool:
    return mode == "minimal"


def resolve_ui_icon(key: str, mode: str, *, is_premium: bool = False, fallback: str = "•") -> str:
    if mode == "minimal":
        m_spec = MINIMAL_ADAPTIVE_ICONS.get(key)
        if isinstance(m_spec, tuple):
            return m_spec[0] if is_premium else m_spec[1]
        if isinstance(m_spec, str):
            return m_spec
        return fallback
    spec = UI_ICON_SPECS.get(key)
    if not spec:
        return fallback
    prem_html, std_emoji, ascii_sym = spec
    if mode == "ascii":
        return ascii_sym
    if mode in ("premium", "hybrid") and is_premium:
        return prem_html
    return std_emoji


def resolve_provider_icon(
    provider: str,
    fallback_emoji: str,
    mode: str,
    *,
    is_premium: bool = False,
) -> str:
    if mode == "ascii":
        return "◈"
    if mode in ("premium", "hybrid") and is_premium:
        eid = PROVIDER_PREMIUM_EMOJI_IDS.get(str(provider or "").strip().lower(), "5330529399064266580")
        return f'<tg-emoji emoji-id="{eid}">{fallback_emoji or "✨"}</tg-emoji>'
    return fallback_emoji or "✨"


def ascii_bar(pct: float, width: int = 10) -> str:
    val = max(0.0, min(100.0, float(pct or 0.0)))
    filled = max(0, min(width, int(round(val / 100.0 * width))))
    return "▰" * filled + "▱" * (width - filled)


def minimal_bar(pct: float, width: int = 8) -> str:
    val = max(0.0, min(100.0, float(pct or 0.0)))
    filled = max(0, min(width, int(round(val / 100.0 * width))))
    return "━" * filled + "─" * (width - filled)


def ui_ascii_panel(title: str, sections: Iterable, footer: str = "G E M I N I   N E X U S") -> str:
    parts = [f"╭── ⟨ {title} ⟩ ──╮"]
    non_empty = ["\n".join(s) if isinstance(s, (list, tuple)) else str(s) for s in sections if s]
    for idx, sec in enumerate(non_empty):
        if idx > 0:
            parts.append(_PANEL_SEPARATOR)
        parts.append(sec)
    if footer:
        parts.append(f"╰── ⟨ {footer} ⟩ ──╯")
    else:
        parts.append("╰────────────────────────────╯")
    return "\n".join(parts)


def normalize_tg_emoji(text: str, mode: str, *, is_premium: bool = False) -> str:
    if not text:
        return ""
    norm = re.sub(r'<emoji\s+document_id=["\']?(\d+)["\']?>', r'<tg-emoji emoji-id="\1">', str(text))
    norm = norm.replace("</emoji>", "</tg-emoji>")
    norm = re.sub(r"<tg-emoji\s+emoji-id=([0-9]+)>", r'<tg-emoji emoji-id="\1">', norm)

    def _sanitize_tg_emoji(match):
        tag_open = match.group(1)
        inner = match.group(2)
        if not inner:
            return ""
        if inner == "❤🔥":
            return f"{tag_open}❤\u200d🔥</tg-emoji>"
        if inner == "👩🎨":
            return f"{tag_open}👩\u200d🎨</tg-emoji>"
        if inner in ("👩💻", "👩‍💻"):
            return f"{tag_open}👩\u200d💻</tg-emoji>"
        try:
            import emoji

            em_list = emoji.emoji_list(inner)
            if em_list:
                first = em_list[0]
                leading = inner[: first["match_start"]]
                first_emoji = first["emoji"]
                trailing = inner[first["match_end"] :]
                if leading or trailing:
                    return f"{leading}{tag_open}{first_emoji}</tg-emoji>{trailing}"
        except Exception:
            pass
        return f"{tag_open}{inner}</tg-emoji>"

    norm = re.sub(r"(<tg-emoji\s+[^>]+>)(.*?)</tg-emoji>", _sanitize_tg_emoji, norm, flags=re.DOTALL)

    keep_premium = (mode in ("premium", "hybrid", "minimal")) and bool(is_premium)
    if not keep_premium:
        def _unwrap_tg_emoji(match):
            inner = match.group(2) or ""
            if mode == "minimal":
                return MINIMAL_EMOJI_MAP.get(inner, inner or "•")
            if mode == "ascii":
                return ASCII_EMOJI_MAP.get(inner, inner or "•")
            return inner

        norm = re.sub(r"(<tg-emoji\s+[^>]+>)(.*?)</tg-emoji>", _unwrap_tg_emoji, norm, flags=re.DOTALL)
    return norm


def apply_ui_theme_text(
    text: str,
    mode: str,
    *,
    is_premium: bool = False,
    promote_leading: bool = False,
) -> str:
    norm = normalize_tg_emoji(text, mode, is_premium=is_premium)
    if not norm:
        return norm

    if mode in ("premium", "hybrid") and is_premium:
        segments = _PROTECTED_SEG_RE.split(norm)
        out = []
        for idx, seg in enumerate(segments):
            if idx % 2 == 1 or not seg:
                out.append(seg)
                continue
            out.append(_PREMIUM_EMOJI_RE.sub(lambda m: PREMIUM_EMOJI_MAP[m.group(0)], seg))
        return "".join(out)

    if mode == "minimal":
        if is_premium and promote_leading and "<tg-emoji" not in norm:
            m_lead = _MINIMAL_LEADING_RE.match(norm)
            if m_lead:
                prefix_tags, lead_em = m_lead.group(1), m_lead.group(2)
                norm = f"{prefix_tags}{MINIMAL_LEADING_EMOJI_MAP[lead_em]}{norm[m_lead.end():]}"
        segments = _PROTECTED_SEG_RE.split(norm)
        out = []
        for idx, seg in enumerate(segments):
            if idx % 2 == 1 or not seg:
                out.append(seg)
                continue
            out.append(_MINIMAL_EMOJI_RE.sub(lambda m: MINIMAL_EMOJI_MAP[m.group(0)], seg))
        return "".join(out)

    if mode == "ascii":
        segments = _ASCII_PROTECTED_SEG_RE.split(norm)
        out = []
        for idx, seg in enumerate(segments):
            if idx % 2 == 1 or not seg:
                out.append(seg)
                continue
            out.append(_ASCII_EMOJI_RE.sub(lambda m: ASCII_EMOJI_MAP[m.group(0)], seg))
        return "".join(out)

    return norm


_CONTROL_LABELS = {"◀️": "Назад", "▶️": "Далее", "🔄": "Повтор", "🗑": "Удалить"}


def theme_buttons(
    reply_markup: Any,
    mode: str,
    *,
    is_premium: bool = False,
    supports_button_emoji: bool = False,
) -> Any:
    if not isinstance(reply_markup, list):
        return reply_markup

    def _adapt_btn(btn: Any) -> Any:
        if not isinstance(btn, dict):
            return btn
        new_btn = dict(btn)
        raw_text = str(new_btn.get("text") or "")

        if mode in ("premium", "hybrid") and is_premium and supports_button_emoji:
            if not new_btn.get("emoji_id") and raw_text:
                m = _BTN_EXTRACT_EMOJI_RE.match(raw_text)
                if m:
                    prefix_mark, em, rest = m.group(1), m.group(2), m.group(3).lstrip()
                    candidate_text = f"{prefix_mark}{rest}".strip()
                    if not candidate_text and (
                        str(btn.get("data") or "").startswith("gemini:")
                        or getattr(btn.get("callback"), "__name__", "") in {
                            "_gcfg_models_page_cb", "_gorch_model_page_cb", "_gorch_delete_preset_cb",
                        }
                    ):
                        candidate_text = _CONTROL_LABELS.get(em, "")
                    if candidate_text:
                        new_btn["emoji_id"] = BUTTON_EMOJI_ID_MAP[em]
                        new_btn["text"] = candidate_text
            return new_btn

        new_btn.pop("emoji_id", None)
        if not raw_text:
            return new_btn

        if mode == "minimal":
            converted = _MINIMAL_BTN_RE.sub(lambda m: _MINIMAL_BUTTON_MAP[m.group(0)], raw_text)
            converted = re.sub(r"\s{2,}", " ", converted).strip()
            new_btn["text"] = converted or raw_text
        elif mode == "ascii":
            converted = _ASCII_EMOJI_RE.sub(lambda m: ASCII_EMOJI_MAP[m.group(0)], raw_text)
            converted = re.sub(r"\s{2,}", " ", converted).strip()
            new_btn["text"] = converted or raw_text
        return new_btn

    out_rows: List[Any] = []
    for row in reply_markup:
        if isinstance(row, list):
            out_rows.append([_adapt_btn(b) for b in row])
        elif isinstance(row, dict):
            out_rows.append(_adapt_btn(row))
        else:
            out_rows.append(row)
    return out_rows
