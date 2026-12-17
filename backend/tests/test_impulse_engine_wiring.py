"""Impulse wiring в движке: ключ сессии, сериализация bootstrap, validator."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.mission_engine import (
    MINIGAME_SESSION_PROGRESS_KEYS,
    _minigame_session_progress_key,
    _serialize_impulse_session_for_bootstrap,
    _validate_submission,
)


def _mission(mission_type: str = "impulse") -> SimpleNamespace:
    return SimpleNamespace(
        mission_type=mission_type,
        validation_config={"validator": "impulse_match"},
    )


def _player_mission(session: dict | None) -> SimpleNamespace:
    progress = {} if session is None else {"impulse_session": session}
    return SimpleNamespace(progress=progress)


class ImpulseEngineWiringTests(unittest.TestCase):
    def test_session_progress_key(self) -> None:
        self.assertEqual(MINIGAME_SESSION_PROGRESS_KEYS["impulse"], "impulse_session")
        self.assertEqual(_minigame_session_progress_key("impulse"), "impulse_session")
        self.assertIsNone(_minigame_session_progress_key("team"))

    def test_bootstrap_serialization(self) -> None:
        session = {
            "sequence": [2, 5, 0, 7],
            "node_count": 9,
            "flash_duration_ms": 420,
            "gap_ms": 180,
            "time_limit_seconds": 30,
        }
        payload = _serialize_impulse_session_for_bootstrap(
            _mission(), _player_mission(session)
        )
        self.assertEqual(
            payload,
            {
                "sequence": [2, 5, 0, 7],
                "nodeCount": 9,
                "flashDurationMs": 420,
                "gapMs": 180,
                "timeLimitSeconds": 30,
            },
        )

        # Другая миссия / нет сессии / битая сессия → None.
        self.assertIsNone(
            _serialize_impulse_session_for_bootstrap(
                _mission("memory"), _player_mission(session)
            )
        )
        self.assertIsNone(
            _serialize_impulse_session_for_bootstrap(_mission(), _player_mission(None))
        )
        self.assertIsNone(
            _serialize_impulse_session_for_bootstrap(
                _mission(), _player_mission({"sequence": [], "node_count": 9})
            )
        )

    def test_validate_submission(self) -> None:
        session = {"sequence": [1, 4, 2], "node_count": 6, "time_limit_seconds": None}
        player_mission = _player_mission(session)
        mission = _mission()

        self.assertTrue(
            _validate_submission(
                mission, None, ["1", "4", "2"], player_mission=player_mission
            )
        )
        self.assertFalse(
            _validate_submission(
                mission, None, ["1", "2", "4"], player_mission=player_mission
            )
        )
        # Без сессии (accept не вызывался) ответ невалиден.
        self.assertFalse(
            _validate_submission(mission, None, ["1", "4", "2"], player_mission=None)
        )


if __name__ == "__main__":
    unittest.main()
