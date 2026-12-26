# -*- coding: utf-8 -*-
"""Optional Qwen prompt rewriting + local llama-server HTTP helpers."""
from __future__ import annotations

import json
import urllib.error
import urllib.request

LLAMA_URL = "http://127.0.0.1:8080"

REWRITE_SYSTEM = (
    "You rewrite sprite descriptions as crisp SDXL pixel-art SUBJECT prompts. "
    "Rules:\n"
    "- Output ONLY the rewritten prompt text, one line, no quotes, no explanations.\n"
    "- Describe the subject concretely: pose/orientation, body, key motifs, materials, "
    "and rich saturated colors.\n"
    "- Do NOT include generic style boilerplate such as 'pixel art', '16-bit', "
    "'sprite', 'transparent background', 'white background', 'grey background', "
    "'high quality' - the renderer adds framing itself.\n"
    "- Do NOT use multiplicity words like 'thrice', 'triplet', 'three', 'multiple' "
    "- they split the frame into several mini sprites.\n"
    "- Keep it under 60 words, comma-separated phrases.\n"
    "- Prefer rich saturated colors so the subject does not wash out."
)


def http_json_post(url: str, payload: dict, timeout: float = 120.0):
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def http_json_get(url: str, timeout: float = 5.0):
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read().decode("utf-8", "replace")
        return json.loads(body) if body.strip() else None


def _base(base_url: str | None = None) -> str:
    """Selected llama-server base URL (defaults to local Alienware)."""
    return (base_url or LLAMA_URL).rstrip("/")


def llama_is_up(timeout: float = 3.0, base_url: str | None = None) -> bool:
    try:
        h = http_json_get(_base(base_url) + "/health", timeout=timeout)
        return bool(h and h.get("status") == "ok")
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- FLUX.2 klein
GENERATOR_FLUX = "comfyui_flux2_klein"
FLUX_MAX_CHARS = 1200
FLUX_MAX_WORDS = 220

_FLUX_ALIASES = {"comfyui_flux2_klein", "comfyui", "comfy", "flux", "flux2",
                 "flux2_klein", "comfyui_flux2"}


def is_flux(generator) -> bool:
    """True when the generator id names ComfyUI FLUX.2 klein 4B."""
    g = str(generator or "sdxl").strip().lower().replace("-", "_").replace(" ", "_")
    return g in _FLUX_ALIASES


_FLUX_RULES = (
    "Context: the renderer is FLUX.2 klein 4B (distilled). Its text encoder is "
    "Qwen3-4B, which reads hundreds of tokens, so there is no 77-token CLIP limit. "
    "It runs at cfg=1 with the negative prompt zeroed out, so there is NO negative "
    "prompt: every framing constraint must be stated positively in the prompt.\n"
    "Rules:\n"
    "- Output ONLY the prompt text, one clean paragraph, no quotes, no markdown, "
    "no labels, no explanations.\n"
    "- Write 90-150 words of concrete natural-language description.\n"
    "- Name the exact primary, secondary and accent colors explicitly (for example "
    "'deep oxblood crimson cloak, tarnished brass lantern, pale bone mask, glowing "
    "cyan eyes'). Never leave a color vague.\n"
    "- Name concrete materials and textures (knitted cord, tarnished brass, wet "
    "chitin, frayed linen, cracked bone...).\n"
    "- Name every distinct part so nothing basic is dropped: head / hat / face and "
    "eyes; torso and garments; limbs, hands and feet; held props and signature "
    "motifs. Say what each part looks like and what color it is.\n"
    "- End with positive single-sprite framing: a single centered full-body "
    "front-facing character, head to toe visible with margin around it, bold dark "
    "pixel outlines, crisp readable silhouette, flat clean neutral background, no "
    "ground, no floor, no shadow, no scenery, no text, no extra copies. For an "
    "object or item, say a single centered object shown whole instead.\n"
    "- Do NOT write the phrases 'pixel art sprite', 'game asset' or 'transparent "
    "background' - the renderer prepends and appends those itself.\n"
    "- Do NOT use multiplicity words like 'thrice', 'triplet', 'trio', 'multiple' "
    "or 'several' - they split the frame into several mini sprites."
)

REWRITE_SYSTEM_FLUX = (
    "You write rich, specific image prompts for a single dark-surreal game sprite "
    "rendered by FLUX.2 klein 4B.\n" + _FLUX_RULES
)

