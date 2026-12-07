"""Тесты эндпоинтов пополнения ROOT (P1-4 аудита TON-ввода).

Проверяются GET /api/v1/me/deposit и GET /api/v1/me/deposits: адрес сейфа
отдаётся только при включённом депозите, история — только своя, raw_payload
наружу не уходит.

Инфраструктура — паттерн test_me_withdrawals_list.py: свежая disposable
SQLite + alembic upgrade head; SessionLocal патчится в app.main (маршруты
импортируют его напрямую) и app.db (ленивые импорты сервисов).
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from starlette.requests import Request

from app import main as app_main
from app.models import GamePlayer, JettonDeposit, SystemSetting

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"

DEPOSIT_ADDRESS = "0:" + "d" * 64
NANO_PER_ROOT = 100_000_000


class MeDepositRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.main = app_main
        cls._session_local_patches: list = []

    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory(
            prefix="chimera-me-deposit-tests-"
        )
        self.database_path = (
            Path(self._temporary_directory.name) / "me_deposit.sqlite3"
        )
        database_url = f"sqlite:///{self.database_path}"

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

        self.engine = create_engine(
            database_url,
            connect_args={"check_same_thread": False},
        )

        @event.listens_for(self.engine, "connect")
        def enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        self.SessionLocal = sessionmaker(
            bind=self.engine,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
        self._session_local_patches = [
            patch.object(self.main, "SessionLocal", self.SessionLocal),
            patch("app.db.SessionLocal", self.SessionLocal),
        ]
        for session_local_patch in self._session_local_patches:
            session_local_patch.start()

    def tearDown(self) -> None:
        for session_local_patch in self._session_local_patches:
            session_local_patch.stop()
        self.engine.dispose()
        self._temporary_directory.cleanup()

    # ---- Fixtures и хелперы -------------------------------------------------

    def _make_player(self, session) -> str:
        player_id = f"deposit-player-{uuid.uuid4().hex[:12]}"
        session.add(
            GamePlayer(
                id=player_id,
                display_name="Deposit route test",
                auth_provider="demo",
                external_id=f"test-deposit-{uuid.uuid4().hex}",
                status="active",
            )
        )
        session.flush()
        return player_id

    def _seed_setting(self, session, key: str, value_json, value_type: str) -> None:
        existing = session.get(SystemSetting, key)
        if existing is not None:
            existing.value_json = value_json
            existing.status = "active"
        else:
            session.add(
                SystemSetting(
                    key=key,
                    value_json=value_json,
                    value_type=value_type,
                    category="ton",
                    title=key,
                    description="Seeded by deposit route test",
                    is_sensitive=False,
                    status="active",
                )
            )
        session.flush()

    def _seed_deposit(
        self,
        session,
        *,
        player_id: str | None,
        status: str = "confirmed",
        amount_nano: int = 5 * NANO_PER_ROOT,
        created_at: datetime | None = None,
    ) -> str:
        deposit_id = f"jetton-deposit-{uuid.uuid4().hex[:12]}"
        session.add(
            JettonDeposit(
                id=deposit_id,
                tx_hash=uuid.uuid4().hex,
                lt=1000,
                from_address="0:" + "e" * 64,
                to_address=DEPOSIT_ADDRESS,
                jetton_master="0:" + "a" * 64,
                amount_nano=amount_nano,
                player_id=player_id,
                status=status,
                raw_payload={"secret": "must-not-leak"},
                created_at=created_at,
            )
        )
        session.flush()
        return deposit_id

    @staticmethod
    def _fake_request() -> Request:
        """Минимальный ASGI-request: @limiter.limit требует настоящий Request."""
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/v1/me/deposit",
            "raw_path": b"/api/v1/me/deposit",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
            "scheme": "http",
        }
        return Request(scope)

    def _get_deposit(self, player_id: str):
        return self.main.get_my_deposit_route(
            request=self._fake_request(), player_id=player_id
        )

    def _list_deposits(self, player_id: str, limit: int = 50, offset: int = 0):
        return self.main.list_my_deposits_route(
            request=self._fake_request(),
            limit=limit,
            offset=offset,
            player_id=player_id,
        )

    # ---- Тесты --------------------------------------------------------------

    def test_deposit_address_visible_when_enabled(self) -> None:
        """Включённый депозит -> адрес сейфа и минимум отдаются игроку."""
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            self._seed_setting(
                session, "ton.deposit_enabled", True, "boolean"
            )
            self._seed_setting(
                session, "ton.deposit_wallet", DEPOSIT_ADDRESS, "string"
            )
            self._seed_setting(
                session, "ton.min_deposit_root", 3, "integer"
            )

        result = self._get_deposit(player_id)

        self.assertTrue(result["enabled"])
        self.assertEqual(result["address"], DEPOSIT_ADDRESS)
        self.assertEqual(result["minAmountRoot"], 3)

    def test_memo_code_returned(self) -> None:
        """Включённый депозит -> memoCode отдаётся игроку."""
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            self._seed_setting(
                session, "ton.deposit_enabled", True, "boolean"
            )
            self._seed_setting(
                session, "ton.deposit_wallet", DEPOSIT_ADDRESS, "string"
            )

        result = self._get_deposit(player_id)

        self.assertTrue(result.get("memoCode"))

    def test_memo_code_issued_when_missing(self) -> None:
        """Кода нет -> выдаётся на месте, чтобы игрок мог пополнить."""
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            self._seed_setting(
                session, "ton.deposit_enabled", True, "boolean"
            )
            self._seed_setting(
                session, "ton.deposit_wallet", DEPOSIT_ADDRESS, "string"
            )

        first = self._get_deposit(player_id)
        second = self._get_deposit(player_id)

        self.assertTrue(first.get("memoCode"))
        self.assertEqual(
            first["memoCode"],
            second["memoCode"],
            "код стабилен: повторный запрос не выдаёт новый",
        )

    def test_memo_code_persisted(self) -> None:
        """Выданный код сохранён в БД, а не только в ответе."""
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            self._seed_setting(
                session, "ton.deposit_enabled", True, "boolean"
            )
            self._seed_setting(
                session, "ton.deposit_wallet", DEPOSIT_ADDRESS, "string"
            )

        result = self._get_deposit(player_id)
        code = result.get("memoCode")

        with self.SessionLocal() as session:
            player = session.get(GamePlayer, player_id)
            self.assertEqual(player.deposit_memo_code, code)

    def test_jetton_master_returned_when_enabled(self) -> None:
        """Включённый депозит -> jettonMaster отдаётся для deeplink."""
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            self._seed_setting(
                session, "ton.deposit_enabled", True, "boolean"
            )
            self._seed_setting(
                session, "ton.deposit_wallet", DEPOSIT_ADDRESS, "string"
            )

        result = self._get_deposit(player_id)

        self.assertIsNotNone(result.get("jettonMaster"))

    def test_jetton_master_hidden_when_disabled(self) -> None:
        """Выключенный депозит -> jettonMaster=None (кнопки быть не должно)."""
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            self._seed_setting(
                session, "ton.deposit_enabled", False, "boolean"
            )
            self._seed_setting(
                session, "ton.deposit_wallet", DEPOSIT_ADDRESS, "string"
            )

        result = self._get_deposit(player_id)

        self.assertIsNone(result.get("jettonMaster"))

    def test_deposit_address_hidden_when_disabled(self) -> None:
        """Выключенный депозит -> enabled=False и address=None.

        Показывать адрес, на который не зачислят, нельзя: игрок отправит
        ROOT и не поймёт, почему баланс не вырос.
        """
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            self._seed_setting(
                session, "ton.deposit_enabled", False, "boolean"
            )
            self._seed_setting(
                session, "ton.deposit_wallet", DEPOSIT_ADDRESS, "string"
            )

        result = self._get_deposit(player_id)

        self.assertFalse(result["enabled"])
        self.assertIsNone(result["address"])

    def test_deposit_address_hidden_when_wallet_empty(self) -> None:
        """Пустой ton.deposit_wallet -> enabled=False даже при включённом флаге."""
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            self._seed_setting(
                session, "ton.deposit_enabled", True, "boolean"
            )
            self._seed_setting(session, "ton.deposit_wallet", "", "string")

        result = self._get_deposit(player_id)

        self.assertFalse(result["enabled"])
        self.assertIsNone(result["address"])

    def test_list_only_own_deposits(self) -> None:
        """2 свои + 1 чужая -> total=2; raw_payload наружу не уходит."""
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            other_id = self._make_player(session)
            first = self._seed_deposit(session, player_id=player_id)
            second = self._seed_deposit(
                session, player_id=player_id, status="pending"
            )
            self._seed_deposit(session, player_id=other_id)

        result = self._list_deposits(player_id)

        self.assertEqual(result["total"], 2)
        self.assertEqual(
            {row["id"] for row in result["deposits"]}, {first, second}
        )
        row = result["deposits"][0]
        self.assertNotIn("rawPayload", row)
        self.assertNotIn("raw_payload", row)
        self.assertNotIn("must-not-leak", str(row))
        # Игровые поля контракта.
        for field in ("id", "amountNano", "amountRoot", "status", "txHash"):
            self.assertIn(field, row)
        self.assertEqual(row["amountRoot"], 5.0)

    def test_list_pagination(self) -> None:
        """3 поступления, limit=2 -> 2 + 1, total=3, новее сверху."""
        with self.SessionLocal.begin() as session:
            player_id = self._make_player(session)
            for day in (1, 2, 3):
                self._seed_deposit(
                    session,
                    player_id=player_id,
                    created_at=datetime(2026, 12, day, 12, 0, 0),
                )

        first_page = self._list_deposits(player_id, limit=2, offset=0)
        second_page = self._list_deposits(player_id, limit=2, offset=2)

        self.assertEqual(first_page["total"], 3)
        self.assertEqual(len(first_page["deposits"]), 2)
        self.assertEqual(len(second_page["deposits"]), 1)
        # Новее сверху: первая страница — 3 и 2 декабря.
        self.assertEqual(
            [row["createdAt"][:10] for row in first_page["deposits"]],
            ["2026-12-03", "2026-12-02"],
        )


if __name__ == "__main__":
    unittest.main()
