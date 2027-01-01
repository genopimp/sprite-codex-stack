# -*- coding: utf-8 -*-
"""FX6: art generation jobs - FLUX still + Monolith QA, re-prompt loop.

One job generates a still for one art slot with the existing FLUX
pipeline (generator comfyui_flux2_klein via comfy_backend), scores it
with the existing Monolith visual QA (qa.py, PASS_THRESHOLD 6.0) and
re-prompts and regenerates while the score stays below the threshold.
The best still is assigned to the art id (working art folder) and its
prompt is recorded so it can be regenerated.

Jobs run on a background thread and never block editing. The generator
and scorer are injectable callables so the tests use fakes only - no
generation, no network, no ComfyUI or llama-server process.
"""
from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path

import comfy_backend
import fx_art
import qa

DEFAULT_GENERATOR = comfy_backend.GENERATOR_COMFY  # comfyui_flux2_klein
DEFAULT_ATTEMPTS = 3
MAX_ATTEMPTS = 8
DEFAULT_SIZE = (64, 64)
# re-prompt additions per retry: keep the concept, push readability
REPROMPT_ADDITIONS = (
    "bold clean silhouette, strong contrast against the background",
    "simple readable shapes, crisp edges, high contrast, minimal detail",
    "large clear focal shape, dramatic lighting, no fine text or clutter",
)


class FxArtGenError(Exception):
    """User-facing generation error (no prompt, bad slot, ...)."""


def reprompt(prompt: str, attempt: int) -> str:
    """Deterministic re-prompt: append one readability push per retry."""
    base = str(prompt or "").strip()
    addition = REPROMPT_ADDITIONS[(max(1, int(attempt)) - 1)
                                  % len(REPROMPT_ADDITIONS)]
    if addition.lower() in base.lower():
        return base
    return f"{base}, {addition}" if base else addition


def comfy_generate(prompt: str, seed: int, out_path, size=DEFAULT_SIZE) -> str:
    """Default generator: one still through the existing FLUX pipeline.

    Renders with comfyui_flux2_klein, removes the background with the
    existing transparent cutout (comfy_backend.remove_background_flood)
    and saves the cutout PNG to out_path. Returns the path.
    """
    import io
    from PIL import Image
    flux_prompt = comfy_backend.format_flux_prompt(prompt)
    wf = comfy_backend.build_workflow(flux_prompt, int(seed),
                                      filename_prefix="spritecodex_fx",
                                      width=512, height=512)
    pid = comfy_backend.submit_workflow(wf)
    images = comfy_backend.wait_for_images(pid)
    raw = Image.open(io.BytesIO(comfy_backend.download_image(images[0])))
    raw.load()
    cut = comfy_backend.remove_background_flood(raw.convert("RGB"))
    cut = comfy_backend.crop_and_fit(cut, size)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cut.save(out_path)
    return str(out_path)


def monolith_scorer(description: str, image_path) -> dict:
    """Default scorer: the existing Monolith visual QA (qa.py)."""
    import runner
    data_uri = qa.image_to_data_uri(qa.prepare_qa_image(image_path))
    text = qa.ask_qwen_score(description, data_uri,
                             base_url=runner.LLM_TARGETS["monolith"])
    return qa.parse_scores(text)


class ArtGenJob:
    """One generate -> QA -> re-prompt run for one art slot."""

    def __init__(self, effect_id, art_id, theme, prompt, seed=None,
                 attempts=DEFAULT_ATTEMPTS, size=DEFAULT_SIZE):
        self.job_id = uuid.uuid4().hex[:12]
        self.effect_id = effect_id
        self.art_id = art_id
        self.theme = theme
        self.prompt = prompt
        self.seed = int(seed) if seed is not None else \
            int(time.time()) % 100000
        self.attempts = max(1, min(int(attempts), MAX_ATTEMPTS))
        self.size = (int(size[0]), int(size[1]))
        self.status = "queued"     # queued -> running -> done/failed
        self.stage = "queued"
        self.progress = 0          # 0..100
        self.error = None
        self.passed = None
        self.result = None
        self.scores = []           # per attempt {attempt, prompt, seed, overall, passed}
        self.created = time.time()
        self.thread = None

    def to_dict(self) -> dict:
        return {"job_id": self.job_id, "id": self.effect_id,
                "art": self.art_id, "theme": self.theme,
                "prompt": self.prompt, "seed": self.seed,
                "attempts": self.attempts, "status": self.status,
                "stage": self.stage, "progress": self.progress,
                "passed": self.passed, "error": self.error,
                "scores": list(self.scores), "result": self.result}

    def wait(self, timeout: float = 30.0) -> dict:
        if self.thread is not None:
            self.thread.join(timeout=timeout)
        return self.to_dict()


