"""Synthetic end-to-end selection, submission and cancellation. No school HTTP."""
from pathlib import Path
from unittest.mock import Mock, patch
from dataclasses import replace
import unittest

from booking import Booking, SafeError
from orders import OfficialOrder
from sports_desk import SportsDesk
from xdty_booking.core.models import IntervalResponse, SlotItem, TimeSlotGroup
import test_gui


class SportsDeskTests(unittest.TestCase):
    tearDown = test_gui.WindowTests.tearDown

    def test_receipt_identity_is_stable_and_bound_to_order_and_session(self):
        key = self.desk.display_token(self.row)
        updated = replace(self.row, state="cancelled", status_text="已取消", qr_payload="")
        self.assertEqual(self.desk.display_token(updated), key)
        self.assertEqual(self.desk.display_token(replace(self.row, qr_payload="new-code")), key)
        self.assertNotEqual(self.desk.display_token(replace(self.row, area_id="24")), key)
        self.assertNotEqual(self.desk.display_token(replace(self.row, order_num="other")), key)
        self.assertEqual(self.desk.display_token(self.row, order_only=True),
                         self.desk.display_token(replace(self.row, date="", time="", area_id=""), order_only=True))
        self.assertNotIn("private-number", key)
        self.assertEqual(self.desk.display_token(replace(self.row, order_num="")), "")

    def test_receipt_scope_tracks_client_identity_and_ignores_status_labels(self):
        scope = self.desk.receipt_scope()
        self.app.account.configure(text="登录有效，最近验证 12:34")
        self.desk.sync()
        self.assertEqual(self.desk.receipt_scope(), scope)
        self.app.client = object()
        self.desk.sync()
        self.assertNotEqual(self.desk.receipt_scope(), scope)

    def setUp(self):
        test_gui.WindowTests.setUp(self)
        test_gui.WindowTests.sync_worker(self)
        network = patch("requests.sessions.Session.request",side_effect=AssertionError("offline"))
        network.start()
        self.addCleanup(network.stop)
        a=self.app
        self.b=a.client=Booking("synthetic","test-owner",multi=True,state_path=Path(self.task_temp.name)/"test.db")
        self.api=self.b.api=Mock()
        self.desk=SportsDesk(a)
        self.desk.sync()
        self.o=a.features.orders
        self.o.refresh=Mock()
        self.day="2099-01-01"
        self.tm="18:00-19:00"
        self.row=OfficialOrder("123","private-number",self.day,self.tm,"周四","思明","思明风雨球馆 / 羽毛球 / 1号场地","9","8","23","active","有效预约")
        self.o.account=self.b.account
        self.o.records=(self.row,)
        self.o.render()
        self.api.client.post.return_value.json.return_value={"status":1,"data":{"category":[[
            {"category_id":3,"name":"羽毛球"},{"category_id":6,"name":"游泳馆"}]]}}
        self.api.get_category_stadium.return_value={"status":1,"data":{"stadium":[{"id":9,"name":"思明风雨球馆","location":"思明校区"}]}}
        self.api.get_stadium_details.return_value={"status":1,"data":dict(name="思明风雨球馆",location="思明校区",
            user_range="[23,24]",venue=[dict(category_id=3,name="羽毛球",list=[dict(venue_id=8)])])}
        item=SlotItem("23",self.day,"1号场地","88",0,0,1,"available")
        group=TimeSlotGroup(self.tm,"18:00","19:00",self.day,"4","周四",[item,replace(item,column_id="24",area_name="2号场地",price=20)])
        self.api.get_intervals.return_value=IntervalResponse(1,"ok","8",[],[group])

    def browse(self):
        for action,request in (("home",{}),("category",{"category_id":"3"}),("stadium",{"stadium_id":"9"}),("venue",{"venue_id":"8"})):
            self.desk.catalog("catalog_"+action,request)
        self.assertEqual([c["name"] for c in self.desk.directory["categories"]],["羽毛球"])

    def apply(self):
        self.browse()
        self.desk.catalog("catalog_apply",{"area_id":"23"})

    def test_template_times_without_applying_court(self):
        before = dict(self.b.court)
        self.browse()
        self.desk.catalog("catalog_apply", {"title":"羽毛球", "area_id":""})
        row = self.desk.templates()[0]
        group = self.api.get_intervals.return_value.time_slot_list[0]
        extra = replace(group, time_range="19:00-20:00", slots=[replace(group.slots[1],price=0)])
        paid = replace(group, time_range="20:00-21:00", slots=[group.slots[1]])
        self.api.get_intervals.return_value.time_slot_list.extend([group,extra,paid])
        self.desk._apply(before)
        self.desk.directory.clear()
        self.desk.catalog("catalog_template_times", {"id":row["id"]})
        self.assertEqual(self.desk.directory["preview"]["times"],[self.tm,"19:00-20:00"])
        self.assertEqual(self.b.court,before)
        self.assertEqual(self.desk.templates()[0]["times"],[])
        with self.assertRaises(ValueError):
            self.desk.catalog("catalog_template_times", {"id":"unknown"})

    def test_official_catalog_to_exact_single_court(self):
        self.apply()
        self.assertEqual(self.app.selection.times,set())
        self.assertEqual(len(self.app.slots),1)
        target=self.app.slots[0]
        self.assertEqual((target.column_id,target.campus,target.project),("23","思明","羽毛球"))
        self.api.choose_verify.return_value={"status":1}
        self.api.get_captcha.return_value=b"\x89PNG\r\n\x1a\nsample"
        self.api.add_order.return_value={"status":1,"data":{"order_id":"123"}}
        self.b.auto_book(target,Mock(solve=Mock(return_value="ABCD")))
        kwargs=self.api.add_order.call_args.kwargs
        self.assertEqual((kwargs["stadium_id"],kwargs["venue_id"],kwargs["area_id"],kwargs["category_id"]),(9,8,"23",3))
        self.assertEqual((kwargs["project_name"],kwargs["stadium_name"]),("羽毛球","思明风雨球馆"))
        self.assertEqual(target.confirmed_id,"123")
        self.assertEqual(self.b.slot_state(target),"success")

    def test_empty_single_court_and_locked_class(self):
        raw=self.api.get_intervals.return_value.time_slot_list[0].slots[0]
        raw.select_type=0
        raw.is_lock=1
        self.apply()
        self.assertEqual(self.app.slots[0].remaining,1)
        raw.lock_reason="课程"
        self.assertEqual(self.b.query()[0].remaining,0)
        raw.lock_reason=""
        raw.status="locked"
        self.assertEqual(self.b.query()[0].remaining,0)

    def test_fee_or_non_catalog_selection_rejected(self):
        self.browse()
        for area in ("24","999"):
            with self.assertRaises(ValueError):
                self.desk.catalog("catalog_apply",{"area_id":area})
        self.api.get_stadium_details.return_value["data"]["details"]="场地有偿开放"
        self.browse()
        with self.assertRaises(ValueError):
            self.desk.catalog("catalog_apply",{"area_id":"23"})
        self.assertEqual(self.b.STADIUM,16)

    def test_opaque_token_confirmation_and_busy_guards(self):
        key=self.desk.token(self.row)
        self.assertNotIn("private-number",key)
        self.assertEqual(self.desk.token(replace(self.row,order_num="")),"")
        with patch("sports_desk.read_cancel_target") as read:
            self.desk.cancel_order(key,Mock(return_value=False))
            with self.assertRaises(ValueError):
                self.desk.cancel_order(key+"x",Mock(return_value=True))
            self.app.submitting=True
            with self.assertRaises(ValueError):
                self.desk.cancel_order(key,Mock(return_value=True))
            self.app.submitting=False
            self.app.client=Mock(account="other")
            with self.assertRaises(ValueError):
                self.desk.cancel_order(key,Mock(return_value=True))
            read.assert_not_called()

    def test_exact_cancel_and_recheck_before_removing_selection(self):
        self.apply()
        self.app.features.day_times[self.day]={"times":[self.tm,"19:00-20:00"]}
        self.api.client.base_url="https://example.invalid"
        self.api.client.post.reset_mock()
        self.api.client.post.return_value.json.return_value={"status":1}
        def details(status):
            return {"status":1,"data":dict(order_id="123",order_num="private-number",price="免费",audit_status=1,
                details=[dict(details_id="1",date=self.day,interval_time=self.tm,area_name="1号场地",price="0.00",status=status)])}
        self.api.order_details.side_effect=[details(1),details(1),details(3)]
        self.desk.cancel_order(self.desk.token(self.row),Mock(return_value=True))
        self.assertEqual(self.api.client.post.call_count,1)
        self.assertEqual(self.api.client.post.call_args.kwargs["data"]["details_id"],"1")
        self.assertEqual(self.app.features.day_times[self.day]["times"],["19:00-20:00"])
        self.assertFalse(self.app.submitting)
        self.assertEqual(self.o.records[0].state,"cancelled")
        self.o.refresh.assert_called_once()

    def test_in_app_cancel_releases_unlinked_local_slot_lock_immediately(self):
        self.apply()
        slot = self.b.query()[0]
        with self.b._db() as db:
            self.b._journal_attempt(db, slot, "attempt-in-app-cancel")
            self.b._confirm_attempt(db, slot, {"status": 1, "data": {}})
        self.assertEqual(self.b.locked_times(slot.date), {slot.time: "success"})
        self.api.client.base_url = "https://example.invalid"
        self.api.client.post.reset_mock()
        self.api.client.post.return_value.json.return_value = {"status": 1}
        def details(status):
            return {"status": 1, "data": dict(order_id="123", order_num="private-number", price="免费", audit_status=1,
                details=[dict(details_id="1", date=self.day, interval_time=self.tm, area_name="1号场地", price="0.00", status=status)])}
        self.api.order_details.side_effect = [details(1), details(1), details(3)]
        self.desk.cancel_order(self.desk.token(self.row), Mock(return_value=True))
        self.assertEqual(self.api.client.post.call_count, 1)
        self.assertEqual(self.b.locked_times(slot.date), {})
        self.assertEqual(self.app.slot_locks, {})

    def test_no_success_or_unlock_on_unconfirmed_cancellation(self):
        with patch("sports_desk.read_cancel_target"), patch("sports_desk.cancel",side_effect=OSError()):
            self.desk.cancel_order(self.desk.token(self.row),Mock(return_value=True))
        self.assertIn("待核对",self.desk.cancel_message)
        self.assertEqual(self.o.records[0].state,"active")
        self.assertFalse(self.app.submitting)
