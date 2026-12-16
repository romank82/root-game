from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.admin_access import require_permission
from app.admin_audit import write_admin_audit
from app.db import SessionLocal
from app.fallback_shop import _read_setting
from app.geo_team_runtime_models import MissionRuntimePolicy
from app.minigame_handlers import CIPHER_ALPHABET
from app.mission_categories import MISSION_CATEGORY_TEAM
from app.models import AdminUser, Item, MinigameProfile, Mission
from app.runtime_policy_contract import (
    CIPHER_CHALLENGE_TYPE,
    SCHEMA_VERSION_ONE,
    RuntimePolicyValidationError,
    validate_reward_policy,
    validate_runtime_policy,
)


router = APIRouter(
    prefix="/api/v1/admin/mission-runtime-policies",
    tags=["admin-mission-runtime-policies"],
)

router_missions = APIRouter(
    prefix="/api/v1/admin/missions",
    tags=["admin-missions-runtime-policy"],
)

# Option A: policy is mission configuration, so the mission permission pair is
# reused. Switching to dedicated codes is a migration-only change (see plan 2.1).
POLICY_READ_PERMISSION = "missions.read"
POLICY_MANAGE_PERMISSION = "missions.manage"

VALID_POLICY_STATUSES = {"draft", "published", "archived"}

# Sprint 11.8 NanoROOT: 1 ROOT = 10^8 наноROOT.
NANO_PER_ROOT = 100_000_000

# Mirrors backend/app/runtime_policy_contract.py constants so Pydantic rejects
# out-of-range values early. The contract remains the single source of truth.
ENTRY_ROOT_ATOMIC_MAX = 2_147_483_647
MAX_ATTEMPTS_MAX = 10

UPDATABLE_FIELDS = (
    "entry_root_atomic",
    "max_attempts",
    "repeatability_policy",
    "required_items_json",
    "challenge_policy_json",
    "reward_policy_json",
    "fallback_policy_json",
    "feature_flags_json",
)


class AdminMissionRuntimePolicyCreatePayload(BaseModel):
    mission_id: str = Field(min_length=1, max_length=64)
    entry_root_atomic: int = Field(ge=0, le=ENTRY_ROOT_ATOMIC_MAX)
    max_attempts: int = Field(ge=1, le=MAX_ATTEMPTS_MAX)
    repeatability_policy: str = Field(min_length=1, max_length=64)
    required_items_json: dict[str, Any]
    challenge_policy_json: dict[str, Any]
    reward_policy_json: dict[str, Any]
    fallback_policy_json: dict[str, Any] | None = None
    feature_flags_json: dict[str, Any] = Field(default_factory=dict)


class AdminMissionRuntimePolicyUpdatePayload(BaseModel):
    entry_root_atomic: int | None = Field(
        default=None, ge=0, le=ENTRY_ROOT_ATOMIC_MAX
    )
    max_attempts: int | None = Field(default=None, ge=1, le=MAX_ATTEMPTS_MAX)
    repeatability_policy: str | None = Field(default=None, min_length=1, max_length=64)
    required_items_json: dict[str, Any] | None = None
    challenge_policy_json: dict[str, Any] | None = None
    reward_policy_json: dict[str, Any] | None = None
    fallback_policy_json: dict[str, Any] | None = None


class MissionRuntimePolicyUpsertPayload(BaseModel):
    """Minimal mission-scoped payload for the runtime policy upsert.

    The admin «Правила входа» panel edits entry_root_atomic and
    required_items_json. ``max_attempts`` and ``repeatability_policy`` are
    optional: when omitted the endpoint preserves the latest draft/published
    policy; a brand-new policy derives repeatability from the mission's
    reentry_cooldown_seconds (0 → one_time, > 0 → after_terminal). The
    contract-only fields (reward policy, fallback, feature flags) keep their
    defaults and are built by the endpoint. ``challenge_policy_json`` stays
    optional in the schema so team missions can supply their required cipher
    challenge, while solo / race / co-op missions may omit it.
    """

    entry_root_atomic: int = Field(ge=0, le=ENTRY_ROOT_ATOMIC_MAX)
    required_items_json: dict[str, Any] = Field(
        default_factory=lambda: {"schemaVersion": 1, "items": []}
    )
    max_attempts: int | None = Field(default=None, ge=1, le=MAX_ATTEMPTS_MAX)
    repeatability_policy: str | None = Field(default=None, max_length=64)
    challenge_policy_json: dict[str, Any] | None = None


