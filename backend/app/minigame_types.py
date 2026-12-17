"""Допустимые игровые типы мини-игр для случайного выбора в миссии.

Только «настоящие» мини-игры с экраном и хендлером; legacy-типы и team сюда не
входят. Порядок не важен — выбор равновероятный.
"""

from __future__ import annotations

MINIGAME_MISSION_TYPES: tuple[str, ...] = (
    "cipher",
    "memory",
    "impulse",
    "commutation",
    "laser",
)
