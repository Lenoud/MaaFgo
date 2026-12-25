"""按优先级补充 AP 的 Custom Action。

动作只在交接仓库通过 ``--apples priority`` 显式选择时使用。它先复用已有的
``全局-吃体力选择铜`` 滑动动作把果实列表翻到末尾，再用 OCR 依次确认赤铜、
青铜、白银、黄金果实。点击后在确认页重新核对果实名称、用量和“决定”按钮。

数量上限（借鉴 FGA 的补给次数设置）：节点 ``全局-吃体力按优先级`` 的 attach 可写
``max_refills``（本次任务最多补给几次）和 ``max_items``（各果实最多用几个，键为
copper/bronze/silver/gold）。达到上限的果实跳过，改选下一种；全部受限或补给次数
用完就停在行动力回复画面，确认页用量会超限时不点“决定”。不写则不限，保持原行为。

持有量少于本次用量的果实按钮会置灰，点了没有反应；读到这种情况就跳过，改选下一种。
置灰的数字可能读不出（国服实拍「0个持有」读成「①个持有」），所以点击后若确认页一直没有
弹出、果实列表还在，也按不可用处理，改选下一种。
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
# 翻到末尾后自上而下为白银、青铜、赤铜三行；OPTION_ROI 只取名称列。
OPTION_ROI = [445, 130, 190, 425]
CONFIRM_NAME_ROI = [448, 116, 190, 55]
CONFIRM_COUNT_ROI = [470, 346, 360, 45]
CONFIRM_BUTTON_ROI = [735, 550, 210, 65]
OCR_NODE = "全局-吃体力按优先级OCR"
CLICK_NODE = "全局-吃体力按优先级点击"
CONFIRM_TRIES = 3  # 点击果实后最多等几次（每次约 1 秒）确认页


def normalize_ocr_text(value: object) -> str:
    """去掉 OCR 常见空白和全角差异，保留中文名称供精确匹配。"""
    text = unicodedata.normalize("NFKC", str(value or ""))
    # 国服实拍「白银果实」会被读成「自银果实」。
    return re.sub(r"\s+", "", text).replace("自银果实", "白银果实")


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


def parse_held_count(text: object) -> int | None:
    """解析果实列表右侧的“N个持有”；读不出返回 None。"""
    match = re.search(r"([0-9]+)个持有", normalize_ocr_text(text).replace(",", ""))
    return int(match.group(1)) if match else None


def refill_limits(attach: dict | None) -> tuple[int | None, dict[str, int]]:
    """解析补给上限；格式错误抛 ValueError，避免静默放开限制。"""
    attach = attach or {}
    max_refills = attach.get("max_refills")
    if max_refills is not None and (type(max_refills) is not int or max_refills < 0):
        raise ValueError("max_refills 必须是不小于 0 的整数")
    items = attach.get("max_items") or {}
    if not isinstance(items, dict):
        raise ValueError("max_items 必须是对象，例如 {\"gold\": 3}")
    for kind, value in items.items():
        if kind not in APPLE_LABELS:
            raise ValueError(f"max_items 只支持 {', '.join(APPLE_LABELS)}，收到 {kind}")
        if type(value) is not int or value < 0:
            raise ValueError(f"max_items.{kind} 必须是不小于 0 的整数")
    return max_refills, dict(items)


# 按任务累计用量：每次 runner 启动是一个新任务，上限只约束本次任务。
_USAGE: dict[object, dict] = {}


def _task_usage(context) -> dict:
    try:
        key = context.get_task_job().job_id
    except Exception:
        key = "default"
    return _USAGE.setdefault(key, {"refills": 0, "items": {}})


def _attach_of(context, argv) -> dict:
    node = getattr(argv, "node_name", "") or ""
    getter = getattr(context, "get_node_data", None)
    if not node or getter is None:
        return {}
    return (getter(node) or {}).get("attach") or {}


def _best_text(result) -> str:
    best = getattr(result, "best_result", None)
    return normalize_ocr_text(getattr(best, "text", "")) if best else ""


def _ocr(context, image, roi, expected: str, *, threshold: float = 0.85):
    patterns = [expected]
    if "白银" in expected:
        patterns.append(expected.replace("白银", "自银"))
    result = context.run_recognition(OCR_NODE, image, pipeline_override={
        OCR_NODE: {"recognition": {"type": "OCR", "param": {
            "roi": list(roi), "expected": patterns, "threshold": threshold,
        }}}
    })
    return result if result and result.hit else None


def _shortage(context, image, box) -> tuple[int, int] | None:
    """按果实名称所在行读持有量和本次用量，不够时返回两者；读不全按可用处理。"""
    y = box[1]
    held = _ocr(context, image, [800, y - 8, 180, 52], r"[0-9,]+\s*个持有")
    need = _ocr(context, image, [445, y + 54, 370, 46], r"消耗\s*[0-9]+\s*个")
    held_count = parse_held_count(_best_text(held)) if held else None
    need_count = parse_apple_amount(_best_text(need)) if need else None
    if held_count is None or need_count is None or held_count >= need_count:
        return None
    return held_count, need_count


def _still_in_list(context, image, box) -> bool:
    """点击后所选果实那一行的“消耗N个，回复行动力”还在，说明确认页没有弹出。"""
    # 确认页写的是“某某果实的消耗数：N个”，不会命中；“消耗”偶尔被读成“肖耗”，所以不核对它。
    return bool(_ocr(context, image, [445, box[1] + 54, 370, 46], r"[0-9]+\s*个.{0,2}回复行动"))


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
            max_refills, max_items = refill_limits(_attach_of(context, argv))
            usage = _task_usage(context)
            if max_refills is not None and usage["refills"] >= max_refills:
                return _stop_for_no_apple(context, f"本次任务已补给 {usage['refills']} 次，达到上限 {max_refills} 次")

            # 该节点只执行已有的翻页动作，不执行它原本的 next，避免无条件点击铜果实。
            _run_action(context, "全局-吃体力选择铜", [0, 0, 0, 0])
            time.sleep(1)
            image = _capture(context)

            for kind, label in APPLE_PRIORITY:
                cap = max_items.get(kind)
                if cap is not None and usage["items"].get(kind, 0) >= cap:
                    continue
                choice = _ocr(context, image, OPTION_ROI, label)
                if not choice or apple_kind_from_text(_best_text(choice)) != kind:
                    continue
                if short := _shortage(context, image, choice.box):
                    mfaalog.info(f"[AP补给] {label}只剩 {short[0]} 个，本次需要 {short[1]} 个，改用下一种果实")
                    continue
                _run_action(context, CLICK_NODE, choice.box, click=True)
                for _ in range(CONFIRM_TRIES):
                    time.sleep(1)
                    image = _capture(context)
                    confirm = _ocr(context, image, CONFIRM_BUTTON_ROI, r"^决定$", threshold=0.7)
                    if confirm:
                        break
                if confirm or not _still_in_list(context, image, choice.box):
                    break
                mfaalog.info(f"[AP补给] 点击{label}后没有弹出确认页，按不可用处理，改用下一种果实")
            else:
                return _stop_for_no_apple(context, "没有确认到可用的赤铜、青铜、白银或黄金果实（已排除数量不足和达到上限的种类）")

            item = _ocr(context, image, CONFIRM_NAME_ROI, label)
            count = _ocr(context, image, CONFIRM_COUNT_ROI,
                         rf"{label}.*?(?:消耗数|消耗|使用).*?[0-9]+\s*个")
            amount = parse_apple_amount(_best_text(count)) if count else None
            if not item or apple_kind_from_text(_best_text(item)) != kind or not count or amount is None or not confirm:
                raise RuntimeError("未确认果实名称、1～5个用量或决定按钮，已保留确认画面")

            cap = max_items.get(kind)
            used = usage["items"].get(kind, 0)
            if cap is not None and used + amount > cap:
                return _stop_for_no_apple(
                    context, f"{label}本次需要 {amount} 个，已用 {used} 个，会超过上限 {cap} 个，未点击决定")

            _run_action(context, CLICK_NODE, confirm.box, click=True)
            usage["refills"] += 1
            usage["items"][kind] = used + amount
            mfaalog.info(f"[AP补给] 已确认使用{label} {amount}个；本次任务累计补给 {usage['refills']} 次，"
                         f"{label}共 {usage['items'][kind]} 个")
            return CustomAction.RunResult(success=True)
        except Exception as exc:
            mfaalog.error(f"[AP补给] {exc}")
            return CustomAction.RunResult(success=False)
