import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from monitor import memory_bytes
from results import resource_summary, timestamp
from tracing import compress, trace_summary


class ResourceAccountingTest(unittest.TestCase):
    def test_k6_timestamp_supports_every_rfc3339_fraction_on_python39(self):
        for digits in range(1, 10):
            fraction = '938763756'[:digits]
            with self.subTest(digits=digits):
                expected = '2026-11-23T19:06:33.' + (fraction + '000000')[:6] + '+00:00'
                self.assertEqual(timestamp('2026-11-23T19:06:33.' + fraction + 'Z'), timestamp(expected))
        self.assertEqual(timestamp('2026-11-23T22:06:33.938763756+03:00'),
                         timestamp('2026-11-23T19:06:33.938763Z'))

    def test_cpu_uses_cumulative_seconds_and_excludes_warmup_and_shutdown(self):
        rows = [dict(time=t, cpu_seconds=cpu, ram_bytes=memory * 2**20)
                for t, cpu, memory in [(0,0,900), (10,8,40), (20,9,60), (30,10,80), (40,35,1000)]]
        result = resource_summary(rows, 10, 30)
        self.assertEqual(result['cpu_seconds'], 2)
        self.assertEqual(result['mean_cpu_percent'], 10)
        self.assertEqual(result['mean_ram_mib'], 60)
        self.assertEqual(result['peak_ram_mib'], 80)

    def test_cpu_interpolates_boundary_samples(self):
        rows = [dict(time=t, cpu_seconds=t / 2, ram_bytes=1024) for t in (0, 5, 10, 15)]
        self.assertEqual(resource_summary(rows, 2, 12)['cpu_seconds'], 5)

    def test_incomplete_monitoring_is_an_error(self):
        rows = [dict(time=t, cpu_seconds=t, ram_bytes=1024) for t in (4, 5, 6)]
        with self.assertRaisesRegex(ValueError, 'bracket'):
            resource_summary(rows, 0, 10)

    def test_working_set_excludes_inactive_cache_for_both_cgroup_versions(self):
        self.assertEqual(memory_bytes(dict(memory_stats=dict(usage=1000, stats=dict(inactive_file=300)))), 700)
        self.assertEqual(memory_bytes(dict(memory_stats=dict(usage=1000, stats=dict(total_inactive_file=200)))), 800)

    def test_restarted_container_cannot_appear_to_have_zero_overhead(self):
        rows = [dict(time=t, cpu_seconds=cpu, ram_bytes=1024) for t, cpu in [(0,0), (1,3), (2,1)]]
        with self.assertRaisesRegex(ValueError, 'counter reset'):
            resource_summary(rows, 0, 2)

    def test_cpu_resets_in_interpolated_boundary_intervals_are_rejected(self):
        for counters in ((100, 5, 10, 15), (0, 100, 105, 5)):
            with self.subTest(counters=counters):
                rows = [dict(time=t, cpu_seconds=cpu, ram_bytes=1024)
                        for t, cpu in zip((0, 10, 20, 30), counters)]
                with self.assertRaisesRegex(ValueError, 'counter reset'):
                    resource_summary(rows, 5, 25)

    def test_cpu_resets_outside_the_measured_brackets_are_excluded(self):
        rows = [dict(time=t, cpu_seconds=cpu, ram_bytes=1024)
                for t, cpu in ((0, 50), (2, 0), (10, 1), (20, 3), (30, 0))]
        self.assertEqual(resource_summary(rows, 10, 20)['cpu_seconds'], 2)

    def test_monitor_memory_is_identified_as_peak_rss(self):
        rows = [dict(time=t, cpu_seconds=t / 10, peak_rss_bytes=20 * 2**20) for t in (0, 1, 2)]
        result = resource_summary(rows, 0, 2)
        self.assertEqual(result['memory_metric'], 'process_peak_rss')
        self.assertEqual(result['peak_ram_mib'], 20)
        self.assertIsNone(result['mean_ram_mib'])


