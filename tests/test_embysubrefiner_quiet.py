"""Recovery regressions. The acoustic tests require the isolated ASR environment."""

from pathlib import Path
import sys
import unittest
import tempfile
import threading
from unittest.mock import patch
import json

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools/emby-sub-worker"))
import worker_server as worker
import jp_ensemble as ensemble

try:
    import jp_quiet as quiet
except ModuleNotFoundError as e:
    if e.name not in ("scipy", "numpy"):
        raise
    quiet = None


class TestQuiet(unittest.TestCase):
    def test_optional_model(self):
        with (
            patch.object(ensemble, "ready", return_value=True),
            patch.object(ensemble, "quiet_ready", return_value=False),
        ):
            self.assertNotIn("quiet", worker.available_asr_modes())
            self.assertIn("quad", worker.available_asr_modes())

    def test_no_change_to_existing_times(self):
        raw = [{"start": 1.0, "end": 1.1, "jp": "はい", "zh": "好"}]
        original = worker.build_srt(raw, "zh")
        quiet_result = worker.build_srt(raw, "zh", min_seconds=0)
        self.assertIn("00:00:01,300", original)
        self.assertIn("00:00:01,100", quiet_result)

    def test_checkpoint_cancellation_and_overlaps(self):
        base = [{"start": 1, "end": 2, "jp": "はい", "zh": "好"}]
        fills = [
            {"start": 1.5, "end": 3, "jp": "今"},
            {"start": 3, "end": 4, "jp": "行く"},
            {"start": 3, "end": 5, "jp": "行く"},
        ]

        def tx(src, before, after):
            self.assertEqual((src, before, after), (["行く"], ["好"], []))
            return ["去"]

        cancel = threading.Event()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "fills.json"
            result = worker.translate_fills(base, fills, tx, cancel, path)
            self.assertEqual([x["zh"] for x in result], ["好", "去"])
            self.assertEqual(result[0], base[0])
            self.assertEqual(
                worker.translate_fills(base, fills, self.fail, cancel, path), result
            )
            cancel.set()
            with self.assertRaisesRegex(RuntimeError, "cancelled"):
                worker.translate_fills(base, fills, self.fail, cancel, path)

    def test_moss_merge_and_fusion_both_used(self):
        base = [{"start": 0, "end": 1, "jp": "はい"}]
        other = [{"start": 3, "end": 4, "jp": "行きます"}]

        def fake(cmd, cwd, event, label):
            stage = cmd[2]
            info = json.loads((cwd / "in.json").read_text())
            if stage == "quiet":
                self.assertEqual(info["main"], base)
                self.assertEqual(info["quad"], other)
                self.assertIn("B", info["tracks"])
            data = {
                "scan": [],
                "plan": [],
                "quad": other,
                "quiet": [dict(other[0], fill="B")],
            }[stage]
            (cwd / "result.json").write_text(json.dumps(data))

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(ensemble, "ready", return_value=True),
            patch.object(ensemble, "quiet_ready", return_value=True),
            patch.object(
                ensemble,
                "whisperjav",
                return_value={"merged": base, "B": other, "C": base},
            ),
            patch.object(ensemble, "run_command", side_effect=fake),
        ):
            path = Path(tmp) / "audio.wav"
            path.write_bytes(b"placeholder")
            result = ensemble.transcribe(
                path,
                "quiet",
                False,
                lambda _: other,
                None,
                threading.Event(),
                Path(tmp),
                lambda *_: None,
                None,
                worker.filter_segments,
            )
            self.assertEqual(result, [base[0], dict(other[0], fill="B")])

    def test_worker_job_keeps_main_translation_separate(self):
        rows = [
            {"start": 1, "end": 1.15, "jp": "はい"},
            {"start": 1.15, "end": 2, "jp": "出発", "fill": "C"},
        ]

        def tx(url, model, key, lines, *args, **kwargs):
            self.assertEqual(len(lines), 1)
            return [{"はい": "好", "出発": "出发"}[lines[0]]]

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(worker, "available_asr_modes", return_value=["quiet"]),
            patch.object(ensemble, "transcribe", return_value=rows),
            patch.object(worker, "translate_batch_aligned", side_effect=tx),
        ):
            state = worker.WorkerState()
            path = Path(tmp) / "sample.wav"
            path.write_bytes(b"placeholder")
            state.enqueue(
                "q",
                path,
                {
                    "asr_mode": "quiet",
                    "translate_api_url": "http://localhost",
                    "enable_checkpoint": False,
                },
            )
            state._run_job("q")
            result = state.public_job("q")
            self.assertEqual(result["status"], "done", result["error"])
            self.assertEqual(result["segments"], 2)
            self.assertIn("00:00:01,150\n好", result["srt_text"])
            self.assertIn("出发", result["srt_text"])


@unittest.skipUnless(quiet, "run with ensemble Python for acoustic rules")
class TestRecovery(unittest.TestCase):
    def test_intervals(self):
        self.assertEqual(
            quiet.openings(
                [(10, 1000, "a"), (600, 1200, "b"), (2200, 2500, "c")], 3000
            ),
            [(1200, 2200), (2500, 3000)],
        )
        self.assertFalse(quiet.same("しらない", "しらなかった"))
        self.assertFalse(quiet.same("はい", "はえ"))

    def test_window_resume_and_stale_rejection(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertEqual(
                list(quiet.window_batches(folder, "rz", [1, 2], iter)), [1, 2]
            )
            self.assertEqual(
                list(quiet.window_batches(folder, "rz", [1, 2], self.fail)), [1, 2]
            )
            self.assertEqual(list(quiet.window_batches(folder, "rz", [3], iter)), [3])
            (folder / "rz-0.json").write_text("{")
            self.assertEqual(list(quiet.window_batches(folder, "rz", [4], iter)), [4])

    def test_duplicate_windows_not_counted(self):
        donor = [(2000, 3000, "おはよう")]
        evidence = [(2000, 3000, "おはよう", "Q")] * 4
        with patch.object(quiet, "key", side_effect=lambda x: x):
            self.assertFalse(
                quiet.combine(
                    [], quiet.ballot([], 5000, [("d", donor, donor)], evidence)
                )
            )
            evidence.append((2000, 3000, "おはよう", "R"))
            vote = quiet.ballot([], 5000, [("d", donor, donor)], evidence)
            self.assertEqual(len(quiet.combine([], vote)), 1)
            self.assertEqual(
                len(quiet.combine([[2200, 3300, "おはよう", "おはよう", "C"]], vote)), 1
            )

    def test_rank_requires_two_families(self):
        job = quiet.Recovery([], 6000)
        row = [2000, 2900, "待ちます", "まちます", "R", 0]
        choice = []
        job.rank([row, row[:-1] + [1000]], choice, "C")
        self.assertFalse(choice)
        job.rank([row, row[:4] + ["S", 1000]], choice, "C")
        self.assertEqual(len(choice), 1)
        self.assertTrue(0 <= choice[0][0] < choice[0][1] <= 6000)
