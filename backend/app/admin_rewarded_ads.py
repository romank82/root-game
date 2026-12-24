"""Administration for direct rewarded campaigns. No wallet side effects."""
from __future__ import annotations
from datetime import datetime, timezone
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import uuid4
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictStr, StringConstraints, field_validator, model_validator
from sqlalchemy import and_, case, distinct, exists, func, or_, select
from app.admin_access import DIRECT_EXECUTION_MODE, get_admin_user, get_permission_execution_mode, require_permission
from app.admin_audit import write_admin_audit
from app.db import SessionLocal
from app.models import AdminUser
from app.rewarded_ads_media import validate_media_url
from app.rewarded_ads_models import AdBudgetChange, AdCampaign, AdSession, Advertiser
from app.rewarded_ads_service import get_reward_pool, reserved_amount, reward_pool_totals
from app import rewarded_ads_policy as policy
router = APIRouter(prefix='/api/v1/admin/ads', tags=['admin-ads'])
READ, MANAGE, BUDGET, REPORTS = ('ads.read', 'ads.manage', 'ads.budget', 'ads.reports')
MAX_NANO = 2 ** 63 - 1
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Nano = Annotated[StrictStr, StringConstraints(pattern='^(0|[1-9][0-9]{0,18})$')]
Limit = Annotated[int, Field(strict=True, ge=1, le=2147483647)]
Placement = Literal['earn_root', 'entry', 'mission']
ISO_COUNTRIES = frozenset('AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW'.split())

class Input(BaseModel):
    model_config = ConfigDict(extra='forbid')

class AdvertiserPayload(Input):
    name: Name
    contact_name: Name | None = None
    telegram_contact: Name | None = None

class CampaignPayload(Input):
    advertiser_id: Annotated[str, StringConstraints(min_length=1, max_length=64)]
    name: Name
    starts_at: AwareDatetime
    ends_at: AwareDatetime
    language: Literal['ru', 'en', 'zh']
    placements: Annotated[list[Placement], Field(min_length=1, max_length=3)]
    countries: Annotated[list[str], Field(min_length=1, max_length=len(ISO_COUNTRIES))] | None = None
    required: bool = Field(strict=True, default=False)
    media_type: Literal['image', 'video']
    media_url: Annotated[str, StringConstraints(min_length=1, max_length=2048)]
    click_url: Annotated[str, StringConstraints(min_length=1, max_length=2048)] | None = None
    completion_mode: Literal['view', 'click', 'view_and_click'] = 'view'
    view_seconds: int = Field(strict=True, ge=0, le=600)
    reward_nano: Nano
    price_nano: Nano = '0'
    payment_received: bool = Field(strict=True, default=False)
    player_limit: Limit | None = None
    period_limit: Limit | None = None
    period_seconds: Limit | None = None
    campaign_limit: Limit | None = None
    cooldown_seconds: int = Field(strict=True, ge=0, le=2147483647, default=0)

    @field_validator('reward_nano', 'price_nano')
    @classmethod
    def nano(cls, v):
        if int(v) > MAX_NANO:
            raise ValueError('Сумма превышает предел nanoROOT')
        return v

    @field_validator('click_url')
    @classmethod
    def click(cls, v):
        if v is None:
            return None
        if any((ord(ch) < 33 or ord(ch) == 127 or ch == chr(92) for ch in v)):
            raise ValueError('Недопустимая ссылка')
        u = urlsplit(v)
        if u.scheme != 'https' or not u.hostname or u.username is not None or (u.password is not None) or (u.port not in (None, 443)):
            raise ValueError('Требуется HTTPS-ссылка без учётных данных')
        return v

    @model_validator(mode='after')
    def valid(self):
        if self.starts_at >= self.ends_at:
            raise ValueError('Окончание должно быть позже начала')
        if len(set(self.placements)) != len(self.placements):
            raise ValueError('Укажите уникальные площадки')
        if self.countries is not None:
            if len(set(self.countries)) != len(self.countries):
                raise ValueError('Укажите страны без повторов')
            invalid = sorted(set(self.countries) - ISO_COUNTRIES)
            if invalid:
                raise ValueError('Неизвестные коды стран ISO (нужны двухбуквенные коды верхним регистром): ' + ', '.join(invalid))
        if self.required and all((p == 'earn_root' for p in self.placements)):
            raise ValueError('Заработать ROOT всегда добровольный')
        if self.completion_mode != 'view' and self.click_url is None:
            raise ValueError('Для условия перехода необходима ссылка')
        if (self.view_seconds == 0) != (self.completion_mode == 'click'):
            raise ValueError('Для просмотра укажите 1–600 секунд; только переход — 0')
        if (self.period_limit is None) != (self.period_seconds is None):
            raise ValueError('Квота и период задаются вместе')
        if not any([self.player_limit, self.period_limit, self.campaign_limit, self.cooldown_seconds]):
            raise ValueError('Неограниченные повторения требуют интервала')
        return self

