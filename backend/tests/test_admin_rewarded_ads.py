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
from app.rewarded_ads_models import AD_TABLES, AdRewardPool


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
