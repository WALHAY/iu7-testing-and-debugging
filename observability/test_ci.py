import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from ci import checks, write_junit


class ObservabilityGateTest(unittest.TestCase):
    def fixture(self, folder):
        scenarios = ('ramp', 'stress', 'soak', 'soak10', 'soak20')
        modes = ('plain', 'tracing', 'logging', 'tracing-logging')
        runs = []
        traces = {}
        for scenario in scenarios:
            for mode in modes:
                traced = mode in ('tracing', 'tracing-logging')
                components = ['app', 'postgres', 'redis', 'seaweedfs', 'mailpit', 'k6', 'monitor']
                if traced:
                    components.append('collector')
                name = f'{scenario}-01-{mode}'
                runs.append(dict(scenario=scenario, mode=mode, repeat=1, folder=name,
                                 status='completed', operations=100,
                                 resources={component: dict(cpu_seconds=.5, mean_cpu_percent=5,
                                                            peak_ram_mib=30, samples=5)
                                            for component in components},
                                 tracing=dict(spans=12 if traced else 0)))
                if traced:
                    traces[name] = dict(spans=12)
        summary = dict(experiment='fixture', repeats=1, status='completed', errors=[], runs=runs)
        verification = dict(query_validation='passed', trace_checks=traces,
                            panel_samples_by_scenario={scenario: {'CPU': 4, 'RAM': 4} for scenario in scenarios},
                            monitoring_resources={name: dict(cpu_seconds=.5, mean_cpu_percent=5,
                                                             peak_ram_mib=30, samples=5) for name in
                                                  ('grafana', 'victoriametrics', 'tempo', 'monitor', 'replay-client')})
        (folder / 'grafana').mkdir()
        self.save(folder, 'summary.json', summary)
        self.save(folder, 'grafana-verification.json', verification)
        self.save(folder, 'grafana-data.json', dict(experiment='fixture'))
        self.save(folder, 'grafana/dashboard.json', dict(panels=[dict(title='CPU'), dict(title='RAM')]))
        return summary, verification

    def save(self, folder, name, data):
        (folder / name).write_text(json.dumps(data))

    def test_complete_matrix_and_all_grafana_scenarios_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            self.fixture(folder)
            output = folder / 'checks.xml'
            self.assertEqual(write_junit(folder, output), 0)
            self.assertEqual(ET.parse(output).getroot().get('failures'), '0')

    def test_missing_or_duplicate_mode_cannot_pass_as_a_complete_matrix(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            summary, _ = self.fixture(folder)
            for mutation in ('missing', 'duplicate'):
                changed = dict(summary, runs=list(summary['runs']))
                if mutation == 'missing':
                    changed['runs'].pop()
                else:
                    changed['runs'].append(changed['runs'][0])
                self.save(folder, 'summary.json', changed)
                self.assertTrue(checks(folder)[0]['errors'], mutation)

    def test_missing_collector_or_invalid_cpu_fails_the_resource_gate(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            summary, _ = self.fixture(folder)
            traced = summary['runs'][1]
            traced['resources'].pop('collector')
            summary['runs'][0]['resources']['app']['cpu_seconds'] = -1
            self.save(folder, 'summary.json', summary)
            failures = {result['name'] for result in checks(folder) if result['errors']}
            self.assertIn('ramp / plain / 1', failures)
            self.assertIn('ramp / tracing / 1', failures)

    def test_empty_panel_for_soak20_is_not_hidden_by_other_scenarios(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            _, verification = self.fixture(folder)
            verification['panel_samples_by_scenario']['soak20']['RAM'] = 0
            self.save(folder, 'grafana-verification.json', verification)
            failed = [result['name'] for result in checks(folder) if result['errors']]
            self.assertEqual(failed, ['Grafana / soak20'])

    def test_missing_tempo_trace_and_unexpected_plain_traces_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            summary, verification = self.fixture(folder)
            verification['trace_checks'].pop('soak20-01-tracing')
            summary['runs'][0]['tracing']['spans'] = 12
            self.save(folder, 'summary.json', summary)
            self.save(folder, 'grafana-verification.json', verification)
            failures = {result['name'] for result in checks(folder) if result['errors']}
            self.assertEqual(failures, {'Grafana Tempo traces', 'ramp / plain / 1'})

    def test_missing_report_still_produces_failed_junit(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            output = folder / 'checks.xml'
            self.assertEqual(write_junit(folder, output), 1)
            case = ET.parse(output).getroot().find('testcase')
            self.assertEqual(case.get('name'), 'Artifacts')
            self.assertIsNotNone(case.find('failure'))

    def test_invalid_monitoring_memory_is_not_a_successful_resource_measurement(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            _, verification = self.fixture(folder)
            verification['monitoring_resources']['tempo']['peak_ram_mib'] = -1
            self.save(folder, 'grafana-verification.json', verification)
            failed = [result['name'] for result in checks(folder) if result['errors']]
            self.assertEqual(failed, ['Monitoring resources'])


if __name__ == '__main__':
    unittest.main()
