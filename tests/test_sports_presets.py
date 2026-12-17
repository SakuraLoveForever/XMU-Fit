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
