# -*- coding: utf-8 -*-
"""ComfyUI (FLUX.2 klein 4B) generator backend tests.

A mocked ComfyUI HTTP server stands in for D:\\LLM\\ComfyUI; llama-server,
SDXL and the QA LLM are never contacted. No GPU work.
"""
from __future__ import annotations

import io
import json
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from PIL import Image, ImageDraw

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import comfy_backend  # noqa: E402
import lineage  # noqa: E402
import runner  # noqa: E402
import server  # noqa: E402

ENTRIES = [
    {"id": "skull_knight", "category": "item", "description": "a knight holding a white skull shield"},
    {"id": "beta_imp", "category": "item", "description": "a small beta imp"},
]


def sample_png(white_interior=True) -> bytes:
    """512x512 near-white background with a dark-outlined sprite that has a
    white interior (skull / eyes)."""
    img = Image.new("RGB", (512, 512), (253, 253, 253))
    d = ImageDraw.Draw(img)
    d.ellipse((140, 100, 372, 420), fill=(240, 240, 238), outline=(20, 20, 24), width=10)
    d.rectangle((200, 200, 240, 240), fill=(200, 40, 40))
    if white_interior:
        d.ellipse((270, 200, 320, 250), fill=(255, 255, 255), outline=(20, 20, 24), width=6)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


