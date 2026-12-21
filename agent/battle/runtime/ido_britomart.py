"""用当前敌人名称确认布里托玛特阶段，不根据回合数猜测面数。"""
import re
from dataclasses import replace

import cv2
import mfaalog
import numpy as np
from ..core.enums import Scene
from ..core.models import Confidence, NpCard, ServantSkillAction
from ..perception.config import NP_BLOCKED_NODE
from ..perception.perception import _detect_servant_skills
from .runtime import AutoBattleRuntime


class IdoBritomartRuntime(AutoBattleRuntime):
    def _observe(self, **kwargs):
        state = super()._observe(**kwargs)
        if state.scene is Scene.MAIN_BATTLE and not self.decider.boss_seen:
            image = self.controller.post_screencap().wait().get()
            if image is not None:
                name = "奏章二-确认布里托玛特"
                result = self.ctx.run_recognition(name, image, pipeline_override={name: {
                    "recognition": {"type": "OCR", "param": {
                        "roi": [0, 0, 850, 140],
                        "expected": ["布里托玛特|ブリトマート|Britomart"],
                    }},
                }})
                if result and result.hit:
                    self.decider.boss_seen = True
                    mfaalog.info("[奏章二专用] 已识别布里托玛特；增益、充能、宝具与补牌转给复仇者黑贞")
        return state


class IdoNitocrisRuntime(AutoBattleRuntime):
    def _observe(self, **kwargs):
        state = super()._observe(**kwargs)
        if state.scene is Scene.MAIN_BATTLE:
            name = "奏章二-锁定尼托"
            detail = self.ctx.run_task(name, pipeline_override={name: {
                "recognition": {"type": "OCR", "param": {
                    "roi": [0, 0, 1100, 310], "expected": ["尼托克丽丝|ニトクリス"],
                    "threshold": 0.8,
                }},
                "action": {"type": "Click"}, "timeout": 2000, "next": [], "on_error": [],
            }})
            if not (detail and detail.status.succeeded):
                raise RuntimeError("无法确认尼托目标，停止以避免消耗即死倒计时")
        return state


class IdoNpcWingsRuntime(AutoBattleRuntime):
    def _observe(self, **kwargs):
        state = super()._observe(**kwargs)
        if state.scene is Scene.MAIN_BATTLE and self.decider.boss_turn is None:
            node = "奏章二-确认雷之翼"
            result = self.ctx.run_recognition(node, self._observation_image, pipeline_override={node: {
                "recognition": {"type": "OCR", "param": {
                    "roi": [0, 0, 864, 155], "expected": ["雷之翼"],
                }},
            }})
            if result and result.hit:
                self.decider.boss_turn = self._turn_index
                mfaalog.info("[奏章二雷之翼] 已确认进入第二面，本回合留宝具避开开场回避")
        return state


class DubaiBreakRuntime(AutoBattleRuntime):
    """奏章Ⅲ第十九节的限回合战达到击破条件后直接返回地图。"""

    allow_direct_map_return = True


class DubaiKiaraRuntime(AutoBattleRuntime):
    def _wait_order_change_settled(self, *, timeout=None):
        # 这台手机换人后可能继续播放入场台词，等攻击按钮实际返回。
        return self._wait_until((Scene.MAIN_BATTLE,), 45.0 if timeout is None else timeout)

    def _plan_turn_after_observation(self, plan_turn, state):
        if plan_turn or state.scene not in (Scene.MAIN_BATTLE, Scene.COMMAND_SELECTION):
            return plan_turn
        node = "奏章三-识别月悲魔性菩萨战斗回合"
        detail = self.ctx.run_recognition(node, self._observation_image, pipeline_override={node: {
            "recognition": {"type": "OCR", "param": {
                "roi": [890, 78, 112, 35], "expected": [r"[0-9]{1,2}\s*回合"],
            }},
        }})
        if detail and detail.hit:
            match = re.search(r"[0-9]+", getattr(detail.best_result, "text", ""))
            if match and int(match.group()) > 0:
                observed_turn = int(match.group())
                mfaalog.info(f"[奏章三月悲魔性菩萨] 根据画面从第 {observed_turn} 回合接续")
                return observed_turn - 1
        return plan_turn

    def _observe(self, **kwargs):
        state = super()._observe(**kwargs)
        if state.scene is Scene.MAIN_BATTLE and self._observation_image is not None:
            self.decider.reserves = self.roster_servant_ids[3:]
            frame = cv2.resize(self._observation_image, (960, 540))
            gauge = frame[54:63, 309:349].astype(np.int16)
            blue, green, red = cv2.split(gauge)
            filled = (red > 125) & (red - blue > 45) & (red >= green)
            self.decider.boss_charge = sum(
                np.count_nonzero(region) >= 8 for region in np.array_split(filled, 3, axis=1)
            )
            mfaalog.info(f"[奏章三月悲魔性菩萨] 敌方充能={self.decider.boss_charge}/3")
        return state


