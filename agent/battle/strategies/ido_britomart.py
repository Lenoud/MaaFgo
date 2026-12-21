"""奏章Ⅱ第六节进行度3：公主处理杂兵，黑贞应对非复仇者耐性。"""
from dataclasses import replace

from ..core.decider import RuleDecider
from ..core.enums import CardColor, Scene
from ..core.models import (BattleAction, BattlePlan, MasterSkillAction, OrderChangeAction,
                           ServantSkillAction, TurnPlan)
from ..core.policy import Goal

PRINCESS = "2300500"
KOYAN = "604200"
JALTER = "1100300"


class DubaiKiaraDecider(RuleDecider):
    """奏章Ⅲ第十六节第四段，留宝具到杀生院变身。"""

    def decide(self, state, turn_index=0):
        if state.scene is Scene.COMMAND_SELECTION:
            ready = [card for card in state.np_cards if card.available]
            # 天草的宝具先解除无敌，再交给输出从者。
            ready.sort(key=lambda card: card.owner_servant_id != "900200")
            order = tuple(card.servant_slot for card in ready) if turn_index >= 3 else ()
            native = replace(self.card_policy.native_strategy, preferred_servant_ids=("900200",),
                             servant_priority_weight=24, same_color_chain_weight=25,
                             color_weights=((CardColor.ARTS, 22), (CardColor.BUSTER, 7), (CardColor.QUICK, 3)))
            policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
            return RuleDecider(policy, BattlePlan(turns=(TurnPlan(np_order=order),))).decide(state)
        action = super().decide(state, turn_index)
        if turn_index < 3 and state.scene is Scene.MAIN_BATTLE:
            return replace(action, servant_skills=())
        return action


class DubaiKiaraArtsDecider(RuleDecider):
    """奏章Ⅲ第十七节进行度6，BB解除强化，阿斯特赖亚主攻。"""

    def __init__(self, policy, *, bb_dubai=False):
        super().__init__(policy)
        self.bb_dubai = bb_dubai
        self.boss_charge = 0
        self.reserves = ()
        self.swap_used = False

    def decide(self, state, turn_index=0):
        astraea, castoria, bb = "900800", "504500", "2300600"
        attacking = self.bb_dubai or turn_index >= 3
        if state.scene is Scene.COMMAND_SELECTION:
            ready = [card for card in state.np_cards if card.available]
            if not attacking:
                ready = []
            elif self.bb_dubai and self.boss_charge < 3 and turn_index not in (2, 3):
                ready = [card for card in ready if card.owner_servant_id != castoria]
            elif not self.bb_dubai and self.boss_charge < 2:
                ready = [card for card in ready if card.owner_servant_id != castoria]
            priority = {bb: 0, astraea: 2, castoria: 3}
            ready.sort(key=lambda card: priority.get(card.owner_servant_id, 1))
            native = replace(self.card_policy.native_strategy, enabled=True,
                             preferred_servant_ids=(astraea if attacking else bb,),
                             servant_priority_weight=26, brave_chain_weight=30,
                             same_color_chain_weight=27,
                             color_weights=((CardColor.ARTS, 25), (CardColor.BUSTER, 8), (CardColor.QUICK, 4)),
                             np_colors_by_servant_id=((astraea, CardColor.ARTS),))
            policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
            plan = BattlePlan(turns=(TurnPlan(np_order=tuple(card.servant_slot for card in ready)),))
            return RuleDecider(policy, plan).decide(state)

        action = super().decide(state, turn_index)
        if state.scene is not Scene.MAIN_BATTLE:
            return action
        slots = {member.servant_id: member.slot for member in state.servants}
        swap_id = "3300200" if self.bb_dubai else "300400"
        swap_turns = (0,) if self.bb_dubai else (2, 3)
        if (turn_index in swap_turns and not self.swap_used and swap_id in slots
                and castoria in self.reserves and astraea in slots
                and len(state.master_skills) == 3 and state.master_skills[2].available is True):
            swap = OrderChangeAction(slots[swap_id], 4 + self.reserves.index(castoria))
            master = MasterSkillAction(3)
            self.swap_used = True
            queued = ()
            if self.bb_dubai:
                queued = tuple(skill for skill in action.servant_skills
                               if skill.servant_slot != slots[swap_id])
            return replace(action, servant_skills=queued, master_skills=(master,),
                           order_change=swap, skill_sequence=(*queued, master, swap))
        if not attacking:
            return replace(action, servant_skills=(), master_skills=(), skill_sequence=())

        skills = []
        attacker = slots.get(astraea)
        protect = slots.get(castoria)
        for member in state.servants:
            for index, skill in enumerate(member.skills, 1):
                if skill.available is not True:
                    continue
                target = None
                if member.servant_id == astraea and index == 1:
                    target = attacker
                elif member.servant_id == castoria and index == 2:
                    target = protect if self.boss_charge >= 2 and protect not in state.np_slots_full else attacker
                elif member.servant_id == castoria and index == 3:
                    target = attacker
                elif member.servant_id == "500800" and index == 2 and self.boss_charge < 3:
                    continue
                elif member.servant_id == "500800" and index == 3:
                    target = attacker
                if member.servant_id in (castoria, "500800") and index == 3 and target is None:
                    continue
                if member.servant_id == castoria and index == 2 and target is None:
                    continue
                skills.append(ServantSkillAction(member.slot, index, target_ally=target))
        master = ()
        if (self.bb_dubai and self.boss_charge == 3 and protect not in state.np_slots_full
                and len(state.master_skills) >= 2 and state.master_skills[1].available is True):
            # 换人服的眩晕给术呆再留一回合回充。
            master = (MasterSkillAction(2),)
        return replace(action, servant_skills=tuple(skills), master_skills=master, skill_sequence=())