class StatusPayload(Input):
    action: Literal['publish', 'pause', 'complete', 'archive', 'restore']

class BudgetPayload(Input):
    budget_nano: Nano

    @field_validator('budget_nano')
    @classmethod
    def nano(cls, v):
        if int(v) > MAX_NANO:
            raise ValueError('Сумма превышает предел nanoROOT')
        return v

def _now():
    return datetime.now(timezone.utc)

def _aware(dt):
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)

def _id(p):
    return f'{p}-{uuid4().hex}'

def _row(db, model, row_id, lock=False):
    q = select(model).where(model.id == row_id)
    row = db.scalar(q.with_for_update() if lock else q)
    if row is None:
        raise HTTPException(404, 'Запись не найдена')
    return row

def _fields(row, keys):
    out = {}
    for k in keys:
        v = getattr(row, k)
        out[k] = _aware(v).isoformat() if isinstance(v, datetime) else str(v) if k.endswith('_nano') else v
    return out

def _advertiser(row):
    return _fields(row, ['id', *AdvertiserPayload.model_fields, 'created_at', 'updated_at'])

def _display_status(row, now, held):
    if row.status not in ('active', 'scheduled', 'paused'):
        return row.status
    if now >= _aware(row.ends_at):
        return 'completed'
    if row.status == 'paused':
        return 'paused'
    if now < _aware(row.starts_at):
        return 'scheduled'
    if row.reward_nano > row.budget_nano - row.spent_nano:
        return 'budget_exhausted'
    if row.reward_nano > row.budget_nano - row.spent_nano - held:
        return 'budget_reserved'
    return 'active'

def _campaign(row, now, held=0, advertiser=None):
    data = {**_fields(row, ['id', *CampaignPayload.model_fields, 'status', 'budget_nano', 'spent_nano', 'price_currency', 'created_at', 'updated_at']), 'display_status': _display_status(row, now, held), 'reserved_nano': str(held), 'available_nano': str(row.budget_nano - row.spent_nano - held)}
    if advertiser is not None:
        data['advertiser_name'] = advertiser.name
        data['advertiser_telegram_contact'] = advertiser.telegram_contact
    return data

def _audit(db, admin, request, entity, row_id, action, permission, before=None, after=None):
    hidden = {'media_url', 'click_url', 'contact_name', 'telegram_contact', 'name'}
    write_admin_audit(db, actor=admin, request=request, action=f'{entity}.{action}', entity_type=entity, entity_id=row_id, permission_code=permission, before={k: v for k, v in (before or {}).items() if k not in hidden}, after={k: v for k, v in (after or {}).items() if k not in hidden})

def _allow_budget(admin):
    if get_permission_execution_mode(admin, BUDGET) != DIRECT_EXECUTION_MODE:
        raise HTTPException(403, 'Необходимо право управления рекламным бюджетом')

def _pool_response(pool, spent, held):
    return dict(budget_nano=str(pool.budget_nano), spent_nano=str(spent),
                reserved_nano=str(held), available_nano=str(max(0, pool.budget_nano - spent - held)),
                earn_enabled=policy.earn_enabled(pool), credits_enabled=policy.earn_credits_enabled(pool),
                entry_enabled=policy.enabled('entry', pool), mission_enabled=policy.enabled('mission', pool))


@router.get('/pool')
def read_pool(_=Depends(require_permission(READ))):
    with SessionLocal() as db:
        pool = get_reward_pool(db)
        if pool is None:
            raise HTTPException(503, 'Общий пул рекламных наград не настроен')
        return _pool_response(pool, *reward_pool_totals(db, _now()))


