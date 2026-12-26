# -*- coding: utf-8 -*-
"""CLIP token counting + prompt trimming for SDXL (77-token limit incl.
specials -> keep subjects at <= 75 tokens).

Uses the real CLIPTokenizer offline from the SDXL snapshot in
D:\\LLM\\art-gen\\hf-cache when available; otherwise falls back to a
conservative word/character estimate and still trims.
"""
from __future__ import annotations

import os
import re

MAX_SUBJECT_TOKENS = 75
HF_CACHE = r"D:\LLM\art-gen\hf-cache"
SDXL_REPO_DIR = os.path.join(HF_CACHE, "hub", "models--stabilityai--stable-diffusion-xl-base-1.0")

_tokenizer = None
_tokenizer_failed = False


def _find_sdxl_tokenizer_dir():
    snaps = os.path.join(SDXL_REPO_DIR, "snapshots")
    if not os.path.isdir(snaps):
        return None
    best = None
    for name in sorted(os.listdir(snaps)):
        cand = os.path.join(snaps, name, "tokenizer")
        if os.path.isfile(os.path.join(cand, "vocab.json")):
            best = cand
            break
    return best


def _load_tokenizer():
    """Lazily load the cached CLIP tokenizer, offline only. Returns None on
    any problem (never raises)."""
    global _tokenizer, _tokenizer_failed
    if _tokenizer is not None or _tokenizer_failed:
        return _tokenizer
    tok_dir = _find_sdxl_tokenizer_dir()
    if not tok_dir:
        _tokenizer_failed = True
        return None
    try:
        old_home = os.environ.get("HF_HOME")
        old_offline = os.environ.get("HF_HUB_OFFLINE")
        os.environ["HF_HOME"] = HF_CACHE
        os.environ["HF_HUB_OFFLINE"] = "1"
        from transformers import CLIPTokenizer
        _tokenizer = CLIPTokenizer(vocab_file=os.path.join(tok_dir, "vocab.json"),
                                   merges_file=os.path.join(tok_dir, "merges.txt"))
        if old_home is None:
            os.environ.pop("HF_HOME", None)
        else:
            os.environ["HF_HOME"] = old_home
        if old_offline is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = old_offline
    except Exception:  # noqa: BLE001 - never let tokenizer loading break a run
        _tokenizer = None
        _tokenizer_failed = True
    return _tokenizer


def count_tokens(text: str, use_transformers: bool = True) -> int:
    """Token count with the real CLIP tokenizer when cached, else a
    conservative estimate (words * 1.3, rounded up, + small margin)."""
    text = text.strip()
    if not text:
        return 0
    if use_transformers:
        tok = _load_tokenizer()
        if tok is not None:
            try:
                return len(tok.encode(text, add_special_tokens=True))
            except Exception:  # noqa: BLE001
                pass
    words = re.findall(r"\w+|[^\w\s]", text)
    return int(len(words) * 1.3) + 2


def trim_prompt(text: str, limit: int = MAX_SUBJECT_TOKENS,
                use_transformers: bool = True) -> str:
    """Trim a subject prompt to <= limit CLIP tokens by dropping trailing
    comma-separated phrases. Always returns a non-empty prompt when the
    input is non-empty."""
    text = re.sub(r"\s+", " ", text.strip())
    if not text:
        return text
    if count_tokens(text, use_transformers) <= limit:
        return text
    phrases = [p.strip() for p in text.split(",") if p.strip()]
    while len(phrases) > 1 and count_tokens(", ".join(phrases), use_transformers) > limit:
        phrases.pop()
    joined = ", ".join(phrases)
    # If even a single phrase is too long, cut words from the end.
    if count_tokens(joined, use_transformers) > limit:
        words = joined.split(" ")
        while len(words) > 1 and count_tokens(" ".join(words), use_transformers) > limit:
            words.pop()
        joined = " ".join(words)
    return joined.rstrip(" ,;")


def strip_style_boilerplate(text: str) -> str:
    """Remove generic style boilerplate that the baker adds itself, plus
    multiplicity words that split frames into several mini sprites."""
    banned = [
        "pixel art", "pixel-art", "16-bit", "16 bit", "sprite sheet", "sprite",
        "transparent background", "white background", "grey background",
        "gray background", "high quality", "best quality",
    ]
    multiplicity = ["thrice", "triplet", "trio of", "three ", "multiple ", "several "]
    out = text
    low = out.lower()
    for phrase in banned + multiplicity:
        low = low.replace(phrase, " ")
    # collapse leftover artifacts
    out = re.sub(r"\s{2,}", " ", low).strip(" ,;.")
    # fix capitalisation lightly
    if out and out[0].isalpha():
        out = out[0].upper() + out[1:]
    return out