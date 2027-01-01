// FX5: fast in-browser canvas preview of the open effect (approximate).
// Plays the working spec: projectile path with arc and easing, trails,
// bursts, spawns, shake, flash, light and residue. Chosen PNGs (resolved
// by /api/fx/preview_data) are drawn when present, procedural shapes
// otherwise. The Godot preview stays the exact reference.
(function () {
  const $ = (id) => document.getElementById(id);
  const cv = { data: null, t: 0, playing: false, loop: true,
               last: null, images: {}, raf: null };

  const W = 640, H = 360, CX = W / 2, CY = H / 2;
  const DEFAULT_COLOR = "#ffffff";

  function tuner() { return window.fxTuner || {}; }
  function state() { return tuner().state || {}; }

  // ------------------------------------------------------------ helpers
  function hash(str) {
    let h = 2166136261;
    for (let i = 0; i < String(str).length; i++) {
      h ^= String(str).charCodeAt(i);
      h = Math.imul(h, 16777619);
    }
    return (h >>> 0) / 4294967295;
  }

  function lerp(a, b, p) { return a + (b - a) * p; }
  function clamp01(v) { return v < 0 ? 0 : v > 1 ? 1 : v; }

  function easing(kind, p) {
    switch (kind) {
      case "ease_in": return p * p;
      case "ease_out": return 1 - (1 - p) * (1 - p);
      case "ease_in_out":
        return p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
      default: return p;
    }
  }

  function rampColor(ramp, p, fallback) {
    if (!Array.isArray(ramp) || !ramp.length) return fallback;
    const stops = ramp.filter((s) => s && typeof s.color === "string");
    if (!stops.length) return fallback;
    let lo = stops[0];
    for (const s of stops) {
      if (typeof s.position === "number" && s.position <= p) lo = s;
    }
    return lo.color;
  }

  // quadratic bezier path for one projectile layer
  function projectileLayer(layer) {
    const dur = typeof layer.duration_ms === "number" && layer.duration_ms > 0
      ? layer.duration_ms : 120;
    const speed = typeof layer.speed_px_per_s === "number"
      ? layer.speed_px_per_s : 640;
    const dist = Math.max(80, Math.min(W - 80, speed * dur / 1000));
    const arc = typeof layer.arc_height_px === "number"
      ? layer.arc_height_px : 0;
    return { dur, dist, arc,
             p0: { x: CX - dist / 2, y: CY },
             p1: { x: CX, y: CY - arc * 2 },
             p2: { x: CX + dist / 2, y: CY } };
  }

  function bezier(tr, p) {
    const q = 1 - p;
    return {
      x: q * q * tr.p0.x + 2 * q * p * tr.p1.x + p * p * tr.p2.x,
      y: q * q * tr.p0.y + 2 * q * p * tr.p1.y + p * p * tr.p2.y,
    };
  }

  function pathAngle(tr, p) {
    const q = 1 - p;
    const dx = 2 * q * (tr.p1.x - tr.p0.x) + 2 * p * (tr.p2.x - tr.p1.x);
    const dy = 2 * q * (tr.p1.y - tr.p0.y) + 2 * p * (tr.p2.y - tr.p1.y);
    return Math.atan2(dy, dx);
  }

  function artUrl(artId) {
    const map = cv.data && cv.data.art;
    if (!artId || !map || !(artId in map)) return null;
    return map[artId];
  }

  function loadImage(url) {
    if (!url) return null;
    if (!(url in cv.images)) {
      const img = new Image();
      img.onload = () => drawAt(cv.t);
      img.src = url;
      cv.images[url] = img;
    }
    const img = cv.images[url];
    return img.complete && img.naturalWidth > 0 ? img : null;
  }

  function withAlpha(hex, alpha) {
    const m = /^#([0-9a-fA-F]{6})$/.exec(hex || "");
    if (!m) return hex || DEFAULT_COLOR;
    const n = parseInt(m[1], 16);
    return "rgba(" + ((n >> 16) & 255) + "," + ((n >> 8) & 255) + "," +
           (n & 255) + "," + alpha + ")";
  }

  // ------------------------------------------------------------ layers
  function layerActive(layer, t) {
    if (layer.enabled === false) return false;
    const start = layer.start_ms || 0;
    const dur = layer.duration_ms || 0;
    return t >= start && t <= start + Math.max(dur, 1);
  }

  function layerProgress(layer, t) {
    const start = layer.start_ms || 0;
    const dur = Math.max(1, layer.duration_ms || 1);
    return clamp01((t - start) / dur);
  }

  function drawImage(ctx, img, x, y, size, angle, alpha) {
    ctx.save();
    ctx.globalAlpha = clamp01(alpha);
    ctx.translate(x, y);
    if (angle) ctx.rotate(angle);
    ctx.drawImage(img, -size / 2, -size / 2, size, size);
    ctx.restore();
  }

  function drawProjectile(ctx, layer, t) {
    const mode = layer.mode || "none";
    if (mode === "none") return;
    const tr = projectileLayer(layer);
    const p = easing(layer.easing || "linear", layerProgress(layer, t));
    const pos = bezier(tr, p);
    const angle = pathAngle(tr, p);
    const spin = (layer.spin_deg_per_s || 0) * t / 1000;
    const scale = lerp(typeof layer.scale_start === "number"
                       ? layer.scale_start : 1,
                       typeof layer.scale_end === "number"
                       ? layer.scale_end : 1, p);
    const img = loadImage(artUrl(layer.sprite_art));
    const size = Math.max(4, (layer.length_px || 24)) * scale;
    if (img) {
      const rot = layer.rotate_to_path ? angle : spin;
      drawImage(ctx, img, pos.x, pos.y, size, rot, 1);
      return;
    }
    // procedural bolt / line: a colored streak along the path
    const color = layer.color || DEFAULT_COLOR;
    const width = Math.max(1, layer.width_px || 4);
    const len = Math.max(4, layer.length_px || 24);
    const jitter = layer.jitter || 0;
    ctx.save();
    ctx.translate(pos.x, pos.y);
    ctx.rotate(mode === "bolt" ? angle + spin : angle);
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.lineCap = "round";
    ctx.shadowColor = color;
    ctx.shadowBlur = width;
    ctx.beginPath();
    if (mode === "bolt") {
      const segs = Math.max(2, layer.segments || 5);
      ctx.moveTo(-len / 2, 0);
      for (let i = 1; i <= segs; i++) {
        const jx = -len / 2 + (len * i) / segs;
        const jy = (hash(layer.id + i) - 0.5) * 2 * jitter;
        ctx.lineTo(jx, jy);
      }
    } else {
      ctx.moveTo(-len / 2, 0);
      ctx.lineTo(len / 2, 0);
    }
    ctx.stroke();
    ctx.restore();
  }

  function trailEasing(layer) {
    // trails follow the projectile's easing when one shares the start time
    const spec = state().spec;
    if (spec && Array.isArray(spec.layers)) {
      for (const l of spec.layers) {
        if (l && l.kind === "projectile" && l.enabled !== false
            && l.start_ms === (layer.start_ms || 0)) {
          return l.easing || "linear";
        }
      }
    }
    return layer.easing || "linear";
  }

  function drawTrail(ctx, layer, t) {
    const mode = layer.mode || "none";
    if (mode === "none") return;
    const amount = Math.max(0, Math.min(200, layer.amount || 12));
    const life = Math.max(1, layer.lifetime_ms || 150);
    const spread = (layer.spread_deg || 0) * Math.PI / 180;
    const speed = layer.speed || 0;
    const gravity = layer.gravity || 0;
    const sizeStart = typeof layer.size_start === "number" ? layer.size_start : 6;
    const sizeEnd = typeof layer.size_end === "number" ? layer.size_end : 1;
    const img = loadImage(artUrl(layer.sprite_art));
    const start = layer.start_ms || 0;
    const tr = projectileLayer(layer);
    const headP = easing(trailEasing(layer), layerProgress(layer, t));
    for (let i = 0; i < amount; i++) {
      const age = (t - start) - (i / Math.max(1, amount)) * life;
      if (age < 0) continue;
      const lifeP = clamp01(age / life);
      const baseP = clamp01(headP - (i / Math.max(1, amount)) * 0.15);
      const pos = bezier(tr, baseP);
      const a = hash(layer.id + "a" + i) * spread - spread / 2;
      const dir = pathAngle(tr, baseP);
      pos.x += Math.cos(dir + Math.PI / 2) * Math.sin(a) * speed * age / 1000
             + Math.cos(dir) * speed * age / 2000;
      pos.y += Math.sin(dir + Math.PI / 2) * Math.sin(a) * speed * age / 1000
             + 0.5 * gravity * (age / 1000) * (age / 1000) * 100;
      const size = lerp(sizeStart, sizeEnd, lifeP);
      const alpha = 1 - lifeP;
      const color = rampColor(layer.color_ramp, lifeP, DEFAULT_COLOR);
      if (img) {
        drawImage(ctx, img, pos.x, pos.y, size, 0, alpha);
      } else {
        ctx.save();
        ctx.globalAlpha = clamp01(alpha);
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(pos.x, pos.y, Math.max(0.5, size / 2), 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    }
  }
  function drawImpact(ctx, layer, t) {
    if (t < (layer.start_ms || 0)) return;
    const q = layerProgress(layer, t);
    const tr = projectileLayer({ duration_ms: layer.duration_ms,
                                 speed_px_per_s: 640 });
    const at = bezier(tr, 1);
    const img = loadImage(artUrl(layer.flipbook_art));
    if (img) {
      const frames = Math.max(1, layer.frame_count || 4);
      const frameMs = Math.max(1, layer.frame_ms || 30);
      let frame = Math.floor((t - (layer.start_ms || 0)) / frameMs);
      if (layer.loop) frame = frame % frames;
      else if (frame >= frames) return;
      drawImage(ctx, img, at.x, at.y,
                Math.max(16, layer.shape_radius_px || 32) * 2, 0,
                1 - q * 0.2);
      return;
    }
    const color = layer.shape_color || layer.burst_color || DEFAULT_COLOR;
    const radius = Math.max(2, layer.shape_radius_px || 24);
    const shape = layer.shape || (layer.burst_count ? null : "ring");
    ctx.save();
    ctx.globalAlpha = clamp01(1 - q);
    if (shape === "disc") {
      ctx.fillStyle = color;
      ctx.beginPath();
      ctx.arc(at.x, at.y, radius * (0.2 + 0.8 * easing("ease_out", q)), 0,
              Math.PI * 2);
      ctx.fill();
    } else {
      ctx.strokeStyle = color;
      ctx.lineWidth = 3;
      ctx.beginPath();
      ctx.arc(at.x, at.y, radius * (0.2 + 0.8 * easing("ease_out", q)), 0,
              Math.PI * 2);
      ctx.stroke();
    }
    const bursts = Math.max(0, Math.min(200, layer.burst_count || 0));
    if (bursts) {
      ctx.strokeStyle = layer.burst_color || color;
      ctx.lineWidth = 2;
      for (let i = 0; i < bursts; i++) {
        const a = (i / bursts) * Math.PI * 2 + hash(layer.id + i) * 0.6;
        const r0 = radius * 0.3 * easing("ease_out", q);
        const r1 = radius * (0.6 + 0.8 * hash(layer.id + "r" + i))
                 * easing("ease_out", q);
        ctx.beginPath();
        ctx.moveTo(at.x + Math.cos(a) * r0, at.y + Math.sin(a) * r0);
        ctx.lineTo(at.x + Math.cos(a) * r1, at.y + Math.sin(a) * r1);
        ctx.stroke();
      }
    }
    ctx.restore();
    const flashMs = layer.flash_ms || 0;
    if (flashMs > 0) {
      const e = t - (layer.start_ms || 0);
      if (e < flashMs) {
        const fr = Math.max(4, layer.flash_radius_px || radius * 3);
        const g = ctx.createRadialGradient(at.x, at.y, 0, at.x, at.y, fr);
        g.addColorStop(0, withAlpha(layer.flash_color || color,
                                    0.8 * (1 - e / flashMs)));
        g.addColorStop(1, withAlpha(layer.flash_color || color, 0));
        ctx.fillStyle = g;
        ctx.fillRect(at.x - fr, at.y - fr, fr * 2, fr * 2);
      }
    }
  }

  function drawResidue(ctx, layer, t) {
    if (t < (layer.start_ms || 0)) return;
    const fade = Math.max(1, layer.fade_ms || 500);
    const e = t - (layer.start_ms || 0);
    const alpha = clamp01(typeof layer.alpha === "number" ? layer.alpha : 1)
              * clamp01(1 - e / fade);
    if (alpha <= 0) return;
    const tr = projectileLayer({ duration_ms: layer.duration_ms,
                                 speed_px_per_s: 640 });
    const at = bezier(tr, 1);
    const img = loadImage(artUrl(layer.art));
    const radius = Math.max(2, layer.blob_radius_px || 16);
    if (img) drawImage(ctx, img, at.x, at.y, radius * 2, 0, alpha);
    else {
      ctx.save();
      ctx.globalAlpha = alpha;
      ctx.fillStyle = layer.color || DEFAULT_COLOR;
      ctx.beginPath();
      ctx.arc(at.x, at.y, radius, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
  }
  function drawSpawn(ctx, layer, t) {
    if (t < (layer.start_ms || 0)) return;
    const q = layerProgress(layer, t);
    const count = Math.max(0, Math.min(100, layer.count || 5));
    const radius = Math.max(0, layer.scatter_radius_px || 40);
    const scatterMs = Math.max(1, layer.scatter_ms || 100);
    const motion = layer.motion || "scatter";
    const alpha = layer.fade ? clamp01(1 - q) : 1;
    const img = loadImage(artUrl(layer.art));
    const color = layer.color || "#b7f0a1";
    const age = t - (layer.start_ms || 0);
    for (let i = 0; i < count; i++) {
      const a = hash(layer.id + "s" + i) * Math.PI * 2;
      const r = radius * (0.3 + 0.7 * hash(layer.id + "r" + i));
      const spreadP = clamp01(age / scatterMs);
      let x = CX + Math.cos(a) * r * (motion === "scatter" ? spreadP : 1);
      let y = CY + Math.sin(a) * r * (motion === "scatter" ? spreadP : 1);
      if (motion === "crawl") {
        const k = 1 - 0.5 * q;
        x = CX + (x - CX) * k;
        y = CY + (y - CY) * k;
      }
      if (motion === "drift") {
        x += Math.sin(age / 200 + i) * 6;
        y -= age / 40;
      }
      if (motion === "fall") {
        y += 0.5 * 200 * (age / 1000) * (age / 1000) * 100;
      }
      if (img) drawImage(ctx, img, x, y, 14, 0, alpha);
      else {
        ctx.save();
        ctx.globalAlpha = clamp01(alpha);
        ctx.fillStyle = color;
        ctx.beginPath();
        if (layer.shape === "square") ctx.rect(x - 4, y - 4, 8, 8);
        else ctx.arc(x, y, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    }
  }

  function shakeOffset(layer, t) {
    if (!layerActive(layer, t)) return { x: 0, y: 0 };
    const q = layerProgress(layer, t);
    const amp = layer.amplitude_px || 0;
    const freq = layer.frequency || 10;
    const decay = 1 - q;
    return { x: Math.sin(t / 1000 * freq * Math.PI * 2) * amp * decay,
             y: Math.cos(t / 1000 * freq * Math.PI * 1.7) * amp * decay * 0.6 };
  }

  function drawFlash(ctx, layer, t) {
    const ms = Math.max(1, layer.ms || 50);
    const e = t - (layer.start_ms || 0);
    if (e < 0 || e > ms) return;
    const alpha = clamp01(typeof layer.alpha === "number" ? layer.alpha : 0.8)
              * (1 - e / ms);
    ctx.fillStyle = withAlpha(layer.color || DEFAULT_COLOR, alpha);
    ctx.fillRect(0, 0, W, H);
  }

  function drawLight(ctx, layer, t) {
    if (!layerActive(layer, t)) return;
    const q = layerProgress(layer, t);
    const radius = Math.max(4, layer.radius_px || 60);
    const energy = typeof layer.energy === "number" ? layer.energy : 1;
    let alpha = clamp01(0.25 * energy) * (1 - q * 0.5);
    if (layer.flicker) alpha *= 0.65 + 0.35 * Math.sin(t / 40);
    const tr = projectileLayer({ duration_ms: layer.duration_ms,
                                 speed_px_per_s: 640 });
    const at = bezier(tr, clamp01(q));
    const g = ctx.createRadialGradient(at.x, at.y, 0, at.x, at.y, radius);
    g.addColorStop(0, withAlpha(layer.color || "#ffd27f", alpha));
    g.addColorStop(1, withAlpha(layer.color || "#ffd27f", 0));
    ctx.fillStyle = g;
    ctx.fillRect(at.x - radius, at.y - radius, radius * 2, radius * 2);
  }

  // ------------------------------------------------------------ timeline
  function duration() {
    const d = cv.data && cv.data.duration_ms;
    return typeof d === "number" && d > 0 ? d : 200;
  }

  function timeScale() {
    const s = cv.data && cv.data.time_scale;
    return typeof s === "number" && s > 0 ? s : 1;
  }

  function syncTimeText(t) {
    const total = duration();
    const scrub = $("fxcanvastime");
    if (scrub) {
      scrub.max = String(total);
      if (document.activeElement !== scrub) {
        scrub.value = String(Math.round(t));
      }
    }
    const label = $("fxcanvastimetext");
    if (label) {
      label.textContent = Math.round(t) + " / " + Math.round(total) + " ms";
    }
  }

  function drawAt(t) {
    const canvas = $("fxcanvas");
    if (!canvas || !canvas.getContext) return;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = "#14121f";
    ctx.fillRect(0, 0, W, H);
    const spec = cv.data && cv.data.spec;
    if (!spec) { syncTimeText(t); return; }
    const layers = (Array.isArray(spec.layers) ? spec.layers : [])
      .slice()
      .sort((a, b) => ((a.z || 0) - (b.z || 0)) ||
                       ((a.start_ms || 0) - (b.start_ms || 0)));
    let sx = 0, sy = 0;
    for (const layer of layers) {
      if (layer && layer.kind === "shake") {
        const off = shakeOffset(layer, t);
        sx += off.x;
        sy += off.y;
      }
    }
    ctx.save();
    ctx.translate(sx, sy);
    for (const layer of layers) {
      if (!layer || !layerActive(layer, t)) continue;
      switch (layer.kind) {
        case "projectile": drawProjectile(ctx, layer, t); break;
        case "trail": drawTrail(ctx, layer, t); break;
        case "impact": drawImpact(ctx, layer, t); break;
        case "residue": drawResidue(ctx, layer, t); break;
        case "spawn": drawSpawn(ctx, layer, t); break;
        case "light": drawLight(ctx, layer, t); break;
        case "flash": drawFlash(ctx, layer, t); break;
        default: break;  // shake moves the scene; sound_cue is silent
      }
    }
    ctx.restore();
    syncTimeText(t);
  }

  function updatePlayButton() {
    const btn = $("fxcanvasplay");
    if (btn) {
      btn.innerHTML = cv.playing ? "&#10073;&#10073; Pause"
                                 : "&#9654; Play";
    }
  }

  function tick(now) {
    cv.raf = null;
    if (!cv.playing) return;
    if (cv.last === null) cv.last = now;
    const dt = (now - cv.last) * timeScale();
    cv.last = now;
    let t = cv.t + dt;
    const total = duration();
    if (t >= total) {
      if (cv.loop) t = t % total;
      else { t = total; cv.playing = false; updatePlayButton(); }
    }
    cv.t = t;
    drawAt(t);
    if (cv.playing) cv.raf = requestAnimationFrame(tick);
  }

  function play() {
    if (cv.playing) return;
    cv.playing = true;
    cv.last = null;
    updatePlayButton();
    cv.raf = requestAnimationFrame(tick);
  }

  function pause() {
    cv.playing = false;
    updatePlayButton();
    if (cv.raf) { cancelAnimationFrame(cv.raf); cv.raf = null; }
  }

  function seek(t) {
    cv.t = Math.max(0, Math.min(duration(), t));
    drawAt(cv.t);
  }

  async function reload() {
    const st = state();
    const id = st.openId;
    if (!id || !st.spec) {
      cv.data = null;
      pause();
      cv.t = 0;
      const canvas = $("fxcanvas");
      if (canvas && canvas.getContext) {
        const ctx = canvas.getContext("2d");
        ctx.clearRect(0, 0, W, H);
      }
      syncTimeText(0);
      return;
    }
    try {
      const resp = await fetch("/api/fx/preview_data?id=" +
                               encodeURIComponent(id));
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) throw new Error(data.error || ("HTTP " + resp.status));
      cv.data = data;
      seek(Math.min(cv.t, duration()));
    } catch (err) {
      cv.data = null;
      syncTimeText(0);
    }
  }

  // ------------------------------------------------------------ wiring
  document.addEventListener("DOMContentLoaded", () => {
    const playBtn = $("fxcanvasplay");
    if (playBtn) {
      playBtn.addEventListener("click", () => {
        if (cv.playing) pause(); else play();
      });
    }
    const loop = $("fxcanvasloop");
    if (loop) loop.addEventListener("change", () => { cv.loop = loop.checked; });
    const scrub = $("fxcanvastime");
    if (scrub) scrub.addEventListener("input", () => {
      seek(Number(scrub.value) || 0);
    });
    drawAt(0);
    reload();
  });

  window.fxCanvas = { reload: reload, play: play, pause: pause, seek: seek };
})();