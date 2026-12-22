from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from app.rewarded_ads_rules import (
    Campaign, Session, budget_change_allowed, next_campaign, rejection,
    reserved_nano,
)


START = datetime(2026, 12, 22, tzinfo=timezone.utc)
DAY = timedelta(days=1)
NOW = START + DAY + timedelta(hours=12)
BASE = Campaign('a', START, START + 10 * DAY, 'ru', frozenset({'earn_root'}),
                75_000_000, 150_000_000, player_limit=1)


def check(campaign=BASE, sessions=(), *, now=NOW, country=None,
          language='ru', placement='earn_root', player='me'):
    return rejection(campaign, list(sessions), player_id=player,
                     country=country, language=language, placement=placement, now=now)


def completed(player='me', when=NOW - timedelta(minutes=5), campaign='a'):
    return Session(campaign, player, BASE.reward_nano, when + DAY,
                   'completed', when)


class RewardedAdsRulesTest(TestCase):
    def test_schedule_half_open_and_disabled(self):
        self.assertIsNone(check(now=START))
        self.assertEqual(check(now=BASE.ends_at), 'inactive')
        self.assertEqual(check(replace(BASE, enabled=False)), 'inactive')

    def test_country_language_and_placement(self):
        local = replace(BASE, countries=frozenset({'RU'}))
        self.assertIsNone(check(local, country='ru'))
        self.assertIsNone(check(BASE, country=None))
        self.assertEqual(check(local), 'audience')
        self.assertEqual(check(local, country='CN'), 'audience')
        self.assertEqual(check(language='en'), 'audience')
        self.assertEqual(check(placement='mission'), 'audience')

    def test_combined_period_limit_and_cooldown(self):
        campaign = replace(BASE, player_limit=3, period_limit=1, period=DAY,
                           cooldown=timedelta(hours=1))
        end_of_previous_window = START + DAY - timedelta(minutes=1)
        history = [completed(when=end_of_previous_window)]
        self.assertEqual(check(campaign, history, now=START + DAY), 'cooldown')
        self.assertIsNone(check(campaign, history, now=end_of_previous_window + timedelta(hours=1)))
        self.assertEqual(check(campaign, history + [completed()]), 'period_quota')
        self.assertEqual(check(campaign, [completed()] * 3), 'player_quota')

    def test_quota_includes_live_zero_reward_reservation(self):
        free = replace(BASE, reward_nano=0, budget_nano=0, campaign_limit=1)
        held = Session('a', 'other', 0, NOW + DAY)
        self.assertIsNone(check(free))
        self.assertEqual(check(free, [held]), 'campaign_quota')
        self.assertIsNone(check(free, [replace(held, expires_at=NOW)]))

    def test_same_player_cannot_start_twice(self):
        held = Session('a', 'me', BASE.reward_nano, NOW + DAY)
        self.assertEqual(check(BASE, [held]), 'already_reserved')
        self.assertIsNone(check(BASE, [replace(held, status='cancelled')]))
        self.assertIsNone(check(BASE, [replace(held, expires_at=NOW)]))

    def test_last_budget_slot_and_reduction_with_frozen_reward(self):
        campaign = replace(BASE, spent_nano=75_000_000)
        # An older revision reserved a different amount.
        held = Session('a', 'other', 60_000_000, NOW + DAY)
        self.assertEqual(check(campaign, [held]), 'budget_reserved')
        self.assertEqual(check(replace(campaign, spent_nano=100_000_000)), 'exhausted')
        self.assertEqual(reserved_nano(campaign, [held], NOW), 60_000_000)
        self.assertFalse(budget_change_allowed(campaign, [held], NOW, 134_999_999))
        self.assertTrue(budget_change_allowed(campaign, [held], NOW, 135_000_000))
        self.assertTrue(budget_change_allowed(campaign, [held], NOW + DAY, 75_000_000))

    def test_other_campaigns_do_not_consume_quota_or_budget(self):
        self.assertIsNone(check(BASE, [completed(campaign='other'),
                                       Session('other', 'me', BASE.reward_nano, NOW + DAY)]))

    def test_rotation_skips_unavailable_and_wraps(self):
        campaigns = [replace(BASE, id=x) for x in 'dca']
        eligible = frozenset({'a', 'd'})
        self.assertEqual(next_campaign(campaigns, after_id='b', excluded=frozenset(), eligible_ids=eligible).id, 'd')
        self.assertEqual(next_campaign(campaigns, after_id='d', excluded=frozenset(), eligible_ids=eligible).id, 'a')
        self.assertIsNone(next_campaign(campaigns, after_id=None, excluded=eligible, eligible_ids=eligible))

    def test_invalid_configuration_rejected(self):
        for fields in ({'reward_nano': 0.1}, {'reward_nano': True},
                       {'budget_nano': 2**63}, {'starts_at': START.replace(tzinfo=None)},
                       {'period_limit': 2}, {'player_limit': None}):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                replace(BASE, **fields)
