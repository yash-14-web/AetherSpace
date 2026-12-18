---
title: Policies, Rules & Acceptable Use
slug: policies-and-acceptable-use
category: Reference & Governance
description: Reference all approved operational policies for quotas, temporary access grants, file accounting, code review independence, and Meet Acceptable Use.
order: 14
icon: book-open
last_reviewed: 18 Dec 2026
---

# Policies, Rules & Acceptable Use

This guide summarizes the owner-approved operational rules enforced across AetherSpace so every member knows how permissions, capacity, and safety work.

## 1. Governance & Capacity Policies

| Policy Area | Approved Rule |
|---|---|
| **Quota Modification Authority** | Only **Platform Administrators** can adjust workspace seat limits or storage allocations. Workspace Admins see read-only capacity metrics. |
| **No Reduction Below Usage** | Seat or storage quotas cannot be lowered below active seats or current deduplicated storage consumption. |
| **Active Seat Counting** | Only **active** memberships count toward seat limits. Pending invitations do not reserve seats. |
| **File & Trash Accounting** | Files up to **20 MB**, historical versions, trashed items, and files pending physical deletion all count toward quota until cleanup finishes. External links use 0 bytes. |
| **Pending Access Request Expiry** | Unreviewed access requests expire automatically after **7 days**. |
| **Custom Temporary Access Duration** | Approved temporary grants support **1–720 hours** and expire automatically when elapsed. |
| **Member Removal Integrity** | Removing a user from a workspace revokes workspace access immediately while preserving historical work records. |

## 2. Engineering Workflow Rules

* **Independent Code Review:** Requesters and parent-task assignees cannot self-approve their own `CR-######` code review, regardless of Manager or Admin role.
* **Optional Task Subtasks:** Subtasks are optional during task creation so lean tasks need no artificial filler items.
* **Platform Admin Self-Lockout Guard:** AetherSpace protects against accidental removal or deactivation of the final active Platform Administrator.

## 3. Meet Acceptable Use & 31-Day Restrictions

* Video rooms and 1-on-1 calling require respectful team conduct and genuine collaboration (automated room spam and intentional abuse are prohibited).
* Suspected violations are always **reviewed manually by Platform Administrators** using server-verifiable evidence—never automated browser penalties.
* Confirmed violations impose a **31-day restriction** on starting/joining Meet Hub rooms and Chat calls while keeping Chat text messaging and all other modules working normally.
* Coarse client admission metadata (browser family, OS family, device class) is cleared automatically after **90 days**. Users receive automatic restoration when a 31-day restriction expires and may file an **Appeal** anytime in Meet Hub.

* **Authorized Access Boundaries:** Hosted AetherSpace instances require explicit account approval and workspace membership; open-source software licensing grants no right to access hosted private workspaces or other members' data.

---

*Related Guides:* [Troubleshooting Guide](15-troubleshooting.md) &bull; [Meet Hub & 1-on-1 Calling](09-meet-hub-and-calling.md) &bull; [Integrations & Self-Hosting Setup](17-integrations-and-self-hosting.md) &bull; [Privacy Policy](/privacy/) &bull; [Terms of Service](/terms/)
