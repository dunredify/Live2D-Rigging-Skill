"""Create a character project or export test poses.
Python 3.10+. Only explicitly selected files are copied. No model or art generation.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import sys

ASSETS = Path(__file__).resolve().parents[1] / "assets"
AXES = ("ParamAngleX", "ParamAngleY", "ParamAngleZ", "ParamBodyAngleX", "ParamBodyAngleZ")
ZERO = [0, 0]
STUDY = [(-15, 15), (-9, 8), (-8, 8), (-10, 10), (-4, 4)]
EXTENDED = [(-24, 24), (-14, 12), (-12, 12), (-16, 16), (-5, 5)]
SCOPES = {"head": "头像", "bust": "半身", "full": "全身"}
TARGETS = {"web": "独立互动网页", "psd": "分层原画交接", "cubism": "Cubism 原生工作流",
           "vts": "VTube Studio 运行包"}
RESERVED = {"aux", "nul", "prn", "con", *(f"{d}{i}" for d in ("com", "lpt") for i in range(1, 10))}


def sha(file: Path) -> str:
    h = hashlib.sha256()
    with file.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def write_json(file: Path, obj) -> None:
    with file.open("x", encoding="utf-8", newline="\n") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.write("\n")


def fresh(path: Path) -> Path:
    if ".." in path.parts or path.is_symlink():
        raise ValueError("请使用独立新目录，路径不能含上级跳转或链接")
    path = path.resolve()
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        raise ValueError(f"目标不为空，拒绝覆盖 {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def init(a) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", a.id) or a.id in RESERVED or len(a.id) > 56:
        raise ValueError("角色 ID 应以小写字母开头，使用小写字母、数字和单连字符，长度不超过 56，避开系统保留名")
    name = (a.name or a.id).strip()
    if not name or any(ord(c) < 32 for c in name):
        raise ValueError("请使用单行非空角色名")
    refs = []
    for p in a.ref:
        p = p.resolve(strict=True)
        if not p.is_file() or not p.stat().st_size:
            raise ValueError(f"参考必须是非空文件 {p}")
        if p not in refs:
            refs.append(p)
    template = (ASSETS / "brief.md").read_text(encoding="utf-8")
    dst = fresh(a.directory)
    for folder in ("source", "art", "layers", "rig", "qa", "dist", "reference"):
        (dst / folder).mkdir()
    sources = []
    for i, ref in enumerate(refs, 1):
        p = dst / "source" / f"{i:02d}-{ref.name}"
        with ref.open("rb") as src, p.open("xb") as out:
            shutil.copyfileobj(src, out)
        sources.append({"file": p.relative_to(dst).as_posix(), "sha256": sha(p), "use": ""})
    write_json(dst / "project.json", {"id": a.id, "name": name, "scope": a.scope, "target": a.target,
                                      "sources": sources, "approvedArt": {}, "stage": "intake",
                                      "baseline": {"version": None, "retain": [], "removed": [],
                                                   "rejectedTrials": [], "evidence": []}})
    with (dst / "brief.md").open("x", encoding="utf-8") as f:
        f.write(template.replace("# 新角色制作单", f"# {name} · {SCOPES[a.scope]} · {TARGETS[a.target]}", 1))
    profiles = {}
    for key, ranges in (("daily", STUDY), ("extended", EXTENDED)):
        profiles[key] = {k: (ZERO if a.scope == "head" and "Body" in k else v)
                         for k, v in zip(AXES, ranges)}
    write_json(dst / "motion.json", {
        "status": "proposed", "units": "degrees", "defaultProfile": "daily",
        "notes": "初次试转用，未经验收。正值依次为屏幕右转、抬头、顺时针歪头、胸向右转、胸顺时针倾斜。头胸朝向独立。",
        "profiles": profiles, "states": ["default"], "defaultState": "default",
        "gaze": {"axis": "ParamEyeBallX", "units": "normalized", "daily": [-.5, .5], "extended": [-.7, .7]},
        "testedProfiles": [], "approvedProfiles": [], "evidence": []})
    points = ["headPivot", "neckPivot", "chin", "nose", "mouthCenter", "mouthLeft", "mouthRight", "hairline"]
    points += [k+s for s in ("L", "R") for k in ("eyeCenter", "eyeInner", "eyeOuter", "ear", "temple", "cheek", "jaw")]
    if a.scope != "head":
        points += ["shoulderL", "shoulderR", "chestPivot", "neckBaseL", "neckBaseR"]
    if a.scope == "full":
        points += ["hipPivot", "kneeL", "kneeR", "soleL", "soleR"]
    write_json(dst / "landmarks.json", {
        "master": None, "size": [None, None], "space": "正面母稿原像素。左上为原点，L/R 按观众看到的左右，x 向右，y 向下。",
        "points": dict.fromkeys(points), "curves": {}, "transforms": {}, "contactPairs": []})
    with (dst / "parts.csv").open("x", encoding="utf-8-sig", newline="") as f:
        csv.writer(f).writerow(["id", "group", "z", "state", "role", "source", "pivot", "mask", "occluder",
                                "driver", "exposedBy", "redraw", "test", "status"])
    print(f"已创建 {dst}，共 {len(refs)} 个参考文件。角度是试转起点，标点和拆件表待按新原画填写。")


def limits(profile: dict) -> list:
    if not isinstance(profile, dict) or set(profile) != set(AXES):
        raise ValueError("每个档位必须恰好包含 " + ", ".join(AXES))
    result = []
    for k in AXES:
        v = profile[k]
        if not (isinstance(v, list) and len(v) == 2 and all(type(n) in (int, float) and math.isfinite(n) for n in v)
                and v[0] <= 0 <= v[1]):
            raise ValueError(f"{k} 必须是包含零的有限区间 [最小, 最大]，固定轴用 [0, 0]")
        result.append(v)
    return result


def finite_gaze(v):
    return type(v) in (int, float) and math.isfinite(v) and -1 <= v <= 1


def poses(a) -> None:
    plan = json.loads(a.motion.read_text(encoding="utf-8-sig"))
    if not isinstance(plan, dict) or not isinstance(plan.get("profiles"), dict):
        raise ValueError("请传入本工具生成的 motion.json")
    key = a.profile or plan.get("defaultProfile")
    if not isinstance(key, str) or key not in plan["profiles"]:
        raise ValueError("未找到这个角度档位")
    yaw, pitch, roll, chest, lean = limits(plan["profiles"][key])
    if a.follow:
        gaze = plan.get("gaze", {})
        g = gaze.get(key, [-.5, .5]) if isinstance(gaze, dict) else None
        if (not isinstance(g, list) or len(g) != 2 or not all(finite_gaze(x) for x in g)
                or not g[0] <= 0 <= g[1] or gaze.get("axis", "ParamEyeBallX") != "ParamEyeBallX"):
            raise ValueError("gaze 中水平视线需要处于 -1 和 1 之间且包含 0")
        frames = []

        def frame(i, eye, head, torso):
            values = (yaw[i]*head, 0, 0, chest[i]*torso, 0, g[i]*eye)
            frames.append({k: round(v, 6) or 0 for k, v in zip((*AXES, "ParamEyeBallX"), values)})

        frame(0, 0, 0, 0)
        for i in (0, 1):
            frame(i, .5, 0, 0)
            frame(i, 1, .5, 0)
            frame(i, 1, 1, .5)
            for n in range(a.steps, -1, -1):
                t = n / a.steps
                frame(i, t, t, t)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        write_json(a.out, frames)
        print(f"{key} · {len(frames)} 个视线、转头、转肩联动关键姿势 → {a.out}。按顺序插值并检查回中。")
        return
    out = []
    seen = set()

    def add(x=0, y=0, z=0, b=0, l=0, **extra):
        p = {**dict(zip(AXES, (x, y, z, b, l))), **extra}
        marker = tuple(sorted(p.items()))
        if marker not in seen:
            seen.add(marker)
            out.append(p)

    add()
    for y in (0, *pitch):
        for x in (0, *yaw):
            add(x, y)
    for i in (0, 1):
        add(z=roll[i])
        add(b=chest[i])
        add(l=lean[i])
        add(yaw[i], b=chest[i])
        add(yaw[i], b=chest[1-i])
        for y in pitch:
            for k in (0, 1):
                add(yaw[i], y, roll[k], chest[1-i], lean[k])
                add(yaw[i], y, roll[k], chest[i], lean[1-k])
        for n in range(1, a.steps):
            t = n / a.steps
            x = round(yaw[i] * t, 6)
            b = round(chest[i] * t, 6)
            add(x)
            add(y=round(pitch[i] * t, 6))
            add(b=b)
            add(x, b=b)
            add(x, b=round(chest[1-i] * t, 6))
    if not a.geometry_only:
        for x in (0, *yaw):
            for e in (0, .08, .16, .25, .35, .5, .75, 1):
                add(x, ParamEyeLOpen=e, ParamEyeROpen=e)
            for side in (0, 1):
                add(x, ParamEyeLOpen=side, ParamEyeROpen=1-side)
            for g in (-1, 1):
                add(x, ParamEyeBallX=g)
                add(x, ParamEyeBallY=g)
            for o, f in ((0, 0), (.35, -.6), (1, 0), (0, 1), (.2, 1), (.55, .8), (1, 1)):
                add(x, ParamMouthOpenY=o, ParamMouthForm=f)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    write_json(a.out, out)
    print(f"{key} · {len(out)} 组静态参数 → {a.out}。每个部件状态单独渲染，另做连续运动检查。")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    sub = cli.add_subparsers(dest="cmd", required=True)
    new = sub.add_parser("init", help="新建独立项目，保留原参考图")
    new.add_argument("directory", type=Path)
    new.add_argument("--id", required=True)
    new.add_argument("--name")
    new.add_argument("--scope", choices=SCOPES, default="full")
    new.add_argument("--target", choices=TARGETS, default="web")
    new.add_argument("--ref", action="append", default=[], type=Path)
    new.set_defaults(run=init)
    pose = sub.add_parser("poses", help="按当前角度计划输出测试参数数组")
    pose.add_argument("motion", type=Path)
    pose.add_argument("--profile")
    pose.add_argument("--steps", type=int, default=4, help="从中立位到每边极值的分段数，1–100")
    pose.add_argument("--out", required=True, type=Path)
    mode = pose.add_mutually_exclusive_group()
    mode.add_argument("--geometry-only", action="store_true", help="静态角度组合，不含眼口测试")
    mode.add_argument("--follow", action="store_true", help="单独输出视线先行、头肩跟进及回中的关键姿势序列")
    pose.set_defaults(run=poses)
    a = cli.parse_args()
    if a.cmd == "poses" and not 1 <= a.steps <= 100:
        cli.error("--steps 需要在 1 到 100 之间")
    try:
        a.run(a)
    except (ValueError, OSError, OverflowError) as e:
        cli.exit(2, f"失败 · {e}\n")


if __name__ == "__main__":
    main()
