"""
Targeted regression tests for Final PROD-CHAT-SEC-01 Remediation:
1. P1 Access Request Modal DOM shadowing fix (`formEl.getAttribute('action')` vs `formEl.action`).
2. P1 H4 Evidence Upload Security Remediation:
   - Centralized validation (<= 5 MB, extension/MIME/magic-byte/Pillow verification, blocks HTML/JS/SVG/EXE).
   - Fail-closed private bucket (`aetherspace-private`) storage with `private:` reference prefix.
   - Storage outage (`503`) and DB-failure orphan cleanup (incl. outbox fallback outside rolled-back tx).
   - Strict authorization on retrieval endpoint (requester & Platform Admin only; anon/unrelated/workspace-only admin denied).
   - Signed URL generation (`60s` TTL, `no-store, private`) and truthful `503` on signing failure.
   - Direct `/media/evidence/` blocked (`403` even when `DEBUG=True`).
   - Safe legacy evidence attachment streaming with `nosniff` and `application/octet-stream` for unsafe legacy types.
   - Path traversal rejection and Admin Dossier non-leakage of raw storage paths.
   - Channel avatar SVG hardening (`chat/services.py` via centralized `validate_svg_bytes`).
"""

import base64
import io
import json
import os
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.storage import FileSystemStorage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from files.models import PendingStorageDeletion
from files.services import (
    MAX_EVIDENCE_FILE_SIZE_BYTES,
    PrivateStorageUploadError,
    parse_access_request_evidence_ref,
    store_access_request_evidence,
    validate_access_request_evidence,
)
from workspaces.models import (
    GlobalAccessRequest,
    MembershipStatus,
    Workspace,
    WorkspaceMembership,
    WorkspaceRole,
)

User = get_user_model()

VALID_PNG_BYTES = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+ip1sAAAAASUVORK5CYII='
)
VALID_PDF_BYTES = b'%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF\n'


