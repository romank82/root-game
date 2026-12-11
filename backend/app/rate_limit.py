"""Общий rate limiter (slowapi).

Вынесен из main.py в отдельный модуль, чтобы роутеры могли брать лимитер,
не импортируя main: `from app.main import limiter` в роутере создаёт цикл
(main подключает роутер в конце, и при импорте роутера первым main
оказывается частично инициализированным — падает и OpenAPI-схема).

Здесь нет ни одного импорта из app.*, поэтому цикл невозможен.
"""
from __future__ import annotations

import inspect
from typing import Any, Callable, get_type_hints

from slowapi import Limiter
from slowapi.util import get_remote_address

# Ключ — IP клиента. Значения лимитов задаются на каждом эндпоинте
# декоратором @limiter.limit(...); default_limits — общий фон.


class _SignaturePreservingLimiter(Limiter):
    """Limiter, который не ломает разбор аннотаций FastAPI.

    slowapi оборачивает эндпоинт через ``functools.wraps``. У обёртки
    ``__globals__`` остаётся от модуля slowapi, а FastAPI разрешает
    строковые аннотации (проект использует ``from __future__ import
    annotations``) именно через ``__globals__`` функции-эндпоинта.

    Из-за этого Pydantic-модель в теле запроса переставала распознаваться:
    параметр превращался в query-параметр, и любой запрос с JSON-телом
    получал 422 вместо нормальной обработки.

    Поэтому после обёртки восстанавливаем ``__signature__`` оригинала с
    РАЗРЕШЁННЫМИ аннотациями — FastAPI читает ``inspect.signature(call)``,
    а ``__signature__`` имеет приоритет.
    """

    def limit(self, limit_value: Any, *args: Any, **kwargs: Any) -> Callable:
        inner = super().limit(limit_value, *args, **kwargs)

        def decorator(func: Callable) -> Callable:
            wrapper = inner(func)
            try:
                hints = get_type_hints(func)
            except Exception:  # pragma: no cover - защита от нерезолвяемых аннотаций
                hints = {}
            try:
                signature = inspect.signature(func)
            except (TypeError, ValueError):  # pragma: no cover
                return wrapper
            parameters = [
                param.replace(annotation=hints.get(param.name, param.annotation))
                for param in signature.parameters.values()
            ]
            wrapper.__signature__ = signature.replace(parameters=parameters)
            return wrapper

        return decorator


limiter = _SignaturePreservingLimiter(
    key_func=get_remote_address, default_limits=["200/minute"]
)