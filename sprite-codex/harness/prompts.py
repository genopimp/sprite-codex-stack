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