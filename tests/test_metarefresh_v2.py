"""Offline checks for the shared queue and server safety boundaries."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from test_metarefresh import MetaRefresh, mr_pkg

rules = mr_pkg.rules
LIVE = dict(
    Id="42",
    Type="Movie",
    Name="Example",
    LockData=False,
    LockedFields=[],
    Overview="",
    ImageTags={"Primary": "one"},
    ProviderIds={"Tmdb": "123"},
)


class V2(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.inst = Mock()
        self.libs = [dict(id="a", name="A")]
        self.inst.get_librarys.return_value = self.libs
        self.inst.get_data.return_value = dict(Items=[dict(LIVE)])
        self.inst.post_data.return_value = SimpleNamespace(status_code=204)
        self.service = SimpleNamespace(type="emby", instance=self.inst)
        self.p = self.start()

    def start(self, **opts):
        p = MetaRefresh()
        p.get_data_path = lambda: self.path
        p._wake = Mock()
        p._services = Mock(return_value={"server": self.service})
        p.init_plugin(
            dict(
                {
                    "enabled": True,
                    "request_interval_ms": 0,
                    "cooldown_days": 0,
                    "meta_refresh_libraries": ["A"],
                    "event_refresh_delay": 0,
                },
                **opts,
            )
        )
        self.addCleanup(p.ledger.db.close)
        self.addCleanup(p.stop_service)
        return p

    def due(self):
        with self.p.ledger.tx() as db:
            db.execute("UPDATE work SET due=0")

    def test_reconnect_and_keep_library_range(self):
        self.inst.get_librarys.side_effect = [None, self.libs]
        self.p.run_meta_refresh()
        self.inst.reconnect.assert_called_once()
        url = self.inst.get_data.call_args.kwargs["url"]
        self.assertIn("ParentId=a", url)
        self.assertIn("Settings,LockData,LockedFields", url)
        self.inst.post_data.assert_called_once()

    def test_no_server_is_failure(self):
        self.p._services.return_value = {}
        self.p.run_meta_refresh()
        self.assertEqual(self.p.dashboard()["report"]["status"], "failed")
        self.assertIsNotNone(self.p.ledger.get("retry"))

    def test_no_library_is_not_no_missing_metadata(self):
        for value, reason in [(None, "重连"), ([dict(id="b", name="B")], "没有匹配")]:
            self.inst.get_librarys.return_value = value
            self.p.run_meta_refresh()
            self.assertIn(reason, self.p.dashboard()["report"]["errors"][0])
        self.inst.get_data.assert_not_called()
        self.inst.post_data.assert_not_called()
        self.inst.refresh_root_library.assert_not_called()

    def test_valid_empty_response(self):
        self.inst.get_data.return_value = dict(Items=[])
        self.p.run_meta_refresh()
        r = self.p.dashboard()["report"]
        self.assertEqual((r["failed"], r["scanned"]), (0, 0))
        self.assertIn("范围内无条目", r["summary"])

    def test_malformed_response_prevents_cursor_progress(self):
        self.p._meta_refresh_scope = "missing_scan"
        self.p.save_data("scan_cursors", {"server:a": 4})
        self.inst.get_data.return_value = {"Error": "private-token"}
        self.p.run_meta_refresh()
        self.assertEqual(self.p.dashboard()["report"]["status"], "failed")
        self.assertNotIn("private-token", json.dumps(self.p.dashboard()))
        self.assertEqual(self.p.get_data("scan_cursors"), {"server:a": 4})

    def test_read_only_never_submits_or_advances(self):
        self.p._meta_refresh_scope = "missing_scan"
        self.p._scan("audit", audit=True)
        r = self.p.dashboard()
        self.assertEqual(r["total"], 1)
        self.assertEqual(r["report"]["missing"], 1)
        self.assertIsNone(self.p.get_data("scan_cursors"))
        self.assertIsNone(self.p.get_data("cooldown"))
        self.assertFalse(self.p.sent_messages)
        self.p._tick()
        self.inst.post_data.assert_not_called()

    def test_protections_even_when_missing_check_disabled(self):
        self.p._smart_missing_check = False
        for extra in [dict(LockData=True), dict(LockedFields=["Name"]), dict(LockData=None)]:
            self.inst.get_data.return_value = dict(Items=[dict(LIVE, **extra)])
            self.p.run_meta_refresh()
            rows = self.p.dashboard()["rows"]
            self.assertEqual(rows[0]["state"], "protected")
            self.assertFalse(
                self.p.action(dict(action="preview", mode="full", ids=[rows[0]["id"]]))["success"]
            )
        self.inst.post_data.assert_not_called()

    def test_a_changed_item_cannot_be_overwritten(self):
        self.p._scan("audit", audit=True)
        uid = self.p.dashboard()["rows"][0]["id"]
        request = dict(action="preview", mode="full", ids=[uid])
        first = self.p.action(request)
        self.assertTrue(first["risk"])
        self.assertFalse(self.p.action(dict(action="enqueue", ticket=first["ticket"]))["success"])
        ticket = self.p.action(request)["ticket"]
        confirm = dict(action="enqueue", ticket=ticket, confirm="overwrite")
        self.assertTrue(self.p.action(confirm)["success"])
        self.assertFalse(self.p.action(confirm)["success"])
        self.inst.get_data.return_value = dict(Items=[dict(LIVE, Name="edited")])
        self.p._tick()
        self.inst.post_data.assert_not_called()
        self.assertEqual(self.p.ledger.counts()["review"], 1)

    def test_queue_pause_cancel_and_verify(self):
        self.p.action({"action": "pause"})
        self.p._scan("scheduled")
        self.assertEqual(self.p.ledger.counts()["queued"], 1)
        self.inst.post_data.assert_not_called()
        self.p.action({"action": "resume"})
        self.p._tick()
        self.p.action({"action": "cancel", "confirm": "cancel"})
        self.assertEqual(self.p.ledger.counts()["verify"], 1)
        self.inst.get_data.return_value = dict(Items=[dict(LIVE, Overview="restored")])
        self.due()
        self.p._tick()
        self.assertEqual(self.p.ledger.counts()["complete"], 1)
        self.inst.post_data.assert_called_once()

    def test_uncertain_post_is_never_replayed_on_restart(self):
        self.inst.post_data.side_effect = TimeoutError("private-token")
        self.p.run_meta_refresh()
        self.assertEqual(self.p.ledger.counts()["uncertain"], 1)
        self.assertNotIn("private-token", json.dumps(self.p.dashboard()))
        with self.p.ledger.tx() as db:
            db.execute("UPDATE work SET state='sending',due=0")
        self.p.stop_service()
        p = self.start()
        p._tick()
        p.run_meta_refresh()
        self.inst.post_data.assert_called_once()
        self.assertEqual(p.ledger.counts()["uncertain"], 1)

    def test_submit_limit_and_persistent_queue(self):
        self.p._budget = 1
        self.inst.get_data.return_value = dict(Items=[dict(LIVE, Id=str(i)) for i in range(6)])
        self.p.run_meta_refresh()
        self.assertEqual(self.p.ledger.counts()["queued"], 5)
        self.p.stop_service()
        p = self.start()
        self.assertEqual(p.ledger.counts()["queued"], 5)
        self.assertFalse(p.action(dict(action="cancel"))["success"])
        p.action(dict(action="cancel", confirm="cancel"))
        self.assertEqual(p.ledger.counts()["cancelled"], 5)
        self.assertEqual(p.ledger.counts()["verify"], 1)

    def test_repeated_events_deduplicate_and_respect_pause(self):
        ev = SimpleNamespace(event_data=dict(mediainfo=dict(title="Example", tmdb_id=123, type="Movie")))
        self.p.action(dict(action="pause"))
        for _ in range(5):
            self.p.on_transfer_complete(ev)
        self.p._tick()
        self.assertEqual(self.p.ledger.counts()["events"], 1)
        self.p.action(dict(action="resume"))
        self.p._tick()
        self.assertEqual(self.p.ledger.counts()["events"], 0)
        self.p.run_meta_refresh()
        self.inst.post_data.assert_called_once()

    def test_ambiguous_event_refused(self):
        self.inst.get_data.return_value = dict(Items=[dict(LIVE), dict(LIVE, Id="43")])
        self.p._run_event_refresh(dict(media_type="Movie", title="Example", tmdb_id="123"))
        self.inst.post_data.assert_not_called()

    def test_episode_and_conflicting_tmdb(self):
        query = rules.event_query(
            dict(
                mediainfo=dict(title="Series", tmdb_id=10, type="tv"),
                transferinfo=dict(target_path="/dir/Series.S01E02.mkv"),
            )
        )
        self.assertEqual((query["season"], query["episode"]), (1, 2))
        item = dict(Type="Episode", SeriesName="Series", IndexNumber=2, ParentIndexNumber=1)
        self.assertTrue(rules.matches_event(item, query))
        self.assertFalse(rules.matches_event(dict(item, IndexNumber=3), query))
        self.assertFalse(rules.matches_event(LIVE, dict(title="Example", tmdb_id="999")))

    def test_extended_rules(self):
        rule = dict(fields=list(rules.FIELDS), titles=True, width=600)
        movie = dict(
            LIVE, Overview="An English synopsis", _width=250, People=[dict(Type="Actor", Name="Actor")]
        )
        gaps = rules.inspect_item(movie, rule)
        self.assertTrue({"低分辨率封面", "疑似非中文简介", "演员头像", "Logo"}.issubset(gaps))
        self.assertEqual(rules.inspect_item(dict(Type="Season"), rule), ["季封面", "季简介"])
        self.assertIn(
            "单集缩略图", rules.inspect_item(dict(Type="Episode"), dict(rule, fields=["thumbnail"]))
        )
        self.assertIn("占位简介", rules.inspect_item(dict(LIVE, Overview="暂无简介"), rule))

    def test_per_library_rules_and_non_recursive(self):
        self.p._overrides = {rules.libkey("server", "a"): dict(fields=["overview"], mode="text")}
        self.p.run_meta_refresh()
        url = self.inst.post_data.call_args.kwargs["url"]
        self.assertIn("Recursive=false", url)
        self.assertIn("ImageRefreshMode=None", url)
        self.assertIn("ReplaceAllMetadata=false", url)
        self.assertIn("MetadataRefreshMode=None", rules.refresh_url("42", "images"))

    def test_server_specific_id_scope(self):
        self.p._targets_v2 = [rules.libkey("another", "a")]
        self.p.run_meta_refresh()
        self.inst.get_data.assert_not_called()
        self.inst.post_data.assert_not_called()

    def test_no_automatic_plex_fallback(self):
        self.service.type = "plex"
        self.p.run_meta_refresh()
        self.inst.refresh_root_library.assert_not_called()
        self.assertFalse(self.p.action(dict(action="plex", server="server"))["success"])

    def test_rate_limit_pauses_entire_queue_and_counts_pending(self):
        self.inst.get_data.return_value = dict(Items=[dict(LIVE, Id=str(i)) for i in range(3)])
        self.inst.post_data.return_value = SimpleNamespace(status_code=429, headers={"Retry-After": "300"})
        self.p.run_meta_refresh()
        self.p._tick()
        self.inst.post_data.assert_called_once()
        report = self.p.dashboard()["report"]
        self.assertEqual((report["queued"], report["skipped"], report["status"]), (3, 0, "queued"))
        self.assertGreater(self.p.ledger.get("rate_limit_until"), __import__("time").time() + 290)

    def test_settings_reconnect_survives_optional_discovery_failure(self):
        self.inst.get_librarys.side_effect = [None, self.libs]
        self.inst.get_emby_virtual_folders.side_effect = RuntimeError()
        resources = self.p._discover_libraries()
        self.inst.reconnect.assert_called_once()
        self.assertEqual(resources, [{"server": "server", "id": "a", "name": "A"}])

    def test_partial_verification_updates_only_remaining_fields(self):
        self.inst.get_data.return_value = dict(Items=[dict(LIVE, ImageTags={})])
        self.p.run_meta_refresh()
        self.inst.get_data.return_value = dict(Items=[dict(LIVE)])
        self.due()
        self.p._tick()
        self.assertEqual(self.p.dashboard(group="active")["rows"][0]["gaps"], "简介")
        self.inst.post_data.assert_called_once()

    def episode(self, **extra):
        item = dict(LIVE, Type="Episode", Name="第 5 集")
        item.update(extra)
        self.inst.get_data.return_value = dict(Items=[item])
        return item

    def test_manual_emby_episode_matches_web_after_partial_verification(self):
        self.episode()
        self.p.run_meta_refresh()
        self.assertIn("ReplaceAllMetadata=false", self.inst.post_data.call_args.kwargs["url"])
        self.episode(Overview="restored")
        self.due()
        self.p._tick()
        row = self.p.dashboard()["rows"][0]
        self.assertEqual((row["state"], row["gaps"]), ("review", "占位标题"))
        request = dict(action="preview", mode="emby_episode", ids=[row["id"]])
        ticket = self.p.action(request)
        self.assertTrue(ticket["risk"])
        self.assertFalse(self.p.action(dict(action="enqueue", ticket=ticket["ticket"]))["success"])
        ticket = self.p.action(request)
        self.assertTrue(
            self.p.action(dict(action="enqueue", ticket=ticket["ticket"], confirm="overwrite"))["success"]
        )
        self.p._tick()
        self.assertEqual(self.inst.post_data.call_count, 2)
        url = self.inst.post_data.call_args.kwargs["url"]
        self.assertEqual(
            set(url.split("?")[1].split("&")),
            {
                "ReplaceAllMetadata=true",
                "ReplaceAllImages=false",
                "ReplaceThumbnailImages=false",
                "Recursive=true",
                "ReplaceIntroMarkers=false",
                "ImageRefreshMode=FullRefresh",
                "MetadataRefreshMode=FullRefresh",
                "api_key=[APIKEY]",
            },
        )

    def test_early_audit_preserves_due_and_observes_external_update(self):
        self.episode()
        self.p.run_meta_refresh()
        old = self.p.dashboard(group="active")["rows"][0]
        self.episode(Name="updated")
        self.p._scan("audit", audit=True)
        latest = self.p.dashboard(group="active")["rows"][0]
        self.assertEqual((latest["due"], latest["gaps"]), (old["due"], "简介"))
        self.episode(Name="updated", Overview="restored")
        self.p._scan("audit", audit=True)
        self.assertEqual(self.p.dashboard(group="complete")["total"], 1)
        self.inst.post_data.assert_called_once()

    def test_manual_episode_rejects_other_servers_or_containers(self):
        for kind, server in [
            ("Episode", "jellyfin"),
            ("Movie", "emby"),
            ("Season", "emby"),
            ("Series", "emby"),
        ]:
            with self.assertRaises(ValueError):
                rules.refresh_url("42", "emby_episode", server_type=server, kind=kind)
        self.p._scan("audit", audit=True)
        row = self.p.dashboard()["rows"][0]
        self.assertFalse(
            self.p.action(dict(action="preview", mode="emby_episode", ids=[row["id"]]))["success"]
        )

    def test_auto_episode_opt_in_rechecks_and_persists_cooldown(self):
        self.episode(Overview="present")
        self.p.run_meta_refresh()
        self.inst.post_data.assert_not_called()
        self.p._auto_emby_episode = True
        self.p._scan("audit", audit=True)
        self.inst.post_data.assert_not_called()
        self.p.run_meta_refresh()
        self.assertIn("ReplaceAllMetadata=true", self.inst.post_data.call_args.kwargs["url"])
        self.p._verify_retries = 0
        self.due()
        self.p._tick()
        self.p.stop_service()
        p = self.start(auto_emby_episode=True)
        p.run_meta_refresh()
        self.assertEqual(p.dashboard()["report"]["cooled"], 1)
        self.inst.post_data.assert_called_once()

    def test_auto_episode_scope(self):
        self.p._auto_emby_episode = True
        item = self.episode(Name="proper")

        def mode(kind="Episode", server="emby", gaps=("简介",), strategy="missing"):
            return self.p._auto_mode(
                SimpleNamespace(type=server), dict(item, Type=kind), gaps, dict(mode=strategy)
            )

        self.assertEqual(mode(), "emby_episode")
        self.assertEqual(mode(gaps=("封面图",)), "missing")
        self.assertEqual(mode("Series"), "missing")
        self.assertEqual(mode(server="jellyfin"), "missing")
        self.assertEqual(mode(strategy="images"), "images")
        self.assertEqual(mode(strategy="text"), "text")
        self.inst.get_data.side_effect = [dict(Items=[item]), dict(Items=[dict(item, LockData=True)])]
        self.p.run_meta_refresh()
        self.inst.post_data.assert_not_called()

    def test_auto_disabled_after_queueing(self):
        self.p._auto_emby_episode = True
        self.episode()
        self.p.action(dict(action="pause"))
        self.p._scan("scheduled")
        self.assertEqual(self.p.dashboard(group="active")["rows"][0]["mode"], "emby_episode")
        self.p._auto_emby_episode = False
        self.p.action(dict(action="resume"))
        self.p._tick()
        self.inst.post_data.assert_not_called()

    def test_wait_zh_until_available_after_recent_window(self):
        from datetime import datetime, timedelta, timezone

        self.p._auto_emby_episode = self.p._wait_zh_overview = True
        episode = self.episode(Name="proper", SeriesId="7", IndexNumber=4, ParentIndexNumber=1)
        self.p._overview_status = Mock(return_value="等待 TMDB 简体中文简介")
        self.p.run_meta_refresh()
        self.assertEqual(self.p.dashboard()["report"]["waiting"], 1)
        self.inst.post_data.assert_not_called()
        episode["DateCreated"] = (datetime.now(timezone.utc) - timedelta(days=12)).isoformat()
        self.inst.get_data.side_effect = lambda url: dict(Items=[episode] if "Ids=42" in url else [])
        self.p._scan("audit", audit=True)
        self.assertEqual(self.p.dashboard()["report"]["missing"], 1)
        self.p._overview_status.assert_called_once()
        self.p._overview_status.return_value = ""
        self.p.run_meta_refresh()
        self.assertIn("ReplaceAllMetadata=true", self.inst.post_data.call_args.kwargs["url"])
        self.inst.post_data.assert_called_once()

    def test_wait_zh_skip_expired_wrong_ids_and_complete(self):
        from datetime import datetime, timedelta, timezone

        self.p._auto_emby_episode = self.p._wait_zh_overview = True
        self.p._smart_missing_check = False
        episode = self.episode(Name="proper", SeriesId="7", IndexNumber=4, ParentIndexNumber=1)
        self.p._scan("audit", audit=True)
        late = dict(episode, DateCreated=(datetime.now(timezone.utc) - timedelta(days=91)).isoformat())
        complete = dict(episode, Overview="done", DateCreated=datetime.now(timezone.utc).isoformat())
        self.inst.get_data.side_effect = lambda url: dict(
            Items=[late, dict(complete, Id="other")] if "Ids=42" in url else []
        )
        self.p.run_meta_refresh()
        self.assertEqual(self.p.dashboard()["report"]["scanned"], 0)
        self.inst.get_data.side_effect = lambda url: dict(Items=[complete] if "Ids=42" in url else [])
        self.p.run_meta_refresh()
        self.assertEqual(self.p.dashboard()["counts"]["complete"], 1)
        self.inst.post_data.assert_not_called()

    def test_overview_status_checks_season_and_language(self):
        import sys
        from unittest.mock import patch

        episode = self.episode(SeriesId="7", IndexNumber=4, ParentIndexNumber=1)
        api = Mock()
        series = dict(Id="7", Type="Series", ProviderIds={"Tmdb": "543"})
        self.inst.get_data.return_value = dict(Items=[series])
        series_ids = {}
        with patch.dict(sys.modules, {"app.modules.themoviedb.tmdbapi": SimpleNamespace(TmdbApi=api)}):
            for overview in ["", None, "English", "한국어", "暂无简介", "剧情简介"]:
                api.return_value.get_tv_episode_detail.return_value = dict(
                    overview=overview, season_number=1, episode_number=4
                )
                msg = self.p._overview_status(self.inst, episode, series_ids)
                self.assertEqual(bool(msg), overview != "剧情简介")
            api.return_value.get_tv_episode_detail.return_value = dict(
                overview="剧情简介", season_number=2, episode_number=4
            )
            self.assertTrue(self.p._overview_status(self.inst, episode, series_ids))
            api.return_value.get_tv_episode_detail.side_effect = TimeoutError("private")
            self.assertIn("无法核对", self.p._overview_status(self.inst, episode, series_ids))
        self.inst.get_data.assert_called_once()
        api.assert_called_with(language="zh-CN")
        api.return_value.get_tv_episode_detail.assert_called_with(543, 1, 4)

    def test_wait_zh_does_not_block_placeholder_title(self):
        self.p._auto_emby_episode = self.p._wait_zh_overview = True
        self.p._overview_status = Mock(return_value="wait")
        self.episode()
        self.p.run_meta_refresh()
        self.p._overview_status.assert_not_called()
        self.inst.post_data.assert_called_once()
