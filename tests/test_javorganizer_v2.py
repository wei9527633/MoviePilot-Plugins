"""2.x regression tests. No real downloader, network or library access."""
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

    def remove_issue(self, row, files=True):
        return self.p.api_maintenance("delete_source" if files else "dismiss", ids=str(row["id"]), stamps=row["stamp"])

    def upload_fixture(self, before=0):
        from javorganizer import upload_limit
        self.p._config["qb_limit_115_upload"] = True
        caps = []
        qb = self.qb
        qb._host = "fixture"
        qb._port = 10
        qb.qbc.transfer_speed_limits_mode.return_value = "0"
        qb.qbc.transfer_upload_limit.side_effect = lambda: caps[-1] if caps else before
        qb.qbc.transfer_set_upload_limit.side_effect = lambda limit: caps.append(limit)
        ns = {"__name__": "oss2.api"}
        exec("def upload_part(): return True", ns)
        def run(action, storage="u115"):
            return upload_limit.upload(self.p, lambda *_: action(), NS(storage=storage), "demo", "demo")
        return caps, ns["upload_part"], run

    def manual_retry(self, row):
        return self.p.api_maintenance("manual_retry", ids=str(row["id"]), stamps=row["stamp"])

    def cloud_retry(self, legacy=False):
        from javorganizer import issue_ops, recovery
        from javorganizer.cloud115 import PLUS
        p = self.p
        src = self.watch / "TEST-101.mp4"
        src.write_bytes(b"data")
        self.library.mkdir(exist_ok=True)
        target = self.library / "TEST-101-LTX.mp4"
        target.with_suffix(".strm").write_text("https://example.invalid/?pc=video")
        self.t.state = "stoppedUP"
        self.t.content_path = str(src)
        self.qb.get_files.return_value = [NS(name=src.name, size=4, progress=1)]
        p._config.update(target_storage=PLUS, dest_on_exists="verified_replace",
                         qb_auto_delete_delay=7, sub_enabled=False, emby_refresh_enabled=False)
        p._detect_115_risk_cooldown = lambda: 0
        p._get_cloud_oper = MagicMock()
        p._scraper.get_cached = MagicMock(return_value=JavMetadata(
            number="TEST-101", title="Test", source="jav321", plot="Test"))
        item = NS(storage=PLUS, type="file", size=4, fileid="10", path=str(target),
                  name=target.name, pickcode="video")
        chain = MagicMock()
        chain.get_item.return_value = NS(path=str(target.parent),fileid="1")
        entries = [item] + [NS(name=target.stem+s, type="file", size=4)
                            for s in ("-poster.jpg","-fanart.jpg","-thumb.jpg")]
        chain.list_files.side_effect = lambda *a,**k:list(entries)
        def upload(folder, path, name):
            rec = NS(name=name, type="file", fileid="20", size=path.stat().st_size)
            entries.append(rec)
            return rec
        chain.upload_file.side_effect = upload
        patcher = patch("javorganizer.recovery.StorageChain", return_value=chain)
        patcher.start()
        self.addCleanup(patcher.stop)
        if legacy:
            p._add_history("qB整理","TEST-101","",str(src),str(target),[],"","失败","No space")
        else:
            recovery.checkpoint(p, src, "TEST-101", item)
        issue_ops.record_local(p._watcher, src, {"reason":"post_failed"})
        return src, item, chain, entries

    def test_paused_retry_only_repairs_missing_and_queues_once(self):
        from javorganizer import recovery
        src, item, chain, entries = self.cloud_retry(legacy=True)
        with patch("javorganizer.upgrades.accept") as replace, patch("javorganizer.recovery.missing_art") as art:
            self.assertTrue(self.p._direct_transfer_local_file(src)["success"])
            replace.assert_not_called()
            art.assert_not_called()
        self.assertEqual(chain.upload_file.call_count, 1)
        self.assertTrue(chain.upload_file.call_args.args[-1].endswith(".nfo"))
        self.assertFalse(self.p._watcher.issue_count())
        self.p._queue_verified_source(src,"TEST-101",item,7)
        receipt, = self.p._mteam_store.list_pending_cleanups()
        self.assertEqual(receipt["target_id"], "10")
        self.assertGreater(receipt["delete_after"]-time.time(),410)
        self.assertFalse(self.p._mteam_store.get_state(recovery.key(src)))
        with patch("javorganizer.StorageChain") as mock:
            mock.return_value.get_item.return_value=item
            self.assertEqual(self.cleanup()["deleted"],1)
        self.qb.delete_torrents.assert_called_once_with(delete_file=True, ids=[self.h])

    def test_retry_keeps_existing_assets_and_respects_disabled_cleanup(self):
        src, item, chain, entries = self.cloud_retry()
        self.p._config["qb_auto_delete_enabled"]=False
        entries.append(NS(name=Path(item.path).stem+".nfo", type="file",size=5))
        self.assertTrue(self.p._direct_transfer_local_file(src)["success"])
        chain.upload_file.assert_not_called()
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_changed_remote_id_rejects_recovery_even_at_equal_size(self):
        src, item, chain, entries = self.cloud_retry()
        item.fileid="changed"
        self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
        self.assertIn("身份",self.p._watcher.issues()[0]["target"])
        chain.upload_file.assert_not_called()
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_recovery_rejects_changed_source(self):
        src, item, chain, entries = self.cloud_retry()
        src.write_bytes(b"changed")
        self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
        chain.upload_file.assert_not_called()
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_retry_attachment_failure_retains_checkpoint_and_source(self):
        from javorganizer import recovery
        src, item, chain, entries = self.cloud_retry()
        chain.upload_file.side_effect = lambda *_:None
        self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
        self.assertTrue(self.p._mteam_store.get_state(recovery.key(src)))
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())
        self.assertTrue(src.is_file())
        self.assertIn("上传未确认",self.p._watcher.issues()[0]["target"])

    def test_retry_unmatched_emby_never_queues(self):
        src, item, chain, entries = self.cloud_retry()
        self.p._config["emby_refresh_enabled"]=True
        with patch("javorganizer.upgrades.emby",return_value=False), patch.object(self.p,"_refresh_emby") as trigger:
            self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
            trigger.assert_called_once()
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_retry_missing_strm_retriggers_without_video_upload(self):
        src, item, chain, entries = self.cloud_retry()
        self.p._config["webhook_url"]="https://example.invalid"
        Path(item.path).with_suffix(".strm").unlink()
        with patch.object(self.p,"_send_webhook") as trigger:
            self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
            trigger.assert_called_once()
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())
        self.assertTrue(all(c.args[-1].endswith(".nfo") for c in chain.upload_file.call_args_list))

    def test_legacy_target_without_identity_keeps_original(self):
        src, item, chain, entries = self.cloud_retry(legacy=True)
        Path(item.path).with_suffix(".strm").write_text("?pc=other")
        self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
        chain.upload_file.assert_not_called()
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_retry_cleanup_recovers_after_qb_outage(self):
        src, item, chain, entries = self.cloud_retry()
        self.qb.get_torrents.return_value = (None, True)
        self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
        self.assertIn("qB", self.p._watcher.issues()[0]["target"])
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())
        self.qb.get_torrents.return_value = ([self.t], False)
        self.assertTrue(self.p._direct_transfer_local_file(src)["success"])
        self.assertEqual(len(self.p._mteam_store.list_pending_cleanups()), 1)
        self.assertEqual(chain.upload_file.call_count, 1)

    def test_retry_unavailable_manifest_does_not_drop_pending(self):
        src, item, chain, entries = self.cloud_retry()
        self.qb.get_files.return_value = []
        self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())
        self.assertTrue(self.p._watcher.issue_count())

    def test_retry_local_without_qb_ownership(self):
        src, item, chain, entries = self.cloud_retry()
        self.p._mteam_store.set_state("owner:qb:"+self.h, "")
        self.qb.get_torrents.return_value = ([], False)
        self.assertTrue(self.p._direct_transfer_local_file(src)["success"])
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_retry_missing_subtitle_only_uses_download(self):
        src, item, chain, entries = self.cloud_retry()
        self.p._config["sub_enabled"] = True
        self.p._sub_finder = MagicMock()
        def find(**kwargs):
            self.assertEqual(kwargs["source_video"], src)
            self.assertIsNone(kwargs["cid_provider"])
            sub = kwargs["out_dir"] / (kwargs["stem"] + ".chs.srt")
            sub.write_text("subtitle")
            return NS(local_path=str(sub))
        self.p._sub_finder.find_and_prepare.side_effect = find
        entries.append(NS(name=Path(item.path).stem+".nfo", type="file", size=5))
        self.assertTrue(self.p._direct_transfer_local_file(src)["success"])
        self.assertEqual(chain.upload_file.call_count, 1)
        self.assertTrue(chain.upload_file.call_args.args[-1].endswith(".chs.srt"))

    def test_retry_protects_existing_subtitles(self):
        src, item, chain, entries = self.cloud_retry()
        self.p._config["sub_enabled"] = True
        self.p._sub_finder = MagicMock()
        entries.append(NS(name=Path(item.path).stem+".精翻.ass", type="file", size=5))
        self.assertTrue(self.p._direct_transfer_local_file(src)["success"])
        self.p._sub_finder.find_and_prepare.assert_not_called()
        self.assertEqual(chain.upload_file.call_count, 1)
        self.assertTrue(chain.upload_file.call_args.args[-1].endswith(".nfo"))

    def test_retry_cloud_query_failure_never_reuploads(self):
        src, item, chain, entries = self.cloud_retry()
        chain.list_files.side_effect = lambda *a, **kw: None
        self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
        chain.upload_file.assert_not_called()
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_retry_only_reuploads_strictly_missing_video(self):
        src, item, chain, entries = self.cloud_retry()
        entries.remove(item)
        Path(item.path).with_suffix(".strm").unlink()
        op = self.p._get_cloud_oper.return_value
        self.p._ensure_cloud_folder = MagicMock(return_value=chain.get_item.return_value)
        op.get_item_strict.side_effect = lambda path: item if item in entries else None
        old_upload = chain.upload_file.side_effect
        def upload(folder, path, name):
            if path == src:
                item.fileid = "11"
                entries.append(item)
                return item
            return old_upload(folder, path, name)
        chain.upload_file.side_effect = upload
        self.assertTrue(self.p._direct_transfer_local_file(src)["success"])
        self.assertEqual(sum(c.args[1] == src for c in chain.upload_file.call_args_list), 1)
        receipt, = self.p._mteam_store.list_pending_cleanups()
        self.assertEqual(receipt["target_id"], "11")

    def test_post_failure_and_success_update_mp_issue(self):
        from javorganizer import recovery
        src, item, chain, entries = self.cloud_retry()
        with patch.object(self.p, "_post_process_item", side_effect=OSError(28, "no space")):
            self.assertFalse(self.p._safe_post_process("qB整理", parse_file(src), src, item, None, {}))
        self.assertTrue(self.p._watcher.issue_count())
        self.assertTrue(self.p._mteam_store.get_state(recovery.key(src)))
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())
        with patch.object(self.p, "_post_process_item", return_value=item.path):
            self.assertTrue(self.p._safe_post_process("qB整理", parse_file(src), src, item, None, {}))
        self.assertFalse(self.p._watcher.issue_count())
        self.assertFalse(self.p._mteam_store.get_state(recovery.key(src)))

    def test_first_upload_incomplete_nfo_keeps_checkpoint(self):
        from javorganizer import recovery
        src, item, chain, entries = self.cloud_retry()
        chain.upload_file.side_effect = lambda *args: None
        folder = str(Path(item.path).parent)
        self.p._scrape_and_translate = MagicMock(return_value=self.p._scraper.get_cached.return_value)
        with patch("javorganizer.StorageChain", return_value=chain), patch(
                "javorganizer.build_target_paths", return_value=(folder, item.path, None)), patch(
                "javorganizer.generate_artwork_files", return_value={}):
            self.assertFalse(self.p._safe_post_process("qB整理", parse_file(src), src, item,
                                                        chain.get_item.return_value, {}))
        chain.upload_file.assert_called_once()
        self.assertTrue(self.p._mteam_store.get_state(recovery.key(src)))
        self.assertTrue(self.p._watcher.issue_count())
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_manual_retry_after_initial_upload_failure_queues_once(self):
        from javorganizer import recovery
        src, item, chain, entries = self.cloud_retry()
        recovery.clear(self.p, src)
        entries.remove(item)
        old_upload = chain.upload_file.side_effect
        def upload(folder, path, name):
            if path == src:
                entries.append(item)
                return item
            return old_upload(folder, path, name)
        chain.upload_file.side_effect = upload
        self.p._get_cloud_oper.return_value.get_item_strict.side_effect = lambda path: item if item in entries else None
        self.p._ensure_cloud_folder = MagicMock(return_value=chain.get_item.return_value)
        self.p._scrape_and_translate = MagicMock(return_value=self.p._scraper.get_cached.return_value)
        folder = str(Path(item.path).parent)
        with patch("javorganizer.StorageChain", return_value=chain), patch(
                "javorganizer.build_target_paths", return_value=(folder, item.path, None)), patch(
                "javorganizer.upgrades.accept", return_value=None), patch.object(self.p, "_reconcile_mp_transfer_history"):
            self.assertTrue(self.p._direct_transfer_local_file(src)["success"])
        self.assertEqual(len(self.p._mteam_store.list_pending_cleanups()), 1)
        self.assertFalse(self.p._watcher.issue_count())

    def test_checkpoint_survives_target_storage_change(self):
        src, item, chain, entries = self.cloud_retry()
        self.p._config["target_storage"] = "local"
        self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
        self.assertIn("接口", self.p._watcher.issues()[0]["target"])
        chain.upload_file.assert_not_called()
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def ahead_fixture(self):
        from javorganizer.models import SubtitleResult
        src, item, chain, entries = self.cloud_retry()
        p = self.p
        p._config["sub_enabled"] = True
        p._scraper.scrape = MagicMock(return_value=p._scraper.get_cached.return_value)
        p._sub_finder = MagicMock(local_sub_dir="")
        def match(**kw):
            if kw["source_video"] != src or kw["cid_provider"] is not None:
                raise AssertionError("wrong source")
            candidate = kw["out_dir"] / "test.chs.srt"
            candidate.write_text("prepared")
            return SubtitleResult(str(candidate), source="test", synced=True)
        p._sub_finder.find_and_prepare.side_effect = match
        return src, item, chain

    def upload_overlap(self, retry=False, fail=False):
        import threading
        from javorganizer import recovery
        src, item, chain = self.ahead_fixture()
        p = self.p
        recovery.clear(p, src)
        entries = chain.list_files()
        entries.remove(item)
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        match = p._sub_finder.find_and_prepare.side_effect
        def block(**kw):
            entered.set()
            try:
                self.assertTrue(release.wait(3))
                return match(**kw)
            finally:
                finished.set()
        p._sub_finder.find_and_prepare.side_effect = block
        overlapping = []
        def upload(folder, path, name):
            if path == src:
                overlapping.append(entered.wait(2) and not finished.is_set())
                release.set()
                if fail:
                    return None
                entries.append(item)
                return item
            rec = NS(name=name, type="file", fileid="20", size=path.stat().st_size)
            entries.append(rec)
            return rec
        chain.list_files.side_effect = lambda *a,**k:list(entries)
        chain.upload_file.side_effect = upload
        p._get_cloud_oper.return_value.get_item_strict.side_effect = lambda path: item if item in entries else None
        p._ensure_cloud_folder = MagicMock(return_value=chain.get_item.return_value)
        p._scrape_and_translate = MagicMock(return_value=p._scraper.get_cached.return_value)
        folder = str(Path(item.path).parent)
        with patch("javorganizer.StorageChain",return_value=chain), patch(
                "javorganizer.build_target_paths",return_value=(folder,item.path,None)), patch(
                "javorganizer.upgrades.accept",return_value=None), patch.object(p,"_reconcile_mp_transfer_history"), patch(
                "javorganizer.recovery.is_retry",return_value=retry), patch(
                "javorganizer.generate_artwork_files",return_value={}):
            result = p._direct_transfer_local_file(src)
        self.assertEqual(overlapping,[True],result)
        self.assertTrue(finished.wait(3))
        self.assertEqual(result["success"],not fail,result)
        p._sub_finder.find_and_prepare.assert_called_once()
        self.assertEqual(sum(call.args[1]==src for call in chain.upload_file.call_args_list),1)
        if fail:
            self.assertFalse(p._mteam_store.list_pending_cleanups())
            chain.upload_file.assert_called_once()
        else:
            self.assertEqual(sum(call.args[-1].endswith(".srt") for call in chain.upload_file.call_args_list),1)

    def test_new_download_subtitles_overlap_upload(self):
        self.upload_overlap()

    def test_retry_subtitles_overlap_upload(self):
        self.upload_overlap(retry=True)

    def test_failed_upload_never_publishes_prepared_subtitle(self):
        self.upload_overlap(fail=True)

    def test_upload_worker_no_match_or_error(self):
        from javorganizer import pipeline
        src, item, chain = self.ahead_fixture()
        parsed = parse_file(src)
        p = self.p
        for effect, searched in [(lambda **kw:None,True),(TimeoutError(),False)]:
            p._sub_finder.find_and_prepare.side_effect = effect
            result = pipeline.during_upload(p,src,parsed,None,item.name)
            self.assertEqual(pipeline.consume(p,result,src,parsed,self.library,"test"),(searched,None))
        p._config["sub_enabled"] = False
        self.assertIsNone(pipeline.during_upload(p,src,parsed,None,item.name))
        chain.upload_file.assert_not_called()

    def test_current_upload_invalidated_by_sidecar_or_settings(self):
        from javorganizer import pipeline
        src, item, chain = self.ahead_fixture()
        p = self.p
        parsed = parse_file(src)
        for change in ("subtitle","config","video"):
            job = pipeline.collect(pipeline.during_upload(p,src,parsed,None,item.name))
            self.assertTrue(job and job["result"])
            if change=="config":
                p._config = p._config.copy()
            elif change=="video":
                src.write_bytes(b"replaced")
            else:
                src.with_suffix(".srt").write_text("new")
            self.assertEqual(pipeline.consume(p,job,src,parsed,self.library,"test"),(False,None))

    def test_running_lookahead_claim_does_not_block_or_duplicate(self):
        import threading
        from javorganizer import pipeline
        src, item, chain = self.ahead_fixture()
        p, parsed = self.p, parse_file(src)
        entered, release = threading.Event(), threading.Event()
        match = p._sub_finder.find_and_prepare.side_effect
        def block(**kw):
            entered.set()
            release.wait(3)
            return match(**kw)
        p._sub_finder.find_and_prepare.side_effect = block
        self.assertTrue(p._lookahead.start(p,src))
        self.assertTrue(entered.wait(2))
        try:
            pending = p._lookahead.claim(p,src,parsed)
            self.assertFalse(pending.done())
            self.assertIs(pipeline.during_upload(p,src,parsed,None,item.name,pending),pending)
        finally:
            release.set()
        self.assertTrue(pipeline.consume(p,pending,src,parsed,self.library,"test")[1].synced)
        p._sub_finder.find_and_prepare.assert_called_once()

    def test_lookahead_local_and_single_use(self):
        src, item, chain = self.ahead_fixture()
        a = self.p._lookahead
        self.assertTrue(a.start(self.p, src))
        job = a.take(self.p, src, parse_file(src))
        self.assertIsNotNone(job)
        self.assertIsNone(a.take(self.p, src, parse_file(src)))
        self.assertFalse(self.p._sub_finder.find_and_prepare.call_args.kwargs["out_dir"].exists())
        result = a.materialize(self.p, job, src, parse_file(src), self.library, "renamed")
        self.assertTrue(result.synced)
        self.assertEqual(Path(result.local_path).name, "renamed.chs.srt")
        self.assertEqual(Path(result.local_path).read_text(), "prepared")
        self.assertEqual(a.status(), {"state":"idle", "hits":1})
        chain.upload_file.assert_not_called()
        self.qb.delete_torrents.assert_not_called()
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_lookahead_overlaps_without_acquiring_cloud_or_post_locks(self):
        import threading
        from javorganizer import _U115_LOCK, _POST_LOCK
        src, item, chain = self.ahead_fixture()
        a = self.p._lookahead
        entered, release = threading.Event(), threading.Event()
        match = self.p._sub_finder.find_and_prepare.side_effect
        def block(**kw):
            entered.set()
            release.wait(3)
            return match(**kw)
        self.p._sub_finder.find_and_prepare.side_effect = block
        with _POST_LOCK, _U115_LOCK:
            try:
                self.assertTrue(a.start(self.p, src))
                self.assertTrue(entered.wait(2))
                self.assertTrue(a.start(self.p, src))
                self.assertEqual(a.status()["state"], "running")
                self.assertFalse(a.start(self.p, self.watch / "TEST-102.mp4"))
            finally:
                release.set()
        self.assertIsNotNone(a.take(self.p, src, parse_file(src)))
        self.p._sub_finder.find_and_prepare.assert_called_once()
        chain.upload_file.assert_not_called()

    def test_lookahead_rechecks_source_and_sidecars(self):
        src, item, chain = self.ahead_fixture()
        a = self.p._lookahead
        for modified in (src.with_suffix(".chs.srt"), src):
            self.assertTrue(a.start(self.p, src))
            job = a.take(self.p, src, parse_file(src))
            self.assertIsNotNone(job)
            modified.write_text("new!")
            self.assertIsNone(a.materialize(self.p, job, src, parse_file(src), self.library, "test"))
        self.assertEqual(a.status()["hits"], 0)

    def test_lookahead_excludes_unowned_and_partial_downloads(self):
        src, item, chain = self.ahead_fixture()
        a = self.p._lookahead
        for progress, owner in [(0.6, "TEST-101"), (1, ""), (1,"TEST-102")]:
            self.p._mteam_store.set_state("owner:qb:"+self.h, owner)
            self.t.progress = progress
            self.assertTrue(a.start(self.p, src))
            self.assertIsNone(a.take(self.p, src, parse_file(src)))
        self.p._sub_finder.find_and_prepare.assert_not_called()
        self.p._scraper.scrape.assert_not_called()

    def test_lookahead_failure_and_disabled_fallback(self):
        src, item, chain = self.ahead_fixture()
        a = self.p._lookahead
        self.p._config["sub_enabled"] = False
        self.assertFalse(a.start(self.p, src))
        self.p._config["sub_enabled"] = True
        self.p._sub_finder.find_and_prepare.side_effect = TimeoutError()
        self.assertTrue(a.start(self.p, src))
        self.assertIsNone(a.take(self.p, src, parse_file(src)))
        self.assertEqual(a.status()["state"], "idle")
        self.assertFalse(self.p._mteam_store.list_pending_cleanups())

    def test_lookahead_drops_stale_or_changed_ownership(self):
        src, item, chain = self.ahead_fixture()
        a = self.p._lookahead
        self.assertTrue(a.start(self.p, src))
        self.assertTrue(a.job["done"].wait(3))
        self.qb.get_torrents.return_value = ([], False)
        self.assertIsNone(a.take(self.p, src, parse_file(src)))
        self.qb.get_torrents.return_value = ([self.t], False)
        self.assertTrue(a.start(self.p, src))
        self.assertTrue(a.job["done"].wait(3))
        with patch("time.monotonic", return_value=time.monotonic()+1300):
            self.assertIsNone(a.take(self.p, src, parse_file(src)))
            self.assertEqual(a.status()["state"], "idle")

    def test_post_process_reuses_subtitle_with_target_name(self):
        src, item, chain = self.ahead_fixture()
        a = self.p._lookahead
        a.start(self.p, src)
        job = a.take(self.p, src, parse_file(src))
        folder = str(Path(item.path).parent)
        self.p._config.update(qb_auto_delete_enabled=False, cloud115_upload_delay=0)
        with patch("javorganizer.StorageChain", return_value=chain), patch(
                "javorganizer.build_target_paths", return_value=(folder, item.path, None)), patch(
                "javorganizer.generate_artwork_files", return_value={}):
            self.assertTrue(self.p._safe_post_process("qB整理", parse_file(src), src, item,
                chain.get_item.return_value, prepared=job, meta=self.p._scraper.scrape.return_value))
        self.p._sub_finder.find_and_prepare.assert_called_once()
        self.assertIn("TEST-101-LTX.chs.srt", [c.args[-1] for c in chain.upload_file.call_args_list])
        self.assertEqual(a.status()["hits"], 1)

    def test_rescue_next_number_only_hints_never_submits(self):
        import threading
        first = self.watch / "TEST-101.mp4"
        second = self.watch / "TEST-102.mp4"
        first.write_bytes(b"data")
        second.write_bytes(b"file")
        signal = threading.Event()
        with patch.object(self.p, "_direct_transfer_local_file", side_effect=lambda *a, **kw:signal.set()) as call:
            out = self.p.api_rescue_local("TEST-101", "TEST-102")
            self.assertTrue(signal.wait(2))
            self.assertEqual(out["count"], 1)
            call.assert_called_once_with(first, backlog=True, following=second)
            self.assertNotIn(str(second), self.p._rescue_inflight)

    def test_priority_lane_serial_fair_and_nonpreemptive(self):
        from javorganizer.pipeline import Lane
        import threading
        lane = Lane()
        order = []
        def task(i):
            with lane.turn(i > 0):
                order.append(i)
        threads = [threading.Thread(target=task, args=(i,)) for i in range(4)]
        with lane.turn(False):
            for i, thread in enumerate(threads):
                thread.start()
                with lane.cv:
                    self.assertTrue(lane.cv.wait_for(lambda:len(lane.waiting) == i+1, 2))
            self.assertEqual(order, [])
            self.assertTrue(lane.defer_stage(False))
        for thread in threads:
            thread.join(2)
        self.assertEqual(order, [1, 2, 0, 3])
        self.assertFalse(lane.defer_stage(False))

    def test_retry_local_single_and_busy(self):
        from javorganizer import issue_ops
        p = self.p
        src = self.watch / "TEST-101.mp4"
        src.write_bytes(b"clip")
        self.t.content_path = str(src)
        self.t.state = "stoppedUP"
        self.qb.get_files.return_value = [NS(name=src.name, progress=1, size=4)]
        issue_ops.report_timeout(p._watcher, src)
        row = p.api_feed(state="manual")["items"][0]
        with patch.object(p, "_start_local_transfer", return_value=True) as start:
            p._rescue_inflight.add(str(src))
            try:
                self.assertTrue(p.api_feed()["items"][0]["inflight"])
                self.assertFalse(self.manual_retry(row)["success"])
            finally:
                p._rescue_inflight.discard(str(src))
            self.assertTrue(self.manual_retry(row)["success"])
            start.assert_called_once_with(src)
        self.qb.delete_torrents.assert_not_called()

    def test_retry_local_resolves_completed_and_refuses_multi(self):
        from javorganizer import issue_ops
        p = self.p
        src = self.watch / "TEST-101.mp4"
        src.write_bytes(b"clip")
        issue_ops.report_timeout(p._watcher, src)
        p._add_history("qB整理", "TEST-101", "", str(src), "/archive/demo", [], "", "成功", storage="local")
        self.assertTrue(self.manual_retry(p.api_feed()["items"][0])["success"])
        self.assertEqual(p._watcher.issue_count(), 0)
        (self.watch / "TEST-102.mp4").write_bytes(b"other")
        p._watcher.report(issue_ops.local_key(self.watch), str(self.watch), "qb_review")
        self.assertIn("2 个视频", self.manual_retry(p.api_feed()["items"][0])["message"])
        self.assertEqual(p._watcher.issue_count(), 1)

    def test_manual_retry_cloud_never_repeats_uncertain_move(self):
        from javorganizer.cloud115 import PLUS
        p = self.p
        p._config.update(target_storage=PLUS)
        p._detect_115_risk_cooldown = lambda: 0
        src = "/云下载/demo.mp4"
        p._watcher.report(PLUS+":50",src,"verify","/library/demo.mp4")
        p._watcher.report("b","/云下载/b.mp4","no_meta")
        self.assertEqual(p.api_feed(state="manual")["total"],2)
        row = p.api_feed(state="review")["items"][0]
        item = NS(path=src,type="file",fileid="50")
        op = MagicMock()
        p._get_cloud_oper = MagicMock(return_value=op)
        with patch("javorganizer.StorageChain"):
            op.get_item_strict.side_effect = [None, item, item, item, None]
            self.assertFalse(self.manual_retry(row)["success"])
            self.assertFalse(self.manual_retry(row)["success"])
            self.assertTrue(self.manual_retry(row)["success"])
            self.assertFalse(self.manual_retry(row)["success"])
        op.move.assert_not_called()
        self.assertEqual(p.api_feed(state="scheduled")["total"],1)

    def test_retry_subtitle_only(self):
        from javorganizer.cloud115 import PLUS
        p = self.p
        p._config.update(target_storage=PLUS)
        p._detect_115_risk_cooldown = lambda: 0
        p._watcher.report(PLUS+":50","/云下载/demo.mp4","subtitle","/library/demo.mp4")
        p._add_history("115转存","TEST-101","","/云下载/demo.mp4","/library/demo.mp4",[],"","成功",storage=PLUS)
        with patch("javorganizer.maintenance.audit",return_value={"items":[{"video":True,"subtitle":True}]}) as audit:
            self.assertTrue(self.manual_retry(p.api_feed()["items"][0])["success"])
            self.assertEqual(audit.call_args.args[2],"subtitle")
        self.assertEqual(p._watcher.issue_count(),0)

    def test_upload_rapid_and_unrelated_no_limit(self):
        caps, part, run = self.upload_fixture()
        self.assertEqual(run(lambda: 100), 100)
        self.assertTrue(run(part, "local"))
        self.p._config["qb_limit_115_upload"] = False
        self.assertTrue(run(part))
        self.assertEqual(caps, [])
        self.qb.qbc.transfer_upload_limit.assert_not_called()

    def test_upload_part_restore_even_on_failure(self):
        from javorganizer import upload_limit
        caps, part, run = self.upload_fixture(350000)
        def fail():
            self.assertFalse(caps)
            part()
            part()
            self.assertEqual(caps, [102400])
            self.assertTrue(json.loads(self.p._mteam_store.get_state(upload_limit.KEY)))
            raise OSError("transfer")
        with self.assertRaises(OSError):
            run(fail, "115网盘Plus")
        self.assertEqual(caps, [102400, 350000])
        self.assertIsNone(sys.getprofile())
        self.assertEqual(json.loads(self.p._mteam_store.get_state(upload_limit.KEY)), {})

    def test_upload_concurrency_preserves_lower_and_manual_caps(self):
        caps, part, run = self.upload_fixture(81920)
        run(part)
        self.assertFalse(caps)
        caps, part, run = self.upload_fixture()
        def outer():
            part()
            run(part)
            self.assertEqual(caps, [102400])
        run(outer)
        self.assertEqual(caps, [102400, 0])
        run(lambda: (part(), caps.append(45000)))
        self.assertEqual(caps[-1], 45000)

    def test_restore_interrupted_limit_only_on_matching_downloader(self):
        from javorganizer import upload_limit
        caps, part, run = self.upload_fixture()
        caps.append(102400)
        self.p._mteam_store.set_state(upload_limit.KEY, json.dumps({"qb":dict(
            host=upload_limit._identity(self.qb), previous=0, mode="0")}))
        self.qb._port += 1
        upload_limit.recover(self.p)
        self.assertEqual(caps, [102400])
        self.qb._port -= 1
        upload_limit.recover(self.p)
        self.assertEqual(caps, [102400, 0])

    def test_dismiss_selected_issues_survives_reload(self):
        p = self.p
        w = p._watcher
        w.mark_processed("old", "/old", "", "skipped_no_meta")
        w.report("old", "/old", "no_meta")
        w.report("other", "/other", "verify")
        w.report("keep", "/keep", "number")
        rows = p.api_feed()["items"]
        self.assertNotIn("file_key", rows[0])
        self.assertFalse(p.api_maintenance("dismiss", ids=str(rows[0]["id"]))["success"])
        self.assertTrue(p.api_maintenance("dismiss", ids=",".join(str(r["id"]) for r in rows[1:]),
            stamps=",".join(r["stamp"] for r in rows[1:]))["success"])
        self.assertEqual([r["src"] for r in Cloud115Watcher(w.db_path).issues()], ["/keep"])
        self.assertTrue(w.is_processed("old"))
        self.qb.delete_torrents.assert_not_called()

    def test_issue_changed_or_busy(self):
        p = self.p
        p._watcher.report("u115:55", "/云下载/a.mp4", "network")
        row = p.api_feed()["items"][0]
        p._watcher.retry([row["id"]])
        self.assertFalse(self.remove_issue(row, False)["success"])
        row = p.api_feed()["items"][0]
        self.assertFalse(self.remove_issue(row)["success"])
        with p._scan_lock:
            self.assertFalse(self.remove_issue(row)["success"])
        self.assertEqual(p._watcher.issue_count(), 1)

    def test_delete_cloud_checks_ownership_and_identity(self):
        from javorganizer.cloud115 import PLUS
        p = self.p
        p._config.update(target_storage=PLUS)
        p._watcher.same_account = True
        p._detect_115_risk_cooldown = lambda: 0
        op = MagicMock()
        p._get_cloud_oper = MagicMock(return_value=op)
        src = "/云下载/demo.mp4"
        p._watcher.report("u115:50", src, "no_meta")
        row = p.api_feed()["items"][0]
        item = NS(path=src, type="file", name="demo.mp4", storage=PLUS, fileid="51")
        op.get_item_strict.return_value = item
        with patch("javorganizer.StorageChain"):
            self.assertFalse(self.remove_issue(row)["success"])
            item.fileid = "50"
            item.path = "/云下载/other.mp4"
            self.assertFalse(self.remove_issue(row)["success"])
            item.path = src
            item.type = "dir"
            self.assertFalse(self.remove_issue(row)["success"])
            item.type = "file"
            op.delete.assert_not_called()
            op.delete.return_value = False
            self.assertFalse(self.remove_issue(row)["success"])
            self.assertEqual(p._watcher.issue_count(), 1)
            op.delete.return_value = True
            self.assertTrue(self.remove_issue(row)["success"])
            op.delete.assert_called_with(item)
            self.assertFalse(p._watcher.issue_count())

    def test_local_issue_lifecycle_and_single_torrent(self):
        from javorganizer import issue_ops
        p = self.p
        src = self.watch / "TEST-101.mp4"
        src.write_bytes(b"clip")
        self.t.content_path = str(src)
        self.t.state = "stoppedUP"
        self.qb.get_files.return_value = [NS(name=src.name, progress=1, size=4)]
        def fail():
            issue_ops.record_local(p._watcher, src, {"success": False, "reason": "upload_failed"})
            return p.api_feed(state="review")["items"][0]
        issue_ops.report_timeout(p._watcher, src)
        row = p.api_feed(state="review")["items"][0]
        self.assertEqual(row["reason"], "qb_timeout")
        self.assertFalse(self.remove_issue(row)["success"])
        row = fail()
        self.assertEqual(p._watcher.issue_count(), 1)
        self.assertEqual(row["reason"], "qb_failed")
        issue_ops.record_local(p._watcher, src, {"success": True})
        self.assertFalse(p._watcher.issue_count())
        row = fail()
        extra = self.watch / "extra.srt"
        extra.write_bytes(b"s")
        self.qb.get_files.return_value.append(NS(name=extra.name, progress=1, size=1))
        self.assertFalse(self.remove_issue(row)["success"])
        self.qb.get_files.return_value.pop()
        p._rescue_inflight.add(str(src))
        self.assertFalse(self.remove_issue(row)["success"])
        p._rescue_inflight.clear()
        src.unlink()
        src.write_bytes(b"data")
        self.assertFalse(self.remove_issue(row)["success"])
        self.qb.delete_torrents.assert_not_called()
        row = fail()
        self.assertTrue(self.remove_issue(row)["success"])
        self.qb.delete_torrents.assert_called_once_with(delete_file=True, ids=[self.h])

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
            self.assertEqual(w.issues()[0]["retry_at"], -1)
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

    def test_cancel_paused_archive_and_stale_dialog(self):
        p = self.p
        mgr = p._batch_offline = BatchOfflineManager(self.root, lambda: {"quota_resume": True}, set, lambda: None)
        mgr.queue_path.write_text(json.dumps({"items": [1, 2, 3]}))
        state = mgr._load_state()
        state.update(status="paused", next_index=1, paused_reason="115 离线配额不足")
        mgr._save_state(state)
        old = mgr.get_status()["queue_id"]
        other = self.root / "other"
        other.write_text(json.dumps({"items": [4, 5, 6]}))
        other.replace(mgr.queue_path)
        self.assertFalse(p.api_cancel_offline(old)["success"])
        self.assertFalse(p.api_cancel_offline("")["success"])
        ident = mgr.get_status()["queue_id"]
        route = next(api for api in p.get_api() if api["path"] == "/cancel_offline")
        self.assertEqual((route["auth"], route["methods"]), ("bear", ["POST"]))
        with patch("javorganizer.batch_offline.requests.post") as post:
            self.assertTrue(p.api_cancel_offline(ident)["success"])
            self.assertEqual("idle", mgr.get_status()["status"])
            self.assertFalse(mgr.start()["success"])
            self.assertTrue(mgr.check_quota()["skipped"])
            post.assert_not_called()
        self.assertFalse(p.api_cancel_offline(ident)["success"])
        saved, = (self.root / "cancelled_offline").iterdir()
        self.assertEqual([4, 5, 6], json.loads((saved / mgr.queue_path.name).read_text())["items"])
        self.assertEqual(state, json.loads((saved / mgr.state_path.name).read_text()))

    def test_cancel_waits_for_last_checkpoint(self):
        import threading
        mgr = BatchOfflineManager(self.root, dict, set, lambda: None)
        mgr.queue_path.write_text(json.dumps({"items": [1, 2]}))
        stopped = threading.Event()
        release = threading.Event()
        def worker(stop, *args):
            stop.wait(3)
            stopped.set()
            release.wait(3)
            st = mgr._load_state()
            st.update(next_index=1, status="paused")
            mgr._save_state(st)
        with patch.object(mgr, "_worker_loop", side_effect=worker):
            ident = mgr.start()["status"]["queue_id"]
            self.assertTrue(mgr.cancel(ident)["pending"])
            self.assertTrue(stopped.wait(2))
            self.assertTrue(mgr.get_status()["cancelling"])
            self.assertFalse(mgr.start()["success"])
            release.set()
            for _ in range(150):
                if not mgr.state_path.exists() and not mgr.queue_path.exists():
                    break
                time.sleep(.02)
            self.assertEqual(0, mgr.get_status()["total_items"])
            state, = (self.root / "cancelled_offline").glob("*/batch_offline_state.json")
            self.assertEqual(1, json.loads(state.read_text())["next_index"])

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

    def test_console_pages_and_attachment_snapshots(self):
        import threading
        from javorganizer import console
        p = self.p
        self.assertEqual(("vue", "ui"), p.get_render_mode())
        for api in p.get_api():
            if api["path"] in ("/feed", "/overview", "/poster", "/check"):
                self.assertEqual("bear", api["auth"])
        for i in range(15):
            p._watcher.report(str(i), f"/TEST-{100+i}.mp4", "no_meta")
        p._watcher.report("review", "/conflict.mp4", "conflict")
        self.assertEqual(4, len(p.api_feed(page=2)["items"]))
        self.assertEqual(1, p.api_feed(state="review")["total"])
        self.assertEqual(1, p.api_feed(query="test-103")["total"])
        self.assertEqual(0, p.api_feed(query="%")["total"])
        v = self.video("TEST-101.mp4", receipt=False)
        p._add_history("本地整理","TEST-101","",str(v),str(v),[],"","成功",storage="local")
        result = maintenance.audit(p, threading.Lock(), "audit", [], 12, 0)
        console.remember(p, result)
        row = p.api_feed("history", state="missing")["items"][0]
        self.assertTrue(row["check"]["video"])
        self.assertFalse(row["check"]["poster"])
        self.assertEqual(1, p.api_feed("history", state="today")["total"])
        self.assertFalse(p.api_maintenance(action="poster", ids="1,2")["success"])
        self.assertFalse(p.api_maintenance(action="rescrape")["success"])

    def test_only_subtitles_and_refresh_backups(self):
        import threading
        p = self.p
        v = self.video("TEST-101.mp4", receipt=False)
        p._add_history("本地整理","TEST-101","",str(v),str(v),[],"","成功",storage="local")
        lock = threading.Lock()
        p._scrape_and_translate = MagicMock(return_value=JavMetadata(number="TEST-101", title="样例", source="jav321"))
        def sub(out_dir, stem, **kw):
            f = out_dir / (stem + ".zh.srt")
            f.write_text("test")
            return NS(local_path=f)
        p._sub_finder = MagicMock()
        p._sub_finder.find_and_prepare.side_effect = sub
        def audit(action):
            return maintenance.audit(p, lock, action, [1], 1, 0)["items"][0]
        self.assertEqual(["TEST-101.zh.srt"], audit("subtitle")["written"])
        self.assertFalse(v.with_suffix(".nfo").exists())
        self.assertEqual([], audit("subtitle")["written"])
        v.with_suffix(".nfo").write_text("old")
        self.assertEqual(["TEST-101.nfo"], audit("rescrape")["written"])
        self.assertEqual("old", next(self.library.glob("*.nfo.*.bak")).read_text())
        p._scrape_and_translate.assert_called_with(unittest.mock.ANY, force_refresh=True)
        def art(tmp, stem, *args, **kwargs):
            poster = tmp / (stem+"-poster.jpg")
            poster.write_bytes(b"new")
            return {"poster": poster}
        poster = self.library / "TEST-101-poster.jpg"
        poster.write_bytes(b"original")
        p._scraper.scrape = MagicMock(return_value=p._scrape_and_translate.return_value)
        with patch("javorganizer.maintenance.generate_artwork_files", side_effect=art):
            self.assertEqual([poster.name], audit("poster")["written"])
        self.assertEqual(b"original", next(self.library.glob("*.jpg.*.bak")).read_bytes())
        self.assertEqual(b"new", poster.read_bytes())
        self.assertEqual(b"data", v.read_bytes())

    def test_poster_limited_to_recorded_sibling(self):
        from PIL import Image
        import io
        p = self.p
        v = self.video("TEST-101.mp4", receipt=False)
        p._add_history("本地整理","TEST-101","",str(v),str(v),[],"","成功",storage="local")
        other = self.root / "other.jpg"
        Image.new("RGB",(900,1350)).save(other)
        poster = self.library / "TEST-101-poster.jpg"
        poster.symlink_to(other)
        self.assertEqual(204, p.api_poster(1).status_code)
        poster.unlink()
        other.rename(poster)
        self.assertEqual(204, p.api_poster(99).status_code)
        self.assertEqual((320,480), Image.open(io.BytesIO(p.api_poster(1).body)).size)

    def test_probe_is_bounded_and_read_only(self):
        self.assertIn("连接正常", self.p.api_check("qb")["result"])
        self.qb.delete_torrents.assert_not_called()
        with patch("javorganizer.console.requests.get") as get:
            self.assertIn("未启用", self.p.api_check("https://invalid.example")["result"])
            get.assert_not_called()
            get.return_value.__enter__.return_value.status_code = 200
            self.assertIn("HTTP 200", self.p.api_check("jav321")["result"])
            self.assertFalse(get.call_args.kwargs["allow_redirects"])

    def test_upgrade_migrates_no_meta_once(self):
        w = self.p._watcher
        w.mark_processed("test-key", "/x", "", "skipped_no_meta")
        w = Cloud115Watcher(w.db_path)
        self.assertEqual(w.issue_count(), 1)
        w = Cloud115Watcher(w.db_path)
        self.assertEqual(w.issue_count(), 1)
        w.mark_processed("test-key", "/x", "/out", "done")
        self.assertFalse(Cloud115Watcher(w.db_path).issues())

    def test_network_retries_end_after_three_attempts(self):
        w = self.p._watcher
        for now, due in [(100, 400), (400, 1000), (1000, -1)]:
            with patch("time.time", return_value=now):
                self.assertFalse(w.is_processed("net"))
                w.report("net", "/mock", "network")
                self.assertEqual(w.issues()[0]["retry_at"], due)
                self.assertTrue(w.is_processed("net"))
            w = Cloud115Watcher(w.db_path)
        with patch("time.time", return_value=10**10):
            self.assertTrue(w.is_processed("net"))
            self.assertEqual(w.issues()[0]["attempts"], 3)
            self.assertEqual(w.acknowledge([w.issues()[0]["id"]]), 0)

    def test_legacy_retries_and_manual_override(self):
        import sqlite3
        w = self.p._watcher
        with sqlite3.connect(w.db_path) as conn:
            conn.executemany("INSERT INTO issues(file_key,reason,attempts,retry_at) VALUES (?,?,?,?)", [
                ("empty", "no_meta", 1, 20), ("manual", "no_meta", 1, 0),
                ("done", "network", 3, 50), ("pending", "network", 2, 60),
            ])
        w = Cloud115Watcher(w.db_path)
        self.assertEqual({r["file_key"]: r["retry_at"] for r in w.issues()},
                         {"empty": -1, "manual": 0, "done": -1, "pending": 60})
        self.assertFalse(w.is_processed("manual"))
        w.report("manual", "/mock", "network")
        self.assertTrue(Cloud115Watcher(w.db_path).is_processed("manual"))
        self.assertEqual(w.count_new(["empty", "manual", "pending", "first"]), 1)

    def test_only_new_candidates_notify(self):
        p = self.p
        p._config.update(target_storage="u115")
        old = NS(path="/mock/TEST-101.mp4", name="TEST-101.mp4", fileid="101")
        new = NS(path="/mock/TEST-102.mp4", name="TEST-102.mp4", fileid="102")
        p._get_cloud_oper = lambda sc: MagicMock()
        p._resolve_115_cookie = lambda: ""
        p._prepare_cloud115_candidate = lambda v, *args: (parse_file(v.name), None, None, None)
        p._watcher.report("u115:101", old.path, "network")
        p._watcher.retry([p._watcher.issues()[0]["id"]])
        p._watcher.scan_watch_dirs = MagicMock(return_value=[(old, [], None)])
        with patch("javorganizer.StorageChain"):
            p.run_cloud115_watch(True)
            p._send_plugin_notify.assert_not_called()
            p._watcher.retry([p._watcher.issues()[0]["id"]])
            p._watcher.scan_watch_dirs.return_value.append((new, [], None))
            p.run_cloud115_watch(True)
        p._send_plugin_notify.assert_called_once()
        self.assertIn("新增待整理影片：1 部", p._send_plugin_notify.call_args.args[1])
        self.assertTrue(all(r["retry_at"] == -1 for r in p._watcher.issues()))

    def test_empty_search_is_not_an_http_failure(self):
        eng = self.p._scraper
        with patch("javorganizer.scrapers.engine.jav321.scrape", return_value=None):
            eng.scrape(parse_file("TEST-101.mp4"), force_refresh=True)
            self.assertEqual(eng.health()["jav321"]["errors"], 0)
        eng.client._local.failure = False
        eng.client.track_status(NS(status_code=404))
        self.assertFalse(eng.client._local.failure)
        eng.client.track_status(NS(status_code=429))
        self.assertTrue(eng.client._local.failure)


