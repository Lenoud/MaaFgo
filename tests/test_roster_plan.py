"""通用角色方案：按实际前排绑定、变体回退与配置校验的离线回归。"""
import importlib.util
import itertools
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "agent"), str(ROOT / "agent/custom")]
from battle.core.roster_plan import apply_profile, bind_roster
from battle.core.plan_parser import _parse_plan, _parse_battle_policy
from battle.core.models import ServantSkillAction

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


def _wave_profile(wave_extra_turns=None):
    variant = {
        "name": "按波次",
        "roles": {"olga": OLGA, "koyan": KOYAN, "bb": BB},
        "turns": [
            {"servant_skills": [{"actor": "olga", "skill": 2}], "np_order": ["olga"]},
            {"servant_skills": [{"actor": "koyan", "skill": 1, "target": "olga"}], "np_order": ["olga"]},
            {"servant_skills": [], "np_order": ["olga", "bb"]},
        ],
    }
    if wave_extra_turns is not None:
        variant["wave_extra_turns"] = wave_extra_turns
    return {"variants": [variant]}


class RosterWaveSyncTests(unittest.TestCase):
    """借鉴 FGA 按波次推进：一波没清完时先补刀，计划不整体错位。"""

    def test_wave_extra_turns_apply_to_every_main_turn_with_role_binding(self):
        param = apply_profile({"roster_profile": _wave_profile([{"np_order": ["olga"]}, {}])},
                              (KOYAN, OLGA, BB))
        plan = _parse_plan(param)
        self.assertEqual(len(plan.turns), 3)
        for turn in plan.turns:
            self.assertEqual([extra.np_order for extra in turn.extra_turns], [(2,), ()])

    def test_turn_level_extra_turns_override_default_and_integer_means_face_cards(self):
        profile = _wave_profile(1)
        variant = profile["variants"][0]
        variant["turns"][1]["extra_turns"] = 0
        variant["turns"][2]["extra_turns"] = [{"servant_skills": [{"actor": "bb", "skill": 2}],
                                               "np_order": ["bb"]}]
        plan = _parse_plan(apply_profile({"roster_profile": profile}, (OLGA, KOYAN, BB)))
        self.assertEqual(len(plan.turns[0].extra_turns), 1)
        self.assertEqual(plan.turns[0].extra_turns[0].np_order, ())
        self.assertEqual(plan.turns[1].extra_turns, ())
        self.assertEqual(plan.turns[2].extra_turns[0].servant_skills, (ServantSkillAction(3, 2),))
        self.assertEqual(plan.turns[2].extra_turns[0].np_order, (3,))

    def test_invalid_extra_turns_are_rejected(self):
        for bad in (6, -1, "2", [{"extra_turns": 1}], [{}] * 6, [{"np_order": ["merlin"]}]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                apply_profile({"roster_profile": _wave_profile(bad)}, (OLGA, KOYAN, BB))

    def test_uncleared_wave_runs_extra_turn_before_next_main_turn(self):
        from test_battle_extra_turn_runtime import replay, skills
        frontline = (OLGA, KOYAN, BB)
        guarded = _parse_plan(apply_profile({"roster_profile": _wave_profile([{"np_order": ["olga"]}])},
                                            frontline))
        unguarded = _parse_plan(apply_profile({"roster_profile": _wave_profile()}, frontline))
        koyan_charge = (ServantSkillAction(2, 1, target_ally=1),)

        # 第一波一回合没打完：右上角连续两次仍是 1/3，之后才进入 2/3、3/3。
        run, events = replay(guarded, 4, [(1, 3), (1, 3), (2, 3), (3, 3)])
        self.assertTrue(run.run().ok)
        played = skills(events)
        self.assertEqual([index for index, *_ in played], [0, 0, 1, 2])
        self.assertEqual(played[1][1], ())              # 补刀回合不放技能
        self.assertEqual(played[2][1], koyan_charge)    # 光狐充能落在第二波

        # 不写补刀时按回合推进，第二回合的光狐充能会打在第一波残敌上。
        run, events = replay(unguarded, 4, [])
        self.assertTrue(run.run().ok)
        played = skills(events)
        self.assertEqual([index for index, *_ in played][:3], [0, 1, 2])
        self.assertEqual(played[1][1], koyan_charge)
        run._confirm_wave.assert_not_called()


if __name__ == "__main__":
    unittest.main()
