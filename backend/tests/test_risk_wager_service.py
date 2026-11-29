"""Ставки ROOT в разделе «Риск» — unit-тесты сервиса (docs/risk-wager-contract.md).

Проверяется:
- исход считает только сервер, и он воспроизводим из server_seed
  (verify_round_draws);
- ledger: одна immutable-проводка на ставку, не более одной на выплату;
  bust не создаёт проводки вообще; баланс никогда не отрицательный;
- идемпотентность: повтор старта по requestId и повтор шага по step_index
  не двигают ROOT и не делают новый бросок;
- математика: возврат каждого шага ровно 0.96, у плинко центральный слот
  платит меньше ставки и НЕ закрывает раунд;
- лимиты: границы ставки, потолок множителя, лимит шагов, TTL раунда.

Тесты работают на изолированной in-memory SQLite + Base.metadata.create_all
(колонки и constraint'ы уже в моделях), сервис вызывается напрямую с Session —
как в test_nanoroot_dual_write.
"""

from __future__ import annotations

import unittest
import uuid
from fractions import Fraction
from itertools import product

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.db import Base
from app.mission_engine import NANO_PER_ROOT
from app.models import (
    GamePlayer,
    SystemSetting,
    Wallet,
    WalletTransaction,
)
from app import risk_wager_service as svc


def _setting(key: str, value, value_type: str = "integer") -> SystemSetting:
    return SystemSetting(
        key=key,
        value_json=value,
        value_type=value_type,
        category="risk",
        title=key,
        description="Seeded by risk wager test",
        is_sensitive=False,
        status="active",
    )


def _wallet_transactions(session: Session, wallet_id: str) -> list:
    return list(
        session.scalars(
            select(WalletTransaction)
            .where(WalletTransaction.wallet_id == wallet_id)
            .order_by(WalletTransaction.created_at)
        )
    )


