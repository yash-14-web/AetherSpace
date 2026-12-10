/* ==========================================================================
   AetherSpace — Public Pages Interactions (/privacy/, /terms/, /contact/)
   Pure Vanilla JS · Zero External Dependencies
   ========================================================================== */

(function () {
  "use strict";

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  // 1. Sticky Header & Mobile Drawer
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

  // 2. Back-to-Top Floating Button
  const backToTopBtn = document.getElementById("back-to-top");
  if (backToTopBtn) {
    const syncTopBtn = () => backToTopBtn.classList.toggle("is-visible", window.scrollY > 420);
    window.addEventListener("scroll", syncTopBtn, { passive: true });
    syncTopBtn();
    backToTopBtn.addEventListener("click", () => {
      window.scrollTo({ top: 0, behavior: reducedMotion ? "auto" : "smooth" });
    });
  }

  // 3. Sticky Legal TOC & Active Section Highlighting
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

  // 4. Contact Support Channel Quick-Select & FAQ Accordion
  const catSelect = document.getElementById("id_category");
  const subjectInput = document.getElementById("id_subject");
  const nameInput = document.getElementById("id_full_name");

  document.querySelectorAll("[data-select-category]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const category = btn.getAttribute("data-select-category");
      const formTarget = document.getElementById("enquiry-form");
      if (catSelect && category) {
        catSelect.value = category;
      }
      if (formTarget) {
        formTarget.scrollIntoView({ behavior: reducedMotion ? "auto" : "smooth", block: "start" });
        window.setTimeout(() => {
          if (nameInput && !nameInput.readOnly) nameInput.focus({ preventScroll: true });
          else subjectInput?.focus({ preventScroll: true });
        }, reducedMotion ? 0 : 250);
      }
    });
  });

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
})();
