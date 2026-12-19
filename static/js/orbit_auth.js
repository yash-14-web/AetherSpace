/* AetherSpace Orbit 3D Authentication Canvas & Controls (ASP-PROP-AUTH-001) */
(function () {
  'use strict';

  const rootEl = document.getElementById('orbit-auth-root');
  const cvs = document.getElementById('orbit-space');
  const scene = document.getElementById('orbit-scene');
  if (!rootEl || !cvs || !scene) return;

  const ctx = cvs.getContext('2d');
  const motionBtn = document.getElementById('orbit-motion-btn');
  let paused = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const logoUrl = cvs.getAttribute('data-logo-url') || '';
  const logoImg = new Image();
  let logoReady = false;
  if (logoUrl) {
    logoImg.onload = function () {
      logoReady = true;
      draw();
    };
    logoImg.src = logoUrl;
  }

  function syncMotionButton() {
    rootEl.classList.toggle('paused', paused);
    if (motionBtn) {
      motionBtn.textContent = paused ? 'Play motion' : 'Pause motion';
      motionBtn.setAttribute('aria-pressed', String(paused));
    }
  }

  syncMotionButton();

  if (motionBtn) {
    motionBtn.addEventListener('click', function () {
      paused = !paused;
      syncMotionButton();
      if (!paused) requestAnimationFrame(frame);
    });
  }

  // Password visibility toggles (supports login and register forms)
  document.querySelectorAll('[data-toggle-password]').forEach(function (btn) {
    btn.addEventListener('click', function () {
      const targetId = btn.getAttribute('data-toggle-password');
      const input = document.getElementById(targetId);
      if (!input) return;
      const isHidden = input.type === 'password';
      input.type = isHidden ? 'text' : 'password';
      btn.textContent = isHidden ? 'Hide' : 'Show';
      btn.setAttribute('aria-label', isHidden ? 'Hide password' : 'Show password');
    });
  });

  // 3D Orbital Canvas Engine
  let W = 0;
  let H = 0;
  let D = 1;
  let phase = 0;
  let last = 0;
  let ptrX = 0;
  let ptrY = 0;
  let px = 0;
  let py = 0;
  const TAU = Math.PI * 2;

  const rng = (function () {
    let s = 117;
    return function () {
      s = (s * 16807) % 2147483647;
      return s / 2147483647;
    };
  })();

  const stars = Array.from({ length: 100 }, function () {
    return { x: rng(), y: rng(), sz: 0.35 + rng() * 1.1, ph: rng() * TAU, alpha: 0.12 + rng() * 0.48 };
  });

  const particles = Array.from({ length: 390 }, function (_, i) {
    const y = 1 - (2 * (i + 0.5)) / 390;
    const r = Math.sqrt(1 - y * y);
    const a = i * 2.399963;
    return { x: r * Math.cos(a), y: y, z: r * Math.sin(a) };
  });

  const rings = [
    { r: 1.48, rx: 0.98, ry: 0.2, rz: -0.59, color: [117, 191, 255], v: 0.19 },
    { r: 1.72, rx: 1.14, ry: 0.6, rz: 0.8, color: [153, 135, 255], v: -0.14 },
    { r: 1.89, rx: 0.39, ry: 1.03, rz: -0.29, color: [91, 152, 249], v: 0.11 },
    { r: 1.27, rx: 1.3, ry: 0.25, rz: 0.15, color: [174, 207, 255], v: -0.17 },
  ];

  function rotate(x, y, z, rx, ry, rz) {
    let a = y * Math.cos(rx) - z * Math.sin(rx);
    let b = y * Math.sin(rx) + z * Math.cos(rx);
    y = a;
    z = b;
    a = x * Math.cos(ry) + z * Math.sin(ry);
    b = -x * Math.sin(ry) + z * Math.cos(ry);
    x = a;
    z = b;
    a = x * Math.cos(rz) - y * Math.sin(rz);
    b = x * Math.sin(rz) + y * Math.cos(rz);
    return { x: a, y: b, z: z };
  }

  function resize() {
    W = scene.clientWidth;
    H = scene.clientHeight;
    D = Math.min(window.devicePixelRatio || 1, 2);
    cvs.width = W * D;
    cvs.height = H * D;
    ctx.setTransform(D, 0, 0, D, 0, 0);
    draw();
  }

  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(resize).observe(scene);
  } else {
    window.addEventListener('resize', resize);
  }

  scene.addEventListener('pointermove', function (e) {
    if (paused || W <= 680) return;
    const r = scene.getBoundingClientRect();
    ptrX = (e.clientX - r.left) / W - 0.5;
    ptrY = (e.clientY - r.top) / H - 0.5;
  });

  scene.addEventListener('pointerleave', function () {
    ptrX = 0;
    ptrY = 0;
  });

  function draw() {
    if (!W || !H) return;
    ctx.clearRect(0, 0, W, H);
    const mobile = W <= 680;
    const cx = W * 0.5 + px * 24;
    const cy = H * (mobile ? 0.44 : 0.415) + py * 18;
    const R = Math.min(W * 0.235, H * (mobile ? 0.26 : 0.19));
    const t = phase;

    for (let s of stars) {
      ctx.fillStyle = 'rgba(177,204,255,' + s.alpha * (0.6 + 0.4 * Math.sin(t * 0.9 + s.ph)) + ')';
      ctx.beginPath();
      ctx.arc(s.x * W, s.y * H, s.sz, 0, TAU);
      ctx.fill();
    }

    function proj(p) {
      const f = 3.9 / (3.9 - p.z);
      return { x: cx + p.x * R * f, y: cy + p.y * R * f, z: p.z, f: f };
    }

    function rp(r, a) {
      return rotate(
        r.r * Math.cos(a),
        r.r * Math.sin(a),
        0,
        r.rx + py * 0.18,
        r.ry + px * 0.24,
        r.rz + 0.13 * Math.sin(t * 0.25 + r.v)
      );
    }

    const halo = ctx.createRadialGradient(cx, cy, 0, cx, cy, R * 2.3);
    halo.addColorStop(0, 'rgba(104,151,255,.17)');
    halo.addColorStop(0.5, 'rgba(79,101,220,.11)');
    halo.addColorStop(1, 'rgba(76,103,236,0)');
    ctx.fillStyle = halo;
    ctx.fillRect(cx - R * 2.3, cy - R * 2.3, R * 4.6, R * 4.6);

    function ringPass(front) {
      rings.forEach(function (r, j) {
        for (let i = 0; i < 144; i++) {
          const a = (i / 144) * TAU;
          const b = ((i + 1) / 144) * TAU;
          const p = proj(rp(r, a));
          const q = proj(rp(r, b));
          if ((p.z >= 0) !== front) continue;
          const light = 0.5 + 0.5 * Math.sin(a - t * r.v * 5 + j);
          ctx.strokeStyle =
            'rgba(' + r.color.join(',') + ',' + ((front ? 0.19 : 0.09) + light * (front ? 0.57 : 0.21)) + ')';
          ctx.lineWidth = front ? 1.5 : 0.9;
          ctx.beginPath();
          ctx.moveTo(p.x, p.y);
          ctx.lineTo(q.x, q.y);
          ctx.stroke();
        }
        for (let k = 0; k < 3; k++) {
          const a = t * r.v + (k * TAU) / 3 + j * 0.43;
          const p = proj(rp(r, a));
          if ((p.z >= 0) !== front) continue;
          const glow = ctx.createRadialGradient(p.x, p.y, 0, p.x, p.y, 10 * p.f);
          glow.addColorStop(0, 'rgba(' + r.color.join(',') + ',.9)');
          glow.addColorStop(1, 'rgba(' + r.color.join(',') + ',0)');
          ctx.fillStyle = glow;
          ctx.fillRect(p.x - 13, p.y - 13, 26, 26);
          ctx.fillStyle = '#edf8ff';
          ctx.beginPath();
          ctx.arc(p.x, p.y, 1.8 * p.f, 0, TAU);
          ctx.fill();
        }
      });
    }

    ringPass(false);

    const gr = ctx.createRadialGradient(cx - R * 0.42, cy - R * 0.48, R * 0.05, cx, cy, R);
    gr.addColorStop(0, '#6a9ee4');
    gr.addColorStop(0.29, '#3c5eac');
    gr.addColorStop(0.66, '#23396d');
    gr.addColorStop(0.87, '#17274b');
    gr.addColorStop(1, '#547ab8');
    ctx.fillStyle = gr;
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, TAU);
    ctx.fill();

    ctx.save();
    ctx.beginPath();
    ctx.arc(cx, cy, R, 0, TAU);
    ctx.clip();
    const dots = particles.map(function (p) {
      return proj(rotate(p.x, p.y, p.z, 0.08 + py * 0.3, t * 0.16 + px * 0.9, -0.15));
    });
    dots
      .filter(function (p) { return p.z > 0; })
      .sort(function (a, b) { return a.z - b.z; })
      .forEach(function (p) {
        ctx.fillStyle = 'rgba(190,223,255,' + (0.2 + p.z * 0.57) + ')';
        ctx.beginPath();
        ctx.arc(p.x, p.y, 0.5 + p.z * 0.8, 0, TAU);
        ctx.fill();
      });

    for (let k = -3; k <= 3; k++) {
      ctx.strokeStyle = 'rgba(181,212,255,.12)';
      ctx.lineWidth = 0.8;
      ctx.beginPath();
      for (let i = 0; i <= 90; i++) {
        const a = (TAU * i) / 90;
        const y = k * 0.22;
        const r = Math.sqrt(1 - y * y);
        const p = proj(rotate(r * Math.cos(a), y, r * Math.sin(a), 0.08, t * 0.16, -0.15));
        if (i === 0) ctx.moveTo(p.x, p.y);
        else ctx.lineTo(p.x, p.y);
      }
      ctx.stroke();
    }
    ctx.restore();

    // Floating luminous official AetherSpace logo on orbital core
    if (logoReady && logoImg.naturalWidth > 0 && logoImg.naturalHeight > 0) {
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(Math.sin(t * 0.45) * 0.045);
      const maxDim = R * 1.05;
      const ratio = logoImg.naturalWidth / logoImg.naturalHeight;
      const drawW = ratio >= 1 ? maxDim : maxDim * ratio;
      const drawH = ratio >= 1 ? maxDim / ratio : maxDim;
      ctx.shadowColor = 'rgba(164, 219, 255, 0.75)';
      ctx.shadowBlur = 22;
      ctx.drawImage(logoImg, -drawW / 2, -drawH / 2, drawW, drawH);
      ctx.restore();
    }

    ringPass(true);

    if (!mobile) {
      const labels = [
        ['orbit-tasks', -0.94, -0.83],
        ['orbit-meet', 0.98, -0.63],
        ['orbit-chat', -1.28, 0.58],
        ['orbit-files', 1.13, 0.73],
      ];
      labels.forEach(function (item, i) {
        const el = document.getElementById(item[0]);
        if (!el) return;
        const bob = Math.sin(t * 0.8 + i * 1.9) * 7;
        const lx = cx + item[1] * R * 1.34 + px * 14;
        const ly = cy + item[2] * R * 1.32 + bob + py * 10;
        el.style.left = '0';
        el.style.top = '0';
        el.style.transform =
          'translate3d(' +
          Math.max(9, Math.min(W - el.offsetWidth - 9, lx - el.offsetWidth / 2)) +
          'px,' +
          (ly - el.offsetHeight / 2) +
          'px,0)';
      });
    }
  }

  function frame(now) {
    if (paused) {
      last = 0;
      draw();
      return;
    }
    if (last) phase += Math.min((now - last) / 1000, 0.05);
    last = now;
    px += (ptrX - px) * 0.05;
    py += (ptrY - py) * 0.05;
    draw();
    requestAnimationFrame(frame);
  }

  resize();
  if (!paused) requestAnimationFrame(frame);
})();
