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


# Commutation: направления и биты рёбер (N/E/S/W).
COMMUTATION_DIRECTIONS = ((-1, 0), (0, 1), (1, 0), (0, -1))
COMMUTATION_BITS = (1, 2, 4, 8)


def _rotate_mask(mask: int, turns: int) -> int:
    """Повернуть набор рёбер на 90° по часовой стрелке ``turns`` раз."""
    rotated = 0
    for direction in range(4):
        if mask & COMMUTATION_BITS[direction]:
            rotated |= COMMUTATION_BITS[(direction + turns) % 4]
    return rotated


def _normalize_rotations(sequence: list | None, required_length: int) -> list[int] | None:
    """Привести sequence commutation к list[int] поворотов 0..3.

    MissionSubmitPayload объявляет sequence как list[str], поэтому цифровые
    строки принимаем. Длина обязана совпадать с числом клеток поля.
    """
    if not isinstance(sequence, list) or len(sequence) != required_length:
        return None
    rotations: list[int] = []
    for raw in sequence:
        if isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            value = raw
        elif isinstance(raw, str) and raw.strip().isdigit():
            value = int(raw.strip())
        else:
            return None
        if value < 0 or value > 3:
            return None
        rotations.append(value)
    return rotations


def _generate_spanning_tree(size: int) -> list[int]:
    """Сгенерировать случайное остовное дерево сетки size×size.

    Возврат: base[c] — битовая маска рёбер клетки. Дерево гарантирует, что
    при нулевых поворотах путь из клетки 0 в последнюю клетку существует.
    """
    total = size * size
    base = [0] * total
    visited = {0}
    stack = [0]
    while stack:
        current = stack[-1]
        row, column = divmod(current, size)
        candidates: list[tuple[int, int]] = []
        for direction, (delta_row, delta_column) in enumerate(
            COMMUTATION_DIRECTIONS
        ):
            next_row = row + delta_row
            next_column = column + delta_column
            if not (0 <= next_row < size and 0 <= next_column < size):
                continue
            next_index = next_row * size + next_column
            if next_index not in visited:
                candidates.append((next_index, direction))
        if not candidates:
            stack.pop()
            continue
        next_index, direction = random.choice(candidates)
        base[current] |= COMMUTATION_BITS[direction]
        base[next_index] |= COMMUTATION_BITS[(direction + 2) % 4]
        visited.add(next_index)
        stack.append(next_index)
    return base


def _commutation_is_connected(
    base: list[int],
    rotations: list[int],
    size: int,
) -> bool:
    """Проверить, что после поворотов есть путь из 0 в последнюю клетку."""
    total = size * size
    if len(base) != total or len(rotations) != total:
        return False
    edges = [
        _rotate_mask(mask, rotation % 4)
        for mask, rotation in zip(base, rotations)
    ]
    seen = [False] * total
    seen[0] = True
    queue = [0]
    head = 0
    while head < len(queue):
        current = queue[head]
        head += 1
        row, column = divmod(current, size)
        for direction, (delta_row, delta_column) in enumerate(
            COMMUTATION_DIRECTIONS
        ):
            if not (edges[current] & COMMUTATION_BITS[direction]):
                continue
            next_row = row + delta_row
            next_column = column + delta_column
            if not (0 <= next_row < size and 0 <= next_column < size):
                continue
            next_index = next_row * size + next_column
            opposite = (direction + 2) % 4
            if not (edges[next_index] & COMMUTATION_BITS[opposite]):
                continue
            if not seen[next_index]:
                seen[next_index] = True
                queue.append(next_index)
    return seen[total - 1]


def _scramble_commutation(
    base: list[int],
    size: int,
) -> list[int]:
    """Случайно повернуть плитки, гарантированно ломая готовую схему."""
    total = size * size
    rotations: list[int] = []
    for _ in range(60):
        rotations = [random.randrange(4) for _ in range(total)]
        if not _commutation_is_connected(base, rotations, size):
            return rotations
    # Крайне маловероятный случай: принудительно уводим лист от родителя.
    for index, mask in enumerate(base):
        if bin(mask).count("1") == 1:
            rotations[index] = (rotations[index] + 1) % 4
            break
    return rotations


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


