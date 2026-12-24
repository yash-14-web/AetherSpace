---
title: Tasks, Sprints & Backlog Planning
slug: tasks-sprints-and-backlog
category: Engineering Execution
description: Manage collision-safe 6-digit tasks (######), Kanban columns, sprint cycles, optional subtasks, attachments, and chronological activity history.
order: 4
icon: layers
last_reviewed: 20 Dec 2026
---

# Tasks, Sprints & Backlog Planning

AetherSpace organizes day-to-day engineering work around unique 6-digit tasks (such as `619347`) organized inside sprints and Kanban stages.

## 1. Task Workflow Stages

```mermaid
flowchart LR
    T1[TODO] --> T2[IN PROGRESS]
    T2 --> T3[CODE REVIEW]
    T3 --> T4[TESTING]
    T4 --> T5[DONE]
```

* **Collision-Safe IDs:** Every task receives an automatically generated six-digit numeric code (`######`) that stays human-readable across commits, PR titles, chat, and timesheets.
* **Task Fields:** Title, rich Markdown description, Priority (`LOW`, `MEDIUM`, `HIGH`, `URGENT`), Assignee (validated against active members of the same workspace), Due Date, Sprint, Estimated Hours, and Tags.
* **Optional Subtasks:** Checklist subtasks are **optional**—you can create focused tasks directly without subtasks, or add ordered checklist steps whenever a deliverable benefits from breakdown.
* **Attachments:** Binary files attached to tasks consume workspace storage quota and support up to **20 MB per file**; external URL references consume zero binary quota.

## 2. Kanban Board, Sprints & Backlog

1. **Kanban Board:** Visualize tasks grouped by column (`TODO`, `IN_PROGRESS`, `CODE_REVIEW`, `TESTING`, `DONE`) and update status smoothly as work advances.
2. **Sprints:** Create timeboxed delivery cycles with a Sprint Name, Goal, Start Date, End Date, and Sprint Status (`PLANNING`, `ACTIVE`, `COMPLETED`). Sprint effort totals combine estimated tasks and optionally estimated bugs (`DONE` tasks plus `RESOLVED`/`CLOSED` bugs for completed effort), while the Unestimated Items counter tracks both tasks and bugs that have no estimate set (`--`).
3. **Backlog Triage:** Quick-create backlog items or promote unscheduled tasks into an active sprint when capacity opens up. Moving tasks or bugs **between Backlog and a Sprint** requires **Workspace Manager** or **Workspace Admin** permission (Contributors can still edit task details and advance statuses within their existing sprint).

![AetherSpace Task Detail view showing workflow stage, metadata, and collaboration layout](/static/images/landing/task-detail-real.png)

## 3. Chronological Activity History

Every stage change, reassignment, sprint update, comment, attachment, linked bug, and code review milestone is appended to the **Task Activity & History** timeline so teammates can audit how a ticket evolved without digging through chat logs.

---

*Related Guides:* [Code Reviews & PR Verification](05-code-reviews.md) &bull; [Bug Management & Defect Triage](06-bug-management.md) &bull; [Time Tracking & Effort Logs](07-time-tracking.md)
