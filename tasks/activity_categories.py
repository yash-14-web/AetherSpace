"""
AetherSpace Task Activity Category & Headline Resolution
=========================================================
Provides authoritative classification of TaskActivity records into user-facing
event categories and headlines for the Activity & History tab, ensuring:
1. Code Review activities (requests, status changes, review decisions) are correctly
   classified under 'review' rather than generic 'status'.
2. Bug linking/unlinking activities are strictly identified without collisions with
   tag updates containing the word 'bug'.
3. Sprint Moves cleanly captures sprint assignments and Backlog transitions.
4. Status changes strictly captures task workflow transitions (To Do, In Progress, Done, etc.).
5. Dropdown and filter counters remain consistent with displayed timeline items.
"""

import re
import logging

logger = logging.getLogger('aetherspace.tasks')


def accurate_event_category(activity) -> str:
    """
    Returns the canonical event category string for a TaskActivity instance:
    'review', 'bug', 'subtask', 'comment', 'attachment', 'sprint', 'status', 'assignment', or 'update'.
    """
    msg = (activity.message or '').lower()
    act = getattr(activity, 'action', '')

    # 1. Code Review activities take priority over generic status changes
    #    (Prevents Code Review status changes / decisions from being misclassified under 'status')
    if 'code review' in msg or 'cr-' in msg or 'reviewer feedback' in msg:
        return 'review'

    # 2. Bug linking / unlinking activities
    #    (Strict check: requires BUG_LINKED/BUG_UNLINKED action or explicit linked/attached/detached bug phrase,
    #     avoiding false positives like tag updates containing the tag 'bug')
    if (act in ('BUG_LINKED', 'BUG_UNLINKED') or
            'attached to task' in msg or 'detached from task' in msg or
            'linked bug' in msg or 'unlinked bug' in msg or
            re.search(r'\bb-\d{6}\b', msg)):
        return 'bug'

    # 3. Subtasks
    if 'subtask' in msg:
        return 'subtask'

    # 4. Comments
    if act == 'COMMENTED' or 'added a comment' in msg or 'replied' in msg or 'deleted comment' in msg or 'edited comment' in msg:
        return 'comment'

    # 5. Attachments
    if 'attachment' in msg or 'attached file' in msg or 'document link' in msg or 'removed attachment' in msg:
        return 'attachment'

    # 6. Sprint moves
    if 'moved task to sprint' in msg or 'moved task to backlog' in msg or 'sprint' in msg:
        return 'sprint'

    # 7. Status changes (task status only)
    if (act == 'STATUS_CHANGED' or 'changed status from' in msg or
            'status changed' in msg or 'moved task to to do' in msg):
        return 'status'

    # 8. Assignments
    if act == 'ASSIGNED' or 'assigned task to' in msg or 'reassigned from' in msg:
        return 'assignment'

    return 'update'


def accurate_event_headline(activity) -> str:
    """
    Returns a human-readable headline string for a TaskActivity instance.
    """
    msg = activity.clean_message if hasattr(activity, 'clean_message') else (activity.message or '').strip()

    # 1. Code Review headlines
    if 'Code review' in msg or 'Code Review' in msg or 'CR-' in msg:
        if 'Approved' in msg:
            m = re.search(r'CR-\d+', msg)
            cr_code = m.group(0) if m else 'Code review'
            return f'Code review {cr_code} marked as Approved'
        if 'Changes Requested' in msg:
            m = re.search(r'CR-\d+', msg)
            cr_code = m.group(0) if m else 'Code review'
            return f'Code review {cr_code} requested changes'
        if 'Created Code Review' in msg:
            m = re.search(r'CR-\d+', msg)
            cr_code = m.group(0) if m else 'Code review'
            return f'Requested code review {cr_code}'
        m = re.search(r'CR-\d+', msg)
        cr_code = m.group(0) if m else 'Code review'
        return f'Code review {cr_code} status updated'

    # 2. Comments
    if 'Added a comment' in msg:
        return 'Added a comment'
    if 'Replied to' in msg:
        if ':' in msg:
            return msg.split(':', 1)[0].strip()
        return 'Replied'
    if 'Edited comment' in msg or "Edited " in msg and "comment:" in msg:
        return 'Edited comment'
    if 'Deleted comment' in msg or "Deleted " in msg and "comment:" in msg:
        return 'Deleted comment'

    # 3. Subtasks
    if 'Marked subtask' in msg:
        if 'completed' in msg:
            return 'Marked subtask as completed'
        if 'reopened' in msg:
            return 'Marked subtask as reopened'
        return 'Updated subtask'
    if 'Added subtask' in msg:
        return 'Added subtask'
    if 'Deleted subtask' in msg:
        return 'Deleted subtask'
    if 'Updated subtask' in msg:
        return 'Updated subtask'

    # 4. Attachments
    if 'Attached file' in msg:
        return 'Attached file'
    if 'Attached document link' in msg:
        return 'Attached document link'
    if 'Removed attachment' in msg:
        return 'Removed attachment'

    # 5. Status changes
    if 'Changed status from' in msg:
        return 'Changed status'

    # 6. Sprint moves
    if 'Moved task to Backlog' in msg or 'Moved task to backlog' in msg:
        return 'Moved task to Backlog'
    if 'Moved task to sprint' in msg or 'Moved task to To Do' in msg:
        return 'Moved task to sprint'

    # 7. Assignments
    if 'Assigned task to' in msg:
        return 'Assigned task'
    if 'Reassigned from' in msg:
        return 'Reassigned task'

    # 8. Bugs
    if 'detached from task' in msg or getattr(activity, 'action', '') == 'BUG_UNLINKED':
        return 'Removed linked bug'
    if 'attached to task' in msg or getattr(activity, 'action', '') == 'BUG_LINKED' or 'linked bug' in msg.lower():
        return 'Added a linked bug'

    # 9. Task creation
    if 'Created task' in msg:
        return 'Created task'

    return msg.split(':')[0] if ':' in msg else msg


def setup_activity_category_patch():
    """
    Installs the accurate properties onto TaskActivity without modifying tasks/models.py.
    Called on app startup in TasksConfig.ready().
    """
    try:
        from tasks.models import TaskActivity
        TaskActivity.event_category = property(accurate_event_category)
        TaskActivity.event_headline = property(accurate_event_headline)
    except Exception as e:
        logger.exception("Failed to install TaskActivity event_category patch: %s", e)

