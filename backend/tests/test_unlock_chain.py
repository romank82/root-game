"""Регрессия: цепочка миссий не должна запирать игрока после провала.

Инцидент: разблокировка следующей миссии смотрела только на
status == "completed". Провал одноразовой миссии переводит её в expired,
поэтому все следующие миссии оставались locked навсегда — игрок не мог
продолжить сюжет, и починить это можно было только вручную из админки.

Правило теперь:

  * unlock_condition == "after_any_outcome" (по умолчанию) — цепочка
    открывается любым окончательным исходом: успех, провал без повтора,
    отмена админом. Награды за провал теряются, путь продолжается;
  * unlock_condition == "after_completed" — только успех (жёсткий режим);
  * многоразовая миссия (reentry_cooldown_seconds > 0) после провала НЕ
    считается завершённой: игрок обязан её пройти, иначе можно было бы
    пропустить её, провалив один раз.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import Base
from app.mission_engine import (
    _build_bootstrap,
    _mission_finished,
    _synchronize_player_missions,
)
from app.models import GamePlayer, Mission, PlayerMission


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _mission(
    mission_id: str,
    *,
    sort_order: int,
    unlock_after: str | None = None,
    condition: str = "after_any_outcome",
    cooldown: int = 0,
    title: str | None = None,
) -> Mission:
    now = _now()
    return Mission(
        id=mission_id,
        season_id="season-1",
        slug=mission_id.lower(),
        mission_type="solo",
        mission_category="solo",
        mission_layer="story",
        title=title or mission_id,
        description="d",
        content={},
        validation_config={},
        status="published",
        sort_order=sort_order,
        reentry_cooldown_seconds=cooldown,
        unlock_after_mission_id=unlock_after,
        unlock_condition=condition,
        created_at=now,
        updated_at=now,
    )


class UnlockChainTests(unittest.TestCase):
    """Провал не запирает цепочку, жёсткий режим сохраняется."""

    def setUp(self) -> None:
        self.engine = create_engine("sqlite://")
        Base.metadata.create_all(self.engine)
        # Фабрика сессий, привязанная к тестовому движку: sessionmaker
        # возвращает Session, у которого есть .begin() как контекст.
        self.Session = sessionmaker(
            bind=self.engine, autoflush=False, expire_on_commit=False
        )

    def _seed(self, *missions: Mission) -> None:
        with self.Session.begin() as session:
            session.add(
                GamePlayer(
                    id="player-1",
                    display_name="Player",
                    auth_provider="demo",
                    external_id="player-1",
                    status="active",
                )
            )
            session.add_all(missions)

    def _seed_policy(self, mission_id: str, repeatability_policy: str) -> None:
        from app.geo_team_runtime_models import MissionRuntimePolicy

        with self.Session.begin() as session:
            session.add(
                MissionRuntimePolicy(
                    id=f"policy-{mission_id}",
                    mission_id=mission_id,
                    version=1,
                    status="published",
                    entry_root_atomic=0,
                    max_attempts=3,
                    repeatability_policy=repeatability_policy,
                    required_items_json={"schemaVersion": 1, "items": []},
                    challenge_policy_json={},
                    reward_policy_json={},
                    fallback_policy_json=None,
                    feature_flags_json={},
                )
            )

    def _statuses(self) -> dict[str, str]:
        with self.Session.begin() as session:
            _synchronize_player_missions(session, "player-1")
            rows = session.scalars(
                select(PlayerMission).where(
                    PlayerMission.player_id == "player-1"
                )
            ).all()
            return {row.mission_id: row.status for row in rows}

    def _set(self, mission_id: str, **fields) -> None:
        with self.Session.begin() as session:
            row = session.scalar(
                select(PlayerMission).where(
                    PlayerMission.player_id == "player-1",
                    PlayerMission.mission_id == mission_id,
                )
            )
            for key, value in fields.items():
                setattr(row, key, value)

    # ------------------------------------------------------------------
    # 1. Главный кейс: провал одноразовой миссии открывает следующую.
    # ------------------------------------------------------------------
    def test_failed_one_time_mission_unlocks_next(self) -> None:
        self._seed(
            _mission("m-a", sort_order=1),
            _mission("m-b", sort_order=2, unlock_after="m-a"),
        )
        self.assertEqual(self._statuses()["m-b"], "locked")

        self._set("m-a", status="expired", attempt_count=3,
                  available_again_at=None)

        self.assertEqual(self._statuses()["m-b"], "available")

    # ------------------------------------------------------------------
    # 2. Отмена администратором тоже открывает следующую.
    # ------------------------------------------------------------------
    def test_cancelled_mission_unlocks_next(self) -> None:
        self._seed(
            _mission("m-a", sort_order=1),
            _mission("m-b", sort_order=2, unlock_after="m-a"),
        )
        self._statuses()
        self._set("m-a", status="cancelled")

        self.assertEqual(self._statuses()["m-b"], "available")

    # ------------------------------------------------------------------
    # 3. Успех по-прежнему открывает (не сломали базовый сценарий).
    # ------------------------------------------------------------------
    def test_completed_mission_unlocks_next(self) -> None:
        self._seed(
            _mission("m-a", sort_order=1),
            _mission("m-b", sort_order=2, unlock_after="m-a"),
        )
        self._statuses()
        self._set("m-a", status="completed")

        self.assertEqual(self._statuses()["m-b"], "available")

    # ------------------------------------------------------------------
    # 4. Жёсткий режим: after_completed при провале НЕ открывает.
    # ------------------------------------------------------------------
    def test_after_completed_keeps_chain_locked_on_failure(self) -> None:
        self._seed(
            _mission("m-a", sort_order=1),
            _mission(
                "m-b",
                sort_order=2,
                unlock_after="m-a",
                condition="after_completed",
            ),
        )
        self._statuses()
        self._set("m-a", status="expired", attempt_count=3,
                  available_again_at=None)

        self.assertEqual(self._statuses()["m-b"], "locked")

        # Но успех открывает и в жёстком режиме.
        self._set("m-a", status="completed")
        self.assertEqual(self._statuses()["m-b"], "available")

    # ------------------------------------------------------------------
    # 5. Многоразовую миссию нельзя «перепрыгнуть», провалив её.
    # ------------------------------------------------------------------
    def test_repeatable_mission_failure_does_not_unlock(self) -> None:
        self._seed(
            _mission("m-a", sort_order=1, cooldown=3600),
            _mission("m-b", sort_order=2, unlock_after="m-a"),
        )
        self._statuses()
        self._set(
            "m-a",
            status="expired",
            attempt_count=3,
            available_again_at=_now() + timedelta(hours=1),
        )

        self.assertEqual(self._statuses()["m-b"], "locked")

    def test_failed_mission_with_one_time_policy_and_cooldown_unlocks_next(self) -> None:
        """one_time закрывает провал даже при cooldown>0 → цепочка идёт дальше."""
        self._seed(
            _mission("m-a", sort_order=1, cooldown=3600),
            _mission("m-b", sort_order=2, unlock_after="m-a"),
        )
        self._seed_policy("m-a", "one_time")
        self._statuses()
        self._set(
            "m-a",
            status="expired",
            attempt_count=3,
            available_again_at=None,
        )

        statuses = self._statuses()
        self.assertEqual(statuses["m-a"], "expired")
        self.assertEqual(statuses["m-b"], "available")

    def test_failed_mission_with_after_failure_only_policy_keeps_next_locked(self) -> None:
        """after_failure_only + cooldown>0: провал можно повторить → цепочка ждёт."""
        self._seed(
            _mission("m-a", sort_order=1, cooldown=3600),
            _mission("m-b", sort_order=2, unlock_after="m-a"),
        )
        self._seed_policy("m-a", "after_failure_only")
        self._statuses()
        self._set(
            "m-a",
            status="expired",
            attempt_count=3,
            available_again_at=_now() + timedelta(hours=1),
        )

        statuses = self._statuses()
        self.assertEqual(statuses["m-a"], "expired")
        self.assertEqual(statuses["m-b"], "locked")

    # ------------------------------------------------------------------
    # 6. Helper: что считается «завершено окончательно».
    # ------------------------------------------------------------------
    def test_mission_finished_helper(self) -> None:
        repeatable = _mission("r", sort_order=1, cooldown=600)
        one_time = _mission("o", sort_order=2)

        def pm(status: str, **fields) -> PlayerMission:
            row = PlayerMission(
                id=f"pm-{status}-{fields.get('tag', 'x')}",
                player_id="player-1",
                mission_id="m-x",
                status=status,
                attempt_count=0,
                progress={},
            )
            for key, value in fields.items():
                if key == "tag":
                    continue
                setattr(row, key, value)
            return row

        self.assertTrue(_mission_finished(pm("completed"), one_time))
        self.assertTrue(_mission_finished(pm("cancelled"), one_time))
        self.assertTrue(
            _mission_finished(pm("expired", available_again_at=None), one_time)
        )
        # Провал многоразовой — ещё не завершена.
        self.assertFalse(
            _mission_finished(
                pm("expired", tag="r", available_again_at=_now() + timedelta(hours=1)),
                repeatable,
            )
        )
        # Политика one_time закрывает провал даже при cooldown>0.
        self.assertTrue(
            _mission_finished(
                pm("expired", tag="one-policy", available_again_at=None),
                repeatable,
                repeatability_policy="one_time",
            )
        )
        self.assertFalse(
            _mission_finished(
                pm(
                    "expired",
                    tag="af-policy",
                    available_again_at=_now() + timedelta(hours=1),
                ),
                repeatable,
                repeatability_policy="after_failure_only",
            )
        )
        # Не терминальные статусы.
        self.assertFalse(_mission_finished(pm("available"), one_time))
        self.assertFalse(_mission_finished(pm("locked"), one_time))
        self.assertFalse(_mission_finished(pm("in_progress"), one_time))

    # ------------------------------------------------------------------
    # 7. Подсказка игроку: миссия открылась после провала.
    # ------------------------------------------------------------------
    def test_bootstrap_reports_unlock_hint(self) -> None:
        self._seed(
            _mission("m-a", sort_order=1, title="Шаг 1"),
            _mission("m-b", sort_order=2, unlock_after="m-a", title="Шаг 2"),
        )
        self._statuses()
        self._set("m-a", status="expired", attempt_count=3,
                  available_again_at=None)

        with self.Session.begin() as session:
            data = _build_bootstrap(session, "player-1")

        by_title = {m["title"]: m for m in data["missions"]}
        hint = by_title["Шаг 2"]["unlockHint"]
        self.assertIsNotNone(hint)
        self.assertEqual(hint["prerequisiteMissionId"], "m-a")
        self.assertEqual(hint["prerequisiteTitle"], "Шаг 1")
        self.assertEqual(hint["prerequisiteStatus"], "expired")

        # У миссии без зависимости подсказки нет.
        self.assertIsNone(by_title["Шаг 1"]["unlockHint"])


if __name__ == "__main__":
    unittest.main()
