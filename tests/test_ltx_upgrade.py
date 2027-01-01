"""Isolated upgrade, disk guard, and cut matching tests."""
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
import tempfile

from javorganizer import JavOrganizer, upgrades, guard
from javorganizer.mteam import MTeamStore, MTeamRateLimitError


class UpgradeTest(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.p = p = JavOrganizer()
        p._enabled = True
        p._config = dict(target_storage="u115", watch_local_dirs=str(self.root), mteam_enabled=True,
                         mteam_replace_ltx=True, routing_rules=f"cracked => {self.root}/ltx",
                         mteam_min_free_gb=100)
        p._history_db = self.root/"history.db"
        p._init_history_db()
        p._mteam_store = MTeamStore(self.root/"mt.db")
        p._get_mteam_site_config = Mock(return_value=("test", "invalid", False))
        self.qb = Mock()
        self.qb.get_torrents.return_value = ([], False)
        self.qb.add_torrent.return_value = (True, ["a"*40])
        p._get_qb_services = Mock(return_value=[("qb", self.qb)])
        self.row = dict(id="123", name="TEST-101 LTX", status=dict(discount="FREE", seeders=5),
                        size=6 * guard.GIB)
        self.sub = self.root / "LTX字幕" / "TEST-101"
        self.sub.mkdir(parents=True)
        self.p._mteam_store.record_pushed("123", "TEST-101", status="done")

    def batch(self, rows, free=118, dry=True):
        with patch("shutil.disk_usage", return_value=NS(free=free*guard.GIB)), \
                patch("javorganizer.MTeamClient.search_adult", return_value=(rows, 1)), \
                patch("javorganizer.MTeamClient.fetch_torrent_bytes", return_value=b"test"), \
                patch("time.sleep"):
            return self.p.run_mteam_batch(dry_run=dry)

    def test_preview_ignores_old_done_but_does_not_write(self):
        before = self.p._mteam_store.db_path.read_bytes()
        result = self.batch([self.row, self.row])
        self.assertEqual(result["upgrade"], 1)
        self.assertEqual(result["items"][0]["destination"], str(self.sub.parent))
        self.assertEqual(result["skipped"]["dup"], 1)
        self.assertEqual(self.p._mteam_store.db_path.read_bytes(), before)
        self.qb.add_torrent.assert_not_called()

    def test_reservation_and_per_torrent_debit(self):
        self.qb.get_torrents.return_value = ([NS(name="other", hash="b"*40, progress=.4,
                                                  amount_left=10*guard.GIB, tags="")], False)
        second = dict(self.row, id="124", name="TEST-102 LTX")
        result = self.batch([self.row, second], free=119, dry=False)
        self.assertEqual(result["pushed"], 1)
        self.assertEqual(result["skipped"]["space"], 1)
        self.assertIn(".jo-ltx/123/", self.qb.add_torrent.call_args.kwargs["download_dir"])
        self.assertEqual(self.batch([self.row])["skipped"]["handled"], 1)
        self.assertEqual(upgrades.ledger(self.p._mteam_store)["TEST-101"]["phase"], "submitted")

    def test_bad_queue_blocks(self):
        self.qb.get_torrents.return_value = ([], True)
        self.assertFalse(self.batch([self.row], dry=False)["success"])
        self.qb.add_torrent.assert_not_called()

    def test_custom_scope(self):
        self.p._config["mteam_ltx_dirs"] = "LTX字幕 => Custom"
        self.assertEqual(self.batch([self.row])["items"][0]["destination"],str(self.root/"Custom"))
        self.p._config["mteam_ltx_dirs"] = "other => Custom"
        self.assertEqual(self.batch([self.row])["upgrade"], 0)
        for bad in ("", "x =>", "../up => dest", "old => old/new", "old => x\nold => y"):
            self.p._config["mteam_ltx_dirs"] = bad
            with self.assertRaises(upgrades.Review):
                upgrades.rules(self.p)

    def test_active_not_replaced(self):
        self.p._mteam_store.record_pushed("11", "TEST-101", status="pushed")
        self.assertEqual(self.batch([self.row])["upgrade"], 0)

    def test_rate_limited_preview_keeps_cursor(self):
        with patch("shutil.disk_usage", return_value=NS(free=120*guard.GIB)), \
                patch("javorganizer.MTeamClient.search_adult", side_effect=MTeamRateLimitError("limit")):
            self.assertTrue(self.p.run_mteam_batch(dry_run=True)["rate_limited"])
        self.assertEqual(self.p._mteam_store.get_state("cooldown"), "")

    def test_guard_only_stops_owned_active(self):
        self.p._mteam_store.set_state("owner:qb:"+"a"*40, "TEST-101")
        rows = [NS(progress=.1, amount_left=8*guard.GIB, hash=h*40, tags="JavOrganizer", state=state)
                for h, state in [("a","downloading"),("b","downloading"),("c","stoppedDL")]]
        self.qb.get_torrents.return_value = (rows, False)
        with patch("shutil.disk_usage", return_value=NS(free=115*guard.GIB)):
            self.p.check_queue()
        self.qb.stop_torrents.assert_called_once_with(ids=["a"*40])
        self.qb.delete_torrents.assert_not_called()

    def test_inconsistent_cuts_never_change_sub(self):
        srt=self.root/"test.srt"
        text="".join(f"{i}\n00:00:{i:02},000 --> 00:00:{i:02},750\nline\n\n" for i in range(1,40))
        srt.write_text(text)
        with patch.object(upgrades.subtitles, "_extract_audio_speech_envelope",return_value=[0]*900), \
                patch.object(upgrades.subtitles, "_estimate_offset_sec", side_effect=[(2,5),(2,5),(7,5)]):
            with self.assertRaises(upgrades.Review):
                upgrades.aligned([srt], self.root/"test.mp4")
        self.assertEqual(srt.read_text(),text)

    def test_wrong_emby_source_or_missing_subtitle(self):
        self.p._get_emby_credentials = Mock(return_value=("http://example.invalid","test"))
        target = self.root/"TEST-101-LTX.mp4"
        data = dict(Path=str(target.with_suffix(".strm")), MediaSources=[dict(Path="?pc=wrong")])
        with patch("requests.get") as get:
            get.return_value.json.return_value = {"Items":[data]}
            self.assertFalse(upgrades.emby(self.p,target,"ok",[]))
            data["MediaSources"][0]["Path"] = "?pc=ok"
            self.assertFalse(upgrades.emby(self.p,target,"ok",["a.srt"]))
            self.assertTrue(upgrades.emby(self.p,target,"ok",[]))

    def test_two_phase_transfer_and_archive(self):
        p = self.p
        p._config.update(qb_auto_delete_enabled=False, emby_refresh_enabled=False)
        source = self.root/"TEST-101.mp4"
        source.write_bytes(b"film")
        old = self.sub/"TEST-101.strm"
        old.write_text("?pc=old")
        srt = self.sub/"TEST-101.chs.srt"
        srt.write_text("kept")
        op, chain = Mock(), Mock()
        old_folder = NS(type="dir", fileid="old")
        new_folder = NS(type="dir", fileid="new")
        old_items = [NS(type="file",fileid="one",name="TEST-101.mp4",pickcode="old",size=12),
                     NS(type="file",fileid="two",name=srt.name,size=4)]
        target = self.sub.parent/"TEST-101-MT240"/"TEST-101-LTX.mp4"
        item = NS(name=target.name,fileid="newfile",size=4,pickcode="new",path=str(target))
        items = []
        lookup = {self.sub:old_folder}
        op.get_item_strict.side_effect = lambda path: lookup.get(path)
        chain.list_files.side_effect = lambda f,recursion: old_items if f==old_folder else list(items)
        def upload(folder,path,name):
            remote = item if path==source else NS(name=name, size=path.stat().st_size)
            lookup[target.parent/name] = remote
            items.append(remote)
            return remote
        def download(remote,path):
            tmp = path/remote.name
            tmp.write_text("kept")
            return tmp
        chain.upload_file.side_effect = upload
        chain.download_file.side_effect = download
        def post(*args,**kw):
            target.parent.mkdir()
            lookup[target.parent]=new_folder
            target.with_suffix(".strm").write_text("?pc=new")
            for ext in [".nfo","-thumb.jpg","-poster.jpg",".chs.srt"]:
                path=target.with_name(target.stem+ext)
                path.write_text("kept")
                if ext!=".chs.srt":
                    items.append(NS(name=path.name,size=4))
        p._post_process_item=post
        p._ensure_cloud_folder=Mock(return_value=new_folder)
        p._scrape_and_translate=Mock(return_value=NS(source="online"))
        def move(folder,dst,name):
            lookup[dst/name]=folder
            return True
        op.move.side_effect=move
        row=dict(number="TEST-101",old=[str(self.sub)],destination=str(self.sub.parent),tid="123")
        with patch.object(upgrades,"aligned") as align:
            upgrades.stage(p,chain,op,row,source,upgrades.rules(p))
            self.assertEqual(align.call_args.args[1],source)
        self.assertEqual(row["phase"],"verify")
        with patch.object(upgrades,"emby",return_value=False):
            self.assertFalse(upgrades.finish(p,chain,op,row,source))
        op.move.assert_not_called()
        self.assertEqual(srt.read_text(),"kept")
        with patch.object(upgrades,"emby",return_value=True):
            self.assertTrue(upgrades.finish(p,chain,op,row,source))
        self.assertEqual(row["phase"],"done")
        self.assertEqual((Path(row["rollback"][0][2])/srt.name).read_text(),"kept")
        self.assertTrue(source.exists())
