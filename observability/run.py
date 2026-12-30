#!/usr/bin/env python3
"""Repeat lab04 workloads in four tracing/logging modes on disposable stacks."""
import argparse
import base64
import hashlib
import importlib.util
import json
import os
import platform
import random
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from tracing import COLLECTOR, AGENT_SHA256, agent, compress, environment, trace_summary
from results import write_report
from monitor import wait_for_samples

ROOT = Path(__file__).resolve().parent.parent
sys.path.append(str(ROOT / 'loadtests'))
spec = importlib.util.spec_from_file_location('lab04_workloads', ROOT / 'loadtests/run.py')
workloads = importlib.util.module_from_spec(spec)
spec.loader.exec_module(workloads)
MODES = ('plain', 'tracing', 'logging', 'tracing-logging')


def call(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, text=True, **kwargs)


def docker(*args, **kwargs):
    return call('docker', *args, **kwargs)


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def http(base, path, form=None):
    request = urllib.request.Request(base + path, data=None if form is None else
                                     urllib.parse.urlencode(form).encode())
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


def sessions(compose, count):
    """Complete both factors through HTTP and local SMTP, without bypassing auth."""
    app_port = compose('port', 'app', '8080', capture_output=True).stdout.strip().rsplit(':', 1)[1]
    mail_port = compose('port', 'mailpit', '8025', capture_output=True).stdout.strip().rsplit(':', 1)[1]
    api, mailbox = f'http://127.0.0.1:{app_port}/api/v1', f'http://127.0.0.1:{mail_port}'
    prepared = {}
    for n in range(1, count + 1):
        username = f'load-user-{n}'
        challenge = http(api, '/auth/login', dict(username=username, password='load-password'))
        code = None
        for message in http(mailbox, '/api/v1/messages')['messages']:
            detail = http(mailbox, '/api/v1/message/' + message['ID'])
            if f'challengeId={challenge["challengeId"]}' in detail['Text']:
                code = re.search(r'code=([0-9]{6})', detail['Text']).group(1)
                break
        if code is None:
            raise RuntimeError('2FA email missing from local SMTP mailbox')
        token = http(api, '/auth/verify', dict(challengeId=challenge['challengeId'], code=code))
        prepared[username] = token['refreshToken']
    return prepared


def wait_for_app(compose):
    port = compose('port', 'app', '8080', capture_output=True).stdout.strip().rsplit(':', 1)[1]
    identifier = compose('ps', '-aq', 'app', capture_output=True).stdout.strip()
    for _ in range(120):
        state = workloads.inspect('container', identifier)['State']
        if state['Status'] in ('exited', 'dead'):
            raise RuntimeError(f'Application exited during startup: {state["ExitCode"]}; see app.log')
        try:
            http(f'http://127.0.0.1:{port}/api/v1', '/games?page=0&size=1')
            return
        except Exception:
            time.sleep(1)
    raise RuntimeError('Application readiness timeout')


def wait_for_k6(client, folder, seconds):
    deadline = time.monotonic() + seconds
    marker = folder / 'k6-exit-code'
    while time.monotonic() < deadline:
        if marker.exists():
            return int(marker.read_text())
        if client.poll() is not None:
            raise RuntimeError(f'k6 container exited before reporting workload status: {client.returncode}')
        time.sleep(0.1)
    raise RuntimeError('k6 workload completion timeout')


