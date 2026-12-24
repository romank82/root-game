"""Rewarded ads transactions. Call inside a single database transaction."""
from datetime import datetime, timedelta, timezone
from math import ceil
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy import and_, func, select

from app.models import GamePlayer, Wallet, WalletTransaction
from app import rewarded_ads_policy as policy
from app.rewarded_ads_media import MEDIA_PREFIX, validate_media_url
from app.rewarded_ads_models import AdBreak, AdCampaign, AdRewardPool, AdRotationCursor, AdSession
from app.rewarded_ads_rules import Campaign, next_campaign, quota_rejection

TTL = timedelta(minutes=15)
HEARTBEAT_MS = 4000
NANO = 100_000_000


class AdsError(Exception):
    def __init__(self, detail, status=409):
        super().__init__(detail)
        self.status = status


def _utc(value):
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)  # SQLite only
    return value.astimezone(timezone.utc)


def _now(now=None):
    return _utc(now) if now is not None else datetime.now(timezone.utc)


def _player(db, player_id):
    # Serializes break creation/rotation for the same player. Always lock
    # player before campaign; never acquire a player lock after a campaign lock.
    value = db.scalar(select(GamePlayer).where(GamePlayer.id == player_id).with_for_update())
    if not value or value.status != 'active':
        raise AdsError('Реклама недоступна для этого профиля', 403)
    return value


def _campaign(db, campaign_id):
    return db.scalar(select(AdCampaign).where(AdCampaign.id == campaign_id).with_for_update().execution_options(populate_existing=True))


def reserved_amount(db, campaign_id, now=None):
    return db.scalar(select(func.coalesce(func.sum(AdSession.reward_nano), 0)).where(
        AdSession.campaign_id == campaign_id, AdSession.status == 'reserved', AdSession.expires_at > _now(now)
    ))


def get_reward_pool(db, *, lock=False):
    query = select(AdRewardPool).where(AdRewardPool.id == 1).execution_options(populate_existing=True)
    return db.scalar(query.with_for_update() if lock else query)


def reward_pool_totals(db, now):
    spent = select(func.coalesce(func.sum(AdCampaign.spent_nano), 0)).scalar_subquery()
    held = select(func.coalesce(func.sum(AdSession.reward_nano), 0)).where(
        AdSession.status == 'reserved', AdSession.reward_nano > 0, AdSession.expires_at > now,
    ).scalar_subquery()
    spent_value, held_value = db.execute(select(spent, held)).one()
    return int(spent_value), int(held_value)


def _pool_fits(db, amount, now, *, pool=None, existing_reservation=False):
    pool = pool if pool is not None else get_reward_pool(db)
    if pool is None or pool.budget_nano <= 0:
        return False
    spent, held = reward_pool_totals(db, now)
    # The already-locked session is included in held at settlement time.
    return spent + held + (0 if existing_reservation else amount) <= pool.budget_nano


def _as_rule(value):
    return Campaign(value.id, _utc(value.starts_at), _utc(value.ends_at), value.language,
                    frozenset(value.placements), value.reward_nano, value.budget_nano,
                    frozenset(value.countries) if value.countries is not None else None,
                    value.status in ('scheduled', 'active'), value.player_limit, value.period_limit,
                    timedelta(seconds=value.period_seconds) if value.period_seconds is not None else None,
                    value.campaign_limit, timedelta(seconds=value.cooldown_seconds), value.spent_nano)


def managed_media_available(url, kind):
    if not url or not url.startswith(MEDIA_PREFIX):
        return True
    try:
        validate_media_url(url, kind)
    except ValueError:
        return False
    return True