REFINE_SYSTEM_FLUX = (
    "You improve the image prompt of a single dark-surreal game sprite that was "
    "already rendered by FLUX.2 klein 4B and critiqued by a visual QA reviewer.\n"
    + _FLUX_RULES + "\n"
    "Refinement rules:\n"
    "- KEEP what worked in the previous prompt (subject, pose, palette that matched).\n"
    "- Directly fix every weakness named in the QA notes, and re-state any basic "
    "feature, color or part that the render dropped.\n"
    "- If accuracy is below 7, reinforce the missing motifs from the original "
    "description and the structured attributes.\n"
    "- If render_quality is below 7, stress one single centered subject with a "
    "crisp readable silhouette and clean contrast.\n"
    "- If anchor_ease is below 7, make the head, limbs, hands and core distinct, "
    "with the subject front-facing.\n"
    "- If style_cohesion is below 7, use bolder simpler shapes, bold dark outlines "
    "and a limited saturated palette.\n"
    "- Apply the user's guidance note if one is given."
)

_SPEC_FIELDS = (
    ("name", "Name"),
    ("category", "Category"),
    ("description", "Description"),
    ("colors", "Colors"),
    ("materials", "Materials"),
    ("silhouette_pose", "Silhouette / pose"),
    ("features_parts", "Features / parts"),
    ("props_motifs", "Props / motifs"),
)


def _flat(value) -> str:
    """Flatten a structured attribute (str / list / dict) to readable text."""
    if value is None:
        return ""
    if isinstance(value, dict):
        parts = []
        for k, v in value.items():
            t = _flat(v)
            if t:
                parts.append(f"{k}: {t}")
        return "; ".join(parts)
    if isinstance(value, (list, tuple)):
        return ", ".join(t for t in (_flat(v) for v in value) if t)
    return " ".join(str(value).split())


def format_structured_spec(spec: dict | None) -> str:
    """Readable block of a concept's structured attributes ('' if none)."""
    if not isinstance(spec, dict):
        return ""
    lines = []
    for key, label in _SPEC_FIELDS:
        t = _flat(spec.get(key))
        if t:
            lines.append(f"- {label}: {t}")
    return "\n".join(lines)


def _spec_of(structured_spec, source=None) -> dict | None:
    if isinstance(structured_spec, dict):
        return structured_spec
    if isinstance(source, dict):
        keys = ("colors", "materials", "silhouette_pose", "features_parts", "props_motifs")
        if any(_flat(source.get(k)) for k in keys):
            return source
    return None


def cap_flux_prompt(text: str, max_chars: int = FLUX_MAX_CHARS,
                    max_words: int = FLUX_MAX_WORDS) -> str:
    """Generous safety cap for FLUX prompts (never the 77-token CLIP trim)."""
    text = " ".join(str(text or "").split())
    words = text.split(" ")
    if len(words) > max_words:
        text = " ".join(words[:max_words])
    if len(text) > max_chars:
        cut = text[:max_chars]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        text = cut
    return text.rstrip(" ,;")


def _clean_flux_output(text: str) -> str:
    text = re_sub_think(text or "")
    text = text.strip()
    if text.startswith("\x60\x60\x60"):
        text = text.strip("\x60")
        text = text.split("\n", 1)[1] if "\n" in text else text
    text = " ".join(text.split())
    text = text.strip().strip('"').strip("'").strip("\x60").strip()
    # drop a leading label like "Prompt:" if the model added one
    import re
    text = re.sub(r"^(?:improved |flux(?:\.2)? )?prompt\s*:\s*", "", text, flags=re.I)
    return text


def _chat(messages, base_url=None, timeout=120.0, max_tokens=768, temperature=0.4):
    resp = http_json_post(
        _base(base_url) + "/v1/chat/completions",
        {
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
            "chat_template_kwargs": {"enable_thinking": False},
        },
        timeout=timeout,
    )
    return resp["choices"][0]["message"].get("content") or ""


