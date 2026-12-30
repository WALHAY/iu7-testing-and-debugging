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
    def fixture(self, root, observability='passed'):
        for stage in pipeline.STAGES:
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
            self.assertEqual(stages.get('tests'), '4')
            self.assertIsNotNone(stages.find("testcase[@name='observability']/failure"))
            self.assertIn('Есть ошибки в проверках', (output / 'index.html').read_text())

    def test_final_report_preserves_resource_and_bdd_trace_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.fixture(root)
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


if __name__ == '__main__':
    unittest.main()
