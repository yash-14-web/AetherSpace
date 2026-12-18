# AetherSpace — Code Review Dashboard / Register Redesign Mockup

## Summary
Interactive design prototype for the **Code Review List & Dashboard** (`templates/tasks/code_review_list.html`).

This is a **design prototype only** — no production Django templates or backend models were altered.

---

## 1. Key Design Improvements Over the Existing View

| Feature | Current Implementation | Redesign Mockup (Style A - Recommended) |
| :--- | :--- | :--- |
| **Visual Design & Borders** | Heavy, bubbly rounded corners (`rounded-xl`, `rounded-2xl`) and floating cards. | **Crisp Engineering Precision**: Clean slate / Obsidian dark styling with 1px structural dividing lines (`border-slate-200 dark:border-zinc-800`), square corners (`rounded-none`), and professional Linear/GitHub aesthetic. |
| **KPI Metrics Strip** | Wasted vertical space across bulky, disconnected metric boxes. | **Streamlined KPI Command Strip**: Compact, high-signal KPI tiles with colored status indicators and clickable filters that immediately filter the list. |
| **People Hover Card & Profile Picture** | Generic initials with missing profile photo in many rows. | **Full People Hover Card & Profile Picture**: Real user avatars with unified people hover cards showing contributor ID, workspace role, designation, and availability. |
| **PR & Branch Visibility** | Raw GitHub PR URL or basic text. | **Rich Git Metadata Integration**: Monospace branch pills (`main ← feat/login-oauth`), direct GitHub PR launcher badge with icon, and Linked Task pill (`#619347`). |
| **Filter Navigation** | Clunky separate select dropdowns causing page reloads. | **Real-Time Client-Side Filter Pills**: Live tabs (*All*, *Assigned to Me*, *Requested by Me*, *Pending Review*, *Changes Requested*, *Approved*) + live search input. |
| **View Modes** | Table only. | **Dual View Modes**: Switch between **Style A (Linear-Style Streamlined Register)** and **Style B (Engineering Cards Grid)**. |

---

## 2. Interactive Features in the Prototype

1. **Style Switcher**:
   - **Style A (Recommended - Linear Streamlined Register)**: Clean high-density engineering list with git branch metadata and instant status badges.
   - **Style B (Engineering Cards Grid)**: Visual card-based grid showcasing PR status, reviewers, and tasks.
2. **Interactive Status Filtering**:
   - Click between `All Reviews`, `Assigned to Me`, `Requested by Me`, `Pending Review`, `Changes Requested`, and `Approved` to filter rows live!
3. **Live Search**:
   - Type in the search box (e.g., `oauth`, `chart`, `auth`, `CR-`) to filter in real-time.
4. **People Hover Card**:
   - Hover over **Ramu M** (Reviewer) or **Yaswanth M** (Requester) to view the rich hover popover with real profile picture, role, and details.
5. **Dark / Light Mode Toggle**:
   - Test both **Obsidian Dark** (`#09090b` / `#18181b`) and **Clean Slate Light** (`#f8fafc` / `#ffffff`) modes.

---

## 3. How to View

Open in your browser:
`file:///c:/Data%20Science%20and%20Gen%20Ai%20projects/AetherSpace/design-previews/code-review-list/index.html`

