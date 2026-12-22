"""Server-owned admission scope for contextual advertising breaks."""
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, JSON, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class AdContextAction(Base):
    __tablename__ = 'ad_context_actions'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(ForeignKey('game_players.id', ondelete='RESTRICT'), nullable=False)
    placement: Mapped[str] = mapped_column(String(20), nullable=False)
    action_key: Mapped[str] = mapped_column(String(128), nullable=False)
    break_id: Mapped[str] = mapped_column(ForeignKey('ad_breaks.id', ondelete='RESTRICT'), nullable=False, unique=True)
    queue: Mapped[list] = mapped_column(JSON, nullable=False)
    resolutions: Mapped[dict] = mapped_column(JSON, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    admitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    waiver_reason: Mapped[str | None] = mapped_column(String(48))
    __table_args__ = (
        UniqueConstraint('player_id', 'placement', 'action_key', name='uq_ad_context_action_scope'),
        CheckConstraint("placement IN ('entry','mission')", name='ck_ad_context_action_placement'),
    )


AD_CONTEXT_TABLE = AdContextAction.__table__
"""Only migrations and the isolated contextual service own this table."""
