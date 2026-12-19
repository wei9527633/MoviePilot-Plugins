import importlib.util
import pathlib
import sys
import types
import unittest
from unittest.mock import MagicMock, patch


ROOT = pathlib.Path(__file__).parents[2]
PLUGIN_DIR = ROOT / 'plugins.v3' / 'customsitelogin'
PACKAGE = 'customsitelogin_reg_pkg'

if PACKAGE not in sys.modules:
    pkg = types.ModuleType(PACKAGE)
    pkg.__path__ = [str(PLUGIN_DIR)]
    sys.modules[PACKAGE] = pkg


def _load(name):
    full = f'{PACKAGE}.{name}'
    if full in sys.modules:
        return sys.modules[full]
    spec = importlib.util.spec_from_file_location(full, PLUGIN_DIR / f'{name}.py')
    mod = importlib.util.module_from_spec(spec)
    sys.modules[full] = mod
    spec.loader.exec_module(mod)
    return mod


accounts = _load('accounts')
sehuatang = _load('sehuatang')
dian115 = _load('dian115')
notification = _load('notification')


def _load_plugin_cls():
    """Load CustomSiteLogin class using real MoviePilot app if present, else stubbed app."""
    if 'app.plugins' in sys.modules:
        mod = _load('__init__')
        return mod.CustomSiteLogin

    class _DummyBase:
        def get_data(self, key):
            return None

        def save_data(self, key, val):
            return None

        def get_data_path(self):
            return pathlib.Path('/tmp')

    stubs = {}
    for mod_name in (
        'apscheduler', 'apscheduler.triggers', 'apscheduler.triggers.cron',
        'apscheduler.triggers.date', 'app', 'app.plugins', 'app.schemas',
        'app.schemas.types', 'app.sdk', 'app.sdk.services', 'app.log',
        'app.runtime', 'app.runtime.settings', 'app.foundation',
        'app.foundation.crypto', 'fastapi',
    ):
        if mod_name not in sys.modules:
            m = types.ModuleType(mod_name)
            stubs[mod_name] = m
    if 'app.plugins' in stubs:
        stubs['app.plugins']._PluginBase = _DummyBase
    if 'app.schemas.types' in stubs:
        stubs['app.schemas.types'].NotificationChannel = MagicMock()
        stubs['app.schemas.types'].NotificationType = MagicMock()
    if 'app.sdk.services' in stubs:
        stubs['app.sdk.services'].NotificationHelper = MagicMock()
    if 'app.log' in stubs:
        stubs['app.log'].logger = MagicMock()
    if 'app.runtime.settings' in stubs:
        stubs['app.runtime.settings'].get_runtime_setting = MagicMock(return_value='')
    if 'app.foundation.crypto' in stubs:
        stubs['app.foundation.crypto'].CryptoJsUtils = MagicMock()
        stubs['app.foundation.crypto'].HashUtils = MagicMock()
    if 'apscheduler.triggers.cron' in stubs:
        stubs['apscheduler.triggers.cron'].CronTrigger = MagicMock()
    if 'apscheduler.triggers.date' in stubs:
        stubs['app_date'] = stubs['apscheduler.triggers.date']
        stubs['apscheduler.triggers.date'].DateTrigger = MagicMock()
    if 'fastapi' in stubs:
        stubs['fastapi'].Body = MagicMock()

    with patch.dict(sys.modules, stubs):
        mod = _load('__init__')
        return mod.CustomSiteLogin


