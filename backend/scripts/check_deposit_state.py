"""Диагностика депозитов ROOT: одной командой показать всё, что нужно для теста.

Зачем: при живом тесте пополнения важно сразу увидеть, где оборвалась цепочка
«перевод → forward_payload → memo → зачисление». Читать это в логах и SQL
неудобно, а ошибка интерпретации стоит дорого.

Запуск (из каталога backend, там же, где остальные скрипты):
    .venv/bin/python -m scripts.check_deposit_state
    .venv/bin/python -m scripts.check_deposit_state --limit 5

Что показывает:
  1. настройки приёма — через те же функции, что использует прод
     (deposit_service.get_deposit_wallet_address и его чтение настроек),
     иначе диагностика может расходиться с реальным поведением;
  2. сколько игроков имеют memo-код, первые несколько — для сверки с экраном;
  3. курсор поллера — докуда он дочитал цепочку;
  4. последние входящие переводы: сумма, статус, код из payload, причина.

Скрипт только читает. Ничего не меняет и не зачисляет.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

# Запуск как `python -m scripts.check_deposit_state` из backend/.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import func, select  # noqa: E402

from app import deposit_service  # noqa: E402
from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import GamePlayer, JettonDeposit, TonPollCursor  # noqa: E402

CURSOR_ID = "ton_poll_cursor"


def _nano_to_root(amount: int, decimals: int = 8) -> str:
    if amount is None:
        return "—"
    whole = amount / (10 ** decimals)
    return f"{whole:,.2f}".replace(",", " ")


def main() -> int:
    parser = argparse.ArgumentParser(description="Диагностика депозитов ROOT")
    parser.add_argument("--limit", type=int, default=10, help="сколько переводов показать")
    args = parser.parse_args()

    session = SessionLocal()
    problems: list[str] = []
    try:
        print("=== 1. Настройки приёма (как их видит прод) ===")
        try:
            wallet = deposit_service.get_deposit_wallet_address(session)
            wallet_note = ""
        except Exception as error:  # noqa: BLE001 — нужен текст причины, а не трейс
            wallet = ""
            wallet_note = f" ({error.__class__.__name__}: {error})"

        enabled = deposit_service._read_bool_setting(
            session, deposit_service.DEPOSIT_ENABLED_KEY, False
        )
        # Минимум хранится в ЦЕЛЫХ ROOT (deposit_service сравнивает
        # min_root * NANO_PER_ROOT с amount_nano), поэтому делить на 1e8 нельзя.
        minimum_root = deposit_service._read_int_setting(
            session, deposit_service.DEPOSIT_MIN_AMOUNT_KEY, 1
        )
        master = deposit_service._read_string_setting(
            session, "ton_root_jetton_master"
        ) or settings.ton_root_jetton_master

        print(f"  адрес приёма  : {wallet or 'НЕ ЗАДАН'}{wallet_note}")
        print(f"  приём включён : {enabled}")
        print(f"  мастер жетона : {master}")
        print(f"  минимум       : {minimum_root} ROOT")
        print(f"  сеть          : {settings.ton_network}")

        if not wallet:
            problems.append("адрес приёма не задан — переводы не будут обработаны")
        if not enabled:
            problems.append("приём выключен — поллер не опрашивает кошелёк")

        print("\n=== 2. Memo-коды игроков ===")
        total_players = session.scalar(select(func.count()).select_from(GamePlayer)) or 0
        with_code = (
            session.scalar(
                select(func.count())
                .select_from(GamePlayer)
                .where(GamePlayer.deposit_memo_code.is_not(None))
            )
            or 0
        )
        print(f"  игроков всего : {total_players}")
        print(f"  с memo-кодом  : {with_code}")
        if with_code == 0:
            problems.append("ни у одного игрока нет memo-кода — зачисление по коду невозможно")

        players = session.scalars(
            select(GamePlayer)
            .where(GamePlayer.deposit_memo_code.is_not(None))
            .order_by(GamePlayer.created_at.desc())
            .limit(5)
        ).all()
        if players:
            print("  последние коды:")
            for player in players:
                name = (
                    player.nickname
                    or player.telegram_username
                    or f"id {player.id[:8]}"
                )
                print(f"    {player.deposit_memo_code}  ← {name}")

        print("\n=== 3. Курсор поллера ===")
        cursor = session.get(TonPollCursor, CURSOR_ID)
        if cursor is None:
            print("  курсора нет — поллер ещё не сделал ни одного цикла")
            problems.append("курсор не создан: поллер не работал или не доходил до записи")
        else:
            print(f"  last_lt   : {cursor.last_lt}")
            print(f"  last_hash : {cursor.last_hash or '—'}")
            updated = getattr(cursor, "updated_at", None)
            print(f"  обновлён  : {updated or '—'}")
            if not cursor.last_lt:
                print("  ВНИМАНИЕ: last_lt = 0 — поллер не сдвинулся ни на одну транзакцию")

        print("\n=== 4. Входящие переводы ===")
        total_deposits = session.scalar(select(func.count()).select_from(JettonDeposit)) or 0
        print(f"  всего записей : {total_deposits}")
        if total_deposits == 0:
            print("  переводов пока нет")

        rows = session.scalars(
            select(JettonDeposit)
            .order_by(JettonDeposit.created_at.desc())
            .limit(args.limit)
        ).all()
        for deposit in rows:
            print("")
            print(f"  --- {deposit.id[:12]}… ---")
            print(f"    сумма       : {_nano_to_root(deposit.amount_nano)} ROOT")
            print(f"    статус      : {deposit.status}")
            print(f"    игрок       : {deposit.player_id or 'не сопоставлен'}")
            print(f"    от          : {deposit.from_address}")
            print(f"    кому        : {deposit.to_address}")
            print(f"    мастер      : {deposit.jetton_master}")
            print(f"    lt          : {deposit.lt}")
            print(f"    подтверждён : {deposit.confirmed_at or '—'}")

            payload = deposit.raw_payload or {}
            memo = payload.get("memo") or payload.get("comment")
            reason = payload.get("reason") or payload.get("reject_reason")
            if memo:
                print(f"    код из tx   : {memo}")
            else:
                print("    код из tx   : НЕ НАЙДЕН в payload")
            if reason:
                print(f"    причина     : {reason}")

            if not memo and deposit.status == "pending":
                problems.append(
                    f"перевод {deposit.id[:8]}… в pending без кода — "
                    "смотрите forward_payload: возможно, кошелёк не перенёс текст"
                )
            if deposit.status != "confirmed":
                dump = json.dumps(payload, ensure_ascii=False)
                print(f"    payload     : {dump[:400]}")

        print("\n=== Итог ===")
        if problems:
            for problem in problems:
                print(f"  ПРОБЛЕМА: {problem}")
            return 1
        print("  блокирующих проблем нет")
        return 0
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())