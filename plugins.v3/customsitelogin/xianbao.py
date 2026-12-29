"""线报酷 web sign-in. The site's qiandao action is a mutating GET."""
import html
import re
from contextlib import ExitStack

import requests

HOSTS = ('new.xianbao.fun', 'news.xianbao.fun')
DOMAINS = (*HOSTS, 'xianbao.fun')
ORIGIN = 'https://' + HOSTS[0]
META = '/zb_users/theme/xianbao_theme/script/meta.php?type=index&pagination=1'
CENTER = '/Ucenter'
SIGN = '/zb_users/plugin/mochu_us/cmd.php?act=qiandao'
MESSAGES = {
    'MissingCredential': '等待同步线报酷登录 Cookie',
    'account_not_verified': '登录失效，请重新登录并同步 Cookie',
    'uid_required': '检测到多个登录账号，请指定 UID',
    'uid_mismatch': '登录账号与已绑定 UID 不符',
    'PageUnavailable': '站点连接失败，未提交签到',
    'Challenge': '需在浏览器完成访问确认后同步 Cookie',
    'InterfaceChanged': '无法核对站点 UID，未提交签到',
    'Uncertain': '已发起签到，结果待核验，今日不重复提交',
    'Rejected': '站点未确认签到，今日不重复提交',
}


def eligible(cookie, host=None):
    domain = str(cookie.get('domain') or '').lower()
    hosts = HOSTS if host is None else (host,)
    return ((domain in hosts or (domain.startswith('.') and domain[1:] in hosts)
             or (domain == '.xianbao.fun' and cookie.get('hostOnly') is not True))
            and (cookie.get('path') or '/') == '/'
            and bool(re.fullmatch(r'[!#$%&\'*+.^_`|~0-9A-Za-z-]+', str(cookie.get('name') or '')))
            and bool(cookie.get('value')) and not re.search(r'[\r\n;]', cookie['value']))


def session_key(cookies, host=HOSTS[0]):
    """Use whole snapshots, never merge cookie values from different sessions."""
    values = {}
    for item in cookies:
        if not eligible(item, host):
            continue
        name, value = item['name'], item['value']
        if name in values and values[name] != value:
            return frozenset()
        values[name] = value
    if not any(not re.match(r'^(?:server_session_|timezone$|mochu_us_notice_alert$|_ga|Hm_)', k)
               for k in values):
        return frozenset()
    return frozenset(values.items())


def sessions(cookies):
    """Build one browser-scoped cookie set per host. Prefer the directly visited host."""
    direct = {c['domain'].lstrip('.') for c in cookies if eligible(c)}
    for host in sorted(HOSTS, key=lambda h: h not in direct):
        key = session_key(cookies, host)
        if key:
            yield host, key


def identity(text):
    """Only trust the account fields returned by the site's own metadata script."""
    if '访问确认' in text[:1500] or '正在确认浏览器环境' in text:
        return None, 'Challenge'
    ids = set(re.findall(r'window\.__xb_uid\s*=\s*["\']?(\d+)["\']?\s*;', text))
    ids.update(re.findall(r'window\.xb_lp_user\s*=\s*\{[^{}]{0,500}?"uid"\s*:\s*"?(\d+)"?\s*[,}]', text))
    if len(ids) != 1:
        return None, 'InterfaceChanged'
    uid = ids.pop()
    return (uid, '') if re.fullmatch(r'[1-9]\d{0,18}', uid) else (None, 'account_not_verified')


def receipt(payload):
    """Accept explicit sign-in evidence only. No balance or default award inference."""
    if not isinstance(payload, dict):
        return None, None
    msg = html.unescape(re.sub(r'<[^>]*>', '', str(payload.get('msg') or ''))).strip()
    msg = re.sub(r'\s+', '', msg)
    if re.search(r'未登录|请.*登录|登录失效|未签到|尚未|没有|未能|不成功|失败|验证码|请先|明天才能', msg):
        return 'Rejected', None
    if re.search(r'(?:今天|今日)(?:您|你)?已(?:经)?签到|^(?:您|你)?已(?:经)?签到(?:过了?|了)?[！!。]?$', msg):
        return 'already', None
    if str(payload.get('code')) == '0' and re.search(r'签到成功|成功签到|签到获得', msg):
        amount = re.search(r'(?:获得|获取|增加|奖励|获赠|得到|到账|\+)[了您你：:]*\+?(\d{1,6})(?:个|点)?积分'
                           r'|(?:获得|获取|奖励|增加)了?积分[：:]?\+?(\d{1,6})(?!\d)'
                           r'|积分[：:]?\+(\d{1,6})(?!\d)', msg)
        return 'signed', int(next(filter(None, amount.groups()))) if amount else None
    return ('Rejected' if str(payload.get('code')) == '1' else None), None


