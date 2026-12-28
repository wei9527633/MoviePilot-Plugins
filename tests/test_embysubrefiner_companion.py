"""First-run tests use temporary configuration, without a LAN or package index."""

import importlib.util
from pathlib import Path
import json
import tempfile
import unittest
from unittest.mock import patch, Mock
import stat
import urllib3

SRC = Path(__file__).resolve().parents[1] / "plugins.v3/embysubrefiner/companion.py"
SPEC = importlib.util.spec_from_file_location("sf_setup", SRC)
c = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(c)
CODE = "|".join(["SF2", "10.0.0.1", "18081", "a" * 64, "b" * 64])


class FirstRunTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def test_only_private_ipv4(self):
        for host in (
            "::1",
            "127.0.0.1",
            "localhost",
            "224.0.0.1",
            "172.32.0.1",
            "example.org",
            "169.254.1.1",
        ):
            with self.assertRaises(c.SetupError):
                c.parse_ticket(CODE.replace("10.0.0.1", host))

    def test_invalid_codes_do_not_connect(self):
        with patch.object(c, "send") as send:
            for code in (
                CODE[:-1],
                CODE.replace("18081", "8081"),
                CODE + "|",
                CODE.replace("a", "z"),
                "",
            ):
                with self.assertRaises(c.SetupError):
                    c.pair(self.root, code)
            send.assert_not_called()

    def test_pairing_keeps_legacy_key(self):
        c.secret(self.root, "worker.key", "legacy")
        h = Mock(status_code=200)
        h.json.return_value = dict(protocol=2, asr_modes=["studio_moss", "whisper"])
        reply = Mock(status_code=200)
        reply.json.return_value = dict(protocol=2, key="c" * 64)
        with patch.object(c, "send", side_effect=[h, reply, h, Mock(status_code=403)]):
            url = c.pair(self.root, CODE)
            with self.assertRaises(c.SetupError):
                c.pair(self.root, CODE)
        self.assertEqual(url, "https://10.0.0.1:18081")
        target = self.root / "private/mac.json"
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(json.loads(target.read_text())["key"], "c" * 64)
        self.assertNotIn("b" * 64, target.read_text())
        self.assertEqual((self.root / "private/worker.key").read_text(), "legacy")

    def test_pinning_and_no_redirect(self):
        cfg, _ = c.parse_ticket(CODE)
        with patch.object(urllib3, "HTTPSConnectionPool") as pool:
            req = pool.return_value.__enter__.return_value.request
            req.side_effect = urllib3.exceptions.SSLError()
            with self.assertRaises(c.SetupError):
                c.send(cfg, "health")
            self.assertEqual(pool.call_args.kwargs["assert_fingerprint"], cfg["pin"])
            self.assertFalse(req.call_args.kwargs["redirect"])
            self.assertFalse(req.call_args.kwargs["retries"])

    def test_healthy_runtime_not_reinstalled(self):
        with (
            patch.object(c, "usable", return_value=True),
            patch.object(c, "run") as run,
        ):
            self.assertEqual(c.prepare(self.root, True), "ready")
            run.assert_not_called()

    def test_bad_install_preserves_previous_runtime(self):
        existing = self.root / "runtime"
        existing.mkdir()
        (existing / "keep").touch()
        with (
            patch.object(c, "usable", return_value=False),
            patch.object(c.shutil, "which", return_value="uv"),
            patch.object(c, "run", side_effect=[True, False]),
        ):
            self.assertEqual(c.prepare(self.root, True), "failed")
        self.assertTrue((existing / "keep").exists())
