# AetherSpace — Code Review Overview Tab Redesign Mockup

## Summary
Interactive HTML design preview for the **Code Review Detail — Overview Tab ONLY** (`templates/tasks/code_review_detail.html`), directly addressing the findings from the comprehensive read-only audit and the user's reference screenshot (`CR-746685`).

> **Notice:** This is a **pure HTML/JS mockup**. No production Django templates, models, views, forms, or database migrations have been modified.

---

## 1. Key Design Refinements Implemented

| Area | User Screenshot / Current Old View | Refined Design Mockup |
| :--- | :--- | :--- |
| **Review Header** | Generic "View GitHub PR" button; no branch name; no PR number; static due date text even when past deadline; raw unlinked user names. | **Developer Context Ribbon**: Includes branch chip (`feat/task-217161`), PR number (`#5`), safe URL indicator, overdue indicator badge (`Overdue by 5 days`), and interactive profile hover cards on Requester and Reviewer. |
| **Description & Instructions** | Fixed unconstrained container that pushes down quality gates; raw formatting; no edit capability. | **Spacious Reader with Expand/Collapse**: Comfortable typography with smooth `Show Full Instructions` / `Show Less` gradient toggle and a proposed `Edit Review` action. |
| **Review Quality Checklist** | **Fictitious pre-checked blue checkmarks** (`✓`) that falsely claim security and test coverage passed without data backing (violating Rule #15). | **Truthful Review Quality Gates**: Clearly presented as *Verification Guidelines* for the reviewer with interactive toggles, real-time counter (`x / 5 Verified`), and a progress bar. |
| **Linked Task Section** | Heavy nested box inside another box; static neutral status badge; raw markdown heading `# ` leaking into description; missing assignee avatar, sprint, and priority. | **Task Module Visual Parity**: Single-container layout with semantic status styling (`Done` in emerald), task priority, sprint badge, assignee avatar with hover card, and clean plain-text description preview. |
| **Layout & Density** | Heavy card-in-card enclosures creating a cramped, congested feel. | **Open De-congested Canvas**: Clean section dividers, comfortable vertical rhythm, standardized theme tokens, and full mobile responsiveness. |
| **Edit Capability** | No review edit action exists anywhere. | **Proposed Edit Review Modal**: Accessible via the header, implementing the approved horizontal underline fields design system. |

---

## 2. Interactive Prototype Features

1. **Theme Switcher**:
   - Toggle live between **Obsidian Dark** (`#09090b` / `#18181b`) and **Clean Slate Light** (`#f8fafc` / `#ffffff`) using the control in the top bar.
2. **Due Date Overdue Simulator**:
   - Click **"Simulate: Normal Due Date / Overdue"** in the top bar to preview the overdue alert badge and warning styles on the due date ribbon.
3. **Quality Gates Verification Simulator**:
   - Click on any of the 5 quality gate rows to check/uncheck them individually and watch the progress bar and counter update.
   - Use the quick presets in the top bar (**0/5 Gates**, **3/5 Gates**, **5/5 All Verified**).
4. **Description Expand / Collapse**:
   - Click **"Show Full Instructions"** / **"Show Less"** to toggle the full MCPT instructions.
5. **Interactive People Hover Cards**:
   - Hover over **Yaswanth M** (Requester), **Ramu M** (Reviewer), or **Rajesh** (Task Assignee) to inspect the profile hover popovers with roles, emails, and statuses.
6. **Proposed Edit Review Modal**:
   - Click **"Edit Review"** in the header or description bar to open the proposed editing dialog styled with underline fields.
7. **Copy PR URL**:
   - Click **"Copy PR URL"** in the right properties sheet to test clipboard copying with visual confirmation.

---

## 3. How to View

Open the HTML file directly in any browser:
`file:///c:/Data%20Science%20and%20Gen%20Ai%20projects/AetherSpace/design-previews/code-review-overview/index.html`

---

## 4. Preservation & Compliance

- **Working Tree Preservation:** All 25 existing uncommitted files in `git status -s` remain completely intact.
- **Scope Restriction:** Only the Overview tab is mocked. Comments & Decision and Activity & History tabs are preserved.
- **Production Safety:** No Django models, views, forms, or templates were modified.

