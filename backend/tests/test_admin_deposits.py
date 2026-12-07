"""Тесты админ-разбора поступлений ROOT-jetton (P1-5 аудита TON-ввода).

Инфраструктура — паттерн test_admin_withdrawals.py: на каждый тест свежая
disposable SQLite + alembic upgrade head; SessionLocal патчится в каналы
admin_deposits.SessionLocal (прямой импорт) и app.db.SessionLocal (ленивые
импорты сервисов). Сеть TON не вызывается: поступления сидятся напрямую.

Покрытие:
  1. list: 2 поступления -> total=2; фильтр status=pending -> 1; ник и
     причина из raw_payload отдаются;
  2. match: pending -> confirmed + зачисление + ledger-проводка + аудит;
  3. match сохраняет дробный баланс (34.5 + 10.25 = 44.75, точно в nano);
  4. match на confirmed -> 409, баланс не меняется;
  5. match с несуществующим игроком -> 404;
  6. повторный match -> 409, второго начисления нет (идемпотентность);
  7. reject: pending -> rejected + причина + аудит, баланс не меняется;
  8. reject на confirmed -> 409.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import sessionmaker

from fastapi import HTTPException

from app import admin_deposits
from app.models import (
    AdminAuditLog,
    AdminUser,
    GamePlayer,
    JettonDeposit,
    Wallet,
    WalletTransaction,
)

REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPOSITORY_ROOT / "backend"

NANO_PER_ROOT = 100_000_000
DEPOSIT_ADDRESS = "0:" + "d" * 64
JETTON_MASTER = "0:" + "a" * 64
SENDER_ADDRESS = "0:" + "e" * 64


class AdminDepositsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.admin_deposits = admin_deposits
        cls._session_local_patches: list = []

    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory(
            prefix="chimera-admin-deposits-tests-"
        )
        self.database_path = (
            Path(self._temporary_directory.name) / "admin_deposits.sqlite3"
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
            patch.object(self.admin_deposits, "SessionLocal", self.SessionLocal),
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

    def _make_admin(self, session) -> AdminUser:
        admin_id = f"admin-{uuid.uuid4().hex[:12]}"
        session.add(
            AdminUser(
                id=admin_id,
                username=f"deposit-admin-{uuid.uuid4().hex[:8]}",
                password_hash="not-a-real-hash",
                role="super_admin",
                is_super_admin=True,
                is_active=True,
            )
        )
        session.flush()
        return session.get(AdminUser, admin_id)

    def _make_player(self, session, nickname: str | None = None) -> str:
        player_id = f"deposit-player-{uuid.uuid4().hex[:12]}"
        session.add(
            GamePlayer(
                id=player_id,
                display_name="Deposit admin test",
                nickname=nickname or f"roman#{uuid.uuid4().hex[:6]}",
                auth_provider="demo",
                external_id=f"test-admin-deposit-{uuid.uuid4().hex}",
                status="active",
            )
        )
        session.flush()
        return player_id

    def _seed_deposit(
        self,
        session,
        *,
        status: str = "pending",
        player_id: str | None = None,
        amount_nano: int = 10 * NANO_PER_ROOT,
        reason: str | None = None,
    ) -> str:
        deposit_id = f"jetton-deposit-{uuid.uuid4().hex[:12]}"
        raw_payload = {"note": "raw tx"}
        if reason is not None:
            raw_payload["reason"] = reason
        session.add(
            JettonDeposit(
                id=deposit_id,
                tx_hash=f"tx-{uuid.uuid4().hex}",
                lt=1000,
                from_address=SENDER_ADDRESS,
                to_address=DEPOSIT_ADDRESS,
                jetton_master=JETTON_MASTER,
                amount_nano=amount_nano,
                player_id=player_id,
                status=status,
                raw_payload=raw_payload,
            )
        )
        session.flush()
        return deposit_id

    def _seed_wallet_nano(self, session, player_id: str, balance_nano: int) -> str:
        wallet_id = f"wallet-{uuid.uuid4().hex[:12]}"
        session.add(
            Wallet(
                id=wallet_id,
                player_id=player_id,
                currency="ROOT",
                available_balance=balance_nano // NANO_PER_ROOT,
                available_balance_nano=balance_nano,
                locked_balance=0,
            )
        )
        session.flush()
        return wallet_id

    def _match(self, deposit_id: str, player_id: str, admin, reason="Проверка"):
        return self.admin_deposits.match_admin_deposit(
            deposit_id,
            self.admin_deposits.DepositMatchPayload(
                player_id=player_id, reason=reason
            ),
            None,
            admin,
        )

    def _reject(self, deposit_id: str, admin, reason="Чужой перевод"):
        return self.admin_deposits.reject_admin_deposit(
            deposit_id,
            self.admin_deposits.DepositRejectPayload(reason=reason),
            None,
            admin,
        )

    def _wallet(self, player_id: str) -> Wallet | None:
        with self.SessionLocal() as session:
            return session.scalar(
                select(Wallet).where(Wallet.player_id == player_id)
            )

    def _credits(self, tx_hash: str) -> list[WalletTransaction]:
        with self.SessionLocal() as session:
            return list(
                session.scalars(
                    select(WalletTransaction).where(
                        WalletTransaction.reference_type == "jetton_deposit",
                        WalletTransaction.reference_id == tx_hash,
                    )
                ).all()
            )

    def _tx_hash(self, deposit_id: str) -> str:
        with self.SessionLocal() as session:
            return session.get(JettonDeposit, deposit_id).tx_hash

    # ---- Тесты --------------------------------------------------------------

    def test_list_deposits(self) -> None:
        """2 поступления -> total=2; фильтр pending -> 1; ник и причина видны."""
        with self.SessionLocal.begin() as session:
            admin = self._make_admin(session)
            player = self._make_player(session, nickname="roman#111-222-333")
            pending = self._seed_deposit(
                session, status="pending", reason="below_minimum"
            )
            self._seed_deposit(
                session, status="confirmed", player_id=player
            )

        result = self.admin_deposits.list_admin_deposits(_admin=admin)
        self.assertEqual(result["total"], 2)

        pending_only = self.admin_deposits.list_admin_deposits(
            status="pending", _admin=admin
        )
        self.assertEqual(pending_only["total"], 1)
        row = pending_only["deposits"][0]
        self.assertEqual(row["id"], pending)
        # Причина из raw_payload — админ должен видеть, почему не зачислили,
        # причём понятным текстом, а не машинным кодом.
        self.assertIn("минимальн", row["reason"])
        # raw_payload целиком наружу не отдаётся.
        self.assertNotIn("raw_payload", row)
        self.assertNotIn("rawPayload", row)

        all_rows = self.admin_deposits.list_admin_deposits(_admin=admin)
        confirmed = [r for r in all_rows["deposits"] if r["status"] == "confirmed"]
        self.assertEqual(confirmed[0]["playerNickname"], "roman#111-222-333")

    def test_unknown_reason_code_shown_as_is(self) -> None:
        """Неизвестный код причины не скрываем: это диагностика."""
        with self.SessionLocal.begin() as session:
            admin = self._make_admin(session)
            deposit_id = self._seed_deposit(
                session,
                status="pending",
                reason="some_new_code",
            )

        result = self.admin_deposits.list_admin_deposits(_admin=admin)

        row = next(r for r in result["deposits"] if r["id"] == deposit_id)
        self.assertEqual(row["reason"], "some_new_code")

    def test_match_credits_player(self) -> None:
        """pending -> confirmed + зачисление + ledger-проводка + аудит."""
        with self.SessionLocal.begin() as session:
            admin = self._make_admin(session)
            player = self._make_player(session)
            deposit_id = self._seed_deposit(session, amount_nano=10 * NANO_PER_ROOT)

        result = self._match(deposit_id, player, admin, reason="Игрок прислал адрес")

        self.assertEqual(result["status"], "confirmed")
        self.assertEqual(result["playerId"], player)

        wallet = self._wallet(player)
        self.assertEqual(wallet.available_balance_nano, 10 * NANO_PER_ROOT)
        self.assertEqual(wallet.available_balance, 10)

        credits = self._credits(self._tx_hash(deposit_id))
        self.assertEqual(len(credits), 1)
        self.assertEqual(credits[0].transaction_type, "credit")
        self.assertEqual(credits[0].amount_nano, 10 * NANO_PER_ROOT)

        with self.SessionLocal() as session:
            audits = session.scalars(
                select(AdminAuditLog).where(
                    AdminAuditLog.action == "deposit.matched"
                )
            ).all()
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0].entity_id, deposit_id)

    def test_match_preserves_fractional_balance(self) -> None:
        """34.5 ROOT + 10.25 ROOT = 44.75 — дробь не теряется."""
        with self.SessionLocal.begin() as session:
            admin = self._make_admin(session)
            player = self._make_player(session)
            self._seed_wallet_nano(
                session, player, 34 * NANO_PER_ROOT + 50_000_000
            )
            deposit_id = self._seed_deposit(
                session, amount_nano=10 * NANO_PER_ROOT + 25_000_000
            )

        self._match(deposit_id, player, admin)

        wallet = self._wallet(player)
        self.assertEqual(
            wallet.available_balance_nano, 44 * NANO_PER_ROOT + 75_000_000
        )
        self.assertEqual(wallet.available_balance, 44)

    def test_match_confirmed_forbidden(self) -> None:
        """Уже зачисленное поступление разобрать нельзя (409)."""
        with self.SessionLocal.begin() as session:
            admin = self._make_admin(session)
            player = self._make_player(session)
            deposit_id = self._seed_deposit(
                session, status="confirmed", player_id=player
            )

        with self.assertRaises(HTTPException) as caught:
            self._match(deposit_id, player, admin)
        self.assertEqual(caught.exception.status_code, 409)
        # Баланс не появился: начисления не было.
        self.assertIsNone(self._wallet(player))

    def test_match_unknown_player(self) -> None:
        """Несуществующий игрок -> 404, поступление остаётся pending."""
        with self.SessionLocal.begin() as session:
            admin = self._make_admin(session)
            deposit_id = self._seed_deposit(session)

        with self.assertRaises(HTTPException) as caught:
            self._match(deposit_id, "player-does-not-exist", admin)
        self.assertEqual(caught.exception.status_code, 404)

        with self.SessionLocal() as session:
            self.assertEqual(
                session.get(JettonDeposit, deposit_id).status, "pending"
            )

    def test_match_twice_is_idempotent(self) -> None:
        """Повторный match -> 409, второго начисления нет."""
        with self.SessionLocal.begin() as session:
            admin = self._make_admin(session)
            player = self._make_player(session)
            deposit_id = self._seed_deposit(session, amount_nano=7 * NANO_PER_ROOT)

        self._match(deposit_id, player, admin)

        with self.assertRaises(HTTPException) as caught:
            self._match(deposit_id, player, admin)
        self.assertEqual(caught.exception.status_code, 409)

        wallet = self._wallet(player)
        self.assertEqual(wallet.available_balance_nano, 7 * NANO_PER_ROOT)
        self.assertEqual(len(self._credits(self._tx_hash(deposit_id))), 1)

    def test_reject_deposit(self) -> None:
        """pending -> rejected + причина + аудит, баланс не меняется."""
        with self.SessionLocal.begin() as session:
            admin = self._make_admin(session)
            player = self._make_player(session)
            deposit_id = self._seed_deposit(session)

        result = self._reject(deposit_id, admin, reason="Чужой перевод")

        self.assertEqual(result["status"], "rejected")
        self.assertIn("admin_rejected", result["reason"])
        self.assertIn("Чужой перевод", result["reason"])
        # Баланс не создавался.
        self.assertIsNone(self._wallet(player))

        with self.SessionLocal() as session:
            audits = session.scalars(
                select(AdminAuditLog).where(
                    AdminAuditLog.action == "deposit.rejected"
                )
            ).all()
        self.assertEqual(len(audits), 1)

    def test_reject_confirmed_forbidden(self) -> None:
        """Зачисленное поступление отклонить нельзя (409)."""
        with self.SessionLocal.begin() as session:
            admin = self._make_admin(session)
            player = self._make_player(session)
            deposit_id = self._seed_deposit(
                session, status="confirmed", player_id=player
            )

        with self.assertRaises(HTTPException) as caught:
            self._reject(deposit_id, admin)
        self.assertEqual(caught.exception.status_code, 409)


if __name__ == "__main__":
    unittest.main()
