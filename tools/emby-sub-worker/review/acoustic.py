"""Acoustic verification against archived PCM, with no external service."""

from prepare import files, CACHE, digest, kana
from decide import norm
import os, json, wave, hashlib
from pathlib import Path
import numpy as np
from functools import lru_cache


def run():
    import onnxruntime as rt
    from propose import build

    rows = build()[-1]
    audio = files()["audio"]
    sha = digest(audio)
    if sha != json.loads((CACHE / "输入.json").read_text())["audio"][1]:
        raise ValueError("原声不匹配")
    d = Path(os.environ["REVIEW_ACOUSTIC"])
    weights = [
        d / z for z in ("kana.onnx", "vocab.json", "ph_model_q4.onnx", "ph_vocab.json")
    ]
    signature = [digest(t) for t in weights]
    sessions = []
    so = rt.SessionOptions()
    so.intra_op_num_threads = 4
    tmp = CACHE / "alignment"
    tmp.mkdir(exist_ok=True)
    count = 0
    with wave.open(str(audio)) as f:
        if f.getparams()[:3] != (1, 2, 16000):
            raise ValueError("仅接受 16 kHz 单声道 PCM16")
        for x in rows:
            a, b = x["a"], x["b"]
            cache = tmp / (
                hashlib.sha256(
                    json.dumps(["v1", signature, sha, a, b]).encode()
                ).hexdigest()
                + ".npz"
            )
            if not cache.exists():
                if not sessions:
                    sessions = [
                        rt.InferenceSession(
                            str(z), so, providers=["CPUExecutionProvider"]
                        )
                        for z in weights[::2]
                    ]
                lo = max(a - 220, 0)
                f.setpos(lo * 16)
                raw = (
                    np.frombuffer(
                        f.readframes((b + 220 - lo) * 16), dtype="<i2"
                    ).astype("f")
                    / 32768
                )
                normalized = (raw - raw.mean()) / np.sqrt(raw.var() + 1e-7)
                arrays = [
                    model.run(None, {"input_values": values[None].astype("f")})[0][0]
                    for model, values in zip(sessions, (normalized, raw))
                ]
                path = cache.with_suffix(".tmp.npz")
                np.savez_compressed(path, *arrays)
                path.replace(cache)
                count += 1
                if count % 60 == 0:
                    print(count, flush=True)
            x["cache_path"] = cache
    print("new acoustic windows", count, flush=True)
    return rows, weights, signature, sha


def alignment(logp, ids, blank):
    """Sum paths with blank separation between identical symbols."""
    states = np.full(2 * len(ids) + 1, blank, dtype=int)
    states[1::2] = ids
    acc = np.full(len(states), -np.inf)
    acc[0] = 0
    jump = np.zeros(len(states), bool)
    jump[2:] = (states[2:] != blank) & (states[2:] != states[:-2])
    for obs in logp[:, states]:
        step = np.logaddexp(acc[1:], acc[:-1])
        step[1:] = np.where(jump[2:], np.logaddexp(step[1:], acc[:-2]), step[1:])
        acc[1:] = step
        acc += obs
    return np.logaddexp(acc[-1], acc[-2]) if ids else acc[0]


@lru_cache(5000)
def phones(t):
    import pyopenjtalk

    return pyopenjtalk.g2p(norm(t)).split() if norm(t) else []


def score(logits, vocab, is_ph, texts):
    from scipy.special import log_softmax

    y = logits.copy()
    blank = "PAD" if is_ph else "[PAD]"
    for dst, src in (
        [("PAD", "sil"), ("PAD", "pau"), ("i", "I"), ("u", "U")]
        if is_ph
        else [(blank, "|")]
    ):
        y[:, vocab[dst]] = np.logaddexp(y[:, vocab[dst]], y[:, vocab[src]])
        y[:, vocab[src]] = -1000
    p = log_softmax(y, axis=1)
    result = {}
    for text in texts:
        tokens = phones(text) if is_ph else list(kana(text))
        tokens = [
            t.lower() if t in ("U", "I") else t
            for t in tokens
            if t not in ("sil", "pau")
        ]
        if len(tokens) < 2 or any(t not in vocab for t in tokens):
            continue
        raw = alignment(p, [vocab[t] for t in tokens], vocab[blank])
        if np.isfinite(raw):
            result[text] = round(float(raw / len(y)), 5)
    return result


def compare():
    from additional import candidates

    rows, weights, signature, sha = run()
    res = {}
    for x in rows:
        texts = sorted(
            {
                x["jp"],
                x.get("new", ""),
                *(
                    norm(x["sound"][k])
                    for k in ("短窗Reazon", "短窗Sense", "定位Reazon", "定位Sense")
                ),
                *[s for s, _ in candidates(x)],
            }
            - {""}
        )
        with np.load(x["cache_path"]) as vals:
            scores = [
                score(vals["arr_" + str(i)], json.loads(p.read_text()), i == 1, texts)
                for i, p in enumerate(weights[1::2])
            ]
        res[str(x["a"])] = {"end": x["b"], "kana": scores[0], "phone": scores[1]}
    path = CACHE / "声学复核.json"
    temp = path.with_suffix(".tmp")
    temp.write_text(
        json.dumps(
            dict(audio=sha, models=signature, items=res), ensure_ascii=False, indent=1
        )
    )
    temp.replace(path)


if __name__ == "__main__":
    compare()
