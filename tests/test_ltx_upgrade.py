"""Isolated upgrade, disk guard, and cut matching tests."""
import json
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
import tempfile

from javorganizer import JavOrganizer, upgrades, guard
from javorganizer.mteam import MTeamStore, MTeamRateLimitError, torrent_hashes


class UpgradeTest(TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.p = p = JavOrganizer()
        p._enabled = True
        p._config = dict(target_storage="u115", watch_local_dirs=str(self.root), mteam_enabled=True,
                         dest_on_exists="verified_replace", routing_rules=f"cracked => {self.root}/ltx",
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
        self.p._mteam_store.record_pushed("122", "TEST-101", status="done")

    def batch(self, rows, free=118, dry=True):
        with patch("shutil.disk_usage", return_value=NS(free=free*guard.GIB)), \
                patch("javorganizer.MTeamClient.search_adult", return_value=(rows, 1)), \
                patch("javorganizer.MTeamClient.fetch_torrent_bytes", return_value=b"d4:infod6:pieces20:01234567890123456789ee"), \
                patch("time.sleep"):
            return self.p.run_mteam_batch(dry_run=dry)

    def test_preview_accepts_different_torrent_but_does_not_write(self):
        before = self.p._mteam_store.db_path.read_bytes()
        result = self.batch([self.row, self.row])
        self.assertEqual(result["upgrade"], 1)
        self.assertEqual(result["items"][0]["destination"], str(self.sub.parent))
        self.assertEqual(result["skipped"]["dup"], 1)
        self.assertEqual(self.p._mteam_store.db_path.read_bytes(), before)
        self.qb.add_torrent.assert_not_called()

    def test_completed_torrent_never_resubmitted(self):
        same = dict(self.row, id="122")
        for dry in (True, False):
            self.assertEqual(self.batch([same], dry=dry)["skipped"]["dup"], 1)
        self.qb.add_torrent.assert_not_called()

    def test_torrent_hash_matches_original_encoded_info(self):
        import hashlib
        info = b"d6:pieces20:01234567890123456789e"
        expected = {hashlib.sha1(info).hexdigest()}
        self.assertEqual(torrent_hashes(b"d8:announce3:url4:info"+info+b"e"), expected)
        self.assertEqual(torrent_hashes(b"d4:info"+info+b"e"), expected)
        v2 = b"d12:meta versioni2ee"
        full = hashlib.sha256(v2).hexdigest()
        self.assertEqual(torrent_hashes(b"d4:info"+v2+b"e"), {full,full[:40]})
        for bad in (b"", b"de", b"d4:info", b"d4:infode4:infodee", b"d4:infod6:pieces50:abee"):
            self.assertFalse(torrent_hashes(bad))

    def test_different_torrent_id_same_payload_blocked(self):
        h, = torrent_hashes(b"d4:infod6:pieces20:01234567890123456789ee")
        store = self.p._mteam_store
        store.enqueue_cleanup("TEST-101", str(self.root/"old.mp4"), 5, h, "qb")
        store.mark_cleanup(store.list_pending_cleanups()[0]["id"], "deleted")
        self.assertEqual(self.batch([self.row],dry=False)["skipped"]["dup"], 1)
        self.qb.add_torrent.assert_not_called()
        self.assertFalse(upgrades.ledger(store))

    def test_duplicate_stopped_before_staging(self):
        h = "a"*40
        store = self.p._mteam_store
        store.enqueue_cleanup("TEST-101", str(self.root/"first.mp4"), 5, h, "qb")
        store.mark_cleanup(store.list_pending_cleanups()[0]["id"], "deleted")
        self.qb.get_torrents.return_value = ([NS(hash=h, tags="JO-Upgrade-121",state="stoppedUP")],False)
        row = dict(phase="submitted", downloader="qb", number="TEST-101",tid="121")
        self.assertIsNone(upgrades.mteam_video(self.p, row))
        self.assertEqual(row["phase"], "duplicate")
        self.qb.delete_torrents.assert_not_called()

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
        p._config.update(replace_delete_verified=False, qb_auto_delete_enabled=False, emby_refresh_enabled=False)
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

    def test_global_off_and_legacy_flag_do_not_expand_scope(self):
        p = self.p
        p._config.update(mteam_enabled=False, mteam_replace_ltx=True, dest_on_exists="skip")
        self.assertNotIn("JavOrganizerLtx", [s["id"] for s in p.get_service()])
        self.assertIsNone(upgrades.accept(p, None, None, None, None))
        p._config.update(dest_on_exists="verified_replace", manual_rescrape_on_exists="skip")
        self.assertIn("JavOrganizerLtx", [s["id"] for s in p.get_service()])
        self.assertEqual(p._config["manual_rescrape_on_exists"], "skip")
        p._config.update(dest_replace_dirs="LTX字幕 => Custom", mteam_ltx_dirs="other => other")
        self.assertEqual(upgrades.rules(p)[self.sub.parent], self.root/"Custom")

    def test_non_ltx_batch_and_no_invented_tag(self):
        result = self.batch([dict(self.row, name="TEST-101")], dry=False)
        self.assertEqual(result["pushed"], 1)
        self.assertNotIn("LTX", self.qb.add_torrent.call_args.kwargs["tag"])
        self.assertFalse(upgrades.ledger(self.p._mteam_store)["TEST-101"]["is_ltx"])

    def test_event_scope(self):
        p = self.p
        p._start_local_transfer = Mock()
        for num, expected in [("TEST-101", True), ("TEST-202", False)]:
            item = NS(path=str(self.root/(num+".mp4")), storage="local")
            ed = NS(fileitem=item, cancel=False)
            p.handle_verified_transfer(NS(event_data=ed))
            self.assertEqual(ed.cancel, expected)
        p._start_local_transfer.assert_called_once_with(self.root/"TEST-101.mp4", replacement_only=True)

    def local_example(self):
        p = self.p
        p._config.update(target_storage="local", mteam_enabled=False, qb_auto_delete_enabled=False)
        src = self.root / "TEST-101.mp4"
        src.write_bytes(b"new")
        p._is_file_settled = Mock(return_value=True)
        (self.sub/src.name).write_bytes(b"old")
        (self.sub/"TEST-101.chs.srt").write_bytes(b"subtitle")
        p._scrape_and_translate = Mock(return_value=NS(source="online"))
        def post(kind, parsed, video, item, folder, **kwargs):
            self.assertEqual(kind, "验证替换")
            self.assertNotIn("LTX", item.name)
            for ext in [".nfo","-thumb.jpg","-poster.jpg"]:
                Path(item.path).with_name(Path(item.path).stem+ext).write_text("data")
        p._post_process_item = post
        p._add_history("本地整理", "TEST-101", "", "old", str(self.sub/src.name), [], "", "成功", "", "local")
        return src

    def test_cleanup_default_and_explicit_opt_out(self):
        from javorganizer import replacement_files as rf
        self.assertTrue(rf.delete_verified(self.p))
        for value in (False, None, "false", "true", 1):
            self.p._config["replace_delete_verified"] = value
            self.assertFalse(rf.delete_verified(self.p))

    def test_cleanup_opt_out_during_verification(self):
        src = self.local_example()
        with patch.object(upgrades, "aligned"):
            self.p._direct_transfer_local_file(src)
        self.p._config["replace_delete_verified"] = False
        with patch.object(upgrades, "emby", return_value=True):
            self.p.run_ltx()
        self.assertEqual(upgrades.ledger(self.p._mteam_store)["TEST-101"]["phase"], "review")
        self.assertEqual((self.sub/src.name).read_bytes(), b"old")

    def test_disappearing_new_video_keeps_old(self):
        src = self.local_example()
        with patch.object(upgrades, "aligned"):
            result = self.p._direct_transfer_local_file(src)
        def disappear(*args):
            Path(result["dest"]).unlink()
            return True
        with patch.object(upgrades, "emby", side_effect=disappear):
            self.p.run_ltx()
        self.assertEqual((self.sub/src.name).read_bytes(), b"old")

    def test_cleanup_local_verified_only(self):
        p = self.p
        src = self.local_example()
        with patch.object(upgrades,"aligned"):
            result = p._direct_transfer_local_file(src)
        with patch.object(upgrades,"emby",return_value=False):
            p.run_ltx()
        self.assertTrue((self.sub/src.name).exists())
        with patch.object(upgrades,"emby",return_value=True):
            p.run_ltx()
        row = upgrades.ledger(p._mteam_store)["TEST-101"]
        self.assertEqual(row["phase"],"done",row.get("reason"))
        self.assertTrue(row["removed"])
        self.assertFalse(self.sub.exists())
        self.assertFalse(any(self.sub.parent.glob(".*rollback*")))
        self.assertTrue(src.exists())
        self.assertEqual(Path(result["dest"]).read_bytes(),b"new")

    def test_cleanup_rejects_unexpected_files(self):
        p = self.p
        p._config["replace_delete_verified"] = True
        src = self.local_example()
        unknown = self.sub/"personal.txt"
        unknown.write_text("keep")
        with patch.object(upgrades,"aligned"),patch.object(upgrades,"emby",return_value=True):
            p._direct_transfer_local_file(src)
            p.run_ltx()
        self.assertEqual(upgrades.ledger(p._mteam_store)["TEST-101"]["phase"],"review")
        self.assertEqual(unknown.read_text(),"keep")
        self.assertTrue((self.sub/src.name).exists())

    def test_cleanup_rejects_nested_symlink(self):
        from javorganizer import replacement_files as rf
        extra = self.sub/"extrafanart"
        extra.mkdir()
        victim = self.root/"unrelated"
        victim.write_text("keep")
        (extra/"fanart1.jpg").symlink_to(victim)
        with self.assertRaises(upgrades.Review):
            rf.local_files(self.sub,Path("TEST-101.mp4"),True)
        self.assertEqual(victim.read_text(),"keep")

    def test_reuse_images_and_refresh_changed_nfo(self):
        from PIL import Image
        from javorganizer import replacement_files as rf
        from javorganizer.models import JavMetadata
        from javorganizer.nfo import write_nfo
        stem = "TEST-101-LTX"
        parsed = upgrades.parse_file(stem+".mp4")
        meta = JavMetadata(number=parsed.number,title="Old",source="jav321")
        write_nfo(self.sub,stem,meta,parsed)
        for ext in rf.ART:
            Image.new("RGB",(120,120)).save(self.sub/(stem+ext))
        work = self.root/"tmp"
        work.mkdir()
        files, old = rf.reuse(self.sub,work,stem,parsed,parsed.watermark_badges,self.p)
        self.assertEqual(len(files),3)
        self.assertEqual(rf.nfo_file(old,work,stem,meta,parsed).read_bytes(),old.read_bytes())
        meta.title = "New"
        self.assertIn("New",rf.nfo_file(old,work,stem,meta,parsed).read_text())
        parsed.has_chinese_sub = True
        images, _ = rf.reuse(self.sub,work,stem,parsed,parsed.watermark_badges,self.p)
        self.assertEqual(set(images),{stem+"-fanart.jpg"})

    def test_same_path_switch_waits_for_emby_and_retains_matching_images(self):
        p = self.p
        p._config.update(replace_delete_verified=True, qb_auto_delete_enabled=False)
        p._refresh_emby=Mock()
        p._ensure_cloud_folder=Mock(return_value=True)
        source = self.root/"src.mp4"
        source.write_bytes(b"new")
        old = self.sub
        stage = old.parent/"TEST-101-JO123"
        stage.mkdir()
        name="TEST-101.mp4"
        target=stage/name
        old_video=NS(name=name, type="file",size=9,fileid="11",pickcode="old")
        new_video=NS(name=name, type="file",size=3,fileid="22",pickcode="new")
        old_dir=NS(fileid="1",type="dir")
        new_dir=NS(fileid="2",type="dir")
        folders={old:old_dir,stage:new_dir}
        objects={old/name:old_video,stage/name:new_video}
        assets=[]
        for folder, pc in [(old,"old"),(stage,"new")]:
            (folder/"TEST-101.strm").write_text("?pc="+pc)
            for ext in [".nfo","-thumb.jpg","-poster.jpg"]:
                (folder/("TEST-101"+ext)).write_text("keep")
        for i,ext in enumerate([".nfo","-thumb.jpg","-poster.jpg"]):
            assets.append(NS(name="TEST-101"+ext, type="file",size=4,fileid=str(i+33)))
        inode=(old/"TEST-101-poster.jpg").stat().st_ino
        op,chain=Mock(),Mock()
        op.get_item_strict.side_effect=lambda path: folders.get(path) or objects.get(path)
        chain.list_files.side_effect=lambda f,recursion: [old_video if f==old_dir else new_video]+assets
        def move(folder,parent,leaf):
            folders[parent/leaf]=folders.pop(old)
            objects[parent/leaf/name]=objects.pop(old/name)
            return True
        def rename(folder,leaf):
            folders[old]=folders.pop(stage)
            objects[old/name]=objects.pop(stage/name)
            return True
        def delete(folder):
            self.assertEqual(folder,old_dir)
            folders.pop(upgrades.ARCHIVE/"123"/"0"/old.name)
            return True
        op.move.side_effect=move
        op.rename.side_effect=rename
        op.delete.side_effect=delete
        proof=upgrades.snapshot(chain,op,old,"TEST-101")[1]
        row=dict(phase="verify",remove_old=True,storage="u115",number="TEST-101",old=[str(old)],
                 source=str(source),stat=p._source_stat(source),target=str(target),destination=str(stage.parent),
                 tid="123",code="new",fileid="22",size=3,proofs={str(old):proof},badges=[],subs=[],digests={})
        with patch.object(upgrades,"emby",side_effect=[True,False,True]):
            self.assertFalse(upgrades.finish(p,chain,op,row,source))
            self.assertEqual(row["phase"],"switching")
            self.assertEqual((old/"TEST-101.strm").read_text(),"?pc=new")
            self.assertEqual(inode,(old/"TEST-101-poster.jpg").stat().st_ino)
            self.assertFalse(upgrades.finish(p,chain,op,row,source))
            op.delete.assert_not_called()
            self.assertTrue(upgrades.finish(p,chain,op,row,source))
        self.assertFalse(stage.exists())
        self.assertTrue((old/"TEST-101.strm").exists())
        op.delete.assert_called_once_with(old_dir)
        self.assertEqual(row["target"],str(old/name))

    def test_local_no_mteam_archive_and_repeated_source(self):
        p = self.p
        p._config["replace_delete_verified"] = False
        src = self.local_example()
        self.assertNotIn("TEST-101", p._auto_skip_numbers())
        with patch.object(upgrades, "aligned") as align:
            result = p._direct_transfer_local_file(src)
            self.assertTrue(result["success"], result)
            self.assertEqual(align.call_args.args[1], src)
        self.assertTrue(self.sub.is_dir())
        target = Path(result["dest"])
        self.assertEqual(target.read_bytes(), b"new")
        self.assertEqual(target.parent.parent, self.sub.parent)
        with patch.object(upgrades, "emby", return_value=True):
            p.run_ltx()
        row = upgrades.ledger(p._mteam_store)["TEST-101"]
        self.assertEqual(row["phase"], "done", row.get("reason"))
        self.assertEqual((Path(row["rollback"][0][1])/src.name).read_bytes(), b"old")
        self.assertTrue(src.exists())
        self.assertEqual(p._direct_transfer_local_file(src)["reason"], "already_verified")
        src.rename(src.with_name("kept.mp4"))
        src.write_bytes(b"next")
        with patch.object(upgrades, "aligned"), patch.object(upgrades, "emby", return_value=True):
            self.assertTrue(p._direct_transfer_local_file(src)["success"])
            p.run_ltx()
        self.assertEqual(len(upgrades.ledger(p._mteam_store, history=True)),2)
        self.assertEqual(upgrades.ledger(p._mteam_store)["TEST-101"]["phase"],"done")

    def test_changed_old_subtitle_blocks_archive(self):
        src = self.local_example()
        with patch.object(upgrades, "aligned"), patch.object(upgrades, "emby", return_value=True):
            self.p._direct_transfer_local_file(src)
            (self.sub/"TEST-101.chs.srt").write_text("updated text")
            self.p.run_ltx()
        self.assertEqual(upgrades.ledger(self.p._mteam_store)["TEST-101"]["phase"], "review")
        self.assertTrue(self.sub.exists())

    def test_paused_qb_never_staged(self):
        src = self.local_example()
        self.qb.get_torrents.return_value = ([NS(save_path=str(self.root), hash="task", progress=1,
                                                   state="stoppedUP")], False)
        self.qb.get_files.return_value = [NS(name=src.name, progress=1, size=3)]
        self.assertFalse(self.p._direct_transfer_local_file(src)["success"])
        self.assertFalse(upgrades.ledger(self.p._mteam_store))
        self.assertTrue(self.sub.exists())

    def test_cloud_copy_before_verification(self):
        p = self.p
        p._config.update(replace_delete_verified=False, mteam_enabled=False, cloud115_enabled=True, cloud115_watch_dirs="/incoming",
                         dest_replace_dirs="ltx => ltx")
        old = self.root/"ltx"/"TEST-101"
        old.mkdir(parents=True)
        (old/"TEST-101.strm").write_text("?pc=old")
        src = Path("/incoming/TEST-101.mp4")
        cloud = NS(name=src.name, type="file", path=str(src), fileid="src", size=20)
        p._watcher = Mock()
        p._post_process_item = Mock()
        old_folder = NS(type="dir", fileid="old")
        old_item = NS(type="file",fileid="one",name="TEST-101.mp4",pickcode="old",size=12)
        op, chain = Mock(), Mock()
        lookup = {src:cloud, old:old_folder}
        op.get_item_strict.side_effect = lambda path: lookup.get(path)
        chain.list_files.side_effect = lambda f,recursion: [old_item] if f==old_folder else []
        p._ensure_cloud_folder = Mock(return_value=NS(type="dir",fileid="new"))
        def copy(item, dest, name):
            lookup[dest/name] = NS(type="file",fileid="two",name=name,pickcode="new",size=20)
            return True
        op.copy.side_effect = copy
        import threading
        with patch.object(upgrades, "storage", return_value=(chain,op)):
            result = upgrades.accept(p, upgrades.parse_file(src), src, threading.Lock(), threading.Lock(),
                                     cloud=cloud, key="test", meta=NS(source="online"))
        row = upgrades.ledger(p._mteam_store)["TEST-101"]
        self.assertTrue(result["success"], row.get("reason"))
        op.copy.assert_called_once()
        op.move.assert_not_called()
        chain.upload_file.assert_not_called()
        p._watcher.mark_processed.assert_not_called()
        self.assertTrue(old.exists())
        self.assertEqual(row["phase"], "verify")
        target = Path(row["target"])
        target.parent.mkdir()
        target.with_suffix(".strm").write_text("?pc=new")
        folder = p._ensure_cloud_folder.return_value
        lookup[target.parent] = folder
        items = [lookup[target]]
        for ext in (".nfo", "-poster.jpg", "-thumb.jpg"):
            file = target.with_name(target.stem + ext)
            file.write_text("test")
            items.append(NS(name=file.name, size=4))
        chain.list_files.side_effect = lambda f,recursion: [old_item] if f==old_folder else items
        def archive(item, destination, name):
            self.assertEqual(item, old_folder)
            lookup[destination/name] = item
            return True
        op.move.side_effect = archive
        with patch.object(upgrades, "storage", return_value=(chain,op)), \
                patch.object(upgrades, "emby", return_value=True):
            p.run_ltx()
        p._watcher.mark_processed.assert_called_once_with("test", str(src), str(target), "done")
        self.assertEqual(upgrades.ledger(p._mteam_store)["TEST-101"]["phase"], "done")
        self.assertEqual(lookup[src], cloud)
        op.move.assert_called_once()

    def test_disabling_while_verifying_keeps_old(self):
        src = self.local_example()
        with patch.object(upgrades, "aligned"):
            result = self.p._direct_transfer_local_file(src)
        self.assertTrue(result["success"])
        self.p._config["dest_on_exists"] = "skip"
        self.p.run_ltx()
        self.assertTrue(self.sub.is_dir())
        self.assertEqual(upgrades.ledger(self.p._mteam_store)["TEST-101"]["phase"], "verify")

    def test_ambiguous_old_never_transferred(self):
        src = self.local_example()
        second = self.sub.parent/"TEST-101-LTX"
        second.mkdir()
        (second/"TEST-101-LTX.mp4").write_bytes(b"old")
        result = self.p._direct_transfer_local_file(src)
        self.assertFalse(result["success"])
        self.assertTrue(self.sub.is_dir() and second.is_dir())
        self.assertEqual(upgrades.ledger(self.p._mteam_store)["TEST-101"]["phase"], "review")

    def test_same_account_reuses_only_previously_seen_file_ids(self):
        from javorganizer.cloud115 import Cloud115Watcher, PLUS, NATIVE
        watch = Cloud115Watcher(self.root/"cloud.db")
        item = NS(fileid="101", path="/in/test.mp4")
        watch.mark_processed("u115:101", item.path, "/out", "done")
        self.assertFalse(watch.is_processed(watch.file_key(PLUS, item)))
        watch.same_account = True
        self.assertTrue(watch.is_processed(watch.file_key(PLUS, item)))
        item.fileid = "102"
        watch.report(watch.file_key(PLUS, item), item.path, "verify")
        self.assertTrue(watch.is_processed(watch.file_key(NATIVE, item)))
        item.fileid = None
        self.assertEqual(watch.file_key(PLUS, item), PLUS + ":" + item.path)

    def test_plus_provider_never_defaults_to_native(self):
        from javorganizer.cloud115 import Cloud115Watcher, PLUS
        chain = Mock()
        chain.run_module.return_value = None
        self.assertIsNone(Cloud115Watcher.get_u115_oper(chain, PLUS))
        chain.run_module.assert_called_once_with("storage_oper", storage=PLUS)

    def test_plus_cloud_stage(self):
        from javorganizer.cloud115 import PLUS
        self.p._config.update(target_storage=PLUS)
        self.test_cloud_copy_before_verification()
        self.assertEqual(upgrades.ledger(self.p._mteam_store)["TEST-101"]["storage"], PLUS)

    def test_no_switch_between_stage_and_archive(self):
        from javorganizer.cloud115 import PLUS
        self.p._config.update(target_storage=PLUS)
        row=dict(number="TEST-101",old=[str(self.sub)],destination=str(self.sub.parent),tid="123",
                 storage="u115", origin="qB / 本地")
        with self.assertRaises(upgrades.Review):
            upgrades.check_scope(self.p,row)
        row["storage"]=PLUS
        self.assertEqual(upgrades.check_scope(self.p,row),[self.sub])
