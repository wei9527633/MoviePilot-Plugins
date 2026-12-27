"""Unit tests for EmbySubRefiner core logic and Mac SubWorker helpers."""

from __future__ import annotations

import hashlib
import importlib.util
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
CORE_PATH = REPO_ROOT / "tools" / "emby-sub-worker" / "legacy-plugin" / "core.py"
spec = importlib.util.spec_from_file_location("embysubrefiner_core", str(CORE_PATH))
core = importlib.util.module_from_spec(spec)
sys.modules["embysubrefiner_core"] = core
spec.loader.exec_module(core)


class TestEmbySubRefinerCore(unittest.TestCase):
    def test_is_lan_url(self) -> None:
        self.assertTrue(core.is_lan_url("http://127.0.0.1:8081"))
        self.assertTrue(core.is_lan_url("http://192.168.10.20:8081/health"))
        self.assertTrue(core.is_lan_url("http://mac.local:8081"))
        self.assertFalse(core.is_lan_url("https://api.example.com/v1"))

    def test_path_mapping(self) -> None:
        emby_p = "/media/movies/ABC-123/ABC-123.strm"
        self.assertEqual(core.map_emby_to_local(emby_p, "/media", "/mnt/lib"), "/mnt/lib/movies/ABC-123/ABC-123.strm")
        self.assertEqual(core.map_emby_to_115(emby_p, "/media", "/cloud"), "/cloud/movies/ABC-123/ABC-123.strm")
        self.assertEqual(core.map_local_to_emby("/mnt/lib/movies/ABC-123", "/mnt/lib", "/media"), "/media/movies/ABC-123")

    def test_extract_strm_url(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "test.strm"
            p.write_text("\n  http://127.0.0.1:18003/?pickcode=abc123  \nsecond\n", encoding="utf-8")
            self.assertEqual(core.extract_strm_url(p), "http://127.0.0.1:18003/?pickcode=abc123")

    def test_parse_and_update_nfo(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            nfo = Path(td) / "ABC-123.nfo"
            nfo.write_text(
                """<?xml version="1.0" encoding="utf-8"?>
<movie>
  <title>ABC-123 测试影片</title>
  <num>ABC-123</num>
  <runtime>120</runtime>
  <actor><name>テスト花子</name></actor>
  <tag>无码破解</tag>
</movie>
""",
                encoding="utf-8",
            )
            meta = core.parse_nfo_metadata(nfo)
            self.assertEqual(meta["number"], "ABC-123")
            self.assertEqual(meta["actors"], ["テスト花子"])
            self.assertEqual(meta["runtime"], 120)
            self.assertIn("无码破解", meta["tags"])

            self.assertTrue(core.ensure_nfo_sub_tag(nfo))
            self.assertFalse(core.ensure_nfo_sub_tag(nfo))
            meta2 = core.parse_nfo_metadata(nfo)
            self.assertIn("中文字幕", meta2["tags"])

    def test_build_job_glossary_with_custom_and_sqlite(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "dict_pack.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute("CREATE TABLE sec_actresses (k TEXT PRIMARY KEY, v TEXT NOT NULL) WITHOUT ROWID")
            k = hashlib.sha256("テスト花子".encode("utf-8")).hexdigest()
            conn.execute("INSERT INTO sec_actresses (k, v) VALUES (?, ?)", (k, "测试花子"))
            conn.commit()
            conn.close()

            gloss = core.build_job_glossary(
                nfo_meta={"actors": ["テスト花子"]},
                custom_glossary_text="先輩=前辈 #称呼\nCustomSrc->自定义目标",
                use_jav_dict=True,
                dict_db_paths=[db_path],
            )
            pairs = {g[0]: g[1] for g in gloss}
            self.assertEqual(pairs["先輩"], "前辈")
            self.assertEqual(pairs["CustomSrc"], "自定义目标")
            self.assertEqual(pairs["テスト花子"], "测试花子")

    def test_translated_cast_recovered_with_javorganizer_pack(self) -> None:
        """Exercise the real lookup against a local SQLite pack without MoviePilot."""
        import types
        from unittest.mock import patch

        module_name = "app.plugins.javorganizer.dict_pack"
        path = REPO_ROOT / "plugins.v3" / "javorganizer" / "dict_pack.py"
        spec = importlib.util.spec_from_file_location(module_name, path)
        pack = importlib.util.module_from_spec(spec)
        deps = {
            module_name: pack,
            "app.plugins.javorganizer.models": types.SimpleNamespace(JavMetadata=object),
            "app.plugins.javorganizer.translator": types.SimpleNamespace(
                Translator=types.SimpleNamespace(_resolve_proxy=lambda *_: None), to_simplified=str
            ),
            "requests": types.ModuleType("requests"),
        }
        with patch.dict(sys.modules, deps), tempfile.TemporaryDirectory() as td:
            spec.loader.exec_module(pack)
            db = Path(td) / "dict_pack.db"
            conn = sqlite3.connect(str(db))
            conn.execute("CREATE TABLE sec_actresses (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
            pairs = {"山田はな": "山田花", "青木みどり": "青木绿", "海の家": "无关姓名"}
            conn.executemany("INSERT INTO sec_actresses VALUES (?, ?)",
                             [(pack.sha256_key(jp), zh) for jp, zh in pairs.items()])
            conn.commit()
            conn.close()
            nfo = Path(td) / "test.nfo"
            nfo.write_text(
                "<movie><originaltitle>春の旅 山田はな</originaltitle><title>春游</title>"
                "<plot>青木みどりと過ごす夏。</plot><outline>海の家</outline>"
                "<actor><name>山田花</name></actor><actor><name>青木绿</name></actor></movie>",
                encoding="utf-8",
            )
            meta = core.parse_nfo_metadata(nfo)
            self.assertEqual(meta["outline"], "海の家")
            with patch.object(pack.TranslationDictPack, "_ensure_db_ready") as migrate:
                glossary = core.build_job_glossary(meta, dict_db_paths=[db])
                migrate.assert_not_called()
            self.assertIn(["山田はな", "山田花", "女优名"], glossary)
            self.assertIn(["青木みどり", "青木绿", "女优名"], glossary)
            self.assertNotIn("海の家", [entry[0] for entry in glossary])

            (Path(td) / "overrides.json").write_text(
                '{"actresses":{"山田はな":"山田华"}}', encoding="utf-8")
            self.assertIn(["山田はな", "山田华", "女优名"], core.build_job_glossary(meta, dict_db_paths=[db]))
            custom = core.build_job_glossary(meta, "山田はな=小花", dict_db_paths=[db])
            self.assertEqual([zh for jp, zh, _ in custom if jp == "山田はな"], ["小花"])
            self.assertEqual(core.build_job_glossary(meta, use_jav_dict=False, dict_db_paths=[db]), [])

    def test_actor_lookup_optional_and_uses_title_fallback(self) -> None:
        from unittest.mock import patch

        meta = {"title": "映画 山田はな", "actors": ["山田花"]}
        with patch.object(core, "_load_jav_glossary_entries", return_value=([], {"山田はな": "山田花"})):
            with tempfile.TemporaryDirectory() as td:
                missing = Path(td) / "dict_pack.db"
                self.assertIn(["山田はな", "山田花", "女优名"],
                              core.build_job_glossary(meta, dict_db_paths=[missing]))
                self.assertFalse(missing.exists())
                missing.touch()
                with patch.dict(sys.modules, {"app.plugins.javorganizer.dict_pack": None}):
                    result = core.build_job_glossary(meta, "先輩=前辈", dict_db_paths=[missing])
                self.assertIn(["山田はな", "山田花", "女优名"], result)
                self.assertIn(["先輩", "前辈", ""], result)

    def test_validate_srt_text(self) -> None:
        good = "1\n00:00:01,000 --> 00:00:03,000\n你好\n\n2\n00:00:04,000 --> 00:00:06,000\n世界\n"
        ok, cnt, _ = core.validate_srt_text(good)
        self.assertTrue(ok)
        self.assertEqual(cnt, 2)
        self.assertFalse(core.validate_srt_text("")[0])
        self.assertFalse(core.validate_srt_text("1\n00:00:01,000 --> 00:00:03,000\n坏\ufffd字\n")[0])
        self.assertFalse(core.validate_srt_text("just plain text without timestamps")[0])

    def test_infer_badges_and_restamp(self) -> None:
        self.assertEqual(core.infer_existing_badges("ABC-123-LTX", "ABC-123", {"tags": ["无码破解"]}), ["LTX"])
        self.assertEqual(core.infer_existing_badges("ABC-123-4K", "ABC-123", {"tags": ["无码流出"]}), ["流出", "4K"])
        self.assertTrue(core.has_chinese_sub_badge("ABC-123-C", {}))
        self.assertTrue(core.has_chinese_sub_badge("ABC-123", {"tags": ["中文字幕"]}))

        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            fanart = d / "ABC-123-LTX-fanart.jpg"
            poster = d / "ABC-123-LTX-poster.jpg"
            thumb = d / "ABC-123-LTX-thumb.jpg"
            Image.new("RGB", (800, 538), (40, 60, 100)).save(fanart, "JPEG")
            Image.new("RGB", (400, 600), (40, 60, 100)).save(poster, "JPEG")
            Image.new("RGB", (800, 538), (40, 60, 100)).save(thumb, "JPEG")

            updated = core.restamp_sub_badge(d, "ABC-123-LTX", {"tags": ["无码破解"]})
            self.assertIn(poster, updated)
            self.assertIn(thumb, updated)

            # Fallback when fanart is missing
            fanart.unlink()
            updated_fb = core.restamp_sub_badge(d, "ABC-123-LTX", {"tags": ["无码破解"]})
            self.assertEqual(updated_fb, [poster])

            # Already has Chinese subtitle tag -> skipped
            self.assertEqual(core.restamp_sub_badge(d, "ABC-123-LTX", {"tags": ["中文字幕"]}), [])

    def test_migration_target_and_favorite_filter(self) -> None:
        self.assertEqual(
            core.compute_migration_target("/lib/av/ltx/ABC-123", "/lib/av/refined"),
            "/lib/av/refined/ABC-123",
        )
        self.assertIsNone(core.compute_migration_target("/lib/av/refined/ABC-123", "/lib/av/refined"))
        self.assertIsNone(core.compute_migration_target("/lib/av/ltx/ABC-123", ""))

        item = {"Id": "101", "Type": "Movie", "Path": "/media/av/ABC-123/ABC-123.strm"}
        self.assertTrue(core.should_process_favorite(item, ["/media/av"], set(), set()))
        self.assertFalse(core.should_process_favorite(item, ["/media/other"], set(), set()))
        self.assertFalse(core.should_process_favorite(item, ["/media/av"], {"101"}, set()))
        self.assertFalse(core.should_process_favorite(item, ["/media/av"], set(), {"101"}))

    def test_custom_whisper_and_translate_url_norm(self) -> None:
        self.assertEqual(core.normalize_whisper_model("large-v3-turbo"), "large-v3-turbo")
        self.assertEqual(core.normalize_whisper_model("kotoba-tech/kotoba-whisper-v2.0-faster"), "kotoba-tech/kotoba-whisper-v2.0-faster")
        self.assertEqual(core.normalize_whisper_model("   "), "small")

        self.assertEqual(
            core.normalize_chat_completions_url("http://127.0.0.1:11434/v1"),
            "http://127.0.0.1:11434/v1/chat/completions",
        )
        self.assertEqual(
            core.normalize_chat_completions_url("https://api.deepseek.com"),
            "https://api.deepseek.com/v1/chat/completions",
        )
        self.assertEqual(
            core.normalize_chat_completions_url("http://127.0.0.1:8080/v1/chat/completions"),
            "http://127.0.0.1:8080/v1/chat/completions",
        )

    def test_overrides_json_takes_priority_over_dict_pack(self) -> None:
        import json

        with tempfile.TemporaryDirectory() as td:
            db_path = Path(td) / "dict_pack.db"
            conn = sqlite3.connect(str(db_path))
            conn.execute("CREATE TABLE sec_actresses (k TEXT PRIMARY KEY, v TEXT NOT NULL) WITHOUT ROWID")
            k = hashlib.sha256("桜空もも".encode("utf-8")).hexdigest()
            conn.execute("INSERT INTO sec_actresses (k, v) VALUES (?, ?)", (k, "樱空百百"))
            conn.commit()
            conn.close()

            ov_path = Path(td) / "overrides.json"
            ov_path.write_text(
                json.dumps({"actresses": {"桜空もも": "樱空桃"}}, ensure_ascii=False),
                encoding="utf-8",
            )
            gloss = core.build_job_glossary(
                nfo_meta={"actors": ["桜空もも"]},
                use_jav_dict=True,
                dict_db_paths=[db_path],
            )
            pairs = {g[0]: g[1] for g in gloss}
            self.assertEqual(pairs["桜空もも"], "樱空桃")

    def test_sakura_builtin_glossary_loading(self) -> None:
        import types

        fake_app = types.ModuleType("app")
        fake_plugins = types.ModuleType("app.plugins")
        fake_jav = types.ModuleType("app.plugins.javorganizer")
        fake_mod = types.ModuleType("app.plugins.javorganizer.translator")
        fake_mod.SAKURA_BUILTIN_GLOSSARY = [("人妻", "人妻", ""), ("絶倫", "精力旺盛", "")]
        fake_mod.BUILTIN_ACTRESS_ZH = {"テスト優": "测试优"}
        fake_jav.translator = fake_mod
        injected = {
            "app": fake_app,
            "app.plugins": fake_plugins,
            "app.plugins.javorganizer": fake_jav,
            "app.plugins.javorganizer.translator": fake_mod,
        }
        old = {k: sys.modules.get(k) for k in injected}
        sys.modules.update(injected)
        try:
            terms, act = core._load_jav_glossary_entries()
            self.assertEqual(len(terms), 2)
            self.assertEqual(terms[1][1], "精力旺盛")
            self.assertEqual(act["テスト優"], "测试优")
        finally:
            for k, prev in old.items():
                if prev is None:
                    sys.modules.pop(k, None)
                else:
                    sys.modules[k] = prev

    def test_v120_helpers_and_manual_scan(self) -> None:
        self.assertEqual(core.clamp_int("15", 12, 1, 50), 15)
        self.assertEqual(core.clamp_int("999", 12, 1, 50), 50)
        self.assertEqual(core.clamp_int("bad", 3, 0, 10), 3)
        self.assertAlmostEqual(core.clamp_float("0.2", 0.2, 0.0, 0.9), 0.2)
        self.assertAlmostEqual(core.clamp_float("2.5", 0.2, 0.0, 0.9), 0.9)
        self.assertAlmostEqual(core.clamp_float("-1", 0.2, 0.0, 0.9), 0.0)
        self.assertAlmostEqual(core.clamp_float("bad", 0.2, 0.0, 0.9), 0.2)
        self.assertEqual(core.normalize_source_language("AUTO"), "auto")
        self.assertEqual(core.normalize_source_language("   "), "ja")

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            d1 = root / "MovieA"
            d1.mkdir()
            strm = d1 / "MovieA.strm"
            strm.write_text("http://127.0.0.1:18003/?pickcode=x", encoding="utf-8")
            vid = d1 / "MovieA.mp4"
            vid.write_bytes(b"0" * 1024)
            ef = d1 / "extrafanart"
            ef.mkdir()
            (ef / "fanart1.jpg").write_bytes(b"img")

            found = core.scan_manual_media_paths(str(root))
            self.assertEqual(found, [strm])

    def test_worker_bidirectional_context_retry_and_cap(self) -> None:
        from unittest import mock

        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("emby_sub_worker_server", str(ws_path))
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        sys_p, user_p = ws.build_translation_prompts(
            lines=["大丈夫？"],
            prev_zh=["别担心"],
            next_src=["うん、平気だよ"],
            glossary_entries=[("平気", "没事", "")],
            source_lang="ja",
            context_window=2,
        )
        self.assertIn("前文参考", user_p)
        self.assertIn("别担心", user_p)
        self.assertIn("后文参考", user_p)
        self.assertIn("うん、平気だよ", user_p)
        self.assertIn("日文", sys_p)

        sys_en, _ = ws.build_translation_prompts(
            lines=["How are you?"],
            prev_zh=[],
            next_src=["I am fine."],
            glossary_entries=[],
            source_lang="en",
            context_window=2,
        )
        self.assertIn("多语种", sys_en)

        # Exponential backoff retry: fail twice, succeed on 3rd attempt
        calls = []

        def fake_http(*_a, **_kw):
            calls.append(1)
            if len(calls) < 3:
                raise RuntimeError("transient 429")
            return {"choices": [{"message": {"content": "没关系"}}]}

        with mock.patch.object(ws, "_http_json", side_effect=fake_http), mock.patch.object(ws.time, "sleep"):
            out = ws.translate_chat_call(
                endpoint_url="https://api.example.com/v1/chat/completions",
                model_name="demo",
                api_key="k",
                lines=["大丈夫"],
                prev_zh=[],
                glossary_entries=[],
                max_retries=3,
            )
        self.assertEqual(out, "没关系")
        self.assertEqual(len(calls), 3)

        # Duration cap still prevents long hanging spans
        capped = ws.cap_segment_durations([{"start": 100.0, "end": 2200.0, "jp": "テスト", "zh": "测试"}])
        self.assertLessEqual(capped[0]["end"] - capped[0]["start"], 12.0)

        # Anti-hallucination: moan/single-char repeat & ultra-short burst
        self.assertEqual(ws.collapse_repeats("啊啊啊啊啊啊"), "啊…")
        self.assertTrue(ws.is_hallucination("ああああああああ"))
        self.assertEqual(
            ws.filter_segments([{"start": 1161.77, "end": 1161.87, "text": "ああああああああああああ"}]),
            [],
        )
        self.assertEqual(
            ws.filter_segments([{"start": 10.0, "end": 10.1, "text": "これは超短い幻覚テキストです"}]),
            [],
        )

    def test_pending_115_queue_and_risk_detection(self) -> None:
        e1 = {"cloud_dir": "/lib/av/ABC-123", "local_path": "/lib/av/ABC-123/a.srt", "file_name": "a.srt", "reason": "403"}
        e2 = {"cloud_dir": "/lib/av/ABC-123/", "local_path": "/lib/av/ABC-123/a.srt", "file_name": "a.srt", "reason": "retry"}
        e3 = {"cloud_dir": "/lib/av/ABC-123", "local_path": "/lib/av/ABC-123/b.jpg", "file_name": "b.jpg", "reason": "403"}
        merged = core.merge_pending_115_entries([e1], [e2, e3])
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["reason"], "retry")

        pruned = core.prune_pending_115_entries(merged, {("/lib/av/ABC-123", "a.srt")})
        self.assertEqual(len(pruned), 1)
        self.assertEqual(pruned[0]["file_name"], "b.jpg")

        self.assertTrue(core.is_115_risk_error("AccessDenied by bucket policy"))
        self.assertTrue(core.is_115_risk_error("HTTP 403 forbidden"))
        self.assertTrue(core.is_115_risk_error("触发风控冷却中"))
        self.assertFalse(core.is_115_risk_error("connection reset by peer"))

    def test_sanitize_srt_text_stray_ufffd(self) -> None:
        # 1 stray U+FFFD block in a 50-block SRT should be cleaned and accepted
        blocks = [f"{i}\n00:00:{i % 60:02d},000 --> 00:00:{(i % 60) + 1:02d},000\n你好{i}" for i in range(1, 50)]
        blocks.append("50\n00:01:30,000 --> 00:01:31,000\n\ufffd유…")
        raw = "\n\n".join(blocks) + "\n"
        cleaned = core.sanitize_srt_text(raw)
        ok, cnt, _ = core.validate_srt_text(cleaned)
        self.assertTrue(ok)
        self.assertEqual(cnt, 49)
        self.assertNotIn("\ufffd", cleaned)

        # Heavy mojibake (>5 U+FFFD) must still be rejected
        bad = "\n\n".join(
            [f"{i}\n00:00:0{i},000 --> 00:00:0{i},500\n坏\ufffd字" for i in range(1, 8)]
        )
        cleaned_bad = core.sanitize_srt_text(bad)
        ok_bad, _, _ = core.validate_srt_text(cleaned_bad)
        self.assertFalse(ok_bad)

    def test_worker_silence_valley_chunking(self) -> None:
        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("sub_worker_chunk_mod", str(ws_path))
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        sr = 1000  # lightweight synthetic sample rate for fast unit test
        # Short audio -> single chunk
        short_audio = [0.1] * (400 * sr)
        self.assertEqual(
            ws.plan_silence_valley_chunks(short_audio, sr=sr, target_sec=420.0, min_tail_sec=60.0),
            [(0, len(short_audio))],
        )

        # 20 min audio with planted silence valleys near 400s and 830s
        total_sec = 1200
        audio = [0.15] * (total_sec * sr)
        for v_start, v_end in ((398, 402), (828, 832)):
            for i in range(v_start * sr, v_end * sr):
                audio[i] = 0.0

        chunks = ws.plan_silence_valley_chunks(
            audio, sr=sr, target_sec=420.0, search_window_sec=45.0, overlap_sec=2.5, min_tail_sec=60.0
        )
        self.assertEqual(len(chunks), 3)
        self.assertEqual(chunks[0][0], 0)
        self.assertEqual(chunks[-1][1], len(audio))
        # First boundary midpoint should sit right inside the planted [398s, 402s] valley
        mid1 = ((chunks[0][1] + chunks[1][0]) / 2.0) / sr
        self.assertTrue(398.0 <= mid1 <= 402.0, f"expected cut inside 398..402s, got {mid1:.2f}s")
        # Overlap between consecutive chunks should be ~2.5s
        ov1 = (chunks[0][1] - chunks[1][0]) / sr
        self.assertAlmostEqual(ov1, 2.5, delta=0.1)

        # Second boundary should land near planted [828s, 832s] valley
        mid2 = ((chunks[1][1] + chunks[2][0]) / 2.0) / sr
        self.assertTrue(828.0 <= mid2 <= 832.0, f"expected cut inside 828..832s, got {mid2:.2f}s")
        self.assertGreater(chunks[1][1], chunks[2][0])

    def test_worker_merge_chunk_segments(self) -> None:
        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("sub_worker_merge_mod", str(ws_path))
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        existing = [
            {"start": 415.0, "end": 418.0, "text": "今日はいい天気ですね。"},
            {"start": 418.5, "end": 421.0, "text": "もう少し近くに来て"},
        ]
        incoming = [
            {"start": 418.6, "end": 421.4, "text": "もう少し近くに来てもいいですよ。"},
            {"start": 422.0, "end": 424.5, "text": "大丈夫、誰も見ていません。"},
        ]
        merged = ws.merge_chunk_segments(existing, incoming, overlap_sec=3.0)
        self.assertEqual(len(merged), 3)
        self.assertEqual(merged[1]["text"], "もう少し近くに来てもいいですよ。")
        self.assertEqual(merged[2]["text"], "大丈夫、誰も見ていません。")

    def test_worker_evaluate_chunk_health(self) -> None:
        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("sub_worker_health_mod", str(ws_path))
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        # Healthy chunk
        normal = [{"start": i * 10.0, "end": i * 10.0 + 3.0, "text": f"これは正常な台詞です{i}"} for i in range(12)]
        ok, reason, _ = ws.evaluate_chunk_health(normal, 420.0, 0.35)
        self.assertTrue(ok, reason)

        # High energy but empty/low yield
        ok_low, reason_low, _ = ws.evaluate_chunk_health([], 420.0, 0.35)
        self.assertFalse(ok_low)
        self.assertTrue(reason_low.startswith("low_yield"))

        # High repetition / hallucinations
        repeated = [{"start": i * 5.0, "end": i * 5.0 + 2.0, "text": "同じ台詞"} for i in range(10)]
        ok_rep, reason_rep, _ = ws.evaluate_chunk_health(repeated, 300.0, 0.30)
        self.assertFalse(ok_rep)
        self.assertTrue(reason_rep.startswith("high_repeat"))

        # Normal conversation mixed with 7 short moans or moderate short-phrase burst must stay healthy
        with_moans = (
            [{"start": i * 5.0, "end": i * 5.0 + 2.0, "text": f"普通の会話です{i}"} for i in range(20)]
            + [{"start": 100.0 + i * 3.0, "end": 101.0 + i * 3.0, "text": "あー"} for i in range(7)]
        )
        ok_moan, reason_moan, _ = ws.evaluate_chunk_health(with_moans, 300.0, 0.40)
        self.assertTrue(ok_moan, reason_moan)

        short_burst = (
            [{"start": i * 5.0, "end": i * 5.0 + 2.0, "text": f"違う台詞です{i}"} for i in range(20)]
            + [{"start": 110.0 + i * 3.0, "end": 112.0 + i * 3.0, "text": "気持ちいい"} for i in range(7)]
        )
        ok_burst, reason_burst, _ = ws.evaluate_chunk_health(short_burst, 300.0, 0.40)
        self.assertTrue(ok_burst, reason_burst)

        # Overlong segment (>35s)
        overlong = [
            {"start": 0.0, "end": 42.0, "text": "とても長い一つのセグメントです"},
            {"start": 45.0, "end": 48.0, "text": "次の普通の台詞です"},
            {"start": 50.0, "end": 53.0, "text": "さらに別の台詞です"},
        ]
        ok_len, reason_len, _ = ws.evaluate_chunk_health(overlong, 300.0, 0.25)
        self.assertFalse(ok_len)
        self.assertTrue(reason_len.startswith("overlong"))

    def test_worker_v131_moan_periodic_and_scoring_regressions(self) -> None:
        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("sub_worker_v131_mod", str(ws_path))
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        # Short pure moans filtered; legitimate single short replies kept
        for m in ("あ", "あっ", "あー", "ん", "んー", "はぁ", "ふぅ", "うっ", "ん——"):
            self.assertTrue(ws.is_hallucination(m), f"expected filtered moan: {m}")
        for ok_txt in ("うん", "うん。", "ううん", "はい", "だめ", "すごい"):
            self.assertFalse(ws.is_hallucination(ok_txt), f"unexpectedly filtered valid reply: {ok_txt}")

        # Periodic 30s ending hallucination removed completely
        raw_periodic = [
            {"start": 100.0, "end": 102.0, "text": "今日は楽しかったね"},
            {"start": 157.0, "end": 162.0, "text": "おやすみ"},
            {"start": 187.0, "end": 192.0, "text": "おやすみ"},
            {"start": 217.0, "end": 222.0, "text": "おやすみ"},
        ]
        cleaned_periodic = ws.filter_segments(raw_periodic)
        self.assertEqual([s["jp"] for s in cleaned_periodic], ["今日は楽しかったね"])

        # Short <=3 char consecutive repeats capped at 2
        raw_short_rep = [{"start": i * 2.0, "end": i * 2.0 + 1.0, "text": "うん"} for i in range(4)]
        self.assertEqual(len(ws.filter_segments(raw_short_rep)), 2)

        # High global dup (0.45) WITHOUT consecutive runs and low drop rate must pass health check
        scattered = []
        pool = ["気持ちいい", "すごい", "やばい", "もっと", "いいよ", "大好き", "こっち見て", "恥ずかしい", "大丈夫", "ありがとう", "近いよ"]
        for i in range(20):
            txt = pool[i % len(pool)]
            scattered.append({"start": i * 10.0, "end": i * 10.0 + 2.0, "text": txt})
        ok_scat, reason_scat, _ = ws.evaluate_chunk_health(scattered, 420.0, 0.35)
        self.assertTrue(ok_scat, reason_scat)

        # Degenerate high-drop retry (raw=308, drop~0.89) must score strictly lower than clean primary (raw=30, drop=0.10)
        clean_primary = [{"start": i * 10.0, "end": i * 10.0 + 2.5, "text": f"正常な会話です{i}"} for i in range(27)] + [
            {"start": 280.0 + i * 2.0, "end": 281.0 + i * 2.0, "text": "んー"} for i in range(3)
        ]
        bad_retry = [{"start": i * 1.0, "end": i * 1.0 + 0.8, "text": f"普通の文{i}"} for i in range(34)] + [
            {"start": 50.0 + i * 1.0, "end": 50.8 + i * 1.0, "text": "あー"} for i in range(274)
        ]
        _, _, score_clean = ws.evaluate_chunk_health(clean_primary, 420.0, 0.35)
        _, _, score_bad = ws.evaluate_chunk_health(bad_retry, 420.0, 0.35)
        self.assertGreater(score_clean, score_bad, f"clean={score_clean:.2f} should beat bad={score_bad:.2f}")

    def test_worker_v132_phrase_cache_and_zh_postprocess(self) -> None:
        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("sub_worker_v132_mod", str(ws_path))
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        # Cache eligibility
        for ok_p in ("気持ちいい", "大丈夫", "恥ずかしい", "すごい"):
            self.assertTrue(ws.is_cacheable_short_phrase(ok_p), f"expected cacheable: {ok_p}")
        for no_p in ("それ", "あなた", "これはテスト", "a", "今日もとてもいい天気ですね"):
            self.assertFalse(ws.is_cacheable_short_phrase(no_p), f"expected non-cacheable: {no_p}")

        # Batch translate with cache skips repeated safe phrases and preserves ordering
        segs = [
            {"start": 0.0, "end": 1.0, "jp": "気持ちいい", "zh": ""},
            {"start": 2.0, "end": 3.0, "jp": "今日もいい天気だね", "zh": ""},
            {"start": 4.0, "end": 5.0, "jp": "気持ちいい！", "zh": ""},
            {"start": 6.0, "end": 7.0, "jp": "大丈夫？", "zh": ""},
            {"start": 8.0, "end": 9.0, "jp": "大丈夫", "zh": ""},
            {"start": 10.0, "end": 11.0, "jp": "気持ちいい", "zh": ""},
        ]
        sent_counts = []
        mapping = {
            "気持ちいい": "好舒服",
            "今日もいい天気だね": "今天天气真好",
            "大丈夫？": "没事吧？",
        }

        def fake_tx(batch_src, prev_zh, next_src):
            sent_counts.append(len(batch_src))
            return [mapping.get(s, s) for s in batch_src]

        out_segs, hits = ws.translate_segments_with_cache(
            segs, batch_size=2, context_window=2, translate_fn=fake_tx, source_lang="ja"
        )
        self.assertEqual(hits, 3)
        self.assertEqual(sum(sent_counts), 3)
        self.assertEqual([s["zh"] for s in out_segs], ["好舒服", "今天天气真好", "好舒服", "没事吧？", "没事吧？", "好舒服"])

        # Chinese-side secondary filter + periodic ending removal + min display duration smoothing
        zh_in = [
            {"start": 1.0, "end": 1.3, "jp": "x", "zh": "好快"},
            {"start": 2.0, "end": 2.3, "jp": "x", "zh": "啊——"},
            {"start": 2.5, "end": 2.8, "jp": "x", "zh": "嗯"},
            {"start": 3.0, "end": 3.3, "jp": "x", "zh": "很棒"},
            {"start": 3.6, "end": 3.9, "jp": "x", "zh": "下一句"},
            {"start": 10.0, "end": 11.0, "jp": "x", "zh": "对不起"},
            {"start": 12.0, "end": 13.0, "jp": "x", "zh": "对不起"},
            {"start": 14.0, "end": 15.0, "jp": "x", "zh": "对不起"},
            {"start": 100.0, "end": 105.0, "jp": "x", "zh": "晚安。"},
            {"start": 130.0, "end": 135.0, "jp": "x", "zh": "晚安。"},
            {"start": 160.0, "end": 165.0, "jp": "x", "zh": "晚安。"},
        ]
        zh_out = ws.postprocess_zh_segments(zh_in, min_display_sec=0.85)
        self.assertEqual([s["zh"] for s in zh_out], ["好快", "很棒", "下一句", "对不起", "对不起"])
        # 1.0->1.3 smoothed to >=0.85s (no collision with 3.0)
        self.assertAlmostEqual(zh_out[0]["end"], 1.85, places=2)
        # 3.0->3.3 capped to 3.55 so it does not collide with next_start=3.6
        self.assertAlmostEqual(zh_out[1]["end"], 3.55, places=2)
        # 3.6->3.9 smoothed to 4.45
        self.assertAlmostEqual(zh_out[2]["end"], 4.45, places=2)

    def test_v140_ui_tabs_and_worker_checkpoints(self) -> None:
        # 1. Verify redesigned VTabs/VWindow form schema
        ui_path = REPO_ROOT / "tools" / "emby-sub-worker" / "legacy-plugin" / "ui.py"
        ui_spec = importlib.util.spec_from_file_location("embysubrefiner_ui_v140", str(ui_path))
        ui_mod = importlib.util.module_from_spec(ui_spec)
        ui_spec.loader.exec_module(ui_mod)

        form = ui_mod.build_form(
            [{"title": "Emby1", "value": "Emby1"}],
            status_summary={
                "enabled": True,
                "worker_ok": True,
                "whisper_backend": "whispercpp",
                "queue_count": 2,
                "pending_115_count": 1,
            },
        )
        form_text = str(form)
        for expected in (
            "basic_tab",
            "worker_tab",
            "translate_tab",
            "storage_tab",
            "manual_tab",
            "VTabs",
            "VWindow",
            "VWindowItem",
            "prefetch_audio",
            "enable_checkpoint",
            "Metal GPU",
            "排队中: 2 部",
            "115 待补传: 1 个",
        ):
            self.assertIn(expected, form_text, f"missing in form schema: {expected}")

        # 2. Verify worker checkpoint fingerprint, pruning, chunk resume, and Stage B resume
        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("sub_worker_v140_mod", str(ws_path))
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            audio = td_p / "sample.wav"
            audio.write_bytes(b"RIFF" + (b"\x01\x02\x03\x04" * 50000))
            fp1 = ws.compute_audio_fingerprint(str(audio), "large-v3-turbo", "ja", 0.0, "Sakura-14B")
            fp2 = ws.compute_audio_fingerprint(str(audio), "large-v3-turbo", "ja", 0.0, "Sakura-14B")
            fp3 = ws.compute_audio_fingerprint(str(audio), "small", "ja", 0.0, "Sakura-14B")
            self.assertEqual(fp1, fp2)
            self.assertNotEqual(fp1, fp3)

            # Prune expired checkpoints
            ckpt_root = td_p / "checkpoints"
            old_dir = ckpt_root / "old"
            new_dir = ckpt_root / "new"
            old_dir.mkdir(parents=True)
            new_dir.mkdir(parents=True)
            import os as _os, time as _time
            ancient = _time.time() - (73 * 3600)
            _os.utime(old_dir, (ancient, ancient))
            removed = ws.prune_expired_checkpoints(ckpt_root, ttl_sec=72 * 3600)
            self.assertEqual(removed, 1)
            self.assertFalse(old_dir.exists())
            self.assertTrue(new_dir.exists())

            # Whisper chunk checkpoint load/verify
            chunk_ckpt = td_p / "whisper_chunks.json"
            ranges = [(0, 1000), (900, 2000), (1900, 3000)]
            ws._atomic_write_json(
                chunk_ckpt,
                {
                    "chunk_ranges": [list(r) for r in ranges],
                    "completed_chunks": 2,
                    "merged_segments": [{"start": 0.0, "end": 1.0, "text": "a"}],
                },
            )
            comp, loaded_segs = ws.load_whisper_chunk_checkpoint(chunk_ckpt, ranges)
            self.assertEqual(comp, 2)
            self.assertEqual(len(loaded_segs), 1)
            comp_mismatch, _ = ws.load_whisper_chunk_checkpoint(chunk_ckpt, [(0, 1200), (1100, 3000)])
            self.assertEqual(comp_mismatch, 0)

            # Stage B resume after mid-job interruption
            sb_ckpt = td_p / "stage_b.json"
            segs_run1 = [
                {"start": 0.0, "end": 1.0, "jp": "気持ちいい", "zh": ""},
                {"start": 2.0, "end": 3.0, "jp": "第一句台词", "zh": ""},
                {"start": 4.0, "end": 5.0, "jp": "第二句台词", "zh": ""},
                {"start": 6.0, "end": 7.0, "jp": "気持ちいい！", "zh": ""},
            ]
            calls_1 = []

            def fail_on_second(batch_src, prev_zh, next_src):
                calls_1.append(list(batch_src))
                if len(calls_1) == 2:
                    raise RuntimeError("simulated power loss")
                return ["好舒服", "第一句台词中文"]

            with self.assertRaises(RuntimeError):
                ws.translate_segments_with_cache(
                    segs_run1, batch_size=2, context_window=2, translate_fn=fail_on_second, checkpoint_path=sb_ckpt
                )
            self.assertTrue(sb_ckpt.is_file())

            # Resume into fresh segment list: only "第二句台词" needs LLM call; "気持ちいい！" comes from restored cache
            segs_run2 = [
                {"start": 0.0, "end": 1.0, "jp": "気持ちいい", "zh": ""},
                {"start": 2.0, "end": 3.0, "jp": "第一句台词", "zh": ""},
                {"start": 4.0, "end": 5.0, "jp": "第二句台词", "zh": ""},
                {"start": 6.0, "end": 7.0, "jp": "気持ちいい！", "zh": ""},
            ]
            calls_2 = []

            def resume_tx(batch_src, prev_zh, next_src):
                calls_2.append(list(batch_src))
                return ["第二句台词中文"]

            out2, hits2 = ws.translate_segments_with_cache(
                segs_run2, batch_size=2, context_window=2, translate_fn=resume_tx, checkpoint_path=sb_ckpt
            )
            self.assertEqual(calls_2, [["第二句台词"]])
            self.assertEqual(hits2, 1)
            self.assertEqual([s["zh"] for s in out2], ["好舒服", "第一句台词中文", "第二句台词中文", "好舒服"])

    def test_v150_merge_fragmented_jp_segments(self):
        import importlib.util

        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("worker_server_v150_a", ws_path)
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)
        segs = [
            {"start": 1.0, "end": 1.8, "jp": "なんか", "zh": ""},
            {"start": 1.9, "end": 2.9, "jp": "めっちゃいいよ", "zh": ""},
            {"start": 3.0, "end": 3.6, "jp": "実は。", "zh": ""},
            {"start": 4.2, "end": 5.0, "jp": "次の文です。", "zh": ""},
            {"start": 6.5, "end": 7.5, "jp": "離れた文", "zh": ""},
        ]
        merged = ws.merge_fragmented_jp_segments(segs)
        self.assertEqual(len(merged), 3)
        self.assertIn("なんか", merged[0]["jp"])
        self.assertIn("実は。", merged[0]["jp"])
        self.assertAlmostEqual(merged[0]["start"], 1.0)
        self.assertAlmostEqual(merged[0]["end"], 3.6)
        self.assertEqual(merged[1]["jp"], "次の文です。")
        self.assertEqual(merged[2]["jp"], "離れた文")

        # Duplicate clause collapsing & length cap enforcement
        dup_segs = [
            {"start": 10.0, "end": 11.0, "jp": "中3の冬、中3の冬、中3の冬", "zh": ""},
            {"start": 11.1, "end": 12.0, "jp": "中3の冬", "zh": ""},
            {"start": 13.0, "end": 14.0, "jp": "入りたい、入りたい、入りたい", "zh": ""},
            {"start": 15.0, "end": 16.0, "jp": "中3の冬、はい、中3の冬、はい", "zh": ""},
        ]
        dup_merged = ws.merge_fragmented_jp_segments(dup_segs)
        self.assertEqual(dup_merged[0]["jp"], "中3の冬")
        self.assertAlmostEqual(dup_merged[0]["end"], 12.0)
        self.assertEqual(dup_merged[1]["jp"], "入りたい")
        self.assertEqual(dup_merged[2]["jp"], "中3の冬")

        long_segs = [
            {"start": 20.0, "end": 21.0, "jp": "あいうえおかきくけこ", "zh": ""},
            {"start": 21.1, "end": 22.0, "jp": "さしすせそたちつてと", "zh": ""},
        ]
        self.assertEqual(len(ws.merge_fragmented_jp_segments(long_segs)), 2)

        # Glossary & prompt checks
        gloss_map = {jp: zh for jp, zh, _ in ws.BUILTIN_SPOKEN_GLOSSARY}
        self.assertEqual(gloss_map.get("初代券"), "初体验")
        self.assertEqual(gloss_map.get("スピード強"), "爱飙车")
        sys_p, user_p = ws.build_translation_prompts(["こんにちは"], [], [], [], source_lang="ja")
        self.assertIn("ドライブ大好きです -> 我超喜欢兜风的", sys_p)
        self.assertIn("不要机械复读", sys_p)
        self.assertIn("将下面的日文文本翻译成中文：", user_p)

    def test_v150_clean_model_lines_and_prompt_leak_retry(self):
        import importlib.util

        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("worker_server_v150_b", ws_path)
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)
        raw = "将下面的日文文本翻译成中文：\n1. 你好\n2. 走起\n"
        self.assertEqual(ws.clean_model_lines(raw), ["你好", "走起"])
        self.assertTrue(ws.needs_retry_translation("あ、本当ですね", "啊，本当ですね"))
        self.assertTrue(ws.needs_retry_translation("こんにちは", "将下面的日文文本翻译成中文"))
        self.assertFalse(ws.needs_retry_translation("こんにちは", "你好"))

    def test_v150_sanitize_zh_line(self):
        import importlib.util

        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("worker_server_v150_c", ws_path)
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)
        self.assertEqual(ws.sanitize_zh_line("那个ー。"), "那个——。")
        self.assertEqual(ws.sanitize_zh_line("将下面的日文文本翻译成中文：走起"), "走起")
        self.assertEqual(ws.sanitize_zh_line("将下面的日文文本翻译成中文"), "")
        self.assertEqual(ws.sanitize_zh_line("吊带袜。 あ，真的呢。"), "吊带袜。 啊，真的呢。")
        self.assertEqual(ws.sanitize_zh_line("うん。"), "嗯。")

    def test_v150_ui_uniform_two_column_grid(self):
        import importlib.util

        ui_path = REPO_ROOT / "tools" / "emby-sub-worker" / "legacy-plugin" / "ui.py"
        ui_spec = importlib.util.spec_from_file_location("embysub_ui_v150", ui_path)
        ui_mod = importlib.util.module_from_spec(ui_spec)
        ui_spec.loader.exec_module(ui_mod)
        form = ui_mod.build_form([{"title": "Emby", "value": "Emby"}], status_summary={"enabled": True, "worker_ok": True})
        md_vals = []

        def _walk(node):
            if isinstance(node, dict):
                if node.get("component") == "VCol":
                    props = node.get("props") or {}
                    if "md" in props:
                        md_vals.append(props["md"])
                for child in node.get("content") or []:
                    _walk(child)
            elif isinstance(node, list):
                for item in node:
                    _walk(item)

        _walk(form)
        self.assertNotIn(4, md_vals, f"Found non-uniform md=4 column in form: {md_vals}")
        import json

        form_str = json.dumps(form, ensure_ascii=False)
        self.assertIn("keep_ja_srt", form_str)
        self.assertIn("reuse_ja_srt", form_str)
        self.assertIn("ja_cache_days", form_str)

    def test_v151_parse_srt_and_reuse_ja_cache(self):
        import importlib.util

        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("worker_server_v151", ws_path)
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        sample_srt = (
            "1\n00:00:01,250 --> 00:00:03,500\n中3の冬、中3の冬\n\n"
            "2\n00:00:05.000 --> 00:00:07.200\nこんにちは\n世界\n"
        )
        segs = ws.parse_srt_to_segments(sample_srt)
        self.assertEqual(len(segs), 2)
        self.assertAlmostEqual(segs[0]["start"], 1.25)
        self.assertAlmostEqual(segs[0]["end"], 3.5)
        self.assertEqual(segs[0]["jp"], "中3の冬、中3の冬")
        self.assertEqual(segs[1]["jp"], "こんにちは 世界")

        # Cleanup empty audio path must be a safe no-op
        ws.WorkerState._cleanup_audio("")

        # Verify health advertises retranslate_from_srt_supported and enqueue stores input_jp_srt
        st = ws.WorkerState()
        self.assertTrue(st.health().get("retranslate_from_srt_supported"))
        st.enqueue("job_reuse_1", None, {"input_jp_srt": sample_srt, "source_language": "ja"})
        self.assertEqual(st.jobs["job_reuse_1"]["audio_path"], "")
        self.assertEqual(st.jobs["job_reuse_1"]["input_jp_srt"], sample_srt.strip())

        # Verify plugin _prune_ja_cache removes files older than ja_cache_days and keeps all when 0
        import ast
        import os
        import time
        from typing import Optional

        init_src = (REPO_ROOT / "tools" / "emby-sub-worker" / "legacy-plugin" / "entry.py").read_text(encoding="utf-8")
        tree = ast.parse(init_src)
        prune_node = None
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name == "_prune_ja_cache":
                prune_node = node
                break
        self.assertIsNotNone(prune_node)
        mod_ns = {"time": time, "core": core, "Optional": Optional, "logger": type("L", (), {"info": staticmethod(lambda *a: None)})()}
        exec(compile(ast.Module(body=[prune_node], type_ignores=[]), "<_prune_ja_cache>", "exec"), mod_ns)
        prune_fn = mod_ns["_prune_ja_cache"]

        with tempfile.TemporaryDirectory() as td:
            cdir = Path(td)
            old_f = cdir / "OLD-001.ja.srt"
            new_f = cdir / "NEW-001.ja.srt"
            old_f.write_text("old", encoding="utf-8")
            new_f.write_text("new", encoding="utf-8")
            old_ts = time.time() - 35 * 86400
            os.utime(old_f, (old_ts, old_ts))

            class _Stub:
                _ja_cache_days = 30
                def _ja_cache_dir(self):
                    return cdir

            stub = _Stub()
            # days=0 must keep everything
            stub._ja_cache_days = 0
            self.assertEqual(prune_fn(stub), 0)
            self.assertTrue(old_f.exists())
            self.assertTrue(new_f.exists())
            # days=30 must remove OLD-001 and retain NEW-001
            stub._ja_cache_days = 30
            self.assertEqual(prune_fn(stub), 1)
            self.assertFalse(old_f.exists())
            self.assertTrue(new_f.exists())

    def test_v152_noise_cleanup_overlong_and_cross_line_dedup(self):
        import importlib.util

        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("worker_server_v152", ws_path)
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        # 1) overlong only triggers on >35s, not 26-30s Whisper windows
        gt25_only = [
            {"start": 0.0, "end": 28.0, "text": "普通の少し長い台詞です"},
            {"start": 30.0, "end": 57.0, "text": "もう一つの長い台詞です"},
            {"start": 60.0, "end": 64.0, "text": "短い台詞です"},
        ]
        ok25, r25, _ = ws.evaluate_chunk_health(gt25_only, 300.0, 0.30)
        self.assertTrue(ok25, r25)

        gt35 = [
            {"start": 0.0, "end": 42.0, "text": "とても長い異常セグメントです"},
            {"start": 45.0, "end": 49.0, "text": "普通の台詞です"},
        ]
        ok35, r35, _ = ws.evaluate_chunk_health(gt35, 300.0, 0.30)
        self.assertFalse(ok35)
        self.assertTrue(r35.startswith("overlong"))

        # 2) Foreign gibberish cleanup while keeping whitelisted acronyms
        self.assertEqual(ws.sanitize_zh_line("ração，altro，i"), "")
        self.assertEqual(ws.sanitize_zh_line("dy"), "")
        self.assertEqual(ws.sanitize_zh_line("Logan Yuuu."), "")
        self.assertEqual(ws.sanitize_zh_line("去了去了 CAc yo"), "去了去了")
        self.assertEqual(ws.sanitize_zh_line("不行www"), "不行")
        self.assertEqual(ws.sanitize_zh_line("流 Muy bien"), "流")
        self.assertEqual(ws.sanitize_zh_line("没错 hoge…"), "没错…")
        self.assertEqual(ws.sanitize_zh_line("OK"), "OK")
        self.assertEqual(ws.sanitize_zh_line("Prestige的"), "Prestige的")
        self.assertEqual(ws.sanitize_zh_line("跳蚤市场的APP，这个"), "跳蚤市场的APP，这个")
        self.assertEqual(ws.sanitize_zh_line("是Youtuber对吧。"), "是Youtuber对吧。")
        self.assertEqual(ws.sanitize_zh_line("G罩杯的65吧？"), "G罩杯的65吧？")
        self.assertEqual(ws.sanitize_zh_line("那个V里好像有手交的场景"), "那个V里好像有手交的场景")
        self.assertEqual(ws.sanitize_zh_line("比起在sex里不得不射出来"), "比起在做爱里不得不射出来")
        self.assertEqual(ws.sanitize_zh_line("啊啊哈 a"), "啊啊哈")

        # 3) Unpunctuated 3-4x short phrase repeat collapse
        self.assertEqual(ws.collapse_repeats("好热好热好热好热"), "好热好热")
        self.assertEqual(ws.collapse_repeats("要去了要去了要去了要去了"), "要去了要去了")

        # 4) Cross-line duplicate within 3.5s (4+ char core) tightened to 1 clean entry in v1.5.4
        dup_lines = [
            {"start": 10.0 + i * 2.0, "end": 11.5 + i * 2.0, "jp": "中3の冬", "zh": "初三的冬天"}
            for i in range(5)
        ]
        pp = ws.postprocess_zh_segments(dup_lines)
        self.assertEqual(len(pp), 1)

        # 5) New spoken glossary terms & prompt guidance
        gloss = {jp: zh for jp, zh, _ in ws.BUILTIN_SPOKEN_GLOSSARY}
        self.assertEqual(gloss.get("中3"), "初三")
        self.assertEqual(gloss.get("sex"), "做爱")
        sys_p, _ = ws.build_translation_prompts(["テスト"], [], [], [], source_lang="ja")
        self.assertIn("片子/视频", sys_p)
        self.assertIn("拉丁字母噪音碎片", sys_p)

        # 6) v1.5.2: NH glossary, 5-8 char repeat collapse, overlong split, and relaxed run>=25 threshold
        self.assertEqual(gloss.get("ニューハーフ"), "伪娘")
        self.assertEqual(gloss.get("ペニクリ"), "伪娘肉棒")
        self.assertEqual(ws.collapse_repeats("我拔出来了我拔出来了我拔出来了"), "我拔出来了")
        self.assertEqual(
            ws.collapse_repeats("不过可能已经够了不过可能已经够了不过可能已经够了"),
            "不过可能已经够了",
        )
        long_seg = [
            {
                "start": 10.0,
                "end": 22.0,
                "jp": "long",
                "zh": "好了，爸爸我得去上班了，好了啦，别再耍废了。好了，你等一下也要吃饭哦。真是的，好了啦，快去坐好。真是的，你到底在干嘛呢？",
            }
        ]
        split_out = ws._split_overlong_zh_segments(long_seg, max_chars=32)
        self.assertGreaterEqual(len(split_out), 2)
        for i in range(len(split_out) - 1):
            self.assertLessEqual(split_out[i]["end"], split_out[i + 1]["start"] + 1e-6)
        self.assertAlmostEqual(split_out[0]["start"], 10.0, places=2)
        self.assertAlmostEqual(split_out[-1]["end"], 22.0, places=2)

        run20 = (
            [{"start": i * 3.0, "end": i * 3.0 + 2.0, "text": f"普通の台詞です{i}"} for i in range(40)]
            + [{"start": 130.0 + i * 2.0, "end": 131.5 + i * 2.0, "text": "すごく気持ちいい"} for i in range(20)]
        )
        ok_r20, msg_r20, _ = ws.evaluate_chunk_health(run20, 300.0, 0.40)
        self.assertTrue(ok_r20, msg_r20)
        run26 = (
            [{"start": i * 3.0, "end": i * 3.0 + 2.0, "text": f"普通の台詞です{i}"} for i in range(60)]
            + [{"start": 200.0 + i * 2.0, "end": 201.5 + i * 2.0, "text": "すごく気持ちいい"} for i in range(26)]
        )
        ok_r26, msg_r26, _ = ws.evaluate_chunk_health(run26, 300.0, 0.40)
        self.assertFalse(ok_r26)
        self.assertTrue(msg_r26.startswith("high_repeat"))

        # 7) v1.5.2+: tone-stripped cross-line dedup, ellipsis split, and new GVG-819 gloss entries
        tone_dups = [
            {"start": 13.0, "end": 15.0, "jp": "中3", "zh": "诶诶——，初三的冬天，来"},
            {"start": 16.0, "end": 18.0, "jp": "中3", "zh": "初三的冬天"},
            {"start": 19.0, "end": 21.0, "jp": "中3", "zh": "来，初三的冬天"},
            {"start": 22.0, "end": 24.0, "jp": "中3", "zh": "嗯，初三的冬天，嗯"},
            {"start": 25.0, "end": 27.0, "jp": "中3", "zh": "初三的冬天，嗯"},
        ]
        pp_tone = ws.postprocess_zh_segments(tone_dups)
        self.assertEqual(len(pp_tone), 1)
        self.assertEqual(pp_tone[0]["zh"], "诶诶——，初三的冬天，来")

        ellipsis_seg = [
            {
                "start": 10.0,
                "end": 25.0,
                "jp": "long",
                "zh": "你……从手指上传来的一股鼻息……传达给人类……我们选择了这样做……最喜欢了……我也最喜欢了……",
            }
        ]
        split_el = ws._split_overlong_zh_segments(ellipsis_seg, max_chars=32)
        self.assertGreaterEqual(len(split_el), 2)
        self.assertEqual(gloss.get("アナルデリバリー"), "肛门快递")
        self.assertEqual(gloss.get("アナルお菓子します"), "把肛门借给您")
        self.assertEqual(gloss.get("おちんちゃん"), "肉棒")

    def test_v153_prob_gating_sliding_window_and_retry_veto(self):
        import importlib.util

        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("worker_server_v153", ws_path)
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        # 1) Probability confidence gating
        self.assertTrue(ws.is_low_confidence_hallucination({"start": 0.0, "end": 2.0, "text": "謎の言葉", "avg_prob": 0.12}))
        self.assertTrue(ws.is_low_confidence_hallucination({"start": 0.0, "end": 2.0, "text": "おもち", "no_speech_prob": 0.85, "avg_prob": 0.30}))
        self.assertTrue(ws.is_low_confidence_hallucination({"start": 0.0, "end": 2.0, "text": "短い幻覚", "avg_prob": 0.21, "low_prob_ratio": 0.75}))
        self.assertTrue(ws.is_low_confidence_hallucination({"start": 0.0, "end": 8.0, "text": "すごく長く引き伸ばされた幻覚テキスト", "avg_prob": 0.22, "low_prob_ratio": 0.80}))
        self.assertTrue(ws.is_low_confidence_hallucination({"start": 0.0, "end": 1.0, "text": "abcdef", "avg_prob": 0.25}))
        self.assertFalse(ws.is_low_confidence_hallucination({"start": 0.0, "end": 2.5, "text": "今日は本当にありがとうね", "avg_prob": 0.72}))
        self.assertFalse(ws.is_low_confidence_hallucination({"start": 0.0, "end": 2.0, "text": "普通の台詞です"}))

        # 2) Intra-segment nested loop detection
        self.assertTrue(ws._is_intra_segment_nested_loop("私はあなたがあなたを愛しているあなたがあなたを愛している"))
        self.assertFalse(ws._is_intra_segment_nested_loop("今日は駅前のカフェで友達と二時間くらいゆっくりお茶を飲んだよ"))

        # 3) 55s sliding-window interleaved & A/B collapse detection
        interleaved_low = [
            {"start": 10.0, "end": 12.0, "jp": "おもち甘くなります", "avg_prob": 0.30},
            {"start": 14.0, "end": 16.0, "jp": "おいしい", "avg_prob": 0.75},
            {"start": 18.0, "end": 20.0, "jp": "おもち甘くなります", "avg_prob": 0.32},
            {"start": 22.0, "end": 24.0, "jp": "おもち甘くなります", "avg_prob": 0.28},
            {"start": 26.0, "end": 28.0, "jp": "おもち甘くなります", "avg_prob": 0.31},
            {"start": 30.0, "end": 32.0, "jp": "おもち甘くなります", "avg_prob": 0.29},
            {"start": 34.0, "end": 36.0, "jp": "おもち甘くなります", "avg_prob": 0.30},
        ]
        cleaned_low, dropped_low = ws._remove_window_stat_hallucinations(interleaved_low, window_sec=55.0, text_key="jp")
        self.assertEqual(dropped_low, 6)
        self.assertEqual([s["jp"] for s in cleaned_low], ["おいしい"])

        interleaved_noprob = [
            {"start": s["start"], "end": s["end"], "jp": s["jp"]} for s in interleaved_low
        ]
        cleaned_np, dropped_np = ws._remove_window_stat_hallucinations(interleaved_noprob, window_sec=55.0, text_key="jp")
        self.assertEqual(dropped_np, 5)
        self.assertEqual([s["jp"] for s in cleaned_np], ["おもち甘くなります", "おいしい"])

        ab_collapse = [
            {"start": i * 3.0, "end": i * 3.0 + 1.5, "jp": "おもち甘くなります" if i % 2 == 0 else "おいしいです", "avg_prob": 0.30}
            for i in range(10)
        ]
        cleaned_ab, dropped_ab = ws._remove_window_stat_hallucinations(ab_collapse, window_sec=55.0, text_key="jp")
        self.assertEqual(cleaned_ab, [])
        self.assertEqual(dropped_ab, 10)

        normal_15 = [
            {"start": i * 3.0, "end": i * 3.0 + 2.0, "jp": f"今日はとても楽しい話をたくさんしました{i}", "avg_prob": 0.80}
            for i in range(15)
        ]
        cleaned_norm, dropped_norm = ws._remove_window_stat_hallucinations(normal_15, window_sec=55.0, text_key="jp")
        self.assertEqual(dropped_norm, 0)
        self.assertEqual(len(cleaned_norm), 15)

        mixed_legit = (
            [{"start": i * 4.0, "end": i * 4.0 + 2.0, "jp": "気持ちいい", "avg_prob": 0.82} for i in range(4)]
            + [{"start": 18.0 + i * 4.0, "end": 20.0 + i * 4.0, "jp": f"ちゃんとした別の会話だよ{i}", "avg_prob": 0.85} for i in range(6)]
        )
        cleaned_mix, dropped_mix = ws._remove_window_stat_hallucinations(mixed_legit, window_sec=55.0, text_key="jp")
        self.assertEqual(dropped_mix, 0)
        self.assertEqual(len(cleaned_mix), 10)

        # 4) evaluate_chunk_health penalizes huge run=131 / drop=0.92 strictly below run=13 / drop=0.87 and flags low_conf
        primary_r13 = (
            [{"start": i * 3.0, "end": i * 3.0 + 2.0, "text": f"正常な会話です{i}"} for i in range(13)]
            + [{"start": 50.0 + i * 2.0, "end": 51.0 + i * 2.0, "text": "あー"} for i in range(74)]
            + [{"start": 200.0 + i * 2.0, "end": 201.5 + i * 2.0, "text": "すごいよ"} for i in range(13)]
        )
        bad_r131 = (
            [{"start": i * 2.0, "end": i * 2.0 + 1.5, "text": f"少ない会話{i}"} for i in range(12)]
            + [{"start": 30.0 + i * 2.0, "end": 31.5 + i * 2.0, "text": "同じ長い幻覚文です"} for i in range(131)]
        )
        _, _, score_r13 = ws.evaluate_chunk_health(primary_r13, 300.0, 0.40)
        _, _, score_r131 = ws.evaluate_chunk_health(bad_r131, 300.0, 0.40)
        self.assertGreater(score_r13, score_r131, f"r13={score_r13:.2f} should beat r131={score_r131:.2f}")

        low_conf_chunk = [
            {"start": i * 4.0, "end": i * 4.0 + 2.0, "text": f"不明なノイズ断片{i}", "avg_prob": 0.10}
            for i in range(12)
        ]
        ok_lc, reason_lc, _ = ws.evaluate_chunk_health(low_conf_chunk, 100.0, 0.40)
        self.assertFalse(ok_lc)
        self.assertTrue(reason_lc.startswith("low_conf"), reason_lc)

        # 5) Chinese-side 55s sliding-window fallback
        zh_interleaved = [
            {"start": 10.0, "end": 12.0, "jp": "x", "zh": "年糕会变甜哦"},
            {"start": 14.0, "end": 16.0, "jp": "x", "zh": "真好吃"},
            {"start": 18.0, "end": 20.0, "jp": "x", "zh": "年糕会变甜哦"},
            {"start": 22.0, "end": 24.0, "jp": "x", "zh": "年糕会变甜哦"},
            {"start": 26.0, "end": 28.0, "jp": "x", "zh": "年糕会变甜哦"},
            {"start": 30.0, "end": 32.0, "jp": "x", "zh": "年糕会变甜哦"},
            {"start": 34.0, "end": 36.0, "jp": "x", "zh": "年糕会变甜哦"},
        ]
        zh_pp = ws.postprocess_zh_segments(zh_interleaved)
        self.assertEqual([s["zh"] for s in zh_pp], ["年糕会变甜哦", "真好吃"])

        # 6) filter_segments stats collection
        f_stats = {}
        f_out = ws.filter_segments(
            [
                {"start": 1.0, "end": 3.0, "text": "今日はいい天気だね", "avg_prob": 0.85},
                {"start": 4.0, "end": 6.0, "text": "低確率のノイズ", "avg_prob": 0.11},
                {"start": 7.0, "end": 12.0, "text": "私はあなたがあなたを愛しているあなたがあなたを愛している", "avg_prob": 0.60},
            ],
            stats=f_stats,
        )
        self.assertEqual([s["jp"] for s in f_out], ["今日はいい天気だね"])
        self.assertEqual(f_stats["prob_segments"], 3)
        self.assertEqual(f_stats["dropped_prob"], 1)
        self.assertEqual(f_stats["dropped_rule"], 1)
        self.assertEqual(f_stats["dropped_window"], 0)
        self.assertAlmostEqual(f_stats["mean_prob_kept"], 0.85, places=2)

    def test_v154_comma_split_fullwidth_punct_dedup_and_vad_gate(self):
        import importlib.util

        ws_path = REPO_ROOT / "tools" / "emby-sub-worker" / "worker_server.py"
        ws_spec = importlib.util.spec_from_file_location("worker_server_v154", ws_path)
        ws = importlib.util.module_from_spec(ws_spec)
        ws_spec.loader.exec_module(ws)

        # 1) Level-2 comma split fallback for >32 char lines ending with a single period
        long_comma = [
            {
                "start": 10.0,
                "end": 20.0,
                "jp": "long",
                "zh": "今天天气真的很不错，我们下午一起去公园散步，顺便买点咖啡和甜点，晚上再回去看电影。",
            }
        ]
        sp = ws._split_overlong_zh_segments(long_comma, max_chars=32)
        self.assertGreaterEqual(len(sp), 2)
        self.assertTrue(all(len(x["zh"]) <= 32 for x in sp), [x["zh"] for x in sp])
        self.assertFalse(sp[0]["zh"].endswith("，"))

        # 2) Half-width to full-width Chinese punctuation (preserving numbers/times)
        self.assertEqual(ws.sanitize_zh_line("真的吗? 不行, 快停下来!"), "真的吗？不行，快停下来！")
        self.assertEqual(ws.sanitize_zh_line("现在10:30了, 还有3.5公里, 共1,000元: 对吧;"), "现在10:30了，还有3.5公里，共1,000元：对吧；")

        # 3) 2x intra-line 4-8 char repeat collapse (while keeping short 2-3 char phrases)
        self.assertEqual(ws.collapse_repeats("我拔出来了我拔出来了"), "我拔出来了")
        self.assertEqual(ws.collapse_repeats("好像要去了，好像要去了"), "好像要去了")
        self.assertEqual(ws.collapse_repeats("好热好热"), "好热好热")

        # 4) 3.5s near-duplicate 4+ char core tightened to 1 line with extended end
        near_4 = [
            {"start": 10.0, "end": 11.5, "jp": "x", "zh": "初三的冬天"},
            {"start": 12.2, "end": 13.8, "jp": "x", "zh": "嗯，初三的冬天，嗯"},
            {"start": 20.0, "end": 22.0, "jp": "y", "zh": "下一句正常台词"},
        ]
        pp4 = ws.postprocess_zh_segments(near_4)
        self.assertEqual([s["zh"] for s in pp4], ["初三的冬天", "下一句正常台词"])
        self.assertAlmostEqual(pp4[0]["end"], 13.8, places=2)

        # 5) FireRedVAD retry skip predicate
        self.assertTrue(ws.should_skip_retry_by_vad("low_yield(0<2,energy=0.80)", 0.04, 0.0))
        self.assertFalse(ws.should_skip_retry_by_vad("low_yield(0<2,energy=0.80)", 0.35, 0.0))
        self.assertTrue(ws.should_skip_retry_by_vad("high_repeat(drop=0.88,cdup=0.90,run=50)", 0.09, 0.88))
        self.assertFalse(ws.should_skip_retry_by_vad("high_repeat(drop=0.88,cdup=0.90,run=50)", 0.45, 0.88))
        self.assertFalse(ws.should_skip_retry_by_vad("high_repeat(drop=0.88,cdup=0.90,run=50)", None, 0.88))

        # 6) Updated Sakura system prompt teaches full-width punct, anti-translationese, and 2x repeat condensation
        sys_p, _ = ws.build_translation_prompts(["テスト"], [], [], [], source_lang="ja")
        self.assertIn("全角", sys_p)
        self.assertIn("翻译腔", sys_p)
        self.assertIn("ちょっと待って、ちょっと待って、ダメだってば！ -> 等等，别这样啦！", sys_p)
        self.assertIn("なんかすごく恥ずかしい感じするんだけど -> 哎呀，总觉得好害羞啊", sys_p)
        self.assertIn("そんなに見つめられたら、なんか変な気分になっちゃうよ -> 你这么盯着我看，我都快把持不住了", sys_p)


if __name__ == "__main__":
    unittest.main()
