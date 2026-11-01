from django import forms
from django.utils.text import slugify
from django.core.exceptions import ValidationError
from .models import Workspace, WorkspaceRole, WorkspaceStatus, WorkspaceMembership, MembershipStatus, WorkspaceModule


INPUT_CLASSES = 'w-full px-3.5 py-2 text-xs rounded-lg border border-slate-200 dark:border-zinc-800 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-1 focus:ring-aether-blue focus:border-aether-blue transition-all'
TEXTAREA_CLASSES = 'w-full px-3.5 py-2 text-xs rounded-lg border border-slate-200 dark:border-zinc-800 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-1 focus:ring-aether-blue focus:border-aether-blue transition-all h-24 resize-none'


class WorkspaceCreateForm(forms.ModelForm):
    slug = forms.SlugField(
        required=False,
        help_text="Custom URL slug (e.g. smart-classroom). Auto-generated from name if left blank.",
        widget=forms.TextInput(attrs={
            'placeholder': 'smart-classroom',
            'class': INPUT_CLASSES,
            'autocomplete': 'off',
        })
    )

    class Meta:
        model = Workspace
        fields = ['name', 'slug', 'description', 'github_repo_url', 'github_code_url', 'github_issues_url', 'github_contributions_url']
        widgets = {
            'name': forms.TextInput(attrs={
                'placeholder': 'e.g. Smart Classroom or Flora AI',
                'class': INPUT_CLASSES,
                'autocomplete': 'off',
                'required': 'required',
            }),
            'description': forms.Textarea(attrs={
                'placeholder': 'Brief description of the workspace purpose and team focus...',
                'class': TEXTAREA_CLASSES,
                'rows': 3,
            }),
            'github_repo_url': forms.URLInput(attrs={
                'placeholder': 'https://github.com/organization/repository',
                'class': INPUT_CLASSES,
                'autocomplete': 'off',
            }),
            'github_code_url': forms.URLInput(attrs={
                'placeholder': 'https://github.com/organization/repository (optional)',
                'class': INPUT_CLASSES,
                'autocomplete': 'off',
            }),
            'github_issues_url': forms.URLInput(attrs={
                'placeholder': 'https://github.com/organization/repository/issues (optional)',
                'class': INPUT_CLASSES,
                'autocomplete': 'off',
            }),
            'github_contributions_url': forms.URLInput(attrs={
                'placeholder': 'https://github.com/organization/repository/blob/main/CONTRIBUTING.md (optional)',
                'class': INPUT_CLASSES,
                'autocomplete': 'off',
            }),
        }

    def clean_name(self):
        name = self.cleaned_data.get('name', '').strip()
        if len(name) < 2:
            raise ValidationError("Workspace name must be at least 2 characters long.")
        return name

    def clean_slug(self):
        slug = self.cleaned_data.get('slug', '').strip()
        if slug:
            slug = slugify(slug)
            if Workspace.objects.filter(slug=slug).exists():
                raise ValidationError("A workspace with this URL slug already exists. Please choose another.")
        return slug

    def clean_github_repo_url(self):
        url = self.cleaned_data.get('github_repo_url', '').strip()
        if url:
            from core.utils import is_safe_external_url
            import urllib.parse
            if not is_safe_external_url(url):
                raise ValidationError("Please enter a valid, safe HTTP or HTTPS URL.")
            parsed = urllib.parse.urlparse(url)
            if 'github.com' not in parsed.netloc.lower():
                raise ValidationError("Repository URL must be a valid GitHub destination (e.g. https://github.com/organization/repository).")
        return url

    def clean_github_code_url(self):
        url = self.cleaned_data.get('github_code_url', '').strip()
        if url:
            from core.utils import is_safe_external_url
            import urllib.parse
            if not is_safe_external_url(url):
                raise ValidationError("Please enter a valid, safe HTTP or HTTPS URL.")
            parsed = urllib.parse.urlparse(url)
            if 'github.com' not in parsed.netloc.lower():
                raise ValidationError("Code URL must be a valid GitHub destination.")
        return url

    def clean_github_issues_url(self):
        url = self.cleaned_data.get('github_issues_url', '').strip()
        if url:
            from core.utils import is_safe_external_url
            import urllib.parse
            if not is_safe_external_url(url):
                raise ValidationError("Please enter a valid, safe HTTP or HTTPS URL.")
            parsed = urllib.parse.urlparse(url)
            if 'github.com' not in parsed.netloc.lower():
                raise ValidationError("Issues URL must be a valid GitHub destination.")
        return url

    def clean_github_contributions_url(self):
        url = self.cleaned_data.get('github_contributions_url', '').strip()
        if url:
            from core.utils import is_safe_external_url
            import urllib.parse
            if not is_safe_external_url(url):
                raise ValidationError("Please enter a valid, safe HTTP or HTTPS URL.")
            parsed = urllib.parse.urlparse(url)
            if 'github.com' not in parsed.netloc.lower():
                raise ValidationError("Contributions URL must be a valid GitHub destination.")
        return url

    def clean(self):
        cleaned_data = super().clean()
        name = cleaned_data.get('name')
        slug = cleaned_data.get('slug')
        if not slug and name:
            base_slug = slugify(name) or 'workspace'
            candidate = base_slug
            counter = 1
            while Workspace.objects.filter(slug=candidate).exists():
                candidate = f"{base_slug}-{counter}"
                counter += 1
            cleaned_data['slug'] = candidate

        repo = (cleaned_data.get('github_repo_url') or '').strip()
        code = (cleaned_data.get('github_code_url') or '').strip()
        issues = (cleaned_data.get('github_issues_url') or '').strip()
        contrib = (cleaned_data.get('github_contributions_url') or '').strip()
        if (code or issues or contrib) and not repo:
            self.add_error('github_repo_url', "Primary Repository URL is required when configuring GitHub sub-links.")

        return cleaned_data