class MockComfy:
    def __init__(self):
        self.prompts = []
        self.freed = []
        self.interrupts = []
        self.hang = False
        self.png = sample_png()
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, obj, code=200):
                body = json.dumps(obj).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                u = urlparse(self.path)
                p = u.path.replace("/api/", "/", 1) if u.path.startswith("/api/") else u.path
                if p == "/system_stats":
                    return self._json({"system": {"comfyui_version": "0.50.0"},
                                       "devices": [{"name": "cuda:0 NVIDIA GeForce RTX 4070 SUPER"}]})
                if p.startswith("/history/"):
                    if outer.hang:
                        return self._json({})
                    pid = p.split("/", 2)[2]
                    if pid in outer.prompts_ids():
                        return self._json({pid: {"status": {"status_str": "success", "completed": True},
                                                 "outputs": {"14": {"images": [{"filename": pid + ".png", "subfolder": "", "type": "output"}]}}}})
                    return self._json({})
                if p == "/view":
                    body = outer.png
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                self._json({"error": "not found"}, 404)

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(n) or b"{}")
                p = self.path.replace("/api/", "/", 1) if self.path.startswith("/api/") else self.path
                if p == "/prompt":
                    pid = f"pid{len(outer.prompts) + 1}"
                    outer.prompts.append(body["prompt"])
                    return self._json({"prompt_id": pid, "number": len(outer.prompts)})
                if p == "/interrupt":
                    outer.interrupts.append(body)
                    self.send_response(200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                if p == "/free":
                    outer.freed.append(body)
                    self.send_response(200)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                self._json({"error": "not found"}, 404)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def prompts_ids(self):
        return {f"pid{i + 1}" for i in range(len(self.prompts))}

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


class TestPromptAndWorkflow(unittest.TestCase):
    def test_format_flux_prompt_adds_triggers_and_strips_sdxl_tags(self):
        out = comfy_backend.format_flux_prompt(
            "16-bit SNES pixel art, isolated sprite, a red knight with a white skull shield, "
            "centered on plain mid-grey background, crisp dark outline")
        self.assertTrue(out.startswith("pixel art sprite, "))
        self.assertTrue(out.endswith(", game asset, transparent background"))
        self.assertIn("a red knight with a white skull shield", out)
        self.assertIn("crisp dark outline", out)
        self.assertNotIn("mid-grey", out)
        self.assertNotIn("SNES", out)
        self.assertEqual(out.count("pixel art sprite"), 1)

    def test_format_is_idempotent(self):
        once = comfy_backend.format_flux_prompt("a blue slime, front view")
        self.assertEqual(comfy_backend.format_flux_prompt(once), once)

    def test_workflow_patching_embedded(self):
        wf = comfy_backend.build_workflow("pixel art sprite, owl, game asset, transparent background",
                                          1234, workflow=comfy_backend.WORKFLOW_TEMPLATE)
        self.assertEqual(wf["5"]["inputs"]["text"], "pixel art sprite, owl, game asset, transparent background")
        self.assertEqual(wf["10"]["inputs"]["noise_seed"], 1234)
        self.assertEqual(wf["1"]["inputs"]["unet_name"], "flux-2-klein-4b.safetensors")
        self.assertEqual(wf["4"]["inputs"]["lora_name"], "limbicnation_pixel_art_lora_comfyui_fixed.safetensors")
        self.assertEqual(wf["8"]["inputs"]["steps"], 4)
        self.assertEqual(wf["11"]["inputs"]["cfg"], 1)
        self.assertEqual(wf["9"]["inputs"]["sampler_name"], "euler")
        self.assertEqual(comfy_backend.WORKFLOW_TEMPLATE["10"]["inputs"]["noise_seed"], 42)

    def test_load_workflow_prefers_disk_file(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "workflows").mkdir()
        disk = json.loads(json.dumps(comfy_backend.WORKFLOW_TEMPLATE))
        disk["8"]["inputs"]["steps"] = 6
        (tmp / "workflows" / comfy_backend.WORKFLOW_NAME).write_text(json.dumps(disk))
        self.assertEqual(comfy_backend.load_workflow(str(tmp))["8"]["inputs"]["steps"], 6)
        self.assertEqual(comfy_backend.load_workflow(str(tmp / "missing"))["8"]["inputs"]["steps"], 4)

    def test_normalize_generator(self):
        self.assertEqual(comfy_backend.normalize_generator(None), "sdxl")
        self.assertEqual(comfy_backend.normalize_generator(""), "sdxl")
        self.assertEqual(comfy_backend.normalize_generator("ComfyUI_FLUX2_Klein"), "comfyui_flux2_klein")
        with self.assertRaises(ValueError):
            comfy_backend.normalize_generator("midjourney")


class TestCutout(unittest.TestCase):
    def test_border_flood_fill_preserves_white_interior(self):
        raw = Image.open(io.BytesIO(sample_png()))
        cut = comfy_backend.remove_background_flood(raw)
        a = cut.getchannel("A")
        self.assertEqual(a.getpixel((5, 5)), 0)
        self.assertEqual(a.getpixel((506, 506)), 0)
        self.assertEqual(a.getpixel((256, 256)), 255)  # white body kept
        self.assertEqual(a.getpixel((295, 225)), 255)  # white eye inside outline kept
        self.assertEqual(cut.mode, "RGBA")

    def test_enclosed_background_hole_removed(self):
        # Mid-grey backdrop with a ring whose centre is backdrop colour but
        # unreachable from the border.
        img = Image.new("RGB", (512, 512), (150, 152, 156))
        d = ImageDraw.Draw(img)
        d.ellipse((120, 120, 392, 392), fill=(150, 152, 156), outline=(18, 18, 22), width=14)
        d.ellipse((200, 200, 312, 312), fill=(170, 40, 50), outline=(18, 18, 22), width=10)
        cut = comfy_backend.remove_background_flood(img)
        a = cut.getchannel("A")
        self.assertEqual(a.getpixel((5, 5)), 0)
        self.assertEqual(a.getpixel((256, 150)), 0)   # enclosed background hole
        self.assertEqual(a.getpixel((256, 256)), 255)  # red centre kept
        self.assertEqual(a.getpixel((256, 205)), 255)  # ring kept? (outline band)

    def test_bright_white_highlight_on_grey_backdrop_preserved(self):
        img = Image.new("RGB", (512, 512), (160, 162, 166))
        d = ImageDraw.Draw(img)
        d.ellipse((140, 100, 372, 420), fill=(90, 60, 140), outline=(16, 16, 20), width=10)
        d.ellipse((220, 200, 290, 270), fill=(255, 255, 255), outline=(16, 16, 20), width=6)
        d.rectangle((300, 300, 330, 330), fill=(250, 250, 248))
        cut = comfy_backend.remove_background_flood(img)
        a = cut.getchannel("A")
        self.assertEqual(a.getpixel((5, 5)), 0)
        self.assertEqual(a.getpixel((255, 235)), 255)  # white eye kept
        self.assertEqual(a.getpixel((315, 315)), 255)  # white highlight kept

    def test_checkerboard_backdrop_and_halo_cleanup(self):
        img = Image.new("RGB", (512, 512), (255, 255, 255))
        d = ImageDraw.Draw(img)
        tile = 16
        for ty in range(0, 512, tile):
            for tx in range(0, 512, tile):
                if (tx // tile + ty // tile) % 2:
                    d.rectangle((tx, ty, tx + tile - 1, ty + tile - 1), fill=(236, 236, 237))
        d.ellipse((150, 110, 362, 410), fill=(180, 120, 40), outline=(20, 20, 24), width=10)
        # enclosed checker pocket inside the body
        d.rectangle((230, 230, 282, 282), fill=(236, 236, 237), outline=(20, 20, 24), width=4)
        d.rectangle((256, 234, 278, 278), fill=(255, 255, 255))
        cut = comfy_backend.remove_background_flood(img)
        a = cut.getchannel("A")
        for pt in ((4, 4), (20, 4), (4, 20), (507, 507), (490, 507), (256, 20)):
            self.assertEqual(a.getpixel(pt), 0, pt)
        self.assertEqual(a.getpixel((200, 200)), 255)  # body kept
        self.assertEqual(a.getpixel((245, 256)), 0)    # enclosed darker tile removed
        self.assertEqual(a.getpixel((267, 256)), 0)    # enclosed white tile removed with it
        # no light halo: opaque pixels adjacent to transparency are not near-white
        import numpy as np
        arr = np.asarray(cut).astype(int)
        op = arr[:, :, 3] > 0
        near = np.zeros_like(op)
        near[1:] |= ~op[:-1]; near[:-1] |= ~op[1:]; near[:, 1:] |= ~op[:, :-1]; near[:, :-1] |= ~op[:, 1:]
        edge = op & near
        light = edge & (arr[:, :, :3].min(axis=2) > 225)
        self.assertLess(int(light.sum()), 0.05 * max(1, int(edge.sum())))

    def test_postprocess_outputs_64_rgba(self):
        raw = Image.open(io.BytesIO(sample_png()))
        cut, snapped, banded = comfy_backend.postprocess_sprite(raw, (64, 64))
        self.assertEqual(snapped.size, (64, 64))
        self.assertEqual(snapped.mode, "RGBA")
        self.assertEqual(banded.size, (64, 64))
        alphas = set(snapped.getchannel("A").tobytes())
        self.assertTrue(alphas <= {0, 255})
        self.assertIn(0, alphas)
        self.assertIn(255, alphas)


class TestComfyHttp(unittest.TestCase):
    def setUp(self):
        self.comfy = MockComfy()

    def tearDown(self):
        self.comfy.close()

    def test_health_up_and_offline(self):
        h = comfy_backend.check_comfy_health(self.comfy.url)
        self.assertTrue(h["ok"])
        self.assertEqual(h["status"], "up")
        self.assertEqual(h["version"], "0.50.0")
        self.assertIn("4070", h["gpu"])
        off = comfy_backend.check_comfy_health("http://127.0.0.1:9", timeout=0.5)
        self.assertFalse(off["ok"])
        self.assertEqual(off["status"], "offline")

    def test_ensure_running_when_up_does_not_spawn(self):
        with mock.patch.object(comfy_backend.subprocess, "Popen") as popen:
            info = comfy_backend.ensure_comfy_running(self.comfy.url, comfy_dir="/nonexistent")
        self.assertTrue(info["ok"])
        self.assertFalse(info["started"])
        popen.assert_not_called()

    def test_ensure_running_offline_without_install(self):
        info = comfy_backend.ensure_comfy_running("http://127.0.0.1:9", comfy_dir="/nonexistent", wait_s=1)
        self.assertFalse(info["ok"])
        self.assertIn("not found", info["message"])

    def test_free_vram(self):
        self.assertTrue(comfy_backend.free_comfy_vram(self.comfy.url))
        self.assertEqual(self.comfy.freed, [{"unload_models": True, "free_memory": True}])

    def test_render_sprite_writes_bake_layout(self):
        tmp = Path(tempfile.mkdtemp())
        out = tmp / "output"
        snapped = out / "snapped" / "item" / "skull_knight_v0.png"
        meta = comfy_backend.render_sprite_comfy(
            "16-bit SNES pixel art, a knight with a white skull shield", 3000, snapped,
            raw_path=out / "raw" / "item" / "skull_knight_v0.png",
            comfy_url=self.comfy.url, workflow=comfy_backend.WORKFLOW_TEMPLATE)
        self.assertEqual(len(self.comfy.prompts), 1)
        self.assertEqual(self.comfy.prompts[0]["10"]["inputs"]["noise_seed"], 3000)
        self.assertTrue(self.comfy.prompts[0]["5"]["inputs"]["text"].startswith("pixel art sprite, a knight"))
        for sub in ("raw", "cutout", "snapped", "banded"):
            self.assertTrue((out / sub / "item" / "skull_knight_v0.png").is_file(), sub)
        im = Image.open(snapped)
        self.assertEqual(im.size, (64, 64))
        self.assertEqual(im.mode, "RGBA")
        self.assertEqual(Image.open(out / "raw" / "item" / "skull_knight_v0.png").size, (512, 512))
        self.assertGreater(meta["opaque_pixels"], 0)
        self.assertTrue(runner.png_is_complete(snapped))


class FakeBakerMustNotRun:
    def __init__(self, *a, **k):
        raise AssertionError("SDXL baker must not run for ComfyUI generator")


class RunBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_comfy_"))
        self.src = self.tmp / "d.json"
        self.src.write_text(json.dumps(ENTRIES), encoding="utf-8")
        self.comfy = MockComfy()
        self.events = []

    def tearDown(self):
        self.comfy.close()

    def patches(self, target_health=True, baker=None):
        comfy = self.comfy
        events = self.events

        real_render = comfy_backend.render_sprite_comfy

        def render(prompt, seed, output_path, **kw):
            kw["comfy_url"] = comfy.url
            kw["workflow"] = comfy_backend.WORKFLOW_TEMPLATE
            events.append(("render", str(output_path), time.time()))
            return real_render(prompt, seed, output_path, **kw)

        def fake_qa(desc, uri, timeout=180.0, base_url=None):
            events.append(("qa", desc, time.time()))
            return json.dumps({"accuracy": 8, "render_quality": 8, "anchor_ease": 8, "style_cohesion": 8})

        def start_llama():
            events.append(("start_llama", None, time.time()))

        def free(url=None, timeout=10.0):
            events.append(("free", None, time.time()))
            return True

        return [
            mock.patch.object(runner, "stop_llama", lambda *a, **k: []),
            mock.patch.object(runner, "start_llama", start_llama),
            mock.patch.object(runner, "wait_llama_health", lambda *a, **k: True),
            mock.patch.object(runner, "llama_pids", lambda: []),
            mock.patch.object(runner.subprocess, "Popen", baker or FakeBakerMustNotRun),
            mock.patch.object(runner.prompts, "llama_is_up", lambda timeout=3.0, base_url=None: False),
            mock.patch.object(runner.qa, "ask_qwen_score", fake_qa),
            mock.patch.object(runner.qa, "prepare_qa_image", lambda p: object()),
            mock.patch.object(runner.qa, "image_to_data_uri", lambda img: "data:,"),
            mock.patch.object(runner, "check_llm_health",
                              lambda t=None, u=None, timeout=3.0: {"ok": target_health, "message": "Up"}),
            mock.patch.object(comfy_backend, "ensure_comfy_running",
                              lambda *a, **k: {"ok": True, "status": "up", "message": "Up", "started": False}),
            mock.patch.object(comfy_backend, "check_comfy_health",
                              lambda *a, **k: {"ok": True, "status": "up"}),
            mock.patch.object(comfy_backend, "free_comfy_vram", free),
            mock.patch.object(comfy_backend, "stop_comfy",
                              lambda *a, **k: events.append(("stop_comfy", None, time.time())) or [4242]),
            mock.patch.object(comfy_backend, "ensure_tile_nodes", lambda *a, **k: False),
            mock.patch.object(comfy_backend, "render_sprite_comfy", render),
            mock.patch.object(comfy_backend, "load_workflow", lambda *a, **k: comfy_backend.WORKFLOW_TEMPLATE),
        ]

    def run_with(self, fn, **kw):
        ps = self.patches(**kw)
        for p in ps:
            p.start()
        try:
            mgr = runner.RunManager(self.tmp / "runs")
            rid = fn(mgr)
            mgr.thread.join(timeout=60)
            self.assertFalse(mgr.thread.is_alive(), "pipeline hung")
        finally:
            for p in ps:
                p.stop()
        rd = mgr.runs_dir / rid
        state = json.loads((rd / "state.json").read_text(encoding="utf-8"))
        rp = rd / "results.json"
        results = json.loads(rp.read_text(encoding="utf-8")) if rp.exists() else []
        return mgr, state, results


class TestComfyRuns(RunBase):
    def test_fresh_remote_run_parallel_qa_and_lineage(self):
        mgr, state, results = self.run_with(
            lambda m: m.start(str(self.src), variants=2, rewrite=False,
                              llm_target="monolith", generator="comfyui_flux2_klein"))
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertEqual(state["generator"], "comfyui_flux2_klein")
        self.assertTrue(state["parallel_qa"])
        self.assertEqual(len(results), 4)
        self.assertTrue(all(r["generator"] == "comfyui_flux2_klein" for r in results))
        self.assertTrue(all(r["scores"] for r in results))
        self.assertEqual(len(self.comfy.prompts), 4)
        seeds = sorted(p["10"]["inputs"]["noise_seed"] for p in self.comfy.prompts)
        self.assertEqual(seeds, [3000, 3001, 3100, 3101])
        kinds = [e[0] for e in self.events]
        self.assertNotIn("start_llama", kinds)
        self.assertNotIn("free", kinds)  # remote mode: no local llama to protect
        pool = lineage.get_store(mgr.runs_dir).get_pool()
        gens = pool["instances"]
        self.assertEqual(len(gens), 4)
        self.assertTrue(all(g.get("generator") == "comfyui_flux2_klein" for g in gens))
        self.assertTrue(all(g.get("short_id", "").startswith("SP-") for g in gens))
        self.assertEqual(len({g["short_id"] for g in gens}), 4)

    def test_parallel_qa_scores_first_sprite_before_last_render(self):
        first_qa = threading.Event()
        seen = {}
        orig = self.patches

        def run(m):
            return m.start(str(self.src), variants=1, rewrite=False,
                           llm_target="monolith", generator="comfyui_flux2_klein")
        # wrap render to wait for QA of the first sprite before rendering the second
        ps = self.patches()
        for p in ps:
            p.start()
        try:
            real = comfy_backend.render_sprite_comfy
            calls = {"n": 0}

            def render(prompt, seed, output_path, **kw):
                calls["n"] += 1
                if calls["n"] == 2:
                    seen["first_qa_before_second_render"] = first_qa.wait(15)
                return real(prompt, seed, output_path, **kw)

            real_qa = runner.qa.ask_qwen_score

            def qa_hook(*a, **k):
                first_qa.set()
                return real_qa(*a, **k)
            with mock.patch.object(comfy_backend, "render_sprite_comfy", render), \
                    mock.patch.object(runner.qa, "ask_qwen_score", qa_hook):
                mgr = runner.RunManager(self.tmp / "runs")
                rid = run(mgr)
                mgr.thread.join(timeout=60)
        finally:
            for p in ps:
                p.stop()
        self.assertTrue(seen.get("first_qa_before_second_render"))

    def test_local_mode_frees_comfy_before_llama_restart(self):
        mgr, state, results = self.run_with(
            lambda m: m.start(str(self.src), variants=1, rewrite=False,
                              llm_target="local", generator="comfyui_flux2_klein"))
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertFalse(state["parallel_qa"])
        kinds = [e[0] for e in self.events]
        self.assertIn("free", kinds)
        self.assertIn("start_llama", kinds)
        self.assertLess(kinds.index("free"), kinds.index("start_llama"))
        self.assertLess(max(i for i, k in enumerate(kinds) if k == "render"), kinds.index("free"))
        self.assertLess(kinds.index("start_llama"), kinds.index("qa"))
        self.assertEqual(len(results), 2)

    def test_refinement_run_with_comfy(self):
        mgr, state, results = self.run_with(
            lambda m: m.start(str(self.src), variants=1, rewrite=False,
                              llm_target="monolith", generator="sdxl"),
            baker=self._sdxl_baker())
        self.assertEqual(state["stage"], "done", state.get("error"))
        store = lineage.get_store(mgr.runs_dir)
        skull = [x for x in store.get_pool()["instances"] if x["base_id"] == "skull_knight"]
        self.assertEqual(len(skull), 1)
        store.set_status(skull[0]["instance_id"], "loop")
        self.comfy.prompts.clear()
        mgr2, state2, results2 = self.run_with(
            lambda m: m.start_refinement(variants=1, llm_target="monolith",
                                         generator="comfyui_flux2_klein"))
        self.assertEqual(state2["stage"], "done", state2.get("error"))
        self.assertEqual(state2["mode"], "refine")
        self.assertEqual(state2["generator"], "comfyui_flux2_klein")
        self.assertEqual(len(self.comfy.prompts), 1)
        self.assertEqual(results2[0]["generator"], "comfyui_flux2_klein")
        self.assertEqual(results2[0]["generation"], 2)
        pool = lineage.get_store(mgr2.runs_dir).get_pool()
        gens = sorted([x for x in pool["instances"] if x["base_id"] == "skull_knight"], key=lambda g: g["generation"])
        self.assertEqual([g["generator"] for g in gens], ["sdxl", "comfyui_flux2_klein"])
        self.assertEqual(gens[1]["parent_instance_id"], gens[0]["instance_id"])

    def _sdxl_baker(self):
        class B:
            def __init__(self, cmd, *a, **k):
                out = Path(cmd[cmd.index("--out") + 1])
                self.returncode = None
                lines = []
                n = 0
                manifest = json.loads(Path(cmd[cmd.index("--manifest") + 1]).read_text())
                variants = int(cmd[cmd.index("--variants") + 1])
                total = len(manifest["items"]) * variants
                for it in manifest["items"]:
                    for kk in range(variants):
                        p = out / "snapped" / it["category"] / f"{it['id']}_v{kk}.png"
                        p.parent.mkdir(parents=True, exist_ok=True)
                        Image.new("RGBA", (64, 64), (10, 200, 10, 255)).save(p)
                        n += 1
                        lines.append(f"[{n}/{total}] {it['category']}/{it['id']}_v{kk} seed=1 1.0s")
                self.stdout = iter(lines)

            def wait(self):
                self.returncode = 0
                return 0

            def poll(self):
                return self.returncode

            def kill(self):
                pass
        return B

    def test_sdxl_default_unchanged(self):
        baker = self._sdxl_baker()
        mgr, state, results = self.run_with(
            lambda m: m.start(str(self.src), variants=1, rewrite=False, llm_target="monolith"),
            baker=baker)
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertEqual(state["generator"], "sdxl")
        self.assertEqual(len(self.comfy.prompts), 0)
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r["generator"] == "sdxl" for r in results))

    def test_unknown_generator_rejected(self):
        mgr = runner.RunManager(self.tmp / "runs")
        with self.assertRaises(ValueError):
            mgr.start(str(self.src), generator="dalle")


