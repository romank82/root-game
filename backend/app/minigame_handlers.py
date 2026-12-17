"""
Реестр обработчиков мини-игр (Sprint 8.17.14).

Каждая мини-игра — отдельный handler с двумя методами:
  - generate_session(settings: dict) -> dict — генерация сессии по параметрам сложности.
  - validate_submission(session_data: dict, sequence: list[str]) -> bool — проверка ответа.

Handler НЕ начисляет награды, НЕ меняет статус миссии, НЕ пишет в ledger/инвентарь.
Это делает mission_engine.py (порядок начислений заморожен, см. docs/roadmap-detailed.md).
"""
from __future__ import annotations

import random
from typing import Protocol


# Фиксированный алфавит cipher (A-Z + 0-9). Перенесён из mission_engine.py (8.17.14).
CIPHER_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"


class MinigameHandler(Protocol):
    """Контракт обработчика мини-игры."""

    def generate_session(self, settings: dict) -> dict:
        ...

    def validate_submission(self, session_data: dict | None, sequence: list[str] | None) -> bool:
        ...


class CipherHandler:
    """Cipher (drum-lock): генерация кода + барабанов, проверка sequence == correct_code."""

    def generate_session(self, settings: dict) -> dict:
        """Сгенерировать код + символы барабанов.

        settings: {drumCount: int 2..12, falseChoicesPerDrum: int 0..36,
                   timeLimitSeconds: int 1..3600 | None}.
        Возврат: {"correct_code": list[str], "drums": list[list[str]],
                  "timeLimitSeconds": int | None} (8.17-timer: лимит времени на
                  попытку прокидывается в сессию для таймера на фронте).
        Дефолты и клэмпы сохранены из mission_engine.generate_cipher_session (8.17.6).
        """
        drum_count = settings.get("drumCount", 4)
        false_choices = settings.get("falseChoicesPerDrum", 2)
        try:
            drum_count = int(drum_count)
            false_choices = int(false_choices)
        except (TypeError, ValueError):
            drum_count = 4
            false_choices = 2
        drum_count = max(2, min(drum_count, 12))
        false_choices = max(0, min(false_choices, 36))
        correct_code = [random.choice(CIPHER_ALPHABET) for _ in range(drum_count)]
        drums: list[list[str]] = []
        for correct in correct_code:
            false_pool = [symbol for symbol in CIPHER_ALPHABET if symbol != correct]
            if false_choices <= len(false_pool):
                false_symbols = random.sample(false_pool, false_choices)
            else:
                false_symbols = [random.choice(false_pool) for _ in range(false_choices)]
            symbols = [correct, *false_symbols]
            random.shuffle(symbols)
            drums.append(symbols)
        time_limit = settings.get("timeLimitSeconds")
        if time_limit is not None:
            try:
                time_limit = int(time_limit)
            except (TypeError, ValueError):
                time_limit = None
            if time_limit is not None:
                time_limit = max(1, min(time_limit, 3600))
        return {"correct_code": correct_code, "drums": drums, "timeLimitSeconds": time_limit}

    def validate_submission(self, session_data: dict | None, sequence: list[str] | None) -> bool:
        """Проверить ответ: sequence == session_data["correct_code"].

        session_data: player_mission.progress["cipher_session"] или None.
        Возврат: bool. Без side-effect'ов.
        """
        if not isinstance(session_data, dict):
            return False
        correct = session_data.get("correct_code")
        if not isinstance(correct, list):
            return False
        return (
            isinstance(sequence, list)
            and len(sequence) == len(correct)
            and all(isinstance(s, str) for s in sequence)
            and sequence == correct
        )


