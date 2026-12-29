"""Exercise the real site adapter against fixed, anonymous web responses."""
import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from test_v3 import Plugin, ns, NOW, TODAY

core, cloud, review = (ns[k] for k in ('core', 'cloud', 'review'))
xb = core.xianbao


def cookie(value='private-test', **change):
    return dict(dict(name='session', domain='new.xianbao.fun', path='/', value=value), **change)


def candidate(value='private-test', age=0):
    return dict(label='内置 CookieCloud', updated_at=(NOW-timedelta(minutes=age)).isoformat(),
                cookies=[cookie(value)])


class Session:
    def __init__(self, *ids, reply=None, center='', host='new.xianbao.fun'):
        self.origin = 'https://' + host
        self.ids = list(ids)
        self.reply = reply
        self.center = center
        self.cookies = Mock()
        self.headers, self.proxies, self.visits = {}, {}, []

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def get(self, url, **options):
        assert url.startswith(self.origin + '/') and options['allow_redirects'] is False
        path = url[len(self.origin):]
        self.visits.append(path)
        if path == xb.META:
            uid = self.ids.pop(0)
            if uid is None:
                return Mock(status_code=503, content=b'')
            return Mock(status_code=200, content=f'window.__xb_uid={uid};'.encode())
        if path == xb.CENTER:
            return Mock(status_code=200, content=self.center.encode())
        assert path == xb.SIGN
        if self.reply is None:
            raise TimeoutError('private-test')
        return Mock(status_code=200, json=lambda: self.reply)


class XianbaoTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        p = self.p = Plugin.__new__(Plugin)
        self.data = {}
        p.save_data = self.data.__setitem__
        p.get_data = self.data.get
        p.get_data_path = lambda: Path(tmp.name)
        p._enabled, p._generation, p._notify = True, 1, False
        p._now = lambda: NOW
        p._sites, p._uids = ['xianbao'], {}
        p._source_modes = {'xianbao': 'mp'}
        p._proxies = {'xianbao': False}
        p._crons = {'xianbao': '27 9,21 * * *'}
        p._evening, p._daily_summary, p._keep_days = True, False, 0
        p._panel_tasks = {}
        p._checkin_enabled = False

    def invoke(self, *sessions, verify=False, choices=None):
        if choices is None:
            choices = [candidate(str(i)) for i in range(len(sessions))]
        self.p._load_site_candidates = lambda *a: (choices, [])
        factory = Mock(side_effect=sessions)
        original = xb.run
        with patch.object(xb, 'run', side_effect=lambda *a, **kw: original(*a, session_factory=factory, **kw)):
            return review.run_one(self.p, 'xianbao', '', verify=verify, manual=not verify)

    def test_meta_identity_conflicts_guests_and_challenges(self):
        self.assertEqual(xb.identity('window.xb_lp_user={"uid":42,"level":2};window.__xb_uid=42;'), ('42', ''))
        for value in ['window.__xb_uid=0;', 'window.__xb_uid=1;window.__xb_uid=2;',
                      '<title>访问确认</title>', '{"uid":123}', 'window.__xb_uid=23.1;']:
            self.assertIsNone(xb.identity(value)[0])

    def test_cookie_scope_conflicts_expiry_and_order(self):
        def status(*cookies):
            return cloud._describe({'cookie_data': {'one': list(cookies)}}, NOW, 'xianbao')[0]
        self.assertTrue(status(cookie(domain='.xianbao.fun')))
        self.assertFalse(status(cookie(domain='xianbao.fun', hostOnly=True)))
        self.assertFalse(status(cookie(domain='new.xianbao.fun.invalid')))
        self.assertFalse(status(cookie(expirationDate=NOW.timestamp()-1)))
        self.assertFalse(status(cookie('a'), cookie('b')))
        self.assertFalse(status(cookie(path='/other')))
        first = candidate('new')
        rows = cloud.ordered('xianbao', [candidate('old', 5), candidate('new', 3), first])
        self.assertEqual([c['cookies'][0]['value'] for c in rows], ['new', 'old'])

    def test_readonly_never_calls_sign_and_binds_verified_uid(self):
        guest = Session('0')
        self.assertFalse(self.invoke(guest, verify=True)['success'])
        self.assertFalse(self.p._uids)
        web = Session('42', center='<button class="Sign">签到</button>')
        self.assertTrue(self.invoke(web, verify=True)['success'])
        self.assertEqual(self.p._uids, {'xianbao': '42'})
        self.assertEqual(web.visits, [xb.META, xb.CENTER])
        self.assertNotIn('xianbao_submit_v1', self.data)
        self.assertNotIn('xianbao_success_v1', self.data)
        self.assertTrue(self.p.dashboard()['rows'][0]['can_run'])

    def test_multiple_logins_must_be_pinned(self):
        a, b = Session('100'), Session('200')
        result = self.invoke(a, b)
        self.assertEqual(result['data']['error_type'], 'uid_required')
        self.assertFalse(self.p._uids)
        self.assertNotIn(xb.SIGN, a.visits+b.visits)

    def test_manual_submission_uses_matching_uid_once(self):
        self.p._apply_site_credential('xianbao', '42', '', 'mp')
        self.p._uids = {'xianbao': '42'}
        other = Session('101')
        web = Session('42', '42', reply=dict(code=0, msg='签到成功！获得 23 积分'))
        result = self.invoke(other, web)
        self.assertNotIn(xb.SIGN, other.visits)
        self.assertTrue(result['success'])
        self.assertEqual(web.visits.count(xb.SIGN), 1)
        self.assertEqual(result['data']['reward_amount'], 23)
        self.assertTrue(self.invoke()['data']['skipped'])
        row = self.p.dashboard()['rows'][0]
        self.assertEqual((row['group'],row['stats']['earned'],row['can_run']), ('ok',23,False))
        self.assertNotIn('private-test', json.dumps(self.data))

    def test_account_changed_before_sign(self):
        web = Session('42','43')
        self.assertFalse(self.invoke(web)['success'])
        self.assertNotIn(xb.SIGN, web.visits)
        self.assertFalse(self.p._uids)

    def test_timeout_and_unknown_never_replay(self):
        web = Session('42','42')
        result = self.invoke(web)
        self.assertEqual(result['data']['error_type'], 'Uncertain')
        self.assertNotIn('private-test', json.dumps(self.data))
        second = Session('42','42')
        self.assertFalse(self.invoke(second)['success'])
        self.assertNotIn(xb.SIGN, second.visits)
        self.assertFalse(self.p.dashboard()['rows'][0]['can_run'])
        self.assertTrue(self.invoke(Session('42',center='<button>今日已签到</button>'),verify=True)['success'])
        self.assertTrue(self.invoke()['data']['skipped'])

    def test_already_signed_and_untrusted_messages(self):
        self.assertEqual(xb.receipt({'code':1,'msg':'您今天已经签到过了'}), ('already',None))
        self.assertEqual(xb.receipt({'code':'0','msg':'签到成功，积分 + 42'}), ('signed',42))
        self.assertEqual(xb.receipt({'code':0,'msg':'签到成功，奖励积分：22'}), ('signed',22))
        for msg in ['没有签到成功','请勿重复签到','昨天已签到','签到失败','未登录','成功','签到积分 20','今日未签到','<html>访问确认</html>']:
            self.assertNotIn(xb.receipt(dict(code=0,msg=msg))[0], ('already','signed'))

    def test_unclear_receipt_falls_back_to_read_only_control(self):
        web = Session('42', '42', reply={'code': 0, 'msg': '操作成功'})
        with patch.object(xb, 'user_center', side_effect=['unsigned', 'signed']):
            result = self.invoke(web)
        self.assertTrue(result['success'])
        self.assertEqual(web.visits.count(xb.SIGN), 1)
        self.assertIsNone(result['data'].get('reward_amount'))
        self.assertEqual(self.p._result_text(result['data']), '今日已签到')
        self.assertEqual(self.p._details(result['data']), '今日已签到')

    def test_manual_credentials_and_schedule(self):
        self.p._apply_site_credential('xianbao', '42', 'session=private-test', 'manual')
        self.p._source_modes['xianbao'] = 'manual'
        self.p._uids = {'xianbao': '42'}
        uid,specs = self.p._source_specs('xianbao')
        self.assertEqual(uid,'42')
        self.assertTrue(self.p._load_site_candidates('xianbao',specs,NOW)[0])
        self.data['startup_catchup_v1'] = {'xianbao': TODAY}
        self.assertIn('xianbao', [j['id'] for j in self.p.get_service()])
        self.assertNotIn('private-test', json.dumps(self.p.dashboard()))

    def test_no_candidate_and_explicitly_disabled(self):
        self.assertEqual(self.invoke()['data']['error_type'], 'MissingCredential')
        self.p._sites = []
        self.assertFalse(self.p.run_site('xianbao')['success'])


    def dual(self):
        return [dict(candidate(), cookies=[cookie('a'), cookie('b', domain='news.xianbao.fun')])]

    def pin(self):
        self.p._apply_site_credential('xianbao', '42', '', 'mp')
        self.p._uids = {'xianbao': '42'}

    def test_cloud_scope_and_domain_specific_dedup(self):
        news = cookie(domain='news.xianbao.fun', hostOnly=True)
        raw, status, _ = cloud._describe({'cookie_data': {'group': [cookie('a'), news]}}, NOW, 'xianbao')
        self.assertIn('news.xianbao.fun', status)
        self.assertEqual(list(xb.sessions(raw)), [
            ('new.xianbao.fun', frozenset({('session', 'a')})),
            ('news.xianbao.fun', frozenset({('session', 'private-test')}))])
        self.assertTrue(core.cookies_complete([news], xb.DOMAINS))
        first, second = candidate(), dict(candidate(age=1), cookies=[news])
        self.assertEqual(cloud.ordered('xianbao', [second, first, first]), [first, second])
        self.assertFalse(list(xb.sessions([cookie(domain='news.xianbao.fun.invalid')])))
        self.assertFalse(list(xb.sessions([cookie(domain='.xianbao.fun', hostOnly=True)])))
        self.assertEqual([h for h, _ in xb.sessions([cookie('a'), cookie('b'), news])], ['news.xianbao.fun'])

    def test_news_only_uses_news_for_every_request(self):
        news = Session('42', '42', host='news.xianbao.fun', reply=dict(code=0, msg='签到成功'))
        choice = dict(candidate(), cookies=[cookie('b', domain='.news.xianbao.fun')])
        result = self.invoke(news, choices=[choice])
        self.assertTrue(result['success'])
        self.assertEqual(news.visits, [xb.META, xb.CENTER, xb.META, xb.SIGN])
        self.assertEqual(news.headers['Referer'], news.origin + '/')
        news.cookies.set.assert_called_once_with('session', 'b', domain='news.xianbao.fun', path='/', secure=True)
        self.assertIn('news.xianbao.fun', self.p.dashboard()['rows'][0]['source'])
        self.assertTrue(self.invoke()['data']['skipped'])

    def test_uid_conflict_across_hosts_blocks_initial_binding(self):
        a, b = Session('11'), Session('42', host='news.xianbao.fun')
        result = self.invoke(a, b, choices=self.dual())
        self.assertEqual(result['data']['error_type'], 'uid_required')
        self.assertNotIn(xb.SIGN, a.visits+b.visits)
        self.assertFalse(self.p._uids)

    def test_bound_uid_isolated_host_and_shared_cookie(self):
        self.pin()
        a, b = Session('11'), Session('42', host='news.xianbao.fun')
        choice = self.dual()
        choice[0]['cookies'].append(cookie('both', name='shared', domain='.xianbao.fun'))
        result = self.invoke(a, b, choices=choice, verify=True)
        self.assertTrue(result['success'])
        self.assertEqual(a.visits, [xb.META])
        self.assertEqual(b.visits, [xb.META, xb.CENTER])
        for session, token in ((a, 'a'), (b, 'b')):
            self.assertEqual({call.args for call in session.cookies.set.call_args_list},
                             {('session', token), ('shared', 'both')})
        self.assertNotIn('xianbao_submit_v1', self.data)

    def test_fallback_when_first_host_down_or_center_blocked(self):
        self.pin()
        for a in (Session(None), Session('42', center='<title>访问确认</title>')):
            b = Session('42', host='news.xianbao.fun')
            result = self.invoke(a, b, choices=self.dual(), verify=True)
            self.assertEqual(result['data']['site_host'], 'news.xianbao.fun')
            self.assertNotIn(xb.SIGN, a.visits+b.visits)

    def test_fallback_only_before_submit(self):
        self.pin()
        a = Session('42', None)
        b = Session('42', '42', host='news.xianbao.fun')
        result = self.invoke(a, b, choices=self.dual())
        self.assertEqual(result['data']['error_type'], 'Uncertain')
        self.assertEqual(a.visits + b.visits, [xb.META, xb.CENTER, xb.META]*2 + [xb.SIGN, xb.CENTER])
        retry = Session('42', '42')
        self.invoke(retry, choices=self.dual())
        self.assertNotIn(xb.SIGN, retry.visits)

    def test_timeout_does_not_switch_to_second_host(self):
        self.pin()
        a, b = Session('42', '42'), Session('42', '42', host='news.xianbao.fun')
        self.assertFalse(self.invoke(a, b, choices=self.dual())['success'])
        self.assertEqual(b.visits, [])
        self.assertEqual(a.visits.count(xb.SIGN), 1)

    def test_manual_host_persisted_and_validated(self):
        self.p._source_modes['xianbao'] = 'manual'
        self.p._uids['xianbao'] = '42'
        save = self.p._apply_site_credential
        save('xianbao', '42', 'session=private-test', 'manual', cookie_host='news.xianbao.fun')
        with self.assertRaises(ValueError):
            save('xianbao', '42', 'session=a', 'manual', cookie_host='other.xianbao.fun')
        _, specs = self.p._source_specs('xianbao')
        rows, _ = self.p._load_site_candidates('xianbao', specs, NOW)
        self.assertEqual([host for host, _ in xb.sessions(rows[0]['cookies'])], ['news.xianbao.fun'])
        private = self.p._private_path()
        data = json.loads(private.read_text())
        del data['sites']['xianbao']['cookie_host']
        private.write_text(json.dumps(data))
        _, specs = self.p._source_specs('xianbao')
        rows, _ = self.p._load_site_candidates('xianbao', specs, NOW)
        self.assertEqual([host for host, _ in xb.sessions(rows[0]['cookies'])], ['new.xianbao.fun'])
