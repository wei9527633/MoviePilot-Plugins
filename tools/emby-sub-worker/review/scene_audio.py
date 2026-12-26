"""Per-film phoneme comparisons and short, overlapping local decodes."""

import hashlib
import json
import os
from pathlib import Path

import numpy as np
import onnxruntime as rt
from acoustic import score
from local_asr import decode, recognizers
from prepare import CACHE, WORKER, digest
from textbase import kana


def candidates(x, index):
    alts = {x.text: ["main"]}
    for n, y in index.near(x):
        d = min(x.b, y.b) - max(x.a, y.a)
        if (
            d >= 0.48 * (x.b - x.a)
            and d >= 0.36 * (y.b - y.a)
            and len(y.text) <= 58
            and y.sound
        ):
            alts.setdefault(y.text, []).append(n)
    return alts


def clip(w, a, b):
    start = max(0, a) * 16
    end = min(w.getnframes(), b * 16)
    if end <= start or end - start > 16000 * 30:
        raise ValueError("invalid scene audio span")
    w.setpos(start)
    return np.frombuffer(w.readframes(end - start), dtype="<i2").astype("f") / 32768


class Evidence:
    def __init__(self, w):
        if w.getparams()[:3] != (1, 2, 16000):
            raise ValueError("expected 16k mono PCM16")
        self.wav = w
        self.root = Path(os.environ["REVIEW_ACOUSTIC"])
        self.model = self.root / "ph_model_q4.onnx"
        vocab = self.root / "ph_vocab.json"
        self.vocab = json.loads(vocab.read_text())
        self.session = None
        self.folder = CACHE / "scene"
        self.folder.mkdir(exist_ok=True)
        manifest = json.loads((CACHE / "输入.json").read_text())
        self.key = [manifest["audio"][1], digest(self.model), digest(vocab)]

    def cached(self, params, make):
        key = hashlib.sha256(json.dumps([self.key, params]).encode()).hexdigest()
        path = self.folder / (key + ".json")
        if path.exists():
            try:
                return json.loads(path.read_text())
            except ValueError:
                pass
        val = make()
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(val, ensure_ascii=False, allow_nan=False))
        tmp.replace(path)
        return val

    def scores(self, a, b, words, padding):
        def compute():
            if self.session is None:
                opts = rt.SessionOptions()
                opts.intra_op_num_threads = 3
                self.session = rt.InferenceSession(
                    str(self.model), opts, providers=["CPUExecutionProvider"]
                )
            results = []
            for left, right in padding:
                raw = clip(self.wav, a - left, b + right)
                y = self.session.run(None, {"input_values": raw[None]})[0][0]
                results.append(score(y, self.vocab, True, words))
            return results

        return self.cached(["phones1", a, b, list(words), padding], compute)

    def compare(self, j, index):
        results = []
        for x in j:
            alts = candidates(x, index)
            scores = []
            if (
                x.b - x.a <= 15000
                and x.a * 16 < self.wav.getnframes()
                and any(kana(t) != x.sound for t in alts)
            ):
                scores = self.scores(x.a, x.b, alts, [(190, 190), (550, 550)])
            results.append((x.a, x.b, alts, scores))
        return results

    def listen(self, requests):
        models = None

        def run(windows):
            nonlocal models
            if models is None:
                models = recognizers(WORKER)
            return {
                name: [decode(model, a, clip(self.wav, a, b))[1] for a, b in windows]
                for name, model in zip(("R", "S"), models)
            }

        out = {}
        for i, windows in requests.items():
            out[i] = self.cached(["decode1", windows], lambda: run(windows))
        return out


def japanese_windows(w, requests):
    """Only recheck questions with evidence of a split across two cues."""
    if not requests:
        return {}
    from whisperjav.crispasr.engine import BindingEngine

    path = next((WORKER / "hf/hub").glob("*/snapshots/*/qwen3*anime*.gguf"))
    model = BindingEngine(
        path, "qwen3", use_gpu=True, n_threads=4, tokens_per_second=12
    )
    model.open()
    try:
        return {
            i: [
                "".join(t.text for t in model.transcribe(clip(w, a, b)))
                for a, b in windows
            ]
            for i, windows in requests.items()
        }
    finally:
        model.close()
