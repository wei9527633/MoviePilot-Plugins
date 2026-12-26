"""Regression tests for the optional dialogue pass, without network or a model."""

from pathlib import Path
import json
import tempfile
import threading
import sys
import unittest
from unittest.mock import patch

worker = Path(__file__).resolve().parents[1] / "tools/emby-sub-worker"
sys.path.insert(0, str(worker))
import jp_review


def track(*rows):
    return "".join(
        f"{n}\n{jp_review._clock(a)} --> {jp_review._clock(b)}\n{text}\n\n"
        for n, (a, b, text) in enumerate(rows, 1)
    )


class SceneTests(unittest.TestCase):
    jp = track(
        (0, 1000, "試験"), (1200, 1700, "甲"), (1800, 2000, "乙"), (3000, 5000, "次")
    )
    zh = track((1200, 1700, "甲"), (1800, 2000, "乙"), (3000, 5000, "下条"))
    merge = dict(i=0, k=1, a=1100, b=2500, jp="確認", zh="合并")

    def test_pair(self):
        a, b = jp_review.apply_scene(self.jp, self.zh, [self.merge])
        self.assertEqual(
            a, track((0, 1000, "試験"), (1100, 2500, "確認"), (3000, 5000, "次"))
        )
        self.assertEqual(b, track((1100, 2500, "合并"), (3000, 5000, "下条")))

    def test_unsafe_ranges(self):
        for kw in [
            dict(a=900),
            dict(b=3001),
            dict(a=1250),
            dict(b=1999),
            dict(k=2),
            dict(i=-1),
            dict(zh=""),
            dict(zh="1\n2"),
        ]:
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                jp_review.apply_scene(self.jp, self.zh, [dict(self.merge, **kw)])
        with self.assertRaises(ValueError):
            jp_review.apply_scene(self.jp, self.zh, [self.merge, self.merge])

    def test_hidden_line(self):
        jp = track(
            (1200, 1700, "甲"),
            (1700, 1800, "隠"),
            (1800, 2000, "乙"),
            (3000, 5000, "次"),
        )
        with self.assertRaises(ValueError):
            jp_review.apply_scene(jp, self.zh, [self.merge])

    def test_fallback_and_cancel(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            event = threading.Event()
            args = (
                self.jp,
                self.zh,
                dict(checked=2, changed=1, held=0),
                root,
                root / "inputs.json",
                event,
                lambda _: None,
                {},
            )

            def write(*a, **kw):
                (root / "scene.json").write_text(
                    json.dumps(dict(edits=[self.merge], held=2, checked=4))
                )

            with patch.object(jp_review.ensemble, "run_command", side_effect=write):
                a, b, status = jp_review.supplement(*args)
                self.assertEqual(
                    (
                        status["merged"],
                        status["checked"],
                        status["changed"],
                        status["held"],
                    ),
                    (1, 6, 2, 2),
                )
            with patch.object(jp_review.ensemble, "run_command", return_value=None):
                a, b, status = jp_review.supplement(*args)
                self.assertEqual(
                    (a, b, status["scene"]), (self.jp, self.zh, "fallback")
                )
                event.set()
                with self.assertRaisesRegex(RuntimeError, "cancelled"):
                    jp_review.supplement(*args)


class DialogueRules(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        sys.path.insert(0, str(worker / "review"))
        cls.addClassCleanup(sys.path.pop, 0)
        try:
            import scene_decide, scene_rank
            from textbase import Cue, Index
        except ModuleNotFoundError as e:
            if e.name in ["sudachipy", "pykakasi", "numpy"]:
                raise unittest.SkipTest(str(e))
            raise
        cls.rules = scene_decide
        cls.rank = scene_rank
        cls.Cue = Cue
        cls.Index = Index

    def test_no_reversal(self):
        self.assertTrue(self.rules.protected("やめてください", "見てください"))
        self.assertTrue(self.rules.protected("行きません", "行きます"))
        self.assertTrue(self.rules.protected("先生が", "私が"))

    def test_answer(self):
        j = [self.Cue(50, 800, "すみません"), self.Cue(1300, 2100, "こちらの方")]
        zh = [self.Cue(50, 800, "对不起"), self.Cue(1300, 2100, "这边")]
        alt = self.Index({"Qwen": [self.Cue(1200, 2200, "こちらこそ")]})
        rows = [(x.a, x.b, {x.text: []}, []) for x in j]
        alerts = self.rank.audit(j, zh, alt, rows)
        self.assertGreater(alerts[1]["points"], 0)
        self.assertIn("C", alerts[1]["proof"])
        self.assertEqual(self.rank.select(j, alerts, {1300}), [])
        p = {
            "i": 2,
            "k": 2,
            "action": "局部",
            "new": "こちらこそ。",
            "translations": ["我才该道歉。", "彼此彼此。"],
        }
        self.assertEqual(self.rules.decide(p, alerts[1], j, zh)[0], "我才该道歉。")
        j[1] = self.Cue(20000, 21000, "こちらの方")
        self.assertFalse(self.rules.decide(p, alerts[1], j, zh)[0])

    def test_role_injection(self):
        x = self.Cue(0, 1000, "似合う？")
        p = dict(i=1, k=1, action="局部", new=x.text, translations=["很适合我吗？"] * 2)
        self.assertFalse(
            self.rules.decide(p, {"proof": {}}, [x], [self.Cue(0, 1000, "合适吗？")])[0]
        )

    def test_families_and_long_trailing_silence(self):
        import scene_verify as v

        x = self.Cue(100, 1400, "今、雨が降る")
        side = self.Cue(190, 5200, "今、飴が降る")
        idx = self.Index({"Qwen": [side], "QwenJP": [side]})
        voices = v.collect(x, idx, {"S": [side.text] * 3})
        self.assertEqual(voices, {"今飴が降る": ["Qwen", "S"]})
        self.assertEqual(list(v.stable_options(x, voices)), [])

    def test_first_pass_keeps_alternatives(self):
        import scene_verify as v

        local = v.prior_local(
            {
                "短窗Sense": "返す",
                "增益Sense": "返す",
                "定位Reazon": "帰す",
                "长窗Sense": "隣の発話",
            }
        )
        self.assertEqual(local, {"S": ["返す", "返す"], "R": ["帰す"]})

    def test_evidence_veto(self):
        import scene_verify as v
        from unittest.mock import Mock

        j = [self.Cue(0, 1000, "もう着いたよ")]
        plan = {
            "i": 1,
            "k": 1,
            "action": "多路复听复核",
            "new": "もう聞いたよ",
            "sources": ["R", "S", "Qwen", "Whisper"],
        }
        align = Mock()
        for delta in ([], [-0.3, 0.02, -0.01], [0.04, -0.04, 0.01], [0.04, 0.1, -0.15]):
            align.compare.return_value = delta
            self.assertTrue(v.acoustic_guard(plan, j, align))
        align.compare.return_value = [0.05, 0.13, 0.08]
        self.assertFalse(v.acoustic_guard(plan, j, align))

    def test_no_ambiguous_person_change(self):
        import scene_verify as v

        j = [self.Cue(0, 1000, "彼女は？"), self.Cue(1300, 2500, "どうしたいの？")]
        zh = [self.Cue(0, 1000, "她呢？"), self.Cue(1300, 2500, "她想做什么？")]
        votes = {"どうしたいの": ["R", "S", "MOSS"]}
        flags = v.risks(j, zh, 1, votes)
        self.assertIn("第三人称缺依据", flags)
        self.assertEqual(list(v.contextual(j, zh, 1, votes, flags, self.Index({}))), [])
        self.assertEqual(
            len(list(v.contextual(j[1:], zh[1:], 0, votes, flags, self.Index({})))), 1
        )

    def test_no_negation_or_role_loss(self):
        import scene_verify as v

        p = {"action": "多路复听复核", "new": "行こう"}
        for before, after in [
            ("不要走", "走吧"),
            ("不能离开", "可以离开"),
            ("我会跟你去", "你会跟我去"),
            ("走吧", "叫他们走"),
            ("走吧", "不要走"),
        ]:
            self.assertTrue(v.language_guard(p, before, after))
        self.assertFalse(v.language_guard(p, "特别开心", "非常开心"))

    def test_passive_verification(self):
        import scene_verify as v

        plan = {
            "action": "核对被动句施受",
            "translations": ["会被他们听见。", "他们也会被听见。"],
        }
        self.assertFalse(v.contextual_translation(plan, "")[0])
        plan["translations"][1] = "会被那些人听见。"
        self.assertTrue(v.contextual_translation(plan, "")[0])

    def test_split_question_requires_independent_families(self):
        import scene_verify as v
        from unittest.mock import Mock

        j = [self.Cue(100, 1000, "抹茶ですと。"), self.Cue(1200, 2900, "どうですか？")]
        full = self.Cue(80, 3000, "抹茶ってどうですか？")
        ev = Mock()
        ev.wav.getnframes.return_value = 64000
        ev.listen.side_effect = lambda req: {
            i: {"R": [full.text], "S": [full.text]} for i in req
        }
        for names, expected in [(("Qwen", "QwenJP"), 0), (("Qwen", "Whisper"), 1)]:
            idx = self.Index({n: [full] for n in names})
            self.assertEqual(
                len(list(v.cross_questions(j, idx, j, ev, set()))), expected
            )
            self.assertEqual(
                list(
                    v.cross_questions(
                        j, idx, j + [self.Cue(1010, 1100, "はい")], ev, set()
                    )
                ),
                [],
            )
        ev.listen.side_effect = lambda req: {0: {"R": [full.text], "S": ["いいえ"]}}
        self.assertEqual(list(v.cross_questions(j, idx, j, ev, set())), [])

    def test_retry_never_splices_prompt(self):
        from unittest.mock import Mock

        j = [self.Cue(0, 500, "続き"), self.Cue(500, 1300, "元気ですか？")]
        ask = Mock(side_effect=["前文\n元气", "好吗？", "还好吗？"])
        p = {"i": 2, "k": 2, "new": j[1].text, "action": "话题与问句重断"}
        self.assertEqual(self.rules.render(ask, p, j, j), ["还好吗？", "好吗？"])
        self.assertTrue(p["retried"])
        self.assertEqual(ask.call_count, 3)

    def test_conflicting_plans_do_not_win_by_order(self):
        import scene_verify as v

        plans = [
            {"i": 1, "k": 2, "hold": ""},
            {"i": 2, "k": 2, "hold": ""},
            {"i": 3, "k": 3, "hold": ""},
        ]
        v.guard_conflicts(plans)
        self.assertEqual([bool(p["hold"]) for p in plans], [True, True, False])
