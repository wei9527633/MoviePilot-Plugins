import importlib.util
import pathlib
import sys
import types
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo


ROOT = pathlib.Path(__file__).parents[2]
PACKAGE = 'customsitelogin_core_test'
requests = types.ModuleType('requests')
requests.Session = object
sys.modules.setdefault('requests', requests)
package = types.ModuleType(PACKAGE)
package.__path__ = [str(ROOT / 'plugins.v3' / 'customsitelogin')]
sys.modules[PACKAGE] = package


def adapter(name):
    module = types.ModuleType(PACKAGE + '.' + name)
    module.ORIGIN = 'https://example.test/'
    module.PATHS = ('one', 'two')
    module.DOMAINS = ('m.dian115.com', 'dian115.com')
    module.parse_page = lambda body: {
        'logged_in': True, 'uid': '42', 'total': 100, 'evil': 3}
    module.evaluate = lambda pages, ended: {'reward_confirmed': True}
    sys.modules[module.__name__] = module
    return module


adapter('chiphell')
sehuatang = adapter('sehuatang')
sehuatang.origin_for_cookies = lambda cookies: 'https://example.test/'
dian115 = adapter('dian115')
dian115.is_portal_token = lambda cookie: cookie.get('name') == 'portal_token' and bool(cookie.get('value'))
dian115.origin_matches_domain = lambda domain: str(domain or '').lstrip('.').lower() in ('m.dian115.com', 'dian115.com')
spec = importlib.util.spec_from_file_location(
    PACKAGE + '.core', ROOT / 'plugins.v3' / 'customsitelogin' / 'core.py')
core = importlib.util.module_from_spec(spec)
spec.loader.exec_module(core)


class Cookies:
    def set(self, *args, **kwargs):
        pass


class Response:
    status_code = 200
    content = b'ok'


class Session:
    def __init__(self):
        self.proxies = {}
        self.headers = {}
        self.cookies = Cookies()
        self.trust_env = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def get(self, *args, **kwargs):
        return Response()


class IdentityTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 11, 16, 12, tzinfo=ZoneInfo('Asia/Shanghai'))
        self.candidates = [{
            'label': 'MP 默认 CookieCloud 来源',
            'updated_at': self.now.isoformat(),
            'cookies': [{'name': 'auth', 'value': 'secret',
                         'domain': 'example.test', 'path': '/'}],
        }]

    def test_unpinned_cookiecloud_identity_is_learned_from_site(self):
        result = core.run_check(
            'chiphell', self.candidates, None, self.now,
            session_factory=Session)
        self.assertTrue(result['logged_in'])
        self.assertEqual(result['uid'], '42')

    def test_existing_pin_still_rejects_a_different_account(self):
        result = core.run_check(
            'chiphell', self.candidates, '99', self.now,
            session_factory=Session)
        self.assertFalse(result['logged_in'])
        self.assertEqual(result['attempts'][0]['status'], 'uid_mismatch')

    def test_dian_cookiecloud_domain_and_portal_token_are_recognized(self):
        snapshot = {'cookie_data': {'https://m.dian115.com': [
            {'name': 'portal_token', 'value': 'secret',
             'domain': '.m.dian115.com', 'path': '/'},
            {'name': 'unrelated', 'value': 'x',
             'domain': '.other.test', 'path': '/'},
        ]}}
        domains = ('m.dian115.com', 'dian115.com')
        cookies = core.snapshot_cookies(snapshot, self.now, domains)
        self.assertEqual([item['name'] for item in cookies], ['portal_token'])
        self.assertTrue(core.cookies_complete(cookies, domains))

    def test_startup_catchup_requires_every_identity_to_have_run(self):
        self.assertTrue(core.all_histories_ran_today([
            [{'day':'2026-11-17'}], [{'day':'2026-11-17'}]], '2026-11-17'))
        self.assertFalse(core.all_histories_ran_today([
            [{'day':'2026-11-17'}], [{'day':'2026-11-16'}]], '2026-11-17'))


if __name__ == '__main__':
    unittest.main()
