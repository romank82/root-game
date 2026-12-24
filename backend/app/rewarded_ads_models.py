"""Additive advertising tables; no existing tables or balances are modified."""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


class _Timestamps:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


class Advertiser(_Timestamps, Base):
    __tablename__ = 'ad_advertisers'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    contact_name: Mapped[str | None] = mapped_column(String(200))
    telegram_contact: Mapped[str | None] = mapped_column(String(200))


class AdCampaign(_Timestamps, Base):
    __tablename__ = 'ad_campaigns'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(ForeignKey('ad_advertisers.id', ondelete='RESTRICT'), index=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default='draft', nullable=False)
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    language: Mapped[str] = mapped_column(String(10), nullable=False)
    placements: Mapped[list] = mapped_column(JSON, nullable=False)
    countries: Mapped[list | None] = mapped_column(JSON)
    required: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    media_type: Mapped[str] = mapped_column(String(12), nullable=False)
    media_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    click_url: Mapped[str | None] = mapped_column(String(2048))
    completion_mode: Mapped[str] = mapped_column(String(20), default='view', nullable=False)
    view_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    reward_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)
    budget_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)
    spent_nano: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    price_nano: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    price_currency: Mapped[str] = mapped_column(String(10), default='ROOT', nullable=False)
    payment_received: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    player_limit: Mapped[int | None] = mapped_column(Integer)
    period_limit: Mapped[int | None] = mapped_column(Integer)
    period_seconds: Mapped[int | None] = mapped_column(Integer)
    campaign_limit: Mapped[int | None] = mapped_column(Integer)
    cooldown_seconds: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    __table_args__ = (
        CheckConstraint('budget_nano >= spent_nano AND spent_nano >= 0 AND reward_nano >= 0 AND price_nano >= 0', name='ck_ad_campaign_amounts'),
        CheckConstraint('starts_at < ends_at', name='ck_ad_campaign_schedule'),
    )


class AdBreak(_Timestamps, Base):
    __tablename__ = 'ad_breaks'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    player_id: Mapped[str] = mapped_column(ForeignKey('game_players.id', ondelete='RESTRICT'), index=True)
    placement: Mapped[str] = mapped_column(String(20), nullable=False)
    event_id: Mapped[str] = mapped_column(String(64), nullable=False)
    language: Mapped[str] = mapped_column(String(10), nullable=False)
    country: Mapped[str | None] = mapped_column(String(2))
    selected_id: Mapped[str | None] = mapped_column(ForeignKey('ad_campaigns.id', ondelete='RESTRICT'))
    visited_ids: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    finished: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    mandatory_limit: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    __table_args__ = (UniqueConstraint('player_id', 'placement', 'event_id', name='uq_ad_break_event'),)


class AdRotationCursor(_Timestamps, Base):
    __tablename__ = 'ad_rotation_cursors'
    player_id: Mapped[str] = mapped_column(ForeignKey('game_players.id', ondelete='RESTRICT'), primary_key=True)
    placement: Mapped[str] = mapped_column(String(20), primary_key=True)
    after_id: Mapped[str | None] = mapped_column(String(64))


class AdSession(_Timestamps, Base):
    __tablename__ = 'ad_sessions'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey('ad_campaigns.id', ondelete='RESTRICT'), index=True)
    player_id: Mapped[str] = mapped_column(ForeignKey('game_players.id', ondelete='RESTRICT'), index=True)
    break_id: Mapped[str] = mapped_column(ForeignKey('ad_breaks.id', ondelete='RESTRICT'), index=True)
    placement: Mapped[str] = mapped_column(String(20), nullable=False)
    country: Mapped[str | None] = mapped_column(String(2))
    language: Mapped[str] = mapped_column(String(10), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default='reserved', nullable=False)
    reward_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    impression_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    clicked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    snapshot: Mapped[dict] = mapped_column(JSON, nullable=False)
    watched_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    last_progress_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_visible: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_playing: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_position_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    video_ended: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    __table_args__ = (
        UniqueConstraint('break_id', 'campaign_id', name='uq_ad_session_break_campaign'),
        CheckConstraint("status IN ('reserved','completed','cancelled','expired')", name='ck_ad_session_status'),
        CheckConstraint('reward_nano >= 0 AND watched_ms >= 0', name='ck_ad_session_amounts'),
    )


class AdBudgetChange(Base):
    __tablename__ = 'ad_budget_changes'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey('ad_campaigns.id', ondelete='RESTRICT'), index=True)
    actor_id: Mapped[str] = mapped_column(String(64), nullable=False)
    old_budget_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)
    new_budget_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())
    __table_args__ = (CheckConstraint('old_budget_nano >= 0 AND new_budget_nano >= 0', name='ck_ad_budget_change_amounts'),)


class AdRewardPool(Base):
    __tablename__ = 'ad_reward_pool'
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    budget_nano: Mapped[int] = mapped_column(BigInteger, nullable=False)
    earn_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    credits_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    entry_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    mission_enabled: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    __table_args__ = (CheckConstraint('id = 1 AND budget_nano >= 0', name='ck_ad_reward_pool_singleton'),)


AD_TABLES = (AdRewardPool.__table__, Advertiser.__table__, AdCampaign.__table__, AdBreak.__table__, AdRotationCursor.__table__, AdSession.__table__, AdBudgetChange.__table__)
__all__ = ['Advertiser', 'AdCampaign', 'AdBreak', 'AdRotationCursor', 'AdSession', 'AdBudgetChange']