class WorkspaceUpdateForm(forms.ModelForm):
    logo_file = forms.FileField(
        required=False,
        widget=forms.FileInput(attrs={
            'accept': 'image/png,image/jpeg,image/webp,image/svg+xml,image/gif',
            'class': 'hidden',
            'id': 'workspace-logo-file-input',
        })
    )
    logo_url = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'placeholder': 'https://example.com/logo.png or Supabase storage link',
            'class': INPUT_CLASSES,
        })
    )
    storage_quota_mb = forms.IntegerField(
        required=False,
        min_value=5,
        max_value=102400,
        widget=forms.NumberInput(attrs={
            'class': INPUT_CLASSES,
            'min': 5,
            'max': 102400,
            'placeholder': '50',
        })
    )

    class Meta:
        model = Workspace
        fields = ['name', 'description', 'status', 'max_seats', 'storage_quota_mb', 'github_repo_url', 'github_code_url', 'github_issues_url', 'github_contributions_url']
        widgets = {
            'name': forms.TextInput(attrs={
                'class': INPUT_CLASSES,
                'required': 'required',
            }),
            'description': forms.Textarea(attrs={
                'class': TEXTAREA_CLASSES,
                'rows': 3,
            }),
            'status': forms.Select(attrs={
                'class': INPUT_CLASSES,
            }),
            'max_seats': forms.NumberInput(attrs={
                'class': INPUT_CLASSES,
                'min': 1,
                'max': 500,
            }),
            'github_repo_url': forms.URLInput(attrs={
                'placeholder': 'https://github.com/organization/repository',
                'class': INPUT_CLASSES,
                'autocomplete': 'off',
            }),
            'github_code_url': forms.URLInput(attrs={
                'placeholder': 'https://github.com/organization/repository (optional)',
                'class': INPUT_CLASSES,
                'autocomplete': 'off',
            }),
            'github_issues_url': forms.URLInput(attrs={
                'placeholder': 'https://github.com/organization/repository/issues (optional)',
                'class': INPUT_CLASSES,
                'autocomplete': 'off',
            }),
            'github_contributions_url': forms.URLInput(attrs={
                'placeholder': 'https://github.com/organization/repository/blob/main/CONTRIBUTING.md (optional)',
                'class': INPUT_CLASSES,
                'autocomplete': 'off',
            }),
        }

    def clean_storage_quota_mb(self):
        quota = self.cleaned_data.get('storage_quota_mb')
        if quota is not None and quota < 5:
            raise ValidationError("Storage quota must be at least 5 MB.")
        if not quota:
            if self.instance and self.instance.pk:
                return self.instance.storage_quota_mb or 50
            return 50
        return quota

    def clean_max_seats(self):
        seats = self.cleaned_data.get('max_seats')
        if seats is not None:
            if seats < 1:
                raise ValidationError("Workspace must have at least 1 seat.")
            if self.instance and self.instance.pk:
                assigned = self.instance.seats_assigned
                if seats < assigned:
                    raise ValidationError(
                        f"Cannot set max seats to {seats}. The workspace currently has {assigned} active member(s). "
                        "Deactivate or remove members before reducing seats below this number."
                    )
        return seats

    def clean_github_repo_url(self):
        url = self.cleaned_data.get('github_repo_url', '').strip()
        if url:
            from core.utils import is_safe_external_url
            import urllib.parse
            if not is_safe_external_url(url):
                raise ValidationError("Please enter a valid, safe HTTP or HTTPS URL.")
            parsed = urllib.parse.urlparse(url)
            if 'github.com' not in parsed.netloc.lower():
                raise ValidationError("Repository URL must be a valid GitHub destination (e.g. https://github.com/organization/repository).")
        return url

    def clean_github_code_url(self):
        url = self.cleaned_data.get('github_code_url', '').strip()
        if url:
            from core.utils import is_safe_external_url
            import urllib.parse
            if not is_safe_external_url(url):
                raise ValidationError("Please enter a valid, safe HTTP or HTTPS URL.")
            parsed = urllib.parse.urlparse(url)
            if 'github.com' not in parsed.netloc.lower():
                raise ValidationError("Code URL must be a valid GitHub destination.")
        return url

    def clean_github_issues_url(self):
        url = self.cleaned_data.get('github_issues_url', '').strip()
        if url:
            from core.utils import is_safe_external_url
            import urllib.parse
            if not is_safe_external_url(url):
                raise ValidationError("Please enter a valid, safe HTTP or HTTPS URL.")
            parsed = urllib.parse.urlparse(url)
            if 'github.com' not in parsed.netloc.lower():
                raise ValidationError("Issues URL must be a valid GitHub destination.")
        return url

    def clean_github_contributions_url(self):
        url = self.cleaned_data.get('github_contributions_url', '').strip()
        if url:
            from core.utils import is_safe_external_url
            import urllib.parse
            if not is_safe_external_url(url):
                raise ValidationError("Please enter a valid, safe HTTP or HTTPS URL.")
            parsed = urllib.parse.urlparse(url)
            if 'github.com' not in parsed.netloc.lower():
                raise ValidationError("Contributions URL must be a valid GitHub destination.")
        return url

    def clean(self):
        cleaned_data = super().clean()
        repo = (cleaned_data.get('github_repo_url') or '').strip()
        code = (cleaned_data.get('github_code_url') or '').strip()
        issues = (cleaned_data.get('github_issues_url') or '').strip()
        contrib = (cleaned_data.get('github_contributions_url') or '').strip()
        if (code or issues or contrib) and not repo:
            self.add_error('github_repo_url', "Primary Repository URL is required when configuring GitHub sub-links.")
        return cleaned_data


