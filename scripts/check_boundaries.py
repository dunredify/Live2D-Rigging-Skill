"""Scan directional clearances and overlaps on Core-evaluated ArtMeshes."""
import argparse
import sys
import subprocess
import tempfile
import math
from pathlib import Path

from cubism_core import Model, check, write_json
from inspect_common import local, read_obj, finite, alpha, READ_ERRORS

try:
    import numpy as np
except ImportError:
    sys.exit("该检查需要 NumPy 与 Pillow。请选择已有这些依赖的 Python 环境。")


def region(box):
    check(isinstance(box, list) and len(box) == 4 and all(map(finite, box))
          and min(box[2:]) > 0, "Expected [left,top,width,height]")
    return box


def raster(d, tex, canvas, box, scale, uv_box):
    """Sample the actual triangles. UV clips select a material region before projection."""
    left, top, w, h = box
    height, width = tex.shape
    out = np.zeros((h*scale, w*scale), np.float32)
    xy = (np.array(d['positions']).reshape(-1, 2) *
          [canvas['pixelsPerUnit'], -canvas['pixelsPerUnit']] + canvas['origin'] - [left, top])*scale-.5
    uv = np.array(d['uv']).reshape(-1, 2)*[width, -height]+[0, height]
    tri = np.array(d['indices'], dtype=int).reshape(-1, 3)
    if not len(tri):
        return out
    lo = np.maximum(0, np.ceil(xy[tri].min(axis=1)))
    hi = np.minimum([w*scale, h*scale], np.floor(xy[tri].max(axis=1))+1)
    for k in np.flatnonzero((hi > lo).all(axis=1)):
        i, j, l = tri[k]
        x0, y0 = lo[k].astype(int)
        x1, y1 = hi[k].astype(int)
        x = np.arange(x0, x1)[None, :]-xy[i, 0]
        y = np.arange(y0, y1)[:, None]-xy[i, 1]
        ax, ay = xy[j]-xy[i]
        bx, by = xy[l]-xy[i]
        det = ax*by-ay*bx
        if abs(det) < 1e-10:
            continue
        s, t = (x*by-y*bx)/det, (y*ax-x*ay)/det
        row, col = np.nonzero((s >= -1e-6) & (t >= -1e-6) & (s+t <= 1.000001))
        if len(row) == 0:
            continue
        u, v = (uv[i, :, None]+(uv[j]-uv[i])[:, None]*s[row, col]
                +(uv[l]-uv[i])[:, None]*t[row, col])
        if uv_box is not None:
            a, b, cw, ch = uv_box
            use = (u >= a) & (u < a+cw) & (v >= b) & (v < b+ch)
            u, v, row, col = u[use], v[use], row[use], col[use]
        u = np.clip(u-.5, 0, width-1)
        v = np.clip(v-.5, 0, height-1)
        f, g = u.astype(int), v.astype(int)
        f1, g1 = np.minimum(f+1, width-1), np.minimum(g+1, height-1)
        fu, gv = u-f, v-g
        value = ((tex[g, f]*(1-fu)+tex[g, f1]*fu)*(1-gv)
                 +(tex[g1, f]*(1-fu)+tex[g1, f1]*fu)*gv)
        out[row+y0, col+x0] = value
    return out


