"""Pinned OpenTelemetry agent and portable OTLP JSON artifacts."""
import argparse
import gzip
import hashlib
import json
import subprocess
import shutil
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
AGENT_VERSION = '2.33.1'
AGENT_SHA256 = 'e43a270df53c6f423e0ab157be9c27ccc01d5dc3232e162fe54777573db2f149'
COLLECTOR = ('otel/opentelemetry-collector-contrib:0.139.0@'
             'sha256:faf125d656fa47cea568b2f3b4494efd2525083bc75c1e96038bc23f05cd68fd')


def agent():
    target = ROOT / 'build/lab06-tooling/opentelemetry-javaagent.jar'
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == AGENT_SHA256:
        return target
    url = (f'https://repo.maven.apache.org/maven2/io/opentelemetry/javaagent/'
           f'opentelemetry-javaagent/{AGENT_VERSION}/opentelemetry-javaagent-{AGENT_VERSION}.jar')
    data = urllib.request.urlopen(url, timeout=60).read()
    if hashlib.sha256(data).hexdigest() != AGENT_SHA256:
        raise RuntimeError('OpenTelemetry agent checksum mismatch')
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix('.tmp')
    temporary.write_bytes(data)
    temporary.replace(target)
    return target


def environment(endpoint, service='modweave'):
    return dict(OTEL_SERVICE_NAME=service, OTEL_TRACES_EXPORTER='otlp',
                OTEL_EXPORTER_OTLP_PROTOCOL='http/protobuf',
                OTEL_EXPORTER_OTLP_ENDPOINT=endpoint,
                OTEL_TRACES_SAMPLER='always_on', OTEL_METRICS_EXPORTER='none',
                OTEL_LOGS_EXPORTER='none', OTEL_BSP_SCHEDULE_DELAY='1000',
                OTEL_INSTRUMENTATION_JDBC_STATEMENT_SANITIZER_ENABLED='true')


def spans(path):
    if not path.exists():
        path = path.with_suffix(path.suffix + '.gz')
    if not path.exists():
        return
    opener = gzip.open if path.suffix == '.gz' else open
    with opener(path, 'rt') as stream:
        for line in stream:
            if not line.strip():
                continue
            payload = json.loads(line)
            for resource in payload.get('resourceSpans', []):
                for scope in resource.get('scopeSpans', []):
                    yield from scope.get('spans', [])


def compress(path):
    target = path.with_suffix(path.suffix + '.gz')
    with path.open('rb') as source, target.open('wb') as destination:
        with gzip.GzipFile(fileobj=destination, mode='wb', filename='', mtime=0, compresslevel=1) as archive:
            shutil.copyfileobj(source, archive)
    path.unlink()
    return target


def trace_summary(path):
    count, trace_ids, names, errors = 0, set(), {}, 0
    for span in spans(path):
        count += 1
        trace_ids.add(span['traceId'])
        names[span['name']] = names.get(span['name'], 0) + 1
        errors += span.get('status', {}).get('code') == 2
    return dict(spans=count, traces=len(trace_ids), error_spans=errors, names=names)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('agent')
    start = commands.add_parser('start')
    start.add_argument('folder', type=Path)
    start.add_argument('name')
    start.add_argument('label')
    check = commands.add_parser('check')
    check.add_argument('folder', type=Path)
    args = parser.parse_args()
    if args.command == 'agent':
        print(agent())
    elif args.command == 'start':
        agent()
        folder = args.folder.resolve()
        folder.mkdir(parents=True, exist_ok=True)
        network = args.name + '-network'
        subprocess.run(['docker', 'network', 'create', '--label', args.label, network],
                       check=True, stdout=subprocess.DEVNULL)
        subprocess.run(['docker', 'run', '-d', '--name', args.name, '--label', args.label,
                        '--network', network,
                        '--user', '0:0', '--memory', '256m', '--cpus', '1',
                        '-p', '127.0.0.1::4318',
                        '-v', f'{ROOT / "observability/collector.yaml"}:/etc/otelcol-contrib/config.yaml:ro',
                        '-v', f'{folder}:/traces', COLLECTOR], check=True, stdout=subprocess.DEVNULL)
        port = subprocess.check_output(['docker', 'port', args.name, '4318'], text=True).strip().rsplit(':', 1)[1]
        (folder / 'endpoint').write_text(f'http://{args.name}:4318')
        (folder / 'host-endpoint').write_text(f'http://127.0.0.1:{port}')
        (folder / 'network').write_text(network)
    else:
        result = trace_summary(args.folder / 'traces.jsonl')
        (args.folder / 'summary.json').write_text(json.dumps(result, indent=2) + '\n')
        if not result['spans']:
            raise SystemExit('No OpenTelemetry spans collected')
        if (args.folder / 'traces.jsonl').exists():
            compress(args.folder / 'traces.jsonl')
        print(f'OpenTelemetry: {result["traces"]} traces, {result["spans"]} spans')


if __name__ == '__main__':
    main()
