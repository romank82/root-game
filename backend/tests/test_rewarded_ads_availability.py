"""Ensure default deployment does not expose new player placements."""
import os
from unittest import TestCase
from unittest.mock import patch

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app import rewarded_ads_routes as routes, rewarded_ads_context_routes as context_routes
from app.config import settings


class RewardedAdsAvailabilityTest(TestCase):
    def setUp(self):
        app = FastAPI()
        app.state.limiter = routes.limiter
        app.include_router(routes.router)
        app.include_router(context_routes.router)
        app.dependency_overrides[routes.get_current_player_id] = lambda: 'test-player'
        self.client = TestClient(app)
        patcher = patch.object(routes.ads, 'get_reward_pool', return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_default_flags_do_not_access_database(self):
        with patch.dict(os.environ, {'REWARDED_ADS_EARN_ROOT': '0', 'REWARDED_ADS_ENTRY': '0', 'REWARDED_ADS_MISSION': '0'}, clear=False), patch.object(routes, '_run') as run:
            flags = self.client.get('/api/v1/ads/availability')
            self.assertEqual(flags.json(), {'earn_root': False, 'entry': False, 'mission': False})
            payload = {'placement': 'earn_root', 'event_id': 'event', 'language': 'ru'}
            offer = self.client.post('/api/v1/ads/offers', json=payload)
            self.assertIsNone(offer.json()['offer'])
            self.assertEqual(self.client.post('/api/v1/ads/sessions', json=(payload | {'campaign_id': 'any'})).status_code, 404)
            run.assert_not_called()

    def test_other_placements_still_off_when_voluntary_enabled(self):
        with patch.dict(os.environ, {'REWARDED_ADS_EARN_ROOT': '1', 'REWARDED_ADS_ENTRY': '0', 'REWARDED_ADS_MISSION': '0'}), patch.object(routes, '_run') as run:
            self.assertEqual(self.client.get('/api/v1/ads/availability').json(), {'earn_root': True, 'entry': False, 'mission': False})
            for placement in ('entry', 'mission'):
                response = self.client.post('/api/v1/ads/offers', json={'placement': placement, 'event_id': 'event', 'language': 'ru'})
                self.assertIsNone(response.json()['offer'])
            run.assert_not_called()

    def test_context_routes_ignore_env_flags_without_admin_switch_in_production(self):
        from dataclasses import replace

        with patch('app.config.settings', replace(settings, app_env='production')), patch.dict(os.environ, {
            'REWARDED_ADS_EARN_ROOT': '0', 'REWARDED_ADS_ENTRY': '1', 'REWARDED_ADS_MISSION': '1',
        }), patch.object(context_routes, '_placement_enabled', return_value=False), patch.object(context_routes, 'SessionLocal') as db:
            self.assertEqual(self.client.get('/api/v1/ads/availability').json(), {
                'earn_root': False, 'entry': False, 'mission': False,
            })
            for placement in ('entry', 'mission'):
                response = self.client.post(f'/api/v1/ads/{placement}/prepare', json={
                    'action_id': 'action', 'language': 'ru',
                })
                self.assertEqual(response.json(), {'break_id': None})
            db.begin.assert_not_called()

    def test_enabled_context_uses_server_issued_break_through_player_routes(self):
        from dataclasses import replace

        with patch('app.config.settings', replace(settings, app_env='test')), patch.dict(os.environ, {
            'REWARDED_ADS_ENTRY': '1', 'REWARDED_ADS_MISSION': '0', 'REWARDED_ADS_ALLOW_CREDITS': '0',
        }), patch.object(context_routes, 'SessionLocal'), patch.object(context_routes.context, 'prepare', return_value={
            'break_id': 'server-break', 'admitted': False,
        }) as prepare, patch.object(routes, '_run', return_value={'offer': None}) as run, patch.object(
            context_routes.context, 'admit_entry', return_value=True,
        ) as admit:
            self.assertIs(self.client.get('/api/v1/ads/availability').json()['entry'], True)
            data = {'action_id': 'launch', 'language': 'ru'}
            self.assertEqual(self.client.post('/api/v1/ads/entry/prepare', json=data).json()['break_id'], 'server-break')
            self.assertEqual(prepare.call_args.kwargs['action_key'], 'launch')
            offer = self.client.post('/api/v1/ads/offers', json={'placement': 'entry', 'event_id': 'server-break', 'language': 'ru'})
            self.assertEqual(offer.status_code, 200)
            self.assertEqual(run.call_args.kwargs['break_id'], 'server-break')
            self.assertIs(run.call_args.kwargs['allow_credits'], False)
            response = self.client.post('/api/v1/ads/entry/admit', json={'action_id': 'launch', 'break_id': 'server-break'})
            self.assertEqual(response.json(), {'admitted': True})
            self.assertEqual(admit.call_args.kwargs['action_key'], 'launch')
            self.assertEqual(admit.call_args.kwargs['player_id'], 'test-player')

    def test_external_offer_media_uses_player_proxy(self):
        external = {'campaign_id': 'c1', 'media_url': 'https://media.example/ad.png'}
        managed = {'campaign_id': 'c2', 'media_url': '/api/v1/ads/media/' + 'a' * 32 + '.png'}
        with patch.object(routes.policy, 'enabled', return_value=True):
            for offer, expected in ((external, '/api/v1/ads/media-proxy/c1'), (managed, managed['media_url'])):
                with self.subTest(media=expected), patch.object(routes, '_run', return_value={'event_id': 'break', 'offer': offer, 'session': None}):
                    response = self.client.post('/api/v1/ads/offers', json={
                        'placement': 'entry', 'event_id': 'break', 'language': 'ru',
                    })
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['offer']['media_url'], expected)

    def test_media_proxy_marks_and_redirects_external(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        session_local = MagicMock()
        db = MagicMock()
        session_local.begin.return_value.__enter__.return_value = db
        db.get.return_value = SimpleNamespace(media_url='https://media.example/ad.png', media_type='image')
        with patch.object(routes, 'SessionLocal', session_local), \
             patch('app.rewarded_ads_media.validate_media_url'), \
             patch.object(routes.ads, 'mark_offer_media_loaded') as mark:
            response = self.client.get('/api/v1/ads/media-proxy/c1', follow_redirects=False)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.headers['location'], 'https://media.example/ad.png')
        self.assertIs(mark.call_args.args[0], db)
        self.assertEqual(mark.call_args.kwargs, {'player_id': 'test-player', 'campaign_id': 'c1'})
    def test_session_media_route_marks_and_serves_managed_file(self):
        from unittest.mock import MagicMock
        from fastapi.responses import Response

        session_local = MagicMock()
        db = object()
        session_local.begin.return_value.__enter__.return_value = db
        name = 'a' * 32 + '.png'
        with patch.object(routes, 'SessionLocal', session_local), \
             patch.object(routes.ads, 'mark_media_loaded', return_value='/api/v1/ads/media/' + name) as mark, \
             patch.object(routes, 'serve_managed_media', return_value=Response('media')) as serve:
            response = self.client.get('/api/v1/ads/sessions/local-session/media')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.content, b'media')
        self.assertIs(mark.call_args.args[0], db)
        self.assertEqual(mark.call_args.kwargs['player_id'], 'test-player')
        self.assertEqual(mark.call_args.kwargs['ad_session_id'], 'local-session')
        serve.assert_called_once_with(name)
    def test_credit_policy_is_shared_by_offer_and_completion(self):
        from dataclasses import replace

        payload = {'placement': 'earn_root', 'event_id': 'fixture-credit', 'language': 'ru'}
        for environment, live, expected in [
            ('production', '0', False), ('production', '1', True),
            ('development', '1', False), ('test', '0', True),
        ]:
            with self.subTest(environment=environment, live=live), patch('app.config.settings', replace(settings, app_env=environment)), patch.dict(os.environ, {
                'REWARDED_ADS_EARN_ROOT': '1', 'REWARDED_ADS_ALLOW_CREDITS': '1',
                'REWARDED_ADS_PRODUCTION_CREDITS': live,
            }), patch.object(routes, '_run', return_value={'offer': None}) as run:
                self.assertEqual(self.client.post('/api/v1/ads/offers', json=payload).status_code, 200)
                self.assertIs(run.call_args.kwargs['allow_credits'], expected)
                with patch.object(routes.ads, 'complete') as complete, patch.object(routes.ads, 'serialize_session', return_value={}), patch.object(routes, '_run', side_effect=lambda fn: fn(None)):
                    self.assertEqual(self.client.post('/api/v1/ads/sessions/fixture/complete').status_code, 200)
                    self.assertIs(complete.call_args.kwargs['enforce_earn_controls'], True)
                    self.assertIs(complete.call_args.kwargs['allow_credits'], expected)
