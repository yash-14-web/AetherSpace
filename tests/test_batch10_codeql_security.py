"""
Batch 10: PR #1 CodeQL Security Audit Remediation Tests (Alerts #56-#104).
Validates Priority 1 genuine fixes, Priority 2 XSS/redirect hardenings,
and Priority 3 SVG/Docs/Settings/DOM hygiene without weakening existing behavior.
"""

import re
import time
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from django.conf import settings as django_settings
from django.contrib.auth import get_user_model
from django.test import Client, TestCase
from django.urls import reverse
from django.utils import timezone

from bugs.models import Bug
from calendars.models import CalendarCategory, CalendarEvent, EventStatus
from core.docs_engine import (
    _inject_details_markdown_attr,
    _strip_markdown_noise,
    get_internal_doc_by_path,
    render_markdown_document,
)
from core.models import ModuleStatus
from core.utils import validate_svg_bytes
from meetings.governance import restrict_user_meet_access
from meetings.models import CallSession, CallStatus, Meeting, MeetingStatus, MeetingType
from workspaces.models import MembershipStatus, Workspace, WorkspaceMembership, WorkspaceRole
from workspaces.views import _get_github_links

User = get_user_model()
BASE_DIR = Path(django_settings.BASE_DIR)


class Batch10CodeQLBackendSecurityTests(TestCase):
    """Focused backend regression checks for PR #1 CodeQL findings."""

    def setUp(self):
        self.admin = User.objects.create_user(
            email="b10admin@aetherspace.dev",
            username="b10admin",
            password="StrongPassword123!",
            role="ADMIN",
            is_active=True,
            is_verified=True,
            approval_status="APPROVED",
        )
        self.member = User.objects.create_user(
            email="b10member@aetherspace.dev",
            username="b10member",
            password="StrongPassword123!",
            role="CONTRIBUTOR",
            is_active=True,
            is_verified=True,
            approval_status="APPROVED",
        )
        self.workspace = Workspace.objects.create(
            name="Batch10 Workspace",
            slug="batch10-ws",
            owner=self.admin,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.admin,
            role=WorkspaceRole.ADMIN,
            status=MembershipStatus.ACTIVE,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=self.member,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE,
        )
        ModuleStatus.objects.update_or_create(
            module_key="meetings",
            defaults={"name": "Meet Hub", "status": "AVAILABLE"},
        )

    def test_svg_xml_declaration_redos_and_xml_bomb_defused(self):
        """Alerts #98, #85: linear XML declaration strip and defusedxml parsing."""
        valid_svg = b'<?xml version="1.0" encoding="utf-8"?><svg xmlns="http://www.w3.org/2000/svg"><circle cx="10" cy="10" r="5"/></svg>'
        ok, err = validate_svg_bytes(valid_svg)
        self.assertTrue(ok, err)

        adversarial_redos = b"<?xml " + (b" " * 60000) + b"<svg/>"
        t0 = time.perf_counter()
        ok_redos, _ = validate_svg_bytes(adversarial_redos)
        elapsed = time.perf_counter() - t0
        self.assertFalse(ok_redos)
        self.assertLess(elapsed, 0.25)

        entity_bomb = (
            b'<?xml version="1.0"?>'
            b'<!DOCTYPE lolz [<!ENTITY lol "lol">]>'
            b'<svg xmlns="http://www.w3.org/2000/svg"><text>&lol;</text></svg>'
        )
        ok_bomb, err_bomb = validate_svg_bytes(entity_bomb)
        self.assertFalse(ok_bomb)
        self.assertIsNotNone(err_bomb)

    def test_docs_engine_redos_and_path_allowlist(self):
        """Alerts #81-#84, #94-#97: linear Markdown helpers and path isolation."""
        payloads = [
            "![" * 12000 + "alt",
            "[" * 12000 + "label",
            "<details=" * 8000,
            "# " + ("heading" + " " * 12000) + "\nbody",
        ]
        for idx, p in enumerate(payloads):
            t0 = time.perf_counter()
            _strip_markdown_noise(p)
            _inject_details_markdown_attr(p)
            elapsed = time.perf_counter() - t0
            self.assertLess(elapsed, 0.5, f"Docs payload {idx} took {elapsed:.3f}s")

        # <details markdown="1"> still injected properly and H1 title extracted
        rendered, _ = render_markdown_document("# Title\n\n<details>\n<summary>Ref</summary>\n- item\n</details>", is_internal=True)
        self.assertIn("<details", str(rendered))
        self.assertIn("<summary>Ref</summary>", str(rendered))

        # Traversal & excluded internal docs blocked cleanly
        self.assertIsNone(get_internal_doc_by_path("../aetherspace/settings.py"))
        self.assertIsNone(get_internal_doc_by_path("16_DEVELOPMENT_AND_ENHANCEMENT_TRACKER.md"))
        self.assertIsNone(get_internal_doc_by_path("CHAT_TRANSFER/MCPT_1_26-10-2026.md"))
        valid_doc = get_internal_doc_by_path("07_SECURITY_AND_PRIVACY.md")
        self.assertIsNotNone(valid_doc)

    def test_github_domain_matching_rejects_lookalike_hosts(self):
        """Alerts #90, #93: evil-github.com must not satisfy github.com validation."""
        self.workspace.github_repo_url = "https://evil-github.com/attacker/repo"
        links = self.workspace.github_links
        self.assertEqual(links["issues_url"], "")
        self.assertEqual(links["contributions_url"], "")

        with self.settings(PROJECT_REPOSITORY_URL="https://evil-github.com/attacker/repo"):
            ws_no_repo = Workspace.objects.create(name="Plain WS", slug="plain-ws", owner=self.admin)
            fallback = _get_github_links(ws_no_repo)
            self.assertFalse(fallback["configured"])

        self.workspace.github_repo_url = "https://github.com/yash-14-web/AetherSpace"
        valid_links = self.workspace.github_links
        self.assertEqual(valid_links["issues_url"], "https://github.com/yash-14-web/AetherSpace/issues")

    def test_bug_status_update_blocks_open_redirects(self):
        """Alert #86: bugs/views.py rejects //evil.com and /\\evil.com redirects."""
        bug = Bug.objects.create(
            workspace=self.workspace,
            bug_code="B-910910",
            title="Redirect check bug",
            description="desc",
            reporter=self.member,
        )
        client = Client()
        client.force_login(self.member)
        for bad_next in ("//evil.com", "/\\evil.com", "https://evil.com/phish"):
            resp = client.post(
                f"/bugs/w/{self.workspace.slug}/{bug.bug_code}/status/",
                data={"status": "IN_PROGRESS", "next": bad_next},
            )
            self.assertEqual(resp.status_code, 302)
            self.assertFalse(resp.url.startswith("//"))
            self.assertNotIn("evil.com", resp.url)

    def test_meeting_join_global_encodes_code_and_admin_revoke_uses_safe_redirect(self):
        """Alerts #87, #88, #89."""
        client = Client()
        client.force_login(self.member)
        resp = client.get("/meetings/join/", {"code": "meet-1234&evil=1 //bad"})
        self.assertEqual(resp.status_code, 302)
        self.assertTrue(resp.url.startswith(f"/meetings/w/{self.workspace.slug}/join/?code="))
        self.assertNotIn("//bad\n", resp.url)

        # Admin membership revoke safe fallback when next is external
        temp_user = User.objects.create_user(
            email="b10temp@aetherspace.dev",
            username="b10temp",
            password="StrongPassword123!",
            role="CONTRIBUTOR",
            is_active=True,
            is_verified=True,
            approval_status="APPROVED",
        )
        m = WorkspaceMembership.objects.create(
            workspace=self.workspace,
            user=temp_user,
            role=WorkspaceRole.CONTRIBUTOR,
            status=MembershipStatus.ACTIVE,
        )
        admin_client = Client()
        admin_client.force_login(self.admin)
        rev_resp = admin_client.post(
            f"/admin-panel/members/{m.id}/revoke/",
            data={"next": "https://evil.com/steal"},
        )
        self.assertEqual(rev_resp.status_code, 302)
        self.assertNotIn("evil.com", rev_resp.url)

    def test_rsvp_denial_reason_is_html_escaped(self):
        """Alerts #56, #57: restriction reason reflected in 403 is escaped."""
        xss_reason = '<script>alert("xss")</script>'
        restrict_user_meet_access(self.member, self.admin, reason=xss_reason, days=31)
        meeting = Meeting.objects.create(
            workspace=self.workspace,
            meeting_code="meet-9100-1001",
            title="Restricted Scheduled Meet",
            meeting_type=MeetingType.STANDUP,
            status=MeetingStatus.SCHEDULED,
            host=self.admin,
        )
        now = timezone.now()
        event = CalendarEvent.objects.create(
            workspace=self.workspace,
            title="Restricted Event",
            calendar_category=CalendarCategory.WORKSPACE,
            status=EventStatus.UPCOMING,
            start_at=now + timedelta(hours=1),
            end_at=now + timedelta(hours=2),
            created_by=self.admin,
            linked_meeting=meeting,
        )
        client = Client()
        client.force_login(self.member)
        with (
            patch("calendars.views.check_user_meet_access", return_value=(True, None)),
            patch("meetings.views.check_user_meet_access", return_value=(True, None)),
        ):
            r_cal = client.post(
                reverse("calendars:event_rsvp", kwargs={"slug": self.workspace.slug, "event_id": event.id}),
                data={"status": "ACCEPTED"},
            )
            r_meet = client.post(
                reverse("meetings:meeting_rsvp", kwargs={"slug": self.workspace.slug, "meeting_code": meeting.meeting_code}),
                data={"status": "ACCEPTED"},
            )
        self.assertEqual(r_cal.status_code, 403)
        self.assertNotIn(b'<script>alert("xss")</script>', r_cal.content)
        self.assertIn(b"&lt;script&gt;", r_cal.content)
        self.assertNotIn(b"&amp;lt;script&amp;gt;", r_cal.content)
        self.assertEqual(r_meet.status_code, 403)
        self.assertNotIn(b'<script>alert("xss")</script>', r_meet.content)
        self.assertIn(b"&lt;script&gt;", r_meet.content)
        self.assertNotIn(b"&amp;lt;script&amp;gt;", r_meet.content)

    def test_call_apis_mask_unexpected_exception_details(self):
        """Alerts in meetings/views.py L1574, L1592, L1612, L1630."""
        call_meeting = Meeting.objects.create(
            workspace=self.workspace,
            meeting_code="meet-9100-1002",
            title="Call Masking Meet",
            meeting_type=MeetingType.CHAT_CALL,
            status=MeetingStatus.LIVE,
            host=self.admin,
        )
        call_session = CallSession.objects.create(
            workspace=self.workspace,
            meeting=call_meeting,
            caller=self.admin,
            recipient=self.member,
            status=CallStatus.RINGING,
        )
        client = Client()
        client.force_login(self.admin)
        secret_err = RuntimeError("SELECT * FROM users WHERE password='leaked_password'")

        with patch("meetings.views.initiate_call_session", side_effect=secret_err):
            r1 = client.post(f"/meetings/w/{self.workspace.slug}/api/calls/initiate/", data={"recipient_id": str(self.member.id)})
        self.assertEqual(r1.status_code, 500)
        self.assertNotIn(b"leaked_password", r1.content)
        self.assertNotIn(b"SELECT *", r1.content)

        for ep, target_fn in (
            ("accept", "meetings.views.accept_call_session"),
            ("decline", "meetings.views.decline_call_session"),
            ("cancel", "meetings.views.cancel_call_session"),
        ):
            with patch(target_fn, side_effect=secret_err):
                r = client.post(f"/meetings/w/{self.workspace.slug}/api/calls/{call_session.id}/{ep}/")
            self.assertEqual(r.status_code, 500)
            self.assertNotIn(b"leaked_password", r.content)


