"""Synthetic badminton multi-court queries and exact submission guards."""
from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from booking import Booking, DEFAULT_COURT, SafeError, RetryLater, is_badminton, badminton_mode
from xdty_booking.core.models import IntervalResponse, SlotItem, TimeSlotGroup


class BadmintonBookingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        blocked = patch("requests.sessions.Session.request", side_effect=AssertionError("offline only"))
        blocked.start()
        self.addCleanup(blocked.stop)
        self.b = Booking("synthetic", "badminton-test", state_path=Path(self.temp.name)/"orders.db", multi=True)
        self.court = dict(stadium_id="9",venue_id="8",category_id="3",
                          stadium_name="思明风雨球馆",project_name="羽毛球",campus="思明",
                          user_range="[23,24,25]",area_id="23",name="1号场")
        self.b.use_court(self.court)
        self.api = self.b.api = Mock()
        self.day = "2099-01-01"
        self.raw = SlotItem("23",self.day,"1号场","101",0,0,1,"available",select_type=0)
        self.rows = [self.raw,replace(self.raw,column_id="24",area_name="2号场",interval_id="102"),
                     replace(self.raw,column_id="25",area_name="3号场",interval_id="103")]
        self.group = TimeSlotGroup("18:00-19:00","18:00","19:00",self.day,"4","周四",self.rows)
        self.result = IntervalResponse(1,"ok","8",[],[self.group])
        self.api.get_intervals.return_value = self.result
        self.api.choose_verify.return_value = {"status":1}
        self.api.get_captcha.return_value = b"\x89PNG\r\n\x1a\nsynthetic"
        self.api.add_order.return_value = {"status":1,"data":{"order_id":"synthetic-order"}}

    def test_mode_defaults_and_non_badminton_unaffected(self):
        self.assertTrue(is_badminton(self.court))
        self.assertEqual(badminton_mode(self.b.court),"time")
        self.assertFalse(is_badminton(DEFAULT_COURT))
        self.assertEqual(badminton_mode(DEFAULT_COURT),"")
        for mode in ("bad",None,False):
            with self.subTest(mode=mode), self.assertRaises(SafeError):
                self.b.use_court(dict(self.court,badminton_mode=mode))
        self.assertEqual(badminton_mode(self.b.court),"time")

    def test_available_courts_are_aggregated_and_rotated_per_time(self):
        self.assertEqual([self.b.query()[0].column_id for _ in range(4)],["23","24","25","23"])
        self.assertEqual(self.api.get_intervals.call_args.args,(8,9,3,"[23,24,25]"))

    def test_invalid_scope_is_rejected_without_replacing_saved_court(self):
        original = dict(self.b.court)
        for value in ('[]','[23,23]','[23,true]','["23"]','[23,-1]','{"23":23}'):
            with self.subTest(value=value), self.assertRaises(SafeError):
                self.b.use_court(dict(self.court,user_range=value))
            self.assertEqual(self.b.court,original)

    def test_locked_paid_occupied_and_outside_range_are_not_candidates(self):
        self.rows[0] = replace(self.raw,status="locked")
        self.rows[1] = replace(self.rows[1],price=10)
        self.rows.append(replace(self.raw,column_id="999",area_name="其他球场"))
        self.assertEqual(self.b.query()[0].column_id,"25")
        self.rows[2] = replace(self.rows[2],lock_reason="其他原因锁定")
        self.assertEqual(self.b.query()[0].remaining,0)
        self.rows[0] = replace(self.raw,selected=1)
        self.assertEqual(self.b.query()[0].remaining,0)

    def test_exact_refresh_survives_another_aggregated_candidate(self):
        chosen = self.b.query()[0]
        self.assertEqual(self.b.query()[0].column_id,"24")
        self.assertEqual(self.b._fresh(chosen).key,chosen.key)
        self.b.prepare(chosen)
        self.b.submit(chosen,"ABCD")
        self.assertEqual(self.api.choose_verify.call_args.args[2][0]["area_id"],"23")
        self.assertEqual(self.api.add_order.call_args.kwargs["area_id"],"23")
        self.assertEqual(self.b.slot_state(chosen),"success")

    def test_changed_target_cannot_silently_submit_other_court(self):
        target = self.b.query()[0]
        self.rows[0] = replace(self.raw,selected=1)
        self.assertEqual(self.b.query()[0].column_id,"25")
        with self.assertRaises(RetryLater):
            self.b.prepare(target)
        self.api.add_order.assert_not_called()

    def test_different_venue_and_unlisted_court_are_rejected(self):
        target = self.b.query()[0]
        for changed in (replace(target,venue_id="999"),replace(target,column_id="999")):
            with self.subTest(slot=changed), self.assertRaises(SafeError):
                self.b._fresh(changed)
        self.api.add_order.assert_not_called()

    def test_single_court_mode_only_queries_that_court(self):
        self.b.use_court(dict(self.court,badminton_mode="court",area_id="24",name="2号场"))
        self.assertEqual([s.column_id for s in self.b.query()],["24"])
        self.rows[1] = replace(self.rows[1],selected=1)
        self.assertEqual(self.b.query()[0].remaining,0)

    def test_full_snapshot_prevents_same_time_other_court_duplicate(self):
        first = self.b.query()[0]
        self.b.prepare(first)
        self.b.submit(first,"ABCD")
        other = self.b.query()[0]
        self.assertNotEqual(first.column_id,other.column_id)
        with self.assertRaises(SafeError):
            self.b.prepare(other)
        self.assertEqual(self.api.add_order.call_count,1)

    def test_unknown_result_protects_all_courts_for_same_time(self):
        first = self.b.query()[0]
        self.api.add_order.side_effect = TimeoutError("synthetic")
        self.b.prepare(first)
        with self.assertRaises(SafeError):
            self.b.submit(first,"ABCD")
        self.assertEqual(self.b.slot_state(first),"unknown")
        with self.assertRaises(SafeError):
            self.b.prepare(self.b.query()[0])
        self.assertEqual(self.api.add_order.call_count,1)

    def test_duplicate_exact_interval_and_wrong_venue_fail_closed(self):
        self.rows.append(self.raw)
        with self.assertRaises(SafeError):
            self.b.query()
        self.rows.pop()
        self.result.venue_id = "999"
        with self.assertRaises(SafeError):
            self.b.query()

    def test_dates_and_times_remain_distinct(self):
        self.result.time_slot_list.append(replace(self.group,time_range="19:00-20:00"))
        tomorrow = "2099-01-02"
        self.result.time_slot_list.append(replace(self.group,date=tomorrow,
            slots=[replace(r,date=tomorrow) for r in self.rows]))
        slots = self.b.query()
        self.assertEqual(len(slots),3)
        self.assertEqual(len({(s.date,s.time) for s in slots}),3)