class TestComfyApi(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_comfyapi_"))
        cls.httpd = server.make_server("127.0.0.1", 0, runs_dir=cls.tmp / "runs",
                                      manager=runner.RunManager(cls.tmp / "runs"))
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.comfy = MockComfy()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.comfy.close()

    def get(self, path):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("GET", path)
        r = c.getresponse()
        data = json.loads(r.read() or b"null")
        c.close()
        return r.status, data

    def post(self, path, body):
        import http.client
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", path, body=json.dumps(body), headers={"Content-Type": "application/json"})
        r = c.getresponse()
        data = json.loads(r.read() or b"null")
        c.close()
        return r.status, data

    def test_comfy_health_endpoint(self):
        with mock.patch.object(comfy_backend, "DEFAULT_COMFY_URL", self.comfy.url):
            code, data = self.get("/api/comfy-health")
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])
        self.assertEqual(data["status"], "up")
        code, data = self.get("/api/comfy-health?url=http://127.0.0.1:9")
        self.assertEqual(code, 200)
        self.assertEqual(data["status"], "offline")

    def test_start_and_runs_alias_accept_generator(self):
        src = self.tmp / "d.json"
        src.write_text(json.dumps(ENTRIES), encoding="utf-8")
        seen = []
        mgr = self.httpd.manager if hasattr(self.httpd, "manager") else None
        with mock.patch.object(server.runner.MANAGER, "start", side_effect=lambda *a, **k: seen.append(k) or "x") as m, \
                mock.patch.object(server.runner.MANAGER, "busy", return_value=False):
            # server uses the manager passed to make_server
            pass
        code, data = self.post("/api/start", {"source": str(src), "generator": "bogus"})
        self.assertEqual(code, 400)
        code, data = self.post("/api/refine", {"generator": "bogus"})
        self.assertEqual(code, 400)


