"""战利品页的素材、礼装计数。纯 OpenCV，可离线测试。

借鉴 FGA ``MaterialsTracker`` / ``CEDropsTracker``：在战利品页用目标图标找出所有出现位置
并计数，只借鉴思路，未复制其代码或图片。图标来自 Atlas Academy 的国服物品与礼装头像，
带透明通道时用作遮罩，忽略游戏里掉落格的稀有度底色。游戏内图标尺寸未知，先多尺度
搜索最佳缩放，再在该尺度下取所有高于阈值的峰值并做非极大值抑制。

坐标为 1280×720。掉落格区域排除顶部标题和右下“下一步”按钮；实拍样本到位后再收紧。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np

DROP_REGION = (40, 80, 1200, 500)
DEFAULT_SCALES = tuple(round(0.40 + 0.05 * i, 2) for i in range(11))  # 0.40～0.90
THRESHOLD = 0.85


@dataclass(frozen=True)
class Icon:
    image: np.ndarray            # BGR
    mask: np.ndarray | None      # 单通道 0/255；无透明通道时为 None


def load_icon(path: str | Path) -> Icon:
    import cv2

    raw = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if raw is None or raw.size == 0:
        raise ValueError(f"无法读取图标 {path}")
    if raw.ndim == 2:
        return Icon(cv2.cvtColor(raw, cv2.COLOR_GRAY2BGR), None)
    if raw.shape[2] == 4:
        mask = np.where(raw[:, :, 3] > 128, 255, 0).astype(np.uint8)
        return Icon(np.ascontiguousarray(raw[:, :, :3]), mask if mask.any() else None)
    return Icon(raw, None)


def _resize(icon: Icon, scale: float) -> Icon:
    import cv2

    h, w = icon.image.shape[:2]
    size = (max(4, round(w * scale)), max(4, round(h * scale)))
    image = cv2.resize(icon.image, size, interpolation=cv2.INTER_AREA)
    mask = None
    if icon.mask is not None:
        mask = cv2.resize(icon.mask, size, interpolation=cv2.INTER_NEAREST)
        mask = cv2.merge([mask, mask, mask])
    return Icon(image, mask)


def _scores(region: np.ndarray, icon: Icon) -> np.ndarray:
    import cv2

    result = cv2.matchTemplate(region, icon.image, cv2.TM_CCOEFF_NORMED, mask=icon.mask)
    return np.nan_to_num(result, nan=-1.0, posinf=-1.0, neginf=-1.0)


def find_icon(image: np.ndarray, icon: Icon, *, region=DROP_REGION, scales=DEFAULT_SCALES,
              threshold: float = THRESHOLD) -> list[tuple[int, int, int, int, float]]:
    """返回 (x, y, w, h, score)，坐标相对整张截图。"""
    return find_icon_with_scale(image, icon, region=region, scales=scales, threshold=threshold)[0]


def find_icon_with_scale(image: np.ndarray, icon: Icon, *, region=DROP_REGION, scales=DEFAULT_SCALES,
                         threshold: float = THRESHOLD):
    """同 find_icon，另返回命中的缩放；未命中时缩放为 None，供调用方缓存后只搜单一尺度。"""
    x0, y0, w0, h0 = region
    area = image[y0:y0 + h0, x0:x0 + w0]
    best_scale, best_score, best_map, best_icon = None, -1.0, None, None
    for scale in scales:
        scaled = _resize(icon, scale)
        th, tw = scaled.image.shape[:2]
        if th > area.shape[0] or tw > area.shape[1]:
            continue
        scores = _scores(area, scaled)
        peak = float(scores.max())
        if peak > best_score:
            best_scale, best_score, best_map, best_icon = scale, peak, scores, scaled
    if best_map is None or best_score < threshold:
        return [], None
    th, tw = best_icon.image.shape[:2]
    found = []
    scores = best_map.copy()
    while True:
        index = int(scores.argmax())
        y, x = divmod(index, scores.shape[1])
        score = float(scores[y, x])
        if score < threshold:
            break
        found.append((x0 + x, y0 + y, tw, th, score))
        # 同一格内的相邻峰值不重复计数。
        scores[max(0, y - th // 2):y + th // 2 + 1, max(0, x - tw // 2):x + tw // 2 + 1] = -1.0
    return found, best_scale


def count_icon(image: np.ndarray, icon: Icon, **kwargs) -> int:
    return len(find_icon(image, icon, **kwargs))