class DubaiMoonHaloDecider(RuleDecider):
    """根据剧情助战选择主攻，用术呆应对破血条后的宝具。"""

    def __init__(self, policy):
        super().__init__(policy)
        self.boss_charge = 0
        self.boss_hp = None
        self.reserves = ()
        self.last_hakuno_np = None
        self.final_bar = False
        self.attack_boost_used = False
        self.eresh_battle = False
        self.merlin_protected_turn = None
        self.merlin_skill_slot = None

    def _guard_turn(self):
        # 破血条会立即补满敌方充能。首次出手时尚未打到斩杀线。
        return self.boss_charge >= (2 if self.final_bar else 3) or (
            not self.final_bar and
            self.boss_hp is not None and self.boss_hp <= (400000 if self.eresh_battle else 230000)
        )

    def decide(self, state, turn_index=0):
        ciel, castoria, merlin, astraea = "2300900", "504500", "500800", "900800"
        hakuno_ids = ("2300700", "2300800")
        eresh = "3300200"
        # 前三条血计入最大 HP 上升后最高为 458,308。进入末阶段后，即使
        # 压低血量或触发 620,008 HP 的毅力，也保持末阶段的作战规则。
        if self.boss_hp is not None and self.boss_hp > 458308:
            self.final_bar = True
        if state.scene is Scene.COMMAND_SELECTION:
            active = {card.owner_servant_id for card in (*state.cards, *state.np_cards)}
            attacker = next((sid for sid in (eresh, ciel, PRINCESS, astraea, "704000") if sid in active), ciel)
            available = [card for card in state.np_cards if card.available]
            morgan_core = {"704000", merlin, castoria} <= active
            if not morgan_core and not self.final_bar and not self._guard_turn():
                available = [card for card in available if card.owner_servant_id != castoria]
            castoria_ready = any(card.owner_servant_id == castoria for card in available)
            # 破血条会立刻补满气格。只有确认有防护时才用输出宝具压过这条血。
            wait_for_guard = (not self.final_bar and self.boss_charge < 3
                              and self.boss_hp is not None and self.boss_hp <= 145000
                              and castoria in active and not castoria_ready
                              and self.merlin_protected_turn != turn_index)
            if wait_for_guard:
                attacker = castoria
                available = [card for card in available if card.owner_servant_id == merlin]
            finishing = self.final_bar and attacker in active
            if finishing:
                if PRINCESS in active:
                    attacker = PRINCESS
                matching_cards = sum(
                    card.owner_servant_id == attacker and card.can_attack for card in state.cards
                )
                needs_defense = self._guard_turn() and self.merlin_protected_turn != turn_index
                # 同从者三连的 Extra Attack 能打过非 Extra 攻击耐性。
                # 还要给满气格前的术呆宝具留一张卡位。
                attack_ready = any(card.owner_servant_id == attacker for card in available)
                if matching_cards + attack_ready >= 3:
                    available = [card for card in available if card.owner_servant_id == attacker
                                 or (needs_defense and card.owner_servant_id == castoria)]
                elif self.boss_charge < 2:
                    available = [card for card in available if card.owner_servant_id != castoria]
            if all(sid in active for sid in hakuno_ids) and not self.final_bar and not wait_for_guard:
                ready = [card for card in available if card.owner_servant_id in hakuno_ids]
                usable = [card for card in ready if card.owner_servant_id != self.last_hakuno_np]
                picked = (usable or ready or [None])[0]
                if picked is not None:
                    self.last_hakuno_np = picked.owner_servant_id
                else:
                    self.last_hakuno_np = None
                available = [card for card in available
                             if card.owner_servant_id not in hakuno_ids or card is picked]
                attacker = next(sid for sid in hakuno_ids if sid != self.last_hakuno_np)
            priority = {"2300700": 0, "2300800": 0, merlin: 1, attacker: 2, castoria: 3}
            if self.final_bar:
                # 术呆先解宝具威力下降和强化无效，再由输出从者出手。
                priority[castoria] = 0
            if morgan_core:
                priority.update({"704000": 0, merlin: 1, castoria: 2})
            available.sort(key=lambda card: priority.get(card.owner_servant_id, 2))
            alternating = attacker in hakuno_ids
            native = replace(self.card_policy.native_strategy, enabled=True, preferred_servant_ids=(attacker,),
                             servant_priority_weight=100 if finishing or wait_for_guard else 42,
                             brave_chain_weight=100 if finishing else 25 if wait_for_guard else 80,
                             mighty_chain_weight=3,
                             color_weights=((CardColor.ARTS, 50 if alternating or morgan_core or wait_for_guard else 13),
                                            (CardColor.BUSTER, 10), (CardColor.QUICK, 2)),
                             np_colors_by_servant_id=((eresh, CardColor.ARTS), (ciel, CardColor.BUSTER), (PRINCESS, CardColor.BUSTER),
                                                      (astraea, CardColor.ARTS)))
            policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
            plan = BattlePlan(turns=(TurnPlan(np_order=tuple(card.servant_slot for card in available)),))
            return RuleDecider(policy, plan).decide(state)

        action = super().decide(state, turn_index)
        if state.scene is not Scene.MAIN_BATTLE:
            return action
        self.merlin_skill_slot = None
        slots = {member.servant_id: member.slot for member in state.servants}
        self.eresh_battle = self.eresh_battle or eresh in slots
        attack_order = (PRINCESS, eresh, ciel, astraea, "704000") if self.final_bar else (
            eresh, ciel, PRINCESS, astraea, "704000"
        )
        attacker = next((slots[sid] for sid in attack_order if sid in slots), None)
        if attacker is None:
            attacker = next((slots[sid] for sid in hakuno_ids
                             if sid in slots and slots[sid] not in state.np_slots_full), None)
        owner_by_slot = {member.slot: member.servant_id for member in state.servants}
        skills = []
        for skill in action.servant_skills:
            owner, index = owner_by_slot.get(skill.servant_slot), skill.skill_index
            if owner in hakuno_ids and (index == 1 or index == 2 and skill.servant_slot in state.np_slots_full):
                continue
            if owner == PRINCESS and index == 2 and skill.servant_slot in state.np_slots_full:
                continue
            if owner == PRINCESS and index == 3 and (
                not self._guard_turn() or slots.get(castoria) in state.np_slots_full
            ):
                continue
            if owner == merlin and index == 2:
                castoria_ready = slots.get(castoria) in state.np_slots_full
                princess = next((member for member in state.servants if member.servant_id == PRINCESS), None)
                princess_guard = princess is not None and princess.skills[2].available is True
                if not self._guard_turn() or castoria_ready or (princess_guard and not self.final_bar):
                    continue
                self.merlin_skill_slot = skill.servant_slot
            if owner == KOYAN and PRINCESS in self.reserves and not self.final_bar:
                continue
            if (owner, index) in ((castoria, 2), (castoria, 3), (merlin, 3), (astraea, 1),
                                  (KOYAN, 1), (KOYAN, 2), (KOYAN, 3), ("704000", 2)):
                target = attacker
                if owner == castoria and index == 2 and (
                    self._guard_turn() or self.boss_charge >= 2 or self.final_bar
                ) and slots[castoria] not in state.np_slots_full:
                    target = slots[castoria]
                if owner == "704000" and index == 2 and castoria in slots:
                    target = slots[castoria] if slots[castoria] not in state.np_slots_full else slots["704000"]
                if owner == astraea and index == 1:
                    target = skill.servant_slot
                if target is None:
                    continue
                if owner == KOYAN and index == 1 and turn_index == 0 and ciel in slots:
                    continue
                if owner == KOYAN and index == 1 and target in state.np_slots_full and not self.final_bar:
                    continue
                skill = replace(skill, target_ally=target)
            skills.append(skill)
        fixed = slots.get("2300700") or slots.get("2300800")
        if (self.final_bar and castoria in self.reserves and castoria not in slots
                and len(state.master_skills) == 3 and state.master_skills[2].available is True):
            leaving = fixed or slots.get(KOYAN) or slots.get(merlin)
            if leaving is not None:
                master = MasterSkillAction(3)
                swap = OrderChangeAction(leaving, 4 + self.reserves.index(castoria))
                return replace(action, servant_skills=tuple(skills), master_skills=(master,),
                               order_change=swap, skill_sequence=(*skills, master, swap))
        if (turn_index == 0 and fixed and "704000" in slots and castoria in self.reserves
                and len(state.master_skills) == 3 and state.master_skills[2].available is True):
            master = MasterSkillAction(3)
            swap = OrderChangeAction(fixed, 4 + self.reserves.index(castoria))
            return replace(action, servant_skills=tuple(skills), master_skills=(master,),
                           order_change=swap, skill_sequence=(*skills, master, swap))
        if (turn_index == 0 and fixed and ciel in slots and KOYAN in slots and merlin in self.reserves
                and len(state.master_skills) == 3 and state.master_skills[2].available is True):
            master = MasterSkillAction(3)
            swap = OrderChangeAction(fixed, 4 + self.reserves.index(merlin))
            return replace(action, servant_skills=tuple(skills), master_skills=(master,),
                           order_change=swap, skill_sequence=(*skills, master, swap))
        swap_princess = self.final_bar and self.boss_charge <= 1
        leaving = fixed or (slots.get(KOYAN) if self.final_bar else None)
        if (swap_princess and leaving
                and PRINCESS in self.reserves and len(state.master_skills) == 3
                and state.master_skills[2].available is True):
            master = MasterSkillAction(3)
            swap = OrderChangeAction(leaving, 4 + self.reserves.index(PRINCESS))
            return replace(action, servant_skills=tuple(skills), master_skills=(master,),
                           order_change=swap, skill_sequence=(*skills, master, swap))
        master_skills = ()
        if (self.final_bar and attacker in state.np_slots_full and not self.attack_boost_used
                and state.master_skills and state.master_skills[0].available is True):
            master_skills = (MasterSkillAction(1),)
            self.attack_boost_used = True
        if (self.final_bar and self.boss_charge == 3 and slots.get(castoria) not in state.np_slots_full
                and not any((owner_by_slot.get(skill.servant_slot), skill.skill_index)
                            in ((merlin, 2), (PRINCESS, 3)) for skill in skills)
                and len(state.master_skills) == 3 and state.master_skills[1].available is True):
            master_skills += (MasterSkillAction(2),)
        return replace(action, servant_skills=tuple(skills), master_skills=master_skills)


