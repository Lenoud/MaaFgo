"""AP 果实优先级与确认流程的离线测试；不连接设备。"""
import re
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "agent/custom")]

import ap_action
from ap_action import (APPLE_LABELS, ReplenishApPriority, apple_kind_from_text,
                       choose_priority_apple, parse_apple_amount, refill_limits)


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


    def test_silver_misread_is_still_silver(self):
        self.assertEqual(apple_kind_from_text("自银果实"), "silver")
        self.assertEqual(parse_apple_amount("自银果实的消耗数：1个"), 1)

    def test_held_count(self):
        self.assertEqual(ap_action.parse_held_count("142 个持有"), 142)
        self.assertEqual(ap_action.parse_held_count("1,024个持有"), 1024)
        self.assertIsNone(ap_action.parse_held_count("持有"))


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


class _LimitedContext(_FakeContext):
    """在原假上下文上加入多种可用果实、节点 attach 和任务编号。"""

    def __init__(self, available, attach, job_id=1, amount=2):
        super().__init__(None)
        self.kinds, self.attach, self.job_id, self.amount = list(available), attach, job_id, amount
        self.chosen = None

    def get_node_data(self, name):
        return {"attach": self.attach} if name == "全局-吃体力按优先级" else None

    def get_task_job(self):
        return NS(job_id=self.job_id)

    def run_action(self, name, box, pipeline_override=None):
        if name == "全局-吃体力按优先级点击" and self.phase == "options":
            self.chosen = next(kind for kind, label in APPLE_LABELS.items() if box == [1, 2, 3, 4] and kind in self.kinds and kind == self._last)
        return super().run_action(name, box, pipeline_override)

    def run_recognition(self, name, image, pipeline_override=None):
        param = pipeline_override[name]["recognition"]["param"]
        expected = param["expected"][0]
        for kind, label in APPLE_LABELS.items():
            if label not in expected or kind not in self.kinds:
                continue
            if self.phase == "options":
                self._last = kind
                return NS(hit=True, box=[1, 2, 3, 4], best_result=NS(text=label, box=[1, 2, 3, 4]))
            if kind == self.chosen and param["roi"][1] == 116:
                return NS(hit=True, box=[5, 6, 7, 8], best_result=NS(text=label, box=[5, 6, 7, 8]))
            if kind == self.chosen and param["roi"][1] == 346:
                return NS(hit=True, box=[9, 10, 11, 12],
                          best_result=NS(text=f"{label}的消耗数：{self.amount}个", box=[9, 10, 11, 12]))
        if self.phase == "confirm" and re.search(r"决定", expected):
            return NS(hit=True, box=[13, 14, 15, 16], best_result=NS(text="决定", box=[13, 14, 15, 16]))
        return NS(hit=False, best_result=None)


def _run(context):
    return ReplenishApPriority().run(context, NS(node_name="全局-吃体力按优先级"))


