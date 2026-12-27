"""Local policies shared by the scheduler, notifications and account dashboard."""
import random
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import retry

PROOFS = Path('/config/custom-site-login/proofs')
PROOF_NAME = re.compile(r'sehuatang-(\d{8}-\d{6})(?:-\d{6})?-balance\.png')
PAUSES = {'credentials': '等待更新 Cookie', 'interface': '站点页面变化，暂停自动提交',
          'quota': '站点今日限额已用完', 'identity': '账号不匹配，请核对 UID'}


def clean_proofs(now, days, directory=PROOFS):
    """Only remove our own expired balance captures. Zero disables retention."""
    if not 1 <= days <= 3650 or directory.is_symlink() or not directory.is_dir():
        return 0
    cutoff = now.replace(tzinfo=None) - timedelta(days=days)
    count = 0
    for path in directory.iterdir():
        match = PROOF_NAME.fullmatch(path.name)
        if not match or path.is_symlink() or not path.is_file():
            continue
        try:
            if datetime.strptime(match[1], '%Y%m%d-%H%M%S') < cutoff:
                path.unlink()
                count += 1
        except (ValueError, OSError):
            continue
    return count


def failure_kind(result):
    statuses = {x.get('status') for x in result.get('attempts') or []}
    statuses.update((result.get('error_type'), result.get('checkin_error_type'), result.get('dian_error')))
    reason = result.get('checkin_failure_reason') or ''
    if result.get('checkin_stop_for_day'):
        return 'quota'
    if statuses.intersection({'uid_required', 'uid_mismatch', 'AccountMismatch', 'AccountOrDayMismatch'}):
        return 'identity'
    if not result.get('logged_in') and statuses.intersection({
            'account_not_verified', 'NoCookieCloudSession', 'MissingCredential'}):
        return 'credentials'
    if statuses.intersection({'HTTP_502','HTTP_503','HTTP_504'}) or re.search(r'HTTP 50[234]', reason):
        return 'server'
    if statuses.intersection({'TimeoutError','ProxyError','ConnectionError','ConnectTimeout',
                              'ReadTimeout','PageUnavailable','Timeout'}):
        return 'network'
    if result.get('checkin_sign_requests') or result.get('checkin_captcha_submissions'):
        return 'verify'
    if any(t in reason for t in ('未检测到验证码请求', '未检测到可用的验证弹窗', '接口返回格式异常',
                                  '未返回有效 JSON', '签到前状态不明确')):
        return 'interface'
    return 'retry'


def next_attempt(budget, now, result):
    success = bool(result.get('checkin_confirmed'))
    kind = '' if success else failure_kind(result)
    reason = '' if success else retry.failure_reason(result)
    finished = retry.finish(budget, now, success, reason, stop_for_day=kind in PAUSES)
    finished['failure_kind'] = kind
    if finished['status'] == 'waiting':
        bounds = {'server': (30, 60), 'network': (5, 15), 'verify': (5, 15)}.get(kind)
        if bounds:
            due = now + timedelta(minutes=random.randint(*bounds))
            finished['next_retry_at'] = due.strftime('%Y-%m-%d %H:%M:%S')
            if finished.get('history'):
                finished['history'][-1]['next_retry_at'] = finished['next_retry_at']
    return finished


def success(site, row):
    if not row.get('logged_in'):
        return False
    if site == 'sehuatang':
        return bool(row.get('checkin_confirmed'))
    if site == 'dian115':
        return bool(row.get('signin_confirmed'))
    return bool(row.get('reward_confirmed'))


def statistics(history, site, uid, today):
    """Count unique observed days for one identity. Never sum snapshots."""
    dates = {}
    last = ''
    for row in history:
        if not isinstance(row, dict) or (row.get('uid') and str(row['uid']) != str(uid or '')):
            continue
        try:
            day = datetime.strptime(row['day'], '%Y-%m-%d').date()
        except (KeyError, ValueError, TypeError):
            continue
        if day > today:
            continue
        entry = dates.setdefault(day, {'ok': False, 'awards': {}})
        if not row.get('logged_in') or not uid or str(row.get('uid')) != str(uid):
            continue
        if success(site, row):
            entry['ok'] = True
            last = max(last, str(row.get('checkin_checked_at') or row.get('checked_at') or day))
        if site == 'dian115':
            if row.get('signin_confirmed') and type(row.get('signin_reward_amount')) is int:
                entry['awards']['signin'] = row['signin_reward_amount']
        else:
            if row.get('reward_confirmed') and type(row.get('reward_amount')) is int:
                entry['awards']['login'] = row['reward_amount']
            if row.get('checkin_reward_confirmed') and type(row.get('checkin_reward_amount')) is int:
                entry['awards']['signin'] = row['checkin_reward_amount']
    month = [v for d, v in dates.items() if d >= today.replace(day=1)]
    awards = [n for entry in month for n in entry['awards'].values()]
    cursor = today if dates.get(today, {}).get('ok') else today - timedelta(days=1)
    streak = 0
    while dates.get(cursor, {}).get('ok'):
        cursor -= timedelta(days=1)
        streak += 1
    return dict(days=dates, streak=streak, observed=len(month), wins=sum(e['ok'] for e in month),
                earned=sum(awards) if awards else None, last=last)


def health(site, row):
    if not row:
        return '暂无记录'
    if not row.get('logged_in'):
        if row.get('dian_error') == 'NoCookieCloudSession':
            return '未找到颠影 Cookie，请同步含 portal_token 的登录凭据'
        kind = failure_kind(row)
        return PAUSES.get(kind) or {'server': '站点暂不可用', 'network': '网络连接异常'}.get(kind, '登录待核验')
    if success(site, row):
        if site == 'dian115' and not row.get('reward_confirmed'):
            return '已签到，转盘待确认'
        return '已签到' if site != 'chiphell' else '奖励已确认'
    return row.get('checkin_failure_reason') or '已登录，待确认'


def should_alert(old, today, uid, ok):
    """Send the initial outcome, one failure and one subsequent recovery per day."""
    if (old.get('day'), old.get('uid')) != (today, uid):
        return True
    return bool(ok) != (old.get('status') != 'failed')