@router.patch('/pool')
def change_pool(payload: BudgetPayload, request: Request, admin=Depends(require_permission(BUDGET))):
    with SessionLocal.begin() as db:
        pool = get_reward_pool(db, lock=True)
        if pool is None:
            raise HTTPException(503, 'Общий пул рекламных наград не настроен')
        spent, held = reward_pool_totals(db, _now())
        new_budget = int(payload.budget_nano)
        if new_budget < spent + held:
            raise HTTPException(409, 'Лимит пула меньше уже начисленных и зарезервированных наград')
        if new_budget != pool.budget_nano:
            before = {'budget_nano': str(pool.budget_nano)}
            pool.budget_nano = new_budget
            _audit(db, admin, request, 'ad_reward_pool', '1', 'budget', BUDGET,
                   before, {'budget_nano': str(new_budget)})
        return _pool_response(pool, spent, held)


class ControlsPayload(Input):
    earn_enabled: bool = Field(default=False, strict=True)
    credits_enabled: bool = Field(default=False, strict=True)
    entry_enabled: bool = Field(default=False, strict=True)
    mission_enabled: bool = Field(default=False, strict=True)


@router.patch('/controls')
def change_controls(payload: ControlsPayload, request: Request, admin=Depends(require_permission(BUDGET))):
    from app.config import settings

    updates = payload.model_dump(exclude_unset=True)
    if not updates:
        raise HTTPException(422, 'Не указаны настройки для изменения')
    with SessionLocal.begin() as db:
        pool = get_reward_pool(db, lock=True)
        if pool is None:
            raise HTTPException(503, 'Общий пул рекламных наград не настроен')
        spent, held = reward_pool_totals(db, _now())
        if updates.get('credits_enabled') is True:
            from os import getenv

            if getenv('REWARDED_ADS_CREDITS_EMERGENCY_STOP') == '1':
                raise HTTPException(409, 'Действует аварийная блокировка начислений на сервере')
            if settings.app_env not in {'test', 'production'}:
                raise HTTPException(409, 'Начисления недоступны в этом окружении')
            if pool.budget_nano <= spent + held:
                raise HTTPException(409, 'Сначала задайте положительный доступный остаток общего пула')
        before = _pool_response(pool, spent, held)
        for name, value in updates.items():
            setattr(pool, name, value)
        after = _pool_response(pool, spent, held)
        _audit(db, admin, request, 'ad_reward_pool', '1', 'controls', BUDGET,
               {name: before[name] for name in updates},
               {name: {'requested': value, 'effective': after[name]} for name, value in updates.items()})
        return after


@router.get('/access')
def access(admin: AdminUser=Depends(get_admin_user)):
    from app.ad_report_delivery import delivery_available

    return {
        **{code.split('.')[1]: get_permission_execution_mode(admin, code) == DIRECT_EXECUTION_MODE for code in (READ, MANAGE, BUDGET, REPORTS)},
        'report_delivery': delivery_available(),
    }

def _media(url, kind):
    try:
        validate_media_url(url, kind)
    except ValueError as e:
        raise HTTPException(422, str(e)) from e


def _search_term(q: str) -> str:
    return q.strip().lower()


def _campaign_conditions(q: str, status: str | None, archived: bool, now: datetime):
    conditions = [AdCampaign.status == 'archived' if archived else AdCampaign.status != 'archived']
    if q.strip():
        term = _search_term(q)
        conditions.append(or_(
            func.lower(AdCampaign.name).contains(term, autoescape=True),
            func.lower(AdCampaign.id).contains(term, autoescape=True),
            func.lower(Advertiser.name).contains(term, autoescape=True),
        ))
    if status:
        if status == 'draft':
            conditions.append(AdCampaign.status == 'draft')
        elif status == 'scheduled':
            conditions.append(and_(AdCampaign.status.in_(('scheduled', 'active')), AdCampaign.starts_at > now, AdCampaign.ends_at > now))
        elif status == 'active':
            conditions.append(and_(AdCampaign.status.in_(('scheduled', 'active')), AdCampaign.starts_at <= now, AdCampaign.ends_at > now))
        elif status == 'paused':
            conditions.append(and_(AdCampaign.status == 'paused', AdCampaign.ends_at > now))
        elif status == 'completed':
            conditions.append(or_(
                AdCampaign.status == 'completed',
                and_(AdCampaign.status.in_(('scheduled', 'active', 'paused')), AdCampaign.ends_at <= now),
            ))
        else:
            raise HTTPException(422, 'Неизвестный фильтр статуса')
    return conditions