@patch("ap_action.time.sleep", return_value=None)
class RefillLimitTests(unittest.TestCase):
    def setUp(self):
        ap_action._USAGE.clear()

    def test_limits_parse_and_reject_bad_values(self, _sleep):
        self.assertEqual(refill_limits({}), (None, {}))
        self.assertEqual(refill_limits({"max_refills": 3, "max_items": {"gold": 1}}), (3, {"gold": 1}))
        for bad in ({"max_refills": -1}, {"max_refills": "3"}, {"max_items": {"stone": 1}},
                    {"max_items": {"gold": 1.5}}, {"max_items": ["gold"]}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                refill_limits(bad)

    def test_refill_count_limit_stops_before_touching_the_dialog(self, _sleep):
        first = _LimitedContext(["copper"], {"max_refills": 1})
        self.assertTrue(_run(first).success)
        self.assertEqual(first.tasks, [])
        second = _LimitedContext(["copper"], {"max_refills": 1})
        self.assertTrue(_run(second).success)
        self.assertEqual(second.tasks, ["全局-体力不足"])
        self.assertEqual(second.actions, [])
        other_task = _LimitedContext(["copper"], {"max_refills": 1}, job_id=2)
        self.assertTrue(_run(other_task).success)
        self.assertEqual(other_task.tasks, [])

    def test_capped_fruit_is_skipped_in_favour_of_next_priority(self, _sleep):
        context = _LimitedContext(["copper", "silver"], {"max_items": {"copper": 0}}, amount=1)
        self.assertTrue(_run(context).success)
        self.assertEqual(context.chosen, "silver")
        self.assertEqual(ap_action._USAGE[1], {"refills": 1, "items": {"silver": 1}})

    def test_amount_over_cap_never_clicks_decide(self, _sleep):
        context = _LimitedContext(["gold"], {"max_items": {"gold": 1}}, amount=2)
        self.assertTrue(_run(context).success)
        self.assertEqual(context.tasks, ["全局-体力不足"])
        self.assertEqual([name for name, *_ in context.actions],
                         ["全局-吃体力选择铜", "全局-吃体力按优先级点击"])
        self.assertEqual(ap_action._USAGE[1], {"refills": 0, "items": {}})


class _RowsContext(_FakeContext):
    """按行返回果实名称、持有量和用量，复现 2026-12-25 赤铜只剩 1 个的画面。"""

    ROWS = {"silver": 151, "bronze": 299, "copper": 446}

    def __init__(self, stock):
        super().__init__(None)
        self.stock, self.chosen, self.clicked = stock, None, []

    def get_task_job(self):
        return NS(job_id=id(self))

    def run_action(self, name, box, pipeline_override=None):
        if name == "全局-吃体力按优先级点击" and self.phase == "options":
            kind = next(kind for kind, y in self.ROWS.items() if box[1] == y)
            self.clicked.append(kind)
            held, need = self.stock[kind]
            if not str(held).isdecimal() or int(held) < need:  # 置灰的按钮点了没有反应
                return NS(success=True)
            self.chosen = kind
        return super().run_action(name, box, pipeline_override)

    def run_recognition(self, name, image, pipeline_override=None):
        param = pipeline_override[name]["recognition"]["param"]
        x, y, w, h = param["roi"]
        texts = []
        if self.phase == "options":
            for kind, row in self.ROWS.items():
                held, need = self.stock[kind]
                texts += [([453, row, 119, 37], APPLE_LABELS[kind].replace("白", "自")),
                          ([850, row, 119, 33], f"{held}个持有"),
                          ([454, row + 66, 267, 28], f"消耗{need}个，回复行动力+40")]
        else:
            label = APPLE_LABELS[self.chosen]
            texts = [([460, 130, 119, 37], label), ([480, 355, 300, 28], f"{label}的消耗数：1个"),
                     ([800, 570, 60, 30], "决定")]
        for box, text in texts:
            inside = x <= box[0] and y <= box[1] and box[0] + box[2] <= x + w and box[1] + box[3] <= y + h
            if inside and any(re.search(pattern, text) for pattern in param["expected"]):
                return NS(hit=True, box=box, best_result=NS(text=text, box=box))
        return NS(hit=False, best_result=None)


@patch("ap_action.time.sleep", return_value=None)
class ShortageTests(unittest.TestCase):
    def pick(self, copper, bronze, silver):
        context = _RowsContext({"copper": copper, "bronze": bronze, "silver": silver})
        self.assertTrue(ReplenishApPriority().run(context, None).success)
        return context

    def test_enough_copper_is_still_first(self, _sleep):
        self.assertEqual(self.pick((4, 4), (38, 1), (142, 1)).chosen, "copper")

    def test_short_copper_falls_through_to_bronze(self, _sleep):
        self.assertEqual(self.pick((1, 4), (38, 1), (142, 1)).chosen, "bronze")

    def test_empty_bronze_falls_through_to_misread_silver(self, _sleep):
        self.assertEqual(self.pick((1, 4), (0, 1), (142, 1)).chosen, "silver")

    def test_unreadable_grey_bronze_is_skipped_after_a_dead_click(self, _sleep):
        """2026-12-26 国服：青铜「0个持有」读成「①个持有」，点击没有反应。"""
        context = self.pick((2, 4), ("①", 1), (142, 1))
        self.assertEqual(context.clicked, ["bronze", "silver"])
        self.assertEqual(context.chosen, "silver")

    def test_all_dead_clicks_stop_without_confirming(self, _sleep):
        context = self.pick((2, 4), ("①", 1), ("①", 1))
        self.assertIsNone(context.chosen)
        self.assertEqual(context.tasks, ["全局-体力不足"])

    def test_all_short_stops_without_clicking(self, _sleep):
        context = self.pick((1, 4), (0, 1), (0, 1))
        self.assertIsNone(context.chosen)
        self.assertEqual(context.tasks, ["全局-体力不足"])


if __name__ == "__main__":
    unittest.main()
