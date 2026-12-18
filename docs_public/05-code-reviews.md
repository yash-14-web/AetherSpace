---
title: Code Reviews & PR Verification
slug: code-reviews
category: Engineering Execution
description: Link GitHub Pull Requests using CR-###### review requests, enforce independent peer approval, and advance verified tasks cleanly to Testing.
order: 5
icon: git-pull-request
last_reviewed: 17 Dec 2026
---

# Code Reviews & PR Verification

AetherSpace ties peer review directly to engineering tasks using `CR-######` review records (for example `CR-619347`) so code verification never disconnects from sprint progress.

## 1. Review Lifecycle & States

```mermaid
flowchart LR
    R1[REQUESTED] --> R2[IN REVIEW]
    R2 --> R3[CHANGES REQUESTED]
    R3 --> R2
    R2 --> R4[APPROVED]
    R4 --> R5[MERGED]
    R2 --> R6[CLOSED]
```

## 2. Requesting & Reviewing a Pull Request

1. Open the parent 6-digit Task and click **Request Code Review** (the dialog scrolls smoothly while keeping the header and submit actions pinned).
2. Paste your **GitHub Pull Request URL**, summarize test notes in Markdown, and pick an active workspace member as reviewer using the searchable user picker.
3. Reviewers record comments, request changes (`CHANGES_REQUESTED`), or approve (`APPROVED`).

## 3. Independent Review & Workflow Guardrails

* **No Self-Approval:** A review requester or parent-task assignee **cannot approve their own code review**—regardless of whether they hold Manager, Workspace Admin, or Platform Admin roles. Another eligible workspace teammate must review and approve.
* **Automatic Task Progression:** When a review transitions to **APPROVED** and the parent task is eligible for transition, AetherSpace advances the parent task cleanly toward **Testing**.
* **Same-Workspace Reviewer Validation:** Only active members of the task's workspace can be assigned as reviewers.

> **Verification Note:** Updated peer-review guardrails and optional-subtask updates are implemented and system-checked; multi-user interactive sign-off runs during staging QA.

---

*Related Guides:* [Tasks, Sprints & Backlog Planning](04-tasks-sprints-and-backlog.md) &bull; [Troubleshooting Guide](15-troubleshooting.md)
