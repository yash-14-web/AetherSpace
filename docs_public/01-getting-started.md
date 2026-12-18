---
title: Getting Started & Email Verification
slug: getting-started
category: Foundations
description: Register your account, verify your email, complete Platform Admin approval, sign in with your Contributor ID or email, and understand sign-in rate limits.
order: 1
icon: rocket
last_reviewed: 17 Dec 2026
---

# Getting Started & Email Verification

AetherSpace is built so small engineering teams (5–15 members) can onboard cleanly while keeping workspace access strictly governed by Platform Administrators.

## 1. Registration, Email Verification & Admin Approval

Your account progresses through four clear stages before entering a team workspace:

```mermaid
flowchart LR
    A[Create Account] --> B[Verify Email Link]
    B --> C[Pending Admin Approval]
    C -->|Approved| D[Sign In Enabled]
    C -->|Rejected or Suspended| E[Access Denied]
```

1. Open **Create Account** from the sign-in screen and provide your full name, email address, and strong password.
2. AetherSpace automatically generates your unique permanent **Contributor ID** in the format `#####C` (five digits followed by `C`, such as `26457C`).
3. Open the verification email and click the one-time **Verify Email** confirmation link (valid for **24 hours**).
4. Wait for a **Platform Administrator** to review and approve your account. New accounts start in **Pending Approval** until reviewed.

> **Why both email verification and Admin approval?** Email confirmation verifies your inbox ownership, while Administrator approval prevents uninvited accounts from discovering private workspace rosters.

## 2. Dual-Identifier Sign-In (`#####C` or Email)

Once verified and approved, you can sign in using either identifier on the login page:

| Login Identifier | Example | Best Used For |
|---|---|---|
| **Contributor ID** | `26457C` | Fast daily login, team directory lookup, and `@mentions` |
| **Email Address** | `alex@team.dev` | Initial sign-in or password recovery |

### Password Reset & Security Cooldowns

If you forget your password, select **Forgot Password** on the sign-in page. Reset links are cryptographically signed and expire automatically after **24 hours**.

To protect accounts against automated abuse, AetherSpace enforces automatic rate-limit cooldowns:

| Action | Allowance | Cooldown Window |
|---|---|---|
| Sign In | 5 attempts | 15 minutes |
| New Registration | 5 submissions | 1 hour |
| Forgot Password | 3 requests | 15 minutes |
| Email Verification / Resend | 5 checks / 3 resends | 15 minutes |

## 3. Initial Profile, Timezone & Theme Setup

After signing in, visit **Profile** or **Settings** from the global rail:

* **Availability Status:** Choose **Available**, **Busy**, **Do Not Disturb**, **Away**, or **Out of Office**, with an optional custom status message and expiry timer. Joining a meeting or call automatically shows **In a meeting** without overwriting your chosen manual status.
* **Timezone:** Set your local timezone so task due dates, sprint milestones, and calendar schedules render accurately for you.
* **Theme:** Toggle between **Obsidian Dark** and **Clean Light** modes anytime from the theme switch.

---

*Related Guides:* [Workspaces, Roles & Permissions](02-workspaces-and-roles.md) &bull; [Profile, Presence & Themes](12-profile-notifications-and-settings.md) &bull; [Troubleshooting Guide](15-troubleshooting.md)
