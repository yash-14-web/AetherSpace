# AetherSpace Sprint Planning — Interactive UI Mockup (Square-Corner Visual System)

Standalone, browser-previewable prototype for the redesigned **AetherSpace Sprint Planning Page** (`design-previews/sprint-planning/index.html`).

This prototype is built with **zero build steps** using Tailwind CSS (CDN) and Alpine.js (CDN). It contains embedded sample data representing real AetherSpace tasks and bugs, faithful styling matching the Obsidian Dark / Clean Slate design system, and full interaction state management (add/remove items, search, filters, batch operations, theme toggle, role switcher, people hover profiles, and create sprint modal).

---

## 🚀 How to Open and Test the Preview

### Method 1: Direct File Open in Browser
Double-click `index.html` or open directly in your browser:
```text
file:///C:/Data%20Science%20and%20Gen%20Ai%20projects/AetherSpace/design-previews/sprint-planning/index.html
```
*(On Windows PowerShell: `Start-Process "design-previews\sprint-planning\index.html"`).*

### Method 2: Local HTTP Server (Recommended)
From the project root:
```bash
python -m http.server 8080
```
Then navigate to:
```text
http://localhost:8080/design-previews/sprint-planning/
```

---

## 🎨 Design Refinements Implemented

### 1. Square-Corner Visual System
- **100% Sharp Rectangular Edges**: All rounded/pill-shaped corners (`rounded-xl`, `rounded-2xl`, `rounded-full`, etc.) removed from cards, panels, buttons, input fields, dropdown filters, badges, scrollbars, and task rows.
- **Global Reset Rule**: `*, *::before, *::after { border-radius: 0px !important; }` guarantees consistent square corners across all components.
- **Subtle 1px Borders**: Crisp borders using `border-slate-border` (`#e2e8f0`) in Light Mode and `border-obsidian-border` / `border-zinc-800` (`#27272a` / `#1e293b`) in Dark Mode.
- **Uncompressed Layout**: Generous spacing, typography, and proportions are strictly preserved.

### 2. Visible People & Non-Clipping Profile Telemetry
- **Consistent Avatars**: Assignee avatars with initials are consistently rendered in both the Backlog and Sprint lists. Unassigned items show a clear `?` state.
- **Universal People Hover Card**:
  - Displays user's **Full Name**, **Email**, **Designation**, **System Role** (`ADMIN`, `MANAGER`, `CONTRIBUTOR`), and **Tagging Role** (`Architecture & Lead`, `Backend`, `Frontend`, `DevOps`) matching canonical project conventions from `docs/04_AUTHENTICATION_AND_RBAC.md` and `templates/components/universal_hover_card.html`.
  - **Zero Clipping**: Rendered via a fixed viewport popover (`position: fixed; z-index: 99999`) with smart viewport boundary detection (automatically flips vertically or shifts horizontally). It is completely immune to clipping from `overflow-y-auto` panels.
  - **Debounced Transit**: Hover timers ensure smooth cursor movement between the avatar and profile popover without flickering.

### 3. Create Sprint Workflow
- **Prominent Action**: Added a clearly visible `+ Create Sprint` button in the sprint header bar, positioned alongside the sprint selector and distinctly separated from the `Add from Backlog` action.
- **Sharp-Cornered Modal**:
  - Fields: **Sprint Name** (`*`), **Sprint Goal**, **Start Date** (`*`), **End Date** (`*`).
  - Validation:
    - Verifies required fields with inline field error alerts.
    - Logical date validation: Prevents `End Date` from being earlier than `Start Date` with an alert banner.
  - Actions: **Cancel** and **Create Sprint**.
  - Local Demonstration: Upon valid submission, dynamically appends the new sprint to the sprint registry as a `PLANNED` sprint, switches the active view to it, and displays a success notification toast.

### 4. Preserved Business Rules
- **Bug Backlog (Approved Option B)**: Bugs with `sprint == 'Backlog'`, blank, or `null` are eligible. Legacy `'Sprint 01'` bugs are strictly excluded. Effort displayed truthfully as unestimated (`--`).
- **Sprint Effort (Approved Option A)**: Truthful metrics for committed hours, completed hours, remaining hours, and unestimated item count without fabricating an arbitrary capacity ceiling or percentage gauge.
- **Task Backlog Rules**: Completed (`DONE`) tasks are strictly excluded from backlog moves and cannot be returned to backlog.
- **Role Preview**: Manager mode enables allocation controls and sprint lifecycle buttons; Contributor mode disables mutation controls and surfaces "View Only" tooltips.

---

## 🔍 Recommended Interactive Test Steps

1. **Square Corners Inspection**:
   - Inspect panels, buttons, badges, inputs, and avatars to confirm sharp rectangular edges across the entire page.
2. **People Hover Card Test**:
   - Hover over `AA` on task `#619347` or `CF` on task `#156656`.
   - Verify the profile card opens smoothly, showing:
     - Name: `Alice Architect`
     - Designation: `Principal Systems Architect`
     - System Role: `ADMIN` (purple badge)
     - Tagging Role: `Architecture & Lead` (distinct purple pill)
   - Scroll the panel up and down while hovering over avatars near the top or bottom of the list to verify that the popover card is **never clipped**.
3. **Create Sprint Modal Test**:
   - Click the **Create Sprint** button in the top sprint header.
   - Try submitting with empty fields to verify inline validation messages.
   - Enter a Start Date of `2026-11-20` and an End Date of `2026-11-10`; verify the logical date error: *"End date cannot be earlier than start date."*
   - Enter valid values (e.g. `Sprint 06 · Analytics Engine`, `2026-11-20` to `2026-12-04`) and click **Create Sprint**.
   - Verify that the modal closes, the new sprint appears in the sprint dropdown selector, and the view updates to show the planned sprint.
4. **Theme & Role Toggles**:
   - Toggle between Obsidian Dark Mode and Clean Slate Light Mode.
   - Switch role to Contributor to confirm mutation buttons display read-only states.
