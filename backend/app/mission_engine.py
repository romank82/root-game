from __future__ import annotations

import json
import logging
import random
from datetime import datetime, timedelta, timezone
import time
from typing import Any
from uuid import uuid4

from sqlalchemy import func, inspect as sa_inspect, select
from sqlalchemy.exc import IntegrityError, NoInspectionAvailable, OperationalError
from sqlalchemy.orm import Session

from app.country_policy import is_feature_restricted
from app.datetime_utils import ensure_utc
from app.db import SessionLocal
from app.fallback_shop import (
    close_unspent_after_award,
    create_first_failure_entitlements,
    is_key_reserved_for_player,
)
from app.geo_country import resolve_country_or_none
from app.geo_spawn import generate_spawn_point
from app.player_restrictions_engine import (
    ACTIVE_RESTRICTION_STATUS,
    get_active_restrictions,
    recompute_player_status,
)
from app.qr_service import generate_qr_payload, get_qr_ttl_seconds
from app.runtime_policy_contract import scaled_attempt_multipliers
from app.models import (
    ARObject,
    AdminUser,
    GamePlayer,
    GeoZone,
    InventoryEvent,
    Item,
    KeyRules,
    Mission,
    MissionRequirement,
    MissionReward,
    MissionRuntimePolicy,
    MinigameProfile,
    PlayerItem,
    PlayerItemAward,
    PlayerMission,
    PlayerRestriction,
    SystemSetting,
    TeamSession,
    TeamSessionMember,
    Wallet,
    WalletTransaction,
)

from app.minigame_handlers import CIPHER_ALPHABET, get_handler
from app.minigame_types import MINIGAME_MISSION_TYPES

ROOT_CURRENCY = "ROOT"

# Sprint 8.5-2b: статус активной SystemSetting. Зеркало
# referral_service.ACTIVE_SETTING_STATUS — админ-модуль в игровой путь не
# импортируем (тянет FastAPI-роутеры и approvals).
ACTIVE_SETTING_STATUS = "active"

logger = logging.getLogger(__name__)

# Reference-типы входа в миссию (шаг 4.1). Значения — по контракту ledger:
# уникальные ключи идемпотентности = (wallet_id, reference_type, reference_id)
# и (player_item_id, event_type, reference_type, reference_id).
ENTRY_DEBIT_REFERENCE_TYPE = "mission_entry_debit"
ENTRY_ITEM_REFERENCE_TYPE = "mission_entry"
ENTRY_ITEM_EVENT_TYPE = "consumed"

# Таймер на отказ: окно (в секундах), в течение которого игрок может
# отказаться от взятой миссии с возвратом платы (3 минуты после взятия).
# TODO (CMS-first): вынести в System Settings / Mission, когда появится
# CMS-поле для этого параметра (сейчас — фиксированная механика).
CANCEL_DEADLINE_SECONDS = 180

# Sprint 11.8 NanoROOT: 1 ROOT = 10^8 наноROOT (дробный ROOT).
# Для dual-write: *_root (Integer) + *_nano (BigInteger).
NANO_PER_ROOT = 100_000_000

# Sprint 8.x-attempt-deadline: допуск на рассинхрон часов клиента/сервера и
# submit «в последнюю секунду» (ответ дошёл чуть позже attempt_deadline_at).
ATTEMPT_DEADLINE_GRACE_SECONDS = 3

# Возврат платы при отказе в окне cancel_deadline_at: credit-проводка ROOT
# (тот же per-run reference_id, что и debit при accept) и возврат ключей.
ENTRY_REFUND_REFERENCE_TYPE = "mission_entry_refund"
# event_type ограничен CheckConstraint ck_inventory_events_type
# ('reserved','released','consumed','credited') — для возврата ключей
# используем 'credited' (модель/миграцию не меняем).
ENTRY_ITEM_REFUND_EVENT_TYPE = "credited"

# Статусы активных командных сессий и активных участников (этап 7.1) —
# зеркала констант из team_missions_service (без кросс-импорта; тот же
# паттерн, что там для teams_service). Используются для sessionMemberCount
# в bootstrap.
TEAM_SESSION_ACTIVE_STATUSES = frozenset({"collecting", "ready_to_start", "active"})
TEAM_MEMBER_ACTIVE_STATUSES = frozenset({"joined", "ready"})

# Sprint 8.17.14: алфавит cipher живёт в minigame_handlers.py (одна точка истины).
# Оставлен re-export для обратной совместимости с текущими тестами/импортами.
CIPHER_ALPHABET = CIPHER_ALPHABET  # noqa: PLW0127 (re-export)


