---
title: Supabase PostgreSQL & Storage Setup Guide
category: Service Integration Guides
order: 1
last_reviewed: 18 Dec 2026
---

# Supabase PostgreSQL & Storage Setup Guide

## 1. What Supabase Does in AetherSpace

AetherSpace stores all relational records (users, workspaces, tasks, bugs, chat history, calendar events, and governance decisions) in **Supabase PostgreSQL**, while uploaded binary files live in **Supabase Object Storage** so the application server stays stateless. Workspace files, task attachments, bug evidence, and chat uploads go into a **private bucket** accessible only to authorized workspace members through short-lived signed URLs, whereas non-sensitive public branding images (workspace logos and user avatars) remain in the public branding bucket.

```mermaid
flowchart LR
    App["Django App Container"] -->|"Transactional SQL"| DB["Supabase PostgreSQL Mumbai"]
    App -->|"Fail-Closed Private Upload"| Priv["Private Bucket: aetherspace-private"]
    App -->|"On-Demand Signed URL 60s"| Browser["Authorized Member Browser"]
    App -->|"Public Branding Only"| Pub["Public Bucket: Aether Space 1"]
    Outbox["PendingStorageDeletion"] -->|"Retry Command"| Priv
```

## 2. Free Tier vs. Paid Plan Comparison *(Verified 18 Dec 2026)*

| Tier | Database & Projects | File Storage | Egress & Auth | Operational Behavior |
|---|---|---|---|---|
| **Free Plan (`$0/mo`)** | **`500 MB`** database (`2` active projects/org; read-only freeze on excess) | **`1 GB`** storage (**`50 MB`** max individual file upload) | **`5 GB`** origin + **`5 GB`** cached egress/mo; **`50,000` MAUs** | **Pauses automatically after 1 week** of zero DB activity; ideal for initial 5–15 person teams with external links |
| **Pro Plan (`$25/mo`)** | **`8 GB`** included (`$0.125/GB` overage; `$10` compute credit) | **`100 GB`** included (`$0.021/GB` overage) | **`250 GB`** origin + **`250 GB`** cached egress; **`100,000` MAUs** | **No inactivity auto-pause**; recommended once team workspaces & storage history scale |

## 3. Setup & Operational Steps

1. Provision a Supabase project in **Mumbai (`ap-south-1`)** close to India users and Singapore compute.
2. Create both the private storage bucket (`aetherspace-private`, public access disabled) and the public branding bucket (`Aether Space 1`).
3. Ensure database migrations apply cleanly so PostgreSQL Row-Level Security (RLS) is enabled with `REVOKE ALL` from `PUBLIC`, `anon`, and `authenticated` on internal outbox and Meet Governance tables.
4. Schedule or periodically run `python manage.py process_pending_deletions` to physically purge deleted storage objects queued in `PendingStorageDeletion`.

<details markdown="1">
<summary>Technical Reference: Environment Variables, Migrations & Storage Service</summary>

* **Required Env Vars (Secrets Only — Never Commit Values):** `DATABASE_URL` (transaction/session URI targeting PostgreSQL), `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY` (server-side only), `SUPABASE_STORAGE_BUCKET="Aether Space 1"`, `SUPABASE_PRIVATE_BUCKET="aetherspace-private"`, `SUPABASE_SIGNED_URL_TTL=60`, `SUPABASE_STORAGE_READY=True`.
* **Core Implementation Files:** `files/services.py` (centralized private upload, 20 MB per-file validation, shared blob deduplication, `get_workspaces_storage_bytes_map()`), `files/management/commands/process_pending_deletions.py`.
* **Key Migrations:** `files.0002_pendingstoragedeletion_fileversion_storage_bucket_and_more`, `files.0003` (Postgres RLS on `files_pendingstoragedeletion`), `files.0004_pendingstoragedeletion_size_bytes`.
* **Testing Caveat:** `files.0003` contains PostgreSQL `RunSQL` RLS statements; raw SQLite test runs fail unless running against Postgres or vendor-guarded.

</details>

## 4. Official Provider References

* [Supabase Documentation](https://supabase.com/docs)
* [Supabase Pricing & Quotas](https://supabase.com/pricing)
* [Supabase Storage Access Control](https://supabase.com/docs/guides/storage/security/access-control)
