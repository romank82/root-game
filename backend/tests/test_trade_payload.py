"""Payload для TON Connect: кошелёк и сервер должны понимать одно и то же.

Кнопка «Оплатить кошельком» подставляет в кошелёк готовое тело сообщения.
Если формат разойдётся с тем, что читает проверка платежа, покупатель
заплатит, а сервер не найдёт код в комментарии — деньги уйдут продавцу,
ROOT не зачислятся.

Проверяем: build_comment_payload создаёт BOC, который _comment_from_body
разбирает обратно в тот же код.
"""
from __future__ import annotations

import unittest

from app.trade_payment import _comment_from_body
from app.trade_service import build_comment_payload


class TradePayloadTests(unittest.TestCase):
    def test_payload_round_trip(self) -> None:
        code = "YEU6V3VSCZWH"
        payload = build_comment_payload(code)
        self.assertTrue(payload)
        # Сервер обязан прочитать из payload ровно код заявки.
        self.assertEqual(_comment_from_body(payload), code)

    def test_payload_is_valid_base64_boc(self) -> None:
        import base64

        payload = build_comment_payload("A7K3M9Q2XW4B")
        raw = base64.b64decode(payload, validate=True)
        # BOC начинается с сигнатуры b5ee9c72 (стандарт TON).
        self.assertTrue(raw.startswith(bytes.fromhex("b5ee9c72")))

    def test_different_codes_differ(self) -> None:
        self.assertNotEqual(
            build_comment_payload("AAAAAAAAAAAA"),
            build_comment_payload("BBBBBBBBBBBB"),
        )


if __name__ == "__main__":
    unittest.main()