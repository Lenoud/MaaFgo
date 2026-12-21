"""尼托、梅林、术呆：按实际誓言限制行动。"""
from dataclasses import replace
from .ido_britomart import IdoBritomartDecider
from ..core.decider import RuleDecider
from ..core.enums import Scene, CardColor
from ..core.models import BattleAction, ServantSkillAction, BattlePlan, TurnPlan


class OathDefenseDecider(IdoBritomartDecider):
    def __init__(self, policy):
        super().__init__(policy, focus_id='1101500', boss_seen=True)
        self.external_target = True
        self.oath = None
        self.enemy_count = 6
        self.revived = False

    def decide(self, state, turn_index=0):
        if self.oath not in ('skill', 'np', 'kill', 'free'):
            raise RuntimeError('没有确认当前誓言，保留现场停止')
        members = {s.servant_id: s.slot for s in state.servants if s.servant_id}
        if state.scene is Scene.MAIN_BATTLE:
            skills = []
            if self.oath != 'skill':
                for servant in state.servants:
                    if servant.servant_id not in ('1101500', '500800', '504500'):
                        continue
                    for index, value in enumerate(servant.skills, 1):
                        if value.available is not True:
                            continue
                        if (servant.servant_id == '500800' and index == 2
                                and turn_index % 2 == 0):
                            continue
                        if (servant.servant_id == '504500' and index == 3
                                and turn_index % 2 == 1):
                            continue
                        target = members.get('1101500')
                        needs_target = (servant.servant_id == '500800' and index == 3
                                        or servant.servant_id == '504500' and index in (2,3))
                        if needs_target and target is None:
                            continue
                        skills.append(ServantSkillAction(servant.slot, index,
                                      target_ally=target if needs_target else None))
            return BattleAction(target_enemy=None, picks=(), servant_skills=tuple(skills),
                                rationale_tag='oath:'+self.oath)
        available = {c.owner_servant_id: c.servant_slot for c in state.np_cards if c.available}
        np_order = []
        if self.oath != 'np':
            # 辅助宝具不会击杀杂兵；梅林先开提高术呆的宝具OC防护次数。
            np_order = [available[sid] for sid in ('500800','504500') if sid in available]
            if self.oath != 'kill' and (self.enemy_count <= 2 or self.oath == 'free') and '1101500' in available:
                np_order.append(available['1101500'])
        native = replace(self.card_policy.native_strategy, enabled=True,
                         preferred_servant_ids=('1101500','500800','504500'),
                         servant_priority_weight=25, color_weights=((CardColor.ARTS,6),(CardColor.BUSTER,3),(CardColor.QUICK,1)))
        policy = replace(self.policy, card=replace(self.card_policy, np_first=False,native_strategy=native))
        return RuleDecider(policy,BattlePlan(turns=(TurnPlan(np_order=tuple(np_order)),))).decide(state,0)
