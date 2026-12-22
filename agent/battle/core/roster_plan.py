"""按实际前排身份绑定的通用多回合方案。

方案本身不写死在代码里，而是由外部 JSON（交接仓库 ``profiles/队伍/*.json``）
通过 ``custom_action_param.roster_profile`` 传入。配置用“角色名”描述从者与技能
顺序，运行时按编队确认页识别到的前排身份把角色绑定到 1..3 号槽位；身份不符
时返回 ``None``，交给通用战斗逻辑，避免把充能和增益交给剧情固定成员。

配置示例::

    {
      "name": "所长+光狐+水BB",
      "variants": [
        {
          "name": "锁牌",
          "roles": {"olga": "4000100", "koyan": "604200", "bb": "2300200"},
          "turns": [
            {"servant_skills": [{"actor": "olga", "skill": 2},
                                {"actor": "koyan", "skill": 3, "target": "olga"}],
             "master_skills": [{"skill": 1}],
             "np_order": ["olga"]}
          ],
          "card_policy": {"preferred": ["olga"], "np_colors": {"olga": "B"},
                          "color_weights": {"B": 6, "A": 3, "Q": 2}}
        }
      ]
    }

``variants`` 按顺序尝试，第一个与前排完全匹配（同一从者可重复，按槽位顺序绑定）
的变体生效；没有 ``variants`` 时把顶层对象当作唯一变体。

按波次对齐（借鉴 FGA 自动技能里用 ``,#,`` 分隔波次的思路）：每个主回合可以写
``extra_turns``，变体也可以写 ``wave_extra_turns`` 作为所有主回合的默认值。运行时在
主回合出卡后读取右上角 BATTLE x/y，波次没变（敌人未清完）才依次执行这些补刀回合，
波次推进就跳过，下一主回合仍对应下一波，不会因为一波没打完而整体错位。补刀回合
与主回合同样用角色名书写，不能再嵌套；写整数 N 表示 N 个只出普通卡的补刀回合。

出卡优先级（借鉴 FGA 的 CardPriority 与从者优先）：``card_policy`` 或单个回合可写
``face_priority``，如 ``"WB, B, WA, A, WQ, Q, RB, RA, RQ"``，W 为克制、R 为抵抗、
无前缀为普通；``WB@olga`` 只匹配该角色的卡。``attackers`` 按主力、副手顺序列角色，
把不带角色的优先级依次展开到每位打手，之后才轮到其他人的卡；只写 ``attackers``
时用默认顺序（克制、普通、抵抗，各档内按 ``color_priority``）。回合写了就覆盖全场。
"""
import re
from copy import deepcopy

from battle.core.face_priority import parse_face_priority

_DEFAULT_COLOR_WEIGHTS = {"B": 6, "A": 3, "Q": 2}


def _servant_id(value, role):
    text = str(value).strip()
    if not text.isascii() or not text.isdigit():
        raise ValueError(f"角色 {role} 的从者ID必须是数字字符串")
    return text


def bind_roster(roles, frontline):
    """把角色名绑定到前排槽位；前排身份必须与角色集合完全一致。"""
    if not isinstance(roles, dict) or not roles:
        raise ValueError("roster_profile 缺少 roles")
    wanted = {role: _servant_id(sid, role) for role, sid in roles.items()}
    roster = tuple(str(sid) if sid is not None else None for sid in frontline)
    if len(roster) != 3 or any(sid is None for sid in roster):
        return None
    if sorted(roster) != sorted(wanted.values()):
        return None
    binding, used = {}, set()
    for role, sid in wanted.items():
        for slot, actual in enumerate(roster, 1):
            if slot not in used and actual == sid:
                binding[role] = slot
                used.add(slot)
                break
    return binding


def _skill_index(value, label):
    if type(value) is not int or not 1 <= value <= 3:
        raise ValueError(f"{label} 的技能编号必须是 1 到 3")
    return value


def _slot_of(binding, role, label):
    if role not in binding:
        raise ValueError(f"{label} 引用了未定义的角色 {role}")
    return binding[role]


_PRIORITY_BODY = re.compile(r"^[WR]?[BAQ]$")


def _priority_items(value, label):
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, list):
        items = value
    else:
        raise ValueError(f"{label}出卡优先级必须是逗号分隔的字符串或字符串数组")
    result = []
    for item in items:
        text = str(item).strip()
        body, _, role = text.partition("@")
        body = body.strip().upper()
        if not _PRIORITY_BODY.fullmatch(body):
            raise ValueError(f"{label}出卡优先级项 {text or '（空）'} 无法识别，应为可选 W/R 加 B/A/Q，"
                             "可再加 @角色，例如 WB、RQ、WB@olga")
        result.append((body, role.strip() or None))
    return result


def _default_priority(color_priority):
    colors = [str(c).strip().upper() for c in (color_priority or ["B", "A", "Q"])]
    return [(f"{prefix}{color}", None) for prefix in ("W", "", "R") for color in colors]


