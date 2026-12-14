"""Offline VTS tracking audit. Optionally replay explicitly profiled actions in Core.

No device or host access. Core observations are deformed geometry and opacity,
not framebuffer pixels. See references/performance.md for the test contract.
"""
import argparse
import ctypes as ct
import json
import math
from pathlib import Path

from check_vts import inspect, read, require
from cubism_core import F, Model

DEFAULTS = dict(left='ParamEyeLOpen', right='ParamEyeROpen', jaw='ParamMouthOpenY')


def project(t, x):
    """Steady-state linear VTS mapping, without smoothing, plugins or expression blending."""
    lo, hi = t['InputRangeLower'], t['InputRangeUpper']
    a, b = t['OutputRangeLower'], t['OutputRangeUpper']
    f = (x-lo)/(hi-lo)
    if t.get('ClampInput') or t.get('ClampOutput'):
        f = min(1, max(0, f))
    return a+(b-a)*f


def audit(root, profile, core):
    manifest, entries, _ = inspect(root)
    require(manifest['vtsConfig'], 'No .vtube.json to audit')
    cfg = read(next(p for p in entries.values() if p.name.endswith('.vtube.json')))
    files = {}
    for p in entries.values():
        if p.name.endswith(('.exp3.json', '.motion3.json')):
            require(p.name not in files, f'Ambiguous expression/motion filename: {p.name}')
            files[p.name] = read(p)
    channels = {**DEFAULTS, **profile.get('channels', {})}
    require(set(channels) == set(DEFAULTS) and all(isinstance(v,str) and v for v in channels.values())
            and len(set(channels.values())) == 3, 'Expected separate left, right and jaw IDs')
    errors, risks = [], []
    saved = cfg.get('SavedActiveExpressions') or []
    report = dict(model=manifest['model'], hashes=manifest['sha256'], channels=channels,
                  hostTested=False, tracking={}, saved=saved, warnings=risks, neutralTransitions=[],
                  referenceWarnings=manifest['warnings'], errors=errors, samples={})
    if saved:
        risks.append('Saved expressions present. Compare clean start, reload and manual reset in VTS.')
    report['saveEnabled'] = cfg.get('GeneralSettings', {}).get('EnableExpressionSaving')
    tracks = {t['OutputLive2D']:t for t in cfg.get('ParameterSettings', []) if t.get('OutputLive2D')}
    expected = {'left':'EyeOpenLeft', 'right':'EyeOpenRight', **profile.get('inputs', {})}
    observed = profile.get('calibration', {})
    require(not (set(expected) | set(observed)) - set(channels), 'Unknown channel role')
    for role, pid in channels.items():
        t = tracks.get(pid, {})
        source = t.get('Input')
        if not source:
            risks.append(f'{role} {pid}: no direct tracking input')
            continue
        lo, hi, a, b = [t[k] for k in ('InputRangeLower','InputRangeUpper',
                                       'OutputRangeLower','OutputRangeUpper')]
        require(all(map(math.isfinite, (lo,hi,a,b))), f'{pid}: invalid range')
        report['tracking'][role] = dict(source=source, input=[lo,hi], output=[a,b])
        if hi == lo or a == b:
            errors.append(f'{pid}: constant or undefined tracking range')
        elif (b-a)*(hi-lo) < 0:
            risks.append(f'{pid}: decreasing mapping, verify polarity')
        if hi!=lo and role in observed:
            values = observed[role]
            require(len(values)==2 and all(map(math.isfinite,values)),
                    f'{role}: supply [rawClosed,rawOpen]')
            report['tracking'][role]['calibration'] = dict(
                raw=values, mapped=[project(t,x) for x in values])
        if role in expected and source != expected[role]:
            risks.append(f'{pid}: input {source}, expected {expected[role]}. Check mirroring.')
        if t.get('UseBlinking') or t.get('UseBreathing'):
            risks.append(f'{pid}: automatic and live drivers enabled together')
    left, right = (tracks.get(channels[k], {}).get('Input') for k in ('left','right'))
    if left and left == right:
        risks.append('Both eyelids share a single input. Verify independent blinking.')
    active = [h for h in cfg.get('Hotkeys', []) if h.get('IsActive', True)]
    if not any(h.get('Action') == 'RemoveAllExpressions' for h in active):
        risks.append('No active RemoveAllExpressions hotkey. Check reset path.')
    report['sharedChannels'] = []
    for name, data in files.items():
        if not name.endswith('.exp3.json'):
            continue
        for p in data['Parameters']:
            pid, blend, value = p['Id'], p.get('Blend','Add'), p['Value']
            if pid in tracks and not (blend == 'Add' and value == 0 or blend == 'Multiply' and value == 1):
                report['sharedChannels'].append([name, pid, blend, value])
            if pid in channels.values() and (blend == 'Overwrite' or
                      (blend == 'Add' and value != 0) or (blend == 'Multiply' and value != 1)):
                risks.append(f'{name} modifies {pid} ({blend} {value}). Verify while held and after release.')
    for h in active:
        target = Path(h.get('File','')).name
        if target.endswith('.motion3.json'):
            clip = files[target]
            if h.get('StopsOnLastFrame') or clip['Meta'].get('Loop'):
                ids = {c['Id'] for c in clip['Curves'] if c['Target']=='Parameter'}
                if ids.intersection(channels.values()):
                    risks.append(f'{target}: looping or held final frame on eye/mouth channel')
    if not core:
        report['scope'] = 'VTS static settings only. No Core or tracking playback.'
        return report
    require(not core.resolve(strict=True).is_relative_to(root), 'Use a trusted Core outside the model')
    model = Model(next(p for p in entries.values() if p.name.endswith('.moc3')), core)
    require(model.sha256 == manifest['mocSha256'], 'Model changed during audit')
    report.update(core=model.core, scope='Core geometry and opacity, simulated inputs, no host or physics')
    params = {p['id']:p for p in model.parameters}
    report['referenceWarnings'] = [
        w for w in manifest['warnings'] if not w.startswith('Static references only.')]
    unknown = set(tracks)-params.keys()
    if unknown:
        errors.append(f'Missing native tracking parameters: {sorted(unknown)}')
    for role, t in report['tracking'].items():
        pid = channels[role]
        if pid not in params:
            continue
        p = params[pid]
        if p['max']==p['min']:
            errors.append(f'{pid}: fixed native parameter')
            continue
        a, b = sorted(t['output'])
        if a > p['min']+.0001 or b < p['max']-.0001:
            risks.append(f'{pid}: mapping covers only part of the model range, verify calibrated limits')
        if 'calibration' in t:
            measured = t['calibration']
            require(p['max']>p['min'], f'{pid}: fixed model range cannot be calibrated')
            lo, hi = [(v-p['min'])/(p['max']-p['min']) for v in measured['mapped']]
            measured['relativeToModel'] = [lo,hi]
            if lo>.1 or hi<.9:
                risks.append(f'{pid}: calibrated closed/open span {lo:.1%} to {hi:.1%}, check real aperture')
    if any(profile.get(k) for k in ('mouth','eyes','wink','exclusive')):
        replay(model, profile, report, active, files, params)
    else:
        report['scope'] = 'Static settings and Core ranges only. No action profile.'
    return report