class SubtitleSelection230(unittest.TestCase):
    @staticmethod
    def sample(count, line):
        def stamp(t):
            return f"{t//3600:02d}:{t//60%60:02d}:{t%60:02d},000"
        return "".join(f"{i}\n{stamp(t)} --> {stamp(t+2)}\n{line.format(i)}\n\n"
                       for i in range(1, count+1) for t in [7180*i//count])

    def test_stuck_transcript_rejected_with_exact_id(self):
        from javorganizer import subtitles as s
        bad = self.sample(40, "你好你好")
        good = self.sample(900, "请把第{}页的内容读给我听。")
        self.assertFalse(s._extract_sub_metrics(bad)["is_valid"])
        def get(url, **kwargs):
            if "oracle" in url:
                return NS(status_code=200, json=lambda: {"data": [
                    dict(url="bad", name="TEST-001.chs.srt", score=2),
                    dict(url="good", name="TEST-001.chs.srt", score=1)]})
            return NS(status_code=200, content=(good if url=="good" else bad).encode())
        with tempfile.TemporaryDirectory() as td, patch.object(s.requests, "get", side_effect=get):
            f=s.SubtitleFinder(use_mp_proxy=False, enable_subtitlecat=False)
            r=f.find_and_prepare(parse_file("TEST-001.mp4"), Path(td), "TEST-001",
                                 expected_duration_sec=7200, cid_provider=lambda:"A"*40)
            self.assertEqual(r.source, "thunder_cid")
            self.assertEqual(Path(r.local_path).read_text(), good)

    def test_lower_scoring_source_cannot_overwrite_winner(self):
        from javorganizer import subtitles as s
        f = s.SubtitleFinder(use_mp_proxy=False)
        good = self.sample(900, "请把第{}页的内容读给我听。")
        other = self.sample(40, "候选台词第{}条")
        def first(video, out_dir, **kw):
            return 62, f._save_subtitle(out_dir, "TEST-001", good, ".srt", "chs", "thunder")
        def last(out_dir, **kw):
            return 52, f._save_subtitle(out_dir, "TEST-001", other, ".srt", "chs", "subtitlecat")
        with tempfile.TemporaryDirectory() as td, patch.object(f, "_from_thunder", first), patch.object(f, "_from_subtitlecat", last):
            r = f.find_and_prepare(parse_file("TEST-001.mp4"), Path(td), "TEST-001", expected_duration_sec=7200)
            self.assertEqual(r.source, "thunder")
            self.assertEqual(Path(r.local_path).read_text(), good)
            self.assertEqual(len(list(Path(td).iterdir())), 1)

    def test_range_matches_local_and_refuses_full_file(self):
        import io
        from javorganizer import subtitles as s
        data = bytes(range(251)) * 2000
        def get(url, headers, **kw):
            a,b = map(int,headers["Range"].split("=")[1].split("-"))
            r = MagicMock()
            r.__enter__.return_value = NS(status_code=206, headers={"Content-Range": f"bytes {a}-{b}/{len(data)}"},
                                          raw=io.BytesIO(data[a:b+1]))
            return r
        url = lambda: ("https://test.invalid/stream", {})
        with tempfile.TemporaryDirectory() as td, patch.object(s, "_cid_next", 0), patch.object(s.time, "sleep"):
            p = Path(td)/"test.mp4"
            p.write_bytes(data)
            with patch.object(s.requests.Session, "get", side_effect=get) as g:
                self.assertEqual(s.stream_cid(len(data), url), s.compute_xunlei_cid(p))
                self.assertEqual(g.call_count, 3)
            with patch.object(s.requests.Session, "get") as req:
                r = req.return_value.__enter__.return_value
                r.status_code = 200
                self.assertFalse(s.stream_cid(len(data), url))
                r.raw.read.assert_not_called()
                r.status_code = 206
                r.headers = {"Content-Range":"bytes 0-20479/12345"}
                self.assertFalse(s.stream_cid(len(data), url))
                r.raw.read.assert_not_called()

    def test_mac_binding_retry_and_no_transport_fallback(self):
        from javorganizer import translator as t
        with tempfile.TemporaryDirectory() as td:
            cfg=Path(td)/"worker.url"
            cfg.write_text("http://192.168.1.2:8081")
            self.assertFalse(t.mac_endpoint(cfg, "http://192.168.1.3:8080"))
            tr=t.Translator(provider="sakura", base_url="http://192.168.1.2:8080", worker_binding=cfg)
            with patch.object(t.requests, "Session") as create, patch.object(t.time, "sleep"), patch.object(
                    Path, "is_file", return_value=True), patch.object(Path,"read_text", return_value="a"*64), patch.object(
                    tr, "_translate_google") as google:
                send=create.return_value.post
                send.side_effect=[NS(status_code=503),NS(status_code=200,json=lambda:{"choices":[{"message":{"content":"晴天"}}]})]
                self.assertEqual(tr.translate_text("晴れ"),"晴天")
                self.assertFalse(send.call_args.kwargs["allow_redirects"])
                send.side_effect=[NS(status_code=503)] * 3
                with self.assertRaises(t.SakuraUnavailable):
                    tr.translate_text("晴れ")
                google.assert_not_called()
