"""Уведомления Telegram-бота о событиях игры.

Что уведомляем: выплата ROOT и завершённая сделка. Это события, где игрок
ждёт результат и не сидит в приложении — сообщение в чат экономит ему
проверку вручную.

Три принципа, которые определили устройство модуля:

1. **Уведомление не ломает бизнес-операцию.** Выплата считается успешной,
   даже если сообщение не дошло: ошибки Bot API только логируются.
2. **HTTP не выполняется внутри транзакции.** Отправка идёт после коммита,
   в отдельной короткой сессии: иначе сетевой вызов на 10 секунд держал бы
   строки под блокировкой, а на денежных путях это недопустимо. Поэтому
   каждая функция сначала читает `chat_id` и язык, закрывает сессию и
   только потом отправляет.
3. **Уважается согласие.** `/stop` отключает уведомления, `/start`
   включает. Состояние — в `telegram_bot_chats`.

Суммы форматируются из nanoROOT: ROOT дробный (1 ROOT = 10^8 nano), и
«0 ROOT» вместо «0.5 ROOT» выглядел бы ошибкой.
"""

from __future__ import annotations

import logging

from sqlalchemy import select

from app.db import SessionLocal
from app.models import TelegramBotChat
from app.telegram_bot import normalize_language, send_message, text

logger = logging.getLogger(__name__)

NANO_PER_ROOT = 100_000_000


def format_root(amount_nano: int | None, fallback_root: int | None = None) -> str:
    """Сумма ROOT для сообщения: 1.5 ROOT, 100 ROOT, 0.00000001 ROOT.

    Источник истины — nano; fallback_root нужен для исторических записей,
    где nano ещё не заполнен.
    """
    if amount_nano is None:
        if fallback_root is None:
            return "0"
        return str(fallback_root)

    if amount_nano % NANO_PER_ROOT == 0:
        return str(amount_nano // NANO_PER_ROOT)

    whole = amount_nano // NANO_PER_ROOT
    fraction = f"{amount_nano % NANO_PER_ROOT:08d}".rstrip("0")
    return f"{whole}.{fraction}" if fraction else str(whole)


def _chat_for_player(session, player_id: str) -> TelegramBotChat | None:
    """Чат игрока, если он писал боту и не отключил уведомления."""
    return session.scalar(
        select(TelegramBotChat)
        .where(
            TelegramBotChat.player_id == player_id,
            TelegramBotChat.notifications_enabled.is_(True),
        )
        .order_by(TelegramBotChat.last_seen_at.desc())
        .limit(1)
    )


def _deliver(player_id: str, key: str, **kwargs: object) -> bool:
    """Прочитать чат, закрыть сессию, отправить сообщение.

    True — отправлено (или попытка сделана). False — у игрока нет чата с
    включёнными уведомлениями.

    Вызывать ПОСЛЕ коммита бизнес-транзакции: функция открывает свою сессию
    и делает сетевой вызов уже вне блокировок.
    """
    chat_id: int | None = None
    language = "ru"

    try:
        with SessionLocal.begin() as session:
            chat = _chat_for_player(session, player_id)
            if chat is None:
                return False
            chat_id = chat.chat_id
            language = normalize_language(chat.language)
    except Exception as error:  # noqa: BLE001 — уведомление не критично
        logger.warning("Не удалось прочитать чат игрока для уведомления: %s", error)
        return False

    if chat_id is None:
        return False

    body = text(language, key, **kwargs)
    try:
        send_message(chat_id, body, language=language)
    except Exception as error:  # noqa: BLE001 — уведомление не критично
        # send_message уже гасит ошибки Bot API; здесь страховка от всего
        # остального. Вызывающий код (выплата, сделка) уже закоммитил
        # операцию и не должен узнать о проблеме доставки исключением.
        logger.warning("Уведомление не отправлено (chat_id=%s): %s", chat_id, error)
        return False
    return True


def notify_withdrawal_sent(
    player_id: str,
    *,
    amount_nano: int | None,
    amount_root: int | None = None,
) -> bool:
    """Выплата ушла в сеть."""
    return _deliver(
        player_id,
        "notification_withdrawal_sent",
        amount=format_root(amount_nano, amount_root),
    )


def notify_withdrawal_failed(
    player_id: str,
    *,
    amount_nano: int | None,
    amount_root: int | None = None,
) -> bool:
    """Выплата не прошла, ROOT вернулись на баланс."""
    return _deliver(
        player_id,
        "notification_withdrawal_failed",
        amount=format_root(amount_nano, amount_root),
    )


def notify_admins_new_ticket(
    *,
    number: str,
    category_title: str,
    player_name: str,
    body: str,
) -> int:
    """Сообщить админам о новом обращении. Возвращает число доставок.

    Зачем: раздел «Поддержка» требует, чтобы админ сам зашёл в панель.
    Игрок пишет и ждёт, а админ может не заглядывать сутками.

    Читаем chat_id админов в короткой сессии и закрываем её до отправки:
    сетевой вызов не должен держать транзакцию.

    Ошибка доставки одному админу не мешает остальным, и никогда не
    пробрасывается наружу: обращение уже сохранено.
    """
    from app.support_service import admin_notification_chat_ids

    try:
        with SessionLocal.begin() as session:
            chat_ids = admin_notification_chat_ids(session)
    except Exception as error:  # noqa: BLE001 — уведомление не критично
        logger.warning("Не удалось прочитать чаты админов: %s", error)
        return 0

    if not chat_ids:
        # Никто не подключил уведомления — это нормальное состояние,
        # а не ошибка: раздел работает и без них.
        return 0

    delivered = 0
    for chat_id in chat_ids:
        try:
            send_message(
                chat_id,
                text(
                    "ru",
                    "admin_new_ticket",
                    number=number,
                    player=player_name,
                    category=category_title,
                    body=body,
                ),
                language="ru",
            )
            delivered += 1
        except Exception as error:  # noqa: BLE001 — один чат не должен ломать остальные
            logger.warning(
                "Уведомление админу не отправлено (chat_id=%s): %s",
                chat_id,
                error,
            )
    return delivered


def notify_support_reply(
    player_id: str,
    *,
    ticket_number: str,
    body: str,
) -> bool:
    """Ответ админа в тикете — приходит игроку в чат.

    Без этого тикет бесполезен: игрок не сидит в админке и не узнает, что
    ему ответили. Тело ответа экранируется внутри text().
    """
    return _deliver(
        player_id,
        "support_reply",
        number=ticket_number,
        body=body,
    )


def notify_deposit_credited(
    player_id: str,
    *,
    amount_nano: int | None,
    balance_nano: int | None = None,
) -> bool:
    """Пополнение зачислено: игрок ждал подтверждения перевода TON.

    Сумма и баланс — из nanoROOT, чтобы дробные значения не округлялись
    вниз до нуля.
    """
    return _deliver(
        player_id,
        "notification_deposit_credited",
        amount=format_root(amount_nano),
        balance=format_root(balance_nano),
    )


def notify_trade_completed(
    seller_id: str,
    *,
    amount_nano: int | None,
    price_nano: int | None,
) -> bool:
    """Сделка завершена: продавец получил TON."""
    return _deliver(
        seller_id,
        "notification_trade_completed",
        amount=format_root(amount_nano),
        price=format_root(price_nano),
    )
