---
title: Workspace Admin & Support Tickets
slug: workspace-administration-and-support
category: Preferences & Administration
description: Manage workspace invitations, member removal, read-only quota visibility, module maintenance notices, and native Contact & Support tickets (SUP-####).
order: 13
icon: settings
last_reviewed: 20 Dec 2026
---

# Workspace Admin & Support Tickets

Workspace Administrators keep their team roster organized cleanly while Platform Administrators manage platform-wide quotas, approvals, and service governance.

## 1. Team Management & Read-Only Quotas

* **Invitations:** Send workspace invitations by email. Unaccepted invitations stay pending without consuming active seat capacity until accepted.
* **Member Removal:** Workspace Admins can revoke active workspace memberships when someone leaves a project; historical tasks, comments, bugs, and messages authored by that contributor remain preserved cleanly for audit continuity.
* **Account Deactivation vs. Permanent Deletion:** Permanent self-service or Admin user account deletion is **not currently implemented** (intentionally deferred to protect workspace ownership, audit logs, and historical contributions). Deactivating an account blocks sign-in and invalidates pending links while preserving history.
* **Read-Only Capacity View:** Inside **Workspace Settings**, active seats, remaining seats, and storage utilization are shown transparently. Only **Platform Administrators** can change seat limits or storage quotas.

## 2. Organization Chart & Role Distinction

View reporting structure and roles per workspace without confusing local workspace roles with global platform privileges. Creating a workspace as a Global Manager grants **Workspace Admin** inside that workspace only—never Platform Admin Console access.

## 3. Module Availability & Support Tickets (`SUP-####`)

* **Module Status Notices:** If a platform module is placed into **Maintenance** or **Coming Soon** mode by a Platform Administrator, AetherSpace displays a clear status notice and restricts actions safely until re-enabled.
* **Contact & Support (`SUP-####`):** Need help with account approval, access requests, or bug reports? Submit a ticket via **Contact & Support** to receive a trackable `SUP-####` support reference and structured replies.

---

*Related Guides:* [Workspaces, Roles & Permissions](02-workspaces-and-roles.md) &bull; [Policies, Rules & Acceptable Use](14-policies-and-acceptable-use.md)
