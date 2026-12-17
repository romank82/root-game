from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    Numeric,
    String,
    Index,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


from app.geo_team_runtime_models import (  # noqa: F401
    InventoryEvent,
    InventoryReservation,
    LocationProof,
    MissionAttempt,
    MissionRun,
    MissionRuntimePolicy,
    MissionSettlement,
    PlayerFallbackEntitlement,
    TeamSession,
    TeamSessionMember,
    WalletReservation,
)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class Season(TimestampMixin, Base):
    __tablename__ = "seasons"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class MinigameProfile(TimestampMixin, Base):
    """Профиль настроек мини-игры (Sprint 8.17).

    Отдельно от Mission: один профиль может использоваться во многих миссиях.
    Настройки зависят от game_type (cipher, code_repair, text_answer).
    """

    __tablename__ = "minigame_profiles"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    game_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    # JSON: настройки по game_type. Для cipher: { drumCount, falseChoicesPerDrum, timeLimitSeconds }.
    # alphabet/combination живут в mission.content.ui только для legacy-миссий без профиля.
    # или { blocks, correctSequence } (code_repair)
    # или { acceptedAnswers } (text_answer)
    settings: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
        index=True,
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_minigame_profiles_status",
        ),
    )


class Mission(TimestampMixin, Base):
    __tablename__ = "missions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    season_id: Mapped[str] = mapped_column(
        ForeignKey("seasons.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )

    # Геозона-шаблон: сервер сгенерирует координаты при взятии миссии (Sprint 8.2).
    # Привязка опциональна для draft, но обязательна для published (правило в admin_missions).
    geo_zone_id: Mapped[str | None] = mapped_column(
        ForeignKey("geo_zones.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # AR-объект: показывается игроку после сканирования QR (Sprint 8.6+).
    # Привязка опциональна для draft, обязательна для published.
    ar_object_id: Mapped[str | None] = mapped_column(
        ForeignKey("ar_objects.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Профиль мини-игры: переиспользуемые настройки из справочника (Sprint 8.17).
    # Обязателен для published cipher (реализовано 8.17.19, admin_missions._validate_for_publish).
    minigame_profile_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("minigame_profiles.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Случайная мини-игра (mission_type="random"): JSON-список id профилей,
    # по одному на игру. При взятии миссии сервер равновероятно выбирает один
    # профиль и фиксирует игру на весь заход (progress.random_minigame).
    random_minigame_profile_ids: Mapped[list] = mapped_column(
        JSON,
        nullable=False,
        default=list,
    )
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    mission_type: Mapped[str] = mapped_column(String(64), nullable=False)
    mission_category: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="solo",
        index=True,
        comment=("Категория участия: solo / team / race / co-op. "
                 "Определяет флоу прохождения."),
    )
    mission_layer: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="solo",
        index=True,
        comment=(
            "Слой миссии: story (сюжетная), team (командная), solo "
            "(индивидуальная). Используется для UI-группировки, цветов "
            "и правила '≤1 активной на слой для игрока'."
        ),
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Параметры отображения механики: вопрос, инструкция, блоки и т.п.
    # Правильные ответы и чувствительные данные не должны попадать в API игрока.
    content: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # Закрытые параметры проверки: ответы, правильный порядок, QR-secret.
    # В будущем они будут исключаться из всех player API-схем.
    validation_config: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    # Sprint Trans-2a: ручные переводы публичного контента (title, description,
    # content.ui) по языкам. Структуру карты и её валидацию вводит API-слой
    # (Trans-2b); пока поле не читается и не пишется существующими роутами,
    # поэтому nullable и default=None — обратная совместимость полная.
    translations: Mapped[dict | None] = mapped_column(
        JSON,
        nullable=True,
        default=None,
    )

    # Sprint Trans-2a: статус перевода контента: none / partial / complete.
    # Кэш состояния, пересчитывается сервером при сохранении переводов.
    translation_status: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
        default="none",
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Лимит времени на выполнение задания в секундах.
    # None = без ограничения. Устанавливается админом в CMS.
    execution_time_limit_seconds: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        default=None,
    )

    # reentry_cooldown_seconds: таймер восстановления (после завершения
    # или провала). 0 = одноразовая: после успеха/провала закрывается
    # навсегда, независимо от runtime policy. > 0 = повторяемая с перерывом.
    # Runtime policy может только сузить повтор (one_time/after_failure_only),
    # но не открыть одноразовую миссию заново.
    reentry_cooldown_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # Цепочка разблокировки: эта миссия станет available только после того,
    # как указанная миссия будет ЗАВЕРШЕНА. Что считать завершением —
    # определяет unlock_condition. None = нет зависимости.
    unlock_after_mission_id: Mapped[str | None] = mapped_column(
        ForeignKey("missions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # Каким исходом предыдущей миссии открывается эта:
    #   after_any_outcome  — любой окончательный исход: успех, провал,
    #                        отмена админом. Цепочка не ломается, если
    #                        игрок провалил одноразовую миссию.
    #   after_completed    — только успешное выполнение (жёсткая проверка).
    # По умолчанию after_any_outcome: иначе провал одноразовой миссии
    # запирал игрока навсегда (см. docs/tech-debt.md, P1).
    unlock_condition: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="after_any_outcome",
        server_default="after_any_outcome",
    )

    __table_args__ = (
        CheckConstraint(
            "mission_category IN ('solo', 'team', 'race', 'co-op')",
            name="ck_missions_mission_category",
        ),
        CheckConstraint(
            "mission_layer IN ('story', 'team', 'solo')",
            name="ck_missions_mission_layer",
        ),
        CheckConstraint(
            "execution_time_limit_seconds IS NULL OR execution_time_limit_seconds > 0",
            name="ck_missions_execution_time_limit_positive",
        ),
        CheckConstraint(
            "unlock_condition IN ('after_any_outcome', 'after_completed')",
            name="ck_missions_unlock_condition",
        ),
        CheckConstraint(
            "reentry_cooldown_seconds >= 0",
            name="ck_missions_reentry_cooldown_nonnegative",
        ),
    )


class MissionRequirement(TimestampMixin, Base):
    __tablename__ = "mission_requirements"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mission_id: Mapped[str] = mapped_column(
        ForeignKey("missions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    requirement_type: Mapped[str] = mapped_column(String(64), nullable=False)
    requirement_value: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Item(TimestampMixin, Base):
    __tablename__ = "items"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    code: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    symbol: Mapped[str | None] = mapped_column(String(32), nullable=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="archive")
    rarity: Mapped[str] = mapped_column(String(32), nullable=False, default="common")
    is_unique: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    content: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
    )


class KeyRules(TimestampMixin, Base):
    """CMS-правила ключа доступа: одна запись на один Item (item_id UNIQUE).

    Ключ — это обычный Item из items, а KeyRules задаёт игровые правила его
    использования (расход из инвентаря, размер стопки, запрет передачи /
    продажи / обмена). Механики читают правила из CMS, а не из хардкода.
    """

    __tablename__ = "key_rules"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="RESTRICT"),
        nullable=False,
    )
    is_consumable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    stack_limit: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1
    )
    # 8.20: per-key цена ключа (fallback/каталог). NULL = использовать
    # глобальную настройку shop.*.default_price_root.
    price: Mapped[int | None] = mapped_column(Integer, nullable=True)
    sort_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    transfer_forbidden: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    sale_forbidden: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )
    trade_forbidden: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True
    )

    __table_args__ = (
        UniqueConstraint(
            "item_id",
            name="uq_key_rules_item_id",
        ),
        CheckConstraint(
            "stack_limit >= 1",
            name="ck_key_rules_stack_limit_min",
        ),
    )


class MissionReward(TimestampMixin, Base):
    __tablename__ = "mission_rewards"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    mission_id: Mapped[str] = mapped_column(
        ForeignKey("missions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reward_type: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Sprint 11.8 NanoROOT: дробный ROOT (10^8 нано = 1 ROOT). Nullable —
    # для обратной совместимости (dual-write); после backfill заполнено.
    # Старое поле (Integer ROOT) остаётся для чтения до этапа 2.
    amount_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )
    item_id: Mapped[str | None] = mapped_column(
        ForeignKey("items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    reward_value: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class RewardPool(TimestampMixin, Base):
    """CMS-пул случайных наград: независимая сущность.

    На шаге 3.4 пул не привязан к Mission/MissionReward — связь появится
    отдельным шагом. Возможные награды и их веса хранятся в
    RewardPoolEntry. Все игровые правила читаются из CMS, не из хардкода.
    """

    __tablename__ = "reward_pools"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class RewardPoolEntry(TimestampMixin, Base):
    """Одна строка пула случайных наград.

    reward_type/amount/item_id/reward_value повторяют форму MissionReward;
    weight задаёт относительный шанс entry. Суммы весов
    валидируются позже, на шаге админ-роутера.
    """

    __tablename__ = "reward_pool_entries"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    pool_id: Mapped[str] = mapped_column(
        ForeignKey("reward_pools.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    reward_type: Mapped[str] = mapped_column(String(64), nullable=False)
    amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    item_id: Mapped[str | None] = mapped_column(
        ForeignKey("items.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    weight: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    reward_value: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        CheckConstraint(
            "weight > 0",
            name="ck_reward_pool_entries_weight_positive",
        ),
    )


class GeoZone(TimestampMixin, Base):
    """CMS-справочник геозон для миссий и AR-объектов.

    Внешние ссылки на зону идут по ``slug`` строкой без FK
    (validationConfig.geo.zoneId, LocationProof.zone_id).
    Координаты хранятся как Float/JSON: PostGIS не используется.
    Cross-field-валидация по типу зоны (radius требует radius_meters,
    polygon — polygon_coordinates) выполняется в Python-контракте, не в БД.

    GeoZone — шаблон: search_radius_meters задаёт область поиска, в которой
    сервер генерирует конкретное место зоны при взятии миссии.
    """

    __tablename__ = "geo_zones"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    zone_type: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="radius",
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
        index=True,
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Центр зоны для radius / poi / event.
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    radius_meters: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Радиус поиска: в этом радиусе сервер генерирует место зоны при взятии миссии.
    # Игрок видит этот радиус как область поиска. radius_meters — размер самой зоны.
    search_radius_meters: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # Правила размещения: {'avoid_buildings': true, 'avoid_water': true, 'avoid_roads': true, 'avoid_private': true}.
    # Используется сервером при генерации точки зоны в Спринте 8.2.
    location_constraints: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict,
    )

    # Контур полигона: [[lat, lon], ...], минимум 3 точки.
    polygon_coordinates: Mapped[list | None] = mapped_column(
        JSON, nullable=True, default=list
    )

    timezone: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="UTC",
    )
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_location_accuracy_meters: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    minimum_presence_seconds: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
    )

    __table_args__ = (
        CheckConstraint(
            "zone_type IN ('radius', 'polygon', 'poi', 'event')",
            name="ck_geo_zones_zone_type",
        ),
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_geo_zones_status",
        ),
        CheckConstraint(
            "latitude IS NULL OR (latitude >= -90 AND latitude <= 90)",
            name="ck_geo_zones_latitude_range",
        ),
        CheckConstraint(
            "longitude IS NULL OR (longitude >= -180 AND longitude <= 180)",
            name="ck_geo_zones_longitude_range",
        ),
        CheckConstraint(
            "radius_meters IS NULL OR radius_meters > 0",
            name="ck_geo_zones_radius_positive",
        ),
        CheckConstraint(
            "search_radius_meters IS NULL OR search_radius_meters > 0",
            name="ck_geo_zones_search_radius_positive",
        ),
        CheckConstraint(
            "max_location_accuracy_meters IS NULL OR max_location_accuracy_meters >= 0",
            name="ck_geo_zones_accuracy_nonnegative",
        ),
        CheckConstraint(
            "minimum_presence_seconds >= 0",
            name="ck_geo_zones_presence_nonnegative",
        ),
        CheckConstraint(
            "ends_at IS NULL OR starts_at IS NULL OR ends_at >= starts_at",
            name="ck_geo_zones_time_order",
        ),
    )


class ARObject(TimestampMixin, Base):
    """CMS-справочник AR-объектов, привязанных к геозонам.

    Контур roadmap 7.2: тип объекта, ассет, место появления, время
    доступности, сценарий обнаружения, мини-игра, инструкция,
    конфигурация валидации (и награды — отдельным шагом).
    GeoZone-связь — FK (CMS -> CMS) с ondelete=RESTRICT; runtime-ссылки
    на зоны остаются slug-строками без FK (LocationProof.zone_id,
    validationConfig.geo.zoneId).
    """

    __tablename__ = "ar_objects"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    slug: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="draft",
        index=True,
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    geo_zone_id: Mapped[str] = mapped_column(
        ForeignKey("geo_zones.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )

    object_type: Mapped[str] = mapped_column(String(64), nullable=False)
    asset_uri: Mapped[str] = mapped_column(String(512), nullable=False)
    asset_mime_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    scene_preset: Mapped[str | None] = mapped_column(String(128), nullable=True)

    # Размер AR-объекта в реальном мире (метры). 1.0 = 1 метр.
    # Модель нормализуется так, что 1 unit = 1 метр; scale_meters — множитель.
    scale_meters: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0,
    )
    # Ориентация: 'free' — вращается, 'upright' — стоит, 'flat' — лежит плашмя.
    orientation: Mapped[str] = mapped_column(
        String(32), nullable=False, default="free",
    )

    discovery_scenario: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict
    )
    minigame_config: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict
    )
    instruction_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Server-only: ответы, QR-secret, правила проверки. Не попадает в player API.
    validation_config: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict
    )

    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint(
            "status IN ('draft', 'published', 'archived')",
            name="ck_ar_objects_status",
        ),
        CheckConstraint(
            "ends_at IS NULL OR starts_at IS NULL OR ends_at >= starts_at",
            name="ck_ar_objects_time_order",
        ),
        CheckConstraint(
            "scale_meters > 0 AND scale_meters <= 10",
            name="ck_ar_objects_scale_range",
        ),
        CheckConstraint(
            "orientation IN ('free', 'upright', 'flat')",
            name="ck_ar_objects_orientation",
        ),
        Index(
            "ix_ar_objects_geo_zone_status",
            "geo_zone_id",
            "status",
        ),
    )


