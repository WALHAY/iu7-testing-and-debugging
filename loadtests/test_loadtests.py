import base64
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import report
import run


def fixture(folder, phases, events, scale=1, name='stress'):
    plan = dict(name=name, phases=phases, scale=scale, bucket_seconds=10,
                minimum_samples=200, sla_ms=1000, max_failure_rate=0.01)
    (folder / 'run.json').write_text(json.dumps(dict(run_id='fixture-only', status='completed',
                                                   plan=plan, containers={}, monitor_errors=[])))
    points = []
    def point(metric, seconds, value, tags=None):
        points.append(dict(type='Point', metric=metric, data=dict(
            time=datetime.fromtimestamp(1800000000 + seconds, timezone.utc).isoformat(),
            value=value, tags=tags or {})))
    point('scenario_elapsed_seconds', 0, 0)
    for seconds, duration, phase, invalid, outcome in events:
        point('operation_latency', seconds, duration, dict(phase=phase, operation='detail',
                                                          invalid=str(invalid).lower(), outcome=outcome))
    for second in range(sum(p['seconds'] for p in phases)):
        point('vus', second, 10)
    (folder / 'requests.json').write_text(''.join(json.dumps(p) + '\n' for p in points))


class ReportTest(unittest.TestCase):
    def test_failed_start_without_k6_keeps_diagnostics_in_experiment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, output = root / 'source', root / 'output'
            (source / 'failed-01').mkdir(parents=True)
            (source / 'experiment.json').write_text(json.dumps(dict(runs=['failed-01'])))
            (source / 'failed-01/run.json').write_text(json.dumps(dict(status='failed', error='seed failed')))
            models, pooled = report.write_experiment(source, output)
            self.assertEqual(models, [])
            self.assertEqual(pooled, {})
            self.assertIn('нет измерений k6', (output / 'index.html').read_text())
            self.assertEqual(json.loads((source / 'failed-01/run.json').read_text())['error'], 'seed failed')

    def test_separate_report_preserves_existing_files(self):
        phases = [dict(name='warmup', seconds=10, vus=5), dict(name='steady', seconds=30, vus=10)]
        with tempfile.TemporaryDirectory() as directory:
            source, output = Path(directory) / 'source', Path(directory) / 'report'
            source.mkdir()
            fixture(source, phases, [(11, 100, 'steady', False, 'success')], name='soak')
            (source / 'summary.json').write_text('old derived results must survive')
            (source / 'index.html').write_text('old report must survive')
            before = {p.name: p.read_bytes() for p in source.iterdir()}
            report.build_reports(source, output)
            self.assertEqual(before, {p.name: p.read_bytes() for p in source.iterdir()})
            result = json.loads((output / 'summary.json').read_text())
            self.assertEqual(result['latency_ms']['all']['p95'], 100)
            model = json.loads((output / 'charts.json').read_text())
            self.assertEqual(model['files']['requests.json'], '../source/requests.json')
            self.assertEqual(sum(b[2] for b in model['distributions']['all']['histogram']), 1)

    def test_resource_comparison_excludes_warmup_and_grace(self):
        phases = [dict(name='warmup', seconds=10, vus=5), dict(name='steady', seconds=30, vus=10)]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture(folder, phases, [(11, 100, 'steady', False, 'success'),
                                     (35, 200, 'steady', False, 'success')], name='soak')
            rows = [dict(time=1800000000 + second, component='app', cpu_percent=value,
                         ram_bytes=value * 1024**2)
                    for second, value in [(5, 900), (11, 20), (25, 30), (35, 40), (45, 999)]]
            (folder / 'resources.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in rows))
            result, _, _ = report.analyze(folder)
            self.assertEqual(result['resources']['app']['ram_bytes']['max'], 999 * 1024**2)
            self.assertEqual(result['measurement_resources']['app']['ram_bytes']['max'], 40 * 1024**2)
            self.assertEqual(result['steady_resources']['app']['cpu_percent']['mean'], 30)
            self.assertEqual(result['steady_analysis']['start']['resources']['app']['cpu_percent']['mean'], 20)
            self.assertEqual(result['steady_analysis']['end']['resources']['app']['cpu_percent']['mean'], 40)

    def test_warmup_and_transition_do_not_confirm_sla(self):
        phases = [dict(name='warmup', seconds=10, vus=5),
                  dict(name='normal-ramp', seconds=10, vus=10), dict(name='steady', seconds=30, vus=10)]
        events = [(start + i / 100, 100, phase, False, 'success')
                  for start, phase in [(1, 'warmup'), (11, 'normal-ramp'), (21, 'steady')]
                  for i in range(200)]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture(folder, phases, events, name='soak')
            result, _, _ = report.analyze(folder)
            self.assertEqual([p['stable'] for p in result['phases']], [None, None, True])

    def test_partial_last_window_cannot_confirm_recovery(self):
        phases = [dict(name='warmup', seconds=10, vus=5), dict(name='baseline', seconds=30, vus=10),
                  dict(name='overload', seconds=30, vus=300), dict(name='recovery', seconds=25, vus=10)]
        events = [(second + i / 20, 2500 if 40 <= second < 70 else 100,
                   'baseline' if second < 40 else 'overload' if second < 70 else 'recovery', False, 'success')
                  for second in range(10, 95) for i in range(10)]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture(folder, phases, events)
            result, _, _ = report.analyze(folder)
            self.assertTrue(result['recovery']['overload_observed'])
            self.assertFalse(result['recovery']['recovered'])

    def test_interrupted_run_does_not_add_unobserved_zero_windows(self):
        phases = [dict(name='warmup', seconds=10, vus=5), dict(name='steady', seconds=300, vus=10)]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture(folder, phases, [(11, 100, 'steady', False, 'success')], name='soak')
            record = json.loads((folder / 'run.json').read_text())
            record['status'] = 'running'
            (folder / 'run.json').write_text(json.dumps(record))
            lines = [json.loads(line) for line in (folder / 'requests.json').read_text().splitlines()]
            lines = [point for point in lines if report.timestamp(point['data']['time']) <= 1800000012]
            (folder / 'requests.json').write_text(''.join(json.dumps(point) + '\n' for point in lines))
            result, _, _ = report.analyze(folder)
            self.assertEqual(result['timeline'][-1]['end'], 12)
            self.assertEqual(result['planned_duration_seconds'], 310)
            self.assertTrue(all(p['stable'] is None for p in result['phases']))

    def test_distribution_preserves_tail_and_all_histogram_counts(self):
        from presentation import distribution
        values = [0] * 990 + [5000] * 10
        model = distribution(values)
        self.assertEqual(sum(b[2] for b in model['histogram']), len(values))
        self.assertEqual(model['histogram'][-1][2], 10)
        for p, value in model['curve']:
            self.assertAlmostEqual(value, report.quantile(values, p / 100))

    def test_percentiles_preserve_tail(self):
        self.assertEqual(report.quantile([1, 2, 3, 4], 0.5), 2.5)
        self.assertAlmostEqual(report.quantile([1] * 990 + [1000] * 10, 0.99), 10.99)
        self.assertEqual(report.summary([0, 0, 10, 20])['median'], 5)
        self.assertIsNone(report.quantile([], 0.95))

    def test_zero_rps_windows_and_expected_errors(self):
        phases = [dict(name='warmup', seconds=10, vus=5), dict(name='steady', seconds=30, vus=10)]
        events = [(1, 9999, 'warmup', False, 'success'),
                  (11, 100, 'steady', False, 'success'),
                  (12, 20, 'steady', True, 'rejected'),
                  (13, 5000, 'steady', True, 'failure')]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture(folder, phases, events, name='soak20')
            record = json.loads((folder / 'run.json').read_text())
            record['cpu_isolation'] = 'docker-vm-vcpu'
            (folder / 'run.json').write_text(json.dumps(record))
            data = report.write_report(folder)
            self.assertEqual(data['latency_ms']['all']['count'], 3)
            self.assertEqual(data['latency_ms']['all']['max'], 5000)
            self.assertEqual(data['rps']['median'], 0)
            self.assertEqual(data['rps']['min'], 0)
            self.assertAlmostEqual(data['phases'][1]['failure_rate'], 1 / 3)
            self.assertAlmostEqual(data['phases'][1]['success_rps'], 1 / 30)
            self.assertAlmostEqual(data['phases'][1]['invalid_http_fraction'], 2 / 3)
            self.assertIsNone(data['phases'][1]['stable'])
            self.assertIn('недостаточно', ' '.join(data['conclusions']))
            self.assertTrue((folder / 'index.html').is_file())
            self.assertIn('виртуальные CPU', (folder / 'index.html').read_text())
            self.assertTrue((folder / 'latency-histogram.svg').is_file())
            # Every emitted chart is valid standalone XML.
            import xml.etree.ElementTree as ET
            for path in folder.glob('*.svg'):
                ET.parse(path)

    def test_recovery_requires_three_windows_and_real_overload(self):
        phases = [dict(name='warmup', seconds=10, vus=5),
                  dict(name='baseline', seconds=30, vus=10),
                  dict(name='overload', seconds=30, vus=300),
                  dict(name='return', seconds=5, vus=10),
                  dict(name='recovery', seconds=45, vus=10)]
        events = []
        for second in range(10, 120):
            phase = 'baseline' if second < 40 else 'overload' if second < 70 else 'return' if second < 75 else 'recovery'
            latency = 2500 if phase == 'overload' or (phase == 'recovery' and second < 80) else 100
            for offset in range(10):
                events.append((second + offset / 20, latency, phase, False, 'success'))
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            fixture(folder, phases, events)
            result, _, _ = report.analyze(folder)
            self.assertTrue(result['recovery']['overload_observed'])
            self.assertEqual(result['recovery']['seconds'], 10)
            self.assertEqual(result['recovery']['confirmed_after_seconds'], 40)
            # A short check may not establish baseline or recovery.
            fixture(folder, phases, events, scale=0.02)
            short, _, _ = report.analyze(folder)
            self.assertIsNone(short['recovery']['seconds'])
            self.assertTrue(all(p['stable'] is None for p in short['phases']))
            # Without degradation there is no recovery time to claim.
            fixture(folder, phases, [(t, 100, p, i, o) for t, _, p, i, o in events])
            normal, _, _ = report.analyze(folder)
            self.assertFalse(normal['recovery']['overload_observed'])
            self.assertIsNone(normal['recovery']['seconds'])

    def test_experiment_pools_requests_and_excludes_short_checks(self):
        phases = [dict(name='warmup', seconds=10, vus=5), dict(name='steady', seconds=10, vus=10)]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            names = []
            for index, latency in enumerate((1, 1000, 99999)):
                folder = root / str(index)
                folder.mkdir()
                names.append(folder.name)
                fixture(folder, phases, [(11 + i / 100, latency, 'steady', False, 'success') for i in range(200)],
                        scale=0.02 if index == 2 else 1, name='soak')
                record = json.loads((folder / 'run.json').read_text())
                record['run_id'] = folder.name
                (folder / 'run.json').write_text(json.dumps(record))
                report.write_report(folder)
            (root / 'experiment.json').write_text(json.dumps(dict(runs=names, cpu_isolation='docker-vm-vcpu')))
            report.write_experiment(root)
            self.assertIn('виртуальные CPU', (root / 'index.html').read_text())
            pooled = json.loads((root / 'summary.json').read_text())['soak']
            self.assertEqual(pooled['completed_full_runs'], 2)
            self.assertEqual(pooled['latency_ms']['count'], 400)
            self.assertEqual(pooled['latency_ms']['p95'], 1000)
            self.assertEqual(pooled['latency_ms']['max'], 1000)


class RunnerTest(unittest.TestCase):
    def test_units(self):
        self.assertEqual(run.quantity('1.5MiB'), 1572864)
        self.assertEqual(run.quantity('2.3MB'), 2300000)

    def test_linux_cpu_separation_keeps_smt_siblings(self):
        allowed = set(range(6)) | set(range(8, 14))
        def topology(path, **kwargs):
            cpu = int(path.parent.parent.name.removeprefix('cpu'))
            return '0' if path.name == 'physical_package_id' else str(cpu % 8)
        with patch.object(run.platform, 'system', return_value='Linux'), \
                patch.object(run.os, 'sched_getaffinity', return_value=allowed, create=True), \
                patch.object(run.Path, 'read_text', autospec=True, side_effect=topology):
            groups = run.cpu_groups(dict(OSType='linux', NCPU=16))
        self.assertEqual(list(groups.values()), [f'{i},{i + 8}' for i in range(6)])

    def test_linux_requires_six_physical_cores(self):
        def topology(path, **kwargs):
            cpu = int(path.parent.parent.name.removeprefix('cpu'))
            return '0' if path.name == 'physical_package_id' else str(cpu // 2)
        with patch.object(run.platform, 'system', return_value='Linux'), \
                patch.object(run.os, 'sched_getaffinity', return_value=set(range(10)), create=True), \
                patch.object(run.Path, 'read_text', autospec=True, side_effect=topology):
            with self.assertRaisesRegex(ValueError, '6 физических'):
                run.cpu_groups(dict(OSType='linux', NCPU=10))

    def test_linux_rejects_cpu_ids_outside_docker_host(self):
        def topology(path, **kwargs):
            return '0' if path.name == 'physical_package_id' else path.parent.parent.name
        with patch.object(run.platform, 'system', return_value='Linux'), \
                patch.object(run.os, 'sched_getaffinity', return_value=set(range(8, 14)), create=True), \
                patch.object(run.Path, 'read_text', autospec=True, side_effect=topology):
            with self.assertRaisesRegex(ValueError, 'local Linux Docker host'):
                run.cpu_groups(dict(OSType='linux', NCPU=8))

    def test_mac_uses_docker_virtual_cpus_without_host_affinity(self):
        with patch.object(run.platform, 'system', return_value='Darwin'), \
                patch.object(run.os, 'cpu_count', return_value=20), \
                patch.object(run.os, 'sched_getaffinity', side_effect=AssertionError('Linux only'), create=True), \
                patch.object(run.Path, 'read_text', side_effect=AssertionError('Linux topology only')):
            groups = run.cpu_groups(dict(OSType='linux', NCPU=5))
        self.assertEqual([groups[name] for name in ('app', 'postgres', 'redis', 'seaweedfs', 'k6')],
                         ['0', '1', '2', '3', '4'])
        self.assertIsNone(groups['monitor'])

    def test_mac_requires_five_docker_virtual_cpus(self):
        with patch.object(run.platform, 'system', return_value='Darwin'), \
                patch.object(run.os, 'cpu_count', return_value=20):
            with self.assertRaisesRegex(ValueError, '5.*Docker'):
                run.cpu_groups(dict(OSType='linux', NCPU=4))

    def test_requires_linux_containers(self):
        with patch.object(run.platform, 'system', return_value='Darwin'):
            with self.assertRaisesRegex(ValueError, 'Linux containers'):
                run.cpu_groups(dict(OSType='windows', NCPU=10))

    def test_unsupported_host_has_actionable_error(self):
        with patch.object(run.platform, 'system', return_value='Windows'):
            with self.assertRaisesRegex(ValueError, 'Linux and macOS'):
                run.cpu_groups(dict(OSType='linux', NCPU=10))

    def test_mac_cli_records_virtual_cpu_isolation_and_leaves_monitor_unpinned(self):
        info = dict(OSType='linux', NCPU=5, ServerVersion='fixture', MemTotal=8 * 1024**3,
                    KernelVersion='fixture', Architecture='aarch64', OperatingSystem='Docker Desktop')
        compose = dict(services={name: dict(image='fixture:' + name)
                                 for name in ('postgres', 'redis', 'seaweedfs')})
        def fake_docker(*args, **kwargs):
            output = info if args[0] == 'info' else compose if args[0] == 'compose' else {}
            return SimpleNamespace(stdout=json.dumps(output), returncode=0)
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(run.platform, 'system', return_value='Darwin'), \
                patch.object(run.platform, 'platform', return_value='macOS-fixture'), \
                patch.object(run.signal, 'signal'), \
                patch.object(run.os, 'sched_setaffinity', side_effect=AssertionError('Linux only'), create=True), \
                patch.object(run, 'docker', side_effect=fake_docker), \
                patch.object(run, 'inspect', return_value=dict(Id='fixture', RootFS=dict(Layers=[]))), \
                patch.object(run, 'source_hashes', return_value={}), \
                patch.object(run, 'run_trial') as trial, \
                patch.object(run, 'write_experiment'), \
                patch.object(run.subprocess, 'run', return_value=SimpleNamespace(returncode=0)), \
                patch('sys.argv', ['run.py', '--scenario', 'ramp', '--repeats', '1', '--output', directory]):
            run.main()
            manifest = json.loads(next(Path(directory).glob('*/experiment.json')).read_text())
        self.assertEqual(manifest['cpu_isolation'], 'docker-vm-vcpu')
        self.assertIsNone(manifest['cpu_assignment']['monitor'])
        self.assertEqual(trial.call_count, 1)
        self.assertEqual(manifest['docker']['Architecture'], 'aarch64')

    def test_failed_startup_cleans_only_its_compose_project(self):
        calls = []
        def fake_docker(*args, **kwargs):
            calls.append(args)
            return SimpleNamespace(stdout='', returncode=0)
        def fake_subprocess(*args, **kwargs):
            return SimpleNamespace(stdout='', stderr='', returncode=1)
        workload = dict(phases=[dict(vus=5)], name='ramp')
        cpus = {name: str(i) for i, name in enumerate(('app', 'postgres', 'redis', 'seaweedfs', 'k6', 'monitor'))}
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'trial'
            with patch.object(run, 'docker', side_effect=fake_docker), \
                    patch.object(run, 'inspect', return_value={'RootFS': {'Layers': ['same']}}), \
                    patch.object(run, 'seed', side_effect=RuntimeError('seed failed')), \
                    patch.object(run.subprocess, 'run', side_effect=fake_subprocess):
                with self.assertRaises(RuntimeError):
                    run.run_trial(folder, workload, {k: 'base:' + k for k in cpus if k != 'monitor'}, cpus, 1)
            record = json.loads((folder / 'run.json').read_text())
            self.assertEqual(record['status'], 'failed')
            self.assertEqual(record['error'], 'seed failed')
            cleanup = [args for args in calls if 'down' in args]
            self.assertEqual(len(cleanup), 1)
            self.assertIn('--volumes', cleanup[0])
            self.assertEqual(cleanup[0][1:3], ('-p', record['run_id']))
            config = json.loads((folder / 'compose.json').read_text())
            self.assertEqual(config['services']['app']['restart'], 'no')
            if shutil.which('docker'):
                # Compose config resolves without a daemon: validate the real merge and random ports.
                env = dict(os.environ, **{k: '127.0.0.1:' for k in
                                         ('POSTGRES_PORT', 'S3_PORT', 'REDIS_PORT', 'E2E_PORT')})
                env['JWT_SECRET'] = base64.b64encode(os.urandom(48)).decode()
                rendered = subprocess.run(['docker', 'compose', '-f', str(run.ROOT / 'docker/docker-compose.yaml'),
                                           '-f', str(folder / 'compose.json'), '--profile', 'e2e', 'config', '--format', 'json'],
                                          capture_output=True, text=True, check=True, env=env)
                services = json.loads(rendered.stdout)['services']
                for component, limit in (('app', 1024**3), ('postgres', 512 * 1024**2),
                                         ('redis', 128 * 1024**2), ('seaweedfs', 512 * 1024**2)):
                    self.assertEqual(int(services[component]['mem_limit']), limit)
                    self.assertEqual(services[component]['cpuset'], cpus[component])
                    self.assertEqual(float(services[component]['cpus']), 1)
                    self.assertNotIn('published', services[component]['ports'][0])
                    self.assertEqual(services[component]['ports'][0]['host_ip'], '127.0.0.1')

    @unittest.skipUnless(shutil.which('node'), 'node is optional')
    def test_js_sessions_and_exact_error_mix(self):
        script = r'''
const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const source = fs.readFileSync('loadtests/scenarios.js', 'utf8')
  .replace(/^import .*;\n/gm, '').replace(/export /g, '').replace('default function ()', 'function session()');
for (const [errors, prepared] of [0, 10, 20].flatMap(value=>[[value,false],[value,true]])) {
  let calls = [], waits = [], metrics = [];
  class Metric { constructor(name) { this.name = name; } add(v,t) { metrics.push([this.name,v,t]); } }
  const ctx = {
    __ENV: { PLAN: JSON.stringify({ phases:[{name:'steady',seconds:1800,vus:10}], error_percent:errors, think_seconds:1 }),
             ...(prepared ? {SESSIONS_FILE:'/sessions.json'} : {}) },
    open:path=>{assert.equal(path,'/sessions.json');return JSON.stringify({'load-user-7':'fixture-refresh-token'});},
    __VU: 7, __ITER: 0, Date, Trend:Metric, Rate:Metric, Counter:Metric,
    exec:{scenario:{startTime:Date.now()}}, check:(r,obj)=>assert(Object.values(obj)[0]()), sleep:v=>waits.push(v),
    http:{expectedStatuses:v=>v,request:(method,url,body,options)=>{
      calls.push([method,url,body,options]);
      const operation=options.tags.name;
      let data={content:[{id:'load-mod-1'}]};
      if(operation==='login'||operation==='refresh') data={accessToken:'token'};
      if(operation==='refresh') assert.equal(body.refreshToken,'fixture-refresh-token');
      if(operation==='detail') data={id:'load-mod-1'};
      if(operation==='profile') data={username:'load-user-7',name:body && body.name};
      return {status:options.responseCallback,timings:{duration:10},json:()=>data};
    }}
  };
  vm.createContext(ctx); vm.runInContext(source,ctx);
  for(let iteration=0;iteration<5;iteration++){ctx.__ITER=iteration;vm.runInContext('session()',ctx);}
  assert.equal(calls.length,30);
  assert.equal(calls.filter(c=>c[3].tags.invalid==='true').length,errors===0?0:errors===10?3:6);
  assert.equal(waits.length,5);
  assert(waits.every(v=>v>=0.75&&v<=1.25));
  assert.equal(calls[0][1],'http://app:8080/api/v1/auth/'+(prepared?'refresh':'login'));
  assert(metrics.filter(m=>m[0]==='unexpected_failure').every(m=>m[1]===false));
  const registered=vm.runInContext('options.scenarios.users',ctx);
  assert.equal(registered.executor,'ramping-vus');
}
'''
        subprocess.run(['node', '-e', script], check=True, cwd=run.ROOT)


if __name__ == '__main__':
    unittest.main()
