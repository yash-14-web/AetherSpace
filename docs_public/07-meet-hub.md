---
title: Meet Hub & Real-Time Calling
slug: meet-hub
category: Collaboration
description: Understand meet-xxxx-xxxx video rooms, 1-on-1 calling from Chat, and how Platform Administrators manage Meet Hub availability.
order: 7
icon: video
---

# Meet Hub & Real-Time Calling

Meet Hub brings standups, sprint planning sessions, and quick 1-on-1 calls directly inside your AetherSpace workspace.

## 1. Meeting Rooms (`meet-xxxx-xxxx`)

* Every workspace meeting receives a readable code such as `meet-k7xp-2m9q`.
* Supported meeting types include **Instant**, **Standup**, **Sprint Planning**, **Retrospective**, **Chat Call**, and **General**.
* Rooms embed **Jitsi / 8x8 JaaS** conferencing with host/attendee controls and attendance tracking.

## 2. In-Chat 1-on-1 Audio & Video Calls

* From any 1-on-1 Direct Message, start an **Audio** or **Video** call.
* Active logged-in tabs receive real-time incoming call alerts via WebSockets.
* Multi-tab ownership safeguards ensure only the active call-owner tab redirects into the room when a call is accepted.

## 3. Module Availability & Operational Gating

Platform Administrators control live module availability using **Module Status** (`Available`, `Maintenance`, or `Coming Soon`).

> **Current Rollout Note:** If Meet Hub is placed under Maintenance or Coming Soon by your Platform Administrator, navigation displays a status indicator and protected meeting routes gracefully show the module status notice until general rollout is enabled.
