"""Commutation wiring в движке: ключ сессии, сериализация bootstrap, validator."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from app.minigame_handlers import (
    CommutationHandler,
    _commutation_is_connected,
    _generate_spanning_tree,
)
from app.mission_engine import (
    MINIGAME_SESSION_PROGRESS_KEYS,
    _minigame_session_progress_key,
    _serialize_commutation_session_for_bootstrap,
    _validate_submission,
)


def _mission(mission_type: str = "commutation") -> SimpleNamespace:
    return SimpleNamespace(
        mission_type=mission_type,
        validation_config={"validator": "commutation_match"},
    )


def _player_mission(session: dict | None) -> SimpleNamespace:
    progress = {} if session is None else {"commutation_session": session}
    return SimpleNamespace(progress=progress)


class CommutationEngineWiringTests(unittest.TestCase):
    def test_session_progress_key(self) -> None:
        self.assertEqual(
            MINIGAME_SESSION_PROGRESS_KEYS["commutation"], "commutation_session"
        )
        self.assertEqual(
            _minigame_session_progress_key("commutation"), "commutation_session"
        )

    def test_bootstrap_serialization(self) -> None:
        base = _generate_spanning_tree(4)
        session = {
            "grid_size": 4,
            "base": base,
            "start_rotation": [1] * 16,
            "time_limit_seconds": 45,
        }
        payload = _serialize_commutation_session_for_bootstrap(
            _mission(), _player_mission(session)
        )
        self.assertEqual(
            payload,
            {
                "gridSize": 4,
                "base": base,
                "startRotation": [1] * 16,
                "timeLimitSeconds": 45,
            },
        )

        self.assertIsNone(
            _serialize_commutation_session_for_bootstrap(
                _mission("memory"), _player_mission(session)
            )
        )
        self.assertIsNone(
            _serialize_commutation_session_for_bootstrap(
                _mission(), _player_mission(None)
            )
        )
        broken = {**session, "base": [0] * 9}
        self.assertIsNone(
            _serialize_commutation_session_for_bootstrap(
                _mission(), _player_mission(broken)
            )
        )

    def test_validate_submission(self) -> None:
        session = CommutationHandler().generate_session({"grid_size": 4})
        mission = _mission()
        player_mission = _player_mission(session)

        # Нулевые повороты возвращают исходное дерево → связно.
        self.assertTrue(
            _validate_submission(
                mission, None, ["0"] * 16, player_mission=player_mission
            )
        )
        # Стартовые повороты от хендлера гарантированно несвязны.
        self.assertFalse(
            _validate_submission(
                mission,
                None,
                [str(value) for value in session["start_rotation"]],
                player_mission=player_mission,
            )
        )
        # Без сессии (accept не вызывался) ответ невалиден.
        self.assertFalse(
            _validate_submission(mission, None, ["0"] * 16, player_mission=None)
        )

    def test_commutation_is_connected_unit(self) -> None:
        session = CommutationHandler().generate_session({"grid_size": 4})
        base = session["base"]
        self.assertTrue(_commutation_is_connected(base, [0] * 16, 4))
        self.assertFalse(
            _commutation_is_connected(base, session["start_rotation"], 4)
        )


if __name__ == "__main__":
    unittest.main()