def evaluate(frame, textures, rule, box, scale, cached):
    ds = frame['drawables']
    meshes = {d['id']: d for d in ds}

    def layer(d, uv=None, mask=False):
        check(not (mask and d['masks']), 'Nested masks need a host renderer')
        if uv is not None:
            uv = tuple(region(uv))
            x, y, w, h = uv
            th, tw = textures[d['texture']].shape
            check(min(x, y) >= 0 and x+w <= tw and y+h <= th, 'UV box exceeds texture')
        key = d['id'], uv, mask
        if key not in cached:
            check(d['flags'] & 3 == 0, f"Unsupported blend on {d['id']}")
            surface = raster(d, textures[d['texture']], frame['canvas'], box, scale, uv)
            if not mask:
                if d['masks']:
                    clip = np.maximum.reduce([layer(ds[i], mask=True) for i in d['masks']])
                    surface *= (1-clip if d['flags'] & 8 else clip)
                surface *= d['opacity'] if d['visible'] else 0
            cached[key] = surface
        return cached[key]

    axis = rule['axis']
    check(axis in ('x', 'y', '-x', '-y'), 'Expected x, y, -x or -y')
    def sample(k):
        mesh = meshes[rule[k]]
        threshold = rule.get(k+'Alpha', .5)
        check(finite(threshold) and 0 < threshold <= 1, 'Alpha must be in (0,1]')
        a = layer(mesh, rule.get(k+'UV')) >= threshold
        if axis.endswith('y'):
            a = a.T
        return a[:, ::-1] if axis.startswith('-') else a

    a, b = sample('a'), sample('b')
    check(rule['a'] != rule['b'] and rule['kind'] in ('clearance', 'join', 'cover'),
          'Use two distinct drawables and clearance, join or cover')
    width = a.shape[1]
    # Sample in rows after an optional transpose and reversal. minSpanPx guards
    # against a missing mesh being mistaken for widely separated surfaces.
    rows = np.flatnonzero(a.any(axis=1))
    end = width-1-a[rows, ::-1].argmax(axis=1)
    errors = []
    if rule['kind'] == 'cover':
        # The final material pixel of A must lie in a solid run of B.
        if meshes[rule['a']]['renderOrder'] >= meshes[rule['b']]['renderOrder']:
            errors.append('cover layer behind base')
        run = b[rows, :]
        outside = ~run
        outside[:, [0, -1]] = True
        dist = np.abs(np.arange(width)-end[:, None])
        margin = np.min(np.where(outside, dist, width), axis=1)-1
        if np.any((end == width-1) | (end == 0)):
            errors.append('base edge clipped')
        score = margin/scale
    else:
        # Shared scanlines only. Do not treat a clipped edge as a measured one.
        keep = b[rows, :].any(axis=1)
        rows, end = rows[keep], end[keep]
        start = b[rows, :].argmax(axis=1)
        if np.any((end == width-1) | (start == 0)):
            errors.append('facing edge clipped')
        score = (start-end-1)/scale
        if rule['kind'] == 'join':
            score = -score
    required = rule['minPx']
    span = rule['minSpanPx']
    check(finite(required) and required >= 0 and finite(span) and span > 0,
          'minPx must be nonnegative and minSpanPx positive')
    if len(rows) < span*scale:
        errors.append('insufficient scanlines')
    pos, value = None, None
    if len(rows):
        i = int(score.argmin())
        value = float(score[i])
        x, y = int(end[i]), int(rows[i])
        if axis.startswith('-'):
            x = width-1-x
        if axis.endswith('y'):
            x, y = y, x
        pos = [box[0]+(x+.5)/scale, box[1]+(y+.5)/scale]
        if value < required:
            errors.append('margin below threshold')
    return dict(measuredPx=value, spanPx=len(rows)/scale, location=pos,
                shortLines=int(np.count_nonzero(score < required)), errors=errors)


def scan(manifest, core, spec):
    refs = read_obj(manifest)['FileReferences']
    model = Model(local(manifest.parent, refs['Moc']), core)
    textures = []
    for path in refs['Textures']:
        tex = alpha(local(manifest.parent, path))
        textures.append(np.array(tex, np.float32)/255.)
    stats = []
    for i, pose in enumerate(spec['poses']):
        check(isinstance(pose, dict) and all(finite(v) for v in pose.values()), f'Invalid pose {i}')
        frame = model.frame(pose)
        cache = {}
        stats.append([evaluate(frame, textures, rule, spec['box'], spec['scale'], cache)
                      for rule in spec['rules']])
    checks = []
    for rule, series in zip(spec['rules'], zip(*stats)):
        def rank(idx):
            rec = series[idx]
            return (not rec['errors'], rec['measuredPx'] if rec['measuredPx'] is not None else -math.inf)
        worst = min(range(len(series)), key=rank)
        checks.append(dict(rule=rule, worst=worst, failures=[i for i, r in enumerate(series) if r['errors']],
                           frames=list(series)))
    return model, dict(mocSha256=model.sha256, core=model.core, canvas=model.canvas,
                       passed=all(not r['failures'] for r in checks), checks=checks)


