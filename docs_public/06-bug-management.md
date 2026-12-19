---
title: Bug Management & Defect Triage
slug: bug-management
category: Engineering Execution
description: Report defects with B-###### IDs (e.g. B-882316), severity ratings, environment tags, 20 MB evidence attachments, and bi-directional task links.
order: 6
icon: bug
last_reviewed: 17 Dec 2026
---

# Bug Management & Defect Triage

Defects in AetherSpace follow a structured triage workflow designed so engineers can reproduce failures immediately without hunting across chat messages.

## 1. Defect Identifiers (`B-######`)

Every logged defect automatically receives a unique `B-`-prefixed six-digit identifier—such as **`B-882316`**. This makes defects unmistakable in global search, Kanban cards, chat threads, and time logs.

## 2. Capturing Actionable Defect Reports

When logging a bug, provide:

| Field | Options / Purpose |
|---|---|
| **Severity** | `SEV1` (Critical/Blocker), `SEV2` (Major), `SEV3` (Moderate), `SEV4` (Minor) |
| **Priority** | `LOW`, `MEDIUM`, `HIGH`, `CRITICAL` |
| **Environment** | `PRODUCTION`, `STAGING`, `DEVELOPMENT`, `QA` plus optional browser/device notes |
| **Reproduction** | Separate fields for **Steps to Reproduce**, **Expected Result**, and **Actual Result** |
| **Estimated Hours (Optional)** | Planned effort in fractional hours (`0.25h` increments) used by Sprint Planning without affecting logged Time Tracking hours; historical bugs remain unestimated (`—`) |
| **Evidence Attachments** | Screenshots, logs, or HAR captures stored privately (up to **20 MB per file**) |

## 3. Bi-Directional Task Linkage & Bug Board

* Link any defect directly to a parent **6-digit Task** in the same workspace.
* Track defect triage across the **Bug Dashboard** and **Bug Board** (`OPEN`, `IN_PROGRESS`, `RESOLVED`, `CLOSED`).
* Filter the board by severity, priority, assignee, reporter, or linked task.

---

*Related Guides:* [Tasks, Sprints & Backlog Planning](04-tasks-sprints-and-backlog.md) &bull; [Files, Versioning & Quotas](11-files-and-quotas.md)