REFINE_SYSTEM = (
    "You improve SDXL pixel-art SUBJECT prompts for a sprite that was already "
    "rendered and critiqued by a visual QA reviewer. "
    "Rules:\n"
    "- Output ONLY the improved prompt text, one line, no quotes, no explanations.\n"
    "- KEEP what worked in the previous prompt (subject, pose, palette that matched).\n"
    "- Directly fix every weakness named in the QA notes.\n"
    "- If accuracy is below 7, reinforce the missing motifs from the original "
    "description.\n"
    "- If render_quality is below 7, ask for one single centered silhouette with "
    "clean contrast and readable shapes.\n"
    "- If anchor_ease is below 7, make the head, limbs and core distinct, with the "
    "subject front-facing.\n"
    "- If style_cohesion is below 7, use bolder, simpler shapes and a limited "
    "saturated palette.\n"
    "- Apply the user's guidance note if one is given.\n"
    "- Do NOT include generic style boilerplate such as 'pixel art', '16-bit', "
    "'sprite', 'transparent background', 'white background', 'grey background', "
    "'high quality' - the renderer adds framing itself.\n"
    "- Do NOT use multiplicity words like 'thrice', 'triplet', 'three', 'multiple' "
    "- they split the frame into several mini sprites.\n"
    "- Keep it under 60 words, comma-separated phrases."
)

_QA_FIELDS = ("accuracy", "render_quality", "anchor_ease", "style_cohesion", "overall")


def build_refine_message(raw_description: str, previous_prompt: str,
                         qa_scores: dict | None, user_note: str = "",
                         generator: str = "sdxl",
                         structured_spec: dict | None = None) -> str:
    flux = is_flux(generator)
    qa = qa_scores if isinstance(qa_scores, dict) else {}
    lines = [
        "Original description:",
        str(raw_description or "").strip() or "(none)",
        "",
    ]
    spec_txt = format_structured_spec(structured_spec)
    if spec_txt:
        lines += ["Structured attributes:", spec_txt, ""]
    lines += [
        "Previous FLUX.2 prompt:" if flux else "Previous SDXL prompt:",
        str(previous_prompt or "").strip() or "(none)",
        "",
        "QA scores (1-10):",
    ]
    any_score = False
    for k in _QA_FIELDS:
        v = qa.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            lines.append(f"- {k}: {v}")
            any_score = True
    if not any_score:
        lines.append("- (no scores available)")
    notes = str(qa.get("notes") or "").strip()
    lines += ["", "QA critique notes:", notes or "(none)"]
    note = str(user_note or "").strip()
    if note:
        lines += ["", "User guidance for this loop:", note]
    lines += ["", "Write the improved FLUX.2 sprite prompt now." if flux
              else "Write the improved SDXL subject prompt now."]
    return "\n".join(lines)


def _rewrite_user_message(raw_description: str, structured_spec, flux: bool) -> str:
    spec_txt = format_structured_spec(structured_spec)
    raw = str(raw_description or "").strip()
    if not spec_txt:
        return raw
    return ("Source description:\n" + (raw or "(none)") + "\n\nStructured attributes:\n"
            + spec_txt + "\n\nWrite the "
            + ("FLUX.2 sprite prompt" if flux else "SDXL subject prompt") + " now.")


def rewrite_prompt(raw_description: str, timeout: float = 90.0,
                   base_url: str | None = None, generator: str = "sdxl",
                   structured_spec: dict | None = None) -> str | None:
    """Ask Qwen (local by default, or base_url e.g. Monolith) to turn a raw
    description into a generator-specific subject prompt: a tight <60-word
    SDXL prompt (default), or a rich 90-150 word FLUX.2 klein prompt when
    generator is comfyui_flux2_klein. Returns None on any failure
    (caller falls back to source text)."""
    flux = is_flux(generator)
    try:
        text = _chat(
            [
                {"role": "system", "content": REWRITE_SYSTEM_FLUX if flux else REWRITE_SYSTEM},
                {"role": "user", "content": _rewrite_user_message(
                    raw_description, structured_spec, flux)},
            ],
            base_url=base_url, timeout=timeout,
            max_tokens=768 if flux else 512, temperature=0.4,
        ).strip()
        if flux:
            text = cap_flux_prompt(_clean_flux_output(text))
        else:
            text = text.strip().strip('"').strip("`")
        return text or None
    except Exception:  # noqa: BLE001 - rewriting is best-effort
        return None


