"""Регрессия: лимиты запросов должны реально применяться.

Инцидент (P0): декораторы стояли в неверном порядке —

    @limiter.limit("5/minute")     <- применяется ПОСЛЕ регистрации маршрута
    @app.post("/api/v1/auth/telegram")
    def handler(...)

Декораторы применяются снизу вверх, поэтому `@app.post` сначала регистрировал
в FastAPI «сырую» функцию, а `@limiter.limit` оборачивал её уже после
регистрации. В итоге маршрут выполнялся без обёртки slowapi: лимиты не
работали НИ НА ОДНОМ из 75 защищённых эндпоинтов (ни одного 429).

Тесты закрывают:
1. структурно — каждый эндпоинт с `@limiter.limit` зарегистрирован в FastAPI
   именно с обёрткой slowapi;
2. поведенчески — при превышении лимита возвращается 429.
"""

from __future__ import annotations

import ast
import glob
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
os.environ.setdefault("APP_ENV", "test")

ROUTE_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "api_route", "route"}


def _decorator_name(node: ast.AST) -> str | None:
    call = node.func if isinstance(node, ast.Call) else node
    if not isinstance(call, ast.Attribute):
        return None
    if isinstance(call.value, ast.Name):
        return f"{call.value.id}.{call.attr}"
    if isinstance(call.value, ast.Attribute):
        return f"{call.value.attr}.{call.attr}"
    return None


class RateLimitRegressionTests(unittest.TestCase):
    """Лимиты slowapi должны быть включены и работать."""

    @classmethod
    def setUpClass(cls) -> None:
        tmp = tempfile.mkdtemp(prefix="rate-limit-")
        db_path = Path(tmp) / "test.db"
        os.environ["DATABASE_URL"] = f"sqlite:///{db_path}"
        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND,
            env=os.environ.copy(),
            check=True,
            capture_output=True,
        )

        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        import app.db as db_module

        engine = create_engine(f"sqlite:///{db_path}")
        Session = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
        db_module.engine = engine
        db_module.SessionLocal = Session
        cls._session = Session

    def test_every_limited_endpoint_is_registered_with_slowapi_wrapper(self) -> None:
        """Регрессия: маршрут должен регистрировать ОБЁРНУЮ функцию slowapi.

        При неверном порядке декораторов маршрут получает «сырую» функцию,
        у которой нет атрибута `__wrapped__` — признака обёртки slowapi.
        """
        from app.main import app

        # 1. Сколько эндпоинтов помечено `@limiter.limit` в исходниках.
        limited = 0
        for path in sorted(glob.glob(str(BACKEND / "app" / "**" / "*.py"), recursive=True)):
            source = Path(path).read_text(encoding="utf-8")
            if "limiter.limit" not in source:
                continue
            for node in ast.walk(ast.parse(source)):
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    continue
                if any(
                    _decorator_name(d) == "limiter.limit" for d in node.decorator_list
                ):
                    limited += 1
        self.assertGreater(limited, 0, "в коде нет ни одного @limiter.limit")

        # 2. Сколько маршрутов реально зарегистрировано с обёрткой slowapi.
        wrapped = [
            route
            for route in app.routes
            if getattr(route, "endpoint", None) is not None
            and hasattr(route.endpoint, "__wrapped__")
        ]
        self.assertEqual(
            len(wrapped),
            limited,
            "число обёрнутых slowapi маршрутов не совпадает с числом "
            "@limiter.limit: порядок декораторов инвертирован (лимиты не работают)",
        )

    def test_limiter_is_wired_into_the_app(self) -> None:
        """`app.state.limiter` и SlowAPIMiddleware должны быть на месте."""
        from app.main import app

        self.assertIsNotNone(getattr(app.state, "limiter", None))
        self.assertTrue(
            any("SlowAPI" in m.cls.__name__ for m in app.user_middleware),
            "SlowAPIMiddleware не подключён: default_limits не применяются",
        )

    def test_rate_limit_returns_429(self) -> None:
        """Поведенческая проверка: при превышении лимита — 429."""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.rate_limit import limiter

        limiter.reset()
        client = TestClient(app)

        # /api/v1/auth/telegram — 5/minute. init_data заведомо невалиден,
        # поэтому обработчик отвечает 401 (до БД не доходит), но СЧИТАЕТСЯ
        # лимитером — это и нужно для проверки.
        codes = []
        for _ in range(7):
            response = client.post(
                "/api/v1/auth/telegram", json={"init_data": "not-a-valid-init-data"}
            )
            codes.append(response.status_code)

        self.assertIn(
            429,
            codes,
            f"ожидался 429 при превышении лимита 5/minute, получено {codes}",
        )
        # Первые пять запросов лимит не превышают.
        self.assertEqual(codes[:5], [401] * 5)
        limiter.reset()


if __name__ == "__main__":
    unittest.main()
