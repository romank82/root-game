"""Explicit reporting jobs and one-time Telegram recipient confirmation."""
import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import httpx
from sqlalchemy import func, select

from app.ad_report_models import AdReportDelivery, AdReportInvite, AdReportRecipient, AdReportSubscription
from app.ad_reporting import MIME, aggregate, render_report, utc
from app.config import settings
from app.db import SessionLocal
from app.models import TelegramBotChat
from app.rewarded_ads_models import Advertiser, AdCampaign, AdSession


INVITE_PREFIX = 'adreport_'
MAX_ATTEMPTS = 3


def now_utc():
    return datetime.now(timezone.utc)


def delivery_available(app_env: str | None = None) -> bool:
    # The report delivery worker may send only from the test environment
    # until the test-bot pilot is approved for production.
    if app_env is None:
        from app.config import settings

        app_env = settings.app_env
    return app_env == 'test'


def _digest(code):
    return hashlib.sha256(code.encode()).hexdigest()


def issue_invite(db, advertiser, actor_id, now):
    code = secrets.token_urlsafe(24)
    expires = now + timedelta(minutes=15)
    db.add(AdReportInvite(code_hash=_digest(code), advertiser_id=advertiser.id,
                          created_by=actor_id, expires_at=expires))
    return code, expires


def confirm_recipient(db, code, chat_id, now=None):
    if not 20 <= len(code) <= 55 or type(chat_id) is not int or chat_id <= 0:
        return False
    now = now or now_utc()
    invite = db.scalar(select(AdReportInvite).where(AdReportInvite.code_hash == _digest(code)).with_for_update())
    if not invite or invite.used_at is not None or utc(invite.expires_at) <= now:
        return False
    db.scalar(select(Advertiser).where(Advertiser.id == invite.advertiser_id).with_for_update())
    recipient = db.scalar(select(AdReportRecipient).where(
        AdReportRecipient.advertiser_id == invite.advertiser_id, AdReportRecipient.chat_id == chat_id))
    if recipient is None:
        db.add(AdReportRecipient(id=uuid4().hex, advertiser_id=invite.advertiser_id,
                                 chat_id=chat_id, confirmed_at=now))
    elif recipient.revoked_at is not None:
        recipient.revoked_at, recipient.confirmed_at = None, now
    invite.used_at = now
    return True


def enqueue(db, *, campaign, recipient_id, start, end, fmt, key, now, subscription_id=None):
    old = db.scalar(select(AdReportDelivery).where(AdReportDelivery.dedupe_key == key))
    if old is not None:
        if (old.recipient_id, utc(old.period_start), utc(old.period_end), old.format) != (recipient_id, start, end, fmt):
            raise ValueError('Request ID already used with other parameters')
        return old
    row = AdReportDelivery(id=uuid4().hex, dedupe_key=key, campaign_id=campaign.id,
                           recipient_id=recipient_id, subscription_id=subscription_id,
                           period_start=start, period_end=end, format=fmt, status='queued',
                           attempts=0, created_at=now, next_attempt_at=now)
    db.add(row)
    return row


def _period_boundary(start, frequency):
    midnight = start.replace(hour=0, minute=0, second=0, microsecond=0)
    if frequency == 'daily':
        return midnight + timedelta(days=1)
    if frequency == 'weekly':
        return midnight + timedelta(days=7 - midnight.weekday())
    if frequency == 'monthly':
        return (midnight.replace(day=1) + timedelta(days=32)).replace(day=1)
    raise ValueError('Invalid frequency')