def refine_prompt(raw_description: str, previous_prompt: str,
                  qa_scores: dict | None, user_note: str = "",
                  base_url: str | None = None, timeout: float = 90.0,
                  generator: str = "sdxl",
                  structured_spec: dict | None = None) -> str:
    """Ask Qwen (local by default, or base_url e.g. Monolith) to improve a
    previous subject prompt using QA feedback + optional user note. The
    generator selects the SDXL (<60 words) or FLUX.2 (90-150 words) rules.

    Always returns a usable prompt: falls back to previous_prompt (or the raw
    description) when Qwen is offline, errors, or returns nothing."""
    import clip_trim

    flux = is_flux(generator)
    fallback = (previous_prompt or "").strip() or (raw_description or "").strip()
    try:
        text = _chat(
            [
                {"role": "system", "content": REFINE_SYSTEM_FLUX if flux else REFINE_SYSTEM},
                {"role": "user", "content": build_refine_message(
                    raw_description, previous_prompt, qa_scores, user_note,
                    generator=generator, structured_spec=structured_spec)},
            ],
            base_url=base_url, timeout=timeout,
            max_tokens=768 if flux else 512, temperature=0.45,
        )
        if flux:
            text = cap_flux_prompt(_clean_flux_output(text))
            return text or fallback
        # drop any stray reasoning block and take the first non-empty line
        text = re_sub_think(text)
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        text = lines[0] if lines else ""
        text = text.strip().strip('"').strip("`").strip()
        if text:
            text = clip_trim.strip_style_boilerplate(text) or text
        return text or fallback
    except Exception:  # noqa: BLE001 - refinement is best-effort
        return fallback


def re_sub_think(text: str) -> str:
    import re
    return re.sub(r"<think>.*?</think>", "", str(text or ""), flags=re.S | re.I)


# ---------------------------------------------------------------- concepts
CONCEPT_CATEGORIES = ("character", "item", "prop", "enemy", "archetype")

CONCEPT_JSON_SYSTEM = (
    "You are a concept designer for dark-surreal 16-bit style game sprites. "
    "You describe each sprite concretely and visually so an image model can draw "
    "it without guessing.\n"
    "Rules:\n"
    "- Output ONLY valid JSON, no markdown, no code fences, no commentary.\n"
    "- Every concept object has exactly these keys: id, name, category, slot, "
    "description, colors, materials, silhouette_pose, features_parts, props_motifs.\n"
    "- id: short snake_case identifier. category: one of character, item, prop, "
    "enemy, archetype. slot: the equipment/body slot or category.\n"
    "- description: 1-3 sentences describing the whole subject.\n"
    "- colors: an object {\"primary\": ..., \"secondary\": ..., \"accent\": ...} "
    "naming exact colors (e.g. 'deep oxblood crimson', 'tarnished brass', "
    "'glowing cyan').\n"
    "- materials: concrete materials and textures.\n"
    "- silhouette_pose: overall silhouette, proportions and pose/orientation "
    "(front-facing unless told otherwise).\n"
    "- features_parts: distinct parts - head/hat/face/eyes, torso/garments, "
    "limbs/hands/feet - each with its look and color.\n"
    "- props_motifs: held props, worn gear and signature motifs.\n"
    "- Make each concept visually distinct from the others."
)


def parse_json_loose(text: str):
    """Parse JSON from an LLM reply: strips <think> blocks and code fences,
    then falls back to the outermost {...} or [...] span."""
    import re
    t = re_sub_think(text or "").strip()
    t = re.sub(r"^```(?:json)?\s*", "", t, flags=re.I)
    t = re.sub(r"\s*```$", "", t).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    starts = [i for i in (t.find("["), t.find("{")) if i >= 0]
    if not starts:
        raise ValueError("LLM reply contained no JSON")
    start = min(starts)
    end = max(t.rfind("]"), t.rfind("}"))
    if end <= start:
        raise ValueError("LLM reply contained no complete JSON")
    return json.loads(t[start:end + 1])


def _slug(text: str) -> str:
    import re
    t = re.sub(r"[^a-z0-9]+", "_", str(text or "").lower()).strip("_")
    return t[:48]


