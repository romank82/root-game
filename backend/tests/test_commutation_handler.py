"""Commutation mini-game handler — генерация поля и проверка связности IN→OUT.

Чистые unit-тесты без БД, по образцу test_impulse_handler.py.
"""

from __future__ import annotations

import unittest

from app.minigame_handlers import (
    COMMUTATION_BITS,
    COMMUTATION_DIRECTIONS,
    MINIGAME_HANDLERS,
    CommutationHandler,
    _commutation_is_connected,
    _generate_spanning_tree,
    get_handler,
)


def _bfs_connected(base: list[int], size: int) -> bool:
    """Независимая проверка связности поля без поворотов."""
    total = size * size
    seen = [False] * total
    queue = [0]
    seen[0] = True
    head = 0
    while head < len(queue):
        current = queue[head]
        head += 1
        row, column = divmod(current, size)
        for direction, (delta_row, delta_column) in enumerate(
            COMMUTATION_DIRECTIONS
        ):
            if not (base[current] & COMMUTATION_BITS[direction]):
                continue
            next_row = row + delta_row
            next_column = column + delta_column
            if not (0 <= next_row < size and 0 <= next_column < size):
                continue
            next_index = next_row * size + next_column
            if not seen[next_index]:
                seen[next_index] = True
                queue.append(next_index)
    return seen[total - 1]


class CommutationHandlerTests(unittest.TestCase):
    def test_generate_session_defaults(self) -> None:
        handler = CommutationHandler()
        session = handler.generate_session({})

        self.assertEqual(session["grid_size"], 5)
        self.assertEqual(len(session["base"]), 25)
        self.assertEqual(len(session["start_rotation"]), 25)
        self.assertIsNone(session["time_limit_seconds"])
        self.assertTrue(all(0 <= rotation <= 3 for rotation in session["start_rotation"]))
        self.assertTrue(_bfs_connected(session["base"], 5))
        # Скрамблинг ломает готовую схему: с нулевыми поворотами решимо, а со
        # стартовыми — нет.
        self.assertTrue(
            _commutation_is_connected(session["base"], [0] * 25, 5)
        )
        self.assertFalse(
            _commutation_is_connected(
                session["base"], session["start_rotation"], 5
            )
        )

        self.assertIs(get_handler("commutation"), MINIGAME_HANDLERS["commutation"])

    def test_generate_sizes_and_clamps(self) -> None:
        handler = CommutationHandler()
        for size in (4, 5, 6):
            session = handler.generate_session({"grid_size": size})
            self.assertEqual(session["grid_size"], size)
            self.assertEqual(len(session["base"]), size * size)
            self.assertTrue(_bfs_connected(session["base"], size))
            self.assertFalse(
                _commutation_is_connected(
                    session["base"], session["start_rotation"], size
                )
            )

        # Вне допустимых размеров → 5.
        self.assertEqual(handler.generate_session({"grid_size": 7})["grid_size"], 6)
        self.assertEqual(handler.generate_session({"grid_size": 3})["grid_size"], 4)
        self.assertEqual(handler.generate_session({"grid_size": "x"})["grid_size"], 5)

        # Лимит времени доезжает до сессии и клэмпится.
        self.assertEqual(
            handler.generate_session({"time_limit_seconds": 90})[
                "time_limit_seconds"
            ],
            90,
        )
        self.assertEqual(
            handler.generate_session({"time_limit_seconds": 99999})[
                "time_limit_seconds"
            ],
            3600,
        )
        self.assertIsNone(
            handler.generate_session({"time_limit_seconds": "y"})[
                "time_limit_seconds"
            ]
        )

    def test_generate_spanning_tree_is_symmetric(self) -> None:
        for size in (4, 5, 6):
            base = _generate_spanning_tree(size)
            total = size * size
            self.assertEqual(len(base), total)
            # Все клетки достижимы от 0.
            self.assertTrue(_bfs_connected(base, size))
            # Каждому ребру соответствует обратное.
            for index, mask in enumerate(base):
                row, column = divmod(index, size)
                for direction, (delta_row, delta_column) in enumerate(
                    COMMUTATION_DIRECTIONS
                ):
                    if not (mask & COMMUTATION_BITS[direction]):
                        continue
                    next_row = row + delta_row
                    next_column = column + delta_column
                    self.assertTrue(0 <= next_row < size)
                    self.assertTrue(0 <= next_column < size)
                    next_index = next_row * size + next_column
                    self.assertTrue(
                        base[next_index]
                        & COMMUTATION_BITS[(direction + 2) % 4]
                    )

    def test_validate_submission(self) -> None:
        handler = CommutationHandler()
        session = handler.generate_session({"grid_size": 4})
        solved = [0] * 16

        self.assertTrue(handler.validate_submission(session, solved))
        self.assertTrue(
            handler.validate_submission(session, [str(value) for value in solved])
        )
        # Стартовые (перемешанные) повороты не должны проходить.
        self.assertFalse(
            handler.validate_submission(session, session["start_rotation"])
        )
        # Неверная длина / поворот вне 0..3 / мусор / bool / нет сессии.
        self.assertFalse(handler.validate_submission(session, solved[:-1]))
        self.assertFalse(handler.validate_submission(session, [4] + solved[1:]))
        self.assertFalse(handler.validate_submission(session, ["X"] + solved[1:]))
        self.assertFalse(handler.validate_submission(session, [True] + solved[1:]))
        self.assertFalse(handler.validate_submission(session, None))
        self.assertFalse(handler.validate_submission(None, solved))
        # Битые сессии.
        self.assertFalse(
            handler.validate_submission({"grid_size": 5, "base": [0] * 25}, solved)
        )
        self.assertFalse(
            handler.validate_submission(
                {"grid_size": 4, "base": [0] * 16, "start_rotation": []}, solved
            )
        )
        # base с маской вне 0..15.
        broken = {"grid_size": 4, "base": [0] * 15 + [99], "start_rotation": []}
        self.assertFalse(handler.validate_submission(broken, solved))


if __name__ == "__main__":
    unittest.main()
