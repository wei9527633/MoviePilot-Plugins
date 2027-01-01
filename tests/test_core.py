"""Unit tests for JavOrganizer core modules."""
from __future__ import annotations

import sys
import tempfile
import unittest
from unittest.mock import MagicMock
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "plugins.v3"))

from javorganizer.models import ActorInfo, JavMetadata  # noqa: E402
from javorganizer.nfo import build_nfo_xml  # noqa: E402
from javorganizer.parser import parse_file  # noqa: E402
from javorganizer.router import build_target_paths, resolve_target_dir  # noqa: E402
from javorganizer.translator import DEFAULT_GEMINI_MODEL, Translator  # noqa: E402


class TestParser(unittest.TestCase):
    def test_standard_uc(self):
        p = parse_file("/pt/START-663/START-663-UC.mp4")
        self.assertIsNotNone(p)
        self.assertEqual(p.number, "START-663")
        self.assertEqual(p.output_stem, "START-663-UC")
        self.assertTrue(p.has_chinese_sub)
        self.assertTrue(p.is_cracked)
        self.assertFalse(p.is_uncensored)
        self.assertFalse(p.is_leak)
        self.assertIn("中字", p.watermark_badges)
        self.assertIn("破解", p.watermark_badges)

    def test_abf_uc(self):
        p = parse_file("/pt/ABF-399/ABF-399-UC.mp4")
        self.assertIsNotNone(p)
        self.assertEqual(p.number, "ABF-399")
        self.assertEqual(p.output_stem, "ABF-399-UC")

    def test_restored_wm_cleanup(self):
        p = parse_file("/pt/VAGU-296/VAGU-296_restored_wm.mp4")
        self.assertIsNotNone(p)
        self.assertEqual(p.number, "VAGU-296")
        self.assertEqual(p.output_stem, "VAGU-296")

    def test_fc2(self):
        p = parse_file("/pt/小姐姐/fc2ppv-1234567-C.mp4")
        self.assertIsNotNone(p)
        self.assertEqual(p.number, "FC2-PPV-1234567")
        self.assertEqual(p.category, "fc2")
        self.assertEqual(p.output_stem, "FC2-PPV-1234567-C")

    def test_uncensored_pondo(self):
        p = parse_file("/云下载/1pondo 010123_001-C.mp4")
        self.assertIsNotNone(p)
        self.assertEqual(p.number, "010123_001")
        self.assertEqual(p.category, "uncensored")
        self.assertTrue(p.is_uncensored)

    def test_non_jav_ignored(self):
        self.assertIsNone(parse_file("/pt/电影/Inception.2010.1080p.BluRay.x264.mkv"))
        self.assertIsNone(parse_file("/pt/电视/沧元图.S01E142.720p.WEB-DL.H265.mp4"))
        self.assertIsNone(parse_file("/云下载/remux/Avatar.2009.2160p.REMUX.mkv"))

    def test_bracketed_number_parsing(self):
        p = parse_file("/pt/小姐姐/【DPMI-080】パンスト妄想脚-LTX_wm.mp4")
        self.assertIsNotNone(p)
        self.assertEqual(p.number, "DPMI-080")
        self.assertTrue(p.is_ltx)
        self.assertTrue(p.is_cracked)
        self.assertEqual(p.output_stem, "DPMI-080-LTX")


class TestRouter(unittest.TestCase):
    def test_cracked_chinese_priority(self):
        # Cracked + Chinese sub -> must go to 岛国AV/无码破解 (chinese has lowest priority)
        p = parse_file("/pt/小姐姐/START-663-UC.mp4")
        self.assertEqual(resolve_target_dir(p), "/媒体库/小姐姐/岛国AV/无码破解")
        folder, file_abs, rel = build_target_paths(p, library_root="/媒体库/小姐姐/")
        self.assertEqual(folder, "/媒体库/小姐姐/岛国AV/无码破解/START-663")
        self.assertEqual(file_abs, "/媒体库/小姐姐/岛国AV/无码破解/START-663/START-663-UC.mp4")
        self.assertEqual(rel, "岛国AV/无码破解/START-663/START-663-UC.mp4")

    def test_leak_routing(self):
        p = parse_file("/pt/小姐姐/STARS-133-流出-C.mp4")
        self.assertEqual(resolve_target_dir(p), "/媒体库/小姐姐/岛国AV/无码流出")

    def test_native_uncensored_routing(self):
        p = parse_file("/云下载/1pondo 010123_001-C.mp4")
        self.assertEqual(resolve_target_dir(p), "/媒体库/小姐姐/岛国AV/无码")

    def test_censored_chinese_routing(self):
        p = parse_file("/pt/小姐姐/SSIS-001-C.mp4")
        self.assertEqual(resolve_target_dir(p), "/媒体库/小姐姐/岛国AV/有码中字")
        folder, file_abs, rel = build_target_paths(p, library_root="/媒体库/小姐姐/")
        self.assertEqual(rel, "岛国AV/有码中字/SSIS-001/SSIS-001-C.mp4")

    def test_plain_default_routing(self):
        p = parse_file("/pt/VAGU-296/VAGU-296_restored_wm.mp4")
        self.assertEqual(resolve_target_dir(p), "/媒体库/小姐姐/岛国AV/有码")

    def test_domestic_brand_routing(self):
        p1 = parse_file("/pt/小姐姐/MD0165-6.mp4")
        self.assertIsNotNone(p1)
        self.assertEqual(p1.category, "domestic")
        self.assertEqual(p1.brand, "麻豆传媒")
        self.assertEqual(resolve_target_dir(p1), "/媒体库/小姐姐/国产传媒/麻豆传媒")

        p2 = parse_file("/云下载/TMW001.mp4")
        self.assertIsNotNone(p2)
        self.assertEqual(p2.brand, "天美传媒")
        self.assertEqual(resolve_target_dir(p2), "/媒体库/小姐姐/国产传媒/天美传媒")

        p3 = parse_file("/pt/小姐姐/91CM-001.mp4")
        self.assertIsNotNone(p3)
        self.assertEqual(p3.brand, "91制片厂")
        self.assertEqual(resolve_target_dir(p3), "/媒体库/小姐姐/国产传媒/91制片厂")


