import importlib.util
import pathlib
import sys
import types
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo


ROOT = pathlib.Path(__file__).parents[2]
PACKAGE = 'customsitelogin_ui_test'
package = types.ModuleType(PACKAGE)
package.__path__ = []
sys.modules[PACKAGE] = package
core = types.ModuleType(PACKAGE + '.core')
core.xianbao = types.SimpleNamespace(HOSTS=('new.xianbao.fun', 'news.xianbao.fun'))
core.SITES = {
    'sehuatang': {'name': '色花堂', 'currency': '金钱', 'balance_field': 'money',
                  'cron': '43 9,21 * * *', 'proxy': True},
    'xianbao': {'name': '线报酷', 'currency': '积分', 'balance_field': 'points',
                'cron': '27 9,21 * * *', 'proxy': False},
    'chiphell': {'name': 'Chiphell', 'currency': '邪恶指数', 'balance_field': 'evil',
                 'cron': '37 9,21 * * *', 'proxy': False},
    'dian115': {'name': '颠影 MADREEL', 'currency': '积分', 'balance_field': 'points',
                'cron': '17 9,21 * * *', 'proxy': False},
}
core.normalise = lambda value: value
core.stamp = lambda value: datetime.fromisoformat(value)
core.daily_history = lambda history, site_id, uid: []
sys.modules[PACKAGE + '.core'] = core
spec = importlib.util.spec_from_file_location(
    PACKAGE + '.ui', ROOT / 'plugins.v3' / 'customsitelogin' / 'ui.py')
ui = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ui)


class PluginStub:
    _sites = ['sehuatang', 'chiphell']
    _uids = {'sehuatang': '100002', 'chiphell': '1'}
    _sehuatang_accounts = [
        {'id': 'alpha', 'name': '测试账号甲', 'expected_uid': '100001',
         'enabled': True, 'legacy': False},
        {'id': 'beta', 'name': '测试账号乙', 'expected_uid': '100002',
         'enabled': True, 'legacy': False},
    ]

    def __init__(self):
        self.data = {
            'sehuatang_account_alpha_last_v1': {
                'checked_at': '2026-11-15T15:43:00+08:00', 'day': '2026-11-15',
                'logged_in': False, 'account_name': '测试账号甲'},
            'sehuatang_account_beta_last_v1': {
                'checked_at': '2026-11-15T22:51:19+08:00', 'day': '2026-11-15',
                'logged_in': True, 'reward_confirmed': True, 'uid': '100002',
                'account_id': 'beta', 'account_name': '测试账号乙',
                'source_label': '测试账号乙 手动 Cookie', 'money': 119},
            'sehuatang_account_beta_balance_v1': {
                'checked_at': '2026-11-15T22:51:19+08:00', 'day': '2026-11-15',
                'uid': '100002', 'money': 119},
        }

    @staticmethod
    def view_state():
        return {'site_id': '', 'section': 'overview', 'days': 7,
                'status': 'all', 'page': 1, 'day': '', 'record_id': ''}

    @staticmethod
    def _now():
        return datetime(2026, 11, 15, 23, 0, tzinfo=ZoneInfo('Asia/Shanghai'))

    @staticmethod
    def source_health():
        return [{'id':'primary','configured':True,'decrypted':True,
                 'uploaded_at':'2026-11-15 22:20:02','message':'已接入 · 解密正常',
                 'site_cookies':{
                     'chiphell':{'count':7,'complete':True},
                     'dian115':{'count':1,'complete':True}}}]

    @staticmethod
    def notification_channel_options():
        return [{'title': '家庭 Telegram（Telegram）', 'value': 'channel-1'}]

    def get_data(self, key):
        return self.data.get(key)


def rendered_text(value):
    if isinstance(value, dict):
        return [str(value['text'])] if 'text' in value else [] + sum(
            (rendered_text(item) for item in value.get('content') or []), [])
    if isinstance(value, list):
        return sum((rendered_text(item) for item in value), [])
    return []


def components(value, name):
    found = []
    if isinstance(value, dict):
        if value.get('component') == name:
            found.append(value)
        for child in value.get('content') or []:
            found.extend(components(child, name))
    elif isinstance(value, list):
        for child in value:
            found.extend(components(child, name))
    return found


class OverviewTests(unittest.TestCase):
    def test_every_manual_account_has_its_own_overview_row(self):
        text = rendered_text(ui.page(PluginStub()))
        self.assertIn('测试账号乙 · UID 100002 · 已启用', text)
        self.assertIn('测试账号甲 · UID 100001 · 已启用', text)
        self.assertIn('奖励已确认', text)
        self.assertIn('2026-11-15T22:51:19+08:00', text)
        self.assertIn('2026-11-15T15:43:00+08:00', text)

    def test_account_editors_are_grid_cards_without_dropdown_arrows(self):
        form, defaults = ui.form(PluginStub())
        panels = [item for item in components(form, 'VExpansionPanels')
                  if 'grid-template-columns' in item.get('props', {}).get('style', '')]
        # 4 个站点均采用统一的账号卡片网格
        self.assertEqual(len(panels), 4)
        self.assertEqual(len(panels[0]['content']), 2)
        titles = components(panels[0], 'VExpansionPanelTitle')
        self.assertTrue(all(title['props'].get('hide-actions') for title in titles))
        self.assertIn('sehuatang_edit_beta_cookie', defaults)
        self.assertIn('sehuatang_edit_beta_delete', defaults)
        self.assertIn('sehuatang_edit_beta_delete_confirm', defaults)

    def test_notification_channels_are_selectable_by_stable_id(self):
        form, defaults = ui.form(PluginStub())
        selects = [item for item in components(form, 'VSelect')
                   if item.get('props', {}).get('model') == 'notification_channels']
        self.assertEqual(len(selects), 1)
        self.assertTrue(selects[0]['props']['multiple'])
        self.assertEqual(selects[0]['props']['items'][0]['value'], 'channel-1')
        self.assertEqual(defaults['notification_channels'], [])

    def test_cookie_ready_does_not_claim_disabled_task_is_enabled(self):
        text = rendered_text(ui.page(PluginStub()))
        self.assertIn('Cookie 已就绪 · 任务未启用', text)
        self.assertIn('CookieCloud 已找到完整登录 Cookie；尚未执行', text)

    def test_overview_has_site_switch_bar_and_no_install_help(self):
        rendered = ui.page(PluginStub())
        text = rendered_text(rendered)
        for label in ('总览', '色花堂', 'Chiphell', '颠影 MADREEL'):
            self.assertIn(label, text)
        self.assertNotIn('安装、升级与备份帮助', text)
        self.assertNotIn('Docker Compose', text)

    def test_dian115_extra_accounts_use_grid_cards_like_sehuatang(self):
        stub = PluginStub()
        stub._dian_extra_accounts = [{'id': 'd2', 'label': '颠影小号', 'uid': '888001'}]
        form, defaults = ui.form(stub)
        panels = [item for item in components(form, 'VExpansionPanels')
                  if 'grid-template-columns' in item.get('props', {}).get('style', '')]
        self.assertEqual(len(panels), 4)
        # 颠影网格含主账号 + 额外账号共 2 张卡片
        self.assertEqual(len(panels[2]['content']), 2)
        self.assertIn('已绑定账号：颠影小号（UID 888001）', rendered_text(panels[2]))
        self.assertIn('dian115_extra_delete_888001', defaults)


if __name__ == '__main__':
    unittest.main()
