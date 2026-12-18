---
title: Dashboards, Global Search & Navigation
slug: dashboards-and-navigation
category: Foundations
description: Navigate the Master Dashboard, Workspace Dashboard, global navigation rail, Team Pulse, Team Channels, and Ctrl+K command search.
order: 3
icon: layout
last_reviewed: 18 Dec 2026
---

# Dashboards, Global Search & Navigation

AetherSpace tailors your landing view to your scope of work so contributors stay focused on daily execution while managers and platform leads maintain cross-workspace visibility.

## 1. Three Dashboard Tiers

1. **Workspace Dashboard:** Your daily execution cockpit inside a single workspace.
   * **Active Snapshot:** Open tasks, defect breakdown, pending code reviews, and workspace storage consumption.
   * **Team Pulse & Activity:** Chronological feed combining authorized task updates, defect events, file versions/uploads, and workspace meetings.
   * **Team Channels:** Authorized channel previews formatted cleanly as readable plain text without exposing private Direct Messages.
   * **Interactive Filters:** Filter active work streams by priority, status, or teammate cleanly with explicit empty states when no items match.
2. **Master Dashboard:** Available to **Platform Administrators**, **Global Managers**, and **Workspace Admins / Managers** across the workspaces they manage or administer. Aggregates multi-workspace work queues, storage consumption, team activity, and upcoming meetings while honoring strict workspace boundaries.
3. **Platform Admin Console:** Strictly restricted to **Platform Administrators** for onboarding approvals, seat/storage quotas, Meet Governance, audit logs, module switches, and workbook backups.

> **Verification Note:** Standard Master Dashboard & Workspace Dashboard workflows are owner-accepted; cross-user Contributor redirect checks and single-workspace Manager routing checks are included in final multi-user staging verification.

## 2. Unified Application Navigation (`CHAT-UI-01` Layout)

| Navigation Region | Shortcuts & Tools |
|---|---|
| **Full-Width Top Bar** | Official AetherSpace brand link (shown once), Global Search (`Ctrl + K` / `Cmd + K`), Notification Bell, Theme Toggle, and Availability & Profile menu |
| **Unified Left Sidebar** | Positioned cleanly beneath the top bar (`Ctrl + B` / `Cmd + B` collapses sidebar): Dashboard, Time Tracking, Calendar, Files, Meet Hub, Chat, Notifications, Profile, and Settings |
| **Workspace Tree** | Active Workspace switcher, Team Roster, Workspace Dashboard, Project Details, and Workspace Chat |

## 3. Global Search (`Ctrl + K` / `Cmd + K`)

Press **`Ctrl + K`** (or **`Cmd + K`** on macOS) anywhere in AetherSpace to jump directly to:

* Six-digit Tasks (`619347`) and Bugs (`B-882316`)
* Code Reviews (`CR-619347`)
* Workspace Members (`#####C` or name) and Files

Search respects workspace membership strictly—results only appear from workspaces you actively belong to.

---

*Related Guides:* [Workspaces, Roles & Permissions](02-workspaces-and-roles.md) &bull; [Keyboard Shortcuts & FAQs](16-shortcuts-and-faqs.md)
