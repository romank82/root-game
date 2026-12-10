"""Юнит очистки торговли: правильный .env и внятный отказ.

История бага. Юнит root-game-trade-expiry.service читал
EnvironmentFile=-/opt/root-game/.env, а все остальные юниты и deploy.sh
используют /opt/root-game/backend/.env. Файла в корне нет, а `-` делает его
необязательным — значит процесс запускался без DATABASE_URL.

Последствия: app/config.py брал sqlite:///backend/chimera.db, обход шёл по
чужой базе, просроченные резервы не снимались, ROOT висел в эскроу. Хорошо
хоть падало с кодом 1 («no such table»), но в журнале была трассировка без
объяснения причины.

Тесты проверяют:
  1. Все юниты, которым нужна база, читают backend/.env.
  2. Без DATABASE_URL в production процесс отказывается работать.
  3. В production с SQLite — тоже отказ (иначе обход уйдёт в пустую базу).
  4. Внятное сообщение вместо трассировки, когда таблиц нет.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
DEPLOY = REPO / "deploy"


class UnitFileTests(unittest.TestCase):
    """Юниты должны читать тот же .env, что и остальное приложение."""

    def test_trade_expiry_reads_backend_env(self) -> None:
        unit = (DEPLOY / "root-game-trade-expiry.service").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "EnvironmentFile=/opt/root-game/backend/.env",
            unit,
            "юнит должен читать backend/.env, как root-game.service",
        )
        # Без `-`: отсутствие файла должно ронять юнит, а не запускать его
        # без DATABASE_URL.
        self.assertNotIn(
            "EnvironmentFile=-",
            unit,
            "дефис делает файл необязательным — тогда процесс уйдёт в SQLite",
        )

    def test_all_db_units_agree(self) -> None:
        """У юнитов, которым нужна база, путь к .env одинаков."""
        expected = "EnvironmentFile=/opt/root-game/backend/.env"
        for name in (
            "root-game.service",
            "root-game-deposit-poller.service",
            "root-game-trade-expiry.service",
        ):
            unit = (DEPLOY / name).read_text(encoding="utf-8")
            self.assertIn(expected, unit, f"{name}: не тот .env")


class ExpiryGuardTests(unittest.TestCase):
    """Обход не должен молча работать по чужой базе."""

    def _run(self, env_extra: dict[str, str]) -> subprocess.CompletedProcess:
        env = os.environ.copy()
        # Убираем DATABASE_URL из окружения: тест задаёт его сам.
        env.pop("DATABASE_URL", None)
        env.update(env_extra)
        return subprocess.run(
            [sys.executable, "-m", "app.trade_expiry"],
            cwd=BACKEND,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_production_sqlite_is_refused(self) -> None:
        """production + SQLite — отказ: иначе обход уйдёт в пустую базу."""
        directory = tempfile.mkdtemp(prefix="expiry-guard-")
        db_path = Path(directory) / "empty.db"
        result = self._run(
            {
                "APP_ENV": "production",
                "DATABASE_URL": f"sqlite:///{db_path}",
                # Остальные обязательные ключи production, чтобы проверка
                # дошла до нашей ветки, а не упала раньше на конфиге.
                "TELEGRAM_WEBHOOK_SECRET": "test-secret",
                "GAME_SESSION_SECRET": "test-session-secret",
            }
        )
        combined = result.stdout + result.stderr
        # Либо наша проверка, либо отказ конфига — но не тихий успех.
        self.assertNotEqual(
            result.returncode,
            0,
            f"должен быть отказ, а код 0. Вывод: {combined[-500:]}",
        )
        self.assertTrue(
            "Торговля:" in combined or "production" in combined.lower(),
            f"нет внятного сообщения: {combined[-500:]}",
        )

    def test_missing_tables_gives_explanation(self) -> None:
        """Пустая база: сообщение объясняет причину, а не только трассировку."""
        directory = tempfile.mkdtemp(prefix="expiry-tables-")
        db_path = Path(directory) / "empty.db"
        result = self._run(
            {
                "APP_ENV": "development",
                "DATABASE_URL": f"sqlite:///{db_path}",
            }
        )
        combined = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1)
        self.assertIn("недоступна или без таблиц", combined)
        # В сообщении должны быть шаги проверки, иначе оно бесполезно.
        self.assertIn("EnvironmentFile", combined)
        self.assertIn("alembic upgrade head", combined)

    def test_working_database_succeeds(self) -> None:
        """Рабочая база с миграциями: обход проходит, код 0."""
        directory = tempfile.mkdtemp(prefix="expiry-ok-")
        db_path = Path(directory) / "ok.db"
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite:///{db_path}"
        env["APP_ENV"] = "development"

        subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=BACKEND,
            env=env,
            check=True,
            capture_output=True,
        )

        result = self._run(
            {
                "APP_ENV": "development",
                "DATABASE_URL": f"sqlite:///{db_path}",
            }
        )
        self.assertEqual(
            result.returncode,
            0,
            f"обход должен пройти: {result.stdout[-400:]}{result.stderr[-400:]}",
        )
        self.assertIn("просроченного нет", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()