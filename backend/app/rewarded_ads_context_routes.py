"""Prepare contextual breaks without accepting a mission or changing authentication."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from app import rewarded_ads_policy as policy
from app import rewarded_ads_context as context
from app.db import SessionLocal
from app.models import Mission, PlayerMission
from app.rate_limit import limiter
from app.rewarded_ads_routes import get_current_player_id
from app.rewarded_ads_service import AdsError, get_reward_pool

router = APIRouter(prefix='/api/v1/ads', tags=['contextual-ads'])


def _placement_enabled(placement: str) -> bool:
    with SessionLocal() as db:
        return policy.enabled(placement, get_reward_pool(db))


class PrepareRequest(BaseModel):
    language: Literal['ru', 'en', 'zh']
    action_id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9:_-]+$')


class AdmitRequest(BaseModel):
    action_id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9:_-]+$')
    break_id: str = Field(min_length=1, max_length=64, pattern=r'^[A-Za-z0-9:_-]+$')


@router.post('/{placement}/prepare')
@limiter.limit('20/minute')
def prepare(request: Request, placement: Literal['entry','mission'], body: PrepareRequest,
            player_id: str = Depends(get_current_player_id)):
    if not _placement_enabled(placement):
        return {'break_id': None}
    try:
        with SessionLocal.begin() as db:
            action_key = body.action_id
            if placement == 'mission':
                context.lock_player(db, player_id)
                mission = db.get(Mission, body.action_id)
                if mission is None or mission.status != 'published' or not policy.supports_mission(mission):
                    return {'break_id': None}
                progress = db.scalar(select(PlayerMission).where(PlayerMission.player_id == player_id, PlayerMission.mission_id == mission.id))
                # Ad preflight does not mutate progress. The ordinary accept path
                # still revalidates availability, location, cooldown and balance.
                if progress is None or progress.status != 'available':
                    return {'break_id': None}
                action_key = policy.mission_action_key(mission.id, progress.entry_count)
            return context.prepare(
                db, player_id=player_id, placement=placement, action_key=action_key,
                language=body.language, mandatory_limit=policy.mandatory_limit(db, placement),
                allow_credits=policy.allow_credits(),
            )
    except AdsError as error:
        raise HTTPException(error.status, str(error)) from error


@router.post('/entry/admit')
@limiter.limit('20/minute')
def admit(request: Request, body: AdmitRequest, player_id: str = Depends(get_current_player_id)):
    if not _placement_enabled('entry'):
        return {'admitted': True}
    try:
        with SessionLocal.begin() as db:
            context.admit_entry(db, player_id=player_id, placement="entry", break_id=body.break_id,
                                       action_key=body.action_id, allow_credits=policy.allow_credits())
            return {"admitted": True}
    except AdsError as error:
        raise HTTPException(error.status, str(error)) from error
