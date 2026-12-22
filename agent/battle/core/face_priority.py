"""FGA 式普通卡出卡优先级串。纯 stdlib，可离线测试。

每一项由可选相性、卡色和可选归属槽位组成，按先后递减：

- ``WB``：克制（Weak）的红卡；``RB``：抵抗（Resist）的红卡；``B``：普通相性的红卡。
- ``WB@1``：只匹配当前前排 1 号位从者的克制红卡。角色方案里写 ``WB@olga``，
  按实际前排绑定后转换成槽位。

借鉴 FGA 的 ``CardPriority``（如 ``WB, WA, WQ, B, A, Q, RB, RA, RQ``），只借鉴思路，
未复制其代码。卡面相性尚未识别时所有卡都按普通处理，此时 ``B`` 匹配全部红卡，
``WB``、``RB`` 都不匹配，结果等同于只按卡色和归属排序。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable, Sequence, Tuple

from .enums import CardAffinity, CardColor

_TOKEN = re.compile(r"^([WR]?)([BAQ])(?:@([1-3]))?$")
_AFFINITY = {"": CardAffinity.NORMAL, "W": CardAffinity.WEAK, "R": CardAffinity.RESIST}
_COLOR = {"B": CardColor.BUSTER, "A": CardColor.ARTS, "Q": CardColor.QUICK}
# 优先级串在评分里必须压过卡色权重和连锁加分，只排在“能出卡、卡色已识别”之后。
PRIORITY_SCALE = 1.0


@dataclass(frozen=True)
class FacePriorityToken:
    color: CardColor
    affinity: CardAffinity = CardAffinity.NORMAL
    owner_slot: int | None = None

    def matches(self, card) -> bool:
        if card is None or not getattr(card, "can_attack", True):
            return False
        if card.color is not self.color:
            return False
        if getattr(card, "affinity", CardAffinity.NORMAL) is not self.affinity:
            return False
        return self.owner_slot is None or card.owner_slot == self.owner_slot

    def __str__(self) -> str:
        prefix = {CardAffinity.WEAK: "W", CardAffinity.RESIST: "R"}.get(self.affinity, "")
        suffix = f"@{self.owner_slot}" if self.owner_slot is not None else ""
        return f"{prefix}{self.color.value}{suffix}"


def split_tokens(value) -> list[str]:
    """接受 ``"WB, B, WA"`` 字符串或字符串数组，返回去空白后的项。"""
    if isinstance(value, str):
        items = value.split(",")
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        raise ValueError("出卡优先级必须是逗号分隔的字符串或字符串数组，例如 \"WB, B, WA, A\"")
    tokens = [str(item).strip().upper() for item in items]
    if any(not token for token in tokens):
        raise ValueError("出卡优先级里有空项，请删除多余的逗号")
    return tokens


def parse_face_priority(value) -> Tuple[FacePriorityToken, ...]:
    """解析槽位格式的优先级串；空值返回空元组，格式错误抛 ValueError。"""
    if value is None or value == "" or value == []:
        return ()
    result = []
    for text in split_tokens(value):
        match = _TOKEN.fullmatch(text)
        if not match:
            raise ValueError(f"无法识别出卡优先级项 {text}。格式为可选 W/R、卡色 B/A/Q、可选 @1～@3，"
                             "例如 WB、A、RQ、WB@1")
        affinity, color, slot = match.groups()
        token = FacePriorityToken(_COLOR[color], _AFFINITY[affinity], int(slot) if slot else None)
        if token in result:
            raise ValueError(f"出卡优先级项 {text} 重复")
        result.append(token)
    return tuple(result)


def card_rank_value(card, priority: Sequence[FacePriorityToken]) -> int:
    """第一个匹配项越靠前分越高；不匹配任何项为 0。"""
    for index, token in enumerate(priority):
        if token.matches(card):
            return len(priority) - index
    return 0


def face_priority_score(cards: Iterable, priority: Sequence[FacePriorityToken]) -> float:
    """按出卡位置加权：靠前位置放高优先级的卡得分更高。宝具位置传 None。"""
    if not priority:
        return 0.0
    cards = list(cards)
    n = len(cards)
    return PRIORITY_SCALE * sum(card_rank_value(card, priority) * (n - pos)
                                for pos, card in enumerate(cards) if card is not None)
