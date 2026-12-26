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
