"""按优先级补充 AP 的 Custom Action。

动作只在交接仓库通过 ``--apples priority`` 显式选择时使用。它先复用已有的
``全局-吃体力选择铜`` 滑动动作把果实列表翻到末尾，再用 OCR 依次确认赤铜、
青铜、白银、黄金果实。点击后在确认页重新核对果实名称、用量和“决定”按钮。
"""
from __future__ import annotations

import re
import time
import unicodedata

from maa.agent.agent_server import AgentServer
from maa.custom_action import CustomAction

import mfaalog


APPLE_PRIORITY = (
    ("copper", "赤铜果实"),
    ("bronze", "青铜果实"),
    ("silver", "白银果实"),
    ("gold", "黄金果实"),
)
APPLE_LABELS = dict(APPLE_PRIORITY)

# 这些坐标沿用已经在 replenish_copper 中实机使用过的确认区域。
OPTION_ROI = [445, 425, 190, 128]
CONFIRM_NAME_ROI = [448, 116, 190, 55]
CONFIRM_COUNT_ROI = [470, 346, 360, 45]
CONFIRM_BUTTON_ROI = [735, 550, 210, 65]
OCR_NODE = "全局-吃体力按优先级OCR"
CLICK_NODE = "全局-吃体力按优先级点击"


def normalize_ocr_text(value: object) -> str:
    """去掉 OCR 常见空白和全角差异，保留中文名称供精确匹配。"""
    text = unicodedata.normalize("NFKC", str(value or ""))
    return re.sub(r"\s+", "", text)


def apple_kind_from_text(text: object) -> str | None:
    """从一段 OCR 文本提取果实种类；未知文本返回 None。"""
    normalized = normalize_ocr_text(text)
    for kind, label in APPLE_PRIORITY:
        if label in normalized:
            return kind
    return None


def choose_priority_apple(texts: list[object] | tuple[object, ...]) -> str | None:
    """按赤铜、青铜、白银、黄金顺序从 OCR 文本中选择第一种果实。"""
    normalized = [normalize_ocr_text(text) for text in texts]
    for kind, label in APPLE_PRIORITY:
        if any(label in text for text in normalized):
            return kind
    return None


def parse_apple_amount(text: object) -> int | None:
    """解析确认页的果实消耗量，并只接受 1～5 个。"""
    normalized = normalize_ocr_text(text)
    match = re.search(r"(?:消耗数|消耗|使用).*?([0-9]+)个", normalized)
    if not match:
        return None
    amount = int(match.group(1))
    return amount if 1 <= amount <= 5 else None


def _best_text(result) -> str:
    best = getattr(result, "best_result", None)
    return normalize_ocr_text(getattr(best, "text", "")) if best else ""


def _ocr(context, image, roi, expected: str, *, threshold: float = 0.85):
    result = context.run_recognition(OCR_NODE, image, pipeline_override={
        OCR_NODE: {"recognition": {"type": "OCR", "param": {
            "roi": list(roi), "expected": [expected], "threshold": threshold,
        }}}
    })
    return result if result and result.hit else None


def _run_action(context, name: str, box, *, click: bool = False):
    override = {}
    if click:
        override = {CLICK_NODE: {"action": {"type": "Click"}}}
    detail = context.run_action(name, box, pipeline_override=override)
    if detail is None or not detail.success:
        raise RuntimeError(f"动作失败：{name}")


def _capture(context):
    detail = context.tasker.controller.post_screencap().wait()
    image = detail.get()
    if image is None:
        raise RuntimeError("AP 补给截图失败")
    return image


def _stop_for_no_apple(context, message: str):
    mfaalog.warning(f"[AP补给] {message}，保留行动力回复画面")
    detail = context.run_task("全局-体力不足")
    return CustomAction.RunResult(success=bool(detail and detail.status.succeeded))


@AgentServer.custom_action("replenish_ap_priority")
class ReplenishApPriority(CustomAction):
    """在不使用圣晶石的前提下按固定顺序选择果实。"""

    def run(self, context, argv):
        try:
            # 该节点只执行已有的翻页动作，不执行它原本的 next，避免无条件点击铜果实。
            _run_action(context, "全局-吃体力选择铜", [0, 0, 0, 0])
            time.sleep(1)
            image = _capture(context)

            selected = None
            for kind, label in APPLE_PRIORITY:
                result = _ocr(context, image, OPTION_ROI, label)
                if result and apple_kind_from_text(_best_text(result)) == kind:
                    selected = (kind, label, result)
                    break
            if selected is None:
                return _stop_for_no_apple(context, "没有确认到赤铜、青铜、白银或黄金果实")

            kind, label, choice = selected
            _run_action(context, CLICK_NODE, choice.box, click=True)
            time.sleep(1)
            image = _capture(context)

            item = _ocr(context, image, CONFIRM_NAME_ROI, label)
            count = _ocr(context, image, CONFIRM_COUNT_ROI,
                         rf"{label}.*?(?:消耗数|消耗|使用).*?[0-9]+\s*个")
            confirm = _ocr(context, image, CONFIRM_BUTTON_ROI, r"^决定$", threshold=0.7)
            amount = parse_apple_amount(_best_text(count)) if count else None
            if not item or apple_kind_from_text(_best_text(item)) != kind or not count or amount is None or not confirm:
                raise RuntimeError("未确认果实名称、1～5个用量或决定按钮，已保留确认画面")

            _run_action(context, CLICK_NODE, confirm.box, click=True)
            mfaalog.info(f"[AP补给] 已确认使用{label} {amount}个")
            return CustomAction.RunResult(success=True)
        except Exception as exc:
            mfaalog.error(f"[AP补给] {exc}")
            return CustomAction.RunResult(success=False)
