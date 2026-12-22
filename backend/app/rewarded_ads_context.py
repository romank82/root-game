"""Contextual advertising, scoped to one authenticated player action.

Call within a transaction. Lock order is player, scope, break, campaign.
Gameplay consumes the scoped break within the transaction that accepts the mission.
"""
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from app.rewarded_ads_context_models import AdContextAction
from app.rewarded_ads_models import AdBreak, AdCampaign, AdRotationCursor, AdSession
from app.rewarded_ads_service import (
    AdsError, _eligible, _expire, _now, _offer, _player, _utc,
    managed_media_available, serialize_session, start as start_session,
)

CONTEXT_TTL = timedelta(minutes=30)
MAX_MANDATORY = 20
PLACEMENTS = {'entry', 'mission'}


def lock_player(db, player_id: str):
    return _player(db, player_id)


def _scope_query():
    return select(AdContextAction).with_for_update().execution_options(populate_existing=True)


def _lookup(db, player_id, placement, break_id, now, action_key=None):
    lock_player(db, player_id)
    query = _scope_query().where(
        AdContextAction.player_id == player_id,
        AdContextAction.placement == placement,
        AdContextAction.break_id == break_id,
    )
    if action_key is not None:
        query = query.where(AdContextAction.action_key == action_key)
    scope = db.scalar(query)
    now = _now(now)
    if not scope or scope.consumed_at is not None or _utc(scope.expires_at) <= now:
        raise AdsError('Рекламное действие устарело', 409)
    return scope, db.get(AdBreak, scope.break_id), now


def _sessions(db, br):
    return {row.campaign_id: row for row in db.scalars(
        select(AdSession).where(AdSession.break_id == br.id)
    )}


def _resolve(scope, campaign_id, reason):
    scope.resolutions = {**scope.resolutions, campaign_id: reason}


def _ordered_campaigns(db, br, now):
    campaigns = db.scalars(select(AdCampaign).where(
        AdCampaign.status.in_(['active', 'scheduled']),
        AdCampaign.language == br.language,
        AdCampaign.starts_at <= now,
        AdCampaign.ends_at > now,
    ).order_by(AdCampaign.id)).all()
    cursor = db.get(AdRotationCursor, (br.player_id, br.placement))
    after = cursor.after_id if cursor else None
    if after is not None:
        campaigns.sort(key=lambda row: (row.id <= after, row.id))
    return campaigns


def _new_break(db, player, placement, language, mandatory_limit):
    key = uuid4().hex
    br = AdBreak(id=key, player_id=player.id, placement=placement, event_id=key,
                 language=language, country=player.country, visited_ids=[],
                 mandatory_limit=mandatory_limit)
    db.add(br)
    db.flush()
    return br


def prepare(db, *, player_id, placement, action_key, language,
            mandatory_limit=1, allow_credits=False, now=None):
    if placement not in PLACEMENTS or not action_key or len(action_key) > 128:
        raise AdsError('Неверный контекст рекламного действия', 422)
    if type(mandatory_limit) is not int or not 0 <= mandatory_limit <= MAX_MANDATORY:
        raise AdsError('Неверный лимит обязательной рекламы', 422)
    player = lock_player(db, player_id)
    now = _now(now)
    scope = db.scalar(_scope_query().where(
        AdContextAction.player_id == player_id, AdContextAction.placement == placement,
        AdContextAction.action_key == action_key,
    ))
    if scope is not None:
        if scope.consumed_at is not None:
            raise AdsError('Рекламное действие уже использовано', 409)
        # An admitted launch stays admitted when the playback TTL expires.
        if placement == 'entry' and scope.admitted_at is not None:
            return _prepare_response(scope, now)
        br = db.get(AdBreak, scope.break_id)
        expired = _utc(scope.expires_at) <= now
        interrupted = False
        sessions = _sessions(db, br)
        for item in scope.queue:
            row = sessions.get(item['id'])
            if row is None:
                continue
            _expire(row, now)
            if row.status == 'completed':
                _resolve(scope, item['id'], 'completed')
            elif row.status in {'cancelled', 'expired'} and item['required']:
                interrupted = True
        if not expired and not interrupted:
            return _prepare_response(scope, now)
        # Reissue the same requirements; retain outcomes and invalidate the old ID.
        # Changes to the queue or reward flags cannot erase a cancelled requirement.
        for row in sessions.values():
            if row.status == 'reserved':
                row.status = 'expired' if expired else 'cancelled'
        br.finished = True
        new = _new_break(db, player, placement, br.language, br.mandatory_limit)
        new.country = br.country
        scope.break_id = new.id
        scope.expires_at = now + CONTEXT_TTL
        scope.admitted_at = None
    else:
        br = _new_break(db, player, placement, language, mandatory_limit)
        candidates = [c for c in _ordered_campaigns(db, br, now) if _eligible(db, c, br, now, allow_credits)]
        required = [c for c in candidates if c.required][:mandatory_limit]
        optional = [c for c in candidates if not c.required][:1]
        queue = [{'id': c.id, 'required': True} for c in required]
        queue.extend({'id': c.id, 'required': False} for c in optional)
        scope = AdContextAction(id=uuid4().hex, player_id=player_id, placement=placement,
                                action_key=action_key, break_id=br.id, queue=queue,
                                resolutions={}, expires_at=now + CONTEXT_TTL)
        db.add(scope)
    db.flush()
    return _prepare_response(scope, now)


