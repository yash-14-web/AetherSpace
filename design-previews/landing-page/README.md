# AetherSpace — Next-Generation 3D Landing Page Design Preview (v3 · Three.js)

**Exact Preview Location:** [`design-previews/landing-page/index.html`](file:///c:/Data%20Science%20and%20Gen%20Ai%20projects/AetherSpace/design-previews/landing-page/index.html)

This directory contains the standalone Step 2 interactive HTML/CSS/JS design preview for the redesigned public-facing **AetherSpace** landing page. All production templates (`templates/core/landing.html`), views, URLs, forms, and static assets remain completely untouched pending owner approval.

---

## 1. How to Open the Preview

Open directly in any modern browser (Classic UMD Three.js script supports both `file:///` and `http://` without CORS issues):
```text
file:///c:/Data%20Science%20and%20Gen%20Ai%20projects/AetherSpace/design-previews/landing-page/index.html
```
*(Windows PowerShell: `Start-Process "design-previews\landing-page\index.html"`)*

---

## 2. Creative Direction & Screenshot Remediation (v3)

Addresses every visual finding from the annotated browser review:
1. **Deep Obsidian Full-Page Three.js 3D Background:** Deep `#02050d` canvas base paired with transparent section wrappers (`z-index: 0` canvas + subtle `z-index: 1` hero readability vignette) so the Three.js lower & upper 3D wireframe waves, glowing orbital gyroscope rings, and 950 depth stars remain continuously visible from top to bottom across every section.
2. **True Hero Perspective Switching & Clean 3D Satellites:** Switching between *Workspace Overview*, *Tasks & Code Review*, and *Chat & Meet Hub* swaps the entire hero application panel and sidebar highlight while keeping solid-dark floating cards along the lower rim with zero text bleed or KPI overlap.
3. **Redesigned Team Communication Showcase (Ch. 05):** Spacious unified **Chat & Meet Hub Workspace Shell** with left channels/DMs rail and full-width **Channel Stream / Meet Hub Room** tabs (`#engineering-core` never wraps awkwardly).
4. **Interactive Time Tracking Cockpit (Ch. 06):** Replaced the Task Detail integration capture with a dedicated interactive **Time Tracking Cockpit** modeled directly on `templates/timetracking/timesheet.html` (summary KPI strip, Task vs Defect selector, live ticking circular SVG stopwatch with Start/Pause/Reset controls) alongside **Calendar**, **Cloud Files**, and **RBAC Matrix** tabs.
5. **Visual Morphing 3D Lifecycle (`#workflow`):** Replaced text-only stage cards with a clean horizontal 6-step scrubber driving a tilted 3D device screen that renders custom visual mini-UI states per stage (Task intake → Backlog-to-Sprint transfer → Circular stopwatch dial → PR verification gates → Bug-to-Task link → Throughput bars).
6. **Interactive About Section (`#about`) & Clean Anchors:** Paired architectural studio photography (`arch-studio.jpg`) with an interactive 4-pillar accordion explorer (instead of 4 static boxes) and eliminated `file:///C:/about/` hover targets in local preview mode.

---

## 3. Proposed Libraries (Section 12 Disclosure)

- **Three.js (`three@0.147.0` UMD build via jsDelivr CDN)** — Approved Option A for the interactive preview:
  - **Purpose:** Renders the full-viewport interactive 3D horizon wireframe wave, 3D orbital gyroscope rings, and depth starfield with mouse/scroll parallax.
  - **License:** MIT License.
  - **Bundle Size:** ~600 KB minified (~155 KB gzipped); loaded once from CDN in this preview.
  - **Performance & Fallback:** Capped `devicePixelRatio <= 1.5`, uses `FogExp2` and simple `MeshBasicMaterial` / `PointsMaterial` shaders (zero heavy shadow maps). Automatically falls back to a lightweight 2D Canvas horizon renderer if WebGL or the CDN is unavailable.
  - **Production Integration Note:** During Step 4 production integration, vendor `three.min.js` locally into `static/js/vendor/` if offline/CSP self-hosting is preferred.

---

## 4. Asset Sources & Licensing

| Asset Path | Origin | License / Usage Note |
| :--- | :--- | :--- |
| `assets/logo.png` | Copied from `static/images/logo.png` | Official AetherSpace brand emblem. |
| `assets/favicon.png` | Copied from `static/images/favicon.png` | Official AetherSpace favicon. |
| `assets/task-detail-real.png` | Copied from `tests/e2e/screenshots/desktop_dark_tab1_overview_final.png` | Authentic dark-mode Task Detail UI capture (`T-156656`). |
| `assets/arch-studio.jpg` | Generated specifically for AetherSpace (`#about`) | Bespoke twilight architectural engineering studio visual (no people/watermarks). |

---

## 5. Known Limitations & Mobile / Reduced-Motion Behavior

- **Standalone Auth & Proposed Links:** Clicking Sign In / Create Account shows a toast previewing the live Django destination (`/auth/login/`, `/auth/register/`). Footer links marked **Proposed** (*Documentation*, *Contact*, *Privacy Policy*, *Terms of Service*) indicate pages not yet implemented.
- **Mobile (`<= 860px`):** Flattens hero floating 3D windows into stacked layers, collapses the navbar into a keyboard drawer, and switches the 8-node Ecosystem into a clean responsive grid with zero horizontal overflow.
- **Reduced Motion (`prefers-reduced-motion: reduce`):** Renders a single static WebGL 3D horizon frame without camera motion, disables workflow auto-cycling, and disables CSS 3D tilt animations.