class TestNfoAndTranslator(unittest.TestCase):
    def test_nfo_xml_valid(self):
        p = parse_file("/pt/START-663/START-663-UC.mp4")
        m = JavMetadata(
            number="START-663",
            title="原タイトル",
            original_title="原タイトル",
            title_zh="测试中文标题",
            plot_zh="测试中文简介",
            release_date="2025-01-15",
            year="2025",
            runtime=120,
            studio="SOD Create",
            rating=8.6,
            votes=42,
            actors=[ActorInfo(name="小凑四叶", thumb="https://example.com/a.jpg")],
            genres=["剧情", "单女优"],
        )
        xml_str = build_nfo_xml(m, p, "START-663-UC")
        root = ET.fromstring(xml_str)
        self.assertEqual(root.tag, "movie")
        self.assertEqual(root.findtext("num"), "START-663")
        self.assertIn("测试中文标题", root.findtext("title"))
        self.assertEqual(root.findtext("poster"), "START-663-UC-poster.jpg")

    def test_deprecated_gemini_model_guard(self):
        t = Translator(provider="gemini", model="gemini-2.5-flash")
        self.assertEqual(t.model, DEFAULT_GEMINI_MODEL)
        t_autofill = Translator(provider="gemini", model="demo_user")
        self.assertEqual(t_autofill.model, DEFAULT_GEMINI_MODEL)

    def test_all_watermark_styles_render(self):
        from javorganizer.artwork import WATERMARK_STYLES, apply_watermarks, render_style_preview_b64
        from PIL import Image

        img = Image.new("RGB", (300, 450), (40, 40, 60))
        for s in WATERMARK_STYLES:
            for pos in ("top_left", "top_right", "bottom_left", "bottom_right"):
                out = apply_watermarks(img, ["中字", "破解"], style=s["id"], position=pos)
                self.assertEqual(out.size, (300, 450))
            b64 = render_style_preview_b64(style=s["id"], position="top_left")
            self.assertTrue(b64.startswith("data:image/jpeg;base64,"))
            self.assertGreater(len(b64), 1000)

    def test_all_watermark_fonts_and_custom_fallback(self):
        from javorganizer.artwork import (
            ASSETS_DIR,
            WATERMARK_FONTS,
            render_style_preview_bytes,
            resolve_font_path,
        )

        rendered = {}
        for f in WATERMARK_FONTS:
            if f["id"] == "custom":
                continue
            raw = render_style_preview_bytes(style="pill_row", position="top_left", font_id=f["id"])
            self.assertTrue(raw.startswith(b"\xff\xd8"))
            self.assertGreater(len(raw), 1000)
            rendered[f["id"]] = raw

        # Distinct bundled fonts must produce different rendered images
        self.assertNotEqual(rendered["pmzd"], rendered["chaohei"])
        self.assertNotEqual(rendered["pmzd"], rendered["yasong"])

        # Valid custom font path
        valid_font = str(ASSETS_DIR / "font.ttf")
        resolved, is_fb = resolve_font_path(font_id="custom", custom_font=valid_font)
        self.assertEqual(resolved, valid_font)
        self.assertFalse(is_fb)
        custom_raw = render_style_preview_bytes(style="pill_row", position="top_left", font_id="custom", custom_font=valid_font)
        self.assertTrue(custom_raw.startswith(b"\xff\xd8"))

        # Missing & disallowed custom font paths must fall back gracefully
        for bad_path in ("/nonexistent/font.ttf", "/etc/passwd", "../evil.ttf", ""):
            r_bad, fb_bad = resolve_font_path(font_id="custom", custom_font=bad_path)
            self.assertIsNone(r_bad)
            self.assertTrue(fb_bad)
            fb_raw = render_style_preview_bytes(style="pill_row", position="top_left", font_id="custom", custom_font=bad_path)
            self.assertTrue(fb_raw.startswith(b"\xff\xd8"))
            self.assertGreater(len(fb_raw), 1000)

    def test_ltx_parsing_routing_and_badge(self):
        from javorganizer.artwork import WATERMARK_STYLES, apply_watermarks
        from PIL import Image

        p1 = parse_file("/pt/小姐姐/MIDA-887-LTX.mp4")
        self.assertIsNotNone(p1)
        self.assertTrue(p1.is_ltx)
        self.assertTrue(p1.is_cracked)
        self.assertFalse(p1.is_uncensored)
        self.assertEqual(p1.output_stem, "MIDA-887-LTX")
        self.assertEqual(p1.watermark_badges, ["LTX"])
        self.assertEqual(resolve_target_dir(p1), "/媒体库/小姐姐/岛国AV/无码破解")

        p2 = parse_file("/pt/小姐姐/[LTX] IPX-540-C.mp4")
        self.assertIsNotNone(p2)
        self.assertTrue(p2.is_ltx)
        self.assertTrue(p2.has_chinese_sub)
        self.assertEqual(p2.output_stem, "IPX-540-LTX-C")
        self.assertEqual(p2.watermark_badges, ["中字", "LTX"])
        self.assertEqual(resolve_target_dir(p2), "/媒体库/小姐姐/岛国AV/无码破解")

        img = Image.new("RGB", (300, 450), (30, 35, 50))
        for s in WATERMARK_STYLES:
            out = apply_watermarks(img, ["中字", "LTX"], style=s["id"], position="top_left")
            self.assertEqual(out.size, (300, 450))

    def test_mteam_helpers_and_store(self):
        from datetime import datetime
        from javorganizer.mteam import MTeamStore, detect_mteam_features, is_torrent_free

        now = datetime(2026, 12, 1, 18, 0, 0)
        # Direct FREE
        self.assertTrue(is_torrent_free({"status": {"discount": "FREE"}}, now=now))
        # Site-wide promotionRule FREE even when status.discount is PERCENT_50
        self.assertTrue(
            is_torrent_free(
                {
                    "status": {
                        "discount": "PERCENT_50",
                        "promotionRule": {
                            "discount": "FREE",
                            "startTime": "2026-12-01 00:00:00",
                            "endTime": "2026-12-03 23:59:59",
                        },
                    }
                },
                now=now,
            )
        )
        # Expired promo -> not free
        self.assertFalse(
            is_torrent_free(
                {
                    "status": {
                        "discount": "NORMAL",
                        "promotionRule": {
                            "discount": "FREE",
                            "startTime": "2026-11-01 00:00:00",
                            "endTime": "2026-11-02 00:00:00",
                        },
                    }
                },
                now=now,
            )
        )

        feat = detect_mteam_features(
            {
                "name": "IPX-540 尻辱オフィス",
                "smallDescr": "98堂中字 LTX模型破解",
                "labelsNew": ["中字", "AI破解"],
            }
        )
        self.assertTrue(feat["is_ltx"])
        self.assertTrue(feat["is_cracked"])
        self.assertTrue(feat["has_chinese_sub"])

        with tempfile.TemporaryDirectory() as td:
            store = MTeamStore(Path(td) / "mteam.db")
            store.record_pushed(
                torrent_id="1303619",
                number="IPX-540",
                name="IPX-540",
                small_descr="LTX模型破解",
                labels=["中字", "AI破解"],
                size_bytes=7037982580,
                is_ltx=True,
                is_cracked=True,
                has_chinese_sub=True,
            )
            self.assertTrue(store.is_already_pushed("1303619", "IPX-540"))
            self.assertFalse(store.is_already_pushed("999999", "SSIS-001"))
            hint = store.get_feature_hint_by_number("IPX-540")
            self.assertIsNotNone(hint)
            self.assertEqual(hint["is_ltx"], 1)
            self.assertEqual(hint["has_chinese_sub"], 1)

            import time
            store.enqueue_cleanup("IPX-540", "/pt/小姐姐/IPX-540.mp4", delay_minutes=1)
            self.assertEqual(len(store.list_due_cleanups()), 0)
            due = store.list_due_cleanups(now_ts=time.time() + 120)
            self.assertEqual(len(due), 1)
            self.assertEqual(due[0]["number"], "IPX-540")
            store.mark_cleanup(due[0]["id"], "deleted")
            self.assertEqual(len(store.list_due_cleanups(now_ts=time.time() + 120)), 0)

    def test_plot_translate_off_gfriends_and_fanza_graphql(self):
        import json
        from javorganizer.scrapers.dmm import _parse_fanza_graphql_content
        from javorganizer.scrapers.gfriends import GfriendsResolver
        from javorganizer.scrapers.base import HttpClient

        # 1. plot_translate_mode="off" preserves original plot
        t_off = Translator(provider="off", plot_translate_mode="off")
        m = JavMetadata(number="START-663", title="タイトル", plot="日本語のあらすじ", plot_zh="旧译")
        m = t_off.translate_metadata(m)
        self.assertEqual(m.plot_zh, "")
        self.assertEqual(m.display_plot, "日本語のあらすじ")

        # 2. Gfriends Simplified/Traditional match
        with tempfile.TemporaryDirectory() as td:
            cache_file = Path(td) / "gfriends_tree.json"
            cache_file.write_text(
                json.dumps({"Content": {"y-Minnano": {"神木麗.jpg": "神木麗.jpg?t=1"}}}, ensure_ascii=False),
                encoding="utf-8",
            )
            gf = GfriendsResolver(Path(td), HttpClient(use_mp_proxy=False))
            self.assertIn("神木麗.jpg", gf.lookup("神木麗"))
            self.assertIn("神木麗.jpg", gf.lookup("神木丽"))

        # 3. FANZA GraphQL parser
        gql_meta = _parse_fanza_graphql_content(
            {
                "id": "1start00663",
                "title": "逆NTR全裸シルエットゲーム",
                "description": "影絵フェチの皆様お待ちかね！",
                "packageImage": {"largeUrl": "https://awsimgsrc.dmm.co.jp/pics_dig/digital/video/1start00663/1start00663pl.jpg"},
                "maker": {"name": "SODクリエイト"},
                "actresses": [{"name": "神木麗"}],
            },
            "START-663",
            "1start00663",
        )
        self.assertIsNotNone(gql_meta)
        self.assertEqual(gql_meta.plot, "影絵フェチの皆様お待ちかね！")
        self.assertEqual(gql_meta.studio, "SODクリエイト")
        self.assertEqual(gql_meta.actors[0].name, "神木麗")

    def test_crack_model_badge_toggle(self):
        from javorganizer.artwork import render_style_preview_bytes

        p_ltx = parse_file("/pt/小姐姐/MIDA-887-LTX-C.mp4")
        self.assertIsNotNone(p_ltx)
        self.assertEqual(p_ltx.crack_model, "LTX")
        self.assertEqual(p_ltx.get_watermark_badges(True), ["中字", "LTX"])
        self.assertEqual(p_ltx.get_watermark_badges(False), ["中字", "破解"])

        p_teco = parse_file("/pt/小姐姐/SSIS-123-TECO.mp4")
        self.assertIsNotNone(p_teco)
        self.assertEqual(p_teco.crack_model, "TECO")
        self.assertEqual(p_teco.get_watermark_badges(True), ["TECO"])
        self.assertEqual(p_teco.get_watermark_badges(False), ["破解"])

        p_ai = parse_file("/pt/小姐姐/ABC-123-AI破解.mp4")
        self.assertIsNotNone(p_ai)
        self.assertEqual(p_ai.crack_model, "AI")
        self.assertEqual(p_ai.get_watermark_badges(True), ["AI"])
        self.assertEqual(p_ai.get_watermark_badges(False), ["破解"])

        b_on = render_style_preview_bytes(style="pill_row", use_crack_model=True)
        b_off = render_style_preview_bytes(style="pill_row", use_crack_model=False)
        self.assertNotEqual(b_on, b_off)

    def test_engine_skips_low_res_ps_cover(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from javorganizer.scrapers.engine import ScraperEngine

        with tempfile.TemporaryDirectory() as td:
            eng = ScraperEngine(Path(td), use_mp_proxy=False)
            results = {
                "r18dev": JavMetadata(
                    number="HMN-751",
                    title="Test",
                    plot="Existing plot",
                    cover_url="https://pics.dmm.co.jp/mono/movie/adult/hmn751/hmn751ps.jpg",
                    source="r18dev",
                ),
                "dmm": JavMetadata(
                    number="HMN-751",
                    title="Test",
                    cover_url="https://pics.dmm.co.jp/digital/video/hmn00751/hmn00751pl.jpg",
                    source="dmm",
                ),
            }
            valid_resp = SimpleNamespace(
                status_code=200,
                content=b"X" * 40000,
                url="https://pics.dmm.co.jp/digital/video/hmn00751/hmn00751pl.jpg",
            )
            with patch.object(eng.client, "get", return_value=valid_resp):
                merged = eng._aggregate("HMN-751", "censored", results)
            self.assertEqual(
                merged.cover_url,
                "https://pics.dmm.co.jp/digital/video/hmn00751/hmn00751pl.jpg",
            )

    def test_dmm_now_printing_rejection_and_fallback(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from javorganizer.scrapers import dmm
        from javorganizer.scrapers.engine import ScraperEngine

        np_resp = SimpleNamespace(
            status_code=200,
            content=b"X" * 19378,
            url="https://imgsrc.dmm.com/pics/mono/movie/n/now_printing/now_printing.jpg?w=800",
        )
        self.assertTrue(dmm.is_placeholder_image_response(np_resp))

        with tempfile.TemporaryDirectory() as td:
            eng = ScraperEngine(Path(td), use_mp_proxy=False)
            results = {
                "r18dev": JavMetadata(
                    number="MIDE-612",
                    title="Test",
                    plot="Test plot",
                    cover_url="https://pics.dmm.co.jp/digital/video/mide00612/mide00612pl.jpg",
                    source="r18dev",
                ),
                "javdb": JavMetadata(
                    number="MIDE-612",
                    title="Test",
                    cover_url="https://c0.jdbstatic.com/covers/8n/8NAAa.jpg",
                    source="javdb",
                ),
            }
            with (
                patch.object(eng.client, "get", return_value=np_resp),
                patch("javorganizer.scrapers.dmm.probe_dmm_cover", return_value=""),
                patch("javorganizer.scrapers.dmm.search_amazon_jp_cover", return_value=""),
            ):
                merged = eng._aggregate("MIDE-612", "censored", results)
            self.assertEqual(merged.cover_url, "https://c0.jdbstatic.com/covers/8n/8NAAa.jpg")

    def test_javdb_filters_male_actors(self):
        from unittest.mock import patch
        from bs4 import BeautifulSoup
        from javorganizer.scrapers import javdb
        from javorganizer.scrapers.base import HttpClient

        search_html = '<div class="movie-list"><div class="item"><a class="box" href="/v/abc12"><div class="video-title"><strong>ABW-339</strong></div></a></div></div>'
        detail_html = """
        <h2 class="title"><strong class="current-title">ABW-339 Test</strong></h2>
        <nav class="panel movie-panel-info">
          <div class="panel-block"><strong>演員:</strong><span class="value">
            <a class="actor-female" href="/actors/1">涼森れむ</a><strong class="symbol female">♀</strong>
            <a href="/actors/2">小田切ジュン</a><strong class="symbol male">♂</strong>
            <a class="actor-male" href="/actors/3">藍井優太</a><strong class="symbol male">♂</strong>
          </span></div>
        </nav>
        """
        live_detail_html = """
        <h2 class="title"><strong class="current-title">ABW-339 Live</strong></h2>
        <nav class="panel movie-panel-info">
          <div class="panel-block"><strong>演員:</strong><span class="value">
            <a class="actor-female" href="/actors/KxPb">涼森れむ</a>, <a href="/actors/G955">小田切ジュン</a>, <a href="/actors/Ddd8">藍井優太</a>
          </span></div>
        </nav>
        """
        client = HttpClient(use_mp_proxy=False)
        with patch.object(
            client,
            "get_soup",
            side_effect=[
                BeautifulSoup(search_html, "lxml"),
                BeautifulSoup(detail_html, "lxml"),
                BeautifulSoup(search_html, "lxml"),
                BeautifulSoup(live_detail_html, "lxml"),
            ],
        ):
            meta = javdb.scrape(client, "ABW-339")
            meta_live = javdb.scrape(client, "ABW-339")
        self.assertIsNotNone(meta)
        self.assertEqual([a.name for a in meta.actors], ["涼森れむ"])
        self.assertIsNotNone(meta_live)
        self.assertEqual([a.name for a in meta_live.actors], ["涼森れむ"])

    def test_gfriends_alias_and_space_matching(self):
        import json
        from javorganizer.scrapers.base import HttpClient
        from javorganizer.scrapers.gfriends import GfriendsResolver

        with tempfile.TemporaryDirectory() as td:
            tree = {
                "Content": {
                    "8-DMM": {
                        "涼森れむ.jpg": "涼森れむ.jpg",
                        "河北彩花.jpg": "河北彩花.jpg",
                    }
                }
            }
            (Path(td) / "gfriends_tree.json").write_text(json.dumps(tree, ensure_ascii=False), encoding="utf-8")
            gf = GfriendsResolver(Path(td), HttpClient(use_mp_proxy=False))
            self.assertIn("涼森れむ.jpg", gf.lookup("涼森 れむ"))
            self.assertIn("河北彩花.jpg", gf.lookup("河北彩伽（河北彩花）"))

    def test_fetch_xcity_plot(self):
        from unittest.mock import patch
        from bs4 import BeautifulSoup
        from javorganizer.scrapers.base import HttpClient
        from javorganizer.scrapers.dmm import fetch_xcity_plot

        res_html = '<div><a href="/avod/detail/?id=181435">ABW-339</a></div>'
        det_html = '<html><body><h1>ABW-339 胸糞インモラルNTR</h1><p class="lead">学校の教師として働くれむの禁断ストーリー。</p></body></html>'
        client = HttpClient(use_mp_proxy=False)
        with patch.object(
            client,
            "get_soup",
            side_effect=[BeautifulSoup(res_html, "lxml"), BeautifulSoup(det_html, "lxml")],
        ):
            plot = fetch_xcity_plot(client, "ABW-339")
        self.assertIn("禁断ストーリー", plot)

    def test_javdb_amateur_stripped_prefix_match(self):
        from unittest.mock import patch
        from bs4 import BeautifulSoup
        from javorganizer.scrapers import javdb
        from javorganizer.scrapers.base import HttpClient

        search_html = '<div class="movie-list"><div class="item"><a class="box" href="/v/3MDkw"><div class="video-title"><strong>JAC-095</strong></div></a></div></div>'
        detail_html = """
        <h2 class="title"><strong class="current-title">JAC-095 妄想ちゃん</strong></h2>
        <img class="video-cover" src="https://c0.jdbstatic.com/covers/3m/3MDkw.jpg" />
        <nav class="panel movie-panel-info"></nav>
        """
        client = HttpClient(use_mp_proxy=False)
        with patch.object(
            client,
            "get_soup",
            side_effect=[BeautifulSoup(search_html, "lxml"), BeautifulSoup(detail_html, "lxml")],
        ):
            meta = javdb.scrape(client, "390JAC-095")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.number, "390JAC-095")
        self.assertEqual(meta.title, "妄想ちゃん")
        self.assertEqual(meta.cover_url, "https://c0.jdbstatic.com/covers/3m/3MDkw.jpg")

    def test_avbase_next_data_amateur(self):
        import json
        from unittest.mock import patch
        from bs4 import BeautifulSoup
        from javorganizer.scrapers import avbase
        from javorganizer.scrapers.base import HttpClient

        next_payload = {
            "props": {
                "pageProps": {
                    "work": {
                        "work_id": "550ENE-001",
                        "title": "550ENE-001 東京カンチョー01 のあちゃん(23)",
                        "min_date": "Tue Oct 26 2021 09:00:00 GMT+0900 (Japan Standard Time)",
                        "casts": [{"actor": {"name": "七碧のあ"}}],
                        "genres": [{"name": "美尻"}, {"name": "素人"}],
                        "products": [
                            {
                                "product_id": "550ENE-001",
                                "date": "Tue Oct 26 2021 09:00:00 GMT+0900 (Japan Standard Time)",
                                "image_url": "https://image.mgstage.com/images/enema/sp/550ene/001/pake-03_sp-550ene-001.jpg",
                                "maker": {"name": "ENEMA"},
                                "label": {"name": "ENEMA_L"},
                                "series": {"name": "東京カンチョー"},
                                "iteminfo": {"description": "MGS動画限定の特典映像付き"},
                                "sample_image_urls": [
                                    {"s": "https://example.com/s1.jpg", "l": "https://example.com/l1.jpg"},
                                ],
                            }
                        ],
                    }
                }
            }
        }
        html = f'<html><body><h1>550ENE-001 fallback</h1><script id="__NEXT_DATA__" type="application/json">{json.dumps(next_payload)}</script></body></html>'
        client = HttpClient(use_mp_proxy=False)
        with patch.object(client, "get_soup", return_value=BeautifulSoup(html, "lxml")):
            meta = avbase.scrape(client, "550ENE-001")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.title, "東京カンチョー01 のあちゃん(23)")
        self.assertEqual(meta.cover_url, "https://image.mgstage.com/images/enema/sp/550ene/001/pake-03_sp-550ene-001.jpg")
        self.assertEqual([a.name for a in meta.actors], ["七碧のあ"])
        self.assertEqual(meta.studio, "ENEMA")
        self.assertEqual(meta.label, "ENEMA_L")
        self.assertEqual(meta.series, "東京カンチョー")
        self.assertEqual(meta.release_date, "2021-10-26")
        self.assertEqual(meta.year, "2021")
        self.assertEqual(meta.plot, "MGS動画限定の特典映像付き")
        self.assertEqual(meta.genres, ["美尻", "素人"])
        self.assertEqual(meta.sample_images, ["https://example.com/l1.jpg"])

    def test_avbase_search_fallback_and_multi_product_merge(self):
        import json
        from unittest.mock import patch
        from bs4 import BeautifulSoup
        from javorganizer.scrapers import avbase
        from javorganizer.scrapers.base import HttpClient

        search_html = '<html><body><a href="/works/date/2026-11-12">date</a><a href="/works/prestige:ABF-399">ABF-399</a></body></html>'
        next_payload = {
            "props": {
                "pageProps": {
                    "work": {
                        "work_id": "ABF-399",
                        "title": "ヤリたいエロ尻インフルエンサー 涼森れむ",
                        "min_date": "Thu Nov 12 2026 09:00:00 GMT+0900 (Japan Standard Time)",
                        "casts": [{"actor": {"name": "涼森れむ"}}],
                        "genres": [{"name": "美尻"}],
                        "products": [
                            {
                                "source": "fanza",
                                "product_id": "118abf399",
                                "image_url": "https://pics.dmm.co.jp/mono/movie/adult/118abf399/118abf399pl.jpg",
                                "maker": {"name": "プレステージ"},
                                "label": {"name": "ABSOLUTELY FANTASIA"},
                                "series": None,
                                "iteminfo": {"director": "肩ひろし", "volume": "125"},
                            },
                            {
                                "source": "mgstage",
                                "product_id": "ABF-399",
                                "image_url": "https://image.mgstage.com/images/prestige/abf/399/pb_e_abf-399.jpg",
                                "maker": {"name": "プレステージ"},
                                "series": {"name": "ヤリたいエロ尻インフルエンサー"},
                                "iteminfo": {"description": "プレステージ専属女優『涼森 れむ』のエロ尻をとことん堪能！"},
                            },
                        ],
                    }
                }
            }
        }
        detail_html = f'<html><body><script id="__NEXT_DATA__" type="application/json">{json.dumps(next_payload)}</script></body></html>'
        client = HttpClient(use_mp_proxy=False)
        with patch.object(
            client,
            "get_soup",
            side_effect=[None, BeautifulSoup(search_html, "lxml"), BeautifulSoup(detail_html, "lxml")],
        ):
            meta = avbase.scrape(client, "ABF-399")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.director, "肩ひろし")
        self.assertEqual(meta.runtime, 125)
        self.assertEqual(meta.series, "ヤリたいエロ尻インフルエンサー")
        self.assertIn("エロ尻をとことん堪能", meta.plot)
        self.assertEqual(meta.cover_url, "https://image.mgstage.com/images/prestige/abf/399/pb_e_abf-399.jpg")

    def test_manual_rescrape_form_defaults_and_api(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        plugin = JavOrganizer.__new__(JavOrganizer)
        apis = {ep["path"]: ep for ep in plugin.get_api()}
        self.assertIn("/manual_rescrape", apis)
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[{"title": "qb（默认）", "value": "qb"}]):
            form, defaults = plugin.get_form()
        self.assertEqual(defaults["manual_rescrape_dir"], "")
        self.assertEqual(defaults["manual_rescrape_number"], "")
        self.assertTrue(defaults["manual_rescrape_refresh_artwork"])
        self.assertTrue(defaults["manual_rescrape_sync_emby"])
        self.assertFalse(defaults["manual_rescrape_run_once"])
        form_text = str(form)
        self.assertIn("manual_rescrape_dir", form_text)
        self.assertIn("manual_rescrape_run_once", form_text)

    def test_translator_title_and_plot_json_batch(self):
        import json
        from unittest.mock import patch

        tr = Translator(provider="gemini", api_key="AQ.test_key_placeholder", model="gemini-4-hydrogen", use_mp_proxy=False)
        fake_json = json.dumps({"title": "好想上的性感美臀网红 凉森玲梦", "plot": "尽情享受凉森玲梦的精彩剧情。"}, ensure_ascii=False)
        with patch.object(tr, "_translate_gemini", return_value=f"```json\n{fake_json}\n```") as mock_gem:
            with patch.object(tr, "_translate_google", side_effect=AssertionError("should not fallback")):
                t_zh, p_zh, used_ai = tr.translate_title_and_plot("ヤリたいエロ尻インフルエンサー 涼森れむ", "涼森れむのストーリー")
        self.assertTrue(used_ai)
        self.assertEqual(t_zh, "好想上的性感美臀网红 凉森玲梦")
        self.assertEqual(p_zh, "尽情享受凉森玲梦的精彩剧情。")
        mock_gem.assert_called_once()

    def test_ui_tabs_detail_page_and_logo_icon(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        icon_path = Path(__file__).resolve().parents[1] / "icons" / "javorganizer-v2.png"
        self.assertTrue(icon_path.exists())
        self.assertGreater(icon_path.stat().st_size, 10000)
        self.assertTrue(JavOrganizer.plugin_icon.endswith("/icons/javorganizer-v2.png"))

        plugin = JavOrganizer.__new__(JavOrganizer)
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[{"title": "下载器 1（默认）", "value": "下载器 1"}]):
            form, defaults = plugin.get_form()

        form_str = str(form)
        self.assertIn("VTabs", form_str)
        self.assertIn("vertical", form_str)
        self.assertIn("VWindow", form_str)
        self.assertIn("VExpansionPanels", form_str)
        self.assertIn("VPathField", form_str)
        self.assertIn("qb_downloaders", form_str)
        for tab_val in ("base_tab", "ingest_tab", "naming_tab", "scrape_ai_tab", "artwork_sub_tab", "external_tab", "mteam_tab", "offline_tab", "tools_tab"):
            self.assertIn(tab_val, form_str)
        self.assertEqual(defaults["qb_downloaders"], [])
        self.assertEqual(defaults["_exp_artwork"], [0])
        self.assertEqual(defaults["_exp_mteam"], [0, 1])
        self.assertEqual(defaults["_exp_tools"], [0])
        self.assertIn("batch_retranslate_run_once", defaults)
        self.assertIn("manual_rescrape_run_once", defaults)
        self.assertEqual(defaults["_tabs"], "base_tab")

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "history.db"
            plugin._history_db = db_path
            plugin._init_history_db()
            plugin._add_history("手动重刮", "ABF-399", "美臀网红", "/a", "/媒体库/ABF-399/ABF-399.mp4", ["中字", "LTX"], "", "成功", "源:avbase")
            page = plugin.get_page()
        page_str = str(page)
        self.assertIn("累计成功整理", page_str)
        self.assertIn("VChip", page_str)
        self.assertIn("ABF-399", page_str)

    def test_qb_downloader_selection_default_and_multi(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        import javorganizer as jmod
        from javorganizer import JavOrganizer

        qb1 = MagicMock(name="qb_8082")
        qb1.get_torrents.return_value = ([], None)
        qb2 = MagicMock(name="qb_8081")
        qb2.get_torrents.return_value = ([], None)

        fake_services = {
            "下载器 2": SimpleNamespace(type="qbittorrent", config=SimpleNamespace(default=False), instance=qb1),
            "下载器 1": SimpleNamespace(type="qbittorrent", config=SimpleNamespace(default=True), instance=qb2),
        }
        fake_helper = MagicMock()
        fake_helper.get_services.return_value = fake_services

        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._config = {"qb_downloaders": []}

        with patch.object(jmod, "DownloaderHelper", return_value=fake_helper):
            svcs = plugin._get_qb_services()
            self.assertEqual([n for n, _ in svcs], ["下载器 1"])
            self.assertIs(plugin._get_qb_instance(), qb2)

            plugin._config = {"qb_downloaders": ["下载器 2"]}
            self.assertEqual([n for n, _ in plugin._get_qb_services()], ["下载器 2"])
            self.assertIs(plugin._get_qb_instance(), qb1)

            plugin._config = {"qb_downloaders": ["不存在的qB"]}
            self.assertEqual(plugin._get_qb_services(), [])
            self.assertIsNone(plugin._get_qb_instance())

            plugin._config = {"qb_downloaders": ["下载器 1", "下载器 2"]}
            self.assertEqual([n for n, _ in plugin._get_qb_services()], ["下载器 1", "下载器 2"])

    def test_reconcile_mp_transfer_history(self):
        import sys
        import types
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch
        from javorganizer import JavOrganizer
        from app.schemas import FileItem

        fake_oper = MagicMock()
        fake_oper.get_by_src.return_value = SimpleNamespace(
            id=4617, status=False, downloader="qb", download_hash="abc123"
        )
        fake_oper_mod = types.ModuleType("app.db.transferhistory_oper")
        fake_oper_mod.TransferHistoryOper = MagicMock(return_value=fake_oper)

        fake_meta_mod = types.ModuleType("app.core.metainfo")
        fake_meta_mod.MetaInfo = MagicMock(return_value=SimpleNamespace(title="START-010"))

        class DummyMediaInfo:
            pass

        fake_ctx_mod = types.ModuleType("app.core.context")
        fake_ctx_mod.MediaInfo = DummyMediaInfo

        plugin = JavOrganizer.__new__(JavOrganizer)
        parsed = parse_file("/pt/小姐姐/START-010-LTX.mp4")
        meta = JavMetadata(number="START-010", title="Original", title_zh="彩月七绪出道作", year="2024", cover_url="https://example.com/p.jpg")
        target_item = FileItem(storage="u115", type="file", path="/媒体库/小姐姐/岛国AV/无码破解/START-010/START-010-LTX-4K.mp4")
        dest_dir = FileItem(storage="u115", type="dir", path="/媒体库/小姐姐/岛国AV/无码破解/START-010")

        with tempfile.TemporaryDirectory() as td:
            local_file = Path(td) / "START-010-LTX.mp4"
            local_file.write_bytes(b"123456")
            with patch.dict(sys.modules, {
                "app.db.transferhistory_oper": fake_oper_mod,
                "app.core.metainfo": fake_meta_mod,
                "app.core.context": fake_ctx_mod,
            }):
                ok = plugin._reconcile_mp_transfer_history(local_file, parsed, meta, target_item, dest_dir)

        self.assertTrue(ok)
        fake_oper.add_success.assert_called_once()
        kwargs = fake_oper.add_success.call_args.kwargs
        self.assertEqual(kwargs["mediainfo"].media_id, "START-010")
        self.assertIn("START-010", kwargs["mediainfo"].title)
        self.assertEqual(kwargs["transferinfo"].target_item.path, target_item.path)
        self.assertEqual(kwargs["download_hash"], "abc123")

    def test_gemini_safety_settings_and_block_reason(self):
        import sys
        import types
        from types import SimpleNamespace
        from unittest.mock import MagicMock, patch

        fake_client_inst = MagicMock()
        fake_client_inst.models.generate_content.return_value = SimpleNamespace(
            text="",
            prompt_feedback=SimpleNamespace(block_reason="PROHIBITED_CONTENT"),
            candidates=[],
        )
        fake_genai = types.ModuleType("google.genai")
        fake_genai.Client = MagicMock(return_value=fake_client_inst)
        fake_types = types.ModuleType("google.genai.types")
        fake_types.HarmCategory = SimpleNamespace(
            HARM_CATEGORY_HARASSMENT="HARASSMENT",
            HARM_CATEGORY_HATE_SPEECH="HATE",
            HARM_CATEGORY_SEXUALLY_EXPLICIT="SEXUAL",
            HARM_CATEGORY_DANGEROUS_CONTENT="DANGEROUS",
        )
        fake_types.HarmBlockThreshold = SimpleNamespace(OFF="OFF", BLOCK_NONE="BLOCK_NONE")
        fake_types.SafetySetting = lambda category, threshold: {"category": category, "threshold": threshold}
        fake_types.GenerateContentConfig = lambda safety_settings: {"safety_settings": safety_settings}
        fake_genai.types = fake_types
        fake_google = types.ModuleType("google")
        fake_google.genai = fake_genai

        tr = Translator(provider="gemini", api_key="AQ.test_key_placeholder", model="gemini-4-hydrogen", use_mp_proxy=False)
        with patch.dict(sys.modules, {"google": fake_google, "google.genai": fake_genai, "google.genai.types": fake_types}):
            out = tr._translate_gemini("test prompt")

        self.assertEqual(out, "")
        self.assertEqual(tr.last_ai_error, "blocked:PROHIBITED_CONTENT")
        call_kwargs = fake_client_inst.models.generate_content.call_args.kwargs
        self.assertIn("config", call_kwargs)
        self.assertEqual(len(call_kwargs["config"]["safety_settings"]), 4)
        self.assertTrue(all(s["threshold"] == "OFF" for s in call_kwargs["config"]["safety_settings"]))

    def test_translate_title_and_plot_google_fallback_on_block(self):
        from unittest.mock import patch

        tr = Translator(provider="gemini", api_key="AQ.test_key_placeholder", model="gemini-4-hydrogen", use_mp_proxy=False)
        with patch.object(tr, "_translate_gemini", return_value=""):
            with patch.object(tr, "_translate_google", side_effect=["兜底标题", "兜底简介"]):
                t_zh, p_zh, used_ai = tr.translate_title_and_plot("タイトル", "あらすじ", fallback_google_on_block=True)
        self.assertFalse(used_ai)
        self.assertEqual(t_zh, "兜底标题")
        self.assertEqual(p_zh, "兜底简介")

        with patch.object(tr, "_translate_gemini", return_value=""):
            with patch.object(tr, "_translate_google", side_effect=AssertionError("default must stay strict")):
                t2, p2, used2 = tr.translate_title_and_plot("タイトル", "あらすじ")
        self.assertFalse(used2)
        self.assertEqual(t2, "")
        self.assertEqual(p2, "")

    def test_local_transfer_modes_and_hardlink_fallback(self):
        import os
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "src" / "ABC-001.mp4"
            src.parent.mkdir(parents=True, exist_ok=True)
            src.write_bytes(b"video-data")

            # link -> hardlink (same inode)
            dst_link = root / "lib1" / "ABC-001.mp4"
            mode1 = JavOrganizer._transfer_local_file(src, dst_link, mode="link")
            self.assertEqual(mode1, "link")
            self.assertEqual(src.stat().st_ino, dst_link.stat().st_ino)

            # link fallback to copy on OSError
            dst_fb = root / "lib2" / "ABC-001.mp4"
            with patch.object(os, "link", side_effect=OSError(18, "Invalid cross-device link")):
                mode2 = JavOrganizer._transfer_local_file(src, dst_fb, mode="link")
            self.assertEqual(mode2, "copy")
            self.assertTrue(dst_fb.is_file())
            self.assertNotEqual(src.stat().st_ino, dst_fb.stat().st_ino)

            # softlink
            dst_sym = root / "lib3" / "ABC-001.mp4"
            mode3 = JavOrganizer._transfer_local_file(src, dst_sym, mode="softlink")
            self.assertEqual(mode3, "softlink")
            self.assertTrue(dst_sym.is_symlink())

            # move
            dst_move = root / "lib4" / "ABC-001.mp4"
            mode4 = JavOrganizer._transfer_local_file(src, dst_move, mode="move")
            self.assertEqual(mode4, "move")
            self.assertTrue(dst_move.is_file())
            self.assertFalse(src.exists())

    def test_local_organize_end_to_end_without_115(self):
        import threading
        from unittest.mock import MagicMock, patch
        import javorganizer as jmod
        from javorganizer import JavOrganizer

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            watch_dir = root / "pt"
            lib_dir = root / "media"
            watch_dir.mkdir()
            src_video = watch_dir / "START-663-UC.mp4"
            src_video.write_bytes(b"dummy-mp4")

            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root / "pdata"
            plugin._data_dir.mkdir()
            plugin._history_db = plugin._data_dir / "history.db"
            plugin._init_history_db()
            plugin._rescue_lock = threading.Lock()
            plugin._rescue_exec_lock = threading.Lock()
            plugin._rescue_inflight = set()
            plugin._mteam_store = None
            plugin._sub_finder = None
            plugin._enabled = True
            rules = f"cracked => {lib_dir}/无码破解\ncensored => {lib_dir}/有码"
            plugin._config = {
                "enabled": True,
                "target_storage": "local",
                "local_transfer_mode": "link",
                "watch_local_dirs": str(watch_dir),
                "target_115_root": str(lib_dir),
                "routing_rules": rules,
                "preserve_suffix": True,
                "sub_enabled": False,
                "watermark_enabled": False,
                "emby_refresh_enabled": False,
                "qb_auto_delete_enabled": False,
                "webhook_url": "http://example.com/should_not_fire",
            }
            fake_meta = JavMetadata(
                number="START-663",
                title="Orig",
                original_title="Orig",
                title_zh="本地整理测试标题",
                plot_zh="本地整理测试简介",
                source="dmm",
                sources_used=["dmm"],
            )
            fake_sc = MagicMock(side_effect=AssertionError("StorageChain must not be called in local mode"))
            with patch.object(plugin, "_scrape_and_translate", return_value=fake_meta), \
                 patch.object(plugin, "_reconcile_mp_transfer_history", return_value=False), \
                 patch.object(jmod, "StorageChain", fake_sc):
                res = plugin._direct_transfer_local_file(src_video)

            self.assertTrue(res.get("success"))
            self.assertEqual(res.get("storage"), "local")
            expected_video = lib_dir / "无码破解" / "START-663" / "START-663-UC.mp4"
            expected_nfo = lib_dir / "无码破解" / "START-663" / "START-663-UC.nfo"
            self.assertTrue(expected_video.is_file())
            self.assertEqual(src_video.stat().st_ino, expected_video.stat().st_ino)
            self.assertTrue(expected_nfo.is_file())
            nfo_text = expected_nfo.read_text(encoding="utf-8")
            self.assertIn("本地整理测试标题", nfo_text)
            self.assertIn("本地整理测试简介", nfo_text)
            rows = plugin._get_history(limit=10)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["entry_type"], "本地整理")
            self.assertEqual(rows[0]["status"], "成功")

    def test_local_manual_rescrape_without_115(self):
        from unittest.mock import MagicMock, patch
        import javorganizer as jmod
        from javorganizer import JavOrganizer

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            movie_dir = root / "media" / "ABF-399"
            movie_dir.mkdir(parents=True)
            (movie_dir / "ABF-399-C.mp4").write_bytes(b"dummy")

            import threading
            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root / "pdata"
            plugin._data_dir.mkdir()
            plugin._history_db = plugin._data_dir / "history.db"
            plugin._init_history_db()
            plugin._manual_rescrape_lock = threading.Lock()
            plugin._enabled = True
            plugin._config = {
                "enabled": True,
                "target_storage": "local",
                "emby_refresh_enabled": False,
                "watermark_enabled": False,
            }
            plugin._scraper = MagicMock()
            plugin._scraper.scrape.return_value = JavMetadata(
                number="ABF-399", title="Orig", title_zh="本地重刮新标题", plot="Orig plot", source="avbase", sources_used=["avbase"]
            )
            plugin._translator = MagicMock()
            plugin._translator.provider = "gemini"
            plugin._translator.plot_translate_mode = "follow_ai"
            plugin._translator.translate_text.return_value = "本地重刮新标题"
            plugin._translator.translate_plot.return_value = "本地重刮新简介"

            with patch.object(jmod, "StorageChain", side_effect=AssertionError("must not call 115")):
                res = plugin.run_manual_rescrape_dirs(str(movie_dir), refresh_artwork=False, sync_emby=False)

            self.assertTrue(res.get("success"))
            self.assertEqual(res.get("ok"), 1)
            nfo_file = movie_dir / "ABF-399-C.nfo"
            self.assertTrue(nfo_file.is_file())
            self.assertIn("本地重刮新标题", nfo_file.read_text(encoding="utf-8"))

    def test_local_ui_defaults_and_service_registration(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._enabled = True
        plugin._config = {
            "target_storage": "local",
            "cloud115_enabled": False,
            "local_watch_enabled": True,
            "local_watch_interval": 3,
            "qb_auto_delete_enabled": False,
        }
        with patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]):
            form, defaults = plugin.get_form()
        form_str = str(form)
        self.assertIn("target_storage", form_str)
        self.assertIn("local_transfer_mode", form_str)
        self.assertIn("local_watch_enabled", form_str)
        self.assertIn("local_watch_run_once", form_str)
        self.assertEqual(defaults["target_storage"], "u115")
        self.assertEqual(defaults["local_transfer_mode"], "link")
        self.assertFalse(defaults["local_watch_enabled"])
        svcs = plugin.get_service()
        svc_ids = [s["id"] for s in svcs]
        self.assertIn("JavOrganizerLocalWatch", svc_ids)
        self.assertNotIn("JavOrganizer115Watch", svc_ids)

    def test_amateur_dmm_low_res_cover_prefers_avbase_hd(self):
        from unittest.mock import patch
        from javorganizer.scrapers.engine import ScraperEngine

        with tempfile.TemporaryDirectory() as td:
            eng = ScraperEngine(cache_dir=Path(td), use_mp_proxy=False, enabled_sources=["r18dev", "dmm", "javbus", "javdb", "avbase"])
            m_r18 = JavMetadata(
                number="POW-040",
                title="べりさ 2",
                plot="orig plot",
                cover_url="https://pics.dmm.co.jp/digital/amateur/pow040/pow040jp.jpg",
                poster_url="https://pics.dmm.co.jp/digital/amateur/pow040/pow040js.jpg",
                source="r18dev",
                sources_used=["r18dev"],
            )
            m_jb = None
            m_db = JavMetadata(
                number="POW-040",
                title="べりさ 2",
                cover_url="https://c0.jdbstatic.com/covers/xx/POW040.jpg",
                source="javdb",
                sources_used=["javdb"],
            )
            m_av = JavMetadata(
                number="POW-040",
                title="べりさ 2",
                cover_url="https://image.mgstage.com/images/hoihoiz/sp/420pow/040/pake-03_sp-420pow-040.jpg",
                source="avbase",
                sources_used=["avbase"],
            )

            def fake_call(src, number):
                return {"r18dev": m_r18, "dmm": None, "javbus": m_jb, "javdb": m_db, "avbase": m_av}.get(src)

            with patch.object(eng, "_call_source", side_effect=fake_call):
                meta = eng.scrape(parse_file("/pt/POW-040.mp4"), force_refresh=True)

        self.assertIsNotNone(meta)
        self.assertEqual(meta.cover_url, "https://image.mgstage.com/images/hoihoiz/sp/420pow/040/pake-03_sp-420pow-040.jpg")
        self.assertEqual(meta.poster_url, "")
        self.assertIn("avbase", meta.sources_used)

    def test_artwork_rejects_tiny_poster_and_crops_square_to_2_3(self):
        from unittest.mock import patch
        from PIL import Image
        from javorganizer.artwork import crop_poster_from_cover, generate_artwork_files

        # Square 300x300 cover must center-crop to vertical ~2:3 (202x300)
        sq = Image.new("RGB", (300, 300), (10, 20, 30))
        cropped_sq = crop_poster_from_cover(sq)
        self.assertEqual(cropped_sq.size, (202, 300))

        # Tiny 150x150 poster_url must be rejected in favor of 900x506 HD cover crop -> >= 360px vertical poster
        hd_cover = Image.new("RGB", (900, 506), (20, 40, 80))
        tiny_poster = Image.new("RGB", (150, 150), (80, 20, 20))
        with tempfile.TemporaryDirectory() as td:
            with patch("javorganizer.artwork.download_image", side_effect=[hd_cover, tiny_poster]):
                saved = generate_artwork_files(
                    out_dir=Path(td),
                    stem="POW-040",
                    cover_url="https://example.com/hd.jpg",
                    poster_url="https://example.com/tiny.jpg",
                    badges=["LTX"],
                    watermark_enabled=True,
                )
            with Image.open(saved["poster"]) as out_p:
                w, h = out_p.size
                self.assertGreaterEqual(w, 360)
                self.assertGreater(h, w * 1.45)

        # Slightly-tall 631x758 (h/w=1.20, e.g. SIRO-1736) or 396x472 (JAC-068) must center-crop to ~2:3
        wide_poster = Image.new("RGB", (631, 758), (30, 50, 70))
        with tempfile.TemporaryDirectory() as td:
            with patch("javorganizer.artwork.download_image", side_effect=[hd_cover, wide_poster]):
                saved2 = generate_artwork_files(
                    out_dir=Path(td),
                    stem="SIRO-1736",
                    cover_url="https://example.com/hd.jpg",
                    poster_url="https://example.com/wide_poster.jpg",
                    badges=["中字", "LTX"],
                    watermark_enabled=True,
                )
            with Image.open(saved2["poster"]) as out_p2:
                w2, h2 = out_p2.size
                self.assertGreaterEqual(h2 / w2, 1.45)

    def test_dmm_placeholder_cover_does_not_block_avbase_hd(self):
        from unittest.mock import MagicMock, patch
        from javorganizer.scrapers.engine import ScraperEngine

        with tempfile.TemporaryDirectory() as td:
            eng = ScraperEngine(cache_dir=Path(td), use_mp_proxy=False, enabled_sources=["r18dev", "dmm", "javbus", "javdb", "avbase"])
            m_r18 = JavMetadata(
                number="POW-040",
                title="べりさ 2",
                plot="orig plot",
                cover_url="http://pics.dmm.co.jp/digital/amateur/pow040/pow040jp.jpg",
                source="r18dev",
                sources_used=["r18dev"],
            )
            m_dmm = JavMetadata(
                number="POW-040",
                title="べりさ 2",
                plot="orig plot",
                cover_url="https://pics.dmm.co.jp/digital/video/pow040/pow040pl.jpg",
                source="dmm",
                sources_used=["dmm"],
            )
            m_av = JavMetadata(
                number="POW-040",
                title="べりさ 2",
                cover_url="https://image.mgstage.com/images/hoihoiz/sp/420pow/040/pake-03_sp-420pow-040.jpg",
                source="avbase",
                sources_used=["avbase"],
            )

            def fake_call(src, number):
                return {"r18dev": m_r18, "dmm": m_dmm, "avbase": m_av}.get(src)

            with patch.object(eng, "_call_source", side_effect=fake_call), \
                 patch.object(eng.client, "get", return_value=MagicMock(status_code=200, url="https://pics.dmm.co.jp/now_printing.jpg", content=b"tiny")):
                meta = eng.scrape(parse_file("/pt/POW-040.mp4"), force_refresh=True)

        self.assertIsNotNone(meta)
        self.assertEqual(meta.cover_url, "https://image.mgstage.com/images/hoihoiz/sp/420pow/040/pake-03_sp-420pow-040.jpg")
        self.assertEqual(meta.plot, "orig plot")
        self.assertIn("avbase", meta.sources_used)

    def test_avbase_amateur_numeric_prefix_fallback(self):
        import json
        from unittest.mock import MagicMock
        from bs4 import BeautifulSoup
        from javorganizer.scrapers import avbase

        next_data = {
            "props": {
                "pageProps": {
                    "work": {
                        "title": "390JAC-068 真由美",
                        "min_date": "2020-01-10",
                        "casts": [{"actor": {"name": "真由美"}}],
                        "genres": [{"name": "素人"}],
                        "products": [
                            {
                                "source": "mgstage",
                                "image_url": "https://image.mgstage.com/images/jackson/sp/390jac/068/pake-03_sp-390jac-068.jpg",
                                "iteminfo": {"description": "素人作品详细剧情简介文本", "volume": "120分"},
                            }
                        ],
                    }
                }
            }
        }
        valid_html = f"<html><body><h1>390JAC-068 真由美</h1><script id='__NEXT_DATA__' type='application/json'>{json.dumps(next_data)}</script></body></html>"

        def fake_get_soup(url, **kwargs):
            if url.endswith("/390JAC-068"):
                return BeautifulSoup(valid_html, "lxml")
            return None

        client = MagicMock()
        client.get_soup.side_effect = fake_get_soup
        meta = avbase.scrape(client, "JAC-068")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.number, "JAC-068")
        self.assertEqual(meta.title, "真由美")
        self.assertEqual(meta.cover_url, "https://image.mgstage.com/images/jackson/sp/390jac/068/pake-03_sp-390jac-068.jpg")
        self.assertEqual(meta.plot, "素人作品详细剧情简介文本")

    def test_bluray_bdrip_with_jav_id_parsed(self):
        p_full = parse_file("/pt/小姐姐/STARBD-409/STARBD-409.BDRip.LTX.mp4")
        self.assertIsNotNone(p_full)
        self.assertEqual(p_full.number, "STARBD-409")
        self.assertEqual(p_full.category, "censored")
        self.assertTrue(p_full.is_ltx)
        self.assertTrue(p_full.is_cracked)

        # Even without parent directory context, explicit hyphenated JAV ID must parse
        p_bare = parse_file("STARBD-409.BDRip.LTX.mp4")
        self.assertIsNotNone(p_bare)
        self.assertEqual(p_bare.number, "STARBD-409")
        self.assertTrue(p_bare.is_ltx)

        # Regular movies with BDRip/BluRay must remain ignored
        self.assertIsNone(parse_file("/pt/电影/Matrix.1999.1080p.BDRip.x264.mkv"))

    def test_avbase_leading_zero_amateur_fallback(self):
        import json
        from unittest.mock import MagicMock
        from bs4 import BeautifulSoup
        from javorganizer.scrapers import avbase

        next_data = {
            "props": {
                "pageProps": {
                    "work": {
                        "title": "259LUXU-593 ラグジュTV 608",
                        "min_date": "2016-05-01",
                        "products": [
                            {
                                "source": "mgstage",
                                "image_url": "https://image.mgstage.com/images/luxutv/sp/259luxu/593/pake-03_sp-259luxu-593.jpg",
                                "iteminfo": {"description": "LUXU 608 简介文本", "volume": "60分"},
                            }
                        ],
                    }
                }
            }
        }
        search_html = "<html><body><a href='/works/mgstage:259LUXU-593'>259LUXU-593</a></body></html>"
        detail_html = f"<html><body><h1>259LUXU-593 ラグジュTV 608</h1><script id='__NEXT_DATA__' type='application/json'>{json.dumps(next_data)}</script></body></html>"

        def fake_get_soup(url, **kwargs):
            if url.endswith("/works?q=LUXU-593"):
                return BeautifulSoup(search_html, "lxml")
            if url.endswith("/works/mgstage:259LUXU-593"):
                return BeautifulSoup(detail_html, "lxml")
            return None

        client = MagicMock()
        client.get_soup.side_effect = fake_get_soup
        meta = avbase.scrape(client, "LUXU-0593")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.number, "LUXU-0593")
        self.assertEqual(meta.title, "ラグジュTV 608")
        self.assertEqual(meta.cover_url, "https://image.mgstage.com/images/luxutv/sp/259luxu/593/pake-03_sp-259luxu-593.jpg")

    def test_stranded_rescue_skips_fresh_and_retries_old_with_cooldown(self):
        import os
        import threading
        import time as _t
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            watch_dir = root / "pt"
            watch_dir.mkdir()
            fresh_file = watch_dir / "ABC-101-LTX.mp4"
            old_file = watch_dir / "STARBD-409.BDRip.LTX.mp4"
            fresh_file.write_bytes(b"fresh")
            old_file.write_bytes(b"old")
            old_ts = _t.time() - 1200.0
            os.utime(old_file, (old_ts, old_ts))

            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root / "pdata"
            plugin._data_dir.mkdir()
            plugin._history_db = plugin._data_dir / "history.db"
            plugin._init_history_db()
            plugin._rescue_lock = threading.Lock()
            plugin._rescue_exec_lock = threading.Lock()
            plugin._stranded_rescue_lock = threading.Lock()
            plugin._rescue_inflight = set()
            plugin._rescue_fail_ts = {}
            plugin._mteam_store = None
            plugin._scraper = object()
            plugin._translator = object()
            plugin._enabled = True
            plugin._config = {
                "enabled": True,
                "target_storage": "u115",
                "watch_local_dirs": str(watch_dir),
                "local_watch_enabled": False,
                "cloud115_enabled": False,
                "mteam_enabled": False,
                "qb_auto_delete_enabled": False,
            }

            self.assertNotIn("JavOrganizerStrandedRescue", [s["id"] for s in plugin.get_service()])
            plugin._config["stranded_rescue_enabled"] = True
            svcs = plugin.get_service()
            self.assertIn("JavOrganizerStrandedRescue", [s["id"] for s in svcs])

            calls = []

            def fake_transfer(fp):
                sp = str(fp)
                calls.append(sp)
                plugin._rescue_fail_ts[sp] = _t.time()
                return {"success": False, "reason": "no_online_meta"}

            with patch.object(plugin, "_direct_transfer_local_file", side_effect=fake_transfer):
                res1 = plugin.run_stranded_rescue(min_age_sec=600.0, retry_cooldown_sec=1800.0)
                self.assertEqual(res1["scanned"], 1)
                self.assertEqual(res1["failed"], 1)
                self.assertEqual(calls, [str(old_file)])

                # Second run within cooldown must skip old_file (0 scanned)
                res2 = plugin.run_stranded_rescue(min_age_sec=600.0, retry_cooldown_sec=1800.0)
                self.assertEqual(res2["scanned"], 0)
                self.assertEqual(len(calls), 1)

    def test_custom_naming_actress_folder_and_multi_actor(self):
        from javorganizer.models import ActorInfo

        parsed = parse_file("/pt/小姐姐/SSIS-001-LTX-C.mp4")
        # 1 actress -> {actor}/{number}
        m1 = JavMetadata(
            number="SSIS-001",
            title="Orig",
            title_zh="危险字符:A/B*C?",
            year="2023",
            studio="S1 NO.1 STYLE",
            actors=[ActorInfo(name="三上悠亚")],
        )
        folder1, file1, rel1 = build_target_paths(
            parsed,
            meta=m1,
            library_root="/媒体库/小姐姐/岛国AV/无码破解",
            folder_template="{actor}/{number}",
            file_template="{number}{suffix} {title}",
        )
        self.assertEqual(folder1, "/媒体库/小姐姐/岛国AV/无码破解/三上悠亚/SSIS-001")
        self.assertEqual(file1, "/媒体库/小姐姐/岛国AV/无码破解/三上悠亚/SSIS-001/SSIS-001-LTX-C 危险字符 A B C.mp4")
        self.assertEqual(rel1, "三上悠亚/SSIS-001/SSIS-001-LTX-C 危险字符 A B C.mp4")

        # 3 actresses <= threshold(3) -> first actress; 4 actresses > threshold(3) -> 多人合演
        m3 = JavMetadata(number="SSIS-001", actors=[ActorInfo(name="女优A"), ActorInfo(name="女优B"), ActorInfo(name="女优C")])
        f3, _, _ = build_target_paths(parsed, meta=m3, folder_template="{actor}/{number}", multi_actor_threshold=3)
        self.assertTrue(f3.endswith("/女优A/SSIS-001"))

        m4 = JavMetadata(number="SSIS-001", actors=[ActorInfo(name=n) for n in ("A", "B", "C", "D")])
        f4, _, _ = build_target_paths(parsed, meta=m4, folder_template="{actor}/{number}", multi_actor_threshold=3)
        self.assertTrue(f4.endswith("/多人合演/SSIS-001"))
        f4_t0, _, _ = build_target_paths(parsed, meta=m4, folder_template="{actor}/{number}", multi_actor_threshold=0)
        self.assertTrue(f4_t0.endswith("/A/SSIS-001"))

        # Empty actors -> 佚名; {actor} inside routing_rules
        m0 = JavMetadata(number="SSIS-001", actors=[])
        f0, _, _ = build_target_paths(parsed, meta=m0, folder_template="{actor}/{number}", unknown_actor="未知女优")
        self.assertTrue(f0.endswith("/未知女优/SSIS-001"))

        fr, _, _ = build_target_paths(
            parsed,
            meta=m1,
            raw_rules="cracked => /媒体库/小姐姐/岛国AV/无码破解/{actor}",
            folder_template="{number}",
        )
        self.assertEqual(fr, "/媒体库/小姐姐/岛国AV/无码破解/三上悠亚/SSIS-001")

    def test_custom_naming_backwards_compat_and_ui_defaults(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        parsed = parse_file("/pt/小姐姐/START-663-UC.mp4")
        f_def, p_def, _ = build_target_paths(parsed)
        self.assertEqual(f_def, "/媒体库/小姐姐/岛国AV/无码破解/START-663")
        self.assertEqual(p_def, "/媒体库/小姐姐/岛国AV/无码破解/START-663/START-663-UC.mp4")

        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._enabled = True
        plugin._config = {}
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=[]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]):
            form, defaults = plugin.get_form()
        form_str = str(form)
        self.assertIn("naming_tab", form_str)
        self.assertIn("folder_template", form_str)
        self.assertIn("file_template", form_str)
        self.assertEqual(defaults["folder_template"], "{number}")
        self.assertEqual(defaults["file_template"], "{stem}")
        self.assertEqual(defaults["unknown_actor"], "佚名")
        self.assertEqual(defaults["multi_actor_threshold"], 3)
        self.assertEqual(defaults["multi_actor_label"], "多人合演")

    def test_mteam_rate_limit_raises_and_preserves_cursor(self):
        import threading
        from unittest.mock import MagicMock, patch
        from javorganizer import JavOrganizer
        from javorganizer.mteam import MTeamClient, MTeamRateLimitError, MTeamStore

        resp_code4 = MagicMock(status_code=200)
        resp_code4.json.return_value = {"code": 4, "message": "請求過於頻繁"}
        with patch("javorganizer.mteam.requests.post", return_value=resp_code4):
            with self.assertRaises(MTeamRateLimitError):
                MTeamClient.search_adult(apikey="k", domain="m-team.cc", keyword="LTX", page_number=11)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root
            plugin._history_db = root / "history.db"
            plugin._init_history_db()
            plugin._mteam_lock = threading.Lock()
            plugin._mteam_store = MTeamStore(root / "mteam.db")
            plugin._mteam_store.set_state("next_page:ltx", "11")
            plugin._mteam_page_delay = 0.0
            plugin._enabled = True
            plugin._config = {"enabled": True, "mteam_keyword": "LTX", "mteam_max_pages": 20, "mteam_min_free_gb": 0}

            fake_qb = MagicMock()
            fake_qb.get_torrents.return_value = ([], None)

            def fake_search(apikey, domain, keyword, page_number, page_size, proxies):
                if page_number == 1:
                    return [], 17
                raise MTeamRateLimitError("code=4 請求過於頻繁")

            with patch.object(plugin, "_get_mteam_site_config", return_value=("k", "m-team.cc", False)), \
                 patch.object(plugin, "_get_qb_services", return_value=[("qb", fake_qb)]), \
                 patch("javorganizer.mteam.MTeamClient.search_adult", side_effect=fake_search), \
                 patch("shutil.disk_usage", return_value=MagicMock(free=500 * 1024**3)):
                # When page 1 returns empty, break occurs cleanly; test page 1 has dup item, page 11 hits rate limit
                pass

            def fake_search_dup_then_rl(apikey, domain, keyword, page_number, page_size, proxies):
                if page_number == 1:
                    return [{"id": "1", "name": "ABC-001", "status": {"discount": "FREE", "seeders": 10}, "size": 1024**3}], 17
                raise MTeamRateLimitError("code=4 請求過於頻繁")

            plugin._mteam_store.record_pushed(torrent_id="1", number="ABC-001", status="done")
            with patch.object(plugin, "_get_mteam_site_config", return_value=("k", "m-team.cc", False)), \
                 patch.object(plugin, "_get_qb_services", return_value=[("qb", fake_qb)]), \
                 patch("javorganizer.mteam.MTeamClient.search_adult", side_effect=fake_search_dup_then_rl), \
                 patch("shutil.disk_usage", return_value=MagicMock(free=500 * 1024**3)):
                res = plugin.run_mteam_batch(dry_run=False)
            self.assertTrue(res["rate_limited"])
            self.assertEqual(res["next_page"], 11)
            self.assertEqual(plugin._mteam_store.get_state("next_page:ltx"), "11")

    def test_mteam_persistent_page_cursor_resumes_and_wraps(self):
        import threading
        from unittest.mock import MagicMock, patch
        from javorganizer import JavOrganizer
        from javorganizer.mteam import MTeamStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root
            plugin._history_db = root / "history.db"
            plugin._init_history_db()
            plugin._mteam_lock = threading.Lock()
            plugin._mteam_store = MTeamStore(root / "mteam.db")
            plugin._mteam_store.set_state("next_page:ltx", "11")
            plugin._mteam_store.record_pushed(torrent_id="1", number="DUP-001", status="done")
            plugin._mteam_page_delay = 0.0
            plugin._enabled = True
            plugin._config = {"enabled": True, "mteam_keyword": "LTX", "mteam_max_pages": 20, "mteam_min_free_gb": 0, "mteam_batch_limit": 5}

            fake_qb = MagicMock()
            fake_qb.get_torrents.return_value = ([], None)
            called_pages = []

            def fake_search(apikey, domain, keyword, page_number, page_size, proxies):
                called_pages.append(page_number)
                return [{"id": f"d{page_number}", "name": "DUP-001", "status": {"discount": "FREE", "seeders": 10}, "size": 1024**3}], 16

            with patch.object(plugin, "_get_mteam_site_config", return_value=("k", "m-team.cc", False)), \
                 patch.object(plugin, "_get_qb_services", return_value=[("qb", fake_qb)]), \
                 patch("javorganizer.mteam.MTeamClient.search_adult", side_effect=fake_search), \
                 patch("shutil.disk_usage", return_value=MagicMock(free=500 * 1024**3)):
                res1 = plugin.run_mteam_batch(dry_run=False)
                # Should scan [1, 11, 12, 13, 14] (5 pages max per run), skipping 2..10, and advance cursor to 15
                self.assertEqual(called_pages, [1, 11, 12, 13, 14])
                self.assertEqual(res1["next_page"], 15)

                called_pages.clear()
                res2 = plugin.run_mteam_batch(dry_run=False)
                # Next run scans [1, 15, 16] and wraps back to 1 on reaching total_pages=16
                self.assertEqual(called_pages, [1, 15, 16])
                self.assertEqual(res2["next_page"], 1)

    def test_naming_live_preview_expressions(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._enabled = True
        plugin._config = {}
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=[]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]):
            form, _ = plugin.get_form()

        alerts = []

        def _walk(node):
            if isinstance(node, list):
                for item in node:
                    _walk(item)
            elif isinstance(node, dict):
                if node.get("component") == "VAlert" and isinstance((node.get("props") or {}).get("text"), str):
                    alerts.append(node["props"])
                for k in ("content",):
                    if k in node:
                        _walk(node[k])

        _walk(form)
        self.assertEqual(len(alerts), 4)
        for pr in alerts:
            expr = pr["text"]
            self.assertTrue(expr.startswith("{{ ") and expr.endswith(" }}"))
            self.assertIn("const m = model", expr)
            self.assertIn("m.folder_template", expr)
            self.assertIn("m.file_template", expr)
            self.assertIn("m.multi_actor_threshold", expr)
            self.assertIn("m.unknown_actor", expr)

    def test_junk_ad_file_detection(self):
        from javorganizer.cloud115 import is_junk_ad_file

        self.assertTrue(is_junk_ad_file("(_1024社区最新地址.mht", 503710))
        self.assertTrue(is_junk_ad_file("(_1024社区免翻墙网址.chm", 11971))
        self.assertTrue(is_junk_ad_file("(_1024手机发布器.apk", 1368443))
        self.assertTrue(is_junk_ad_file("(_ 最新bt合集发布}.mht", 1004753))
        self.assertTrue(is_junk_ad_file("98堂最新防走失网址.txt", 1024))
        self.assertTrue(is_junk_ad_file("1024宣传片.mp4", 15 * 1024 * 1024))
        self.assertTrue(is_junk_ad_file("社 區 最 新 情 報.mp4", 15089802))
        self.assertTrue(is_junk_ad_file("台湾uu美少女直播 20年信誉保证服务全球.mp4", 13890047))
        self.assertTrue(is_junk_ad_file("最 新 位 址 獲 取：489155.com 收藏不迷路.txt", 136))
        self.assertTrue(is_junk_ad_file("聚 合 全 網 H 直 播.html", 145))
        self.assertTrue(is_junk_ad_file("三国志H版HH.22HY.CC.mp4", 1769855))
        self.assertTrue(is_junk_ad_file("斗罗大陆18禁成人游戏--小舞归来.txt", 19))

        # Protected library files must NEVER be treated as junk
        self.assertFalse(is_junk_ad_file("SSDV-19-流出-poster.jpg", 87414))
        self.assertFalse(is_junk_ad_file("SSDV-19-流出-fanart.jpg", 179126))
        self.assertFalse(is_junk_ad_file("SSDV-19-流出-thumb.jpg", 180158))
        self.assertFalse(is_junk_ad_file("SSDV-19-流出.mp4", 2138003483))
        self.assertFalse(is_junk_ad_file("SSDV-19-流出.mp4", 40 * 1024 * 1024))
        self.assertFalse(is_junk_ad_file("CAWD-992.nfo", 2717))
        self.assertFalse(is_junk_ad_file("CAWD-992.chs.srt", 36298))

    def test_multipart_underscore_parsing(self):
        p1 = parse_file("/云下载/www.98T.la@FC2-PPV-3825293_1.MP4")
        p5 = parse_file("/云下载/www.98T.la@FC2-PPV-3825293_5.MP4")
        self.assertEqual(p1.number, "FC2-PPV-3825293")
        self.assertEqual(p1.part_suffix, "-CD1")
        self.assertEqual(p1.output_stem, "FC2-PPV-3825293-CD1")
        self.assertEqual(p5.part_suffix, "-CD5")
        self.assertEqual(p5.output_stem, "FC2-PPV-3825293-CD5")

        k2 = parse_file("/云下载/www.98T.la@KAVR-512_2_8k.mp4")
        self.assertEqual(k2.number, "KAVR-512")
        self.assertEqual(k2.part_suffix, "-CD2")
        self.assertEqual(k2.output_stem, "KAVR-512-8K-CD2")

        # Must NOT misparse normal hyphenated IDs, 1pondo _001, or restored files
        self.assertEqual(parse_file("/pt/MD-0123-1.mp4").part_suffix, "")
        self.assertEqual(parse_file("/云下载/1pondo 010123_001.mp4").part_suffix, "")
        self.assertEqual(parse_file("/pt/MXGS-158AI.2026.1080p_restored_LTX.mp4").part_suffix, "")
        self.assertEqual(parse_file("/pt/SSIS-586-U.ltx.mp4").part_suffix, "")

    def test_ai_refusal_fallback(self):
        from unittest.mock import MagicMock, patch
        from javorganizer.translator import is_ai_refusal

        refusal = "抱歉，我无法完成此翻译。根据安全准则，我不能生成或处理极端露骨的色情内容。"
        self.assertTrue(is_ai_refusal(refusal))
        self.assertTrue(is_ai_refusal("I'm sorry, I cannot translate explicit sexual content."))
        self.assertFalse(is_ai_refusal("下课回家的芭蕾女孩与老师的故事"))

        t = Translator(provider="gemini", api_key="dummy-key", model="gemini-4-hydrogen")
        with patch.object(t, "_translate_gemini", return_value="") as mock_gem, \
             patch.object(t, "_translate_google", return_value="安全的谷歌译文"):
            # Simulate _translate_gemini returning "" on safety refusal inside translate_text & translate_title_and_plot
            out = t.translate_text("バレリーナタイトル", kind="title")
            self.assertEqual(out, "安全的谷歌译文")
            t_zh, p_zh, used_ai = t.translate_title_and_plot("バレリーナタイトル", fallback_google_on_block=True)
            self.assertEqual(t_zh, "安全的谷歌译文")
            self.assertFalse(used_ai)
            self.assertGreaterEqual(mock_gem.call_count, 2)

        # Also test direct refusal rejection inside _translate_gemini when SDK returns refusal text
        fake_resp = MagicMock(text=refusal)
        fake_client = MagicMock()
        fake_client.models.generate_content.return_value = fake_resp
        fake_genai = MagicMock(Client=MagicMock(return_value=fake_client))
        with patch.dict("sys.modules", {"google": MagicMock(genai=fake_genai), "google.genai": fake_genai, "httpx": MagicMock()}):
            res = t._translate_gemini("translate")
            self.assertEqual(res, "")
            self.assertEqual(t.last_ai_error, "safety_refusal")

    def test_cloud115_matches_qb_mteam_enrichment_and_reroutes_on_sub(self):
        from unittest.mock import MagicMock, patch
        from app.schemas import FileItem
        from javorganizer import JavOrganizer
        from javorganizer.mteam import MTeamStore
        from javorganizer.models import SubtitleResult

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root
            plugin._history_db = root / "history.db"
            plugin._init_history_db()
            plugin._mteam_store = MTeamStore(root / "mteam.db")
            plugin._mteam_store.record_pushed(torrent_id="999", number="CAWD-992", is_ltx=True, is_cracked=True, status="done")
            plugin._enabled = True
            plugin._config = {
                "target_storage": "u115",
                "target_115_root": "/媒体库/小姐姐/岛国AV/有码",
                "sub_enabled": True,
                "sub_auto_badge": True,
                "mirror_local_media": False,
                "emby_refresh_enabled": False,
                "watermark_enabled": False,
            }
            plugin._scraper = MagicMock()
            plugin._translator = MagicMock()
            meta = JavMetadata(number="CAWD-992", title="orig", title_zh="测试片名", source="r18dev")
            plugin._scrape_and_translate = MagicMock(return_value=meta)
            plugin._send_webhook = MagicMock()

            fake_sub_finder = MagicMock()
            sub_tmp_a = root / "CAWD-992-LTX.chs.srt"
            sub_tmp_a.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")
            fake_sub_finder.find_and_prepare.return_value = SubtitleResult(local_path=sub_tmp_a, language="chs", source="thunder")
            plugin._sub_finder = fake_sub_finder

            # Case A: LTX record exists in mteam.db -> 115 transfer enrichment & paths match qB exactly
            parsed_ltx = plugin._enrich_parsed_from_mteam(parse_file("/云下载/www.98T.la@CAWD-992.mp4"))
            qb_folder, qb_file, _ = build_target_paths(parsed_ltx, default_root="/媒体库/小姐姐/岛国AV/有码", meta=meta)
            self.assertTrue(parsed_ltx.is_ltx)
            self.assertEqual(qb_folder, "/媒体库/小姐姐/岛国AV/无码破解/CAWD-992")
            self.assertEqual(qb_file, "/媒体库/小姐姐/岛国AV/无码破解/CAWD-992/CAWD-992-LTX.mp4")

            ltx_dir = FileItem(storage="u115", type="dir", path=qb_folder + "/", name="CAWD-992", fileid="d0")
            ltx_vid = FileItem(storage="u115", type="file", path=qb_file, name="CAWD-992-LTX.mp4", fileid="f0")
            with patch("javorganizer.StorageChain", return_value=MagicMock()):
                final_a = plugin._post_process_item(
                    entry_type="115转存",
                    parsed=parse_file("/云下载/www.98T.la@CAWD-992.mp4"),
                    source_video=None,
                    target_item=ltx_vid,
                    target_diritem=ltx_dir,
                )
            self.assertEqual(final_a, qb_file)

            # Case B: Regular censored movie NOT in mteam.db -> Thunder finds sub -> re-routes to 有码中字
            parsed_plain = parse_file("/云下载/www.98T.la@SSIS-123.mp4")
            self.assertFalse(parsed_plain.is_ltx)
            meta_b = JavMetadata(number="SSIS-123", title="orig2", title_zh="测试片名2", source="r18dev")
            plugin._scrape_and_translate = MagicMock(return_value=meta_b)
            sub_tmp_b = root / "SSIS-123.chs.srt"
            sub_tmp_b.write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")
            fake_sub_finder.find_and_prepare.return_value = SubtitleResult(local_path=sub_tmp_b, language="chs", source="thunder")

            old_dir = FileItem(storage="u115", type="dir", path="/媒体库/小姐姐/岛国AV/有码/SSIS-123/", name="SSIS-123", fileid="d1")
            vid = FileItem(storage="u115", type="file", path="/媒体库/小姐姐/岛国AV/有码/SSIS-123/SSIS-123.mp4", name="SSIS-123.mp4", fileid="f1", size=1024**3)
            new_dir = FileItem(storage="u115", type="dir", path="/媒体库/小姐姐/岛国AV/有码中字/SSIS-123/", name="SSIS-123", fileid="d2")
            new_vid = FileItem(storage="u115", type="file", path="/媒体库/小姐姐/岛国AV/有码中字/SSIS-123/SSIS-123.mp4", name="SSIS-123.mp4", fileid="f1", size=1024**3)

            fake_sc = MagicMock()
            fake_sc.get_item.side_effect = lambda fi: new_vid if "有码中字" in fi.path and fi.type != "dir" else None
            fake_sc.list_files.return_value = []
            fake_oper = MagicMock()
            fake_oper.move.return_value = True

            with patch("javorganizer.StorageChain", return_value=fake_sc), \
                 patch("javorganizer.cloud115.Cloud115Watcher.get_u115_oper", return_value=fake_oper), \
                 patch("javorganizer.cloud115.Cloud115Watcher.ensure_u115_folder", return_value=new_dir):
                final_b = plugin._post_process_item(
                    entry_type="115转存",
                    parsed=parsed_plain,
                    source_video=None,
                    target_item=vid,
                    target_diritem=old_dir,
                )

            self.assertFalse(parsed_plain.is_ltx)
            self.assertEqual(final_b, "/媒体库/小姐姐/岛国AV/有码中字/SSIS-123/SSIS-123.mp4")
            fake_oper.move.assert_called_once()

    def test_cleanable_watch_subfolder_rules(self):
        from app.schemas import FileItem
        from javorganizer.cloud115 import is_cleanable_watch_subfolder

        self.assertTrue(is_cleanable_watch_subfolder("VAGU-296", []))
        self.assertTrue(is_cleanable_watch_subfolder("HSODA-053", [FileItem(storage="u115", type="dir", path="/云下载/HSODA-053/@eaDir/", name="@eaDir")]))
        self.assertFalse(is_cleanable_watch_subfolder("MIDA-459", [FileItem(storage="u115", type="file", path="/云下载/MIDA-459/MIDA-459-U.ltx.srt", name="MIDA-459-U.ltx.srt", size=11042)]))
        self.assertTrue(is_cleanable_watch_subfolder("SSDV-19", [FileItem(storage="u115", type="file", path="/云下载/SSDV-19/(_1024社区最新地址.mht", name="(_1024社区最新地址.mht", size=500000)]))
        self.assertFalse(is_cleanable_watch_subfolder("390JAC-174_LTX", [
            FileItem(storage="u115", type="dir", path="/云下载/390JAC-174_LTX/2048/", name="2048"),
            FileItem(storage="u115", type="dir", path="/云下载/390JAC-174_LTX/宣傳文件/", name="宣傳文件"),
            FileItem(storage="u115", type="file", path="/云下载/390JAC-174_LTX/三国志H版HH.22HY.CC.mp4", name="三国志H版HH.22HY.CC.mp4", size=1769855),
            FileItem(storage="u115", type="file", path="/云下载/390JAC-174_LTX/最 新 位 址 獲 取：489155.com 收藏不迷路.txt", name="最 新 位 址 獲 取：489155.com 收藏不迷路.txt", size=136),
        ]))

        # Safety guards: must NOT delete folders with videos, real subdirs, protected names, or non-JAV personal folders
        self.assertFalse(is_cleanable_watch_subfolder("115bot", []))
        self.assertFalse(is_cleanable_watch_subfolder("HSODA-053", [FileItem(storage="u115", type="dir", path="/云下载/HSODA-053/extras/", name="extras")]))
        self.assertFalse(is_cleanable_watch_subfolder("ABC-123", [FileItem(storage="u115", type="file", path="/云下载/ABC-123/ABC-123.mp4", name="ABC-123.mp4", size=2 * 1024**3)]))
        self.assertFalse(is_cleanable_watch_subfolder("家庭旅游", [FileItem(storage="u115", type="file", path="/云下载/家庭旅游/notes.txt", name="notes.txt", size=120)]))
        self.assertFalse(is_cleanable_watch_subfolder("外语电影", [FileItem(storage="u115", type="file", path="/云下载/外语电影/movie.srt", name="movie.srt", size=12000)]))

    def test_run_cloud115_watch_sweeps_leftover_and_empty_dirs(self):
        import threading
        from unittest.mock import MagicMock, patch
        from app.schemas import FileItem
        from javorganizer import JavOrganizer
        from javorganizer.cloud115 import Cloud115Watcher

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root
            plugin._history_db = root / "history.db"
            plugin._init_history_db()
            plugin._watcher = Cloud115Watcher(root / "cloud115.db")
            plugin._scan_lock = threading.Lock()
            plugin._last_115_full_scan = 0.0
            plugin._enabled = True
            plugin._config = {
                "cloud115_enabled": True,
                "cloud115_mode": "move",
                "cloud115_clean_empty": True,
                "cloud115_clean_junk": True,
                "cloud115_watch_dirs": "/云下载",
                "cloud115_exclude_dirs": "remux,115bot",
            }

            dir_empty = FileItem(storage="u115", type="dir", path="/云下载/VAGU-296/", name="VAGU-296", fileid="101")
            dir_eadir = FileItem(storage="u115", type="dir", path="/云下载/HSODA-053/", name="HSODA-053", fileid="102")
            dir_srt = FileItem(storage="u115", type="dir", path="/云下载/MIDA-459/", name="MIDA-459", fileid="103")
            dir_keep = FileItem(storage="u115", type="dir", path="/云下载/个人备份/", name="个人备份", fileid="104")

            entries_by_path = {
                "/云下载/": [dir_empty, dir_eadir, dir_srt, dir_keep],
                "/云下载": [dir_empty, dir_eadir, dir_srt, dir_keep],
                "/云下载/VAGU-296/": [],
                "/云下载/HSODA-053/": [FileItem(storage="u115", type="dir", path="/云下载/HSODA-053/@eaDir/", name="@eaDir", fileid="201")],
                "/云下载/MIDA-459/": [FileItem(storage="u115", type="file", path="/云下载/MIDA-459/MIDA-459-U.ltx.srt", name="MIDA-459-U.ltx.srt", fileid="202", size=11042)],
                "/云下载/个人备份/": [FileItem(storage="u115", type="file", path="/云下载/个人备份/photos.zip", name="photos.zip", fileid="203", size=50000)],
            }

            fake_sc = MagicMock()
            fake_sc.get_item.side_effect = lambda fi: FileItem(storage="u115", type="dir", path="/云下载/", name="云下载", fileid="1") if "云下载" in fi.path else None
            fake_sc.list_files.side_effect = lambda fi, recursion=False: entries_by_path.get(fi.path, [])
            fake_oper = MagicMock()
            fake_oper.delete.return_value = True

            with patch("javorganizer.StorageChain", return_value=fake_sc), \
                 patch("javorganizer.cloud115.Cloud115Watcher.get_u115_oper", return_value=fake_oper), \
                 patch("time.sleep"):
                res = plugin.run_cloud115_watch(force=True)

            self.assertEqual(len(res["cleaned_dirs"]), 2)
            self.assertIn("/云下载/VAGU-296/", res["cleaned_dirs"])
            self.assertIn("/云下载/HSODA-053/", res["cleaned_dirs"])
            self.assertNotIn("/云下载/MIDA-459/", res["cleaned_dirs"])
            deleted_paths = [c.args[0].path for c in fake_oper.delete.call_args_list]
            self.assertNotIn("/云下载/个人备份/", deleted_paths)

    def test_apply_forced_feature_tag_all_modes(self):
        from javorganizer.parser import apply_forced_feature_tag, parse_file
        from javorganizer.router import build_target_paths

        p0 = parse_file("/云下载/WAAA-408.restored.4K.mp4")
        self.assertIsNotNone(p0)
        # Empty / auto preserves original
        apply_forced_feature_tag(p0, "")
        self.assertFalse(p0.is_ltx)
        self.assertEqual(p0.output_stem, "WAAA-408-4K")

        # chinese keeps existing state and adds C
        apply_forced_feature_tag(p0, "chinese")
        self.assertTrue(p0.has_chinese_sub)
        self.assertEqual(p0.output_stem, "WAAA-408-C-4K")
        self.assertEqual(p0.get_watermark_badges(), ["中字", "4K"])

        # ltx overlays LTX while keeping chinese + 4K
        apply_forced_feature_tag(p0, "ltx")
        self.assertTrue(p0.is_ltx)
        self.assertTrue(p0.is_cracked)
        self.assertEqual(p0.crack_model, "LTX")
        self.assertEqual(p0.output_stem, "WAAA-408-LTX-C-4K")
        self.assertEqual(p0.get_watermark_badges(), ["中字", "LTX", "4K"])
        folder, _, _ = build_target_paths(p0)
        self.assertEqual(folder, "/媒体库/小姐姐/岛国AV/无码破解/WAAA-408")

        # cracked clears LTX model to generic cracked UC/U
        apply_forced_feature_tag(p0, "cracked")
        self.assertTrue(p0.is_cracked)
        self.assertFalse(p0.is_ltx)
        self.assertEqual(p0.output_stem, "WAAA-408-UC-4K")
        self.assertEqual(p0.get_watermark_badges(), ["中字", "破解", "4K"])

        # leak
        apply_forced_feature_tag(p0, "leak")
        self.assertTrue(p0.is_leak)
        self.assertFalse(p0.is_cracked)
        self.assertEqual(p0.output_stem, "WAAA-408-流出-C-4K")
        folder_leak, _, _ = build_target_paths(p0)
        self.assertEqual(folder_leak, "/媒体库/小姐姐/岛国AV/无码流出/WAAA-408")

        # uncensored
        apply_forced_feature_tag(p0, "uncensored")
        self.assertTrue(p0.is_uncensored)
        self.assertFalse(p0.is_leak)
        self.assertEqual(p0.category, "uncensored")
        self.assertEqual(p0.output_stem, "WAAA-408-C-4K")
        folder_unc, _, _ = build_target_paths(p0)
        self.assertEqual(folder_unc, "/媒体库/小姐姐/岛国AV/无码/WAAA-408")

    def test_is_cleanable_manual_source_dir(self):
        from app.schemas import FileItem
        from javorganizer.cloud115 import is_cleanable_manual_source_dir

        self.assertTrue(is_cleanable_manual_source_dir("WAAA-408", []))
        self.assertTrue(
            is_cleanable_manual_source_dir(
                "WAAA-408",
                [
                    FileItem(storage="u115", type="dir", path="/a/@eaDir/", name="@eaDir"),
                    FileItem(storage="u115", type="file", path="/a/WAAA-408.nfo", name="WAAA-408.nfo", size=1200),
                    FileItem(storage="u115", type="file", path="/a/WAAA-408-poster.jpg", name="WAAA-408-poster.jpg", size=90000),
                    FileItem(storage="u115", type="file", path="/a/WAAA-408.strm", name="WAAA-408.strm", size=80),
                    FileItem(storage="u115", type="file", path="/a/1024最新地址.mht", name="1024最新地址.mht", size=1000),
                ],
            )
        )
        # Remaining real video -> unsafe
        self.assertFalse(
            is_cleanable_manual_source_dir(
                "WAAA-408",
                [FileItem(storage="u115", type="file", path="/a/WAAA-408(1).mp4", name="WAAA-408(1).mp4", size=2 * 1024**3)],
            )
        )
        # Non-system subdir -> unsafe
        self.assertFalse(
            is_cleanable_manual_source_dir(
                "WAAA-408",
                [FileItem(storage="u115", type="dir", path="/a/CD2/", name="CD2")],
            )
        )
        # Protected name -> unsafe
        self.assertFalse(is_cleanable_manual_source_dir("115bot", []))

    def test_manual_organize_local_to_local_moves_and_cleans(self):
        import threading
        from unittest.mock import MagicMock, patch
        from javorganizer import JavOrganizer
        from javorganizer.cloud115 import Cloud115Watcher
        from javorganizer.mteam import MTeamStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src_dir = root / "有码中字" / "WAAA-408"
            src_dir.mkdir(parents=True)
            (src_dir / "WAAA-408.mp4").write_bytes(b"video-data")
            (src_dir / "WAAA-408.chs.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")
            (src_dir / "WAAA-408.nfo").write_text("<movie/>", encoding="utf-8")
            (src_dir / "WAAA-408-poster.jpg").write_bytes(b"old-jpg")

            target_root = root / "有码"
            cracked_root = root / "无码破解"

            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root / "data"
            plugin._data_dir.mkdir()
            plugin._history_db = plugin._data_dir / "history.db"
            plugin._init_history_db()
            plugin._mteam_store = MTeamStore(plugin._data_dir / "mteam.db")
            plugin._watcher = Cloud115Watcher(plugin._data_dir / "cloud115.db")
            plugin._manual_rescrape_lock = threading.Lock()
            plugin._translator = MagicMock()
            plugin._scraper = MagicMock()
            plugin._sub_finder = None
            plugin._enabled = True
            plugin._config = {
                "target_storage": "local",
                "local_transfer_mode": "move",
                "target_local_root": str(target_root),
                "routing_rules": f"cracked => {cracked_root}\nchinese => {root / '有码中字'}",
                "cloud115_min_size_mb": 0,
                "preserve_suffix": True,
                "sub_auto_badge": True,
                "cloud115_clean_empty": True,
                "cloud115_clean_junk": True,
                "emby_refresh_enabled": False,
                "watermark_enabled": False,
            }

            meta = JavMetadata(number="WAAA-408", title="Orig", title_zh="中文测试", source="dmm", sources_used=["dmm"])
            with patch.object(plugin, "_scrape_and_translate", return_value=meta), \
                 patch("javorganizer.write_nfo", side_effect=lambda d, stem, meta, parsed: (d / f"{stem}.nfo").write_text("<movie/>", encoding="utf-8") and False or (d / f"{stem}.nfo")), \
                 patch("javorganizer.generate_artwork_files", return_value={}):
                res = plugin.run_manual_rescrape_dirs(str(src_dir), forced_tag="ltx", sync_emby=False)

            self.assertTrue(res["success"])
            self.assertEqual(res["ok"], 1)
            dest_dir = cracked_root / "WAAA-408"
            self.assertTrue((dest_dir / "WAAA-408-LTX-C.mp4").exists())
            self.assertTrue((dest_dir / "WAAA-408-LTX-C.chs.srt").exists())
            self.assertTrue((dest_dir / "WAAA-408-LTX-C.nfo").exists())
            self.assertFalse(src_dir.exists())

            # Re-running against a duplicate copy with default on_exists="skip" must mark status="跳过", log warning, and not overwrite
            dup_dir = root / "dup" / "WAAA-408"
            dup_dir.mkdir(parents=True)
            (dup_dir / "WAAA-408-LTX-C.mp4").write_bytes(b"new-dup")
            (dup_dir / "WAAA-408.chs.srt").write_text("sub", encoding="utf-8")
            with patch.object(plugin, "_scrape_and_translate", return_value=meta), \
                 patch("javorganizer.logger") as mock_logger:
                res_dup = plugin.run_manual_rescrape_dirs(str(dup_dir), forced_tag="ltx", sync_emby=False, on_exists="skip")
            self.assertFalse(res_dup["success"])
            self.assertEqual(res_dup["skipped"], 1)
            self.assertEqual(res_dup["items"][0]["reason"], "dest_exists")
            self.assertTrue(res_dup["items"][0]["skipped"])
            self.assertEqual((dest_dir / "WAAA-408-LTX-C.mp4").read_bytes(), b"video-data")
            self.assertTrue(any("跳过" in str(c) for c in mock_logger.warning.call_args_list))

            hist_rows = plugin._get_history(limit=5)
            self.assertEqual(hist_rows[0]["status"], "跳过")
            self.assertIn("目标文件已存在", hist_rows[0]["message"])
            page_json = __import__("json").dumps(plugin.get_page(), ensure_ascii=False)
            self.assertIn("warning", page_json)
            self.assertIn("目标文件已存在", page_json)

            # on_exists="refresh" refreshes target metadata without overwriting video or deleting source
            meta_refreshed = JavMetadata(number="WAAA-408", title="Orig", title_zh="刷新后的标题", source="dmm", sources_used=["dmm"])
            with patch.object(plugin, "_scrape_and_translate", return_value=meta_refreshed), \
                 patch("javorganizer.generate_artwork_files", return_value={}):
                res_ref = plugin.run_manual_rescrape_dirs(str(dup_dir), forced_tag="ltx", sync_emby=False, on_exists="refresh")
            self.assertTrue(res_ref["success"])
            self.assertTrue(res_ref["items"][0]["refreshed"])
            self.assertEqual((dest_dir / "WAAA-408-LTX-C.mp4").read_bytes(), b"video-data")
            self.assertTrue((dup_dir / "WAAA-408-LTX-C.mp4").exists())
            self.assertIn("刷新后的标题", (dest_dir / "WAAA-408-LTX-C.nfo").read_text(encoding="utf-8"))

            # Explicit overwrite replaces the video but retains a conflicting subtitle.
            with patch.object(plugin, "_scrape_and_translate", return_value=meta_refreshed), \
                 patch("javorganizer.generate_artwork_files", return_value={}):
                res_ov = plugin.run_manual_rescrape_dirs(str(dup_dir), forced_tag="ltx", sync_emby=False, on_exists="overwrite")
            self.assertTrue(res_ov["success"])
            self.assertEqual((dest_dir / "WAAA-408-LTX-C.mp4").read_bytes(), b"new-dup")
            self.assertFalse((dup_dir / "WAAA-408-LTX-C.mp4").exists())
            self.assertEqual((dup_dir / "WAAA-408.chs.srt").read_text(), "sub")
            self.assertIn("hi", (dest_dir / "WAAA-408-LTX-C.chs.srt").read_text())

    def test_manual_organize_115_cross_dir_and_same_dir_rename(self):
        import threading
        from unittest.mock import MagicMock, patch
        from app.schemas import FileItem
        from javorganizer import JavOrganizer
        from javorganizer.cloud115 import Cloud115Watcher
        from javorganizer.mteam import MTeamStore

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root / "data"
            plugin._data_dir.mkdir()
            plugin._history_db = plugin._data_dir / "history.db"
            plugin._init_history_db()
            plugin._mteam_store = MTeamStore(plugin._data_dir / "mteam.db")
            plugin._watcher = Cloud115Watcher(plugin._data_dir / "cloud115.db")
            plugin._manual_rescrape_lock = threading.Lock()
            plugin._translator = MagicMock()
            plugin._scraper = MagicMock()
            plugin._sub_finder = None
            plugin._enabled = True
            plugin._config = {
                "target_storage": "u115",
                "cloud115_min_size_mb": 0,
                "preserve_suffix": True,
                "sub_auto_badge": True,
                "cloud115_clean_empty": True,
                "cloud115_clean_junk": True,
                "mirror_local_media": False,
                "emby_refresh_enabled": False,
                "webhook_url": "",
                "watermark_enabled": False,
                "target_115_root": "/媒体库/小姐姐/岛国AV/有码",
                "routing_rules": (
                    "cracked => /媒体库/小姐姐/岛国AV/无码破解\n"
                    "chinese => /媒体库/小姐姐/岛国AV/有码中字"
                ),
            }

            # Case 1: Cross-directory 115 move + old source dir deletion
            src_dir = FileItem(storage="u115", type="dir", path="/云下载/DSOD-138/", name="DSOD-138", fileid="10")
            src_vid = FileItem(storage="u115", type="file", path="/云下载/DSOD-138/DSOD-138.mp4", name="DSOD-138.mp4", fileid="11", size=2 * 1024**3)
            src_srt = FileItem(storage="u115", type="file", path="/云下载/DSOD-138/DSOD-138.chs.srt", name="DSOD-138.chs.srt", fileid="12", size=4096)
            src_junk = FileItem(storage="u115", type="file", path="/云下载/DSOD-138/1024最新地址.mht", name="1024最新地址.mht", fileid="13", size=5000)
            dest_dir = FileItem(storage="u115", type="dir", path="/媒体库/小姐姐/岛国AV/无码破解/DSOD-138/", name="DSOD-138", fileid="20")
            moved_vid = FileItem(storage="u115", type="file", path="/媒体库/小姐姐/岛国AV/无码破解/DSOD-138/DSOD-138-LTX-C.mp4", name="DSOD-138-LTX-C.mp4", fileid="11", size=2 * 1024**3)
            moved_srt = FileItem(storage="u115", type="file", path="/媒体库/小姐姐/岛国AV/无码破解/DSOD-138/DSOD-138-LTX-C.chs.srt", name="DSOD-138-LTX-C.chs.srt", fileid="12", size=4096)

            state = {"moved": False}

            def fake_get_item(fi):
                if fi.path.rstrip("/") == "/云下载/DSOD-138":
                    return src_dir
                if fi.path == "/媒体库/小姐姐/岛国AV/无码破解/DSOD-138/DSOD-138-LTX-C.mp4" and state["moved"]:
                    return moved_vid
                if fi.path == "/媒体库/小姐姐/岛国AV/无码破解/DSOD-138/DSOD-138-LTX-C.chs.srt" and state["moved"]:
                    return moved_srt
                return None

            def fake_list_files(fi, recursion=False):
                if fi.path.rstrip("/") == "/云下载/DSOD-138":
                    return [src_junk] if state["moved"] else [src_vid, src_srt, src_junk]
                if fi.path.rstrip("/") == "/媒体库/小姐姐/岛国AV/无码破解/DSOD-138":
                    return [moved_vid, moved_srt] if state["moved"] else []
                return []

            fake_sc = MagicMock()
            fake_sc.get_item.side_effect = fake_get_item
            fake_sc.list_files.side_effect = fake_list_files
            fake_oper = MagicMock()

            def fake_move(fi, path, new_name):
                state["moved"] = True
                return True

            fake_oper.move.side_effect = fake_move
            fake_oper.delete.return_value = True

            meta1 = JavMetadata(number="DSOD-138", title="Orig", title_zh="中文DSOD", source="dmm", sources_used=["dmm"])
            with patch("javorganizer.StorageChain", return_value=fake_sc), \
                 patch("javorganizer.cloud115.Cloud115Watcher.get_u115_oper", return_value=fake_oper), \
                 patch("javorganizer.cloud115.Cloud115Watcher.ensure_u115_folder", return_value=dest_dir), \
                 patch.object(plugin, "_scrape_and_translate", return_value=meta1), \
                 patch("javorganizer.generate_artwork_files", return_value={}), \
                 patch("time.sleep"):
                res1 = plugin.run_manual_rescrape_dirs("/云下载/DSOD-138", forced_tag="ltx", sync_emby=False)

            self.assertTrue(res1["success"])
            self.assertEqual(res1["items"][0]["dest"], "/媒体库/小姐姐/岛国AV/无码破解/DSOD-138/DSOD-138-LTX-C.mp4")
            fake_oper.move.assert_any_call(src_vid, Path("/媒体库/小姐姐/岛国AV/无码破解/DSOD-138"), "DSOD-138-LTX-C.mp4")
            fake_oper.delete.assert_any_call(src_dir)

            # Case 2: Same-directory 115 rename (e.g. START-663-UC.mp4 -> START-663-LTX-C.mp4) uses rename(), never move()
            s_dir = FileItem(storage="u115", type="dir", path="/媒体库/小姐姐/岛国AV/无码破解/START-663/", name="START-663", fileid="30")
            s_vid = FileItem(storage="u115", type="file", path="/媒体库/小姐姐/岛国AV/无码破解/START-663/START-663-UC.mp4", name="START-663-UC.mp4", fileid="31", size=3 * 1024**3)
            s_old_nfo = FileItem(storage="u115", type="file", path="/媒体库/小姐姐/岛国AV/无码破解/START-663/START-663-UC.nfo", name="START-663-UC.nfo", fileid="32", size=500)
            s_new_vid = FileItem(storage="u115", type="file", path="/媒体库/小姐姐/岛国AV/无码破解/START-663/START-663-LTX-C.mp4", name="START-663-LTX-C.mp4", fileid="31", size=3 * 1024**3)

            same_state = {"renamed": False}
            fake_sc2 = MagicMock()
            fake_sc2.get_item.side_effect = lambda fi: (
                s_dir if fi.path.rstrip("/") == "/媒体库/小姐姐/岛国AV/无码破解/START-663"
                else (s_new_vid if fi.path.endswith("START-663-LTX-C.mp4") and same_state["renamed"] else None)
            )
            fake_sc2.list_files.side_effect = lambda fi, recursion=False: (
                [s_new_vid, s_old_nfo] if same_state["renamed"] else [s_vid, s_old_nfo]
            )
            fake_oper2 = MagicMock()
            fake_oper2.rename.side_effect = lambda fi, nm: same_state.__setitem__("renamed", True) or True
            fake_oper2.delete.return_value = True

            meta2 = JavMetadata(number="START-663", title="Orig", title_zh="中文START", source="dmm", sources_used=["dmm"])
            with patch("javorganizer.StorageChain", return_value=fake_sc2), \
                 patch("javorganizer.cloud115.Cloud115Watcher.get_u115_oper", return_value=fake_oper2), \
                 patch.object(plugin, "_scrape_and_translate", return_value=meta2), \
                 patch("javorganizer.generate_artwork_files", return_value={}), \
                 patch("time.sleep"):
                res2 = plugin.run_manual_rescrape_dirs("/媒体库/小姐姐/岛国AV/无码破解/START-663", forced_tag="ltx", sync_emby=False)

            self.assertTrue(res2["success"])
            fake_oper2.move.assert_not_called()
            fake_oper2.rename.assert_called_once_with(s_vid, "START-663-LTX-C.mp4")
            fake_oper2.delete.assert_any_call(s_old_nfo)


