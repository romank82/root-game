"""Random mission: выбор игры, валидатор, bootstrap и таймер попытки (unit)."""

from __future__ import annotations

import unittest
from types import SimpleNamespace

from fastapi import HTTPException

from app.admin_missions import _validate_random_minigame_pool
from app.content_contract import validate_mission_content
from app.minigame_handlers import CipherHandler, ImpulseHandler
from app.mission_engine import (
    _attempt_time_limit_seconds,
    _effective_minigame_type,
    _selected_random_game,
    _serialize_cipher_session_for_bootstrap,
    _serialize_impulse_session_for_bootstrap,
    _validate_submission,
)


def _mission(mission_type: str = "random", validation_validator: str = "random_match"):
    return SimpleNamespace(
        mission_type=mission_type,
        validation_config={"validator": validation_validator},
    )


def _player_mission(progress: dict | None):
    return SimpleNamespace(progress=progress or {})


class RandomSelectionUnitTests(unittest.TestCase):
    def test_selected_random_game(self) -> None:
        progress = {
            "random_minigame": {
                "game_type": "cipher",
                "profile_id": "profile-1",
            }
        }
        self.assertEqual(_selected_random_game(progress), ("cipher", "profile-1"))
        self.assertIsNone(_selected_random_game({}))
        self.assertIsNone(
            _selected_random_game(
                {"random_minigame": {"game_type": "team", "profile_id": "x"}}
            )
        )

    def test_effective_type(self) -> None:
        progress = {
            "random_minigame": {
                "game_type": "impulse",
                "profile_id": "profile-2",
            }
        }
        self.assertEqual(_effective_minigame_type(_mission(), progress), "impulse")
        self.assertEqual(
            _effective_minigame_type(_mission("cipher"), {}), "cipher"
        )
        self.assertIsNone(_effective_minigame_type(_mission("random"), {}))
        self.assertIsNone(_effective_minigame_type(_mission("team"), {}))

    def test_attempt_time_limit_uses_selected_game(self) -> None:
        cipher_progress = {
            "random_minigame": {
                "game_type": "cipher",
                "profile_id": "p1",
            },
            "cipher_session": {"timeLimitSeconds": 120},
        }
        impulse_progress = {
            "random_minigame": {
                "game_type": "impulse",
                "profile_id": "p2",
            },
            "impulse_session": {"time_limit_seconds": 90},
        }
        self.assertEqual(
            _attempt_time_limit_seconds(_mission(), cipher_progress), 120
        )
        self.assertEqual(
            _attempt_time_limit_seconds(_mission(), impulse_progress), 90
        )
        self.assertIsNone(_attempt_time_limit_seconds(_mission(), {}))


class RandomValidatorUnitTests(unittest.TestCase):
    def test_validate_submission_dispatches_cipher(self) -> None:
        session = CipherHandler().generate_session(
            {"drumCount": 4, "falseChoicesPerDrum": 2, "timeLimitSeconds": 60}
        )
        progress = {
            "random_minigame": {
                "game_type": "cipher",
                "profile_id": "p1",
            },
            "cipher_session": session,
        }
        self.assertTrue(
            _validate_submission(
                _mission(),
                None,
                session["correct_code"],
                player_mission=_player_mission(progress),
            )
        )
        wrong = list(session["correct_code"])
        wrong[0] = "!"
        self.assertFalse(
            _validate_submission(
                _mission(),
                None,
                wrong,
                player_mission=_player_mission(progress),
            )
        )

    def test_validate_submission_dispatches_impulse(self) -> None:
        session = ImpulseHandler().generate_session(
            {"sequence_length": 4, "node_count": 6, "time_limit_seconds": 45}
        )
        progress = {
            "random_minigame": {
                "game_type": "impulse",
                "profile_id": "p2",
            },
            "impulse_session": session,
        }
        sequence = [str(index) for index in session["sequence"]]
        self.assertTrue(
            _validate_submission(
                _mission(),
                None,
                sequence,
                player_mission=_player_mission(progress),
            )
        )
        self.assertFalse(
            _validate_submission(
                _mission(),
                None,
                sequence[:-1],
                player_mission=_player_mission(progress),
            )
        )

    def test_validate_submission_without_selection_is_false(self) -> None:
        self.assertFalse(
            _validate_submission(
                _mission(),
                None,
                [],
                player_mission=_player_mission({}),
            )
        )
        self.assertFalse(
            _validate_submission(_mission(), None, [], player_mission=None)
        )