def _advertiser_conditions(q: str):
    any_campaign = exists(select(AdCampaign.id).where(AdCampaign.advertiser_id == Advertiser.id))
    live_campaign = exists(select(AdCampaign.id).where(
        AdCampaign.advertiser_id == Advertiser.id, AdCampaign.status != 'archived'))
    conditions = [or_(~any_campaign, live_campaign)]
    if q.strip():
        term = _search_term(q)
        conditions.append(or_(
            func.lower(Advertiser.name).contains(term, autoescape=True),
            func.lower(Advertiser.id).contains(term, autoescape=True),
            func.lower(Advertiser.contact_name).contains(term, autoescape=True),
            func.lower(Advertiser.telegram_contact).contains(term, autoescape=True),
        ))
    return conditions


def _held_amounts(db, ids, now):
    if not ids:
        return {}
    return dict(db.execute(select(AdSession.campaign_id, func.sum(AdSession.reward_nano)).where(
        AdSession.campaign_id.in_(ids), AdSession.status == 'reserved', AdSession.expires_at > now,
    ).group_by(AdSession.campaign_id)).all())


@router.get('/countries')
def countries(_: AdminUser=Depends(require_permission(READ))):
    return {'items': sorted(ISO_COUNTRIES)}


@router.get('/placements')
def placements(_: AdminUser=Depends(require_permission(READ))):
    # earn_root is configurable regardless of its runtime switch; entry/mission
    # follow the administrator-controlled switches in the reward pool.
    with SessionLocal() as db:
        pool = get_reward_pool(db)
    return {'earn_root': True, 'entry': policy.enabled('entry', pool), 'mission': policy.enabled('mission', pool)}


@router.get('/advertisers')
def advertisers(q: str = Query('', max_length=200), limit: int = Query(25, ge=1, le=100),
                offset: int = Query(0, ge=0), _: AdminUser=Depends(require_permission(READ))):
    with SessionLocal() as db:
        conditions = _advertiser_conditions(q)
        total = db.scalar(select(func.count(Advertiser.id)).where(*conditions)) or 0
        rows = db.scalars(select(Advertiser).where(*conditions).order_by(Advertiser.name, Advertiser.id)
                          .limit(limit).offset(offset)).all()
        return {'items': [_advertiser(x) for x in rows], 'total': total, 'limit': limit, 'offset': offset}

@router.post('/advertisers', status_code=201)
def create_advertiser(payload: AdvertiserPayload, request: Request, admin=Depends(require_permission(MANAGE))):
    with SessionLocal.begin() as db:
        x = Advertiser(id=_id('adv'), **payload.model_dump())
        db.add(x)
        db.flush()
        r = _advertiser(x)
        _audit(db, admin, request, 'advertiser', x.id, 'create', MANAGE, after=r)
        return r

@router.put('/advertisers/{row_id}')
def update_advertiser(row_id: str, payload: AdvertiserPayload, request: Request, admin=Depends(require_permission(MANAGE))):
    with SessionLocal.begin() as db:
        x = _row(db, Advertiser, row_id, True)
        b = _advertiser(x)
        for k, v in payload.model_dump().items():
            setattr(x, k, v)
        db.flush()
        r = _advertiser(x)
        _audit(db, admin, request, 'advertiser', x.id, 'update', MANAGE, b, r)
        return r

@router.get('/campaigns')
def campaigns(q: str = Query('', max_length=200), status: str | None = Query(None, max_length=20),
              archived: bool = False, limit: int = Query(25, ge=1, le=100),
              offset: int = Query(0, ge=0), _: AdminUser=Depends(require_permission(READ))):
    with SessionLocal() as db:
        now = _now()
        conditions = _campaign_conditions(q, status, archived, now)
        joined = select(AdCampaign, Advertiser).join(Advertiser, AdCampaign.advertiser_id == Advertiser.id).where(*conditions)
        total = db.scalar(select(func.count(AdCampaign.id)).join(Advertiser, AdCampaign.advertiser_id == Advertiser.id).where(*conditions)) or 0
        rows = db.execute(joined.order_by(AdCampaign.created_at.desc(), AdCampaign.id).limit(limit).offset(offset)).all()
        held = _held_amounts(db, [row.id for row, _ in rows], now)
        return {'items': [_campaign(row, now, held.get(row.id, 0), adv) for row, adv in rows],
                'total': total, 'limit': limit, 'offset': offset}


