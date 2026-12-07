"""Тесты скрипта scripts.set_deposit_wallet.

Проверяем главное, что может стоить денег:
  * адрес выплат нельзя записать как адрес приёма;
  * битый/testnet-адрес отклоняется;
  * валидный адрес сохраняется в bounceable-форме (EQ…) с тем же raw;
  * депозит включается, --disable оставляет выключенным.

Инфраструктура — как в test_me_deposit.py: одноразовая SQLite +
alembic upgrade head, SessionLocal патчится в scripts.set_deposit_wallet.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.models import SystemSetting
from scripts import set_deposit_wallet as script

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"

DEPOSIT_UQ = "UQAmTxW2puinZ_TBqIF9NKc-G3ty7IQ7yejHNMJvcDQzQi3P"
DEPOSIT_EQ = "EQAmTxW2puinZ_TBqIF9NKc-G3ty7IQ7yejHNMJvcDQzQnAK"
DEPOSIT_RAW = "0:264f15b6a6e8a767f4c1a8817d34a73e1b7b72ec843bc9e8c734c26f70343342"
OTHER = "0:" + "b" * 64


class SetDepositWalletTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory(
            prefix="chimera-set-deposit-"
        )
        self.database_path = (
            Path(self._temporary_directory.name) / "set_deposit.sqlite3"
        )
        database_url = f"sqlite:///{self.database_path}"
        self.database_url = database_url

        environment = os.environ.copy()
        environment["DATABASE_URL"] = database_url
        subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "-c",
                str(BACKEND_ROOT / "alembic.ini"),
                "upgrade",
                "head",
            ],
            cwd=BACKEND_ROOT,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )

        self.engine = create_engine(database_url)
        self.Session = sessionmaker(bind=self.engine)
        self._patch = patch.object(script, "SessionLocal", self.Session)
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        self.engine.dispose()
        self._temporary_directory.cleanup()

    # --- helpers ---------------------------------------------------------

    def _set(self, key: str, value) -> None:
        with self.Session() as session:
            row = session.scalar(
                select(SystemSetting).where(SystemSetting.key == key)
            )
            row.value_json = value
            session.commit()

    def _get(self, key: str):
        with self.Session() as session:
            row = session.scalar(
                select(SystemSetting).where(SystemSetting.key == key)
            )
            return row.value_json if row else None

    # --- tests -----------------------------------------------------------

    def test_valid_address_is_stored_bounceable(self) -> None:
        code = script.main([DEPOSIT_UQ])
        self.assertEqual(code, 0)
        self.assertEqual(self._get("ton.deposit_wallet"), DEPOSIT_EQ)
        self.assertTrue(self._get("ton.deposit_enabled"))

    def test_stored_address_keeps_same_raw(self) -> None:
        from pytoniq_core import Address

        script.main([DEPOSIT_UQ])
        stored = self._get("ton.deposit_wallet")
        self.assertEqual(
            Address(stored).to_str(is_user_friendly=False), DEPOSIT_RAW
        )

    def test_payout_wallet_address_is_rejected(self) -> None:
        self._set("ton.payout_wallet", DEPOSIT_EQ)
        code = script.main([DEPOSIT_UQ])
        self.assertEqual(code, 1)
        # адрес приёма не перезаписан
        self.assertEqual(self._get("ton.deposit_wallet"), "")

    def test_invalid_address_is_rejected(self) -> None:
        code = script.main(["UQAmTxW2puinZ_TBqIF9NKc-G3ty7IQ7yejHNMJvcDQzQi3X"])
        self.assertEqual(code, 1)
        self.assertEqual(self._get("ton.deposit_wallet"), "")

    def test_missing_argument_is_rejected(self) -> None:
        self.assertEqual(script.main([]), 1)

    def test_disable_keeps_deposit_off(self) -> None:
        code = script.main([DEPOSIT_UQ, "--disable"])
        self.assertEqual(code, 0)
        self.assertEqual(self._get("ton.deposit_wallet"), DEPOSIT_EQ)
        self.assertFalse(self._get("ton.deposit_enabled"))

    def test_keep_form_preserves_input(self) -> None:
        code = script.main([DEPOSIT_UQ, "--keep-form"])
        self.assertEqual(code, 0)
        self.assertEqual(self._get("ton.deposit_wallet"), DEPOSIT_UQ)

    def test_other_address_differs_from_payout(self) -> None:
        self._set("ton.payout_wallet", OTHER)
        self.assertEqual(script.main([DEPOSIT_UQ]), 0)


if __name__ == "__main__":
    unittest.main()
