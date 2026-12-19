---
title: Keyboard Shortcuts & FAQs
slug: shortcuts-and-faqs
category: Reference & Governance
description: Quick keyboard shortcuts, entity ID cheat sheet, workspace isolation answers, and documentation URL continuity details.
order: 16
icon: terminal
last_reviewed: 17 Dec 2026
---

# Keyboard Shortcuts & FAQs

Speed up navigation across workspaces and get quick answers to everyday workflow questions.

## 1. Keyboard Shortcuts

| Shortcut | Action | Where It Works |
|---|---|---|
| `Ctrl + K` / `Cmd + K` | Open Global Search (`619347`, `B-...`, `CR-...`, files, people) | Anywhere inside the app |
| `Ctrl + B` / `Cmd + B` | Collapse or expand the Workspace Navigation Sidebar | Anywhere inside the app |
| `Esc` | Close active modals, expanded diagrams, and dropdown menus | Modals & documentation views |

## 2. Entity Identifier Cheat Sheet

| ID Format | Example | Module |
|---|---|---|
| `#####C` | `26457C` | Contributor ID (Sign-in & `@mentions`) |
| `######` | `619347` | Agile Task |
| `B-######` | `B-882316` | Bug / Defect |
| `CR-######` | `CR-619347` | Code Review Request |
| `meet-xxxx-xxxx` | `meet-k7xp-2m9q` | Meet Hub Video Room |
| `SUP-####` | `SUP-1042` | Contact & Support Ticket |

## 3. Frequently Asked Questions

### How does AetherSpace keep workspaces isolated?
All tasks, bugs, sprints, chat channels, files, and calendar events are checked on the server against your active workspace membership on every page load, API request, and WebSocket message.

### Do older bookmarked guide URLs still work?
Yes. Earlier guide URLs automatically redirect to their updated canonical guides so existing bookmarks remain valid.

### How can I suggest documentation improvements?
Signed-in team members with approved **Internal Engineering Docs** access maintain documentation alongside releases, or any user can raise feedback through **Contact & Support**.

---

*Related Guides:* [Getting Started & Email Verification](01-getting-started.md) &bull; [Troubleshooting Guide](15-troubleshooting.md)
