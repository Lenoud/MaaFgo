"""通用角色方案：按实际前排绑定、变体回退与配置校验的离线回归。"""
import importlib.util
import itertools
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "agent/custom")]
from battle.core.roster_plan import apply_profile, bind_roster
from battle.core.plan_parser import _parse_plan, _parse_battle_policy

spec = importlib.util.spec_from_file_location("mac_adb_runner", ROOT / "tools/mac_adb_runner.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

OLGA, KOYAN, BB = "4000100", "604200", "2300200"
PROFILE = {
    "name": "所长+光狐+水BB",
    "support": {"servant": KOYAN, "class_name": "暗杀者",
                "skill_active_1": "10", "skill_active_2": "10", "skill_active_3": "10"},
    "variants": [
        {
            "name": "锁牌",
            "roles": {"olga": OLGA, "koyan": KOYAN, "bb": BB},
            "turns": [
                {"servant_skills": [{"actor": "olga", "skill": 2}, {"actor": "olga", "skill": 1},
                                    {"actor": "koyan", "skill": 3, "target": "olga"},
                                    {"actor": "bb", "skill": 3}],
                 "master_skills": [{"skill": 1}], "np_order": ["olga"]},
                {"servant_skills": [{"actor": "koyan", "skill": 1, "target": "olga"}],
                 "np_order": ["olga"]},
                {"servant_skills": [], "np_order": ["olga", "bb"]},
            ],
            "card_policy": {"preferred": ["olga"], "np_colors": {"olga": "B", "bb": "B"}},
        },
        {
            "name": "双光狐",
            "roles": {"olga": OLGA, "koyan": KOYAN, "koyan2": KOYAN},
            "turns": [
                {"servant_skills": [{"actor": "koyan", "skill": 3, "target": "olga"},
                                    {"actor": "koyan2", "skill": 3, "target": "olga"}],
                 "np_order": ["olga"]},
            ],
            "card_policy": {"preferred": ["olga"]},
        },
    ],
}


class RosterPlanTests(unittest.TestCase):
    def test_binding_follows_actual_slots_for_every_permutation(self):
        for roster in set(itertools.permutations((OLGA, KOYAN, BB))):
            with self.subTest(roster=roster):
                param = apply_profile({"roster_profile": PROFILE, "max_turns": 9}, roster)
                self.assertEqual(param["roster_profile_variant"], "锁牌")
                self.assertNotIn("roster_profile", param)
                self.assertEqual(param["max_turns"], 9)
                olga, koyan, bb = (roster.index(sid) + 1 for sid in (OLGA, KOYAN, BB))
                plan = _parse_plan(param)
                self.assertEqual(len(plan.turns), 3)
                first = plan.turns[0]
                self.assertEqual([(s.servant_slot, s.skill_index, s.target_ally) for s in first.servant_skills],
                                 [(olga, 2, None), (olga, 1, None), (koyan, 3, olga), (bb, 3, None)])
                self.assertEqual([m.skill_index for m in first.master_skills], [1])
                self.assertEqual([turn.np_order for turn in plan.turns], [(olga,), (olga,), (olga, bb)])
                policy = _parse_battle_policy(param)
                self.assertEqual(policy.card.native_strategy.preferred_servant_ids, (OLGA,))

    def test_duplicate_role_ids_bind_in_slot_order(self):
        param = apply_profile({"roster_profile": PROFILE}, (KOYAN, OLGA, KOYAN))
        self.assertEqual(param["roster_profile_variant"], "双光狐")
        plan = _parse_plan(param)
        self.assertEqual([(s.servant_slot, s.target_ally) for s in plan.turns[0].servant_skills],
                         [(1, 2), (3, 2)])

    def test_story_npc_or_unknown_frontline_falls_back(self):
        for roster in ((), (OLGA, KOYAN, None), (OLGA, KOYAN, "1100300"), (OLGA, BB, BB)):
            self.assertIsNone(apply_profile({"roster_profile": PROFILE}, roster))
        self.assertIsNone(apply_profile({}, (OLGA, KOYAN, BB)))
        self.assertIsNone(bind_roster({"a": OLGA}, (OLGA, KOYAN, BB)))

    def test_invalid_configuration_is_rejected(self):
        bad_skill = {"roles": {"olga": OLGA, "koyan": KOYAN, "bb": BB},
                     "turns": [{"servant_skills": [{"actor": "olga", "skill": 4}]}]}
        bad_role = {"roles": {"olga": OLGA, "koyan": KOYAN, "bb": BB},
                    "turns": [{"servant_skills": [{"actor": "merlin", "skill": 1}]}]}
        bad_id = {"roles": {"olga": "所长", "koyan": KOYAN, "bb": BB}, "turns": [{}]}
        for profile in (bad_skill, bad_role, bad_id, {"variants": []}):
            with self.subTest(profile=profile), self.assertRaises(ValueError):
                apply_profile({"roster_profile": profile}, (OLGA, KOYAN, BB))

    def test_runner_overrides_inject_profile_and_support(self):
        overrides = runner.battle_profile_overrides(PROFILE)
        plan = overrides["主线-配置"]["attach"]["roster_profile"]
        self.assertNotIn("support", plan)
        self.assertEqual(plan["variants"][0]["name"], "锁牌")
        self.assertEqual(overrides["原生自动战斗入口"]["action"]["param"]["custom_action_param"],
                         {"roster_profile": plan})
        support = overrides["助战action"]["attach"]
        self.assertEqual((support["servant"], support["class_name"], support["skill_active_3"]),
                         (KOYAN, "暗杀者", "10"))
        self.assertTrue(support["search_all_support_slots"])
        self.assertEqual(overrides["进本流程"]["next"][1], "助战action")
        json.dumps(overrides, ensure_ascii=False)
        with self.assertRaises(ValueError):
            runner.battle_profile_overrides({"name": "空"})


if __name__ == "__main__":
    unittest.main()
