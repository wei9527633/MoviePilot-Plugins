"""Offline regression tests for the browser worker's request boundary."""
import importlib.util
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
import unittest

PLUGIN = Path(__file__).parents[2] / 'plugins.v3' / 'customsitelogin'


def load(name):
    spec = importlib.util.spec_from_file_location(name, PLUGIN / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checkin = load('checkin')
worker = load('checkin_worker')
BASE = 'https://sehuatang.org/'
GET = BASE + 'misc.php?mod=captcha&scene=sign&action=get'
CHECK = BASE + 'misc.php?mod=captcha&scene=sign&action=check'
SIGN = BASE + 'plugin.php?id=dd_sign&ac=sign_v2'


class RequestTests(unittest.TestCase):
    def setUp(self):
        self.counts = dict.fromkeys(checkin.REQUEST_STEPS, 0)
        self.failure = {}
        self.options = dict(read_only=False, captcha_authorized=True, actions=self.counts,
                            server_failure=self.failure, start_day='2026-12-27', deadline=120,
                            current=datetime(2026, 12, 27, 8, tzinfo=worker.TZ), monotonic=10)

    def send(self, url, method='POST', **options):
        route = SimpleNamespace(request=SimpleNamespace(url=url, method=method),
                                continue_=lambda: True, abort=lambda: False)
        return worker.route_request(route, checkin, **(self.options | options))

    def test_new_dialog_uses_three_ordered_posts(self):
        for url, expected in zip((GET, CHECK, SIGN), [(1, 0, 0), (1, 1, 0), (1, 1, 1)]):
            self.assertTrue(self.send(url))
            self.assertEqual(tuple(self.counts.values()), expected)
        self.assertEqual(self.failure, {})

    def test_legacy_flow(self):
        self.assertTrue(self.send(GET.replace('scene=sign&', ''), 'GET'))
        self.assertTrue(self.send(CHECK.replace('scene=sign&', '')))
        self.assertTrue(self.send(SIGN, 'GET'))

    def test_duplicate_or_early_request_does_not_consume_next_step(self):
        self.assertFalse(self.send(SIGN))
        self.assertFalse(self.send(CHECK))
        for url in (GET, CHECK, SIGN):
            self.assertTrue(self.send(url))
            self.assertFalse(self.send(url))
        self.assertEqual(tuple(self.counts.values()), (1, 1, 1))

    def test_read_only_and_expired_windows_cannot_advance(self):
        for url in (GET, CHECK, SIGN):
            for override in (dict(read_only=True), dict(captcha_authorized=False),
                             dict(monotonic=120), dict(start_day='2026-12-26')):
                self.assertFalse(self.send(url, **override))
            self.assertTrue(self.send(url))

    def test_ordinary_reads_remain_available(self):
        for path in ('plugin.php?id=dd_sign', 'static/captcha/dialog.js?v=1',
                     'home.php?mod=spacecp&ac=credit&op=base'):
            self.assertTrue(self.send(BASE + path, 'GET', read_only=True))
            self.assertFalse(self.send(BASE + path))
        self.assertEqual(sum(self.counts.values()), 0)

    def test_unknown_writes_and_unrelated_hosts_stay_blocked(self):
        for url in (GET.replace('https:', 'http:'), GET.replace('org/', 'org.invalid/'),
                    GET.replace('org/', 'org:8080/'), GET.replace('misc', 'other'),
                    GET.replace('scene=sign', 'scene=login'), GET + '&action=check',
                    GET + '&ac=sign_v2', GET + '&scene=', BASE + 'forum.php?mod=post'):
            with self.subTest(url=url):
                self.assertFalse(self.send(url))
        self.assertFalse(self.send(GET, 'DELETE'))
        self.assertTrue(self.send(GET))
        self.assertFalse(self.send(CHECK.replace('sign', 'login')))
        self.assertTrue(self.send(CHECK))
        self.assertFalse(self.send(SIGN.replace('dd_sign', 'other')))
        self.assertFalse(self.send(SIGN + '&id=other'))
        self.assertTrue(self.send(SIGN))

    def test_quota_stops_remaining_requests(self):
        self.assertTrue(self.send(GET))
        response = SimpleNamespace(status=429, json=lambda: {'message': '今日验证码已达上限'})
        worker.observe_response(response, '获取验证码', self.failure)
        self.assertTrue(self.failure['stop'])
        self.assertFalse(self.send(CHECK))
        self.assertIn('配额', checkin.recognition_failure_reason({}, self.failure, self.counts))

    def test_errors_name_the_step_without_response_content(self):
        def invalid():
            raise ValueError('private detail')
        worker.observe_response(SimpleNamespace(status=503, json=invalid), '获取验证码', self.failure)
        self.assertEqual(self.failure['reason'], '获取验证码接口 HTTP 503')
        self.failure.clear()
        worker.observe_response(SimpleNamespace(status=200, json=invalid), '提交签到', self.failure)
        self.assertEqual(self.failure['reason'], '提交签到接口未返回有效 JSON')

    def test_missing_requests_do_not_report_recognition_failure(self):
        self.assertIn('未检测到验证码请求', checkin.recognition_failure_reason({}, {}, self.counts))
        self.send(GET)
        self.send(CHECK)
        self.assertIn('未检测到后续签到', checkin.recognition_failure_reason({}, {}, self.counts))


if __name__ == '__main__':
    unittest.main()
