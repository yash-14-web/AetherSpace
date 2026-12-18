/* ==========================================================================
   AetherSpace — Public Pages & Support Mockups Interactive Logic (Phase 1)
   Pure Vanilla JS · Fictional Demo Data · Zero Backend / Network Calls
   ========================================================================== */

(function () {
  "use strict";

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ------------------------------------------------------------------------
     1. Sticky Header & Mobile Drawer
     ------------------------------------------------------------------------ */
  const header = document.getElementById("site-header");
  const mobileBtn = document.getElementById("mobile-menu-btn");
  const mobileDrawer = document.getElementById("mobile-drawer");

  const syncHeaderScroll = () => {
    if (header) header.classList.toggle("is-scrolled", window.scrollY > 18);
  };
  window.addEventListener("scroll", syncHeaderScroll, { passive: true });
  syncHeaderScroll();

  if (mobileBtn && mobileDrawer) {
    mobileBtn.addEventListener("click", () => {
      const next = !mobileDrawer.classList.contains("is-open");
      mobileDrawer.classList.toggle("is-open", next);
      mobileBtn.setAttribute("aria-expanded", String(next));
      mobileDrawer.setAttribute("aria-hidden", String(!next));
    });

    mobileDrawer.querySelectorAll("a").forEach((link) => {
      link.addEventListener("click", () => {
        mobileDrawer.classList.remove("is-open");
        mobileBtn.setAttribute("aria-expanded", "false");
        mobileDrawer.setAttribute("aria-hidden", "true");
      });
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && mobileDrawer.classList.contains("is-open")) {
        mobileDrawer.classList.remove("is-open");
        mobileBtn.setAttribute("aria-expanded", "false");
        mobileDrawer.setAttribute("aria-hidden", "true");
        mobileBtn.focus();
      }
    });
  }

  /* ------------------------------------------------------------------------
     2. Subtle Scroll Reveal
     ------------------------------------------------------------------------ */
  const revealEls = document.querySelectorAll(".reveal");
  if (reducedMotion || !("IntersectionObserver" in window)) {
    revealEls.forEach((el) => el.classList.add("is-visible"));
  } else {
    const revObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            revObserver.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.08 }
    );
    revealEls.forEach((el) => revObserver.observe(el));
  }

  /* ------------------------------------------------------------------------
     3. Back-to-Top Floating Button
     ------------------------------------------------------------------------ */
  const backToTopBtn = document.getElementById("back-to-top");
  if (backToTopBtn) {
    const syncTopBtn = () => backToTopBtn.classList.toggle("is-visible", window.scrollY > 420);
    window.addEventListener("scroll", syncTopBtn, { passive: true });
    syncTopBtn();
    backToTopBtn.addEventListener("click", () => {
      window.scrollTo({ top: 0, behavior: reducedMotion ? "auto" : "smooth" });
    });
  }

  /* ------------------------------------------------------------------------
     4. Legal Document Sticky Table of Contents & Active Section Highlighting
     ------------------------------------------------------------------------ */
  const legalSections = Array.from(document.querySelectorAll(".legal-clause[id]"));
  const tocLinks = Array.from(document.querySelectorAll(".toc-link[href^='#']"));

  function setActiveToc(sectionId) {
    tocLinks.forEach((link) => {
      link.classList.toggle("is-active", link.getAttribute("href").slice(1) === sectionId);
    });
  }

  if (legalSections.length > 0 && tocLinks.length > 0) {
    if ("IntersectionObserver" in window) {
      const tocObserver = new IntersectionObserver(
        (entries) => {
          const visible = entries
            .filter((e) => e.isIntersecting)
            .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
          if (visible.length > 0) setActiveToc(visible[0].target.id);
        },
        { rootMargin: "-18% 0px -65% 0px", threshold: 0 }
      );
      legalSections.forEach((sec) => tocObserver.observe(sec));
    }

    const mobileTocBtn = document.getElementById("mobile-toc-btn");
    const mobileTocPanel = document.getElementById("mobile-toc-panel");
    if (mobileTocBtn && mobileTocPanel) {
      mobileTocBtn.addEventListener("click", () => {
        const isOpen = mobileTocPanel.classList.toggle("is-open");
        mobileTocBtn.setAttribute("aria-expanded", String(isOpen));
      });
    }

    tocLinks.forEach((link) => {
      link.addEventListener("click", () => {
        setActiveToc(link.getAttribute("href").slice(1));
        if (mobileTocPanel && mobileTocPanel.classList.contains("is-open")) {
          mobileTocPanel.classList.remove("is-open");
          if (mobileTocBtn) mobileTocBtn.setAttribute("aria-expanded", "false");
        }
      });
    });
  }

  /* ------------------------------------------------------------------------
     5. Contact & Native Support Form (/contact/)
     ------------------------------------------------------------------------ */
  const contactForm = document.getElementById("contact-demo-form");
  const contactSuccess = document.getElementById("contact-success");
  const resetContactBtn = document.getElementById("contact-reset-btn");

  const nameInput = document.getElementById("contact-name");
  const emailInput = document.getElementById("contact-email");
  const contribInput = document.getElementById("contact-contributor-id");
  const catSelect = document.getElementById("contact-category");
  const subjInput = document.getElementById("contact-subject");
  const msgInput = document.getElementById("contact-message");

  // Support URL query parameter pre-selection (e.g. contact.html?category=Account+%26+Login+Assistance)
  if (catSelect && window.location.search) {
    const params = new URLSearchParams(window.location.search);
    const reqCat = params.get("category");
    if (reqCat && Array.from(catSelect.options).some((opt) => opt.value === reqCat)) {
      catSelect.value = reqCat;
    }
  }

  // Auth vs Guest Preview Switcher
  const authModeBtns = document.querySelectorAll("[data-auth-mode]");
  const authModeNote = document.getElementById("auth-mode-note");
  const guestUpdateHint = document.getElementById("guest-update-hint");
  const authedRequestsLink = document.getElementById("authed-requests-link");

  function applyContactMode(mode) {
    authModeBtns.forEach((btn) => btn.classList.toggle("is-active", btn.getAttribute("data-auth-mode") === mode));
    if (!nameInput || !emailInput || !contribInput) return;

    if (mode === "authenticated") {
      nameInput.value = "Jordan Patel";
      emailInput.value = "jordan.patel@demo.local";
      contribInput.value = "41820C";
      nameInput.readOnly = true;
      emailInput.readOnly = true;
      contribInput.readOnly = true;
      if (authModeNote) {
        authModeNote.textContent = "Previewing Signed-In Contributor: account name, email, and Contributor ID auto-populated.";
      }
      if (authedRequestsLink) authedRequestsLink.style.display = "inline-flex";
    } else {
      nameInput.value = "";
      emailInput.value = "";
      contribInput.value = "";
      nameInput.readOnly = false;
      emailInput.readOnly = false;
      contribInput.readOnly = false;
      if (authModeNote) {
        authModeNote.textContent = "Previewing Guest Visitor: Contributor ID is optional so locked-out users can request login assistance.";
      }
      if (authedRequestsLink) authedRequestsLink.style.display = "none";
    }
    contactForm?.querySelectorAll(".has-error").forEach((el) => el.classList.remove("has-error"));
  }

  authModeBtns.forEach((btn) => {
    btn.addEventListener("click", () => applyContactMode(btn.getAttribute("data-auth-mode")));
  });

  document.querySelectorAll("[data-select-category]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const category = btn.getAttribute("data-select-category");
      const formTarget = document.getElementById("enquiry-form");
      if (catSelect && category) {
        catSelect.value = category;
        catSelect.closest(".underline-field")?.classList.remove("has-error");
      }
      if (formTarget) {
        formTarget.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" });
        window.setTimeout(() => {
          if (nameInput && !nameInput.readOnly) nameInput.focus({ preventScroll: true });
          else subjInput?.focus({ preventScroll: true });
        }, reducedMotion ? 0 : 260);
      }
    });
  });

  if (contactForm && contactSuccess) {
    let demoCounter = 42;
    const validators = {
      "contact-name": (v) => v.trim().length >= 2,
      "contact-email": (v) => /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(v.trim()),
      "contact-contributor-id": (v) => v.trim() === "" || /^\d{5}C$/i.test(v.trim()),
      "contact-category": (v) => v.trim().length > 0,
      "contact-subject": (v) => v.trim().length >= 4,
      "contact-message": (v) => v.trim().length >= 12
    };

    const validateField = (id) => {
      const input = document.getElementById(id);
      if (!input) return true;
      const wrap = input.closest(".underline-field");
      const ok = validators[id] ? validators[id](input.value) : true;
      if (wrap) wrap.classList.toggle("has-error", !ok);
      return ok;
    };

    Object.keys(validators).forEach((id) => {
      const input = document.getElementById(id);
      if (!input) return;
      input.addEventListener("input", () => {
        if (input.closest(".underline-field")?.classList.contains("has-error")) validateField(id);
      });
      input.addEventListener("change", () => validateField(id));
    });

    contactForm.addEventListener("submit", (e) => {
      e.preventDefault();
      let firstInvalid = null;
      let allValid = true;
      Object.keys(validators).forEach((id) => {
        const ok = validateField(id);
        if (!ok && !firstInvalid) firstInvalid = document.getElementById(id);
        if (!ok) allValid = false;
      });
      if (!allValid) {
        firstInvalid?.focus();
        return;
      }

      const ticketCode = `SUP-${String(demoCounter).padStart(4, "0")}`;
      demoCounter += 1;

      const ticketEl = document.getElementById("contact-ticket-code");
      const summaryEl = document.getElementById("contact-success-summary");
      const isAuthedMode = document.querySelector("[data-auth-mode='authenticated']")?.classList.contains("is-active");

      if (ticketEl) ticketEl.textContent = ticketCode;
      if (summaryEl) {
        summaryEl.textContent = `Simulated confirmation for ${nameInput.value.trim()} (${catSelect.value}: "${subjInput.value.trim()}"). Status: Open. No email was transmitted and no database row was created.`;
      }
      if (guestUpdateHint) {
        guestUpdateHint.textContent = isAuthedMode
          ? "Authenticated users can monitor updates and Administrator responses inside My Support Requests, as well as via email."
          : "Unauthenticated visitors receive updates at their submitted email address. Support IDs alone are never usable as unauthenticated lookup links.";
      }

      contactForm.style.display = "none";
      contactSuccess.classList.add("is-visible");
    });

    resetContactBtn?.addEventListener("click", () => {
      const isAuthedMode = document.querySelector("[data-auth-mode='authenticated']")?.classList.contains("is-active");
      contactForm.reset();
      if (isAuthedMode) applyContactMode("authenticated");
      contactForm.querySelectorAll(".has-error").forEach((el) => el.classList.remove("has-error"));
      contactSuccess.classList.remove("is-visible");
      contactForm.style.display = "grid";
    });
  }

  /* ------------------------------------------------------------------------
     6. FAQ Accordion (contact.html)
     ------------------------------------------------------------------------ */
  document.querySelectorAll(".faq-trigger").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = btn.closest(".faq-item");
      if (!item) return;
      const wasOpen = item.classList.contains("is-open");
      document.querySelectorAll(".faq-item").forEach((other) => {
        other.classList.remove("is-open");
        other.querySelector(".faq-trigger")?.setAttribute("aria-expanded", "false");
      });
      if (!wasOpen) {
        item.classList.add("is-open");
        btn.setAttribute("aria-expanded", "true");
      }
    });
  });

  /* ------------------------------------------------------------------------
     7. Requester Experience: My Support Requests (my-support-requests.html)
     ------------------------------------------------------------------------ */
  const requesterTickets = [
    {
      id: "SUP-0038",
      subject: "Mobile sidebar drawer closes unexpectedly after switching workspaces",
      category: "Platform Issue",
      status: "In Progress",
      created: "2026-12-08 14:22",
      description: "When switching workspaces from the mobile top header on narrow screens, the sidebar drawer collapses before navigation finishes.",
      responses: [
        { author: "AetherSpace Administration", time: "2026-12-08 16:05", body: "Thank you for reporting this. We reproduced the drawer focus blur on 375px viewports and queued a fix for review." }
      ],
      resolution: "Pending verification in the next patch."
    },
    {
      id: "SUP-0031",
      subject: "Request access elevation to Internal Engineering Docs",
      category: "Workspace & Access Assistance",
      status: "Resolved",
      created: "2026-12-03 09:40",
      description: "I need read access to internal schema docs to review database migration guidelines for Sprint 04.",
      responses: [
        { author: "AetherSpace Administration", time: "2026-12-03 11:18", body: "Your Contributor account (41820C) has been granted Internal Docs access via the Admin Console." }
      ],
      resolution: "Internal Docs access approved for account 41820C."
    },
    {
      id: "SUP-0019",
      subject: "Suggestion: Keyboard shortcut hint on Notification Center",
      category: "Feature Request",
      status: "Closed",
      created: "2026-11-21 17:10",
      description: "Would love a shortcut key to mark filtered notifications read from keyboard.",
      responses: [
        { author: "AetherSpace Administration", time: "2026-11-22 10:02", body: "Logged in our internal backlog for future UI ergonomics evaluation. Closing for now since no blocking issue exists." }
      ],
      resolution: "Recorded as backlog enhancement candidate; ticket closed."
    }
  ];

  const myTicketsBody = document.getElementById("my-tickets-tbody");
  const myStatusFilter = document.getElementById("my-status-filter");
  const mySearchInput = document.getElementById("my-search-input");

  function statusClass(status) {
    if (status === "Open") return "pill-open";
    if (status === "In Progress") return "pill-progress";
    if (status === "Resolved") return "pill-resolved";
    return "pill-closed";
  }

  function renderRequesterDetail(ticket) {
    if (!ticket) return;
    const elId = document.getElementById("my-detail-id");
    const elSub = document.getElementById("my-detail-subject");
    const elMeta = document.getElementById("my-detail-meta");
    const elDesc = document.getElementById("my-detail-desc");
    const elResp = document.getElementById("my-detail-responses");
    const elRes = document.getElementById("my-detail-resolution");

    if (elId) elId.textContent = ticket.id;
    if (elSub) elSub.textContent = ticket.subject;
    if (elMeta) {
      elMeta.innerHTML = `<span class="status-pill ${statusClass(ticket.status)}">${ticket.status}</span> &nbsp;&middot;&nbsp; ${ticket.category} &nbsp;&middot;&nbsp; Submitted ${ticket.created}`;
    }
    if (elDesc) elDesc.textContent = ticket.description;
    if (elRes) elRes.textContent = ticket.resolution;
    if (elResp) {
      elResp.innerHTML = ticket.responses
        .map(
          (r) => `
          <div class="response-entry">
            <div style="font-size:0.76rem;color:var(--text-muted);margin-bottom:4px;">
              <strong style="color:#bfdbfe;">${r.author}</strong> &middot; ${r.time}
            </div>
            <div style="font-size:0.89rem;color:var(--text-secondary);">${r.body}</div>
          </div>`
        )
        .join("");
    }
  }

  function renderRequesterTable() {
    if (!myTicketsBody) return;
    const statusVal = myStatusFilter ? myStatusFilter.value : "";
    const q = mySearchInput ? mySearchInput.value.trim().toLowerCase() : "";

    const filtered = requesterTickets.filter((t) => {
      const okStatus = !statusVal || t.status === statusVal;
      const okQuery = !q || t.id.toLowerCase().includes(q) || t.subject.toLowerCase().includes(q) || t.category.toLowerCase().includes(q);
      return okStatus && okQuery;
    });

    if (filtered.length === 0) {
      myTicketsBody.innerHTML = `<tr><td colspan="5" style="color:var(--text-muted);padding:24px 0;">No support requests match the current filter.</td></tr>`;
      return;
    }

    myTicketsBody.innerHTML = filtered
      .map(
        (t) => `
        <tr data-my-ticket="${t.id}" style="cursor:pointer;">
          <td class="mono" style="color:#7dd3fc;font-weight:700;">${t.id}</td>
          <td style="font-weight:600;color:var(--text-primary);">${t.subject}</td>
          <td style="color:var(--text-secondary);">${t.category}</td>
          <td><span class="status-pill ${statusClass(t.status)}">${t.status}</span></td>
          <td class="mono" style="font-size:0.78rem;color:var(--text-muted);">${t.created}</td>
        </tr>`
      )
      .join("");

    myTicketsBody.querySelectorAll("[data-my-ticket]").forEach((row) => {
      row.addEventListener("click", () => {
        const found = requesterTickets.find((x) => x.id === row.getAttribute("data-my-ticket"));
        if (found) renderRequesterDetail(found);
      });
    });
  }

  if (myTicketsBody) {
    renderRequesterTable();
    renderRequesterDetail(requesterTickets[0]);
    myStatusFilter?.addEventListener("change", renderRequesterTable);
    mySearchInput?.addEventListener("input", renderRequesterTable);
  }

  /* ------------------------------------------------------------------------
     8. Master Admin Panel Queue & Detail (admin-support-requests & detail)
     ------------------------------------------------------------------------ */
  const adminTickets = [
    {
      id: "SUP-0041",
      subject: "Unable to sign in after clearing browser session",
      category: "Account & Login Assistance",
      status: "Open",
      priority: "High",
      requesterName: "Samira Rao",
      requesterEmail: "samira.r@demo.local",
      contributorId: "Guest (Unauthenticated)",
      created: "2026-12-09 10:12",
      description: "Password reset link expired before I opened my inbox and I do not remember my Contributor ID.",
      githubUrl: "",
      resolution: "",
      responses: [],
      privateNotes: [
        { author: "Admin (10001C)", time: "2026-12-09 10:18", note: "Checked user status internally: account approved, needs password reset resend link guidance." }
      ],
      activity: [
        { text: "Request SUP-0041 submitted via public /contact/", time: "2026-12-09 10:12" },
        { text: "Admin triage notification dispatched via email engine", time: "2026-12-09 10:12" },
        { text: "Priority set to High by Admin (10001C)", time: "2026-12-09 10:18" }
      ]
    },
    {
      id: "SUP-0038",
      subject: "Mobile sidebar drawer closes unexpectedly after switching workspaces",
      category: "Platform Issue",
      status: "In Progress",
      priority: "Medium",
      requesterName: "Jordan Patel",
      requesterEmail: "jordan.patel@demo.local",
      contributorId: "41820C",
      created: "2026-12-08 14:22",
      description: "When switching workspaces from the mobile top header on narrow screens, the sidebar drawer collapses before navigation finishes.",
      githubUrl: "https://github.com/yash-14-web/AetherSpace/issues/142",
      resolution: "",
      responses: [
        { author: "AetherSpace Administration", time: "2026-12-08 16:05", body: "Thank you for reporting this. We reproduced the drawer focus blur on 375px viewports and queued a fix for review." }
      ],
      privateNotes: [
        { author: "Admin (10001C)", time: "2026-12-08 15:40", note: "Verified product bug in sidebar.html Alpine state; manually created scrubbed GitHub Issue #142 without requester details." }
      ],
      activity: [
        { text: "Submitted by Jordan Patel (41820C)", time: "2026-12-08 14:22" },
        { text: "Status changed Open -> In Progress", time: "2026-12-08 15:40" },
        { text: "Manual GitHub Issue #142 linked", time: "2026-12-08 15:42" },
        { text: "Public Admin Response sent to requester", time: "2026-12-08 16:05" }
      ]
    },
    {
      id: "SUP-0036",
      subject: "Report potential stale CORS header on legacy redirect route",
      category: "Security & Privacy Concern",
      status: "In Progress",
      priority: "Critical",
      requesterName: "Dev Reviewer",
      requesterEmail: "reviewer@demo.local",
      contributorId: "10943C",
      created: "2026-12-07 19:04",
      description: "Observed unexpected header behavior on a staging redirect check. Sharing privately via support instead of public issues.",
      githubUrl: "",
      resolution: "",
      responses: [
        { author: "AetherSpace Administration", time: "2026-12-07 19:45", body: "Received and under private security review. Keeping tracking internal until verified." }
      ],
      privateNotes: [
        { author: "Admin (10001C)", time: "2026-12-07 19:40", note: "Security vulnerability report: DO NOT create a public GitHub issue until patch is deployed." }
      ],
      activity: [
        { text: "Submitted under Security & Privacy Concern", time: "2026-12-07 19:04" },
        { text: "Priority escalated to Critical", time: "2026-12-07 19:35" },
        { text: "Private note added by Admin (10001C)", time: "2026-12-07 19:40" }
      ]
    },
    {
      id: "SUP-0031",
      subject: "Request access elevation to Internal Engineering Docs",
      category: "Workspace & Access Assistance",
      status: "Resolved",
      priority: "Low",
      requesterName: "Jordan Patel",
      requesterEmail: "jordan.patel@demo.local",
      contributorId: "41820C",
      created: "2026-12-03 09:40",
      description: "I need read access to internal schema docs to review database migration guidelines for Sprint 04.",
      githubUrl: "",
      resolution: "Internal Docs access approved for account 41820C.",
      responses: [
        { author: "AetherSpace Administration", time: "2026-12-03 11:18", body: "Your Contributor account (41820C) has been granted Internal Docs access via the Admin Console." }
      ],
      privateNotes: [
        { author: "Admin (10001C)", time: "2026-12-03 11:15", note: "Confirmed active team contributor before flipping can_access_internal_docs." }
      ],
      activity: [
        { text: "Submitted by Jordan Patel (41820C)", time: "2026-12-03 09:40" },
        { text: "Status updated to Resolved with resolution summary", time: "2026-12-03 11:18" }
      ]
    }
  ];

  function priorityClass(priority) {
    if (priority === "Critical") return "pill-critical";
    if (priority === "High") return "pill-high";
    if (priority === "Medium") return "pill-medium";
    return "pill-low";
  }

  const adminTbody = document.getElementById("admin-tickets-tbody");
  const adminSearch = document.getElementById("admin-filter-search");
  const adminCat = document.getElementById("admin-filter-category");
  const adminStatus = document.getElementById("admin-filter-status");
  const adminPriority = document.getElementById("admin-filter-priority");

  function renderAdminQueue() {
    if (!adminTbody) return;
    const q = adminSearch ? adminSearch.value.trim().toLowerCase() : "";
    const cat = adminCat ? adminCat.value : "";
    const st = adminStatus ? adminStatus.value : "";
    const pr = adminPriority ? adminPriority.value : "";

    const rows = adminTickets.filter((t) => {
      const matchQ = !q || t.id.toLowerCase().includes(q) || t.subject.toLowerCase().includes(q) || t.requesterName.toLowerCase().includes(q) || t.requesterEmail.toLowerCase().includes(q);
      const matchCat = !cat || t.category === cat;
      const matchSt = !st || t.status === st;
      const matchPr = !pr || t.priority === pr;
      return matchQ && matchCat && matchSt && matchPr;
    });

    if (rows.length === 0) {
      adminTbody.innerHTML = `<tr><td colspan="7" style="color:var(--text-muted);padding:24px 0;">No support requests match the selected filters.</td></tr>`;
      return;
    }

    adminTbody.innerHTML = rows
      .map(
        (t) => `
        <tr>
          <td class="mono"><a href="./support-request-detail.html?id=${t.id}" class="inline-link" style="font-weight:700;">${t.id}</a></td>
          <td>
            <a href="./support-request-detail.html?id=${t.id}" style="font-weight:600;color:var(--text-primary);">${t.subject}</a>
            <div style="font-size:0.74rem;color:var(--text-muted);margin-top:2px;">${t.category}</div>
          </td>
          <td>
            <div style="font-size:0.83rem;color:var(--text-primary);">${t.requesterName}</div>
            <div class="mono" style="font-size:0.72rem;color:var(--text-muted);">${t.contributorId}</div>
          </td>
          <td><span class="status-pill ${priorityClass(t.priority)}">${t.priority}</span></td>
          <td><span class="status-pill ${statusClass(t.status)}">${t.status}</span></td>
          <td class="mono" style="font-size:0.77rem;color:var(--text-muted);">${t.created}</td>
          <td><a href="./support-request-detail.html?id=${t.id}" class="btn btn-secondary btn-sm">Review &rarr;</a></td>
        </tr>`
      )
      .join("");
  }

  if (adminTbody) {
    renderAdminQueue();
    [adminSearch, adminCat, adminStatus, adminPriority].forEach((el) => {
      el?.addEventListener("input", renderAdminQueue);
      el?.addEventListener("change", renderAdminQueue);
    });
  }

  // Admin Detail Page Logic
  const detailTitle = document.getElementById("admin-detail-subject");
  if (detailTitle) {
    const params = new URLSearchParams(window.location.search);
    const requestedId = params.get("id");
    let currentTicket = adminTickets.find((t) => t.id === requestedId) || adminTickets[1];

    const renderAdminDetail = () => {
      document.querySelectorAll("[data-ticket-switch]").forEach((btn) => {
        btn.classList.toggle("is-active", btn.getAttribute("data-ticket-switch") === currentTicket.id);
      });

      document.getElementById("admin-detail-id").textContent = currentTicket.id;
      document.getElementById("admin-detail-subject").textContent = currentTicket.subject;
      document.getElementById("admin-detail-category").textContent = currentTicket.category;
      document.getElementById("admin-detail-requester").textContent = `${currentTicket.requesterName} (${currentTicket.requesterEmail}) · ${currentTicket.contributorId}`;
      document.getElementById("admin-detail-created").textContent = currentTicket.created;
      document.getElementById("admin-detail-desc").textContent = currentTicket.description;

      const statusBadge = document.getElementById("admin-detail-status-badge");
      const priBadge = document.getElementById("admin-detail-priority-badge");
      if (statusBadge) {
        statusBadge.textContent = currentTicket.status;
        statusBadge.className = `status-pill ${statusClass(currentTicket.status)}`;
      }
      if (priBadge) {
        priBadge.textContent = currentTicket.priority;
        priBadge.className = `status-pill ${priorityClass(currentTicket.priority)}`;
      }

      document.getElementById("admin-input-status").value = currentTicket.status;
      document.getElementById("admin-input-priority").value = currentTicket.priority;
      document.getElementById("admin-input-github").value = currentTicket.githubUrl;
      document.getElementById("admin-input-resolution").value = currentTicket.resolution;

      const ghDisplay = document.getElementById("admin-github-link-display");
      if (ghDisplay) {
        ghDisplay.innerHTML = currentTicket.githubUrl
          ? `<a href="${currentTicket.githubUrl}" target="_blank" rel="noopener noreferrer" class="inline-link mono">${currentTicket.githubUrl} &nearr;</a>`
          : `<span style="color:var(--text-muted);">No GitHub issue linked yet (manual escalation only).</span>`;
      }

      const respWrap = document.getElementById("admin-public-responses");
      if (respWrap) {
        respWrap.innerHTML = currentTicket.responses.length
          ? currentTicket.responses
              .map(
                (r) => `
                <div class="response-entry">
                  <div style="font-size:0.75rem;color:var(--text-muted);margin-bottom:4px;">
                    <strong style="color:#bfdbfe;">${r.author}</strong> &middot; ${r.time}
                  </div>
                  <div style="font-size:0.89rem;color:var(--text-secondary);">${r.body}</div>
                </div>`
              )
              .join("")
          : `<p style="font-size:0.86rem;color:var(--text-muted);margin:8px 0 0;">No administrator responses posted yet.</p>`;
      }

      const privWrap = document.getElementById("admin-private-notes");
      if (privWrap) {
        privWrap.innerHTML = currentTicket.privateNotes.length
          ? currentTicket.privateNotes
              .map(
                (n) => `
                <div class="private-note-entry">
                  <div style="font-size:0.74rem;color:#fde68a;margin-bottom:3px;">
                    <strong>${n.author}</strong> (Private) &middot; ${n.time}
                  </div>
                  <div style="color:var(--text-secondary);">${n.note}</div>
                </div>`
              )
              .join("")
          : `<p style="font-size:0.84rem;color:var(--text-muted);margin:8px 0 0;">No internal notes yet.</p>`;
      }

      const actWrap = document.getElementById("admin-activity-list");
      if (actWrap) {
        actWrap.innerHTML = currentTicket.activity
          .map((a) => `<li><span>${a.text}</span><span class="mono" style="color:var(--text-muted);">${a.time}</span></li>`)
          .join("");
      }
    };

    document.querySelectorAll("[data-ticket-switch]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = adminTickets.find((t) => t.id === btn.getAttribute("data-ticket-switch"));
        if (next) {
          currentTicket = next;
          renderAdminDetail();
        }
      });
    });

    const detailForm = document.getElementById("admin-update-form");
    const detailFeedback = document.getElementById("admin-update-feedback");
    detailForm?.addEventListener("submit", (e) => {
      e.preventDefault();
      const newStatus = document.getElementById("admin-input-status").value;
      const newPri = document.getElementById("admin-input-priority").value;
      const newGh = document.getElementById("admin-input-github").value.trim();
      const newRes = document.getElementById("admin-input-resolution").value.trim();
      const pubReply = document.getElementById("admin-input-reply").value.trim();
      const privNote = document.getElementById("admin-input-private-note").value.trim();
      const nowLabel = "2026-12-09 (Preview)";

      if (newStatus !== currentTicket.status) {
        currentTicket.activity.unshift({ text: `Status updated ${currentTicket.status} -> ${newStatus}`, time: nowLabel });
        currentTicket.status = newStatus;
      }
      if (newPri !== currentTicket.priority) {
        currentTicket.activity.unshift({ text: `Priority updated ${currentTicket.priority} -> ${newPri}`, time: nowLabel });
        currentTicket.priority = newPri;
      }
      if (newGh !== currentTicket.githubUrl) {
        currentTicket.githubUrl = newGh;
        currentTicket.activity.unshift({ text: newGh ? "GitHub Issue URL updated manually" : "GitHub Issue URL cleared", time: nowLabel });
      }
      currentTicket.resolution = newRes;
      if (pubReply) {
        currentTicket.responses.push({ author: "AetherSpace Administration", time: nowLabel, body: pubReply });
        currentTicket.activity.unshift({ text: "Public Administrator Response posted (would queue requester email)", time: nowLabel });
        document.getElementById("admin-input-reply").value = "";
      }
      if (privNote) {
        currentTicket.privateNotes.push({ author: "Admin (10001C)", time: nowLabel, note: privNote });
        currentTicket.activity.unshift({ text: "Internal Private Note added (hidden from requester)", time: nowLabel });
        document.getElementById("admin-input-private-note").value = "";
      }

      renderAdminDetail();
      if (detailFeedback) {
        detailFeedback.textContent = `Simulated update applied to ${currentTicket.id}. Private notes remain isolated from requester emails and views.`;
      }
    });

    renderAdminDetail();
  }

  /* ------------------------------------------------------------------------
     9. Email Previews Studio (email-previews.html)
     ------------------------------------------------------------------------ */
  const emailNavBtns = document.querySelectorAll("[data-email-template]");
  if (emailNavBtns.length > 0) {
    const emailData = {
      confirmation: {
        to: "jordan.patel@demo.local",
        from: "AetherSpace <configured-sender-via-env>",
        eventType: "SUPPORT_REQUEST_CONFIRMATION (Mandatory Transactional)",
        subject: "[AetherSpace] Support Request Received: SUP-0038",
        badgeClass: "em-blue",
        badgeLabel: "Support Confirmation",
        heading: "We've Received Your Support Request",
        intro: "Hello Jordan Patel, your support request has been logged with AetherSpace Administration. Keep the reference number below for your records.",
        rows: [
          ["Request ID", "SUP-0038"],
          ["Category", "Platform Issue"],
          ["Current Status", "Open"],
          ["Subject", "Mobile sidebar drawer closes unexpectedly after switching workspaces"]
        ],
        quote: "Do not reply with passwords, API tokens, or confidential project credentials. Authenticated users can monitor updates inside My Support Requests.",
        ctaLabel: "View My Support Requests",
        ctaHref: "./my-support-requests.html",
        plain:
`[AETHERSPACE EMAIL OUTBOX]
Subject: [AetherSpace] Support Request Received: SUP-0038
Event:   SUPPORT_REQUEST_CONFIRMATION

Hello Jordan Patel,

Your support request has been received by AetherSpace Administration.

- Request ID:     SUP-0038
- Category:       Platform Issue
- Current Status: Open
- Subject:        Mobile sidebar drawer closes unexpectedly after switching workspaces

Note: Please do not share passwords, tokens, or API keys in support messages.
View your requests: /support/my-requests/`
      },
      admin_notify: {
        to: "Platform Administrators (role=ADMIN / is_superuser)",
        from: "AetherSpace <configured-sender-via-env>",
        eventType: "SUPPORT_ADMIN_NEW_REQUEST",
        subject: "[AetherSpace Admin] New Support Request SUP-0041 — Account & Login Assistance",
        badgeClass: "em-purple",
        badgeLabel: "Admin Triage Alert",
        heading: "New Support Request Requires Triage",
        intro: "A new platform support request was submitted via /contact/ and is queued in the Master Admin Panel.",
        rows: [
          ["Request ID", "SUP-0041"],
          ["Category", "Account & Login Assistance"],
          ["Requester", "Samira Rao (Guest / Unauthenticated)"],
          ["Subject", "Unable to sign in after clearing browser session"]
        ],
        quote: "Private triage notes and Administrator Priority assignments remain internal inside Admin Console.",
        ctaLabel: "Open in Admin Console",
        ctaHref: "./support-request-detail.html?id=SUP-0041",
        plain:
`[AETHERSPACE EMAIL OUTBOX]
Subject: [AetherSpace Admin] New Support Request SUP-0041 — Account & Login Assistance
Event:   SUPPORT_ADMIN_NEW_REQUEST

A new support request has been submitted:

- Request ID: SUP-0041
- Category:   Account & Login Assistance
- Requester:  Samira Rao (Guest / Unauthenticated)
- Subject:    Unable to sign in after clearing browser session

Review in Admin Console: /admin-panel/support/SUP-0041/`
      },
      status_update: {
        to: "jordan.patel@demo.local",
        from: "AetherSpace <configured-sender-via-env>",
        eventType: "SUPPORT_STATUS_UPDATED (Mandatory Transactional)",
        subject: "[AetherSpace] Status Update for SUP-0038: In Progress",
        badgeClass: "em-amber",
        badgeLabel: "Status Updated",
        heading: "Your Support Request Status Changed",
        intro: "Hello Jordan Patel, an Administrator updated the status of your support request.",
        rows: [
          ["Request ID", "SUP-0038"],
          ["Previous Status", "Open"],
          ["Updated Status", "In Progress"],
          ["Subject", "Mobile sidebar drawer closes unexpectedly after switching workspaces"]
        ],
        quote: "Your request is actively being investigated by AetherSpace Administration.",
        ctaLabel: "Open My Support Requests",
        ctaHref: "./my-support-requests.html",
        plain:
`[AETHERSPACE EMAIL OUTBOX]
Subject: [AetherSpace] Status Update for SUP-0038: In Progress
Event:   SUPPORT_STATUS_UPDATED

Hello Jordan Patel,

- Request ID:      SUP-0038
- Previous Status: Open
- Updated Status:  In Progress

Check updates: /support/my-requests/`
      },
      admin_response: {
        to: "jordan.patel@demo.local",
        from: "AetherSpace <configured-sender-via-env>",
        eventType: "SUPPORT_ADMIN_RESPONSE (Mandatory Transactional)",
        subject: "[AetherSpace] Administrator Response on SUP-0038",
        badgeClass: "em-blue",
        badgeLabel: "Administrator Response",
        heading: "New Reply on Support Request SUP-0038",
        intro: "Hello Jordan Patel, AetherSpace Administration posted a response regarding your support request. (Private internal admin notes are strictly excluded.)",
        rows: [
          ["Request ID", "SUP-0038"],
          ["Status", "In Progress"],
          ["Responded By", "AetherSpace Administration"]
        ],
        quote: "\"Thank you for reporting this. We reproduced the drawer focus blur on 375px viewports and queued a fix for review.\"",
        ctaLabel: "View Full Thread",
        ctaHref: "./my-support-requests.html",
        plain:
`[AETHERSPACE EMAIL OUTBOX]
Subject: [AetherSpace] Administrator Response on SUP-0038
Event:   SUPPORT_ADMIN_RESPONSE

Hello Jordan Patel,

AetherSpace Administration replied to SUP-0038:

"Thank you for reporting this. We reproduced the drawer focus blur on 375px viewports and queued a fix for review."

View thread: /support/my-requests/`
      },
      resolved: {
        to: "jordan.patel@demo.local",
        from: "AetherSpace <configured-sender-via-env>",
        eventType: "SUPPORT_REQUEST_RESOLVED (Mandatory Transactional)",
        subject: "[AetherSpace] Resolved: SUP-0031 — Internal Engineering Docs Access",
        badgeClass: "em-emerald",
        badgeLabel: "Request Resolved",
        heading: "Your Support Request Has Been Resolved",
        intro: "Hello Jordan Patel, AetherSpace Administration marked your support request as Resolved with the summary below.",
        rows: [
          ["Request ID", "SUP-0031"],
          ["Category", "Workspace & Access Assistance"],
          ["Final Status", "Resolved"],
          ["Resolution Summary", "Internal Docs access approved for account 41820C."]
        ],
        quote: "If your issue persists or reoccurs, please submit a new request referencing SUP-0031 via /contact/.",
        ctaLabel: "View Resolution in Portal",
        ctaHref: "./my-support-requests.html",
        plain:
`[AETHERSPACE EMAIL OUTBOX]
Subject: [AetherSpace] Resolved: SUP-0031 — Internal Engineering Docs Access
Event:   SUPPORT_REQUEST_RESOLVED

Hello Jordan Patel,

Request SUP-0031 has been marked Resolved:
Resolution Summary: Internal Docs access approved for account 41820C.

View portal: /support/my-requests/`
      }
    };

    let currentTplKey = "confirmation";
    let isDarkClient = false;
    let viewFormat = "html";

    const renderEmailPreview = () => {
      const d = emailData[currentTplKey];
      if (!d) return;

      document.getElementById("em-meta-to").textContent = d.to;
      document.getElementById("em-meta-from").textContent = d.from;
      document.getElementById("em-meta-event").textContent = d.eventType;
      document.getElementById("em-meta-subject").textContent = d.subject;

      const badge = document.getElementById("em-card-badge");
      badge.textContent = d.badgeLabel;
      badge.className = `em-badge ${d.badgeClass}`;
      document.getElementById("em-card-heading").textContent = d.heading;
      document.getElementById("em-card-intro").textContent = d.intro;

      document.getElementById("em-card-rows").innerHTML = d.rows
        .map(([k, v]) => `<tr><td class="em-meta-key">${k}</td><td class="em-meta-val">${v}</td></tr>`)
        .join("");

      document.getElementById("em-card-quote").textContent = d.quote;
      const ctaBtn = document.getElementById("em-card-cta");
      ctaBtn.textContent = d.ctaLabel;
      ctaBtn.setAttribute("href", d.ctaHref);

      const viewport = document.getElementById("email-html-viewport");
      const plainBox = document.getElementById("email-plain-box");
      plainBox.textContent = d.plain;

      viewport.classList.toggle("is-dark-client", isDarkClient);
      viewport.style.display = viewFormat === "html" ? "block" : "none";
      plainBox.style.display = viewFormat === "text" ? "block" : "none";
    };

    emailNavBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        currentTplKey = btn.getAttribute("data-email-template");
        emailNavBtns.forEach((b) => b.classList.toggle("is-active", b === btn));
        renderEmailPreview();
      });
    });

    document.querySelectorAll("[data-email-client-theme]").forEach((btn) => {
      btn.addEventListener("click", () => {
        isDarkClient = btn.getAttribute("data-email-client-theme") === "dark";
        document.querySelectorAll("[data-email-client-theme]").forEach((b) => b.classList.toggle("is-active", b === btn));
        renderEmailPreview();
      });
    });

    document.querySelectorAll("[data-email-format]").forEach((btn) => {
      btn.addEventListener("click", () => {
        viewFormat = btn.getAttribute("data-email-format");
        document.querySelectorAll("[data-email-format]").forEach((b) => b.classList.toggle("is-active", b === btn));
        renderEmailPreview();
      });
    });

    renderEmailPreview();
  }

  /* ------------------------------------------------------------------------
     10. Navigation Integration Preview (navigation-preview.html)
     ------------------------------------------------------------------------ */
  const drawerBackdrop = document.getElementById("legal-drawer-backdrop");
  const drawerTitle = document.getElementById("legal-drawer-title");
  const drawerBody = document.getElementById("legal-drawer-body");
  const drawerFullLink = document.getElementById("legal-drawer-full-link");
  const drawerCloseBtn = document.getElementById("legal-drawer-close");
  const drawerAckBtn = document.getElementById("legal-drawer-ack");

  const legalDrawerContent = {
    terms: {
      title: "Terms of Service (Draft Preview)",
      href: "terms.html",
      html: `
        <p><span class="pending-inline">[Draft — Internal Team Scope · MIT Software License]</span> Reading inside this drawer preserves everything entered in the registration form.</p>
        <h4>1. Independent Internal Platform</h4>
        <p>AetherSpace is an independently developed internal collaboration platform administered by AetherSpace Administration.</p>
        <h4>2. Account Registration &amp; Approval</h4>
        <p>New accounts receive a unique 5-digit Contributor ID (<code>#####C</code>) and remain in <code>PENDING</code> status until an Administrator approves access.</p>
        <h4>3. MIT Software License vs Hosted Access</h4>
        <p>AetherSpace source code is licensed under the MIT License (Copyright &copy; 2026 Yaswanth Munagoti). The MIT License does <strong>not</strong> grant access to hosted AetherSpace instances, private workspaces, or other users' accounts.</p>
      `
    },
    privacy: {
      title: "Privacy Policy (Draft Preview)",
      href: "privacy.html",
      html: `
        <p><span class="pending-inline">[Draft — Native Support Primary Channel]</span> Reading inside this drawer preserves everything entered in the registration form.</p>
        <h4>1. Account &amp; Contributor Information</h4>
        <p>AetherSpace collects your name, email address, PBKDF2-hashed password, and generated Contributor ID (<code>#####C</code>).</p>
        <h4>2. Workspace &amp; Support Data</h4>
        <p>Structured project records and support tickets (<code>SUP-####</code>) reside in PostgreSQL; attachments stream to isolated Supabase Storage.</p>
        <h4>3. Privacy Contact</h4>
        <p>Privacy questions are submitted through the native <a href="./contact.html" class="inline-link">Contact &amp; Support System</a>.</p>
      `
    }
  };

  let lastTriggerEl = null;
  function closeLegalDrawer() {
    if (!drawerBackdrop) return;
    drawerBackdrop.classList.remove("is-open");
    drawerBackdrop.setAttribute("aria-hidden", "true");
    lastTriggerEl?.focus();
  }

  document.querySelectorAll("[data-legal-drawer]").forEach((trigger) => {
    trigger.addEventListener("click", (e) => {
      const payload = legalDrawerContent[trigger.getAttribute("data-legal-drawer")];
      if (!drawerBackdrop || !payload) return;
      e.preventDefault();
      lastTriggerEl = trigger;
      if (drawerTitle) drawerTitle.textContent = payload.title;
      if (drawerBody) drawerBody.innerHTML = payload.html;
      if (drawerFullLink) drawerFullLink.setAttribute("href", payload.href);
      drawerBackdrop.classList.add("is-open");
      drawerBackdrop.setAttribute("aria-hidden", "false");
      drawerCloseBtn?.focus();
    });
  });

  drawerBackdrop?.addEventListener("click", (e) => {
    if (e.target === drawerBackdrop) closeLegalDrawer();
  });
  drawerCloseBtn?.addEventListener("click", closeLegalDrawer);
  drawerAckBtn?.addEventListener("click", closeLegalDrawer);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && drawerBackdrop?.classList.contains("is-open")) closeLegalDrawer();
  });

  const regPreviewForm = document.getElementById("reg-preview-form");
  const regStatusNote = document.getElementById("reg-preserve-status");
  if (regPreviewForm && regStatusNote) {
    const updatePreserveCount = () => {
      const nameVal = document.getElementById("reg-mock-name")?.value.trim();
      const emailVal = document.getElementById("reg-mock-email")?.value.trim();
      if (nameVal || emailVal) {
        regStatusNote.textContent = `Draft state active (${[nameVal, emailVal].filter(Boolean).join(" · ")}) — preserved while opening Terms/Privacy.`;
      }
    };
    regPreviewForm.querySelectorAll("input").forEach((inp) => inp.addEventListener("input", updatePreserveCount));
    regPreviewForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const checked = document.getElementById("reg-mock-agree")?.checked;
      regStatusNote.textContent = checked
        ? "Simulated validation passed: consent checked, inputs preserved (no backend call)."
        : "Please check the Terms of Service & Privacy Policy agreement box.";
    });
  }

  const errorStateData = {
    "404": { code: "404", cls: "", headline: "Page Not Found", desc: "The task, bug, or workspace you are looking for does not exist or has been moved." },
    "403": { code: "403", cls: "is-amber", headline: "Access Restricted", desc: "You do not have the required permissions to view this workspace or resource." },
    "500": { code: "500", cls: "is-rose", headline: "Internal Server Error", desc: "Something unexpected happened while loading this view. Reference Error ID: ERR-500-DEMO." }
  };

  document.querySelectorAll("[data-error-state]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const data = errorStateData[btn.getAttribute("data-error-state")];
      if (!data) return;
      document.querySelectorAll("[data-error-state]").forEach((b) => b.classList.toggle("is-active", b === btn));
      const codeEl = document.getElementById("mock-error-code");
      const headEl = document.getElementById("mock-error-headline");
      const descEl = document.getElementById("mock-error-desc");
      if (codeEl) {
        codeEl.textContent = data.code;
        codeEl.className = `error-code ${data.cls}`.trim();
      }
      if (headEl) headEl.textContent = data.headline;
      if (descEl) descEl.textContent = data.desc;
    });
  });
})();