class TestParserV1210(unittest.TestCase):
    def test_remux_wm_date_cid_and_3dsvr_edge_cases(self):
        cases = {
            "ADN-187-LTX-remux.mp4": ("ADN-187", "-LTX"),
            "IPX-951_rgtmc_ltx_restored_remux.mp4": ("IPX-951", "-LTX"),
            "CWM-208水印 LTX.mp4": ("CWM-208", "-LTX"),
            "CWM-254-LTX.mp4": ("CWM-254", "-LTX"),
            "2017-01-21SNIS-824玩弄女优(蓝光Remux·Ltx破解).mp4": ("SNIS-824", "-LTX"),
            "hhd800.com@1start00477hhb_restored.mp4": ("START-477", ""),
            "www.98T.la@41bndv00388-1_prob4_[LTX]restored_wm_joined.mp4": ("BNDV-388", "-LTX"),
            "www.98T.la@4PFES-133_restored_wm.mp4": ("PFES-133", ""),
            "www.98T.la@zigousnis-951_restored_wm.mp4": ("SNIS-951", ""),
            "www.98T.la@1fns00258hhb_restored (2).mp4": ("FNS-258", ""),
            "3DSVR-1912-B_4k_LTX.mp4": ("3DSVR-1912", "-LTX-4K"),
            "300MIUM-888.mp4": ("300MIUM-888", ""),
        }
        for fname, (exp_num, exp_suf) in cases.items():
            parsed = parse_file(fname)
            self.assertIsNotNone(parsed, msg=f"Failed to parse {fname}")
            self.assertEqual(parsed.number, exp_num, msg=fname)
            self.assertEqual(parsed.canonical_suffix, exp_suf, msg=fname)

        self.assertIsNone(parse_file("Inception.2010.1080p.REMUX.mkv"))


