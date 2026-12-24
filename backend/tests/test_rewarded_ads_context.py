"""Transaction tests using a synthetic in-memory advertising database."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.models import GamePlayer
from app.rewarded_ads_context import (
    admit_entry, consume_mission_break, offer_for_break, prepare,
    skip_for_break, start_for_break,
)
from app.rewarded_ads_context_models import AD_CONTEXT_TABLE, AdContextAction
from app.rewarded_ads_models import AD_TABLES, AdCampaign, AdRewardPool, AdSession, Advertiser
from app.rewarded_ads_service import AdsError, cancel, complete, progress


NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


class ContextAdsTests(TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        GamePlayer.metadata.create_all(self.engine, tables=(GamePlayer.__table__, *AD_TABLES, AD_CONTEXT_TABLE))
        with self.db() as db, db.begin():
            db.add_all([GamePlayer(id=p, status='active', country='RU') for p in ('p', 'other')])
            db.add(Advertiser(id='adv', name='Partner'))
            db.add(AdRewardPool(id=1, budget_nano=10 ** 15))

    def tearDown(self):
        self.engine.dispose()

    def db(self):
        return Session(self.engine, autoflush=False)

    def campaign(self, cid, required):
        with self.db() as db, db.begin():
            db.add(AdCampaign(id=cid, advertiser_id='adv', name=cid, status='active', starts_at=NOW,
                              ends_at=NOW + timedelta(days=1), language='ru', placements=['entry', 'mission'],
                              reward_nano=0, budget_nano=0, player_limit=1, required=required,
                              media_type='image', media_url='/assets/ad.png', view_seconds=1))

    def call(self, fn, *, placement='mission', player_id='p', now=NOW, **kwargs):
        with self.db() as db, db.begin():
            return fn(db, player_id=player_id, placement=placement, now=now, **kwargs)

    def prepare(self, placement='mission', now=NOW, **kwargs):
        return self.call(prepare, placement=placement, now=now, action_key='action', language='ru', **kwargs)

    def finish(self, sid, now=NOW):
        with self.db() as db, db.begin():
            row = db.get(AdSession, sid)
            row.snapshot = {**row.snapshot, 'media_loaded_at': now.isoformat()}
            progress(db, player_id='p', ad_session_id=sid, visible=True, now=now)
        with self.db() as db, db.begin():
            later = now + timedelta(seconds=1)
            progress(db, player_id='p', ad_session_id=sid, visible=True, now=later)
            complete(db, player_id='p', ad_session_id=sid, now=later)

    def test_empty_actions_skip_dialog_but_preserve_mission_scope(self):
        entry = self.prepare('entry')
        self.assertEqual(entry, self.prepare('entry'))
        self.assertTrue(entry['empty'])
        self.assertTrue(entry['admitted'])
        mission = self.prepare()
        self.assertTrue(mission['empty'])
        self.assertFalse(mission['admitted'])
        self.assertTrue(self.call(consume_mission_break, break_id=mission['break_id'], action_key='action'))

    def test_mandatory_before_optional_and_limit(self):
        self.campaign('a-option', False)
        self.campaign('b-required', True)
        self.campaign('c-required', True)
        bid = self.prepare()['break_id']
        self.assertEqual(self.prepare()['break_id'], bid)
        offer = self.call(offer_for_break, break_id=bid)['offer']
        self.assertEqual((offer['campaign_id'], offer['required']), ('b-required', True))
        with self.assertRaises(AdsError):
            self.call(skip_for_break, break_id=bid, campaign_id='b-required')
        with self.assertRaises(AdsError):
            self.call(consume_mission_break, break_id=bid, action_key='action')
        sid = self.call(start_for_break, break_id=bid, campaign_id='b-required')['session_id']
        repeated = self.call(start_for_break, break_id=bid, campaign_id='b-required')
        self.assertEqual(repeated['session_id'], sid)
        resumed = self.call(offer_for_break, break_id=bid)
        self.assertTrue(resumed['offer']['required'])
        self.assertNotIn('click_url', resumed['offer'])
        self.finish(sid)
        offer = self.call(offer_for_break, break_id=bid, now=NOW + timedelta(seconds=1))['offer']
        self.assertEqual((offer['campaign_id'], offer['required']), ('a-option', False))
        self.call(skip_for_break, break_id=bid, campaign_id='a-option')
        self.assertIsNone(self.call(offer_for_break, break_id=bid)['offer'])
        self.assertTrue(self.call(consume_mission_break, break_id=bid, action_key='action'))
        with self.assertRaises(AdsError):
            self.call(consume_mission_break, break_id=bid, action_key='action')

    def test_cancel_reissues_break_preserving_completed_requirements(self):
        self.campaign('a', True)
        self.campaign('b', True)
        bid = self.prepare(mandatory_limit=2)['break_id']
        self.call(offer_for_break, break_id=bid)
        self.finish(self.call(start_for_break, break_id=bid, campaign_id='a')['session_id'])
        now = NOW + timedelta(seconds=2)
        self.assertEqual(self.call(offer_for_break, break_id=bid, now=now)['offer']['campaign_id'], 'b')
        sid = self.call(start_for_break, break_id=bid, campaign_id='b', now=now)['session_id']
        with self.db() as db, db.begin():
            cancel(db, player_id='p', ad_session_id=sid, now=now)
        with self.assertRaises(AdsError):
            self.call(consume_mission_break, break_id=bid, action_key='action', now=now)
        new = self.prepare(now=now, mandatory_limit=0)['break_id']
        self.assertNotEqual(new, bid)
        self.assertEqual(self.call(offer_for_break, break_id=new, now=now)['offer']['campaign_id'], 'b')
        with self.assertRaises(AdsError):
            self.call(offer_for_break, break_id=bid, now=now)

    def test_admitting_releases_paid_optional_view_without_award(self):
        from app.rewarded_ads_models import AdSession
        from app.rewarded_ads_service import reserved_amount

        self.campaign('a', False)
        with self.db() as db, db.begin():
            campaign = db.get(AdCampaign, 'a')
            campaign.reward_nano = campaign.budget_nano = 75_000_000
        bid = self.prepare(allow_credits=True)['break_id']
        self.call(offer_for_break, break_id=bid, allow_credits=True)
        sid = self.call(start_for_break, break_id=bid, campaign_id='a', allow_credits=True)['session_id']
        with self.db() as db:
            self.assertEqual(reserved_amount(db, 'a', NOW), 75_000_000)
        self.assertTrue(self.call(consume_mission_break, break_id=bid, action_key='action', allow_credits=True))
        with self.db() as db, db.begin():
            self.assertEqual(db.get(AdSession, sid).status, 'cancelled')
            self.assertEqual(complete(db, player_id='p', ad_session_id=sid, allow_credits=True, now=NOW).status, 'cancelled')
            self.assertEqual(db.get(AdCampaign, 'a').spent_nano, 0)
            self.assertEqual(reserved_amount(db, 'a', NOW), 0)
            scope = db.scalar(select(AdContextAction).where(AdContextAction.break_id == bid))
            self.assertEqual(scope.resolutions, {'a': 'skipped'})

    def test_scope_and_rollback(self):
        bid = self.prepare()['break_id']
        for fields in ({'player_id': 'other'}, {'action_key': 'other'}):
            with self.assertRaises(AdsError):
                self.call(consume_mission_break, break_id=bid, **({'action_key': 'action'} | fields))
        with self.assertRaises(RuntimeError):
            with self.db() as db, db.begin():
                consume_mission_break(db, player_id='p', break_id=bid, action_key='action', now=NOW)
                raise RuntimeError('transaction rejected by mission validation')
        self.assertTrue(self.call(consume_mission_break, break_id=bid, action_key='action'))

    def test_server_marks_campaign_unavailable_and_admit_is_idempotent(self):
        self.campaign('a', True)
        bid = self.prepare('entry')['break_id']
        with self.db() as db, db.begin():
            db.get(AdCampaign, 'a').status = 'paused'
        for _ in range(2):
            self.assertTrue(self.call(admit_entry, placement='entry', break_id=bid, action_key='action'))
        with self.db() as db:
            scope = db.scalar(select(AdContextAction).where(AdContextAction.break_id == bid))
            self.assertEqual(scope.resolutions, {'a': 'unavailable'})

    def test_missing_reserved_asset_releases_hold_and_allows_mission(self):
        import os
        import tempfile
        from unittest.mock import patch
        from app.rewarded_ads_media import MEDIA_PREFIX
        from app.rewarded_ads_models import AdSession
        from app.rewarded_ads_service import reserved_amount

        self.campaign('a', True)
        with self.db() as db, db.begin():
            campaign = db.get(AdCampaign, 'a')
            campaign.media_url = MEDIA_PREFIX + 'a' * 32 + '.png'
            campaign.budget_nano = campaign.reward_nano = 75_000_000
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'ADS_MEDIA_ROOT': directory}):
            # Keep the actual directory empty; simulate the validation result changing
            # between reservation and the next offer without touching host files.
            target = 'app.rewarded_ads_service.validate_media_url'
            with patch(target):
                bid = self.prepare(allow_credits=True)['break_id']
                self.call(offer_for_break, break_id=bid, allow_credits=True)
                sid = self.call(start_for_break, break_id=bid, campaign_id='a', allow_credits=True)['session_id']
            self.assertIsNone(self.call(offer_for_break, break_id=bid, allow_credits=True)['offer'])
            self.assertTrue(self.call(consume_mission_break, break_id=bid, action_key='action', allow_credits=True))
            with self.db() as db:
                self.assertEqual(db.get(AdSession, sid).status, 'cancelled')
                self.assertEqual(reserved_amount(db, 'a', NOW), 0)
                self.assertEqual(db.get(AdCampaign, 'a').spent_nano, 0)

    def test_admitted_entry_is_not_reissued_after_playback_ttl(self):
        self.campaign('a', True)
        original = self.prepare('entry')
        bid = original['break_id']
        self.call(offer_for_break, placement='entry', break_id=bid)
        session = self.call(start_for_break, placement='entry', break_id=bid, campaign_id='a')
        self.finish(session['session_id'])
        self.assertTrue(self.call(admit_entry, placement='entry', break_id=bid, action_key='action',
                                  now=NOW + timedelta(seconds=2)))
        reopened = self.prepare('entry', now=NOW + timedelta(hours=1))
        self.assertEqual(reopened, original | {'admitted': True})

    def test_expiry_invalidates_previous_scope_and_rotation_wraps(self):
        self.campaign('a', True)
        self.campaign('b', True)
        old = self.prepare()['break_id']
        self.assertEqual(self.call(offer_for_break, break_id=old)['offer']['campaign_id'], 'a')
        second = self.call(prepare, action_key='next-action', language='ru')['break_id']
        self.assertEqual(self.call(offer_for_break, break_id=second)['offer']['campaign_id'], 'b')
        third = self.call(prepare, action_key='third-action', language='ru')['break_id']
        self.assertEqual(self.call(offer_for_break, break_id=third)['offer']['campaign_id'], 'a')
        later = NOW + timedelta(minutes=30)
        new = self.prepare(now=later)['break_id']
        self.assertNotEqual(new, old)
        with self.assertRaises(AdsError):
            self.call(start_for_break, break_id=old, campaign_id='a', now=later)
        self.assertEqual(self.call(offer_for_break, break_id=new, now=later)['offer']['campaign_id'], 'a')