def _normalize_node_indices(sequence: list | None, required_length: int) -> list[int] | None:
    """Привести sequence impulse к list[int] индексов узлов.

    В отличие от memory, индексы не ограничены длиной sequence: это номера
    узлов поля, а длина проверяется отдельно. Строковые цифры принимаем:
    MissionSubmitPayload объявляет sequence как list[str].
    """
    if not isinstance(sequence, list):
        return None
    if len(sequence) != required_length:
        return None
    indices: list[int] = []
    for raw in sequence:
        if isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            index = raw
        elif isinstance(raw, str) and raw.strip().isdigit():
            index = int(raw.strip())
        else:
            return None
        if index < 0:
            return None
        indices.append(index)
    return indices


def _normalize_card_indices(sequence: list | None, pairs_total: int) -> list[int] | None:
    """Привести sequence memory к list[int] индексов карточек.

    Player API (MissionSubmitPayload) объявляет sequence как list[str], поэтому
    цифровые строки приводим к int: фронт может прислать как "3", так и 3.
    Любой нецифровой/отрицательный/вне диапазона элемент или неверная длина —
    None (ответ невалиден, side-effect'ов нет).
    """
    if not isinstance(sequence, list):
        return None
    if len(sequence) != pairs_total:
        return None
    indices: list[int] = []
    for raw in sequence:
        if isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            index = raw
        elif isinstance(raw, str) and raw.strip().isdigit():
            index = int(raw.strip())
        else:
            return None
        if index < 0 or index >= pairs_total:
            return None
        indices.append(index)
    return indices


class MemoryHandler:
    """Memory (пары карточек): генерация поля и проверка порядка открытий.

    sequence — порядок открытых карточек (индексы в session_data["pairs"]),
    по две карточки на ход: пара (sequence[2i], sequence[2i+1]) должна
    указывать на одинаковые значения pairs. Хендлер не начисляет награды и не
    меняет статусы — это делает mission_engine.py.
    """

    def generate_session(self, settings: dict) -> dict:
        """Сгенерировать поле карточек.

        settings: {grid_size: int 4..8 (чётное), time_limit_seconds: int|None}.
        Возврат: {"grid_size": int, "pairs": list[int],
                  "time_limit_seconds": int|None}.
        pairs — grid_size * grid_size элементов: каждый id 1..N/2 ровно 2 раза,
        перемешан. Скрывать pairs от игрока не нужно: игра на память, порядок
        проверяет сервер.
        """
        grid_size = settings.get("grid_size", 4)
        try:
            grid_size = int(grid_size)
        except (TypeError, ValueError):
            grid_size = 4
        grid_size = max(4, min(grid_size, 8))
        if grid_size % 2 != 0:
            # Нечётная сетка не разбивается на пары — округляем вниз (5→4, 7→6).
            grid_size -= 1
        pairs_count = grid_size * grid_size // 2
        pairs = [card_id for card_id in range(1, pairs_count + 1) for _ in range(2)]
        random.shuffle(pairs)
        time_limit = settings.get("time_limit_seconds")
        if time_limit is not None:
            try:
                time_limit = int(time_limit)
            except (TypeError, ValueError):
                time_limit = None
        return {
            "grid_size": grid_size,
            "pairs": pairs,
            "time_limit_seconds": time_limit,
        }

    def validate_submission(self, session_data: dict | None, sequence: list | None) -> bool:
        """Проверить порядок открытий.

        session_data: player_mission.progress["memory_session"] или None.
        sequence: список открытых карточек (индексы pairs) в порядке открытия.
        Возврат: bool. Без side-effect'ов.
        """
        if not isinstance(session_data, dict):
            return False
        pairs = session_data.get("pairs")
        if not isinstance(pairs, list) or not pairs:
            return False
        indices = _normalize_card_indices(sequence, len(pairs))
        if indices is None:
            return False
        if len(indices) % 2 != 0:
            return False

        found_cards: set[int] = set()
        for position in range(0, len(indices), 2):
            first = indices[position]
            second = indices[position + 1]

            if first in found_cards or second in found_cards:
                continue
            if first == second:
                return False

            if pairs[first] == pairs[second]:
                found_cards.add(first)
                found_cards.add(second)

        return len(found_cards) == len(pairs)


