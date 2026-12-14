"""Check co-registered transparent cover/base PNGs. Inspect exterior edges, contact anchors and optional mesh pairs."""
from __future__ import annotations
import argparse
import math
from pathlib import Path

from inspect_common import READ_ERRORS, alpha, finite, local, point, positive_int, read_obj, report


def edge(e, angle, base, cover, size, threshold):
    if not isinstance(e, dict) or e.get("side") not in ("left", "right") or not point(e.get("origin")):
        raise ValueError("每条边需要 side 为 left 或 right 和像素坐标 origin")
    w, h = e.get("width"), e.get("height")
    minimum, margin = e.get("minRows", 1), e.get("minMarginPx", 0)
    if not all(positive_int(v) for v in (w,h,minimum)) or minimum > h:
        raise ValueError("扫描宽、高、最少采样行数应为正整数，行数不能超过高度")
    if not finite(margin) or margin < 0:
        raise ValueError("minMarginPx 应为非负数")
    ox, oy = e["origin"]
    direction = -1 if e["side"] == "left" else 1
    cs, sn = math.cos(angle), math.sin(angle)
    dx, dy = cs * direction, sn * direction
    # origin is the inner end of the lowest scanline. Walk along the head's own axes.
    for i in (0, w-1):
        for j in (0, h-1):
            x, y = ox + j*sn + i*dx, oy - j*cs + i*dy
            if not (0 <= x < size[0] and 0 <= y < size[1]):
                raise ValueError(f"{e['side']} 扫描范围超出画布，请调整范围或扩大透明留边")
    rows = missing = leaks = clipped = 0
    worst = at = first_missing = None
    for j in range(h):
        ax, ay = ox + j*sn, oy - j*cs
        outer = inner = -1
        for i in range(w-1, -1, -1):
            coord = (math.floor(ax+i*dx), math.floor(ay+i*dy))
            if outer < 0 and cover[coord] >= threshold:
                outer = i
            if inner < 0 and base[coord] >= threshold:
                inner = i
            if inner >= 0 and outer >= 0:
                break
        if inner < 0:
            continue
        rows += 1
        if max(outer, inner) == w-1:
            clipped += 1
        if outer < 0:
            missing += 1
            if first_missing is None:
                first_missing = j
            continue
        distance = outer-inner
        if worst is None or distance < worst:
            worst, at = distance, j
        if distance < margin:
            leaks += 1
    data = {"side":e["side"], "rows":rows, "missingCoverRows":missing, "firstMissingRow":first_missing,
            "shortMarginRows":leaks, "clippedRows":clipped, "worstMarginPx":worst, "worstRow":at}
    issues = []
    if rows < minimum:
        issues.append(f"底层有效行数仅 {rows}，至少需要 {minimum}")
    if missing:
        issues.append(f"有 {missing} 行上层缺失")
    if leaks:
        issues.append(f"有 {leaks} 行包覆不足，最小余量 {worst} px，要求 {margin} px")
    if clipped:
        issues.append(f"{clipped} 行触及扫描外边界，需扩大范围")
    return data, issues


def inspect(a):
    data = read_obj(a.manifest)
    frames = data.get("frames")
    threshold = data.get("threshold", 128)
    if not isinstance(frames, list) or not frames or not positive_int(threshold) or threshold > 255:
        raise ValueError("需要非空 frames 数组，threshold 为 1 到 255 的整数")
    root = a.manifest.parent
    result = {"threshold":threshold, "frames":[], "errors":[]}
    labels = set()
    for idx, f in enumerate(frames):
        label = f.get("id") if isinstance(f, dict) else None
        if not isinstance(label, str) or not label.strip() or label in labels:
            result["errors"].append(f"第 {idx+1} 帧需要唯一字符串 id")
            continue
        labels.add(label)
        stats = {"id":label, "edges":[], "failedAnchors":[], "pairDriftPx":[]}
        result["frames"].append(stats)
        try:
            angle = f.get("rollDeg", 0)
            edges, anchors, pairs = (f.get(k, []) for k in ("edges","anchors","pairs"))
            if not finite(angle) or not all(isinstance(x, list) for x in (edges,anchors,pairs)) or not (anchors or edges):
                raise ValueError("请指定有效的 rollDeg 和至少一组 edges 或 anchors")
            bp, cp = (local(root, f.get(k)) for k in ("base", "cover"))
            if bp.samefile(cp):
                raise ValueError("上层与底层不能是同一文件")
            b, c = alpha(bp), alpha(cp)
            if b.size != c.size:
                raise ValueError("上下层尺寸不一致")
            base, cover = b.load(), c.load()
            for e in edges:
                info, issues = edge(e, math.radians(angle), base, cover, b.size, threshold)
                stats["edges"].append(info)
                for msg in issues:
                    result["errors"].append(f"{label} · {info['side']} · {msg}")
            for v in anchors:
                if not point(v) or not (0 <= v[0] < b.width and 0 <= v[1] < b.height):
                    raise ValueError(f"接触点无效或越界 {v}")
                pos = (int(v[0]), int(v[1]))
                if min(base[pos],cover[pos]) < threshold:
                    stats["failedAnchors"].append(v)
            if stats["failedAnchors"]:
                result["errors"].append(f"{label} · {len(stats['failedAnchors'])} 处预定接触点缺少重叠")
            for v in pairs:
                if (not isinstance(v, list) or len(v) != 3 or not point(v[0]) or not point(v[1])
                        or not finite(v[2]) or v[2] < 0):
                    raise ValueError("pairs 每项应为 [[x1,y1],[x2,y2],允许偏移像素]")
                if any(not (0 <= p[0] < b.width and 0 <= p[1] < b.height) for p in v[:2]):
                    raise ValueError("材料接点超出画布")
                drift = math.dist(v[0],v[1])
                stats["pairDriftPx"].append(round(drift,4))
                if drift > v[2]:
                    result["errors"].append(f"{label} · 接点偏移 {drift:.3f} px 超过 {v[2]} px")
        except READ_ERRORS as e:
            result["errors"].append(f"{label} · {e}")
    return result


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("manifest", type=Path)
    cli.add_argument("--report", type=Path, help="新建 JSON 报告，默认输出到控制台")
    a = cli.parse_args()
    try:
        data = inspect(a)
    except READ_ERRORS as e:
        data = {"errors":[str(e)]}
    try:
        return report(data, a.report)
    except READ_ERRORS as e:
        cli.error(str(e))


if __name__ == "__main__":
    raise SystemExit(main())
