"""Admin report API for rewarded ads. Main app mounts this router explicitly."""
from datetime import datetime, timedelta
from hashlib import sha256
from re import fullmatch
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select

from app.admin_access import require_permission
from app.admin_audit import write_admin_audit
from app.ad_report_delivery import INVITE_PREFIX, delivery_available, enqueue, issue_invite, now_utc
from app.ad_report_models import AdReportDelivery, AdReportRecipient, AdReportSubscription
from app.ad_reporting import aggregate, render_report, utc
from app.db import SessionLocal
from app.rewarded_ads_models import AdCampaign, Advertiser
from app.models import AdminUser

router = APIRouter(prefix='/api/v1/admin/ads/reports', tags=['admin-ad-reports'])
READ = 'ads.reports'
MANAGE = 'ads.reports'
MAX_RANGE = timedelta(days=366)


def _bounds(start: datetime, end: datetime):
    start, end = utc(start), utc(end)
    if end <= start or end - start > MAX_RANGE:
        raise HTTPException(422, 'Period must be positive and no longer than 366 days.')
    return start, end


def _campaign(db, campaign_id):
    row = db.get(AdCampaign, campaign_id)
    if row is None:
        raise HTTPException(404, 'Campaign not found.')
    if row.status == 'archived':
        raise HTTPException(409, 'Кампания в архиве. Восстановите её в черновик, чтобы работать с отчётами.')
    return row


class DeliveryBody(BaseModel):
    recipient_id: str
    start: datetime
    end: datetime
    format: str = Field(pattern='^(xlsx|pdf)$')
    request_id: str = Field(min_length=8, max_length=128)


class SubscriptionBody(BaseModel):
    recipient_id: str
    frequency: str = Field(pattern='^(daily|weekly|monthly|final)$')
    format: str = Field(pattern='^(xlsx|pdf)$')
    enabled: bool = True


def _audit(db, request, actor, action, entity_type, entity_id):
    write_admin_audit(db, actor=actor, action=action, entity_type=entity_type,
                      entity_id=entity_id, request=request, permission_code=MANAGE)


@router.delete('/advertisers/{advertiser_id}/recipients/{recipient_id}')
def revoke(request: Request, advertiser_id: str, recipient_id: str,
           admin: AdminUser = Depends(require_permission(MANAGE))):
    with SessionLocal.begin() as db:
        row = db.get(AdReportRecipient, recipient_id, with_for_update=True)
        if not row or row.advertiser_id != advertiser_id:
            raise HTTPException(404, 'Report recipient not found.')
        if row.revoked_at is None:
            row.revoked_at = now_utc()
            _audit(db, request, admin, 'ads.reports.revoke', 'ad_report_recipient', row.id)
    return {'id': recipient_id, 'revoked': True}


@router.get('/{campaign_id}', dependencies=[Depends(require_permission(READ))])
def report(campaign_id: str, start: datetime, end: datetime, response: Response, format: str | None = Query(default=None, pattern='^(xlsx|pdf)$')):
    start, end = _bounds(start, end)
    with SessionLocal() as db:
        campaign = _campaign(db, campaign_id)
        data = aggregate(db, campaign, start, end, now_utc())
    if not format:
        response.headers['Cache-Control'] = 'no-store'
        return data
    try:
        body = render_report(data, format)
    except ImportError:
        raise HTTPException(503, 'Export dependencies are not installed on this server.') from None
    return Response(body, media_type={'xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', 'pdf': 'application/pdf'}[format], headers={'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff', 'Content-Disposition': f'attachment; filename="chimera-ad-report.{format}"'})


@router.get('/advertisers/{advertiser_id}/recipients', dependencies=[Depends(require_permission(READ))])
def recipients(advertiser_id: str):
    with SessionLocal() as db:
        if db.get(Advertiser, advertiser_id) is None:
            raise HTTPException(404, 'Advertiser not found.')
        return [dict(id=x.id, chat_id=x.chat_id, confirmed_at=utc(x.confirmed_at).isoformat()) for x in db.scalars(select(AdReportRecipient).where(AdReportRecipient.advertiser_id == advertiser_id, AdReportRecipient.revoked_at.is_(None)).order_by(AdReportRecipient.confirmed_at)).all()]


@router.post('/advertisers/{advertiser_id}/invite')
def invite(request: Request, response: Response, advertiser_id: str, _admin: AdminUser = Depends(require_permission(MANAGE))):
    with SessionLocal.begin() as db:
        advertiser = db.get(Advertiser, advertiser_id)
        if advertiser is None:
            raise HTTPException(404, 'Advertiser not found.')
        from app.telegram_bot import _bot_username

        username = _bot_username(db)
        if not fullmatch(r'[A-Za-z0-9_]{5,32}', username):
            raise HTTPException(503, 'Telegram bot username is not configured.')
        code, expires = issue_invite(db, advertiser, _admin.id, now_utc())
        _audit(db, request, _admin, 'ads.reports.invite', 'advertiser', advertiser.id)
    response.headers['Cache-Control'] = 'no-store'
    return {'invite_code': code, 'start_payload': f'{INVITE_PREFIX}{code}', 'expires_at': expires.isoformat(),
            'invite_url': f'https://t.me/{username}?start={INVITE_PREFIX}{code}'}


