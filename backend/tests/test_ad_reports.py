from datetime import datetime, timedelta, timezone
from io import BytesIO
from unittest import TestCase
from unittest.mock import Mock, patch
from types import SimpleNamespace

import httpx
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import admin_ad_reports
from app.ad_report_delivery import (DeliveryFailure, confirm_recipient, deliver_one, enqueue,
                                    enqueue_scheduled, issue_invite, telegram_send)
from app.ad_report_models import AdReportDelivery, AdReportRecipient, AdReportSubscription, REPORT_TABLES
from app.ad_reporting import aggregate, render_report
from app.db import Base
from app.models import TelegramBotChat
from app.rewarded_ads_models import AD_TABLES, AdCampaign, AdSession, Advertiser
from app.telegram_bot import handle_start

UTC = timezone.utc
START = datetime(2026, 12, 22, tzinfo=UTC)
DAY = timedelta(days=1)


class AdReportsTests(TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine, tables=[*AD_TABLES, *REPORT_TABLES, TelegramBotChat.__table__])
        self.factory = sessionmaker(self.engine)
        with self.factory.begin() as db:
            db.add(Advertiser(id='advertiser', name='ACME'))
            db.add(AdCampaign(id='campaign', name='=1+1', advertiser_id='advertiser', status='active',
                              starts_at=START, ends_at=START + 3 * DAY, language='ru', placements=['earn_root'],
                              media_type='image', media_url='https://example.org/a.png', view_seconds=5,
                              reward_nano=100_000_000, budget_nano=300_000_000, spent_nano=100_000_000))
            db.add(TelegramBotChat(chat_id=123, notifications_enabled=True))
        # Prevent any network sends even if a test unexpectedly enters the bot call path.
        self.network = patch('app.ad_report_delivery.httpx.HTTPTransport.handle_request', side_effect=AssertionError('unexpected network'))
        self.network.start()
        self.addCleanup(self.network.stop)

    def _recipient(self):
        with self.factory.begin() as db:
            code, _ = issue_invite(db, db.get(Advertiser, 'advertiser'), 'admin', START)
        with self.factory.begin() as db:
            self.assertTrue(confirm_recipient(db, code, 123, START + timedelta(minutes=1)))
        with self.factory() as db:
            return db.scalar(select(AdReportRecipient.id))

    def test_private_start_confirms_once_and_never_leaks_code(self):
        with self.factory.begin() as db:
            code, _ = issue_invite(db, db.get(Advertiser, 'advertiser'), 'admin', START)
        with patch('app.telegram_bot.send_message') as send, patch('app.ad_report_delivery.now_utc', return_value=START):
            with self.factory.begin() as db:
                handle_start(db, {'chat': {'id': -1, 'type': 'group'}, 'from': {'id': 123}}, 'adreport_' + code)
                send.assert_not_called()
                handle_start(db, {'chat': {'id': 123, 'type': 'private'}, 'from': {'id': 123}}, 'adreport_' + code)
                self.assertNotIn(code, str(send.call_args))
            with self.factory.begin() as db:
                self.assertFalse(confirm_recipient(db, code, 456, START))
                self.assertIsNotNone(db.scalar(select(AdReportRecipient.id)))

    def test_utc_aggregates_and_period_boundaries(self):
        with self.factory.begin() as db:
            for i, (player, at, reward) in enumerate([('player1', START, 100_000_000),
                                                       ('player1', START + timedelta(hours=5), 0),
                                                       ('player2', START + DAY, 0)]):
                db.add(AdSession(id=f's{i}', campaign_id='campaign', break_id=f'b{i}', player_id=player,
                                 language='ru', country='RU', placement='earn_root', status='completed',
                                 reward_nano=reward, expires_at=at + DAY, impression_at=at,
                                 completed_at=at + timedelta(minutes=1), clicked_at=at, snapshot={}))
        with self.factory() as db:
            data = aggregate(db, db.get(AdCampaign, 'campaign'), START, START + DAY, START + 2 * DAY)
        self.assertEqual((data['impressions'], data['unique_viewers'], data['completed'], data['clicks']), (2, 1, 2, 2))
        self.assertEqual(data['period_spent_nano'], '100000000')
        self.assertEqual(data['remaining_nano'], '200000000')
        self.assertEqual(data['completion_rate'], 1)
        self.assertEqual(data['by_country'][0]['label'], 'RU')
        self.assertNotIn('player1', str(data))

    def test_periodic_jobs_duplicate_safe_and_final_after_settlement(self):
        recipient_id = self._recipient()
        with self.factory.begin() as db:
            for freq in ('daily', 'weekly', 'monthly', 'final'):
                db.add(AdReportSubscription(id=freq, campaign_id='campaign', recipient_id=recipient_id,
                                            frequency=freq, format='xlsx', enabled=True, cursor_at=START))
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, START + DAY), 1)
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, START + DAY), 0)
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, START + 4 * DAY), 5)
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, START + 4 * DAY), 0)
            self.assertEqual(len(db.scalars(select(AdReportDelivery)).all()), 6)

    def test_periodic_schedule_stops_at_explicit_early_completion(self):
        recipient_id = self._recipient()
        closes = START + timedelta(hours=12)
        with self.factory.begin() as db:
            campaign = db.get(AdCampaign, 'campaign')
            campaign.status = 'completed'
            campaign.updated_at = closes
            db.add(AdReportSubscription(id='early', campaign_id=campaign.id, recipient_id=recipient_id,
                                        frequency='daily', format='xlsx', enabled=True, cursor_at=START))
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, START + DAY), 1)
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, START + 4 * DAY), 0)
            job = db.scalar(select(AdReportDelivery))
            self.assertEqual(job.period_end.replace(tzinfo=UTC), closes)

    def test_queue_preview_neither_persists_jobs_nor_advances_subscription(self):
        from app.ad_report_delivery import preview_queue

        recipient_id = self._recipient()
        with self.factory.begin() as db:
            db.add(AdReportSubscription(id='preview', campaign_id='campaign', recipient_id=recipient_id,
                                        frequency='daily', format='xlsx', enabled=True, cursor_at=START))
        for _ in range(2):
            self.assertEqual(preview_queue(self.factory, START + DAY), (1, {'xlsx': 1}))
        with self.factory.begin() as db:
            self.assertIsNone(db.scalar(select(AdReportDelivery.id)))
            self.assertEqual(db.get(AdReportSubscription, 'preview').cursor_at.replace(tzinfo=UTC), START)
            self.assertEqual(enqueue_scheduled(db, START + DAY), 1)
        self.assertEqual(preview_queue(self.factory, START + DAY), (0, {'xlsx': 1}))

    def test_final_waits_for_live_reservation_and_revocation_prevents_send(self):
        recipient_id = self._recipient()
        with self.factory.begin() as db:
            db.add(AdReportSubscription(id='final', campaign_id='campaign', recipient_id=recipient_id,
                                        frequency='final', format='xlsx', enabled=True, cursor_at=START))
            db.add(AdSession(id='active', campaign_id='campaign', break_id='join', player_id='player',
                             language='ru', placement='earn_root', status='reserved', reward_nano=0,
                             expires_at=START + 4 * DAY, snapshot={}))
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, START + 3 * DAY), 0)
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, START + 4 * DAY), 1)
            db.get(AdReportRecipient, recipient_id).revoked_at = START + 4 * DAY
        sender = Mock()
        with patch('app.ad_report_delivery.now_utc', return_value=START + 4 * DAY):
            self.assertTrue(deliver_one(self.factory, sender, Mock()))
        sender.assert_not_called()
        with self.factory() as db:
            job = db.scalar(select(AdReportDelivery))
            self.assertEqual((job.status, job.error_code), ('failed', 'recipient_not_authorized'))


    def test_final_includes_settlement_after_worker_tick_was_sampled(self):
        recipient_id = self._recipient()
        tick = START + DAY
        paid_at = tick + timedelta(seconds=1)
        with self.factory.begin() as db:
            campaign = db.get(AdCampaign, 'campaign')
            campaign.status = 'completed'
            db.add(AdReportSubscription(id='final-race', campaign_id=campaign.id, recipient_id=recipient_id,
                                        frequency='final', format='xlsx', enabled=True, cursor_at=START))
            db.add(AdSession(id='last-settlement', campaign_id=campaign.id, break_id='join',
                             player_id='player', language='ru', placement='earn_root', status='completed',
                             impression_at=tick - timedelta(seconds=1), completed_at=paid_at,
                             reward_nano=0, expires_at=paid_at + timedelta(minutes=1), snapshot={}))
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, tick), 1)
        with self.factory.begin() as db:
            job = db.scalar(select(AdReportDelivery))
            self.assertEqual(job.period_end.replace(tzinfo=paid_at.tzinfo), paid_at + timedelta(microseconds=1))
            self.assertEqual(enqueue_scheduled(db, tick + timedelta(minutes=1)), 0)

    def test_worker_records_success_only_once_and_passes_campaign_aggregate(self):
        recipient_id = self._recipient()
        with self.factory.begin() as db:
            campaign = db.get(AdCampaign, 'campaign')
            db.add(AdSession(id='report-view', campaign_id=campaign.id, break_id='join', player_id='private-player',
                             language='ru', placement='earn_root', status='completed', reward_nano=100_000_000,
                             impression_at=START, completed_at=START + timedelta(seconds=5),
                             expires_at=START + timedelta(minutes=1), snapshot={}))
            enqueue(db, campaign=campaign, recipient_id=recipient_id, start=START, end=START + DAY,
                    fmt='pdf', key='manual:successful', now=START + DAY)
        sender = Mock(return_value=42)
        renderer = Mock(return_value=b'test report bytes')
        tick = START + 2 * DAY
        with patch('app.ad_report_delivery.now_utc', return_value=tick):
            self.assertTrue(deliver_one(self.factory, sender, renderer))
            self.assertFalse(deliver_one(self.factory, sender, renderer))
        sender.assert_called_once_with(123, 'pdf', b'test report bytes')
        renderer.assert_called_once()
        report, fmt = renderer.call_args.args
        self.assertEqual(fmt, 'pdf')
        self.assertEqual((report['impressions'], report['completed'], report['period_spent_nano']), (1, 1, '100000000'))
        self.assertNotIn('private-player', str(report))
        with self.factory() as db:
            job = db.scalar(select(AdReportDelivery))
            self.assertEqual((job.status, job.attempts, job.telegram_message_id, job.error_code), ('sent', 1, 42, None))
            self.assertEqual(job.sent_at.replace(tzinfo=UTC), tick)

    def test_manual_delivery_and_unknown_result_never_retries(self):
        recipient_id = self._recipient()
        with self.factory.begin() as db:
            kwargs = dict(campaign=db.get(AdCampaign, 'campaign'), recipient_id=recipient_id,
                          start=START, end=START + DAY, fmt='xlsx', key='manual:one', now=START + DAY)
            one = enqueue(db, **kwargs)
            self.assertIs(enqueue(db, **kwargs), one)
            with self.assertRaises(ValueError):
                enqueue(db, **dict(kwargs, fmt='pdf'))
        sender = Mock(side_effect=DeliveryFailure('unknown', 'telegram_transport_unknown'))
        renderer = Mock(return_value=b'fake export')
        with patch('app.ad_report_delivery.now_utc', return_value=START + 2 * DAY):
            self.assertTrue(deliver_one(self.factory, sender, renderer))
            self.assertFalse(deliver_one(self.factory, sender, renderer))
        sender.assert_called_once_with(123, 'xlsx', b'fake export')
        with self.factory() as db:
            self.assertEqual(db.scalar(select(AdReportDelivery.status)), 'unknown')

    def test_revocation_during_render_prevents_delivery(self):
        recipient_id = self._recipient()
        with self.factory.begin() as db:
            enqueue(db, campaign=db.get(AdCampaign, 'campaign'), recipient_id=recipient_id,
                    start=START, end=START + DAY, fmt='xlsx', key='manual:revoked', now=START + DAY)

        def revoke_during_render(*_):
            with self.factory.begin() as db:
                db.get(AdReportRecipient, recipient_id).revoked_at = START + DAY
            return b'test report'

        sender = Mock()
        with patch('app.ad_report_delivery.now_utc', return_value=START + DAY):
            self.assertTrue(deliver_one(self.factory, sender, revoke_during_render))
        sender.assert_not_called()
        with self.factory() as db:
            job = db.scalar(select(AdReportDelivery))
            self.assertEqual((job.status, job.error_code), ('failed', 'recipient_not_authorized'))

    def test_telegram_transport_success_and_rate_limit_without_network(self):
        with patch('app.ad_report_delivery.settings', telegram_bot_token='test-token'):
            with patch('app.ad_report_delivery.httpx.HTTPTransport.handle_request') as send:
                send.return_value = httpx.Response(200, json={'ok': True, 'result': {'message_id': 8}})
                self.assertEqual(telegram_send(123, 'pdf', b'%PDF-'), 8)
                request = send.call_args.args[0]
                self.assertTrue(request.headers['content-type'].startswith('multipart/form-data;'))
                self.assertNotIn('test-token', request.read().decode())
                send.return_value = httpx.Response(429, json={'ok': False, 'error_code': 429,
                                                             'parameters': {'retry_after': 90}})
                with self.assertRaises(DeliveryFailure) as raised:
                    telegram_send(123, 'pdf', b'%PDF-')
                self.assertEqual((raised.exception.kind, raised.exception.retry_after), ('retry', 90))
                send.side_effect = httpx.ReadTimeout('secret URL')
                with self.assertRaises(DeliveryFailure) as raised:
                    telegram_send(123, 'pdf', b'%PDF-')
                self.assertEqual(raised.exception.kind, 'unknown')
                self.assertNotIn('secret URL', str(raised.exception))


    def test_manual_api_preserves_exact_request_parameters_and_checks_advertiser(self):
        from fastapi import HTTPException

        recipient_id = self._recipient()
        body = admin_ad_reports.DeliveryBody(recipient_id=recipient_id, start=START, end=START + DAY,
                                            format='xlsx', request_id='manual-id')
        actor = SimpleNamespace(id='admin', username='admin')
        with patch.object(admin_ad_reports, 'SessionLocal', self.factory), patch.object(admin_ad_reports, '_audit') as audit, patch.object(admin_ad_reports, 'delivery_available', return_value=True):
            first = admin_ad_reports.delivery(None, 'campaign', body, actor)
            self.assertEqual(admin_ad_reports.delivery(None, 'campaign', body, actor), first)
            audit.assert_called_once()
            with self.assertRaises(HTTPException) as err:
                admin_ad_reports.delivery(None, 'campaign', body.model_copy(update={'format': 'pdf'}), actor)
            self.assertEqual(err.exception.status_code, 409)
            with self.factory.begin() as db:
                db.add(Advertiser(id='other', name='Other'))
                db.flush()
                db.get(AdReportRecipient, recipient_id).advertiser_id = 'other'
            with self.assertRaises(HTTPException) as err:
                admin_ad_reports.delivery(None, 'campaign', body, actor)
            self.assertEqual(err.exception.status_code, 404)


    def test_report_delivery_endpoints_are_blocked_outside_test(self):
        from fastapi import HTTPException

        recipient_id = self._recipient()
        delivery_body = admin_ad_reports.DeliveryBody(
            recipient_id=recipient_id, start=START, end=START + DAY, format='xlsx', request_id='blocked-id')
        subscription_body = admin_ad_reports.SubscriptionBody(
            recipient_id=recipient_id, frequency='daily', format='xlsx', enabled=True)
        actor = SimpleNamespace(id='admin', username='admin')
        with patch.object(admin_ad_reports, 'delivery_available', return_value=False):
            with self.assertRaises(HTTPException) as blocked_delivery:
                admin_ad_reports.delivery(None, 'campaign', delivery_body, actor)
            self.assertEqual(blocked_delivery.exception.status_code, 409)
            with self.assertRaises(HTTPException) as blocked_subscription:
                admin_ad_reports.subscription(None, 'campaign', subscription_body, actor)
            self.assertEqual(blocked_subscription.exception.status_code, 409)
    def test_invitation_uses_configured_bot_not_production_default(self):
        from fastapi import HTTPException, Response

        actor = SimpleNamespace(id='admin')
        with patch.object(admin_ad_reports, 'SessionLocal', self.factory), patch.object(admin_ad_reports, '_audit'):
            with patch('app.telegram_bot._bot_username', return_value='CHIMERA_TEST_BOT'):
                response = Response()
                data = admin_ad_reports.invite(None, response, 'advertiser', actor)
                self.assertEqual(data['invite_url'], f"https://t.me/CHIMERA_TEST_BOT?start={data['start_payload']}")
                self.assertEqual(response.headers['Cache-Control'], 'no-store')
            with patch('app.telegram_bot._bot_username', return_value=''):
                with self.assertRaises(HTTPException) as error:
                    admin_ad_reports.invite(None, Response(), 'advertiser', actor)
                self.assertEqual(error.exception.status_code, 503)

    def test_production_worker_send_denied_before_touching_queue(self):
        from app import ad_report_delivery as worker
        from contextlib import redirect_stderr
        from io import StringIO

        for args in (['--send'], ['--send', '--delivery-id', 'fixture']):
            with self.subTest(args=args), patch('sys.argv', ['ad_report_delivery', *args]), \
                 patch.object(worker, 'settings', app_env='production', telegram_bot_token='fixture'), \
                 patch.object(worker, 'preview_queue') as preview, \
                 patch.object(worker, 'SessionLocal') as db, patch.object(worker, 'deliver_one') as send, \
                 redirect_stderr(StringIO()) as stderr, self.assertRaises(SystemExit) as caught:
                worker.main()
            self.assertEqual(caught.exception.code, 2)
            self.assertIn('APP_ENV=test', stderr.getvalue())
            preview.assert_not_called()
            db.assert_not_called()
            db.begin.assert_not_called()
            send.assert_not_called()

    def test_selected_delivery_does_not_process_other_queued_reports(self):
        recipient_id = self._recipient()
        with self.factory.begin() as db:
            common = dict(campaign=db.get(AdCampaign, 'campaign'), recipient_id=recipient_id,
                          start=START, end=START + DAY, fmt='xlsx', now=START + DAY)
            older = enqueue(db, key='manual:first', **common).id
            selected = enqueue(db, key='manual:pilot', **common).id
        sender, renderer = Mock(return_value=42), Mock(return_value=b'fixture')
        with patch('app.ad_report_delivery.now_utc', return_value=START + DAY):
            self.assertTrue(deliver_one(self.factory, sender, renderer, delivery_id=selected))
            self.assertFalse(deliver_one(self.factory, sender, renderer, delivery_id=selected))
        sender.assert_called_once_with(123, 'xlsx', b'fixture')
        with self.factory() as db:
            self.assertEqual(db.get(AdReportDelivery, older).status, 'queued')
            self.assertEqual(db.get(AdReportDelivery, selected).status, 'sent')

    def test_worker_preflight_blocks_send_without_export_dependencies(self):
        from app import ad_report_delivery as worker
        from contextlib import redirect_stderr
        from io import StringIO

        with patch('sys.argv', ['ad_report_delivery', '--send']), \
             patch.object(worker, 'settings', telegram_bot_token='fixture', app_env='test'), \
             patch.object(worker, 'preview_queue', return_value=(0, {'pdf': 1})), \
             patch('importlib.util.find_spec', return_value=None), \
             patch.object(worker, 'SessionLocal') as db, patch.object(worker, 'deliver_one') as send, \
             redirect_stderr(StringIO()) as stderr, self.assertRaises(SystemExit) as caught:
            worker.main()
        self.assertEqual(caught.exception.code, 2)
        self.assertIn('reportlab', stderr.getvalue())
        db.begin.assert_not_called()
        send.assert_not_called()

    def test_archived_campaign_is_excluded_from_reports_and_scheduled_delivery(self):
        from fastapi import HTTPException, Response

        recipient_id = self._recipient()
        with self.factory.begin() as db:
            campaign = db.get(AdCampaign, 'campaign')
            campaign.status = 'archived'
            db.add(AdReportSubscription(id='archived-sub', campaign_id=campaign.id, recipient_id=recipient_id,
                                        frequency='daily', format='xlsx', enabled=True, cursor_at=START))
        with self.factory.begin() as db:
            self.assertEqual(enqueue_scheduled(db, START + DAY), 0)
            self.assertIsNone(db.scalar(select(AdReportDelivery.id)))
        with patch.object(admin_ad_reports, 'SessionLocal', self.factory):
            with self.assertRaises(HTTPException) as error:
                admin_ad_reports.report('campaign', START, START + DAY, Response(), format=None)
            self.assertEqual(error.exception.status_code, 409)
            self.assertEqual(len(admin_ad_reports.recipients('advertiser')), 1)
            self.assertEqual(admin_ad_reports.recipients('advertiser')[0]['chat_id'], 123)
    def test_queued_report_is_not_sent_after_campaign_archiving(self):
        recipient_id = self._recipient()
        with self.factory.begin() as db:
            campaign = db.get(AdCampaign, 'campaign')
            enqueue(db, campaign=campaign, recipient_id=recipient_id, start=START, end=START + DAY,
                    fmt='xlsx', key='manual:archived', now=START + DAY)
            campaign.status = 'archived'
        sender, renderer = Mock(), Mock(return_value=b'fixture')
        with patch('app.ad_report_delivery.now_utc', return_value=START + DAY):
            self.assertTrue(deliver_one(self.factory, sender, renderer))
        sender.assert_not_called()
        with self.factory() as db:
            job = db.scalar(select(AdReportDelivery))
            self.assertEqual((job.status, job.error_code), ('failed', 'campaign_archived'))
    def test_report_json_and_download_cannot_be_cached(self):
        from fastapi import Response

        with patch.object(admin_ad_reports, 'SessionLocal', self.factory):
            response = Response()
            data = admin_ad_reports.report('campaign', START, START + DAY, response, format=None)
            self.assertEqual(data['campaign_id'], 'campaign')
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            with patch.object(admin_ad_reports, 'render_report', return_value=b'fixture'):
                download = admin_ad_reports.report('campaign', START, START + DAY, Response(), format='pdf')
            self.assertEqual(download.body, b'fixture')
            self.assertEqual(download.headers['Cache-Control'], 'no-store')
            self.assertEqual(download.headers['X-Content-Type-Options'], 'nosniff')
            self.assertIn('attachment', download.headers['Content-Disposition'])

    def test_xlsx_opens_without_formula_injection(self):
        try:
            from openpyxl import load_workbook
        except ImportError:
            self.skipTest('Optional XLSX dependency unavailable')
        with self.factory() as db:
            data = aggregate(db, db.get(AdCampaign, 'campaign'), START, START + DAY, START + 2 * DAY)
        book = load_workbook(BytesIO(render_report(data, 'xlsx')))
        self.assertEqual(book.sheetnames, ['Summary', 'By day', 'By country', 'By placement'])
        self.assertEqual(book['Summary']['B3'].value, '=1+1')
        self.assertEqual(book['Summary']['B3'].data_type, 's')

    def test_pdf_header(self):
        try:
            import reportlab  # noqa: F401
        except ImportError:
            self.skipTest('Optional PDF dependency unavailable')
        with self.factory() as db:
            data = aggregate(db, db.get(AdCampaign, 'campaign'), START, START + DAY, START + 2 * DAY)
        body = render_report(data, 'pdf')
        self.assertTrue(body.startswith(b'%PDF-'))
        self.assertGreaterEqual(body.count(b'/Type /Page'), 2)
