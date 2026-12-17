"""Laser wiring в движке: ключ сессии, сериализация bootstrap, validator."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.minigame_handlers import LaserHandler
from app.mission_engine import (
    MINIGAME_SESSION_PROGRESS_KEYS,
    _minigame_session_progress_key,
    _serialize_laser_session_for_bootstrap,
    _validate_submission,
)


def _mission(mission_type: str = "laser") -> SimpleNamespace:
    return SimpleNamespace(
        mission_type=mission_type,
        validation_config={"validator": "laser_match"},
    )


def _player_mission(session: dict | None) -> SimpleNamespace:
    progress = {} if session is None else {"laser_session": session}
    return SimpleNamespace(progress=progress)


class LaserEngineWiringTests(unittest.TestCase):
    def test_session_progress_key(self) -> None:
        self.assertEqual(MINIGAME_SESSION_PROGRESS_KEYS["laser"], "laser_session")
        self.assertEqual(_minigame_session_progress_key("laser"), "laser_session")

    def test_bootstrap_serialization_hides_solution(self) -> None:
        session = LaserHandler().generate_session({"grid_size": 6})
        payload = _serialize_laser_session_for_bootstrap(
            _mission(), _player_mission(session)
        )
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["gridSize"], 6)
        self.assertEqual(payload["sourceRow"], session["source_row"])
        self.assertEqual(payload["targetRow"], session["target_row"])
        self.assertEqual(payload["initial"], session["initial"])
        self.assertEqual(len(payload["mirrors"]), len(session["mirrors"]))
        # Решение (ориентации) и типы зеркал в публичную сессию не попадают.
        self.assertNotIn("solution", payload)
        for mirror in payload["mirrors"]:
            self.assertEqual(set(mirror.keys()), {"row", "col"})

        self.assertIsNone(
            _serialize_laser_session_for_bootstrap(
                _mission("memory"), _player_mission(session)
            )
        )
        self.assertIsNone(
            _serialize_laser_session_for_bootstrap(
                _mission(), _player_mission(None)
            )
        )
        broken = {**session, "mirrors": "bad"}
        self.assertIsNone(
            _serialize_laser_session_for_bootstrap(
                _mission(), _player_mission(broken)
            )
        )

    def test_validate_submission(self) -> None:
        session = LaserHandler().generate_session({"grid_size": 5})
        mission = _mission()
        player_mission = _player_mission(session)

        solution = [str(value) for value in session["solution"]]
        initial = [str(value) for value in session["initial"]]
        self.assertTrue(
            _validate_submission(
                mission, None, solution, player_mission=player_mission
            )
        )
        self.assertFalse(
            _validate_submission(
                mission, None, initial, player_mission=player_mission
            )
        )
        self.assertFalse(
            _validate_submission(mission, None, solution, player_mission=None)
        )


if __name__ == "__main__":
    unittest.main()
