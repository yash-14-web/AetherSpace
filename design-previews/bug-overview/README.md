# AetherSpace — Bug Overview Tab Redesign Mockup

## Summary
Interactive design prototype for the **Bug Detail / Overview Tab** (`templates/bugs/bug_detail.html`).

This is a **design preview only**. No Django production files or backend models were altered.

---

## 1. Key Design Improvements Over the Existing Screenshot

| Feature | Current Old View (In User's Screenshot) | New Redesign Mockup |
| :--- | :--- | :--- |
| **Card Style** | Bulky, floating `aether-card` boxes with heavy rounded corners (`rounded-xl`). | **Continuous Flat Canvas** (`rounded-none`), crisp 1px structural dividing lines (`border-slate-200 dark:border-zinc-800`), Linear-inspired issue triage hierarchy. |
| **Steps to Reproduce** | Clunky separate card with wasted padding. | Clean numbered procedure with monospace highlights, test input callouts, and an interactive **"Copy Steps"** clipboard tool. |
| **Expected vs Actual** | Two bulky cards side-by-side with heavy green/red borders taking excessive space. | **Unified Comparative Split-View**: Clean side-by-side behavioral differential with subtle color indicators, preserved typography, and embedded code/error traces. |
| **Right Sidebar** | Two separate disconnected cards (`WORKFLOW STAGE` and `DETAILS`) with rounded corners. | **Unified Linear-Style Properties Sheet**: Continuous inspector with 1-click status stepper, real profile pictures, interactive people hover cards, and clean key-value rows. |
| **Theme Support** | Dark/Light mode tokens matching AetherSpace Obsidian Dark (`#09090b`) and Clean Slate Light (`#f8fafc`). | Interactive top toggle button to inspect both dark and light modes live in the browser. |

---

## 2. Interactive Prototype Features

1. **Style Switcher**:
   - **Style A (Recommended - Continuous Canvas)**: Linear-style continuous canvas where sections flow naturally with subtle horizontal dividers.
   - **Style B (Flat Sectional)**: Clean, structured box sections with crisp borders and no bubbly rounded corners.
2. **Interactive Workflow Transition**:
   - Click **Open**, **Active**, **Fixed**, or **Closed** in the right sidebar — watch the top status pill update immediately!
3. **People Hover Card Preview**:
   - Hover over **Ramu M** (Assignee) or **Yaswanth M** (Reporter) to see the full profile card with avatar, role, and email.
4. **Copy Utilities**:
   - Test the **"Copy ID"** button in the header.
   - Test the **"Copy Steps"** button in the reproduction steps section.
5. **Tab Navigation Parity**:
   - Click between `Overview`, `Comments`, `Attachments`, and `Activity History`.

---

## 3. How to View

Open in your browser:
`file:///c:/Data%20Science%20and%20Gen%20Ai%20projects/AetherSpace/design-previews/bug-overview/index.html`

