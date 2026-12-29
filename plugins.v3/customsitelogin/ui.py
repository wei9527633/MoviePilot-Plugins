"""Native MP layouts. Data pages use PageRender events, not FormRender bindings."""
import hashlib
import json
import math
from datetime import datetime, timedelta
from . import core

ENDPOINT = 'plugin/CustomSiteLogin/view'
PAGE_SIZE = 10
MUTED = 'opacity:.68;font-size:12px;line-height:1.6;'
COLORS = {'success':'#2ea87b','failed':'#e46e73','unconfirmed':'#d9a74b','pending':'#8492a6'}
MARKET_URL = 'https://github.com/wei9527633/MoviePilot-Plugins'
PRIVATE_PATH = '/config/plugins/CustomSiteLogin/sources.json'


def node(component, content=None, text=None, **props):
    result = {'component': component}
    if content is not None:result['content'] = content
    if text is not None:result['text'] = str(text)
    if props:result['props'] = props
    return result


def button(text, params, *, active=False, icon=None, variant=None):
    props = {'variant': variant or ('tonal' if active else 'text'), 'size':'small', 'style':'text-transform:none;letter-spacing:0;'}
    if icon:props['prepend-icon'] = icon
    result = node('VBtn', text=text, **props)
    result['events'] = {'click': {'api': ENDPOINT, 'method':'POST', 'params':params}}
    return result


def badge(label, state):
    return node('span', text=label, style=f'display:inline-block;color:{COLORS.get(state,COLORS["pending"])};font-size:12px;font-weight:600;line-height:1.5;white-space:normal;')


def value(primary, secondary=None, *, tone=None):
    primary = '—' if primary is None else str(primary)
    children = [node('div',text=primary,style='font-weight:600;font-variant-numeric:tabular-nums;'+('color:'+tone+';' if tone else ''))]
    if secondary:children.append(node('div',text=secondary,style=MUTED))
    return node('div',content=children)


def table(headers, rows, *, label):
    def cell(v, tag):
        props={'style':'padding:13px 14px;text-align:left;vertical-align:top;border-bottom:1px solid rgba(var(--v-theme-on-surface),.08);'+('font-weight:500;opacity:.70;font-size:12px;white-space:nowrap;' if tag=='th' else 'font-size:13px;line-height:1.6;')}
        return node(tag,content=[v] if isinstance(v,dict) else None,text=None if isinstance(v,dict) else ('—' if v is None else v),**props)
    body=[node('tr',content=[cell(v,'td') for v in row]) for row in rows]
    if not body:body=[node('tr',content=[node('td',text='此筛选条件下没有记录',colspan=len(headers),style='padding:32px;text-align:center;opacity:.65;')])]
    return node('div',content=[node('table',content=[node('thead',content=[node('tr',content=[cell(h,'th') for h in headers])]),node('tbody',content=body)],style='width:100%;border-collapse:collapse;',**{'aria-label':label})],style='overflow-x:auto;border:1px solid rgba(var(--v-theme-on-surface),.10);border-radius:8px;')


def state_of(row, today=None):
    if not row or (today and row.get('day') != today):return 'pending','今日待执行' if today else '尚未执行'
    if row.get('site_id') == 'xianbao':
        return ('success' if row.get('reward_confirmed') else 'unconfirmed' if row.get('logged_in') else 'failed',
                core.xianbao.describe(row))
    if not row.get('logged_in'):
        if row.get('dian_error') == 'NoCookieCloudSession':
            return 'failed','未找到可用 Cookie'
        if any(item.get('status') in ('uid_mismatch', 'AccountMismatch') for item in row.get('attempts', [])):
            return 'failed','UID 不一致'
        return 'failed','登录未通过'
    if row.get('site_id') == 'dian115':
        if row.get('reward_confirmed'):return 'success','签到与所选任务已确认'
        return 'unconfirmed','已登录 · 签到或转盘待完成'
    if row.get('checkin_status')=='unsigned':return 'unconfirmed','今日未签到'
    if row.get('checkin_status')=='failed':
        recognition=row.get('checkin_recognition') or {}
        if recognition and not row.get('checkin_captcha_submissions'):
            if recognition.get('submission_blocked'):return 'unconfirmed','登录成功 · 验证码提交被拦截'
            if recognition.get('accepted') is False and not recognition.get('verification_started'):return 'unconfirmed','登录成功 · 识别不足，未提交签到'
            return 'unconfirmed','登录成功 · 验证码提交未确认'
        return 'unconfirmed','登录成功 · 签到失败'
    if row.get('checkin_reward_confirmed'):return 'success','登录与签到奖励已确认'
    if row.get('checkin_confirmed'):return 'success','已签到 · 新增奖励待核验'
    if row.get('reward_confirmed'):return 'success','奖励已确认'
    return 'unconfirmed','登录成功 · 奖励待确认'


