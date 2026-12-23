"""Player API for opt-in and contextual advertising."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, FiniteFloat

from app import rewarded_ads_service as ads
from app import rewarded_ads_policy as policy
from app.db import SessionLocal
from app.rate_limit import limiter

router = APIRouter(prefix='/api/v1/ads', tags=['rewarded-ads'])
Placement = Literal['earn_root', 'entry', 'mission']


def get_current_player_id(request: Request) -> str:
    from app.main import get_current_player_id as resolve_player

    return resolve_player(request)


def _earn_enabled():
    with SessionLocal() as db:
        return policy.earn_enabled(ads.get_reward_pool(db))


def _allow_credits():
    with SessionLocal() as db:
        return policy.earn_credits_enabled(ads.get_reward_pool(db))


def _run(action, **kwargs):
    try:
        with SessionLocal.begin() as db:
            return action(db, **kwargs)
    except ads.AdsError as error:
        raise HTTPException(status_code=error.status, detail=str(error)) from error


class BreakPayload(BaseModel):
    placement: Placement
    event_id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9:_-]+$')


class OfferPayload(BreakPayload):
    language: Literal['ru', 'en', 'zh']


class CampaignPayload(BreakPayload):
    campaign_id: str = Field(min_length=1, max_length=64)


class ProgressPayload(BaseModel):
    visible: bool
    playing: bool = False
    position_seconds: FiniteFloat | None = Field(default=None, ge=0, le=86400)
    ended: bool = False


def _require_earn(placement):
    if placement != 'earn_root' or not _earn_enabled():
        raise HTTPException(status_code=404, detail='Эта площадка рекламы отключена')


@router.get('/availability')
@limiter.limit('30/minute')
def availability(request: Request, player_id: str = Depends(get_current_player_id)):
    # Entry/mission require server-side enforcement in the gameplay transaction.
    return {'earn_root': _earn_enabled(), 'entry': policy.enabled('entry'), 'mission': policy.enabled('mission')}


@router.post('/offers')
@limiter.limit('30/minute')
def offer(request: Request, payload: OfferPayload, player_id: str = Depends(get_current_player_id)):
    if payload.placement != 'earn_root' and policy.enabled(payload.placement):
        from app import rewarded_ads_context as context
        return _run(context.offer_for_break, player_id=player_id, placement=payload.placement,
                    break_id=payload.event_id, allow_credits=policy.allow_credits())
    if payload.placement != 'earn_root' or not _earn_enabled():
        return {'event_id': payload.event_id, 'offer': None, 'session': None}
    return _run(ads.offer, player_id=player_id, allow_credits=_allow_credits(), **payload.model_dump())


@router.post('/skip')
@limiter.limit('30/minute')
def skip(request: Request, payload: CampaignPayload, player_id: str = Depends(get_current_player_id)):
    if payload.placement != 'earn_root' and policy.enabled(payload.placement):
        from app import rewarded_ads_context as context
        _run(context.skip_for_break, player_id=player_id, placement=payload.placement,
             break_id=payload.event_id, campaign_id=payload.campaign_id, allow_credits=policy.allow_credits())
        return {'skipped': True}
    _require_earn(payload.placement)
    _run(ads.skip, player_id=player_id, **payload.model_dump())
    return {'skipped': True}


@router.post('/sessions')
@limiter.limit('20/minute')
def start(request: Request, payload: CampaignPayload, player_id: str = Depends(get_current_player_id)):
    if payload.placement != 'earn_root' and policy.enabled(payload.placement):
        from app import rewarded_ads_context as context
        return _run(context.start_for_break, player_id=player_id, placement=payload.placement,
                    break_id=payload.event_id, campaign_id=payload.campaign_id, allow_credits=policy.allow_credits())
    _require_earn(payload.placement)
    return _run(lambda db: ads.serialize_session(ads.start(db, player_id=player_id,
        enforce_earn_controls=True, **payload.model_dump())))


@router.post('/sessions/{id}/progress')
@limiter.limit('90/minute')
def progress(request: Request, id: str, payload: ProgressPayload, player_id: str = Depends(get_current_player_id)):
    return _run(lambda db: ads.serialize_session(ads.progress(db, player_id=player_id,
        ad_session_id=id, **payload.model_dump())))


@router.post('/sessions/{id}/click')
@limiter.limit('20/minute')
def click(request: Request, id: str, player_id: str = Depends(get_current_player_id)):
    return {'url': _run(ads.click, player_id=player_id, ad_session_id=id)}


@router.post('/sessions/{id}/complete')
@limiter.limit('20/minute')
def complete(request: Request, id: str, player_id: str = Depends(get_current_player_id)):
    return _run(lambda db: ads.serialize_session(ads.complete(db, player_id=player_id,
        ad_session_id=id, enforce_earn_controls=True, allow_credits=policy.allow_credits())))


@router.post('/sessions/{id}/cancel')
@limiter.limit('20/minute')
def cancel(request: Request, id: str, player_id: str = Depends(get_current_player_id)):
    return _run(lambda db: ads.serialize_session(ads.cancel(db, player_id=player_id, ad_session_id=id)))
