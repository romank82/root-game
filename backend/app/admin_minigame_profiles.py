"""Admin CRUD for minigame profile settings (Sprint 8.17, шаг 3).

Справочник переиспользуемых настроек мини-игр (cipher / code_repair /
text_answer): один профиль может применяться во многих миссиях. Поля и роли
сверены с admin_geo_zones.py (CRUD, аудит через write_admin_audit, rights).

Жизненный цикл: draft -> published -> archived. reverse-переходы запрещены;
опубликовать можно только профиль с непустыми настройками (иначе миссия,
использующая профиль, была бы нерешаемой).
"""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.admin_access import require_permission
from app.admin_audit import write_admin_audit
from app.db import SessionLocal
from app.models import AdminUser, MinigameProfile, Mission

router = APIRouter(
    prefix="/api/v1/admin/minigame-profiles",
    tags=["admin-minigame-profiles"],
)

MINIGAME_PROFILES_READ_PERMISSION = "minigame_profiles.read"
MINIGAME_PROFILES_MANAGE_PERMISSION = "minigame_profiles.manage"

# Сверено с mission_type в content_contract.py / admin_missions.py.
# Sprint Memory-2a: добавлен game_type "memory" (пары карточек).
VALID_GAME_TYPES = frozenset({"cipher", "code_repair", "text_answer", "memory", "impulse", "commutation", "laser"})


