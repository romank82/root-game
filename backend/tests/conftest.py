"""Общие фикстуры backend-тестов.

Rate limiter в тестах включён (иначе лимиты не проверяются), но все запросы
TestClient'а приходят с одного адреса ("testclient"), поэтому счётчики
живут в общем бакете. Сбрасываем их перед каждым тестом, иначе тесты
начинают получать 429 друг от друга.
"""

from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _reset_rate_limiter():
    from app.rate_limit import limiter

    limiter.reset()
    yield
    limiter.reset()
