from decimal import Decimal
from django import forms
from django.contrib.auth import get_user_model
from workspaces.models import WorkspaceMembership, MembershipStatus, WorkspaceModule
from tasks.models import Task
from .models import (
    Bug, BugStatus, BugPriority, BugSeverity, BugEnvironment
)

User = get_user_model()


UNDERLINE_INPUT_CLASSES = (
    'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 '
    'text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 '
    'focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 rounded-none transition'
)

UNDERLINE_SELECT_CLASSES = (
    'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 '
    'text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-0 focus:border-blue-600 '
    'text-sm py-2 px-0 rounded-none transition cursor-pointer'
)


class BugForm(forms.ModelForm):
    sprint = forms.ChoiceField(
        required=False,
        widget=forms.Select(attrs={'class': UNDERLINE_SELECT_CLASSES}),
        choices=[('', 'Unassigned (Backlog)')],
    )
    attachment_file = forms.FileField(
        required=False,
        label="Upload Diagnostic File",
        widget=forms.FileInput(attrs={
            'class': 'hidden',
            'id': 'bug-attachment-file-input',
            'accept': '.png,.jpg,.jpeg,.webp,.pdf,.txt,.log,.json'
        })
    )
    attachment_url = forms.URLField(
        required=False,
        label="External Asset URL",
        widget=forms.URLInput(attrs={
            'class': UNDERLINE_INPUT_CLASSES,
            'placeholder': 'https://figma.com/... or https://github.com/... or https://loom.com/...',
        })
    )
    attachment_url_name = forms.CharField(
        required=False,
        label="Link Title / Label",
        widget=forms.TextInput(attrs={
            'class': UNDERLINE_INPUT_CLASSES,
            'placeholder': 'e.g. Design Specs, Loom Video, Crash Log',
        })
    )

    class Meta:
        model = Bug
        fields = [
            'title',
            'module',
            'linked_task',
            'priority',
            'severity',
            'environment',
            'browser_device',
            'status',
            'assignee',
            'reporter',
            'sprint',
            'due_date',
            'estimated_hours',
            'description',
            'steps_to_reproduce',
            'expected_result',
            'actual_result',
            'labels',
        ]
        widgets = {
            'title': forms.TextInput(attrs={
                'class': UNDERLINE_INPUT_CLASSES,
                'placeholder': 'Enter bug title e.g. Login issue on staging...',
                'required': True,
            }),
            'module': forms.Select(attrs={
                'class': UNDERLINE_SELECT_CLASSES,
            }),
            'linked_task': forms.Select(attrs={
                'class': UNDERLINE_SELECT_CLASSES,
            }),
            'priority': forms.Select(attrs={
                'class': UNDERLINE_SELECT_CLASSES,
            }),
            'severity': forms.Select(attrs={
                'class': UNDERLINE_SELECT_CLASSES,
            }),
            'environment': forms.Select(attrs={
                'class': UNDERLINE_SELECT_CLASSES,
            }),
            'browser_device': forms.TextInput(attrs={
                'class': UNDERLINE_INPUT_CLASSES,
                'placeholder': 'e.g. Chrome 124 / Windows 11',
            }),
            'status': forms.Select(attrs={
                'class': UNDERLINE_SELECT_CLASSES,
            }),
            'assignee': forms.Select(attrs={
                'class': UNDERLINE_SELECT_CLASSES,
            }),
            'reporter': forms.Select(attrs={
                'class': UNDERLINE_SELECT_CLASSES,
            }),
            'due_date': forms.DateInput(attrs={
                'type': 'date',
                'class': UNDERLINE_INPUT_CLASSES,
            }),
            'estimated_hours': forms.NumberInput(attrs={
                'class': UNDERLINE_INPUT_CLASSES,
                'placeholder': 'Hours (e.g. 3.5 — leave blank if unknown)',
                'step': '0.25',
                'min': '0',
                'max': '999.99',
            }),
            'description': forms.Textarea(attrs={
                'rows': 4,
                'class': UNDERLINE_INPUT_CLASSES,
                'placeholder': 'Detailed explanation of the defect and symptoms...',
            }),
            'steps_to_reproduce': forms.Textarea(attrs={
                'rows': 4,
                'class': UNDERLINE_INPUT_CLASSES,
                'placeholder': "1. Navigate to...\n2. Click on...\n3. Observe error...",
            }),
            'expected_result': forms.Textarea(attrs={
                'rows': 3,
                'class': UNDERLINE_INPUT_CLASSES,
                'placeholder': 'What should have happened...',
            }),
            'actual_result': forms.Textarea(attrs={
                'rows': 3,
                'class': UNDERLINE_INPUT_CLASSES,
                'placeholder': 'What actually occurred (e.g. 500 Internal Server Error)...',
            }),
            'labels': forms.TextInput(attrs={
                'class': UNDERLINE_INPUT_CLASSES,
                'placeholder': 'e.g. login, authentication, backend',
            }),
        }

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace = workspace

        # Required fields according to design system and defect triage rules
        self.fields['title'].required = True
        self.fields['title'].error_messages['required'] = "Bug title is required and cannot be whitespace only."
        self.fields['severity'].required = True
        self.fields['severity'].error_messages['required'] = "A valid severity level is required."
        self.fields['environment'].required = True
        self.fields['environment'].error_messages['required'] = "A valid environment is required."
        self.fields['priority'].required = True
        self.fields['status'].required = True

        # Optional fields
        self.fields['module'].required = False
        self.fields['linked_task'].required = False
        self.fields['assignee'].required = False
        self.fields['reporter'].required = False
        self.fields['due_date'].required = False
        self.fields['estimated_hours'].required = False
        self.fields['description'].required = False
        self.fields['steps_to_reproduce'].required = False
        self.fields['expected_result'].required = False
        self.fields['actual_result'].required = False
        self.fields['browser_device'].required = False
        self.fields['sprint'].required = False
        self.fields['labels'].required = False

        # Populate Sprint choices from tasks.models.Sprint
        from tasks.models import Sprint, SprintStatus
        sprint_choices = [('', 'Unassigned (Backlog)')]
        if workspace:
            sprints = Sprint.objects.filter(workspace=workspace).exclude(status=SprintStatus.CANCELLED).order_by('-created_at')
            for s in sprints:
                sprint_choices.append((s.name, f"{s.name} ({s.get_status_display()})"))
        
        current_sprint = getattr(self.instance, 'sprint', None) or ''
        if current_sprint and current_sprint not in [c[0] for c in sprint_choices]:
            sprint_choices.append((current_sprint, current_sprint))

        self.fields['sprint'].choices = sprint_choices

        if workspace:
            # Filter modules strictly to this workspace
            self.fields['module'].queryset = WorkspaceModule.objects.filter(
                workspace=workspace,
                is_active=True
            ).order_by('name')
            self.fields['module'].empty_label = "Select Module (Optional)"

            # Filter tasks strictly to this workspace
            tasks_qs = Task.objects.filter(workspace=workspace).order_by('-created_at')
            self.fields['linked_task'].queryset = tasks_qs
            self.fields['linked_task'].label_from_instance = lambda obj: f"#{obj.task_code} - {obj.title}"
            self.fields['linked_task'].empty_label = "No Linked Task (Optional)"

            # Filter assignees and reporters strictly to active workspace members
            active_user_ids = WorkspaceMembership.objects.filter(
                workspace=workspace,
                status=MembershipStatus.ACTIVE
            ).values_list('user_id', flat=True)
            active_users = User.objects.filter(id__in=active_user_ids).order_by('full_name', 'email')
            self.fields['assignee'].queryset = active_users
            self.fields['assignee'].empty_label = "Unassigned"
            self.fields['reporter'].queryset = active_users
            self.fields['reporter'].empty_label = "Select Reporter"
        else:
            self.fields['module'].queryset = WorkspaceModule.objects.none()
            self.fields['linked_task'].queryset = Task.objects.none()
            self.fields['assignee'].queryset = User.objects.none()
            self.fields['reporter'].queryset = User.objects.none()

    def clean_title(self):
        title = self.cleaned_data.get('title', '')
        if not title or not title.strip():
            raise forms.ValidationError("Bug title is required and cannot be whitespace only.")
        if len(title.strip()) < 3:
            raise forms.ValidationError("Bug title must be at least 3 characters.")
        return title.strip()

    def clean_severity(self):
        severity = self.cleaned_data.get('severity')
        if not severity or severity not in dict(BugSeverity.choices):
            raise forms.ValidationError("A valid severity level is required.")
        return severity

    def clean_environment(self):
        env = self.cleaned_data.get('environment')
        if not env or not str(env).strip() or env not in dict(BugEnvironment.choices):
            raise forms.ValidationError("A valid environment is required.")
        return env

    def clean_steps_to_reproduce(self):
        raw_val = self.data.get('steps_to_reproduce')
        if raw_val is not None and str(raw_val) != '':
            stripped = str(raw_val).strip()
            if not stripped:
                raise forms.ValidationError("Reproduction steps cannot be whitespace only.")
            if len(stripped) < 5:
                raise forms.ValidationError("Reproduction steps must be at least 5 characters.")
            return stripped
        return ''

    def clean_module(self):
        module = self.cleaned_data.get('module')
        if module and self.workspace and module.workspace_id != self.workspace.id:
            raise forms.ValidationError("Selected module does not belong to this workspace.")
        return module

    def clean_linked_task(self):
        task = self.cleaned_data.get('linked_task')
        if task and self.workspace and task.workspace_id != self.workspace.id:
            raise forms.ValidationError("Selected task does not belong to this workspace.")
        return task

    def clean_assignee(self):
        assignee = self.cleaned_data.get('assignee')
        if assignee and self.workspace:
            is_active_member = WorkspaceMembership.objects.filter(
                workspace=self.workspace,
                user=assignee,
                status=MembershipStatus.ACTIVE
            ).exists()
            if not is_active_member:
                raise forms.ValidationError("Selected assignee is not an active member of this workspace.")
        return assignee

    def clean_reporter(self):
        reporter = self.cleaned_data.get('reporter')
        if reporter and self.workspace:
            is_active_member = WorkspaceMembership.objects.filter(
                workspace=self.workspace,
                user=reporter,
                status=MembershipStatus.ACTIVE
            ).exists()
            if not is_active_member:
                raise forms.ValidationError("Selected reporter is not an active member of this workspace.")
        return reporter

    def clean_estimated_hours(self):
        hours = self.cleaned_data.get('estimated_hours')
        if hours is None:
            return None
        if hours < Decimal('0'):
            raise forms.ValidationError("Estimated hours cannot be negative.")
        if hours > Decimal('999.99'):
            raise forms.ValidationError("Estimated hours cannot exceed 999.99.")
        return hours



    def clean_sprint(self):
        sprint = self.cleaned_data.get('sprint', '')
        return sprint.strip() if sprint else ''

    def clean_attachment_file(self):
        file_obj = self.cleaned_data.get('attachment_file')
        if file_obj:
            max_bytes = 10 * 1024 * 1024
            if file_obj.size > max_bytes:
                raise forms.ValidationError("Attachment file size exceeds limit (10MB).")
            import os
            ext = os.path.splitext(file_obj.name)[1].lstrip('.').lower()
            from files.services import DANGEROUS_EXTENSIONS
            if ext in DANGEROUS_EXTENSIONS:
                raise forms.ValidationError(f"Files with extension '.{ext}' are not permitted.")
        return file_obj

    def clean_attachment_url(self):
        url = self.cleaned_data.get('attachment_url')
        if url:
            url = url.strip()
            if not (url.startswith('http://') or url.startswith('https://')):
                raise forms.ValidationError("Please provide a valid URL starting with http:// or https://")
        return url



class BugFilterForm(forms.Form):
    q = forms.CharField(required=False)
    status = forms.ChoiceField(
        choices=[('', 'All Statuses')] + list(BugStatus.choices),
        required=False
    )
    priority = forms.ChoiceField(
        choices=[('', 'All Priorities')] + list(BugPriority.choices),
        required=False
    )
    severity = forms.ChoiceField(
        choices=[('', 'All Severities')] + list(BugSeverity.choices),
        required=False
    )
    module = forms.ModelChoiceField(
        queryset=WorkspaceModule.objects.none(),
        required=False,
        empty_label="All Modules"
    )
    environment = forms.ChoiceField(
        choices=[('', 'All Environments')] + list(BugEnvironment.choices),
        required=False
    )
    assignee = forms.CharField(required=False)

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        if workspace:
            self.fields['module'].queryset = WorkspaceModule.objects.filter(
                workspace=workspace
            ).order_by('name')
