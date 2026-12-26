# -*- coding: utf-8 -*-
"""SDXL <-> ComfyUI VRAM collision guard + interrupted-run recovery.

Before bake_art.py (SDXL) launches, the runner asks a reachable ComfyUI to
unload its models. When ComfyUI is offline the SDXL run proceeds untouched.
No GPU, ComfyUI, llama-server or QA LLM is contacted.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PIL import Image

HARNESS = Path(__file__).resolve().parents[1]
if str(HARNESS) not in sys.path:
    sys.path.insert(0, str(HARNESS))

import comfy_backend  # noqa: E402
import runner  # noqa: E402

ENTRIES = [
    {"id": "skull_knight", "category": "item", "description": "a knight holding a white skull shield"},
]


def fake_qa(desc, uri, timeout=180.0, base_url=None):
    return json.dumps({"accuracy": 8, "render_quality": 8, "anchor_ease": 8, "style_cohesion": 8})


class SdxlFreesComfyVramTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="spritecodex_sdxlfree_"))
        self.src = self.tmp / "d.json"
        self.src.write_text(json.dumps(ENTRIES), encoding="utf-8")
        self.events = []

    def _baker(self):
        events = self.events

        class B:
            def __init__(self, cmd, *a, **k):
                events.append("bake_start")
                out = Path(cmd[cmd.index("--out") + 1])
                manifest = json.loads(Path(cmd[cmd.index("--manifest") + 1]).read_text())
                variants = int(cmd[cmd.index("--variants") + 1])
                total = len(manifest["items"]) * variants
                lines, n = [], 0
                for it in manifest["items"]:
                    for kk in range(variants):
                        p = out / "snapped" / it["category"] / f"{it['id']}_v{kk}.png"
                        p.parent.mkdir(parents=True, exist_ok=True)
                        Image.new("RGBA", (64, 64), (10, 200, 10, 255)).save(p)
                        n += 1
                        lines.append(f"[{n}/{total}] {it['category']}/{it['id']}_v{kk} seed=1 1.0s")
                self.stdout = iter(lines)
                self.returncode = None

            def wait(self):
                self.returncode = 0
                return 0

            def poll(self):
                return self.returncode

            def kill(self):
                pass
        return B

    def run_sdxl(self, comfy_up: bool, health_raises: bool = False):
        events = self.events

        def health(*a, **k):
            events.append("health")
            if health_raises:
                raise OSError("connection refused")
            return {"ok": comfy_up, "status": "up" if comfy_up else "offline"}

        def free(*a, **k):
            events.append("free")
            return True

        patches = [
            mock.patch.object(runner, "stop_llama", lambda *a, **k: []),
            mock.patch.object(runner, "start_llama", lambda *a, **k: None),
            mock.patch.object(runner, "wait_llama_health", lambda *a, **k: True),
            mock.patch.object(runner, "llama_pids", lambda: []),
            mock.patch.object(runner.subprocess, "Popen", self._baker()),
            mock.patch.object(runner.prompts, "llama_is_up", lambda timeout=3.0, base_url=None: False),
            mock.patch.object(runner.qa, "ask_qwen_score", fake_qa),
            mock.patch.object(runner.qa, "prepare_qa_image", lambda p: object()),
            mock.patch.object(runner.qa, "image_to_data_uri", lambda img: "data:,"),
            mock.patch.object(runner, "check_llm_health",
                              lambda t=None, u=None, timeout=3.0: {"ok": True, "message": "Up"}),
            mock.patch.object(runner, "SDXL_VRAM_SETTLE_S", 0),
            mock.patch.object(comfy_backend, "check_comfy_health", health),
            mock.patch.object(comfy_backend, "free_comfy_vram", free),
        ]
        for p in patches:
            p.start()
        try:
            mgr = runner.RunManager(self.tmp / "runs")
            rid = mgr.start(str(self.src), variants=1, rewrite=False,
                            llm_target="monolith", generator="sdxl")
            mgr.thread.join(timeout=60)
            self.assertFalse(mgr.thread.is_alive(), "pipeline hung")
        finally:
            for p in patches:
                p.stop()
        state = json.loads((mgr.runs_dir / rid / "state.json").read_text(encoding="utf-8"))
        return state

    def test_sdxl_frees_comfy_vram_when_comfy_reachable(self):
        state = self.run_sdxl(comfy_up=True)
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertIn("free", self.events)
        self.assertIn("bake_start", self.events)
        self.assertLess(self.events.index("free"), self.events.index("bake_start"),
                        "ComfyUI VRAM must be freed before SDXL launches")
        self.assertTrue(any("ComfyUI VRAM released before SDXL" in l for l in state["log"]))

    def test_sdxl_proceeds_when_comfy_offline(self):
        state = self.run_sdxl(comfy_up=False)
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertIn("bake_start", self.events)
        self.assertNotIn("free", self.events)

    def test_sdxl_proceeds_when_comfy_health_check_errors(self):
        state = self.run_sdxl(comfy_up=False, health_raises=True)
        self.assertEqual(state["stage"], "done", state.get("error"))
        self.assertIn("bake_start", self.events)
        self.assertNotIn("free", self.events)


class InterruptedRunRecoveryTest(unittest.TestCase):
    def test_startup_marks_nonterminal_runs_failed(self):
        runs = Path(tempfile.mkdtemp(prefix="spritecodex_recover_")) / "runs"
        runs.mkdir()
        stale = runs / "20261226_173319"
        stale.mkdir()
        (stale / "state.json").write_text(json.dumps({
            "run_id": stale.name, "stage": "rendering", "current_item": "x_v0",
            "sprite_pips": [{"id": "x_v0", "status": "active"}], "log": ["[17:33:23] stage -> rendering"],
        }), encoding="utf-8")
        done = runs / "20261226_170950"
        done.mkdir()
        (done / "state.json").write_text(json.dumps({"run_id": done.name, "stage": "done"}), encoding="utf-8")
        (runs / "broken").mkdir()
        (runs / "broken" / "state.json").write_text("{not json", encoding="utf-8")

        mgr = runner.RunManager(runs)
        self.assertEqual(mgr.state["stage"], "idle")
        st = json.loads((stale / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(st["stage"], "failed")
        self.assertTrue(st["interrupted"])
        self.assertEqual(st["interrupted_stage"], "rendering")
        self.assertIsNone(st["current_item"])
        self.assertEqual(st["sprite_pips"][0]["status"], "queued")
        self.assertEqual(json.loads((done / "state.json").read_text(encoding="utf-8"))["stage"], "done")
        self.assertEqual((runs / "broken" / "state.json").read_text(encoding="utf-8"), "{not json")
        stages = {r["run_id"]: r["stage"] for r in runner.list_runs(runs)}
        self.assertEqual(stages[stale.name], "failed")


if __name__ == "__main__":
    unittest.main()
