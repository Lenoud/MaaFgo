"""队伍方案里的助战礼装筛选：Mac 外部资源的模板查找、ce/ce_mlb 简写与开跑前缺图检查。"""
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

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


class SupportCERelaxTests(unittest.TestCase):
    """刷新若干次仍没有带指定礼装的目标从者时放宽礼装，其余条件不变；未设置时保持严格。"""

    def setUp(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import test_support_fallback as harness   # 用模块引用，避免把它的用例重复收进本文件
        self.harness = harness
        harness.sessions.stop_owner("")
        self.addCleanup(harness.sessions.stop_owner, "")
        for target in ("support_action.time.sleep", "support_action.mfaalog.info",
                       "support_action.mfaalog.error", "support_action.mfaalog.warning"):
            item = patch(target)
            item.start()
            self.addCleanup(item.stop)
        item = patch("support_action.MAX_SWIPE_BEFORE_REFRESH", 2)
        item.start()
        self.addCleanup(item.stop)

    def context(self, relax=None, fail_on_refresh=None):
        ctx = self.harness.Context(enabled=False)
        ctx.attach.update({"礼装状态": "满破", "普通助战-礼装-满破": ["support-ce:9403520"]})
        if relax is not None:
            ctx.attach["ce_relax_after_refresh"] = relax
        original = ctx.run_task

        def run_task(entry, pipeline_override=None):
            if entry == "助战刷新" and fail_on_refresh and ctx.refreshes + 1 >= fail_on_refresh:
                ctx.entries.append(entry)
                ctx.refreshes += 1
                return NS(status=NS(succeeded=False))
            return original(entry, pipeline_override)

        ctx.run_task = run_task
        return ctx

    def search(self, ctx):
        # 从者及其余条件总能匹配，礼装永远不匹配：只有放宽礼装后才会选中。
        action = support.SupportAction()
        mocks = {
            "_get_servant_map": {"test": {"images": ["test.png"]}},
            "_get_detector": NS(detect=lambda image: [(0, 0, 100, 100, .99)]),
            "_init_scale": None, "_tap": None, "_swipe": None, "_shot_base": object(),
            "_ref_shift": (0, 0), "_match_ce": False, "_match_servant": True,
            "_check_active_skills": True, "_match_level": True, "_match_np": True,
            "_match_bond": True, "_match_passive": True, "_restore_active_skill_view": True,
        }
        for name, value in mocks.items():
            setattr(action, name, Mock(return_value=value))
        action._ensure_skill_view = Mock(side_effect=lambda *args: args[-1])
        result = action.run(ctx, NS(node_name="助战action", custom_action_param="{}"))
        return result, action

    def test_relax_after_configured_refreshes_keeps_servant_requirement(self):
        ctx = self.context(relax=1)
        result, action = self.search(ctx)
        self.assertTrue(result.success)
        self.assertEqual(ctx.refreshes, 2)
        self.assertTrue(action._match_ce.called)
        self.assertTrue(action._match_servant.called)

    def test_without_option_ce_stays_strict(self):
        ctx = self.context(fail_on_refresh=3)
        result, action = self.search(ctx)
        self.assertFalse(result.success)
        self.assertEqual(ctx.refreshes, 3)
        self.assertTrue(action._match_ce.called)

    def test_invalid_option_is_rejected(self):
        for value in (-1, 21, True, "1", 1.5):
            with self.subTest(value=value), self.assertRaises(ValueError):
                support._ce_relax_after_refresh({"ce_relax_after_refresh": value})
        self.assertIsNone(support._ce_relax_after_refresh({}))
        self.assertEqual(support._ce_relax_after_refresh({"ce_relax_after_refresh": 0}), 0)


if __name__ == "__main__":
    unittest.main()
