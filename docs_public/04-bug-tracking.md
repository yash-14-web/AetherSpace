---
title: Bug Management & Triage
slug: bug-tracking
category: Engineering Workflow
description: Report defects with B-###### IDs, classify severity and environment, attach reproduction steps, and link bugs directly to tasks.
order: 4
icon: bug
---

# Bug Management & Triage

Defects in AetherSpace follow a structured lifecycle designed to help engineering teams reproduce, prioritize, and verify fixes without losing context.

## 1. Defect Identifiers (`B-######`)

Every reported defect receives a collision-safe `B-`-prefixed 6-digit code (for example, `B-882316`). This keeps bug IDs instantly distinguishable from tasks (`619347`) and code reviews (`CR-619347`) in search, chat, and timesheets.

## 2. Reporting an Actionable Defect

When logging a bug, capture structured engineering details:

* **Severity (`SEV1` – `SEV4`)**: Operational impact from critical outage (`SEV1`) to minor cosmetic defect (`SEV4`).
* **Priority**: `LOW`, `MEDIUM`, `HIGH`, or `CRITICAL`.
* **Environment**: `PRODUCTION`, `STAGING`, `DEVELOPMENT`, or `QA`, plus optional browser/device notes.
* **Reproduction Details**: Separate fields for **Steps to Reproduce**, **Expected Result**, and **Actual Result**.
* **Workspace Module**: Tag the affected subsystem so teams can filter defects cleanly.

## 3. Bi-Directional Task Linkage

Bugs can be linked directly to a parent **6-digit Task** inside the same workspace:

* Viewing the task shows all open or resolved defects attached to it.
* Viewing the bug lets engineers jump straight to the underlying engineering task and log bug-fix time against it.
* Use the **Bug Dashboard** and **Bug Board** to monitor open defect counts by severity and status (`OPEN`, `IN_PROGRESS`, `RESOLVED`, `CLOSED`).
