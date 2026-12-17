"""Impulse profile/content contract validation (unit, без БД)."""

from __future__ import annotations

import unittest

from fastapi import HTTPException

from app.admin_minigame_profiles import VALID_GAME_TYPES, _validate_settings


class ImpulseProfileSettingsTests(unittest.TestCase):
    def test_impulse_is_known_game_type(self) -> None:
        self.assertIn("impulse", VALID_GAME_TYPES)

    def test_accepts_valid_settings(self) -> None:
        settings = {
            "sequence_length": 6,
            "node_count": 6,
            "flash_duration_ms": 500,
            "gap_ms": 200,
            "time_limit_seconds": 90,
        }
        self.assertEqual(_validate_settings("impulse", settings), settings)

        # null-лимит разрешён; дефолты не подставляются в ответ (их берёт
        # handler) — валидатор пропускает пустой settings.
        self.assertEqual(
            _validate_settings("impulse", {"time_limit_seconds": None}),
            {"time_limit_seconds": None},
        )
        self.assertEqual(_validate_settings("impulse", {}), {})

    def test_rejects_bad_values(self) -> None:
        bad_payloads = [
            {"sequence_length": 2},
            {"sequence_length": 13},
            {"node_count": 5},
            {"node_count": 8},
            {"flash_duration_ms": 100},
            {"flash_duration_ms": 1000},
            {"gap_ms": 30},
            {"gap_ms": 700},
            {"time_limit_seconds": 0},
            {"time_limit_seconds": 3601},
            {"time_limit_seconds": "60"},
            {"sequence_length": True},
        ]
        for payload in bad_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(HTTPException):
                    _validate_settings("impulse", payload)

    def test_rejects_extra_settings(self) -> None:
        with self.assertRaises(HTTPException):
            _validate_settings("impulse", {"drumCount": 4})


if __name__ == "__main__":
    unittest.main()
