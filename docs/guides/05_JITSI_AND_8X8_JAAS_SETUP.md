---
title: Jitsi & 8x8 JaaS Video Conferencing Setup Guide
category: Service Integration Guides
order: 5
last_reviewed: 18 Dec 2026
---

# Jitsi & 8x8 JaaS Video Conferencing Setup Guide

## 1. Three Conferencing Operating Modes

AetherSpace embeds Jitsi Meet rooms for Meet Hub and 1-on-1 Chat video/audio calls. Administrators select between three modes via environment configuration:

1. **8x8 JaaS (`8x8.vc`, Production Recommended):** Uses RS256 signed JWTs generated server-side by AetherSpace so workspace hosts and members join directly without anonymous moderator login prompts or 5-minute timeouts.
2. **Public `meet.jit.si` Demo (Zero-Config Fallback):** Active automatically whenever `JAAS_APP_ID` is unset. Subject to 8x8's public unauthenticated **5-minute room timeout** and "Wait for Moderator" prompt.
3. **Self-Hosted Docker Jitsi Meet:** Points `JITSI_DOMAIN` to your own open-source Jitsi host with full control over limits and JWT secret.

## 2. Free Tier vs. Paid Plan Comparison *(Verified 18 Dec 2026)*

| Mode / Plan | Pricing | Usage Allowance & Limits | AetherSpace Governance Alignment |
|---|---|---|---|
| **8x8 JaaS Developer Plan** | **`$0/mo`** | **25 Monthly Active Users (MAU)**/month; RS256 JWT control | Internal Platform Admin dashboard monitors estimated MAUs with non-blocking alerts at **10, 15, 20, 23, and 25** estimated MAUs. |
| **8x8 JaaS Paid Tiers** | **`$99/mo`** Basic / **`$499/mo`** Standard / **`$999/mo`** Business | **`300` / `1,500` / `3,000` MAU**/month (`~$0.99/extra MAU`; recording/streaming/transcription billed per minute) | Seamless upgrade once combined workspace meeting MAU exceeds `25`. |
| **Public `meet.jit.si`** | **Free** | **5-minute room session cap** on unauthenticated embeds | Suitable only for quick local dev checks, never team standups. |
| **Self-Hosted Jitsi** | Open Source (VM cost) | Hardware/bandwidth bounded only | Eliminates third-party MAU limits when self-managed. |

## 3. JWT Enforcement & Governance Boundaries

* Internal estimated MAU counts (`MeetUsageAlertLog`) are **estimates derived from local admissions**—authoritative provider MAU metrics live inside the 8x8 JaaS Console (`GOV-04` webhook sync remains deferred future work).
* Note: Direct URL knowledge of an external third-party Jitsi room cannot be invalidated mid-call by JWT issuance alone once a participant already holds a valid non-expired token (`JAAS_JWT_EXP_SECONDS` defaults to 7200s); AetherSpace enforces admission, `31-day` restrictions, and room end checks across all server admission and JWT issuance endpoints.

<details markdown="1">
<summary>Technical Reference: JaaS Environment Variables, JWT Helper & Governance Models</summary>

* **Environment Variables (Never Commit Keys):** `JAAS_APP_ID` (fallback `JITSI_APP_ID`), `JAAS_API_KEY_ID`, `JAAS_PRIVATE_KEY` (or `JAAS_PRIVATE_KEY_PATH`), `JAAS_JWT_EXP_SECONDS=7200`, `JITSI_DOMAIN`.
* **Key Modules & Models:** `meetings/services.py` (`generate_jaas_jwt()`, `validate_jaas_credentials()`, admission locking, `600s` empty-room grace, `45s`/`30s` call timers), `meetings/governance.py` (`check_user_meet_access()`, `evaluate_and_alert_mau_thresholds()`, `purge_expired_client_metadata()` 90-day coarse metadata cleanup), `meetings/models.py` (`MeetAccessRestriction`, `MeetViolationLog`, `MeetAccessAppeal`, `MeetUsageAlertLog`), `meetings.0005` & `meetings.0006`.

</details>

## 4. Official Provider References

* [8x8 JaaS Developer Documentation](https://developer.8x8.com/jaas/docs)
* [8x8 JaaS Pricing](https://jaas.8x8.vc/)
* [Jitsi Meet Self-Hosting Handbook](https://jitsi.github.io/handbook/docs/devops-guide/devops-guide-docker/)