def _make_srt(cues: int, max_sec: int, prefix: str = "中文字幕台词测试文本") -> str:
    blocks = []
    step = max(1, max_sec // max(cues, 1))
    for i in range(1, cues + 1):
        t1 = (i - 1) * step
        t2 = t1 + 2
        h1, m1, s1 = t1 // 3600, (t1 % 3600) // 60, t1 % 60
        h2, m2, s2 = t2 // 3600, (t2 % 3600) // 60, t2 % 60
        blocks.append(f"{i}\n{h1:02d}:{m1:02d}:{s1:02d},000 --> {h2:02d}:{m2:02d}:{s2:02d},000\n{prefix} 第{i}句\n")
    return "\n".join(blocks)


class TestSubtitlesV1210(unittest.TestCase):
    def test_number_boundary_and_duration_scoring(self):
        from javorganizer.subtitles import SubtitleFinder, _extract_sub_metrics, _number_matches_text, _score_candidate

        self.assertTrue(_number_matches_text("IPX-811", "www.98T.la@IPX-811_LTX.srt"))
        self.assertFalse(_number_matches_text("IPX-81", "IPX-811_LTX.srt"))

        parsed = parse_file("IPX-811-LTX.mp4")
        # CD1 half-disc sub (32 min on 120 min movie) -> rejected
        short_metrics = _extract_sub_metrics(_make_srt(30, 1900), ".srt")
        self.assertIsNone(_score_candidate(parsed, short_metrics, "IPX-811-CD1.srt", expected_duration_sec=7200))

        # Full-length sub (~115 min on 120 min movie) -> accepted with high score
        full_metrics = _extract_sub_metrics(_make_srt(60, 6900), ".srt")
        sc = _score_candidate(parsed, full_metrics, "IPX-811-LTX.srt", expected_duration_sec=7200, source_bonus=15.0)
        self.assertIsNotNone(sc)
        self.assertGreater(sc, 80.0)

        # Skip online lookup when already hardcoded -C / -UC
        finder = SubtitleFinder(enable_thunder=True, enable_subtitlecat=True, skip_online_if_subbed=True)
        parsed_c = parse_file("IPX-811-LTX-C.mp4")
        with tempfile.TemporaryDirectory() as td, unittest.mock.patch("javorganizer.subtitles.requests.get") as mget:
            res = finder.find_and_prepare(parsed_c, Path(td), "IPX-811-LTX-C")
            self.assertIsNone(res)
            mget.assert_not_called()

    def test_subtitlecat_prefers_native_chinese_and_ignores_thumbs_down(self):
        from javorganizer.subtitles import SubtitleFinder

        search_html = """
        <table class="sub-table"><tbody>
          <tr><td><a href="/subtitle/1.html">IPX-811-tai (translated from Thai)</a></td><td>👎 Size 2 KB Downloads 50 languages</td></tr>
          <tr><td><a href="/subtitle/2.html">IPX-811-thai (translated from Thai)</a></td><td>👍 Size 30 KB Downloads 20 languages</td></tr>
          <tr><td><a href="/subtitle/3.html">[IPX-811] 原生中字 (translated from Chinese)</a></td><td>👍 Size 28 KB Downloads 15 languages</td></tr>
        </tbody></table>
        """
        detail_thai = '<a class="green-link" href="/subs/thai-zh-CN.srt">Download</a>'
        detail_zh = '<a class="green-link" href="/subs/native-zh-CN.srt">Download</a>'
        sub_thai = _make_srt(50, 7000, prefix="泰语转译字幕测试内容")
        sub_zh = _make_srt(50, 7000, prefix="原生中文字幕内容很好")

        class FakeResp:
            def __init__(self, text, content=None, status=200):
                self.text = text
                self.content = content if content is not None else text.encode("utf-8")
                self.status_code = status

        def fake_get(url, **kwargs):
            if "search=" in url:
                return FakeResp(search_html)
            if "/subtitle/3.html" in url:
                return FakeResp(detail_zh)
            if "/subtitle/2.html" in url:
                return FakeResp(detail_thai)
            if "native-zh-CN.srt" in url:
                return FakeResp(sub_zh)
            if "thai-zh-CN.srt" in url:
                return FakeResp(sub_thai)
            return FakeResp("", status=404)

        finder = SubtitleFinder(enable_thunder=False, enable_subtitlecat=True, skip_online_if_subbed=True)
        parsed = parse_file("IPX-811-LTX.mp4")
        with tempfile.TemporaryDirectory() as td, unittest.mock.patch("javorganizer.subtitles.requests.get", side_effect=fake_get):
            res = finder.find_and_prepare(parsed, Path(td), "IPX-811-LTX", expected_duration_sec=7100)
            self.assertIsNotNone(res)
            self.assertEqual(res.source, "subtitlecat")
            self.assertIn("原生中文字幕内容很好", Path(res.local_path).read_text(encoding="utf-8"))

    def test_opensubtitles_subdl_and_ffsubsync_mocked(self):
        import io
        import zipfile
        from javorganizer.subtitles import SubtitleFinder, sync_subtitle_with_ffsubsync

        sub_txt = _make_srt(50, 6800, prefix="高精度中文字幕对白")
        zbuf = io.BytesIO()
        with zipfile.ZipFile(zbuf, "w") as zf:
            zf.writestr("IPX-811-LTX.chs.srt", sub_txt.encode("utf-8"))
        zip_bytes = zbuf.getvalue()

        class FakeJsonResp:
            def __init__(self, payload=None, content=b"", status=200):
                self._payload = payload
                self.content = content
                self.status_code = status

            def json(self):
                return self._payload

        def fake_get(url, **kwargs):
            if "api.subdl.com" in url:
                return FakeJsonResp({"subtitles": [{"release_name": "IPX-811.LTX", "url": "/subtitle/ipx811.zip"}]})
            if "dl.subdl.com" in url:
                return FakeJsonResp(content=zip_bytes)
            return FakeJsonResp(status=404)

        finder = SubtitleFinder(
            enable_thunder=False,
            enable_subtitlecat=False,
            enable_subdl=True,
            subdl_api_key="test_key",
        )
        parsed = parse_file("IPX-811-LTX.mp4")
        with tempfile.TemporaryDirectory() as td, unittest.mock.patch("javorganizer.subtitles.requests.get", side_effect=fake_get):
            res = finder.find_and_prepare(parsed, Path(td), "IPX-811-LTX", expected_duration_sec=7000)
            self.assertIsNotNone(res)
            self.assertEqual(res.source, "subdl")
            self.assertIn("高精度中文字幕对白", Path(res.local_path).read_text(encoding="utf-8"))

        # Graceful fallback when neither ffsubsync nor ffmpeg is installed
        with tempfile.TemporaryDirectory() as td, unittest.mock.patch("javorganizer.subtitles.shutil.which", return_value=None), \
             unittest.mock.patch("importlib.util.find_spec", return_value=None):
            vp = Path(td) / "v.mp4"
            sp = Path(td) / "v.chs.srt"
            vp.write_bytes(b"video")
            sp.write_text(sub_txt, encoding="utf-8")
            self.assertFalse(sync_subtitle_with_ffsubsync(vp, sp))


class TestBuiltinAudioSubSyncV1211(unittest.TestCase):
    def test_shift_srt_and_ass_timestamps(self):
        from javorganizer.subtitles import _shift_subtitle_text

        srt = "1\n00:00:05,000 --> 00:00:08,500\n你好\n\n2\n00:01:00,250 --> 00:01:03,000\n世界\n"
        shifted_pos = _shift_subtitle_text(srt, ".srt", 12.5)
        self.assertIn("00:00:17,500 --> 00:00:21,000", shifted_pos)
        self.assertIn("00:01:12,750 --> 00:01:15,500", shifted_pos)

        shifted_neg = _shift_subtitle_text(srt, ".srt", -10.0)
        self.assertIn("00:00:00,000 --> 00:00:03,500", shifted_neg)
        self.assertIn("00:00:50,250 --> 00:00:53,000", shifted_neg)

        ass = "[Events]\nDialogue: 0,0:00:10.50,0:00:13.00,Default,,0,0,0,,测试对话\n"
        shifted_ass = _shift_subtitle_text(ass, ".ass", 5.25)
        self.assertIn("Dialogue: 0,0:00:15.75,0:00:18.25,Default", shifted_ass)

    def test_synthetic_envelope_offset_recovery(self):
        from javorganizer.subtitles import _estimate_offset_sec

        # Simulate 240s audio at 10 Hz with non-uniform speech bursts starting at true_times + 14.3s
        hz = 10
        audio_env = [0.2] * (240 * hz)
        base_starts = [10, 22, 31, 47, 56, 71, 88, 95, 114, 129, 143, 161]
        cues = []
        for s in base_starts:
            cues.append((float(s), float(s + 3)))
            a_st = int(round((s + 14.3) * hz))
            a_ed = int(round((s + 17.3) * hz))
            for idx in range(a_st, min(a_ed, len(audio_env))):
                audio_env[idx] = 6.5

        est_pos = _estimate_offset_sec(audio_env, cues, frame_hz=hz, max_offset_sec=60)
        self.assertIsNotNone(est_pos)
        self.assertAlmostEqual(est_pos[0], 14.3, delta=0.25)

        # Negative shift (-9.7s): audio happens 9.7s earlier than SRT cues
        audio_env_neg = [0.2] * (240 * hz)
        for s in base_starts:
            cues_t = s + 15.0  # keep > 9.7s
            a_st = int(round((cues_t - 9.7) * hz))
            a_ed = int(round((cues_t - 6.7) * hz))
            for idx in range(max(0, a_st), min(a_ed, len(audio_env_neg))):
                audio_env_neg[idx] = 6.5
        cues_shifted = [(float(s + 15.0), float(s + 18.0)) for s in base_starts]
        est_neg = _estimate_offset_sec(audio_env_neg, cues_shifted, frame_hz=hz, max_offset_sec=60)
        self.assertIsNotNone(est_neg)
        self.assertAlmostEqual(est_neg[0], -9.7, delta=0.25)

        # Already aligned (0s shift) -> returns None
        audio_aligned = [0.2] * (240 * hz)
        for s, e in cues:
            for idx in range(int(s * hz), int(e * hz)):
                audio_aligned[idx] = 6.5
        self.assertIsNone(_estimate_offset_sec(audio_aligned, cues, frame_hz=hz, max_offset_sec=60))

    def test_real_ffmpeg_audio_sync_e2e(self):
        import shutil
        import subprocess
        import unittest.mock
        from javorganizer.subtitles import _extract_cue_intervals, sync_subtitle_with_ffsubsync

        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("ffmpeg not installed on host")

        # True speech-band (1000 Hz) bursts at asymmetric times inside a 95s audio track
        audio_times = [20.5, 29.0, 36.5, 48.0, 54.5, 62.0, 71.5, 79.0, 84.5, 90.0]
        # Subtitle cues are deliberately 12.5s earlier than audio -> expect +12.5s shift
        sub_shift = 12.5
        srt_lines = []
        for idx, at in enumerate(audio_times, 1):
            st = at - sub_shift
            ed = st + 2.5
            srt_lines.append(f"{idx}\n00:{int(st)//60:02d}:{st%60:06.3f}".replace(".", ",") + " --> " + f"00:{int(ed)//60:02d}:{ed%60:06.3f}".replace(".", ",") + f"\n真实音频校轴台词 {idx}\n")

        expr_terms = [f"between(t\\,{t}\\,{t+2.5})" for t in audio_times]
        eval_expr = f"0.8*sin(2*PI*1000*t)*({'+'.join(expr_terms)})"

        with tempfile.TemporaryDirectory() as td:
            wav_path = Path(td) / "test_speech.wav"
            srt_path = Path(td) / "test.chs.srt"
            srt_path.write_text("\n".join(srt_lines), encoding="utf-8")

            cmd = [ffmpeg, "-y", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc={eval_expr}:s=8000:d=95", str(wav_path)]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

            # Force built-in path by pretending external ffsubsync/ffs is absent
            real_which = shutil.which
            with unittest.mock.patch("javorganizer.subtitles.shutil.which", side_effect=lambda b: None if b in ("ffsubsync", "ffs") else real_which(b)), \
                 unittest.mock.patch("importlib.util.find_spec", return_value=None):
                ok = sync_subtitle_with_ffsubsync(wav_path, srt_path, timeout=60)
                self.assertTrue(ok)

            synced_cues = _extract_cue_intervals(srt_path.read_text(encoding="utf-8"), ".srt")
            self.assertEqual(len(synced_cues), len(audio_times))
            recovered_delta = synced_cues[0][0] - (audio_times[0] - sub_shift)
            self.assertAlmostEqual(recovered_delta, sub_shift, delta=0.4)


class TestPerfAndSafetyV1212(unittest.TestCase):
    def test_httpclient_thread_local_session_and_override(self):
        import concurrent.futures
        import threading
        import requests
        from javorganizer.scrapers.base import HttpClient

        client = HttpClient(use_mp_proxy=False)
        barrier = threading.Barrier(3)

        def get_sess_id(_i):
            barrier.wait(timeout=5)
            return id(client.session)

        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            ids = list(pool.map(get_sess_id, range(3)))
        self.assertEqual(len(set(ids)), 3)

        custom = requests.Session()
        client.session = custom
        self.assertIs(client.session, custom)

    def test_global_scan_lock_prevents_double_scan_across_instances(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        with tempfile.TemporaryDirectory() as td, patch("javorganizer._PluginBase.__init__", return_value=None):
            p1 = JavOrganizer()
            p2 = JavOrganizer()
            self.assertIs(p1._scan_lock, p2._scan_lock)
            p1._data_dir = p2._data_dir = Path(td)
            p1._watcher = p2._watcher = object()
            p1._enabled = p2._enabled = True

            # Acquire lock via p1 and verify p2 immediately sees already_running
            self.assertTrue(p1._scan_lock.acquire(blocking=False))
            try:
                res = p2.run_cloud115_watch(force=True)
                self.assertTrue(res.get("skipped"))
                self.assertEqual(res.get("reason"), "already_running")
            finally:
                p1._scan_lock.release()

    def test_high_thunder_score_still_compares_other_candidates(self):
        from unittest.mock import patch
        from javorganizer.subtitles import SubtitleFinder

        sub_txt = _make_srt(50, 6900, prefix="高质量中文字幕测试")

        class FakeResp:
            def __init__(self, payload=None, text="", status=200):
                self._payload = payload
                self.text = text
                self.content = text.encode("utf-8") if text else b""
                self.status_code = status

            def json(self):
                return self._payload

        called_urls = []

        def fake_get(url, **kwargs):
            called_urls.append(url)
            if "oracle/subtitle?name=" in url:
                return FakeResp(payload={"data": [
                    {"name": "IPX-811-LTX.chs.srt", "url": "https://cdn.example.com/1.srt", "score": 9.0, "languages": ["zh"]},
                    {"name": "IPX-811-alt.srt", "url": "https://cdn.example.com/2.srt", "score": 5.0, "languages": ["zh"]},
                ]})
            if "cdn.example.com/1.srt" in url:
                return FakeResp(text=sub_txt)
            return FakeResp(status=404)

        finder = SubtitleFinder(enable_thunder=True, enable_subtitlecat=True, skip_online_if_subbed=True)
        parsed = parse_file("IPX-811-LTX.mp4")
        with tempfile.TemporaryDirectory() as td, patch("javorganizer.subtitles.requests.get", side_effect=fake_get):
            res = finder.find_and_prepare(parsed, Path(td), "IPX-811-LTX", expected_duration_sec=7100)
            self.assertIsNotNone(res)
            self.assertEqual(res.source, "thunder")
            self.assertEqual(len(called_urls), 4)
            self.assertIn("cdn.example.com/2.srt", called_urls[2])
            self.assertIn("subtitlecat.com", called_urls[3])

    def test_cloud115_pipelined_prefetch_avoids_double_move_and_cleans_tmp(self):
        from unittest.mock import MagicMock, patch
        from app.schemas import FileItem
        from javorganizer import JavOrganizer
        from javorganizer.cloud115 import Cloud115Watcher
        from javorganizer.subtitles import SubtitleFinder

        with tempfile.TemporaryDirectory() as td, patch("javorganizer._PluginBase.__init__", return_value=None):
            root = Path(td)
            plugin = JavOrganizer()
            plugin._data_dir = root
            plugin._history_db = root / "history.db"
            plugin._init_history_db()
            plugin._watcher = Cloud115Watcher(root / "cloud115.db")
            plugin._mteam_store = None
            plugin._enabled = True
            plugin._config = {
                "cloud115_enabled": True,
                "cloud115_mode": "move",
                "cloud115_clean_empty": False,
                "cloud115_clean_junk": False,
                "cloud115_watch_dirs": "/云下载",
                "target_115_root": "/媒体库/小姐姐/默认",
                "routing_rules": "chinese => /媒体库/小姐姐/岛国AV/有码中字",
                "sub_enabled": True,
                "sub_auto_badge": True,
                "preserve_suffix": True,
                "emby_refresh_enabled": False,
                "webhook_url": "",
                "local_mirror_dir": "",
            }
            plugin._sub_finder = SubtitleFinder(enable_thunder=True, enable_subtitlecat=False)

            v1 = FileItem(storage="u115", type="file", path="/云下载/IPX-901/IPX-901.mp4", name="IPX-901.mp4", fileid="901", size=2 * 1024**3)
            v2 = FileItem(storage="u115", type="file", path="/云下载/IPX-902/IPX-902.mp4", name="IPX-902.mp4", fileid="902", size=2 * 1024**3)
            p1 = FileItem(storage="u115", type="dir", path="/云下载/IPX-901/", name="IPX-901", fileid="801")
            p2 = FileItem(storage="u115", type="dir", path="/云下载/IPX-902/", name="IPX-902", fileid="802")

            fake_sc = MagicMock()
            fake_sc.list_files.return_value = []
            def verified_item(fi):
                v = v1 if "901" in fi.path else v2
                return FileItem(storage="u115", type="file", path=fi.path, name=Path(fi.path).name, fileid=v.fileid, size=v.size)
            fake_sc.get_item.side_effect = verified_item
            fake_oper = MagicMock()
            fake_oper.move.return_value = True

            sub_txt = _make_srt(50, 6800, prefix="预取中文字幕内容")

            def fake_sub_find(parsed, out_dir, stem, source_video=None, expected_duration_sec=None, **kw):
                out_path = Path(out_dir) / f"{stem}.chs.srt"
                out_path.write_text(sub_txt, encoding="utf-8")
                from javorganizer.models import SubtitleResult
                return SubtitleResult(local_path=str(out_path), ext=".srt", language="chs", source="thunder")

            meta_map = {
                "IPX-901": JavMetadata(number="IPX-901", title="T1", title_zh="中文1", runtime=115, source="dmm", sources_used=["dmm"]),
                "IPX-902": JavMetadata(number="IPX-902", title="T2", title_zh="中文2", runtime=115, source="dmm", sources_used=["dmm"]),
            }

            with patch("javorganizer.StorageChain", return_value=fake_sc), \
                 patch("javorganizer.cloud115.Cloud115Watcher.get_u115_oper", return_value=fake_oper), \
                 patch("javorganizer.cloud115.Cloud115Watcher.ensure_u115_folder", side_effect=lambda sc, fp: FileItem(storage="u115", type="dir", path=fp, name="dir", fileid="777")), \
                 patch.object(plugin._watcher, "scan_watch_dirs", return_value=[(v1, [], p1), (v2, [], p2)]), \
                 patch.object(plugin, "_scrape_and_translate", side_effect=lambda p: meta_map[p.number]), \
                 patch.object(plugin._sub_finder, "find_and_prepare", side_effect=fake_sub_find), \
                 patch("javorganizer.generate_artwork_files", return_value={}), \
                 patch("time.sleep"):
                res = plugin.run_cloud115_watch(force=True)

            self.assertEqual(res["processed"], 2)
            # Each video moved ONCE straight into 有码中字 (no double move via 默认)
            self.assertEqual(fake_oper.move.call_count, 2)
            moved_dests = [str(c.args[1]) for c in fake_oper.move.call_args_list]
            self.assertTrue(all("/有码中字/" in d for d in moved_dests), msg=moved_dests)


class TestBatchOfflineV130(unittest.TestCase):
    def test_extract_zip_and_dedup_queue(self):
        import zipfile
        from javorganizer.batch_offline import build_deduped_queue, extract_links_from_source

        raw_txt = "\n".join([
            "ed2k://|file|IPX-811_LTX.mp4|3000000000|AAA111|/ ",
            "ed2k://|file|www.98T.la@IPX-811_LTX_restored.mp4|5410066009|BBB222|/",
            "magnet:?xt=urn:btih:123456&dn=IPX-811",
            "magnet:?xt=urn:btih:abcdef&dn=SSNI-497-LTX",
            "ed2k://|file|STARS-001-LTX.mp4|4000000000|CCC333|/",
        ])
        with tempfile.TemporaryDirectory() as td:
            zp = Path(td) / "links.zip"
            with zipfile.ZipFile(zp, "w") as zf:
                zf.writestr("links.txt", raw_txt.encode("utf-8"))
            only_ed2k = extract_links_from_source(file_path=str(zp), ed2k_only=True)
            self.assertEqual(len(only_ed2k), 3)
            all_links = extract_links_from_source(file_path=str(zp), ed2k_only=False)
            self.assertEqual(len(all_links), 5)

            q = build_deduped_queue(all_links, owned_numbers={"STARS-001"}, dedup=True)
            nums = [x["number"] for x in q["items"]]
            self.assertEqual(sorted(nums), ["IPX-811", "SSNI-497"])
            self.assertEqual(q["skipped_owned"], 1)
            ipx_item = next(x for x in q["items"] if x["number"] == "IPX-811")
            self.assertEqual(ipx_item["size"], 5410066009)

    def test_batch_offline_worker_success_and_ck_expiry_pause_alert(self):
        import json
        from unittest.mock import patch
        from javorganizer import JavOrganizer
        from javorganizer.batch_offline import BatchOfflineManager

        alerts = []
        scans = []

        class FakeResp:
            def __init__(self, payload, status=200):
                self._p = payload
                self.status_code = status

            def json(self):
                return self._p

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            mgr = BatchOfflineManager(
                data_dir=root,
                get_config_fn=lambda: {"cloud115_cookie": "UID=12345_A1_999; CID=c; SEID=s", "cloud115_watch_dirs": "/云下载"},
                get_owned_numbers_fn=set,
                trigger_scan_fn=lambda: scans.append(True),
                notify_fn=lambda t, txt: alerts.append((t, txt)),
            )
            mgr.import_and_save_queue(
                links_text=(
                    "ed2k://|file|SSNI-101-LTX.mp4|3000000000|111|/\n"
                    "ed2k://|file|SSNI-102-LTX.mp4|3000000000|222|/\n"
                ),
                ed2k_only=True,
                dedup=True,
            )

            # Case 1: Normal completion
            def fake_get(url, **kw):
                if "files/getid" in url:
                    return FakeResp({"id": "999"})
                if "get_quota_package_info" in url:
                    return FakeResp({"state": True, "surplus": 500})
                if "offline&ac=space" in url:
                    return FakeResp({"state": True, "sign": "sig", "time": 123456})
                if "webapi.115.com/files?cid=" in url:
                    return FakeResp({"state": True, "count": 0})
                return FakeResp({})

            def fake_post(url, **kw):
                return FakeResp({"state": True, "result": [{"state": True}, {"state": False, "errcode": 10008, "error_msg": "任务已存在"}]})

            with patch("javorganizer.batch_offline.requests.get", side_effect=fake_get), \
                 patch("javorganizer.batch_offline.requests.post", side_effect=fake_post), \
                 patch("javorganizer.batch_offline._wait_stop", return_value=False):
                mgr.start(batch_size=10, cooldown=10, notify=True)
                from javorganizer.batch_offline import _BO_RT
                if _BO_RT.get("thread"):
                    _BO_RT["thread"].join(timeout=5)

            st = mgr.get_status()
            self.assertEqual(st["status"], "completed")
            self.assertEqual(st["submitted"], 1)
            self.assertEqual(st["already_in_115"], 1)
            self.assertTrue(len(scans) >= 1)
            self.assertTrue(any("全部完成" in t for t, _ in alerts))

            # Verify get_page() auto-hides the progress card on clean completion
            with patch("javorganizer._PluginBase.__init__", return_value=None):
                plugin = JavOrganizer()
                plugin._data_dir = root
                plugin._history_db = root / "history.db"
                plugin._init_history_db()
                plugin._batch_offline = mgr
                page = plugin.get_page()
                page_json = json.dumps(page, ensure_ascii=False)
                self.assertNotIn("115 批量离线入库进度", page_json)

            # Case 2: Cookie expired / errcode=99 pauses immediately and notifies
            alerts.clear()
            mgr.import_and_save_queue(links_text="ed2k://|file|SSNI-103-LTX.mp4|3000000000|333|/", dedup=True)

            def fake_get_expired(url, **kw):
                if "files/getid" in url:
                    return FakeResp({"id": "999"})
                if "get_quota_package_info" in url:
                    return FakeResp({"state": False, "errcode": 99, "error_msg": "请重新登录"})
                return FakeResp({})

            with patch("javorganizer.batch_offline.requests.get", side_effect=fake_get_expired):
                mgr.start(batch_size=10, cooldown=10, notify=True)
                from javorganizer.batch_offline import _BO_RT
                if _BO_RT.get("thread"):
                    _BO_RT["thread"].join(timeout=5)

            st2 = mgr.get_status()
            self.assertEqual(st2["status"], "paused")
            self.assertIn("失效", st2["paused_reason"])
            self.assertTrue(any("暂停" in t for t, _ in alerts))

            # Verify get_page() renders the paused card with dismiss action
            with patch("javorganizer._PluginBase.__init__", return_value=None):
                plugin2 = JavOrganizer()
                plugin2._data_dir = root
                plugin2._history_db = root / "history.db"
                plugin2._init_history_db()
                plugin2._batch_offline = mgr
                page2_json = json.dumps(plugin2.get_page(), ensure_ascii=False)
                self.assertIn("115 批量离线入库进度", page2_json)
                self.assertIn("已暂停", page2_json)
                self.assertIn("plugin/JavOrganizer/dismiss_progress", page2_json)


class V131ScraperAndParserTests(unittest.TestCase):
    def test_ibw_trailing_z_and_ltx_id_parser(self):
        from javorganizer.parser import parse_file

        p1 = parse_file("IBW-495Z-LTX.mp4")
        self.assertIsNotNone(p1)
        self.assertEqual(p1.number, "IBW-495Z")
        self.assertEqual(p1.category, "censored")
        self.assertTrue(p1.is_cracked)
        self.assertEqual(p1.crack_model, "LTX")

        p2 = parse_file("[LTX]ID-037_restored（有水印）.mp4")
        self.assertIsNotNone(p2)
        self.assertEqual(p2.number, "ID-037")
        self.assertEqual(p2.category, "censored")
        self.assertTrue(p2.is_cracked)
        self.assertEqual(p2.crack_model, "LTX")

        p3 = parse_file("IDG-5401.mp4")
        self.assertIsNotNone(p3)
        self.assertEqual(p3.category, "domestic")

    def test_jav321_scraper(self):
        from unittest.mock import patch
        from javorganizer.scrapers import jav321
        from javorganizer.scrapers.base import HttpClient

        html = """
        <html><body>
        <div class="panel panel-info">
          <div class="panel-heading"><h3>ラグジュTV 692 <small>luxu-714 佐々木遥 21歳 モデル</small></h3></div>
          <div class="panel-body">
            <div class="row">
              <div class="col-md-3"><img class="img-responsive" src="https://www.jav321.com/images/luxutv/259luxu/714/pf_o1_259luxu-714.jpg"/></div>
              <div class="col-md-9">
                <b>出演者</b>: 佐々木遥 21歳 モデル <br/>
                <b>メーカー</b>: <a href="/company/1">ラグジュTV</a><br/>
                <b>ジャンル</b>: <a href="/g/1">スレンダー</a> <a href="/g/2">美乳</a><br/>
                <b>品番</b>: luxu-714<br/>
                <b>配信開始日</b>: 2017-06-18<br/>
                <b>収録時間</b>: 75 minutes<br/>
                <b>平均評価</b>: 4.3<br/>
              </div>
            </div>
            <div class="row"><div class="col-md-12">
              <video id="vjs_sample_player" poster="https://www.jav321.com/images/luxutv/259luxu/714/pb_e_259luxu-714.jpg"></video>
            </div></div>
            <div class="row"><div class="col-md-12">モデル体型で敏感なスレンダー美女が激しく乱れる！</div></div>
          </div>
        </div>
        <div class="col-xs-12 col-md-12"><img class="img-responsive" src="https://www.jav321.com//images/luxutv/259luxu/714/cap_e_0_259luxu-714.jpg"/></div>
        </body></html>
        """

        class FakeResp:
            status_code = 200
            url = "https://www.jav321.com/video/259luxu-714"
            encoding = "utf-8"
            text = html

        client = HttpClient(use_mp_proxy=False)
        with patch.object(client.session, "post", return_value=FakeResp()):
            meta = jav321.scrape(client, "259LUXU-714")

        self.assertIsNotNone(meta)
        self.assertEqual(meta.source, "jav321")
        self.assertEqual(meta.title, "ラグジュTV 692")
        self.assertEqual([a.name for a in meta.actors], ["佐々木遥"])
        self.assertEqual(meta.studio, "ラグジュTV")
        self.assertEqual(meta.release_date, "2017-06-18")
        self.assertEqual(meta.runtime, 75)
        self.assertEqual(meta.rating, 8.6)
        self.assertTrue(meta.poster_url.endswith("pf_o1_259luxu-714.jpg"))
        self.assertTrue(meta.cover_url.endswith("pb_e_259luxu-714.jpg"))
        self.assertEqual(meta.sample_images, ["https://www.jav321.com/images/luxutv/259luxu/714/cap_e_0_259luxu-714.jpg"])
        self.assertIn("スレンダー美女", meta.plot)

    def test_javmenu_scraper_and_reject_homepage(self):
        from bs4 import BeautifulSoup
        from javorganizer.scrapers import javmenu

        good_html = """
        <html><head><meta property="og:image" content="https://c0.jdbstatic.com/covers/3n/3n1AN.jpg"/></head>
        <body>
          <h1>KV-189 124分間ノンストップ撮影 篠田ゆう 免费AV在线看</h1>
          <div class="card-body">
            <div class="code d-flex mt-3"><span>番号: </span><a href="#">KV</a><span>-189</span></div>
            <div class="d-flex mt-1"><span>发佈于: </span><span>2017-04-07</span></div>
            <div class="d-flex mt-1"><span>时长: </span><span>125分钟</span></div>
            <div class="director d-flex"><span>导演: </span><a href="#"><span>ひつき</span></a></div>
            <div class="publisher d-flex"><span>出版: </span><a href="#"><span>ふらすぴ</span></a></div>
            <div class="maker d-flex"><span>製作: </span><a href="#"><span>FS.KnightsVisual</span></a></div>
            <div class="series d-flex"><span>系列: </span><a href="#"><span>○分間ノンストップ撮影</span></a></div>
            <a class="genre" href="#">中出</a>
            <a class="actress" href="#">篠田优</a>
          </div>
        </body></html>
        """
        home_fallback_html = "<html><body><h1>猜你喜歡</h1><div class='card-body'></div></body></html>"

        class FakeClient:
            def __init__(self, html):
                self.html = html
            def get_soup(self, url, **kw):
                return BeautifulSoup(self.html, "lxml")

        meta = javmenu.scrape(FakeClient(good_html), "KV-189")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.title_zh, "124分間ノンストップ撮影 篠田ゆう")
        self.assertEqual(meta.release_date, "2017-04-07")
        self.assertEqual(meta.runtime, 125)
        self.assertEqual(meta.director, "ひつき")
        self.assertEqual(meta.label, "ふらすぴ")
        self.assertEqual(meta.studio, "FS.KnightsVisual")
        self.assertEqual([a.name for a in meta.actors], ["篠田优"])
        self.assertEqual(meta.genres, ["中出"])
        self.assertIsNone(javmenu.scrape(FakeClient(home_fallback_html), "CAWD-932"))

    def test_javgg_scraper_isolated_from_sidebar(self):
        from bs4 import BeautifulSoup
        from javorganizer.scrapers import javgg

        search_html = '<html><body><a href="https://javgg.net/jav/kv-104-reduce-mosaic/">KV-104</a></body></html>'
        detail_html = """
        <html><head><meta property="og:image" content="https://javcode.net/KV-104 javgg.net.jpg"/></head>
        <body>
          <div id="cover">
            <div class="data">
              <h1>KV-104 Reduce Mosaic – Hibiki Ohtsuki 37 Prep Pacifier - JavGG.net</h1>
              <div class="extra"><span class="date">Dec. 07, 2012</span><span class="runtime">120 Min.</span></div>
              <div class="jav-meta-row"><div class="owye2">Cast:</div><div class="taglist"><a href="/star/ootsuki/">Ootsuki Hibiki</a></div></div>
              <div class="jav-meta-row"><div class="owye2">Genres:</div><div class="taglist"><a href="/genre/blow/">Blow</a></div></div>
              <div class="jav-meta-row"><div class="owye2">Maker:</div><div class="taglist"><a href="/maker/ei-ten/">Ei Ten</a></div></div>
              <div class="jav-meta-row"><div class="owye2">Label:</div><div class="taglist"><a href="/label/fs/">FS.KnightsVisual</a><a href="/label/kv-104-reduce-mosaic/">KV-104 Reduce Mosaic</a></div></div>
              <div class="jav-meta-row"><div class="owye2">Director:</div><div class="taglist"><a href="/director/hitsuki/">Hitsuki</a></div></div>
            </div>
          </div>
          <aside class="sidebar">
            <a href="/star/yui-hatano/">Yui Hatano (1304)</a>
            <a href="/maker/madonna/">Madonna (10762)</a>
          </aside>
        </body></html>
        """

        class FakeClient:
            def get_soup(self, url, **kw):
                return BeautifulSoup(search_html if "?s=" in url else detail_html, "lxml")

        meta = javgg.scrape(FakeClient(), "KV-104")
        self.assertIsNotNone(meta)
        self.assertEqual(meta.title, "Hibiki Ohtsuki 37 Prep Pacifier")
        self.assertEqual(meta.release_date, "2012-12-07")
        self.assertEqual(meta.runtime, 120)
        self.assertEqual([a.name for a in meta.actors], ["Ootsuki Hibiki"])
        self.assertEqual(meta.studio, "Ei Ten")
        self.assertEqual(meta.label, "FS.KnightsVisual")
        self.assertEqual(meta.director, "Hitsuki")
        self.assertEqual(meta.cover_url, "https://javcode.net/KV-104%20javgg.net.jpg")

    def test_engine_amateur_jav321_and_javgg_fallback_order(self):
        from unittest.mock import patch
        from javorganizer.models import JavMetadata, ParsedFile
        from javorganizer.scrapers.engine import ScraperEngine

        with tempfile.TemporaryDirectory() as td:
            eng = ScraperEngine(cache_dir=Path(td), use_mp_proxy=False)
            self.assertEqual(eng._route_sources("amateur")[0], "jav321")
            self.assertEqual(eng._route_sources("censored")[-1], "javgg")

            calls = []

            def fake_call(src, number):
                calls.append(src)
                if src == "jav321":
                    return JavMetadata(
                        number=number,
                        title="Amateur 714",
                        plot="Amateur plot",
                        cover_url="https://www.jav321.com/images/pb_e_714.jpg",
                        source="jav321",
                        sources_used=["jav321"],
                    )
                if src == "javdb":
                    return JavMetadata(
                        number=number,
                        title="KV-104 Title",
                        cover_url="https://c0.jdbstatic.com/x.jpg",
                        plot="some plot",
                        source="javdb",
                        sources_used=["javdb"],
                    )
                return None

            with patch.object(eng, "_call_source", side_effect=fake_call):
                meta = eng.scrape(ParsedFile(raw_name="259LUXU-714-LTX.mp4", number="259LUXU-714", category="amateur"), force_refresh=True)
                self.assertIsNotNone(meta)
                self.assertEqual(calls[0], "jav321")
                self.assertIn("javdb", calls)  # blocked jav321 image needs another source
                self.assertEqual(calls.count("avbase"), 1)

                calls.clear()
                meta2 = eng.scrape(ParsedFile(raw_name="CAWD-932.mp4", number="CAWD-932", category="censored"), force_refresh=True)
                self.assertIsNotNone(meta2)
                self.assertNotIn("javgg", calls)
                self.assertNotIn("javmenu", calls)

    def test_crop_poster_16_9_centered_vs_dvd_right(self):
        from PIL import Image, ImageDraw
        from javorganizer.artwork import crop_poster_from_cover

        # 800x538 classic DVD jacket -> crops right side (red)
        dvd = Image.new("RGB", (800, 538), (0, 0, 255))
        draw_dvd = ImageDraw.Draw(dvd)
        draw_dvd.rectangle([500, 0, 799, 537], fill=(255, 0, 0))
        cropped_dvd = crop_poster_from_cover(dvd)
        self.assertEqual(cropped_dvd.size, (363, 538))
        r, g, b = cropped_dvd.getpixel((cropped_dvd.width // 2, cropped_dvd.height // 2))
        self.assertGreater(r, 200)
        self.assertLess(b, 50)

        # 840x472 16:9 MGS cover -> crops center (green), ignoring blue right edge
        mgs = Image.new("RGB", (840, 472), (0, 0, 255))
        draw_mgs = ImageDraw.Draw(mgs)
        draw_mgs.rectangle([280, 0, 560, 471], fill=(0, 255, 0))
        cropped_mgs = crop_poster_from_cover(mgs)
        self.assertEqual(cropped_mgs.size, (318, 472))
        r2, g2, b2 = cropped_mgs.getpixel((cropped_mgs.width // 2, cropped_mgs.height // 2))
        self.assertGreater(g2, 200)
        self.assertLess(b2, 50)


class TestTranslationDictPack(unittest.TestCase):
    @staticmethod
    def _build_fixture_payloads():
        import gzip
        import hashlib
        import json
        from javorganizer.dict_pack import sha256_key

        act_raw = gzip.compress(json.dumps({sha256_key("三上悠亜"): "三上悠亞"}).encode("utf-8"))
        cat_raw = gzip.compress(
            json.dumps({sha256_key("ハイビジョン"): "高清", sha256_key("中出し"): "中出"}).encode("utf-8")
        )
        mak_raw = gzip.compress(json.dumps({sha256_key("プレステージ"): "蚊香社（PRESTIGE）"}).encode("utf-8"))
        lab_raw = gzip.compress(json.dumps({sha256_key("ティッシュ"): "Dish"}).encode("utf-8"))
        tit_raw = gzip.compress(
            (json.dumps([sha256_key("究極のビジュアル"), "终极视觉冲击"], ensure_ascii=False) + "\n").encode("utf-8")
        )

        files = {
            "actresses.json.gz": act_raw,
            "categories.json.gz": cat_raw,
            "makers.json.gz": mak_raw,
            "labels.json.gz": lab_raw,
            "titles.jsonl.gz": tit_raw,
        }
        manifest = {
            "schema": 1,
            "language": "zh-CN",
            "model": "Sakura-Test",
            "file": "titles.jsonl.gz",
            "count": 1,
            "sha256": hashlib.sha256(tit_raw).hexdigest(),
            "actresses": {"file": "actresses.json.gz", "count": 1, "sha256": hashlib.sha256(act_raw).hexdigest()},
            "categories": {"file": "categories.json.gz", "count": 2, "sha256": hashlib.sha256(cat_raw).hexdigest()},
            "makers": {"file": "makers.json.gz", "count": 1, "sha256": hashlib.sha256(mak_raw).hexdigest()},
            "labels": {"file": "labels.json.gz", "count": 1, "sha256": hashlib.sha256(lab_raw).hexdigest()},
        }
        files["manifest.json"] = json.dumps(manifest).encode("utf-8")
        files["version.txt"] = b"titles-20261213-test\n"
        return files

    def test_sync_incremental_and_corruption_guard(self):
        import gzip
        import hashlib
        import json
        from unittest.mock import patch
        from javorganizer.dict_pack import TranslationDictPack, sha256_key

        files = self._build_fixture_payloads()
        downloaded_urls = []

        class _Resp:
            def __init__(self, code: int, content: bytes):
                self.status_code = code
                self.content = content

            def iter_content(self, chunk_size: int = 8192):
                for i in range(0, len(self.content), 16):
                    yield self.content[i : i + 16]

            def close(self):
                pass

        def fake_get(url, headers=None, proxies=None, timeout=30, stream=False):
            downloaded_urls.append(url)
            name = url.rsplit("/", 1)[-1]
            if name in files:
                return _Resp(200, files[name])
            return _Resp(404, b"")

        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td)
            pack = TranslationDictPack(cache_dir=cdir, enabled=True, use_mp_proxy=False)
            self.assertFalse(hasattr(pack, "_tables"))
            with patch("javorganizer.dict_pack.requests.get", side_effect=fake_get):
                res1 = pack.sync(force=False)
                self.assertTrue(res1["ok"])
                self.assertTrue(res1["updated"])
                self.assertEqual(res1["version"], "titles-20261213-test")
                self.assertEqual(len(res1["downloaded"]), 5)
                self.assertTrue(pack.db_path.exists())
                self.assertEqual(res1["status"]["backend"], "sqlite")
                self.assertGreaterEqual(res1["status"]["db_size_mb"], 0.0)

                # Lookup converts Traditional Chinese output to Simplified Chinese
                self.assertEqual(pack.lookup_actress("三上悠亜"), "三上悠亚")
                self.assertEqual(pack.lookup_category("ハイビジョン"), "高清")
                self.assertEqual(pack.lookup_maker("プレステージ"), "蚊香社（PRESTIGE）")
                self.assertEqual(pack.lookup_label("ティッシュ"), "Dish")
                self.assertEqual(pack.lookup_title("究極のビジュアル"), "终极视觉冲击")

                # Incremental check with same version.txt skips manifest & .gz downloads
                downloaded_urls.clear()
                res2 = pack.sync(force=False)
                self.assertTrue(res2["ok"])
                self.assertFalse(res2["updated"])
                self.assertEqual(len(downloaded_urls), 1)
                self.assertTrue(downloaded_urls[0].endswith("/version.txt"))

                # Per-section incremental update: only titles.jsonl.gz changes (+55 titles)
                new_lines = [
                    json.dumps([sha256_key(f"タイトル_{i}"), f"中文标题_{i}"], ensure_ascii=False)
                    for i in range(55)
                ]
                new_tit_raw = gzip.compress(("\n".join(new_lines) + "\n").encode("utf-8"))
                inc_manifest = json.loads(files["manifest.json"].decode("utf-8"))
                inc_manifest["count"] = 55
                inc_manifest["sha256"] = hashlib.sha256(new_tit_raw).hexdigest()
                files["version.txt"] = b"titles-20261213-inc55\n"
                files["manifest.json"] = json.dumps(inc_manifest).encode("utf-8")
                files["titles.jsonl.gz"] = new_tit_raw

                downloaded_urls.clear()
                res_inc = pack.sync(force=False)
                self.assertTrue(res_inc["ok"])
                self.assertTrue(res_inc["updated"])
                self.assertEqual(res_inc["downloaded"], ["titles.jsonl.gz"])
                self.assertEqual(len(downloaded_urls), 3)
                self.assertEqual(pack.lookup_title("タイトル_42"), "中文标题_42")
                self.assertIsNone(pack.lookup_title("究極のビジュアル"))
                self.assertEqual(pack.lookup_actress("三上悠亜"), "三上悠亚")

                # SHA-256 mismatch when remote file does not match manifest hash
                bad_manifest = json.loads(files["manifest.json"].decode("utf-8"))
                bad_manifest["actresses"]["sha256"] = "0" * 64
                bad_files = dict(files)
                bad_files["version.txt"] = b"titles-20261213-bad-sha\n"
                bad_files["manifest.json"] = json.dumps(bad_manifest).encode("utf-8")
                bad_files["actresses.json.gz"] = b"tampered-bytes"
                files.clear()
                files.update(bad_files)

                res3 = pack.sync(force=False)
                self.assertFalse(res3["ok"])
                self.assertIn("SHA-256 mismatch", res3["error"])
                self.assertEqual(pack.lookup_actress("三上悠亜"), "三上悠亚")

                # Corrupted non-gzip payload even when manifest hash matches must fail validation
                bad_gz = b"corrupted-not-gzip"
                bad_manifest["actresses"]["sha256"] = hashlib.sha256(bad_gz).hexdigest()
                bad_files2 = dict(files)
                bad_files2["version.txt"] = b"titles-20261213-bad-gz\n"
                bad_files2["manifest.json"] = json.dumps(bad_manifest).encode("utf-8")
                bad_files2["actresses.json.gz"] = bad_gz
                files.clear()
                files.update(bad_files2)

                res4 = pack.sync(force=False)
                self.assertFalse(res4["ok"])
                self.assertEqual(pack.lookup_actress("三上悠亜"), "三上悠亚")

    def test_apply_to_metadata_overrides_and_translator_shortcircuit(self):
        import json
        import os
        import time
        from unittest.mock import patch
        from javorganizer.dict_pack import TranslationDictPack

        files = self._build_fixture_payloads()
        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td)
            # Legacy v1.3.3 .gz files in cache_dir auto-migrate to SQLite on first use
            for fname, data in files.items():
                (cdir / fname).write_bytes(data)

            # Custom overrides: fix Dish -> empty (suppress), override an unmatched actress
            ov_path = cdir / "overrides.json"
            ov_path.write_text(
                json.dumps(
                    {
                        "actresses": {"涼森れむ": "凉森玲梦"},
                        "labels": {"ティッシュ": ""},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )

            pack = TranslationDictPack(cache_dir=cdir, enabled=True, use_mp_proxy=False)
            self.assertIsNone(pack.lookup_label("ティッシュ"))
            self.assertEqual(pack.lookup_actress("涼森れむ"), "凉森玲梦")
            self.assertTrue(pack.db_path.exists())
            self.assertFalse((cdir / "actresses.json.gz").exists())
            self.assertEqual(pack.get_status()["counts"]["actresses"], 1)

            # Dynamic overrides edit takes effect immediately without restart
            time.sleep(0.02)
            ov_path.write_text(
                json.dumps(
                    {
                        "actresses": {"涼森れむ": "凉森玲梦（新）"},
                        "labels": {"ティッシュ": "纸巾厂"},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            os.utime(ov_path, ns=(time.time_ns(), time.time_ns() + 1_000_000))
            self.assertEqual(pack.lookup_actress("涼森れむ"), "凉森玲梦（新）")
            self.assertEqual(pack.lookup_label("ティッシュ"), "纸巾厂")

            # Restore override back for metadata test
            ov_path.write_text(
                json.dumps({"actresses": {"涼森れむ": "凉森玲梦"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.utime(ov_path, ns=(time.time_ns(), time.time_ns() + 2_000_000))

            meta = JavMetadata(
                number="ABF-001",
                title="究極のビジュアル",
                original_title="究極のビジュアル",
                studio="プレステージ",
                maker="プレステージ",
                label="プレステージ",
                actors=[ActorInfo(name="三上悠亜"), ActorInfo(name="涼森れむ")],
                genres=["ハイビジョン", "中出し", "未知分类"],
                tags=["ハイビジョン", "高清"],
            )
            tr = Translator(provider="off", dict_pack=pack, use_mp_proxy=False)
            out_meta = tr.translate_metadata(meta)
            self.assertEqual([a.name for a in out_meta.actors], ["三上悠亚", "凉森玲梦"])
            self.assertEqual(out_meta.genres, ["高清", "中出", "未知分类"])
            self.assertEqual(out_meta.tags, ["高清"])
            self.assertEqual(out_meta.studio, "蚊香社（PRESTIGE）")
            self.assertEqual(out_meta.maker, "蚊香社（PRESTIGE）")
            self.assertEqual(out_meta.label, "蚊香社（PRESTIGE）")
            self.assertEqual(out_meta.title_zh, "终极视觉冲击")

            # Short-circuit title lookup avoids Google/AI network calls
            tr_google = Translator(provider="google", dict_pack=pack, use_mp_proxy=False)
            with patch.object(tr_google, "_translate_google", side_effect=AssertionError("should not call google")):
                self.assertEqual(tr_google.translate_text("究極のビジュアル", kind="title"), "终极视觉冲击")

            # Domestic items are untouched by dict_pack
            dom = JavMetadata(number="MD-0001", category="domestic", actors=[ActorInfo(name="三上悠亜")])
            self.assertFalse(pack.apply_to_metadata(dom))
            self.assertEqual(dom.actors[0].name, "三上悠亜")


class TestV140Enhancements(unittest.TestCase):
    def test_extrafanart_download_and_skip_tiny_or_dup(self):
        from unittest.mock import patch
        from PIL import Image
        from javorganizer.artwork import generate_artwork_files

        big_cover = Image.new("RGB", (800, 538), (200, 40, 40))
        sample_ok_1 = Image.new("RGB", (600, 400), (40, 200, 40))
        sample_tiny = Image.new("RGB", (100, 80), (40, 40, 200))
        sample_ok_2 = Image.new("RGB", (640, 360), (200, 200, 40))
        sample_ok_3 = Image.new("RGB", (640, 360), (40, 200, 200))

        img_map = {
            "https://img.example/cover.jpg": big_cover,
            "https://img.example/s1.jpg": sample_ok_1,
            "https://img.example/tiny.jpg": sample_tiny,
            "https://img.example/s2.jpg": sample_ok_2,
            "https://img.example/s3.jpg": sample_ok_3,
        }

        with tempfile.TemporaryDirectory() as td, \
             patch("javorganizer.artwork.download_image", side_effect=lambda u, **kw: img_map.get(u)):
            saved = generate_artwork_files(
                out_dir=Path(td),
                stem="SSIS-001",
                cover_url="https://img.example/cover.jpg",
                watermark_enabled=False,
                sample_urls=[
                    "https://img.example/cover.jpg",
                    "https://img.example/s1.jpg",
                    "https://img.example/tiny.jpg",
                    "https://img.example/s2.jpg",
                    "https://img.example/s3.jpg",
                ],
                download_extrafanart=True,
                extrafanart_max=2,
                use_mp_proxy=False,
            )
            self.assertIn("extrafanart_1", saved)
            self.assertIn("extrafanart_2", saved)
            self.assertNotIn("extrafanart_3", saved)
            self.assertTrue((Path(td) / "extrafanart" / "fanart1.jpg").is_file())
            self.assertTrue((Path(td) / "extrafanart" / "fanart2.jpg").is_file())
            self.assertFalse((Path(td) / "extrafanart" / "fanart3.jpg").exists())

    def test_domestic_prefixes_and_anti_japanese_collision(self):
        from javorganizer.scrapers.engine import _is_japanese_collision_for_domestic

        for fn, expected_num in [
            ("RS-012 EP1.mp4", "RS-012-EP1"),
            ("HPP-001.mp4", "HPP-001"),
            ("RATW-001.mp4", "RATW-001"),
            ("MTVQ23-EP1.mp4", "MTVQ-23-EP1"),
        ]:
            p = parse_file(fn)
            self.assertIsNotNone(p, f"failed to parse {fn}")
            self.assertEqual(p.category, "domestic")
            self.assertEqual(p.number, expected_num)

        self.assertTrue(_is_japanese_collision_for_domestic(JavMetadata(number="RS-012", title="麗美", source="javmenu")))
        self.assertTrue(_is_japanese_collision_for_domestic(JavMetadata(number="RS-012", title="テスト", source="javdb")))
        self.assertTrue(
            _is_japanese_collision_for_domestic(
                JavMetadata(number="RS-012", title="中文片名", cover_url="https://pics.dmm.co.jp/a.jpg", source="javdb")
            )
        )
        self.assertFalse(
            _is_japanese_collision_for_domestic(
                JavMetadata(number="MD-0001", title="麻豆传媒特别企划", cover_url="https://madou.club/1.jpg", source="madou")
            )
        )

    def test_batch_offline_keywords_and_cloud115_cache_adapter(self):
        from unittest.mock import MagicMock
        from javorganizer.batch_offline import BatchOfflineManager
        from javorganizer.cloud115 import _StorageChainOperAdapter, _cache_get_folder, _cache_set_folder

        with tempfile.TemporaryDirectory() as td:
            mgr = BatchOfflineManager(
                data_dir=Path(td),
                get_config_fn=lambda: {"batch_offline_target_dir": "/自定义离线目录", "cloud115_watch_dirs": "/云下载"},
                get_owned_numbers_fn=set,
                trigger_scan_fn=lambda: None,
                notify_fn=lambda t, b: None,
            )
            self.assertEqual(mgr._resolve_target_dir({"batch_offline_target_dir": "/自定义离线目录"}), "/自定义离线目录")
            links = "\n".join([
                "ed2k://|file|ABF-001-LTX.mp4|2147483648|AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA|/",
                "ed2k://|file|SSIS-002.mp4|2147483648|BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB|/",
            ])
            imp = mgr.import_and_save_queue(links_text=links, dedup=False, keywords="LTX")
            self.assertEqual(imp["net_new"], 1)
            self.assertEqual(mgr.get_status()["total_items"], 1)

        sentinel = object()
        _cache_set_folder("u115", "/媒体库/小姐姐", sentinel)
        self.assertIs(_cache_get_folder("u115", "/媒体库/小姐姐"), sentinel)

        sc = MagicMock()
        sc.rename_file.return_value = True
        adapter = _StorageChainOperAdapter(sc)
        self.assertTrue(adapter.rename(sentinel, "new.mp4"))
        sc.rename_file.assert_called_once_with(sentinel, "new.mp4")

    def test_v140_ui_identity_defaults_and_page_cards(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        self.assertEqual(JavOrganizer.plugin_version, "2.4.10")
        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._enabled = True
        plugin._config = {"target_storage": "u115"}
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]), \
             patch.object(JavOrganizer, "_fetch_storage_options", return_value=[{"title": "115网盘 (u115)", "value": "u115"}]):
            form, defaults = plugin.get_form()

        form_str = str(form)
        for forbidden in ("JavAutoOrganizer", "javautoorganizer", "marvin", "/vol3", "/vol4", "艾薇"):
            self.assertNotIn(forbidden, form_str)
        for tab in ("base_tab", "ingest_tab", "naming_tab", "scrape_ai_tab", "artwork_sub_tab", "external_tab", "mteam_tab", "offline_tab", "tools_tab"):
            self.assertIn(tab, form_str)
        for old_tab in ("qb_tab", "cloud115_tab", "dedup_tab", "tgbot_tab"):
            self.assertNotIn(old_tab, form_str)
        for ctrl in ("extrafanart_enabled", "src_jav321", "dict_pack_enabled", "manual_rescrape_fill_missing", "tg_bot_token", "dedup_scan_dir"):
            self.assertIn(ctrl, form_str)

        self.assertEqual(defaults["target_storage"], "u115")
        self.assertEqual(defaults["local_transfer_mode"], "link")
        self.assertTrue(defaults["preserve_suffix"])
        self.assertEqual(defaults["manual_rescrape_on_exists"], "skip")
        self.assertEqual(defaults["dest_on_exists"], "skip")
        self.assertTrue(defaults["cloud115_enabled"])
        self.assertTrue(defaults["emby_refresh_enabled"])

        with tempfile.TemporaryDirectory() as td:
            plugin._data_dir = Path(td)
            plugin._history_db = Path(td) / "history.db"
            plugin._init_history_db()
            plugin._add_history("手动整理", "ABF-399", "美臀网红", "/云下载/ABF-399.mp4", "/媒体库/小姐姐/ABF-399/ABF-399.mp4", ["中字", "LTX"], "thunder", "成功", "ok")
            page_str = str(plugin.get_page())
        self.assertIn("组件运行状态", page_str)
        self.assertNotIn("手动整理入库进度", page_str)
        self.assertNotIn("115 批量离线入库进度", page_str)
        self.assertIn("最近整理记录", page_str)

    def test_progress_cards_auto_hide_and_manual_dismiss(self):
        import json
        from javorganizer import JavOrganizer

        with tempfile.TemporaryDirectory() as td:
            dp = Path(td)
            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._enabled = True
            plugin._config = {"target_storage": "u115"}
            plugin._data_dir = dp
            plugin._history_db = dp / "history.db"
            plugin._init_history_db()

            # 1) Clean completed states should auto-hide both progress cards
            (dp / "batch_offline_queue.json").write_text(
                json.dumps({"items": [{"num": "ABF-001"}], "skipped_owned": 0, "total_bytes": 1000}),
                encoding="utf-8",
            )
            (dp / "batch_offline_state.json").write_text(
                json.dumps(
                    {
                        "total_items": 1,
                        "next_index": 1,
                        "batches_done": 1,
                        "submitted": 1,
                        "already_in_115": 0,
                        "failed_items": [],
                        "status": "completed",
                        "paused_reason": "",
                        "updated_at": "2026-12-13 10:00:00",
                    }
                ),
                encoding="utf-8",
            )
            (dp / "manual_rescrape_status.json").write_text(
                json.dumps(
                    {
                        "running": False,
                        "total": 3,
                        "done": 3,
                        "ok": 3,
                        "skipped": 0,
                        "failed": 0,
                        "stop_reason": "",
                        "updated_at": "2026-12-13 10:00:00",
                    }
                ),
                encoding="utf-8",
            )
            page_clean = str(plugin.get_page())
            self.assertNotIn("115 批量离线入库进度", page_clean)
            self.assertNotIn("手动整理入库进度", page_clean)

            # 2) Failed / interrupted states should render both cards with dismiss button
            (dp / "batch_offline_state.json").write_text(
                json.dumps(
                    {
                        "total_items": 2,
                        "next_index": 1,
                        "batches_done": 1,
                        "submitted": 1,
                        "failed_items": [{"num": "ABF-002", "error": "err"}],
                        "status": "paused",
                        "paused_reason": "风控冷却中",
                        "updated_at": "2026-12-13 10:05:00",
                    }
                ),
                encoding="utf-8",
            )
            (dp / "manual_rescrape_status.json").write_text(
                json.dumps(
                    {
                        "running": False,
                        "total": 4,
                        "done": 2,
                        "ok": 1,
                        "skipped": 0,
                        "failed": 1,
                        "stop_reason": "用户手动中止",
                        "updated_at": "2026-12-13 10:06:00",
                    }
                ),
                encoding="utf-8",
            )
            page_issue = str(plugin.get_page())
            self.assertIn("115 批量离线入库进度", page_issue)
            self.assertIn("手动整理入库进度", page_issue)
            self.assertIn("plugin/JavOrganizer/dismiss_progress", page_issue)

            # 3) Manual dismiss hides both cards until updated_at changes
            res = plugin.api_dismiss_progress(target="all")
            self.assertTrue(res.get("success"))
            page_dismissed = str(plugin.get_page())
            self.assertNotIn("115 批量离线入库进度", page_dismissed)
            self.assertNotIn("手动整理入库进度", page_dismissed)

            # 4) Newer updated_at on manual task re-shows only manual card
            (dp / "manual_rescrape_status.json").write_text(
                json.dumps(
                    {
                        "running": False,
                        "total": 5,
                        "done": 3,
                        "ok": 2,
                        "skipped": 0,
                        "failed": 1,
                        "stop_reason": "网络异常",
                        "updated_at": "2026-12-13 10:10:00",
                    }
                ),
                encoding="utf-8",
            )
            page_new = str(plugin.get_page())
            self.assertNotIn("115 批量离线入库进度", page_new)
            self.assertIn("手动整理入库进度", page_new)

            # 5) Actively running manual task always renders even without failed items
            (dp / "manual_rescrape_status.json").write_text(
                json.dumps(
                    {
                        "running": True,
                        "total": 5,
                        "done": 1,
                        "ok": 1,
                        "skipped": 0,
                        "failed": 0,
                        "current": "SSIS-001",
                        "updated_at": "2026-12-13 10:11:00",
                    }
                ),
                encoding="utf-8",
            )
            page_running = str(plugin.get_page())
            self.assertIn("手动整理入库进度", page_running)
            self.assertNotIn("plugin/JavOrganizer/dismiss_progress", page_running)

    def test_v142_batch_offline_upload_and_standalone_tab(self):
        import base64
        import zipfile
        from unittest.mock import patch
        from javorganizer import JavOrganizer

        with tempfile.TemporaryDirectory() as td:
            dp = Path(td)
            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._enabled = True
            plugin._config = {"target_storage": "u115"}
            plugin._data_dir = dp
            plugin._history_db = dp / "history.db"
            plugin._init_history_db()
            plugin._batch_offline = plugin._build_batch_offline_manager()

            with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
                 patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]), \
                 patch.object(JavOrganizer, "_fetch_storage_options", return_value=[{"title": "115网盘 (u115)", "value": "u115"}]):
                form, defaults = plugin.get_form()

            # Verify offline_tab is a standalone top-level VTab and uses VFileInput + VCombobox
            tabs = []
            offline_window = None
            def _walk(node):
                nonlocal offline_window
                if isinstance(node, list):
                    for item in node:
                        _walk(item)
                elif isinstance(node, dict):
                    if node.get("component") == "VTab":
                        tabs.append(node.get("props", {}).get("value"))
                    if node.get("component") == "VWindowItem" and node.get("props", {}).get("value") == "offline_tab":
                        offline_window = node
                    for v in node.values():
                        _walk(v)
            _walk(form)
            self.assertEqual(len(tabs), 9)
            self.assertIn("offline_tab", tabs)
            self.assertIsNotNone(offline_window)
            ow_str = str(offline_window)
            self.assertIn("VFileInput", ow_str)
            self.assertIn("onUpdate:modelValue", ow_str)
            self.assertIn("VCombobox", ow_str)
            self.assertNotIn("VExpansionPanels", ow_str)
            self.assertNotIn("VPathField", ow_str)
            self.assertEqual(defaults.get("batch_offline_upload_b64"), "")
            self.assertEqual(defaults.get("batch_offline_upload_name"), "")

            # Save uploaded .txt file & verify path sanitization + listing
            txt_raw = b"ed2k://|file|JUR-444.mp4|1000|111|/\ned2k://|file|SSIS-924.mp4|2000|222|/\n"
            txt_b64 = "data:text/plain;base64," + base64.b64encode(txt_raw).decode("ascii")
            saved_txt = plugin._save_uploaded_batch_offline_file("../../evil_path/my links.txt", txt_b64)
            self.assertIsNotNone(saved_txt)
            self.assertEqual(saved_txt.parent, dp / "uploads")
            self.assertTrue(saved_txt.name.endswith(".txt"))
            self.assertEqual(saved_txt.read_bytes(), txt_raw)

            # Save uploaded .zip file & verify listing
            zip_buf_path = dp / "tmp_src.zip"
            with zipfile.ZipFile(zip_buf_path, "w") as zf:
                zf.writestr("pack.txt", "ed2k://|file|ABF-399.mp4|3000|333|/\n")
            zip_b64 = base64.b64encode(zip_buf_path.read_bytes()).decode("ascii")
            saved_zip = plugin._save_uploaded_batch_offline_file("pack.zip", zip_b64)
            self.assertIsNotNone(saved_zip)
            listed = plugin._list_batch_offline_files()
            self.assertIn(str(saved_txt), listed)
            self.assertIn(str(saved_zip), listed)

            # Oversized upload rejected
            with self.assertRaises(ValueError):
                plugin._save_uploaded_batch_offline_file("big.txt", base64.b64encode(b"a" * (20 * 1024 * 1024 + 1)).decode("ascii"))

            # End-to-end init_plugin upload clears b64 blob and writes batch_offline_file
            saved_cfgs = []
            plugin._tg_bot = None
            plugin._manual_rescrape_status = {"running": False}
            plugin._batch_retranslate_status = {"running": False}
            plugin.stop_service = lambda: None
            plugin.update_config = lambda c, pid=None: saved_cfgs.append(dict(c))
            plugin._send_plugin_notify = lambda *a, **kw: None
            plugin.init_plugin(
                {
                    "enabled": True,
                    "batch_offline_upload_name": "fresh_list.txt",
                    "batch_offline_upload_b64": txt_b64,
                    "_bo_upload_tip": "ready",
                    "batch_offline_action": "none",
                }
            )
            self.assertTrue(saved_cfgs)
            last_cfg = saved_cfgs[-1]
            self.assertEqual(last_cfg.get("batch_offline_upload_b64"), "")
            self.assertEqual(last_cfg.get("batch_offline_upload_name"), "")
            self.assertEqual(last_cfg.get("_bo_upload_tip"), "")
            self.assertEqual(last_cfg.get("batch_offline_file"), str(dp / "uploads" / "fresh_list.txt"))
            self.assertTrue(Path(last_cfg["batch_offline_file"]).is_file())

    def test_v143_batch_offline_download_only_mode(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer
        from javorganizer.batch_offline import BatchOfflineManager, _BO_RT

        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._enabled = True
        plugin._config = {"target_storage": "u115"}
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]), \
             patch.object(JavOrganizer, "_fetch_storage_options", return_value=[{"title": "115网盘 (u115)", "value": "u115"}]):
            form, defaults = plugin.get_form()
        self.assertIn("batch_offline_download_only", str(form))
        self.assertIs(defaults.get("batch_offline_download_only"), False)

        class FakeResp:
            def __init__(self, data, status=200):
                self._data = data
                self.status_code = status

            def json(self):
                return self._data

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            scans = []
            alerts = []
            waits = []
            mgr = BatchOfflineManager(
                data_dir=root,
                get_config_fn=lambda: {
                    "cloud115_cookie": "UID=12345_A1_999; CID=c; SEID=s",
                    "cloud115_watch_dirs": "/云下载",
                    "batch_offline_target_dir": "/离线下载",
                    "batch_offline_download_only": True,
                },
                get_owned_numbers_fn=set,
                trigger_scan_fn=lambda: scans.append(True),
                notify_fn=lambda t, txt: alerts.append((t, txt)),
            )
            mgr.import_and_save_queue(
                links_text=(
                    "ed2k://|file|JUR-444.mp4|3000000000|111|/\n"
                    "ed2k://|file|SSIS-924.mp4|3000000000|222|/\n"
                ),
                ed2k_only=True,
                dedup=True,
            )

            def fake_get(url, **kw):
                if "files/getid" in url:
                    return FakeResp({"id": "777"})
                if "get_quota_package_info" in url:
                    return FakeResp({"state": True, "surplus": 500})
                if "offline&ac=space" in url:
                    return FakeResp({"state": True, "sign": "sig", "time": 123456})
                if "webapi.115.com/files?cid=" in url:
                    return FakeResp({"state": True, "count": 0})
                return FakeResp({})

            def fake_post(url, **kw):
                return FakeResp({"state": True, "result": [{"state": True}]})

            def fake_wait_stop(ev, sec):
                waits.append(sec)
                return False

            def fail_drain(*a, **kw):
                raise AssertionError("_wait_for_drain must not be called in download_only mode")

            with patch("javorganizer.batch_offline.requests.get", side_effect=fake_get), \
                 patch("javorganizer.batch_offline.requests.post", side_effect=fake_post), \
                 patch("javorganizer.batch_offline._wait_stop", side_effect=fake_wait_stop), \
                 patch.object(BatchOfflineManager, "_wait_for_drain", side_effect=fail_drain):
                mgr.start(batch_size=1, cooldown=10, notify=True, download_only=True)
                if _BO_RT.get("thread"):
                    _BO_RT["thread"].join(timeout=5)

            st = mgr.get_status()
            self.assertEqual(st["status"], "completed")
            self.assertEqual(st["batches_done"], 2)
            self.assertEqual(st["next_index"], 2)
            self.assertEqual(st["submitted"], 2)
            self.assertEqual(len(scans), 0)
            self.assertEqual(waits, [10])

    def test_v144_batch_offline_auto_suffix_and_batch_rename(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer
        from javorganizer.batch_offline import (
            BatchOfflineManager,
            _BO_RT,
            append_suffix_to_filename,
            normalize_suffix_tag,
            rewrite_ed2k_url_with_suffix,
        )

        # Pure helper edge cases
        self.assertEqual(normalize_suffix_tag("  ltx "), "LTX")
        self.assertEqual(normalize_suffix_tag("-ltx-c "), "LTX-C")
        self.assertEqual(append_suffix_to_filename("JUR-444.mp4", "ltx"), "JUR-444-LTX.mp4")
        self.assertEqual(append_suffix_to_filename("JUR-444-LTX.mp4", "ltx"), "JUR-444-LTX.mp4")
        self.assertEqual(append_suffix_to_filename("JUR-444-C.mp4", "LTX-C"), "JUR-444-C-LTX.mp4")

        orig_ed2k = "ed2k://|file|JUR-444.mp4|12120717966|44dde8eb8a5a9e49137ec2cb1360149b|/"
        rewritten = rewrite_ed2k_url_with_suffix(orig_ed2k, "ltx")
        self.assertEqual(rewritten, "ed2k://|file|JUR-444-LTX.mp4|12120717966|44dde8eb8a5a9e49137ec2cb1360149b|/")
        orig_mag = "magnet:?xt=urn:btih:1c09e196ef0eb2a53dea607d5a2421b18845e4ad&dn=HMN-094"
        self.assertEqual(rewrite_ed2k_url_with_suffix(orig_mag, "ltx"), orig_mag)

        # Form field & default
        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._enabled = True
        plugin._config = {"target_storage": "u115"}
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]), \
             patch.object(JavOrganizer, "_fetch_storage_options", return_value=[{"title": "115网盘 (u115)", "value": "u115"}]):
            form, defaults = plugin.get_form()
        self.assertIn("batch_offline_suffix", str(form))
        self.assertEqual(defaults.get("batch_offline_suffix"), "")

        class FakeResp:
            def __init__(self, data, status=200):
                self._data = data
                self.status_code = status

            def json(self):
                return self._data

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            events = []
            submitted_urls = []
            rename_payloads = []
            mgr = BatchOfflineManager(
                data_dir=root,
                get_config_fn=lambda: {
                    "cloud115_cookie": "UID=12345_A1_999; CID=c; SEID=s",
                    "cloud115_watch_dirs": "/云下载",
                    "batch_offline_target_dir": "/云下载_LTX",
                    "batch_offline_suffix": "ltx",
                },
                get_owned_numbers_fn=set,
                trigger_scan_fn=lambda: events.append("scan"),
                notify_fn=lambda t, txt: None,
            )
            mgr.import_and_save_queue(
                links_text=(
                    f"{orig_ed2k}\n"
                    "ed2k://|file|SSIS-924-LTX.mp4|5803015256|CDEE81B4B6C858DE13D4173C247D2ED3|/\n"
                ),
                ed2k_only=True,
                dedup=True,
            )

            def fake_get(url, **kw):
                if "files/getid" in url:
                    return FakeResp({"id": "777"})
                if "get_quota_package_info" in url:
                    return FakeResp({"state": True, "surplus": 500})
                if "offline&ac=space" in url:
                    return FakeResp({"state": True, "sign": "sig", "time": 123456})
                if "webapi.115.com/files?cid=777" in url:
                    return FakeResp(
                        {
                            "state": True,
                            "count": 3,
                            "data": [
                                {"fid": "f1", "n": "JUR-444.mp4"},
                                {"fid": "f2", "n": "SSIS-924-LTX.mp4"},
                                {"fid": "f3", "n": "OTHER-999.mp4"},
                            ],
                        }
                    )
                return FakeResp({"state": True, "data": []})

            def fake_post(url, data=None, **kw):
                if "add_task_urls" in url:
                    submitted_urls.append(dict(data or {}))
                    events.append("submit")
                    return FakeResp({"state": True, "result": [{"state": True}, {"state": True}]})
                if "files/batch_rename" in url:
                    rename_payloads.append(dict(data or {}))
                    events.append("rename")
                    return FakeResp({"state": True})
                return FakeResp({"state": True})

            with patch("javorganizer.batch_offline.requests.get", side_effect=fake_get), \
                 patch("javorganizer.batch_offline.requests.post", side_effect=fake_post), \
                 patch("javorganizer.batch_offline._wait_stop", return_value=False):
                mgr.start(batch_size=10, cooldown=10, notify=False, suffix="ltx")
                if _BO_RT.get("thread"):
                    _BO_RT["thread"].join(timeout=5)

            self.assertTrue(submitted_urls)
            self.assertEqual(
                submitted_urls[0].get("url[0]"),
                "ed2k://|file|JUR-444-LTX.mp4|12120717966|44dde8eb8a5a9e49137ec2cb1360149b|/",
            )
            self.assertEqual(
                submitted_urls[0].get("url[1]"),
                "ed2k://|file|SSIS-924-LTX.mp4|5803015256|CDEE81B4B6C858DE13D4173C247D2ED3|/",
            )
            self.assertEqual(rename_payloads, [{"files_new_name[f1]": "JUR-444-LTX.mp4"}])
            self.assertEqual(events[:3], ["submit", "rename", "scan"])

    def test_v145_batch_offline_clean_junk_ads(self):
        from unittest.mock import patch
        from javorganizer import JavOrganizer
        from javorganizer.batch_offline import BatchOfflineManager, _BO_RT

        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._enabled = True
        plugin._config = {"target_storage": "u115"}
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]), \
             patch.object(JavOrganizer, "_fetch_storage_options", return_value=[{"title": "115网盘 (u115)", "value": "u115"}]):
            form, defaults = plugin.get_form()
        self.assertIn("batch_offline_clean_junk", str(form))
        self.assertIs(defaults.get("batch_offline_clean_junk"), True)

        class FakeResp:
            def __init__(self, data, status=200):
                self._data = data
                self.status_code = status

            def json(self):
                return self._data

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            events = []
            delete_payloads = []
            rename_payloads = []
            mgr = BatchOfflineManager(
                data_dir=root,
                get_config_fn=lambda: {
                    "cloud115_cookie": "UID=12345_A1_999; CID=c; SEID=s",
                    "cloud115_watch_dirs": "/云下载",
                    "batch_offline_target_dir": "/离线下载",
                    "batch_offline_suffix": "LTX",
                    "batch_offline_clean_junk": True,
                },
                get_owned_numbers_fn=set,
                trigger_scan_fn=lambda: events.append("scan"),
                notify_fn=lambda t, txt: None,
            )
            mgr.import_and_save_queue(
                links_text="ed2k://|file|JUR-444.mp4|3000000000|111|/\n",
                ed2k_only=True,
                dedup=True,
            )

            def fake_get(url, **kw):
                if "files/getid" in url:
                    return FakeResp({"id": "777"})
                if "get_quota_package_info" in url:
                    return FakeResp({"state": True, "surplus": 500})
                if "offline&ac=space" in url:
                    return FakeResp({"state": True, "sign": "sig", "time": 123456})
                if "webapi.115.com/files?cid=777" in url:
                    return FakeResp(
                        {
                            "state": True,
                            "count": 1,
                            "data": [{"cid": "sub_1", "n": "JUR-444"}],
                        }
                    )
                if "webapi.115.com/files?cid=sub_1" in url:
                    return FakeResp(
                        {
                            "state": True,
                            "data": [
                                {"fid": "v_real", "n": "JUR-444.mp4", "s": 3_000_000_000},
                                {"fid": "sub_real", "n": "JUR-444.chs.srt", "s": 50_000},
                                {"fid": "j_url", "n": "最新地址.url", "s": 200},
                                {"fid": "j_html", "n": "扫码看片.html", "s": 1024},
                                {"fid": "j_promo", "n": "宣传最新地址.mp4", "s": 2_000_000},
                            ],
                        }
                    )
                return FakeResp({"state": True, "data": []})

            def fake_post(url, data=None, **kw):
                if "add_task_urls" in url:
                    events.append("submit")
                    return FakeResp({"state": True, "result": [{"state": True}]})
                if "rb/delete" in url:
                    delete_payloads.append(dict(data or {}))
                    events.append("delete_junk")
                    return FakeResp({"state": True})
                if "files/batch_rename" in url:
                    rename_payloads.append(dict(data or {}))
                    events.append("rename")
                    return FakeResp({"state": True})
                return FakeResp({"state": True})

            with patch("javorganizer.batch_offline.requests.get", side_effect=fake_get), \
                 patch("javorganizer.batch_offline.requests.post", side_effect=fake_post), \
                 patch("javorganizer.batch_offline._wait_stop", return_value=False):
                mgr.start(batch_size=10, cooldown=10, notify=False, suffix="LTX", clean_junk=True)
                if _BO_RT.get("thread"):
                    _BO_RT["thread"].join(timeout=5)

            self.assertEqual(len(delete_payloads), 1)
            del_p = delete_payloads[0]
            self.assertEqual(del_p.get("pid"), "sub_1")
            deleted_fids = {v for k, v in del_p.items() if k.startswith("fid[")}
            self.assertEqual(deleted_fids, {"j_url", "j_html", "j_promo"})
            self.assertEqual(rename_payloads, [{"files_new_name[v_real]": "JUR-444-LTX.mp4"}])
            self.assertEqual(events, ["submit", "delete_junk", "rename", "scan"])

    def test_v146_folder_cache_strict_serial_and_storage_fkey(self):
        import threading
        from unittest.mock import MagicMock, patch
        from app.schemas import FileItem
        from javorganizer import JavOrganizer
        from javorganizer.batch_offline import BatchOfflineManager
        from javorganizer.cloud115 import Cloud115Watcher, _FOLDER_ITEM_CACHE, _cache_set_folder

        # 1) ensure_u115_folder starts from deepest cached ancestor & avoids get_item("/")
        _FOLDER_ITEM_CACHE.clear()
        parent_path = "/媒体库/小姐姐/岛国AV/无码破解"
        cached_parent = FileItem(storage="u115", type="dir", path=parent_path + "/", name="无码破解", fileid="p_100")
        _cache_set_folder("u115", parent_path, cached_parent)

        queried_paths = []
        created_calls = []
        mock_sc = MagicMock()

        def fake_get_item(item):
            queried_paths.append(item.path)
            return None

        def fake_create_folder(parent, name):
            created_calls.append((parent.fileid, name))
            return FileItem(storage="u115", type="dir", path=f"{parent.path.rstrip('/')}/{name}/", name=name, fileid="c_200")

        mock_sc.get_item.side_effect = fake_get_item
        mock_sc.create_folder.side_effect = fake_create_folder

        res_dir = Cloud115Watcher.ensure_u115_folder(mock_sc, f"{parent_path}/JUR-444", storage_name="u115")
        self.assertIsNotNone(res_dir)
        self.assertEqual(res_dir.fileid, "c_200")
        self.assertNotIn("/", queried_paths)
        self.assertEqual(created_calls, [("p_100", "JUR-444")])
        self.assertTrue(all("JUR-444" in p for p in queried_paths))

        # 2) Strict serial drain: must not exit early while is_organizing_fn() is True
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            org_states = [True, True, False]
            idx = {"i": 0}

            def is_org():
                pos = min(idx["i"], len(org_states) - 1)
                idx["i"] += 1
                return org_states[pos]

            mgr = BatchOfflineManager(
                data_dir=root,
                get_config_fn=lambda: {},
                get_owned_numbers_fn=set,
                trigger_scan_fn=lambda: None,
                is_organizing_fn=is_org,
            )
            stop_ev = threading.Event()
            st = {"watch_items_now": 0}
            with patch.object(BatchOfflineManager, "_count_watch_items", return_value=0), \
                 patch("javorganizer.batch_offline._wait_stop", return_value=False):
                mgr._wait_for_drain(
                    stop_ev=stop_ev,
                    hdr={},
                    cid="777",
                    target_floor=15,
                    batch_no=1,
                    wait_timeout=600,
                    state=st,
                )
            self.assertEqual(idx["i"], 3)

            # 3) run_cloud115_watch passes storage_name and marks skipped_no_meta using {storage}: prefix
            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._data_dir = root
            plugin._history_db = root / "history.db"
            plugin._init_history_db()
            plugin._watcher = Cloud115Watcher(root / "cloud115.db")
            plugin._scan_lock = threading.Lock()
            plugin._last_115_full_scan = 0.0
            plugin._enabled = True
            plugin._config = {"cloud115_enabled": True, "target_storage": "115网盘Plus"}
            plugin._scraper = MagicMock()
            plugin._scraper.scrape.return_value = None
            plugin._translator = MagicMock()
            plugin._sub_finder = MagicMock()

            vid = FileItem(storage="115网盘Plus", type="file", path="/云下载/UNK-999.mp4", name="UNK-999.mp4", fileid="fid_plus_1")
            seen_storage_args = []

            def fake_scan(storagechain, watch_dirs, exclude_dirs, min_video_size_mb=50, storage_name="u115"):
                seen_storage_args.append(storage_name)
                return [(vid, [], None)]

            with patch("javorganizer.StorageChain", return_value=MagicMock()), \
                 patch.object(plugin, "_get_cloud_oper", return_value=MagicMock()), \
                 patch.object(plugin._watcher, "scan_watch_dirs", side_effect=fake_scan), \
                 patch.object(plugin, "_send_plugin_notify"):
                plugin.run_cloud115_watch(force=True)

            self.assertEqual(seen_storage_args, ["115网盘Plus"])
            self.assertTrue(plugin._watcher.is_processed("115网盘Plus:fid_plus_1"))
            self.assertFalse(plugin._watcher.is_processed("u115:fid_plus_1"))

    def test_v147_sakura_translator_and_lan_bypass(self):
        from unittest.mock import MagicMock, patch
        from javorganizer.translator import (
            DEFAULT_SAKURA_MODEL,
            SAKURA_V3_SYSTEM_PROMPT,
            Translator,
            _build_sakura_chat_url,
            _is_private_or_local_url,
        )

        # 1) Private / local URL detection
        self.assertTrue(_is_private_or_local_url("http://192.168.0.30:8080/v1"))
        self.assertTrue(_is_private_or_local_url("http://127.0.0.1:8080"))
        self.assertTrue(_is_private_or_local_url("http://localhost:11434/v1"))
        self.assertTrue(_is_private_or_local_url("http://mac-studio.local:8080/v1"))
        self.assertFalse(_is_private_or_local_url("https://api.deepseek.com/v1"))
        self.assertFalse(_is_private_or_local_url("https://generativelanguage.googleapis.com"))

        self.assertEqual(_build_sakura_chat_url("http://192.168.0.30:8080"), "http://192.168.0.30:8080/v1/chat/completions")
        self.assertEqual(_build_sakura_chat_url("http://192.168.0.30:8080/v1/"), "http://192.168.0.30:8080/v1/chat/completions")
        self.assertEqual(_build_sakura_chat_url("http://192.168.0.30:8080/v1/chat/completions"), "http://192.168.0.30:8080/v1/chat/completions")

        # 2) Sakura readiness without API key & LAN proxy bypass
        tr = Translator(
            provider="sakura",
            api_key="",
            model="",
            base_url="http://192.168.0.30:8080/v1",
            proxy="http://127.0.0.1:7890",
            use_mp_proxy=False,
        )
        self.assertEqual(tr.model, DEFAULT_SAKURA_MODEL)
        self.assertTrue(tr.is_ai_ready())
        self.assertFalse(Translator(provider="sakura", base_url="").is_ai_ready())
        self.assertTrue(Translator(provider="openai", api_key="", base_url="http://192.168.0.30:8080/v1").is_ai_ready())
        self.assertFalse(Translator(provider="openai", api_key="", base_url="https://api.deepseek.com").is_ai_ready())

        captured_posts = []

        class FakeResp:
            def __init__(self, content_txt):
                self.status_code = 200
                self._content = content_txt
                self.text = content_txt

            def json(self):
                return {"choices": [{"message": {"content": self._content}}]}

        class FakeSession:
            def __init__(self):
                self.trust_env = True

            def post(self, url, json=None, headers=None, proxies=None, timeout=None):
                captured_posts.append({
                    "url": url,
                    "trust_env": self.trust_env,
                    "proxies": proxies,
                    "timeout": timeout,
                    "payload": json,
                })
                return FakeResp("測試譯文結果")

            def close(self):
                pass

        with patch("javorganizer.translator.requests.Session", return_value=FakeSession()):
            out = tr._translate_sakura("テスト原文", history="前文摘要")
        self.assertEqual(out, "測試譯文結果")
        self.assertEqual(len(captured_posts), 1)
        req_info = captured_posts[0]
        self.assertEqual(req_info["url"], "http://192.168.0.30:8080/v1/chat/completions")
        self.assertFalse(req_info["trust_env"])
        self.assertIsNone(req_info["proxies"])
        self.assertEqual(req_info["timeout"][0], 3.0)
        self.assertEqual(req_info["payload"]["messages"][0]["content"], SAKURA_V3_SYSTEM_PROMPT)
        self.assertIn("历史翻译：前文摘要", req_info["payload"]["messages"][1]["content"])
        self.assertIn("テスト原文", req_info["payload"]["messages"][1]["content"])

        # 3) translate_title_and_plot with Sakura avoids JSON prompt & passes title as history for plot
        calls = []

        def fake_sakura(text, glossary="", history="", extra_glossary=None):
            calls.append((text, history))
            if "タイトル" in text:
                return "繁體中文標題"
            return "劇情簡介內容"

        with patch.object(tr, "_translate_sakura", side_effect=fake_sakura):
            t_zh, p_zh, used_ai = tr.translate_title_and_plot("日本語タイトル", "あらすじ本文")
        self.assertTrue(used_ai)
        self.assertEqual(t_zh, "繁体中文标题")
        self.assertEqual(p_zh, "剧情简介内容")
        self.assertEqual(calls, [("日本語タイトル\nあらすじ本文", ""),
                                 ("日本語タイトル", ""), ("あらすじ本文", "繁体中文标题")])

        # Offline fallback respects fallback_google_on_block
        with patch.object(tr, "_translate_sakura", return_value=""), \
             patch.object(tr, "_translate_google", return_value="谷歌兜底标题"):
            t2, p2, u2 = tr.translate_title_and_plot("タイトル", "あらすじ", fallback_google_on_block=True)
            self.assertFalse(u2)
            self.assertEqual(t2, "谷歌兜底标题")
            t3, p3, u3 = tr.translate_title_and_plot("タイトル", "あらすじ", fallback_google_on_block=False)
            self.assertFalse(u3)
            self.assertEqual(t3, "")

        # 4) SRT block translation using Sakura native line-by-line mode & mismatch fallback
        srt_src = (
            "1\n00:00:01,000 --> 00:00:03,000\nおはよう\n\n"
            "2\n00:00:04,000 --> 00:00:06,000\nこんにちは\n元気ですか\n"
        )
        with patch.object(tr, "_translate_sakura", return_value="早安\n你好 \\n 还好吗"):
            srt_out = tr.translate_srt_blocks(srt_src)
        self.assertIn("1\n00:00:01,000 --> 00:00:03,000\n早安", srt_out)
        self.assertIn("2\n00:00:04,000 --> 00:00:06,000\n你好\n还好吗", srt_out)

    def test_v148_sakura_dynamic_glossary_and_actress_injection(self):
        from unittest.mock import MagicMock, patch
        from javorganizer import JavOrganizer
        from javorganizer.models import JavMetadata
        from javorganizer.translator import Translator, parse_custom_glossary

        # 1) Custom glossary parser supports ->, =, #note, comments
        parsed = parse_custom_glossary(
            "# comment line\n"
            "固定バイブ->震动道具 #自定义覆盖\n"
            "潮吹き=潮吹\n"
            "badlinewithoutsep\n"
        )
        self.assertEqual(parsed, [("固定バイブ", "震动道具", "自定义覆盖"), ("潮吹き", "潮吹", "")])

        # 2) Dynamic matching: only terms present in input are included, custom overrides built-in
        tr = Translator(
            provider="sakura",
            base_url="http://192.168.0.30:8080/v1",
            custom_glossary="固定バイブ->特制震动棒 #个人偏好",
            use_mp_proxy=False,
        )
        sample = "夫には口が裂けても言えません...息子の悪友に固定バイブとデカチンで調教されて膣イキ足ガク中出しアクメ"
        gl_str = tr.build_sakura_glossary(sample)
        self.assertIn("口が裂けても言えません->打死也不能说 #惯用语", gl_str)
        self.assertIn("固定バイブ->特制震动棒 #个人偏好", gl_str)
        self.assertNotIn("固定バイブ->固定震动棒", gl_str)
        self.assertIn("デカチン->大肉棒", gl_str)
        self.assertIn("膣イキ->阴道高潮", gl_str)
        self.assertNotIn("パイズリ->乳交", gl_str)

        # 3) translate_metadata extracts Japanese actress names before dict_pack overwrites meta.actors
        fake_dp = MagicMock()
        fake_dp.enabled = True
        fake_dp.lookup_actress.side_effect = lambda name: "凉森玲梦" if name == "涼森れむ" else None
        fake_dp.lookup_title.return_value = ""

        def fake_apply(m):
            m.actors = ["凉森玲梦"]
            return True

        fake_dp.apply_to_metadata.side_effect = fake_apply

        tr2 = Translator(
            provider="sakura",
            base_url="http://192.168.0.30:8080/v1",
            dict_pack=fake_dp,
            use_mp_proxy=False,
        )
        seen_user_prompts = []

        class FakeResp:
            def __init__(self, txt):
                self.status_code = 200
                self._txt = txt
                self.text = txt

            def json(self):
                return {"choices": [{"message": {"content": self._txt}}]}

        class FakeSession:
            def __init__(self):
                self.trust_env = True

            def post(self, url, json=None, headers=None, proxies=None, timeout=None):
                seen_user_prompts.append(json["messages"][1]["content"])
                return FakeResp("译文输出")

            def close(self):
                pass

        meta = JavMetadata(
            number="ABP-999",
            title="専属 涼森れむ AV DEBUT",
            original_title="専属 涼森れむ AV DEBUT",
            plot="涼森れむが初体験",
            actors=["涼森れむ"],
        )
        with patch("javorganizer.translator.requests.Session", return_value=FakeSession()):
            out_meta = tr2.translate_metadata(meta)

        self.assertEqual(out_meta.actors, ["凉森玲梦"])
        self.assertEqual(len(seen_user_prompts), 3)
        self.assertIn("涼森れむ->凉森玲梦 #女优名", seen_user_prompts[0])
        self.assertIn("AV DEBUT->AV出道", seen_user_prompts[0])
        self.assertIn("涼森れむ->凉森玲梦 #女优名", seen_user_prompts[1])
        self.assertIn("历史翻译：译文输出", seen_user_prompts[2])

        # 4) UI form contains sakura_custom_glossary and 14B preset
        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._enabled = True
        plugin._config = {"target_storage": "u115"}
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]), \
             patch.object(JavOrganizer, "_fetch_storage_options", return_value=[{"title": "115网盘 (u115)", "value": "u115"}]):
            form, defaults = plugin.get_form()
        form_str = str(form)
        self.assertIn("sakura_custom_glossary", form_str)
        self.assertIn("Sakura-GalTransl-14B-v3.8", form_str)
        self.assertEqual(defaults.get("sakura_custom_glossary"), "")

    def test_v149_dict_pack_skip_titles_and_actorinfo_glossary(self):
        from unittest.mock import MagicMock, patch
        from javorganizer import JavOrganizer
        from javorganizer.models import ActorInfo, JavMetadata
        from javorganizer.translator import Translator

        fake_dp = MagicMock()
        fake_dp.enabled = True
        fake_dp.lookup_actress.side_effect = lambda name: "桥本有菜" if name == "橋本ありな" else None
        fake_dp.lookup_title.return_value = "旧7B词典缓存标题"

        def fake_apply(m):
            m.actors = [ActorInfo(name="桥本有菜")]
            m.genres = ["单体作品"]
            m.maker = "Idea Pocket"
            return True

        fake_dp.apply_to_metadata.side_effect = fake_apply

        # With dict_pack_skip_titles=True, title lookup is bypassed -> calls AI with ActorInfo glossary injected
        tr = Translator(
            provider="sakura",
            base_url="http://192.168.0.30:8080/v1",
            dict_pack=fake_dp,
            dict_pack_skip_titles=True,
            use_mp_proxy=False,
        )
        seen_prompts = []

        class FakeResp:
            def __init__(self, txt):
                self.status_code = 200
                self._txt = txt
                self.text = txt

            def json(self):
                return {"choices": [{"message": {"content": self._txt}}]}

        class FakeSession:
            def __init__(self):
                self.trust_env = True

            def post(self, url, json=None, headers=None, proxies=None, timeout=None):
                seen_prompts.append(json["messages"][1]["content"])
                return FakeResp("14B实时精译标题")

            def close(self):
                pass

        meta = JavMetadata(
            number="IPX-100",
            title="橋本ありなの新作タイトル",
            original_title="橋本ありなの新作タイトル",
            actors=[ActorInfo(name="橋本ありな")],
            genres=["単体作品"],
            maker="アイデアポケット",
        )
        with patch("javorganizer.translator.requests.Session", return_value=FakeSession()):
            out = tr.translate_metadata(meta)

        self.assertEqual(out.title_zh, "14B实时精译标题")
        self.assertEqual(out.actors[0].name, "桥本有菜")
        self.assertEqual(out.genres, ["单体作品"])
        self.assertEqual(out.maker, "Idea Pocket")
        fake_dp.lookup_title.assert_not_called()
        self.assertEqual(len(seen_prompts), 1)
        self.assertIn("橋本ありな->桥本有菜 #女优名", seen_prompts[0])

        # UI form includes dict_pack_skip_titles switch and defaults to False
        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._enabled = True
        plugin._config = {"target_storage": "u115"}
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]), \
             patch.object(JavOrganizer, "_fetch_storage_options", return_value=[{"title": "115网盘 (u115)", "value": "u115"}]):
            form, defaults = plugin.get_form()
        self.assertIn("dict_pack_skip_titles", str(form))
        self.assertIs(defaults.get("dict_pack_skip_titles"), False)

    def test_v1410_scrape_and_translate_preserves_actress_glossary_and_dmm_terms(self):
        from unittest.mock import MagicMock, patch
        from javorganizer import JavOrganizer
        from javorganizer.models import ActorInfo, JavMetadata
        from javorganizer.parser import parse_file
        from javorganizer.translator import Translator

        fake_dp = MagicMock()
        fake_dp.enabled = True
        fake_dp.lookup_actress.side_effect = lambda name: "佐佐木明希" if name == "佐々木あき" else None
        fake_dp.lookup_title.return_value = ""

        def fake_apply(m):
            m.actors = [ActorInfo(name="佐佐木明希")]
            return True

        fake_dp.apply_to_metadata.side_effect = fake_apply

        tr = Translator(
            provider="sakura",
            base_url="http://192.168.0.30:8080/v1",
            dict_pack=fake_dp,
            dict_pack_skip_titles=True,
            use_mp_proxy=False,
        )

        # Verify built-in DMM masked & high-frequency terms
        gl = tr.build_sakura_glossary("集団レ○プに遭った衝撃の問題作品！ギリモザ")
        self.assertIn("レ○プ->强奸", gl)
        self.assertIn("問題作品->争议话题大作", gl)
        self.assertIn("ギリモザ->极薄马赛克", gl)

        seen_prompts = []

        class FakeResp:
            def __init__(self, txt):
                self.status_code = 200
                self._txt = txt
                self.text = txt

            def json(self):
                return {"choices": [{"message": {"content": self._txt}}]}

        class FakeSession:
            def __init__(self):
                self.trust_env = True

            def post(self, url, json=None, headers=None, proxies=None, timeout=None):
                seen_prompts.append(json["messages"][1]["content"])
                # Return lingering Japanese actress name to verify post-translation fallback
                return FakeResp("中文标题测试 佐々木あき")

            def close(self):
                pass

        meta = JavMetadata(
            number="VEMA-115",
            title="淫語家庭教師 佐々木あき",
            original_title="淫語家庭教師 佐々木あき",
            actors=[ActorInfo(name="佐々木あき")],
        )
        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._dict_pack = fake_dp
        plugin._translator = tr
        plugin._scraper = MagicMock()
        plugin._scraper.scrape.return_value = meta

        with patch("javorganizer.translator.requests.Session", return_value=FakeSession()):
            out = plugin._scrape_and_translate(parse_file("/云下载/VEMA-115.mp4"))

        self.assertEqual(len(seen_prompts), 1)
        self.assertIn("佐々木あき->佐佐木明希 #女优名", seen_prompts[0])
        self.assertEqual(out.title_zh, "中文标题测试 佐佐木明希")

    def test_v1411_override_javdb_title_glossary_and_masked_cleanup(self):
        from unittest.mock import MagicMock, patch
        from javorganizer import JavOrganizer
        from javorganizer.models import ActorInfo, JavMetadata
        from javorganizer.translator import Translator, _clean_sakura_masked_artifacts, to_simplified

        # 1) Traditional/variant Kanji map and masked artifact cleanup
        self.assertEqual(to_simplified("脅迫 讓 勢 氣 褲 姊 櫻 絕 強 滝川"), "胁迫 让 势 气 裤 姐 樱 绝 强 滝川".replace("滝", "泷"))
        self.assertEqual(
            _clean_sakura_masked_artifacts("痴●与强●以及犯●和P●A会长催●奴●"),
            "痴汉与强奸以及侵犯和PTA会长催眠奴隶",
        )

        # 2) Refined glossary: アナル->肛门, no 寝取られ->绿帽NTR
        tr = Translator(
            provider="sakura",
            base_url="http://192.168.0.30:8080/v1",
            ai_override_javdb_title=True,
            use_mp_proxy=False,
        )
        gl = tr.build_sakura_glossary("アナルと寝取られとエステティシャンと痴●とP●A")
        self.assertIn("アナル->肛门", gl)
        self.assertNotIn("后庭肛交", gl)
        self.assertNotIn("寝取られ", gl)
        self.assertIn("エステティシャン->美容师", gl)
        self.assertIn("痴●->痴汉", gl)
        self.assertIn("P●A->PTA", gl)

        # 3) ai_override_javdb_title skips pre-filled Chinese JavDB title & translates original_title instead
        seen_prompts = []

        class FakeResp:
            def __init__(self, txt):
                self.status_code = 200
                self._txt = txt
                self.text = txt

            def json(self):
                return {"choices": [{"message": {"content": self._txt}}]}

        class FakeSession:
            def __init__(self):
                self.trust_env = True

            def post(self, url, json=None, headers=None, proxies=None, timeout=None):
                seen_prompts.append(json["messages"][1]["content"])
                return FakeResp("形势逆转！叫上门女郎却来了公司坏女上司")

            def close(self):
                pass

        meta = JavMetadata(
            number="IPX-585",
            title="形勢逆転！即尺デリヘル呼んだら",
            original_title="形勢逆転！即尺デリヘル呼んだら",
            title_zh="形勢逆转！叫传播妹結果來的是女上司",
            actors=[ActorInfo(name="岬ななみ")],
        )
        plugin = JavOrganizer.__new__(JavOrganizer)
        plugin._dict_pack = None
        plugin._translator = tr
        plugin._scraper = MagicMock()
        plugin._scraper.scrape.return_value = meta

        with patch("javorganizer.translator.requests.Session", return_value=FakeSession()):
            out = plugin._scrape_and_translate(MagicMock(number="IPX-585", category="censored"))

        self.assertEqual(len(seen_prompts), 1)
        self.assertIn("形勢逆転！即尺デリヘル呼んだら", seen_prompts[0])
        self.assertEqual(out.title_zh, "形势逆转！叫上门女郎却来了公司坏女上司")
        self.assertTrue(out.title_zh_by_ai)

        # UI form includes ai_override_javdb_title switch
        plugin2 = JavOrganizer.__new__(JavOrganizer)
        plugin2._enabled = True
        plugin2._config = {"target_storage": "u115"}
        with patch.object(JavOrganizer, "_fetch_u115_dir_options", return_value=["/媒体库/小姐姐"]), \
             patch.object(JavOrganizer, "_fetch_qb_downloader_options", return_value=[]), \
             patch.object(JavOrganizer, "_fetch_storage_options", return_value=[{"title": "115网盘 (u115)", "value": "u115"}]):
            form, defaults = plugin2.get_form()
        self.assertIn("ai_override_javdb_title", str(form))
        self.assertIs(defaults.get("ai_override_javdb_title"), False)

    def test_translator_v1412_edge_case_fixes(self):
        from unittest.mock import patch
        from javorganizer.translator import (
            Translator,
            _clean_sakura_masked_artifacts,
            _collapse_repeated_phrases,
            _fix_actress_romaji_tail,
            to_simplified,
        )

        # 1) Traditional/variant Kanji & \ufffd cleanup, preserving actress Kanji (紬/咲/瑠)
        self.assertEqual(
            to_simplified("楓花怜 美乃鈴芽 恥辱 极楽 渋谷 强姦 瀨乃南 輝月 \ufffd恵美 明里紬 奥田咲 坂道美瑠"),
            "枫花怜 美乃铃芽 耻辱 极乐 涩谷 强奸 濑乃南 辉月 惠美 明里紬 奥田咲 坂道美瑠",
        )

        # 2) Masked artifact replacements
        self.assertEqual(
            _clean_sakura_masked_artifacts("泥● 昏● 夜● 凌● P○A 女○学生 奴隶● 近亲相●"),
            "泥醉 昏睡 夜袭 凌辱 PTA 女学生 奴隶 近亲相奸",
        )

        # 3) Actress romaji tail fix & repeated phrase collapse
        self.assertEqual(
            _fix_actress_romaji_tail("被调教的 纱仓mana", [("紗倉まな", "纱仓真菜", "女优名")]),
            "被调教的 纱仓真菜",
        )
        self.assertEqual(
            _collapse_repeated_phrases("深夜 纽约分店 纽约分店 纽约分店 剧情"),
            "深夜 纽约分店 剧情",
        )

        # 4) Pure English title falls back to Google Translate when provider=sakura
        tr = Translator(
            provider="sakura",
            base_url="http://192.168.0.30:8080/v1",
            use_mp_proxy=False,
        )
        with patch.object(tr, "_translate_google", return_value="禁忌的诱惑") as mock_g:
            out_t = tr.translate_text("Forbidden Temptation", kind="title")
            self.assertEqual(out_t, "禁忌的诱惑")
            mock_g.assert_called_once_with("Forbidden Temptation")

        with patch.object(tr, "_translate_google", return_value="禁忌的诱惑") as mock_g2:
            t_zh, p_zh, used = tr.translate_title_and_plot("Forbidden Temptation", "")
            self.assertEqual((t_zh, p_zh, used), ("禁忌的诱惑", "", True))
            mock_g2.assert_called_once_with("Forbidden Temptation")

        # 5) _translate_sakura retries once on lingering kana or phrase repetition
        calls = []

        class FakeResp:
            def __init__(self, txt):
                self.status_code = 200
                self._txt = txt
                self.text = txt

            def json(self):
                return {"choices": [{"message": {"content": self._txt}}]}

        class RetrySession:
            def __init__(self, responses):
                self.trust_env = True
                self._resps = list(responses)

            def post(self, url, json=None, headers=None, proxies=None, timeout=None):
                calls.append((json["temperature"], json["frequency_penalty"], json["messages"][1]["content"]))
                return FakeResp(self._resps.pop(0))

            def close(self):
                pass

        # 5a) Lingering kana retry picks cleaner second output without mutating Sakura prompt
        calls.clear()
        with patch(
            "javorganizer.translator.requests.Session",
            return_value=RetrySession(["被侵犯的サイレント女教师", "被侵犯的无声女教师"]),
        ):
            res_kana = tr._translate_sakura("犯されたサイレント女教師")
        self.assertEqual(res_kana, "被侵犯的无声女教师")
        self.assertEqual(len(calls), 2)
        self.assertEqual((calls[1][0], calls[1][1]), (0.1, 0.25))
        self.assertEqual(calls[1][2], calls[0][2])

        # 5b) Phrase repetition retry picks non-repetitive output
        calls.clear()
        with patch(
            "javorganizer.translator.requests.Session",
            return_value=RetrySession(["纽约分店 纽约分店 纽约分店 开业", "纽约分店开业"]),
        ):
            res_rep = tr._translate_sakura("ニューヨーク支店オープン")
        self.assertEqual(res_rep, "纽约分店开业")
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][2], calls[0][2])

        # 5c) Glossary includes Prestige
        self.assertIn("プレステージ->Prestige", tr.build_sakura_glossary("プレステージ専属"))

    def test_v1412_skipped_cooldown_and_fc2_not_found_filter(self):
        import sqlite3
        import time
        from unittest.mock import MagicMock
        from bs4 import BeautifulSoup
        from javorganizer.cloud115 import Cloud115Watcher
        from javorganizer.scrapers import fc2

        with tempfile.TemporaryDirectory() as td:
            watcher = Cloud115Watcher(Path(td) / "cloud115.db")
            watcher.mark_processed("k_recent_skip", "/最近接收/A.mp4", "", "skipped_no_meta")
            watcher.mark_processed("k_old_skip", "/最近接收/B.mp4", "", "skipped_no_meta")
            watcher.mark_processed("k_old_done", "/最近接收/C.mp4", "/媒体库/C.mp4", "done")
            old_ts = int(time.time()) - 90000
            with sqlite3.connect(watcher.db_path) as conn:
                conn.execute(
                    "UPDATE cloud115_processed SET created_at = ? WHERE file_key IN ('k_old_skip', 'k_old_done')",
                    (old_ts,),
                )
                conn.commit()
            self.assertTrue(watcher.is_processed("k_recent_skip"))
            self.assertTrue(watcher.is_processed("k_old_skip"))
            self.assertTrue(watcher.is_processed("k_old_done"))

        for msg in ("非常抱歉，找不到您要的商品。", "お探しの商品が見つかりません"):
            client = MagicMock()
            client.get_soup.side_effect = [
                None,
                BeautifulSoup(f'<div class="items_article_headerInfo"><h3>{msg}</h3></div>', "html.parser"),
            ]
            self.assertIsNone(fc2.scrape(client, "FC2-PPV-1312926"))

    def test_v1413_reverse_actress_lookup_and_jp_title_recovery(self):
        import gzip
        import json
        from unittest.mock import patch
        from javorganizer.dict_pack import TranslationDictPack, sha256_key
        from javorganizer.models import ActorInfo, JavMetadata, ParsedFile
        from javorganizer.scrapers.engine import ScraperEngine
        from javorganizer.translator import (
            Translator,
            _apply_actress_name_fallback,
            _clean_sakura_masked_artifacts,
            _fix_actress_romaji_tail,
            to_simplified,
        )

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            dp_dir = root / "dict_pack"
            dp_dir.mkdir(parents=True, exist_ok=True)
            with gzip.open(dp_dir / "actresses.json.gz", "wt", encoding="utf-8") as gf:
                json.dump(
                    {
                        sha256_key("紗倉まな"): "纱仓真菜",
                        sha256_key("涼森れむ"): "凉森玲梦",
                        sha256_key("金谷うの"): "金谷宇乃",
                        sha256_key("无关词"): "测试女优",
                    },
                    gf,
                    ensure_ascii=False,
                )
            dp = TranslationDictPack(cache_dir=dp_dir, enabled=True)
            recovered = dp.lookup_actresses_in_text(
                ["朝から晩まで挿れっぱなし 紗倉まな", "涼森れむと過ごす青春"],
                known_zh_actors=["纱仓真菜", "凉森玲梦"],
            )
            self.assertIn(("紗倉まな", "纱仓真菜", "女优名"), recovered)
            self.assertIn(("涼森れむ", "凉森玲梦", "女优名"), recovered)
            # Unmatched token not in known_zh_actors and not trailing kana should NOT trigger
            self.assertFalse(any(x[0] == "无关词" for x in dp.lookup_actresses_in_text(["无关词出现在句首的标题"], known_zh_actors=["纱仓真菜"])))

            # Translator._extract_actress_glossary recovers pairs from source_texts when actors are Chinese
            tr = Translator(provider="sakura", base_url="http://192.168.0.30:8080/v1", dict_pack=dp, use_mp_proxy=False)
            gl = tr._extract_actress_glossary(
                [ActorInfo(name="纱仓真菜")],
                source_texts=["巨根大乱交SP 紗倉まな", ""],
            )
            self.assertEqual(gl, [("紗倉まな", "纱仓真菜", "女优名")])
            self.assertEqual(_fix_actress_romaji_tail("巨根大乱交SP 纱仓mana", gl), "巨根大乱交SP 纱仓真菜")
            self.assertEqual(
                to_simplified(_clean_sakura_masked_artifacts("新爱妻ダッチワイフ なまなかだし プレステージ専属")),
                "新爱妻充气娃娃 无套中出 Prestige专属",
            )

            # ScraperEngine._aggregate prefers Japanese original_title from DMM over r18dev English
            eng = ScraperEngine(cache_dir=root / "sc_cache", enabled_sources=["r18dev", "dmm", "javbus"])
            r18_m = JavMetadata(number="ABP-135", title="120% Pussy Juice", original_title="120% Pussy Juice", source="r18dev")
            dmm_m = JavMetadata(number="ABP-135", title="天然成分由来 乙都さきの汁 120%", original_title="天然成分由来 乙都さきの汁 120%", source="dmm")
            agg = eng._aggregate("ABP-135", "censored", {"r18dev": r18_m, "dmm": dmm_m})
            self.assertEqual(agg.original_title, "天然成分由来 乙都さきの汁 120%")

            # ScraperEngine.fetch_japanese_metadata skips r18dev and returns DMM Japanese metadata
            called_srcs = []
            def fake_call_source(src, num):
                called_srcs.append(src)
                if src == "dmm":
                    return dmm_m
                return None

            with patch.object(eng, "_call_source", side_effect=fake_call_source):
                jp_meta = eng.fetch_japanese_metadata(ParsedFile(raw_name="ABP-135.mp4", number="ABP-135", category="censored"))
            self.assertIsNotNone(jp_meta)
            self.assertEqual(jp_meta.original_title, "天然成分由来 乙都さきの汁 120%")
            self.assertNotIn("r18dev", called_srcs)

            # Built-in actress fallback: simplified kanji+kana fallback + no-dict_pack glossary + meta.actors translation
            self.assertEqual(
                _apply_actress_name_fallback("擅长捉弄人的凉森小姐 凉森れむ", [("涼森れむ", "凉森玲梦", "女优名")]),
                "擅长捉弄人的凉森小姐 凉森玲梦",
            )
            tr_no_dp = Translator(provider="sakura", base_url="http://127.0.0.1:8080")
            gl_builtin = tr_no_dp._extract_actress_glossary(
                [ActorInfo(name="涼森れむ")],
                source_texts=["天然成分由来 芽森しずく汁120%"],
            )
            self.assertIn(("涼森れむ", "凉森玲梦", "女优名"), gl_builtin)
            self.assertIn(("芽森しずく", "芽森雫", "女优名"), gl_builtin)
            meta_actors = JavMetadata(
                number="TEST-001",
                actors=[ActorInfo(name="涼森れむ"), ActorInfo(name="あいだゆあ")],
            )
            tr_no_dp.apply_builtin_actress_names(meta_actors)
            self.assertEqual([a.name for a in meta_actors.actors], ["凉森玲梦", "爱田由"])

    def test_v1413_extrafanart_concurrent_download_and_batch_retranslate_pipeline(self):
        import json
        import sqlite3
        import tempfile
        import threading
        from pathlib import Path
        from unittest.mock import MagicMock, patch
        from PIL import Image
        from app.schemas import FileItem
        from javorganizer import JavOrganizer
        from javorganizer.artwork import download_extrafanart_files
        from javorganizer.models import JavMetadata

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            # 1) download_extrafanart_files preserves order, excludes cover_url, filters tiny images
            def fake_dl(url, proxy=None, use_mp_proxy=True):
                if "tiny" in url:
                    return Image.new("RGB", (100, 100), color="red")
                return Image.new("RGB", (800, 450), color="blue")

            urls = [
                "https://img.example/cover.jpg",
                "https://img.example/tiny.jpg",
                "https://img.example/s1.jpg",
                "https://img.example/s2.jpg",
                "https://img.example/s3.jpg",
                "https://img.example/s4.jpg",
                "https://img.example/s5.jpg",
                "https://img.example/s6.jpg",
                "https://img.example/s7.jpg",
            ]
            with patch("javorganizer.artwork.download_image", side_effect=fake_dl):
                paths = download_extrafanart_files(
                    out_dir=root / "dl_test",
                    sample_urls=urls,
                    max_count=6,
                    cover_url="https://img.example/cover.jpg",
                    max_workers=6,
                )
            self.assertEqual([p.name for p in paths], [f"fanart{i}.jpg" for i in range(1, 7)])

            # 2) run_batch_retranslate pipeline: fills missing extrafanart and skips existing extrafanart
            data_dir = root / "data"
            data_dir.mkdir(parents=True, exist_ok=True)
            hist_db = data_dir / "history.db"
            with sqlite3.connect(hist_db) as conn:
                conn.execute(
                    "CREATE TABLE organize_history (id INTEGER PRIMARY KEY, number TEXT, dest_path TEXT, title TEXT, status TEXT, created_at TEXT)"
                )
                conn.execute(
                    "INSERT INTO organize_history VALUES (1, 'TEST-001', '/媒体库/TEST-001/TEST-001.mp4', '旧标题1', '成功', '2026-12-01 20:00:00')"
                )
                conn.execute(
                    "INSERT INTO organize_history VALUES (2, 'TEST-002', '/媒体库/TEST-002/TEST-002.mp4', '旧标题2', '成功', '2026-12-01 20:01:00')"
                )
                conn.execute(
                    "INSERT INTO organize_history VALUES (3, 'TEST-003', '/媒体库/TEST-003/TEST-003.mp4', '旧标题3', '成功', '2026-12-01 20:02:00')"
                )
                conn.commit()

            plugin = JavOrganizer.__new__(JavOrganizer)
            plugin._enabled = True
            plugin._data_dir = data_dir
            plugin._history_db = hist_db
            plugin._config = {"target_storage": "115", "mirror_local_media": False, "emby_refresh_enabled": False}
            plugin._batch_retranslate_lock = threading.Lock()
            plugin._batch_retranslate_status = {"running": False}
            plugin._dict_pack = None
            plugin._scraper = MagicMock()
            plugin._scraper.get_cached.side_effect = lambda num: JavMetadata(
                number=num,
                title=f"日文原题 {num}",
                original_title=f"日文原题 {num}",
                plot="日文剧情",
                sample_images=[] if num == "TEST-003" else ["https://img.example/s1.jpg", "https://img.example/s2.jpg"],
                source="dmm",
            )
            plugin._translator = MagicMock()
            plugin._translator.is_ai_ready.return_value = True
            plugin._translator.plot_translate_mode = "follow_ai"
            plugin._translator.translate_title_and_plot.side_effect = lambda t, p, **kw: (f"中文_{t}", f"中文_{p}", True)
            plugin._prepare_retranslate_context = lambda parsed, meta, src_title: (src_title, [])

            fake_sc = MagicMock()
            dir1 = FileItem(storage="u115", type="dir", path="/媒体库/TEST-001/", name="TEST-001", fileid="d1")
            dir2 = FileItem(storage="u115", type="dir", path="/媒体库/TEST-002/", name="TEST-002", fileid="d2")
            dir3 = FileItem(storage="u115", type="dir", path="/媒体库/TEST-003/", name="TEST-003", fileid="d3")
            ef1 = FileItem(storage="u115", type="dir", path="/媒体库/TEST-001/extrafanart/", name="extrafanart", fileid="ef1")
            fake_sc.get_item.side_effect = lambda fi: (
                dir1 if "TEST-001" in fi.path else (dir2 if "TEST-002" in fi.path else (dir3 if "TEST-003" in fi.path else None))
            )
            fake_sc.list_files.side_effect = lambda di, recursion=False: (
                [FileItem(storage="u115", type="dir", path="/媒体库/TEST-002/extrafanart/", name="extrafanart")]
                if "TEST-002" in di.path
                else []
            )
            plugin._ensure_cloud_folder = MagicMock(return_value=ef1)
            plugin._get_cloud_oper = MagicMock(return_value=MagicMock())

            with patch("javorganizer.StorageChain", return_value=fake_sc), patch(
                "javorganizer.artwork.download_image", side_effect=fake_dl
            ):
                res = plugin.run_batch_retranslate(
                    since="2026-12-01 00:00:00",
                    fill_missing_extrafanart=True,
                    extrafanart_max=6,
                    sync_emby=False,
                )

            self.assertTrue(res["success"])
            self.assertEqual(res["done"], 3)
            self.assertEqual(res["extrafanart_filled"], 1)
            self.assertEqual(res["extrafanart_images"], 2)
            self.assertEqual(res["extrafanart_skipped"], 1)
            self.assertEqual(res["extrafanart_unavailable"], 1)
            self.assertEqual(
                res["extrafanart_filled"] + res["extrafanart_skipped"] + res["extrafanart_unavailable"],
                res["done"],
            )
            ckpt = json.loads((data_dir / "retranslate_done.json").read_text(encoding="utf-8"))
            self.assertEqual(set(ckpt["done"]), {"TEST-001", "TEST-002", "TEST-003"})

    def test_dmm_sample_url_upgrade_in_download_extrafanart(self):
        from unittest.mock import patch
        from PIL import Image
        from javorganizer.artwork import _upgrade_dmm_sample_url, download_extrafanart_files

        self.assertEqual(
            _upgrade_dmm_sample_url("https://pics.dmm.co.jp/digital/video/mimk00074/mimk00074-1.jpg"),
            "https://pics.dmm.co.jp/digital/video/mimk00074/mimk00074jp-1.jpg",
        )
        self.assertEqual(
            _upgrade_dmm_sample_url("https://pics.dmm.co.jp/digital/video/mimk00074/mimk00074jp-1.jpg"),
            "https://pics.dmm.co.jp/digital/video/mimk00074/mimk00074jp-1.jpg",
        )
        self.assertEqual(
            _upgrade_dmm_sample_url("https://img.example.com/path/abc-1.jpg"),
            "https://img.example.com/path/abc-1.jpg",
        )

        # Case 1: upgraded jp-N.jpg succeeds -> saves fanart1.jpg
        calls = []

        def fake_dl_ok(url, proxy=None, use_mp_proxy=True):
            calls.append(url)
            if "jp-1.jpg" in url:
                return Image.new("RGB", (800, 532), color="red")
            return Image.new("RGB", (120, 90), color="gray")

        with tempfile.TemporaryDirectory() as td:
            with patch("javorganizer.artwork.download_image", side_effect=fake_dl_ok):
                saved = download_extrafanart_files(
                    Path(td),
                    ["https://pics.dmm.co.jp/digital/video/mimk00074/mimk00074-1.jpg"],
                    max_count=6,
                )
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0].name, "fanart1.jpg")
            self.assertTrue(saved[0].is_file())
        self.assertEqual(calls, ["https://pics.dmm.co.jp/digital/video/mimk00074/mimk00074jp-1.jpg"])

        # Case 2: upgraded jp-N.jpg returns None -> falls back to original URL
        fallback_calls = []

        def fake_dl_fallback(url, proxy=None, use_mp_proxy=True):
            fallback_calls.append(url)
            return None

        with tempfile.TemporaryDirectory() as td:
            with patch("javorganizer.artwork.download_image", side_effect=fake_dl_fallback):
                saved2 = download_extrafanart_files(
                    Path(td),
                    ["https://pics.dmm.co.jp/digital/video/mimk00074/mimk00074-2.jpg"],
                    max_count=6,
                )
            self.assertEqual(saved2, [])
        self.assertEqual(
            fallback_calls,
            [
                "https://pics.dmm.co.jp/digital/video/mimk00074/mimk00074jp-2.jpg",
                "https://pics.dmm.co.jp/digital/video/mimk00074/mimk00074-2.jpg",
            ],
        )

    def test_jav321_blocked_host_prefers_avbase_cover(self):
        from javorganizer.scrapers.engine import _is_blocked_image_host, _is_preferred_hd_cover, ScraperEngine
        from javorganizer.models import JavMetadata, ParsedFile

        self.assertTrue(_is_blocked_image_host("https://www.jav321.com/images/348ntr/117/pb_e_348ntr-117.jpg"))
        self.assertFalse(_is_preferred_hd_cover("https://www.jav321.com/images/348ntr/117/pb_e_348ntr-117.jpg"))
        self.assertTrue(_is_preferred_hd_cover("https://image.mgstage.com/images/sp/348ntr/117/pake-03_sp-348ntr-117.jpg"))

        from unittest.mock import patch
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        eng = ScraperEngine(Path(tmp.name), enabled_sources=["jav321", "avbase"])

        meta_321 = JavMetadata(
            number="348NTR-117",
            title="t",
            original_title="タイトル",
            cover_url="https://www.jav321.com/images/348ntr/117/pb_e_348ntr-117.jpg",
            poster_url="https://www.jav321.com/images/348ntr/117/ps_e_348ntr-117.jpg",
            plot="简介内容" * 5,
            source="jav321",
            sources_used=["jav321"],
        )
        meta_av = JavMetadata(
            number="348NTR-117",
            title="t",
            original_title="タイトル",
            cover_url="https://image.mgstage.com/images/sp/348ntr/117/pake-03_sp-348ntr-117.jpg",
            source="avbase",
            sources_used=["avbase"],
        )
        parsed = ParsedFile(raw_name="348NTR-117.mp4", number="348NTR-117", category="amateur")
        with patch("javorganizer.scrapers.engine.jav321.scrape", return_value=meta_321), \
             patch("javorganizer.scrapers.engine.avbase.scrape", return_value=meta_av):
            merged = eng.scrape(parsed, force_refresh=True)
        self.assertIsNotNone(merged)
        self.assertEqual(merged.cover_url, "https://image.mgstage.com/images/sp/348ntr/117/pake-03_sp-348ntr-117.jpg")
        self.assertEqual(merged.poster_url, "")

    def test_v157_stranded_rescue_switch_and_local_notify_copy(self):
        import ast

        init_path = Path(__file__).resolve().parent.parent / "plugins.v3" / "javorganizer" / "__init__.py"
        src = init_path.read_text(encoding="utf-8")
        tree = ast.parse(src)

        methods = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in ("get_service", "run_local_watch", "run_stranded_rescue"):
                methods[node.name] = ast.get_source_segment(src, node) or ""

        self.assertIn('plugin_version = "2.4.10"', src)
        self.assertIn('"stranded_rescue_enabled": False', src)
        self.assertIn('_switch("stranded_rescue_enabled"', src)

        # run_local_watch & run_stranded_rescue must NOT hardcode 115 transfer copy or cloud115_watch_dirs
        for mname in ("run_local_watch", "run_stranded_rescue"):
            msrc = methods[mname]
            self.assertNotIn("开始 115 转存任务", msrc, f"{mname} still uses 115 notify title")
            self.assertNotIn("_cloud115_watch_dirs", msrc, f"{mname} still references _cloud115_watch_dirs")
            self.assertIn("_watch_local_dirs", msrc)

        # Execute get_service directly with lightweight stubs to verify trigger gating
        class _DummyTrigger:
            def __init__(self, **kw):
                self.kw = kw

        ns = {"IntervalTrigger": _DummyTrigger, "List": list, "Dict": dict, "Any": object}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "get_service":
                exec(compile(ast.Module(body=[node], type_ignores=[]), "<get_service>", "exec"), ns)
                break
        get_service_fn = ns["get_service"]

        class _StubPlugin:
            def __init__(self, cfg):
                self._enabled = True
                self._config = cfg
            def _watch_local_dirs(self):
                return ["/downloads/jav"]
            def run_local_watch(self): pass
            def run_cloud115_watch(self): pass
            def run_mteam_batch(self): pass
            def run_qb_cleanup(self): pass
            def run_tg_progress_report(self): pass
            def run_stranded_rescue(self): pass
            def run_sync_dict_pack(self): pass

        # Default (both switches off): must NOT schedule JavOrganizerStrandedRescue
        svcs_off = get_service_fn(_StubPlugin({"local_watch_enabled": False, "cloud115_enabled": False, "qb_auto_delete_enabled": False}))
        ids_off = [s["id"] for s in svcs_off]
        self.assertNotIn("JavOrganizerStrandedRescue", ids_off)

        # Explicit stranded_rescue_enabled=True with local_watch_enabled=False: schedules JavOrganizerStrandedRescue
        svcs_on = get_service_fn(_StubPlugin({"local_watch_enabled": False, "stranded_rescue_enabled": True, "qb_auto_delete_enabled": False}))
        ids_on = [s["id"] for s in svcs_on]
        self.assertIn("JavOrganizerStrandedRescue", ids_on)


if __name__ == "__main__":
    unittest.main()