class GamePlayer(TimestampMixin, Base):
    __tablename__ = "game_players"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    auth_provider: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="demo",
    )
    external_id: Mapped[str | None] = mapped_column(String(255), nullable=True)

    # Telegram user.id is stored in external_id for auth_provider="telegram".
    # Username is a mutable convenience address for UI/search, never identity.
    telegram_username: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    telegram_username_normalized: Mapped[str | None] = mapped_column(
        String(32),
        nullable=True,
    )
    telegram_first_name: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    telegram_last_name: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )
    telegram_photo_url: Mapped[str | None] = mapped_column(
        String(2048),
        nullable=True,
    )

    # Ник игрока (10.0, часть 1): уникальный читаемый латинский адрес для
    # переводов (формат основа#123-456-789). nickname_lower — lowercase-копия
    # для case-insensitive uniqueness/search по латинице (partial unique index
    # uq_game_players_nickname_lower ниже). Nullable: сгенерируется при
    # регистрации (main.py, 34-B2) и backfill'ом для существующих записей.
    nickname: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        index=False,
    )
    nickname_lower: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
        index=False,
    )

    # Поля профиля игрока (10.0.2/34-C): country (ISO-2), gender (enum),
    # age. Nullable: существующие игроки без профиля; заполняются через
    # PATCH (34-C). Валидация значений — на бэке, в PATCH (не в модели).
    # Индексы/unique не нужны: фильтров по ним пока нет.
    country: Mapped[str | None] = mapped_column(
        String(2),
        nullable=True,
    )
    gender: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
    )
    age: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
    )
    # 10.0.5-b: источник значения country — 'manual' | 'auto' | NULL.
    # NULL = до фичи/неизвестно (редактируемо); 'auto' = определено по
    # координатам (10.0.5, блокирует ручной ввод в анкете); 'manual' =
    # ручная правка (анкета игрока или админ). Backfill не делаем —
    # старые записи остаются NULL.
    country_source: Mapped[str | None] = mapped_column(
        String(8),
        nullable=True,
    )

    # 13.7-b: последний визит игрока (онлайн/офлайн). Обновляется в
    # get_current_player_id (main.py) при каждом запросе игрока. Nullable:
    # игроки до фичи (backfill не делаем). Индекс — сортировка/фильтры
    # «онлайн». Без throttle (пока): если станет медленно — отдельным шагом.
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )

    # Referral-1: кто пригласил игрока (ref_<player_id> из start_param).
    # Nullable: игроки до фичи и игроки без реферальной ссылки остаются NULL
    # (backfill не делаем — как у country_source/last_seen_at). ondelete
    # RESTRICT: история приглашений не должна пропадать при удалении игрока;
    # запрет self-reference проверяется в сервисе (assign_referrer) и в
    # ck_referral_rewards_self на таблице referral_rewards.
    referred_by_player_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=True,
        index=True,
    )

    # Memo-код для идентификации пополнения ROOT (ввод). Игрок указывает его
    # в комментарии к переводу, поэтому платёж опознаётся с любого кошелька,
    # а не только с привязанного. Nullable: выдаётся при регистрации и
    # backfill'ом существующим игрокам (migration). Уникальность — partial
    # index ниже: код опознаёт ровно одного игрока.
    deposit_memo_code: Mapped[str | None] = mapped_column(
        String(16),
        nullable=True,
    )

    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
    )

    __table_args__ = (
        UniqueConstraint(
            "auth_provider",
            "external_id",
            name="uq_game_players_provider_external_id",
        ),
        # SQLite already treats NULL values as distinct in unique indexes.
        # PostgreSQL additionally uses this predicate for the same contract.
        Index(
            "uq_game_players_telegram_username_normalized",
            "telegram_username_normalized",
            unique=True,
            postgresql_where=text("telegram_username_normalized IS NOT NULL"),
        ),
        # Ник: unique по lowercase-копии (латиница — lower() идентичен на
        # SQLite и PostgreSQL). Partial-предикат на обоих диалектах: NULL-ы
        # (игроки без ника до генерации) не конфликтуют.
        Index(
            "uq_game_players_nickname_lower",
            "nickname_lower",
            unique=True,
            postgresql_where=text("nickname_lower IS NOT NULL"),
            sqlite_where=text("nickname_lower IS NOT NULL"),
        ),
        # Memo-код пополнения: unique среди выданных. Partial-предикат, чтобы
        # игроки без кода (NULL) не конфликтовали между собой.
        Index(
            "uq_game_players_deposit_memo_code",
            "deposit_memo_code",
            unique=True,
            postgresql_where=text("deposit_memo_code IS NOT NULL"),
            sqlite_where=text("deposit_memo_code IS NOT NULL"),
        ),
    )


