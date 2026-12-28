"""First-run setup for the private MoviePilot runtime and the Mac helper."""

import contextlib
import fcntl
import ipaddress
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

import requests
import urllib3

PACKAGES = (
    "p115client==0.0.9.8.6",
    "p115oss==0.1.2",
    "requests==2.34.2",
    "pillow==13.0.0",
    "python-concurrenttools==0.2.2",
    "python-download==0.0.4.1",
)
PROBE = "from p115client import P115Client,P115OpenClient,normalize_attr;import p115oss,PIL.Image,requests"
NETWORKS = tuple(
    map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))
)
HEX = re.compile("[0-9a-f]{64}")
_guard = threading.Lock()
_state = {}


class SetupError(Exception):
    pass


def secret(root, name, value):
    folder = root / "private"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder)
    try:
        with os.fdopen(fd, "w") as out:
            out.write(value)
        os.replace(tmp, folder / name)
    finally:
        Path(tmp).unlink(missing_ok=True)


def parse_ticket(value):
    parts = value.strip().split("|")
    try:
        if len(parts) == 5:
            version, host, port, pin, ticket = parts
            address = ipaddress.IPv4Address(host)
            if (
                version == "SF2"
                and port == "18081"
                and any(address in net for net in NETWORKS)
                and HEX.fullmatch(pin)
                and HEX.fullmatch(ticket)
            ):
                return dict(url=f"https://{address}:{port}", pin=pin), ticket
    except ValueError:
        pass
    raise SetupError("请从 Mac 引擎重新复制完整的配对码。")


def send(config, path, method="GET", headers=None, data=None, json=None):
    # The code transferred out of band pins the self-signed server before any HTTP bytes are sent.
    url = urlsplit(config["url"])
    pin = config["pin"]
    if url.scheme != "https" or not HEX.fullmatch(pin):
        raise SetupError("请重新配对 Mac。")
    headers = dict(headers or {})
    if path not in ("pair", "health"):
        headers["Authorization"] = "Bearer " + config["key"]
    try:
        with urllib3.HTTPSConnectionPool(
            url.hostname,
            url.port,
            assert_fingerprint=pin,
            cert_reqs="CERT_NONE",
            timeout=urllib3.Timeout(connect=4, read=45),
            retries=False,
        ) as pool:
            r = pool.request(
                method,
                "/" + path,
                body=data,
                json=json,
                headers=headers,
                redirect=False,
                retries=False,
            )
            result = requests.Response()
            result.status_code = r.status
            result._content = r.data
            return result
    except urllib3.exceptions.SSLError:
        raise SetupError("Mac 证书不匹配，请确认设备并重新配对。") from None
    except (OSError, urllib3.exceptions.HTTPError):
        raise requests.ConnectionError("Mac 未连接") from None


def pair(root, value):
    cfg, ticket = parse_ticket(value)
    health = send(cfg, "health")
    if (
        health.status_code != 200
        or health.json().get("protocol") != 2
        or not {"studio_moss", "whisper"}.issubset(health.json().get("asr_modes", []))
    ):
        raise SetupError("请打开配套的 Mac 精翻字幕引擎并等待就绪。")
    reply = send(cfg, "pair", "POST", data=ticket.encode())
    if (
        reply.status_code != 200
        or reply.json().get("protocol") != 2
        or not HEX.fullmatch(reply.json().get("key", ""))
    ):
        raise SetupError("配对码已失效，请在 Mac 上重新复制。")
    cfg["key"] = reply.json()["key"]
    secret(root, "mac.json", json.dumps(cfg))
    return cfg["url"]


def run(args, timeout):
    return (
        subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=timeout,
        ).returncode
        == 0
    )


def usable(folder):
    py = folder / "bin/python"
    try:
        return py.is_file() and run([py, "-IBW", "ignore", "-c", PROBE], 30)
    except (OSError, subprocess.TimeoutExpired):
        return False


def prepare(root, install):
    runtime = root / "runtime"
    with (root / "setup.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if usable(runtime):
            return "ready"
        if not install:
            return "missing"
        uv = shutil.which("uv")
        if not uv:
            return "no_uv"
        with tempfile.TemporaryDirectory(dir=root) as temp:
            folder = Path(temp) / "runtime"
            if not run(
                [
                    uv,
                    "venv",
                    "--python",
                    sys.executable,
                    "--no-python-downloads",
                    folder,
                ],
                60,
            ):
                return "failed"
            if not run(
                [uv, "pip", "install", "--python", folder / "bin/python", *PACKAGES],
                600,
            ) or not usable(folder):
                return "failed"
            backup = root / ("runtime.previous-" + secrets.token_hex(6))
            if runtime.exists():
                runtime.rename(backup)
            try:
                folder.rename(runtime)
                if not usable(runtime):
                    runtime.rename(folder)
                    raise RuntimeError()
            except Exception:
                if backup.exists():
                    backup.rename(runtime)
                raise
            return "ready"


def status(root, install=False):
    def work():
        result = "failed"
        with contextlib.suppress(Exception):
            result = prepare(root, install)
        with _guard:
            _state[root] = result

    with _guard:
        if root not in _state or (install and _state[root] != "working"):
            _state[root] = "working"
            threading.Thread(target=work, daemon=True).start()
        state = _state[root]
    url = ""
    with contextlib.suppress(Exception):
        url = json.loads((root / "private/mac.json").read_text())["url"]
    return dict(
        runtime=state,
        paired=url,
        hook=(root / "private/onestrm.url").is_file(),
        ffmpeg=bool(shutil.which("ffmpeg") and shutil.which("ffprobe")),
    )
