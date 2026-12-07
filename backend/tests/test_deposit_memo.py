"""Тесты memo-кода и разбора комментария из forward_payload.

Покрытие:
  1. формат кода: длина, алфавит без похожих символов, уникальность;
  2. нормализация комментария: регистр, пробелы, дефисы, мусор;
  3. извлечение кодов-кандидатов из произвольного текста;
  4. разбор forward_payload из тела internal_transfer (TEP-74):
     комментарий в ссылке, инлайн, без комментария, кириллица, бинарный.
"""
from __future__ import annotations

import unittest

from pytoniq_core import Address, begin_cell

from app.deposit_memo import (
    MEMO_ALPHABET,
    MEMO_CODE_LENGTH,
    extract_memo_candidates,
    generate_memo_code,
    normalize_memo_text,
)
from app.ton_service import _TonCenterProvider

OP = 0x178D4519
SENDER = Address("0:" + "b" * 64)
RESPONSE = Address("0:" + "c" * 64)


def _comment_cell(comment: str):
    builder = begin_cell().store_uint(0, 32)
    if len(comment.encode()) > 127:
        builder = builder.store_snake_string(comment)
    else:
        builder = builder.store_string(comment)
    return builder.end_cell()


def _head():
    """Первые поля internal_transfer (query_id, amount, from, response)."""
    return (
        begin_cell()
        .store_uint(OP, 32)
        .store_uint(7, 64)
        .store_coins(12345)
        .store_address(SENDER)
        .store_address(RESPONSE)
        .store_coins(1)  # forward_ton_amount
    )


def build_ref_body(comment: str):
    """forward_payload как ^Cell (так шлют Tonkeeper/Tonhub)."""
    return _head().store_bit(1).store_ref(_comment_cell(comment)).end_cell()


def build_inline_body(comment: str):
    """forward_payload инлайн (Either с битом 0)."""
    builder = _head().store_bit(0).store_uint(0, 32)
    if len(comment.encode()) > 127:
        builder = builder.store_snake_string(comment)
    else:
        builder = builder.store_string(comment)
    return builder.end_cell()


def build_no_payload_body():
    """forward_payload отсутствует (бит 0, пусто)."""
    return _head().store_bit(0).end_cell()


def parse_comment(body) -> str | None:
    """Вызвать боевой разборщик на теле сообщения."""
    parser = body.begin_parse()
    assert parser.load_uint(32) == OP
    parser.load_uint(64)
    parser.load_coins()
    parser.load_address()
    return _TonCenterProvider._extract_forward_comment(parser)


class MemoCodeTests(unittest.TestCase):
    def test_code_format(self) -> None:
        code = generate_memo_code()
        self.assertEqual(len(code), MEMO_CODE_LENGTH)
        self.assertTrue(set(code) <= set(MEMO_ALPHABET))

    def test_alphabet_has_no_confusable_characters(self) -> None:
        for character in "01OIL":
            self.assertNotIn(character, MEMO_ALPHABET)

    def test_codes_differ(self) -> None:
        codes = {generate_memo_code() for _ in range(200)}
        self.assertEqual(len(codes), 200)

    def test_normalize_text(self) -> None:
        self.assertEqual(normalize_memo_text("ch-7k4m2p"), "CH7K4M2P")
        # Нелатинские слова отбрасываются: код состоит только из латиницы и
        # цифр, поэтому «оплата» не должна попадать в кандидаты.
        self.assertEqual(normalize_memo_text(" оплата 7K4M2P "), "7K4M2P")
        self.assertEqual(normalize_memo_text(None), "")
        self.assertEqual(normalize_memo_text(""), "")

    def test_candidates_from_plain_code(self) -> None:
        self.assertEqual(extract_memo_candidates("CH7K4M2P"), ["CH7K4M2P"])

    def test_candidates_from_text_with_prefix(self) -> None:
        candidates = extract_memo_candidates("оплата CH7K4M2P")
        self.assertIn("CH7K4M2P", candidates)

    def test_no_candidates_for_short_text(self) -> None:
        self.assertEqual(extract_memo_candidates("abc"), [])
        self.assertEqual(extract_memo_candidates(None), [])


class ForwardPayloadCommentTests(unittest.TestCase):
    def test_comment_in_ref(self) -> None:
        self.assertEqual(parse_comment(build_ref_body("CH7K4M2P")), "CH7K4M2P")

    def test_comment_inline(self) -> None:
        self.assertEqual(parse_comment(build_inline_body("CH7K4M2P")), "CH7K4M2P")

    def test_no_payload(self) -> None:
        self.assertIsNone(parse_comment(build_no_payload_body()))

    def test_cyrillic_comment(self) -> None:
        self.assertEqual(parse_comment(build_ref_body("привет")), "привет")

    def test_long_comment_snake(self) -> None:
        text = "A" * 200
        self.assertEqual(parse_comment(build_ref_body(text)), text)

    def test_binary_comment_ignored(self) -> None:
        """0xff — бинарный комментарий (идентификатор платежа), не текст."""
        payload = begin_cell().store_uint(0xFF, 8).end_cell()
        body = _head().store_bit(1).store_ref(payload).end_cell()
        self.assertIsNone(parse_comment(body))

    def test_empty_comment_is_none(self) -> None:
        """Комментарий из одних пробелов не считается кодом."""
        self.assertIsNone(parse_comment(build_ref_body("   ")))


if __name__ == "__main__":
    unittest.main()
