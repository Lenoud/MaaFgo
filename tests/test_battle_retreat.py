"""国服战斗中撤退入口：节点引用完整、只在明确证据下点击、失败时以任务失败结束。"""
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
ENTRY_FILE = ROOT / "assets/resource/cn/pipeline/战斗中撤退.json"


def load_layers():
    nodes = {}
    for layer in ("base", "cn"):
        for path in sorted((ROOT / "assets/resource" / layer / "pipeline").rglob("*.json")):
            nodes.update(json.loads(path.read_text("utf-8")))
    return nodes


def references(node):
    names = [name.removeprefix("[JumpBack]") for key in ("next", "on_error") for name in node.get(key, [])]
    param = node.get("recognition", {}).get("param", {})
    names += [item for key in ("all_of", "any_of") for item in param.get(key, []) if isinstance(item, str)]
    return names


class BattleRetreatPipelineTests(unittest.TestCase):
    def setUp(self):
        self.own = json.loads(ENTRY_FILE.read_text("utf-8"))
        self.nodes = load_layers()

    def test_every_reference_exists_in_loaded_layers(self):
        for name, node in self.own.items():
            for ref in references(node):
                with self.subTest(node=name, ref=ref):
                    self.assertIn(ref, self.nodes)

    def test_flow_order_and_guards(self):
        entry = self.own["战斗中撤退"]
        self.assertEqual(entry["next"], ["[JumpBack]战斗撤退-选卡返回", "战斗撤退-续关页撤退",
                                         "战斗撤退-打开战斗菜单"])
        # 续关页只认带亮白底门控的撤退按钮，之后同样走撤退确认框。
        defeat = self.own["战斗撤退-续关页撤退"]
        self.assertEqual(defeat["recognition"]["param"]["all_of"], ["战斗失败_不回主界面"])
        self.assertEqual(defeat["next"], ["战斗撤退-确认撤退"])
        self.assertEqual(len(self.nodes["战斗失败_不回主界面"]["recognition"]["param"]["all_of"]), 2)
        menu = self.own["战斗撤退-打开战斗菜单"]["recognition"]["param"]
        self.assertEqual(menu["all_of"], ["战斗撤退-菜单上字", "战斗撤退-菜单下字"])
        self.assertEqual(self.own["战斗撤退-选择撤退"]["recognition"]["param"]["expected"], ["^撤退$"])
        # 确认框必须复用已带前景正文与决定模板双重门控的节点。
        self.assertEqual(self.own["战斗撤退-确认撤退"]["recognition"]["param"]["all_of"], ["主线-撤退确认"])
        confirm = self.nodes["主线-撤退确认"]["recognition"]["param"]
        self.assertEqual(len(confirm["all_of"]), 2)
        self.assertIn("主线-下一关卡片", self.own["战斗撤退-已回到地图"]["recognition"]["param"]["any_of"])

    def test_every_wait_ends_in_failure_not_silent_success(self):
        for name in ("战斗中撤退", "战斗撤退-续关页撤退", "战斗撤退-打开战斗菜单", "战斗撤退-选择撤退",
                     "战斗撤退-确认撤退"):
            with self.subTest(node=name):
                self.assertEqual(self.own[name]["on_error"], ["战斗撤退-未完成"])
        self.assertEqual(self.own["战斗撤退-未完成"]["next"], ["战斗撤退-失败"])
        self.assertIs(self.own["战斗撤退-失败"]["enabled"], False)

    def test_no_click_on_spending_or_unrecognized_screens(self):
        # 只看识别和动作定义，说明文字里可以写「不点令咒」。
        text = json.dumps({name: {key: value for key, value in node.items() if key not in ("doc", "focus")}
                           for name, node in self.own.items()}, ensure_ascii=False)
        for forbidden in ("DirectHit", "圣晶石", "令咒", "灵脉石"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
