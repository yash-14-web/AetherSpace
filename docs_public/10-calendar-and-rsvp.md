---
title: Calendar & Email Invitations
slug: calendar-and-rsvp
category: Collaboration & Storage
description: Use Month, Week, and Day schedules, two-way Meet Hub synchronization, and secure 72-hour Yes/Maybe/No email RSVP confirmations.
order: 10
icon: calendar
last_reviewed: 20 Dec 2026
---

# Calendar & Email Invitations

AetherSpace Calendar brings sprint milestones, team schedules, work sessions, and synchronized Meet Hub meetings together with timezone-aware delivery.

> **Verification Status Notice:** Bidirectional synchronization, attendee RSVP logic, and signed email templates are implemented; live end-to-end inbox delivery across staging remains **pending staging deployment verification**.

## 1. Calendar Views & Event Types

* Switch seamlessly between **Month**, **Week**, and **Day** views under **Workspace Calendar** or **My Calendar**.
* Link events directly to **Tasks (`######`)**, **Bugs (`B-######`)**, or **Meet Hub video rooms**, and format meeting agendas cleanly using Markdown.
* Schedules render in your configured **Profile Timezone** across both the web calendar and notification emails.

## 2. Two-Way Meet Hub Synchronization

* Meetings scheduled from Meet Hub stay synchronized with their linked Calendar event automatically—preventing duplicate agenda entries.
* **Private 1-on-1 Chat Calls Excluded:** Direct message personal calls remain private to the two participants and are **excluded** from shared Calendar and Meet Hub listings. Use **Meet Hub History → My Chat Calls** or the DM call card to review past personal calls.
* **Meetings Filter:** Selecting the **Meetings** filter (`?cats=meetings`) includes both standalone Meet Hub sessions and meeting-linked Calendar events consistently.
* Editing event time, title, or invitees updates the linked meeting cleanly while **preserving existing RSVP responses** (`Accepted`, `Tentative`, `Declined`) for continuing attendees.
* Deleting an active meeting-linked Calendar event requires explicit cancellation confirmation so linked meeting rooms are ended cleanly without losing historical attendance logs.
* Rejoining an active meeting after leaving creates a **new attendance session row** so earlier session durations remain accurate.

## 3. Signed 72-Hour Email RSVP Flow

Invitation, rescheduling, participant addition/removal, and cancellation emails include direct **Yes**, **Maybe**, and **No** response actions:

```mermaid
flowchart LR
    M["Click Yes / Maybe / No in Email"] --> G["Open Confirmation Page"]
    G --> C{"Signed Token Valid <= 72h & Authenticated?"}
    C -->|"Confirm Button Clicked"| S["Update Calendar + Meet RSVP"]
    C -->|"Expired > 72h"| E["Sign In to Respond on Event Page"]
```

* Opening an email RSVP link loads a **confirmation page first**—email link scanners or accidental previews cannot change your attendance status automatically.
* Confirmation tokens are bound to your recipient account and **expire automatically after 72 hours**. If expired, sign in normally and respond directly on the Event or Meeting page.

---

*Related Guides:* [Meet Hub & 1-on-1 Calling](09-meet-hub-and-calling.md) &bull; [Troubleshooting Guide](15-troubleshooting.md)
