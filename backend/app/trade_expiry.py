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


def _check_database() -> None:
    """Не дать обходу отработать по пустой SQLite вместо PostgreSQL.

    История: юнит читал не тот .env, DATABASE_URL не задавался, и обход
    молча шёл по sqlite:///backend/chimera.db. Просроченные резервы не
    снимались, ROOT висел в эскроу, а сервис завершался с кодом 0 — то есть
    выглядел рабочим.

    Поэтому: в production SQLite запрещён. Лучше упасть громко.
    """
    from app.config import settings

    url = (settings.database_url or "").strip()
    if not url:
        logger.error("Торговля: DATABASE_URL пуст — обход не запускаю.")
        raise SystemExit(1)

    is_sqlite = url.startswith("sqlite")
    if is_sqlite and settings.app_env == "production":
        logger.error(
            "Торговля: в production подключена SQLite (%s). "
            "Проверьте EnvironmentFile юнита и DATABASE_URL в backend/.env.",
            url,
        )
        raise SystemExit(1)

    # В лог — только схему и тип базы: URL содержит пароль.
    scheme = url.split("://", 1)[0]
    logger.info("Торговля: база %s, окружение %s", scheme, settings.app_env)

    # Таблица должна быть доступна. Без этой проверки неправильная база
    # даёт трассировку «no such table: trade_offers», по которой не понять,
    # миграции не применены или подключён не тот файл.
    from sqlalchemy import func, select

    from app.db import SessionLocal
    from app.models import TradeOffer

    try:
        with SessionLocal() as session:
            session.scalar(select(func.count(TradeOffer.id)))
    except Exception as error:  # noqa: BLE001 — нужен любой сбой доступа
        logger.error(
            "Торговля: база %s недоступна или без таблиц (%s). "
            "Проверьте: 1) EnvironmentFile юнита указывает на "
            "/opt/root-game/backend/.env; 2) в нём есть DATABASE_URL; "
            "3) миграции применены (alembic upgrade head).",
            scheme,
            type(error).__name__,
        )
        raise SystemExit(1) from error


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    _check_database()
    try:
        result = expire_stale()
    except Exception as error:  # noqa: BLE001 — обход не должен падать молча
        logger.error(
            "Торговля: обход не выполнен (%s: %s)",
            type(error).__name__,
            error,
        )
        return 1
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