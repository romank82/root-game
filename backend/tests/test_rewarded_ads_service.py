import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from threading import Barrier
from unittest import TestCase
from uuid import uuid4

from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.models import GamePlayer, Wallet, WalletTransaction
from app.rewarded_ads_models import AD_TABLES, AdCampaign, AdRewardPool, AdSession, Advertiser
from app import rewarded_ads_service as service

NOW = datetime(2026, 12, 22, tzinfo=timezone.utc)


class RewardedAdsServiceTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.engine = create_engine(os.getenv('REWARDED_ADS_TEST_DATABASE_URL', 'sqlite+pysqlite:///:memory:'))
        # The PostgreSQL URL must target a disposable empty database.
        cls.tables = (GamePlayer.__table__, Wallet.__table__, WalletTransaction.__table__, *AD_TABLES)
        GamePlayer.metadata.create_all(cls.engine, tables=cls.tables)
        with Session(cls.engine) as db, db.begin():
            pool = db.get(AdRewardPool, 1)
            if pool is None:
                db.add(AdRewardPool(id=1, budget_nano=10 ** 15))
            else:
                pool.budget_nano = 10 ** 15

    @classmethod
    def tearDownClass(cls):
        cls.engine.dispose()

    def db(self):
        return Session(self.engine, autoflush=False)

    def seed(self, **overrides):
        cid = uuid4().hex
        members = [uuid4().hex, uuid4().hex]
        with self.db() as db, db.begin():
            for player in members:
                db.add(GamePlayer(id=player, status='active', country='RU'))
            db.add(Advertiser(id=cid, name='Test advertiser'))
            db.flush()
            for player in members:
                db.add(Wallet(id=player, player_id=player, currency='ROOT'))
            args = dict(id=cid, advertiser_id=cid, name='Test ad', status='active', starts_at=NOW,
                        ends_at=NOW + timedelta(hours=1), language=cid[:10], placements=['earn_root'],
                        reward_nano=75_000_000, budget_nano=75_000_000, player_limit=1,
                        media_type='image', media_url='https://example.org/ad.png', view_seconds=2)
            db.add(AdCampaign(**(args | overrides)))
        return cid, members

    def offer(self, cid, player, event='event', **flags):
        with self.db() as db, db.begin():
            return service.offer(db, player_id=player, placement='earn_root', event_id=event,
                                 language=cid[:10], now=NOW, **flags)

    def start(self, cid, player, event='event', **flags):
        with self.db() as db, db.begin():
            return service.start(db, player_id=player, campaign_id=cid, placement='earn_root',
                                 event_id=event, now=NOW, **flags).id

    def progress(self, player, sid, seconds, **flags):
        with self.db() as db, db.begin():
            row = db.get(AdSession, sid)
            if row is not None and not row.snapshot.get('media_loaded_at'):
                row.snapshot = {**row.snapshot, 'media_loaded_at': NOW.isoformat()}
            return service.serialize_session(service.progress(db, player_id=player, ad_session_id=sid,
                                 now=NOW + timedelta(seconds=seconds), **flags))

    def finish(self, player, sid, **flags):
        with self.db() as db, db.begin():
            return service.complete(db, player_id=player, ad_session_id=sid,
                                    now=NOW + timedelta(seconds=10), **flags).status

    def test_credit_only_once_and_offer_does_not_reserve(self):
        cid, (player, other) = self.seed(completion_mode='view_and_click', click_url='https://example.org/')
        self.assertIsNone(self.offer(cid, player)['offer'])
        self.assertEqual(self.offer(cid, player, 'paid', allow_credits=True)['offer']['campaign_id'], cid)
        self.assertEqual(self.offer(cid, other, allow_credits=True)['offer']['campaign_id'], cid)
        sid = self.start(cid, player, 'paid', allow_credits=True)
        self.assertEqual(sid, self.start(cid, player, 'paid', allow_credits=True))
        resumed = self.offer(cid, player, 'paid', allow_credits=True)
        self.assertNotIn('click_url', resumed['offer'])
        self.assertEqual(resumed['session']['link_url'], 'https://example.org/')
        self.assertFalse(resumed['session']['click_recorded'])
        self.assertFalse(resumed['session']['impression_recorded'])
        with self.db() as db, db.begin():
            db.get(AdCampaign, cid).click_url = 'https://other.example/'
        with self.assertRaises(service.AdsError):
            self.start(cid, other, allow_credits=True)
        self.assertTrue(self.progress(player, sid, 0, visible=True)['impression_recorded'])
        self.progress(player, sid, 2, visible=True)
        with self.assertRaises(service.AdsError):
            self.finish(player, sid, allow_credits=True)
        with self.db() as db, db.begin():
            self.assertEqual(service.click(db, player_id=player, ad_session_id=sid, now=NOW + timedelta(seconds=3)), 'https://example.org/')
        with self.assertRaises(service.AdsError):
            self.finish(player, sid)
        self.assertEqual(self.finish(player, sid, allow_credits=True), 'completed')
        self.assertEqual(self.finish(player, sid, allow_credits=True), 'completed')
        with self.db() as db:
            self.assertEqual(db.get(Wallet, player).available_balance_nano, 75_000_000)
            self.assertEqual(db.get(AdCampaign, cid).spent_nano, 75_000_000)
            self.assertEqual(db.scalar(select(func.count(WalletTransaction.id)).where(WalletTransaction.reference_id == sid)), 1)

    def test_click_is_rejected_when_campaign_only_requires_view(self):
        cid, (player, _) = self.seed(completion_mode='view', click_url='https://example.org/')
        self.assertIsNotNone(self.offer(cid, player, allow_credits=True)['offer'])
        sid = self.start(cid, player, allow_credits=True)
        self.progress(player, sid, 0, visible=True)
        with self.assertRaises(service.AdsError), self.db() as db, db.begin():
            service.click(db, player_id=player, ad_session_id=sid, now=NOW + timedelta(seconds=1))
    def test_managed_media_must_be_loaded_before_progress_counts(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.rewarded_ads_media import MEDIA_PREFIX

        name = 'c' * 32 + '.png'
        cid, (player, _) = self.seed(media_url=MEDIA_PREFIX + name)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'ADS_MEDIA_ROOT': directory}):
            (Path(directory) / name).write_bytes(b'temporary media fixture')
            self.assertIsNotNone(self.offer(cid, player, allow_credits=True)['offer'])
            sid = self.start(cid, player, allow_credits=True)
            with self.db() as db:
                self.assertEqual(service.serialize_session(db.get(AdSession, sid))['playback_url'],
                                 f'/api/v1/ads/sessions/{sid}/media')
            with self.assertRaises(service.AdsError):
                with self.db() as db, db.begin():
                    service.progress(db, player_id=player, ad_session_id=sid, visible=True, now=NOW)
            with self.db() as db, db.begin():
                service.mark_media_loaded(db, player_id=player, ad_session_id=sid, now=NOW)
            self.assertTrue(self.progress(player, sid, 0, visible=True)['impression_recorded'])
    def test_missing_managed_asset_does_not_consume_budget(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.rewarded_ads_media import MEDIA_PREFIX

        good_name, missing_name = 'a' * 32 + '.png', 'b' * 32 + '.png'
        cid, (player, other) = self.seed(media_url=MEDIA_PREFIX + good_name)
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, {'ADS_MEDIA_ROOT': directory}):
            (Path(directory) / good_name).write_bytes(b'temporary media fixture')
            self.assertIsNotNone(self.offer(cid, player, allow_credits=True)['offer'])
            with self.db() as db, db.begin():
                db.get(AdCampaign, cid).media_url = MEDIA_PREFIX + missing_name
            self.assertIsNone(self.offer(cid, other, allow_credits=True)['offer'])
            with self.assertRaises(service.AdsError):
                self.start(cid, player, allow_credits=True)
            with self.db() as db:
                self.assertEqual(service.reserved_amount(db, cid, NOW), 0)

    def test_campaign_closure_blocks_new_starts_but_not_existing_reservation(self):
        cid, (player, other) = self.seed(budget_nano=150_000_000)
        self.offer(cid, player, allow_credits=True)
        self.offer(cid, other, allow_credits=True)
        sid = self.start(cid, player, allow_credits=True)
        with self.db() as db, db.begin():
            db.get(AdCampaign, cid).status = 'completed'
        with self.assertRaises(service.AdsError):
            self.start(cid, other, allow_credits=True)
        self.assertIsNone(self.offer(cid, other, 'new', allow_credits=True)['offer'])
        self.progress(player, sid, 0, visible=True)
        self.progress(player, sid, 2, visible=True)
        self.assertEqual(self.finish(player, sid, allow_credits=True), 'completed')
        with self.db() as db:
            self.assertEqual(db.get(AdCampaign, cid).spent_nano, 75_000_000)
            self.assertEqual(db.get(Wallet, player).available_balance_nano, 75_000_000)
            self.assertEqual(db.get(Wallet, other).available_balance, 0)
            self.assertIsNone(db.get(Wallet, other).available_balance_nano)
            self.assertEqual(service.reserved_amount(db, cid, NOW), 0)

    def test_video_checks_playback_and_end(self):
        cid, (player, _) = self.seed(media_type='video', view_seconds=3, reward_nano=0)
        self.offer(cid, player)
        sid = self.start(cid, player)
        self.progress(player, sid, 0, visible=True, playing=True, position_seconds=0)
        self.progress(player, sid, 1, visible=True, playing=True, position_seconds=1)
        self.progress(player, sid, 2, visible=False, playing=False, position_seconds=1)
        self.progress(player, sid, 3, visible=True, playing=True, position_seconds=1)
        self.progress(player, sid, 4, visible=True, playing=True, position_seconds=2)
        self.assertFalse(self.progress(player, sid, 5, visible=True, playing=True, position_seconds=3)['view_completed'])
        self.assertTrue(self.progress(player, sid, 6, visible=True, playing=False, position_seconds=3, ended=True)['view_completed'])
        self.assertEqual(self.finish(player, sid), 'completed')
        with self.db() as db:
            self.assertEqual(db.scalar(select(func.count(WalletTransaction.id)).where(WalletTransaction.reference_id == sid)), 0)

    def test_video_fractional_end_with_rounded_configuration(self):
        cid, (player, _) = self.seed(media_type='video', view_seconds=10, reward_nano=0)
        self.offer(cid, player)
        sid = self.start(cid, player)
        for second in range(9):
            self.progress(player, sid, second, visible=True, playing=True, position_seconds=second)
        self.assertFalse(self.progress(player, sid, 9, visible=True, playing=True,
                                       position_seconds=9, ended=True)['view_completed'])
        self.assertTrue(self.progress(player, sid, 9.3, visible=True, playing=False,
                                      position_seconds=9.3, ended=True)['view_completed'])
        self.assertEqual(self.finish(player, sid), 'completed')

    def test_session_snapshot_survives_revision_and_expiry_releases(self):
        cid, (player, other) = self.seed()
        self.offer(cid, player, allow_credits=True)
        sid = self.start(cid, player, allow_credits=True)
        with self.db() as db, db.begin():
            campaign = db.get(AdCampaign, cid)
            campaign.view_seconds = 20
            campaign.reward_nano = 50_000_000
        self.assertTrue(self.progress(player, sid, 0, visible=True)['remaining_seconds'] == 2)
        with self.db() as db, db.begin():
            self.assertEqual(service.reserved_amount(db, cid, NOW), 75_000_000)
            self.assertEqual(service.reserved_amount(db, cid, NOW + service.TTL), 0)
            self.assertEqual(service.cancel(db, player_id=player, ad_session_id=sid, now=NOW + service.TTL).status, 'expired')
        self.assertEqual(self.offer(cid, other, allow_credits=True)['offer']['reward_nano'], '50000000')

    def test_settlement_at_expiry_releases_budget_to_next_view(self):
        cid, (player, other) = self.seed()
        self.offer(cid, player, allow_credits=True)
        sid = self.start(cid, player, allow_credits=True)
        self.progress(player, sid, 0, visible=True)
        self.progress(player, sid, 2, visible=True)
        expiry = NOW + service.TTL
        with self.db() as db, db.begin():
            result = service.complete(db, player_id=player, ad_session_id=sid, allow_credits=True, now=expiry)
            self.assertEqual(result.status, 'expired')
            self.assertEqual(service.reserved_amount(db, cid, expiry), 0)
            self.assertEqual(db.get(AdCampaign, cid).spent_nano, 0)
            self.assertIsNone(db.scalar(select(WalletTransaction.id).where(WalletTransaction.reference_id == sid)))
        with self.db() as db, db.begin():
            offer = service.offer(db, player_id=other, placement='earn_root', event_id='after-expiry',
                                  language=cid[:10], allow_credits=True, now=expiry)
            self.assertEqual(offer['offer']['campaign_id'], cid)
        with self.db() as db, db.begin():
            replacement = service.start(db, player_id=other, campaign_id=cid, placement='earn_root',
                                        event_id='after-expiry', allow_credits=True, now=expiry)
            self.assertEqual(replacement.reward_nano, 75_000_000)

    def test_shared_pool_reserve_and_credit_across_campaigns(self):
        self._check_shared_pool(concurrent=False)

    def test_concurrent_campaigns_share_last_pool_slot_on_postgresql(self):
        if self.engine.dialect.name != 'postgresql':
            self.skipTest('requires disposable PostgreSQL database')
        self._check_shared_pool(concurrent=True)

    def _check_shared_pool(self, *, concurrent):
        a, (player, _) = self.seed()
        b, (other, _) = self.seed()
        with self.db() as db, db.begin():
            pool = db.get(AdRewardPool, 1)
            previous_budget = pool.budget_nano
            spent, held = service.reward_pool_totals(db, NOW)
            pool.budget_nano = spent + held + 75_000_000
        try:
            self.assertIsNotNone(self.offer(a, player, allow_credits=True)['offer'])
            self.assertIsNotNone(self.offer(b, other, allow_credits=True)['offer'])
            barrier = Barrier(2) if concurrent else None

            def reserve(pair):
                cid, pid = pair
                if barrier:
                    barrier.wait(timeout=5)
                try:
                    return (pid, self.start(cid, pid, allow_credits=True))
                except service.AdsError:
                    return None

            pairs = [(a, player), (b, other)]
            if concurrent:
                with ThreadPoolExecutor(2) as workers:
                    results = list(workers.map(reserve, pairs))
            else:
                results = list(map(reserve, pairs))
            winners = [result for result in results if result is not None]
            self.assertEqual(len(winners), 1)
            pid, sid = winners[0]
            with self.db() as db:
                self.assertEqual(service.reward_pool_totals(db, NOW), (spent, held + 75_000_000))
            self.progress(pid, sid, 0, visible=True)
            self.progress(pid, sid, 2, visible=True)
            self.assertEqual(self.finish(pid, sid, allow_credits=True), 'completed')
            self.assertEqual(self.finish(pid, sid, allow_credits=True), 'completed')
            with self.db() as db:
                self.assertEqual(service.reward_pool_totals(db, NOW), (spent + 75_000_000, held))
        finally:
            with self.db() as db, db.begin():
                db.get(AdRewardPool, 1).budget_nano = previous_budget

    def test_shared_pool_releases_cancellation_and_expiry_across_campaigns(self):
        for release in ('cancel', 'expire'):
            with self.subTest(release=release):
                a, (first, _) = self.seed()
                b, (next_player, _) = self.seed()
                with self.db() as db, db.begin():
                    pool = db.get(AdRewardPool, 1)
                    original = pool.budget_nano
                    spent, held = service.reward_pool_totals(db, NOW)
                    pool.budget_nano = spent + held + 75_000_000
                try:
                    self.assertIsNotNone(self.offer(a, first, allow_credits=True)['offer'])
                    sid = self.start(a, first, allow_credits=True)
                    self.assertIsNone(self.offer(b, next_player, allow_credits=True)['offer'])
                    available_at = NOW if release == 'cancel' else NOW + service.TTL
                    with self.db() as db, db.begin():
                        if release == 'cancel':
                            self.assertEqual(service.cancel(db, player_id=first, ad_session_id=sid, now=NOW).status, 'cancelled')
                        offer = service.offer(db, player_id=next_player, placement='earn_root', event_id='replacement',
                                              language=b[:10], allow_credits=True, now=available_at)
                        self.assertEqual(offer['offer']['campaign_id'], b)
                    with self.db() as db, db.begin():
                        row = service.start(db, player_id=next_player, placement='earn_root', event_id='replacement',
                                            campaign_id=b, allow_credits=True, now=available_at)
                        self.assertEqual(row.reward_nano, 75_000_000)
                        self.assertEqual(service.cancel(db, player_id=next_player, ad_session_id=row.id, now=available_at).status, 'cancelled')
                finally:
                    with self.db() as db, db.begin():
                        db.get(AdRewardPool, 1).budget_nano = original

    def test_concurrent_last_reservation_on_postgresql(self):
        if self.engine.dialect.name != 'postgresql':
            self.skipTest('requires disposable PostgreSQL database')
        cid, players = self.seed()
        for player in players:
            self.offer(cid, player, allow_credits=True)
        barrier = Barrier(2)

        def run(pid):
            barrier.wait(timeout=5)
            try:
                return self.start(cid, pid, allow_credits=True)
            except service.AdsError:
                return None

        with ThreadPoolExecutor(2) as pool:
            result = list(pool.map(run, players))
        self.assertEqual(sum(sid is not None for sid in result), 1)
        with self.db() as db:
            self.assertEqual(db.scalar(select(func.count(AdSession.id)).where(AdSession.campaign_id == cid)), 1)

    def test_concurrent_completion_writes_one_credit_on_postgresql(self):
        if self.engine.dialect.name != 'postgresql':
            self.skipTest('requires disposable PostgreSQL database')
        cid, (player, _) = self.seed()
        self.offer(cid, player, allow_credits=True)
        sid = self.start(cid, player, allow_credits=True)
        self.progress(player, sid, 0, visible=True)
        self.progress(player, sid, 2, visible=True)
        barrier = Barrier(2)

        def run(_):
            barrier.wait(timeout=5)
            return self.finish(player, sid, allow_credits=True)

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(list(pool.map(run, range(2))), ['completed', 'completed'])
        with self.db() as db:
            self.assertEqual(db.get(Wallet, player).available_balance_nano, 75_000_000)
            self.assertEqual(db.get(AdCampaign, cid).spent_nano, 75_000_000)
            self.assertEqual(db.scalar(select(func.count(WalletTransaction.id)).where(WalletTransaction.reference_id == sid)), 1)

    def test_final_report_waits_for_campaign_lock_on_postgresql(self):
        if self.engine.dialect.name != 'postgresql':
            self.skipTest('requires disposable PostgreSQL database')
        from app.ad_report_delivery import enqueue_scheduled
        from app.ad_report_models import AdReportDelivery, AdReportRecipient, AdReportSubscription, REPORT_TABLES

        GamePlayer.metadata.create_all(self.engine, tables=REPORT_TABLES)
        cid, _ = self.seed(status='completed', starts_at=NOW - timedelta(days=1))
        with self.db() as db, db.begin():
            db.add(AdReportRecipient(id=cid, advertiser_id=cid, chat_id=123, confirmed_at=NOW))
            db.flush()
            db.add(AdReportSubscription(id=cid, campaign_id=cid, recipient_id=cid,
                                        frequency='final', format='xlsx', enabled=True, cursor_at=NOW))

        with self.db() as settlement, settlement.begin():
            settlement.execute(select(AdCampaign.id).where(AdCampaign.id == cid).with_for_update()).scalar_one()
            with self.db() as worker, worker.begin():
                self.assertEqual(enqueue_scheduled(worker, NOW), 0)
                self.assertIsNone(worker.scalar(select(AdReportDelivery.id).where(AdReportDelivery.campaign_id == cid)))

        with self.db() as worker, worker.begin():
            self.assertEqual(enqueue_scheduled(worker, NOW), 1)
        with self.db() as worker, worker.begin():
            self.assertEqual(enqueue_scheduled(worker, NOW), 0)
            self.assertEqual(worker.scalar(select(func.count()).select_from(AdReportDelivery)
                                          .where(AdReportDelivery.campaign_id == cid)), 1)