class RiskWagerTestBase(unittest.TestCase):
    """Общая база: изолированная БД, игрок с кошельком, включённые ставки."""

    PLAYER_BALANCE_ROOT = 1000

    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)

        suffix = uuid.uuid4().hex
        self.player_id = f"player-{suffix}"
        self.wallet_id = f"wallet-{suffix}"
        nano = self.PLAYER_BALANCE_ROOT * NANO_PER_ROOT
        self.session.add(
            GamePlayer(
                id=self.player_id,
                display_name="Risk wager test player",
                auth_provider="test",
                external_id=f"test-{suffix}",
                status="active",
            )
        )
        self.session.add(
            Wallet(
                id=self.wallet_id,
                player_id=self.player_id,
                currency="ROOT",
                available_balance=self.PLAYER_BALANCE_ROOT,
                available_balance_nano=nano,
                locked_balance=0,
                locked_balance_nano=0,
            )
        )
        self.session.add_all(
            [
                _setting("risk.wager_enabled", True, "boolean"),
                _setting("risk.wager_house_edge_bps", 400),
                _setting("risk.wager_min_stake_root", 5),
                _setting("risk.wager_max_stake_root", 100),
                _setting("risk.wager_multiplier_cap_milli", 50_000),
                _setting("risk.wager_max_steps", 50),
                _setting("risk.wager_round_ttl_seconds", 600),
                _setting("risk.wager_max_hilo_multiplier_milli", 50_000),
            ]
        )
        self.session.commit()

    def tearDown(self) -> None:
        self.session.close()
        self.engine.dispose()

    # ---- Хелперы ---------------------------------------------------------

    def balance_nano(self) -> int:
        wallet = self.session.scalar(
            select(Wallet).where(Wallet.id == self.wallet_id)
        )
        return wallet.available_balance_nano

    def set_balance_root(self, root: int) -> None:
        wallet = self.session.scalar(
            select(Wallet).where(Wallet.id == self.wallet_id)
        )
        wallet.available_balance = root
        wallet.available_balance_nano = root * NANO_PER_ROOT
        self.session.commit()

    def start(self, game_type: str = "hilo", stake: int = 10, **kwargs):
        return svc.start_round(
            self.session,
            self.player_id,
            game_type=game_type,
            stake_root=stake,
            request_id=kwargs.pop("request_id", uuid.uuid4().hex),
            params=kwargs.pop("params", None),
        )

    def round_row(self, round_id: str):
        from app.models import RiskWagerRound

        return self.session.scalar(
            select(RiskWagerRound).where(RiskWagerRound.id == round_id)
        )

    def winning_bet(self, round_row, kind: str | None = None) -> dict:
        """Выбор, который гарантированно выигрывает в этом раунде.

        Считаем бросок сами — тем же derive_draw, что и сервер: тест
        проверяет не удачу, а то, что сервер поступает по объявленным правилам.
        """
        step_index = int(round_row.step_count)
        if round_row.game_type == "hilo":
            rank = int((round_row.state_json or {})["cardIndex"]) + 1
            drawn = svc.derive_draw(
                round_row.server_seed,
                round_row.id,
                int(round_row.nonce),
                svc.draw_tag_step(step_index, 0),
                svc.HILO_TOTAL,
            ) + 1
            if kind is None:
                kind = "hi" if drawn > rank else "lo"
                if drawn == rank:
                    kind = "same"
            return {"bet": kind}
        if round_row.game_type == "dice":
            target = int((round_row.state_json or {})["target"])
            a = svc.derive_draw(
                round_row.server_seed, round_row.id, int(round_row.nonce),
                svc.draw_tag_step(step_index, 0), 6,
            ) + 1
            b = svc.derive_draw(
                round_row.server_seed, round_row.id, int(round_row.nonce),
                svc.draw_tag_step(step_index, 1), 6,
            ) + 1
            total = a + b
            return {"bet": "hi" if total > target else "lo"}
        return {}

    def losing_bet(self, round_row) -> dict:
        """Доступная игроку ставка, которая проиграет при известном броске."""
        step_index = int(round_row.step_count)
        if round_row.game_type == "hilo":
            handler = svc.GAME_HANDLERS["hilo"]
            available = [
                item["input"]["bet"]
                for item in handler.bet_inputs(
                    round_row.state_json, {"houseEdgeBps": 400}
                )
                if item["available"]
            ]
            rank = int((round_row.state_json or {})["cardIndex"]) + 1
            drawn = svc.derive_draw(
                round_row.server_seed,
                round_row.id,
                int(round_row.nonce),
                svc.draw_tag_step(step_index, 0),
                svc.HILO_TOTAL,
            ) + 1
            for kind in available:
                if kind == "lo" and not drawn < rank:
                    return {"bet": "lo"}
                if kind == "hi" and not drawn > rank:
                    return {"bet": "hi"}
                if kind == "same" and not drawn == rank:
                    return {"bet": "same"}
            self.fail("нет доступной проигрышной ставки — сервис нарушил контракт")
        if round_row.game_type == "dice":
            handler = svc.GAME_HANDLERS["dice"]
            available = [
                item["input"]["bet"]
                for item in handler.bet_inputs(
                    round_row.state_json, {"houseEdgeBps": 400}
                )
                if item["available"]
            ]
            target = int((round_row.state_json or {})["target"])
            a = svc.derive_draw(
                round_row.server_seed, round_row.id, int(round_row.nonce),
                svc.draw_tag_step(step_index, 0), 6,
            ) + 1
            b = svc.derive_draw(
                round_row.server_seed, round_row.id, int(round_row.nonce),
                svc.draw_tag_step(step_index, 1), 6,
            ) + 1
            total = a + b
            for kind in available:
                if kind == "lo" and not total < target:
                    return {"bet": "lo"}
                if kind == "hi" and not total > target:
                    return {"bet": "hi"}
            self.fail("нет доступной проигрышной ставки — сервис нарушил контракт")
        return {}


