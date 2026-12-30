import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import audit
import report


def saved_run(folder):
    folder.mkdir(parents=True, exist_ok=True)
    origin = 1800000000
    def point(metric, seconds, value, tags=None):
        return dict(type='Point', metric=metric, data=dict(
            time=datetime.fromtimestamp(origin + seconds, timezone.utc).isoformat(),
            value=value, tags=tags or {}))
    plan = dict(name='soak', scale=1, error_percent=0,
                phases=[dict(name='warmup', seconds=10, vus=5), dict(name='steady', seconds=30, vus=10)])
    record = dict(status='completed', plan=plan, k6_exit_code=0, monitor_errors=[], cleanup_errors=[])
    (folder / 'run.json').write_text(json.dumps(record))
    tags = dict(phase='steady', operation='detail', invalid='false', outcome='success')
    points = [point('scenario_elapsed_seconds', 0, 0), point('vus', 39, 10)]
    for metric, value in [('operation_latency', 100), ('operations', 1), ('http_reqs', 1),
                          ('checks', 1), ('unexpected_failure', 0)]:
        points.append(point(metric, 20, value, tags if metric != 'http_reqs' else {'status': '200'}))
    (folder / 'requests.json').write_text(''.join(json.dumps(p) + '\n' for p in points))
    metrics = dict(operations={'values': {'count': 1}}, http_reqs={'values': {'count': 1}},
                   unexpected_failure={'values': {'passes': 0}}, checks={'values': {'fails': 0}},
                   operation_latency={'values': dict.fromkeys(['med', 'p(75)', 'p(90)', 'p(95)', 'p(99)'], 100)})
    (folder / 'k6-summary.json').write_text(json.dumps(dict(metrics=metrics, state={'testRunDurationMs': 40000})))
    resources = []
    for component in audit.COMPONENTS:
        for second in range(2, 42, 4):
            row = dict(time=origin + second, component=component, cpu_percent=10, ram_bytes=100,
                       disk_read_bytes=100, disk_write_bytes=100)
            if second > 2:
                row.update(disk_read_bytes_per_second=0, disk_write_bytes_per_second=0)
            resources.append(row)
    (folder / 'resources.jsonl').write_text(''.join(json.dumps(row) + '\n' for row in resources))


class AuditTest(unittest.TestCase):
    def test_nanosecond_k6_timestamps_work_on_system_python(self):
        self.assertAlmostEqual(audit.timestamp('2026-10-29T12:22:03.418823844Z'),
                               audit.timestamp('2026-10-29T15:22:03.418823+03:00'))

    def test_missing_raw_operation_cannot_pass_even_if_run_completed(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            saved_run(folder)
            self.assertTrue(audit.audit_run(folder)['passed'])
            path = folder / 'requests.json'
            lines = [line for line in path.read_text().splitlines() if json.loads(line)['metric'] != 'operations']
            path.write_text('\n'.join(lines) + '\n')
            result = audit.audit_run(folder)
            self.assertFalse(result['passed'])
            self.assertTrue(any('operations' in error for error in result['errors']))

    def test_counter_reset_during_load_fails_but_teardown_is_documented(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            saved_run(folder)
            path = folder / 'resources.jsonl'
            original = path.read_text()
            reset = dict(time=1800000042, component='k6', cpu_percent=0, ram_bytes=0,
                         disk_read_bytes=0, disk_write_bytes=0,
                         disk_read_bytes_per_second=0, disk_write_bytes_per_second=0)
            path.write_text(original + json.dumps(reset) + '\n')
            result = audit.audit_run(folder)
            self.assertTrue(result['passed'])
            self.assertEqual(len(result['teardown_counter_resets']), 2)
            rows = [json.loads(line) for line in original.splitlines()]
            for row in rows:
                if row['component'] == 'k6' and row['time'] == 1800000038:
                    row['disk_read_bytes'] = 0
            path.write_text(''.join(json.dumps(row) + '\n' for row in rows))
            self.assertFalse(audit.audit_run(folder)['passed'])

    def test_latest_does_not_select_newer_corrupt_or_partial_experiments(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for suffix, day, status in [('old', 1, 'completed'), ('corrupt', 2, 'completed'), ('partial', 3, 'running')]:
                folder = root / ('experiment-' + suffix)
                folder.mkdir()
                manifest = dict(created_utc=f'2026-10-0{day}T00:00:00Z', runs=list(audit.SCENARIOS))
                (folder / 'experiment.json').write_text(json.dumps(manifest))
                for name in audit.SCENARIOS:
                    (folder / name).mkdir()
                    (folder / name / 'run.json').write_text(json.dumps(dict(status=status, plan=dict(name=name, scale=1))))
            seen = []
            def inspect(folder):
                seen.append(folder.name)
                return dict(passed=False, errors=['counter mismatch'])
            with patch.object(audit, 'audit_experiment', side_effect=inspect):
                with self.assertRaisesRegex(ValueError, 'Нет полного эксперимента'):
                    report.write_latest_report(root, root / 'report')
            self.assertEqual(seen, ['experiment-corrupt', 'experiment-old'])
            self.assertFalse((root / 'report/index.html').exists())


if __name__ == '__main__':
    unittest.main()