def _validate_settings(game_type: str, settings: dict) -> dict:
    """Валидирует settings по game_type. Возвращает очищенный dict.

    Sprint 8.17: только параметры сложности. Алфавит и код генерирует
    backend при каждой попытке (не в профиле).
    """
    allowed_by_type = {
        "cipher": {"drumCount", "falseChoicesPerDrum", "timeLimitSeconds"},
        "code_repair": {"maxBlocks"},  # пока заглушка
        "text_answer": set(),  # пока заглушка
        # Sprint Memory-2a: параметры сложности memory (пары карточек).
        "memory": {"grid_size", "time_limit_seconds"},
        # Impulse: последовательность сигналов (snake_case, как у memory).
        "impulse": {
            "sequence_length",
            "node_count",
            "flash_duration_ms",
            "gap_ms",
            "time_limit_seconds",
        },
        # Commutation: поворот плиток-проводов.
        "commutation": {"grid_size", "time_limit_seconds"},
        # Laser: поворот зеркал, луч и приёмник.
        "laser": {"grid_size", "time_limit_seconds"},
    }
    allowed = allowed_by_type.get(game_type)
    if allowed is None:
        raise HTTPException(422, f"Неизвестный game_type: {game_type}.")
    extra = set(settings.keys()) - allowed
    if extra:
        raise HTTPException(
            422,
            f"Лишние поля для {game_type}: {sorted(extra)}. "
            f"Разрешены: {sorted(allowed)}.",
        )
    # Валидация значений для cipher
    if game_type == "cipher":
        drum_count = settings.get("drumCount")
        if not isinstance(drum_count, int) or not (2 <= drum_count <= 12):
            raise HTTPException(422, "drumCount должен быть int 2..12.")
        false_choices = settings.get("falseChoicesPerDrum")
        if not isinstance(false_choices, int) or not (0 <= false_choices <= 36):
            raise HTTPException(422, "falseChoicesPerDrum должен быть int 0..36.")
        time_limit = settings.get("timeLimitSeconds")
        if time_limit is not None and (
            not isinstance(time_limit, int) or not (1 <= time_limit <= 3600)
        ):
            raise HTTPException(422, "timeLimitSeconds должен быть null или int 1..3600.")
    # Impulse: последовательность сигналов.
    if game_type == "impulse":
        sequence_length = settings.get("sequence_length", 5)
        if (
            not isinstance(sequence_length, int)
            or isinstance(sequence_length, bool)
            or not (3 <= sequence_length <= 12)
        ):
            raise HTTPException(422, "sequence_length должен быть int 3..12.")
        node_count = settings.get("node_count", 9)
        if (
            not isinstance(node_count, int)
            or isinstance(node_count, bool)
            or node_count not in (4, 6, 9)
        ):
            raise HTTPException(422, "node_count должен быть 4, 6 или 9.")
        flash_duration_ms = settings.get("flash_duration_ms", 420)
        if (
            not isinstance(flash_duration_ms, int)
            or isinstance(flash_duration_ms, bool)
            or not (180 <= flash_duration_ms <= 900)
        ):
            raise HTTPException(422, "flash_duration_ms должен быть int 180..900.")
        gap_ms = settings.get("gap_ms", 180)
        if (
            not isinstance(gap_ms, int)
            or isinstance(gap_ms, bool)
            or not (60 <= gap_ms <= 600)
        ):
            raise HTTPException(422, "gap_ms должен быть int 60..600.")
        time_limit_seconds = settings.get("time_limit_seconds")
        if time_limit_seconds is not None and (
            not isinstance(time_limit_seconds, int)
            or isinstance(time_limit_seconds, bool)
            or not (1 <= time_limit_seconds <= 3600)
        ):
            raise HTTPException(
                422,
                "time_limit_seconds должен быть null или int 1..3600.",
            )
    # Commutation: поворот плиток-проводов.
    if game_type == "commutation":
        grid_size = settings.get("grid_size", 5)
        if (
            not isinstance(grid_size, int)
            or isinstance(grid_size, bool)
            or grid_size not in (4, 5, 6)
        ):
            raise HTTPException(422, "grid_size должен быть 4, 5 или 6.")
        time_limit_seconds = settings.get("time_limit_seconds")
        if time_limit_seconds is not None and (
            not isinstance(time_limit_seconds, int)
            or isinstance(time_limit_seconds, bool)
            or not (1 <= time_limit_seconds <= 3600)
        ):
            raise HTTPException(
                422,
                "time_limit_seconds должен быть null или int 1..3600.",
            )
    # Laser: поворот зеркал (сетка 5..7).
    if game_type == "laser":
        grid_size = settings.get("grid_size", 6)
        if (
            not isinstance(grid_size, int)
            or isinstance(grid_size, bool)
            or grid_size not in (5, 6, 7)
        ):
            raise HTTPException(422, "grid_size должен быть 5, 6 или 7.")
        time_limit_seconds = settings.get("time_limit_seconds")
        if time_limit_seconds is not None and (
            not isinstance(time_limit_seconds, int)
            or isinstance(time_limit_seconds, bool)
            or not (1 <= time_limit_seconds <= 3600)
        ):
            raise HTTPException(
                422,
                "time_limit_seconds должен быть null или int 1..3600.",
            )
    # Sprint Memory-2a: валидация значений memory.
    if game_type == "memory":
        # grid_size отсутствует → дефолт 4 (чётная сетка обязательна: сетка
        # разбивается на пары, нечётное число клеток дало бы «лишнюю» карточку).
        grid_size = settings.get("grid_size", 4)
        if (
            not isinstance(grid_size, int)
            or isinstance(grid_size, bool)
            or grid_size % 2 != 0
            or not (4 <= grid_size <= 8)
        ):
            raise HTTPException(
                422,
                "grid_size должен быть чётным int 4..8 (нечётный размер запрещён).",
            )
        time_limit_seconds = settings.get("time_limit_seconds")
        if time_limit_seconds is not None and (
            not isinstance(time_limit_seconds, int)
            or isinstance(time_limit_seconds, bool)
            or not (1 <= time_limit_seconds <= 3600)
        ):
            raise HTTPException(
                422,
                "time_limit_seconds должен быть null или int 1..3600.",
            )
    return settings


