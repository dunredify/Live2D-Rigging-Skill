"""Evaluate successive Cubism poses with model-specific motion checks. Does not run physics."""
import argparse
import ctypes as ct
import json
import math
from pathlib import Path
import sys

from cubism_core import F, P, Model, check, write_json

try:
    import numpy as np
except ImportError:
    sys.exit("动作检查需要 NumPy。请选择已有此依赖的 Python 环境。")


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def load(file):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def range_of(arg, n):
    a, sep, b = arg.partition(':')
    lo, hi = int(a or 0), int(b or n)
    check(sep and 0 <= lo < hi <= n, 'Specify a nonempty --slice START:STOP within the input')
    return lo, hi


def sequence(poses, defaults, lo, hi, steps):
    for i in range(lo, hi):
        p = poses[i]
        if i > lo and steps > 1:
            q = poses[i-1]
            for j in range(1, steps):
                yield {k: q.get(k, defaults[k])*(1-j/steps)+p.get(k, defaults[k])*(j/steps)
                       for k in p.keys() | q.keys()}
        yield p


def lengths(x, edges):
    return np.linalg.norm(x[edges[:, 1]]-x[edges[:, 0]], axis=1)


def areas(x, triangles):
    p, q, r = x[triangles].transpose(1, 0, 2)
    u, v = q-p, r-p
    return .5*(u[:, 0]*v[:, 1]-u[:, 1]*v[:, 0])


# Thresholds apply only when requested. By default provide measurements for review.
limits = {
    'maxFlipped': 'flipped', 'minAreaRatio': 'leastAreaRatio',
    'maxStretch': 'longestRatio', 'minStretch': 'shortestRatio',
    'maxStepPx': 'stepPx', 'minMotionPx': 'effectPx', 'maxMotionPx': 'effectPx',
    'maxEndPx': 'endPx', 'maxResetPx': 'resetPx'
}


class Probe:
    def __init__(self, rule, drawable, ref, has_control):
        allowed = {'mesh','vertices','name','minVisible','areaFloorPx2','edgeFloorPx'} | set(limits)
        check(isinstance(rule, dict) and not set(rule)-allowed, f'Unexpected rule: {rule}')
        for k in rule.keys() & (set(limits) | {'areaFloorPx2', 'edgeFloorPx'}):
            check(number(rule[k]) and rule[k] >= 0, f'Invalid {k}')
        check(has_control or not {'minMotionPx','maxMotionPx'}.intersection(rule),
              'Motion bounds need a nonempty hold object')
        self.rule = rule
        self.ref = ref
        self.previous = None
        self.measures = {}
        self.count = 0
        self.minimum = rule.get('minVisible', 1)
        check(type(self.minimum) is int and self.minimum > 0, 'minVisible must be a positive frame count')
        ids = rule.get('vertices', list(range(len(ref))))
        check(isinstance(ids, list) and ids and all(type(i) is int and 0 <= i < len(ref) for i in ids),
              f'Bad vertex selection on {rule["mesh"]}')
        self.ids = np.unique(ids)
        tri = np.array(drawable['indices'], int).reshape(-1, 3)
        tri = tri[np.isin(tri, self.ids).any(axis=1)]
        edge = np.concatenate([tri[:, [0,1]], tri[:, [1,2]], tri[:, [0,2]]])
        edge = edge[np.isin(edge, self.ids).any(axis=1)]
        edge = np.unique(np.sort(edge, axis=1), axis=0)
        self.edges = edge[lengths(ref, edge) > rule.get('edgeFloorPx', .01)]
        self.base = lengths(ref, self.edges)
        self.faces = tri[np.abs(areas(ref, tri)) > rule.get('areaFloorPx2', .01)]
        self.signed = areas(ref, self.faces)

    def record(self, name, value, frame, vertex):
        last = self.measures.get(name)
        minimize = name in ('shortestRatio', 'leastAreaRatio')
        if last is None or (value < last['value'] if minimize else value > last['value']):
            self.measures[name] = dict(value=float(value), frame=frame, vertices=vertex)

    def offset(self, name, actual, target, frame):
        values = np.linalg.norm(actual[self.ids]-target[self.ids], axis=1)
        k = int(values.argmax())
        self.record(name, values[k], frame, [int(self.ids[k])])

    def sample(self, i, xy, other, end):
        if xy is None:
            self.previous = None
            return
        self.count += 1
        if len(self.edges):
            ratio = lengths(xy, self.edges)/self.base
            for key, k in [('shortestRatio', ratio.argmin()), ('longestRatio', ratio.argmax())]:
                self.record(key, ratio[k], i, self.edges[k].tolist())
        if len(self.faces):
            ratios = areas(xy, self.faces)/self.signed
            flipped = np.flatnonzero(ratios < 0)
            self.record('flipped', len(flipped), i, self.faces[flipped[0]].tolist() if len(flipped) else [])
            k = np.abs(ratios).argmin()
            self.record('leastAreaRatio', abs(ratios[k]), i, self.faces[k].tolist())
        if self.previous is not None:
            self.offset('stepPx', xy, self.previous, i)
        self.previous = xy
        if other is not None:
            self.offset('effectPx', xy, other, i)
        if end:
            self.offset('endPx', xy, self.ref, i)

    def result(self, reset):
        if reset is not None:
            self.offset('resetPx', reset, self.ref, 'reset')
        failures = []
        if self.count < self.minimum:
            failures.append('minVisible')
        if reset is None:
            failures.append('hiddenAfterReset')
        for key, metric in limits.items():
            if key not in self.rule:
                continue
            if metric not in self.measures:
                failures.append('not measured: '+key)
                continue
            v = self.measures[metric]['value']
            if (v < self.rule[key] if key.startswith('min') else v > self.rule[key]):
                failures.append(key)
        return dict(rule=self.rule, visibleFrames=self.count, measuredEdges=len(self.edges),
                    measuredTriangles=len(self.faces), extrema=self.measures, failures=failures)


