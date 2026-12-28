"""Публичные данные сайта, не требующие авторизации игрока."""

from fastapi import APIRouter

from app.tutorial_videos import tutorial_videos_payload

router = APIRouter(prefix="/api/v1/content", tags=["content"])


@router.get("/tutorial-videos")
def get_tutorial_videos() -> dict[str, dict[str, str | None]]:
    """YouTube-ролики обучения по языкам.

    Пустой/null ID означает, что ролик для этого языка ещё не опубликован.
    Секретов здесь нет: ID публичных обучающих видео.
    """
    return tutorial_videos_payload()