class IdoBritomartDecider(RuleDecider):
    def __init__(self, policy, focus_id=JALTER, boss_seen=False):
        super().__init__(policy)
        self.boss_seen = boss_seen
        self.focus_id = focus_id
        self.external_target = False

    def _pick_enemy_target(self, state, turn_index):
        if self.external_target:
            return None
        return super()._pick_enemy_target(state, turn_index)

    def decide(self, state, turn_index=0):
        members = {servant.servant_id: servant.slot for servant in state.servants
                   if servant.servant_id}
        focus = self.focus_id if self.boss_seen else PRINCESS
        if state.scene is Scene.MAIN_BATTLE:
            skills = []
            target = members.get(focus)
            for servant in state.servants:
                if self.boss_seen:
                    indexes = (1, 2, 3) if servant.servant_id in (self.focus_id, KOYAN) else ()
                    if servant.servant_id == PRINCESS:
                        indexes = (3,)
                else:
                    indexes = (1, 2, 3) if servant.servant_id == PRINCESS else ()
                    if servant.servant_id == JALTER:
                        indexes = (2,)
                for index in indexes:
                    if servant.skills[index - 1].available is True:
                        ally = target if servant.servant_id == KOYAN else None
                        if servant.servant_id == KOYAN and ally is None:
                            continue
                        skills.append(ServantSkillAction(servant.slot, index, target_ally=ally))
            return BattleAction(target_enemy=self._pick_enemy_target(state, turn_index),
                                picks=(), servant_skills=tuple(skills),
                                rationale_tag="ido_britomart:boss" if self.boss_seen else "ido_britomart:trash")
        # 优先级由当下识别到的卡牌身份确定，不沿用退场前的槽位。
        slots = {card.owner_slot for card in state.cards if card.owner_servant_id == focus
                 and card.owner_slot is not None}
        slots.update(card.servant_slot for card in state.np_cards if card.owner_servant_id == focus)
        if len(slots) != 1:
            if not self.boss_seen:
                # 杂兵面没有公主卡时用普通卡补齐，不能误耗留给 Boss 的黑贞宝具。
                policy = replace(self.policy, card=replace(self.card_policy, np_first=False))
                return RuleDecider(policy).decide(state, turn_index)
            return super().decide(state, turn_index)
        slot = slots.pop()
        native = replace(self.card_policy.native_strategy, enabled=True,
                         preferred_servant_ids=(focus,), preferred_slots=(),
                         servant_priority_weight=100)
        if focus == "1101000":
            native = replace(native, brave_chain_weight=100, mighty_chain_weight=0,
                             np_colors_by_servant_id=((focus, CardColor.QUICK),))
        policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
        return RuleDecider(policy, BattlePlan(turns=(TurnPlan(np_order=(slot,)),))).decide(state, 0)


