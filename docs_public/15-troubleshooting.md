---
title: Troubleshooting Guide
slug: troubleshooting
category: Reference & Governance
description: Step-by-step Error -> Cause -> Resolution -> Escalation playbooks for cooldowns, maintenance, quotas, chat connections, calendar sync, ringtones, and support.
order: 15
icon: life-buoy
last_reviewed: 20 Dec 2026
---

# Troubleshooting Guide

Diagnose common errors quickly using **Error -> Verified Cause -> Resolution -> Escalation**.

## 1. Account, Sign-In, Seats & Support Issues

| Error / Symptom | Verified Cause | Step-by-Step Resolution | Escalation Path |
|---|---|---|---|
| **HTTP 429 Cooldown on Sign-In / Reset** | Security rate limit triggered (Login `5/15m`, Register `5/1h`, Reset `3/15m`, Verify `5/15m`, Resend `3/15m`). | Wait for the remaining cooldown shown in the banner, verify your Contributor ID (`#####C`) or email spelling, and retry once. | If blocked unexpectedly for your whole office/team, submit a **Contact & Support** ticket (`SUP-####`). |
| **Account Stuck in Pending Approval** | Self-registered accounts require Platform Administrator review after email verification. | Click your email verification link (valid `24h`), then wait for account approval. | Submit a **Contact & Support** inquiry citing your Contributor ID (`#####C`). |
| **`403 Forbidden` on Workspace URL** | You do not currently hold an active membership in that workspace, or a previous access request expired after **7 days**. | Confirm you are on the right account and click **Request Access** directly on the page. | Contact your **Workspace Admin** directly or raise a **Contact & Support** request. |
| **Seat Limit Reached When Inviting / Adding** | Active workspace memberships have reached the workspace's configured seat limit (pending invites do not count). | Ask a Workspace Admin to review inactive members before sending new invitations. | Ask a **Platform Administrator** to increase the workspace seat limit. |
| **`503 Module Temporarily Unavailable`** | An Administrator has temporarily placed this module into **Maintenance** or **Coming Soon** mode. | Wait briefly and refresh the page; other workspace modules continue working normally. | Contact your **Platform Administrator** or file a support inquiry (`SUP-####`). |
| **Email Verification / Reset Link Expired** | One-time verification and password reset links expire automatically after **24 hours**. | Request a fresh link from the Sign-In or Verification page. | Check spam/junk folders, then contact **Support** if emails do not arrive. |

## 2. Files, Code Reviews & Task Issues

| Error / Symptom | Verified Cause | Step-by-Step Resolution | Escalation Path |
|---|---|---|---|
| **Upload or Restore Rejected: Quota Exceeded** | Active files, historical versions, **Trash items**, Chat attachments, and items awaiting cleanup reached the workspace allocation. | Permanently empty **Trash**, delete unused versions, or replace heavy assets with zero-quota external links (Figma, Google Docs, GitHub). | Ask your Workspace Admin to request a storage expansion from a **Platform Administrator**. |
| **Upload Rejected: File Too Large** | Individual upload exceeds the centralized **20 MB** per-file limit. | Compress the file, split large archives, or attach via an approved external cloud URL. | No per-file override is available above 20 MB; escalate workflow alternatives to your **Workspace Admin**. |
| **Cannot Approve Code Review (`CR-######`)** | Self-approval protection prevents requesters and parent-task assignees from approving their own review regardless of role. | Assign a different active workspace member as reviewer so approval advances the task cleanly. | Ask your **Workspace Manager** or **Workspace Admin** to reassign peer review coverage. |
| **`403 Forbidden` Moving Task to/from Sprint** | Changing sprint or backlog allocation requires **Workspace Manager** or **Workspace Admin** permission. | Contributors can continue editing task details and advancing status within their current sprint; ask a Manager to change sprint assignment. | Ask your **Workspace Admin** if your workspace role needs updating. |
| **Deleted File Still Consumes Quota** | File is still in **Trash** or awaiting automated cleanup retry. | Empty the item from **Trash**; if quota does not release after automated retry, escalate cleanly. | Ask a **Platform Administrator** to inspect **Storage Sync Audit** and pending cleanup alerts. |

## 3. Chat, Calendar & Meet Hub Issues

| Error / Symptom | Verified Cause | Step-by-Step Resolution | Escalation Path |
|---|---|---|---|
| **Chat Status Shows `Reconnecting...`, `Polling`, or `Offline`** | Temporary network drop, browser background throttling, or idle server wake-up interrupted the live WebSocket stream. | Keep the tab open cleanly for a few seconds (`Polling` automatically syncs recent messages), or reload once if `Offline` persists after connectivity returns. | Report recurring disconnects via **Contact & Support** (`SUP-####`) with your workspace name and browser version. |
| **Incoming Call Shows No Ringtone** | Browser autoplay blocked audio before page interaction, status is **Do Not Disturb**, or another open AetherSpace tab owns the sound lock. | Click **Tap to enable sound** inside the call modal, switch status off **Do Not Disturb**, or locate your other active AetherSpace tab. | Verify browser site sound permissions; escalate persistent audio issues with browser details to Support. |
| **`Recipient is unavailable for calls`** | Recipient is already busy in another call/meeting or temporarily restricted from calling features. | Send a direct text message instead or retry after their active session finishes. | For urgent team escalation, message in the workspace channel or contact an Admin if a restriction appeal is needed. |
| **5-Minute Timeout Warning in Video Room** | The workspace video bridge is running in standard public conferencing mode (`meet.jit.si` fallback). | Start or rejoin a fresh room after 5 minutes to continue uninterrupted. | Contact your **Platform Administrator** to enable extended managed video sessions. |
| **Scheduled Meeting Link Shows Expired** | The meeting's `scheduled_end` timestamp has already passed (`M0.5`), or an instant room remained empty for more than **600 seconds (10 min)**. | Ask the organizer to create or schedule a new session in Meet Hub or Calendar. | Ask your **Workspace Manager** to verify whether the Calendar event was rescheduled. |
| **Prompted to Cancel Meeting When Deleting Calendar Event** | The Calendar event is linked to an active Meet Hub room; explicit confirmation is required so rooms are not closed accidentally. | Confirm cancellation only if both the Calendar event and its linked meeting should close cleanly. | Contact the event organizer or **Workspace Admin** before removing shared team events. |
| **Duplicate Tab Feedback Warning in Room** | You opened the same live meeting room across multiple browser tabs. | Close the duplicate tab so only one tab captures your microphone and speaker. | Use headphones if multiple devices test in the same physical room. |
| **Email RSVP Link Expired** | Signed Calendar/Meet email RSVP confirmation links expire automatically after **72 hours**. | Sign in to AetherSpace normally and select **Accepted**, **Tentative**, or **Declined** directly on the Event or Meeting page. | Contact the meeting organizer if the event has already closed. |

---

*Related Guides:* [Policies, Rules & Acceptable Use](14-policies-and-acceptable-use.md) &bull; [Integrations & Self-Hosting Guide](17-integrations-and-self-hosting.md) &bull; [Keyboard Shortcuts & FAQs](16-shortcuts-and-faqs.md)
