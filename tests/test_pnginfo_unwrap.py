"""Regression tests: hidden-input unwrapping in MagikPromptPreview.preview().

Defect (fixed 2026-12-22): the node declares hidden PROMPT / EXTRA_PNGINFO
inputs with INPUT_IS_LIST = True. The core executor injects hidden inputs as
SINGLE-ELEMENT LISTS (execution.py: input_data_all[x] = [dynprompt...] and
[extra_data.get('extra_pnginfo', None)]), and the INPUT_IS_LIST dispatch
(execution.py: process_inputs -> f(**inputs)) passes input_data_all through
unchanged, so preview() received prompt=[{...}] and extra_pnginfo=[None] or
[{...}]. `(extra_pnginfo or {}).items()` then raised AttributeError on every
run with an images input connected and metadata enabled (the default), and
json.dumps(prompt) wrote a 1-element array instead of the prompt object.

Hermetic: stubs folder_paths and comfy.cli_args before importing the pack
module; all writes go to a temp dir. Needs torch + Pillow (dev venv):

    .dev-comfyui/dev-venv/bin/python -m unittest discover -s tests -v
"""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path

import torch
from PIL import Image

PACK_ROOT = Path(__file__).resolve().parents[1]
TMP_ROOT = tempfile.mkdtemp(prefix="magik_prompt_preview_test_")


def _install_stubs():
    """Stub folder_paths + comfy.cli_args so the pack imports without ComfyUI.

    get_temp_directory() points at the test temp dir, so preview() output is
    fully redirected (hermetic). disable_metadata=False exercises the default
    metadata-enabled path.
    """
    folder_paths = types.ModuleType("folder_paths")
    folder_paths.get_temp_directory = lambda: TMP_ROOT
    folder_paths.get_input_directory = lambda: os.path.join(TMP_ROOT, "input")
    sys.modules["folder_paths"] = folder_paths

    comfy = types.ModuleType("comfy")
    cli_args = types.ModuleType("comfy.cli_args")
    cli_args.args = types.SimpleNamespace(disable_metadata=False)
    comfy.cli_args = cli_args
    sys.modules["comfy"] = comfy
    sys.modules["comfy.cli_args"] = cli_args


def _load_pack_module():
    _install_stubs()
    name = "magik_prompt_preview_under_test"
    spec = importlib.util.spec_from_file_location(
        name, PACK_ROOT / "magik_prompt_preview.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


mod = _load_pack_module()


def tearDownModule():
    shutil.rmtree(TMP_ROOT, ignore_errors=True)


PROMPT_OBJ = {"2": {"class_type": "KSampler", "inputs": {"seed": 42, "steps": 20}}}
WORKFLOW = {"nodes": [{"id": 2, "type": "KSampler"}], "links": [], "revision": 0}


def _png_text(path):
    im = Image.open(path)
    try:
        return dict(im.text)
    finally:
        im.close()


class TestHiddenInputUnwrap(unittest.TestCase):
    def _preview(self, **kwargs):
        """Call preview() with executor-shaped inputs (INPUT_IS_LIST: every
        widget value arrives wrapped in a single-element list)."""
        args = dict(
            prompts=["alpha", "beta"],
            media=[""],
            mode=["side_by_side"],
            media_side=["left"],
            font=["Monospace"],
            font_size=[14],
            sort_order=[""],
        )
        args.update(kwargs)
        return mod.MagikPromptPreview().preview(**args)

    def test_executor_shaped_inputs_write_png_metadata(self):
        """prompt=[{...}] and extra_pnginfo=[{"workflow": {...}}]: the
        metadata path completes and writes the prompt object (not a
        1-element array) plus the workflow into the PNG tEXt chunks."""
        images = torch.zeros((2, 8, 8, 3), dtype=torch.float32)
        out = self._preview(images=images, prompt=[PROMPT_OBJ],
                            extra_pnginfo=[{"workflow": WORKFLOW}])

        payload = out["ui"]["magik_prompt_preview"]
        self.assertEqual(payload["prompts"], ["alpha", "beta"])
        self.assertEqual(payload["media_kind"], "none")
        self.assertEqual(len(payload["images"]), 2)
        for entry in payload["images"]:
            self.assertEqual(entry["subfolder"], "magik_prompt_preview")
            self.assertEqual(entry["type"], "temp")
        self.assertEqual(out["result"], (["alpha", "beta"],))

        for entry in payload["images"]:
            path = os.path.join(TMP_ROOT, entry["subfolder"], entry["filename"])
            self.assertTrue(os.path.isfile(path))
            text = _png_text(path)
            # Pre-fix this was json.dumps([{...}]) -> a JSON array; the fix
            # unwraps first, so the prompt object is written as-is.
            self.assertEqual(json.loads(text["prompt"]), PROMPT_OBJ)
            self.assertIsInstance(json.loads(text["prompt"]), dict)
            self.assertEqual(json.loads(text["workflow"]), WORKFLOW)

    def test_extra_pnginfo_none_list_does_not_crash(self):
        """execution.py injects [extra_data.get('extra_pnginfo', None)] ->
        [None] when the workflow carries no extra_pnginfo. Pre-fix this
        raised AttributeError in (extra_pnginfo or {}).items() on every run
        with an images input connected."""
        images = torch.zeros((1, 4, 4, 3), dtype=torch.float32)
        out = self._preview(prompts=["solo"], images=images,
                            prompt=[PROMPT_OBJ], extra_pnginfo=[None])

        payload = out["ui"]["magik_prompt_preview"]
        self.assertEqual(payload["prompts"], ["solo"])
        self.assertEqual(len(payload["images"]), 1)
        entry = payload["images"][0]
        path = os.path.join(TMP_ROOT, entry["subfolder"], entry["filename"])
        text = _png_text(path)
        self.assertEqual(json.loads(text["prompt"]), PROMPT_OBJ)
        self.assertNotIn("workflow", text)


if __name__ == "__main__":
    unittest.main()
