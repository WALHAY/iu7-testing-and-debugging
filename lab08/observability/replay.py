"""Rebuild a CI report from verified measurements of the same workload source."""
import argparse
import hashlib
import json
from pathlib import Path

from artifacts import restore
from grafana_data import export
from results import write_report
from run import ROOT, workloads


def validate_sources(experiment):
    manifest = json.loads((experiment / 'experiment.json').read_text())
    if manifest['status'] != 'completed':
        raise ValueError('Only a completed experiment can be replayed')
    sources = workloads.source_hashes()
    for name in ('run.py', 'monitor.py', 'k6-hold.sh', 'collector.yaml', 'tracing.py', 'Dockerfile'):
        path = ROOT / 'observability' / name
        sources[str(path.relative_to(ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
    changed = [name for name, checksum in sources.items() if manifest['source_sha256'].get(name) != checksum]
    if changed:
        raise ValueError('Measurement source differs from the current workload: ' + ', '.join(changed))


def replay(archive_manifest, raw, report):
    experiment = restore(archive_manifest, raw)
    validate_sources(experiment)
    summary = write_report(experiment, report)
    if summary['status'] != 'completed':
        raise ValueError('Replayed resource report is incomplete: ' + json.dumps(summary['errors']))
    export(experiment, report)
    provenance = json.loads(archive_manifest.read_text())
    (report / 'replay.json').write_text(json.dumps(dict(
        source_pipeline=provenance['run_id'], archive=provenance['path'],
        archive_sha256=provenance['sha256'], experiment=experiment.name,
        method='reprocess-saved-measurements', measurement_source='verified-unchanged',
        postprocessing_sha256={name: hashlib.sha256((ROOT / 'observability' / name).read_bytes()).hexdigest()
                              for name in ('results.py', 'grafana_data.py', 'replay.py')},
    ), indent=2) + '\n')
    print(f'Reprocessed {len(summary["runs"])} saved runs from pipeline {provenance["run_id"]}: {report}', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--report', type=Path, required=True)
    args = parser.parse_args()
    replay(args.manifest.resolve(), args.raw.resolve(), args.report.resolve())
