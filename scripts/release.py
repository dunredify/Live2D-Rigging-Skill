"""Collect explicitly named Live2D deliverables and verify a portable hash manifest.
No directory copying, model execution, device use or ZIP extraction.
"""
import argparse
import hashlib
import json
import ntpath
from pathlib import Path, PurePosixPath, PureWindowsPath
import shutil
import stat
import zipfile

from check_vts import digest, inspect, read, require


KINDS = ('runtime','psd','source','notes','keys','video','cover')
MEDIA = ('video','cover')


def reserved(name):
    if hasattr(ntpath, 'isreserved'):
        return ntpath.isreserved(name)
    return PureWindowsPath(name).is_reserved()


def safe(name):
    p = PurePosixPath(name)
    require(name and p.parts and name == p.as_posix() and not p.is_absolute()
            and not any(k in name for k in ('\\',':','\0'))
            and all(c != '..' and c == c.rstrip(' .') and not reserved(c)
                    for c in p.parts), f'Unsafe relative path {name!r}')
    return p


def sha(path):
    require(path.is_file() and path.stat().st_size, f'Expected a nonempty file: {path}')
    with path.open('rb') as f:
        return digest(f)


def identity(manifest, data, hashes):
    refs = data['FileReferences']
    def resource(rel):
        key = PurePosixPath(rel).as_posix()
        safe(key)
        return hashes[key]
    require(refs['Textures'] and refs['Moc'].lower().endswith('.moc3'), 'Missing textures or MOC')
    art = {manifest:hashes[manifest]}
    for rel in refs['Textures']:
        art[PurePosixPath(rel).as_posix()] = resource(rel)
    tree = json.dumps(hashes, sort_keys=True, separators=(',',':')).encode('utf8')
    return dict(source=manifest, mocSha256=resource(refs['Moc']), hashes=art,
                runtimeTreeSha256=hashlib.sha256(tree).hexdigest())


def runtime(path):
    """Fingerprint the entire standard one-folder ZIP, including config and expressions."""
    hashes, seen, folders = {}, set(), set()
    with zipfile.ZipFile(path) as z:
        for m in z.infolist():
            key = safe(m.filename.removesuffix('/'))
            require(key.as_posix().casefold() not in seen and not stat.S_ISLNK(m.external_attr>>16),
                    f'Duplicate ZIP member or link: {key}')
            seen.add(key.as_posix().casefold())
            folders.add(key.parts[0])
            if not m.is_dir():
                require(len(key.parts)>1 and m.file_size, f'Invalid runtime member {key}')
                with z.open(m) as f:
                    hashes['/'.join(key.parts[1:])] = digest(f)
        models = [k for k in hashes if '/' not in k and k.endswith('.model3.json')]
        require(len(folders)==len(models)==1, 'Expected one top-level model folder and one manifest')
        name = models[0]
        root = folders.pop()+'/'
        data = json.loads(z.read(root+name).decode('utf-8-sig'))
        moc = safe(PurePosixPath(data['FileReferences']['Moc']).as_posix()).as_posix()
        with z.open(root+moc) as f:
            require(f.read(4)==b'MOC3' and z.getinfo(root+moc).file_size>=64, 'Invalid MOC header')
        return identity(name,data,hashes)


def actual(folder):
    meta, files, extra = inspect(folder)
    require(not extra, f'Unaccounted references: {sorted(extra)}')
    name = meta['model']
    return identity(name, read(files[name]), meta['sha256'])


def render_receipts(paths, model):
    receipts = []
    for p in paths:
        r = read(p)
        proof = {k:r[k] for k in ('source','mocSha256','hashes')}
        safe(proof['source'])
        for name in proof['hashes']:
            safe(name)
        require(not model or all(model[k]==v for k,v in proof.items()),
                f'Media came from a different MOC, manifest or atlas: {p.name}')
        for name,h in r.get('outputs',{}).items():
            safe(name)
            receipts.append((PurePosixPath(name).name,h,proof))
    return receipts