class AdminMinigameProfileCreatePayload(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    game_type: str = Field(min_length=1, max_length=64)
    settings: dict[str, Any] = Field(default_factory=dict)


class AdminMinigameProfileUpdatePayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    game_type: str | None = Field(default=None, min_length=1, max_length=64)
    settings: dict[str, Any] | None = None


class AdminMinigameProfileResponse(BaseModel):
    """Схема ответа (camelCase) для OpenAPI-документации."""

    id: str
    name: str
    gameType: str
    settings: dict[str, Any]
    status: str
    createdAt: str | None = None
    updatedAt: str | None = None


def _new_id() -> str:
    return f"minigame-profile-{uuid4().hex}"


def _normalize_name(name: str) -> str:
    stripped = name.strip()
    if not stripped:
        raise HTTPException(status_code=422, detail="name не может быть пустым.")
    return stripped


def _validate_game_type(game_type: str) -> None:
    if game_type not in VALID_GAME_TYPES:
        raise HTTPException(
            status_code=422,
            detail=(
                "Недопустимый game_type. Разрешены: "
                f"{', '.join(sorted(VALID_GAME_TYPES))}."
            ),
        )


def _profile_used_by_mission_id(
    session: Session,
    profile_id: str,
) -> str | None:
    """id миссии, использующей профиль (одиночная ссылка или random-пул)."""
    used = session.scalar(
        select(Mission.id)
        .where(Mission.minigame_profile_id == profile_id)
        .limit(1)
    )
    if used is not None:
        return used
    random_missions = session.scalars(
        select(Mission).where(Mission.mission_type == "random")
    )
    for mission in random_missions:
        ids = mission.random_minigame_profile_ids or []
        if isinstance(ids, list) and profile_id in ids:
            return mission.id
    return None


def _serialize(profile: MinigameProfile) -> dict[str, Any]:
    return {
        "id": profile.id,
        "name": profile.name,
        "gameType": profile.game_type,
        "settings": profile.settings or {},
        "status": profile.status,
        "createdAt": profile.created_at.isoformat() if profile.created_at else None,
        "updatedAt": profile.updated_at.isoformat() if profile.updated_at else None,
    }


def _audit(
    session: Session,
    *,
    admin: AdminUser,
    action: str,
    profile_id: str,
    metadata: dict[str, Any],
    request: Request,
) -> None:
    write_admin_audit(
        session,
        actor=admin,
        action=action,
        entity_type="minigame_profile",
        entity_id=profile_id,
        request=request,
        permission_code=MINIGAME_PROFILES_MANAGE_PERMISSION,
        metadata=metadata,
    )


@router.get("")
def list_admin_minigame_profiles(
    _admin: AdminUser = Depends(
        require_permission(MINIGAME_PROFILES_READ_PERMISSION)
    ),
):
    with SessionLocal.begin() as session:
        profiles = session.scalars(
            select(MinigameProfile).order_by(MinigameProfile.name)
        ).all()
        return {
            "minigameProfiles": [_serialize(profile) for profile in profiles]
        }


@router.get("/{profile_id}")
def get_admin_minigame_profile(
    profile_id: str,
    _admin: AdminUser = Depends(
        require_permission(MINIGAME_PROFILES_READ_PERMISSION)
    ),
):
    with SessionLocal.begin() as session:
        profile = session.get(MinigameProfile, profile_id)

        if profile is None:
            raise HTTPException(
                status_code=404, detail="Профиль мини-игры не найден."
            )

        return {"minigameProfile": _serialize(profile)}


@router.post("", status_code=status.HTTP_201_CREATED)
def create_admin_minigame_profile(
    payload: AdminMinigameProfileCreatePayload,
    request: Request,
    admin: AdminUser = Depends(
        require_permission(MINIGAME_PROFILES_MANAGE_PERMISSION)
    ),
):
    name = _normalize_name(payload.name)
    _validate_game_type(payload.game_type)
    settings = _validate_settings(payload.game_type, payload.settings or {})

    with SessionLocal.begin() as session:
        if session.scalar(
            select(MinigameProfile.id).where(MinigameProfile.name == name)
        ):
            raise HTTPException(
                status_code=409,
                detail="Профиль мини-игры с таким name уже существует.",
            )

        profile = MinigameProfile(
            id=_new_id(),
            name=name,
            game_type=payload.game_type,
            settings=settings,
            status="draft",
        )
        session.add(profile)
        session.flush()

        _audit(
            session,
            admin=admin,
            action="minigame_profile.created",
            profile_id=profile.id,
            metadata={
                "name": profile.name,
                "gameType": profile.game_type,
                "status": profile.status,
            },
            request=request,
        )

        return {"minigameProfile": _serialize(profile)}


@router.patch("/{profile_id}")
def update_admin_minigame_profile(
    profile_id: str,
    payload: AdminMinigameProfileUpdatePayload,
    request: Request,
    admin: AdminUser = Depends(
        require_permission(MINIGAME_PROFILES_MANAGE_PERMISSION)
    ),
):
    updates = payload.model_dump(exclude_unset=True)

    if not updates:
        raise HTTPException(
            status_code=422,
            detail="Передайте хотя бы одно поле для изменения.",
        )

    name = _normalize_name(payload.name) if payload.name is not None else None
    if payload.game_type is not None:
        _validate_game_type(payload.game_type)

    with SessionLocal.begin() as session:
        profile = session.get(MinigameProfile, profile_id)

        if profile is None:
            raise HTTPException(
                status_code=404, detail="Профиль мини-игры не найден."
            )

        changed_fields: list[str] = []

        if name is not None and name != profile.name:
            existing = session.scalar(
                select(MinigameProfile.id).where(
                    MinigameProfile.name == name,
                    MinigameProfile.id != profile.id,
                )
            )
            if existing is not None:
                raise HTTPException(
                    status_code=409,
                    detail="Профиль мини-игры с таким name уже существует.",
                )
            profile.name = name
            changed_fields.append("name")

        if payload.game_type is not None:
            if payload.game_type != profile.game_type:
                used_by_mission = _profile_used_by_mission_id(
                    session, profile.id
                )
                if used_by_mission is not None:
                    raise HTTPException(
                        status_code=409,
                        detail=(
                            "Нельзя менять game_type профиля: он используется "
                            "миссией. Сначала отвяжите профиль от миссий."
                        ),
                    )
            profile.game_type = payload.game_type
            changed_fields.append("game_type")

        if payload.settings is not None:
            game_type_used = payload.game_type or profile.game_type
            profile.settings = _validate_settings(
                game_type_used, payload.settings or {}
            )
            changed_fields.append("settings")

        session.flush()

        _audit(
            session,
            admin=admin,
            action="minigame_profile.updated",
            profile_id=profile.id,
            metadata={
                "changedFields": changed_fields,
                "status": profile.status,
            },
            request=request,
        )

        return {"minigameProfile": _serialize(profile)}


@router.post("/{profile_id}/publish")
def publish_admin_minigame_profile(
    profile_id: str,
    request: Request,
    admin: AdminUser = Depends(
        require_permission(MINIGAME_PROFILES_MANAGE_PERMISSION)
    ),
):
    with SessionLocal.begin() as session:
        profile = session.get(MinigameProfile, profile_id)

        if profile is None:
            raise HTTPException(
                status_code=404, detail="Профиль мини-игры не найден."
            )

        if profile.status == "published":
            raise HTTPException(
                status_code=422, detail="Профиль уже опубликован."
            )

        if not profile.settings:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Нельзя опубликовать профиль с пустыми настройками: "
                    "заполните settings."
                ),
            )

        profile.status = "published"
        session.flush()

        _audit(
            session,
            admin=admin,
            action="minigame_profile.published",
            profile_id=profile.id,
            metadata={"status": profile.status, "gameType": profile.game_type},
            request=request,
        )

        return {"minigameProfile": _serialize(profile)}


@router.post("/{profile_id}/archive")
def archive_admin_minigame_profile(
    profile_id: str,
    request: Request,
    admin: AdminUser = Depends(
        require_permission(MINIGAME_PROFILES_MANAGE_PERMISSION)
    ),
):
    with SessionLocal.begin() as session:
        profile = session.get(MinigameProfile, profile_id)

        if profile is None:
            raise HTTPException(
                status_code=404, detail="Профиль мини-игры не найден."
            )

        if profile.status == "archived":
            raise HTTPException(
                status_code=422, detail="Профиль уже архивирован."
            )

        used_by_mission = _profile_used_by_mission_id(session, profile.id)
        if used_by_mission is not None:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Нельзя архивировать профиль: он используется миссией. "
                    "Сначала отвяжите профиль от миссий."
                ),
            )

        profile.status = "archived"
        session.flush()

        _audit(
            session,
            admin=admin,
            action="minigame_profile.archived",
            profile_id=profile.id,
            metadata={"status": profile.status, "gameType": profile.game_type},
            request=request,
        )

        return {"minigameProfile": _serialize(profile)}


