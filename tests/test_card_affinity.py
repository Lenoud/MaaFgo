"""指令卡相性识别与 FGA 式出卡优先级的离线回归。"""
from dataclasses import replace
import itertools
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "agent/custom")]
from battle.core.decider import RuleDecider
from battle.core.enums import CardAffinity as Aff, CardColor as C, PrimitiveKind, Scene
from battle.core.face_priority import FacePriorityToken, face_priority_score, parse_face_priority
from battle.core.models import BattlePlan, BattleState, CommandCard, Confidence, TurnPlan
from battle.core.plan_parser import _parse_battle_policy, _parse_plan
from battle.core.policy import BattlePolicy, CardPolicy, NativeCardStrategy, SkillPolicy
from battle.core.roster_plan import apply_profile
from battle.perception import card_affinity

OLGA, KOYAN, BB = "4000100", "604200", "2300200"
IDS = {1: OLGA, 2: KOYAN, 3: BB}


def hand(*cards):
    """cards: (颜色, 归属槽位, 相性)。按 1..5 号位排列。"""
    return tuple(CommandCard(slot, color, owner, Confidence(1), owner_confidence=Confidence(1),
                             owner_servant_id=IDS.get(owner), affinity=affinity)
                 for slot, (color, owner, affinity) in enumerate(cards, 1))


def state(cards):
    return BattleState(Scene.COMMAND_SELECTION, Confidence(1), cards, (), ())


def picks(cards, priority=(), *, native=None, plan=None, turn=0):
    card_policy = CardPolicy(face_priority=priority, native_strategy=native or NativeCardStrategy())
    decider = RuleDecider(BattlePolicy(card_policy, SkillPolicy(auto_servant_skills=False)), plan)
    action = decider.decide(state(cards), turn)
    assert all(pick.kind is PrimitiveKind.SELECT_CARD for pick in action.picks)
    return [pick.slot for pick in action.picks]


N = Aff.NORMAL
HAND = hand((C.QUICK, 1, N), (C.BUSTER, 2, N), (C.ARTS, 3, Aff.WEAK), (C.BUSTER, 3, Aff.RESIST), (C.ARTS, 1, N))


class FacePriorityParseTests(unittest.TestCase):
    def test_tokens_round_trip_and_reject_bad_input(self):
        tokens = parse_face_priority("WB, b, RQ, A@2")
        self.assertEqual([str(token) for token in tokens], ["WB", "B", "RQ", "A@2"])
        self.assertEqual(tokens[3], FacePriorityToken(C.ARTS, N, 2))
        self.assertEqual(parse_face_priority(None), ())
        for bad in ("WX", "B@4", "WB,,A", "B, B", 3, "XB"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                parse_face_priority(bad)

    def test_policy_and_turns_parse_priority(self):
        policy = _parse_battle_policy({"card_policy": {"face_priority": ["WA", "B"]}})
        self.assertEqual([str(t) for t in policy.card.face_priority], ["WA", "B"])
        plan = _parse_plan({"plan": {"turns": [{"face_priority": "Q@1, B"}, {}]}})
        self.assertEqual([str(t) for t in plan.turns[0].face_priority], ["Q@1", "B"])
        self.assertEqual(plan.turns[1].face_priority, ())
        with self.assertRaises(ValueError):
            _parse_plan({"plan": {"turns": [{"face_priority": "ZZ"}]}})

    def test_score_weights_position_and_ignores_np_slots(self):
        priority = parse_face_priority("WA, B")
        weak_arts, buster = HAND[2], HAND[1]
        self.assertGreater(face_priority_score([weak_arts, buster], priority),
                           face_priority_score([buster, weak_arts], priority))
        self.assertEqual(face_priority_score([None, HAND[0]], priority), 0)


class DeciderPriorityTests(unittest.TestCase):
    def test_without_priority_behaviour_is_unchanged(self):
        baseline = picks(HAND)
        self.assertEqual(picks(HAND, ()), baseline)
        # 相性只在配置了优先级时生效：把相性全改成普通，默认选卡不变。
        self.assertEqual(picks(tuple(replace(c, affinity=N) for c in HAND)), baseline)

    def test_fga_default_order_prefers_weak_and_avoids_resist(self):
        chosen = picks(HAND, parse_face_priority("WB, WA, WQ, B, A, Q, RB, RA, RQ"))
        self.assertEqual(chosen[0], 3)          # 克制蓝卡排在普通红卡之前
        self.assertNotIn(4, chosen)             # 抵抗红卡最后才考虑
        self.assertEqual(chosen, [3, 2, 5])

    def test_main_attacker_then_sub_attacker(self):
        # 主力 olga(1 号位)，副手 bb(3 号位)：先出主力的卡，再出副手的卡。
        priority = parse_face_priority(
            [f"{body}@{slot}" for slot in (1, 3) for body in ("B", "A", "Q")] + ["B", "A", "Q"])
        self.assertEqual(picks(HAND, priority)[:2], [5, 1])

    def test_turn_priority_overrides_policy_only_for_that_turn(self):
        plan = BattlePlan((TurnPlan(face_priority=parse_face_priority("Q, A, B")), TurnPlan()))
        policy_priority = parse_face_priority("B, A, Q")
        self.assertEqual(picks(HAND, policy_priority, plan=plan, turn=0)[0], 1)
        self.assertIn(picks(HAND, policy_priority, plan=plan, turn=1)[0], (2, 4))

    def test_priority_outranks_native_owner_preference(self):
        native = NativeCardStrategy(enabled=True, preferred_servant_ids=(KOYAN,))
        chosen = picks(HAND, parse_face_priority("WA, A, B, Q"), native=native)
        self.assertEqual(chosen[0], 3)


class AffinityPerceptionTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.image = rng.integers(0, 255, (720, 1280, 3), dtype=np.uint8)
        self.marker = rng.integers(0, 255, (22, 40, 3), dtype=np.uint8)
        x, y, *_ = card_affinity.card_region(3)
        self.image[y + 30:y + 52, x + 120:x + 160] = self.marker
        self.templates = ((Aff.WEAK, (self.marker,)), (Aff.RESIST, ()))
        self.cards = hand(*[(C.BUSTER, 1, N)] * 5)

    def test_marker_is_found_only_on_its_card(self):
        result = card_affinity.read_card_affinities(self.image, self.cards, self.templates)
        self.assertEqual([card.affinity for card in result], [N, N, Aff.WEAK, N, N])

    def test_empty_template_folder_keeps_cards_unchanged(self):
        empty = ((Aff.WEAK, ()), (Aff.RESIST, ()))
        self.assertEqual(card_affinity.read_card_affinities(self.image, self.cards, empty), self.cards)

    def test_templates_load_from_resource_folders(self):
        import cv2
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root, "base/image/battle/affinity/resist")
            folder.mkdir(parents=True)
            cv2.imwrite(str(folder / "cn.png"), self.marker)
            card_affinity.load_templates.cache_clear()
            loaded = dict(card_affinity.load_templates((root,)))
            self.assertEqual(len(loaded[Aff.RESIST]), 1)
            self.assertEqual(loaded[Aff.WEAK], ())

    def test_samples_are_saved_with_index_and_capped(self):
        with tempfile.TemporaryDirectory() as folder:
            self.assertIsNone(card_affinity.save_affinity_sample(self.image, self.cards, None))
            with patch.dict(os.environ, {"MAAFGO_AFFINITY_SAMPLE_LIMIT": "2"}):
                saved = [card_affinity.save_affinity_sample(self.image, self.cards, folder) for _ in range(3)]
            self.assertTrue(saved[0] and saved[0].is_file())
            self.assertEqual(len(list(Path(folder).glob("*.jpg"))), 2)
            self.assertIsNone(saved[2])
            rows = [json.loads(line) for line in Path(folder, "index.jsonl").read_text().splitlines()]
            self.assertEqual(rows[0]["cards"][0], {"slot": 1, "color": "B", "owner_slot": 1,
                                                   "owner_servant_id": OLGA, "affinity": "normal"})


