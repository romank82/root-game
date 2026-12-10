"""Коды заявок для P2P-торговли ROOT.

Код — это то, что покупатель видит в ссылке: himeraprotocol.pro/trade/A7K3M9Q2XW4B.
Он же попадает в комментарий TON-перевода, поэтому требования к нему те же,
что к memo-кодам депозита:

  * алфавит без 0/O/1/I/L — их путают при вводе и перепечатке с экрана;
  * длина 12 — короткого кода мало: он попадает в публичную ссылку, и по
    нему нельзя перебирать чужие заявки;
  * сравнение — по нормализованной форме (верхний регистр, без пробелов и
    дефисов), чтобы «a7k3-m9q2» и «A7K3M9Q2» считались одним кодом.

Почему не UUID: UUID невозможно продиктовать голосом и легко перепутать
символы. Код должен читаться человеком — его диктуют в чате.
"""
from __future__ import annotations

import re
import secrets

from app.deposit_memo import MEMO_ALPHABET

# Длина кода заявки. 12 символов из 31-буквенного алфавита — это ~59 бит:
# перебрать чужие заявки нереально, а продиктовать можно.
TRADE_CODE_LENGTH = 12

# Всё, что не буква/цифра, при нормализации выбрасываем (пробелы, дефисы,
# подчёркивания — люди вставляют их для читаемости).
_NON_ALNUM = re.compile(r"[^0-9A-Za-z]")


def generate_trade_code() -> str:
    """Случайный код заявки (12 символов, алфавит memo-кодов)."""
    return "".join(
        secrets.choice(MEMO_ALPHABET) for _ in range(TRADE_CODE_LENGTH)
    )


def normalize_trade_code(value: str | None) -> str:
    """Привести код к канонической форме: верхний регистр, только буквы/цифры.

    Пустая строка -> "" (вызывающий сам решает, ошибка это или нет).
    """
    if not value:
        return ""
    return _NON_ALNUM.sub("", value).upper()


def is_valid_trade_code(value: str | None) -> bool:
    """Код корректной длины и из допустимого алфавита."""
    normalized = normalize_trade_code(value)
    if len(normalized) != TRADE_CODE_LENGTH:
        return False
    return all(char in MEMO_ALPHABET for char in normalized)


def trade_link(code: str, base_url: str = "https://himeraprotocol.pro") -> str:
    """Публичная ссылка на заявку."""
    return f"{base_url.rstrip('/')}/trade/{normalize_trade_code(code)}"