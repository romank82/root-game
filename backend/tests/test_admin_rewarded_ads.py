from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import admin_rewarded_ads as api
from app.db import Base
from app.rewarded_ads_models import AD_TABLES, AdRewardPool, AdSession


class AdminAdsTests(TestCase):
    def setUp(self):
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        Base.metadata.create_all(engine, tables=AD_TABLES)
        self.addCleanup(engine.dispose)
        db = sessionmaker(bind=engine)
        self.db = db
        self.super = SimpleNamespace(id='admin', username='admin', is_super_admin=True)
        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[api.get_admin_user] = lambda: self.super
        for name, value in [('SessionLocal', db), ('validate_media_url', lambda *_: None)]:
            mock = patch.object(api, name, value)
            mock.start(); self.addCleanup(mock.stop)
        mocked_audit = patch.object(api, 'write_admin_audit')
        self.audit = mocked_audit.start()
        self.addCleanup(mocked_audit.stop)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.prefix = '/api/v1/admin/ads'
        self.advertiser = self.client.post(self.prefix + '/advertisers', json={'name': 'Acme'}).json()
        now = datetime.now(timezone.utc)
        self.payload = {
            'name': 'Campaign', 'advertiser_id': self.advertiser['id'],
            'starts_at': (now-timedelta(seconds=5)).isoformat(),
            'ends_at': (now+timedelta(days=1)).isoformat(),
            'language': 'ru', 'placements': ['earn_root'], 'media_type': 'image',
            'media_url': 'https://example.com/banner.png', 'view_seconds': 10,
            'reward_nano': '10', 'player_limit': 1,
        }

    def test_shared_pool_updates_are_audited_and_cannot_erase_reserves(self):
        with self.db.begin() as db:
            db.add(AdRewardPool(id=1, budget_nano=100))
        path = self.prefix + '/pool'
        with patch.object(api, 'reward_pool_totals', return_value=(20, 30)):
            self.assertEqual(self.client.get(path).json()['available_nano'], '50')
            self.assertEqual(self.client.patch(path, json={'budget_nano': '49'}).status_code, 409)
            response = self.client.patch(path, json={'budget_nano': '50'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['available_nano'], '0')
        self.assertEqual(self.audit.call_args.kwargs['action'], 'ad_reward_pool.budget')
        self.assertEqual(self.audit.call_args.kwargs['before'], {'budget_nano': '100'})

    def test_context_placement_controls_work_in_production_without_env_flags(self):
        import os
        from dataclasses import replace
        from types import SimpleNamespace
        from unittest.mock import patch
        from app import rewarded_ads_policy as policy
        from app.config import settings

        with self.db.begin() as db:
            db.add(AdRewardPool(id=1, budget_nano=100))
        with patch('app.config.settings', replace(settings, app_env='production')), patch.dict(os.environ, {
            'REWARDED_ADS_ENTRY': '0', 'REWARDED_ADS_MISSION': '0',
        }, clear=False):
            self.assertFalse(policy.enabled('entry', SimpleNamespace(entry_enabled=None)))
            response = self.client.patch(self.prefix + '/controls', json={'entry_enabled': True, 'mission_enabled': True})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['entry_enabled'])
            self.assertTrue(response.json()['mission_enabled'])
            placements = self.client.get(self.prefix + '/placements').json()
            self.assertTrue(placements['entry'])
            self.assertTrue(placements['mission'])
            with self.db() as db:
                pool = db.get(AdRewardPool, 1)
                self.assertTrue(policy.enabled('entry', pool))
                self.assertTrue(policy.enabled('mission', pool))
            off = self.client.patch(self.prefix + '/controls', json={'entry_enabled': False})
            self.assertEqual(off.status_code, 200, off.text)
            self.assertFalse(off.json()['entry_enabled'])
            self.assertTrue(off.json()['mission_enabled'])
            self.assertFalse(self.client.get(self.prefix + '/placements').json()['entry'])
    def test_ad_controls_preserve_other_setting_and_are_audited(self):
        import os
        from dataclasses import replace
        from app.config import settings

        with self.db.begin() as db:
            db.add(AdRewardPool(id=1, budget_nano=100))
        with patch('app.config.settings', replace(settings, app_env='production')), patch.dict(os.environ, {
            'REWARDED_ADS_EARN_ROOT': '1', 'REWARDED_ADS_PRODUCTION_CREDITS': '1', 'REWARDED_ADS_CREDITS_EMERGENCY_STOP': '0',
        }):
            route = self.prefix + '/controls'
            inherited = self.client.get(self.prefix + '/pool').json()
            self.assertTrue(inherited['earn_enabled'] and inherited['credits_enabled'])
            response = self.client.patch(route, json={'credits_enabled': False})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()['earn_enabled'])
            self.assertFalse(response.json()['credits_enabled'])
            self.assertEqual(self.audit.call_args.kwargs['action'], 'ad_reward_pool.controls')
            self.assertEqual(self.client.patch(route, json={'credits_enabled': None}).status_code, 422)
            self.assertEqual(self.client.patch(route, json={}).status_code, 422)
            self.assertFalse(self.client.get(self.prefix + '/pool').json()['credits_enabled'])
            with patch.dict(os.environ, {'REWARDED_ADS_CREDITS_EMERGENCY_STOP': '1'}):
                self.assertEqual(self.client.patch(route, json={'credits_enabled': True}).status_code, 409)
                self.assertFalse(self.client.get(self.prefix + '/pool').json()['credits_enabled'])

    def test_single_campaign_can_be_loaded_for_the_admin_selector(self):
        campaign = self.client.post(self.prefix + '/campaigns', json=self.payload | {'name': 'Selected campaign'}).json()
        loaded = self.client.get(self.prefix + '/campaigns/' + campaign['id'])
        self.assertEqual(loaded.status_code, 200, loaded.text)
        self.assertEqual(loaded.json()['name'], 'Selected campaign')
        self.assertEqual(loaded.json()['advertiser_name'], 'Acme')
        self.assertIn('starts_at', loaded.json())
    def test_campaign_search_pagination_and_archive_restore(self):
        second = self.client.post(self.prefix + '/advertisers', json={'name': 'Other'}).json()
        first_campaign = self.client.post(self.prefix + '/campaigns', json=self.payload | {'name': 'Alpha launch'}).json()
        second_campaign = self.client.post(self.prefix + '/campaigns', json=self.payload | {
            'name': 'Beta launch', 'advertiser_id': second['id'],
        }).json()
        ads = self.client.get(self.prefix + '/campaigns', params={'limit': 1})
        self.assertEqual(ads.status_code, 200, ads.text)
        self.assertEqual(ads.json()['total'], 2)
        self.assertEqual(len(ads.json()['items']), 1)
        found = self.client.get(self.prefix + '/campaigns', params={'q': 'acme'}).json()
        self.assertEqual([row['id'] for row in found['items']], [first_campaign['id']])
        self.assertEqual(found['items'][0]['advertiser_name'], 'Acme')
        options = self.client.get(self.prefix + '/campaigns/options').json()['items']
        self.assertEqual({row['id'] for row in options}, {first_campaign['id'], second_campaign['id']})
        self.assertIn('advertiser_telegram_contact', options[0])

        archived = self.client.post(self.prefix + '/campaigns/' + first_campaign['id'] + '/status', json={'action': 'archive'})
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertEqual(archived.json()['status'], 'archived')
        visible = self.client.get(self.prefix + '/campaigns').json()
        self.assertEqual([row['id'] for row in visible['items']], [second_campaign['id']])
        in_archive = self.client.get(self.prefix + '/campaigns', params={'archived': 'true', 'q': 'alpha'}).json()
        self.assertEqual([row['id'] for row in in_archive['items']], [first_campaign['id']])
        self.assertNotIn(first_campaign['id'], {row['id'] for row in self.client.get(self.prefix + '/campaigns/options').json()['items']})
        # An advertiser with only archived campaigns disappears from normal choices; a new advertiser stays.
        advertisers = self.client.get(self.prefix + '/advertisers').json()
        self.assertEqual([row['id'] for row in advertisers['items']], [second['id']])
        restored = self.client.post(self.prefix + '/campaigns/' + first_campaign['id'] + '/status', json={'action': 'restore'})
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertEqual(restored.json()['status'], 'draft')
        self.assertEqual(self.client.get(self.prefix + '/campaigns').json()['total'], 2)
        self.assertEqual(self.client.get(self.prefix + '/advertisers').json()['total'], 2)

    def test_restored_archived_campaign_accepts_new_schedule_and_publishes(self):
        campaign = self.client.post(self.prefix + '/campaigns', json=self.payload).json()
        path = self.prefix + '/campaigns/' + campaign['id']
        self.assertEqual(self.client.patch(path + '/budget', json={'budget_nano': '1000'}).status_code, 200)
        self.assertEqual(self.client.post(path + '/status', json={'action': 'publish'}).json()['status'], 'active')
        self.assertEqual(self.client.post(path + '/status', json={'action': 'complete'}).json()['status'], 'completed')
        now = datetime.now(timezone.utc)
        with self.db.begin() as db:
            db.add(AdSession(
                id='ad-session-restored-history', campaign_id=campaign['id'], player_id='restored-player',
                break_id='restored-break', placement='earn_root', language='ru', reward_nano=0,
                status='completed', expires_at=now - timedelta(minutes=5), snapshot={},
                created_at=now - timedelta(hours=1), completed_at=now - timedelta(minutes=30),
            ))
        self.assertEqual(self.client.post(path + '/status', json={'action': 'archive'}).json()['status'], 'archived')
        self.assertEqual(self.client.post(path + '/status', json={'action': 'restore'}).json()['status'], 'draft')
        new_start = now + timedelta(days=1)
        new_end = now + timedelta(days=2)
        updated = self.client.put(path, json=self.payload | {
            'starts_at': new_start.isoformat(), 'ends_at': new_end.isoformat(),
        })
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(datetime.fromisoformat(updated.json()['starts_at']), new_start)
        published = self.client.post(path + '/status', json={'action': 'publish'})
        self.assertEqual(published.status_code, 200, published.text)
        self.assertEqual(published.json()['status'], 'scheduled')
        self.assertEqual(datetime.fromisoformat(published.json()['ends_at']), new_end)
    def test_archive_waits_for_live_reservations(self):
        campaign = self.client.post(self.prefix + '/campaigns', json=self.payload).json()
        path = self.prefix + '/campaigns/' + campaign['id']
        self.assertEqual(self.client.patch(path + '/budget', json={'budget_nano': '1000'}).status_code, 200)
        self.assertEqual(self.client.post(path + '/status', json={'action': 'publish'}).status_code, 200)
        self.assertEqual(self.client.post(path + '/status', json={'action': 'complete'}).status_code, 200)
        now = datetime.now(timezone.utc)
        session_id = 'ad-session-archive-test'
        with self.db.begin() as db:
            db.add(AdSession(
                id=session_id, campaign_id=campaign['id'], player_id='archive-player',
                break_id='archive-break', placement='earn_root', language='ru',
                reward_nano=10, expires_at=now + timedelta(minutes=5), snapshot={},
            ))
        self.assertEqual(self.client.post(path + '/status', json={'action': 'archive'}).status_code, 409)
        with self.db.begin() as db:
            db.get(AdSession, session_id).status = 'cancelled'
        archived = self.client.post(path + '/status', json={'action': 'archive'})
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertEqual(archived.json()['status'], 'archived')
    def test_active_and_scheduled_filters_follow_start_time(self):
        now = datetime.now(timezone.utc)
        payload = self.payload | {'name': 'Future launch', 'starts_at': (now + timedelta(hours=1)).isoformat(), 'ends_at': (now + timedelta(days=1)).isoformat()}
        campaign = self.client.post(self.prefix + '/campaigns', json=payload).json()
        path = self.prefix + '/campaigns/' + campaign['id']
        self.assertEqual(self.client.patch(path + '/budget', json={'budget_nano': '1000'}).status_code, 200)
        published = self.client.post(path + '/status', json={'action': 'publish'}).json()
        self.assertEqual(published['status'], 'scheduled')
        with patch.object(api, '_now', return_value=now + timedelta(hours=2)):
            active = self.client.get(self.prefix + '/campaigns', params={'status': 'active'}).json()['items']
            scheduled = self.client.get(self.prefix + '/campaigns', params={'status': 'scheduled'}).json()['items']
        self.assertIn(campaign['id'], [row['id'] for row in active])
        self.assertNotIn(campaign['id'], [row['id'] for row in scheduled])
        self.assertEqual(next(row for row in active if row['id'] == campaign['id'])['display_status'], 'active')
    def test_only_drafts_and_completed_campaigns_can_be_archived(self):
        campaign = self.client.post(self.prefix + '/campaigns', json=self.payload).json()
        path = self.prefix + '/campaigns/' + campaign['id']
        self.assertEqual(self.client.patch(path + '/budget', json={'budget_nano': '1000'}).status_code, 200)
        self.assertEqual(self.client.post(path + '/status', json={'action': 'publish'}).json()['status'], 'active')
        self.assertEqual(self.client.post(path + '/status', json={'action': 'archive'}).status_code, 409)
        self.assertEqual(self.client.post(path + '/status', json={'action': 'complete'}).status_code, 200)
        self.assertEqual(self.client.post(path + '/status', json={'action': 'archive'}).json()['status'], 'archived')
        self.assertEqual(self.client.post(path + '/status', json={'action': 'restore'}).json()['status'], 'draft')

    def test_contextual_placements_are_reported_only_when_available(self):
        import os
        from dataclasses import replace
        from app.config import settings

        with patch('app.config.settings', replace(settings, app_env='production')), patch.dict(os.environ, {
            'REWARDED_ADS_ENTRY': '1', 'REWARDED_ADS_MISSION': '1',
        }):
            self.assertEqual(self.client.get(self.prefix + '/placements').json(), {
                'earn_root': True, 'entry': False, 'mission': False,
            })
        with patch('app.config.settings', replace(settings, app_env='test')), patch.dict(os.environ, {
            'REWARDED_ADS_ENTRY': '1', 'REWARDED_ADS_MISSION': '0',
        }):
            self.assertEqual(self.client.get(self.prefix + '/placements').json(), {
                'earn_root': True, 'entry': True, 'mission': False,
            })
    def test_access_exposes_report_delivery_environment(self):
        import os
        from dataclasses import replace
        from app.config import settings

        with patch('app.config.settings', replace(settings, app_env='production')), patch.dict(os.environ, {
            'REWARDED_ADS_ENTRY': '0', 'REWARDED_ADS_MISSION': '0',
        }):
            self.assertFalse(self.client.get(self.prefix + '/access').json()['report_delivery'])
        with patch('app.config.settings', replace(settings, app_env='test')), patch.dict(os.environ, {
            'REWARDED_ADS_ENTRY': '0', 'REWARDED_ADS_MISSION': '0',
        }):
            self.assertTrue(self.client.get(self.prefix + '/access').json()['report_delivery'])
    def test_countries_are_served_as_iso_codes(self):
        codes = self.client.get(self.prefix + '/countries').json()['items']
        self.assertIn('RU', codes)
        self.assertEqual(codes, sorted(codes))
    def test_campaign_lifecycle_and_audit(self):
        create = self.client.post(self.prefix + '/campaigns', json=self.payload)
        self.assertEqual(create.status_code, 201, create.text)
        path = self.prefix + '/campaigns/' + create.json()['id']
        self.assertEqual(create.json()['status'], 'draft')
        self.assertEqual(self.client.post(path + '/status', json={'action': 'publish'}).status_code, 409)
        huge = '9007199254740993'
        funding = self.client.patch(path + '/budget', json={'budget_nano': huge})
        self.assertEqual(funding.status_code, 200, funding.text)
        self.assertEqual(funding.json()['budget_nano'], huge)
        activate = self.client.post(path + '/status', json={'action': 'publish'})
        self.assertEqual(activate.json()['status'], 'active')
        self.assertEqual(self.client.put(path, json=self.payload).status_code, 409)
        self.assertEqual(self.client.get(path + '/stats').json()['impressions'], 0)
        history = self.client.get(path + '/budget-history').json()
        self.assertEqual(history[0]['new_budget_nano'], huge)
        self.assertIn('ad_campaign.budget', [c.kwargs['action'] for c in self.audit.call_args_list])
        self.assertNotIn('media_url', self.audit.call_args.kwargs['after'])

    def test_invalid_input(self):
        for update in ({'reward_nano': 20}, {'countries': ['XX']}, {'required': True},
                       {'click_url': 'https://@example.com'}, {'completion_mode': 'click'},
                       {'click_url': 'https://example.com\\trusted.com'}, {'player_limit': None}):
            with self.subTest(update=update):
                response = self.client.post(self.prefix + '/campaigns', json=self.payload | update)
                self.assertEqual(response.status_code, 422, response.text)

    def test_manage_does_not_grant_budget(self):
        with patch.object(api, 'get_permission_execution_mode', return_value=None):
            response = self.client.post(self.prefix + '/campaigns', json=self.payload)
        self.assertEqual(response.status_code, 403)

    def test_budget_reduction_respects_live_reservations(self):
        create = self.client.post(self.prefix + '/campaigns', json=self.payload)
        path = self.prefix + '/campaigns/' + create.json()['id']
        with patch.object(api, 'reserved_amount', return_value=70):
            self.assertEqual(self.client.patch(path + '/budget', json={'budget_nano': '69'}).status_code, 409)
            self.assertEqual(self.client.patch(path + '/budget', json={'budget_nano': '70'}).status_code, 200)
