"""Offline CookieCloud, account isolation and dashboard tests."""
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from test_v3 import Plugin, ns, NOW, TODAY, LOGIN, SIGNED, ACCOUNT

cloud, dian, review = (ns[k] for k in ('cloud', 'dian115', 'review'))


def token(value, **fields):
    return dict(name='portal_token', domain='m.dian115.com', value=value, **fields)


def snapshot(label, age=0, **kwargs):
    return dict(update_time=(NOW - timedelta(minutes=age)).isoformat(),
                cookie_data={'browser': [token(label, **kwargs)]})


class Sources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.settings = dict(COOKIECLOUD_ENABLE_LOCAL=True, COOKIECLOUD_HOST='http://example.invalid',
                             COOKIECLOUD_KEY='fixture', COOKIECLOUD_PASSWORD='hidden', COOKIE_PATH=tmp.name)
        (Path(tmp.name) / 'fixture.json').write_text('{"encrypted":"local"}')
        self.snapshots = dict(local=snapshot('first-secret', 10), remote=snapshot('second-secret'))
        ctx = patch.object(cloud, '_download', return_value='remote')
        self.fetch = ctx.start()
        self.addCleanup(ctx.stop)

    def collect(self, dual=True):
        items, reports = cloud.collect(self.settings.get, lambda name, *_: self.snapshots[name],
                                       NOW, ['dian115', 'chiphell'], dual)
        self.assertNotRegex(json.dumps(reports), 'secret|hidden|fixture|invalid')
        return items['dian115'], reports

    def test_newest_upload_wins_even_when_local(self):
        self.assertEqual(self.collect()[0][0]['label'], '独立 CookieCloud')
        self.snapshots['remote'] = snapshot('older', 40)
        self.assertEqual(self.collect()[0][0]['label'], '内置 CookieCloud')
        del self.snapshots['remote']['update_time']
        self.assertEqual(self.collect()[0][0]['label'], '内置 CookieCloud')

    def test_expired_newer_token_is_not_selected(self):
        self.snapshots['remote'] = snapshot('second-secret', expirationDate=NOW.timestamp()-1)
        rows, reports = self.collect()
        self.assertEqual(len(rows), 1)
        self.assertEqual(reports[1]['sites']['dian115']['status'], '凭据已过期')
        self.assertTrue(reports[1]['sites']['dian115']['expires'])

    def test_duplicate_token_keeps_only_newest(self):
        self.snapshots['remote'] = snapshot('first-secret')
        rows, _ = self.collect()
        self.assertEqual([r['label'] for r in rows], ['独立 CookieCloud'])

    def test_missing_or_untrusted_snapshots_do_not_disable_other_source(self):
        self.fetch.side_effect = TimeoutError('hidden')
        self.assertEqual(len(self.collect()[0]), 1)
        self.fetch.side_effect = None
        for bad in [snapshot('future', -30), {}, snapshot('unusable', path='/admin')]:
            self.snapshots['remote'] = bad
            self.assertEqual(len(self.collect()[0]), 1)
        del self.snapshots['local']
        self.snapshots['remote'] = snapshot('ok')
        self.assertEqual(self.collect()[0][0]['label'], '独立 CookieCloud')

    def test_conflicting_session_on_different_path_or_profile_is_rejected(self):
        for path in ['/', '/api/portal/signin']:
            self.snapshots['remote']['cookie_data']['other'] = [token('other-secret', path=path)]
            self.assertEqual(self.collect()[0][0]['label'], '内置 CookieCloud')

    def test_default_only_and_remote_only(self):
        self.assertEqual(len(self.collect(False)[0]), 1)
        self.fetch.assert_not_called()
        self.settings['COOKIECLOUD_ENABLE_LOCAL'] = False
        self.assertEqual(self.collect(False)[0][0]['label'], '独立 CookieCloud')

    def test_chiphell_cache_is_ordered_and_deduplicated(self):
        def entry(minutes, value):
            return dict(updated_at=(NOW-timedelta(minutes=minutes)).isoformat(),
                        cookies=[dict(name='forum_auth', value=value)])
        new = entry(2, 'new')
        self.assertEqual(cloud.ordered('chiphell', [entry(12, 'new'), new]), [new])


