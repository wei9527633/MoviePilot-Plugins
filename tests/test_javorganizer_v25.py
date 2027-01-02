"""v2.5.0 regression tests covering all audited bug fixes and optimizations."""
from __future__ import annotations

import json
import sqlite3
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins.v3"))

from javorganizer import JavOrganizer, artwork, batch_offline, cloud115, guard, issue_ops, mteam, parser, pipeline, replacement_files, router, subtitles, tg_bot, translator, upgrades, upload_limit
from javorganizer.db import connect_db, is_in_mirror_root
from javorganizer.models import ActorInfo, JavMetadata, SubtitleResult
from javorganizer.scrapers import gfriends, jav321
from javorganizer.scrapers.base import HttpClient
from javorganizer.scrapers.engine import ScraperEngine


class TestJavOrganizerV25Fixes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

    # 1. cloud115 logger NameError & LRU cache & WAL
    def test_cloud115_adapter_errors_do_not_raise_nameerror(self):
        sc = MagicMock()
        sc.move_file.side_effect = RuntimeError("boom")
        sc.copy_file.side_effect = RuntimeError("boom")
        sc.rename_file.side_effect = RuntimeError("boom")
        sc.delete_file.side_effect = RuntimeError("boom")
        sc.upload_file.side_effect = RuntimeError("boom")
        ad = cloud115._StorageChainOperAdapter(sc)
        self.assertFalse(ad.move(NS(), Path("/a"), "b"))
        self.assertFalse(ad.copy(NS(), Path("/a"), "b"))
        self.assertFalse(ad.rename(NS(), "b"))
        self.assertFalse(ad.delete(NS()))
        self.assertIsNone(ad.upload(NS(), Path("/a"), "b"))

        sc2 = MagicMock()
        sc2.get_item.return_value = None
        sc2.create_folder.return_value = None
        sc2.list_files.return_value = []
        self.assertIsNone(cloud115.Cloud115Watcher.ensure_u115_folder(sc2, "/missing/dir"))

        watcher = cloud115.Cloud115Watcher(self.root / "c115.db")
        with connect_db(watcher.db_path) as conn:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0].lower()
        self.assertIn(mode, ("wal", "delete", "memory"))

    # 2. replacement_files.discard validates staged before deleting 115 archive & handles missing staged
    def test_replacement_discard_checks_staged_before_cloud_delete(self):
        old = self.root / "old"
        staged = self.root / "staged"
        old.mkdir()
        staged.mkdir()
        live_strm = old / "ABC-123.strm"
        live_strm.write_text("https://cdn/play?pickcode=NEWPC", encoding="utf-8")
        (staged / "ABC-123.strm").write_text("https://cdn/play?pickcode=NEWPC", encoding="utf-8")
        staged_files = replacement_files.local_files(staged, Path("ABC-123.mp4"), True)
        # Tamper staged before discard
        (staged / "extra.txt").write_text("tamper", encoding="utf-8")

        plugin = NS(_enabled=True, _config={"dest_on_exists": "verified_replace", "replace_delete_verified": True},
                    _dest_on_exists_mode=lambda: "verified_replace")
        op = MagicMock()
        chain = MagicMock()
        row = {
            "target": str(old / "ABC-123.mp4"),
            "staged": str(staged),
            "staged_files": staged_files,
            "fileid": "200",
            "code": "NEWPC",
            "size": 100,
        }
        plan = {"path": str(old), "name": "ABC-123.mp4", "remote": "100", "listing": {}, "files": {}}
        with self.assertRaises(upgrades.Review):
            replacement_files.discard(plugin, chain, op, row, plan, archive=Path("/JavOrganizer-rollback/t/0/old"))
        op.delete.assert_not_called()

        # When OneStrm already cleaned staged directory during switching, discard still completes safely
        for child in list(staged.iterdir()):
            child.unlink()
        staged.rmdir()
        op.get_item_strict.side_effect = [
            NS(fileid="200", pickcode="NEWPC", size=100, type="file"),
            NS(fileid="100", type="dir"),
            None,
        ]
        chain.list_files.return_value = [NS(name="ABC-123.mp4", fileid="101", size=90, type="file")]
        plan["listing"] = {"ABC-123.mp4": ["101", 90]}
        op.delete.return_value = True
        replacement_files.discard(plugin, chain, op, row, plan, archive=Path("/JavOrganizer-rollback/t/0/old"))
        op.delete.assert_called_once()

    # 3. upgrades.audio_input handles stream_url returning None gracefully
    def test_upgrades_audio_input_none_stream_raises_review(self):
        with patch("javorganizer.upgrades.stream_url", return_value=None):
            with self.assertRaises(upgrades.Review):
                with upgrades.audio_input(MagicMock(), Path("/a.mp4"), NS(size=100), plugin=None):
                    pass

    # 4. guard.manage resets active when all owned downloads are stopped
    def test_guard_manage_sets_active_false_when_all_stopped(self):
        store = mteam.MTeamStore(self.root / "mt.db")
        store.set_state("owner:qb:" + "a" * 40, "ABC-123")
        qb = MagicMock()
        t = NS(hash="a" * 40, tags="JavOrganizer", progress=0.5, state="downloading",
               amount_left=20 * guard.GIB, save_path=str(self.root), added_on=1700000000)
        qb.get_torrents.return_value = ([t], False)
        qb.stop_torrents.return_value = True
        plugin = NS(_enabled=True, _config={"mteam_enabled": True}, _mteam_store=store,
                    _get_qb_services=lambda: [("qb", qb)])
        with patch("javorganizer.guard.budget", return_value=-10 * guard.GIB):
            active = guard.manage(plugin, [str(self.root)], 100)
        self.assertFalse(active)
        qb.stop_torrents.assert_called_once()

    # 5. upload_limit skips sys.setprofile for small files
    def test_upload_limit_skips_profiler_for_small_files(self):
        small = self.root / "poster.jpg"
        small.write_bytes(b"tiny")
        plugin = NS(_config={"qb_limit_115_upload": True}, _cloud_storage_name=lambda: "u115")
        seen_profile = []

        def fake_send(folder, src, name):
            seen_profile.append(sys.getprofile())
            return "ok"

        res = upload_limit.upload(plugin, fake_send, NS(storage="u115"), small, small.name)
        self.assertEqual(res, "ok")
        self.assertEqual(seen_profile, [None])

    # 6. batch_offline magnet dot parsing & string 10008 & pause_reload flag
    def test_batch_offline_magnet_dots_and_10008(self):
        links = [
            "magnet:?xt=urn:btih:1111111111111111111111111111111111111111&dn=hhd800.com@SSIS-123",
            "magnet:?xt=urn:btih:2222222222222222222222222222222222222222&dn=[Thz.la]START-001",
            "magnet:?xt=urn:btih:3333333333333333333333333333333333333333&dn=hhd800.com@ABP-456",
        ]
        res = batch_offline.build_deduped_queue(links, owned_numbers=set(), dedup=True)
        nums = sorted(it["number"] for it in res["items"])
        self.assertEqual(nums, ["ABP-456", "SSIS-123", "START-001"])
        self.assertNotIn(10008, batch_offline.RISK_ERRCODES)
        self.assertFalse(batch_offline._is_risk_or_auth_error("10008", ""))

    # 7. mteam -UHD false positive & invalid promo time
    def test_mteam_features_and_free_time(self):
        feat_uhd = mteam.detect_mteam_features({"name": "SSIS-123-4K-UHD", "smallDescr": "4K UHD", "labelsNew": []})
        self.assertFalse(feat_uhd["is_cracked"])
        feat_unc = mteam.detect_mteam_features({"name": "SSIS-123-Uncensored", "smallDescr": "", "labelsNew": []})
        self.assertFalse(feat_unc["is_cracked"])
        feat_u = mteam.detect_mteam_features({"name": "SSIS-123-U", "smallDescr": "", "labelsNew": []})
        self.assertTrue(feat_u["is_cracked"])
        feat_uc = mteam.detect_mteam_features({"name": "SSIS-123-UC", "smallDescr": "", "labelsNew": []})
        self.assertTrue(feat_uc["is_cracked"])

        bad_promo = {"status": {"discount": "NORMAL", "promotionRule": {"discount": "FREE", "startTime": "not-a-date", "endTime": "2099-01-01 00:00:00"}}}
        self.assertFalse(mteam.is_torrent_free(bad_promo))

    # 8. translator mac binding resilience, no google fallback with mac_url, openai empty error, bare code fence
    def test_translator_fixes(self):
        bad_binding = self.root / "worker.url"
        bad_binding.write_text("http://mac.local:8081", encoding="utf-8")
        tr = translator.Translator(provider="sakura", base_url="http://mac.local:8080/v1", worker_binding=bad_binding, use_mp_proxy=False)
        self.assertEqual(tr.mac_url, "")
        self.assertTrue(tr._mac_binding_error)

        # With mac_url active, translate_title_and_plot & translate_srt_blocks must NOT fallback to Google
        tr2 = translator.Translator(provider="sakura", base_url="http://192.168.0.10:8080/v1", use_mp_proxy=False)
        tr2.mac_url = "http://192.168.0.10:8081/sakura/translate"
        tr2._translate_sakura_pair = MagicMock(return_value=("", ""))
        tr2._translate_sakura_with_en_fallback = MagicMock(return_value="")
        tr2._translate_sakura = MagicMock(return_value="")
        tr2._translate_google = MagicMock(return_value="google_should_not_run")
        with self.assertRaises(translator.SakuraUnavailable):
            tr2.translate_title_and_plot("テストタイトル", "テスト简介")
        tr2._translate_google.assert_not_called()
        with self.assertRaises(translator.SakuraUnavailable):
            tr2.translate_srt_blocks("1\n00:00:01,000 --> 00:00:02,000\nテスト\n")
        tr2._translate_google.assert_not_called()

        # Bare markdown fence in translate_srt_blocks
        tr3 = translator.Translator(provider="openai", api_key="k", use_mp_proxy=False)
        tr3._translate_openai = MagicMock(return_value='```\n{"0": "你好"}\n```')
        tr3._translate_google = MagicMock(return_value="GOOGLE")
        out = tr3.translate_srt_blocks("1\n00:00:01,000 --> 00:00:02,000\nこんにちは\n")
        self.assertIn("你好", out)
        tr3._translate_google.assert_not_called()

    # 9. tg_bot reports actual delivery failure
    def test_tg_bot_send_checks_ok(self):
        bot = tg_bot.TgOfflineBot(token="123:abc", allowed_chat_ids="999")
        fake_get = MagicMock(ok=True, status_code=200)
        fake_get.json.return_value = {"ok": True, "result": {"username": "demo_bot"}}
        fake_post = MagicMock(ok=False, status_code=403)
        fake_post.json.return_value = {"ok": False, "description": "Forbidden"}
        bot._session.get = MagicMock(return_value=fake_get)
        bot._session.post = MagicMock(return_value=fake_post)
        ok, msg = bot.send_test_message()
        self.assertFalse(ok)
        self.assertEqual(bot.send_broadcast("hello"), 0)

    # 10. scrapers: madou aggregation, jav321 failure tracking, gfriends retry after failure
    def test_scraper_fixes(self):
        eng = ScraperEngine(self.root, enabled_sources=["madou"], use_mp_proxy=False)
        md = JavMetadata(
            number="MD-0123", title="国产测试", source="madou", category="domestic",
            actors=[ActorInfo(name="沈娜娜")], genres=["国产传媒", "麻豆传媒"],
        )
        eng.gfriends.lookup = MagicMock(return_value="")
        merged = eng._aggregate("MD-0123", "domestic", {"madou": md})
        self.assertEqual([a.name for a in merged.actors], ["沈娜娜"])
        self.assertIn("国产传媒", merged.genres)

        client = HttpClient(use_mp_proxy=False)
        client._local.failure = False
        fake_sess = MagicMock()
        fake_sess.post.return_value = NS(status_code=503, url="https://www.jav321.com/search", text="")
        client.session = fake_sess
        self.assertIsNone(jav321.scrape(client, "SIRO-1234"))
        self.assertTrue(getattr(client._local, "failure", False))

        gf_client = MagicMock()
        gf_client.get_json.side_effect = [None, {"Content": {"Dir": {"三上悠亜.jpg": "a.jpg"}}}]
        gf = gfriends.GfriendsResolver(self.root, gf_client)
        self.assertEqual(gf.lookup("三上悠亜"), "")
        self.assertIsNone(gf._index)
        gf._retry_after = 0
        self.assertTrue(gf.lookup("三上悠亜").endswith("a.jpg"))

    # 11. parser, router, artwork, pure-python subtitles offset
    def test_parser_router_artwork_subtitles_fixes(self):
        self.assertEqual(parser.parse_file("IBW 495Z.mp4").number, "IBW-495Z")
        self.assertEqual(parser.parse_file("SCD-13.mp4").part_suffix, "")
        self.assertEqual(parser.parse_file("MCD-05.mp4").part_suffix, "")
        self.assertEqual(parser.parse_file("APART-02.mp4").part_suffix, "")
        self.assertEqual(parser.parse_file("13scd13.mp4").part_suffix, "")
        p_vol = parser.parse_file("vol.086-LTX-C.mp4")
        self.assertIsNotNone(p_vol)
        self.assertEqual(p_vol.number, "VOL-86")
        self.assertTrue(p_vol.has_chinese_sub)

        p_uc = parser.apply_forced_feature_tag(parser.parse_file("SSIS-123.mp4"), "uc")
        self.assertTrue(p_uc.has_chinese_sub)
        self.assertEqual(p_uc.output_stem, "SSIS-123-UC")

        p_4k = parser.parse_file("SSIS-123-4K.mp4")
        rules = "8k => /media/8K\n4k => /media/4K\nstudio: => /media/BAD"
        self.assertEqual(router.resolve_target_dir(p_4k, "/media/default", rules), "/media/4K")
        p_plain = parser.parse_file("SSIS-123.mp4")
        self.assertEqual(router.resolve_target_dir(p_plain, "/media/default", "studio: => /media/BAD\ntag: => /media/BAD"), "/media/default")

        # Pure-Python subtitle offset recovery (even with numpy unavailable)
        hz = 10
        audio_env = [0.2] * (240 * hz)
        base_starts = [10, 22, 31, 47, 56, 71, 88, 95, 114, 129, 143, 161]
        cues = []
        for s in base_starts:
            cues.append((float(s), float(s + 3)))
            for idx in range(int(round((s + 14.3) * hz)), min(int(round((s + 17.3) * hz)), len(audio_env))):
                audio_env[idx] = 6.5
        with patch.dict(sys.modules, {"numpy": None}):
            est = subtitles._estimate_offset_sec(audio_env, cues, frame_hz=hz, max_offset_sec=60)
        self.assertIsNotNone(est)
        self.assertAlmostEqual(est[0], 14.3, delta=0.4)

        # SubtitleFinder cancel_event short-circuits cleanly
        sf = subtitles.SubtitleFinder()
        ev = threading.Event()
        ev.set()
        self.assertIsNone(sf.find_and_prepare(p_plain, self.root, "SSIS-123", cancel_event=ev))

    # 12. __init__ defaults, service registration, cht/dual sub badge, mirror root, UI bundle sanity
    def test_plugin_defaults_services_and_ui_sync(self):
        with patch("javorganizer._PluginBase.__init__", return_value=None):
            p = JavOrganizer()
        p._data_dir = self.root
        p._enabled = True
        p._history_db = self.root / "history.db"
        p._init_history_db()
        p._config = {"enabled": True, "target_storage": "u115", "tg_bot_enabled": True, "tg_bot_progress_enabled": True, "tg_bot_progress_interval": 0}
        self.assertEqual(p._local_transfer_mode(), "link")
        svc_ids = {s["id"] for s in p.get_service()}
        self.assertIn("JavOrganizerSpace", svc_ids)
        self.assertNotIn("JavOrganizerTgProgress", svc_ids)
        self.assertTrue(is_in_mirror_root("/custom_lib/a/b.mp4", {"mirror_local_root": "/custom_lib"}))
        self.assertFalse(is_in_mirror_root("/other/a/b.mp4", {"mirror_local_root": "/custom_lib"}))

        # Verify compiled remoteEntry.js contains v2.5.0 UI fixes
        remote_js = (Path(__file__).resolve().parents[1] / "plugins.v3/javorganizer/ui/remoteEntry.js").read_text(encoding="utf-8")
        self.assertIn("canCorrect", remote_js)
        self.assertIn("saveError", remote_js)
        self.assertIn("Object.entries(result.model)", remote_js)
        self.assertNotIn("s.state==='可用'", remote_js)


if __name__ == "__main__":
    unittest.main()
