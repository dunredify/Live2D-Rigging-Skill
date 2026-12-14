"""Read-only image checks shared by the two verification commands."""
from __future__ import annotations
from pathlib import Path, PureWindowsPath
import json
import math
import sys

try:
    from PIL import Image
except ImportError:
    sys.exit("该检查需要 Pillow。请在含 Pillow 的 Python 环境中执行。")


def finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def positive_int(v):
    return type(v) is int and v > 0


def point(v):
    return isinstance(v, list) and len(v) == 2 and all(finite(x) for x in v)


def read_obj(file):
    obj = json.loads(file.read_text(encoding="utf-8-sig"))
    if not isinstance(obj, dict):
        raise ValueError(f"{file.name} 需要 JSON 对象")
    return obj


def local(root, name):
    if not isinstance(name, str) or not name or "\\" in name or ":" in name or PureWindowsPath(name).drive:
        raise ValueError(f"无效的相对文件路径 {name!r}")
    p = Path(name)
    root = root.resolve()
    path = (root / p).resolve()
    if p.is_absolute() or ".." in p.parts or not path.is_relative_to(root):
        raise ValueError(f"文件超出资源目录 {name}")
    if not path.is_file():
        raise ValueError(f"找不到文件 {name}")
    return path


def alpha(file, *, allow_empty=False):
    with Image.open(file) as im:
        if im.format != "PNG" or getattr(im, "n_frames", 1) != 1:
            raise ValueError("需要单帧 PNG")
        if "A" not in im.getbands() and "transparency" not in im.info:
            raise ValueError("没有透明通道")
        a = im.getchannel("A") if "A" in im.getbands() else im.convert("RGBA").getchannel("A")
        if not allow_empty and a.getbbox() is None:
            raise ValueError("全透明空层")
        return a


def report(data, fname):
    data["passed"] = not data["errors"]
    output = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    if fname:
        with fname.open("x", encoding="utf-8", newline="\n") as f:
            f.write(output + "\n")
        print("PASS" if data["passed"] else "FAIL", fname)
        for e in data["errors"][:8]:
            print(e, file=sys.stderr)
    else:
        print(output)
    return int(not data["passed"])


READ_ERRORS = (ValueError, OSError, OverflowError, Image.DecompressionBombError, SyntaxError)