def user_center(session, origin):
    """Read only account controls, not arbitrary posts or sign-in help text."""
    try:
        from bs4 import BeautifulSoup
        response = session.get(origin + CENTER, timeout=(5, 8), allow_redirects=False)
        if response.status_code != 200:
            return 'PageUnavailable'
        text = response.content.decode('utf-8', 'replace')
        if '访问确认' in text[:1500] or '正在确认浏览器环境' in text:
            return 'Challenge'
        soup = BeautifulSoup(text, 'html.parser')
        for el in soup.select('.Sign, button, [role=button], a[onclick], [data-sign]'):
            for label in (el.get_text(strip=True), el.get('title'), el.get('aria-label')):
                if re.fullmatch(r'(?:今天|今日)?已(?:经)?签到(?:过|了)?[！!]?', label or ''):
                    return 'signed'
        if soup.select_one('.Sign'):
            return 'unsigned'
    except Exception:
        return 'PageUnavailable'
    return 'unknown'


def _identify(session, origin):
    try:
        response = session.get(origin + META, timeout=(5, 10), allow_redirects=False)
        if response.status_code == 200:
            return identity(response.content.decode('utf-8', 'replace'))
    except requests.RequestException:
        pass
    return None, 'PageUnavailable'


def _connections(stack, candidates, proxy, stopped, session_factory):
    seen = set()
    for candidate in candidates:
        for host, cookies in sessions(candidate['cookies']):
            if stopped():
                return
            if (host, cookies) in seen:
                continue
            seen.add((host, cookies))
            session = stack.enter_context(session_factory())
            session.trust_env = False
            if proxy:
                session.proxies.update(http=proxy, https=proxy)
            session.headers.update({'Referer': 'https://' + host + '/', 'Cache-Control': 'no-cache',
                                    'Accept-Language': 'zh-CN,zh;q=0.9',
                                    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36'})
            for name, value in cookies:
                session.cookies.set(name, value, domain=host, path='/', secure=True)
            yield session, host, candidate


def run(candidates, expected, *, verify, proxy, authorize, stopped, session_factory=requests.Session):
    """Resolve the account across both hosts before the single daily write."""
    row = dict(logged_in=False, reward_confirmed=False, read_only=verify, error_type='MissingCredential')
    with ExitStack() as stack:
        connections = _connections(stack, candidates, proxy, stopped, session_factory)

        def matching():
            account = expected
            for session, host, candidate in connections:
                origin = 'https://' + host
                uid, error = _identify(session, origin)
                if not uid:
                    row['error_type'] = error
                    continue
                if expected and expected != uid:
                    row['error_type'] = 'uid_mismatch'
                    continue
                if account and account != uid:
                    row['error_type'] = 'uid_required'
                    return
                account = uid
                yield session, host, candidate, uid

        # A pinned UID can stop at the first working host. Otherwise rule out
        # different users across both uploads and both hosts before binding.
        matches = matching() if expected else list(matching())
        if row['error_type'] == 'uid_required':
            return row
        for session, host, candidate, uid in matches:
            if stopped():
                return None
            origin = 'https://' + host
            state = user_center(session, origin)
            if state in ('Challenge', 'PageUnavailable'):
                row['error_type'] = state
                continue
            if state != 'signed' and not verify:
                if stopped():
                    return None
                actual, error = _identify(session, origin)
                if actual != uid:
                    if actual:
                        return dict(row, error_type='uid_mismatch')
                    row['error_type'] = error
                    continue
            break
        else:
            return None if stopped() else row
        if stopped():
            return None
        row.update(uid=uid, logged_in=True, error_type='', source_label=candidate['label'],
                   source_update=candidate['updated_at'], site_host=host, checkin_site_state=state)
        decision = authorize(uid, not verify and state != 'signed')
        if decision == 'cancelled':
            return None
        if state == 'signed':
            row.update(reward_confirmed=True, checkin_status='already')
        elif decision == 'pending':
            row['error_type'] = 'Uncertain'
        elif not verify and decision == 'submit':
            row.update(checkin_sign_requests=1, error_type='Uncertain')
            try:
                response = session.get(origin + SIGN, timeout=(5, 12), allow_redirects=False,
                                       headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'})
                status, amount = receipt(response.json()) if response.status_code == 200 else (None, None)
            except Exception:
                status, amount = None, None
            if status in ('signed', 'already'):
                row.update(reward_confirmed=True, checkin_site_state='signed', checkin_status=status,
                           reward_amount=amount, error_type='')
            elif status:
                row['error_type'] = status
            elif not stopped() and user_center(session, origin) == 'signed':
                row.update(reward_confirmed=True, checkin_site_state='signed', checkin_status='already',
                           error_type='')
        return row


def describe(row):
    if not row:
        return '今日待执行'
    if row.get('reward_confirmed'):
        return '今日已签到' if row.get('checkin_status') == 'already' else '签到成功'
    if row.get('error_type'):
        return MESSAGES.get(row['error_type'], '核验未完成')
    return '今日未签到' if row.get('checkin_site_state') == 'unsigned' else '已登录，签到状态待核验'


def block(row):
    amount = row.get('reward_amount')
    suffix = f' · +{amount} 积分' if type(amount) is int else ''
    return '线报酷 · ' + describe(row) + suffix
