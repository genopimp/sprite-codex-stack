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


def rewrite_prompt(raw_description: str, timeout: float = 90.0,
                   base_url: str | None = None) -> str | None:
    """Ask Qwen (local by default, or base_url e.g. Monolith) to turn a raw
    description into a crisp SDXL subject prompt. Returns None on any failure
    (caller falls back to source text)."""
    try:
        resp = http_json_post(
            _base(base_url) + "/v1/chat/completions",
            {
                "messages": [
                    {"role": "system", "content": REWRITE_SYSTEM},
                    {"role": "user", "content": raw_description},
                ],
                "temperature": 0.4,
                "max_tokens": 512,
                "stream": False,
                # Qwen4 (--jinja) otherwise burns the token budget on <think>
                # reasoning and returns an empty or truncated rewrite.
                "chat_template_kwargs": {"enable_thinking": False},
            },
            timeout=timeout,
        )
        text = resp["choices"][0]["message"]["content"].strip()
        text = text.strip().strip('"').strip("`")
        return text or None
    except Exception:  # noqa: BLE001 - rewriting is best-effort
        return None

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
                         qa_scores: dict | None, user_note: str = "") -> str:
    qa = qa_scores if isinstance(qa_scores, dict) else {}
    lines = [
        "Original description:",
        str(raw_description or "").strip() or "(none)",
        "",
        "Previous SDXL prompt:",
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
    lines += ["", "Write the improved SDXL subject prompt now."]
    return "\n".join(lines)


def refine_prompt(raw_description: str, previous_prompt: str,
                  qa_scores: dict | None, user_note: str = "",
                  base_url: str | None = None, timeout: float = 90.0) -> str:
    """Ask Qwen (local by default, or base_url e.g. Monolith) to improve a
    previous SDXL subject prompt using QA feedback + optional user note.

    Always returns a usable prompt: falls back to previous_prompt (or the raw
    description) when Qwen is offline, errors, or returns nothing."""
    import clip_trim

    fallback = (previous_prompt or "").strip() or (raw_description or "").strip()
    try:
        resp = http_json_post(
            _base(base_url) + "/v1/chat/completions",
            {
                "messages": [
                    {"role": "system", "content": REFINE_SYSTEM},
                    {"role": "user", "content": build_refine_message(
                        raw_description, previous_prompt, qa_scores, user_note)},
                ],
                "temperature": 0.45,
                "max_tokens": 512,
                "stream": False,
                # Qwen4 (--jinja) otherwise spends the budget on <think>.
                "chat_template_kwargs": {"enable_thinking": False},
            },
            timeout=timeout,
        )
        text = resp["choices"][0]["message"]["content"] or ""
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
