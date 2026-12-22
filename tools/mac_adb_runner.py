"""在 Mac/电脑执行 MaaFgo 原生流程，通过 ADB 控制安卓游戏。"""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]


def deep_merge(base, override):
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def support_next(name):
    return ["[JumpBack]进本-关闭告知弹窗", name,
            "[JumpBack]进本-自动编队确认", "[JumpBack]进本-编成条件提示",
            "[JumpBack]进本-攻略提示关闭", "进本-队伍确认",
            "进本-战斗主界面已出现", "[JumpBack]进本-盲点跳过剧情"]


def story_overrides(limit, princess=False):
    result = {
        "主线-配置": {"attach": {
            "server": "cn", "quest_limit": limit, "battle_mode": "native",
            "transition_timeout": 120, "auto_handle_restrictions": True,
            "use_spirit_stone": False, "retry_without_spirit_stone": False,
            "princess_double_koyan": princess,
        }},
        "原生自动战斗-高级策略配置": {"attach": {
            "native_battle_strategy_source": "default",
        }},
        "全局-战前吃体力": {"next": ["全局-体力不足"]},
    }
    if princess:
        result = deep_merge(result, {
            "进本流程": {"next": support_next("助战action")},
            "助战action": {"attach": {
                "servant": "604200", "class_name": "暗杀者", "class_all": "def",
                "level": 0, "skill_active_1": "10", "skill_active_2": "10",
                "skill_active_3": "10", "fallback_after_refresh": False,
                "礼装状态": "满破", "普通助战-礼装-满破": "0_空.png", "np_level": 0,
                "search_all_support_slots": True, "max_swipes_before_refresh": 48,
                "allow_npc_only_support": True,
                "skill_passive_1": "0", "skill_passive_2": "0",
                "skill_passive_3": "0", "skill_passive_4": "0", "skill_passive_5": "0",
            }, "action": {"param": {"custom_action_param": {"support_type": "normal"}}}},
        })
    return result


def _ce_candidate(value):
    """礼装写成编号（推荐，跨版本稳定）或国服名称；名称可带或不带 .png。"""
    if isinstance(value, bool):
        raise ValueError("support.ce 只接受礼装编号或名称")
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        equip_id = int(value)
        if equip_id <= 0:
            raise ValueError(f"support.ce 礼装编号无效：{value}")
        return f"support-ce:{equip_id}"
    if isinstance(value, str) and value.strip():
        name = value.strip()
        if "/" in name or "\\" in name or ":" in name:
            raise ValueError(f"support.ce 礼装名称不能含路径符号：{name}")
        return name if name.endswith(".png") else name + ".png"
    raise ValueError("support.ce 只接受礼装编号或名称")


def support_attach(support):
    """队伍方案的 support 字段转成 助战action 的 attach。

    除原生键外支持两个简写：ce（礼装，单个或列表，任一命中即可）与 ce_mlb（true 只要
    满破；false 或省略为不限满破状态，同 FGA 的 MLB 勾选）。只作用于普通助战的礼装格。
    """
    attach = dict(support)
    ce = attach.pop("ce", None)
    mlb = attach.pop("ce_mlb", None)
    if ce is None:
        if mlb is not None:
            raise ValueError("support.ce_mlb 需要和 support.ce 一起写")
        return attach
    values = ce if isinstance(ce, list) else [ce]
    if not values:
        raise ValueError("support.ce 不能为空列表；不限礼装时省略 ce")
    if mlb is not None and not isinstance(mlb, bool):
        raise ValueError("support.ce_mlb 只能是 true 或 false")
    status = "满破" if mlb else "任意"
    attach["礼装状态"] = status
    attach[f"普通助战-礼装-{status}"] = list(dict.fromkeys(_ce_candidate(value) for value in values))
    return attach


