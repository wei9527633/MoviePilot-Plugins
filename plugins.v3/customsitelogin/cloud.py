"""Read the two configured CookieCloud snapshots without mixing browser sessions."""
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import requests

from . import core, dian115


def local_stamp(setting):
    key = str(setting('COOKIECLOUD_KEY') or '')
    if setting('COOKIECLOUD_ENABLE_LOCAL') and re.fullmatch('[a-zA-Z0-9]{5,128}', key):
        try:
            return (Path(setting('COOKIE_PATH')) / (key + '.json')).stat().st_mtime_ns
        except (OSError, TypeError):
            pass


def _download(host, key):
    url = urlsplit(host)
    if url.scheme not in ('https', 'http') or not url.hostname or url.username or url.password or url.query or url.fragment:
        raise ValueError('invalid server')
    with requests.Session() as session:
        session.trust_env = False
        with session.get(host.rstrip('/') + '/get/' + key, timeout=(3, 7),
                         stream=True, allow_redirects=False) as response:
            if response.status_code != 200:
                raise OSError('snapshot unavailable')
            body = bytearray()
            for block in response.iter_content(65536):
                body.extend(block)
                if len(body) > 16 * 1024 * 1024:
                    raise ValueError('snapshot too large')
    return json.loads(body)['encrypted']


def _describe(data, now, site):
    domains = core.SITES[site]['domains']
    cookies = core.snapshot_cookies(data, now, domains, keep_duplicates=site == 'xianbao')
    if site == 'xianbao':
        raw = [c for c in cookies if core.xianbao.eligible(c)]
        hosts = [host for host, _ in core.xianbao.sessions(raw)]
        if hosts:
            return raw, ' / '.join(hosts) + ' · 待核验 UID', ''
        for host in core.xianbao.HOSTS:
            pairs = {(c['name'], c['value']) for c in raw if core.xianbao.eligible(c, host)}
            if len(pairs) > len({name for name, _ in pairs}):
                return [], host + ' 有冲突的登录凭据', ''
        return [], '没有可用的线报酷凭据', ''
    valid = core.cookies_complete(cookies, domains)
    if not valid:
        past = core.snapshot_cookies(data, datetime.fromtimestamp(0, core.TZ), domains)
        if core.cookies_complete(past, domains):
            dates = [float(c['expirationDate']) for c in past if c.get('expirationDate')
                     and (dian115.is_portal_token(c) if site == 'dian115' else c['name'].endswith('_auth'))]
            expiry = datetime.fromtimestamp(max(dates), core.TZ).strftime('%Y-%m-%d %H:%M') if dates else ''
            return [], '凭据已过期', expiry
        return [], ('缺少 portal_token' if site == 'dian115' else '缺少登录凭据') if cookies else '没有站点凭据', ''
    auth = [c for c in cookies if (dian115.is_portal_token(c) if site == 'dian115' else c['name'].endswith('_auth'))]
    # Check even duplicate browser profiles and path-specific tokens before
    # snapshot_cookies collapses the same domain/name/path into a single entry.
    identities = set()
    for group in data['cookie_data'].values():
        if not isinstance(group, list):
            continue
        for raw in group:
            if not isinstance(raw, dict):
                continue
            name = str(raw.get('name') or '')
            if not (name == 'portal_token' if site == 'dian115' else name.endswith('_auth')):
                continue
            for item in core.snapshot_cookies({'cookie_data': {'one': [raw]}}, now, domains):
                identities.add(item['value'])
    if len(identities) > 1:
        return [], '同一快照有多个登录身份', ''
    expires = [float(c['expirationDate']) for c in auth if c.get('expirationDate') not in (None, '', 0, -1)]
    expiry = datetime.fromtimestamp(min(expires), core.TZ) if expires else None
    text = '即将过期' if expiry and expiry < now + timedelta(days=3) else '凭据齐全'
    return cookies, text, expiry.strftime('%Y-%m-%d %H:%M') if expiry else ''


def collect(setting, decrypt, now, sites, dual=True):
    """Return private candidates separately from the safe diagnostics consumed by the UI."""
    local = bool(setting('COOKIECLOUD_ENABLE_LOCAL'))
    host = str(setting('COOKIECLOUD_HOST') or '').strip()
    key = str(setting('COOKIECLOUD_KEY') or '').strip()
    password = setting('COOKIECLOUD_PASSWORD')
    sources = (['内置 CookieCloud'] if local else [])
    if not local or (dual and host):
        sources.append('独立 CookieCloud')
    choices = {site: [] for site in sites}
    reports = []
    for label in sources:
        remote = label.startswith('独立')
        report = dict(label=label, updated='', sites={})
        reports.append(report)
        if not re.fullmatch('[a-zA-Z0-9]{5,128}', key) or not password or (remote and not host):
            report['error'] = '来源未配置'
            continue
        try:
            if remote:
                encrypted = _download(host, key)
            else:
                path = Path(setting('COOKIE_PATH')) / (key + '.json')
                encrypted = json.loads(path.read_text())['encrypted']
        except Exception:
            report['error'] = '独立服务读取失败' if remote else '没有可读取的本地快照'
            continue
        try:
            data = decrypt(encrypted, key, password)
            if not isinstance(data.get('cookie_data'), dict):
                raise ValueError('invalid payload')
            # Never promote a remote snapshot just because it was fetched more recently.
            stamp = (core.stamp(data['update_time']) if data.get('update_time')
                     else datetime.fromtimestamp(0, core.TZ))
            if stamp > now + timedelta(minutes=10):
                raise ValueError('invalid timestamp')
            report['updated'] = core.display_time(stamp.isoformat()) if stamp.timestamp() > 0 else ''
        except Exception:
            report['error'] = '快照解密、格式或时间异常'
            continue
        for site in sites:
            try:
                cookies, text, expiry = _describe(data, now, site)
            except Exception:
                cookies, text, expiry = [], '凭据格式异常', ''
            report['sites'][site] = dict(available=bool(cookies), status=text, expires=expiry)
            if cookies:
                choices[site].append(dict(label=label, updated_at=stamp.isoformat(), cookies=cookies))
    for site in sites:
        choices[site] = ordered(site, choices[site])
    return choices, reports


def ordered(site, candidates):
    """Newest eligible upload wins. Identical sessions are never tried twice."""
    result, seen = [], set()
    for item in sorted(candidates, key=lambda c: core.stamp(c['updated_at']), reverse=True):
        if site == 'xianbao':
            identity = tuple(core.xianbao.sessions(item['cookies']))
        elif site == 'dian115':
            identity = frozenset(c['value'] for c in item['cookies'] if dian115.is_portal_token(c))
        else:
            identity = frozenset((c['name'], c['value']) for c in item['cookies'] if c['name'].endswith('_auth'))
        if identity and identity not in seen:
            seen.add(identity)
            result.append(item)
    return result
