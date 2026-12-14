"""Inspect a single-model Cubism/VTS folder. Optionally package the referenced runtime files.

No host launch, DLL load, installation or camera access. Pass a frame from
cubism_core.py to check actual parameter IDs and texture indices. Review custom
assets separately. ZIP mode targets self-contained, standard model folders.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import sys
import zipfile


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    require(isinstance(value, dict), f"Expected an object in {path.name}")
    return value


def digest(stream):
    h = hashlib.sha256()
    for block in iter(lambda: stream.read(1024 * 1024), b''):
        h.update(block)
    return h.hexdigest()


def inspect(root, frame=None):
    root = root.resolve(strict=True)
    require(root.is_dir(), 'Pass the folder containing one model3.json')
    entries, warnings, used, expressions, motions = {}, [], set(), {}, {}

    def resource(rel, suffix=None):
        require(isinstance(rel, str) and rel and ':' not in rel and '\\' not in rel, f'Invalid path {rel!r}')
        path = PurePosixPath(rel)
        require(not path.is_absolute() and '..' not in path.parts, f'Unsafe path {rel}')
        entry = root.joinpath(*path.parts)
        real = entry.resolve(strict=True)
        require(real == entry and real.is_relative_to(root) and real.is_file()
                and real.stat().st_size, f'Invalid, linked or empty resource {rel}')
        require(not suffix or path.name.lower().endswith(suffix), f'Unexpected extension {rel}')
        entries[path.as_posix()] = real
        return real

    def unique(ext, optional=False):
        matches = list(root.glob('*'+ext))
        if not matches and optional:
            return None
        require(len(matches) == 1, f'Expected exactly one {ext} in {root.name}')
        return resource(matches[0].name)

    def use(pid):
        require(isinstance(pid, str) and pid, 'Missing parameter ID')
        used.add(pid)

    model = unique('.model3.json')
    refs = read(model)['FileReferences']
    moc = resource(refs['Moc'], '.moc3')
    with moc.open('rb') as f:
        require(f.read(4) == b'MOC3' and moc.stat().st_size >= 64, 'Invalid MOC3 header')
        f.seek(0)
        moc_sha = digest(f)
    textures = refs['Textures']
    require(isinstance(textures, list) and textures, 'Missing textures')
    for rel in textures:
        with resource(rel, '.png').open('rb') as f:
            require(f.read(8) == b'\x89PNG\r\n\x1a\n', f'Invalid PNG signature {rel}')
    for group in read(model).get('Groups', []):
        if group.get('Target') == 'Parameter':
            for pid in group.get('Ids', []):
                use(pid)
    for key in ('DisplayInfo', 'UserData', 'Pose'):
        if refs.get(key):
            read(resource(refs[key], '.json'))

    def expression(rel):
        path = resource(rel, '.exp3.json')
        require(expressions.setdefault(path.name, path) == path, f'Ambiguous expression name {path.name}')
        for item in read(path)['Parameters']:
            use(item['Id'])
            require(item.get('Blend', 'Add') in {'Multiply', 'Overwrite', 'Add'}
                    and math.isfinite(item['Value']), f'Invalid expression in {path.name}')

    def motion(rel):
        path = resource(rel, '.motion3.json')
        require(motions.setdefault(path.name, path) == path, f'Ambiguous motion name {path.name}')
        for c in read(path).get('Curves', []):
            if c.get('Target') == 'Parameter':
                use(c['Id'])

    def vts_file(value, table, directory, load):
        # VTS can reference a bare filename absent from model3.json.
        require(isinstance(value, str) and value and ':' not in value and '\\' not in value,
                f'Invalid filename for {directory}')
        if '/' in value:
            load(value)
        elif value not in table:
            options = [k for k in (value, directory + '/' + value) if (root/k).is_file()]
            require(len(options) == 1, f'Missing or ambiguous file {value}')
            load(options[0])

    for spec in refs.get('Expressions', []):
        expression(spec['File'])
    for group in refs.get('Motions', {}).values():
        for spec in group:
            motion(spec['File'])
            if spec.get('Sound'):
                resource(spec['Sound'], ('.wav', '.mp3', '.ogg'))
    known = {'Moc','Textures','Physics','DisplayInfo','Pose','UserData','Expressions','Motions'}
    extra = set(refs) - known
    if extra:
        warnings.append(f'Review additional file references manually: {sorted(extra)}')
    physical = set()
    if refs.get('Physics'):
        phys = read(resource(refs['Physics'], '.physics3.json'))
        for chain in phys['PhysicsSettings']:
            for item in chain['Input']:
                use(item['Source']['Id'])
            for item in chain['Output']:
                pid = item['Destination']['Id']
                use(pid)
                physical.add(pid)
                require(0 < item['VertexIndex'] < len(chain['Vertices']), f'Invalid particle for {pid}')
    vts = unique('.vtube.json', optional=True)
    tracking, hotkeys = set(), []
    if vts:
        config = read(vts)
        cfg = config['FileReferences']
        require(resource(cfg['Model'], '.model3.json') == model, 'VTS points at another manifest')
        if cfg.get('Icon'):
            resource(cfg['Icon'], ('.png', '.jpg', '.jpeg'))
        if cfg.get('IdleAnimation'):
            vts_file(cfg['IdleAnimation'], motions, 'animations', motion)
        for item in config.get('ParameterSettings', []):
            pid = item.get('OutputLive2D')
            if pid:
                use(pid)
                if pid in tracking:
                    warnings.append(f'Multiple tracking inputs for {pid}')
                tracking.add(pid)
        if physical & tracking:
            warnings.append(f'Shared tracking and physics outputs: {sorted(physical & tracking)}')
        hotkeys = config.get('Hotkeys', [])
        seen = set()
        for h in hotkeys:
            file = h.get('File', '')
            if h.get('Action') == 'ToggleExpression' or file.endswith('.exp3.json'):
                vts_file(file, expressions, 'expressions', expression)
            elif file.endswith('.motion3.json'):
                vts_file(file, motions, 'animations', motion)
            elif file:
                warnings.append(f'Check external hotkey target separately: {file}')
            trigger = h.get('Triggers') or {}
            combo = tuple(trigger.get(f'Trigger{i}') or '' for i in (1, 2, 3))
            if h.get('IsActive', True) and combo[0]:
                if combo in seen:
                    warnings.append(f'Repeated hotkey {combo}')
                seen.add(combo)
    else:
        warnings.append('No preconfigured VTS mappings. Only the Cubism model is present.')
    if frame:
        native = read(frame)
        require(native['mocSha256'] == moc_sha, 'Frame belongs to a different moc3')
        ids = {p['id'] for p in native['parameters']}
        require(not used - ids, f'Unknown native parameter IDs {sorted(used-ids)}')
        for d in native['drawables']:
            require(0 <= d['texture'] < len(textures), f"Invalid texture for {d['id']}")
    else:
        warnings.append('Static references only. Core load and parameter IDs have not been checked.')
    require(len(entries) == len({p.casefold() for p in entries}), 'Case-insensitive path collision')
    report = dict(model=model.name, mocSha256=moc_sha, vtsConfig=bool(vts), checkedFrame=bool(frame),
                  textures=len(textures), expressions=len(expressions), motions=len(motions), hotkeys=len(hotkeys),
                  trackingOutputs=len(tracking), physicsOutputs=len(physical), warnings=warnings)
    report['sha256'] = {}
    for rel, path in sorted(entries.items()):
        with path.open('rb') as f:
            report['sha256'][rel] = digest(f)
    return report, entries, extra


def pack(path, root, report, entries):
    require(path.suffix.lower() == '.zip' and not path.resolve().is_relative_to(root),
            'Choose a new ZIP outside the runtime folder')
    names = {root.name + '/' + k: k for k in sorted(entries)}
    with zipfile.ZipFile(path, 'x', compression=zipfile.ZIP_DEFLATED) as z:
        for name, rel in names.items():
            z.write(entries[rel], name)
    with zipfile.ZipFile(path) as z:
        require(set(z.namelist()) == set(names), 'Unexpected archive paths')
        for name, rel in names.items():
            with z.open(name) as f:
                require(digest(f) == report['sha256'][rel], f'Archive mismatch at {name}')
    with path.open('rb') as f:
        report['archiveSha256'] = digest(f)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder', type=Path)
    cli.add_argument('--frame', type=Path, help='JSON from cubism_core.py for this exact MOC3')
    cli.add_argument('--report', type=Path, help='Write results to a new JSON file')
    cli.add_argument('--zip', type=Path, help='Write a new ZIP of standard runtime references only')
    a = cli.parse_args()
    try:
        root = a.folder.resolve(strict=True)
        if a.report:
            require(not a.report.exists() and not a.report.resolve().is_relative_to(root)
                    and (not a.zip or a.zip.resolve() != a.report.resolve()),
                    'Choose a new report outside the model folder')
        report, entries, extra = inspect(root, a.frame)
        if a.zip:
            require(not extra, 'Review custom references before packaging')
            pack(a.zip, root, report, entries)
        text = json.dumps(report, indent=2, ensure_ascii=False)
        if a.report:
            with a.report.open('x', encoding='utf8') as f:
                f.write(text + '\n')
            print(f'Checked {len(entries)} references. {len(report["warnings"])} warning(s). See {a.report}')
        else:
            print(text)
    except (ValueError, OSError, KeyError, TypeError, AttributeError, OverflowError, zipfile.BadZipFile) as e:
        cli.exit(1, f'Check failed: {e}\n')


if __name__ == '__main__':
    main()