def _new_id(prefix: str) -> str:
    return f"{prefix}-{uuid4().hex}"


def _get_mission_or_422(session: Session, mission_id: str) -> Mission:
    mission = session.get(Mission, mission_id)
    if mission is None:
        raise HTTPException(status_code=422, detail="Миссия не найдена.")
    return mission


def _get_policy_or_404(session: Session, policy_id: str) -> MissionRuntimePolicy:
    policy = session.get(MissionRuntimePolicy, policy_id)
    if policy is None:
        raise HTTPException(
            status_code=404, detail="Правило входа миссии не найдено."
        )
    return policy


def _next_version(session: Session, mission_id: str) -> int:
    latest = session.scalar(
        select(func.max(MissionRuntimePolicy.version)).where(
            MissionRuntimePolicy.mission_id == mission_id
        )
    )
    return (latest or 0) + 1


def _policy_arguments(
    *,
    mission_id: str,
    entry_root_atomic: int,
    max_attempts: int,
    repeatability_policy: str,
    required_items_json: dict[str, Any],
    challenge_policy_json: dict[str, Any],
    reward_policy_json: dict[str, Any],
    fallback_policy_json: dict[str, Any] | None,
    feature_flags_json: dict[str, Any],
) -> dict[str, Any]:
    return {
        "mission_id": mission_id,
        "entry_root_atomic": entry_root_atomic,
        "max_attempts": max_attempts,
        "repeatability_policy": repeatability_policy,
        "required_items_json": required_items_json,
        "challenge_policy_json": challenge_policy_json,
        "reward_policy_json": reward_policy_json,
        "fallback_policy_json": fallback_policy_json,
        "feature_flags_json": feature_flags_json,
    }


def _policy_arguments_from_policy(
    policy: MissionRuntimePolicy,
) -> dict[str, Any]:
    return _policy_arguments(
        mission_id=policy.mission_id,
        entry_root_atomic=policy.entry_root_atomic,
        max_attempts=policy.max_attempts,
        repeatability_policy=policy.repeatability_policy,
        required_items_json=policy.required_items_json,
        challenge_policy_json=policy.challenge_policy_json,
        reward_policy_json=policy.reward_policy_json,
        fallback_policy_json=policy.fallback_policy_json,
        feature_flags_json=policy.feature_flags_json,
    )


