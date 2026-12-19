# Code Review Request Form — Design Prototype & Specification

## Overview

This prototype demonstrates the redesign for the **Code Review Request Form** (`templates/tasks/code_review_request_form.html`), adhering strictly to the **Obsidian Dark** & **Clean Slate** design language of AetherSpace.

- **Mockup File**: `design-previews/code-review-form/index.html`
- **Current Live Template**: `templates/tasks/code_review_request_form.html`
- **View Controller**: `code_review_request_workspace_view` (`tasks/views.py`)

---

## Design Options Presented

### Style A: Split Command Layout (Recommended)
- **Layout**: Two columns (62% Left form fields, 38% Right sticky live preview card).
- **Left Form**:
  1. **Linked Task Selection**: Select dropdown showing task code, title, priority, with instant task summary badge (`Sprint 01`, `Priority: High`).
  2. **Review Identity & PR Association**: Review title input with character counter, quick "Prefill from Task Title" button, and GitHub/GitLab PR URL input with automatic regex PR number parser (`#142`).
  3. **Peer Reviewer Assignment & SLA Urgency**: Reviewer selector with real team member photos, functional roles, availability indicators, and SLA Urgency pills (`Standard 48h` vs `Expedited 24h`).
  4. **Review Focus & Test Instructions**: Multi-mode notes editor with `Write` and `Preview` markdown tabs, plus interactive engineering assurance checklist (`Unit tests pass`, `Zero DB breaking changes`, `Mobile verified`, `RBAC checks enforced`).
- **Right Sticky Preview**:
  - Live card displaying real-time updates as the user types.
  - Linked task badge, git branch indicator (`main ← feat/task-619347`), reviewer card with canonical `people_hover_card.html` integration, and criteria progress meter.

### Style B: Streamlined Linear Stepper
- **Layout**: Single centered column (`max-w-3xl`) with 4 sequential numbered progress blocks.
- **Audience**: Teams preferring an ultra-minimalist single-column input form.

---

## Key Features & Invariants
1. **Square Corners (`rounded-none`)**: Strictly adheres to the AetherSpace Obsidian/Clean Slate design system.
2. **Canonical People Hover Card**: Teleported interactive hover card displaying real user avatar, email, functional role, and workspace presence.
3. **No Mismatched Heights**: All inputs, selects, and buttons use uniform `h-10` heights and matching borders.
4. **Theme Support**: Seamless live switching between Obsidian Dark (`#09090b` / `#18181b`) and Clean Slate light mode (`#f8fafc` / `#ffffff`).