def evidence(a, spec, models, reports):
    from PIL import Image, ImageDraw
    script = Path(__file__).with_name('render_core.mjs')
    worst = sorted({c['worst'] for report in reports.values() for c in report['checks']})
    images = {}
    with tempfile.TemporaryDirectory(dir=a.out) as temp:
        for i in worst:
            tiles = []
            for tag, (manifest, model) in models.items():
                path = Path(temp)/f'{tag}-{i}'
                src, dst = path.with_suffix('.json'), path.with_suffix('.png')
                write_json(src, model.frame(spec['poses'][i]))
                cmd = ['node', str(script), str(manifest), str(src), str(dst), '--width', str(a.width),
                       '--box', ','.join(map(str, spec['box']))]
                if a.sharp:
                    cmd.extend(['--sharp', str(a.sharp)])
                subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL)
                with Image.open(dst) as raw:
                    tile = Image.new('RGB', (raw.width, raw.height+24), '#22414e')
                    tile.paste(raw, (0, 24), raw.getchannel('A'))
                    ImageDraw.Draw(tile).text((9, 5), f'{tag}   #{i}', fill='white')
                    tiles.append(tile)
            preview = Image.new('RGB', (len(tiles)*a.width, tiles[0].height))
            for j, tile in enumerate(tiles):
                preview.paste(tile, (j*a.width, 0))
            images[str(i)] = f'pose-{i}.png'
            with (a.out/images[str(i)]).open('xb') as stream:
                preview.save(stream, format='PNG')
    return images


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('model', type=Path, help='model3.json')
    cli.add_argument('spec', type=Path, help='JSON with box, rules and poses')
    cli.add_argument('--core', type=Path, required=True, help='Trusted Cubism Core 5 native library')
    cli.add_argument('--baseline', type=Path, help='Earlier model3.json to compare')
    cli.add_argument('--out', type=Path, required=True, help='New evidence directory')
    cli.add_argument('--pictures', action='store_true', help='Render worst poses via Node + sharp')
    cli.add_argument('--sharp', type=Path)
    cli.add_argument('--width', type=int, default=600)
    a = cli.parse_args()
    try:
        spec = read_obj(a.spec)
        check(set(spec) <= {'box','scale','poses','rules'}, 'Unexpected top-level fields')
        box = region(spec['box'])
        scale = spec.setdefault('scale', 1)
        check(all(type(v) is int for v in box) and type(scale) is int and 1 <= scale <= 4
              and box[2]*box[3]*scale**2 <= 4000000, 'Use integer box and scale 1..4, up to 4M samples')
        check(isinstance(spec['poses'], list) and spec['poses'] and isinstance(spec['rules'], list)
              and spec['rules'], 'Expected nonempty poses and rules arrays')
        fields = {'kind','axis','a','b','aUV','bUV','aAlpha','bAlpha','minPx','minSpanPx'}
        for rule in spec['rules']:
            check(isinstance(rule, dict) and set(rule) <= fields, f'Invalid or unexpected rule: {rule}')
        check(not a.pictures or 0 < a.width <= 8192, 'Invalid picture width')
        for source in (a.model, a.baseline):
            if source:
                folder = source.resolve(strict=True).parent
                check(not a.out.resolve().is_relative_to(folder), 'Keep evidence outside model folders')
                check(not a.core.resolve(strict=True).is_relative_to(folder), 'Use a trusted Core outside model folders')
        check(not a.out.exists(), 'Output directory already exists')
        a.out.mkdir(parents=True)
        models, reports = {}, {}
        for tag, path in [('before', a.baseline), ('current', a.model)]:
            if path is not None:
                m, data = scan(path.resolve(strict=True), a.core, spec)
                models[tag] = path, m
                reports[tag] = data
                if 'before' in reports:
                    check(data['canvas'] == reports['before']['canvas'], 'Mismatched canvas, compare separately')
                for c in data['checks']:
                    print(tag, c['rule']['kind'], c['rule']['a'], c['rule']['b'],
                          'worst', c['worst'], 'failures', len(c['failures']))
        result = dict(spec=spec, reports=reports, passed=reports['current']['passed'])
        if a.pictures:
            result['images'] = evidence(a, spec, models, reports)
        write_json(a.out/'report.json', result)
        return int(not result['passed'])
    except (*READ_ERRORS, KeyError, TypeError, AttributeError, IndexError, subprocess.CalledProcessError) as exc:
        cli.error(str(exc))


if __name__ == '__main__':
    sys.exit(main())
