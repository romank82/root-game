"""Pure rewarded-ad rules. No database, wallet, API or game side effects.

The future persistence layer must read and apply decisions under transaction locks.
This module is not a concurrency control or proof of a completed view.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

Placement = Literal['earn_root', 'entry', 'mission']
Status = Literal['reserved', 'completed', 'cancelled', 'expired']


def _utc(value: datetime) -> datetime:
    if value.utcoffset() is None:
        raise ValueError('Timezone-aware timestamp required')
    return value.astimezone(timezone.utc)


def _amount(value: int) -> None:
    if type(value) is not int or not 0 <= value <= 2**63 - 1:
        raise ValueError('Expected non-negative integer nanoROOT fitting BigInteger')


@dataclass(frozen=True)
class Campaign:
    id: str
    starts_at: datetime
    ends_at: datetime
    language: str
    placements: frozenset[Placement]
    reward_nano: int
    budget_nano: int
    countries: frozenset[str] | None = None  # None = worldwide
    enabled: bool = True
    player_limit: int | None = None
    period_limit: int | None = None
    period: timedelta | None = None
    campaign_limit: int | None = None
    cooldown: timedelta = timedelta()
    spent_nano: int = 0

    def __post_init__(self) -> None:
        if _utc(self.starts_at) >= _utc(self.ends_at):
            raise ValueError('Invalid schedule')
        if not self.placements or self.countries == frozenset():
            raise ValueError('Placement and explicit country list cannot be empty')
        for count in (self.player_limit, self.period_limit, self.campaign_limit):
            if count is not None and (type(count) is not int or count < 1):
                raise ValueError('Quotas must be positive integers')
        if (self.period is None) != (self.period_limit is None):
            raise ValueError('Period and quota must be configured together')
        if (self.period is not None and self.period <= timedelta()) or self.cooldown < timedelta():
            raise ValueError('Invalid period or cooldown')
        if self.player_limit is None and self.period_limit is None and self.campaign_limit is None and not self.cooldown:
            raise ValueError('Unlimited repeat requires a positive cooldown')
        for value in (self.reward_nano, self.budget_nano, self.spent_nano):
            _amount(value)
        if self.spent_nano > self.budget_nano:
            raise ValueError('Spend exceeds campaign budget')


@dataclass(frozen=True)
class Session:
    campaign_id: str
    player_id: str
    reward_nano: int
    expires_at: datetime
    status: Status = 'reserved'
    completed_at: datetime | None = None

    def __post_init__(self) -> None:
        _amount(self.reward_nano)
        _utc(self.expires_at)
        if (self.status == 'completed') != (self.completed_at is not None):
            raise ValueError('Completion timestamp must match status')
        if self.completed_at is not None and _utc(self.completed_at) >= _utc(self.expires_at):
            raise ValueError('Completion must precede expiry')

    def holds_at(self, now: datetime) -> bool:
        return self.status == 'reserved' and _utc(now) < _utc(self.expires_at)


def reserved_nano(campaign: Campaign, sessions: list[Session], now: datetime) -> int:
    return sum(s.reward_nano for s in sessions if s.campaign_id == campaign.id and s.holds_at(now))


def budget_change_allowed(campaign: Campaign, sessions: list[Session], now: datetime, new_budget_nano: int) -> bool:
    _amount(new_budget_nano)
    return new_budget_nano >= campaign.spent_nano + reserved_nano(campaign, sessions, now)


def quota_rejection(campaign: Campaign, *, player_holds: bool, player_completed: int,
                    window_completed: int, last_completion: datetime | None,
                    completed_count: int, held_count: int, held_amount: int,
                    now: datetime) -> str | None:
    """Quota/cooldown/budget decision from already aggregated session counts.

    Both the pure model and the transactional service feed this function, so
    they cannot drift in the financial and limit checks.
    """
    now = _utc(now)
    if player_holds:
        return 'already_reserved'
    if campaign.player_limit is not None and player_completed >= campaign.player_limit:
        return 'player_quota'
    if campaign.period is not None and campaign.period_limit is not None and window_completed >= campaign.period_limit:
        return 'period_quota'
    if last_completion is not None and campaign.cooldown and now - _utc(last_completion) < campaign.cooldown:
        return 'cooldown'
    if campaign.campaign_limit is not None and completed_count + held_count >= campaign.campaign_limit:
        return 'campaign_quota'
    available = campaign.budget_nano - campaign.spent_nano
    if campaign.reward_nano > available:
        return 'exhausted'
    if available - held_amount < campaign.reward_nano:
        return 'budget_reserved'
    return None

def rejection(campaign: Campaign, sessions: list[Session], *, player_id: str,
              country: str | None, language: str, placement: Placement, now: datetime) -> str | None:
    """Use at offer and again at start; offer is not a reservation."""
    now = _utc(now)
    start = _utc(campaign.starts_at)
    if not campaign.enabled or not start <= now < _utc(campaign.ends_at):
        return 'inactive'
    if placement not in campaign.placements or language != campaign.language:
        return 'audience'
    if campaign.countries is not None and (country is None or country.upper() not in campaign.countries):
        return 'audience'
    history = [s for s in sessions if s.campaign_id == campaign.id]
    held = [s for s in history if s.holds_at(now)]
    completed = [s for s in history if s.completed_at is not None]
    mine = [s for s in completed if s.player_id == player_id]
    window_completed = 0
    if campaign.period is not None and campaign.period_limit is not None:
        window = start + ((now - start) // campaign.period) * campaign.period
        window_completed = sum(s.completed_at >= window for s in mine)
    # One live reservation per campaign/player. This also protects cooldown and
    # period limits when sessions span two windows; completion sets the window.
    return quota_rejection(
        campaign,
        player_holds=any(s.player_id == player_id for s in held),
        player_completed=len(mine),
        window_completed=window_completed,
        last_completion=max((s.completed_at for s in mine), default=None),
        completed_count=len(completed),
        held_count=len(held),
        held_amount=sum(s.reward_nano for s in held),
        now=now,
    )


def next_campaign(campaigns: list[Campaign], *, after_id: str | None,
                  excluded: frozenset[str], eligible_ids: frozenset[str]) -> Campaign | None:
    """Stable cyclic order, even after the previous campaign is removed."""
    ordered = sorted(campaigns, key=lambda campaign: campaign.id)
    if after_id is not None:
        ordered = ([c for c in ordered if c.id > after_id]
                   + [c for c in ordered if c.id <= after_id])
    return next((c for c in ordered if c.id in eligible_ids and c.id not in excluded), None)
