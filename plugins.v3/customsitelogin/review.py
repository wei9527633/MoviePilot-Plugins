"""Account-scoped actions and the evening reconciliation job."""
from . import checkin, core, notification, retry, dian115


def targets(plugin):
    for site in plugin._sites:
        if site == 'sehuatang':
            for account in plugin._sehuatang_accounts:
                if account.get('enabled') and not account.get('legacy'):
                    yield site, account['id'], account['expected_uid'], account['name']
        else:
            yield site, '', plugin._uids.get(site), core.SITES[site]['name']
            if site == 'dian115':
                pinned = plugin.get_data('dian115_extra_uids_v1') or {}
                for entry in plugin._dian_extra_accounts:
                    uid = entry.get('uid') or pinned.get(entry['id'])
                    yield site, entry['id'], uid, entry['label']


def current(plugin, site, aid, uid, now):
    today = now.date().isoformat()
    if site == 'sehuatang':
        key = 'checkin_success' if plugin._checkin_enabled else 'success'
        row = plugin.get_data(plugin._account_state_key(aid, key))
        done = checkin.done_today if plugin._checkin_enabled else core.done_today
        if done(row, now, uid):
            return row, True
        row = plugin.get_data(plugin._account_state_key(aid, 'last'))
    elif aid:
        row = (plugin.get_data('dian115_extra_success_v1') or {}).get(uid or aid)
    else:
        row = plugin.get_data(site + '_success_v1')
        if not core.done_today(row, now, uid):
            row = plugin.get_data(site + '_last_v1')
    if not row or row.get('day') != today or (row.get('uid') and row['uid'] != uid):
        return {}, False
    return row, bool(site != 'sehuatang' and core.done_today(row, now, uid))


def run_one(plugin, site, aid, *, verify=False, manual=False, notify=False):
    if not plugin.get_state() or not any((s, a) == (site, aid) for s, a, _, _ in targets(plugin)):
        return {'success': False, 'message': '账号不存在或已停用'}
    if site == 'sehuatang':
        return plugin._run_sehuatang_account(aid, submit_checkin=not verify and plugin._checkin_enabled,
                                             manual=manual, verify_only=verify, notify=notify)
    if site == 'dian115':
        return plugin._run_dian115(verify_only=verify, notify=notify, account_id=aid)
    return plugin.run_site(site, verify_only=verify or (manual and site == 'chiphell'), notify=notify and not verify)


def reconcile(plugin, site, aid, uid, now):
    row, done = current(plugin, site, aid, uid, now)
    if done:
        return row, True
    if site == 'xianbao':
        # The adapter always verifies the account before any submission.
        run_one(plugin, site, aid)
        return current(plugin, site, aid, plugin._uids.get(site), now)
    if site == 'chiphell':
        # Visiting a forum can award the login credit. Respect its reward window.
        run_one(plugin, site, aid)
        return current(plugin, site, aid, uid or plugin._uids.get(site), now)
    if site == 'sehuatang' and not plugin._checkin_enabled:
        run_one(plugin, site, aid)
        return current(plugin, site, aid, uid, now)
    probe = run_one(plugin, site, aid, verify=True)
    data = probe.get('data') or {}
    if not data.get('logged_in') or data.get('day') != now.date().isoformat():
        return data or row, False
    if uid and data.get('uid') != uid:
        return {}, False
    if site == 'sehuatang':
        if data.get('checkin_confirmed'):
            return data, True
        if data.get('checkin_site_state') != 'unsigned':
            return data, False
        state = plugin.get_data(plugin._account_state_key(aid, 'retry')) or {}
        if retry.gate(state, plugin._now(), uid) != 'ready':
            return row or data, False
    else:
        if data.get('reward_confirmed'):
            return data, True
        if not aid:
            state = plugin.get_data('dian115_retry_v1') or {}
            if (state.get('status') != 'credentials'
                    and dian115.retry_due(state, plugin._now(), uid) != 'ready'):
                return data, False
        if data.get('dian_error') or (data.get('signin_confirmed') and data.get('wheel_status') != 'ready'):
            return data, False
    if plugin._now().date() != now.date():
        return data, False
    outcome = run_one(plugin, site, aid)
    result = outcome.get('data') or {}
    if result.get('skipped'):
        return current(plugin, site, aid, uid, now)
    return result or row or data, bool(outcome.get('success'))


def evening(plugin):
    now = plugin._now()
    today = now.date().isoformat()
    generation = plugin._generation
    if not plugin.get_state() or plugin.get_data('evening_done_v3') == today:
        return
    blocks = []
    wins = 0
    for site, aid, uid, name in targets(plugin):
        if plugin._generation != generation or plugin._now().date() != now.date():
            return
        try:
            row, ok = (reconcile if plugin._evening else current)(plugin, site, aid, uid, now)
            if site == 'sehuatang':
                block = notification.format_sehuatang_block('色花堂 · ' + name, row)
            elif site == 'xianbao':
                block = core.xianbao.block(row)
            elif site == 'dian115':
                block = notification.format_dian115_block(uid, row, label=('颠影 · ' if aid else '') + name)
            else:
                block = notification.format_chiphell_block(uid, row)
            if not row:
                block = name + ' · 今日暂无有效记录'
        except Exception as exc:
            block, ok = name + ' · 核验未完成（' + type(exc).__name__ + '）', False
        blocks.append(block)
        wins += int(ok)
    if plugin._generation != generation or plugin._now().date() != now.date():
        return
    if blocks and plugin._notify and plugin._daily_summary:
        blocks.append(f'已完成 {wins} · 待处理 {len(blocks) - wins}')
        title, body = notification.format_multi_site_summary(today, blocks, core.display_time(plugin._now().isoformat()))
        if not plugin._send_checkin_chat(title, body):
            return
    plugin.save_data('evening_done_v3', today)
