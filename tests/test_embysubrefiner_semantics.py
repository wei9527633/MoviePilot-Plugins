"""Offline Japanese Studio regression tests. Synthetic lines, no model or network."""

import importlib.util
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

WORKER = Path(__file__).resolve().parents[1] / "tools/studio-worker"
spec = importlib.util.spec_from_file_location(
    "studio_worker_under_test", WORKER / "worker_server.py"
)
w = importlib.util.module_from_spec(spec)
with patch.object(sys, "path", [str(WORKER), *sys.path]):
    spec.loader.exec_module(w)
    from studio_moss_300 import bridge, dialogue, japanese, replies


def cues(*pairs):
    return [
        {"jp": j, "zh": z, "start": i * 2.0, "end": i * 2.0 + 1}
        for i, (j, z) in enumerate(pairs)
    ]


def mismatch():
    return cues(
        ("君のお兄さんは", "我明白的"),
        ("親切な人だね", "你是在担心天气"),
        ("え？", "所以才不愿意出门吧？"),
        *[("話そう", "聊聊")] * 15,
        ("俺にはわかるよ", "我懂的"),
        ("天気が心配で", "你是在担心天气"),
        ("出かけたくないだろう", "所以才不愿意出门吧？"),
    )


def review(rows, callback):
    bridge.review_translation(rows, callback, threading.Event(), Mock())
    return [r["zh"] for r in rows]