def enqueue_scheduled(db, now):
    """Tick only by explicit worker. Lock subscriptions, never hold a lock across a send."""
    query = select(AdReportSubscription).where(AdReportSubscription.enabled.is_(True)).order_by(AdReportSubscription.id)
    subscriptions = db.scalars(query.with_for_update(skip_locked=True)).all()
    count = 0
    for sub in subscriptions:
        if sub.frequency == 'final':
            # Share the campaign lock used by reservations, settlement, and
            # status changes. If any of those is in flight, retry next tick.
            # Do not wait while holding a subscription lock: the admin API
            # can acquire these locks in the opposite order.
            campaign = db.scalar(select(AdCampaign).where(
                AdCampaign.id == sub.campaign_id,
            ).with_for_update(skip_locked=True).execution_options(populate_existing=True))
        else:
            campaign = db.get(AdCampaign, sub.campaign_id)
        recipient = db.get(AdReportRecipient, sub.recipient_id)
        if (not campaign or campaign.status in {'draft', 'archived'} or not recipient or recipient.revoked_at is not None
                or recipient.advertiser_id != campaign.advertiser_id):
            continue
        opens, closes = utc(campaign.starts_at), utc(campaign.ends_at)
        terminal = campaign.status in {'completed', 'archived'} or now >= closes
        if terminal:
            unsettled = db.scalar(select(AdSession.id).where(AdSession.campaign_id == campaign.id,
                                  AdSession.status == 'reserved', AdSession.expires_at > now).limit(1))
            if unsettled:
                continue
        if sub.frequency == 'final':
            if terminal and now > opens:
                # Use actual event cutoff, including a session completed after scheduled end.
                key = f'final:{sub.id}'
                if db.scalar(select(AdReportDelivery.id).where(AdReportDelivery.dedupe_key == key)) is None:
                    # A reservation can settle after the tick's clock was sampled
                    # but before the unsettled query runs. Include that settlement
                    # in the half-open report range before freezing the final job.
                    last_completion = db.scalar(select(func.max(AdSession.completed_at)).where(
                        AdSession.campaign_id == campaign.id, AdSession.status == 'completed',
                    ))
                    cutoff = max(now, utc(last_completion) + timedelta(microseconds=1)) if last_completion else now
                    enqueue(db, campaign=campaign, recipient_id=recipient.id, start=opens,
                            end=cutoff, fmt=sub.format, key=key, now=now, subscription_id=sub.id)
                    count += 1
            continue
        # A campaign explicitly stopped before its scheduled date should not
        # produce empty recurring reports until its original end date.
        if campaign.status in {'completed', 'archived'}:
            closes = min(closes, utc(campaign.updated_at))
        start = max(opens, utc(sub.cursor_at))
        for _ in range(40):  # Bounded catch-up per subscription per tick.
            if start >= closes:
                break
            end = _period_boundary(start, sub.frequency)
            end = min(end, closes)
            if end > now:
                break
            enqueue(db, campaign=campaign, recipient_id=recipient.id, start=start,
                    end=end, fmt=sub.format, key=f'schedule:{sub.id}:{start.isoformat()}',
                    now=now, subscription_id=sub.id)
            count += 1
            start = sub.cursor_at = end
    return count


class DeliveryFailure(Exception):
    def __init__(self, kind, code, retry_after=60):
        super().__init__(code)
        self.kind, self.code, self.retry_after = kind, code, retry_after


