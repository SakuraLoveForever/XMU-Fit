"""Notification commands never send with offline controller or reveal write-only keys."""
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import Mock, patch
from controller import Bridge

class NotificationBridgeTests(TestCase):
    def setUp(self):
        self.bridge=Bridge.__new__(Bridge)
        self.bridge.offline=False
        self.bridge.app=NS()
        self.hub=Mock(settings=dict(pushplus=False,windows=False,email=False,serverchan=False,sound=False))
        self.bridge.f=NS(channel_hub=self.hub,prepare_channels=Mock())
        self.bridge.snapshot=Mock(return_value={"ok":True})

    def test_new_channels_are_configured_without_echoing_keys(self):
        value=dict(email=True,smtp=dict(host="smtp.example.test",password="fixture-password"),serverchan=True,sendkey="SCT-fixture")
        result=self.bridge.dispatch(dict(action="channels_save",values=value))
        self.assertEqual(result,{"ok":True})
        self.assertEqual(self.hub.configure.call_args.kwargs['smtp'],value['smtp'])
        self.assertEqual(self.hub.configure.call_args.kwargs['sendkey'],value['sendkey'])

    def test_clear_one_channel_and_reveal_refused(self):
        for name in ('email','serverchan'):
            self.bridge.dispatch(dict(action="notification_clear_credentials",channel=name))
            self.hub.clear_credentials.assert_called_with(name)
        for field in ('password','sendkey','smtp_password'):
            self.assertIn('error',self.bridge.reveal_secret(dict(action='secret_reveal',field=field),browser=False))

    def test_offline_test_and_retry_are_rejected_before_provider(self):
        self.bridge.offline=True
        for channel in ('email','serverchan'):
            for action in ('notification_test','notification_retry'):
                with self.assertRaises(ValueError):self.bridge.dispatch(dict(action=action,channel=channel))
        self.hub.test.assert_not_called()
        self.hub.retry.assert_not_called()

    def test_saved_channel_test_requires_confirmation(self):
        with patch('tkinter.messagebox.askyesno',return_value=False):
            self.bridge.dispatch(dict(action='notification_test',channel='email'))
        self.hub.test.assert_not_called()
        with patch('tkinter.messagebox.askyesno',return_value=True):
            self.bridge.dispatch(dict(action='notification_test',channel='serverchan'))
        self.hub.test.assert_called_once_with('serverchan')