class PlayerRestriction(TimestampMixin, Base):
    """Ограничения игрока (шаг 5.1).

    PlayerRestriction — источник истины о гранулярных ограничениях
    (chat/transfer/team/mission/payment/withdrawal, suspended, blocked).
    GamePlayer.status остаётся кэшем агрегата для быстрого auth-гейтинга
    (не-active = вход запрещён), синхронизация — через domain-executor
    в шагах 5.4+. Физическое удаление запрещено: lifecycle active →
    expired (lazy по expires_at) или revoked (админом).
    """

    __tablename__ = "player_restrictions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    restriction_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        index=True,
    )
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[str | None] = mapped_column(Text, nullable=True)
    admin_id: Mapped[str] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    starts_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )
    approval_request_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_approval_requests.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    revoked_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    revocation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "restriction_type IN ('chat_restricted', 'transfer_restricted', "
            "'team_restricted', 'mission_restricted', 'payment_restricted', "
            "'withdrawal_restricted', 'suspended', 'blocked')",
            name="ck_player_restrictions_type",
        ),
        CheckConstraint(
            "status IN ('active', 'expired', 'revoked')",
            name="ck_player_restrictions_status",
        ),
        CheckConstraint(
            "expires_at IS NULL OR starts_at IS NULL OR expires_at >= starts_at",
            name="ck_player_restrictions_time_order",
        ),
        Index(
            "ix_player_restrictions_player_type",
            "player_id",
            "restriction_type",
        ),
        Index(
            "uq_player_restrictions_active_per_type",
            "player_id",
            "restriction_type",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
    )


class CountryPolicy(TimestampMixin, Base):
    """Политика по стране (13.1): allowed/restricted/blocked.

    Применяется при входе (blocked) и в функционале (restricted —
    restricted_features). Одна политика на страну; отсутствие записи
    = allowed. Уникальность country_code — UniqueConstraint
    uq_country_policies_country_code (как в GasWallet/StarsPayment),
    чтобы имя ограничения совпадало с миграцией в PG и SQLite.
    ISO-2 валидация — на бэке (13.2), не в модели (по образцу
    country в GamePlayer).
    """

    __tablename__ = "country_policies"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    country_code: Mapped[str] = mapped_column(
        String(2), nullable=False, index=True
    )
    policy: Mapped[str] = mapped_column(
        String(16), nullable=False, default="allowed"
    )
    restricted_features: Mapped[list | None] = mapped_column(
        JSON, nullable=True, default=None
    )
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "country_code",
            name="uq_country_policies_country_code",
        ),
        CheckConstraint(
            "policy IN ('allowed','restricted','blocked')",
            name="ck_country_policies_policy",
        ),
    )


class PlayerEvent(TimestampMixin, Base):
    """Лог действия игрока (13.3): модерация/антифрод/аналитика.

    event_type: 'auth.login', 'mission.accepted',
    'mission.completed', 'transfer.completed', 'gas.purchased'.
    payload_json — безопасный контекст (redacted), correlation_id —
    связь с ошибками. Retention 30 дней — позже.
    """

    __tablename__ = "player_events"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )
    payload_json: Mapped[dict | None] = mapped_column(
        JSON, nullable=True, default=None
    )
    correlation_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )


class AppError(TimestampMixin, Base):
    """Сбор ошибок приложения (13.4): 5xx с correlation_id/severity/
    safe_context (без секретов). Retention 30 дней — позже."""

    __tablename__ = "app_errors"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    correlation_id: Mapped[str] = mapped_column(
        String(64), nullable=False, index=True
    )
    severity: Mapped[str] = mapped_column(
        String(16), nullable=False, index=True
    )
    error_type: Mapped[str] = mapped_column(
        String(128), nullable=False, index=True
    )
    message: Mapped[str] = mapped_column(String(512), nullable=False)
    safe_context: Mapped[dict | None] = mapped_column(
        JSON, nullable=True, default=None
    )
    endpoint: Mapped[str | None] = mapped_column(
        String(512), nullable=True, index=True
    )
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    player_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    stack: Mapped[str | None] = mapped_column(Text, nullable=True)
    __table_args__ = (
        CheckConstraint(
            "severity IN ('error','critical')",
            name="ck_app_errors_severity",
        ),
    )


class Team(TimestampMixin, Base):
    """Команда игроков (шаг 6.1).

    Постоянная сущность (в отличие от TeamSession — временной runtime-
    сборки под конкретную командную миссию из этапа 3). Игрок состоит
    максимум в одной активной команде — это ограничение уровня сервиса
    (6.4), не модели.

    Физическое удаление запрещено: lifecycle active → disbanded.
    leader_id — fast-pointer на текущего лидера; инвариант
    "leader ∈ members" держит сервис 6.4; после 6.2 role='leader'
    в TeamMember станет источником истины.

    Имя команды НЕ уникально: игроки не должны искать «свободное»
    имя. Адресация — по id (String(64)), FK — по id.
    Лимиты (max_members) могут быть NULL (без лимита); значения
    по умолчанию — из system settings, не хардкод (CMS-first).
    """

    __tablename__ = "teams"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    emblem_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    leader_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        index=True,
    )
    join_policy: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="by_request",
    )
    max_members: Mapped[int | None] = mapped_column(Integer, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('active', 'disbanded')",
            name="ck_teams_status",
        ),
        CheckConstraint(
            "join_policy IN ('open', 'by_request', 'invite_only')",
            name="ck_teams_join_policy",
        ),
        CheckConstraint(
            "max_members IS NULL OR max_members >= 1",
            name="ck_teams_max_members_min",
        ),
    )


