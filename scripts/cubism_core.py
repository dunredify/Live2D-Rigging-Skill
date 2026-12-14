"""Validate a local MOC3 and optionally export the resulting native mesh data.

    python -B cubism_core.py model.moc3 --core PATH_TO_CORE ParamAngleX=12 -o frame.json

Use a trusted, matching native Cubism Core library with the Core 5 API.
The script does not launch a host, open devices, render textures or run physics.
Geometry stays in native model units (+Y up) with interleaved XY/UV and original
drawable order. Sort by renderOrder for drawing. Masks use the original indices.
"""
import argparse
import ctypes as ct
import hashlib
import json
import math
from pathlib import Path
import sys


P, Void, I, U, F, S = ct.POINTER, ct.c_void_p, ct.c_int32, ct.c_uint32, ct.c_float, ct.c_char_p
Log = ct.CFUNCTYPE(None, S)


def log(message):
    print(message, file=sys.stderr, flush=True)


@Log
def on_message(raw):
    log("[Cubism] " + (raw or b"").decode("utf-8", "replace").rstrip())


def aligned(size, alignment):
    raw = ct.create_string_buffer(size + alignment - 1)
    return raw, (ct.addressof(raw) + alignment - 1) & -alignment


def check(condition, message):
    if not condition:
        raise ValueError(message)


def write_json(path, data):
    raw = json.dumps(data, allow_nan=False, separators=(",", ":"))
    if path == "-":
        print(raw)
    else:
        with Path(path).open("x", encoding="utf8") as f:
            f.write(raw + "\n")


