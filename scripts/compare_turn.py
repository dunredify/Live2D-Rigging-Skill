"""Compare matching native meshes on a protected interval and measure changes outside it."""
import argparse
import ctypes as ct
import hashlib
import math
from pathlib import Path
import sys

from check_motion import load, number, np
from cubism_core import F, Model, P, check, write_json


def interval(obj, name):
    check(isinstance(obj, list) and len(obj) == 2 and all(map(number, obj))
          and obj[0] <= 0 <= obj[1], f'{name} must be [low, high] containing 0')
    return obj


def trace_range(a, axis, lo, hi, errors):
    if not a.trace:
        check(a.track is None and not a.replay, '--track and --replay require --trace')
        return None, []
    rows = load(a.trace)
    if a.track is not None:
        check(isinstance(rows, dict) and a.track in rows, 'Missing trace track')
        rows = rows[a.track]
    check(isinstance(rows, list) and rows and all(isinstance(p, dict) and number(p.get(axis))
          for p in rows), f'Expected a nonempty array with {axis} on each frame')
    values = [p[axis] for p in rows]
    low, high = min(values), max(values)
    check(0 <= a.tolerance < (hi-lo)/2, 'Invalid --tolerance in axis units')
    if abs(low-lo) > a.tolerance or abs(high-hi) > a.tolerance:
        errors.append('traceRange')
    return dict(track=a.track, frames=len(rows), measured=[low, high],
                sha256=hashlib.sha256(a.trace.read_bytes()).hexdigest(), replayed=a.replay,
                framesAtExtremes=[values.index(low), values.index(high)], tolerance=a.tolerance), rows


class Rig:
    def __init__(self, path, core, names):
        m = self.m = Model(path, core)
        missing = set(names) - set(m.meshes)
        check(not missing, f'{path.name}: missing meshes {sorted(missing)}')
        self.index = {name: m.meshes.index(name) for name in names}
        self.base = {d['id']:d for d in m.frame({})['drawables'] if d['id'] in self.index}
        self.scale = np.array([1., -1.])*m.canvas['pixelsPerUnit']
        self.alpha = m.array('DrawableOpacities', F)
        self.flags = m.array('DrawableDynamicFlags', ct.c_ubyte)
        pos = m.array('DrawableVertexPositions', P(F))
        sizes = m.array('DrawableVertexCounts')
        self.buffer = {}
        for name, i in self.index.items():
            check(sizes[i] > 0, f'Empty mesh {name}')
            self.buffer[name] = np.ctypeslib.as_array(pos[i], shape=(2*sizes[i],)).reshape(-1, 2)

    def at(self, name):
        i = self.index[name]
        xy = self.buffer[name]*self.scale + self.m.canvas['origin']
        alpha = self.alpha[i]
        check(math.isfinite(alpha) and np.isfinite(xy).all(), f'Invalid frame {name}')
        return xy, alpha, bool(self.flags[i] & 1 and alpha > 0)


