import importlib.util
import json
import tempfile
import time
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


spec = importlib.util.spec_from_file_location('pipeline_report', Path(__file__).with_name('test-report.py'))
pipeline = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pipeline)


class PipelineReportTest(unittest.TestCase):
    def fixture(self, root, observability=None):
        stages = [*pipeline.STAGES, *(['observability'] if observability is not None else [])]
        for stage in stages:
            folder = root / 'audit' / stage
            folder.mkdir(parents=True)
            state = dict(run_id='audit', status=observability if stage == 'observability' else 'passed',
                         started=time.time()-2, duration=1)
            (folder / 'status.json').write_text(json.dumps(state))
            pipeline.case_report(folder / 'tests.xml', stage, 0, 1, 'executed check')

    def test_failed_observability_cannot_be_hidden_by_successful_application_tests(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root, 'failed')
            pipeline.report(root, 'audit', root / 'history')
            output = root / 'audit/report'
            summary = json.loads((output / 'summary.json').read_text())
            self.assertEqual(pipeline.run_status(summary), 'failed')
            self.assertEqual(summary['failures'], 1)
            self.assertIsNotNone(ET.parse(output / 'tests.xml').find('.//failure'))
            stages = ET.parse(output / 'stages.xml').getroot()
            self.assertEqual(stages.get('tests'), str(len(pipeline.STAGES) + 1))
            self.assertIsNotNone(stages.find("testcase[@name='observability']/failure"))
            self.assertIn('Есть ошибки в проверках', (output / 'index.html').read_text())

    def test_final_report_preserves_resource_and_bdd_trace_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root, 'passed')
            resources = root / 'audit/observability/report'
            resources.mkdir()
            (resources / 'summary.json').write_text('{"status":"completed"}')
            (resources / 'index.html').write_text('resource comparisons')
            traces = root / 'audit/e2e/tracing'
            traces.mkdir()
            (traces / 'traces.jsonl.gz').write_bytes(b'collected trace archive')
            (traces / 'summary.json').write_text('{"spans":42}')
            pipeline.report(root, 'audit', root / 'history')
            output = root / 'audit/report'
            self.assertEqual((output / 'traces.jsonl.gz').read_bytes(), b'collected trace archive')
            self.assertEqual((output / 'observability/index.html').read_text(), 'resource comparisons')
            self.assertIn('observability/index.html', (output / 'index.html').read_text())
            self.assertEqual(pipeline.run_status(json.loads((output / 'summary.json').read_text())), 'passed')

    def test_retry_does_not_publish_previous_resource_or_trace_results(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            output = root / 'audit/report'
            output.mkdir()
            (output / 'traces.jsonl.gz').write_bytes(b'old trace archive')
            stale = output / 'observability'
            stale.mkdir()
            (stale / 'summary.json').write_text('{}')
            pipeline.report(root, 'audit', root / 'history')
            self.assertFalse(stale.exists())
            self.assertFalse((output / 'traces.jsonl.gz').exists())

    def test_failed_quality_is_visible_when_later_tests_do_not_run(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            folder = root / 'audit/quality'
            folder.mkdir(parents=True)
            (folder / 'status.json').write_text(json.dumps(dict(
                run_id='audit', status='failed', started=time.time()-2, duration=1)))
            pipeline.case_report(folder / 'quality.xml', 'quality', 1, 1, 'complexity exceeds 10')
            pipeline.report(root, 'audit', root / 'history')
            output = root / 'audit/report'
            summary = json.loads((output / 'summary.json').read_text())
            self.assertEqual(pipeline.run_status(summary), 'failed')
            self.assertEqual(summary['stages']['quality']['status'], 'failed')
            self.assertEqual(summary['stages']['unit']['status'], 'skipped')
            self.assertIsNotNone(ET.parse(output / 'stages.xml').find("testcase[@name='quality']/failure"))
            page = (output / 'index.html').read_text()
            self.assertIn('Quality → Unit → Integration → E2E', page)
            self.assertNotIn('Quality → Unit → Integration → E2E → Observability', page)
            self.assertIn('colspan="8"', page)

    def test_quality_metrics_and_detekt_are_preserved_in_final_report(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            folder = root / 'audit/quality'
            (folder / 'quality-status.json').write_text('{"status":"passed"}')
            (folder / 'metrics.md').write_text('Kotlin complexity and Halstead')
            (folder / 'metrics.json').write_text('{"functions":[]}')
            (folder / 'detekt').mkdir()
            (folder / 'detekt/index.html').write_text('Detekt findings')
            pipeline.report(root, 'audit', root / 'history')
            output = root / 'audit/report'
            self.assertEqual((output / 'quality/metrics.md').read_text(), 'Kotlin complexity and Halstead')
            self.assertIn('quality/detekt/index.html', (output / 'index.html').read_text())
            (folder / 'quality-status.json').unlink()
            pipeline.report(root, 'audit', root / 'history')
            self.assertFalse((output / 'quality').exists())

    def test_old_lab06_history_keeps_its_original_status(self):
        old = dict(stages={stage: dict(status='passed') for stage in ('unit', 'integration', 'e2e', 'observability')})
        self.assertEqual(pipeline.run_status(old), 'passed')
        current = dict(old, stage_order=list(pipeline.STAGES))
        self.assertEqual(pipeline.run_status(current), 'partial')

    def test_complete_lab07_run_does_not_require_observability(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
            pipeline.report(root, 'audit', root / 'history')
            output = root / 'audit/report'
            summary = json.loads((output / 'summary.json').read_text())
            self.assertEqual(summary['stage_order'], ['quality', 'unit', 'integration', 'e2e'])
            self.assertEqual(pipeline.run_status(summary), 'passed')
            self.assertEqual(summary['skipped'], 0)
            self.assertNotIn('observability', summary['stages'])
            stages = ET.parse(output / 'stages.xml')
            self.assertEqual(stages.getroot().get('tests'), '4')
            self.assertIsNone(stages.find("testcase[@name='observability']"))
            page = (output / 'index.html').read_text()
            self.assertIn('Все проверки пройдены', page)
            self.assertIn('Quality → Unit → Integration → E2E', page)

    def test_observability_from_another_run_is_ignored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root, 'failed')
            state = root / 'audit/observability/status.json'
            data = json.loads(state.read_text())
            data['run_id'] = 'another-run'
            state.write_text(json.dumps(data))
            pipeline.report(root, 'audit', root / 'history')
            summary = json.loads((root / 'audit/report/summary.json').read_text())
            self.assertEqual(pipeline.run_status(summary), 'passed')
            self.assertNotIn('observability', summary['stages'])

    def test_failed_observability_in_old_history_still_fails_the_run(self):
        old = dict(stages={stage: dict(status='passed') for stage in ('unit', 'integration', 'e2e', 'observability')})
        old['stages']['observability']['status'] = 'failed'
        self.assertEqual(pipeline.run_status(old), 'failed')


if __name__ == '__main__':
    unittest.main()