class TeamMember(TimestampMixin, Base):
    """Членство игрока в команде (шаг 6.2).

    Инвариант "игрок в одной активной команде" — сервис-уровень (6.4).
    Партиал-unique ниже страхует на уровне БД: одна active-запись
    (team_id, player_id) + одна active-запись (player_id) через два
    индекса. role: leader | member. Покинувший команду игрок остаётся
    в таблице со status='left' — история.
    """

    __tablename__ = "team_members"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="member")
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="active",
        index=True,
    )
    joined_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    left_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint("role IN ('leader', 'member')", name="ck_team_members_role"),
        CheckConstraint("status IN ('active', 'left')", name="ck_team_members_status"),
        UniqueConstraint("team_id", "player_id", name="uq_team_members_team_player"),
        Index(
            "uq_team_members_active_player",
            "player_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
    )


class TeamInvitation(TimestampMixin, Base):
    """Приглашение игрока в команду (шаг 6.2).

    Создаётся лидером/офицером. status: pending | accepted | rejected
    | expired | cancelled. Партиал-unique: одна pending на пару
    (team_id, invited_player_id).
    """

    __tablename__ = "team_invitations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    invited_player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    invited_by_player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        index=True,
    )
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        index=True,
    )
    responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'expired', 'cancelled')",
            name="ck_team_invitations_status",
        ),
        Index(
            "uq_team_invitations_pending",
            "team_id",
            "invited_player_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )


class TeamJoinRequest(TimestampMixin, Base):
    """Заявка игрока на вступление в команду (шаг 6.2).

    Создаётся игроком. status: pending | accepted | rejected
    | cancelled. Одна pending на пару (team_id, player_id).
    """

    __tablename__ = "team_join_requests"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(
        ForeignKey("teams.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending",
        index=True,
    )
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    responded_by_player_id: Mapped[str | None] = mapped_column(
        ForeignKey("game_players.id", ondelete="SET NULL"),
        nullable=True,
    )
    responded_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'cancelled')",
            name="ck_team_join_requests_status",
        ),
        Index(
            "uq_team_join_requests_pending",
            "team_id",
            "player_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
            sqlite_where=text("status = 'pending'"),
        ),
    )


class TeamMembershipHistory(TimestampMixin, Base):
    """Immutable-лог изменений состава команды (шаг 6.2).

    Одна запись = одно событие: joined | left | kicked | promoted
    | demoted | leadership_transferred. Записи не удаляются и не
    изменяются (immutability обеспечена логикой + индексами; триггеры
    — отдельная задача при необходимости).
    """

    __tablename__ = "team_membership_history"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    team_id: Mapped[str] = mapped_column(
        ForeignKey("teams.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    event_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    actor_player_id: Mapped[str | None] = mapped_column(
        ForeignKey("game_players.id", ondelete="SET NULL"),
        nullable=True,
    )
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        CheckConstraint(
            "event_type IN ('joined', 'left', 'kicked', 'promoted', "
            "'demoted', 'leadership_transferred', 'disbanded')",
            name="ck_team_membership_history_event_type",
        ),
    )


class TelegramBotChat(TimestampMixin, Base):
    """Чат Telegram-бота, привязанный к игроку.

    Нужен для уведомлений: бот должен знать, куда писать и хочет ли игрок
    получать сообщения. Отдельная таблица, а не поле в GamePlayer, потому
    что /start может прийти до первого входа в игру — тогда игрока ещё нет
    и player_id остаётся NULL, а привязка появится при следующем /start.

    chat_id — идентификатор чата Telegram (int64), первичный ключ: один чат
    хранится один раз. player_id — nullable: чат без игрока (ещё не играл
    или писал боту другой человек).
    """

    __tablename__ = "telegram_bot_chats"

    chat_id: Mapped[int] = mapped_column(
        BigInteger,
        primary_key=True,
        autoincrement=False,
    )
    player_id: Mapped[str | None] = mapped_column(
        ForeignKey("game_players.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Согласие на уведомления. По умолчанию включено: игрок сам начал
    # диалог с ботом, а /stop или кнопка в /settings выключают.
    notifications_enabled: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
    )
    # Язык интерфейса из Telegram (ru/en/zh); None — не определён, берём ru.
    language: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # Последнее обращение к боту: по нему видно, живой ли чат (Telegram
    # отвечает 403, если пользователь заблокировал бота).
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    # Состояние диалога с поддержкой:
    #   None               — обычный режим, текст не перехватывается;
    #   awaiting_category  — бот показал кнопки категорий;
    #   awaiting_message   — ждём текст обращения.
    # Без явного состояния пришлось бы угадывать по последнему сообщению,
    # и любой случайный текст попадал бы в тикет.
    support_state: Mapped[str | None] = mapped_column(
        String(32), nullable=True
    )
    # Открытый тикет, к которому дописываются сообщения игрока.
    support_ticket_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )


# Статусы обращения в поддержку. Терминальный только closed: закрытый тикет
# остаётся в истории, а новое обращение игрока создаёт новый тикет.
SUPPORT_TICKET_OPEN = "open"
SUPPORT_TICKET_IN_PROGRESS = "in_progress"
SUPPORT_TICKET_CLOSED = "closed"
SUPPORT_TICKET_STATUSES = frozenset(
    {SUPPORT_TICKET_OPEN, SUPPORT_TICKET_IN_PROGRESS, SUPPORT_TICKET_CLOSED}
)

# Кто автор сообщения в тикете.
SUPPORT_AUTHOR_PLAYER = "player"
SUPPORT_AUTHOR_ADMIN = "admin"


class SupportTicket(TimestampMixin, Base):
    """Обращение игрока в поддержку.

    Переписка живёт в отдельной таблице SupportMessage и не перезаписывается
    (AGENTS.md: history и audit не перезаписываются).

    Тема выбирается кнопками в боте («Оплата», «Вывод», «Миссии», «Другое»),
    а не вводится текстом: админу проще сортировать, игроку не нужно
    придумывать заголовок.
    """

    __tablename__ = "support_tickets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    # Категория из фиксированного списка (валидируется в сервисе).
    category: Mapped[str] = mapped_column(
        String(32), nullable=False, default="other"
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=SUPPORT_TICKET_OPEN,
        index=True,
    )
    # Время последнего сообщения: по нему сортируется список и видно, ждёт
    # ли игрок ответа.
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now(), index=True
    )
    # Счётчики непрочитанного. Отдельные для двух сторон: админ прочитал
    # тикет, а игрок ещё не видел ответа — и наоборот.
    unread_for_admin: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    unread_for_player: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    # Кто из админов взял в работу / закрыл. Nullable: тикет может ждать.
    assigned_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
    )
    closed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class SupportMessage(TimestampMixin, Base):
    """Сообщение в обращении. Append-only: не редактируется и не удаляется."""

    __tablename__ = "support_messages"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    ticket_id: Mapped[str] = mapped_column(
        ForeignKey("support_tickets.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    # Порядковый номер внутри тикета. created_at для сортировки не годится:
    # server_default=now() даёт одинаковое значение для нескольких сообщений
    # в одну секунду, и переписка перемешивалась.
    seq: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    author_type: Mapped[str] = mapped_column(String(16), nullable=False)
    # player_id либо admin_id в зависимости от author_type.
    author_id: Mapped[str] = mapped_column(String(64), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    # Доставлено ли сообщение в Telegram (для ответов админа).
    delivered_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class PlayerMission(TimestampMixin, Base):
    __tablename__ = "player_missions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    mission_id: Mapped[str] = mapped_column(
        ForeignKey("missions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="locked",
    )
    attempt_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    successful_completions: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )
    # Sprint 8.14 (fix): монотонный счётчик заходов. Инкрементится при каждом
    # НОВОМ accept (переходе из не-in_progress). Используется как per-run
    # reference_id для списания entry ("<pm.id>_entry_<entry_count>"), чтобы
    # после провала/кулдауна повторный заход списывался заново. Не сбрасывается.
    entry_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default=text("0"),
    )

    progress: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Абсолютный момент времени, до которого игрок должен выполнить миссию.
    # None = без ограничения. Заполняется при первом accept:
    # started_at + Mission.execution_time_limit_seconds.
    deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Sprint 8.x-attempt-deadline: абсолютный момент окончания ТЕКУЩЕЙ попытки.
    # Ставится при accept и при выдаче новой сессии после провала.
    # NULL — попытка без таймера (legacy или лимит не задан в MinigameProfile).
    # Не сбрасывается по «ЗАНОВО»/выходу с экрана/повторному accept —
    # проверяется в _submit_mission_once с grace 3 сек.
    attempt_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )

    # Время, до которого можно отказаться от миссии с возвратом платы
    # (3 минуты после взятия). None = окно отказа не задано.
    # Заполняется при первом accept: started_at + 180 секунд.
    cancel_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Момент, раньше которого миссию нельзя взять повторно (после провала/завершения).
    # None = либо миссия одноразовая (не возвращается), либо ещё не была завершена.
    available_again_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "mission_id",
            name="uq_player_missions_player_mission",
        ),
    )


