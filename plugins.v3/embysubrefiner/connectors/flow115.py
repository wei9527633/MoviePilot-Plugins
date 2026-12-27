"""Process-wide 115 pacing for the one-shot connectors. State contains timestamps only."""

import contextlib
import fcntl
import json
import math
import os
import re
import time
from email.utils import parsedate_to_datetime
from pathlib import Path


class Paused(Exception):
    def __init__(self, until):
        self.until = until
        super().__init__(
            "115 访问受限，已暂停至 "
            + time.strftime("%m-%d %H:%M", time.localtime(until))
        )


class LoginExpired(Exception):
    pass


def risk(text):
    return bool(
        re.search(
            r"(?<!\d)(403|429)(?!\d)|access ?denied|风控|冷却|限流|too many|rate limit|bucket policy",
            str(text),
            re.I,
        )
    )


def retry_seconds(response):
    value = getattr(response, "headers", {}).get("Retry-After", "")
    if str(value).isdigit():
        return int(value)
    try:
        return max(0, parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return 0


class Gate:
    def __init__(self, root, options):
        self.root = Path(root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.root / "flow115.json"
        self.delay = max(1, min(30, int(options.get("delay", 1))))
        self.cooldown = max(600, 60 * int(options.get("cooldown", 30) or 30))

    @contextlib.contextmanager
    def lock(self, name):
        with (self.root / ("flow115-" + name + ".lock")).open("a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    def state(self):
        try:
            return json.loads(self.path.read_text())
        except FileNotFoundError:
            return {}

    def save(self, state):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(state))
        os.replace(temp, self.path)

    def check(self):
        until = self.state().get("until", 0)
        if time.time() < until:
            raise Paused(until)

    def trip(self, response=None):
        with self.lock("state"):
            state = self.state()
            until = max(
                state.get("until", 0),
                time.time() + max(self.cooldown, math.ceil(retry_seconds(response))),
            )
            state["until"] = until
            self.save(state)
        raise Paused(until)

    def http(self, response):
        if response.status_code in (403, 429):
            self.trip(response)

    def wait(self, upload=False):
        # Do not hold the state lock during a sleep or a network call.
        while True:
            with self.lock("state"):
                state = self.state()
                now = time.time()
                if state.get("until", 0) > now:
                    raise Paused(state["until"])
                due = state.get("next", 0)
                if upload:
                    due = max(due, state.get("upload", 0) + self.delay)
                if due <= now:
                    state["next"] = now + 0.30
                    if upload:
                        state["upload"] = now
                    self.save(state)
                    return
            time.sleep(min(due - now, 1))


def causes(exc):
    # SDK upload errors carry private request data. Inspect causes in memory only.
    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        yield exc
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)


def upload_failure(exc):
    """Return only safe diagnostic labels and whether a connection retry is safe."""
    chain = list(causes(exc))
    for error in chain:
        status = getattr(getattr(error, "response", None), "status_code", None)
        if isinstance(status, int) and 400 <= status <= 599:
            return f"HTTP {status}", False
    for error in chain:
        if isinstance(
            error, (ConnectionRefusedError, ConnectionResetError, TimeoutError)
        ) or type(error).__name__ in (
            "ConnectTimeout",
            "ReadTimeout",
            "WriteTimeout",
            "ConnectError",
            "ReadError",
            "WriteError",
            "RemoteProtocolError",
            "ConnectionError",
        ):
            return type(error).__name__, True
    return type(chain[-1]).__name__, False


class Controlled:
    def __init__(self, client, gate):
        self.client = client
        self.gate = gate

    def __getattr__(self, name):
        method = getattr(self.client, name)

        def call(*args, **kwargs):
            self.gate.wait(upload=name == "upload_file")
            try:
                result = method(*args, **kwargs)
            except Exception as exc:
                expired = False
                for cause in causes(exc):
                    response = getattr(cause, "response", None)
                    if getattr(response, "status_code", None) in (403, 429) or (
                        type(cause).__name__ != "MultipartUploadAbort" and risk(cause)
                    ):
                        self.gate.trip(response)
                    if type(cause).__name__ in (
                        "P115AuthenticationError",
                        "P115AccessTokenError",
                    ):
                        expired = True
                if expired:
                    raise LoginExpired() from None
                raise
            if name == "upload_file" and not result:
                self.gate.trip()
            if isinstance(result, dict):
                code = str(result.get("errno") or result.get("code") or 0)
                message = " ".join(
                    str(result.get(k, "")) for k in ("error", "message", "msg")
                )
                if code in (
                    "99",
                    "40101032",
                    "40140123",
                    "40140124",
                    "40140125",
                    "40140126",
                ):
                    raise LoginExpired()
                if code in ("403", "429") or risk(message):
                    self.gate.trip()
                if name == "upload_file" and result.get("state") in (False, 0, "0"):
                    raise ValueError("115 上传未确认")
            return result

        return call