def _prepare_response(scope, now):
    # A valid empty break is still required by the mission transaction.
    # At entry no client acknowledgement is needed when nothing was selected.
    if scope.placement == 'entry' and not scope.queue and scope.admitted_at is None:
        scope.admitted_at = now
    return {'break_id': scope.break_id, 'admitted': scope.admitted_at is not None,
            'empty': not scope.queue}


def _session_for_campaign(db, br, campaign_id):
    return db.scalar(select(AdSession).where(
        AdSession.break_id == br.id, AdSession.campaign_id == campaign_id,
    ))


def _next(db, scope, br, now, allow_credits):
    sessions = _sessions(db, br)
    for item in scope.queue:
        cid, required = item['id'], item['required']
        if cid in scope.resolutions:
            continue
        row = sessions.get(cid)
        if row is not None:
            _expire(row, now)
            # Only a server-confirmed loss of the specific reserved asset can
            # waive this item. Completed views and ordinary cancellation keep
            # their existing rules; no external media is fetched here.
            if (row.status in {'reserved', 'cancelled', 'expired'} and row.snapshot['view_required']
                    and not managed_media_available(row.snapshot['media_url'], row.snapshot['media_type'])):
                if row.status == 'reserved':
                    row.status = 'cancelled'
                _resolve(scope, cid, 'unavailable')
                continue
            if row.status == 'reserved':
                snapshot = {k: v for k, v in row.snapshot.items() if k != 'click_url'}
                return snapshot, serialize_session(row)
            if row.status == 'completed':
                _resolve(scope, cid, 'completed')
                continue
            if required:
                raise AdsError('Откройте рекламное действие заново', 409)
            _resolve(scope, cid, 'skipped')
            continue
        campaign = db.get(AdCampaign, cid, populate_existing=True)
        if not _eligible(db, campaign, br, now, allow_credits):
            _resolve(scope, cid, 'unavailable')
            continue
        return _offer(campaign) | {'required': required}, None
    return None, None


def offer_for_break(db, *, player_id, placement, break_id, allow_credits=False, now=None):
    scope, br, now = _lookup(db, player_id, placement, break_id, now)
    offer, session = (None, None) if scope.admitted_at is not None else _next(db, scope, br, now, allow_credits)
    if offer is not None:
        br.selected_id = offer['campaign_id']
        cursor = db.get(AdRotationCursor, (player_id, placement))
        if cursor is None:
            cursor = AdRotationCursor(player_id=player_id, placement=placement)
            db.add(cursor)
        cursor.after_id = br.selected_id
    return {'break_id': break_id, 'event_id': break_id, 'offer': offer, 'session': session}


def start_for_break(db, *, player_id, placement, break_id, campaign_id, allow_credits=False, now=None):
    scope, br, checked_now = _lookup(db, player_id, placement, break_id, now)
    if scope.admitted_at is not None or br.selected_id != campaign_id:
        raise AdsError('Предложение больше недоступно', 409)
    previous = _session_for_campaign(db, br, campaign_id)
    if previous is not None:
        _expire(previous, checked_now)
        return serialize_session(previous)
    offer, _ = _next(db, scope, br, checked_now, allow_credits)
    if not offer or offer['campaign_id'] != campaign_id:
        raise AdsError('Предложение больше недоступно', 409)
    # Shared start locks and rechecks the campaign's budget and quota.
    row = start_session(db, player_id=player_id, placement=placement, event_id=br.event_id,
                        campaign_id=campaign_id, allow_credits=allow_credits, now=now)
    row.snapshot = row.snapshot | {'required': offer['required']}
    row.expires_at = min(_utc(row.expires_at), _utc(scope.expires_at))
    return serialize_session(row)


def skip_for_break(db, *, player_id, placement, break_id, campaign_id, allow_credits=False, now=None):
    scope, br, now = _lookup(db, player_id, placement, break_id, now)
    if scope.resolutions.get(campaign_id) == 'skipped':
        return
    if scope.admitted_at is not None or br.selected_id != campaign_id:
        raise AdsError('Предложение больше недоступно', 409)
    offer, session = _next(db, scope, br, now, allow_credits)
    if not offer or offer['campaign_id'] != campaign_id or offer['required'] or session:
        raise AdsError('Это предложение нельзя пропустить', 409)
    _resolve(scope, campaign_id, 'skipped')


def _admit(db, scope, br, now, allow_credits):
    if scope.admitted_at is not None:
        return
    offer, session = _next(db, scope, br, now, allow_credits)
    if offer:
        if offer['required']:
            raise AdsError('Обязательная реклама ещё не завершена', 409)
        # Continuing without an optional ad must not strand its reserved slot.
        # The player lock serializes this with cancellation and completion.
        if session:
            optional = _session_for_campaign(db, br, offer['campaign_id'])
            optional.status = 'cancelled'
        _resolve(scope, offer['campaign_id'], 'skipped')
    scope.admitted_at = now


def admit_entry(db, *, player_id, break_id, action_key, placement='entry', allow_credits=False, now=None):
    if placement != 'entry':
        raise AdsError('Неверный контекст рекламного действия', 422)
    scope, br, now = _lookup(db, player_id, placement, break_id, now, action_key)
    _admit(db, scope, br, now, allow_credits)
    return True


def consume_mission_break(db, *, player_id, break_id, action_key, placement='mission', allow_credits=False, now=None):
    if placement != 'mission':
        raise AdsError('Неверный контекст рекламного действия', 422)
    scope, br, now = _lookup(db, player_id, placement, break_id, now, action_key)
    _admit(db, scope, br, now, allow_credits)
    scope.consumed_at = now
    db.flush()
    return True
