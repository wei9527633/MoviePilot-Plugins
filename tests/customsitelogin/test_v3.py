"""End-to-end account policy tests using a memory store and offline workers."""
import json
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from test_regressions import _load_plugin_cls


Plugin = _load_plugin_cls()
ns = Plugin.get_service.__globals__
retry, checkin, core, daily, review, dian, ui = (
    ns[name] for name in ('retry', 'checkin', 'core', 'daily', 'review', 'dian115', 'ui'))
NOW = datetime(2026, 12, 27, 10, 0, tzinfo=retry.TZ)
TODAY = NOW.date().isoformat()
ACCOUNT = dict(id='one', name='甲', expected_uid='111', enabled=True)
LOGIN = dict(day=TODAY, checked_at=NOW.isoformat(), uid='111', logged_in=True,
             reward_confirmed=True, reward_amount=1, source_label='local', money=100)
SIGNED = dict(day=TODAY, uid='111', checkin_confirmed=True, checkin_site_state='signed',
              checkin_status='confirmed', checkin_reward_confirmed=True, checkin_reward_amount=2)
KEY = 'sehuatang_account_one_retry_v1'


class EvidenceTests(unittest.TestCase):
    def evaluate(self, **after):
        before = dict(authenticated=True, uid='111', days=5, reward_total=10, state='unsigned')
        return checkin.summarise(before=before, after=dict(before, **after), money_before=100,
                                 money_after=107, now=NOW, source='fixture')

    def test_balance_alone_never_confirms(self):
        for state in ('unsigned', 'unknown'):
            self.assertFalse(self.evaluate(state=state)['checkin_confirmed'])

    def test_reward_from_site_not_balance(self):
        row = self.evaluate(state='signed', days=6, reward_total=12)
        self.assertTrue(row['checkin_confirmed'])
        self.assertEqual(row['checkin_reward_amount'], 2)
        self.assertEqual(row['checkin_money_change'], 7)

    def test_missing_evidence_and_account_switch(self):
        self.assertFalse(self.evaluate(state='signed', uid='222')['checkin_confirmed'])
        self.assertFalse(self.evaluate(state='signed')['checkin_reward_confirmed'])
        self.assertTrue(self.evaluate(state='signed')['checkin_confirmed'])

    def test_daily_dedup_and_gaps(self):
        good = dict(LOGIN, **SIGNED)
        stats = daily.statistics([good, good, dict(good, day='2026-12-26'), dict(good, uid='222'),
                                  dict(good, day='2026-11-30'), dict(good, day='2026-12-24'),
                                  dict(day='2026-12-23', logged_in=False)], 'sehuatang','111',NOW.date())
        self.assertEqual((stats['wins'], stats['observed'], stats['earned'], stats['streak']), (3,4,9,2))

    def test_cleanup_never_follows_links_or_removes_unrelated_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old = root/'sehuatang-20261101-100000-balance.png'
            old.touch()
            keep = [root/'other.png', root/'sehuatang-20261227-000000-000001-balance.png']
            for p in keep:
                p.touch()
            link = root/'sehuatang-20261102-100000-balance.png'
            link.symlink_to(keep[0])
            self.assertEqual(daily.clean_proofs(NOW, 0, root), 0)
            self.assertEqual(daily.clean_proofs(NOW, 30, root), 1)
            self.assertEqual(set(root.iterdir()), set(keep + [link]))

    def test_dian_no_cookie_pauses_and_probe_is_nonmutating(self):
        waiting = dict(day=TODAY, uid='111', attempts=2, status='waiting')
        self.assertEqual(dian.update_retry_state(waiting, {'read_only': True}, NOW, '111'), waiting)
        state = dian.update_retry_state(waiting, {'dian_error': 'NoCookieCloudSession'}, NOW, '111')
        self.assertEqual(state['status'], 'credentials')
        self.assertIsNone(state['next_retry_at'])


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        p = self.plugin = Plugin.__new__(Plugin)
        self.store = {}
        p.save_data = self.store.__setitem__
        p.get_data = self.store.get
        p._enabled = p._checkin_enabled = p._evening = p._daily_summary = True
        p._generation, p._notify, p._keep_days = 1, False, 30
        p._proxies = {'sehuatang': False, 'dian115': False}
        p._sites, p._uids = ['sehuatang'], {}
        p._sehuatang_accounts, p._dian_extra_accounts = [ACCOUNT], []
        p._now = lambda: NOW
        p._find_sehuatang_account = lambda aid: (ACCOUNT, [])
        p._load_site_candidates = lambda *args: ([dict(label='local')], [])
        p._source_modes = {'dian115':'mp'}
        p._dian_wheel, p._dian_signin_mode = False, 'normal'
        p._crons = {'sehuatang':'43 21 * * *'}
        p._send_checkin_chat = Mock(return_value=True)
        p.source_health = lambda: []
        self.login = self.enter_patch(core, 'run_check', lambda *a, **kw: dict(LOGIN))
        self.worker = self.enter_patch(checkin, 'run_worker', lambda *a, **kw: dict(SIGNED))

    def enter_patch(self, obj, name, side_effect):
        ctx = patch.object(obj, name, side_effect=side_effect)
        self.addCleanup(ctx.stop)
        return ctx.start()

    def run_account(self, **opts):
        return self.plugin._run_sehuatang_account('one', submit_checkin=True, **opts)

    def test_no_account_no_recursion(self):
        for value in [[], [dict(ACCOUNT, legacy=True)]]:
            self.plugin._sehuatang_accounts = value
            self.assertTrue(self.plugin.run_site('sehuatang')['data']['skipped'])

    def test_direct_account_success_ends_retries(self):
        self.assertTrue(self.run_account()['success'])
        self.assertIsNone(self.worker.call_args.args[2])
        self.assertEqual(self.store[KEY]['status'], 'done')
        self.assertTrue(self.run_account(manual=True)['data']['skipped'])
        self.worker.assert_called_once()

    def test_first_login_failure_backoff(self):
        for status, lo, hi in [('HTTP_503',30,60),('ReadTimeout',5,15)]:
            self.store.clear()
            self.login.side_effect = lambda *a, **kw: dict(day=TODAY, logged_in=False, attempts=[{'status':status}])
            self.run_account()
            state = self.store[KEY]
            delay = (retry.stamp(state['next_retry_at']) - NOW).total_seconds()/60
            self.assertTrue(lo <= delay <= hi)
            self.assertEqual(state['attempts'], 1)
            self.assertEqual(self.plugin.retry_sehuatang()['data']['one']['data']['reason'], 'cooldown')
        self.worker.assert_not_called()

    def test_stale_check_uses_read_only(self):
        self.store[KEY] = retry.reserve({}, NOW-timedelta(minutes=12), '111')
        self.plugin.retry_sehuatang()
        self.assertTrue(self.worker.call_args.kwargs['read_only'])
        self.assertEqual(self.store[KEY]['status'], 'done')
        self.assertEqual(self.store[KEY]['attempts'], 1)

    def test_pending_submission_verified_before_retry(self):
        self.worker.side_effect = [dict(day=TODAY, uid='111', checkin_status='failed', checkin_sign_requests=1),
                                   dict(SIGNED)]
        self.run_account()
        self.assertEqual(self.store[KEY]['failure_kind'], 'verify')
        self.plugin._now = lambda: NOW + timedelta(minutes=16)
        self.plugin.retry_sehuatang()
        self.assertTrue(self.worker.call_args.kwargs['read_only'])
        self.assertEqual(self.store[KEY]['attempts'], 1)

    def test_manual_budget_separate_but_quota_wins(self):
        self.store[KEY] = dict(day=TODAY, uid='111', attempts=5, status='exhausted', failure_kind='retry')
        self.run_account(manual=True)
        self.assertTrue(self.worker.call_args.kwargs['retry_permit']['manual'])
        self.assertEqual(self.store[KEY]['attempts'], 5)
        self.store.clear()
        self.store[KEY] = dict(day=TODAY, uid='111', attempts=2, status='blocked', failure_kind='quota')
        self.assertTrue(self.run_account(manual=True)['data']['skipped'])
        self.worker.assert_called_once()

    def test_read_only_unsigned_keeps_retry_budget(self):
        self.worker.side_effect = lambda *a, **kw: dict(day=TODAY, uid='111', checkin_site_state='unsigned')
        review.run_one(self.plugin, 'sehuatang', 'one', verify=True)
        self.assertTrue(self.worker.call_args.kwargs['read_only'])
        self.assertNotIn(KEY, self.store)
        self.plugin._send_checkin_chat.assert_not_called()

    def test_evening_probes_before_running_and_sends_once(self):
        self.plugin._notify = True
        self.worker.side_effect = [dict(day=TODAY, uid='111', checkin_site_state='unsigned'), dict(SIGNED)]
        self.plugin._evening_review()
        self.plugin._evening_review()
        self.assertEqual([call.kwargs['read_only'] for call in self.worker.call_args_list], [True,False])
        self.plugin._send_checkin_chat.assert_called_once()

    def test_evening_skips_already_signed(self):
        self.store['sehuatang_account_one_checkin_success_v1'] = dict(LOGIN, **SIGNED)
        self.plugin._evening_review()
        self.login.assert_not_called()

    def test_alert_once_then_recovery(self):
        self.plugin._notify = True
        for row in [dict(LOGIN), dict(LOGIN), dict(LOGIN, **SIGNED), dict(LOGIN, **SIGNED)]:
            self.plugin._notify_sehuatang_batch([ACCOUNT], {'one': {'data': row}})
        self.assertEqual(self.plugin._send_checkin_chat.call_count, 2)
        self.assertIn('已恢复', self.plugin._send_checkin_chat.call_args.args[1])

    def test_calendar_and_account_targeting(self):
        self.run_account()
        self.store['view_v1'] = dict(site_id='sehuatang',account_id='one',section='daily')
        raw = json.dumps(ui.page(self.plugin),ensure_ascii=False)
        for label in ['本月成功率','连续签到','+3 金钱','手动补签','只读核验','最近成功']:
            self.assertIn(label,raw)
        self.assertEqual(raw.count('run_account'), 1)
        self.assertFalse(review.run_one(self.plugin,'sehuatang','unknown')['success'])

    def test_verify_dian_does_not_mutate_main_or_run_extra(self):
        p = self.plugin
        p._sites.append('dian115')
        p._uids['dian115'] = '111'
        p._source_specs = lambda site: ('111', [])
        p._load_site_candidates = lambda *args: ([dict(label='local', cookies=[
            dict(name='portal_token', value='test', domain='m.dian115.com', path='/')])], [])
        p._run_dian115_extra_accounts = Mock()
        with patch.object(dian, 'run_worker',return_value=dict(LOGIN, read_only=True)):
            self.assertTrue(review.run_one(p,'dian115','', verify=True)['success'])
        self.assertEqual(self.store,{})
        p._run_dian115_extra_accounts.assert_not_called()

    def test_changed_page_pauses_automatic_requests(self):
        self.worker.side_effect = lambda *a, **kw: dict(day=TODAY, uid='111', checkin_status='failed',
                                                          checkin_failure_reason='未检测到验证码请求')
        self.run_account()
        self.assertEqual(self.store[KEY]['failure_kind'], 'interface')
        self.assertEqual(self.store[KEY]['status'], 'blocked')
        self.plugin.retry_sehuatang()
        self.worker.assert_called_once()

    def test_interrupted_unsigned_is_released(self):
        self.store[KEY] = retry.reserve({}, NOW - timedelta(minutes=20), '111')
        self.worker.side_effect = lambda *a, **kw: dict(day=TODAY, uid='111', checkin_site_state='unsigned')
        self.plugin.retry_sehuatang()
        self.assertEqual(self.store[KEY]['status'], 'waiting')
        self.assertFalse(self.store[KEY]['in_progress'])
        self.assertIsNotNone(self.store[KEY]['next_retry_at'])

    def test_evening_no_submission_on_uncertain_identity(self):
        self.worker.side_effect = lambda *a, **kw: dict(day=TODAY, uid='222', checkin_confirmed=True)
        self.plugin._evening_review()
        self.worker.assert_called_once()
        self.assertTrue(self.worker.call_args.kwargs['read_only'])
        self.assertNotIn('sehuatang_account_one_checkin_success_v1', self.store)

    def test_summary_can_run_without_any_site_request(self):
        self.plugin._notify = True
        self.plugin._evening = False
        self.plugin._evening_review()
        self.plugin._send_checkin_chat.assert_called_once()
        self.login.assert_not_called()

    def test_credential_refresh_waits_for_new_valid_cookie(self):
        p = self.plugin
        p._sites = ['dian115']
        p._uids = {'dian115': '111'}
        self.store['dian115_retry_v1'] = dict(day=TODAY, uid='111', status='credentials', attempts=1)
        p._source_specs = Mock(return_value=('111', []))
        p._load_site_candidates = Mock(side_effect=[([], []), ([{'label':'new'}], [])])
        p._run_dian115 = Mock(return_value={'success':True})
        with tempfile.TemporaryDirectory() as tmp:
            config = {'COOKIE_PATH': tmp, 'COOKIECLOUD_ENABLE_LOCAL': True, 'COOKIECLOUD_KEY':'demo1'}
            path = Path(tmp)/'demo1.json'
            path.touch()
            with patch.dict(ns, get_runtime_setting=config.get):
                p.retry_dian115()
                p.retry_dian115()
                p._run_dian115.assert_not_called()
                import os
                os.utime(path, (100,100))
                p.retry_dian115()
                p._run_dian115.assert_called_once_with(account_id='')

    def test_extra_dian_check_never_touches_main(self):
        p = self.plugin
        p._sites = ['dian115']
        p._dian_extra_accounts = [dict(id='uid_222',uid='222',label='乙')]
        p._run_dian115_extra_accounts = Mock(return_value=[{'result':dict(LOGIN,uid='222')}])
        p._source_specs = Mock(side_effect=AssertionError)
        self.assertTrue(review.run_one(p, 'dian115','uid_222',verify=True)['success'])
        p._source_specs.assert_not_called()
        self.assertEqual(p._run_dian115_extra_accounts.call_args.args[1:], (True,'uid_222'))

    def test_service_switches(self):
        p = self.plugin
        self.store['startup_catchup_v1'] = {'sehuatang': TODAY}
        jobs = {job['id'] for job in p.get_service()}
        self.assertTrue({'evening_review','clean_proofs','sehuatang','site_retry_checks'} <= jobs)
        p._evening, p._keep_days = False, 0
        jobs = {job['id'] for job in p.get_service()}
        self.assertFalse({'evening_review','clean_proofs'} & jobs)
