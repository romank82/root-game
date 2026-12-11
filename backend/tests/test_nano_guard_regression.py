"""Regression: money guards must compare balances in nanoROOT.

Incident (P0): the team-session entry refund credited only the legacy
integer field ``Wallet.available_balance`` and not ``available_balance_nano``.
The legacy field (a whole ROOT, rounded down) then drifted apart from the
nano balance, and guards reading the whole-number field allowed spending
beyond the real balance -- down to a negative balance and minting ROOT.

These tests cover both halves of the invariant:
1. a team-session entry refund dual-writes nano (legacy == nano // 1e8);
2. when legacy and nano disagree, operations are capped by the NANO balance.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timezone
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

from app.db import Base
from app.mission_engine import (
    ENTRY_DEBIT_REFERENCE_TYPE,
    ENTRY_REFUND_REFERENCE_TYPE,
    NANO_PER_ROOT,
    _new_id,
)
from app.models import (
    GamePlayer,
    Item,
    Mission,
    SystemSetting,
    Wallet,
    WalletTransaction,
)

NANO = 100_000_000
VALID_TON_ADDRESS = "kQA5FajPC6c_6qcU5Ek2RgZfmmeZP_bftqYe16AuLXe6aMpH"


def _setting(key: str, value, category: str) -> SystemSetting:
    return SystemSetting(
        key=key,
        value_json=value,
        value_type="boolean" if isinstance(value, bool) else "integer",
        category=category,
        title=key,
        description="Seeded by nano guard regression test",
        is_sensitive=False,
        status="active",
    )


class NanoGuardRegressionTests(unittest.TestCase):
    """Guards compare the balance in nanoROOT (the source of truth)."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.session_factory = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )
        self.session.add_all(
            [
                _setting("ton.withdrawal_enabled", True, "ton"),
                _setting("ton.min_amount_root", 1, "ton"),
                _setting("ton.daily_withdrawal_limit", 1000000, "ton"),
                _setting("economy.gas_fee_percent", 0, "economy"),
                _setting("shop.catalog.enabled", True, "shop"),
                _setting("shop.catalog.default_price_root", 100, "shop"),
            ]
        )
        self.session.commit()

    def _player(self, player_id: str) -> None:
        self.session.add(
            GamePlayer(
                id=player_id,
                display_name=player_id,
                telegram_username=player_id,
                auth_provider="demo",
                external_id=player_id,
                status="active",
            )
        )
        self.session.commit()

    def _wallet(self, player_id: str, *, balance_root: int, nano_root: int) -> Wallet:
        """A wallet with a deliberately DIVERGENT legacy/nano state."""
        wallet = Wallet(
            id=f"wallet-{player_id}",
            player_id=player_id,
            currency="ROOT",
            available_balance=balance_root,
            locked_balance=0,
            available_balance_nano=nano_root * NANO,
            locked_balance_nano=0,
        )
        self.session.add(wallet)
        self.session.commit()
        return wallet

    def _mission(self, slug: str) -> Mission:
        now = datetime.now(timezone.utc)
        mission = Mission(
            id=_new_id("mission"),
            season_id="season-1",
            slug=slug,
            mission_type="team",
            mission_category="team",
            mission_layer="team",
            title="Team mission",
            description="d",
            content={},
            validation_config={},
            status="published",
            sort_order=0,
            reentry_cooldown_seconds=0,
            created_at=now,
            updated_at=now,
        )
        self.session.add(mission)
        self.session.commit()
        return mission

    # ------------------------------------------------------------------
    # 1. A team-session entry refund dual-writes nano.
    # ------------------------------------------------------------------
    def test_team_session_refund_credits_nano_balance(self) -> None:
        from app.team_missions_service import _refund_team_entry

        self._player("refunder")
        wallet = self._wallet("refunder", balance_root=90, nano_root=90)
        mission = self._mission("team-mission")

        entry_fee_root = 10
        team_session_id = "team-session-1"
        self.session.add(
            WalletTransaction(
                id=_new_id("wallet-transaction"),
                wallet_id=wallet.id,
                amount=entry_fee_root,
                amount_nano=entry_fee_root * NANO,
                balance_after=90,
                balance_after_nano=90 * NANO,
                transaction_type="debit",
                reason="Team session entry",
                reference_type=ENTRY_DEBIT_REFERENCE_TYPE,
                reference_id=team_session_id,
                metadata_json={},
            )
        )
        self.session.commit()

        refunded = _refund_team_entry(
            self.session,
            player_id="refunder",
            mission=mission,
            config={"economy": {"entryFeeRootAtomic": entry_fee_root}},
            team_session_id=team_session_id,
            mission_run_id=None,
        )
        self.session.commit()
        self.assertTrue(refunded, "entry refund did not happen")

        self.session.refresh(wallet)
        # The nano balance grew by the full refund.
        self.assertEqual(wallet.available_balance_nano, 100 * NANO)
        # The legacy field is kept in sync with nano (dual-write).
        self.assertEqual(wallet.available_balance, 100)
        self.assertEqual(wallet.available_balance, wallet.available_balance_nano // NANO)

        refund_tx = self.session.scalar(
            select(WalletTransaction).where(
                WalletTransaction.reference_type == ENTRY_REFUND_REFERENCE_TYPE,
                WalletTransaction.reference_id == team_session_id,
            )
        )
        self.assertIsNotNone(refund_tx, "no refund transaction")
        self.assertEqual(refund_tx.amount_nano, entry_fee_root * NANO)
        self.assertEqual(refund_tx.balance_after_nano, 100 * NANO)

    # ------------------------------------------------------------------
    # 2. Divergent legacy/nano: a withdrawal is capped by the NANO balance.
    # ------------------------------------------------------------------
    def test_withdrawal_is_capped_by_nano_balance(self) -> None:
        from app import withdrawal_service
        from app.mission_engine import MissionEngineError

        self._player("withdrawer")
        # Legacy says 100 ROOT, the real balance is 75 ROOT.
        self._wallet("withdrawer", balance_root=100, nano_root=75)

        with patch.object(withdrawal_service, "SessionLocal", self.session_factory):
            with self.assertRaises(MissionEngineError) as ctx:
                withdrawal_service.create_withdrawal_request(
                    "withdrawer", 100, VALID_TON_ADDRESS, request_id="req-1"
                )
        self.assertIn(ctx.exception.status_code, (400, 402, 409))

        wallet = self.session.get(Wallet, "wallet-withdrawer")
        self.session.refresh(wallet)
        # Balance untouched, no negative balance.
        self.assertEqual(wallet.available_balance_nano, 75 * NANO)
        self.assertGreaterEqual(wallet.available_balance_nano, 0)
        self.assertEqual(wallet.locked_balance_nano, 0)

    # ------------------------------------------------------------------
    # 3. Divergent legacy/nano: a shop purchase is capped by NANO.
    # ------------------------------------------------------------------
    def test_shop_purchase_is_capped_by_nano_balance(self) -> None:
        from app import shop_service
        from app.mission_engine import MissionEngineError

        self._player("shopper")
        # Legacy says 100 ROOT, the real balance is 75 ROOT.
        self._wallet("shopper", balance_root=100, nano_root=75)

        now = datetime.now(timezone.utc)
        item = Item(
            id="item-key-01",
            slug="key-01",
            code="key-01",
            title="Key",
            category="KEY",
            rarity="common",
            is_unique=False,
            content={},
            status="published",
            created_at=now,
            updated_at=now,
        )
        self.session.add(item)
        self.session.commit()

        # Price is 100 ROOT (global setting), only 75 ROOT are available.
        with self.assertRaises(MissionEngineError):
            shop_service.purchase_catalog_item(self.session, "shopper", item.id)
        self.session.rollback()

        wallet = self.session.get(Wallet, "wallet-shopper")
        self.session.refresh(wallet)
        self.assertEqual(wallet.available_balance_nano, 75 * NANO)
        self.assertGreaterEqual(wallet.available_balance_nano, 0)


if __name__ == "__main__":
    unittest.main()
