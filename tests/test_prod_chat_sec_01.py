"""
Focused security regression tests for PROD-CHAT-SEC-01:
- F1: Login `next` parameter server-side validation and URL encoding.
- F2: Permissions-Policy (Jitsi-safe) and Content-Security-Policy-Report-Only headers.
- H1: Verified SHA-384 SRI hashes on external CDN scripts (Alpine.js, Three.js).
- H2: X-Robots-Tag: noindex, nofollow on auth/error responses without robots.txt Disallow.
- H3: Removal of simulated verification link UI and session leakage even in DEBUG=True.
"""

from urllib.parse import quote

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

User = get_user_model()

ALPINE_SRI = "sha384-X9kJyAubVxnP0hcA+AMMs21U445qsnqhnUF8EBlEpP3a42Kh/JwWjlv2ZcvGfphb"
THREE_SRI = "sha384-vV17nr/rMaJqmeZkFUzXLpHdQ+ME5QHKdydaqqN+3Ga39RJlNrTatJxHwGV4ml2C"


class ProdChatSec01RemediationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.password = "StrongTestPass!2026"
        self.user = User.objects.create_user(
            email="sec01.user@aetherspace.dev",
            password=self.password,
            full_name="Security Tester",
            is_verified=False,
        )

    # ------------------------------------------------------------------
    # F1: Login `next` validation & URL encoding
    # ------------------------------------------------------------------
    def test_f1_login_rejects_external_next_on_get_and_post(self):
        login_url = reverse('accounts:login')
        for malicious_next in (
            'https://evil.example/phish',
            'http://evil.example/phish',
            '//evil.example/phish',
            '/\\evil.example/phish',
            'javascript:alert(1)',
        ):
            get_resp = self.client.get(login_url, {'next': malicious_next})
            self.assertEqual(get_resp.status_code, 200)
            body = get_resp.content.decode('utf-8')
            self.assertNotIn('evil.example', body)
            self.assertNotIn('javascript:alert', body)
            self.assertNotIn('?next=', body)

            post_resp = self.client.post(login_url, {
                'contributor_id': self.user.email,
                'password': 'wrong-password',
                'next': malicious_next,
            })
            self.assertEqual(post_resp.status_code, 200)
            post_body = post_resp.content.decode('utf-8')
            self.assertNotIn('evil.example', post_body)
            self.assertNotIn('javascript:alert', post_body)

    def test_f1_login_preserves_and_urlencodes_safe_internal_next(self):
        login_url = reverse('accounts:login')
        internal_next = '/workspaces/dashboard/?tab=1&view=grid'
        encoded_next = quote(internal_next, safe='/')

        resp = self.client.get(login_url, {'next': internal_next})
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode('utf-8')
        self.assertIn(f'?next={encoded_next}', body)
        self.assertNotIn(f'?next={internal_next}"', body)

    def test_f1_authenticated_post_does_not_redirect_externally(self):
        verified_user = User.objects.create_user(
            email="sec01.verified@aetherspace.dev",
            password=self.password,
            full_name="Verified Tester",
            is_verified=True,
            approval_status='APPROVED',
        )
        login_url = reverse('accounts:login')
        resp = self.client.post(f'{login_url}?next=https://evil.example/steal', {
            'contributor_id': verified_user.email,
            'password': self.password,
            'next': 'https://evil.example/steal',
        })
        self.assertEqual(resp.status_code, 302)
        self.assertNotIn('evil.example', resp['Location'])
        self.assertEqual(resp['Location'], reverse('workspaces:dashboard'))

    # ------------------------------------------------------------------
    # F2: Permissions-Policy & CSP Report-Only
    # ------------------------------------------------------------------
    def test_f2_permissions_policy_preserves_jitsi_and_csp_is_report_only(self):
        resp = self.client.get(reverse('core:landing'))
        self.assertEqual(resp.status_code, 200)

        self.assertIn('Permissions-Policy', resp)
        pp = resp['Permissions-Policy']
        for feature in ('camera', 'microphone', 'display-capture', 'fullscreen', 'autoplay'):
            self.assertIn(f'{feature}=(self "https://meet.jit.si" "https://8x8.vc"', pp)
        for denied in ('geolocation=()', 'payment=()', 'usb=()'):
            self.assertIn(denied, pp)
        self.assertNotIn('browsing-topics', pp)

        # Report-Only only; must NOT enforce Content-Security-Policy yet
        self.assertIn('Content-Security-Policy-Report-Only', resp)
        self.assertNotIn('Content-Security-Policy', resp)
        csp = resp['Content-Security-Policy-Report-Only']
        self.assertIn("default-src 'self'", csp)
        self.assertIn('https://cdn.jsdelivr.net', csp)
        self.assertIn('https://meet.jit.si', csp)
        self.assertIn('https://8x8.vc', csp)
        self.assertIn('https://*.8x8.vc', csp)
        self.assertIn('https://*.supabase.co', csp)
        self.assertIn("frame-ancestors 'none'", csp)
        self.assertIn("form-action 'self'", csp)
        self.assertIn("object-src 'none'", csp)
        self.assertIn('wss:', csp)

    @override_settings(
        JITSI_DOMAIN='meet.custom.example',
        SUPABASE_URL='https://proj-ref.supabase.co/storage/v1',
    )
    def test_f2_security_headers_include_custom_jitsi_and_supabase_origins(self):
        resp = self.client.get(reverse('core:landing'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('"https://meet.custom.example"', resp['Permissions-Policy'])
        csp = resp['Content-Security-Policy-Report-Only']
        self.assertIn('https://meet.custom.example', csp)
        self.assertIn('https://proj-ref.supabase.co', csp)
        self.assertNotIn('/storage/v1', csp)

    # ------------------------------------------------------------------
    # H1: Verified Subresource Integrity (SRI)
    # ------------------------------------------------------------------
    def test_h1_landing_and_login_include_verified_sri_hashes(self):
        landing = self.client.get(reverse('core:landing'))
        self.assertEqual(landing.status_code, 200)
        landing_html = landing.content.decode('utf-8')
        self.assertIn(
            f'src="https://cdn.jsdelivr.net/npm/alpinejs@3.14.8/dist/cdn.min.js" '
            f'integrity="{ALPINE_SRI}" crossorigin="anonymous"',
            landing_html,
        )
        self.assertIn(
            f'src="https://cdn.jsdelivr.net/npm/three@0.147.0/build/three.min.js" '
            f'integrity="{THREE_SRI}" crossorigin="anonymous"',
            landing_html,
        )

        login = self.client.get(reverse('accounts:login'))
        self.assertEqual(login.status_code, 200)
        login_html = login.content.decode('utf-8')
        self.assertIn(
            f'integrity="{ALPINE_SRI}" crossorigin="anonymous"',
            login_html,
        )

    # ------------------------------------------------------------------
    # H2: X-Robots-Tag without blocking Googlebot in robots.txt
    # ------------------------------------------------------------------
    def test_h2_noindex_header_on_auth_and_error_pages_not_landing(self):
        for route_name in (
            'accounts:login',
            'accounts:register',
            'accounts:forgot_password',
            'accounts:verification',
        ):
            resp = self.client.get(reverse(route_name))
            self.assertEqual(resp.status_code, 200, f"Failed GET {route_name}")
            self.assertEqual(resp.get('X-Robots-Tag'), 'noindex, nofollow', route_name)

        not_found = self.client.get('/this-route-does-not-exist-sec01/')
        self.assertEqual(not_found.status_code, 404)
        self.assertEqual(not_found.get('X-Robots-Tag'), 'noindex, nofollow')

        landing = self.client.get(reverse('core:landing'))
        self.assertEqual(landing.status_code, 200)
        self.assertNotIn('X-Robots-Tag', landing)

        robots = self.client.get('/robots.txt')
        self.assertEqual(robots.status_code, 200)
        robots_text = robots.content.decode('utf-8')
        self.assertNotIn('Disallow: /auth/', robots_text)
        self.assertNotIn('Disallow: /accounts/', robots_text)

    # ------------------------------------------------------------------
    # H3: Simulated verification link removed even when DEBUG=True
    # ------------------------------------------------------------------
    def test_h3_simulated_verification_link_removed_in_debug_and_prod(self):
        verify_url = reverse('accounts:verification')
        for debug_flag in (True, False):
            cache.clear()
            with override_settings(DEBUG=debug_flag):
                post_resp = self.client.post(verify_url, {'email': self.user.email})
                self.assertEqual(post_resp.status_code, 200)
                self.assertNotIn('verify_url', post_resp.context[-1])
                self.assertNotIn('last_verify_url', self.client.session)
                self.assertNotContains(post_resp, 'Simulated Verification Link (Local Dev)')