class CommutationHandler:
    """Commutation (коммутация): поворот плиток-проводов до связи IN→OUT.

    Сервер генерирует остовное дерево (гарантированно связную схему), хранит
    базовые связи и стартовые повороты. Клиент присылает только повороты;
    проверка связности выполняется на сервере по сессии.
    """

    def generate_session(self, settings: dict) -> dict:
        """Сгенерировать поле и перемешанные повороты.

        settings (snake_case, как у memory/impulse):
          grid_size: int 4..6,
          time_limit_seconds: int 1..3600 | None.

        Возврат: {"grid_size": int, "base": list[int],
                  "start_rotation": list[int],
                  "time_limit_seconds": int | None}.
        """
        grid_size = _clamp_int(settings.get("grid_size"), 5, 4, 6)
        if grid_size not in (4, 5, 6):
            grid_size = 5
        base = _generate_spanning_tree(grid_size)
        start_rotation = _scramble_commutation(base, grid_size)

        time_limit = settings.get("time_limit_seconds")
        if time_limit is not None:
            try:
                time_limit = int(time_limit)
            except (TypeError, ValueError):
                time_limit = None
            if time_limit is not None:
                time_limit = max(1, min(time_limit, 3600))

        return {
            "grid_size": grid_size,
            "base": base,
            "start_rotation": start_rotation,
            "time_limit_seconds": time_limit,
        }

    def validate_submission(self, session_data: dict | None, sequence: list | None) -> bool:
        """Проверить, что присланные повороты соединяют вход и выход.

        session_data: player_mission.progress["commutation_session"] или None.
        sequence: повороты всех клеток (0..3), строки или int.
        Возврат: bool. Без side-effect'ов.
        """
        if not isinstance(session_data, dict):
            return False
        grid_size = session_data.get("grid_size")
        base = session_data.get("base")
        if not isinstance(grid_size, int) or grid_size not in (4, 5, 6):
            return False
        if not isinstance(base, list) or len(base) != grid_size * grid_size:
            return False
        if not all(isinstance(mask, int) and 0 <= mask <= 15 for mask in base):
            return False
        rotations = _normalize_rotations(sequence, grid_size * grid_size)
        if rotations is None:
            return False
        return _commutation_is_connected(base, rotations, grid_size)


# Laser: направления и отражения зеркал.
LASER_DIRECTIONS: dict[str, tuple[int, int]] = {
    "E": (0, 1),
    "S": (1, 0),
    "W": (0, -1),
    "N": (-1, 0),
}
# 0 = '/', 1 = '\\'
LASER_REFLECTIONS: dict[int, dict[str, str]] = {
    0: {"E": "N", "N": "E", "W": "S", "S": "W"},
    1: {"E": "S", "S": "E", "W": "N", "N": "W"},
}


def _laser_mirror_type(incoming: str, outgoing: str) -> int:
    """Тип зеркала, поворачивающего луч из incoming в outgoing."""
    return 0 if LASER_REFLECTIONS[0][incoming] == outgoing else 1


def _normalize_laser_orientations(
    sequence: list | None, required_length: int
) -> list[int] | None:
    """Привести sequence laser к list[int] ориентаций 0/1."""
    if not isinstance(sequence, list) or len(sequence) != required_length:
        return None
    orientations: list[int] = []
    for raw in sequence:
        if isinstance(raw, bool):
            return None
        if isinstance(raw, int):
            value = raw
        elif isinstance(raw, str) and raw.strip().isdigit():
            value = int(raw.strip())
        else:
            return None
        if value not in (0, 1):
            return None
        orientations.append(value)
    return orientations