def normalize_concept_spec(raw, category: str = "character", index: int = 0):
    """Coerce one LLM concept object into the structured spec shape."""
    if isinstance(raw, str):
        raw = {"description": raw}
    if not isinstance(raw, dict):
        return None
    name = _flat(raw.get("name") or raw.get("title"))
    desc = _flat(raw.get("description") or raw.get("visual_design") or raw.get("lore"))
    if not name and not desc:
        return None
    out = {}
    cid = _slug(raw.get("id") or raw.get("slug") or name or desc.split(",")[0])
    out["id"] = cid or f"concept_{index + 1}"
    out["name"] = name or out["id"].replace("_", " ").title()
    cat = _flat(raw.get("category")).lower() or str(category or "character")
    out["category"] = cat
    out["slot"] = _flat(raw.get("slot")) or cat
    out["description"] = desc or name
    colors = raw.get("colors") or raw.get("palette")
    if isinstance(colors, dict):
        out["colors"] = {str(k): _flat(v) for k, v in colors.items() if _flat(v)}
    elif isinstance(colors, (list, tuple)):
        vals = [_flat(c) for c in colors if _flat(c)]
        keys = ("primary", "secondary", "accent")
        out["colors"] = {keys[i] if i < 3 else f"color_{i + 1}": v for i, v in enumerate(vals)}
    else:
        out["colors"] = _flat(colors)
    for key, alts in (("materials", ("materials", "textures")),
                      ("silhouette_pose", ("silhouette_pose", "silhouette", "anatomy_and_silhouette", "pose")),
                      ("features_parts", ("features_parts", "features", "parts", "anatomy")),
                      ("props_motifs", ("props_motifs", "props", "motifs", "gear_and_progression_hook"))):
        val = ""
        for a in alts:
            if _flat(raw.get(a)):
                val = raw.get(a)
                break
        out[key] = val if isinstance(val, (list, dict)) else _flat(val)
    return out


def _unwrap(data, keys):
    if isinstance(data, dict):
        for key in keys:
            if isinstance(data.get(key), (list, dict)):
                return data[key]
    return data


def generate_concepts(brief: str, category: str = "character", count: int = 4,
                      style_notes: str = "", base_url: str | None = None,
                      timeout: float = 300.0) -> list:
    """Ask Qwen4 for `count` structured sprite concept specs. Raises
    RuntimeError when the LLM is unreachable or returns unusable output."""
    count = max(1, min(int(count or 1), 12))
    user = [f"Brief / theme: {str(brief or '').strip() or '(open - invent fitting dark-surreal sprites)'}",
            f"Category: {category or 'character'}",
            f"Number of concepts: {count}"]
    if str(style_notes or "").strip():
        user.append(f"Style notes: {str(style_notes).strip()}")
    user.append(f"Return a JSON array of exactly {count} concept objects.")
    try:
        text = _chat(
            [{"role": "system", "content": CONCEPT_JSON_SYSTEM},
             {"role": "user", "content": "\n".join(user)}],
            base_url=base_url, timeout=timeout,
            max_tokens=min(6000, 700 * count + 400), temperature=0.8,
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"concept generation failed: {exc}") from exc
    try:
        data = _unwrap(parse_json_loose(text),
                       ("concepts", "items", "sprites", "archetypes", "data"))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"concept generation returned invalid JSON: {exc}") from exc
    if isinstance(data, dict):
        data = [data]
    if not isinstance(data, list):
        raise RuntimeError("concept generation returned no list")
    out, seen = [], set()
    for i, raw in enumerate(data):
        spec = normalize_concept_spec(raw, category=category, index=i)
        if spec is None:
            continue
        base, n = spec["id"], 2
        while spec["id"] in seen:
            spec["id"] = f"{base}_{n}"
            n += 1
        seen.add(spec["id"])
        out.append(spec)
    if not out:
        raise RuntimeError("concept generation returned no usable concepts")
    return out[:count]


def _concept_json_call(concept: dict, guidance: str, base_url, timeout, task_lines):
    known = {k: concept.get(k) for k in (
        "id", "name", "category", "slot", "description", "colors", "materials",
        "silhouette_pose", "features_parts", "props_motifs", "sdxl_prompt")}
    for k in ("hook", "anatomy_and_silhouette", "palette", "gear_and_progression_hook",
              "visual_design", "lore", "category_vibe"):
        if concept.get(k):
            known[k] = concept.get(k)
    user = ["Existing concept (JSON):", json.dumps(known, ensure_ascii=False, indent=1)]
    user += list(task_lines)
    if str(guidance or "").strip():
        user += ["", "User guidance: " + str(guidance).strip()]
    user += ["", "Return ONE JSON concept object with every structured attribute "
             "filled in concretely. Keep the same id and name, and keep existing "
             "details unless the guidance says otherwise."]
    text = _chat(
        [{"role": "system", "content": CONCEPT_JSON_SYSTEM},
         {"role": "user", "content": "\n".join(user)}],
        base_url=base_url, timeout=timeout, max_tokens=1500, temperature=0.5,
    )
    data = _unwrap(parse_json_loose(text), ("concept", "item"))
    if isinstance(data, list):
        data = next((d for d in data if isinstance(d, dict)), None)
    return normalize_concept_spec(data, category=concept.get("category") or "character")


