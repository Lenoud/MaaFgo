"""战后战利品页的掉落记录、截图与按掉落停止。

借鉴 FGA 的 ScreenshotDrops、MaterialsTracker 与 CEDropsTracker，只借鉴思路。默认关闭，
在章节规则里覆盖节点 ``结算-掉落记录`` 开启：

    "结算-掉落记录": {"enabled": true, "attach": {
        "screenshot": true,
        "items": [{"name": "英雄之证", "stop_at": 30}, {"id": 6505}],
        "ces": [{"id": 9400340, "stop_at": 1}],
        "max_screenshots": 300}}

战利品页以右下“下一步”识别（与 FGA 国服模板一致）。每场只记录一次：同一页反复识别
靠锁存去重，离开战利品页时解除。截图存到 ``$MAAFGO_RUNTIME_DIR/drops``，累计结果写
``summary.json``。管线结算链在达到停止条件时命中节点并 StopTask；主线、自由本、幕间
的 Python 结算循环调用 ``check_settlement_drops``，达到条件时抛出 DropStopReached。
图标只读本地缓存，请先用 ``battle.data.drop_catalog`` 预取，战斗中不联网。
"""
from __future__ import annotations

import json
import os
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

_AGENT_DIR = str(Path(__file__).resolve().parents[1])
if _AGENT_DIR not in sys.path:
    sys.path.insert(0, _AGENT_DIR)

from maa.agent.agent_server import AgentServer
from maa.custom_recognition import CustomRecognition

import mfaalog
from battle.data import drop_catalog
from battle.perception.drop_counter import DEFAULT_SCALES, find_icon_with_scale, load_icon

NODE = "结算-掉落记录"
PAGE_NODE = "战斗_战利品下一步"


class DropStopReached(RuntimeError):
    pass


@dataclass(frozen=True)
class DropTarget:
    kind: str          # item / ce
    id: int
    name: str
    stop_at: int | None = None

    @property
    def label(self) -> str:
        return f"{'礼装' if self.kind == 'ce' else ''}{self.name}"


@dataclass(frozen=True)
class DropConfig:
    screenshot: bool = True
    targets: tuple[DropTarget, ...] = ()
    max_screenshots: int = 300


def _stop_at(entry: dict, label: str) -> int | None:
    value = entry.get("stop_at")
    if value is None:
        return None
    if type(value) is not int or value < 1:
        raise ValueError(f"{label} 的 stop_at 必须是不小于 1 的整数")
    return value


def parse_config(attach: dict | None, *, fetch: bool = False) -> DropConfig:
    """解析节点 attach；名称按本地缓存解析，fetch=False 时不联网。"""
    attach = attach or {}
    targets = []
    for entry in attach.get("items") or []:
        if not isinstance(entry, dict) or not ("id" in entry or "name" in entry):
            raise ValueError("items 每项要写 id 或 name")
        item_id, name = drop_catalog.resolve_item(entry.get("id", entry.get("name")), fetch=fetch)
        targets.append(DropTarget("item", item_id, name, _stop_at(entry, name)))
    for entry in attach.get("ces") or []:
        if not isinstance(entry, dict) or type(entry.get("id")) is not int:
            raise ValueError("ces 每项要写整数 id")
        _, name = drop_catalog.ce_icon_path(entry["id"], fetch=fetch)
        targets.append(DropTarget("ce", entry["id"], name, _stop_at(entry, name)))
    limit = attach.get("max_screenshots", 300)
    if type(limit) is not int or limit < 0:
        raise ValueError("max_screenshots 必须是不小于 0 的整数")
    return DropConfig(attach.get("screenshot", True) is not False, tuple(targets), limit)


@dataclass
class DropRecord:
    battle: int
    counts: dict[str, int]
    totals: dict[str, int]
    screenshot: str | None = None
    stop_reason: str | None = None


@dataclass
class _State:
    latched: bool = False
    battles: int = 0
    totals: Counter = field(default_factory=Counter)
    stopped: str | None = None


_STATES: dict[object, _State] = {}
_ICONS: dict[tuple[str, int], object] = {}
# 首次命中后的最佳缩放；之后每场只搜这一尺度，结算时不卡顿。
_SCALES: dict[tuple[str, int], float] = {}


def _root(context):
    try:
        return context.get_task_job().job_id
    except Exception:
        return "default"


def _node_config(context) -> DropConfig | None:
    data = context.get_node_data(NODE) or {}
    if not data.get("enabled", False):
        return None
    return parse_config(data.get("attach") or {})