def _laser_simulate(
    grid_size: int,
    source_row: int,
    target_row: int,
    mirrors: list[dict],
    orientations: list[int],
) -> bool:
    """Трассировать луч и проверить, попал ли он в приёмник."""
    total = grid_size * grid_size
    if len(mirrors) != len(orientations):
        return False
    mirror_index: dict[tuple[int, int], int] = {}
    for index, mirror in enumerate(mirrors):
        row = mirror.get("row")
        col = mirror.get("col")
        if not isinstance(row, int) or not isinstance(col, int):
            return False
        if not (0 <= row < grid_size and 0 <= col < grid_size):
            return False
        mirror_index[(row, col)] = index

    row = source_row
    col = 0
    direction = "E"
    seen: set[tuple[int, int, str]] = set()
    for _ in range(total * 8 + 32):
        if row == target_row and col == grid_size - 1:
            return True
        state = (row, col, direction)
        if state in seen:
            return False
        seen.add(state)
        mirror = mirror_index.get((row, col))
        if mirror is not None:
            direction = LASER_REFLECTIONS[orientations[mirror]][direction]
        delta_row, delta_col = LASER_DIRECTIONS[direction]
        row += delta_row
        col += delta_col
        if not (0 <= row < grid_size and 0 <= col < grid_size):
            return False
    return False


def _generate_laser_puzzle(grid_size: int) -> dict | None:
    """Сгенерировать решаемую схему с зеркалами-обманками.

    Трасса монотонна по колонкам, поэтому не пересекает сама себя. В клетках
    поворотов ставятся зеркала нужной ориентации, остальные клетки получают
    случайные зеркала-обманки (вне трассы).
    """
    if grid_size < 5:
        return None
    for _attempt in range(120):
        source_row = random.randrange(grid_size)
        target_row = random.randrange(grid_size)
        if target_row == source_row:
            continue

        max_columns = min(3, grid_size - 2)
        column_count = random.randint(1, max_columns)
        columns = sorted(
            random.sample(range(1, grid_size - 1), column_count)
        )

        rows: list[int] = []
        previous_row = source_row
        for _ in range(column_count):
            row = random.randrange(grid_size)
            if row == previous_row:
                break
            rows.append(row)
            previous_row = row
        if len(rows) != column_count:
            continue
        if rows[-1] == source_row:
            continue

        path_cells: set[tuple[int, int]] = set()
        mirrors: list[dict] = []
        mirror_positions: set[tuple[int, int]] = set()

        def add_mirror(row: int, col: int, mirror_type: int) -> None:
            if (row, col) in mirror_positions:
                return
            mirror_positions.add((row, col))
            mirrors.append({"row": row, "col": col, "type": mirror_type})

        current_row = source_row
        current_col = 0
        for index, column in enumerate(columns):
            for path_col in range(current_col + 1, column + 1):
                path_cells.add((current_row, path_col))
            outgoing = "S" if rows[index] > current_row else "N"
            add_mirror(
                current_row,
                column,
                _laser_mirror_type("E", outgoing),
            )

            step = 1 if rows[index] > current_row else -1
            row = current_row + step
            while row != rows[index]:
                path_cells.add((row, column))
                row += step
            path_cells.add((rows[index], column))
            incoming = "S" if step == 1 else "N"
            add_mirror(
                rows[index],
                column,
                _laser_mirror_type(incoming, "E"),
            )
            current_row = rows[index]
            current_col = column

        for path_col in range(current_col + 1, grid_size):
            path_cells.add((current_row, path_col))

        # Обманки — только вне трассы и не в источнике.
        for row in range(grid_size):
            for col in range(grid_size):
                if (row, col) in path_cells:
                    continue
                if row == source_row and col == 0:
                    continue
                if random.random() < 0.30:
                    add_mirror(row, col, random.randrange(2))

        solution = [mirror["type"] for mirror in mirrors]
        initial: list[int] | None = None
        for _ in range(120):
            candidate = [random.randrange(2) for _ in mirrors]
            if not _laser_simulate(
                grid_size,
                source_row,
                current_row,
                mirrors,
                candidate,
            ):
                initial = candidate
                break
        if initial is None:
            continue

        # Контроль: с решением луч обязан попасть в приёмник.
        if not _laser_simulate(
            grid_size,
            source_row,
            current_row,
            mirrors,
            solution,
        ):
            continue

        return {
            "grid_size": grid_size,
            "source_row": source_row,
            "target_row": current_row,
            "mirrors": mirrors,
            "initial": initial,
            "solution": solution,
        }
    return None


