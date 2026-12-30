import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


class ObservabilityFailureTest(unittest.TestCase):
    def test_failure_is_visible_in_console_and_raw_is_preserved_before_exit(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / 'checkout'
            (repository / 'scripts').mkdir(parents=True)
            (repository / 'observability').mkdir()
            for name in ('ci-observability.sh', 'test-report.py'):
                shutil.copyfile(ROOT / 'scripts' / name, repository / 'scripts' / name)
            shutil.copyfile(ROOT / 'observability/artifacts.py', repository / 'observability/artifacts.py')
            (repository / 'observability/test_probe.py').write_text(
                'import unittest\nclass Probe(unittest.TestCase):\n'
                '    def test_failure(self):\n        self.fail("visible-failure-probe")\n')
            stage = repository / 'artifacts/failure-probe/observability'
            raw = stage / 'raw/experiment-probe'
            raw.mkdir(parents=True)
            (raw / 'experiment.json').write_text('{"status":"failed"}')
            (stage / 'report').mkdir()
            (stage / 'report/summary.json').write_text('{"status":"completed","experiment":"old"}')
            env = dict(os.environ, LAB02_RUN_ID='failure-probe', LAB02_REPORT='0',
                       LAB02_ARTIFACTS_DIR=str(repository / 'artifacts'),
                       LAB06_RAW_ARCHIVE_DIR=str(root / 'persistent'))
            result = subprocess.run(['bash', str(repository / 'scripts/ci-observability.sh')],
                                    env=env, text=True, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('visible-failure-probe', result.stdout)
            self.assertIn('Failed phase: observability-tests (exit code 1)', result.stdout)
            self.assertIn('visible-failure-probe', (stage / 'stage.log').read_text())
            self.assertEqual(json.loads((stage / 'status.json').read_text())['status'], 'failed')
            self.assertFalse((stage / 'report/summary.json').exists())
            manifest = json.loads((stage / 'raw-archive.json').read_text())
            self.assertEqual(manifest['status'], 'preserved')
            self.assertTrue(Path(manifest['path']).is_file())


if __name__ == '__main__':
    unittest.main()
