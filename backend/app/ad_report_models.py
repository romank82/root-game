"""Reporting sidecar tables; not on the advertising or financial hot path."""
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base
from app.rewarded_ads_models import Advertiser, AdCampaign  # noqa: F401 (FK metadata)


class AdReportInvite(Base):
    __tablename__ = 'ad_report_invites'
    code_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(ForeignKey('ad_advertisers.id', ondelete='RESTRICT'), index=True)
    created_by: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AdReportRecipient(Base):
    __tablename__ = 'ad_report_recipients'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    advertiser_id: Mapped[str] = mapped_column(ForeignKey('ad_advertisers.id', ondelete='RESTRICT'), index=True)
    chat_id: Mapped[int] = mapped_column(BigInteger)
    confirmed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint('advertiser_id', 'chat_id', name='uq_ad_report_recipient_chat'),)


class AdReportSubscription(Base):
    __tablename__ = 'ad_report_subscriptions'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey('ad_campaigns.id', ondelete='RESTRICT'), index=True)
    recipient_id: Mapped[str] = mapped_column(ForeignKey('ad_report_recipients.id', ondelete='RESTRICT'))
    frequency: Mapped[str] = mapped_column(String(10))
    format: Mapped[str] = mapped_column(String(4))
    enabled: Mapped[bool] = mapped_column(Boolean)
    cursor_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        UniqueConstraint('campaign_id', 'recipient_id', 'frequency', 'format', name='uq_ad_report_subscription'),
        CheckConstraint("frequency IN ('daily','weekly','monthly','final') AND format IN ('pdf','xlsx')", name='ck_ad_report_subscription_config'),
    )


class AdReportDelivery(Base):
    __tablename__ = 'ad_report_deliveries'
    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String(180), unique=True)
    campaign_id: Mapped[str] = mapped_column(ForeignKey('ad_campaigns.id', ondelete='RESTRICT'), index=True)
    recipient_id: Mapped[str] = mapped_column(ForeignKey('ad_report_recipients.id', ondelete='RESTRICT'))
    subscription_id: Mapped[str | None] = mapped_column(ForeignKey('ad_report_subscriptions.id', ondelete='RESTRICT'))
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    format: Mapped[str] = mapped_column(String(4))
    status: Mapped[str] = mapped_column(String(12), index=True)
    attempts: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    telegram_message_id: Mapped[int | None] = mapped_column(BigInteger)
    error_code: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (
        CheckConstraint("status IN ('queued','sending','sent','failed','unknown') AND format IN ('pdf','xlsx')", name='ck_ad_report_delivery_state'),
        CheckConstraint('period_start < period_end AND attempts >= 0', name='ck_ad_report_delivery_data'),
    )


REPORT_TABLES = tuple(model.__table__ for model in (AdReportInvite, AdReportRecipient, AdReportSubscription, AdReportDelivery))