def _resolve_team_challenge_policy(
    session: Session,
    mission: Mission,
    submitted: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Собрать challenge policy команды из профиля мини-игры миссии.

    Team-миссии обязаны нести cipher challenge (контракт отклоняет пустое
    значение). Настройки сложности берутся из MinigameProfile (drumCount,
    falseChoicesPerDrum), алфавит — фиксированный cipher-алфавит игровых
    handler'ов. Явно переданный (непустой) challenge имеет приоритет.

    Возвращает None, если валидного профиля нет — тогда контракт даст
    прежнюю ошибку «challengePolicyJson required for team».
    """
    if submitted:
        return submitted
    if mission.mission_category != MISSION_CATEGORY_TEAM:
        return submitted  # solo/race/co-op: challenge опционален, трогать нечего
    profile_id = mission.minigame_profile_id
    if not profile_id:
        return None
    profile = session.get(MinigameProfile, profile_id)
    if (
        profile is None
        or profile.status != "published"
        or profile.game_type != "cipher"
    ):
        return None
    settings = profile.settings or {}
    return {
        "schemaVersion": SCHEMA_VERSION_ONE,
        "challengeType": CIPHER_CHALLENGE_TYPE,
        "drumCount": settings.get("drumCount", 4),
        "alphabet": list(CIPHER_ALPHABET),
        "falseChoicesPerDrum": settings.get("falseChoicesPerDrum", 2),
    }


def _validate_policy_via_contract(
    mission: Mission,
    *,
    mission_id: str,
    entry_root_atomic: Any,
    max_attempts: Any,
    repeatability_policy: Any,
    required_items_json: Any,
    challenge_policy_json: Any,
    reward_policy_json: Any,
    fallback_policy_json: Any,
    feature_flags_json: Any,
) -> dict[str, Any]:
    """Run the pure contract validator and map failures to 422.

    RuntimePolicyValidationError messages never echo submitted values, so they
    are safe to expose in an HTTP detail.
    """
    try:
        return validate_runtime_policy(
            mission_category=mission.mission_category,
            entry_root_atomic=entry_root_atomic,
            max_attempts=max_attempts,
            repeatability_policy=repeatability_policy,
            required_items_json=required_items_json,
            challenge_policy_json=challenge_policy_json,
            reward_policy_json=reward_policy_json,
            fallback_policy_json=fallback_policy_json,
            feature_flags_json=feature_flags_json,
        )
    except RuntimePolicyValidationError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


def _validate_publish_dependencies(
    session: Session,
    normalized: dict[str, Any],
) -> None:
    """Publish-time DB-backed checks required by the solo policy contract:
    every required item must exist and be published.

    The pure contract deliberately leaves database-dependent checks to the
    admin API layer that owns a session.
    """
    for requirement in normalized["requiredItems"]["items"]:
        item = session.get(Item, requirement["itemId"])
        if item is None or item.status != "published":
            raise HTTPException(
                status_code=422,
                detail=(
                    "Требуемый предмет не найден или не опубликован: "
                    f"{requirement['itemId']}."
                ),
            )


def _serialize_policy(policy: MissionRuntimePolicy) -> dict[str, Any]:
    return {
        "id": policy.id,
        "missionId": policy.mission_id,
        "version": policy.version,
        "status": policy.status,
        "entryRootAtomic": policy.entry_root_atomic,
        # Sprint 11.8 NanoROOT: параллельное дробное значение (nano).
        "entryRootAtomicNano": (
            policy.entry_root_atomic * NANO_PER_ROOT
            if policy.entry_root_atomic is not None
            else None
        ),
        "maxAttempts": policy.max_attempts,
        "repeatabilityPolicy": policy.repeatability_policy,
        "requiredItemsJson": policy.required_items_json,
        "challengePolicyJson": policy.challenge_policy_json,
        "rewardPolicyJson": policy.reward_policy_json,
        "fallbackPolicyJson": policy.fallback_policy_json,
        "featureFlagsJson": policy.feature_flags_json,
        "createdAt": policy.created_at.isoformat() if policy.created_at else None,
        "updatedAt": policy.updated_at.isoformat() if policy.updated_at else None,
    }


def _audit(
    session: Session,
    *,
    admin: AdminUser,
    action: str,
    policy: MissionRuntimePolicy,
    metadata: dict[str, Any],
    request: Request,
) -> None:
    write_admin_audit(
        session,
        actor=admin,
        action=action,
        entity_type="mission_runtime_policy",
        entity_id=policy.id,
        request=request,
        permission_code=POLICY_MANAGE_PERMISSION,
        metadata=metadata,
    )


def _publish_policy(
    session: Session,
    policy: MissionRuntimePolicy,
) -> tuple[bool, str | None]:
    """Transition to published; archive any previous published version.

    Returns ``(changed, previously_archived_policy_id)``. ``changed`` is False
    on an idempotent call for an already published row.
    """
    if policy.status == "published":
        return False, None

    previous = session.scalar(
        select(MissionRuntimePolicy).where(
            MissionRuntimePolicy.mission_id == policy.mission_id,
            MissionRuntimePolicy.status == "published",
            MissionRuntimePolicy.id != policy.id,
        )
    )
    archived_id: str | None = None
    if previous is not None:
        previous.status = "archived"
        # Flush immediately so the previous row stops being "published"
        # before the new one becomes "published"; the partial unique index
        # uq_mission_runtime_policies_one_published_per_mission is enforced
        # per statement and SQLAlchemy may otherwise batch both UPDATEs.
        session.flush()
        archived_id = previous.id

    policy.status = "published"
    return True, archived_id
@router.get("")
def list_admin_mission_runtime_policies(
    mission_id: str | None = None,
    _admin: AdminUser = Depends(require_permission(POLICY_READ_PERMISSION)),
):
    with SessionLocal.begin() as session:
        statement = select(MissionRuntimePolicy).order_by(
            MissionRuntimePolicy.mission_id,
            MissionRuntimePolicy.status,
            MissionRuntimePolicy.version.desc(),
        )
        if mission_id:
            statement = statement.where(
                MissionRuntimePolicy.mission_id == mission_id
            )
        policies = session.scalars(statement).all()

        return {
            "missionRuntimePolicies": [
                _serialize_policy(policy) for policy in policies
            ]
        }


@router.get("/{policy_id}")
def get_admin_mission_runtime_policy(
    policy_id: str,
    _admin: AdminUser = Depends(require_permission(POLICY_READ_PERMISSION)),
):
    with SessionLocal.begin() as session:
        policy = _get_policy_or_404(session, policy_id)
        return {"missionRuntimePolicy": _serialize_policy(policy)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_admin_mission_runtime_policy(
    payload: AdminMissionRuntimePolicyCreatePayload,
    request: Request,
    admin: AdminUser = Depends(require_permission(POLICY_MANAGE_PERMISSION)),
):
    with SessionLocal.begin() as session:
        mission = _get_mission_or_422(session, payload.mission_id)

        arguments = _policy_arguments(
            mission_id=payload.mission_id,
            entry_root_atomic=payload.entry_root_atomic,
            max_attempts=payload.max_attempts,
            repeatability_policy=payload.repeatability_policy,
            required_items_json=payload.required_items_json,
            challenge_policy_json=(
                _resolve_team_challenge_policy(
                    session,
                    mission,
                    payload.challenge_policy_json,
                )
                or {}
            ),
            reward_policy_json=payload.reward_policy_json,
            fallback_policy_json=payload.fallback_policy_json,
            feature_flags_json=payload.feature_flags_json,
        )
        _validate_policy_via_contract(mission, **arguments)

        version = _next_version(session, payload.mission_id)

        policy = MissionRuntimePolicy(
            id=_new_id("mission-runtime-policy"),
            version=version,
            status="draft",
            **arguments,
        )
        session.add(policy)
        session.flush()

        _audit(
            session,
            admin=admin,
            action="mission_runtime_policy.created",
            policy=policy,
            metadata={
                "missionId": policy.mission_id,
                "version": policy.version,
                "status": policy.status,
            },
            request=request,
        )

        return {"missionRuntimePolicy": _serialize_policy(policy)}


@router.patch("/{policy_id}")
def update_admin_mission_runtime_policy(
    policy_id: str,
    payload: AdminMissionRuntimePolicyUpdatePayload,
    request: Request,
    admin: AdminUser = Depends(require_permission(POLICY_MANAGE_PERMISSION)),
):
    updates = payload.model_dump(exclude_unset=True)

    if not updates:
        raise HTTPException(
            status_code=422,
            detail="Передайте хотя бы одно поле для изменения.",
        )

    with SessionLocal.begin() as session:
        policy = _get_policy_or_404(session, policy_id)

        if policy.status == "archived":
            raise HTTPException(
                status_code=409,
                detail="Архивные правила входа миссии изменять нельзя.",
            )
        if policy.status == "published":
            raise HTTPException(
                status_code=409,
                detail=(
                    "Опубликованные правила входа миссии изменять нельзя. "
                    "Создайте новую версию и опубликуйте её."
                ),
            )

        for field_name in UPDATABLE_FIELDS:
            if field_name in updates:
                setattr(policy, field_name, updates[field_name])

        mission = session.get(Mission, policy.mission_id)
        if mission is None:  # FK RESTRICT makes this unreachable; safety net.
            raise HTTPException(status_code=422, detail="Миссия не найдена.")
        _validate_policy_via_contract(
            mission, **_policy_arguments_from_policy(policy)
        )

        session.flush()

        _audit(
            session,
            admin=admin,
            action="mission_runtime_policy.updated",
            policy=policy,
            metadata={
                "missionId": policy.mission_id,
                "version": policy.version,
                "status": policy.status,
                "changedFields": [
                    field for field in UPDATABLE_FIELDS if field in updates
                ],
            },
            request=request,
        )

        return {"missionRuntimePolicy": _serialize_policy(policy)}
@router.post("/{policy_id}/publish")
def publish_admin_mission_runtime_policy(
    policy_id: str,
    request: Request,
    admin: AdminUser = Depends(require_permission(POLICY_MANAGE_PERMISSION)),
):
    with SessionLocal.begin() as session:
        policy = _get_policy_or_404(session, policy_id)

        if policy.status == "archived":
            raise HTTPException(
                status_code=409,
                detail=(
                    "Архивные правила входа миссии нельзя публиковать. "
                    "Создайте новую версию."
                ),
            )

        mission = session.get(Mission, policy.mission_id)
        normalized = _validate_policy_via_contract(
            mission, **_policy_arguments_from_policy(policy)
        )
        _validate_publish_dependencies(session, normalized)

        changed, archived_id = _publish_policy(session, policy)
        if not changed:
            # Idempotent repeat of an already published policy.
            return {"missionRuntimePolicy": _serialize_policy(policy)}

        session.flush()

        _audit(
            session,
            admin=admin,
            action="mission_runtime_policy.published",
            policy=policy,
            metadata={
                "missionId": policy.mission_id,
                "version": policy.version,
                "previousStatus": "draft",
                "previousPublishedArchived": archived_id,
            },
            request=request,
        )

        return {"missionRuntimePolicy": _serialize_policy(policy)}


@router.post("/{policy_id}/unpublish")
def unpublish_admin_mission_runtime_policy(
    policy_id: str,
    request: Request,
    admin: AdminUser = Depends(require_permission(POLICY_MANAGE_PERMISSION)),
):
    with SessionLocal.begin() as session:
        policy = _get_policy_or_404(session, policy_id)

        if policy.status == "archived":
            raise HTTPException(
                status_code=409,
                detail=(
                    "Архивные правила входа миссии нельзя отозвать в черновик."
                ),
            )

        if policy.status == "draft":
            # Idempotent repeat of an already draft policy.
            return {"missionRuntimePolicy": _serialize_policy(policy)}

        previous_status = policy.status
        policy.status = "draft"
        session.flush()

        _audit(
            session,
            admin=admin,
            action="mission_runtime_policy.unpublished",
            policy=policy,
            metadata={
                "missionId": policy.mission_id,
                "version": policy.version,
                "previousStatus": previous_status,
            },
            request=request,
        )

        return {"missionRuntimePolicy": _serialize_policy(policy)}


@router.post("/{policy_id}/archive")
def archive_admin_mission_runtime_policy(
    policy_id: str,
    request: Request,
    admin: AdminUser = Depends(require_permission(POLICY_MANAGE_PERMISSION)),
):
    with SessionLocal.begin() as session:
        policy = _get_policy_or_404(session, policy_id)

        if policy.status == "archived":
            # Idempotent repeat of an already archived policy.
            return {"missionRuntimePolicy": _serialize_policy(policy)}

        previous_status = policy.status
        policy.status = "archived"
        session.flush()

        _audit(
            session,
            admin=admin,
            action="mission_runtime_policy.archived",
            policy=policy,
            metadata={
                "missionId": policy.mission_id,
                "version": policy.version,
                "previousStatus": previous_status,
            },
            request=request,
        )

        return {"missionRuntimePolicy": _serialize_policy(policy)}
    feature_flags_json: dict[str, Any] | None = None


@router_missions.get("/{mission_id}/runtime-policy")
def get_mission_runtime_policy(
    mission_id: str,
    _actor: AdminUser = Depends(require_permission(POLICY_READ_PERMISSION)),
):
    """Runtime policy миссии (published если есть, иначе последняя draft).

    Возвращает ``{"runtimePolicy": null}`` если policy нет и 404 если миссии
    нет. Ключ ``runtimePolicy`` намеренно отличается от ``missionRuntimePolicy``
    (роутер mission-runtime-policies): endpoint смотрит на миссию, а не на
    отдельную версию policy.
    """
    with SessionLocal.begin() as session:
        mission = session.get(Mission, mission_id)
        if mission is None:
            raise HTTPException(status_code=404, detail="Миссия не найдена.")

        policy = session.scalar(
            select(MissionRuntimePolicy)
            .where(
                MissionRuntimePolicy.mission_id == mission_id,
                MissionRuntimePolicy.status == "published",
            )
            .order_by(
                MissionRuntimePolicy.version.desc(),
                MissionRuntimePolicy.id.desc(),
            )
        )
        if policy is None:
            policy = session.scalar(
                select(MissionRuntimePolicy)
                .where(
                    MissionRuntimePolicy.mission_id == mission_id,
                    MissionRuntimePolicy.status == "draft",
                )
                .order_by(
                    MissionRuntimePolicy.version.desc(),
                    MissionRuntimePolicy.id.desc(),
                )
            )

        return {"runtimePolicy": _serialize_policy(policy) if policy else None}


@router_missions.put("/{mission_id}/runtime-policy")
def upsert_mission_runtime_policy(
    mission_id: str,
    payload: MissionRuntimePolicyUpsertPayload,
    request: Request,
    actor: AdminUser = Depends(require_permission(POLICY_MANAGE_PERMISSION)),
):
    """Создать или обновить runtime policy миссии через mission_id (умный PUT).

    Если у миссии уже есть черновик (status='draft') — он обновляется на
    месте: id и version не меняются, меняется содержимое. Если черновика нет,
    но есть published — создаётся новая draft-версия (version = max + 1).
    Если policy ещё нет — создаётся version 1. Возвращает 404 если миссии нет.

    Опубликованная policy никогда не меняется, archive не перезаписывается.
    Если ``max_attempts`` / ``repeatability_policy`` не переданы, берутся из
    текущей draft/published политики (для новой политики repeatability
    выводится из ``Mission.reentry_cooldown_seconds``: 0 → one_time, > 0 →
    after_terminal). Скрытые поля, которые не редактирует панель «Правила
    входа», не затираются: challenge и reward policy сохраняются из текущей
    draft/published политики. Reward пересобирается только при смене
    ``max_attempts`` (или для новой политики); challenge для команды, если
    его ещё нет, строится из профиля мини-игры.
    """
    with SessionLocal.begin() as session:
        mission = session.get(Mission, mission_id)
        if mission is None:
            raise HTTPException(status_code=404, detail="Миссия не найдена.")

        # Админ-панель «Правила входа» меняет только цену и ключи. Если
        # max_attempts / repeatability_policy не переданы, сохраняем их из
        # текущей draft или published политики: иначе каждый save молча
        # сбрасывал политику к after_terminal/3 и одноразовые миссии
        # становились повторяемыми. Для новой политики повторяемость берём
        # из поля миссии «Повторное взятие» (0 → one_time, > 0 → after_terminal).
        draft = session.scalar(
            select(MissionRuntimePolicy)
            .where(
                MissionRuntimePolicy.mission_id == mission_id,
                MissionRuntimePolicy.status == "draft",
            )
            .order_by(
                MissionRuntimePolicy.version.desc(),
                MissionRuntimePolicy.id.desc(),
            )
            .limit(1)
        )
        existing_policy = draft or session.scalar(
            select(MissionRuntimePolicy)
            .where(
                MissionRuntimePolicy.mission_id == mission_id,
                MissionRuntimePolicy.status == "published",
            )
            .order_by(
                MissionRuntimePolicy.version.desc(),
                MissionRuntimePolicy.id.desc(),
            )
            .limit(1)
        )
        max_attempts_changed = (
            payload.max_attempts is not None
            and (
                existing_policy is None
                or payload.max_attempts != existing_policy.max_attempts
            )
        )

        # Панель «Правила входа» не редактирует challenge и reward policy.
        # Не затираем уже настроенные значения при сохранении цены/ключей.
        stored_challenge = payload.challenge_policy_json
        if stored_challenge is None and existing_policy is not None:
            stored_challenge = dict(existing_policy.challenge_policy_json or {})
        # Team-миссия обязана нести cipher challenge. Если его ещё нет,
        # берём настройки из профиля мини-игры миссии (minigame_profile_id) —
        # контракт по-прежнему валидирует результат.
        stored_challenge = (
            _resolve_team_challenge_policy(
                session, mission, (stored_challenge or None)
            )
            or {}
        )

        effective_max_attempts = (
            payload.max_attempts
            if payload.max_attempts is not None
            else (
                existing_policy.max_attempts
                if existing_policy is not None
                else 3
            )
        )
        if payload.repeatability_policy is not None:
            effective_repeatability = payload.repeatability_policy
        elif existing_policy is not None:
            effective_repeatability = existing_policy.repeatability_policy
        elif mission.reentry_cooldown_seconds > 0:
            effective_repeatability = "after_terminal"
        else:
            effective_repeatability = "one_time"

        # Sprint 8.14 (шаг 4): скрытый reward-блок собирается из System
        # Settings missions.default_attempt_reward_multipliers
        # (= [1.0, 0.5, 0.25] в БД) вместо захардкоженных [1.0] * max_attempts.
        # При несовпадении длины настройки с max_attempts (или отсутствии
        # настройки) — fallback на [1.0] (прежнее поведение).
        default_multipliers_raw = _read_setting(
            session, "missions.default_attempt_reward_multipliers"
        )
        if not (
            isinstance(default_multipliers_raw, list)
            and len(default_multipliers_raw) == effective_max_attempts
        ):
            default_multipliers_raw = [1.0] * effective_max_attempts

        # Каноническая форма хранения — десятичные строки
        # (["1", "0.5", "0.25"]); float-значения настройки контрактный
        # валидатор приводит сам. Некорректные значения (вне [0, 1]) — тоже
        # fallback на 1.0, чтобы не допускать невалидные множители в БД.
        try:
            reward_policy_json = validate_reward_policy(
                {
                    "schemaVersion": 1,
                    "attemptMultipliers": default_multipliers_raw,
                    "rewards": [],
                },
                max_attempts=effective_max_attempts,
            )
        except RuntimePolicyValidationError:
            reward_policy_json = {
                "schemaVersion": 1,
                "attemptMultipliers": [1.0] * effective_max_attempts,
                "rewards": [],
            }

        if existing_policy is not None and not max_attempts_changed:
            # Сохраняем кастомные множители/награды, если админ не менял
            # число попыток. Повреждённую или legacy-политику оставляем на
            # собранном выше безопасном дефолте.
            try:
                reward_policy_json = validate_reward_policy(
                    existing_policy.reward_policy_json,
                    max_attempts=effective_max_attempts,
                )
            except RuntimePolicyValidationError:
                pass

        policy_values = {
            "entry_root_atomic": payload.entry_root_atomic,
            "required_items_json": payload.required_items_json,
            "max_attempts": effective_max_attempts,
            "repeatability_policy": effective_repeatability,
            "challenge_policy_json": stored_challenge,
            "reward_policy_json": reward_policy_json,
            "fallback_policy_json": None,
            "feature_flags_json": {},
        }

        _validate_policy_via_contract(
            mission, **_policy_arguments(mission_id=mission_id, **policy_values)
        )

        # Умный PUT: draft уже найден выше (id и version не меняются).
        if draft is not None:
            for field_name, value in policy_values.items():
                setattr(draft, field_name, value)
            session.flush()

            _audit(
                session,
                admin=actor,
                action="mission_runtime_policy.upserted",
                policy=draft,
                metadata={
                    "missionId": draft.mission_id,
                    "version": draft.version,
                    "status": draft.status,
                },
                request=request,
            )

            return {"runtimePolicy": _serialize_policy(draft)}

        version = _next_version(session, mission_id)
        policy = MissionRuntimePolicy(
            id=_new_id("mission-runtime-policy"),
            version=version,
            status="draft",
            mission_id=mission_id,
            **policy_values,
        )
        session.add(policy)
        session.flush()

        _audit(
            session,
            admin=actor,
            action="mission_runtime_policy.upserted",
            policy=policy,
            metadata={
                "missionId": policy.mission_id,
                "version": policy.version,
                "status": policy.status,
            },
            request=request,
        )

        return {"runtimePolicy": _serialize_policy(policy)}