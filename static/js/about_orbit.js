(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const root = document.querySelector('.orbit-about-root') || document.body;
  const media = window.matchMedia('(prefers-reduced-motion: reduce)');

  let paused = media.matches;
  let phase = 0;
  let raf = 0;
  let last = 0;
  let active = 0;
  let mx = 0;
  let my = 0;
  let sx = 0;
  let sy = 0;

  const concepts = [
    {
      state: 'Identity',
      title: 'One identity. Controlled access.',
      desc: 'Register \u2192 Contributor ID \u2192 Review \u2192 Approved access',
    },
    {
      state: 'Access control',
      title: 'Authority follows role and scope.',
      desc: 'Platform governance \u2260 workspace administration',
    },
    {
      state: 'Isolation',
      title: 'Each workspace has its own boundary.',
      desc: 'Active membership \u2192 authorized resources',
    },
    {
      state: 'Storage',
      title: 'Usage is governed centrally.',
      desc: 'Quota \u2192 active files + trash + pending physical cleanup',
    },
  ];

  function isLightMode() {
    return !document.documentElement.classList.contains('dark');
  }

  function syncThemeButton() {
    const themeBtn = $('theme');
    if (!themeBtn) return;
    const light = isLightMode();
    themeBtn.textContent = light ? '\u263E' : '\u2600';
    themeBtn.setAttribute(
      'aria-label',
      light ? 'Switch to dark mode' : 'Switch to light mode'
    );
  }

  function select(i, opts = {}) {
    if (Number.isNaN(i) || i < 0 || i >= concepts.length) return;
    active = i;

    document.querySelectorAll('.visual .node').forEach((n, j) => {
      n.classList.toggle('active', j === i);
      n.setAttribute('aria-pressed', String(j === i));
    });

    document.querySelectorAll('.accordion-trigger').forEach((b, j) => {
      b.setAttribute('aria-expanded', String(j === i));
      if (b.lastElementChild) {
        b.lastElementChild.textContent = j === i ? '\u2212' : '+';
      }
      const panel = $('principle' + j);
      if (panel) panel.hidden = j !== i;
    });

    if (!opts.skipLandingAccordion) {
      const landingAccButtons = document.querySelectorAll('#about-accordion .about-acc-btn');
      if (landingAccButtons.length) {
        landingAccButtons.forEach((b, j) => {
          const isOpen = j === i;
          b.setAttribute('aria-expanded', String(isOpen));
          const item = b.closest('.about-acc-item');
          if (item) item.classList.toggle('is-open', isOpen);
          const sym = b.querySelector('span:last-child');
          if (sym) {
            sym.textContent = isOpen ? '\u2212' : '+';
            sym.style.color = isOpen ? '#22d3ee' : '#94a3b8';
          }
        });
      }
    }

    const stateEl = $('visualState');
    const titleEl = $('visualTitle');
    const descEl = $('visualDesc');
    if (stateEl) stateEl.textContent = concepts[i].state;
    if (titleEl) titleEl.textContent = concepts[i].title;
    if (descEl) descEl.textContent = concepts[i].desc;

    drawNetwork();
  }

  document.querySelectorAll('.visual .node').forEach((n) => {
    n.addEventListener('click', () => select(Number(n.dataset.node)));
  });

  document.querySelectorAll('.accordion-trigger').forEach((b) => {
    b.addEventListener('click', () => select(Number(b.dataset.index)));
  });

  document.querySelectorAll('#about-accordion .about-acc-btn').forEach((b, idx) => {
    b.addEventListener('click', () => {
      const targetIdx = b.dataset.archIndex !== undefined ? Number(b.dataset.archIndex) : idx;
      select(targetIdx, { skipLandingAccordion: true });
    });
  });

  const menuToggle = document.querySelector('.orbit-about-root .menu-toggle');
  const navLinks = $('navLinks');
  if (menuToggle && navLinks) {
    menuToggle.addEventListener('click', (e) => {
      const open = navLinks.classList.toggle('open');
      e.currentTarget.setAttribute('aria-expanded', String(open));
    });
    navLinks.querySelectorAll('a').forEach((a) => {
      a.addEventListener('click', () => {
        navLinks.classList.remove('open');
        menuToggle.setAttribute('aria-expanded', 'false');
      });
    });
  }

  const themeBtn = $('theme');
  if (themeBtn) {
    syncThemeButton();
    themeBtn.addEventListener('click', () => {
      const isDark = document.documentElement.classList.toggle('dark');
      try {
        localStorage.setItem('color-theme', isDark ? 'dark' : 'light');
      } catch (_) {}
      syncThemeButton();
      drawWorld();
    });
  }

  new MutationObserver(() => {
    syncThemeButton();
    drawWorld();
  }).observe(document.documentElement, {
    attributes: true,
    attributeFilter: ['class'],
  });

  function setMotion() {
    root.classList.toggle('pause', paused);
    const motionBtn = $('motion');
    if (motionBtn) {
      motionBtn.textContent = paused ? '\u25B6 Play motion' : '\u23F8 Pause motion';
      motionBtn.setAttribute('aria-pressed', String(paused));
    }
    if (paused) {
      cancelAnimationFrame(raf);
      raf = 0;
      last = 0;
      drawWorld();
      drawNetwork();
    } else if (!raf && ($('world') || $('network'))) {
      raf = requestAnimationFrame(frame);
    }
  }

  const motionBtn = $('motion');
  if (motionBtn) {
    motionBtn.addEventListener('click', () => {
      paused = !paused;
      setMotion();
    });
  }

  media.addEventListener('change', (e) => {
    paused = e.matches;
    setMotion();
  });

  const canvases = {};
  function resize(id) {
    const c = $(id);
    if (!c) return;
    const ctx = c.getContext('2d');
    if (!ctx) return;
    const r = c.getBoundingClientRect();
    const d = Math.min(window.devicePixelRatio || 1, 1.65);
    c.width = Math.round(r.width * d);
    c.height = Math.round(r.height * d);
    ctx.setTransform(d, 0, 0, d, 0, 0);
    canvases[id] = { ctx, w: r.width, h: r.height };
  }

  if ($('world')) {
    resize('world');
    new ResizeObserver(() => {
      resize('world');
      drawWorld();
    }).observe($('world'));
  }

  if ($('network')) {
    resize('network');
    new ResizeObserver(() => {
      resize('network');
      drawNetwork();
    }).observe($('network'));
  }

  let seed = 1771;
  function rnd() {
    seed = (seed * 16807) % 2147483647;
    return seed / 2147483647;
  }
  const stars = Array.from({ length: 105 }, () => ({
    x: rnd(),
    y: rnd(),
    r: 0.4 + rnd() * 1.2,
    a: 0.12 + rnd() * 0.5,
    ph: rnd() * 6.28,
  }));

  if ($('world')) {
    window.addEventListener(
      'pointermove',
      (e) => {
        mx = e.clientX / window.innerWidth - 0.5;
        my = e.clientY / window.innerHeight - 0.5;
      },
      { passive: true }
    );
  }

  function mesh(ctx, w, h, ceiling, light) {
    const N = w < 700 ? 28 : 42;
    const Z = 29;
    const t = phase * 0.41;
    const grid = [];
    const f = w * 0.87;
    const dir = ceiling ? -1 : 1;
    const hor = h * 0.48;

    for (let j = 0; j < Z; j++) {
      const z = 4 + j * 1.07;
      const depth = z + 8;
      const row = [];
      for (let i = 0; i < N; i++) {
        const x = (i - (N - 1) / 2) * 1.04;
        const y =
          2.9 +
          Math.sin(x * 0.44 + z * 0.23 + t) * 0.65 +
          Math.cos(z * 0.39 - x * 0.12 - t * 0.8) * 0.55;
        const px = w * 0.5 + ((x + sx * z * 0.07) * f) / depth;
        const py = hor + ((dir * (y + sy * 0.58) * f) / depth) * (h / w) * 2.1;
        row.push({ x: px, y: py });
      }
      grid.push(row);
    }

    for (let j = 0; j < Z; j++) {
      const fade = 1 - j / Z;
      ctx.strokeStyle = light
        ? 'rgba(28,72,158,' + (0.15 + fade * 0.3) + ')'
        : 'rgba(64,121,255,' + (0.035 + fade * 0.18) + ')';
      ctx.lineWidth = light ? 1.05 : 0.72;
      ctx.beginPath();
      for (let i = 0; i < N; i++) {
        const p = grid[j][i];
        const neighbors = [
          grid[j][i + 1],
          grid[j + 1] ? grid[j + 1][i] : null,
          grid[j + 1] ? grid[j + 1][i + 1] : null,
        ];
        for (const q of neighbors) {
          if (q) {
            ctx.moveTo(p.x, p.y);
            ctx.lineTo(q.x, q.y);
          }
        }
      }
      ctx.stroke();

      if (j % 2 === 0) {
        for (let i = 0; i < N; i += 3) {
          const p = grid[j][i];
          ctx.fillStyle = light
            ? 'rgba(20,77,168,' + (0.23 + fade * 0.42) + ')'
            : 'rgba(112,198,255,' + (0.12 + fade * 0.36) + ')';
          ctx.beginPath();
          ctx.arc(p.x, p.y, fade * 1.05 + 0.3, 0, Math.PI * 2);
          ctx.fill();
        }
      }
    }
  }

  function drawWorld() {
    if (!canvases.world) return;
    const { ctx, w, h } = canvases.world;
    if (!w || !h) return;
    ctx.clearRect(0, 0, w, h);
    const light = isLightMode();

    stars.forEach((s) => {
      ctx.fillStyle =
        (light ? 'rgba(22,73,159,' : 'rgba(155,211,255,') +
        Math.min(0.86, s.a * (light ? 1.65 : 1)) *
          (0.72 + 0.28 * Math.sin(phase * 0.7 + s.ph)) +
        ')';
      ctx.beginPath();
      ctx.arc(s.x * w + sx * 7, s.y * h + sy * 4, s.r, 0, Math.PI * 2);
      ctx.fill();
    });

    mesh(ctx, w, h, true, light);
    mesh(ctx, w, h, false, light);
  }

  function drawNetwork() {
    if (!canvases.network) return;
    const diagram = $('diagram');
    if (!diagram) return;
    const { ctx, w, h } = canvases.network;
    if (!w || !h) return;

    ctx.clearRect(0, 0, w, h);
    const cx = w * 0.5;
    const cy = h * 0.52;

    for (let k = 0; k < 3; k++) {
      ctx.strokeStyle = 'rgba(105,171,246,' + (0.15 - k * 0.03) + ')';
      ctx.lineWidth = 0.85;
      ctx.beginPath();
      ctx.ellipse(
        cx,
        cy,
        w * (0.2 + k * 0.085),
        h * (0.22 + k * 0.07),
        -0.13,
        0,
        Math.PI * 2
      );
      ctx.stroke();
    }

    const r = diagram.getBoundingClientRect();
    document.querySelectorAll('.visual .node').forEach((n, i) => {
      const b = n.getBoundingClientRect();
      const x = b.left - r.left + b.width / 2;
      const y = b.top - r.top + b.height / 2;
      const midX = (cx + x) / 2;
      const midY = cy + (y - cy) * 0.35;

      ctx.beginPath();
      ctx.moveTo(cx, cy);
      ctx.quadraticCurveTo(midX, midY, x, y);
      ctx.strokeStyle = i === active ? '#6acaff' : '#4a91cf50';
      ctx.lineWidth = i === active ? 1.8 : 0.85;
      ctx.stroke();

      const t = (phase * (i === active ? 0.37 : 0.2) + i * 0.23) % 1;
      const v = 1 - t;
      const px = v * v * cx + 2 * v * t * midX + t * t * x;
      const py = v * v * cy + 2 * v * t * midY + t * t * y;

      ctx.fillStyle = i === active ? '#c7f3ff' : '#5e9cde';
      ctx.shadowColor = '#4abfff';
      ctx.shadowBlur = i === active ? 13 : 4;
      ctx.beginPath();
      ctx.arc(px, py, i === active ? 3 : 1.5, 0, Math.PI * 2);
      ctx.fill();
      ctx.shadowBlur = 0;
    });
  }

  function frame(now) {
    if (paused) {
      raf = 0;
      return;
    }
    if (last) phase += Math.min((now - last) / 1000, 0.06);
    last = now;
    sx += (mx - sx) * 0.05;
    sy += (my - sy) * 0.05;

    if (canvases.world) {
      drawWorld();
    }

    const visual = $('visual');
    if (visual && canvases.network) {
      const r = visual.getBoundingClientRect();
      if (r.bottom > 0 && r.top < window.innerHeight) {
        drawNetwork();
      }
    }

    raf = requestAnimationFrame(frame);
  }

  select(0);
  setMotion();
})();
