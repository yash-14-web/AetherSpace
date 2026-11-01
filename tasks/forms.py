from django import forms
from django.utils.translation import gettext_lazy as _
from .models import Task, TaskStatus, TaskPriority, CodeReviewRequest, CodeReviewStatus, TaskComment, Sprint, SprintStatus
from workspaces.models import WorkspaceMembership, MembershipStatus
from accounts.models import User


class TaskForm(forms.ModelForm):
    sprint_ref = forms.ChoiceField(
        label=_("Sprint Iteration"),
        required=True,
        choices=[('', 'Select Sprint Iteration...'), ('backlog', 'Backlog (No Sprint)')],
        widget=forms.Select(attrs={
            'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition cursor-pointer'
        })
    )
    sprint = forms.CharField(required=False, widget=forms.HiddenInput())
    subtasks_json = forms.CharField(required=False, widget=forms.HiddenInput())

    class Meta:
        model = Task
        fields = [
            'title',
            'description',
            'status',
            'priority',
            'assignee',
            'sprint_ref',
            'sprint',
            'due_date',
            'tags',
            'estimated_hours',
        ]
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition',
                'placeholder': 'e.g. Implement WebRTC container connection',
                'required': 'required'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition',
                'rows': 4,
                'placeholder': 'Provide technical details, acceptance criteria, or context for this task...',
                'required': 'required'
            }),
            'status': forms.Select(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition cursor-pointer'
            }),
            'priority': forms.Select(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition cursor-pointer'
            }),
            'assignee': forms.Select(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition cursor-pointer'
            }),
            'due_date': forms.DateInput(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition',
                'type': 'date',
                'required': 'required'
            }),
            'tags': forms.TextInput(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition',
                'placeholder': 'e.g. Design, UI/UX, Backend',
                'required': 'required'
            }),
            'estimated_hours': forms.NumberInput(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition',
                'placeholder': 'Hours (e.g. 4.5)',
                'step': '0.25',
                'min': '0',
                'required': 'required'
            }),
        }

    def __init__(self, *args, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace = workspace

        # Build dynamic choices for sprint_ref
        sprint_choices = [('', 'Select Sprint Iteration...'), ('backlog', 'Backlog (No Sprint)')]
        if workspace:
            member_user_ids = WorkspaceMembership.objects.filter(
                workspace=workspace,
                status=MembershipStatus.ACTIVE
            ).values_list('user_id', flat=True)
            self.fields['assignee'].queryset = User.objects.filter(id__in=member_user_ids).order_by('full_name', 'email')

            sprints = Sprint.objects.filter(workspace=workspace).order_by('-created_at')
            sprint_choices.extend([(str(s.id), s.name) for s in sprints])
            self.fields['sprint_ref'].choices = sprint_choices

            if self.instance and self.instance.pk:
                if self.instance.sprint_ref_id:
                    self.initial['sprint_ref'] = str(self.instance.sprint_ref_id)
                elif self.instance.sprint and self.instance.sprint.strip().lower() != 'backlog':
                    matching_sprint = Sprint.objects.filter(
                        workspace=workspace,
                        name__iexact=self.instance.sprint.strip()
                    ).first()
                    if matching_sprint:
                        self.initial['sprint_ref'] = str(matching_sprint.id)
                    else:
                        self.initial['sprint_ref'] = 'backlog'
                else:
                    self.initial['sprint_ref'] = 'backlog'
        else:
            self.fields['assignee'].queryset = User.objects.none()
            self.fields['sprint_ref'].choices = sprint_choices

        # Strictly enforce all required fields per specification
        self.fields['title'].required = True
        self.fields['description'].required = True
        self.fields['status'].required = True
        self.fields['priority'].required = True
        self.fields['assignee'].required = True
        self.fields['assignee'].empty_label = "Select Assignee..."
        self.fields['sprint_ref'].required = True
        self.fields['due_date'].required = True
        self.fields['estimated_hours'].required = True
        self.fields['tags'].required = True

    def clean_title(self):
        title = self.cleaned_data.get('title', '').strip()
        if not title:
            raise forms.ValidationError(_("Task title cannot be empty."))
        return title

    def clean_description(self):
        description = (self.cleaned_data.get('description') or '').strip()
        if not description:
            raise forms.ValidationError(_("Task description cannot be empty."))
        return description

    def clean_assignee(self):
        assignee = self.cleaned_data.get('assignee')
        if not assignee:
            raise forms.ValidationError(_("Assignee is required. Please select an active workspace member."))
        if self.workspace:
            is_member = WorkspaceMembership.objects.filter(
                workspace=self.workspace,
                user=assignee,
                status=MembershipStatus.ACTIVE
            ).exists()
            if not is_member:
                raise forms.ValidationError(_("Selected user is not an active member of this workspace."))
        return assignee

    def clean_sprint_ref(self):
        val = self.cleaned_data.get('sprint_ref')
        if not val or not str(val).strip():
            raise forms.ValidationError(_("Please select a sprint iteration or choose Backlog (No Sprint)."))
        if isinstance(val, Sprint):
            if self.workspace and val.workspace_id != self.workspace.id:
                raise forms.ValidationError(_("Selected sprint does not belong to this workspace."))
            return val
        val_str = str(val).strip()
        if val_str.lower() == 'backlog':
            return None
        if self.workspace:
            try:
                sprint = Sprint.objects.filter(workspace=self.workspace, id=val_str).first()
            except Exception:
                sprint = None
            if not sprint:
                raise forms.ValidationError(_("Selected sprint does not belong to this workspace."))
            return sprint
        return None

    def clean_due_date(self):
        due_date = self.cleaned_data.get('due_date')
        if not due_date:
            raise forms.ValidationError(_("Due date is required."))
        return due_date

    def clean_estimated_hours(self):
        hours = self.cleaned_data.get('estimated_hours')
        if hours is None:
            raise forms.ValidationError(_("Estimated hours is required."))
        if hours < 0:
            raise forms.ValidationError(_("Estimated hours cannot be negative."))
        return hours

    def clean_tags(self):
        tags = (self.cleaned_data.get('tags') or '').strip()
        if not tags:
            raise forms.ValidationError(_("At least one tag is required (e.g. Design, UI/UX, Backend)."))
        return tags

    def clean_subtasks_json(self):
        raw = (self.cleaned_data.get('subtasks_json') or '').strip()
        if not raw:
            raw = (self.data.get('subtasks_json') or '').strip()
        
        valid_items = []
        if raw:
            try:
                import json
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    valid_items = [
                        item for item in parsed
                        if isinstance(item, dict) and (item.get('title') or '').strip()
                    ]
            except (ValueError, TypeError):
                raise forms.ValidationError(_("Invalid subtasks format."))

        if not valid_items:
            raise forms.ValidationError(_("At least one valid subtask is required."))
        return raw

    def clean(self):
        cleaned_data = super().clean()
        sprint_ref = cleaned_data.get('sprint_ref')
        raw_sprint = (self.data.get('sprint_ref') or '').strip()

        if raw_sprint.lower() == 'backlog':
            cleaned_data['sprint'] = 'Backlog'
            cleaned_data['sprint_ref'] = None
        elif sprint_ref:
            cleaned_data['sprint'] = sprint_ref.name
            cleaned_data['sprint_ref'] = sprint_ref
        elif not cleaned_data.get('sprint'):
            cleaned_data['sprint'] = 'Backlog'

        # Subtask mandatory validation fallback
        raw_subtasks = (self.data.get('subtasks_json') or '').strip()
        if not self.errors.get('subtasks_json'):
            valid_subtasks = []
            if raw_subtasks:
                try:
                    import json
                    parsed = json.loads(raw_subtasks)
                    if isinstance(parsed, list):
                        valid_subtasks = [
                            item for item in parsed
                            if isinstance(item, dict) and (item.get('title') or '').strip()
                        ]
                except Exception:
                    pass
            if not valid_subtasks:
                self.add_error('subtasks_json', _("At least one valid subtask is required."))

        return cleaned_data


class TaskFilterForm(forms.Form):
    q = forms.CharField(
        required=False,
        widget=forms.TextInput(attrs={
            'placeholder': 'Search by title, description, or #ID...',
            'class': 'w-full pl-9 pr-4 py-2 text-xs rounded-xl bg-white dark:bg-[#0c1322] border border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-aether-blue transition'
        })
    )
    status = forms.ChoiceField(
        required=False,
        choices=[('', 'All Statuses')] + list(TaskStatus.choices),
        widget=forms.Select(attrs={
            'class': 'px-3 py-2 text-xs rounded-xl bg-white dark:bg-[#0c1322] border border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-zinc-300 focus:outline-none focus:ring-2 focus:ring-aether-blue'
        })
    )
    priority = forms.ChoiceField(
        required=False,
        choices=[('', 'All Priorities')] + list(TaskPriority.choices),
        widget=forms.Select(attrs={
            'class': 'px-3 py-2 text-xs rounded-xl bg-white dark:bg-[#0c1322] border border-slate-200 dark:border-zinc-800 text-slate-700 dark:text-zinc-300 focus:outline-none focus:ring-2 focus:ring-aether-blue'
        })
    )
    sprint = forms.CharField(
        required=False,
        widget=forms.HiddenInput()
    )
    assignee = forms.CharField(
        required=False,
        widget=forms.HiddenInput()
    )


class CodeReviewRequestForm(forms.ModelForm):
    task_code_display = forms.CharField(
        label=_("Task ID"),
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-800 dark:text-zinc-200 font-mono text-sm py-2 px-0 cursor-default focus:ring-0',
            'readonly': 'readonly'
        })
    )
    task_title_display = forms.CharField(
        label=_("Task Title"),
        required=False,
        widget=forms.TextInput(attrs={
            'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-800 dark:text-zinc-200 text-sm py-2 px-0 cursor-default truncate focus:ring-0',
            'readonly': 'readonly'
        })
    )
    reviewer = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=True,
        empty_label="Select Reviewer...",
        widget=forms.Select(attrs={
            'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition cursor-pointer'
        })
    )

    class Meta:
        model = CodeReviewRequest
        fields = ['title', 'description', 'github_pr_url', 'reviewer']
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition',
                'placeholder': 'e.g. Code Review: Add authentication module',
                'required': 'required'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition',
                'rows': 4,
                'placeholder': 'Context, files to review, testing instructions...',
                'required': 'required'
            }),
            'github_pr_url': forms.URLInput(attrs={
                'class': 'w-full bg-transparent border-0 border-b border-slate-200 dark:border-zinc-800 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 font-mono focus:outline-none focus:ring-0 focus:border-blue-600 text-sm py-2 px-0 transition',
                'placeholder': 'https://github.com/org/repo/pull/123',
                'required': 'required'
            }),
        }

    def __init__(self, *args, task=None, requester=None, workspace=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.task = task
        self.requester = requester
        self.workspace = workspace or (task.workspace if task else None)

        self.fields['title'].required = True
        self.fields['description'].required = True
        self.fields['github_pr_url'].required = True
        self.fields['reviewer'].required = True

        if self.workspace:
            member_user_ids = WorkspaceMembership.objects.filter(
                workspace=self.workspace,
                status=MembershipStatus.ACTIVE
            ).values_list('user_id', flat=True)
            self.fields['reviewer'].queryset = User.objects.filter(id__in=member_user_ids).order_by('full_name', 'email')

        if task:
            self.fields['task_code_display'].initial = task.display_code
            self.fields['task_title_display'].initial = task.title
            if not self.initial.get('title'):
                self.fields['title'].initial = f"Code Review: {task.title}"

    def clean_title(self):
        title = (self.cleaned_data.get('title') or '').strip()
        if not title:
            raise forms.ValidationError(_("Review request title cannot be empty."))
        return title

    def clean_description(self):
        description = (self.cleaned_data.get('description') or '').strip()
        if not description:
            raise forms.ValidationError(_("Notes / Instructions for Reviewers are required."))
        return description

    def clean_github_pr_url(self):
        import re
        url = (self.cleaned_data.get('github_pr_url') or '').strip()
        if not url:
            raise forms.ValidationError(_("GitHub Pull Request URL is required."))

        pr_pattern = re.compile(r'^https?://(www\.)?github\.com/[\w.-]+/[\w.-]+/pull/\d+/?$')
        if not pr_pattern.match(url):
            raise forms.ValidationError(_("Please enter a valid GitHub Pull Request URL (e.g. https://github.com/owner/repo/pull/42)."))

        if self.task:
            existing = CodeReviewRequest.objects.filter(
                task=self.task,
                github_pr_url=url
            ).exclude(status__in=[CodeReviewStatus.CLOSED, CodeReviewStatus.MERGED, CodeReviewStatus.REJECTED])
            if self.instance and self.instance.pk:
                existing = existing.exclude(pk=self.instance.pk)
            if existing.exists():
                raise forms.ValidationError(_("An active code review request for this pull request already exists on this task."))

        return url

    def clean_reviewer(self):
        reviewer = self.cleaned_data.get('reviewer')
        if not reviewer:
            raise forms.ValidationError(_("Assigned Reviewer is required. Please select an eligible reviewer."))
        if self.workspace:
            is_member = WorkspaceMembership.objects.filter(
                workspace=self.workspace,
                user=reviewer,
                status=MembershipStatus.ACTIVE
            ).exists()
            if not is_member:
                raise forms.ValidationError(_("Selected reviewer is not an active member of this workspace."))
        return reviewer

    def clean(self):
        cleaned_data = super().clean()
        if not self.task:
            raise forms.ValidationError(_("Connected task does not exist."))

        if self.workspace and self.task.workspace_id != self.workspace.id:
            raise forms.ValidationError(_("Task does not belong to this workspace."))

        if self.requester and self.workspace:
            is_member = WorkspaceMembership.objects.filter(
                workspace=self.workspace,
                user=self.requester,
                status=MembershipStatus.ACTIVE
            ).exists()
            if not is_member:
                raise forms.ValidationError(_("Requester is not an active member of this workspace."))

        return cleaned_data


class WorkspaceCodeReviewRequestForm(forms.ModelForm):
    """
    Workspace-level Code Review Request Form.
    Allows requester to select an eligible task from the workspace and one eligible reviewer.
    """
    task = forms.ModelChoiceField(
        queryset=Task.objects.none(),
        required=True,
        empty_label="Select Linked Task",
        widget=forms.Select(attrs={
            'class': 'w-full px-3.5 py-2.5 rounded-xl border border-slate-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-xs sm:text-sm transition',
            'required': 'required'
        })
    )
    reviewer = forms.ModelChoiceField(
        queryset=User.objects.none(),
        required=False,
        empty_label="Select Reviewer (Optional)",
        widget=forms.Select(attrs={
            'class': 'w-full px-3.5 py-2.5 rounded-xl border border-slate-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-xs sm:text-sm transition'
        })
    )

    class Meta:
        model = CodeReviewRequest
        fields = ['task', 'title', 'reviewer', 'description', 'github_pr_url']
        widgets = {
            'title': forms.TextInput(attrs={
                'class': 'w-full px-3.5 py-2.5 rounded-xl border border-slate-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-xs sm:text-sm transition',
                'placeholder': 'e.g. Review Login & Authentication Flow',
                'required': 'required'
            }),
            'description': forms.Textarea(attrs={
                'class': 'w-full px-3.5 py-2.5 rounded-xl border border-slate-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-xs sm:text-sm transition',
                'rows': 4,
                'placeholder': 'Summary of changes, test instructions, or notes for the reviewer...'
            }),
            'github_pr_url': forms.URLInput(attrs={
                'class': 'w-full px-3.5 py-2.5 rounded-xl border border-slate-300 dark:border-zinc-700 bg-white dark:bg-zinc-900 text-slate-900 dark:text-zinc-100 placeholder-slate-400 dark:placeholder-zinc-500 focus:outline-none focus:ring-2 focus:ring-blue-500 focus:border-transparent text-xs sm:text-sm font-mono transition',
                'placeholder': 'https://github.com/org/repo/pull/123 (Optional)'
            }),
        }

    def __init__(self, *args, workspace=None, requester=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.workspace = workspace
        self.requester = requester
        self.fields['github_pr_url'].required = False

        if workspace:
            self.fields['task'].queryset = Task.objects.filter(workspace=workspace).order_by('-created_at')
            self.fields['task'].label_from_instance = lambda obj: f"#{obj.task_code} - {obj.title}"

            member_user_ids = WorkspaceMembership.objects.filter(
                workspace=workspace,
                status=MembershipStatus.ACTIVE
            ).values_list('user_id', flat=True)
            self.fields['reviewer'].queryset = User.objects.filter(id__in=member_user_ids).order_by('full_name', 'email')
            self.fields['reviewer'].label_from_instance = lambda obj: f"{obj.full_name or obj.email}"

    def clean_github_pr_url(self):
        import re
        url = (self.cleaned_data.get('github_pr_url') or '').strip()
        if url:
            pr_pattern = re.compile(r'^https?://(www\.)?github\.com/[\w.-]+/[\w.-]+/pull/\d+/?$')
            if not pr_pattern.match(url):
                raise forms.ValidationError(_("Please enter a valid GitHub Pull Request URL (e.g. https://github.com/owner/repo/pull/42)."))

            task = self.cleaned_data.get('task')
            if task:
                existing = CodeReviewRequest.objects.filter(
                    task=task,
                    github_pr_url=url
                ).exclude(status__in=[CodeReviewStatus.CLOSED, CodeReviewStatus.MERGED, CodeReviewStatus.REJECTED])
                if existing.exists():
                    raise forms.ValidationError(_("An active code review request for this pull request already exists on this task."))
        return url

    def clean_task(self):
        task = self.cleaned_data.get('task')
        if task and self.workspace and task.workspace_id != self.workspace.id:
            raise forms.ValidationError(_("The selected task does not belong to this workspace."))
        return task

    def clean_reviewer(self):
        reviewer = self.cleaned_data.get('reviewer')
        if reviewer and self.workspace:
            is_member = WorkspaceMembership.objects.filter(
                workspace=self.workspace,
                user=reviewer,
                status=MembershipStatus.ACTIVE
            ).exists()
            if not is_member:
                raise forms.ValidationError(_("The selected reviewer is not an active member of this workspace."))
        return reviewer


class TaskCommentForm(forms.ModelForm):
    code_review = forms.ModelChoiceField(
        queryset=CodeReviewRequest.objects.none(),
        required=False,
        empty_label="General Task Comment",
        widget=forms.Select(attrs={
            'class': 'px-3 py-1.5 rounded-lg border border-slate-200 dark:border-zinc-700 bg-white dark:bg-[#0c1322] text-xs text-slate-700 dark:text-zinc-300 focus:outline-none focus:ring-1 focus:ring-aether-blue'
        })
    )

    class Meta:
        model = TaskComment
        fields = ['content', 'code_review']
        widgets = {
            'content': forms.Textarea(attrs={
                'class': 'w-full px-4 py-3 rounded-xl border border-slate-200 dark:border-zinc-700 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 placeholder-slate-400 focus:outline-none focus:ring-2 focus:ring-aether-blue text-sm transition',
                'rows': 3,
                'placeholder': 'Write a comment or reviewer feedback (Markdown supported)...',
                'required': 'required'
            })
        }

    def __init__(self, *args, task=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.task = task
        if task:
            self.fields['code_review'].queryset = task.code_reviews.all().order_by('-created_at')

    def clean_content(self):
        content = self.cleaned_data.get('content', '').strip()
        if not content:
            raise forms.ValidationError(_("Comment content cannot be empty."))
        return content


class SprintForm(forms.ModelForm):
    """
    Form for creating and editing Sprints with full validation.
    """
    status = forms.ChoiceField(
        choices=SprintStatus.choices,
        required=False,
        widget=forms.Select(attrs={
            'class': 'w-full px-4 py-2.5 rounded-none border border-slate-300 dark:border-zinc-700 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-aether-blue focus:border-aether-blue text-sm transition'
        })
    )

    class Meta:
        model = Sprint
        fields = ['name', 'goal', 'status', 'start_date', 'end_date']
        widgets = {
            'name': forms.TextInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-none border border-slate-300 dark:border-zinc-700 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-aether-blue focus:border-aether-blue text-sm transition',
                'placeholder': 'e.g. Sprint 04 · Real-time Signaling',
                'required': 'required'
            }),
            'goal': forms.Textarea(attrs={
                'class': 'w-full px-4 py-2.5 rounded-none border border-slate-300 dark:border-zinc-700 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 placeholder-slate-400 focus:outline-none focus:ring-1 focus:ring-aether-blue focus:border-aether-blue text-sm transition',
                'rows': 3,
                'placeholder': 'Key objective or description for this sprint...'
            }),
            'start_date': forms.DateInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-none border border-slate-300 dark:border-zinc-700 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-aether-blue focus:border-aether-blue text-sm transition',
                'type': 'date'
            }),
            'end_date': forms.DateInput(attrs={
                'class': 'w-full px-4 py-2.5 rounded-none border border-slate-300 dark:border-zinc-700 bg-white dark:bg-[#0c1322] text-slate-900 dark:text-zinc-100 focus:outline-none focus:ring-1 focus:ring-aether-blue focus:border-aether-blue text-sm transition',
                'type': 'date'
            }),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields['status'].initial = self.instance.status
        else:
            self.fields['status'].initial = SprintStatus.PLANNING

    def clean_name(self):
        name = self.cleaned_data.get('name', '').strip()
        if not name:
            raise forms.ValidationError(_("Sprint name is required."))
        return name

    def clean_status(self):
        status = self.cleaned_data.get('status')
        if not status:
            if self.instance and self.instance.pk:
                return self.instance.status
            return SprintStatus.PLANNING
        if status not in dict(SprintStatus.choices):
            raise forms.ValidationError(_("Invalid sprint status."))
        return status

    def clean(self):
        cleaned_data = super().clean()
        name = cleaned_data.get('name')
        start_date = cleaned_data.get('start_date')
        end_date = cleaned_data.get('end_date')
        if not name or not name.strip():
            self.add_error('name', _("Sprint name is required."))
        if start_date and end_date and end_date < start_date:
            self.add_error('end_date', _("End date cannot be earlier than start date."))
        return cleaned_data