def _simple_laser_puzzle(grid_size: int) -> dict:
    """Гарантированный fallback: два поворота и один прямой участок."""
    source_row = 0
    target_row = grid_size - 1
    middle = grid_size // 2
    mirrors = [
        {"row": source_row, "col": middle, "type": 0},
        {"row": target_row, "col": middle, "type": 1},
    ]
    # Проверяем ориентации: E→S (тип 1), S→E (тип 1).
    mirrors[0]["type"] = _laser_mirror_type("E", "S")
    mirrors[1]["type"] = _laser_mirror_type("S", "E")
    solution = [mirror["type"] for mirror in mirrors]
    initial = [1 - value for value in solution]
    return {
        "grid_size": grid_size,
        "source_row": source_row,
        "target_row": target_row,
        "mirrors": mirrors,
        "initial": initial,
        "solution": solution,
    }


class LaserHandler:
    """Laser (лазер): поворот зеркал, чтобы луч попал в приёмник.

    Сервер строит решаемую схему (монотонная трасса + зеркала-обманки),
    перемешивает ориентации так, чтобы старт не был решён, и хранит сессию.
    Клиент присылает только ориентации зеркал; проверка траектории — на сервере.
    """

    def generate_session(self, settings: dict) -> dict:
        """Сгенерировать поле и стартовые ориентации зеркал.

        settings: {grid_size: int 5..7,
                   time_limit_seconds: int 1..3600 | None}.
        Возврат: {"grid_size", "source_row", "target_row", "mirrors",
                  "initial", "solution", "time_limit_seconds"}.
        """
        grid_size = _clamp_int(settings.get("grid_size"), 6, 5, 7)
        if grid_size not in (5, 6, 7):
            grid_size = 6
        puzzle = _generate_laser_puzzle(grid_size)
        if puzzle is None:
            puzzle = _simple_laser_puzzle(grid_size)

        time_limit = settings.get("time_limit_seconds")
        if time_limit is not None:
            try:
                time_limit = int(time_limit)
            except (TypeError, ValueError):
                time_limit = None
            if time_limit is not None:
                time_limit = max(1, min(time_limit, 3600))

        return {
            **puzzle,
            "time_limit_seconds": time_limit,
        }

    def validate_submission(self, session_data: dict | None, sequence: list | None) -> bool:
        """Проверить, что присланные ориентации доводят луч до приёмника."""
        if not isinstance(session_data, dict):
            return False
        grid_size = session_data.get("grid_size")
        source_row = session_data.get("source_row")
        target_row = session_data.get("target_row")
        mirrors = session_data.get("mirrors")
        if not isinstance(grid_size, int) or grid_size not in (5, 6, 7):
            return False
        if not isinstance(source_row, int) or not (0 <= source_row < grid_size):
            return False
        if not isinstance(target_row, int) or not (0 <= target_row < grid_size):
            return False
        if not isinstance(mirrors, list) or not mirrors:
            return False
        if not all(isinstance(mirror, dict) for mirror in mirrors):
            return False
        orientations = _normalize_laser_orientations(sequence, len(mirrors))
        if orientations is None:
            return False
        return _laser_simulate(
            grid_size,
            source_row,
            target_row,
            mirrors,
            orientations,
        )


# Реестр: game_type -> handler. Новая мини-игра = новый класс + одна строка здесь.
MINIGAME_HANDLERS: dict[str, MinigameHandler] = {
    "cipher": CipherHandler(),
    "memory": MemoryHandler(),
    "impulse": ImpulseHandler(),
    "commutation": CommutationHandler(),
    "laser": LaserHandler(),
}


def get_handler(game_type: str) -> MinigameHandler | None:
    """Вернуть handler по game_type или None, если игра не зарегистрирована."""
    return MINIGAME_HANDLERS.get(game_type)