class DubaiMoonHaloRuntime(DubaiKiaraRuntime):
    def _run_special_skill_pipeline(self, pipeline_override=None, *, skill=None):
        if (isinstance(skill, ServantSkillAction) and skill.skill_index == 3
                and self.roster_servant_ids[skill.servant_slot - 1] in ("2300700", "2300800")):
            root = self._SPECIAL_SKILL_PIPELINE
            entry = self._special_skill_pipeline_override()
            branches = entry.get(root, {}).get("next", (self.ctx.get_node_data(root) or {}).get("next", []))
            branches = ["战斗_岸波白野3技能_人之力选择" if node == "战斗_岸波白野3技能_天之力选择"
                        else node for node in branches]
            pipeline_override = {**(pipeline_override or {}), root: {"next": branches}}
        return super()._run_special_skill_pipeline(pipeline_override, skill=skill)

    @staticmethod
    def _remaining_breaks(frame):
        """从月之晕血条下方的三个菱形识别剩余破血次数。"""
        frame = cv2.resize(frame, (960, 540))
        markers = cv2.cvtColor(frame[45:49, 251:283], cv2.COLOR_BGR2HSV)
        filled = []
        for left, low, high in ((0, 125, 159), (13, 99, 124), (27, 74, 98)):
            hue, saturation, value = cv2.split(markers[:, left:left + 4])
            color = (hue >= low) & (hue <= high) & (saturation >= 125) & (value >= 20)
            filled.append(np.count_nonzero(color) >= 3)
        if filled != sorted(filled, reverse=True):
            return None
        return sum(filled)

    def _execute_skill_cast(self, label, cast_callable, target_ally, return_scenes, return_timeout,
                            default_target=1, *, skill=None):
        result = super()._execute_skill_cast(label, cast_callable, target_ally, return_scenes,
                                              return_timeout, default_target, skill=skill)
        if (result and isinstance(skill, ServantSkillAction) and skill.skill_index == 2
                and skill.servant_slot == self.decider.merlin_skill_slot
                and not self.decider.final_bar):
            image = self.controller.post_screencap().wait().get()
            if image is not None and _detect_servant_skills(self.ctx, image, skill.servant_slot)[1].available is False:
                self.decider.merlin_protected_turn = self._turn_index
                mfaalog.info("[奏章三月之晕] 已确认梅林二技能进入冷却")
        return result

    def _observe(self, **kwargs):
        state = super()._observe(**kwargs)
        if (state.scene is Scene.COMMAND_SELECTION and self._observation_image is not None
                and self.roster_servant_ids[0] == "2300700"
                and not any(card.servant_slot == 1 for card in state.np_cards)):
            node = "奏章三-男白野宝具卡文字"
            label = self.ctx.run_recognition(node, self._observation_image, pipeline_override={node: {
                "recognition": {"type": "OCR", "param": {
                    "roi": [297, 193, 229, 108],
                    "expected": ["观[测測]吧", "没有主人的月之棺", "没有主人[的]?[月之棺]+"],
                    "threshold": 0.8,
                }},
            }})
            if label and label.hit:
                blocked = self.ctx.run_recognition(NP_BLOCKED_NODE.format(servant_slot=1), self._observation_image)
                if not (blocked and blocked.hit):
                    confidence = Confidence(float(label.best_result.score), "moon_halo_np_title")
                    card = NpCard(1, confidence, owner_servant_id="2300700", owner_confidence=confidence)
                    state = replace(state, np_cards=(card, *state.np_cards))
                    mfaalog.info("[奏章三月之晕] 通过卡面宝具名确认男白野宝具可用")
        if state.scene is Scene.MAIN_BATTLE and self._observation_image is not None:
            node = "奏章三-识别月之晕血量"
            detail = self.ctx.run_recognition(node, self._observation_image, pipeline_override={node: {
                "recognition": {"type": "OCR", "param": {
                    "roi": [342, 30, 154, 38],
                    "expected": [r"^(?:[0-9]{1,3}[,，.． ][0-9]{3}|[0-9]{1,6})$"],
                }},
            }})
            self.decider.boss_hp = None
            if detail and detail.hit:
                number = re.sub(r"[^0-9]", "", getattr(detail.best_result, "text", ""))
                if number:
                    self.decider.boss_hp = int(number)
                    remaining = self._remaining_breaks(self._observation_image)
                    if remaining == 0 and not self.decider.final_bar:
                        self.decider.final_bar = True
                        mfaalog.info("[奏章三月之晕] 三个破血标记均已耗尽，切换末阶段策略")
            full_slots = []
            for member in state.servants:
                node = f"奏章三-识别从者{member.slot}宝具充能"
                result = self.ctx.run_recognition(node, self._observation_image, pipeline_override={node: {
                    "recognition": {"type": "OCR", "param": {
                        "roi": [212 + 320 * (member.slot - 1), 652, 90, 29],
                        "expected": [r"^[1-3][0-9][.． ]?[0-9]\s*[%％]$"],
                    }},
                }})
                if result and result.hit:
                    full_slots.append(member.slot)
            return replace(state, np_slots_full=tuple(full_slots))
        return state


