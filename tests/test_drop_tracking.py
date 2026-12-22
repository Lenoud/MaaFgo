"""战利品页掉落记录、计数与按掉落停止的离线回归；不联网、不连接设备。"""
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace as NS
import unittest
from unittest.mock import patch

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "agent/custom")]
import drop_action
from battle.perception import drop_counter


def make_icon(seed):
    """带透明通道的随机纹理椭圆，模拟 Atlas 物品图标。"""
    rng = np.random.default_rng(seed)
    icon = np.zeros((128, 128, 4), np.uint8)
    icon[:, :, :3] = rng.integers(0, 255, (128, 128, 3), dtype=np.uint8)
    alpha = np.zeros((128, 128), np.uint8)
    cv2.ellipse(alpha, (64, 64), (54, 40), 15, 0, 360, 255, -1)
    icon[:, :, 3] = alpha
    return icon


def paste(screen, icon, x, y, scale=0.6, frame=(40, 90, 160)):
    size = round(128 * scale)
    cv2.rectangle(screen, (x - 6, y - 6), (x + size + 6, y + size + 6), frame, -1)
    small = cv2.resize(icon, (size, size), interpolation=cv2.INTER_AREA)
    alpha = cv2.resize(icon[:, :, 3], (size, size), interpolation=cv2.INTER_NEAREST) > 128
    patch_ = screen[y:y + size, x:x + size]
    patch_[alpha] = small[:, :, :3][alpha]


def drop_screen(target, other, n_target):
    rng = np.random.default_rng(1)
    screen = rng.integers(0, 60, (720, 1280, 3), dtype=np.uint8)
    for i in range(n_target):
        paste(screen, target, 120 + i * 130, 160)
    paste(screen, other, 120, 320, frame=(60, 140, 60))
    return screen


class DropCounterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.target, self.other = make_icon(11), make_icon(22)
        self.paths = []
        for name, icon in (("target", self.target), ("other", self.other)):
            path = Path(self.tmp.name, f"{name}.png"); cv2.imwrite(str(path), icon); self.paths.append(path)

    def tearDown(self):
        self.tmp.cleanup()

    def test_counts_every_cell_of_the_target_only(self):
        screen = drop_screen(self.target, self.other, 3)
        target, other = (drop_counter.load_icon(p) for p in self.paths)
        self.assertIsNotNone(target.mask)
        found = drop_counter.find_icon(screen, target)
        self.assertEqual(len(found), 3)
        self.assertEqual(sorted(x for x, *_ in found), [120, 250, 380])
        self.assertEqual(drop_counter.count_icon(screen, other), 1)

    def test_empty_page_counts_zero(self):
        screen = np.random.default_rng(5).integers(0, 60, (720, 1280, 3), dtype=np.uint8)
        self.assertEqual(drop_counter.count_icon(screen, drop_counter.load_icon(self.paths[0])), 0)


class _Context:
    def __init__(self, attach, enabled=True):
        self.on_page, self.calls = True, 0
        self.node = {"enabled": enabled, "attach": attach}

    def get_node_data(self, name):
        return self.node if name == drop_action.NODE else None

    def get_task_job(self):
        return NS(job_id=7)

    def run_recognition(self, name, image, override=None):
        assert name == drop_action.PAGE_NODE
        self.calls += 1
        return NS(hit=self.on_page)