def telegram_send(chat_id, fmt, content):
    token = (settings.telegram_bot_token or '').strip()
    if not token:
        raise DeliveryFailure('failed', 'bot_not_configured')
    try:
        # The Bot API puts its credential in the URL. Use the transport
        # directly, avoiding httpx.Client's full-URL request INFO log.
        timeout = httpx.Timeout(20.0)
        request = httpx.Request('POST', f'https://api.telegram.org/bot{token}/sendDocument',
                                data={'chat_id': str(chat_id)}, extensions={'timeout': timeout.as_dict()},
                                files={'document': (f'chimera-ad-report.{fmt}', content, MIME[fmt])})
        with httpx.HTTPTransport() as transport:
            response = transport.handle_request(request)
            response.read()
    except (httpx.ConnectError, httpx.ConnectTimeout):
        raise DeliveryFailure('retry', 'telegram_connect_failed') from None
    except httpx.HTTPError:
        raise DeliveryFailure('unknown', 'telegram_transport_unknown') from None
    try:
        result = response.json()
    except ValueError:
        raise DeliveryFailure('unknown', 'telegram_invalid_response') from None
    if not isinstance(result, dict):
        raise DeliveryFailure('unknown', 'telegram_malformed_response')
    if result.get('ok') is True and response.is_success:
        payload = result.get('result')
        if isinstance(payload, dict) and type(payload.get('message_id')) is int:
            return payload['message_id']
        raise DeliveryFailure('unknown', 'telegram_missing_message_id')
    code = result.get('error_code')
    if code == response.status_code == 429 and result.get('ok') is False:
        params = result.get('parameters')
        delay = params.get('retry_after', 60) if isinstance(params, dict) else 60
        raise DeliveryFailure('retry', 'telegram_rate_limit', max(1, min(delay, 3600)) if type(delay) is int else 60)
    if result.get('ok') is False and type(code) is int and code == response.status_code and 400 <= code < 500:
        raise DeliveryFailure('failed', f'telegram_{code}')
    raise DeliveryFailure('unknown', 'telegram_delivery_unknown')


def _delivery_target(db, job):
    recipient = db.get(AdReportRecipient, job.recipient_id)
    campaign = db.get(AdCampaign, job.campaign_id)
    subscription = db.get(AdReportSubscription, job.subscription_id) if job.subscription_id else None
    chat_id = recipient.chat_id if recipient else None
    chat = db.get(TelegramBotChat, chat_id) if chat_id else None
    if (not recipient or recipient.revoked_at or not campaign or recipient.advertiser_id != campaign.advertiser_id
            or not chat or not chat.notifications_enabled or (job.subscription_id and (not subscription or not subscription.enabled))):
        raise DeliveryFailure('failed', 'recipient_not_authorized')
    if campaign.status == 'archived':
        raise DeliveryFailure('failed', 'campaign_archived')
    return campaign, chat_id


def deliver_one(factory=SessionLocal, sender=telegram_send, renderer=render_report, *, delivery_id=None):
    now = now_utc()
    with factory.begin() as db:
        if delivery_id is None:
            stale = db.scalars(select(AdReportDelivery).where(AdReportDelivery.status == 'sending',
                                AdReportDelivery.claimed_at < now - timedelta(minutes=5)).limit(100).with_for_update(skip_locked=True))
            for row in stale:
                row.status, row.error_code = 'unknown', 'worker_interrupted'
        query = select(AdReportDelivery).where(AdReportDelivery.status == 'queued', AdReportDelivery.next_attempt_at <= now)
        if delivery_id is not None:
            query = query.where(AdReportDelivery.id == delivery_id)
        job = db.scalar(query.order_by(AdReportDelivery.created_at, AdReportDelivery.id)
                        .limit(1).with_for_update(skip_locked=True))
        if job is None:
            return False
        job.status, job.claimed_at, job.attempts = 'sending', now, job.attempts + 1
        job_id, attempts, fmt = job.id, job.attempts, job.format
    outcome, message_id, code, retry_after = 'sent', None, None, 60
    try:
        with factory() as db:
            job = db.get(AdReportDelivery, job_id)
            campaign, chat_id = _delivery_target(db, job)
            report = aggregate(db, campaign, utc(job.period_start), utc(job.period_end), now)
        try:
            data = renderer(report, fmt)
        except ImportError:
            raise DeliveryFailure('failed', 'export_dependencies_missing') from None
        except Exception:
            raise DeliveryFailure('failed', 'report_generation_failed') from None
        # Rendering may take time. Honor revocations and subscription changes
        # committed while the report was being generated.
        with factory() as db:
            job = db.get(AdReportDelivery, job_id)
            if not job or job.status != 'sending':
                return True
            _, current_chat_id = _delivery_target(db, job)
            if current_chat_id != chat_id:
                raise DeliveryFailure('failed', 'recipient_not_authorized')
        message_id = sender(chat_id, fmt, data)
    except DeliveryFailure as exc:
        code, retry_after = exc.code, exc.retry_after
        outcome = ('queued' if attempts < MAX_ATTEMPTS else 'failed') if exc.kind == 'retry' else exc.kind
    except Exception:
        # No network result to prove this job was not delivered. Never blindly duplicate it.
        outcome, code = 'unknown', 'worker_result_unknown'
    with factory.begin() as db:
        job = db.get(AdReportDelivery, job_id, with_for_update=True)
        if job.status == 'sending':
            job.status, job.error_code = outcome, code
            if outcome == 'sent':
                job.sent_at, job.telegram_message_id = now_utc(), message_id
            elif outcome == 'queued':
                job.next_attempt_at = now_utc() + timedelta(seconds=retry_after)
    return True


