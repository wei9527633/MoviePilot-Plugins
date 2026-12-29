"""Studio Japanese batches. Only neutral, unambiguous acknowledgements may be reused."""
import hashlib
import json
import logging
import re

# Never strip arbitrary punctuation to make a cache key. In particular, ううん
# (often negative), questions, names, and parts of longer clauses need context.
_REPLY = re.compile(r"(うん(?:うん)?)([。.!！?？…]*)")
_ACK = re.compile(r"(?:嗯嗯?|唔|是的?|对[啊呀的]?|好[啊呀的吧]?|行|没错|知道了|明白了|可以|是啊|是呀)[。.!！…]*")
_NEUTRAL = {"うん": "嗯", "うんうん": "嗯嗯"}


def checked(jp, zh):
    """Keep a contextual answer on its own line, repair unrelated spillover."""
    m = _REPLY.fullmatch(jp)
    if not m:
        return zh
    tail = m[2]
    if '?' in tail or '？' in tail:
        return zh if re.fullmatch(r'(?:嗯嗯?|唔|啊|诶|什么|怎么了)[？?]+', zh) else '嗯？'
    if _ACK.fullmatch(zh):
        return zh
    ending = '！' if re.search('[!！]', tail) else '……' if '…' in tail else '。'
    return _NEUTRAL[m[1]] + ending


def cache_key(jp):
    # Do not merge a statement and an exclamation, or two different replies.
    return jp.removesuffix("。") if jp in ("うん", "うん。", "うんうん", "うんうん。") else None


def restore(path, signature, count):
    if path is None:
        return None
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    # Legacy stage B can contain both a poisoned dictionary and expanded copies
    # in zh_list. Keep stage A (recognition), discard all unbound translations.
    if not isinstance(saved, dict) or saved.get("studio_replies_v2") != signature:
        return None
    values = saved.get("zh_list")
    if not isinstance(values, list) or len(values) != count:
        return None
    return values


def translate(rows, batch_size, context_window, translate_fn, progress, cancel, path, write):
    total = len(rows)
    size, window = max(1, int(batch_size)), max(0, int(context_window))
    src = [str(r.get("jp") or "").strip() for r in rows]
    # Do not resume a translation made with the old lookahead policy.
    signature = hashlib.sha256(json.dumps(
        [src, size, window, [(r.get("start"), r.get("end")) for r in rows]],
        ensure_ascii=False).encode()).hexdigest()
    saved = restore(path, signature, total)
    hits = 0
    neutral = {}
    pending = []

    def check_cancel():
        if cancel and cancel.is_set():
            raise RuntimeError("cancelled")

    def assign(i, z):
        rows[i]["zh"] = value = checked(src[i], z.strip())
        key = cache_key(src[i])
        if key and value in (_NEUTRAL[key], _NEUTRAL[key] + "。"):
            neutral.setdefault(key, value)

    def save():
        if path is not None:
            try:
                write(path, {"studio_replies_v2": signature,
                             "zh_list": [r.get("zh") or "" for r in rows]})
            except OSError:
                logging.getLogger(__name__).warning("Studio translation checkpoint unavailable")

    def flush():
        if not pending:
            return
        check_cancel()
        first, last = pending[0], pending[-1]
        if progress:
            progress(first + 1, last + 1, total)
        start = first
        while start > max(0, first-window):
            left, right = rows[start-1], rows[start]
            if ("start" in right and "end" in left and right["start"]-left["end"] >= 10
                    or not left.get("zh") or left["zh"] == "［听不清］"):
                break
            start -= 1
        prev = [r["zh"] for r in rows[start:first]]
        batch = translate_fn([src[i] for i in pending], prev, [])
        check_cancel()
        if not isinstance(batch, (list, tuple)) or len(batch) != len(pending):
            raise RuntimeError("翻译返回行数不一致，已保留上一批进度。")
        for i, z in zip(pending, batch):
            assign(i, str(z or ""))
        pending.clear()
        save()

    for i, row in enumerate(rows):
        check_cancel()
        z = row.get("zh") or (saved[i] if saved else "")
        if isinstance(z, str) and z.strip() and "\ufffd" not in z:
            assign(i, z)
            continue
        key = cache_key(src[i])
        if key in neutral:
            row["zh"] = neutral[key]
            hits += 1
            continue
        # No speculative fan-out of an unvalidated translation within a batch.
        pending.append(i)
        if len(pending) >= size:
            flush()
    flush()
    save()  # Includes trailing cache hits and repaired checkpoint entries.
    return rows, hits


# Only isolated commands. Do not infer polarity from an embedded verb, e.g.
# やめてほしくない or やめないでと言われた. Keep questions and explicit objects intact.
_STOP = re.compile(r"(先生)?(絶対に?)?(もう)?(?:やめて|止めて|やめろ)(ください)?[よね]?[。！!…]*")
_CONTINUE = re.compile(r"(先生)?(絶対に?)?(?:やめないで|止めないで)(ください)?[よね]?[。！!…]*")
_REVERSED = re.compile(r"(?:老师)?(?:请)?(?:绝对|千万|一定)?(?:别|不要|不能|不许|不准|不可以)(?:再)?(?:停|停下|停下来|住手|停止)[啊呀了吧哦]*[。！!…]*")
_HALT = re.compile(r"(?:老师)?(?:请)?(?:一定要|快|赶快|马上)?(?:停|停下|停下来|住手|停止|别这样|别再这样了)[啊呀了吧哦]*[。！!…]*")
_SPEECH = re.compile(r"(?:老师)?(?:你)?(?:也)?(?:请)?(?:别|不要)(?:再)?说(?:话)?了?[啊呀吧啦]*[。！!…]*")


def guard_command(jp, zh, isolated=False):
    """Keep an unsupported speaking verb out of an isolated stop request."""
    src = re.sub(r"[、，,\s]", "", jp)
    target = re.sub(r"[，,\s]", "", zh)
    stop = _STOP.fullmatch(src)
    if stop and (_REVERSED.fullmatch(target) or (isolated and _SPEECH.fullmatch(target))):
        prefix = ("老师，" if stop[1] else "") + ("请" if stop[4] else "")
        return prefix + ("一定要停下。" if stop[2] else "别再这样了。" if stop[3] else "停下。")
    more = _CONTINUE.fullmatch(src)
    if more and _HALT.fullmatch(target):
        prefix = ("老师，" if more[1] else "") + ("请" if more[3] else "")
        return prefix + ("千万别停。" if more[2] else "不要停。")
    return zh
