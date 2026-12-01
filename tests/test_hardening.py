import base64
import json
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import os
import threading
import unittest
from unittest.mock import patch

from academy.__main__ import Handler
from academy.providers import configurations


class AdmissionTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.panel_auth = b"Basic " + base64.b64encode(b"operator:fixture")
        thread = threading.Thread(target=self.server.serve_forever)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def status(self, method, path, headers=None):
        with_connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=2)
        try:
            with_connection.request(method, path, headers=headers or {})
            return with_connection.getresponse().status
        finally:
            with_connection.close()

    def test_api_admission(self):
        for method, path in [("GET", "/api/export"), ("POST", "/api/runs")]:
            with self.subTest(path=path):
                self.assertEqual(self.status(method, path), 401)
        self.assertEqual(self.status("GET", "/", {"Authorization": "Basic wrong"}), 401)
        self.assertEqual(self.status("GET", "/", {"Authorization": self.server.panel_auth}), 200)
        self.assertEqual(self.status("GET", "/health"), 200)

    def test_loopback_authority(self):
        self.server.panel_auth = None
        self.assertEqual(self.status("GET", "/"), 200)
        self.assertEqual(self.status("GET", "/", {"Host": "example.invalid"}), 403)

    def test_legacy_config_rejected(self):
        for config in ({"ACADEMY_API_KEY": "fixture"},
                       {"ACADEMY_PROVIDERS": '{"demo":{"url":"https://example.invalid","model":"test","key_env":"OLD"}}'}):
            with self.subTest(config=list(config)), patch.dict(os.environ, config, clear=True):
                with self.assertRaisesRegex(ValueError, "ключ"):
                    configurations()

    def test_shared_daily_ceiling(self):
        profile = dict(url="https://example.invalid", model="fixture", approved=True,
                       daily_usd_micro=100, input_usd_micro_per_million=1,
                       output_usd_micro_per_million=1)
        profiles = {"first": profile, "second": dict(profile, daily_usd_micro=200)}
        with patch.dict(os.environ, {"ACADEMY_PROVIDERS": json.dumps(profiles)}, clear=True):
            with self.assertRaisesRegex(ValueError, "денежный лимит"):
                configurations()
