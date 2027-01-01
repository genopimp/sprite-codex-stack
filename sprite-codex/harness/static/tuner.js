// FX2: Tuner tab - effect library plus the full layer editor.
// Every change goes through /api/fx/* (validated + saved atomically);
// validation errors are shown next to the field they belong to.
(function () {
  const $ = (id) => document.getElementById(id);
  const state = { effects: [], openId: null, spec: null, errors: {},
                  history: null, versions: [] };

  const KINDS = ["projectile", "trail", "impact", "residue", "spawn",
                 "shake", "flash", "light", "sound_cue"];
  // Control per field type: num = slider + number, enum = dropdown,
  // color = color picker, ramp = color-ramp editor, bool = checkbox,
  // art/text = text input.
  const SCHEMA = {
    common: [
      { k: "enabled", t: "bool" },
      { k: "start_ms", t: "num", min: 0, max: 5000, step: 5 },
      { k: "duration_ms", t: "num", min: 0, max: 5000, step: 5 },
      { k: "z", t: "num", min: -50, max: 50, step: 1 },
    ],
    projectile: [
      { k: "mode", t: "enum", values: ["sprite", "line", "bolt", "none"] },
      { k: "easing", t: "enum", values: ["linear", "ease_in", "ease_out",
                                         "ease_in_out"] },
      { k: "rotate_to_path", t: "bool" },
      { k: "color", t: "color" },
      { k: "width_px", t: "num", min: 0, max: 128, step: 1 },
      { k: "length_px", t: "num", min: 0, max: 512, step: 1 },
      { k: "segments", t: "num", min: 1, max: 64, step: 1 },
      { k: "jitter", t: "num", min: 0, max: 128, step: 1 },
      { k: "speed_px_per_s", t: "num", min: 0, max: 4000, step: 10 },
      { k: "travel_ms", t: "num", min: 0, max: 10000, step: 10 },
      { k: "arc_height_px", t: "num", min: 0, max: 1024, step: 4 },
      { k: "spin_deg_per_s", t: "num", min: -2000, max: 2000, step: 10 },
      { k: "scale_start", t: "num", min: 0, max: 8, step: 0.05 },
      { k: "scale_end", t: "num", min: 0, max: 8, step: 0.05 },
      { k: "sprite_art", t: "art" },
    ],
    trail: [
      { k: "mode", t: "enum", values: ["particles", "sprite_stamps", "none"] },
      { k: "amount", t: "num", min: 0, max: 200, step: 1 },
      { k: "lifetime_ms", t: "num", min: 0, max: 5000, step: 10 },
      { k: "spread_deg", t: "num", min: 0, max: 360, step: 5 },
      { k: "speed", t: "num", min: 0, max: 500, step: 5 },
      { k: "gravity", t: "num", min: -500, max: 500, step: 5 },
      { k: "size_start", t: "num", min: 0, max: 128, step: 1 },
      { k: "size_end", t: "num", min: 0, max: 128, step: 1 },
      { k: "stamp_interval_ms", t: "num", min: 0, max: 1000, step: 5 },
      { k: "sprite_art", t: "art" },
      { k: "color_ramp", t: "ramp" },
    ],
    impact: [
      { k: "shape", t: "enum", values: ["ring", "disc", "shards"],
        allowEmpty: true },
      { k: "loop", t: "bool" },
      { k: "frame_count", t: "num", min: 1, max: 64, step: 1 },
      { k: "frame_ms", t: "num", min: 0, max: 1000, step: 5 },
      { k: "shape_color", t: "color" },
      { k: "shape_radius_px", t: "num", min: 0, max: 512, step: 1 },
      { k: "burst_count", t: "num", min: 0, max: 200, step: 1 },
      { k: "burst_color", t: "color" },
      { k: "flash_color", t: "color" },
      { k: "flash_ms", t: "num", min: 0, max: 2000, step: 5 },
      { k: "flash_radius_px", t: "num", min: 0, max: 1024, step: 4 },
      { k: "flipbook_art", t: "art" },
      { k: "decal_art", t: "art" },
    ],
    residue: [
      { k: "blob_radius_px", t: "num", min: 0, max: 256, step: 1 },
      { k: "color", t: "color" },
      { k: "linger_turns", t: "num", min: 0, max: 20, step: 1 },
      { k: "fade_ms", t: "num", min: 0, max: 10000, step: 50 },
      { k: "alpha", t: "num", min: 0, max: 1, step: 0.05 },
      { k: "art", t: "art" },
    ],
    spawn: [
      { k: "motion", t: "enum", values: ["scatter", "crawl", "drift",
                                         "fall"] },
      { k: "count", t: "num", min: 0, max: 100, step: 1 },
      { k: "scatter_radius_px", t: "num", min: 0, max: 512, step: 4 },
      { k: "scatter_ms", t: "num", min: 0, max: 5000, step: 10 },
      { k: "lifetime_ms", t: "num", min: 0, max: 10000, step: 50 },
      { k: "fade", t: "bool" },
      { k: "shape", t: "text" },
      { k: "art", t: "art" },
    ],
    shake: [
      { k: "amplitude_px", t: "num", min: 0, max: 64, step: 1 },
      { k: "frequency", t: "num", min: 0, max: 60, step: 0.5 },
    ],
    flash: [
      { k: "color", t: "color" },
      { k: "ms", t: "num", min: 0, max: 2000, step: 5 },
      { k: "alpha", t: "num", min: 0, max: 1, step: 0.05 },
    ],
    light: [
      { k: "color", t: "color" },
      { k: "radius_px", t: "num", min: 0, max: 1024, step: 4 },
      { k: "energy", t: "num", min: 0, max: 16, step: 0.1 },
      { k: "flicker", t: "bool" },
    ],
    sound_cue: [ { k: "cue_id", t: "text" } ],
  };
  async function api(path, body) {
    const opts = body === undefined
      ? {}
      : { method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body) };
    const resp = await fetch(path, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || ("HTTP " + resp.status));
    return data;
  }

  function setStatus(msg) { $("tunerstatus").textContent = msg; }

  // ------------------------------------------------- effect library (FX1)
  async function refreshList() {
    try {
      const data = await api("/api/fx/list");
      state.effects = data.effects || [];
      setStatus("theme: " + data.theme + " \u00b7 " +
                state.effects.length + " effects");
      renderList();
    } catch (err) {
      setStatus("error: " + err.message);
    }
  }

  function renderList() {
    const box = $("tunerlist");
    box.innerHTML = "";
    if (!state.effects.length) {
      const d = document.createElement("div");
      d.className = "empty";
      d.textContent = "No effects for this theme yet. " +
                      "Create one with the button above.";
      box.appendChild(d);
      return;
    }
    state.effects.forEach((eff) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "fxeff" + (state.openId === eff.id ? " on" : "");
      const flags = [eff.shipped ? "shipped" : null,
                     eff.has_working ? "working" : null,
                     eff.seed ? "seed" : null].filter(Boolean).join(" \u00b7 ");
      const b = document.createElement("b");
      b.textContent = eff.name || eff.id;
      const s = document.createElement("small");
      s.textContent = eff.id + (flags ? " \u00b7 " + flags : "");
      btn.appendChild(b);
      btn.appendChild(s);
      btn.addEventListener("click", () => openEffect(eff.id));
      box.appendChild(btn);
    });
  }

  async function openEffect(id) {
    try {
      const data = await api("/api/fx/open", { id: id });
      state.openId = id;
      state.spec = data.spec;
      state.errors = {};
      state.val = data.validation || null;
      renderEditor();
      renderList();
      refreshHistory();
      listVersions();
      refreshPreview();
      watchPreview();
    } catch (err) {
      setStatus("error: " + err.message);
    }
  }

  async function createEffect() {
    const id = ($("tunernewid").value || "").trim();
    if (!id) { setStatus("enter a new effect id first"); return; }
    try {
      await api("/api/fx/create", { id: id });
      $("tunernewid").value = "";
      await refreshList();
      await openEffect(id);
    } catch (err) {
      setStatus("error: " + err.message);
    }
  }

  // ------------------------------------------------- edit plumbing (FX2)
  // Accept a result from any /api/fx edit route: on success the new spec
  // replaces the local one; on rejection the error shows next to `field`.
  function applyResult(data, field, done) {
    state.errors = {};
    state.val = { valid: !!data.saved, errors: data.errors || [],
                  warnings: data.warnings || [] };
    if (data.saved) {
      state.spec = data.spec;
      setStatus("saved" +
                (data.warnings && data.warnings.length
                  ? " \u00b7 " + data.warnings.length + " warnings" : ""));
      renderEditor();
      refreshHistory();
      if (done) done();
    } else {
      state.errors[field || ""] = (data.errors || []).join("; ");
      setStatus((data.errors || ["invalid edit"]).join("; "));
      renderEditor();
    }
  }

  async function commitField(url, body, field, done) {
    try {
      const data = await api(url, body);
      applyResult(data, field, done);
    } catch (err) {
      state.errors = { "": err.message };
      setStatus("error: " + err.message);
      renderEditor();
    }
  }

  function commitLayer(layerId, field, value, done) {
    return commitField("/api/fx/layer_field",
                       { id: state.openId, layer_id: layerId,
                         field: field, value: value },
                       field, done);
  }

  function commitTop(field, value, done) {
    return commitField("/api/fx/top_field",
                       { id: state.openId, field: field, value: value },
                       field, done);
  }

  async function structural(action, extra) {
    const body = Object.assign({ id: state.openId }, extra || {});
    try {
      const data = await api("/api/fx/" + action, body);
      applyResult(data, null, null);
    } catch (err) {
      setStatus("error: " + err.message);
    }
  }
  // ------------------------------------------------- undo/redo, versions
  // FX3: the undo/redo stacks live on the server (fx_work/.../history), so
  // Ctrl+Z / Ctrl+Y and a server restart both keep working.
  async function apiGet(path) {
    const resp = await fetch(path);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) throw new Error(data.error || ("HTTP " + resp.status));
    return data;
  }

  async function refreshHistory() {
    if (!state.openId) return;
    try {
      const h = await apiGet("/api/fx/history?id=" +
                             encodeURIComponent(state.openId));
      state.history = h;
      $("tunerundo").disabled = !h.can_undo;
      $("tunerredo").disabled = !h.can_redo;
      const last = (list) => (list && list.length
        ? ": " + list[list.length - 1] : "");
      $("tunerundo").title = "Undo (Ctrl+Z)" + last(h.undo_labels);
      $("tunerredo").title = "Redo (Ctrl+Y)" + last(h.redo_labels);
      $("tunerhist").textContent = h.undo_count + " undo \u00b7 " +
        h.redo_count + " redo (limit " + h.limit + ")";
    } catch (err) {
      state.history = null;
    }
  }

  async function step(direction) {
    if (!state.openId) return;
    try {
      const data = await api("/api/fx/" + direction, { id: state.openId });
      state.errors = {};
      state.spec = data.spec;
      state.val = { valid: true, errors: [], warnings: data.warnings || [] };
      state.history = data.history || state.history;
      setStatus((direction === "undo" ? "undid " : "redid ") +
                (data.step || direction));
      renderEditor();
      refreshHistory();
    } catch (err) {
      setStatus(err.message);
    }
  }

  async function saveVersion() {
    if (!state.openId) { setStatus("open an effect first"); return; }
    const label = ($("tunerlabel").value || "").trim();
    if (!label) { setStatus("enter a version label first"); return; }
    try {
      const data = await api("/api/fx/version_save",
                             { id: state.openId, label: label });
      $("tunerlabel").value = "";
      setStatus("saved version " + data.version);
      renderVersions(data.versions ? data.versions.versions : []);
    } catch (err) {
      setStatus("error: " + err.message);
    }
  }

  async function listVersions() {
    if (!state.openId) return;
    try {
      const data = await apiGet("/api/fx/version_list?id=" +
                                encodeURIComponent(state.openId));
      renderVersions(data.versions || []);
    } catch (err) {
      setStatus("error: " + err.message);
    }
  }

  function renderVersions(versions) {
    state.versions = versions || [];
    const box = $("tunerversions");
    box.innerHTML = "";
    if (!state.versions.length) {
      box.appendChild(el("div", "empty",
                         "No saved versions yet. Use the label field above."));
      return;
    }
    state.versions.forEach((v) => {
      const row = el("div", "fxverrow");
      const info = el("div", "fxverinfo");
      info.appendChild(el("b", null, v.label || v.name));
      info.appendChild(el("small", null,
                          v.name + " \u00b7 " + (v.saved_at || "?") +
                          " \u00b7 " + v.layers + " layers"));
      row.appendChild(info);
      const mk = (label, title, fn) => {
        const b = el("button", "small", label);
        b.type = "button";
        b.title = title;
        b.addEventListener("click", fn);
        row.appendChild(b);
      };
      mk("Restore", "Restore this version (undoable)",
         () => restoreVersion(v.name));
      mk("Diff", "Compare this version with the working copy",
         () => diffVersion(v.name));
      box.appendChild(row);
    });
  }

  async function restoreVersion(name) {
    if (!state.openId) return;
    if (!window.confirm("Restore version " + name +
                        "? The working copy is replaced (undoable).")) return;
    try {
      const data = await api("/api/fx/version_restore",
                             { id: state.openId, version: name });
      if (data.saved) {
        state.errors = {};
        state.spec = data.spec;
        state.val = { valid: true, errors: [],
                      warnings: data.warnings || [] };
        state.history = data.history || state.history;
        setStatus("restored " + name);
        renderEditor();
        refreshHistory();
        listVersions();
      } else {
        setStatus("cannot restore: " + (data.errors || []).join("; "));
      }
    } catch (err) {
      setStatus("error: " + err.message);
    }
  }

  async function diffVersion(name) {
    if (!state.openId) return;
    const pre = $("tunerdifftext");
    try {
      const data = await api("/api/fx/version_diff",
                             { id: state.openId, version: name });
      pre.textContent = data.equal
        ? name + " is identical to the working copy."
        : data.change_count + " change(s):\n" + data.lines.join("\n");
    } catch (err) {
      pre.textContent = "error: " + err.message;
    }
    $("tunerdiff").open = true;
  }

  // ------------------------------------------------- Godot preview (FX4)
  // The scene watches working.json, so every edit, undo, redo and version
  // restore reloads it on its own; these buttons only launch and stop it.
  let prevTimer = null;

  function renderPreviewStatus(data) {
    const box = $("tunerprevstatus");
    if (!box) return;
    if (!data) { box.textContent = "preview not running"; return; }
    const parts = [data.running ? ("preview running (pid " + data.pid + ")")
                                : "preview not running"];
    if (data.last_write) parts.push("last write " + data.last_write);
    if (data.last_error) parts.push("error: " + data.last_error);
    box.textContent = parts.join(" \u00b7 ");
  }

  function watchPreview() {
    if (!tunerVisible()) {
      if (prevTimer) { clearInterval(prevTimer); prevTimer = null; }
      return;
    }
    if (!prevTimer) prevTimer = setInterval(refreshPreview, 2000);
  }

  async function refreshPreview() {
    watchPreview();
    if (!state.openId) { renderPreviewStatus(null); return; }
    try {
      renderPreviewStatus(await apiGet("/api/fx/preview_status?id=" +
                                       encodeURIComponent(state.openId)));
    } catch (err) {
      renderPreviewStatus(null);
    }
  }

  async function previewStart() {
    if (!state.openId) { setStatus("open an effect first"); return; }
    try {
      const data = await api("/api/fx/preview_start", { id: state.openId });
      renderPreviewStatus(data);
      setStatus(data.reused ? "preview already open (pid " + data.pid + ")"
                            : "preview launched (pid " + data.pid + ")");
    } catch (err) {
      setStatus("preview: " + err.message);
    }
  }

  async function previewStop() {
    if (!state.openId) return;
    try {
      const data = await api("/api/fx/preview_stop", { id: state.openId });
      renderPreviewStatus(data);
      setStatus(data.stopped ? "preview closed (pid " + data.pid_stopped + ")"
                             : "no preview to stop");
    } catch (err) {
      setStatus("preview: " + err.message);
    }
  }

  async function previewBuild() {
    try {
      setStatus("building the game project\u2026");
      const data = await api("/api/fx/preview_build", {});
      setStatus(data.ok ? "build ok" : "build failed (" + data.returncode + ")");
    } catch (err) {
      setStatus("build: " + err.message);
    }
  }

  function tunerVisible() {
    const view = $("tunerview");
    return !!view && !view.hidden;
  }

  function onKeydown(ev) {
    if (!tunerVisible()) return;
    if (!(ev.ctrlKey || ev.metaKey) || ev.altKey) return;
    const tag = (ev.target && ev.target.tagName) || "";
    if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
    const key = (ev.key || "").toLowerCase();
    if (key === "z") {
      ev.preventDefault();
      step(ev.shiftKey ? "redo" : "undo");
    } else if (key === "y") {
      ev.preventDefault();
      step("redo");
    }
  }

  // ------------------------------------------------- editor rendering
  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function errSpan(key) {
    const msg = state.errors[key];
    return msg ? el("span", "fxerr fxflderr", msg) : null;
  }

  function fieldShell(key) {
    const row = el("div", "fxfield");
    row.appendChild(el("span", "fxlabel", key));
    const e = errSpan(key);
    if (e) row.appendChild(e);
    return row;
  }

  function isHexColor(v) {
    return typeof v === "string" && /^#[0-9a-fA-F]{6}$/.test(v);
  }

  function numRow(layer, def) {
    const row = fieldShell(def.k);
    const has = typeof layer[def.k] === "number";
    const range = el("input");
    range.type = "range";
    range.min = def.min; range.max = def.max; range.step = def.step || 1;
    range.value = has ? layer[def.k] : def.min;
    const num = el("input");
    num.type = "number";
    num.min = def.min; num.max = def.max; num.step = def.step || 1;
    if (has) num.value = layer[def.k]; else num.placeholder = "unset";
    const commit = (raw) => {
      if (raw === "" || isNaN(Number(raw))) return;
      commitLayer(layer.id, def.k, Number(raw));
    };
    range.addEventListener("change", () => commit(range.value));
    num.addEventListener("change", () => commit(num.value));
    row.appendChild(range);
    row.appendChild(num);
    return row;
  }

  function boolRow(layer, def) {
    const row = fieldShell(def.k);
    const cb = el("input");
    cb.type = "checkbox";
    cb.checked = layer[def.k] === true;
    cb.addEventListener("change",
                        () => commitLayer(layer.id, def.k, cb.checked));
    row.appendChild(cb);
    return row;
  }

  function enumRow(layer, def) {
    const row = fieldShell(def.k);
    const sel = el("select");
    const cur = layer[def.k];
    if (def.allowEmpty || cur === undefined || cur === null) {
      const o = el("option", null, "\u2014 unset \u2014");
      o.value = "";
      sel.appendChild(o);
    }
    def.values.forEach((v) => {
      const o = el("option", null, v);
      o.value = v;
      sel.appendChild(o);
    });
    sel.value = (cur === undefined || cur === null) ? "" : cur;
    sel.addEventListener("change", () => commitLayer(
      layer.id, def.k, sel.value === "" ? null : sel.value));
    row.appendChild(sel);
    return row;
  }

  function colorRow(layer, def) {
    const row = fieldShell(def.k);
    const inp = el("input");
    inp.type = "color";
    inp.value = isHexColor(layer[def.k]) ? layer[def.k] : "#ffffff";
    inp.addEventListener("change",
                         () => commitLayer(layer.id, def.k, inp.value));
    row.appendChild(inp);
    return row;
  }

  function textRow(layer, def) {
    const row = fieldShell(def.k);
    const inp = el("input");
    inp.type = "text";
    const v = layer[def.k];
    if (typeof v === "string") inp.value = v;
    else if (v !== undefined && v !== null) inp.value = JSON.stringify(v);
    // empty text removes the field (back to the procedural fallback)
    inp.addEventListener("change", () => commitLayer(
      layer.id, def.k, inp.value === "" ? null : inp.value));
    row.appendChild(inp);
    return row;
  }

  function rampRow(layer, def) {
    const row = fieldShell(def.k);
    const stops = Array.isArray(layer[def.k]) ? layer[def.k] : [];
    const commitRamp = (next) => commitLayer(layer.id, def.k, next);
    const list = el("div", "fxramplist");
    stops.forEach((stop, i) => {
      const line = el("div", "fxrampstop");
      const col = el("input");
      col.type = "color";
      col.value = isHexColor(stop.color) ? stop.color : "#ffffff";
      col.addEventListener("change", () => {
        const next = stops.map((s) => Object.assign({}, s));
        next[i].color = col.value;
        commitRamp(next);
      });
      const pos = el("input");
      pos.type = "number";
      pos.min = "0"; pos.max = "1"; pos.step = "0.05";
      if (typeof stop.position === "number") pos.value = stop.position;
      else pos.placeholder = "unset";
      pos.addEventListener("change", () => {
        const next = stops.map((s) => Object.assign({}, s));
        if (pos.value === "") delete next[i].position;
        else next[i].position = Number(pos.value);
        commitRamp(next);
      });
      const rm = el("button", "small", "\u00d7");
      rm.type = "button";
      rm.title = "Remove stop";
      rm.addEventListener("click", () =>
        commitRamp(stops.filter((_, j) => j !== i)));
      line.appendChild(col);
      line.appendChild(pos);
      line.appendChild(rm);
      list.appendChild(line);
    });
    const add = el("button", "small", "+ stop");
    add.type = "button";
    add.addEventListener("click", () => {
      const last = stops.length ? stops[stops.length - 1] : null;
      const at = last && typeof last.position === "number"
        ? Math.min(1, last.position + 0.1) : 0;
      commitRamp(stops.concat([{ color: "#ffffff", position: at }]));
    });
    row.appendChild(list);
    row.appendChild(add);
    return row;
  }

  function fieldRow(layer, def) {
    switch (def.t) {
      case "num": return numRow(layer, def);
      case "bool": return boolRow(layer, def);
      case "enum": return enumRow(layer, def);
      case "color": return colorRow(layer, def);
      case "ramp": return rampRow(layer, def);
      default: return textRow(layer, def);
    }
  }
  function topRow(key, control) {
    const row = fieldShell(key);
    row.insertBefore(control, row.childNodes[1] || null);
    return row;
  }

  function nameTopRow(spec) {
    const inp = el("input");
    inp.type = "text";
    inp.value = typeof spec.name === "string" ? spec.name : "";
    inp.addEventListener("change", () => commitTop("name", inp.value,
                                                   refreshList));
    return topRow("name", inp);
  }

  function numTopRow(key, def, spec) {
    const inp = el("input");
    inp.type = "number";
    inp.min = def.min; inp.max = def.max; inp.step = def.step;
    if (typeof spec[key] === "number") inp.value = spec[key];
    inp.addEventListener("change", () => {
      if (inp.value !== "" && !isNaN(Number(inp.value))) {
        commitTop(key, Number(inp.value));
      }
    });
    return topRow(key, inp);
  }

  function layerCard(layer, index, count) {
    const card = el("div", "fxlayer");
    const head = el("div", "fxlayerhead");
    const en = el("input");
    en.type = "checkbox";
    en.checked = layer.enabled !== false;
    en.title = "Enable / disable this layer";
    en.addEventListener("change", () => structural("layer_enabled",
      { layer_id: layer.id, enabled: en.checked }));
    head.appendChild(en);
    head.appendChild(el("span", "fxkind", layer.kind || "?"));
    head.appendChild(el("b", null, layer.id || "(no id)"));
    head.appendChild(el("span", "fxgrow"));
    const mk = (label, title, fn, disabled) => {
      const b = el("button", "small", label);
      b.type = "button";
      b.title = title;
      b.disabled = !!disabled;
      b.addEventListener("click", fn);
      head.appendChild(b);
    };
    mk("\u2191", "Move up", () => structural("layer_move",
      { layer_id: layer.id, direction: "up" }), index === 0);
    mk("\u2193", "Move down", () => structural("layer_move",
      { layer_id: layer.id, direction: "down" }), index === count - 1);
    mk("\u29c9", "Duplicate layer", () => structural("layer_duplicate",
      { layer_id: layer.id }));
    mk("\u2715", "Remove layer", () => {
      if (window.confirm("Remove layer '" + layer.id + "'?")) {
        structural("layer_remove", { layer_id: layer.id });
      }
    });
    card.appendChild(head);
    const fields = el("div", "fxfields");
    const defs = SCHEMA.common.filter((d) => d.k !== "enabled")
      .concat(SCHEMA[layer.kind] || []);
    defs.forEach((def) => fields.appendChild(fieldRow(layer, def)));
    // unknown fields on this layer stay editable as raw text
    const known = new Set(defs.map((d) => d.k));
    known.add("id"); known.add("kind"); known.add("enabled");
    Object.keys(layer).forEach((k) => {
      if (!known.has(k)) {
        fields.appendChild(textRow(layer, { k: k, t: "text" }));
      }
    });
    card.appendChild(fields);
    return card;
  }

  function updateValid() {
    const val = $("tunervalid");
    const v = state.val;
    if (!v) { val.textContent = ""; return; }
    if (v.valid) {
      val.textContent = "valid \u00b7 " + (v.warnings || []).length +
                        " warnings";
      val.className = "fxok";
    } else {
      val.textContent = "INVALID \u00b7 " + (v.errors || []).join("; ");
      val.className = "fxerr";
    }
  }

  function renderEditor() {
    const box = $("tunereditor");
    box.innerHTML = "";
    const spec = state.spec;
    if (!spec) {
      box.appendChild(el("div", "empty",
                         "Open an effect to edit its layers."));
      updateValid();
      return;
    }
    if (state.errors[""]) {
      box.appendChild(el("div", "fxerr", state.errors[""]));
    }
    const top = el("div", "fxfields fxtopfields");
    top.appendChild(nameTopRow(spec));
    top.appendChild(numTopRow("duration_budget_ms",
                              { min: 0, max: 10000, step: 10 }, spec));
    top.appendChild(numTopRow("time_scale",
                              { min: 0.05, max: 8, step: 0.05 }, spec));
    box.appendChild(top);
    const layers = Array.isArray(spec.layers) ? spec.layers : [];
    layers.forEach((layer, i) => box.appendChild(layerCard(layer, i,
                                                           layers.length)));
    const add = el("div", "fxaddlayer");
    const sel = el("select");
    KINDS.forEach((k) => {
      const o = el("option", null, k);
      o.value = k;
      sel.appendChild(o);
    });
    const btn = el("button", "small", "+ Add layer");
    btn.type = "button";
    btn.addEventListener("click", () => structural("layer_add",
                                                   { kind: sel.value }));
    add.appendChild(el("span", null, "Add a layer:"));
    add.appendChild(sel);
    add.appendChild(btn);
    box.appendChild(add);
    $("tunerjson").textContent = JSON.stringify(spec, null, 2);
    updateValid();
    // FX5: the canvas preview replays whatever the editor now shows
    if (window.fxCanvas) window.fxCanvas.reload();
  }

  window.fxTuner = { refreshList: refreshList,
                     refreshPreview: refreshPreview,
                     state: state };
  $("tunerrefresh").addEventListener("click", refreshList);
  $("btntunercreate").addEventListener("click", createEffect);
  $("tunerpreview").addEventListener("click", previewStart);
  $("tunerpreviewstop").addEventListener("click", previewStop);
  $("tunerpreviewbuild").addEventListener("click", previewBuild);
  $("tunerundo").addEventListener("click", () => step("undo"));
  $("tunerredo").addEventListener("click", () => step("redo"));
  $("tunersavever").addEventListener("click", saveVersion);
  $("tunerlistver").addEventListener("click", listVersions);
  document.addEventListener("keydown", onKeydown);
  renderEditor();
})();