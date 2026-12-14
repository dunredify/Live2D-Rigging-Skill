"""Stress-test native Cubism updates and check return to the default pose.

    python -B core_sweep.py model.moc3 --core PATH_TO_CORE --frames 1024 -o qa.json

Each parameter is tested alone at both ends of its own range and in combination.
Warnings can reflect intended behavior, including off-canvas artwork, parameters
that depend on other controls, or sparse key sets. Timing covers csmUpdateModel
only. This test does not run a host, physics, tracking or a renderer.
"""
import argparse
import hashlib
import math
import statistics
import sys
import time
from pathlib import Path

from cubism_core import Model, F, P, Void, check, write_json


def file_hash(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def waves(params, count):
    for frame in range(count):
        t = 2 * math.pi * frame / count
        yield [(p["min"] + p["max"]) * .5 + (p["max"] - p["min"]) * .5
               * math.sin((i % 13 + 2) * t + i * 1.372)
               for i, p in enumerate(params)]


def run(path, core, count=256):
    check(count > 0, "Frame count must be positive")
    path = Path(path)
    sha = file_hash(path)
    m = Model(path, core)
    base = m.frame({})
    n = len(m.meshes)
    params = m.parameters
    neutral = [p["default"] for p in params]
    sizes = m.array("DrawableVertexCounts")[:n]
    positions = m.array("DrawableVertexPositions", P(F))
    alpha = m.array("DrawableOpacities", F)
    order = m.array("DrawableRenderOrders")
    mul = m.array("DrawableMultiplyColors", F * 4)
    screen = m.array("DrawableScreenColors", F * 4)
    reset = m.bind("ResetDrawableDynamicFlags", None, Void)
    update = m.bind("UpdateModel", None, Void)
    W, H = m.canvas["size"]
    x0, y0 = m.canvas["origin"]
    ppu = m.canvas["pixelsPerUnit"]
    extrema = [math.inf, -math.inf, math.inf, -math.inf]
    check(sum(sizes) > 0, "No mesh vertices to inspect")
    alpha_range = [1., 0.]
    clipped, alpha_issues = set(), set()
    inactive, partial, unsorted = [], [], []
    stats = {"checked": 0, "fractional_alpha_overshoot": 0, "error": 0}
    for p in params:
        if p["keys"] != sorted(set(p["keys"])):
            unsorted.append(p["id"])
        if not p["keys"] or p["keys"][0] > p["min"] or p["keys"][-1] < p["max"]:
            partial.append(p["id"])

    def step(values):
        for i, val in enumerate(values):
            m.values[i] = val
        reset(m.model)
        t0 = time.perf_counter_ns()
        update(m.model)
        return (time.perf_counter_ns() - t0) / 1e6

    def scan(tag, snapshot=False):
        alphas = alpha[:n]
        check(all(map(math.isfinite, alphas)), f"{tag}: non-finite opacity")
        amin, amax = min(alphas), max(alphas)
        stats["checked"] += 1
        if amin < -1e-5 or amax > 1.00001:
            alpha_issues.update(m.meshes[i] for i, a in enumerate(alphas) if a < -1e-5 or a > 1.00001)
        elif amin < 0 or amax > 1:
            stats["fractional_alpha_overshoot"] += 1
        alpha_range[0], alpha_range[1] = min(alpha_range[0], amin), max(alpha_range[1], amax)
        snap = []
        for i, nm in enumerate(m.meshes):
            data = positions[i][:2 * sizes[i]] if sizes[i] else []
            colors = (*mul[i], *screen[i])
            check(all(map(math.isfinite, data)) and all(map(math.isfinite, colors)),
                  f"{tag}: non-finite coordinate or color in {nm}")
            if snapshot:
                snap.append((alphas[i], order[i], colors, data))
            if not data:
                continue
            x, y = data[0::2], data[1::2]
            l, r = x0 + ppu * min(x), x0 + ppu * max(x)
            u, b = y0 - ppu * max(y), y0 - ppu * min(y)
            if l < -1e-3 or r > W+1e-3 or u < -1e-3 or b > H+1e-3:
                clipped.add(nm)
            extrema[0], extrema[1] = min(extrema[0], l), max(extrema[1], r)
            extrema[2], extrema[3] = min(extrema[2], u), max(extrema[3], b)
        return snap

    baseline = [(d["opacity"], d["renderOrder"], (*d["multiplyColor"], *d["screenColor"]),
                 d["positions"]) for d in base["drawables"]]
    for i, p in enumerate(params):
        changed = False
        for edge in ["min", "max"]:
            values = neutral.copy()
            values[i] = p[edge]
            step(values)
            if scan(p["id"] + "." + edge, True) != baseline:
                changed = True
        if not changed:
            inactive.append(p["id"])

    for edge in ["min", "max"]:
        step([p[edge] for p in params])
        scan("all." + edge)
    # Measure native updates on a contiguous sweep. Inspect the same poses in a second pass.
    for pose in waves(params, min(count, 48)):
        step(pose)
    elapsed = [step(pose) for pose in waves(params, count)]
    for k, pose in enumerate(waves(params, count)):
        step(pose)
        scan(f"wave.{k}")
    final = m.frame({})
    # Core may retain cached data for a drawable hidden in both neutral frames.
    # A mask used by a visible drawable must still be compared.
    active_masks = {i for d in base["drawables"] if d["visible"] for i in d["masks"]}
    hidden_changes = []
    for i, (da, db) in enumerate(zip(base["drawables"], final["drawables"])):
        check(da["visible"] == db["visible"], f"{da['id']}: neutral visibility drift")
        err = max((abs(a - b) for a, b in zip(da["positions"], db["positions"])), default=0.)
        err = max(err, abs(da["opacity"] - db["opacity"]))
        if not da["visible"] and i not in active_masks:
            if err >= 1e-5:
                hidden_changes.append(da["id"])
            continue
        stats["error"] = max(stats["error"], err)
        check(da["renderOrder"] == db["renderOrder"], "Neutral render order drift")
    check(stats["error"] < 1e-5, "Neutral geometry or opacity drift")
    check(file_hash(path) == sha, "Model changed mid-test")
    return {
        "sha256": sha, "core": m.core, "mocVersion": m.version,
        "parameters": len(params), "drawables": n,
        "vertices": sum(sizes), "measuredFrames": count, "checkedFrames": stats["checked"],
        "csmUpdateModelMilliseconds": {
            "mean": statistics.mean(elapsed), "median": statistics.median(elapsed),
            "p95": sorted(elapsed)[math.ceil(count * .95) - 1], "max": max(elapsed)},
        "opacityRange": alpha_range, "roundoffFrames": stats["fractional_alpha_overshoot"],
        "canvas": [W, H], "xyExtentsPx": extrema,
        "warnings": {"beyondCanvas": sorted(clipped), "opacityOutsideUnitRange": sorted(alpha_issues),
                     "noChangeAtNeutral": inactive, "hiddenNeutralDataChanged": hidden_changes,
                     "partialKeyRange": partial, "unsortedOrRepeatedKeys": unsorted},
        "neutralReturnMaxError": stats["error"]
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("moc", type=Path)
    ap.add_argument("--core", type=Path, required=True, help="trusted native Cubism Core library file")
    ap.add_argument("--frames", type=int, default=256, help="wave frames, excluding individual extremes")
    ap.add_argument("-o", "--out", default="-", help="write JSON to a new file, default stdout")
    args = ap.parse_args()
    try:
        write_json(args.out, run(args.moc, args.core, args.frames))
    except (OSError, ValueError, AttributeError) as exc:
        sys.exit(f"Sweep failed: {exc}")
