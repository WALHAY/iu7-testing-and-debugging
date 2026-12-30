import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from compose_grafana import initialize, prepare


class ComposeGrafanaTest(unittest.TestCase):
    def fixture(self, root):
        dataset = root / 'dataset'
        (dataset / 'grafana').mkdir(parents=True)
        info = dict(experiment='fixture', anchor=1000, duration=10, wall_start=1000,
                    traces={'ramp-tracing': dict(trace_ids=['1a'*16])})
        (dataset / 'grafana-data.json').write_text(json.dumps(info))
        (dataset / 'grafana/dashboard.json').write_text(json.dumps(dict(
            uid='modweave-lab06', title='fixture', links=[dict(url='http://old-host:3000')], panels=[])))
        for name in ['metrics.prom.gz', 'monitoring-metrics.prom.gz', 'trace-samples.jsonl.gz']:
            (dataset / name).write_bytes(b'fixture artifact')
        return dataset, root / 'state'

    def test_startup_without_saved_measurements_prepares_grafana(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'state'
            with patch('compose_grafana.wait') as wait:
                initialize(root / 'dataset', state, 'vm', 'tempo', 'otlp')
            wait.assert_not_called()
            home = json.loads((state / 'dashboards/dashboard.json').read_text())
            self.assertEqual(home['uid'], 'modweave-lab06')
            self.assertEqual(home['panels'], [])
            self.assertEqual((state / 'admin-password').stat().st_mode & 0o777, 0o400)

    def test_startup_preserves_source_artifacts_and_password_across_restarts(self):
        with tempfile.TemporaryDirectory() as directory:
            dataset, state = self.fixture(Path(directory))
            original = (dataset / 'grafana/dashboard.json').read_bytes()
            prepare(dataset, state)
            password_hash = hashlib.sha256((state / 'admin-password').read_bytes()).hexdigest()
            prepare(dataset, state)
            self.assertEqual((dataset / 'grafana/dashboard.json').read_bytes(), original)
            self.assertEqual(hashlib.sha256((state / 'admin-password').read_bytes()).hexdigest(), password_hash)
            self.assertEqual((state / 'admin-password').stat().st_mode & 0o777, 0o400)
            board = json.loads((state / 'dashboards/dashboard.json').read_text())
            self.assertEqual(board['links'][0]['url'], '/d/modweave-lab06-traces')

    def test_restart_reuses_imports_but_restores_a_recreated_metrics_volume(self):
        with tempfile.TemporaryDirectory() as directory:
            dataset, state = self.fixture(Path(directory))
            with patch('compose_grafana.wait'), patch('compose_grafana.import_metrics') as metrics, \
                    patch('compose_grafana.import_traces') as traces, \
                    patch('compose_grafana.metrics_present', return_value=True), \
                    patch('compose_grafana.traces_present', return_value=True):
                initialize(dataset, state, 'vm', 'tempo', 'otlp')
                self.assertEqual(metrics.call_count, 2)
                self.assertEqual(traces.call_count, 1)
                initialize(dataset, state, 'vm', 'tempo', 'otlp')
                self.assertEqual(metrics.call_count, 2)
                self.assertEqual(traces.call_count, 1)
                with patch('compose_grafana.metrics_present', return_value=False):
                    initialize(dataset, state, 'vm', 'tempo', 'otlp')
                self.assertEqual(metrics.call_count, 4)
                self.assertEqual(traces.call_count, 1)

    def test_changed_dataset_refreshes_metrics_and_traces(self):
        with tempfile.TemporaryDirectory() as directory:
            dataset, state = self.fixture(Path(directory))
            with patch('compose_grafana.wait'), patch('compose_grafana.import_metrics') as metrics, \
                    patch('compose_grafana.import_traces') as traces:
                initialize(dataset, state, 'vm', 'tempo', 'otlp')
                (dataset / 'metrics.prom.gz').write_bytes(b'new measured data')
                initialize(dataset, state, 'vm', 'tempo', 'otlp')
                self.assertEqual(metrics.call_count, 4)
                self.assertEqual(traces.call_count, 2)


if __name__ == '__main__':
    unittest.main()