class Batch10FrontendHardeningAssertionsTest(TestCase):
    """Verify JS/template DOM XSS and redirect guards are intact."""

    def test_frontend_xss_and_redirect_guards_present(self):
        chat_js = (BASE_DIR / "static" / "js" / "aether_chat_stream.js").read_text(encoding="utf-8")
        self.assertNotIn("ssrBody.innerHTML", chat_js)
        self.assertNotIn("ssrWrapper.innerHTML", chat_js)
        self.assertNotIn("DOMParser", chat_js)
        self.assertIn("DOMPurify.sanitize", chat_js)
        self.assertIn("sanitizeChatHtmlFragment", chat_js)
        self.assertIn("deletedNotice.textContent", chat_js)

        base_chat_tpl = (BASE_DIR / "templates" / "chat" / "base_chat.html").read_text(encoding="utf-8")
        self.assertIn("js/vendor/purify.min.js", base_chat_tpl)

        call_modal = (BASE_DIR / "templates" / "components" / "incoming_call_modal.html").read_text(encoding="utf-8")
        self.assertNotIn("window.location.href = data.room_url", call_modal)
        self.assertIn("parsedRoomUrl.origin === window.location.origin", call_modal)

        mermaid_tpl = (BASE_DIR / "templates" / "core" / "docs" / "_mermaid_scripts.html").read_text(encoding="utf-8")
        self.assertIn("securityLevel: 'strict'", mermaid_tpl)
        self.assertIn("sanitizeAndImportMermaidSvg", mermaid_tpl)
        self.assertIn("DOMPurify.sanitize", mermaid_tpl)
        self.assertIn("js/vendor/purify.min.js", mermaid_tpl)
        self.assertNotIn("DOMParser", mermaid_tpl)
        self.assertNotIn("stageEl.innerHTML = svg", mermaid_tpl)

        sprint_tpl = (BASE_DIR / "templates" / "tasks" / "sprint_planning.html").read_text(encoding="utf-8")
        self.assertNotIn("window.location.href='?sprint=' + this.value", sprint_tpl)
        self.assertIn("encodeURIComponent(cleanId)", sprint_tpl)


