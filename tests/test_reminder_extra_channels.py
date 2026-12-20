"""Email and Server Chan retain the original official-order reminder guards."""
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock
import sqlite3
from reminders import ReminderService
from orders import OrderSnapshot
import test_reminder_delivery_guard as fixture


class ExtraReminderTests(TestCase):
    setUp=fixture.ReminderDeliveryGuardTests.setUp

    def test_new_channels_persist_and_each_send_once(self):
        calls=[]
        self.service.extra_sender=lambda *args:calls.append(args)
        self.service.configure(True,15,False,False,email=True,serverchan=True)
        self.service.check(self.book,now=self.clock[0])
        self.service.check(self.book,now=self.clock[0])
        self.assertEqual([a[0] for a in calls],['email','serverchan'])
        restarted=ReminderService(self.service.path)
        try:
            self.assertTrue(restarted.email)
            self.assertTrue(restarted.serverchan)
        finally:restarted.close()

    def test_cancelled_expired_or_disabled_never_sends(self):
        self.service.configure(True,15,False,False,email=True,serverchan=True)
        self.service.extra_sender=Mock()
        self.book.fetch_orders.return_value=OrderSnapshot((replace(self.order,state='cancelled'),),True,1)
        self.service.check(self.book,now=self.clock[0])
        self.service.extra_sender.assert_not_called()
        self.assertEqual(self.service.delivery_guard(self.metadata,'email'),'terminal')
        self.service.configure(False,15,False,False,email=True,serverchan=True)
        self.assertEqual(self.service.delivery_guard(self.metadata,'serverchan'),'disabled')

    def test_legacy_database_migrates_without_enabling_new_channels(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/'old.db'
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE reminder_extra_settings(id INTEGER PRIMARY KEY,wechat INTEGER,system INTEGER)')
                db.execute('INSERT INTO reminder_extra_settings VALUES (1,1,0)')
            db.close()
            service=ReminderService(path)
            try:
                self.assertTrue(service.wechat)
                self.assertFalse(service.email)
                self.assertFalse(service.serverchan)
            finally:service.close()
