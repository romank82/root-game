"""Общий rate limiter (slowapi).

Вынесен из main.py в отдельный модуль, чтобы роутеры могли брать лимитер,
не импортируя main: `from app.main import limiter` в роутере создаёт цикл
(main подключает роутер в конце, и при импорте роутера первым main
оказывается частично инициализированным — падает и OpenAPI-схема).

Здесь нет ни одного импорта из app.*, поэтому цикл невозможен.
"""
from __future__ import annotations

from slowapi import Limiter
from slowapi.util import get_remote_address

# Ключ — IP клиента. Значения лимитов задаются на каждом эндпоинте
# декоратором @limiter.limit(...); default_limits — общий фон.
limiter = Limiter(key_func=get_remote_address, default_limits=["200/minute"])