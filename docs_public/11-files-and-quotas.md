---
title: Files, Versioning & Quotas
slug: files-and-quotas
category: Collaboration & Storage
description: Upload private files (20 MB cap), manage version history and folders, understand Trash and cleanup quota rules, and share zero-quota external links.
order: 11
icon: folder
last_reviewed: 20 Dec 2026
---

# Files, Versioning & Quotas

AetherSpace Files Hub gives workspaces structured document storage, historical revision tracking, file discussions, and external reference linking with transparent quota rules.

## 1. Private Uploads, Folders & Revisions

* **20 MB Per-File Limit:** Files Hub, Task attachments, Bug evidence, and Chat attachments enforce a consistent **20 MB per-file** upload limit.
* **Authorized Private Access:** Workspace files and historical revisions are private to active members of that workspace and served on demand through authorized, short-lived access links.
* **Folders, Versions & Comments:** Organize assets inside nested folders, upload new file versions safely (concurrent uploads lock version numbering sequentially so earlier revisions are never overwritten), star frequent documents, share with teammates, and discuss changes in file comment threads.

## 2. How Workspace Storage Quota Works

Every workspace receives an allocated storage quota configured strictly by **Platform Administrators**:

| Item Category | Counts Toward Quota? | Details |
|---|:---:|---|
| Active Files | Yes | Counted once per unique stored object across references |
| Historical File Versions | Yes (Net) | Only unique version bytes beyond the active file count |
| Chat Attachments | Yes | Active (non-deleted) DM and channel attachments |
| Files in Trash | Yes | Trashed files continue consuming quota until permanently deleted |
| Deleted Files Pending Cleanup | Yes | Temporary cleanup queue; quota releases once removal confirms object absence |
| External Resource Links | **No (0 Bytes)** | Figma, Google Docs, GitHub, and Notion URLs consume zero storage |

## 3. Restoring & Permanently Deleting Files

* **Restoring from Trash:** Re-enabling a trashed file uses a secure `POST` action restricted to the original uploader or authorized workspace content managers, and checks capacity cleanly.
* **Freeing Space Immediately:** Empty unwanted items from **Trash** or attach external URLs when a workspace approaches its limit, or ask a **Platform Administrator** to adjust the workspace storage allocation.

---

*Related Guides:* [Workspaces, Roles & Permissions](02-workspaces-and-roles.md) &bull; [Team Chat & Direct Messages](08-team-chat-and-dms.md)
