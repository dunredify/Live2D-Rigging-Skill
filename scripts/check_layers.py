"""Check same-canvas PNGs, Layers.json or a schema-2 rig.json with cropped PNGs."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
from pathlib import Path

from inspect_common import READ_ERRORS, alpha, finite, local, point, positive_int, read_obj, report


def size_of(obj, k1, k2):
    wh = (obj.get(k1), obj.get(k2))
    if not all(positive_int(n) for n in wh):
        raise ValueError(f"{k1}, {k2} 应为正整数")
    return wh


def bounds(box, canvas):
    if not isinstance(box, dict):
        raise ValueError("缺少裁片边界")
    xy = (box.get("x"), box.get("y"))
    wh = size_of(box, "w", "h")
    if any(type(k) is not int or k < 0 or k + n > total for k, n, total in zip(xy, wh, canvas)):
        raise ValueError(f"裁片超出画布或位置不是非负整数 {box}")
    return (*xy, xy[0]+wh[0], xy[1]+wh[1])


def masks(rows, errors, alternate):
    field = "looseMask" if alternate else "mask"
    links = {}
    for label, p in rows.items():
        target = p.get("clipBy") if "clipBy" in p else p.get("mask")
        if alternate and p.get("looseMask") is not None:
            target = p["looseMask"]
        if target is None:
            continue
        if not isinstance(target, str) or target not in rows:
            errors.append(f"{label} · {field} 引用了不存在的图层 {target!r}")
        else:
            links[label] = target
    done = set()
    for k in links:
        path = {}
        while k in links and k not in done:
            if k in path:
                errors.append(f"{field} 循环引用 · " + " → ".join([*list(path)[path[k]:], k]))
                break
            path[k] = len(path)
            k = links[k]
        done.update(path)


def check(a):
    src = a.source.resolve(strict=True)
    result = {"errors": [], "warnings": [], "checkedPng": 0, "checkedHashes": 0, "checkedBindings": 0}
    err = result["errors"]
    warn = result["warnings"]
    movement = None
    wh = tuple(a.size) if a.size else None
    if wh and not all(positive_int(k) for k in wh):
        raise ValueError("画布尺寸应为正整数")
    if src.is_dir():
        mode = "canvas-folder"
        root = src
        parts = [{"id": p.stem, "file": p.name} for p in sorted(src.iterdir())
                 if p.suffix.lower() == ".png" and p.is_file()]
    else:
        data = read_obj(src)
        if "parts" in data and data.get("schema") == 2:
            mode = "rig"
            parts = data["parts"]
            dim = size_of(data, "canvasWidth", "canvasHeight")
            root = a.public or next((p for p in src.parents if p.name == "public"), src.parent)
            movement = a.movement or src.with_name("movement.json")
            if not a.movement and not movement.is_file():
                movement = None
                warn.append("无同目录 movement.json，未检查绑定")
            for key in ("headPivot", "neckPivot", "eyeLCenter", "eyeRCenter", "mouthCenter"):
                if key in data and not point(data[key]):
                    err.append(f"{key} 应为 [x,y]")
        elif "items" in data:
            mode = "exchange"
            parts = data["items"]
            dim = size_of(data, "width", "height")
            root = src.parent
        else:
            raise ValueError("只接受整画布 PNG 目录、Layers.json 或 schema 2 的 rig.json")
        if wh and wh != dim:
            err.append(f"清单尺寸 {dim} 与指定尺寸 {wh} 不一致")
        wh = dim
    if mode != "rig" and (a.movement or a.public):
        raise ValueError("--movement 和 --public 只用于 rig.json")
    if not isinstance(parts, list) or not parts:
        raise ValueError("没有待检查图层")
    result.update(mode=mode, layers=len(parts))
    rows = {}
    names = set()
    z = Counter()
    for i, p in enumerate(parts):
        if not isinstance(p, dict) or not isinstance(p.get("id"), str) or not p["id"].strip():
            err.append(f"第 {i+1} 项缺少图层 ID")
            continue
        key = p["id"]
        if key.casefold() in names:
            err.append(f"{key} · 重复图层 ID")
            continue
        rows[key] = p
        names.add(key.casefold())
        if mode != "canvas-folder":
            index = p.get("zIndex" if mode == "rig" else "z")
            if type(index) is not int:
                err.append(f"{key} · 层序应为整数")
            else:
                z[index] += 1
            if "pivot" in p and not point(p["pivot"]):
                err.append(f"{key} · 旋转中心无效")
            if "opacity" in p and (not finite(p["opacity"]) or not 0 <= p["opacity"] <= 1):
                err.append(f"{key} · 不透明度应在 0 到 1 之间")
            if "visible" in p and type(p["visible"]) is not bool:
                err.append(f"{key} · visible 应为布尔值")
            if mode == "rig" and any(not positive_int(p.get(k)) for k in ("meshCols","meshRows")):
                err.append(f"{key} · 网格行列应为正整数")
        try:
            file = local(root, p.get("src" if mode == "rig" else "file"))
            if "sha256" in p:
                result["checkedHashes"] += 1
                if hashlib.sha256(file.read_bytes()).hexdigest() != p["sha256"]:
                    err.append(f"{key} · SHA-256 与清单不符")
            channel = alpha(file)
            result["checkedPng"] += 1
            if not wh:
                wh = channel.size
            expected = wh
            if mode == "rig":
                x, y, r, b = bounds(p.get("bounds"), wh)
                expected = (r-x, b-y)
            if channel.size != expected:
                err.append(f"{key} · PNG 为 {channel.size}，期望 {expected}")
            if mode == "exchange" and "source" in p:
                x, y, r, b = bounds(p["source"], wh)
                u, v, s, t = channel.getbbox()
                if u < x or v < y or s > r or t > b:
                    err.append(f"{key} · 画布中的非透明像素超出登记的裁片范围")
            if channel.getextrema()[0] == 255:
                warn.append(f"{key} · 整张不透明，确认是否为背景或有意使用的矩形")
            del channel
        except READ_ERRORS as ex:
            err.append(f"{key} · {ex}")
    result["canvas"] = wh
    if repeats := [k for k,v in z.items() if v > 1]:
        warn.append(f"层序重复，确认同序绘制顺序 {repeats}")
    masks(rows, err, False)
    if any(p.get("looseMask") is not None for p in rows.values()):
        masks(rows, err, True)
    if movement:
        bindings = read_obj(movement).get("bindings")
        if not isinstance(bindings, dict):
            raise ValueError("movement.json 缺少 bindings 对象")
        for k in sorted(rows.keys() - bindings.keys()):
            err.append(f"{k} · 缺少绑定")
        for k in sorted(bindings.keys() - rows.keys()):
            err.append(f"{k} · 绑定没有对应图层")
        for k in rows.keys() & bindings.keys():
            b = bindings[k]
            if not isinstance(b, dict) or not isinstance(b.get("role"), str) or not b["role"].strip():
                err.append(f"{k} · 绑定缺少 role")
            else:
                result["checkedBindings"] += 1
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("--size", nargs=2, type=int, metavar=("W","H"))
    cli.add_argument("--public", type=Path, help="rig 中 src 相对的资源根目录，默认自动找 public")
    cli.add_argument("--movement", type=Path, help="未指定则查找与 rig 同目录的 movement.json")
    cli.add_argument("--report", type=Path, help="新建 JSON 报告，默认输出到控制台")
    a = cli.parse_args()
    try:
        result = check(a)
    except READ_ERRORS as e:
        result = {"errors": [str(e)]}
    try:
        return report(result, a.report)
    except READ_ERRORS as e:
        cli.error(str(e))


if __name__ == "__main__":
    raise SystemExit(main())
