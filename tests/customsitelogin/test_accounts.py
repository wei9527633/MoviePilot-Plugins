import importlib.util
import pathlib
import sys
import types
import unittest


ROOT = pathlib.Path(__file__).parents[2]
PACKAGE = 'customsitelogin_accounts_pkg'
pkg = types.ModuleType(PACKAGE)
pkg.__path__ = [str(ROOT / 'plugins.v3' / 'customsitelogin')]
sys.modules[PACKAGE] = pkg

MODULE = ROOT / 'plugins.v3' / 'customsitelogin' / 'accounts.py'
SPEC = importlib.util.spec_from_file_location(PACKAGE + '.accounts', MODULE)
accounts = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(accounts)


class AccountConfigTests(unittest.TestCase):
    def test_legacy_account_is_preserved(self):
        data = {'sites': {'sehuatang': {'expected_uid': '123'}}}
        result = accounts.load_sehuatang_accounts(data)
        self.assertEqual(result[0]['id'], 'default')
        self.assertTrue(result[0]['legacy'])

    def test_empty_accounts_list_keeps_legacy_uid(self):
        data = {'sites': {'sehuatang': {'expected_uid': '123', 'accounts': []}}}
        result = accounts.load_sehuatang_accounts(data)
        self.assertEqual(result[0]['id'], 'default')

    def test_multiple_accounts_are_isolated(self):
        data = {'sites': {'sehuatang': {'accounts': [
            {'id': 'home', 'name': '家里账号', 'expected_uid': '123',
             'sources': [{'type': 'mp', 'label': '家里浏览器'}]},
            {'id': 'work', 'name': '备用账号', 'expected_uid': '456',
             'sources': [{'type': 'custom', 'label': '备用浏览器',
                          'key': 'abcde12345', 'password': 'secret'}]},
        ]}}}
        result = accounts.load_sehuatang_accounts(data)
        self.assertEqual([item['id'] for item in result], ['home', 'work'])
        self.assertNotIn('password', accounts.public_account(result[1]))

    def test_duplicate_or_invalid_ids_are_rejected(self):
        data = {'sites': {'sehuatang': {'accounts': [
            {'id': 'A', 'expected_uid': '123', 'sources': [{'type': 'mp'}]},
            {'id': 'a', 'expected_uid': '456', 'sources': [{'type': 'mp'}]},
        ]}}}
        with self.assertRaises(ValueError):
            accounts.load_sehuatang_accounts(data)

    def test_custom_source_requires_complete_secret(self):
        data = {'sites': {'sehuatang': {'accounts': [
            {'id': 'one', 'expected_uid': '123',
             'sources': [{'type': 'custom', 'key': 'abcde'}]},
        ]}}}
        with self.assertRaises(ValueError):
            accounts.load_sehuatang_accounts(data)

    def test_accounts_cannot_share_the_mp_source(self):
        data = {'sites': {'sehuatang': {'accounts': [
            {'id': 'one', 'expected_uid': '123', 'sources': [{'type': 'mp'}]},
            {'id': 'two', 'expected_uid': '456', 'sources': [{'type': 'mp'}]},
        ]}}}
        with self.assertRaises(ValueError):
            accounts.load_sehuatang_accounts(data)

    def test_resolved_sources_never_share_keys(self):
        account = {'legacy': False, 'sources': [
            {'type': 'mp', 'label': 'A'},
            {'type': 'custom', 'label': 'B', 'key': 'samekey', 'password': 'two'},
        ]}
        with self.assertRaises(ValueError):
            accounts.resolve_sources(account, mp_key='samekey', mp_password='one')

    def test_manual_cookie_is_parsed_without_public_exposure(self):
        cookie = 'abc_saltkey=salt; abc_auth=secret; other=value'
        data = {'sites': {'sehuatang': {'accounts': [
            {'id': 'manual', 'expected_uid': '123', 'sources': [
                {'type': 'manual', 'label': '手动 Cookie', 'cookie': cookie}
            ]},
        ]}}}
        account = accounts.load_sehuatang_accounts(data)[0]
        resolved = accounts.resolve_sources(account, mp_key='', mp_password='')
        candidate = accounts.manual_candidate(resolved[0], __import__('datetime').datetime.now())
        self.assertEqual({row['name'] for row in candidate['cookies']},
                         {'abc_saltkey', 'abc_auth', 'other'})
        self.assertNotIn('cookie', accounts.public_account(account))

    def test_incomplete_manual_cookie_is_rejected(self):
        with self.assertRaises(ValueError):
            accounts.parse_manual_cookie('abc_auth=secret')

    def test_chiphell_and_dian_manual_cookie_rules(self):
        self.assertEqual(len(accounts.parse_site_cookie(
            'chh_saltkey=salt; chh_auth=secret', 'chiphell')), 2)
        self.assertEqual(accounts.parse_site_cookie(
            'portal_token=secret', 'dian115')[0]['domain'], 'm.dian115.com')
        with self.assertRaises(ValueError):
            accounts.parse_site_cookie('other=value', 'dian115')

    def test_delete_removes_only_selected_account_and_cookie(self):
        data = {'sites': {'sehuatang': {'accounts': [
            {'id': 'one', 'expected_uid': '123', 'sources': [
                {'type': 'manual', 'cookie': 'a_saltkey=x; a_auth=secret'}]},
            {'id': 'two', 'expected_uid': '456', 'sources': [
                {'type': 'manual', 'cookie': 'b_saltkey=y; b_auth=keep'}]},
        ]}}}
        updated = accounts.remove_sehuatang_account(data, 'one')
        self.assertEqual([item['id'] for item in
                          updated['sites']['sehuatang']['accounts']], ['two'])
        self.assertNotIn('secret', repr(updated))
        self.assertIn('keep', repr(updated))
        self.assertEqual(len(data['sites']['sehuatang']['accounts']), 2)

    def test_deleting_last_account_does_not_restore_legacy_pin(self):
        data = {'sites': {'sehuatang': {'expected_uid': '999', 'accounts': [
            {'id': 'only', 'expected_uid': '123', 'sources': [
                {'type': 'manual', 'cookie': 'a_saltkey=x; a_auth=secret'}]},
        ]}}}
        updated = accounts.remove_sehuatang_account(data, 'only')
        self.assertEqual(accounts.load_sehuatang_accounts(updated), [])
        self.assertEqual(updated['sites']['sehuatang']['expected_uid'], '0')


if __name__ == '__main__':
    unittest.main()
