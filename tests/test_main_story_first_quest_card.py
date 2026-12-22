"""终章等带 dispFirstQuest 的战役：地图右上「下一个」卡片入口，以及启动时停在战斗中途的接管。"""
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

from test_main_story import ROOT, runner
from main_story_action import StoryStopped

CARD = {"主线-地图菜单", "主线-下一关卡片"}


class FirstQuestCardTests(unittest.TestCase):
    def test_locate_returns_card_without_touching_map(self):
        r, c = runner([CARD])
        self.assertTrue(r.locate().hit)
        self.assertEqual(c.actions, [])
        self.assertEqual(r._target_node, "主线-下一关卡片")

    def test_card_story_quest_clicks_card_then_start_and_returns_on_card_map(self):
        r, c = runner([CARD, {"主线-纯剧情任务开始"}, {"跳过剧情-点击跳过"},
                       {"跳过剧情-确认跳过"}, CARD, CARD])
        self.assertEqual(r.enter(r.locate()), "story")
        self.assertEqual([n for n, _ in c.actions], [
            "主线-下一关卡片", "主线-纯剧情任务开始", "跳过剧情-点击跳过", "跳过剧情-确认跳过"])
        # 下一次定位重新按列表 NEXT 起步，不沿用上一关的卡片入口。
        self.assertIsNone(r._target_node)

    def test_unresponsive_card_is_reclicked_from_fresh_frames_then_stops(self):
        r, c = runner([CARD])
        with self.assertRaisesRegex(StoryStopped, "点击无效"):
            r.enter(r.locate())
        self.assertEqual([n for n, _ in c.actions], ["主线-下一关卡片"] * 3)

    def test_normal_map_next_marker_in_card_label_area_uses_map_next(self):
        # 普通地图（有 UI 隐藏控件）上「下一个」箭头恰好落在卡片标签区域，不能按卡片偏移点击。
        normal_map = {"主线-地图菜单", "主线-地图控件", "主线-下一关卡片", "主线-地图NEXT"}
        r, c = runner([normal_map, {"主线-副本列表信息"}, {"主线-副本列表信息", "主线-列表NEXT"}])
        self.assertIsNotNone(r.locate())
        self.assertEqual([n for n, _ in c.actions], ["主线-地图NEXT"])
        self.assertIsNone(r._target_node)
        r, _ = runner()
        self.assertIsNone(r.first_quest_card(normal_map))
        self.assertTrue(r.returned_to_map(normal_map))

    def test_list_next_path_is_unchanged(self):
        r, c = runner([{"跳过剧情-点击跳过"}, {"跳过剧情-确认跳过"}, {"主线-副本列表信息"}])
        self.assertEqual(r.enter(NS(box=[1, 1, 1, 1])), "story")
        self.assertEqual(c.actions[0][0], "主线-列表NEXT")

    def test_settlement_and_retreat_accept_card_map_as_returned(self):
        r, c = runner([{"作战成功_结束战斗"}, CARD, CARD])
        r.settle()
        self.assertEqual([n for n, _ in c.actions], ["作战成功_结束战斗"])
        r, _ = runner()
        self.assertTrue(r.returned_to_map(CARD))
        self.assertFalse(r.returned_to_map({"主线-地图菜单"}))


class BattleTakeoverTests(unittest.TestCase):
    def test_run_started_mid_battle_takes_over_with_unknown_roster(self):
        r, c = runner([{"进本-战斗主界面已出现"}])
        self.assertIsNone(r.locate())
        self.assertEqual(c.actions, [])
        team = r._handoff_battle_param()["chaldea_share"]["team"]
        self.assertEqual(team, {"onFieldSvts": [None] * 3, "backupSvts": [None] * 3})

    def test_explicit_resume_roster_still_wins(self):
        roster = ["604200", None, None, None, None, None]
        r, _ = runner([{"进本-战斗主界面已出现"}], {"resume_roster": roster})
        self.assertIsNone(r.locate())
        self.assertFalse(r._resume_unknown_roster)
        team = r._handoff_battle_param()["chaldea_share"]["team"]
        self.assertEqual(team["onFieldSvts"][0], {"svtId": "604200"})

    def test_battle_screen_after_progress_is_not_taken_over(self):
        r, _ = runner([{"进本-战斗主界面已出现"}], {"transition_timeout": 10})
        r.completed = 1
        with self.assertRaises(StoryStopped):
            r.locate()
        self.assertNotIn("chaldea_share", r._handoff_battle_param())


class FirstQuestCardPipelineTests(unittest.TestCase):
    def test_card_node_requires_menu_and_label_and_clicks_title_band(self):
        nodes = json.loads((ROOT / "assets/resource/base/pipeline/自动推主线.json").read_text("utf-8"))
        card, label = nodes["主线-下一关卡片"], nodes["主线-下一关卡片文字"]
        self.assertEqual(card["recognition"]["param"],
                         {"all_of": ["主线-地图菜单", "主线-下一关卡片文字"], "box_index": 1})
        self.assertEqual(label["recognition"]["type"], "OCR")
        self.assertEqual(label["recognition"]["param"]["expected"], ["^下一个$"])
        # 2026-12-22 国服实拍「下一个」框 [639,99,127,51]：点击框须落在关卡名与右侧奖励图标之间。
        box, offset = [639, 99, 127, 51], card["action"]["param"]["target_offset"]
        x, y, w, h = (a + b for a, b in zip(box, offset))
        self.assertTrue(830 <= x and x + w <= 1090 and 130 <= y and y + h <= 175)


if __name__ == "__main__":
    unittest.main()