@router.get('/campaigns/options')
def campaign_options(q: str = Query('', max_length=200), _: AdminUser=Depends(require_permission(READ))):
    with SessionLocal() as db:
        now = _now()
        conditions = _campaign_conditions(q, None, False, now)
        rows = db.execute(select(AdCampaign, Advertiser).join(Advertiser, AdCampaign.advertiser_id == Advertiser.id)
                          .where(*conditions).order_by(AdCampaign.created_at.desc(), AdCampaign.id)).all()
        held = _held_amounts(db, [row.id for row, _ in rows], now)
        return {'items': [{
            'id': row.id, 'name': row.name, 'advertiser_id': row.advertiser_id,
            'advertiser_name': adv.name, 'advertiser_telegram_contact': adv.telegram_contact,
            'status': row.status, 'display_status': _display_status(row, now, held.get(row.id, 0)),
            'starts_at': _aware(row.starts_at).isoformat(), 'ends_at': _aware(row.ends_at).isoformat(),
            'language': row.language,
        } for row, adv in rows]}

@router.get('/campaigns/{row_id}')
def campaign(row_id: str, _: AdminUser=Depends(require_permission(READ))):
    with SessionLocal() as db:
        x = _row(db, AdCampaign, row_id)
        adv = db.get(Advertiser, x.advertiser_id)
        now = _now()
        held = reserved_amount(db, x.id, now)
        return _campaign(x, now, held, adv)


@router.post('/campaigns', status_code=201)
def create_campaign(payload: CampaignPayload, request: Request, admin=Depends(require_permission(MANAGE))):
    if int(payload.reward_nano) or int(payload.price_nano) or payload.payment_received:
        _allow_budget(admin)
    _media(payload.media_url, payload.media_type)
    v = payload.model_dump()
    v.update(reward_nano=int(payload.reward_nano), price_nano=int(payload.price_nano), budget_nano=0, spent_nano=0, status='draft')
    with SessionLocal.begin() as db:
        adv = _row(db, Advertiser, payload.advertiser_id)
        x = AdCampaign(id=_id('ad'), **v)
        db.add(x)
        db.flush()
        r = _campaign(x, _now(), advertiser=adv)
        _audit(db, admin, request, 'ad_campaign', x.id, 'create', MANAGE, after=r)
        return r

@router.put('/campaigns/{row_id}')
def update_campaign(row_id: str, payload: CampaignPayload, request: Request, admin=Depends(require_permission(MANAGE))):
    _media(payload.media_url, payload.media_type)
    v = payload.model_dump()
    v.update(reward_nano=int(payload.reward_nano), price_nano=int(payload.price_nano))
    with SessionLocal.begin() as db:
        x = _row(db, AdCampaign, row_id, True)
        now = _now()
        if x.status not in ('draft', 'paused'):
            raise HTTPException(409, 'Сначала приостановите кампанию')
        if x.status != 'draft' and now >= _aware(x.ends_at):
            raise HTTPException(409, 'Кампания завершена; создайте новую')
        if any((getattr(x, k) != v[k] for k in ('reward_nano', 'price_nano', 'payment_received'))):
            _allow_budget(admin)
        history = db.scalar(select(AdSession.id).where(AdSession.campaign_id == row_id).limit(1))
        if history is not None and x.advertiser_id != payload.advertiser_id:
            raise HTTPException(409, 'После первого просмотра нельзя менять рекламодателя')
        # A campaign restored from the archive is a draft with history. Let the
        # admin give it a new schedule (and therefore a new quota period), while
        # paused campaigns keep their original start boundary.
        if history is not None and x.status != 'draft' and _aware(x.starts_at) != payload.starts_at:
            raise HTTPException(409, 'После первого просмотра нельзя менять начало')
        if payload.campaign_limit is not None:
            occupied = db.scalar(select(func.count()).select_from(AdSession).where(AdSession.campaign_id == row_id, (AdSession.status == 'completed') | (AdSession.status == 'reserved') & (AdSession.expires_at > now))) or 0
            if occupied > payload.campaign_limit:
                raise HTTPException(409, 'Квота меньше числа завершений и резервов')
        adv = _row(db, Advertiser, payload.advertiser_id)
        held = reserved_amount(db, x.id, now)
        b = _campaign(x, now, held, adv)
        for k, val in v.items():
            setattr(x, k, val)
        db.flush()
        r = _campaign(x, now, held, adv)
        _audit(db, admin, request, 'ad_campaign', x.id, 'update', MANAGE, b, r)
        return r

