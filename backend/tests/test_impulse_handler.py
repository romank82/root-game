"""Impulse mini-game handler — генерация последовательности и проверка порядка.

По образцу MemoryHandlerTests: чистые unit-тесты без БД и FastAPI, прямой вызов
ImpulseHandler (у хендлера нет side-effect'ов).
"""

from __future__ import annotations

import unittest

from app.minigame_handlers import (
    MINIGAME_HANDLERS,
    ImpulseHandler,
    get_handler,
)


class ImpulseHandlerTests(unittest.TestCase):
    def test_impulse_generate(self) -> None:
        """sequence заданной длины, индексы в границах узла, без двух подряд."""
        handler = ImpulseHandler()
        session = handler.generate_session(
            {
                "sequence_length": 7,
                "node_count": 6,
                "flash_duration_ms": 400,
                "gap_ms": 150,
                "time_limit_seconds": 45,
            }
        )

        self.assertEqual(len(session["sequence"]), 7)
        self.assertEqual(session["node_count"], 6)
        self.assertEqual(session["flash_duration_ms"], 400)
        self.assertEqual(session["gap_ms"], 150)
        self.assertEqual(session["time_limit_seconds"], 45)
        for index in session["sequence"]:
            self.assertIsInstance(index, int)
            self.assertGreaterEqual(index, 0)
            self.assertLess(index, 6)
        for position in range(1, len(session["sequence"])):
            self.assertNotEqual(
                session["sequence"][position],
                session["sequence"][position - 1],
            )

        # Дефолты при пустых настройках.
        defaults = handler.generate_session({})
        self.assertEqual(len(defaults["sequence"]), 5)
        self.assertEqual(defaults["node_count"], 9)
        self.assertEqual(defaults["flash_duration_ms"], 420)
        self.assertEqual(defaults["gap_ms"], 180)
        self.assertIsNone(defaults["time_limit_seconds"])

        # Клэмпы границ.
        clamped = handler.generate_session(
            {"sequence_length": 99, "node_count": 3, "flash_duration_ms": 5,
             "gap_ms": 99999, "time_limit_seconds": 99999}
        )
        self.assertEqual(len(clamped["sequence"]), 12)
        self.assertEqual(clamped["node_count"], 4)
        self.assertEqual(clamped["flash_duration_ms"], 180)
        self.assertEqual(clamped["gap_ms"], 600)
        self.assertEqual(clamped["time_limit_seconds"], 3600)

        # Поле рисуется только сетками 2x2 / 3x2 / 3x3: 5/7/8 → дефолт 9.
        for invalid_node_count in (5, 7, 8):
            self.assertEqual(
                handler.generate_session({"node_count": invalid_node_count})[
                    "node_count"
                ],
                9,
            )

        # Мусор в настройках → дефолт, а не падение.
        junk = handler.generate_session(
            {"sequence_length": "x", "node_count": None, "time_limit_seconds": "y"}
        )
        self.assertEqual(len(junk["sequence"]), 5)
        self.assertEqual(junk["node_count"], 9)
        self.assertIsNone(junk["time_limit_seconds"])

        self.assertIs(get_handler("impulse"), MINIGAME_HANDLERS["impulse"])

    def test_impulse_validate(self) -> None:
        """Верный порядок → True, неверный/мусор/не тот размер → False."""
        handler = ImpulseHandler()
        session_data = {
            "sequence": [3, 0, 5, 2, 8],
            "node_count": 9,
            "flash_duration_ms": 420,
            "gap_ms": 180,
            "time_limit_seconds": 60,
        }

        self.assertTrue(handler.validate_submission(session_data, [3, 0, 5, 2, 8]))
        # Player API объявляет sequence как list[str] — цифровые строки тоже ок.
        self.assertTrue(
            handler.validate_submission(
                session_data, ["3", "0", "5", "2", "8"]
            )
        )

        # Неверный порядок (перестановка двух шагов).
        self.assertFalse(handler.validate_submission(session_data, [0, 3, 5, 2, 8]))
        # Лишний/недостающий шаг.
        self.assertFalse(handler.validate_submission(session_data, [3, 0, 5, 2]))
        self.assertFalse(handler.validate_submission(session_data, [3, 0, 5, 2, 8, 1]))
        # Индекс вне поля (node_count=9, узел 9 не существует).
        self.assertFalse(handler.validate_submission(session_data, [3, 0, 5, 2, 9]))
        # Отрицательный индекс.
        self.assertFalse(handler.validate_submission(session_data, [3, 0, 5, 2, -1]))
        # Мусор в ответе.
        self.assertFalse(handler.validate_submission(session_data, [3, 0, "X", 2, 8]))
        self.assertFalse(handler.validate_submission(session_data, None))
        self.assertFalse(handler.validate_submission(None, [3, 0, 5, 2, 8]))
        # Пустая/битая сессия.
        self.assertFalse(handler.validate_submission({"sequence": [], "node_count": 9}, [1]))
        self.assertFalse(handler.validate_submission({"sequence": [0], "node_count": 0}, [0]))

    def test_impulse_rejects_bools(self) -> None:
        """bool — подтип int; в ответе и в настройках он недопустим."""
        handler = ImpulseHandler()
        session_data = {"sequence": [1, 2, 3], "node_count": 6}

        self.assertFalse(handler.validate_submission(session_data, [True, 2, 3]))
        session = handler.generate_session({"sequence_length": True, "node_count": False})
        self.assertEqual(len(session["sequence"]), 5)
        self.assertEqual(session["node_count"], 9)


if __name__ == "__main__":
    unittest.main()
