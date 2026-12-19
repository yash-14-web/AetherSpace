---
title: Brevo SMTP Email & Calendar RSVP Delivery Guide
category: Service Integration Guides
order: 4
last_reviewed: 18 Dec 2026
---

# Brevo SMTP Email & Calendar RSVP Delivery Guide

## 1. Role in AetherSpace

Brevo handles outgoing transactional emails: account email verification (`24h` one-time token), password resets (`24h` token), workspace invitations, native `SUP-####` support ticket notifications, and **Calendar & Meet Hub invitation/reschedule/cancellation/participant emails** with signed **Yes / Maybe / No** RSVP links. When SMTP credentials are omitted in local development, AetherSpace falls back cleanly to `CleanConsoleEmailBackend`.

```mermaid
flowchart LR
    Action["Committed Event or Auth Action"] -->|"on_commit"| EmailSvc["notifications/email_service.py"]
    EmailSvc -->|"Signed 72h Token"| Brevo["Brevo SMTP Relay"]
    Brevo --> Inbox["Recipient Inbox"]
    Inbox -->|"GET Click"| ConfirmPage["Confirmation Screen"]
    ConfirmPage -->|"Authenticated CSRF POST"| Update["Update Calendar + Meet RSVP"]
```

## 2. Free Tier vs. Paid Plan Comparison *(Verified 18 Dec 2026)*

| Tier | Pricing | Daily / Monthly Sending Limits | Notes |
|---|---|---|---|
| **Free Plan** | **`$0/mo`** | **300 emails/day** (resets every 24h; no rollover; up to `1,000` queued overflow retries); `100,000` contacts, `1` user seat | Includes "Sent with Brevo" footer; sufficient for 5–15 person workspace notifications and RSVPs. |
| **Starter Plan** | **~$9/mo** | Starts at **5,000 emails/month**; **no 300/day cap** | Removes daily cap if larger teams trigger frequent batch task/calendar alerts. |
| **Standard Plan** | **~$18/mo** | Starts at **5,000 emails/month** + advanced automation | Unlocks automation workflows and extended analytics. |

## 3. Security & Verification Notes

* Signed RSVP links use a recipient-bound `TimestampSigner` token valid for **72 hours**.
* `GET` requests **never** mutate attendance status (preventing email link scanners from clicking Yes/No automatically); only authenticated CSRF-protected `POST` submissions update RSVP state.
* Live end-to-end inbox delivery across staging remains **pending staging deployment verification**.

<details markdown="1">
<summary>Technical Reference: SMTP Environment Variables, Email Templates & Token Service</summary>

* **Environment Variables (Never Commit Passwords):** `EMAIL_HOST=smtp-relay.brevo.com`, `EMAIL_PORT=587`, `EMAIL_USE_TLS=True`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `DEFAULT_FROM_EMAIL`. Optional explicit override: `EMAIL_BACKEND`.
* **Key Modules & Templates:** `notifications/email_service.py` (`send_calendar_event_email`, `send_meeting_scheduled_email`, `send_meeting_status_email`), `calendars/services.py` (`generate_email_rsvp_token`, `verify_email_rsvp_token`, `build_email_rsvp_links`), `calendars/views.py:email_rsvp_view`, `templates/emails/calendar_event.html`/`.txt`, `templates/emails/meeting_event.html`/`.txt`, `templates/calendars/email_rsvp_confirm.html`.

</details>

## 4. Official Provider References

* [Brevo Developer Documentation](https://developers.brevo.com/)
* [Brevo Pricing Plans](https://www.brevo.com/pricing/)
