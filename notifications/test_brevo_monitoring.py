"""Focused tests for Phase 1C.1 Brevo Provider Monitoring (zero real network/emails)."""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from notifications.brevo_client import (
    CACHE_KEY_ACCOUNT,
    CACHE_KEY_ACCOUNT_BACKOFF,
    CACHE_KEY_LAST_FAILURE,
    CACHE_KEY_LAST_SNAPSHOT,
    CACHE_KEY_REFRESH_COOLDOWN,
    CACHE_KEY_REFRESH_LOCK,
    get_brevo_monitoring_snapshot,
)

User = get_user_model()

SAMPLE_ACCOUNT = {
    'plan': [{'type': 'free', 'credits': 289, 'creditsType': 'sendLimit'}],
    'relay': {'enabled': True, 'data': {'userName': 'SHOULD_NEVER_APPEAR'}},
    'email': 'SECRET_OWNER@example.com',
    'firstName': 'SECRET_NAME',
}
SAMPLE_AGG = {
    'requests': 11,
    'delivered': 11,
    'hardBounces': 0,
    'softBounces': 0,
    'blocked': 0,
    'invalid': 0,
    'spamReports': 0,
    'unsubscribed': 0,
    'deferred': 0,
    'error': 0,
    'opens': 34,
    'uniqueOpens': 14,
    'clicks': 7,
    'uniqueClicks': 4,
    'loadedByProxy': 0,
}
SAMPLE_DAILY = {'reports': [{'date': '2026-12-27', 'uniqueOpens': 11, 'uniqueClicks': 3}]}


