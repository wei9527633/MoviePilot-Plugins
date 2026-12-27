"""Japanese ensemble regressions. No network, ASR installation or media required."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "tools/emby-sub-worker"
sys.path.insert(0, str(WORKER))
import jp_ensemble as ensemble
import jp_fusion as fusion
import worker_server as worker


def load_module(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools/emby-sub-worker/legacy-plugin" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


core = load_module("core")
ui = load_module("ui")


def row(src, key="おはよう", start=10, end=12, text=None):
    return dict(src=src, start=start, end=end, key=key, jp=text or key)


class TestEnsemble(unittest.TestCase):
    def test_modes_and_legacy(self):
        self.assertEqual(set(core.ASR_LABELS), set(ensemble.MODES) | {"whisper"})
        for lang in ("auto", "en", "ko"):
            self.assertEqual(core.effective_asr_mode("quad", lang), "whisper")
        self.assertEqual(core.effective_asr_mode(None, "ja"), "quiet")
        self.assertEqual(core.effective_asr_mode("whisper", "ja"), "whisper")
        self.assertEqual(core.effective_asr_mode("quiet", "auto"), "whisper")
        self.assertEqual(core.effective_asr_mode("unknown", "ja"), "whisper")
        self.assertEqual(core.effective_asr_mode("quad", "ja"), "quad")
        form = ui.build_form([], {"asr_labels": core.ASR_LABELS, "asr_modes": ["quad"]})
        self.assertIn("四路质量优先", json.dumps(form, ensure_ascii=False))
        with patch.object(ensemble, "ready", return_value=False):
            self.assertEqual(worker.available_asr_modes(), ["whisper"])

    def test_distinct_cache_keys(self):
        modes = core.ASR_LABELS.keys()
        self.assertEqual(core.ja_cache_name("stem", "whisper"), "stem.ja.srt")
        self.assertEqual(len({core.ja_cache_name("stem", mode) for mode in modes}), len(modes))
        args = (__file__, "small", "ja", 0.0, "demo")
        keys = {worker.compute_audio_fingerprint(*args, mode) for mode in modes}
        self.assertEqual(len(keys), len(modes))
        self.assertNotIn(worker.compute_audio_fingerprint(*args, "quad", True), keys)

    def test_scan_is_evidence_only(self):
        tracks = dict(A=[], B=[], C=[], D=[row("D")] * 4)
        self.assertEqual(fusion.fuse(tracks), [])
        tracks["W"] = [row("W", text="お早う")]
        self.assertEqual(fusion.fuse(tracks)[0]["jp"], "お早う")
        tracks["D"] = [row("D", start=19, end=21)]
        self.assertEqual(fusion.fuse(tracks), [])

    def test_same_family_does_not_vote_twice(self):
        tracks = dict(A=[], B=[row("B")], C=[], Q=[row("Q")])
        self.assertEqual(fusion.fuse(tracks), [])
        tracks["C"].append(row("C"))
        self.assertEqual(len(fusion.fuse(tracks)), 1)

    def test_original_or_agreement(self):
        tracks = dict(A=[row("A", "おやすみ")], B=[row("B")], C=[row("C")])
        self.assertEqual(fusion.fuse(tracks, protect=True)[0]["jp"], "おやすみ")
        self.assertEqual(fusion.fuse(tracks)[0]["jp"], "おはよう")
        tracks["A"] = [row("A", "はい")]
        self.assertEqual(fusion.fuse(tracks)[0]["jp"], "はい")

    def test_window_anchor_does_not_drift(self):
        anchor = dict(row("D", start=17.5, end=20.5), count=3)
        tracks = dict(A=[], B=[row("B", "あした", 18, 22)], C=[], D=[anchor])
        self.assertEqual(fusion.review_ranges(tracks, 40), [[10, 28]])

    def test_cancel_and_error(self):
        with tempfile.TemporaryDirectory() as folder:
            event = threading.Event()
            event.set()
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                ensemble.run_command(["unreachable"], Path(folder), event, "test")
            event.clear()
            with self.assertRaisesRegex(RuntimeError, "失败"):
                ensemble.run_command([sys.executable, "-c", "exit(1)"], Path(folder), event, "test")

    def test_checkpoint_and_audio_lifetime(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(ensemble, "ready", return_value=True):
            path = Path(folder) / "input.wav"
            path.write_bytes(b"sample")
            def original(copy):
                Path(copy).unlink()
                return [row("A")]
            def missing(*args):
                self.assertTrue(path.exists())
                raise RuntimeError("missing second pass")
            def invoke():
                return ensemble.transcribe(path, "gap", False, original, None, threading.Event(),
                                           Path(folder), lambda *_: None, None, worker.filter_segments)
            with patch.object(ensemble, "whisperjav", side_effect=missing):
                with self.assertRaisesRegex(RuntimeError, "missing second pass"):
                    invoke()
                self.assertTrue((Path(folder) / "original.json").exists())
                original = lambda *_: self.fail("reran completed original")
                with self.assertRaisesRegex(RuntimeError, "missing second pass"):
                    invoke()
            self.assertFalse(list(Path(folder).glob("jp-*")))

    def test_retranslation_skips_ensemble(self):
        state = worker.WorkerState()
        state.enqueue("test", None, {"asr_mode": "quad", "translate_api_url": "http://localhost",
                      "input_jp_srt": "1\n00:00:01,000 --> 00:00:02,000\nおはよう\n"})
        with patch.object(ensemble, "transcribe") as mocked, patch.object(
                worker, "translate_batch_aligned", return_value=["早上好"]):
            state._run_job("test")
            mocked.assert_not_called()
        job = state.public_job("test")
        self.assertEqual(job["status"], "done", job["error"])
        self.assertEqual(job["whisper_sec"], 0)
        self.assertIn("早上好", job["srt_text"])
