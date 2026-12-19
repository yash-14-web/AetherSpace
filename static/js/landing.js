/* ==========================================================================
   AetherSpace Landing Page Prototype — Three.js 3D WebGL World & Interactive UI
   Approved Option A: Three.js (MIT License) with non-WebGL Canvas fallback
   ========================================================================== */

(function () {
  "use strict";

  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ------------------------------------------------------------------------
     0. Three.js 3D WebGL Spatial World (#three-bg-canvas)
     ------------------------------------------------------------------------ */
  function initThreeWorld() {
    const canvas = document.getElementById("three-bg-canvas");
    if (!canvas || typeof window.THREE === "undefined") return false;

    try {
      const THREE = window.THREE;
      const renderer = new THREE.WebGLRenderer({
        canvas,
        alpha: true,
        antialias: true,
        powerPreference: "high-performance"
      });
      renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
      renderer.setSize(window.innerWidth, window.innerHeight, false);

      const scene = new THREE.Scene();
      scene.fog = new THREE.FogExp2(0x02050d, 0.006);

      const camera = new THREE.PerspectiveCamera(
        58,
        window.innerWidth / Math.max(1, window.innerHeight),
        0.1,
        280
      );
      camera.position.set(0, 0, 38);

      // 1. Lower 3D Horizon Wave Mesh + Glowing Cyan/Blue Vertex Dots
      const cols = 48;
      const rows = 28;
      const waveGeo = new THREE.PlaneGeometry(116, 70, cols, rows);
      waveGeo.rotateX(-Math.PI / 2.25);

      const wavePos = waveGeo.attributes.position;
      const baseHeights = new Float32Array(wavePos.count);
      const waveColors = new Float32Array(wavePos.count * 3);
      for (let i = 0; i < wavePos.count; i++) {
        baseHeights[i] = wavePos.getY(i);
        const t = (i % (cols + 1)) / cols;
        waveColors[i * 3] = 0.14 + t * 0.06;
        waveColors[i * 3 + 1] = 0.48 + t * 0.44;
        waveColors[i * 3 + 2] = 0.98;
      }
      waveGeo.setAttribute("color", new THREE.BufferAttribute(waveColors, 3));

      const wireMat = new THREE.MeshBasicMaterial({
        color: 0x2563eb,
        wireframe: true,
        transparent: true,
        opacity: 0.36
      });
      const waveMesh = new THREE.Mesh(waveGeo, wireMat);
      waveMesh.position.set(0, -13.5, -14);
      scene.add(waveMesh);

      const pointMat = new THREE.PointsMaterial({
        size: 0.36,
        vertexColors: true,
        transparent: true,
        opacity: 0.95,
        blending: THREE.AdditiveBlending
      });
      const wavePoints = new THREE.Points(waveGeo, pointMat);
      wavePoints.position.copy(waveMesh.position);
      scene.add(wavePoints);

      // Upper canopy mirrored 3D wireframe wave so upper & mid screen always show depth
      const upperWaveMesh = new THREE.Mesh(
        waveGeo,
        new THREE.MeshBasicMaterial({
          color: 0x1d4ed8,
          wireframe: true,
          transparent: true,
          opacity: 0.18
        })
      );
      upperWaveMesh.rotation.z = Math.PI;
      upperWaveMesh.position.set(0, 17, -22);
      scene.add(upperWaveMesh);

      // 2. Central-Right 3D Orbital Gyroscope (Echoes AetherSpace Orbital Emblem)
      const orbitalGroup = new THREE.Group();
      orbitalGroup.position.set(15, 2.5, -18);

      const coreGeo = new THREE.IcosahedronGeometry(7.2, 1);
      const coreWire = new THREE.Mesh(
        coreGeo,
        new THREE.MeshBasicMaterial({
          color: 0x38bdf8,
          wireframe: true,
          transparent: true,
          opacity: 0.34
        })
      );
      orbitalGroup.add(coreWire);

      const ring1 = new THREE.Mesh(
        new THREE.TorusGeometry(10.8, 0.09, 12, 100),
        new THREE.MeshBasicMaterial({
          color: 0x3b82f6,
          transparent: true,
          opacity: 0.65
        })
      );
      ring1.rotation.set(Math.PI / 2.8, 0.35, 0);
      orbitalGroup.add(ring1);

      const ring2 = new THREE.Mesh(
        new THREE.TorusGeometry(14.2, 0.06, 12, 100),
        new THREE.MeshBasicMaterial({
          color: 0x22d3ee,
          transparent: true,
          opacity: 0.48
        })
      );
      ring2.rotation.set(-Math.PI / 3.4, -0.4, 0.2);
      orbitalGroup.add(ring2);

      const satSphere = new THREE.Mesh(
        new THREE.SphereGeometry(0.55, 16, 16),
        new THREE.MeshBasicMaterial({ color: 0x22d3ee })
      );
      orbitalGroup.add(satSphere);
      scene.add(orbitalGroup);

      // Secondary counter-balance 3D octahedron on left
      const leftCore = new THREE.Mesh(
        new THREE.OctahedronGeometry(5.6, 1),
        new THREE.MeshBasicMaterial({
          color: 0x6366f1,
          wireframe: true,
          transparent: true,
          opacity: 0.28
        })
      );
      leftCore.position.set(-18, 1.5, -20);
      scene.add(leftCore);

      // 3. Full-Viewport 3D Depth Starfield (950 particles across entire Y span)
      const starCount = 950;
      const starGeo = new THREE.BufferGeometry();
      const starPos = new Float32Array(starCount * 3);
      for (let i = 0; i < starCount; i++) {
        starPos[i * 3] = (Math.random() - 0.5) * 140;
        starPos[i * 3 + 1] = (Math.random() - 0.5) * 84;
        starPos[i * 3 + 2] = (Math.random() - 0.5) * 100 - 15;
      }
      starGeo.setAttribute("position", new THREE.BufferAttribute(starPos, 3));
      const stars = new THREE.Points(
        starGeo,
        new THREE.PointsMaterial({
          color: 0x7dd3fc,
          size: 0.28,
          transparent: true,
          opacity: 0.8,
          blending: THREE.AdditiveBlending
        })
      );
      scene.add(stars);

      let mouseX = 0;
      let mouseY = 0;
      let targetX = 0;
      let targetY = 0;

      if (!reducedMotion) {
        window.addEventListener(
          "mousemove",
          (e) => {
            targetX = (e.clientX / Math.max(1, window.innerWidth) - 0.5) * 6.5;
            targetY = (e.clientY / Math.max(1, window.innerHeight) - 0.5) * 3.8;
          },
          { passive: true }
        );
      }

      window.addEventListener(
        "resize",
        () => {
          camera.aspect = window.innerWidth / Math.max(1, window.innerHeight);
          camera.updateProjectionMatrix();
          renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 1.5));
          renderer.setSize(window.innerWidth, window.innerHeight, false);
        },
        { passive: true }
      );

      let elapsed = 0;
      function animate() {
        elapsed += 0.016;
        const scrollMax = Math.max(1, document.body.scrollHeight - window.innerHeight);
        const scrollRatio = Math.min(1, window.scrollY / scrollMax);

        mouseX += (targetX - mouseX) * 0.06;
        mouseY += (targetY - mouseY) * 0.06;

        for (let i = 0; i < wavePos.count; i++) {
          const x = wavePos.getX(i);
          const z = wavePos.getZ(i);
          const wave =
            Math.sin(x * 0.12 + elapsed * 1.15) * 1.55 +
            Math.cos(z * 0.16 + elapsed * 0.9) * 1.25;
          wavePos.setY(i, baseHeights[i] + wave);
        }
        wavePos.needsUpdate = true;

        // Keep 3D elements visible throughout full-page scroll via cyclic camera orbit
        coreWire.rotation.y = elapsed * 0.2 + scrollRatio * Math.PI * 2;
        coreWire.rotation.x = elapsed * 0.11;
        ring1.rotation.z = elapsed * 0.28;
        ring2.rotation.z = -elapsed * 0.2;
        satSphere.position.set(
          Math.cos(elapsed * 0.75) * 10.8,
          Math.sin(elapsed * 0.75) * 4.0,
          Math.sin(elapsed * 0.75) * 9.8
        );
        orbitalGroup.position.x = 15 - Math.sin(scrollRatio * Math.PI) * 28;
        orbitalGroup.position.y = 2.5 + Math.cos(scrollRatio * Math.PI * 2) * 3.5;

        leftCore.rotation.y = -elapsed * 0.17 - scrollRatio * Math.PI;
        leftCore.rotation.z = elapsed * 0.1;
        leftCore.position.x = -18 + Math.sin(scrollRatio * Math.PI) * 26;

        stars.rotation.y = elapsed * 0.025 + scrollRatio * 0.6;
        stars.rotation.x = scrollRatio * 0.25;

        camera.position.x = mouseX;
        camera.position.y = -mouseY + Math.sin(scrollRatio * Math.PI) * 1.6;
        camera.position.z = 38 - Math.sin(scrollRatio * Math.PI) * 6;
        camera.lookAt(0, 0, -16);

        renderer.render(scene, camera);

        if (!reducedMotion) {
          window.requestAnimationFrame(animate);
        }
      }

      animate();
      return true;
    } catch (err) {
      return false;
    }
  }

  // Fallback 2D canvas if WebGL/Three.js unavailable
  function initFallbackCanvas() {
    const canvas = document.getElementById("three-bg-canvas");
    if (!canvas || !canvas.getContext) return;
    const ctx = canvas.getContext("2d");
    const resize = () => {
      canvas.width = window.innerWidth;
      canvas.height = window.innerHeight;
    };
    resize();
    window.addEventListener("resize", resize, { passive: true });
    let t = 0;
    function draw() {
      ctx.clearRect(0, 0, canvas.width, canvas.height);
      const grad = ctx.createRadialGradient(
        canvas.width * 0.72,
        canvas.height * 0.26,
        30,
        canvas.width * 0.5,
        canvas.height * 0.4,
        canvas.width * 0.65
      );
      grad.addColorStop(0, "rgba(37, 99, 235, 0.28)");
      grad.addColorStop(0.5, "rgba(6, 182, 212, 0.12)");
      grad.addColorStop(1, "rgba(4, 8, 20, 0)");
      ctx.fillStyle = grad;
      ctx.fillRect(0, 0, canvas.width, canvas.height);

      // Simple horizon grid lines
      ctx.strokeStyle = "rgba(56, 189, 248, 0.16)";
      ctx.lineWidth = 1;
      for (let i = 0; i < 14; i++) {
        const y = canvas.height * 0.58 + i * 28;
        ctx.beginPath();
        for (let x = 0; x <= canvas.width; x += 40) {
          const offset = Math.sin(x * 0.008 + t + i * 0.4) * 10;
          if (x === 0) ctx.moveTo(x, y + offset);
          else ctx.lineTo(x, y + offset);
        }
        ctx.stroke();
      }
      if (!reducedMotion) {
        t += 0.02;
        window.requestAnimationFrame(draw);
      }
    }
    draw();
  }

  if (!initThreeWorld()) {
    initFallbackCanvas();
  }

  /* ------------------------------------------------------------------------
     Utility: Prototype Toast Notification
     ------------------------------------------------------------------------ */
  const toastEl = document.getElementById("proto-toast");
  let toastTimer = null;

  function showToast(message) {
    if (!toastEl) return;
    toastEl.textContent = message;
    toastEl.classList.add("is-visible");
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => {
      toastEl.classList.remove("is-visible");
    }, 3600);
  }

  document.querySelectorAll("[data-proposed]").forEach((link) => {
    link.addEventListener("click", (e) => {
      e.preventDefault();
      showToast(`${link.getAttribute("data-proposed")} — coming soon.`);
    });
  });

  /* ------------------------------------------------------------------------
     Sticky Header & Mobile Drawer
     ------------------------------------------------------------------------ */

  const header = document.getElementById("site-header");
  function syncScrollHeader() {
    if (!header) return;
    header.classList.toggle("is-scrolled", window.scrollY > 24);
  }
  window.addEventListener("scroll", syncScrollHeader, { passive: true });
  syncScrollHeader();

  const mobileBtn = document.getElementById("mobile-menu-btn");
  const mobileDrawer = document.getElementById("mobile-drawer");
  if (mobileBtn && mobileDrawer) {
    function setDrawer(open) {
      mobileDrawer.classList.toggle("is-open", open);
      mobileBtn.setAttribute("aria-expanded", String(open));
      mobileDrawer.setAttribute("aria-hidden", String(!open));
    }

    mobileBtn.addEventListener("click", () => {
      setDrawer(!mobileDrawer.classList.contains("is-open"));
    });

    mobileDrawer.querySelectorAll("a").forEach((a) => {
      a.addEventListener("click", () => setDrawer(false));
    });

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && mobileDrawer.classList.contains("is-open")) {
        setDrawer(false);
        mobileBtn.focus();
      }
    });
  }

  /* ------------------------------------------------------------------------
     Active Nav Indicator & Scroll Reveals
     ------------------------------------------------------------------------ */
  const navLinks = Array.from(document.querySelectorAll("#desktop-nav .nav-link[data-section]"));
  const trackedSections = navLinks
    .map((link) => document.getElementById(link.getAttribute("data-section")))
    .filter(Boolean);

  if ("IntersectionObserver" in window && trackedSections.length) {
    const navObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            const id = entry.target.id;
            navLinks.forEach((l) => {
              l.classList.toggle("is-active", l.getAttribute("data-section") === id);
            });
          }
        });
      },
      { rootMargin: "-30% 0px -54% 0px", threshold: 0.05 }
    );
    trackedSections.forEach((sec) => navObserver.observe(sec));
  }

  const reveals = document.querySelectorAll(".reveal");
  if (reducedMotion || !("IntersectionObserver" in window)) {
    reveals.forEach((el) => el.classList.add("is-visible"));
  } else {
    const revealObserver = new IntersectionObserver(
      (entries, obs) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add("is-visible");
            obs.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.1, rootMargin: "0px 0px -28px 0px" }
    );
    reveals.forEach((el) => revealObserver.observe(el));
  }

  /* ------------------------------------------------------------------------
     3D Hero Stage: Spring-Lerped Cursor Tilt & Mode Switching
     ------------------------------------------------------------------------ */
  const heroScene = document.getElementById("hero-3d-scene");
  const floatLayers = heroScene ? Array.from(heroScene.querySelectorAll(".floating-layer")) : [];

  if (heroScene && !reducedMotion) {
    let targetX = 0;
    let targetY = 0;
    let currentX = 0;
    let currentY = 0;
    let rafId = null;

    function animateTilt() {
      currentX += (targetX - currentX) * 0.12;
      currentY += (targetY - currentY) * 0.12;

      if (window.innerWidth > 860) {
        heroScene.style.transform = `rotateX(${currentX.toFixed(2)}deg) rotateY(${currentY.toFixed(2)}deg)`;
        floatLayers.forEach((layer) => {
          const depth = parseFloat(layer.getAttribute("data-depth") || "1");
          const px = (currentY * depth * 1.3).toFixed(1);
          const py = (-currentX * depth * 1.3).toFixed(1);
          const baseZ = layer.id === "float-review" ? 64 : 56;
          layer.style.transform = `translate3d(${px}px, ${py}px, ${baseZ}px)`;
        });
      } else {
        heroScene.style.transform = "";
      }

      if (Math.abs(targetX - currentX) > 0.01 || Math.abs(targetY - currentY) > 0.01) {
        rafId = window.requestAnimationFrame(animateTilt);
      } else {
        rafId = null;
      }
    }

    heroScene.addEventListener("mousemove", (e) => {
      if (window.innerWidth <= 860) return;
      const rect = heroScene.getBoundingClientRect();
      const nx = (e.clientX - rect.left) / rect.width - 0.5;
      const ny = (e.clientY - rect.top) / rect.height - 0.5;
      targetX = -ny * 7.5;
      targetY = nx * 8.5;
      if (!rafId) rafId = window.requestAnimationFrame(animateTilt);
    });

    heroScene.addEventListener("mouseleave", () => {
      targetX = 0;
      targetY = 0;
      if (!rafId) rafId = window.requestAnimationFrame(animateTilt);
    });
  }

  const heroModeConfig = {
    overview: {
      title: "Sprint 04 — Platform Reliability & Delivery",
      sub: "Unified telemetry across tasks, defects, PR reviews, and contributor velocity.",
      pill: "Active Cycle",
      badge: "Workspace Isolated",
      focusLayer: null
    },
    delivery: {
      title: "Engineering Delivery — #619347 & CR-746685",
      sub: "Track subtasks, run the live timer, and advance linked GitHub Pull Request gates.",
      pill: "Code Review Active",
      badge: "5/5 Quality Gates",
      focusLayer: "float-review"
    },
    collab: {
      title: "Team Sync — #dev-core & Meet Hub Room",
      sub: "Topic channels, search-first Contributor ID DMs, and integrated WebRTC standups.",
      pill: "meet-k7xp-2m9q",
      badge: "Channels Connected",
      focusLayer: "float-collab"
    }
  };

  const heroPanels = {
    overview: document.getElementById("hero-pane-overview"),
    delivery: document.getElementById("hero-pane-delivery"),
    collab: document.getElementById("hero-pane-collab")
  };

  document.querySelectorAll("[data-hero-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const mode = btn.getAttribute("data-hero-mode");
      const cfg = heroModeConfig[mode];
      if (!cfg) return;

      document.querySelectorAll("[data-hero-mode]").forEach((b) => {
        const active = b === btn;
        b.classList.toggle("is-active", active);
        b.setAttribute("aria-selected", String(active));
      });

      // Swap full hero panel content visibly
      Object.keys(heroPanels).forEach((k) => {
        if (heroPanels[k]) heroPanels[k].style.display = k === mode ? "flex" : "none";
      });

      // Sync sidebar active item highlight
      document.querySelectorAll("[data-hero-nav]").forEach((item) => {
        item.classList.toggle("is-active", item.getAttribute("data-hero-nav") === mode);
      });

      const titleEl = document.getElementById("hero-pane-title");
      const subEl = document.getElementById("hero-pane-sub");
      const pillEl = document.getElementById("hero-pane-pill");
      const badgeEl = document.getElementById("hero-chrome-badge");
      if (titleEl) titleEl.textContent = cfg.title;
      if (subEl) subEl.textContent = cfg.sub;
      if (pillEl) pillEl.textContent = cfg.pill;
      if (badgeEl) badgeEl.textContent = cfg.badge;

      floatLayers.forEach((layer) => {
        const spotlight =
          (mode === "delivery" && (layer.id === "float-review" || layer.id === "float-task")) ||
          (mode === "collab" && layer.id === "float-review");
        layer.classList.toggle("is-spotlight", spotlight);
      });
    });
  });

  /* ------------------------------------------------------------------------
     Interactive 3D Workspace Ecosystem Constellation
     ------------------------------------------------------------------------ */
  const ecosystemData = {
    tasks: {
      code: "#619347 · Task Management",
      status: "Implemented & Tested",
      statusClass: "tag-emerald",
      title: "Task Management",
      desc: "Collision-safe 6-digit task IDs anchor engineering work across Kanban boards, mandatory subtask checklists, live time tracking stopwatches, and linked code reviews.",
      rule: "6-digit numeric (######)",
      rbac: "Workspace Admin / Manager / Authorized Contributor",
      connections: ["sprint", "reviews", "bugs", "calendar"]
    },
    sprint: {
      code: "Sprint 04 · Sprint Planning",
      status: "Implemented & Tested",
      statusClass: "tag-emerald",
      title: "Sprint Planning & Backlog",
      desc: "Split-pane command center separating unassigned backlog tasks and bugs from the active sprint commitment, calculating effort truthfully without fake capacity gauges.",
      rule: "Backlog + Active Sprint Scope",
      rbac: "Manager / Admin planning controls",
      connections: ["tasks", "bugs", "calendar"]
    },
    reviews: {
      code: "CR-746685 · Code Review",
      status: "Implemented & Tested",
      statusClass: "tag-emerald",
      title: "Code Reviews",
      desc: "Structured GitHub Pull Request review queue tied directly to parent tasks. Reviewers use verification guidelines and record explicit Approved or Changes Requested decisions.",
      rule: "CR-###### + GitHub PR URL",
      rbac: "Active Workspace Members",
      connections: ["tasks", "bugs", "collab"]
    },
    bugs: {
      code: "B-882316 · Bug Triage",
      status: "Implemented & Tested",
      statusClass: "tag-emerald",
      title: "Bug Management",
      desc: "Four-tier defect severity triage (Sev 1–4) with reproduction steps, environment telemetry, cloud screenshot uploads, and bi-directional task linkage.",
      rule: "B-prefix + 6 digits (B-######)",
      rbac: "Reporter / Assignee edit guard",
      connections: ["tasks", "reviews", "sprint", "collab"]
    },
    collab: {
      code: "#####C · Collaboration & Time",
      status: "Implemented & Tested",
      statusClass: "tag-emerald",
      title: "Team Collaboration, Files & Time",
      desc: "Unifies 5-digit Contributor ID governance (#####C), cloud storage asset folders & versioning, and circular stopwatch labor logs across tasks and defects.",
      rule: "5-digit + C (e.g. 12345C)",
      rbac: "Admin Approval + Tenant Isolation",
      connections: ["tasks", "bugs", "chat", "meet"]
    },
    chat: {
      code: "#dev-core · Team Chat",
      status: "Implemented & Tested",
      statusClass: "tag-emerald",
      title: "Chat & Direct Messages",
      desc: "Topic channels and canonical 1-on-1 direct messages using real-time WebSockets with polling fallback, file attachments, pins, and search-first people filtering.",
      rule: "Search-First Contributor Lookup",
      rbac: "Channel & DM Membership Scoped",
      connections: ["meet", "collab", "tasks"]
    },
    meet: {
      code: "meet-k7xp-2m9q · Meet Hub",
      status: "Implemented · Gated Verification",
      statusClass: "tag-amber",
      title: "Meet Hub Video & Audio",
      desc: "Standup rooms and 1-on-1 chat calling powered by Jitsi / 8×8 JaaS WebRTC rooms with single-tab call ownership. Currently gated under live release verification.",
      rule: "meet-xxxx-xxxx · Call Rooms",
      rbac: "Host Moderation & Privacy Isolation",
      connections: ["chat", "calendar", "collab"]
    },
    calendar: {
      code: "Milestones · Calendar",
      status: "Implemented & Tested",
      statusClass: "tag-emerald",
      title: "Calendar & Scheduling",
      desc: "Month, week, and daily agenda views binding sprint cadences, task deadlines, bug milestones, and meeting invitations with RSVP tracking.",
      rule: "Workspace & Personal Agendas",
      rbac: "Workspace Member RSVP & Scoping",
      connections: ["sprint", "tasks", "meet"]
    }
  };

  const moduleLabels = {
    tasks: "Tasks",
    sprint: "Sprint Planning",
    reviews: "Code Reviews",
    bugs: "Bugs",
    collab: "Team & Files",
    chat: "Chat",
    meet: "Meet Hub",
    calendar: "Calendar"
  };

  const orbitStage = document.getElementById("orbit-stage");
  const orbitNodes = orbitStage ? Array.from(orbitStage.querySelectorAll(".orbit-node")) : [];
  const orbitBeams = orbitStage ? Array.from(orbitStage.querySelectorAll(".orbit-beam")) : [];
  let selectedModule = "tasks";

  if (orbitStage && !reducedMotion) {
    orbitStage.addEventListener("mousemove", (e) => {
      if (orbitStage.classList.contains("is-grid-mode") || window.innerWidth <= 860) {
        orbitStage.style.transform = "";
        return;
      }
      const rect = orbitStage.getBoundingClientRect();
      const nx = (e.clientX - rect.left) / rect.width - 0.5;
      const ny = (e.clientY - rect.top) / rect.height - 0.5;
      orbitStage.style.transform = `rotateX(${(-ny * 5).toFixed(2)}deg) rotateY(${(nx * 6).toFixed(2)}deg)`;
    });
    orbitStage.addEventListener("mouseleave", () => {
      orbitStage.style.transform = "";
    });
  }

  function applyEcosystemHighlight(focusMod) {
    const info = ecosystemData[focusMod];
    if (!info) return;

    orbitNodes.forEach((node) => {
      const mod = node.getAttribute("data-module");
      const isSelected = mod === focusMod;
      const isRelated = info.connections.includes(mod);
      node.classList.toggle("is-selected", isSelected);
      node.classList.toggle("is-related", !isSelected && isRelated);
      node.classList.toggle("is-dimmed", !isSelected && !isRelated);
      node.setAttribute("aria-selected", String(mod === selectedModule));
    });

    orbitBeams.forEach((beam) => {
      const tokens = (beam.getAttribute("data-edge") || "").split(/\s+/);
      const isMatch = tokens[0] === focusMod || (tokens.length === 2 && tokens.includes(focusMod));
      beam.classList.toggle("is-highlighted", isMatch);
      beam.classList.toggle("is-dimmed", !isMatch);
    });
  }

  function renderInspector(mod) {
    const info = ecosystemData[mod];
    if (!info) return;

    const codeEl = document.getElementById("ins-code");
    const statusEl = document.getElementById("ins-status");
    const titleEl = document.getElementById("ins-title");
    const descEl = document.getElementById("ins-desc");
    const ruleEl = document.getElementById("ins-rule");
    const rbacEl = document.getElementById("ins-rbac");
    const connsEl = document.getElementById("ins-connections");

    if (codeEl) codeEl.textContent = info.code;
    if (statusEl) {
      statusEl.textContent = info.status;
      statusEl.className = `badge-tag ${info.statusClass}`;
    }
    if (titleEl) titleEl.textContent = info.title;
    if (descEl) descEl.textContent = info.desc;
    if (ruleEl) ruleEl.textContent = info.rule;
    if (rbacEl) rbacEl.textContent = info.rbac;

    if (connsEl) {
      connsEl.innerHTML = "";
      info.connections.forEach((targetMod) => {
        const chip = document.createElement("button");
        chip.type = "button";
        chip.className = "connected-chip";
        chip.textContent = moduleLabels[targetMod] || targetMod;
        chip.addEventListener("click", () => {
          selectedModule = targetMod;
          renderInspector(targetMod);
          applyEcosystemHighlight(targetMod);
        });
        connsEl.appendChild(chip);
      });
    }
  }

  orbitNodes.forEach((node) => {
    const mod = node.getAttribute("data-module");
    node.addEventListener("mouseenter", () => applyEcosystemHighlight(mod));
    node.addEventListener("focus", () => applyEcosystemHighlight(mod));
    node.addEventListener("mouseleave", () => applyEcosystemHighlight(selectedModule));
    node.addEventListener("click", () => {
      selectedModule = mod;
      renderInspector(mod);
      applyEcosystemHighlight(mod);
    });
  });

  if (orbitNodes.length) {
    renderInspector(selectedModule);
    applyEcosystemHighlight(selectedModule);
  }

  const toggleOrbitBtn = document.getElementById("toggle-orbit-mode");
  const orbitModeLabel = document.getElementById("orbit-mode-label");
  if (toggleOrbitBtn && orbitStage && orbitModeLabel) {
    toggleOrbitBtn.addEventListener("click", () => {
      const gridOn = orbitStage.classList.toggle("is-grid-mode");
      toggleOrbitBtn.setAttribute("aria-pressed", String(gridOn));
      orbitModeLabel.textContent = gridOn ? "Switch to 3D Orbit" : "Switch to Accessible Grid";
      orbitStage.style.transform = "";
    });
  }

  /* ------------------------------------------------------------------------
     Chapters 01-06 Interactive Controls
     ------------------------------------------------------------------------ */
  // Ch 01: Dashboards
  const dashMaster = document.getElementById("dash-panel-master");
  const dashWorkspace = document.getElementById("dash-panel-workspace");
  const dashRoute = document.getElementById("dash-route-label");
  document.querySelectorAll("[data-dash-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const view = btn.getAttribute("data-dash-view");
      document.querySelectorAll("[data-dash-view]").forEach((b) => b.classList.toggle("is-active", b === btn));
      if (dashMaster && dashWorkspace) {
        dashMaster.style.display = view === "master" ? "grid" : "none";
        dashWorkspace.style.display = view === "workspace" ? "grid" : "none";
      }
      if (dashRoute) dashRoute.textContent = view === "master" ? "Executive Portfolio" : "Sprint Cockpit";
    });
  });

  // Ch 02: Kanban & Real UI Capture
  const kanbanContainer = document.getElementById("kanban-mini");
  const kanbanColumns = [
    { key: "TODO", label: "TO DO" },
    { key: "IN_PROGRESS", label: "IN PROGRESS" },
    { key: "CODE_REVIEW", label: "CODE REVIEW" },
    { key: "DONE", label: "DONE" }
  ];
  const sprintTasks = [
    { code: "#619347", title: "Call tab ownership guard", tag: "High", tagClass: "tag-amber", status: "IN_PROGRESS" },
    { code: "#492108", title: "Workspace router guard", tag: "Medium", tagClass: "tag-blue", status: "CODE_REVIEW" },
    { code: "#864420", title: "Markdown subtask checklist", tag: "Low", tagClass: "tag-cyan", status: "TODO" },
    { code: "#234190", title: "Email 24h token binding", tag: "Done", tagClass: "tag-emerald", status: "DONE" }
  ];
  let activeTaskView = "screenshot";

  function renderKanban() {
    if (!kanbanContainer) return;
    kanbanContainer.innerHTML = "";
    kanbanColumns.forEach((col, colIdx) => {
      const colEl = document.createElement("div");
      colEl.className = "kanban-col";
      const items = sprintTasks.filter((t) => t.status === col.key);
      const head = document.createElement("div");
      head.className = "kanban-col-head";
      head.innerHTML = `<span>${col.label}</span><span class="mono">${items.length}</span>`;
      colEl.appendChild(head);

      items.forEach((task) => {
        const card = document.createElement("button");
        card.type = "button";
        card.className = "kanban-card";
        card.title = "Click to advance task stage";
        card.innerHTML = `
          <div style="display:flex;justify-content:space-between;align-items:center;gap:6px;">
            <span class="mono" style="font-size:0.65rem;color:#bfdbfe;">${task.code}</span>
            <span class="badge-tag ${task.tagClass}">${task.tag}</span>
          </div>
          <div class="kanban-card-title">${task.title}</div>
          <div class="kanban-card-foot">Advance stage &rarr;</div>
        `;
        card.addEventListener("click", () => {
          task.status = kanbanColumns[(colIdx + 1) % kanbanColumns.length].key;
          renderKanban();
        });
        colEl.appendChild(card);
      });
      kanbanContainer.appendChild(colEl);
    });
    const doneCount = sprintTasks.filter((t) => t.status === "DONE").length;
    const counterEl = document.getElementById("sprint-counter");
    if (counterEl && activeTaskView === "board") {
      counterEl.textContent = `${doneCount} / ${sprintTasks.length} Done · Click card to advance`;
    }
  }
  renderKanban();

  const taskBoardPanel = document.getElementById("task-board-panel");
  const taskShotPanel = document.getElementById("task-screenshot-panel");
  document.querySelectorAll("[data-task-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeTaskView = btn.getAttribute("data-task-view");
      document.querySelectorAll("[data-task-view]").forEach((b) => b.classList.toggle("is-active", b === btn));
      if (taskBoardPanel && taskShotPanel) {
        taskBoardPanel.style.display = activeTaskView === "board" ? "block" : "none";
        taskShotPanel.style.display = activeTaskView === "screenshot" ? "block" : "none";
      }
      const counterEl = document.getElementById("sprint-counter");
      if (counterEl) {
        if (activeTaskView === "screenshot") {
          counterEl.textContent = "#619347 · Product UI Capture";
        } else {
          const doneCount = sprintTasks.filter((t) => t.status === "DONE").length;
          counterEl.textContent = `${doneCount} / ${sprintTasks.length} Done · Click card to advance`;
        }
      }
    });
  });

  // Ch 03: Bug Severity Filter
  const bugItems = Array.from(document.querySelectorAll("#bug-list-container .bug-item"));
  document.querySelectorAll("[data-bug-sev]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sev = btn.getAttribute("data-bug-sev");
      document.querySelectorAll("[data-bug-sev]").forEach((b) => b.classList.toggle("is-active", b === btn));
      bugItems.forEach((item) => {
        item.style.display = sev === "ALL" || item.getAttribute("data-sev") === sev ? "grid" : "none";
      });
    });
  });

  // Ch 04: Code Review Verification Gates
  const gateButtons = Array.from(document.querySelectorAll("#gates-list [data-gate]"));
  const gatesCounter = document.getElementById("gates-counter");
  const crLifecycle = document.getElementById("cr-lifecycle-label");
  gateButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const checked = btn.classList.toggle("is-checked");
      const box = btn.querySelector(".gate-box");
      if (box) box.innerHTML = checked ? "&#10003;" : "";
      const totalChecked = gateButtons.filter((g) => g.classList.contains("is-checked")).length;
      if (gatesCounter) gatesCounter.textContent = `${totalChecked} / ${gateButtons.length} Verified`;
    });
  });
  const approveBtn = document.getElementById("cr-approve-btn");
  const changesBtn = document.getElementById("cr-changes-btn");
  if (approveBtn && crLifecycle) {
    approveBtn.addEventListener("click", () => {
      crLifecycle.textContent = "APPROVED";
      crLifecycle.style.color = "#a7f3d0";
    });
  }
  if (changesBtn && crLifecycle) {
    changesBtn.addEventListener("click", () => {
      crLifecycle.textContent = "CHANGES_REQUESTED";
      crLifecycle.style.color = "#fde68a";
    });
  }

  // Ch 05: Unified Chat & Meet Hub Switcher
  const chatPanel = document.getElementById("comms-chat-panel");
  const meetPanel = document.getElementById("comms-meet-panel");
  const commsBadge = document.getElementById("comms-status-badge");
  function setCommsView(mode) {
    document.querySelectorAll("[data-comms-view]").forEach((b) => b.classList.toggle("is-active", b.getAttribute("data-comms-view") === mode));
    if (chatPanel && meetPanel) {
      chatPanel.style.display = mode === "chat" ? "flex" : "none";
      meetPanel.style.display = mode === "meet" ? "flex" : "none";
    }
    if (commsBadge) {
      commsBadge.textContent = mode === "chat" ? "WebSocket + Fallback" : "Jitsi / 8x8 JaaS";
      commsBadge.className = `badge-tag ${mode === "chat" ? "tag-emerald" : "tag-cyan"}`;
    }
  }
  document.querySelectorAll("[data-comms-view]").forEach((btn) => {
    btn.addEventListener("click", () => setCommsView(btn.getAttribute("data-comms-view")));
  });
  document.querySelectorAll("[data-comms-jump]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-comms-jump]").forEach((b) => b.classList.toggle("is-active", b === btn));
      setCommsView(btn.getAttribute("data-comms-jump"));
    });
  });

  // Ch 06: Operations Tabs (Time / Calendar / Files / RBAC)
  const opsPanels = {
    time: document.getElementById("ops-panel-time"),
    calendar: document.getElementById("ops-panel-calendar"),
    files: document.getElementById("ops-panel-files"),
    rbac: document.getElementById("ops-panel-rbac")
  };
  const opsBadges = {
    time: "Circular Stopwatch",
    calendar: "Unified Agendas",
    files: "Isolated Storage",
    rbac: "Server-Enforced Roles"
  };
  const opsBadgeEl = document.getElementById("ops-badge");
  if (opsBadgeEl) opsBadgeEl.textContent = opsBadges.time;

  document.querySelectorAll("[data-ops-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const view = btn.getAttribute("data-ops-view");
      document.querySelectorAll("[data-ops-view]").forEach((b) => b.classList.toggle("is-active", b === btn));
      Object.keys(opsPanels).forEach((k) => {
        if (opsPanels[k]) opsPanels[k].style.display = k === view ? "block" : "none";
      });
      if (opsBadgeEl) opsBadgeEl.textContent = opsBadges[view] || "";
    });
  });

  // Live Interactive Time Tracking Cockpit Controls (Ch 06)
  let ttSeconds = 5058; // 01:24:18
  let ttRunning = !reducedMotion;
  const ttClockEl = document.getElementById("tt-clock");
  const ttToggleBtn = document.getElementById("tt-toggle-btn");
  const ttResetBtn = document.getElementById("tt-reset-btn");
  const ttStatusPill = document.getElementById("tt-status-pill");
  const ttRingArc = document.getElementById("tt-ring-arc");

  function renderTimeTracker() {
    const h = String(Math.floor(ttSeconds / 3600)).padStart(2, "0");
    const m = String(Math.floor((ttSeconds % 3600) / 60)).padStart(2, "0");
    const s = String(ttSeconds % 60).padStart(2, "0");
    if (ttClockEl) ttClockEl.textContent = `${h}:${m}:${s}`;
    if (ttRingArc) {
      const progress = (ttSeconds % 60) / 60;
      ttRingArc.style.strokeDashoffset = String((326.7 * (1 - progress)).toFixed(1));
    }
    if (ttToggleBtn) ttToggleBtn.textContent = ttRunning ? "Pause Timer" : "Start Timer";
    if (ttStatusPill) {
      ttStatusPill.textContent = ttRunning ? "Running Live" : "Paused";
      ttStatusPill.className = `badge-tag ${ttRunning ? "tag-emerald" : "tag-amber"}`;
    }
  }

  if (ttClockEl) {
    renderTimeTracker();
    window.setInterval(() => {
      if (ttRunning) {
        ttSeconds += 1;
        renderTimeTracker();
      }
    }, 1000);
  }

  if (ttToggleBtn) {
    ttToggleBtn.addEventListener("click", () => {
      ttRunning = !ttRunning;
      renderTimeTracker();
    });
  }

  if (ttResetBtn) {
    ttResetBtn.addEventListener("click", () => {
      ttSeconds = 0;
      ttRunning = true;
      renderTimeTracker();
    });
  }

  const ttItemEl = document.getElementById("tt-selected-item");
  const ttCatEl = document.getElementById("tt-selected-cat");
  document.querySelectorAll("[data-tt-item]").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-tt-item]").forEach((b) => b.classList.toggle("is-active", b === btn));
      if (ttItemEl) ttItemEl.textContent = btn.getAttribute("data-tt-item");
      if (ttCatEl) ttCatEl.textContent = `Category: ${btn.getAttribute("data-tt-cat")}`;
    });
  });

  /* ------------------------------------------------------------------------
     Section 4: Visual 3D Morphing Engineering Lifecycle (#workflow)
     ------------------------------------------------------------------------ */
  const wfStages = [
    {
      badge: "Stage 01 · TO DO",
      actors: "Admin / Manager / Authorized Contributor",
      title: "Collision-Safe Task Intake",
      desc: "Tasks are created with required estimates, assignee scoping, sprint or backlog placement, and verifiable subtask checklists. The system allocates a unique 6-digit ID automatically.",
      visualHtml: `
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="badge-tag tag-blue mono">New Task #619347</span>
          <span class="mono" style="font-size:0.7rem;color:#94a3b8;">Est: 6.0h</span>
        </div>
        <div style="padding:10px 0;border-bottom:1px solid rgba(148,163,184,0.22);font-weight:700;font-size:0.9rem;">
          Implement single-tab call ownership guard
        </div>
        <div style="display:grid;gap:7px;font-size:0.76rem;color:var(--text-secondary);">
          <div style="display:flex;justify-content:space-between;"><span>1. Track active call ID per browser tab</span><span class="mono" style="color:#6ee7b7;">Ready</span></div>
          <div style="display:flex;justify-content:space-between;"><span>2. Ignore navigation on background tabs</span><span class="mono" style="color:#6ee7b7;">Ready</span></div>
        </div>
        <div class="mono" style="font-size:0.68rem;color:#22d3ee;">TaskActivity(CREATED) logged &amp; assignee notified</div>
      `
    },
    {
      badge: "Stage 02 · SPRINT",
      actors: "Workspace Manager / Admin",
      title: "Split Backlog to Active Sprint",
      desc: "Managers review backlog tasks and defects on the left and commit them into the active sprint on the right — summing estimated hours truthfully.",
      visualHtml: `
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="badge-tag tag-cyan mono">Sprint 04 Commitment</span>
          <span class="badge-tag tag-blue">18h Total</span>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;">
          <div style="padding:10px;border-radius:10px;background:rgba(255,255,255,0.03);border:1px dashed rgba(148,163,184,0.25);">
            <div class="mono" style="font-size:0.66rem;color:#94a3b8;">BACKLOG</div>
            <div style="font-size:0.76rem;margin-top:6px;">#864420 &middot; Subtasks</div>
          </div>
          <div style="padding:10px;border-radius:10px;background:rgba(37,99,235,0.18);border:1px solid rgba(56,189,248,0.45);">
            <div class="mono" style="font-size:0.66rem;color:#bae6fd;">SPRINT 04 &rarr;</div>
            <div style="font-size:0.76rem;font-weight:700;margin-top:6px;">#619347 &middot; 6.0h</div>
          </div>
        </div>
        <div class="mono" style="font-size:0.68rem;color:#cbd5e1;">Done items stay locked from backlog regression</div>
      `
    },
    {
      badge: "Stage 03 · IN PROGRESS",
      actors: "Assigned Contributor",
      title: "Focused Build & Live Stopwatch",
      desc: "Contributors work through subtasks, coordinate details in workspace Chat, and record exact engineering hours using the live circular task stopwatch.",
      visualHtml: `
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="badge-tag tag-blue mono">#619347 &middot; Building</span>
          <span class="badge-tag tag-emerald">Timer Running</span>
        </div>
        <div class="stopwatch-dial">
          <span class="mono" style="font-weight:800;font-size:0.95rem;color:#fff;">01:24:18</span>
          <span style="font-size:0.6rem;color:#a5f3fc;">TRACKING</span>
        </div>
        <div class="mono" style="font-size:0.68rem;color:#a5f3fc;text-align:center;">Persists across page reloads &middot; CSV timesheet ready</div>
      `
    },
    {
      badge: "Stage 04 · CODE REVIEW",
      actors: "Requester & Assigned Reviewer",
      title: "Linked GitHub PR & Verification Gates",
      desc: "Developers submit a CR-###### request linking their GitHub Pull Request. Reviewers inspect verification guidelines and record Approved or Changes Requested.",
      visualHtml: `
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="badge-tag tag-violet mono">CR-746685</span>
          <span class="badge-tag tag-emerald">5 / 5 Verified</span>
        </div>
        <div style="padding:10px;border-radius:10px;background:rgba(99,102,241,0.14);border:1px solid rgba(99,102,241,0.35);font-size:0.76rem;">
          <div class="mono" style="color:#ddd6fe;">PR #42 &middot; feat/call-ownership-guard</div>
          <div style="margin-top:6px;color:#a7f3d0;">Decision recorded: APPROVED &rarr; Merged</div>
        </div>
        <div class="mono" style="font-size:0.68rem;color:#cbd5e1;">Duplicate active PR URLs blocked automatically</div>
      `
    },
    {
      badge: "Stage 05 · TESTING & BUGS",
      actors: "QA & Team Reviewers",
      title: "Verification & Bi-Directional Bug Linkage",
      desc: "Any regression uncovered during Testing receives a B-###### ID with severity & repro steps, linked directly back to its parent task.",
      visualHtml: `
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="badge-tag tag-rose mono">B-882316 &middot; SEV2</span>
          <span class="badge-tag tag-emerald">Resolved</span>
        </div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;padding:12px;border-radius:10px;background:rgba(244,63,94,0.12);border:1px solid rgba(244,63,94,0.34);font-size:0.76rem;">
          <span class="mono" style="color:#fecdd3;">B-882316</span>
          <span style="color:#22d3ee;">&harr; Linked &harr;</span>
          <span class="mono" style="color:#bfdbfe;">Task #619347</span>
        </div>
        <div class="mono" style="font-size:0.68rem;color:#cbd5e1;">Bug Fix time &amp; attachments stay synchronized on both items</div>
      `
    },
    {
      badge: "Stage 06 · DONE",
      actors: "Engineering Team",
      title: "Shipped Deliverable & Weekly Throughput",
      desc: "Completed tasks, resolved defects, and merged code reviews roll cleanly into your Workspace and Master Dashboard delivery telemetry.",
      visualHtml: `
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <span class="badge-tag tag-emerald mono">#619347 &middot; DONE</span>
          <span class="mono" style="font-size:0.7rem;color:#a7f3d0;">Shipped to Production</span>
        </div>
        <div style="display:grid;grid-template-columns:repeat(5,1fr);align-items:end;gap:8px;height:86px;padding-top:8px;">
          <div style="height:44%;border-radius:6px;background:rgba(59,130,246,0.55);"></div>
          <div style="height:58%;border-radius:6px;background:rgba(59,130,246,0.68);"></div>
          <div style="height:52%;border-radius:6px;background:rgba(59,130,246,0.75);"></div>
          <div style="height:76%;border-radius:6px;background:rgba(56,189,248,0.85);"></div>
          <div style="height:96%;border-radius:6px;background:linear-gradient(180deg,#22d3ee,#2563eb);box-shadow:0 0 18px rgba(34,211,238,0.5);"></div>
        </div>
        <div class="mono" style="font-size:0.68rem;color:#a5f3fc;">7-week throughput chart updated from verified DB completion dates</div>
      `
    }
  ];

  const wfButtons = Array.from(document.querySelectorAll(".pipeline-btn[data-wf]"));
  const wfScreen = document.getElementById("wf-visual-screen");

  function renderWorkflowStage(idx) {
    const stage = wfStages[idx];
    if (!stage) return;

    wfButtons.forEach((btn, i) => {
      const active = i === idx;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", String(active));
    });

    const badge = document.getElementById("wf-badge");
    const actors = document.getElementById("wf-actors");
    const title = document.getElementById("wf-title");
    const desc = document.getElementById("wf-desc");
    if (badge) badge.textContent = stage.badge;
    if (actors) actors.textContent = stage.actors;
    if (title) title.textContent = stage.title;
    if (desc) desc.textContent = stage.desc;
    if (wfScreen) wfScreen.innerHTML = stage.visualHtml;
  }

  let wfUserInteracted = false;
  wfButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      wfUserInteracted = true;
      renderWorkflowStage(parseInt(btn.getAttribute("data-wf"), 10));
    });
  });
  renderWorkflowStage(0);

  const wfSection = document.getElementById("workflow");
  if (wfSection && !reducedMotion && "IntersectionObserver" in window) {
    let wfTimer = null;
    const wfObserver = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting && !wfUserInteracted) {
            let idx = 0;
            window.clearInterval(wfTimer);
            wfTimer = window.setInterval(() => {
              if (wfUserInteracted) {
                window.clearInterval(wfTimer);
                return;
              }
              idx = (idx + 1) % wfStages.length;
              renderWorkflowStage(idx);
            }, 3400);
          } else {
            window.clearInterval(wfTimer);
          }
        });
      },
      { threshold: 0.25 }
    );
    wfObserver.observe(wfSection);
  }

  /* ------------------------------------------------------------------------
     Section 5: Interactive About Accordion (#about-accordion)
     ------------------------------------------------------------------------ */
  const accItems = Array.from(document.querySelectorAll("#about-accordion .about-acc-item"));
  accItems.forEach((item) => {
    const btn = item.querySelector(".about-acc-btn");
    if (!btn) return;
    btn.addEventListener("click", () => {
      const wasOpen = item.classList.contains("is-open");
      accItems.forEach((other) => {
        other.classList.remove("is-open");
        const ob = other.querySelector(".about-acc-btn");
        if (ob) {
          ob.setAttribute("aria-expanded", "false");
          const sym = ob.querySelector("span:last-child");
          if (sym) {
            sym.textContent = "+";
            sym.style.color = "#94a3b8";
          }
        }
      });
      if (!wasOpen) {
        item.classList.add("is-open");
        btn.setAttribute("aria-expanded", "true");
        const sym = btn.querySelector("span:last-child");
        if (sym) {
          sym.innerHTML = "&minus;";
          sym.style.color = "#22d3ee";
        }
      }
    });
  });

  /* ------------------------------------------------------------------------
     Accessible 16:9 Product Demo Modal (Lazy Video Load, Zero Autoplay Audio)
     ------------------------------------------------------------------------ */
  const demoModal = document.getElementById("product-demo-modal");
  const demoDialog = demoModal ? demoModal.querySelector(".demo-modal-dialog") : null;
  const demoTrigger = document.getElementById("hero-watch-demo-btn");
  const demoCloseBtn = document.getElementById("demo-modal-close");
  const demoStage = document.getElementById("demo-player-stage");
  const demoVideo = document.getElementById("product-demo-video");
  const demoSourceTemplate = document.getElementById("product-demo-source-template");
  const demoOverlayPlay = document.getElementById("demo-overlay-play");
  const demoPlayBtn = document.getElementById("demo-play-btn");
  const demoPlayLabel = document.getElementById("demo-play-label");
  const demoMuteBtn = document.getElementById("demo-mute-btn");
  const demoMuteLabel = document.getElementById("demo-mute-label");
  const demoVolumeRange = document.getElementById("demo-volume-range");
  const demoTimeLabel = document.getElementById("demo-time-label");
  const demoFullscreenBtn = document.getElementById("demo-fullscreen-btn");

  if (demoModal && demoTrigger) {
    let lastFocusedBeforeModal = null;
    let demoSourceAttached = false;

    function formatDuration(sec) {
      if (!Number.isFinite(sec) || sec < 0) return "00:00";
      const total = Math.floor(sec);
      const mins = String(Math.floor(total / 60)).padStart(2, "0");
      const secs = String(total % 60).padStart(2, "0");
      return mins + ":" + secs;
    }

    function syncVideoControls() {
      if (!demoVideo) return;
      const isPaused = demoVideo.paused || demoVideo.ended;
      if (demoPlayLabel) demoPlayLabel.textContent = isPaused ? "Play" : "Pause";
      if (demoPlayBtn) demoPlayBtn.setAttribute("aria-label", isPaused ? "Play video" : "Pause video");
      const isMuted = demoVideo.muted || demoVideo.volume === 0;
      if (demoMuteLabel) demoMuteLabel.textContent = isMuted ? "Muted" : "Sound On";
      if (demoMuteBtn) {
        demoMuteBtn.setAttribute("aria-label", isMuted ? "Unmute video" : "Mute video");
        demoMuteBtn.setAttribute("aria-pressed", String(isMuted));
      }
      if (demoVolumeRange) {
        demoVolumeRange.value = String(isMuted ? 0 : demoVideo.volume);
      }
      if (demoTimeLabel) {
        const dur = Number.isFinite(demoVideo.duration) && demoVideo.duration > 0 ? demoVideo.duration : 160;
        demoTimeLabel.textContent = formatDuration(demoVideo.currentTime || 0) + " / " + formatDuration(dur);
      }
    }

    function ensureVideoSourceLoaded() {
      if (!demoVideo || !demoSourceTemplate || !demoSourceTemplate.content) return;
      if (demoSourceAttached || demoVideo.querySelector("source")) return;
      const cloned = demoSourceTemplate.content.cloneNode(true);
      const sourceEl = cloned.querySelector("source");
      if (!sourceEl) return;
      demoSourceAttached = true;
      demoVideo.appendChild(sourceEl);
      demoVideo.volume = parseFloat(demoVolumeRange ? demoVolumeRange.value : "0.85") || 0.85;
      demoVideo.load();
    }

    function openDemoModal() {
      lastFocusedBeforeModal = document.activeElement;
      ensureVideoSourceLoaded();
      demoModal.hidden = false;
      demoModal.setAttribute("aria-hidden", "false");
      demoTrigger.setAttribute("aria-expanded", "true");
      document.body.style.overflow = "hidden";
      syncVideoControls();
      const targetFocus = demoOverlayPlay || demoCloseBtn;
      if (targetFocus) targetFocus.focus();
    }

    function closeDemoModal() {
      if (demoModal.hidden) return;
      if (document.fullscreenElement && typeof document.exitFullscreen === "function") {
        document.exitFullscreen().catch(function () {});
      }
      if (demoVideo) {
        demoVideo.pause();
      }
      demoModal.hidden = true;
      demoModal.setAttribute("aria-hidden", "true");
      demoTrigger.setAttribute("aria-expanded", "false");
      document.body.style.overflow = "";
      if (demoOverlayPlay && (!demoVideo || demoVideo.currentTime === 0)) {
        demoOverlayPlay.classList.remove("is-hidden");
      }
      syncVideoControls();
      if (lastFocusedBeforeModal && typeof lastFocusedBeforeModal.focus === "function") {
        lastFocusedBeforeModal.focus();
      }
    }

    function toggleDemoPlayback() {
      if (!demoVideo) return;
      ensureVideoSourceLoaded();
      if (demoOverlayPlay) demoOverlayPlay.classList.add("is-hidden");
      if (demoVideo.paused || demoVideo.ended) {
        const playPromise = demoVideo.play();
        if (playPromise && typeof playPromise.catch === "function") {
          playPromise.catch(function () {});
        }
      } else {
        demoVideo.pause();
      }
      syncVideoControls();
    }

    function toggleDemoMute() {
      if (!demoVideo) return;
      if (demoVideo.muted || demoVideo.volume === 0) {
        demoVideo.muted = false;
        if (demoVideo.volume === 0) demoVideo.volume = 0.85;
      } else {
        demoVideo.muted = true;
      }
      syncVideoControls();
    }

    function toggleDemoFullscreen() {
      const fsTarget = demoDialog || demoStage || demoVideo;
      if (!fsTarget) return;
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(function () {});
        return;
      }
      if (typeof fsTarget.requestFullscreen === "function") {
        fsTarget.requestFullscreen().catch(function () {});
      } else if (demoVideo && typeof demoVideo.webkitEnterFullscreen === "function") {
        demoVideo.webkitEnterFullscreen();
      }
    }

    demoTrigger.addEventListener("click", openDemoModal);
    if (demoCloseBtn) demoCloseBtn.addEventListener("click", closeDemoModal);
    if (demoOverlayPlay) demoOverlayPlay.addEventListener("click", toggleDemoPlayback);
    if (demoPlayBtn) demoPlayBtn.addEventListener("click", toggleDemoPlayback);
    if (demoMuteBtn) demoMuteBtn.addEventListener("click", toggleDemoMute);
    if (demoFullscreenBtn) demoFullscreenBtn.addEventListener("click", toggleDemoFullscreen);

    if (demoVolumeRange && demoVideo) {
      demoVolumeRange.addEventListener("input", function () {
        const v = parseFloat(demoVolumeRange.value);
        demoVideo.volume = Number.isFinite(v) ? v : 0.85;
        demoVideo.muted = demoVideo.volume === 0;
        syncVideoControls();
      });
    }

    if (demoVideo) {
      demoVideo.addEventListener("play", function () {
        if (demoOverlayPlay) demoOverlayPlay.classList.add("is-hidden");
        syncVideoControls();
      });
      demoVideo.addEventListener("pause", syncVideoControls);
      demoVideo.addEventListener("volumechange", syncVideoControls);
      demoVideo.addEventListener("timeupdate", syncVideoControls);
      demoVideo.addEventListener("loadedmetadata", syncVideoControls);
      demoVideo.addEventListener("ended", function () {
        if (demoOverlayPlay) demoOverlayPlay.classList.remove("is-hidden");
        syncVideoControls();
      });
    }

    demoModal.addEventListener("click", function (ev) {
      if (ev.target === demoModal) {
        closeDemoModal();
      }
    });

    document.addEventListener("keydown", function (ev) {
      if (demoModal.hidden) return;
      if (ev.key === "Escape") {
        ev.preventDefault();
        closeDemoModal();
        return;
      }
      if (ev.key === "Tab") {
        const focusables = Array.from(
          demoModal.querySelectorAll('button:not([disabled]), input:not([disabled]), video, [tabindex]:not([tabindex="-1"])')
        ).filter(function (el) {
          return el.offsetParent !== null;
        });
        if (!focusables.length) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (ev.shiftKey && document.activeElement === first) {
          ev.preventDefault();
          last.focus();
        } else if (!ev.shiftKey && document.activeElement === last) {
          ev.preventDefault();
          first.focus();
        }
        return;
      }
      const activeTag = (document.activeElement && document.activeElement.tagName) || "";
      if (activeTag === "INPUT") return;
      if (ev.key === " " || ev.key.toLowerCase() === "k") {
        ev.preventDefault();
        toggleDemoPlayback();
      } else if (ev.key.toLowerCase() === "m") {
        ev.preventDefault();
        toggleDemoMute();
      } else if (ev.key.toLowerCase() === "f") {
        ev.preventDefault();
        toggleDemoFullscreen();
      }
    });
  }
})();
