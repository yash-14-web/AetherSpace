---
title: Meet Hub & 1-on-1 Calling
slug: meet-hub-and-calling
category: Collaboration & Storage
description: Use meet-xxxx-xxxx video rooms, pre-join code sharing, 600s room grace, 1-on-1 DM calls, single-tab ringtone rules, busy protection, and Acceptable Use rules.
order: 9
icon: video
last_reviewed: 18 Dec 2026
---

# Meet Hub & 1-on-1 Calling

Meet Hub brings workspace standups, sprint planning sessions, and 1-on-1 audio/video calls inside your authorized AetherSpace workspaces.

> **Verification Status Notice:** Single-tab workflows, Acceptable Use rules, and isolated automated lifecycle checks are complete. Live **multi-user calling, cross-browser ringtone coordination, and multi-party room checks remain pending staging deployment verification**.

## 1. Instant & Scheduled Meeting Rooms

* Every meeting generates a short shareable code such as `meet-k7xp-2m9q` alongside a canonical workspace link.
* **Share Before Joining:** As soon as you create an Instant Meeting, you can copy the meeting code or link immediately from the setup confirmation before entering the video stage.
* **Scheduled Meetings & Calendar Sync:** Meetings scheduled in Meet Hub appear automatically on your workspace Calendar without duplicating events, and expire cleanly once their scheduled end time passes.
* **Leave vs. End Meeting for Everyone:**
  * Choosing **Leave Meeting** exits only your session while keeping the room live for remaining participants.
  * Choosing **End Meeting for Everyone** (organizer action) terminates the room immediately for all attendees.

```mermaid
flowchart LR
    C["Room Created"] --> L["Live Session"]
    L -->|"All Participants Leave"| G["Empty Grace: 600s"]
    G -->|"Participant Rejoins within 600s"| L
    G -->|"Idle over 600s"| E["Room Ended"]
    L -->|"Host Ends for Everyone"| E
```

## 2. Call Timers, Busy Rules & Presence

| Behavior | Configured Rule | What Users Experience |
|---|---|---|
| **Ringing Timeout** | 45 seconds | Unanswered 1-on-1 calls transition cleanly to Missed and stop ringing. |
| **Accepted-Call Join Window** | 30 seconds | After accepting, participants have 30 seconds to join the media room cleanly. |
| **Instant Empty-Room Grace** | 600 seconds (10 minutes) | If everyone disconnects temporarily, participants have 10 minutes to rejoin via the same link. |
| **One Active Call Rule** | Strict busy & cross-call lock | Calling someone already ringing, in a 1-on-1/channel call, or in a live Meet room returns a polite busy/unavailable notice while preserving the first session. |
| **Incoming Call Ringtone** | Single-tab ownership & DND mute | Loops in one active tab (`Do Not Disturb` mutes audio). Displays **Tap to enable sound** if browser autoplay blocks audio. |
| **Derived Presence** | `In a meeting` | Updates automatically once joined or accepted (never while merely ringing) and restores your prior valid manual status when the last call ends. |

```mermaid
flowchart LR
    S["Start 1-on-1 Call"] --> P{"Busy or Calling Restricted?"}
    P -->|"Available"| R["Ringing 45s max, Accept, Live Call"]
    P -->|"Busy or Restricted"| B["First Session Preserved, Notice Shown"]
```

## 3. Acceptable Use & Temporary Calling Restrictions

* Meet Hub and Chat calling exist for legitimate workspace collaboration. Abusive room spam or harassment is reviewed manually by **Platform Administrators** using factual evidence (there are no automated penalties).
* Confirmed violations apply a **31-day Meet & Chat Calling restriction**. Restricted users continue accessing normal Chat messaging, Tasks, Bugs, Files, and Calendar normally.
* Restrictions lift automatically on expiry, and users can submit an **in-app Appeal** for administrative review. If a caller dials a restricted recipient, AetherSpace displays **"Recipient is unavailable for calls"** without disclosing moderation details.

---

*Related Guides:* [Team Chat & Direct Messages](08-team-chat-and-dms.md) &bull; [Calendar & Email Invitations](10-calendar-and-rsvp.md) &bull; [Troubleshooting Guide](15-troubleshooting.md)