class AccessRequestFormAndH4SecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.password = 'SecureTestPass!2026'

        self.requester = User.objects.create_user(
            email='h4.requester@aetherspace.dev',
            password=self.password,
            full_name='H4 Requester',
            role='CONTRIBUTOR',
            approval_status='APPROVED',
            is_verified=True,
        )
        self.platform_admin = User.objects.create_user(
            email='h4.platformadmin@aetherspace.dev',
            password=self.password,
            full_name='H4 Platform Admin',
            role='ADMIN',
            approval_status='APPROVED',
            is_verified=True,
        )
        self.ws_only_admin = User.objects.create_user(
            email='h4.wsadmin@aetherspace.dev',
            password=self.password,
            full_name='H4 Workspace Admin',
            role='CONTRIBUTOR',
            approval_status='APPROVED',
            is_verified=True,
        )
        self.unrelated_user = User.objects.create_user(
            email='h4.other@aetherspace.dev',
            password=self.password,
            full_name='H4 Unrelated',
            role='CONTRIBUTOR',
            approval_status='APPROVED',
            is_verified=True,
        )

        self.workspace = Workspace.objects.create(
            name='H4 Test Workspace',
            slug='h4-test-ws',
            owner=self.platform_admin,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.requester,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.ws_only_admin,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )

    def _base_payload(self, **overrides):
        data = {
            'workspace_id': str(self.workspace.id),
            'action': 'task.create',
            'reason': 'Need scoped access for release verification',
            'goal_description': 'Create temporary checklist task',
            'urgency': 'NORMAL',
            'requested_duration': '1_HOUR',
        }
        data.update(overrides)
        return data

    # ------------------------------------------------------------------
    # 1. Modal template / DOM action shadowing regression
    # ------------------------------------------------------------------
    def test_modal_uses_get_attribute_action_and_registered_endpoint(self):
        self.client.force_login(self.platform_admin)
        resp = self.client.get(reverse('admin_panel:workspace_requests'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        submit_url = reverse('workspaces:submit_access_request')

        self.assertIn(f'<form action="{submit_url}"', html)
        self.assertIn("formEl.getAttribute('action')", html)
        self.assertNotIn('fetch(formEl.action', html)
        self.assertIn('name="action"', html)
        self.assertNotIn('application/pdf', html)
        self.assertIn('PNG, JPG, WEBP or GIF (max 5 MB)', html)

    # ------------------------------------------------------------------
    # 2. Submission without and with valid evidence
    # ------------------------------------------------------------------
    def test_submit_without_evidence_creates_single_request(self):
        self.client.force_login(self.requester)
        with patch('files.services.SupabaseStorageService.upload_file') as mock_upload, \
                patch('notifications.email_service.send_notification_email', return_value=True):
            with self.captureOnCommitCallbacks(execute=True):
                resp = self.client.post(
                    reverse('workspaces:submit_access_request'),
                    self._base_payload(),
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['status'], 'ok')
        mock_upload.assert_not_called()
        reqs = GlobalAccessRequest.objects.filter(user=self.requester)
        self.assertEqual(reqs.count(), 1)
        self.assertEqual(reqs.first().evidence_file, '')

    def test_submit_with_valid_raster_images_stores_privately(self):
        from PIL import Image

        def _make_img_bytes(fmt):
            buf = io.BytesIO()
            Image.new('RGB', (2, 2), color=(37, 99, 235)).save(buf, format=fmt)
            return buf.getvalue()

        samples = [
            ('shot.png', _make_img_bytes('PNG'), 'image/png', '.png'),
            ('shot.jpg', _make_img_bytes('JPEG'), 'image/jpeg', '.jpg'),
            ('shot.webp', _make_img_bytes('WEBP'), 'image/webp', '.webp'),
            ('shot.gif', _make_img_bytes('GIF'), 'image/gif', '.gif'),
        ]
        self.client.force_login(self.requester)
        upload_calls = []

        def fake_upload(file_obj, workspace_id, filename, content_type, bucket, storage_path, allow_local_fallback, upsert):
            upload_calls.append({
                'bucket': bucket,
                'storage_path': storage_path,
                'content_type': content_type,
                'allow_local_fallback': allow_local_fallback,
                'upsert': upsert,
            })
            return storage_path

        with patch('files.services.SupabaseStorageService.upload_file', side_effect=fake_upload), \
                patch('notifications.email_service.send_notification_email', return_value=True):
            for idx, (fname, fbytes, mime, _ext) in enumerate(samples):
                img_file = SimpleUploadedFile(fname, fbytes, content_type=mime)
                resp = self.client.post(
                    reverse('workspaces:submit_access_request'),
                    self._base_payload(target_resource_id=f'TASK-{idx}', evidence_file=img_file),
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                )
                self.assertEqual(resp.status_code, 200, f'Expected 200 for {fname}')

        self.assertEqual(len(upload_calls), 4)
        for call in upload_calls:
            self.assertEqual(call['bucket'], 'aetherspace-private')
            self.assertFalse(call['allow_local_fallback'])
            self.assertFalse(call['upsert'])
            self.assertTrue(call['storage_path'].startswith(f'evidence/{self.requester.id}/'))

        refs = list(
            GlobalAccessRequest.objects.filter(user=self.requester)
            .order_by('target_resource_id')
            .values_list('evidence_file', flat=True)
        )
        for ref, (_fname, _fbytes, _mime, expected_ext) in zip(refs, samples):
            self.assertTrue(ref.startswith(f'private:evidence/{self.requester.id}/') and ref.endswith(expected_ext))

    # ------------------------------------------------------------------
    # 3. Validation rejects unsafe, spoofed, empty, and oversized files
    # ------------------------------------------------------------------
    def test_invalid_and_oversized_evidence_rejected_without_upload_or_row(self):
        self.client.force_login(self.requester)
        bad_files = [
            SimpleUploadedFile('xss.html', b'<html><script>alert(1)</script></html>', content_type='text/html'),
            SimpleUploadedFile('evil.js', b'alert(1)', content_type='application/javascript'),
            SimpleUploadedFile('icon.svg', b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"/>', content_type='image/svg+xml'),
            SimpleUploadedFile('run.exe', b'MZ\x90\x00dummy', content_type='application/octet-stream'),
            SimpleUploadedFile('fake.png', b'<html><script>alert(1)</script></html>', content_type='image/png'),
            SimpleUploadedFile('mismatch.png', VALID_PNG_BYTES, content_type='image/jpeg'),
            SimpleUploadedFile('empty.png', b'', content_type='image/png'),
            SimpleUploadedFile('huge.png', VALID_PNG_BYTES + (b'0' * MAX_EVIDENCE_FILE_SIZE_BYTES), content_type='image/png'),
            SimpleUploadedFile('notpdf.pdf', b'not a real pdf', content_type='application/pdf'),
            SimpleUploadedFile('proof.pdf', VALID_PDF_BYTES, content_type='application/pdf'),
            SimpleUploadedFile('disguised.png', VALID_PDF_BYTES, content_type='image/png'),
        ]

        with patch('files.services.SupabaseStorageService.upload_file') as mock_upload:
            for idx, bad_file in enumerate(bad_files):
                resp = self.client.post(
                    reverse('workspaces:submit_access_request'),
                    self._base_payload(target_resource_id=f'BAD-{idx}', evidence_file=bad_file),
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                )
                self.assertEqual(resp.status_code, 400, f'Expected 400 for {bad_file.name}')
                self.assertEqual(resp.json()['status'], 'error')

        mock_upload.assert_not_called()
        self.assertEqual(GlobalAccessRequest.objects.filter(user=self.requester).count(), 0)

    def test_filename_with_control_chars_rejected(self):
        fake = SimpleUploadedFile('evil\n.png', VALID_PNG_BYTES, content_type='image/png')
        ok, _ext, _mime, err = validate_access_request_evidence(fake)
        self.assertFalse(ok)
        self.assertIn('control characters', err)

    # ------------------------------------------------------------------
    # 4. Storage failure & DB failure orphan cleanup
    # ------------------------------------------------------------------
    def test_storage_failure_returns_503_without_creating_request(self):
        self.client.force_login(self.requester)
        png_file = SimpleUploadedFile('shot.png', VALID_PNG_BYTES, content_type='image/png')
        with patch('files.services.SupabaseStorageService.upload_file', side_effect=PrivateStorageUploadError('down')), \
                patch('notifications.email_service.send_notification_email') as mock_mail:
            resp = self.client.post(
                reverse('workspaces:submit_access_request'),
                self._base_payload(evidence_file=png_file),
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
        self.assertEqual(resp.status_code, 503)
        self.assertEqual(GlobalAccessRequest.objects.filter(user=self.requester).count(), 0)
        mock_mail.assert_not_called()

    def test_db_failure_after_upload_cleans_up_orphan_and_enqueues_outbox_on_delete_failure(self):
        self.client.force_login(self.requester)
        png_file = SimpleUploadedFile('shot.png', VALID_PNG_BYTES, content_type='image/png')
        expected_path = f'evidence/{self.requester.id}/' + ('b' * 32) + '.png'

        with patch('files.services.store_access_request_evidence', return_value=(f'private:{expected_path}', expected_path)), \
                patch('workspaces.views.GlobalAccessRequest.objects.create', side_effect=RuntimeError('db boom')), \
                patch('files.services.SupabaseStorageService.delete_file', return_value=False) as mock_del:
            resp = self.client.post(
                reverse('workspaces:submit_access_request'),
                self._base_payload(evidence_file=png_file),
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )

        self.assertEqual(resp.status_code, 500)
        self.assertEqual(GlobalAccessRequest.objects.filter(user=self.requester).count(), 0)
        mock_del.assert_called_once()
        # Outbox record must survive outside the rolled-back transaction
        self.assertTrue(
            PendingStorageDeletion.objects.filter(
                bucket='aetherspace-private',
                storage_path=expected_path,
                resolved_at__isnull=True,
            ).exists()
        )

    # ------------------------------------------------------------------
    # 5. Evidence retrieval RBAC & signed URL protection
    # ------------------------------------------------------------------
    def _create_req_with_private_evidence(self):
        obj_path = f'evidence/{self.requester.id}/' + ('c' * 32) + '.png'
        req = GlobalAccessRequest.objects.create(
            user=self.requester,
            workspace=self.workspace,
            action='task.create',
            reason='Evidence access test',
            goal_description='Verify RBAC',
            evidence_file=f'private:{obj_path}',
        )
        return req, obj_path

    def test_evidence_retrieval_rbac_and_signed_url(self):
        req, obj_path = self._create_req_with_private_evidence()
        url = reverse('workspaces:access_request_evidence', args=[req.id])
        signed = 'https://proj.supabase.co/storage/v1/object/sign/aetherspace-private/x?token=abc'

        # Anonymous browser -> redirect to login; AJAX -> 401
        self.client.logout()
        anon_html = self.client.get(url)
        self.assertEqual(anon_html.status_code, 302)
        self.assertIn('/auth/login/', anon_html['Location'])
        anon_json = self.client.get(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(anon_json.status_code, 401)

        # Unrelated authenticated user -> 403
        self.client.force_login(self.unrelated_user)
        with patch('files.services.SupabaseStorageService.create_signed_url') as mock_sign:
            self.assertEqual(self.client.get(url).status_code, 403)
            self.assertEqual(self.client.get(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest').status_code, 403)
            mock_sign.assert_not_called()

        # Workspace-only Admin (NOT Platform Admin, NOT requester) -> 403
        self.client.force_login(self.ws_only_admin)
        with patch('files.services.SupabaseStorageService.create_signed_url') as mock_sign:
            self.assertEqual(self.client.get(url).status_code, 403)
            mock_sign.assert_not_called()

        # Authorized requester -> signed URL (browser 302 + JSON 200)
        self.client.force_login(self.requester)
        with patch('files.services.SupabaseStorageService.create_signed_url', return_value=signed) as mock_sign:
            r_html = self.client.get(url)
            self.assertEqual(r_html.status_code, 302)
            self.assertEqual(r_html['Location'], signed)
            self.assertIn('no-store', r_html['Cache-Control'])

            r_json = self.client.get(url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
            self.assertEqual(r_json.status_code, 200)
            self.assertEqual(r_json.json()['url'], signed)
            self.assertEqual(r_json.json()['expires_in'], 60)
            self.assertEqual(mock_sign.call_args.kwargs['expires_in'], 60)

        # Authorized Platform Admin -> signed URL
        self.client.force_login(self.platform_admin)
        with patch('files.services.SupabaseStorageService.create_signed_url', return_value=signed):
            r_admin = self.client.get(url)
            self.assertEqual(r_admin.status_code, 302)
            self.assertEqual(r_admin['Location'], signed)

        # Signing failure -> truthful 503
        with patch('files.services.SupabaseStorageService.create_signed_url', return_value=None):
            r_fail = self.client.get(url)
            self.assertEqual(r_fail.status_code, 503)

    # ------------------------------------------------------------------
    # 6. Direct legacy /media/evidence/ blocked & safe legacy streaming
    # ------------------------------------------------------------------
    def test_direct_media_evidence_route_blocked_even_in_debug(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ev_dir = os.path.join(tmpdir, 'evidence')
            os.makedirs(ev_dir, exist_ok=True)
            with open(os.path.join(ev_dir, 'secret_shot.png'), 'wb') as fh:
                fh.write(VALID_PNG_BYTES)
            pub_dir = os.path.join(tmpdir, 'avatars')
            os.makedirs(pub_dir, exist_ok=True)
            with open(os.path.join(pub_dir, 'ok.png'), 'wb') as fh:
                fh.write(VALID_PNG_BYTES)

            blocked_urls = (
                '/media/evidence/secret_shot.png',
                '/media//evidence/secret_shot.png',
                '/media///evidence/secret_shot.png',
                '/media/./evidence/secret_shot.png',
                '/media/avatars/../evidence/secret_shot.png',
                '/media/%65vidence/secret_shot.png',
                '/media/%2f/evidence/secret_shot.png',
                '/media/\\evidence\\secret_shot.png',
                '/media//chat/secret.png',
                '/media//workspaces/secret.png',
            )
            for debug_flag in (True, False):
                with override_settings(DEBUG=debug_flag, MEDIA_ROOT=tmpdir):
                    for blocked_url in blocked_urls:
                        resp = self.client.get(blocked_url)
                        self.assertEqual(resp.status_code, 403, f'Expected 403 for {blocked_url} (DEBUG={debug_flag})')
                    # Public avatar asset still served cleanly
                    pub_resp = self.client.get('/media/avatars/ok.png')
                    try:
                        self.assertEqual(pub_resp.status_code, 200)
                    finally:
                        pub_resp.close()

    def test_legacy_evidence_served_safely_as_attachment(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            ev_dir = os.path.join(tmpdir, 'evidence')
            os.makedirs(ev_dir, exist_ok=True)
            legacy_file = os.path.join(ev_dir, 'legacy_test.html')
            with open(legacy_file, 'wb') as fh:
                fh.write(b'<script>alert(1)</script>')

            req = GlobalAccessRequest.objects.create(
                user=self.requester,
                workspace=self.workspace,
                action='task.create',
                reason='Legacy evidence test',
                goal_description='Verify safe download',
                evidence_file='evidence/legacy_test.html',
            )
            fake_storage = FileSystemStorage(location=tmpdir)
            self.client.force_login(self.platform_admin)
            with patch('workspaces.views.default_storage', fake_storage):
                resp = self.client.get(reverse('workspaces:access_request_evidence', args=[req.id]))

            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Content-Type'], 'application/octet-stream')
            self.assertIn('attachment;', resp['Content-Disposition'])
            self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')
            self.assertIn('no-store', resp['Cache-Control'])

    def test_parse_evidence_ref_blocks_traversal_and_non_evidence_paths(self):
        for bad_ref in (
            '',
            '../secret.png',
            'evidence/../../.env',
            'avatars/user.png',
            'private:evidence/../a.png',
            'private:workspaces/x/y.png',
            'evidence\\back.png',
            'evidence/sub/nested.png',
            'evidence/bad.png\x00.txt',
        ):
            kind, path = parse_access_request_evidence_ref(bad_ref)
            self.assertEqual(kind, 'invalid', f'Expected invalid for {bad_ref!r}')
            self.assertEqual(path, '')

    def test_admin_dossier_does_not_leak_raw_private_storage_path(self):
        req, obj_path = self._create_req_with_private_evidence()
        self.client.force_login(self.platform_admin)
        resp = self.client.get(reverse('admin_panel:workspace_requests'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        expected_url = reverse('workspaces:access_request_evidence', args=[req.id])
        self.assertIn(expected_url, html)
        self.assertNotIn(f'private:{obj_path}', html)

    # ------------------------------------------------------------------
    # 7. Duplicate / rate limit protections preserved with zero uploads
    # ------------------------------------------------------------------
    def test_duplicate_and_rate_limits_skip_evidence_upload(self):
        self.client.force_login(self.requester)
        with patch('files.services.SupabaseStorageService.upload_file', side_effect=lambda **kw: kw['storage_path']) as mock_up, \
                patch('notifications.email_service.send_notification_email', return_value=True):
            f1 = SimpleUploadedFile('a.png', VALID_PNG_BYTES, content_type='image/png')
            r1 = self.client.post(
                reverse('workspaces:submit_access_request'),
                self._base_payload(target_resource_id='T1', evidence_file=f1),
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(r1.status_code, 200)
            self.assertEqual(mock_up.call_count, 1)

            f_dup = SimpleUploadedFile('dup.png', VALID_PNG_BYTES, content_type='image/png')
            r_dup = self.client.post(
                reverse('workspaces:submit_access_request'),
                self._base_payload(target_resource_id='T1', evidence_file=f_dup),
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(r_dup.status_code, 409)
            self.assertEqual(mock_up.call_count, 1)

            with override_settings(ACCESS_REQUEST_RATE_LIMIT_PER_HOUR=1):
                f_lim = SimpleUploadedFile('lim.png', VALID_PNG_BYTES, content_type='image/png')
                r_lim = self.client.post(
                    reverse('workspaces:submit_access_request'),
                    self._base_payload(target_resource_id='T2', evidence_file=f_lim),
                    HTTP_X_REQUESTED_WITH='XMLHttpRequest',
                )
                self.assertEqual(r_lim.status_code, 429)
                self.assertEqual(mock_up.call_count, 1)

    # ------------------------------------------------------------------
    # 8. Related upload audit fix: channel avatar SVG validation
    # ------------------------------------------------------------------
    def test_channel_avatar_rejects_svg_onload_xss(self):
        from chat.models import Channel
        from chat.services import process_and_save_channel_avatar

        channel = Channel.objects.create(
            workspace=self.workspace,
            name='sec-channel',
            slug='sec-channel',
            created_by=self.platform_admin,
        )
        malicious_svg = SimpleUploadedFile(
            'avatar.svg',
            b'<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)"><circle r="10"/></svg>',
            content_type='image/svg+xml',
        )
        ok, msg = process_and_save_channel_avatar(channel, file_obj=malicious_svg)
        self.assertFalse(ok)
        self.assertIn('onload', msg.lower())

    # ------------------------------------------------------------------
    # 9. Final targeted corrections: legacy PDF access & reliable cleanup
    # ------------------------------------------------------------------
    def test_legacy_pdf_and_existing_private_pdf_remain_accessible(self):
        # Legacy local PDF still downloadable via authorized endpoint
        with tempfile.TemporaryDirectory() as tmpdir:
            ev_dir = os.path.join(tmpdir, 'evidence')
            os.makedirs(ev_dir, exist_ok=True)
            with open(os.path.join(ev_dir, 'legacy_doc.pdf'), 'wb') as fh:
                fh.write(VALID_PDF_BYTES)

            legacy_req = GlobalAccessRequest.objects.create(
                user=self.requester,
                workspace=self.workspace,
                action='task.create',
                reason='Legacy PDF retrieval',
                goal_description='Verify legacy access preserved',
                evidence_file='evidence/legacy_doc.pdf',
            )
            fake_storage = FileSystemStorage(location=tmpdir)
            self.client.force_login(self.platform_admin)
            with patch('workspaces.views.default_storage', fake_storage):
                resp = self.client.get(reverse('workspaces:access_request_evidence', args=[legacy_req.id]))
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp['Content-Type'], 'application/pdf')
            self.assertIn('attachment;', resp['Content-Disposition'])
            self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')
            self.assertIn('no-store', resp['Cache-Control'])

        # Pre-existing private PDF ref still parses and signs for authorized caller
        pdf_path = f'evidence/{self.requester.id}/' + ('d' * 32) + '.pdf'
        priv_req = GlobalAccessRequest.objects.create(
            user=self.requester,
            workspace=self.workspace,
            action='task.create',
            reason='Pre-correction private PDF retrieval',
            goal_description='Verify signed URL preserved',
            evidence_file=f'private:{pdf_path}',
        )
        signed = 'https://proj.supabase.co/storage/v1/object/sign/aetherspace-private/pdf?token=ok'
        with patch('files.services.SupabaseStorageService.create_signed_url', return_value=signed):
            r = self.client.get(reverse('workspaces:access_request_evidence', args=[priv_req.id]))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(r['Location'], signed)

    def test_delete_file_unconfigured_does_not_report_success_when_confirmation_required(self):
        from files.services import SupabaseStorageService, cleanup_orphaned_access_request_evidence

        obj_path = f'evidence/{self.requester.id}/' + ('e' * 32) + '.png'
        with patch('files.services.SupabaseStorageService.is_supabase_configured', return_value=False):
            # Default legacy behavior unchanged for non-requiring callers
            self.assertTrue(
                SupabaseStorageService.delete_file(obj_path, bucket='aetherspace-private', allow_local=False, enqueue_on_failure=False)
            )
            # Explicit cloud confirmation reports False and cleanup enqueues durable retry
            self.assertFalse(
                SupabaseStorageService.delete_file(
                    obj_path,
                    bucket='aetherspace-private',
                    allow_local=False,
                    enqueue_on_failure=False,
                    require_cloud_confirmation=True,
                )
            )
            self.assertFalse(cleanup_orphaned_access_request_evidence(obj_path, workspace=self.workspace))

        self.assertTrue(
            PendingStorageDeletion.objects.filter(
                bucket='aetherspace-private',
                storage_path=obj_path,
                resolved_at__isnull=True,
            ).exists()
        )

    def test_outbox_retry_keeps_private_item_unresolved_during_outage_and_protects_referenced(self):
        from django.utils import timezone
        from files.services import process_pending_storage_deletions

        orphan_path = f'evidence/{self.requester.id}/' + ('f' * 32) + '.png'
        active_path = f'evidence/{self.requester.id}/' + ('1' * 32) + '.png'
        past = timezone.now() - timezone.timedelta(minutes=5)

        GlobalAccessRequest.objects.create(
            user=self.requester,
            workspace=self.workspace,
            action='task.create',
            reason='Active evidence protection',
            goal_description='Must not be deleted by outbox',
            evidence_file=f'private:{active_path}',
        )
        orphan_entry = PendingStorageDeletion.objects.create(
            bucket='aetherspace-private',
            storage_path=orphan_path,
            workspace=self.workspace,
            attempts=1,
            next_retry_at=past,
            last_error='Initial outage',
        )
        active_entry = PendingStorageDeletion.objects.create(
            bucket='aetherspace-private',
            storage_path=active_path,
            workspace=self.workspace,
            attempts=1,
            next_retry_at=past,
            last_error='Spurious entry',
        )

        # While Supabase is unavailable, orphan stays unresolved and attempts increment; active is skipped/protected
        with patch('files.services.SupabaseStorageService.is_supabase_configured', return_value=False):
            stats_outage = process_pending_storage_deletions(limit=10)
        self.assertEqual(stats_outage['skipped_referenced'], 1)
        self.assertEqual(stats_outage['failed'], 1)
        self.assertEqual(stats_outage['resolved'], 0)
        orphan_entry.refresh_from_db()
        active_entry.refresh_from_db()
        self.assertIsNone(orphan_entry.resolved_at)
        self.assertEqual(orphan_entry.attempts, 2)
        self.assertIn('unavailable', orphan_entry.last_error.lower())
        self.assertIsNotNone(active_entry.resolved_at)
        self.assertIn('referenced', active_entry.last_error.lower())

        # Once Supabase recovers and confirms HTTP 200 delete, orphan resolves cleanly
        orphan_entry.next_retry_at = past
        orphan_entry.save(update_fields=['next_retry_at'])
        with patch('files.services.SupabaseStorageService.is_supabase_configured', return_value=True), \
                patch('files.services.requests.delete') as mock_http_del:
            mock_http_del.return_value.status_code = 200
            stats_ok = process_pending_storage_deletions(limit=10)
        self.assertEqual(stats_ok['resolved'], 1)
        orphan_entry.refresh_from_db()
        self.assertIsNotNone(orphan_entry.resolved_at)

    def test_ambiguous_upload_failure_enqueues_durable_cleanup_while_deterministic_does_not(self):
        import requests

        self.client.force_login(self.requester)

        # 1. Ambiguous network timeout -> HTTP 503, no DB row, durable PendingStorageDeletion enqueued
        png_timeout = SimpleUploadedFile('timeout.png', VALID_PNG_BYTES, content_type='image/png')
        with patch('files.services.SupabaseStorageService.is_supabase_configured', return_value=True), \
                patch('files.services.requests.post', side_effect=requests.Timeout('read timed out')), \
                patch('files.services.requests.delete', side_effect=requests.ConnectionError('still down')):
            resp_t = self.client.post(
                reverse('workspaces:submit_access_request'),
                self._base_payload(target_resource_id='AMB-1', evidence_file=png_timeout),
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
        self.assertEqual(resp_t.status_code, 503)
        self.assertEqual(GlobalAccessRequest.objects.filter(user=self.requester).count(), 0)
        self.assertEqual(
            PendingStorageDeletion.objects.filter(bucket='aetherspace-private', resolved_at__isnull=True).count(),
            1,
        )

        # 2. Deterministic HTTP 400 rejection -> HTTP 503, no DB row, NO spurious outbox row
        PendingStorageDeletion.objects.all().delete()
        png_400 = SimpleUploadedFile('bad400.png', VALID_PNG_BYTES, content_type='image/png')
        with patch('files.services.SupabaseStorageService.is_supabase_configured', return_value=True), \
                patch('files.services.requests.post') as mock_post:
            mock_post.return_value.status_code = 400
            mock_post.return_value.text = 'bad request'
            resp_400 = self.client.post(
                reverse('workspaces:submit_access_request'),
                self._base_payload(target_resource_id='DET-1', evidence_file=png_400),
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
        self.assertEqual(resp_400.status_code, 503)
        self.assertEqual(GlobalAccessRequest.objects.filter(user=self.requester).count(), 0)
        self.assertEqual(PendingStorageDeletion.objects.count(), 0)
