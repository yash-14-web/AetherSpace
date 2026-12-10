---
title: Tasks, Sprints & Code Reviews
slug: tasks-sprints-and-reviews
category: Engineering Workflow
description: Organize sprints, move 6-digit tasks across Kanban workflow stages, manage subtasks, and verify pull requests with CR-###### Code Reviews.
order: 3
icon: layers
---

# Tasks, Sprints & Code Reviews

AetherSpace connects planning, execution, and peer review using short, collision-safe identifiers (`######` for tasks and `CR-######` for code reviews).

## 1. Six-Digit Tasks (`######`)

Every task receives a unique 6-digit code such as `619347`:

* **Workflow Stages**: `TODO` → `IN_PROGRESS` → `CODE_REVIEW` → `TESTING` → `DONE`.
* **Rich Metadata**: Assign priority (`LOW`, `MEDIUM`, `HIGH`, `URGENT`), assignee, due date, sprint, estimated hours, tags, and Markdown descriptions.
* **Subtasks**: Break complex work into ordered checklist items directly on the task detail view.
* **Activity & Audit History**: Status changes, reassignments, priority updates, linked bugs, and comments are recorded chronologically on the task timeline.

## 2. Kanban Board & Sprint Planning

* **Kanban Board**: View active workspace tasks grouped by stage and transition tickets smoothly as work progresses.
* **Sprints**: Organize timeboxed iterations with a sprint name, goal, start/end dates, and lifecycle status (`PLANNING`, `ACTIVE`, `COMPLETED`, `CANCELLED`).
* **Backlog Triage**: Move unassigned or unscheduled tasks from the backlog into an active sprint when committing work.

## 3. Code Reviews (`CR-######`)

Keep engineering review decisions tied directly to the parent task:

1. Open a task and create a **Code Review Request** (`CR-######`, e.g., `CR-619347`).
2. Attach your **GitHub Pull Request URL** and select a teammate as reviewer.
3. Track review lifecycle states transparently:
   * `REQUESTED`
   * `IN_REVIEW`
   * `CHANGES_REQUESTED`
   * `APPROVED`
   * `MERGED`
   * `CLOSED`
4. Use reviewer discussions and verification checklists before moving the parent task to **Testing** or **Done**.