class RosterPriorityTests(unittest.TestCase):
    PROFILE = {"roles": {"olga": OLGA, "koyan": KOYAN, "bb": BB},
               "turns": [{"np_order": ["olga"]},
                         {"face_priority": "WB@bb, B", "np_order": ["olga"]}],
               "card_policy": {"attackers": ["olga", "bb"]}}

    def test_attackers_expand_default_order_and_bind_slots(self):
        for roster in set(itertools.permutations((OLGA, KOYAN, BB))):
            with self.subTest(roster=roster):
                param = apply_profile({"roster_profile": self.PROFILE}, roster)
                olga, bb = roster.index(OLGA) + 1, roster.index(BB) + 1
                tokens = param["card_policy"]["face_priority"]
                self.assertEqual(tokens[:9], [f"{p}{c}@{olga}" for p in ("W", "", "R") for c in "BAQ"])
                self.assertEqual(tokens[9:18], [f"{p}{c}@{bb}" for p in ("W", "", "R") for c in "BAQ"])
                self.assertEqual(tokens[18:], [f"{p}{c}" for p in ("W", "", "R") for c in "BAQ"])
                self.assertEqual(param["card_policy"]["native_strategy"]["preferred_servant_ids"], [OLGA, BB])
                plan = _parse_plan(param)
                self.assertEqual([str(t) for t in plan.turns[1].face_priority], [f"WB@{bb}", "B"])
                self.assertEqual(plan.turns[0].face_priority, ())
                self.assertEqual(len(_parse_battle_policy(param).card.face_priority), 27)

    def test_invalid_priority_configuration_is_rejected(self):
        bad = [
            {**self.PROFILE, "card_policy": {"face_priority": "WB@merlin"}},
            {**self.PROFILE, "card_policy": {"attackers": ["olga"], "face_priority": "WB@bb"}},
            {**self.PROFILE, "card_policy": {"attackers": "olga"}},
            {**self.PROFILE, "card_policy": {"face_priority": "WX"}},
        ]
        for profile in bad:
            with self.subTest(profile=profile["card_policy"]), self.assertRaises(ValueError):
                apply_profile({"roster_profile": profile}, (OLGA, KOYAN, BB))


if __name__ == "__main__":
    unittest.main()
