import importlib.util
import pathlib
import unittest


ROOT = pathlib.Path(__file__).parents[2]
spec = importlib.util.spec_from_file_location(
    'customsitelogin_notification_test',
    ROOT / 'plugins.v3' / 'customsitelogin' / 'notification.py')
notification = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notification)


class Conf:
    def __init__(self, conf_id, name, kind, enabled=True, token='secret'):
        self.id = conf_id
        self.name = name
        self.type = kind
        self.enabled = enabled
        self.config = {'token': token}


class NotificationTests(unittest.TestCase):
    def test_options_use_name_type_key_and_do_not_expose_secrets(self):
        options = notification.channel_options({
            '家庭机器人': Conf('stable-1', '家庭机器人', 'telegram'),
            '停用机器人': Conf('stable-2', '停用机器人', 'telegram', False),
        })
        self.assertEqual(options, [{
            'title': '家庭机器人（Telegram）',
            'value': 'channel:telegram:家庭机器人'}])
        self.assertNotIn('secret', repr(options))

    def test_resolution_uses_id_and_current_renamed_name(self):
        targets, missing = notification.resolve_targets({
            '新名称': Conf('stable-1', '新名称', 'telegram'),
        }, ['stable-1'])
        self.assertEqual(missing, [])
        self.assertEqual(targets[0]['name'], '新名称')
        self.assertEqual(targets[0]['enum_name'], 'Telegram')

    def test_ephemeral_host_ids_do_not_break_name_type_selection(self):
        chosen = 'channel:telegram:家庭机器人'
        first = {'家庭机器人': Conf('random-1', '家庭机器人', 'telegram')}
        second = {'家庭机器人': Conf('random-2', '家庭机器人', 'telegram')}
        self.assertEqual(notification.resolve_targets(first, [chosen])[1], [])
        targets, missing = notification.resolve_targets(second, [chosen])
        self.assertEqual(missing, [])
        self.assertEqual(targets[0]['name'], '家庭机器人')

    def test_missing_selection_does_not_become_broadcast(self):
        targets, missing = notification.resolve_targets({}, ['removed-id'])
        self.assertEqual(targets, [])
        self.assertEqual(missing, ['removed-id'])

    def test_empty_selection_is_preserved_for_default_broadcast(self):
        self.assertEqual(notification.selected_ids(None), [])
        self.assertEqual(notification.selected_ids([]), [])

    def test_multi_account_checkins_become_one_batch_payload(self):
        accounts = [
            {'id':'alpha','name':'测试甲','expected_uid':'100001'},
            {'id':'beta','name':'测试乙','expected_uid':'100002'},
        ]
        results = {
            'alpha': {'data': {'day':'2026-11-17','uid':'100001',
                'checkin_confirmed':True,'checkin_reward_confirmed':True,
                'checkin_reward_amount':2,'checkin_money_before':10,
                'checkin_money_after':12,'checked_at':'09:25'}},
            'beta': {'data': {'day':'2026-11-17','uid':'100002',
                'checkin_confirmed':True,'checkin_reward_confirmed':True,
                'checkin_reward_amount':2,'checkin_money_before':20,
                'checkin_money_after':22,'checked_at':'09:26'}},
        }
        entries = notification.sehuatang_batch_entries(
            accounts, results, '2026-11-17')
        self.assertEqual(len(entries), 2)
        self.assertIn('测试甲', entries[0]['line'])
        self.assertIn('测试乙', entries[1]['line'])

    def test_already_notified_account_is_excluded_from_batch(self):
        accounts = [{'id':'alpha','name':'测试甲','expected_uid':'100001'}]
        results = {'alpha': {'data': {'day':'2026-11-17','uid':'100001',
            'checkin_confirmed':True}}}
        entries = notification.sehuatang_batch_entries(
            accounts, results, '2026-11-17', {('alpha','100001')})
        self.assertEqual(entries, [])

    def test_sehuatang_summary_card_style(self):
        blocks = [
            notification.format_sehuatang_block('账号A', {
                'uid': '100001',
                'logged_in': True,
                'reward_confirmed': True,
                'reward_amount': 1,
                'reward_time': '2026-12-16 04:24',
                'checkin_confirmed': True,
                'checkin_reward_confirmed': True,
                'checkin_reward_amount': 2,
                'checkin_money_after': 1911,
                'checkin_days': 709,
                'checkin_status': 'confirmed',
            }),
            notification.format_sehuatang_block('账号B', {
                'uid': '100002',
                'logged_in': True,
                'reward_confirmed': True,
                'reward_amount': 1,
                'reward_time': '2026-12-16 04:28',
                'checkin_confirmed': True,
                'checkin_reward_confirmed': True,
                'checkin_reward_amount': 2,
                'checkin_money_after': 1111,
                'checkin_days': 365,
                'checkin_status': 'already_signed',
            }),
        ]
        title, body = notification.format_sehuatang_summary(
            '2026-12-16', blocks, '2026-12-16 12:42:30')
        self.assertEqual(title, '🌺 色花堂签到汇总（2026-12-16）')
        self.assertIn('━━━━━━━━━━━━━━━━━━━━━━', body)
        self.assertIn('👤 账号A（UID 100001）', body)
        self.assertIn('· 状态：今日已签到', body)
        self.assertIn('· 登录：每日登录 +1（12-16 04:24 到账）', body)
        self.assertIn('· 金钱：1911（今日 +3） · 累计 709 天', body)
        self.assertIn('👤 账号B（UID 100002）', body)
        self.assertIn('· 金钱：1111（今日 +3） · 累计 365 天', body)
        self.assertTrue(body.endswith('⏱️ 2026-12-16 12:42:30'))

    def test_chiphell_dian115_and_multi_site_summary_cards(self):
        ch_title, ch_body = notification.format_chiphell_summary(
            '2026-12-17', '200001', {
                'logged_in': True,
                'reward_confirmed': True,
                'reward_time': '2026-12-17 09:37',
                'evil': 88,
                'balance_change': 1,
                'total': 120,
            }, '2026-12-17 09:37:10')
        self.assertEqual(ch_title, '🖥️ Chiphell 签到汇总（2026-12-17）')
        self.assertIn('· 登录：每日登录 邪恶指数 +1（12-17 09:37 到账）', ch_body)
        self.assertIn('· 资产：邪恶指数 88（较上次 +1） · 总积分 120', ch_body)

        dn_title, dn_body = notification.format_dian115_summary(
            '2026-12-17', '300001', {
                'logged_in': True,
                'reward_confirmed': True,
                'signin_confirmed': True,
                'signin_reward_amount': 12,
                'wheel_enabled': True,
                'wheel_used': 20,
                'wheel_limit': 20,
                'wheel_award_today': 295,
                'points_before': 1181,
                'points': 1388,
            }, '2026-12-17 09:40:00')
        self.assertEqual(dn_title, '🎬 颠影签到汇总（2026-12-17）')
        self.assertIn('· 签到：今日已签到（+12 积分）', dn_body)
        self.assertIn('· 转盘：20/20 次（消耗 100 · 奖励 295 积分）', dn_body)
        self.assertIn('· 积分：1388（净变化 +207）', dn_body)

        all_title, all_body = notification.format_multi_site_summary(
            '2026-12-17',
            [
                notification.format_chiphell_block('200001', {'logged_in': True, 'evil': 88}),
                notification.format_dian115_block('300001', {'logged_in': True, 'points': 1388}),
            ],
            '2026-12-17 09:45:00')
        self.assertEqual(all_title, '📋 自定义网站签到汇总（2026-12-17）')
        self.assertIn('👤 Chiphell（UID 200001）', all_body)
        self.assertIn('👤 颠影 MADREEL（UID 300001）', all_body)
        self.assertTrue(all_body.endswith('⏱️ 2026-12-17 09:45:00'))

    def test_dian115_multi_account_batch_summary_card(self):
        blocks = [
            notification.format_dian115_block('300001', {
                'logged_in': True, 'reward_confirmed': True,
                'signin_confirmed': True, 'signin_reward_amount': 12,
                'wheel_enabled': True, 'wheel_used': 20, 'wheel_limit': 20,
                'wheel_award_today': 295, 'points_before': 1181, 'points': 1388,
            }),
            notification.format_dian115_block('300002', {
                'logged_in': True, 'reward_confirmed': True,
                'signin_confirmed': True, 'signin_reward_amount': 10,
                'wheel_enabled': True, 'wheel_used': 20, 'wheel_limit': 20,
                'wheel_award_today': 180, 'points_before': 500, 'points': 590,
            }, label='小号'),
        ]
        title, body = notification.format_dian115_batch_summary(
            '2026-12-17', blocks, '2026-12-17 09:45:00')
        self.assertEqual(title, '🎬 颠影签到汇总（2026-12-17）')
        self.assertIn('👤 颠影 MADREEL（UID 300001）', body)
        self.assertIn('👤 小号（UID 300002）', body)
        self.assertIn('━━━━━━━━━━━━━━━━━━━━━━', body)
        self.assertTrue(body.endswith('⏱️ 2026-12-17 09:45:00'))


if __name__ == '__main__':
    unittest.main()