class RandomBootstrapUnitTests(unittest.TestCase):
    def test_bootstrap_serializes_selected_session(self) -> None:
        cipher_session = CipherHandler().generate_session(
            {"drumCount": 4, "falseChoicesPerDrum": 2, "timeLimitSeconds": 60}
        )
        progress = {
            "random_minigame": {
                "game_type": "cipher",
                "profile_id": "p1",
            },
            "cipher_session": cipher_session,
        }
        mission = _mission()
        player_mission = _player_mission(progress)
        payload = _serialize_cipher_session_for_bootstrap(mission, player_mission)
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["correctCode"], cipher_session["correct_code"])
        self.assertIsNone(
            _serialize_impulse_session_for_bootstrap(mission, player_mission)
        )

    def test_bootstrap_serializes_selected_impulse(self) -> None:
        impulse_session = ImpulseHandler().generate_session(
            {"sequence_length": 3, "node_count": 4}
        )
        progress = {
            "random_minigame": {
                "game_type": "impulse",
                "profile_id": "p2",
            },
            "impulse_session": impulse_session,
        }
        mission = _mission()
        player_mission = _player_mission(progress)
        payload = _serialize_impulse_session_for_bootstrap(
            mission, player_mission
        )
        self.assertIsNotNone(payload)
        assert payload is not None
        self.assertEqual(payload["sequence"], impulse_session["sequence"])
        self.assertIsNone(
            _serialize_cipher_session_for_bootstrap(mission, player_mission)
        )


class _FakeSession:
    def __init__(self, profiles):
        self.profiles = profiles

    def get(self, model, profile_id):
        return self.profiles.get(profile_id)


class RandomPoolValidationTests(unittest.TestCase):
    def _profile(self, game_type: str, status: str = "published"):
        return SimpleNamespace(game_type=game_type, status=status)

    def test_accepts_two_published_profiles(self) -> None:
        session = _FakeSession(
            {
                "p1": self._profile("cipher"),
                "p2": self._profile("impulse"),
            }
        )
        _validate_random_minigame_pool(
            session,
            "random",
            single_profile_id=None,
            profile_ids=["p1", "p2"],
        )

    def test_rejects_missing_pool_and_single_profile(self) -> None:
        session = _FakeSession({})
        for single, ids in (("p1", ["p1"]), (None, ["p1"]), (None, [])):
            with self.subTest(single=single, ids=ids):
                with self.assertRaises(HTTPException):
                    _validate_random_minigame_pool(
                        session,
                        "random",
                        single_profile_id=single,
                        profile_ids=ids,
                    )

    def test_rejects_duplicates_unpublished_and_legacy_types(self) -> None:
        for profiles, ids in (
            (
                {"p1": self._profile("cipher"), "p2": self._profile("cipher")},
                ["p1", "p2"],
            ),
            (
                {
                    "p1": self._profile("cipher", "draft"),
                    "p2": self._profile("impulse"),
                },
                ["p1", "p2"],
            ),
            (
                {
                    "p1": self._profile("text_answer"),
                    "p2": self._profile("impulse"),
                },
                ["p1", "p2"],
            ),
            (
                {"p1": self._profile("cipher")},
                ["p1", "p1"],
            ),
        ):
            with self.subTest(ids=ids):
                with self.assertRaises(HTTPException):
                    _validate_random_minigame_pool(
                        _FakeSession(profiles),
                        "random",
                        single_profile_id=None,
                        profile_ids=ids,
                    )

    def test_rejects_pool_on_concrete_mission(self) -> None:
        with self.assertRaises(HTTPException):
            _validate_random_minigame_pool(
                _FakeSession({}),
                "cipher",
                single_profile_id="p1",
                profile_ids=["p1", "p2"],
            )


class RandomContentContractTests(unittest.TestCase):
    def test_accepts_text_only_content(self) -> None:
        validate_mission_content(
            "random",
            {
                "schemaVersion": 1,
                "ui": {
                    "label": "СЛУЧАЙНАЯ",
                    "instruction": "Повтори мини-игру.",
                    "successTitle": "Готово",
                    "successText": "Принято.",
                    "wrongAnswerText": "Ошибка.",
                    "rewardPreview": {"text": "До 10 ROOT"},
                },
            },
        )

    def test_rejects_gameplay_fields(self) -> None:
        for field in ("profileIds", "random_minigame_profile_ids", "profiles"):
            with self.subTest(field=field):
                with self.assertRaises(Exception):
                    validate_mission_content(
                        "random",
                        {
                            "schemaVersion": 1,
                            "ui": {"label": "СЛУЧАЙНАЯ", field: []},
                        },
                    )


if __name__ == "__main__":
    unittest.main()
