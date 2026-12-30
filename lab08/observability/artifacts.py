"""Keep full CI measurements outside git clean and publish small diagnostics."""
import argparse
import hashlib
import json
import os
import shutil
import tarfile
import tempfile
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG_TAIL_BYTES = 16 * 1024
DIAGNOSTIC_JSON = {'experiment.json', 'run.json', 'resources.summary.json',
                   'resources.checkpoint.json', 'k6-summary.json', 'monitor-config.json'}


def digest(stream):
    checksum = hashlib.sha256()
    while chunk := stream.read(1024 * 1024):
        checksum.update(chunk)
    return checksum.hexdigest()


def file_digest(path):
    with path.open('rb') as stream:
        return digest(stream)


def default_destination():
    configured = os.environ.get('LAB06_RAW_ARCHIVE_DIR')
    if configured:
        return Path(configured).expanduser().resolve()
    if os.environ.get('CI_BUILDS_DIR'):
        # Shell-runner checkouts live below builds/, which git clean may erase.
        return Path(os.environ['CI_BUILDS_DIR']).resolve().parent / 'measurements/lab06/ci'
    return ROOT / 'measurements/lab06/ci'


def diagnostics(stage):
    output = stage / 'diagnostics'
    if output.exists():
        shutil.rmtree(output)
    for source in sorted((stage / 'raw').rglob('*')):
        if not source.is_file() or source.is_symlink():
            continue
        relative = source.relative_to(stage / 'raw')
        if source.name in DIAGNOSTIC_JSON:
            target = output / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        elif source.suffix == '.log':
            target = output / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open('rb') as stream:
                size = source.stat().st_size
                stream.seek(max(0, size - LOG_TAIL_BYTES))
                tail = stream.read()
            prefix = b'[Last 16 KiB; complete log is in the raw archive]\n' if size > LOG_TAIL_BYTES else b''
            target.write_bytes(prefix + tail)


def write_manifest(stage, manifest):
    contents = json.dumps(manifest, ensure_ascii=False, indent=2) + '\n'
    (stage / 'raw-archive.json').write_text(contents)
    if (stage / 'report').is_dir():
        (stage / 'report/raw-archive.json').write_text(contents)


def preserve(stage, destination=None):
    stage = stage.resolve()
    destination = (destination or default_destination()).resolve()
    project = Path(os.environ.get('CI_PROJECT_DIR', ROOT)).resolve()
    if destination.is_relative_to(stage) or (os.environ.get('CI') and destination.is_relative_to(project)):
        raise ValueError('Raw archive directory must be outside the CI checkout and artifact directory')
    diagnostics(stage)
    sources = sorted((stage / 'raw').rglob('*'))
    manifest = dict(status='no-data', run_id=stage.parent.name, files=[])
    if not sources:
        write_manifest(stage, manifest)
        return manifest
    destination.mkdir(parents=True, exist_ok=True, mode=0o700)
    identifier = os.environ.get('CI_JOB_ID', uuid.uuid4().hex[:12])
    filename = f'pipeline-{stage.parent.name}-job-{identifier}.tar.gz'
    target = destination / filename
    if target.exists():
        # Preserve earlier attempts even when a local run reuses a run ID.
        target = destination / f'{target.stem}-{uuid.uuid4().hex[:12]}.tar.gz'
    manifest.update(status='archiving', path=str(target))
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination, prefix='.raw-', delete=False) as stream:
            temporary = Path(stream.name)
            with tarfile.open(fileobj=stream, mode='w:gz', compresslevel=1) as archive:
                for source in sources:
                    if source.is_symlink():
                        raise ValueError(f'Symlinks are not supported in raw measurements: {source}')
                    relative = source.relative_to(stage / 'raw').as_posix()
                    archive.add(source, arcname=relative, recursive=False)
                    if source.is_file():
                        manifest['files'].append(dict(path=relative, bytes=source.stat().st_size,
                                                      sha256=file_digest(source)))
        manifest.update(status='preserved', bytes=temporary.stat().st_size,
                        raw_bytes=sum(item['bytes'] for item in manifest['files']),
                        sha256=file_digest(temporary))
        temporary.replace(target)
    except BaseException as failure:
        manifest.update(status='failed', error=str(failure))
        write_manifest(stage, manifest)
        raise
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
    write_manifest(stage, manifest)
    return manifest


def verify(manifest_path):
    manifest = json.loads(manifest_path.read_text())
    if manifest['status'] != 'preserved':
        raise ValueError('No preserved raw archive in this manifest')
    archive_path = Path(manifest['path'])
    if file_digest(archive_path) != manifest['sha256']:
        raise ValueError('Raw archive SHA-256 mismatch')
    expected = {item['path']: item for item in manifest['files']}
    found = set()
    with tarfile.open(archive_path, mode='r|gz') as archive:
        for member in archive:
            if member.isdir():
                continue
            if not member.isfile() or member.name in found or member.name not in expected:
                raise ValueError(f'Unexpected raw archive member: {member.name}')
            item = expected[member.name]
            if member.size != item['bytes'] or digest(archive.extractfile(member)) != item['sha256']:
                raise ValueError(f'Raw file SHA-256 mismatch: {member.name}')
            found.add(member.name)
    if found != set(expected):
        raise ValueError('Raw archive is missing files')
    return manifest


def restore(manifest_path, output):
    manifest = verify(manifest_path)
    output = output.resolve()
    if output.exists() and any(output.iterdir()):
        raise ValueError('Restore output must be empty')
    output.mkdir(parents=True, exist_ok=True)
    with tarfile.open(manifest['path'], mode='r|gz') as archive:
        for member in archive:
            target = (output / member.name).resolve()
            if not target.is_relative_to(output) or member.name.startswith('/'):
                raise ValueError(f'Unsafe raw archive path: {member.name}')
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.extractfile(member) as source, target.open('wb') as destination:
                    shutil.copyfileobj(source, destination)
            else:
                raise ValueError(f'Unsupported raw archive member: {member.name}')
    experiments = list(output.glob('*/experiment.json'))
    if len(experiments) != 1:
        raise ValueError('Need exactly one archived experiment for replay')
    return experiments[0].parent


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest='action', required=True)
    save_parser = subparsers.add_parser('preserve')
    save_parser.add_argument('stage', type=Path)
    save_parser.add_argument('--destination', type=Path)
    check_parser = subparsers.add_parser('verify')
    check_parser.add_argument('manifest', type=Path)
    restore_parser = subparsers.add_parser('restore')
    restore_parser.add_argument('manifest', type=Path)
    restore_parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.action == 'preserve':
        result = preserve(args.stage, args.destination)
        if result['status'] == 'preserved':
            print(f'Full raw measurements preserved: {result["path"]} '
                  f'({result["bytes"] / 2**20:.1f} MiB; {len(result["files"])} files)', flush=True)
        else:
            print('No raw measurements were produced', flush=True)
    elif args.action == 'verify':
        result = verify(args.manifest)
        print(f'Raw archive verified: {len(result["files"])} files, all SHA-256 checks passed')
    else:
        print(restore(args.manifest, args.output))
