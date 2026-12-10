"""
Shared transactional triage helper for AetherSpace Support Requests.
Used by both Master Admin Panel and Workspace-Admin Support consoles to prevent
duplicated state/activity/audit/email logic.
"""

import logging

from django.db import transaction
from django.utils import timezone

from admin_panel.permissions import get_client_ip
from admin_panel.services import AuditLogService
from core.models import (
    SupportActivity,
    SupportInternalNote,
    SupportResponse,
    SupportStatus,
)
from notifications.email_service import (
    send_support_admin_response_email,
    send_support_resolved_email,
    send_support_status_update_email,
)

logger = logging.getLogger(__name__)


def apply_support_triage_update(request, ticket, form, author_label='AetherSpace Administration'):
    """
    Atomically persist triage changes, public reply, private admin note, activity trail,
    and audit log for a SupportRequest, then dispatch non-fatal requester emails.
    """
    old_status = ticket.status
    old_status_label = ticket.get_status_display()
    old_priority = ticket.priority
    old_github = ticket.github_issue_url

    new_status = form.cleaned_data['status']
    new_priority = form.cleaned_data['priority']
    new_github = form.cleaned_data['github_issue_url']
    new_resolution = form.cleaned_data['resolution_summary']
    public_reply = form.cleaned_data['public_response']
    private_note_text = form.cleaned_data['private_note']

    created_response = None
    status_changed = (new_status != old_status)

    with transaction.atomic():
        ticket.status = new_status
        ticket.priority = new_priority
        ticket.github_issue_url = new_github
        ticket.resolution_summary = new_resolution
        if new_status in (SupportStatus.RESOLVED, SupportStatus.CLOSED) and not ticket.resolved_at:
            ticket.resolved_at = timezone.now()
        ticket.save()

        if status_changed:
            SupportActivity.objects.create(
                support_request=ticket,
                actor=request.user,
                action=f"Status updated {old_status_label} -> {ticket.get_status_display()}",
            )
        if new_priority != old_priority:
            SupportActivity.objects.create(
                support_request=ticket,
                actor=request.user,
                action=f"Priority updated {old_priority} -> {new_priority}",
            )
        if new_github != old_github:
            SupportActivity.objects.create(
                support_request=ticket,
                actor=request.user,
                action="GitHub Issue URL linked manually" if new_github else "GitHub Issue URL cleared",
            )
        if public_reply:
            created_response = SupportResponse.objects.create(
                support_request=ticket,
                author=request.user,
                author_label=author_label,
                message=public_reply,
            )
            SupportActivity.objects.create(
                support_request=ticket,
                actor=request.user,
                action=f"Public response posted ({author_label})",
            )
        if private_note_text:
            SupportInternalNote.objects.create(
                support_request=ticket,
                author=request.user,
                note=private_note_text,
            )
            SupportActivity.objects.create(
                support_request=ticket,
                actor=request.user,
                action="Private internal admin note recorded",
            )

        AuditLogService.log(
            action='SUPPORT_REQUEST_UPDATED',
            actor=request.user,
            target_type='SupportRequest',
            target_id=ticket.ticket_code,
            target_repr=ticket.subject[:200],
            ip_address=get_client_ip(request),
            metadata={
                'workspace_id': str(ticket.workspace_id) if ticket.workspace_id else None,
                'status_changed': status_changed,
                'new_status': new_status,
                'priority': new_priority,
                'has_public_response': bool(public_reply),
                'has_private_note': bool(private_note_text),
            },
        )

    # Dispatch requester-facing emails ONLY for public replies / status changes;
    # Private Administrator Notes strictly never send emails.
    try:
        if created_response:
            send_support_admin_response_email(ticket, created_response)
        if status_changed:
            if new_status == SupportStatus.RESOLVED:
                send_support_resolved_email(ticket)
            else:
                send_support_status_update_email(ticket, old_status_label)
    except Exception as exc:
        logger.error("Non-fatal support email dispatch error for %s: %s", ticket.ticket_code, exc)
