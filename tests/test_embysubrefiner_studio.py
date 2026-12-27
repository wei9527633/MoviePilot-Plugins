"""Offline tests for the production plugin. All files and accounts are synthetic."""

import hashlib
import importlib.util
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock
import wave

ROOT = Path(__file__).resolve().parents[1] / "plugins.v3/embysubrefiner"


def load(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


st = load(ROOT / "studio.py")
nas = load(ROOT / "connectors/nas_files.py")
SRT = "1\n00:00:00,000 --> 00:00:00,750\n部長\n"


class StudioTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.opt = st.options(
            dict(
                users=["u", "v"],
                server="local",
                upload=True,
                localRoot=str(self.base),
                embyRoot="/media",
                notify=False,
            )
        )
        self.ref = dict(
            host="http://localhost",
            id="123",
            path="/media/demo/demo.strm",
            name="demo",
            user="u",
        )
        self.store = st.Store(self.base)
        self.client = Mock(cfg=self.opt)
        self.client.check.return_value = {"busy": False}
        self.pipeline = st.Pipeline(self.store, self.client, threading.Event(), Mock())

    def start(self):
        self.store.scan("a", [self.ref], self.opt, st.identity(self.ref))
        return self.store.all()[0]["id"]

    def test_first_snapshot_and_restart(self):
        self.assertEqual(self.store.scan("a", [self.ref], self.opt), 0)
        self.assertEqual(st.Store(self.base).scan("a", [self.ref], self.opt), 0)
        self.store.scan("a", [], self.opt)
        self.assertEqual(self.store.scan("a", [self.ref], self.opt), 1)
        self.assertEqual(
            self.store.scan(
                "b", [dict(self.ref, user="v")], self.opt, st.identity(self.ref)
            ),
            0,
        )
        uid = self.store.all()[0]["id"]
        self.store.update(uid, step="done")
        self.assertEqual(self.store.scan("a", [self.ref], self.opt), 0)
        self.store.scan("a", [], self.opt)
        self.assertEqual(self.store.scan("a", [self.ref], self.opt), 1)

    def test_default_and_no_fallback(self):
        self.assertEqual(self.opt["language"], "ja")
        self.assertEqual(
            st.MODES, dict(ja="studio_moss", ko="whisper", auto="whisper", en="whisper")
        )
        client = st.Client(self.base, self.opt, None, None)
        client.worker = Mock(return_value=dict(protocol=2, asr_modes=["whisper"]))
        with self.assertRaises(st.Later):
            client.check()
        for lang in ["en", "ko", "auto"]:
            client.check(lang)
        with self.assertRaises(st.Hold):
            st.options({"language": "unknown"})

    def test_timeline_and_review(self):
        self.assertEqual(
            st.compare(SRT, SRT.replace("部長", "社长"))[0]["flags"], ["职称"]
        )
        for text in [
            "",
            SRT.replace("750", "000"),
            SRT.replace("750", "500"),
            SRT + "\n" + SRT,
            SRT.replace("部長", ""),
        ]:
            with self.assertRaises(st.Hold):
                st.compare(SRT, text)

    def test_cancel_race(self):
        uid = self.start()
        self.store.update(uid, step="infer")
        self.assertTrue(self.store.cancel(uid))
        with self.assertRaises(InterruptedError):
            self.store.update(uid, step="deliver")
        self.pipeline.tick()
        self.assertEqual(self.store.one(uid)["step"], "cancelled")
        self.client.worker.assert_called_once_with("jobs/" + uid + "/cancel", "POST")
        self.client.call.assert_not_called()
        self.assertFalse(self.store.cancel(uid))

    def test_change_of_scope_blocks_cleanup(self):
        uid = self.start()
        self.client.cfg = dict(self.opt, users=["v"])
        self.store.update(uid, step="verify")
        self.pipeline.tick()
        self.assertTrue(self.store.one(uid)["hold"])
        self.client.call.assert_not_called()

    def test_resume_and_delivery_retry(self):
        uid = self.start()
        calls = []

        def connector(op, **kw):
            calls.append(op)
            if op == "resolve":
                return dict(items=[{}])
            if op == "fetch":
                with wave.open(kw["dest"], "wb") as w:
                    w.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
                    w.writeframes(bytes(32000))
            if op == "deliver":
                if calls.count("deliver") == 1:
                    raise st.Later("连接超时")
                return dict(scanPath="/final/demo", scanProof={})
            if op == "verifyScan":
                return dict(message="ok")
            return {}

        sent = []

        def worker(path, method="GET", **kw):
            if method == "PUT":
                self.assertEqual(kw["headers"]["X-Offset"], "128")
                sent.append(kw["data"])
                return dict(offset=128 + len(sent[-1]))
            if method == "POST":
                if path.endswith("/start"):
                    self.assertEqual(kw["json"]["asr_mode"], "studio_moss")
                return {}
            if not sent:
                return dict(status="receiving", offset=128)
            return dict(
                status="done",
                job_id=uid,
                asr_mode="studio_moss",
                jp_srt_text=SRT,
                srt_text=SRT.replace("部長", "部长"),
                asr_sec=1,
                translate_sec=1,
            )

        self.client.call.side_effect = connector
        self.client.worker.side_effect = worker
        self.pipeline.tick()
        self.assertEqual(self.store.one(uid)["step"], "deliver")
        self.store.update(uid, next=0)
        self.pipeline.tick()
        self.assertEqual(self.store.one(uid)["step"], "verify")
        self.store.update(uid, next=0)
        self.pipeline.tick()
        self.assertEqual(self.store.one(uid)["step"], "done")
        self.assertEqual(len(sent), 1)
        self.assertEqual(
            calls,
            [
                "validate",
                "resolve",
                "fetch",
                "deliver",
                "deliver",
                "notifyScan",
                "verifyScan",
            ],
        )
        self.assertFalse((self.base / "replay" / (uid + ".wav")).exists())

    def test_worker_failure_reuses_job(self):
        uid = self.start()
        self.store.update(uid, step="infer", meta={"asr_mode": "studio_moss"})
        self.client.worker.return_value = {"status": "error"}
        self.pipeline.tick()
        self.assertTrue(self.store.one(uid)["retryScheduled"])
        self.store.update(uid, next=0)
        self.pipeline.tick()
        self.assertEqual(self.store.one(uid)["engineRetries"], 1)
        self.client.worker.assert_called_with(
            "jobs/" + uid + "/retry", "POST", json={"asr_mode": "studio_moss"}
        )
        self.client.call.assert_not_called()

    def test_thumbnail_bounds(self):
        from PIL import Image

        p = st.local(self.ref, self.opt)
        p.parent.mkdir()
        Image.new("RGB", (1920, 1080)).save(p.with_name("demo-thumb.jpg"))
        data = st.thumb(dict(ref=self.ref, opt=self.opt))
        self.assertTrue(data.startswith(b"\xff\xd8"))
        self.assertLess(len(data), 150000)
        with self.assertRaises(st.Hold):
            st.local(dict(self.ref, path="/media/../demo.strm"), self.opt)

    def test_cleanup_requires_every_asset_and_same_source(self):
        old, new = [self.base / p for p in ("old/demo", "new/demo")]
        assets = ["demo.nfo", "demo.chs.srt", "demo-thumb.jpg", "extrafanart/a.jpg"]
        for folder in (old, new):
            (folder / "extrafanart").mkdir(parents=True)
            for name in assets:
                (folder / name).write_text(name)
            (folder / "demo.strm").write_text("http://localhost/video?pc=sample")
        plan = dict(
            old="old/demo",
            new="new/demo",
            stem="demo",
            images=assets[2:],
            files={name: nas.digest(new / name) for name in assets},
            prior={},
            source=hashlib.sha256(b"sample").hexdigest(),
            remove=True,
        )
        for name in assets + ["demo.strm"]:
            path = new / name
            content = path.read_bytes()
            path.write_text("changed")
            with self.assertRaises(nas.Hold):
                nas.clean(self.base, plan)
            self.assertTrue(old.is_dir())
            path.write_bytes(content)
        nas.clean(self.base, plan)
        self.assertFalse(old.exists())
        self.assertTrue(new.is_dir())