ROLE_TAG_CHOICES = [
    ('', '— No Tag —'),
    ('Frontend', 'Frontend'),
    ('Backend', 'Backend'),
    ('Full Stack', 'Full Stack'),
    ('Support', 'Support'),
    ('Design', 'UI / UX Design'),
    ('DevOps', 'DevOps & Infra'),
    ('QA', 'QA & Testing'),
    ('Product', 'Product Management'),
    ('Management', 'Leadership & Management'),
    ('Other', 'Other'),
]

COMMON_FUNCTIONAL_ROLES = [
    'Frontend Developer',
    'Backend Developer',
    'Full Stack Developer',
    'UI/UX Designer',
    'DevOps Engineer',
    'QA / Test Engineer',
    'Support Engineer',
    'Technical Support Specialist',
    'Product Manager',
    'Project Manager',
    'Data Engineer',
    'Mobile Developer',
    'Engineering Lead',
    'System Administrator',
]


class WorkspaceInviteForm(forms.Form):
    email = forms.EmailField(
        required=True,
        widget=forms.EmailInput(attrs={
            'placeholder': 'colleague@aetherspace.dev',
            'class': INPUT_CLASSES,
            'autocomplete': 'email',
        })
    )
    role = forms.ChoiceField(
        choices=WorkspaceRole.choices,
        initial=WorkspaceRole.CONTRIBUTOR,
        widget=forms.Select(attrs={
            'class': INPUT_CLASSES,
        })
    )
    functional_role = forms.CharField(
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={
            'placeholder': 'e.g. Frontend Developer, Backend, Support...',
            'class': INPUT_CLASSES,
            'list': 'functional-role-options',
        })
    )
    role_tag = forms.ChoiceField(
        choices=ROLE_TAG_CHOICES,
        required=False,
        widget=forms.Select(attrs={
            'class': INPUT_CLASSES,
        })
    )

    def clean_email(self):
        return self.cleaned_data['email'].lower().strip()