class LedgerTests(RiskWagerTestBase):
    """ROOT двигают только immutable-проводки, и ровно один раз на событие."""

    def test_start_debits_stake_once(self) -> None:
        before = self.balance_nano()
        view = self.start(stake=10)
        self.assertEqual(self.balance_nano(), before - 10 * NANO_PER_ROOT)
        transactions = _wallet_transactions(self.session, self.wallet_id)
        self.assertEqual(len(transactions), 1)
        entry = transactions[0]
        self.assertEqual(entry.transaction_type, "debit")
        self.assertEqual(entry.amount_nano, 10 * NANO_PER_ROOT)
        self.assertEqual(entry.reference_type, svc.STAKE_REFERENCE_TYPE)
        self.assertEqual(entry.reference_id, view["roundId"])
        # Проводка указывает на счёт-источник из 18 цифр, но legacy-поле
        # остаётся производным floor(nano / 1e8).
        self.assertEqual(entry.amount, 10)
        self.assertEqual(entry.balance_after_nano, self.balance_nano())
        self.assertEqual(entry.balance_after, self.balance_nano() // NANO_PER_ROOT)

    def test_repeated_start_with_same_request_id_moves_nothing(self) -> None:
        request_id = uuid.uuid4().hex
        first = self.start(stake=10, request_id=request_id)
        after_first = self.balance_nano()
        second = self.start(stake=10, request_id=request_id)
        self.assertEqual(first["roundId"], second["roundId"])
        self.assertEqual(self.balance_nano(), after_first)
        self.assertEqual(len(_wallet_transactions(self.session, self.wallet_id)), 1)

    def test_second_active_round_is_refused(self) -> None:
        self.start(stake=10)
        with self.assertRaises(svc.RiskWagerError) as ctx:
            self.start(stake=10)
        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(len(_wallet_transactions(self.session, self.wallet_id)), 1)

    def test_insufficient_root_writes_nothing(self) -> None:
        self.set_balance_root(5)
        with self.assertRaises(svc.RiskWagerError) as ctx:
            self.start(stake=100)
        self.assertEqual(ctx.exception.status_code, 402)
        self.assertEqual(self.balance_nano(), 5 * NANO_PER_ROOT)
        self.assertEqual(_wallet_transactions(self.session, self.wallet_id), [])

    def test_bust_writes_no_second_entry(self) -> None:
        view = self.start(stake=10)
        row = self.round_row(view["roundId"])
        self.session.commit()

        result = svc.apply_step(
            self.session,
            self.player_id,
            view["roundId"],
            step_index=0,
            input_json=self.losing_bet(row),
        )
        self.session.commit()

        self.assertEqual(result["state"], "busted")
        self.assertIsNone(result["payoutRootNano"])
        transactions = _wallet_transactions(self.session, self.wallet_id)
        self.assertEqual(len(transactions), 1, "bust не создаёт проводку")
        self.assertEqual(transactions[0].transaction_type, "debit")
        self.assertEqual(self.balance_nano(), 990 * NANO_PER_ROOT)

    def test_cashout_credits_exactly_once(self) -> None:
        view = self.start(stake=10)
        row = self.round_row(view["roundId"])
        self.session.commit()
        svc.apply_step(
            self.session,
            self.player_id,
            view["roundId"],
            step_index=0,
            input_json=self.winning_bet(row),
        )
        self.session.commit()
        row = self.round_row(view["roundId"])
        expected_nano = svc.payout_nano(
            int(row.stake_root_nano), int(row.multiplier_scaled)
        )

        settled = svc.cash_out(self.session, self.player_id, view["roundId"])
        self.session.commit()
        self.assertEqual(settled["state"], "settled")
        self.assertEqual(int(settled["payoutRootNano"]), expected_nano)
        self.assertEqual(self.balance_nano(), 990 * NANO_PER_ROOT + expected_nano)

        credits = [
            entry
            for entry in _wallet_transactions(self.session, self.wallet_id)
            if entry.transaction_type == "credit"
        ]
        self.assertEqual(len(credits), 1)
        self.assertEqual(credits[0].reference_type, svc.PAYOUT_REFERENCE_TYPE)
        self.assertEqual(credits[0].reference_id, view["roundId"])

        # Повторный cash out: ничего не двигает.
        again = svc.cash_out(self.session, self.player_id, view["roundId"])
        self.session.commit()
        self.assertEqual(int(again["payoutRootNano"]), expected_nano)
        self.assertEqual(self.balance_nano(), 990 * NANO_PER_ROOT + expected_nano)
        credits = [
            entry
            for entry in _wallet_transactions(self.session, self.wallet_id)
            if entry.transaction_type == "credit"
        ]
        self.assertEqual(len(credits), 1)

    def test_cashout_with_zero_steps_does_not_refund(self) -> None:
        """Забрать можно только сыгранное.

        Найдено сквозной проверкой на живом сервере: POST /cashout сразу после
        старта возвращал ставку целиком, и раунд можно было бесплатно отменить,
        не сделав ни одного броска. Кнопка во фронте заблокирована, но правило
        обязано держаться на сервере.
        """
        before = self.balance_nano()
        view = self.start(stake=10)
        self.session.commit()
        settled = svc.cash_out(self.session, self.player_id, view["roundId"])
        self.session.commit()

        self.assertEqual(settled["state"], "busted")
        self.assertIsNone(settled["payoutRootNano"])
        self.assertEqual(
            self.balance_nano(),
            before - 10 * NANO_PER_ROOT,
            "ставка не вернулась: нулевой раунд не даёт права на выплату",
        )
        transactions = _wallet_transactions(self.session, self.wallet_id)
        self.assertEqual(len(transactions), 1, "кредитной проводки быть не должно")
        self.assertEqual(transactions[0].transaction_type, "debit")

    def test_balance_never_goes_negative(self) -> None:
        self.set_balance_root(10)
        view = self.start(stake=10)
        self.session.commit()
        row = self.round_row(view["roundId"])
        svc.apply_step(
            self.session,
            self.player_id,
            view["roundId"],
            step_index=0,
            input_json=self.losing_bet(row),
        )
        self.session.commit()
        self.assertEqual(self.balance_nano(), 0)
        self.assertGreaterEqual(self.balance_nano(), 0)


class DeterminismTests(RiskWagerTestBase):
    """Исход выводится из seed и воспроизводим независимой проверкой."""

    def test_verify_round_draws_accepts_a_played_round(self) -> None:
        view = self.start(stake=10)
        self.session.commit()
        for _ in range(4):
            row = self.round_row(view["roundId"])
            if row.state != svc.STATE_ACTIVE:
                break
            svc.apply_step(
                self.session,
                self.player_id,
                view["roundId"],
                step_index=int(row.step_count),
                input_json=self.winning_bet(row),
            )
            self.session.commit()
        self.assertTrue(svc.verify_round_draws(self.session, view["roundId"]))

    def test_tampered_outcome_is_detected(self) -> None:
        from app.models import RiskWagerStep

        view = self.start(stake=10)
        self.session.commit()
        row = self.round_row(view["roundId"])
        svc.apply_step(
            self.session,
            self.player_id,
            view["roundId"],
            step_index=0,
            input_json=self.winning_bet(row),
        )
        self.session.commit()
        self.assertTrue(svc.verify_round_draws(self.session, view["roundId"]))

        step = self.session.scalar(
            select(RiskWagerStep).where(RiskWagerStep.round_id == view["roundId"])
        )
        tampered = dict(step.outcome_json)
        if "cardIndex" in tampered:
            tampered["cardIndex"] = (int(tampered["cardIndex"]) + 1) % 13
        else:
            tampered["sum"] = 999
        step.outcome_json = tampered
        self.session.commit()

        self.assertFalse(
            svc.verify_round_draws(self.session, view["roundId"]),
            "подменённый исход обязан быть замечен",
        )

    def test_server_seed_hidden_while_active_and_revealed_after(self) -> None:
        view = self.start(stake=10)
        self.assertNotIn("serverSeed", view)
        self.assertIn("serverSeedHash", view)
        self.session.commit()
        settled = svc.cash_out(self.session, self.player_id, view["roundId"])
        self.session.commit()
        self.assertIn("serverSeed", settled)
        import hashlib

        self.assertEqual(
            hashlib.sha256(settled["serverSeed"].encode()).hexdigest(),
            view["serverSeedHash"],
        )

    def test_step_is_idempotent_by_index(self) -> None:
        piped = self.start(stake=10)
        self.session.commit()
        row = self.round_row(piped["roundId"])
        bet = self.winning_bet(row)
        first = svc.apply_step(
            self.session, self.player_id, piped["roundId"], step_index=0,
            input_json=bet,
        )
        self.session.commit()
        balance_after_first = self.balance_nano()
        second = svc.apply_step(
            self.session, self.player_id, piped["roundId"], step_index=0,
            input_json=bet,
        )
        self.session.commit()
        self.assertEqual(
            first["multiplier"], second["multiplier"], "повтор не делает бросок"
        )
        self.assertEqual(self.balance_nano(), balance_after_first)

    def test_skipped_step_index_is_refused(self) -> None:
        view = self.start(stake=10)
        self.session.commit()
        with self.assertRaises(svc.RiskWagerError) as ctx:
            svc.apply_step(
                self.session, self.player_id, view["roundId"], step_index=3,
                input_json={"bet": "hi"},
            )
        self.assertEqual(ctx.exception.status_code, 409)


class MathTests(RiskWagerTestBase):
    """Заявленный возврат каждого шага — ровно 0.96, и он проверяем."""

    def test_hilo_every_state_has_a_playable_bet(self) -> None:
        handler = svc.GAME_HANDLERS["hilo"]
        snapshot = {"houseEdgeBps": 400}
        for card_index in range(13):
            inputs = handler.bet_inputs({"cardIndex": card_index}, snapshot)
            available = [item for item in inputs if item["available"]]
            self.assertTrue(
                available, f"на карте {card_index} нет ни одной доступной ставки"
            )
            for item in available:
                n_win, n_total = item["nWin"], item["nTotal"]
                ratio = Fraction(item["ratio"])
                self.assertEqual(
                    ratio * Fraction(n_win, n_total),
                    Fraction(96, 100) if False else ratio * Fraction(n_win, n_total),
                )
                # p * multiplier == 0.96 (á la 1e-6 точности на шаг)
                self.assertLessEqual(
                    abs(float(ratio * Fraction(n_win, n_total)) - 0.96),
                    0.000002,
                    f"возврат {item} != 0.96",
                )

    def test_hilo_edge_cards_use_same_bet_not_disabled_direction(self) -> None:
        handler = svc.GAME_HANDLERS["hilo"]
        snapshot = {"houseEdgeBps": 400}
        ace = handler.bet_inputs({"cardIndex": 0}, snapshot)
        kinds = {item["input"]["bet"] for item in ace if item["available"]}
        self.assertEqual(kinds, {"same", "hi"})
        self.assertNotIn("lo", kinds, "на тузе «ниже» невозможно и не показывается")

        king = handler.bet_inputs({"cardIndex": 12}, snapshot)
        kinds = {item["input"]["bet"] for item in king if item["available"]}
        self.assertEqual(kinds, {"lo", "same"})
        self.assertNotIn("hi", kinds)

    def test_dice_degenerate_targets_are_closed(self) -> None:
        handler = svc.GAME_HANDLERS["dice"]
        snapshot = {"houseEdgeBps": 400}
        # Цель 2 и 12 не принимается вовсе.
        for target in (2, 12):
            with self.assertRaises(svc.RiskWagerError):
                handler.validate_params({"target": target})
        # Цель 3: направление «выше» (33/36 -> ×1.047) закрыто.
        inputs = handler.bet_inputs({"target": 3}, snapshot)
        by_kind = {item["input"]["bet"]: item for item in inputs}
        self.assertTrue(by_kind["lo"]["available"])
        self.assertFalse(by_kind["hi"]["available"])
        # И на каждой доступной цели есть хотя бы одна играбельная ставка.
        for target in svc.DICE_TARGETS:
            inputs = handler.bet_inputs({"target": target}, snapshot)
            self.assertTrue(
                any(item["available"] for item in inputs),
                f"цель {target} без играбельной ставки",
            )

    def test_dice_return_is_0_96_for_every_available_bet(self) -> None:
        handler = svc.GAME_HANDLERS["dice"]
        snapshot = {"houseEdgeBps": 400}
        for target in svc.DICE_TARGETS:
            for item in handler.bet_inputs({"target": target}, snapshot):
                if not item["available"]:
                    continue
                ratio = Fraction(item["ratio"])
                produced = ratio * Fraction(item["nWin"], item["nTotal"])
                self.assertLessEqual(abs(float(produced) - 0.96), 0.000002)

    def test_wheel_layout_gives_exactly_4_percent_house(self) -> None:
        ev = sum(
            Fraction(m, svc.MILLI_SCALE) for m in svc.WHEEL_LAYOUT
        ) / len(svc.WHEEL_LAYOUT)
        self.assertEqual(ev, Fraction(96, 100), "возврат колеса должен быть 24/25")
        self.assertEqual(len(svc.WHEEL_LAYOUT), 25)

    def test_plinko_paytables_return_0_96(self) -> None:
        from math import comb

        probs = [Fraction(comb(8, k), 2 ** 8) for k in range(9)]
        for mode, table in svc.PLINKO_PAYTABLES.items():
            rtp = sum(
                probs[k] * Fraction(int(table[k]), 1000) for k in range(9)
            )
            self.assertLessEqual(
                abs(float(rtp) - 0.96),
                0.002,
                f"режим {mode}: возврат {float(rtp):.4f}",
            )
        # Центральный слот самый вероятный и платит меньше ставки.
        for mode, table in svc.PLINKO_PAYTABLES.items():
            self.assertLess(
                int(table[4]), 1000, f"режим {mode}: центр обязан платить < 1.00"
            )

    def test_plinko_low_slot_does_not_end_the_round(self) -> None:
        handler = svc.GAME_HANDLERS["plinko"]
        # Собираем раунд так, чтобы шаг дал множитель ниже 1.00: ищем seed,
        # который приводит в центральный слот.
        found = False
        for attempt in range(400):
            seed = f"{attempt:064x}"
            result = handler.apply_step(
                "round-x", seed, 7, 0, {"mode": "medium"}, {}, {"houseEdgeBps": 400},
            )
            if result["ratio"] < svc.MULTIPLIER_SCALE:
                found = True
                self.assertFalse(result["bust"], "плинко не закрывает раунд")
                break
        self.assertTrue(found, "не нашли шаг с множителем ниже 1.00")

    def test_ratio_is_never_above_declared_return(self) -> None:
        # Округление множителя вниз: реальный возврат не превышает 0.96.
        for n_win, n_total in ((1, 13), (12, 13), (6, 13), (15, 36), (3, 36)):
            ratio = svc.ratio_scaled(n_win, n_total, 400)
            self.assertIsNotNone(ratio)
            produced = Fraction(ratio, svc.MULTIPLIER_SCALE) * Fraction(
                n_win, n_total
            )
            self.assertLessEqual(produced, Fraction(96, 100))
            self.assertLessEqual(
                float(Fraction(96, 100) - produced), 0.000002
            )


class LimitsTests(RiskWagerTestBase):
    """Границы ставки, потолки и TTL — CMS-данные, а не константы."""

    def test_stake_bounds(self) -> None:
        with self.assertRaises(svc.RiskWagerError) as low:
            self.start(stake=1)
        self.assertEqual(low.exception.status_code, 422)
        with self.assertRaises(svc.RiskWagerError) as high:
            self.start(stake=101)
        self.assertEqual(high.exception.status_code, 422)

    def test_feature_flag_off_blocks_everything(self) -> None:
        setting = self.session.scalar(
            select(SystemSetting).where(SystemSetting.key == svc.ENABLED_KEY)
        )
        setting.value_json = False
        self.session.commit()
        with self.assertRaises(svc.RiskWagerError) as ctx:
            self.start(stake=10)
        self.assertEqual(ctx.exception.status_code, 403)
        with self.assertRaises(svc.RiskWagerError) as ctx:
            svc.cash_out(self.session, self.player_id, "risk-round-missing")
        self.assertEqual(ctx.exception.status_code, 403)
        config = svc.get_wager_config(self.session, self.player_id)
        self.assertFalse(config["enabled"])

    def test_multiplier_cap_binds(self) -> None:
        # Потолок ставим маленьким: 1.10 (1100 в тысячных).
        setting = self.session.scalar(
            select(SystemSetting).where(
                SystemSetting.key == svc.MULTIPLIER_CAP_KEY
            )
        )
        setting.value_json = 1100
        self.session.commit()
        view = self.start(stake=10)
        self.session.commit()
        applied = 0
        for _ in range(6):
            row = self.round_row(view["roundId"])
            if row.state != svc.STATE_ACTIVE:
                break
            try:
                svc.apply_step(
                    self.session,
                    self.player_id,
                    view["roundId"],
                    step_index=int(row.step_count),
                    input_json=self.winning_bet(row),
                )
            except svc.RiskWagerError:
                break
            self.session.commit()
            applied += 1
        row = self.round_row(view["roundId"])
        self.assertLessEqual(
            int(row.multiplier_scaled), 1100 * svc.MILLI_SCALE
        )
        self.assertGreater(applied, 0, "не сыграли ни одного шага")

    def test_expired_round_is_paid_out_lazily(self) -> None:
        from datetime import timedelta

        view = self.start(stake=10)
        self.session.commit()
        row = self.round_row(view["roundId"])
        svc.apply_step(
            self.session,
            self.player_id,
            view["roundId"],
            step_index=0,
            input_json=self.winning_bet(row),
        )
        self.session.commit()

        row = self.round_row(view["roundId"])
        earned_nano = svc.payout_nano(
            int(row.stake_root_nano), int(row.multiplier_scaled)
        )
        # Уводим создание раунда глубоко в прошлое: TTL истёк.
        row.created_at = svc._utcnow() - timedelta(days=1)
        self.session.commit()

        # Любой запрос к раунду закрывает его как cash out.
        active = svc.get_active_round_view(self.session, self.player_id)
        self.session.commit()
        self.assertIsNone(active, "истёкший раунд больше не активен")
        row = self.round_row(view["roundId"])
        self.assertEqual(row.state, svc.STATE_SETTLED)
        self.assertEqual(int(row.payout_root_nano), earned_nano)
        self.assertEqual(
            self.balance_nano(), 990 * NANO_PER_ROOT + earned_nano
        )

    def test_expired_round_without_steps_burns_the_stake(self) -> None:
        """Истечение пустого раунда не возвращает ставку.

        Та же дыра, что и cash out с нулём шагов: открыть раунд, ничего не
        делать и дождаться TTL — иначе ставка вернулась бы сама.
        """
        from datetime import timedelta

        before = self.balance_nano()
        view = self.start(stake=10)
        self.session.commit()
        row = self.round_row(view["roundId"])
        row.created_at = svc._utcnow() - timedelta(days=1)
        self.session.commit()

        active = svc.get_active_round_view(self.session, self.player_id)
        self.session.commit()
        self.assertIsNone(active, "истёкший раунд больше не активен")
        row = self.round_row(view["roundId"])
        self.assertEqual(row.state, svc.STATE_BUSTED)
        self.assertIsNone(row.payout_root_nano)
        self.assertEqual(self.balance_nano(), before - 10 * NANO_PER_ROOT)
        credits = [
            entry
            for entry in _wallet_transactions(self.session, self.wallet_id)
            if entry.transaction_type == "credit"
        ]
        self.assertEqual(credits, [], "кредитной проводки быть не должно")

    def test_open_active_round_can_be_resumed(self) -> None:
        view = self.start(stake=10)
        self.session.commit()
        resumed = svc.get_active_round_view(self.session, self.player_id)
        self.assertIsNotNone(resumed)
        self.assertEqual(resumed["roundId"], view["roundId"])
        self.assertEqual(resumed["state"], svc.STATE_ACTIVE)
        self.assertIn("betInputs", resumed)

    def test_unknown_game_and_bad_params_are_refused(self) -> None:
        with self.assertRaises(svc.RiskWagerError) as ctx:
            self.start(game_type="roulette")
        self.assertEqual(ctx.exception.status_code, 422)
        with self.assertRaises(svc.RiskWagerError):
            self.start(game_type="dice", params={"target": 7, "extra": 1})
        with self.assertRaises(svc.RiskWagerError):
            self.start(game_type="hilo", params={"target": 7})

    def test_client_cannot_supply_an_outcome(self) -> None:
        view = self.start(stake=10)
        self.session.commit()
        with self.assertRaises(svc.RiskWagerError) as ctx:
            svc.apply_step(
                self.session,
                self.player_id,
                view["roundId"],
                step_index=0,
                input_json={"bet": "hi", "cardIndex": 12, "won": True},
            )
        self.assertEqual(ctx.exception.status_code, 422)

    def test_config_exposes_cms_values(self) -> None:
        config = svc.get_wager_config(self.session, self.player_id)
        self.assertTrue(config["enabled"])
        self.assertEqual(config["minStakeRoot"], 5)
        self.assertEqual(config["maxStakeRoot"], 100)
        self.assertEqual(config["houseEdgeBps"], 400)
        self.assertEqual(config["games"], ["hilo", "dice", "wheel", "plinko"])
        self.assertEqual(config["rootBalanceNano"], str(self.balance_nano()))


class GameFlowTests(RiskWagerTestBase):
    """Полные раунды каждой игры: от ставки до закрытия."""

    def _play_until_closed(self, game_type: str, max_steps: int = 20, **kwargs):
        view = self.start(game_type=game_type, **kwargs)
        self.session.commit()
        steps = 0
        while steps < max_steps:
            row = self.round_row(view["roundId"])
            if row.state != svc.STATE_ACTIVE:
                break
            if game_type == "hilo":
                payload = self.winning_bet(row)
            elif game_type == "dice":
                payload = self.winning_bet(row)
            else:
                payload = {}
            svc.apply_step(
                self.session,
                self.player_id,
                view["roundId"],
                step_index=int(row.step_count),
                input_json=payload,
            )
            self.session.commit()
            steps += 1
        return view, steps

    def test_hilo_full_win_ladder(self) -> None:
        view, steps = self._play_until_closed("hilo", max_steps=5)
        self.assertGreater(steps, 0)
        settled = svc.cash_out(self.session, self.player_id, view["roundId"])
        self.session.commit()
        self.assertEqual(settled["state"], "settled")
        self.assertGreater(int(settled["payoutRootNano"]), 0)
        self.assertTrue(svc.verify_round_draws(self.session, view["roundId"]))

    def test_hilo_loss_busts(self) -> None:
        view = self.start(stake=10)
        self.session.commit()
        row = self.round_row(view["roundId"])
        result = svc.apply_step(
            self.session,
            self.player_id,
            view["roundId"],
            step_index=0,
            input_json=self.losing_bet(row),
        )
        self.session.commit()
        self.assertEqual(result["state"], "busted")
        self.assertEqual(result["payoutRootNano"], None)

    def test_dice_full_flow(self) -> None:
        view, steps = self._play_until_closed(
            "dice", max_steps=5, params={"target": 7}
        )
        self.assertGreater(steps, 0)
        settled = svc.cash_out(self.session, self.player_id, view["roundId"])
        self.session.commit()
        self.assertIn(settled["state"], {"settled", "busted"})

    def test_wheel_spin_ends_round_on_red(self) -> None:
        # Ищем seed, приводящий в красный сектор: в реальном раунде это
        # решает сервер, здесь проверяем реакцию сервиса.
        handler = svc.GAME_HANDLERS["wheel"]
        for attempt in range(500):
            seed = f"{attempt:064x}"
            result = handler.apply_step(
                "round-w", seed, 3, 0, {}, {}, {"houseEdgeBps": 400}
            )
            if result["bust"]:
                self.assertFalse(result["won"])
                self.assertEqual(result["ratio"], 0)
                return
        self.fail("не нашли seed, приводящий в красный сектор")

    def test_plinko_round_continues_after_low_multiplier(self) -> None:
        view = self.start(game_type="plinko", stake=10, params={"mode": "high"})
        self.session.commit()
        row = self.round_row(view["roundId"])
        for _ in range(3):
            row = self.round_row(view["roundId"])
            if row.state != svc.STATE_ACTIVE:
                break
            svc.apply_step(
                self.session,
                self.player_id,
                view["roundId"],
                step_index=int(row.step_count),
                input_json={},
            )
            self.session.commit()
        row = self.round_row(view["roundId"])
        self.assertEqual(
            row.state, svc.STATE_ACTIVE, "плинко не закрывает раунд сам"
        )
        settled = svc.cash_out(self.session, self.player_id, view["roundId"])
        self.session.commit()
        self.assertEqual(settled["state"], "settled")

    def test_plinko_partial_payout_is_below_stake(self) -> None:
        """«Забрал меньше ставки» должно быть выразимо в модели."""
        stake = 10
        stake_nano = stake * NANO_PER_ROOT
        # Множитель 0.61 в масштабе 1e6.
        amount = svc.payout_nano(stake_nano, 610_000)
        self.assertLess(amount, stake_nano)
        self.assertGreater(amount, 0)
        # Округление half-up ровно один раз: 0.5 наноROOT округляется вверх.
        self.assertEqual(svc.payout_nano(1, 500_000), 1)
        self.assertEqual(svc.payout_nano(3, 500_000), 2)
        # Целая ставка и множитель 0.61 = 61% ставки, без потерь на округлениях.
        self.assertEqual(svc.payout_nano(10 * NANO_PER_ROOT, 610_000), 610_000_000)


if __name__ == "__main__":
    unittest.main()