class PlayerItem(TimestampMixin, Base):
    __tablename__ = "player_items"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    quantity: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    obtained_from_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    obtained_from_id: Mapped[str | None] = mapped_column(String(64), nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "item_id",
            name="uq_player_items_player_item",
        ),
        CheckConstraint(
            "quantity >= 0",
            name="ck_player_items_quantity_nonnegative",
        ),
    )


class PlayerItemAward(TimestampMixin, Base):
    """Immutable-событие выдачи предмета за миссию (B2).

    Идемпотентность item-наград: одна строка награды MissionReward выдаётся
    игроку за конкретный прогон (reference_id) не более одного раза.
    У WalletTransaction (currency) такая защита уже есть; у PlayerItem её не
    было, поэтому параллельный submit мог дважды увеличить quantity.
    PlayerItem.quantity остаётся кэшем, источник истины по выдачам — эта
    append-only таблица.

    reward_id входит в уникальный ключ (а не только item_id): у миссии может
    быть несколько строк наград на один item, и каждая строка должна быть
    идемпотентна отдельно. FK на mission_rewards намеренно нет: строки
    наград редактируются CMS, история выдач не должна блокировать CMS.

    Физическое удаление запрещено: append-only история выдач.
    """

    __tablename__ = "player_item_awards"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    mission_id: Mapped[str] = mapped_column(
        ForeignKey("missions.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reward_id: Mapped[str] = mapped_column(String(64), nullable=False)
    item_id: Mapped[str] = mapped_column(
        ForeignKey("items.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    reference_id: Mapped[str] = mapped_column(String(64), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "mission_id",
            "reward_id",
            "reference_id",
            name="uq_player_item_awards_grant",
        ),
        CheckConstraint(
            "quantity > 0",
            name="ck_player_item_awards_quantity_positive",
        ),
        Index(
            "ix_player_item_awards_player_mission_item",
            "player_id",
            "mission_id",
            "item_id",
        ),
    )


class Wallet(TimestampMixin, Base):
    __tablename__ = "wallets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    currency: Mapped[str] = mapped_column(String(32), nullable=False, default="ROOT")
    available_balance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    locked_balance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Sprint 11.8 NanoROOT: дробный ROOT (10^8 нано = 1 ROOT). Nullable —
    # для обратной совместимости (dual-write); после backfill заполнено.
    # Старое поле (Integer ROOT) остаётся для чтения до этапа 2.
    available_balance_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )
    locked_balance_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )

    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "currency",
            name="uq_wallets_player_currency",
        ),
    )


class WalletTransaction(TimestampMixin, Base):
    __tablename__ = "wallet_transactions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    wallet_id: Mapped[str] = mapped_column(
        ForeignKey("wallets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    balance_after: Mapped[int] = mapped_column(Integer, nullable=False)
    # Sprint 11.8 NanoROOT: дробный ROOT (10^8 нано = 1 ROOT). Nullable —
    # для обратной совместимости (dual-write); после backfill заполнено.
    # Старые поля (Integer ROOT) остаются для чтения до этапа 2.
    amount_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )
    balance_after_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )
    transaction_type: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reference_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        # Это именно unique index, чтобы соответствовать Alembic revision
        # 68c404c6ace4 и одинаково работать в SQLite/PostgreSQL.
        Index(
            "uq_wallet_transactions_wallet_reference",
            "wallet_id",
            "reference_type",
            "reference_id",
            unique=True,
        ),
    )

class PlayerTransfer(TimestampMixin, Base):
    """Перевод ROOT между игроками (10.1+). Одна запись = один перевод.

    Идемпотентность — (from_player_id, reference_id) (клиентский request_id).
    Логики перевода (проводки, комиссия Stars) здесь нет — только модель.
    Физическое удаление записи запрещено; статус: completed / rejected.
    """

    __tablename__ = "player_transfers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    from_player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    to_player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    amount: Mapped[int] = mapped_column(Integer, nullable=False)
    # Sprint 11.8 NanoROOT: дробный ROOT (10^8 нано = 1 ROOT). Nullable —
    # для обратной совместимости (dual-write); после backfill заполнено.
    # Старое поле (Integer ROOT) остаётся для чтения до этапа 2.
    amount_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="completed",
    )
    reference_id: Mapped[str] = mapped_column(String(64), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "from_player_id",
            "reference_id",
            name="uq_player_transfers_from_reference",
        ),
        CheckConstraint(
            # Sprint 8.x-fractional-transfer (A2-5a): floor(amount_nano / 10^8)
            # для дробей < 1 ROOT равен 0 — legacy-поле допускает ноль.
            "amount >= 0",
            name="ck_player_transfers_amount_non_negative",
        ),
        CheckConstraint(
            "status IN ('completed','rejected')",
            name="ck_player_transfers_status",
        ),
    )


class ReferralReward(TimestampMixin, Base):
    """Реферальная награда (Sprint Referral R-1). Одна запись = одна пара
    «пригласивший → приглашённый».

    Жизненный цикл: pending → credited | cancelled. Логики начисления здесь
    нет — только модель (сервис и точка вызова — R-3…R-6). Физическое
    удаление записей запрещено (immutable-история).

    Идемпотентность на уровне БД: uq_referral_rewards_referred — один
    приглашённый игрок может быть награждён только один раз (повторный
    ref_-параметр у уже привязанного игрока не создаёт вторую запись).

    amount_root фиксируется в момент создания записи (значение CMS
    referral.reward_root на тот момент) — историю задним числом не меняем.
    ondelete RESTRICT у обоих FK на game_players.id: история приглашений не
    должна пропадать при удалении игрока.
    """

    __tablename__ = "referral_rewards"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    referrer_player_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    referred_player_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    amount_root: Mapped[int] = mapped_column(Integer, nullable=False)
    # Sprint 11.8 NanoROOT: дробный ROOT (10^8 нано = 1 ROOT). Nullable —
    # для обратной совместимости (dual-write); после backfill заполнено.
    # Старое поле (Integer ROOT) остаётся для чтения до этапа 2.
    amount_root_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )

    __table_args__ = (
        UniqueConstraint(
            "referred_player_id",
            name="uq_referral_rewards_referred",
        ),
        CheckConstraint(
            "amount_root > 0",
            name="ck_referral_rewards_amount_positive",
        ),
        CheckConstraint(
            "status IN ('pending','credited','cancelled')",
            name="ck_referral_rewards_status",
        ),
        CheckConstraint(
            "referrer_player_id <> referred_player_id",
            name="ck_referral_rewards_self",
        ),
    )


class GasWallet(TimestampMixin, Base):
    """Баланс газа игрока (10.4): премиальная валюта, покупается
    за Stars, списывается за перевод ROOT. Дробный: Numeric(18,4)."""

    __tablename__ = "gas_wallets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    balance: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False, default=Decimal("0")
    )

    __table_args__ = (
        UniqueConstraint("player_id", name="uq_gas_wallets_player_id"),
        CheckConstraint(
            "balance >= 0",
            name="ck_gas_wallets_balance_nonnegative",
        ),
    )


class GasTransaction(TimestampMixin, Base):
    """Проводка газа (10.4): immutable, идемпотентность по
    (gas_wallet_id, reference_type, reference_id)."""

    __tablename__ = "gas_transactions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    gas_wallet_id: Mapped[str] = mapped_column(
        ForeignKey("gas_wallets.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    transaction_type: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str] = mapped_column(String(255), nullable=False)
    reference_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reference_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)

    __table_args__ = (
        UniqueConstraint(
            "gas_wallet_id",
            "reference_type",
            "reference_id",
            name="uq_gas_transactions_wallet_reference",
        ),
        CheckConstraint(
            "amount > 0",
            name="ck_gas_transactions_amount_positive",
        ),
        CheckConstraint(
            "balance_after >= 0",
            name="ck_gas_transactions_balance_after_nonnegative",
        ),
    )