class WorkspaceMemberRoleForm(forms.Form):
    role = forms.ChoiceField(
        choices=WorkspaceRole.choices,
        widget=forms.Select(attrs={
            'class': 'w-full px-2.5 py-1 text-xs rounded-lg border border-slate-200 dark:border-zinc-800 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-aether-blue',
        })
    )
    functional_role = forms.CharField(
        required=False,
        max_length=100,
        widget=forms.TextInput(attrs={
            'placeholder': 'e.g. Frontend Developer, Backend, Support...',
            'class': 'w-full px-2.5 py-1 text-xs rounded-lg border border-slate-200 dark:border-zinc-800 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-aether-blue',
            'list': 'functional-role-options',
        })
    )
    role_tag = forms.ChoiceField(
        choices=ROLE_TAG_CHOICES,
        required=False,
        widget=forms.Select(attrs={
            'class': 'w-full px-2.5 py-1 text-xs rounded-lg border border-slate-200 dark:border-zinc-800 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-aether-blue',
        })
    )
    reporting_to = forms.ModelChoiceField(
        queryset=WorkspaceMembership.objects.none(),
        required=False,
        empty_label="— Default (Workspace Owner / Lead Admin) —",
        widget=forms.Select(attrs={
            'class': 'w-full px-2.5 py-1 text-xs rounded-lg border border-slate-200 dark:border-zinc-800 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-aether-blue',
        })
    )

    def __init__(self, *args, member=None, **kwargs):
        self.member = member
        super().__init__(*args, **kwargs)
        if member:
            self.fields['role'].initial = member.role
            self.fields['functional_role'].initial = member.functional_role
            self.fields['role_tag'].initial = member.role_tag
            self.fields['reporting_to'].initial = member.reporting_to
            self.fields['reporting_to'].queryset = WorkspaceMembership.objects.filter(
                workspace=member.workspace,
                status=MembershipStatus.ACTIVE
            ).exclude(pk=member.pk).select_related('user')
            self.fields['reporting_to'].label_from_instance = lambda obj: (
                f"{obj.user.full_name or obj.user.email} ({obj.get_role_display()}" +
                (f" — {obj.functional_role}" if obj.functional_role else "") + ")"
            )

    def clean_role(self):
        new_role = self.cleaned_data['role']
        if self.member and self.member.is_admin and new_role != WorkspaceRole.ADMIN:
            # Check if this member is the sole admin
            admin_count = WorkspaceMembership.objects.filter(
                workspace=self.member.workspace,
                role=WorkspaceRole.ADMIN,
                status=MembershipStatus.ACTIVE
            ).count()
            if admin_count <= 1:
                raise ValidationError("Cannot demote the only administrator in this workspace.")
        return new_role

    def clean_reporting_to(self):
        rep = self.cleaned_data.get('reporting_to')
        if rep and self.member:
            if rep.pk == self.member.pk:
                raise ValidationError("A member cannot report to themselves.")
            if rep.reporting_to_id == self.member.pk:
                raise ValidationError(f"Circular reporting: {rep.user.full_name or rep.user.email} already reports to this member.")
        return rep


WorkspaceMemberUpdateForm = WorkspaceMemberRoleForm



class WorkspaceAccessRequestForm(forms.Form):
    message = forms.CharField(
        required=False,
        widget=forms.Textarea(attrs={
            'placeholder': 'Tell the workspace admin why you need access...',
            'class': TEXTAREA_CLASSES,
            'rows': 2,
        })
    )


class WorkspaceModuleForm(forms.ModelForm):
    class Meta:
        model = WorkspaceModule
        fields = ['name', 'description', 'is_active']
        widgets = {
            'name': forms.TextInput(attrs={
                'placeholder': 'e.g. Authentication, Payment Gateway, Mobile API',
                'class': INPUT_CLASSES,
                'required': 'required',
            }),
            'description': forms.Textarea(attrs={
                'placeholder': 'Explain what features or subsystems belong to this module...',
                'class': TEXTAREA_CLASSES,
                'rows': 3,
            }),
            'is_active': forms.CheckboxInput(attrs={
                'class': 'w-4 h-4 rounded text-aether-blue border-slate-300 dark:border-zinc-700 bg-white dark:bg-[#0c1322] focus:ring-aether-blue',
            }),
        }

    def __init__(self, *args, workspace=None, **kwargs):
        self.workspace = workspace
        super().__init__(*args, **kwargs)

    def clean_name(self):
        name = self.cleaned_data.get('name', '').strip()
        if not name:
            raise ValidationError("Module name cannot be blank.")
        if self.workspace:
            qs = WorkspaceModule.objects.filter(workspace=self.workspace, name__iexact=name)
            if self.instance and self.instance.pk:
                qs = qs.exclude(pk=self.instance.pk)
            if qs.exists():
                raise ValidationError("A module with this name already exists in this workspace.")
        return name
