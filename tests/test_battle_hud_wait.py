"""出卡后等待：战场 HUD 仍在时不盲点右上角，过渡画面过久才在站位区轻点；结算页照旧盲点。"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "agent/custom")]
from battle.core.enums import Scene
from battle.runtime import runtime as runtime_module
from battle.runtime.runtime import AutoBattleRuntime

HUD = runtime_module._BATTLE_HUD_NODE


class BattleHudWaitTests(unittest.TestCase):
    def run_wait(self, schedule, *, timeout=120, hud_node=True, handle_story=True):
        """schedule: [(持续秒数, 场景, HUD 可见)]，按模拟时钟切换画面。"""
        runtime = AutoBattleRuntime.__new__(AutoBattleRuntime)
        clock = [0.0]

        def frame():
            elapsed = 0.0
            for seconds, scene, hud in schedule:
                elapsed += seconds
                if clock[0] < elapsed:
                    return (scene, hud)
            return (schedule[-1][1], schedule[-1][2])

        def recognize(name, image, **kwargs):
            return NS(hit=name == HUD and image[1])

        runtime.controller = NS(post_screencap=lambda: NS(wait=lambda: NS(get=frame)))
        runtime.ctx = NS(
            tasker=NS(stopping=False),
            get_node_data=lambda name: ({} if name == HUD and not hud_node else {"enabled": True}),
            run_recognition=Mock(side_effect=recognize),
            run_task=Mock(return_value=NS(status=NS(succeeded=True))),
        )
        runtime.executor = NS(tap_top_right_close=Mock(), tap_battle_blank=Mock())

        def sleep(seconds):
            clock[0] += seconds

        def tap_time(*_args):
            clock[0] += 4.0   # 实机每轮截图与识别约 4 秒

        runtime.executor.tap_top_right_close.side_effect = tap_time
        with patch("battle.runtime.runtime.time.monotonic", side_effect=lambda: clock[0]), \
                patch("battle.runtime.runtime.time.sleep", side_effect=sleep), \
                patch("battle.runtime.runtime.perception.detect_scene",
                      side_effect=lambda ctx, im, **_kwargs: im[0]):
            ok = runtime._wait_until((Scene.MAIN_BATTLE, Scene.VICTORY, Scene.DEFEAT),
                                     timeout, tap_close=True, handle_story=handle_story)
        return ok, runtime.executor

    def test_short_transition_with_hud_waits_without_any_tap(self):
        ok, executor = self.run_wait([(30, Scene.UNKNOWN, True), (5, Scene.MAIN_BATTLE, True)])
        self.assertTrue(ok)
        executor.tap_top_right_close.assert_not_called()
        executor.tap_battle_blank.assert_not_called()

    def test_long_transition_taps_blank_area_with_spacing(self):
        ok, executor = self.run_wait([(90, Scene.UNKNOWN, True), (5, Scene.MAIN_BATTLE, True)])
        self.assertTrue(ok)
        executor.tap_top_right_close.assert_not_called()
        # 45 秒后第一次，之后至少隔 20 秒：45、65、85 秒附近共三次。
        self.assertEqual(executor.tap_battle_blank.call_count, 3)

    def test_result_pages_without_hud_keep_top_right_taps(self):
        ok, executor = self.run_wait([(20, Scene.UNKNOWN, False), (5, Scene.VICTORY, False)])
        self.assertTrue(ok)
        self.assertGreater(executor.tap_top_right_close.call_count, 0)
        executor.tap_battle_blank.assert_not_called()

    def test_hud_disappearing_resets_the_stall_timer(self):
        ok, executor = self.run_wait([(40, Scene.UNKNOWN, True), (8, Scene.UNKNOWN, False),
                                      (40, Scene.UNKNOWN, True), (5, Scene.MAIN_BATTLE, True)])
        self.assertTrue(ok)
        self.assertGreater(executor.tap_top_right_close.call_count, 0)
        executor.tap_battle_blank.assert_not_called()

    def test_other_waits_keep_original_blind_tap(self):
        ok, executor = self.run_wait([(20, Scene.UNKNOWN, True), (5, Scene.MAIN_BATTLE, True)],
                                     handle_story=False)
        self.assertTrue(ok)
        self.assertGreater(executor.tap_top_right_close.call_count, 0)
        executor.tap_battle_blank.assert_not_called()

    def test_old_resources_without_node_keep_original_blind_tap(self):
        ok, executor = self.run_wait([(20, Scene.UNKNOWN, True), (5, Scene.MAIN_BATTLE, True)],
                                     hud_node=False)
        self.assertTrue(ok)
        self.assertGreater(executor.tap_top_right_close.call_count, 0)
        executor.tap_battle_blank.assert_not_called()


if __name__ == "__main__":
    unittest.main()