class PreReleaseBlockersRegressionTests(TestCase):
    """Targeted regression tests for BLK-01, BLK-02, and BLK-03."""

    def setUp(self):
        from tasks.models import Sprint, SprintStatus
        self.admin = User.objects.create_user(
            email="blk_admin@example.com",
            password="StrongPassword123!",
            full_name="BLK Admin",
            role="CONTRIBUTOR",
            is_active=True,
            is_verified=True,
            approval_status="APPROVED",
        )
        self.manager = User.objects.create_user(
            email="blk_manager@example.com",
            password="StrongPassword123!",
            full_name="BLK Manager",
            role="CONTRIBUTOR",
            is_active=True,
            is_verified=True,
            approval_status="APPROVED",
        )
        self.contributor = User.objects.create_user(
            email="blk_contrib@example.com",
            password="StrongPassword123!",
            full_name="BLK Contributor",
            role="CONTRIBUTOR",
            is_active=True,
            is_verified=True,
            approval_status="APPROVED",
        )
        self.workspace = Workspace.objects.create(
            name="BLK Workspace",
            slug="blk-ws",
            owner=self.admin,
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace, user=self.admin, role=WorkspaceRole.ADMIN, status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace, user=self.manager, role=WorkspaceRole.MANAGER, status=MembershipStatus.ACTIVE
        )
        WorkspaceMembership.objects.create(
            workspace=self.workspace, user=self.contributor, role=WorkspaceRole.CONTRIBUTOR, status=MembershipStatus.ACTIVE
        )
        self.sprint = Sprint.objects.create(
            workspace=self.workspace,
            name="Sprint 10",
            status=SprintStatus.ACTIVE,
        )

    def test_blk01_purify_vendor_has_no_dangling_sourcemap(self):
        purify_js = (BASE_DIR / "static" / "js" / "vendor" / "purify.min.js").read_text(encoding="utf-8")
        self.assertNotIn("sourceMappingURL=purify.min.js.map", purify_js)

    def test_blk02_bug_create_view_rbac_for_contributor_manager_and_admin(self):
        from bugs.models import Bug
        create_url = reverse("bugs:bug_create", kwargs={"slug": self.workspace.slug})
        base_payload = {
            "description": "Repro description",
            "steps_to_reproduce": "1. Open page",
            "expected_result": "Works",
            "actual_result": "Crashes",
            "status": "OPEN",
            "priority": "HIGH",
            "severity": "SEV2",
            "environment": "STAGING",
            "sprint": self.sprint.name,
        }

        # Contributor: bug creates cleanly (no NameError 500), sprint allocation stripped server-side
        c_client = Client()
        c_client.force_login(self.contributor)
        r_c = c_client.post(create_url, {**base_payload, "title": "Contrib Bug"})
        self.assertEqual(r_c.status_code, 302)
        c_bug = Bug.objects.get(workspace=self.workspace, title="Contrib Bug")
        self.assertEqual(c_bug.sprint, "")

        # Manager: bug creates cleanly and sprint assignment persists
        m_client = Client()
        m_client.force_login(self.manager)
        r_m = m_client.post(create_url, {**base_payload, "title": "Manager Bug"})
        self.assertEqual(r_m.status_code, 302)
        m_bug = Bug.objects.get(workspace=self.workspace, title="Manager Bug")
        self.assertEqual(m_bug.sprint, self.sprint.name)

        # Admin: bug creates cleanly and sprint assignment persists
        a_client = Client()
        a_client.force_login(self.admin)
        r_a = a_client.post(create_url, {**base_payload, "title": "Admin Bug"})
        self.assertEqual(r_a.status_code, 302)
        a_bug = Bug.objects.get(workspace=self.workspace, title="Admin Bug")
        self.assertEqual(a_bug.sprint, self.sprint.name)

    def test_blk03_mermaid_sanitization_without_domparser_preserves_labels(self):
        mermaid_tpl = (BASE_DIR / "templates" / "core" / "docs" / "_mermaid_scripts.html").read_text(encoding="utf-8")
        self.assertNotIn("DOMParser", mermaid_tpl)
        self.assertIn("DOMPurify.sanitize", mermaid_tpl)
        self.assertIn("replaceSanitizedForeignObjectsWithSvgText", mermaid_tpl)
        self.assertIn("htmlLabels: false", mermaid_tpl)
        self.assertIn("if (svgRoot.querySelector('foreignObject, foreignobject'))", mermaid_tpl)

    def test_legacy_inner_html_sinks_replaced_with_safe_dom_apis(self):
        """Six legacy .innerHTML assignments replaced by DOM APIs / DOMPurify (no weakened scan)."""
        tpl = BASE_DIR / "templates"
        meeting = (tpl / "meetings" / "meeting_room.html").read_text(encoding="utf-8")
        kanban = (tpl / "tasks" / "kanban_board.html").read_text(encoding="utf-8")
        detail = (tpl / "tasks" / "task_detail.html").read_text(encoding="utf-8")
        sheet = (tpl / "timetracking" / "timesheet.html").read_text(encoding="utf-8")
        for name, body in (("meeting", meeting), ("kanban", kanban), ("detail", detail), ("sheet", sheet)):
            self.assertIsNone(re.search(r"\.innerHTML\s*=", body), name)
        self.assertIn("container.replaceChildren()", meeting)
        self.assertIn("menuContainer.replaceChildren(...nodes)", kanban)
        self.assertIn("document.createElement('form')", kanban)
        self.assertIn("btn.textContent = s.label", kanban)
        self.assertIn("document.importNode", detail)
        self.assertIn("js/vendor/purify.min.js", sheet)
        self.assertIn("RETURN_DOM_FRAGMENT: true", sheet)
        self.assertIn("editor.replaceChildren()", sheet)