def _require_delivery_available():
    if not delivery_available():
        raise HTTPException(409, 'Доставка отчётов в Telegram доступна только в тестовом окружении (APP_ENV=test).')

@router.post('/{campaign_id}/deliveries')
def delivery(request: Request, campaign_id: str, body: DeliveryBody, _admin: AdminUser = Depends(require_permission(MANAGE))):
    _require_delivery_available()
    start, end = _bounds(body.start, body.end)
    with SessionLocal.begin() as db:
        campaign = db.get(AdCampaign, campaign_id, with_for_update=True)
        if campaign is None:
            raise HTTPException(404, 'Campaign not found.')
        if campaign.status == 'archived':
            raise HTTPException(409, 'Кампания в архиве. Восстановите её в черновик, чтобы работать с отчётами.')
        recipient = db.get(AdReportRecipient, body.recipient_id)
        if recipient is None or recipient.revoked_at is not None or recipient.advertiser_id != campaign.advertiser_id:
            raise HTTPException(404, 'Report recipient not found.')
        key = f'manual:{sha256(f"{campaign.id}:{body.request_id}".encode()).hexdigest()}'
        try:
            row = enqueue(db, campaign=campaign, recipient_id=recipient.id, start=start, end=end,
                          fmt=body.format, key=key, now=now_utc())
        except ValueError:
            raise HTTPException(409, 'Request ID already used with other parameters.') from None
        if row in db.new:
            _audit(db, request, _admin, 'ads.reports.queue', 'ad_report_delivery', row.id)
        return {'id': row.id, 'status': row.status}


@router.post('/{campaign_id}/subscriptions')
def subscription(request: Request, campaign_id: str, body: SubscriptionBody, _admin: AdminUser = Depends(require_permission(MANAGE))):
    _require_delivery_available()
    with SessionLocal.begin() as db:
        campaign = db.get(AdCampaign, campaign_id, with_for_update=True)
        if campaign is None:
            raise HTTPException(404, 'Campaign not found.')
        if campaign.status == 'archived':
            raise HTTPException(409, 'Кампания в архиве. Восстановите её в черновик, чтобы работать с отчётами.')
        recipient = db.get(AdReportRecipient, body.recipient_id)
        if recipient is None or recipient.revoked_at is not None or recipient.advertiser_id != campaign.advertiser_id:
            raise HTTPException(404, 'Report recipient not found.')
        row = db.scalar(select(AdReportSubscription).where(AdReportSubscription.campaign_id == campaign_id, AdReportSubscription.recipient_id == recipient.id, AdReportSubscription.frequency == body.frequency, AdReportSubscription.format == body.format))
        if row is None:
            row = AdReportSubscription(id=uuid4().hex, campaign_id=campaign_id, recipient_id=recipient.id, frequency=body.frequency, format=body.format, enabled=body.enabled, cursor_at=max(utc(campaign.starts_at), now_utc()))
            db.add(row)
        else:
            row.enabled = body.enabled
        _audit(db, request, _admin, 'ads.reports.subscription', 'ad_report_subscription', row.id)
        return {'id': row.id, 'frequency': row.frequency, 'format': row.format, 'enabled': row.enabled}


@router.get('/{campaign_id}/subscriptions', dependencies=[Depends(require_permission(READ))])
def subscriptions(campaign_id: str):
    with SessionLocal() as db:
        _campaign(db, campaign_id)
        return [dict(id=x.id, recipient_id=x.recipient_id, frequency=x.frequency, format=x.format, enabled=x.enabled) for x in db.scalars(select(AdReportSubscription).where(AdReportSubscription.campaign_id == campaign_id).order_by(AdReportSubscription.id)).all()]


@router.get('/{campaign_id}/deliveries', dependencies=[Depends(require_permission(READ))])
def deliveries(campaign_id: str):
    with SessionLocal() as db:
        _campaign(db, campaign_id)
        return [dict(id=x.id, status=x.status, format=x.format, period_start=utc(x.period_start).isoformat(), period_end=utc(x.period_end).isoformat(), created_at=utc(x.created_at).isoformat(), attempts=x.attempts, error_code=x.error_code) for x in db.scalars(select(AdReportDelivery).where(AdReportDelivery.campaign_id == campaign_id).order_by(AdReportDelivery.created_at.desc()).limit(200)).all()]
