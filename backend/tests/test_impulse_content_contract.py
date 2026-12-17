"""Impulse public content contract (unit)."""

from __future__ import annotations

import unittest

from app.content_contract import validate_mission_content


class ImpulseContentContractTests(unittest.TestCase):
    def test_accepts_text_only_content(self) -> None:
        validate_mission_content(
            "impulse",
            {
                "schemaVersion": 1,
                "ui": {
                    "label": "СИГНАЛ",
                    "instruction": "Повтори порядок вспышек.",
                    "successTitle": "Принято",
                    "successText": "Импульс стабилен.",
                    "wrongAnswerText": "Сигнал сбит.",
                    "rewardPreview": {"text": "До 10 ROOT"},
                },
            },
        )

    def test_rejects_gameplay_fields_in_content(self) -> None:
        for field in ("sequence", "nodeCount", "flashDurationMs", "gapMs"):
            with self.subTest(field=field):
                with self.assertRaises(Exception):
                    validate_mission_content(
                        "impulse",
                        {
                            "schemaVersion": 1,
                            "ui": {
                                "label": "СИГНАЛ",
                                "instruction": "Повтори порядок.",
                                field: 5,
                            },
                        },
                    )

    def test_rejects_wrong_text_type(self) -> None:
        with self.assertRaises(Exception):
            validate_mission_content(
                "impulse",
                {
                    "schemaVersion": 1,
                    "ui": {"label": "СИГНАЛ", "instruction": 42},
                },
            )


if __name__ == "__main__":
    unittest.main()