class CustomSiteLoginRegressionTests(unittest.TestCase):
    def test_sehuatang_cookie_domain_matches_origin(self):
        # 1. Manual cookies parsed for sehuatang bind to .sehuatang.org -> must return https://sehuatang.org/
        cookies_org = accounts.parse_site_cookie('abcd_auth=tok1; abcd_saltkey=s1', 'sehuatang')
        self.assertEqual(sehuatang.origin_for_cookies(cookies_org), 'https://sehuatang.org/')

        # 2. Cookies explicitly on .sehuatang.net -> must return https://sehuatang.net/
        cookies_net = [
            {'name': 'abcd_auth', 'value': 'tok2', 'domain': '.sehuatang.net'},
            {'name': 'abcd_saltkey', 'value': 's2', 'domain': '.sehuatang.net'},
        ]
        self.assertEqual(sehuatang.origin_for_cookies(cookies_net), 'https://sehuatang.net/')

        # 3. Incomplete or unrelated cookies -> fallback to sehuatang.ORIGIN
        self.assertEqual(
            sehuatang.origin_for_cookies([{'name': 'foo', 'value': 'bar', 'domain': '.example.com'}]),
            sehuatang.ORIGIN,
        )

    def test_run_site_sehuatang_routes_to_multi_account_runner(self):
        cls = _load_plugin_cls()
        plugin = cls.__new__(cls)
        plugin.run_sehuatang_accounts = MagicMock(return_value={'success': True, 'data': []})

        res1 = plugin.run_site('sehuatang', verify_only=False, notify=True)
        self.assertTrue(res1['success'])
        plugin.run_sehuatang_accounts.assert_called_once_with(notify_batch=True)

        plugin.run_sehuatang_accounts.reset_mock()
        plugin.run_site('sehuatang', verify_only=False, notify=False)
        plugin.run_sehuatang_accounts.assert_called_once_with(notify_batch=False)

    def test_dian115_extra_accounts_init_and_fallback_no_attribute_error(self):
        cls = _load_plugin_cls()
        plugin = cls.__new__(cls)
        plugin._load_dian_extra_accounts = MagicMock(return_value=[])
        # Even without init_plugin setting _dian_extra_accounts_raw, must not raise AttributeError
        res = plugin._run_dian115_extra_accounts(lambda: False)
        self.assertEqual(res, [])
        plugin._load_dian_extra_accounts.assert_called_once_with('')

    def test_batch_summary_cards_formatting(self):
        # Sehuatang batch summary
        b1 = notification.format_sehuatang_block('deaksuyk', {
            'logged_in': True, 'money': 123, 'money_change': 2,
            'checkin_confirmed': True, 'checkin_reward_confirmed': True, 'checkin_reward_amount': 2,
        })
        b2 = notification.format_sehuatang_block('todksehy', {'logged_in': False})
        title_s, body_s = notification.format_sehuatang_summary('2026-12-18', [b1, b2], '2026-12-18 10:15:00')
        self.assertIn('色花堂签到汇总', title_s)
        self.assertIn('2026-12-18', title_s)
        self.assertIn('deaksuyk', body_s)
        self.assertIn('todksehy', body_s)
        self.assertIn('未登录 / 核验失败', body_s)
        self.assertIn('━━━━━━━━━━━━━━━━━━━━━━', body_s)

        # Dian115 batch summary
        d1 = notification.format_dian115_block('13980', {
            'logged_in': True, 'signin_confirmed': True, 'wheel_used': 20, 'wheel_limit': 20,
            'points': 1400, 'reward_confirmed': True,
        }, label='主账号')
        d2 = notification.format_dian115_block('99999', {
            'logged_in': True, 'signin_confirmed': True, 'wheel_used': 12, 'wheel_limit': 20,
            'points': 500, 'dian_error': 'WheelRateLimited',
        }, label='小号')
        title_d, body_d = notification.format_dian115_batch_summary('2026-12-18', [d1, d2], '2026-12-18 09:26:00')
        self.assertIn('颠影签到汇总', title_d)
        self.assertIn('2026-12-18', title_d)
        self.assertIn('主账号', body_d)
        self.assertIn('小号', body_d)
        self.assertIn('WheelRateLimited', body_d)

    def test_dian115_429_rate_limit_backoff(self):
        # Visit backoff: 429 stepped 35 / 65 / 90 and respects retry_after up to 120
        self.assertEqual(dian115.compute_visit_backoff(1, [{'http': 429, 'code': 'rate_limited'}]), 35)
        self.assertEqual(dian115.compute_visit_backoff(2, [{'http': 429, 'code': 'rate_limited'}]), 65)
        self.assertEqual(dian115.compute_visit_backoff(3, [{'http': 429, 'code': 'rate_limited'}]), 90)
        self.assertEqual(dian115.compute_visit_backoff(1, [{'http': 429, 'retry_after': '80'}]), 80)
        self.assertEqual(dian115.compute_visit_backoff(2, [{'http': 429, 'retry_after': '999'}]), 120)
        # Non-429 fallback
        self.assertEqual(dian115.compute_visit_backoff(1, [{'http': 500}]), 15)
        self.assertEqual(dian115.compute_visit_backoff(2, [{'http': 500}]), 30)

        # Wheel 429 backoff: stepped 65 / 90 / 120 and respects server retry_after
        self.assertEqual(dian115.compute_wheel_429_backoff(1), 65)
        self.assertEqual(dian115.compute_wheel_429_backoff(2), 90)
        self.assertEqual(dian115.compute_wheel_429_backoff(3), 120)
        self.assertEqual(dian115.compute_wheel_429_backoff(1, reply_retry_after='95'), 95)
        self.assertEqual(dian115.compute_wheel_429_backoff(1, header_retry_after='110'), 110)


if __name__ == '__main__':
    unittest.main()
