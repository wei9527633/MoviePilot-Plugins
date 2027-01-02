"""Local subtitle preparation independent of the serialized transfer path."""
from concurrent.futures import Future
from copy import copy
import sys
import tempfile
import threading
import time
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from app.log import logger

from .parser import parse_file
from .safety import main_videos, qb_manifest
from .subtitles import SUB_EXTS, probe_video_duration_sec


class Lane:
    """Prefer explicit backlog requests without interrupting a transfer or starving normal work."""

    def __init__(self):
        self.cv = threading.Condition()
        self.active = None
        self.waiting = []
        self.burst = 0
        self.last_stage = 0.0

    def _next(self):
        preferred = not (self.burst >= 2 and any(not p for _, p in self.waiting))
        return next((t for t, p in self.waiting if p == preferred), self.waiting[0][0])

    @contextmanager
    def turn(self, priority):
        ticket = object()
        with self.cv:
            self.waiting.append((ticket, priority))
            try:
                self.cv.wait_for(lambda: self.active is None and self._next() is ticket)
                self.active = priority
                self.burst = self.burst + 1 if priority else 0
            finally:
                self.waiting.remove((ticket, priority))
                self.cv.notify_all()
        try:
            yield
        finally:
            with self.cv:
                self.active = None
                self.cv.notify_all()

    def defer_stage(self, preparing):
        with self.cv:
            if self.active or any(priority for _, priority in self.waiting):
                return True
            return preparing and time.monotonic() - self.last_stage < 600

    def staged(self):
        with self.cv:
            self.last_stage = time.monotonic()


lane = vars(sys).setdefault("_javorganizer_local_lane", Lane())
_worker = vars(sys).setdefault("_javorganizer_sub_worker", threading.Lock())


def owned_download(plugin, src, number):
    """Only a complete, uniquely owned, single-video qB download may be prepared."""
    found = []
    for name, qb in plugin._get_qb_services(allow_fallback_all=True):
        items, failed = qb.get_torrents()
        if failed or items is None:
            return False
        for task in items:
            root = getattr(task, "content_path", "")
            if Path(task.save_path) not in src.parents or (root and Path(root) not in (src, *src.parents)):
                continue
            files = qb.get_files(task.hash)
            if not files:
                return False
            if not any(Path(task.save_path) / f.name == src for f in files):
                continue
            if str(task.state).lower().startswith(("checking", "error", "missing", "moving")):
                return False
            manifest = qb_manifest(qb, task, plugin._watch_local_dirs())
            if main_videos(manifest) != [src]:
                return False
            found.append(plugin._mteam_store.get_state(f"owner:{name}:{str(task.hash).lower()}"))
    return found == [number]


def signature(plugin, src, parsed):
    siblings = tuple(sorted((p.name, plugin._source_stat(p)) for p in src.parent.iterdir()
                            if p.suffix.lower() in SUB_EXTS and p.is_file()))
    lib = getattr(plugin._sub_finder, "local_sub_dir", "")
    library = Path(lib).stat().st_mtime_ns if lib and Path(lib).is_dir() else None
    return (plugin._source_stat(src), parsed.number, parsed.output_stem, parsed.category,
            parsed.has_chinese_sub, siblings, library)


# Current uploads never evict the next title or depend on qB ownership.
# An upload has already been admitted by its caller. Only read its local input.
_upload_slots = vars(sys).setdefault("_javorganizer_upload_sub_slots", threading.BoundedSemaphore(2))


