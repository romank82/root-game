"""risk_wager_rounds + risk_wager_steps + seed risk.wager_* settings

Серверные раунды ставок ROOT в разделе «Риск»
(docs/risk-wager-contract.md). Первый этап: схема, CMS-настройки и ledger
для раундов. Только SQLAlchemy Core — работает и на SQLite dev, и на
PostgreSQL prod.

Что делает миграция:
1. Создаёт risk_wager_rounds — один раунд ставки. Ставка списывается
   immutable-проводкой WalletTransaction (reference_type='risk_wager_stake'),
   выигрыш зачисляется при cash out (reference_type='risk_wager_payout').
   Частичный unique-индекс uq_risk_wager_rounds_active_per_player запрещает
   игроку больше одного активного раунда — гарантия БД, не логики приложения.
2. Создаёт risk_wager_steps — immutable-шаги раунда. Уникальность
   (round_id, step_index) делает повтор шага идемпотентным: повторный запрос
   возвращает сохранённый исход и НЕ делает новый бросок.
3. Засевает настройки risk.wager_* (feature flag, дом, границы ставки, потолок
   множителя, лимит шагов, TTL раунда, потолок множителя за шаг). Без
   data-seed validate_catalog_values() отдавал бы 422 на любой PUT
   /api/v1/admin/system-settings/{key}: каталог требует наличия всех ключей
   в БД. Ровно так же сделано в c4f8a2e71d93 для risk.access_mode.

Миграция append-only и идемпотентная: существующая строка настроек НЕ
перезаписывается (значение, выставленное админом, сохраняется).

Revision ID: d1a7f3c8b204
Revises: c4f8a2e71d93
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d1a7f3c8b204"
down_revision: Union[str, Sequence[str], None] = "c4f8a2e71d93"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


SETTINGS = (
    {
        "key": "risk.wager_enabled",
        "value_json": False,
        "value_type": "boolean",
        "category": "risk",
        "title": "Ставки ROOT в разделе «Риск»",
        "description": (
            "Главный переключатель ставок. Выключено — все endpoint'ы ставок "
            "отдают 403, игры скрыты в клиенте; сам раздел и разблокировка "
            "газом не затрагиваются."
        ),
        "is_sensitive": False,
    },
    {
        "key": "risk.wager_house_edge_bps",
        "value_json": 400,
        "value_type": "integer",
        "category": "risk",
        "title": "Преимущество проекта в ставках",
        "description": (
            "Доля проекта в базисных пунктах (400 = 4.00%). Определяет "
            "формулу множителя шага: (1 - дом) * размер_выборки / "
            "выигрышных_исходов. Значение снимком попадает в каждый раунд."
        ),
        "is_sensitive": False,
    },
    {
        "key": "risk.wager_min_stake_root",
        "value_json": 5,
        "value_type": "integer",
        "category": "risk",
        "title": "Минимальная ставка раунда",
        "description": "Сколько ROOT минимум можно поставить за один раунд.",
        "is_sensitive": False,
    },
    {
        "key": "risk.wager_max_stake_root",
        "value_json": 100,
        "value_type": "integer",
        "category": "risk",
        "title": "Максимальная ставка раунда",
        "description": (
            "Сколько ROOT максимум можно поставить за один раунд. Ограничивает "
            "скорость проигрыша баланса одним раундом."
        ),
        "is_sensitive": False,
    },
    {
        "key": "risk.wager_multiplier_cap_milli",
        "value_json": 50000,
        "value_type": "integer",
        "category": "risk",
        "title": "Потолок множителя в раунде",
        "description": (
            "В тысячных долях (50000 = ×50). Накопительный множитель "
            "ограничивается этим значением: без потолка серия удачных шагов "
            "может дать ×44 494 (проверено симуляцией)."
        ),
        "is_sensitive": False,
    },
    {
        "key": "risk.wager_max_steps",
        "value_json": 50,
        "value_type": "integer",
        "category": "risk",
        "title": "Лимит шагов в раунде",
        "description": (
            "Максимум шагов в одном раунде. Достижение лимита не забирает "
            "выигрыш автоматически: шаги блокируются, игрок обязан забрать."
        ),
        "is_sensitive": False,
    },
    {
        "key": "risk.wager_round_ttl_seconds",
        "value_json": 600,
        "value_type": "integer",
        "category": "risk",
        "title": "Время жизни активного раунда",
        "description": (
            "Секунды. Истечение проверяется лениво при любом запросе к раунду: "
            "раунд закрывается как cash out по достигнутому множителю, с "
            "начислением ROOT. Истечение никогда не отнимает выигранное."
        ),
        "is_sensitive": False,
    },
    {
        "key": "risk.wager_max_hilo_multiplier_milli",
        "value_json": 50000,
        "value_type": "integer",
        "category": "risk",
        "title": "Потолок множителя одного шага",
        "description": (
            "В тысячных долях (50000 = ×50). Верхняя граница множителя шага: "
            "не даёт одному шагу превысить общий потолок раунда."
        ),
        "is_sensitive": False,
    },
)


def _settings_table() -> sa.TableClause:
    return sa.table(
        "system_settings",
        sa.column("key", sa.String()),
        sa.column("value_json", sa.JSON()),
        sa.column("value_type", sa.String()),
        sa.column("category", sa.String()),
        sa.column("title", sa.String()),
        sa.column("description", sa.Text()),
        sa.column("is_sensitive", sa.Boolean()),
        sa.column("status", sa.String()),
    )


def _timestamps() -> list[sa.Column]:
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
    ]


def upgrade() -> None:
    # 1. Раунды ставок.
    op.create_table(
        "risk_wager_rounds",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("player_id", sa.String(length=64), nullable=False),
        sa.Column("game_type", sa.String(length=32), nullable=False),
        sa.Column(
            "state",
            sa.String(length=16),
            nullable=False,
            server_default="active",
        ),
        sa.Column("stake_root_nano", sa.BigInteger(), nullable=False),
        sa.Column(
            "multiplier_scaled",
            sa.BigInteger(),
            nullable=False,
            server_default="1000000",
        ),
        sa.Column("payout_root_nano", sa.BigInteger(), nullable=True),
        sa.Column("server_seed", sa.String(length=64), nullable=False),
        sa.Column("nonce", sa.Integer(), nullable=False),
        sa.Column(
            "step_count", sa.Integer(), nullable=False, server_default="0"
        ),
        sa.Column("state_json", sa.JSON(), nullable=False),
        sa.Column("config_snapshot_json", sa.JSON(), nullable=False),
        sa.Column("request_id", sa.String(length=64), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["player_id"],
            ["game_players.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "player_id",
            "request_id",
            name="uq_risk_wager_rounds_player_request",
        ),
        sa.CheckConstraint(
            "state IN ('active','settled','busted')",
            name="ck_risk_wager_rounds_state",
        ),
        sa.CheckConstraint(
            "stake_root_nano > 0",
            name="ck_risk_wager_rounds_stake_positive",
        ),
        sa.CheckConstraint(
            # Нижняя граница — ноль: у плинко накопленный множитель может
            # уйти ниже 1.00 (центральный слот платит меньше ставки).
            "multiplier_scaled >= 0",
            name="ck_risk_wager_rounds_multiplier_nonnegative",
        ),
        sa.CheckConstraint(
            "(state = 'active') = (settled_at IS NULL)",
            name="ck_risk_wager_rounds_active_settled_consistency",
        ),
    )
    op.create_index(
        "ix_risk_wager_rounds_player_id",
        "risk_wager_rounds",
        ["player_id"],
        unique=False,
    )
    op.create_index(
        "ix_risk_wager_rounds_state",
        "risk_wager_rounds",
        ["state"],
        unique=False,
    )
    op.create_index(
        "uq_risk_wager_rounds_active_per_player",
        "risk_wager_rounds",
        ["player_id"],
        unique=True,
        postgresql_where=sa.text("state = 'active'"),
        sqlite_where=sa.text("state = 'active'"),
    )

    # 2. Шаги раунда.
    op.create_table(
        "risk_wager_steps",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("round_id", sa.String(length=64), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("input_json", sa.JSON(), nullable=False),
        sa.Column("outcome_json", sa.JSON(), nullable=False),
        sa.Column(
            "multiplier_before_scaled", sa.BigInteger(), nullable=False
        ),
        sa.Column("multiplier_after_scaled", sa.BigInteger(), nullable=False),
        sa.Column(
            "capped", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        *_timestamps(),
        sa.ForeignKeyConstraint(
            ["round_id"],
            ["risk_wager_rounds.id"],
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "round_id",
            "step_index",
            name="uq_risk_wager_steps_round_index",
        ),
        sa.CheckConstraint(
            "step_index >= 0",
            name="ck_risk_wager_steps_index_nonnegative",
        ),
    )
    op.create_index(
        "ix_risk_wager_steps_round_id",
        "risk_wager_steps",
        ["round_id"],
        unique=False,
    )

    # 3. Seed настроек (append-only: существующие строки не трогаем).
    bind = op.get_bind()
    settings_table = _settings_table()
    for row in SETTINGS:
        existing = bind.execute(
            sa.select(settings_table.c.key).where(
                settings_table.c.key == row["key"]
            )
        ).scalar_one_or_none()
        if existing is None:
            bind.execute(
                settings_table.insert().values(
                    key=row["key"],
                    value_json=row["value_json"],
                    value_type=row["value_type"],
                    category=row["category"],
                    title=row["title"],
                    description=row["description"],
                    is_sensitive=row["is_sensitive"],
                    status="active",
                )
            )


def downgrade() -> None:
    op.drop_index("ix_risk_wager_steps_round_id", table_name="risk_wager_steps")
    op.drop_table("risk_wager_steps")

    op.drop_index(
        "uq_risk_wager_rounds_active_per_player",
        table_name="risk_wager_rounds",
    )
    op.drop_index("ix_risk_wager_rounds_state", table_name="risk_wager_rounds")
    op.drop_index(
        "ix_risk_wager_rounds_player_id", table_name="risk_wager_rounds"
    )
    op.drop_table("risk_wager_rounds")

    bind = op.get_bind()
    settings_table = _settings_table()
    for row in SETTINGS:
        bind.execute(
            sa.delete(settings_table).where(settings_table.c.key == row["key"])
        )
