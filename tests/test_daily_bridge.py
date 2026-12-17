"""Local-only tests for per-sport settings, cross-campus locks and one-field reads."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from desktop_bridge import Bridge
import test_multi_ledger

class DailyBridgeTests(unittest.TestCase):
    def test_browser_requires_confirmation_and_cannot_read_session(self):
        b=Bridge.__new__(Bridge)
        b.app=SimpleNamespace(hook=Mock(),secret=Mock())
        b.app.hook.get.return_value="synthetic-hook"
        request=dict(action="secret_reveal",field="hook")
        with patch('tkinter.messagebox.askyesno',return_value=False) as confirm:
            self.assertIn("error",b.reveal_secret(request,browser=True))
            b.app.hook.get.assert_not_called()
            confirm.return_value=True
            self.assertEqual(b.reveal_secret(request,browser=True),{"value":"synthetic-hook"})
            for bad in [dict(request,field="sid"),dict(request,browser=False)]:
                self.assertIn("error",b.reveal_secret(bad,browser=True))
            self.assertEqual(confirm.call_count,2)

    def test_per_sport_switch_and_stale_requests(self):
        b=Bridge.__new__(Bridge)
        b.offline=False
        b.app=a=SimpleNamespace(client=SimpleNamespace(court={"category_id":"8"}),settings={},persist=Mock(),
            draining=False,monitoring=False,busy=False,submitting=False,login_process=None)
        b.f=SimpleNamespace(plan=SimpleNamespace(enabled=False))
        b.snapshot=Mock()
        req=dict(action="daily_limit",enabled=False,category="8")
        b.dispatch(req)
        a.persist.assert_called_once()
        self.assertEqual(a.settings["daily_limits"],{"8":False})
        a.client.court["category_id"]="3"
        with self.assertRaises(ValueError):b.dispatch(req)
        a.monitoring=True
        with self.assertRaises(ValueError):b.dispatch(dict(req,category="3"))
        a.monitoring=False
        b.dispatch(dict(req,category="3",enabled=True))
        self.assertEqual(a.settings["daily_limits"],{"8":False,"3":True})

class SportScopeTests(unittest.TestCase):
    setUp=test_multi_ledger.MultiLedgerTests.setUp
    submit=test_multi_ledger.MultiLedgerTests.submit
    record=test_multi_ledger.MultiLedgerTests.record
    snapshot=test_multi_ledger.MultiLedgerTests.snapshot

    def test_same_sport_other_campus_only(self):
        self.submit(self.first)
        b=self.b
        b.use_court(dict(b.court,stadium_id="88",venue_id="77"))
        self.assertTrue(b.sport_locks(self.first.date))
        b.use_court(dict(b.court,stadium_id="99",venue_id="66",category_id="3"))
        self.assertFalse(b.sport_locks(self.first.date))

    def test_omitted_ids_classified_by_official_sport_and_released(self):
        b=self.b
        r=self.record(stadium_id="",venue_id="",area_id="",venue="思明校区健身房")
        b.reconcile_orders(self.snapshot(r))
        self.assertTrue(b.sport_locks(self.first.date))
        from dataclasses import replace
        b.reconcile_orders(self.snapshot(replace(r,state="cancelled",status_text="已取消")))
        self.assertFalse(b.sport_locks(self.first.date))