class ArtGenerator:
    """Runs art generation jobs against one FxStore.

    generator(prompt, seed, out_path, size) -> path  (writes a PNG)
    scorer(description, image_path) -> dict with overall/pass_flag
    """

    def __init__(self, store, generator=None, scorer=None,
                 attempts=DEFAULT_ATTEMPTS):
        self.store = store
        self.generator = generator or comfy_generate
        self.scorer = scorer or monolith_scorer
        self.attempts = attempts
        self.jobs = []             # newest last
        self._lock = threading.Lock()

    # -- public ------------------------------------------------------
    def start(self, effect_id, art_id, theme=None, prompt=None, seed=None,
              attempts=None, blocking=False) -> dict:
        """Queue one job and return its status right away (never blocks
        editing); `blocking=True` joins the thread (tests)."""
        effect_id = fx_art.fx_store.check_effect_id(effect_id)
        art_id = fx_art.check_art_id(art_id)
        theme = fx_art.fx_store.check_theme(
            theme or self.store.settings()["theme"])
        if not prompt:
            prompt = fx_art.read_meta(self.store, effect_id, art_id,
                                      theme).get("prompt")
        prompt = str(prompt or "").strip()
        if not prompt:
            raise FxArtGenError(
                f"no prompt for art '{art_id}' - enter one or generate it "
                "with a prompt first")
        job = ArtGenJob(effect_id, art_id, theme, prompt, seed=seed,
                        attempts=attempts or self.attempts)
        with self._lock:
            self.jobs.append(job)
            del self.jobs[:-50]
        job.thread = threading.Thread(target=self._run, args=(job,),
                                      daemon=True,
                                      name=f"fxart-{job.job_id}")
        if blocking:
            self._run(job)
        else:
            job.thread.start()
        return job.to_dict()

    def status(self, effect_id=None, art_id=None) -> dict:
        jobs = self.jobs
        if effect_id:
            jobs = [j for j in jobs if j.effect_id == effect_id]
        if art_id:
            jobs = [j for j in jobs if j.art_id == art_id]
        return {"ok": True, "jobs": [j.to_dict() for j in reversed(jobs)]}

    # -- job loop ----------------------------------------------------
    def _run(self, job: ArtGenJob) -> None:
        job.status = "running"
        try:
            self._generate_and_score(job)
        except Exception as exc:  # noqa: BLE001 - a job never kills the server
            job.status = "failed"
            job.stage = "failed"
            job.error = str(exc) or exc.__class__.__name__

    def _generate_and_score(self, job: ArtGenJob) -> None:
        drafts = self.store.work_dir(job.effect_id, job.theme) / "art" \
            / "drafts"
        prompt = job.prompt
        best = None  # (overall, path, prompt, seed, score, attempt)
        for attempt in range(1, job.attempts + 1):
            job.stage = "generating"
            job.progress = int(90 * (attempt - 1) / job.attempts)
            draft = drafts / f"{job.art_id}_a{attempt}.png"
            out = self.generator(prompt, job.seed + attempt - 1, draft,
                                 job.size)
            if not out or not Path(out).is_file():
                raise FxArtGenError(
                    f"generator produced no file for attempt {attempt}")
            job.stage = "scoring"
            score = self.scorer(prompt, out) or {}
            overall = float(score.get("overall") or 0.0)
            passed = bool(score.get("pass_flag",
                                    overall >= qa.PASS_THRESHOLD))
            job.scores.append({"attempt": attempt, "prompt": prompt,
                               "seed": job.seed + attempt - 1,
                               "overall": overall, "passed": passed,
                               "notes": score.get("notes") or ""})
            if best is None or overall > best[0]:
                best = (overall, Path(out), prompt,
                        job.seed + attempt - 1, score, attempt)
            job.progress = int(90 * attempt / job.attempts)
            if passed:
                job.progress = 100
                self._accept(job, best, drafts)
                return
            if attempt < job.attempts:
                job.stage = "reprompting"
                prompt = reprompt(prompt, attempt)
                job.prompt = prompt
        job.progress = 100
        self._accept(job, best, drafts)

    def _accept(self, job: ArtGenJob, best, drafts) -> None:
        """Assign the best still to the art id and clean up drafts."""
        overall, path, prompt, seed, score, attempt = best
        passed = bool(score.get("pass_flag",
                                overall >= qa.PASS_THRESHOLD))
        result = fx_art.assign_art(
            self.store, job.effect_id, job.art_id, job.theme,
            src_path=path, prompt=prompt,
            generator=DEFAULT_GENERATOR, seed=seed,
            chosen_by="generated",
            qa={"overall": overall, "pass_flag": passed,
                "notes": score.get("notes") or "", "attempt": attempt},
            attempts=job.scores)
        for p in Path(drafts).glob(f"{job.art_id}_a*.png"):
            try:
                p.unlink()
            except OSError:
                pass
        job.passed = passed
        job.result = result
        job.status = "done"
        job.stage = "done"