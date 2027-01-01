"""Offline tests for the production plugin. All files and accounts are synthetic."""

import contextlib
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
sync = load(ROOT / "connectors/onestrm.py")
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


class FavoriteDeliveryTest(unittest.TestCase):
    """Use the real connector and task store with synthetic Emby responses."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.opt = st.options(
            dict(
                enabled=True,
                users=["trigger"],
                server="test",
                upload=True,
                embyRoot="/media",
                localRoot=str(self.base),
                cloudRoot="/cloud",
                unstar=True,
                moveTo="/cloud/new",
                notify=False,
            )
        )
        self.opt["refresh"] = False
        self.ref = dict(
            host="http://localhost",
            user="trigger",
            id="10",
            path="/media/old/demo/demo.strm",
            name="demo",
        )
        self.store = st.Store(self.base)
        self.store.scan("scope", [self.ref], self.opt, st.identity(self.ref))
        self.uid = self.store.all()[0]["id"]
        self.srt = self.base / "projects" / self.uid / "chs.srt"
        self.srt.parent.mkdir(parents=True)
        self.srt.write_text(SRT, encoding="utf-8")
        self.store.update(
            self.uid,
            step="verify",
            progress=96,
            film={},
            count=1,
            subtitleHash=hashlib.sha256(self.srt.read_bytes()).hexdigest(),
            scanProof=dict(source=sync.source_id("sample")),
            scanPath="/cloud/new/demo",
        )
        self.media = dict(
            Id="m",
            Path="http://localhost/movie?pc=sample",
            MediaStreams=[dict(Type="Subtitle", IsExternal=True, Codec="srt", Index=2)],
        )
        self.final = dict(
            Id="20",
            Path="/media/new/demo/demo.strm",
            UserData=dict(IsFavorite=False),
            MediaSources=[self.media],
        )
        self.old = dict(
            Id="10",
            Path=self.ref["path"],
            UserData=dict(IsFavorite=True),
            MediaSources=[dict(Path="http://localhost/movie?pickcode=sample")],
        )
        self.items = [self.old, self.final]
        self.lookup = Mock(
            side_effect=lambda: dict(Items=self.items, TotalRecordCount=len(self.items))
        )
        self.request = Mock()
        self.cleanup = Mock(return_value="迁移核验通过")
        self.content = SRT
        self.client = Mock(cfg=self.opt)
        self.client.call.side_effect = self.connector
        self.pipeline = st.Pipeline(self.store, self.client, threading.Event(), Mock())

    def get(self, route, params, stream=False):
        if stream:
            return contextlib.nullcontext(
                Mock(iter_content=lambda _: [self.content.encode()])
            )
        resp = Mock()
        if "Ids" in params:
            resp.json = self.lookup
        elif "Path" in params:
            resp.json.return_value = dict(Items=[self.final])
        else:
            resp.json.return_value = self.final
        return resp

    def connector(self, op, **params):
        self.assertEqual(op, "verifyScan")
        return sync.verify(dict(params, _complete=self.cleanup), self.get, self.request)

    def completed(self):
        self.pipeline.tick()
        self.pipeline.tick()  # No replay, even after a lost DELETE response.
        job = self.store.one(self.uid)
        self.assertEqual((job["step"], job["progress"], job["next"]), ("done", 100, 0))
        self.assertFalse(job.get("hold"))
        self.assertIn("Emby 已核对 1 条", job["message"])
        self.client.call.assert_called_once()
        self.client.worker.assert_not_called()
        return job

    def test_stale_favorite_does_not_block_verified_delivery(self):
        self.old["MediaSources"] = []
        job = self.completed()
        self.assertIn("保留收藏", job["note"])
        self.assertIn("迁移核验通过", job["message"])
        self.request.assert_not_called()

    def test_skipped_favorite_check_in_history(self):
        self.old["MediaSources"] = []
        job = self.completed()
        card = dict(job)
        st.delivery_display(card)
        self.assertEqual(card["note"], "字幕已同步至 Emby。")
        self.assertIn(job["message"], card["message"])
        self.assertIn("交付时未能确认 Emby 收藏条目", card["message"])
        self.assertIn("已跳过自动取消收藏", card["message"])
        st.delivery_display(card)
        self.assertEqual(card["message"].count("已跳过自动取消收藏"), 1)
        self.assertEqual(self.store.one(self.uid), job)
        self.request.assert_not_called()

    def test_actionable_status_stays_visible(self):
        for step, note in [
            ("verify", "无法确认收藏与原片一致，保留收藏。"),
            ("done", "字幕已交付。Emby 未确认取消收藏的结果，请在 Emby 中核对。"),
            ("done", "字幕已交付。无法读取 Emby 收藏状态，未取消收藏。"),
            ("done", ""),
        ]:
            original = {"step": step, "note": note, "message": "交付记录"}
            card = dict(original)
            st.delivery_display(card)
            self.assertEqual(card, original)

    def test_disappeared_favorite(self):
        self.items = [self.final]
        job = self.completed()
        self.assertIn("已无此收藏", job["message"])
        self.assertFalse(job["note"])
        self.request.assert_not_called()

    def test_verified_old_favorite(self):
        self.assertIn("已取消", self.completed()["message"])
        self.request.assert_called_once_with("DELETE", "Users/trigger/FavoriteItems/10")

    def test_verified_successor(self):
        self.items = [self.final]
        self.final["UserData"]["IsFavorite"] = True
        self.completed()
        self.request.assert_called_once_with("DELETE", "Users/trigger/FavoriteItems/20")

    def test_changed_account_path(self):
        self.old["Path"] = "/media/other/movie.strm"
        self.assertIn("保留收藏", self.completed()["note"])
        self.request.assert_not_called()

    def test_lookup_timeout(self):
        self.lookup.side_effect = TimeoutError("private detail")
        job = self.completed()
        self.assertIn("未取消收藏", job["note"])
        self.assertNotIn("private detail", str(job))
        self.request.assert_not_called()

    def test_ambiguous_delete_not_retried(self):
        self.request.side_effect = TimeoutError()
        self.assertIn("未确认取消收藏", self.completed()["note"])
        self.request.assert_called_once()

    def test_in_place_delivery_also_checks_source(self):
        self.final.update(Id="10", Path=self.ref["path"])
        self.old["MediaSources"] = [dict(Path="http://localhost/movie?pc=other")]
        self.items = [self.old]
        self.opt["moveTo"] = ""
        self.store.update(self.uid, opt=self.opt, scanPath="/cloud/old/demo")
        self.assertIn("保留收藏", self.completed()["note"])
        self.request.assert_not_called()

    def test_disabled_unstar(self):
        self.opt["unstar"] = False
        self.store.update(self.uid, opt=self.opt)
        self.completed()
        self.lookup.assert_not_called()
        self.request.assert_not_called()

    def test_wrong_source_still_blocks_delivery(self):
        self.media["Path"] = "http://localhost/movie?pc=other"
        self.pipeline.tick()
        self.assertEqual(self.store.one(self.uid)["step"], "verify")
        self.cleanup.assert_not_called()
        self.lookup.assert_not_called()
        self.request.assert_not_called()

    def test_wrong_subtitle_still_blocks_delivery(self):
        self.content = SRT.replace("部長", "other")
        self.pipeline.tick()
        self.assertEqual(self.store.one(self.uid)["step"], "verify")
        self.cleanup.assert_not_called()
        self.request.assert_not_called()

    def test_migration_error_still_blocks_delivery(self):
        self.cleanup.side_effect = sync.SyncError("missing NFO")
        self.pipeline.tick()
        self.assertEqual(self.store.one(self.uid)["step"], "verify")
        self.cleanup.assert_called_once()
        self.lookup.assert_not_called()
        self.request.assert_not_called()


class AudioRetentionTest(unittest.TestCase):
    def test_preserve_keep_and_waiting(self):
        import os
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "replay").mkdir()
            jobs = []
            for i, (status, keep) in enumerate([("done", True), ("send", False), ("done", False)]):
                uid = str(i)*32
                jobs.append(dict(id=uid, step=status, opt=dict(keep=keep)))
                wav = root/"replay"/(uid+".wav")
                wav.write_bytes(b"test")
                os.utime(wav,(1,1))
            st.sweep_audio(root, jobs, 90000)
            self.assertEqual(sorted(p.stem for p in (root/"replay").iterdir()),["0"*32,"1"*32])

    def test_local_requires_exact_content(self):
        import os,sqlite3
        cloud = load(ROOT/"connectors/cloud.py")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            db = root/"history.db"
            src = root/"local.mp4"
            src.write_bytes(b"123")
            with sqlite3.connect(db) as conn:
                conn.execute("create table organize_history(id integer,src_path,dest_path,entry_type,status)")
                conn.execute("insert into organize_history values (1,?, '/out/movie.mp4','qB整理','成功')",(str(src),))
            item = dict(name="movie.mp4",id="test",sha1=hashlib.sha1(b"123").hexdigest(),size=3)
            fd = cloud.local_track(item, db)
            self.assertIsNotNone(fd)
            os.close(fd)
            src.write_bytes(b"abc")
            self.assertIsNone(cloud.local_track(item,db))
