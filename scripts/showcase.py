"""Offline cover compositor and keyframed MP4. See references/showcase.md.
Input is a local, unpacked model folder and an explicit trusted Core library.
"""
import argparse
import ctypes as ct
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from cubism_core import F, P, Model, check
from check_vts import inspect, read, digest


def sequence(plan, default, poses):
    if poses:
        frames = json.loads(poses.read_text(encoding="utf-8-sig"))
        check(isinstance(frames, list) and frames, "Expected a list of parameter dictionaries")
        return frames
    keys = plan.get("keys", [[0, {}]])
    check(keys and keys[0][0] == 0, "Start the timeline on frame 0")
    frames = []
    for i, (end, right) in enumerate(keys):
        check(type(end) is int and isinstance(right, dict), "Bad keyframe")
        if i:
            start, left = keys[i-1]
            check(start < end, "Use increasing keyframe numbers")
            for j in range(start + 1, end):
                t = (j-start)/(end-start)
                t = t*t*(3-2*t)
                frames.append({k: left.get(k, default[k])*(1-t) + right.get(k, default[k])*t
                               for k in left.keys() | right.keys()})
        frames.append(right)
    return frames


def sample(model, poses, pipe):
    """Send dynamic channels in native drawable order, preserving mask indices."""
    n = len(model.meshes)
    check(sys.byteorder == "little" and ct.sizeof(F) == 4, "Expected little-endian float32")
    positions = model.array("DrawableVertexPositions", P(F))
    sizes = [k*8 for k in model.array("DrawableVertexCounts")[:n]]
    stream = [(model.array("DrawableOpacities", F), n*4),
              (model.array("DrawableRenderOrders"), n*4),
              (model.array("DrawableDynamicFlags", ct.c_ubyte), n),
              (model.array("DrawableMultiplyColors", F*4), 16*n),
              (model.array("DrawableScreenColors", F*4), 16*n)]
    for i, pose in enumerate(poses):
        try:
            model.update(pose)
        except (TypeError, ValueError) as e:
            raise ValueError(f"Frame {i}: {e}") from e
        pipe.write(b"".join(ct.string_at(ptr, size) for ptr, size in stream))
        for j, size in enumerate(sizes):
            pipe.write(ct.string_at(positions[j], size))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--core", required=True, type=Path)
    p.add_argument("--plan", required=True, type=Path)
    p.add_argument("--out", required=True, type=Path, help="New directory outside the model")
    p.add_argument("--poses", type=Path, help="Raw per-frame native parameters instead of plan.keys")
    p.add_argument("--formats", choices=["16:9","4:3","3:4"], nargs="+", help="Cover aspect ratios")
    p.add_argument("--frame", type=int, help="Cover frame index, starting at 0")
    p.add_argument("--video", action="store_true", help="Encode an MP4. Add --formats for covers too")
    p.add_argument("--audio", type=Path, help="Copy a matching AAC stream from a local MP4 or M4A")
    a = p.parse_args()
    root, out = a.folder.resolve(strict=True), a.out.resolve()
    check(not out.exists() and not out.is_relative_to(root), "Choose a new folder outside the model")
    check(not a.core.resolve(strict=True).is_relative_to(root), "Use a trusted Core outside the model")
    plan = read(a.plan)
    check(isinstance(plan["title"], str) and plan["title"].strip(), "Specify a title")
    fps = plan.get("fps", 30)
    check(type(fps) is int and 1 <= fps <= 120, "Expected integer fps in 1..120")
    covers = list(dict.fromkeys(a.formats or ([] if a.video else ["16:9","4:3","3:4"])))
    report, files, _ = inspect(root)
    manifest = files[report["model"]]
    refs = read(manifest)["FileReferences"]
    model = Model(root/refs["Moc"], a.core)
    check(model.sha256 == report["mocSha256"], "Model changed since inspection")
    base = model.frame({})
    poses = sequence(plan, {v["id"]: v["default"] for v in model.parameters}, a.poses)
    cover = a.frame if a.frame is not None else plan.get("frame", 0)
    if covers:
        check(type(cover) is int and 0 <= cover < len(poses), "Invalid cover frame number")
    if a.video:
        check(len(poses) > 1, "Add motion keyframes or --poses before requesting a video")
    cfg = dict(plan=plan, fps=fps, formats=covers, frame=cover, video=a.video, count=len(poses),
               source=report["model"], mocSha256=model.sha256, coreVersion=model.core,
               hashes={k:report["sha256"][Path(k).as_posix()] for k in [manifest.name,*refs["Textures"]]})
    if a.audio:
        check(a.video and a.audio.is_file() and a.audio.suffix.lower() in (".mp4",".m4a"),
              "Use a local MP4/M4A file with --video")
        audio = json.loads(subprocess.check_output(["ffprobe","-v","error","-of","json",
            "-select_streams","a:0","-show_entries","stream=codec_name,duration,start_time",
            str(a.audio.resolve())]))["streams"]
        check(audio and audio[0]["codec_name"]=="aac" and abs(float(audio[0]["duration"])-len(poses)/fps)<.001
              and abs(float(audio[0]["start_time"]))<.001, "Need aligned, equal-duration AAC")
        with a.audio.open("rb") as f:
            cfg["audioSourceSha256"] = digest(f)
    if a.poses:
        with a.poses.open("rb") as f:
            cfg["posesSha256"] = digest(f)
    out.mkdir(parents=True)
    with TemporaryDirectory(dir=out) as tmp:
        header = Path(tmp)/"header.json"
        header.write_text(json.dumps(dict(**cfg, base=base, model=str(manifest),
            audio=str(a.audio.resolve()) if a.audio else None), allow_nan=False), encoding="utf8")
        command = ["node", str(Path(__file__).with_suffix(".mjs")), str(header), str(out)]
        with subprocess.Popen(command, stdin=subprocess.PIPE) as proc:
            sample(model, poses if a.video else [poses[cover]], proc.stdin)
        check(proc.returncode == 0, "Rendering failed. Discard incomplete results")
        if a.video:
            info = json.loads(subprocess.check_output(["ffprobe","-v","error","-of","json",
                "-show_entries","stream=codec_type,nb_frames,width,height,avg_frame_rate,duration",
                str(out/"showcase.mp4")]))["streams"]
            check(len(info)==(2 if a.audio else 1) and info[0]["codec_type"]=="video" and
                  int(info[0]["nb_frames"]) == len(poses) and info[0]["avg_frame_rate"]==f"{fps}/1" and
                  abs(float(info[0]["duration"])-len(poses)/fps)<.001, "Unexpected video timing")
            if a.audio:
                check(info[1]["codec_type"]=="audio" and
                      abs(float(info[1]["duration"])-len(poses)/fps)<.001, "Unexpected audio timing")
                def audio_hash(path):
                    return subprocess.check_output(["ffmpeg","-nostdin","-v","error","-i",str(path.resolve()),
                        "-map","0:a:0","-c:a","copy","-f","hash","-hash","sha256","-"],text=True).strip()
                cfg["aacDigest"] = audio_hash(a.audio)
                check(cfg["aacDigest"] == audio_hash(out/"showcase.mp4"), "AAC stream changed")
            cfg["streams"] = info
    cfg["outputs"] = {}
    for item in sorted(out.iterdir()):
        with item.open("rb") as f:
            cfg["outputs"][item.name] = digest(f)
    with (out/"showcase.json").open("x", encoding="utf8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2, allow_nan=False)
    print("Wrote offline showcase to", out)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError, OverflowError, subprocess.SubprocessError) as exc:
        sys.exit(f"Showcase failed: {exc}")
