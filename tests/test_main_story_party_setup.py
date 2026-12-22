"""进本时按方案摆放自有槽位与礼装：只在队伍确认页、每次任务成功一次，失败保留现场。"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from test_main_story import ROOT, runner
from main_story_action import StoryStopped

SETUP = [{"slot": 1, "servant_id": 4000100, "equip_id": 9400480},
         {"slot": 2, "servant_id": 2300200}]
CONFIRM = {"进本-队伍确认"}

spec = importlib.util.spec_from_file_location("mac_adb_runner", ROOT / "tools/mac_adb_runner.py")
mac_runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mac_runner)


class PartySetupTests(unittest.TestCase):
    def test_chains_slots_then_decide_once_per_run(self):
        r, c = runner([CONFIRM], {"party_setup": SETUP})
        r._apply_party_setup()
        self.assertEqual([name for name, _ in c.tasks], ["编队准备-槽1"])
        override = c.tasks[0][1]
        first, second = override["编队准备-槽1"], override["编队准备-槽2"]
        self.assertEqual(first["action"]["param"]["custom_action"], "replace_local_party_slot")
        self.assertEqual(first["action"]["param"]["custom_action_param"],
                         {"slot": 1, "servant_id": 4000100, "equip_id": 9400480})
        self.assertEqual(first["next"], ["编队准备-槽2"])
        self.assertEqual(second["action"]["param"]["custom_action_param"], {"slot": 2, "servant_id": 2300200})
        self.assertEqual(second["next"], ["自动编队-编队决定"])
        self.assertEqual(override["自动编队-编队决定"], {"next": [], "on_error": []})
        self.assertTrue(r._party_setup_done)
        r._apply_party_setup()
        self.assertEqual(len(c.tasks), 1)

    def test_skips_restricted_battle_and_other_pages_without_marking_done(self):
        r, c = runner([CONFIRM], {"party_setup": SETUP})
        r.current_restricted = True
        r._apply_party_setup()
        r.current_restricted = False
        r2, c2 = runner([{"进本-战斗主界面已出现"}], {"party_setup": SETUP})
        r2._apply_party_setup()
        self.assertEqual(c.tasks + c2.tasks, [])
        self.assertFalse(r._party_setup_done or r2._party_setup_done)

    def test_without_setup_nothing_happens(self):
        r, c = runner([CONFIRM])
        r._apply_party_setup()
        self.assertEqual(c.tasks, [])

    def test_failed_replacement_stops_and_keeps_scene(self):
        r, c = runner([CONFIRM], {"party_setup": SETUP})
        c.run_task = lambda name, pipeline_override=None: NS(status=NS(succeeded=False), nodes=[])
        with self.assertRaisesRegex(StoryStopped, "保留现场"):
            r._apply_party_setup()
        self.assertFalse(r._party_setup_done)

    def test_must_return_to_confirm_page(self):
        r, c = runner([CONFIRM, set()], {"party_setup": SETUP, "transition_timeout": 10})
        with self.assertRaisesRegex(StoryStopped, "未回到队伍确认页"):
            r._apply_party_setup()


class RunnerPartySetupTests(unittest.TestCase):
    profile = {"roles": {"olga": "4000100"}, "entry_party": "锁牌",
               "party": {"doc": "说明", "锁牌": [{"slot": 1, "servant_id": "4000100", "equip_id": 9400480},
                                                 {"slot": 2, "servant_id": "2300200"}]}}

    def test_entry_party_becomes_story_attach(self):
        attach = mac_runner.battle_profile_overrides(self.profile)["主线-配置"]["attach"]
        self.assertEqual(attach["party_setup"], SETUP)

    def test_profiles_without_entry_party_are_unchanged(self):
        profile = {key: value for key, value in self.profile.items() if key != "entry_party"}
        self.assertNotIn("party_setup", mac_runner.battle_profile_overrides(profile)["主线-配置"]["attach"])

    def test_invalid_entries_are_rejected(self):
        bad = [
            {"entry_party": "不存在"},
            {"party": {"锁牌": [{"slot": 7, "servant_id": "4000100"}]}},
            {"party": {"锁牌": [{"slot": 1, "servant_id": "x"}]}},
            {"party": {"锁牌": [{"slot": 1, "servant_id": "1", "equip_id": True}]}},
            {"party": {"锁牌": [{"slot": 1, "servant_id": "1"}, {"slot": 1, "servant_id": "2"}]}},
        ]
        for change in bad:
            with self.subTest(change=change), self.assertRaises(ValueError):
                mac_runner.party_setup({**self.profile, **change})


if __name__ == "__main__":
    unittest.main()