def preview_queue(factory=SessionLocal, now=None):
    """Evaluate the scheduler in a transaction that is always rolled back."""
    now = now or now_utc()
    with factory() as db:
        try:
            scheduled = enqueue_scheduled(db, now)
            db.flush()
            due = dict(db.execute(select(AdReportDelivery.format, func.count()).where(
                AdReportDelivery.status == 'queued', AdReportDelivery.next_attempt_at <= now,
            ).group_by(AdReportDelivery.format)).all())
            return scheduled, due
        finally:
            db.rollback()


def missing_report_dependencies(due):
    from importlib.util import find_spec

    modules = {'xlsx': 'openpyxl', 'pdf': 'reportlab'}
    return [module for fmt, module in modules.items() if due.get(fmt, 0) and find_spec(module) is None]


def main():
    import argparse

    parser = argparse.ArgumentParser(description='Process explicitly enabled ad-report deliveries.')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--send', action='store_true', help='Allow actual Telegram HTTP deliveries')
    mode.add_argument('--dry-run', action='store_true', help='Preview queued work without saving or sending')
    parser.add_argument('--limit', type=int, default=20)
    parser.add_argument('--delivery-id', help='In test mode, send only this queued job without running the scheduler')
    args = parser.parse_args()
    if not 1 <= args.limit <= 100:
        parser.error('Use a limit of 1..100')
    if args.delivery_id and not args.send:
        parser.error('--delivery-id requires --send')
    # Production delivery remains closed until the test-bot pilot is approved.
    if args.send and not delivery_available(settings.app_env):
        parser.error('--send is currently available only with APP_ENV=test')
    if args.dry_run:
        scheduled, due = preview_queue()
        print(f'Dry run: new scheduled jobs={scheduled}; due XLSX={due.get("xlsx", 0)}; due PDF={due.get("pdf", 0)}')
        return
    if not settings.telegram_bot_token.strip():
        parser.error('Telegram bot token is not configured; nothing was sent')
    if args.delivery_id:
        with SessionLocal() as db:
            job = db.get(AdReportDelivery, args.delivery_id)
            due = {job.format: 1} if job and job.status == 'queued' and utc(job.next_attempt_at) <= now_utc() else {}
        if not due:
            parser.error('The selected report is not queued and due')
    else:
        _, due = preview_queue()
    missing = missing_report_dependencies(due)
    if missing:
        parser.error(f'Missing report dependencies: {", ".join(missing)}; queued jobs were not changed')
    if args.delivery_id:
        processed = deliver_one(delivery_id=args.delivery_id)
        print(f'Processed selected report: {int(processed)}')
        return
    with SessionLocal.begin() as db:
        count = enqueue_scheduled(db, now_utc())
    processed = 0
    while processed < args.limit and deliver_one():
        processed += 1
    print(f'Queued: {count}; processed: {processed}')


if __name__ == '__main__':
    main()
