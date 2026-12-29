# -*- coding: utf-8 -*-
"""Seamless tiles, native-aspect backdrops and the ComfyUI shutdown before
local Qwen QA. Fakes only."""
from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

HARNESS = Path(__file__).resolve().parents[1]
for p in (str(HARNESS), str(Path(__file__).resolve().parent)):
    if p not in sys.path:
        sys.path.insert(0, p)

import comfy_backend  # noqa: E402
import qa  # noqa: E402
import runner  # noqa: E402
from test_comfy_backend import MockComfy, RunBase  # noqa: E402

try:
    import torch
except ImportError:  # pragma: no cover
    torch = None


def load_nodes():
    spec = importlib.util.spec_from_file_location("sprite_codex_tiles", comfy_backend.TILE_NODE_SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestSeamlessWorkflow(unittest.TestCase):
    def test_inserts_roll_and_wrap_decode(self):
        wf = comfy_backend.build_workflow("x", 5, workflow=comfy_backend.WORKFLOW_TEMPLATE)
        comfy_backend.make_seamless_workflow(wf, 5)
        node = wf["sc_tile_model"]
        self.assertEqual(node["class_type"], "SpriteCodexTileModel")
        self.assertEqual(node["inputs"], {"model": ["4", 0], "seed": 5})
        self.assertEqual(wf["11"]["inputs"]["model"], ["sc_tile_model", 0])
        self.assertEqual(wf["13"]["class_type"], "SpriteCodexWrapDecode")
        self.assertEqual(wf["13"]["inputs"]["samples"], ["12", 0])
        self.assertEqual(wf["8"]["inputs"]["steps"], comfy_backend.TILE_STEPS)
        self.assertEqual(comfy_backend.WORKFLOW_TEMPLATE["13"]["class_type"], "VAEDecode")

    def test_install_copies_once(self):
        tmp = Path(tempfile.mkdtemp())
        self.assertFalse(comfy_backend.install_tile_nodes(str(tmp)))
        (tmp / "main.py").write_text("")
        self.assertTrue(comfy_backend.install_tile_nodes(str(tmp)))
        self.assertFalse(comfy_backend.install_tile_nodes(str(tmp)))
        self.assertEqual((tmp / "custom_nodes" / comfy_backend.TILE_NODE_FILE).read_bytes(),
                         comfy_backend.TILE_NODE_SRC.read_bytes())

    def test_ensure_restarts_stale_comfy(self):
        tmp = Path(tempfile.mkdtemp())
        (tmp / "main.py").write_text("")
        comfy_backend.install_tile_nodes(str(tmp))
        avail = iter([False, True])
        with mock.patch.object(comfy_backend, "tile_nodes_available", lambda *a, **k: next(avail)), \
                mock.patch.object(comfy_backend, "stop_comfy", return_value=[1]) as stop, \
                mock.patch.object(comfy_backend, "ensure_comfy_running", return_value={"ok": True}):
            self.assertTrue(comfy_backend.ensure_tile_nodes("http://x", str(tmp)))
        stop.assert_called_once()


class TestRenderModes(unittest.TestCase):
    def setUp(self):
        self.comfy = MockComfy()
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        self.comfy.close()

    def render(self, mode, size):
        with mock.patch.object(comfy_backend, "tile_nodes_available", lambda *a, **k: True):
            meta = comfy_backend.render_sprite_comfy(
                "bone", 9, self.tmp / "snapped" / "item" / "a_v0.png", comfy_url=self.comfy.url,
                size=size, workflow=comfy_backend.WORKFLOW_TEMPLATE, render_mode=mode)
        return meta, self.comfy.prompts[-1]

    def test_tile_uses_seamless_nodes(self):
        meta, wf = self.render("opaque_full_bleed_tile", (64, 64))
        self.assertTrue(meta["seamless"])
        self.assertIn("sc_tile_model", wf)

    def test_cutout_and_backdrop_do_not_roll(self):
        for mode, size in (("transparent_cutout", (64, 64)), (None, (64, 64)),
                           ("opaque_full_frame", (256, 144))):
            meta, wf = self.render(mode, size)
            self.assertFalse(meta["seamless"])
            self.assertNotIn("sc_tile_model", wf)
            self.assertEqual(wf["13"]["class_type"], "VAEDecode")

    def test_backdrop_renders_native_16_9(self):
        _, wf = self.render("opaque_full_frame", (256, 144))
        for nid in ("7", "8"):
            self.assertEqual((wf[nid]["inputs"]["width"], wf[nid]["inputs"]["height"]), (1024, 576))
        _, wf = self.render(None, (64, 64))
        self.assertEqual((wf["7"]["inputs"]["width"], wf["7"]["inputs"]["height"]), (512, 512))

    def test_native_backdrop_is_not_cropped(self):
        raw = Image.new("RGB", (1024, 576), (90, 80, 70))
        img, crop = comfy_backend.postprocess_backdrop(raw, (256, 144))
        self.assertEqual(img.size, (256, 144))
        self.assertEqual(crop["box"], [0, 0, 1024, 576])

    def test_render_sizes_are_multiples_of_16(self):
        for s in ((256, 144), (320, 200), (100, 300)):
            w, h = comfy_backend.backdrop_render_size(s)
            self.assertEqual((w % 16, h % 16), (0, 0))


class TestWrapDownscale(unittest.TestCase):
    def test_tile_downscale_keeps_wrap(self):
        ys, xs = np.mgrid[0:512, 0:512]
        v = (127 + 100 * np.sin(2 * np.pi * xs / 512) * np.cos(2 * np.pi * ys / 512)).astype(np.uint8)
        raw = Image.fromarray(np.stack([v, v, v], -1))
        a = np.asarray(comfy_backend.postprocess_tile(raw, (64, 64)))[:, :, 0].astype(int)
        inner = np.abs(np.diff(a, axis=1)).max()
        self.assertLessEqual(np.abs(a[:, 0] - a[:, -1]).max(), inner + 1)
        # rolling the source by one output cell rolls the result identically
        rolled = Image.fromarray(np.roll(np.asarray(raw), 8, axis=1))
        b = np.asarray(comfy_backend.postprocess_tile(rolled, (64, 64)))[:, :, 0].astype(int)
        self.assertTrue(np.array_equal(np.roll(a, 1, axis=1), b))


@unittest.skipIf(torch is None, "torch not installed")
class TestTileNodes(unittest.TestCase):
    def test_roll_is_undone_and_varies_per_step(self):
        nodes = load_nodes()

        class M:
            def __init__(self):
                self.model_options = {}

            def clone(self):
                return M()

            def set_model_unet_function_wrapper(self, f):
                self.model_options["model_function_wrapper"] = f

        m, = nodes.SpriteCodexTileModel().patch(M(), 3)
        wrap = m.model_options["model_function_wrapper"]
        x = torch.arange(16 * 16, dtype=torch.float32).reshape(1, 1, 16, 16)
        seen = []

        def apply(inp, t, **c):
            seen.append(inp.clone())
            return inp * 2

        for t in (1.0, 0.7, 0.3):
            out = wrap(apply, {"input": x, "timestep": torch.tensor([t]), "c": {}})
            self.assertTrue(torch.equal(out, x * 2))
        self.assertFalse(torch.equal(seen[0], x))
        self.assertFalse(torch.equal(seen[0], seen[1]))

    def test_wrap_decode_pads_circularly_and_crops(self):
        nodes = load_nodes()
        x = torch.arange(8 * 8, dtype=torch.float32).reshape(1, 1, 8, 8)

        class V:
            def decode(self, lat):
                self.lat = lat
                img = lat.repeat_interleave(2, -1).repeat_interleave(2, -2)
                return img.permute(0, 2, 3, 1).repeat(1, 1, 1, 3)

        v = V()
        img, = nodes.SpriteCodexWrapDecode().decode({"samples": x}, v, 2)
        self.assertEqual(tuple(img.shape), (1, 16, 16, 3))
        self.assertEqual(float(img[0, 0, 0, 0]), 0.0)
        self.assertEqual(float(v.lat[0, 0, 2, 1]), float(x[0, 0, 0, -1]))


class TestComfyShutdown(unittest.TestCase):
    def test_only_this_comfy_is_matched(self):
        listing = ("10|D:\\LLM\\ComfyUI\\.venv\\Scripts\\python.exe D:\\LLM\\ComfyUI\\main.py --port 8188\n"
                   "11|C:\\other\\python.exe C:\\other\\main.py\n"
                   "12|D:\\LLM\\art-gen\\python.exe server.py\n")
        self.assertEqual(comfy_backend.parse_comfy_pids(listing, "D:\\LLM\\ComfyUI"), [10])

    def test_netstat_listeners(self):
        table = ("  TCP    127.0.0.1:8188   0.0.0.0:0   LISTENING   55\n"
                 "  TCP    127.0.0.1:18188  0.0.0.0:0   LISTENING   66\n"
                 "  TCP    127.0.0.1:8188   127.0.0.1:5000  ESTABLISHED  77\n")
        self.assertEqual(comfy_backend.netstat_listeners(table, 8188), [55])

    def test_stop_kills_found_pids(self):
        with mock.patch.object(comfy_backend, "find_comfy_pids", return_value=[77]), \
                mock.patch.object(comfy_backend.subprocess, "run") as run, \
                mock.patch.object(comfy_backend, "check_comfy_health", return_value={"ok": False}), \
                mock.patch.object(comfy_backend.time, "sleep"):
            self.assertEqual(comfy_backend.stop_comfy(), [77])
        self.assertEqual(run.call_args[0][0], ["taskkill", "/PID", "77", "/T", "/F"])


class TestLocalRunStopsComfy(RunBase):
    def test_comfy_stopped_before_llama_restart(self):
        _, state, _ = self.run_with(
            lambda m: m.start(str(self.src), variants=1, rewrite=False,
                              llm_target="local", generator="comfyui_flux2_klein"))
        self.assertEqual(state["stage"], "done", state.get("error"))
        kinds = [e[0] for e in self.events]
        self.assertLess(kinds.index("free"), kinds.index("stop_comfy"))
        self.assertLess(kinds.index("stop_comfy"), kinds.index("start_llama"))

    def test_remote_run_leaves_comfy(self):
        self.run_with(lambda m: m.start(str(self.src), variants=1, rewrite=False,
                                        llm_target="monolith", generator="comfyui_flux2_klein"))
        self.assertNotIn("stop_comfy", [e[0] for e in self.events])


class TestQaImages(unittest.TestCase):
    def prep(self, size):
        p = Path(tempfile.mkdtemp()) / "a.png"
        Image.new("RGBA", size, (200, 100, 50, 255)).save(p)
        return qa.prepare_qa_image(p)

    def test_sizes(self):
        self.assertEqual(self.prep((64, 64)).size, (256, 256))
        self.assertEqual(self.prep((256, 144)).size, (512, 288))

    def test_tile_repeat(self):
        img = Image.new("RGB", (4, 4), (0, 0, 0))
        img.putpixel((0, 0), (255, 0, 0))
        out = qa.tile_repeat_preview(img)
        self.assertEqual(out.size, (8, 8))
        self.assertEqual(out.getpixel((4, 4)), (255, 0, 0))
        self.assertEqual(qa.tile_repeat_preview(self.prep((64, 64))).size, (512, 512))
        sentinel = object()
        self.assertIs(qa.tile_repeat_preview(sentinel), sentinel)

    def test_opaque_rubric_asks_about_seams(self):
        r = qa.rubric_text(True)
        self.assertIn("seamlessly", r)
        self.assertNotIn("clear limbs", r)
        self.assertIn("2x2", r)

    def test_backdrop_rubric_is_not_about_tiling(self):
        r = qa.rubric_text(qa.BACKDROP)
        self.assertTrue(qa.BACKDROP == True)  # noqa: E712
        self.assertIn("never tiled", r)
        self.assertNotIn("2x2", r)
        self.assertIn("opaque", r)


if __name__ == "__main__":
    unittest.main()
