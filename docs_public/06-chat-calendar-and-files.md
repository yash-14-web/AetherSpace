---
title: Chat, Calendar, Files & Notifications
slug: chat-calendar-and-files
category: Collaboration
description: Collaborate in topic channels and Contributor ID DMs, schedule milestone agendas, manage cloud files, and stay aligned with alerts.
order: 6
icon: message
---

# Chat, Calendar, Files & Notifications

AetherSpace keeps day-to-day team communication, schedules, and shared assets tightly linked to your engineering work inside each workspace.

## 1. Team Chat & Direct Messages

* **Topic Channels**: Organize conversations in public or private workspace channels (such as `#general` or `#engineering`). Admins can optionally restrict posting in announcement channels.
* **Search-First Direct Messages**: Start canonical 1-on-1 conversations by searching a teammate's name, username, or **Contributor ID (`#####C`)**.
* **Real-Time Delivery**: Powered by WebSockets with automatic polling fallback, plus typing indicators, emoji reactions, pinned decisions, Markdown formatting, `@contributor` mentions, and file attachments.

## 2. Calendar & Milestone Agendas

* View monthly, weekly, and daily workspace schedules covering team milestones, sprint deadlines, work sessions, and meetings.
* Format meeting agendas in Markdown and attach reference files or link events directly to Tasks (`######`), Bugs (`B-######`), and Meetings.
* Invite workspace teammates and track attendee responses (`INVITED`, `ACCEPTED`, `DECLINED`).

## 3. Files & Cloud Storage

* **Cloud Storage Architecture**: Uploaded binaries are stored in isolated cloud object storage while metadata, folders, and permissions live in PostgreSQL.
* **Folders, Versioning & Sharing**: Organize files into nested folders, upload new file versions without losing history, share files with workspace members, and discuss assets in file comment threads.
* **External Resource Links (Zero Quota)**: Link external Figma files, Google Docs, or GitHub URLs directly inside your workspace without consuming binary storage quota.

## 4. Notifications

Receive cross-module alerts for task assignments, code review updates, `@mentions`, calendar invites, and administrative status updates, with configurable email preferences in **Settings**.
