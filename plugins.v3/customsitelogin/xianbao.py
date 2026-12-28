"""线报酷 web sign-in. The site's qiandao action is a mutating GET."""
import html
import re
from contextlib import ExitStack

import requests

ORIGIN = 'https://new.xianbao.fun'
DOMAINS = ('new.xianbao.fun', 'xianbao.fun')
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


def eligible(cookie):
    domain = str(cookie.get('domain') or '').lower()
    return (domain in ('new.xianbao.fun', '.new.xianbao.fun', '.xianbao.fun')
            and (cookie.get('path') or '/') == '/'
            and bool(re.fullmatch(r'[!#$%&\'*+.^_`|~0-9A-Za-z-]+', str(cookie.get('name') or '')))
            and bool(cookie.get('value')) and not re.search(r'[\r\n;]', cookie['value']))


def session_key(cookies):
    """Use whole snapshots, never merge cookie values from different sessions."""
    values = {}
    for item in cookies:
        if not eligible(item):
            continue
        name, value = item['name'], item['value']
        if name in values and values[name] != value:
            return frozenset()
        values[name] = value
    if not any(not re.match(r'^(?:server_session_|timezone$|mochu_us_notice_alert$|_ga|Hm_)', k)
               for k in values):
        return frozenset()
    return frozenset(values.items())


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


def user_center(session):
    """Read only account controls, not arbitrary posts or sign-in help text."""
    try:
        from bs4 import BeautifulSoup
        response = session.get(ORIGIN + CENTER, timeout=(5, 8), allow_redirects=False)
        if response.status_code != 200:
            return 'unknown'
        soup = BeautifulSoup(response.content.decode('utf-8', 'replace'), 'html.parser')
        for el in soup.select('.Sign, button, [role=button], a[onclick], [data-sign]'):
            for label in (el.get_text(strip=True), el.get('title'), el.get('aria-label')):
                if re.fullmatch(r'(?:今天|今日)?已(?:经)?签到(?:过|了)?[！!]?', label or ''):
                    return 'signed'
        if soup.select_one('.Sign'):
            return 'unsigned'
    except Exception:
        pass
    return 'unknown'


def run(candidates, expected, *, verify, proxy, authorize, stopped, session_factory=requests.Session):
    """Identify each candidate before binding. Never fall back after a submission."""
    row = dict(logged_in=False, reward_confirmed=False, read_only=verify, error_type='MissingCredential')
    with ExitStack() as stack:
        found = {}
        mismatch = False
        for candidate in candidates:
            if stopped():
                return None
            cookies = session_key(candidate['cookies'])
            if not cookies:
                continue
            session = stack.enter_context(session_factory())
            session.trust_env = False
            if proxy:
                session.proxies.update(http=proxy, https=proxy)
            session.headers.update({'Referer': ORIGIN + '/', 'Cache-Control': 'no-cache',
                                    'Accept-Language': 'zh-CN,zh;q=0.9',
                                    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36'})
            for name, value in cookies:
                session.cookies.set(name, value, domain=DOMAINS[0], path='/', secure=True)
            try:
                response = session.get(ORIGIN + META, timeout=(5, 10), allow_redirects=False)
                if response.status_code != 200:
                    row['error_type'] = 'PageUnavailable'
                    continue
                uid, error = identity(response.content.decode('utf-8', 'replace'))
            except Exception:
                row['error_type'] = 'PageUnavailable'
                continue
            if not uid:
                row['error_type'] = error
                continue
            if expected and expected != uid:
                mismatch = True
                continue
            found.setdefault(uid, (session, candidate))
            if expected:
                break
        if len(found) != 1:
            if found or mismatch:
                row['error_type'] = 'uid_required' if found else 'uid_mismatch'
            return row
        uid, (session, candidate) = next(iter(found.items()))
        if stopped():
            return None
        row.update(uid=uid, logged_in=True, error_type='', source_label=candidate['label'],
                   source_update=candidate['updated_at'])
        state = user_center(session)
        row['checkin_site_state'] = state
        # Recheck before any write if the account page rotated a session cookie.
        if state != 'signed' and not verify:
            try:
                current = session.get(ORIGIN + META, timeout=(5, 10), allow_redirects=False)
                actual, error = identity(current.content.decode('utf-8', 'replace'))
                if current.status_code != 200 or actual != uid:
                    return dict(logged_in=False, reward_confirmed=False, error_type=error or 'uid_mismatch')
            except Exception:
                return dict(logged_in=False, reward_confirmed=False, error_type='PageUnavailable')
        if stopped():
            return None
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
                response = session.get(ORIGIN + SIGN, timeout=(5, 12), allow_redirects=False,
                                       headers={'X-Requested-With': 'XMLHttpRequest', 'Accept': 'application/json'})
                status, amount = receipt(response.json()) if response.status_code == 200 else (None, None)
            except Exception:
                status, amount = None, None
            if status in ('signed', 'already'):
                row.update(reward_confirmed=True, checkin_site_state='signed', checkin_status=status,
                           reward_amount=amount, error_type='')
            elif status:
                row['error_type'] = status
            elif not stopped() and user_center(session) == 'signed':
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
