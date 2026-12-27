"""Safe notification-channel projections for the MoviePilot settings UI."""

TYPE_ENUM_NAMES = {
    'wechat': 'Wechat', 'feishu': 'Feishu',
    'wechatclawbot': 'WechatClawBot', 'telegram': 'Telegram',
    'slack': 'Slack', 'discord': 'Discord', 'dingtalk': 'DingTalk',
    'synologychat': 'SynologyChat', 'vocechat': 'VoceChat',
    'webpush': 'WebPush', 'apppush': 'AppPush', 'qqbot': 'QQ',
}

TYPE_LABELS = {
    'wechat': '微信', 'feishu': '飞书', 'wechatclawbot': '微信 ClawBot',
    'telegram': 'Telegram', 'slack': 'Slack', 'discord': 'Discord',
    'dingtalk': '钉钉', 'synologychat': 'SynologyChat',
    'vocechat': 'VoceChat', 'webpush': '浏览器推送',
    'apppush': 'App 推送', 'qqbot': 'QQ',
}


def _value(conf, name, default=None):
    if isinstance(conf, dict):
        return conf.get(name, default)
    return getattr(conf, name, default)


def selected_ids(value):
    """Normalize persisted multi-select values without accepting mappings."""
    if not isinstance(value, (list, tuple, set)):
        return []
    return list(dict.fromkeys(str(item).strip() for item in value if str(item).strip()))


def channel_key(conf):
    """Compatibility key for MP releases whose NotificationConf.id is ephemeral."""
    kind = str(_value(conf, 'type', '') or '').strip().lower()
    name = str(_value(conf, 'name', '') or '').strip()
    return 'channel:{}:{}'.format(kind, name) if kind and name else ''


def channel_options(configs):
    """Project enabled host configs to non-sensitive UI options."""
    result = []
    for conf in (configs or {}).values():
        name = str(_value(conf, 'name', '') or '').strip()
        kind = str(_value(conf, 'type', '') or '').strip().lower()
        selector = channel_key(conf)
        if not selector or not name or not _value(conf, 'enabled', False):
            continue
        if kind not in TYPE_ENUM_NAMES:
            continue
        result.append({
            'title': '{}（{}）'.format(name, TYPE_LABELS.get(kind, kind)),
            'value': selector,
        })
    return sorted(result, key=lambda item: item['title'].casefold())


def resolve_targets(configs, wanted_ids):
    """Resolve stable IDs to current names/types; names may change over time."""
    wanted = set(selected_ids(wanted_ids))
    targets = []
    found = set()
    for conf in (configs or {}).values():
        conf_id = str(_value(conf, 'id', '') or '').strip()
        kind = str(_value(conf, 'type', '') or '').strip().lower()
        name = str(_value(conf, 'name', '') or '').strip()
        selector = channel_key(conf)
        # Keep ID matching for MP releases that already persist it, while the
        # name/type key supports older V3 releases that regenerate IDs on read.
        if ((selector not in wanted and conf_id not in wanted)
                or not name or not _value(conf, 'enabled', False)
                or kind not in TYPE_ENUM_NAMES):
            continue
        found.update(value for value in (selector, conf_id) if value in wanted)
        targets.append({
            'id': selector, 'name': name, 'type': kind,
            'enum_name': TYPE_ENUM_NAMES[kind],
        })
    return targets, [conf_id for conf_id in selected_ids(wanted_ids) if conf_id not in found]


def sehuatang_batch_entries(configured, results, today, notified=None):
    """Build non-secret summary rows for newly successful account check-ins."""
    notified = set(notified or [])
    entries = []
    for account in configured:
        account_id = str(account.get('id') or '')
        uid = str(account.get('expected_uid') or '')
        result = (results.get(account_id) or {}).get('data') or {}
        if ((account_id, uid) in notified
                or not result.get('checkin_confirmed')
                or result.get('uid') != uid or result.get('day') != today):
            continue
        amount = result.get('checkin_reward_amount')
        reward = ('金钱 +' + str(amount)
                  if result.get('checkin_reward_confirmed')
                  and isinstance(amount, int) else '奖励待核验')
        checked = (result.get('checkin_checked_at')
                   or result.get('checked_at') or '未知')
        entries.append({
            'account_id': account_id,
            'name': str(account.get('name') or account_id),
            'uid': uid,
            'result': result,
            'line': '• {}（UID {}）：签到成功，{}，余额 {} → {}，{}'.format(
                account.get('name') or account_id, uid, reward,
                result.get('checkin_money_before', '未知'),
                result.get('checkin_money_after', '未知'), checked),
            'block': format_sehuatang_block(
                str(account.get('name') or account_id), result),
        })
    return entries


