"""指令卡相性（克制 / 抵抗 / 普通）识别与样本留存。

借鉴 FGA ``CardParser.affinity``：在每张面卡上方的固定区域分别匹配克制、抵抗模板，
都不命中即为普通。只借鉴思路，模板必须来自国服 720p 实拍：放在任一资源根的
``base/image/battle/affinity/weak/*.png`` 与 ``.../resist/*.png``。目录为空时识别关闭，
全部卡保持普通，不改变现有出卡行为。

采样：设置环境变量 ``MAAFGO_AFFINITY_SAMPLE_DIR`` 后，每次读到选卡页就把五张卡上方的
横条存成 JPEG，并在 ``index.jsonl`` 记一行卡色、归属与识别结果，供人工标注后切模板。
每个目录最多保存 ``MAAFGO_AFFINITY_SAMPLE_LIMIT``（默认 120）张，避免占满磁盘。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from functools import lru_cache
from pathlib import Path

import mfaalog

from ..core.enums import CardAffinity
from ..data.resource_paths import resource_roots

_PROJECT = Path(__file__).resolve().parents[3]
# 1280×720 坐标。FGA 的区域是卡面中心右侧、卡顶星标附近；这里放宽到整张卡宽，
# 纵向覆盖卡顶暴击星与上方空白，等国服样本到位后再收紧。
CARD_CENTERS_X = (128, 384, 640, 896, 1152)
BAND_TOP, BAND_BOTTOM = 270, 450
HALF_WIDTH = 128
THRESHOLD = 0.80
_KINDS = (("weak", CardAffinity.WEAK), ("resist", CardAffinity.RESIST))


def card_region(ui_slot: int) -> tuple[int, int, int, int]:
    """返回 (x, y, w, h)，与 MaaFramework 的 ROI 写法一致。"""
    center = CARD_CENTERS_X[ui_slot - 1]
    return center - HALF_WIDTH, BAND_TOP, HALF_WIDTH * 2, BAND_BOTTOM - BAND_TOP


@lru_cache(maxsize=4)
def load_templates(roots: tuple[str, ...] | None = None) -> tuple[tuple[CardAffinity, tuple], ...]:
    """按资源根顺序收集模板；同名文件取最先出现的根。"""
    import cv2

    if roots is None:
        roots = tuple(str(root) for root in resource_roots(_PROJECT))
    result = []
    for name, affinity in _KINDS:
        seen, images = set(), []
        for root in roots:
            folder = Path(root) / "base/image/battle/affinity" / name
            for path in sorted(folder.glob("*.png")) if folder.is_dir() else ():
                if path.name in seen:
                    continue
                image = cv2.imread(str(path), cv2.IMREAD_COLOR)
                if image is not None and image.size:
                    seen.add(path.name)
                    images.append(image)
        result.append((affinity, tuple(images)))
    return tuple(result)


def detect_affinity(image, ui_slot: int, templates=None) -> tuple[CardAffinity, float]:
    """单张卡的相性与最高匹配分；没有模板或都低于阈值时为普通。"""
    import cv2

    templates = load_templates() if templates is None else templates
    x, y, w, h = card_region(ui_slot)
    region = image[max(0, y):y + h, max(0, x):x + w]
    best = (CardAffinity.NORMAL, 0.0)
    for affinity, images in templates:
        for template in images:
            th, tw = template.shape[:2]
            if th > region.shape[0] or tw > region.shape[1]:
                continue
            score = float(cv2.matchTemplate(region, template, cv2.TM_CCOEFF_NORMED).max())
            if score >= THRESHOLD and score > best[1]:
                best = (affinity, score)
    return best


def read_card_affinities(image, cards, templates=None):
    """给面卡填入相性；模板为空时原样返回。"""
    templates = load_templates() if templates is None else templates
    if not any(images for _, images in templates):
        return tuple(cards)
    result = []
    for card in cards:
        affinity, score = detect_affinity(image, card.ui_slot, templates)
        if affinity is not CardAffinity.NORMAL:
            mfaalog.diagnostic(f"[卡牌相性] 卡{card.ui_slot} {affinity.value} score={score:.3f}")
        result.append(replace(card, affinity=affinity))
    return tuple(result)


def save_affinity_sample(image, cards, directory: str | None = None) -> Path | None:
    """开启采样时保存五张卡上方的横条和一行索引；未开启、超量或失败时返回 None。"""
    directory = directory or os.environ.get("MAAFGO_AFFINITY_SAMPLE_DIR")
    if not directory or image is None:
        return None
    try:
        import cv2

        folder = Path(directory)
        folder.mkdir(parents=True, exist_ok=True)
        limit = int(os.environ.get("MAAFGO_AFFINITY_SAMPLE_LIMIT", "120"))
        if sum(1 for _ in folder.glob("*.jpg")) >= limit:
            return None
        stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{int(time.time() * 1000) % 1000:03d}"
        path = folder / f"{stamp}.jpg"
        band = image[max(0, BAND_TOP - 20):BAND_BOTTOM + 20, :]
        if not cv2.imwrite(str(path), band, [cv2.IMWRITE_JPEG_QUALITY, 92]):
            return None
        record = {"file": path.name, "band_top": max(0, BAND_TOP - 20), "cards": [
            {"slot": card.ui_slot, "color": card.color.value, "owner_slot": card.owner_slot,
             "owner_servant_id": card.owner_servant_id, "affinity": card.affinity.value}
            for card in cards]}
        with (folder / "index.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return path
    except Exception as exc:  # 采样失败不能影响战斗
        mfaalog.warning(f"[卡牌相性] 样本保存失败：{exc}")
        return None