def missing_support_ce(attach, resources):
    """返回 attach 要求、但识别资源里没有对应状态助战模板的礼装，用于连接手机前报错。"""
    status = attach.get("礼装状态")
    names = attach.get(f"普通助战-礼装-{status}")
    if not isinstance(names, list):
        return []
    agent_dir = str(ROOT / "agent")
    if agent_dir not in sys.path:
        sys.path.insert(0, agent_dir)
    from support_ce import normalized_name, resolve_external_templates
    builtin = json.loads((ROOT / "agent/utils/Chaldea/equip_names_CN.json").read_text(encoding="utf-8-sig"))
    resources = Path(resources).resolve()
    lizhuang = resources / "base" / "image" / "lizhuang"
    states = ("满破", "非满破") if status == "任意" else (status,)
    packs = [(ROOT, False)]
    if resources.name == "resource":
        packs.insert(0, (resources.parent, True))
    missing = []
    for name in names:
        equip_id, filename = None, name
        if name.startswith("support-ce:"):
            equip_id = int(name.split(":", 1)[1])
            known = builtin.get(str(equip_id))
            filename = normalized_name(known) + ".png" if known else f"f_{equip_id}0.png"
        found = any((lizhuang / state / filename).is_file()
                    or any(resolve_external_templates(root, filename, state, equip_id, bundled=bundled)
                           for root, bundled in packs)
                    for state in states)
        if not found:
            missing.append(name)
    return missing


def party_setup(profile):
    """队伍方案的 entry_party 指向 party 里的一个布局：进本时按它摆放自有槽位与礼装。"""
    name = profile.get("entry_party")
    if name is None:
        return None
    slots = (profile.get("party") or {}).get(name) if isinstance(name, str) else None
    if not isinstance(slots, list) or not slots:
        raise ValueError(f"entry_party「{name}」在 party 里没有槽位列表")
    result, seen = [], set()
    for item in slots:
        if not isinstance(item, dict):
            raise ValueError("party 槽位必须是对象")
        slot, servant = item.get("slot"), str(item.get("servant_id", "")).strip()
        if type(slot) is not int or not 1 <= slot <= 6 or slot in seen:
            raise ValueError(f"party 槽位号无效或重复：{slot}")
        if not servant.isdigit() or int(servant) <= 0:
            raise ValueError(f"party 槽位 {slot} 的 servant_id 无效")
        seen.add(slot)
        entry = {"slot": slot, "servant_id": int(servant)}
        equip = item.get("equip_id")
        if equip is not None:
            if isinstance(equip, bool) or not str(equip).strip().isdigit() or int(equip) <= 0:
                raise ValueError(f"party 槽位 {slot} 的 equip_id 无效")
            entry["equip_id"] = int(equip)
        result.append(entry)
    return result


def battle_profile_overrides(profile):
    """把交接仓库的队伍方案 JSON 变成 pipeline 覆盖：主线配置、原生入口参数与助战筛选。"""
    if not isinstance(profile, dict) or not (profile.get("variants") or profile.get("roles")):
        raise ValueError("队伍方案 JSON 需要 variants 或 roles")
    plan = {key: value for key, value in profile.items() if key != "support"}
    result = {
        "主线-配置": {"attach": {"roster_profile": plan}},
        "原生自动战斗入口": {"action": {"param": {"custom_action_param": {"roster_profile": plan}}}},
    }
    setup = party_setup(profile)
    if setup:
        result["主线-配置"]["attach"]["party_setup"] = setup
    support = profile.get("support")
    if isinstance(support, dict) and support:
        result = deep_merge(result, {
            "进本流程": {"next": support_next("助战action")},
            "助战action": {"attach": {
                "class_all": "def", "level": 0, "np_level": 0, "fallback_after_refresh": False,
                "礼装状态": "满破", "普通助战-礼装-满破": "0_空.png",
                "search_all_support_slots": True, "max_swipes_before_refresh": 48,
                "allow_npc_only_support": True,
                "skill_passive_1": "0", "skill_passive_2": "0", "skill_passive_3": "0",
                "skill_passive_4": "0", "skill_passive_5": "0",
                **support_attach(support),
            }, "action": {"param": {"custom_action_param": {"support_type": "normal"}}}},
        })
    return result


def resolve_device(adb, requested):
    if requested:
        return requested
    output = subprocess.check_output([adb, "devices"], text=True)
    devices = [line.split()[0] for line in output.splitlines()[1:]
               if len(line.split()) >= 2 and line.split()[1] == "device"]
    if len(devices) != 1:
        raise ValueError("请连接唯一安卓设备，或通过 --device 显式指定设备")
    return devices[0]


