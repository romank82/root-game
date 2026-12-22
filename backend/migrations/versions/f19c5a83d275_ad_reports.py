"""Add advertiser reporting and delivery tables.

Revision ID: f19c5a83d275
Revises: e48f139a72bd
"""
from alembic import op
import sqlalchemy as sa

revision = 'f19c5a83d275'
down_revision = 'e48f139a72bd'
branch_labels = None
depends_on = None


def upgrade():
    time = sa.DateTime(timezone=True)
    op.create_table('ad_report_invites',
                    sa.Column('code_hash', sa.String(64), primary_key=True),
                    sa.Column('advertiser_id', sa.String(64), sa.ForeignKey('ad_advertisers.id', ondelete='RESTRICT'), nullable=False),
                    sa.Column('created_by', sa.String(64), nullable=False),
                    sa.Column('expires_at', time, nullable=False), sa.Column('used_at', time))
    op.create_index('ix_ad_report_invites_advertiser_id', 'ad_report_invites', ['advertiser_id'])
    op.create_table('ad_report_recipients',
                    sa.Column('id', sa.String(64), primary_key=True),
                    sa.Column('advertiser_id', sa.String(64), sa.ForeignKey('ad_advertisers.id', ondelete='RESTRICT'), nullable=False),
                    sa.Column('chat_id', sa.BigInteger(), nullable=False),
                    sa.Column('confirmed_at', time, nullable=False), sa.Column('revoked_at', time),
                    sa.UniqueConstraint('advertiser_id', 'chat_id', name='uq_ad_report_recipient_chat'))
    op.create_index('ix_ad_report_recipients_advertiser_id', 'ad_report_recipients', ['advertiser_id'])
    op.create_table('ad_report_subscriptions',
                    sa.Column('id', sa.String(64), primary_key=True),
                    sa.Column('campaign_id', sa.String(64), sa.ForeignKey('ad_campaigns.id', ondelete='RESTRICT'), nullable=False),
                    sa.Column('recipient_id', sa.String(64), sa.ForeignKey('ad_report_recipients.id', ondelete='RESTRICT'), nullable=False),
                    sa.Column('frequency', sa.String(10), nullable=False), sa.Column('format', sa.String(4), nullable=False),
                    sa.Column('enabled', sa.Boolean(), nullable=False), sa.Column('cursor_at', time, nullable=False),
                    sa.UniqueConstraint('campaign_id', 'recipient_id', 'frequency', 'format', name='uq_ad_report_subscription'),
                    sa.CheckConstraint("frequency IN ('daily','weekly','monthly','final') AND format IN ('pdf','xlsx')", name='ck_ad_report_subscription_config'))
    op.create_index('ix_ad_report_subscriptions_campaign_id', 'ad_report_subscriptions', ['campaign_id'])
    op.create_table('ad_report_deliveries',
                    sa.Column('id', sa.String(64), primary_key=True),
                    sa.Column('dedupe_key', sa.String(180), nullable=False, unique=True),
                    sa.Column('campaign_id', sa.String(64), sa.ForeignKey('ad_campaigns.id', ondelete='RESTRICT'), nullable=False),
                    sa.Column('recipient_id', sa.String(64), sa.ForeignKey('ad_report_recipients.id', ondelete='RESTRICT'), nullable=False),
                    sa.Column('subscription_id', sa.String(64), sa.ForeignKey('ad_report_subscriptions.id', ondelete='RESTRICT')),
                    sa.Column('period_start', time, nullable=False), sa.Column('period_end', time, nullable=False),
                    sa.Column('format', sa.String(4), nullable=False), sa.Column('status', sa.String(12), nullable=False),
                    sa.Column('attempts', sa.Integer(), nullable=False), sa.Column('created_at', time, nullable=False),
                    sa.Column('next_attempt_at', time, nullable=False), sa.Column('claimed_at', time), sa.Column('sent_at', time),
                    sa.Column('telegram_message_id', sa.BigInteger()), sa.Column('error_code', sa.String(64)),
                    sa.CheckConstraint("status IN ('queued','sending','sent','failed','unknown') AND format IN ('pdf','xlsx')", name='ck_ad_report_delivery_state'),
                    sa.CheckConstraint('period_start < period_end AND attempts >= 0', name='ck_ad_report_delivery_data'))
    op.create_index('ix_ad_report_deliveries_campaign_id', 'ad_report_deliveries', ['campaign_id'])
    op.create_index('ix_ad_report_deliveries_status', 'ad_report_deliveries', ['status'])


def downgrade():
    raise NotImplementedError('Reporting delivery history is append-only; disable the worker instead.')