class SemanticTests(unittest.TestCase):
    def test_no_future_on_recursive_split(self):
        with patch.object(
            w, "translate_chat_call", side_effect=["合并了", "好", "来吧"]
        ) as call:
            w.translate_batch_aligned(
                "",
                "",
                "",
                ["はい", "行こう"],
                [],
                [],
                next_src=["別の話"],
                studio_names=True,
            )
        self.assertTrue(all(not c.kwargs["next_src"] for c in call.call_args_list))

    def test_other_languages_keep_context(self):
        with patch.object(w, "translate_chat_call", return_value="今天") as call:
            w.translate_batch_aligned(
                "", "", "", ["Today"], [], [], source_lang="en", next_src=["Hi"]
            )
        self.assertEqual(call.call_args.kwargs["next_src"], ["Hi"])

    def test_pause_resets_previous_context(self):
        rows = cues(("昨日", "昨天"), ("今", "现在"), ("明日", ""))
        rows[-1].update(start=30, end=31)
        cb = Mock(return_value=["明天"])
        replies.translate(rows, 18, 3, cb, None, None, None, None)
        cb.assert_called_once_with(["明日"], [], [])

    def test_same_length_wrong_batch(self):
        rows = mismatch()
        expected = ["你哥哥啊", "真是个热心人", "咦？"]
        cb = Mock(return_value=expected)
        before = [r["zh"] for r in rows]
        self.assertEqual(review(rows, cb), expected + before[3:])
        cb.assert_called_once_with([r["jp"] for r in rows[:3]], [], [])

    def test_failed_group_is_atomic(self):
        for answer in (
            ["哥哥"],
            ["哥哥", "熱心な人", "咦？"],
            ["哥哥", "热心人", "那天为什么不来呢？"],
        ):
            rows = mismatch()
            self.assertEqual(
                [r["zh"] for r in rows], review(rows, Mock(return_value=answer))
            )

    def test_optional_review_failure_preserves_text(self):
        rows = mismatch()
        self.assertEqual(
            [r["zh"] for r in rows], review(rows, Mock(side_effect=TimeoutError()))
        )

    def test_relation_and_scope(self):
        rows = cues(
            ("あの人はいい医者だと思う", "我觉得你是个好医生"),
            ("一人じゃできないことができた", "我做到了只有一个人才能做到的事"),
        )
        out = ["我觉得那个人是个好医生", "我做到了一个人做不到的事"]
        self.assertEqual(review(rows, Mock(side_effect=[[s] for s in out])), out)

    def test_abstain_on_ambiguous_retry(self):
        rows = cues(
            ("あの人はいい医者だと思う", "我觉得你是个好医生"),
            ("二人じゃできないことができた", "只有两个人才能做到"),
        )
        cb = Mock(side_effect=[["我是个好医生"], ["我们做到了只有两个人做不到的事"]])
        self.assertEqual([r["zh"] for r in rows], review(rows, cb))

    def test_valid_context(self):
        rows = cues(
            ("俺のこと", "你不是"),
            ("待ってたんじゃないのか", "在等我吗"),
            ("大人じゃないとわからない", "只有大人才懂吧"),
            ("あの人は君を知ってる", "那个人认识你"),
            ("係は？", "那有担任什么职务吗？"),
            ("え？", "怎么回事？"),
        )
        cb = Mock()
        review(rows, cb)
        cb.assert_not_called()

    def test_obligation_requires_same_subject(self):
        rows = cues(
            ("部屋は", "房间就是"), ("綺麗じゃなきゃダメなんだ", "不干净一点怎么行呢")
        )
        before = [r["zh"] for r in rows]
        self.assertEqual(review(rows, Mock(return_value=["家里", "必须干净"])), before)
        alt = ["房间", "必须干净才行"]
        self.assertEqual(review(rows, Mock(return_value=alt)), alt)

    def test_missing_positive_clause(self):
        rows = cues(("二人じゃできないことができたね", "我们俩独处时做不了这事"))
        candidate = "我们做到了只靠两个人做不到的事"
        self.assertEqual(review(rows, Mock(return_value=[candidate])), [candidate])

    def test_unrelated_response_and_repeated_source(self):
        rows = mismatch()
        for a, b in zip(rows[:3], rows[-3:]):
            b["jp"] = a["jp"]
        cb = Mock()
        review(rows, cb)
        cb.assert_not_called()

    def test_no_future_on_single_line_retry(self):
        with patch.object(
            w, "translate_chat_call", side_effect=["これは", "可以"]
        ) as call:
            w.translate_batch_aligned(
                "", "", "", ["いい"], [], [], next_src=["窓"], studio_names=True
            )
        self.assertTrue(all(not c.kwargs["next_src"] for c in call.call_args_list))

    def test_no_retries_or_preview_in_optional_review(self):
        with patch.object(w, "translate_chat_call", return_value="好，。") as call:
            self.assertEqual(w.review_studio_lines(["はい"], [], 4), ["好。"])
        self.assertEqual(call.call_args.kwargs["timeout"], 4)
        self.assertEqual(call.call_args.kwargs["max_retries"], 0)
        self.assertEqual(call.call_args.kwargs["context_window"], 0)

    def test_checkpoint_and_cancel(self):
        cues(("はい", ""))
        # A pre-fix stage B must not enter the new prompt policy.
        path = Mock()
        path.read_text.return_value = '{"studio_replies_v1":"abc","zh_list":["错"]}'
        self.assertIsNone(replies.restore(path, "abc", 1))
        stop = threading.Event()

        def interrupted(src, left):
            stop.set()
            raise TimeoutError()

        with self.assertRaisesRegex(RuntimeError, "cancelled"):
            bridge.review_translation(
                mismatch(), Mock(), stop, Mock(), retry=interrupted
            )