@override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
    BREVO_DAILY_LIMIT=300,
    BREVO_DAILY_SOFT_LIMIT=270,
)
class BrevoClientMonitoringTests(TestCase):
    def setUp(self):
        cache.clear()

    @override_settings(BREVO_API_KEY='')
    def test_missing_api_key_returns_missing_key_status(self):
        snap = get_brevo_monitoring_snapshot(report_date='2026-12-27')
        self.assertEqual(snap['status'], 'missing_key')
        self.assertIsNone(snap['account'])
        self.assertIsNone(snap['stats'])

    @override_settings(BREVO_API_KEY='synthetic-test-key')
    def test_connected_success_and_sanitization_and_cache_hit(self):
        def fake_get(path, api_key):
            if path == '/account':
                return 200, SAMPLE_ACCOUNT, None
            if 'aggregatedReport' in path:
                return 200, SAMPLE_AGG, None
            return 200, SAMPLE_DAILY, None

        with patch('notifications.brevo_client._brevo_get', side_effect=fake_get) as m_get:
            snap1 = get_brevo_monitoring_snapshot(report_date='2026-12-27')
            self.assertEqual(snap1['status'], 'connected')
            self.assertEqual(snap1['account']['credits'], 289)
            self.assertEqual(snap1['account']['estimated_used'], 11)
            self.assertEqual(snap1['account']['utilization_pct'], 3.67)
            self.assertEqual(snap1['stats']['delivery_rate_pct'], 100.0)
            self.assertEqual(snap1['daily_stats']['unique_opens'], 11)
            # Personal/sensitive fields stripped
            self.assertNotIn('SECRET_OWNER', str(snap1))
            self.assertNotIn('SECRET_NAME', str(snap1))
            self.assertNotIn('SHOULD_NEVER_APPEAR', str(snap1))
            self.assertEqual(m_get.call_count, 3)

            # Second call hits cache (zero upstream calls)
            snap2 = get_brevo_monitoring_snapshot(report_date='2026-12-27')
            self.assertEqual(snap2['status'], 'connected')
            self.assertEqual(m_get.call_count, 3)

            # Account cache TTL is synchronized with stats cache TTL (15 minutes = 900s)
            from notifications.brevo_client import ACCOUNT_CACHE_TTL_SECONDS, STATS_CACHE_TTL_SECONDS
            self.assertEqual(ACCOUNT_CACHE_TTL_SECONDS, 900)
            self.assertEqual(STATS_CACHE_TTL_SECONDS, 900)

            # Manual refresh bypasses both account and stats caches together
            snap3 = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            self.assertEqual(snap3['status'], 'connected')
            self.assertEqual(m_get.call_count, 6)

    @override_settings(BREVO_API_KEY='synthetic-test-key')
    def test_non_free_plan_credits_not_interpreted_as_daily_quota(self):
        def fake_get(path, api_key):
            if path == '/account':
                return 200, {'plan': [{'type': 'payAsYouGo', 'credits': 5000, 'creditsType': 'sendLimit'}], 'relay': {'enabled': True}}, None
            if 'aggregatedReport' in path:
                return 200, {'requests': 0, 'delivered': 0}, None
            return 200, {'reports': []}, None

        with patch('notifications.brevo_client._brevo_get', side_effect=fake_get):
            snap = get_brevo_monitoring_snapshot(report_date='2026-12-27')
            self.assertFalse(snap['account']['credits_interpretable'])
            self.assertIsNone(snap['account']['estimated_used'])
            self.assertIsNone(snap['stats']['delivery_rate_pct'])  # zero denominator handled safely

    @override_settings(BREVO_API_KEY='synthetic-test-key')
    def test_partial_access_403_account_keeps_stats_available(self):
        def fake_get(path, api_key):
            if path == '/account':
                return 403, None, 'forbidden'
            if 'aggregatedReport' in path:
                return 200, SAMPLE_AGG, None
            return 200, SAMPLE_DAILY, None

        with patch('notifications.brevo_client._brevo_get', side_effect=fake_get):
            snap = get_brevo_monitoring_snapshot(report_date='2026-12-27')
            self.assertEqual(snap['status'], 'partial')
            self.assertIsNone(snap['account'])
            self.assertEqual(snap['stats']['requests'], 11)

    @override_settings(BREVO_API_KEY='synthetic-test-key')
    def test_rate_limit_429_and_outage_fall_back_to_last_snapshot(self):
        # Seed last snapshot
        with patch('notifications.brevo_client._brevo_get', side_effect=lambda p, k: (200, SAMPLE_ACCOUNT if p == '/account' else SAMPLE_AGG, None)):
            ok_snap = get_brevo_monitoring_snapshot(report_date='2026-12-27')
            self.assertEqual(ok_snap['status'], 'connected')

        # Expire primary caches but preserve last snapshot
        cache.delete(CACHE_KEY_ACCOUNT)
        cache.delete('brevo:stats:agg:2026-12-27:v1')
        cache.delete('brevo:stats:daily:2026-12-27:v1')

        with patch('notifications.brevo_client._brevo_get', return_value=(429, None, 'rate_limited')):
            rl_snap = get_brevo_monitoring_snapshot(report_date='2026-12-27')
            self.assertEqual(rl_snap['status'], 'rate_limited')
            self.assertTrue(rl_snap['is_stale'])
            self.assertEqual(rl_snap['stats']['requests'], 11)

        # Clear short failure backoff to test a separate independent provider outage scenario
        cache.delete(CACHE_KEY_LAST_FAILURE)
        with patch('notifications.brevo_client._brevo_get', return_value=(0, None, 'provider_unavailable')):
            down_snap = get_brevo_monitoring_snapshot(report_date='2026-12-27')
            self.assertEqual(down_snap['status'], 'cached')
            self.assertTrue(down_snap['is_stale'])

    @override_settings(BREVO_API_KEY='synthetic-test-key')
    def test_auth_error_401_without_snapshot_and_refresh_cooldown(self):
        with patch('notifications.brevo_client._brevo_get', return_value=(401, None, 'unauthorized')) as m_get:
            snap = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            self.assertEqual(snap['status'], 'unavailable')
            self.assertIn('401', snap['notice'])
            self.assertIsNone(snap['account'])
            self.assertIsNone(snap['stats'])
            self.assertTrue(cache.get(CACHE_KEY_REFRESH_COOLDOWN))
            self.assertEqual(m_get.call_count, 2)

            # Second immediate forced refresh MUST be blocked by cooldown even with NO snapshot!
            snap2 = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            self.assertTrue(snap2['cooldown_active'])
            self.assertTrue(snap2['from_cooldown'])
            self.assertEqual(snap2['status'], 'unavailable')
            self.assertIsNone(snap2['account'])
            self.assertIsNone(snap2['stats'])
            self.assertEqual(m_get.call_count, 2)  # Zero extra upstream calls

            # Non-forced GET (e.g., post-refresh redirect) also honors short failure backoff
            snap_get = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=False)
            self.assertEqual(snap_get['status'], 'unavailable')
            self.assertIsNone(snap_get['account'])
            self.assertIsNone(snap_get['stats'])
            self.assertEqual(m_get.call_count, 2)

        # Even if failure snapshot key expires while cooldown remains active, never fall through
        cache.delete(CACHE_KEY_LAST_FAILURE)
        with patch('notifications.brevo_client._brevo_get') as m_get:
            snap_empty_cd = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            self.assertTrue(snap_empty_cd['cooldown_active'])
            self.assertTrue(snap_empty_cd['from_cooldown'])
            self.assertEqual(snap_empty_cd['status'], 'unavailable')
            self.assertIsNone(snap_empty_cd['account'])
            self.assertIsNone(snap_empty_cd['stats'])
            m_get.assert_not_called()

        # Cooldown blocks immediate forced re-fetch when snapshot exists
        cache.set(CACHE_KEY_LAST_SNAPSHOT, {'status': 'connected', 'status_label': 'Connected', 'stats': {'requests': 11}}, 60)
        with patch('notifications.brevo_client._brevo_get') as m_get:
            snap_cd = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            self.assertTrue(snap_cd['cooldown_active'])
            self.assertTrue(snap_cd['from_cooldown'])
            m_get.assert_not_called()

    @override_settings(BREVO_API_KEY='synthetic-test-key')
    def test_cooldown_enforced_for_429_timeout_and_concurrent_lock_without_snapshot(self):
        # 429 with no snapshot
        with patch('notifications.brevo_client._brevo_get', return_value=(429, None, 'rate_limited')) as m_get:
            s1 = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            s2 = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            self.assertEqual(s1['status'], 'rate_limited')
            self.assertTrue(s2['cooldown_active'])
            self.assertTrue(s2['from_cooldown'])
            self.assertIsNone(s2['account'])
            self.assertIsNone(s2['stats'])
            self.assertEqual(m_get.call_count, 2)

        cache.clear()
        # Timeout / unavailable with no snapshot
        with patch('notifications.brevo_client._brevo_get', return_value=(0, None, 'provider_unavailable')) as m_get:
            t1 = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            t2 = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            self.assertEqual(t1['status'], 'unavailable')
            self.assertTrue(t2['cooldown_active'])
            self.assertTrue(t2['from_cooldown'])
            self.assertIsNone(t2['stats'])
            self.assertEqual(m_get.call_count, 2)

        cache.clear()
        # Concurrent refresh lock with NO snapshot must NOT fall through to upstream calls
        cache.set(CACHE_KEY_REFRESH_LOCK, '1', 15)
        with patch('notifications.brevo_client._brevo_get') as m_get:
            locked = get_brevo_monitoring_snapshot(report_date='2026-12-27', force_refresh=True)
            self.assertEqual(locked['status'], 'unavailable')
            self.assertEqual(locked['status_label'], 'Sync in progress')
            self.assertIsNone(locked['account'])
            self.assertIsNone(locked['stats'])
            self.assertTrue(locked['from_cooldown'])
            m_get.assert_not_called()

    @override_settings(BREVO_API_KEY='synthetic-test-key')
    def test_redis_outage_degrades_gracefully(self):
        def boom(*a, **k):
            raise RuntimeError('Redis down')

        with patch('notifications.brevo_client.cache.get', side_effect=boom), \
             patch('notifications.brevo_client.cache.set', side_effect=boom), \
             patch('notifications.brevo_client.cache.add', side_effect=boom), \
             patch('notifications.brevo_client._brevo_get', side_effect=lambda p, k: (200, SAMPLE_ACCOUNT if p == '/account' else SAMPLE_AGG, None)):
            snap = get_brevo_monitoring_snapshot(report_date='2026-12-27')
            self.assertEqual(snap['status'], 'connected')