def prepare(plugin, job, parsed, meta, stamp, stem, cancel_event=None):
    src = job["src"]
    with tempfile.TemporaryDirectory(prefix="jav-sub-") as work:
        folder = Path(work).resolve()
        if parsed.category == "domestic":
            result = job["finder"]._from_local_sibling(src, folder, stem, parsed.number)
        else:
            runtime = int(getattr(meta, "runtime", 0) or 0)
            probed = probe_video_duration_sec(src) if src.is_file() else None
            expected_dur = probed or (runtime * 60 if runtime > 0 else None)
            kwargs = dict(
                parsed=parsed, out_dir=folder, stem=stem, source_video=src,
                expected_duration_sec=expected_dur, cid_provider=None, meta=meta,
            )
            if cancel_event is not None:
                kwargs["cancel_event"] = cancel_event
            try:
                result = job["finder"].find_and_prepare(**kwargs)
            except TypeError:
                kwargs.pop("cancel_event", None)
                result = job["finder"].find_and_prepare(**kwargs)
        if cancel_event is not None and cancel_event.is_set():
            return False
        if signature(plugin, src, parsed) != stamp:
            return False
        job["stamp"] = stamp
        if not result:
            job["result"] = None
            return False
        p = Path(result.local_path)
        if (p.resolve() != p or p.parent != folder or p.suffix.lower() not in SUB_EXTS
                or not p.is_file() or not 0 < p.stat().st_size <= 8 * 1024 * 1024):
            return False
        job.update(data=p.read_bytes(), result=replace(result, local_path=""))
        return True


def during_upload(plugin, src, parsed, meta, filename, prepared=None):
    """Start exactly one task for this local upload, including first-time downloads."""
    if prepared is not None:
        return prepared
    finder = getattr(plugin, "_sub_finder", None)
    cfg = plugin._config
    if not (plugin._enabled and finder and cfg.get("sub_enabled", True)
            and src.is_file() and src.resolve() == src and _upload_slots.acquire(False)):
        return None
    future = Future()
    cancel_event = threading.Event()
    future._cancel_event = cancel_event  # type: ignore[attr-defined]
    job = dict(src=src, config=cfg, finder=finder)
    def run():
        try:
            if prepare(plugin, job, parsed_copy, meta, stamp, Path(filename).stem, cancel_event=cancel_event) or "result" in job:
                future.set_result(job)
            else:
                future.set_result(None)
        except Exception as exc:
            logger.info(f"[JavOrganizer] 上传期间字幕准备失败，转入常规匹配 ({type(exc).__name__})")
            future.set_result(None)
        finally:
            _upload_slots.release()
    try:
        parsed_copy = copy(parsed)
        stamp = signature(plugin, src, parsed_copy)
        logger.info(f"[JavOrganizer] 上传同时准备本地字幕 {parsed.number}")
        threading.Thread(target=run, name="JavOrganizerUploadSub", daemon=True).start()
        return future
    except Exception:
        _upload_slots.release()
        return None


def cancel_prepared(prepared):
    """Signal a background during_upload subtitle task to skip expensive sync if upload aborted."""
    ev = getattr(prepared, "_cancel_event", None)
    if ev is not None:
        ev.set()


def collect(prepared):
    if not isinstance(prepared, Future):
        return prepared
    try:
        return prepared.result(timeout=600)
    except TimeoutError:
        return None


def consume(plugin, prepared, src, parsed, folder, stem):
    """A completed search with no match is distinct from a failed or stale search."""
    job = collect(prepared)
    if not job or not plugin._enabled or not plugin._config.get("sub_enabled", True):
        return False, None
    if job["result"] is None:
        try:
            valid = (src == job["src"] and job["config"] is plugin._config
                     and job["finder"] is plugin._sub_finder and job["stamp"] == signature(plugin, src, parsed))
            return valid, None
        except OSError:
            return False, None
    result = plugin._lookahead.materialize(plugin, job, src, parsed, folder, stem)
    return bool(result), result