@router.patch('/campaigns/{row_id}/budget')
def budget(row_id: str, payload: BudgetPayload, request: Request, admin=Depends(require_permission(BUDGET))):
    with SessionLocal.begin() as db:
        x = _row(db, AdCampaign, row_id, True)
        now = _now()
        held = reserved_amount(db, x.id, now)
        new = int(payload.budget_nano)
        if new < x.spent_nano + held:
            raise HTTPException(409, 'Бюджет меньше начислений и резервов')
        if x.status in ('completed', 'archived') or (x.status != 'draft' and now >= _aware(x.ends_at)):
            raise HTTPException(409, 'Кампания завершена')
        adv = db.get(Advertiser, x.advertiser_id)
        before = _campaign(x, now, held, adv)
        if new == x.budget_nano:
            return before
        db.add(AdBudgetChange(id=_id('ad-budget'), campaign_id=x.id, actor_id=admin.id, old_budget_nano=x.budget_nano, new_budget_nano=new))
        x.budget_nano = new
        db.flush()
        result = _campaign(x, now, held, adv)
        _audit(db, admin, request, 'ad_campaign', x.id, 'budget', BUDGET, before, result)
        return result

@router.get('/campaigns/{row_id}/budget-history')
def budget_history(row_id: str, offset: Annotated[int, Query(ge=0)]=0, _: AdminUser=Depends(require_permission(READ))):
    with SessionLocal() as db:
        _row(db, AdCampaign, row_id)
        return [_fields(x, ('id', 'actor_id', 'old_budget_nano', 'new_budget_nano', 'created_at')) for x in db.scalars(select(AdBudgetChange).where(AdBudgetChange.campaign_id == row_id).order_by(AdBudgetChange.created_at.desc(), AdBudgetChange.id).offset(offset).limit(100))]

@router.post('/campaigns/{row_id}/status')
def status(row_id: str, payload: StatusPayload, request: Request, admin=Depends(require_permission(MANAGE))):
    with SessionLocal.begin() as db:
        x = _row(db, AdCampaign, row_id, True)
        now = _now()
        held = reserved_amount(db, x.id, now)
        adv = db.get(Advertiser, x.advertiser_id)
        before = _campaign(x, now, held, adv)
        if payload.action == 'publish' and x.status in ('draft', 'paused'):
            if now >= _aware(x.ends_at):
                raise HTTPException(409, 'Кампания уже завершилась по расписанию. Измените дату окончания и сохраните условия')
            if x.reward_nano > x.budget_nano - x.spent_nano - held:
                raise HTTPException(409, 'Недостаточно бюджета для первого показа. Увеличьте бюджет кампании')
            _media(x.media_url, x.media_type)
            x.status = 'scheduled' if now < _aware(x.starts_at) else 'active'
        elif payload.action == 'pause' and x.status in ('scheduled', 'active'):
            x.status = 'paused'
        elif payload.action == 'complete' and x.status in ('scheduled', 'active', 'paused'):
            x.status = 'completed'
            # Persist early closure in the effective end so archiving does not
            # move the reporting boundary. The prior schedule remains in audit.
            if _aware(x.starts_at) < now < _aware(x.ends_at):
                x.ends_at = now
        elif payload.action == 'archive' and (x.status in ('draft', 'completed') or (x.status in ('scheduled', 'active', 'paused') and now >= _aware(x.ends_at))):
            if held:
                raise HTTPException(409, 'Нельзя архивировать кампанию, пока есть активные просмотры. Дождитесь их завершения.')
            x.status = 'archived'
        elif payload.action == 'restore' and x.status == 'archived':
            x.status = 'draft'
        else:
            raise HTTPException(409, 'Переход статуса недоступен')
        db.flush()
        result = _campaign(x, now, held, adv)
        _audit(db, admin, request, 'ad_campaign', x.id, 'status.' + payload.action, MANAGE, before, result)
        return result

@router.get('/campaigns/{row_id}/stats')
def stats(row_id: str, _: AdminUser=Depends(require_permission(READ))):
    with SessionLocal() as db:
        x = _row(db, AdCampaign, row_id)
        completed = AdSession.status == 'completed'
        r = db.execute(select(func.count(AdSession.impression_at), func.count(distinct(case((AdSession.impression_at.is_not(None), AdSession.player_id)))), func.count(case((completed, 1))), func.count(AdSession.clicked_at)).where(AdSession.campaign_id == row_id)).one()
        return {'impressions': r[0], 'unique_viewers': r[1], 'completed': r[2], 'clicks': r[3], 'spent_nano': str(x.spent_nano), 'reserved_nano': str(reserved_amount(db, x.id, _now()))}