def _merge_spec(concept: dict, spec: dict) -> dict:
    merged = dict(concept)
    for key in ("description", "colors", "materials", "silhouette_pose",
                "features_parts", "props_motifs"):
        if _flat(spec.get(key)):
            merged[key] = spec[key]
    if not _flat(merged.get("slot")) and _flat(spec.get("slot")):
        merged["slot"] = spec["slot"]
    return merged


def enrich_concept(concept: dict, guidance: str = "", base_url: str | None = None,
                   timeout: float = 240.0) -> dict:
    """Fill / enrich a concept's structured visual attributes via Qwen4 JSON.
    Returns the merged concept (original values kept where the LLM gave
    nothing). Raises RuntimeError on LLM failure."""
    concept = dict(concept or {})
    try:
        spec = _concept_json_call(concept, guidance, base_url, timeout, [])
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"concept enrichment failed: {exc}") from exc
    if spec is None:
        raise RuntimeError("concept enrichment returned no usable JSON object")
    return _merge_spec(concept, spec)


def _qa_lines(qa_scores) -> list:
    qa = qa_scores if isinstance(qa_scores, dict) else {}
    lines = ["QA scores (1-10):"]
    any_score = False
    for k in _QA_FIELDS:
        v = qa.get(k)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            lines.append(f"- {k}: {v}")
            any_score = True
    if not any_score:
        lines.append("- (no scores available)")
    lines += ["", "QA critique notes:", str(qa.get("notes") or "").strip() or "(none)"]
    return lines


def refine_to_concept(instance_or_spec: dict, qa_scores: dict | None,
                      user_note: str = "", base_url: str | None = None,
                      timeout: float = 240.0) -> dict:
    """Synthesize a brand-new, highly refined structured Concept spec from a
    rendered sprite: its original description, previous prompt, Qwen4 visual
    QA scores + critique notes and the user's tweak note. Keeps what worked
    and concretely fixes every critique. Raises RuntimeError on failure."""
    src = dict(instance_or_spec or {})
    if qa_scores is None and isinstance(src.get("scores"), dict):
        qa_scores = src.get("scores")
    if not user_note:
        user_note = str(src.get("user_note") or "")
    base = {
        "id": src.get("base_id") or src.get("id"),
        "name": src.get("name"),
        "category": src.get("category"),
        "slot": src.get("slot"),
        "description": src.get("description") or "",
        "colors": src.get("colors"),
        "materials": src.get("materials"),
        "silhouette_pose": src.get("silhouette_pose"),
        "features_parts": src.get("features_parts"),
        "props_motifs": src.get("props_motifs"),
    }
    prev = src.get("prompt") or src.get("sdxl_prompt") or src.get("previous_prompt") or ""
    task = ["", "Prompt that was rendered:", str(prev).strip() or "(none)", ""]
    task += _qa_lines(qa_scores)
    if str(user_note or "").strip():
        task += ["", "User tweak note for this sprite:", str(user_note).strip()]
    task += ["", "This sprite was rendered and critiqued. Write a brand-new, highly "
             "refined concept: KEEP what worked (features the critique praises, "
             "matching palette and silhouette) and concretely FIX every weakness "
             "named in the QA critique and the user note - missing parts, wrong "
             "colors, unclear shapes, extra copies, backgrounds. Be explicit about "
             "exact colors, materials and every body part and prop."]
    try:
        spec = _concept_json_call(base, "", base_url, timeout, task)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"refine-to-concept failed: {exc}") from exc
    if spec is None:
        raise RuntimeError("refine-to-concept returned no usable JSON object")
    out = _merge_spec(base, spec)
    for k in ("id", "name", "category", "slot"):
        if not _flat(out.get(k)) and _flat(base.get(k)):
            out[k] = base[k]
    return out