class StarsPayment(TimestampMixin, Base):
    """Покупка газа за Telegram Stars (10.4-g-1). Одна запись = один
    инвойс. telegram_payment_charge_id заполняется после
    successful_payment (нужен для refund)."""

    __tablename__ = "stars_payments"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    gas_amount: Mapped[Decimal] = mapped_column(Numeric(18, 4), nullable=False)
    amount_stars: Mapped[int] = mapped_column(Integer, nullable=False)
    telegram_payment_charge_id: Mapped[str | None] = mapped_column(
        String(255), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending"
    )
    reference_id: Mapped[str] = mapped_column(String(64), nullable=False)
    payload: Mapped[str] = mapped_column(String(255), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "reference_id",
            name="uq_stars_payments_reference_id",
        ),
        CheckConstraint(
            "amount_stars > 0",
            name="ck_stars_payments_amount_stars_positive",
        ),
        CheckConstraint(
            "gas_amount > 0",
            name="ck_stars_payments_gas_amount_positive",
        ),
        CheckConstraint(
            "status IN ('pending','completed','refunded')",
            name="ck_stars_payments_status",
        ),
    )


class AdminUser(TimestampMixin, Base):
    __tablename__ = "admin_users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)

    # role is retained temporarily for compatibility with existing endpoints.
    # New administrative authorization uses is_super_admin + AdminUserPermission.
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    is_super_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    is_deleted: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, index=True
    )
    created_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    deactivated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    deactivation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    deleted_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Чат Telegram для служебных уведомлений (новое обращение в поддержку).
    # Nullable: админ может не подключать уведомления.
    telegram_chat_id: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, index=True
    )
    # Одноразовый код привязки. Живёт в deep-link
    # t.me/<bot>?start=admin_<код>; гасится после использования и по
    # истечении срока. Хранится у админа, а не в отдельной таблице: код
    # ровно один на админа, повторная генерация перезаписывает старый.
    telegram_link_code: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    telegram_link_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

class AdminPermission(TimestampMixin, Base):
    __tablename__ = "admin_permissions"

    code: Mapped[str] = mapped_column(String(128), primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(64), nullable=False, default="general")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)


class SystemSetting(TimestampMixin, Base):
    __tablename__ = "system_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[object] = mapped_column(JSON, nullable=False)
    value_type: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_sensitive: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active", index=True
    )
    created_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    updated_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"), nullable=True, index=True
    )


class AdminUserPermission(TimestampMixin, Base):
    __tablename__ = "admin_user_permissions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    admin_user_id: Mapped[str] = mapped_column(
        ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    permission_code: Mapped[str] = mapped_column(
        ForeignKey("admin_permissions.code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    execution_mode: Mapped[str] = mapped_column(
        String(64), nullable=False, default="direct"
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    granted_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "admin_user_id",
            "permission_code",
            name="uq_admin_user_permissions_user_permission",
        ),
    )


class AdminApprovalRequest(TimestampMixin, Base):
    __tablename__ = "admin_approval_requests"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )
    requested_by_admin_id: Mapped[str] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    required_permission_code: Mapped[str] = mapped_column(
        ForeignKey("admin_permissions.code", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    action_type: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    target_entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    target_entity_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    payload_snapshot: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    request_ip_address: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    approved_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    approval_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    rejected_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    rejected_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    rejection_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    cancelled_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    executed_by_admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    executed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    execution_result: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    execution_error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        UniqueConstraint(
            "requested_by_admin_id",
            "request_id",
            name="uq_admin_approval_requests_requester_request_id",
        ),
    )


class AdminSession(Base):
    __tablename__ = "admin_sessions"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    admin_user_id: Mapped[str] = mapped_column(
        ForeignKey("admin_users.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        onupdate=func.now(),
        nullable=False,
    )


class AdminAuditLog(Base):
    __tablename__ = "admin_audit_log"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    admin_user_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(128), nullable=False)
    entity_type: Mapped[str] = mapped_column(String(64), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    permission_code: Mapped[str | None] = mapped_column(String(128), nullable=True)
    approval_request_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    request_id: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    correlation_id: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        index=True,
    )
    admin_username_snapshot: Mapped[str | None] = mapped_column(
        String(64),
        nullable=True,
    )
    user_agent: Mapped[str | None] = mapped_column(String(512), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    before_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    after_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    error_context_json: Mapped[dict] = mapped_column(
        JSON,
        nullable=False,
        default=dict,
    )
    metadata_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )


class TonWallet(TimestampMixin, Base):
    """TON-адрес игрока для вывода ROOT в TON (11.1).

    Один игрок — один TON-адрес (unique player_id). address — сырой
    TON-адрес строкой (String(128)); каноническая форма и валидация —
    в сервисе вывода (11.5). status: 'active' | 'removed' — физическое
    удаление записей запрещено (lifecycle через статусы).
    """

    __tablename__ = "ton_wallets"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
    )
    address: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="active"
    )

    __table_args__ = (
        UniqueConstraint("player_id", name="uq_ton_wallets_player_id"),
        UniqueConstraint("address", name="uq_ton_wallets_address"),
        CheckConstraint(
            "status IN ('active','removed')",
            name="ck_ton_wallets_status",
        ),
    )


class WithdrawalRequest(TimestampMixin, Base):
    """Заявка на вывод ROOT → TON (11.1). Одна запись = одна заявка.

    Жизненный цикл: pending → approved/rejected → processing →
    confirmed/failed. Логики вывода здесь нет — только модель (сервис
    вывода + ledger — 11.5). Физическое удаление записи запрещено.

    amount_root: сейчас целый ROOT (1:1), позже — NanoROOT (10^8).
    Поэтому тип BigInteger (а не Integer) — чтобы позже хранить
    NanoROOT без миграции схемы (пометка 11.8).
    """

    __tablename__ = "withdrawal_requests"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    amount_root: Mapped[int] = mapped_column(BigInteger, nullable=False)
    to_address: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )
    ton_tx_hash: Mapped[str | None] = mapped_column(
        String(128), nullable=True, index=True
    )
    batch_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="RESTRICT"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # A10: клиентский idempotency key заявки. Nullable — исторические
    # заявки (backfill не требуется); partial unique индекс ниже не даёт
    # создать вторую заявку с тем же (player_id, request_id).
    request_id: Mapped[str | None] = mapped_column(
        String(64), nullable=True, index=True
    )
    # Sprint 11.8 NanoROOT: дробный ROOT (10^8 нано = 1 ROOT). Nullable —
    # для обратной совместимости (dual-write); после backfill заполнено.
    # amount_root уже BigInteger; amount_root_nano — единый nano-канал
    # (старое поле остаётся для чтения до этапа 2).
    amount_root_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )

    __table_args__ = (
        CheckConstraint(
            "amount_root > 0",
            name="ck_withdrawal_requests_amount_root_positive",
        ),
        CheckConstraint(
            "status IN "
            "('pending','approved','rejected','processing','confirmed','failed')",
            name="ck_withdrawal_requests_status",
        ),
        Index(
            "uq_withdrawal_requests_player_request",
            "player_id",
            "request_id",
            unique=True,
            postgresql_where=text("request_id IS NOT NULL"),
            sqlite_where=text("request_id IS NOT NULL"),
        ),
    )


class PayoutAttempt(TimestampMixin, Base):
    """Одна попытка TON-выплаты по заявке (A6+A7, durable outbox).

    Создаётся ДО отправки Jetton (status='sending'), затем переходит в
    'sent' (с tx_hash) либо 'failed' (с error). query_id — blockchain-level
    idempotency key перевода (uint64, хранится строкой). Повторный batch не
    отправляет выплату, если для заявки уже есть 'sending'/'sent' попытка:
    это гарантируют partial unique индексы.

    Физическое удаление запрещено: append-only история выплат.
    """

    __tablename__ = "payout_attempts"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    withdrawal_id: Mapped[str] = mapped_column(
        ForeignKey("withdrawal_requests.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="sending", index=True
    )
    # uint64 query_id как строка (String(64)): не теряет точность в SQLite.
    query_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tx_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('sending', 'sent', 'failed')",
            name="ck_payout_attempts_status",
        ),
        UniqueConstraint("query_id", name="uq_payout_attempts_query_id"),
        # Не более одной 'sending'/'sent' попытки на заявку: гонка двух
        # batch-запусков и повторная отправка уже отправленной выплаты.
        Index(
            "uq_payout_attempts_no_second_send",
            "withdrawal_id",
            unique=True,
            postgresql_where=text("status IN ('sending', 'sent')"),
            sqlite_where=text("status IN ('sending', 'sent')"),
        ),
    )



