"""Периодическая очистка торговли: просроченные резервы и заявки.

Зачем отдельный процесс: замороженный ROOT нельзя возвращать «когда игрок
зайдёт». Если покупатель закрыл вкладку, а продавец удалил приложение, заявка
не истечёт никогда, и ROOT останется в эскроу навсегда. Поэтому нужен
независимый от чьего-либо визита обход.

Запуск: systemd-таймер deploy/root-game-trade-expiry.timer (каждые 5 минут).
Ручной запуск: python -m app.trade_expiry

Идемпотентность: expire_stale берёт строки с FOR UPDATE и меняет только те,
что всё ещё в нужном статусе, поэтому параллельный запуск (таймер + ручной)
не сделает двойного возврата.
"""
from __future__ import annotations

import logging

from app.trade_service import expire_stale

logger = logging.getLogger(__name__)


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    result = expire_stale()
    released = result["releasedReserves"]
    expired = result["expiredOffers"]
    if released or expired:
        logger.info(
            "Торговля: снято резервов %s, возвращено ROOT по истёкшим заявкам %s",
            released,
            expired,
        )
    else:
        logger.info("Торговля: просроченного нет.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())