class IdoCagliostroDecider(IdoBritomartDecider):
    """第十七节进行度4，先集中击破初始左侧的卡利奥斯特罗。"""

    def _pick_enemy_target(self, state, turn_index):
        if any(enemy.alive and enemy.slot == 1 for enemy in state.enemies):
            return 1
        return super()._pick_enemy_target(state, turn_index)

class IdoCagliostroArtsDecider(IdoCagliostroDecider):
    """太空伊什塔尔主攻，梅林和术呆负责持续防护与充能。"""

    def __init__(self, policy):
        native = replace(policy.card.native_strategy, enabled=True,
                         color_weights=((CardColor.ARTS, 18), (CardColor.BUSTER, 4), (CardColor.QUICK, 2)),
                         same_color_chain_weight=24, mighty_chain_weight=3,
                         preferred_servant_ids=("1100900",), servant_priority_weight=7)
        super().__init__(replace(policy, card=replace(policy.card, native_strategy=native)))

    def decide(self, state, turn_index=0):
        if state.scene is not Scene.MAIN_BATTLE:
            return RuleDecider.decide(self, state, turn_index)
        attacker = next((member.slot for member in state.servants
                         if member.servant_id == "1100900"), None)
        skills = []
        for member in state.servants:
            for index, skill in enumerate(member.skills, 1):
                if skill.available is not True:
                    continue
                if turn_index == 0 and ((member.servant_id, index) in (("500800", 2), ("504500", 3))):
                    continue
                targeted = (member.servant_id, index) in (("500800", 3), ("504500", 2), ("504500", 3))
                if targeted and attacker is None:
                    continue
                skills.append(ServantSkillAction(member.slot, index,
                                                 target_ally=attacker if targeted else None))
        return BattleAction(target_enemy=self._pick_enemy_target(state, turn_index),
                            picks=(), servant_skills=tuple(skills), rationale_tag="ido_cagliostro_arts")


class IdoTwinWingsDecider(RuleDecider):
    """第十九节进行度6，第一面清狼群，跳过雷之翼的开场回避。"""

    def decide(self, state, turn_index=0):
        if state.scene is Scene.MAIN_BATTLE:
            available = super().decide(state, turn_index)
            ids = {member.slot: member.servant_id for member in state.servants}
            black_jeanne = next((slot for slot, sid in ids.items() if sid == JALTER), None)
            schedules = (
                {"500800": (1,), "1100900": (1, 3)},
                {},
                {"500800": (3,), "1100900": (2, 3), JALTER: (1, 2, 3)},
                {"500800": (2,), "1100900": (1, 2, 3), JALTER: (1, 2, 3)},
            )
            skills = []
            for skill in available.servant_skills:
                sid = ids.get(skill.servant_slot)
                if turn_index < len(schedules):
                    if skill.skill_index not in schedules[turn_index].get(sid, ()):
                        continue
                if sid == "500800" and skill.skill_index == 3 and black_jeanne:
                    skill = replace(skill, target_ally=black_jeanne)
                skills.append(skill)
            return replace(available, servant_skills=tuple(skills), rationale_tag="ido_twin_wings")

        if state.scene is Scene.COMMAND_SELECTION and turn_index < 2:
            native = replace(self.card_policy.native_strategy, enabled=True,
                             color_weights=((CardColor.ARTS, 12), (CardColor.QUICK, 4), (CardColor.BUSTER, 3)))
            cards = replace(self.card_policy, goal=Goal.BUILD_NP, np_first=False, native_strategy=native)
            wave_clear = tuple(card.servant_slot for card in state.np_cards
                               if turn_index == 0 and card.owner_servant_id == "1100900")
            plan = BattlePlan(turns=(TurnPlan(np_order=wave_clear),))
            return RuleDecider(replace(self.policy, card=cards), plan).decide(state)
        return super().decide(state, turn_index)


class IdoNpcWingsDecider(RuleDecider):
    """第十九节进行度7，固定助战清场后让平景清打单体。"""

    boss_turn = None
    roster = ("1101000", "605000", "1100600")

    def decide(self, state, turn_index=0):
        if self.boss_turn is not None and turn_index > self.boss_turn:
            return super().decide(state, turn_index)
        if state.scene is Scene.MAIN_BATTLE:
            action = super().decide(state, turn_index)
            skills = () if self.boss_turn is not None else tuple(
                skill for skill in action.servant_skills if skill.servant_slot != 1
            )
            return replace(action, servant_skills=skills)
        targets = () if self.boss_turn is not None else tuple(
            slot for slot in (3, 2) if any(card.servant_slot == slot and card.available
                                           for card in state.np_cards)
        )
        plan = BattlePlan(turns=(TurnPlan(np_order=targets),))
        return RuleDecider(self.policy, plan).decide(state)


