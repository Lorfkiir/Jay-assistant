"use strict";
// Шар из треугольных частиц на обычном 2D-канвасе: ~1100 точек, спокойное вращение, лёгкая пульсация.
// Частицы рисуются группами по глубине (7 заливок за кадр), поэтому без лагов.
const Orb = (() => {
  const STATES = {
    IDLE:        {color: [170, 178, 192], spin: 0.10, breath: 0.000, hz: 0.6, wobble: 0.000, bright: 0.85, glow: 0.0},
    LISTENING:   {color: [64, 226, 255],  spin: 0.32, breath: 0.012, hz: 1.3, wobble: 0.020, bright: 1.12, glow: 1.0},
    RECOGNIZING: {color: [170, 140, 255], spin: 0.50, breath: 0.018, hz: 1.9, wobble: 0.025, bright: 1.00, glow: 0.0},
    THINKING:    {color: [255, 190, 80],  spin: 0.70, breath: 0.020, hz: 1.5, wobble: 0.030, bright: 1.00, glow: 0.0},
    SPEAKING:    {color: [110, 230, 160], spin: 0.30, breath: 0.026, hz: 2.4, wobble: 0.030, bright: 1.00, glow: 0.45},
    DIALOG:      {color: [140, 190, 220], spin: 0.18, breath: 0.014, hz: 0.9, wobble: 0.016, bright: 0.90, glow: 0.0},
  };
  const N = 1000, BUCKETS = 7;
  const pts = Array.from({length: N}, (_, i) => {
    const y = 1 - 2 * (i + 0.5) / N, r = Math.sqrt(1 - y * y), a = i * 2.39996323;
    return [Math.cos(a) * r, y, Math.sin(a) * r, (i * 37 % 100) / 100, (i * 53 % 100) / 100 * 6.2832, Math.min(7, Math.floor(Math.abs(Math.atan2(Math.cos(a) * r, Math.sin(a) * r)) / Math.PI * 8))];
  });
  const canvas = document.getElementById("orb"), ctx = canvas.getContext("2d");
  const bands = new Float32Array(8), bandIn = new Float32Array(8);
  let state = "IDLE", micLevel = 0, level = 0, angle = 0, last = 0, speech = 0;
  const cur = JSON.parse(JSON.stringify(STATES.IDLE));
  const sx = new Float32Array(N), sy = new Float32Array(N), sd = new Float32Array(N);

  function ease(dt) {
    const target = STATES[state] || STATES.IDLE, k = 1 - Math.exp(-dt * 2.2);
    for (const key of Object.keys(target)) {
      if (Array.isArray(cur[key])) cur[key] = cur[key].map((v, i) => v + (target[key][i] - v) * k);
      else cur[key] += (target[key] - cur[key]) * k;
    }
    const mic = state === "IDLE" ? 0 : micLevel;   // в покое шар не реагирует на голос
    level += (mic - level) * (1 - Math.exp(-dt * (mic > level ? 5 : 2)));
    // эквалайзер: полосы голоса быстро растут и плавно опадают; вне разговора гаснут
    const live = state !== "IDLE" && state !== "THINKING" && state !== "SPEAKING";
    for (let b = 0; b < 8; b++) {
      const v = live ? bandIn[b] : 0;
      bands[b] += (v - bands[b]) * (1 - Math.exp(-dt * (v > bands[b] ? 22 : 7)));
    }
    angle += dt * cur.spin;
  }

  function draw(t, dt) {
    const dpr = window.devicePixelRatio || 1, w = canvas.clientWidth, h = canvas.clientHeight;
    if (canvas.width !== Math.round(w * dpr) || canvas.height !== Math.round(h * dpr)) {
      canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    // пока Джей говорит, уровня звука нет — делаем мягкую огибающую
    const env = state === "SPEAKING" ? Math.max(0, 0.5 + 0.28 * Math.sin(t * 4.6) * Math.sin(t * 1.7 + 1)) : 0;
    speech += (env - speech) * Math.min(1, dt * 4);
    const lv = Math.max(level, speech);
    const radius = Math.min(w, h) * 0.34 * (1 + cur.breath * Math.sin(t * cur.hz * 2) + lv * 0.06);
    const cos = Math.cos(angle), sin = Math.sin(angle), tilt = 0.3, ct = Math.cos(tilt), st = Math.sin(tilt);
    const eq = 0.24 * (0.4 + 0.6 * Math.min(1, level * 1.6));
    const cx = w / 2, cy = h / 2, wob = (cur.wobble + lv * 0.02) * 0.6;
    for (let i = 0; i < N; i++) {
      const p = pts[i], k = 1 + Math.sin(t * (1.4 + lv * 1.2) + p[3] * 12 + p[1] * 4) * wob + bands[p[5]] * eq * (0.55 + 0.45 * p[3]);
      const x = (p[0] * cos - p[2] * sin) * k, z = (p[0] * sin + p[2] * cos) * k, y = p[1] * k;
      const y2 = y * ct - z * st, z2 = y * st + z * ct;
      sx[i] = cx + x * radius; sy[i] = cy + y2 * radius; sd[i] = (z2 + 1.1) / 2.2;
    }
    const col = cur.color.map(Math.round).join(",");
    if (cur.glow > 0.02) {                                   // мягкое свечение за шаром: сразу видно, что Джей слушает
      const g = ctx.createRadialGradient(cx, cy, radius * 0.4, cx, cy, Math.min(Math.min(w, h) / 2, radius * (1.5 + lv * 0.2)));
      g.addColorStop(0, `rgba(${col},${(0.20 * cur.glow).toFixed(3)})`); g.addColorStop(1, `rgba(${col},0)`);
      ctx.fillStyle = g; ctx.fillRect(0, 0, w, h);
    }
    for (let b = 0; b < BUCKETS; b++) {
      const lo = b / BUCKETS, hi = (b + 1) / BUCKETS, mid = (lo + hi) / 2;
      const rad = (0.9 + mid * 1.5) * (1 + lv * 0.18);
      ctx.fillStyle = `rgba(${col},${((0.12 + mid * 0.80) * cur.bright).toFixed(3)})`;
      ctx.beginPath();
      for (let i = 0; i < N; i++) {
        const d = sd[i];
        if (d >= lo && (d < hi || (b === BUCKETS - 1 && d >= hi))) {
          const a = pts[i][4] + angle * 1.5, x = sx[i], y = sy[i];
          ctx.moveTo(x + Math.cos(a) * rad, y + Math.sin(a) * rad);
          ctx.lineTo(x + Math.cos(a + 2.0944) * rad, y + Math.sin(a + 2.0944) * rad);
          ctx.lineTo(x + Math.cos(a + 4.1888) * rad, y + Math.sin(a + 4.1888) * rad);
          ctx.closePath();
        }
      }
      ctx.fill();
    }
  }

  function frame(ms) {
    requestAnimationFrame(frame);
    if (!canvas.clientWidth || document.hidden) return;
    if (ms - last < 14) return;   // каждый кадр экрана (до ~70/с): движение идёт по времени, а не по счётчику кадров
    const dt = Math.min(0.05, (ms - last) / 1000 || 0);
    last = ms;
    ease(dt);
    draw(ms / 1000, dt);
  }
  requestAnimationFrame(frame);
  return {setState: s => { state = s; }, setLevel: v => { micLevel = v; }, setBands: a => { for (let i = 0; i < 8; i++) bandIn[i] = +a[i] || 0; }};
})();