def anchors(d, points):
    """Find barycentric weights for ink landmarks in Core UV coordinates."""
    uv = d['uv']
    require(len(points)==3, 'lipUV needs two corners and a centre, ordered left to right')
    for u,v in points:
        for i in range(0,len(d['indices']),3):
            a,b,c = [2*k for k in d['indices'][i:i+3]]
            bx,by = uv[b]-uv[a], uv[b+1]-uv[a+1]
            cx,cy = uv[c]-uv[a], uv[c+1]-uv[a+1]
            det = bx*cy-by*cx
            if abs(det)<1e-12:
                continue
            x = ((u-uv[a])*cy-(v-uv[a+1])*cx)/det
            y = (bx*(v-uv[a+1])-by*(u-uv[a]))/det
            if min(1-x-y,x,y)>=-1e-6:
                yield ((a,1-x-y),(b,x),(c,y))
                break
        else:
            raise ValueError(f'{d["id"]}: lipUV outside mesh')


def linear(curve, t):
    s = curve['Segments']
    require(len(s)>=2 and len(s)%3==2 and all(k==0 for k in s[2::3])
            and all(map(math.isfinite,s)), 'Only finite linear motion segments supported')
    prev, value = s[:2]
    for i in range(3,len(s),3):
        end, target = s[i:i+2]
        require(end>prev, 'Non-increasing keyframe times')
        if t <= end:
            return value+(target-value)*max(0,(t-prev)/(end-prev))
        prev, value = end, target
    return value