class IdoMonteCristoDecider(RuleDecider):
    """用御主技能移除业火，优先希耶尔或当前队伍的单体输出。"""

    def decide(self, state, turn_index=0):
        if state.scene is Scene.COMMAND_SELECTION:
            ciel = next((card.servant_slot for card in state.np_cards
                         if card.available and card.owner_servant_id == "2300900"), None)
            ciel_on_field = ciel or any(card.owner_servant_id == "2300900" for card in state.cards)
            if ciel_on_field:
                # 奥伯龙宝具会给敌方无敌。希耶尔有宝具时，把输出留给她。
                np_order = tuple(card.servant_slot for card in state.np_cards
                                 if card.available and card.owner_servant_id == "500800")
                if ciel:
                    np_order += (ciel,)
                native = replace(self.card_policy.native_strategy, servant_priority_weight=80,
                                 brave_chain_weight=40, mighty_chain_weight=2,
                                 color_weights=((CardColor.ARTS, 12 if ciel is None else 4),
                                                (CardColor.QUICK, 3), (CardColor.BUSTER, 9)))
                policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
                return RuleDecider(policy, BattlePlan(turns=(TurnPlan(np_order=np_order),))).decide(state)
        action = super().decide(state, turn_index)
        if state.scene is not Scene.MAIN_BATTLE:
            return action
        frontline = {member.servant_id: member.slot for member in state.servants if member.servant_id}
        ciel = frontline.get("2300900")
        attacker = ciel or frontline.get("704700") or frontline.get(PRINCESS)
        skills = []
        for skill in action.servant_skills:
            if ciel and turn_index < 2 and skill.servant_slot == frontline.get("500800") and skill.skill_index == 2:
                continue
            if ciel and skill.servant_slot == frontline.get(KOYAN):
                if (turn_index == 0 and skill.skill_index == 1
                        or turn_index == 1 and skill.skill_index == 3):
                    continue
                if skill.skill_index in (1, 3):
                    skill = replace(skill, target_ally=ciel)
            if skill.servant_slot == frontline.get("500800") and skill.skill_index == 3 and attacker:
                skill = replace(skill, target_ally=attacker)
            if skill.servant_slot == frontline.get("2800100") and skill.skill_index == 3:
                continue
            if skill.servant_slot == frontline.get("2800100") and skill.skill_index == 2 and attacker:
                skill = replace(skill, target_ally=attacker)
            skills.append(skill)
        if turn_index == 0 and set(frontline) == {"500800", PRINCESS, "2300900"}:
            master = MasterSkillAction(3)
            swap = OrderChangeAction(frontline[PRINCESS], 4)
            return replace(action, servant_skills=tuple(skills), master_skills=(master,),
                           order_change=swap, skill_sequence=(*skills, master, swap))
        if turn_index == 2 and set(frontline) in (
                {"500800", PRINCESS, "704700"}, {"500800", KOYAN, "2300900"}):
            # 决战服的第三技能必须完成换人才会触发本关效果。
            master = MasterSkillAction(3)
            swap = OrderChangeAction(frontline["500800"], 4)
            return replace(action, servant_skills=tuple(skills), master_skills=(master,),
                           order_change=swap, skill_sequence=(*skills, master, swap))
        index = 1 if turn_index == 0 or turn_index % 2 == 0 else 2
        master = MasterSkillAction(index, target_ally=attacker if index == 2 else None)
        return replace(action, servant_skills=tuple(skills), master_skills=(master,),
                       skill_sequence=(master, *skills))


class IdoFinalApostleDecider(RuleDecider):
    """第二十五节第二段，黑贞单体输出，梅林留无敌应对首轮宝具。"""

    def decide(self, state, turn_index=0):
        action = super().decide(state, turn_index)
        if state.scene is Scene.COMMAND_SELECTION:
            picks = tuple(
                card.servant_slot for sid in ("500800", "1100900", JALTER)
                for card in state.np_cards if card.available and card.owner_servant_id == sid
            )
            if picks:
                plan = BattlePlan(turns=(TurnPlan(np_order=picks),))
                return RuleDecider(self.policy, plan).decide(state)
            return action
        if state.scene is not Scene.MAIN_BATTLE:
            return action
        ids = {member.slot: member.servant_id for member in state.servants}
        attacker = next((slot for slot, sid in ids.items() if sid == JALTER), None)
        skills = []
        for skill in action.servant_skills:
            sid = ids.get(skill.servant_slot)
            if sid == "500800":
                if skill.skill_index == 2 and turn_index < 2:
                    continue
                if skill.skill_index == 3 and attacker:
                    skill = replace(skill, target_ally=attacker)
            if sid == "2800100":
                if skill.skill_index == 3:
                    continue
                if skill.skill_index == 2 and attacker:
                    skill = replace(skill, target_ally=attacker)
            skills.append(skill)
        return replace(action, servant_skills=tuple(skills))


class DubaiAstolfoDecider(RuleDecider):
    """减少未用技能给阿斯托尔福的强化，集中超人俄里翁的暴击。"""

    def decide(self, state, turn_index=0):
        action = super().decide(state, turn_index)
        if state.scene is not Scene.MAIN_BATTLE:
            return action
        orion = next((member.slot for member in state.servants if member.servant_id == "203800"), None)
        mash = next((member.slot for member in state.servants if member.servant_id == "800100"), None)
        skills = tuple(skill for skill in action.servant_skills
                       if skill.servant_slot != mash or skill.skill_index == 1 or turn_index >= 3)
        action = replace(action, servant_skills=skills)
        if turn_index not in (0, 3):
            return action
        master = MasterSkillAction(1 if turn_index == 0 else 2, target_ally=orion if turn_index == 3 else None)
        return replace(action, master_skills=(master,), skill_sequence=(master, *action.servant_skills))


class DubaiSiegeDecider(RuleDecider):
    """持久战保留玛修防护，用枪阶宝具打断弓阶敌人的行动。"""

    def decide(self, state, turn_index=0):
        action = super().decide(state, turn_index)
        if state.scene is not Scene.MAIN_BATTLE:
            return action
        lineup = {member.servant_id: member.slot for member in state.servants if member.servant_id}
        mash = lineup.get("800100")
        melusine = lineup.get("304800")
        skills = tuple(skill for skill in action.servant_skills
                       if (skill.servant_slot != mash or skill.skill_index == 1 or turn_index >= 2)
                       and (skill.servant_slot != melusine or skill.skill_index != 3 or turn_index >= 2))
        master = ()
        if turn_index == 2:
            master = (MasterSkillAction(1),)
        elif turn_index == 4 and melusine:
            master = (MasterSkillAction(2, target_ally=melusine),)
        return replace(action, servant_skills=skills, master_skills=master, skill_sequence=(*master, *skills))


class DubaiFactoryDecider(RuleDecider):
    """一回合限制关，使用御主增伤并优先两发群攻宝具。"""

    def decide(self, state, turn_index=0):
        if state.scene is Scene.COMMAND_SELECTION:
            attackers = ("403400", "704300")
            order = tuple(card.servant_slot for sid in attackers for card in state.np_cards
                          if card.available and card.owner_servant_id == sid)
            return RuleDecider(self.policy, BattlePlan(turns=(TurnPlan(np_order=order),))).decide(state)
        action = super().decide(state, turn_index)
        if state.scene is not Scene.MAIN_BATTLE or turn_index:
            return action
        skills = tuple(skill for skill in action.servant_skills if skill.servant_slot in (1, 3))
        master = MasterSkillAction(1)
        return replace(action, servant_skills=skills, master_skills=(master,), skill_sequence=(master, *skills))