def trial(folder, plan, mode, images, cpus, repeat):
    folder.mkdir(parents=True)
    project = 'lab06-' + uuid.uuid4().hex[:12]
    traced, detailed = mode in ('tracing', 'tracing-logging'), mode in ('logging', 'tracing-logging')
    env = dict(os.environ, JWT_SECRET=base64.b64encode(os.urandom(48)).decode(),
               DB_NAME='production', DB_USER='username', DB_PASSWORD='password')
    for key in ('POSTGRES_PORT', 'REDIS_PORT', 'S3_PORT', 'E2E_PORT', 'MAILPIT_PORT'):
        env[key] = '127.0.0.1:' if key != 'MAILPIT_PORT' else ''
    # Override ports completely to avoid interference with the user's development stack.
    services = {}
    memory = dict(app='1g', postgres='512m', redis='128m', seaweedfs='512m', mailpit='128m')
    for name, port in dict(app=8080, postgres=5432, redis=6379, seaweedfs=8333, mailpit=8025).items():
        services[name] = dict(image=images[name], restart='no', cpus=1,
                              cpuset=cpus.get(name, cpus['mailpit']),
                              mem_limit=memory[name], memswap_limit=memory[name],
                              pids_limit=512, ports=[f'127.0.0.1::{port}'],
                              logging=dict(driver='json-file', options={'max-size': '20m', 'max-file': '3'}))
    app_env = dict(SPRING_PROFILES_ACTIVE='lab06',
                   PUBLIC_BASE_URL='http://app:8080',
                   JAVA_TOOL_OPTIONS='-Xms256m -Xmx512m -XX:ActiveProcessorCount=1',
                   # Only session preparation sends mail. Production policy is unchanged.
                   SECURITY_AUTHENTICATION_SOURCE_REQUEST_LIMIT='10000',
                   SECURITY_AUTHENTICATION_MAIL_REQUEST_LIMIT='10000')
    if detailed:
        # Keep the application's normal logging intact; extend Web diagnostics.
        app_env.update(LOGGING_LEVEL_ORG_SPRINGFRAMEWORK_WEB='DEBUG')
    if traced:
        app_env.update(environment('http://collector:4318'))
        app_env['JAVA_TOOL_OPTIONS'] += ' -javaagent:/app/opentelemetry-javaagent.jar'
        trace_dir = folder / 'traces'
        trace_dir.mkdir()
        services['collector'] = dict(image=images['collector'], user='0:0', cpus=1,
            cpuset=cpus['collector'], mem_limit='256m', memswap_limit='256m',
            volumes=[f'{ROOT / "observability/collector.yaml"}:/etc/otelcol-contrib/config.yaml:ro',
                     f'{trace_dir}:/traces'], networks=['mynetwork'])
        services['app']['depends_on'] = {'collector': {'condition': 'service_started'}}
    services['app']['environment'] = app_env
    save(folder / 'compose.json', dict(services=services))
    # Compose !override prevents default published ports leaking into a trial.
    override = folder / 'ports.yaml'
    override.write_text('services:\n' + ''.join(
        f'  {name}:\n    ports: !override\n      - "127.0.0.1::{port}"\n'
        for name, port in dict(app=8080, postgres=5432, redis=6379, seaweedfs=8333, mailpit=8025).items()))
    def compose(*args, **kwargs):
        return docker('compose', '-p', project, '-f', ROOT / 'docker/docker-compose.yaml',
                      '-f', folder / 'compose.json', '-f', override, '--profile', 'e2e',
                      *args, env=env, **kwargs)
    record = dict(id=project, scenario=plan['name'], mode=mode, repeat=repeat,
                  plan=plan, traced=traced, extended_logging=detailed, status='running',
                  logging_overrides={key:value for key,value in app_env.items() if key.startswith('LOGGING_LEVEL_')},
                  cpu_assignment=cpus, started_utc=datetime.now(timezone.utc).isoformat(),
                  monitor_errors=[], cleanup_errors=[], diagnostic_errors=[])
    save(folder / 'run.json', record)
    monitor, client = None, None
    k6_name = project + '-k6'
    try:
        with (folder / 'startup.log').open('w') as log:
            # The main Compose also has the persistent dashboard; a trial starts
            # only its measured services and their application dependencies.
            compose('up', '-d', '--no-build', *services, stdout=log, stderr=subprocess.STDOUT)
        max_vus = max(p['vus'] for p in plan['phases'])
        wait_for_app(compose)
        workloads.seed(compose, max_vus)
        save(folder / 'sessions.json', sessions(compose, max_vus))
        docker('create', '--name', k6_name, '--network', project + '_mynetwork',
               '--entrypoint', '/bin/sh',
               '--user', f'{os.getuid()}:{os.getgid()}',
               '--cpuset-cpus', cpus['k6'], '--cpus', '1', '--memory', '512m',
               '--memory-swap', '512m', '--pids-limit', '512',
               '-v', f'{ROOT / "loadtests/scenarios.js"}:/scripts/scenarios.js:ro',
               '-v', f'{ROOT / "observability/k6-hold.sh"}:/scripts/k6-hold.sh:ro',
               '-v', f'{folder}:/results', '-v', f'{folder / "sessions.json"}:/sessions.json:ro',
               '-e', 'SESSIONS_FILE=/sessions.json', '-e', f'PLAN={json.dumps(plan)}',
               images['k6'], '/scripts/k6-hold.sh', 'k6', 'run', '--out', 'json=/results/requests.json',
               '/scripts/scenarios.js', capture_output=True)
        names = {name: compose('ps', '-q', name, capture_output=True).stdout.strip()
                 for name in services}
        names['k6'] = k6_name
        # k6 starts after the initial cgroup samples; its resource samples may be zero initially.
        save(folder / 'monitor-config.json', names)
        record['containers'] = {name: workloads.inspect('container', identifier)['Image']
                                for name, identifier in names.items()}
        monitor = subprocess.Popen([sys.executable, str(ROOT / 'observability/monitor.py'),
                                    str(folder / 'monitor-config.json'), str(folder / 'resources.jsonl')],
                                    stdout=(folder / 'monitor.log').open('w'), stderr=subprocess.STDOUT)
        for _ in range(200):
            if (folder / 'resources.ready').exists():
                break
            if monitor.poll() is not None:
                raise RuntimeError('Resource monitor did not start')
            time.sleep(0.1)
        else:
            raise RuntimeError('Resource monitor readiness timeout')
        record['measurement_start'] = time.time()
        save(folder / 'run.json', record)
        with (folder / 'k6.log').open('w') as log:
            client = subprocess.Popen(['docker', 'start', '--attach', k6_name],
                                      stdout=log, stderr=subprocess.STDOUT)
            rc = wait_for_k6(client, folder, sum(p['seconds'] for p in plan['phases']) + 120)
            record['measurement_end'] = time.time()
            if rc:
                raise RuntimeError(f'k6 failed with status {rc}; see k6.log')
            wait_for_samples(monitor, folder / 'resources.jsonl', record['measurement_end'],
                             {*names, 'monitor'})
            # Shut the monitor down before any measured container loses its cgroup.
            monitor.terminate()
            monitor.wait(timeout=20)
            if monitor.returncode:
                raise RuntimeError(f'Resource monitor failed with status {monitor.returncode}')
            (folder / 'k6-release').touch()
            rc = client.wait(timeout=15)
        record['final_resource_samples'] = 'captured-before-container-shutdown'
        print(f'ЛР6: {folder.name}: k6 завершён, конечные отсчёты ресурсов сохранены', flush=True)
        state = workloads.inspect('container', k6_name)['State']
        if rc or state['ExitCode'] or state.get('OOMKilled'):
            raise RuntimeError(f'k6 failed with status {state["ExitCode"]}')
        summary = json.loads((folder / 'k6-summary.json').read_text())
        failures = summary['metrics']['unexpected_failure']['values']['rate']
        record['performance_sla_passed'] = failures <= 0.01
        # Stress overload may violate the SLA; retain those measurements for comparison.
        if failures >= .99:
            raise RuntimeError(f'HTTP workload did not execute correctly: {failures:.2%} failures')
        # Flush exporters after the final samples, outside the measured interval.
        compose('stop', '-t', '20', 'app', capture_output=True)
        if traced:
            compose('stop', '-t', '10', 'collector', capture_output=True)
            record['tracing'] = trace_summary(folder / 'traces/traces.jsonl')
            if not record['tracing']['spans']:
                raise RuntimeError('Tracing enabled but no spans exported')
            record['tracing']['uncompressed_bytes'] = (folder / 'traces/traces.jsonl').stat().st_size
            compress(folder / 'traces/traces.jsonl')
        record['status'] = 'completed'
    except BaseException as failure:
        record.update(status='failed', error=str(failure))
        raise
    finally:
        if monitor:
            if monitor.poll() is None:
                monitor.terminate()
            try:
                monitor.wait(timeout=20)
            except subprocess.TimeoutExpired:
                monitor.kill()
                monitor.wait()
            if monitor.returncode:
                record['monitor_errors'].append(f'Monitor exit code {monitor.returncode}')
        if client and client.poll() is None:
            client.terminate()
            client.wait(timeout=15)
        for name in services:
            try:
                result = compose('logs', '--no-color', name, capture_output=True)
                (folder / f'{name}.log').write_text(result.stdout + result.stderr)
            except Exception as failure:
                record['diagnostic_errors'].append(f'{name}: {failure}')
        try:
            docker('rm', '-f', '-v', k6_name, capture_output=True)
        except subprocess.CalledProcessError:
            pass
        try:
            compose('down', '--volumes', '--remove-orphans', capture_output=True)
            for args in [('ps', '-aq'), ('volume', 'ls', '-q'), ('network', 'ls', '-q')]:
                if docker(*args, '--filter', f'label=com.docker.compose.project={project}',
                          capture_output=True).stdout.strip():
                    record['cleanup_errors'].append(f'Resources remain: {args[0]}')
        except Exception as failure:
            record['cleanup_errors'].append(str(failure))
        (folder / 'sessions.json').unlink(missing_ok=True)
        if record['cleanup_errors'] or record['monitor_errors'] or record['diagnostic_errors']:
            record['status'] = 'failed'
        save(folder / 'run.json', record)
        if record['status'] != 'completed':
            details = [record.get('error', ''), *record['monitor_errors'],
                       *record['cleanup_errors'], *record['diagnostic_errors']]
            raise RuntimeError(f'Run failed: {folder / "run.json"}; ' + '; '.join(filter(None, details)))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument('--scenario', choices=(*workloads.SCENARIOS, 'all'), default='all')
    parser.add_argument('--repeats', type=workloads.positive, default=1, help='Repeats of each scenario/mode pair')
    parser.add_argument('--normal-vus', type=workloads.positive, default=10)
    parser.add_argument('--stress-vus', type=workloads.positive, default=20, help='Concurrent users during overload')
    parser.add_argument('--ramp-vus', nargs='+', type=workloads.positive, default=[5, 10], help='Increasing user counts')
    parser.add_argument('--soak-seconds', type=workloads.positive, default=1800)
    parser.add_argument('--think-seconds', type=float, default=1)
    parser.add_argument('--sla-ms', type=float, default=1000)
    parser.add_argument('--scale', type=float, default=0.02, help='Phase duration multiplier; 1 keeps lab04 durations')
    parser.add_argument('--skip-build', action='store_true')
    parser.add_argument('--output', type=Path, default=ROOT / 'measurements/lab06', help='Persistent local raw data directory')
    parser.add_argument('--report', type=Path, default=ROOT / 'docs/lab06')
    args = parser.parse_args()
    if args.scale <= 0 or args.think_seconds <= 0 or args.sla_ms <= 0:
        parser.error('scale, think-seconds and sla-ms must be positive')
    if args.stress_vus <= args.normal_vus or args.ramp_vus != sorted(set(args.ramp_vus)):
        parser.error('stress-vus must exceed normal-vus; ramp-vus must strictly increase')
    signal.signal(signal.SIGTERM, lambda signum, frame: (_ for _ in ()).throw(KeyboardInterrupt()))
    info = json.loads(docker('info', '--format', '{{json .}}', capture_output=True).stdout)
    if info['NCPU'] < 7:
        raise RuntimeError('Configure at least 7 Docker CPUs for isolated app/services/k6/collector')
    cpus = dict(app='0', postgres='1', redis='2', seaweedfs='3', k6='4', collector='5', mailpit='6')
    if not args.skip_build:
        build_env = dict(os.environ)
        if platform.system() == 'Darwin':
            build_env['JAVA_HOME'] = subprocess.check_output(['/usr/libexec/java_home', '-v', '25'], text=True).strip()
        call(ROOT / 'gradlew', '--no-daemon', '--console=plain', 'bootJar', cwd=ROOT, env=build_env)
    jars = [p for p in (ROOT / 'build/libs').glob('*.jar') if not p.name.endswith('-plain.jar')]
    if len(jars) != 1:
        raise RuntimeError('Build exactly one bootJar before starting the experiment')
    experiment = args.output.resolve() / ('experiment-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6])
    experiment.mkdir(parents=True)
    images = dict(app='modweave-lab06:' + uuid.uuid4().hex[:12], postgres='postgres:16',
                  redis='redis:7-alpine', seaweedfs='chrislusf/seaweedfs@sha256:4e61d15fd35994cb1e43e1e553dff106794841fd9a99ade2fc8c8bfce4d7872d',
                  mailpit='axllent/mailpit:v1.27.8', k6='grafana/k6:1.3.0', collector=COLLECTOR)
    sources = workloads.source_hashes()
    for path in [*ROOT.joinpath('observability').glob('*'), ROOT / '.gitlab-ci.yml',
                 ROOT / 'scripts/lab06.sh', ROOT / 'scripts/ci-test.sh',
                 ROOT / 'scripts/ci-observability.sh', ROOT / 'scripts/test-report.py']:
        if path.is_file():
            sources[str(path.relative_to(ROOT))] = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest = dict(created_utc=datetime.now(timezone.utc).isoformat(), runs=[],
                    source_sha256=sources, agent_sha256=AGENT_SHA256,
                    host=platform.platform(), docker={key:info[key] for key in ('NCPU', 'MemTotal', 'ServerVersion')},
                    cpu_isolation='docker-vm-vcpu' if platform.system() == 'Darwin' else 'logical-cpu',
                    scale=args.scale, repeats=args.repeats, status='running')
    save(experiment / 'experiment.json', manifest)
    try:
        with tempfile.TemporaryDirectory() as context:
            context = Path(context)
            shutil.copyfile(jars[0], context / 'app.jar')
            shutil.copyfile(agent(), context / 'opentelemetry-javaagent.jar')
            shutil.copyfile(ROOT / 'observability/Dockerfile', context / 'Dockerfile')
            with (experiment / 'build.log').open('w') as log:
                docker('build', '-t', images['app'], context, stdout=log, stderr=subprocess.STDOUT)
                for name, image in images.items():
                    if name != 'app' and subprocess.run(['docker', 'image', 'inspect', image], capture_output=True).returncode:
                        docker('pull', image, stdout=log, stderr=subprocess.STDOUT)
        # Freeze image IDs so every mode executes precisely the same filesystem.
        manifest['images'] = {name:workloads.inspect('image', image)['Id'] for name, image in images.items()}
        frozen = dict(manifest['images'])
        selected = workloads.SCENARIOS if args.scenario == 'all' else (args.scenario,)
        rng = random.Random(6)
        manifest['mode_order_seed'] = 6
        for repeat in range(1, args.repeats + 1):
            for scenario in selected:
                order = list(MODES)
                rng.shuffle(order)
                for mode in order:
                    name = f'{scenario}-{repeat:02d}-{mode}'
                    manifest['runs'].append(name)
                    save(experiment / 'experiment.json', manifest)
                    print(f'ЛР6: {name} → {experiment / name}', flush=True)
                    trial(experiment / name, workloads.plan(scenario, args), mode, frozen, cpus, repeat)
        manifest['status'] = 'completed'
    except BaseException:
        manifest['status'] = 'failed'
        raise
    finally:
        manifest['finished_utc'] = datetime.now(timezone.utc).isoformat()
        save(experiment / 'experiment.json', manifest)
        summary = write_report(experiment, args.report.resolve())
        subprocess.run(['docker', 'image', 'rm', images['app']], capture_output=True)
    if summary['status'] != 'completed':
        for error in summary['errors']:
            print(f'Resource report: {error["folder"]}: {error["error"]}', file=sys.stderr, flush=True)
        raise RuntimeError('Resource report is incomplete; inspect summary.json')
    from grafana_data import export
    export(experiment, args.report.resolve())
    print(f'Отчёт: {args.report.resolve() / "index.html"}', flush=True)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, subprocess.CalledProcessError) as failure:
        raise SystemExit(str(failure))
