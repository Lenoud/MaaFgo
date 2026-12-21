"""AP 果实优先级与确认流程的离线测试；不连接设备。"""
import re
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "agent/custom")]

from ap_action import (APPLE_LABELS, ReplenishApPriority, apple_kind_from_text,
                       choose_priority_apple, parse_apple_amount)


class ParserTests(unittest.TestCase):
    def test_priority_uses_copper_before_later_fruits(self):
        self.assertEqual(choose_priority_apple(["黄金果实", "白银果实", "赤铜果实"]), "copper")

    def test_priority_uses_bronze_when_copper_is_absent(self):
        self.assertEqual(choose_priority_apple(["白银果实", "青 铜 果实", "黄金果实"]), "bronze")

    def test_priority_falls_back_to_silver_then_gold(self):
        self.assertEqual(choose_priority_apple(["白银果实 x 2", "黄金果实"]), "silver")
        self.assertEqual(choose_priority_apple(["黄金果实×1"]), "gold")

    def test_unknown_ocr_does_not_select_a_fruit(self):
        self.assertIsNone(choose_priority_apple(["圣晶石", "AP", "没有库存"]))
        self.assertEqual(apple_kind_from_text("青 铜 果实×3"), "bronze")

    def test_confirm_amount_accepts_only_one_to_five(self):
        self.assertEqual(parse_apple_amount("赤铜果实的消耗数：1个"), 1)
        self.assertEqual(parse_apple_amount("白银果实的消耗数: 5 个"), 5)
        self.assertIsNone(parse_apple_amount("黄金果实的消耗数：0个"))
        self.assertIsNone(parse_apple_amount("黄金果实的消耗数：6个"))


class _FakeContext:
    def __init__(self, available):
        self.available = available
        self.phase = "options"
        self.actions = []
        self.tasks = []
        self.tasker = NS(stopping=False, controller=NS(
            post_screencap=lambda: NS(wait=lambda: NS(get=lambda: object()))))

    def run_action(self, name, box, pipeline_override=None):
        self.actions.append((name, box, pipeline_override))
        if name == "全局-吃体力按优先级点击":
            self.phase = "confirm"
        return NS(success=True)

    def run_task(self, name, pipeline_override=None):
        self.tasks.append(name)
        return NS(status=NS(succeeded=True))

    def run_recognition(self, name, image, pipeline_override=None):
        param = pipeline_override[name]["recognition"]["param"]
        expected = param["expected"][0]
        for kind, label in APPLE_LABELS.items():
            if label not in expected:
                continue
            if self.phase == "options" and kind == self.available:
                return NS(hit=True, box=[1, 2, 3, 4], best_result=NS(text=label, box=[1, 2, 3, 4]))
            if self.phase == "confirm" and kind == self.available and param["roi"][1] == 116:
                return NS(hit=True, box=[5, 6, 7, 8], best_result=NS(text=label, box=[5, 6, 7, 8]))
            if self.phase == "confirm" and kind == self.available and param["roi"][1] == 346:
                return NS(hit=True, box=[9, 10, 11, 12], best_result=NS(text=f"{label}的消耗数：2个", box=[9, 10, 11, 12]))
        if self.phase == "confirm" and re.search(r"决定", expected):
            return NS(hit=True, box=[13, 14, 15, 16], best_result=NS(text="决定", box=[13, 14, 15, 16]))
        return NS(hit=False, best_result=None)


class ActionTests(unittest.TestCase):
    @patch("ap_action.time.sleep", return_value=None)
    def test_selects_first_available_fruit_and_confirms_it(self, _sleep):
        context = _FakeContext("silver")
        result = ReplenishApPriority().run(context, None)
        self.assertTrue(result.success)
        self.assertEqual(context.tasks, [])
        self.assertEqual([action[0] for action in context.actions], [
            "全局-吃体力选择铜",
            "全局-吃体力按优先级点击",
            "全局-吃体力按优先级点击",
        ])

    @patch("ap_action.time.sleep", return_value=None)
    def test_stops_at_ap_node_when_all_fruits_are_absent(self, _sleep):
        context = _FakeContext(None)
        result = ReplenishApPriority().run(context, None)
        self.assertTrue(result.success)
        self.assertEqual(context.tasks, ["全局-体力不足"])
        self.assertEqual(len(context.actions), 1)


if __name__ == "__main__":
    unittest.main()
