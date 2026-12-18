# Bug Comments & Discussion Tab Prototype (Design Preview)

## Executive Summary
This prototype demonstrates the redesign of the **Bug Comments & Discussion Feed** tab for AetherSpace, achieving **100% parity with the Task Comments module**.

- **File Location:** `design-previews/bug-comments/index.html`
- **Design Philosophy:** Replaces heavy card containers with a **card-free continuous feed** separated by clean 1px horizontal borders (`border-b border-slate-200 dark:border-zinc-800`), matching AetherSpace's strict Obsidian dark and Clean Slate light design systems.

---

## Key Features & Parity Elements

### 1. Unified Activity & Discussion Filters
- **Filter Pills**:
  - `All activity (4)`
  - `Comments (2)`
  - `System events (2)`
- **Sorting**: Dropdown for `Newest first` vs `Oldest first`.
- **Live Search**: Instant keyword search for comments, authors, or event types.
- **Filter Reset**: Quick reset back to default view.

### 2. Integrated Card-Free Comment Composer
- Compact header with real user avatar.
- `Write` and `Preview` tabs with client-side markdown rendering.
- Quick markdown action bar (`B`, `I`, `S`, `<>`, `"`, `• List`, `1. List`, `@ Mention`).
- Responsive resizeable textarea.
- Aether Rose `Post Comment` button with paper plane icon.

### 3. Integrated System Events
- System events appear inline within the continuous feed (matching Task Comments).
- Colored circular status icons (e.g. Blue status update, Purple assignment, Green resolution).
- Multi-line descriptive metadata:
  - Top: `System • Timestamp (relative time)`
  - Middle: `Bug status updated: Open → Active (In Progress)` / `Defect B-101824 assigned to Ramu M`
  - Bottom: Actor attribution and workflow badge pill.

### 4. Threaded User Comments & Nested Replies
- User author with avatar, real profile image, and role badge (`Admin`, `Contributor`) with active presence dot.
- Timestamp with `(edited)` indicator.
- 3-Dot actions dropdown (`Copy link`, `Edit comment`, `Delete comment`).
- Rich typography prose formatting for headers, code blocks, lists, and quotes.
- Action row:
  - `👍` Thumbs-up reaction counter (interactive toggle).
  - `Reply` button with curved arrow icon.
  - Direct `Edit` and `Delete` shortcuts.
- **Nested Replies**: Indented card-free threaded replies connected with a clean vertical divider line (`border-l-2`), with collapsible inline reply composer.

### 5. Strict Theme & Geometry Parity
- Strict square corners (`border-radius: 0px !important`).
- Obsidian dark mode default (`#09090b` canvas, `#18181b` card surfaces, `#27272a` borders) and Clean Slate light mode.
- Interactive theme toggle switch in top header.