def run(a):
    core = a.core.resolve(strict=True)
    for file in [a.before, a.after]:
        base = file.resolve(strict=True).parent
        check(not core.is_relative_to(base), 'Use trusted Core outside both model directories')
        check(a.out == '-' or not Path(a.out).resolve().is_relative_to(base), 'Write reports outside both models')
    c = load(a.spec)
    fields = {'axis','range','keep','meshes','contexts','step','maxDriftPx','maxAlphaDelta','minChangePx','pins'}
    check(isinstance(c, dict) and not set(c)-fields, 'Unknown spec field')
    axis, names = c.get('axis', 'ParamAngleX'), c['meshes']
    check(isinstance(axis, str) and axis and isinstance(names, list) and names
          and all(type(k) is str and k for k in names) and len(names)==len(set(names)), 'Invalid axis or meshes')
    lo, hi = interval(c['range'], 'range')
    left, right = interval(c['keep'], 'keep')
    step, px, da = c.get('step', 1), c.get('maxDriftPx', .001), c.get('maxAlphaDelta', .00001)
    check(lo <= left <= right <= hi and (lo < left or hi > right), 'keep must be a proper subset of range')
    check(all(number(x) and x>=0 for x in (step, px, da)) and step>0, 'Invalid step or tolerance')
    mins, pins = c.get('minChangePx', {}), c.get('pins', {})
    check(isinstance(mins, dict) and all(k in names and number(v) and v>0 for k,v in mins.items()),
          'minChangePx must map selected meshes to positive distances')
    poses = c.get('contexts', [{}])
    check(isinstance(poses, list) and poses and all(isinstance(p,dict) and axis not in p
          and all(map(number,p.values())) for p in poses), 'Do not supply the sweep axis in contexts')
    errors = []
    trace, recording = trace_range(a, axis, lo, hi, errors)
    old, new = [Rig(p, core, names) for p in (a.before, a.after)]
    check(old.m.canvas == new.m.canvas, 'Canvas changed. Register the two versions first.')
    for key in names:
        d, e = old.base[key], new.base[key]
        check(d['indices']==e['indices'] and d['uv']==e['uv'] and d['texture']==e['texture']
              and len(d['positions'])==len(e['positions']), f'Remap changed topology or UVs on {key}')
    check(isinstance(pins,dict), 'pins must be an object')
    for tag, pin in pins.items():
        check(isinstance(pin,list) and len(pin)==2 and pin[0] in names and type(pin[1]) is int and
              0<=pin[1]<len(new.buffer[pin[0]]), f'Bad pin {tag}')
    # Apply the same input even if the two models have different parameter defaults.
    before, after = [{p['id']:p['default'] for p in rig.m.parameters} for rig in (old, new)]
    shared = before.keys() & after.keys()
    check(axis in shared and all(p.keys()<=shared for p in poses), 'Unmatched input parameters')
    defaults = {k:before[k] for k in shared if before[k]!=after[k]}
    count = math.ceil((hi-lo)/step)
    check(count <= 100000, 'Split the sweep or increase step (over 100000 intervals)')
    grid = sorted({lo, hi, left, right, 0} | {lo+i*step for i in range(count) if lo+i*step<hi})
    sides = [s for s,active in [('low',lo<left),('high',hi>right)] if active]
    def measure(inputs, recorded=False):
        stats = {k:{s:dict(visiblePairs=0, visibilityChanges=0, peakPx=None, peakAlpha=None)
                    for s in ['keep','low','high']} for k in names}
        points = []
        index = 'frame' if recorded else 'context'
        for ctx, pose, value in inputs:
            zone = 'low' if value < left else 'high' if value > right else 'keep'
            if recorded:
                check(pose.keys()<=shared and all(map(number,pose.values())), f'Unmatched or invalid frame {ctx}')
            params = defaults | pose | {axis:value}
            old.m.update(params)
            new.m.update(params)
            marks = {}
            for key in names:
                p, op, vp = old.at(key)
                q, oq, vq = new.at(key)
                row = stats[key][zone]
                if vp != vq:
                    row['visibilityChanges'] += 1
                    row.setdefault('firstVisibilityChange', [ctx,value])
                if row['peakAlpha'] is None or abs(op-oq)>row['peakAlpha']['value']:
                    row['peakAlpha'] = dict(value=abs(op-oq), angle=value, **{index:ctx})
                if not (vp and vq):
                    continue
                row['visiblePairs'] += 1
                delta = np.linalg.norm(q-p, axis=1)
                j = int(delta.argmax())
                if row['peakPx'] is None or delta[j]>row['peakPx']['value']:
                    row['peakPx'] = dict(value=float(delta[j]), **{index:ctx}, angle=value, vertex=j,
                                         before=p[j].tolist(), after=q[j].tolist())
                for tag,(mesh,v) in pins.items():
                    if mesh==key:
                        marks[tag] = [p[v].tolist(), q[v].tolist()]
            if pins:
                points.append(dict(angle=value, points=marks, **{index:ctx}))
        for name, zones in stats.items():
            k = zones['keep']
            label = ('replay:' if recorded else '') + name + ':'
            if not k['visiblePairs'] or k['visibilityChanges'] or k['peakPx']['value']>px or k['peakAlpha']['value']>da:
                errors.append(label+'keep')
            for side in sides:
                peak = zones[side]['peakPx']
                if not peak or peak['value']<mins.get(name,0):
                    errors.append(label+side)
            for zone in set(zones)-{'keep',*sides}:
                if zones[zone]['peakAlpha'] is None:
                    del zones[zone]
        return stats, points

    stats, points = measure((i,p,x) for i,p in enumerate(poses) for x in grid)
    if a.replay:
        values = ((i,p,p[axis]) for i,p in enumerate(recording))
        trace['meshes'], trace['pinSamples'] = measure(values, recorded=True)
    return dict(passed=not errors, failures=errors, core=new.m.core, beforeSha256=old.m.sha256,
                afterSha256=new.m.sha256, spec=c, axis=axis, maxDriftPx=px, maxAlphaDelta=da,
                sharedDefaultsOverridden=defaults, angles=grid, frames=len(poses)*len(grid),
                trace=trace, meshes=stats, pinSamples=points)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ('before','after','spec'):
        cli.add_argument(arg, type=Path)
    cli.add_argument('--core', required=True, type=Path, help='Trusted Cubism Core 5 library')
    cli.add_argument('--trace', type=Path, help='Recorded final parameters (checks range by default)')
    cli.add_argument('--replay', action='store_true', help='Additionally compare each recorded pose on both models')
    cli.add_argument('--track', help='Select one named array in the trace')
    cli.add_argument('--tolerance', type=float, default=.1, help='Trace endpoint tolerance in axis units')
    cli.add_argument('-o','--out',default='-',help='New report file or stdout')
    a = cli.parse_args()
    try:
        report = run(a)
        write_json(a.out, report)
        return int(not report['passed'])
    except (OSError,ValueError,KeyError,IndexError,TypeError,OverflowError,AttributeError) as e:
        cli.error(str(e))


if __name__=='__main__':
    sys.exit(main())
