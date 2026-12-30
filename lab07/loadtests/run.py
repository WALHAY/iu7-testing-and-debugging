#!/usr/bin/env python3
"""Run HTTP load tests on disposable copies of the laboratory 2 stack."""
import argparse
import hashlib
import json
import os
import platform
import signal
import subprocess
import threading
import time
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

from report import write_experiment, write_report

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = ('ramp', 'stress', 'soak', 'soak10', 'soak20')


def command(*args, **kwargs):
    return subprocess.run(list(map(str, args)), check=True, text=True, **kwargs)


def docker(*args, **kwargs):
    return command('docker', *args, **kwargs)


def inspect(kind, name):
    return json.loads(docker(kind, 'inspect', name, capture_output=True).stdout)[0]


def save(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n')


def source_hashes():
    paths = [ROOT / name for name in ('build.gradle', 'settings.gradle', 'gradlew')]
    for name in ('loadtests', 'layers', 'src/main', 'sql', 'docker', 'gradle'):
        paths.extend((ROOT / name).rglob('*'))
    return {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in paths if p.is_file() and not any(part in ('build', '__pycache__', '.gradle') for part in p.parts)}


def plan(name, args):
    phases = [dict(name='warmup', seconds=30, vus=5)]
    if name == 'ramp':
        for vus in args.ramp_vus:
            phases.extend([dict(name=f'ramp-{vus}', seconds=10, vus=vus),
                           dict(name=f'hold-{vus}', seconds=60, vus=vus)])
    elif name == 'stress':
        phases.extend([dict(name='normal-ramp', seconds=10, vus=args.normal_vus),
                       dict(name='baseline', seconds=120, vus=args.normal_vus),
                       dict(name='spike', seconds=5, vus=args.stress_vus),
                       dict(name='overload', seconds=120, vus=args.stress_vus),
                       dict(name='return', seconds=5, vus=args.normal_vus),
                       dict(name='recovery', seconds=300, vus=args.normal_vus)])
    else:
        phases.extend([dict(name='normal-ramp', seconds=10, vus=args.normal_vus),
                       dict(name='steady', seconds=args.soak_seconds, vus=args.normal_vus)])
    for p in phases:
        p['seconds'] = max(5, round(p['seconds'] * args.scale))
    return dict(name=name, phases=phases, error_percent={'soak10': 10, 'soak20': 20}.get(name, 0),
                think_seconds=args.think_seconds, scale=args.scale,
                sla_ms=args.sla_ms, max_failure_rate=0.01, minimum_samples=200,
                bucket_seconds=10 if args.scale == 1 else 2)


def cpu_groups(info):
    """Use physical cores on Linux and Docker VM virtual CPUs on macOS."""
    if info['OSType'] != 'linux':
        raise ValueError('Use Docker with Linux containers')
    components = ('app', 'postgres', 'redis', 'seaweedfs', 'k6', 'monitor')
    system = platform.system()
    if system == 'Darwin':
        if info['NCPU'] < 5:
            raise ValueError('На macOS нужно минимум 5 виртуальных CPU в Docker; увеличьте CPU в настройках Resources.')
        cpus = {name: str(cpu) for cpu, name in enumerate(components[:-1])}
        # The macOS monitor runs outside the VM; its host CPU cannot be pinned.
        cpus['monitor'] = None
        return cpus
    if system != 'Linux':
        raise ValueError('Load tests support Linux and macOS hosts')
    allowed = os.sched_getaffinity(0)
    groups = {}
    for cpu in sorted(allowed):
        folder = Path(f'/sys/devices/system/cpu/cpu{cpu}/topology')
        key = (folder.joinpath('physical_package_id').read_text().strip(),
               folder.joinpath('core_id').read_text().strip())
        groups.setdefault(key, []).append(cpu)
    if len(groups) < 6:
        raise ValueError('Нужно минимум 6 физических ядер для разделения четырёх сервисов, k6 и мониторинга.')
    cpus = dict(zip(components, [','.join(map(str, group)) for group in list(groups.values())[:6]]))
    if info['NCPU'] <= max(int(cpu) for group in cpus.values() for cpu in group.split(',')):
        raise ValueError('Use a local Linux Docker host matching the detected physical CPUs')
    return cpus


def quantity(value):
    import re
    number, unit = re.fullmatch(r'\s*([\d.]+)\s*([a-zA-Z]*)\s*', value).groups()
    units = {'B': 1, 'kB': 1000, 'KB': 1000, 'MB': 1000**2, 'GB': 1000**3,
             'TB': 1000**4, 'KiB': 1024, 'MiB': 1024**2, 'GiB': 1024**3, 'TiB': 1024**4}
    return float(number) * units[unit]


def monitor(stop, names, output, errors):
    previous = {}
    with output.open('w') as stream:
        while not stop.is_set():
            try:
                rows = docker('stats', '--no-stream', '--format', '{{json .}}', *names.values(),
                              capture_output=True, timeout=15).stdout.splitlines()
                now = time.time()
                by_name = {v: k for k, v in names.items()}
                for raw in rows:
                    row = json.loads(raw)
                    read, write = map(quantity, row['BlockIO'].split('/'))
                    component = by_name[row['Name']]
                    record = dict(time=now, component=component,
                                  cpu_percent=float(row['CPUPerc'].rstrip('%')),
                                  ram_bytes=quantity(row['MemUsage'].split('/')[0]),
                                  disk_read_bytes=read, disk_write_bytes=write)
                    if component in previous:
                        before = previous[component]
                        dt = now - before['time']
                        for direction in ('read', 'write'):
                            key = f'disk_{direction}_bytes'
                            record[f'disk_{direction}_bytes_per_second'] = max(0, record[key] - before[key]) / dt
                    previous[component] = record
                    stream.write(json.dumps(record) + '\n')
                stream.flush()
            except Exception as failure:
                errors.append(str(failure))
            stop.wait(2)


def seed(compose, max_vus):
    # BCrypt once through the real registration API; reuse the hash for isolated test users.
    port = compose('port', 'app', '8080', capture_output=True).stdout.strip().split(':')[-1]
    base = f'http://127.0.0.1:{port}/api/v1'
    for _ in range(120):
        try:
            with urllib.request.urlopen(base + '/games?page=0&size=1', timeout=2):
                break
        except Exception:
            time.sleep(2)
    else:
        raise RuntimeError('API did not become ready in 240 seconds')
    data = b'username=load-owner&name=Load+Owner&email=owner%40example.test&password=load-password'
    with urllib.request.urlopen(urllib.request.Request(base + '/users', data=data), timeout=15) as response:
        if json.load(response)['username'] != 'load-owner':
            raise RuntimeError('Unexpected registration response')
    sql = f"""
INSERT INTO modweave.users(username, name, email, password, register_date)
SELECT 'load-user-' || n, 'Load User', 'user' || n || '@example.test', password, '2026-01-01'
FROM modweave.users CROSS JOIN generate_series(1, {max_vus}) AS n WHERE username='load-owner';
INSERT INTO modweave.games(id, name, description, image_path)
SELECT 'load-game-' || n, 'Load Game ' || n, repeat('Game description ', 20), 'images/load.png'
FROM generate_series(1,10) AS n;
INSERT INTO modweave.mods(id, name, description, image_path, creation_date, game_id, publisher_id)
SELECT 'load-mod-' || n, 'Load Mod ' || lpad(n::text,4,'0'), repeat('Mod description ',100),
       'images/load.png', '2026-01-01', 'load-game-' || (1 + n % 10), 'load-owner'
FROM generate_series(1,1000) AS n;
INSERT INTO modweave.mod_versions(id, name, changes, upload_date, status, mod_id)
SELECT md5('load-version-' || n)::uuid, '1.0', 'Initial version', '2026-01-01', 'APPROVED',
       'load-mod-' || n FROM generate_series(1,1000) AS n;
ANALYZE;
"""
    compose('exec', '-T', 'postgres', 'psql', '-v', 'ON_ERROR_STOP=1', '-U', 'username',
            '-d', 'production', input=sql, capture_output=True)


def run_trial(folder, workload, images, cpus, number):
    folder.mkdir(parents=True)
    token = 'lab04-' + uuid.uuid4().hex[:12]
    services = ('app', 'postgres', 'redis', 'seaweedfs')
    memory = dict(app='1g', postgres='512m', redis='128m', seaweedfs='512m', k6='512m')
    tags = {service: f'{token}:{service}' for service in (*services, 'k6')}
    override = dict(services={})
    for service in services:
        config = dict(image=tags[service], cpuset=cpus[service], cpus=1, mem_limit=memory[service],
                      memswap_limit=memory[service], pids_limit=512,
                      logging=dict(driver='json-file', options={'max-size': '10m', 'max-file': '2'}))
        if service == 'app':
            config.update(restart='no', environment=dict(
                SPRING_PROFILES_ACTIVE='test', JAVA_TOOL_OPTIONS='-Xms256m -Xmx512m -XX:ActiveProcessorCount=1',
                LOGGING_LEVEL_GIT_WALHAY_MODWEAVE='WARN', LOGGING_LEVEL_ROOT='WARN'))
        override['services'][service] = config
    save(folder / 'compose.json', override)
    env = dict(os.environ, DB_NAME='production', DB_USER='username', DB_PASSWORD='password')
    # Original Compose adds the final colon before the container port.
    for key in ('POSTGRES_PORT', 'REDIS_PORT', 'S3_PORT', 'E2E_PORT'):
        env[key] = '127.0.0.1:'
    def compose(*args, **kwargs):
        return docker('compose', '-p', token, '-f', ROOT / 'docker/docker-compose.yaml',
                      '-f', folder / 'compose.json', '--profile', 'e2e', *args, env=env, **kwargs)
    record = dict(run_id=token, repetition=number, plan=workload,
                  started_utc=datetime.now(timezone.utc).isoformat(), containers={}, monitor_errors=[],
                  cpu_assignment=cpus,
                  cpu_isolation='host-physical-core' if cpus['monitor'] is not None else 'docker-vm-vcpu',
                  status='running')
    save(folder / 'run.json', record)
    stop, thread, client = threading.Event(), None, None
    try:
        with (folder / 'build.log').open('w') as log:
            for service, base in images.items():
                docker('build', '-f', ROOT / 'loadtests/Dockerfile.trial',
                       '--build-arg', f'BASE_IMAGE={base}', '--build-arg', f'RUN_ID={token}',
                       '-t', tags[service], ROOT / 'loadtests', stdout=log, stderr=subprocess.STDOUT)
                if inspect('image', tags[service])['RootFS'] != inspect('image', base)['RootFS']:
                    raise RuntimeError('Trial filesystem differs from frozen base image')
        with (folder / 'startup.log').open('w') as log:
            compose('up', '-d', '--no-build', *services, stdout=log, stderr=subprocess.STDOUT)
        seed(compose, max(p['vus'] for p in workload['phases']))
        names = {service: compose('ps', '-q', service, capture_output=True).stdout.strip() for service in services}
        # Mount only this run's results; this dedicated test image can write them as the host user.
        docker('create', '--name', token + '-k6', '--user', f'{os.getuid()}:{os.getgid()}',
               '--network', token + '_mynetwork', '--cpuset-cpus', cpus['k6'], '--cpus', '1',
               '--memory', memory['k6'], '--memory-swap', memory['k6'], '--pids-limit', '512',
               '-v', f'{folder.parent / "scenarios.js"}:/scripts/scenarios.js:ro',
               '-v', f'{folder}:/results', '-e', f'PLAN={json.dumps(workload)}',
               tags['k6'], 'run', '--out', 'json=/results/requests.json', '/scripts/scenarios.js',
               capture_output=True)
        names['k6'] = token + '-k6'
        for service, name in names.items():
            config = inspect('container', name)
            names[service] = config['Name'].lstrip('/')
            record['containers'][service] = dict(image_id=config['Image'],
                limits={key: config['HostConfig'][key] for key in
                        ('CpusetCpus', 'NanoCpus', 'Memory', 'MemorySwap', 'PidsLimit')})
        record['measurement_start'] = time.time()
        save(folder / 'run.json', record)
        thread = threading.Thread(target=monitor, args=(stop, names, folder / 'resources.jsonl',
                                                        record['monitor_errors']), daemon=True)
        thread.start()
        with (folder / 'k6.log').open('w') as log:
            client = subprocess.Popen(['docker', 'start', '--attach', token + '-k6'],
                                      stdout=log, stderr=subprocess.STDOUT, text=True)
            rc = client.wait()
            state = inspect('container', token + '-k6')['State']
            record['k6_exit_code'] = state['ExitCode']
            if rc or state['ExitCode']:
                raise RuntimeError(f'k6 failed: {state}; see k6.log')
        record['status'] = 'completed'
    except BaseException as failure:
        record.update(status='failed', error=str(failure))
        raise
    finally:
        stop.set()
        if thread:
            thread.join(timeout=20)
        record['measurement_end'] = time.time()
        if (folder / 'resources.jsonl').exists():
            counts = {}
            for line in (folder / 'resources.jsonl').read_text().splitlines():
                component = json.loads(line)['component']
                counts[component] = counts.get(component, 0) + 1
            if any(counts.get(component, 0) < 2 for component in (*services, 'k6')):
                record['monitor_errors'].append('Need at least two resource samples for every component')
        cleanup_errors = []
        if client and client.poll() is None:
            try:
                client.terminate()
                client.wait(timeout=10)
            except Exception as failure:
                cleanup_errors.append(str(failure))
        # Save diagnostics even for an interrupted or unsuccessful run.
        for service in services:
            result = subprocess.run(['docker', 'compose', '-p', token, '-f', str(ROOT / 'docker/docker-compose.yaml'),
                                     '-f', str(folder / 'compose.json'), '--profile', 'e2e', 'logs', '--no-color', service],
                                    env=env, capture_output=True, text=True)
            (folder / f'{service}.log').write_text(result.stdout + result.stderr)
        if subprocess.run(['docker', 'container', 'inspect', token + '-k6'], capture_output=True).returncode == 0:
            try:
                docker('rm', '-f', '-v', token + '-k6', capture_output=True)
            except Exception as failure:
                cleanup_errors.append(str(failure))
        try:
            compose('down', '--volumes', '--remove-orphans', capture_output=True)
            for kind, args in (('container', ['ps', '-aq']), ('volume', ['volume', 'ls', '-q']),
                               ('network', ['network', 'ls', '-q'])):
                left = docker(*args, '--filter', f'label=com.docker.compose.project={token}', capture_output=True).stdout.strip()
                if left:
                    cleanup_errors.append(f'Remaining {kind}: {left}')
        except Exception as failure:
            cleanup_errors.append(str(failure))
        for tag in tags.values():
            if subprocess.run(['docker', 'image', 'inspect', tag], capture_output=True).returncode == 0:
                try:
                    docker('image', 'rm', tag, capture_output=True)
                except Exception as failure:
                    cleanup_errors.append(str(failure))
        record['cleanup_errors'] = cleanup_errors
        if cleanup_errors or record['monitor_errors']:
            record['status'] = 'failed'
        save(folder / 'run.json', record)
        if (folder / 'requests.json').exists():
            write_report(folder)
        if record['status'] != 'completed':
            raise RuntimeError(f'Run incomplete: {folder / "run.json"}')


def positive(value):
    result = int(value)
    if result < 1:
        raise argparse.ArgumentTypeError('must be positive')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', choices=(*SCENARIOS, 'all'), default='all')
    parser.add_argument('--repeats', type=positive, default=3)
    parser.add_argument('--normal-vus', type=positive, default=10)
    parser.add_argument('--stress-vus', type=positive, default=300)
    parser.add_argument('--ramp-vus', nargs='+', type=positive, default=[5, 10, 20, 40, 80, 160])
    parser.add_argument('--soak-seconds', type=positive, default=1800)
    parser.add_argument('--think-seconds', type=float, default=1)
    parser.add_argument('--sla-ms', type=float, default=1000)
    parser.add_argument('--scale', type=float, default=1, help='Short runs check wiring only; use 1 for measurements')
    parser.add_argument('--output', type=Path, default=ROOT / 'build/lab04')
    args = parser.parse_args()
    if args.scale <= 0 or args.think_seconds <= 0 or args.sla_ms <= 0:
        parser.error('scale, think-seconds and sla-ms must be positive')
    if args.stress_vus <= args.normal_vus or args.ramp_vus != sorted(set(args.ramp_vus)):
        parser.error('stress-vus must exceed normal-vus; ramp-vus must strictly increase')
    def interrupted(signum, frame):
        raise KeyboardInterrupt(f'Signal {signum}')
    signal.signal(signal.SIGTERM, interrupted)
    info = json.loads(docker('info', '--format', '{{json .}}', capture_output=True).stdout)
    cpus = cpu_groups(info)
    if cpus['monitor'] is not None:
        os.sched_setaffinity(0, set(map(int, cpus['monitor'].split(','))))
    else:
        print('macOS: сервисы и k6 закреплены за виртуальными CPU Docker; мониторинг на хосте без CPU affinity.', flush=True)
    experiment = args.output.resolve() / ('experiment-' + datetime.now().strftime('%Y%m%d-%H%M%S') + '-' + uuid.uuid4().hex[:6])
    experiment.mkdir(parents=True)
    compose_config = json.loads(docker('compose', '-f', ROOT / 'docker/docker-compose.yaml',
                                      '--profile', 'e2e', 'config', '--format', 'json', capture_output=True).stdout)
    sources = source_hashes()
    shutil_source = ROOT / 'loadtests/scenarios.js'
    (experiment / 'scenarios.js').write_bytes(shutil_source.read_bytes())
    prefix = 'lab04-base-' + uuid.uuid4().hex[:12]
    images = dict(app=prefix + ':app')
    manifest = dict(created_utc=datetime.now(timezone.utc).isoformat(), host=platform.platform(),
                    docker={k: info[k] for k in ('ServerVersion', 'NCPU', 'MemTotal', 'KernelVersion',
                                                'Architecture', 'OperatingSystem')},
                    cpu_assignment=cpus,
                    cpu_isolation='host-physical-core' if cpus['monitor'] is not None else 'docker-vm-vcpu',
                    source_sha256=sources, images={}, runs=[])
    save(experiment / 'experiment.json', manifest)
    try:
        print(f'Сборка стенда: {experiment / "build.log"}', flush=True)
        with (experiment / 'build.log').open('w') as log:
            docker('build', '-f', ROOT / 'docker/app/Dockerfile', '-t', images['app'], ROOT,
                   stdout=log, stderr=subprocess.STDOUT)
            for service, reference in [*( (s, compose_config['services'][s]['image'])
                                         for s in ('postgres', 'redis', 'seaweedfs')), ('k6', 'grafana/k6:1.3.0')]:
                if subprocess.run(['docker', 'image', 'inspect', reference], capture_output=True).returncode:
                    docker('pull', reference, stdout=log, stderr=subprocess.STDOUT)
                images[service] = prefix + ':' + service
                docker('tag', reference, images[service])
        if source_hashes() != sources:
            raise RuntimeError('Исходники изменились во время сборки; запустите новый эксперимент.')
        for service, reference in images.items():
            image = inspect('image', reference)
            manifest['images'][service] = dict(id=image['Id'], layers=image['RootFS']['Layers'],
                                               repo_digests=image.get('RepoDigests', []))
        selected = SCENARIOS if args.scenario == 'all' else (args.scenario,)
        for number in range(1, args.repeats + 1):
            for name in selected:
                folder = experiment / f'{name}-{number:02d}'
                manifest['runs'].append(folder.name)
                save(experiment / 'experiment.json', manifest)
                print(f'{name}, повтор {number}: {folder}', flush=True)
                run_trial(folder, plan(name, args), images, cpus, number)
        print(f'Готово. Отчёты index.html: {experiment}', flush=True)
    finally:
        save(experiment / 'experiment.json', manifest)
        for reference in images.values():
            subprocess.run(['docker', 'image', 'rm', reference], capture_output=True)
        write_experiment(experiment)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, subprocess.CalledProcessError) as failure:
        raise SystemExit(str(failure))