class TraceArtifactsTest(unittest.TestCase):
    def fixture(self, path):
        parent = dict(traceId='trace1', spanId='parent', name='GET /mods',
                      startTimeUnixNano='1000000', endTimeUnixNano='3000000')
        child = dict(traceId='trace1', spanId='child', parentSpanId='parent',
                     name='SELECT </script><script>alert(1)</script>', status=dict(code=2),
                     startTimeUnixNano='1500000', endTimeUnixNano='2500000')
        path.write_text(json.dumps(dict(resourceSpans=[dict(scopeSpans=[dict(spans=[parent, child])])]))+'\n')

    def test_counts_nested_spans_traces_and_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'traces.jsonl'
            self.fixture(path)
            result = trace_summary(path)
            self.assertEqual((result['spans'], result['traces'], result['error_spans']), (2, 1, 1))

    def test_missing_trace_file_cannot_be_reported_as_success(self):
        self.assertEqual(trace_summary(Path('/nonexistent/lab06-test'))['spans'], 0)

    def test_compressed_artifact_preserves_all_spans(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'traces.jsonl'
            self.fixture(path)
            expected = trace_summary(path)
            target = compress(path)
            self.assertFalse(path.exists())
            self.assertTrue(target.exists())
            self.assertEqual(trace_summary(path), expected)

    def test_cli_can_recheck_an_already_compressed_trace_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            path = folder / 'traces.jsonl'
            self.fixture(path)
            expected = trace_summary(path)
            archive = compress(path)
            contents = archive.read_bytes()
            for _ in range(2):
                result = subprocess.run(
                    [sys.executable, str(Path(__file__).with_name('tracing.py')),
                     'check', str(folder)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads((folder / 'summary.json').read_text()), expected)
                self.assertEqual(archive.read_bytes(), contents)


class TrialCleanupTest(unittest.TestCase):
    def test_normal_logging_preserves_project_defaults_and_extended_adds_web(self):
        spec = importlib.util.spec_from_file_location(
            'lab06_logging_test_runner', Path(__file__).with_name('run.py'))
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)

        def docker(*args, **kwargs):
            if args[0] == 'compose' and 'up' in args:
                raise subprocess.CalledProcessError(1, args)
            return subprocess.CompletedProcess(args, 0, stdout='', stderr='')

        images = {name: 'fixture-image' for name in
                  ('app', 'postgres', 'redis', 'seaweedfs', 'mailpit', 'collector')}
        cpus = {name: str(index) for index, name in enumerate(images)}
        plan = dict(name='ramp', phases=[dict(vus=1, seconds=1)])
        with tempfile.TemporaryDirectory() as directory:
            for mode in runner.MODES:
                with self.subTest(mode=mode):
                    folder = Path(directory) / mode
                    with patch.object(runner, 'docker', side_effect=docker):
                        with self.assertRaisesRegex(RuntimeError, 'Run failed'):
                            runner.trial(folder, plan, mode, images, cpus, 1)
                    configuration = json.loads((folder / 'compose.json').read_text())
                    app = configuration['services']['app']['environment']
                    overrides = {key:value for key,value in app.items()
                                 if key.startswith('LOGGING_LEVEL_')}
                    expected = ({'LOGGING_LEVEL_ORG_SPRINGFRAMEWORK_WEB': 'DEBUG'}
                                if mode in ('logging', 'tracing-logging') else {})
                    self.assertEqual(overrides, expected)
                    self.assertEqual(json.loads((folder / 'run.json').read_text())['logging_overrides'], expected)

    def test_diagnostic_failures_preserve_failed_status_and_owned_cleanup(self):
        spec = importlib.util.spec_from_file_location(
            'lab06_cleanup_test_runner', Path(__file__).with_name('run.py'))
        runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(runner)
        calls = []

        def docker(*args, **kwargs):
            calls.append(args)
            if args[0] == 'compose' and ('up' in args or 'logs' in args):
                raise subprocess.CalledProcessError(1, args)
            return subprocess.CompletedProcess(args, 0, stdout='', stderr='')

        images = {name: 'fixture-image' for name in
                  ('app', 'postgres', 'redis', 'seaweedfs', 'mailpit')}
        cpus = {name: str(index) for index, name in enumerate(images)}
        plan = dict(name='ramp', phases=[dict(vus=1, seconds=1)])
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory) / 'trial'
            with patch.object(runner, 'docker', side_effect=docker):
                with self.assertRaisesRegex(RuntimeError, 'Run failed'):
                    runner.trial(folder, plan, 'plain', images, cpus, 1)
            record = json.loads((folder / 'run.json').read_text())
            self.assertEqual(record['status'], 'failed')
            self.assertTrue(record['error'])
            self.assertEqual(len(record['diagnostic_errors']), len(images))
            cleanup = [args for args in calls if args[0] == 'compose' and 'down' in args]
            self.assertEqual(len(cleanup), 1)
            self.assertIn('--volumes', cleanup[0])
            self.assertEqual(cleanup[0][1:3], ('-p', record['id']))
            self.assertFalse((folder / 'sessions.json').exists())



if __name__ == '__main__':
    unittest.main()