class PayoutBatch(TimestampMixin, Base):
    """Батч выплат для оплаты внешним кошельком (Tonkeeper Multisend).

    Заменяет автоматическую отправку: сервер готовит список, владелец игры
    платит со своего устройства, сервер сверяет факт оплаты с блокчейном.

    Жизненный цикл:
      ready -> submitted -> confirmed
        \\-> rolled_back (отказ, холды заявок возвращаются)

    Инвариант «один открытый батч» держит ЧАСТИЧНЫЙ UNIQUE ИНДЕКС в БД, а не
    логика приложения: планировщик APScheduler живёт в каждом из 3 воркеров
    gunicorn, поэтому «создать батч» вызывается трижды одновременно. Второй и
    третий запуск упрутся в ограничение и не создадут дублей.

    Физическое удаление запрещено: append-only история выплат.
    """

    __tablename__ = "payout_batches"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Кто сформировал/оплатил. NULL — создан автоматическим джобом.
    admin_id: Mapped[str | None] = mapped_column(
        ForeignKey("admin_users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="ready", index=True
    )
    # Сумма батча в наноROOT на момент формирования (снимок, не пересчёт).
    total_nano: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default=text("0")
    )
    # Готовый текст для Multisend: история + возможность повторить оплату.
    payload_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Хеш транзакции из блокчейна (после успешной сверки).
    tx_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    # Подписанный владельцем BOC (base64). Нужен автоподтверждению: пока
    # перевод виден не сразу (bounce/задержка сети), заявки остаются в
    # processing, и фоновый джоб повторяет сверку по сохранённому BOC,
    # не требуя от админа нажимать «Сверить» повторно.
    signed_boc: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Момент открытия: для контроля «висит N дней без оплаты».
    opened_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=False,
    )
    # Комментарий отката (причина, по которой батч снят).
    rollback_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    terminal_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        CheckConstraint(
            "status IN ('ready', 'submitted', 'confirmed', 'rolled_back')",
            name="ck_payout_batches_status",
        ),
        # Один открытый батч на всю систему. Тот самый барьер против
        # трёх воркеров: второй INSERT падает с IntegrityError.
        Index(
            "uq_payout_batches_one_open",
            text("(1)"),
            unique=True,
            postgresql_where=text("status IN ('ready', 'submitted')"),
            sqlite_where=text("status IN ('ready', 'submitted')"),
        ),
    )


class TonPollCursor(TimestampMixin, Base):
    """Курсор поллинга входящих ROOT-jetton (Sprint 1.x).

    Singleton: ровно одна строка (фиксированный id "ton_poll_cursor").
    last_lt / last_hash — последняя обработанная транзакция в TonCenter
    getTransactions; поллер читает их, чтобы не пропускать и не дублировать
    переводы. Физическое удаление записи запрещено.
    """

    __tablename__ = "ton_poll_cursor"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    last_lt: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    last_hash: Mapped[str] = mapped_column(
        String(64), nullable=False, default=""
    )


class JettonDeposit(TimestampMixin, Base):
    """Входящий ROOT-jetton перевод на сейф (Sprint 1.x).

    tx_hash — unique (идемпотентность: повторный перевод не вставится).
    player_id null + status 'pending' — перевод не сопоставлен с игроком
    (ручной разбор); 'confirmed' — зачислено; 'rejected' — отклонено
    (например, не тот jetton-мастер). Физическое удаление запрещено.
    """

    __tablename__ = "jetton_deposits"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    tx_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    lt: Mapped[int] = mapped_column(BigInteger, nullable=False)
    query_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    from_address: Mapped[str] = mapped_column(String(128), nullable=False)
    to_address: Mapped[str] = mapped_column(String(128), nullable=False)
    jetton_master: Mapped[str] = mapped_column(String(128), nullable=False)
    amount_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)
    player_id: Mapped[str | None] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"), nullable=True
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="pending", index=True
    )
    raw_payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("tx_hash", name="uq_jetton_deposits_tx_hash"),
        CheckConstraint(
            "status IN ('pending','confirmed','rejected')",
            name="ck_jetton_deposits_status",
        ),
        Index("ix_jetton_deposits_player_id", "player_id"),
    )

class RiskAccessGrant(TimestampMixin, Base):
    """Постоянный доступ игрока к разделу «Риск» (см. docs/risk-section-contract.md).

    Одна запись на игрока, навсегда: разовая оплата газом. Уникальный индекс
    по player_id — жёсткая гарантия «оплатил один раз», а не только логика
    приложения. Запись не удаляется и не перезаписывается: газ уже списан
    immutable-проводкой GasTransaction с reference_type='risk_unlock'.
    """

    __tablename__ = "risk_access_grants"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    gas_cost_paid: Mapped[Decimal] = mapped_column(
        Numeric(18, 4), nullable=False
    )
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("player_id", name="uq_risk_access_grants_player_id"),
        CheckConstraint(
            "gas_cost_paid >= 0",
            name="ck_risk_access_grants_cost_nonnegative",
        ),
    )


class RiskWagerRound(TimestampMixin, Base):
    """Раунд ставки ROOT в разделе «Риск» (docs/risk-wager-contract.md).

    Ставка списывается один раз при создании раунда immutable-проводкой
    WalletTransaction (reference_type=risk_wager_stake, reference_id=id
    раунда). Выигрыш зачисляется при cash out отдельной проводкой
    (risk_wager_payout). Проигрыш (bust) дополнительной проводки НЕ создаёт:
    потеря уже зафиксирована списанием ставки.

    Исход раунда считается ТОЛЬКО на сервере: client присылает лишь выбор
    (bet / target / mode). server_seed хранится всё время раунда и
    раскрывается игроку после settled/busted — по нему любой может
    пересчитать каждый бросок (см. verify_round_draws в risk_wager_service).

    multiplier_scaled — множитель в масштабе 1e6 (1_000_000 = ×1.00).
    Денежная арифметика — целая, в наноROOT; float запрещён.
    """

    __tablename__ = "risk_wager_rounds"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    game_type: Mapped[str] = mapped_column(String(32), nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", index=True
    )
    stake_root_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)
    multiplier_scaled: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=1_000_000
    )
    # Заполняется только при settle/expiry. На bust остаётся NULL: выплаты нет.
    payout_root_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True, default=None
    )
    server_seed: Mapped[str] = mapped_column(String(64), nullable=False)
    nonce: Mapped[int] = mapped_column(Integer, nullable=False)
    step_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Публичное состояние игры (текущая карта / цель / режим / история шагов).
    state_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # Снимок правил на момент старта: правка CMS не переписывает живой раунд.
    config_snapshot_json: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict
    )
    # Клиентский request_id: повторный POST старта возвращает тот же раунд.
    request_id: Mapped[str] = mapped_column(String(64), nullable=False)
    settled_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, default=None
    )

    __table_args__ = (
        UniqueConstraint(
            "player_id",
            "request_id",
            name="uq_risk_wager_rounds_player_request",
        ),
        CheckConstraint(
            "state IN ('active','settled','busted')",
            name="ck_risk_wager_rounds_state",
        ),
        CheckConstraint(
            "stake_root_nano > 0",
            name="ck_risk_wager_rounds_stake_positive",
        ),
        CheckConstraint(
            # Нижняя граница — ноль: у плинко накопленный множитель может
            # уйти ниже 1.00 (центральный слот платит меньше ставки), но
            # отрицательная выплата невозможна.
            "multiplier_scaled >= 0",
            name="ck_risk_wager_rounds_multiplier_nonnegative",
        ),
        CheckConstraint(
            "(state = 'active') = (settled_at IS NULL)",
            name="ck_risk_wager_rounds_active_settled_consistency",
        ),
        # Не более одного активного раунда на игрока — гарантия БД, не логики.
        Index(
            "uq_risk_wager_rounds_active_per_player",
            "player_id",
            unique=True,
            postgresql_where=text("state = 'active'"),
            sqlite_where=text("state = 'active'"),
        ),
    )