def record_id(row):
    return hashlib.sha256(json.dumps(row,sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()[:16]


def base_params(view, **updates):
    params={key:view[key] for key in
            ['site_id','account_id','section','days','status','page','day','record_id']
            if key in view}
    params.update(updates)
    return params


def pages(rows, view):
    total=len(rows);last=max(1,math.ceil(total/PAGE_SIZE));page=min(last,max(1,int(view.get('page') or 1)))
    return rows[(page-1)*PAGE_SIZE:page*PAGE_SIZE],page,last,total


def pager(view, page, last, total):
    items=[node('span',text=f'共 {total} 条 · 第 {page}/{last} 页',style=MUTED)]
    if page>1:items.append(button('上一页',base_params(view,page=page-1,record_id='')))
    if page<last:items.append(button('下一页',base_params(view,page=page+1,record_id='')))
    return node('div',content=items,style='display:flex;align-items:center;justify-content:flex-end;gap:8px;padding:12px 0;flex-wrap:wrap;')


def source_cards(sources):
    cards=[]
    for i,source in enumerate(sources):
        okay=source.get('decrypted',False)
        title='来源 A · MP 已有配置' if source['id']=='primary' else '来源 B · 可选备用来源'
        content=[node('div',text=title,style='font-weight:600;margin-bottom:6px;'),badge(source['message'],'success' if okay else 'pending' if source.get('remote') or not source.get('configured') else 'failed'),
                 node('div',text='最近本地上传：'+(source.get('uploaded_at') or '暂无上传'),style=MUTED),
                 node('p',text='自动读取 MP 原有 CookieCloud 配置，无需在这里重复填写。' if source['id']=='primary' else '这份来源由本插件独立保存，只在换 KEY / 加密密码时更新。',style=MUTED)]
        site_cookies = source.get('site_cookies') or {}
        if site_cookies:
            labels = []
            for site_id, name in (('chiphell', 'Chiphell'), ('dian115', '颠影'), ('xianbao', '线报酷')):
                status = site_cookies.get(site_id) or {}
                labels.append('{}：{}（{} 条）'.format(
                    name, ('找到登录 Cookie，待站点核验' if status.get('complete')
                           else '未找到登录 Cookie'),
                    status.get('count', 0)))
            content.insert(-1, node('div', text='；'.join(labels), style=MUTED))
        cards.append(node('VCol',content=[node('VCard',content=[node('VCardText',content=content)],variant='outlined',style='height:100%;')],cols=12,md=6))
    return node('VRow',content=cards,style='margin-bottom:16px;')


def code_block(title, text):
    """Render a dependency-free code block that is easy to select and copy."""
    return node('div', content=[
        node('div', text=title, style='font-size:12px;font-weight:600;margin:0 0 6px;'),
        node('pre', text=text, style=(
            'margin:0 0 14px;padding:12px 14px;border-radius:8px;overflow-x:auto;'
            'white-space:pre-wrap;overflow-wrap:anywhere;user-select:all;cursor:text;'
            'font:12px/1.65 ui-monospace,SFMono-Regular,Consolas,monospace;'
            'background:rgba(var(--v-theme-on-surface),.06);'
            'border:1px solid rgba(var(--v-theme-on-surface),.10);')),
    ])


def deployment_help():
    """Concise in-product deployment guide; code blocks remain client-copyable."""
    compose = 'environment:\n  PLUGIN_MARKET: ' + MARKET_URL
    backup = (
        "docker exec moviepilot sh -lc '\n"
        "stamp=$(date +%Y%m%d-%H%M%S)\n"
        "src=/config/plugins/CustomSiteLogin/sources.json\n"
        "dst=/config/plugins/CustomSiteLogin/backup-$stamp\n"
        "mkdir -p \"$dst\"\n"
        "[ ! -f \"$src\" ] || cp -a \"$src\" \"$dst/sources.json\"\n"
        "echo \"$dst\"\n'"
    )
    return node('details', content=[
        node('summary', text='安装、升级与备份帮助（代码可复制）',
             style='cursor:pointer;font-size:14px;font-weight:600;padding:12px 0;'),
        node('VAlert', text=(
            '推荐使用插件库安装。v1.8.0 已兼容 MoviePilot 自带的 numpy 2.5.x，'
            '不需要也不应在 /opt/venv 中手工升级 numpy。'),
             type='info', variant='tonal', density='compact',
             style='line-height:1.7;margin:0 0 14px;'),
        code_block('插件库地址', MARKET_URL),
        code_block('Docker Compose', compose),
        node('ol', content=[
            node('li', text='重新创建 MoviePilot 容器，进入插件市场刷新并安装或升级。'),
            node('li', text='首次配置先关闭总开关，填写自己的 Cookie/UID 后再启用。'),
            node('li', text='如需沿用已有凭据，备份后手动将 sources.json 放到以下路径。'),
        ], style='font-size:13px;line-height:1.9;padding-left:22px;margin:0 0 14px;'),
        code_block('凭据文件路径', PRIVATE_PATH),
        code_block('升级前备份', backup),
        node('p', text=(
            '复制提示：单击代码块后按 Ctrl+C；手机端长按复制。sources.json 含 Cookie，'
            '禁止上传到 GitHub、发送给他人或放入普通插件目录。'),
             style=MUTED + 'margin:0 0 8px;'),
    ], style=(
        'margin:4px 0 20px;padding:0 14px 10px;'
        'border:1px solid rgba(var(--v-theme-on-surface),.10);border-radius:8px;'))


def form(plugin):
    def col(child, md=12):
        return node('VCol', content=[child], cols=12, md=md, style='min-width:0;padding-top:6px;padding-bottom:6px;')

    def field(model, label, **extra):
        hint = extra.pop('hint', '')
        children = [node('VTextField', model=model, label=label, variant='outlined',
                         density='comfortable', **{'hide-details': True, **extra})]
        if hint:
            children.append(node('p', text=hint, style=MUTED + 'margin:4px 0 0;'))
        return node('div', content=children, style='padding-top:4px;margin-bottom:8px;')

    def switch(model, label, hint=''):
        children = [node('VSwitch', model=model, label=label, color='primary', **{'hide-details': True})]
        if hint:
            children.append(node('p', text=hint, style=MUTED + 'margin:2px 0 0;'))
        return node('div', content=children, style='margin-bottom:10px;')

    def note(text, kind='info'):
        return node('VAlert', text=text, type=kind, variant='tonal', density='compact',
                    style='line-height:1.5;margin-bottom:10px;')

    def section(title, subtitle, children):
        heading = [node('h3', text=title, style='font-size:16px;font-weight:600;margin:0 0 4px;'),
                   node('p', text=subtitle, style='opacity:.72;font-size:12px;line-height:1.5;margin:0 0 12px;')]
        return node('VCard', content=[node('VCardText', content=heading + children, style='padding:16px 18px;')],
                    variant='outlined', style='margin-bottom:14px;')

    def schedule(site_id):
        spec = core.SITES[site_id]
        defaults[site_id + '_cron'] = spec['cron']
        defaults[site_id + '_proxy'] = spec['proxy']
        return node('VExpansionPanels', content=[node('VExpansionPanel', content=[
            node('VExpansionPanelTitle', text='定时与代理'),
            node('VExpansionPanelText', content=[node('VRow', content=[
                col(field(site_id + '_cron', 'Cron 表达式（北京时间）',
                          hint='默认 ' + spec['cron'] + '（每天 ' + {'sehuatang':'09:43 / 21:43','chiphell':'09:37 / 21:37','dian115':'09:17 / 21:17','xianbao':'09:27 / 21:27'}[site_id] + '）'), md=6),
                col(switch(site_id + '_proxy', '使用 MP 系统代理',
                           '色花堂建议开启代理' if site_id == 'sehuatang' else '关闭则直连本站'), md=6),
            ])]),
        ], value=site_id)], style='margin-top:8px;')

    defaults = {'enabled': False, 'enabled_sites': [s for s in core.SITES if s != 'xianbao'], 'notify': False,
                'mac_key': '', 'mac_password': '', 'sehuatang_checkin': False, 'dian115_wheel': False,
                'dian115_run_once': False, 'dian115_signin_mode': 'normal',
                'sehuatang_manual_id': '', 'sehuatang_manual_name': '',
                'sehuatang_manual_uid': '', 'sehuatang_manual_cookie': '',
                'xianbao_cookie_host': core.xianbao.HOSTS[0],
                'xianbao_source_mode': 'mp', 'xianbao_manual_uid': '', 'xianbao_manual_cookie': '',
                'chiphell_source_mode': 'mp', 'chiphell_manual_uid': '',
                'chiphell_manual_cookie': '', 'dian115_source_mode': 'mp',
                'dian115_manual_uid': '', 'dian115_manual_cookie': '',
                'dian115_manual_add_name': '', 'dian115_manual_add_uid': '',
                'dian115_manual_add_cookie': '', 'dian115_extra_accounts': ''}
    dian_extra_accounts = getattr(plugin, '_dian_extra_accounts', [])
    for acct in dian_extra_accounts:
        if acct.get('uid'):
            defaults['dian115_extra_delete_' + str(acct['uid'])] = False
    uids = getattr(plugin, '_uids', {})
    sehuatang_accounts = getattr(plugin, '_sehuatang_accounts', [])
    manual_status = plugin.get_data('manual_account_update_status_v1') or {}
    manual_feedback = note(
        str(manual_status.get('message') or '') +
        ((' · ' + str(manual_status.get('at'))) if manual_status.get('at') else ''),
        'success' if manual_status.get('success') else 'error') if manual_status else node('div')

    account_panels = []
    for account in sehuatang_accounts:
        if not account.get('enabled') or account.get('legacy'):
            continue
        prefix = 'sehuatang_edit_' + account['id'] + '_'
        defaults.update({prefix + 'name': '', prefix + 'uid': '', prefix + 'cookie': '',
                         prefix + 'delete': False, prefix + 'delete_confirm': ''})
        account_panels.append(node('VExpansionPanel', content=[
            node('VExpansionPanelTitle', content=[
                node('VChip', text='已绑定账号：' + account['name'] +
                     '（UID ' + account['expected_uid'] + '）', variant='tonal', size='small'),
                node('span', text='编辑', style='margin-left:10px;color:rgb(var(--v-theme-primary));font-size:13px;font-weight:600;'),
            ], **{'hide-actions':True}, style='min-height:48px;'),
            node('VExpansionPanelText', content=[
                node('VRow', content=[
                    col(field(prefix + 'name', '新显示名称（留空不改）', autocomplete='off',
                              hint='当前：' + account['name']), md=6),
                    col(field(prefix + 'uid', '新数字 UID（留空不改）', autocomplete='off',
                              hint='当前：' + account['expected_uid']), md=6),
                ]),
                field(prefix + 'cookie', '新完整 Cookie（留空不改）', autocomplete='off',
                      hint='保存后写入私密文件，不回显旧值。'),
                node('VDivider', style='margin:10px 0;'),
                node('VRow', content=[
                    col(node('VCheckbox', model=prefix + 'delete', label='删除这个账号',
                             color='error', **{'hide-details':True}), md=4),
                    col(field(prefix + 'delete_confirm', '确认标识：' + account['id'],
                              autocomplete='off', hint='勾选删除时须填写上方标识'), md=8),
                ]),
            ]),
        ]))
    account_editor = node(
        'VExpansionPanels', content=account_panels, multiple=True,
        style='display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:10px;margin-bottom:12px;align-items:start;') if account_panels else node(
            'VChip', text='尚未绑定色花堂账号', variant='tonal', size='small',
            style='margin-bottom:12px;')

    def site_credential_panel(site_id, cookie_hint):
        chiphell = site_id == 'chiphell'
        status = plugin.get_data(site_id + '_manual_update_status_v1') or {}
        feedback = note(
            str(status.get('message') or '') +
            ((' · ' + str(status.get('at'))) if status.get('at') else ''),
            'success' if status.get('success') else 'error') if status else node('div')
        raw_uid = uids.get(site_id)
        has_uid = raw_uid not in (None, '', '0')
        chip_label = f'已绑定账号：主账号（UID {raw_uid}）' if has_uid else '主账号：尚未绑定 UID'
        return node('VExpansionPanel', content=[
            node('VExpansionPanelTitle', content=[
                node('VChip', text=chip_label, variant='tonal', size='small'),
                node('span', text='编辑', style='margin-left:10px;color:rgb(var(--v-theme-primary));font-size:13px;font-weight:600;'),
            ], **{'hide-actions': True}, style='min-height:48px;'),
            node('VExpansionPanelText', content=[
                node('VSelect', model=site_id + '_source_mode', label='Cookie 来源',
                     items=[{'title':'CookieCloud 自动选择','value':'mp'},
                            {'title':'手动输入 Cookie','value':'manual'}],
                     variant='outlined', density='comfortable',
                     **{'hide-details':True}, style='margin-bottom:12px;'),
                *([node('VSelect', model='xianbao_cookie_host', label='手动 Cookie 来源域名',
                        items=list(core.xianbao.HOSTS), variant='outlined', density='comfortable',
                        hint='仅在填写新 Cookie 时生效。CookieCloud 自动按域名选择。', **{'persistent-hint': True},
                        style='margin-bottom:12px;')] if site_id == 'xianbao' else []),
                node('VRow', content=[
                    col(field(site_id + '_manual_uid', '数字 UID（可留空自动识别）', autocomplete='off',
                              hint='手动模式须填 UID。自动模式首次遇到多个会话须先指定 UID' if not chiphell else '留空可在站点页点击读取 UID'), md=6),
                    col(field(site_id + '_manual_cookie', '完整 Cookie（手动模式必填）',
                              autocomplete='off', hint=cookie_hint), md=6),
                ]),
                feedback,
            ]),
        ], value=site_id + '-credential')

    site_select = node('VSelect', model='enabled_sites', label='启用的签到网站',
                       multiple=True, chips=True,
                       items=[{'title': site['name'], 'value': key} for key, site in core.SITES.items()],
                       variant='outlined', density='comfortable',
                       **{'closable-chips': True, 'hide-details': True})
    basic = section('1 · 基础设置', '选择启用站点并开启总开关，保存后生效。', [
        node('VRow', content=[
            col(switch('enabled', '开启自动签到（总开关）', '错过首轮计划时间且当日无记录时自动补跑'), md=6),
            col(site_select, md=6),
        ], align='center'),
    ])
    sehuatang = section('2 · 色花堂', '手动多账号 Cookie，登录后按开关执行验证码签到。', [
        account_editor,
        node('VExpansionPanels', content=[node('VExpansionPanel', content=[
            node('VExpansionPanelTitle', text='+ 添加或更新色花堂账号'),
            node('VExpansionPanelText', content=[
                node('VRow', content=[
                    col(field('sehuatang_manual_id', '账号标识', autocomplete='off',
                              hint='英文/数字，如 main、acc2'), md=6),
                    col(field('sehuatang_manual_name', '显示名称', autocomplete='off',
                              hint='界面与通知标签'), md=6),
                ]),
                node('VRow', content=[
                    col(field('sehuatang_manual_uid', '数字 UID', autocomplete='off',
                              hint='资料页 uid= 后的数字'), md=6),
                    col(field('sehuatang_manual_cookie', '完整 Cookie', autocomplete='off',
                              hint='保存后不回显'), md=6),
                ]),
                manual_feedback,
            ]),
        ], value='manual-account')], style='margin-bottom:10px;'),
        switch('sehuatang_checkin', '开启验证码签到', '关闭时仅核验登录与每日登录奖励'),
        schedule('sehuatang'),
    ])
    grid_style = 'display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,300px),1fr));gap:10px;margin-bottom:12px;align-items:start;'
    chiphell = section('3 · Chiphell', '访问领取每日登录奖励并核验流水。', [
        node('VExpansionPanels', content=[site_credential_panel('chiphell', '需包含 *_saltkey 与 *_auth')],
             multiple=True, style=grid_style),
        schedule('chiphell'),
    ])
    dian_extra_status = plugin.get_data('dian115_extra_update_status_v1') or {}
    dian_extra_feedback = note(
        str(dian_extra_status.get('message') or '') +
        ((' · ' + str(dian_extra_status.get('at'))) if dian_extra_status.get('at') else ''),
        'success' if dian_extra_status.get('success') else 'error') if dian_extra_status else node('div')
    dian_extra_uids = plugin.get_data('dian115_extra_uids_v1') or {}
    dian_account_panels = [site_credential_panel('dian115', '需包含 portal_token')]
    for acct in dian_extra_accounts:
        acct_uid = str(acct.get('uid') or dian_extra_uids.get(acct['id']) or '待识别')
        panel_content = [
            node('p', text='已绑定额外账号，保存后自动按 UID 核验。', style=MUTED + 'margin:0 0 8px;'),
        ]
        if acct.get('uid'):
            panel_content.append(
                switch('dian115_extra_delete_' + str(acct['uid']),
                       '删除这个账号', '开启后点击保存移除此额外账号')
            )
        dian_account_panels.append(node('VExpansionPanel', content=[
            node('VExpansionPanelTitle', content=[
                node('VChip', text=f"已绑定账号：{acct['label']}（UID {acct_uid}）",
                     variant='tonal', size='small'),
                node('span', text='编辑', style='margin-left:10px;color:rgb(var(--v-theme-primary));font-size:13px;font-weight:600;'),
            ], **{'hide-actions': True}, style='min-height:48px;'),
            node('VExpansionPanelText', content=panel_content),
        ]))
    dian_account_editor = node(
        'VExpansionPanels', content=dian_account_panels, multiple=True, style=grid_style)
    dian = section('4 · 颠影 MADREEL', '支持主副多账号签到及每日转盘补足 20 次。', [
        dian_account_editor,
        node('VExpansionPanels', content=[node('VExpansionPanel', content=[
            node('VExpansionPanelTitle', text='+ 添加或更新颠影额外账号'),
            node('VExpansionPanelText', content=[
                node('VRow', content=[
                    col(field('dian115_manual_add_name', '显示名称', autocomplete='off',
                              hint='如 小号'), md=6),
                    col(field('dian115_manual_add_uid', '数字 UID', autocomplete='off',
                              hint='防串号校验'), md=6),
                ]),
                field('dian115_manual_add_cookie', '完整 Cookie', autocomplete='off',
                      hint='需包含 portal_token；保存后不回显'),
                dian_extra_feedback,
            ]),
        ], value='dian-add-account')], style='margin-bottom:20px;'),
        node('VRow', content=[
            col(node('VSelect', model='dian115_signin_mode', label='签到模式',
                     items=[{'title':'普通签到','value':'normal'},{'title':'幸运签到','value':'lucky'}],
                     variant='outlined', density='comfortable', **{'hide-details':True}), md=6),
        ], style='margin-top:6px;margin-bottom:6px;'),
        node('VRow', content=[
            col(switch('dian115_wheel', '每日转盘补足 20 次', '每次 5 积分，最多 20 次'), md=6),
            col(switch('dian115_run_once', '保存后立即签到一次', '后台执行主副账号签到与转盘，触发后自动复位'), md=6),
        ], style='margin-top:2px;margin-bottom:4px;'),
        schedule('dian115'),
    ])
    xian = section('5 · 线报酷', 'new.xianbao.fun / news.xianbao.fun · 两个域名共用每日签到记录。', [
        note('任选一个域名登录并同步 CookieCloud，在「基础与计划」启用线报酷。插件只使用适用于该域名的 Cookie。首次核验自动绑定 UID，若两个域名登录了不同账号，请指定目标 UID。'),
        node('VExpansionPanels', content=[site_credential_panel('xianbao', '请选择复制 Cookie 时使用的域名，保存后不回显')],
             multiple=True, style=grid_style),
        schedule('xianbao'),
    ])
    channel_options = plugin.notification_channel_options()
    defaults.update(dual_cloud=True, evening_review=True, daily_summary=True, proof_keep_days=30)
    notifications = section('6 · 通知与每日查漏', '通过 MoviePilot 渠道推送卡片式汇总通知。', [
        node('VRow', content=[
            col(switch('notify', '推送执行结果', '多账号结果合并为卡片消息'), md=6),
            col(node('VSelect', model='notification_channels', label='通知渠道（留空走默认规则）',
                     items=channel_options, multiple=True, chips=True,
                     variant='outlined', density='comfortable',
                     **{'closable-chips':True, 'hide-details':True,
                        'no-data-text':'未读取到已启用的通知渠道'}), md=6),
        ], align='center'),
        node('VRow', content=[
            col(switch('evening_review', '22:30 查漏补签', '跳过已完成账号，先复核再决定是否补签'), md=6),
            col(switch('daily_summary', '22:30 每日汇总', '需开启结果通知，汇总所有已启用账号'), md=6),
        ]),
    ])
    maintenance = section('7 · 凭据与存储', '仅适用于选择 CookieCloud 的主账号。手动 Cookie 独立保存。', [
        switch('dual_cloud', '自动读取两个 CookieCloud 来源',
               '内置服务开启时，同时读取已配置的独立服务。按上传时间从新到旧核对登录和 UID，关闭后沿用 MoviePilot 默认来源。'),
        node('VRow', content=[
            col(field('proof_keep_days', '签到凭证保留天数', type='number', min=0, max=3650,
                      hint='默认 30 天，每天 03:15 清理过期余额截图。填 0 关闭清理。')),
        ]),
    ])
    defaults['notification_channels'] = list(
        getattr(plugin, '_notification_channel_ids', []))
    return [node('VContainer', content=[basic, sehuatang, chiphell, dian, xian, notifications, maintenance],
                 fluid=True, style='padding:4px 2px;max-width:100%;')], defaults


def account_calendar(plugin, view, site, account, now):
    from . import daily as report
    aid, uid = account.get('id', ''), account.get('uid')
    today = now.date()
    stats = report.statistics(account['history'], site, uid, today)
    count = stats['observed']
    rate = f"{stats['wins'] / count:.0%}" if count else '—'
    earned = stats['earned']
    gain = f"{earned:+d} {core.SITES[site]['currency']}" if earned is not None else '—'
    last = account.get('last') or {}
    label = report.health(site, last)
    retry_key = (f'sehuatang_account_{aid}_retry_v1' if site == 'sehuatang' and aid != 'default'
                 else site + '_retry_v1')
    state = {} if site == 'dian115' and aid else (plugin.get_data(retry_key) or {})
    if state.get('day') != today.isoformat() or state.get('uid') != str(uid or ''):
        state = {}
    if state.get('failure_kind') in report.PAUSES:
        label = report.PAUSES[state['failure_kind']]
    due = state.get('next_retry_at') or '暂无'
    if stats['days'].get(today, {}).get('ok') and site == 'sehuatang':
        label, due = '今日已签到', '暂无'
    metrics = [
        value(str(stats['streak']) + ' 天', '连续签到' if site != 'chiphell' else '连续领取'),
        value(rate, f"本月成功率 · {stats['wins']}/{count} 天"),
        value(gain, '本月已确认收益'),
    ]
    first = today - timedelta(days=29)
    days = [node('span', text=day, style=MUTED + 'text-align:center;') for day in '一二三四五六日']
    days.extend(node('span') for _ in range(first.weekday()))
    for offset in range(30):
        when = first + timedelta(days=offset)
        entry = stats['days'].get(when)
        tone, mark = ('secondary', '·') if not entry else ('success', '✓') if entry['ok'] else ('warning', '!')
        stamp = when.isoformat()
        cell = button(f'{when.day} {mark}', base_params(view, account_id=aid, days=0, day=stamp,
                      section='runs', status='all', page=1, record_id=''), variant='tonal')
        cell['props'].update(color=tone, title=stamp, disabled=not entry,
                             style='min-width:0;padding:0;font-variant-numeric:tabular-nums;letter-spacing:0;'
                                   + ('outline:1px solid currentColor;' if when == today else ''))
        days.append(cell)
    controls = []
    if plugin.get_state() and site in plugin._sites:
        for action, text, icon in [
                ('verify_account', '只读核验', 'mdi-eye-outline'),
                ('run_account', '手动补签' if site != 'chiphell' else '领取奖励', 'mdi-play-circle-outline')]:
            if site == 'sehuatang' and not plugin._checkin_enabled and action == 'run_account':
                text = '核验登录'
            controls.append(button(text, base_params(view, account_id=aid, action=action),
                                   icon=icon, variant='tonal' if action == 'run_account' else 'text'))
    hint = {'sehuatang': '登录与签到奖励', 'chiphell': '登录奖励', 'dian115': '签到积分，不含转盘', 'xianbao': '按签到回执记录积分'}[site]
    return node('VCard', content=[node('VCardText', content=[
        node('div', content=[node('strong', text=account.get('name') or '主账号'), *controls],
             style='display:flex;gap:6px;align-items:center;flex-wrap:wrap;'),
        node('div', text=label, style='font-size:13px;margin:6px 0 12px;'),
        node('div', content=metrics, style='display:grid;grid-template-columns:repeat(3,1fr);gap:8px;'),
        node('div', text='近 30 天 · ' + first.strftime('%m/%d') + ' – ' + today.strftime('%m/%d'),
             style='margin:14px 0 6px;font-weight:600;'),
        node('div', content=days, style='display:grid;grid-template-columns:repeat(7,minmax(0,1fr));gap:4px;'),
        node('div', text='✓ 已完成　! 未确认　· 无记录　点日期查看日志', style=MUTED + 'margin-top:8px;'),
        node('div', text='按有记录的日期统计，每日仅计一次' + hint, style=MUTED),
        node('div', text='最近成功 ' + (stats['last'] or '暂无') + '　下次重试 ' + due,
             style=MUTED + 'margin-top:6px;'),
    ], style='padding:14px;')], variant='outlined', style='min-width:0;')


def page(plugin):
    view=plugin.view_state();now=plugin._now();today=now.date().isoformat();sources=plugin.source_health()

    def newest(rows):
        valid=[]
        for row in rows:
            if not isinstance(row,dict):continue
            try:valid.append((core.stamp(row.get('checked_at')),core.normalise(row)))
            except (ValueError,TypeError):continue
        return max(valid,key=lambda pair:pair[0])[1] if valid else {}

    summaries=[]
    for key,spec in core.SITES.items():
        accounts_view=[]
        if key=='sehuatang':
            configured=[account for account in getattr(plugin,'_sehuatang_accounts',[])
                        if account.get('enabled') and not account.get('legacy')]
            for account in configured:
                prefix='sehuatang_' if account['id']=='default' else 'sehuatang_account_'+account['id']+'_'
                account_history=plugin.get_data(prefix+'history_v1') or []
                account_last=core.normalise(plugin.get_data(prefix+'last_v1')) or {}
                account_balance=core.normalise(plugin.get_data(prefix+'balance_v1')) or {}
                accounts_view.append({'id':account['id'],'name':account['name'],
                                      'uid':account['expected_uid'],'last':account_last,
                                      'history':account_history,'balance':account_balance})
            if accounts_view:
                history=[row for account in accounts_view for row in account['history']]
                last=newest([account['last'] for account in accounts_view])
                balance=newest([account['balance'] for account in accounts_view])
            else:
                last=core.normalise(plugin.get_data(key+'_last_v1')) or {}
                history=plugin.get_data(key+'_history_v1') or []
                balance=plugin.get_data(key+'_balance_v1') or {}
        else:
            last=core.normalise(plugin.get_data(key+'_last_v1')) or {}
            history=plugin.get_data(key+'_history_v1') or []
            balance=plugin.get_data(key+'_balance_v1') or {}
        status,label=state_of(last,today)
        summaries.append({'id':key,'spec':spec,'last':last,'history':history,
                          'status':status,'label':label,'balance':balance,
                          'accounts':accounts_view,
                          'latest_account_name':last.get('account_name') or ''})
    # Build account-level overview rows (used by both top counters and overview table)
    all_rows=[]
    for summary in summaries:
        if summary['id']=='sehuatang' and summary['accounts']:
            for account in summary['accounts']:
                account_status,account_label=state_of(account['last'],today)
                all_rows.append(dict(summary,last=account['last'],history=account['history'],
                                     balance=account['balance'],status=account_status,
                                     label=account_label,account_id=account['id'],
                                     account_uid=account['uid'],
                                     latest_account_name=account['name']))
        elif summary['id']=='dian115':
            primary_uid = plugin._uids.get('dian115') or summary['last'].get('uid') or ''
            all_rows.append(dict(summary, account_id='', account_uid=primary_uid,
                                 latest_account_name=('主账号' if getattr(plugin, '_dian_extra_accounts', []) else '')))
            extra_success = plugin.get_data('dian115_extra_success_v1') or {}
            extra_history = plugin.get_data('dian115_extra_history_v1') or []
            extra_uids = plugin.get_data('dian115_extra_uids_v1') or {}
            for acct in getattr(plugin, '_dian_extra_accounts', []):
                e_uid = str(acct.get('uid') or extra_uids.get(acct['id']) or '')
                e_key = e_uid or acct['id']
                e_last = extra_success.get(e_key) or {}
                e_hist = [
                    r for r in extra_history
                    if (e_uid and str(r.get('uid') or '') == e_uid) or r.get('account_id') == acct['id']
                ]
                if not e_last and e_hist:
                    e_last = e_hist[-1]
                e_status, e_label = state_of(e_last, today)
                e_bal = {'points': e_last.get('points'), 'day': e_last.get('day', '暂无有效记录')}
                all_rows.append(dict(summary, last=e_last, history=e_hist,
                                     balance=e_bal, status=e_status, label=e_label,
                                     account_id=acct['id'], account_uid=e_uid,
                                     latest_account_name=acct['label']))
        else:
            all_rows.append(dict(summary,account_id='',account_uid=''))

    enabled_rows=[x for x in all_rows if x['id'] in plugin._sites]
    metrics=[
        ('已启用账号',len(enabled_rows)),
        ('今日已达标',sum(x['status']=='success' for x in enabled_rows)),
        ('今日待确认',sum(x['status']=='unconfirmed' for x in enabled_rows)),
        ('今日异常',sum(x['status']=='failed' for x in enabled_rows)),
    ]

    cc_ok=any(s.get('decrypted',False) for s in sources)
    cc_remote=any(s.get('remote') for s in sources)
    cc_text=('CookieCloud 远程' if cc_remote else
             f'CookieCloud {"正常" if cc_ok else "异常"} {sum(s.get("decrypted", False) for s in sources)}/{len(sources)}')
    cc_color='info' if cc_remote else ('success' if cc_ok else 'warning')
    header=node('div',content=[
        node('div',content=[
            node('div',text='站点自动签到',style='font-size:20px;font-weight:650;letter-spacing:-.2px;'),
            node('div',text='北京时间 · '+now.strftime('%Y-%m-%d %H:%M:%S'),style=MUTED),
        ]),
        node('VChip',text=cc_text,color=cc_color,variant='tonal',size='small'),
    ],style='display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:0 0 14px;')

    counters=node('VRow',content=[node('VCol',content=[node('VCard',content=[node('VCardText',content=[node('div',text=title,style=MUTED),node('div',text=number,style='font-size:24px;font-weight:650;font-variant-numeric:tabular-nums;margin-top:2px;')],style='padding:12px 14px;')],variant='tonal')],cols=6,md=3) for title,number in metrics],style='margin-bottom:14px;')

    site_tabs=[button('总览',{'site_id':'','account_id':'','section':'overview','page':1,'status':'all','record_id':'','day':''},active=not view['site_id'],icon='mdi-view-dashboard-outline')]
    for key,spec in core.SITES.items():
        site_tabs.append(button(spec['name'],{'site_id':key,'account_id':'','section':'daily','page':1,'status':'all','record_id':'','day':''},active=view['site_id']==key))
    nav_bar=node('div',content=site_tabs,style='display:flex;align-items:center;gap:6px;flex-wrap:wrap;padding:0 0 12px;margin-bottom:14px;border-bottom:1px solid rgba(var(--v-theme-on-surface),.10);')

    children=[header,counters,nav_bar]
    if not view['site_id']:
        rows=sorted(all_rows,key=lambda x:(0 if x['status']=='failed' else 1,
                                           x['spec']['name'],x.get('latest_account_name','')))
        display,p,last,total=pages(rows,view);table_rows=[]
        for item in display:
            spec=item['spec'];latest=item['last'];balance=item['balance']
            enabled_label='已启用' if item['id'] in plugin._sites else '未启用'
            cookie_ready=any((source.get('site_cookies') or {}).get(item['id'],{}).get('complete')
                             for source in sources)
            if item['id'] not in plugin._sites and cookie_ready:
                enabled_label='Cookie 已就绪 · 任务未启用'
            if item['latest_account_name']:
                enabled_label=item['latest_account_name']+' · UID '+str(item.get('account_uid') or '未知')+' · '+enabled_label
            source_label='来源：'+latest.get('source_label','未取得有效 Cookie')
            if not latest and cookie_ready:
                source_label='CookieCloud 已找到完整登录 Cookie；尚未执行'
            elif item['id'] == 'chiphell' and not latest:
                source_label='尚未执行；首次检查后显示登录结果'
            table_rows.append([value(spec['name'],enabled_label),badge(item['label'],item['status']),
                value(balance.get(spec['balance_field']),spec['currency']+' · '+balance.get('day','暂无有效记录')),
                value(latest.get('checked_at'),source_label),
                button('查看记录',base_params(view,site_id=item['id'],account_id=item.get('account_id',''),
                       section='daily',page=1,status='all',day='',record_id=''),icon='mdi-arrow-right')])
        children += [table(['站点','今日状态','最近有效余额','最近检查',''],table_rows,label='站点总览'),pager(view,p,last,total)]
    else:
        item=next(x for x in summaries if x['id']==view['site_id']);spec=item['spec']
        selected_account=None
        site_account_tabs=[]
        if item['id']=='sehuatang' and len(item['accounts'])>1:
            site_account_tabs.append(button('全部账号',base_params(view,account_id='',page=1,record_id=''),active=not view.get('account_id')))
            for acct in item['accounts']:
                site_account_tabs.append(button(acct['name'],base_params(view,account_id=acct['id'],page=1,record_id=''),active=view.get('account_id')==acct['id']))
        elif item['id']=='dian115' and getattr(plugin, '_dian_extra_accounts', []):
            site_account_tabs.append(button('主账号',base_params(view,account_id='',page=1,record_id=''),active=not view.get('account_id')))
            for acct in getattr(plugin, '_dian_extra_accounts', []):
                site_account_tabs.append(button(acct['label'],base_params(view,account_id=acct['id'],page=1,record_id=''),active=view.get('account_id')==acct['id']))

        if item['id']=='sehuatang' and view.get('account_id'):
            selected_account=next((account for account in item['accounts']
                                   if account['id']==view['account_id']),None)
            if selected_account:
                account_status,account_label=state_of(selected_account['last'],today)
                item=dict(item,last=selected_account['last'],history=selected_account['history'],
                          balance=selected_account['balance'],status=account_status,
                          label=account_label,accounts=[selected_account])
        elif item['id']=='dian115' and view.get('account_id'):
            extra_acct = next((a for a in getattr(plugin, '_dian_extra_accounts', []) if a['id'] == view['account_id']), None)
            if extra_acct:
                extra_success = plugin.get_data('dian115_extra_success_v1') or {}
                extra_history = plugin.get_data('dian115_extra_history_v1') or []
                extra_uids = plugin.get_data('dian115_extra_uids_v1') or {}
                e_uid = str(extra_acct.get('uid') or extra_uids.get(extra_acct['id']) or '')
                e_hist = [
                    r for r in extra_history
                    if (e_uid and str(r.get('uid') or '') == e_uid) or r.get('account_id') == extra_acct['id']
                ]
                e_last = extra_success.get(e_uid or extra_acct['id']) or (e_hist[-1] if e_hist else {})
                e_status, e_label = state_of(e_last, today)
                e_bal = {'points': e_last.get('points'), 'day': e_last.get('day', '暂无有效记录')}
                selected_account = {'id': extra_acct['id'], 'name': extra_acct['label'], 'uid': e_uid}
                item = dict(item, last=e_last, history=e_hist, balance=e_bal, status=e_status, label=e_label)
        history=item['history'];balance=item['balance']
        page_title=spec['name']+(' · '+selected_account['name'] if selected_account else '')
        run_btn=button('执行全部账号',base_params(view,action='run_site_now'),icon='mdi-play-circle-outline',variant='tonal')
        title_right = [button('刷新', base_params(view), icon='mdi-refresh')]
        if item['id']=='sehuatang' and len(item['accounts']) > 1 and not selected_account:
            title_right.append(run_btn)
        if item['id']=='chiphell':
            title_right.append(button('读取 UID',base_params(view,action='read_chiphell_profile'),icon='mdi-account-search-outline',variant='outlined'))
        children += [node('div',content=[
            node('div',content=[node('h2',text=page_title,style='font-size:19px;margin:0;'),badge(item['label'],item['status'])],style='display:flex;align-items:center;gap:12px;flex-wrap:wrap;'),
            node('div',content=title_right,style='display:flex;align-items:center;gap:8px;flex-wrap:wrap;'),
        ],style='display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap;margin:2px 0 10px;')]
        manual_notice=getattr(plugin,'_manual_run_notice',None)
        if (manual_notice and manual_notice.get('site_id')==item['id'] and
                (not view.get('account_id') or manual_notice.get('account_id')==view['account_id'])):
            children.append(node('VAlert',text=manual_notice['text'],type='info',variant='tonal',density='compact',style='margin-bottom:10px;'))
        if item['id']=='chiphell':
            lookup = getattr(plugin, '_chiphell_profile_result', None)
            if lookup:
                children.append(node('div',text=lookup['message'],style='font-size:12px;margin:0 0 10px;color:'+COLORS['success' if lookup['ok'] else 'failed']+';'))
        if site_account_tabs:
            children.append(node('div',content=site_account_tabs,style='display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin:0 0 10px;'))
        if view['section'] == 'daily':
            if item['id'] == 'sehuatang':
                cards = list(item['accounts'])
            else:
                cards = [dict(selected_account or {'name': '主账号', 'id': '', 'uid': plugin._uids.get(item['id'])},
                              history=history, last=item['last'])]
            if cards:
                children.append(node('div', content=[account_calendar(plugin, view, item['id'], a, now) for a in cards],
                    style='display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr));gap:12px;margin:0 0 14px;'))
            else:
                children.append(node('VAlert', text='尚未配置启用的账号，请先在设置中添加。', type='info', variant='tonal'))
        children += [node('div',text=f'最近有效余额：积分 {balance.get("total", "—")} · {spec["currency"]} {balance.get(spec["balance_field"], "—")}（{balance.get("day", "暂无记录")}）',style=MUTED+'margin:0 0 12px;'),
                     node('div',content=[button('每日变化',base_params(view,section='daily',page=1,day='',record_id=''),active=view['section']=='daily',icon='mdi-chart-timeline-variant'),button('执行日志',base_params(view,section='runs',page=1,day='',record_id=''),active=view['section']=='runs',icon='mdi-format-list-bulleted')],style='display:flex;gap:8px;border-bottom:1px solid rgba(var(--v-theme-on-surface),.12);padding:0 0 10px;margin-bottom:10px;'),filters(view)]
        if item['id'] in ('chiphell','sehuatang'):
            budget_key=(f'sehuatang_account_{selected_account["id"]}_retry_v1'
                        if selected_account else item['id']+'_retry_v1')
            budget_uid=selected_account['uid'] if selected_account else plugin._uids.get(item['id'])
            budget=plugin.get_data(budget_key) or {}
            if budget.get('day')==today and budget.get('uid')==budget_uid:
                labels={'done':'已成功，今日停止','waiting':'等待重试','waiting_reward':'登录成功，等待奖励','waiting_window':'未到预计领取窗口，不消耗次数','running':'正在执行','exhausted':'已达上限，次日再试','blocked':'今日停止','ready':'待执行'}
                text=f'今日尝试 {budget.get("attempts",0)}/5 · '+labels.get(budget.get('status'),'待核验')
                if budget.get('last_error'):text+='；上次原因：'+budget['last_error']
                elif budget.get('last_reason'):text+='；说明：'+budget['last_reason']
                if budget.get('next_retry_at'):text+='；下次尝试：'+budget['next_retry_at']
                if item['id']=='chiphell' and budget.get('reward_window_estimate'):text+='（领取窗口依据历史记录保守估算）'
                children.append(node('VAlert',text=text,type='success' if budget.get('status')=='done' else 'info',variant='tonal',style='margin-bottom:16px;line-height:1.7;'))
        cutoff=(now.date()-timedelta(days=view['days']-1)).isoformat() if view['days'] else ''
        if view['section']=='daily':
            if item['id']=='sehuatang' and item['accounts']:
                daily=[]
                for account in item['accounts']:
                    account_daily=core.daily_history(
                        account['history'],'sehuatang',account['uid'])
                    for row in account_daily:
                        row.update(account_id=account['id'],account_name=account['name'],uid=account['uid'])
                    daily.extend(account_daily)
                daily.sort(key=lambda row:str(row.get('checked_at') or row.get('day') or ''),reverse=True)
            else:
                daily=core.daily_history(history,item['id'],selected_account['uid'] if selected_account else plugin._uids.get(item['id']))
            rows=[r for r in daily if (not cutoff or r['day']>=cutoff) and (view['status']=='all' or matches('failed' if not r['logged_in'] else 'success' if r['reward_status'].startswith('已确认') else 'unconfirmed',view['status']))]
            display,p,last,total=pages(rows,view);rendered=[]
            for row in display:
                def delta(number, previous):
                    if not isinstance(number,int):return '尚无比较基准'
                    label='变化 '+f'{number:+d}'
                    if previous:
                        gap=(datetime.fromisoformat(row['day'])-datetime.fromisoformat(previous)).days
                        label+=' · 较 '+previous+('（跨日累计）' if gap>1 else '')
                    return label
                st='failed' if not row['logged_in'] else 'success' if row['reward_status'].startswith('已确认') else 'unconfirmed'
                day_secondary=f'{row["attempts_count"]} 次执行'
                if row.get('account_name'):day_secondary=row['account_name']+' · '+day_secondary
                rendered.append([value(row['day'],day_secondary),value(row['total'],delta(row['total_change'],row.get('previous_total_observed_day'))),value(row['balance'],delta(row['balance_change'],row.get('previous_observed_day'))),
                    badge('曾登录，最近未通过' if row['logged_in'] and row['latest_failed'] else '登录成功' if row['logged_in'] else '登录未通过','failed' if row['latest_failed'] else st),
                    badge(row['reward_status'],'success' if st=='success' else 'pending'),button('查看当天',base_params(view,section='runs',account_id=row.get('account_id',view.get('account_id','')),day=row['day'],page=1,status='all',record_id=''))])
            headers=['日期','总积分',spec['currency'],'登录','登录奖励','']
            if item['id']=='dian115':
                headers=['日期','积分余额','登录','签到与转盘','']
                for rendered_row in rendered:rendered_row.pop(1)
            if item['id']=='sehuatang':
                headers.insert(-1,'签到奖励')
                for rendered_row,day_row in zip(rendered,display):
                    events=[r for r in history if r.get('day')==day_row['day']
                            and r.get('uid')==day_row.get('uid',plugin._uids.get('sehuatang'))
                            and (not day_row.get('account_id') or r.get('account_id')==day_row['account_id'])
                            and r.get('checkin_status')]
                    confirmed=[r for r in events if r.get('checkin_reward_confirmed')]
                    signed=[r for r in events if r.get('checkin_confirmed')]
                    label='已确认 +'+str(confirmed[-1]['checkin_reward_amount']) if confirmed else '已签到，金额待核验' if signed else '今日未签到' if events and events[-1].get('checkin_status')=='unsigned' else '签到失败' if events else '尚无签到记录'
                    rendered_row.insert(-1,badge(label,'success' if confirmed else 'unconfirmed' if signed else 'failed' if events else 'pending'))
            children += [table(headers,rendered,label='每日积分变化'),pager(view,p,last,total),
                node('p',text=('变化按相邻有效观测日计算；签到和转盘完成状态以站点返回为准。本次积分变化可能包含其他操作，不等同于转盘净收益。' if item['id']=='dian115' else '签到奖励按回执记录，未返回积分时留空。' if item['id']=='xianbao' else '变化按相邻有效观测日计算；缺测日期不记作 0。余额变化可能包含其他操作，登录 +1 单独以站点奖励记录核验。'),style=MUTED)]
        else:
            def when(row):
                try:return core.stamp(row.get('checked_at'))
                except (TypeError,ValueError):return datetime.min.replace(tzinfo=core.TZ)
            ordered=sorted(history,key=when,reverse=True)
            rows=[r for r in ordered if (not cutoff or str(r.get('checked_at',''))[:10]>=cutoff) and (not view['day'] or str(r.get('checked_at',''))[:10]==view['day']) and (view['status']=='all' or matches(state_of(r)[0],view['status']))]
            display,p,last,total=pages(rows,view);rendered=[]
            if view['day']:children.append(node('div',content=[node('span',text='正在查看 '+view['day'],style=MUTED),button('清除日期',base_params(view,day='',page=1,record_id=''))],style='display:flex;align-items:center;gap:8px;'))
            for row in display:
                st,label=state_of(row);normal=core.normalise(row)
                rendered.append([normal.get('checked_at'),badge(label,st),value(row.get('source_label','未取得有效来源'),normal.get('source_update')),
                                 value(row.get(spec['balance_field']),spec['currency']),button('详情',base_params(view,record_id=record_id(row)),icon='mdi-text-box-search-outline')])
            children += [table(['检查时间','结果','Cookie 来源','观测余额',''],rendered,label='执行日志'),pager(view,p,last,total)]
            selected=next((r for r in rows if record_id(r)==view['record_id']),None)
            if selected:
                normal=core.normalise(selected);st,label=state_of(selected)
                details=[node('div',content=[node('h3',text='执行详情',style='font-size:16px;margin:0;'),button('收起',base_params(view,record_id=''))],style='display:flex;justify-content:space-between;align-items:center;'),
                         node('div',text=normal.get('checked_at',''),style=MUTED),badge(label,st),node('p',text='奖励核验：'+(('已签到' if item['id']=='xianbao' else '签到与所选任务已确认' if item['id']=='dian115' else '已确认 +1，'+(normal.get('reward_time') or '')) if selected.get('reward_confirmed') else '尚未取得当天奖励的完整证据'),style='font-size:13px;line-height:1.7;'),
                         node('p',text='执行路径：'+plugin._details(selected),style='font-size:13px;line-height:1.8;overflow-wrap:anywhere;')]
                if item['id'] == 'chiphell' and not selected.get('reward_confirmed'):
                    reason = core.SITES['chiphell']['adapter'].REWARD_REASONS.get(selected.get('reward_reason'))
                    if reason:
                        details.append(node('p', text=reason + '；站内最近奖励时间：' + (normal.get('reward_time') or '未取得'), style=MUTED))
                if item['id'] == 'dian115':
                    details += [node('p', text='签到：'+('今日已确认' if selected.get('signin_confirmed') else '未确认')+
                        '；转盘：'+str(selected.get('wheel_used','未知'))+'/'+str(selected.get('wheel_limit',20))+
                        '；本轮完成：'+str(selected.get('wheel_completed_this_run',0))+' 次', style='font-size:13px;line-height:1.8;'),
                        node('p', text='本轮积分：'+str(selected.get('points_before','未知'))+' → '+str(selected.get('points','未知'))+
                        '；转盘状态：'+{'complete':'今日次数已完成','ready':'待执行','insufficient_points':'积分不足，已停止','price_changed':'价格变化，已停止','submission_uncertain':'上次提交结果不明，已停止','attempt_limit':'已达本地提交上限','invalid_status':'站点次数未通过核验'}.get(selected.get('wheel_status'),'未确认')+
                        ('；只读核验，未提交签到或抽奖' if selected.get('read_only') else ''), style=MUTED)]
                    if selected.get('dian_error'):
                        details.append(node('p', text='未完成原因：'+selected['dian_error'], style=MUTED))
                    if selected.get('dian_retry_status'):
                        retry_text = ('今日补跑：{}/{} 轮；状态：{}'.format(
                            selected.get('dian_retry_attempt', 0),
                            selected.get('dian_retry_limit', 20),
                            {'waiting':'等待 10 分钟后重试', 'running':'正在补跑',
                             'done':'已完成', 'blocked':'今日停止',
                             'exhausted':'已达补跑上限'}.get(
                                 selected.get('dian_retry_status'), '未确认')))
                        if selected.get('dian_next_retry_at'):
                            retry_text += '；下次：' + selected['dian_next_retry_at']
                        details.append(node('p', text=retry_text,
                                            style=MUTED+'line-height:1.8;'))
                if selected.get('checkin_status'):
                    label='已确认签到金钱 +'+str(selected.get('checkin_reward_amount')) if selected.get('checkin_reward_confirmed') else '站点显示已签到，新增奖励待核验' if selected.get('checkin_confirmed') else '签到失败：'+str(selected.get('checkin_failure_reason') or selected.get('checkin_error_type','未取得完整证据'))
                    details += [node('p',text='签到：'+label,style='font-size:13px;line-height:1.8;'),node('p',text='签到前后金钱：'+str(selected.get('checkin_money_before','—'))+' → '+str(selected.get('checkin_money_after','—'))+'；累计签到 '+str(selected.get('checkin_days','—'))+' 天；验证码：'+', '.join(selected.get('checkin_captcha_types') or []),style=MUTED)]
                if selected.get('checkin_retry_attempt'):
                    text=('手动补签 · ' if selected.get('checkin_manual') else '') + f'自动尝试 {selected["checkin_retry_attempt"]}/5 次'
                    if selected.get('checkin_failure_reason'):text+='；失败原因：'+selected['checkin_failure_reason']
                    text+='；下次尝试：'+(selected.get('checkin_next_retry_at') or '今日停止')
                    details.append(node('p',text=text,style=MUTED+'line-height:1.8;'))
                recognition=selected.get('checkin_recognition') or {}
                if recognition:
                    text=f'图形识别：提示目标 {recognition.get("target_count","未知")} 个，背景候选 {recognition.get("candidate_count","未知")} 个；'+('已提交校验' if selected.get('checkin_captcha_submissions') else '未提交校验')
                    details.append(node('p',text=text,style=MUTED+'line-height:1.8;'))
                if selected.get('login_retry_attempt'):
                    text=f'本日第 {selected["login_retry_attempt"]}/5 次；'+str(selected.get('login_retry_reason') or '')+'；下次检查：'+(selected.get('login_next_retry_at') or '今日停止')
                    details.append(node('p',text=text,style=MUTED+'line-height:1.8;'))
                children.append(node('VCard',content=[node('VCardText',content=details)],variant='outlined',style='margin-top:18px;'))
    children.append(node('div',text='记录保留：每站最近 180 天，最多 240 次执行。切换视图和筛选不会修改历史。',style=MUTED+'margin-top:16px;'))
    return [node('VContainer',content=children,fluid=True,style='padding:6px 0;max-width:100%;')]


def matches(state, selected):
    return (state in ['success','unconfirmed']) if selected=='success' else state==selected


def filters(view, overview=False):
    controls=[]
    if not overview:
        controls += [button(label,base_params(view,days=days,page=1,day='',record_id=''),active=view['days']==days) for label,days in [('近 7 天',7),('近 30 天',30),('全部日期',0)]]
        controls.append(node('span',text='·',style='opacity:.35;padding:0 4px;'))
    controls += [button(label,base_params(view,status=status,page=1,record_id=''),active=view['status']==status) for label,status in [('全部','all'),('登录成功','success'),('登录失败','failed'),('奖励待确认','unconfirmed')]]
    return node('div',content=controls,style='display:flex;align-items:center;gap:5px;flex-wrap:wrap;margin:10px 0 16px;')
