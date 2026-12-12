"""Настройка Telegram-бота: вебхук, команды, кнопка меню.

Запуск на сервере (вызывается автоматически из deploy/deploy.sh):

    venv/bin/python -m scripts.setup_telegram_bot

Что делает:

  1. читает TELEGRAM_BOT_TOKEN и TELEGRAM_WEBHOOK_SECRET из backend/.env;
  2. определяет публичный адрес — SITE_URL или https://himeraprotocol.pro;
  3. ставит вебхук /webhook/telegram с секретным заголовком;
  4. регистрирует команды из BOT_COMMANDS (start, invite, help, settings,
     language, support, stop);
  5. ставит кнопку меню, открывающую игру.

Идемпотентно: повторный запуск безопасен, Telegram просто перезапишет
настройки теми же значениями. Секреты не печатаются.

Почему скрипт, а не ручные действия в @BotFather: правило проекта — вся
подготовка лежит в репозитории и применяется деплоем. Вебхук без этого
скрипта пришлось бы ставить руками после каждого переезда.
"""

from __future__ import annotations

import sys

from app.config import settings
from app.telegram_bot import (
    BOT_COMMANDS,
    GAME_URL,
    bot_is_configured,
    call_bot_api,
    register_commands,
    register_menu_button,
    register_webhook,
)

DEFAULT_PUBLIC_URL = "https://himeraprotocol.pro"


def _mask(value: str) -> str:
    """Безопасное представление секрета для вывода: длина, не значение."""
    if not value:
        return "НЕ ЗАДАН"
    return f"задан ({len(value)} симв.)"


def main() -> int:
    token = (settings.telegram_bot_token or "").strip()
    if not token:
        print("ОШИБКА: TELEGRAM_BOT_TOKEN не задан в backend/.env")
        print("  Бот не настроен. Задайте токен и повторите.")
        return 1

    if not bot_is_configured():
        print("ОШИБКА: бот не сконфигурирован")
        return 1

    public_url = (settings.site_url or DEFAULT_PUBLIC_URL).strip()
    secret = (settings.telegram_webhook_secret or "").strip()

    print("=== настройка Telegram-бота ===")
    print(f"  публичный адрес : {public_url}")
    print(f"  webhook secret  : {_mask(secret)}")
    print(f"  адрес игры      : {GAME_URL}")
    print()

    # 1. Кто мы: проверяем токен до установки вебхука. Если токен битый,
    #    getMe вернёт ошибку — понятнее, чем «setWebhook failed».
    try:
        me = call_bot_api("getMe")
    except Exception as error:  # noqa: BLE001 — показываем причину и выходим
        print(f"ОШИБКА: токен не принят Telegram: {error}")
        return 1
    username = (me or {}).get("username")
    print(f"  бот             : @{username}")

    # 2. Вебхук.
    try:
        register_webhook(public_url, secret)
        print(f"  вебхук          : {public_url.rstrip('/')}/webhook/telegram — установлен")
    except Exception as error:  # noqa: BLE001
        print(f"ОШИБКА установки вебхука: {error}")
        return 1

    # 3. Команды. Список печатаем из того же источника, что отправляем:
    #    хардкод в сообщении отставал от реального набора.
    try:
        register_commands()
        listed = " ".join(
            f"/{item['command']}" for item in BOT_COMMANDS
        )
        print(f"  команды         : {listed} — установлены")
    except Exception as error:  # noqa: BLE001
        # Не критично: бот отвечает и без меню команд.
        print(f"ВНИМАНИЕ: команды не установлены: {error}")

    # 4. Кнопка меню.
    try:
        register_menu_button()
        print("  кнопка меню     : открывает игру")
    except Exception as error:  # noqa: BLE001
        print(f"ВНИМАНИЕ: кнопка меню не установлена: {error}")

    # 5. Проверка: что реально стоит на стороне Telegram.
    try:
        info = call_bot_api("getWebhookInfo")
    except Exception as error:  # noqa: BLE001
        print(f"ВНИМАНИЕ: не удалось прочитать состояние вебхука: {error}")
        return 0

    url = (info or {}).get("url") or ""
    pending = (info or {}).get("pending_update_count", 0)
    last_error = (info or {}).get("last_error_message")
    print()
    print("=== состояние на стороне Telegram ===")
    print(f"  url             : {url or '(не задан)'}")
    print(f"  в очереди       : {pending}")
    if last_error:
        print(f"  последняя ошибка: {last_error}")
    if not url:
        print("ВНИМАНИЕ: вебхук не установлен — бот не будет получать сообщения.")
        return 1
    print()
    print("Бот настроен.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