def run(args):
    from maa.agent_client import AgentClient
    from maa.controller import AdbController, MaaAdbInputMethodEnum, MaaAdbScreencapMethodEnum
    from maa.resource import Resource
    from maa.tasker import Tasker
    from maa.toolkit import Toolkit

    adb = shutil.which(args.adb)
    if not adb:
        raise ValueError("未找到 adb，请安装 Android platform-tools")
    device = resolve_device(adb, args.device)
    resources = args.resource_dir.resolve()
    if not (resources / "base" / "pipeline").is_dir():
        raise ValueError("--resource-dir 需要指向包含 base/cn 的编译后 resource 目录")
    # 队伍方案先解析并核对助战礼装模板，缺图时在连接手机前就停下。
    profile_overrides = None
    if args.battle_profile:
        profile_overrides = battle_profile_overrides(
            json.loads(args.battle_profile.read_text(encoding="utf-8")))
        missing = missing_support_ce(profile_overrides.get("助战action", {}).get("attach", {}), resources)
        if missing:
            raise ValueError("队伍方案要求的助战礼装没有识别模板：" + "、".join(missing)
                             + "。请改用礼装编号，或重新生成资源后重试")
    runtime = args.runtime_dir.resolve()
    runtime.mkdir(parents=True, exist_ok=True)
    Toolkit.init_option(runtime)
    resource = Resource()
    resource.use_cpu()
    for layer in ("base", args.server):
        if not resource.post_bundle(resources / layer).wait().status.succeeded:
            raise RuntimeError(f"资源加载失败：{layer}")
    controller = AdbController(
        adb, device,
        screencap_methods=MaaAdbScreencapMethodEnum.RawWithGzip | MaaAdbScreencapMethodEnum.Encode,
        input_methods=MaaAdbInputMethodEnum.AdbShell,
    )
    started = time.monotonic()
    if not controller.post_connection().wait().status.succeeded:
        raise RuntimeError("ADB 控制器连接失败")
    print(f"ADB 连接完成，用时 {time.monotonic() - started:.2f} 秒", flush=True)
    tasker = Tasker()
    if not tasker.bind(resource, controller):
        raise RuntimeError("无法绑定 MaaFgo 资源和控制器")
    client = AgentClient.create_tcp()
    client.bind(resource)
    client.register_sink(resource, controller, tasker)
    agent_log = (runtime / "agent-output.log").open("a", encoding="utf-8")
    agent = subprocess.Popen(
        [sys.executable, "-u", str(ROOT / "agent" / "main.py"), client.identifier],
        cwd=ROOT, stdout=agent_log, stderr=subprocess.STDOUT,
        env={**os.environ, "MAAFGO_RESOURCE_DIR": str(resources), "MAAFGO_RUNTIME_DIR": str(runtime)},
    )
    try:
        if not client.connect():
            raise RuntimeError(f"Python Agent 连接失败，请检查 {runtime / 'agent-output.log'}")
        overrides = story_overrides(args.quest_limit, args.princess_double_koyan)
        overrides = deep_merge(overrides, {
            "主线-配置": {"attach": {"server": args.server}},
            "资源包配置": {"attach": {"resource_package": "cn" if args.server == "cn" else "base"}},
        })
        if args.first_battle_profile:
            normal_next = overrides.get("进本流程", {}).get("next", support_next("进本-选择助战"))
            normal_support = copy.deepcopy(overrides.get("助战action"))
            avenger = story_overrides(args.quest_limit, True)
            avenger["助战action"]["attach"].update({
                "servant": "1100300", "class_name": "复仇者", "level": 100,
                "np_level": 3, "普通助战-礼装-满破": "黑之圣杯.png",
                "search_all_support_slots": True, "max_swipes_before_refresh": 48,
            })
            if args.first_battle_profile == "ido-kagekiyo":
                avenger["助战action"]["attach"].update({
                    "servant": "1101000", "level": 90, "np_level": 3,
                    "skill_active_1": "8", "skill_active_2": "8", "skill_active_3": "8",
                    "普通助战-礼装-满破": "0_空.png",
                })
            if args.first_battle_profile == "ido-oath":
                avenger["助战action"]["attach"].update({
                    "level": 0, "np_level": 0, "skill_active_1": "0",
                    "skill_active_2": "0", "skill_active_3": "0",
                    "普通助战-礼装-满破": "0_空.png",
                })
            overrides = deep_merge(overrides, {
                "主线-配置": {"attach": {"first_battle_profile": args.first_battle_profile,
                                         "normal_support_next": normal_next,
                                         "normal_support_node": normal_support}},
                "进本流程": avenger["进本流程"], "助战action": avenger["助战action"],
            })
        if profile_overrides:
            overrides = deep_merge(overrides, profile_overrides)
        if args.overrides:
            overrides = deep_merge(overrides, json.loads(args.overrides.read_text(encoding="utf-8")))
        if args.resume_roster:
            overrides = deep_merge(overrides, {"主线-配置": {"attach": {
                "resume_roster": args.resume_roster,
            }}})
        (runtime / "effective-overrides.json").write_text(
            json.dumps(overrides, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"开始 MaaFgo 流程：{args.entry}；上限 {args.quest_limit} 关", flush=True)
        job = tasker.post_task(args.entry, overrides)
        if not job.job_id:
            raise RuntimeError(f"MaaFramework 未能启动入口 {args.entry}，请检查 pipeline 引用及覆盖配置")
        try:
            while not job.done:
                time.sleep(0.2)
        except KeyboardInterrupt:
            print("正在停止 MaaFgo，保留游戏现场……", flush=True)
            tasker.post_stop().wait()
            return 130
        detail = job.get()
        print(f"流程结束：success={job.status.succeeded} task_id={job.job_id}", flush=True)
        (runtime / "last-result.json").write_text(
            json.dumps({"success": job.status.succeeded, "entry": args.entry,
                        "task_id": job.job_id, "detail": str(detail)}, ensure_ascii=False, indent=2),
            encoding="utf-8")
        return 0 if job.status.succeeded else 1
    finally:
        client.disconnect()
        if agent.poll() is None:
            agent.terminate()
            try:
                agent.wait(timeout=10)
            except subprocess.TimeoutExpired:
                agent.kill()
                agent.wait()
        agent_log.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resource-dir", type=Path, required=True,
                        help="编译后的资源目录，内含 base 和 cn/jp")
    parser.add_argument("--device", help="ADB 设备地址；省略时要求唯一在线设备")
    parser.add_argument("--adb", default="adb", help="adb 命令或路径")
    parser.add_argument("--server", choices=("cn", "jp"), default="cn", help="服务器资源")
    parser.add_argument("--quest-limit", type=int, default=2, help="推进上限，默认先验收两关")
    parser.add_argument("--princess-double-koyan", action="store_true",
                        help="普通关查找满技能光狐，实际双杀公主前排才启用三回合方案")
    parser.add_argument("--entry", default="自动推主线调度", help="MaaFgo pipeline 入口")
    parser.add_argument("--first-battle-profile", choices=("ido-britomart", "ido-kagekiyo", "ido-nitocris", "ido-oath", "ido-oath-defense", "ido-oath-defense-revived", "ido-cagliostro"),
                        help="首场战斗使用指定关卡攻略，目前仅奏章Ⅱ第六节进行度3")
    parser.add_argument("--battle-profile", type=Path,
                        help="队伍方案 JSON：按前排身份绑定角色的多回合技能与宝具顺序，可含助战筛选")
    parser.add_argument("--overrides", type=Path, help="额外 pipeline JSON 覆盖文件")
    parser.add_argument("--resume-roster", type=lambda value: [item.strip() or None for item in value.split(",")],
                        help="恢复战斗的六个从者ID候选，以逗号分隔，未知留空；仍需实时识别核对")
    parser.add_argument("--runtime-dir", type=Path, default=ROOT / ".runtime" / "mac-adb",
                        help="私有运行日志和有效配置目录，不提交 Git")
    args = parser.parse_args()
    if not 1 <= args.quest_limit <= 999:
        parser.error("--quest-limit 必须为 1～999")
    if args.resume_roster and (len(args.resume_roster) != 6 or any(
            sid is not None and (not sid.isascii() or not sid.isdigit() or int(sid) <= 0)
            for sid in args.resume_roster)):
        parser.error("--resume-roster 必须为六个正整数ID或空位")
    try:
        return run(args)
    except (ValueError, RuntimeError) as exc:
        print(str(exc), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