class RiskWagerStep(TimestampMixin, Base):
    """Шаг раунда ставки: immutable, никогда не обновляется и не удаляется.

    Уникальность (round_id, step_index) делает повтор шага идемпотентным:
    повторный запрос с тем же индексом возвращает сохранённый результат и
    НЕ делает новый бросок.
    """

    __tablename__ = "risk_wager_steps"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    round_id: Mapped[str] = mapped_column(
        ForeignKey("risk_wager_rounds.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    step_index: Mapped[int] = mapped_column(Integer, nullable=False)
    # input_json — ТОЛЬКО выбор игрока (белый список параметров игры).
    input_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    # outcome_json — исход, выведенный сервером из server_seed.
    outcome_json: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    multiplier_before_scaled: Mapped[int] = mapped_column(
        BigInteger, nullable=False
    )
    multiplier_after_scaled: Mapped[int] = mapped_column(
        BigInteger, nullable=False
    )
    capped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)

    __table_args__ = (
        UniqueConstraint(
            "round_id",
            "step_index",
            name="uq_risk_wager_steps_round_index",
        ),
        CheckConstraint(
            "step_index >= 0",
            name="ck_risk_wager_steps_index_nonnegative",
        ),
    )


# --- P2P-торговля ROOT (этап 1: заявка по прямой ссылке) --------------------
#
# Зачем отдельные таблицы, а не поля в Wallet:
#   * заявка живёт своей жизнью (open → reserved → completed), у неё есть
#     срок, покупатель и цена — это не свойство баланса;
#   * у одной заявки может быть несколько неудачных попыток покупки, и
#     историю попыток надо сохранять: она же основа репутации;
#   * хеш платежа должен быть уникален глобально — иначе один перевод можно
#     предъявить дважды в разных заявках.
#
# Деньги не проходят через сервер: покупатель платит в TON напрямую продавцу,
# сервер держит только ROOT в эскроу и проверяет платёж в блокчейне.

TRADE_OFFER_OPEN = "open"
TRADE_OFFER_RESERVED = "reserved"
TRADE_OFFER_COMPLETED = "completed"
TRADE_OFFER_CANCELLED = "cancelled"
TRADE_OFFER_EXPIRED = "expired"

TRADE_DEAL_PENDING = "pending"
TRADE_DEAL_VERIFIED = "verified"
TRADE_DEAL_REJECTED = "rejected"
TRADE_DEAL_EXPIRED = "expired"

# Типы проводок эскроу. Отдельные reference_type, чтобы в истории игрока
# было видно: это не вывод и не покупка в магазине, а торговля.
TRADE_ESCROW_REFERENCE_TYPE = "trade_escrow_hold"
TRADE_RELEASE_REFERENCE_TYPE = "trade_escrow_release"
TRADE_REFUND_REFERENCE_TYPE = "trade_escrow_refund"
TRADE_PURCHASE_REFERENCE_TYPE = "trade_purchase"


class TradeOffer(TimestampMixin, Base):
    """Заявка продавца: amount ROOT за price TON.

    ROOT замораживается в момент создания (locked_balance += amount), поэтому
    одну и ту же сумму нельзя выставить дважды. При отмене, истечении или
    завершении заморозка снимается одним движением.

    payout_address — снимок адреса продавца на момент создания. Если игрок
    потом сменит привязанный кошелёк, уже созданная заявка остаётся на прежнем
    адресе: иначе покупатель заплатит не туда, а сервер будет проверять
    платёж по новому адресу.
    """

    __tablename__ = "trade_offers"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    # Публичный код для ссылки: 12 символов, алфавит как у memo-кодов
    # (без 0/O/1/I/L — их путают при вводе вручную).
    code: Mapped[str] = mapped_column(String(32), nullable=False)

    seller_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"),
        nullable=False,
    )

    # Сумма ROOT в наноROOT (1 ROOT = 10^8).
    amount_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)
    # Цена лота в наноTON (1 TON = 10^9).
    price_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)

    payout_address: Mapped[str] = mapped_column(String(128), nullable=False)

    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=TRADE_OFFER_OPEN
    )

    # Только при status='reserved': кто держит и до какого времени.
    reserved_by: Mapped[str | None] = mapped_column(
        ForeignKey("game_players.id", ondelete="SET NULL"), nullable=True
    )
    reserved_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # Срок жизни заявки: без него замороженный ROOT висит вечно.
    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    buyer_id: Mapped[str | None] = mapped_column(
        ForeignKey("game_players.id", ondelete="SET NULL"), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("code", name="uq_trade_offers_code"),
        CheckConstraint(
            "amount_nano > 0", name="ck_trade_offers_amount_positive"
        ),
        CheckConstraint(
            "price_nano > 0", name="ck_trade_offers_price_positive"
        ),
        CheckConstraint(
            "status IN ('open', 'reserved', 'completed', 'cancelled', 'expired')",
            name="ck_trade_offers_status",
        ),
        Index("ix_trade_offers_seller", "seller_id"),
        Index("ix_trade_offers_status_created", "status", "created_at"),
        Index("ix_trade_offers_reserved_until", "reserved_until"),
        Index("ix_trade_offers_expires_at", "expires_at"),
    )


class TradeDeal(TimestampMixin, Base):
    """Попытка покупки: покупатель, хеш платежа, результат проверки в сети.

    tx_hash уникален глобально: один и тот же перевод нельзя предъявить
    дважды — ни в этой заявке, ни в любой другой. Это главная защита от
    повторного использования чужого (или своего старого) платежа.
    """

    __tablename__ = "trade_deals"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    offer_id: Mapped[str] = mapped_column(
        ForeignKey("trade_offers.id", ondelete="RESTRICT"), nullable=False
    )
    buyer_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"), nullable=False
    )

    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=TRADE_DEAL_PENDING
    )

    # Пустой до ввода хеша покупателем.
    tx_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Что нашла проверка: сумма, отправитель, время перевода.
    verified_amount_nano: Mapped[int | None] = mapped_column(
        BigInteger, nullable=True
    )
    verified_from: Mapped[str | None] = mapped_column(
        String(128), nullable=True
    )

    # Причина отказа, показывается покупателю: amount_mismatch,
    # wrong_destination, not_found, too_old, already_used, invalid_hash.
    reject_reason: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    # Ответ проверки для разбора (без секретов).
    verification_json: Mapped[dict] = mapped_column(
        JSON, nullable=False, default=dict
    )

    expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    __table_args__ = (
        UniqueConstraint("tx_hash", name="uq_trade_deals_tx_hash"),
        CheckConstraint(
            "status IN ('pending', 'verified', 'rejected', 'expired')",
            name="ck_trade_deals_status",
        ),
        Index("ix_trade_deals_offer_status", "offer_id", "status"),
        Index("ix_trade_deals_buyer", "buyer_id"),
        Index("ix_trade_deals_expires_at", "expires_at"),
    )


class TradeStats(TimestampMixin, Base):
    """Счётчики репутации по игроку.

    Считаются с первого дня, даже пока не показываются: при включении доски
    история не должна начинаться с нуля у тех, кто торговал раньше.

    Отдельная таблица, а не агрегат по сделкам при каждом запросе: на доске
    это N игроков × подзапрос, и список станет тяжёлым.
    """

    __tablename__ = "trade_stats"

    player_id: Mapped[str] = mapped_column(
        ForeignKey("game_players.id", ondelete="RESTRICT"), primary_key=True
    )
    sold_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    bought_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    cancelled_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    dispute_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )
    # Оборот в наноROOT — для будущего отображения объёма.
    volume_sold_nano: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0
    )
    # Среднее время ответа: сумма секунд и число замеров.
    response_seconds_total: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0
    )
    response_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0
    )

    __table_args__ = (
        CheckConstraint(
            "sold_count >= 0 AND bought_count >= 0 AND cancelled_count >= 0 "
            "AND dispute_count >= 0 AND volume_sold_nano >= 0 "
            "AND response_seconds_total >= 0 AND response_count >= 0",
            name="ck_trade_stats_nonnegative",
        ),
    )