DIVIDER = '━━━━━━━━━━━━━━━━━━━━━━'


def _is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def short_time(value):
    """Format 'YYYY-MM-DD HH:MM:SS' or ISO timestamp as 'MM-DD HH:MM'."""
    text = str(value or '').strip()
    if not text:
        return ''
    import re
    m = re.search(r'(\d{2}-\d{2})[T\s](\d{2}:\d{2})', text)
    return f'{m.group(1)} {m.group(2)}' if m else text


def _wrap_summary_card(title, blocks, timestamp):
    ts = str(timestamp or '').strip()
    body = f'{DIVIDER}\n' + f'\n{DIVIDER}\n'.join(blocks)
    if ts:
        body += f'\n\n⏱️ {ts}'
    return title, body


def format_sehuatang_block(name, result):
    """Format one Sehuatang account block matching the clean summary card style."""
    result = result or {}
    label = str(name or result.get('account_name') or result.get('uid') or '未知账号')
    uid = result.get('uid')
    if uid and str(uid) not in label:
        header = f'👤 {label}（UID {uid}）'
    else:
        header = f'👤 {label}'

    if result.get('checkin_requested') is False and result.get('logged_in'):
        status_text = '仅核验登录'
    elif result.get('checkin_confirmed'):
        cstatus = result.get('checkin_status')
        if cstatus == 'already_signed':
            status_text = '今日已签到'
        elif result.get('checkin_reward_confirmed') or cstatus == 'confirmed':
            status_text = '今日已签到'
        else:
            status_text = '已签到（奖励待核验）'
    elif result.get('checkin_retry_status') in ('waiting', 'pending', 'cooldown'):
        att = result.get('checkin_retry_attempt')
        lim = result.get('checkin_retry_limit', 5)
        status_text = f'签到待重试（第 {att}/{lim} 次）' if att else '签到待重试'
    else:
        status_text = '签到失败' if result.get('logged_in') else '未登录 / 核验失败'

    login_gain = (result.get('reward_amount')
                  if result.get('reward_confirmed') and _is_int(result.get('reward_amount'))
                  else 0)
    checkin_gain = (result.get('checkin_reward_amount')
                    if result.get('checkin_reward_confirmed') and _is_int(result.get('checkin_reward_amount'))
                    else 0)

    if result.get('reward_confirmed'):
        rtime = short_time(result.get('reward_time') or result.get('checked_at'))
        r_amt = login_gain if login_gain else 1
        login_text = f'每日登录 +{r_amt}' + (f'（{rtime} 到账）' if rtime else '')
    elif result.get('logged_in'):
        login_text = '已登录（每日奖励待核验）'
    else:
        login_text = '未登录'

    balance = (result.get('checkin_money_after')
               if _is_int(result.get('checkin_money_after'))
               else result.get('money'))
    money_str = str(balance) if _is_int(balance) else '未知'
    today_gain = login_gain + checkin_gain
    gain_part = f'（今日 +{today_gain}）' if today_gain > 0 else ''
    days = result.get('checkin_days')
    days_part = f' · 累计 {days} 天' if _is_int(days) else ''

    lines = [
        header,
        f'· 状态：{status_text}',
        f'· 登录：{login_text}',
        f'· 金钱：{money_str}{gain_part}{days_part}',
    ]
    if not result.get('checkin_confirmed'):
        reason = (result.get('checkin_failure_reason')
                  or result.get('checkin_error_type')
                  or result.get('error_type'))
        if reason:
            next_at = short_time(result.get('checkin_next_retry_at'))
            retry_note = f'（下次 {next_at}）' if next_at else ''
            lines.append(f'· 原因：{reason}{retry_note}')
    return '\n'.join(lines)


def format_sehuatang_summary(day, blocks, timestamp):
    title = f'🌺 色花堂签到汇总（{day}）'
    return _wrap_summary_card(title, blocks, timestamp)


