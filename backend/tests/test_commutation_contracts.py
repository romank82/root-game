"""Commutation profile/content contract validation (unit, без БД)."""

from __future__ import annotations

import unittest

from fastapi import HTTPException

from app.admin_minigame_profiles import VALID_GAME_TYPES, _validate_settings
from app.content_contract import validate_mission_content


class CommutationProfileSettingsTests(unittest.TestCase):
    def test_commutation_is_known_game_type(self) -> None:
        self.assertIn("commutation", VALID_GAME_TYPES)

    def test_accepts_valid_settings(self) -> None:
        settings = {"grid_size": 6, "time_limit_seconds": 120}
        self.assertEqual(_validate_settings("commutation", settings), settings)
        self.assertEqual(_validate_settings("commutation", {}), {})
        self.assertEqual(
            _validate_settings("commutation", {"time_limit_seconds": None}),
            {"time_limit_seconds": None},
        )

    def test_rejects_bad_values(self) -> None:
        for payload in (
            {"grid_size": 3},
            {"grid_size": 7},
            {"grid_size": "5"},
            {"grid_size": True},
            {"time_limit_seconds": 0},
            {"time_limit_seconds": 3601},
            {"time_limit_seconds": "60"},
            {"sequence_length": 5},
        ):
            with self.subTest(payload=payload):
                with self.assertRaises(HTTPException):
                    _validate_settings("commutation", payload)


class CommutationContentContractTests(unittest.TestCase):
    def test_accepts_text_only_content(self) -> None:
        validate_mission_content(
            "commutation",
            {
                "schemaVersion": 1,
                "ui": {
                    "label": "КОММУТАЦИЯ",
                    "instruction": "Соедини IN и OUT.",
                    "successTitle": "Готово",
                    "successText": "Схема собрана.",
                    "wrongAnswerText": "Связи нет.",
                    "rewardPreview": {"text": "До 10 ROOT"},
                },
            },
        )

    def test_rejects_gameplay_fields_in_content(self) -> None:
        for field in ("grid_size", "gridSize", "base", "startRotation"):
            with self.subTest(field=field):
                with self.assertRaises(Exception):
                    validate_mission_content(
                        "commutation",
                        {
                            "schemaVersion": 1,
                            "ui": {"label": "КОММУТАЦИЯ", field: 5},
                        },
                    )


if __name__ == "__main__":
    unittest.main()