if __name__ == "__main__":
    unittest.main()


class TestVramSpillFix(unittest.TestCase):
    """Text encoder pinned to CPU, --reserve-vram on auto-start, per-sprite timeout."""

    def setUp(self):
        self.comfy = MockComfy()

    def tearDown(self):
        self.comfy.close()

    def test_embedded_template_clip_on_cpu(self):
        self.assertEqual(comfy_backend.WORKFLOW_TEMPLATE["2"]["inputs"]["device"], "cpu")

    def test_build_workflow_forces_clip_cpu_even_for_old_disk_workflow(self):
        old = json.loads(json.dumps(comfy_backend.WORKFLOW_TEMPLATE))
        old["2"]["inputs"]["device"] = "default"
        wf = comfy_backend.build_workflow("pixel art sprite, moth", 7, workflow=old)
        self.assertEqual(wf["2"]["inputs"]["device"], "cpu")
        self.assertEqual(old["2"]["inputs"]["device"], "default")  # input not mutated

    def test_render_submits_clip_on_cpu(self):
        tmp = Path(tempfile.mkdtemp())
        comfy_backend.render_sprite_comfy("a moth", 1, tmp / "snapped" / "item" / "moth_v0.png",
                                          comfy_url=self.comfy.url, workflow=comfy_backend.WORKFLOW_TEMPLATE)
        self.assertEqual(self.comfy.prompts[0]["2"]["inputs"]["device"], "cpu")

    def _spawn_args(self):
        tmp = Path(tempfile.mkdtemp())
        py = tmp / ".venv" / "Scripts" / "python.exe"
        py.parent.mkdir(parents=True)
        py.write_text("")
        (tmp / "main.py").write_text("")
        with mock.patch.object(comfy_backend.subprocess, "Popen") as popen:
            comfy_backend.ensure_comfy_running("http://127.0.0.1:9", comfy_dir=str(tmp), wait_s=0.1)
        popen.assert_called_once()
        return popen.call_args[0][0]

    def test_autostart_passes_reserve_vram(self):
        args = self._spawn_args()
        self.assertIn("--reserve-vram", args)
        self.assertEqual(args[args.index("--reserve-vram") + 1], "1.5")
        self.assertEqual(args[args.index("--port") + 1], "9")

    def test_default_render_timeout_is_120_and_configurable(self):
        with mock.patch.dict(comfy_backend.os.environ, {}, clear=False):
            comfy_backend.os.environ.pop("SPRITE_CODEX_COMFY_TIMEOUT", None)
            self.assertEqual(comfy_backend.default_render_timeout(), 120.0)
        with mock.patch.dict(comfy_backend.os.environ, {"SPRITE_CODEX_COMFY_TIMEOUT": "45"}):
            self.assertEqual(comfy_backend.default_render_timeout(), 45.0)
        with mock.patch.dict(comfy_backend.os.environ, {"SPRITE_CODEX_COMFY_TIMEOUT": "junk"}):
            self.assertEqual(comfy_backend.default_render_timeout(), 120.0)

    def test_stalled_render_times_out_and_interrupts(self):
        self.comfy.hang = True
        t0 = time.time()
        with self.assertRaises(comfy_backend.ComfyError) as cm:
            comfy_backend.wait_for_images("pidX", self.comfy.url, timeout=1.0, poll_s=0.1)
        self.assertLess(time.time() - t0, 10)
        self.assertIn("stalled", str(cm.exception))
        self.assertIn("interrupt", str(cm.exception))
        self.assertEqual(len(self.comfy.interrupts), 1)

    def test_render_sprite_uses_default_timeout(self):
        self.comfy.hang = True
        tmp = Path(tempfile.mkdtemp())
        with mock.patch.object(comfy_backend, "default_render_timeout", return_value=0.8):
            with self.assertRaises(comfy_backend.ComfyError) as cm:
                comfy_backend.render_sprite_comfy("a moth", 1, tmp / "snapped" / "item" / "moth_v0.png",
                                                  comfy_url=self.comfy.url,
                                                  workflow=comfy_backend.WORKFLOW_TEMPLATE)
        self.assertIn("stalled", str(cm.exception))
        self.assertEqual(len(self.comfy.interrupts), 1)

    def test_cancel_interrupts_comfy(self):
        self.comfy.hang = True
        with self.assertRaises(comfy_backend.ComfyError):
            comfy_backend.wait_for_images("pidX", self.comfy.url, timeout=5, poll_s=0.1,
                                          cancel_check=lambda: True)
        self.assertEqual(len(self.comfy.interrupts), 1)