def verify(dest, version, model, strict):
    require(dest.resolve(strict=True)==dest and dest.is_dir(), 'Expected a real delivery folder')
    manifest = dest/'release.json'
    require(manifest.resolve(strict=True)==manifest, 'Linked release manifest')
    data = read(manifest)
    require(data['schema']==1 and data['files'] and data['version'].strip(), 'Invalid release')
    require(version is None or data['version']==version, 'Release version mismatch')
    source = data['model']
    if model:
        require(actual(model)==source, 'Different runtime file tree or no reference model')
    expected = set()
    unknown = []
    archives = 0
    for rel,row in data['files'].items():
        parts = safe(rel).parts
        require(len(parts)==2 and parts[0] in KINDS, f'Unknown release item {rel}')
        kind = parts[0]
        path = dest.joinpath(*parts)
        require(path.parent.resolve(strict=True)==path.parent and path.resolve(strict=True)==path
                and sha(path)==row['sha256']
                and path.stat().st_size==row['bytes'], f'Missing, linked or changed: {rel}')
        expected.add(rel)
        if kind=='runtime':
            archives += 1
            require(archives==1 and runtime(path)==source, 'Runtime ZIP does not match release')
        if kind in MEDIA:
            proof = row.get('render')
            if proof is None:
                unknown.append(rel)
            else:
                require(source and proof['outputSha256']==row['sha256']
                        and all(proof[k]==source[k] for k in ('source','hashes','mocSha256')),
                        f'Media receipt mismatch: {rel}')
    got = set()
    for path in dest.iterdir():
        require(path.resolve(strict=True)==path, f'Linked release entry {path.name}')
        if path.name=='release.json':
            continue
        require(path.name in KINDS and path.is_dir() and any(path.iterdir()), f'Extra item: {path.name}')
        for item in path.iterdir():
            got.add(item.relative_to(dest).as_posix())
    require(expected==got, 'Delivery contains unlisted items')
    require(not (strict and unknown), f'No verified render provenance: {unknown}')
    print(json.dumps(dict(version=data['version'], verifiedFiles=len(data['files']),
                          modelRechecked=bool(model), zipRechecked=bool(archives),
                          mediaUnverified=unknown), ensure_ascii=False))


def build(a, dest):
    require(a.version.strip() and dest.resolve()==dest and
            (not dest.exists() or dest.is_dir() and not any(dest.iterdir())),
            'Specify a version and a new or empty unlinked delivery folder')
    if a.model:
        require(not dest.is_relative_to(a.model.resolve()), 'Choose delivery outside the model')
    model = actual(a.model) if a.model else None
    if a.runtime:
        package = runtime(a.runtime)
        require(not model or model==package, 'ZIP differs from referenced model files')
        model = package
    receipts = render_receipts(a.showcase,model)
    data = dict(schema=1,version=a.version,model=model,files={})
    inputs, seen = {}, set()
    for kind in KINDS:
        paths = ([a.runtime] if a.runtime else []) if kind=='runtime' else getattr(a,kind)
        for p in paths:
            safe(p.name)
            rel = kind+'/'+p.name
            require(rel.casefold() not in seen, f'Name collision: {rel}')
            seen.add(rel.casefold())
            require(not p.is_symlink(), f'Pass the actual file: {p}')
            h = sha(p)
            entry = dict(sha256=h,bytes=p.stat().st_size)
            if kind in MEDIA:
                proof = next((r for _,v,r in receipts if h==v),None)
                if model and proof:
                    entry['render'] = dict(**proof,outputSha256=h)
                else:
                    require(not any(n.casefold()==p.name.casefold() and v!=h for n,v,_ in receipts),
                            f'Media bytes differ from receipt: {p.name}')
                    require(not a.strict_media, f'No verified render provenance: {p.name}')
                    entry['render'] = None
            data['files'][rel] = entry
            inputs[rel] = p
    require(inputs,'Specify at least one deliverable file')
    dest.mkdir(parents=True, exist_ok=True)
    for rel,p in inputs.items():
        path = dest/rel
        path.parent.mkdir(exist_ok=True)
        require(path.parent.resolve()==path.parent, 'Linked output folder')
        with p.open('rb') as src, path.open('xb') as dst:
            shutil.copyfileobj(src,dst)
        require(sha(path)==data['files'][rel]['sha256'], f'Input changed during copy: {p}')
    with (dest/'release.json').open('x',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2)
        f.write('\n')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest='operation',required=True)
    for mode in ('build','verify'):
        cmd = modes.add_parser(mode)
        cmd.add_argument('directory',type=Path)
        cmd.add_argument('--version',required=mode=='build')
        cmd.add_argument('--model',type=Path,help='Compare to referenced files of an unpacked runtime')
        cmd.add_argument('--strict-media',action='store_true',help='Reject unverified covers/videos')
        if mode=='build':
            cmd.add_argument('--runtime',type=Path,help='One standard model ZIP')
            for key in (*KINDS[1:],'showcase'):
                cmd.add_argument('--'+key,type=Path,action='append',default=[],
                                 help='Explicit file path, repeat as needed')
    a = cli.parse_args()
    try:
        dest = a.directory.absolute()
        if a.operation=='build':
            build(a,dest)
        verify(dest,a.version,a.model,a.strict_media)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError,
            zipfile.BadZipFile) as exc:
        cli.exit(1, f'Release check failed: {exc}\n')


if __name__=='__main__':
    main()
