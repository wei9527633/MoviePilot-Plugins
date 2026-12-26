"""Check job lifecycle without models or media-library access."""

import sys
import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

worker_dir = Path(__file__).resolve().parents[1] / "tools/emby-sub-worker"
sys.path.insert(0, str(worker_dir))
import worker_server as worker
import jp_review


class ReviewTests(unittest.TestCase):
    def test_pair_checks(self):
        src = "1\n00:00:00,010 --> 00:00:01,110\nおはよう\n"
        self.assertEqual(jp_review.check_pair(src, src.replace("おはよう", "你好")), 1)
        for invalid in [
            src.replace("010", "020"),
            src.replace("おはよう", ""),
            src + "\n" + src,
        ]:
            with self.assertRaises(ValueError):
                jp_review.check_pair(src, invalid)

    def job(self, enabled=True, ready=True, custom=False, error=None):
        def review(path, jp, zh, folder, event, report, *_):
            self.assertTrue(Path(path).is_file())
            self.assertTrue(folder.is_dir())
            self.assertIn("原译", zh)
            if error:
                raise RuntimeError(error)
            return (
                jp.replace("来", "着"),
                zh.replace("原译", "重译"),
                dict(state="done", checked=1, changed=1, held=0),
            )

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "source.wav"
            path.write_bytes(b"fixture")
            state = worker.WorkerState()
            state.enqueue(
                "test",
                path,
                dict(
                    asr_mode="quiet",
                    auto_review=enabled,
                    enable_checkpoint=False,
                    translate_api_url="http://localhost" if custom else "",
                ),
            )
            with (
                patch.object(worker, "available_asr_modes", return_value=["quiet"]),
                patch.object(
                    worker.jp_ensemble,
                    "transcribe",
                    return_value=[dict(start=0, end=1, jp="来た")],
                ),
                patch.object(worker, "translate_batch_aligned", return_value=["原译"]),
                patch.object(state.llm, "ensure_running"),
                patch.object(worker, "is_default_llm_healthy", return_value=False),
                patch.object(jp_review, "ready", return_value=ready),
                patch.object(jp_review, "run", side_effect=review) as mock,
            ):
                state._run_job("test")
                self.assertEqual(mock.call_count, int(enabled and ready and not custom))
            self.assertFalse(path.exists())
            return state.public_job("test")

    def test_job_result(self):
        result = self.job()
        self.assertEqual(result["status"], "done")
        self.assertEqual(result["review"]["changed"], 1)
        self.assertIn("重译", result["srt_text"])
        self.assertIn("着た", result["jp_srt_text"])

    def test_error_retains_both_tracks(self):
        r = self.job(error="review failed")
        self.assertEqual(r["review"]["state"], "fallback")
        self.assertIn("原译", r["srt_text"])
        self.assertIn("来た", r["jp_srt_text"])

    def test_cancel_not_downgraded(self):
        self.assertEqual(self.job(error="cancelled")["status"], "cancelled")

    def test_optional_review(self):
        self.assertEqual(self.job(enabled=False)["review"], {})
        self.assertEqual(self.job(ready=False)["review"]["state"], "unavailable")
        self.assertEqual(self.job(custom=True)["review"]["state"], "custom_model")
