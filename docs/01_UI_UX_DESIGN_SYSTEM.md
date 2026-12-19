# AetherSpace UI/UX Design System

## Design Direction

Minimalist, professional, modern SaaS interface.

The interface must not feel like a generic Bootstrap admin panel.

Use: - generous whitespace - rounded cards - subtle borders - clear
hierarchy - restrained blue accent - readable typography - consistent
iconography - responsive layouts

## Layout (`CHAT-UI-01` V2 Unified Application Shell)

Desktop:
- Full-viewport-width universal top navigation bar extending cleanly above the sidebar (`h-16`) containing the single official AetherSpace logo and brand wordmark, global search (`Ctrl + K` / `Cmd + K`), notification bell, theme toggle, and user profile/presence menu.
- Unified collapsible left sidebar positioned directly below the top navigation bar (no duplicate logo in the sidebar rail), housing global module destinations (Dashboard, Time Tracking, Calendar, Files, Meet Hub, Chat, Notifications, Profile, Settings) alongside the active workspace switcher and project tree (Team, Dashboard, Project Details, Chat).
- Compact icon-only toggle control inside Chat (`Show`/`Hide Channels & DMs` via `templates/chat/_sidebar_toggle_button.html`) and aligned 16px action icons (`Audio Call`, `Video Call`, `Pinned Messages`, `Shared Files`) across both Channel and Direct Message headers.
- Standalone Orbit 3D authentication and editorial experiences (`/auth/login/`, `/auth/register/`, `/about/`) omit the workspace shell while preserving Light/Dark modes and reduced-motion accessibility.

Application pages favor vertically stacked horizontal sections over cramped multi-column dashboard grids.

<details markdown="1">
<summary>Technical Reference: Shell Layout Blocks, Underline Form Tokens & Chat UI Components</summary>

* `templates/base.html`: Unified top bar (`templates/components/header.html`) above left sidebar (`templates/components/sidebar.html`).
* `templates/chat/_sidebar_toggle_button.html`: Shared icon-only `toggleChatNav()` control (`aria-controls="chatChannelsAside"`, dynamic `aria-expanded` / `title` / `aria-label`).
* `templates/accounts/_orbit_auth_scene.html`, `static/css/orbit_auth.css`, `static/js/orbit_auth.js`: Shared 3D orbital canvas and theme-aware glassmorphic auth panels.
* Theme tokens: Dark (`#09090b`, `#0f172a`, `#18181b`, `#2563eb`), Light (`#f8fafc`, `#ffffff`, `#e2e8f0`, `#0f172a`).

</details>

## Dark Theme

Background: - `#09090b` - `#0f172a`

Surface: - `#18181b` - `#1e293b`

Border: - zinc/slate dark borders

Text: - Primary `#f4f4f5` - Secondary `#a1a1aa`

Accent: - Blue `#2563eb` - Optional success green

## Light Theme

Background: - `#f8fafc` - `#f4f4f5`

Surface: - `#ffffff`

Border: - `#e2e8f0`

Text: - Primary `#0f172a` - Secondary `#64748b`

## Components

Create reusable components for:

-   Sidebar
-   Workspace tree
-   Header
-   Breadcrumbs
-   Page header
-   Cards
-   Stat cards
-   Tables
-   Tabs
-   Badges
-   Status pills
-   Buttons
-   Dropdowns
-   Modal
-   Drawer
-   Toast
-   Form controls (standard and underline variant)
-   Empty states
-   Error states
-   Pagination
-   File cards
-   Activity timeline
-   Avatar/group avatar
-   Search/filter bar

### Form Controls & Underline Input Specification

Application forms (such as Task Creation/Edit and Request Code Review) adhere to the **plain horizontal underline fields** design system:
- **No Card Enclosures**: Field inputs must not be wrapped inside card panels, boxed containers, or chunky border enclosures.
- **Underline Input Tokens**: `border-0 border-b border-slate-200 dark:border-zinc-800 bg-transparent rounded-none px-0 py-2 text-sm focus:outline-none focus:ring-0 focus:border-blue-600 transition`.
- **Section Dividers**: Logical sections are demarcated by subtle horizontal dividers (`border-t border-slate-200 dark:border-zinc-800 my-6`).
- **Required Field Indicators**: Required fields feature a visible red asterisk (`<span class="text-rose-500">*</span>`).
- **Inline Error Feedback**: Validation errors render directly below the corresponding input in red text (`text-rose-500 text-xs font-medium`), strictly avoiding intrusive boxed alert banners.
- **Theme Parity**: Inputs render border-free in both Clean Slate Light Mode (`border-slate-200`) and Obsidian Dark Mode (`dark:border-zinc-800`).

## Status Semantics

Task priority: - Low - Medium - High - Urgent

Bug severity: - Low - Medium - High - Critical

Do not communicate status only through color. Include text/icon.

## Accessibility

-   Keyboard navigable controls
-   Visible focus states
-   Proper labels
-   Sufficient contrast
-   Semantic HTML
-   `aria-*` only where appropriate
-   Buttons must look and behave like buttons
-   Do not make entire cards clickable without accessible semantics

## Responsive Behavior

Mobile: - Collapse global rail - Workspace navigation becomes a drawer -
Tables become responsive cards or horizontal scroll - Forms become
single column - Avoid horizontal overflow - Keep primary actions easy to
reach

## Theme Persistence

Store theme preference client-side, preferably localStorage, while
allowing a system default.

Avoid flash of incorrect theme on page load where practical.