def _face_priority(spec, binding, label, color_priority=None):
    """把角色名书写的优先级转成槽位格式字符串列表；没有配置返回 None。"""
    raw = spec.get("face_priority")
    attackers = spec.get("attackers")
    if raw in (None, "", []) and not attackers:
        return None
    if attackers is not None and (not isinstance(attackers, list) or not attackers):
        raise ValueError(f"{label}attackers 必须是非空的角色名数组，按主力、副手顺序书写")
    items = _priority_items(raw, label) if raw not in (None, "", []) else _default_priority(color_priority)
    if attackers:
        if any(role for _, role in items):
            raise ValueError(f"{label}写了 attackers 时，face_priority 各项不要再带 @角色")
        bodies = [body for body, _ in items]
        items = [(body, role) for role in attackers for body in bodies] + [(body, None) for body in bodies]
    tokens = [f"{body}@{_slot_of(binding, role, f'{label}出卡优先级')}" if role else body
              for body, role in items]
    parse_face_priority(tokens)  # 统一校验重复与格式
    return tokens


def _turn_entry(turn, binding, label):
    """把一个用角色名书写的回合转换为 plan_parser 的槽位格式。"""
    if not isinstance(turn, dict):
        raise ValueError(f"{label}必须是对象")
    skills = []
    for step in turn.get("servant_skills") or []:
        item = {"servant_slot": _slot_of(binding, step.get("actor"), f"{label}从者技能"),
                "skill_index": _skill_index(step.get("skill"), f"{label}从者技能")}
        if "target" in step:
            item["target_ally"] = _slot_of(binding, step["target"], f"{label}从者技能")
        if "target_enemy" in step:
            item["target_enemy"] = step["target_enemy"]
        skills.append(item)
    masters = []
    for step in turn.get("master_skills") or []:
        item = {"skill_index": _skill_index(step.get("skill"), f"{label}御主技能")}
        if "target" in step:
            item["target_ally"] = _slot_of(binding, step["target"], f"{label}御主技能")
        if "target_enemy" in step:
            item["target_enemy"] = step["target_enemy"]
        masters.append(item)
    entry = {"servant_skills": skills,
             "np_order": [_slot_of(binding, role, f"{label}宝具顺序")
                          for role in turn.get("np_order") or []]}
    if masters:
        entry["master_skills"] = masters
    if "target_enemy" in turn:
        entry["target_enemy"] = turn["target_enemy"]
    if isinstance(turn.get("order_change"), dict):
        entry["order_change"] = deepcopy(turn["order_change"])
    priority = _face_priority(turn, binding, label)
    if priority:
        entry["face_priority"] = priority
    return entry


def _extra_turns(value, binding, label):
    """补刀回合：整数 N 表示 N 个普通卡回合，数组逐项转换，不允许再嵌套。"""
    if value is None:
        return []
    if type(value) is int:
        if not 0 <= value <= 5:
            raise ValueError(f"{label}补刀回合数必须是 0 到 5")
        return [{} for _ in range(value)]
    if not isinstance(value, list) or len(value) > 5:
        raise ValueError(f"{label}补刀回合必须是整数或不超过 5 项的数组")
    result = []
    for index, extra in enumerate(value, 1):
        if isinstance(extra, dict) and "extra_turns" in extra:
            raise ValueError(f"{label}第 {index} 个补刀回合不能再嵌套补刀")
        result.append(_turn_entry(extra, binding, f"{label}第 {index} 个补刀回合"))
    return result


def _turns(variant, binding):
    default_extra = variant.get("wave_extra_turns")
    turns = []
    for index, turn in enumerate(variant.get("turns") or [], 1):
        label = f"第 {index} 回合"
        entry = _turn_entry(turn, binding, label)
        extra = _extra_turns(turn.get("extra_turns", default_extra), binding, label)
        if extra:
            entry["extra_turns"] = extra
        turns.append(entry)
    if not turns:
        raise ValueError("方案至少要有一个回合")
    return turns


def apply_profile(param, frontline):
    """按前排身份套用首个匹配的变体；不匹配返回 None，配置错误抛 ValueError。"""
    profile = param.get("roster_profile")
    if not isinstance(profile, dict):
        return None
    variants = profile.get("variants")
    if variants is None:
        variants = [profile]
    if not isinstance(variants, list) or not variants:
        raise ValueError("roster_profile.variants 必须是非空数组")
    for variant in variants:
        if not isinstance(variant, dict):
            raise ValueError("variants 的元素必须是对象")
        roles = variant.get("roles")
        binding = bind_roster(roles, frontline)
        if binding is None:
            continue
        turns = _turns(variant, binding)
        cards = variant.get("card_policy") or {}
        result = deepcopy(param)
        result.pop("roster_profile", None)
        result["plan"] = {"turns": turns}
        card = result.setdefault("card_policy", {})
        card.update(np_first=cards.get("np_first", True) is not False,
                    color_priority=list(cards.get("color_priority") or ["B", "A", "Q"]))
        priority = _face_priority(cards, binding, "card_policy ", card["color_priority"])
        if priority:
            card["face_priority"] = priority
        native = card.setdefault("native_strategy", {})
        preferred = [_servant_id(roles[role], role)
                     for role in cards.get("preferred") or cards.get("attackers") or []
                     if role in roles]
        native.update(
            enabled=True, preferred_servant_ids=preferred, preferred_slots=[],
            servant_priority_weight=cards.get("servant_priority_weight", 100),
            color_weights=dict(cards.get("color_weights") or _DEFAULT_COLOR_WEIGHTS),
            np_colors_by_servant_id={_servant_id(roles[role], role): color
                                     for role, color in (cards.get("np_colors") or {}).items()
                                     if role in roles},
        )
        result["roster_profile_variant"] = str(variant.get("name") or profile.get("name") or "")
        return result
    return None
