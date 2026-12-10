---
title: Workspaces, Dashboards & Access Control
slug: workspaces-and-roles
category: Foundations
description: Understand workspace isolation, Admin/Manager/Contributor roles, Master vs. Workspace Dashboards, and Temporary Access Grants.
order: 2
icon: shield
---

# Workspaces, Dashboards & Access Control

Every project, sprint, bug report, chat channel, file, and calendar event in AetherSpace belongs strictly to its **Workspace**.

## 1. Multi-Workspace Isolation

A single contributor can belong to multiple workspaces with a different role in each — for instance, **Manager** in `Product Core` and **Contributor** in `Mobile App`.

* Non-members cannot view a workspace's tasks, defects, messages, schedules, or files.
* Protected routes verify membership and role permissions on the server on every request.
* If you visit a workspace you do not belong to, AetherSpace blocks access (`403 Forbidden`) and allows you to submit a **Workspace Access Request** for Admin review.

## 2. Workspace Roles Matrix

| Capability | Admin | Manager | Contributor |
|---|:---:|:---:|:---:|
| View workspace tasks, bugs, chat & files | Yes | Yes | Yes |
| Create & update assigned tasks / log time | Yes | Yes | Yes |
| Report bugs & link defects to tasks | Yes | Yes | Yes |
| Create sprints & coordinate team deliverables | Yes | Yes | — |
| Invite members & configure workspace settings | Yes | Limited | — |
| Manage seat limits, quotas & approve access grants | Yes | — | — |

## 3. Three Tiers of Dashboards

AetherSpace provides distinct views depending on your scope of work:

1. **Workspace Dashboard**: Your daily tactical cockpit for one workspace — active sprint progress, open bugs, pending code reviews, 7-week deliverables throughput, and today's agenda.
2. **Master Dashboard**: A cross-workspace command view for managers and multi-team contributors to track tasks, defects, and deliverables across every workspace they belong to.
3. **Admin Console**: Available strictly to Platform Administrators for user registration approvals, module availability gates, audit logs, storage synchronization, and data backups.

## 4. Temporary Access Grants

Need to perform a restricted action once without permanent role escalation? Submit a **Global Access Request** specifying the action, urgency level, and duration (`One-Time`, `1 Hour`, `4 Hours`, `Today`, or custom). Administrators can approve time-bounded **Temporary Access Grants** that expire automatically.
