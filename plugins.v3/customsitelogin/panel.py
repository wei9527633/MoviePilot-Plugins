"""Account dashboard. Project only display fields, never raw browser or worker data."""
import re
import threading
from datetime import timedelta

from . import core, daily, dian115, retry, review, ui

SITES = {'sehuatang': '98 堂', 'chiphell': 'Chiphell', 'dian115': '颠影', 'xianbao': '线报酷'}
SOURCES = {'内置 CookieCloud', '独立 CookieCloud', 'MP 默认 CookieCloud 来源',
           'Chiphell 上次验证通过的 CookieCloud 凭据'}
ERRORS = {'identity': 'UID 不符或未绑定', 'quota': '今日限额已用完', 'credentials': '登录凭据不可用',
          'verify': '提交待复核', 'interface': '站点页面有变化', 'network': '网络连接异常', 'server': '站点暂不可用'}


def number(n):
    return n if type(n) is int else None


def source(row):
    label = row.get('source_label')
    text = label if label in SOURCES else '手动 Cookie' if label and row.get('logged_in') else ''
    host = row.get('site_host')
    if text and row.get('site_id') == 'xianbao' and host in core.xianbao.HOSTS:
        return text + ' · ' + host
    return text


def describe(site, row):
    if not row:
        return '今日待执行'
    if site == 'xianbao':
        return core.xianbao.describe(row)
    if not row.get('logged_in') or row.get('checkin_status') == 'failed':
        kind = daily.failure_kind(row)
        if kind in ERRORS:
            return ERRORS[kind]
    if site == 'dian115' and row.get('logged_in'):
        return '已签到' if row.get('signin_confirmed') else '已登录 · 签到待确认'
    return ui.state_of(row)[1]


def log_entry(site, row):
    return dict(day=row['day'], at=core.display_time(row.get('checked_at')),
                ok=daily.success(site, row), result=describe(site, row), source=source(row),
                balance=number(row.get(core.SITES[site]['balance_field'])),
                reward=number(row.get('signin_reward_amount' if site == 'dian115' else 'reward_amount')),
                bonus=number(row.get('checkin_reward_amount')), wheel=number(row.get('wheel_used')),
                manual=bool(row.get('checkin_manual')), probe=bool(row.get('checkin_read_only') or row.get('read_only')))


def probe_fields(row):
    return {k: row.get(k) for k in ('day', 'checked_at', 'logged_in', 'reward_confirmed',
                                    'signin_confirmed', 'wheel_used', 'source_label', 'dian_error')}


def account(plugin, site, aid, uid, name, now):
    day = now.date().isoformat()
    key = site + '/' + aid
    if site == 'sehuatang':
        history = plugin.get_data(plugin._account_state_key(aid, 'history'))
        state = plugin.get_data(plugin._account_state_key(aid, 'retry'))
    elif aid:
        history = [r for r in plugin.get_data('dian115_extra_history_v1') or [] if r.get('account_id') == aid]
        state = {}
    else:
        history = plugin.get_data(site + '_history_v1')
        state = plugin.get_data(site + '_retry_v1')
    if not state or state.get('day') != day or str(state.get('uid') or '') != str(uid or ''):
        state = {}
    history = [r for r in history or [] if isinstance(r, dict) and r.get('day')
               and (str(r.get('uid') or '') == str(uid or '') or (not r.get('uid') and not r.get('logged_in')))
               and core.display_time(r.get('checked_at'))]
    history.sort(key=lambda r: core.stamp(r['checked_at']), reverse=True)
    row, done = review.current(plugin, site, aid, uid, now)
    task = getattr(plugin, '_panel_tasks', {}).get(key, {})
    if task.get('day') != day or task.get('uid') != (uid or ''):
        task = {}
    if not task.get('running') and task.get('at', '') < (core.display_time(row.get('checked_at')) or ''):
        task = {}
    if not done and task.get('probe') and task['at'] >= (core.display_time(row.get('checked_at')) or ''):
        row = task['probe']
        done = bool(row.get('reward_confirmed'))
    wheel = site == 'dian115' and plugin._dian_wheel
    if done and wheel and (row.get('wheel_used') or 0) < 20:
        done = False
    status = state.get('status')
    kind = state.get('failure_kind') or (daily.failure_kind(row) if row else '')
    next_at = core.display_time(state.get('next_retry_at'))
    blocked = kind in ('quota', 'identity', 'interface') or row.get('dian_error') in (
        'SignInSubmissionUncertain', 'WheelResponseUncertain', 'WheelCountNotConfirmed')
    awaiting = (site == 'dian115' and not aid and plugin._source_modes.get(site) == 'mp'
                and getattr(plugin, '_cloud_poll', False) and (status == 'credentials' or
                (status == 'exhausted' and state.get('last_reason') == 'NoCookieCloudSession')))
    if task.get('running'):
        group, step = 'auto', '正在执行，请稍候'
    elif done:
        group, step = 'ok', '今日任务已完成'
    elif blocked:
        group, step = 'issue', daily.PAUSES.get(kind, '提交结果待核验')
    elif awaiting:
        group = 'auto' if row.get('logged_in') else 'issue'
        step = '约 ' + max(plugin._next_cloud_check, now).strftime('%H:%M') + ' 自动检查凭据'
    elif status in ('waiting', 'running'):
        group, step = 'auto', (next_at[11:] + ' 自动重试' if next_at else '等待自动复核')
    elif not row and not status:
        group, step = 'auto', '等待定时执行'
    elif kind == 'credentials' and not row.get('logged_in'):
        group, step = 'issue', '请更新登录凭据'
    else:
        group, step = 'issue', '自动次数已用完' if status == 'exhausted' else '请核验站点状态'
    if site == 'xianbao' and not done and not task.get('running'):
        submitted = (plugin.get_data('xianbao_submit_v1') or {}).get(str(uid or '')) == day
        if submitted:
            blocked, group, step = True, 'issue', '今日已提交，仅可只读核验'
        elif row.get('error_type') == 'MissingCredential':
            group, step = 'issue', '请登录 new.xianbao.fun 或 news.xianbao.fun 后同步 Cookie'
        elif row.get('logged_in'):
            group, step = 'auto', '等待定时签到或手动补签'
    if not plugin.get_state():
        group, step = 'idle', '插件已停用'
    if site == 'sehuatang' and not plugin._checkin_enabled:
        # In login-only mode, confirmation of the daily login credit is success.
        history = [dict(r, checkin_confirmed=r.get('reward_confirmed')) for r in history]
    stats = daily.statistics(history, site, uid, now.date())
    days = stats.pop('days')
    stats['last'] = core.display_time(stats['last'])
    calendar = []
    for i in reversed(range(30)):
        date = now.date() - timedelta(days=i)
        calendar.append(dict(day=date.isoformat(), state=('ok' if days[date]['ok'] else 'issue')
                             if date in days else 'empty'))
    records = [dict(day=r['day'], balance=r['balance'], delta=r['balance_change'],
                    previous=r['previous_observed_day'], count=r['attempts_count'],
                    ok=days.get(core.stamp(r['day']).date(), {}).get('ok', False))
               for r in core.daily_history(history, site, uid)]
    mode = 'manual' if aid or site == 'sehuatang' else plugin._source_modes.get(site)
    last = next((r for r in history if r.get('logged_in')), {})
    if row.get('logged_in') and (core.display_time(row.get('checked_at')) or '') >= (
            core.display_time(last.get('checked_at')) or ''):
        last = row
    return dict(key=key, site=site, aid=aid, uid=uid or '', name=name if aid else '主账号',
                group=group, step=step, result=describe(site, row), wheel=wheel, used=number(row.get('wheel_used')),
                at=core.display_time(row.get('checked_at')), mode=mode, source=source(last),
                source_at=core.display_time(last.get('checked_at')), attempts=None if awaiting else number(state.get('attempts')),
                limit=dian115.RETRY_LIMIT if site == 'dian115' else retry.MAX_ATTEMPTS,
                cron=plugin._crons.get(site), unit=core.SITES[site]['currency'],
                running=bool(task.get('running')), message=task.get('message', ''),
                can_run=bool(plugin.get_state() and not done and not blocked and site != 'chiphell'
                             and (site != 'sehuatang' or plugin._checkin_enabled) and not task.get('running')),
                stats=stats, calendar=calendar, daily=records, logs=[log_entry(site, r) for r in history])