class Lookahead:
    """Keep at most one result in RAM. Never store video, raw audio or signed playback URLs."""

    def __init__(self):
        self.lock = threading.Lock()
        self.job = None
        self.hits = 0

    def reset(self):
        with self.lock:
            self._discard()

    def _discard(self):
        if self.job and "timer" in self.job:
            self.job.pop("timer").cancel()
        self.job = None

    def _expire(self, event):
        with self.lock:
            if self.job and self.job["done"] is event:
                self._discard()

    def _current(self):
        if self.job and self.job["done"].is_set() and self.job["expires"] <= time.monotonic():
            self._discard()
        return self.job

    def status(self):
        with self.lock:
            job = self._current()
            return dict(state=("idle" if not job else "ready" if job["done"].is_set() else "running"),
                        hits=self.hits)

    def start(self, plugin, src):
        cfg = plugin._config
        if not (plugin._enabled and plugin._sub_finder and cfg.get("sub_enabled", True)
                and plugin._is_in_local_watch(str(src)) and src.is_file() and src.resolve() == src):
            return False
        parsed = parse_file(src)
        if not parsed or parsed.part_suffix or parsed.category == "domestic" or ".jo-ltx" in src.parts:
            return False
        parsed = plugin._enrich_parsed_from_mteam(parsed)
        with self.lock:
            job = self._current()
            if job and job["src"] == src:
                return True
            if job and not job["done"].is_set():
                return False
            if job:
                self._discard()
            if not _worker.acquire(False):
                return False
            job = dict(src=src, done=threading.Event(), expires=0, config=cfg, finder=plugin._sub_finder)
            self.job = job
            try:
                threading.Thread(target=self._prepare, args=(plugin, job, parsed),
                                 name="JavOrganizerSub", daemon=True).start()
            except Exception:
                self.job = None
                _worker.release()
                raise
        return True

    def _prepare(self, plugin, job, parsed):
        src = job["src"]
        ok = False
        try:
            if not owned_download(plugin, src, parsed.number):
                return
            stamp = signature(plugin, src, parsed)
            meta = plugin._scraper.scrape(parsed)
            if not meta or meta.source == "local" or meta.number != parsed.number:
                return
            if not plugin._enabled or job["config"] is not plugin._config or job is not self.job:
                return
            ok = prepare(plugin, job, parsed, meta, stamp, parsed.output_stem)
        except Exception as exc:
            logger.info(f"[JavOrganizer] 提前匹配未完成，整理时重新匹配 ({type(exc).__name__})")
        finally:
            with self.lock:
                job["done"].set()
                _worker.release()
                if self.job is job:
                    if ok:
                        job["expires"] = time.monotonic() + 1200
                        timer = threading.Timer(1200, self._expire, args=(job["done"],))
                        timer.daemon = True
                        job["timer"] = timer
                        timer.start()
                    else:
                        self._discard()

    def claim(self, plugin, src, parsed, following=None):
        """An unfinished prefetch must not postpone the start of a video upload."""
        def take_and_continue():
            job = self.take(plugin, src, parsed)
            if following and following != src:
                try:
                    self.start(plugin, following)
                except Exception as exc:
                    logger.info(f"[JavOrganizer] 暂不提前匹配 ({type(exc).__name__})")
            return job

        with self.lock:
            job = self._current()
            pending = job and job["src"] == src and not job["done"].is_set()
        if not pending:
            return take_and_continue()
        future = Future()
        def wait():
            try:
                future.set_result(take_and_continue())
            except Exception:
                future.set_result(None)
        try:
            threading.Thread(target=wait, name="JavOrganizerClaim", daemon=True).start()
        except RuntimeError:
            return take_and_continue()
        return future

    def take(self, plugin, src, parsed):
        with self.lock:
            job = self._current()
            if not job or job["src"] != src:
                return None
        # Never wait while holding either the 115 or post-processing lock.
        if not job["done"].wait(600):
            return None
        with self.lock:
            if self._current() is not job:
                return None
            self._discard()
        try:
            if (plugin._enabled and plugin._config is job["config"] and plugin._sub_finder is job["finder"]
                    and job["stamp"] == signature(plugin, src, parsed)
                    and owned_download(plugin, src, parsed.number)):
                return job
        except Exception:
            pass
        return None

    def materialize(self, plugin, job, src, parsed, folder, stem):
        try:
            if (job["config"] is not plugin._config or job["finder"] is not plugin._sub_finder
                    or src != job["src"] or signature(plugin, src, parsed) != job["stamp"]):
                return None
            result = job["result"]
            if result.ext.lower() not in SUB_EXTS or not result.language.isalnum():
                return None
            p = folder / f"{stem}.{result.language}{result.ext}"
            if p.parent != folder:
                return None
            p.write_bytes(job["data"])
            with self.lock:
                self.hits += 1
            logger.info(f"[JavOrganizer] 已复用提前匹配的字幕 {parsed.number}")
            return replace(result, local_path=str(p))
        except (OSError, ValueError, AttributeError):
            return None
