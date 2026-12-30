"""Initialize the main Compose Grafana with optional laboratory measurements."""
import argparse
import hashlib
import json
import os
import secrets
import urllib.parse
import urllib.error
from pathlib import Path

from grafana import import_metrics, import_traces, request, wait
from grafana_data import trace_dashboard


def prepare_state(state):
    dashboards = state / 'dashboards'
    dashboards.mkdir(parents=True, exist_ok=True)
    secret = state / 'admin-password'
    if not secret.exists():
        temporary = state / 'admin-password.tmp'
        temporary.write_text(secrets.token_urlsafe(32))
        temporary.replace(secret)
    # Grafana's image runs as UID 472; no administrator password is committed.
    if os.geteuid() == 0:
        os.chown(secret, 472, 472)
    secret.chmod(0o400)
    return dashboards


def prepare(dataset, state):
    info = json.loads((dataset / 'grafana-data.json').read_text())
    board = json.loads((dataset / 'grafana/dashboard.json').read_text())
    dashboards = prepare_state(state)
    board['links'] = [dict(title='Трассы в Grafana Tempo', type='link',
                           url='/d/modweave-lab06-traces', targetBlank=True)]
    (dashboards / 'dashboard.json').write_text(json.dumps(board, ensure_ascii=False, indent=2)+'\n')
    traces = trace_dashboard(info)
    traces['links'] = [dict(title='Графики ресурсов', type='link', url='/d/modweave-lab06')]
    (dashboards / 'traces.json').write_text(json.dumps(traces, ensure_ascii=False, indent=2)+'\n')
    return info


def metrics_present(vm, info):
    query = 'lab06_summary_cpu_per_1000{experiment='+json.dumps(info['experiment'])+'}'
    url = vm+'/api/v1/query?'+urllib.parse.urlencode(dict(
        query=query, time=info['anchor']+info['duration']))
    return bool(request(url).get('data', {}).get('result'))


def traces_present(tempo, info):
    identifiers = [entry.get('example_trace_id') or entry['trace_ids'][0]
                   for entry in info['traces'].values()]
    if not identifiers:
        return False
    for identifier in identifiers:
        try:
            if not request(tempo+'/api/traces/'+identifier, headers={'Accept': 'application/json'}):
                return False
        except urllib.error.HTTPError as failure:
            if failure.code == 404:
                return False
            raise
    return True


def initialize(dataset, state, vm, tempo, otlp):
    if not (dataset / 'grafana-data.json').is_file():
        home = prepare_state(state) / 'dashboard.json'
        if not home.exists():
            board = dict(uid='modweave-lab06', title='ЛР6 · ModWeave', schemaVersion=41,
                         version=1, editable=False, panels=[],
                         description='Создайте отчёт командой ./scripts/lab06.sh.')
            home.write_text(json.dumps(board, ensure_ascii=False, indent=2) + '\n')
        print(f'No saved Grafana measurements in {dataset}.', flush=True)
        return

    info = prepare(dataset, state)
    wait(vm+'/health')
    wait(tempo+'/ready')
    files = ['metrics.prom.gz', 'monitoring-metrics.prom.gz', 'trace-samples.jsonl.gz']
    hashes = {name: hashlib.sha256((dataset/name).read_bytes()).hexdigest() for name in files}
    marker = state / 'imported.json'
    try:
        previous = json.loads(marker.read_text()) if marker.exists() else {}
    except ValueError:
        previous = {}
    unchanged = previous.get('experiment') == info['experiment'] and previous.get('sha256') == hashes
    if not unchanged or not metrics_present(vm, info):
        for name in files[:2]:
            import_metrics(vm, dataset/name)
    if not unchanged or not traces_present(tempo, info):
        import_traces(otlp, dataset/'trace-samples.jsonl.gz')
    temporary = state / 'imported.json.tmp'
    temporary.write_text(json.dumps(dict(experiment=info['experiment'], sha256=hashes), indent=2)+'\n')
    temporary.replace(marker)
    print(f'Grafana Compose data ready: {info["experiment"]}; {len(info["traces"])} traced runs.', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('state', type=Path)
    args = parser.parse_args()
    dataset = Path(os.environ.get('LAB06_GRAFANA_DATASET') or args.dataset)
    initialize(dataset, args.state,
               os.environ.get('VICTORIAMETRICS_URL', 'http://victoriametrics:8428'),
               os.environ.get('TEMPO_URL', 'http://tempo:3200'),
               os.environ.get('TEMPO_OTLP_URL', 'http://tempo:4318'))
