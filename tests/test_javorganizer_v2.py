"""2.0 regression tests. No real downloader, network or library access."""
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins.v3"))

from javorganizer import JavOrganizer, maintenance
from javorganizer.batch_offline import BatchOfflineManager
from javorganizer.cloud115 import Cloud115Watcher
from javorganizer.models import JavMetadata
from javorganizer.mteam import MTeamStore
from javorganizer.parser import parse_file
from javorganizer.safety import assign_subs, same_cloud_file, stable_listing, subtitle_name
from javorganizer.scrapers.engine import ScraperEngine
from javorganizer.translator import Translator


class TestOrganizerV2(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.watch = self.root / "in"
        self.library = self.root / "out"
        self.watch.mkdir()
        self.library.mkdir()
        with patch("javorganizer._PluginBase.__init__", return_value=None):
            p = self.p = JavOrganizer()
        p._data_dir = self.root
        p._enabled = True
        p._config = {"enabled": True, "watch_local_dirs": str(self.watch), "qb_auto_delete_enabled": True}
        p._history_db = self.root / "history.db"
        p._init_history_db()
        p._watcher = Cloud115Watcher(self.root / "cloud.db")
        p._mteam_store = MTeamStore(self.root / "mt.db")
        p._send_plugin_notify = MagicMock()
        p._scraper = ScraperEngine(self.root, enabled_sources=["jav321"], use_mp_proxy=False)
        p._translator = Translator(provider="off")
        self.qb = MagicMock()
        p._get_qb_services = MagicMock(return_value=[("qb", self.qb)])
        self.h = "a"*40
        self.t = NS(hash=self.h, tags="JavOrganizer, MOVIEPILOT", progress=1, save_path=str(self.watch))
        self.qb.get_torrents.return_value = ([self.t], False)
        self.qb.get_files.return_value = []
        p._mteam_store.set_state("owner:qb:"+self.h, "TEST-101")

    def video(self, name, receipt=True):
        src, dest = self.watch / name, self.library / name
        src.write_bytes(b"data")
        dest.write_bytes(b"data")
        self.qb.get_files.return_value.append(NS(name=name, size=4, progress=1))
        if receipt:
            self.p._queue_verified_source(src, name[:8], NS(storage="local", path=dest, fileid=None), 5)
        return dest

    def cleanup(self):
        with patch("time.time", return_value=time.time()+600):
            return self.p.run_qb_cleanup()

    def test_multifile_waits_for_entire_manifest(self):
        self.video("TEST-101.mp4")
        self.video("TEST-102.mp4", False)
        self.assertEqual(self.cleanup()["held"], 1)
        self.qb.delete_torrents.assert_not_called()

    def test_verified_multifile_deletes_only_once(self):
        self.video("TEST-101.mp4")
        self.video("TEST-102.mp4")
        self.assertEqual(self.cleanup()["deleted"], 1)
        self.assertEqual(self.cleanup()["deleted"], 0)
        self.qb.delete_torrents.assert_called_once_with(delete_file=True, ids=[self.h])

    def test_disabled_and_bad_receipt(self):
        dest = self.video("TEST-101.mp4")
        self.p._config["qb_auto_delete_enabled"] = False
        self.assertTrue(self.cleanup()["skipped"])
        self.p._config["qb_auto_delete_enabled"] = True
        dest.write_bytes(b"short")
        self.assertEqual(self.cleanup()["held"], 1)
        dest.unlink()
        self.cleanup()
        self.qb.delete_torrents.assert_not_called()

    def test_old_pending_unowned_stays_safe(self):
        self.p._mteam_store.enqueue_cleanup("TEST-101", str(self.watch / "test"))
        self.assertEqual(self.cleanup()["held"], 1)
        self.assertEqual(maintenance.dashboard(self.p)["review"], 1)
        self.qb.delete_torrents.assert_not_called()

    def test_replaced_hash_and_tag(self):
        self.video("TEST-101.mp4")
        self.t.hash = "b"*40
        self.cleanup()
        self.t.hash = self.h
        self.t.tags = "non-JavOrganizer"
        self.cleanup()
        self.qb.delete_torrents.assert_not_called()

    def test_cloud_verification(self):
        a = NS(fileid="1", type="file", size=1024)
        b = NS(fileid="2", type="file", size=1024)
        self.assertFalse(same_cloud_file(a, None))
        self.assertFalse(same_cloud_file(a, b))
        self.assertTrue(same_cloud_file(a, b, False))
        b.fileid = "1"
        self.assertTrue(same_cloud_file(a, b))
        b.size = 1023
        self.assertFalse(same_cloud_file(a, b))
        sc = MagicMock()
        sc.list_files.side_effect = [None, [], [NS(name="other", fileid="3", type="file")]]
        self.assertIsNone(stable_listing(sc, a))
        self.assertIsNone(stable_listing(sc, a))

    def test_failed_move_not_done_or_cleaned(self):
        p = self.p
        p._config.update(target_storage="u115", cloud115_mode="move")
        v = NS(path="/mock/TEST-101.mp4", name="TEST-101.mp4", fileid="101", size=1000)
        p._watcher.scan_watch_dirs = MagicMock(return_value=[(v, [], NS(name="mock", fileid="dir"))])
        p._prepare_cloud115_candidate = MagicMock(return_value=(parse_file(v.name), JavMetadata(number="TEST-101",title="demo",source="jav321"), None, None))
        p._resolve_115_cookie = lambda: ""
        p._detect_115_risk_cooldown = lambda op: 0
        p._ensure_cloud_folder = MagicMock()
        p._post_process_item = MagicMock()
        sc, op = MagicMock(), MagicMock()
        sc.list_files.return_value = []
        sc.get_item.return_value = None
        op.move.return_value = False
        p._get_cloud_oper = lambda sc: op
        with patch("javorganizer.StorageChain", return_value=sc):
            res = p.run_cloud115_watch(True)
        self.assertEqual((res["processed"], res["errors"]), (0,1))
        self.assertEqual(p._watcher.issues()[0]["reason"], "verify")
        op.delete.assert_not_called()
        p._post_process_item.assert_not_called()

    def test_subtitle_association_and_language(self):
        videos = [NS(name=n, path="/mock/"+n) for n in ("TEST-101.mkv", "TEST-102.mkv")]
        subs = [NS(name="TEST-102.en.srt"), NS(name="unknown.srt")]
        result = assign_subs(videos, subs)
        self.assertEqual(result["TEST-101.mkv"], [])
        self.assertEqual(result["TEST-102.mkv"], subs[:1])
        parsed = parse_file("TEST-102.mkv")
        self.p._apply_sibling_sub_badge(parsed, subs[:1])
        self.assertFalse(parsed.has_chinese_sub)
        for lang, suffix in [("ja","ja"),("zh-Hant","cht"),("chs","chs"),("chs.en","dual"),("en","en")]:
            self.assertEqual(subtitle_name("TEST-102", f"x.{lang}.srt"), f"TEST-102.{suffix}.srt")

    def test_issues_backoff_persist_retry_correct(self):
        w = self.p._watcher
        with patch("time.time", return_value=100):
            w.report("a", "/x", "network")
            self.assertEqual(w.issues()[0]["retry_at"], 400)
            w.report("a", "/x", "no_meta")
            w.report("a", "/x", "no_meta")
            self.assertEqual(w.issues()[0]["retry_at"], 172900)
            w = Cloud115Watcher(w.db_path)
            self.assertTrue(w.is_processed("a"))
            self.assertEqual(w.retry([w.issues()[0]["id"]], "TEST-102"), 1)
            self.assertFalse(w.is_processed("a"))
            self.assertEqual(w.correction("a"), "TEST-102")
            w.mark_processed("a", "/x", "/y", "done")
            self.assertFalse(w.issues())

    def test_source_circuit_breaker(self):
        eng = self.p._scraper
        with patch("javorganizer.scrapers.engine.jav321.scrape", side_effect=TimeoutError) as call:
            for _ in range(4):
                eng.scrape(parse_file("TEST-101.mp4"), force_refresh=True)
            self.assertEqual(call.call_count, 3)
            self.assertTrue(eng.network_failure)
            self.assertEqual(eng.health()["jav321"]["errors"], 3)
        self.assertIn("jav321", str(maintenance.cards(self.p)))

    def test_sakura_cooldown(self):
        tr = Translator(provider="sakura", base_url="http://localhost")
        for _ in range(3):
            tr.last_ai_error = "Timeout"
        self.assertFalse(tr.is_ai_ready())
        with patch("time.time", return_value=time.time()+301):
            self.assertTrue(tr.is_ai_ready())

    def test_quota_manual_pause_and_resume(self):
        cfg = {"cloud115_cookie": "dummy", "quota_alert": True}
        mgr = BatchOfflineManager(self.root, lambda: cfg, set, lambda: None, self.p._send_plugin_notify)
        mgr.queue_path.write_text(json.dumps({"items": [1,2]}))
        state = mgr._load_state()
        state.update(status="paused", paused_reason="手动暂停", next_index=1)
        mgr._save_state(state)
        with patch("javorganizer.batch_offline.requests.get") as get, patch.object(mgr, "start") as start:
            mgr.check_quota()
            get.assert_not_called()
            state["paused_reason"] = "115 离线配额不足：剩余 0"
            mgr._save_state(state)
            get.return_value.status_code = 200
            get.return_value.json.return_value = {"surplus":0, "package":{"1":{"surplus":123}}}
            self.assertFalse(mgr.check_quota()["ready"])
            get.return_value.json.return_value = {"surplus":1}
            mgr.check_quota()
            mgr.check_quota()
            self.p._send_plugin_notify.assert_called_once()
            start.assert_not_called()
            cfg["quota_resume"] = True
            mgr.check_quota()
            self.assertEqual(start.call_args.kwargs["quota_checkpoint"]["next_index"], 1)

    def test_missing_only_and_preview(self):
        import threading
        v = self.library / "TEST-101.mp4"
        v.write_bytes(b"video")
        poster = v.with_name("TEST-101-poster.jpg")
        poster.write_bytes(b"keep")
        self.p._add_history("本地整理","TEST-101","",str(v),str(v),[],"","成功",storage="local")
        self.p._scraper.save_cache(JavMetadata(number="TEST-101", title="测试", source="jav321"))
        lock = threading.Lock()
        preview = maintenance.preview(self.p, lock, str(v))
        self.assertTrue(preview["items"][0]["dest"])
        report = maintenance.audit(self.p, lock, "audit", [], 20, 0)
        item = report["items"][0]
        self.assertTrue(item["video"])
        self.assertFalse(item["nfo"])
        self.assertTrue(item["poster"])
        self.assertFalse(v.with_suffix(".nfo").exists())
        with patch("javorganizer.maintenance.generate_artwork_files") as art:
            report = maintenance.audit(self.p, lock, "repair", [item["id"]], 20, 0)
            art.assert_not_called()
        self.assertTrue(report["items"][0]["nfo"])
        self.assertEqual(poster.read_bytes(), b"keep")
        self.assertEqual(v.read_bytes(), b"video")

    def test_persisted_cooldown_prevents_search(self):
        self.p._mteam_store.set_state("cooldown", json.dumps({"count":1, "page":2, "until":time.time()+300}))
        with patch.object(self.p, "_get_mteam_site_config") as mt:
            self.assertTrue(self.p.run_mteam_batch()["rate_limited"])
            mt.assert_not_called()

    def test_daily_once(self):
        with patch("javorganizer.maintenance.datetime") as dt:
            from datetime import datetime
            dt.now.return_value = datetime(2026, 12, 27, 9, 0)
            maintenance.daily(self.p)
            maintenance.daily(self.p)
            self.p._send_plugin_notify.assert_called_once()

    def test_translate_only_preserves_existing_nfo(self):
        import threading
        p = self.p
        video = self.library / 'TEST-101.mp4'
        video.write_bytes(b'video')
        nfo = video.with_suffix('.nfo')
        nfo.write_bytes(b'old metadata')
        p._add_history("本地整理","TEST-101","",str(video),str(video),[],"","成功",storage="local")
        p._scraper.save_cache(JavMetadata(number="TEST-101", title="タイトル", source="jav321"))
        p._translator = MagicMock()
        p._translator.translate_title_and_plot.return_value = ("译名", "", True)
        data = maintenance.audit(p, threading.Lock(), "translate", [1], 1, 0)
        self.assertIn("NFO", data["items"][0]["written"])
        self.assertIn("译名", nfo.read_text())
        self.assertEqual(next(self.library.glob('*.bak')).read_bytes(), b'old metadata')
        self.assertEqual(video.read_bytes(), b'video')

    def test_cloud_translation_rolls_back_rename_failure(self):
        p = self.p
        sc, op = MagicMock(), MagicMock()
        p._get_cloud_oper = lambda *_: op
        video = Path("/cloud/TEST-101.mp4")
        old = NS(name="TEST-101.nfo", fileid="1")
        entries = {video.name:NS(name=video.name, fileid="2"),old.name:old}
        sc.get_item.side_effect = lambda fi: entries.get(Path(fi.path).name) if not fi.path.endswith("/") else NS(fileid="3")
        sc.list_files.side_effect = lambda *a, **k: list(entries.values())
        def upload(folder, path, name):
            entries[name] = NS(name=name, fileid="4", size=path.stat().st_size)
            return True
        sc.upload_file.side_effect = upload
        def rename(item, name):
            if item.fileid=="4":
                return False
            entries.pop(item.name)
            entries[name] = NS(name=name, fileid=item.fileid)
            return True
        op.rename.side_effect = rename
        with self.assertRaises(IOError):
            maintenance._publish_translation(p,sc,"u115",video,JavMetadata(number="TEST-101",title="译名"),parse_file(video.name))
        self.assertEqual(entries[old.name].fileid, old.fileid)
        op.delete.assert_not_called()

    def test_manual_single_cloud_file_does_not_take_other_subtitles(self):
        first = NS(storage="u115", type="file", name="TEST-101.mkv", path="/mock/TEST-101.mkv", size=1024**3)
        second = NS(type="file", name="TEST-102.mkv", path="/mock/TEST-102.mkv", size=1024**3)
        sc = MagicMock()
        sc.list_files.return_value = [first, second, NS(type="file",name="unknown.srt")]
        targets = self.p._scan_u115_manual_targets(sc, first, first.path, 0)
        self.assertEqual(targets[0][3], [])
        self.assertFalse(targets[0][4])

    def test_upgrade_migrates_no_meta_once(self):
        w = self.p._watcher
        w.mark_processed("test-key", "/x", "", "skipped_no_meta")
        w = Cloud115Watcher(w.db_path)
        self.assertEqual(w.issue_count(), 1)
        w = Cloud115Watcher(w.db_path)
        self.assertEqual(w.issue_count(), 1)
        w.mark_processed("test-key", "/x", "/out", "done")
        self.assertFalse(Cloud115Watcher(w.db_path).issues())