def _icon(target: DropTarget):
    key = (target.kind, target.id)
    if key not in _ICONS:
        if target.kind == "ce":
            path, _ = drop_catalog.ce_icon_path(target.id, fetch=False)
        else:
            path = drop_catalog.item_icon_path(target.id, fetch=False)
        _ICONS[key] = load_icon(path)
    return _ICONS[key]


def _drops_dir() -> Path | None:
    runtime = os.environ.get("MAAFGO_RUNTIME_DIR")
    return Path(runtime) / "drops" if runtime else None


def _save_screenshot(image, root, battle: int, limit: int) -> str | None:
    folder = _drops_dir()
    if folder is None or limit == 0:
        return None
    import cv2

    folder.mkdir(parents=True, exist_ok=True)
    if sum(1 for _ in folder.glob("*.jpg")) >= limit:
        return None
    path = folder / f"{time.strftime('%Y%m%d-%H%M%S')}-task{root}-battle{battle:03d}.jpg"
    return path.name if cv2.imwrite(str(path), image, [cv2.IMWRITE_JPEG_QUALITY, 90]) else None


def _write_summary(root, state: _State, record: DropRecord) -> None:
    folder = _drops_dir()
    if folder is None:
        return
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / "index.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"task": root, **record.__dict__}, ensure_ascii=False) + "\n")
    (folder / "summary.json").write_text(json.dumps({
        "task": root, "battles": state.battles, "totals": dict(state.totals), "stopped": state.stopped,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def on_drop_page(context, image) -> bool:
    result = context.run_recognition(PAGE_NODE, image)
    return bool(result and result.hit)


def record_drops(context, image, config: DropConfig) -> DropRecord | None:
    """在战利品页记录一次；同一页重复调用返回 None。离开战利品页时解除锁存。"""
    root = _root(context)
    state = _STATES.setdefault(root, _State())
    if not on_drop_page(context, image):
        state.latched = False
        return None
    if state.latched:
        return None
    state.latched = True
    state.battles += 1
    counts = {}
    for target in config.targets:
        try:
            key = (target.kind, target.id)
            scales = (_SCALES[key],) if key in _SCALES else DEFAULT_SCALES
            found, scale = find_icon_with_scale(image, _icon(target), scales=scales)
            if scale is not None:
                _SCALES[key] = scale
            counts[target.label] = len(found)
        except Exception as exc:
            mfaalog.warning(f"[掉落] {target.label} 计数失败，本场按 0 记：{exc}")
            counts[target.label] = 0
        state.totals[target.label] += counts[target.label]
    screenshot = _save_screenshot(image, root, state.battles, config.max_screenshots) if config.screenshot else None
    reached = [f"{t.label}累计 {state.totals[t.label]}≥{t.stop_at}" for t in config.targets
               if t.stop_at is not None and state.totals[t.label] >= t.stop_at]
    if reached:
        state.stopped = "，".join(reached)
    record = DropRecord(state.battles, counts, dict(state.totals), screenshot, state.stopped)
    detail = "、".join(f"{name}×{n}" for name, n in counts.items()) or "未设计数目标"
    mfaalog.info(f"[掉落] 第 {state.battles} 场 {detail}；累计 {dict(state.totals) or '无'}"
                 + (f"；截图 {screenshot}" if screenshot else ""))
    if state.stopped:
        mfaalog.warning(f"[掉落] 达到停止条件：{state.stopped}，停在战利品页")
    _write_summary(root, state, record)
    return record


def check_settlement_drops(context, image) -> DropRecord | None:
    """Python 结算循环每帧调用；未开启时立即返回，达到停止条件抛出 DropStopReached。"""
    try:
        config = _node_config(context)
    except ValueError as exc:
        mfaalog.error(f"[掉落] 配置无效，本次不记录掉落：{exc}")
        return None
    except FileNotFoundError as exc:
        mfaalog.error(f"[掉落] {exc}")
        return None
    if config is None:
        return None
    record = record_drops(context, image, config)
    if record and record.stop_reason:
        raise DropStopReached(f"达到掉落停止条件：{record.stop_reason}")
    return record


@AgentServer.custom_recognition("native_drop_record")
class NativeDropRecord(CustomRecognition):
    """管线结算链调用：记录掉落为副作用，只有达到停止条件时命中，交给节点 StopTask。"""

    def analyze(self, context, argv):
        try:
            check_settlement_drops(context, argv.image)
        except DropStopReached as exc:
            return CustomRecognition.AnalyzeResult(box=(0, 0, 1, 1), detail={"reason": str(exc)})
        return None
