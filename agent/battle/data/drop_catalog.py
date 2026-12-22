"""掉落目标的物品与礼装图标：按名称或编号从 Atlas Academy 国服数据解析并缓存到本地。

缓存目录：环境变量 ``MAAFGO_CACHE_DIR``，默认 ``<MaaFgo>/.runtime/cache``（已被 .gitignore 忽略）。
战斗中只读缓存；需要联网下载的图标请事先预取，避免在结算时等网络：

    ../fgo-venv/bin/python -m battle.data.drop_catalog --item 英雄之证 --item 6505 --ce 9400340

（在 ``MaaFgo/agent`` 目录执行。）请求只带通用 User-Agent，不包含任何账号信息。
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.request
from pathlib import Path

_PROJECT = Path(__file__).resolve().parents[3]
ITEM_EXPORT = "https://api.atlasacademy.io/export/CN/nice_item.json"
EQUIP_BASIC = "https://api.atlasacademy.io/basic/CN/equip/{id}"
ITEM_ICON = "https://static.atlasacademy.io/CN/Items/{id}.png"
_HEADERS = {"User-Agent": "maafgo-drop-catalog"}


def cache_dir() -> Path:
    return Path(os.environ.get("MAAFGO_CACHE_DIR") or _PROJECT / ".runtime" / "cache")


def _download(url: str, path: Path, timeout: float = 30) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(url, headers=_HEADERS)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = response.read()
    if not data:
        raise ValueError(f"{url} 返回空内容")
    temporary = path.with_suffix(path.suffix + ".part")
    temporary.write_bytes(data)
    temporary.replace(path)
    return path


def item_catalog(*, fetch: bool = True) -> list[dict]:
    path = cache_dir() / "atlas-CN-nice_item.json"
    if not path.is_file():
        if not fetch:
            raise FileNotFoundError(f"缺少物品数据缓存 {path}，请先预取")
        _download(ITEM_EXPORT, path, timeout=60)
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_item(spec, *, fetch: bool = True) -> tuple[int, str]:
    """spec 可以是物品编号或国服名称，返回 (编号, 名称)。"""
    catalog = item_catalog(fetch=fetch)
    if isinstance(spec, int) or (isinstance(spec, str) and spec.strip().isdigit()):
        item_id = int(spec)
        match = next((item for item in catalog if item["id"] == item_id), None)
    else:
        name = str(spec).strip()
        match = next((item for item in catalog if name in (item.get("name"), item.get("originalName"))), None)
    if match is None:
        raise ValueError(f"国服物品数据里找不到 {spec}，请改用物品编号或核对名称")
    return int(match["id"]), str(match["name"])


def item_icon_path(item_id: int, *, fetch: bool = True) -> Path:
    path = cache_dir() / "items" / f"{item_id}.png"
    if not path.is_file():
        if not fetch:
            raise FileNotFoundError(f"缺少物品图标缓存 {path}，请先预取")
        _download(ITEM_ICON.format(id=item_id), path)
    return path


def ce_icon_path(ce_id: int, *, fetch: bool = True) -> tuple[Path, str]:
    """返回 (头像路径, 礼装名称)；名称一并缓存，离线时也能写日志。"""
    folder = cache_dir() / "equip"
    path, meta = folder / f"{ce_id}.png", folder / f"{ce_id}.json"
    if not (path.is_file() and meta.is_file()):
        if not fetch:
            raise FileNotFoundError(f"缺少礼装图标缓存 {path}，请先预取")
        _download(EQUIP_BASIC.format(id=ce_id), meta)
        info = json.loads(meta.read_text(encoding="utf-8"))
        if not info.get("face"):
            raise ValueError(f"礼装 {ce_id} 没有头像地址")
        _download(info["face"], path)
    info = json.loads(meta.read_text(encoding="utf-8"))
    return path, str(info.get("name") or ce_id)


def main(argv=None):
    parser = argparse.ArgumentParser(description="预取掉落目标的物品与礼装图标到本地缓存。")
    parser.add_argument("--item", action="append", default=[], help="物品编号或国服名称，可重复")
    parser.add_argument("--ce", action="append", default=[], type=int, help="礼装编号，可重复")
    args = parser.parse_args(argv)
    for spec in args.item:
        item_id, name = resolve_item(spec)
        print(f"物品 {item_id} {name} -> {item_icon_path(item_id)}")
    for ce_id in args.ce:
        path, name = ce_icon_path(ce_id)
        print(f"礼装 {ce_id} {name} -> {path}")
    print(f"缓存目录 {cache_dir()}")


if __name__ == "__main__":
    main()
