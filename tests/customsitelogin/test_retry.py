import importlib.util
import pathlib
import unittest


MODULE = pathlib.Path(__file__).parents[2] / 'plugins.v3' / 'customsitelogin' / 'retry.py'
SPEC = importlib.util.spec_from_file_location('customsitelogin_retry', MODULE)
retry = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(retry)


class FailureReasonTests(unittest.TestCase):
    def test_account_rejection_mentions_cookie_or_uid(self):
        reason = retry.failure_reason({
            'logged_in': False,
            'attempts': [{'status': 'account_not_verified'}],
        })
        self.assertIn('Cookie', reason)
        self.assertIn('UID', reason)
        self.assertIn('未提交验证码', reason)

    def test_network_failure_is_distinguished(self):
        reason = retry.failure_reason({
            'logged_in': False,
            'attempts': [{'status': 'ProxyError'}],
        })
        self.assertIn('代理和网络', reason)


if __name__ == '__main__':
    unittest.main()