def format_chiphell_block(uid, result):
    """Format Chiphell status block matching the clean summary card style."""
    result = result or {}
    uid_str = str(uid or result.get('uid') or '未知')
    header = f'👤 Chiphell（UID {uid_str}）'
    if result.get('reward_confirmed'):
        status_text = '今日登录奖励已确认'
    elif result.get('logged_in'):
        status_text = '今日已登录'
    else:
        status_text = '登录未确认'

    if result.get('reward_confirmed'):
        rtime = short_time(result.get('reward_time') or result.get('checked_at'))
        login_text = '每日登录 邪恶指数 +1' + (f'（{rtime} 到账）' if rtime else '')
    elif result.get('logged_in'):
        login_text = '已登录（每日奖励待核验）'
    else:
        login_text = '未登录'

    evil = result.get('evil')
    evil_str = str(evil) if _is_int(evil) else '未知'
    delta = result.get('balance_change')
    delta_part = f'（较上次 {delta:+d}）' if _is_int(delta) and delta != 0 else ''
    total = result.get('total')
    total_part = f' · 总积分 {total}' if _is_int(total) else ''

    return '\n'.join([
        header,
        f'· 状态：{status_text}',
        f'· 登录：{login_text}',
        f'· 资产：邪恶指数 {evil_str}{delta_part}{total_part}',
    ])


def format_chiphell_summary(day, uid, result, timestamp):
    title = f'🖥️ Chiphell 签到汇总（{day}）'
    return _wrap_summary_card(title, [format_chiphell_block(uid, result)], timestamp)


def format_dian115_block(uid, result, reward_amount=None, before_points=None, label=None):
    """Format Dian115 (MADREEL) status block matching the clean summary card style."""
    result = result or {}
    uid_str = str(uid or result.get('uid') or '未知')
    acct_label = str(label or '').strip()
    if acct_label and uid_str not in acct_label and uid_str != '未知':
        header = f'👤 {acct_label}（UID {uid_str}）'
    elif acct_label:
        header = f'👤 {acct_label}'
    else:
        header = f'👤 颠影 MADREEL（UID {uid_str}）'
    complete = bool(result.get('reward_confirmed'))
    if result.get('dian_error') == 'NoCookieCloudSession':
        status_text = '缺少 Cookie，请重新同步含 portal_token 的登录凭据'
    elif complete:
        status_text = '今日已完成'
    else:
        err = result.get('dian_error') or result.get('wheel_status') or '等待核验'
        status_text = f'待处理（{err}）'

    if result.get('signin_confirmed'):
        amt = reward_amount if _is_int(reward_amount) else result.get('signin_reward_amount')
        sign_text = f'今日已签到（+{amt} 积分）' if _is_int(amt) else '今日已签到'
    elif result.get('logged_in'):
        sign_text = '已登录（签到待核验）'
    else:
        sign_text = '未确认'

    lines = [
        header,
        f'· 状态：{status_text}',
        f'· 签到：{sign_text}',
    ]
    if result.get('wheel_enabled'):
        used = result.get('wheel_used', '未知')
        limit = result.get('wheel_limit', 20)
        parts = [f'{used}/{limit} 次']
        if _is_int(used):
            cost = used * 5
            award = result.get('wheel_award_today')
            if _is_int(award):
                parts.append(f'消耗 {cost} · 奖励 {award} 积分')
            else:
                parts.append(f'消耗 {cost} 积分')
        lines.append('· 转盘：' + '（'.join(parts[:1]) + (f'（{parts[1]}）' if len(parts) > 1 else ''))

    after = result.get('points')
    before = before_points if _is_int(before_points) else result.get('points_before')
    after_str = str(after) if _is_int(after) else '未知'
    change = f'（净变化 {after - before:+d}）' if _is_int(before) and _is_int(after) else ''
    lines.append(f'· 积分：{after_str}{change}')
    return '\n'.join(lines)


def format_dian115_summary(day, uid, result, timestamp, reward_amount=None, before_points=None, label=None):
    title = f'🎬 颠影签到汇总（{day}）'
    block = format_dian115_block(uid, result, reward_amount=reward_amount, before_points=before_points, label=label)
    return _wrap_summary_card(title, [block], timestamp)


def format_dian115_batch_summary(day, blocks, timestamp):
    title = f'🎬 颠影签到汇总（{day}）'
    return _wrap_summary_card(title, blocks, timestamp)


def format_multi_site_summary(day, blocks, timestamp):
    title = f'📋 自定义网站签到汇总（{day}）'
    return _wrap_summary_card(title, blocks, timestamp)