def dashboard(plugin):
    now = plugin._now()
    rows = [account(plugin, *target, now) for target in review.targets(plugin)]
    rows.sort(key=lambda r: ['issue', 'auto', 'ok', 'idle'].index(r['group']))
    return dict(now=core.display_time(now.isoformat()), enabled=plugin.get_state(), rows=rows,
                sites=SITES, selected=plugin._sites, evening=plugin._evening,
                summary=plugin._daily_summary and plugin._notify,
                reviewed=plugin.get_data('evening_done_v3') == now.date().isoformat())


def credentials(plugin):
    now = plugin._now()
    _, reports = plugin._collect_cloud(now)
    return dict(sources=reports, dual=plugin._dual_cloud, sites=SITES, selected=plugin._sites)


def start(plugin, request):
    site, aid, action = (request.get(k) for k in ('site', 'aid', 'action'))
    target = next((t for t in review.targets(plugin) if t[:2] == (site, aid)), None)
    if (not plugin.get_state() or not target or action not in ('verify', 'run', 'profile')
            or (action == 'profile' and site != 'chiphell') or request.get('uid') != (target[2] or '')):
        return dict(success=False, message='账号、设置或操作已变更，请刷新')
    view = account(plugin, *target, plugin._now())
    if view['running'] or (action == 'run' and (not view['can_run'] or request.get('wheel') is not view['wheel'])):
        return dict(success=False, message='当前状态不允许执行，请刷新或先核验')
    key, generation = view['key'], plugin._generation
    tasks = plugin._panel_tasks
    tasks[key] = dict(day=plugin._now().date().isoformat(), running=True, uid=view['uid'])

    def execute():
        result = dict(tasks[key], running=False, message='执行未完成，请刷新后核对')
        try:
            if plugin._generation != generation:
                return
            if action == 'profile':
                info = plugin._read_chiphell_profile().get('data') or {}
                match = re.search(r'UID[： ]+(\d+)', info.get('message', ''))
                result['message'] = '已读取 UID ' + match[1] if match and info.get('ok') else '读取失败，请核对凭据和 UID'
                return
            verify = action == 'verify'
            reply = review.run_one(plugin, site, aid, verify=verify, manual=not verify, notify=not verify)
            row = reply.get('data') or {}
            if row.get('skipped'):
                result['message'] = '已跳过，请查看今日状态'
            elif row and row.get('day') == result['day']:
                result['message'] = ('核验 · ' if verify else '执行 · ') + describe(site, row)
                if verify and site == 'dian115':
                    result['probe'] = probe_fields(row)
        except Exception:
            result['message'] = '执行失败，请检查设置'
        finally:
            if plugin._generation == generation:
                result['at'] = core.display_time(plugin._now().isoformat())
                tasks[key] = result

    threading.Thread(target=execute, daemon=True).start()
    return dict(success=True, message='任务已启动')