@override_settings(
    CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}},
    BREVO_API_KEY='synthetic-test-key',
    EMAIL_DIGEST_ENABLED=False,
)
class BrevoAdminPanelHttpTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_user(
            email='admin-brevo@example.com', password='StrongPassword123!',
            full_name='Platform Admin', role='ADMIN', is_staff=True, approval_status='APPROVED',
        )
        self.contrib = User.objects.create_user(
            email='contrib-brevo@example.com', password='StrongPassword123!',
            full_name='Regular User', role='CONTRIBUTOR', approval_status='APPROVED',
        )

    def test_unauthorized_access_blocked(self):
        # Anonymous redirected
        self.assertEqual(self.client.get('/admin-panel/integrations/').status_code, 302)
        self.assertEqual(self.client.post('/admin-panel/integrations/brevo/refresh/').status_code, 302)
        # Non-admin blocked (403)
        self.client.force_login(self.contrib)
        self.assertEqual(self.client.get('/admin-panel/integrations/').status_code, 403)
        self.assertEqual(self.client.post('/admin-panel/integrations/brevo/refresh/').status_code, 403)

    def test_admin_renders_tabs_and_refreshes_via_post(self):
        self.client.force_login(self.admin)
        with patch('notifications.brevo_client._brevo_get', side_effect=lambda p, k: (200, SAMPLE_ACCOUNT if p == '/account' else (SAMPLE_AGG if 'aggregatedReport' in p else SAMPLE_DAILY), None)):
            resp = self.client.get('/admin-panel/integrations/')
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode('utf-8')
            self.assertIn('Overview', html)
            self.assertIn('Brevo', html)
            self.assertIn('AetherSpace', html)
            self.assertIn('289', html)
            self.assertIn('3.67%', html)
            self.assertIn('Refresh Brevo Stats', html)
            self.assertNotIn('SECRET_OWNER', html)

            # GET on refresh endpoint must be rejected (405)
            self.assertEqual(self.client.get('/admin-panel/integrations/brevo/refresh/').status_code, 405)

            # POST refresh succeeds and redirects
            post_resp = self.client.post('/admin-panel/integrations/brevo/refresh/')
            self.assertEqual(post_resp.status_code, 302)

    def test_failed_refresh_redirect_and_403_partial_do_not_trigger_extra_calls(self):
        self.client.force_login(self.admin)
        # 1. Failed 401 POST refresh followed by redirect GET must make only 2 calls total (not 4)
        with patch('notifications.brevo_client._brevo_get', return_value=(401, None, 'unauthorized')) as m_get:
            post_resp = self.client.post('/admin-panel/integrations/brevo/refresh/', follow=True)
            self.assertEqual(post_resp.status_code, 200)
            self.assertEqual(m_get.call_count, 2)
            html = post_resp.content.decode('utf-8')
            self.assertIn('Unavailable', html)
            # Never fabricate 0 for unavailable metrics
            self.assertNotIn('0 of 300 estimated used', html)

        cache.clear()
        # 2. Partial 403 account POST refresh followed by redirect GET must NOT re-call /account
        def partial_get(path, api_key):
            if path == '/account':
                return 403, None, 'forbidden'
            if 'aggregatedReport' in path:
                return 200, SAMPLE_AGG, None
            return 200, SAMPLE_DAILY, None

        with patch('notifications.brevo_client._brevo_get', side_effect=partial_get) as m_get:
            post_resp = self.client.post('/admin-panel/integrations/brevo/refresh/', follow=True)
            self.assertEqual(post_resp.status_code, 200)
            self.assertEqual(m_get.call_count, 3)  # /account + /agg + /daily once only
            self.assertIn('Partial access', post_resp.content.decode('utf-8'))
