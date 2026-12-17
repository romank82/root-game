"""Laser mini-game handler — генерация схемы и проверка траектории луча.

Чистые unit-тесты без БД.
"""

from __future__ import annotations

import unittest

from app.minigame_handlers import (
    MINIGAME_HANDLERS,
    LaserHandler,
    _laser_simulate,
    _simple_laser_puzzle,
    get_handler,
)


class LaserHandlerTests(unittest.TestCase):
    def test_generate_session(self) -> None:
        handler = LaserHandler()
        for size in (5, 6, 7):
            for _ in range(15):
                session = handler.generate_session({"grid_size": size})
                self.assertEqual(session["grid_size"], size)
                source_row = session["source_row"]
                target_row = session["target_row"]
                self.assertIn(source_row, range(size))
                self.assertIn(target_row, range(size))
                self.assertNotEqual(source_row, target_row)
                mirrors = session["mirrors"]
                initial = session["initial"]
                solution = session["solution"]
                self.assertTrue(mirrors)
                self.assertEqual(len(initial), len(mirrors))
                self.assertEqual(len(solution), len(mirrors))
                self.assertTrue(all(value in (0, 1) for value in initial))
                self.assertTrue(all(value in (0, 1) for value in solution))
                positions = set()
                for mirror in mirrors:
                    self.assertIn(mirror["row"], range(size))
                    self.assertIn(mirror["col"], range(size))
                    self.assertIn(mirror["type"], (0, 1))
                    positions.add((mirror["row"], mirror["col"]))
                    self.assertFalse(
                        mirror["row"] == source_row and mirror["col"] == 0
                    )
                self.assertEqual(len(positions), len(mirrors))
                # С решением луч попадает в приёмник, со стартом — нет.
                self.assertTrue(
                    handler.validate_submission(session, solution)
                )
                self.assertFalse(
                    handler.validate_submission(session, initial)
                )

    def test_generate_defaults_and_clamps(self) -> None:
        handler = LaserHandler()
        session = handler.generate_session({})
        self.assertEqual(session["grid_size"], 6)
        self.assertIsNone(session["time_limit_seconds"])
        self.assertEqual(
            handler.generate_session({"grid_size": 4})["grid_size"], 5
        )
        self.assertEqual(
            handler.generate_session({"grid_size": 8})["grid_size"], 7
        )
        self.assertEqual(
            handler.generate_session({"grid_size": "x"})["grid_size"], 6
        )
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
        self.assertIs(get_handler("laser"), MINIGAME_HANDLERS["laser"])

    def test_validate_submission_rejects_bad_payloads(self) -> None:
        handler = LaserHandler()
        session = handler.generate_session({"grid_size": 6})
        solution = [str(value) for value in session["solution"]]
        self.assertTrue(handler.validate_submission(session, solution))
        self.assertFalse(handler.validate_submission(session, solution[:-1]))
        self.assertFalse(handler.validate_submission(session, ["2"] + solution[1:]))
        self.assertFalse(handler.validate_submission(session, ["X"] + solution[1:]))
        self.assertFalse(handler.validate_submission(session, [True] + solution[1:]))
        self.assertFalse(handler.validate_submission(session, None))
        self.assertFalse(handler.validate_submission(None, solution))
        # Битые сессии.
        self.assertFalse(
            handler.validate_submission(
                {"grid_size": 4, "source_row": 0, "target_row": 1,
                 "mirrors": [{"row": 0, "col": 1}]},
                ["0"],
            )
        )
        self.assertFalse(
            handler.validate_submission(
                {"grid_size": 6, "source_row": 0, "target_row": 1, "mirrors": []},
                [],
            )
        )

    def test_simulate_requires_target_hit(self) -> None:
        """Луч, ушедший мимо приёмника/за пределы поля, не засчитывается."""
        size = 5
        mirrors = [{"row": 0, "col": 2, "type": 0}]
        # type 0: E→N, луч уходит за верхнюю границу.
        self.assertFalse(_laser_simulate(size, 0, 4, mirrors, [0]))
        # type 1: E→S, луч идёт вниз по col=2 и упирается в (4,2), но до
        # приёмника (4,4) не доходит.
        self.assertFalse(_laser_simulate(size, 0, 4, mirrors, [1]))

    def test_simple_fallback_is_solvable(self) -> None:
        for size in (5, 6, 7):
            puzzle = _simple_laser_puzzle(size)
            self.assertTrue(puzzle["mirrors"])
            self.assertEqual(len(puzzle["initial"]), len(puzzle["mirrors"]))
            self.assertTrue(
                _laser_simulate(
                    size,
                    puzzle["source_row"],
                    puzzle["target_row"],
                    puzzle["mirrors"],
                    puzzle["solution"],
                )
            )
            self.assertFalse(
                _laser_simulate(
                    size,
                    puzzle["source_row"],
                    puzzle["target_row"],
                    puzzle["mirrors"],
                    puzzle["initial"],
                )
            )


if __name__ == "__main__":
    unittest.main()