class DubaiPercivalDecider(RuleDecider):
    """帝王珀西玛战，优先连续攻击耗掉减伤，给伊吹和后排保留输出机会。"""

    def decide(self, state, turn_index=0):
        action = super().decide(state, turn_index)
        if state.scene is Scene.COMMAND_SELECTION:
            order = tuple(card.servant_slot for card in state.np_cards
                          if card.available and card.owner_servant_id != "2800100")
            return RuleDecider(self.policy, BattlePlan(turns=(TurnPlan(np_order=order),))).decide(state)
        if state.scene is not Scene.MAIN_BATTLE:
            return action
        ids = {member.slot: member.servant_id for member in state.servants}
        ibuki = next((slot for slot, sid in ids.items() if sid == "704300"), None)
        lip = next((slot for slot, sid in ids.items() if sid == "1000100"), None)
        skills = []
        for skill in action.servant_skills:
            sid = ids.get(skill.servant_slot)
            if sid == KOYAN and skill.skill_index in (1, 3):
                target = ibuki if skill.skill_index == 1 and turn_index > 0 else lip
                if skill.skill_index == 1 and turn_index == 0:
                    continue
                if target:
                    skill = replace(skill, target_ally=target)
            if sid == "2800100" and skill.skill_index == 3:
                continue
            skills.append(skill)
        master = ()
        if turn_index == 3:
            master = (MasterSkillAction(1),)
        if turn_index == 4 and (lip or ibuki):
            master = (MasterSkillAction(2, target_ally=lip or ibuki),)
        return replace(action, servant_skills=tuple(skills), master_skills=master, skill_sequence=(*master, *skills))


class DubaiTerminalDecider(RuleDecider):
    """游星终端的肃正防御由岸波白野的宝具解除，保留白野的NP。"""

    def decide(self, state, turn_index=0):
        action = super().decide(state, turn_index)
        if state.scene is Scene.COMMAND_SELECTION:
            ordered = tuple(card.servant_slot for card in state.np_cards
                            if card.available and card.owner_servant_id != "2300700")
            hakuno = tuple(card.servant_slot for card in state.np_cards
                           if card.available and card.owner_servant_id == "2300700")
            np_order = ordered if turn_index == 0 and ordered else hakuno + ordered
            return RuleDecider(self.policy, BattlePlan(turns=(TurnPlan(np_order=np_order),))).decide(state)
        if state.scene is not Scene.MAIN_BATTLE:
            return action
        hakuno = next((member.slot for member in state.servants if member.servant_id == "2300700"), None)
        skills = tuple(skill for skill in action.servant_skills
                       if skill.servant_slot != hakuno or skill.skill_index != 1)
        return replace(action, servant_skills=skills)


class DubaiEreshDecider(RuleDecider):
    """第十四节第六段，前三回合回充，冥界的重压消失后集中输出。"""

    def decide(self, state, turn_index=0):
        action = super().decide(state, turn_index)
        if state.scene is Scene.COMMAND_SELECTION:
            available = tuple(card for card in state.np_cards if card.available)
            if turn_index < 3:
                available = tuple(card for card in available if card.owner_servant_id != JALTER)
            ordered = sorted(available, key=lambda card: card.owner_servant_id == JALTER)
            plan = BattlePlan(turns=(TurnPlan(np_order=tuple(card.servant_slot for card in ordered)),))
            return RuleDecider(self.policy, plan).decide(state)
        if state.scene is not Scene.MAIN_BATTLE:
            return action

        ids = {member.slot: member.servant_id for member in state.servants}
        attacker = next((slot for slot, sid in ids.items() if sid == JALTER), None)
        skills = []
        for skill in action.servant_skills:
            sid, index = ids.get(skill.servant_slot), skill.skill_index
            if attacker is not None and turn_index < 3 and sid in (JALTER, KOYAN, "500800"):
                continue
            targeted = (sid, index) in ((KOYAN, 1), (KOYAN, 3), ("500800", 3))
            if attacker is not None and targeted:
                skill = replace(skill, target_ally=attacker)
            skills.append(skill)
        return replace(action, servant_skills=tuple(skills))


