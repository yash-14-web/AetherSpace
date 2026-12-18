# AetherSpace — Phase 1 Public Pages & Native Support System Previews

Interactive Stage 2 HTML mockups incorporating owner policy decisions (MIT License, internal team collaboration scope, no commercial SaaS claims, native `SUP-####` Support System, centralized email engine reuse, and manual GitHub Issue escalation).

## Preview Files

- `index.html` — Central preview hub linking every Phase 1 mockup.
- `privacy.html` — Updated Privacy Policy (`/privacy/`) with AetherSpace Administration designation, native `/contact/` channel, verified-only retention rules, unsupported retention note, and MIT License distinction.
- `terms.html` — Updated Terms of Service (`/terms/`) preserving exact `LICENSE` text (`Copyright (c) 2026 Yaswanth Munagoti`), hosted-access vs MIT-code separation, and manual GitHub escalation scope.
- `contact.html` — Native Contact & Support form (`/contact/`) supporting Guest Visitors and Signed-In Contributors (toggleable preview), optional Contributor ID, 6 request categories, horizontal underline fields, security reminder, and simulated `SUP-0042` confirmation.
- `my-support-requests.html` — Authenticated requester view (`/support/my-requests/`) isolated to the user's own tickets (never showing Admin-only Private Notes or Priority).
- `admin-support-requests.html` — Master Admin Panel Support Queue (`/admin-panel/support/`) matching `admin_tree.html` & `base_admin.html` with search + Category/Status/Priority filters.
- `support-request-detail.html` — Admin triage workspace (`/admin-panel/support/<ticket_id>/`) with public replies, isolated Private Admin Notes, optional manual GitHub Issue URL, resolution summary, and activity timeline.
- `email-previews.html` — Five transactional email previews matching `templates/emails/base/base_email.html` with Light/Dark inbox mode and Plain-Text fallback toggles.
- `navigation-preview.html` — Full 9-point navigation integration preview (Footer + MIT, Registration consent drawer, Login account assistance, Error Pages support, App Rail My Requests, Admin Tree Support Requests, About Page MIT License).

## Opening Locally

Double-click or open `design-previews/public-pages/index.html` directly in any modern browser (`file://`). No Django server, network requests, or build tools are required.

## Notes

- All ticket IDs, names, and actions in these mockups use fictional preview data and run purely in browser memory.
- Zero production Django files, migrations, CSS, JS, or docs were modified.