def run(a):
    folder = a.moc.resolve(strict=True).parent
    check(not a.core.resolve(strict=True).is_relative_to(folder), 'Use a trusted Core outside the model')
    if a.out != '-':
        check(not Path(a.out).resolve().is_relative_to(folder), 'Keep reports outside the model folder')
    cfg = load(a.spec)
    check(isinstance(cfg, dict) and not set(cfg)-{'poses','hold','reference','rules'}, 'Invalid specification')
    poses = load(a.poses) if a.poses else cfg['poses']
    check(isinstance(poses, list) and poses and 1 <= a.steps <= 1024, 'Invalid poses or --steps')
    lo, hi = range_of(a.slice, len(poses))
    reference, hold, rules = cfg.get('reference', {}), cfg.get('hold', {}), cfg['rules']
    check(isinstance(rules, list) and rules and all(isinstance(r, dict) for r in rules), 'Expected rules array')
    m = Model(a.moc, a.core)
    defaults = {p['id']:p['default'] for p in m.parameters}
    for p in [reference, hold, *poses[lo:hi]]:
        check(isinstance(p, dict) and all(k in defaults and number(v) for k, v in p.items()),
              f'Expected finite native parameter values: {p!r}')
    base = m.frame(reference)
    indices = {r['mesh']:m.meshes.index(r['mesh']) for r in rules}
    positions = m.array('DrawableVertexPositions', P(F))
    counts = m.array('DrawableVertexCounts')
    flags = m.array('DrawableDynamicFlags', ct.c_ubyte)
    alpha = m.array('DrawableOpacities', F)
    factor = np.array([1., -1.])*m.canvas['pixelsPerUnit']

    def read(pose):
        m.update(pose)
        out = {}
        for k, j in indices.items():
            if flags[j] & 1 and alpha[j] > 0:
                check(counts[j] > 0, f'No vertices in {k}')
                xy = np.ctypeslib.as_array(positions[j], shape=(2*counts[j],)).reshape(-1, 2)*factor
                check(np.isfinite(xy).all(), f'Non-finite positions on {k}')
                out[k] = xy
        return out

    ref = read(reference)
    check(set(ref) == set(indices), 'Choose a visible reference for every selected mesh')
    probes = [Probe(r, base['drawables'][indices[r['mesh']]], ref[r['mesh']], bool(hold)) for r in rules]
    count = (hi-lo-1)*a.steps+1
    for i, p in enumerate(sequence(poses, defaults, lo, hi, a.steps)):
        quiet = read(p | hold) if hold else {}
        active = read(p)
        for probe in probes:
            key = probe.rule['mesh']
            if hold:
                check((key in active) == (key in quiet), f'Control changes visibility: {key} frame {i}')
            probe.sample(i, active.get(key), quiet.get(key), i == count-1)
    reset = read(reference)
    groups = [p.result(reset.get(p.rule['mesh'])) for p in probes]
    peaks = {m['frame'] for g in groups for m in g['extrema'].values() if m['frame'] != 'reset'}
    samples = {str(i):p for i,p in enumerate(sequence(poses, defaults, lo, hi, a.steps))
               if i in peaks or i+1 in peaks or i-1 in peaks}
    return dict(passed=not any(g['failures'] for g in groups), mocSha256=m.sha256, core=m.core,
                reference=reference, hold=hold, sourceRange=[lo,hi], steps=a.steps,
                frames=count, groups=groups, samples=samples)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('moc', type=Path)
    parser.add_argument('spec', type=Path)
    parser.add_argument('--core', type=Path, required=True, help='Trusted local Cubism Core 5 library')
    parser.add_argument('--poses', type=Path, help='JSON array of parameter maps, replacing spec.poses')
    parser.add_argument('--slice', default=':', help='Source frames START:STOP, stop excluded')
    parser.add_argument('--steps', type=int, default=1, help='Linear segments per input interval')
    parser.add_argument('-o', '--out', default='-', help='New report path, or stdout')
    a = parser.parse_args()
    try:
        result = run(a)
        write_json(a.out, result)
        return int(not result['passed'])
    except (OSError, ValueError, AttributeError, KeyError, TypeError, OverflowError, IndexError) as exc:
        parser.error(str(exc))


if __name__ == '__main__':
    sys.exit(main())
