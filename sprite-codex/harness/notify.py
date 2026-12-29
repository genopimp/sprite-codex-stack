# -*- coding: utf-8 -*-
"""SH5: optional "notify me when done" completion notice.

When a run reaches a terminal stage (done, failed, cancelled) and the run
was started with notify set, exactly one signed webhook POST is sent.
Topic and webhook settings are read from disk at runtime; this repository
is public, so the topic, URL and secret are NEVER written into code,
tests, logs, README or commit messages:

  topic file   : D:\\LLM\\ntfy_topic.txt        (plain text, first non-empty line)
  webhook file : D:\\LLM\\monitor\\webhook.json  (keys: url, secret, signature_header)

Signing: HMAC-SHA256 over "<unix seconds>.<exact compact JSON body>",
lowercase hex, sent in the signature_header (default
x-llama-core-signature) as "t=<ts>,v1=<hex>". Missing config files are a
silent no-op. A notification failure must never fail the run: only a
generic failure note is logged (never the URL, topic or secret).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import time
import urllib.request
from pathlib import Path

# Config locations, read at runtime (never hard-code their contents here).
TOPIC_PATH = Path(r"D:\LLM\ntfy_topic.txt")
WEBHOOK_PATH = Path(r"D:\LLM\monitor\webhook.json")
DEFAULT_SIGNATURE_HEADER = "x-llama-core-signature"
TERMINAL_STAGES = ("done", "failed", "cancelled")


def load_ntfy_topic(path=None):
    """First non-empty line of the topic file; None when missing/empty."""
    p = Path(path) if path is not None else TOPIC_PATH
    try:
        text = p.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    for line in text.splitlines():
        s = line.strip()
        if s:
            return s
    return None


def load_webhook(path=None):
    """Webhook config {url, secret, signature_header}; None when the file is
    missing, unparseable, or has no url. Never returns the config elsewhere."""
    p = Path(path) if path is not None else WEBHOOK_PATH
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    url = str(raw.get("url") or "").strip()
    if not url:
        return None
    return {
        "url": url,
        "secret": str(raw.get("secret") or "").strip() or None,
        "signature_header": (str(raw.get("signature_header") or "").strip()
                             or DEFAULT_SIGNATURE_HEADER),
    }


def sign_payload(secret: str, ts: int, body: str) -> str:
    """HMAC-SHA256 over '<ts>.<body>', lowercase hex digest."""
    msg = ("%d.%s" % (int(ts), body)).encode("utf-8")
    return hmac.new(str(secret).encode("utf-8"), msg, hashlib.sha256).hexdigest()


def build_payload(state: dict, stage: str, topic, now=None) -> dict:
    """Compact notification payload for a finished run (no secrets in it)."""
    ts = int(now) if now is not None else int(time.time())
    label = {"done": "finished", "failed": "failed",
             "cancelled": "cancelled"}.get(stage, stage)
    rid = state.get("run_id")
    title = "Sprite harness run %s %s" % (rid or "?", label)
    bits = ["run %s" % rid if rid else "run", "stage: %s" % stage]
    source = str(state.get("source") or "")
    if source:
        bits.append(source if source.startswith("pool:") else "source: %s"
                    % Path(source).name)
    error = state.get("error")
    if error:
        bits.append("error: %s" % error)
    return {
        "event": "sprite_harness_run_end",
        "run_id": rid,
        "stage": stage,
        "title": title,
        "message": " - ".join(bits),
        "topic": topic,
        "time": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts)),
        "source": "sprite-codex-harness",
    }


def build_signed_request(cfg: dict, payload: dict, ts=None):
    """Return (body_bytes, headers) for the signed webhook POST."""
    body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    t = int(ts) if ts is not None else int(time.time())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "SpriteCodexHarness/1.0",
    }
    if cfg.get("secret"):
        sig = sign_payload(cfg["secret"], t, body)
        headers[cfg.get("signature_header") or DEFAULT_SIGNATURE_HEADER] = \
            "t=%d,v1=%s" % (t, sig)
    return body.encode("utf-8"), headers


def _http_post(url: str, body: bytes, headers: dict, timeout: float = 10.0) -> bool:
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return 200 <= getattr(r, "status", 200) < 300


def send_run_end(state: dict, stage=None, *, topic_path=None, webhook_path=None,
                 sender=None, log=None, now=None) -> bool:
    """Send at most one completion notification for a terminal run stage.

    `sender(url, body_bytes, headers) -> bool` is injectable for tests;
    the default performs the real HTTP POST. Never raises: missing config
    is a no-op (returns False) and send failures are reported through
    `log(msg)` with a generic message only - never the URL, topic or secret.
    """
    try:
        stage = stage or state.get("stage")
        if stage not in TERMINAL_STAGES:
            return False
        cfg = load_webhook(webhook_path)
        if cfg is None:
            if log:
                log("completion notification skipped: webhook not configured")
            return False
        topic = load_ntfy_topic(topic_path)
        payload = build_payload(state or {}, stage, topic, now=now)
        body, headers = build_signed_request(cfg, payload, ts=now)
        post = sender or _http_post
        ok = bool(post(cfg["url"], body, headers))
        if log:
            log("completion notification sent" if ok
                else "WARNING: completion notification failed")
        return ok
    except Exception as exc:  # noqa: BLE001 - never fail a run over a notice
        if log:
            log("WARNING: completion notification failed (%s)" % type(exc).__name__)
        return False
    msg = ("%d.%s" % (int(ts), body)).encode("utf-8")
    return hmac.new(str(secret).encode("utf-8"), msg, hashlib.sha256).hexdigest()