class DropRecordTests(unittest.TestCase):
    def setUp(self):
        drop_action._STATES.clear(); drop_action._ICONS.clear(); drop_action._SCALES.clear()
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.cache, self.runtime = root / "cache", root / "runtime"
        (self.cache / "items").mkdir(parents=True); (self.cache / "equip").mkdir()
        (self.cache / "atlas-CN-nice_item.json").write_text(json.dumps(
            [{"id": 6503, "name": "英雄之证", "originalName": "英雄之证"},
             {"id": 6505, "name": "虚影之尘", "originalName": "虚影之尘"}], ensure_ascii=False), encoding="utf-8")
        self.target, self.other = make_icon(11), make_icon(22)
        cv2.imwrite(str(self.cache / "items/6503.png"), self.target)
        cv2.imwrite(str(self.cache / "equip/9400340.png"), self.other)
        (self.cache / "equip/9400340.json").write_text(json.dumps({"name": "测试礼装", "face": "x"}), encoding="utf-8")
        self.env = patch.dict(os.environ, {"MAAFGO_CACHE_DIR": str(self.cache), "MAAFGO_RUNTIME_DIR": str(self.runtime)})
        self.env.start()

    def tearDown(self):
        self.env.stop(); self.tmp.cleanup()

    def test_config_resolves_names_offline_and_rejects_bad_entries(self):
        config = drop_action.parse_config({"items": [{"name": "英雄之证", "stop_at": 3}, {"id": 6505}],
                                           "ces": [{"id": 9400340, "stop_at": 1}]})
        self.assertEqual([(t.kind, t.id, t.name, t.stop_at) for t in config.targets],
                         [("item", 6503, "英雄之证", 3), ("item", 6505, "虚影之尘", None), ("ce", 9400340, "测试礼装", 1)])
        for bad in ({"items": [{"name": "不存在的素材"}]}, {"items": [{"stop_at": 1}]},
                    {"items": [{"id": 6503, "stop_at": 0}]}, {"ces": [{"id": "9400340"}]},
                    {"max_screenshots": -1}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                drop_action.parse_config(bad)

    def test_records_once_per_page_accumulates_and_stops(self):
        context = _Context({"items": [{"name": "英雄之证", "stop_at": 3}], "ces": [{"id": 9400340}]})
        screen = drop_screen(self.target, self.other, 2)
        first = drop_action.check_settlement_drops(context, screen)
        self.assertEqual((first.battle, first.counts, first.stop_reason), (1, {"英雄之证": 2, "礼装测试礼装": 1}, None))
        self.assertIsNone(drop_action.check_settlement_drops(context, screen))   # 同一页不重复计数
        context.on_page = False
        self.assertIsNone(drop_action.check_settlement_drops(context, screen))   # 离开后解除锁存
        context.on_page = True
        with self.assertRaises(drop_action.DropStopReached) as raised:
            drop_action.check_settlement_drops(context, screen)
        self.assertIn("英雄之证累计 4≥3", str(raised.exception))
        drops = self.runtime / "drops"
        self.assertEqual(len(list(drops.glob("*.jpg"))), 2)
        summary = json.loads((drops / "summary.json").read_text(encoding="utf-8"))
        self.assertEqual((summary["battles"], summary["totals"]), (2, {"英雄之证": 4, "礼装测试礼装": 2}))
        self.assertEqual(len((drops / "index.jsonl").read_text(encoding="utf-8").splitlines()), 2)

    def test_disabled_node_does_nothing(self):
        context = _Context({"items": [{"name": "英雄之证", "stop_at": 1}]}, enabled=False)
        self.assertIsNone(drop_action.check_settlement_drops(context, drop_screen(self.target, self.other, 2)))
        self.assertEqual(context.calls, 0)
        self.assertFalse((self.runtime / "drops").exists())

    def test_screenshot_only_mode_and_recognition_hits_only_on_stop(self):
        context = _Context({"screenshot": True, "max_screenshots": 1})
        recognizer = drop_action.NativeDropRecord()
        screen = drop_screen(self.target, self.other, 1)
        self.assertIsNone(recognizer.analyze(context, NS(image=screen)))
        context.on_page = False; recognizer.analyze(context, NS(image=screen))
        context.on_page = True; recognizer.analyze(context, NS(image=screen))
        self.assertEqual(len(list((self.runtime / "drops").glob("*.jpg"))), 1)   # 截图数受上限约束
        stopping = _Context({"items": [{"id": 6503, "stop_at": 1}]})
        drop_action._STATES.clear()
        hit = recognizer.analyze(stopping, NS(image=screen))
        self.assertIsNotNone(hit)


class PipelineWiringTests(unittest.TestCase):
    def test_node_is_disabled_by_default_and_follows_every_bond_stop(self):
        base = ROOT / "assets/resource/base/pipeline"
        node = json.loads((base / "掉落记录.json").read_text(encoding="utf-8"))[drop_action.NODE]
        self.assertFalse(node["enabled"])
        self.assertEqual(node["recognition"]["param"]["custom_recognition"], "native_drop_record")
        self.assertEqual(node["action"]["type"], "StopTask")
        pipeline = json.loads((base / "原生自动战斗调度.json").read_text(encoding="utf-8-sig"))
        lists = [v["next"] for v in pipeline.values() if isinstance(v, dict) and "结算-羁绊满停止" in v.get("next", [])]
        self.assertEqual(len(lists), 11)
        for nxt in lists:
            # 上游约束：羁绊满停止第 1、羁绊升级继续第 2；战利品页在羁绊页之后，掉落记录排第 3。
            self.assertEqual(nxt[:3], ["结算-羁绊满停止", "[JumpBack]结算-羁绊升级继续", drop_action.NODE])


if __name__ == "__main__":
    unittest.main()