class ImpulseHandler:
    """Impulse (последовательность сигналов): вспышки узлов + повтор порядка.

    Отличие от cipher: там игрок ищет/собирает код, здесь — удерживает порядок
    вспышек. Отличие от memory: нет пар и раскладки, есть временная цепочка.

    sequence отдаётся клиенту намеренно: игра на внимание и скорость, а не на
    разгадку (как correctCode у cipher). Сервер всё равно сверяет ответ по
    progress["impulse_session"], поэтому подмена client-side не проходит.
    """

    def generate_session(self, settings: dict) -> dict:
        """Сгенерировать последовательность узлов.

        settings (snake_case, как у memory-профиля):
          sequence_length: int 3..12,
          node_count: int 4..9,
          flash_duration_ms: int 180..900,
          gap_ms: int 60..600,
          time_limit_seconds: int 1..3600 | None.

        Возврат: {"sequence": list[int], "node_count": int,
                  "flash_duration_ms": int, "gap_ms": int,
                  "time_limit_seconds": int | None}.
        """
        sequence_length = _clamp_int(settings.get("sequence_length"), 5, 3, 12)
        node_count = _clamp_int(settings.get("node_count"), 9, 4, 9)
        # Поле рисуется сеткой 2x2 / 3x2 / 3x3, поэтому допустимы только
        # 4/6/9. Старые/битые настройки не должны давать неиграбельную сессию.
        if node_count not in (4, 6, 9):
            node_count = 9
        flash_duration_ms = _clamp_int(
            settings.get("flash_duration_ms"), 420, 180, 900
        )
        gap_ms = _clamp_int(settings.get("gap_ms"), 180, 60, 600)

        sequence: list[int] = []
        for index in range(sequence_length):
            node = random.randrange(node_count)
            # Две одинаковые вспышки подряд сливаются в одну — избегаем,
            # когда узлов больше одного (на поле из 4+ узлов всегда можно).
            if index > 0 and node == sequence[index - 1] and node_count > 1:
                node = (node + 1 + random.randrange(node_count - 1)) % node_count
            sequence.append(node)

        time_limit = settings.get("time_limit_seconds")
        if time_limit is not None:
            try:
                time_limit = int(time_limit)
            except (TypeError, ValueError):
                time_limit = None
            if time_limit is not None:
                time_limit = max(1, min(time_limit, 3600))

        return {
            "sequence": sequence,
            "node_count": node_count,
            "flash_duration_ms": flash_duration_ms,
            "gap_ms": gap_ms,
            "time_limit_seconds": time_limit,
        }

    def validate_submission(self, session_data: dict | None, sequence: list | None) -> bool:
        """Проверить, что игрок повторил последовательность точно.

        session_data: player_mission.progress["impulse_session"] или None.
        sequence: порядок нажатых узлов (индексы), строки или int.
        Возврат: bool. Без side-effect'ов.
        """
        if not isinstance(session_data, dict):
            return False
        correct = session_data.get("sequence")
        if not isinstance(correct, list) or not correct:
            return False
        node_count = session_data.get("node_count", 0)
        if not isinstance(node_count, int) or node_count <= 0:
            return False
        indices = _normalize_node_indices(sequence, len(correct))
        if indices is None:
            return False
        if any(index >= node_count for index in indices):
            return False
        return indices == correct


def _clamp_int(raw: object, default: int, low: int, high: int) -> int:
    """Привести значение настройки к int в границах [low, high]."""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if isinstance(raw, bool):
        return default
    return max(low, min(value, high))


# Реестр: game_type -> handler. Новая мини-игра = новый класс + одна строка здесь.
MINIGAME_HANDLERS: dict[str, MinigameHandler] = {
    "cipher": CipherHandler(),
    "memory": MemoryHandler(),
    "impulse": ImpulseHandler(),
}


def get_handler(game_type: str) -> MinigameHandler | None:
    """Вернуть handler по game_type или None, если игра не зарегистрирована."""
    return MINIGAME_HANDLERS.get(game_type)