class DubaiEarthDecider(IdoMonteCristoDecider):
    """第十五节末战，希耶尔主攻，光狐在她用过技能后充能减冷却。"""

    def __init__(self, policy, use_atlas=False, use_plugsuit=False):
        super().__init__(policy)
        self.use_atlas = use_atlas
        self.use_plugsuit = use_plugsuit
        self.stun_turn = None
        self.attack_buff_used = False
        self.swap_used = False
        self.reserves = ()
        self.final_bar = False
        self.bar = 1
        self.hold_break_turn = None
        self.boss_charge = None
        self.boss_hp = None
        self.rear_guard_used = False
        self.defensive_formation = False

    def decide(self, state, turn_index=0):
        ciel_id = "2300900"
        if state.scene is Scene.MAIN_BATTLE:
            self.defensive_formation = {"500800", "504500", "704000"} <= {
                member.servant_id for member in state.servants
            }
        if self.defensive_formation:
            return self._decide_defensive_formation(state, turn_index)
        if (state.scene is Scene.COMMAND_SELECTION and self.bar == 3 and self.boss_charge in (2, 3)
                and self.stun_turn != turn_index):
            self.hold_break_turn = turn_index
            defenders = ("500800", "504500", "900600")
            guard = tuple(card.servant_slot for card in state.np_cards
                          if card.available and card.owner_servant_id in defenders)
            native = replace(self.card_policy.native_strategy,
                             preferred_servant_ids=defenders, servant_priority_weight=75,
                             color_weights=((CardColor.ARTS, 20), (CardColor.QUICK, 5), (CardColor.BUSTER, 0)))
            policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
            return RuleDecider(policy, BattlePlan(turns=(TurnPlan(np_order=guard),))).decide(state)
        if (state.scene is Scene.COMMAND_SELECTION and self.bar in (2, 3, 4)
                and self.boss_hp is not None and self.boss_hp <= 18000
                and sum(card.can_attack and card.owner_servant_id in (ciel_id, "900800", "704000")
                        for card in state.cards) >= 2):
            guard_ids = {"500800", "504500"}
            if self.bar == 3:
                guard_ids.clear()  # 这次破血会解除前排的强化。
            order = tuple(card.servant_slot for card in state.np_cards
                          if card.available and card.owner_servant_id in guard_ids)
            plan = BattlePlan(turns=(TurnPlan(np_order=order),))
            return RuleDecider(self.policy, plan).decide(state)
        if state.scene is Scene.COMMAND_SELECTION and self.bar >= 4:
            astraea_np = next((card for card in state.np_cards
                               if card.available and card.owner_servant_id == "900800"), None)
            if astraea_np is not None:
                support = tuple(card.servant_slot for card in state.np_cards if card.available
                                and card.owner_servant_id in ("500800", "900600"))
                if self.final_bar:
                    support += tuple(card.servant_slot for card in state.np_cards if card.available
                                     and card.owner_servant_id in ("2300900", "704000", "1100900"))
                native = replace(self.card_policy.native_strategy, preferred_servant_ids=("900800",),
                                 servant_priority_weight=70)
                policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
                plan = BattlePlan(turns=(TurnPlan(np_order=(*support, astraea_np.servant_slot)),))
                return RuleDecider(policy, plan).decide(state)
        if state.scene is Scene.COMMAND_SELECTION and any(
                card.owner_servant_id == ciel_id for card in (*state.np_cards, *state.cards)):
            if (self.use_atlas and self.bar == 3 and self.hold_break_turn is None
                    and self.boss_charge in (None, 2, 3)):
                self.hold_break_turn = turn_index
            castoria = next((card for card in state.np_cards
                             if card.available and card.owner_servant_id == "504500"), None)
            ciel_np = next((card for card in state.np_cards
                            if card.available and card.owner_servant_id == ciel_id), None)
            astraea_np = next((card for card in state.np_cards
                               if card.available and card.owner_servant_id == "900800"), None)
            if astraea_np is not None and ciel_np is None and self.hold_break_turn != turn_index:
                order = (astraea_np.servant_slot,)
                if castoria is not None and self.boss_charge in (2, 3):
                    order += (castoria.servant_slot,)
                return RuleDecider(self.policy, BattlePlan(turns=(TurnPlan(np_order=order),))).decide(state)
            if castoria is not None:
                order = []
                if self.hold_break_turn != turn_index:
                    order.extend(card.servant_slot for card in state.np_cards
                                 if card.available and card.owner_servant_id == ciel_id)
                guard_turn = (self.hold_break_turn == turn_index or self.bar >= 4
                              or (self.bar == 2 and self.boss_charge in (2, 3)))
                if guard_turn:
                    order.append(castoria.servant_slot)
                native = replace(self.card_policy.native_strategy,
                                 preferred_servant_ids=(ciel_id,), servant_priority_weight=80,
                                 brave_chain_weight=36, mighty_chain_weight=2,
                                 color_weights=((CardColor.ARTS, 8 if order else 16),
                                                (CardColor.BUSTER, 22 if order else 9), (CardColor.QUICK, 2)))
                policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
                plan = BattlePlan(turns=(TurnPlan(np_order=tuple(order)),))
                return RuleDecider(policy, plan).decide(state)
            if self.hold_break_turn == turn_index:
                # 避开第三次破血清除强化与敌方宝具落在同一回合。
                held = tuple(card for card in state.np_cards if card.owner_servant_id != ciel_id)
                return super().decide(replace(state, np_cards=held), turn_index)
            return super().decide(state, turn_index)
        if state.scene is Scene.COMMAND_SELECTION:
            state = replace(state, np_cards=tuple(card for card in state.np_cards
                                                  if card.owner_servant_id != "2800100"))
            damage_ids = ("900800", "704000", "1100900")
            damage = next((card for sid in damage_ids for card in state.np_cards
                           if card.available and card.owner_servant_id == sid), None)
            if damage is not None:
                np_order = tuple(card.servant_slot for card in state.np_cards
                                 if card.available and card.owner_servant_id not in damage_ids)
                if self.final_bar:
                    np_order += tuple(card.servant_slot for card in state.np_cards if card.available
                                      and card.owner_servant_id in damage_ids and card != damage)
                np_order += (damage.servant_slot,)
                native = replace(self.card_policy.native_strategy,
                                 preferred_servant_ids=(damage.owner_servant_id,),
                                 servant_priority_weight=70, brave_chain_weight=28)
                policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
                return RuleDecider(policy, BattlePlan(turns=(TurnPlan(np_order=np_order),))).decide(state)
        action = RuleDecider.decide(self, state, turn_index)
        if state.scene is not Scene.MAIN_BATTLE:
            return action

        ids = {member.slot: member.servant_id for member in state.servants}
        ciel = next((slot for slot, sid in ids.items() if sid == ciel_id), None)
        astraea = next((slot for slot, sid in ids.items() if sid == "900800"), None)
        morgan = next((slot for slot, sid in ids.items() if sid == "704000"), None)
        has_castoria = "504500" in ids.values()
        combat_code = []
        if self.use_plugsuit and self.bar >= 3 and turn_index >= 5:
            ready_damage = any(slot in state.np_slots_full for slot in (ciel, astraea, morgan))
            can_break = (self.bar == 3 and self.boss_hp is not None
                         and (self.boss_hp <= 25000 or (self.boss_hp <= 150000 and ready_damage)))
            if self.stun_turn is None and (can_break or self.final_bar):
                combat_code.append(MasterSkillAction(2, target_enemy=action.target_enemy))
                self.stun_turn = turn_index
            if not self.attack_buff_used and (self.stun_turn == turn_index or self.final_bar):
                combat_code.append(MasterSkillAction(1))
                self.attack_buff_used = True
        if ciel is None:
            attacker = (morgan or astraea) if self.final_bar else (astraea or morgan)
            if attacker is not None:
                skills = []
                for skill in action.servant_skills:
                    sid = ids.get(skill.servant_slot)
                    if sid == "704000" and skill.skill_index == 2:
                        skill = replace(skill, target_ally=skill.servant_slot)
                    if sid == "2800100" and skill.skill_index in (2, 3):
                        if skill.skill_index == 3 and not (self.final_bar or (
                                self.bar == 4 and self.boss_charge in (2, 3)
                                and attacker in state.np_slots_full)):
                            continue
                        if skill.skill_index == 2 and attacker in state.np_slots_full:
                            continue
                        skill = replace(skill, target_ally=attacker)
                    if sid == "901400" and astraea is not None and skill.skill_index in (1, 3):
                        if skill.skill_index == 3 and astraea in state.np_slots_full:
                            continue
                        skill = replace(skill, target_ally=astraea)
                    skills.append(skill)
                oberon = next((slot for slot, sid in ids.items() if sid == "2800100"), None)
                master = tuple(combat_code)
                if (self.use_atlas and oberon and not self.rear_guard_used and self.bar >= 4
                        and (self.final_bar or self.boss_hp is None or self.boss_hp <= 95000)):
                    master = (MasterSkillAction(1, target_ally=oberon),)
                    self.rear_guard_used = True
                return replace(action, servant_skills=tuple(skills), master_skills=master,
                               skill_sequence=(*master, *skills))
            return replace(action, master_skills=tuple(combat_code))

        skills, charge = [], []
        for skill in action.servant_skills:
            sid, index = ids.get(skill.servant_slot), skill.skill_index
            if sid == "504500" and index == 2:
                if skill.servant_slot in state.np_slots_full:
                    if astraea is None or astraea in state.np_slots_full:
                        continue
                    skill = replace(skill, target_ally=astraea)
                else:
                    skill = replace(skill, target_ally=skill.servant_slot)
            if sid == "504500" and index == 3:
                if turn_index < 2:
                    continue
                target = astraea if astraea is not None and self.bar >= 3 else ciel
                skill = replace(skill, target_ally=target)
            if sid == "2800100" and index in (2, 3):
                target = astraea if astraea is not None and self.bar >= 4 else ciel
                if index == 3 and not (self.final_bar or (self.bar == 4 and (
                        KOYAN in ids.values() or (self.boss_charge in (2, 3) and target in state.np_slots_full)))):
                    continue
                if index == 2 and target in state.np_slots_full:
                    continue
                skill = replace(skill, target_ally=target)
            if sid == "500800" and index == 2:
                if self.boss_charge is not None and self.boss_charge < (3 if has_castoria else 2):
                    continue
                if turn_index < 2:
                    continue
            if (sid, index) == (KOYAN, 1):
                if turn_index > 0 and ciel not in state.np_slots_full:
                    charge.append(replace(skill, target_ally=ciel))
                continue
            if (sid, index) in ((KOYAN, 3), ("500800", 3)):
                skill = replace(skill, target_ally=ciel)
            skills.append(skill)
        master = tuple(combat_code)
        merlin = next((member for member in state.servants if member.servant_id == "500800"), None)
        if (self.use_atlas and turn_index == 2 and not has_castoria
                and (merlin is None or merlin.skills[1].available is not True)):
            master = (MasterSkillAction(1, target_ally=ciel),)
            self.rear_guard_used = True
        if (self.use_atlas and self.bar == 3 and self.boss_charge == 3 and not self.rear_guard_used
                and not has_castoria and (merlin is None or merlin.skills[1].available is not True)):
            master = (MasterSkillAction(1, target_ally=ciel),)
            self.rear_guard_used = True
        if self.use_atlas and turn_index == 1:
            master = (MasterSkillAction(3, target_ally=ciel),)
        if self.use_atlas and turn_index == 4:
            master = (MasterSkillAction(2, target_ally=ciel),)
        if (self.use_plugsuit and not self.swap_used and self.bar == 3 and self.stun_turn == turn_index
                and has_castoria and "500800" in self.reserves):
            castoria = next(slot for slot, sid in ids.items() if sid == "504500")
            swap = OrderChangeAction(castoria, 4 + self.reserves.index("500800"))
            swap_skill = MasterSkillAction(3)
            self.swap_used = True
            return replace(action, servant_skills=tuple(skills + charge),
                           master_skills=(*master, swap_skill), order_change=swap,
                           skill_sequence=(*master, *skills, *charge, swap_skill, swap))
        return replace(action, servant_skills=tuple(skills + charge), master_skills=master,
                       skill_sequence=(*master, *skills, *charge))

    def _decide_defensive_formation(self, state, turn_index):
        if state.scene is Scene.COMMAND_SELECTION:
            by_id = {card.owner_servant_id: card.servant_slot for card in state.np_cards if card.available}
            nearing_break = self.bar == 3 and self.boss_charge in (2, 3)
            order = tuple(by_id[sid] for sid in ("704000", "500800", "504500")
                          if sid in by_id and (sid != "704000" or not nearing_break))
            native = replace(self.card_policy.native_strategy,
                             preferred_servant_ids=("504500", "500800"), servant_priority_weight=9,
                             same_color_chain_weight=34, mighty_chain_weight=4,
                             color_weights=((CardColor.ARTS, 35), (CardColor.BUSTER, 5), (CardColor.QUICK, 1)))
            policy = replace(self.policy, card=replace(self.card_policy, native_strategy=native))
            return RuleDecider(policy, BattlePlan(turns=(TurnPlan(np_order=order),))).decide(state)

        action = RuleDecider.decide(self, state, turn_index)
        ids = {member.slot: member.servant_id for member in state.servants}
        castoria = next(slot for slot, sid in ids.items() if sid == "504500")
        morgan = next(slot for slot, sid in ids.items() if sid == "704000")
        skills = []
        for skill in action.servant_skills:
            sid, index = ids.get(skill.servant_slot), skill.skill_index
            if sid == "500800" and index == 2:
                if self.boss_charge not in (2, 3) or castoria in state.np_slots_full:
                    continue
            if (sid, index) in (("504500", 2), ("704000", 2)):
                target = morgan if castoria in state.np_slots_full else castoria
                skill = replace(skill, target_ally=target)
            if (sid, index) == ("500800", 3):
                skill = replace(skill, target_ally=morgan)
            if (sid, index) == ("504500", 3):
                if self.boss_charge not in (2, 3):
                    continue
                skill = replace(skill, target_ally=morgan)
            skills.append(skill)
        return replace(action, servant_skills=tuple(skills))
