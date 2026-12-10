"""Telegram Login Widget: проверка подписи и срока.

Алгоритм у Login Widget ДРУГОЙ, чем у Mini App initData, и перепутать их
означает либо не пускать никого, либо пускать подделки. Поэтому проверяем
явно: правильная подпись проходит, изменённое поле — нет.

Тест строит подпись тем же способом, что документирован Telegram:
  secret = SHA256(bot_token)
  hash   = HMAC_SHA256(secret, data_check_string)
где data_check_string — отсортированные «key=value» через \\n без hash.
"""
from __future__ import annotations

import hashlib
import hmac
import time
import unittest

from app.telegram_auth import TelegramAuthError, verify_login_widget

BOT_TOKEN = "123456:TEST-TOKEN-for-unit-tests-only"


def _sign(payload: dict[str, str], bot_token: str = BOT_TOKEN) -> str:
    """Подписать payload так, как это делает Telegram Login Widget."""
    data_check_string = "\n".join(
        f"{key}={payload[key]}" for key in sorted(payload)
    )
    secret = hashlib.sha256(bot_token.encode("utf-8")).digest()
    return hmac.new(
        secret, data_check_string.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def _payload(**overrides) -> dict[str, str]:
    base = {
        "id": "987654321",
        "first_name": "Роман",
        "last_name": "Тест",
        "username": "roman_test",
        "photo_url": "https://t.me/i/userpic/320/test.jpg",
        "auth_date": str(int(time.time())),
    }
    base.update(overrides)
    return base


class LoginWidgetTests(unittest.TestCase):
    def test_valid_signature_accepted(self) -> None:
        payload = _payload()
        payload["hash"] = _sign(payload)
        user = verify_login_widget(payload, BOT_TOKEN, 86400)
        self.assertEqual(user.telegram_id, "987654321")
        self.assertEqual(user.first_name, "Роман")
        self.assertEqual(user.username, "roman_test")
        self.assertIsNone(user.start_param)

    def test_tampered_field_rejected(self) -> None:
        """Изменение любого поля после подписи ломает hash."""
        payload = _payload()
        payload["hash"] = _sign(payload)
        payload["id"] = "111111111"
        with self.assertRaises(TelegramAuthError):
            verify_login_widget(payload, BOT_TOKEN, 86400)

    def test_wrong_bot_token_rejected(self) -> None:
        payload = _payload()
        payload["hash"] = _sign(payload)
        with self.assertRaises(TelegramAuthError):
            verify_login_widget(payload, "999:OTHER-TOKEN", 86400)

    def test_missing_hash_rejected(self) -> None:
        with self.assertRaises(TelegramAuthError):
            verify_login_widget(_payload(), BOT_TOKEN, 86400)

    def test_expired_auth_date_rejected(self) -> None:
        payload = _payload(auth_date=str(int(time.time()) - 90000))
        payload["hash"] = _sign(payload)
        with self.assertRaises(TelegramAuthError):
            verify_login_widget(payload, BOT_TOKEN, 86400)

    def test_mini_app_algorithm_does_not_verify(self) -> None:
        """Подпись по алгоритму Mini App НЕ должна подходить к виджету.

        Это и есть та ошибка, от которой защищает отдельная функция.
        """
        payload = _payload()
        data_check_string = "\n".join(
            f"{key}={payload[key]}" for key in sorted(payload)
        )
        secret = hmac.new(
            b"WebAppData", BOT_TOKEN.encode("utf-8"), hashlib.sha256
        ).digest()
        payload["hash"] = hmac.new(
            secret, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        with self.assertRaises(TelegramAuthError):
            verify_login_widget(payload, BOT_TOKEN, 86400)

    def test_empty_bot_token_is_service_error(self) -> None:
        payload = _payload()
        payload["hash"] = _sign(payload)
        with self.assertRaises(TelegramAuthError) as ctx:
            verify_login_widget(payload, "", 86400)
        self.assertEqual(ctx.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()