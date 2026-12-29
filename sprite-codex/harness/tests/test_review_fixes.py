# -*- coding: utf-8 -*-
"""Review fixes: SDXL tile/backdrop entries must not be scored by parallel
(remote) QA before the opaque re-derive, and 256x144 backdrop 3x3 previews
keep their 16:9 shape. Fakes only."""
from __future__ import annotations

import queue
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import comfy_backend  # noqa: E402
import runner  # noqa: E402


class TestParallelQaWaitsForSdxlRetile(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_review_"))
        self.run_dir = self.tmp / "run1"
        self.mgr = runner.RunManager(self.tmp / "runs")
        self.mgr.state["variants"] = 1
        self.entries = [
            {"id": "floor_a", "category": "item", "render_mode": "opaque_full_bleed_tile"},
            {"id": "vista", "category": "item", "render_mode": "opaque_full_frame"},
            {"id": "sword", "category": "item", "render_mode": "transparent_cutout"},
            {"id": "plain", "category": "item"},
        ]
        by_key = {}
        for e in self.entries:
            by_key[(e["category"], e["id"], 0)] = e
            by_key.setdefault((None, e["id"], 0), e)
        self.par = {"queue": queue.Queue(), "queued_paths": set(), "results": [],
                    "done_keys": set(), "discard": False, "finished": False,
                    "run_dir": self.run_dir, "entries": self.entries, "by_key": by_key}
        for e in self.entries:
            p = self.run_dir / "output" / "snapped" / "item" / (e["id"] + "_v0.png")
            p.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGBA", (8, 8), (1, 2, 3, 255)).save(p)

    def queued_ids(self):
        ids = []
        while not self.par["queue"].empty():
            ids.append(self.par["queue"].get()[1])
        return ids

    def test_sdxl_tile_and_backdrop_held_until_catchup(self):
        self.mgr.state["generator"] = comfy_backend.GENERATOR_SDXL
        for e in self.entries:
            self.mgr._parallel_on_rendered(self.par, "item", e["id"], 0)
        self.assertEqual(sorted(self.queued_ids()), ["plain", "sword"])
        # after the baker exits the re-derive runs, then the catch-up scan
        self.mgr._parallel_catchup_scan(self.par)
        self.assertEqual(sorted(self.queued_ids()), ["floor_a", "vista"])

    def test_flux_tile_entries_still_queue_immediately(self):
        self.mgr.state["generator"] = comfy_backend.GENERATOR_COMFY
        for e in self.entries:
            self.mgr._parallel_on_rendered(self.par, "item", e["id"], 0)
        self.assertEqual(sorted(self.queued_ids()), ["floor_a", "plain", "sword", "vista"])

    def test_unknown_entry_ignored(self):
        self.mgr.state["generator"] = comfy_backend.GENERATOR_SDXL
        self.mgr._parallel_on_rendered(self.par, "item", "nope", 0)
        self.assertEqual(self.queued_ids(), [])


class TestBackdropSeamAspect(unittest.TestCase):
    def test_backdrop_3x3_keeps_16_9(self):
        html = (HARNESS / "static" / "index.html").read_text(encoding="utf-8")
        self.assertIn(".previewbox.tileframe .tilewrap { aspect-ratio: 16 / 9; }", html)
        self.assertIn('(frame ? " tileframe" : "")', html)
        self.assertIn('=== "opaque_full_frame"', html)


if __name__ == "__main__":
    unittest.main()