class DubaiEarthRuntime(AutoBattleRuntime):
    def _observe(self, **kwargs):
        state = super()._observe(**kwargs)
        if state.scene is Scene.MAIN_BATTLE:
            self.decider.reserves = self.roster_servant_ids[3:]
            frame = cv2.resize(self._observation_image, (960, 540))
            # 单敌居中时，三个气格在血条下方。黄色和红色都表示已充能。
            gauge = frame[54:63, 309:349].astype(np.int16)
            blue, green, red = cv2.split(gauge)
            filled = (red > 125) & (red - blue > 45) & (red >= green)
            self.decider.boss_charge = sum(np.count_nonzero(region) >= 8 for region in np.array_split(filled, 3, axis=1))
        if state.scene is Scene.MAIN_BATTLE:
            node = "奏章三-识别公主血量"
            self.decider.boss_hp = None
            detail = self.ctx.run_recognition(node, self._observation_image, pipeline_override={node: {
                "recognition": {"type": "OCR", "param": {
                    "roi": [338, 36, 135, 28], "expected": [r"[0-9]{1,3}[,， ]?[0-9]{3}"],
                }},
            }})
            if detail and detail.hit:
                value = getattr(detail.best_result, "text", "")
                hp = re.sub(r"[^0-9]", "", value)
                if hp:
                    amount = int(hp)
                    self.decider.boss_hp = amount
                    full_hp = (174352, 205537, 255150, 374220, 608107)
                    # 新血条可能已被灼伤等状态扣过血，单次读数只能确认进度下限。
                    bar = next((index for index, maximum in enumerate(full_hp, 1)
                                if amount <= maximum), None)
                    if bar is not None and bar > self.decider.bar:
                        self.decider.bar = bar
                        self.decider.final_bar = bar == len(full_hp)
                        mfaalog.info(f"[奏章三地球陨落] 已确认第{bar}条血 HP={amount}")
        return state
