---
title: Workspaces, Roles & Permissions
slug: workspaces-and-roles
category: Foundations
description: Understand multi-tenant workspace isolation, Platform Admin vs Workspace roles, workspace creation, active seat counting, and Temporary Access Grants.
order: 2
icon: shield
last_reviewed: 18 Dec 2026
---

# Workspaces, Roles & Permissions

Every project, sprint, task, bug report, chat channel, calendar event, and uploaded file in AetherSpace belongs strictly to one **Workspace**.

## 1. Global Roles vs. Workspace Roles

AetherSpace separates your **Global Account Role** from your **Workspace Membership Role** inside each workspace:

```mermaid
flowchart TD
    G["Global Account Role"] --> PA["Platform Admin: Global Console & Quotas"]
    G --> GM["Manager: Multi-Workspace Views"]
    G --> GC["Contributor: Standard Account"]
    W["Workspace Membership Role"] --> WA["Workspace Admin: Workspace Settings & Members"]
    W --> WM["Manager: Sprints, Tasks & Coordination"]
    W --> WC["Contributor: Daily Execution"]
```

* You can hold **different roles in different workspaces**—for example, **Workspace Admin** in `Product Core` and **Contributor** in `Mobile App`.
* If a **Global Manager** creates a new workspace, they automatically become **Workspace Admin** of that workspace while keeping their global **Manager** role (workspace creation never grants access to the global Platform Admin Console).
* Non-members visiting any workspace URL receive **`403 Forbidden`** and can raise a **Workspace Access Request** for review.

## 2. Role Permissions Matrix

| Capability | Platform Admin | Workspace Admin | Manager | Contributor |
|---|:---:|:---:|:---:|:---:|
| Modify workspace seat limits & storage quotas | Yes | No *(Read-Only)* | No | No |
| Approve new user accounts & global access grants | Yes | No | No | No |
| Access Platform Admin Console & Governance | Yes | No | No | No |
| Configure workspace settings & invite/remove members | Platform-wide | Own workspace | Limited | No |
| Create sprints & coordinate deliverables | Yes | Yes | Yes | No |
| Create tasks, report bugs, chat, track time & upload files | Yes | Yes | Yes | Yes |

## 3. Seat Quotas & Pending Invitations

* **Active Seats Only:** Only **active** workspace memberships count toward a workspace's allocated seat limit.
* **Pending Invitations:** Unaccepted workspace invitations do **not** reserve or consume seats. Seat capacity is enforced transactionally at invitation acceptance, direct member addition, or access approval.
* **Quota Modifications:** Only a **Platform Administrator** can raise or lower workspace seat limits or storage allocations. Quota reductions below current live usage are blocked automatically.

## 4. Temporary Access Grants & Expiry Rules

When a contributor needs time-bounded elevated access to a workspace or restricted tool:

1. Submit a **Access Request** specifying the target, urgency, reason, and requested duration (`One-Time`, `1 Hour`, `4 Hours`, `Today`, or custom **1–720 hours**).
2. Unreviewed pending requests **expire automatically after 7 days**.
3. Approved custom temporary grants run strictly between **1 and 720 hours** and expire automatically when the window ends.

---

*Related Guides:* [Dashboards, Global Search & Navigation](03-dashboards-and-navigation.md) &bull; [Policies, Rules & Acceptable Use](14-policies-and-acceptable-use.md)
