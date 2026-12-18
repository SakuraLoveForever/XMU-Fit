"""Account-bound venue presets exercised with an isolated real controller."""
from datetime import date,timedelta
from unittest.mock import patch
import unittest

import auth
import test_sports_desk
from sports_desk import SportsDesk


class PresetTests(unittest.TestCase):
    setUp=test_sports_desk.SportsDeskTests.setUp
    tearDown=test_sports_desk.SportsDeskTests.tearDown
    browse=test_sports_desk.SportsDeskTests.browse

    def test_modes_and_three_slots_persist_with_relative_dates(self):
        a=self.app
        self.browse()
        self.desk.catalog("catalog_apply",{"area_id":""})
        self.assertEqual(self.b.court["badminton_mode"],"time")
        tomorrow=(date.today()+timedelta(days=1)).isoformat()
        a.date.set(tomorrow)
        a.both_days.set(False)
        a.poll_seconds=7
        a.poll_seconds_var.set("7")
        a.features.shared_times.set(False)
        a.features.day_times[tomorrow]=dict(times=[self.tm],priority="earliest")
        with patch.object(a,"persist",side_effect=lambda:auth.save("settings",a.settings)):
            self.desk.preset("preset_save",0)
            self.desk.catalog("catalog_apply",{"badminton_mode":"court","area_id":"23"})
            self.assertEqual(self.b.court["badminton_mode"],"court")
            self.assertFalse(a.features.day_times)
            a.both_days.set(True)
            self.desk.preset("preset_save",1)
            a.poll_seconds=9
            self.desk.preset("preset_save",2)
        a.settings=auth.load("settings")
        desk=SportsDesk(a)
        desk.sync()
        self.assertEqual(len([p for p in desk.presets() if p]),3)
        self.assertIn("任意场地",desk.presets()[0]["detail"])
        self.assertIn("任意时段",desk.presets()[1]["detail"])
        with patch.object(desk,"_days",return_value=["2098-12-31",self.day]):
            desk.preset("preset_load",0)
            self.assertFalse(a.both_days.get())
            self.assertEqual(a.poll_seconds,7)
            self.assertEqual(a.date.get(),self.day)
            self.assertEqual(a.features.day_times[self.day],dict(times=[self.tm],priority="earliest"))
            self.assertEqual(self.b.court["badminton_mode"],"time")
            self.assertFalse(a.monitoring)
            self.api.add_order.assert_not_called()
            desk.preset("preset_load",2)
            self.assertTrue(a.both_days.get())
            self.assertEqual(a.poll_seconds,9)
            self.assertEqual(self.b.court["badminton_mode"],"court")
            self.assertFalse(desk.directory)

    def test_wrong_account_invalid_index_and_busy_cannot_load(self):
        a=self.app
        a.both_days.set(True)
        self.desk.preset("preset_save",0)
        for bad in (False,None,-1,3,"1"):
            with self.assertRaises(ValueError):self.desk.preset("preset_load",bad)
        a.busy=True
        with self.assertRaises(ValueError):self.desk.preset("preset_load",0)
        a.busy=False
        self.b.account="another"
        self.assertEqual(self.desk.presets(),[None]*3)
        with self.assertRaises(ValueError):self.desk.preset("preset_load",0)

    def test_invalid_mode_and_no_free_area_rejected(self):
        self.browse()
        for mode in ("other","court"):
            with self.assertRaises(ValueError):
                self.desk.catalog("catalog_apply",dict(badminton_mode=mode,area_id=""))
        for row in self.desk.directory["areas"]:row["has_free_slots"]=False
        with self.assertRaises(ValueError):self.desk.catalog("catalog_apply",{})
        self.assertEqual(self.b.court["category_id"],"8")

    def test_named_cards_independent_and_keep_current_dates(self):
        a=self.app
        self.browse()
        self.desk.catalog("catalog_apply", {"area_id":"", "title":"晚场"})
        row,=self.desk.templates()
        self.assertTrue(row["active"])
        a.selection.times={self.tm}
        a.features.shared_times.set(True)
        self.desk.template("template_update",dict(id=row["id"],title="晚场"))
        for i in range(4):
            self.desk.template("template_copy",dict(id=row["id"],title=str(i)))
        self.assertEqual(len(self.desk.templates()),5)
        a.selection.times.clear()
        a.poll_seconds=11
        a.poll_seconds_var.set("11")
        a.both_days.set(False)
        a.date.set(self.day)
        self.desk.template("template_load",dict(id=row["id"]))
        self.assertEqual(a.date.get(),self.day)
        self.assertFalse(a.both_days.get())
        self.assertEqual(a.poll_seconds_var.get(),"11")
        self.assertEqual(a.selection.times,{self.tm})
        self.desk.template("template_edit",dict(id=row["id"],title="周末"))
        self.assertEqual(self.desk.templates()[0]["title"],"周末")
        self.desk.template("template_delete",dict(id=row["id"]))
        self.assertEqual(len(self.desk.templates()),4)
        self.api.add_order.assert_not_called()

    def test_legacy_template_keeps_live_interval(self):
        self.app.both_days.set(True)
        self.desk.preset("preset_save",0)
        self.app.poll_seconds=13
        row,=self.desk.templates()
        self.desk.template("template_load",dict(id=row["id"]))
        self.assertEqual(self.app.poll_seconds,13)

    def test_independent_edit_only_applies_on_load(self):
        a = self.app
        a.settings["daily_limits"] = {"8": True, "3": True}
        self.desk.template("template_create", {"title": "当前"})
        row, = self.desk.templates()
        self.assertNotIn("user_range", row["court"])
        self.desk.template("template_copy", dict(id=row["id"], title="备用"))
        other = self.desk.templates()[1]
        self.assertFalse(other["active"])
        self.browse()
        choice = dict(category_id="3", stadium_id="9", venue_id="8", area_id="",
                      badminton_mode="time", user_range="[999]", name="伪造")
        original = dict(self.b.court)
        before = set(a.selection.times)
        req = dict(id=other["id"], title="羽毛球", times=[self.tm], priority="earliest",
                   daily_limit=False, court=choice)
        self.desk.template("template_edit", req)
        edited = self.desk.templates()[1]
        self.assertEqual(edited["court"]["name"], "1号场地")
        self.assertEqual(edited["times"], [self.tm])
        self.assertFalse(edited["daily_limit"])
        self.assertEqual(self.b.court, original)
        self.assertEqual(a.selection.times, before)
        self.assertTrue(a.settings["daily_limits"]["3"])
        self.desk.template("template_load", dict(id=other["id"]))
        self.assertEqual(self.b.court["user_range"], "[23,24]")
        self.assertEqual(a.selection.times, {self.tm})
        self.assertEqual(a.selected_priority(), "earliest")
        self.assertEqual(a.settings["daily_limits"], {"8": True, "3": False})
        self.desk.template("template_edit", dict(req, court={"badminton_mode": "court"}))
        self.assertTrue(self.desk.templates()[1]["any_time"])
        self.assertEqual(self.b.court["badminton_mode"], "time")
        self.api.add_order.assert_not_called()

    def test_bad_edits_leave_saved_template_untouched(self):
        self.desk.template("template_create", {"title": "现有"})
        row, = self.desk.templates()
        self.browse()
        choice = dict(category_id="3", stadium_id="9", venue_id="8", area_id="23", badminton_mode="court")
        req = dict(id=row["id"], title="新名", times=[self.tm], priority="latest", daily_limit=True)
        for bad in (dict(court=dict(choice, area_id="24")), dict(court=dict(choice, venue_id="7")),
                    dict(court={"badminton_mode":"court"}), dict(times=["25:00-26:00"]),
                    dict(times=["19:00-18:00"]), dict(times=self.tm), dict(priority="other"),
                    dict(daily_limit=1)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.desk.template("template_edit", dict(req, **bad))
            self.assertEqual(self.desk.templates(), [row])

    def test_limit_edit_preserves_separate_day_rules(self):
        a = self.app
        today, tomorrow = self.desk._days()
        a.features.shared_times.set(False)
        a.features.day_times = {today: dict(times=[self.tm], priority="earliest"),
                                tomorrow: dict(times=["19:00-20:00"], priority="latest")}
        self.desk.template("template_create", {"title":"分日"})
        row, = self.desk.templates()
        self.desk.template("template_edit", dict(id=row["id"], title="改名", times=row["times"],
                                                priority=row["priority"], daily_limit=False, court=None))
        stored = self.desk._saved()[row["id"]]
        self.assertFalse(stored["shared"])
        self.assertEqual(stored["days"], list(a.features.day_times.values()))
        self.assertFalse(stored["daily_limit"])
        self.assertTrue(a.daily_limit())
