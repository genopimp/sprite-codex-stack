// FX1: Tuner tab - effect library list, open an effect, show its raw JSON
// read-only. Full editing arrives with FX2.
(function () {
  const $ = (id) => document.getElementById(id);
  const state = { effects: [], openId: null };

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

  async function refreshList() {
    try {
      const data = await api("/api/fx/list");
      state.effects = data.effects || [];
      $("tunerstatus").textContent =
        "theme: " + data.theme + " \u00b7 " + state.effects.length + " effects";
      renderList();
    } catch (err) {
      $("tunerstatus").textContent = "error: " + err.message;
    }
  }

  function renderList() {
    const box = $("tunerlist");
    box.innerHTML = "";
    if (!state.effects.length) {
      const d = document.createElement("div");
      d.className = "empty";
      d.textContent = "No effects for this theme yet. Create one with the button above.";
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
      $("tunerjson").textContent = JSON.stringify(data.spec, null, 2);
      const v = data.validation || { valid: true, errors: [], warnings: [] };
      const val = $("tunervalid");
      if (v.valid) {
        val.textContent = "valid \u00b7 " + (v.warnings || []).length + " warnings";
        val.className = "fxok";
      } else {
        val.textContent = "INVALID \u00b7 " + (v.errors || []).join("; ");
        val.className = "fxerr";
      }
      renderList();
    } catch (err) {
      $("tunerstatus").textContent = "error: " + err.message;
    }
  }

  async function createEffect() {
    const id = ($("tunernewid").value || "").trim();
    if (!id) {
      $("tunerstatus").textContent = "enter a new effect id first";
      return;
    }
    try {
      await api("/api/fx/create", { id: id });
      $("tunernewid").value = "";
      await refreshList();
      await openEffect(id);
    } catch (err) {
      $("tunerstatus").textContent = "error: " + err.message;
    }
  }

  window.fxTuner = { refreshList: refreshList };
  $("tunerrefresh").addEventListener("click", refreshList);
  $("btntunercreate").addEventListener("click", createEffect);
})();