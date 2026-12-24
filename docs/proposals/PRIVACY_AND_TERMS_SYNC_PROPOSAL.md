---
title: Privacy Policy & Terms of Service Synchronization Record (LEGAL-01)
category: Implemented Proposals & Remediation Records
order: 1
last_reviewed: 20 Dec 2026
---

# Privacy Policy & Terms of Service Synchronization Record (`LEGAL-01` / `DOC-AUD-17`)

> **Owner Approved & Published (18 Dec 2026):** The proposed legal revisions below were approved by the project owner and applied cleanly to live `/privacy/` (`templates/core/privacy.html`) and `/terms/` (`templates/core/terms.html`), closing **`DOC-AUD-17` / `LEGAL-01`**.

## 1. Plain-English Summary of Synchronized Legal Disclosures

Since `/privacy/` and `/terms/` were authored in Phase 1, AetherSpace introduced Upstash Redis authentication throttling (`SEC-01`/`SEC-04`), two-bucket private cloud storage with a durable deletion outbox (`M3.1` & `M1.5`), 72-hour signed Calendar/Meet email RSVP links via Brevo (`EML-01`–`04`), and formal Admin Panel/Access Request rules (7-day expiry, 1–720h custom grants, 24h email verification). Updating the legal pages keeps user disclosures 100% aligned with implemented code.

---

## 2. Proposed Privacy Policy Revisions (`templates/core/privacy.html`)

| Section | Current State | Proposed Addition / Revision |
|---|---|---|
| **Section 03 (Account & Contributor Info)** | Covers password hashing, Contributor IDs (`#####C`), and `PENDING` Admin approval. | Disclose mandatory one-time **email verification link (`24h` lifetime)** and ephemeral **IP + identifier authentication rate-limit counters** (`SEC-01`) preventing brute-force abuse. |
| **Section 04 (Workspace Data)** | Notes Admin/Manager/Contributor roles & Temporary Access Grants. | Clarify that **pending access requests expire after 7 days**, **custom temporary grants are capped at 1–720 hours**, and **removing a member revokes future workspace access while preserving historical work records** (`tasks`, `bugs`, `messages`) for project auditability. |
| **Section 05 (Comms, Support & Calendar)** | Covers 90-day Meet admission metadata clearance and `SUP-####` tickets. | Disclose **Calendar & Meet email RSVP confirmations** using recipient-bound signed links (`72h` expiry; read-only GET confirmation before POST update) dispatched via Brevo SMTP. |
| **Section 06 (Uploaded Files)** | Describes single Supabase storage bucket flow generically. | Reflect **private storage isolation** (`20 MB` per-file cap, short-lived `60s` signed URLs on private workspace uploads vs. public branding bucket for logos/avatars) and explain that files marked for deletion remain accounted in a backend cleanup queue until physical removal completes. |
| **Section 08 (Third-Party Providers)** | Lists Supabase, Render, generic "Configured SMTP Relay", and Jitsi/8x8/GitHub. | Explicitly list **Brevo** (transactional SMTP relay) and **Upstash Redis** (TLS `rediss://` cache for authentication cooldowns and ephemeral presence state) with zero advertisement tracking. |

---

## 3. Proposed Terms of Service Revisions (`templates/core/terms.html`)

| Section | Current State | Proposed Addition / Revision |
|---|---|---|
| **Section 02 (Registration & Approval)** | Notes `PENDING` status and Admin approval. | Add mandatory **email address verification (`24h` link)** and automatic **HTTP 429 security cooldowns** for excessive login/reset attempts. |
| **Section 04 (Workspace Permissions)** | Lists Admin/Manager/Contributor isolation. | State that **only Platform Administrators** modify workspace seat limits and storage quotas, **active memberships only** consume seats, and revoked workspace memberships preserve historical engineering records. |
| **Section 06 (User Content & Files)** | References Supabase uploads & excluded support attachments. | Clarify the **20 MB per-file cap**, inclusion of **Trash and pending cleanup objects** in workspace quota calculations until permanently purged, and uploader/content-manager restore permissions. |
| **Section 07 (Collaboration & Meet AUP)** | Covers Chat/Meet AUP and **31-day** Meet restrictions. | Note **independent peer Code Review rules** (no self-approval) and **72-hour signed RSVP confirmation links** for Calendar & Meet invitations. |

---

## 4. Implementation Status

Owner-approved redlines have been applied to the Privacy Policy and Terms of Service templates (`18 Dec 2026`) while preserving existing UI layout, MIT License verbatim text, and `December 31, 2026` effective dates.

<details markdown="1">
<summary>Technical Reference: Synchronized Template Targets & Verification Scope</summary>

* Synchronized templates: `templates/core/privacy.html`, `templates/core/terms.html`.
* Verification scope: HTTP `200 OK` on `/privacy/` & `/terms/`, template compilation checks, and `python -B manage.py check`.

</details>
