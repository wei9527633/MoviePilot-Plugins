"""Audio kernels copied from the 1.7.0 Worker jp_quiet.py."""

import numpy as np
import scipy.signal as sig


def compress(x):
    # 40 ms RMS, 160 ms gain smoothing. Never more than 12 dB boost.
    power = sig.fftconvolve(x * x, np.ones(640, dtype="f") / 640, mode="same")
    gain = np.clip((0.052 / np.sqrt(np.maximum(power, 1e-7))) ** 0.68, 0.38, 4)
    g = sig.fftconvolve(
        np.pad(gain, (1280, 1280), mode="edge"),
        np.ones(2561, dtype="f") / 2561,
        mode="valid",
    )
    return np.tanh(x * g).astype("f")


def recognizers(root):
    import sherpa_onnx as so

    folder = root / "sense"
    root = root / "rz"
    r = so.OfflineRecognizer.from_transducer(
        encoder=str(root / "encoder-epoch-99-avg-1.int8.onnx"),
        decoder=str(root / "decoder-epoch-99-avg-1.onnx"),
        joiner=str(root / "joiner-epoch-99-avg-1.int8.onnx"),
        tokens=str(root / "tokens.txt"),
        num_threads=3,
        decoding_method="modified_beam_search",
    )
    return r, so.OfflineRecognizer.from_sense_voice(
        model=str(folder / "model.int8.onnx"),
        tokens=str(folder / "tokens.txt"),
        num_threads=3,
        language="ja",
        use_itn=True,
    )


def decode(model, lo, x):
    st = model.create_stream()
    st.accept_waveform(16000, np.pad(x, (0, 6400)))
    model.decode_stream(st)
    r = st.result
    return [
        lo,
        r.text,
        [
            (lo + round(t * 1000), c)
            for t, c in zip(r.timestamps, r.tokens)
            if t * 16000 < len(x)
        ],
        r.event,
    ]