class DisplayRepeatTests(unittest.TestCase):
    def compact(self, rows):
        before = [r.copy() for r in rows]
        result = dialogue.compact_bilingual(rows)
        self.assertEqual(rows, before)
        self.assertTrue(
            all(
                result[i - 1]["end"] <= result[i]["start"]
                for i in range(1, len(result))
            )
        )
        return result

    def test_chant_pauses_and_max_duration(self):
        rows = cues(*[("応援！", "加油！")] * 15)
        for row in rows[10:]:
            row["start"] += 3
            row["end"] += 3
        out = self.compact(rows)
        self.assertEqual([r["start"] for r in out], [0, 23])
        self.assertTrue(all(r["end"] - r["start"] <= 4 for r in out))
        self.assertEqual(self.compact(out), out)

    def test_brief_repetitions_and_voice_changes(self):
        group = cues(*[("応援", "加油")] * 6)
        group[3]["dual_speaker"] = True
        self.assertEqual(self.compact(group), group)
        for i, row in enumerate(group):
            row.update(speaker=str(i // 3), dual_speaker=False)
        self.assertEqual(self.compact(group), group)
        self.assertEqual(self.compact(group[:2]), group[:2])

    def test_distinct_lines_protected(self):
        for pair in [
            ("ううん", "不"),
            ("待って", "等等"),
            ("いい？", "好吗"),
            ("はい", "嗯？"),
            ("やめて", "停下"),
            ("三", "三"),
            ("来ない", "没来"),
            ("先生", "老师"),
        ]:
            group = cues(*[pair] * 6)
            self.assertEqual(self.compact(group), group)
        group = cues(*([("分かった", "好"), ("了解", "好")] * 4))
        self.assertEqual(self.compact(group), group)
        group = cues(*([("はい", "好"), ("はい", "我明白")] * 4))
        self.assertEqual(self.compact(group), group)

    def test_breaths_vs_replies(self):
        group = cues(("好き？", "喜欢吗？"), *[("ん", "嗯")] * 5, ("行こう", "走吧"))
        self.assertEqual(self.compact(group), [group[0], group[1], group[-1]])
        self.assertEqual(self.compact(group[1:]), [group[-1]])
        self.assertEqual(self.compact(group[1:-1]), [group[1]])
        self.assertEqual(len(self.compact(cues(*[("うん", "嗯")] * 5))), 1)
        self.assertEqual(len(self.compact(cues(*[("えぇ", "哎哎")] * 2))), 1)

    def test_mixed_words_and_large_gap(self):
        group = cues(*[("ん", "嗯")] * 5, ("おはよう", "早"))
        group[-2].update(start=21, end=22)
        group[-1].update(start=25, end=26)
        self.assertEqual(self.compact(group), group[-2:])
        group = cues(("うん", "嗯"), ("ほんとに？", "真的？"), ("うん", "嗯"))
        self.assertEqual(self.compact(group), group)

    def test_within_cue(self):
        group = cues(
            ("そう、そう、そう", "对，对，对！"),
            ("はい", "行，行，行"),
            ("はい、はい、はい", "行，行，行吗？"),
            ("やめて、やめて、やめて", "停，停，停"),
        )
        out = self.compact(group)
        self.assertEqual(out[0]["zh"], "对！")
        self.assertEqual(out[0]["jp"], group[0]["jp"])
        self.assertEqual(out[1:], group[1:])


class AcousticTests(unittest.TestCase):
    @staticmethod
    def audio(*lines):
        return [
            {"text": s, "start": i * 2.0, "end": i * 2.0 + 1, "speaker": "s"}
            for i, s in enumerate(lines)
        ]

    def test_acknowledgments(self):
        group = self.audio(*(["うん"] * 5))
        out, _, merged = dialogue.compact(group)
        self.assertEqual(len(merged), 3)
        self.assertTrue(all(r["end"] - r["start"] <= 7 for r in out))
        for changes in (
            {"text": "ううん"},
            {"text": "うん？"},
            {"speaker": "x"},
            {"speaker": ""},
            {"dual_speaker": True},
            {"text": "［聞き取り不明］"},
        ):
            rows = group.copy()
            rows[2] = dict(group[2], **changes)
            self.assertEqual(dialogue.compact(rows)[0], rows)

    def test_homophone(self):
        rows = self.audio("透けてる", "ガラスが", "好き通るね")

        def convert(s):
            return [{"hira": s.replace("透", "す").replace("好", "す")}]

        self.assertEqual(japanese.proposals(rows), [2])
        new = "ガラスが透き通るね"
        self.assertEqual(japanese.repair(rows, 2, [new, new], convert), "透き通るね")
        for alt in (
            [new],
            [new, "ガラスが違うね"],
            ["透き通るね"] * 2,
            ["ガラスが透き通らないね"] * 2,
        ):
            self.assertIsNone(japanese.repair(rows, 2, alt, convert))
        self.assertIsNone(japanese.repair(rows[1:], 1, [new, new], convert))

    def test_whole_word_needs_isolated_support(self):
        rows = self.audio("ねえ", "理科嫌いどうかな？")
        new = "ねえ理科室どうかな"

        def convert(s):
            return [{"hira": "りかしつ"}]

        self.assertEqual(japanese.proposals(rows), [1])
        self.assertIsNone(
            japanese.repair(rows, 1, [new, new], convert, ["理科室どうかな"] * 1)
        )
        self.assertEqual(
            japanese.repair(rows, 1, [new, new], convert, ["理科室どうかな"] * 2),
            "理科室どうかな？",
        )
        rows[1]["dual_speaker"] = True
        self.assertFalse(japanese.proposals(rows))

    def test_similar_name_requires_explicit_kanji_twice(self):
        rows = self.audio("え？", "やままと")
        names = {"やまもと": "山本"}
        self.assertEqual(japanese.proposals(rows, names), [1])
        self.assertIsNone(
            japanese.repair(rows, 1, ["え、山本", "え、山田"], Mock(), aliases=names)
        )
        self.assertIsNone(japanese.repair(rows, 1, ["え、山本"] * 2, Mock()))
        self.assertEqual(
            japanese.repair(rows, 1, ["え、山本"] * 2, Mock(), aliases=names), "山本"
        )
        self.assertIsNone(
            japanese.near_name("やままと", dict(names, やまのと="山野戸"))
        )

    def test_names_stay_local(self):
        def convert(s):
            return [{"hira": "やまもと"}]

        rows = self.audio(
            "山本くん",
            "山本さん",
            "やまもとさん",
            "やまもと",
            "やまもとです",
            "John Smith",
        )
        out, n = japanese.spelling(rows, convert)
        self.assertEqual(n, 2)
        self.assertEqual(
            [r["text"] for r in out[2:]],
            ["山本さん", "山本", "やまもとです", "John Smith"],
        )
        self.assertEqual(japanese.spelling(rows[1:], convert)[1], 0)
        self.assertEqual(
            japanese.spelling(rows + self.audio("山元さん"), convert)[1], 0
        )


if __name__ == "__main__":
    unittest.main()


class MetadataWorkerTests(unittest.TestCase):
    def test_metadata_lifecycle(self):
        data = dict(model=w.DEFAULT_TRANSLATE_MODEL, messages=[
            dict(role="system", content="translate"), dict(role="user", content="test")
        ], url="https://invalid.example", max_tokens=50000)
        with patch.object(w, "llm") as llm, patch.object(w, "_http_json") as chat, patch.object(w, "active", "test"):
            chat.return_value = {"choices":[{"message":{"content":"结果"}}]}
            self.assertEqual(w.translate_metadata(data)[0], 503)
            self.assertEqual(w.translate_metadata(dict(data, model="unknown"))[0], 422)
            llm.ensure_running.assert_not_called()
            with patch.object(w, "subtitle_translating", True):
                self.assertEqual(w.translate_metadata(data)[0], 200)
                self.assertEqual(chat.call_args.kwargs["payload"]["max_tokens"], 2048)
                self.assertNotIn("url", chat.call_args.kwargs["payload"])
                timer = w.idle_timer
                timer.cancel()
                with patch.object(w.threading, "current_thread", return_value=timer):
                    w.release_metadata()
                llm.stop_if_owned.assert_not_called()
            with patch.object(w, "active", None):
                self.assertEqual(w.translate_metadata(data)[0], 200)
                latest = w.idle_timer
                latest.cancel()
                with patch.object(w.threading, "current_thread", return_value=timer):
                    w.release_metadata()
                llm.stop_if_owned.assert_not_called()
                with patch.object(w.threading, "current_thread", return_value=latest):
                    w.release_metadata()
                llm.stop_if_owned.assert_called_once()


class LeaseTest(unittest.TestCase):
    def test_queue_does_not_load_or_perpetually_extend(self):
        with patch.object(w,"llm") as llm, patch.object(w,"activity","idle"), \
                patch.object(w,"idle_timer",None), patch.object(w,"activity_until",0), \
                patch.object(w,"last_translation",100), patch.object(w.time,"monotonic",return_value=110), \
                patch.object(w,"arm_release") as arm:
            w.set_activity("batch")
            arm.assert_not_called()
            w.idle_timer = Mock()
            w.set_activity("download")
            arm.assert_called_once_with(890)
            w.set_activity("download")
            arm.assert_called_once()
            w.set_activity("idle")
            arm.assert_called_with(120)
            llm.ensure_running.assert_not_called()