def _eligible(db, value, br, now, allow_credits, *, pool=None):
    if value is None or (value.reward_nano > 0 and not allow_credits):
        return False
    try:
        rule = _as_rule(value)
    except (ValueError, TypeError):
        return False
    if (not rule.enabled or not rule.starts_at <= now < rule.ends_at
        or br.placement not in rule.placements or br.language != rule.language
        or rule.countries is not None and (br.country is None or br.country.upper() not in rule.countries)):
        return False
    # Managed assets can disappear between publication and a new reservation.
    # The service never fetches external media on the offer path.
    if not managed_media_available(value.media_url, value.media_type):
        return False
    spent_available = rule.budget_nano - rule.spent_nano
    if rule.reward_nano > spent_available:
        return False
    if rule.reward_nano and not _pool_fits(db, rule.reward_nano, now, pool=pool):
        return False
    active = and_(AdSession.status == 'reserved', AdSession.expires_at > now)
    completed = AdSession.status == 'completed'
    mine = AdSession.player_id == br.player_id
    window = rule.starts_at + ((now - rule.starts_at) // rule.period) * rule.period if rule.period else rule.starts_at
    held_amount, held_count, player_holds, all_completed, player_completed, window_completed, last_completion = db.execute(
        select(
            func.coalesce(func.sum(AdSession.reward_nano).filter(active), 0),
            func.count().filter(active),
            func.count().filter(active, mine),
            func.count().filter(completed),
            func.count().filter(completed, mine),
            func.count().filter(completed, mine, AdSession.completed_at >= window),
            func.max(AdSession.completed_at).filter(completed, mine),
        ).where(AdSession.campaign_id == value.id, completed | active)
    ).one()
    return quota_rejection(
        rule,
        player_holds=bool(player_holds),
        player_completed=player_completed,
        window_completed=window_completed,
        last_completion=last_completion,
        completed_count=all_completed,
        held_count=held_count,
        held_amount=held_amount,
        now=now,
    ) is None


def _offer(value):
    return {'campaign_id': value.id, 'name': value.name, 'required': value.required,
            'media_type': value.media_type, 'media_url': value.media_url,
            'click_required': value.completion_mode in ('click', 'view_and_click'),
            'view_required': value.completion_mode in ('view', 'view_and_click'),
            'view_seconds': value.view_seconds, 'reward_nano': str(value.reward_nano)}


def _view_completed(row):
    snap = row.snapshot
    return not snap['view_required'] or (row.watched_ms >= snap['view_seconds'] * 1000
        and (snap['media_type'] != 'video' or row.video_ended))


def serialize_session(row):
    done = _view_completed(row)
    return {'session_id': row.id, 'status': row.status, 'reward_nano': str(row.reward_nano),
            'remaining_seconds': 0 if done else max(1, ceil((row.snapshot['view_seconds'] * 1000 - row.watched_ms) / 1000)),
            'view_completed': done, 'impression_recorded': row.impression_at is not None,
            'position_seconds': row.last_position_ms / 1000, 'click_recorded': row.clicked_at is not None,
            'link_url': row.snapshot.get('click_url') if row.snapshot['click_required'] else None,
            'playback_url': f'/api/v1/ads/sessions/{row.id}/media'}


def _break(db, player_id, placement, event_id):
    return db.scalar(select(AdBreak).where(AdBreak.player_id == player_id, AdBreak.placement == placement, AdBreak.event_id == event_id))


def _cursor(db, br):
    return db.get(AdRotationCursor, (br.player_id, br.placement))


def _previous(db, br):
    return db.scalar(select(AdSession).where(AdSession.break_id == br.id, AdSession.campaign_id == br.selected_id))


def _visit(br, campaign_id):
    if campaign_id not in br.visited_ids:
        br.visited_ids = [*br.visited_ids, campaign_id]
    br.selected_id = None


def _expire(row, now):
    if row.status == 'reserved' and _utc(row.expires_at) <= now:
        row.status = 'expired'


def offer(db, *, player_id, placement, event_id, language, allow_credits=False, now=None):
    player = _player(db, player_id)
    now = _now(now)
    br = _break(db, player_id, placement, event_id)
    if br is None:
        br = AdBreak(id=uuid4().hex, player_id=player_id, placement=placement, event_id=event_id,
                     language=language, country=player.country, visited_ids=[])
        db.add(br)
        db.flush()
    empty = {'event_id': event_id, 'offer': None, 'session': None}
    if br.finished:
        return empty
    if br.selected_id:
        prior = _previous(db, br)
        if prior is not None:
            _expire(prior, now)
            if prior.status == 'reserved':
                return {'event_id': event_id, 'offer': {k: v for k, v in prior.snapshot.items() if k != 'click_url'}, 'session': serialize_session(prior)}
            _visit(br, prior.campaign_id)
            br.finished = True
            return empty
        current = db.get(AdCampaign, br.selected_id)
        if _eligible(db, current, br, now, allow_credits):
            return {'event_id': event_id, 'offer': _offer(current) | {'required': False}, 'session': None}
        _visit(br, br.selected_id)
    # Restrict by scalar fields before inspecting audience and accounting rules.
    campaigns = db.scalars(select(AdCampaign).where(AdCampaign.status.in_(('scheduled', 'active')),
        AdCampaign.starts_at <= now, AdCampaign.ends_at > now, AdCampaign.language == br.language)).all()
    eligible = {c.id: c for c in campaigns if c.id not in br.visited_ids and _eligible(db, c, br, now, allow_credits)}
    cursor = _cursor(db, br)
    selected = next_campaign([_as_rule(c) for c in eligible.values()], after_id=cursor.after_id if cursor else None,
                             excluded=frozenset(br.visited_ids), eligible_ids=frozenset(eligible))
    if selected is None:
        br.finished = True
        return empty
    br.selected_id = selected.id
    if cursor is None:
        cursor = AdRotationCursor(player_id=player_id, placement=placement)
        db.add(cursor)
    cursor.after_id = selected.id
    return {'event_id': event_id, 'offer': _offer(eligible[selected.id]) | {'required': False}, 'session': None}


def skip(db, *, player_id, placement, event_id, campaign_id):
    _player(db, player_id)
    br = _break(db, player_id, placement, event_id)
    if not br:
        raise AdsError('Предложение не найдено', 404)
    if campaign_id in br.visited_ids:
        return
    if br.selected_id != campaign_id or _previous(db, br):
        raise AdsError('Предложение больше недоступно')
    _visit(br, campaign_id)


def start(db, *, player_id, placement, event_id, campaign_id, allow_credits=False, now=None, enforce_earn_controls=False):
    _player(db, player_id)
    br = _break(db, player_id, placement, event_id)
    if br is None:
        raise AdsError('Предложение не найдено', 404)
    campaign = _campaign(db, campaign_id)
    now_override = now
    now = _now(now)
    prior = db.scalar(select(AdSession).where(AdSession.break_id == br.id, AdSession.campaign_id == campaign_id))
    if prior is not None:
        _expire(prior, now)
        return prior
    # Lock order for writers: player → campaign → shared pool → wallet.
    pool = get_reward_pool(db, lock=True) if enforce_earn_controls or (campaign and campaign.reward_nano and allow_credits) else None
    if enforce_earn_controls:
        if placement != 'earn_root' or not policy.earn_enabled(pool):
            raise AdsError('Эта площадка рекламы отключена', 404)
        allow_credits = policy.earn_credits_enabled(pool)
    now = _now(now_override)
    if br.finished or br.selected_id != campaign_id or not _eligible(db, campaign, br, now, allow_credits, pool=pool):
        raise AdsError('Предложение больше недоступно')
    row = AdSession(id=uuid4().hex, campaign_id=campaign_id, player_id=player_id, break_id=br.id,
                    placement=placement, language=br.language, country=br.country,
                    expires_at=now + TTL, reward_nano=campaign.reward_nano,
                    snapshot=(_offer(campaign) | {'required': False, 'click_url': campaign.click_url}), created_at=now)
    db.add(row)
    db.flush()
    return row


def _session(db, player_id, ad_session_id):
    _player(db, player_id)
    row = db.scalar(select(AdSession).where(AdSession.id == ad_session_id, AdSession.player_id == player_id).with_for_update())
    if row is None:
        raise AdsError('Просмотр не найден', 404)
    return row


def mark_media_loaded(db, *, player_id, ad_session_id, now=None):
    row = _session(db, player_id, ad_session_id)
    now = _now(now)
    _expire(row, now)
    if row.status != 'reserved':
        raise AdsError('Просмотр больше недоступен')
    url = row.snapshot.get('media_url')
    kind = row.snapshot.get('media_type')
    if not url or not kind or not managed_media_available(url, kind):
        raise AdsError('Материал рекламы недоступен', 404)
    if not row.snapshot.get('media_loaded_at'):
        row.snapshot = {**row.snapshot, 'media_loaded_at': now.isoformat()}
    return url

def mark_offer_media_loaded(db, *, player_id, campaign_id, now=None):
    """Legacy offer-level media proxy: mark the player's active reservations."""
    now = _now(now)
    rows = db.scalars(select(AdSession).where(
        AdSession.player_id == player_id, AdSession.campaign_id == campaign_id,
        AdSession.status == 'reserved', AdSession.expires_at > now,
    ).with_for_update()).all()
    for row in rows:
        if not row.snapshot.get('media_loaded_at'):
            row.snapshot = {**row.snapshot, 'media_loaded_at': now.isoformat()}

def progress(db, *, player_id, ad_session_id, visible, playing=False, position_seconds=None, ended=False, now=None):
    row = _session(db, player_id, ad_session_id)
    now = _now(now)
    _expire(row, now)
    if row.status != 'reserved':
        return row
    # Time is credited only after the server observed a media request for this
    # session (managed delivery, session playback URL, or the legacy offer proxy).
    if not row.snapshot.get('media_loaded_at'):
        raise AdsError('Сначала загрузите материал рекламы')
    if visible and row.impression_at is None:
        row.impression_at = now
    elapsed = int((now - _utc(row.last_progress_at)).total_seconds() * 1000) if row.last_progress_at else 0
    elapsed = elapsed if 0 <= elapsed <= HEARTBEAT_MS else 0
    required = row.snapshot['view_seconds'] * 1000
    if row.snapshot['media_type'] == 'image':
        if row.last_visible and visible:
            row.watched_ms = min(required, row.watched_ms + elapsed)
    elif position_seconds is not None:
        position = min(required, round(position_seconds * 1000))
        delta = position - row.last_position_ms
        # Forward progress must be continuous. A client can seek back to the last
        # accepted position after a gap. Do not let a seek advance the checkpoint.
        if row.last_visible and visible and row.last_playing and 0 <= delta <= elapsed + 350:
            row.watched_ms = min(required, row.watched_ms + min(elapsed, delta))
            row.last_position_ms = position
        # Admin enters ceil(duration) in seconds. An ended event may therefore
        # be up to 999 ms below the configured boundary; keep the same
        # sequential position and elapsed-time requirements for the actual end.
        minimum_end = max(1, required - 999)
        if (visible and ended and minimum_end <= position == row.last_position_ms
            and row.watched_ms >= max(minimum_end, position - 350)):
            row.video_ended = True
            row.watched_ms = required
    row.last_progress_at = now
    row.last_visible = visible
    row.last_playing = playing
    return row


def click(db, *, player_id, ad_session_id, now=None):
    row = _session(db, player_id, ad_session_id)
    now = _now(now)
    _expire(row, now)
    url = row.snapshot.get('click_url')
    try:
        parsed = urlsplit(url) if url and not any(ord(ch) <= 32 or ch == '\\' for ch in url) else None
        valid = parsed and parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password
    except ValueError:
        valid = False
    if row.status != 'reserved' or not valid or not row.snapshot.get('click_required'):
        raise AdsError('Переход недоступен')
    if row.impression_at is None:
        raise AdsError('Реклама ещё не показана')
    row.clicked_at = row.clicked_at or now
    return url


def complete(db, *, player_id, ad_session_id, allow_credits=False, now=None, enforce_earn_controls=False):
    row = _session(db, player_id, ad_session_id)
    if row.status != 'reserved':
        return row
    campaign = _campaign(db, row.campaign_id)
    persisted_controls = enforce_earn_controls and row.placement == 'earn_root'
    pool = get_reward_pool(db, lock=True) if row.reward_nano and (allow_credits or persisted_controls) else None
    if row.reward_nano and persisted_controls:
        allow_credits = policy.earn_credits_enabled(pool)
    now = _now(now)
    _expire(row, now)
    if row.status != 'reserved':
        return row
    snap = row.snapshot
    if (not row.impression_at or snap['click_required'] and not row.clicked_at
        or not _view_completed(row)):
        raise AdsError('Условия просмотра ещё не выполнены')
    if row.reward_nano and not allow_credits:
        raise AdsError('Начисления рекламы отключены', 503)
    if campaign.spent_nano + row.reward_nano > campaign.budget_nano:
        raise AdsError('Бюджет кампании недоступен')
    if row.reward_nano:
        if pool is None or not _pool_fits(db, row.reward_nano, now, pool=pool, existing_reservation=True):
            raise AdsError('Общий пул рекламных наград недоступен')
        wallet = db.scalar(select(Wallet).where(Wallet.player_id == player_id, Wallet.currency == 'ROOT').with_for_update())
        if wallet is None:
            raise AdsError('Кошелёк ROOT недоступен')
        balance = wallet.available_balance_nano
        if balance is None:
            balance = wallet.available_balance * NANO
        balance += row.reward_nano
        if balance > min(2**63 - 1, (2**31)*NANO - 1):
            raise AdsError('Достигнут предел кошелька ROOT')
        wallet.available_balance_nano = balance
        wallet.available_balance = balance // NANO
        db.add(WalletTransaction(id=uuid4().hex, wallet_id=wallet.id, amount=row.reward_nano // NANO,
             amount_nano=row.reward_nano, balance_after=wallet.available_balance,
             balance_after_nano=balance, transaction_type='credit', reason='Вознаграждение за рекламу',
             reference_type='ad_reward', reference_id=row.id, metadata_json={'campaign_id': row.campaign_id}))
    campaign.spent_nano += row.reward_nano
    row.status = 'completed'
    row.completed_at = now
    db.flush()
    return row


def cancel(db, *, player_id, ad_session_id, now=None):
    row = _session(db, player_id, ad_session_id)
    _expire(row, _now(now))
    if row.status == 'reserved':
        row.status = 'cancelled'
    return row