class PanelTests(unittest.TestCase):
    def setUp(self):
        p = self.plugin = Plugin.__new__(Plugin)
        self.store = {}
        p.get_data, p.save_data = self.store.get, self.store.__setitem__
        p._now = lambda: NOW
        p._generation, p._panel_tasks = 1, {}
        p._enabled = p._checkin_enabled = p._evening = p._daily_summary = True
        p._dian_wheel = p._notify = False
        p._dian_signin_mode = 'normal'
        p._dian_extra_accounts, p._sehuatang_accounts = [], [ACCOUNT]
        p._crons = {}
        p._proxies = {'dian115': False}
        p._sites, p._uids = ['dian115', 'sehuatang'], {'dian115': '111'}
        p._source_modes = {'dian115': 'mp'}
        p._source_specs = lambda site: (p._uids.get(site), [])
        p._load_site_candidates = lambda *a: ([dict(label=k, cookies=[token(k)]) for k in ('new','old')], [])
        self.request = dict(site='dian115', aid='', uid='111', action='verify')

    def test_mismatch_then_valid_falls_back_without_rebinding(self):
        with patch.object(dian, 'run_worker', side_effect=[
            dict(uid='111', logged_in=False, dian_error='AccountMismatch'), dict(LOGIN)
        ]) as worker:
            self.assertTrue(review.run_one(self.plugin, 'dian115', '', verify=True)['success'])
            self.assertEqual([c.args[0]['label'] for c in worker.call_args_list], ['new', 'old'])
            self.assertTrue(all(c.args[1]=='111' and c.kwargs['read_only'] for c in worker.call_args_list))
        self.assertEqual(self.store, {})

    def test_do_not_replay_after_login_or_uncertain_write(self):
        for row in [dict(LOGIN), dict(logged_in=False, signin_request_mode='normal'),
                    dict(logged_in=False, dian_error='WheelResponseUncertain')]:
            with patch.object(dian, 'run_worker', return_value=row) as worker:
                review.run_one(self.plugin, 'dian115', '', verify=True)
                worker.assert_called_once()

    def test_ambiguous_first_login_or_reused_uid_must_stop(self):
        p = self.plugin
        with patch.object(dian, 'run_worker') as worker:
            p._uids.clear()
            self.assertFalse(review.run_one(p,'dian115','',verify=True)['success'])
            p._uids['dian115'] = '111'
            p._dian_extra_accounts = [dict(id='uid_111', uid='111', label='extra')]
            self.assertFalse(review.run_one(p,'dian115','',verify=True)['success'])
            worker.assert_not_called()

    def test_manual_credential_never_fetches_snapshots(self):
        p = self.plugin
        p._source_modes['dian115'] = 'manual'
        p._collect_cloud = Mock(side_effect=AssertionError)
        rows, errors = Plugin._load_site_candidates(p, 'dian115', [
            dict(label='manual', manual_cookie='portal_token=offline')], NOW)
        self.assertTrue(rows)
        self.assertFalse(errors)
        p._collect_cloud.assert_not_called()

    def test_dashboard_filters_by_identity_and_never_exposes_worker_details(self):
        row = dict(LOGIN, **SIGNED, manual_cookie='secret', source_label='secret', checkin_failure_reason='secret')
        self.store.update(sehuatang_account_one_history_v1=[row, dict(row, uid='222')],
                          sehuatang_account_one_checkin_success_v1=row)
        result = self.plugin.dashboard()
        self.assertNotIn('secret', json.dumps(result))
        one = next(r for r in result['rows'] if r['aid']=='one')
        self.assertEqual((len(one['logs']), len(one['calendar']), one['can_run']), (1, 30, False))
        self.assertEqual(one['stats']['earned'], 3)

    def test_panel_rejects_changed_identity_changed_wheel_and_duplicate_jobs(self):
        p = self.plugin
        for arg in [dict(uid='222'), dict(action='run', wheel=True), dict(site='other'), dict(action='profile')]:
            self.assertFalse(p.account_action({**self.request, **arg})['success'])
        with patch.object(ns['panel'].threading, 'Thread') as thread:
            self.assertTrue(p.account_action(self.request)['success'])
            self.assertFalse(p.account_action(self.request)['success'])
            with patch.object(dian, 'run_worker', return_value=dict(LOGIN,source_label='独立 CookieCloud',
                              signin_confirmed=True)) as worker:
                thread.call_args.kwargs['target']()
                self.assertTrue(worker.call_args.kwargs['read_only'])
        self.assertEqual(self.store, {})
        self.assertTrue(any(r['source']=='独立 CookieCloud' and not r['running'] for r in p.dashboard()['rows']))

    def test_remote_credential_polling_has_cooldown(self):
        p = self.plugin
        self.store['dian115_retry_v1'] = dict(day=TODAY, uid='111', status='credentials')
        p._run_dian115 = Mock()
        with patch.dict(ns, get_runtime_setting={'COOKIECLOUD_HOST':'https://example.invalid'}.get):
            p.retry_dian115()
            p.retry_dian115()
            p._run_dian115.assert_called_once_with(account_id='')