class MissionEngineError(Exception):
    """Ожидаемая ошибка нового игрового API."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --- B6/B7: системные ограничения по гео-флагу -------------------------------
# PlayerRestriction.admin_id — NOT NULL FK на admin_users, поэтому «системного»
# актора нельзя передать как None без изменения модели (запрещено в этом
# шаге). Заводим зарезервированную неактивную учётную запись: войти под ней
# нельзя (is_active=False отсекает authenticate_admin), удалять её нельзя
# (PlayerRestriction.admin_id ON DELETE RESTRICT).
SYSTEM_ANTICHEAT_ADMIN_ID = "admin-system-anticheat"
SYSTEM_ANTICHEAT_ADMIN_USERNAME = "system.anticheat"
SYSTEM_ANTICHEAT_ADMIN_ROLE = "system"
# Типы ограничений, которые накладывает гео-флаг (B6): награда выдаётся,
# вывод и перевод блокируются. Gate-типы (blocked/suspended) здесь нет —
# их накладывает только админ через «Заблокировать».
ANTICHEAT_FLAG_RESTRICTION_TYPES = (
    "transfer_restricted",
    "withdrawal_restricted",
)
ANTICHEAT_REASON_MAX_LENGTH = 240
ANTICHEAT_EVIDENCE_MAX_LENGTH = 4_000


def _ensure_system_admin(session: Session) -> None:
    """Гарантировать существование зарезервированного системного актора.

    password_hash = "!" — заведомо невалидный Argon2-хэш: argon2 бросает
    InvalidHashError, поэтому вход под этой учёткой невозможен.
    """
    existing = session.get(AdminUser, SYSTEM_ANTICHEAT_ADMIN_ID)
    if existing is not None:
        return
    session.add(
        AdminUser(
            id=SYSTEM_ANTICHEAT_ADMIN_ID,
            username=SYSTEM_ANTICHEAT_ADMIN_USERNAME,
            password_hash="!",
            role=SYSTEM_ANTICHEAT_ADMIN_ROLE,
            is_super_admin=False,
            is_active=False,
            is_deleted=False,
        )
    )
    session.flush()


def apply_anticheat_restrictions(
    session: Session,
    player_id: str,
    signals: list[dict],
) -> list[str]:
    """B6: при гео-флаге наложить transfer_restricted + withdrawal_restricted.

    Награда НЕ отменяется — ограничения блокируют только вывод/перевод через
    существующие гейты (withdrawal_service / transfer_service) и запись
    бюджетного контракта. Идемпотентно: активное ограничение того же типа
    пропускается (страховка — partial unique
    uq_player_restrictions_active_per_type). Возвращает созданные типы.
    """
    _ensure_system_admin(session)
    present = {r.restriction_type for r in get_active_restrictions(session, player_id)}

    reason_names = [
        str(signal.get("signal"))
        for signal in signals
        if isinstance(signal, dict) and signal.get("signal")
    ]
    reason = "anticheat: " + (
        "/".join(reason_names) if reason_names else "signal"
    )
    evidence = json.dumps(signals, ensure_ascii=False, sort_keys=True)[
        :ANTICHEAT_EVIDENCE_MAX_LENGTH
    ]

    created: list[str] = []
    for restriction_type in ANTICHEAT_FLAG_RESTRICTION_TYPES:
        if restriction_type in present:
            continue
        session.add(
            PlayerRestriction(
                id=_new_id("player-restriction"),
                player_id=player_id,
                restriction_type=restriction_type,
                status=ACTIVE_RESTRICTION_STATUS,
                reason=reason[:ANTICHEAT_REASON_MAX_LENGTH],
                evidence=evidence,
                admin_id=SYSTEM_ANTICHEAT_ADMIN_ID,
                starts_at=_utcnow(),
            )
        )
        created.append(restriction_type)
    if created:
        session.flush()
    return created


def _ensure_player(session: Session, player_id: str) -> GamePlayer:
    player = session.get(GamePlayer, player_id)

    if player is None:
        raise MissionEngineError(404, "Игрок не найден.")

    if player.status != "active":
        # Lazy-рикавери (шаг 5.7): истёкшие/снятые ограничения не должны
        # навсегда запирать игрока вне входа. PlayerRestriction — источник
        # истины, GamePlayer.status — синхронизируемый кэш.
        recompute_player_status(session, player)
        if player.status != "active":
            raise MissionEngineError(403, "Игровой профиль неактивен.")

    return player


def _get_or_create_root_wallet(session: Session, player_id: str) -> Wallet:
    wallet = session.scalar(
        select(Wallet).where(
            Wallet.player_id == player_id,
            Wallet.currency == ROOT_CURRENCY,
        )
    )

    if wallet is None:
        wallet = Wallet(
            id=_new_id("wallet"),
            player_id=player_id,
            currency=ROOT_CURRENCY,
            available_balance=0,
            locked_balance=0,
            # Sprint 11.8 NanoROOT: 0 * NANO_PER_ROOT = 0 (dual-write).
            available_balance_nano=0,
            locked_balance_nano=0,
        )
        session.add(wallet)
        session.flush()

    return wallet


def _wallet_balance_nano(wallet: Wallet) -> int:
    """Текущий баланс кошелька в nanoROOT — источник истины для денег.

    `available_balance` (целый ROOT) — legacy-поле и производное: при дробном
    балансе оно округлено вниз, поэтому арифметика по нему теряет остаток.
    Если nano ещё NULL (старые строки) — выводим из целого.
    """
    # getattr, а не прямое обращение: часть тестов подменяет Wallet
    # упрощённым объектом с одним available_balance.
    nano = getattr(wallet, "available_balance_nano", None)
    if nano is None:
        nano = wallet.available_balance * NANO_PER_ROOT
    return nano


def _add_wallet_nano(wallet: Wallet, delta_nano: int) -> None:
    """Изменить баланс на delta_nano, СОХРАНЯЯ дробную часть.

    Раньше начисление/списание считалось по целому `available_balance`, а nano
    зеркалировался умножением на 10^8 — при дробном балансе (34.5 ROOT после
    jetton-депозита) остаток 0.5 ROOT стирался. Теперь nano — источник истины,
    целое поле — floor(nano / 10^8).
    """
    nano = _wallet_balance_nano(wallet) + delta_nano
    wallet.available_balance_nano = nano
    wallet.available_balance = nano // NANO_PER_ROOT


def _get_root_wallet_for_update(session: Session, player_id: str) -> Wallet:
    """ROOT-кошелёк с FOR UPDATE (PostgreSQL; SQLite — no-op).

    Создаётся при отсутствии. Использовать только в мутирующих
    путях (reward, entry-debit).
    """
    wallet = session.scalar(
        select(Wallet).where(
            Wallet.player_id == player_id,
            Wallet.currency == ROOT_CURRENCY,
        ).with_for_update()
    )
    if wallet is None:
        wallet = Wallet(
            id=_new_id("wallet"),
            player_id=player_id,
            currency=ROOT_CURRENCY,
            available_balance=0,
            locked_balance=0,
            # Sprint 11.8 NanoROOT: 0 * NANO_PER_ROOT = 0 (dual-write).
            available_balance_nano=0,
            locked_balance_nano=0,
        )
        session.add(wallet)
        session.flush()
    return wallet


def _get_published_runtime_policy(
    session: Session,
    mission_id: str,
) -> MissionRuntimePolicy | None:
    """Единственная опубликованная policy миссии (или None для legacy-миссий).

    Частичный unique index ``uq_mission_runtime_policies_one_published_per_mission``
    гарантирует на уровне БД не более одной published policy на миссию,
    поэтому scalar безопасен.
    """
    return session.scalar(
        select(MissionRuntimePolicy).where(
            MissionRuntimePolicy.mission_id == mission_id,
            MissionRuntimePolicy.status == "published",
        )
    )


def _mission_finished(
    player_mission: PlayerMission,
    mission: Mission | None = None,
) -> bool:
    """Миссия завершена окончательно — повторно пройти её уже нельзя.

    «Окончательно» значит, что игрок больше не вернётся в эту миссию:

      * completed — успешно пройдена;
      * cancelled — отменена администратором (терминальный статус);
      * expired И available_again_at is None — провалена без возможности
        повтора. Одноразовая миссия (reentry_cooldown_seconds == 0) уходит
        именно в такое состояние.

    Миссия с перерывом (reentry_cooldown_seconds > 0) после провала получает
    available_again_at и вернётся в available — значит, она НЕ завершена:
    игрок обязан её в итоге пройти. Для solo повторяемость определяется
    только полем миссии; repeatability_policy рантаймом больше не читается
    (см. docs/solo-mission-runtime-policy-contract.md).

    Зачем: раньше разблокировка цепочки смотрела только на status ==
    "completed". Провал одноразовой миссии запирал все следующие миссии
    навсегда — игрок не мог двигаться по сюжету.
    """
    if player_mission.status == "completed":
        return True
    if player_mission.status == "cancelled":
        return True
    if player_mission.status == "expired":
        # Многоразовая миссия (задан перерыв) после провала возвращается в
        # available — значит, она не завершена: игрок обязан её пройти.
        # Проверяем по самой миссии, а не только по available_again_at:
        # набор «завершённых» считается до нормализации статусов в
        # _synchronize_player_missions, и поле может быть ещё не проставлено.
        if mission is not None and mission.reentry_cooldown_seconds > 0:
            return False
        # Одноразовая: провал окончательный, если повтор не назначен.
        return player_mission.available_again_at is None
    return False


def _requirements_met(
    mission_id: str,
    requirements_by_mission: dict[str, list[MissionRequirement]],
    completed_mission_ids: set[str],
    finished_mission_ids: set[str] | None = None,
) -> bool:
    """Все requirements работают по AND; неизвестный тип блокирует миссию.

    Два типа требования:

      * mission_completed — предыдущая миссия пройдена успешно (строго);
      * mission_finished  — предыдущая миссия завершена любым окончательным
        исходом (успех, провал без повтора, отмена админом). Нужен, чтобы
        провал не запирал сюжетную цепочку.
    """
    for requirement in requirements_by_mission.get(mission_id, []):
        required_id = requirement.requirement_value.get("missionId")
        if not required_id:
            return False

        if requirement.requirement_type == "mission_completed":
            if required_id not in completed_mission_ids:
                return False
        elif requirement.requirement_type == "mission_finished":
            # Если набор не передан — ведём себя как для mission_completed
            # (обратная совместимость для старых вызовов).
            pool = (
                finished_mission_ids
                if finished_mission_ids is not None
                else completed_mission_ids
            )
            if required_id not in pool:
                return False
        else:
            return False

    return True


def _synchronize_player_missions(
    session: Session,
    player_id: str,
) -> dict[str, PlayerMission]:
    """Создать недостающий прогресс и пересчитать locked/available статусы."""
    missions = session.scalars(
        select(Mission)
        .where(Mission.status == "published")
        .order_by(Mission.sort_order, Mission.id)
    ).all()

    requirements_by_mission: dict[str, list[MissionRequirement]] = {}
    for requirement in session.scalars(select(MissionRequirement)).all():
        requirements_by_mission.setdefault(requirement.mission_id, []).append(
            requirement
        )

    rows = session.scalars(
        select(PlayerMission).where(PlayerMission.player_id == player_id)
    ).all()

    progress = {row.mission_id: row for row in rows}
    completed = {
        row.mission_id for row in rows
        if row.status == "completed"
    }
    # Окончательно завершённые миссии (успех, провал без повтора, отмена).
    # Отдельный набор нужен для unlock_condition=after_any_outcome: провал
    # одноразовой миссии должен открывать следующую, а не запирать цепочку.
    missions_by_id = {mission.id: mission for mission in missions}
    finished = {
        row.mission_id for row in rows
        if _mission_finished(row, missions_by_id.get(row.mission_id))
    }

    for mission in missions:
        player_mission = progress.get(mission.id)

        if player_mission is None:
            player_mission = PlayerMission(
                id=_new_id("player-mission"),
                player_id=player_id,
                mission_id=mission.id,
                status="locked",
                attempt_count=0,
                progress={},
            )
            session.add(player_mission)
            progress[mission.id] = player_mission

        now = _utcnow()

        # Терминальные статусы: cancelled — admin-only terminal, синхронизация
        # не имеет права «реактивировать» отмену.
        if player_mission.status == "cancelled":
            continue

        if player_mission.status == "completed":
            # Повторяемость solo определяется только полем миссии
            # reentry_cooldown_seconds (админ-поле «Повторное взятие»):
            # 0 — одноразовая, > 0 — снова доступна через N секунд.
            # repeatability_policy рантаймом не читается.
            if not mission.reentry_cooldown_seconds:
                player_mission.available_again_at = None
                continue
            # Условие возврата в available:
            # - если reentry_cooldown_seconds > 0: только после
            #   available_again_at (или сейчас, если не задан).
            # - если cooldown == 0: сразу available.
            if mission.reentry_cooldown_seconds > 0:
                if player_mission.available_again_at is None:
                    # Первый вход в sync после completed — ставим available_again_at.
                    player_mission.available_again_at = (
                        (player_mission.completed_at or now)
                        + timedelta(seconds=mission.reentry_cooldown_seconds)
                    )
                if ensure_utc(player_mission.available_again_at) > now:
                    continue  # ещё в cooldown
            # Cooldown прошёл (или его нет) — переводим в available.
            player_mission.status = "available"
            player_mission.started_at = None
            player_mission.completed_at = None
            player_mission.available_again_at = None
            player_mission.attempt_count = 0
            player_mission.progress = {}
            player_mission.attempt_deadline_at = None
            # entry_count и successful_completions НЕ сбрасываем —
            # они накопительные (для reference_id).
            continue

        # Самолечение старых данных: одноразовая миссия (cooldown 0), но
        # статус уже был переведён в available после успеха (например, старой
        # политикой after_terminal). Возвращаем completed, иначе игрок снова
        # возьмёт миссию и получит награду повторно.
        if (
            player_mission.status == "available"
            and player_mission.successful_completions > 0
            and not mission.reentry_cooldown_seconds
        ):
            player_mission.status = "completed"
            player_mission.available_again_at = None
            player_mission.started_at = None
            player_mission.deadline_at = None
            player_mission.attempt_deadline_at = None
            player_mission.cancel_deadline_at = None
            player_mission.progress = {}
            completed.add(mission.id)
            finished.add(mission.id)
            continue

        # Sprint 8.14 (шаг 7): инвариант status ↔ attempt_count.
        # Если миссия в in_progress, но attempt_count >= max_attempts
        # (из published policy) — переводим в expired (защита от рассинхрона).
        if player_mission.status == "in_progress":
            policy = _get_published_runtime_policy(session, mission.id)
            if policy is not None and player_mission.attempt_count >= policy.max_attempts:
                player_mission.status = "expired"
                if mission.reentry_cooldown_seconds > 0:
                    player_mission.available_again_at = (
                        now + timedelta(seconds=mission.reentry_cooldown_seconds)
                    )
                else:
                    player_mission.available_again_at = None
                player_mission.deadline_at = None
                player_mission.attempt_deadline_at = None
                continue

        # Авто-expire: если deadline истёк, перевести в 'expired'.
        # Если у миссии есть cooldown > 0 — заполняем available_again_at.
        if (
            player_mission.status == "in_progress"
            and player_mission.deadline_at is not None
            and ensure_utc(player_mission.deadline_at) < now
        ):
            player_mission.status = "expired"
            if mission.reentry_cooldown_seconds and mission.reentry_cooldown_seconds > 0:
                player_mission.available_again_at = now + timedelta(
                    seconds=mission.reentry_cooldown_seconds,
                )
            player_mission.deadline_at = None
            player_mission.attempt_deadline_at = None

        # Sprint 8.x-attempt-deadline: авто-истечение текущей попытки без submit.
        # Если игрок не нажал ни «ГОТОВО», ни «ЗАНОВО» (кнопки больше нет), и
        # attempt_deadline_at + grace < now → провал: сжигаем попытку, выдаём
        # новую сессию. Если лимит попыток исчерпан — expired.
        if (
            player_mission.status == "in_progress"
            and player_mission.attempt_deadline_at is not None
            and ensure_utc(player_mission.attempt_deadline_at)
            + timedelta(seconds=ATTEMPT_DEADLINE_GRACE_SECONDS)
            < now
        ):
            player_mission.attempt_count += 1
            _sync_policy = _get_published_runtime_policy(session, mission.id)
            if (
                _sync_policy is not None
                and player_mission.attempt_count >= _sync_policy.max_attempts
            ):
                player_mission.status = "expired"
                if mission.reentry_cooldown_seconds and mission.reentry_cooldown_seconds > 0:
                    player_mission.available_again_at = now + timedelta(
                        seconds=mission.reentry_cooldown_seconds,
                    )
                else:
                    player_mission.available_again_at = None
                player_mission.deadline_at = None
                player_mission.attempt_deadline_at = None
                continue
            # Новая попытка: свежая сессия. Таймер новой попытки стартует
            # только при следующем открытии мини-игры (start-attempt).
            # Для random-миссии сохраняется выбранная при accept игра.
            _generate_minigame_session(
                session,
                mission,
                player_mission,
                force_new_random=False,
            )
            player_mission.attempt_deadline_at = None

        # expired + cooldown, консистентно с completed-веткой:
        # - cooldown=0 → остаётся expired (архив);
        # - cooldown>0 → wait cooldown → available.
        # repeatability_policy не учитывается.
        if player_mission.status == "expired":
            # Снятие перерыва НЕ требует published policy:
            # reentry_cooldown_seconds живёт в самой миссии, и available_again_at
            # выставляется в том числе БЕЗ политики (авто-expire по дедлайну,
            # ветка attempt-limit в submit). Раньше здесь стоял безусловный
            # «policy is None → continue», из-за чего такой перерыв никогда не
            # снимался: карточка навсегда показывала «НА ПЕРЕРЫВЕ /
            # Доступна снова через 00:00:00:00» до перезапуска приложения.
            # Для solo повторяемость определяется только cooldown миссии;
            # repeatability_policy больше не сужает повтор (см. docs).

            # «Одноразовая» в форме миссии (reentry_cooldown_seconds == 0):
            # без перерыва миссия закрывается навсегда.
            if not mission.reentry_cooldown_seconds:
                player_mission.available_again_at = None
                continue

            # after_terminal (или политики нет и перерыв задан): проверяем cooldown.
            if player_mission.available_again_at is not None:
                if ensure_utc(player_mission.available_again_at) > now:
                    continue  # ещё в cooldown
                # cooldown истёк → возврат в available.
            # available_again_at is None → cooldown=0 → immediately available.
            player_mission.status = "available"
            player_mission.available_again_at = None
            player_mission.attempt_count = 0
            player_mission.started_at = None
            player_mission.completed_at = None
            player_mission.progress = {}
            player_mission.attempt_deadline_at = None
            continue

        # Отмена игроком (abandoned) — терминальное только на вид: игрок
        # отказался сам в льготном окне, поэтому сразу возвращаем в available,
        # без кулдауна и без политики. Это выход из лобби, а не провал.
        if player_mission.status == "abandoned":
            player_mission.status = "available"
            player_mission.available_again_at = None
            player_mission.started_at = None
            player_mission.deadline_at = None
            player_mission.attempt_deadline_at = None
            player_mission.cancel_deadline_at = None
            player_mission.progress = {}
            # attempt_count НЕ сбрасываем: отказ не должен обнулять историю
            # попыток, иначе на платных миссиях это дыра для накрутки.
            continue

        # Expired-миссия (на cooldown или одноразовая) — не пересчитываем через
        # requirements. Иначе при изменении требований админом она бы ушла в
        # 'locked' и потеряла cooldown-трекинг.
        if player_mission.status == "expired":
            continue

        # Цепочка разблокировки: если задан unlock_after_mission_id, смотрим,
        # завершена ли предыдущая миссия. Что считать завершением, решает
        # unlock_condition миссии:
        #   after_any_outcome — успех, провал без повтора или отмена;
        #   after_completed   — только успешное прохождение.
        unlock_ok = True
        if mission.unlock_after_mission_id:
            unlock_pool = (
                finished
                if mission.unlock_condition == "after_any_outcome"
                else completed
            )
            unlock_ok = mission.unlock_after_mission_id in unlock_pool

        if unlock_ok and _requirements_met(
            mission.id, requirements_by_mission, completed, finished
        ):
            if player_mission.status == "locked":
                player_mission.status = "available"
        else:
            player_mission.status = "locked"

    session.flush()
    return progress


def _load_mission_for_accept(session: Session, mission_id: str) -> Mission:
    """Загрузить миссию и проверить, что она published и solo-подобная."""
    mission = session.get(Mission, mission_id)
    if mission is None or mission.status != "published":
        raise MissionEngineError(
            404,
            "Миссия не найдена или не опубликована.",
        )
    if mission.mission_type == "team":
        raise MissionEngineError(
            409,
            "Командные миссии берутся через отдельный API.",
        )
    if mission.geo_zone_id is None:
        raise MissionEngineError(
            422,
            "У миссии не настроена геозона.",
        )
    return mission


def _extract_spawn_for_bootstrap(
    player_mission: PlayerMission,
) -> dict[str, Any] | None:
    """
    Возвращает spawn-координаты для bootstrap, если они есть и миссия in_progress.

    Для draft/available/completed/cancelled — None (spawn не нужен).
    Формат ответа — camelCase, как в _serialize_accept_response.
    """
    if player_mission.status != "in_progress":
        return None
    progress = player_mission.progress or {}
    spawn_record = progress.get("spawn")
    if not isinstance(spawn_record, dict):
        return None
    try:
        return {
            "latitude": spawn_record["latitude"],
            "longitude": spawn_record["longitude"],
            "searchRadiusMeters": spawn_record["search_radius_m"],
            "zoneRadiusMeters": spawn_record.get("zone_radius_m"),
            "arObjectId": spawn_record.get("ar_object_id"),
            "generatedFromLat": spawn_record.get("generated_from_lat"),
            "generatedFromLng": spawn_record.get("generated_from_lng"),
            "generatedAt": spawn_record["generated_at"],
        }
    except KeyError:
        # Битые данные в progress — не роняем bootstrap
        return None


def _serialize_item(player_item: PlayerItem, item: Item) -> dict:
    return {
        "id": item.id,
        "slug": item.slug,
        "code": item.code,
        "title": item.title,
        "description": item.description,
        "symbol": item.symbol,
        "category": item.category,
        "rarity": item.rarity,
        "quantity": player_item.quantity,
    }


def _inject_ar_object_type(
    content: dict[str, Any] | None,
    object_type: str | None,
) -> dict[str, Any] | None:
    """Подставить тип AR-объекта в публичный content (БД не изменяется).

    objectType — канонический ключ admin API (ARObjectsEditor); object_type —
    ключ, который читает игровой фронт (ScannerScreen, CameraTestScreen).
    Остальные поля arScene (scenePreset и т.п.) из авторинга сохраняются.
    """
    if not object_type or not content:
        return content
    raw_scene = content.get("arScene")
    ar_scene = dict(raw_scene) if isinstance(raw_scene, dict) else {}
    ar_scene["objectType"] = object_type
    ar_scene["object_type"] = object_type
    injected = dict(content)
    injected["arScene"] = ar_scene
    return injected


def _resolve_mission_translation(mission: Mission, lang: str) -> dict[str, Any]:
    """Вернуть {title, description, contentUi} для lang с fallback на ru."""
    translations = (
        mission.translations if isinstance(mission.translations, dict) else {}
    )
    entry = translations.get(lang) if isinstance(translations, dict) else None

    if lang and lang != "ru" and isinstance(entry, dict):
        return {
            "title": entry.get("title") or mission.title,
            "description": entry.get("description") or mission.description,
            "contentUi": entry.get("contentUi"),
        }

    content = mission.content if isinstance(mission.content, dict) else {}
    return {
        "title": mission.title,
        "description": mission.description,
        "contentUi": content.get("ui") if isinstance(content, dict) else None,
    }


def _localize_mission_content(mission: Mission, lang: str) -> dict[str, Any]:
    """content миссии с переведённым content.ui (без мутации mission.content).

    Переведённые contentUi-ключи перекрывают оригинальные; технические ключи
    (alphabet/combination/drumCount/timeLimitSeconds) и arScene остаются из
    оригинала, т.к. переводы их не содержат. Если перевода нет — возвращает
    исходный content (по значению, но без изменения исходного dict).
    """
    content = mission.content
    base = dict(content) if isinstance(content, dict) else {}

    translated_ui = _resolve_mission_translation(mission, lang).get("contentUi")
    if not isinstance(translated_ui, dict) or not translated_ui:
        return base

    original_ui = base.get("ui") if isinstance(base, dict) else None
    merged_ui = dict(original_ui) if isinstance(original_ui, dict) else {}
    # contentUi-ключи в переводе могут быть полными значениями (строки/массив
    # blocks) — поверх оригинального ui, чтобы технические поля сохранились.
    merged_ui.update(translated_ui)

    localized = dict(base)
    localized["ui"] = merged_ui
    return localized


def _collect_ar_object_types(
    session: Session,
    missions: list[Mission],
) -> dict[str, str]:
    """Карта mission id -> object_type связанного AR-объекта."""
    ar_object_ids = {
        mission.ar_object_id
        for mission in missions
        if mission.ar_object_id
    }

    ar_objects_by_id: dict[str, ARObject] = {}
    if ar_object_ids:
        ar_objects_by_id = {
            obj.id: obj
            for obj in session.scalars(
                select(ARObject).where(ARObject.id.in_(ar_object_ids))
            ).all()
        }

    by_mission_id: dict[str, str] = {}
    for mission in missions:
        if mission.ar_object_id and mission.ar_object_id in ar_objects_by_id:
            by_mission_id[mission.id] = ar_objects_by_id[
                mission.ar_object_id
            ].object_type

    return by_mission_id


def _team_max_members_from_config(mission: Mission) -> int | None:
    """Лимит состава командной миссии из validation_config.team.maxMembers.

    Для не-командных миссий и отсутствующего/некорректного конфига — None
    (фронт трактует как отсутствие данных, Y=0). validation_config целиком
    в bootstrap не попадает — наружу уходит только это число.
    """
    if mission.mission_type != "team":
        return None
    team = (mission.validation_config or {}).get("team") or {}
    max_members = team.get("maxMembers")
    if isinstance(max_members, bool) or not isinstance(max_members, int):
        return None
    return max_members


def _nano_or_fallback(nano_value: int | None, root_value: int | None) -> int | None:
    """Sprint 11.8 NanoROOT: вернуть *_nano, либо вычислить из *_root.

    Для legacy-строк без backfill (поле *_nano == None) считаем из целого
    ROOT. Если оба значения None — возвращаем None (нет данных).
    """
    if nano_value is not None:
        return nano_value
    if root_value is not None:
        return root_value * NANO_PER_ROOT
    return None


def _build_bootstrap(
    session: Session,
    player_id: str,
    lang: str = "ru",
) -> dict:
    """
    Возвращает только публичные данные для клиента.
    validation_config намеренно никогда не включается в ответ.

    lang (Trans-4a): язык публичного контента миссий. title/description/
    content.ui.* резолвятся из Mission.translations с fallback на ru
    (см. _resolve_mission_translation); технические поля content.ui
    (alphabet/combination/drumCount/timeLimitSeconds) остаются оригинальными.
    """
    player = _ensure_player(session, player_id)
    progress = _synchronize_player_missions(session, player_id)
    wallet = _get_or_create_root_wallet(session, player_id)

    missions = session.scalars(
        select(Mission)
        .where(Mission.status == "published")
        .order_by(Mission.sort_order, Mission.id)
    ).all()

    # Подсказка игроку: миссия открылась не после успеха предыдущей, а после
    # её провала или отмены. Без пояснения выглядит как ошибка игры.
    missions_by_id_for_hint = {mission.id: mission for mission in missions}

    def _unlock_hint(mission: Mission) -> dict | None:
        prerequisite_id = mission.unlock_after_mission_id
        if not prerequisite_id:
            return None
        if mission.unlock_condition != "after_any_outcome":
            return None
        prerequisite_progress = progress.get(prerequisite_id)
        if prerequisite_progress is None:
            return None
        if prerequisite_progress.status not in {"expired", "cancelled"}:
            return None
        prerequisite = missions_by_id_for_hint.get(prerequisite_id)
        if prerequisite is None:
            return None
        return {
            "prerequisiteMissionId": prerequisite_id,
            "prerequisiteTitle": _resolve_mission_translation(
                prerequisite, lang
            )["title"],
            "prerequisiteStatus": prerequisite_progress.status,
        }

    inventory_rows = session.execute(
        select(PlayerItem, Item)
        .join(Item, Item.id == PlayerItem.item_id)
        .where(PlayerItem.player_id == player_id)
        .order_by(Item.code)
    ).all()

    # Инъекция object_type из привязанного AR-объекта при отдаче в игру:
    # каталог AR-объектов наружу не отдаётся, фронт читает arScene из content.
    ar_object_type_by_mission_id = _collect_ar_object_types(session, missions)

    # Sprint 8.14 (ui): лимит попыток для UI-счётчика. Sprint 8.x: публичные
    # данные policy (entry_root, required items) отдаются в bootstrap, чтобы
    # фронт показывал стоимость входа и требуемые ключи ДО взятия миссии.
    # Источник — единственная published MissionRuntimePolicy миссии (частичный
    # unique index гарантирует не более одной published policy на миссию);
    # для legacy-миссий без policy — None. Загружаем батчем — без N+1.
    policies_by_mission: dict[str, MissionRuntimePolicy] = {}
    mission_ids = [mission.id for mission in missions]
    if mission_ids:
        policies_by_mission = {
            policy.mission_id: policy
            for policy in session.scalars(
                select(MissionRuntimePolicy).where(
                    MissionRuntimePolicy.mission_id.in_(mission_ids),
                    MissionRuntimePolicy.status == "published",
                )
            ).all()
        }

    max_attempts_by_mission: dict[str, int | None] = {}
    for mission in missions:
        policy = policies_by_mission.get(mission.id)
        max_attempts_by_mission[mission.id] = (
            policy.max_attempts if policy is not None else None
        )

    # Sprint 8.x: награды миссий (currency ROOT / item) для поля
    # "rewards" в объекте миссии — игра показывает «Возможные награды».
    # Загружаем батчем одним запросом, без N+1; у миссий без наград — [].
    rewards_by_mission: dict[str, list[MissionReward]] = {}
    if mission_ids:
        for reward in session.scalars(
            select(MissionReward)
            .where(MissionReward.mission_id.in_(mission_ids))
            .order_by(
                MissionReward.mission_id,
                MissionReward.sort_order,
                MissionReward.id,
            )
        ).all():
            rewards_by_mission.setdefault(reward.mission_id, []).append(reward)

    # Sprint 8.x: человекочитаемый код предмета (например, TEST_KEY_003) вместо
    # системного item_id — как в магазине (Item.code). Батчем, без N+1; для
    # ненайденных предметов — null. Покрывает и награды-предметы, и требуемые
    # ключи (requiredItems из runtime policy).
    item_codes_by_id: dict[str, str] = {}
    reward_item_ids = {
        reward.item_id
        for mission_rewards in rewards_by_mission.values()
        for reward in mission_rewards
        if reward.reward_type == "item" and reward.item_id
    }
    required_item_ids = {
        requirement_item.get("itemId")
        for policy in policies_by_mission.values()
        for requirement_item in (policy.required_items_json or {}).get("items", [])
        if isinstance(requirement_item, dict) and requirement_item.get("itemId")
    }
    all_item_ids = reward_item_ids | required_item_ids
    if all_item_ids:
        item_codes_by_id = {
            item.id: item.code
            for item in session.scalars(
                select(Item).where(Item.id.in_(all_item_ids))
            ).all()
        }

    # Командные миссии (7.1): счётчик участников, статус и время создания активной
    # командной сессии игрока на миссию (sessionMemberCount / sessionStatus /
    # sessionCreatedAt). Батчем, без N+1: сначала сессии игрока в активных
    # статусах, затем количество активных участников по каждой. У
    # индивидуальных миссий и без активной сессии — 0 / null.
    player_team_sessions = session.scalars(
        select(TeamSession)
        .join(TeamSessionMember, TeamSessionMember.team_session_id == TeamSession.id)
        .where(
            TeamSessionMember.player_id == player_id,
            # Только активное членство (joined/ready): вышедший (left) не должен
            # получать sessionStatus/sessionId — иначе карточка миссии висит с
            # кнопками «ОТКРЫТЬ СЕССИЮ»/«ОТКАЗАТЬСЯ», а нажатие даёт 409
            # «Членство в сессии неактивно» (симметрично _list_my_team_sessions).
            TeamSessionMember.status.in_(TEAM_MEMBER_ACTIVE_STATUSES),
            TeamSession.status.in_(TEAM_SESSION_ACTIVE_STATUSES),
        )
    ).all()

    team_member_count_by_session: dict[str, int] = {}
    if player_team_sessions:
        player_team_session_ids = [
            team_session_row.id for team_session_row in player_team_sessions
        ]
        count_rows = session.execute(
            select(
                TeamSessionMember.team_session_id,
                func.count(TeamSessionMember.id),
            )
            .where(
                TeamSessionMember.team_session_id.in_(player_team_session_ids),
                TeamSessionMember.status.in_(TEAM_MEMBER_ACTIVE_STATUSES),
            )
            .group_by(TeamSessionMember.team_session_id)
        ).all()
        team_member_count_by_session = {
            team_session_row_id: member_count
            for team_session_row_id, member_count in count_rows
        }

    session_member_count_by_mission: dict[str, int] = {}
    session_status_by_mission: dict[str, str] = {}
    session_created_at_by_mission: dict[str, str] = {}
    session_id_by_mission: dict[str, str] = {}
    for player_team_session in player_team_sessions:
        # setdefault: если у игрока вдруг несколько сессий на одну миссию —
        # берём первую активную.
        session_member_count_by_mission.setdefault(
            player_team_session.mission_id,
            team_member_count_by_session.get(player_team_session.id, 0),
        )
        session_status_by_mission.setdefault(
            player_team_session.mission_id,
            player_team_session.status,
        )
        session_created_at_by_mission.setdefault(
            player_team_session.mission_id,
            (
                ensure_utc(player_team_session.created_at).isoformat()
                if player_team_session.created_at
                else None
            ),
        )
        session_id_by_mission.setdefault(
            player_team_session.mission_id,
            player_team_session.id,
        )

    # Личный ready_at (момент оплаты взноса в _mark_ready) по миссии — от него
    # считается окно отказа с возвратом (3 мин), как в solo от accept (там
    # accept = оплата). Отдельным запросом: ready_at живёт в TeamSessionMember.
    session_my_ready_at_by_mission: dict[str, str] = {}
    if player_team_sessions:
        my_member_rows = session.scalars(
            select(TeamSessionMember).where(
                TeamSessionMember.player_id == player_id,
                TeamSessionMember.team_session_id.in_(
                    [row.id for row in player_team_sessions]
                ),
                TeamSessionMember.status.in_(TEAM_MEMBER_ACTIVE_STATUSES),
            )
        ).all()
        ready_at_by_session = {
            row.team_session_id: row.ready_at for row in my_member_rows
        }
        for player_team_session in player_team_sessions:
            ready_at = ensure_utc(ready_at_by_session.get(player_team_session.id))
            session_my_ready_at_by_mission.setdefault(
                player_team_session.mission_id,
                ready_at.isoformat() if ready_at is not None else None,
            )

    return {
        "player": {
            "id": player.id,
            "displayName": player.display_name,
            "rootBalance": wallet.available_balance,
            # Sprint 11.8 NanoROOT: параллельное дробное значение (nano).
            "rootBalanceNano": _nano_or_fallback(
                wallet.available_balance_nano, wallet.available_balance
            ),
        },
        "wallet": {
            "currency": wallet.currency,
            "availableBalance": wallet.available_balance,
            # Sprint 11.8 NanoROOT: параллельное дробное значение (nano).
            "availableBalanceNano": _nano_or_fallback(
                wallet.available_balance_nano, wallet.available_balance
            ),
            "lockedBalance": wallet.locked_balance,
            # Sprint 11.8 NanoROOT: параллельное дробное значение (nano).
            "lockedBalanceNano": _nano_or_fallback(
                wallet.locked_balance_nano, wallet.locked_balance
            ),
        },
        "missions": [
            {
                "id": mission.id,
                "slug": mission.slug,
                "missionType": mission.mission_type,
                # Эффективная мини-игра для экрана: у random-миссии — выбранная
                # при accept игра, у обычной — совпадает с missionType.
                "minigameType": _effective_minigame_type(
                    mission,
                    progress[mission.id].progress,
                ),
                "missionLayer": mission.mission_layer,
                "title": (
                    _resolve_mission_translation(mission, lang)["title"]
                ),
                "description": (
                    _resolve_mission_translation(mission, lang)["description"]
                ),
                "content": _inject_ar_object_type(
                    _localize_mission_content(mission, lang),
                    ar_object_type_by_mission_id.get(mission.id),
                ),
                "geoZoneId": mission.geo_zone_id,
                "arObjectId": mission.ar_object_id,
                "spawn": _extract_spawn_for_bootstrap(progress[mission.id]),
                "cipherSession": _serialize_cipher_session_for_bootstrap(
                    mission,
                    progress[mission.id],
                ),
                # Sprint Memory-2a: серверная сессия memory по аналогии с cipher
                # (gridSize/pairs/timeLimitSeconds); для других типов — None.
                "memorySession": _serialize_memory_session_for_bootstrap(
                    mission,
                    progress[mission.id],
                ),
                "impulseSession": _serialize_impulse_session_for_bootstrap(
                    mission,
                    progress[mission.id],
                ),
                "commutationSession": _serialize_commutation_session_for_bootstrap(
                    mission,
                    progress[mission.id],
                ),
                "laserSession": _serialize_laser_session_for_bootstrap(
                    mission,
                    progress[mission.id],
                ),
                "status": progress[mission.id].status,
                # Почему миссия открылась после провала предыдущей
                # (None — открыта обычным путём или ещё заблокирована).
                "unlockHint": _unlock_hint(mission),
                "attemptCount": progress[mission.id].attempt_count,
                "maxAttempts": max_attempts_by_mission[mission.id],
                "attemptDeadlineAt": (
                    ensure_utc(progress[mission.id].attempt_deadline_at).isoformat()
                    if progress[mission.id].attempt_deadline_at
                    else None
                ),
                # Публичные данные runtime policy: цена входа (atomic ROOT) и
                # требуемые ключи — фронт показывает их в карточке миссии ДО
                # accept. Для legacy-миссий без policy: entryRoot=null, requiredItems=[].
                "entryRoot": (
                    policies_by_mission[mission.id].entry_root_atomic
                    if mission.id in policies_by_mission
                    else None
                ),
                # Sprint 11.8 NanoROOT: параллельное дробное значение (nano).
                # entry_root_atomic — целое ROOT, переводим в nano.
                "entryRootNano": (
                    policies_by_mission[mission.id].entry_root_atomic * NANO_PER_ROOT
                    if mission.id in policies_by_mission
                    and policies_by_mission[mission.id].entry_root_atomic is not None
                    else None
                ),
                "requiredItems": (
                    [
                        {
                            "itemId": requirement_item["itemId"],
                            # Код ключа из CMS (Item.code, например TEST_KEY_003) —
                            # в карточке миссии показываем его, а не системный id.
                            "itemCode": item_codes_by_id.get(
                                requirement_item["itemId"]
                            ),
                            "quantity": requirement_item.get("quantity", 1),
                        }
                        for requirement_item in (
                            policies_by_mission[mission.id].required_items_json
                            or {}
                        ).get("items", [])
                        if isinstance(requirement_item, dict)
                        and requirement_item.get("itemId")
                    ]
                    if mission.id in policies_by_mission
                    else []
                ),
                # Публичные награды миссии: только то, что реально выводит
                # _grant_rewards (currency отдаётся только для ROOT — см.
                # ROOT_CURRENCY при awarding). Для миссий без наград — [].
                "rewards": [
                    {
                        "type": reward.reward_type,
                        "amount": reward.amount,
                        "itemId": reward.item_id,
                        # Код предмета из CMS (Item.code, например TEST_KEY_003) —
                        # его же показывает магазин. null у не-item наград и
                        # если предмет не найден.
                        "itemCode": (
                            item_codes_by_id.get(reward.item_id)
                            if reward.reward_type == "item" and reward.item_id
                            else None
                        ),
                    }
                    for reward in rewards_by_mission.get(mission.id, [])
                ],
                "startedAt": (
                    ensure_utc(progress[mission.id].started_at).isoformat()
                    if progress[mission.id].started_at
                    else None
                ),
                "completedAt": (
                    ensure_utc(progress[mission.id].completed_at).isoformat()
                    if progress[mission.id].completed_at
                    else None
                ),
                "executionTimeLimitSeconds": mission.execution_time_limit_seconds,
                "deadlineAt": (
                    ensure_utc(progress[mission.id].deadline_at).isoformat()
                    if progress[mission.id].deadline_at
                    else None
                ),
                "availableAgainAt": (
                    ensure_utc(progress[mission.id].available_again_at).isoformat()
                    if progress[mission.id].available_again_at
                    else None
                ),
                # Командные миссии (7.1): X/Y-счётчик состава в карточке.
                # sessionMemberCount — активные участники командной сессии
                # игрока на эту миссию; maxMembers — лимит состава из
                # validation_config.team.maxMembers. Для индивидуальных миссий
                # — 0 и null (validation_config наружу не отдаётся).
                "sessionMemberCount": (
                    session_member_count_by_mission.get(mission.id, 0)
                    if mission.mission_type == "team"
                    else 0
                ),
                "maxMembers": _team_max_members_from_config(mission),
                # sessionStatus / sessionCreatedAt (7.1): статус активной
                # командной сессии игрока ('collecting' | 'ready_to_start' |
                # 'active') и время её создания — клиент строит по нему окно
                # отказа (createdAt + 3 мин), как solo по startedAt. Для
                # индивидуальных миссий и без сессии — null.
                "sessionStatus": (
                    session_status_by_mission.get(mission.id)
                    if mission.mission_type == "team"
                    else None
                ),
                "sessionCreatedAt": (
                    session_created_at_by_mission.get(mission.id)
                    if mission.mission_type == "team"
                    else None
                ),
                # Sprint 8.x-4-refuse-fix: id активной командной сессии игрока
                # (team-session-...). Клиент передаёт его в leave_team_session
                # при отказе (карточка знает миссию, а эндпоинт ждёт id
                # сессии; mission.id туда передавать нельзя — он выглядит как
                # валидный UUID, но сессии не существует → 404).
                "sessionId": (
                    session_id_by_mission.get(mission.id)
                    if mission.mission_type == "team"
                    else None
                ),
                # Мой ready_at (момент оплаты взноса) в активной командной
                # сессии — клиент строит окно отказа с возвратом от него
                # (readyAt + 3 мин), как solo от startedAt. null — ещё не Ready
                # (не платил) или не командная миссия.
                "myReadyAt": (
                    session_my_ready_at_by_mission.get(mission.id)
                    if mission.mission_type == "team"
                    else None
                ),
            }
            for mission in missions
        ],
        "inventory": [
            _serialize_item(player_item, item)
            for player_item, item in inventory_rows
        ],
    }


def get_bootstrap(player_id: str, lang: str = "ru") -> dict:
    """Публичный bootstrap игрока.

    lang (Trans-4a) — желаемый язык контента миссий; невалидные/неизвестные
    значения безопасны: _resolve_mission_translation отдаёт оригинал (ru).
    """
    with SessionLocal.begin() as session:
        return _build_bootstrap(session, player_id, lang=lang)


def _normalize_text(value: str) -> str:
    return " ".join(value.casefold().strip().split())


def _serialize_cipher_session_for_bootstrap(
    mission: Mission,
    player_mission: PlayerMission,
) -> dict | None:
    """Sprint 8.17: публичные барабаны и правильный код для cipher-игры.

    correctCode отдаётся намеренно: cipher — игра на внимательность и
    скорость, а не на разгадку (docs/minigame-cipher.md, раздел 3) — код
    показывается игроку на экране. Проверка ответа при submit всё равно
    выполняется на сервере по progress.cipher_session.
    """
    if _effective_minigame_type(mission, player_mission.progress) != "cipher":
        return None
    session_data = (player_mission.progress or {}).get("cipher_session")
    if not isinstance(session_data, dict):
        return None
    drums = session_data.get("drums")
    correct_code = session_data.get("correct_code")
    if not isinstance(drums, list) or not isinstance(correct_code, list):
        return None
    return {
        "drums": drums,
        "correctCode": correct_code,
        # 8.17-timer: лимит времени на попытку (profile.settings.timeLimitSeconds,
        # прокинут через generate_session) доезжает до фронта.
        "timeLimitSeconds": session_data.get("timeLimitSeconds"),
    }


def _serialize_memory_session_for_bootstrap(
    mission: Mission,
    player_mission: PlayerMission,
) -> dict | None:
    """Sprint Memory-2a: публичная сессия memory для экрана мини-игры.

    Отдаём раскладку карточек (pairs) и размер сетки: memory — игра на память,
    сервер сверяет порядок открытий по progress.memory_session. Ключи ответа —
    camelCase, как у cipherSession (стиль публичного bootstrap).
    """
    if _effective_minigame_type(mission, player_mission.progress) != "memory":
        return None
    session_data = (player_mission.progress or {}).get("memory_session")
    if not isinstance(session_data, dict):
        return None
    pairs = session_data.get("pairs")
    grid_size = session_data.get("grid_size")
    if not isinstance(pairs, list) or not isinstance(grid_size, int):
        return None
    if grid_size <= 0 or len(pairs) != grid_size * grid_size:
        return None
    return {
        "gridSize": grid_size,
        "pairs": pairs,
        "timeLimitSeconds": session_data.get("time_limit_seconds"),
    }


def _serialize_impulse_session_for_bootstrap(
    mission: Mission,
    player_mission: PlayerMission,
) -> dict | None:
    """Публичная сессия impulse: последовательность, поле и скорость показа.

    sequence отдаётся намеренно: игрок должен увидеть вспышки (как correctCode
    у cipher). Сервер сверяет ответ с progress.impulse_session, поэтому клиент
    не может подменить проверку.
    """
    if _effective_minigame_type(mission, player_mission.progress) != "impulse":
        return None
    session_data = (player_mission.progress or {}).get("impulse_session")
    if not isinstance(session_data, dict):
        return None
    sequence = session_data.get("sequence")
    node_count = session_data.get("node_count")
    if not isinstance(sequence, list) or not sequence:
        return None
    if not isinstance(node_count, int) or node_count <= 0:
        return None
    return {
        "sequence": sequence,
        "nodeCount": node_count,
        "flashDurationMs": session_data.get("flash_duration_ms"),
        "gapMs": session_data.get("gap_ms"),
        "timeLimitSeconds": session_data.get("time_limit_seconds"),
    }


def _serialize_commutation_session_for_bootstrap(
    mission: Mission,
    player_mission: PlayerMission,
) -> dict | None:
    """Публичная сессия commutation: базовые связи и стартовые повороты.

    base — рёбра-маски остовного дерева; startRotation — перемешанные повороты.
    Решение (повороты, соединяющие IN→OUT) клиенту не отдаётся.
    """
    if _effective_minigame_type(mission, player_mission.progress) != "commutation":
        return None
    session_data = (player_mission.progress or {}).get("commutation_session")
    if not isinstance(session_data, dict):
        return None
    grid_size = session_data.get("grid_size")
    base = session_data.get("base")
    start_rotation = session_data.get("start_rotation")
    if not isinstance(grid_size, int) or grid_size not in (4, 5, 6):
        return None
    total = grid_size * grid_size
    if not isinstance(base, list) or len(base) != total:
        return None
    if not isinstance(start_rotation, list) or len(start_rotation) != total:
        return None
    return {
        "gridSize": grid_size,
        "base": base,
        "startRotation": start_rotation,
        "timeLimitSeconds": session_data.get("time_limit_seconds"),
    }


def _serialize_laser_session_for_bootstrap(
    mission: Mission,
    player_mission: PlayerMission,
) -> dict | None:
    """Публичная сессия laser: поле, источник/приёмник и стартовые ориентации.

    Позиции зеркал и их стартовые ориентации; решение (solution) клиенту не
    отдаётся, проверка траектории идёт на сервере по progress.laser_session.
    """
    if _effective_minigame_type(mission, player_mission.progress) != "laser":
        return None
    session_data = (player_mission.progress or {}).get("laser_session")
    if not isinstance(session_data, dict):
        return None
    grid_size = session_data.get("grid_size")
    source_row = session_data.get("source_row")
    target_row = session_data.get("target_row")
    mirrors = session_data.get("mirrors")
    initial = session_data.get("initial")
    if not isinstance(grid_size, int) or grid_size not in (5, 6, 7):
        return None
    if not isinstance(source_row, int) or not (0 <= source_row < grid_size):
        return None
    if not isinstance(target_row, int) or not (0 <= target_row < grid_size):
        return None
    if not isinstance(mirrors, list) or not mirrors:
        return None
    if not isinstance(initial, list) or len(initial) != len(mirrors):
        return None
    public_mirrors: list[dict] = []
    for mirror in mirrors:
        if not isinstance(mirror, dict):
            return None
        row = mirror.get("row")
        col = mirror.get("col")
        if not isinstance(row, int) or not isinstance(col, int):
            return None
        if not (0 <= row < grid_size and 0 <= col < grid_size):
            return None
        public_mirrors.append({"row": row, "col": col})
    return {
        "gridSize": grid_size,
        "sourceRow": source_row,
        "targetRow": target_row,
        "mirrors": public_mirrors,
        "initial": initial,
        "timeLimitSeconds": session_data.get("time_limit_seconds"),
    }


def _validate_submission(
    mission: Mission,
    answer: str | None,
    sequence: list[str] | list[int] | None,
    player_mission: PlayerMission | None = None,
) -> bool:
    """
    Проверяет закрытую часть ответа исключительно на сервере.

    Для обычных валидаторов источник истины — mission.validation_config
    (правила из CMS). Для cipher_match (Sprint 8.17, шаг 6) правильный код
    генерируется при accept и хранится в progress.cipher_session;
    validation_config.correctCombination больше не используется.
    """
    validator = mission.validation_config.get("validator")

    if validator == "normalized_text_match":
        if not isinstance(answer, str):
            return False

        accepted_answers = mission.validation_config.get("acceptedAnswers", [])
        normalized_answer = _normalize_text(answer)

        return any(
            normalized_answer == _normalize_text(expected)
            for expected in accepted_answers
            if isinstance(expected, str)
        )

    if validator == "ordered_blocks_match":
        correct_sequence = mission.validation_config.get("correctSequence", [])

        return (
            isinstance(sequence, list)
            and all(isinstance(block, str) for block in sequence)
            and sequence == correct_sequence
        )

    if validator == "cipher_match":
        handler = get_handler("cipher")
        if handler is None:
            return False
        session_data = None
        if player_mission is not None:
            session_data = (player_mission.progress or {}).get("cipher_session")
        return handler.validate_submission(session_data=session_data, sequence=sequence)

    if validator == "memory_match":
        # Sprint Memory-2a: порядок открытий сверяется с сессией, созданной при
        # accept (progress.memory_session); validation_config не используется.
        handler = get_handler("memory")
        if handler is None:
            return False
        session_data = None
        if player_mission is not None:
            session_data = (player_mission.progress or {}).get("memory_session")
        return handler.validate_submission(session_data=session_data, sequence=sequence)

    if validator == "impulse_match":
        # Impulse: порядок вспышек сверяется с серверной сессией, созданной при
        # accept (progress.impulse_session); validation_config не используется.
        handler = get_handler("impulse")
        if handler is None:
            return False
        session_data = None
        if player_mission is not None:
            session_data = (player_mission.progress or {}).get("impulse_session")
        return handler.validate_submission(session_data=session_data, sequence=sequence)

    if validator == "commutation_match":
        # Commutation: повороты плиток сверяются с серверной схемой, созданной
        # при accept (progress.commutation_session); validation_config не читается.
        handler = get_handler("commutation")
        if handler is None:
            return False
        session_data = None
        if player_mission is not None:
            session_data = (player_mission.progress or {}).get("commutation_session")
        return handler.validate_submission(session_data=session_data, sequence=sequence)

    if validator == "laser_match":
        # Laser: ориентации зеркал сверяются с траекторией луча по серверной
        # схеме, созданной при accept (progress.laser_session).
        handler = get_handler("laser")
        if handler is None:
            return False
        session_data = None
        if player_mission is not None:
            session_data = (player_mission.progress or {}).get("laser_session")
        return handler.validate_submission(session_data=session_data, sequence=sequence)

    if validator == "random_match":
        # Random: проверяет выбранная при accept игра; диспетчеризация по
        # progress.random_minigame.game_type.
        if player_mission is None:
            return False
        selected = _selected_random_game(player_mission.progress)
        if selected is None:
            return False
        game_type, _profile_id = selected
        handler = get_handler(game_type)
        session_key = _minigame_session_progress_key(game_type)
        if handler is None or session_key is None:
            return False
        session_data = (player_mission.progress or {}).get(session_key)
        return handler.validate_submission(session_data=session_data, sequence=sequence)

    return False


def _award_mission_rewards(
    session: Session,
    player_id: str,
    mission: Mission,
    *,
    reference_id: str | None = None,
    mission_run_id: str | None = None,
    attempt_number: int | None = None,
    attempt_count_before: int | None = None,
) -> dict:
    """
    Выдаёт награды в той же транзакции, что и completion миссии.

    ROOT защищён на уровне БД уникальным индексом:
    wallet_id + reference_type + reference_id.

    Item-награды защищены immutable-событием PlayerItemAward: уникальный
    ключ (player_id, mission_id, reward_id, reference_id) не даёт выдать
    одну строку награды за один прогон дважды (повторный submit и
    параллельная гонка). PlayerItem.quantity — кэш поверх этих выдач.

    reference_id — чем помечаем проводку: для solo это миссия
    (mission.id), для team — сессия (team_session.id), чтобы одну
    командную миссию можно было награждать в каждой новой сессии.
    По умолчанию mission.id (solo, поведение не меняется).

    mission_run_id — линк на MissionRun (для team), для solo None;
    при непустом значении попадает в metadata_json credit-проводки.

    attempt_number — 1-базовый номер попытки в текущем проходе
    (None для team/admin-флоу). Задаёт per-attempt множитель ROOT-награды
    по attemptMultipliers опубликованной runtime-policy миссии
    (Sprint 8.14, шаг 4). При None/без policy награда не масштабируется.
    Значение и выбранный factor фиксируются в metadata_json проводки.

    attempt_count_before — число попыток ДО текущего submit (0 — успех
    с первой попытки захода). Используется per-run guard'ом fallback-ключа:
    ключ выдаётся наградой, только если в ЭТОМ заходе провала не было.
    """
    if reference_id is None:
        reference_id = mission.id
    rewards = session.scalars(
        select(MissionReward)
        .where(MissionReward.mission_id == mission.id)
        .order_by(MissionReward.sort_order, MissionReward.id)
    ).all()

    wallet = _get_root_wallet_for_update(session, player_id)
    awarded_root = 0
    awarded_items: list[dict] = []

    # Sprint 8.14 (шаг 4): per-attempt reward multiplier. Множитель выбирается
    # по номеру попытки в текущем проходе (1-базовый): attempt 1 → 1.0,
    # attempt 2 → 0.5, attempt 3 → 0.25. Источник — attemptMultipliers
    # опубликованной runtime-policy миссии (policy собирается на шаге 4 из
    # System Settings missions.default_attempt_reward_multipliers).
    # Без attempt_number / policy / multipliers награда не масштабируется.
    # MULTIPLIER_SCALE = 1_000_000 (runtime_policy_contract, не экспортируется).
    factor = 1_000_000
    if attempt_number is not None and attempt_number >= 1:
        policy = _get_published_runtime_policy(session, mission.id)
        if policy is not None:
            reward_policy = policy.reward_policy_json or {}
            multipliers_raw = reward_policy.get("attemptMultipliers")
            if multipliers_raw:
                try:
                    scaled = scaled_attempt_multipliers(reward_policy)
                    index = attempt_number - 1
                    if 0 <= index < len(scaled):
                        factor = scaled[index]
                except Exception:
                    factor = 1_000_000

    for reward in rewards:
        if reward.reward_type == "currency":
            currency = reward.reward_value.get("currency")

            if currency != ROOT_CURRENCY or not reward.amount or reward.amount <= 0:
                continue

            existing_transaction = session.scalar(
                select(WalletTransaction).where(
                    WalletTransaction.wallet_id == wallet.id,
                    WalletTransaction.reference_type == "mission_reward",
                    WalletTransaction.reference_id == reference_id,
                )
            )

            if existing_transaction is not None:
                continue

            # Sprint 8.14 (шаг 4): ROOT-награда масштабируется множителем
            # попытки (factor — целый, 1_000_000 == 1.0). Дробные доли
            # округляются вниз; нулевая/отрицательная сумма не проводит запись.
            base_amount = reward.amount
            scaled_amount = base_amount * factor // 1_000_000
            if scaled_amount <= 0:
                continue

            _add_wallet_nano(wallet, scaled_amount * NANO_PER_ROOT)
            awarded_root += scaled_amount

            metadata_json: dict = {
                "missionId": mission.id,
                "missionSlug": mission.slug,
                "rewardId": reward.id,
            }
            if mission_run_id is not None:
                metadata_json["missionRunId"] = mission_run_id
            # Сольная награда: фиксируем номер попытки и применённый
            # множитель. Для team/admin (attempt_number=None) ключи не пишем,
            # чтобы не менять форму их metadata_json.
            if attempt_number is not None:
                metadata_json["attemptNumber"] = attempt_number
                metadata_json["multiplierScale"] = factor

            session.add(
                WalletTransaction(
                    id=_new_id("wallet-transaction"),
                    wallet_id=wallet.id,
                    amount=scaled_amount,
                    amount_nano=scaled_amount * NANO_PER_ROOT,
                    balance_after=wallet.available_balance,
                    balance_after_nano=wallet.available_balance_nano,
                    transaction_type="credit",
                    reason=f"Mission reward: {mission.slug}",
                    reference_type="mission_reward",
                    reference_id=reference_id,
                    metadata_json=metadata_json,
                )
            )

        elif reward.reward_type == "item" and reward.item_id:
            item = session.get(Item, reward.item_id)

            if item is None:
                raise MissionEngineError(
                    500,
                    "Награда миссии ссылается на отсутствующий предмет.",
                )

            # Sprint 8.14/8.16 (fix): если это fallback-ключ миссии (published
            # item с KeyRules) и он уже зарезервирован в магазине на ЭТУ
            # миссию — НЕ выдавать наградой. Per-key XOR per-run: каждый ключ
            # миссии либо награда (успех с 1-й попытки), либо магазин (в
            # текущем заходе первая попытка провалена).
            # Sprint 8.16: у миссии может быть несколько ключей-наград —
            # проверяем резервацию конкретного item, а не только первого.
            # attempt_count_before > 0 ⟺ в текущем заходе уже был провал.
            failed_before_in_run = (
                attempt_count_before is not None and attempt_count_before > 0
            )
            has_key_rules = (
                session.scalar(select(KeyRules).where(KeyRules.item_id == item.id))
                is not None
            )
            if (
                failed_before_in_run
                and has_key_rules
                and is_key_reserved_for_player(
                    session,
                    player_id,
                    mission.id,
                    item_id=item.id,
                )
            ):
                continue  # ключ уже в магазине

            quantity = reward.amount or 1

            # B2: immutable award event — item-награда идемпотентна по
            # (player_id, mission_id, reward_id, reference_id). В solo это
            # выполняется под row-lock PlayerMission; уникальный ключ
            # player_item_awards — DB-level барьер для всех путей награды.
            existing_award = session.scalar(
                select(PlayerItemAward.id).where(
                    PlayerItemAward.player_id == player_id,
                    PlayerItemAward.mission_id == mission.id,
                    PlayerItemAward.reward_id == reward.id,
                    PlayerItemAward.reference_id == reference_id,
                )
            )
            if existing_award is not None:
                continue

            session.add(
                PlayerItemAward(
                    id=_new_id("player-item-award"),
                    player_id=player_id,
                    mission_id=mission.id,
                    reward_id=reward.id,
                    item_id=reward.item_id,
                    reference_id=reference_id,
                    quantity=quantity,
                )
            )

            player_item = session.scalar(
                select(PlayerItem).where(
                    PlayerItem.player_id == player_id,
                    PlayerItem.item_id == reward.item_id,
                )
            )

            if player_item is None:
                player_item = PlayerItem(
                    id=_new_id("player-item"),
                    player_id=player_id,
                    item_id=reward.item_id,
                    quantity=quantity,
                    obtained_from_type="mission",
                    obtained_from_id=reference_id,
                )
                session.add(player_item)
            else:
                player_item.quantity += quantity

            awarded_items.append(
                {
                    "id": item.id,
                    "code": item.code,
                    "title": item.title,
                    "quantity": quantity,
                }
            )

    session.flush()

    # Sprint Referral R-6: реферальный бонус — побочный эффект награды.
    # SAVEPOINT + try/except: провал бонуса не ломает уже выданную награду
    # миссии (упавший flush отравил бы транзакцию — PendingRollbackError на
    # commit; ровно та же схема, что у player_events ниже). Вызывается только
    # если ROOT реально начислен: без earned-кредита порог недостижим.
    if awarded_root > 0:
        try:
            # Lazy импорт: referral_service импортирует _get_root_wallet_for_update
            # и _new_id из этого модуля — top-level импорт дал бы цикл.
            from app.referral_service import check_and_reward

            with session.begin_nested():
                check_and_reward(session, player_id)
        except Exception:  # noqa: BLE001 — бонус не важнее награды миссии
            logger.warning(
                "referral check_and_reward failed for player %s",
                player_id,
                exc_info=True,
            )

    return {
        "root": awarded_root,
        "items": awarded_items,
    }


def _apply_entry_debit(
    session: Session,
    *,
    player_id: str,
    mission: Mission,
    root_debit: int,
    requirements: list[dict],
    reference_id: str,
    mission_run_id: str | None = None,
) -> None:
    """Ядро списания entry-ресурсов (ROOT + расходуемые ключи).

    Источник правил — вызывающий код:
    - solo-путь: _consume_entry_resources читает policy;
    - team-путь: team_missions_service читает validation_config.economy.

    Идемпотентность:
    - ROOT: unique (wallet_id, reference_type=ENTRY_DEBIT_REFERENCE_TYPE,
      reference_id=reference_id);
    - Ключи: unique (player_item_id, event_type=ENTRY_ITEM_EVENT_TYPE,
      reference_type=ENTRY_ITEM_REFERENCE_TYPE, reference_id=reference_id).

    reference_id:
    - solo → "<player_mission.id>_entry_<entry_count>" (per-run;
      Sprint 8.14 fix: entry_count инкрементится на каждом новом accept,
      поэтому после провала/успеха повторный заход списывает entry заново)
    - team → team_session.id

    Порядок: 1) баланс ROOT, 2) наличие/количество PlayerItem,
    3) Item.status == published, 4) debit ROOT, 5) списание ключей.
    amount в WalletTransaction всегда положительный, направление задаёт
    transaction_type ("debit"). balance_after = баланс после списания.
    Любая ошибка всплывает MissionEngineError → транзакция откатывается целиком.

    policy (если есть) ищется только для audit-метаданных
    (policyId/policyVersion); правила списания приходят от вызывающего кода.
    """
    wallet = _get_root_wallet_for_update(session, player_id)

    metadata: dict = {
        "missionId": mission.id,
        "missionSlug": mission.slug,
    }
    policy = _get_published_runtime_policy(session, mission.id)
    if policy is not None:
        metadata["policyId"] = policy.id
        metadata["policyVersion"] = policy.version
    if mission_run_id is not None:
        metadata["missionRunId"] = mission_run_id

    # 1. ROOT: вход запрещён, пока не хватает баланса.
    # Сверяем в nanoROOT (источник истины): legacy `available_balance` —
    # округлённый вниз целый ROOT и может разойтись с nano.
    if root_debit > 0 and _wallet_balance_nano(wallet) < root_debit * NANO_PER_ROOT:
        raise MissionEngineError(409, "Недостаточно ROOT для взятия миссии.")

    # 2. Ключи: наличие PlayerItem и достаточное количество (AND-семантика).
    player_items: dict[str, PlayerItem] = {}
    for requirement in requirements:
        item_id = requirement["itemId"]
        required_quantity = requirement["quantity"]

        player_item = session.scalar(
            select(PlayerItem).where(
                PlayerItem.player_id == player_id,
                PlayerItem.item_id == item_id,
            )
        )
        if player_item is None or player_item.quantity < required_quantity:
            raise MissionEngineError(
                409,
                "Недостаточно ключей для взятия миссии.",
            )
        player_items[item_id] = player_item

    # 3. Lifecycle Item: повторная проверка на start (контракт policy).
    for requirement in requirements:
        item = session.get(Item, requirement["itemId"])
        if item is None or item.status != "published":
            raise MissionEngineError(409, "Ключ недоступен.")

    # 4. ROOT debit (идемпотентно по уникальному индексу wallet+reference).
    if root_debit > 0:
        existing_debit = session.scalar(
            select(WalletTransaction.id).where(
                WalletTransaction.wallet_id == wallet.id,
                WalletTransaction.reference_type == ENTRY_DEBIT_REFERENCE_TYPE,
                WalletTransaction.reference_id == reference_id,
            )
        )
        if existing_debit is None:
            _add_wallet_nano(wallet, -root_debit * NANO_PER_ROOT)
            session.add(
                WalletTransaction(
                    id=_new_id("wallet-transaction"),
                    wallet_id=wallet.id,
                    amount=root_debit,
                    amount_nano=root_debit * NANO_PER_ROOT,
                    balance_after=wallet.available_balance,
                    balance_after_nano=wallet.available_balance_nano,
                    transaction_type="debit",
                    reason=f"Mission entry debit: {mission.slug}",
                    reference_type=ENTRY_DEBIT_REFERENCE_TYPE,
                    reference_id=reference_id,
                    metadata_json=metadata,
                )
            )

    # 5. Списание ключей: только is_consumable=True; остальные уже проверены.
    for requirement in requirements:
        item_id = requirement["itemId"]

        rule = session.scalar(
            select(KeyRules).where(KeyRules.item_id == item_id)
        )
        # Нет записи KeyRules — дефолт модели: ключ расходуется.
        if rule is not None and not rule.is_consumable:
            continue

        player_item = player_items[item_id]
        required_quantity = requirement["quantity"]

        existing_event = session.scalar(
            select(InventoryEvent.id).where(
                InventoryEvent.player_item_id == player_item.id,
                InventoryEvent.event_type == ENTRY_ITEM_EVENT_TYPE,
                InventoryEvent.reference_type == ENTRY_ITEM_REFERENCE_TYPE,
                InventoryEvent.reference_id == reference_id,
            )
        )
        if existing_event is not None:
            continue

        player_item.quantity -= required_quantity
        session.add(
            InventoryEvent(
                id=_new_id("inventory-event"),
                player_item_id=player_item.id,
                mission_run_id=mission_run_id,
                event_type=ENTRY_ITEM_EVENT_TYPE,
                quantity_delta=-required_quantity,
                reference_type=ENTRY_ITEM_REFERENCE_TYPE,
                reference_id=reference_id,
                metadata_json={
                    **metadata,
                    "itemId": item_id,
                },
            )
        )

    # Явный flush: поверхность ошибок идемпотентности до commit,
    # чтобы retry-цикл submit_mission увидел IntegrityError без частичных записей.
    session.flush()


def _consume_entry_resources(
    session: Session,
    player_id: str,
    mission: Mission,
    player_mission: PlayerMission,
) -> None:
    """Solo-обёртка над _apply_entry_debit (источник — runtime policy)."""
    policy = _get_published_runtime_policy(session, mission.id)
    if policy is None:
        return

    requirements = policy.required_items_json.get("items", [])
    root_debit = policy.entry_root_atomic

    # Sprint 8.14 (fix): per-run reference_id для entry, чтобы повторный заход
    # списывал цену входа заново (unique index не блокировал). entry_count
    # инкрементится при каждом НОВОМ accept (см. _accept_mission_once) →
    # каждый заход (в т.ч. после провала → кулдауна) получает уникальный
    # "<player_mission.id>_entry_<entry_count>". Внутри одного захода retry
    # использует тот же reference_id → второй debit не создаётся.
    entry_reference_id = f"{player_mission.id}_entry_{player_mission.entry_count}"
    _apply_entry_debit(
        session,
        player_id=player_id,
        mission=mission,
        root_debit=root_debit,
        requirements=requirements,
        reference_id=entry_reference_id,
        mission_run_id=None,
    )


# Sprint Memory-2a: ключ сессии мини-игры в PlayerMission.progress по game_type.
# Cipher-ключ остаётся прежним ("cipher_session") — обратная совместимость с
# уже выданными сессиями, тестами и team-сервисом.
MINIGAME_SESSION_PROGRESS_KEYS: dict[str, str] = {
    "cipher": "cipher_session",
    "memory": "memory_session",
    "impulse": "impulse_session",
    "commutation": "commutation_session",
    "laser": "laser_session",
}

# Ключ выбранной игры random-миссии в PlayerMission.progress.
# {"game_type": "cipher", "profile_id": "minigame-profile-..."}
RANDOM_MINIGAME_SELECTION_KEY = "random_minigame"


def _selected_random_game(
    progress: dict | None,
) -> tuple[str, str] | None:
    """Вернуть (game_type, profile_id) выбранной случайной игры или None."""
    selected = (progress or {}).get(RANDOM_MINIGAME_SELECTION_KEY)
    if not isinstance(selected, dict):
        return None
    game_type = selected.get("game_type")
    profile_id = selected.get("profile_id")
    if not isinstance(game_type, str) or game_type not in MINIGAME_MISSION_TYPES:
        return None
    if not isinstance(profile_id, str) or not profile_id:
        return None
    return game_type, profile_id


def _effective_minigame_type(
    mission: Mission,
    progress: dict | None,
) -> str | None:
    """Игра, которая реально идёт у игрока: у random — выбранная в progress."""
    if mission.mission_type == "random":
        selected = _selected_random_game(progress)
        return selected[0] if selected is not None else None
    if mission.mission_type in MINIGAME_MISSION_TYPES:
        return mission.mission_type
    return None


def _minigame_session_progress_key(mission_type: str) -> str | None:
    """Ключ PlayerMission.progress, в котором живёт сессия мини-игры.

    None — для типа миссии серверной сессии нет (text_answer / code_repair / team).
    """
    return MINIGAME_SESSION_PROGRESS_KEYS.get(mission_type)


def _attempt_time_limit_seconds(
    mission: Mission, progress: dict | None
) -> int | None:
    """Лимит одной попытки мини-игры из выданной серверной сессии.

    Ключи в сессии задаёт MinigameHandler.generate_session: cipher —
    "timeLimitSeconds" (camelCase, как в публичном bootstrap), memory —
    "time_limit_seconds" (snake_case, исторический ключ). None — лимита нет
    (legacy-миссия или не задан в MinigameProfile) → attempt_deadline_at не
    ставится. Значение уже клэмпнуто хендлером до 1..3600, здесь только
    приведение типа и защита от мусора.
    """
    effective_type = _effective_minigame_type(mission, progress)
    session_key = (
        _minigame_session_progress_key(effective_type)
        if effective_type is not None
        else None
    )
    if session_key is None:
        return None
    session_data = (progress or {}).get(session_key)
    if not isinstance(session_data, dict):
        return None
    raw = session_data.get("timeLimitSeconds")
    if raw is None:
        raw = session_data.get("time_limit_seconds")
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return None
    return value if value >= 1 else None


def _resolve_minigame_settings(session: Session, mission: Mission) -> dict:
    """Sprint 8.17.15: параметры мини-игры.

    Приоритет:
      1. Если у миссии есть minigame_profile_id и профиль published —
         берём profile.settings.
      2. Иначе (нет профиля / draft / archived) — legacy content.ui.
    Возврат: dict параметров для handler.generate_session(settings).
    """
    profile_id = getattr(mission, "minigame_profile_id", None)
    if profile_id:
        profile = session.get(MinigameProfile, profile_id)
        if profile is not None and profile.status == "published":
            return dict(profile.settings or {})
    return dict((mission.content or {}).get("ui", {}))


def _random_profile_candidates(
    session: Session,
    mission: Mission,
) -> list[MinigameProfile]:
    """Опубликованные профили из набора random-миссии."""
    profile_ids = mission.random_minigame_profile_ids or []
    if not isinstance(profile_ids, list):
        return []
    candidates: list[MinigameProfile] = []
    for profile_id in profile_ids:
        if not isinstance(profile_id, str):
            continue
        profile = session.get(MinigameProfile, profile_id)
        if (
            profile is not None
            and profile.status == "published"
            and profile.game_type in MINIGAME_MISSION_TYPES
        ):
            candidates.append(profile)
    return candidates


def _selected_random_profile(
    session: Session,
    mission: Mission,
    player_mission: PlayerMission,
) -> MinigameProfile | None:
    """Профиль уже выбранной игры для random-миссии (один раз на миссию)."""
    selected = _selected_random_game(player_mission.progress)
    if selected is None:
        return None
    game_type, profile_id = selected
    profile = session.get(MinigameProfile, profile_id)
    if profile is None or profile.game_type != game_type:
        return None
    return profile


def _generate_minigame_session(
    session: Session,
    mission: Mission,
    player_mission: PlayerMission,
    *,
    force_new_random: bool,
) -> bool:
    """Сгенерировать сессию мини-игры и сохранить её в progress.

    Для random-миссии: force_new_random=True — выбрать новую игру (accept),
    False — использовать уже выбранную (ретраи/синхронизация). Возврат False,
    если генерация невозможна (нет профиля/хендлера). Прогресс не меняется при
    False.
    """
    progress = dict(player_mission.progress or {})
    if mission.mission_type == "random":
        profile = None
        if not force_new_random:
            profile = _selected_random_profile(session, mission, player_mission)
        if profile is None:
            candidates = _random_profile_candidates(session, mission)
            if not candidates:
                return False
            profile = random.choice(candidates)
        game_type = profile.game_type
        settings = dict(profile.settings or {})
        selection: dict | None = {
            "game_type": game_type,
            "profile_id": profile.id,
        }
    else:
        game_type = mission.mission_type
        settings = _resolve_minigame_settings(session, mission)
        selection = None

    handler = get_handler(game_type)
    session_key = _minigame_session_progress_key(game_type)
    if handler is None or session_key is None:
        return False

    session_data = handler.generate_session(settings)
    for other_key in MINIGAME_SESSION_PROGRESS_KEYS.values():
        if other_key != session_key:
            progress.pop(other_key, None)
    progress[session_key] = session_data

    if selection is not None:
        progress[RANDOM_MINIGAME_SELECTION_KEY] = selection
    else:
        # У обычной миссии не должно оставаться random-выбора.
        progress.pop(RANDOM_MINIGAME_SELECTION_KEY, None)
    player_mission.progress = progress
    return True


def _solo_proof_mode_enforced(session: Session) -> bool:
    """Sprint 8.5-2b: включён ли гейт CMS ``geo.solo_proof_mode=enforce``.

    Нет записи / статус не active / значение не ``enforce`` -> False
    (default off: старые клиенты и тесты без ключа не затрагиваются).
    """
    setting = session.get(SystemSetting, "geo.solo_proof_mode")
    if setting is None or setting.status != ACTIVE_SETTING_STATUS:
        return False
    return setting.value_json == "enforce"


def _anticheat_settings(session: Session) -> dict[str, Any]:
    """Sprint 8.9.e-4: CMS geo.anticheat_* -> активная запись -> default
    каталога -> константа. Один SELECT IN (4 ключа); границы гарантирует
    каталог (system_settings_catalog), здесь они не валидируются.
    """
    from app.geo_anticheat import (
        ANTICHEAT_ACCURACY_MIN_METERS,
        ANTICHEAT_MAX_SPEED_KMH,
        ANTICHEAT_MIN_ELAPSED_SECONDS,
        ANTICHEAT_MODE,
    )
    from app.system_settings_catalog import get_definition

    keys = (
        "geo.anticheat_mode",
        "geo.anticheat_max_speed_kmh",
        "geo.anticheat_min_elapsed_seconds",
        "geo.anticheat_accuracy_min_meters",
    )
    rows = {
        row.key: row
        for row in session.scalars(
            select(SystemSetting).where(SystemSetting.key.in_(keys))
        ).all()
    }

    def _int(key: str, fallback: int) -> int:
        row = rows.get(key)
        if row is not None and row.status == ACTIVE_SETTING_STATUS:
            value = row.value_json
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                return value
        definition = get_definition(key)
        if (
            definition is not None
            and isinstance(definition.default_value, int)
            and not isinstance(definition.default_value, bool)
        ):
            return definition.default_value
        return fallback

    def _mode() -> str:
        # B7 (Security-Audit): значение "enforce" переименовано в "review" —
        # режим никогда не блокировал, только писал флаг и ставил review.
        # Старые настройки "enforce" читаются как "review" (совместимость).
        def _normalize(value: object) -> str | None:
            if value == "enforce":
                return "review"
            if value in ("off", "flag", "review"):
                return str(value)
            return None

        row = rows.get("geo.anticheat_mode")
        if row is not None and row.status == ACTIVE_SETTING_STATUS:
            normalized = _normalize(row.value_json)
            if normalized is not None:
                return normalized
        definition = get_definition("geo.anticheat_mode")
        if definition is not None:
            normalized = _normalize(definition.default_value)
            if normalized is not None:
                return normalized
        return ANTICHEAT_MODE

    return {
        "mode": _mode(),
        "max_speed_kmh": _int(
            "geo.anticheat_max_speed_kmh", ANTICHEAT_MAX_SPEED_KMH
        ),
        "min_elapsed_seconds": _int(
            "geo.anticheat_min_elapsed_seconds", ANTICHEAT_MIN_ELAPSED_SECONDS
        ),
        "accuracy_min_meters": _int(
            "geo.anticheat_accuracy_min_meters", ANTICHEAT_ACCURACY_MIN_METERS
        ),
    }


def _submit_mission_once(
    player_id: str,
    mission_id: str,
    answer: str | None = None,
    sequence: list[str] | None = None,
) -> dict:
    """Проверить попытку, завершить миссию и атомарно выдать награды."""
    with SessionLocal.begin() as session:
        _ensure_player(session, player_id)

        submitted = answer is not None or sequence is not None

        def _record_submit_failed(reason: str, attempt_count: int) -> None:
            try:
                from app.player_events import record_player_event

                memory_session = (player_mission.progress or {}).get(
                    "memory_session"
                )
                memory_pairs = (
                    memory_session.get("pairs")
                    if isinstance(memory_session, dict)
                    else None
                )

                with session.begin_nested():
                    record_player_event(
                        session,
                        player_id,
                        "mission.submit_failed",
                        payload={
                            "missionId": mission_id,
                            "reason": reason,
                            "attemptCount": attempt_count,
                            "submitted": submitted,
                            "sequence": sequence,
                            "memory_pairs": memory_pairs,
                        },
                        correlation_id=None,
                    )
            except Exception as error:  # noqa: BLE001 — лог не важнее submit
                logger.warning("player_event mission.submit_failed failed: %s", error)

        mission = session.scalar(
            select(Mission).where(
                Mission.id == mission_id,
                Mission.status == "published",
            )
        )

        if mission is None:
            raise MissionEngineError(404, "Опубликованная миссия не найдена.")

        if mission.mission_type == "team":
            raise MissionEngineError(
                409,
                "Team Mission требует отдельного geo/team runtime API.",
            )

        # Sprint 8.5-2b: solo location-proof gate (CMS geo.solo_proof_mode).
        # Default off — старые клиенты и тесты без ключа не затрагиваются.
        # getattr: unit-тесты движка используют SimpleNamespace-фейки миссий.
        if _solo_proof_mode_enforced(session) and getattr(
            mission, "geo_zone_id", None
        ) is not None:
            from app.geo_location_proof import has_fresh_verified_proof

            gate_zone = session.get(GeoZone, mission.geo_zone_id)
            if gate_zone is not None and gate_zone.slug:
                if not has_fresh_verified_proof(
                    session,
                    player_id=player_id,
                    zone_id=gate_zone.slug,
                ):
                    raise MissionEngineError(
                        409,
                        "Подтвердите присутствие в локации (location proof).",
                    )

        # Sprint 8.x-attempt-deadline-fix: снимок ДО sync. Sync авто-истекает
        # просроченную попытку (строки 326-365) и мутирует этот же объект
        # (flush в 412) — после вызова отличить «попытку сжёг sync» от
        # «игрок прислал неверный ответ» невозможно. Сохраняем только bool.
        _pm_before_sync = session.scalars(
            select(PlayerMission).where(
                PlayerMission.player_id == player_id,
                PlayerMission.mission_id == mission_id,
            )
        ).first()
        attempt_overdue_in_sync = bool(
            _pm_before_sync is not None
            and _pm_before_sync.status == "in_progress"
            and _pm_before_sync.attempt_deadline_at is not None
            and ensure_utc(_pm_before_sync.attempt_deadline_at)
            + timedelta(seconds=ATTEMPT_DEADLINE_GRACE_SECONDS)
            < _utcnow()
        )
        # Таймер 2 (общий дедлайн миссии): если время вышло ДО sync, sync
        # мог перевести миссию в expired (или сразу в available после
        # перерыва). Запоминаем это, чтобы поздний submit не «воскресил»
        # миссию и не принял ответ после дедлайна.
        mission_deadline_expired_in_sync = bool(
            _pm_before_sync is not None
            and _pm_before_sync.status == "in_progress"
            and _pm_before_sync.deadline_at is not None
            and ensure_utc(_pm_before_sync.deadline_at) < _utcnow()
        )

        progress = _synchronize_player_missions(session, player_id)
        player_mission = progress[mission.id]

        # B2: row-lock ДО проверки статуса и начисления. Второй параллельный
        # submit сериализуется здесь и после коммита первого увидит
        # status='completed' -> alreadyCompleted без повторной награды.
        _lock_player_mission_for_update(session, player_mission)

        if player_mission.status == "cancelled":
            raise MissionEngineError(
                409,
                "Миссия отменена администратором.",
            )

        if player_mission.status == "locked":
            raise MissionEngineError(
                403,
                "Миссия заблокирована: сначала завершите обязательные задания.",
            )

        if player_mission.status == "completed":
            return {
                "accepted": True,
                "alreadyCompleted": True,
                "missionId": mission.id,
                "missionStatus": "completed",
                "awarded": {
                    "root": 0,
                    "items": [],
                },
                "bootstrap": _build_bootstrap(session, player_id),
            }

        # Таймер 2: общий дедлайн миссии сильнее мини-игры. Время вышло —
        # поздний ответ не принимаем, даже если он верный (мини-игра — часть
        # миссии). Миссия уже переведена sync'ом в expired/available.
        if mission_deadline_expired_in_sync:
            _record_submit_failed(
                "deadline_expired",
                player_mission.attempt_count,
            )
            return {
                "accepted": False,
                "alreadyCompleted": False,
                "missionId": mission.id,
                "missionStatus": player_mission.status,
                "timedOut": True,
                "message": "Время на выполнение миссии истекло.",
                "awarded": {"root": 0, "items": []},
                "bootstrap": _build_bootstrap(session, player_id),
            }

        # Sprint 8.x-attempt-deadline-fix: sync уже сжёг РОВНО одну попытку
        # и выдал новую сессию (без запуска нового таймера — он стартует при
        # следующем открытии мини-игры); при исчерпанном лимите — перевёл в
        # expired. Второй инкремент и валидация старого ответа не нужны.
        # _consume_entry_resources не вызывается: accept уже выставил
        # entry_count >= 1.
        if attempt_overdue_in_sync:
            _record_submit_failed(
                "deadline_expired",
                player_mission.attempt_count,
            )
            return {
                "accepted": False,
                "alreadyCompleted": False,
                "missionId": mission.id,
                "missionStatus": player_mission.status,
                "timedOut": True,
                "message": "Время попытки истекло. Попытка сгорела.",
                "awarded": {"root": 0, "items": []},
                "bootstrap": _build_bootstrap(session, player_id),
            }

        attempt_count_before = player_mission.attempt_count

        # Sprint 8.14 (шаг 3): enforcement max_attempts.
        # Если attempt_count уже >= max_attempts из published policy —
        # новую попытку не начинаем (не инкрементим, не валидируем),
        # переводим миссию в expired и возвращаем 409.
        # policy is None (legacy-миссии без runtime policy) — проверка
        # пропускается, поведение сохраняется.
        policy = _get_published_runtime_policy(session, mission.id)
        if policy is not None and attempt_count_before >= policy.max_attempts:
            player_mission.status = "expired"
            player_mission.attempt_deadline_at = None
            if mission.reentry_cooldown_seconds > 0:
                player_mission.available_again_at = _utcnow() + timedelta(
                    seconds=mission.reentry_cooldown_seconds
                )
            else:
                player_mission.available_again_at = None
            # MissionEngineError откатывает транзакцию _submit_mission_once
            # целиком, поэтому expired-статус фиксируем ДО raise (иначе
            # перевод в expired не сохранился бы).
            _record_submit_failed("attempts_exhausted", attempt_count_before)
            session.commit()
            raise MissionEngineError(
                409,
                "Попытки исчерпаны. Миссия переведена в expired.",
            )

        player_mission.attempt_count += 1

        # Таймер попытки запускается клиентом при открытии мини-игры
        # (start-attempt). Если ответ пришёл без запущенного таймера (старый
        # клиент или сбой старта), запускаем его сейчас — иначе сервер не смог
        # бы отличить «играл без таймера» от «таймер не был запущен».
        if player_mission.attempt_deadline_at is None:
            _submit_limit = _attempt_time_limit_seconds(
                mission, player_mission.progress
            )
            if _submit_limit:
                player_mission.attempt_deadline_at = _utcnow() + timedelta(
                    seconds=_submit_limit
                )

        # Sprint 8.x-attempt-deadline: проверка серверного дедлайна попытки.
        # Grace покрывает сетевую задержку. attempt_expired=True принудительно
        # валит ответ (просрочка = гарантированный провал, попытка уже сожжена).
        _now_submit = _utcnow()
        _attempt_deadline = player_mission.attempt_deadline_at
        attempt_expired = (
            _attempt_deadline is not None
            and ensure_utc(_attempt_deadline)
            + timedelta(seconds=ATTEMPT_DEADLINE_GRACE_SECONDS)
            < _now_submit
        )

        if player_mission.started_at is None:
            player_mission.started_at = _utcnow()

        player_mission.status = "in_progress"

        # Sprint 8.14 (fix): штатное списание entry перенесено в
        # _accept_mission_once («взял миссию → заплатил»). Здесь остаётся
        # только legacy-fallback: если заход НЕ открывался через accept
        # (entry_count == 0), вход списывается при submit — чтобы прямой
        # submit без accept не позволял завершить платную миссию бесплатно.
        # После accept entry_count >= 1 → повторного списания нет.
        # Любая нехватка ресурсов/недоступный ключ → 409 и полный откат.
        if player_mission.entry_count == 0:
            _consume_entry_resources(session, player_id, mission, player_mission)

        if attempt_expired or not _validate_submission(
            mission, answer, sequence, player_mission=player_mission
        ):
            _record_submit_failed(
                "deadline_expired" if attempt_expired else "wrong_answer",
                player_mission.attempt_count,
            )
            # Шаг 4.3a: первый неверный ответ → персональный fallback-entitlement.
            # attempt_count_before == 0 => это первая попытка (V1 semantics,
            # docs/fallback-shop-contract.md): eligible независимо от paid policy,
            # работает и для бесплатных миссий. Функция идемпотентна, вызываем
            # только после успешного _consume_entry_resources и только при отказе.
            if not attempt_expired:
                create_first_failure_entitlements(
                    session,
                    player_id,
                    mission.id,
                    attempt_count_before=attempt_count_before,
                )
            # Sprint 8.17 (шаг 6): неверная попытка закрыта — следующая попытка
            # получает новый код и новые барабаны (сгенерированная при accept
            # сессия больше недействительна).
            # Sprint Memory-2a: ключ сессии — по game_type (memory_session), для
            # cipher поведение прежнее.
            # Для обычной игры — та же игра; для random — уже выбранная при
            # accept игра (force_new_random=False), а не новая случайная.
            _generate_minigame_session(
                session,
                mission,
                player_mission,
                force_new_random=False,
            )
            # Новая попытка: таймер не запускаем здесь. Он стартует при
            # открытии мини-игры (start-attempt). Если игрок уже на экране
            # игры, клиент сразу запросит старт новой попытки.
            player_mission.attempt_deadline_at = None
            return {
                "accepted": False,
                "alreadyCompleted": False,
                "missionId": mission.id,
                "missionStatus": "in_progress",
                "timedOut": attempt_expired,
                "message": (
                    "Ответ не принят. Проверьте структуру пакета и попробуйте снова."
                ),
                "awarded": {
                    "root": 0,
                    "items": [],
                },
                "bootstrap": _build_bootstrap(session, player_id),
            }

        player_mission.status = "completed"
        player_mission.completed_at = _utcnow()
        player_mission.attempt_deadline_at = None

        # Sprint 8.14 (шаг 2): per-run награда для solo.
        # Счётчик успешных проходов инкрементируется до награды, чтобы
        # reference_id включал его. Уникальный индекс (wallet_id,
        # reference_type, reference_id) гарантирует идемпотентность
        # повторного submit одной и той же попытки.
        player_mission.successful_completions += 1
        run_reference_id = f"{player_mission.id}_{player_mission.successful_completions}"

        awarded = _award_mission_rewards(
            session,
            player_id,
            mission,
            reference_id=run_reference_id,
            # Sprint 8.14 (шаг 4): attempt_count уже инкрементирован
            # (attempt_count_before + 1) — это 1-базовый номер попытки
            # в текущем проходе, по которому выбирается множитель награды.
            attempt_number=player_mission.attempt_count,
            # Sprint 8.14 (fix): per-run guard fallback-ключа — был ли
            # провал до этой успешной попытки в текущем заходе.
            attempt_count_before=attempt_count_before,
        )

        # Sprint 8.17.13-fix: срезать невыкупленный fallback-депозит после награды.
        # XOR «ключ либо награда, либо магазин» становится верным между заходами.
        close_unspent_after_award(
            session,
            player_id,
            mission.id,
            [item["id"] for item in awarded.get("items", [])],
        )

        # 13.3-b-2: лог mission.completed (PlayerEvent). Награда уже выдана
        # (awarded = {"root": ..., "items": ...}).
        # Запись — в SAVEPOINT (begin_nested): та же транзакция, собственный
        # флаш; при сбое журнала откатится только savepoint, транзакция
        # коммита миссии/награды не будет отравлена (иначе после упавшего
        # flush следующий commit поднял бы PendingRollbackError — проверено
        # эмпирически). Лог не важнее миссии — logger.warning.
        try:
            # Lazy импорт: player_events импортирует _new_id из этого модуля
            # на уровне модуля — top-level импорт сюда дал бы цикл.
            from app.player_events import record_player_event

            with session.begin_nested():
                record_player_event(
                    session,
                    player_id,
                    "mission.completed",
                    payload={
                        "missionId": mission.id,
                        "rewardRoot": awarded.get("root"),
                    },
                    correlation_id=None,
                )
        except Exception as error:  # noqa: BLE001 — лог не важнее миссии
            logger.warning("player_event mission.completed failed: %s", error)

        return {
            "accepted": True,
            "alreadyCompleted": False,
            "missionId": mission.id,
            "missionStatus": "completed",
            "awarded": awarded,
            "bootstrap": _build_bootstrap(session, player_id),
        }


def _accept_mission_once(
    session: Session,
    *,
    player_id: str,
    mission_id: str,
    latitude: float,
    longitude: float,
    accuracy: float | None,
    ad_break_id: str | None = None,
) -> dict[str, Any]:
    # Валидация координат
    if not (-90.0 <= latitude <= 90.0):
        raise MissionEngineError(
            422,
            "latitude должен быть в диапазоне [-90, 90].",
        )
    if not (-180.0 <= longitude <= 180.0):
        raise MissionEngineError(
            422,
            "longitude должен быть в диапазоне [-180, 180].",
        )
    if accuracy is not None and accuracy <= 0:
        raise MissionEngineError(
            422,
            "accuracy должен быть > 0 или null.",
        )

    with session.begin():
        from app import rewarded_ads_policy as ad_policy

        mission = _load_mission_for_accept(session, mission_id)
        from app.rewarded_ads_service import get_reward_pool
        gate_ads = ad_policy.enabled('mission', get_reward_pool(session)) and ad_policy.supports_mission(mission)
        if gate_ads:
            from app.rewarded_ads_context import lock_player
            from app.rewarded_ads_service import AdsError

            try:
                lock_player(session, player_id)
            except AdsError as error:
                raise MissionEngineError(error.status, str(error)) from error
        player = _ensure_player(session, player_id)
        # 13.2-b-2: страна игрока — restricted с mission в списке.
        if is_feature_restricted(session, player.country, "mission"):
            raise MissionEngineError(403, "Миссии из вашей страны ограничены.")
        _synchronize_player_missions(session, player_id)

        player_mission = session.scalars(
            select(PlayerMission).where(
                PlayerMission.player_id == player_id,
                PlayerMission.mission_id == mission_id,
            )
        ).first()
        if player_mission is None:
            raise MissionEngineError(
                500,
                "Прогресс по миссии не найден.",
            )

        # Терминальные статусы
        if player_mission.status == "completed":
            raise MissionEngineError(
                409,
                "Миссия уже завершена.",
            )
        if player_mission.status == "cancelled":
            raise MissionEngineError(
                409,
                "Миссия отменена.",
            )
        # Отмена игроком: синхронизация выше уже вернула в available, но если
        # запись пришла в этом статусе (edge-case) — не блокируем взятие.
        if player_mission.status == "abandoned":
            player_mission.status = "available"
            player_mission.available_again_at = None
            player_mission.started_at = None
            player_mission.deadline_at = None
            player_mission.attempt_deadline_at = None
            player_mission.cancel_deadline_at = None
            player_mission.progress = {}
        if player_mission.status == "locked":
            raise MissionEngineError(
                403,
                "Миссия недоступна: не выполнены требования.",
            )

        if player_mission.status == "expired":
            # Если cooldown истёк — синхронизация уже должна была вернуть в available.
            # Если нет — значит ещё на cooldown.
            if player_mission.available_again_at is not None and ensure_utc(player_mission.available_again_at) > _utcnow():
                seconds_left = int(
                    (ensure_utc(player_mission.available_again_at) - _utcnow()).total_seconds()
                )
                minutes_left = max(1, seconds_left // 60)
                raise MissionEngineError(
                    429,
                    f"Миссия на перезарядке. Доступна через {minutes_left} мин.",
                )
            raise MissionEngineError(
                409,
                "Время на выполнение миссии истекло. Миссия больше недоступна.",
            )

        # Идемпотентность: если spawn уже есть в progress — вернуть как есть
        progress = player_mission.progress or {}
        existing_spawn = progress.get("spawn")
        if existing_spawn is not None and player_mission.status == "in_progress":
            return _serialize_accept_response(
                mission, player_mission, existing_spawn
            )

        # Sprint 8.14 (fix): entry списывается при КАЖДОМ новом заходе.
        # Инкремент entry_count делаем только при переходе из НЕ-in_progress.
        # Идемпотентный повторный accept (in_progress + spawn) уже отсечён
        # early-return выше; was_in_progress — страховка на случай
        # статуса in_progress без spawn в progress.
        was_in_progress = player_mission.status == "in_progress" and (
            progress.get("spawn") is not None
        )

        # Правило: ≤1 активной миссии на слой (story/team/solo).
        # Проверяем, нет ли у игрока другой in_progress миссии того же layer.
        conflicting = session.scalars(
            select(PlayerMission)
            .join(Mission, Mission.id == PlayerMission.mission_id)
            .where(
                PlayerMission.player_id == player_id,
                PlayerMission.status == "in_progress",
                Mission.mission_layer == mission.mission_layer,
                Mission.id != mission.id,
            )
            .limit(1)
        ).first()
        if conflicting is not None:
            conflicting_mission = session.get(Mission, conflicting.mission_id)
            layer_label = {
                "story": "сюжетного слоя",
                "team": "командного слоя",
                "solo": "индивидуального слоя",
            }.get(mission.mission_layer, mission.mission_layer)
            raise MissionEngineError(
                409,
                f"У вас уже есть активная миссия {layer_label}. "
                f"Завершите её, прежде чем брать новую.",
            )

        # Загрузить GeoZone-шаблон
        zone_template = session.get(GeoZone, mission.geo_zone_id)
        if zone_template is None or zone_template.search_radius_meters is None:
            raise MissionEngineError(
                422,
                "Шаблон геозоны не найден или не содержит search_radius_meters.",
            )

        # 10.0.5: фактическая страна игрока по координатам (geo-intel-offline).
        # Миссия уже валидна: load прошёл, статусы и конфликты проверены,
        # шаблон зоны есть — резолвим страну только для успешного accept.
        # Ручной ввод (анкета) не приоритет — country перезаписываем при
        # резолве с confidence >= 0.7; иначе оставляем как есть (без мусора).
        resolved = resolve_country_or_none(latitude, longitude)
        if resolved is not None:
            player.country = resolved
            player.country_source = "auto"

        if gate_ads:
            from app.rewarded_ads_context import consume_mission_break

            if not ad_break_id:
                raise MissionEngineError(409, 'Сначала откройте рекламный экран миссии.')
            try:
                consume_mission_break(
                    session, player_id=player_id, break_id=ad_break_id,
                    action_key=ad_policy.mission_action_key(mission_id, player_mission.entry_count),
                    allow_credits=ad_policy.allow_credits(),
                )
            except AdsError as error:
                raise MissionEngineError(error.status, str(error)) from error

        # Сгенерировать spawn
        spawn = generate_spawn_point(
            center_latitude=latitude,
            center_longitude=longitude,
            search_radius_m=zone_template.search_radius_meters,
        )

        spawn_record = {
            "latitude": spawn.latitude,
            "longitude": spawn.longitude,
            "search_radius_m": zone_template.search_radius_meters,
            "zone_radius_m": zone_template.radius_meters,
            "ar_object_id": mission.ar_object_id,
            "generated_at": ensure_utc(_utcnow()).isoformat(),
            "generated_from_lat": latitude,
            "generated_from_lng": longitude,
        }

        progress = dict(progress)
        progress["spawn"] = spawn_record
        player_mission.progress = progress

        # Sprint 8.17 (шаг 6): cipher-игра получает при accept новый случайный
        # код и символы барабанов. Сессия хранится в progress.cipher_session:
        # при submit сервер сверяется именно с ней, а не с validation_config.
        # Sprint Memory-2a: сессия пишется в ключ по game_type
        # (cipher_session / memory_session) — логика cipher не меняется.
        if mission.mission_type == "random":
            # Один раз на миссию: выбираем игру из набора профилей и фиксируем
            # её в progress.random_minigame; ретраи идут в той же игре.
            if not _generate_minigame_session(
                session,
                mission,
                player_mission,
                force_new_random=True,
            ):
                raise MissionEngineError(
                    409,
                    "Для случайной мини-игры не найдено доступных опубликованных профилей.",
                )
        else:
            _generate_minigame_session(
                session,
                mission,
                player_mission,
                force_new_random=False,
            )

        if player_mission.started_at is None:
            started = _utcnow()
            player_mission.started_at = started
            # Лимит времени: deadline_at = started + execution_time_limit_seconds.
            # None = без ограничения (не пишем deadline).
            if mission.execution_time_limit_seconds:
                player_mission.deadline_at = started + timedelta(
                    seconds=mission.execution_time_limit_seconds,
                )
            # Таймер на отказ: до cancel_deadline_at игрок может отказаться
            # от миссии с возвратом платы (3 минуты после взятия).
            player_mission.cancel_deadline_at = started + timedelta(
                seconds=CANCEL_DEADLINE_SECONDS,
            )
            # Таймер попытки мини-игры стартует НЕ при взятии миссии, а в
            # момент открытия мини-игры (POST .../start-attempt). На accept
            # дедлайн попытки всегда пустой: иначе он тикал бы, пока игрок
            # идёт к точке по радару, и в мини-игре оставались бы секунды.
            player_mission.attempt_deadline_at = None
        # Sprint 8.14 (fix): новый заход (НЕ идемпотентный повторный accept)
        # инкрементирует entry_count → per-run reference_id входа
        # "_entry_<entry_count>" будет уникальным для каждого взятия миссии.
        if not was_in_progress:
            player_mission.entry_count += 1

        # Sprint 8.14 (fix): штатное списание entry (ROOT-взнос + расходуемые
        # ключи) выполняется ПРИ ВЗЯТИИ миссии — «взял миссию → заплатил».
        # Идемпотентный повторный accept (in_progress + spawn) отсечён
        # early-return выше, поэтому сюда попадаем только с уже
        # инкрементированным entry_count → reference_id
        # "<player_mission.id>_entry_<entry_count>" уникален для захода.
        # Нехватка ресурсов/недоступный ключ → MissionEngineError: транзакция
        # accept откатывается целиком (spawn не сохраняется, entry_count и
        # статус миссии остаются прежними).
        _consume_entry_resources(session, player_id, mission, player_mission)

        player_mission.status = "in_progress"

        session.flush()

        # 13.3-b-2: лог mission.accepted (PlayerEvent, модерация/антифрод/
        # аналитика). Миссия принята: spawn, entry и статус зафиксированы.
        # Запись — в SAVEPOINT (begin_nested), т.е. в той же транзакции, но
        # с собственным флашем: если журнал упадёт, откатится только
        # savepoint. Простой catch без savepoint не спас бы — после
        # упавшего flush следующий commit поднял бы PendingRollbackError
        # и сломал accept (проверено эмпирически). Лог не важнее миссии:
        # любая ошибка журнала -> logger.warning, accept продолжается.
        # Идемпотентный повторный accept (in_progress + spawn) не достигает
        # этого блока (early-return выше), поэтому событие пишется один раз
        # на взятие миссии.
        try:
            # Lazy импорт: player_events импортирует _new_id из этого модуля
            # на уровне модуля — top-level импорт сюда дал бы цикл.
            from app.player_events import record_player_event

            with session.begin_nested():
                record_player_event(
                    session,
                    player_id,
                    "mission.accepted",
                    payload={"missionId": mission.id},
                    correlation_id=None,
                )
        except Exception as error:  # noqa: BLE001 — лог не важнее миссии
            logger.warning("player_event mission.accepted failed: %s", error)

        return _serialize_accept_response(mission, player_mission, spawn_record)


def _serialize_accept_response(
    mission: Mission,
    player_mission: PlayerMission,
    spawn_record: dict[str, Any],
) -> dict[str, Any]:
    return {
        "accepted": True,
        "mission": {
            "id": mission.id,
            "slug": mission.slug,
            "title": mission.title,
            "missionType": mission.mission_type,
        },
        "spawn": {
            "latitude": spawn_record["latitude"],
            "longitude": spawn_record["longitude"],
            "searchRadiusMeters": spawn_record["search_radius_m"],
            "zoneRadiusMeters": spawn_record.get("zone_radius_m"),
            "arObjectId": spawn_record.get("ar_object_id"),
            "generatedFromLat": spawn_record.get("generated_from_lat"),
            "generatedFromLng": spawn_record.get("generated_from_lng"),
            "generatedAt": spawn_record["generated_at"],
        },
        "status": player_mission.status,
        "startedAt": (
            ensure_utc(player_mission.started_at).isoformat()
            if player_mission.started_at
            else None
        ),
    }


def submit_mission(
    player_id: str,
    mission_id: str,
    answer: str | None = None,
    sequence: list[str] | None = None,
) -> dict:
    """
    Идемпотентно отправить миссию.

    При двух почти одновременных submit SQLite/PostgreSQL могут сообщить
    о конфликте уникальности или временной блокировке записи. Повторяем всю
    короткую транзакцию: после commit первого запроса второй увидит completed
    и вернёт alreadyCompleted=True без повторной награды.
    """
    max_attempts = 3
    last_error: Exception | None = None

    for attempt in range(max_attempts):
        try:
            return _submit_mission_once(
                player_id=player_id,
                mission_id=mission_id,
                answer=answer,
                sequence=sequence,
            )
        except (IntegrityError, OperationalError) as error:
            last_error = error

            if attempt == max_attempts - 1:
                break

            # 50 мс, затем 100 мс — достаточно для короткой игровой записи.
            time.sleep(0.05 * (2**attempt))

    raise MissionEngineError(
        409,
        "Запрос конкурирует с другой операцией. Повторите отправку миссии.",
    ) from last_error


def start_mission_attempt(player_id: str, mission_id: str) -> dict:
    """Запустить серверный таймер ТЕКУЩЕЙ попытки мини-игры.

    Таймер попытки больше не ставится при взятии миссии: он стартует в момент,
    когда игрок фактически открыл мини-игру (экран cipher/memory вызывает этот
    эндпоинт при входе). Вызов идемпотентный: если таймер уже идёт, возвращается
    тот же абсолютный дедлайн и он НЕ продлевается. Повторный вход на экран
    время попытки не увеличивает.

    Лимит берётся из уже выданной серверной сессии
    (``cipher_session.timeLimitSeconds`` / ``memory_session.time_limit_seconds`` /
    ``impulse_session.time_limit_seconds`` /
    ``commutation_session.time_limit_seconds`` /
    ``laser_session.time_limit_seconds``).
    Если лимита нет (legacy-миссия или профиль без лимита) —
    ``attemptDeadlineAt = null``, таймера нет.

    Ответ содержит свежий публичный bootstrap: синхронизация внутри могла
    лениво закрыть общий дедлайн миссии или сжечь просроченную попытку и
    выдать новую сессию.
    """
    with SessionLocal() as session:
        with session.begin():
            _ensure_player(session, player_id)

            mission = session.get(Mission, mission_id)
            if mission is None or mission.status != "published":
                raise MissionEngineError(
                    404,
                    "Опубликованная миссия не найдена.",
                )
            if mission.mission_type == "team":
                raise MissionEngineError(
                    409,
                    "Team Mission требует отдельного geo/team runtime API.",
                )

            # Синхронизация лениво закрывает просроченный общий дедлайн и
            # просроченную попытку (сжигает её и выдаёт новую сессию).
            _synchronize_player_missions(session, player_id)

            player_mission = session.scalars(
                select(PlayerMission).where(
                    PlayerMission.player_id == player_id,
                    PlayerMission.mission_id == mission_id,
                )
            ).first()
            if player_mission is None:
                raise MissionEngineError(404, "Прогресс миссии не найден.")

            if player_mission.status == "in_progress":
                _lock_player_mission_for_update(session, player_mission)
                if player_mission.attempt_deadline_at is None:
                    limit = _attempt_time_limit_seconds(
                        mission, player_mission.progress
                    )
                    if limit:
                        player_mission.attempt_deadline_at = (
                            _utcnow() + timedelta(seconds=limit)
                        )

            attempt_deadline_at = None
            if player_mission.attempt_deadline_at is not None:
                attempt_deadline_at = ensure_utc(
                    player_mission.attempt_deadline_at
                ).isoformat()

            return {
                "missionId": mission_id,
                "attemptDeadlineAt": attempt_deadline_at,
                "missionStatus": player_mission.status,
                "bootstrap": _build_bootstrap(session, player_id),
            }


def _solo_proof_freshness_seconds() -> int:
    """Sprint 8.5-2: срок годности solo location proof, сек.

    Пока константа 60: CMS-ключ geo.solo.proof_freshness_seconds — отдельный
    шаг (8.5-5, docs/CMS). System Settings в этом шаге не трогаем.
    """
    return 60


def _lock_player_mission_for_update(
    session: Session, player_mission: PlayerMission
) -> None:
    """Взять row-lock на PlayerMission (B2) для сериализации submit.

    Выборка по (player_id, mission_id) с FOR UPDATE гарантирует, что два
    параллельных submit одной и той же миссии не пройдут проверку статуса и
    начисление наград одновременно (PostgreSQL; SQLite — no-op).

    refresh пропускается для не-ORM объектов (unit-тесты подменяют sync и
    кладут в progress фейковые SimpleNamespace-заглушки): лог остаётся
    диагностическим, поведение для реальной БД не меняется.
    """
    try:
        state = sa_inspect(player_mission)
    except NoInspectionAvailable:
        # Unit-тесты: SimpleNamespace-заглушка, в БД такой строки нет.
        return
    if not state.persistent:
        return
    session.refresh(player_mission, with_for_update=True)


def _submit_solo_location_proof(
    session: Session,
    *,
    player_id: str,
    mission_id: str,
    latitude: float,
    longitude: float,
    accuracy_meters: float,
    request: Any = None,
) -> dict:
    """Sprint 8.5-2: solo location proof (без гейта на награду — это 8.5-2b).

    Проверяет присутствие (is_inside_zone) и accuracy (по
    GeoZone.max_location_accuracy_meters); создаёт LocationProof
    (zone_id = zone.slug, единое пространство с team). Сырые координаты НЕ
    сохраняются. Возвращает {missionId, zoneId, verified, expiresAt}.

    Sprint 8.9.b: дополнительно пишет античит-сигналы (velocity/accuracy) в
    PlayerEvent + immutable admin_audit_log и review в progress. Блокировки нет
    (enforce — отдельный шаг 8.9.e), verified/proof/return не меняются.
    `request` опционален: нужен только для correlation_id/ip/UA в аудите.
    """
    from app.geo_location_proof import create_location_proof, is_inside_zone

    player = _ensure_player(session, player_id)

    mission = session.get(Mission, mission_id)
    if mission is None or mission.status != "published":
        raise MissionEngineError(404, "Миссия не найдена или не опубликована.")
    if mission.mission_type == "team":
        raise MissionEngineError(
            409,
            "Командные миссии берутся через отдельный API.",
        )
    if mission.geo_zone_id is None:
        raise MissionEngineError(422, "У миссии не настроена геозона.")

    # Страновой гейт (как в accept_mission). is_feature_restricted принимает
    # country_code, а не player_id.
    if is_feature_restricted(session, player.country, "mission"):
        raise MissionEngineError(403, "Миссии из вашей страны ограничены.")

    zone = session.get(GeoZone, mission.geo_zone_id)
    if zone is None or zone.status != "published":
        raise MissionEngineError(409, "Геозона недоступна.")

    player_mission = session.scalar(
        select(PlayerMission).where(
            PlayerMission.player_id == player_id,
            PlayerMission.mission_id == mission_id,
        )
    )
    if player_mission is None:
        raise MissionEngineError(404, "Прогресс миссии не найден.")
    if player_mission.status != "in_progress":
        raise MissionEngineError(409, "Миссия не в процессе выполнения.")

    verified = is_inside_zone(zone, latitude, longitude)
    # Accuracy проверяем только если лимит задан в геозоне (NULL -> пропуск).
    if zone.max_location_accuracy_meters is not None:
        if accuracy_meters > float(zone.max_location_accuracy_meters):
            verified = False

    # Sprint 8.9.b: server-side anti-cheat signals (velocity + accuracy).
    # Только запись: verified/proof/return не меняются (enforce — 8.9.e).
    # Сигналы — в PlayerEvent + immutable admin_audit_log + review в progress;
    # сырые координаты не сохраняются (только производные числа).
    from app.geo_anticheat import (
        build_signal_payload,
        evaluate_accuracy,
        evaluate_velocity,
    )

    anticheat_settings = _anticheat_settings(session)

    progress = dict(player_mission.progress or {})
    spawn = progress.get("spawn")
    spawn = spawn if isinstance(spawn, dict) else None
    signals: list[dict] = []
    if (
        spawn
        and spawn.get("generated_at")
        and spawn.get("latitude") is not None
        and spawn.get("longitude") is not None
    ):
        try:
            generated_at = datetime.fromisoformat(str(spawn["generated_at"]))
        except (TypeError, ValueError):
            generated_at = None
        if generated_at is not None:
            # scan_at: фактический lastScanAt (QR, legacy) либо момент proof —
            # solo-flow не сканирует QR (8.13), поэтому «наблюдение» = сейчас.
            scan_at = None
            last_scan_raw = progress.get("lastScanAt")
            if last_scan_raw:
                try:
                    scan_at = datetime.fromisoformat(str(last_scan_raw))
                except (TypeError, ValueError):
                    scan_at = None
            if scan_at is None:
                scan_at = _utcnow()
            velocity_signal = evaluate_velocity(
                spawn_latitude=float(spawn["latitude"]),
                spawn_longitude=float(spawn["longitude"]),
                generated_at=generated_at,
                scan_at=scan_at,
                current_latitude=latitude,
                current_longitude=longitude,
                max_speed_kmh=anticheat_settings["max_speed_kmh"],
                min_elapsed_seconds=anticheat_settings["min_elapsed_seconds"],
            )
            if velocity_signal is not None:
                signals.append(velocity_signal)

    accuracy_signal = evaluate_accuracy(
        accuracy_meters=accuracy_meters,
        min_accuracy_meters=anticheat_settings["accuracy_min_meters"],
    )
    if accuracy_signal is not None:
        signals.append(accuracy_signal)

    if signals and anticheat_settings["mode"] != "off":
        payload = build_signal_payload(
            mission_id=mission.id,
            zone_id=zone.slug,
            signals=signals,
        )
        flag_payload = {
            **payload,
            "playerId": player_id,
            "mode": anticheat_settings["mode"],
        }
        # Лог не важнее proof: SAVEPOINT, чтобы сбой записи не отравил
        # транзакцию (паттерн player_events в _submit_mission_once).
        try:
            from app.player_events import record_player_event

            with session.begin_nested():
                record_player_event(
                    session,
                    player_id,
                    "anticheat.flag",
                    payload=flag_payload,
                    correlation_id=None,
                )
        except Exception as error:  # noqa: BLE001 — лог не важнее proof
            logger.warning("player_event anticheat.flag failed: %s", error)

        # System-generated audit (actor=None): immutable след для «Гео-аудита».
        try:
            from app.admin_audit import write_admin_audit

            with session.begin_nested():
                write_admin_audit(
                    session,
                    actor=None,
                    action="anticheat.flag",
                    entity_type="player_mission",
                    entity_id=player_mission.id,
                    request=request,
                    metadata=flag_payload,
                    outcome="success",
                )
        except Exception as error:  # noqa: BLE001 — аудит не важнее proof
            logger.warning("admin_audit anticheat.flag failed: %s", error)

        # Review-состояние в progress (мутируемое; sync сбрасывает progress,
        # долговременная история — в PlayerEvent/admin_audit_log).
        progress["anticheat"] = {
            "status": "review",
            "signals": signals,
            "at": _utcnow().isoformat(),
        }
        player_mission.progress = progress

        # B6 (Security-Audit): награда по миссии остаётся, но вывод и перевод
        # блокируются до решения админа в «Гео-аудите» (geo_audit.manage:
        # «Снять блок» / «Заблокировать»). Используем существующий домен
        # PlayerRestriction — гейты уже стоят в withdrawal_service и
        # transfer_service. Сбой записи не должен отменять proof/награду.
        try:
            with session.begin_nested():
                blocked_types = apply_anticheat_restrictions(
                    session, player_id, signals
                )
            if blocked_types:
                logger.info(
                    "anticheat restrictions created: player=%s types=%s",
                    player_id,
                    blocked_types,
                )
        except Exception as error:  # noqa: BLE001 — ограничения не важнее proof
            logger.warning("anticheat restrictions failed: %s", error)

    proof = create_location_proof(
        session,
        player_id=player_id,
        zone_id=zone.slug,
        verified=verified,
        freshness_seconds=_solo_proof_freshness_seconds(),
    )
    return {
        "missionId": mission.id,
        "zoneId": zone.slug,
        "verified": verified,
        "expiresAt": proof.expires_at.isoformat(),
    }


def submit_solo_location_proof_entrypoint(
    player_id: str,
    mission_id: str,
    latitude: float,
    longitude: float,
    accuracy_meters: float,
    request: Any = None,
) -> dict:
    """HTTP entrypoint (Sprint 8.5-2): solo location proof в одной транзакции.

    `request` опционален (Sprint 8.9.b): прокидывается в admin-аудит для
    correlation_id/ip/user-agent; при None аудит использует cli-correlation.
    """
    with SessionLocal.begin() as session:
        return _submit_solo_location_proof(
            session,
            player_id=player_id,
            mission_id=mission_id,
            latitude=latitude,
            longitude=longitude,
            accuracy_meters=accuracy_meters,
            request=request,
        )


def _serialize_team_accept_response(
    mission: Mission,
    team_session: dict[str, Any],
) -> dict[str, Any]:
    """Ответ accept для командной миссии (7.1) в формате EngineAcceptMissionResponse.

    Командный accept создаёт TeamSession (см. accept_mission), поэтому spawn
    отсутствует осознанно: командный маршрут использует TeamSession +
    location-proofs, а не spawn-точку. Игровой фронт при accept не читает
    тело ответа — актуальное состояние приходит из bootstrap.
    """
    return {
        "accepted": True,
        "mission": {
            "id": mission.id,
            "slug": mission.slug,
            "title": mission.title,
            "missionType": mission.mission_type,
        },
        "spawn": None,
        "status": team_session.get("status"),
        "startedAt": team_session.get("started_at"),
    }


def accept_mission(
    player_id: str,
    mission_id: str,
    latitude: float,
    longitude: float,
    accuracy: float | None = None,
    ad_break_id: str | None = None,
) -> dict[str, Any]:
    """
    Игрок берёт миссию: генерируется spawn-точка в радиусе от его GPS.

    Командные миссии (7.1): accept создаёт командную сессию (TeamSession +
    MissionRun + TeamSessionMember) через _create_team_session, как отдельный
    team API, а не обычный solo MissionRun. Повторный командный accept → 409
    «У вас уже есть активная командная сессия.»; повторный solo accept для
    in_progress — возврат существующего spawn без регенерации.
    """
    # Probe-чтение (тип миссии) держим в отдельной короткой сессии: авто-begin
    # до `with session.begin():` в _accept_mission_once/_create_team_session
    # ломается ошибкой «A transaction is already begun».
    with SessionLocal() as probe_session:
        mission = probe_session.get(Mission, mission_id)
        is_team_mission = (
            mission is not None
            and mission.mission_type == "team"
        )

    if is_team_mission:
        # Lazy импорт: team_missions_service лениво импортирует этот модуль
        # внутри функций — top-level импорт сюда дал бы цикл (как player_events).
        from app.team_missions_service import _create_team_session

        with SessionLocal() as session:
            with session.begin():
                team_session = _create_team_session(
                    session,
                    player_id,
                    mission_id,
                )
        return _serialize_team_accept_response(mission, team_session)

    with SessionLocal() as session:
        return _accept_mission_once(
            session,
            player_id=player_id,
            mission_id=mission_id,
            latitude=latitude,
            longitude=longitude,
            accuracy=accuracy,
            ad_break_id=ad_break_id,
        )


def get_mission_qr_payload(player_id: str, mission_id: str) -> dict[str, Any]:
    """
    8.6.c: подписанный QR-payload для миссии в статусе in_progress.

    Read-only: ничего не пишет в БД и не создаёт PlayerMission — QR не
    является действием игрока, а лишь материалом для отображения на грани
    AR-куба (8.6.d). Проверка подписи при скане — отдельный шаг 8.8.

    Индивидуальность гарантируется подписью: player_id и mission_id входят
    в подписанный body, поэтому чужой (или подделанный) QR не пройдёт
    verify_qr_payload. Одноразовый nonce и TTL не дают переиспользовать
    payload повторно и ограничивают время его жизни.

    Ответ: missionId, payload, hmac, expiresAt, ttlSeconds. Секреты,
    validation_config и иные server-only поля не возвращаются.
    """
    with SessionLocal() as session:
        _ensure_player(session, player_id)

        mission = session.get(Mission, mission_id)
        if mission is None or mission.status != "published":
            raise MissionEngineError(
                404,
                "Миссия не найдена или не опубликована.",
            )

        player_mission = session.scalars(
            select(PlayerMission).where(
                PlayerMission.player_id == player_id,
                PlayerMission.mission_id == mission_id,
            )
        ).first()

        # Словарь статусов повторяет accept: терминальные и «не взята» дают
        # конкретное сообщение, а не общее «нельзя».
        status = player_mission.status if player_mission is not None else None
        if status == "locked":
            raise MissionEngineError(
                403,
                "Миссия недоступна: не выполнены требования.",
            )
        if status == "completed":
            raise MissionEngineError(
                409,
                "Миссия уже завершена.",
            )
        if status == "cancelled":
            raise MissionEngineError(
                409,
                "Миссия отменена.",
            )
        if status != "in_progress":
            raise MissionEngineError(
                409,
                "Миссия не запущена: сначала возьмите миссию.",
            )

        try:
            qr = generate_qr_payload(
                player_id=player_id,
                mission_id=mission_id,
            )
        except RuntimeError as error:
            # GAME_SESSION_SECRET не настроен: это серверная проблема, а не
            # ошибка игрока (та же семантика 503, что в telegram_auth).
            raise MissionEngineError(
                503,
                "QR-подписи не настроены на сервере.",
            ) from error

        return {
            "missionId": mission_id,
            "payload": qr["payload"],
            "hmac": qr["hmac"],
            "expiresAt": qr["expiresAt"],
            "ttlSeconds": get_qr_ttl_seconds(),
        }


def process_qr_scan(
    player_id: str,
    mission_id: str,
    payload_and_hmac: str,
) -> dict[str, Any]:
    """
    Проверить отсканированный QR игрока.
    При успехе — сохранить факт сканирования в PlayerMission.progress
    и вернуть mini-game config.
    """
    from app.qr_service import split_payload_and_hmac, verify_qr_payload

    with SessionLocal() as session:
        with session.begin():
            mission = session.get(Mission, mission_id)
            if mission is None or mission.status != "published":
                raise MissionEngineError(404, "Миссия не найдена или не опубликована.")

            player_mission = session.scalars(
                select(PlayerMission).where(
                    PlayerMission.player_id == player_id,
                    PlayerMission.mission_id == mission_id,
                )
            ).first()
            if player_mission is None:
                raise MissionEngineError(404, "Прогресс по миссии не найден.")

            if player_mission.status != "in_progress":
                raise MissionEngineError(
                    409,
                    "QR можно сканировать только для миссии в статусе in_progress.",
                )

            progress = player_mission.progress or {}
            if not isinstance(progress.get("spawn"), dict):
                raise MissionEngineError(
                    409,
                    "Для этой миссии ещё не сгенерирован spawn.",
                )

            try:
                payload_b64, hmac_b64 = split_payload_and_hmac(payload_and_hmac)
            except ValueError:
                raise MissionEngineError(422, "QR-код недействителен (формат).")

            try:
                body = verify_qr_payload(
                    payload_b64=payload_b64,
                    hmac_b64=hmac_b64,
                    expected_player_id=player_id,
                    expected_mission_id=mission_id,
                )
            except ValueError as exc:
                # Не раскрываем детали игроку.
                raise MissionEngineError(422, "QR-код недействителен.") from exc

            scanned_at = _utcnow().isoformat()

            progress = dict(progress)
            progress["lastScanAt"] = scanned_at
            progress["lastScanNonce"] = body.get("nonce")
            player_mission.progress = progress
            session.flush()

            return {
                "accepted": True,
                "missionId": mission.id,
                "scannedAt": scanned_at,
                "miniGame": {
                    "missionType": mission.mission_type,
                    "content": mission.content,
                },
            }


def _has_entry_refund(session: Session, player_mission: PlayerMission) -> bool:
    """True, если для текущего захода уже создана credit-проводка возврата.

    Используется для идемпотентного ответа при повторном expire
    (status уже 'expired' — сам refund при этом не выполняется).
    """
    return (
        session.scalar(
            select(WalletTransaction.id).where(
                WalletTransaction.reference_type == ENTRY_REFUND_REFERENCE_TYPE,
                WalletTransaction.reference_id
                == f"{player_mission.id}_entry_{player_mission.entry_count}",
            )
        )
        is not None
    )


def _refund_mission_entry(
    session: Session,
    *,
    player_id: str,
    mission: Mission,
    player_mission: PlayerMission,
) -> bool:
    """Вернуть плату за отказ в окне cancel_deadline_at (ROOT + ключи).

    ROOT: credit-проводка (reference_type='mission_entry_refund') с тем же
    per-run reference_id, что и debit при accept. Ключи: зеркалим ровно те
    списания (InventoryEvent event_type='consumed' по этому reference_id) —
    каждый возврат фиксируется событием event_type='credited' (тип ограничен
    CheckConstraint ck_inventory_events_type; 'returned' в схеме нет).

    Идемпотентность:
    - вызывается только из expire_mission для status == 'in_progress'
      (после перевода в 'expired' повторный вызов не дойдёт до refund);
    - ledger-уровень: unique (wallet_id, reference_type, reference_id) у
      WalletTransaction и (player_item_id, event_type, reference_type,
      reference_id) у InventoryEvent исключают двойной возврат.

    Возвращает True, если создана хотя бы одна проводка/событие.
    """
    policy = _get_published_runtime_policy(session, mission.id)
    if policy is None:
        # Legacy-миссия без policy: при accept списаний не было — нечего возвращать.
        return False

    entry_reference_id = f"{player_mission.id}_entry_{player_mission.entry_count}"
    metadata: dict = {
        "missionId": mission.id,
        "missionSlug": mission.slug,
        "policyId": policy.id,
        "policyVersion": policy.version,
    }

    refunded = False
    root_debit = policy.entry_root_atomic

    # 1. ROOT: credit-проводка — зеркало debit из _apply_entry_debit.
    if root_debit > 0:
        wallet = _get_root_wallet_for_update(session, player_id)
        existing_refund = session.scalar(
            select(WalletTransaction.id).where(
                WalletTransaction.wallet_id == wallet.id,
                WalletTransaction.reference_type == ENTRY_REFUND_REFERENCE_TYPE,
                WalletTransaction.reference_id == entry_reference_id,
            )
        )
        if existing_refund is None:
            _add_wallet_nano(wallet, root_debit * NANO_PER_ROOT)
            session.add(
                WalletTransaction(
                    id=_new_id("wallet-transaction"),
                    wallet_id=wallet.id,
                    amount=root_debit,
                    amount_nano=root_debit * NANO_PER_ROOT,
                    balance_after=wallet.available_balance,
                    balance_after_nano=wallet.available_balance_nano,
                    transaction_type="credit",
                    reason="Mission entry refund (cancel window)",
                    reference_type=ENTRY_REFUND_REFERENCE_TYPE,
                    reference_id=entry_reference_id,
                    metadata_json=metadata,
                )
            )
            refunded = True

    # 2. Ключи: возвращаем ровно то, что реально списано при accept
    #    (event_type='consumed', тот же reference_id). Не-расходуемые ключи
    #    при accept не списывались — их событий в выборке нет.
    consumed_events = session.scalars(
        select(InventoryEvent).where(
            InventoryEvent.event_type == ENTRY_ITEM_EVENT_TYPE,
            InventoryEvent.reference_type == ENTRY_ITEM_REFERENCE_TYPE,
            InventoryEvent.reference_id == entry_reference_id,
        )
    ).all()
    for event in consumed_events:
        player_item = session.get(PlayerItem, event.player_item_id)
        if player_item is None:
            continue
        existing_return = session.scalar(
            select(InventoryEvent.id).where(
                InventoryEvent.player_item_id == player_item.id,
                InventoryEvent.event_type == ENTRY_ITEM_REFUND_EVENT_TYPE,
                InventoryEvent.reference_type == ENTRY_ITEM_REFERENCE_TYPE,
                InventoryEvent.reference_id == entry_reference_id,
            )
        )
        if existing_return is not None:
            continue
        quantity = abs(event.quantity_delta)
        player_item.quantity += quantity
        session.add(
            InventoryEvent(
                id=_new_id("inventory-event"),
                player_item_id=player_item.id,
                mission_run_id=event.mission_run_id,
                event_type=ENTRY_ITEM_REFUND_EVENT_TYPE,
                quantity_delta=quantity,
                reference_type=ENTRY_ITEM_REFERENCE_TYPE,
                reference_id=entry_reference_id,
                metadata_json=dict(event.metadata_json or {}),
            )
        )
        refunded = True

    return refunded


def expire_mission(player_id: str, mission_id: str) -> dict[str, Any]:
    """
    Пометить активную миссию как просроченную (ручной expire по клику игрока).
    Если отказ происходит до cancel_deadline_at — вернуть плату
    (ROOT + расходуемые ключи); после — провал без возврата.
    Если у миссии cooldown > 0 — установить available_again_at.
    """
    with SessionLocal() as session:
        with session.begin():
            mission = session.get(Mission, mission_id)
            if mission is None or mission.status != "published":
                raise MissionEngineError(404, "Миссия не найдена или не опубликована.")

            player_mission = session.scalars(
                select(PlayerMission).where(
                    PlayerMission.player_id == player_id,
                    PlayerMission.mission_id == mission_id,
                )
            ).first()
            if player_mission is None:
                raise MissionEngineError(404, "Прогресс по миссии не найден.")

            # Только для in_progress можно expire.
            if player_mission.status != "in_progress":
                # Идемпотентность: если уже закрыта отказом или провалом —
                # вернуть как есть (повторный клик по «ОТКАЗАТЬСЯ»).
                if player_mission.status in ("expired", "abandoned"):
                    return {
                        "expired": player_mission.status == "expired",
                        "cancelled": player_mission.status == "abandoned",
                        "status": player_mission.status,
                        "refunded": _has_entry_refund(session, player_mission),
                        "availableAgainAt": (
                            ensure_utc(player_mission.available_again_at).isoformat()
                            if player_mission.available_again_at
                            else None
                        ),
                    }
                raise MissionEngineError(
                    409,
                    f"Миссия не в статусе in_progress (текущий: {player_mission.status}).",
                )

            now = _utcnow()

            # Таймер на отказ: отказ до cancel_deadline_at → возврат платы
            # (ROOT + расходуемые ключи); после — провал без возврата.
            refunded = False
            cancel_deadline = ensure_utc(player_mission.cancel_deadline_at)
            if cancel_deadline is not None and cancel_deadline > now:
                refunded = _refund_mission_entry(
                    session,
                    player_id=player_id,
                    mission=mission,
                    player_mission=player_mission,
                )

            # Отмена игроком внутри окна — НЕ поражение.
            # Ставим 'abandoned' вместо 'expired': в UI это «ОТМЕНЕНО ИГРОКОМ»,
            # перерыв не назначается, миссию можно взять сразу снова.
            # Решаем по ВРЕМЕНИ, а не по факту возврата: у бесплатной миссии
            # (entry_root = 0) возвращать нечего, refunded=False, но отказ всё
            # равно добровольный.
            is_player_cancel = cancel_deadline is not None and cancel_deadline > now

            if is_player_cancel:
                player_mission.status = "abandoned"
                # Никакого cooldown: игрок отказался вовремя — ждать нечего.
                player_mission.available_again_at = None
            else:
                player_mission.status = "expired"
                if mission.reentry_cooldown_seconds and mission.reentry_cooldown_seconds > 0:
                    player_mission.available_again_at = now + timedelta(
                        seconds=mission.reentry_cooldown_seconds,
                    )
            player_mission.deadline_at = None
            player_mission.attempt_deadline_at = None
            session.flush()

            return {
                "expired": not is_player_cancel,
                "cancelled": is_player_cancel,
                "status": player_mission.status,
                "refunded": refunded,
                "availableAgainAt": (
                    ensure_utc(player_mission.available_again_at).isoformat()
                    if player_mission.available_again_at
                    else None
                ),
            }
