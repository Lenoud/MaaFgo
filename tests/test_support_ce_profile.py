"""队伍方案里的助战礼装筛选：Mac 外部资源的模板查找、ce/ce_mlb 简写与开跑前缺图检查。"""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "agent"), str(ROOT / "agent/custom")]
from maa.agent.agent_server import AgentServer
with patch.object(AgentServer, "custom_action", lambda *args: lambda cls: cls):
    import support_action as support

spec = importlib.util.spec_from_file_location("mac_adb_runner", ROOT / "tools/mac_adb_runner.py")
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

PACK_ID = 9900001          # 不在内置中文名表里的编号，只能从生成包里找到
BUILTIN_NAME = "测试内置礼装"


def make_resources(base, *, pack=True, builtin=True):
    resources = Path(base) / "assets" / "resource"
    (resources / "base" / "pipeline").mkdir(parents=True)
    if builtin:
        for state in ("满破", "非满破"):
            folder = resources / "base" / "image" / "lizhuang" / state
            folder.mkdir(parents=True)
            (folder / f"{BUILTIN_NAME}.png").write_bytes(b"png")
    if pack:
        folder = resources / "SupportCE"
        templates = {}
        for state in ("满破", "非满破"):
            (folder / state).mkdir(parents=True)
            (folder / state / f"f_{PACK_ID}0.png").write_bytes(b"png")
            templates[state] = f"{state}/f_{PACK_ID}0.png"
        manifest = {"schemaVersion": 1, "type": "maafgo-support-ce", "name": "测试包", "version": "1",
                    "equips": [{"id": PACK_ID, "name": "生成包礼装", "templates": templates}]}
        (folder / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    return resources


class SupportCEProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.temp = Path(temp.name)

    def test_ce_shorthand_maps_ids_names_and_limit_break(self):
        attach = runner.support_attach({"servant": "604200", "ce": [9400340, "9400340", "迦勒底午茶时光"],
                                        "ce_mlb": True})
        self.assertNotIn("ce", attach)
        self.assertNotIn("ce_mlb", attach)
        self.assertEqual(attach["礼装状态"], "满破")
        self.assertEqual(attach["普通助战-礼装-满破"], ["support-ce:9400340", "迦勒底午茶时光.png"])
        for mlb in (None, False):
            with self.subTest(mlb=mlb):
                value = {"ce": "黑之圣杯.png"}
                if mlb is not None:
                    value["ce_mlb"] = mlb
                attach = runner.support_attach(value)
                self.assertEqual(attach["礼装状态"], "任意")
                self.assertEqual(attach["普通助战-礼装-任意"], ["黑之圣杯.png"])

    def test_native_keys_pass_through_and_bad_shorthand_is_rejected(self):
        native = {"servant": "604200", "礼装状态": "满破", "普通助战-礼装-满破": "黑之圣杯.png"}
        self.assertEqual(runner.support_attach(native), native)
        for bad in ({"ce_mlb": True}, {"ce": []}, {"ce": True}, {"ce": "../x"},
                    {"ce": 0}, {"ce": "万华镜", "ce_mlb": "yes"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                runner.support_attach(bad)

    def test_profile_override_keeps_ce_choice_over_runner_defaults(self):
        profile = {"roles": {"a": {"servant_id": "4000100"}},
                   "support": {"servant": "604200", "ce": 9400340, "ce_mlb": True}}
        attach = runner.battle_profile_overrides(profile)["助战action"]["attach"]
        self.assertEqual(attach["礼装状态"], "满破")
        self.assertEqual(attach["普通助战-礼装-满破"], ["support-ce:9400340"])
        self.assertNotIn("support", runner.battle_profile_overrides(profile)["主线-配置"]["attach"]["roster_profile"])

    def test_missing_templates_are_reported_before_connecting(self):
        resources = make_resources(self.temp)
        attach = runner.support_attach({"ce": [PACK_ID, BUILTIN_NAME, 9900002, "不存在的礼装"], "ce_mlb": True})
        self.assertEqual(runner.missing_support_ce(attach, resources), ["support-ce:9900002", "不存在的礼装.png"])
        # 不限礼装（原生默认 0_空.png 字符串）不做检查。
        self.assertEqual(runner.missing_support_ce({"礼装状态": "满破", "普通助战-礼装-满破": "0_空.png"},
                                                   resources), [])
        no_pack = make_resources(self.temp / "other", pack=False)
        self.assertEqual(runner.missing_support_ce(runner.support_attach({"ce": PACK_ID}), no_pack),
                         ["support-ce:9900001"])

    def test_agent_reads_generated_pack_from_external_resource_dir(self):
        resources = make_resources(self.temp, builtin=False)
        ce_dir = str(resources / "base" / "image" / "lizhuang")
        with patch.object(support, "is_android", return_value=False):
            with patch.dict(os.environ, {"MAAFGO_RESOURCE_DIR": str(resources)}):
                self.assertEqual(support._ce_pack_sources()[0], (str(resources.parent), True))
                paths = support._ce_template_paths(ce_dir, f"support-ce:{PACK_ID}", "满破")
                self.assertIn(str((resources / "SupportCE" / "满破" / f"f_{PACK_ID}0.png").resolve()), paths)
                self.assertEqual(support._support_ce_name(PACK_ID), "生成包礼装")
            env = {k: v for k, v in os.environ.items() if k != "MAAFGO_RESOURCE_DIR"}
            with patch.dict(os.environ, env, clear=True):
                self.assertEqual(support._ce_pack_sources(), ((support._ROOT_DIR, False),))

    def test_external_dir_without_pack_or_with_other_name_is_ignored(self):
        bare = make_resources(self.temp, pack=False)
        other = self.temp / "renamed"
        (other / "SupportCE").mkdir(parents=True)
        (other / "SupportCE" / "manifest.json").write_text("{}", encoding="utf-8")
        with patch.object(support, "is_android", return_value=False):
            for path in (bare, other):
                with self.subTest(path=path.name), patch.dict(os.environ, {"MAAFGO_RESOURCE_DIR": str(path)}):
                    self.assertEqual(support._ce_pack_sources(), ((support._ROOT_DIR, False),))


if __name__ == "__main__":
    unittest.main()
