"""Обучающие YouTube-ролики CHIMERA Protocol по языкам.

Единственный источник ID для публичного сайта и Telegram-бота. Сайт получает
их через GET /api/v1/content/tutorial-videos, бот читает этот же модуль.

ID задаются здесь после публикации роликов. Переменные окружения
TUTORIAL_VIDEO_ID_RU / EN / ZH позволяют переопределить значение без
изменения кода (принимается как 11-символьный ID, так и обычная ссылка).
Пустая или некорректная настройка означает «для этого языка ролика пока нет»:
сайт скрывает секцию, а бот не показывает кнопку обучения.
"""

from __future__ import annotations

import os
import re
from urllib.parse import parse_qs, urlparse

SUPPORTED_VIDEO_LANGUAGES = ("ru", "en", "zh")

# Опубликованные YouTube Shorts; ID один и тот же для /shorts/ и /watch?v=.
DEFAULT_TUTORIAL_VIDEO_IDS: dict[str, str] = {
    "ru": "tbURNnVxlvg",
    "en": "eLk2SQqudeI",
    "zh": "CJLBoUl_Wqk",
}

_YOUTUBE_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def _normalized_language(language: str | None) -> str:
    base = (language or "").strip().lower().split("-")[0]
    return base if base in SUPPORTED_VIDEO_LANGUAGES else "ru"


def _video_id_from_value(value: str | None) -> str:
    """Вернуть валидный YouTube ID из ID или ссылки; иначе пустую строку."""
    text = (value or "").strip()
    if not text:
        return ""
    if _YOUTUBE_VIDEO_ID_RE.fullmatch(text):
        return text

    try:
        parsed = urlparse(text if "://" in text else f"https://{text}")
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    if host == "youtu.be":
        candidate = parsed.path.lstrip("/").split("/", 1)[0]
    elif host in {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
    }:
        if parsed.path == "/watch":
            candidate = (parse_qs(parsed.query).get("v") or [""])[0]
        elif parsed.path.startswith(("/shorts/", "/embed/", "/live/")):
            parts = parsed.path.split("/")
            candidate = parts[2] if len(parts) > 2 else ""
        else:
            candidate = ""
    else:
        candidate = ""
    return candidate if _YOUTUBE_VIDEO_ID_RE.fullmatch(candidate) else ""


def tutorial_video_id(language: str | None) -> str:
    """Настроенный YouTube ID для языка (или пустая строка)."""
    lang = _normalized_language(language)
    raw = os.environ.get(f"TUTORIAL_VIDEO_ID_{lang.upper()}")
    if raw is None:
        raw = DEFAULT_TUTORIAL_VIDEO_IDS.get(lang, "")
    return _video_id_from_value(raw)


def tutorial_video_url(language: str | None) -> str | None:
    """Обычная ссылка на YouTube для кнопки бота; None — ролика ещё нет."""
    video_id = tutorial_video_id(language)
    if not video_id:
        return None
    return f"https://www.youtube.com/watch?v={video_id}"


def tutorial_videos_payload() -> dict[str, dict[str, str | None]]:
    """Публичный контракт для сайта: все три языка и их ссылки для встройки."""
    payload: dict[str, dict[str, str | None]] = {}
    for language in SUPPORTED_VIDEO_LANGUAGES:
        video_id = tutorial_video_id(language)
        payload[language] = {
            "videoId": video_id or None,
            "url": (
                f"https://www.youtube.com/watch?v={video_id}" if video_id else None
            ),
            "embedUrl": (
                f"https://www.youtube-nocookie.com/embed/{video_id}?rel=0"
                if video_id
                else None
            ),
        }
    return payload