class Model:
    """Read a model into private aligned memory. Every frame resets absent parameters."""

    def bind(self, name, result, *args):
        f = getattr(self.dll, "csm" + name)
        f.restype, f.argtypes = result, args
        return f

    def __init__(self, path, core):
        path, core = Path(path), Path(core).resolve(strict=True)
        check(core.is_file(), "Expected a trusted native library file")
        check(path.is_file() and 64 <= path.stat().st_size <= 0xFFFFFFFF, "Invalid MOC3 file size")
        self.dll = ct.CDLL(str(core))
        self.bind("SetLogFunction", None, Log)(on_message)
        version = self.bind("GetVersion", U)()
        self.core = f"{version >> 24}.{version >> 16 & 255}.{version & 65535}"
        self.latest = self.bind("GetLatestMocVersion", U)()
        data = Path(path).read_bytes()
        self.sha256 = hashlib.sha256(data).hexdigest()
        size = len(data)
        check(size >= 64 and size <= 0xFFFFFFFF and data[:4] == b"MOC3", "Invalid MOC3 header")
        log(f"Cubism Core {self.core}, latest moc {self.latest}, input {size} bytes")
        self.moc_storage, buf = aligned(size, 64)
        ct.memmove(buf, data, size)
        consistent = self.bind("HasMocConsistency", I, Void, U)(buf, size)
        check(consistent == 1, f"csmHasMocConsistency: {consistent} (failed)")
        self.version = self.bind("GetMocVersion", U, Void, U)(buf, size)
        log(f"csmHasMocConsistency: {consistent}, moc version {self.version}")
        check(0 < self.version <= self.latest, "Unsupported MOC3 version")
        moc = self.bind("ReviveMocInPlace", Void, Void, U)(buf, size)
        check(moc, "csmReviveMocInPlace returned NULL")
        required = self.bind("GetSizeofModel", U, Void)(moc)
        check(required > 0, "Invalid model size")
        log(f"csmReviveMocInPlace: OK, model size {required} bytes")
        self.model_storage, mem = aligned(required, 16)
        self.model = self.bind("InitializeModelInPlace", Void, Void, Void, U)(moc, mem, required)
        check(self.model, "csmInitializeModelInPlace returned NULL")
        log("csmInitializeModelInPlace: OK")
        size_px, origin, ppu = (F * 2)(), (F * 2)(), F()
        self.bind("ReadCanvasInfo", None, Void, P(F), P(F), P(F))(
            self.model, size_px, origin, ct.byref(ppu))
        self.canvas = dict(size=list(size_px), origin=list(origin), pixelsPerUnit=ppu.value)
        check(all(map(math.isfinite, [*size_px, *origin, ppu.value])) and min(*size_px, ppu.value) > 0,
              f"Invalid canvas {self.canvas}")
        self.ids = self.names("Parameter")
        self.parts = self.names("Part")
        self.meshes = self.names("Drawable")
        self.values = self.array("ParameterValues", F)
        self.parameters = self.read_parameters()

    def array(self, key, dtype=I):
        return self.bind("Get" + key, P(dtype), Void)(self.model)

    def names(self, kind):
        count = self.bind("Get" + kind + "Count", I, Void)(self.model)
        check(count >= 0, f"Invalid {kind} count")
        ids = self.array(kind + "Ids", S)
        names = [(name or b"").decode("utf-8") for name in ids[:count]] if count else []
        check(all(names), f"Empty {kind} ID")
        check(len(set(names)) == len(names), f"Duplicate {kind} IDs")
        return names

    def read_parameters(self):
        lo = self.array("ParameterMinimumValues", F)
        hi = self.array("ParameterMaximumValues", F)
        defaults = self.array("ParameterDefaultValues", F)
        types = self.array("ParameterTypes")
        counts = self.array("ParameterKeyCounts")
        keys = self.array("ParameterKeyValues", P(F))
        params = []
        for i, name in enumerate(self.ids):
            check(math.isfinite(lo[i]) and math.isfinite(hi[i]) and lo[i] <= defaults[i] <= hi[i],
                  f"{name}: invalid range or default")
            check(counts[i] >= 0, f"{name}: negative key count")
            samples = keys[i][:counts[i]] if counts[i] else []
            check(all(map(math.isfinite, samples)), f"{name}: non-finite key")
            params.append(dict(id=name, min=lo[i], max=hi[i], default=defaults[i],
                               type=types[i], keys=samples))
        return params

    def update(self, values):
        missing = set(values) - set(self.ids)
        check(not missing, f"Unknown parameters: {sorted(missing)}")
        for i, p in enumerate(self.parameters):
            value = F(values.get(p["id"], p["default"])).value
            check(math.isfinite(value) and p["min"] <= value <= p["max"],
                  f"{p['id']}={value} outside [{p['min']},{p['max']}]")
            self.values[i] = value
        self.bind("ResetDrawableDynamicFlags", None, Void)(self.model)
        self.bind("UpdateModel", None, Void)(self.model)

    def frame(self, values):
        self.update(values)
        parents = self.array("PartParentPartIndices")
        alpha = self.array("PartOpacities", F)
        parts = [dict(id=name, parent=parents[i], opacity=alpha[i])
                 for i, name in enumerate(self.parts)]
        for i, item in enumerate(parts):
            check(-1 <= item["parent"] < len(parts) and item["parent"] != i and
                  math.isfinite(item["opacity"]), f"{item['id']}: invalid part parent or opacity")
        params = [dict(p, value=self.values[i]) for i, p in enumerate(self.parameters)]
        return dict(coreVersion=self.core, mocVersion=self.version, mocSha256=self.sha256, canvas=self.canvas,
                    parameters=params, parts=parts, drawables=self.drawables())

    def drawables(self):
        def get(key, dtype=I):
            return self.array("Drawable" + key, dtype)

        tex, order, draw = get("TextureIndices"), get("RenderOrders"), get("DrawOrders")
        flags, dynamic = get("ConstantFlags", ct.c_ubyte), get("DynamicFlags", ct.c_ubyte)
        parent, alpha = get("ParentPartIndices"), get("Opacities", F)
        vc, ic, mc = get("VertexCounts"), get("IndexCounts"), get("MaskCounts")
        xy, uv = get("VertexPositions", P(F)), get("VertexUvs", P(F))
        idx, masks = get("Indices", P(ct.c_uint16)), get("Masks", P(I))
        mul, screen = get("MultiplyColors", F * 4), get("ScreenColors", F * 4)
        n = len(self.meshes)
        check(n > 0, "No drawables in the model")
        # A renderer with offscreen groups may interleave other render objects.
        check(len(set(order[:n])) == n and min(order[:n]) >= 0, "Invalid drawable render order")
        result = []
        for i, name in enumerate(self.meshes):
            check(min(vc[i], ic[i], mc[i]) >= 0, f"{name}: invalid geometry counts")
            positions = xy[i][:2 * vc[i]] if vc[i] else []
            uvs = uv[i][:2 * vc[i]] if vc[i] else []
            triangles = idx[i][:ic[i]] if ic[i] else []
            clips = masks[i][:mc[i]] if mc[i] else []
            check(all(map(math.isfinite, positions)) and all(map(math.isfinite, uvs)),
                  f"{name}: non-finite position or UV")
            check(ic[i] % 3 == 0 and max(triangles, default=-1) < vc[i],
                  f"{name}: invalid triangle index")
            check(all(0 <= j < n and j != i for j in clips), f"{name}: invalid mask {clips}")
            check(-1 <= parent[i] < len(self.parts), f"{name}: invalid part {parent[i]}")
            check(tex[i] >= 0 and math.isfinite(alpha[i]), f"{name}: invalid texture or opacity")
            check(all(map(math.isfinite, [*mul[i], *screen[i]])), f"{name}: non-finite color")
            result.append(dict(id=name, texture=tex[i], drawOrder=draw[i], renderOrder=order[i],
                               opacity=alpha[i], flags=flags[i], visible=bool(dynamic[i] & 1),
                               parent=parent[i], masks=clips, positions=positions, uv=uvs,
                               indices=triangles, multiplyColor=list(mul[i]), screenColor=list(screen[i])))
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("moc", type=Path)
    parser.add_argument("parameters", nargs="*", metavar="PARAM=VALUE")
    parser.add_argument("--core", type=Path, required=True, help="trusted native Cubism Core library file")
    parser.add_argument("-o", "--out", help="write geometry JSON to a new file or - for stdout")
    args = parser.parse_intermixed_args()
    values = {}
    for pair in args.parameters:
        key, sep, value = pair.partition("=")
        if not key or not sep:
            parser.error(f"Expected PARAM=VALUE, got {pair}")
        if key in values:
            parser.error(f"Duplicate parameter {key}")
        values[key] = float(value)
    model = Model(args.moc, args.core)
    frame = model.frame(values)
    drawables = frame["drawables"]
    log(f"csmUpdateModel: OK, canvas {model.canvas}")
    log(f"{len(model.ids)} parameters, {len(model.parts)} parts, {len(drawables)} drawables, "
        f"{sum(d['visible'] for d in drawables)} visible, "
        f"{sum(bool(d['masks']) for d in drawables)} masked, "
        f"{sum(len(d['positions']) for d in drawables)//2} vertices, "
        f"{sum(len(d['indices']) for d in drawables)//3} triangles")
    if args.out:
        write_json(args.out, frame)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, AttributeError) as exc:
        sys.exit(f"Validation failed: {exc}")
