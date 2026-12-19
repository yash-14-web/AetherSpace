import re
from django import forms
from django.core.exceptions import ValidationError

from core.models import SupportCategory, SupportPriority, SupportRequest, SupportStatus
from core.utils import validate_external_url, is_domain_match


CONTRIBUTOR_ID_PATTERN = re.compile(r'^\d{5}C$', re.IGNORECASE)


class SupportRequestForm(forms.ModelForm):
    """
    Public and authenticated platform support submission form (/contact/).
    Includes honeypot spam trap and strict server-side validation.
    """
    # Honeypot trap (must remain empty)
    website = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'tabindex': '-1',
            'autocomplete': 'off',
            'aria-hidden': 'true',
        })
    )

    class Meta:
        model = SupportRequest
        fields = ['full_name', 'email', 'contributor_id', 'workspace', 'category', 'subject', 'description']
        widgets = {
            'full_name': forms.TextInput(attrs={
                'placeholder': 'Alex Rivera',
                'autocomplete': 'name',
            }),
            'email': forms.EmailInput(attrs={
                'placeholder': 'name@example.com',
                'autocomplete': 'email',
            }),
            'contributor_id': forms.TextInput(attrs={
                'placeholder': 'Optional (e.g. 12345C)',
                'autocomplete': 'off',
            }),
            'workspace': forms.Select(),
            'category': forms.Select(),
            'subject': forms.TextInput(attrs={
                'placeholder': 'Concise summary of the issue or question',
            }),
            'description': forms.Textarea(attrs={
                'rows': 5,
                'placeholder': 'Include steps to reproduce, error ID (e.g. ERR-500-...), or workspace context...',
            }),
        }

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        from django.db.models import Q
        from workspaces.models import MembershipStatus, Workspace, WorkspaceStatus

        if 'workspace' in self.fields:
            if user is not None and getattr(user, 'is_authenticated', False):
                if getattr(user, 'is_admin_role', False) or getattr(user, 'is_superuser', False):
                    ws_qs = Workspace.objects.filter(status=WorkspaceStatus.ACTIVE)
                else:
                    ws_qs = Workspace.objects.filter(
                        status=WorkspaceStatus.ACTIVE,
                    ).filter(
                        Q(owner=user) |
                        Q(memberships__user=user, memberships__status=MembershipStatus.ACTIVE)
                    ).distinct()
                self.fields['workspace'].queryset = ws_qs.order_by('name')
            else:
                self.fields['workspace'].queryset = Workspace.objects.none()
            self.fields['workspace'].required = False
            self.fields['workspace'].empty_label = 'Platform-Wide / General (All Platform Admins)'

    def clean_website(self):
        val = self.cleaned_data.get('website', '').strip()
        if val:
            raise ValidationError("Automated submission rejected.")
        return ''

    def clean_full_name(self):
        name = (self.cleaned_data.get('full_name') or '').strip()
        if len(name) < 2:
            raise ValidationError("Please enter your full name (at least 2 characters).")
        return name

    def clean_email(self):
        return (self.cleaned_data.get('email') or '').strip().lower()

    def clean_contributor_id(self):
        cid = (self.cleaned_data.get('contributor_id') or '').strip().upper()
        if not cid:
            return ''
        if not CONTRIBUTOR_ID_PATTERN.match(cid):
            raise ValidationError("Contributor ID must be 5 digits followed by 'C' (e.g. 12345C), or left blank.")
        return cid

    def clean_subject(self):
        subject = (self.cleaned_data.get('subject') or '').strip()
        if len(subject) < 4:
            raise ValidationError("Please enter a concise subject (at least 4 characters).")
        return subject

    def clean_description(self):
        desc = (self.cleaned_data.get('description') or '').strip()
        if len(desc) < 12:
            raise ValidationError("Please provide a detailed description (at least 12 characters).")
        return desc


class AdminSupportUpdateForm(forms.Form):
    """
    Platform Administrator triage and response form inside Master Admin Panel.
    Separates public Administrator responses from strictly private internal notes.
    """
    status = forms.ChoiceField(choices=SupportStatus.choices)
    priority = forms.ChoiceField(choices=SupportPriority.choices)
    github_issue_url = forms.CharField(required=False, max_length=500)
    public_response = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 4}))
    private_note = forms.CharField(required=False, widget=forms.Textarea(attrs={'rows': 3}))
    resolution_summary = forms.CharField(required=False, max_length=2000, widget=forms.Textarea(attrs={'rows': 2}))

    def clean_github_issue_url(self):
        raw = (self.cleaned_data.get('github_issue_url') or '').strip()
        if not raw:
            return ''
        is_valid, cleaned, err = validate_external_url(raw, allowed_schemes=('https',))
        if not is_valid:
            raise ValidationError(err or "Please enter a valid HTTPS GitHub Issue URL.")
        from urllib.parse import urlparse
        host = urlparse(cleaned).hostname or ''
        if not is_domain_match(host, ('github.com',)):
            raise ValidationError("Manual escalation URLs must point to github.com.")
        return cleaned

    def clean_public_response(self):
        return (self.cleaned_data.get('public_response') or '').strip()

    def clean_private_note(self):
        return (self.cleaned_data.get('private_note') or '').strip()

    def clean_resolution_summary(self):
        return (self.cleaned_data.get('resolution_summary') or '').strip()


class RequesterReplyForm(forms.Form):
    """
    Follow-up reply form for authenticated requesters inside My Support Requests.
    """
    ticket_code = forms.CharField(max_length=16, widget=forms.HiddenInput())
    message = forms.CharField(
        min_length=4,
        max_length=3000,
        widget=forms.Textarea(attrs={
            'rows': 3,
            'placeholder': 'Add a follow-up update or clarify details for AetherSpace Administration...',
        }),
    )

    def clean_ticket_code(self):
        return (self.cleaned_data.get('ticket_code') or '').strip().upper()

    def clean_message(self):
        msg = (self.cleaned_data.get('message') or '').strip()
        if len(msg) < 4:
            raise ValidationError("Please enter a follow-up message (at least 4 characters).")
        return msg