def replay(model, profile, report, active, files, params):
    mesh = {k:i for i,k in enumerate(model.meshes)}
    flags = model.array('DrawableDynamicFlags', ct.c_ubyte)
    alphas = model.array('DrawableOpacities', F)
    points = model.array('DrawableVertexPositions', ct.POINTER(F))
    counts = model.array('DrawableVertexCounts')
    ppu = model.canvas['pixelsPerUnit']
    ch, samples, errors = report['channels'], report['samples'], report['errors']
    eyes, mouth = profile.get('eyes',{}), profile.get('mouth',{})
    for side in eyes:
        require(side in ('left','right'), 'Use character left/right for eyes')
    if mouth and 'lipUV' in mouth:
        lip = model.frame({})['drawables'][mesh[mouth['lip']]]
        marks = list(anchors(lip, mouth['lipUV']))
    else:
        marks = []

    def alpha(name):
        i = mesh[name]
        return alphas[i] if flags[i] & 1 else 0.

    def check(ok, tag, reason):
        if not ok:
            errors.append(f'{tag}: {reason}')

    def target(name, kind):
        hooks = [h for h in active if name and name in (h.get('Name'), h.get('HotkeyID'), h.get('File'))]
        require(len(hooks)==1 and hooks[0].get('Action')==kind,
                f'Expected one active {kind} matching {name!r}')
        h = hooks[0]
        data = files[Path(h['File']).name]
        if kind=='TriggerAnimation':
            check(not h.get('StopsOnLastFrame') and not data['Meta'].get('Loop'),
                  name,'expected non-looping and non-latching action')
        return data

    def mix(live, *names):
        out = dict(live)
        for name in names:
            for p in target(name, 'ToggleExpression')['Parameters']:
                pid, value = p['Id'], p['Value']
                key = params[pid]
                base = out.get(pid,key['default'])
                x = {'Add':base+value, 'Multiply':base*value, 'Overwrite':value}[p.get('Blend','Add')]
                out[pid] = min(key['max'],max(key['min'],x))
        return out

    def pose(**roles):
        return {ch[k]: params[ch[k]]['min'] + w*(params[ch[k]]['max']-params[ch[k]]['min'])
                for k,w in roles.items()}

    def capture(tag, values, expected=None):
        require(tag not in samples, f'Duplicate sample {tag}')
        model.update(values)
        row = {'parameters':values}
        samples[tag] = row
        for side, d in eyes.items():
            opened, closed = alpha(d['open']), alpha(d['closed'])
            row[side] = [opened, closed]
            if expected and side in expected:
                want = expected[side]
                check((opened>.95 and closed<.05) if want else (opened<.05 and closed>.95),
                      tag,f'{side} eye should be {"open" if want else "closed"}')
        if mouth:
            inside = mouth['cavity']
            i = mesh[inside]
            ys = points[i][:2*counts[i]][1::2]
            row['cavity'] = alpha(inside)
            row['cavityHeightPx'] = (max(ys)-min(ys))*ppu if row['cavity']>.01 else 0
            if marks:
                lip = points[mesh[mouth['lip']]]
                row['lip'] = alpha(mouth['lip'])
                x,y,z = [sum(lip[k+1]*w for k,w in m) for m in marks]
                row['risePx'] = ((x+z)/2-y)*ppu
        return row

    rest = {}
    if eyes:
        rest.update(pose(left=1,right=1))
    if mouth:
        rest.update(pose(jaw=0))
    both = {'left':1,'right':1}
    baseline = capture('neutral',rest,both)
    if mouth:
        check(baseline['cavity']<=.01,'neutral','mouth should start closed')
    if eyes:
        for a,b in [(0,1),(1,0),(0,0),(1,1)]:
            state = dict(left=a,right=b)
            capture(f'blink/{a}{b}',{**rest,**pose(**state)},state)
        for side in eyes:
            measurement = report['tracking'].get(side,{}).get('calibration')
            if measurement:
                for j,w in enumerate(measurement['relativeToModel']):
                    capture(f'calibration/{side}/{j}',{**rest,**pose(**{side:min(1,max(0,w))})})

    if mouth.get('smile'):
        smile = mouth['smile']
        closed = capture('smile',mix(rest,smile),both)
        check(closed['cavity']<=.01,'smile','expected closed smile')
        if marks:
            check(closed['lip']>.01 and closed['risePx']>max(0,baseline['risePx'])+.001,
                  'smile','lip corners did not rise')
        else:
            report['warnings'].append('No lipUV supplied. Smile curvature not tested.')
        for j,w in enumerate((.3,.6,1,0)):
            state = dict(left=j!=0,right=j!=1)
            live = {**rest,**pose(jaw=w),**(pose(**state) if eyes else {})}
            row = capture(f'smile/speech/{w}',mix(live,smile),state)
            check((row['cavityHeightPx']>0)==bool(w),f'smile/speech/{w}','speech open/close mismatch')

    for kind, action in [('laugh',mouth.get('laugh')),('wink',profile.get('wink',{}).get('key'))]:
        if not action:
            continue
        clip = target(action, 'TriggerAnimation')
        duration = clip['Meta']['Duration']
        require(0 < duration < math.inf, 'Expected finite positive duration')
        require(all(curve['Target']=='Parameter' for curve in clip['Curves']),
                f'{action}: non-parameter curves need host validation')
        rows = []
        steps = min(600, max(30, math.ceil(duration*60)))
        for j in range(steps+1):
            t = duration*j/steps
            v = {c['Id']:linear(c,t) for c in clip['Curves']}
            row = capture(f'{kind}/{j}',{**rest,**v})
            row['seconds'] = t
            rows.append(row)
        if kind=='laugh':
            peak = max(rows,key=lambda q:q['cavityHeightPx'])
            check(peak['cavityHeightPx']>0,kind,'no mouth cavity opened during action')
            check(rows[-1]['cavity']<=.01,kind,'mouth still open at final key')
        else:
            side = profile['wink']['side']
            require(set(eyes)=={'left','right'} and side in eyes, 'Wink needs both eye mesh pairs and side')
            other = 'right' if side=='left' else 'left'
            check(any(r[side][0]<.05 and r[side][1]>.95 for r in rows),kind,'no full wink')
            check(all(r[other][0]>.95 and r[other][1]<.05 for r in rows),kind,'other eyelid moved')
            check(rows[-1][side][0]>.95 and rows[-1][side][1]<.05,kind,'final key did not reopen')
        capture(kind+'/released',rest,both)
        state = dict(left=0,right=1)
        live = {**rest,**(pose(**state) if eyes else {}),**(pose(jaw=1) if mouth else {})}
        after = capture(kind+'/new-input',live,state)
        if mouth:
            check(after['cavityHeightPx']>0,kind,'new input did not open mouth')

    for i,pair in enumerate(profile.get('exclusive',[])):
        names = [pair['a'],pair['b']]
        layers = pair['layers']
        require(names[0]!=names[1] and layers, 'Expected two distinct toggles and one or more layer pairs')
        allow_neutral = pair.get('allowNeutral', True)
        require(type(allow_neutral) is bool, 'exclusive.allowNeutral must be boolean')
        def icons(tag, values, winner=None):
            key = f'exclusive/{i}/{tag}'
            row = capture(key,values)
            row['opacity'] = [[alpha(a),alpha(b)] for a,b in layers]
            for (a,b), (x,y) in zip(layers,row['opacity']):
                check(min(x,y)<=.03,key,f'{a} and {b} both active')
                if '/fade/' in tag and max(x,y)<=.03:
                    report['neutralTransitions'].append({'sample':key, 'layers':[a,b]})
                    check(allow_neutral,key,f'{a} and {b} both absent during transition')
                if winner is not None:
                    check((x,y)[winner]>.03,key,f'{(a,b)[winner]} was not active')
                if tag=='off':
                    check(max(x,y)<=.03,key,'icon remains at rest')
        for j in (0,1):
            start = mix(rest,names[j])
            end = mix(start,names[1-j])
            icons(f'{j}/on',start,j)
            for u in (.25,.5,.75):
                blend = {k:start.get(k,params[k]['default'])*(1-u)+u*v for k,v in end.items()}
                icons(f'{j}/fade/{u}',blend)
            icons(f'{j}/both',end,1-j)
            icons(f'{j}/cancel',mix(rest,names[j]),j)
        icons('off',rest)
        for j,probe in enumerate(pair.get('stress',[])):
            icons(f'stress/{j}',{**rest,**probe})
    capture('reset',rest,both)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder',type=Path)
    cli.add_argument('--core',type=Path,help='explicit trusted Cubism Core library, outside model')
    cli.add_argument('--profile',type=Path,help='character-specific mappings and optional test cases')
    cli.add_argument('--report',type=Path,help='new JSON outside model, defaults to stdout')
    a = cli.parse_args()
    try:
        root = a.folder.resolve(strict=True)
        if a.report:
            require(not a.report.exists() and not a.report.resolve().is_relative_to(root),
                    'Choose a new report outside model')
        profile = read(a.profile) if a.profile else {}
        require(not (set(profile)-{'channels','inputs','calibration','eyes','wink','mouth','exclusive'}),
                'Unknown profile section')
        if 'wink' in profile:
            require(profile['wink'].get('key') and profile['wink'].get('side') in ('left','right'),
                    'Expected wink.key and wink.side')
        if 'mouth' in profile:
            require(profile['mouth'].get('cavity'), 'Expected mouth.cavity')
        require(a.core or not set(profile).intersection({'eyes','wink','mouth','exclusive'}),
                'Action profile requires --core for actual geometry checks')
        result = audit(root,profile,a.core)
        result['pass'] = not result['errors']
        result['sampleCount'] = len(result['samples'])
        data = json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2)
        if a.report:
            with a.report.open('x',encoding='utf-8') as f:
                f.write(data+'\n')
            print(f"{result['scope']} {result['sampleCount']} samples. "
                  f"{len(result['errors'])} errors, {len(result['neutralTransitions'])} neutral transitions, "
                  f"{len(result['warnings'])+len(result['referenceWarnings'])} warnings. {a.report}")
        else:
            print(data)
        return int(not result['pass'])
    except (KeyError,ValueError,TypeError,OSError,IndexError,OverflowError,AttributeError) as e:
        cli.exit(2,f'Cannot complete audit: {e}\n')


if __name__=='__main__':
    raise SystemExit(main())
