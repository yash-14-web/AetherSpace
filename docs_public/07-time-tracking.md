---
title: Time Tracking & Effort Logs
slug: time-tracking
category: Engineering Execution
description: Track real work effort with persistent circular stopwatches, overnight manual entries, 9 work categories, Day View navigation, and CSV exports.
order: 7
icon: clock
last_reviewed: 20 Dec 2026
---

# Time Tracking & Effort Logs

Track engineering, review, design, and meeting effort directly against workspace tasks or general workspace activity without external timesheet tools.

## 1. Live Circular Stopwatch

1. Choose a **6-digit Task** (such as `619347`), a linked **Defect (`B-######`)**, or **General Workspace Activity**.
2. Start the live circular stopwatch (`HOURS : MINS : SECS`). Because timer state persists on the server, refreshing the page or switching tabs will not lose elapsed time.
3. Use **Pause**, **Resume**, **Switch Task**, or **Stop** directly from the stopwatch or header controls.

## 2. Manual Entries & Overnight Shifts

Forgot to start a timer earlier? Open **Log Time Manually**, select the date, start time, and end time, and AetherSpace computes elapsed duration automatically—including overnight work sessions crossing midnight.

### Supported Work Categories (9 Types)

* `Development`
* `Design`
* `API integration`
* `Code review`
* `Bug fixes`
* `Documentation`
* `Meeting`
* `Research`
* `Other`

## 3. Day View & CSV Timesheet Export

Navigate backward or forward day-by-day in **Detailed Day View** to inspect logged hours against estimated task hours, or export filtered workspace time logs cleanly to **CSV**. Notes support up to **1,000 characters** (backed by unbounded text storage so metadata tags like `[Category]`, `[Bug: B-######]`, or `[Billable]` never truncate entries).

> **Verification Status Notice:** Expanded note storage is applied and active; owner manual verification of long-note submission remains **pending**.

---

*Related Guides:* [Tasks, Sprints & Backlog Planning](04-tasks-sprints-and-backlog.md) &bull; [Bug Management & Defect Triage](06-bug-management.md)
