"""Player API for opt-in and contextual advertising."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, FiniteFloat
from slowapi.util import get_remote_address

from app import rewarded_ads_service as ads
from app import rewarded_ads_policy as policy
from app.db import SessionLocal
from app.rate_limit import limiter
from app.rewarded_ads_media import MEDIA_PREFIX, serve_managed_media

router = APIRouter(prefix='/api/v1/ads', tags=['rewarded-ads'])
Placement = Literal['earn_root', 'entry', 'mission']


def get_current_player_id(request: Request) -> str:
    from app.main import get_current_player_id as resolve_player

    return resolve_player(request)


def _earn_enabled():
    with SessionLocal() as db:
        return policy.earn_enabled(ads.get_reward_pool(db))


def _placement_enabled(placement):
    with SessionLocal() as db:
        return policy.enabled(placement, ads.get_reward_pool(db))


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


def _ads_rate_key(request: Request) -> str:
    # Player heartbeats run every 1.8s. Keying them by IP would throttle
    # unrelated players behind carrier NAT or a shared proxy.
    try:
        from app.config import settings
        from app.telegram_auth import verify_session_token

        player_id = verify_session_token(
            session_token=request.cookies.get('chimera_session', ''),
            session_secret=settings.game_session_secret,
        )
        return f'player:{player_id}'
    except Exception:
        return f'ip:{get_remote_address(request)}'


def _require_earn(placement):
    if placement != 'earn_root' or not _earn_enabled():
        raise HTTPException(status_code=404, detail='Эта площадка рекламы отключена')


def _playable_offer(result):
    """Old clients use offer.media_url; external creatives go through us too."""
    offer = result.get('offer') if isinstance(result, dict) else None
    if not offer:
        return result
    media = offer.get('media_url') or ''
    if media.startswith(MEDIA_PREFIX):
        return result
    return {**result, 'offer': {**offer, 'media_url': f'/api/v1/ads/media-proxy/{offer["campaign_id"]}'}}


@router.get('/availability')
@limiter.limit('30/minute', key_func=_ads_rate_key)
def availability(request: Request, player_id: str = Depends(get_current_player_id)):
    # Entry/mission require server-side enforcement in the gameplay transaction.
    return {'earn_root': _earn_enabled(), 'entry': _placement_enabled('entry'), 'mission': _placement_enabled('mission')}


@router.post('/offers')
@limiter.limit('30/minute', key_func=_ads_rate_key)
def offer(request: Request, payload: OfferPayload, player_id: str = Depends(get_current_player_id)):
    if payload.placement != 'earn_root' and _placement_enabled(payload.placement):
        from app import rewarded_ads_context as context
        return _playable_offer(_run(context.offer_for_break, player_id=player_id, placement=payload.placement,
                    break_id=payload.event_id, allow_credits=policy.allow_credits()))
    if payload.placement != 'earn_root' or not _earn_enabled():
        return {'event_id': payload.event_id, 'offer': None, 'session': None}
    return _playable_offer(_run(ads.offer, player_id=player_id, allow_credits=_allow_credits(), **payload.model_dump()))


@router.post('/skip')
@limiter.limit('30/minute', key_func=_ads_rate_key)
def skip(request: Request, payload: CampaignPayload, player_id: str = Depends(get_current_player_id)):
    if payload.placement != 'earn_root' and _placement_enabled(payload.placement):
        from app import rewarded_ads_context as context
        _run(context.skip_for_break, player_id=player_id, placement=payload.placement,
             break_id=payload.event_id, campaign_id=payload.campaign_id, allow_credits=policy.allow_credits())
        return {'skipped': True}
    _require_earn(payload.placement)
    _run(ads.skip, player_id=player_id, **payload.model_dump())
    return {'skipped': True}


@router.post('/sessions')
@limiter.limit('20/minute', key_func=_ads_rate_key)
def start(request: Request, payload: CampaignPayload, player_id: str = Depends(get_current_player_id)):
    if payload.placement != 'earn_root' and _placement_enabled(payload.placement):
        from app import rewarded_ads_context as context
        return _run(context.start_for_break, player_id=player_id, placement=payload.placement,
                    break_id=payload.event_id, campaign_id=payload.campaign_id, allow_credits=policy.allow_credits())
    _require_earn(payload.placement)
    return _run(lambda db: ads.serialize_session(ads.start(db, player_id=player_id,
        enforce_earn_controls=True, **payload.model_dump())))


@router.post('/sessions/{id}/progress')
@limiter.limit('90/minute', key_func=_ads_rate_key)
def progress(request: Request, id: str, payload: ProgressPayload, player_id: str = Depends(get_current_player_id)):
    return _run(lambda db: ads.serialize_session(ads.progress(db, player_id=player_id,
        ad_session_id=id, **payload.model_dump())))


@router.get('/media-proxy/{campaign_id}')
def media_proxy(request: Request, campaign_id: str, player_id: str = Depends(get_current_player_id)):
    from app.rewarded_ads_media import validate_media_url
    from app.rewarded_ads_models import AdCampaign

    with SessionLocal.begin() as db:
        campaign = db.get(AdCampaign, campaign_id)
        if campaign is None:
            raise HTTPException(404, 'Материал рекламы недоступен')
        try:
            validate_media_url(campaign.media_url, campaign.media_type)
        except ValueError as error:
            raise HTTPException(404, 'Материал рекламы недоступен') from error
        ads.mark_offer_media_loaded(db, player_id=player_id, campaign_id=campaign_id)
        url = campaign.media_url
    return RedirectResponse(url, status_code=302, headers={'Cache-Control': 'no-store'})

@router.get('/sessions/{id}/media')
def session_media(request: Request, id: str, player_id: str = Depends(get_current_player_id)):
    try:
        with SessionLocal.begin() as db:
            url = ads.mark_media_loaded(db, player_id=player_id, ad_session_id=id)
    except ads.AdsError as error:
        raise HTTPException(error.status, str(error)) from error
    if url.startswith(MEDIA_PREFIX):
        return serve_managed_media(url.removeprefix(MEDIA_PREFIX))
    return RedirectResponse(url, status_code=302, headers={'Cache-Control': 'no-store'})

@router.post('/sessions/{id}/click')
@limiter.limit('20/minute', key_func=_ads_rate_key)
def click(request: Request, id: str, player_id: str = Depends(get_current_player_id)):
    return {'url': _run(ads.click, player_id=player_id, ad_session_id=id)}


@router.post('/sessions/{id}/complete')
@limiter.limit('20/minute', key_func=_ads_rate_key)
def complete(request: Request, id: str, player_id: str = Depends(get_current_player_id)):
    return _run(lambda db: ads.serialize_session(ads.complete(db, player_id=player_id,
        ad_session_id=id, enforce_earn_controls=True, allow_credits=policy.allow_credits())))


@router.post('/sessions/{id}/cancel')
@limiter.limit('20/minute', key_func=_ads_rate_key)
def cancel(request: Request, id: str, player_id: str = Depends(get_current_player_id)):
    return _run(lambda db: ads.serialize_session(ads.cancel(db, player_id=player_id, ad_session_id=id)))
